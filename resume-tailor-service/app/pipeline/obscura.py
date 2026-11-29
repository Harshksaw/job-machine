"""Research fetch through Obscura, a small headless browser run in a throwaway Docker
container (one container per page, nothing kept).

Why: the HTTP lookups in `ats.py` only know a few job boards. A custom career page that
needs JavaScript came back empty, so the dossier had no description to score. Obscura
renders the page and returns markdown.

Rules this module enforces:
- Public pages only. LinkedIn and Wellfound are login walled and hostile to bots, so they
  are never fetched here.
- No stealth. A bot check ("Performing security verification", a captcha) is reported as
  `blocked` and left for a person; this module never tries to get past one.
- http and https only, and the URL is one argv element (no shell), so a hostile link
  cannot add flags or commands.
- The container gets 512 MB and one CPU, and Obscura itself refuses private addresses.

The image is pinned by digest (`OBSCURA_IMAGE` overrides it). Off by default: the
`obscura_fallback` setting turns it on.
"""
from __future__ import annotations

import os
import re
import subprocess
from typing import Callable, NamedTuple
from urllib.parse import urlparse

IMAGE = os.environ.get(
    "OBSCURA_IMAGE",
    "h4ckf0r0day/obscura:0.2.7@sha256:e70c2abc925f2194c9338762075432c69328032cae220d77393f1495e90c601a",
)
FETCH_TIMEOUT = 25  # seconds Obscura may spend on the page
PROCESS_TIMEOUT = FETCH_TIMEOUT + 35  # container start and pull included

# Hosts we do not fetch: logged in or bot hostile; the apply browser handles them.
_SKIPPED_HOSTS = ("linkedin.com", "wellfound.com")
_BLOCK_MARKERS = (
    "performing security verification",
    "just a moment",
    "verify you are human",
    "verifying you are human",
    "attention required",
    "access denied",
    "enable javascript and cookies",
)
_BLOCK_SCAN_CHARS = 3000

Runner = Callable[[str], tuple[int, str]]


class Render(NamedTuple):
    """kind: ok, blocked (bot check), skipped (policy), error. text is "" unless ok;
    links are the page's absolute http(s) link targets, in page order, no repeats."""
    kind: str
    text: str
    links: tuple[str, ...] = ()


def clean(raw: str) -> str:
    """Markdown from the page without images, inline data URIs or link targets."""
    text = re.sub(r"data:[^\s)\]]+", "", raw)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = "\n".join(line.rstrip() for line in text.splitlines())
    return re.sub(r"\n{3,}", "\n\n", text).strip()


MAX_LINKS = 40


def links_of(raw: str) -> tuple[str, ...]:
    """Absolute http(s) targets of the markdown links in `raw` (images and data URIs ignored)."""
    text = re.sub(r"data:[^\s)\]]+", "", raw)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    found = re.findall(r"\[[^\]]*\]\((https?://[^)\s]+)\)", text)
    return tuple(dict.fromkeys(found))[:MAX_LINKS]


def _skipped(url: str) -> bool:
    parts = urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return True
    host = parts.hostname.lower()
    return any(host == blocked or host.endswith("." + blocked) for blocked in _SKIPPED_HOSTS)


def _blocked(text: str) -> bool:
    if len(text) >= _BLOCK_SCAN_CHARS:
        return False
    lowered = text.lower()
    return any(marker in lowered for marker in _BLOCK_MARKERS)


def _docker_run(url: str) -> tuple[int, str]:
    done = subprocess.run(
        ["docker", "run", "--rm", "--memory", "512m", "--cpus", "1", IMAGE,
         "fetch", url, "--dump", "markdown", "--quiet", "--timeout", str(FETCH_TIMEOUT)],
        capture_output=True, text=True, timeout=PROCESS_TIMEOUT, check=False,
    )
    return done.returncode, done.stdout


def render(url: str, runner: Runner | None = None) -> Render:
    """Fetch one public page as cleaned markdown. Never raises: a failed run is `error`."""
    if _skipped(url):
        return Render("skipped", "")
    try:
        code, out = (runner or _docker_run)(url)
    except Exception:  # docker missing, daemon down, timeout: "no text", not a crash
        return Render("error", "")
    if code != 0:
        return Render("error", "")
    if _blocked(out.strip()):
        return Render("blocked", "")
    text = clean(out)
    if _blocked(text):
        return Render("blocked", "")
    return Render("ok", text, links_of(out)) if text else Render("error", "")


def enabled() -> bool:
    """The `obscura_fallback` setting; off when the config cannot be read."""
    try:
        from app.pipeline import config

        return bool(config.load_config().obscura_fallback)
    except Exception:
        return False
