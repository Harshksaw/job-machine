"""Tests for Mac thin-node fill worker polling a remote Job Machine API."""
import importlib.util
import json
import subprocess
from pathlib import Path

import httpx

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "mac_fill_worker.py"
spec = importlib.util.spec_from_file_location("mac_fill_worker", SCRIPT)
mac_fill_worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mac_fill_worker)

ASHBY = "https://jobs.ashbyhq.com/acme/11111111-2222-3333-4444-555555555555"


def test_mac_fill_worker_filters_fills_and_posts_handoff(monkeypatch, tmp_path):
    monkeypatch.setenv("JOB_MACHINE_API", "https://vps.ts.net:8420")
    monkeypatch.setenv("JOB_MACHINE_API_TOKEN", "ts-token")
    answers = tmp_path / "PERSONAL-ANSWERS.md"
    answers.write_text("| Legal first name | Testy |\n| Legal last name | McTest |\n| Email | testy@example.invalid |\n")
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4")

    jobs = {
        "j1": {
            "id": "j1", "company": "Acme", "role": "SWE", "job_url": ASHBY, "apply_url": ASHBY,
            "status": "ready", "fit_score": 8, "activities": [], "revisions": [],
            "created_at": "2026-12-20T00:00:00Z", "updated_at": "2026-12-20T00:00:00Z",
        },
        "j2": {
            "id": "j2", "company": "LowFit", "role": "SWE", "job_url": ASHBY, "apply_url": ASHBY,
            "status": "ready", "fit_score": 4, "activities": [], "revisions": [],
            "created_at": "2026-12-20T00:00:00Z", "updated_at": "2026-12-20T00:00:00Z",
        },
    }
    posted = []

    def handler(req: httpx.Request):
        assert req.headers.get("Authorization") == "Bearer ts-token"
        if req.method == "GET" and req.url.path == "/api/jobs":
            return httpx.Response(200, json=[{"id": "j1", "status": "ready"}, {"id": "j2", "status": "ready"}])
        if req.method == "GET" and req.url.path.startswith("/api/jobs/"):
            return httpx.Response(200, json=jobs[req.url.path.split("/")[-1]])
        if req.method == "POST" and req.url.path.endswith("/workflow-claim"):
            posted.append(("claim", json.loads(req.content)))
            return httpx.Response(200, json=jobs["j1"])
        if req.method == "POST" and req.url.path.endswith("/activity"):
            posted.append(("activity", json.loads(req.content)))
            return httpx.Response(200, json=jobs["j1"])
        if req.method == "PATCH":
            posted.append(("patch", json.loads(req.content)))
            return httpx.Response(200, json=jobs["j1"])
        return httpx.Response(404)

    state_file = tmp_path / "mac_fill_state.json"
    client = httpx.Client(base_url="https://vps.ts.net:8420", transport=httpx.MockTransport(handler))
    dry = mac_fill_worker.run_cycle(client=client, dry_run=True, answers_path=answers, resume_path=resume, state_path=state_file)
    assert dry == [{"job_id": "j1", "company": "Acme", "ats": "ashby", "status": "would_fill"}]

    def fake_runner(cmd, **kwargs):
        out = json.dumps({
            "quick_fill": 1, "ats": "ashby", "spaceId": 99, "url": ASHBY + "/application",
            "filled": [{"label": "Email", "field": "email"}], "blanks": [], "questions": [],
            "errors": [], "verified_count": 1, "hallucination_flags": [],
        })
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

    live = mac_fill_worker.run_cycle(client=client, dry_run=False, runner=fake_runner, answers_path=answers, resume_path=resume, state_path=state_file)
    assert live[0]["status"] == "filled" and live[0]["spaceId"] == 99
    assert posted[0][0] == "claim" and posted[0][1]["filling"] is True
    assert posted[1][0] == "activity" and posted[1][1]["title"] == mac_fill_worker.fillers.HANDOFF_TITLE
    assert "Ego Lite spaceId: 99" in posted[1][1]["detail"]
    assert posted[2][0] == "patch" and "space 99" in posted[2][1]["next_action"]


