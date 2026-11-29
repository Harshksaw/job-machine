"""company_pages: employer pages fetched through Obscura ahead of the company_context step."""
import pytest

from app import job_store
from app.models import JobWorkspaceInput
from app.pipeline import obscura, pipelines, prompts, runner, steps_code, store
from app.pipeline.runner import Pipeline, StepContext


@pytest.fixture(autouse=True)
def stores(monkeypatch, tmp_path):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    monkeypatch.setattr(store, "_JSON_BACKENDS", {})


def _job(**extra):
    return job_store.add_job(JobWorkspaceInput(
        company="Resend", role="Engineer", job_url="https://jobs.ashbyhq.com/resend/abc", **extra))


def _run(job, *steps):
    pipeline = Pipeline("t", tuple(steps))
    created = store.create_run(job.id, pipeline.name, pipeline.order)
    return runner.run(created.id, pipeline, owner="w1")


def test_render_returns_page_links_without_images_duplicates_or_non_http():
    md = ("![logo](https://cdn.x/logo.png)\n[Home](https://resend.com/) and [About](https://resend.com/about) "
          "and [again](https://resend.com/) [mail](mailto:a@b.c) [js](javascript:alert(1)) [rel](/careers)\n")
    page = obscura.render("https://jobs.example.com/1", runner=lambda url: (0, md))
    assert page.links == ("https://resend.com/", "https://resend.com/about")


def test_blocked_and_skipped_pages_carry_no_links():
    assert obscura.render("https://x.test/1", runner=lambda u: (0, "Just a moment...")).links == ()
    assert obscura.render("https://www.linkedin.com/jobs/1").links == ()


@pytest.mark.parametrize("links, expected", [
    (("https://twitter.com/resend", "https://resend.com/", "https://jobs.ashbyhq.com/other"), "https://resend.com/"),
    (("https://www.linkedin.com/company/resend", "https://example.org/", "https://resend.dev/"), "https://resend.dev/"),
    (("https://jobs.ashbyhq.com/x", "https://github.com/resend"), ""),
])
def test_site_is_the_employers_own_domain_not_a_board_or_social_link(links, expected):
    assert steps_code.pick_company_site(links, job_host="jobs.ashbyhq.com", company="Resend") == expected


def _render_for(pages):
    def render(url):
        text, links = pages.get(url, ("", ()))
        return obscura.Render("ok", text, links) if text else obscura.Render("error", "")
    return render


def test_step_fetches_home_about_and_team_pages_and_stores_trimmed_text():
    pages = {
        "https://jobs.ashbyhq.com/resend/abc": ("Job page", ("https://x.com/resend", "https://resend.com/")),
        "https://resend.com/": ("Email for developers. " * 400, (
            "https://resend.com/about", "https://resend.com/blog/post", "https://resend.com/team",
            "https://resend.com/careers")),
        "https://resend.com/about": ("About Resend.", ()),
        "https://resend.com/team": ("Meet the team.", ()),
    }
    result = _run(_job(), steps_code.company_pages_step(render=_render_for(pages)))
    out = result.steps["company_pages"].output
    assert out["site"] == "https://resend.com/"
    assert [p["kind"] for p in out["pages"]] == ["home", "about", "team"]
    assert all(len(p["text"]) <= steps_code.PAGE_CHARS for p in out["pages"])
    assert out["pages"][1]["text"] == "About Resend."


def test_step_without_a_renderer_records_why_and_does_not_fail(monkeypatch):
    monkeypatch.setattr(obscura, "enabled", lambda: False)
    result = _run(_job(), steps_code.company_pages_step())
    assert result.status == "packet_ready"
    assert result.steps["company_pages"].output == {"pages": [], "skipped": "obscura off"}


def test_step_with_every_page_blocked_returns_no_pages_and_the_count():
    result = _run(_job(), steps_code.company_pages_step(render=lambda url: obscura.Render("blocked", "")))
    out = result.steps["company_pages"].output
    assert out["pages"] == [] and out["blocked"] >= 1 and result.status == "packet_ready"


def test_company_context_prompt_shows_the_fetched_pages():
    job = _job()
    created = store.create_run(job.id, "p", ["company_pages", "company_context"])
    ctx = StepContext(run=created, job=job_store.get_job(job.id), outputs={"company_pages": {
        "site": "https://resend.com/", "pages": [{"url": "https://resend.com/about", "kind": "about", "text": "About Resend."}]}})
    text, _ = prompts.render("company_context", ctx)
    assert "https://resend.com/about" in text and "About Resend." in text
    bare, _ = prompts.render("company_context", StepContext(run=created, job=job_store.get_job(job.id), outputs={}))
    assert "(none fetched)" in bare


def test_packet_pipeline_fetches_company_pages_before_company_context():
    order = pipelines.PACKET_PIPELINE.order
    assert order.index("company_pages") < order.index("company_context")
    assert order.index("fit_score") < order.index("company_pages")
