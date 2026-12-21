"""Tests for zero-spend provider quota ledger and router integration."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.pipeline import api as pipeline_api
from app.pipeline import quotas, router


def test_quota_rpm_rpd_monthly_and_cooldown(monkeypatch):
    monkeypatch.setenv("JM_QUOTA_GROQ_RPM", "10")  # 90% cap => 9
    monkeypatch.setenv("JM_QUOTA_OPENROUTER_FREE_RPD", "2")  # 90% => max(1, 1) => 1
    monkeypatch.setenv("JM_QUOTA_TAVILY_MONTHLY", "2")  # 90% => 1
    t = 1_700_000_000.0

    # RPM cap
    for _ in range(9):
        ok, _ = quotas.can_use("groq", now=t)
        assert ok
        quotas.record("groq", now=t)
    ok, reason = quotas.can_use("groq", now=t)
    assert not ok and "RPM cap" in reason
    # Window resets after 60s
    assert quotas.can_use("groq", now=t + 61)[0]

    # Daily cap
    quotas.record("openrouter_free", now=t)
    ok, reason = quotas.can_use("openrouter_free", now=t)
    assert not ok and "daily cap" in reason
    assert quotas.can_use("openrouter_free", now=t + 86400)[0]

    # Monthly cap
    quotas.record("tavily", now=t)
    ok, reason = quotas.can_use("tavily", now=t)
    assert not ok and "monthly cap" in reason

    # 429 cooldown
    quotas.mark_rate_limited("gemini", seconds=300, reason="HTTP 429", now=t)
    ok, reason = quotas.can_use("gemini", now=t + 10)
    assert not ok and "cooling down" in reason
    assert quotas.can_use("gemini", now=t + 301)[0]

    # Unlimited self-hosted provider
    for _ in range(50):
        quotas.record("crawl4ai", now=t)
    assert quotas.can_use("crawl4ai", now=t)[0]

    # Router integration: over quota (in the current day) => meter_over_budget returns True
    quotas.record("openrouter_free")
    assert router.meter_over_budget("openrouter_free") is True


def test_quotas_api_endpoint():
    app = FastAPI()
    app.include_router(pipeline_api.router)
    client = TestClient(app)
    res = client.get("/api/pipeline/quotas")
    assert res.status_code == 200
    body = res.json()
    assert "gemini" in body and "groq" in body and "crawl4ai" in body and "searxng" in body
    assert body["crawl4ai"]["unlimited"] is True