def test_mac_fill_worker_skips_applied_company_and_retries_transient_error(monkeypatch, tmp_path):
    monkeypatch.setenv("JOB_MACHINE_API", "https://vps.ts.net:8420")
    monkeypatch.setenv("JOB_MACHINE_API_TOKEN", "ts-token")
    answers = tmp_path / "PERSONAL-ANSWERS.md"
    answers.write_text("| Legal first name | Testy |\n| Legal last name | McTest |\n| Email | testy@example.invalid |\n")
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4")

    jobs = {
        "j_ready_same_co": {
            "id": "j_ready_same_co", "company": "Acme", "role": "SWE 2", "job_url": ASHBY, "apply_url": ASHBY,
            "status": "ready", "fit_score": 9, "activities": [], "revisions": [],
            "created_at": "2026-12-20T00:00:00Z", "updated_at": "2026-12-20T00:00:00Z",
        },
        "j_ok": {
            "id": "j_ok", "company": "Beta", "role": "Backend", "job_url": ASHBY, "apply_url": ASHBY,
            "status": "ready", "fit_score": 8, "activities": [], "revisions": [],
            "created_at": "2026-12-20T00:00:00Z", "updated_at": "2026-12-20T00:00:00Z",
        },
    }
    posted = []

    def handler(req: httpx.Request):
        if req.method == "GET" and req.url.path == "/api/jobs":
            return httpx.Response(200, json=[
                {"id": "j_applied", "company": "acme", "status": "applied", "fit_score": 8},
                {"id": "j_ready_same_co", "company": "Acme", "status": "ready", "fit_score": 9},
                {"id": "j_ok", "company": "Beta", "status": "ready", "fit_score": 8},
            ])
        if req.method == "GET" and req.url.path.startswith("/api/jobs/"):
            return httpx.Response(200, json=jobs[req.url.path.split("/")[-1]])
        if req.method == "POST" and req.url.path.endswith("/workflow-claim"):
            return httpx.Response(200, json=jobs["j_ok"])
        if req.method == "POST" and req.url.path.endswith("/activity"):
            posted.append(json.loads(req.content))
            return httpx.Response(200, json=jobs["j_ok"])
        return httpx.Response(404)

    def failing_runner(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="ego-browser crashed")

    state_file = tmp_path / "mac_fill_state.json"
    client = httpx.Client(base_url="https://vps.ts.net:8420", transport=httpx.MockTransport(handler))
    res = mac_fill_worker.run_cycle(client=client, dry_run=False, runner=failing_runner, answers_path=answers, resume_path=resume, state_path=state_file)
    assert [r["company"] for r in res] == ["Beta"]
    assert res[0]["status"] == "error" and res[0]["spaceId"] is None
    assert len(posted) == 1
    assert posted[0]["title"] == "Quick fill error (Mac worker)"
    assert posted[0]["title"] != mac_fill_worker.fillers.HANDOFF_TITLE


