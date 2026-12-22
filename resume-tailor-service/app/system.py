"""Dashboard Settings tab: funnel stats, connection checks and the telemetry summary."""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import time
from collections import Counter
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, Body, Header, HTTPException

from app import (
    agent_health,
    agent_runs,
    doc_store,
    job_store,
    people_store,
    research_store,
    telemetry,
)
from app.search import _require_dashboard

router = APIRouter()

REPO = Path(__file__).resolve().parents[2]
_AI_USAGE = REPO / "logs" / "ai-usage.json"
_AI_POLICY = REPO / "tools" / "ai-meter" / "policy.json"
_CLAUDE_USAGE = Path(__file__).resolve().parents[1] / "data" / "claude_usage.json"
_CODEX_SESSIONS = Path.home() / ".codex" / "sessions"
_STARTED_AT = datetime.now(timezone.utc)

_POST_APPLY = {"applied", "outreach", "interview", "offer", "rejected"}
_PRE_APPLY = {"discovered", "researching", "ready", "applying"}
# Dossier sources are free text ("Ashby (clean-ats broad)", "Company ATS (Lever)").
_SOURCE_GROUPS = (
    ("linkedin", "LinkedIn"), ("wellfound", "Wellfound"), ("combinator", "YC"),
    ("startup", "YC"), ("yc", "YC"), ("ashby", "Ashby"), ("greenhouse", "Greenhouse"),
    ("lever", "Lever"), ("himalayas", "Remote boards"), ("remot", "Remote boards"),
    ("jobicy", "Remote boards"), ("nomads", "Remote boards"), ("hacker", "Hacker News"),
    ("a16z", "a16z"), ("indeed", "Indeed"),
)
_WEEKS = 12
# Even the narrow read hits Postgres on every page load, so keep it for a minute.
_STATS_TTL = 60
_stats_cache: dict = {"at": 0.0, "value": None}


def _source_group(source: str) -> str:
    lowered = source.lower()
    for needle, label in _SOURCE_GROUPS:
        if needle in lowered:
            return label
    return "Other"


def _applied_at(job: dict) -> str:
    for activity in job.get("activities") or []:
        if activity.get("kind") == "applied":
            return activity.get("occurred_at") or activity.get("created_at") or ""
    return job.get("updated_at") or ""


def funnel(jobs: list[dict], today: date | None = None) -> dict:
    """Counts for the Settings tab from `job_store.report_rows()`. "Heard back" means an
    interview or assessment was logged at any point, so a role that was later rejected
    still counts as a response."""
    today = today or datetime.now(timezone.utc).date()
    first_week = today - timedelta(days=today.weekday(), weeks=_WEEKS - 1)
    weekly = {first_week + timedelta(weeks=n): 0 for n in range(_WEEKS)}
    by_source: dict[str, Counter] = {}
    by_fit: dict[int, Counter] = {}
    totals: Counter = Counter()

    for job in jobs:
        status = job.get("status") or ""
        kinds = {activity.get("kind") for activity in job.get("activities") or []}
        applied = status in _POST_APPLY or "applied" in kinds
        responded = applied and (status in ("interview", "offer") or "interview" in kinds)
        row = Counter(
            tracked=1, applied=applied, responded=responded,
            rejected=applied and status == "rejected",
            waiting=applied and not responded and status in ("applied", "outreach"),
            strong_unapplied=(job.get("fit_score") or 0) >= 8 and status in _PRE_APPLY,
        )
        totals += row
        if job.get("fit_score"):
            by_fit.setdefault(job["fit_score"], Counter()).update(row)
        if applied:
            by_source.setdefault(_source_group(job.get("source") or ""), Counter()).update(row)
            try:
                day = datetime.fromisoformat(_applied_at(job)).date()
            except ValueError:
                continue
            week = day - timedelta(days=day.weekday())
            if week in weekly:
                weekly[week] += 1

    def rate(row: Counter) -> float | None:
        return round(row["responded"] / row["applied"], 3) if row["applied"] else None

    return {
        "totals": {
            "dossiers": len(jobs),
            "applied": totals["applied"],
            "responded": totals["responded"],
            "rejected": totals["rejected"],
            "waiting": totals["waiting"],
            "response_rate": rate(totals),
        },
        "by_status": dict(Counter(job.get("status") for job in jobs)),
        "by_source": sorted(
            (
                {"source": source, "applied": row["applied"], "responded": row["responded"],
                 "rejected": row["rejected"], "response_rate": rate(row)}
                for source, row in by_source.items()
            ),
            key=lambda item: -item["applied"],
        ),
        "by_fit": [
            {"fit": fit, "tracked": row["tracked"], "applied": row["applied"],
             "responded": row["responded"], "response_rate": rate(row)}
            for fit, row in sorted(by_fit.items(), reverse=True)
        ],
        "weekly": [{"week": week.isoformat(), "applied": count} for week, count in weekly.items()],
        "backlog": {"strong_unapplied": totals["strong_unapplied"]},
    }


