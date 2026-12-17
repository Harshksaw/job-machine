import pytest
from fastapi.testclient import TestClient

from app import agent_runs, job_store
from app.main import app


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")


def test_agent_posts_need_the_dashboard_header():
    client = TestClient(app)
    assert client.post("/api/agents/run", json={"tool": "codex", "task": "score-new"}).status_code == 403


def test_agent_options_list_the_fixed_tasks_and_tools():
    body = TestClient(app).get("/api/agents/options").json()
    assert {task["id"] for task in body["tasks"]} == set(agent_runs.TASKS)
    assert body["tools"] == list(agent_runs.TOOLS)


def test_agent_tasks_are_fixed():
    client = TestClient(app)
    response = client.post(
        "/api/agents/run", json={"tool": "codex", "task": "rm -rf"},
        headers={"X-Job-Machine": "dashboard"},
    )
    assert response.status_code == 400


def _fake_start(monkeypatch, tmp_path):
    started = {}

    class FakeProc:
        pid = 4242

    def fake_popen(cmd, **kwargs):
        started["cmd"] = cmd
        return FakeProc()

    monkeypatch.setattr(agent_runs, "LOG_DIR", tmp_path)
    monkeypatch.setattr(agent_runs.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(agent_runs.shutil, "which", lambda name, path=None: "/bin/" + name)
    return started


def test_agent_start_runs_the_named_task(monkeypatch, tmp_path):
    started = _fake_start(monkeypatch, tmp_path)
    result = agent_runs.start("cursor", "score-new")
    assert result["pid"] == 4242
    assert started["cmd"][:2] == ["/bin/cursor-agent", "-p"]
    assert "Do not submit applications" in started["cmd"][-1]


def test_cursor_always_runs_grok_4_7_medium(monkeypatch, tmp_path):
    started = _fake_start(monkeypatch, tmp_path)
    agent_runs.start("cursor", "score-new")
    assert started["cmd"][started["cmd"].index("--model") + 1] == "grok-4.7-medium"


def test_opencode_runs_the_free_model_unless_the_tier_is_flipped(monkeypatch, tmp_path):
    started = _fake_start(monkeypatch, tmp_path)
    monkeypatch.delenv("OPENCODE_TIER", raising=False)
    agent_runs.start("opencode", "score-new")
    assert started["cmd"][started["cmd"].index("-m") + 1] in agent_runs.OPENCODE_FREE_MODELS
    monkeypatch.setenv("OPENCODE_TIER", "go")
    agent_runs.start("opencode", "score-new")
    assert started["cmd"][started["cmd"].index("-m") + 1].startswith("opencode-go/")
    monkeypatch.setenv("OPENCODE_TIER", "paid")
    with pytest.raises(ValueError):
        agent_runs.start("opencode", "score-new")


def test_job_research_runs_on_one_named_dossier(monkeypatch, tmp_path):
    started = _fake_start(monkeypatch, tmp_path)
    job_id = "93bd70fa0de747a398ed4af6cd6c45dc"
    result = agent_runs.start("cursor", "research-job", job_id)
    assert result["job_id"] == job_id
    prompt = started["cmd"][-1]
    assert f"/api/jobs/{job_id}" in prompt
    assert "research_brief" in prompt and "apply_url" in prompt
    assert job_id in result["log"]


@pytest.mark.parametrize("job_id", [None, "", "../etc", "93bd70fa; rm -rf ~", "X" * 32])
def test_job_research_needs_a_real_job_id(job_id):
    with pytest.raises(ValueError):
        agent_runs.start("cursor", "research-job", job_id)


def test_job_tasks_are_not_listed_as_bulk_tasks():
    assert "research-job" not in agent_runs.TASKS
    assert "fill-application" not in agent_runs.TASKS


def test_fill_application_checks_saved_dossier(monkeypatch, tmp_path):
    from types import SimpleNamespace

    started = _fake_start(monkeypatch, tmp_path)
    job_id = "93bd70fa0de747a398ed4af6cd6c45dc"
    job = SimpleNamespace(status="ready", fit_score=7, activities=[])
    monkeypatch.setattr(job_store, "get_job", lambda _: job)
    agent_runs.start("opencode", "fill-application", job_id)
    prompt = started["cmd"][-1]
    assert job_id in prompt and "Never submit" in prompt and "Gmail" in prompt
    job.fit_score = 5
    with pytest.raises(ValueError, match="fit score"):
        agent_runs.start("opencode", "fill-application", job_id)
    job.fit_score = 7
    job.activities = [SimpleNamespace(kind="applied")]
    with pytest.raises(ValueError, match="already applied"):
        agent_runs.start("opencode", "fill-application", job_id)


def test_runs_are_killed_after_the_time_limit(monkeypatch, tmp_path):
    killed = []

    class FakeProc:
        pid = 777

        def poll(self):
            return None

    monkeypatch.setattr(agent_runs, "LOG_DIR", tmp_path)
    monkeypatch.setattr(agent_runs.subprocess, "Popen", lambda cmd, **kw: FakeProc())
    monkeypatch.setattr(agent_runs.shutil, "which", lambda name, path=None: "/bin/" + name)
    monkeypatch.setattr(agent_runs.os, "killpg", lambda pid, sig: killed.append(pid))
    monkeypatch.setattr(agent_runs, "MAX_RUNTIME", 0.05)
    result = agent_runs.start("codex", "score-new")
    agent_runs.time.sleep(0.3)
    assert killed == [777]
    assert "stopped after" in (tmp_path / result["log"]).read_text()


def test_agent_prompts_protect_the_root_resume():
    prompts = [t["prompt"] for t in (*agent_runs.TASKS.values(), *agent_runs.JOB_TASKS.values())]
    assert all("resume.pdf" in p and "Never write to" in p for p in prompts)


def test_antigravity_runs_headless_through_agy(monkeypatch, tmp_path):
    started = _fake_start(monkeypatch, tmp_path)
    result = agent_runs.start("antigravity", "score-new")
    assert started["cmd"][:3] == ["/bin/agy", "--dangerously-skip-permissions", "-p"]
    assert "Do not submit applications" in started["cmd"][-1]
    assert "-antigravity-" in result["log"]


def test_gemini_runs_on_the_api_key_home_and_cheap_model(monkeypatch, tmp_path):
    started = _fake_start(monkeypatch, tmp_path)
    seen = {}
    real = agent_runs.subprocess.Popen
    monkeypatch.setattr(agent_runs.subprocess, "Popen", lambda cmd, **kw: (seen.update(kw), real(cmd, **kw))[1])
    agent_runs.start("gemini", "triage-filter")
    cmd = started["cmd"]
    assert cmd[cmd.index("-m") + 1] == "gemini-3.5-flash-lite"
    assert seen["env"]["GEMINI_CLI_HOME"].endswith(".job-machine-gemini")
    assert "Never promote" in cmd[-1]


def test_other_tools_keep_the_normal_environment(monkeypatch, tmp_path):
    assert "GEMINI_CLI_HOME" not in agent_runs._tool_env("cursor")


def test_old_prompts_are_marked_superseded_by_the_pipeline_but_kept():
    from app import search

    # M7 (spec section 9): kept until the pipeline has run cleanly for a week.
    for key in ("score-new", "triage-filter"):
        assert "pipeline" in agent_runs.TASKS[key]["superseded_by"]
        assert agent_runs.TASKS[key]["prompt"]
    assert "pipeline" in agent_runs.JOB_TASKS["research-job"]["superseded_by"]
    assert "superseded_by" not in agent_runs.TASKS["liveness"]
    tasks = {task["id"]: task for task in search.agent_options()["tasks"]}
    assert tasks["score-new"]["superseded_by"] and tasks["liveness"]["superseded_by"] == ""


def test_cursor_queue_score_lane_is_marked_superseded():
    from app.pipeline.tasks import load_script

    queue = load_script("cursor_queue")
    assert "pipeline" in queue.SUPERSEDED["score"]
    assert "score" in queue.LANES and "apply" not in queue.SUPERSEDED


@pytest.mark.parametrize("task", ["triage-research", "triage-filter"])
def test_triage_prompts_keep_tier_a2_and_e_finds(task):
    prompt = agent_runs.TASKS[task]["prompt"]
    assert "US residents only" not in prompt
    assert "residents of countries other than Canada" not in prompt
    assert "Tier A2" in prompt and "Tier E" in prompt and "India" in prompt


def _two_keys(monkeypatch, tmp_path):
    monkeypatch.setattr(agent_runs, "LOG_DIR", tmp_path)
    for name in ("GEMINI_API_KEYS", "GEMINI_API_KEY_3"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "key-aaaa")
    monkeypatch.setenv("GEMINI_API_KEY_2", "key-bbbb")


def test_gemini_keys_rotate_across_processes_and_rest_when_limited(monkeypatch, tmp_path):
    _two_keys(monkeypatch, tmp_path)
    assert {agent_runs.next_gemini_key() for _ in range(4)} == {"key-aaaa", "key-bbbb"}
    wait = agent_runs.cool_gemini_key("key-aaaa", "rate limit")
    assert wait == 0  # the other key is free now
    assert {agent_runs.next_gemini_key() for _ in range(3)} == {"key-bbbb"}
    wait = agent_runs.cool_gemini_key("key-bbbb", "rate limit")
    assert 0 < wait <= agent_runs.GEMINI_BACKOFF[0]
    assert agent_runs.next_gemini_key() is None
    assert [row["state"] for row in agent_runs.gemini_status()] == ["resting", "resting"]
    assert all("key-" not in str(row) for row in agent_runs.gemini_status())


def test_a_clean_run_clears_the_rest_and_backoff_grows(monkeypatch, tmp_path):
    _two_keys(monkeypatch, tmp_path)
    agent_runs.cool_gemini_key("key-aaaa")
    agent_runs.cool_gemini_key("key-aaaa")
    assert agent_runs.gemini_status()[0]["fails"] == 2
    agent_runs.mark_gemini_ok("key-aaaa")
    row = agent_runs.gemini_status()[0]
    assert (row["state"], row["fails"]) == ("ready", 0)


def test_claude_worker_uses_its_own_config_dir(monkeypatch, tmp_path):
    monkeypatch.delenv("JM_CLAUDE_CONFIG_DIR", raising=False)
    assert agent_runs._tool_env("claude")["CLAUDE_CONFIG_DIR"].endswith("/.claude-jm")
    monkeypatch.setenv("JM_CLAUDE_CONFIG_DIR", str(tmp_path))
    assert agent_runs._tool_env("claude")["CLAUDE_CONFIG_DIR"] == str(tmp_path)
    assert "CLAUDE_CONFIG_DIR" not in agent_runs._tool_env("cursor")
    assert agent_runs.TOOLS["claude"][:2] == ["claude", "-p"]
