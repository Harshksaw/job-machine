#!/usr/bin/env python3
"""SessionStart hook: a one line status banner for Harsh, and a short cheat sheet for Claude.

Prints the JSON a Claude Code hook may return: `systemMessage` is shown to the user at the top of
the session, `additionalContext` goes to Claude. Standard library only, short timeouts, and it never
fails: if the service is down the banner says so instead of raising.
"""
from __future__ import annotations

import json
import os
import urllib.request
from datetime import datetime, timezone

API = (os.environ.get("JOB_MACHINE_API") or os.environ.get("RESUME_TAILOR_URL") or "http://127.0.0.1:8420").strip().rstrip("/")

CHEAT_SHEET = """Job Machine commands (full page: docs/HANDBOOK.md, run /jm-help to show it):
/jm-brainstorm plan only | /jm-research | /jm-apply | /jm-outreach | /jm-status | /jm-health | /jm-logs | /jm-help
Variables: n= tier= min_fit= exclude=cursor,gemini only=opencode dry=1
Read AGENTS.md first. One session per dossier. Never re-send an application. Submit is gated, outreach is draft only."""


def get(path: str):
    headers = {}
    token = os.environ.get("JOB_MACHINE_API_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(API + path, headers=headers)
    with urllib.request.urlopen(req, timeout=2.5) as response:
        return json.load(response)


def minutes(iso: str | None, now: datetime) -> int:
    return int((now - datetime.fromisoformat(iso)).total_seconds() // 60) if iso else 0


def banner() -> str:
    try:
        runs = get("/api/workflows")
        jobs = get("/api/jobs")
        stats = get("/api/system/stats")
    except Exception:  # noqa: BLE001 - a banner must never break the session
        return f"Job Machine: dashboard is not answering on {API}. Run /jm-health to see why."
    now = datetime.now(timezone.utc)
    running = sum(run["status"] == "running" for run in runs)
    queued = sum(run["status"] == "queued" for run in runs)
    needs = sum(run["status"] == "blocked" for run in runs)
    needs += sum(
        run["status"] == "running" and (minutes(run["events"][0]["at"], now) >= 25 or (run.get("quiet_minutes") or 0) >= 10)
        for run in runs
    )
    stale = sum(job["status"] == "applying" and minutes(job.get("updated_at"), now) >= 24 * 60 for job in jobs)
    parts = [f"Job Machine: {running} running, {queued} queued"]
    parts.append(f"{needs} runs need action" if needs else "no runs stuck")
    if stale:
        parts.append(f"{stale} applications stalled over 24h")
    down = [
        f"{agent['tool']} {agent['label'].lower()}"
        for agent in (stats.get("ai_usage") or {}).get("agents", [])
        if agent["status"] == "blocked"
    ]
    if down:
        parts.append("agents down: " + ", ".join(down))
    return " | ".join(parts) + ". Type /jm-help for the handbook, /jm-status for detail."


def main() -> None:
    print(json.dumps({
        "systemMessage": banner(),
        "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": CHEAT_SHEET},
    }))


if __name__ == "__main__":
    main()
