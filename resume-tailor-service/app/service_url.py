"""Central lookup for the Job Machine HTTP service URL.

Reads `JOB_MACHINE_API` first, then legacy `RESUME_TAILOR_URL`, falling back to
`http://127.0.0.1:8420` so local Mac setups behave identically while Linux VPS and
hybrid Mac-to-VPS splits only need to set one environment variable.
"""
from __future__ import annotations

import os

DEFAULT_API = "http://127.0.0.1:8420"


def api_url() -> str:
    raw = os.environ.get("JOB_MACHINE_API") or os.environ.get("RESUME_TAILOR_URL") or DEFAULT_API
    return raw.strip().rstrip("/") or DEFAULT_API


def apply_api_url(text: str) -> str:
    target = api_url()
    if target == DEFAULT_API:
        return text
    return text.replace(DEFAULT_API, target)


def api_headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    headers = dict(extra or {})
    token = os.environ.get("JOB_MACHINE_API_TOKEN", "").strip()
    if token and "Authorization" not in headers and "authorization" not in headers:
        headers["Authorization"] = f"Bearer {token}"
    return headers
