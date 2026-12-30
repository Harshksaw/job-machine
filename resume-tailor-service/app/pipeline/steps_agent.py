"""Agent steps of the packet pipeline: output schemas, finish functions and builders.

An agent step names a capability, not a tool. The runner hands it to an adapter chain,
the adapter renders `prompts/<step>.md` and returns a JSON object, the runner validates
it against the step schema (a failure gets one repair try with the error list), and the
finish function turns the parsed output into dossier writes. A finish writes only the
fields its step owns, except `people`, which adds people through the people store the
way `POST /api/jobs/{id}/people` does.

Design: docs/superpowers/specs/2026-11-26-agent-orchestrator-design.md sections 4 and 6.
"""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app import job_store, people_store
from app.house_style import strip_dashes
from app.models import FormField, JobActivityInput, Link, PersonInput, ReviewIssue
from app.pipeline import rules
from app.pipeline.runner import StepContext, StepResult, StepSpec
from app.ranking import HARD_DROP_MIN_YEARS, effort_for, extract_min_years, is_big_company, is_yc_listing

FIT_FLOOR = job_store.FIT_APPLY_FLOOR  # rule 2: below this the run ends "retained_for_review"
TIER_A2_FIT_FLOOR = 7  # AGENTS.md discovery sources: Tier A2 needs fit 7+
PEOPLE_FLOOR = 8  # rule 2: 8+ is people mining eligible
MAX_PEOPLE = 3
SPECIALIST_ML_CAP = 5  # model training, ML platform, research and RL data roles are not a target
YEARS_PENALTY_FROM = 4  # a posting asking 4+ years takes 2 points off a candidate with about 2

# Title check that backs the model's role_family, so keyword overlap alone never lifts an ML role.
SPECIALIST_ML_TITLE = re.compile(
    r"machine learning|\bml\b|data scien|deep learning|computer vision|research scientist|"
    r"\bnlp\b|reinforcement learning|\bmlops\b|model training|ai trainer|annotation",
    re.I,
)


def _line(text: object) -> str:
    """One clean line: no em dashes (AGENTS.md working style), no newlines."""
    return " ".join(strip_dashes(str(text or "")).split())


def _not_blank(value: str) -> str:
    value = _line(value)
    if not value:
        raise ValueError("must not be blank")
    return value


def _url(value: str) -> str:
    value = (value or "").strip()
    if not value.startswith(("https://", "http://")) or " " in value:
        raise ValueError(f"must be an http or https URL, got {value!r}")
    return value


def _append_note(ctx: StepContext, line: str) -> job_store.Merge:
    """The line appended to the notes as they are at write time, not to this step's
    snapshot, so a note added while the step ran survives."""
    return job_store.append_note(line)


def _prefix(ctx: StepContext) -> str:
    return f"Pipeline {ctx.run.id}:"


# eligibility


class EligibilityOutput(BaseModel):
    eligible: bool
    reason: str
    # AGENTS.md (2026-11-27): remote limited to US, UK, Australian, New Zealand or another
    # non India country's residents is eligible as Tier A2, which needs fit 7 or higher.
    tier_a2: bool = False
    # Europe only, or a European company: eligible as Tier E, kept and worked last.
    tier_e: bool = False

    _reason = field_validator("reason")(_not_blank)


def _finish_eligibility(out: EligibilityOutput, ctx: StepContext) -> StepResult:
    # Backstop: the cheap model has passed postings that state "5+ years" outright
    # (iHeartMedia, 2026-12-30). A stated minimum this high is never a fit, whatever it says.
    years = extract_min_years(ctx.job.jd_text if ctx.job is not None else "")
    if out.eligible and years is not None and years >= HARD_DROP_MIN_YEARS:
        out = out.model_copy(update={
            "eligible": False, "tier_a2": False, "tier_e": False,
            "reason": f"The posting states a minimum of {years}+ years of experience, above the 3 year limit."})
    verdict = "eligible" if out.eligible else "ineligible"
    if out.eligible and out.tier_a2:
        verdict = "eligible (Tier A2)"
    elif out.eligible and out.tier_e:
        verdict = "eligible (Tier E)"
    writes = {"notes": _append_note(ctx, f"{_prefix(ctx)} {verdict}, {out.reason}")}
    output = out.model_dump()
    if out.eligible:
        return StepResult(output=output, writes=writes)
    # Ends the run with a reason; the dossier is never archived or skipped.
    return StepResult(output=output, writes=writes, stop="ineligible", reason=out.reason[:300])


