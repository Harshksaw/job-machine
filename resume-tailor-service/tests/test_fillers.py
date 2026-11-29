"""Quick fill: routing, payload, gates, result parsing and the never submit guarantee.

The ego-browser subprocess is always faked and every personal value here is synthetic."""
import json
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import fillers, job_store, search, session_store
from app.models import JobActivityInput, JobWorkspaceInput

ASHBY = "https://jobs.ashbyhq.com/acme/11111111-2222-3333-4444-555555555555"
SYNTHETIC = """# answers

| Label looks like | Answer |
|---|---|
| Legal first name, first name | Testy |
| Legal last name, last name | McTest |
| Preferred name, preferred first name | Testy |
| Email | testy@example.invalid |
| Phone | 5550100999. Set the calling-code control to Canada +1. |
| Residence country, country of residence | Canada |
| City, location | Sampletown, Ontario, Canada |
| LinkedIn | https://linkedin.com/in/testy-example |
| GitHub | https://github.com/testy-example |
| Website, portfolio, personal site | https://testy.example |
| Authorized to work in Canada, or in the current location | Yes |
| Need sponsorship now or in the future, any country | No. Standing answer. |
"""
PERSONAL = ("Testy", "McTest", "testy@example.invalid", "5550100999", "Sampletown",
            "testy-example", "testy.example")


@pytest.fixture
def store(monkeypatch, tmp_path):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(session_store, "STORE_PATH", tmp_path / "sessions.jsonl")
    return tmp_path


@pytest.fixture
def answers(tmp_path):
    path = tmp_path / "PERSONAL-ANSWERS.md"
    path.write_text(SYNTHETIC)
    return path


@pytest.fixture
def resume(tmp_path):
    path = tmp_path / "resume.pdf"
    path.write_bytes(b"%PDF-1.4 synthetic")
    return path


def _job(**over):
    data = {"company": "Acme", "role": "Software Engineer", "job_url": ASHBY, "status": "ready", "fit_score": 7}
    data.update(over)
    return job_store.add_job(JobWorkspaceInput(**data))


def _result(**over):
    data = {"quick_fill": 1, "ats": "ashby", "spaceId": 51, "url": ASHBY + "/application",
            "filled": [{"label": "Email", "field": "email"}, {"label": "Resume", "field": "resume"}],
            "blanks": [{"label": "What is your current age?", "reason": "voluntary self ID, left blank"}],
            "questions": [{"label": "Why Acme?", "required": True}], "errors": [], "captcha": True}
    data.update(over)
    return json.dumps(data)


class FakeRunner:
    def __init__(self, stdout="", returncode=0, raises=None):
        self.stdout, self.returncode, self.raises, self.calls = stdout, returncode, raises, []

    def __call__(self, cmd, **kwargs):
        self.calls.append((cmd, kwargs))
        if self.raises:
            raise self.raises
        return subprocess.CompletedProcess(cmd, self.returncode, stdout=self.stdout, stderr="boom")


# Routing

@pytest.mark.parametrize("url,ats", [
    (ASHBY, "ashby"),
    (ASHBY + "/application", "ashby"),
    ("https://boards.greenhouse.io/acme/jobs/123", "greenhouse"),
    ("https://job-boards.greenhouse.io/acme/jobs/123", "greenhouse"),
    ("https://jobs.lever.co/acme/abc-def", "lever"),
    ("https://wellfound.com/jobs/1-engineer", "unsupported"),
    ("https://himalayas.app/companies/acme/jobs/x", "unsupported"),
    ("https://acme.com/careers?gh_jid=123", "unsupported"),
    ("", "unsupported"),
])
def test_pick_filler_routes_by_host(url, ats):
    assert fillers.pick_filler(url) == ats


def test_form_url_points_at_the_form_once():
    assert fillers.form_url("ashby", ASHBY) == ASHBY + "/application"
    assert fillers.form_url("ashby", ASHBY + "/application/") == ASHBY + "/application"
    assert fillers.form_url("lever", "https://jobs.lever.co/acme/x") == "https://jobs.lever.co/acme/x/apply"
    gh = "https://job-boards.greenhouse.io/acme/jobs/123?gh_src=a"
    assert fillers.form_url("greenhouse", gh) == gh


