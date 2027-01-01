"""Unified zero-LLM Mission Control monitor snapshot and Mac loop heartbeat store.

Persistence follows `app/mail/store.py`: Postgres via `doc_store` when `DATABASE_URL`
is set, otherwise `DATA_DIR / "monitor_heartbeats.json"` (tests and CI). Reads across
stores run sequentially and never nest transactions.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from app import doc_store, job_store
from app.mail import drafts as mail_drafts
from app.mail import send as mail_send
from app.mail import store as mail_store
from app.pipeline import config as config_module
from app.pipeline import reconciler, store, tasks, watcher, worker
from app.pipeline.models import now_iso

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
COLLECTION = "monitor_heartbeats"
MAC_DOC_ID = "mac_loop"
MAC_STALE_SECONDS = 1800  # 30 minutes
TRACKED_TASKS = (
    tasks.MAIL_SYNC,
    tasks.AUTO_CAPTURE,
    tasks.ATS_WATCHLIST,
    tasks.REMOTE_BOARDS,
    tasks.LIVENESS_SWEEP,
)

_LOCK = threading.RLock()
_JSON_BACKENDS: dict[Path, doc_store.JsonFileBackend] = {}
_BACKEND_OVERRIDE = None

_CACHE_TTL = 5.0
_CACHE_LOCK = threading.Lock()
_CACHE: tuple[float, dict] | None = None


def clear_cache() -> None:
    """Drop any cached monitor snapshot."""
    global _CACHE
    with _CACHE_LOCK:
        _CACHE = None


def _read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, items: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, indent=1), encoding="utf-8")
    tmp.replace(path)


def _store():
    backend = _BACKEND_OVERRIDE or doc_store.sql_backend_from_env()
    if backend is not None:
        return backend
    path = DATA_DIR / f"{COLLECTION}.json"
    with _LOCK:
        if path not in _JSON_BACKENDS:
            _JSON_BACKENDS[path] = doc_store.JsonFileBackend(
                lambda: _read(path), lambda items: _write(path, items), threading.RLock()
            )
        return _JSON_BACKENDS[path]


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def _age_seconds(value: str | None, now_ts: float) -> int | None:
    parsed = _parse_iso(value)
    if parsed is None:
        return None
    return max(0, int(now_ts - parsed.timestamp()))


def _clean_float(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


def _clean_int(value) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def record_heartbeat(payload: dict) -> dict:
    """Upsert the latest Mac autonomous loop heartbeat."""
    at = now_iso()
    doc = {
        "id": MAC_DOC_ID,
        "host": str(payload.get("host") or "").strip()[:80],
        "at": at,
        "cpu_pct": _clean_float(payload.get("cpu_pct")),
        "load_1m": _clean_float(payload.get("load_1m")),
        "ncpu": _clean_int(payload.get("ncpu")),
        "cpu_guard_paused": max(0, _clean_int(payload.get("cpu_guard_paused")) or 0),
        "linkedin_breaker": str(payload.get("linkedin_breaker") or "unknown").strip()[:40],
        "linkedin_reason": str(payload.get("linkedin_reason") or "").strip()[:240],
        "last_step": str(payload.get("last_step") or "").strip()[:120],
        "cycle_complete": bool(payload.get("cycle_complete", True)),
        "scrape_last_ok": (str(payload.get("scrape_last_ok")).strip()[:64] if payload.get("scrape_last_ok") else None),
    }
    with _store().transaction(COLLECTION) as tx:
        tx.put(doc, {"sort_key": at})
    clear_cache()
    return doc


def get_heartbeat(now: float | None = None) -> dict:
    """Return the latest Mac heartbeat enriched with age and staleness."""
    ts = now if now is not None else datetime.now(timezone.utc).timestamp()
    doc = _store().get(COLLECTION, MAC_DOC_ID)
    if not doc:
        return {
            "seen": False,
            "stale": True,
            "age_seconds": None,
            "host": "",
            "at": None,
            "cpu_pct": None,
            "load_1m": None,
            "ncpu": None,
            "cpu_guard_paused": 0,
            "linkedin_breaker": "unknown",
            "linkedin_reason": "",
            "last_step": "",
            "cycle_complete": False,
            "scrape_last_ok": None,
        }
    age = _age_seconds(doc.get("at"), ts)
    return {
        "seen": True,
        "stale": age is None or age > MAC_STALE_SECONDS,
        "age_seconds": age,
        "host": doc.get("host") or "",
        "at": doc.get("at"),
        "cpu_pct": doc.get("cpu_pct"),
        "load_1m": doc.get("load_1m"),
        "ncpu": doc.get("ncpu"),
        "cpu_guard_paused": int(doc.get("cpu_guard_paused") or 0),
        "linkedin_breaker": doc.get("linkedin_breaker") or "unknown",
        "linkedin_reason": doc.get("linkedin_reason") or "",
        "last_step": doc.get("last_step") or "",
        "cycle_complete": bool(doc.get("cycle_complete", False)),
        "scrape_last_ok": doc.get("scrape_last_ok"),
    }


def _live_summary(all_runs: list, ts: float) -> dict:
    running: list[dict] = []
    queued_by_pipeline = {"task": 0, "packet": 0, "outreach": 0, "other": 0}
    queued_total = 0

    for run in all_runs:
        if run.status == "queued":
            queued_total += 1
            if run.job_id.startswith("task:") or run.pipeline in TRACKED_TASKS:
                queued_by_pipeline["task"] += 1
            elif run.pipeline == "packet":
                queued_by_pipeline["packet"] += 1
            elif run.pipeline == "outreach":
                queued_by_pipeline["outreach"] += 1
            else:
                queued_by_pipeline["other"] += 1
            continue
        if run.status != "running":
            continue
        job = None if run.job_id.startswith("task:") else job_store.get_job(run.job_id)
        for name in run.order:
            state = run.steps.get(name)
            if state is not None and state.status == "running":
                running.append({
                    "run_id": run.id,
                    "job_id": run.job_id,
                    "company": job.company if job else "",
                    "role": job.role if job else run.job_id,
                    "pipeline": run.pipeline,
                    "step": name,
                    "adapter": state.adapter,
                    "started_at": state.started_at,
                    "elapsed_seconds": _age_seconds(state.started_at, ts),
                })
    return {
        "running": running,
        "queued_total": queued_total,
        "queued_by_pipeline": queued_by_pipeline,
    }


def _email_summary(all_runs: list, dt: datetime) -> dict:
    pacing = mail_send.pacing(now=dt)
    try:
        drafts = mail_drafts.list_drafts()
    except Exception:
        drafts = []
    draft_counts = {"draft": 0, "sent": 0, "total": len(drafts)}
    for draft in drafts:
        status = getattr(draft, "status", "draft")
        draft_counts[status] = draft_counts.get(status, 0) + 1

    try:
        mail_state = mail_store.get_state()
    except Exception:
        mail_state = {}
    try:
        events = mail_store.list_events(limit=200)
    except Exception:
        events = []

    interviews = 0
    waiting_on_harsh = 0
    held = 0
    recent_needs_harsh: list[dict] = []
    for event in events:
        outcome = str(event.get("outcome") or "").lower()
        status = str(event.get("status") or "").lower()
        is_interview = outcome in ("interview", "assessment", "offer")
        is_held = status == "held"
        is_waiting = is_interview or is_held
        if is_interview:
            interviews += 1
        if is_held:
            held += 1
        if is_waiting:
            waiting_on_harsh += 1
            if len(recent_needs_harsh) < 5:
                recent_needs_harsh.append({
                    "id": event.get("id") or "",
                    "job_id": event.get("dossier_id") or "",
                    "company": event.get("company") or "",
                    "role": event.get("role") or "",
                    "outcome": event.get("outcome") or "",
                    "status": event.get("status") or "",
                    "subject": str(event.get("subject") or "")[:120],
                    "received_at": event.get("date") or "",
                })

    task_id = tasks.task_job_id(tasks.MAIL_SYNC)
    sync_runs = [run for run in all_runs if run.job_id == task_id]
    latest_sync = None
    if sync_runs:
        newest = max(sync_runs, key=lambda r: r.created_at or "")
        report_step = newest.steps.get("mail_report")
        latest_sync = {
            "id": newest.id,
            "status": newest.status,
            "created_at": newest.created_at,
            "terminal_reason": newest.terminal_reason or "",
            "report": report_step.output if report_step else None,
        }

    return {
        "pacing": pacing,
        "drafts": draft_counts,
        "mail_sync": {
            "state": mail_state,
            "latest_run": latest_sync,
            "interviews": interviews,
            "held": held,
            "waiting_on_harsh": waiting_on_harsh,
            "recent_needs_harsh": recent_needs_harsh,
        },
    }


def _tasks_summary(all_runs: list, cfg, ts: float) -> list[dict]:
    latest_by_task: dict[str, object] = {}
    for run in all_runs:
        if not run.job_id.startswith("task:"):
            continue
        name = run.job_id.removeprefix("task:")
        prev = latest_by_task.get(name)
        if prev is None or (run.created_at or "") > (prev.created_at or ""):
            latest_by_task[name] = run

    rows: list[dict] = []
    for name in TRACKED_TASKS:
        sched = cfg.schedules.get(name)
        latest = latest_by_task.get(name)
        last_at = latest.created_at if latest else None
        rows.append({
            "name": name,
            "enabled": bool(sched.enabled) if sched else False,
            "every_minutes": sched.every_minutes if sched else None,
            "last_status": latest.status if latest else None,
            "last_run_at": last_at,
            "last_error": (latest.terminal_reason or "")[:180] if latest and latest.status == "failed" else "",
            "age_seconds": _age_seconds(last_at, ts),
        })
    return rows


def _build_alerts(
    watcher_snap: dict,
    rec_status: dict,
    email_snap: dict,
    mac_snap: dict,
) -> list[dict]:
    alerts: list[dict] = []

    mail_sync = email_snap.get("mail_sync") or {}
    recent_mail = mail_sync.get("recent_needs_harsh") or []
    waiting_count = int(mail_sync.get("waiting_on_harsh") or 0)
    if waiting_count > 0:
        first = recent_mail[0] if recent_mail else {}
        label = first.get("company") or first.get("subject") or "email event"
        alerts.append({
            "severity": "critical",
            "code": "mail_interview",
            "title": f"{waiting_count} email item{'s' if waiting_count != 1 else ''} waiting on Harsh",
            "detail": f"Latest: {label} ({first.get('outcome') or first.get('status') or 'needs review'})",
            "job_id": first.get("job_id") or "",
        })

    pacing = watcher_snap.get("pacing") or {}
    healthy = pacing.get("healthy_adapters") or []
    if pacing.get("recommended") == 0 or len(healthy) == 0:
        alerts.append({
            "severity": "critical",
            "code": "all_adapters_cooling",
            "title": "All model adapters are cooling",
            "detail": pacing.get("reason") or "Waiting for quota cooldown to clear.",
        })

    if mac_snap.get("linkedin_breaker") == "stopped":
        alerts.append({
            "severity": "warn",
            "code": "linkedin_stopped",
            "title": "LinkedIn automation breaker is stopped",
            "detail": mac_snap.get("linkedin_reason") or "All LinkedIn steps stay halted.",
        })

    paused = int(mac_snap.get("cpu_guard_paused") or 0)
    cpu_pct = mac_snap.get("cpu_pct")
    if paused > 0 or (cpu_pct is not None and cpu_pct >= 60):
        detail_parts = []
        if cpu_pct is not None:
            detail_parts.append(f"CPU {cpu_pct:.0f}%")
        if paused > 0:
            detail_parts.append(f"{paused} worker{'s' if paused != 1 else ''} paused by cpu_guard")
        alerts.append({
            "severity": "warn",
            "code": "mac_hot_or_paused",
            "title": "Mac CPU load elevated",
            "detail": ", ".join(detail_parts),
        })

    if mac_snap.get("seen") and mac_snap.get("stale"):
        age_min = (mac_snap.get("age_seconds") or 0) // 60
        alerts.append({
            "severity": "warn",
            "code": "mac_stale",
            "title": f"Mac heartbeat stale ({age_min}m ago)",
            "detail": f"Last seen on {mac_snap.get('host') or 'Mac'} at {mac_snap.get('at') or 'unknown'}.",
        })
    elif not mac_snap.get("seen"):
        alerts.append({
            "severity": "info",
            "code": "mac_stale",
            "title": "No Mac heartbeat received yet",
            "detail": "Run mac-autonomous-loop.sh to start reporting host status.",
        })

    latest_sync = mail_sync.get("latest_run")
    if latest_sync and latest_sync.get("status") == "failed":
        alerts.append({
            "severity": "warn",
            "code": "mail_sync_failed",
            "title": "Latest mail_sync run failed",
            "detail": latest_sync.get("terminal_reason") or "Check Pipeline runs for details.",
        })

    stuck_count = int(watcher_snap.get("stuck_applying_count") or 0)
    if stuck_count > 0:
        first_stuck = (watcher_snap.get("stuck_applying") or [{}])[0]
        alerts.append({
            "severity": "warn",
            "code": "stuck_applying",
            "title": f"{stuck_count} dossier{'s' if stuck_count != 1 else ''} stuck in applying",
            "detail": f"Oldest: {first_stuck.get('company') or 'unknown'} ({first_stuck.get('hours_stuck') or 0}h)",
            "job_id": first_stuck.get("job_id") or "",
        })

    quarantined = rec_status.get("quarantines") or rec_status.get("quarantined") or []
    if len(quarantined) > 0:
        alerts.append({
            "severity": "info",
            "code": "quarantined",
            "title": f"{len(quarantined)} quarantined dossier{'s' if len(quarantined) != 1 else ''}",
            "detail": "Repeated failures paused auto-refill. Review in Pipeline.",
        })

    email_pacing = email_snap.get("pacing") or {}
    if email_pacing.get("blocked") == "daily_cap":
        alerts.append({
            "severity": "info",
            "code": "email_daily_cap",
            "title": "Daily cold email cap reached",
            "detail": f"{email_pacing.get('sent_today', 0)}/{email_pacing.get('daily_cap', 0)} sent today (resets UTC midnight).",
        })

    order = {"critical": 0, "warn": 1, "info": 2}
    alerts.sort(key=lambda item: order.get(item["severity"], 9))
    return alerts


def build_monitor(*, now: float | None = None) -> dict:
    """Build the unified Mission Control snapshot with zero LLM calls.
    Uses a short TTL cache when `now` is omitted so concurrent dashboard/CLI
    polls share one snapshot without overloading Postgres."""
    global _CACHE
    if now is None:
        mono = time.monotonic()
        with _CACHE_LOCK:
            if _CACHE is not None and (mono - _CACHE[0]) < _CACHE_TTL:
                return _CACHE[1]

    ts = now if now is not None else datetime.now(timezone.utc).timestamp()
    dt = datetime.fromtimestamp(ts, tz=timezone.utc)
    cfg = config_module.load_config()
    all_runs = store.list_runs()

    pool = worker.ACTIVE_POOL
    worker_pool = (
        {"running": False, "workers": 0, "max_workers": 0}
        if pool is None
        else {"running": True, "workers": pool.active_workers, "max_workers": pool.size}
    )

    live = _live_summary(all_runs, ts)
    watcher_snap = watcher.inspect(now=ts)
    rec_status = watcher_snap.get("reconciler") or reconciler.status()
    email_snap = _email_summary(all_runs, dt)
    tasks_snap = _tasks_summary(all_runs, cfg, ts)
    mac_snap = get_heartbeat(now=ts)
    alerts = _build_alerts(watcher_snap, rec_status, email_snap, mac_snap)

    counts = {"critical": 0, "warn": 0, "info": 0, "total": len(alerts)}
    for item in alerts:
        sev = item.get("severity")
        if sev in counts:
            counts[sev] += 1

    snapshot = {
        "at": dt.isoformat(),
        "worker_pool": worker_pool,
        "live": live,
        "watcher": watcher_snap,
        "reconciler": rec_status,
        "email": email_snap,
        "tasks": tasks_snap,
        "mac": mac_snap,
        "alerts": alerts,
        "alert_counts": counts,
    }
    if now is None:
        with _CACHE_LOCK:
            _CACHE = (time.monotonic(), snapshot)
    return snapshot
