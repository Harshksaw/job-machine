"""Plan and dispatch a run profile.

`start` plans a profile against the live dossiers and logs the plan. A dry run stops
there. Otherwise `dispatch` hands each selected item to the executor that already owns
that kind of work, so a profile adds no second way to run an agent:

    discover        tasks.enqueue_if_idle (remote_boards, ats_watchlist)
    research, kit   the packet pipeline (store.create_run), run by the worker pool
    apply_fill      workflows.start(goal="prepare"), which fills the form and stops at handoff
    outreach_draft  no executor yet, logged as `unsupported_stage`

Dispatch only queues work. It never submits, sends or contacts anyone, and the claim
gates inside the packet pipeline and the workflow still run when the work starts. Which
agent runs a step is read from Settings by those executors, never from the profile.
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app import job_store, workflows
from app.pipeline import planner, profiles, store, tasks
from app.pipeline.models import now_iso
from app.pipeline.pipelines import OUTREACH_PIPELINE, PACKET_PIPELINE

log = logging.getLogger(__name__)
PACKET_STAGES = ("research", "kit")


def _busy() -> set[str]:
    """Dossiers with a queued or running packet or outreach run or workflow."""
    busy = {run.job_id for run in store.list_runs() if run.pipeline in ("packet", "outreach") and run.status in ("queued", "running")}
    busy |= {row["job_id"] for row in workflows.recent() if row.get("status") in workflows.ACTIVE}
    return busy


def start(profile: profiles.RunProfile, *, trigger: str = "manual", dry_run: bool | None = None) -> dict:
    """Plan the profile, log the run, and dispatch it unless it is a dry run. A disabled
    profile only ever plans. `dry_run=None` follows the profile."""
    effective = (profile.dry_run if dry_run is None else dry_run) or not profile.enabled
    years = planner.jd_years if profile.select.max_years_required is not None else None
    items, summary = planner.plan(profile, job_store.list_summaries(), busy=_busy(), years=years)
    run = profiles.create_run(profile, trigger=trigger, dry_run=effective, items=items, summary=summary)
    return run if effective else dispatch(run["id"])


def _dispatch_item(item: dict, stage: profiles.Stage) -> tuple[str, str, str]:
    """(outcome, child_ref, detail) for one selected item."""
    kind = item["stage"]
    if kind == "discover":
        queued, active = tasks.enqueue_if_idle(item["ref_id"])
        if active is not None:
            return "skipped", active.id, f"{item['ref_id']} already {active.status}"
        return "queued", queued.id, ""
    if kind in PACKET_STAGES:
        if any(r.pipeline == "packet" and r.status in ("queued", "running") for r in store.list_runs(item["ref_id"])):
            return "skipped", "", "a packet run is already active"
        return "queued", store.create_run(item["ref_id"], "packet", PACKET_PIPELINE.order).id, ""
    if kind == "outreach_draft":
        if any(r.pipeline == "outreach" and r.status in ("queued", "running") for r in store.list_runs(item["ref_id"])):
            return "skipped", "", "an outreach run is already active"
        return "queued", store.create_run(item["ref_id"], "outreach", OUTREACH_PIPELINE.order).id, ""
    if kind == "apply_fill":
        job = job_store.get_job(item["ref_id"])
        goal = "fill" if (job and job.research_brief.strip() and job.fit_score) else "prepare"
        row = workflows.start(item["ref_id"], goal, exclude=stage.exclude_agents)
        return "queued", row["id"], ""
    return "unsupported_stage", "", f"no executor for {kind} yet"


def dispatch(run_id: str) -> dict:
    run = profiles.get_run(run_id)
    snapshot = profiles.RunProfile.model_validate(run["snapshot"])
    stages = {stage.stage: stage for stage in snapshot.stages}
    limit = snapshot.budget.max_agent_runs
    queued = failures = streak = 0
    stop = ""
    profiles.update_run(run_id, status="running", started_at=now_iso())
    for item in profiles.list_items(run_id):
        if item["decision"] != "selected":
            continue
        if limit is not None and queued >= limit and item["stage"] != "discover":
            profiles.update_item(item["id"], outcome="skipped", detail="budget: max_agent_runs reached")
            continue
        try:
            outcome, child, detail = _dispatch_item(item, stages[item["stage"]])
        except ValueError as error:  # a claim or assignment gate refused: expected, not a crash
            outcome, child, detail = "refused", "", str(error)
        except Exception as error:  # noqa: BLE001 - one bad item must not end the whole day
            outcome, child, detail = "failed", "", f"{type(error).__name__}: {error}"
        profiles.update_item(item["id"], outcome=outcome, child_ref=child, detail=detail)
        queued += outcome == "queued"
        bad = outcome in ("failed", "refused")
        failures += bad
        streak = streak + 1 if bad else 0
        if streak >= snapshot.stop_when.consecutive_failures:
            stop = f"{streak} items in a row failed or were refused"
            break
    return profiles.update_run(run_id, status="stopped" if stop else "dispatched", stop_reason=stop,
                               counters={"queued": queued, "failed_or_refused": failures},
                               finished_at=now_iso())


def describe(run_id: str) -> dict:
    """A run with its items, for the API and the MCP tool."""
    return {**profiles.get_run(run_id), "items": profiles.list_items(run_id)}


# --- schedules -------------------------------------------------------------------------

_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
TICK_SECONDS = 60


def is_due(profile: profiles.RunProfile, now: datetime, last_scheduled: str = "") -> bool:
    """Whether the profile's slot for today has arrived and has not already run. The slot
    is `schedule.at` on one of `schedule.days` in `schedule.tz`; a missed slot still fires
    later the same day (service down at 09:00, back at 09:20), but never twice."""
    schedule = profile.schedule
    if schedule is None or not profile.enabled or not schedule.days:
        return False
    try:
        local = now.astimezone(ZoneInfo(schedule.tz))
    except ZoneInfoNotFoundError:
        return False
    if _DAYS[local.weekday()] not in schedule.days:
        return False
    hour, minute = map(int, schedule.at.split(":"))
    slot = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if local < slot:
        return False
    return not last_scheduled or datetime.fromisoformat(last_scheduled).astimezone(slot.tzinfo) < slot


def run_due(now: datetime | None = None) -> list[dict]:
    """Start every profile whose slot has arrived. One bad profile never blocks the rest."""
    now = now or datetime.now(timezone.utc)
    started = []
    for profile in profiles.list_profiles():
        last = next((r.get("scheduled_for", "") for r in profiles.list_runs(profile.name, 200)
                     if r["trigger"] == "schedule"), "")
        if not is_due(profile, now, last):
            continue
        try:
            run = start(profile, trigger="schedule")
            started.append(profiles.update_run(run["id"], scheduled_for=now.isoformat()))
        except Exception:  # noqa: BLE001
            log.exception("scheduled profile %s failed", profile.name)
    return started


class ScheduleTicker:
    """Checks the profile schedules every minute, whether or not the worker pool is on."""

    def __init__(self, tick: float = TICK_SECONDS):
        self._tick = tick
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="profile-schedules", daemon=True)

    def start(self) -> ScheduleTicker:
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.wait(self._tick):
            try:
                run_due()
            except Exception:  # noqa: BLE001
                log.exception("profile schedule check failed")
