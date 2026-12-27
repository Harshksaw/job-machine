"""Store for the canonical per-listing job workspace.

Documents live in `app.doc_store`: the local JSON file by default, or one row per
dossier in Postgres when DATABASE_URL is set. Every mutation is a single
transaction that reads and writes only the dossier it changes.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import uuid
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, ContextManager
from urllib.parse import parse_qsl, urlencode, urlsplit

from app.regions import reviewed_tier
from app.models import (
    Application,
    ApplicationAnswer,
    ApplicationAnswerInput,
    FollowUpNudge,
    GeneratedApplicationKit,
    JobActivity,
    JobActivityInput,
    JobCaptureInput,
    JobRevision,
    JobSummary,
    JobWorkspace,
    JobWorkspaceInput,
)
from app import doc_store
from app.errors import JobDecisionConflictError, JobStoreError
from app.slug import safe_slug

BASE_DIR = Path(__file__).resolve().parent.parent
STORE_PATH = BASE_DIR / "data" / "jobs.json"
_PRE_SUBMISSION_STATUSES = frozenset(
    {"discovered", "researching", "ready", "applying"}
)
_LOCK = threading.RLock()

_SHEET_STATUS_MAP = {
    "applied": "applied",
    "people-mined": "outreach",
    "outreach-sent": "outreach",
    "outreach-queued": "applying",
    "replied": "outreach",
    "interview": "interview",
    "offer": "offer",
    "rejected": "rejected",
    "skip": "skipped",
    "skipped": "skipped",
}

_DECISION_PATCH = {
    "approve": ("ready", "Apply", "decision", "Approved to apply"),
    "hold": ("researching", "Review later", "decision", "Held for later review"),
    "applied": ("applied", "Await response", "applied", "Marked applied from inbox"),
}

_DECISION_ALLOWED_STATUSES = {
    "approve": {"discovered", "researching"},
    "hold": {"discovered", "researching", "ready", "applying"},
    "applied": {"ready", "applying"},
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read_unlocked() -> list[dict]:
    try:
        raw = STORE_PATH.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    except UnicodeError as exc:
        raise JobStoreError(
            "job dossier store is not valid UTF-8; refusing to overwrite it"
        ) from exc
    except OSError as exc:
        raise JobStoreError("could not read the job dossier store") from exc
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise JobStoreError(
            "job dossier store is malformed; refusing to overwrite it"
        ) from exc
    if not isinstance(data, list):
        raise JobStoreError(
            "job dossier store must contain a JSON list; refusing to overwrite it"
        )
    return [row for row in data if isinstance(row, dict)]


def _write_unlocked(items: list[dict]) -> None:
    STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE_PATH.with_name(f"{STORE_PATH.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(items, indent=2, ensure_ascii=True), encoding="utf-8")
        os.replace(tmp, STORE_PATH)
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass


_COLLECTION = "jobs"
_JSON_BACKEND = doc_store.JsonFileBackend(
    lambda: _read_unlocked(), lambda items: _write_unlocked(items), _LOCK
)
# Tests set this to a SqlBackend to run the same store logic against SQL.
_BACKEND_OVERRIDE = None


def _store():
    return _BACKEND_OVERRIDE or doc_store.sql_backend_from_env() or _JSON_BACKEND


def _transaction():
    return _store().transaction(_COLLECTION)


def _parse(raw: dict | None) -> JobWorkspace | None:
    if raw is None:
        return None
    try:
        return JobWorkspace.model_validate(raw)
    except ValueError:
        return None


def _put(tx, job: JobWorkspace) -> None:
    tx.put(
        job.model_dump(mode="json"),
        {
            "summary": _summary(job).model_dump(mode="json", exclude={"hiring_priority"}),
            "canonical_url": canonical_job_url(job.job_url) or None,
            "match_key": _job_key(job.company, job.role),
            "status": job.status,
            "sort_key": job.updated_at,
        },
    )


def _load_valid_unlocked() -> list[JobWorkspace]:
    return [
        job for job in (_parse(raw) for raw in _store().all(_COLLECTION)) if job is not None
    ]


def _input_from_job(job: JobWorkspace) -> JobWorkspaceInput:
    keys = JobWorkspaceInput.model_fields
    return JobWorkspaceInput.model_validate(
        {key: getattr(job, key) for key in keys}
    )


def _normalized_input(data: JobWorkspaceInput) -> JobWorkspaceInput:
    payload = data.model_dump()
    if data.fit_analysis is not None:
        payload["fit_score"] = data.fit_analysis.score
    return JobWorkspaceInput.model_validate(payload)


def _activity(
    data: JobActivityInput,
    *,
    created_at: str | None = None,
) -> JobActivity:
    now = created_at or _now()
    return JobActivity(
        **data.model_dump(),
        id=uuid.uuid4().hex,
        created_at=now,
    )


def _revision(
    data: JobWorkspaceInput,
    *,
    reason: str,
    changed_fields: list[str],
    created_at: str,
) -> JobRevision:
    return JobRevision(
        id=uuid.uuid4().hex,
        reason=reason,
        changed_fields=changed_fields,
        snapshot=data.model_dump(mode="json"),
        created_at=created_at,
    )


def load_jobs() -> list[JobWorkspace]:
    jobs = _load_valid_unlocked()
    return sorted(jobs, key=lambda job: job.updated_at, reverse=True)


def get_job(job_id: str) -> JobWorkspace | None:
    return _parse(_store().get(_COLLECTION, job_id))


def _summary(job: JobWorkspace) -> JobSummary:
    return JobSummary(
        discovery_region=job.discovery_region,
        reviewed_tier=reviewed_tier(job.research_brief, job.next_action),
        id=job.id,
        company=job.company,
        role=job.role,
        job_url=job.job_url,
        source=job.source,
        location=job.location,
        work_mode=job.work_mode,
        status=job.status,
        priority=job.priority,
        fit_score=job.fit_score,
        recommendation=(
            job.fit_analysis.recommendation if job.fit_analysis else None
        ),
        next_action=job.next_action,
        deadline=job.deadline,
        notes=job.notes,
        tailored_resume_id=job.tailored_resume_id,
        has_cover_letter=bool(job.cover_letter.strip()),
        needs_user_input=any(
            answer.needs_user_input for answer in job.application_answers
        ),
        answer_count=len(job.application_answers),
        activity_count=len(job.activities),
        revision_count=len(job.revisions),
        created_at=job.created_at,
        updated_at=job.updated_at,
    )


def list_summaries() -> list[JobSummary]:
    store = _store()
    if store.has_index:
        # The precomputed summary column: the Inbox never loads full dossiers.
        return [
            JobSummary.model_validate(summary)
            for summary in store.index_values(_COLLECTION, "summary")
            if summary
        ]
    return [_summary(job) for job in load_jobs()]


REPORT_FIELDS = ("status", "source", "fit_score", "updated_at", "activities", "company", "role")

FOLLOW_UP_MIN_DAYS = 7
_FOLLOW_UP_STATUSES = frozenset({"applied", "outreach"})
_RESPONSE_ACTIVITY_KINDS = frozenset({"reply", "interview"})


def report_rows() -> list[dict]:
    """Just the fields the Settings stats need, without each dossier's JD and revisions."""
    return _store().fields(_COLLECTION, REPORT_FIELDS)


