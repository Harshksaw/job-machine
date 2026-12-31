"""Keep scraping job boards through Ego Lite with Cursor (Grok), on a timer.

    .venv/bin/python scripts/cursor_scrape.py --once              # one scrape pass, then exit
    .venv/bin/python scripts/cursor_scrape.py                     # loop forever (default every 45 min)
    .venv/bin/python scripts/cursor_scrape.py --every 30 --jitter 5
    .venv/bin/python scripts/cursor_scrape.py --dry-run           # print the prompt, run nothing

Each pass starts one `cursor-agent -p` that opens its own named Ego Lite TaskSpace, reads job
boards (read only), and stages finds with POST /api/research. It never applies, never sends
anything, never signs in, and never opens LinkedIn (restricted 2026-12-30; the breaker in
logs/outreach-sender-state.json stays as it is). Harsh promotes the good finds from the
dashboard Search tab. One pass at a time (lock file), boards rotate so each pass looks at a
different slice, and the loop backs off if Cursor reports a quota or balance error.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import random
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

SERVICE = Path(__file__).resolve().parent.parent
REPO = SERVICE.parent
sys.path.insert(0, str(SERVICE))
LOG_DIR = REPO / "logs" / "cursor-scrape"
STATE = LOG_DIR / "state.json"
LOCK = LOG_DIR / "scrape.lock"
CURSOR = ["cursor-agent", "-p", "--force", "--trust", "--model", "grok-4.7-medium", "--output-format", "text"]
PASS_TIMEOUT = 40 * 60
# Keep the Mac cool: scrape only while load is under this share of all cores (default 45%).
MAX_LOAD_SHARE = float(os.environ.get("JM_MAX_LOAD_SHARE", "0.45"))
QUOTA_WORDS = ("prepaid balance", "usage limit", "rate limit", "quota", "not logged in", "unauthorized")

# Boards that need a browser. No LinkedIn. Public API boards are covered by remote_boards.py and
# the ATS watchlist on the VPS, so this lane spends its browser time where an API does not reach.
SLICES = [
    ("Wellfound", "Wellfound remote software engineer, backend, full stack and AI roles (Harsh is logged in; read only)."),
    ("YC Work at a Startup", "workatastartup.com engineer roles, remote anywhere or open to Canada, entry level to 2 years only (AGENTS.md rule 9)."),
    ("Built In and Canada friendly", "builtin.com/jobs/remote/dev-engineering/entry-level, letsworkremotely, DailyRemote, NoDesk, RemoteLeaf, Jobgether."),
    ("Jobright", "jobright.ai recommendations for Harsh (he is logged in in Ego Lite); read only, stage the remote ones."),
    ("Company career pages", "career pages of small remote first startups in applied AI, developer tools and infrastructure; use Ashby, Greenhouse and Lever boards you can reach in the browser."),
]


def log(msg: str) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    print(line, flush=True)
    with (LOG_DIR / "scrape.log").open("a") as f:
        f.write(line + "\n")


def too_busy() -> str:
    """Reason to skip this pass, or empty. Looks at the 1 minute load against core count."""
    cap = (os.cpu_count() or 8) * MAX_LOAD_SHARE
    load = os.getloadavg()[0]
    return f"load {load:.1f} above cap {cap:.1f}" if load > cap else ""


def load_state() -> dict:
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {"turn": 0, "passes": 0, "last_ok": None}


def save_state(state: dict) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state))


def build_prompt(slice_name: str, slice_desc: str, space: str) -> str:
    return f"""You are a read only job scraper for Harsh Saw. This pass covers: {slice_name}.
{slice_desc}

1. Read AGENTS.md (eligibility, search policy, hard rules) and prompts/research-sweep.md
   (who we look for, how to stage a find). Follow them. Never print secrets or PII.
2. Run `ego-browser skill` and follow it. Create ONE TaskSpace named '{space}' and use only it.
   Never touch any other space (especially 0, 1 and 91). Keep at most 2 tabs open.
3. NEVER open linkedin.com. Never sign in, create an account, press Submit, Apply, Send or
   Connect, or message anyone. Read only, human pace, a few seconds between page loads.
