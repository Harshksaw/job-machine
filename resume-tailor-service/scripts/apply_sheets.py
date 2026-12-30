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
import sys
from datetime import datetime
from pathlib import Path

import httpx

SERVICE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVICE))
from app import service_url  # noqa: E402
from app.apply_sheet import BANK, _slug, bank_text, on_bank, sheet, split_keywords  # noqa: E402,F401

DEFAULT_OUT = SERVICE.parent / "logs" / "apply-sheets"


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