def _activity_time(activity: JobActivity) -> datetime | None:
    value = activity.occurred_at or activity.created_at
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def follow_up_nudges(*, now: datetime | None = None) -> list[FollowUpNudge]:
    """Return strong applied listings that need an approval-gated follow up.

    This is deliberately read-only. A nudge is eligible seven days after the most
    recent logged application and remains visible as overdue until a reply or
    interview is logged. The returned text is a draft, never a send instruction.
    """
    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=timezone.utc)
    else:
        current_time = current_time.astimezone(timezone.utc)

    nudges: list[FollowUpNudge] = []
    for job in load_jobs():
        if (job.fit_score or 0) < 8 or job.status not in _FOLLOW_UP_STATUSES:
            continue
        applications = [
            event_time
            for activity in job.activities
            if activity.kind == "applied"
            if (event_time := _activity_time(activity)) is not None
        ]
        if not applications:
            continue
        applied_at = max(applications)
        if any(
            response_at is not None and response_at >= applied_at
            for activity in job.activities
            if activity.kind in _RESPONSE_ACTIVITY_KINDS
            for response_at in [_activity_time(activity)]
        ):
            continue
        age_days = (current_time - applied_at).days
        if age_days < FOLLOW_UP_MIN_DAYS:
            continue
        state = "due" if age_days <= 10 else "overdue"
        application_date = applied_at.date().isoformat()
        nudges.append(
            FollowUpNudge(
                job_id=job.id,
                company=job.company,
                role=job.role,
                application_date=application_date,
                age_days=age_days,
                state=state,
                draft=(
                    "Hello,\n\n"
                    f"I wanted to follow up on my application for the {job.role} "
                    f"role at {job.company}, submitted on {application_date}. "
                    "I remain interested in the work your team is doing and would "
                    "be glad to share anything else that would help.\n\n"
                    "Thank you for your time."
                ),
            )
        )
    return sorted(nudges, key=lambda nudge: (-nudge.age_days, nudge.company, nudge.role))


