"""The outreach sender cycle with a fake API and a fake browser."""
import importlib.util
import json
from argparse import Namespace
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from app import outreach_guard as g

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "outreach_send.py"
spec = importlib.util.spec_from_file_location("outreach_send", SCRIPT)
send = importlib.util.module_from_spec(spec)
spec.loader.exec_module(send)

NOW = datetime(2026, 12, 27, 18, 0, tzinfo=timezone.utc)
S = g.Settings(start_hour=0, end_hour=24)
LI = "https://www.linkedin.com/in/jane"


@pytest.fixture(autouse=True)
def paths(monkeypatch, tmp_path):
    monkeypatch.setattr(g, "LOG_DIR", tmp_path)
    monkeypatch.setattr(g, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(g, "EVENTS_PATH", tmp_path / "events.jsonl")
    monkeypatch.setattr(g, "SHOTS_DIR", tmp_path / "shots")
    return tmp_path


class FakeAPI:
    def __init__(self, people, fail=False):
        self.people = {p["id"]: p for p in people}
        self.fail = fail
        self.activities = []

    def handler(self, request: httpx.Request):
        if self.fail:
            raise httpx.ConnectError("down")
        path = request.url.path
        if request.method == "GET" and path == "/api/people":
            return httpx.Response(200, json=list(self.people.values()))
        if request.method == "PUT" and path.startswith("/api/people/"):
            pid = path.rsplit("/", 1)[1]
            self.people[pid].update(json.loads(request.content))
            return httpx.Response(200, json=self.people[pid])
        if request.method == "POST" and path.endswith("/activity"):
            self.activities.append(json.loads(request.content))
            return httpx.Response(201, json={})
        return httpx.Response(404)

    def client(self):
        return httpx.Client(base_url="http://api", transport=httpx.MockTransport(self.handler))


def person(**over):
    p = {"id": "p1", "name": "Jane Doe", "company": "Acme", "job_id": "j1", "linkedin_url": LI,
         "status": "approved", "message": "Hi Jane, is the backend role open to remote hires?",
         "notes": "", "updated_at": "2026-12-27T00:00:00Z"}
    p.update(over)
    return p


def args(**over):
    base = dict(dry_run=False, probe=False)
    base.update(over)
    return Namespace(**base)


def events(tmp):
    return [json.loads(line) for line in (tmp / "events.jsonl").read_text().splitlines()]


def test_dry_run_never_opens_browser(paths):
    api = FakeAPI([person()])

    def browser(_):
        raise AssertionError("browser must not run in dry run")
    out = send.cycle(args(dry_run=True), S, NOW, api.client, browser)
    assert out["kind"] == "would_send" and api.people["p1"]["status"] == "approved"
    assert events(paths)[-1]["action"] == "dry_run"
    assert not (paths / "state.json").exists() or g.load_state()["in_flight"] is None


def test_sent_marks_person_and_logs_dossier(paths):
    api = FakeAPI([person()])
    seen = {}

    def browser(script):
        seen["script"] = script
        assert g.load_state()["in_flight"]["id"] == "p1"  # recorded before the browser runs
        return {"kind": "sent", "detail": "Pending"}
    out = send.cycle(args(), S, NOW, api.client, browser)
    assert out["action"] == "sent"
    assert api.people["p1"]["status"] == "sent" and "outreach sender" in api.people["p1"]["notes"]
    assert api.activities[0]["kind"] == "outreach"
    assert json.dumps(person()["message"]) in seen["script"]  # the exact approved text
    state = g.load_state()
    assert state["in_flight"] is None and len(state["sends"]) == 1


def test_waits_during_gap_without_api_call(paths):
    send.cycle(args(), S, NOW, FakeAPI([person()]).client, lambda _: {"kind": "sent"})
    out = send.cycle(args(), S, NOW, FakeAPI([], fail=True).client, lambda _: {"kind": "sent"})
    assert out["action"] == "wait"


def test_api_down_is_logged_and_counted(paths):
    out = send.cycle(args(), S, NOW, FakeAPI([], fail=True).client, lambda _: {"kind": "sent"})
    assert out["kind"] == "api_down" and g.load_state()["infra_streak"] == 1
    assert events(paths)[-1]["kind"] == "api_down"


def test_captcha_stops_and_keeps_person_approved(paths):
    api = FakeAPI([person()])
    out = send.cycle(args(), S, NOW, api.client, lambda _: {"kind": "captcha", "detail": "checkpoint"})
    assert out["action"] == "stop" and api.people["p1"]["status"] == "approved"
    assert send.main(["--linkedin-ok"]) == 1
    assert send.main(["--clear"]) == 0
    assert send.main(["--linkedin-ok"]) == 0


def test_unclear_holds_and_notes_person(paths):
    api = FakeAPI([person()])
    out = send.cycle(args(), S, NOW, api.client, lambda _: {"kind": "unclear", "detail": "no Pending"})
    assert out["action"] == "hold" and "p1" in g.load_state()["held"]
    assert api.people["p1"]["status"] == "approved" and "held" in api.people["p1"]["notes"]


def test_crash_left_in_flight_is_held_next_cycle(paths):
    state = g.begin(g.empty_state(), person(), NOW)
    g.save_state(state)
    api = FakeAPI([person()])
    out = send.cycle(args(), S, NOW, api.client, lambda _: pytest.fail("must not resend"))
    assert out["action"] == "idle" and "p1" in g.load_state()["held"]


def test_bad_note_is_held_not_sent(paths):
    api = FakeAPI([person(message="x" * 301)])
    out = send.cycle(args(), S, NOW, api.client, lambda _: pytest.fail("must not send"))
    assert out["action"] == "idle" and "p1" in g.load_state()["held"]


def test_parse_result_after_click_without_result_is_unclear():
    assert send.parse_result("CLICKED\nboom")["kind"] == "unclear"
    assert send.parse_result("connection refused")["kind"] == "ego_down"
    assert send.parse_result('x\nRESULT{"kind":"sent"}')["kind"] == "sent"


def test_browser_script_embeds_only_needed_fields():
    js = send.browser_script(person(notes="private"), False, Path("/tmp/x.png"))
    assert "private" not in js and "__PERSON__" not in js and "const PROBE = false" in js
