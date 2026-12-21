"""Optional bearer-token authentication for non-loopback (VPS / Tailscale) deployments.

When `JOB_MACHINE_API_TOKEN` is unset or empty (the default local Mac mode), this
middleware is a complete no-op. When set, every `/api/*` and `/tailor` request must
present `Authorization: Bearer <token>`, compared in constant time. `/health` and
static SPA assets stay open so health probes and the dashboard shell load cleanly.
"""
from __future__ import annotations

import hmac
import os

from fastapi import Request
from fastapi.responses import JSONResponse

ENV_VAR = "JOB_MACHINE_API_TOKEN"
_PROTECTED_PREFIXES = ("/api/", "/tailor")


def configured_token() -> str:
    return os.environ.get(ENV_VAR, "").strip()


def is_protected_path(path: str) -> bool:
    if path == "/tailor":
        return True
    return any(path.startswith(prefix) for prefix in _PROTECTED_PREFIXES)


async def bearer_auth_middleware(request: Request, call_next):
    expected = configured_token()
    if not expected or not is_protected_path(request.url.path):
        return await call_next(request)
    if request.method == "OPTIONS":
        return await call_next(request)
    auth = request.headers.get("authorization") or ""
    scheme, _, token = auth.partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(token.strip(), expected):
        return JSONResponse(status_code=401, content={"detail": "unauthorized"})
    return await call_next(request)
