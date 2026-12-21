"""Zero-spend web search, page fetch, and GitHub org lookup with automatic fallback chains.

Every external API is gated by `app.pipeline.quotas` so free tiers are never exceeded and
every chain bottoms out at a $0 unlimited self-hosted tool (Crawl4AI / plain httpx /
SearXNG). HTTP calls accept an injectable `httpx.Client` so tests never hit the network.
"""
from __future__ import annotations

import ipaddress
import os
import re
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from app.pipeline import quotas

USER_AGENT = "job-machine-research/1.0 (personal job search)"
TIMEOUT = 20
MAX_CHARS = 20_000
MIN_DIRECT_CHARS = 300
_JS_SHELL = re.compile(
    r"enable javascript|just a moment|verify you are human|performing security verification|__next_data__",
    re.I,
)


def _client(client: httpx.Client | None) -> tuple[httpx.Client, bool]:
    if client is not None:
        return client, False
    return httpx.Client(timeout=TIMEOUT, follow_redirects=True, headers={"User-Agent": USER_AGENT}), True


def _is_public_http_url(url: str) -> bool:
    parts = urlsplit((url or "").strip())
    return parts.scheme in ("http", "https") and bool(parts.hostname)


def _is_forbidden_host(host: str) -> bool:
    h = (host or "").strip().lower().rstrip(".")
    if not h:
        return True
    if h == "localhost" or h.endswith((".localhost", ".local", ".internal")):
        return True
    raw = h.strip("[]")
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        return False
    mapped = getattr(ip, "ipv4_mapped", None)
    return not ip.is_global or (mapped is not None and not mapped.is_global)


def _handle_http_status(provider: str, status_code: int) -> None:
    if status_code in (429, 503):
        quotas.mark_rate_limited(provider, seconds=900, reason=f"HTTP {status_code}")


