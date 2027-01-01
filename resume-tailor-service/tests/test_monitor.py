"""Tests for unified Mission Control monitor, Mac heartbeat, API routes, and jm_top CLI."""
from __future__ import annotations

import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import job_store, wording
from app.mail import drafts as mail_drafts
from app.mail import send as mail_send
from app.mail import store as mail_store
from app.models import JobWorkspaceInput
from app.pipeline import api, config, monitor, quotas, reconciler, store, tasks


def _load_jm_top():
    path = Path(__file__).resolve().parents[1] / "scripts" / "jm_top.py"
    spec = importlib.util.spec_from_file_location("jm_top", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    monkeypatch.setattr(store, "_JSON_BACKENDS", {})
    monkeypatch.setattr(store, "_BACKEND_OVERRIDE", None)
    monkeypatch.setattr(mail_store, "DATA_DIR", tmp_path)
    monkeypatch.setattr(mail_store, "_JSON_BACKENDS", {})
    monkeypatch.setattr(mail_store, "_BACKEND_OVERRIDE", None)
    monkeypatch.setattr(mail_drafts, "STORE_PATH", tmp_path / "mail_drafts.json")
    monkeypatch.setattr(mail_drafts, "_BACKEND_OVERRIDE", None)
    monkeypatch.setattr(mail_send, "sent_log_file", lambda: tmp_path / "sent_mail.jsonl")
    monkeypatch.setattr(monitor, "DATA_DIR", tmp_path)
    monkeypatch.setattr(monitor, "_JSON_BACKENDS", {})
    monkeypatch.setattr(monitor, "_BACKEND_OVERRIDE", None)
    monitor.clear_cache()
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "_JSON_BACKENDS", {})
    monkeypatch.setattr(wording, "STORE_PATH", tmp_path / "wording_feedback.json")
    monkeypatch.setattr(wording, "_BACKEND_OVERRIDE", None)
    monkeypatch.setattr(reconciler, "DATA_DIR", tmp_path)
    monkeypatch.setattr(quotas, "DATA_DIR", tmp_path)
    monkeypatch.setattr(monitor.watcher.plan_limits, "headroom", lambda family, now=None: None)
    monkeypatch.setattr(monitor.watcher, "_workflow_summary", lambda: {"active": 0, "stalled": 0, "blocked": 0, "completed": 0})
    app = FastAPI()
    app.include_router(api.router)
    return TestClient(app), tmp_path


def test_heartbeat_missing_fresh_and_stale(env):
    _client, _tmp = env
    missing = monitor.get_heartbeat()
    assert missing["seen"] is False
    assert missing["stale"] is True
    assert missing["linkedin_breaker"] == "unknown"

    saved = monitor.record_heartbeat({
        "host": "harsh-mac",
        "cpu_pct": 22.5,
        "load_1m": 3.15,
        "ncpu": 14,
        "cpu_guard_paused": 0,
        "linkedin_breaker": "stopped",
        "linkedin_reason": "rate check",
        "last_step": "cycle complete",
        "scrape_last_ok": "2026-12-30T15:00:00",
    })
    assert saved["host"] == "harsh-mac"
    fresh = monitor.get_heartbeat()
    assert fresh["seen"] is True
    assert fresh["stale"] is False
    assert fresh["linkedin_breaker"] == "stopped"
    assert fresh["linkedin_reason"] == "rate check"
    assert fresh["cpu_pct"] == 22.5

    saved_dt = datetime.fromisoformat(saved["at"].replace("Z", "+00:00"))
    stale = monitor.get_heartbeat(now=(saved_dt + timedelta(seconds=monitor.MAC_STALE_SECONDS + 30)).timestamp())
    assert stale["seen"] is True
    assert stale["stale"] is True
    assert stale["age_seconds"] >= monitor.MAC_STALE_SECONDS + 30