4. Find remote engineering roles that fit (backend, full stack, applied AI, forward deployed,
   platform, up to about 3 years). Skip hybrid, on site, Canada only hiring, India based,
   senior and above, Canonical and micro1.
5. For each good role, check it is not already known: GET http://127.0.0.1:8420/api/jobs?limit=5000
   (match on job_url or company plus role) and the staged items. Then stage it exactly as
   prompts/research-sweep.md says with POST http://127.0.0.1:8420/api/research (header
   X-Job-Machine: dashboard), including the full JD text, the real apply url and a one line
   fit note. Use the shell and curl for the API, never page.fetch.
6. Stop after about 25 minutes or 15 new staged finds, whichever comes first. Use Ego Lite only,
   never Google Chrome, Chromium or Playwright. Do not run heavy local jobs (builds, tests, loops).
7. When done run task.finish({{ keep: [] }}) on your own space only.
8. Final line: `STAGED <n> | SKIPPED <m> | BLOCKED <reason or none>`.
Writing rules for anything you save: no em dashes, no hyphenated compound words."""


def one_pass(dry: bool) -> str:
    state = load_state()
    name, desc = SLICES[state["turn"] % len(SLICES)]
    space = f"scrape {name} {datetime.now():%m%d-%H%M}"
    prompt = build_prompt(name, desc, space)
    if dry:
        print(prompt)
        return "dry"
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    busy = too_busy()
    if busy:
        log(f"{busy}; skipping pass to stay cool")
        return "busy"
    with LOCK.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log("another scrape pass holds the lock, skipping")
            return "locked"
        out = LOG_DIR / f"{datetime.now():%Y%m%dT%H%M%S}-{name.split()[0].lower()}.log"
        log(f"pass {state['passes'] + 1}: {name} -> {out.name}")
        try:
            with out.open("w") as f:
                # nice 15 so a pass never competes with the foreground apps
                proc = subprocess.run(["nice", "-n", "15", *CURSOR, prompt], cwd=REPO, stdout=f, stderr=subprocess.STDOUT,
                                      timeout=PASS_TIMEOUT)
            code = proc.returncode
        except subprocess.TimeoutExpired:
            log(f"{name}: timed out after {PASS_TIMEOUT // 60} minutes; close space '{space}' by hand if it is still open")
            code = -1
    tail = out.read_text(errors="replace")[-1500:]
    result = tail.strip().splitlines()[-1] if tail.strip() else ""
    state["turn"] += 1
    state["passes"] += 1
    quota = any(w in tail.lower() for w in QUOTA_WORDS) and code != 0
    if code == 0:
        state["last_ok"] = datetime.now().isoformat(timespec="seconds")
    save_state(state)
    log(f"{name}: exit {code} | {result[:200]}")
    return "quota" if quota else ("ok" if code == 0 else "error")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--once", action="store_true", help="run one pass and exit")
    ap.add_argument("--every", type=int, default=45, help="minutes between passes (default 45)")
    ap.add_argument("--jitter", type=int, default=8, help="random extra minutes, so timing is not regular")
    ap.add_argument("--quiet-start", type=int, default=0, help="hour (local) to stop scraping, default 0")
    ap.add_argument("--quiet-end", type=int, default=6, help="hour (local) to resume, default 6")
    ap.add_argument("--dry-run", action="store_true", help="print the next prompt and exit")
    args = ap.parse_args()

    if args.dry_run:
        one_pass(True)
        return
    if args.once:
        sys.exit(0 if one_pass(False) in ("ok", "locked", "busy") else 1)

    backoff = 0
    while True:
        hour = datetime.now().hour
        if args.quiet_start <= hour < args.quiet_end:
            time.sleep(600)
            continue
        result = one_pass(False)
        if result == "busy":
            backoff = 0
            wait = 5 * 60  # look again soon
        elif result == "quota":
            backoff = min(backoff + 1, 4)
            wait = 30 * 60 * backoff
            log(f"Cursor quota or auth problem, backing off {wait // 60} minutes")
        else:
            backoff = 0
            wait = (args.every + random.randint(0, args.jitter)) * 60
        time.sleep(wait)


if __name__ == "__main__":
    main()