def fetch_page(url: str, *, client: httpx.Client | None = None) -> dict[str, Any]:
    """Fetch a public web page via: Crawl4AI -> direct httpx -> Jina Reader -> Firecrawl."""
    from app.pipeline import sdk

    url = (url or "").strip()
    if not _is_public_http_url(url):
        return {"ok": False, "provider": "", "text": "", "error": "only http and https URLs are allowed"}
    host = urlsplit(url).hostname or ""
    if _is_forbidden_host(host):
        return {"ok": False, "provider": "", "text": "", "error": "refused: non-public host"}
    if client is None:
        reason, _ = sdk._checked_address(host)
        if reason:
            return {"ok": False, "provider": "", "text": "", "error": f"refused: {reason}"}

    http, should_close = _client(client)
    errors: list[str] = []
    try:
        # 1. Self-hosted Crawl4AI ($0 unlimited)
        crawl4ai_url = os.environ.get("CRAWL4AI_URL", "").strip().rstrip("/")
        if crawl4ai_url:
            try:
                c4a_headers: dict[str, str] = {}
                c4a_token = os.environ.get("CRAWL4AI_API_TOKEN", "").strip()
                if c4a_token:
                    c4a_headers["Authorization"] = f"Bearer {c4a_token}"
                resp = http.post(f"{crawl4ai_url}/md", json={"url": url}, headers=c4a_headers)
                if resp.status_code == 200:
                    data = resp.json() if "json" in resp.headers.get("content-type", "") else {}
                    text = str(data.get("markdown") or resp.text or "").strip()
                    if text and not _JS_SHELL.search(text[:2000]):
                        return {"ok": True, "provider": "crawl4ai", "text": text[:MAX_CHARS], "error": ""}
                else:
                    errors.append(f"crawl4ai HTTP {resp.status_code}")
            except Exception as exc:
                errors.append(f"crawl4ai {type(exc).__name__}")

        # 2. Direct httpx fetch ($0 unlimited, SSRF-checked via sdk.web_fetch)
        if client is None:
            direct = sdk.web_fetch(url)
            if direct and not direct.startswith(("error:", "refused:")) and len(direct) >= MIN_DIRECT_CHARS and not _JS_SHELL.search(direct[:2000]):
                return {"ok": True, "provider": "httpx", "text": direct[:MAX_CHARS], "error": ""}
        else:
            try:
                resp = http.get(url)
                if resp.status_code == 200:
                    text = sdk._to_text(resp.text, resp.headers.get("content-type", ""))
                    if len(text) >= MIN_DIRECT_CHARS and not _JS_SHELL.search(text[:2000]):
                        return {"ok": True, "provider": "httpx", "text": text[:MAX_CHARS], "error": ""}
                else:
                    errors.append(f"httpx HTTP {resp.status_code}")
            except Exception as exc:
                errors.append(f"httpx {type(exc).__name__}")

        # 3. Jina Reader (free tier, 20 RPM anonymous / 10M free tokens with JINA_API_KEY)
        allowed, reason = quotas.can_use("jina")
        if allowed:
            headers = {"Accept": "text/plain"}
            jina_key = os.environ.get("JINA_API_KEY", "").strip()
            if jina_key:
                headers["Authorization"] = f"Bearer {jina_key}"
            try:
                resp = http.get(f"https://r.jina.ai/{url}", headers=headers)
                quotas.record("jina")
                if resp.status_code == 200 and resp.text.strip():
                    return {"ok": True, "provider": "jina", "text": resp.text.strip()[:MAX_CHARS], "error": ""}
                _handle_http_status("jina", resp.status_code)
                errors.append(f"jina HTTP {resp.status_code}")
            except Exception as exc:
                errors.append(f"jina {type(exc).__name__}")
        else:
            errors.append(reason)

        # 4. Firecrawl free tier (1,000 credits/mo with FIRECRAWL_API_KEY)
        fc_key = os.environ.get("FIRECRAWL_API_KEY", "").strip()
        if fc_key:
            allowed, reason = quotas.can_use("firecrawl")
            if allowed:
                try:
                    resp = http.post(
                        "https://api.firecrawl.dev/v1/scrape",
                        headers={"Authorization": f"Bearer {fc_key}"},
                        json={"url": url, "formats": ["markdown"]},
                    )
                    quotas.record("firecrawl")
                    if resp.status_code == 200:
                        md = str(((resp.json() or {}).get("data") or {}).get("markdown") or "").strip()
                        if md:
                            return {"ok": True, "provider": "firecrawl", "text": md[:MAX_CHARS], "error": ""}
                    _handle_http_status("firecrawl", resp.status_code)
                    errors.append(f"firecrawl HTTP {resp.status_code}")
                except Exception as exc:
                    errors.append(f"firecrawl {type(exc).__name__}")
            else:
                errors.append(reason)

        return {"ok": False, "provider": "", "text": "", "error": "; ".join(errors) or "no fetch provider succeeded"}
    finally:
        if should_close:
            http.close()


