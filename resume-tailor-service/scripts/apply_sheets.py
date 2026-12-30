#!/usr/bin/env python3
"""One apply sheet per ready dossier, for the morning apply run: ATS keywords, resume wording
suggestions, honest gaps, the cover letter and outreach contacts, all on one page.

Reads the Job Machine API (`JOB_MACHINE_API`, `JOB_MACHINE_API_TOKEN`, e.g. from ~/.jm-remote)
and content/resume_bank.yaml. It never edits the resume, the bank or a dossier: every line is a
suggestion. A keyword or requirement the bank does not back is listed as a gap, never as wording
to add, because AGENTS.md forbids claiming experience Harsh does not have.

    source ~/.jm-remote && .venv/bin/python scripts/apply_sheets.py              # status ready
    .venv/bin/python scripts/apply_sheets.py --status ready --min-fit 7 --out logs/apply-sheets
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

import httpx
import yaml

SERVICE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVICE))
from app import service_url  # noqa: E402

BANK = SERVICE / "content" / "resume_bank.yaml"
DEFAULT_OUT = SERVICE.parent / "logs" / "apply-sheets"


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


def _list(http: httpx.Client, path: str, key: str, **params) -> list[dict]:
    resp = http.get(path, params=params)
    resp.raise_for_status()
    data = resp.json()
    return data.get(key, data) if isinstance(data, dict) else data


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--status", default="ready")
    ap.add_argument("--min-fit", type=int, default=7)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)
    out = (args.out or DEFAULT_OUT) / f"{datetime.now():%Y-%m-%d}"
    out.mkdir(parents=True, exist_ok=True)
    text = bank_text()
    index = [f"# Apply sheets {datetime.now():%Y-%m-%d %H:%M}", "", "| Fit | Company | Role | Sheet |", "|---|---|---|---|"]
    with httpx.Client(base_url=service_url.api_url(), headers=service_url.api_headers({}), timeout=60) as http:
        jobs = _list(http, "/api/jobs", "jobs", status=args.status, limit=500)
        jobs = [j for j in jobs if (j.get("fit_score") or 0) >= args.min_fit]
        jobs.sort(key=lambda j: -(j.get("fit_score") or 0))
        for brief in jobs:
            job = http.get(f"/api/jobs/{brief['id']}").json()
            resp = http.get(f"/api/jobs/{brief['id']}/people")
            people = resp.json() if resp.status_code == 200 else []
            people = people.get("people", people) if isinstance(people, dict) else people
            name = f"{_slug(job.get('company') or '')}-{_slug(job.get('role') or '')}.md"
            (out / name).write_text(sheet(job, people, text), encoding="utf-8")
            index.append(f"| {job.get('fit_score')} | {job.get('company')} | {job.get('role')} | [{name}]({name}) |")
    (out / "index.md").write_text("\n".join(index) + "\n", encoding="utf-8")
    print(f"{len(jobs)} sheets in {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
