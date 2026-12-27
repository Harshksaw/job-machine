"""Decisions for the paced LinkedIn outreach sender (scripts/outreach_send.py).

Pure logic, no network and no browser, so every failure path has a test. The sender runs
from the Mac loop every 15 minutes and sends at most one approved note per cycle. This module
decides whether a cycle may send, and turns each browser result into a next step:

  sent / already pending     -> person becomes sent, next send after a random gap
  Ego Lite or API down       -> skip, retry next cycle; 3 in a row goes on Needs Harsh
  invite limit               -> LinkedIn paused 24 hours, resumes on its own
  CAPTCHA, login, restricted -> LinkedIn stopped until Harsh runs --clear
  selector missing           -> retry that person once; 3 different people in a row stops
  unclear (clicked, no Pending) -> never sent again; Harsh checks the profile

State lives in one JSON file. The stop switch inside it is honored by every LinkedIn step in
scripts/mac-autonomous-loop.sh, not only by the sender.
"""
from __future__ import annotations

import json
import os
import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
LOG_DIR = REPO / "logs"
STATE_PATH = LOG_DIR / "outreach-sender-state.json"
EVENTS_PATH = LOG_DIR / "outreach-sender.jsonl"
SHOTS_DIR = LOG_DIR / "outreach-shots"

NOTE_LIMIT = 300
DASHES = ("\u2014", "\u2013")

# Browser result kinds and what each one means for the whole system.
DONE = {"sent", "already_pending"}
INFRA = {"ego_down", "api_down", "error"}
PAUSE_24H = {"invite_limit", "note_limit"}
STOP = {"captcha", "login", "restricted"}
SELECTOR = {"selector"}
HOLD = {"identity_mismatch", "already_connected", "email_required", "no_connect", "unclear"}

INFRA_ALERT_STREAK = 3
SELECTOR_STOP_STREAK = 3


@dataclass(frozen=True)
class Settings:
    start_hour: int = 9
    end_hour: int = 20
    daily_cap: int = 15
    weekly_cap: int = 60
    gap_min: int = 10
    gap_max: int = 30

    @classmethod
    def from_env(cls, env: dict | None = None) -> "Settings":
        env = os.environ if env is None else env
        start, _, end = (env.get("JM_OUTREACH_HOURS") or "9-20").partition("-")
        return cls(
            start_hour=int(start or 9),
            end_hour=int(end or 20),
            daily_cap=int(env.get("JM_OUTREACH_DAILY_CAP") or 15),
            weekly_cap=int(env.get("JM_OUTREACH_WEEKLY_CAP") or 60),
            gap_min=int(env.get("JM_OUTREACH_GAP_MIN") or 10),
            gap_max=int(env.get("JM_OUTREACH_GAP_MAX") or 30),
        )


def empty_state() -> dict:
    return {
        "sends": [],            # ISO times of real sends, last 8 days
        "next_at": None,        # earliest next send (random gap)
        "breaker": {"state": "closed", "reason": "", "until": None},
        "infra_streak": 0,
        "selector_streak": 0,
        "selector_people": [],  # people whose last try failed on a selector (one retry each)
        "in_flight": None,      # person being sent right now; survives a crash
        "held": {},             # person id -> reason; never sent automatically again
    }


def load_state(path: Path | None = None) -> dict:
    path = path or STATE_PATH
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return empty_state()
    state = empty_state()
    state.update(data if isinstance(data, dict) else {})
    return state


def save_state(state: dict, path: Path | None = None) -> None:
    path = path or STATE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def log_event(event: dict, path: Path | None = None, now: datetime | None = None) -> dict:
    path = path or EVENTS_PATH
    row = {"at": (now or datetime.now(timezone.utc)).isoformat(), **event}
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")
    return row