def add_job(data: JobWorkspaceInput, *, session: str = "") -> JobWorkspace:
    normalized = _normalized_input(data)
    with _transaction() as tx:
        now = _now()
        activity = _activity(
            JobActivityInput(
                kind="created",
                title="Job dossier created",
                detail=f"{normalized.company} - {normalized.role}",
                session=session,
            ),
            created_at=now,
        )
        revision = _revision(
            normalized,
            reason="Initial dossier",
            changed_fields=list(JobWorkspaceInput.model_fields),
            created_at=now,
        )
        job = JobWorkspace(
            **normalized.model_dump(),
            id=uuid.uuid4().hex,
            activities=[activity],
            revisions=[revision],
            created_at=now,
            updated_at=now,
        )
        _put(tx, job)
        return job


def update_job(
    job_id: str,
    data: JobWorkspaceInput,
    *,
    reason: str = "Dossier updated",
    activity_kind: str = "updated",
    session: str = "",
) -> JobWorkspace | None:
    normalized = _normalized_input(data)
    with _transaction() as tx:
        current = _parse(tx.get(job_id))
        if current is None:
            return None

        before = _input_from_job(current)
        if "discovery_region" not in data.model_fields_set:
            normalized = normalized.model_copy(update={"discovery_region": before.discovery_region})
        changed_fields = [
            key
            for key in JobWorkspaceInput.model_fields
            if getattr(before, key) != getattr(normalized, key)
        ]
        if not changed_fields:
            return current

        now = _now()
        changed_label = ", ".join(field.replace("_", " ") for field in changed_fields)
        activity = _activity(
            JobActivityInput(
                kind=activity_kind,
                title=reason,
                detail=f"Changed: {changed_label}",
                session=session,
            ),
            created_at=now,
        )
        revision = _revision(
            normalized,
            reason=reason,
            changed_fields=changed_fields,
            created_at=now,
        )
        updated = JobWorkspace(
            **normalized.model_dump(),
            id=current.id,
            activities=[*current.activities, activity],
            revisions=[*current.revisions, revision],
            created_at=current.created_at,
            updated_at=now,
        )
        _put(tx, updated)
        return updated



# Rule 2: a fit of 6 or more is worth applying to; below that it is held for review.
FIT_APPLY_FLOOR = 6


def _with_fit_synced(current: JobWorkspace, fields: dict) -> dict:
    """A patch of fit_score alone would be undone by _normalized_input, which copies
    fit_analysis.score into fit_score. Move the stored analysis with the new score so
    the patch takes effect."""
    score = fields.get("fit_score")
    if "fit_analysis" in fields or current.fit_analysis is None or not isinstance(score, int):
        return fields
    previous = current.fit_analysis.recommendation
    recommendation = "apply" if score >= FIT_APPLY_FLOOR else ("skip" if previous == "skip" else "review")
    analysis = current.fit_analysis.model_copy(update={"score": score, "recommendation": recommendation})
    return {**fields, "fit_analysis": analysis.model_dump()}


class Merge:
    """A patch value worked out from the dossier as it is inside the write transaction,
    not from a copy read earlier, so an edit made meanwhile (Harsh, another tool) is
    merged instead of overwritten. `compute(current)` returns the new value, or
    UNCHANGED to leave the field alone."""

    def __init__(self, compute: Callable[[JobWorkspace], object]):
        self.compute = compute


UNCHANGED = object()


def append_note(line: str) -> Merge:
    """Append one line to the notes as they are at write time."""

    def compute(current: JobWorkspace) -> str:
        notes = (current.notes or "").rstrip("\n")
        return f"{notes}\n{line}" if notes else line

    return Merge(compute)


def _question_key(question: str) -> str:
    return " ".join(question.lower().split())


def add_answers(new: list[ApplicationAnswer]) -> Merge:
    """Add answers for questions the dossier has no answer to at write time; an answer
    saved meanwhile for the same question wins."""

    def compute(current: JobWorkspace):
        answers = list(current.application_answers)
        seen = {_question_key(a.question) for a in answers}
        added = [a for a in new if _question_key(a.question) not in seen]
        if not added:
            return UNCHANGED
        return [a.model_dump() for a in (*answers, *added)]

    return Merge(compute)


