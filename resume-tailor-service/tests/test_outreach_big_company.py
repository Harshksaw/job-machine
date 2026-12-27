"""Tests for big-company outreach targeting (team engineers + hiring manager, no founders/execs)."""
from app import job_store, people_store
from app.models import JobWorkspaceInput
from app.pipeline import config, prompts, reconciler, steps_agent
from app.pipeline.models import Run
from app.pipeline.runner import StepContext


def _ctx(job, outputs=None):
    run = Run(
        id="r1", job_id=job.id, pipeline="outreach", order=["people", "outreach_draft"],
        steps={}, created_at="2026-12-26T00:00:00Z", updated_at="2026-12-26T00:00:00Z",
    )
    return StepContext(run=run, job=job, outputs=outputs or {})


def test_prompts_inject_large_vs_small_company_targeting(monkeypatch, tmp_path):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(people_store, "STORE_PATH", tmp_path / "people.json")

    big = job_store.add_job(JobWorkspaceInput(
        company="Oracle", role="Platform Software Engineer",
        job_url="https://example.com/oracle", fit_score=8, status="ready",
        location="Remote, United States", work_mode="remote",
    ))
    small = job_store.add_job(JobWorkspaceInput(
        company="TinyLabs", role="Backend Engineer",
        job_url="https://example.com/tinylabs", fit_score=8, status="ready",
        location="Remote, United States", work_mode="remote",
    ))

    big_people_prompt, _ = prompts.render("people", _ctx(big))
    assert "Company size: large" in big_people_prompt
    assert "DO NOT target founders" in big_people_prompt
    assert "Engineering Manager" in big_people_prompt

    big_draft_prompt, _ = prompts.render("outreach_draft", _ctx(big))
    assert "Company size: large" in big_draft_prompt
    assert "remote hires" in big_draft_prompt
    assert "For large companies, only draft for hiring managers" in big_draft_prompt

    small_people_prompt, _ = prompts.render("people", _ctx(small))
    assert "Company size: small" in small_people_prompt
    assert "Small startup" in small_people_prompt


def test_finish_people_and_draft_filter_founders_on_big_companies(monkeypatch, tmp_path):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(people_store, "STORE_PATH", tmp_path / "people.json")

    big = job_store.add_job(JobWorkspaceInput(
        company="Shopify", role="Infrastructure Engineer",
        job_url="https://example.com/shopify", fit_score=8, status="ready",
        location="Remote, United States", work_mode="remote",
    ))
    ctx = _ctx(big)
    assert steps_agent.is_outreach_eligible(ctx) is True

    out = steps_agent.PeopleOutput(people=[
        steps_agent.FoundPerson(name="Tobi L", title="CEO & Co-Founder", url="https://linkedin.com/in/tobi", why="CEO"),
        steps_agent.FoundPerson(name="Maya Eng", title="Senior Software Engineer", url="https://linkedin.com/in/maya", why="Team engineer"),
        steps_agent.FoundPerson(name="Sam Mgr", title="Engineering Manager", url="https://linkedin.com/in/sam", why="Hiring manager"),
    ])
    res = steps_agent._finish_people(out, ctx)
    assert res.output["added"] == 2
    assert res.output["skipped_execs"] == 1
    saved_names = {p.name for p in people_store.load_people()}
    assert saved_names == {"Maya Eng", "Sam Mgr"}

    draft_out = steps_agent.OutreachDraftOutput(drafts=[
        steps_agent.OutreachDraft(
            name="Tobi L", title="CEO & Founder", url="https://linkedin.com/in/tobi",
            why="CEO",
            message="Hi Tobi, I am interested in the Infrastructure Engineer role at Shopify. Is it open to remote hires? I build distributed backend systems and can share my resume.",
        ),
        steps_agent.OutreachDraft(
            name="Sam Mgr", title="Engineering Manager", url="https://linkedin.com/in/sam",
            why="Hiring manager",
            message="Hi Sam, I am interested in the Infrastructure Engineer role at Shopify. Is it open to remote hires? I build distributed backend systems and can share my resume.",
        ),
    ])
    dres = steps_agent._finish_outreach_draft(draft_out, ctx)
    assert dres.output["drafted"] == 1
    assert dres.output["skipped_execs"] == 1


def test_small_startup_still_allows_founder(monkeypatch, tmp_path):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(people_store, "STORE_PATH", tmp_path / "people.json")

    small = job_store.add_job(JobWorkspaceInput(
        company="TinyLabs", role="Backend Engineer",
        job_url="https://example.com/tinylabs", fit_score=8, status="ready",
        location="Remote, United States", work_mode="remote",
    ))
    ctx = _ctx(small)
    out = steps_agent.PeopleOutput(people=[
        steps_agent.FoundPerson(name="Alex Founder", title="Co-Founder & CTO", url="https://linkedin.com/in/alex", why="Hiring founder"),
    ])
    res = steps_agent._finish_people(out, ctx)
    assert res.output["added"] == 1
    assert res.output["skipped_execs"] == 0


def test_reconciler_auto_enqueues_outreach_for_good_big_company(monkeypatch, tmp_path):
    from app import workflows

    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(people_store, "STORE_PATH", tmp_path / "people.json")
    monkeypatch.setattr(workflows, "recent", lambda: [])
    monkeypatch.setattr(reconciler, "_healthy_adapter_available", lambda cfg: True)
    cfg = config.load_config().model_copy(update={"workers": 2})
    monkeypatch.setattr(config, "load_config", lambda: cfg)

    big_good = job_store.add_job(JobWorkspaceInput(
        company="Oracle", role="Platform Engineer",
        job_url="https://example.com/oracle", fit_score=8, status="ready",
        location="Remote, United States", work_mode="remote",
    ))
    job_store.add_job(JobWorkspaceInput(
        company="IBM", role="Junior Dev",
        job_url="https://example.com/ibm", fit_score=7, status="ready",
        location="Remote, United States", work_mode="remote",
    ))

    outreach_q = []
    reconciler.reconcile_once(
        enqueue_fn=lambda jid: None,
        enqueue_outreach_fn=lambda jid: outreach_q.append(jid),
    )
    assert outreach_q == [big_good.id]