def eligibility_step(deps: tuple[str, ...] = ()) -> StepSpec:
    return StepSpec("eligibility", "agent", deps=deps, owns=("notes",), capability="cheap",
                    schema=EligibilityOutput, finish=_finish_eligibility)


# fit_score


class FitScoreOutput(BaseModel):
    score: int = Field(ge=1, le=10)
    role_family: Literal["core", "adjacent", "specialist_ml", "contract_training"] = "core"
    years_required: int | None = Field(default=None, ge=0, le=30)
    reason: str
    gaps: list[str] = Field(default_factory=list)

    _reason = field_validator("reason")(_not_blank)

    @field_validator("gaps")
    @classmethod
    def _clean_gaps(cls, gaps: list[str]) -> list[str]:
        return [_line(gap) for gap in gaps if _line(gap)]


def adjusted_fit(out: FitScoreOutput, role: str) -> tuple[int, str]:
    """The model's score after the target role and level rules, with a note on what moved it."""
    score, notes = out.score, []
    family = out.role_family
    if family == "core" and SPECIALIST_ML_TITLE.search(role or ""):
        family = "specialist_ml"
    if family == "contract_training":
        score = min(score, 4)
        notes.append("contract AI training work")
    elif family == "specialist_ml" and score > SPECIALIST_ML_CAP:
        score = SPECIALIST_ML_CAP
        notes.append("specialist ML role, not a target")
    if out.years_required is not None and out.years_required >= YEARS_PENALTY_FROM:
        score = max(1, score - 2)
        notes.append(f"asks {out.years_required}+ years")
    return score, "; ".join(notes)


def _finish_fit_score(out: FitScoreOutput, ctx: StepContext) -> StepResult:
    final, moved = adjusted_fit(out, ctx.job.role)
    if final != out.score:
        out = out.model_copy(update={
            "score": final, "reason": f"{out.reason} Adjusted from {out.score} ({moved})."})
    gaps = f" Gaps: {'; '.join(out.gaps)}." if out.gaps else ""
    writes: dict = {
        "fit_score": out.score,
        "notes": _append_note(ctx, f"{_prefix(ctx)} fit {out.score}/10, {out.reason}{gaps}"),
    }
    # job_store.patch_job moves a stored fit_analysis to this score in the same write.
    output = out.model_dump()
    tier_a2 = bool((ctx.outputs.get("eligibility") or {}).get("tier_a2"))
    floor = TIER_A2_FIT_FLOOR if tier_a2 else FIT_FLOOR
    if out.score < floor:
        # Rule 2: retain for review. The dossier stays active with its reason and gaps.
        label = f"Tier A2 needs fit {floor}+, " if tier_a2 else ""
        return StepResult(output=output, writes=writes, stop="retained_for_review",
                          reason=f"{label}fit {out.score}/10: {out.reason}"[:300])
    return StepResult(output=output, writes=writes)


def fit_score_step(deps: tuple[str, ...] = ()) -> StepSpec:
    return StepSpec("fit_score", "agent", deps=deps, owns=("fit_score", "notes", "fit_analysis"),
                    capability="reason", schema=FitScoreOutput, finish=_finish_fit_score)


def fit_of(ctx: StepContext) -> int:
    """This run's fit score, else the one on the dossier, else 0."""
    score = (ctx.outputs.get("fit_score") or {}).get("score")
    if isinstance(score, int):
        return score
    return ctx.job.fit_score or 0


