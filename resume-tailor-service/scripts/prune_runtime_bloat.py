#!/usr/bin/env python3
"""Safely prune old workflow files, agent logs, and session artifacts.

Defaults to --dry-run (pass --apply to delete). Never touches Postgres, jobs.json,
people.json, tailored resume outputs, ai-usage.json, dashboard.log, shared lock files
(enqueue.lock / gemini-turn.lock), active queued/running workflows, or the newest
mail-sync-* artifact directory.

    uv run python scripts/prune_runtime_bloat.py --days 7
    uv run python scripts/prune_runtime_bloat.py --days 7 --apply
"""
from __future__ import annotations

import argparse
import fcntl
import json
import re
import shutil
import time
from pathlib import Path

SERVICE = Path(__file__).resolve().parents[1]
REPO = SERVICE.parent
DEFAULT_WORKFLOWS = SERVICE / "data" / "workflows"
DEFAULT_AGENT_LOGS = REPO / "logs" / "agents"
DEFAULT_LANE_LOGS = REPO / "logs" / "cursor-queue"
DEFAULT_ARTIFACTS = REPO / "session-artifacts"

_ACTIVE_STATUSES = frozenset({"queued", "running"})
_WORKFLOW_LOCK_RE = re.compile(r"^[0-9a-f]{32}\.lock$")


def _is_flock_held(path: Path) -> bool:
    if not path.is_file():
        return False
    try:
        with path.open("a+") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(handle, fcntl.LOCK_UN)
        return False
    except BlockingIOError:
        return True
    except OSError:
        return True


def _dir_size(path: Path) -> int:
    total = 0
    if path.is_file():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    for item in path.rglob("*"):
        if item.is_file():
            try:
                total += item.stat().st_size
            except OSError:
                pass
    return total


def _newest_mtime(path: Path) -> float:
    newest = 0.0
    try:
        newest = max(newest, path.stat().st_mtime)
    except OSError:
        return newest
    if path.is_dir():
        for item in path.rglob("*"):
            try:
                newest = max(newest, item.stat().st_mtime)
            except OSError:
                pass
    return newest


def prune(
    *,
    workflows_dir: Path = DEFAULT_WORKFLOWS,
    agent_logs_dir: Path = DEFAULT_AGENT_LOGS,
    lane_logs_dir: Path = DEFAULT_LANE_LOGS,
    artifacts_dir: Path = DEFAULT_ARTIFACTS,
    days: float = 7.0,
    apply: bool = False,
    now: float | None = None,
) -> dict:
    ts = time.time() if now is None else now
    cutoff = ts - max(0.0, days) * 86400.0
    kept_logs: set[str] = set()
    kept_wf_ids: set[str] = set()

    remove_wf_files: list[Path] = []
    remove_agent_logs: list[Path] = []
    remove_lane_logs: list[Path] = []
    remove_artifacts: list[Path] = []

    # 1. Workflows (*.json + per-run 32-hex .lock files)
    if workflows_dir.is_dir():
        for jf in sorted(workflows_dir.glob("*.json")):
            stem = jf.stem
            lock_file = jf.with_suffix(".lock")
            try:
                mtime = jf.stat().st_mtime
            except OSError:
                continue
            keep = mtime >= cutoff
            log_name = ""
            try:
                data = json.loads(jf.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    log_name = str(data.get("log") or "")
                    if str(data.get("status") or "") in _ACTIVE_STATUSES:
                        keep = True
            except (OSError, ValueError):
                pass
            if _is_flock_held(lock_file):
                keep = True

            if keep:
                kept_wf_ids.add(stem)
                if log_name:
                    kept_logs.add(log_name)
            else:
                remove_wf_files.append(jf)
                if lock_file.is_file():
                    remove_wf_files.append(lock_file)

        for lf in sorted(workflows_dir.glob("*.lock")):
            if not _WORKFLOW_LOCK_RE.match(lf.name):
                continue
            if lf.stem in kept_wf_ids or lf.with_suffix(".json").is_file():
                continue
            try:
                if lf.stat().st_mtime >= cutoff:
                    continue
            except OSError:
                continue
            if not _is_flock_held(lf):
                remove_wf_files.append(lf)

    # 2. Agent & lane logs (never touch *.lock or logs/ai-usage.json / dashboard.log)
    if agent_logs_dir.is_dir():
        for lf in sorted(agent_logs_dir.glob("*.log")):
            if lf.name in kept_logs:
                continue
            try:
                if lf.stat().st_mtime < cutoff:
                    remove_agent_logs.append(lf)
            except OSError:
                pass

    if lane_logs_dir.is_dir():
        for lf in sorted(lane_logs_dir.glob("*.log")):
            try:
                if lf.stat().st_mtime < cutoff:
                    remove_lane_logs.append(lf)
            except OSError:
                pass

    # 3. Session artifacts (always keep newest mail-sync-* directory)
    if artifacts_dir.is_dir():
        mail_sync_dirs = sorted(
            (p for p in artifacts_dir.glob("mail-sync-*") if p.is_dir()),
            key=lambda p: (p.stat().st_mtime, p.name),
        )
        preserved_mail_sync = mail_sync_dirs[-1].name if mail_sync_dirs else None
        for entry in sorted(artifacts_dir.iterdir()):
            if preserved_mail_sync and entry.name == preserved_mail_sync:
                continue
            if _newest_mtime(entry) < cutoff:
                remove_artifacts.append(entry)

    all_targets = [*remove_wf_files, *remove_agent_logs, *remove_lane_logs, *remove_artifacts]
    bytes_freed = sum(_dir_size(p) for p in all_targets)

    if apply:
        for p in remove_wf_files + remove_agent_logs + remove_lane_logs:
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass
        for p in remove_artifacts:
            try:
                if p.is_dir():
                    shutil.rmtree(p)
                else:
                    p.unlink(missing_ok=True)
            except OSError:
                pass

    return {
        "apply": apply,
        "days": days,
        "workflow_files": len(remove_wf_files),
        "agent_logs": len(remove_agent_logs),
        "lane_logs": len(remove_lane_logs),
        "artifacts": len(remove_artifacts),
        "bytes_freed": bytes_freed,
        "mb_freed": round(bytes_freed / (1024 * 1024), 2),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--days", type=float, default=7.0, help="keep items newer than N days")
    parser.add_argument("--apply", action="store_true", help="delete files (default is dry-run)")
    args = parser.parse_args()
    report = prune(days=args.days, apply=args.apply)
    mode = "APPLIED" if args.apply else "DRY RUN"
    print(
        f"[{mode}] days={report['days']}: "
        f"workflows={report['workflow_files']} files, "
        f"agent_logs={report['agent_logs']}, "
        f"lane_logs={report['lane_logs']}, "
        f"artifacts={report['artifacts']}, "
        f"freed={report['mb_freed']:.2f} MB"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
