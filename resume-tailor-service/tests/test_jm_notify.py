import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "jm_notify.py"
spec = importlib.util.spec_from_file_location("jm_notify", SCRIPT)
jm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(jm)

SPACE = {"id": 401, "name": "apply Acme backend 1a2b", "ownership": "agentDelegatedToUser"}
FILL = {"id": "w1", "company": "Acme", "status": "completed", "updated": "2027-01-01T01:00:00+00:00",
        "detail": "Form filled in Ego Lite space 401 and handed off. Harsh must solve the CAPTCHA and Submit.",
        "events": []}
ANSWERS = {"id": "w2", "company": "Beta", "status": "blocked", "updated": "2027-01-01T01:05:00+00:00",
           "detail": "Gate 1 failed: needs_user_input on desired salary.", "events": []}
CLOSED = {"id": "w3", "company": "Gamma", "status": "blocked", "updated": "2027-01-01T01:06:00+00:00",
          "detail": "Fill not possible: the posting is closed. Harsh must do nothing.", "events": []}
SEEDED = {"spaces": [], "workflows": [], "reminded": 0.0}


def test_first_run_sends_one_summary():
    out, state = jm.plan([SPACE], [FILL, ANSWERS], {}, 1000.0, 3)
    assert len(out) == 1 and "2 waiting" in out[0]["title"]
    assert state["spaces"] == [401]


def test_new_space_pings_with_company_and_reason():
    out, _ = jm.plan([SPACE], [FILL], {**SEEDED, "reminded": 1000.0}, 1000.0, 3)
    assert out[0]["title"] == "Job Machine: Acme"
    assert "space 401" in out[0]["subtitle"]
    assert "CAPTCHA" in out[0]["message"]
    assert out[0]["activate"] == jm.EGO_BUNDLE


def test_space_is_announced_once():
    _, state = jm.plan([SPACE], [FILL], {**SEEDED, "reminded": 1000.0}, 1000.0, 3)
    out, _ = jm.plan([SPACE], [FILL], state, 1060.0, 3)
    assert out == []


def test_reminder_after_interval():
    _, state = jm.plan([SPACE], [FILL], {**SEEDED, "reminded": 1000.0}, 1000.0, 3)
    out, _ = jm.plan([SPACE], [FILL], state, 1000.0 + 3 * 3600, 3)
    assert len(out) == 1 and "still waiting" in out[0]["title"]


def test_blocked_answers_open_dashboard_and_dead_ends_stay_quiet():
    out, _ = jm.plan([], [ANSWERS, CLOSED], {**SEEDED, "reminded": 1000.0}, 1000.0, 3)
    assert [n["title"] for n in out] == ["Job Machine: Beta"]
    assert out[0]["open"] == jm.DASHBOARD


def test_user_owned_space_is_ignored():
    mine = {**SPACE, "ownership": "user"}
    out, state = jm.plan([mine], [], {**SEEDED, "reminded": 1000.0}, 1000.0, 3)
    assert out == [] and state["spaces"] == []


def test_only_newest_workflow_of_an_open_dossier_counts():
    old = {**ANSWERS, "id": "w4", "job_id": "j1", "updated": "2027-01-01T00:00:00+00:00"}
    done = {"id": "w5", "job_id": "j1", "company": "Beta", "status": "completed",
            "updated": "2027-01-01T02:00:00+00:00", "detail": "All stages reported completion", "events": []}
    applied = {**ANSWERS, "id": "w6", "job_id": "j2", "company": "Delta"}
    out, _ = jm.plan([], [old, done, applied], {**SEEDED, "reminded": 1000.0}, 1000.0, 3, {"j2": "applied"})
    assert out == []


def test_reason_prefers_what_harsh_must_do():
    text = "Gmail checked, no confirmation. Harsh must sign in to Workday, then rerun prepare."
    assert jm.reason(text).startswith("Harsh must")
