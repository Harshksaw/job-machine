"""Quick fill: routing, payload, gates, result parsing and the never submit guarantee.

The ego-browser subprocess is always faked and every personal value here is synthetic."""
import json
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import fillers, job_store, search, session_store
from app.models import JobActivityInput, JobWorkspaceInput

FIXTURES = Path(__file__).parent / "fixtures" / "himalayas"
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
    ("https://wellfound.com/jobs/1-engineer", "wellfound"),
    ("https://www.wellfound.com/jobs/3118225-software-engineer?utm_source=x", "wellfound"),
    ("https://wellfound.com/company/acme/jobs", "unsupported"),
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
    assert fillers.form_url("wellfound", "https://wellfound.com/jobs/1-eng?utm_source=x") == "https://wellfound.com/jobs/1-eng"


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
        fillers.script_text("workable", {})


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
    job = _job(job_url="https://www.linkedin.com/jobs/view/1234567890")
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
    """The source minus the two guarded click functions, the only places a click may live."""
    for name in ("async function safeClick", "async function clickApplyOpener"):
        start = source.find(name)
        if start >= 0:
            end = source.index("\n}\n", start)
            source = source[:start] + source[end:]
    return source


@pytest.mark.parametrize("path", sorted(fillers.SCRIPTS_DIR.glob("*.js")), ids=lambda p: p.name)
def test_scripts_never_click_or_send_a_submit(path):
    source = re.sub(r"^\s*//.*$", "", path.read_text(), flags=re.M)  # comments may name the bans
    outside = _without_safe_click(source)
    for pattern in (r"\.click\(", r"dblclick", r"mouse\.", r"\.press\(", r"requestSubmit", r"\.submit\(",
                    r"dispatchEvent", r"\bEnter\b", r"\.tap\("):
        assert not re.search(pattern, outside), f"{path.name} uses {pattern} outside safeClick"
    for call in re.findall(r"safeClick\(([^;]*)\)", source):
        assert not re.search(r"submit|apply|send", call, re.I), call
    # The opener is used only by Wellfound, only on the page level Apply button.
    for call in re.findall(r"(?<!function )clickApplyOpener\(([^;]*)\)", source):
        assert path.name == "wellfound.js" and call.strip() == "page, WF_OPENER", call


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
  ["Location (City)","combobox"],["GitHub or personal website","text"],["Current company","text"],
  ["Will you now, or in the future, require sponsorship to legally work in Canada (e.g., work permit)?","combobox"]];
console.log(JSON.stringify(cases.map(([l,k]) => classify(l,k,F))));
"""
    script = "const PAYLOAD = {fields:{}};\n" + common + probe
    out = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    assert [g and g.get("field") for g in got] == [
        "full_name", "email", "linkedin", "country", "sponsorship", "authorized_canada",
        None, None, None, "location", "website", None, "sponsorship"]
    assert got[4]["value"] == "No" and got[5]["value"] == "Yes" and got[12]["value"] == "No"
    assert "skip" in got[6] and "skip" in got[8] and got[7] is None and got[11] is None
    assert got[9]["search"] == "Town"



@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_classifier_answers_self_id_from_the_standing_demographics():
    common = (fillers.SCRIPTS_DIR / "common.js").read_text()
    probe = """
const opts = (...t) => t.map(text => ({text}));
const cases = [
  ["Gender", "select", opts("Female", "Male", "Decline to self identify")],
  ["Are you Hispanic/Latino?", "select", opts("Yes", "No", "Decline")],
  ["Please identify your race", "select", opts("White", "Asian (Not Hispanic or Latino)", "Black")],
  ["Veteran Status", "select", opts("I am a protected veteran", "I am not a protected veteran")],
  ["Disability status", "radio", opts("Yes", "No", "I do not wish to answer")],
  ["Sexual orientation", "select", opts("Straight", "Gay")],
  ["Gender", "text", []]];