def replace_answers(updated: list[ApplicationAnswer], *, was: dict[str, str]) -> Merge:
    """Replace answers by id, each only while it is unchanged since it was read (its
    `updated_at` still equals `was[id]`), so an answer edited meanwhile survives."""
    by_id = {a.id: a for a in updated}

    def compute(current: JobWorkspace):
        changed = False
        answers = []
        for answer in current.application_answers:
            replacement = by_id.get(answer.id)
            if replacement is not None and was.get(answer.id) == answer.updated_at:
                answers.append(replacement)
                changed = True
            else:
                answers.append(answer)
        return [a.model_dump() for a in answers] if changed else UNCHANGED

    return Merge(compute)


def last_writer(job: JobWorkspace, field: str) -> str:
    """The reason of the newest revision that changed `field` ("" when none did). A
    pipeline step writes "Pipeline run <id> step <name>", so this says whether a value
    is still the one a run wrote or was edited since."""
    for revision in reversed(job.revisions):
        if field in revision.changed_fields:
            return revision.reason
    return ""


def _resolve(current: JobWorkspace, fields: dict) -> dict:
    resolved = {}
    for key, value in fields.items():
        if isinstance(value, Merge):
            value = value.compute(current)
            if value is UNCHANGED:
                continue
        resolved[key] = value
    return resolved


def patch_job(
    job_id: str,
    fields: dict,
    *,
    reason: str = "Dossier patched",
    activity_kind: str = "updated",
    session: str = "",
    guard: Callable[[], ContextManager] | None = None,
) -> JobWorkspace | None:
    """Change only the named fields. A full PUT saves a left out field as blank, which
    is how agents have wiped cover letters; a patch cannot. Unknown names raise. A
    `Merge` value is computed from the dossier inside the write transaction.

    `guard`, when given, is entered inside the write transaction before the read and
    held until the write, so a check it makes (the pipeline's lease) and the write are
    one atomic step; whatever it raises aborts the patch."""
    unknown = sorted(set(fields) - set(JobWorkspaceInput.model_fields))
    if unknown:
        raise ValueError(f"unknown dossier fields: {', '.join(unknown)}")
    with _transaction(), (guard() if guard is not None else nullcontext()):
        current = get_job(job_id)
        if current is None:
            return None
        fields = _with_fit_synced(current, _resolve(current, fields))
        if not fields:
            return current
        merged = JobWorkspaceInput.model_validate(
            {**_input_from_job(current).model_dump(), **fields}
        )
        return update_job(
            job_id, merged, reason=reason, activity_kind=activity_kind, session=session
        )

def apply_decision(
    job_id: str,
    decision: str,
    *,
    session: str = "Inbox",
) -> JobWorkspace | None:
    with _transaction() as tx:
        current = _parse(tx.get(job_id))
        if current is not None:
            allowed_statuses = _DECISION_ALLOWED_STATUSES[decision]
            if current.status not in allowed_statuses:
                allowed_label = ", ".join(sorted(allowed_statuses))
                raise JobDecisionConflictError(
                    f"cannot {decision} a job in status {current.status}; "
                    f"expected one of: {allowed_label}"
                )

            status, next_action, kind, title = _DECISION_PATCH[decision]
            if (current.fit_score or 0) >= 8:
                if decision == "approve":
                    next_action = "Apply; reach out to people at the company"
                elif decision == "applied":
                    next_action = "Reach out to people at the company"

            before = _input_from_job(current)
            after = before.model_copy(
                update={"status": status, "next_action": next_action}
            )
            changed_fields = [
                key
                for key in ("status", "next_action")
                if getattr(before, key) != getattr(after, key)
            ]
            now = _now()
            activity = _activity(
                JobActivityInput(
                    kind=kind,
                    title=title,
                    detail=(
                        f"{current.company} — {current.role}. "
                        f"Status set to {status}."
                    ),
                    session=session,
                ),
                created_at=now,
            )
            revisions = current.revisions
            if changed_fields:
                revisions = [
                    *revisions,
                    _revision(
                        after,
                        reason=title,
                        changed_fields=changed_fields,
                        created_at=now,
                    ),
                ]
            updated = JobWorkspace(
                **after.model_dump(),
                id=current.id,
                activities=[*current.activities, activity],
                revisions=revisions,
                created_at=current.created_at,
                updated_at=now,
            )
            _put(tx, updated)
            return updated
        return None


