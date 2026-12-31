#!/usr/bin/env python3
"""CPU guard for the Mac: pause Job Machine work when the machine runs hot, resume when it cools.

    python3 scripts/cpu_guard.py                 # loop: check every 15 s
    python3 scripts/cpu_guard.py --once          # one check, print the verdict, exit
    python3 scripts/cpu_guard.py --status        # show what is paused now
    python3 scripts/cpu_guard.py --resume        # let everything paused continue, exit
    python3 scripts/cpu_guard.py --hot 60 --cool 45 --strikes 3

Rule: total CPU use (all cores) at or above --hot percent for --strikes checks in a row pauses
our worker processes with SIGSTOP (nothing is killed, no work is lost). When use falls under
--cool percent they continue with SIGCONT. If a process stays paused longer than --max-pause
minutes it is stopped for real (SIGTERM) so a stuck run cannot hold a lock forever.

Only Job Machine workers are touched: Cursor, Gemini and OpenCode runs started by our scripts,
the workflow supervisors, the scrape loop and the fill workers. Never Ego Lite itself, the IDEs,
or an interactive Claude, Cursor or Antigravity session. Works on macOS (uses `top` and `ps`).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
STATE = REPO / "logs" / "cpu-guard-state.json"
LOG = REPO / "logs" / "cpu-guard.log"

# Command line patterns of our own workers. Interactive tools never match these.
OURS = [
    r"cursor-agent .*-p .*--force .*--trust",     # headless Cursor runs (not the IDE worker)
    r"gemini .*--skip-trust .*--yolo",            # headless Gemini runs
    r"opencode run",                              # headless OpenCode runs
    r"claude .*-p .*--dangerously-skip-permissions",
    r"app\.workflows ",                           # workflow supervisors
    r"cursor_scrape\.py",
    r"cursor_queue\.py",
    r"mac_fill_worker\.py",
    r"submit_ready_fills\.py",
    r"jobright_collect\.py",
    r"linkedin_.*\.mjs",
]
OURS_RX = re.compile("|".join(OURS))
NEVER_RX = re.compile(r"ego lite|ego Helper|Antigravity|Cursor\.app|anysphere|WindowServer|cpu_guard")


def log(msg: str) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    print(line, flush=True)
    with LOG.open("a") as f:
        f.write(line + "\n")


def cpu_percent() -> float:
    """Total CPU use over about one second, 0 to 100 across all cores."""
    out = subprocess.run(["top", "-l", "2", "-n", "0", "-s", "1"], capture_output=True, text=True, timeout=30).stdout
    lines = [l for l in out.splitlines() if l.startswith("CPU usage")]
    idle = float(re.search(r"([\d.]+)% idle", lines[-1]).group(1))
    return round(100.0 - idle, 1)


def our_processes() -> list[tuple[int, float, str]]:
    out = subprocess.run(["ps", "-Ao", "pid=,pcpu=,command="], capture_output=True, text=True).stdout
    found = []
    for line in out.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) < 3:
            continue
        pid, pcpu, cmd = int(parts[0]), float(parts[1]), parts[2]
        if pid == os.getpid() or NEVER_RX.search(cmd) or not OURS_RX.search(cmd):
            continue
        found.append((pid, pcpu, cmd))
    return found


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def load_state() -> dict:
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {"paused": {}}


def save_state(state: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state))


def descendants(pid: int) -> list[int]:
    out = subprocess.run(["ps", "-Ao", "pid=,ppid="], capture_output=True, text=True).stdout
    kids: dict[int, list[int]] = {}
    for line in out.splitlines():
        a, b = line.split()
        kids.setdefault(int(b), []).append(int(a))
    found, todo = [], [pid]
    while todo:
        for child in kids.get(todo.pop(), []):
            found.append(child)
            todo.append(child)
    return found


def send(pid: int, sig: int) -> None:
    """Signal the process and its children. Only a process that leads its own group gets a group
    signal; otherwise it shares a group with a terminal shell and that shell would freeze too."""
    try:
        if os.getpgid(pid) == pid:
            os.killpg(pid, sig)
            return
    except OSError:
        pass
    for target in [pid, *descendants(pid)]:
        try:
            os.kill(target, sig)
        except OSError:
            pass


def pause_all(state: dict) -> int:
    n = 0
    for pid, pcpu, cmd in our_processes():
        if str(pid) in state["paused"]:
            continue
        send(pid, signal.SIGSTOP)
        state["paused"][str(pid)] = {"at": time.time(), "cmd": cmd[:100], "pcpu": pcpu}
        log(f"paused {pid} ({pcpu:.0f}% cpu): {cmd[:90]}")
        n += 1
    return n


def resume_all(state: dict, why: str) -> int:
    n = 0
    for pid in list(state["paused"]):
        if alive(int(pid)):
            send(int(pid), signal.SIGCONT)
            log(f"resumed {pid} ({why}): {state['paused'][pid]['cmd'][:80]}")
            n += 1
        state["paused"].pop(pid, None)
    return n


def reap_stuck(state: dict, max_pause_min: float) -> None:
    for pid, info in list(state["paused"].items()):
        if not alive(int(pid)):
            state["paused"].pop(pid, None)
        elif time.time() - info["at"] > max_pause_min * 60:
            send(int(pid), signal.SIGCONT)
            send(int(pid), signal.SIGTERM)
            state["paused"].pop(pid, None)
            log(f"stopped {pid}: paused over {max_pause_min:g} minutes: {info['cmd'][:80]}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--hot", type=float, default=60.0, help="pause at or above this total CPU percent")
    ap.add_argument("--cool", type=float, default=45.0, help="resume below this percent")
    ap.add_argument("--strikes", type=int, default=3, help="hot checks in a row before pausing")
    ap.add_argument("--every", type=int, default=15, help="seconds between checks")
    ap.add_argument("--max-pause", type=float, default=20.0, help="minutes before a paused run is stopped")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--resume", action="store_true")
    args = ap.parse_args()

    state = load_state()
    if args.status:
        print(json.dumps(state, indent=2) if state["paused"] else "nothing paused")
        print(f"cpu {cpu_percent()}%, our processes: {len(our_processes())}")
        return
    if args.resume:
        print(f"resumed {resume_all(state, 'manual')}")
        save_state(state)
        return

    def bye(*_):
        resume_all(state, "guard exiting")  # never leave work frozen behind us
        save_state(state)
        sys.exit(0)

    signal.signal(signal.SIGTERM, bye)
    signal.signal(signal.SIGINT, bye)

    strikes = 0
    while True:
        cpu = cpu_percent()
        reap_stuck(state, args.max_pause)
        if cpu >= args.hot:
            strikes += 1
            if strikes >= args.strikes and pause_all(state) == 0 and not state["paused"]:
                log(f"cpu {cpu}% but none of our processes are running; the load is something else")
        else:
            strikes = 0
            if state["paused"] and cpu < args.cool:
                resume_all(state, f"cpu {cpu}%")
        save_state(state)
        if args.once:
            print(f"cpu {cpu}% | strikes {strikes} | paused {len(state['paused'])} | ours {len(our_processes())}")
            return
        time.sleep(args.every)


if __name__ == "__main__":
    main()
