"""Tests for the unified Watcher supervisor, dynamic pacing, and transient failure deferral."""
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import job_store, plan_limits, wording, workflows
from app.models import JobActivity, JobWorkspaceInput
from app.pipeline import api as pipeline_api
from app.pipeline import config, quotas, reconciler, router, store, watcher
from app.pipeline.config import AdapterSpec, PipelineConfig
from app.pipeline.models import Attempt, Run, StepState


def _setup(monkeypatch, tmp_path):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(wording, "STORE_PATH", tmp_path / "wording.json")
    monkeypatch.setattr(wording, "_BACKEND_OVERRIDE", None)
    monkeypatch.setattr(reconciler, "DATA_DIR", tmp_path)
    monkeypatch.setattr(quotas, "DATA_DIR", tmp_path)
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    monkeypatch.setattr(store, "_BACKEND_OVERRIDE", None)
    monkeypatch.setattr(workflows, "recent", lambda: [])
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL_UNPOOLED", raising=False)


def test_classify_failure_transient_vs_deterministic():
    r_transient = Run(
        id="r1", job_id="j1", pipeline="packet", status="failed",
        order=["fit_score"], steps={"fit_score": StepState(status="failed", error="HTTP 429 rate limit")},
        terminal_reason="fit_score: HTTP 429 rate limit", created_at="t", updated_at="t",
    )
    assert watcher.classify_failure(r_transient) == "transient"

    r_att = Run(
        id="r2", job_id="j1", pipeline="packet", status="failed",
        order=["fit_score"], steps={"fit_score": StepState(status="failed", error="every adapter failed")},
        terminal_reason="failed", created_at="t", updated_at="t",
    )
    att = Attempt(
        id="a1", run_id="r2", job_id="j1", step="fit_score", adapter="g",
        started_at="2026-12-01T00:00:00+00:00", duration_ms=100, outcome="unavailable", error="503",
    )
    assert watcher.classify_failure(r_att, [att]) == "transient"

    r_det = Run(
        id="r3", job_id="j1", pipeline="packet", status="failed",
        order=["kit"], steps={"kit": StepState(status="failed", error="JD under 80 chars")},
        terminal_reason="kit: JD under 80 chars", created_at="t", updated_at="t",
    )
    assert watcher.classify_failure(r_det) == "deterministic"

    r_limit = Run(
        id="r4", job_id="j1", pipeline="outreach", status="failed",
        order=["people"], steps={"people": StepState(status="failed", error="exit 1: limit · resets 10:20pm (UTC)")},
        terminal_reason="people: every adapter failed; last: claude_web_b: invalid_output exit 1: limit · resets 10:20pm (UTC)",
        created_at="t", updated_at="t",
    )
    assert watcher.classify_failure(r_limit) == "transient"

    r_claim = Run(
        id="r5", job_id="j1", pipeline="packet", status="failed",
        order=["claim"], steps={"claim": StepState(status="failed", error="claimed by another session: Claimed by pipeline abc")},
        terminal_reason="claim: claimed by another session: Claimed by pipeline abc",
        created_at="t", updated_at="t",
    )
    assert watcher.classify_failure(r_claim) == "transient"


def test_recommended_workers_pacing_and_harvest_boost(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k1")
    cfg = PipelineConfig(
        workers=4,
        adapters={
            "gemini_lite": AdapterSpec(
                type="api", provider="gemini", model="gemini-3.5-flash-lite",
                key_env="GEMINI_API_KEY", family="gemini", capabilities=["cheap"],
            )
        },
    )
    health = router.Health(blocked_families=lambda: set())

    # Full headroom -> full speed.
    q_full = {"gemini:gemini-3.5-flash-lite": {"allowed": True, "unlimited": False, "headroom_pct": 90.0}}
    assert watcher.recommended_workers(cfg, health=health, quotas_snap=q_full)["recommended"] == 4

    # Low headroom -> halved to preserve quota.
    q_low = {"gemini:gemini-3.5-flash-lite": {"allowed": True, "unlimited": False, "headroom_pct": 10.0}}
    low_rec = watcher.recommended_workers(cfg, health=health, quotas_snap=q_low)
    assert low_rec["recommended"] == 2 and "preserve" in low_rec["reason"]

    # All cooling -> 0 workers.
    q_cool = {"gemini:gemini-3.5-flash-lite": {"allowed": False, "unlimited": False, "cooldown_seconds": 120}}
    assert watcher.recommended_workers(cfg, health=health, quotas_snap=q_cool)["recommended"] == 0

    # Plan limits harvest_boost triggers when < 60% used and resetting soon.
    now = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)
    snap = {
        "updated_at": now.isoformat(),
        "five_hour": {"used_pct": 30.0, "resets_at": (now + timedelta(minutes=45)).isoformat()},
    }
    hr = plan_limits.headroom("claude", snap, now=now)
    assert hr is not None and hr["harvest_boost"] is True and hr["remaining_pct"] == 70.0


def test_stuck_applying_detection():
    now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
    old = job_store.JobWorkspace(
        id="j1", company="OldCo", role="Eng", status="applying",
        created_at=(now - timedelta(hours=40)).isoformat(),
        updated_at=(now - timedelta(hours=36)).isoformat(),
        activities=[JobActivity(id="a1", kind="note", title="Handoff", detail="Ego Lite spaceId: 42", created_at=now.isoformat())],
    )
    fresh = job_store.JobWorkspace(
        id="j2", company="FreshCo", role="Eng", status="applying",
        created_at=(now - timedelta(hours=2)).isoformat(),
        updated_at=(now - timedelta(hours=2)).isoformat(),
    )
    stuck = watcher.stuck_applying([old, fresh], stale_hours=24.0, now=now)
    assert len(stuck) == 1 and stuck[0]["job_id"] == "j1" and stuck[0]["space_id"] == 42


def test_reconciler_defers_transient_without_quarantine(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    monkeypatch.setenv("GEMINI_API_KEY", "k1")
    job = job_store.add_job(JobWorkspaceInput(company="Acme", role="Backend Engineer", status="discovered", fit_score=8))
    run = store.create_run(job.id, "packet", ["claim", "fit_score"])
    store.update_step(run.id, "claim", status="done")
    store.update_step(run.id, "fit_score", status="failed", error="HTTP 429 rate limit")
    store.finish_run(run.id, "failed", "fit_score: HTTP 429 rate limit")

    # Mark the only Gemini model cooling down so transient failure MUST defer (not retry/quarantine).
    cfg = PipelineConfig(
        workers=2,
        adapters={
            "gemini_lite": AdapterSpec(
                type="api", provider="gemini", model="gemini-3.5-flash-lite",
                key_env="GEMINI_API_KEY", family="gemini", capabilities=["cheap", "reason"],
            )
        },
    )
    monkeypatch.setattr(config, "load_config", lambda: cfg)
    quotas.mark_rate_limited("gemini:gemini-3.5-flash-lite", seconds=600, reason="HTTP 429")

    report = reconciler.reconcile_once(auto_refill=False, max_retries=1)
    kinds = [a["kind"] for a in report["actions"]]
    assert "defer_transient" in kinds
    assert reconciler.is_quarantined(job.id) is None
    assert report["quarantined_count"] == 0


def test_watcher_api_endpoint(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    app = FastAPI()
    app.include_router(pipeline_api.router)
    client = TestClient(app)

    res = client.get("/api/pipeline/watcher")
    assert res.status_code == 200
    body = res.json()
    for key in ("pacing", "quotas", "plan_limits", "pipelines", "workflows", "stuck_applying", "wording"):
        assert key in body
