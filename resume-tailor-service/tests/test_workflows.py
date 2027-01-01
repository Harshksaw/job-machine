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
    monkeypatch.setattr(wf, "route", lambda stage="research-job": ["cursor", "opencode"])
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
    monkeypatch.setattr(wf, "route", lambda stage="research-job": ["cursor"])
    monkeypatch.setattr(wf.agent_runs, "launch", lambda *args: (SimpleNamespace(wait=lambda timeout: 0), log))
    wf.supervise(run["id"])
    result = json.loads((tmp_path / (run["id"] + ".json")).read_text())
    assert result["status"] == "blocked"
    assert "without a completion report" in result["detail"]


def test_fill_prompt_covers_cover_letter_text_boxes_and_uploads():
    # Verkada, Fieldguide, The Audio Programmer and Commence left a cover letter upload blank (2026-12-02).
    prompt = wf.agent_runs.JOB_TASKS["fill-application"]["prompt"]
    assert "paste the saved cover_letter exactly" in prompt
    assert "plain text file named cover-letter-<company>.txt" in prompt
    assert "never resume.pdf" in prompt


def test_supervised_prompt_drops_the_worker_claim_step(tmp_path, monkeypatch):
    # A retry or fallback worker used to stop on the earlier attempt's "Claimed by" note (ASICS, Bentley).
    monkeypatch.setattr(wf, "ROOT", tmp_path)
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "dossiers")
    job = job_store.add_job(JobWorkspaceInput(company="Example", role="Developer"))
    run = dict(id="b"*32, job_id=job.id, stage="research-job", goal="research", tool="", events=[])
    wf.save(run, "queued", "Waiting")
    log = tmp_path / "attempt.log"
    log.write_text("OK")
    prompts = []

    def launch(tool, stage, job_id, prompt):
        prompts.append(prompt)
        return SimpleNamespace(wait=lambda timeout: 0), log

    monkeypatch.setattr(wf, "route", lambda stage="research-job": ["cursor"])
    monkeypatch.setattr(wf.agent_runs, "launch", launch)
    wf.supervise(run["id"])
    assert prompts and "stop if another agent claimed it in the last 2 hours" not in prompts[0]
    assert "Your supervisor already holds the claim" in prompts[0]
    assert "Claimed by Cursor research-job" not in prompts[0]
    # Workers reach our API with curl: page.fetch to localhost raised an Ego Lite permission prompt (YC lane).
    assert "never with page.fetch" in prompts[0]


def test_submit_stage_is_registered_with_its_gates():
    from app.pipeline import config

    assert wf.STAGES["submit"] == ["submit-application"]
    assert "submit-application" in config.WORKFLOW_STAGES
    # The one step that cannot be taken back never runs on a free tier or flash lite worker.
    order = config.DEFAULT_WORKFLOW_ORDER["submit-application"]
    assert order and "opencode" not in order and "gemini" not in order
    prompt = wf.agent_runs.JOB_TASKS["submit-application"]["prompt"].format(job_id="abc")
    for text in ("Gate 1", "Gate 6", "Click once and never retry a click", "Submit unverified",
                 "authorized to work in the US is Yes always", "ownership must be agentDelegatedToUser",
                 "scripts/mail_lookup.py --company", "Never claim Gmail was searched", "never refill",
                 "contradicts a standing answer"):
        assert text.lower() in prompt.lower()
    # A failed gate is a block that names the gate, never a submit.
    assert "do NOT submit" in prompt and "Stage blocked" in prompt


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


def test_a_silent_exit_passes_a_form_fill_to_the_next_worker(tmp_path, monkeypatch):
    monkeypatch.setattr(wf, "ROOT", tmp_path)
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "dossiers")
    job = job_store.add_job(JobWorkspaceInput(company="Example", role="Developer", fit_score=8,
                                              research_brief="Verified research"))
    run = dict(id="b"*32, job_id=job.id, stage="fill-application", goal="fill", tool="", events=[])
    wf.save(run, "queued", "Waiting")
    monkeypatch.setattr(wf, "route", lambda stage: {"fill-application": ["opencode", "cursor"]}[stage])
    calls = []
    def worker(tool, stage, job_id, prompt):
        calls.append(tool)
        log = tmp_path / f"{tool}.log"
        log.write_text("done")
        if tool == "cursor":
            job_store.add_activity(job_id, JobActivityInput(
                title="Stage complete", detail="Filled, handed off", session="Workflow " + run["id"],
                external_id=f"{run['id']}/{stage}"))
        return SimpleNamespace(wait=lambda timeout: 0), log
    monkeypatch.setattr(wf.agent_runs, "launch", worker)
    wf.supervise(run["id"])
    assert calls == ["opencode", "cursor"]
    assert json.loads((tmp_path / (run["id"] + ".json")).read_text())["status"] == "completed"


def test_route_reads_the_stage_order_from_settings(monkeypatch):
    from app.pipeline import config
    cfg = config.PipelineConfig(workflow_order={"fill-application": ["codex", "cursor", "codex"]})
    monkeypatch.setattr(config, "load_config", lambda: cfg)
    assert wf.route("fill-application") == ["codex", "cursor"]


def test_workflow_tool_and_stage_literals_match_the_workflow_modules():
    from app import agent_runs
    from app.pipeline import config
    assert set(config.WORKFLOW_TOOLS) == set(agent_runs.TOOLS)
    assert set(config.WORKFLOW_STAGES) == {s for stages in wf.STAGES.values() for s in stages}
    with pytest.raises(ValueError, match="unknown worker"):
        config.PipelineConfig(workflow_order={"research-job": ["nobody"]})


def test_gemini_workers_take_turns_and_other_workers_run_together(tmp_path, monkeypatch):
    monkeypatch.setattr(wf, "ROOT", tmp_path)
    with wf.tool_turn("gemini"):
        with pytest.raises(BlockingIOError):
            with wf.lock(tmp_path / "gemini-turn.lock"):
                pass
        with wf.tool_turn("cursor"), wf.tool_turn("codex"):
            pass
    with wf.lock(tmp_path / "gemini-turn.lock"):  # released once the first gemini worker is done
        pass
