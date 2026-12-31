"""Queue the gated submit stage for forms that a workflow filled and handed off.

Harsh, 2026-12-24: "dont wait for me complete and submit". submit_ready_fills.py only reads
Ego Lite spaces named "quick fill <Company> <date>", so forms filled by a prepare or fill
workflow (spaces named "apply ...") were never submitted. This step queues one `submit`
workflow per such form. The submit stage runs its own gates (status, applied events, the
handoff record against the live fields, the page, stored mail, CAPTCHA), so this only picks
candidates and never presses anything itself.

A form is picked when its prepare or fill workflow completed in the last 72 hours, the dossier
is ready or applying with fit 7 or more, it holds a "Form filled, handoff saved" note, no answer
needs Harsh's input, nothing marks it applied, its next action does not start "Needs Harsh",
and no submit workflow was ever queued for that dossier.

Usage: .venv/bin/python scripts/submit_workflow_fills.py [--dry-run] [--limit 3]
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import jm  # noqa: E402

OPEN = {"ready", "applying"}
HANDOFF = "Form filled, handoff saved"
MIN_FIT = 7
WINDOW = timedelta(hours=72)


def _finished_at(run: dict) -> datetime | None:
    events = run.get("events") or []
    if not events or not events[-1].get("at"):
        return None
    return datetime.fromisoformat(events[-1]["at"])


def blocker(job: dict) -> str:
    """Why this dossier must not go to the submit stage, or "" when it may."""
    if job.get("status") not in OPEN:
        return f"status {job.get('status')}"
    # Harsh 2026-12-31: fit 6 is enough when the role is open to Canada or worldwide (matches the submit gate).
    open_loc = re.search(r"canada|worldwide|anywhere|global|americas|north america", job.get("location") or "", re.I)
    if (job.get("fit_score") or 0) < (MIN_FIT - 1 if open_loc else MIN_FIT):
        return f"fit {job.get('fit_score')}"
    if (job.get("next_action") or "").startswith("Needs Harsh"):
        return "flagged for Harsh"
    activities = job.get("activities") or []
    if any(a.get("kind") == "applied" for a in activities):
        return "applied event"
    if not any((a.get("title") or "") == HANDOFF for a in activities):
        return "no handoff note"
    if any(a.get("needs_user_input") for a in job.get("application_answers") or []):
        return "an answer needs Harsh"
    return ""


def candidates(runs: list[dict], now: datetime) -> list[dict]:
    """Completed fill workflows inside the window whose dossier never had a submit run."""
    submitted = {r["job_id"] for r in runs if r.get("goal") == "submit"}
    busy = {r["job_id"] for r in runs if r.get("status") in jm.ACTIVE}
    seen: set[str] = set()
    picked = []
    for run in runs:
        job_id = run.get("job_id")
        if (run.get("goal") not in ("prepare", "fill") or run.get("status") != "completed"
                or job_id in submitted or job_id in busy or job_id in seen):
            continue
        finished = _finished_at(run)
        if finished is None or now - finished > WINDOW:
            continue
        seen.add(job_id)
        picked.append(run)
    return picked


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=3)
    args = parser.parse_args()
    queued = 0
    for run in candidates(jm.call("/api/workflows"), datetime.now(timezone.utc)):
        if queued >= args.limit:
            break
        job = jm.call(f"/api/jobs/{run['job_id']}")
        why = blocker(job)
        if why:
            print(f"submit workflow fills: skip {run['company']} ({why})")
            continue
        if args.dry_run:
            print(f"submit workflow fills: would queue submit for {run['company']}")
        else:
            out = jm.call("/api/workflows", {"job_id": run["job_id"], "goal": "submit"})
            print(f"submit workflow fills: queued submit {out['id'][:8]} for {run['company']}")
        queued += 1
    if not queued:
        print("submit workflow fills: nothing to submit")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
