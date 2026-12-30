"""Self-sustaining reconciler daemon for pipelines and CLI workflows.

Runs periodically (when `RECONCILER_SECONDS > 0`) or on demand via
`POST /api/pipeline/reconciler/run`:
1. Stops active workflows silent past `stall_seconds` (default 10 min) OR stuck in a
   degenerate repeating log loop, retries once excluding the stalled tool, and
   quarantines the dossier for 6 hours after `max_retries` so one broken listing never
   stalls the queue.
2. Reaps lapsed pipeline leases and retries failed packet runs up to `max_retries` before
   quarantining them.
3. Auto-refills idle pipeline worker slots with the highest-ranked eligible dossiers from
   `app.ranking.rank_job(...)`, skipping settled, claimed, active, and quarantined items.
"""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from app import agent_runs, job_store, people_store, ranking, workflows
from app.pipeline import config as config_module
from app.pipeline import router as router_module
from app.pipeline import store, tasks

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
ENV_SECONDS = "RECONCILER_SECONDS"
DEFAULT_STALL_SECONDS = 600
DEFAULT_MAX_RETRIES = 2
ENV_MAX_RETRIES = "RECONCILER_MAX_RETRIES"


def _max_retries_from_env() -> int:
    """RECONCILER_MAX_RETRIES, for a host whose models fail often for a few minutes at a time."""
    try:
        return max(1, int(os.environ.get(ENV_MAX_RETRIES, "").strip()))
    except ValueError:
        return DEFAULT_MAX_RETRIES
DEFAULT_QUARANTINE_HOURS = 6.0
OPEN_FOR_REFILL = frozenset({"discovered", "researching"})
OUTREACH_ELIGIBLE_STATUSES = frozenset({"ready", "applying", "applied"})
OUTREACH_DONE_PEOPLE_STATUSES = frozenset({"queued", "sent", "replied", "meeting"})


def _outside_us_target(job) -> bool:
    """Harsh targets remote roles in the US or Canada (2026-12-23): a dossier whose location or
    role names another country or region is not researched, the same rule auto_capture uses."""
    from app.pipeline.tasks import _AC_NON_US, _AC_NOT_WHERE

    text = f"{job.location or ''} {job.role or ''}"
    return bool(_AC_NON_US.search(text) or _AC_NOT_WHERE.search(text))
ACTIVE_WORKFLOW = frozenset({"queued", "running"})

_LOCK = threading.RLock()
_LAST_SUMMARY: dict | None = None
_NORM_LINE = re.compile(r"\d+|0x[0-9a-f]+", re.I)


def _state_path() -> Path:
    return DATA_DIR / "reconciler_state.json"


