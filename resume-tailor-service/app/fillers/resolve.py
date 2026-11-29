"""Resolve a board or embed link to the employer's own apply page, over plain HTTP.

    needs_resolve(url)                    -> True for a Himalayas job page or a ?gh_jid / ?ashby_jid embed
    parse_himalayas(html)                 -> outbound apply links, company, domain, title from the page
    resolve(url, company, role, get=...)  -> Resolution(status, url, ats, method, reason)

Himalayas sits behind a Cloudflare challenge for scripts, and its own `applicationLink` points
back at Himalayas, so the page is read when it can be (HTTP first, else a caller supplied
reader such as Ego Lite) and the employer's public ATS boards are searched by company slug
otherwise. Every candidate is verified before it is returned: the posting must still be open,
name the dossier's company, and carry the dossier's role title, so a redirect trap that lands
on another posting is refused with a reason instead of written to the dossier.

Every network call goes through one `Http` callable (see app.pipeline.ats), so tests replay
saved payloads and never reach a live site.
"""
from __future__ import annotations

import html as html_lib
import json
import re
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import parse_qs, parse_qsl, quote, urlencode, urlsplit, urlunsplit

from app.pipeline import ats

ReadPage = Callable[[str], str]

_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
_HIMALAYAS_JOB = re.compile(r"^/companies/([\w.-]+)/jobs/([\w.-]+)", re.I)
_LINK_KEYS = ("applicationLink", "applyUrl", "applicationUrl", "apply_url", "applyLink", "externalApplyLink")
_CHALLENGE = re.compile(r"<title>\s*just a moment|cf-challenge|challenges\.cloudflare\.com", re.I)


@dataclass
class Resolution:
    status: str  # resolved | failed | unsupported
    url: str = ""
    ats: str = ""  # ashby | greenhouse | lever | other
    method: str = ""  # page link, ats board search, embed
    reason: str = ""
    tried: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"status": self.status, "url": self.url, "ats": self.ats, "method": self.method,
                "reason": self.reason, "tried": self.tried}


# --- routing -------------------------------------------------------------------------

def _host(url: str) -> str:
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def himalayas_slug(url: str) -> str:
    """Company slug of a himalayas.app job page, or ""."""
    if _host(url) != "himalayas.app":
        return ""
    match = _HIMALAYAS_JOB.match(urlsplit(url).path)
    return match.group(1).lower() if match else ""


def embed_id(url: str) -> tuple[str, str]:
    """("greenhouse", id) for ?gh_jid=, ("ashby", uuid) for ?ashby_jid=, else ("", "")."""
    try:
        query = parse_qs(urlsplit(url).query)
    except ValueError:
        return "", ""
    gh = (query.get("gh_jid") or [""])[0].strip()
    if gh.isdigit():
        return "greenhouse", gh
    ashby = (query.get("ashby_jid") or [""])[0].strip()
    if _UUID.match(ashby):
        return "ashby", ashby.lower()
    return "", ""


def needs_resolve(url: str) -> bool:
    url = (url or "").strip()
    if not url:
        return False
    host = _host(url)
    if host.endswith("greenhouse.io") or host.endswith("ashbyhq.com"):
        return False
    return bool(himalayas_slug(url)) or embed_id(url)[0] != ""


# --- normalising names and titles ----------------------------------------------------

_SUFFIXES = {"inc", "llc", "ltd", "limited", "corp", "corporation", "co", "gmbh", "plc", "sa",
             "technologies", "technology", "labs", "lab", "hq", "group", "com", "io", "ai", "app"}


def company_core(name: str) -> str:
    words = re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).split()
    while len(words) > 1 and words[-1] in _SUFFIXES:
        words.pop()
    return " ".join(words)


def mentions_company(company: str, *texts: str) -> bool:
    core = company_core(company)
    if not core:
        return False
    blob = " " + re.sub(r"[^a-z0-9]+", " ", " ".join(t or "" for t in texts).lower()) + " "
    return f" {core} " in blob or (" " in core and f" {core.replace(' ', '')} " in blob)


