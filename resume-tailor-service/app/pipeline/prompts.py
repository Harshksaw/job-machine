"""Prompt templates for agent steps.

Each agent step has `prompts/<step>.md`, written for any agent: no tool or vendor names.
Placeholders are `{{name}}`, filled from the dossier, the run, prior step outputs and the
resume bank ledger, then from `extra`, which wins. Adapters render the prompt and append
their own output footer (spec section 5.1).

The version is the first 12 hex characters of sha256 over the template source, so the
attempt ledger can compare prompt versions across jobs.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from app.bank import load_bank
from app.pipeline.runner import StepContext

PROMPT_DIR = Path(__file__).resolve().parent / "prompts"
BANK_PATH = Path(__file__).resolve().parents[2] / "content" / "resume_bank.yaml"
_PLACEHOLDER = re.compile(r"\{\{\s*([a-z_]+)\s*\}\}")

# Step-scoped JD character limits to trim unnecessary input tokens per step.
_STEP_JD_LIMITS: dict[str, int] = {
    "eligibility": 6000,
    "fit_score": 10000,
    "company_context": 4000,
    "form_fields": 4000,
    "people": 3000,
    "outreach_draft": 3000,
    "email_draft": 3000,
    "review": 8000,
}
_DEFAULT_JD_LIMIT = 16000

# Step-scoped prior output keys so steps only receive context they actually read.
_STEP_OUTPUT_KEYS: dict[str, tuple[str, ...]] = {
    "eligibility": ("liveness", "fetch_jd"),
    "fit_score": ("eligibility",),
    "company_context": ("fit_score", "company_pages"),
    "people": ("fit_score", "company_context", "company_pages"),
    "outreach_draft": ("fit_score", "company_context", "people"),
    "email_draft": ("fit_score", "company_context", "people"),
    "review": ("fit_score", "kit", "answers"),
}

_STEP_WORDING_SCOPE: dict[str, str] = {
    "outreach_draft": "outreach",
    "email_draft": "email",
    "review": "all",
}


def _trim(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "\n...[truncated for token budget]"


def _scoped_outputs(ctx: StepContext, step_name: str) -> dict:
    allowed = _STEP_OUTPUT_KEYS.get(step_name)
    if allowed is None:
        return ctx.outputs
    return {k: ctx.outputs[k] for k in allowed if k in ctx.outputs}


def _wording_feedback(step_name: str) -> str:
    scope = _STEP_WORDING_SCOPE.get(step_name, "all")
    try:
        from app import wording
        block = wording.prompt_block(scope)
    except Exception:
        block = ""
    return block or "(none yet)"


def template_source(step_name: str) -> str:
    if not re.fullmatch(r"[a-z_]+", step_name):
        raise FileNotFoundError(f"no prompt template for step {step_name!r}")
    path = PROMPT_DIR / f"{step_name}.md"
    if not path.is_file():
        raise FileNotFoundError(f"no prompt template for step {step_name!r}")
    return path.read_text(encoding="utf-8")


def version(source: str) -> str:
    return hashlib.sha256(source.encode("utf-8")).hexdigest()[:12]


def _ledger() -> str:
    from app.application_kit import build_source_index

    sources = build_source_index(load_bank(BANK_PATH))
    return "\n".join(f"- {source_id}: {text}" for source_id, text in sources.items())


def _or_none(text: object) -> str:
    value = str(text or "").strip()
    return value or "(none)"


def _values(ctx: StepContext, step_name: str = "") -> dict[str, object]:
    job = ctx.job
    if job is None:
        # A task run (mail sync) has no dossier: only the run and step outputs.
        return {
            "run_id": ctx.run.id,
            "outputs": json.dumps(_scoped_outputs(ctx, step_name), indent=2, sort_keys=True, default=str),
        }
    fields = [
        f"- {field.label} [{field.kind}{', required' if field.required else ''}]"
        + (f" options: {', '.join(field.options)}" if field.options else "")
        for field in job.form_fields
    ]
    answers = [
        f"- Q: {answer.question}\n  A: "
        + ("(needs the candidate)" if answer.needs_user_input else _or_none(answer.answer))
        for answer in job.application_answers
    ]
    from app import people_store
    from app.ranking import is_big_company

    big = is_big_company(job.company, job.priority, f"{job.company_context or ''} {job.notes or ''}")
    company_size_tier = "large" if big else "small"
    if big:
        outreach_target_guidance = (
            "Large company: DO NOT target founders, cofounders, CEO, CTO, or C-suite executives. "
            "Target (1) the hiring manager or Engineering Manager for the specific team owning this role, "
            "and (2) 1 to 2 Software Engineers or Senior Engineers on that same team "
            "(plus a technical recruiter for this org if named)."
        )
    else:
        outreach_target_guidance = (
            "Small startup: target the hiring manager or an engineer on the team first; "
            "founders or CTO are fine when the team is small or when they posted the role directly."
        )

    known_people = [
        f"- {p.name}"
        + (f" ({p.title})" if p.title else "")
        + (f" <{p.email}>" if getattr(p, "email", "") else "")
        + (f", {p.linkedin_url or (p.links[0].url if p.links else '')}" if (p.linkedin_url or p.links) else "")
        + (f": {p.notes}" if p.notes else "")
        for p in people_store.people_for_job(job.id, job.company, job.role)
    ]
    return {
        "run_id": ctx.run.id,
        "company": job.company,
        "role": job.role,
        "location": _or_none(job.location),
        "work_mode": _or_none(job.work_mode),
        "remote_scope": _or_none(job.discovery_region.remote_scope if job.discovery_region else ""),
        "compensation": _or_none(job.compensation),
        "job_url": _or_none(job.job_url),
        "apply_url": _or_none(job.apply_url),
        "jd_text": _trim(_or_none(job.jd_text), _STEP_JD_LIMITS.get(step_name, _DEFAULT_JD_LIMIT)),
        "notes": _or_none(job.notes),
        "fit_score": _or_none(job.fit_score),
        "company_context": _or_none(job.company_context),
        "why_this_role": _or_none(job.why_this_role),
        "cover_letter": _or_none(job.cover_letter),
        "form_fields": "\n".join(fields) or "(none read)",
        "answers": "\n".join(answers) or "(none)",
        "people": "\n".join(known_people) or "(none saved yet)",
        "company_size_tier": company_size_tier,
        "outreach_target_guidance": outreach_target_guidance,
        "wording_feedback": _wording_feedback(step_name),
        "outputs": json.dumps(_scoped_outputs(ctx, step_name), indent=2, sort_keys=True, default=str),
        "company_pages": _company_pages(ctx),
    }


def _company_pages(ctx: StepContext) -> str:
    pages = (ctx.outputs.get("company_pages") or {}).get("pages") or []
    if not pages:
        return "(none fetched)"
    return "\n\n".join(f"[{page['kind']}] {page['url']}\n{page['text']}" for page in pages)


def render(step_name: str, ctx: StepContext, extra: dict | None = None) -> tuple[str, str]:
    source = template_source(step_name)
    values = {**_values(ctx, step_name), **(extra or {})}
    names = set(_PLACEHOLDER.findall(source))
    if "ledger" in names and "ledger" not in values:
        values["ledger"] = _ledger()
    missing = sorted(names - set(values))
    if missing:
        raise KeyError(f"prompt {step_name} has unknown placeholders: {', '.join(missing)}")
    text = _PLACEHOLDER.sub(lambda match: str(values[match.group(1)]), source)
    return text, version(source)
