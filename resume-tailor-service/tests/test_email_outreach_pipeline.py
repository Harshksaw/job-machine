"""Tests for cold email collection (people step) and Outbox drafting (email_draft step)."""
import pytest

from app import job_store, people_store
from app.mail import drafts as mail_drafts
from app.models import JobWorkspaceInput
from app.pipeline import pipelines, prompts, steps_agent, strategy
from app.pipeline.models import Run
from app.pipeline.runner import StepContext


def _ctx(job, outputs=None):
    run = Run(
        id="r-email-1",
        job_id=job.id,
        pipeline="outreach",
        order=list(pipelines.OUTREACH_PIPELINE.order),
        steps={},
        created_at="2026-12-27T00:00:00Z",
        updated_at="2026-12-27T00:00:00Z",
    )
    return StepContext(run=run, job=job, outputs=outputs or {})


def test_outreach_pipeline_includes_email_draft_step():
    assert "email_draft" in pipelines.OUTREACH_PIPELINE.order
    spec = next(s for s in pipelines.OUTREACH_PIPELINE.steps if s.name == "email_draft")
    assert "people" in spec.deps


def test_people_step_collects_and_backfills_public_email(monkeypatch, tmp_path):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(people_store, "STORE_PATH", tmp_path / "people.json")

    job = job_store.add_job(JobWorkspaceInput(
        company="TinyLabs", role="Backend Engineer",
        job_url="https://example.com/tinylabs", fit_score=8, status="ready",
        location="Remote, United States", work_mode="remote",
    ))
    ctx = _ctx(job)

    # First pass saves person without email
    out1 = steps_agent.PeopleOutput(people=[
        steps_agent.FoundPerson(name="Maya Eng", title="Senior Software Engineer", url="https://linkedin.com/in/maya", why="Team engineer"),
    ])
    res1 = steps_agent._finish_people(out1, ctx)
    assert res1.output["added"] == 1
    assert res1.output["emails_saved"] == 0
    assert steps_agent._has_email_contact(ctx) is False

    # Second pass finds public email and backfills it without creating a duplicate
    out2 = steps_agent.PeopleOutput(people=[
        steps_agent.FoundPerson(
            name="Maya Eng", title="Senior Software Engineer",
            url="https://linkedin.com/in/maya", email="Maya@TinyLabs.io", why="Team engineer",
        ),
    ])
    res2 = steps_agent._finish_people(out2, ctx)
    assert res2.output["added"] == 0
    assert res2.output["emails_saved"] == 1
    saved = people_store.load_people()
    assert len(saved) == 1
    assert saved[0].email == "maya@tinylabs.io"
    assert steps_agent._has_email_contact(ctx) is True

    # Invalid email rejected by validator
    with pytest.raises(ValueError):
        steps_agent.FoundPerson(name="Bad", url="https://example.com/bad", email="not-an-email")


def test_email_draft_saves_to_outbox_dedupes_and_filters_big_company_execs(monkeypatch, tmp_path):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(people_store, "STORE_PATH", tmp_path / "people.json")
    monkeypatch.setattr(mail_drafts, "STORE_PATH", tmp_path / "mail_drafts.json")

    big = job_store.add_job(JobWorkspaceInput(
        company="Oracle", role="Platform Software Engineer",
        job_url="https://example.com/oracle", fit_score=8, status="ready",
        location="Remote, United States", work_mode="remote",
    ))
    ctx = _ctx(big)
    steps_agent._finish_people(steps_agent.PeopleOutput(people=[
        steps_agent.FoundPerson(
            name="Sam Mgr", title="Engineering Manager",
            url="https://linkedin.com/in/sam", email="sam@oracle.com", why="Hiring manager",
        ),
    ]), ctx)

    # Prompt renders with verified email in angle brackets
    rendered, _ = prompts.render("email_draft", ctx)
    assert "<sam@oracle.com>" in rendered
    assert "Company size: large" in rendered

    # House style rejects dashes / hyphenated words
    with pytest.raises(ValueError):
        steps_agent.ColdEmailDraft(
            name="Sam Mgr", title="Engineering Manager", to="sam@oracle.com",
            subject="Platform Engineer — Oracle", body="Hi Sam, interested.",
        )

    draft_out = steps_agent.ColdEmailDraftOutput(drafts=[
        steps_agent.ColdEmailDraft(
            name="Larry E", title="CEO & Founder", to="larry@oracle.com",
            subject="Platform Software Engineer at Oracle",
            body="Hi Larry, I am interested in the Platform Software Engineer role at Oracle. Is it open to remote hires? Happy to share my resume.",
        ),
        steps_agent.ColdEmailDraft(
            name="Sam Mgr", title="Engineering Manager", to="sam@oracle.com",
            subject="Platform Software Engineer at Oracle",
            body="Hi Sam, I am interested in the Platform Software Engineer role at Oracle. Is it open to remote hires? I build distributed backend systems and can share my resume.",
        ),
    ])
    res = steps_agent._finish_email_draft(draft_out, ctx)
    assert res.output["created"] == 1
    assert res.output["skipped_execs"] == 1
    assert res.output["skipped_dupes"] == 0

    all_drafts = mail_drafts.list_drafts(status="draft")
    assert len(all_drafts) == 1
    assert all_drafts[0].to == ["sam@oracle.com"]
    assert all_drafts[0].status == "draft"
    assert all_drafts[0].job_id == big.id

    # Re-running same draft dedupes cleanly
    res_again = steps_agent._finish_email_draft(draft_out, ctx)
    assert res_again.output["created"] == 0
    assert res_again.output["skipped_dupes"] == 1

    # Strategy digest surfaces Outbox email drafts
    rep = strategy.build_strategy(days=14)
    assert rep["totals"]["email_drafts_waiting"] == 1
    assert len(rep["needs_harsh"]["email_drafts"]) == 1
    md = strategy.render_markdown(rep)
    assert "Cold email drafts in Outbox (1)" in md
    assert "sam@oracle.com" in md


def test_requested_outreach_run_drafts_for_small_companies():
    from types import SimpleNamespace
    from app.pipeline import steps_agent
    from app.pipeline.pipelines import outreach_steps
    gates = {s.name: s.when for s in outreach_steps()}
    assert gates["people"] is steps_agent.is_requested_outreach_eligible
    assert gates["outreach_draft"] is steps_agent.is_requested_outreach_eligible
    assert gates["email_draft"] is steps_agent.has_requested_email_contact
    small = SimpleNamespace(job=SimpleNamespace(id="j-small", company="Vastian", role="Engineer", priority="", company_context="", notes="", fit_score=6), outputs={})
    assert steps_agent.is_requested_outreach_eligible(small)


def test_has_requested_email_contact_allows_fit_6_small_startup(monkeypatch):
    from types import SimpleNamespace
    from app import people_store
    from app.pipeline import steps_agent

    small = SimpleNamespace(
        job=SimpleNamespace(id="j-small", company="Vastian", role="Engineer", priority="", company_context="", notes="", fit_score=6),
        outputs={},
    )
    monkeypatch.setattr(
        people_store,
        "people_for_job",
        lambda jid, c, r: [SimpleNamespace(title="Senior Engineer", email="dev@vastian.com")],
    )
    assert steps_agent.has_requested_email_contact(small) is True
