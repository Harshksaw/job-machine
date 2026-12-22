"""Workers tab: who is working, on what, at which step, and whether the log is still moving."""

from __future__ import annotations

import os
import re
import signal
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Header, HTTPException, Query

from app import agent_runs, workflows
from app.search import _require_dashboard

router = APIRouter()

LANE_DIR = agent_runs.REPO / "logs" / "cursor-queue"
OTHER_DIR = agent_runs.REPO / "logs"
LANES = ("apply", "outreach", "score")
QUIET_AFTER = 120  # seconds without log output before a worker shows as quiet
STALLED_AFTER = 600  # seconds without output before a worker shows as stalled
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_NAME = re.compile(r"^[A-Za-z0-9._-]+$")
_WORKFLOW_ID = re.compile(r"^[0-9a-f]{32}$")


def _state(running: bool, quiet: int | None) -> str:
    if not running:
        return "stopped"
    if quiet is None:
        return "working"
    if quiet >= STALLED_AFTER:
        return "stalled"
    return "quiet" if quiet >= QUIET_AFTER else "working"


def _age(path: Path) -> int:
    return max(0, int(time.time() - path.stat().st_mtime))


def tail(path: Path, lines: int) -> list[str]:
    with path.open("rb") as handle:
        handle.seek(0, 2)
        size = handle.tell()
        handle.seek(max(0, size - 64_000))
        text = handle.read().decode(errors="replace")
    rows = [_ANSI.sub("", row).rstrip() for row in text.splitlines()]
    return [row for row in rows if row][-lines:]


def _workflow_worker(run: dict) -> dict:
    stages = workflows.STAGES.get(run["goal"], [])
    log = agent_runs.LOG_DIR / run["log"] if run.get("log") else None
    quiet = _age(log) if log and log.is_file() else None
    events = run.get("events") or []
    return {
        "id": run["id"],
        "kind": "workflow",
        "name": f'{run["company"]} · {run["role"]}',
        "job_id": run["job_id"],
        "goal": run["goal"],
        "stage": run["stage"],
        "step": stages.index(run["stage"]) + 1 if run["stage"] in stages else 0,
        "steps": len(stages),
        "tool": run["tool"],
        "status": run["status"],
        "state": "queued" if run["status"] == "queued" else _state(run["status"] == "running", quiet),
        "detail": run.get("detail", ""),
        "started": events[0]["at"] if events else run["updated"],
        "updated": run["updated"],
        "quiet_seconds": quiet,
        "log": run.get("log") or "",
    }


def _lane(lane: str) -> dict:
    logs = sorted(LANE_DIR.glob(f"*-{lane}.log"), reverse=True)
    latest = logs[0] if logs else None
    lock = LANE_DIR / f"{lane}.lock"
    running = lock.exists()
    quiet = _age(latest) if latest else None
    last = tail(latest, 1) if latest else []
    started = None
    if running:
        try:
            started = datetime.fromisoformat(lock.read_text().strip()).isoformat()
        except ValueError:
            started = datetime.fromtimestamp(lock.stat().st_mtime, timezone.utc).isoformat()
    today = datetime.now(timezone.utc).strftime("%Y%m%d")
    return {
        "id": lane,
        "kind": "lane",
        "name": f"{lane} lane",
        "state": _state(running, quiet),
        "started": started,
        "quiet_seconds": quiet,
        "log": latest.name if latest else "",
        "log_size": latest.stat().st_size if latest else 0,
        "batches_today": sum(1 for p in logs if p.name.startswith(today)),
        "last_line": last[0][:300] if last else "",
    }


def _other_logs(limit: int = 6) -> list[dict]:
    files = sorted((p for p in OTHER_DIR.glob("*.log") if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)
    rows = []
    for path in files[:limit]:
        quiet = _age(path)
        rows.append({
            "id": path.name,
            "kind": "file",
            "name": path.stem,
            "state": "working" if quiet < QUIET_AFTER else "quiet" if quiet < 3600 else "stopped",
            "quiet_seconds": quiet,
            "log": path.name,
            "log_size": path.stat().st_size,
        })
    return rows


@router.get("/api/workers")
def list_workers() -> dict:
    runs = workflows.recent(limit=60)
    active = [_workflow_worker(r) for r in runs if r["status"] in workflows.ACTIVE]
    active.sort(key=lambda w: (w["status"] != "running", w["started"]))
    finished = [_workflow_worker(r) for r in runs if r["status"] in ("blocked", "completed")][:8]
    return {
        "slots": workflows.SLOTS,
        "workflows": active,
        "finished": finished,
        "lanes": [_lane(lane) for lane in LANES],
        "logs": _other_logs(),
        "now": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/api/workers/log")
def worker_log(kind: str = Query(pattern="^(workflow|lane|file)$"), name: str = Query(max_length=120),
               lines: int = Query(default=150, ge=10, le=500)) -> dict:
    if kind == "workflow":
        if not _WORKFLOW_ID.match(name):
            raise HTTPException(status_code=400, detail="invalid workflow id")
        path = workflows.ROOT / f"{name}.json"
        if not path.is_file():
            raise HTTPException(status_code=404, detail="unknown workflow")
        log = workflows.read(path).get("log")
        target = agent_runs.LOG_DIR / log if log else None
    else:
        if not _NAME.match(name):
            raise HTTPException(status_code=400, detail="invalid log name")
        target = (LANE_DIR if kind == "lane" else OTHER_DIR) / name
    if target is None or not target.is_file():
        return {"lines": [], "size": 0, "quiet_seconds": None}
    return {"lines": tail(target, lines), "size": target.stat().st_size, "quiet_seconds": _age(target)}


def _pids(*args: str) -> list[int]:
    out = subprocess.run(["pgrep", *args], capture_output=True, text=True).stdout
    return [int(p) for p in out.split()]


@router.post("/api/workers/{run_id}/stop")
def stop_worker(run_id: str, x_job_machine: str | None = Header(default=None)) -> dict:
    """Kill a workflow's supervisor and its agent, then mark it blocked so Retry stage works."""
    _require_dashboard(x_job_machine)
    if not _WORKFLOW_ID.match(run_id):
        raise HTTPException(status_code=400, detail="invalid workflow id")
    path = workflows.ROOT / f"{run_id}.json"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="unknown workflow")
    run = workflows.read(path)
    if run["status"] not in workflows.ACTIVE:
        raise HTTPException(status_code=409, detail="Only a queued or running workflow can be stopped")
    for supervisor in _pids("-f", f"app.workflows {run_id}$"):
        for child in _pids("-P", str(supervisor)):
            try:
                os.killpg(child, signal.SIGTERM)  # the agent runs in its own session
            except ProcessLookupError:
                pass
        try:
            os.kill(supervisor, signal.SIGTERM)
        except ProcessLookupError:
            pass
    workflows.save(run, "blocked", "Stopped from the Workers tab. Retry the stage to resume.")
    return run
