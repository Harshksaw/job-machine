"""Start Cursor or Codex on a fixed job machine task from the dashboard.

Only named tasks run, never a free text prompt from the request, and the endpoint that
calls this requires a custom header the browser will not send cross site. Each run is a
detached subprocess in the repo root with its output in logs/agents/.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import random
import re
import shutil
import signal
import subprocess
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from app import service_url

REPO = Path(__file__).resolve().parents[2]
LOG_DIR = REPO / "logs" / "agents"
_EXTRA_PATHS = [str(Path.home() / ".local/bin"), str(Path.home() / ".opencode/bin")] + ["/opt/homebrew/bin", "/usr/local/bin"]

_PREAMBLE = (
    "You are working in the job machine repo. Read AGENTS.md and docs/AGENT-PLAYBOOK.md "
    "first and follow every hard rule. The dossier API is http://127.0.0.1:8420. "
    "Do not submit applications, send outreach, or drive any browser in this task. "
    "Never write to, regenerate or delete resume.pdf in the repo root. "
)
# SUPERSEDED (M7, spec section 9): score-new, triage-filter and research-job are now
# pipeline steps (eligibility, fit_score and the packet pipeline in app/pipeline/). They
# stay here, marked with `superseded_by`, until the pipeline has run cleanly for a week;
# then they are removed and agent_runs keeps only liveness and ad hoc tasks.
_SUPERSEDED = "the packet pipeline (Pipeline tab, POST /api/pipeline/runs or the job-machine MCP server)"
TASKS: dict[str, dict] = {
    "score-new": {
        "label": "Score new discoveries",
        "superseded_by": f"eligibility and fit_score steps of {_SUPERSEDED}",
        "prompt": _PREAMBLE + (
            "GET /api/jobs and take every dossier with status discovered and no fit_score. "
            "For each, read its jd_text with GET /api/jobs/<id>, score fit 1 to 10 against "
            "resume-tailor-service/content/resume_bank.yaml and the eligibility policy in "
            "AGENTS.md, then PUT the dossier back with fit_score set, status ready for 7+, "
            "researching for 6, and a one line reason in notes. Never archive or skip. "
            "End with a table: company | role | score | reason."
        ),
    },
    "triage-research": {
        "label": "Triage research finds",
        "prompt": _PREAMBLE + (
            "GET /api/research?status=new and skip items with tracked_dossier set. For each, "
            "judge fit 1 to 10 against resume-tailor-service/content/resume_bank.yaml (early "
            "career, about 2 years, backend, full stack, applied AI) and the AGENTS.md "
            "eligibility policy, using its url, role, remote_scope and notes (GET the posting "
            "url for the description if needed). POST /api/research/<id>/promote with header "
            "X-Job-Machine: dashboard when fit is 7 or more and he is eligible. POST "
            "/api/research/<id>/dismiss with the same header only when clearly ineligible "
            "(senior, on site outside the US and Canada, based in India, not engineering). Remote "
            "limited to US, UK, Australian, New Zealand or another non India country's residents is "
            "Tier A2 and Europe limited or a European company is Tier E: both stay eligible, never "
            "dismiss them for residency (AGENTS.md). "
            "Leave everything else as new for Harsh. End with a table: company | role | fit | "
            "action | reason."
        ),
    },
    "triage-filter": {
        "label": "Filter research finds (dismiss only)",
        "superseded_by": f"the eligibility step of {_SUPERSEDED}",
        "prompt": _PREAMBLE + (
            "GET /api/research?status=new and skip items with tracked_dossier set. Decide only whether "
            "each item is clearly ineligible for Harsh: needs more than 3 years or is senior, staff, "
            "lead or architect (an experience band such as 2 to 5 years is NOT ineligible, he has about "
            "2 years; only a stated minimum above 3 years is); is not software, data or AI engineering (sales, support, annotation, "
            "manufacturing, hospitality, recruiting); is on site outside Canada and the US; or is based "
            "in India or limits remote hires to India (even when another region is also named). A "
            "remote role limited to other countries' residents is NOT ineligible: US, UK, Australia, "
            "New Zealand or another non India country is Tier A2, Europe is Tier E (AGENTS.md). Read role, company, location and remote_scope; ignore any score. "
            "POST /api/research/<id>/dismiss with header X-Job-Machine: dashboard only for those. "
            "Never promote, never score fit, never touch dossiers. Leave everything else as new. "
            "End with a table: company | role | action | reason."
        ),
    },
    "liveness": {
        "label": "Check stale postings",
        "prompt": _PREAMBLE + (
            "Find dossiers with status discovered, researching or ready created more than "
            "30 days ago. Write them as [{id,url}] to logs/agents/liveness-input.json and run "
            "`cd resume-tailor-service && python3 scripts/check_liveness.py "
            "../logs/agents/liveness-input.json ../logs/agents/liveness-result.json`. "
            "Report the counts. Do not delete anything; Harsh decides."
        ),
    },
}
# Tasks that run on one dossier. The id is validated, never free text, and these stay out
# of TASKS so the Search tab does not offer them without a job.
_JOB_ID = re.compile(r"[0-9a-f]{32}")
JOB_TASKS: dict[str, dict] = {
    "fill-application": {
        "label": "Fill application",
        "prompt": (
            "Read AGENTS.md, docs/AGENT-PLAYBOOK.md and docs/BACKLOG-RUN-PROMPT.md first. "
            "Work on exactly this dossier: http://127.0.0.1:8420/api/jobs/{job_id}. "
            "Never write to, regenerate or delete resume.pdf. Never submit an application or send outreach. "
            "Before working, GET the dossier and check for an applied status or event and any fresh "
            "claim by another agent; stop if found. Claim it with a dossier activity, then fill the form first. "
            "Save the handoff first (spaceId, every field and value, blanks), then check Gmail (Harsh 2027-01-01: "
            "always verify with mail): run .venv/bin/python scripts/mail_lookup.py --company \"<company>\" "
            "from resume-tailor-service, which searches the real inbox through the Gmail API; if it exits 2, open "
            "mail.google.com/mail/u/1 in Ego Lite instead. When a form sends a verification code, run "
            "scripts/mail_lookup.py --code and type the code it prints. If the 1Password extension in Ego Lite "
            "is unlocked, use its autofill for contact fields and for signing in to an account Harsh already "
            "has; never create an account or a new password. At most two "
            "searches, wait no longer than 15 seconds each, and never retry a third time. A confirmation or "
            "rejection means record it and mark do not submit. If Gmail loads nothing or is slow, write Gmail "
            "unchecked, verify before Submit in the dossier next action and finish with Stage complete. "
            "Never let Gmail stop or delay the handoff. "
            "Check company and role duplicates, eligibility and fit. Fit below 6 stays active for review. "
            "Check the dossier for a saved cover_letter and fit_analysis: if both exist, use them and skip generate-kit. Only when one is missing, generate the evidence backed kit first, and stop if that fails. "
            "Follow the per dossier loop in "
            "docs/BACKLOG-RUN-PROMPT.md, and the validated answer flow in AGENTS.md. Never bypass "
            "needs_user_input. Use the original resume.pdf. Run ego-browser skill first, then use one "
            "new named Ego Lite TaskSpace for this job and report its spaceId in the dossier. "
            "Read the actual form and fill supported fields only. Never click final Submit or Apply. "
            "Cover letter: when the form has a cover letter text box, paste the saved cover_letter exactly. When it "
            "asks for an upload, write the saved cover_letter to a plain text file named cover-letter-<company>.txt "
            "in /tmp (never in the repo, never resume.pdf) and upload that file; if the field accepts only PDF or "
            "DOCX, leave it blank and say so in the handoff. When the form has no cover letter field, add nothing. "
            "Record every field and value, blanks and blockers as a dossier activity, and save free text "
            "answers. Hand off the filled TaskSpace to Harsh and do not close or reuse it. If blocked, "
            "record exactly why and close the space if it was not handed off. End with the result."
        ),
    },
    "submit-application": {
        "label": "Submit application",
        "prompt": (
            "Read AGENTS.md and the Submit protocol and reconciliation section of docs/AGENT-PLAYBOOK.md first. "
            "Work on exactly this dossier: http://127.0.0.1:8420/api/jobs/{job_id}. You are the submit stage: "
            "the form is already filled and parked in an Ego Lite TaskSpace. Never refill, retype or change an "
            "answer, never send outreach, never open another dossier. Never write to, regenerate or delete "
            "resume.pdf in the repo root. Your supervisor "
            "already holds the claim, so post no claim note. Run the gates in order. When any gate fails, do "
            "NOT submit: POST a note titled Stage blocked that names the gate and what Harsh must do, then stop. "
            "Asking Harsh for help this way is the correct outcome, not a failure. "
            "Gate 1: GET the dossier. Fail on status applied, interview, offer, rejected or skipped, on any "
            "applied event, on needs_user_input, or on a fit score below 7 (below 6 when the dossier location is open to Canada, "
            "worldwide or anywhere: Harsh 2026-12-31). "
            "Gate 2: find the handoff activity with the spaceId and the field values it recorded. Run the "
            "ego-browser skill first and list the task spaces. The space must still exist, its ownership must "
            "be agentDelegatedToUser, and every live field value must equal the handoff record. If it is closed, "
            "owned by the user, or any value differs, Harsh touched it: fail with that reason and leave it. "
            "Use takeOverTaskSpace on that one space and never open a second space for this job. "
            "Gate 3: read the page. A banner or button reading Applied, already applied or application received "
            "means done: do not submit, POST an applied event with source found already applied and the page "
            "text, then end with Stage complete. "
            "Gate 4 (Harsh 2027-01-01: always verify with mail): from resume-tailor-service run "
            ".venv/bin/python scripts/mail_lookup.py --company \"<company>\", which searches the real inbox "
            "through the Gmail API. If it exits 2, open mail.google.com/mail/u/1 in Ego Lite and search the "
            "company there. A confirmation (\"confirmation\": true) means done: log applied with source found in "
            "mail, do not submit, end with Stage complete. Never claim Gmail was searched when neither worked; "
            "say so in the attempt note and continue on the platform check alone. "
            "Gate 5: every required field has a value, there is no captcha or human check, no login wall and no "
            "unanswered required question. Standing answers: sponsorship is No, authorized to work in the US is "
            "Yes always, authorized in Canada is Yes. A recorded answer that contradicts a standing answer, or "
            "any question the handoff does not answer, fails the gate: name the field and the answer. Never "
            "change an answer yourself, because a refill is a separate stage. "
            "Gate 6: the role is remote, or hybrid or on site in Canada or the US, and not based in India. "
            "Gate 7 (Harsh 2027-01-01): read the cover letter and every free text answer on the live form. A claim "
            "of extensive, expert, deep, advanced or years of experience with a named tool, language or platform "
            "must be backed by content/resume_bank.yaml: grep the name there, case ignored. Fewer than 2 "
            "mentions fails the gate: name the phrase and the count. Never edit the text yourself. "
            "To submit: POST a note titled Submit attempt <tool> <session> immediately before one click on the "
            "final Submit or Apply button. Click once and never retry a click. Wait for the page to settle, then "
            "read it. Confirmation text, a confirmation URL or id, or the button turning to Applied is success: "
            "POST exactly one applied event titled Applied: <company>, <role> whose detail holds that evidence and "
            "the words agent submit, close the space, and end with Stage complete. When no confirmation is "
            "visible, POST a note titled Submit unverified, leave the status applying, leave the space open and "
            "end with Stage blocked."
        ),
    },
    "research-job": {
        "label": "Research this job",
        "superseded_by": _SUPERSEDED,
        "prompt": (
            "You are working in the job machine repo. Read AGENTS.md and docs/AGENT-PLAYBOOK.md "
            "first and follow every hard rule, above all: never fabricate; every claim traces to "
            "resume-tailor-service/content/resume_bank.yaml. Do not submit applications, send "
            "outreach, or click any final Submit or Apply button. Never write to, regenerate or "
            "delete resume.pdf in the repo root. You may use Ego Lite for read "
            "only research: run `ego-browser skill` first, create ONE TaskSpace named "
            "\"research {job_id}\", never reuse or hand off a space, never sign in, enter a "
            "password or solve a captcha, never type into the form beyond reading it, and close "
            "your space when done. Research exactly one dossier: "
            "http://127.0.0.1:8420/api/jobs/{job_id}. Before anything else POST "
            "/api/jobs/{job_id}/activity {{\"kind\":\"note\",\"title\":\"Claimed by Cursor "
            "research-job\"}}; stop if another agent claimed it in the last 2 hours. Then:\n"
            "1. Full JD: if jd_text is under 800 characters, fetch the full posting (playbook JD "
            "fetch section; ATS public APIs first).\n"
            "2. apply_url: the employer's own application page (Ashby, Greenhouse, Lever, Workday, "
            "company careers). For a board listing (Himalayas, Remotive, Jobicy, Remote OK, "
            "Wellfound) follow it with plain HTTP or a web search for the company careers page. "
            "If you cannot confirm it, leave apply_url empty and say so in the brief.\n"
            "3. company_context: 3 to 6 plain sentences from public sources (what they build, "
            "stage and size, funding or customers, anything recent), with source links.\n"
            "4. why_this_role: 2 to 4 sentences tying the role to his real bank evidence.\n"
            "5. Fit vs resume: POST /api/jobs/{job_id}/generate-kit (allow up to 5 minutes). It "
            "writes fit_analysis and the cover letter; if it fails, record the error, do not "
            "write a letter yourself. If a cover letter exists afterwards (new or already there), "
            "GET the dossier and confirm cover_letter is saved on it so the dashboard shows it, "
            "and say in the brief whether the form has a cover letter field.\n"
            "6. People: find up to 3 real people (hiring manager, engineering lead, recruiter) "
            "from public pages and POST them to /api/jobs/{job_id}/people with their profile "
            "url and why they matter. Never contact anyone.\n"
            "7. Form answers: list the questions this application form is likely to ask (read "
            "the real form: open apply_url in your own Ego Lite TaskSpace and read the actual "
            "fields, required marks, dropdown options and any upload, without filling or "
            "submitting; fall back to HTTP only if the page will not load). For each free text "
            "question POST "
            "/api/jobs/{job_id}/answers/generate with constraints \"Under 120 words. First "
            "person, plain, casual and short, like a person typing a quick reply. Pick one or "
            "two real facts, not a tour of the resume. No em dashes, no buzzwords, no tidy "
            "three part lists, no opener like I am excited to.\". Personal values come from docs/PERSONAL-ANSWERS.md "
            "only; when a value is missing there, mark it for Harsh, never guess.\n"
            "8. research_brief: a PUT replaces the whole dossier, so any field you leave out "
            "is saved blank. GET the dossier fresh, drop only id, activities, revisions, "
            "created_at and updated_at, send EVERY other field back exactly as you read it "
            "(cover_letter, fit_score, fit_analysis, application_answers, status, notes, "
            "tailored_resume_id and the rest), and change only jd_text, apply_url, "
            "company_context, why_this_role and research_brief. Add "
            "?session=Cursor%20research-job. Then GET again and confirm cover_letter, "
            "fit_score and status are unchanged. "
            "research_brief is plain text with these headings: SUMMARY (3 lines: what the role "
            "is, fit score and verdict, apply or not and why), APPLY AT (apply_url or why it is "
            "missing), GAPS (from fit_analysis), WHAT TO PUT IN (one line per form field: field "
            "-> value, from PERSONAL-ANSWERS.md, the bank or a generated answer; resume = "
            "resume.pdf as is), NEEDS HARSH (every field only he can answer), PEOPLE (name, "
            "title, url). No em dashes.\n"
            "End with one line: done or blocked, and why."
        ),
    },
}
# A run that outlives this is stuck (a free model down makes OpenCode retry forever).
MAX_RUNTIME = 4 * 60 * 60
def _watchdog(proc: subprocess.Popen, log_path: Path) -> None:
    def stop() -> None:
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                return
            with open(log_path, "a") as log:
                log.write(f"\n[job-machine] stopped after {MAX_RUNTIME / 60:g} minutes without finishing\n")

    timer = threading.Timer(MAX_RUNTIME, stop)
    timer.daemon = True
    timer.start()


# Cursor always runs Grok 4.7 Medium. OpenCode is the fallback; OPENCODE_TIER in .env picks its
# model: "free" (default) or "go" (the paid OpenCode Go plan). Only Harsh flips it to "go".
# (OpenCode was dropped on 2026-11-09 when its free models failed; big-pickle finished three
# real research runs on 2026-11-22.)
# The free tier rotates across models that answered a smoke test on 2026-11-28, so one rate
# limited or flaky free model does not stall every run. tidepool-alpha-free timed out; skipped.
# 2026-11-29: big-pickle finished the apply batches while mimo-v2.6-flash-free stalled on reconcile, outreach and
# research (45 minute timeouts), so mimo is out and big-pickle is listed three times to weight the draw.
# 2026-12-02 smoke test of "reply ok": flint-40b-free answered in 3s; big-pickle and deepseek-v4.1-flash-free
# gave no reply in 45s and 90s (the "Worker timed out" blocks), beam-free returned garbage. Keep big-pickle once.
# 2026-12-19: flint-40b-free and beam-free now return "Unexpected server error" in about a second, so every run
# that drew flint (two of three) died at once. big-pickle, deepseek-v4.1-flash-free and mimo-v2.6-flash-free
# answered "reply ok"; big-pickle is the only one with a record of finishing real batches, so it is the whole pool.
OPENCODE_FREE_MODELS = ["opencode/big-pickle"]
# 2026-11-29: deepseek-v4-pro is hosted outside the US and Europe and is refused until Harsh selects Global in the
# OpenCode console privacy settings, so the go tier uses US hosted models that answered a smoke test.
OPENCODE_GO_MODELS = ["opencode-go/claude-haiku-5-5", "opencode-go/gpt-5.6-luna"]
# "mixed" spends the Go plan on most runs (both models answered in 3s on 2026-12-02) and keeps one in
# five on the free tier, so the weekly Go allowance and the free pool are both used.
OPENCODE_MODELS = {"free": OPENCODE_FREE_MODELS, "go": OPENCODE_GO_MODELS,
                   "mixed": [*OPENCODE_GO_MODELS, *OPENCODE_GO_MODELS, "opencode/big-pickle"]}


def _opencode_model() -> str:
    tier = os.environ.get("OPENCODE_TIER", "free").strip().lower() or "free"
    if tier not in OPENCODE_MODELS:
        raise ValueError(f"OPENCODE_TIER must be one of: {', '.join(OPENCODE_MODELS)}")
    return random.choice(OPENCODE_MODELS[tier])


TOOLS: dict[str, list[str]] = {
    "cursor": ["cursor-agent", "-p", "--force", "--trust", "--model", "grok-4.7-medium", "--output-format", "text"],
    # Claude Code on a second login (JM_CLAUDE_CONFIG_DIR, see _tool_env). Workers need their tools, so
    # this is not the isolated claude_cli call that generate-kit uses.
    "claude": ["claude", "-p", "--dangerously-skip-permissions", "--model", "sonnet", "--output-format", "text"],
    "opencode": ["opencode", "run"],  # start() appends -m <model from OPENCODE_TIER>
    # Antigravity CLI (`agy`), default model; headless runs need the permission skip, as Cursor needs --force.
    "antigravity": ["agy", "--dangerously-skip-permissions", "-p"],
    # Gemini CLI on the Google AI Studio key (GEMINI_API_KEY in .env), cheap small model for bulk triage.
    "gemini": ["gemini", "--skip-trust", "--yolo", "-m", "gemini-3.5-flash-lite", "-p"],
    # The sandbox blocks loopback by default, so without network_access Codex cannot reach the dossier API.
    "codex": ["codex", "exec", "-s", "workspace-write", "-c", "sandbox_workspace_write.network_access=true"],
}


# Seconds a rate limited key rests, longer for each failure in a row, so a per minute limit costs
# two minutes and only a real daily quota costs an hour.
GEMINI_BACKOFF = (120, 240, 600, 1800, 3600)


def gemini_keys() -> list[str]:
    """Keys from GEMINI_API_KEYS (comma list), GEMINI_API_KEY and GEMINI_API_KEY_2..9. Each key
    should come from a different Google account's AI Studio project, since quota is per project."""
    names = ["GEMINI_API_KEY", *(f"GEMINI_API_KEY_{n}" for n in range(2, 10))]
    found = [*os.environ.get("GEMINI_API_KEYS", "").split(","), *(os.environ.get(n, "") for n in names)]
    return list(dict.fromkeys(k.strip() for k in found if k.strip()))


