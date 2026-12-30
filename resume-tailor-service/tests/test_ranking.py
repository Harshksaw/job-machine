"""Hybrid filtering, ranking, and 4-tier effort allocation tests."""
from datetime import date

import pytest

from app import job_store, people_store
from app.models import JobWorkspaceInput
from app.pipeline import planner, profiles, runner, store
from app.ranking import effort_for, extract_min_years, hard_filter, has_citizenship_or_clearance_gate, is_big_company, rank_job
from app.pipeline import steps_code
from tests.test_pipeline_packet import BOARD, _adapters, _go, _job as _packet_job, _sections


# --- 1. Hard filter ("what not to rank") ------------------------------------------------


@pytest.mark.parametrize("kwargs, expected", [
    ({"company": "Canonical", "role": "Software Engineer", "location": "Worldwide"}, "blocked_company"),
    ({"company": "micro1", "role": "Full Stack Engineer", "location": "Worldwide"}, "blocked_company"),
    ({"company": "Acme", "role": "Senior Backend Engineer", "location": "Worldwide"}, "senior_title"),
    ({"company": "Acme", "role": "Software Engineer", "location": "US, Canada", "work_mode": "Hybrid"}, "not_remote"),
    ({"company": "Acme", "role": "Software Engineer", "location": "On-site, Austin, USA"}, "not_remote"),
    ({"company": "Acme", "role": "Software Engineer", "location": "US, India"}, "india"),
    ({"company": "Acme", "role": "Software Engineer", "location": "Worldwide",
      "jd_text": "We are headquartered in Bengaluru, India."}, "india"),
    ({"company": "Acme", "role": "Software Engineer", "location": "Canada"}, "canada_only"),
    ({"company": "Acme", "role": "Software Engineer", "location": "Toronto, ON"}, "canada_only"),
    # YC rule 9: 0-2 years, no founding/founder, no US-only remote.
    ({"company": "Startup (YC W25)", "source": "Work at a Startup", "role": "Founding Engineer",
      "location": "Worldwide"}, "yc_level_out"),
    ({"company": "Startup (YC W25)", "source": "Work at a Startup", "role": "Software Engineer",
      "location": "Worldwide", "years_required": 3}, "yc_level_out"),
    ({"company": "Startup (YC W25)", "source": "Work at a Startup", "role": "Software Engineer",
      "location": "US Only", "years_required": 1}, "yc_us_only"),
    # Eligible listings pass.
    ({"company": "Acme", "role": "Backend Engineer", "location": "US, Canada", "work_mode": "Remote"}, ""),
    ({"company": "Acme", "role": "Backend Engineer", "location": "Worldwide", "work_mode": "Remote"}, ""),
    ({"company": "Acme", "role": "Backend Engineer", "location": "USA", "work_mode": "Remote"}, ""),
    ({"company": "Startup (YC W25)", "source": "Work at a Startup", "role": "Software Engineer",
      "location": "US, Canada", "years_required": 2}, ""),
])
def test_hard_filter_rules(kwargs, expected):
    assert hard_filter(**kwargs) == expected


# --- 2. Hybrid ranking ("what to select") -----------------------------------------------


def test_hybrid_buckets_order_strictly_before_weighted_score():
    today = date(2026, 12, 12)
    tier_a = rank_job({"company": "SmallA", "location": "US, Canada", "fit_score": 6, "posted": "2026-12-01"}, today=today)
    tier_a2 = rank_job({"company": "SmallA2", "location": "USA", "fit_score": 10, "posted": "2026-12-12"}, today=today)
    tier_e = rank_job({"company": "SmallE", "location": "Germany", "fit_score": 7, "posted": "2026-12-12"}, today=today)
    unknown = rank_job({"company": "UnknownCo", "location": "Remote", "fit_score": 9, "posted": "2026-12-12"}, today=today)
    yc = rank_job({"company": "YC Co (YC S25)", "source": "Work at a Startup", "location": "Worldwide",
                   "fit_score": 10, "posted": "2026-12-12"}, today=today)

    assert [r.bucket for r in (tier_a, tier_a2, tier_e, unknown, yc)] == [0, 1, 2, 3, 4]
    assert sorted([yc, unknown, tier_e, tier_a2, tier_a], key=lambda r: r.sort_key) == [
        tier_a, tier_a2, tier_e, unknown, yc
    ]


def test_weighted_score_inside_a_bucket_balances_fit_location_startup_and_freshness():
    today = date(2026, 12, 12)
    fresh_startup_us = rank_job(
        {"company": "TinyAI", "location": "US, Canada", "fit_score": 8, "posted": "2026-12-11"}, today=today)
    stale_big_worldwide = rank_job(
        {"company": "Google", "location": "Worldwide", "fit_score": 8, "posted": "2026-11-15"}, today=today)

    assert fresh_startup_us.bucket == stale_big_worldwide.bucket == 0
    assert fresh_startup_us.score > stale_big_worldwide.score
    assert fresh_startup_us.breakdown == {"fit": 40, "location": 20, "startup": 15, "freshness": 15}
    assert stale_big_worldwide.breakdown == {"fit": 40, "location": 16, "startup": 0, "freshness": 0}


