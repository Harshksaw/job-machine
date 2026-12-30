#!/usr/bin/env python3
"""Morning report: rank the dossiers researched overnight and turn their fit gaps into
resume suggestions. Reads the Job Machine API (`JOB_MACHINE_API`, `JOB_MACHINE_API_TOKEN`,
e.g. from ~/.jm-remote) and writes markdown. It never edits the resume or a dossier.

    source ~/.jm-remote && .venv/bin/python scripts/overnight_report.py --hours 14
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import yaml

SERVICE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVICE))
from app import ranking, service_url  # noqa: E402
from app.models import JobWorkspace  # noqa: E402

BANK = SERVICE / "content" / "resume_bank.yaml"
DEFAULT_OUT = SERVICE.parent / "logs"
# Fit gaps that are about the posting or the fit, not a skill the resume could show.
NOT_A_SKILL = re.compile(r"job description|no jd|preference|prefers|located|location|relocat|onsite|on-site|"
                         r"large enterprise|startup|years? of (?:professional )?experience|level usually expects|"
                         r"salary|visa|sponsor", re.IGNORECASE)


def bank_terms(bank_path: Path = BANK) -> list[str]:
    """Every skill term on the resume bank, such as 'Kubernetes', or 'Go' from 'Go (Golang)'."""
    data = yaml.safe_load(bank_path.read_text(encoding="utf-8")) or {}
    terms: set[str] = set()
    for row in data.get("skills") or []:
        for part in re.split(r",(?![^()]*\))", str(row.get("items", ""))):
            term = re.sub(r"\s*\(.*?\)", "", part).strip()
            if len(term) >= 2:
                terms.add(term)
            for inner in re.findall(r"\(([^)]*)\)", part):
                for piece in inner.split(","):
                    if len(piece.strip()) >= 2:
                        terms.add(piece.strip())
    return sorted(terms, key=len, reverse=True)


def covered_by(gap: str, terms: list[str]) -> list[str]:
    """Bank terms a gap names, matched as whole words, case ignored."""
    return [t for t in terms if re.search(rf"(?<![\w+#.]){re.escape(t)}(?![\w+#])", gap, re.IGNORECASE)]


def suggestions(rows: list[dict], terms: list[str]):
    """(have_it, real_gaps). have_it: gaps naming a skill already on the bank, so the resume
    should show it more. real_gaps: gaps naming nothing on the bank. Each with its roles."""
    have: dict[str, set[str]] = defaultdict(set)
    have_terms: dict[str, set[str]] = defaultdict(set)
    real: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        label = f"{row['company']} ({row['role']})"
        for gap in row.get("gaps") or []:
            key = gap.strip().rstrip(".")
            if not key or NOT_A_SKILL.search(key):
                continue
            hits = covered_by(key, terms)
            (have if hits else real)[key].add(label)
            have_terms[key].update(hits)
    have_out = sorted(((g, sorted(have_terms[g]), sorted(r)) for g, r in have.items()), key=lambda x: -len(x[2]))
    real_out = sorted(((g, sorted(r)) for g, r in real.items()), key=lambda x: -len(x[1]))
    return have_out, real_out


def _latest_packet_runs(http: httpx.Client, since: datetime) -> dict[str, dict]:
    resp = http.get("/api/pipeline/runs", params={"pipeline": "packet", "limit": 500})
    resp.raise_for_status()
    data = resp.json()
    runs = data.get("runs", data) if isinstance(data, dict) else data
    latest: dict[str, dict] = {}
    for run in runs:
        if run.get("pipeline") != "packet" or not run.get("job_id"):
            continue
        stamp = run.get("updated_at") or run.get("finished_at") or run.get("created_at") or ""
        try:
            when = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        except ValueError:
            continue
        if when < since:
            continue
        prev = latest.get(run["job_id"])
        if prev is None or stamp > prev["_stamp"]:
            latest[run["job_id"]] = {**run, "_stamp": stamp}
    return latest


def collect(http: httpx.Client, since: datetime) -> list[dict]:
    rows = []
    for job_id, run in _latest_packet_runs(http, since).items():
        run_resp = http.get(f"/api/pipeline/runs/{run['id']}")
        if run_resp.status_code == 404:
            continue
        run_resp.raise_for_status()
        detail = run_resp.json()
        steps = detail.get("steps") or {}
        fit = (steps.get("fit_score") or {}).get("output") or {}
        elig = (steps.get("eligibility") or {}).get("output") or {}
        failed = [n for n in detail.get("order") or [] if (steps.get(n) or {}).get("status") == "failed"]
        job_resp = http.get(f"/api/jobs/{job_id}")
        if job_resp.status_code == 404:
            continue
        job_resp.raise_for_status()
        job = JobWorkspace.model_validate(job_resp.json())
        rows.append({
            "company": job.company, "role": job.role, "run_status": detail.get("status", ""),
            "fit": fit.get("score", job.fit_score), "gaps": fit.get("gaps") or [],
            "eligible": elig.get("eligible"), "elig_reason": elig.get("reason", ""),
            "failed_steps": failed, "rank": ranking.rank_job(job),
            "job_status": job.status, "skip_reason": job.skip_reason or "",
        })
    rows.sort(key=lambda r: r["rank"].sort_key)
    return rows


def _posting_key(row: dict) -> tuple[str, str]:
    return (" ".join(str(row["company"]).lower().split()), " ".join(str(row["role"]).lower().split()))


def _cell(text: str) -> str:
    """A markdown table cell: a pipe inside a name such as "EA | Risk" would split it."""
    return str(text).replace("|", "\\|")


def render(rows: list[dict], terms: list[str], since: datetime) -> str:
    counts: dict[str, int] = defaultdict(int)
    for r in rows:
        counts[r["run_status"]] += 1
    lines = [f"# Overnight report, since {since:%Y-%m-%d %H:%M} UTC", "",
             "Researched: " + (", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "nothing") + ".",
             "", "## Ranked (work top down)", "",
             "| # | Company | Role | Fit | Bucket | Priority | Effort | Run |", "|---|---|---|---|---|---|---|---|"]
    def set_aside(r: dict) -> str:
        if r.get("job_status") == "skipped":
            return f"skipped, {r.get('skip_reason') or 'no reason given'}"
        return r["rank"].drop_reason

    ranked = [r for r in rows if r["eligible"] is not False and not set_aside(r)]
    # One line per posting: LinkedIn lists a repost under a new id, so rows arrive in
    # rank order and the first of each company and role is the best ranked copy.
    copies: dict[tuple[str, str], int] = defaultdict(int)
    for r in ranked:
        copies[_posting_key(r)] += 1
    shown: set[tuple[str, str]] = set()
    i = 0
    for r in ranked:
        key = _posting_key(r)
        if key in shown:
            continue
        shown.add(key)
        i += 1
        fit = r["fit"] if r["fit"] is not None else "?"
        run = r["run_status"] + (f" ({copies[key]} dossiers)" if copies[key] > 1 else "")
        lines.append(f"| {i} | {_cell(r['company'])} | {_cell(r['role'])} | {fit} | {r['rank'].bucket_label} | "
                     f"{r['rank'].score} | {r['rank'].effort} | {run} |")
    out = [r for r in rows if r["eligible"] is False]
    if out:
        lines += ["", "## Ineligible", ""] + [f"- {r['company']} ({r['role']}): {r['elig_reason']}" for r in out]
    dropped = [r for r in rows if r["eligible"] is not False and set_aside(r)]
    if dropped:
        lines += ["", "## Filtered out (research passed them; skipped, or the ranking filter dropped them)", ""]
        lines += [f"- {r['company']} ({r['role']}): {set_aside(r)}" for r in dropped]
    stuck = [r for r in rows if r["failed_steps"]]
    if stuck:
        lines += ["", "## Unfinished (the reconciler retries these)", ""]
        lines += [f"- {r['company']}: {', '.join(r['failed_steps'])}" for r in stuck]
    good = [r for r in ranked if (r["fit"] or 0) >= 6]
    have, real = suggestions(good, terms)
    lines += ["", "## Resume suggestions (fit 6+ eligible roles; suggestions only, nothing edited)", "",
              "### On your resume already, and the role asked for it: make it more visible", ""]
    lines += [f"- {g} (resume has: {', '.join(t)}) for {'; '.join(r)}" for g, t, r in have[:15]] or ["- none"]
    lines += ["", "### Not on the resume bank: learn it, show a project, or skip roles that need it", ""]
    lines += [f"- {g} for {'; '.join(r)}" for g, r in real[:15]] or ["- none"]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--hours", type=float, default=14)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    since = datetime.now(timezone.utc) - timedelta(hours=args.hours)
    with httpx.Client(base_url=service_url.api_url(), headers=service_url.api_headers({}), timeout=30) as http:
        rows = collect(http, since)
    text = render(rows, bank_terms(), since)
    out = args.out or DEFAULT_OUT / f"overnight-report-{datetime.now():%Y-%m-%d}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(text)
    print(f"saved {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
