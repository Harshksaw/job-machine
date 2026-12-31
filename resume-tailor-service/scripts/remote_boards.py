"""Harvest remote software roles from public remote job board feeds and tier them.

    uv run python scripts/remote_boards.py [--out data/remote_candidates.json] [--days 21]

Boards (all public JSON, no login, no browser): Himalayas, Remotive, Jobicy, Working
Nomads, Remote OK. No board is asked to filter by country: every listing is fetched and
`app.regions.classify_location` tiers it locally, following AGENTS.md:

- Tier A: remote open to Canada, or anywhere.
- Tier A2: remote limited to the US, UK, Australia, New Zealand or another
  country outside India and Europe.
- Tier E: remote limited to Europe (EU, EEA, Switzerland and the rest of Europe outside the
  UK), or a European company. Kept, worked last.
- Unknown: remote, with no hiring location given. Kept for research.
- Dropped: anything based in India, even when another region also matches.

The job description is read for where the company is based ("headquartered in X",
"X-based"): an India based company is dropped, a European company drops to Tier E.

Country order inside the output: Canada, US, UK, Australia, New Zealand, other, Europe last.
Each kept row carries `tier` and `region`. Rows are also filtered to engineering roles below
senior and deduped against the dossier store with the store's own canonical URL plus a
company and role match.

Output goes to the gitignored `resume-tailor-service/data/` folder by default (it carries
per company application history and the repo is PUBLIC). A funnel summary is written next
to it as `<name>.summary.json`:
{run_at, sources: {name: {fetched, kept: {A, A2, E}, dropped: {reason: n}}}}.

This script only harvests. Fit scoring and `/api/jobs/capture` stay agent steps, as
AGENTS.md requires, so nothing is written to the dossier store here. Remote OK's API
terms ask that it be credited as the source, so its rows carry `source: Remote OK`.
"""
import argparse
import html
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

SERVICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SERVICE))
from app.job_store import canonical_job_url, load_jobs  # noqa: E402
from app.ranking import is_blocked_company  # noqa: E402
from app.titles import SENIOR_TITLE, TITLE_DROP, TITLE_KEEP  # noqa: E402
from app.regions import classify_location  # noqa: E402

DEFAULT_OUT = SERVICE / "data" / "remote_candidates.json"
TIERS = ("A", "A2", "E", "unknown")


# An honest client name. Remotive and Remote OK refuse the bare Python-urllib default.
USER_AGENT = "job-machine-remote-boards/1.0 (personal job search)"


def fetch_json(url: str):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read())


