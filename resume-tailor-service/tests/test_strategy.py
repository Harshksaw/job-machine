"""Tests for closed-loop strategy metrics, recommendations, and Needs Harsh digest."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import job_store, people_store
from app.models import JobWorkspaceInput, PersonInput
from app.pipeline import api as pipeline_api
from app.pipeline import reconciler, strategy


def _add(company: str, role: str, url: str, *, source: str = "LinkedIn", status: str = "ready", fit: int = 8):
    return job_store.add_job(JobWorkspaceInput(
        company=company,
        role=role,
        job_url=url,
        source=source,
        status=status,
        fit_score=fit,
        location="Remote, United States",
        work_mode="remote",
    ))


def test_classify_ats_splits_quick_fill_and_manual():
    assert strategy.classify_ats("https://jobs.ashbyhq.com/acme/123") == ("ashby", True)
    assert strategy.classify_ats("https://boards.greenhouse.io/acme/jobs/1") == ("greenhouse", True)
    assert strategy.classify_ats("https://jobs.lever.co/acme/abc") == ("lever", True)
    assert strategy.classify_ats("https://wellfound.com/jobs/12345-eng") == ("wellfound", True)
    assert strategy.classify_ats("https://acme.wd1.myworkdayjobs.com/careers/job/1") == ("workday", False)
    assert strategy.classify_ats("https://apply.workable.com/acme/j/ABC/") == ("workable", False)
    assert strategy.classify_ats("https://www.linkedin.com/jobs/view/123456") == ("linkedin", False)
    assert strategy.classify_ats("https://careers.acme.io/apply") == ("other", False)


def test_build_strategy_and_markdown_digest(monkeypatch, tmp_path):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(people_store, "STORE_PATH", tmp_path / "people.json")
    monkeypatch.setattr(reconciler, "active_quarantines", lambda now=None: [])

    # High-yield source (boost)
    for i in range(5):
        _add(f"Good{i}", "Backend Engineer", f"https://jobs.ashbyhq.com/good{i}/1", source="LinkedIn", status="ready", fit=8)
    _add("GoodInt", "SWE", "https://jobs.lever.co/goodint/1", source="LinkedIn", status="interview", fit=9)

    # Low-yield source (throttle)
    for i in range(10):
        _add(f"Bad{i}", "SWE", f"https://example.com/bad{i}", source="Remote OK", status="skipped", fit=3)

    # Manual ATS high-fit ready + applying handoff + queued outreach draft
    wd = _add("WorkdayCo", "Systems Engineer", "https://wdco.wd5.myworkdayjobs.com/en-US/jobs/1", source="Wellfound", status="ready", fit=8)
    _add("StuckCo", "Platform Engineer", "https://boards.greenhouse.io/stuck/jobs/2", source="Wellfound", status="applying", fit=7)
    people_store.add_person(PersonInput(
        name="Alex Founder", company="WorkdayCo", role="CTO",
        job_id=wd.id, status="queued", message="Hi Alex...",
    ))

    report = strategy.build_strategy(days=14)
    assert report["totals"]["ready_quick_fill"] == 5
    assert report["totals"]["ready_manual_ats"] == 1
    assert report["totals"]["applying_waiting"] == 1
    assert report["totals"]["outreach_awaiting_approval"] == 1

    from app.pipeline import funnel
    by_src = {s["source"]: s for s in report["sources"]}
    assert by_src[funnel.source_key("LinkedIn")]["recommendation"] == "boost"
    assert by_src[funnel.source_key("Remote OK")]["recommendation"] == "throttle"

    nh = report["needs_harsh"]
    assert len(nh["manual_ready_high_fit"]) == 1
    assert nh["manual_ready_high_fit"][0]["ats"] == "workday"
    assert len(nh["applying_handoffs"]) == 1
    assert nh["applying_handoffs"][0]["company"] == "StuckCo"
    assert len(nh["outreach_drafts"]) == 1
    assert nh["outreach_drafts"][0]["has_linkedin_url"] is False

    md = strategy.render_markdown(report)
    assert "# Job Machine Strategy & Unblock Digest" in md
    assert "WorkdayCo" in md
    assert "MISSING LinkedIn URL" in md
    assert "boost" in md and "throttle" in md


def test_strategy_api_route(monkeypatch, tmp_path):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(people_store, "STORE_PATH", tmp_path / "people.json")
    monkeypatch.setattr(reconciler, "active_quarantines", lambda now=None: [])
    _add("Acme", "Engineer", "https://jobs.ashbyhq.com/acme/1", status="ready", fit=8)

    app = FastAPI()
    app.include_router(pipeline_api.router)
    client = TestClient(app)
    res = client.get("/api/pipeline/strategy?days=7")
    assert res.status_code == 200
    body = res.json()
    assert body["window_days"] == 7
    assert body["totals"]["ready_quick_fill"] == 1