def effort_for_context(ctx: StepContext) -> tuple[str, str]:
    """(effort_tier, reason) for this pipeline run based on fit_score, eligibility and company."""
    score = (ctx.outputs.get("fit_score") or {}).get("score")
    if not isinstance(score, int):
        score = ctx.job.fit_score if ctx.job is not None else None
    elig = ctx.outputs.get("eligibility") or {}
    if elig.get("tier_a2"):
        tier = "A2"
    elif elig.get("tier_e"):
        tier = "E"
    else:
        job = ctx.job
        discovery = getattr(job, "discovery_region", None) if job else None
        tier = (
            (getattr(discovery, "tier", "") if discovery else "")
            or (getattr(job, "reviewed_tier", "") if job else "")
            or "A"
        )
    job = ctx.job
    big = is_big_company(job.company, getattr(job, "priority", "")) if job else False
    yc = is_yc_listing(job.source, job.company, job.job_url) if job else False
    return effort_for(fit=score, tier=tier, big_company=big, yc=yc)


def is_deep_effort(ctx: StepContext) -> bool:
    """True when the packet should run deep research, review and repair (not light)."""
    return effort_for_context(ctx)[0] in ("unscored", "standard", "high_touch")


_EXEC_OR_FOUNDER_RE = re.compile(
    r"\b(?:co-?founder|founder|ceo|chief executive|president|chairman|chairwoman|cfo|coo|chief operating|chief technology|cto)\b",
    re.I,
)


def is_exec_or_founder(title: str) -> bool:
    """True for founders and C-suite executives (skipped on large companies)."""
    return bool(_EXEC_OR_FOUNDER_RE.search(title or ""))


def _is_big_job(job) -> bool:
    if not job:
        return False
    ctx_text = f"{getattr(job, 'company_context', '') or ''} {getattr(job, 'notes', '') or ''}"
    return is_big_company(job.company, getattr(job, "priority", ""), ctx_text)


def is_high_touch(ctx: StepContext) -> bool:
    """True when the packet qualifies as high_touch."""
    return effort_for_context(ctx)[0] == "high_touch"


def is_outreach_eligible(ctx: StepContext) -> bool:
    """True for high_touch startups and good big companies (fit 8+, team engineer / hiring manager outreach)."""
    effort, _ = effort_for_context(ctx)
    if effort == "high_touch":
        return True
    if effort == "standard" and _is_big_job(ctx.job):
        fit_out = ctx.outputs.get("fit_score")
        score = fit_out.get("score") if isinstance(fit_out, dict) else getattr(ctx.job, "fit_score", None)
        return (score or 0) >= 8
    return False


def is_requested_outreach_eligible(ctx: StepContext) -> bool:
    """For an outreach run someone queued on purpose: small companies get people search
    at any fit (Harsh 2026-12-27: outreach targets small companies and their engineers);
    big companies keep the packet rule (fit 8+)."""
    if not _is_big_job(ctx.job):
        return True
    return is_outreach_eligible(ctx)


# company_context


_bank_ids: set[str] | None = None


def bank_source_ids() -> set[str]:
    """Source ids of the committed resume bank, loaded once."""
    global _bank_ids
    if _bank_ids is None:
        from app.application_kit import build_source_index
        from app.bank import load_bank
        from app.pipeline.prompts import BANK_PATH

        _bank_ids = set(build_source_index(load_bank(BANK_PATH)))
    return _bank_ids


class CompanyContextOutput(BaseModel):
    company_context: str
    why_this_role: str
    # Rule 1: why_this_role must trace to the resume bank.
    why_source_ids: list[str] = Field(min_length=1)
    sources: list[str] = Field(min_length=1)

    @field_validator("why_source_ids")
    @classmethod
    def _known_ids(cls, ids: list[str]) -> list[str]:
        known = bank_source_ids()
        unknown = [source_id for source_id in ids if source_id not in known]
        if unknown:
            raise ValueError(f"unknown resume bank source ids: {unknown}")
        return ids

    @field_validator("company_context", "why_this_role")
    @classmethod
    def _text(cls, value: str) -> str:
        value = strip_dashes(value or "").strip()
        if not value:
            raise ValueError("must not be blank")
        return value

    @field_validator("sources")
    @classmethod
    def _sources(cls, sources: list[str]) -> list[str]:
        return [_url(source) for source in sources]