def fetch_text(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8", errors="replace")


def strip_html(text: str) -> str:
    text = re.sub(r"<(br|/p|/li|/h\d)[^>]*>", "\n", text or "", flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    return re.sub(r"\n{3,}", "\n\n", html.unescape(text)).strip()


def himalayas() -> list[dict]:
    rows = []
    for query in ("software engineer", "developer", "machine learning", "full stack"):
        for page in range(1, 6):
            # No country filter: every region is tiered locally by classify_location.
            params = urllib.parse.urlencode({"q": query, "page": page})
            data = fetch_json(f"https://himalayas.app/jobs/api/search?{params}")
            for job in data.get("jobs", []):
                rows.append(
                    {
                        "source": "Himalayas",
                        "company": job.get("companyName", ""),
                        "role": job.get("title", ""),
                        "job_url": job.get("guid") or job.get("applicationLink", ""),
                        "location": _places(job.get("locationRestrictions")),
                        "seniority": ", ".join(job.get("seniority") or []),
                        "salary": _salary(job.get("minSalary"), job.get("maxSalary"),
                                          job.get("currency"), job.get("salaryPeriod")),
                        "posted": _epoch(job.get("pubDate")),
                        "jd_text": strip_html(job.get("description", "")),
                    }
                )
            if len(data.get("jobs", [])) < 20:
                break
            time.sleep(1)
    return rows


def remotive() -> list[dict]:
    data = fetch_json("https://remotive.com/api/remote-jobs?category=software-dev")
    return [
        {
            "source": "Remotive",
            "company": job.get("company_name", ""),
            "role": job.get("title", ""),
            "job_url": job.get("url", ""),
            "location": job.get("candidate_required_location", ""),
            "seniority": "",
            "salary": job.get("salary", ""),
            "posted": (job.get("publication_date") or "")[:10],
            "jd_text": strip_html(job.get("description", "")),
        }
        for job in data.get("jobs", [])
    ]


def jobicy() -> list[dict]:
    rows = []
    for industry in ("engineering", "dev", "data-science"):
        # No geo filter: every region is tiered locally by classify_location.
        url = f"https://jobicy.com/api/v2/remote-jobs?count=50&industry={industry}"
        for job in fetch_json(url).get("jobs", []):
            rows.append(
                {
                    "source": "Jobicy",
                    "company": job.get("companyName", ""),
                    "role": html.unescape(job.get("jobTitle", "")),
                    "job_url": job.get("url", ""),
                    "location": job.get("jobGeo", ""),
                    "seniority": job.get("jobLevel", ""),
                    "salary": _salary(job.get("salaryMin"), job.get("salaryMax"),
                                      job.get("salaryCurrency"), job.get("salaryPeriod")),
                    "posted": (job.get("pubDate") or "")[:10],
                    "jd_text": strip_html(job.get("jobDescription", "")),
                }
            )
        time.sleep(1)
    return rows


def working_nomads() -> list[dict]:
    return [
        {
            "source": "Working Nomads",
            "company": job.get("company_name", ""),
            "role": job.get("title", ""),
            "job_url": job.get("url", ""),
            "location": job.get("location", ""),
            "seniority": "",
            "salary": "",
            "posted": (job.get("pub_date") or "")[:10],
            "jd_text": strip_html(job.get("description", "")),
        }
        for job in fetch_json("https://www.workingnomads.com/api/exposed_jobs/")
        if job.get("category_name") in ("Development", "Data", "DevOps", "Machine Learning")
    ]


def remote_ok() -> list[dict]:
    data = fetch_json("https://remoteok.com/api")[1:]  # row 0 is the API terms notice
    return [
        {
            "source": "Remote OK",
            "company": job.get("company", ""),
            "role": job.get("position", ""),
            "job_url": job.get("url", ""),
            "location": job.get("location", ""),
            "seniority": "",
            "salary": _salary(job.get("salary_min"), job.get("salary_max"), "USD", "year"),
            "posted": (job.get("date") or "")[:10],
            "jd_text": strip_html(job.get("description", "")),
        }
        for job in data
    ]


# LinkedIn's logged-out job search (the page anyone sees without an account). f_WT=2 is
# remote, f_E=1,2,3 internship, entry level and associate, f_TPR=r604800 the past week.
LINKEDIN_SEARCH = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
LINKEDIN_QUERIES = ("software engineer", "full stack developer", "backend engineer", "AI engineer")
# He targets remote roles outside Canada (AGENTS.md), so a Canada search finds only drops.
# Harsh targets remote roles in the US (2026-12-23), so only the US and worldwide are searched;
# one page per place keeps the crawl small enough that LinkedIn does not answer 429.
LINKEDIN_PLACES = ("United States", "Worldwide")
LINKEDIN_PAGES = 1
LINKEDIN_PAUSE = 8.0
LINKEDIN_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124 Safari/537.36")
_LI_CARD = re.compile(r'<li>(.*?)</li>', re.S)
_LI_FIELD = {
    "id": re.compile(r'urn:li:jobPosting:(\d+)'),
    "role": re.compile(r'base-search-card__title">\s*(.*?)\s*</h3>', re.S),
    "company": re.compile(r'base-search-card__subtitle">.*?>\s*(.*?)\s*</a>', re.S),
    "location": re.compile(r'job-search-card__location">\s*(.*?)\s*</span>', re.S),
    "posted": re.compile(r'datetime="(\d{4}-\d{2}-\d{2})"'),
}


def parse_linkedin_cards(page: str, place: str) -> list[dict]:
    rows = []
    for card in _LI_CARD.findall(page):
        found = {k: (m.group(1) if (m := rx.search(card)) else "") for k, rx in _LI_FIELD.items()}
        if not (found["id"] and found["role"] and found["company"]):
            continue
        where = html.unescape(found["location"]) or place
        rows.append({
            "source": "LinkedIn",
            "company": html.unescape(found["company"]),
            "role": html.unescape(found["role"]),
            "job_url": f"https://www.linkedin.com/jobs/view/{found['id']}",
            # The search asked for remote only, so say so: the card shows just the country.
            "location": where if re.search(r"remote", where, re.I) else f"Remote, {where}",
            "seniority": "", "salary": "", "posted": found["posted"], "jd_text": "",
        })
    return rows


def linkedin(get=None, sleep=time.sleep) -> list[dict]:
    """Slow on purpose: LinkedIn answers 429 to a fast client, more often from a cloud IP.
    A 429 ends the crawl and keeps what came back; the next scheduled run tries again."""
    def fetch(url: str) -> str:
        request = urllib.request.Request(url, headers={"User-Agent": LINKEDIN_AGENT})
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.read().decode("utf-8", "replace")

    get = get or fetch
    rows: list[dict] = []
    for place in LINKEDIN_PLACES:
        for query in LINKEDIN_QUERIES:
            for page in range(LINKEDIN_PAGES):
                params = urllib.parse.urlencode({"keywords": query, "location": place, "f_WT": 2,
                                                 "f_E": "1,2,3", "f_TPR": "r604800", "start": 25 * page})
                try:
                    found = parse_linkedin_cards(get(f"{LINKEDIN_SEARCH}?{params}"), place)
                except urllib.error.HTTPError as exc:
                    if exc.code == 429:
                        return rows
                    break
                rows.extend(found)
                sleep(LINKEDIN_PAUSE)
                if len(found) < 10:
                    break
    return rows


def _places(restrictions) -> str:
    """Himalayas documents objects ({alpha2, name, slug}); the live feed has sent strings."""
    names = [p.get("name", "") if isinstance(p, dict) else str(p) for p in restrictions or []]
    return "Worldwide" if restrictions == [] else ", ".join(n for n in names if n)


def _salary(low, high, currency, period) -> str:
    if not low and not high:
        return ""
    return f"{currency or ''} {low or '?'} to {high or '?'} per {period or 'year'}".strip()


def _epoch(value) -> str:
    try:
        return datetime.fromtimestamp(int(value), tz=timezone.utc).date().isoformat()
    except (TypeError, ValueError):
        return ""


def _company_key(company: str) -> str:
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\b(inc|ltd|llc|corp|co)\b\.?", "", company.lower()))


def _role_key(role: str) -> str:
    """Role identity preserves specializations and ignores the remote label and punctuation."""
    role = re.sub(r"\bremote\b", " ", role.lower())
    return " ".join(re.findall(r"[a-z0-9]+", role))


def keep(row: dict, since: str) -> str:
    """Return a drop reason, or '' to keep the row. Writes `tier` and `region` on the row."""
    if is_blocked_company(row.get("company", "")):
        return "blocked company"
    if not TITLE_KEEP.search(row["role"]) or SENIOR_TITLE.search(row["role"]) or TITLE_DROP.search(row["role"]):
        return "title"
    where = classify_location(row["location"], row.get("remote_scope", ""), description=row["jd_text"])
    row["tier"], row["region"] = where.tier, where.region
    row["_rank"] = where.rank
    if where.tier == "drop":
        return where.reason
    if row["posted"] and row["posted"] < since:
        return "stale"
    if len(row["jd_text"]) < 300:
        if not row.get("job_url"):
            return "no jd or listing link"
        row["needs_full_jd"] = True
    return ""


_WORKABLE_QUERIES = ("software engineer", "full stack engineer", "backend engineer", "ai engineer")
_WWR_FEEDS = (
    "remote-full-stack-programming-jobs",
    "remote-back-end-programming-jobs",
    "remote-devops-sysadmin-jobs",
)
_MARKETPLACE_SKIP = ("lemon.io", "proxify", "a.team", "toptal", "turing", "bairesdev")
_URL_IN_TEXT = re.compile(r"https?://[^\s<>\"')\]]+")


def workable() -> list[dict]:
    """Public Workable remote board API (zero auth, direct employer apply links)."""
    rows: list[dict] = []
    seen: set[str] = set()
    for query in _WORKABLE_QUERIES:
        params = urllib.parse.urlencode({"query": query, "workplace": "remote"})
        data = fetch_json(f"https://jobs.workable.com/api/v1/jobs?{params}")
        for job in data.get("jobs") or []:
            url = (job.get("url") or "").strip()
            jid = str(job.get("id") or url)
            if not url or jid in seen:
                continue
            seen.add(jid)
            company_obj = job.get("company") or {}
            company = company_obj.get("title", "") if isinstance(company_obj, dict) else str(company_obj)
            loc_obj = job.get("location") or {}
            country = loc_obj.get("countryName", "") if isinstance(loc_obj, dict) else ""
            raw_locs = [str(x).strip() for x in (job.get("locations") or []) if str(x).strip() and str(x).upper() != "TELECOMMUTE"]
            location = ", ".join(dict.fromkeys(raw_locs)) or country or "Worldwide"
            desc = " ".join(
                strip_html(str(job.get(part) or ""))
                for part in ("description", "requirementsSection", "benefitsSection")
                if job.get(part)
            ).strip()
            rows.append({
                "source": "Workable",
                "company": company.strip(),
                "role": (job.get("title") or "").strip(),
                "job_url": url,
                "location": location,
                "remote_scope": "remote",
                "seniority": "",
                "salary": "",
                "posted": str(job.get("created") or "")[:10],
                "jd_text": desc,
            })
    return rows


def _parse_hn_comment(comment: dict) -> dict | None:
    raw = comment.get("text") or ""
    if not raw or "remote" not in raw.lower():
        return None
    text = strip_html(raw)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return None
    header = lines[0]
    parts = [p.strip() for p in header.split("|") if p.strip()]
    if len(parts) < 2:
        return None
    company = parts[0][:80]
    role = parts[1][:120]
    location = " | ".join(p for p in parts[2:] if any(k in p.lower() for k in ("remote", "us", "usa", "canada", "uk", "eu", "global", "worldwide", "anywhere"))) or header
    hn_url = f"https://news.ycombinator.com/item?id={comment.get('id')}"
    urls = [u.rstrip(".,;:") for u in _URL_IN_TEXT.findall(raw)]
    job_url = next((u for u in urls if "news.ycombinator.com" not in u), hn_url)
    return {
        "source": "Hacker News (Who is hiring)",
        "company": company,
        "role": role,
        "job_url": job_url,
        "location": location[:120],
        "remote_scope": "remote",
        "seniority": "",
        "salary": "",
        "posted": str(comment.get("created_at") or "")[:10],
        "jd_text": text,
    }


def hacker_news() -> list[dict]:
    """Latest HN 'Who is hiring' thread via Algolia API (zero auth, direct hiring contacts)."""
    search = fetch_json("https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=1")
    hits = search.get("hits") or []
    if not hits:
        return []
    story_id = hits[0].get("objectID")
    if not story_id:
        return []
    item = fetch_json(f"https://hn.algolia.com/api/v1/items/{story_id}")
    rows: list[dict] = []
    for child in item.get("children") or []:
        row = _parse_hn_comment(child)
        if row is not None:
            rows.append(row)
    return rows


def we_work_remotely() -> list[dict]:
    """Public We Work Remotely RSS categories, skipping talent marketplaces."""
    rows: list[dict] = []
    seen: set[str] = set()
    for category in _WWR_FEEDS:
        xml_text = fetch_text(f"https://weworkremotely.com/categories/{category}.rss")
        root = ET.fromstring(xml_text)
        for item in root.findall("./channel/item"):
            title = (item.findtext("title") or "").strip()
            if ":" in title:
                company, role = (part.strip() for part in title.split(":", 1))
            else:
                company, role = "", title
            if any(bad in company.lower() for bad in _MARKETPLACE_SKIP):
                continue
            link = (item.findtext("guid") or item.findtext("link") or "").strip()
            if link:
                link = link.split("?utm_")[0]
            if not link or link in seen:
                continue
            seen.add(link)
            region = (item.findtext("region") or "").strip()
            country = (item.findtext("country") or "").strip()
            location = ", ".join(p for p in (region, country) if p) or "Worldwide"
            posted = ""
            pub_date = (item.findtext("pubDate") or "").strip()
            if pub_date:
                try:
                    posted = parsedate_to_datetime(pub_date).date().isoformat()
                except (TypeError, ValueError):
                    posted = ""
            rows.append({
                "source": "We Work Remotely",
                "company": company,
                "role": role,
                "job_url": link,
                "location": location,
                "remote_scope": "remote",
                "seniority": "",
                "salary": "",
                "posted": posted,
                "jd_text": strip_html(item.findtext("description") or ""),
            })
    return rows


SOURCES = (
    ("Workable", workable),
    ("Hacker News", hacker_news),
    ("We Work Remotely", we_work_remotely),
    ("Himalayas", himalayas),
    ("Remotive", remotive),
    ("Jobicy", jobicy),
    ("Working Nomads", working_nomads),
    ("Remote OK", remote_ok),
)


def harvest(sources=None, since: str | None = None, known_jobs=None, *, days: int = 21,
            out: Path | None = None) -> tuple[list[dict], dict]:
    """Fetch every source, tier and dedupe the rows. Returns (kept rows, funnel summary).

    The one entry point for the CLI and the `remote_boards` task pipeline. Defaults: every
    board in SOURCES, postings from the last `days` days, the dossier store for dedupe.
    With `out`, the rows are written there and the summary next to it (summary_path)."""
    if sources is None:
        sources = SOURCES
    if since is None:
        since = (datetime.now(timezone.utc) - timedelta(days=days)).date().isoformat()
    known_urls, known_keys = set(), set()
    touched = {}  # company -> statuses, so a new role at a company he already applied to is visible
    for job in (load_jobs() if known_jobs is None else known_jobs):
        known_urls.add(canonical_job_url(job.job_url))
        known_keys.add((_company_key(job.company), _role_key(job.role)))
        touched.setdefault(_company_key(job.company), set()).add(job.status)

    summary = {"run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "sources": {}}
    kept, seen = [], set()
    for name, fetch in sources:
        counts = {"fetched": 0, "kept": {tier: 0 for tier in TIERS}, "dropped": {}}
        summary["sources"][name] = counts
        try:
            rows = fetch()
        except Exception as exc:  # one dead board must not sink the run
            counts["error"] = str(exc)[:300]
            continue
        counts["fetched"] = len(rows)
        for row in rows:
            reason = keep(row, since)
            key = (_company_key(row["company"]), _role_key(row["role"]))
            statuses = touched.get(key[0], set()) & {"applied", "applying", "interview", "rejected"}
            row["company_history"] = ", ".join(sorted(statuses))
            url = canonical_job_url(row["job_url"])
            if not reason and ((url and url in known_urls) or key in known_keys):
                reason = "already in dossiers"
            if not reason and ((url and url in seen) or key in seen):
                reason = "duplicate across boards"
            if reason:
                counts["dropped"][reason] = counts["dropped"].get(reason, 0) + 1
                row.pop("_rank", None)
                continue
            seen.update({url, key})
            counts["kept"][row["tier"]] += 1
            kept.append(row)

    # Country order: Canada, US, UK, Australia, New Zealand, other, Europe last.
    kept.sort(key=lambda row: (TIERS.index(row["tier"]), row["_rank"]))
    for row in kept:
        row.pop("_rank", None)
    if out is not None:
        write_outputs(out, kept, summary)
    return kept, summary


def summary_path(out: Path) -> Path:
    return out.with_name(f"{out.stem}.summary.json")


def write_outputs(out: Path, kept: list[dict], summary: dict) -> None:
    """The rows to `out` and the funnel summary beside it, the summary last so a reader
    of the summary never sees a newer count than the rows on disk."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(kept, indent=1))
    summary_path(out).write_text(json.dumps(summary, indent=1))


def _report(summary: dict) -> None:
    for name, counts in summary["sources"].items():
        if "error" in counts:
            print(f"{name}: FAILED {counts['error']}", file=sys.stderr)
            continue
        tiers = " ".join(f"{tier} {n}" for tier, n in counts["kept"].items())
        print(f"{name}: fetched {counts['fetched']}, kept {tiers}, dropped {counts['dropped']}",
              file=sys.stderr)


def main(argv: list[str] | None = None) -> None:
    from dotenv import load_dotenv

    # Without the service's DATABASE_URL, dedupe reads stale JSON and misses applied dossiers.
    load_dotenv(SERVICE / ".env")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=None,
                        help="default: resume-tailor-service/data/remote_candidates.json (gitignored)")
    parser.add_argument("--days", type=int, default=21, help="drop postings older than this")
    args = parser.parse_args(argv)
    out = args.out or DEFAULT_OUT

    kept, summary = harvest(SOURCES, known_jobs=load_jobs(), days=args.days, out=out)
    _report(summary)
    fetched = sum(c["fetched"] for c in summary["sources"].values())
    print(f"kept {len(kept)} of {fetched}", file=sys.stderr)
    print(f"wrote {out} and {summary_path(out).name}", file=sys.stderr)

if __name__ == "__main__":
    main()