def test_fresh_high_fit_europe_promotes_to_tier_a2_bucket():
    today = date(2026, 12, 12)
    fresh_eu = rank_job(
        {"company": "EuroAI", "location": "Germany", "work_mode": "Remote", "fit_score": 8,
         "posted": "2026-12-10"}, today=today)
    assert fresh_eu.bucket == 1
    assert fresh_eu.effort == "high_touch"


# --- 3. Effort allocation ("effort for each") -------------------------------------------


@pytest.mark.parametrize("kwargs, expected", [
    ({"fit": 9, "tier": "A", "drop_reason": "blocked_company"}, "drop"),
    ({"fit": None, "tier": "A"}, "unscored"),
    ({"fit": 5, "tier": "A"}, "park"),
    ({"fit": 6, "tier": "A2"}, "park"),
    ({"fit": 6, "tier": "A"}, "light"),
    ({"fit": 7, "tier": "A2"}, "light"),
    ({"fit": 7, "tier": "E"}, "light"),
    ({"fit": 7, "tier": "A", "big_company": True}, "light"),
    ({"fit": 7, "tier": "A", "big_company": False}, "standard"),
    ({"fit": 8, "tier": "A", "big_company": True}, "standard"),
    ({"fit": 8, "tier": "A", "big_company": False}, "high_touch"),
    ({"fit": 8, "tier": "A2", "big_company": False}, "high_touch"),
    ({"fit": 8, "tier": "A", "yc": True}, "high_touch"),
    ({"fit": 9, "tier": "A", "big_company": True}, "high_touch"),
])
def test_effort_tiers(kwargs, expected):
    effort, reason = effort_for(**kwargs)
    assert effort == expected and reason


# --- 4. End-to-end pipeline & planner integration ---------------------------------------


@pytest.fixture
def isolated_stores(monkeypatch, tmp_path):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(people_store, "STORE_PATH", tmp_path / "people.json")
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    monkeypatch.setattr(store, "_JSON_BACKENDS", {})


def test_light_effort_pipeline_skips_deep_research_review_repair_and_people(isolated_stores):
    # Fit 6 at a small startup -> light effort: runs kit, form_fields, answers, brief;
    # skips company_pages, company_context, people, review, repair.
    job = _packet_job(location="US, Canada")
    adapters = _adapters(6)
    result = _go(job, adapters)

    assert result.status == "packet_ready", result.terminal_reason
    for skipped in ("company_pages", "company_context", "people", "review", "repair"):
        assert result.steps[skipped].status == "skipped", skipped
    for ran in ("kit", "form_fields", "answers", "brief"):
        assert result.steps[ran].status == "done", ran
    assert adapters["web"]["company_context"].calls == []
    assert adapters["web"]["people"].calls == []

    saved = job_store.get_job(job.id)
    brief = _sections(saved.research_brief)
    assert "Effort: light" in brief["SUMMARY"]


def test_planner_attaches_ranking_and_effort_and_enforces_blocked_and_yc_rules(isolated_stores):
    job_store.add_job(JobWorkspaceInput(
        company="Canonical", role="Software Engineer", source="LinkedIn", fit_score=9,
        status="ready", work_mode="Remote", location="Worldwide", job_url="https://example.com/canonical"))
    job_store.add_job(JobWorkspaceInput(
        company="TinyAI", role="Software Engineer", source="LinkedIn", fit_score=8,
        status="ready", work_mode="Remote", location="US, Canada", job_url="https://example.com/tinyai"))
    job_store.add_job(JobWorkspaceInput(
        company="YC Co (YC W25)", role="Founding Engineer", source="Work at a Startup", fit_score=9,
        status="ready", work_mode="Remote", location="Worldwide", job_url="https://example.com/yc"))

    profile = profiles.RunProfile.model_validate({
        "name": "hybrid-test",
        "stages": [{"stage": "apply_fill", "max_items": 5}],
    })
    items, _ = planner.plan(profile, job_store.list_summaries())
    by_company = {i["company"]: i for i in items}

    assert by_company["Canonical"]["reason"] == "blocked_company"
    assert by_company["YC Co (YC W25)"]["reason"] == "yc_level_out"
    assert by_company["TinyAI"]["decision"] == "selected"
    assert by_company["TinyAI"]["inputs"]["effort"] == "high_touch"
    assert by_company["TinyAI"]["inputs"]["rank_bucket"] == 0
    assert by_company["TinyAI"]["inputs"]["rank_score"] > 0


# --- 5. Backlog audit fixes (#1-#6) -----------------------------------------------------


