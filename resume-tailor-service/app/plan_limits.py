"""Capacity of the subscription agents (claude, codex) from their own plan limits.

Both run on a subscription, so spend in dollars says nothing about what is left. What
matters is how much of the 5 hour and the weekly window is used. Claude only reports that
through its own `/usage`, so a stale snapshot is refreshed in the background. Unknown
usage never blocks work: the limit only steers it.
"""
from __future__ import annotations

import json
import subprocess
import threading
import time
from datetime import datetime, timezone

PLAN_FAMILIES = ("claude", "codex")
FIVE_HOUR_STOP = 95.0  # percent used
WEEKLY_STOP = 95.0
FIVE_HOUR_TRUST = 30 * 60  # a 5 hour reading older than this may belong to a window that reset
WEEKLY_TRUST = 6 * 3600
REFRESH_AFTER = 10 * 60

_refresh = {"at": 0.0, "running": False}
_lock = threading.Lock()


def _age(updated_at: str | None) -> float | None:
    try:
        moment = datetime.fromisoformat(str(updated_at).replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - moment).total_seconds()


def snapshot(family: str) -> dict | None:
    from app import system  # late: system pulls in modules that import the pipeline

    return system._claude_limits() if family == "claude" else system._codex_limits()


def over_limit(family: str, snap: dict | None = None) -> str | None:
    """Reason the family has no capacity left, or None when it has some or it is unknown."""
    if family not in PLAN_FAMILIES:
        return None
    snap = snap if snap is not None else snapshot(family)
    if not snap:
        return None
    age = _age(snap.get("updated_at"))
    for key, stop, trust, label in (("five_hour", FIVE_HOUR_STOP, FIVE_HOUR_TRUST, "5 hour"),
                                    ("weekly", WEEKLY_STOP, WEEKLY_TRUST, "weekly")):
        used = (snap.get(key) or {}).get("used_pct")
        if used is None or age is None or age > trust:
            continue
        if used >= stop:
            return f"{family} {label} plan limit is {used:.0f}% used"
    return None


def refresh_claude_usage() -> bool:
    """Run `claude -p /usage` and save the parsed result. Local command, no model call."""
    from app import system

    try:
        shown = subprocess.run(["claude", "-p", "/usage"], capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    parsed = system.parse_claude_usage(shown)
    if parsed is None:
        return False
    system._CLAUDE_USAGE.parent.mkdir(parents=True, exist_ok=True)
    system._CLAUDE_USAGE.write_text(json.dumps(parsed, indent=2), encoding="utf-8")
    return True


def refresh_claude_usage_soon() -> None:
    """Start one background refresh when the last one is older than REFRESH_AFTER."""
    with _lock:
        if _refresh["running"] or time.monotonic() - _refresh["at"] < REFRESH_AFTER:
            return
        _refresh.update(running=True, at=time.monotonic())

    def work():
        try:
            refresh_claude_usage()
        finally:
            _refresh["running"] = False

    threading.Thread(target=work, daemon=True).start()
