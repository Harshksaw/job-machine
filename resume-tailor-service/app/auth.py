"""Optional bearer-token authentication for non-loopback (VPS / Tailscale) deployments.

When `JOB_MACHINE_API_TOKEN` is unset or empty (the default local Mac mode), this
middleware is a complete no-op. When set, every `/api/*` and `/tailor` request must
present `Authorization: Bearer <token>`, compared in constant time. `/health` and
static SPA assets stay open so health probes and the dashboard shell load cleanly.

`JOB_MACHINE_TRUSTED_NETS` (comma separated CIDRs, e.g. the Tailscale ranges
`100.64.0.0/10,fd7a:115c:a1e0::/48`) lets a browser on those networks in without the token.
Only set it where the port listens on nothing but those networks: Tailscale proves the device,
so the token adds nothing there. Forwarded headers are never consulted, only the socket peer.
"""
from __future__ import annotations

import hmac
import ipaddress
import os

from fastapi import Request
from fastapi.responses import JSONResponse

ENV_VAR = "JOB_MACHINE_API_TOKEN"
TRUSTED_NETS_VAR = "JOB_MACHINE_TRUSTED_NETS"
_PROTECTED_PREFIXES = ("/api/", "/tailor")


def configured_token() -> str:
    return os.environ.get(ENV_VAR, "").strip()


def trusted_networks() -> list:
    nets = []
    for part in os.environ.get(TRUSTED_NETS_VAR, "").split(","):
        part = part.strip()
        if part:
            try:
                nets.append(ipaddress.ip_network(part, strict=False))
            except ValueError:
                continue
    return nets


def _trusted_client(request: Request) -> bool:
    host = request.client.host if request.client else ""
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    if getattr(addr, "ipv4_mapped", None):
        addr = addr.ipv4_mapped
    return any(addr.version == net.version and addr in net for net in trusted_networks())


def is_protected_path(path: str) -> bool:
    if path == "/tailor":
        return True
    return any(path.startswith(prefix) for prefix in _PROTECTED_PREFIXES)


async def bearer_auth_middleware(request: Request, call_next):
    expected = configured_token()
    if not expected or not is_protected_path(request.url.path):
        return await call_next(request)
    if request.method == "OPTIONS" or _trusted_client(request):
        return await call_next(request)
    auth = request.headers.get("authorization") or ""
    scheme, _, token = auth.partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(token.strip(), expected):
        return JSONResponse(status_code=401, content={"detail": "unauthorized"})
    return await call_next(request)
