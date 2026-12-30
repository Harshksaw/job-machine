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


def test_internal_callers_forward_bearer_token(monkeypatch):
    import importlib.util
    import io
    from pathlib import Path
    import httpx
    from app import mcp_server, workflows

    monkeypatch.setenv(auth.ENV_VAR, "shared-secret")

    # 1. mcp_server.Api
    seen_mcp = []

    def mcp_handler(req: httpx.Request):
        seen_mcp.append(req.headers.get("Authorization"))
        return httpx.Response(200, json={"ok": True})

    api = mcp_server.Api(client=httpx.Client(base_url="http://127.0.0.1:8420", transport=httpx.MockTransport(mcp_handler)))
    assert api.request("GET", "/api/jobs") == {"ok": True}
    assert seen_mcp == ["Bearer shared-secret"]

    # 2. workflows.worker_dossier (GET and POST /workflow-claim)
    seen_wf = []
    fake_job = {
        "id": "j1", "company": "Acme", "role": "SWE", "job_url": "https://example.com/1",
        "status": "ready", "activities": [], "revisions": [],
        "created_at": "2026-12-20T00:00:00Z", "updated_at": "2026-12-20T00:00:00Z",
    }

    class FakeResp:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return fake_job

    def fake_get(url, headers=None, timeout=30):
        seen_wf.append(("GET", (headers or {}).get("Authorization")))
        return FakeResp()

    def fake_post(url, headers=None, json=None, timeout=30):
        seen_wf.append(("POST", (headers or {}).get("Authorization")))
        return FakeResp()

    monkeypatch.setattr(httpx, "get", fake_get)
    monkeypatch.setattr(httpx, "post", fake_post)
    workflows.worker_dossier("j1")
    workflows.worker_dossier("j1", session="s1", filling=True)
    assert seen_wf == [("GET", "Bearer shared-secret"), ("POST", "Bearer shared-secret")]

    # 3. jm.call and cursor_queue._get / _send
    seen_urllib = []

    class FakeUrlResp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(req, timeout=30):
        seen_urllib.append(req.get_header("Authorization"))
        return FakeUrlResp(b"{}")

    scripts_dir = Path(__file__).resolve().parents[1] / "scripts"
    for name in ("jm", "cursor_queue"):
        spec = importlib.util.spec_from_file_location(f"test_{name}_mod", scripts_dir / f"{name}.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        monkeypatch.setattr(mod.urllib.request, "urlopen", fake_urlopen)
        if name == "jm":
            mod.call("/api/jobs")
        else:
            mod._get("/api/jobs")
            mod._send("POST", "/api/jobs", {"a": 1})

    assert seen_urllib == ["Bearer shared-secret", "Bearer shared-secret", "Bearer shared-secret"]


def test_trusted_network_skips_token(monkeypatch):
    monkeypatch.setenv("JOB_MACHINE_API_TOKEN", "s3cret")
    monkeypatch.setenv("JOB_MACHINE_TRUSTED_NETS", "100.64.0.0/10, fd7a:115c:a1e0::/48, junk")
    tailnet = TestClient(_app(), client=("100.72.86.58", 5000))
    assert tailnet.get("/api/jobs").status_code == 200
    v6 = TestClient(_app(), client=("fd7a:115c:a1e0::1", 5000))
    assert v6.get("/api/jobs").status_code == 200
    outside = TestClient(_app(), client=("8.8.8.8", 5000))
    assert outside.get("/api/jobs").status_code == 401
    spoof = outside.get("/api/jobs", headers={"X-Forwarded-For": "100.72.86.58"})
    assert spoof.status_code == 401
    assert outside.get("/api/jobs", headers={"Authorization": "Bearer s3cret"}).status_code == 200
