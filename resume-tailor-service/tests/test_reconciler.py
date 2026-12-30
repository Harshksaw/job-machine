"""Tests for self-sustaining reconciler daemon and API routes."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import job_store, workflows
from app.models import JobActivityInput, JobWorkspaceInput
from app.pipeline import api as pipeline_api
from app.pipeline import config, reconciler, store


def _job(company="Acme", role="Backend Engineer", fit=8, status="discovered", location="Remote, United States"):
    return job_store.add_job(JobWorkspaceInput(
        company=company, role=role, job_url=f"https://example.com/{company.lower()}-{role.lower().replace(' ', '-')}",
        fit_score=fit, status=status, location=location, work_mode="remote",
    ))


def test_degenerate_log_detection():
    loop = ["calling fetch_url 123 -> error 502"] * 12
    assert reconciler.is_degenerate_log(loop) is True
    actions = ["alpha", "beta", "gamma", "delta", "epsilon", "zeta", "eta", "theta", "iota", "kappa", "lambda", "mu"]
    varied = [f"step {i}: running {name}" for i, name in enumerate(actions)]
    assert reconciler.is_degenerate_log(varied) is False


def test_reconciler_restarts_stalled_workflow_then_quarantines(monkeypatch, tmp_path):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    job = _job()
    stopped, started = [], []

    wf1 = {
        "id": "a" * 32, "job_id": job.id, "goal": "research", "stage": "research-job",
        "tool": "gemini", "status": "running", "log": "x.log", "unavailable": [],
        "events": [{"stage": "research-job", "detail": "Worker started"}],
    }
    monkeypatch.setattr(workflows, "recent", lambda: [wf1])
    report1 = reconciler.reconcile_once(
        auto_refill=False,
        stop_workflow_fn=lambda r: stopped.append(r["id"]),
        start_workflow_fn=lambda jid, goal, retry=None, exclude=None: started.append((jid, goal, retry, exclude)),
        tail_fn=lambda _: (["working"], 900),
    )
    assert any(a["kind"] == "restart_workflow" for a in report1["actions"])
    assert stopped == [wf1["id"]]
    assert started == [(job.id, "research", wf1["id"], ["gemini"])]

    # Second stall hits max_retries=2 -> quarantine
    wf2 = {**wf1, "events": [{"stage": "research-job", "detail": "Worker started"}, {"stage": "research-job", "detail": "Worker started"}]}
    monkeypatch.setattr(workflows, "recent", lambda: [wf2])
    report2 = reconciler.reconcile_once(
        auto_refill=False,
        stop_workflow_fn=lambda r: stopped.append(r["id"]),
        tail_fn=lambda _: (["working"], 900),
    )
    assert any(a["kind"] == "quarantine_workflow" for a in report2["actions"])
    assert reconciler.is_quarantined(job.id) is not None
    assert reconciler.clear_quarantine(job.id) is True
    assert reconciler.is_quarantined(job.id) is None


def test_reconciler_auto_refills_top_ranked_dossiers(monkeypatch, tmp_path):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(workflows, "recent", lambda: [])
    monkeypatch.setattr(reconciler, "_healthy_adapter_available", lambda cfg: True)
    cfg = config.load_config().model_copy(update={"workers": 1})
    monkeypatch.setattr(config, "load_config", lambda: cfg)

    low = _job(company="Low", fit=7)
    high = _job(company="High", fit=9)
    enqueued = []
    report = reconciler.reconcile_once(enqueue_fn=lambda jid: enqueued.append(jid))
    assert enqueued == [high.id]
    assert report["actions"][0]["kind"] == "enqueue_packet"

    # Quarantining high causes next refill to pick low instead
    reconciler.quarantine(high.id, "blocked captcha")
    enqueued.clear()
    reconciler.reconcile_once(enqueue_fn=lambda jid: enqueued.append(jid))
    assert enqueued == [low.id]


def test_reconciler_api_routes(monkeypatch, tmp_path):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(workflows, "recent", lambda: [])
    app = FastAPI()
    app.include_router(pipeline_api.router)
    client = TestClient(app)
    headers = {"X-Job-Machine": "dashboard"}

    res = client.post("/api/pipeline/reconciler/run", headers=headers, json={"dry_run": True, "auto_refill": False})
    assert res.status_code == 200 and res.json()["dry_run"] is True

    reconciler.quarantine("job1", "test")
    st = client.get("/api/pipeline/reconciler")
    assert st.status_code == 200 and len(st.json()["quarantines"]) == 1

    cleared = client.delete("/api/pipeline/reconciler/quarantine/job1", headers=headers)
    assert cleared.status_code == 200 and cleared.json()["cleared"] is True
    assert client.post("/api/pipeline/reconciler/run", json={}).status_code == 403


def test_reconciler_auto_refill_skips_applied_or_interview_company(monkeypatch, tmp_path):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(workflows, "recent", lambda: [])
    monkeypatch.setattr(reconciler, "_healthy_adapter_available", lambda cfg: True)
    cfg = config.load_config().model_copy(update={"workers": 2})
    monkeypatch.setattr(config, "load_config", lambda: cfg)

    _job(company="Acme Corp", role="Role 1", fit=9, status="applied")
    _job(company="acme corp", role="Role 2", fit=9, status="discovered")
    _job(company="Beta", role="Role 1", fit=8, status="interview")
    _job(company="Beta", role="Role 2", fit=8, status="discovered")
    eligible = _job(company="Gamma", role="Backend Engineer", fit=7, status="discovered")

    enqueued = []
    reconciler.reconcile_once(enqueue_fn=lambda jid: enqueued.append(jid))
    assert enqueued == [eligible.id]


def test_reconciler_resets_downstream_and_quarantines_zero_attempt_failures(monkeypatch, tmp_path):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(workflows, "recent", lambda: [])
    monkeypatch.setattr(reconciler, "_healthy_adapter_available", lambda cfg: True)
    cfg = config.load_config().model_copy(update={"workers": 1})
    monkeypatch.setattr(config, "load_config", lambda: cfg)

    from app.pipeline.pipelines import PACKET_PIPELINE

    job = _job(company="RetryCo", fit=8, status="discovered")
    run = store.create_run(job.id, PACKET_PIPELINE.name, PACKET_PIPELINE.order)
    failed_step = PACKET_PIPELINE.order[0]
    downstream_step = PACKET_PIPELINE.order[1]
    store.update_step(run.id, failed_step, status="failed", error="boom")
    store.update_step(run.id, downstream_step, status="skipped", error="")
    store.finish_run(run.id, "failed", f"{failed_step}: boom")

    # Attempt 1: 0 ledger attempts, still resets failed + downstream skipped steps.
    r1 = reconciler.reconcile_once(auto_refill=False, max_retries=2)
    retry_actions = [a for a in r1["actions"] if a["kind"] == "retry_pipeline"]
    assert len(retry_actions) == 1
    assert failed_step in retry_actions[0]["reset"]
    assert downstream_step in retry_actions[0]["reset"]
    after_r1 = store.get_run(run.id)
    assert after_r1.status == "queued"
    assert after_r1.steps[failed_step].status == "pending"
    assert after_r1.steps[downstream_step].status == "pending"

    # Fail again with 0 ledger attempts: retry #2 succeeds, retry #3 quarantines.
    store.update_step(run.id, failed_step, status="failed", error="boom2")
    store.finish_run(run.id, "failed", f"{failed_step}: boom2")
    r2 = reconciler.reconcile_once(auto_refill=False, max_retries=2)
    assert any(a["kind"] == "retry_pipeline" for a in r2["actions"])

    store.update_step(run.id, failed_step, status="failed", error="boom3")
    store.finish_run(run.id, "failed", f"{failed_step}: boom3")
    r3 = reconciler.reconcile_once(auto_refill=False, max_retries=2)
    assert any(a["kind"] == "quarantine_pipeline" for a in r3["actions"])
    assert reconciler.is_quarantined(job.id) is not None


def test_reconciler_never_enqueues_parked_low_fit_dossiers(monkeypatch, tmp_path):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(workflows, "recent", lambda: [])
    monkeypatch.setattr(reconciler, "_healthy_adapter_available", lambda cfg: True)
    cfg = config.load_config().model_copy(update={"workers": 2})
    monkeypatch.setattr(config, "load_config", lambda: cfg)

    _job(company="LowFitCo", role="Backend Engineer", fit=3, status="discovered")
    enqueued = []
    for _ in range(4):
        reconciler.reconcile_once(enqueue_fn=lambda jid: enqueued.append(jid))
    assert enqueued == []


def test_reconciler_skips_dossiers_with_terminal_packet_runs(monkeypatch, tmp_path):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(workflows, "recent", lambda: [])
    monkeypatch.setattr(reconciler, "_healthy_adapter_available", lambda cfg: True)
    cfg = config.load_config().model_copy(update={"workers": 4})
    monkeypatch.setattr(config, "load_config", lambda: cfg)

    from app.pipeline.pipelines import PACKET_PIPELINE

    for terminal in ("retained_for_review", "ineligible", "closed_posting", "packet_ready", "cancelled"):
        j = _job(company=f"Done_{terminal}", role="Backend Engineer", fit=8, status="discovered")
        r = store.create_run(j.id, PACKET_PIPELINE.name, PACKET_PIPELINE.order)
        store.finish_run(r.id, terminal, f"done: {terminal}")

    fresh = _job(company="FreshCo", role="Backend Engineer", fit=8, status="discovered")
    enqueued = []
    reconciler.reconcile_once(enqueue_fn=lambda jid: enqueued.append(jid))
    assert enqueued == [fresh.id]


def test_reconciler_never_retries_failed_runs_of_closed_dossiers(monkeypatch, tmp_path):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(workflows, "recent", lambda: [])
    monkeypatch.setattr(reconciler, "_healthy_adapter_available", lambda cfg: True)

    from app.pipeline.pipelines import PACKET_PIPELINE

    def failed_run(job):
        run = store.create_run(job.id, PACKET_PIPELINE.name, PACKET_PIPELINE.order)
        store.update_step(run.id, "review", status="failed", error="boom")
        store.finish_run(run.id, "failed", "review: boom")
        return run

    for status in ("skipped", "applied", "archived", "rejected"):
        failed_run(_job(company=f"Closed_{status}", status=status))
    failed_run(_job(company="Closed_applied", role="Second Role", status="discovered"))
    still_open = failed_run(_job(company="OpenCo", status="discovered"))

    actions = reconciler.reconcile_once(auto_refill=False)["actions"]
    assert [(a["kind"], a["run_id"]) for a in actions] == [("retry_pipeline", still_open.id)]


def test_reconciler_skips_dossiers_a_workflow_already_researched(monkeypatch, tmp_path):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(workflows, "recent", lambda: [])
    monkeypatch.setattr(reconciler, "_healthy_adapter_available", lambda cfg: True)
    cfg = config.load_config().model_copy(update={"workers": 4})
    monkeypatch.setattr(config, "load_config", lambda: cfg)

    def with_brief(company, brief):
        return job_store.add_job(JobWorkspaceInput(
            company=company, role="Backend Engineer", job_url=f"https://example.com/{company.lower()}",
            fit_score=8, status="discovered", location="Remote, United States", work_mode="remote",
            research_brief=brief,
        ))

    with_brief("BriefedCo", "SUMMARY:\n" + "x" * 500)
    stub = with_brief("StubCo", "short stub")
    staged = _job(company="StagedCo")
    job_store.add_activity(staged.id, JobActivityInput(kind="note", title="Stage complete", session="Workflow w1"))
    fresh = _job(company="FreshCo")

    enqueued = []
    reconciler.reconcile_once(enqueue_fn=lambda jid: enqueued.append(jid))
    assert sorted(enqueued) == sorted([stub.id, fresh.id])


def test_max_retries_comes_from_the_environment(monkeypatch):
    monkeypatch.delenv("RECONCILER_MAX_RETRIES", raising=False)
    assert reconciler._max_retries_from_env() == reconciler.DEFAULT_MAX_RETRIES
    monkeypatch.setenv("RECONCILER_MAX_RETRIES", "6")
    assert reconciler._max_retries_from_env() == 6
    monkeypatch.setenv("RECONCILER_MAX_RETRIES", "zero")
    assert reconciler._max_retries_from_env() == reconciler.DEFAULT_MAX_RETRIES


def test_reconciler_auto_refill_skips_roles_outside_the_us(monkeypatch, tmp_path):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(workflows, "recent", lambda: [])
    monkeypatch.setattr(reconciler, "_healthy_adapter_available", lambda cfg: True)
    cfg = config.load_config().model_copy(update={"workers": 4})
    monkeypatch.setattr(config, "load_config", lambda: cfg)

    _job(company="LondonCo", fit=9, location="Remote, London, England, United Kingdom")
    _job(company="SydneyCo", fit=9, location="Australia (Remote)")
    us = _job(company="UsCo", fit=8, location="United States (Remote)")

    enqueued = []
    reconciler.reconcile_once(enqueue_fn=lambda jid: enqueued.append(jid))
    assert enqueued == [us.id]


def test_reconciler_auto_enqueues_high_touch_outreach_in_remaining_slots(monkeypatch, tmp_path):
    from app import people_store
    from app.models import PersonInput

    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(people_store, "STORE_PATH", tmp_path / "people.json")
    monkeypatch.setattr(workflows, "recent", lambda: [])
    monkeypatch.setattr(reconciler, "_healthy_adapter_available", lambda cfg: True)
    cfg = config.load_config().model_copy(update={"workers": 4})
    monkeypatch.setattr(config, "load_config", lambda: cfg)

    high_ready = _job(company="SmallHigh", fit=9, status="ready")
    mid_ready = _job(company="MidFit", fit=7, status="ready")
    too_low = _job(company="TooLow", fit=5, status="ready")
    big_mid = _job(company="Google", fit=7, status="ready")
    already_queued = _job(company="HasDraft", fit=9, status="applied")
    people_store.add_person(PersonInput(
        name="Pat Doe", company="HasDraft", role="Founder",
        job_id=already_queued.id, status="queued",
    ))

    packet_q, outreach_q = [], []
    report = reconciler.reconcile_once(
        enqueue_fn=lambda jid: packet_q.append(jid),
        enqueue_outreach_fn=lambda jid: outreach_q.append(jid),
    )
    assert packet_q == []
    assert outreach_q == [high_ready.id, mid_ready.id]
    assert too_low.id not in outreach_q
    assert big_mid.id not in outreach_q
    assert already_queued.id not in outreach_q
    assert report["active_outreach_runs"] == 2
    assert any(a["kind"] == "enqueue_outreach" and a["job_id"] == high_ready.id for a in report["actions"])


def test_reconciler_packet_slots_take_priority_over_outreach(monkeypatch, tmp_path):
    from app import people_store

    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(people_store, "STORE_PATH", tmp_path / "people.json")
    monkeypatch.setattr(workflows, "recent", lambda: [])
    monkeypatch.setattr(reconciler, "_healthy_adapter_available", lambda cfg: True)
    cfg = config.load_config().model_copy(update={"workers": 1})
    monkeypatch.setattr(config, "load_config", lambda: cfg)

    disc = _job(company="NewDisc", fit=8, status="discovered")
    _job(company="ReadyHigh", fit=9, status="ready")

    packet_q, outreach_q = [], []
    reconciler.reconcile_once(
        enqueue_fn=lambda jid: packet_q.append(jid),
        enqueue_outreach_fn=lambda jid: outreach_q.append(jid),
    )
    assert packet_q == [disc.id]
    assert outreach_q == []