def delete_job(job_id: str) -> bool:
    with _transaction() as tx:
        return tx.delete(job_id)


CLAIM_WINDOW = timedelta(hours=2)
_PIPELINE_CLAIM = re.compile(r"^pipeline (\S+)$")
# Optional run id -> status lookup for runs the local store does not hold (set by Mac scripts).
PIPELINE_RUN_STATUS: "Callable[[str], str | None] | None" = None


def claim_released(event: JobActivity) -> bool:
    """A claim whose owner has finished no longer blocks anyone: a completed or blocked workflow
    (data/workflows/<id>.json; a blocked one has stopped working and is retried under its own id,
    which keeps its claim) or a pipeline run in a terminal status. A claim whose owner
    is unknown, or that belongs to another tool, stays live until the window lapses."""
    owner = event.session or event.title.removeprefix("Claimed by ").strip()
    if owner.startswith("Workflow "):
        workflow_file = BASE_DIR / "data" / "workflows" / f"{owner.removeprefix('Workflow ')}.json"
        try:
            return json.loads(workflow_file.read_text()).get("status") in ("completed", "blocked")
        except (OSError, json.JSONDecodeError, AttributeError):
            return False
    match = _PIPELINE_CLAIM.match(owner) or _PIPELINE_CLAIM.match(event.title.removeprefix("Claimed by ").strip())
    if match is None:
        return False
    from app.pipeline import store as pipeline_store  # lazy: the pipeline imports this module
    from app.pipeline.models import TERMINAL_STATUSES
    try:
        run = pipeline_store.get_run(match.group(1))
    except Exception:
        run = None
    if run is not None:
        return run.status in TERMINAL_STATUSES
    # 2026-12-27: Mac scripts read dossiers from the VPS, whose pipeline runs are not in the
    # local store, so finished research held its claim for the full 2 hour window. They set
    # PIPELINE_RUN_STATUS to ask the VPS API for the run's status instead.
    if PIPELINE_RUN_STATUS is not None:
        try:
            return (PIPELINE_RUN_STATUS(match.group(1)) or "") in TERMINAL_STATUSES
        except Exception:
            return False
    return False


def claim_conflict(job: JobWorkspace, session: str, *, now: datetime | None = None) -> tuple[str, bool]:
    """The one claim check shared by workflows, pipeline runs and quick fill (AGENTS.md:
    skip a dossier another session claimed in the last 2 hours). Returns the title of the
    blocking claim ("" when free) and whether this session already holds a claim."""
    cutoff = (now or datetime.now(timezone.utc)) - CLAIM_WINDOW
    own = False
    for event in reversed(job.activities):
        if not event.title.lower().startswith("claimed by"):
            continue
        if event.session == session or event.title == f"Claimed by {session}":
            own = True  # this session's own claim, from before a resume or retry
            continue
        when = _activity_time(event)
        if when is not None and when <= cutoff:
            continue
        if claim_released(event):
            continue
        return event.title[:200], own
    return "", own


def claim_pipeline_job(job_id: str, session: str, *, filling: bool) -> JobWorkspace:
    with _transaction() as tx:
        job = _parse(tx.get(job_id))
        if job is None:
            raise ValueError("Dossier no longer exists")
        if job.status not in _PRE_SUBMISSION_STATUSES or any(a.kind == "applied" for a in job.activities):
            raise ValueError("Dossier is closed or already applied")
        if filling and (job.fit_score or 0) < 6:
            raise ValueError("Application needs a saved fit score of at least 6")
        blocking, _own = claim_conflict(job, session)
        if blocking:
            raise ValueError(blocking)
        claim = JobActivityInput(title=f"Claimed by {session}", session=session)
        updated = job.model_copy(update={"activities": [*job.activities, _activity(claim)], "updated_at": _now()})
        _put(tx, updated)
        return updated


def add_activity(job_id: str, data: JobActivityInput) -> JobWorkspace | None:
    with _transaction() as tx:
        current = _parse(tx.get(job_id))
        if current is not None:
            if data.external_id and any(
                event.external_id == data.external_id for event in current.activities
            ):
                return current

            now = _now()
            patch: dict = {
                "activities": [*current.activities, _activity(data)],
                "updated_at": now,
            }
            # Rule 8's re-send gate reads status, not the activity log. Agents reliably
            # log the submission and then forget to advance the dossier, which left
            # applied listings sitting at "applying" and open to a duplicate submit.
            if data.kind == "applied" and current.status in _PRE_SUBMISSION_STATUSES:
                patch["status"] = "applied"
            updated = current.model_copy(update=patch)
            _put(tx, updated)
            return updated
        return None


