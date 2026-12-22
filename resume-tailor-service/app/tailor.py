import json
from typing import Callable
from pydantic import BaseModel, Field, ValidationError
from app.bank import ResumeBank
from app import llm
from app.errors import TailorValidationError
from app.models import Manifest
from app.validate import untraceable_facts, validate_manifest


def _describe_bank(bank: ResumeBank) -> str:
    lines: list[str] = []
    # `.plain`: the selector only returns ids, so the "**...**" render markers
    # would be noise in the prompt and could leak into the summary it writes.
    for job in bank.jobs:
        lines.append(f"JOB {job.id} ({job.company}, {job.title}, {job.dates}):")
        for b in job.bullets:
            lines.append(f"  - {b.id}: {b.plain}")
    for proj in bank.projects:
        lines.append(f"PROJECT {proj.id} ({proj.name}):")
        for b in proj.bullets:
            lines.append(f"  - {b.id}: {b.plain}")
    lines.append("ACHIEVEMENTS:")
    for b in bank.achievements:
        lines.append(f"  - {b.id}: {b.plain}")
    lines.append("SKILL CATEGORIES:")
    for skill in bank.skills:
        lines.append(f"  - {skill.id}: {skill.category}: {skill.items}")
    return "\n".join(lines)


def build_prompt(jd_text: str, company: str, role: str, bank: ResumeBank, previous_errors: list[str] | None = None) -> str:
    correction = ""
    if previous_errors:
        correction = (
            "\nYour previous response was invalid for these reasons:\n"
            + "\n".join(f"- {e}" for e in previous_errors)
            + "\nFix these and respond again, following the rules exactly.\n"
        )
    job_ids = sorted({job.id for job in bank.jobs})
    return f"""You are selecting content for a resume tailored to a specific job.
Company: {company}
Role: {role}
Job description:
{jd_text}

Below is the ONLY resume content that exists. You may only reference these
exact IDs. You may NOT invent new bullet text, new IDs, or new facts.

{_describe_bank(bank)}
How much to select: fill one full page. The renderer drops the least relevant
content automatically if the result overflows, so selecting generously is safe
while selecting sparingly is not -- an under-filled resume wastes the page and
reads as thin. Concretely: include every bullet that supports this JD, keep
most bullets for the two most recent jobs, and include both projects unless
one is clearly irrelevant to the role. Order within each list still matters:
most relevant first, because that is the order the trimmer removes from.
{correction}
Rules for the summary, which is the only prose you write:
- Every number must be copied character-for-character from the content above.
  Never total, average, round or extrapolate. If two bullets say "30K+" and
  "12K+", you may cite either, never "40K+". Never state a years-of-experience
  figure unless that exact figure appears above.
- Every product, tool and company name must appear above, spelled as it is
  spelled above.
- The safest summary reuses the wording of the bullets you selected.

Respond with ONLY a JSON object (no prose, no markdown fences) matching this shape:
{{
  "summary": "1-2 sentence summary using ONLY facts/numbers that appear above",
  "job_selections": [{{"job_id": "<one of {job_ids}>", "bullet_ids": ["<ids from that job, most relevant first>"]}}, ... one entry per job, every job must appear],
  "project_selections": [{{"project_id": "<project id>", "bullet_ids": ["<ids from that project>"]}}, ... most relevant project first],
  "achievement_ids": ["<achievement ids, most relevant first>"],
  "skill_ids": ["<5-6 most relevant skill category ids, most relevant first>"],
  "job_trim_priority": ["<all job ids, ordered least-relevant to most-relevant to this JD>"]
}}"""


def parse_manifest_json(raw_text: str) -> dict:
    text = raw_text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text
        if text.endswith("```"):
            text = text.rsplit("```", 1)[0]
        text = text.strip()
        if text.startswith("json"):
            text = text[len("json"):].strip()
    return json.loads(text)


def get_manifest(
    jd_text: str,
    company: str,
    role: str,
    bank: ResumeBank,
    complete: Callable[[str], str] = llm.completer("reason", Manifest.model_json_schema(), step="tailor"),
    # Two retries, not one. Each retry feeds the exact validator errors back,
    # and in the 2026-08-16 batch several dossiers were one correction short of
    # a valid manifest when attempts ran out.
    max_retries: int = 2,
) -> Manifest:
    previous_errors: list[str] | None = None
    complete = llm.fresh(complete)
    attempts = max_retries + 1
    for attempt in range(attempts):
        prompt = build_prompt(jd_text, company, role, bank, previous_errors)
        raw_text = complete(prompt)
        try:
            parsed = parse_manifest_json(raw_text)
            manifest = Manifest.model_validate(parsed)
        except (json.JSONDecodeError, ValidationError) as e:
            previous_errors = [f"response was not valid JSON matching the manifest schema: {e}"]
            continue
        errors = validate_manifest(manifest, bank)
        if not errors:
            return manifest
        previous_errors = errors
    raise TailorValidationError(f"manifest invalid after {attempts} attempt(s): {previous_errors}")


class VariationList(BaseModel):
    variations: list[str] = Field(min_length=1, max_length=4)


def suggest_variations(
    target_id: str,
    current_text: str,
    original_bank_text: str,
    jd_text: str,
    company: str,
    role: str,
    bank: ResumeBank,
    *,
    instruction: str = "",
    complete: Callable[[str], str] | None = None,
) -> list[dict]:
    """Generate 3 JD-aligned phrasing variations for a summary or bullet, fact-checked against the bank."""
    is_summary = target_id == "summary"
    style_rule = (
        "1-2 concise sentences in plain text (no **bold** markers, no bullets)"
        if is_summary
        else "1 crisp resume bullet (max ~28 words), wrapping key tech/metrics in **bold** markers"
    )
    extra = f"\nUser guidance: {instruction.strip()}\n" if (instruction or "").strip() else ""
    prompt = f"""Rewrite this resume {"summary" if is_summary else "bullet"} into 3 distinct, natural variations tailored to the role below.
Company: {company}
Role: {role}
Job description (excerpt):
{(jd_text or "")[:3000]}

Canonical bank text (ONLY source of facts):
{original_bank_text}

Current text:
{current_text}
{extra}
Strict rules:
- Format each variation as {style_rule}.
- Keep EVERY number, percentage, company, product, and tool name grounded in the canonical bank text / resume bank. Never invent, combine, round, or exaggerate any number or skill.
- Vary the verb/framing/emphasis to align with the job description terminology where truthfully supported.
- No em-dashes, no buzzword filler, no first-person pronouns.

Respond with ONLY JSON matching:
{{"variations": ["variation 1", "variation 2", "variation 3"]}}"""

    fn = llm.fresh(complete or llm.completer("cheap", VariationList.model_json_schema(), step="tailor_variations"))
    raw = fn(prompt)
    parsed = parse_manifest_json(raw)
    result = VariationList.model_validate(parsed)

    items: list[dict] = []
    for candidate in result.variations:
        cleaned = " ".join((candidate or "").replace("\u2014", ", ").split()).strip()
        if not cleaned:
            continue
        bad = untraceable_facts(cleaned.replace("**", ""), bank)
        items.append({"text": cleaned, "valid": len(bad) == 0, "untraceable": bad})

    valid_only = [item for item in items if item["valid"]]
    if valid_only:
        return valid_only
    return items
