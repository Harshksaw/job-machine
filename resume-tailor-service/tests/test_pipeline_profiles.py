"""Run profiles: validation, versioned storage, the planner, dispatch and the routes."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import doc_store, job_store, workflows
from app.models import JobWorkspaceInput
from app.pipeline import planner, profile_runner, profiles, profiles_api, store, tasks
from app.pipeline.profiles import RunProfile

HEADERS = {"X-Job-Machine": "dashboard"}


@pytest.fixture(params=["json", "sql"], autouse=True)
def backend(request, monkeypatch, tmp_path):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    for module in (store, profiles):
        monkeypatch.setattr(module, "DATA_DIR", tmp_path)
        monkeypatch.setattr(module, "_JSON_BACKENDS", {})
    monkeypatch.setattr(workflows, "ROOT", tmp_path / "workflows")
    if request.param == "sql":
        sql = doc_store.SqlBackend(f"sqlite:///{tmp_path / 'p.db'}")
        monkeypatch.setattr(profiles, "_BACKEND_OVERRIDE", sql)
    return request.param


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(profiles_api.router)
    return TestClient(app)


def _job(company, role="Software Engineer", *, fit=8, status="ready", source="LinkedIn", brief="",
         work_mode="Remote", location="US, Canada", url=None):
    return job_store.add_job(JobWorkspaceInput(
        company=company, role=role, source=source, fit_score=fit, status=status, research_brief=brief,
        work_mode=work_mode, location=location, job_url=url or f"https://example.com/{company}/{role}"))


def _profile(**over) -> RunProfile:
    body = {"name": "apply-tier-a", "stages": [{"stage": "apply_fill", "max_items": 5}],
            "select": {"tiers": ["A"], "exclude_sources": ["yc"]}, **over}
    return RunProfile.model_validate(body)


def _plan(profile, **kw):
    return planner.plan(profile, job_store.list_summaries(), **kw)


def _by_company(items):
    return {item["company"]: item for item in items}


# --- model ---------------------------------------------------------------------------


def test_new_profiles_are_dry_runs_and_enabled():
    profile = _profile()
    assert profile.dry_run is True and profile.enabled is True


def test_profile_rejects_bad_shapes():
    one = [{"stage": "research", "max_items": 1}]
    for bad in (
        {"name": "x", "stages": one},
        {"name": "ok-name", "stages": []},
        {"name": "ok-name", "stages": [{"stage": "research", "max_items": 99}]},
        {"name": "ok-name", "stages": one * 2},
        {"name": "ok-name", "sources": ["nope"], "stages": one},
        {"name": "ok-name", "stages": [{"stage": "discover", "max_items": 5}]},
        {"name": "ok-name", "stages": one, "select": {"min_fit": {"Z": 5}}},
        {"name": "ok-name", "stages": one, "select": {"statuses": ["applied"]}},
    ):
        with pytest.raises(ValidationError):
            RunProfile.model_validate(bad)


def test_profile_never_names_an_agent():
    assert "tools" not in RunProfile.model_json_schema()["$defs"]["Stage"]["properties"]


# --- storage -------------------------------------------------------------------------


def test_profiles_are_versioned_and_older_versions_stay_readable():
    first = profiles.save_profile(_profile(), "first")
    second = profiles.save_profile(_profile(description="changed"), "second")
    assert (first.version, second.version) == (1, 2)
    assert profiles.get_profile("apply-tier-a").description == "changed"
    assert profiles.get_profile("apply-tier-a", 1).description == ""
    assert [v["version"] for v in profiles.list_versions("apply-tier-a")] == [2, 1]
    assert [p.name for p in profiles.list_profiles()] == ["apply-tier-a"]
    with pytest.raises(profiles.ProfileNotFound):
        profiles.get_profile("missing")


# --- planner -------------------------------------------------------------------------


def test_planner_excludes_with_a_reason_and_never_touches_closed_or_yc():
    _job("Good", brief="Tier A\nreason")
    _job("Closed", status="applied", brief="Tier A")
    _job("YC Co (YC21)", brief="Tier A", source="Work at a Startup")
    _job("LowFit", fit=5, brief="Tier A")
    _job("WrongTier", brief="Tier B")
    items, summary = _plan(_profile())
    rows = _by_company(items)
    assert rows["Good"]["decision"] == "selected"
    assert "Closed" not in rows  # a settled status is not in the stage's pool at all
    assert rows["YC Co (YC21)"]["reason"] == "yc_excluded"
    assert rows["LowFit"]["reason"] == "fit_below"
    assert rows["WrongTier"]["reason"] == "tier_out"
    assert summary["apply_fill"]["selected"] == 1 and summary["apply_fill"]["excluded"] == 3


def test_apply_fill_always_enforces_the_fit_floor_even_without_min_fit():
    _job("Meh", fit=4, brief="Tier A")
    items, _ = _plan(_profile(select={}))
    assert items[0]["reason"] == "fit_below"


def test_cap_orders_by_tier_then_fit_and_marks_the_overflow():
    for name, fit, tier in (("B8", 8, "Tier B"), ("A7", 7, "Tier A"), ("A9", 9, "Tier A"), ("A8", 8, "Tier A")):
        _job(name, fit=fit, brief=tier)
    items, summary = _plan(_profile(select={}, stages=[{"stage": "apply_fill", "max_items": 2}]))
    assert [(i["company"], i["decision"]) for i in items] == [
        ("A9", "selected"), ("A8", "selected"), ("A7", "cap_reached"), ("B8", "cap_reached")]
    assert summary["apply_fill"]["cap_reached"] == 2


def test_senior_titles_are_always_dropped_and_plans_are_deterministic():
    _job("Seniorco", role="Senior Engineer", brief="Tier A")
    _job("Aaa", brief="Tier A")
    _job("Bbb", brief="Tier A")
    first, _ = _plan(_profile())
    second, _ = _plan(_profile())
    assert first == second
    assert _by_company(first)["Seniorco"]["reason"] == "senior_title"


def test_min_fit_by_tier_title_filters_and_busy_dossiers():
    keep = _job("Keep", brief="Tier A", fit=8)
    _job("Intern", role="Engineering Intern", brief="Tier A")
    busy = _job("Busy", brief="Tier A")
    items, _ = _plan(_profile(select={"min_fit": {"A": 8, "default": 9}, "title_exclude": ["intern"]}),
                     busy={busy.id})
    rows = _by_company(items)
    assert rows["Keep"]["ref_id"] == keep.id and rows["Keep"]["decision"] == "selected"
    assert rows["Intern"]["reason"] == "title_excluded"
    assert rows["Busy"]["reason"] == "run_active"


def test_years_required_is_read_from_the_jd_only_when_configured():
    _job("Vet", brief="Tier A")
    items, _ = _plan(_profile(select={"max_years_required": 3}), years=lambda _id: 7)
    assert items[0]["reason"] == "too_much_experience" and items[0]["inputs"]["years_required"] == 7
    items, _ = _plan(_profile(select={"max_years_required": 3}), years=lambda _id: None)
    assert items[0]["decision"] == "selected"
    assert planner.years_required("You have 7+ years of Python and 2 years of Go") == 7
    assert planner.years_required("no experience stated") is None


def test_onsite_roles_only_in_listed_countries():
    _job("Toronto", work_mode="On-site", location="Toronto, Canada", brief="Tier A")
    _job("Berlin", work_mode="On-site", location="Berlin, Germany", brief="Tier A")
    items, _ = _plan(_profile(select={"onsite_countries": ["CA", "US"]}))
    rows = _by_company(items)
    assert rows["Toronto"]["decision"] == "selected"
    assert rows["Berlin"]["reason"] == "onsite_country_out"


def test_small_only_sets_big_employers_aside_by_name():
    for name in ("Google", "Google Cloud", "Tinyco"):
        _job(name, brief="Tier A")
    items, _ = _plan(_profile(select={"company_size": "small_only"}))
    rows = _by_company(items)
    assert rows["Google"]["reason"] == "big_company_excluded"
    assert rows["Google Cloud"]["reason"] == "big_company_excluded"
    assert rows["Tinyco"]["decision"] == "selected" and rows["Tinyco"]["inputs"]["big_company"] is False


# --- run log and dispatch ------------------------------------------------------------


def test_a_dry_run_logs_every_decision_and_queues_nothing(monkeypatch):
    _job("Good", brief="Tier A")
    _job("Bad", fit=3, brief="Tier A")
    monkeypatch.setattr(workflows, "start", lambda *a, **k: pytest.fail("a dry run must not start work"))
    run = profile_runner.start(profiles.save_profile(_profile()))
    assert run["status"] == "planned" and run["dry_run"] is True
    described = profile_runner.describe(run["id"])
    assert [(i["company"], i["decision"], i["outcome"]) for i in described["items"]] == [
        ("Good", "selected", ""), ("Bad", "excluded", "")]
    assert described["snapshot"]["name"] == "apply-tier-a" and described["profile_version"] == 1


def test_dispatch_routes_each_stage_to_its_existing_executor(monkeypatch):
    fill = _job("Fill", brief="Tier A", status="applying")
    research = _job("Research", status="discovered", fit=8, brief="Tier A")
    started = []
    monkeypatch.setattr(workflows, "start", lambda job_id, goal, retry=None, exclude=None:
                        started.append((job_id, goal, exclude)) or {"id": "wf1"})
    profile = _profile(dry_run=False, select={}, stages=[
        {"stage": "research", "max_items": 3}, {"stage": "apply_fill", "max_items": 3, "exclude_agents": ["gemini"]}])
    run = profile_runner.start(profiles.save_profile(profile))
    assert run["status"] == "dispatched" and run["counters"] == {"queued": 2, "failed_or_refused": 0}
    # Already researched (brief + fit), so only the form stage runs, not research again.
    assert started == [(fill.id, "fill", ["gemini"])]
    packet = store.list_runs(research.id)
    assert len(packet) == 1 and packet[0].pipeline == "packet"
    outcomes = {i["stage"]: (i["outcome"], bool(i["child_ref"])) for i in profiles.list_items(run["id"])}
    assert outcomes == {"research": ("queued", True), "apply_fill": ("queued", True)}


def test_apply_fill_researches_first_only_when_the_dossier_has_no_brief(monkeypatch):
    bare = _job("Bare", status="applying")
    started = []
    monkeypatch.setattr(workflows, "start", lambda job_id, goal, retry=None, exclude=None:
                        started.append(goal) or {"id": "wf1"})
    item = {"stage": "apply_fill", "ref_id": bare.id}
    assert profile_runner._dispatch_item(item, profiles.Stage(stage="apply_fill", max_items=1))[0] == "queued"
    assert started == ["prepare"]


def test_outreach_draft_queues_one_outreach_run_per_dossier():
    job = _job("Reach", brief="Tier A")
    item = {"stage": "outreach_draft", "ref_id": job.id}
    stage = profiles.Stage(stage="outreach_draft", max_items=1)
    assert profile_runner._dispatch_item(item, stage)[0] == "queued"
    assert profile_runner._dispatch_item(item, stage)[0] == "skipped"
    runs = store.list_runs(job.id)
    assert [r.pipeline for r in runs] == ["outreach"]
    assert runs[0].steps and list(runs[0].steps) == ["claim", "people", "outreach_draft", "email_draft"]


def test_a_disabled_or_dry_profile_never_dispatches(monkeypatch):
    _job("Good", brief="Tier A")
    monkeypatch.setattr(workflows, "start", lambda *a, **k: pytest.fail("must not start"))
    for over in ({"enabled": False, "dry_run": False}, {"dry_run": True}):
        assert profile_runner.start(profiles.save_profile(_profile(**over)))["status"] == "planned"


def test_budget_and_consecutive_refusals_stop_the_run(monkeypatch):
    for name in ("A1", "A2x", "A3", "A4"):
        _job(name, brief="Tier A")

    def refuse(*_a, **_k):
        raise ValueError("Dossier is closed or already applied")

    monkeypatch.setattr(workflows, "start", refuse)
    profile = _profile(dry_run=False, stop_when={"consecutive_failures": 2})
    run = profile_runner.start(profiles.save_profile(profile))
    assert run["status"] == "stopped" and "2 items in a row" in run["stop_reason"]
    assert [i["outcome"] for i in profiles.list_items(run["id"])] == ["refused", "refused", "", ""]

    monkeypatch.setattr(workflows, "start", lambda *a, **k: {"id": "wf"})
    capped = _profile(name="capped-run", dry_run=False, budget={"max_agent_runs": 1})
    run = profile_runner.start(profiles.save_profile(capped))
    assert [i["outcome"] for i in profiles.list_items(run["id"])] == ["queued", "skipped", "skipped", "skipped"]


def test_discover_stage_enqueues_the_code_task_once():
    profile = RunProfile.model_validate({
        "name": "discover-day", "dry_run": False, "sources": ["remote_boards"],
        "stages": [{"stage": "discover", "max_items": 10}]})
    run = profile_runner.start(profiles.save_profile(profile))
    assert [i["outcome"] for i in profiles.list_items(run["id"])] == ["queued"]
    again = profile_runner.start(profiles.save_profile(profile))
    assert [i["outcome"] for i in profiles.list_items(again["id"])] == ["skipped"]
    assert tasks.REMOTE_BOARDS == "remote_boards"


# --- routes --------------------------------------------------------------------------


def test_routes_save_plan_and_read_back(client, monkeypatch):
    _job("Good", brief="Tier A")
    body = _profile().model_dump(mode="json")
    assert client.put("/api/pipeline/profiles/apply-tier-a", json=body).status_code == 403
    assert client.put("/api/pipeline/profiles/other-name", json=body, headers=HEADERS).status_code == 422
    saved = client.put("/api/pipeline/profiles/apply-tier-a", json=body, headers=HEADERS).json()
    assert saved["version"] == 1 and saved["dry_run"] is True
    bad = client.put("/api/pipeline/profiles/apply-tier-a", json={**body, "stages": []}, headers=HEADERS)
    assert bad.status_code == 422
    planned = client.post("/api/pipeline/profiles/apply-tier-a/plan", headers=HEADERS).json()
    assert planned["status"] == "planned" and planned["items"][0]["decision"] == "selected"
    monkeypatch.setattr(workflows, "start", lambda *a, **k: pytest.fail("run follows the profile's dry_run"))
    run = client.post("/api/pipeline/profiles/apply-tier-a/runs", headers=HEADERS).json()
    assert run["dry_run"] is True and run["status"] == "planned"
    assert len(client.get("/api/pipeline/profile-runs", params={"profile": "apply-tier-a"}).json()) == 2
    assert client.get(f"/api/pipeline/profile-runs/{run['id']}").json()["items"]
    assert client.get("/api/pipeline/profiles/missing").status_code == 404
    assert client.get("/api/pipeline/profile-runs/missing").status_code == 404
    assert client.get("/api/pipeline/profiles/apply-tier-a/versions").json()[0]["version"] == 1
    assert "stages" in client.get("/api/pipeline/profile-schema").json()["properties"]


def test_run_route_can_override_dry_run_to_dispatch(client, monkeypatch):
    _job("Good", brief="Tier A")
    started = []
    monkeypatch.setattr(workflows, "start", lambda job_id, goal, retry=None, exclude=None:
                        started.append(job_id) or {"id": "wf"})
    client.put("/api/pipeline/profiles/apply-tier-a", json=_profile().model_dump(mode="json"), headers=HEADERS)
    run = client.post("/api/pipeline/profiles/apply-tier-a/runs", json={"dry_run": False}, headers=HEADERS).json()
    assert run["status"] == "dispatched" and len(started) == 1


# --- schedules -----------------------------------------------------------------------

from datetime import datetime, timezone  # noqa: E402


def _scheduled(**over):
    return _profile(schedule={"days": ["tue"], "at": "10:00", "tz": "UTC"}, **over)


def _utc(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=timezone.utc)  # 2026-12-01 is a Tuesday


def test_is_due_waits_for_the_slot_the_day_and_runs_once():
    profile = _scheduled()
    assert not profile_runner.is_due(profile, _utc(1, 9, 59))
    assert profile_runner.is_due(profile, _utc(1, 10, 0))
    assert profile_runner.is_due(profile, _utc(1, 23, 0))  # a missed slot still fires today
    assert not profile_runner.is_due(profile, _utc(2, 10, 0))  # Wednesday
    assert not profile_runner.is_due(profile, _utc(1, 10, 5), last_scheduled=_utc(1, 10, 1).isoformat())
    assert profile_runner.is_due(profile, _utc(8, 10, 0), last_scheduled=_utc(1, 10, 1).isoformat())
    assert not profile_runner.is_due(_scheduled(enabled=False), _utc(1, 10, 0))
    assert not profile_runner.is_due(_profile(), _utc(1, 10, 0))  # no schedule
    assert not profile_runner.is_due(_profile(schedule={"days": ["tue"], "tz": "Nope/Zone"}), _utc(1, 10, 0))


def test_run_due_fires_a_slot_once_and_logs_it_as_scheduled():
    _job("Good", brief="Tier A")
    profiles.save_profile(_scheduled())
    assert len(profile_runner.run_due(_utc(1, 9, 0))) == 0
    first = profile_runner.run_due(_utc(1, 10, 30))
    assert [r["trigger"] for r in first] == ["schedule"] and first[0]["status"] == "planned"
    assert profile_runner.run_due(_utc(1, 11, 0)) == []
    assert len(profile_runner.run_due(_utc(8, 10, 30))) == 1