# Payload

def test_payload_reads_the_answers_index(store, answers, resume):
    payload = fillers.build_payload(_job(), answers_path=answers, resume_path=resume)
    fields = payload["fields"]
    assert fields["full_name"] == "Testy McTest"
    assert fields["phone"] == "5550100999"
    assert fields["location"] == "Sampletown, Ontario, Canada"
    assert fields["authorized_canada"] == "Yes" and fields["sponsorship"] == "No"
    assert payload["url"] == ASHBY + "/application" and payload["resume"] == str(resume)
    assert payload["finish"] == "handoff" and payload["space_name"].startswith("quick fill Acme")


def test_payload_has_no_values_when_answers_file_is_missing(store, tmp_path, resume):
    payload = fillers.build_payload(_job(), answers_path=tmp_path / "nope.md", resume_path=resume)
    assert set(payload["fields"]) == set(fillers.FIELD_KEYS)
    assert all(value == "" for value in payload["fields"].values())
    script = fillers.script_text("ashby", payload)
    assert not any(value in script for value in PERSONAL)


def test_payload_drops_a_blank_row(store, tmp_path, resume):
    path = tmp_path / "a.md"
    path.write_text("| Email |  |\n| Phone | 5550100999 |\n")
    fields = fillers.build_payload(_job(), answers_path=path, resume_path=resume)["fields"]
    assert fields["email"] == "" and fields["phone"] == "5550100999"


def test_script_inlines_payload_before_engine_and_ats_body():
    text = fillers.script_text("ashby", {"ats": "ashby", "fields": {}})
    assert text.startswith("const PAYLOAD = {")
    assert text.index("function runQuickFill") < text.index("await runQuickFill(")
    with pytest.raises(ValueError):
        fillers.script_text("wellfound", {})


# Result parsing

def test_parse_result_reads_the_result_line_among_noise():
    out = "[ego-browser:notice] hi\n" + json.dumps({"quick_fill_space": 51}) + "\n" + _result() + "\n"
    result = fillers.parse_result(out)
    assert result["ok"] and result["spaceId"] == 51 and result["captcha"] is True
    assert result["questions"] == [{"label": "Why Acme?", "required": True}]


def test_parse_result_without_a_result_line():
    result = fillers.parse_result("garbage\n{not json\n")
    assert not result["ok"] and result["errors"] == ["script printed no result"]


def test_run_filler_timeout_keeps_the_space_id():
    runner = FakeRunner(raises=subprocess.TimeoutExpired(["ego-browser"], 90, output=json.dumps({"quick_fill_space": 9})))
    result = fillers.run_filler("ashby", {"ats": "ashby", "fields": {}}, runner=runner)
    assert result["spaceId"] == 9 and result["errors"] == ["timed out after 90s"] and not result["ok"]
    cmd, kwargs = runner.calls[0]
    assert cmd == ["ego-browser", "nodejs"] and kwargs["timeout"] == fillers.TIMEOUT_S


def test_run_filler_reads_the_result_from_stderr():
    class StderrRunner(FakeRunner):
        def __call__(self, cmd, **kwargs):
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr=_result())

    result = fillers.run_filler("ashby", {"ats": "ashby", "fields": {}}, runner=StderrRunner())
    assert result["ok"] and result["spaceId"] == 51


def test_run_filler_reports_a_failed_exit():
    result = fillers.run_filler("lever", {"ats": "lever", "fields": {}}, runner=FakeRunner(returncode=2))
    assert "ego-browser exited 2" in result["errors"] and not result["ok"]


def test_run_filler_without_ego_browser():
    result = fillers.run_filler("ashby", {"ats": "ashby", "fields": {}}, runner=FakeRunner(raises=FileNotFoundError()))
    assert result["errors"] == ["ego-browser is not installed"]


# Gates

def _refused(job_id, **kw):
    with pytest.raises(fillers.QuickFillRefused) as info:
        fillers.quick_fill(job_id, runner=FakeRunner(_result()), **kw)
    return str(info.value)