console.log(JSON.stringify(cases.map(([l,k,o]) => classify(l,k,{},o))));
"""
    demo = {"gender": "Male", "hispanic": "No", "race": "Asian",
            "veteran": "I am not a protected veteran", "disability": "Prefer not to answer"}
    script = f"const PAYLOAD = {{fields:{{}}, standing:{{demographics:{json.dumps(demo)}}}}};\n" + common + probe
    out = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    assert [g.get("value") for g in got[:5]] == [
        "Male", "No", "Asian (Not Hispanic or Latino)", "I am not a protected veteran", "I do not wish to answer"]
    assert "skip" in got[5] and "skip" in got[6]


def test_demographics_come_from_the_local_standing_rules(tmp_path):
    path = tmp_path / "answers.md"
    path.write_text("## Standing rules\n\n```\ngender: Male\nrace: Asian\nsalary_small: 1\n```\n")
    assert fillers.demographics(path) == {"gender": "Male", "race": "Asian"}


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


# Wellfound: the apply panel opener and the send button it must never reach

_FAKE_DOM = """
function makeEl(spec) {
  const el = {
    tagName: spec.tag || "BUTTON", innerText: spec.text || "", value: "", disabled: !!spec.disabled,
    offsetParent: spec.hidden ? null : {}, attrs: Object.assign({}, spec.attrs || {}),
    getClientRects() { return spec.hidden ? [] : [{}]; },
    getAttribute(n) { return n in this.attrs ? this.attrs[n] : null; },
    hasAttribute(n) { return n in this.attrs; },
    setAttribute(n, v) { this.attrs[n] = String(v); },
    removeAttribute(n) { delete this.attrs[n]; },
    closest(sel) { return (spec.inside || []).some((s) => sel.split(",").map((x) => x.trim()).includes(s)) ? {} : null; },
  };
  return el;
}
function fakePage(specs) {
  const els = specs.map(makeEl);
  const clicks = [];
  globalThis.document = {
    querySelectorAll(sel) {
      if (sel === "[data-qf-opener]") return els.filter((e) => e.hasAttribute("data-qf-opener"));
      return els.filter((e) => e.match !== false);
    },
    querySelector(sel) {
      if (sel === '[data-qf-opener="1"]') return els.find((e) => e.attrs["data-qf-opener"] === "1") || null;
      return els[0] || null;
    },
  };
  return {
    clicks,
    evaluate: async (fn, arg) => fn(arg),
    click: async (css, opts) => { clicks.push(css); return { popups: [] }; },
  };
}
async function probe(specs, fn) {
  const page = fakePage(specs);
  try { await fn(page); return { ok: true, clicks: page.clicks }; }
  catch (error) { return { ok: false, error: String(error.message), clicks: page.clicks }; }
}
const cases = {
  opener_ok: [[{ text: "Apply", attrs: { type: "button" } }], "open"],
  opener_now: [[{ text: "Apply now", attrs: { type: "button" } }], "open"],
  opener_submit_type: [[{ text: "Apply", attrs: { type: "submit" } }], "open"],
  opener_no_type: [[{ text: "Apply" }], "open"],
  opener_in_form: [[{ text: "Apply", attrs: { type: "button" }, inside: ["form"] }], "open"],
  opener_in_dialog: [[{ text: "Apply", attrs: { type: "button" }, inside: ['[role="dialog"]'] }], "open"],
  opener_send_text: [[{ text: "Send application", attrs: { type: "button" } }], "open"],
  opener_applied: [[{ text: "Applied", attrs: { type: "button" } }], "open"],
  opener_link: [[{ tag: "A", text: "Apply" }], "open"],
  opener_disabled: [[{ text: "Apply", attrs: { type: "button" }, disabled: true }], "open"],
  opener_form_attr: [[{ text: "Apply", attrs: { type: "button", form: "f1" } }], "open"],
  send_in_panel: [[{ text: "Send application", attrs: { type: "submit" }, inside: ['[role="dialog"]'] }], "safe"],
  apply_in_panel: [[{ text: "Apply", attrs: { type: "button" }, inside: ['[role="dialog"]'] }], "safe"],
  yes_in_panel: [[{ text: "Yes", attrs: { type: "button" }, inside: ['[role="dialog"]'] }], "safe"],
};
const out = {};
for (const [name, [specs, kind]] of Object.entries(cases)) {
  out[name] = await probe(specs, (page) => kind === "open" ? clickApplyOpener(page, "button") : safeClick(page, "button", "x"));
}
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_apply_opener_allows_only_a_plain_apply_button_and_send_stays_refused():
    common = (fillers.SCRIPTS_DIR / "common.js").read_text()
    script = "const PAYLOAD = {fields:{}};\n" + common + _FAKE_DOM
    out = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    for name in ("opener_ok", "opener_now"):
        assert got[name]["ok"] and got[name]["clicks"] == ['[data-qf-opener="1"]'], (name, got[name])
    for name in ("opener_submit_type", "opener_no_type", "opener_in_form", "opener_in_dialog", "opener_send_text",
                 "opener_applied", "opener_link", "opener_disabled", "opener_form_attr"):
        assert not got[name]["ok"] and got[name]["clicks"] == [], (name, got[name])
        assert "refused apply opener" in got[name]["error"], (name, got[name])
    # Inside the panel, every click goes through safeClick: send and apply are refused.
    for name in ("send_in_panel", "apply_in_panel"):
        assert not got[name]["ok"] and got[name]["clicks"] == [] and "refused" in got[name]["error"], (name, got[name])
    assert got["yes_in_panel"]["ok"] and got["yes_in_panel"]["clicks"] == ["button"]


