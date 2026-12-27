"""Every failure rule of the paced LinkedIn outreach sender."""
import random
from datetime import datetime, timedelta, timezone

from app import outreach_guard as g

S = g.Settings(start_hour=0, end_hour=24, daily_cap=3, weekly_cap=5, gap_min=10, gap_max=30)
NOW = datetime(2026, 12, 27, 18, 0, tzinfo=timezone.utc)
P = {"id": "p1", "name": "Jane Doe"}


def apply(state, kind, person=P, now=NOW, detail=""):
    return g.apply_result(state, person, {"kind": kind, "detail": detail}, now, S, random.Random(1))


def test_fresh_state_may_send():
    assert g.may_send(g.empty_state(), NOW, S) == (True, "")


def test_send_hours_use_local_time():
    s = g.Settings(start_hour=9, end_hour=20)
    late = datetime.now().astimezone().replace(hour=23, minute=0).astimezone(timezone.utc)
    ok, why = g.may_send(g.empty_state(), late, s)
    assert not ok and "send hours" in why


def test_sent_sets_random_gap_and_counts():
    state, out = apply(g.empty_state(), "sent")
    assert out["action"] == "sent" and 10 <= out["gap_minutes"] <= 30
    assert len(state["sends"]) == 1 and state["in_flight"] is None
    ok, why = g.may_send(state, NOW + timedelta(minutes=5), S)
    assert not ok and "gap" in why
    assert g.may_send(state, NOW + timedelta(minutes=31), S)[0]


def test_already_pending_does_not_count_against_caps():
    state, out = apply(g.empty_state(), "already_pending")
    assert out["action"] == "sent" and state["sends"] == []


def test_daily_and_weekly_caps():
    state = g.empty_state()
    state["sends"] = [(NOW - timedelta(minutes=m)).isoformat() for m in (60, 120, 180)]
    ok, why = g.may_send(state, NOW, S)
    assert not ok and "daily cap" in why
    state["sends"] = [(NOW - timedelta(days=d)).isoformat() for d in (1, 2, 3, 4, 5)]
    ok, why = g.may_send(state, NOW, S)
    assert not ok and "weekly cap" in why


def test_infra_failures_retry_and_alert_on_third():
    state = g.empty_state()
    for _ in range(3):
        state, out = apply(state, "ego_down")
        assert out["action"] == "skip"
    assert out["alert"] and state["infra_streak"] == 3
    assert "p1" not in state["held"]
    state, _ = apply(state, "sent")
    assert state["infra_streak"] == 0


def test_invite_limit_pauses_24h_then_resumes():
    state, out = apply(g.empty_state(), "invite_limit", detail="weekly limit")
    assert out["action"] == "pause" and out["alert"]
    assert not g.linkedin_ok(state, NOW + timedelta(hours=23))[0]
    assert g.linkedin_ok(state, NOW + timedelta(hours=25))[0]
    assert "p1" not in state["held"]  # the person is tried again after the pause


def test_captcha_stops_until_cleared():
    state, out = apply(g.empty_state(), "captcha")
    assert out["action"] == "stop"
    assert not g.linkedin_ok(state, NOW + timedelta(days=30))[0]
    assert not g.may_send(state, NOW + timedelta(days=30), S)[0]
    state = g.clear(state)
    assert g.linkedin_ok(state, NOW)[0]


def test_selector_retries_once_then_holds():
    state, out = apply(g.empty_state(), "selector", detail="no Add a note")
    assert out["action"] == "retry" and "p1" not in state["held"]
    state, out = apply(state, "selector", detail="no Add a note")
    assert out["action"] == "hold" and "p1" in state["held"]


def test_three_different_people_failing_selectors_stops_linkedin():
    state = g.empty_state()
    for pid in ("a", "b", "c"):
        state, out = apply(state, "selector", person={"id": pid, "name": pid})
    assert out["action"] == "stop"
    assert state["breaker"]["state"] == "stopped"
    assert "page changed" in state["breaker"]["reason"]


def test_unclear_is_held_forever_and_alerts():
    state, out = apply(g.empty_state(), "unclear")
    assert out["action"] == "hold" and out["alert"] and "p1" in state["held"]
    person, _ = g.pick_next([{**P, "status": "approved", "linkedin_url": "https://linkedin.com/in/j",
                              "message": "hi"}], state)
    assert person is None


def test_unknown_kind_holds_and_alerts():
    state, out = apply(g.empty_state(), "something new")
    assert out["action"] == "hold" and out["alert"]


def test_crash_mid_send_holds_person():
    state = g.begin(g.empty_state(), P, NOW)
    assert not g.may_send(state, NOW, S)[0]
    flight = g.recover_crash(state)
    assert flight["id"] == "p1" and "p1" in state["held"] and state["in_flight"] is None
    assert g.recover_crash(state) is None


def test_pick_next_rules():
    li = "https://www.linkedin.com/in/x"
    people = [
        {"id": "e", "name": "Email", "status": "approved", "linkedin_url": "", "message": "hi",
         "updated_at": "1"},
        {"id": "q", "name": "Queued", "status": "queued", "linkedin_url": li, "message": "hi",
         "updated_at": "2"},
        {"id": "long", "name": "Long", "status": "approved", "linkedin_url": li, "message": "x" * 301,
         "updated_at": "3"},
        {"id": "dash", "name": "Dash", "status": "approved", "linkedin_url": li,
         "message": "hi \u2014 there", "updated_at": "4"},
        {"id": "ok2", "name": "Later", "status": "approved", "linkedin_url": li, "message": "hi",
         "updated_at": "6"},
        {"id": "ok1", "name": "First", "status": "approved", "linkedin_url": li, "message": "hi",
         "updated_at": "5"},
    ]
    person, hold = g.pick_next(people, g.empty_state())
    assert person["id"] == "ok1"
    assert {p["id"] for p, _ in hold} == {"long", "dash"}


def test_state_roundtrip_and_events(tmp_path):
    path, events = tmp_path / "s.json", tmp_path / "e.jsonl"
    state, out = apply(g.empty_state(), "captcha")
    g.save_state(state, path)
    assert g.load_state(path)["breaker"]["state"] == "stopped"
    assert g.load_state(tmp_path / "missing.json") == g.empty_state()
    g.log_event({"name": "Jane", **out}, events, NOW)
    rows = g.read_events(events)
    assert rows[0]["kind"] == "captcha" and rows[0]["at"].startswith("2026-12-27")
    md = g.health_markdown(state, rows, NOW, S)
    assert "stopped" in md and "Jane" in md


def test_settings_from_env():
    s = g.Settings.from_env({"JM_OUTREACH_HOURS": "10-18", "JM_OUTREACH_DAILY_CAP": "8"})
    assert (s.start_hour, s.end_hour, s.daily_cap, s.weekly_cap) == (10, 18, 8, 60)
