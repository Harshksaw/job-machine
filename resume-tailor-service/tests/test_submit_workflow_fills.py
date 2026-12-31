import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import submit_workflow_fills as swf  # noqa: E402

NOW = datetime(2026, 12, 30, 23, 0, tzinfo=timezone.utc)


def run(job_id, goal="prepare", status="completed", at="2026-12-30T22:00:00+00:00"):
    return {"id": job_id + "run", "job_id": job_id, "company": job_id, "goal": goal,
            "status": status, "events": [{"at": at}]}


def job(**over):
    base = {"status": "ready", "fit_score": 8, "next_action": "",
            "activities": [{"kind": "note", "title": "Form filled, handoff saved"}],
            "application_answers": []}
    base.update(over)
    return base


def test_picks_recent_completed_fill_once():
    runs = [run("a"), run("a", at="2026-12-30T21:00:00+00:00"), run("b", status="blocked")]
    assert [r["job_id"] for r in swf.candidates(runs, NOW)] == ["a"]


def test_skips_dossier_that_already_had_a_submit_or_is_busy():
    runs = [run("a"), run("a", goal="submit", status="blocked"),
            run("b"), run("b", goal="research", status="running")]
    assert swf.candidates(runs, NOW) == []


def test_skips_old_runs():
    assert swf.candidates([run("a", at="2026-12-26T22:00:00+00:00")], NOW) == []


def test_blocker_gates():
    assert swf.blocker(job()) == ""
    assert swf.blocker(job(status="applied")) == "status applied"
    assert swf.blocker(job(fit_score=6)) == "fit 6"
    assert swf.blocker(job(next_action="Needs Harsh: make an account")) == "flagged for Harsh"
    assert swf.blocker(job(activities=[{"kind": "applied", "title": "x"}])) == "applied event"
    assert swf.blocker(job(activities=[])) == "no handoff note"
    assert swf.blocker(job(application_answers=[{"needs_user_input": True}])) == "an answer needs Harsh"