def add_activity_unless(
    job_id: str,
    data: JobActivityInput,
    refuse: Callable[[JobWorkspace], str],
) -> tuple[JobWorkspace | None, str]:
    """Add an activity only when ``refuse`` returns "" for the dossier as it is inside the
    write transaction; otherwise write nothing and return its reason. Check and write
    are one transaction, so two pipeline runs cannot both claim the same dossier."""
    with _transaction() as tx:
        current = _parse(tx.get(job_id))
        if current is None:
            return None, ""
        reason = refuse(current)
        if reason:
            return current, reason
        updated = current.model_copy(
            update={"activities": [*current.activities, _activity(data)], "updated_at": _now()}
        )
        _put(tx, updated)
        return updated, ""


def restore_revision(
    job_id: str,
    revision_id: str,
    *,
    session: str = "",
) -> JobWorkspace | None:
    current = get_job(job_id)
    if current is None:
        return None
    revision = next((item for item in current.revisions if item.id == revision_id), None)
    if revision is None:
        return None
    restored = JobWorkspaceInput.model_validate(revision.snapshot)
    return update_job(
        job_id,
        restored,
        reason=f"Restored revision: {revision.reason}",
        activity_kind="restored",
        session=session,
    )


def apply_generated_kit(
    job_id: str,
    kit: GeneratedApplicationKit,
    *,
    session: str = "",
) -> JobWorkspace | None:
    current = get_job(job_id)
    if current is None:
        return None
    data = _input_from_job(current)
    updated = data.model_copy(
        update={
            "fit_score": kit.analysis.score,
            "fit_analysis": kit.analysis,
            "cover_letter": kit.cover_letter,
            "status": (
                "ready"
                if kit.analysis.recommendation == "apply"
                and current.status in {"discovered", "researching"}
                else current.status
            ),
        }
    )
    return update_job(
        job_id,
        updated,
        reason="Application kit generated",
        activity_kind="generated",
        session=session,
    )


def attach_resume(
    job_id: str,
    resume_id: str,
    *,
    session: str = "",
) -> JobWorkspace | None:
    current = get_job(job_id)
    if current is None:
        return None
    updated = _input_from_job(current).model_copy(
        update={"tailored_resume_id": resume_id}
    )
    return update_job(
        job_id,
        updated,
        reason="Tailored resume attached",
        activity_kind="resume",
        session=session,
    )


def sync_tailor_context(
    job_id: str,
    jd_text: str,
    job_url: str | None,
    *,
    session: str = "",
) -> JobWorkspace | None:
    current = get_job(job_id)
    if current is None:
        return None
    patch: dict = {"jd_text": jd_text}
    if job_url and job_url.strip():
        patch["job_url"] = job_url
    updated = _input_from_job(current).model_copy(update=patch)
    return update_job(
        job_id,
        updated,
        reason="Tailoring context saved",
        activity_kind="resume",
        session=session,
    )


def add_answer(
    job_id: str,
    data: ApplicationAnswerInput,
    *,
    session: str = "",
) -> JobWorkspace | None:
    current = get_job(job_id)
    if current is None:
        return None
    now = _now()
    answer = ApplicationAnswer(
        **data.model_dump(),
        id=uuid.uuid4().hex,
        created_at=now,
        updated_at=now,
    )
    updated = _input_from_job(current).model_copy(
        update={"application_answers": [*current.application_answers, answer]}
    )
    return update_job(
        job_id,
        updated,
        reason="Application answer added",
        activity_kind="answer",
        session=session,
    )


def replace_answer(
    job_id: str,
    answer_id: str,
    data: ApplicationAnswerInput,
    *,
    session: str = "",
) -> JobWorkspace | None:
    current = get_job(job_id)
    if current is None:
        return None
    existing = next(
        (answer for answer in current.application_answers if answer.id == answer_id),
        None,
    )
    if existing is None:
        return None
    replacement = ApplicationAnswer(
        **data.model_dump(),
        id=existing.id,
        created_at=existing.created_at,
        updated_at=_now(),
    )
    answers = [
        replacement if answer.id == answer_id else answer
        for answer in current.application_answers
    ]
    updated = _input_from_job(current).model_copy(
        update={"application_answers": answers}
    )
    return update_job(
        job_id,
        updated,
        reason="Application answer updated",
        activity_kind="answer",
        session=session,
    )