def _dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def linkedin_ok(state: dict, now: datetime) -> tuple[bool, str]:
    """The stop switch. A 24 hour pause ends on its own; a stop waits for Harsh."""
    b = state.get("breaker") or {}
    if b.get("state") == "stopped":
        return False, f"stopped: {b.get('reason')} (run outreach_send.py --clear after checking LinkedIn)"
    if b.get("state") == "paused":
        until = _dt(b.get("until"))
        if until and now < until:
            return False, f"paused until {until.isoformat()}: {b.get('reason')}"
    return True, ""


def may_send(state: dict, now: datetime, settings: Settings) -> tuple[bool, str]:
    """`now` must be timezone aware; send hours are checked in the machine's local time."""
    ok, why = linkedin_ok(state, now)
    if not ok:
        return False, why
    if state.get("in_flight"):
        return False, "a previous send did not finish; resolve it first"
    local = now.astimezone()
    if not settings.start_hour <= local.hour < settings.end_hour:
        return False, f"outside send hours {settings.start_hour}:00 to {settings.end_hour}:00"
    sends = [t for t in (_dt(s) for s in state.get("sends") or []) if t]
    today = [t for t in sends if t.astimezone().date() == local.date()]
    if len(today) >= settings.daily_cap:
        return False, f"daily cap {settings.daily_cap} reached"
    week = [t for t in sends if now - t < timedelta(days=7)]
    if len(week) >= settings.weekly_cap:
        return False, f"weekly cap {settings.weekly_cap} reached"
    next_at = _dt(state.get("next_at"))
    if next_at and now < next_at:
        return False, f"waiting for the random gap until {next_at.isoformat()}"
    return True, ""


def note_problem(message: str) -> str:
    """Why an approved note cannot go out as is, or "" when it can."""
    text = (message or "").strip()
    if not text:
        return "empty note"
    if len(text) > NOTE_LIMIT:
        return f"note is {len(text)} characters, LinkedIn allows {NOTE_LIMIT}"
    if any(d in text for d in DASHES):
        return "note contains a dash"
    return ""


def pick_next(people: list[dict], state: dict) -> tuple[dict | None, list[tuple[dict, str]]]:
    """The oldest approved person who can be sent, plus approved people to hold and why."""
    held = state.get("held") or {}
    to_hold: list[tuple[dict, str]] = []
    choice = None
    for p in sorted(people, key=lambda x: x.get("updated_at") or ""):
        if p.get("status") != "approved" or p.get("id") in held:
            continue
        if "linkedin.com/in/" not in (p.get("linkedin_url") or ""):
            continue  # email people go through preview_email and send_email, not this sender
        problem = note_problem(p.get("message") or "")
        if problem:
            to_hold.append((p, problem))
            continue
        if choice is None:
            choice = p
    return choice, to_hold


def begin(state: dict, person: dict, now: datetime) -> dict:
    state["in_flight"] = {"id": person["id"], "name": person.get("name"), "started": now.isoformat()}
    return state


def recover_crash(state: dict) -> dict | None:
    """A send that started and never recorded a result is held, never retried."""
    flight = state.get("in_flight")
    if not flight:
        return None
    state.setdefault("held", {})[flight["id"]] = "send started but no result was recorded; check the profile"
    state["in_flight"] = None
    return flight