def web_search(query: str, *, limit: int = 5, client: httpx.Client | None = None) -> dict[str, Any]:
    """Search the web via: Exa free -> Tavily free -> self-hosted SearXNG ($0 unlimited)."""
    query = (query or "").strip()
    if not query:
        return {"ok": False, "provider": "", "results": [], "error": "empty query"}
    limit = max(1, min(int(limit), 10))
    http, should_close = _client(client)
    errors: list[str] = []
    try:
        # 1. Exa ($10/mo free credits, no CC)
        exa_key = os.environ.get("EXA_API_KEY", "").strip()
        if exa_key:
            allowed, reason = quotas.can_use("exa")
            if allowed:
                try:
                    resp = http.post(
                        "https://api.exa.ai/search",
                        headers={"x-api-key": exa_key},
                        json={"query": query, "numResults": limit, "contents": {"text": {"maxCharacters": 400}}},
                    )
                    quotas.record("exa")
                    if resp.status_code == 200:
                        rows = [
                            {
                                "title": str(item.get("title") or "").strip(),
                                "url": str(item.get("url") or "").strip(),
                                "snippet": str(item.get("text") or "").strip()[:400],
                            }
                            for item in (resp.json() or {}).get("results") or []
                            if isinstance(item, dict) and item.get("url")
                        ]
                        return {"ok": True, "provider": "exa", "results": rows[:limit], "error": ""}
                    _handle_http_status("exa", resp.status_code)
                    errors.append(f"exa HTTP {resp.status_code}")
                except Exception as exc:
                    errors.append(f"exa {type(exc).__name__}")
            else:
                errors.append(reason)

        # 2. Tavily (1,000 free credits/mo, no CC)
        tavily_key = os.environ.get("TAVILY_API_KEY", "").strip()
        if tavily_key:
            allowed, reason = quotas.can_use("tavily")
            if allowed:
                try:
                    resp = http.post(
                        "https://api.tavily.com/search",
                        json={"api_key": tavily_key, "query": query, "max_results": limit, "search_depth": "basic"},
                    )
                    quotas.record("tavily")
                    if resp.status_code == 200:
                        rows = [
                            {
                                "title": str(item.get("title") or "").strip(),
                                "url": str(item.get("url") or "").strip(),
                                "snippet": str(item.get("content") or "").strip()[:400],
                            }
                            for item in (resp.json() or {}).get("results") or []
                            if isinstance(item, dict) and item.get("url")
                        ]
                        return {"ok": True, "provider": "tavily", "results": rows[:limit], "error": ""}
                    _handle_http_status("tavily", resp.status_code)
                    errors.append(f"tavily HTTP {resp.status_code}")
                except Exception as exc:
                    errors.append(f"tavily {type(exc).__name__}")
            else:
                errors.append(reason)

        # 3. Self-hosted SearXNG ($0 unlimited fallback)
        searxng_url = os.environ.get("SEARXNG_URL", "").strip().rstrip("/")
        if searxng_url:
            try:
                resp = http.get(f"{searxng_url}/search?format=json&q={quote(query)}")
                if resp.status_code == 200:
                    rows = [
                        {
                            "title": str(item.get("title") or "").strip(),
                            "url": str(item.get("url") or "").strip(),
                            "snippet": str(item.get("content") or "").strip()[:400],
                        }
                        for item in (resp.json() or {}).get("results") or []
                        if isinstance(item, dict) and item.get("url")
                    ]
                    return {"ok": True, "provider": "searxng", "results": rows[:limit], "error": ""}
                errors.append(f"searxng HTTP {resp.status_code}")
            except Exception as exc:
                errors.append(f"searxng {type(exc).__name__}")

        return {"ok": False, "provider": "", "results": [], "error": "; ".join(errors) or "no search provider configured"}
    finally:
        if should_close:
            http.close()


def github_org_people(org: str, *, limit: int = 5, client: httpx.Client | None = None) -> list[dict[str, str]]:
    """Deterministic $0 lookup of public GitHub org members and top repositories."""
    org = re.sub(r"[^A-Za-z0-9-]", "", (org or "").strip())
    if not org:
        return []
    limit = max(1, min(int(limit), 20))
    headers = {"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT}
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    http, should_close = _client(client)
    try:
        members_resp = http.get(f"https://api.github.com/orgs/{org}/public_members?per_page={limit}", headers=headers)
        if members_resp.status_code != 200:
            return []
        members = members_resp.json()
        if not isinstance(members, list):
            return []
        repos_summary = ""
        repos_resp = http.get(f"https://api.github.com/orgs/{org}/repos?sort=pushed&per_page=3", headers=headers)
        if repos_resp.status_code == 200 and isinstance(repos_resp.json(), list):
            repos_summary = ", ".join(str(r.get("name") or "") for r in repos_resp.json()[:3] if r.get("name"))
        out: list[dict[str, str]] = []
        for member in members[:limit]:
            if not isinstance(member, dict):
                continue
            login = str(member.get("login") or "").strip()
            url = str(member.get("html_url") or "").strip()
            if login and url:
                out.append({
                    "name": login,
                    "title": f"GitHub org member ({org})",
                    "url": url,
                    "repos": repos_summary,
                })
        return out
    except Exception:
        return []
    finally:
        if should_close:
            http.close()
