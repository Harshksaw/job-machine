"""Gaps queue: everything Harsh still has to type before he submits a filled form.

Agents fill forms and hand the Ego Lite TaskSpace to Harsh. What is left (free text
questions, blank selects, missing personal answers) used to be scattered across dossier
activities and next_action text. This module collects it into one list per dossier:

    GET  /api/gaps                     rows for ready/applying dossiers with no applied event
    POST /api/gaps/{job_id}/draft      generate a draft for one free text gap (not personal)
    POST /api/gaps/{job_id}/answer     save an edited answer onto the dossier (field patch)
    POST /api/gaps/personal            append a personal answer to docs/PERSONAL-ANSWERS.md
    POST /api/gaps/{job_id}/applied    log applied, only with an explicit confirm from Harsh

Personal gaps (salary, address, DOB, start date, work status...) are only ever drafted from
the gitignored `docs/PERSONAL-ANSWERS.md`. Nothing here submits a form.
"""
from __future__ import annotations

import re
import threading
import uuid
from difflib import SequenceMatcher
from pathlib import Path

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from app import application_kit, job_store, session_store, standing_answers
from app.bank import load_bank
from app.errors import ClaudeCliError, JobDecisionConflictError, JobGenerationError
from app.fillers import HANDOFF_TITLE
from app.models import JobActivityInput, JobWorkspace, SessionEventInput
from app.pipeline import rules

REPO = Path(__file__).resolve().parents[2]
ANSWERS_PATH = REPO / "docs" / "PERSONAL-ANSWERS.md"
BANK_PATH = Path(__file__).resolve().parent.parent / "content" / "resume_bank.yaml"
SESSION = "Gaps queue"
PERSONAL_NOTE = "Harsh to answer once; saved to PERSONAL-ANSWERS"
PERSONAL_SECTION = "### Given in the Gaps queue"
OPEN_STATUSES = frozenset({"ready", "applying"})
_SETTLED = frozenset({"applied", "interview", "offer", "rejected"})
_LOCK = threading.Lock()

router = APIRouter()

# Labels that ask about Harsh himself rather than the work. The answers flow already
# refuses these (application_kit._judgment_clarification); these are the extra ones the
# form field index and the STILL NEED list in PERSONAL-ANSWERS cover.
_PERSONAL_EXTRA = re.compile(
    r"\b(address|street|postal|zip code|date of birth|birth ?date|birthday|dob|french|"
    r"gpa|grade point|sat|act score|pronouns?|notice period|available to start|availability|"
    r"relocat\w*|located in|reside|residence|citizen\w*|how did you hear|hear about)\b",
    re.IGNORECASE,
)
# Contact rows of the form field index, only for short labels: "Describe a project in
# your portfolio" is an essay, "Portfolio URL" is a contact field.
_CONTACT = re.compile(
    r"\b(phone|e-?mail|first name|last name|full name|legal name|preferred name|name|"
    r"linkedin|github|website|portfolio|city|country|location|school|university|degree|"
    r"major|graduation)\b",
    re.IGNORECASE,
)
_DEMOGRAPHIC = re.compile(
    r"\b(gender|race|ethnicity|hispanic|latino|veteran|disability|transgender|"
    r"sexual orientation|self[ -]?identif\w*)\b",
    re.IGNORECASE,
)
_SPACE_PATTERNS = (
    re.compile(r"spaceId\s*[=:]?\s*(\d+)", re.IGNORECASE),
    re.compile(r"TaskSpace(?:\s+id)?\s+(\d+)", re.IGNORECASE),
    re.compile(r"\bspace\s+(\d+)", re.IGNORECASE),
)
_HANDOFF_HINT = re.compile(r"hand(?:ed)?\s*off|handoff|not submitted|filled", re.IGNORECASE)
_SPACE_CLOSED = re.compile(r"space\s+\d+\s+was\s+closed|closed\s+(?:the\s+)?space", re.IGNORECASE)
_STOP = frozenset("a an the and or of to in for your you are is be do with on at this what".split())


# ---------------------------------------------------------------- label helpers


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", (text or "").lower()).split())


def _words(text: str) -> set[str]:
    return {w for w in _norm(text).split() if w not in _STOP}


