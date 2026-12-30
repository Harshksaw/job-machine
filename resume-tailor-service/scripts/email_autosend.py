#!/usr/bin/env python3
"""Send at most one Outbox email draft per run, for a cron every 5 minutes.

Harsh asked on 2026-12-30 for email outreach to keep sending on its own with a 5 minute gap
("well keep sending emial wiht 5min gap"). Each run picks the oldest draft that passes every
check below, attaches the resume, adds the LinkedIn, GitHub and portfolio links, previews it
and sends it with that preview's token. The server still enforces the daily cap and the
minimum gap (GMAIL_DAILY_CAP, GMAIL_MIN_GAP_SECONDS).

A draft is skipped (never sent, never edited) when:
- it has more than one recipient, or its dossier is gone or no longer active;
- the address is not the email saved on the draft's own contact, or the address does not
  look like that person's (eglass@ for James Yurkovich);
- the greeting does not use the contact's first name, or the body has a literal backslash n;
- the company is big (app.ranking.is_big_company), or the domain is .edu or .gov;
- the same email domain already got a sent email.

Off unless JM_EMAIL_AUTOSEND=1. Reads JOB_MACHINE_API / JOB_MACHINE_API_TOKEN like the other
scripts. Prints one JSON line per run for the cron log.

    JM_EMAIL_AUTOSEND=1 .venv/bin/python scripts/email_autosend.py [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx

SERVICE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVICE))
from app import service_url  # noqa: E402
from app.ranking import is_big_company  # noqa: E402

ACTIVE = {"ready", "applying", "applied", "outreach", "interview"}
LINKS = [
    {"label": "LinkedIn", "url": "https://www.linkedin.com/in/harsh-kumar-s-32727b247"},
    {"label": "GitHub", "url": "https://github.com/Harshksaw"},
    {"label": "Portfolio", "url": "https://harshsaw.me"},
]
# Personal mailboxes say nothing about the company, so they never count as "already emailed".
FREE_MAIL = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "yahoo.com",
             "icloud.com", "me.com", "proton.me", "protonmail.com", "hey.com", "fastmail.com"}
DEFAULT_RESUME = str(SERVICE / "data" / "Harsh_Saw_Resume.pdf")


def _words(name: str) -> list[str]:
    return [w.lower() for w in re.findall(r"[A-Za-z]+", name or "")]


def email_matches_name(email: str, name: str) -> bool:
    """True when the local part of the address plausibly belongs to this person."""
    local = re.sub(r"[^a-z]", "", email.split("@", 1)[0].lower())
    parts = _words(name)
    if not local or not parts:
        return False
    first, last = parts[0], parts[-1]
    if (len(first) > 2 and first in local) or (len(last) > 2 and last in local):
        return True
    return local in {first[0] + last, first + last[0], first[0] + last[0]}


def clean_body(body: str, subject: str) -> str:
    """Mechanical repairs only: real line breaks, and drop a first line that repeats the subject."""
    body = body.replace("\\n", "\n").strip()
    lines = body.split("\n")
    if subject.strip() and lines and lines[0].strip().lower() == subject.strip().lower():
        body = "\n".join(lines[1:]).strip()
    return body


def domain(email: str) -> str:
    return email.rsplit("@", 1)[-1].lower().strip()


_SCALE = re.compile(
    r"\b(thousands?|hundreds?|millions?|daily active|dau|mau)\b"
    r"|\b\d[\d,.]*\s*(k|m)?\+?\s*(active\s+)?(users|customers|people|members|requests|students|staff)\b",
    re.I,
)


def unsupported_scale(body: str) -> bool:
    """True when the body claims reach the bank does not back. Only the 30K+ users figure is real."""
    for m in _SCALE.finditer(body or ""):
        if not re.fullmatch(r"30\s*k\+?\s*(active\s+)?users", m.group(0).strip(), re.I):
            return True
    return False


def check(draft: dict, job: dict | None, person: dict | None, sent_domains: set[str]) -> str:
    """Empty string when the draft may go out, else the reason it is skipped."""
    to = [t.strip().lower() for t in draft.get("to") or [] if t.strip()]
    if len(to) != 1:
        return "needs exactly one recipient"
    addr = to[0]
    if not job:
        return "dossier not found"
    if job.get("status") not in ACTIVE:
        return f"dossier status {job.get('status')}"
    if not person:
        return "contact not found on the dossier"
    if (person.get("email") or "").strip().lower() != addr:
        return "address is not the contact's saved email"
    if not email_matches_name(addr, person.get("name") or ""):
        return "address does not match the contact's name"
    words = _words(person.get("name") or "")
    body = draft.get("body") or ""
    if not words or not body.lstrip().lower().startswith(f"hi {words[0]},"):
        return "greeting does not use the contact's first name"
    if "\\n" in body:
        return "body has a literal backslash n"
    if "\n\n" not in body.strip():
        return "body has no paragraph breaks"
    if unsupported_scale(body):
        return "claims a scale or user count the resume bank does not support"
    dom = domain(addr)
    if dom.endswith((".edu", ".gov")) or ".edu." in dom or ".gov." in dom:
        return "university or government address"
    context = f"{job.get('company_context') or ''} {job.get('notes') or ''}"
    if is_big_company(job.get("company") or "", job.get("priority") or "", context):
        return "big company"
    if dom in sent_domains and dom not in FREE_MAIL:
        return "this company was already emailed"
    return ""


def _person_for(draft: dict, people: list[dict]) -> dict | None:
    to = {t.strip().lower() for t in draft.get("to") or []}
    pid = draft.get("person_id") or ""
    for p in people:
        if pid and p.get("id") == pid:
            return p
    for p in people:
        if (p.get("email") or "").strip().lower() in to:
            return p
    return None


def run(http: httpx.Client, resume: str, dry_run: bool) -> dict:
    out: dict = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "skipped": {}}
    drafts = http.get("/api/pipeline/mail/drafts").json()
    sent_domains = {domain(t) for d in drafts if d.get("status") == "sent" for t in d.get("to") or []}
    sent_jobs = {d.get("job_id") for d in drafts if d.get("status") == "sent" and d.get("job_id")}
    sent_companies: set[str] = set()
    pending = sorted((d for d in drafts if d.get("status") == "draft"), key=lambda d: d.get("created_at") or "")
    for draft in pending:
        # A literal backslash n is a formatting slip, not content: repair it before the checks.
        draft["body"] = clean_body(draft.get("body") or "", draft.get("subject") or "")
        if draft.get("job_id") in sent_jobs:
            out["skipped"][draft["id"]] = "this job's company was already emailed"
            continue
        job_resp = http.get(f"/api/jobs/{draft.get('job_id')}") if draft.get("job_id") else None
        job = job_resp.json() if job_resp is not None and job_resp.status_code == 200 else None
        people = []
        if job:
            resp = http.get(f"/api/jobs/{job['id']}/people")
            people = resp.json() if resp.status_code == 200 else []
        company = (job or {}).get("company", "").strip().lower()
        if not sent_companies and sent_jobs:
            for jid in sent_jobs:
                resp = http.get(f"/api/jobs/{jid}")
                if resp.status_code == 200:
                    sent_companies.add((resp.json().get("company") or "").strip().lower())
        reason = "this company was already emailed" if company and company in sent_companies else ""
        reason = reason or check(draft, job, _person_for(draft, people), sent_domains)
        if reason:
            out["skipped"][draft["id"]] = reason
            continue
        out["picked"] = {"id": draft["id"], "to": draft["to"], "company": job.get("company")}
        if dry_run:
            return out
        update = {k: draft.get(k) for k in ("to", "subject", "body", "cc", "job_id", "person_id", "note")}
        update.update(attachments=[resume], links=LINKS)
        resp = http.put(f"/api/pipeline/mail/drafts/{draft['id']}", json=update)
        resp.raise_for_status()
        preview = http.post(f"/api/pipeline/mail/drafts/{draft['id']}/preview")
        if preview.status_code != 200:
            out["error"] = f"preview {preview.status_code}: {preview.text[:200]}"
            return out
        facts = preview.json()
        if not facts.get("sendable", True) or (facts.get("pacing") or {}).get("blocked"):
            out["waiting"] = facts.get("pacing")
            return out
        sent = http.post(f"/api/pipeline/mail/drafts/{draft['id']}/send",
                         json={"confirm_token": facts["confirm_token"]})
        out["sent"] = sent.status_code == 200
        if not out["sent"]:
            out["error"] = f"send {sent.status_code}: {sent.text[:200]}"
        return out
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--resume", default=os.environ.get("JM_EMAIL_RESUME", DEFAULT_RESUME))
    args = ap.parse_args(argv)
    if os.environ.get("JM_EMAIL_AUTOSEND") != "1" and not args.dry_run:
        print(json.dumps({"off": "JM_EMAIL_AUTOSEND is not 1"}))
        return 0
    headers = {**service_url.api_headers({}), "X-Job-Machine": "dashboard"}
    with httpx.Client(base_url=service_url.api_url(), headers=headers, timeout=120) as http:
        print(json.dumps(run(http, args.resume, args.dry_run), default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