def _finish_company_context(out: CompanyContextOutput, ctx: StepContext) -> StepResult:
    sources = "\n".join(f"- {url}" for url in out.sources)
    return StepResult(
        output=out.model_dump(),
        writes={
            "company_context": f"{out.company_context}\n\nSources:\n{sources}",
            "why_this_role": f"{out.why_this_role} (bank: {', '.join(out.why_source_ids)})",
        },
    )


def company_context_step(deps: tuple[str, ...] = ()) -> StepSpec:
    return StepSpec("company_context", "agent", deps=deps, owns=("company_context", "why_this_role"),
                    capability="web", schema=CompanyContextOutput, finish=_finish_company_context,
                    when=is_deep_effort)


# form_fields


class FormFieldsOutput(BaseModel):
    url: str = ""
    fields: list[FormField] = Field(default_factory=list)
    note: str = ""


def _finish_form_fields(out: FormFieldsOutput, ctx: StepContext) -> StepResult:
    return StepResult(
        output={"url": out.url, "count": len(out.fields), "note": _line(out.note)},
        writes={"form_fields": [field.model_dump() for field in out.fields]},
    )


def form_fields_step(deps: tuple[str, ...] = (), *, http: ats.Http | None = None) -> StepSpec:
    from app.pipeline import ats as ats_module

    def preflight(ctx: StepContext) -> StepResult | None:
        if ctx.job is None:
            return None
        if ctx.job.form_fields:
            url = (ctx.job.apply_url or ctx.job.job_url or "").strip()
            return StepResult(output={"url": url, "count": len(ctx.job.form_fields), "source": "existing"})
        get = ats_module.http if http is None else http
        seen: list[str] = []
        for raw in (ctx.job.apply_url, ctx.job.job_url):
            url = (raw or "").strip()
            if not url or url in seen:
                continue
            seen.append(url)
            kind, fields = ats_module.fetch_form_fields(url, get)
            if fields:
                return StepResult(
                    output={"url": url, "count": len(fields), "source": kind},
                    writes={"form_fields": [field.model_dump() for field in fields]},
                )
        return None

    return StepSpec("form_fields", "agent", deps=deps, owns=("form_fields",),
                    capability="browser_read", schema=FormFieldsOutput,
                    finish=_finish_form_fields, preflight=preflight)


# people


_EMAIL_RE = re.compile(r"^[^@\s<>,;]+@[^@\s<>,;]+\.[A-Za-z]{2,}$")


def _opt_email(value: str) -> str:
    cleaned = (value or "").strip().lower()
    if not cleaned:
        return ""
    if not _EMAIL_RE.fullmatch(cleaned):
        raise ValueError(f"invalid email address: {value!r}")
    return cleaned


class FoundPerson(BaseModel):
    name: str
    title: str = ""
    url: str
    email: str = ""
    why: str = ""

    _name = field_validator("name")(_not_blank)
    _url = field_validator("url")(_url)
    _email = field_validator("email")(_opt_email)

    @field_validator("title", "why")
    @classmethod
    def _clean(cls, value: str) -> str:
        return _line(value)


class PeopleOutput(BaseModel):
    people: list[FoundPerson] = Field(default_factory=list, max_length=MAX_PEOPLE)


def _find_known(person: FoundPerson, existing):
    for saved in existing:
        urls = {saved.linkedin_url, *(link.url for link in saved.links)} - {""}
        if (
            saved.name.strip().lower() == person.name.lower()
            or person.url in urls
            or (person.email and (getattr(saved, "email", "") or "").lower() == person.email)
        ):
            return saved
    return None


