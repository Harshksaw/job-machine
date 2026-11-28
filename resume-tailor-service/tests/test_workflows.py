import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import workflows as wf, job_store
from app.main import app
from app.models import JobActivityInput, JobWorkspaceInput


@pytest.fixture(autouse=True)
def local_service(monkeypatch):
    client = TestClient(app)
    monkeypatch.setattr(wf.httpx, "post", client.post)
    monkeypatch.setattr(wf.httpx, "get", client.get)


def test_durable_assignment_fallback_and_handoff(tmp_path, monkeypatch):
    monkeypatch.setattr(wf, "ROOT", tmp_path / "runs")
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(wf.subprocess, "Popen", lambda *args, **kwargs: None)
    monkeypatch.setattr(wf, "route", lambda: ["cursor", "opencode"])
    job = job_store.add_job(JobWorkspaceInput(company="Example", role="Engineer", fit_score=8,
                                              research_brief="Verified research"))
    client = TestClient(app)
    request = {"job_id": job.id, "goal": "prepare"}
    assert client.post("/api/workflows", json=request).status_code == 403
    headers = {"X-Job-Machine": "dashboard"}
    row = client.post("/api/workflows", json=request, headers=headers).json()
    path = wf.ROOT / (row["id"] + ".json")
    assert wf.read(path)["status"] == "blocked"  # simulated loss of the supervisor
    calls = []
    def worker(tool, stage, job_id, prompt):
        calls.append((tool, stage))
        log = tmp_path / f"{tool}-{stage}.log"
        if tool == "cursor" and stage == "research-job":
            log.write_text("quota exceeded")
        else:
            log.write_text("done")
            job_store.add_activity(job_id, JobActivityInput(
                title="Stage complete", detail="Verified handoff", session="Workflow " + row["id"],
                external_id=f"{row['id']}/{stage}"))
        return SimpleNamespace(wait=lambda timeout: 0), log
    monkeypatch.setattr(wf.agent_runs, "launch", worker)
    with wf.lock(path.with_suffix(".lock")):
        assert client.post("/api/workflows", json=request, headers=headers).json()["id"] == row["id"]
        wf.supervise(row["id"])
    assert wf.read(path)["status"] == "completed"
    assert calls == [("cursor", "research-job"), ("opencode", "research-job"), ("opencode", "fill-application")]


def test_no_completion_without_report(tmp_path, monkeypatch):
    monkeypatch.setattr(wf, "ROOT", tmp_path)
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "dossiers")
    job = job_store.add_job(JobWorkspaceInput(company="Example", role="Developer"))
    run = dict(id="a"*32, job_id=job.id, stage="research-job", goal="research", tool="", events=[])
    wf.save(run, "queued", "Waiting")
    log = tmp_path / "attempt.log"
    log.write_text("OK")
    monkeypatch.setattr(wf, "route", lambda: ["cursor"])
    monkeypatch.setattr(wf.agent_runs, "launch", lambda *args: (SimpleNamespace(wait=lambda timeout: 0), log))
    wf.supervise(run["id"])
    result = json.loads((tmp_path / (run["id"] + ".json")).read_text())
    assert result["status"] == "blocked"
    assert "without a completion report" in result["detail"]


def test_exclude_prefills_unavailable_and_rejects_unknown_workers(tmp_path, monkeypatch):
    monkeypatch.setattr(wf, "ROOT", tmp_path / "runs")
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(wf.subprocess, "Popen", lambda *args, **kwargs: None)
    job = job_store.add_job(JobWorkspaceInput(company="Example", role="Engineer", fit_score=8))
    client = TestClient(app)
    headers = {"X-Job-Machine": "dashboard"}
    row = client.post("/api/workflows", headers=headers,
                      json={"job_id": job.id, "goal": "research", "exclude": ["cursor", "gemini", "cursor"]}).json()
    assert row["unavailable"] == ["cursor", "gemini"]
    assert "excluding cursor, gemini" in row["events"][-1]["detail"]
    other = job_store.add_job(JobWorkspaceInput(company="Other", role="Engineer", fit_score=8))
    bad = client.post("/api/workflows", headers=headers,
                      json={"job_id": other.id, "goal": "research", "exclude": ["nonsense"]})
    assert bad.status_code == 409
    assert "nonsense" in bad.json()["detail"]
