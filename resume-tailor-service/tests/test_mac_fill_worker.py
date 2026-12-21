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
        if req.method == "POST" and req.url.path.endswith("/activity"):
            posted.append(("activity", json.loads(req.content)))
            return httpx.Response(200, json=jobs["j1"])
        if req.method == "PATCH":
            posted.append(("patch", json.loads(req.content)))
            return httpx.Response(200, json=jobs["j1"])
        return httpx.Response(404)

    client = httpx.Client(base_url="https://vps.ts.net:8420", transport=httpx.MockTransport(handler))
    dry = mac_fill_worker.run_cycle(client=client, dry_run=True, answers_path=answers, resume_path=resume)
    assert dry == [{"job_id": "j1", "company": "Acme", "ats": "ashby", "status": "would_fill"}]

    def fake_runner(cmd, **kwargs):
        out = json.dumps({
            "quick_fill": 1, "ats": "ashby", "spaceId": 99, "url": ASHBY + "/application",
            "filled": [{"label": "Email", "field": "email"}], "blanks": [], "questions": [],
            "errors": [], "verified_count": 1, "hallucination_flags": [],
        })
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

    live = mac_fill_worker.run_cycle(client=client, dry_run=False, runner=fake_runner, answers_path=answers, resume_path=resume)
    assert live[0]["status"] == "filled" and live[0]["spaceId"] == 99
    assert posted[0][0] == "activity" and posted[0][1]["title"] == mac_fill_worker.fillers.HANDOFF_TITLE
    assert "Ego Lite spaceId: 99" in posted[0][1]["detail"]
    assert posted[1][0] == "patch" and "space 99" in posted[1][1]["next_action"]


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
        if req.method == "POST" and req.url.path.endswith("/activity"):
            posted.append(json.loads(req.content))
            return httpx.Response(200, json=jobs["j_ok"])
        return httpx.Response(404)

    def failing_runner(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="ego-browser crashed")

    client = httpx.Client(base_url="https://vps.ts.net:8420", transport=httpx.MockTransport(handler))
    res = mac_fill_worker.run_cycle(client=client, dry_run=False, runner=failing_runner, answers_path=answers, resume_path=resume)
    assert [r["company"] for r in res] == ["Beta"]
    assert res[0]["status"] == "error" and res[0]["spaceId"] is None
    assert len(posted) == 1
    assert posted[0]["title"] == "Quick fill error (Mac worker)"
    assert posted[0]["title"] != mac_fill_worker.fillers.HANDOFF_TITLE
