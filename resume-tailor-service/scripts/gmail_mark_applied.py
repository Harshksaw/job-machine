"""Mark ready dossiers applied when Gmail already holds their application confirmation.

Run on the Mac before each fill pass (see ~/bin/jm-apply-loop). Harsh often submits a handed
off form himself, and until the dossier says applied the fill worker fills that role again (it
filled Andesite AI after his submit, 2026-12-24). This reads Gmail with his own read-only token
(app.mail.gmail) and matches only confirmation subjects that name the company, so a shopping
receipt from a company with the same name (Temu) does not count.

Usage: .venv/bin/python scripts/gmail_mark_applied.py [--dry-run] [--days 30]
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx  # noqa: E402

from app.mail.gmail import GmailClient, HttpTransport, load_credentials  # noqa: E402

CONFIRM = re.compile(
    r"thank(s| you) for (applying|your application|your interest)|application (was |has been )?"
    r"(sent|received|submitted)|we('|’)ve received your application|your application (to|for|at)",
    re.I,
)
OPEN = ("ready", "applying")


def company_key(name: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", name.lower().split("(")[0]).strip()


def confirmed(client: GmailClient, company: str, days: int) -> str | None:
    """The subject of a confirmation email for this company, or None."""
    key = company_key(company)
    if len(key) < 3:
        return None
    query = f'"{key}" subject:(applying OR application OR applied) newer_than:{days}d'
    for message_id in client.search(query, limit=5):
        subject = client.message(message_id).subject or ""
        if CONFIRM.search(subject) and key in company_key(subject):
            return subject
    return None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--days", type=int, default=30)
    args = parser.parse_args()

    base = os.environ["JOB_MACHINE_API"]
    headers = {"Authorization": f"Bearer {os.environ['JOB_MACHINE_API_TOKEN']}", "X-Job-Machine": "dashboard"}
    http = httpx.Client(base_url=base, headers=headers, timeout=120)
    gmail = GmailClient(HttpTransport(load_credentials()))

    marked = 0
    for job in http.get("/api/jobs").json():
        if job["status"] not in OPEN:
            continue
        subject = confirmed(gmail, job["company"], args.days)
        if not subject:
            continue
        print(f"{job['company']}: {subject}")
        if args.dry_run:
            continue
        http.post(f"/api/jobs/{job['id']}/activity", json={
            "kind": "applied", "title": "Applied",
            "detail": f"Gmail confirmation found by gmail_mark_applied: {subject}", "session": "gmail mark applied"})
        http.patch(f"/api/jobs/{job['id']}", params={"session": "gmail mark applied"},
                   json={"status": "applied", "next_action": "Applied; wait for a reply"})
        marked += 1
    print(f"gmail mark applied: {marked} marked")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
