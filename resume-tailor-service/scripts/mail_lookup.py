"""Search Harsh's application inbox through the Gmail API (read only).

Asked for by Harsh on 2027-01-01 ("always verify with mail"):

  --company NAME   Before a fill handoff and before Submit: recent mail about the company, with
                   confirmations and rejections flagged, so a role already applied is never sent twice.
  --code [QUERY]   After a form sends a verification code (ADP, Workday, Greenhouse security code):
                   the newest code in mail from the last --minutes.

Prints JSON. Exit 2 when Gmail is not configured or fails: then open mail.google.com/mail/u/1 in Ego Lite.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.mail import gmail  # noqa: E402

CONFIRM = re.compile(r"thank you for (?:applying|your application|your interest)|application (?:was )?(?:received|submitted)|we(?:'ve| have) received your application", re.I)
REJECT = re.compile(r"not (?:to )?(?:move|moving) forward|other candidates|unfortunately|position has been filled", re.I)
CODE = re.compile(r"(?:code|passcode|verification|one.time|otp|pin)[^0-9A-Za-z]{0,40}\b([0-9]{4,8}|[A-Z0-9]{6,8})\b", re.I)


def find_code(text: str) -> str | None:
    for match in CODE.finditer(text):
        token = match.group(1)
        if any(ch.isdigit() for ch in token):
            return token
    return None


def company_mail(client, company: str, days: int, limit: int) -> dict:
    name = company.replace('"', "")
    rows = []
    for mid in client.search(f'"{name}" newer_than:{days}d -in:sent', limit=limit):
        m = client.message(mid)
        text = f"{m.subject}\n{m.snippet}\n{m.body[:4000]}"
        kind = "confirmation" if CONFIRM.search(text) else "rejection" if REJECT.search(text) else "other"
        rows.append({"id": m.id, "date": m.date, "from": m.sender, "subject": m.subject[:140], "kind": kind})
    return {"company": company, "checked": len(rows),
            "confirmation": any(r["kind"] == "confirmation" for r in rows),
            "rejection": any(r["kind"] == "rejection" for r in rows), "messages": rows}


def latest_code(client, query: str, minutes: int) -> dict:
    since = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    for mid in client.search(f"{query} newer_than:1d", limit=10):
        m = client.message(mid)
        raw = client._transport(f"messages/{mid}", {"format": "minimal"})
        sent = datetime.fromtimestamp(int(raw.get("internalDate", "0")) / 1000, timezone.utc)
        if sent < since:
            continue
        code = find_code(f"{m.subject}\n{m.snippet}\n{m.body}")
        if code:
            return {"code": code, "from": m.sender, "subject": m.subject[:140], "sent": sent.isoformat()}
    return {"code": None, "note": f"no code in mail from the last {minutes} minutes"}


def main() -> int:
    ap = argparse.ArgumentParser(description="Search the application inbox via the Gmail API")
    ap.add_argument("--company")
    ap.add_argument("--code", nargs="?", const="", metavar="QUERY")
    ap.add_argument("--days", type=int, default=60)
    ap.add_argument("--minutes", type=int, default=15)
    ap.add_argument("--limit", type=int, default=15)
    args = ap.parse_args()
    if not args.company and args.code is None:
        ap.error("give --company NAME or --code [QUERY]")
    try:
        client = gmail.default_client()
        out = company_mail(client, args.company, args.days, args.limit) if args.company else \
            latest_code(client, args.code or "(code OR verification OR verify OR passcode)", args.minutes)
    except gmail.GmailError as exc:
        print(json.dumps({"error": str(exc), "fallback": "open mail.google.com/mail/u/1 in Ego Lite"}))
        return 2
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