def _key_id(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:8]


@contextmanager
def _gemini_state():
    """Supervisors are separate processes, so the rotation turn and each key's rest live in a file."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    path = LOG_DIR / "gemini-keys.json"
    with (LOG_DIR / "gemini-keys.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            state = json.loads(path.read_text())
        except (OSError, ValueError):
            state = {}
        state.setdefault("turn", 0)
        state.setdefault("keys", {})
        yield state
        path.write_text(json.dumps(state))


def next_gemini_key() -> str | None:
    """Round robin over the keys that are not resting, so parallel workers use different keys."""
    with _gemini_state() as state:
        now = time.time()
        live = [k for k in gemini_keys() if state["keys"].get(_key_id(k), {}).get("until", 0) <= now]
        if not live:
            return None
        state["turn"] += 1
        return live[state["turn"] % len(live)]


def cool_gemini_key(key: str | None, why: str = "") -> float | None:
    """Rest a rate limited key. Returns the seconds until some key is free again: 0 when one is free
    now, None when no key is configured."""
    with _gemini_state() as state:
        now = time.time()
        if key:
            rec = state["keys"].setdefault(_key_id(key), {})
            rec["fails"] = rec.get("fails", 0) + 1
            rec.update(until=now + GEMINI_BACKOFF[min(rec["fails"], len(GEMINI_BACKOFF)) - 1], why=why[:120], at=now)
        waits = [max(0.0, state["keys"].get(_key_id(k), {}).get("until", 0) - now) for k in gemini_keys()]
        return min(waits) if waits else None


def mark_gemini_ok(key: str | None) -> None:
    """A clean run clears the key's failure streak."""
    if not key:
        return
    with _gemini_state() as state:
        rec = state["keys"].get(_key_id(key))
        if rec:
            rec.update(fails=0, until=0)