def test_mac_fill_worker_claim_conflict_skips_runner(monkeypatch, tmp_path):
    monkeypatch.setenv("JOB_MACHINE_API", "https://vps.ts.net:8420")
    monkeypatch.setenv("JOB_MACHINE_API_TOKEN", "ts-token")
    answers = tmp_path / "PERSONAL-ANSWERS.md"
    answers.write_text("| Legal first name | Testy |\n| Legal last name | McTest |\n| Email | testy@example.invalid |\n")
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4")

    job = {
        "id": "j1", "company": "ClaimedCo", "role": "SWE", "job_url": ASHBY, "apply_url": ASHBY,
        "status": "ready", "fit_score": 8, "activities": [], "revisions": [],
        "created_at": "2026-12-20T00:00:00Z", "updated_at": "2026-12-20T00:00:00Z",
    }
    calls = []

    def handler(req: httpx.Request):
        if req.method == "GET" and req.url.path == "/api/jobs":
            return httpx.Response(200, json=[{"id": "j1", "company": "ClaimedCo", "status": "ready", "fit_score": 8}])
        if req.method == "GET" and req.url.path == "/api/jobs/j1":
            return httpx.Response(200, json=job)
        if req.method == "POST" and req.url.path.endswith("/workflow-claim"):
            return httpx.Response(409, json={"detail": "claimed by another session"})
        return httpx.Response(404)

    def runner(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    client = httpx.Client(base_url="https://vps.ts.net:8420", transport=httpx.MockTransport(handler))
    res = mac_fill_worker.run_cycle(client=client, dry_run=False, runner=runner, answers_path=answers, resume_path=resume, state_path=tmp_path / "state.json")
    assert res == []
    assert calls == []


def test_mac_fill_worker_backs_off_after_browser_error_and_vps_write_error(monkeypatch, tmp_path):
    monkeypatch.setenv("JOB_MACHINE_API", "https://vps.ts.net:8420")
    monkeypatch.setenv("JOB_MACHINE_API_TOKEN", "ts-token")
    answers = tmp_path / "PERSONAL-ANSWERS.md"
    answers.write_text("| Legal first name | Testy |\n| Legal last name | McTest |\n| Email | testy@example.invalid |\n")
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4")

    job = {
        "id": "j1", "company": "LoopCo", "role": "SWE", "job_url": ASHBY, "apply_url": ASHBY,
        "status": "ready", "fit_score": 8, "activities": [], "revisions": [],
        "created_at": "2026-12-20T00:00:00Z", "updated_at": "2026-12-20T00:00:00Z",
    }

    # Case 1: browser failure (spaceId=None) across 3 cycles -> runner called once
    def handler_ok(req: httpx.Request):
        if req.method == "GET" and req.url.path == "/api/jobs":
            return httpx.Response(200, json=[{"id": "j1", "company": "LoopCo", "status": "ready", "fit_score": 8}])
        if req.method == "GET" and req.url.path == "/api/jobs/j1":
            return httpx.Response(200, json=job)
        if req.method == "POST":
            return httpx.Response(200, json=job)
        return httpx.Response(404)

    runs_browser_fail = []

    def fail_browser(cmd, **kwargs):
        runs_browser_fail.append(1)
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="browser crashed")

    state1 = tmp_path / "state1.json"
    c1 = httpx.Client(base_url="https://vps.ts.net:8420", transport=httpx.MockTransport(handler_ok))
    for _ in range(3):
        mac_fill_worker.run_cycle(client=c1, runner=fail_browser, answers_path=answers, resume_path=resume, state_path=state1, now=1000.0)
    assert len(runs_browser_fail) == 1

    # Case 2: VPS rejects POST /activity with 500 across 3 cycles -> runner called once
    def handler_write_500(req: httpx.Request):
        if req.method == "GET" and req.url.path == "/api/jobs":
            return httpx.Response(200, json=[{"id": "j1", "company": "LoopCo", "status": "ready", "fit_score": 8}])
        if req.method == "GET" and req.url.path == "/api/jobs/j1":
            return httpx.Response(200, json=job)
        if req.method == "POST" and req.url.path.endswith("/workflow-claim"):
            return httpx.Response(200, json=job)
        if req.method == "POST" and req.url.path.endswith("/activity"):
            return httpx.Response(500, json={"detail": "db down"})
        return httpx.Response(404)

    runs_write_fail = []

    def ok_browser(cmd, **kwargs):
        runs_write_fail.append(1)
        out = json.dumps({
            "quick_fill": 1, "ats": "ashby", "spaceId": 42, "url": ASHBY + "/application",
            "filled": [{"label": "Email", "field": "email"}], "blanks": [], "questions": [],
            "errors": [], "verified_count": 1, "hallucination_flags": [],
        })
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

    state2 = tmp_path / "state2.json"
    c2 = httpx.Client(base_url="https://vps.ts.net:8420", transport=httpx.MockTransport(handler_write_500))
    for _ in range(3):
        mac_fill_worker.run_cycle(client=c2, runner=ok_browser, answers_path=answers, resume_path=resume, state_path=state2, now=1000.0)
    assert len(runs_write_fail) == 1


def test_mac_fill_worker_claim_body_passes_the_real_claim_endpoint():
    """The worker's claim must satisfy the server's WorkflowClaim model; the mocked
    endpoints above accept anything, which once hid a 422 on every claim."""
    from datetime import datetime, timezone

    import pydantic
    import pytest

    from app.search import WorkflowClaim

    source = Path(mac_fill_worker.__file__).read_text(encoding="utf-8")
    assert 'f"mac fill worker {datetime.now(timezone.utc):%Y-%m-%d}"' in source
    session = f"mac fill worker {datetime.now(timezone.utc):%Y-%m-%d}"
    assert WorkflowClaim.model_validate({"session": session, "filling": True}).session == session
    assert WorkflowClaim.model_validate({"session": "Workflow " + "a" * 32, "filling": False})
    with pytest.raises(pydantic.ValidationError):
        WorkflowClaim.model_validate({"session": "anything else", "filling": True})