def test_refuses_an_applied_dossier(store):
    assert "already applied" in _refused(_job(status="applied").id)


def test_refuses_a_dossier_with_an_applied_event(store):
    job = _job()
    job_store.add_activity(job.id, JobActivityInput(kind="applied", title="Applied", session="x"))
    assert "already applied" in _refused(job.id)


def test_refuses_when_the_same_role_is_applied_on_another_dossier(store):
    _job(job_url="https://acme.com/careers/1", status="applied")
    assert "Same company and role" in _refused(_job().id)


def test_refuses_a_fresh_claim_by_another_session(store):
    job = _job()
    job_store.add_activity(job.id, JobActivityInput(title="Claimed by Cursor backlog", session="Cursor backlog"))
    assert "Claimed by Cursor backlog" in _refused(job.id)


def test_an_old_claim_does_not_block(store, answers, resume):
    job = _job()
    old = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
    job_store.add_activity(job.id, JobActivityInput(title="Claimed by Cursor", session="Cursor", occurred_at=old))
    result = fillers.quick_fill(job.id, runner=FakeRunner(_result()), answers_path=answers, resume_path=resume)
    assert result["status"] == "filled"


def test_unsupported_route_touches_nothing(store):
    job = _job(job_url="https://wellfound.com/jobs/1-engineer")
    runner = FakeRunner(_result())
    assert fillers.quick_fill(job.id, runner=runner)["status"] == "unsupported"
    assert runner.calls == [] and len(job_store.get_job(job.id).activities) == len(job.activities)


def test_unknown_job_raises_lookup(store):
    with pytest.raises(LookupError):
        fillers.quick_fill("0" * 32, runner=FakeRunner())


# Handoff

def test_quick_fill_claims_fills_and_saves_one_handoff(store, answers, resume):
    job = _job(apply_url=ASHBY)
    runner = FakeRunner(json.dumps({"quick_fill_space": 51}) + "\n" + _result())
    result = fillers.quick_fill(job.id, session="quick fill 2026-11-29", runner=runner,
                                answers_path=answers, resume_path=resume)
    assert result["status"] == "filled" and result["spaceId"] == 51 and result["ats"] == "ashby"
    stdin = runner.calls[0][1]["input"]
    assert "testy@example.invalid" in stdin  # values travel only on stdin

    saved = job_store.get_job(job.id)
    titles = [a.title for a in saved.activities]
    assert "Claimed by quick fill 2026-11-29" in titles
    handoffs = [a for a in saved.activities if a.title == fillers.HANDOFF_TITLE]
    assert len(handoffs) == 1
    detail = handoffs[0].detail
    assert "spaceId: 51" in detail and "Email (email)" in detail
    assert "Why Acme? [required]" in detail and "voluntary self ID" in detail
    assert "Captcha" in detail and "Not submitted" in detail
    assert not any(value in detail for value in PERSONAL)
    assert "space 51" in saved.next_action and "submit" in saved.next_action.lower()
    assert saved.status == "ready"


def test_quick_fill_lists_missing_answers(store, tmp_path, resume):
    job = _job()
    result = fillers.quick_fill(job.id, runner=FakeRunner(_result()), answers_path=tmp_path / "none.md",
                                resume_path=resume)
    assert set(result["missing_answers"]) == set(fillers.FIELD_KEYS)


def test_failed_fill_still_logs_the_handoff(store, answers, resume):
    job = _job()
    result = fillers.quick_fill(job.id, runner=FakeRunner(returncode=1), answers_path=answers, resume_path=resume)
    assert result["status"] == "error"
    saved = job_store.get_job(job.id)
    assert any(a.title == fillers.HANDOFF_TITLE for a in saved.activities)
    assert saved.next_action == job.next_action  # no space to point at


# Never submit

def _without_safe_click(source: str) -> str:
    start = source.find("async function safeClick")
    if start < 0:
        return source
    end = source.index("\n}\n", start)
    return source[:start] + source[end:]