def delete_answer(
    job_id: str,
    answer_id: str,
    *,
    session: str = "",
) -> JobWorkspace | None:
    current = get_job(job_id)
    if current is None:
        return None
    answers = [
        answer for answer in current.application_answers if answer.id != answer_id
    ]
    if len(answers) == len(current.application_answers):
        return None
    updated = _input_from_job(current).model_copy(
        update={"application_answers": answers}
    )
    return update_job(
        job_id,
        updated,
        reason="Application answer removed",
        activity_kind="answer",
        session=session,
    )


def _job_key(company: str, role: str) -> str:
    return safe_slug(company, role)


# The same posting reaches us under several URL spellings: Greenhouse serves both
# boards.greenhouse.io and job-boards.greenhouse.io, Ashby adds /application on the
# apply page, and LinkedIn appends per-visit tracking. Comparing raw strings let those
# variants create a second dossier, which defeated the rule 8 re-send gate.
_HOST_ALIASES = {
    "job-boards.greenhouse.io": "boards.greenhouse.io",
    "job-boards.eu.greenhouse.io": "boards.greenhouse.io",
}

_APPLY_SUFFIXES = {"application", "apply"}

_TRACKING_PARAMS = {
    "refid",
    "trackingid",
    "trk",
    "trkinfo",
    "lipi",
    "licu",
    "ebp",
    "position",
    "pagenum",
    "originalsubdomain",
    "midtoken",
    "midsig",
    "gclid",
    "fbclid",
}


def canonical_job_url(job_url: str) -> str:
    """Identity form of a posting URL, so host and tracking variants compare equal.

    Query parameters are kept unless they are known tracking noise, because some
    boards carry the posting id in the query (CookUnity uses ?gh_jid=...).
    """
    raw = (job_url or "").strip()
    if not raw:
        return ""
    parsed = urlsplit(raw if "//" in raw else f"https://{raw}")
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    host = _HOST_ALIASES.get(host, host)
    segments = [segment for segment in parsed.path.split("/") if segment]
    while segments and segments[-1].lower() in _APPLY_SUFFIXES:
        segments.pop()
    kept = sorted(
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if key.lower() not in _TRACKING_PARAMS and not key.lower().startswith("utm_")
    )
    canonical = host + "/" + "/".join(segments)
    if kept:
        canonical += "?" + urlencode(kept)
    return canonical


def find_matching_job(
    company: str,
    role: str,
    job_url: str = "",
) -> JobWorkspace | None:
    store = _store()
    clean_url = job_url.strip()
    key = _job_key(company, role)
    if store.has_index:
        # Indexed lookups, newest first, so dedupe never loads every dossier.
        def by(field: str, value: str) -> list[JobWorkspace]:
            parsed = (_parse(raw) for raw in store.find(_COLLECTION, field, value))
            return [job for job in parsed if job is not None]

        url_matches = by("canonical_url", canonical_job_url(clean_url)) if clean_url else []
        candidates = by("match_key", key)
    else:
        jobs = load_jobs()
        url_matches = (
            [job for job in jobs if canonical_job_url(job.job_url) == canonical_job_url(clean_url)]
            if clean_url
            else []
        )
        candidates = [job for job in jobs if _job_key(job.company, job.role) == key]
    if url_matches:
        return url_matches[0]
    if not candidates:
        return None
    if clean_url:
        blank_url = next((job for job in candidates if not job.job_url.strip()), None)
        if blank_url is not None:
            return blank_url
        return None
    return candidates[0]


def capture_job(data: JobCaptureInput) -> tuple[JobWorkspace, bool]:
    """Create or enrich a dossier from an agent/browser search session.

    One transaction, so two captures of the same listing cannot both miss the
    dedupe lookup and create two dossiers.
    """
    with _transaction():
        return _capture_job(data)