def test_wellfound_script_opens_through_the_opener_and_keeps_the_note_empty():
    source = (fillers.SCRIPTS_DIR / "wellfound.js").read_text()
    assert source.count("clickApplyOpener(") == 1
    assert "insertText" not in source and "setText" not in source and "fill(" not in source
    assert "keepAttachedResume: true" in source and 'scope: WF_PANEL' in source
    script = fillers.script_text("wellfound", {"url": "https://wellfound.com/jobs/1-eng"})
    assert script.index("const PAYLOAD") < script.index("async function clickApplyOpener") < script.index("WF_OPENER")


def test_wellfound_quick_fill_reports_blanks_questions_and_send_check(store, answers, resume):
    job = _job(job_url="https://wellfound.com/jobs/3118225-software-engineer?utm_source=x")
    out = _result(ats="wellfound", url="https://wellfound.com/jobs/3118225-software-engineer", captcha=False,
                  filled=[{"label": "Are you authorized to work in Canada?", "field": "authorized_canada"}],
                  questions=[{"label": "What interests you about working for Acme?", "required": True}],
                  notes=["resume: the resume already attached to the panel was kept"],
                  sent_check="not sent: panel still open, send button untouched",
                  panel={"buttons": ["Send application"], "controls": 3})
    runner = FakeRunner(out)
    result = fillers.quick_fill(job.id, runner=runner, answers_path=answers, resume_path=resume)
    assert result["ats"] == "wellfound" and result["status"] == "filled"
    assert result["sent_check"].startswith("not sent") and result["panel"]["controls"] == 3
    stdin = runner.calls[0][1]["input"]
    assert '"url": "https://wellfound.com/jobs/3118225-software-engineer"' in stdin
    detail = next(a.detail for a in job_store.get_job(job.id).activities if a.title == fillers.HANDOFF_TITLE)
    assert "What interests you about working for Acme? [required]" in detail
    assert "Send check: not sent" in detail and "already attached" in detail


# Apply URL resolution inside quick fill

HIM = "https://himalayas.app/companies/acme/jobs/backend-engineer"
GH_JOB = {"id": 4242, "title": "Backend Engineer", "company_name": "Acme",
          "absolute_url": "https://job-boards.greenhouse.io/acme/jobs/4242",
          "content": "&lt;p&gt;Acme is hiring a backend engineer.&lt;/p&gt;", "location": {"name": "Remote"}}


def _fake_http(routes):
    calls = []

    def get(method, url):
        calls.append(url)
        for prefix, (status, body) in routes.items():
            if url.startswith(prefix):
                return status, url, body if isinstance(body, str) else json.dumps(body)
        return 404, url, ""
    get.calls = calls
    return get


def test_quick_fill_resolves_a_himalayas_dossier_then_fills_the_employer_form(store, answers, resume):
    job = _job(job_url=HIM, apply_url="", role="Backend Engineer")
    get = _fake_http({
        HIM: (403, "<title>Just a moment...</title>"),
        "https://boards-api.greenhouse.io/v1/boards/acme/jobs/4242": (200, GH_JOB),
        "https://boards-api.greenhouse.io/v1/boards/acme/jobs": (200, {"jobs": [GH_JOB]}),
    })
    runner = FakeRunner(_result(ats="greenhouse"))
    result = fillers.quick_fill(job.id, runner=runner, answers_path=answers, resume_path=resume,
                                resolve_browser=False, resolve_get=get)
    assert result["ats"] == "greenhouse" and result["status"] == "filled"
    saved = job_store.get_job(job.id)
    assert saved.apply_url == "https://job-boards.greenhouse.io/acme/jobs/4242" and saved.job_url == HIM
    assert any(a.title == "Apply URL resolved (greenhouse)" and HIM in a.detail for a in saved.activities)
    assert '"url": "https://job-boards.greenhouse.io/acme/jobs/4242"' in runner.calls[0][1]["input"]


def test_quick_fill_unresolved_board_link_does_not_claim_or_fill(store):
    job = _job(job_url=HIM, apply_url="", role="Backend Engineer")
    runner = FakeRunner(_result())
    result = fillers.quick_fill(job.id, runner=runner, resolve_browser=False,
                                resolve_get=_fake_http({HIM: (403, "")}))
    assert result["status"] == "unsupported" and result["resolve"]["status"] == "failed"
    saved = job_store.get_job(job.id)
    assert runner.calls == [] and saved.apply_url == ""
    assert not any(a.title.startswith("Claimed by") for a in saved.activities)
    assert [a.title for a in saved.activities].count(fillers.UNRESOLVED_TITLE) == 1


