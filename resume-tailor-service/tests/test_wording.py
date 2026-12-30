"""Tests for the wording feedback store, auto-capture hooks, synthesis, API, and MCP tools."""
import asyncio
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import job_store, jobs, mcp_server, people, people_store, wording
from app.mail import drafts as mail_drafts
from app.models import ApplicationAnswerInput, JobWorkspaceInput, PersonInput
from app.pipeline import api as pipeline_api

WRITE = {"X-Job-Machine": "dashboard"}


def _setup_stores(monkeypatch, tmp_path):
    monkeypatch.setattr(wording, "STORE_PATH", tmp_path / "wording.json")
    monkeypatch.setattr(wording, "_BACKEND_OVERRIDE", None)
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(people_store, "STORE_PATH", tmp_path / "people.json")
    monkeypatch.setattr(mail_drafts, "STORE_PATH", tmp_path / "mail_drafts.json")
    monkeypatch.setattr(mail_drafts, "_BACKEND_OVERRIDE", None)
    # Force JSON fallback even if DATABASE_URL happens to be set.
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL_UNPOOLED", raising=False)


def _client():
    app = FastAPI()
    app.include_router(jobs.router)
    app.include_router(people.router)
    app.include_router(pipeline_api.router)
    return TestClient(app)


def test_rules_edits_dedupe_and_prompt_block(monkeypatch, tmp_path):
    _setup_stores(monkeypatch, tmp_path)
    r1 = wording.add_rule("Keep notes short — plain tone.", scope="outreach")
    r2 = wording.add_rule("Keep notes short, plain tone.", scope="outreach")
    assert r1.id == r2.id
    assert "—" not in r1.rule

    wording.add_rule("Always lead with concrete impact.", scope="all")
    assert wording.record_edit("outreach", "Same text", "  Same   text ") is None
    e1 = wording.record_edit("outreach", "I am excited to reach out.", "Is Backend Engineer remote?", note="no filler")
    assert e1 is not None
    e2 = wording.record_edit("outreach", "I am excited to reach out.", "Is Backend Engineer remote?")
    assert e1.id == e2.id

    # Scope filtering
    outreach_block = wording.prompt_block("outreach")
    assert "Keep notes short" in outreach_block
    assert "Always lead with concrete impact." in outreach_block
    assert "Avoid:" in outreach_block and "no filler" in outreach_block

    cover_block = wording.prompt_block("cover_letter")
    assert "Always lead with concrete impact." in cover_block
    assert "Keep notes short" not in cover_block
    assert "Is Backend Engineer remote?" not in cover_block


def test_auto_capture_on_jobs_answers_people_and_mail_drafts(monkeypatch, tmp_path):
    _setup_stores(monkeypatch, tmp_path)
    client = _client()

    job = job_store.add_job(JobWorkspaceInput(company="Acme", role="Engineer", cover_letter="Old draft letter."))
    job = job_store.add_answer(job.id, ApplicationAnswerInput(question="Why Acme?", answer="Old answer."))
    aid = job.application_answers[0].id

    # Pipeline session must NOT trigger wording auto-capture.
    res = client.patch(f"/api/jobs/{job.id}?session=pipeline%20r1", json={"cover_letter": "Pipeline draft letter."})
    assert res.status_code == 200
    assert wording.list_entries(kind="edit") == []

    # User cover letter edit via PATCH IS captured.
    res = client.patch(f"/api/jobs/{job.id}?session=dashboard", json={"cover_letter": "Human edited letter."})
    assert res.status_code == 200
    edits = wording.list_entries(kind="edit", scope="cover_letter")
    assert len(edits) == 1
    assert edits[0].before == "Pipeline draft letter." and edits[0].after == "Human edited letter."

    # User answer edit via PUT IS captured with question note.
    res = client.put(
        f"/api/jobs/{job.id}/answers/{aid}?session=dashboard",
        json={"question": "Why Acme?", "answer": "Human edited answer."},
    )
    assert res.status_code == 200
    ans_edits = wording.list_entries(kind="edit", scope="answer")
    assert len(ans_edits) == 1 and "Why Acme?" in ans_edits[0].note

    # Outreach person message edit IS captured.
    person = people_store.add_person(PersonInput(name="Maya", company="Acme", status="queued", message="Old note."))
    res = client.put(
        f"/api/people/{person.id}",
        json={"name": "Maya", "company": "Acme", "status": "queued", "message": "New short note."},
    )
    assert res.status_code == 200
    assert len(wording.list_entries(kind="edit", scope="outreach")) == 1

    # Mail draft edit IS captured.
    draft = mail_drafts.add_draft(mail_drafts.DraftInput(to=["a@b.com"], subject="Old Subj", body="Old body."))
    res = client.put(
        f"/api/pipeline/mail/drafts/{draft.id}",
        headers=WRITE,
        json={"to": ["a@b.com"], "subject": "New Subj", "body": "New body."},
    )
    assert res.status_code == 200
    assert len(wording.list_entries(kind="edit", scope="email")) == 1


def test_synthesize_rules_creates_disabled_proposals(monkeypatch, tmp_path):
    _setup_stores(monkeypatch, tmp_path)
    wording.record_edit("outreach", "I just wanted to reach out about the role.", "Is Backend Engineer open to remote?")

    def fake_complete(_prompt: str) -> str:
        return json.dumps({
            "rules": [{"scope": "outreach", "rule": "Open straight with the role and remote question."}]
        })

    proposed = wording.synthesize_rules(complete=fake_complete)
    assert len(proposed) == 1
    assert proposed[0].enabled is False
    assert proposed[0].source == "synthesized"
    assert wording.list_entries(kind="edit")[0].synthesized is True
    assert wording.synthesize_rules(complete=fake_complete) == []


def test_wording_api_and_mcp_tools(monkeypatch, tmp_path):
    _setup_stores(monkeypatch, tmp_path)
    client = _client()

    r = client.post("/api/pipeline/wording/rules", headers=WRITE, json={"rule": "Stay plain.", "scope": "all"})
    assert r.status_code == 201
    rid = r.json()["id"]

    assert client.patch(f"/api/pipeline/wording/{rid}", headers=WRITE, json={"enabled": False}).json()["enabled"] is False
    assert len(client.get("/api/pipeline/wording").json()) == 1
    assert client.delete(f"/api/pipeline/wording/{rid}", headers=WRITE).status_code == 204
    assert client.get("/api/pipeline/wording").json() == []

    # MCP tools over TestClient
    server = mcp_server.build_server(mcp_server.Api(client=client))
    res = asyncio.run(server.call_tool("add_wording_feedback", {"rule": "No fluff.", "scope": "email"}))
    assert not res.is_error
    listed = asyncio.run(server.call_tool("list_wording_feedback", {"scope": "email"}))
    assert not listed.is_error
    assert "No fluff." in str(listed.content)
