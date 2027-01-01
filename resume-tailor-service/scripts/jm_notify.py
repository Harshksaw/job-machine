"""Mac notifications when something is waiting on Harsh, so he can step in while it is fresh.

Harsh asked (2027-01-01) for a ping instead of finding handoffs in the status report. Two
signals, checked every minute by launchd (com.jobmachine.notify):

1. An Ego Lite TaskSpace with ownership agentDelegatedToUser: an agent filled a form and handed
   it over (CAPTCHA, code, last answers, Submit). Clicking the notification brings Ego Lite to the
   front; the space id and name are in the text so he can pick it from the space list.
2. A blocked workflow whose detail says it needs him (needs_user_input, a CAPTCHA, a code, a
   login) and names no handed off space. Clicking opens the dashboard.

Each space or workflow is announced once (logs/notify-state.json). While any space is still
waiting, one summary reminder goes out every JM_NOTIFY_REMIND_H hours (default 3). The first run
sends one summary of what is already waiting instead of a ping per item. ~/.jm-notify-off stops it.

  .venv/bin/python scripts/jm_notify.py            check and notify
  .venv/bin/python scripts/jm_notify.py --dry-run  print what it would send
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / "logs" / "notify-state.json"
OFF = Path.home() / ".jm-notify-off"
DASHBOARD = "http://127.0.0.1:8420/"
EGO_BUNDLE = "com.citrolabs.ego.lite"
NOTIFIER = shutil.which("terminal-notifier") or "/opt/homebrew/bin/terminal-notifier"

NEEDS_HARSH = re.compile(
    r"needs_user_input|captcha|verification code|harsh (?:must|needs|to)|for harsh|"
    r"his (?:call|answer|words)|two.?factor|\b2fa\b|adp code",
    re.I,
)
# Blocks nobody can fix by stepping in: left to the status report.
DEAD_END = re.compile(
    r"posting is closed|page not found|\b404\b|\b503\b|in office|already applied|"
    r"no application form|fit score is \d, below|closed or already applied",
    re.I,
)
SPACE_REF = re.compile(r"space(?:\s*id)?\s*[\"'(]?\s*(\d{2,5})", re.I)


def reason(text: str, limit: int = 140) -> str:
    """The sentence of a workflow detail that says what Harsh has to do, else its opening."""
    text = " ".join((text or "").split())
    sentences = re.split(r"(?<=[.!?])\s+", text)
    pick = ""
    for pattern in (r"harsh (?:must|needs|to)|needs_user_input|captcha", r"confirm|answer|code|sign in"):
        pick = next((s for s in sentences if re.search(pattern, s, re.I)), "")
        if pick:
            break
    out = pick or text
    return out if len(out) <= limit else out[: limit - 1].rstrip() + "…"


def workflow_text(w: dict | None) -> str:
    if not w:
        return ""
    parts = [str(w.get("detail") or "")]
    parts += [str(e.get("detail") or "") for e in (w.get("events") or [])[-3:]]
    return "\n".join(parts)


def spaces_in(text: str) -> set[int]:
    return {int(m) for m in SPACE_REF.findall(text or "")}


def needs_harsh(w: dict) -> bool:
    if w.get("status") != "blocked":
        return False
    return bool(NEEDS_HARSH.search(workflow_text(w))) and not DEAD_END.search(str(w.get("detail") or ""))


def _short(name: str) -> str:
    return re.sub(r"^(?:apply|quick fill|research)\s+", "", name, flags=re.I).strip()


CLOSED_JOB = {"applied", "interview", "skipped", "archived", "rejected", "offer"}


def latest_per_job(workflows: list[dict], job_status: dict[str, str]) -> list[dict]:
    """Newest workflow of each open dossier: an older block a later run already moved past,
    or a dossier already applied or closed, needs nobody."""
    seen: set[str] = set()
    out = []
    for w in sorted(workflows, key=lambda w: w.get("updated") or "", reverse=True):
        job = w.get("job_id") or w["id"]
        if job in seen:
            continue
        seen.add(job)
        if job_status.get(job, "") not in CLOSED_JOB:
            out.append(w)
    return out


def plan(spaces: list[dict], workflows: list[dict], state: dict, now: float, remind_h: float,
         job_status: dict[str, str] | None = None) -> tuple[list[dict], dict]:
    """Return the notifications to send and the new state. Pure, so it is tested."""
    waiting = [s for s in spaces if s.get("ownership") == "agentDelegatedToUser" and s.get("name")]
    waiting_ids = {s["id"] for s in waiting}
    seen_spaces = set(state.get("spaces", []))
    seen_wf = set(state.get("workflows", []))
    first = not state
    newest = sorted(workflows, key=lambda w: w.get("updated") or "", reverse=True)
    key = lambda w: f'{w["id"]}@{w.get("updated")}'  # noqa: E731

    def owner_of(space: dict) -> dict | None:
        return next((w for w in newest if space["id"] in spaces_in(workflow_text(w))
                     or space["name"] in workflow_text(w)), None)

    # a space whose dossier is already applied or closed waits on nobody (Harsh can close it)
    status = job_status or {}
    waiting = [s for s in waiting if status.get((owner_of(s) or {}).get("job_id", ""), "") not in CLOSED_JOB]
    waiting_ids = {s["id"] for s in waiting}
    new_spaces = [s for s in waiting if s["id"] not in seen_spaces]
    blocked: dict[str, dict] = {}
    for w in latest_per_job(workflows, job_status or {}):
        if needs_harsh(w) and key(w) not in seen_wf and not (spaces_in(workflow_text(w)) & waiting_ids):
            blocked.setdefault(w["id"], w)

    out: list[dict] = []
    if first:
        names = [_short(s["name"]) for s in waiting] + [w.get("company", "") for w in blocked.values()]
        if names:
            n = {"title": f"Job Machine: {len(names)} waiting on you", "subtitle": "Ego Lite spaces and answers",
                 "message": ", ".join(names)[:200], "group": "jm-summary"}
            n.update({"activate": EGO_BUNDLE} if waiting else {"open": DASHBOARD})
            out.append(n)
    else:
        for s in new_spaces:
            w = owner_of(s)
            out.append({"title": f"Job Machine: {(w or {}).get('company') or _short(s['name'])}",
                        "subtitle": f"Ego Lite space {s['id']} handed to you",
                        "message": reason(workflow_text(w)) if w else s["name"],
                        "activate": EGO_BUNDLE, "group": f"jm-space-{s['id']}"})
        for w in blocked.values():
            out.append({"title": f"Job Machine: {w.get('company', '')}", "subtitle": "Needs your answer (dashboard)",
                        "message": reason(workflow_text(w)), "open": DASHBOARD, "group": f"jm-wf-{w['id']}"})
        if waiting and not new_spaces and now - float(state.get("reminded", 0) or 0) >= remind_h * 3600:
            out.append({"title": f"Job Machine: {len(waiting)} spaces still waiting", "subtitle": "Reminder",
                        "message": ", ".join(_short(s["name"]) for s in waiting)[:200],
                        "activate": EGO_BUNDLE, "group": "jm-summary"})

    pinged = first or new_spaces or any(n["group"] == "jm-summary" for n in out)
    new_state = {
        "spaces": sorted(waiting_ids),  # a space handed back again later is announced again
        "workflows": sorted(seen_wf | {key(w) for w in newest if needs_harsh(w)})[-500:],
        "reminded": now if pinged else state.get("reminded", now),
    }
    return out, new_state


def list_spaces() -> list[dict]:
    script = ("console.log('SPACES' + JSON.stringify((await listTaskSpaces())"
              ".map(s => ({id: s.id, name: s.name || '', ownership: s.ownership}))));")
    out = subprocess.run(["ego-browser", "nodejs"], input=script, text=True, capture_output=True, timeout=60)
    line = next((l for l in out.stdout.splitlines() if l.startswith("SPACES")), None)
    if line is None:
        raise RuntimeError("Ego Lite did not answer: " + (out.stderr or out.stdout)[:200])
    return json.loads(line[6:])


def list_workflows() -> list[dict]:
    base = os.environ.get("JM_NOTIFY_API", "http://127.0.0.1:8420")
    data = httpx.get(f"{base}/api/workflows", headers={"X-Job-Machine": "dashboard"}, timeout=30).json()
    return data if isinstance(data, list) else data.get("workflows", [])


def job_statuses() -> dict[str, str]:
    base = os.environ.get("JM_NOTIFY_API", "http://127.0.0.1:8420")
    jobs = httpx.get(f"{base}/api/jobs?limit=10000", headers={"X-Job-Machine": "dashboard"}, timeout=60).json()
    return {j["id"]: j.get("status", "") for j in jobs}


def send(n: dict) -> None:
    cmd = [NOTIFIER, "-title", n["title"], "-subtitle", n["subtitle"], "-message", n["message"] or " ",
           "-group", n["group"], "-sound", "Glass"]
    cmd += ["-activate", n["activate"]] if "activate" in n else ["-open", n["open"]]
    subprocess.run(cmd, capture_output=True, timeout=20)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if OFF.exists():
        return 0
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    try:
        spaces = list_spaces()
    except Exception as e:  # Ego Lite closed: still report blocked workflows
        print(f"notify: {e}", file=sys.stderr)
        spaces = []
    try:
        workflows = list_workflows()
        statuses = job_statuses()
    except Exception as e:
        print(f"notify: dashboard unreachable: {e}", file=sys.stderr)
        return 0
    notes, new_state = plan(spaces, workflows, state, time.time(), float(os.environ.get("JM_NOTIFY_REMIND_H", "3")),
                            statuses)
    for n in notes:
        print(time.strftime("%Y-%m-%d %H:%M:%S"), json.dumps(n))
        if not args.dry_run:
            send(n)
    if not args.dry_run:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(new_state))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
