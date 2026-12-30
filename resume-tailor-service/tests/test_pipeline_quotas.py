"""Tests for zero-spend provider quota ledger and router integration."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.pipeline import api as pipeline_api
from app.pipeline import quotas, router


def test_quota_rpm_rpd_monthly_and_cooldown(monkeypatch):
    monkeypatch.setenv("JM_QUOTA_GEMINI_RPM", "10")  # 90% cap => 9
    monkeypatch.setenv("JM_QUOTA_JINA_RPD", "2")  # 90% => max(1, 1) => 1
    monkeypatch.setenv("JM_QUOTA_SEARXNG_MONTHLY", "2")  # 90% => 1
    t = 1_700_000_000.0

    # RPM cap
    for _ in range(9):
        ok, _ = quotas.can_use("gemini", now=t)
        assert ok
        quotas.record("gemini", now=t)
    ok, reason = quotas.can_use("gemini", now=t)
    assert not ok and "RPM cap" in reason
    # Window resets after 60s
    assert quotas.can_use("gemini", now=t + 61)[0]

    # Daily cap
    quotas.record("jina", now=t)
    ok, reason = quotas.can_use("jina", now=t)
    assert not ok and "daily cap" in reason
    assert quotas.can_use("jina", now=t + 86400)[0]

    # Monthly cap
    quotas.record("searxng", now=t)
    ok, reason = quotas.can_use("searxng", now=t)
    assert not ok and "monthly cap" in reason

    # 429 cooldown
    quotas.mark_rate_limited("github", seconds=300, reason="HTTP 429", now=t)
    ok, reason = quotas.can_use("github", now=t + 10)
    assert not ok and "cooling down" in reason
    assert quotas.can_use("github", now=t + 301)[0]

    # Unlimited self-hosted provider
    for _ in range(50):
        quotas.record("crawl4ai", now=t)
    assert quotas.can_use("crawl4ai", now=t)[0]

    # Router integration: over quota (in the current day) => meter_over_budget returns True
    quotas.record("jina")
    assert router.meter_over_budget("jina") is True


def test_quotas_api_endpoint():
    app = FastAPI()
    app.include_router(pipeline_api.router)
    client = TestClient(app)
    res = client.get("/api/pipeline/quotas")
    assert res.status_code == 200
    body = res.json()
    assert "gemini" in body and "groq" not in body and "crawl4ai" in body and "searxng" in body
    assert body["crawl4ai"]["unlimited"] is True


def test_gemini_default_quota_scales_with_configured_key_pool(monkeypatch):
    for name in ("JM_QUOTA_GEMINI_RPM", "JM_QUOTA_GEMINI_RPD", "GEMINI_API_KEYS",
                 *(f"GEMINI_API_KEY_{n}" for n in range(2, 10))):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "k1")
    monkeypatch.setenv("GEMINI_API_KEY_2", "k2")
    snap = quotas.snapshot()
    assert snap["gemini"]["rpm_limit"] == 20
    assert snap["gemini"]["day_limit"] == 1600


def test_per_model_gemini_buckets_and_token_accounting(monkeypatch):
    monkeypatch.setattr(quotas, "DATA_DIR", quotas.DATA_DIR)
    t = 1_700_000_000.0
    b_lite = quotas.bucket_for("gemini", "gemini-3.5-flash-lite")
    b_flash = quotas.bucket_for("gemini", "google:gemini-3.5-flash")
    assert b_lite == "gemini:gemini-3.5-flash-lite"
    assert b_flash == "gemini:gemini-3.5-flash"
    assert quotas.bucket_for("anthropic", "claude-haiku-4-5") == "anthropic"

    # Rate-limiting flash does NOT block flash-lite.
    quotas.mark_rate_limited(b_flash, seconds=300, reason="HTTP 429", now=t)
    assert not quotas.can_use(b_flash, now=t + 5)[0]
    assert quotas.can_use(b_lite, now=t + 5)[0]
    assert quotas.headroom(b_flash, now=t + 5) == 0.0

    # Token accounting accumulates per day and shows up in snapshot.
    quotas.record(b_lite, now=t, tokens_in=120, tokens_out=45)
    quotas.record(b_lite, now=t, tokens_in=80, tokens_out=15)
    snap = quotas.snapshot(now=t)
    assert snap[b_lite]["day_tokens_in"] == 200
    assert snap[b_lite]["day_tokens_out"] == 60
    assert 0.0 < snap[b_lite]["headroom_pct"] <= 100.0
    # Next UTC day resets token counters.
    snap_next = quotas.snapshot(now=t + 86400)
    assert snap_next[b_lite]["day_tokens_in"] == 0
    assert snap_next[b_lite]["day_tokens_out"] == 0