def _capture_job(data: JobCaptureInput) -> tuple[JobWorkspace, bool]:
    current = find_matching_job(data.company, data.role, data.job_url)
    if current is None:
        return (
            add_job(
                JobWorkspaceInput(
                    discovery_region=data.discovery_region,
                    company=data.company,
                    role=data.role,
                    job_url=data.job_url,
                    source=data.source,
                    location=data.location,
                    work_mode=data.work_mode,
                    status=data.status or "discovered",
                    fit_score=data.fit_score,
                    jd_text=data.jd_text,
                    company_context=data.company_context,
                    why_this_role=data.why_this_role,
                    notes=data.notes,
                    next_action=data.next_action,
                    deadline=data.deadline,
                ),
                session=data.session,
            ),
            True,
        )

    current_input = _input_from_job(current)
    patch: dict = {
        "company": data.company,
        "role": data.role,
    }
    for field in (
        "job_url",
        "source",
        "location",
        "work_mode",
        "jd_text",
        "company_context",
        "why_this_role",
        "notes",
        "next_action",
        "deadline",
    ):
        value = getattr(data, field)
        if value.strip():
            patch[field] = value
    if data.status is not None:
        patch["status"] = data.status
    if data.discovery_region is not None:
        patch["discovery_region"] = data.discovery_region
    if data.fit_score is not None:
        patch["fit_score"] = data.fit_score

    updated = update_job(
        current.id,
        current_input.model_copy(update=patch),
        reason="Session capture synchronized",
        activity_kind="captured",
        session=data.session,
    )
    if updated is not None and updated.updated_at != current.updated_at:
        return updated, False
    revisited = add_activity(
        current.id,
        JobActivityInput(
            kind="captured",
            title="Listing revisited",
            session=data.session,
        ),
    )
    return revisited or current, False


def _sheet_fingerprint(application: Application) -> str:
    payload = "|".join(
        (
            application.company,
            application.role,
            application.job_url,
            application.status,
            application.timestamp,
            application.notes,
            application.people,
            application.outreach,
        )
    )
    return "sheet:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def upsert_application(
    application: Application,
    *,
    session: str = "Sheet import",
) -> tuple[JobWorkspace, bool]:
    with _transaction():
        return _upsert_application(application, session=session)


def _upsert_application(
    application: Application,
    *,
    session: str,
) -> tuple[JobWorkspace, bool]:
    current = find_matching_job(
        application.company,
        application.role,
        application.job_url,
    )
    mapped_status = _SHEET_STATUS_MAP.get(
        application.status.strip().lower(),
        "discovered",
    )
    try:
        fit_score = int(float(application.fit)) if application.fit.strip() else None
    except ValueError:
        fit_score = None
    if fit_score is not None and not 1 <= fit_score <= 10:
        fit_score = None

    created = current is None
    if current is None:
        current = add_job(
            JobWorkspaceInput(
                company=application.company or "Unknown company",
                role=application.role or "Unknown role",
                job_url=application.job_url,
                source=application.source,
                status=mapped_status,
                fit_score=fit_score,
                company_context=application.hooks,
                notes=application.notes,
                tailored_resume_id=application.tailored_resume_id,
            ),
            session=session,
        )
    else:
        data = _input_from_job(current)
        patch: dict = {}
        for field, incoming in (
            ("job_url", application.job_url),
            ("source", application.source),
            ("company_context", application.hooks),
            ("notes", application.notes),
        ):
            if incoming.strip() and not getattr(data, field).strip():
                patch[field] = incoming
        if application.tailored_resume_id and not data.tailored_resume_id:
            patch["tailored_resume_id"] = application.tailored_resume_id
        if fit_score is not None and data.fit_score is None:
            patch["fit_score"] = fit_score
        latest_sheet_time = max(
            (
                event.occurred_at or ""
                for event in current.activities
                if event.kind == "sheet"
            ),
            default="",
        )
        status_is_current = (
            not latest_sheet_time
            or (
                bool(application.timestamp)
                and application.timestamp >= latest_sheet_time
            )
        )
        if (
            status_is_current
            and mapped_status != "discovered"
            and data.status not in {"offer", "archived"}
        ):
            patch["status"] = mapped_status
        if patch:
            current = update_job(
                current.id,
                data.model_copy(update=patch),
                reason="Sheet fields synchronized",
                activity_kind="import",
                session=session,
            ) or current

    detail_parts = [
        value
        for value in (
            application.notes,
            f"People: {application.people}" if application.people else "",
            f"Hooks: {application.hooks}" if application.hooks else "",
            f"Outreach: {application.outreach}" if application.outreach else "",
        )
        if value
    ]
    current = add_activity(
        current.id,
        JobActivityInput(
            kind="sheet",
            title=f"Sheet event: {application.status or 'logged'}",
            detail="\n".join(detail_parts),
            session=session,
            occurred_at=application.timestamp or None,
            external_id=_sheet_fingerprint(application),
        ),
    ) or current
    return current, created