def _finish_people(out: PeopleOutput, ctx: StepContext) -> StepResult:
    """Pin each person to the dossier, as POST /api/jobs/{id}/people does. Never
    contacts anyone: a person starts at "to-reach". Someone already saved for this
    job (same name, URL or email) is left alone, except a newly discovered public
    email is backfilled when missing."""
    job = ctx.job
    session = f"pipeline {ctx.run.id}"
    big = _is_big_job(job)
    added = 0
    emails_saved = 0
    skipped_execs = 0
    kept = []
    for person in out.people:
        if big and is_exec_or_founder(person.title):
            skipped_execs += 1
            continue
        kept.append(person)
        existing = _find_known(person, people_store.people_for_job(job.id, job.company, job.role))
        if existing is not None:
            if person.email and not (getattr(existing, "email", "") or "").strip():
                people_store.update_person(existing.id, PersonInput(
                    name=existing.name,
                    title=existing.title or person.title,
                    company=existing.company or job.company,
                    role=existing.role or job.role,
                    job_id=existing.job_id or job.id,
                    email=person.email,
                    linkedin_url=existing.linkedin_url,
                    links=list(existing.links),
                    status=existing.status,
                    hook=existing.hook,
                    message=existing.message,
                    notes=existing.notes,
                ))
                emails_saved += 1
            continue
        saved = people_store.add_person(PersonInput(
            name=person.name,
            title=person.title,
            company=job.company,
            role=job.role,
            job_id=job.id,
            email=person.email,
            linkedin_url=person.url if "linkedin.com/" in person.url else "",
            links=[Link(label="profile", url=person.url)],
            notes=person.why,
        ))
        if person.email:
            emails_saved += 1
        job_store.add_activity(job.id, JobActivityInput(
            kind="research",
            title=f"Added {saved.name} to reach",
            detail=f"{saved.name}" + (f", {saved.title}" if saved.title else "")
            + (f" <{saved.email}>" if saved.email else "")
            + f" saved on this listing by {session}. Status {saved.status}.",
            session=session,
        ))
        added += 1
    return StepResult(output={
        "people": [p.model_dump() for p in kept],
        "added": added,
        "emails_saved": emails_saved,
        "skipped_execs": skipped_execs,
    })


def people_step(deps: tuple[str, ...] = (), when=None) -> StepSpec:
    return StepSpec("people", "agent", deps=deps, capability="web", schema=PeopleOutput,
                    finish=_finish_people, when=when or is_outreach_eligible)


# outreach_draft


class OutreachDraft(BaseModel):
    name: str
    title: str = ""
    url: str = ""
    why: str = ""
    message: str

    _name = field_validator("name")(_not_blank)

    @field_validator("url")
    @classmethod
    def _opt_url(cls, value: str) -> str:
        value = (value or "").strip()
        return _url(value) if value else ""

    @field_validator("title", "why")
    @classmethod
    def _clean(cls, value: str) -> str:
        return _line(value)

    @field_validator("message")
    @classmethod
    def _check_message(cls, value: str) -> str:
        value = _line(value)
        if not value:
            raise ValueError("message must not be blank")
        errors = rules.outreach_errors(value)
        if errors:
            raise ValueError("; ".join(errors))
        return value


class OutreachDraftOutput(BaseModel):
    drafts: list[OutreachDraft] = Field(default_factory=list, max_length=MAX_PEOPLE)


def _match_person(draft: OutreachDraft, existing):
    for saved in existing:
        urls = {saved.linkedin_url, *(link.url for link in saved.links)} - {""}
        if saved.name.strip().lower() == draft.name.lower() or (draft.url and draft.url in urls):
            return saved
    return None


