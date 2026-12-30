"""Canonical job-dossier API for the single-user local workspace."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from fastapi import APIRouter, Body, HTTPException, Query

from app import application_kit, job_store, people_store, session_store, wording
from app.bank import load_bank
from app.errors import (
    ClaudeCliError,
    JobDecisionConflictError,
    JobGenerationError,
    JobStoreError,
    PeopleStoreError,
)
from app.models import (
    Application,
    ApplicationAnswerInput,
    FollowUpNudge,
    GenerateAnswerRequest,
    JobActivityInput,
    JobCaptureInput,
    JobDecisionInput,
    JobSummary,
    Person,
    PersonInput,
    SessionEventInput,
    TailoredResumeMeta,
    JobWorkspace,
    JobWorkspaceInput,
)

BASE_DIR = Path(__file__).resolve().parent.parent
BANK_PATH = BASE_DIR / "content" / "resume_bank.yaml"
OUTPUT_DIR = BASE_DIR / "output"

_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
logger = logging.getLogger(__name__)

router = APIRouter()


def _validate_id(value: str, label: str = "job") -> None:
    if ".." in value or not _ID_RE.match(value):
        raise HTTPException(status_code=400, detail=f"invalid {label} id")


def _get_job_or_404(job_id: str) -> JobWorkspace:
    _validate_id(job_id)
    job = job_store.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job dossier not found")
    return job


def _mirror_activity(job_id: str, data: JobActivityInput) -> None:
    if not data.session:
        return
    try:
        session_store.append_event(
            SessionEventInput(
                session=data.session,
                kind=data.kind,
                title=data.title,
                detail=data.detail,
                job_id=job_id,
                occurred_at=data.occurred_at or getattr(data, "created_at", None),
                external_id=data.external_id,
            )
        )
    except OSError:
        logger.exception(
            "job activity persisted but could not be mirrored to the session log",
            extra={"job_id": job_id, "session": data.session},
        )


def _append_job_activity(
    job_id: str,
    data: JobActivityInput,
) -> JobWorkspace | None:
    updated = job_store.add_activity(job_id, data)
    if updated is not None:
        _mirror_activity(job_id, data)
    return updated


def _enrich_from_tailored_meta(
    job: JobWorkspace,
    application: Application,
    session: str,
) -> JobWorkspace:
    resume_id = application.tailored_resume_id
    if not resume_id or job.jd_text.strip():
        return job
    meta_path = OUTPUT_DIR / resume_id / "meta.json"
    try:
        meta = TailoredResumeMeta.model_validate_json(
            meta_path.read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return job
    enriched, _ = job_store.capture_job(
        JobCaptureInput(
            company=job.company,
            role=job.role,
            job_url=job.job_url or meta.job_url or "",
            jd_text=meta.jd_text,
            session=session,
        )
    )
    return enriched


@router.get("/api/jobs", response_model=list[JobSummary])
def list_jobs(
    q: str | None = None,
    status: str | None = None,
) -> list[JobSummary]:
    jobs = job_store.list_summaries()
    if q and q.strip():
        query = q.strip().lower()
        jobs = [
            job
            for job in jobs
            if query in job.company.lower()
            or query in job.role.lower()
            or query in job.source.lower()
            or query in job.location.lower()
            or query in job.next_action.lower()
        ]
    if status and status.strip():
        jobs = [job for job in jobs if job.status == status.strip().lower()]
    people = people_store.load_people()
    return [
        job.model_copy(
            update={
                "person_count": sum(
                    people_store.person_matches_job(
                        person,
                        job.id,
                        job.company,
                        job.role,
                    )
                    for person in people
                ),
                "queued_person_count": sum(
                    person.status == "queued"
                    and people_store.person_matches_job(
                        person,
                        job.id,
                        job.company,
                        job.role,
                    )
                    for person in people
                ),
            }
        )
        for job in jobs
    ]


@router.get("/api/jobs/follow-ups", response_model=list[FollowUpNudge])
def list_follow_up_nudges() -> list[FollowUpNudge]:
    """Read-only approval queue. It cannot send or approve a message."""
    return job_store.follow_up_nudges()


@router.post("/api/jobs", response_model=JobWorkspace, status_code=201)
def create_job(
    data: JobWorkspaceInput,
    session: str = Query(default=""),
) -> JobWorkspace:
    return job_store.add_job(data, session=session)


@router.post(
    "/api/jobs/from-application",
    response_model=JobWorkspace,
)
def create_from_application(
    application: Application,
    session: str = Query(default="Pipeline"),
) -> JobWorkspace:
    job, _ = job_store.upsert_application(application, session=session)
    return _enrich_from_tailored_meta(job, application, session)


@router.post("/api/jobs/capture", response_model=JobWorkspace)
def capture_job(data: JobCaptureInput) -> JobWorkspace:
    job, _ = job_store.capture_job(data)
    return job


@router.get("/api/jobs/{job_id}", response_model=JobWorkspace)
def get_job(job_id: str) -> JobWorkspace:
    return _get_job_or_404(job_id)


@router.get("/api/jobs/{job_id}/people", response_model=list[Person])
def list_job_people(job_id: str) -> list[Person]:
    job = _get_job_or_404(job_id)
    return people_store.people_for_job(job.id, job.company, job.role)


@router.get("/api/jobs/{job_id}/apply-sheet")
def get_apply_sheet(job_id: str) -> dict:
    """The apply sheet as markdown, plus the keyword split, for the dashboard Sheet tab."""
    from app import apply_sheet

    job = _get_job_or_404(job_id)
    people = people_store.people_for_job(job.id, job.company, job.role)
    text = apply_sheet.bank_text(BANK_PATH)
    job_data = job.model_dump(mode="json")
    keywords = (job_data.get("fit_analysis") or {}).get("keywords") or []
    on_resume, not_on_bank = apply_sheet.split_keywords(keywords, text)
    return {
        "markdown": apply_sheet.sheet(job_data, [p.model_dump(mode="json") for p in people], text),
        "keywords_on_resume": on_resume,
        "keywords_not_on_bank": not_on_bank,
    }


@router.post("/api/jobs/{job_id}/people", response_model=Person, status_code=201)
def add_job_person(
    job_id: str,
    data: PersonInput,
    session: str = Query(default="Inbox"),
) -> Person:
    job = _get_job_or_404(job_id)
    payload = data.model_copy(
        update={
            "job_id": job.id,
            "company": data.company.strip() or job.company,
            "role": data.role or job.role,
        }
    )
    person = people_store.add_person(payload)
    try:
        updated = _append_job_activity(
            job_id,
            JobActivityInput(
                kind="research",
                title=f"Added {person.name} to reach",
                detail=(
                    f"{person.name}"
                    + (f", {person.title}" if person.title else "")
                    + f" saved on this listing. Status {person.status}."
                ),
                session=session,
            ),
        )
    except (JobStoreError, OSError):
        logger.exception(
            "person persisted but the job activity could not be recorded",
            extra={"job_id": job_id, "person_id": person.id},
        )
        return person

    if updated is None:
        try:
            people_store.delete_person(person.id)
            still_exists = people_store.person_exists(person.id)
        except (OSError, PeopleStoreError, ValueError):
            logger.exception(
                "job disappeared and the newly created person could not be rolled back",
                extra={"job_id": job_id, "person_id": person.id},
            )
            raise HTTPException(
                status_code=500,
                detail=(
                    "job disappeared after person creation and contact rollback failed"
                ),
            )
        if still_exists:
            logger.error(
                "job disappeared and the newly created person remains pinned to it",
                extra={"job_id": job_id, "person_id": person.id},
            )
            raise HTTPException(
                status_code=500,
                detail=(
                    "job disappeared after person creation and contact rollback failed"
                ),
            )
        raise HTTPException(status_code=404, detail="job dossier no longer exists")
    return person


_PIPELINE_FIELDS = ("form_fields", "review")


@router.put("/api/jobs/{job_id}", response_model=JobWorkspace)
def replace_job(
    job_id: str,
    data: JobWorkspaceInput,
    session: str = Query(default=""),
) -> JobWorkspace:
    current = _get_job_or_404(job_id)
    # The dashboard bundle sends a fixed field list that predates the pipeline fields,
    # so a field it leaves out keeps its stored value instead of being saved blank.
    kept = {
        name: getattr(current, name)
        for name in _PIPELINE_FIELDS
        if name not in data.model_fields_set
    }
    if kept:
        data = data.model_copy(update=kept)
    updated = job_store.update_job(job_id, data, session=session)
    if updated is None:
        raise HTTPException(status_code=404, detail="job dossier not found")
    if not session.startswith("pipeline ") and current.cover_letter.strip() and updated.cover_letter.strip() != current.cover_letter.strip():
        try:
            wording.record_edit(
                "cover_letter",
                current.cover_letter,
                updated.cover_letter,
                job_id=job_id,
                company=updated.company,
                role=updated.role,
            )
        except Exception:
            logger.exception("failed to record cover letter wording edit", extra={"job_id": job_id})
    return updated



@router.patch("/api/jobs/{job_id}", response_model=JobWorkspace)
def patch_job(
    job_id: str,
    fields: dict = Body(...),
    session: str = Query(default=""),
) -> JobWorkspace:
    current = _get_job_or_404(job_id)
    if not fields:
        raise HTTPException(status_code=422, detail="no fields to change")
    try:
        updated = job_store.patch_job(job_id, fields, session=session)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="job dossier not found")
    if (
        "cover_letter" in fields
        and not session.startswith("pipeline ")
        and current.cover_letter.strip()
        and updated.cover_letter.strip() != current.cover_letter.strip()
    ):
        try:
            wording.record_edit(
                "cover_letter",
                current.cover_letter,
                updated.cover_letter,
                job_id=job_id,
                company=updated.company,
                role=updated.role,
            )
        except Exception:
            logger.exception("failed to record cover letter wording edit", extra={"job_id": job_id})
    return updated

@router.post("/api/jobs/{job_id}/decision", response_model=JobWorkspace)
def decide_job(job_id: str, data: JobDecisionInput) -> JobWorkspace:
    _get_job_or_404(job_id)
    try:
        updated = job_store.apply_decision(
            job_id,
            data.decision,
            session=data.session,
        )
    except JobDecisionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="job dossier not found")
    _mirror_activity(job_id, updated.activities[-1])
    return updated


@router.delete("/api/jobs/{job_id}", status_code=204)
def delete_job(job_id: str) -> None:
    _validate_id(job_id)
    if not job_store.delete_job(job_id):
        raise HTTPException(status_code=404, detail="job dossier not found")


@router.post("/api/jobs/{job_id}/activity", response_model=JobWorkspace)
def add_activity(job_id: str, data: JobActivityInput) -> JobWorkspace:
    _get_job_or_404(job_id)
    updated = _append_job_activity(job_id, data)
    if updated is None:
        raise HTTPException(status_code=404, detail="job dossier not found")
    return updated


@router.post(
    "/api/jobs/{job_id}/restore/{revision_id}",
    response_model=JobWorkspace,
)
def restore_revision(
    job_id: str,
    revision_id: str,
    session: str = Query(default=""),
) -> JobWorkspace:
    job = _get_job_or_404(job_id)
    _validate_id(revision_id, "revision")
    if not any(revision.id == revision_id for revision in job.revisions):
        raise HTTPException(status_code=404, detail="job revision not found")
    restored = job_store.restore_revision(job_id, revision_id, session=session)
    if restored is None:
        raise HTTPException(status_code=404, detail="job revision not found")
    return restored


@router.post("/api/jobs/{job_id}/generate-kit", response_model=JobWorkspace)
def generate_kit(
    job_id: str,
    session: str = Query(default=""),
) -> JobWorkspace:
    job = _get_job_or_404(job_id)
    bank = load_bank(BANK_PATH)
    try:
        kit = application_kit.generate_kit(job, bank)
    except JobGenerationError as exc:
        status_code = 422 if "job description" in str(exc).lower() else 502
        logger.error(
            "generate-kit failed for %s (%s / %s): %s",
            job_id, job.company, job.role, exc,
        )
        raise HTTPException(status_code=status_code, detail=str(exc))
    except ClaudeCliError as exc:
        # The reason only ever existed in the response body, so any caller that
        # dropped it (curl -f, a client that logs status only) lost it for good.
        logger.error(
            "generate-kit claude CLI failed for %s (%s / %s): %s",
            job_id, job.company, job.role, exc,
        )
        raise HTTPException(status_code=502, detail=f"generation service failed: {exc}")
    updated = job_store.apply_generated_kit(job_id, kit, session=session)
    if updated is None:
        raise HTTPException(status_code=404, detail="job dossier not found")
    return updated


@router.post("/api/jobs/{job_id}/answers", response_model=JobWorkspace)
def add_answer(
    job_id: str,
    data: ApplicationAnswerInput,
    session: str = Query(default=""),
) -> JobWorkspace:
    _get_job_or_404(job_id)
    updated = job_store.add_answer(job_id, data, session=session)
    if updated is None:
        raise HTTPException(status_code=404, detail="job dossier not found")
    return updated


@router.post(
    "/api/jobs/{job_id}/answers/generate",
    response_model=JobWorkspace,
)
def generate_answer(
    job_id: str,
    request: GenerateAnswerRequest,
) -> JobWorkspace:
    job = _get_job_or_404(job_id)
    bank = load_bank(BANK_PATH)
    try:
        generated = application_kit.generate_answer(
            job,
            bank,
            request.question,
            request.constraints,
            options=request.options,
            kind=request.kind,
            required=request.required,
        )
    except JobGenerationError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except ClaudeCliError as exc:
        raise HTTPException(status_code=502, detail=f"generation service failed: {exc}")
    updated = job_store.add_answer(
        job_id,
        ApplicationAnswerInput(
            question=request.question,
            answer=generated.answer,
            constraints=request.constraints,
            source_ids=generated.source_ids,
            needs_user_input=generated.needs_user_input,
            clarification=generated.clarification,
        ),
        session=request.session,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="job dossier not found")
    return updated


@router.put(
    "/api/jobs/{job_id}/answers/{answer_id}",
    response_model=JobWorkspace,
)
def replace_answer(
    job_id: str,
    answer_id: str,
    data: ApplicationAnswerInput,
    session: str = Query(default=""),
) -> JobWorkspace:
    job = _get_job_or_404(job_id)
    _validate_id(answer_id, "answer")
    old_answer = next((a for a in job.application_answers if a.id == answer_id), None)
    updated = job_store.replace_answer(job_id, answer_id, data, session=session)
    if updated is None:
        raise HTTPException(status_code=404, detail="application answer not found")
    if (
        old_answer is not None
        and not session.startswith("pipeline ")
        and old_answer.answer.strip()
        and data.answer.strip() != old_answer.answer.strip()
    ):
        try:
            wording.record_edit(
                "answer",
                old_answer.answer,
                data.answer,
                note=f"Question: {data.question}",
                job_id=job_id,
                company=job.company,
                role=job.role,
            )
        except Exception:
            logger.exception("failed to record answer wording edit", extra={"job_id": job_id, "answer_id": answer_id})
    return updated


@router.delete(
    "/api/jobs/{job_id}/answers/{answer_id}",
    status_code=204,
)
def delete_answer(
    job_id: str,
    answer_id: str,
    session: str = Query(default=""),
) -> None:
    _get_job_or_404(job_id)
    _validate_id(answer_id, "answer")
    if job_store.delete_answer(job_id, answer_id, session=session) is None:
        raise HTTPException(status_code=404, detail="application answer not found")
