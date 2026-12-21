"""Resolve the apply URL of every open Himalayas (or ?gh_jid / ?ashby_jid embed) dossier.

    .venv/bin/python scripts/resolve_apply_urls.py [--service-url http://127.0.0.1:8420]
                                                  [--browser] [--id <dossier id> ...]

Resolution only: each dossier goes through POST /api/jobs/<id>/resolve-apply, which PATCHes
apply_url and adds one activity when the employer's posting is found and verified, or logs
the refusal once. Nothing is filled, opened or submitted. Plain HTTP unless --browser, which
lets the service read a Cloudflare guarded Himalayas page in Ego Lite.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.fillers.resolve import needs_resolve  # noqa: E402

OPEN = {"discovered", "researching", "ready", "applying"}


def _call(method: str, url: str, body: dict | None = None, timeout: int = 180) -> dict | list:
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json", "X-Job-Machine": "dashboard"}
    token = os.environ.get("JOB_MACHINE_API_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    default_api = (os.environ.get("JOB_MACHINE_API") or os.environ.get("RESUME_TAILOR_URL") or "http://127.0.0.1:8420").strip().rstrip("/")
    parser.add_argument("--service-url", default=default_api)
    parser.add_argument("--browser", action="store_true")
    parser.add_argument("--id", action="append", default=[])
    args = parser.parse_args()
    base = args.service_url.rstrip("/")

    jobs = _call("GET", f"{base}/api/jobs?limit=2000")
    picked = [j for j in jobs if (args.id and j["id"] in args.id) or
              (not args.id and j.get("status") in OPEN and needs_resolve(j.get("job_url") or ""))]
    counts: Counter = Counter()
    for job in picked:
        try:
            out = _call("POST", f"{base}/api/jobs/{job['id']}/resolve-apply",
                        {"session": "resolve apply batch", "browser": args.browser})
        except Exception as error:  # one bad dossier never stops the batch
            out = {"status": "error", "reason": str(error)[:200]}
        key = (out.get("ats") or "other") if out.get("status") == "resolved" else out.get("status")
        counts[key] += 1
        line = out.get("url") if out.get("status") == "resolved" else out.get("reason", "")
        print(f"{out.get('status'):10} {(out.get('ats') or ''):10} {job['company'][:28]:28} | {job['role'][:40]:40} | {line}")
    print(json.dumps({"dossiers": len(picked), **counts}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