def apply_result(state: dict, person: dict | None, result: dict, now: datetime,
                 settings: Settings, rng: random.Random | None = None) -> tuple[dict, dict]:
    """Fold one browser result into the state. Returns (state, outcome).

    outcome keys: kind, action (sent|retry|hold|pause|stop|skip), alert (bool), reason.
    """
    rng = rng or random.Random()
    kind = result.get("kind") or "error"
    reason = result.get("detail") or kind
    pid = (person or {}).get("id")
    state["in_flight"] = None
    out = {"kind": kind, "reason": reason, "alert": False}

    if kind in DONE:
        if kind == "sent":
            state.setdefault("sends", []).append(now.isoformat())
        state["sends"] = [s for s in state.get("sends") or []
                          if _dt(s) and now - _dt(s) < timedelta(days=8)]
        gap = rng.randint(settings.gap_min, settings.gap_max)
        state["next_at"] = (now + timedelta(minutes=gap)).isoformat()
        state["infra_streak"] = 0
        state["selector_streak"] = 0
        state["selector_people"] = []
        out.update(action="sent", gap_minutes=gap)
    elif kind in INFRA:
        state["infra_streak"] = int(state.get("infra_streak") or 0) + 1
        out.update(action="skip", alert=state["infra_streak"] >= INFRA_ALERT_STREAK)
    elif kind in PAUSE_24H:
        until = now + timedelta(hours=24)
        state["breaker"] = {"state": "paused", "reason": reason, "until": until.isoformat()}
        out.update(action="pause", alert=True)
    elif kind in STOP:
        state["breaker"] = {"state": "stopped", "reason": reason, "until": None}
        out.update(action="stop", alert=True)
    elif kind in SELECTOR:
        seen = state.setdefault("selector_people", [])
        if pid and pid in seen:
            state.setdefault("held", {})[pid] = f"selector failed twice: {reason}"
            out.update(action="hold", alert=True)
        else:
            if pid:
                seen.append(pid)
            out.update(action="retry")
        state["selector_streak"] = len(set(seen))
        if state["selector_streak"] >= SELECTOR_STOP_STREAK:
            state["breaker"] = {"state": "stopped", "reason": f"LinkedIn page changed? {reason}", "until": None}
            out.update(action="stop", alert=True)
        state["infra_streak"] = 0
    else:  # HOLD and anything unknown: never retried automatically
        if pid:
            state.setdefault("held", {})[pid] = reason
        state["infra_streak"] = 0
        out.update(action="hold", alert=kind in ("unclear", "identity_mismatch") or kind not in HOLD)
    return state, out


def clear(state: dict, held_ids: list[str] | None = None) -> dict:
    """Harsh checked LinkedIn: close the stop switch and reset the streaks."""
    state["breaker"] = {"state": "closed", "reason": "", "until": None}
    state["infra_streak"] = 0
    state["selector_streak"] = 0
    state["selector_people"] = []
    for pid in held_ids or []:
        (state.get("held") or {}).pop(pid, None)
    return state


def health_markdown(state: dict, events: list[dict], now: datetime, settings: Settings) -> str:
    """The outreach health section for the daily digest."""
    ok, why = linkedin_ok(state, now)
    day = now - timedelta(hours=24)
    recent = [e for e in events if (_dt(e.get("at")) or now) >= day]
    sent = [e for e in recent if e.get("action") == "sent" and e.get("kind") == "sent"]
    problems = [e for e in recent if e.get("action") in ("skip", "hold", "pause", "stop", "retry")]
    lines = ["## Outreach sender health", ""]
    lines.append(f"- LinkedIn: {'running' if ok else why}")
    lines.append(f"- Sent in the last 24 hours: {len(sent)} (daily cap {settings.daily_cap}, "
                 f"hours {settings.start_hour}:00 to {settings.end_hour}:00)")
    if state.get("infra_streak"):
        lines.append(f"- Ego Lite or API failures in a row: {state['infra_streak']}")
    for e in problems[-10:]:
        lines.append(f"- {e.get('at', '')[:16]} {e.get('name') or ''}: {e.get('kind')}, {e.get('reason')}")
    held = state.get("held") or {}
    if held:
        lines += ["", "### Needs Harsh (held, never sent automatically)", ""]
        lines += [f"- {pid}: {why}" for pid, why in held.items()]
    return "\n".join(lines) + "\n"


def read_events(path: Path | None = None, limit: int = 500) -> list[dict]:
    path = path or EVENTS_PATH
    try:
        rows = path.read_text(encoding="utf-8").splitlines()[-limit:]
    except OSError:
        return []
    out = []
    for r in rows:
        try:
            out.append(json.loads(r))
        except ValueError:
            continue
    return out
