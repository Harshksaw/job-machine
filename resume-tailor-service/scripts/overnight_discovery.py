#!/usr/bin/env python3
"""One overnight discovery pass, run on the VPS by cron (~/jm-overnight-discovery.sh) so the
queue keeps filling while the Mac sleeps. Nothing here applies or sends anything.

Each pass: trigger the remote_boards, ats_watchlist and auto_capture searches; kick the
reconciler so new dossiers get researched; queue an outreach research run (contacts, draft
LinkedIn notes and emails, all left for Harsh to approve) for each ready dossier that has
none yet; rebuild the apply sheets; print one log line with the counts.

    .venv/bin/python scripts/overnight_discovery.py [--sheets-out DIR]
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx

SERVICE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVICE))
from app import service_url  # noqa: E402

SEARCHES = ("remote_boards", "ats_watchlist", "auto_capture")


def _items(data, key: str) -> list[dict]:
    """The list in a response, or [] for an error body such as {"detail": ...}."""
    items = data.get(key, []) if isinstance(data, dict) else data
    return [x for x in items if isinstance(x, dict)] if isinstance(items, list) else []


def needs_outreach(ready: list[dict], runs: list[dict]) -> list[str]:
    """Ready dossier ids with no outreach run yet, in the order given."""
    seen = {r.get("job_id") for r in runs if r.get("pipeline") == "outreach"}
    return [j["id"] for j in ready if j["id"] not in seen]


def run_pass(http: httpx.Client) -> dict:
    out: dict = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    for name in SEARCHES:
        r = http.post("/api/pipeline/runs", json={"pipeline": name})
        out[name] = r.status_code
    rec = http.post("/api/pipeline/reconciler/run", json={"dry_run": False})
    out["reconciler_enqueued"] = [a.get("company") for a in (rec.json().get("actions") or [])] if rec.is_success else rec.status_code
    ready = _items(http.get("/api/jobs", params={"status": "ready", "limit": 2000}).json(), "jobs")
    runs = _items(http.get("/api/pipeline/runs", params={"pipeline": "outreach", "limit": 500}).json(), "runs")
    todo = needs_outreach(ready, runs)
    if todo:
        r = http.post("/api/pipeline/runs", json={"pipeline": "outreach", "job_ids": todo, "dry_run": False})
        out["outreach_queued"] = len(_items(r.json(), "queued")) if r.is_success else r.status_code
    else:
        out["outreach_queued"] = 0
    disc = _items(http.get("/api/jobs", params={"status": "discovered", "limit": 2000}).json(), "jobs")
    out["discovered"], out["ready"] = len(disc), len(ready)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sheets-out", default="")
    args = ap.parse_args(argv)
    # Writes need the dashboard header (AGENTS.md dossier API contract), reads do not.
    headers = {**service_url.api_headers({}), "X-Job-Machine": "dashboard"}
    with httpx.Client(base_url=service_url.api_url(), headers=headers, timeout=120) as http:
        out = run_pass(http)
    if args.sheets_out:
        res = subprocess.run([sys.executable, str(SERVICE / "scripts" / "apply_sheets.py"), "--out", args.sheets_out],
                             capture_output=True, text=True)
        out["sheets"] = (res.stdout.strip().splitlines() or [res.stderr.strip()[-200:]])[-1]
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
