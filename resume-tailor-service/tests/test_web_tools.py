"""Tests for $0 web fetch, search fallback chains, and GitHub org lookup."""
import httpx

from app.pipeline import quotas, web_tools


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_fetch_page_fallback_crawl4ai_then_httpx_then_jina(monkeypatch):
    monkeypatch.setenv("CRAWL4AI_URL", "http://crawl4ai:11235")

    # 1. Crawl4AI succeeds immediately
    c1 = _client(lambda req: httpx.Response(200, json={"markdown": "Real company page content " * 20}))
    res1 = web_tools.fetch_page("https://acme.example/about", client=c1)
    assert res1["ok"] and res1["provider"] == "crawl4ai"

    # 2. Crawl4AI 500 -> direct httpx succeeds
    def h2(req):
        if "crawl4ai" in str(req.url):
            return httpx.Response(500)
        return httpx.Response(200, headers={"content-type": "text/html"}, text="<p>" + "About Acme " * 40 + "</p>")

    res2 = web_tools.fetch_page("https://acme.example/about", client=_client(h2))
    assert res2["ok"] and res2["provider"] == "httpx"

    # 3. Crawl4AI fails, httpx is a JS shell -> keyless Jina succeeds, with no auth header
    seen = []

    def h3(req):
        u = str(req.url)
        if "crawl4ai" in u:
            return httpx.Response(502)
        if "r.jina.ai" in u:
            seen.append(req.headers.get("authorization"))
            return httpx.Response(200, text="Rendered markdown from Jina")
        return httpx.Response(200, text="Please enable JavaScript to view this page.")

    res3 = web_tools.fetch_page("https://acme.example/about", client=_client(h3))
    assert res3["ok"] and res3["provider"] == "jina"
    assert seen == [None]

    # 4. Jina 429 marks a cooldown and the chain reports failure
    def h4(req):
        u = str(req.url)
        if "crawl4ai" in u:
            return httpx.Response(502)
        if "r.jina.ai" in u:
            return httpx.Response(429)
        return httpx.Response(403)

    res4 = web_tools.fetch_page("https://acme.example/about", client=_client(h4))
    assert not res4["ok"]
    assert not quotas.can_use("jina")[0]


def test_web_search_uses_searxng(monkeypatch):
    monkeypatch.setenv("SEARXNG_URL", "http://searxng:8080")

    def handler(req):
        if "searxng" in str(req.url):
            return httpx.Response(200, json={"results": [{"title": "Acme Home", "url": "https://acme.example", "content": "From SearXNG."}]})
        return httpx.Response(500)

    r = web_tools.web_search("Acme engineering", limit=3, client=_client(handler))
    assert r["ok"] and r["provider"] == "searxng"
    assert r["results"][0]["snippet"] == "From SearXNG."


def test_web_search_without_searxng_reports_no_provider(monkeypatch):
    monkeypatch.delenv("SEARXNG_URL", raising=False)
    r = web_tools.web_search("Acme", client=_client(lambda req: httpx.Response(500)))
    assert not r["ok"] and r["error"] == "no search provider configured"


def test_github_org_people_returns_members_and_repos(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    def handler(req):
        if "public_members" in str(req.url):
            return httpx.Response(200, json=[{"login": "dana", "html_url": "https://github.com/dana"}])
        return httpx.Response(200, json=[{"name": "core-api"}, {"name": "sdk"}])

    rows = web_tools.github_org_people("acme-inc", limit=5, client=_client(handler))
    assert rows == [{"name": "dana", "title": "GitHub org member (acme-inc)", "url": "https://github.com/dana", "email": "", "repos": "core-api, sdk"}]


def test_github_org_people_extracts_public_email_and_skips_noreply():
    def handler(req):
        url = str(req.url)
        if "public_members" in url:
            return httpx.Response(200, json=[
                {"login": "dana", "html_url": "https://github.com/dana"},
                {"login": "sam", "html_url": "https://github.com/sam"},
            ])
        if "/users/dana" in url:
            return httpx.Response(200, json={"name": "Dana Lee", "email": "Dana@Acme.dev"})
        if "/users/sam" in url:
            return httpx.Response(200, json={"name": "Sam Patel", "email": "12345+sam@users.noreply.github.com"})
        return httpx.Response(200, json=[{"name": "core-api"}])

    rows = web_tools.github_org_people("acme-inc", limit=5, client=_client(handler))
    assert rows == [
        {"name": "Dana Lee", "title": "GitHub org member (acme-inc)", "url": "https://github.com/dana", "email": "dana@acme.dev", "repos": "core-api"},
        {"name": "Sam Patel", "title": "GitHub org member (acme-inc)", "url": "https://github.com/sam", "email": "", "repos": "core-api"},
    ]


def test_fetch_page_refuses_private_and_loopback_hosts(monkeypatch):
    monkeypatch.setenv("CRAWL4AI_URL", "http://crawl4ai:11235")
    calls = []

    def handler(req):
        calls.append(str(req.url))
        return httpx.Response(200, text="should never be called")

    client = _client(handler)
    for bad_url in (
        "http://127.0.0.1:8420/api/jobs",
        "http://169.254.169.254/latest/meta-data",
        "http://localhost:8420/health",
    ):
        res = web_tools.fetch_page(bad_url, client=client)
        assert res["ok"] is False
        assert "non-public host" in res["error"]
    assert calls == []


def test_fetch_page_sends_crawl4ai_bearer_token(monkeypatch):
    monkeypatch.setenv("CRAWL4AI_URL", "http://crawl4ai:11235")
    monkeypatch.setenv("CRAWL4AI_API_TOKEN", "c4a-secret")
    seen_auth = []

    def handler(req):
        if "crawl4ai" in str(req.url):
            seen_auth.append(req.headers.get("Authorization"))
            return httpx.Response(200, json={"markdown": "Real company page content " * 20})
        return httpx.Response(500)

    res = web_tools.fetch_page("https://acme.example/about", client=_client(handler))
    assert res["ok"] and res["provider"] == "crawl4ai"
    assert seen_auth == ["Bearer c4a-secret"]
