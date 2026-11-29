import os
import time
from datetime import datetime, timedelta

from app import agent_health


def _log(tmp_path, name, text, age_seconds=0):
    path = tmp_path / name
    path.write_text(text)
    stamp = time.time() - age_seconds
    os.utime(path, (stamp, stamp))
    return path


def _by_tool(rows):
    return {row["tool"]: row for row in rows}


def test_out_of_credits_is_blocked(tmp_path):
    _log(tmp_path, "20261121T012702Z-cursor-triage-research.log",
         "ActionRequiredError: Your team's prepaid balance is used up Ask a team admin")
    row = _by_tool(agent_health.agent_health(tmp_path))["cursor"]
    assert row["status"] == "blocked"
    assert row["label"] == "Out of credits"


def test_usage_limit_keeps_the_reset_time(tmp_path):
    future = (datetime.now() + timedelta(hours=2)).strftime("%-I:%M %p")
    _log(tmp_path, "codex-liveness-20261118-2158.log",
         f"ERROR: You've hit your usage limit. Upgrade to Pro, or try again at {future}.")
    row = _by_tool(agent_health.agent_health(tmp_path))["codex"]
    assert row["status"] == "blocked"
    assert row["label"] == "Usage limit hit"
    assert future in row["detail"]


def test_usage_limit_clears_after_reset_passes(tmp_path):
    past_log = datetime.now() - timedelta(hours=3)
    reset_at = (past_log + timedelta(hours=1)).strftime("%-I:%M %p")
    _log(tmp_path, "codex-liveness-20261118-2158.log",
         f"ERROR: You've hit your usage limit. Upgrade to Pro, or try again at {reset_at}.",
         age_seconds=3 * 3600)
    row = _by_tool(agent_health.agent_health(tmp_path))["codex"]
    assert row["status"] == "idle"
    assert row["label"] == "Limit reset"


def test_invalid_key_is_blocked_for_claude(tmp_path):
    _log(tmp_path, "claude-research-job-abc.log", "Error: Invalid credential")
    row = _by_tool(agent_health.agent_health(tmp_path))["claude"]
    assert row["status"] == "blocked"
    assert row["label"] == "Bad key"


def test_clean_latest_run_is_ok_with_readable_detail(tmp_path):
    _log(tmp_path, "20261121T012702Z-codex-triage-research.log", "usage limit", age_seconds=3600)
    _log(tmp_path, "20261121T050730Z-codex-triage-research-fe3657d7e9284789.log", "Done. 12 rows triaged.")
    row = _by_tool(agent_health.agent_health(tmp_path))["codex"]
    assert row["status"] == "ok"
    assert "Last run:" in row["detail"]
    assert ".log" not in row["detail"]


def test_tool_with_no_logs_is_idle(tmp_path):
    _log(tmp_path, "20261121T012702Z-cursor-score-new.log", "all good")
    rows = _by_tool(agent_health.agent_health(tmp_path))
    assert rows["codex"]["status"] == "idle"
    assert rows["claude"]["status"] == "idle"
    assert "opencode" not in rows


def test_empty_log_is_skipped_in_favor_of_the_previous_run(tmp_path):
    _log(tmp_path, "20261121T010000Z-cursor-score-new.log", "Your team's prepaid balance is used up", age_seconds=60)
    _log(tmp_path, "20261121T020000Z-cursor-score-new.log", "")
    row = _by_tool(agent_health.agent_health(tmp_path))["cursor"]
    assert row["status"] == "blocked"


def test_missing_directory_is_all_idle(tmp_path):
    rows = agent_health.agent_health(tmp_path / "nope")
    assert {row["status"] for row in rows} == {"idle"}