def _finish_outreach_draft(out: OutreachDraftOutput, ctx: StepContext) -> StepResult:
    """Save outreach drafts to the people store with status 'queued' so they wait in
    Outbox / People for Harsh's explicit approval (AGENTS.md rule 3: nothing is ever sent
    automatically). Existing contacts already at 'approved', 'sent' or 'replied' are left
    untouched."""
    job = ctx.job
    session = f"pipeline {ctx.run.id}"
    big = _is_big_job(job)
    drafted = 0
    skipped_execs = 0
    kept = []
    for draft in out.drafts:
        if big and is_exec_or_founder(draft.title):
            skipped_execs += 1
            continue
        kept.append(draft)
        existing = people_store.people_for_job(job.id, job.company, job.role)
        match = _match_person(draft, existing)
        if match is not None:
            if match.status in ("approved", "sent", "replied"):
                continue
            links = list(match.links)
            if draft.url and draft.url not in {link.url for link in links}:
                links.append(Link(label="profile", url=draft.url))
            linkedin = match.linkedin_url or (draft.url if "linkedin.com/" in draft.url else "")
            people_store.update_person(match.id, PersonInput(
                name=match.name,
                title=draft.title or match.title,
                company=match.company or job.company,
                role=match.role or job.role,
                job_id=match.job_id or job.id,
                email=getattr(match, "email", "") or "",
                linkedin_url=linkedin,
                links=links,
                status="queued",
                hook=match.hook,
                message=draft.message,
                notes=draft.why or match.notes,
            ))
        else:
            if not draft.url:
                continue
            people_store.add_person(PersonInput(
                name=draft.name,
                title=draft.title,
                company=job.company,
                role=job.role,
                job_id=job.id,
                linkedin_url=draft.url if "linkedin.com/" in draft.url else "",
                links=[Link(label="profile", url=draft.url)],
                status="queued",
                message=draft.message,
                notes=draft.why,
            ))
        job_store.add_activity(job.id, JobActivityInput(
            kind="outreach",
            title=f"Drafted outreach for {draft.name} (awaiting approval)",
            detail=f"{draft.name}" + (f", {draft.title}" if draft.title else "") + f": {draft.message}",
            session=session,
        ))
        drafted += 1
    return StepResult(output={"drafts": [d.model_dump() for d in kept], "drafted": drafted, "skipped_execs": skipped_execs})


def outreach_draft_step(deps: tuple[str, ...] = (), when=None) -> StepSpec:
    return StepSpec("outreach_draft", "agent", deps=deps, capability="web",
                    schema=OutreachDraftOutput, finish=_finish_outreach_draft,
                    when=when or is_outreach_eligible)


# email_draft (cold email outreach -> Dashboard Outbox, never auto-sends)


class ColdEmailDraft(BaseModel):
    name: str
    title: str = ""
    to: str
    subject: str
    body: str
    note: str = ""

    _name = field_validator("name")(_not_blank)

    @field_validator("to")
    @classmethod
    def _check_to(cls, value: str) -> str:
        addr = _opt_email(value)
        if not addr:
            raise ValueError("to email must not be blank")
        return addr

    @field_validator("title", "note")
    @classmethod
    def _clean(cls, value: str) -> str:
        return _line(value)

    @field_validator("subject")
    @classmethod
    def _check_subject(cls, value: str) -> str:
        from app.house_style import strip_dashes, unhyphenate

        raw = (value or "").strip()
        if not raw:
            raise ValueError("subject must not be blank")
        if strip_dashes(raw) != raw:
            raise ValueError("subject must not contain dashes")
        if unhyphenate(raw) != raw:
            raise ValueError("subject must not contain hyphenated words")
        return _line(raw)

    @field_validator("body")
    @classmethod
    def _check_body(cls, value: str) -> str:
        from app.house_style import strip_dashes, unhyphenate

        # Models often write the two characters backslash n for a line break; make them real.
        cleaned = (value or "").replace("\\n", "\n").strip()
        if not cleaned:
            raise ValueError("body must not be blank")
        if strip_dashes(cleaned) != cleaned:
            raise ValueError("body must not contain dashes")
        if unhyphenate(cleaned) != cleaned:
            raise ValueError("body must not contain hyphenated words")
        errors = rules.tech_stack_errors(cleaned, "email body")
        if errors:
            raise ValueError("; ".join(errors))
        return cleaned


class ColdEmailDraftOutput(BaseModel):
    drafts: list[ColdEmailDraft] = Field(default_factory=list, max_length=MAX_PEOPLE)