@pytest.mark.parametrize("path", sorted(fillers.SCRIPTS_DIR.glob("*.js")), ids=lambda p: p.name)
def test_scripts_never_click_or_send_a_submit(path):
    source = re.sub(r"^\s*//.*$", "", path.read_text(), flags=re.M)  # comments may name the bans
    outside = _without_safe_click(source)
    for pattern in (r"\.click\(", r"dblclick", r"mouse\.", r"\.press\(", r"requestSubmit", r"\.submit\(",
                    r"dispatchEvent", r"\bEnter\b", r"\.tap\("):
        assert not re.search(pattern, outside), f"{path.name} uses {pattern} outside safeClick"
    for call in re.findall(r"safeClick\(([^;]*)\)", source):
        assert not re.search(r"submit|apply|send", call, re.I), call


def test_safe_click_refuses_submit_words():
    source = (fillers.SCRIPTS_DIR / "common.js").read_text()
    body = source[source.index("async function safeClick"):]
    body = body[: body.index("\n}\n")]
    assert "SUBMIT_WORDS.test" in body and "throw" in body and body.rstrip().endswith("});")
    words = re.search(r"const SUBMIT_WORDS = /(.+)/i;", source).group(1)
    for text in ("Submit Application", "Apply", "Send", "Apply for this job", "Continue"):
        assert re.search(words, text, re.I), text


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_classifier_maps_standard_labels():
    common = (fillers.SCRIPTS_DIR / "common.js").read_text()
    probe = """
const F = {full_name:"N", first_name:"F", email:"E", phone:"P", location:"Town, Prov, Canada",
  country:"Canada", linkedin:"L", website:"W", github:"G", authorized_canada:"Yes", sponsorship:"No"};
const cases = [["Name","text"],["Email","text"],["LinkedIn Profile","text"],
  ["Which country do you intend to work from?","combobox"],
  ["Will you now or in the future require sponsorship for employment visa status?","boolean"],
  ["Are you legally authorized to work in Canada?","boolean"],
  ["Are you authorized to work in the United States?","boolean"],
  ["Describe a hard problem","textarea"],["What is your gender identity?","radio"],
  ["Location (City)","combobox"],["GitHub or personal website","text"],["Current company","text"]];
console.log(JSON.stringify(cases.map(([l,k]) => classify(l,k,F))));
"""
    script = "const PAYLOAD = {fields:{}};\n" + common + probe
    out = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    assert [g and g.get("field") for g in got] == [
        "full_name", "email", "linkedin", "country", "sponsorship", "authorized_canada",
        None, None, None, "location", "website", None]
    assert got[4]["value"] == "No" and got[5]["value"] == "Yes"
    assert "skip" in got[6] and "skip" in got[8] and got[7] is None and got[11] is None
    assert got[9]["search"] == "Town"


# Endpoint

def _client():
    app = FastAPI()
    app.include_router(search.router)
    return TestClient(app)


def test_endpoint_requires_the_dashboard_header(store):
    assert _client().post(f"/api/jobs/{'a' * 32}/quick-fill").status_code == 403


def test_endpoint_maps_errors(store, monkeypatch):
    client = _client()
    headers = {"X-Job-Machine": "dashboard"}
    assert client.post(f"/api/jobs/{'a' * 32}/quick-fill", headers=headers).status_code == 404
    job = _job(status="applied")
    response = client.post(f"/api/jobs/{job.id}/quick-fill", headers=headers)
    assert response.status_code == 409 and "already applied" in response.json()["detail"]


def test_endpoint_returns_the_result(store, monkeypatch):
    seen = {}

    def fake(job_id, *, session, finish):
        seen.update(job_id=job_id, session=session, finish=finish)
        return {"status": "filled", "spaceId": 3}

    monkeypatch.setattr(fillers, "quick_fill", fake)
    response = _client().post(f"/api/jobs/{'b' * 32}/quick-fill", headers={"X-Job-Machine": "dashboard"},
                              json={"session": "quick fill test"})
    assert response.status_code == 200 and response.json() == {"status": "filled", "spaceId": 3}
    assert seen == {"job_id": "b" * 32, "session": "quick fill test", "finish": "handoff"}
