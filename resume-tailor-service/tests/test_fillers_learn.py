"""Learning from Harsh's own edits on handed back quick fill spaces. ego-browser is faked
and every value is synthetic."""
import json
import subprocess

import pytest

from app import fillers, job_store, session_store
from app.fillers import learn
from app.models import JobActivityInput, JobWorkspaceInput

ASHBY = "https://jobs.ashbyhq.com/acme/11111111-2222-3333-4444-555555555555"


@pytest.fixture
def store(monkeypatch, tmp_path):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(session_store, "STORE_PATH", tmp_path / "sessions.jsonl")
    monkeypatch.setattr(learn, "DATA_PATH", tmp_path / "learned_answers.json")
    return tmp_path


def _handed_off(space=62, status="applying"):
    job = job_store.add_job(JobWorkspaceInput(company="Acme", role="Engineer", job_url=ASHBY,
                                              status=status, fit_score=7))
    job_store.add_activity(job.id, JobActivityInput(
        kind="note", title=fillers.HANDOFF_TITLE, session="quick fill",
        detail=f"Ego Lite spaceId: {space}\nForm: {ASHBY}\nFilled: Email (email); First Name (first_name)\nBlanks: none"))
    return job.id


class Runner:
    def __init__(self, result):
        self.result, self.calls = result, []

    def __call__(self, cmd, **kwargs):
        self.calls.append(kwargs.get("input", ""))
        return subprocess.CompletedProcess(cmd, 0, stdout="noise\n" + json.dumps({"learn": 1, **self.result}), stderr="")


def test_a_space_harsh_still_holds_is_left_alone(store):
    job_id = _handed_off()
    report = learn.learn_from_handoffs(runner=Runner({"state": "with_harsh"}))
    assert report == [{"job_id": job_id, "space": 62, "state": "with_harsh"}]
    assert learn.list_learned() == {}
    assert learn.pending_handoffs()  # looked at again next pass


def test_read_keeps_only_what_harsh_set_and_keeps_values_out_of_the_activity(store):
    job_id = _handed_off()
    values = {"Email": "x@example.invalid", "First Name": "Testy", "Years of experience": "0-2 years",
              "How did you hear?": "a board", "Preferred First Name": ""}
    learn.learn_from_handoffs(runner=Runner({"state": "read", "values": values, "submitted": False}))
    pending = learn.list_learned()[job_id]
    assert pending["values"] == {"Years of experience": "0-2 years", "How did you hear?": "a board"}
    note = next(a for a in job_store.get_job(job_id).activities if a.title == learn.LEARNED_TITLE)
    assert "0-2 years" not in note.detail and "Years of experience" in note.detail
    assert learn.pending_handoffs() == []  # learned once per space


def test_nothing_new_is_read_again_later(store):
    _handed_off()
    learn.learn_from_handoffs(runner=Runner({"state": "read", "values": {"Email": "x"}, "submitted": False}))
    assert learn.list_learned() == {} and learn.pending_handoffs()


def test_a_submitted_page_is_flagged_never_marked_applied(store):
    job_id = _handed_off()
    learn.learn_from_handoffs(runner=Runner({"state": "read", "values": {}, "submitted": True}))
    job = job_store.get_job(job_id)
    assert any(a.title == learn.SUBMITTED_TITLE for a in job.activities)
    assert job.status == "applying" and not any(a.kind == "applied" for a in job.activities)


def test_settled_dossiers_are_skipped(store):
    _handed_off(status="applied")
    assert learn.pending_handoffs() == []


def test_approve_appends_only_the_chosen_answers(store, tmp_path):
    job_id = _handed_off()
    learn.learn_from_handoffs(runner=Runner({"state": "read", "submitted": False,
                                             "values": {"Years": "0-2 years", "Heard from": "a board"}}))
    answers = tmp_path / "PERSONAL-ANSWERS.md"
    answers.write_text("# answers\n")
    assert learn.approve(job_id, ["Years"], answers_path=answers) == {"job_id": job_id, "approved": 1}
    text = answers.read_text()
    assert "- Years: 0-2 years" in text and "a board" not in text
    assert learn.list_learned() == {}


def test_reader_script_never_clicks_types_or_navigates():
    assert not any(word in learn.READ_JS for word in (".click(", ".fill(", "keyboard", ".goto(", ".press("))


def test_a_closed_space_is_settled_and_not_asked_again(store):
    job_id = _handed_off()
    learn.learn_from_handoffs(runner=Runner({"state": "gone"}))
    assert learn.pending_handoffs() == [] and learn.list_learned() == {}
    assert any(a.title == learn.LEARNED_TITLE for a in job_store.get_job(job_id).activities)