def similar(a: str, b: str) -> float:
    """0..1: the better of character similarity and word overlap of the two labels."""
    na, nb = _norm(a), _norm(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ratio = SequenceMatcher(None, na, nb).ratio()
    wa, wb = _words(a), _words(b)
    overlap = len(wa & wb) / max(len(wa | wb), 1) if wa and wb else 0.0
    return max(ratio, overlap)


def is_personal(label: str) -> bool:
    return bool(
        application_kit._judgment_clarification(label) is not None
        or _PERSONAL_EXTRA.search(label or "")
        or (len(_norm(label).split()) <= 6 and _CONTACT.search(label or ""))
    )


def is_demographic(label: str) -> bool:
    return bool(_DEMOGRAPHIC.search(label or ""))


# ---------------------------------------------------------------- PERSONAL-ANSWERS


def read_personal(path: Path | None = None) -> list[tuple[list[str], str]]:
    """(label alternatives, answer) pairs from the table rows and the checked
    `- [x] Label: value` lines. A blank answer is dropped, so it reads as missing."""
    path = path or ANSWERS_PATH
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    rows: list[tuple[list[str], str]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("|"):
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if len(cells) < 2 or set(cells[0]) <= set("-: ") or cells[0].lower() == "label looks like":
                continue
            answer = cells[1].strip().strip("`").strip()
            if answer:
                rows.append(([alt.strip() for alt in cells[0].split(",") if alt.strip()], answer))
            continue
        checked = re.match(r"^-\s*\[[xX]\]\s*([^:]+):\s*(.+)$", stripped)
        if checked and checked.group(2).strip():
            rows.append(([checked.group(1).strip()], checked.group(2).strip()))
    return rows


def lookup_personal(label: str, path: Path | None = None) -> str:
    """The saved personal answer for a form label, or "" when the file has none.

    Exact label first, then a row alternative contained in the label, then a close
    match. A wrong personal value is worse than a blank, so the bar is high."""
    rows = read_personal(path)
    target = _norm(label)
    if not target:
        return ""
    for alts, answer in rows:
        if any(_norm(alt) == target for alt in alts):
            return answer
    best, best_score = "", 0.0
    for alts, answer in rows:
        for alt in alts:
            n = _norm(alt)
            if not n:
                continue
            # A one word row ("Email", "School") only names a short label: "school" in
            # "high school performance" is not the school row.
            short_enough = len(n.split()) >= 2 or len(target.split()) <= 3
            if short_enough and len(n) >= 4 and re.search(rf"\b{re.escape(n)}\b", target):
                score = 0.9 + len(n) / 1000  # the longest contained phrase wins
            else:
                score = similar(alt, label)
            if score > best_score:
                best, best_score = answer, score
    return best if best_score >= 0.8 else ""


def _cell(text: str) -> str:
    return " ".join((text or "").replace("|", "/").split())


def append_personal(label: str, answer: str, path: Path | None = None) -> None:
    """Append one row to the Gaps queue table at the end of PERSONAL-ANSWERS.md."""
    path = path or ANSWERS_PATH
    label, answer = _cell(label), _cell(answer)
    if not label or not answer:
        raise ValueError("label and answer are both required")
    with _LOCK:
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            text = ""
        if PERSONAL_SECTION not in text:
            text = text.rstrip("\n") + (
                f"\n\n{PERSONAL_SECTION}\n\nAnswers Harsh gave in the dashboard Gaps queue.\n\n"
                "| Label looks like | Answer |\n|---|---|\n"
            )
        elif not text.endswith("\n"):
            text += "\n"
        text += f"| {label} | {answer} |\n"
        path.write_text(text, encoding="utf-8")


# ---------------------------------------------------------------- handoff parsing


def _split_items(value: str) -> list[str]:
    value = value.strip()
    if not value or value == "none":
        return []
    return [item.strip() for item in value.split("; ") if item.strip()]


def parse_quick_fill(detail: str) -> dict:
    """The fields of a quick fill handoff detail (app.fillers._handoff_detail)."""
    out: dict = {"spaceId": None, "url": "", "blanks": [], "questions": [], "captcha": False}
    for line in (detail or "").splitlines():
        if line.startswith("Ego Lite spaceId:"):
            value = line.split(":", 1)[1].strip()
            out["spaceId"] = None if value in ("", "None") else value
        elif line.startswith("Form:"):
            out["url"] = line.split(":", 1)[1].strip()
        elif line.startswith("Blanks:"):
            for item in _split_items(line.split(":", 1)[1]):
                label, reason = item, ""
                if item.endswith(")") and " (" in item:
                    label, reason = item[: item.rindex(" (")], item[item.rindex(" (") + 2 : -1]
                out["blanks"].append({"label": label.strip(), "reason": reason.strip()})
        elif line.startswith("Free text questions:"):
            for item in _split_items(line.split(":", 1)[1]):
                required = item.endswith("[required]")
                label = item.removesuffix("[required]").strip()
                out["questions"].append({"label": label, "required": required})
        elif line.startswith("Captcha"):
            out["captcha"] = True
    return out


def space_id(text: str) -> str | None:
    for pattern in _SPACE_PATTERNS:
        match = pattern.search(text or "")
        if match:
            return match.group(1)
    return None


def latest_handoff(job: JobWorkspace) -> dict | None:
    """The newest quick fill handoff, else the newest agent note that names a space and
    reads like a handoff."""
    for activity in reversed(job.activities):
        if activity.title == HANDOFF_TITLE:
            parsed = parse_quick_fill(activity.detail)
            return {"kind": "quick_fill", "title": activity.title, "created_at": activity.created_at,
                    "summary": "", **parsed}
        text = f"{activity.title}\n{activity.detail}"
        sid = space_id(text)
        if sid and _HANDOFF_HINT.search(text) and activity.kind in ("note", "decision", "research"):
            return {"kind": "agent", "title": activity.title, "created_at": activity.created_at,
                    "summary": activity.detail[:400], "spaceId": sid, "url": "", "blanks": [],
                    "questions": [], "captcha": bool(re.search(r"captcha", text, re.IGNORECASE))}
    return None


# ---------------------------------------------------------------- gap building


def _blank_kind(label: str, reason: str) -> str:
    reason = reason.lower()
    if reason.startswith("no answer saved") or is_personal(label):
        return "personal"
    if reason.startswith("unmatched") or "work authorization" in reason:
        return "choice"
    return "other"


def _match_answer(job: JobWorkspace, label: str):
    best, score = None, 0.0
    for answer in job.application_answers:
        s = similar(answer.question, label)
        if s > score:
            best, score = answer, s
    return best if score >= 0.75 else None


def _gap(label: str, required: bool, kind: str, *, job: JobWorkspace, reason: str = "",
         answers_path: Path | None = None) -> dict:
    gap = {"label": label, "required": required, "kind": kind, "draft": "", "source": "",
           "note": reason, "errors": []}
    if is_demographic(label):
        gap.update(kind="other", note="Voluntary self ID: leave blank")
        return gap
    if kind == "personal":
        value = lookup_personal(label, answers_path)
        if value:
            gap.update(draft=value, source="personal")
        else:
            standing = standing_answers.resolve(
                job, label, required=True if required else None,
                answers_path=answers_path or ANSWERS_PATH,
            )
            if standing is not None:
                if standing.blank:
                    gap["note"] = standing.note
                else:
                    gap.update(draft=standing.answer, source="standing")
            else:
                gap["note"] = PERSONAL_NOTE
        return gap
    if kind == "free_text":
        saved = _match_answer(job, label)
        if saved is not None and saved.answer.strip():
            gap.update(draft=saved.answer, source="answers", errors=rules.answer_errors(saved.answer))
        if saved is not None and saved.needs_user_input and saved.clarification:
            gap["note"] = saved.clarification
        return gap
    value = lookup_personal(label, answers_path)  # a select the index already answers
    if value:
        gap.update(draft=value, source="personal")
    else:
        standing = standing_answers.resolve(
            job, label, required=True if required else None,
            answers_path=answers_path or ANSWERS_PATH,
        )
        if standing is not None:
            if standing.blank:
                gap["note"] = standing.note
            else:
                gap.update(draft=standing.answer, source="standing")
    return gap


def collect_gaps(job: JobWorkspace, *, answers_path: Path | None = None) -> tuple[dict | None, list[dict]]:
    handoff = latest_handoff(job)
    gaps: list[dict] = []
    seen: set[str] = set()

    def add(gap: dict) -> None:
        key = _norm(gap["label"])
        if key and key not in seen:
            seen.add(key)
            gaps.append(gap)

    if handoff:
        for q in handoff["questions"]:
            kind = "personal" if is_personal(q["label"]) else "free_text"
            add(_gap(q["label"], q["required"], kind, job=job, answers_path=answers_path))
        for b in handoff["blanks"]:
            if b["reason"].startswith("voluntary"):
                continue  # demographic: left blank on purpose
            add(_gap(b["label"], False, _blank_kind(b["label"], b["reason"]), job=job,
                     reason=b["reason"], answers_path=answers_path))
    for answer in job.application_answers:
        if not (answer.needs_user_input or not answer.answer.strip()):
            continue
        if any(similar(answer.question, g["label"]) >= 0.75 for g in gaps):
            continue
        kind = "personal" if is_personal(answer.question) else "free_text"
        gap = _gap(answer.question, True, kind, job=job, answers_path=answers_path)
        if kind == "free_text" and answer.clarification and not gap["note"]:
            gap["note"] = answer.clarification
        add(gap)
    if not handoff or handoff["kind"] != "quick_fill":
        for field in job.form_fields:
            if field.kind != "textarea" or not field.required:
                continue
            if _match_answer(job, field.label) is not None or is_demographic(field.label):
                continue
            kind = "personal" if is_personal(field.label) else "free_text"
            add(_gap(field.label, True, kind, job=job, answers_path=answers_path))
    return handoff, gaps


def _applied_keys(jobs: list[JobWorkspace]) -> dict[str, str]:
    keys: dict[str, str] = {}
    for job in jobs:
        if job.status in _SETTLED or any(a.kind == "applied" for a in job.activities):
            keys.setdefault(job_store._job_key(job.company, job.role), job.id)
            url = job_store.canonical_job_url(job.job_url)
            if url:
                keys.setdefault(url, job.id)
    return keys


def _resume_status(job: JobWorkspace) -> dict:
    """Verification & approval summary for the PDF Quick Fill would use for this job."""
    rid = (job.tailored_resume_id or "").strip()
    if not rid:
        return {"kind": "canonical", "resume_id": None, "pages": 1, "approved": False}
    from app import dashboard, fillers
    from app.models import TailoredResumeMeta

    approved_pdf = fillers._approved_tailored_pdf(job)
    pages = 1
    meta_path = dashboard.OUTPUT_DIR / rid / "meta.json"
    if meta_path.is_file():
        try:
            meta = TailoredResumeMeta.model_validate_json(meta_path.read_text(encoding="utf-8"))
            pages = meta.pages
        except (OSError, ValueError):
            pass
    if approved_pdf is not None:
        return {"kind": "tailored_approved", "resume_id": rid, "pages": 1, "approved": True}
    return {"kind": "tailored_unapproved", "resume_id": rid, "pages": pages, "approved": False}


def gap_rows(jobs: list[JobWorkspace] | None = None, *, answers_path: Path | None = None) -> list[dict]:
    jobs = job_store.load_jobs() if jobs is None else jobs
    applied = _applied_keys(jobs)
    rows = []
    for job in jobs:
        if job.status not in OPEN_STATUSES or any(a.kind == "applied" for a in job.activities):
            continue
        handoff, gaps = collect_gaps(job, answers_path=answers_path)
        if handoff is None and not gaps:
            continue
        sid = (handoff or {}).get("spaceId") or space_id(job.next_action)
        duplicate = applied.get(job_store._job_key(job.company, job.role)) or applied.get(
            job_store.canonical_job_url(job.job_url) or "\0"
        )
        rows.append({
            "job_id": job.id,
            "company": job.company,
            "role": job.role,
            "fit": job.fit_score,
            "status": job.status,
            "spaceId": sid,
            "space_closed": bool(_SPACE_CLOSED.search(job.next_action or "")),
            "apply_url": (handoff or {}).get("url") or job.apply_url or job.job_url,
            "next_action": job.next_action,
            "handoff": None if handoff is None else {
                "kind": handoff["kind"], "title": handoff["title"], "created_at": handoff["created_at"],
                "summary": handoff["summary"], "captcha": handoff["captcha"],
            },
            "duplicate_of": duplicate if duplicate and duplicate != job.id else None,
            "resume_status": _resume_status(job),
            "gaps": gaps,
        })
    rows.sort(key=lambda r: (-(r["fit"] or 0), r["company"].lower()))
    return rows


# ---------------------------------------------------------------- answer save


def upsert_answer(job_id: str, question: str, answer: str, *, session: str = SESSION) -> JobWorkspace | None:
    """Field level patch of application_answers: replace the answer whose question
    matches (case and spacing ignored), else add one. Other answers are untouched."""
    question = question.strip()
    key = " ".join(question.lower().split())

    def compute(current: JobWorkspace):
        now = job_store._now()
        out, hit = [], False
        for existing in current.application_answers:
            if not hit and " ".join(existing.question.lower().split()) == key:
                out.append(existing.model_copy(update={
                    "answer": answer, "needs_user_input": False, "clarification": "",
                    "status": "approved", "updated_at": now,
                }).model_dump())
                hit = True
            else:
                out.append(existing.model_dump())
        if not hit:
            out.append({
                "question": question, "answer": answer, "constraints": "", "status": "approved",
                "source_ids": [], "needs_user_input": False, "clarification": "",
                "id": uuid.uuid4().hex, "created_at": now, "updated_at": now,
            })
        return out

    return job_store.patch_job(
        job_id,
        {"application_answers": job_store.Merge(compute)},
        reason="Gaps queue answer saved",
        activity_kind="answer",
        session=session,
    )


def mark_applied(job_id: str, *, session: str = SESSION) -> JobWorkspace | None:
    """The same record the Inbox writes: an applied activity plus status applied."""
    updated = job_store.apply_decision(job_id, "applied", session=session)
    if updated is not None:
        last = updated.activities[-1]
        try:
            session_store.append_event(SessionEventInput(
                session=session, kind=last.kind, title=last.title, detail=last.detail,
                job_id=job_id, occurred_at=last.created_at,
            ))
        except OSError:
            pass
    return updated


# ---------------------------------------------------------------- routes


class AnswerBody(BaseModel):
    question: str = Field(min_length=1)
    answer: str = ""


class DraftBody(BaseModel):
    question: str = Field(min_length=1)
    constraints: str = ""


class PersonalBody(BaseModel):
    label: str = Field(min_length=1)
    answer: str = Field(min_length=1)
    job_id: str = ""


class AppliedBody(BaseModel):
    confirm: bool = False


def _require_dashboard(value: str | None) -> None:
    if value != "dashboard":
        raise HTTPException(status_code=403, detail="missing X-Job-Machine header")


def _job_or_404(job_id: str) -> JobWorkspace:
    if ".." in job_id or not re.match(r"^[A-Za-z0-9._-]+$", job_id):
        raise HTTPException(status_code=400, detail="invalid job id")
    job = job_store.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job dossier not found")
    return job


@router.get("/api/gaps")
def list_gaps() -> dict:
    rows = gap_rows()
    return {
        "rows": rows,
        "dossiers": len(rows),
        "gaps": sum(len(r["gaps"]) for r in rows),
        "personal_blank": sum(1 for r in rows for g in r["gaps"] if g["kind"] == "personal" and not g["draft"]),
    }


@router.post("/api/gaps/{job_id}/draft")
def draft_gap(job_id: str, body: DraftBody, x_job_machine: str | None = Header(default=None)) -> dict:
    _require_dashboard(x_job_machine)
    job = _job_or_404(job_id)
    if is_personal(body.question):
        raise HTTPException(status_code=422, detail=PERSONAL_NOTE)
    constraints = body.constraints or (
        "Under 80 words. Casual and short, like a quick reply. One or two real facts. "
        "No buzzwords, no em dashes, no hyphenated words."
    )
    try:
        generated = application_kit.generate_answer(job, load_bank(BANK_PATH), body.question, constraints)
    except JobGenerationError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except ClaudeCliError as exc:
        raise HTTPException(status_code=502, detail=f"generation service failed: {exc}") from exc
    if generated.needs_user_input:
        return {"draft": "", "needs_user_input": True, "note": generated.clarification, "errors": []}
    return {"draft": generated.answer, "needs_user_input": False, "note": "",
            "errors": rules.answer_errors(generated.answer)}


@router.post("/api/gaps/{job_id}/answer")
def save_gap_answer(job_id: str, body: AnswerBody, x_job_machine: str | None = Header(default=None)) -> dict:
    _require_dashboard(x_job_machine)
    _job_or_404(job_id)
    if is_personal(body.question):
        raise HTTPException(status_code=422, detail="Personal answer: save it to PERSONAL-ANSWERS instead")
    updated = upsert_answer(job_id, body.question, body.answer.strip())
    if updated is None:
        raise HTTPException(status_code=404, detail="job dossier not found")
    return {"ok": True, "errors": rules.answer_errors(body.answer)}


@router.post("/api/gaps/personal")
def save_personal(body: PersonalBody, x_job_machine: str | None = Header(default=None)) -> dict:
    _require_dashboard(x_job_machine)
    try:
        append_personal(body.label, body.answer)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if body.job_id:
        job_store.add_activity(body.job_id, _note(f"Personal answer saved for: {_cell(body.label)[:120]}"))
    return {"ok": True}


def _note(title: str) -> JobActivityInput:
    return JobActivityInput(kind="note", title=title, detail="Value kept in PERSONAL-ANSWERS.md only.",
                            session=SESSION)


@router.post("/api/gaps/{job_id}/applied")
def applied(job_id: str, body: AppliedBody, x_job_machine: str | None = Header(default=None)) -> dict:
    _require_dashboard(x_job_machine)
    if not body.confirm:
        raise HTTPException(status_code=400, detail="Mark applied needs confirm=true from Harsh")
    job = _job_or_404(job_id)
    if any(a.kind == "applied" for a in job.activities):
        raise HTTPException(status_code=409, detail="Already marked applied")
    try:
        updated = mark_applied(job_id)
    except JobDecisionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="job dossier not found")
    return {"ok": True, "status": updated.status}
