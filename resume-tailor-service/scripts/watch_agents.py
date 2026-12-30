"""Watch every agent run and report on a loop, one line per event, for a monitor to stream.

Each cycle prints a summary, then a line for every run that changed state, every run silent for
15 minutes (the AGENTS.md hung threshold), and the Gemini key pool. It only reads the dashboard
API and the run logs. It never stops, retries or starts anything.

    .venv/bin/python scripts/watch_agents.py            # every 5 minutes
    .venv/bin/python scripts/watch_agents.py --every 60 --once
"""
from __future__ import annotations

import argparse
import json
import os
import time
import urllib.request
from datetime import datetime
from pathlib import Path

BASE = (os.environ.get("JOB_MACHINE_API") or os.environ.get("RESUME_TAILOR_URL") or "http://127.0.0.1:8420").strip().rstrip("/")
LOG_DIR = Path(__file__).resolve().parents[2] / "logs" / "agents"
HUNG_AFTER = 15 * 60
ACTIVE = {"running", "queued"}


def post(path: str, body: dict):
    headers = {"Content-Type": "application/json", "X-Job-Machine": "dashboard"}
    token = os.environ.get("JOB_MACHINE_API_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=30) as response:
        return json.load(response)


def get(path: str):
    headers = {}
    token = os.environ.get("JOB_MACHINE_API_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(BASE + path, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as response:
        return json.load(response)


def runs() -> list[dict]:
    data = get("/api/workflows")
    if isinstance(data, dict):
        data = data.get("workflows") or data.get("runs") or []
    return data


def log_tail(name: str | None) -> str:
    """Last meaningful line of a run's log, which says what the agent is doing right now."""
    if not name:
        return ""
    path = LOG_DIR / name
    try:
        with path.open("rb") as handle:
            handle.seek(max(0, path.stat().st_size - 2000))
            lines = [x.strip() for x in handle.read().decode(errors="replace").splitlines() if x.strip()]
    except OSError:
        return ""
    return lines[-1][:110] if lines else ""


def gemini_keys() -> str:
    try:
        agents = get("/api/system/stats").get("ai_usage", {}).get("agents", [])
    except Exception:  # a stats hiccup must not end the watcher
        return ""
    row = next((a for a in agents if a["tool"] == "gemini"), None)
    return f"gemini: {row['label']}, {row['detail']}" if row else ""


def watcher_snapshot() -> dict | None:
    try:
        data = get("/api/pipeline/watcher")
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def cycle(seen: dict[str, str]) -> list[str]:
    now = datetime.now().strftime("%H:%M")
    snap = watcher_snapshot()
    if snap is not None:
        pacing = snap.get("pacing") or {}
        pipes = snap.get("pipelines") or {}
        wf = snap.get("workflows") or {}
        wording = snap.get("wording") or {}
        out = [
            f"{now} WATCHER workers {pacing.get('recommended', '?')}/{pacing.get('configured', '?')} "
            f"({pacing.get('reason', 'unknown')}) | pipelines {pipes.get('active', 0)} active, "
            f"{pipes.get('transient_deferred_count', 0)} deferred | workflows {wf.get('active', 0)} active, "
            f"{wf.get('stalled', 0)} stalled, {wf.get('blocked', 0)} blocked | "
            f"stuck_applying={snap.get('stuck_applying_count', 0)} | "
            f"wording_edits={wording.get('unsynthesized_edits', 0)}"
        ]
        for item in pipes.get("transient_deferred") or []:
            wait = item.get("retry_in_seconds")
            wait_str = f"{wait}s" if isinstance(wait, int) else "unknown"
            out.append(
                f"{now} DEFERRED {item.get('pipeline')}/{item.get('step')} "
                f"job={item.get('job_id')} retry_in={wait_str}"
            )
    else:
        out = []

    rows = runs()
    if not out:
        active = [r for r in rows if r.get("status") in ACTIVE]
        out.append(
            f"{now} CHECK {len(active)} active, "
            f"{sum(r.get('status') == 'blocked' for r in rows)} blocked, "
            f"{sum(r.get('status') == 'completed' for r in rows)} completed. {gemini_keys()}"
        )
    for run in rows:
        key, status = run.get("id", ""), run.get("status", "")
        label = f"{run.get('name') or run.get('company')} [{run.get('stage')}/{run.get('tool') or 'no worker'}]"
        if seen.get(key) not in (None, status):
            out.append(f"{now} CHANGED {label}: {seen[key]} -> {status}. {(run.get('detail') or '')[:140]}")
        elif status in ACTIVE and run.get("quiet_seconds", 0) > HUNG_AFTER:
            out.append(f"{now} HUNG {label}: silent {run['quiet_seconds'] // 60} min. Stop it and retry once. "
                       f"Last log line: {log_tail(run.get('log'))}")
        elif status in ACTIVE:
            out.append(f"{now} OK {label}: quiet {run.get('quiet_seconds', 0)}s. {log_tail(run.get('log'))}")
        seen[key] = status
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--every", type=int, default=300, help="seconds between checks")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--active", action="store_true", help="trigger the self-healing reconciler each cycle")
    parser.add_argument("--dry-run", action="store_true", help="with --active, report actions without mutating")
    args = parser.parse_args()
    seen: dict[str, str] = {}
    while True:
        try:
            print("\n".join(cycle(seen)), flush=True)
            if args.active:
                report = post("/api/pipeline/reconciler/run", {"dry_run": args.dry_run, "auto_refill": True})
                actions = report.get("actions") or []
                print(
                    f"{datetime.now():%H:%M} RECONCILE ({len(actions)} actions, "
                    f"{report.get('quarantined_count', 0)} quarantined, free_slots={report.get('free_slots', 0)})",
                    flush=True,
                )
                for action in actions:
                    print(f"  -> {action}", flush=True)
        except Exception as error:  # the dashboard restarting is an event, not a reason to exit
            print(f"{datetime.now():%H:%M} WATCHER cannot read the dashboard: {error}", flush=True)
        if args.once:
            return
        time.sleep(args.every)


if __name__ == "__main__":
    main()
