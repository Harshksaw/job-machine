"""Apply sheet for one dossier: ATS keywords split by whether the resume bank backs them,
rewording suggestions, honest gaps, positioning, the cover letter and outreach contacts.

Used by scripts/apply_sheets.py (markdown files for the morning run) and by
GET /api/jobs/{id}/apply-sheet (the dashboard Sheet tab). It never edits anything: a keyword or
requirement the bank does not back is listed as a gap, never as wording to add, because
AGENTS.md forbids claiming experience Harsh does not have.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

BANK = Path(__file__).resolve().parent.parent / "content" / "resume_bank.yaml"


def bank_text(bank_path: Path = BANK) -> str:
    """Every string on the resume bank, lowercased, so a JD phrase can be checked against it."""
    data = yaml.safe_load(bank_path.read_text(encoding="utf-8")) or {}
    parts: list[str] = []

    def walk(node) -> None:
        if isinstance(node, str):
            parts.append(node)
        elif isinstance(node, dict):
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(data)
    return "\n".join(parts).lower()


def on_bank(phrase: str, text: str) -> bool:
    """True when the phrase, or every word of it longer than 2 letters, is on the bank."""
    p = phrase.strip().lower()
    if not p:
        return False
    if re.search(rf"(?<![\w+#.]){re.escape(p)}(?![\w+#])", text):
        return True
    words = [w for w in re.findall(r"[a-z0-9+#.]+", p) if len(w) > 2]
    return bool(words) and all(re.search(rf"(?<![\w+#]){re.escape(w)}(?![\w+#])", text) for w in words)


def split_keywords(keywords: list[str], text: str) -> tuple[list[str], list[str]]:
    """(on_resume, not_on_bank), order kept, duplicates dropped."""
    have, missing, seen = [], [], set()
    for k in keywords:
        key = k.strip()
        if not key or key.lower() in seen:
            continue
        seen.add(key.lower())
        (have if on_bank(key, text) else missing).append(key)
    return have, missing


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:60] or "job"


def sheet(job: dict, people: list[dict], text: str) -> str:
    fa = job.get("fit_analysis") or {}
    link = job.get("apply_url") or job.get("job_url") or ""
    lines = [f"# {job.get('company')}: {job.get('role')}", "",
             f"Fit {job.get('fit_score') or fa.get('score') or '?'} · status {job.get('status')} · "
             f"{job.get('location') or ''} · [apply]({link})", ""]
    if fa.get("verdict"):
        lines += [f"**Verdict:** {fa['verdict']}", ""]
    if fa.get("role_thesis"):
        lines += [f"**Lead with:** {fa['role_thesis']}", ""]

    have, missing = split_keywords(fa.get("keywords") or [], text)
    lines += ["## ATS keywords (exact JD wording)", "",
              "On your resume already: use these exact phrases in the summary, skills line and bullets.", ""]
    lines += [f"- {k}" for k in have] or ["- none found"]
    lines += ["", "Not on the resume bank: add only if it is true and you can talk to it, otherwise it is a gap.", ""]
    lines += [f"- {k}" for k in missing] or ["- none"]

    ev = fa.get("evidence") or []
    strong = [e for e in ev if e.get("strength") == "strong"]
    partial = [e for e in ev if e.get("strength") == "partial"]
    gap = [e for e in ev if e.get("strength") == "gap"]
    lines += ["", "## Experience and project changes (suggestions, nothing edited)", ""]
    if strong:
        lines += ["Keep near the top, already a strong match:", ""]
        lines += [f"- {e['requirement']}: {e.get('proof', '')}" for e in strong]
        lines.append("")
    if partial:
        lines += ["Reword the bullet behind the proof so it names the requirement in the JD's words:", ""]
        lines += [f"- **{e['requirement']}**: today the proof is \"{e.get('proof', '')}\". Rewrite that "
                  f"bullet to say what you did in terms of \"{e['requirement']}\", same facts, same numbers."
                  for e in partial]
        lines.append("")
    gaps = [e["requirement"] for e in gap] + [g for g in (fa.get("gaps") or []) if g not in {e["requirement"] for e in gap}]
    lines += ["Honest gaps: do not claim these. Close one with a small real project, or name it as "
              "something you are learning in the cover letter:", ""]
    lines += [f"- {g}" for g in gaps] or ["- none"]
    if fa.get("positioning"):
        lines += ["", "## Positioning for this application", ""] + [f"- {p}" for p in fa["positioning"]]

    lines += ["", "## Cover letter", ""]
    lines += [job["cover_letter"].strip()] if (job.get("cover_letter") or "").strip() else ["(not written yet)"]

    lines += ["", "## Outreach", ""]
    if people:
        for p in people:
            url = p.get("linkedin_url") or ""
            email = p.get("email") or ""
            contact = " · ".join(x for x in (url, email) if x) or "no link yet"
            lines.append(f"- {p.get('name')} ({p.get('title') or p.get('role') or ''}), {p.get('status')}, {contact}")
            if p.get("message"):
                lines.append(f"  > {p['message']}")
    else:
        lines.append("- no contacts found yet")
    return "\n".join(lines) + "\n"