def test_build_monitor_aggregates_queue_email_tasks_mac_and_alerts(env):
    _client, _tmp = env
    job = job_store.add_job(JobWorkspaceInput(company="Acme", role="Backend Engineer", status="ready", fit_score=8))

    # Running packet step
    run = store.create_run(job_id=job.id, pipeline="packet", order=["research", "kit"])
    started = (datetime.now(timezone.utc) - timedelta(seconds=45)).isoformat()
    with store._store(store.RUNS).transaction(store.RUNS) as tx:
        raw = tx.get(run.id)
        raw["status"] = "running"
        raw["steps"]["research"]["status"] = "running"
        raw["steps"]["research"]["adapter"] = "gemini_flash"
        raw["steps"]["research"]["started_at"] = started
        tx.put(raw)

    # Queued runs across tiers
    store.create_run(job_id=tasks.task_job_id(tasks.MAIL_SYNC), pipeline=tasks.MAIL_SYNC, order=["mail_fetch"])
    store.create_run(job_id="job-outreach-1", pipeline="outreach", order=["people"])

    # Draft + interview mail event
    mail_drafts.add_draft(mail_drafts.DraftInput(
        to=["hi@acme.com"], subject="Hello", body="Quick note.", note="Acme",
    ))
    mail_store.save_events([{
        "id": "msg-1",
        "status": "written",
        "outcome": "interview",
        "company": "Acme",
        "role": "Backend Engineer",
        "subject": "Interview invite",
        "date": datetime.now(timezone.utc).isoformat(),
        "dossier_id": job.id,
    }])

    # Mac heartbeat with LinkedIn stopped + paused worker
    monitor.record_heartbeat({
        "host": "harsh-mac",
        "cpu_pct": 67.0,
        "cpu_guard_paused": 2,
        "linkedin_breaker": "stopped",
        "linkedin_reason": "restriction active",
    })

    snap = monitor.build_monitor()
    assert snap["live"]["queued_total"] == 2
    assert snap["live"]["queued_by_pipeline"]["task"] == 1
    assert snap["live"]["queued_by_pipeline"]["outreach"] == 1
    assert len(snap["live"]["running"]) == 1
    assert snap["live"]["running"][0]["company"] == "Acme"
    assert snap["live"]["running"][0]["adapter"] == "gemini_flash"
    assert snap["live"]["running"][0]["elapsed_seconds"] >= 40

    assert snap["email"]["drafts"]["draft"] == 1
    assert snap["email"]["mail_sync"]["interviews"] == 1
    assert snap["email"]["mail_sync"]["waiting_on_harsh"] == 1

    codes = {a["code"] for a in snap["alerts"]}
    assert "mail_interview" in codes
    assert "linkedin_stopped" in codes
    assert "mac_hot_or_paused" in codes
    assert snap["alert_counts"]["critical"] >= 1
    assert snap["alert_counts"]["warn"] >= 2

    task_names = [row["name"] for row in snap["tasks"]]
    assert tasks.MAIL_SYNC in task_names
    assert tasks.REMOTE_BOARDS in task_names


def test_monitor_and_heartbeat_routes(env):
    client, _tmp = env
    denied = client.post("/api/pipeline/heartbeat", json={"host": "mac"})
    assert denied.status_code == 403

    ok = client.post(
        "/api/pipeline/heartbeat",
        headers={"X-Job-Machine": "dashboard"},
        json={"host": "mac-book", "cpu_pct": 18.0, "load_1m": 2.4, "ncpu": 14, "linkedin_breaker": "stopped"},
    )
    assert ok.status_code == 200
    assert ok.json()["host"] == "mac-book"

    resp = client.get("/api/pipeline/monitor")
    assert resp.status_code == 200
    data = resp.json()
    assert data["mac"]["seen"] is True
    assert data["mac"]["host"] == "mac-book"
    assert data["mac"]["linkedin_breaker"] == "stopped"


def test_jm_top_render_snapshot(env):
    _client, _tmp = env
    jm_top = _load_jm_top()
    monitor.record_heartbeat({
        "host": "harsh-mac",
        "cpu_pct": 25.0,
        "load_1m": 3.5,
        "ncpu": 14,
        "linkedin_breaker": "stopped",
        "linkedin_reason": "cooldown",
    })
    snap = monitor.build_monitor()
    rendered = jm_top.render_snapshot(snap, target="http://127.0.0.1:8420", width=100, color=False)
    assert "JOB MACHINE MONITOR" in rendered
    assert "harsh-mac" in rendered
    assert "stopped" in rendered
    assert "SCHEDULED TASKS" in rendered
    assert "ALERTS" in rendered
    assert "\u2014" not in rendered

    empty = jm_top.render_snapshot({}, target="http://127.0.0.1:8420", width=80, color=False)
    assert "JOB MACHINE MONITOR" in empty
    assert "all clear" in empty


def test_monitor_reads_quarantines_key(env, monkeypatch):
    _client, _tmp = env
    monkeypatch.setattr(reconciler, "status", lambda: {
        "enabled": True,
        "interval_seconds": 60,
        "last": None,
        "quarantines": [{"job_id": "j1", "reason": "test"}, {"job_id": "j2", "reason": "test"}],
    })
    snap = monitor.build_monitor()
    q_alert = next((a for a in snap["alerts"] if a["code"] == "quarantined"), None)
    assert q_alert is not None
    assert "2 quarantined dossiers" in q_alert["title"]


def test_monitor_cache_invalidates_on_heartbeat(env):
    _client, _tmp = env
    first = monitor.build_monitor()
    second = monitor.build_monitor()
    assert first is second

    monitor.record_heartbeat({"host": "fresh-mac", "cpu_pct": 12.0})
    third = monitor.build_monitor()
    assert third is not first
    assert third["mac"]["host"] == "fresh-mac"