_TITLE_SWAPS = {"jr": "junior", "sr": "senior", "fullstack": "full stack", "frontend": "front end",
                "backend": "back end", "ml": "machine learning", "ai": "ai", "&": "and", "dev": "developer"}
_TITLE_NOISE = {"remote", "fully", "100", "hybrid", "work", "from", "home", "anywhere", "the", "a", "an", "of", "and"}


def title_tokens(title: str) -> frozenset[str]:
    text = (title or "").lower().split(" | ")[0]
    text = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", text)
    words = []
    for word in re.sub(r"[^a-z0-9&]+", " ", text).split():
        words.extend(_TITLE_SWAPS.get(word, word).split())
    return frozenset(w for w in words if w not in _TITLE_NOISE)


def title_score(want: str, got: str) -> float:
    a, b = title_tokens(want), title_tokens(got)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


TITLE_MATCH = 0.75


# --- the Himalayas page ----------------------------------------------------------------

def _walk_links(data, found: list[str]) -> None:
    if isinstance(data, dict):
        for key, value in data.items():
            if key in _LINK_KEYS and isinstance(value, str) and value.startswith("http"):
                found.append(value)
            else:
                _walk_links(value, found)
    elif isinstance(data, list):
        for item in data:
            _walk_links(item, found)


def _external(url: str) -> bool:
    host = _host(url)
    return bool(host) and host != "himalayas.app" and not host.endswith(".himalayas.app")


def strip_board_tracking(url: str) -> str:
    """Drop the utm and ref parameters a board appends; keep the posting's own query."""
    parts = urlsplit(url)
    kept = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if not k.lower().startswith("utm_") and k.lower() not in {"ref", "source"}]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(kept), ""))


