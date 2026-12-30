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


def _age(updated_at: str | None, now: datetime | None = None) -> float | None:
    try:
        moment = datetime.fromisoformat(str(updated_at).replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return ((now or datetime.now(timezone.utc)) - moment).total_seconds()


def snapshot(family: str) -> dict | None:
    from app import system  # late: system pulls in modules that import the pipeline

    try:
        return system._claude_limits() if family == "claude" else system._codex_limits()
    except OSError:
        return None


def _seconds_until(value: str | None, now: datetime) -> int | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return int((moment - now).total_seconds())


HARVEST_USED_CEILING = 60.0
HARVEST_WINDOWS = {
    "five_hour": (FIVE_HOUR_TRUST, 2 * 3600),
    "weekly": (WEEKLY_TRUST, 24 * 3600),
}


def headroom(family: str, snap: dict | None = None, *, now: datetime | None = None) -> dict | None:
    """Remaining subscription headroom and reset-harvest signal for `claude` or `codex`.

    Returns None when no fresh trusted snapshot exists. `harvest_boost` is True when a
    fresh window shows under 60% used and resets soon (<= 2h for five_hour, <= 24h for
    weekly), meaning unused subscription credits are about to expire.
    """
    if family not in PLAN_FAMILIES:
        return None
    snap = snap if snap is not None else snapshot(family)
    if not snap:
        return None
    current = now or datetime.now(timezone.utc)
    age = _age(snap.get("updated_at"), current)
    if age is None:
        return None
    max_used: float | None = None
    resets_in: int | None = None
    harvest = False
    windows: dict[str, dict] = {}
    for key, (trust, harvest_window) in HARVEST_WINDOWS.items():
        if age > trust:
            continue
        entry = snap.get(key) or {}
        used = entry.get("used_pct")
        if used is None:
            continue
        used_f = float(used)
        left = _seconds_until(entry.get("resets_at"), current)
        windows[key] = {"used_pct": used_f, "resets_in_seconds": left}
        max_used = used_f if max_used is None else max(max_used, used_f)
        if left is not None and left > 0:
            resets_in = left if resets_in is None else min(resets_in, left)
            if used_f < HARVEST_USED_CEILING and left <= harvest_window:
                harvest = True
    if max_used is None:
        return None
    return {
        "family": family,
        "remaining_pct": round(max(0.0, 100.0 - max_used), 1),
        "resets_in_seconds": resets_in,
        "harvest_boost": harvest,
        "windows": windows,
    }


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
