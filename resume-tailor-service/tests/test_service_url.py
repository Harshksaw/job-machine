"""Tests for centralized service URL lookup."""
from app import service_url


def test_api_url_precedence_and_trimming(monkeypatch):
    monkeypatch.delenv("JOB_MACHINE_API", raising=False)
    monkeypatch.delenv("RESUME_TAILOR_URL", raising=False)
    assert service_url.api_url() == "http://127.0.0.1:8420"

    monkeypatch.setenv("RESUME_TAILOR_URL", "http://legacy-host:9000/")
    assert service_url.api_url() == "http://legacy-host:9000"

    monkeypatch.setenv("JOB_MACHINE_API", "  https://vps.ts.net:8420/// ")
    assert service_url.api_url() == "https://vps.ts.net:8420"


def test_apply_api_url_replaces_default_only_when_overridden(monkeypatch):
    sample = "GET http://127.0.0.1:8420/api/jobs/abc"
    monkeypatch.delenv("JOB_MACHINE_API", raising=False)
    monkeypatch.delenv("RESUME_TAILOR_URL", raising=False)
    assert service_url.apply_api_url(sample) == sample

    monkeypatch.setenv("JOB_MACHINE_API", "http://100.64.0.10:8420/")
    assert service_url.apply_api_url(sample) == "GET http://100.64.0.10:8420/api/jobs/abc"