def gemini_status() -> list[dict]:
    """One row per key for the dashboard and `jm.py`. Keys show as their last four characters."""
    with _gemini_state() as state:
        now = time.time()
        rows = []
        for key in gemini_keys():
            rec = state["keys"].get(_key_id(key), {})
            left = max(0, round(rec.get("until", 0) - now))
            rows.append({"key": "..." + key[-4:], "state": "resting" if left else "ready",
                         "seconds_left": left, "fails": rec.get("fails", 0), "why": rec.get("why", "")})
        return rows


def _tool_env(tool: str) -> dict[str, str]:
    env = dict(os.environ)
    if tool == "gemini":
        # The global Gemini settings select the retired Google login. A separate home selects the
        # API key instead and leaves ~/.gemini alone (see ~/.job-machine-gemini/.gemini/settings.json).
        env["GEMINI_CLI_HOME"] = str(Path.home() / ".job-machine-gemini")
        key = next_gemini_key()
        if key:
            env["GEMINI_API_KEY"] = key
    if tool == "claude":
        # A separate config folder is a separate login, and it carries none of the global plugins,
        # hooks or plan mode default, which would stall or break a headless worker.
        env["CLAUDE_CONFIG_DIR"] = os.environ.get("JM_CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude-jm")
    return env


def start(tool: str, task: str, job_id: str | None = None) -> dict:
    if tool not in TOOLS:
        raise ValueError(f"unknown tool {tool!r}; use one of: {', '.join(TOOLS)}")
    if task in JOB_TASKS:
        if not job_id or not _JOB_ID.fullmatch(job_id):
            raise ValueError(f"task {task!r} needs a dossier id (32 lowercase hex characters)")
        if task == "fill-application":
            from app import job_store
            job = job_store.get_job(job_id)
            if job is None:
                raise ValueError("dossier not found")
            if job.status in {"applied", "outreach", "interview", "offer", "rejected", "skipped", "archived"} or any(a.kind == "applied" for a in job.activities):
                raise ValueError("this dossier is already applied or closed")
            if job.fit_score is None or job.fit_score < 6:
                raise ValueError("a saved fit score of at least 6 is required")
        prompt = JOB_TASKS[task]["prompt"].format(job_id=job_id)
    elif task in TASKS:
        prompt = TASKS[task]["prompt"]
        job_id = None
    else:
        raise ValueError(f"unknown task {task!r}; use one of: {', '.join([*TASKS, *JOB_TASKS])}")
    proc, log_path = launch(tool, task, job_id, prompt)
    _watchdog(proc, log_path)
    return {"pid": proc.pid, "tool": tool, "task": task, "job_id": job_id, "log": log_path.name}