def parse_himalayas(page: str) -> dict:
    """Outbound apply links plus the hiring company, its domain and the title.

    Order: __NEXT_DATA__ JSON, ld+json JobPosting, the app router flight payload
    (`self.__next_f`, escaped JSON), then anchors whose text starts with "Apply"."""
    page = page or ""
    links: list[str] = []
    info = {"links": links, "company": "", "domain": "", "title": "", "direct_apply": None}

    match = re.search(r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>', page, re.S)
    if match:
        try:
            _walk_links(json.loads(match.group(1)), links)
        except ValueError:
            pass

    for block in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        for item in data if isinstance(data, list) else [data]:
            if not isinstance(item, dict) or item.get("@type") != "JobPosting":
                continue
            info["title"] = info["title"] or str(item.get("title") or "")
            info["direct_apply"] = item.get("directApply")
            org = item.get("hiringOrganization") or {}
            if isinstance(org, dict):
                info["company"] = info["company"] or str(org.get("name") or "")
                same = str(org.get("sameAs") or "")
                info["domain"] = info["domain"] or _host(same if "//" in same else f"https://{same}")
            for key in ("url", *_LINK_KEYS):
                value = item.get(key)
                if isinstance(value, str) and value.startswith("http"):
                    links.append(value)

    flight = page.replace('\\"', '"').replace("\\u0026", "&").replace("\\/", "/")
    for key in _LINK_KEYS:
        links.extend(re.findall(rf'"{key}":"(https?://[^"]+)"', flight))

    for attrs, text in re.findall(r"<a\b([^>]*)>(.*?)</a>", page, re.S | re.I):
        label = html_lib.unescape(re.sub(r"<[^>]+>", " ", text)).strip()
        href = re.search(r'href="([^"]+)"', attrs)
        if href and len(label) <= 40 and re.match(r"apply\b", label, re.I):
            links.append(html_lib.unescape(href.group(1)))

    seen: list[str] = []
    for link in links:
        link = strip_board_tracking(html_lib.unescape(link))
        if _external(link) and link not in seen:
            seen.append(link)
    info["links"] = seen
    return info


def blocked(status: int, body: str) -> bool:
    return status != 200 or not body or bool(_CHALLENGE.search(body[:5000]))


# --- the public ATS boards ---------------------------------------------------------------

def _json(body: str):
    try:
        return json.loads(body)
    except ValueError:
        return None


def _gh_text(job: dict) -> str:
    return ats.html_to_text(html_lib.unescape(job.get("content") or ""))


def _gh_url(slug: str, job: dict) -> str:
    absolute = str(job.get("absolute_url") or "")
    if _host(absolute).endswith("greenhouse.io"):
        return absolute
    # The board embeds on the company site, which hosts no form of its own; the embed
    # app is the Greenhouse form itself.
    return f"https://job-boards.greenhouse.io/embed/job_app?for={quote(slug)}&token={job.get('id')}"


def board_postings(kind: str, slug: str, get: ats.Http, cache: dict | None = None) -> list[dict]:
    """[{title, url, text, company, location}] of one company's public board, [] when none."""
    key = (kind, slug)
    if cache is not None and key in cache:
        return cache[key]
    out: list[dict] = []
    if kind == "greenhouse":
        # No ?content=true: a big board's descriptions overflow the body cap. The chosen
        # posting's description is read on its own by verify().
        status, _, body = get("GET", f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs")
        data = _json(body) if status == 200 else None
        for job in (data or {}).get("jobs", []) if isinstance(data, dict) else []:
            out.append({"title": job.get("title") or "", "url": _gh_url(slug, job), "text": "",
                        "company": job.get("company_name") or "",
                        "location": (job.get("location") or {}).get("name", "") if isinstance(job.get("location"), dict) else ""})
    elif kind == "lever":
        status, _, body = get("GET", f"https://api.lever.co/v0/postings/{slug}?mode=json")
        data = _json(body) if status == 200 else None
        for job in data if isinstance(data, list) else []:
            out.append({"title": job.get("text") or "", "url": job.get("hostedUrl") or "",
                        "text": job.get("descriptionPlain") or ats.html_to_text(job.get("description") or ""),
                        "company": "", "location": (job.get("categories") or {}).get("location", "")})
    elif kind == "ashby":
        status, _, body = get("GET", f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
        data = _json(body) if status == 200 else None
        for job in (data or {}).get("jobs", []) if isinstance(data, dict) else []:
            out.append({"title": job.get("title") or "", "url": job.get("jobUrl") or "", "id": str(job.get("id") or "").lower(),
                        "text": job.get("descriptionPlain") or ats.html_to_text(job.get("descriptionHtml") or ""),
                        "company": "", "location": job.get("location") or ""})
    if cache is not None:
        cache[key] = out
    return out


def slug_candidates(company: str, *hints: str) -> list[str]:
    words = re.sub(r"[^a-z0-9]+", " ", (company or "").lower()).split()
    core = company_core(company).split()
    found = []
    for hint in hints:
        hint = (hint or "").lower()
        if "." in hint:  # a domain: its registrable label
            labels = [p for p in hint.split(".") if p not in {"www", "careers", "jobs", "apply"}]
            hint = labels[0] if len(labels) >= 2 else ""
        if hint:
            found.append(hint)
    for parts in (words, core):
        if parts:
            found += ["".join(parts), "-".join(parts)]
    out: list[str] = []
    for slug in found:
        slug = re.sub(r"[^a-z0-9-]", "", slug).strip("-")
        if slug and slug not in out:
            out.append(slug)
    return out[:4]


def _location_rank(location: str) -> int:
    loc = (location or "").lower()
    if "canada" in loc or re.search(r"\b(toronto|vancouver|montreal|ottawa|calgary)\b", loc):
        return 3
    if re.search(r"americas|north america", loc):
        return 2
    if re.search(r"remote|anywhere|worldwide|home based|global", loc):
        return 1
    return 0


def pick_posting(postings: list[dict], role: str) -> tuple[dict | None, str]:
    scored = [(title_score(role, p["title"]), p) for p in postings]
    best = max((s for s, _ in scored), default=0.0)
    if best < TITLE_MATCH:
        return None, "no open posting with the dossier's title"
    top = [p for s, p in scored if s == best]
    if len(top) > 1:
        rank = max(_location_rank(p["location"]) for p in top)
        top = [p for p in top if _location_rank(p["location"]) == rank]
        if len(top) > 1:
            return None, f"{len(top)} open postings titled {top[0]['title']!r}, ambiguous"
    return top[0], ""


# --- verifying one candidate ---------------------------------------------------------------

def _ats_kind(url: str) -> str:
    host = _host(url)
    if host == "jobs.ashbyhq.com":
        return "ashby"
    if host in {"boards.greenhouse.io", "job-boards.greenhouse.io"}:
        return "greenhouse"
    if host in {"jobs.lever.co", "jobs.eu.lever.co"}:
        return "lever"
    return "other"


def _page_title(body: str) -> str:
    for pattern in (r'<meta[^>]+property="og:title"[^>]+content="([^"]*)"', r"<title[^>]*>(.*?)</title>"):
        match = re.search(pattern, body or "", re.S | re.I)
        if match:
            return html_lib.unescape(match.group(1)).strip()
    return ""


def verify(url: str, company: str, role: str, get: ats.Http, cache: dict | None = None) -> tuple[str, str]:
    """("", ats kind) when the posting at `url` is open, names the company and the role;
    else (reason, ats kind). The redirect target is what is checked, never the link."""
    posting = ats.detect(url)
    if _host(url).endswith("greenhouse.io") and "/embed/job_app" in urlsplit(url).path:
        query = parse_qs(urlsplit(url).query)
        slug, token = (query.get("for") or [""])[0], (query.get("token") or [""])[0]
        posting = ats.Posting("greenhouse", slug, token) if slug and token.isdigit() else None
    if posting is not None and posting.kind in {"ashby", "greenhouse", "lever"}:
        if posting.kind == "greenhouse":
            status, _, body = get("GET", f"https://boards-api.greenhouse.io/v1/boards/{posting.org}/jobs/{posting.id}")
            data = _json(body) if status == 200 else None
            if not isinstance(data, dict):
                return f"greenhouse posting not open (http {status})", "greenhouse"
            title, text, named = data.get("title") or "", _gh_text(data), data.get("company_name") or ""
        elif posting.kind == "lever":
            api = "api.eu.lever.co" if ".eu." in _host(url) else "api.lever.co"
            status, _, body = get("GET", f"https://{api}/v0/postings/{posting.org}/{posting.id}")
            data = _json(body) if status == 200 else None
            if not isinstance(data, dict):
                return f"lever posting not open (http {status})", "lever"
            title, text, named = data.get("text") or "", data.get("descriptionPlain") or "", ""
        else:
            jobs = [p for p in board_postings("ashby", posting.org, get, cache) if p.get("id") == posting.id]
            if not jobs:
                return "ashby posting not on the company's open board", "ashby"
            title, text, named = jobs[0]["title"], jobs[0]["text"], ""
        ats_kind = posting.kind
    else:
        status, final, body = get("GET", url)
        if status != 200 or not body:
            return f"apply page did not load (http {status})", "other"
        if _host(final) != _host(url) and not ats.is_ats_posting(final) and not ats.is_careers_page(final):
            return f"redirected to {final}, not an employer posting", "other"
        title, text, named = _page_title(body), ats.html_to_text(body), ""
        ats_kind = _ats_kind(final)
        if ats_kind != "other":
            url = final
    if not mentions_company(company, named, title, text):
        return f"page does not name {company}, possible redirect trap", ats_kind
    if title and title_score(role, title) < TITLE_MATCH and not mentions_role(role, text):
        return f"page title {title[:80]!r} does not match the role", ats_kind
    return "", ats_kind


def mentions_role(role: str, text: str) -> bool:
    want = title_tokens(role)
    have = set(re.sub(r"[^a-z0-9&]+", " ", (text or "").lower()).split())
    return bool(want) and want <= have and len(want) >= 2


# --- the whole resolution -------------------------------------------------------------------

def _embed(url: str, company: str, role: str, get: ats.Http) -> Resolution:
    kind, ident = embed_id(url)
    tried = []
    for slug in slug_candidates(company, _host(url)):
        tried.append(f"{kind}:{slug}")
        if kind == "greenhouse":
            status, _, body = get("GET", f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{ident}")
            data = _json(body) if status == 200 else None
            if not isinstance(data, dict):
                continue
            hosted = _gh_url(slug, data)
            if not mentions_company(company, data.get("company_name") or "", _gh_text(data)):
                return Resolution("failed", reason=f"greenhouse board {slug} job {ident} is not {company}", tried=tried)
        else:
            if not any(p.get("id") == ident for p in board_postings("ashby", slug, get)):
                continue
            hosted = f"https://jobs.ashbyhq.com/{slug}/{ident}"
        return Resolution("resolved", url=hosted, ats=kind, method="embed", tried=tried)
    return Resolution("unsupported", reason=f"no {kind} board slug found for {_host(url)}", tried=tried)


def resolve(url: str, company: str, role: str, *, get: ats.Http = ats.http,
            read_page: ReadPage | None = None, cache: dict | None = None) -> Resolution:
    url = (url or "").strip()
    if embed_id(url)[0] and not himalayas_slug(url):
        return _embed(url, company, role, get)
    slug = himalayas_slug(url)
    if not slug:
        return Resolution("unsupported", reason="not a Himalayas job page or an ATS embed")

    tried: list[str] = []
    status, _, body = get("GET", url)
    info = parse_himalayas(body) if not blocked(status, body) else None
    tried.append("page http" if info else f"page http blocked ({status})")
    if info is None and read_page is not None:
        try:
            body = read_page(url) or ""
        except Exception as error:  # the browser is optional; its failure is a reason
            body = ""
            tried.append(f"page browser error: {str(error)[:80]}")
        if body and not blocked(200, body):
            info = parse_himalayas(body)
            tried.append("page browser")
    info = info or {"links": [], "company": "", "domain": "", "title": ""}

    refusals = []
    for link in info["links"]:
        candidate = link
        if embed_id(link)[0]:
            inner = _embed(link, company, role, get)
            tried += inner.tried
            if inner.status != "resolved":
                refusals.append(inner.reason)
                continue
            candidate = inner.url
        reason, kind = verify(candidate, company, role, get, cache)
        tried.append(f"link {candidate[:120]}")
        if not reason:
            return Resolution("resolved", url=candidate, ats=kind, method="page link", tried=tried)
        refusals.append(reason)

    for board in slug_candidates(company, slug, info.get("domain", "")):
        for kind in ("greenhouse", "lever", "ashby"):
            postings = board_postings(kind, board, get, cache)
            if not postings:
                continue
            tried.append(f"{kind}:{board} ({len(postings)} open)")
            named = [p for p in postings if mentions_company(company, p["company"], p["title"], p["text"])]
            if not named:
                refusals.append(f"{kind} board {board} does not name {company}")
                continue
            posting, why = pick_posting(named, role)
            if posting is None:
                refusals.append(f"{kind}:{board}: {why}")
                continue
            why, _ = verify(posting["url"], company, role, get, cache)
            if why:
                refusals.append(f"{kind}:{board}: {why}")
                continue
            return Resolution("resolved", url=posting["url"], ats=kind, method="ats board search", tried=tried)

    if not refusals:
        page = "read" if info.get("title") or info.get("links") else "not readable (Cloudflare check)"
        refusals.append(f"Himalayas page {page}, no employer apply link on it, and no Greenhouse, Lever "
                        f"or Ashby board under {', '.join(slug_candidates(company, slug, info.get('domain', '')))}")
    reason = "; ".join(dict.fromkeys(refusals))
    return Resolution("failed", reason=reason[:400], tried=tried)
