"""Tests for scripts/prune_runtime_bloat.py and workflows.recent(limit=...)."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path

from app import job_store, workflows
from app.models import JobWorkspaceInput

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "prune_runtime_bloat.py"
spec = importlib.util.spec_from_file_location("prune_runtime_bloat", SCRIPT)
pruner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pruner)


def _touch(path: Path, content: str, mtime: float) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    os.utime(path, (mtime, mtime))
    return path


def test_prune_dry_run_and_apply_preserve_active_locks_and_newest_mail_sync(tmp_path):
    now = 2_000_000_000.0
    old = now - 14 * 86400
    fresh = now - 2 * 86400

    wf_dir = tmp_path / "workflows"
    ag_dir = tmp_path / "agents"
    ln_dir = tmp_path / "lanes"
    ar_dir = tmp_path / "artifacts"

    old_done_id = "1" * 32
    old_running_id = "2" * 32
    fresh_done_id = "3" * 32
    orphan_id = "4" * 32

    old_done = _touch(wf_dir / f"{old_done_id}.json", json.dumps({"id": old_done_id, "status": "completed", "log": "old.log"}), old)
    old_done_lock = _touch(wf_dir / f"{old_done_id}.lock", "", old)
    old_running = _touch(wf_dir / f"{old_running_id}.json", json.dumps({"id": old_running_id, "status": "running", "log": "run.log"}), old)
    fresh_done = _touch(wf_dir / f"{fresh_done_id}.json", json.dumps({"id": fresh_done_id, "status": "blocked", "log": "fresh.log"}), fresh)
    orphan_lock = _touch(wf_dir / f"{orphan_id}.lock", "", old)
    enqueue_lock = _touch(wf_dir / "enqueue.lock", "", old)
    gemini_lock = _touch(wf_dir / "gemini-turn.lock", "", old)

    old_log = _touch(ag_dir / "old.log", "old log bytes", old)
    run_log = _touch(ag_dir / "run.log", "active log bytes", old)
    fresh_log = _touch(ag_dir / "fresh.log", "fresh log bytes", fresh)

    old_lane_log = _touch(ln_dir / "old-apply.log", "old lane", old)
    lane_lock = _touch(ln_dir / "apply.lock", "", old)

    old_mail = ar_dir / "mail-sync-2026-01-01"
    _touch(old_mail / "events.json", "[]", old - 86400)
    os.utime(old_mail, (old - 86400, old - 86400))

    newest_mail = ar_dir / "mail-sync-2026-01-02"
    _touch(newest_mail / "events.json", "[]", old)
    os.utime(newest_mail, (old, old))

    old_snap = ar_dir / "old-screenshots"
    _touch(old_snap / "snap.png", "binarydata", old)
    os.utime(old_snap, (old, old))

    fresh_snap = ar_dir / "fresh-screenshots"
    _touch(fresh_snap / "snap.png", "binarydata", fresh)

    # Dry run deletes nothing
    dry = pruner.prune(
        workflows_dir=wf_dir, agent_logs_dir=ag_dir, lane_logs_dir=ln_dir, artifacts_dir=ar_dir,
        days=7, apply=False, now=now,
    )
    assert dry["workflow_files"] == 3  # old_done.json, old_done.lock, orphan.lock
    assert dry["agent_logs"] == 1
    assert dry["lane_logs"] == 1
    assert dry["artifacts"] == 2  # old_mail, old_snap (newest_mail preserved!)
    assert dry["bytes_freed"] > 0
    assert old_done.exists() and old_log.exists() and old_snap.exists()

    # Apply deletes only expired inactive items
    pruner.prune(
        workflows_dir=wf_dir, agent_logs_dir=ag_dir, lane_logs_dir=ln_dir, artifacts_dir=ar_dir,
        days=7, apply=True, now=now,
    )
    assert not old_done.exists() and not old_done_lock.exists() and not orphan_lock.exists()
    assert not old_log.exists() and not old_lane_log.exists()
    assert not old_mail.exists() and not old_snap.exists()

    assert old_running.exists() and run_log.exists()
    assert fresh_done.exists() and fresh_log.exists() and fresh_snap.exists()
    assert enqueue_lock.exists() and gemini_lock.exists() and lane_lock.exists()
    assert newest_mail.exists()


def test_workflows_recent_limit_and_retry_finds_older_blocked_run(monkeypatch, tmp_path):
    monkeypatch.setattr(workflows, "ROOT", tmp_path / "workflows")
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    job = job_store.add_job(JobWorkspaceInput(company="Acme", role="SWE", job_url="https://example.com/1"))

    workflows.ROOT.mkdir(parents=True, exist_ok=True)
    ids = []
    for idx in range(4):
        rid = f"{idx}" * 32
        ids.append(rid)
        mtime = 1_700_000_000.0 + idx * 100
        _touch(
            workflows.ROOT / f"{rid}.json",
            json.dumps({
                "id": rid, "job_id": job.id, "company": "Acme", "role": "SWE",
                "goal": "research", "stage": "research-job", "tool": "gemini",
                "status": "blocked", "detail": "stopped", "updated": "2026-12-01T00:00:00+00:00",
                "events": [],
            }),
            mtime,
        )

    limited = workflows.recent(limit=2)
    assert [r["id"] for r in limited] == [ids[3], ids[2]]
    assert len(workflows.recent(limit=None)) == 4
