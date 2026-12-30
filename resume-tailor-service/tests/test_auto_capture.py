import json

import pytest

from app import job_store, research_store
from app.models import JobWorkspaceInput
from app.pipeline import funnel, store, tasks


@pytest.fixture
def stores(monkeypatch, tmp_path):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(research_store, "STORE_PATH", tmp_path / "research.json")
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    monkeypatch.setattr(store, "_JSON_BACKENDS", {})
    monkeypatch.setattr(funnel, "HARVEST_DIR", tmp_path)
    return tmp_path


def _item(company, role="Software Engineer", tier="A2", location="Remote, United States", **kw):
    return {"id": company.lower(), "company": company, "role": role, "tier": tier, "location": location,
            "region": "us", "status": "new", "url": f"https://jobs.example.com/{company.lower()}", "source": "Board", **kw}


def test_pick_keeps_clear_fits_and_skips_the_rest():
    items = [
        _item("Good"), _item("Senior", role="Senior Software Engineer"), _item("Europe", tier="E"),
        _item("Onsite", location="Plovdiv, Bulgaria", region="europe"), _item("Tracked", tracked_dossier="d1"),
        _item("Known"), _item("Good", role="Backend Engineer"),  # second role at the same company
        _item("YCco", url="https://www.ycombinator.com/companies/ycco/jobs/1"),
        _item("Scientist", role="Applied Scientist"), _item("Done", status="promoted"),
        _item("TopTier", tier="A"),
        _item("NYC", location="New York City"), _item("Analyst", role="Full Stack Data Analyst"),
        _item("Mexico", role="Software Engineer - MEXICO", location="Remote"),
        _item("India", role="Software Engineer", location="Remote, India"),
        _item("Capacity", role="Platform Engineer - Compute Capacity", location="Remote, Global"),
        _item("Watchlist", location="North America", source="Ashby"),
        _item("Board", location="North America"),
        _item("Alignerr"), _item("Huxley"),  # blocked companies
        _item("London", location="Remote, London, UK"), _item("Sydney", location="Remote - Australia"),
        _item("Canada", location="Remote, Canada"),
    ]
    picked = tasks.auto_capture_pick(items, {"known"}, limit=10)
    # Remote US or Canada only (Harsh, 2026-12-23): Mexico, London, Australia, India and Europe
    # stay out; "Capacity" is not APAC; an ATS watchlist row counts as remote, a board row with
    # only a region does not.
    assert [p["company"] for p in picked] == ["TopTier", "Good", "Capacity", "Watchlist", "Canada"]


def test_pick_respects_the_limit():
    items = [_item(f"Co{i}") for i in range(10)]
    assert len(tasks.auto_capture_pick(items, set(), limit=3)) == 3


def test_auto_capture_stages_the_harvest_and_promotes_fits(stores):
    job_store.add_job(JobWorkspaceInput(company="Already", role="SWE", job_url="https://jobs.example.com/already"))
    old = job_store.add_job(JobWorkspaceInput(company="Lead Co", role="SWE", job_url="https://jobs.example.com/lead-old"))
    job_store.patch_job(old.id, {"status": "skipped"})
    (stores / "remote_candidates.json").write_text(json.dumps([
        {"company": "Fresh", "role": "Software Engineer", "job_url": "https://jobs.example.com/fresh",
         "source": "Remote OK", "location": "Remote, United States", "posted": "2026-12-20"},
        {"company": "Already", "role": "Software Engineer II", "job_url": "https://jobs.example.com/already2",
         "source": "Remote OK", "location": "Remote, United States"},
        {"company": "Lead Co", "role": "Lead Engineer", "job_url": "https://jobs.example.com/lead",
         "source": "Remote OK", "location": "Remote, United States"},
        {"company": "Lead Co", "role": "Backend Engineer", "job_url": "https://jobs.example.com/lead2",
         "source": "Remote OK", "location": "Remote, United States"},
    ]), encoding="utf-8")

    run = tasks.run_task(tasks.AUTO_CAPTURE, pipeline=tasks.auto_capture_pipeline(), resolve_chain=lambda step: [])

    out = run.steps["auto_capture"].output
    assert out["staged"] == 4
    # A company whose only dossier was skipped is looked at again; one already in play is not.
    assert [p["company"] for p in out["promoted"]] == ["Fresh", "Lead Co"]
    assert sorted(j.company for j in job_store.load_jobs()) == ["Already", "Fresh", "Lead Co", "Lead Co"]
    rerun = tasks.run_task(tasks.AUTO_CAPTURE, pipeline=tasks.auto_capture_pipeline(), resolve_chain=lambda step: [])
    assert rerun.steps["auto_capture"].output["staged"] == 0
    assert rerun.steps["auto_capture"].output["promoted"] == []


def test_remote_only_boards_count_as_remote_even_when_the_location_says_just_usa():
    """Jobicy, Remote OK, Himalayas, Remotive and Working Nomads list remote roles only
    (2026-12-30: 152 listings saying "USA" or "US Only" were never picked)."""
    items = [_item("Kairos", location="USA", source="Board harvest: Jobicy"),
             _item("Nvidia2", location="US Only", source="Board harvest: Remote OK"),
             _item("Onsite", location="USA", source="LinkedIn (browser sweep)")]
    picked = [i["company"] for i in tasks.auto_capture_pick(items, set())]
    assert picked == ["Kairos", "Nvidia2"]


def test_a_company_that_is_a_number_or_the_title_is_never_picked():
    items = [_item("2026", role="Software Developer"), _item("Software Engineer I", role="Software Engineer I"),
             _item("Acme")]
    assert [i["company"] for i in tasks.auto_capture_pick(items, set())] == ["Acme"]


def test_other_regions_and_senior_titles_on_remote_boards_stay_out():
    items = [_item("Solv", location="Asia", source="Board harvest: Remote OK"),
             _item("PP", location="Thailand", source="Board harvest: Himalayas"),
             _item("AirA", location="United Arab Emirates", source="Board harvest: Himalayas"),
             _item("Wm", role="(USA) Distinguished, Software Engineer"),
             _item("RM", role="Team Leader, Engineering"), _item("At", role="Founding Engineer"),
             _item("HII", role="Business Developer (Rep 4)"), _item("Ok", source="Board harvest: Jobicy", location="USA")]
    assert [i["company"] for i in tasks.auto_capture_pick(items, set())] == ["Ok"]
