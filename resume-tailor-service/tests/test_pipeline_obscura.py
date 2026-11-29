"""Obscura research fetch: cleaning, bot walls, host policy, and the fetch_jd fallback."""
import pytest

from app import job_store
from app.models import JobWorkspaceInput
from app.pipeline import obscura, runner, steps_code, store
from app.pipeline.runner import Pipeline

LONG = "We build developer tools. " * 60  # well over JD_MIN_CHARS


@pytest.fixture(autouse=True)
def stores(monkeypatch, tmp_path):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    monkeypatch.setattr(store, "_JSON_BACKENDS", {})


def _run(job, *steps):
    pipeline = Pipeline("t", tuple(steps))
    created = store.create_run(job.id, pipeline.name, pipeline.order)
    return runner.run(created.id, pipeline, owner="w1")


class NoHttp:
    def __call__(self, *args, **kwargs):
        raise AssertionError("the ATS lookup should not run for this url")


def test_clean_drops_images_and_data_uris_but_keeps_text_and_link_labels():
    raw = (
        "[![Logo](data:image/svg+xml,%3csvg%20width='48'%3e)](https://x.test/)\n\n"
        "![](/favicon.ico)\n# Senior Role\n\n\n\nApply [here](https://x.test/apply) today.\n"
        "data:image/png;base64,AAAA\n"
    )
    out = obscura.clean(raw)
    assert "data:" not in out and "favicon" not in out and "![" not in out
    assert "# Senior Role" in out and "Apply here today." in out
    assert "\n\n\n" not in out


@pytest.mark.parametrize("text", [
    "## Performing security verification\nThis website uses a security service to protect against malicious bots.",
    "Just a moment...\nChecking your browser",
    "Please verify you are human to continue",
])
def test_bot_walls_are_reported_as_blocked_not_as_text(text):
    result = obscura.render("https://example.com/jobs/1", runner=lambda url: (0, text))
    assert result.kind == "blocked" and result.text == ""


@pytest.mark.parametrize("url", [
    "https://www.linkedin.com/jobs/view/123",
    "https://wellfound.com/jobs/456",
    "https://ca.linkedin.com/in/someone",
])
def test_login_walled_hosts_are_never_fetched(url):
    def boom(_url):
        raise AssertionError("must not run")

    result = obscura.render(url, runner=boom)
    assert result.kind == "skipped" and result.text == ""


def test_render_returns_cleaned_text_and_maps_failures_to_error():
    ok = obscura.render("https://jobs.example.com/1", runner=lambda url: (0, "![](x.png)\n# Role\nBody"))
    assert ok.kind == "ok" and ok.text == "# Role\nBody"
    assert obscura.render("https://jobs.example.com/1", runner=lambda url: (1, "")).kind == "error"
    assert obscura.render("https://jobs.example.com/1", runner=lambda url: (0, "  \n ")).kind == "error"

    def crash(_url):
        raise OSError("docker not running")

    assert obscura.render("https://jobs.example.com/1", runner=crash).kind == "error"


def test_fetch_jd_falls_back_to_obscura_when_the_ats_lookup_finds_nothing():
    job = job_store.add_job(JobWorkspaceInput(company="Acme", role="Engineer", job_url="https://careers.acme.test/roles/9"))
    seen = []

    def render(url):
        seen.append(url)
        return obscura.Render("ok", LONG)

    result = _run(job, steps_code.fetch_jd_step(http=NoHttp(), render=render))
    out = result.steps["fetch_jd"].output
    assert out["source"] == "obscura" and out["chars"] >= 800 and "needs_agent" not in out
    assert job_store.get_job(job.id).jd_text.startswith("We build developer tools")
    assert seen == ["https://careers.acme.test/roles/9"]


def test_fetch_jd_does_not_call_obscura_when_the_text_is_already_enough():
    job = job_store.add_job(JobWorkspaceInput(company="Acme", role="Engineer", jd_text=LONG, job_url="https://careers.acme.test/1"))

    def render(url):
        raise AssertionError("not needed")

    result = _run(job, steps_code.fetch_jd_step(http=NoHttp(), render=render))
    assert result.steps["fetch_jd"].output == {"source": "existing"}


def test_fetch_jd_reports_a_bot_wall_and_still_hands_over_to_the_agent_step():
    job = job_store.add_job(JobWorkspaceInput(company="Acme", role="Engineer", job_url="https://careers.acme.test/roles/9"))
    result = _run(job, steps_code.fetch_jd_step(http=NoHttp(), render=lambda url: obscura.Render("blocked", "")))
    out = result.steps["fetch_jd"].output
    assert out["needs_agent"] is True and out["render"] == "blocked"
    assert job_store.get_job(job.id).jd_text == ""


def test_fetch_jd_without_a_renderer_or_setting_behaves_as_before(monkeypatch):
    monkeypatch.setattr(obscura, "enabled", lambda: False)
    job = job_store.add_job(JobWorkspaceInput(company="Acme", role="Engineer", job_url="https://careers.acme.test/roles/9"))
    result = _run(job, steps_code.fetch_jd_step(http=NoHttp()))
    out = result.steps["fetch_jd"].output
    assert out["needs_agent"] is True and "render" not in out