def _has_saved_non_exec_email(ctx: StepContext) -> bool:
    if ctx.job is None:
        return False
    job = ctx.job
    big = _is_big_job(job)
    for person in people_store.people_for_job(job.id, job.company, job.role):
        if not (getattr(person, "email", "") or "").strip():
            continue
        if big and is_exec_or_founder(person.title):
            continue
        return True
    return False


def _has_email_contact(ctx: StepContext) -> bool:
    """Run email_draft only when outreach-eligible AND at least one non-exec contact has a saved email."""
    if not is_outreach_eligible(ctx):
        return False
    return _has_saved_non_exec_email(ctx)


def has_requested_email_contact(ctx: StepContext) -> bool:
    """For an outreach run: draft cold emails for any small company (regardless of fit)
    or fit 8+ big company that has a non-exec contact with a saved email."""
    if not is_requested_outreach_eligible(ctx):
        return False
    return _has_saved_non_exec_email(ctx)


def _finish_email_draft(out: ColdEmailDraftOutput, ctx: StepContext) -> StepResult:
    """Save cold email drafts to the dashboard Outbox (`app.mail.drafts`) with status 'draft'.
    Never sends email automatically: Harsh previews and confirms each send via `app.mail.send`."""
    from app.mail import drafts as mail_drafts

    job = ctx.job
    session = f"pipeline {ctx.run.id}"
    big = _is_big_job(job)
    existing_people = people_store.people_for_job(job.id, job.company, job.role)
    existing_drafts = mail_drafts.list_drafts()
    seen_keys = {
        (addr.lower(), d.job_id)
        for d in existing_drafts
        for addr in (d.to or [])
    }

    created = 0
    skipped_execs = 0
    skipped_dupes = 0
    kept = []
    for draft in out.drafts:
        if big and is_exec_or_founder(draft.title):
            skipped_execs += 1
            continue
        if (draft.to.lower(), job.id) in seen_keys:
            skipped_dupes += 1
            continue
        person = next(
            (
                p for p in existing_people
                if (getattr(p, "email", "") or "").lower() == draft.to.lower()
                or p.name.strip().lower() == draft.name.lower()
            ),
            None,
        )
        mail_drafts.add_draft(mail_drafts.DraftInput(
            to=[draft.to],
            subject=draft.subject,
            body=draft.body,
            job_id=job.id,
            person_id=person.id if person else "",
            note=draft.note or f"Cold outreach email for {draft.name}",
        ))
        seen_keys.add((draft.to.lower(), job.id))
        kept.append(draft)
        job_store.add_activity(job.id, JobActivityInput(
            kind="outreach",
            title=f"Drafted cold email for {draft.name} (in Outbox)",
            detail=f"To: {draft.to} | Subject: {draft.subject}",
            session=session,
        ))
        created += 1
    return StepResult(output={
        "drafts": [d.model_dump() for d in kept],
        "created": created,
        "skipped_execs": skipped_execs,
        "skipped_dupes": skipped_dupes,
    })


def email_draft_step(deps: tuple[str, ...] = (), when=None) -> StepSpec:
    return StepSpec("email_draft", "agent", deps=deps, capability="reason",
                    schema=ColdEmailDraftOutput, finish=_finish_email_draft,
                    when=when or _has_email_contact)


# review


class ReviewOutput(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    passed: bool = Field(alias="pass")
    issues: list[ReviewIssue] = Field(default_factory=list)


def _finish_review(out: ReviewOutput, ctx: StepContext) -> StepResult:
    issues = [issue.model_dump() for issue in out.issues]
    for issue in rules.packet_issues(ctx.job):
        if issue not in issues:
            issues.append(issue)
    passed = out.passed and not issues
    return StepResult(
        output={"pass": passed, "issues": issues},
        writes={"review": {"passed": passed, "issues": issues}},
    )


def review_step(deps: tuple[str, ...] = ()) -> StepSpec:
    # Spec 6.4: never reviewed by the adapter that wrote the kit or the answers.
    return StepSpec("review", "agent", deps=deps, owns=("review",), capability="cheap",
                    schema=ReviewOutput, finish=_finish_review, independent_of=("kit", "answers"),
                    when=is_deep_effort)
