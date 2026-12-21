"""Tests for optional bearer-token authentication middleware."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import auth


def _app():
    app = FastAPI()
    app.middleware("http")(auth.bearer_auth_middleware)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/api/jobs")
    def jobs():
        return []

    @app.post("/tailor")
    def tailor():
        return {"ok": True}

    return app


def test_bearer_auth_is_noop_when_unset(monkeypatch):
    monkeypatch.delenv(auth.ENV_VAR, raising=False)
    client = TestClient(_app())
    assert client.get("/health").status_code == 200
    assert client.get("/api/jobs").status_code == 200
    assert client.post("/tailor").status_code == 200


def test_bearer_auth_enforced_when_configured(monkeypatch):
    monkeypatch.setenv(auth.ENV_VAR, "secret-token-123")
    client = TestClient(_app())
    assert client.get("/health").status_code == 200
    assert client.get("/api/jobs").status_code == 401
    assert client.post("/tailor").status_code == 401
    assert client.get("/api/jobs", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/api/jobs", headers={"Authorization": "Bearer secret-token-123"}).status_code == 200
    assert client.post("/tailor", headers={"Authorization": "Bearer secret-token-123"}).status_code == 200