def test_quick_fill_browser_fallback_reads_the_page_through_ego(store, answers, resume):
    job = _job(job_url=HIM, apply_url="", role="Backend Engineer")
    seen = []

    def reader(url):
        seen.append(url)
        return (FIXTURES / "next_data.html").read_text().replace("Data Engineer", "Backend Engineer")

    get = _fake_http({HIM: (403, ""), "https://boards-api.greenhouse.io/v1/boards/acme/jobs/4242": (200, GH_JOB)})
    result = fillers.quick_fill(job.id, runner=FakeRunner(_result(ats="greenhouse")), answers_path=answers,
                                resume_path=resume, resolve_get=get, resolve_read_page=reader)
    assert seen == [HIM] and result["ats"] == "greenhouse"
    assert job_store.get_job(job.id).apply_url == "https://job-boards.greenhouse.io/acme/jobs/4242?gh_src=abc"


def test_resolve_apply_url_runs_once_and_skips_applied(store):
    job = _job(job_url=HIM, apply_url="", role="Backend Engineer")
    get = _fake_http({
        HIM: (403, ""),
        "https://boards-api.greenhouse.io/v1/boards/acme/jobs/4242": (200, GH_JOB),
        "https://boards-api.greenhouse.io/v1/boards/acme/jobs": (200, {"jobs": [GH_JOB]}),
    })
    first = fillers.resolve_apply_url(job.id, get=get)
    assert first["status"] == "resolved" and first["filler"] == "greenhouse"
    second = fillers.resolve_apply_url(job.id, get=get)
    assert second["status"] == "skipped"
    applied = _job(company="Other", job_url=HIM.replace("acme", "other"), status="applied")
    assert fillers.resolve_apply_url(applied.id, get=get)["status"] == "skipped"


def test_resolve_apply_url_endpoint(store, monkeypatch):
    seen = {}

    def fake(job_id, *, session, browser):
        seen.update(job_id=job_id, browser=browser)
        return {"status": "resolved"}

    monkeypatch.setattr(fillers, "resolve_apply_url", fake)
    client = _client()
    assert client.post(f"/api/jobs/{'c' * 32}/resolve-apply").status_code == 403
    response = client.post(f"/api/jobs/{'c' * 32}/resolve-apply", headers={"X-Job-Machine": "dashboard"})
    assert response.status_code == 200 and seen == {"job_id": "c" * 32, "browser": False}


def test_read_page_in_ego_parses_the_html_line_and_closes():
    runner = FakeRunner(json.dumps({"resolve_page": 1, "html": "<html>ok</html>", "error": ""}))
    assert fillers.read_page_in_ego(HIM, runner=runner) == "<html>ok</html>"
    script = runner.calls[0][1]["input"]
    assert "finish({ keep: [] })" in script and ".click(" not in script
    assert fillers.read_page_in_ego(HIM, runner=FakeRunner(raises=FileNotFoundError())) == ""


def test_build_payload_carries_answers_cover_letter_standing_and_blocks_hallucinations(store, answers, resume):
    from app.models import ApplicationAnswer

    job = _job(
        location="Remote, United States",
        cover_letter="Short clean cover letter for Acme.",
        application_answers=[
            ApplicationAnswer(id="a1", question="Why Acme?", answer="I built FastAPI services.", created_at="t", updated_at="t"),
            ApplicationAnswer(id="a2", question="Bad draft", answer="I am Harsh Sawhney at harsh@example.com.", created_at="t", updated_at="t"),
            ApplicationAnswer(id="a3", question="Needs input", answer="Ignored.", needs_user_input=True, created_at="t", updated_at="t"),
        ],
    )
    payload = fillers.build_payload(job, answers_path=answers, resume_path=resume)
    assert payload["cover_letter"] == "Short clean cover letter for Acme."
    assert payload["answers"] == [{"question": "Why Acme?", "answer": "I built FastAPI services."}]
    assert payload["standing"]["sponsorship"] == "No"
    assert payload["standing"]["authorized_us"] == "Yes"
    assert any("Bad draft" in w for w in payload["warnings"])


def test_quick_fill_reports_verified_count_and_flags_hallucinations(store, answers, resume):
    job = _job()
    ok_runner = FakeRunner(_result(verified_count=2, hallucination_flags=[]))
    res = fillers.quick_fill(job.id, runner=ok_runner, answers_path=answers, resume_path=resume)
    assert res["status"] == "filled" and res["verified_count"] == 2

    job2 = _job(company="Acme2", job_url=ASHBY.replace("acme", "acme2"))
    bad_runner = FakeRunner(_result(verified_count=2, hallucination_flags=["Full Name"]))
    res2 = fillers.quick_fill(job2.id, runner=bad_runner, answers_path=answers, resume_path=resume)
    assert res2["status"] == "error" and res2["ok"] is False
    assert res2["hallucinations"] == ["Full Name"]
    assert any("hallucination" in e.lower() for e in res2["errors"])
