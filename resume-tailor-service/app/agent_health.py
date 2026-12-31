"""Can each agent tool still run? Read from the newest run log, since a tool that is out of
credits, over its limit or signed out fails in its first second and says why.

The usage meter knows what a tool spent, not whether it can start. The status is only as
fresh as the last run, so it clears on the next clean run or once a parsed reset time passes.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

TOOLS = ("claude", "codex", "cursor", "gemini", "antigravity")
_ALIASES = {"cursor-ide": "cursor"}
# An agent log echoes its prompt and the repo docs near the top, so only the end counts.
_TAIL = 1500
# First match wins.
_BLOCKS = [
    ("prepaid balance is used up", "Out of credits"),
    ("Insufficient balance", "Out of credits"),
    ("hit your usage limit", "Usage limit hit"),
    # Claude Code subscription limits: "Claude AI usage limit reached", "5-hour limit
    # reached ∙ resets 3am", "Weekly limit reached", "You've hit your limit · resets 3am",
    # "You've hit your 5-hour limit · resets 10:20pm (UTC)".
    ("usage limit reached", "Usage limit hit"),
    ("5-hour limit", "Usage limit hit"),
    ("hour limit reached", "Usage limit hit"),
    ("Weekly limit reached", "Usage limit hit"),
    ("hit your limit", "Usage limit hit"),
    ("limit · resets", "Usage limit hit"),
    ("limit ∙ resets", "Usage limit hit"),
    ("Not logged in", "Signed out"),
    ("Authentication required", "Signed out"),
    ("Invalid credential", "Bad key"),
    ("Connection stalled repeatedly", "Connection stalled"),
]
_HINTS = {
    "Out of credits": "Add credits, then run again",
    "Usage limit hit": "Wait for the limit to reset",
    "Signed out": "Log in again",
    "Bad key": "Log in again to replace the key",
    "Connection stalled": "The service stopped responding, retry",
}
_RESET = re.compile(r"try again at ([^.\n]{1,30})")
_TIME_ONLY = re.compile(r"^(\d{1,2}):(\d{2})\s*(AM|PM)$", re.IGNORECASE)
# "resets 3am", "resets 3:30pm", "try again at 4:47 PM", "resets 10:20pm (UTC)".
_RESET_CLOCK = re.compile(
    r"(?:resets(?: at)?|try again at)\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b(?:\s*\(([^)]+)\))?",
    re.IGNORECASE,
)


def block_label(text: str) -> str | None:
    """Case-insensitive match against `_BLOCKS` over the tail of `text`."""
    tail = (text or "")[-_TAIL:].lower()
    for needle, label in _BLOCKS:
        if needle.lower() in tail:
            return label
    return None


def reset_text(text: str) -> str:
    """The reset clock time a usage limit message names, normalized like '3:00 AM', or ''."""
    match = _RESET_CLOCK.search(text or "")
    if not match:
        return ""
    return f"{int(match.group(1))}:{match.group(2) or '00'} {match.group(3).upper()}"


def reset_with_tz(text: str) -> str:
    """Normalized reset time, keeping an optional timezone like '10:20 PM (UTC)'."""
    match = _RESET_CLOCK.search(text or "")
    if not match:
        return ""
    clock = f"{int(match.group(1))}:{match.group(2) or '00'} {match.group(3).upper()}"
    tz = (match.group(4) or "").strip()
    return f"{clock} ({tz})" if tz else clock


def reset_epoch(text: str, now: float) -> float | None:
    """When the limit named in `text` lifts, as epoch seconds after `now`, or None.
    Respects an optional '(UTC)' or '(America/Vancouver)' timezone suffix."""
    match = _RESET_CLOCK.search(text or "")
    if not match:
        return None
    hour, minute = int(match.group(1)) % 12, int(match.group(2) or 0)
    if match.group(3).upper() == "PM":
        hour += 12
    tz_name = (match.group(4) or "").strip()
    tzinfo = None
    if tz_name:
        if tz_name.upper() == "UTC":
            tzinfo = timezone.utc
        else:
            try:
                tzinfo = ZoneInfo(tz_name)
            except (ZoneInfoNotFoundError, ValueError):
                tzinfo = None
    base = datetime.fromtimestamp(now, tz=tzinfo) if tzinfo is not None else datetime.fromtimestamp(now).astimezone()
    at = base.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if at <= base:
        at += timedelta(days=1)
    return at.timestamp()
_STAMP_PREFIX = re.compile(r"^\d{8}T\d{6,}(?:Z)?-")
_HEX_SUFFIX = re.compile(r"-[0-9a-f]{16,}$", re.IGNORECASE)
_DATE_SUFFIX = re.compile(r"-\d{8}-\d{4,}$")


def _tool_of(name: str) -> str | None:
    # Dashboard runs are <stamp>-<tool>-<task>.log, hand started ones <tool>-<task>-<stamp>.log.
    for part in name.removesuffix(".log").split("-")[:2]:
        mapped = _ALIASES.get(part, part)
        if mapped in TOOLS:
            return mapped
    return None


def _readable_task(filename: str, tool: str) -> str:
    stem = filename.removesuffix(".log")
    stem = _STAMP_PREFIX.sub("", stem)
    stem = _HEX_SUFFIX.sub("", stem)
    stem = _DATE_SUFFIX.sub("", stem)
    parts = [p for p in stem.split("-") if p and _ALIASES.get(p, p) != tool]
    if not parts:
        return "Last run completed"
    label = " ".join(parts).capitalize()
    return f"Last run: {label}"


def _reset_passed(reset_text: str, log_mtime: float, now: float) -> bool:
    """Return True if a parsed reset string (like '4:47 PM') is already in the past."""
    match = _TIME_ONLY.match(reset_text.strip())
    if not match:
        return False
    hour = int(match.group(1))
    minute = int(match.group(2))
    ampm = match.group(3).upper()
    if ampm == "PM" and hour != 12:
        hour += 12
    elif ampm == "AM" and hour == 12:
        hour = 0
    log_local = datetime.fromtimestamp(log_mtime).astimezone()
    reset_local = log_local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if reset_local <= log_local:
        reset_local += timedelta(days=1)
    now_local = datetime.fromtimestamp(now).astimezone()
    return now_local >= reset_local


def _row(tool: str, newest: tuple[float, Path] | None, now: float | None = None) -> dict:
    if newest is None:
        return {"tool": tool, "status": "idle", "label": "No runs yet", "detail": "", "at": None}
    mtime, path = newest
    now_ts = datetime.now(timezone.utc).timestamp() if now is None else now
    at = datetime.fromtimestamp(mtime, tz=timezone.utc).isoformat()
    tail = path.read_text(errors="ignore")[-_TAIL:]
    label = block_label(tail)
    if label:
        detail = _HINTS[label]
        reset = _RESET.search(tail) if label == "Usage limit hit" else None
        if reset:
            reset_str = reset.group(1).strip()
            if _reset_passed(reset_str, mtime, now_ts):
                return {
                    "tool": tool,
                    "status": "idle",
                    "label": "Limit reset",
                    "detail": f"Reset at {reset_str}, ready to run",
                    "at": at,
                }
            detail = f"Resets {reset_str}"
        return {"tool": tool, "status": "blocked", "label": label, "detail": detail, "at": at}
    return {"tool": tool, "status": "ok", "label": "Last run fine", "detail": _readable_task(path.name, tool), "at": at}


def agent_health(log_dir: Path, now: float | None = None) -> list[dict]:
    newest: dict[str, tuple[float, Path]] = {}
    if log_dir.is_dir():
        for path in log_dir.glob("*.log"):
            tool = _tool_of(path.name)
            if tool is None:
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            if stat.st_size == 0:
                continue  # still starting, the run before it is the better signal
            if tool not in newest or stat.st_mtime > newest[tool][0]:
                newest[tool] = (stat.st_mtime, path)
    return [_row(tool, newest.get(tool), now=now) for tool in TOOLS]