def _codex_limits(sessions_dir: Path = _CODEX_SESSIONS) -> dict | None:
    if not sessions_dir.is_dir():
        return None
    try:
        files = sorted(sessions_dir.rglob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return None
    for path in files[:30]:
        try:
            lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue
        for line in reversed(lines[-150:]):
            if "rate_limits" not in line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            rl = (obj.get("payload") or {}).get("rate_limits")
            if not isinstance(rl, dict) or not rl.get("primary"):
                continue
            primary = rl.get("primary") or {}
            secondary = rl.get("secondary") or {}

            def _fmt_reset(epoch: object) -> str | None:
                if not isinstance(epoch, (int, float)):
                    return None
                return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()

            return {
                "plan": rl.get("plan_type"),
                "five_hour": {
                    "used_pct": primary.get("used_percent"),
                    "resets_at": _fmt_reset(primary.get("resets_at")),
                },
                "weekly": {
                    "used_pct": secondary.get("used_percent"),
                    "resets_at": _fmt_reset(secondary.get("resets_at")),
                } if secondary else None,
                "updated_at": obj.get("timestamp"),
            }
    return None


def parse_claude_usage(text: str) -> dict | None:
    """Parse pasted Claude Code `/usage` output into 5-hour and weekly percentages."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    pct_re = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*used", re.IGNORECASE)
    reset_re = re.compile(r"Resets?\s+(.+)", re.IGNORECASE)

    def _extract(section_keys: tuple[str, ...]) -> dict | None:
        for idx, line in enumerate(lines):
            low = line.lower()
            if any(key in low for key in section_keys):
                window = lines[idx : idx + 5]
                pct = None
                reset = None
                for item in window:
                    if pct is None:
                        m = pct_re.search(item)
                        if m:
                            pct = float(m.group(1))
                    if reset is None:
                        r = reset_re.search(item)
                        if r:
                            reset = r.group(1).strip()
                if pct is not None:
                    return {"used_pct": pct, "resets_text": reset}
        return None

    five_hour = _extract(("current session", "5-hour", "5 hour", "session"))
    weekly = _extract(("current week", "weekly", "week (all"))
    if five_hour is None and weekly is None:
        # Fallback: pick first two `% used` lines in order.
        matches = [float(m.group(1)) for line in lines if (m := pct_re.search(line))]
        if not matches:
            return None
        five_hour = {"used_pct": matches[0], "resets_text": None}
        weekly = {"used_pct": matches[1], "resets_text": None} if len(matches) > 1 else None
    return {
        "five_hour": five_hour,
        "weekly": weekly,
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def _claude_limits(path: Path = _CLAUDE_USAGE) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _with_gemini_keys(rows: list[dict]) -> list[dict]:
    """Show the Gemini key pool on the existing Gemini row, so the Settings and Activity tabs
    need no new panel: how many keys are ready and when a resting one is back."""
    keys = agent_runs.gemini_status()
    if not keys:
        return rows
    ready = sum(1 for k in keys if k["state"] == "ready")
    resting = [k for k in keys if k["state"] == "resting"]
    soonest = min((k["seconds_left"] for k in resting), default=0)
    if ready:
        label, status = f"{ready} of {len(keys)} keys ready", "ok"
        detail = f"{len(resting)} resting, back in {soonest}s" if resting else "Rotating between keys"
    else:
        label, status = "All keys resting", "blocked"
        detail = f"Back in {soonest}s ({', '.join(k['key'] for k in resting)})"
    return [{**row, "label": label, "detail": detail, "status": status} if row["tool"] == "gemini" else row
            for row in rows]


def _ai_usage() -> dict | None:
    try:
        usage = json.loads(_AI_USAGE.read_text(encoding="utf-8"))
        budgets = json.loads(_AI_POLICY.read_text(encoding="utf-8")).get("budgets", {})
    except (OSError, ValueError):
        usage, budgets = {}, {}

    merged: dict[str, dict] = {}
    for name, spend in (usage.get("providers") or {}).items():
        canon = "cursor" if name == "cursor-ide" else name
        row = merged.setdefault(canon, {"provider": canon, "day": 0.0, "week": 0.0, "calls_day": 0,
                                       "day_budget": budgets.get(canon, {}).get("day"),
                                       "week_budget": budgets.get(canon, {}).get("week")})
        row["day"] += float(spend.get("day", 0) or 0)
        row["week"] += float(spend.get("week", 0) or 0)
        row["calls_day"] += int(spend.get("calls_day", 0) or 0)

    providers = [row for row in merged.values() if row["week"] or row["calls_day"] or row["provider"] in budgets]
    return {
        "generated_at": usage.get("generated_at"),
        "providers": providers,
        "agents": _with_gemini_keys(agent_health.agent_health(agent_runs.LOG_DIR)),
        "limits": {
            "codex": _codex_limits(),
            "claude": _claude_limits(),
        },
    }


# What the Today panel counts, in display order, and which of those it lists one by one.
_TODAY_KINDS = ("applied", "outreach", "email_sent", "reply", "interview", "research", "decision", "generated")
_TODAY_LISTED = {"applied", "outreach", "email_sent", "reply", "interview"}


def today_summary(jobs: list[dict], runs: list[dict], today: date | None = None) -> dict:
    """Everything logged since local midnight: dossier events by kind, the newest of the ones
    that matter listed with their company, and how the agent runs ended. The dossier store is
    the log, so this only reads it."""
    today = today or datetime.now().astimezone().date()
    counts: Counter = Counter()
    items: list[dict] = []
    for job in jobs:
        for activity in job.get("activities") or []:
            moment = activity.get("occurred_at") or activity.get("created_at") or ""
            try:
                stamp = datetime.fromisoformat(moment.replace("Z", "+00:00"))
            except ValueError:
                continue
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            if stamp.astimezone().date() != today:
                continue
            kind = activity.get("kind") or ""
            counts[kind] += 1
            if kind in _TODAY_LISTED:
                items.append({"kind": kind, "company": job.get("company") or "", "role": job.get("role") or "",
                              "title": activity.get("title") or "", "at": stamp.isoformat()})
    items.sort(key=lambda item: item["at"], reverse=True)
    ended: Counter = Counter()
    by_tool: Counter = Counter()
    for run in runs:
        try:
            changed = datetime.fromisoformat(str(run.get("updated") or "")).astimezone().date()
        except ValueError:
            continue
        if changed == today:
            ended[run.get("status") or ""] += 1
            if run.get("status") == "completed":
                by_tool[run.get("tool") or "unknown"] += 1
    return {
        "date": today.isoformat(),
        "counts": {kind: counts[kind] for kind in _TODAY_KINDS},
        "items": items[:60],
        "runs": {"completed": ended["completed"], "blocked": ended["blocked"],
                 "running": ended["running"] + ended["queued"], "by_tool": dict(by_tool)},
    }


def _stats() -> dict:
    jobs = job_store.report_rows()
    value = funnel(jobs)
    from app import workflows  # late: workflows imports the agent modules this one already pulls in
    try:
        value["today"] = today_summary(jobs, workflows.recent())
    except Exception:  # the Today panel must never take the whole stats page down
        value["today"] = None
    value["backlog"]["research_new"] = len(research_store.list_items(None, "new"))
    value["people"] = dict(Counter(person.status for person in people_store.load_people()))
    value["ai_usage"] = _ai_usage()
    value["service"] = {
        "started_at": _STARTED_AT.isoformat(timespec="seconds"),
        "database": "Postgres" if doc_store.sql_backend_from_env() else "local JSON files",
    }
    value["generated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return value


@router.get("/api/system/stats")
def stats(refresh: bool = False) -> dict:
    if refresh or _stats_cache["value"] is None or time.monotonic() - _stats_cache["at"] > _STATS_TTL:
        _stats_cache.update(at=time.monotonic(), value=_stats())
        return _stats_cache["value"]
    return {**_stats_cache["value"], "ai_usage": _ai_usage()}


@router.post("/api/system/claude-usage")
def save_claude_usage(
    payload: dict = Body(...),
    x_job_machine: str | None = Header(default=None),
) -> dict:
    _require_dashboard(x_job_machine)
    text = str(payload.get("text") or "")
    parsed = parse_claude_usage(text)
    if parsed is None:
        raise HTTPException(
            status_code=422,
            detail="Could not find any `% used` lines in the pasted /usage text.",
        )
    _CLAUDE_USAGE.parent.mkdir(parents=True, exist_ok=True)
    _CLAUDE_USAGE.write_text(json.dumps(parsed, indent=2), encoding="utf-8")
    _stats_cache.update(at=0.0, value=None)
    return parsed


@router.get("/api/system/telemetry")
def telemetry_summary() -> dict:
    return telemetry.summary()


# --- connection checks -------------------------------------------------------------
# Each check returns (status, detail) with status ok, warn or fail. None of them spends
# a model call or a search credit, and none writes anything.

# launchd starts the service with a minimal PATH, so look in the usual install dirs.
_PATH = os.pathsep.join([*agent_runs._EXTRA_PATHS, "/Library/TeX/texbin", os.environ.get("PATH", "")])


def _cli(command: list[str], timeout: int = 20) -> tuple[int | None, str]:
    """Run a CLI and return (exit code, first line of output); code is None if missing."""
    binary = shutil.which(command[0], path=_PATH)
    if binary is None:
        return None, f"{command[0]} is not installed or not on PATH"
    proc = subprocess.run(
        [binary, *command[1:]], capture_output=True, text=True, timeout=timeout,
        stdin=subprocess.DEVNULL,
    )
    lines = [line.strip() for line in (proc.stdout + "\n" + proc.stderr).splitlines() if line.strip()]
    return proc.returncode, lines[0][:200] if lines else ""


def _cli_check(command: list[str], logged_out: str = "") -> tuple[str, str]:
    code, line = _cli(command)
    if code is None:
        return "fail", line
    if code != 0 or (logged_out and logged_out in line.lower()):
        return "fail", line or f"exit {code}"
    return "ok", line


def _check_database() -> tuple[str, str]:
    count = len(job_store.list_summaries())
    if doc_store.sql_backend_from_env() is None:
        return "warn", f"{count} dossiers in local JSON files; DATABASE_URL is not set"
    return "ok", f"Postgres answered, {count} dossiers"


def _age(moment: datetime) -> str:
    minutes = int((datetime.now(timezone.utc) - moment).total_seconds() // 60)
    if minutes < 120:
        return f"{minutes} minutes ago"
    return f"{minutes // 60} hours ago" if minutes < 48 * 60 else f"{minutes // 1440} days ago"


def _check_ai_meter() -> tuple[str, str]:
    try:
        generated = datetime.fromisoformat(json.loads(_AI_USAGE.read_text())["generated_at"])
    except (OSError, ValueError, KeyError):
        return "fail", "logs/ai-usage.json is missing or unreadable"
    stale = datetime.now(timezone.utc) - generated > timedelta(minutes=15)
    return ("warn" if stale else "ok"), f"Usage refreshed {_age(generated)}" + (
        "; the meter should refresh every 5 minutes" if stale else ""
    )


def _check_mail_sync() -> tuple[str, str]:
    runs = sorted((REPO / "session-artifacts").glob("mail-sync-*/events.json"))
    if not runs:
        return "warn", "No mail sync has run; see prompts/mail-sync.md"
    ran = datetime.fromtimestamp(runs[-1].stat().st_mtime, tz=timezone.utc)
    stale = datetime.now(timezone.utc) - ran > timedelta(days=3)
    return ("warn" if stale else "ok"), f"Last mail sync {_age(ran)}" + (
        "; outcomes in the inbox may be missing from the dossiers" if stale else ""
    )


def _check_telemetry() -> tuple[str, str]:
    state = telemetry.summary()
    if not state["enabled"]:
        return "warn", "Tracing is off (OTEL_SDK_DISABLED)"
    endpoint = state["exporter"]
    if not endpoint:
        return "ok", (
            f"Tracing on, {state['buffered']} spans kept in memory. "
            "Set OTEL_EXPORTER_OTLP_ENDPOINT to also export them."
        )
    target = urlsplit(endpoint)
    port = target.port or (443 if target.scheme == "https" else 80)
    try:
        socket.create_connection((target.hostname, port), timeout=5).close()
    except OSError as error:
        return "fail", f"Collector at {target.hostname}:{port} did not accept a connection: {error}"
    return "ok", f"Exporting to {target.hostname}:{port}"


def _check_latex_workspace() -> tuple[str, str]:
    from app import dashboard, render
    from app.bank import load_bank
    from app.models import TailoredResumeMeta

    service_dir = Path(__file__).resolve().parent.parent
    cls_file = service_dir / "templates" / "resume.cls"
    tpl_file = service_dir / "templates" / "resume_template.tex.jinja"
    if not cls_file.is_file() or not tpl_file.is_file():
        return "fail", "Missing templates/resume.cls or resume_template.tex.jinja"
    canonical = REPO / "resume.pdf"
    if not canonical.is_file():
        return "fail", "Canonical resume.pdf not found in repo root"
    bank = load_bank(service_dir / "content" / "resume_bank.yaml")
    ver = render.verify_compiled_pdf(canonical, bank)
    if ver["pages"] != 1:
        return "fail", f"Canonical resume.pdf is {ver['pages']} pages (must be 1)"
    total, approved_n = 0, 0
    if dashboard.OUTPUT_DIR.is_dir():
        for child in dashboard.OUTPUT_DIR.iterdir():
            meta_path = child / "meta.json"
            if not child.is_dir() or not meta_path.is_file():
                continue
            try:
                meta = TailoredResumeMeta.model_validate_json(meta_path.read_text(encoding="utf-8"))
                total += 1
                if meta.approved:
                    approved_n += 1
            except (OSError, ValueError):
                continue
    if not ver["ats_ok"]:
        failed = [k for k, ok in ver["ats_checks"].items() if not ok]
        return "warn", f"Canonical resume.pdf ATS check warning ({', '.join(failed)}); {total} tailored ({approved_n} approved)"
    return "ok", f"Canonical 1p ATS-verified; {total} tailored ({approved_n} approved)"


def _check_free_quotas() -> tuple[str, str]:
    from app.pipeline import config, quotas

    llm_keys = ("GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY")
    optional_keys = (("JINA_API_KEY", "JINA"), ("GITHUB_TOKEN", "GITHUB"))
    present: list[str] = []
    has_llm = False
    for key_env in llm_keys:
        found = config.env_keys(key_env)
        if found:
            has_llm = True
            label = key_env.replace("_API_KEY", "")
            present.append(f"{label} ({len(found)} keys)" if len(found) > 1 else label)
    for key_env, label in optional_keys:
        if os.environ.get(key_env, "").strip():
            present.append(label)
    snap = quotas.snapshot()
    capped = [name for name, row in snap.items() if not row.get("allowed")]
    if not has_llm:
        return "warn", "No free SDK LLM key set (GEMINI/GROQ/OPENROUTER)"
    if capped:
        return "warn", f"Keys set: {', '.join(present)}; capped/cooling: {', '.join(capped)}"
    return "ok", f"Keys set: {', '.join(present)}; all {len(snap)} quota buckets healthy"


def _check_hybrid_node() -> tuple[str, str]:
    from app import auth

    mode_label = "Bearer auth ON" if auth.configured_token() else "Local loopback mode"
    targets = [
        ("Crawl4AI", os.environ.get("CRAWL4AI_URL", "").strip()),
        ("SearXNG", os.environ.get("SEARXNG_URL", "").strip()),
    ]
    configured = [(name, url) for name, url in targets if url]
    if not configured:
        return "ok", f"{mode_label}; sidecars unset (using httpx/Jina)"
    down: list[str] = []
    up: list[str] = []
    for name, url in configured:
        parts = urlsplit(url)
        port = parts.port or (443 if parts.scheme == "https" else 80)
        try:
            socket.create_connection((parts.hostname, port), timeout=3).close()
            up.append(name)
        except OSError:
            down.append(f"{name} ({parts.hostname}:{port})")
    if down:
        return "fail", f"{mode_label}; unreachable: {', '.join(down)}"
    return "ok", f"{mode_label}; sidecars reachable: {', '.join(up)}"


CHECKS: dict[str, tuple[str, str, Callable[[], tuple[str, str]]]] = {
    "database": ("Dossier database", "Reads the dossier index from local Postgres.", _check_database),
    "latex-workspace": ("LaTeX resume workspace", "Checks resume.cls, Jinja template, canonical resume.pdf (1p + ATS Unicode), and tailored artifacts.", _check_latex_workspace),
    "free-quotas": ("$0 free-tier quotas", "Active free LLM/search keys and 90% quota guard state.", _check_free_quotas),
    "hybrid-node": ("Hybrid node & sidecars", "Mac/VPS bearer auth state and Crawl4AI / SearXNG sidecar reachability.", _check_hybrid_node),
    "claude": ("Claude CLI", "Kit and resume generation run through it. Checks it is installed.",
               lambda: _cli_check(["claude", "--version"])),
    "cursor": ("Cursor CLI", "Runs the research and triage agents. Checks the login.",
               lambda: _cli_check(["cursor-agent", "status"], logged_out="not logged in")),
    "codex": ("Codex CLI", "Fallback agent. Checks the login.",
              lambda: _cli_check(["codex", "login", "status"], logged_out="not logged in")),
    "pdflatex": ("pdflatex", "Compiles tailored resumes.", lambda: _cli_check(["pdflatex", "--version"])),
    "ai-meter": ("AI usage meter", "logs/ai-usage.json, which routes work between tools.", _check_ai_meter),
    "mail-sync": ("Mail sync", "When email outcomes were last written to dossiers.", _check_mail_sync),
    "telemetry": ("OpenTelemetry", "Tracing state and the collector, when one is set.", _check_telemetry),
}


@router.get("/api/system/connections")
def connections() -> list[dict]:
    return [{"id": key, "label": label, "what": what} for key, (label, what, _) in CHECKS.items()]


@router.post("/api/system/connections/{check_id}/check")
def check_connection(check_id: str, x_job_machine: str | None = Header(default=None)) -> dict:
    _require_dashboard(x_job_machine)
    if check_id not in CHECKS:
        raise HTTPException(status_code=404, detail="unknown connection check")
    started = time.monotonic()
    with telemetry.span("connection.check", check=check_id) as current:
        try:
            status, detail = CHECKS[check_id][2]()
        except subprocess.TimeoutExpired:
            status, detail = "fail", "Timed out"
        except Exception as error:  # a failing check is the result, not a server error
            status, detail = "fail", f"{type(error).__name__}: {error}"[:300]
        current.set_attribute("check.status", status)
    return {"id": check_id, "status": status, "detail": detail,
            "ms": round((time.monotonic() - started) * 1000)}
