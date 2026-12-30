#!/usr/bin/env python3
"""One trigger for the job machine: pick dossiers, start workflows, report, check health, read logs.

    .venv/bin/python scripts/jm.py research --n 10 --tier A --min-fit 7 --exclude cursor,gemini
    .venv/bin/python scripts/jm.py apply --n 5 --only opencode --dry
    .venv/bin/python scripts/jm.py outreach --n 5
    .venv/bin/python scripts/jm.py status
    .venv/bin/python scripts/jm.py health
    .venv/bin/python scripts/jm.py logs --tool opencode -n 40

`research` and `apply` start workflows through the dashboard API (the supervisor runs two at
once and keeps the queue after the chat ends). `apply` runs the `prepare` goal, which fills the
form and stops at handoff for Harsh. `outreach` only lists candidates: drafting and sending stay
in a Claude session behind the preview and confirm token. Nothing here submits or sends.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

SERVICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SERVICE))
from app import service_url  # noqa: E402
from app.regions import hiring_priority, reviewed_tier, work_priority_tier  # noqa: E402

REPO = SERVICE.parent
API = (os.environ.get("JOB_MACHINE_API") or os.environ.get("RESUME_TAILOR_URL") or "http://127.0.0.1:8420").strip().rstrip("/")
TOOLS = ("cursor", "codex", "opencode", "antigravity", "gemini", "claude")
ACTIVE = {"queued", "running"}
LANES = {
    # lane: (workflow goal or None, statuses the lane draws from)
    "research": ("research", {"discovered", "researching"}),
    "apply": ("prepare", {"ready"}),
    "outreach": (None, {"ready", "applying", "applied"}),
}
TIER = re.compile(r"Tier (A2|A|B|E)\b")


def call(path: str, body: dict | None = None):
    request = urllib.request.Request(
        API + path,
        data=None if body is None else json.dumps(body).encode(),
        headers=service_url.api_headers({"Content-Type": "application/json", "X-Job-Machine": "dashboard"}),
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def tier_of(job: dict) -> str | None:
    assigned = job.get("reviewed_tier") or reviewed_tier(job.get("research_brief"), job.get("next_action"))
    if not assigned:
        old_notes = TIER.findall(job.get("notes") or "")
        assigned = old_notes[-1] if old_notes else ""
    return work_priority_tier(assigned, job.get("fit_score"), job.get("work_mode") or "",
                              (job.get("discovery_region") or {}).get("posted", "")) or None


def parse_tools(value: str | None) -> list[str]:
    tools = [item.strip() for item in (value or "").split(",") if item.strip()]
    unknown = [tool for tool in tools if tool not in TOOLS]
    if unknown:
        sys.exit(f"Unknown agent: {', '.join(unknown)}. Choose from {', '.join(TOOLS)}")
    return tools


def excluded(args) -> list[str]:
    exclude = parse_tools(args.exclude)
    only = parse_tools(args.only)
    if only:
        exclude = [tool for tool in TOOLS if tool not in only]
    return exclude


# --startups: small company roles only, from any source (2026-12-30: the old source list
# matched only Wellfound and a few boards, so LinkedIn and board startups never showed up).
# Big names, low priority, a stated headcount of 1,000+ in the notes, YC listings (quota
# limited) and staffing or blocked firms stay out.
BIG_COMPANIES = ("stripe", "reddit", "twilio", "dropbox", "doordash", "adobe", "canonical", "affirm",
                 "deloitte", "cgi", "texas instruments", "warner music", "bentley systems", "asics",
                 "keywords studios", "td ", "supabase", "gitlab", "tailscale", "mercor", "handshake")


def small_startup(job: dict) -> bool:
    from app.ranking import is_big_company, is_blocked_company, is_yc_listing

    company = job.get("company") or ""
    source = job.get("source") or ""
    if any(big in f"{company.lower()} " for big in BIG_COMPANIES) or is_blocked_company(company):
        return False
    # Universities, institutes and hospitals are not startups (outreach rule, 2026-12-27), and a
    # "|" in the name is a job ad title read as the company.
    if "|" in f"{company} {job.get('role') or ''}" or re.search(r"\b(?:university|college|institute|hospital|health system)\b", company, re.I):
        return False
    if source.startswith(("YC", "Y Combinator")) or is_yc_listing(source, company, job.get("job_url") or ""):
        return False
    return not is_big_company(company, job.get("priority") or "", job.get("notes") or "")


def pick(args) -> int:
    goal, statuses = LANES[args.lane]
    jobs = call("/api/jobs")
    jobs = jobs if isinstance(jobs, list) else jobs.get("jobs", [])
    busy = {run["job_id"] for run in call("/api/workflows") if run["status"] in ACTIVE}
    rows = []
    for job in jobs:
        if job["status"] not in statuses or job["id"] in busy:
            continue
        if args.startups and not small_startup(job):
            continue
        floor = max(args.min_fit, 8) if args.lane == "outreach" else args.min_fit
        if (job.get("fit_score") or 0) < floor:
            continue
        if args.tier and tier_of(job) != args.tier:
            continue
        if args.lane == "outreach" and (job.get("person_count") or 0) > 0:
            continue
        rows.append(job)
    # Same order as the dashboard: tier and location, then priority (dream, high, normal, low such
    # as big companies), then best fit.
    rank = {"dream": 0, "high": 1, "normal": 2, "low": 3}
    rows.sort(key=lambda job: (hiring_priority(job, tier_of(job) or "").order,
                               rank.get(job.get("priority"), 2),
                               -(job.get("fit_score") or 0), job.get("updated_at") or ""))
    rows = rows[: args.n]
    if not rows:
        print(f"No {args.lane} candidates match (min fit {args.min_fit}, tier {args.tier or 'any'}).")
        return 0
    exclude = excluded(args)
    verb = "Would start" if args.dry or goal is None else "Starting"
    note = f" excluding {', '.join(exclude)}" if exclude else ""
    print(f"{verb} {len(rows)} {args.lane} item(s){note}:")
    for job in rows:
        label = f"  fit {job.get('fit_score')} {tier_of(job) or '-':>2}  {job['company']} | {job['role']}"
        if goal is None or args.dry:
            print(label + f"  [{job['id'][:8]}]")
            continue
        try:
            run = call("/api/workflows", {"job_id": job["id"], "goal": goal, "exclude": exclude})
            print(label + f"  -> workflow {run['id'][:8]} {run['status']}")
        except urllib.error.HTTPError as error:
            print(label + f"  -> refused: {error.read().decode()[:120]}")
    if goal is None:
        print("\nOutreach is drafted in the Claude session (preview, then confirm token). Nothing was sent.")
    return 0


def ago(iso: str | None) -> str:
    if not iso:
        return "never"
    seconds = max(0, int((datetime.now(timezone.utc) - datetime.fromisoformat(iso)).total_seconds()))
    return f"{seconds}s" if seconds < 60 else f"{seconds // 60}m" if seconds < 3600 else f"{seconds // 3600}h"


def status(_args) -> int:
    runs = call("/api/workflows")
    groups: dict[str, list[dict]] = {}
    for run in runs:
        groups.setdefault(run["status"], []).append(run)
    print("== workflows ==")
    for name in ("running", "queued", "blocked", "completed"):
        rows = groups.get(name, [])
        print(f"{name}: {len(rows)}")
        for run in rows[:6 if name == "completed" else 12]:
            tool = f" on {run['tool']}" if run.get("tool") else ""
            print(f"  {run['company']} | {run['role']}  {run['goal']}/{run['stage']}{tool}  {ago(run.get('updated'))} ago")
            if name == "blocked":
                print(f"    {run.get('detail', '')[:150]}")
    # Same thresholds as the dashboard's Needs action panel (dashboard/src/lib/activity.ts).
    now = datetime.now(timezone.utc)

    def minutes(iso):
        return int((now - datetime.fromisoformat(iso)).total_seconds() // 60) if iso else 0

    flagged = []
    for run in runs:
        who = f"{run['company']} | {run['role']}"
        if run["status"] == "blocked":
            flagged.append((2, f"BLOCKED   {who}: {run.get('detail', '')[:100]}"))
        elif run["status"] == "queued" and minutes(run["events"][-1]["at"]) >= 30:
            flagged.append((1, f"QUEUED    {who}: waiting {minutes(run['events'][-1]['at'])}m for a worker"))
        elif run["status"] == "running":
            if minutes(run["events"][0]["at"]) >= 25:
                flagged.append((2, f"TOO LONG  {who}: running {minutes(run['events'][0]['at'])}m in {run['stage']}"))
            elif (run.get("quiet_minutes") or 0) >= 10:
                flagged.append((1, f"QUIET     {who}: no log output for {run['quiet_minutes']}m"))
    stale = [job for job in call("/api/jobs") if job["status"] == "applying" and minutes(job["updated_at"]) >= 24 * 60]
    print("\n== needs action ==")
    for _, text in sorted(flagged, reverse=True):
        print("  " + text)
    if stale:
        oldest = max(stale, key=lambda job: minutes(job["updated_at"]))
        print(f"  STALLED   {len(stale)} application(s) in applying for over 24h, oldest: "
              f"{oldest['company']} ({minutes(oldest['updated_at']) // 1440}d)")
    if not flagged and not stale:
        print("  nothing stuck")
    # Claude's plan limits are only known from its own /usage, so refresh the snapshot first.
    try:
        shown = subprocess.run(["claude", "-p", "/usage"], capture_output=True, text=True, timeout=60).stdout
        call("/api/system/claude-usage", {"text": shown})
    except (OSError, subprocess.SubprocessError, urllib.error.HTTPError):
        pass
    stats = call("/api/system/stats?refresh=true")
    usage = (stats.get("ai_usage") or {})
    print("\n== agents ==")
    for agent in usage.get("agents", []):
        extra = f" ({agent['detail']})" if agent["status"] == "blocked" and agent.get("detail") else ""
        print(f"  {agent['tool']:<12} {agent['label']}{extra}")
    # Claude and Codex are subscriptions: capacity is the plan's own usage window (5 hour and
    # weekly percent used), not a dollar budget. Spend stays as information for the rest.
    print("\n== capacity (plan limits, % left) ==")
    limits = usage.get("limits") or {}
    for name in ("claude", "codex"):
        snap = limits.get(name)
        if not snap:
            hint = " (paste /usage into the dashboard to refresh)" if name == "claude" else ""
            print(f"  {name:<12} no usage snapshot{hint}")
            continue
        parts = []
        for label, key in (("5h", "five_hour"), ("week", "weekly")):
            win = snap.get(key)
            if not win or win.get("used_pct") is None:
                continue
            reset = win.get("resets_text") or win.get("resets_at") or "?"
            parts.append(f"{label} {100 - win['used_pct']:.0f}% left (resets {reset})")
        print(f"  {name:<12} " + ("  ".join(parts) or "no usage snapshot"))
    print("\n== spend (today / week, USD) ==")
    for row in usage.get("providers", []):
        if row["provider"] in ("claude", "codex"):
            print(f"  {row['provider']:<12} today {row['day']:.2f}  week {row['week']:.2f}  (plan limit above)")
            continue
        def left(spent, budget):
            return "no limit" if not budget else (f"{budget - spent:.2f} left" if spent < budget else f"OVER by {spent - budget:.2f}")
        print(f"  {row['provider']:<12} today {row['day']:.2f} ({left(row['day'], row['day_budget'])})  "
              f"week {row['week']:.2f} ({left(row['week'], row['week_budget'])})")
    return 0


def health(_args) -> int:
    problems = 0

    def line(ok: bool, text: str):
        nonlocal problems
        problems += 0 if ok else 1
        print(("ok    " if ok else "FIX   ") + text)

    try:
        runs = call("/api/workflows")
        line(True, f"dashboard answering on {API} ({len(runs)} workflows)")
    except Exception as error:  # noqa: BLE001
        line(False, f"dashboard not answering: {error}")
        return 1
    # Code freshness: the service loads Python once, so a newer file means a restart is due.
    ps = subprocess.run(["pgrep", "-f", "uvicorn app.main:app"], capture_output=True, text=True).stdout.split()
    if ps:
        started = subprocess.run(["ps", "-o", "lstart=", "-p", ps[0]], capture_output=True, text=True).stdout.strip()
        start_ts = datetime.strptime(started, "%a %b %d %H:%M:%S %Y").timestamp()
        newer = [p.name for p in (SERVICE / "app").rglob("*.py") if p.stat().st_mtime > start_ts]
        line(not newer, "service is running the latest Python" if not newer
             else f"service started before these changed, restart it: {', '.join(sorted(newer)[:6])}")
    git = subprocess.run(["git", "status", "--short"], cwd=SERVICE, capture_output=True, text=True).stdout.strip()
    line(not git, "git tree clean" if not git else f"{len(git.splitlines())} uncommitted file(s)")
    # Dashboard bundle freshness: the served bundle must be newer than every source file.
    src = max((p.stat().st_mtime for p in (SERVICE / "dashboard/src").rglob("*") if p.is_file()), default=0)
    bundle = max((p.stat().st_mtime for p in (SERVICE / "app/static/assets").glob("*.js")), default=0)
    line(bundle >= src, "dashboard bundle is built from the latest source" if bundle >= src
         else "dashboard source is newer than the built bundle, run: cd dashboard && npm run build")
    # MCP: registered for Claude and answering on stdio.
    config = REPO / ".mcp.json"
    registered = config.exists() and "job-machine" in config.read_text()
    line(registered, "job-machine MCP is registered in .mcp.json" if registered
         else "job-machine MCP is not registered in .mcp.json")
    init = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "jm", "version": "0"}}})
    try:
        out = subprocess.run([sys.executable, "-m", "app.mcp_server"], cwd=SERVICE, input=init + "\n",
                             capture_output=True, text=True, timeout=25).stdout
        line('"tools"' in out, "job-machine MCP server starts and answers")
    except Exception as error:  # noqa: BLE001
        line(False, f"job-machine MCP server failed to start: {error}")
    for tool, binary in (("cursor", "cursor-agent"), ("codex", "codex"), ("opencode", "opencode"),
                         ("antigravity", "agy"), ("gemini", "gemini")):
        found = subprocess.run(["which", binary], capture_output=True, text=True).stdout.strip()
        line(bool(found), f"{tool} CLI installed" if found else f"{tool} CLI not on PATH")
    for agent in call("/api/system/stats").get("ai_usage", {}).get("agents", []):
        if agent["status"] == "blocked":
            line(False, f"{agent['tool']}: {agent['label']} ({agent.get('detail', '')})")
    print(f"\n{'All good.' if not problems else str(problems) + ' thing(s) need attention.'}")
    return 1 if problems else 0


def logs(args) -> int:
    agents_dir = REPO / "logs" / "agents"
    if args.dashboard:
        target = REPO / "logs" / "dashboard.log"
    else:
        files = sorted(agents_dir.glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
        if args.tool:
            files = [p for p in files if f"-{args.tool}-" in p.name]
        if args.job:
            files = [p for p in files if args.job in p.name]
        if not files:
            print("No matching agent logs.")
            return 0
        if not args.show:
            print("Newest agent logs (pass --show N to read one, --dashboard for the service log):")
            for index, path in enumerate(files[:15], 1):
                print(f"  {index:>2}. {datetime.fromtimestamp(path.stat().st_mtime):%H:%M:%S}  {path.stat().st_size:>8}B  {path.name}")
            return 0
        target = files[args.show - 1]
    print(f"== {target.name} (last {args.n} lines) ==")
    skip = ("unknown format", "google-duration")
    lines = [line for line in target.read_text(errors="replace").splitlines() if not any(s in line for s in skip)]
    print("\n".join(lines[-args.n:]))
    if args.follow:
        with target.open() as handle:
            handle.seek(0, 2)
            while True:
                chunk = handle.readline()
                if chunk:
                    print(chunk, end="")
                else:
                    time.sleep(1)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for lane in LANES:
        p = sub.add_parser(lane, help=f"pick and start the {lane} lane")
        p.set_defaults(func=pick, lane=lane)
        p.add_argument("--n", type=int, default=5, help="how many dossiers")
        p.add_argument("--tier", choices=["A", "A2", "B", "E"])
        p.add_argument("--min-fit", type=int, default=7)
        p.add_argument("--exclude", help="comma list of agents to skip, e.g. cursor,gemini")
        p.add_argument("--only", help="comma list: use only these agents")
        p.add_argument("--dry", action="store_true", help="show the picks without starting anything")
        p.add_argument("--startups", action="store_true", help="small company roles only, no big names or YC")
    sub.add_parser("status", help="workflows, agents and spend").set_defaults(func=status)
    sub.add_parser("health", help="code, bundle, MCP and CLI checks").set_defaults(func=health)
    p = sub.add_parser("logs", help="list or read agent and service logs")
    p.set_defaults(func=logs)
    p.add_argument("--tool", choices=TOOLS)
    p.add_argument("--job", help="dossier id or prefix")
    p.add_argument("--show", type=int, help="read the Nth log in the list")
    p.add_argument("--dashboard", action="store_true", help="read the service log instead")
    p.add_argument("-n", type=int, default=40, help="lines to show")
    p.add_argument("--follow", action="store_true")
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