@pytest.mark.parametrize("location, work_mode", [
    ("Remote in the United States, or hybrid NY/SF", "Remote or on-site"),
    ("San Francisco, CA", "Remote or on-site"),
    ("New York City", "Onsite or remote"),
    ("Connecticut", "Remote ok"),
])
def test_flexible_remote_roles_are_not_falsely_dropped(location, work_mode):
    assert hard_filter(company="Alva", role="Software Engineer", location=location, work_mode=work_mode) == ""


@pytest.mark.parametrize("location", [
    "Connecticut", "New York City", "San Francisco", "California", "Austin", "Miami, FL",
    "Seattle, WA", "Boston, MA", "Denver, CO", "Chicago, IL",
])
def test_us_states_and_cities_rank_as_us_not_other(location):
    ranked = rank_job({"company": "Azodha", "location": location, "fit_score": 9, "posted": "2026-12-12"},
                      today=date(2026, 12, 12))
    assert ranked.breakdown["location"] == 20
    assert ranked.bucket == 1


def test_citizenship_clearance_and_itar_pre_filter_without_false_positives():
    assert has_citizenship_or_clearance_gate("Must be a U.S. citizen to apply.")
    assert has_citizenship_or_clearance_gate("US citizens only due to federal contract.")
    assert has_citizenship_or_clearance_gate("Requires an active Secret clearance.")
    assert has_citizenship_or_clearance_gate("ITAR compliance requires U.S. person status.")
    # False-positive guards: EEO boilerplate and idioms.
    assert not has_citizenship_or_clearance_gate("We treat accessibility as a first-class citizen.")
    assert not has_citizenship_or_clearance_gate("Equal opportunity employer without regard to race or citizenship.")
    assert hard_filter(company="DefenseCo", role="Software Engineer", location="USA",
                       jd_text="Active Top Secret clearance required.") == "citizenship_clearance"


def test_min_years_parser_respects_ranges_and_drops_obvious_five_plus_minimums():
    assert extract_min_years("2-5 years of software engineering experience") == 2
    assert extract_min_years("Requires at least 6 years of backend experience") == 6
    assert extract_min_years("5+ years of production engineering experience") == 5
    assert extract_min_years("Founded 10 years ago in San Francisco") is None
    assert hard_filter(company="Acme", role="Software Engineer", location="USA",
                       jd_text="We need 6+ years of backend experience.") == "too_much_experience"
    assert hard_filter(company="Acme", role="Software Engineer", location="USA",
                       jd_text="2-5 years of software engineering experience.") == ""


def test_ai_trainer_spam_and_mid_large_employers():
    assert hard_filter(company="Welo Global AI Trainers Network", role="AI Engineer", location="Worldwide") == "blocked_company"
    assert hard_filter(company="Outlier AI", role="Software Engineer", location="Worldwide") == "blocked_company"
    assert is_big_company("Mercury")
    assert is_big_company("Upstart")
    assert is_big_company("Samsara")
    assert is_big_company("CSC Generation")
    assert is_big_company("Regrello (Salesforce)")
    assert is_big_company("SomeMidCorp", context="Series D company with 1,807 employees globally.")
    assert not is_big_company("Azodha", context="Seed startup with 25 employees.")
    assert not is_big_company("Azodha", priority="low", context="Tracxn lists 28 employees as of Jul 31 2026.")


def test_aggregator_closed_guard_for_high_fit_linkedin_without_apply_url(isolated_stores):
    job = job_store.add_job(JobWorkspaceInput(
        company="GoodStartup", role="Backend Engineer", source="LinkedIn", fit_score=8,
        job_url="https://www.linkedin.com/jobs/view/12345", location="USA", work_mode="Remote",
    ))
    step = steps_code.liveness_step(check=lambda _url: ("closed", "No longer accepting applications"))
    pipe = runner.Pipeline("t", (step,))
    created = store.create_run(job.id, pipe.name, pipe.order)
    res = runner.run(created.id, pipe, owner="w1", resolve_chain=lambda _: [])
    assert res.status == "packet_ready"
    assert res.steps["liveness"].output["state"] == "aggregator_closed_check_ats"
    assert "aggregator_closed_check_ats" in job_store.get_job(job.id).notes



def test_yc_company_page_url_is_yc_but_hacker_news_is_not():
    from app.ranking import is_yc_listing

    assert is_yc_listing(url="https://www.ycombinator.com/companies/mixrank/jobs/Fnwsojk-j")
    assert not is_yc_listing(url="https://news.ycombinator.com/item?id=50339013")
    assert not is_yc_listing(source="Harsh file", company="MixRank", url="https://jobs.ashbyhq.com/mixrank/1")


def test_any_staffing_firm_is_blocked():
    from app.ranking import is_blocked_company
    assert is_blocked_company("4 Staffing Corp") and is_blocked_company("Acme Staffing")
    assert not is_blocked_company("Staffbase")
