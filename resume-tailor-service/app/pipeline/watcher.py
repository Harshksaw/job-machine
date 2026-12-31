"""Unified Watcher supervisor: zero-token health, credit pacing, failure taxonomy, and stuck-task detection.

Reads pipeline runs, attempts, quotas, plan limits, legacy workflows, dossiers, and
wording feedback in one pass without making any LLM call. Used by `reconciler.py`,
`worker.py`, `GET /api/pipeline/watcher`, `scripts/watch_agents.py`, and the MCP
`watcher_status` tool.
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from typing import Iterable

from app import job_store, plan_limits, workflows
from app.models import JobWorkspace
from app.pipeline import config as config_module
from app.pipeline import quotas, reconciler, store
from app.pipeline import router as router_module
from app.pipeline.config import PipelineConfig
from app.pipeline.models import Attempt, Run

ACTIVE_STATUSES = frozenset({"queued", "running"})
LOW_HEADROOM_PCT = 25.0
STALE_APPLYING_HOURS = 24.0
PACING_CAPABILITIES = ("cheap", "reason", "web")
_SPACE_RE = re.compile(r"Ego Lite spaceId:\s*(\d+)")
_TRANSIENT_TOKENS = (
    "429",
    "503",
    "rate limit",
    "rate_limit",
    "quota",
    "high demand",
    "overloaded",
    "no adapter",
    "cooling down",
    "timed out",
    "timeout",
    "connection",
    "unavailable",
    "temporarily",
    "modelunavailable",
    "usage limit",
    "5-hour limit",
    "hit your limit",
    "limit · resets",
    "limit ∙ resets",
    "resets ",
    "claimed by another session",
)


def classify_failure(run: Run, attempts: Iterable[Attempt] = ()) -> str:
    """Classify a failed pipeline run as `"transient"` (infra/quota/rate limit) or
    `"deterministic"` (bad output, missing JD, policy breach, validation error)."""
    failed_steps = [
        name for name in run.order if run.steps.get(name) and run.steps[name].status == "failed"
    ]
    failed_step = failed_steps[0] if failed_steps else ""
    step_error = (run.steps[failed_step].error if failed_step else "") or ""
    blob = f"{run.terminal_reason or ''} {step_error}".lower()
    if any(tok in blob for tok in _TRANSIENT_TOKENS):
        return "transient"

    matching = [a for a in attempts if not failed_step or a.step == failed_step]
    if matching:
        latest = max(matching, key=lambda a: a.started_at or "")
        if latest.outcome in ("unavailable", "timeout"):
            return "transient"
        latest_err = (latest.error or "").lower()
        if any(tok in latest_err for tok in _TRANSIENT_TOKENS):
            return "transient"
    return "deterministic"


def recommended_workers(
    cfg: PipelineConfig,
    *,
    health: router_module.Health | None = None,
    quotas_snap: dict[str, dict] | None = None,
    plan_snaps: dict[str, dict | None] | None = None,
) -> dict:
    """Recommend how many pipeline worker slots should claim runs right now based on
    adapter health, free-tier quota headroom, and subscription reset-harvest windows."""
    h = health or router_module.HEALTH
    q_snap = quotas_snap if quotas_snap is not None else quotas.snapshot()
    blocked = h.blocked_families()
    configured = max(0, int(cfg.workers))

    healthy_adapters: list[str] = []
    cooling_adapters: list[dict] = []
    harvest_boost: list[str] = []
    quota_headrooms: list[float] = []

    for name, spec in cfg.adapters.items():
        if not spec.enabled:
            continue
        st = h.status(spec, blocked)
        if not st["healthy"]:
            cooling_adapters.append({
                "adapter": name,
                "reason": st["reason"],
                "until": st["until"],
            })
            continue
        if spec.family and spec.family in quotas.DEFAULT_LIMITS:
            bucket = router_module.adapter_bucket(spec)
            q_row = q_snap.get(bucket) or q_snap.get(spec.family)
            if q_row is not None:
                if not q_row.get("allowed", True):
                    cooling_adapters.append({
                        "adapter": name,
                        "reason": q_row.get("reason") or "quota reached",
                        "cooldown_seconds": int(q_row.get("cooldown_seconds") or 0),
                    })
                    continue
                if not q_row.get("unlimited"):
                    quota_headrooms.append(float(q_row.get("headroom_pct", 100.0)))
        if spec.family in plan_limits.PLAN_FAMILIES:
            snap = plan_snaps.get(spec.family) if plan_snaps is not None else None
            hr = plan_limits.headroom(spec.family, snap) if (plan_snaps is None or snap is not None) else None
            if hr and hr.get("harvest_boost"):
                harvest_boost.append(spec.family)
        healthy_adapters.append(name)

    harvest_boost = sorted(set(harvest_boost))
    if configured == 0:
        rec, reason = 0, "workers paused in config"
    elif not healthy_adapters:
        rec, reason = 0, "all adapters cooling down or over quota"
    elif quota_headrooms and max(quota_headrooms) < LOW_HEADROOM_PCT and not harvest_boost:
        rec, reason = max(1, configured // 2), "throttled to preserve free-tier quota"
    elif harvest_boost:
        rec, reason = configured, f"full speed (harvesting expiring {', '.join(harvest_boost)} credits)"
    else:
        rec, reason = configured, "full speed"

    return {
        "configured": configured,
        "recommended": rec,
        "reason": reason,
        "healthy_adapters": healthy_adapters,
        "cooling_adapters": cooling_adapters,
        "harvest_boost": harvest_boost,
        "dynamic_pacing_enabled": os.environ.get("JM_DYNAMIC_PACING", "1").strip() != "0",
    }


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def stuck_applying(
    jobs: Iterable[JobWorkspace],
    *,
    stale_hours: float = STALE_APPLYING_HOURS,
    now: datetime | None = None,
) -> list[dict]:
    """Dossiers stuck in `applying` past `stale_hours` with no `applied` activity."""
    current = now or datetime.now(timezone.utc)
    out: list[dict] = []
    for job in jobs:
        if job.status != "applying":
            continue
        if any(a.kind == "applied" for a in job.activities):
            continue
        stamp = _parse_iso(job.updated_at) or _parse_iso(job.created_at)
        if stamp is None:
            continue
        hours = (current - stamp).total_seconds() / 3600.0
        if hours < stale_hours:
            continue
        space_id: int | None = None
        for act in reversed(job.activities):
            match = _SPACE_RE.search(act.detail or "")
            if match:
                space_id = int(match.group(1))
                break
        out.append({
            "job_id": job.id,
            "company": job.company,
            "role": job.role,
            "fit_score": job.fit_score,
            "hours_stuck": round(hours, 1),
            "space_id": space_id,
            "next_action": job.next_action or "",
        })
    out.sort(key=lambda row: -row["hours_stuck"])
    return out


def _workflow_summary() -> dict:
    try:
        rows = workflows.recent()
    except Exception:
        return {"active": 0, "stalled": 0, "blocked": 0, "completed": 0, "items": []}
    active = 0
    stalled = 0
    blocked = 0
    completed = 0
    items: list[dict] = []
    for row in rows:
        status = row.get("status", "")
        quiet = int(row.get("quiet_seconds") or (int(row.get("quiet_minutes") or 0) * 60))
        if status in ("queued", "running"):
            active += 1
            if quiet >= reconciler.DEFAULT_STALL_SECONDS:
                stalled += 1
            items.append({
                "id": row.get("id", ""),
                "company": row.get("company") or row.get("name") or "",
                "stage": row.get("stage", ""),
                "tool": row.get("tool", ""),
                "status": status,
                "quiet_seconds": quiet,
            })
        elif status == "blocked":
            blocked += 1
        elif status == "completed":
            completed += 1
    return {
        "active": active,
        "stalled": stalled,
        "blocked": blocked,
        "completed": completed,
        "items": items[:20],
    }


def _wording_summary() -> dict:
    try:
        from app import wording
        entries = wording.list_entries()
    except Exception:
        return {"active_rules": 0, "proposed_rules": 0, "unsynthesized_edits": 0, "total_edits": 0}
    return {
        "active_rules": sum(1 for e in entries if e.kind == "rule" and e.enabled),
        "proposed_rules": sum(1 for e in entries if e.kind == "rule" and not e.enabled and e.source == "synthesized"),
        "unsynthesized_edits": sum(1 for e in entries if e.kind == "edit" and not e.synthesized),
        "total_edits": sum(1 for e in entries if e.kind == "edit"),
    }


def inspect(*, now: float | None = None, stale_hours: float = STALE_APPLYING_HOURS) -> dict:
    """Unified zero-token snapshot of pipelines, pacing, quotas, workflows, stuck applies, and wording."""
    ts = now if now is not None else datetime.now(timezone.utc).timestamp()
    dt = datetime.fromtimestamp(ts, tz=timezone.utc)
    cfg = config_module.load_config()
    q_snap = quotas.snapshot(now=ts)
    pacing = recommended_workers(cfg, quotas_snap=q_snap)

    all_runs = store.list_runs()
    all_attempts = store.list_attempts()
    attempts_by_run: dict[str, list[Attempt]] = {}
    for attempt in all_attempts:
        attempts_by_run.setdefault(attempt.run_id, []).append(attempt)

    from app.pipeline.pipelines import OUTREACH_PIPELINE, PACKET_PIPELINE

    step_caps = {
        (p_name, spec.name): spec.capability
        for p_name, p_obj in (("packet", PACKET_PIPELINE), ("outreach", OUTREACH_PIPELINE))
        for spec in p_obj.steps
        if spec.capability
    }

    status_counts: dict[str, int] = {}
    transient_deferred: list[dict] = []
    for run in all_runs:
        status_counts[run.status] = status_counts.get(run.status, 0) + 1
        if run.status == "failed" and run.pipeline in ("packet", "outreach"):
            kind = classify_failure(run, attempts_by_run.get(run.id, ()))
            if kind == "transient":
                failed_steps = [
                    name for name in run.order
                    if run.steps.get(name) and run.steps[name].status == "failed"
                ]
                failed_step = failed_steps[0] if failed_steps else ""
                cap = step_caps.get((run.pipeline, failed_step), "reason")
                retry_in = router_module.earliest_recovery_seconds(cfg, cap)
                transient_deferred.append({
                    "run_id": run.id,
                    "job_id": run.job_id,
                    "pipeline": run.pipeline,
                    "step": failed_step,
                    "reason": (run.terminal_reason or "")[:180],
                    "retry_in_seconds": retry_in,
                })

    try:
        all_jobs = job_store.load_jobs()
    except Exception:
        all_jobs = []
    stuck = stuck_applying(all_jobs, stale_hours=stale_hours, now=dt)

    plans: dict[str, dict | None] = {}
    for family in plan_limits.PLAN_FAMILIES:
        try:
            plans[family] = plan_limits.headroom(family, now=dt)
        except Exception:
            plans[family] = None

    return {
        "at": dt.isoformat(),
        "pacing": pacing,
        "quotas": q_snap,
        "plan_limits": plans,
        "pipelines": {
            "counts": status_counts,
            "active": status_counts.get("queued", 0) + status_counts.get("running", 0),
            "transient_deferred": transient_deferred[:30],
            "transient_deferred_count": len(transient_deferred),
        },
        "workflows": _workflow_summary(),
        "stuck_applying": stuck[:30],
        "stuck_applying_count": len(stuck),
        "reconciler": reconciler.status(),
        "wording": _wording_summary(),
    }