def _load_state() -> dict:
    try:
        data = json.loads(_state_path().read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {"quarantine": {}, "last": None, "retry_counts": {}}
        data.setdefault("quarantine", {})
        data.setdefault("last", None)
        data.setdefault("retry_counts", {})
        return data
    except (OSError, ValueError):
        return {"quarantine": {}, "last": None, "retry_counts": {}}


def _save_state(state: dict) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    tmp.replace(path)


def is_degenerate_log(lines: list[str], *, window: int = 12, unique_floor: float = 0.35) -> bool:
    """True when the trailing log lines repeat the same tool calls or errors."""
    cleaned = [_NORM_LINE.sub("#", line.strip().lower()) for line in lines if line and line.strip()]
    if len(cleaned) < window:
        return False
    tail = cleaned[-window:]
    ratio = len(set(tail)) / len(tail)
    return ratio <= unique_floor


def is_quarantined(job_id: str, now: float | None = None) -> dict | None:
    ts = time.time() if now is None else now
    with _LOCK:
        state = _load_state()
        entry = (state.get("quarantine") or {}).get(job_id)
        if not isinstance(entry, dict):
            return None
        if float(entry.get("until") or 0.0) <= ts:
            return None
        return entry


def quarantine(job_id: str, reason: str, hours: float = DEFAULT_QUARANTINE_HOURS, now: float | None = None) -> dict:
    ts = time.time() if now is None else now
    entry = {
        "job_id": job_id,
        "reason": str(reason or "repeated failure")[:240],
        "at": datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(),
        "until": ts + max(60.0, hours * 3600.0),
    }
    with _LOCK:
        state = _load_state()
        state.setdefault("quarantine", {})[job_id] = entry
        _save_state(state)
    return entry


def clear_quarantine(job_id: str) -> bool:
    with _LOCK:
        state = _load_state()
        q = state.get("quarantine") or {}
        if job_id not in q:
            return False
        del q[job_id]
        _save_state(state)
        return True


def active_quarantines(now: float | None = None) -> list[dict]:
    ts = time.time() if now is None else now
    with _LOCK:
        state = _load_state()
        out = []
        for job_id, entry in (state.get("quarantine") or {}).items():
            until = float(entry.get("until") or 0.0)
            if until > ts:
                out.append({**entry, "job_id": job_id, "seconds_left": int(until - ts)})
        out.sort(key=lambda e: e["until"])
        return out


def _read_tail_lines(log_name: str | None, max_lines: int = 24) -> tuple[list[str], int | None]:
    if not log_name:
        return [], None
    path = agent_runs.LOG_DIR / log_name
    if not path.is_file():
        return [], None
    try:
        quiet = max(0, int(time.time() - path.stat().st_mtime))
        with path.open("rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            handle.seek(max(0, size - 16_000))
            text = handle.read().decode(errors="replace")
        return [line for line in text.splitlines() if line.strip()][-max_lines:], quiet
    except OSError:
        return [], None


def _default_stop_workflow(run: dict) -> None:
    run_id = run["id"]
    out = subprocess.run(["pgrep", "-f", f"app.workflows {run_id}$"], capture_output=True, text=True).stdout
    for supervisor in (int(p) for p in out.split() if p.isdigit()):
        children = subprocess.run(["pgrep", "-P", str(supervisor)], capture_output=True, text=True).stdout
        for child in (int(p) for p in children.split() if p.isdigit()):
            try:
                os.killpg(child, signal.SIGTERM)
            except ProcessLookupError:
                pass
        try:
            os.kill(supervisor, signal.SIGTERM)
        except ProcessLookupError:
            pass
    workflows.save(run, "blocked", "Stopped by reconciler (stalled or looping).")


def _workflow_stage_attempts(run: dict) -> int:
    stage = run.get("stage", "")
    return sum(1 for e in (run.get("events") or []) if e.get("stage") == stage and e.get("detail") == "Worker started")


def _downstream(pipeline, start: str) -> set[str]:
    """`start` and every step that depends on it, directly or not."""
    reset = {start}
    for spec in pipeline.steps:  # listed in dependency order
        if any(dep in reset for dep in spec.deps):
            reset.add(spec.name)
    return reset


def _default_enqueue(job_id: str):
    from app.pipeline.pipelines import PACKET_PIPELINE

    created = store.create_run(job_id, PACKET_PIPELINE.name, PACKET_PIPELINE.order)
    return created


def _default_enqueue_outreach(job_id: str):
    from app.pipeline.pipelines import OUTREACH_PIPELINE

    created = store.create_run(job_id, OUTREACH_PIPELINE.name, OUTREACH_PIPELINE.order)
    return created


RESEARCHED_BRIEF_CHARS = 400


def _already_researched(job) -> bool:
    """A workflow or agent already wrote this dossier's research, so a packet run would
    only repeat it. A short stub brief does not count."""
    if len((job.research_brief or "").strip()) >= RESEARCHED_BRIEF_CHARS:
        return True
    return any(a.title == "Stage complete" for a in job.activities)


def _healthy_adapter_available(cfg) -> bool:
    blocked = router_module.HEALTH.blocked_families()
    return any(
        spec.enabled
        and router_module.HEALTH.status(spec, blocked)["healthy"]
        and not router_module.meter_over_budget(spec.family)
        for spec in cfg.adapters.values()
    )


def reconcile_once(
    *,
    dry_run: bool = False,
    stall_seconds: int = DEFAULT_STALL_SECONDS,
    max_retries: int | None = None,
    auto_refill: bool = True,
    auto_outreach: bool = True,
    stop_workflow_fn: Callable[[dict], None] | None = None,
    start_workflow_fn: Callable[..., dict] | None = None,
    enqueue_fn: Callable[[str], object] | None = None,
    enqueue_outreach_fn: Callable[[str], object] | None = None,
    tail_fn: Callable[[str | None], tuple[list[str], int | None]] | None = None,
    now: float | None = None,
) -> dict:
    """Run one active self-healing & slot-packing cycle."""
    if max_retries is None:
        max_retries = _max_retries_from_env()
    ts = time.time() if now is None else now
    actions: list[dict] = []
    stop_wf = stop_workflow_fn or _default_stop_workflow
    start_wf = start_workflow_fn or workflows.start
    enqueue = enqueue_fn or _default_enqueue
    enqueue_outreach = enqueue_outreach_fn or _default_enqueue_outreach
    get_tail = tail_fn or _read_tail_lines

    # 1. Inspect active workflows for silence stalls or degenerate loops.
    try:
        wf_runs = workflows.recent()
    except Exception:
        wf_runs = []
    for run in wf_runs:
        if run.get("status") != "running":
            continue
        lines, quiet = get_tail(run.get("log"))
        stalled = quiet is not None and quiet >= stall_seconds
        looping = is_degenerate_log(lines)
        if not stalled and not looping:
            continue
        reason = f"silent {quiet // 60}m" if stalled else "repeating tool loop"
        tool = run.get("tool") or ""
        attempts = _workflow_stage_attempts(run)
        if attempts < max_retries:
            exclude = list(dict.fromkeys([*(run.get("unavailable") or []), *([tool] if tool else [])]))
            actions.append({
                "kind": "restart_workflow",
                "run_id": run["id"],
                "job_id": run["job_id"],
                "reason": reason,
                "exclude": exclude,
                "dry_run": dry_run,
            })
            if not dry_run:
                stop_wf(run)
                try:
                    start_wf(run["job_id"], run["goal"], retry=run["id"], exclude=exclude)
                except Exception as exc:
                    quarantine(run["job_id"], f"retry failed: {exc}", now=ts)
        else:
            actions.append({
                "kind": "quarantine_workflow",
                "run_id": run["id"],
                "job_id": run["job_id"],
                "reason": f"{reason} after {attempts} attempts",
                "dry_run": dry_run,
            })
            if not dry_run:
                stop_wf(run)
                quarantine(run["job_id"], f"{run.get('stage')}: {reason} ({attempts} attempts)", now=ts)

    # 2. Reap lapsed pipeline leases and handle failed packet runs.
    reaped = 0 if dry_run else store.reap_expired()
    if reaped:
        actions.append({"kind": "reap_leases", "count": reaped, "dry_run": dry_run})

    all_runs = store.list_runs()
    active_job_ids = {r.job_id for r in all_runs if r.status in ("queued", "running") and not r.job_id.startswith("task:")}
    active_packet_count = sum(
        1 for r in all_runs if r.pipeline == "packet" and r.status in ("queued", "running")
    )
    active_outreach_count = sum(
        1 for r in all_runs if r.pipeline == "outreach" and r.status in ("queued", "running")
    )

    cfg = config_module.load_config()
    can_run_models = _healthy_adapter_available(cfg)

    from app.pipeline import watcher
    from app.pipeline.pipelines import OUTREACH_PIPELINE, PACKET_PIPELINE

    pacing = watcher.recommended_workers(cfg)
    effective_workers = min(int(cfg.workers), int(pacing["recommended"])) if cfg.adapters else int(cfg.workers)
    pipeline_map = {"packet": PACKET_PIPELINE, "outreach": OUTREACH_PIPELINE}
    step_caps = {
        (p_name, spec.name): spec.capability
        for p_name, p_obj in pipeline_map.items()
        for spec in p_obj.steps
        if spec.capability
    }

    all_jobs = job_store.load_jobs()
    applied_companies = {
        j.company.strip().lower()
        for j in all_jobs
        if (j.company or "").strip()
        and (j.status in ("applied", "interview") or any(a.kind == "applied" for a in j.activities))
    }
    # Only dossiers still open for work: never revive one that was applied to, skipped or closed.
    retryable_job_ids = {
        j.id
        for j in all_jobs
        if j.status in OPEN_FOR_REFILL
        and not any(a.kind == "applied" for a in j.activities)
        and (j.company or "").strip().lower() not in applied_companies
    }
    retryable_outreach_ids = {
        j.id
        for j in all_jobs
        if j.status in OUTREACH_ELIGIBLE_STATUSES
    }

    for run in all_runs:
        if run.pipeline not in pipeline_map or run.status != "failed" or run.job_id in active_job_ids:
            continue
        allowed_ids = retryable_job_ids if run.pipeline == "packet" else retryable_outreach_ids
        if run.job_id not in allowed_ids:
            continue
        if is_quarantined(run.job_id, now=ts) is not None:
            continue
        failed_steps = [name for name in run.order if run.steps.get(name) and run.steps[name].status == "failed"]
        if not failed_steps:
            continue
        failed_step = failed_steps[0]
        attempts = [a for a in store.list_attempts(run.id) if a.step == failed_step]
        failure_kind = watcher.classify_failure(run, attempts)
        p_obj = pipeline_map[run.pipeline]
        reset = _downstream(p_obj, failed_step) | {
            name for name, st in run.steps.items() if st.status in ("failed", "skipped", "running")
        }

        if failure_kind == "transient":
            # Never burn retry_counts or quarantine a good dossier on a 429/503/timeout.
            cap = step_caps.get((run.pipeline, failed_step), "reason")
            wait_s = router_module.earliest_recovery_seconds(cfg, cap) if cfg.adapters else 0
            if wait_s == 0 and can_run_models:
                actions.append({
                    "kind": "retry_transient",
                    "pipeline": run.pipeline,
                    "run_id": run.id,
                    "job_id": run.job_id,
                    "step": failed_step,
                    "reset": [name for name in run.order if name in reset],
                    "dry_run": dry_run,
                })
                if not dry_run:
                    try:
                        store.reset_for_retry(run.id, reset)
                        active_job_ids.add(run.job_id)
                        if run.pipeline == "packet":
                            active_packet_count += 1
                        else:
                            active_outreach_count += 1
                    except Exception:
                        pass
            else:
                actions.append({
                    "kind": "defer_transient",
                    "pipeline": run.pipeline,
                    "run_id": run.id,
                    "job_id": run.job_id,
                    "step": failed_step,
                    "retry_in_seconds": wait_s,
                    "reason": (run.terminal_reason or "adapter unavailable")[:160],
                    "dry_run": dry_run,
                })
            continue

        retry_key = f"{run.id}:{failed_step}"
        with _LOCK:
            state_retries = dict((_load_state().get("retry_counts") or {}))
        effective_attempts = max(len(attempts), int(state_retries.get(retry_key, 0)))
        if effective_attempts < max_retries and can_run_models:
            actions.append({
                "kind": "retry_pipeline",
                "pipeline": run.pipeline,
                "run_id": run.id,
                "job_id": run.job_id,
                "step": failed_step,
                "reset": [name for name in run.order if name in reset],
                "dry_run": dry_run,
            })
            if not dry_run:
                try:
                    store.reset_for_retry(run.id, reset)
                    with _LOCK:
                        state = _load_state()
                        rc = state.setdefault("retry_counts", {})
                        rc[retry_key] = effective_attempts + 1
                        _save_state(state)
                    active_job_ids.add(run.job_id)
                    if run.pipeline == "packet":
                        active_packet_count += 1
                    else:
                        active_outreach_count += 1
                except Exception:
                    quarantine(run.job_id, f"pipeline {failed_step}: {run.terminal_reason}", now=ts)
        elif effective_attempts >= max_retries:
            actions.append({
                "kind": "quarantine_pipeline",
                "pipeline": run.pipeline,
                "run_id": run.id,
                "job_id": run.job_id,
                "reason": f"{failed_step} failed {effective_attempts} times",
                "dry_run": dry_run,
            })
            if not dry_run:
                quarantine(run.job_id, f"pipeline {failed_step}: {run.terminal_reason}", now=ts)

    # 3. Auto-refill idle packet slots from top-ranked eligible dossiers.
    free_slots = max(0, effective_workers - active_packet_count)
    enqueued_count = 0
    processed_packet_job_ids = {
        r.job_id
        for r in all_runs
        if r.pipeline == "packet"
        and r.status in (
            "queued",
            "running",
            "failed",
            "packet_ready",
            "retained_for_review",
            "ineligible",
            "closed_posting",
            "cancelled",
        )
    }
    if auto_refill and free_slots > 0 and can_run_models:
        candidates = []
        for job in all_jobs:
            if job.status not in OPEN_FOR_REFILL or job.id in active_job_ids or job.id in processed_packet_job_ids:
                continue
            if any(a.kind == "applied" for a in job.activities):
                continue
            if _already_researched(job):
                continue
            if (job.company or "").strip().lower() in applied_companies:
                continue
            if is_quarantined(job.id, now=ts) is not None:
                continue
            blocking, _ = job_store.claim_conflict(job, "reconciler")
            if blocking:
                continue
            if _outside_us_target(job):
                continue
            ranked = ranking.rank_job(job)
            if ranked.effort in ("drop", "park"):
                continue
            candidates.append((ranked.sort_key, job))
        candidates.sort(key=lambda pair: pair[0])
        for _, job in candidates[:free_slots]:
            actions.append({
                "kind": "enqueue_packet",
                "job_id": job.id,
                "company": job.company,
                "role": job.role,
                "dry_run": dry_run,
            })
            if not dry_run:
                try:
                    enqueue(job.id)
                    active_job_ids.add(job.id)
                    enqueued_count += 1
                except Exception:
                    pass

    # 4. Auto-refill remaining idle slots with high-touch outreach drafting.
    # Drafting only: never sends (AGENTS.md rule 3).
    outreach_enqueued = 0
    remaining_slots = max(0, effective_workers - (active_packet_count + enqueued_count + active_outreach_count))
    if auto_refill and auto_outreach and remaining_slots > 0 and can_run_models:
        processed_outreach_job_ids = {
            r.job_id
            for r in all_runs
            if r.pipeline == "outreach"
            and r.status in ("queued", "running", "completed", "failed", "cancelled")
        }
        try:
            all_people = people_store.load_people()
        except Exception:
            all_people = []
        jobs_with_outreach_people = {
            p.job_id
            for p in all_people
            if p.job_id and (p.status or "").lower() in OUTREACH_DONE_PEOPLE_STATUSES
        }
        try:
            from app.mail import drafts as mail_drafts

            jobs_with_email_draft = {
                d.job_id for d in mail_drafts.list_drafts() if d.job_id
            }
        except Exception:
            jobs_with_email_draft = set()
        outreach_candidates = []
        for job in all_jobs:
            if (
                job.status not in OUTREACH_ELIGIBLE_STATUSES
                or job.id in active_job_ids
                or job.id in processed_outreach_job_ids
                or job.id in jobs_with_outreach_people
                or job.id in jobs_with_email_draft
            ):
                continue
            if is_quarantined(job.id, now=ts) is not None:
                continue
            blocking, _ = job_store.claim_conflict(job, "reconciler")
            if blocking:
                continue
            if _outside_us_target(job):
                continue
            ranked = ranking.rank_job(job)
            is_big = ranking.is_big_company(
                job.company, job.priority, f"{job.company_context or ''} {job.notes or ''}"
            )
            big_good = ranked.effort == "standard" and (job.fit_score or 0) >= 8 and is_big
            small_email_target = (job.fit_score or 0) >= 6 and not is_big
            if ranked.effort != "high_touch" and not big_good and not small_email_target:
                continue
            outreach_candidates.append((ranked.sort_key, job))
        outreach_candidates.sort(key=lambda pair: pair[0])
        for _, job in outreach_candidates[:remaining_slots]:
            actions.append({
                "kind": "enqueue_outreach",
                "job_id": job.id,
                "company": job.company,
                "role": job.role,
                "dry_run": dry_run,
            })
            if not dry_run:
                try:
                    enqueue_outreach(job.id)
                    active_job_ids.add(job.id)
                    outreach_enqueued += 1
                except Exception:
                    pass

    stuck = watcher.stuck_applying(all_jobs, now=datetime.fromtimestamp(ts, tz=timezone.utc))
    summary = {
        "at": datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(),
        "dry_run": dry_run,
        "workers": int(cfg.workers),
        "effective_workers": effective_workers,
        "pacing": pacing,
        "active_packet_runs": active_packet_count + enqueued_count,
        "active_outreach_runs": active_outreach_count + outreach_enqueued,
        "free_slots": max(0, remaining_slots - outreach_enqueued),
        "healthy_adapter": can_run_models,
        "stuck_applying_count": len(stuck),
        "actions": actions,
        "quarantined_count": len(active_quarantines(now=ts)),
    }
    with _LOCK:
        global _LAST_SUMMARY
        _LAST_SUMMARY = summary
        if not dry_run:
            state = _load_state()
            state["last"] = summary
            _save_state(state)
    return summary


def status() -> dict:
    with _LOCK:
        state = _load_state()
        last = _LAST_SUMMARY or state.get("last")
    raw = os.environ.get(ENV_SECONDS, "0").strip()
    try:
        interval = max(0, int(raw))
    except ValueError:
        interval = 0
    return {
        "enabled": interval > 0,
        "interval_seconds": interval,
        "last": last,
        "quarantines": active_quarantines(),
    }


class ReconcilerTicker:
    """Background daemon running `reconcile_once` every RECONCILER_SECONDS (>0 to enable)."""

    def __init__(self, interval: int | None = None):
        if interval is None:
            try:
                interval = max(0, int(os.environ.get(ENV_SECONDS, "0").strip() or "0"))
            except ValueError:
                interval = 0
        self.interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> ReconcilerTicker:
        if self.interval <= 0:
            return self
        self._thread = threading.Thread(target=self._run, name="pipeline-reconciler", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                reconcile_once()
            except Exception:
                pass
