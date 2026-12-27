"""Jobright collector: parsing a saved browser dump, screening, dedupe, the cap and the cycle.

Fixtures are synthetic (tests/fixtures/jobright). No browser and no network: the cycle runs
with a fake API and a fake browser that only returns a RESULT."""
import importlib.util
import json
import shutil
from argparse import Namespace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from app import jobright as jb

FIXTURES = Path(__file__).parent / "fixtures" / "jobright"
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "jobright_collect.py"
spec = importlib.util.spec_from_file_location("jobright_collect", SCRIPT)
collect = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collect)

NOW = datetime(2026, 12, 27, 18, 0, tzinfo=timezone.utc)
S = jb.Settings()
DOSSIERS = [
    {"id": "d-ember", "company": "Ember Labs", "role": "Product Engineer", "status": "discovered",
     "job_url": "https://jobs.ashbyhq.com/ember/1111"},
]


@pytest.fixture(autouse=True)
def paths(monkeypatch, tmp_path):
    monkeypatch.setattr(jb, "LOG_DIR", tmp_path)
    monkeypatch.setattr(jb, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(jb, "EVENTS_PATH", tmp_path / "events.jsonl")
    monkeypatch.setattr(jb, "DUMP_PATH", tmp_path / "raw.json")
    monkeypatch.setattr(jb, "LAST_PATH", tmp_path / "last.json")
    monkeypatch.setattr(jb, "SHOTS_DIR", tmp_path / "shots")
    return tmp_path


def dump():
    return json.loads((FIXTURES / "dump.json").read_text())


def by_company(jobs, company, role=None):
    return next(j for j in jobs if j["company"] == company and (role is None or j["role"] == role))


# --- parsing ---------------------------------------------------------------------------


def test_feed_wrapper_and_job_page_merge_into_one_clean_listing():
    jobs = jb.jobs_from_dump(dump(), NOW)
    acme = by_company(jobs, "Acme Robotics", "Software Engineer")
    assert acme["jobright_id"] == "jr-acme-1"
    assert acme["location"] == "Remote, United States"
    assert acme["match_score"] == 81
    assert acme["posted"] == "2026-12-24"
    assert acme["seniority"] == "Entry Level"
    # Jobright tracking is stripped and the Greenhouse host is the employer's own.
    assert acme["apply_url"] == "https://job-boards.greenhouse.io/acmerobotics/jobs/4001"
    # The job page adds the full description: responsibilities and qualifications.
    assert "Ship backend features for robot fleets" in acme["jd_text"]
    assert "1+ years building web services" in acme["jd_text"]


def test_flight_data_and_browser_redirect_give_the_description_and_employer_link():
    harbor = by_company(jb.jobs_from_dump(dump(), NOW), "Harbor Cloud")
    assert "Keep deploys fast" in harbor["jd_text"] and "<li>" not in harbor["jd_text"]
    assert harbor["apply_url"] == "https://jobs.lever.co/harborcloud/9f1c2"
    assert harbor["posted"] == "2026-12-24"  # "3 days ago"


def test_feed_card_is_the_last_resort_and_never_duplicates_a_json_job():
    jobs = jb.jobs_from_dump(dump(), NOW)
    iris = by_company(jobs, "Iris Systems")
    assert iris["data_from"] == "card" and iris["role"] == "Junior Software Engineer"
    assert iris["match_score"] == 92 and "remote" in iris["location"].lower()
    assert len([j for j in jobs if j["jobright_id"] == "jr-acme-1"]) == 1


def test_bare_job_dicts_in_next_data_are_found():
    data = {"props": {"pageProps": {"initialJobs": [
        {"id": "x1", "title": "Backend Engineer", "companyName": "Kite", "location": "Remote - US",
         "postedDate": "2026-12-20", "matchScore": 77, "applyUrl": "https://jobs.ashbyhq.com/kite/77?src=jobright"}]}}}
    jobs = jb.jobs_from_dump({"next_data": data}, NOW)
    assert jobs[0]["company"] == "Kite" and jobs[0]["match_score"] == 77
    assert jobs[0]["apply_url"] == "https://jobs.ashbyhq.com/kite/77"


def test_apply_url_never_returns_a_jobright_page_but_reads_an_embedded_target():
    assert jb.apply_url({"applyLink": "https://jobright.ai/jobs/apply/1"}) == ""
    assert jb.apply_url({"applyLink": "https://jobright.ai/r?url=https%3A%2F%2Fjobs.lever.co%2Fa%2Fb"}) == "https://jobs.lever.co/a/b"
    # Identity parameters survive.
    assert jb.clean_apply_url("https://acme.com/careers?gh_jid=55&utm_medium=x") == "https://acme.com/careers?gh_jid=55"


@pytest.mark.parametrize("value,expected", [
    ("2026-12-01T08:00:00Z", "2026-12-01"), (1766534400000, "2025-12-24"), ("1 week ago", "2026-12-20"),
    ("Just now", "2026-12-27"), ("", ""), ("sometime", ""),
])
def test_posted_date(value, expected):
    assert jb.posted_date(value, NOW) == expected


def test_json_objects_in_text_blob():
    blob = 'junk {"a":{"b":1},"jobId":"z","jobTitle":"T"} more {"jobId": "y", "title": "U"}'
    assert [o["jobId"] for o in jb.json_objects_in(blob)] == ["z", "y"]


# --- screening and dedupe ----------------------------------------------------------------


def test_plan_captures_clear_fits_and_gives_a_reason_for_every_drop():
    decisions = jb.plan(jb.jobs_from_dump(dump(), NOW), DOSSIERS, NOW, S, cap=50)
    got = {(d["job"]["company"], d["job"]["role"]): (d["action"], d["reason"]) for d in decisions}
    assert got[("Acme Robotics", "Software Engineer")] == ("capture", "")
    assert got[("Harbor Cloud", "Platform Engineer")] == ("capture", "")
    assert got[("Iris Systems", "Junior Software Engineer")] == ("capture", "")
    assert got[("Bluefin Data", "Senior Backend Engineer")][1].startswith("senior")
    assert got[("Talent Partners Staffing", "Full Stack Developer")][1] == "staffing firm or reseller"
    assert got[("Cedar Health", "Backend Engineer")][1] == "hybrid"
    assert got[("Dovetail", "Software Engineer")][1] == "outside the US"
    assert got[("Ember Labs", "Full Stack Engineer")][1] == "already a dossier (apply url)"
    assert got[("Fjord AI", "AI Engineer")][1] == "posted 42 days ago"
    assert got[("Acme Robotics", "Backend Engineer")][1] == "second role at the same company this run"
    assert got[("Granite Pay", "Software Engineer II")][1] == "tier drop (canada only)"


def test_dedupe_by_company_and_role_and_applied_company():
    job = by_company(jb.jobs_from_dump(dump(), NOW), "Acme Robotics", "Software Engineer")
    same_role = [{"company": "Acme Robotics Inc", "role": "Software Engineer (Remote)", "status": "skipped",
                  "job_url": "https://www.linkedin.com/jobs/view/1"}]
    assert jb.plan([job], same_role, NOW, S, cap=5)[0]["reason"] == "already a dossier (company and role)"
    applied = [{"company": "Acme Robotics", "role": "Data Engineer", "status": "applied", "job_url": "https://x.com/1"}]
    assert jb.plan([job], applied, NOW, S, cap=5)[0]["reason"] == "already applied at this company"
    tracked = [{"company": "Acme Robotics", "role": "Data Engineer", "status": "researching", "job_url": "https://x.com/1"}]
    assert jb.plan([job], tracked, NOW, S, cap=5)[0]["reason"] == "company already tracked"
    by_id = [{"company": "Other", "role": "x", "status": "discovered", "job_url": "https://jobright.ai/jobs/info/jr-acme-1"}]
    assert jb.plan([job], by_id, NOW, S, cap=5)[0]["reason"] == "already a dossier (jobright id)"


def test_cap_limits_captures_and_the_rest_wait():
    decisions = jb.plan(jb.jobs_from_dump(dump(), NOW), DOSSIERS, NOW, S, cap=1)
    assert [d["job"]["company"] for d in decisions if d["action"] == "capture"] == ["Acme Robotics"]
    assert {d["job"]["company"] for d in decisions if d["action"] == "over_cap"} == {"Harbor Cloud", "Iris Systems"}


# --- pacing and state -------------------------------------------------------------------


def test_settings_from_env_and_bad_values_fall_back():
    s = jb.Settings.from_env({"JM_JOBRIGHT_DAILY_CAP": "20", "JM_JOBRIGHT_INTERVAL_H": "3", "JM_JOBRIGHT_PER_RUN": "x"})
    assert (s.daily_cap, s.interval_hours, s.per_run) == (20, 3.0, 25)


def test_may_run_honors_interval_cap_and_stop_flag():
    state = jb.empty_state()
    assert jb.may_run(state, NOW, S) == (True, "")
    state = jb.record_run(state, NOW, captured=10)
    ok, why = jb.may_run(state, NOW + timedelta(hours=1), S)
    assert not ok and "not due" in why
    assert jb.may_run(state, NOW + timedelta(hours=6), S)[0]
    state["captured_today"] = 50
    assert "daily cap" in jb.may_run(state, NOW + timedelta(hours=6), S)[1]
    state = jb.block(jb.empty_state(), "login", "redirected to /login", NOW, S)
    assert "needs Harsh login" in jb.may_run(state, NOW, S)[1]
    assert jb.may_run(state, NOW + timedelta(hours=13), S)[0]  # retries on its own later
    assert jb.may_run(jb.clear(state), NOW, S)[0]


# --- the cycle --------------------------------------------------------------------------


class FakeAPI:
    def __init__(self, dossiers=DOSSIERS, down=False):
        self.dossiers, self.down = dossiers, down
        self.research, self.promoted, self.patched, self.kicked = [], [], [], 0

    def handler(self, request: httpx.Request):
        if self.down:
            raise httpx.ConnectError("down")
        path = request.url.path
        if request.method == "GET" and path == "/api/jobs":
            return httpx.Response(200, json=self.dossiers)
        if request.method == "POST" and path == "/api/research":
            body = json.loads(request.content)
            self.research.append(body)
            item = {"id": f"r{len(self.research)}", "tier": "A2", "tracked_dossier": None, **body}
            return httpx.Response(201, json={"created": True, "item": item})
        if request.method == "POST" and path.endswith("/promote"):
            self.promoted.append(path)
            return httpx.Response(200, json={"dossier_id": f"d{len(self.promoted)}", "created": True})
        if request.method == "PATCH":
            self.patched.append((path, json.loads(request.content)))
            return httpx.Response(200, json={})
        if path == "/api/pipeline/reconciler/run":
            self.kicked += 1
            return httpx.Response(200, json={})
        return httpx.Response(404)

    def client(self):
        return httpx.Client(base_url="http://vps", transport=httpx.MockTransport(self.handler))


def browser_writing(fixture, kind="ok"):
    def run(script):
        assert "jobright.ai" in script and "__DUMP__" not in script
        target = json.loads(script.split("const DUMP = ", 1)[1].split(";\n", 1)[0])
        shutil.copy(FIXTURES / fixture, target)
        return {"kind": kind, "detail": "fake"}
    return run


def args(**kw):
    return Namespace(**{"dry_run": False, "force": False, "from_file": None, **kw})


def test_live_cycle_stages_promotes_patches_apply_url_and_kicks_research():
    fake = FakeAPI()
    out = collect.cycle(args(), S, NOW, http_factory=fake.client, browser=browser_writing("dump.json"))
    assert out["captured"] == 3 and fake.kicked == 1
    assert {b["company"] for b in fake.research} == {"Acme Robotics", "Harbor Cloud", "Iris Systems"}
    assert all(b["source"] == "jobright" for b in fake.research)
    acme = next(b for b in fake.research if b["company"] == "Acme Robotics")
    assert acme["url"] == "https://job-boards.greenhouse.io/acmerobotics/jobs/4001"
    assert "Jobright match 81%" in acme["notes"]
    iris = next(b for b in fake.research if b["company"] == "Iris Systems")
    assert iris["url"] == "https://jobright.ai/jobs/info/card-iris"  # no employer link yet
    assert ("/api/jobs/d1", {"apply_url": "https://job-boards.greenhouse.io/acmerobotics/jobs/4001"}) in fake.patched
    state = jb.load_state()
    assert state["captured_today"] == 3 and "jr-bluefin" in state["seen_ids"]
    assert "card-iris" in state["seen_ids"]  # captured, so never again
    # The next cycle is not due yet.
    assert collect.cycle(args(), S, NOW + timedelta(minutes=15), http_factory=fake.client,
                         browser=browser_writing("dump.json"))["action"] == "wait"


def test_dry_run_writes_nothing_to_the_api_and_does_not_use_the_cap():
    fake = FakeAPI()
    out = collect.cycle(args(dry_run=True), S, NOW, http_factory=fake.client, browser=browser_writing("dump.json"))
    assert out["capture"] == 3 and out["captured"] == 0
    assert fake.research == [] and fake.promoted == [] and fake.kicked == 0
    state = jb.load_state()
    assert state["captured_today"] == 0 and state["seen_ids"] == [] and state["last_run"]
    last = json.loads(jb.LAST_PATH.read_text())
    assert {r["action"] for r in last} == {"capture", "drop"} and all("jd_text" not in r for r in last)


def test_replay_from_file_needs_no_browser(paths):
    fake = FakeAPI()
    def no_browser(script):
        raise AssertionError("browser must not run")
    out = collect.cycle(args(dry_run=True, from_file=str(FIXTURES / "dump.json")), S, NOW,
                        http_factory=fake.client, browser=no_browser)
    assert out["capture"] == 3 and not jb.STATE_PATH.exists()


@pytest.mark.parametrize("kind,reason", [("login", "needs Harsh login"), ("captcha", "CAPTCHA on Jobright, needs Harsh")])
def test_login_wall_or_captcha_stops_and_blocks_later_runs(kind, reason):
    fake = FakeAPI()
    out = collect.cycle(args(), S, NOW, http_factory=fake.client, browser=lambda s: {"kind": kind, "detail": "wall"})
    assert out["action"] == "stop" and out["reason"] == reason and fake.research == []
    nxt = collect.cycle(args(force=True), S, NOW + timedelta(hours=1), http_factory=fake.client,
                        browser=lambda s: pytest.fail("must not open Jobright while stopped"))
    assert nxt["action"] == "wait" and reason in nxt["reason"]


def test_layout_change_is_logged_not_a_crash():
    fake = FakeAPI()
    out = collect.cycle(args(), S, NOW, http_factory=fake.client, browser=browser_writing("layout_changed.json", "selector"))
    assert out["feed"] == 0 and out["captured"] == 0
    assert jb.load_state()["selector_streak"] == 1
    events = [json.loads(line) for line in jb.EVENTS_PATH.read_text().splitlines()]
    assert any(e["kind"] == "selector" and e["errors"] for e in events)


def test_empty_feed_is_quiet(paths):
    (paths / "empty.json").write_text(json.dumps({"feed_api": [], "cards": [], "details": {}, "errors": []}))
    fake = FakeAPI()
    def run(script):
        shutil.copy(paths / "empty.json", jb.DUMP_PATH)
        return {"kind": "empty", "detail": "the feed is empty"}
    out = collect.cycle(args(), S, NOW, http_factory=fake.client, browser=run)
    assert out["kind"] == "empty" and out["feed"] == 0 and jb.load_state()["selector_streak"] == 0


def test_api_down_never_opens_jobright():
    fake = FakeAPI(down=True)
    out = collect.cycle(args(), S, NOW, http_factory=fake.client, browser=lambda s: pytest.fail("no browser without dedupe"))
    assert out["kind"] == "api_down"


def test_browser_script_has_no_placeholders_left():
    script = collect.browser_script(Path("/tmp/x.json"), 10, ["a", "b"], Path("/tmp/s.png"))
    assert "__" not in script.replace("__NEXT_DATA__", "").replace("__next_f", "")
    assert 'const KNOWN = new Set(["a", "b"]);' in script


def test_parse_result_reads_the_last_result_line():
    assert collect.parse_result('noise\nRESULT{"kind":"ok","detail":"x"}\n[3 "jobright collector" finished]')["kind"] == "ok"
    assert collect.parse_result("Error: cannot connect")["kind"] == "ego_down"
