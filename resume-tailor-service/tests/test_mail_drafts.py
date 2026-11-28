import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.mail import drafts, send
from app.pipeline import api

GUARD = {"X-Job-Machine": "dashboard"}
BODY = {"to": ["rec@example.com"], "subject": "AI Software Engineer, Harsh Saw",
        "body": "Hi,\n\n2K+ | learners on two apps\n30s to 1.5s | video seek time\n\nThanks",
        "links": [{"label": "GitHub", "url": "https://github.com/example"}],
        "attachments": []}


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(drafts, "STORE_PATH", tmp_path / "drafts.json")
    monkeypatch.setattr(drafts, "_BACKEND_OVERRIDE", None)
    monkeypatch.setattr(send, "DATA_DIR", tmp_path)
    monkeypatch.setenv("GMAIL_SENT_LOG", str(tmp_path / "sent.jsonl"))
    monkeypatch.delenv("GMAIL_ATTACH_DIRS", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    (tmp_path / "resume.pdf").write_bytes(b"%PDF-1.4 fake")
    (tmp_path / "notes.csv").write_text("x")
    calls = []

    def fake_post(self, path, payload):
        calls.append(payload)
        return {"id": "gm1"}

    monkeypatch.setattr(send.HttpPost, "__call__", fake_post)
    app = FastAPI()
    app.include_router(api.router)
    test_client = TestClient(app)
    test_client.sent = calls
    return test_client


def make(client, **extra):
    return client.post("/api/pipeline/mail/drafts", json={**BODY, **extra}, headers=GUARD).json()


def test_create_list_edit_delete(client):
    assert client.post("/api/pipeline/mail/drafts", json=BODY).status_code == 403
    draft = make(client, job_id="job1")
    assert draft["status"] == "draft" and draft["job_id"] == "job1"
    assert [d["id"] for d in client.get("/api/pipeline/mail/drafts").json()] == [draft["id"]]
    edited = client.put(f"/api/pipeline/mail/drafts/{draft['id']}", json={**BODY, "subject": "New subject"}, headers=GUARD)
    assert edited.json()["subject"] == "New subject"
    assert client.delete(f"/api/pipeline/mail/drafts/{draft['id']}", headers=GUARD).status_code == 204
    assert client.get("/api/pipeline/mail/drafts").json() == []
    assert client.delete("/api/pipeline/mail/drafts/nope", headers=GUARD).status_code == 404


def test_preview_returns_the_rendered_card_and_a_token(client):
    draft = make(client)
    preview = client.post(f"/api/pipeline/mail/drafts/{draft['id']}/preview", headers=GUARD).json()
    assert preview["sendable"] and len(preview["confirm_token"]) == 24
    assert "font-size:24px" in preview["html"] and "github.com/example" in preview["html"]
    assert client.sent == []  # a preview never sends


def test_preview_surfaces_house_style_errors_for_the_screen(client):
    draft = make(client, subject="Backend role — hello")
    response = client.post(f"/api/pipeline/mail/drafts/{draft['id']}/preview", headers=GUARD)
    assert response.status_code == 422 and "dash" in response.json()["detail"]


def test_send_needs_the_preview_token_then_marks_the_draft_sent(client):
    draft = make(client)
    url = f"/api/pipeline/mail/drafts/{draft['id']}"
    assert client.post(url + "/send", json={"confirm_token": "stale"}, headers=GUARD).status_code == 422
    assert client.sent == []
    token = client.post(url + "/preview", headers=GUARD).json()["confirm_token"]
    sent = client.post(url + "/send", json={"confirm_token": token}, headers=GUARD)
    assert sent.status_code == 200 and sent.json()["gmail_id"] == "gm1" and len(client.sent) == 1
    after = client.get("/api/pipeline/mail/drafts?status=sent").json()
    assert after[0]["status"] == "sent" and after[0]["gmail_id"] == "gm1" and after[0]["sent_at"]
    assert client.post(url + "/send", json={"confirm_token": token}, headers=GUARD).status_code == 409
    assert client.put(url, json=BODY, headers=GUARD).status_code == 409  # a sent draft is frozen
    assert len(client.sent) == 1


def test_editing_after_preview_makes_the_token_stale(client):
    draft = make(client)
    url = f"/api/pipeline/mail/drafts/{draft['id']}"
    token = client.post(url + "/preview", headers=GUARD).json()["confirm_token"]
    client.put(url, json={**BODY, "body": "A different body entirely."}, headers=GUARD)
    assert client.post(url + "/send", json={"confirm_token": token}, headers=GUARD).status_code == 422
    assert client.sent == []


def test_attachment_list_shows_documents_only(client):
    names = [a["name"] for a in client.get("/api/pipeline/mail/attachments").json()]
    assert names == ["resume.pdf"]


def test_unknown_draft_is_404(client):
    assert client.post("/api/pipeline/mail/drafts/nope/preview", headers=GUARD).status_code == 404