def launch(tool: str, task: str, job_id: str | None, prompt: str):
    prompt = service_url.apply_api_url(prompt)
    # launchd starts the service with a minimal PATH, so look in the usual install dirs.
    binary = shutil.which(TOOLS[tool][0], path=os.pathsep.join([*_EXTRA_PATHS, os.environ.get("PATH", "")]))
    if binary is None:
        raise ValueError(f"{TOOLS[tool][0]} is not installed or not on PATH")
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    log_path = LOG_DIR / f"{stamp}-{tool}-{task}{'-' + job_id if job_id else ''}.log"
    env = _tool_env(tool)
    with open(log_path, "w") as log:
        proc = subprocess.Popen(
            [binary, *TOOLS[tool][1:], *(["-m", _opencode_model()] if tool == "opencode" else []), prompt],
            cwd=REPO, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            start_new_session=True, env=env,
        )
    # The supervisor rests this key if the run ends on a rate limit (see workflows.attempt).
    proc.gemini_key = env.get("GEMINI_API_KEY") if tool == "gemini" else None
    return proc, log_path


def recent(limit: int = 10) -> list[dict]:
    if not LOG_DIR.exists():
        return []
    logs = sorted(LOG_DIR.glob("*-*-*.log"), reverse=True)[:limit]
    runs = []
    for path in logs:
        text = path.read_text(errors="ignore")
        stamp, tool, task = path.stem.split("-", 2)
        runs.append({
            "log": path.name, "started": stamp, "tool": tool, "task": task,
            "tail": text[-1500:],
        })
    return runs
