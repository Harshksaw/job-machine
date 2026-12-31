"""Jobright collector logic (scripts/jobright_collect.py). Pure code: no network, no browser.

The browser part reads Harsh's recommended jobs feed on jobright.ai (his own saved filters,
never changed) and writes what it saw to a raw dump. This module turns that dump into clean
listings, screens them with the same rules auto_capture uses (app/pipeline/tasks.py), dedupes
them against the dossier store, and decides which ones to capture under a daily cap.

Where the data comes from, in order of trust: Jobright's own JSON (the feed API response, then
`__NEXT_DATA__` or Next.js flight data on the job page), and only then the text of a feed card.
Field names are read from a list of likely keys, because Jobright's payload is not documented
and can change. A run that finds no jobs at all is reported as a layout change, never a crash.

State lives in one JSON file (logs/jobright-state.json): when the last run was, how many jobs
were captured today, which Jobright ids are already decided, and a stop flag set by a login
wall or a CAPTCHA.
"""
from __future__ import annotations

import html as html_lib
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

REPO = Path(__file__).resolve().parents[2]
LOG_DIR = REPO / "logs"
STATE_PATH = LOG_DIR / "jobright-state.json"
EVENTS_PATH = LOG_DIR / "jobright-collector.jsonl"
DUMP_PATH = LOG_DIR / "jobright-raw-last.json"
LAST_PATH = LOG_DIR / "jobright-last.json"
SHOTS_DIR = LOG_DIR / "jobright-shots"

SOURCE = "jobright"
BASE = "https://jobright.ai"
SEEN_LIMIT = 3000
SELECTOR_ALERT_STREAK = 3

# Browser result kinds.
STOP = {"login", "captcha"}
INFRA = {"ego_down", "api_down", "error"}

# Staffing shops and job aggregators that repost other companies' roles (the LinkedIn sweep's
# list, plus a few that show up on aggregators). app.ranking.BLOCKED_COMPANIES is checked too.
_AGGREGATOR = re.compile(
    r"remote hunter|robert half|teksystems|insight global|randstad|kforce|apex systems|taskverse|talentally|sotalent|jobot|\bdice\b|crossover|hire ?with|recruit|staffing|"
    r"talent (?:group|partners|solutions)|jobs? ?(?:board|list)|torentify|jobgether|talenthop|joinrs|"
    r"ampcus|raas infotek|pro integrate|strategic employment|alois|synthires|crossing hurdles|lensa|"
    r"talentify|jooble|ziprecruiter|careerbuilder|consult(?:ing|ancy)\b|outsourc", re.I)
_SENIOR = re.compile(r"senior|staff|principal|lead|director|executive|manager|head|vp", re.I)
_INTERN = re.compile(r"intern", re.I)
_NOT_REMOTE_MODE = re.compile(r"hybrid|on.?site|in.?office|in.?person", re.I)
_REMOTE_MODE = re.compile(r"remote", re.I)
_JOB_PATH = re.compile(r"/jobs/info/([A-Za-z0-9_-]+)")


DEFAULT_QUERIES = ("software engineer", "backend engineer", "full stack engineer", "AI engineer",
                   "junior software engineer", "entry level software engineer")
MAX_QUERIES = 6
MAX_SEARCH_PAGES = 3
# Jobright's job search page. Checked 2026-12-31: the page reads `value`, `workModel=Remote` and
# `daysAgo=1` from the URL into its search query (the page's own __NEXT_DATA__ shows them), and
# ignores a sort parameter, so results are sorted newest first here. Override with
# JM_JOBRIGHT_SEARCH_URL.
SEARCH_URL = f"{BASE}/jobs/search?value={{q}}&workModel=Remote&daysAgo=1"


def parse_queries(value) -> tuple:
    """A comma or pipe separated list, deduped, at most MAX_QUERIES; empty means the defaults."""
    seen, out = set(), []
    for part in re.split(r"[,|\n]", str(value or "")):
        part = " ".join(part.split())
        if part and part.lower() not in seen:
            seen.add(part.lower())
            out.append(part)
    return tuple(out[:MAX_QUERIES]) or DEFAULT_QUERIES


@dataclass(frozen=True)
class Settings:
    daily_cap: int = 50
    interval_hours: float = 5.0
    per_run: int = 25
    max_age_days: int = 21
    block_hours: float = 12.0
    search: bool = True
    queries: tuple = DEFAULT_QUERIES
    search_pages: int = 1

    @classmethod
    def from_env(cls, env: dict | None = None) -> "Settings":
        env = os.environ if env is None else env

        def num(name: str, default, cast):
            try:
                value = cast(str(env.get(name, "")).strip())
                return value if value >= 0 else default
            except (TypeError, ValueError):
                return default

        return cls(
            daily_cap=num("JM_JOBRIGHT_DAILY_CAP", cls.daily_cap, int),
            interval_hours=num("JM_JOBRIGHT_INTERVAL_H", cls.interval_hours, float),
            per_run=max(1, num("JM_JOBRIGHT_PER_RUN", cls.per_run, int)),
            max_age_days=num("JM_JOBRIGHT_MAX_AGE_DAYS", cls.max_age_days, int),
            block_hours=num("JM_JOBRIGHT_BLOCK_HOURS", cls.block_hours, float),
            search=str(env.get("JM_JOBRIGHT_SEARCH", "1")).strip().lower() not in {"0", "off", "false", "no", "n"},
            queries=parse_queries(env.get("JM_JOBRIGHT_QUERIES")),
            search_pages=min(MAX_SEARCH_PAGES, max(1, num("JM_JOBRIGHT_SEARCH_PAGES", cls.search_pages, int))),
        )


# --- state -------------------------------------------------------------------------------


def empty_state() -> dict:
    return {"day": "", "captured_today": 0, "last_run": None, "blocked": None,
            "selector_streak": 0, "seen_ids": []}


def load_state(path: Path | None = None) -> dict:
    try:
        data = json.loads((path or STATE_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return empty_state()
    return {**empty_state(), **data} if isinstance(data, dict) else empty_state()


def save_state(state: dict, path: Path | None = None) -> None:
    target = path or STATE_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    tmp.replace(target)


def log_event(row: dict, path: Path | None = None) -> dict:
    target = path or EVENTS_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    row = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **row}
    with target.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")
    return row


def _local_day(now: datetime) -> str:
    return now.astimezone().strftime("%Y-%m-%d")


def cap_left(state: dict, now: datetime, settings: Settings) -> int:
    used = state.get("captured_today", 0) if state.get("day") == _local_day(now) else 0
    return max(0, settings.daily_cap - used)


def may_run(state: dict, now: datetime, settings: Settings) -> tuple[bool, str]:
    """Whether a scheduled run may open Jobright now."""
    blocked = state.get("blocked")
    if blocked:
        until = _parse_time(blocked.get("until"))
        if until is None or now < until:
            return False, f"stopped: {blocked.get('reason', blocked.get('kind'))} (clear with --clear)"
    if cap_left(state, now, settings) <= 0:
        return False, f"daily cap of {settings.daily_cap} reached"
    last = _parse_time(state.get("last_run"))
    if last is not None and now - last < timedelta(hours=settings.interval_hours):
        wait = timedelta(hours=settings.interval_hours) - (now - last)
        return False, f"not due for {int(wait.total_seconds() // 60)} minutes"
    return True, ""


def record_run(state: dict, now: datetime, *, captured: int = 0, seen: list[str] = ()) -> dict:
    day = _local_day(now)
    if state.get("day") != day:
        state["day"], state["captured_today"] = day, 0
    state["captured_today"] = state.get("captured_today", 0) + captured
    state["last_run"] = now.isoformat(timespec="seconds")
    known = list(dict.fromkeys([*state.get("seen_ids", []), *seen]))
    state["seen_ids"] = known[-SEEN_LIMIT:]
    return state


def block(state: dict, kind: str, detail: str, now: datetime, settings: Settings) -> dict:
    reason = "needs Harsh login" if kind == "login" else "CAPTCHA on Jobright, needs Harsh"
    state["blocked"] = {"kind": kind, "reason": reason, "detail": detail[:300],
                        "at": now.isoformat(timespec="seconds"),
                        "until": (now + timedelta(hours=settings.block_hours)).isoformat(timespec="seconds")}
    return state


def clear(state: dict) -> dict:
    state["blocked"] = None
    state["selector_streak"] = 0
    return state


def _parse_time(value) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


# --- reading the dump ----------------------------------------------------------------------


def _first(d: dict, *keys):
    for key in keys:
        value = d.get(key) if isinstance(d, dict) else None
        if value not in (None, "", [], {}):
            return value
    return None


def _job_id(d: dict) -> str:
    value = _first(d, "jobId", "job_id", "jobID")
    if value is None and _first(d, "jobTitle", "title", "jobNlpTitle") is not None:
        value = d.get("id")
    return str(value).strip() if value not in (None, "") else ""


def _is_job(d: dict) -> bool:
    return bool(_job_id(d)) and _first(d, "jobTitle", "title", "jobNlpTitle") is not None


def find_jobs(obj, out: list | None = None, depth: int = 0) -> list[dict]:
    """Every job record in a JSON tree: a wrapper with `jobResult` (Jobright's feed shape) or a
    dict with a job id and a title. Does not descend into a record once found."""
    out = [] if out is None else out
    if depth > 40:
        return out
    if isinstance(obj, dict):
        inner = obj.get("jobResult")
        if isinstance(inner, dict) and _is_job(inner):
            out.append(obj)
            return out
        if _is_job(obj):
            out.append(obj)
            return out
        for value in obj.values():
            find_jobs(value, out, depth + 1)
    elif isinstance(obj, list):
        for value in obj:
            find_jobs(value, out, depth + 1)
    return out


def json_objects_in(text: str, key: str = '"jobId"', limit: int = 500) -> list:
    """Objects that carry `key`, cut out of a text blob such as Next.js flight data."""
    decoder = json.JSONDecoder()
    found, seen_starts = [], set()
    for match in re.finditer(re.escape(key), text or ""):
        pos, tries = match.start(), 0
        while tries < 60:
            pos = text.rfind("{", 0, pos)
            if pos < 0:
                break
            tries += 1
            if pos in seen_starts:
                break
            try:
                obj, end = decoder.raw_decode(text, pos)
            except ValueError:
                continue
            if end > match.start() and isinstance(obj, dict):
                seen_starts.add(pos)
                found.append(obj)
                break
        if len(found) >= limit:
            break
    return found


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return "\n".join(f"- {_text(v)}" if not isinstance(v, (list, dict)) else _text(v) for v in value if v)
    if isinstance(value, dict):
        return "\n".join(_text(v) for v in value.values() if v)
    raw = str(value)
    raw = re.sub(r"<(br|/p|/li|/h\d|/div)[^>]*>", "\n", raw, flags=re.I)
    raw = re.sub(r"<li[^>]*>", "- ", raw, flags=re.I)
    raw = html_lib.unescape(re.sub(r"<[^>]+>", "", raw))
    return re.sub(r"\n{3,}", "\n\n", raw).strip()


def _jd(job: dict) -> str:
    full = _first(job, "jobDescription", "description", "jobDesc", "fullDescription", "content")
    parts = [_text(full)] if full else []
    sections = (("", ("jobSummary", "summary")),
                ("Responsibilities", ("coreResponsibilities", "responsibilities")),
                ("Qualifications", ("qualifications", "requirements", "mustHaveQualifications")),
                ("Preferred", ("preferredQualifications", "niceToHave")),
                ("Benefits", ("benefits",)))
    for title, keys in sections:
        value = _first(job, *keys)
        if not value:
            continue
        if isinstance(value, dict):  # {"mustHave": [...], "preferredHave": [...]}
            value = "\n".join(_text(v) for v in value.values() if v)
        body = _text(value)
        if body and body not in parts[0:1] and not (parts and body in parts[0]):
            parts.append(f"{title}:\n{body}" if title else body)
    return "\n\n".join(p for p in parts if p).strip()[:20000]


def _score(value) -> int | None:
    try:
        number = float(str(value).strip().rstrip("%"))
    except (TypeError, ValueError):
        return None
    if 0 < number <= 1:
        number *= 100
    return int(round(number)) if 0 <= number <= 100 else None


def _salary(job: dict) -> str:
    desc = _first(job, "salaryDesc", "salary", "salaryRange", "compensation")
    if isinstance(desc, str):
        return desc.strip()
    low, high = _first(job, "minSalary", "salaryMin"), _first(job, "maxSalary", "salaryMax")
    if low or high:
        fmt = lambda n: f"${float(n):,.0f}" if str(n).replace(".", "", 1).isdigit() else str(n)
        return " to ".join(fmt(n) for n in (low, high) if n)
    return ""


_AGO = re.compile(r"(\d+)\s*(minute|min|hour|hr|day|week|month)s?\b", re.I)


def posted_date(value, now: datetime) -> str:
    """YYYY-MM-DD from an epoch (seconds or ms), an ISO date or an 'N days ago' text."""
    if value in (None, ""):
        return ""
    if isinstance(value, (int, float)) or str(value).strip().isdigit():
        number = float(value)
        if number > 1e11:
            number /= 1000
        try:
            return datetime.fromtimestamp(number, timezone.utc).strftime("%Y-%m-%d")
        except (OverflowError, OSError, ValueError):
            return ""
    text = str(value).strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}", text):
        return text[:10]
    if re.search(r"just now|today|moments? ago", text, re.I):
        return now.strftime("%Y-%m-%d")
    if re.search(r"yesterday", text, re.I):
        return (now - timedelta(days=1)).strftime("%Y-%m-%d")
    match = _AGO.search(text)
    if match:
        unit = match.group(2).lower()
        days = {"minute": 0, "min": 0, "hour": 0, "hr": 0, "day": 1, "week": 7, "month": 30}[unit] * int(match.group(1))
        return (now - timedelta(days=days)).strftime("%Y-%m-%d")
    return ""


def _host(url: str) -> str:
    try:
        return urlsplit(url).netloc.lower()
    except ValueError:
        return ""


def on_jobright(url: str) -> bool:
    return "jobright.ai" in _host(url)


def clean_apply_url(url: str) -> str:
    """The employer link without Jobright's tracking: utm_*, gh_src, lever-source and any
    parameter whose value names Jobright. Identity parameters (gh_jid and friends) stay."""
    url = (url or "").strip()
    if not url.lower().startswith(("http://", "https://")):
        return ""
    parts = urlsplit(url)
    kept = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if not (k.lower().startswith("utm_") or k.lower() in {"gh_src", "lever-source", "lever-source[]", "lever-origin"}
                    or "jobright" in v.lower())]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(kept), ""))


def _embedded_target(url: str) -> str:
    """A Jobright redirect that carries the employer link in its query (?url=, ?target=...)."""
    try:
        for key, value in parse_qsl(urlsplit(url).query):
            if key.lower() in {"url", "target", "redirect", "redirect_url", "dest", "link"} and value.startswith("http"):
                return value
    except ValueError:
        pass
    return ""


def apply_url(job: dict, resolved: str = "") -> str:
    """The original employer apply link, never a Jobright page. '' when none is known."""
    candidates = [resolved]
    for key in ("originalUrl", "applyLink", "applyUrl", "externalApplyUrl", "externalUrl", "sourceUrl", "jobUrl", "url"):
        value = job.get(key) if isinstance(job, dict) else None
        if isinstance(value, str):
            candidates.append(value)
    for link in candidates:
        link = (link or "").strip()
        if not link:
            continue
        if on_jobright(link):
            link = _embedded_target(link)
        cleaned = clean_apply_url(link)
        if cleaned and not on_jobright(cleaned):
            return cleaned
    return ""


def jobright_links(job: dict) -> list[str]:
    """Apply links on jobright.ai that the browser part should try to resolve."""
    out = []
    for key in ("originalUrl", "applyLink", "applyUrl", "externalApplyUrl", "externalUrl", "sourceUrl"):
        value = job.get(key) if isinstance(job, dict) else None
        if isinstance(value, str) and on_jobright(value) and not _embedded_target(value):
            out.append(value)
    return out


def _work_mode(job: dict) -> str:
    mode = _first(job, "workModel", "workMode", "remoteType", "workType", "jobLocationType", "workplaceType")
    if isinstance(mode, list):
        mode = " ".join(str(m) for m in mode)
    mode = str(mode or "")
    if not mode and job.get("isRemote") is True:
        return "remote"
    if _NOT_REMOTE_MODE.search(mode):
        return "hybrid" if re.search("hybrid", mode, re.I) else "on site"
    if _REMOTE_MODE.search(mode):
        return "remote"
    return ""


def normalize(record: dict, now: datetime, *, resolved: str = "") -> dict:
    """One clean listing from a Jobright record (a feed wrapper or a bare job dict)."""
    job = record.get("jobResult") if isinstance(record.get("jobResult"), dict) else record
    company = record.get("companyResult") or job.get("companyResult") or job.get("company") or {}
    if not isinstance(company, dict):
        company = {"companyName": str(company)}
    jid = _job_id(job)
    place = _first(job, "jobLocation", "location", "locations", "city") or ""
    if isinstance(place, list):
        place = "; ".join(str(p) for p in place)
    mode = _work_mode(job)
    place = str(place).strip()
    if mode == "remote" and not re.search(r"remote", place, re.I):
        location = f"Remote, {place}" if place else "Remote"
    elif mode in {"hybrid", "on site"} and not _NOT_REMOTE_MODE.search(place):
        location = f"{place} ({mode})".strip()
    else:
        location = place
    score = None
    for holder in (record, job):
        score = _score(_first(holder, "displayScore", "matchScore", "jobScore", "score", "matchPercent"))
        if score is not None:
            break
    return {
        "jobright_id": jid,
        "jobright_url": f"{BASE}/jobs/info/{jid}" if jid else "",
        "company": str(_first(company, "companyName", "name") or _first(job, "companyName") or "").strip(),
        "role": _text(_first(job, "jobTitle", "title", "jobNlpTitle") or "").strip(),
        "location": location,
        "place": place,
        "work_mode": mode,
        "salary": _salary(job),
        "posted": posted_date(_first(job, "publishTime", "postedDate", "publishDate", "postedAt", "datePosted",
                                     "publishTimeDesc"), now),
        "match_score": score,
        "seniority": str(_first(job, "jobSeniority", "seniority", "experienceLevel", "level") or ""),
        "employment_type": str(_first(job, "employmentType", "jobType", "employment") or ""),
        "company_size": str(_first(company, "companySize", "size") or ""),
        "jd_text": _jd(job),
        "apply_url": apply_url(job, resolved),
        "pending_links": jobright_links(job),
        "data_from": "json",
    }


def _merge(base: dict, extra: dict) -> dict:
    out = dict(base)
    for key, value in extra.items():
        if key == "data_from":
            continue
        if key == "jd_text":
            if len(value or "") > len(out.get("jd_text") or ""):
                out[key] = value
        elif value not in (None, "", []) and out.get(key) in (None, "", []):
            out[key] = value
        elif key == "apply_url" and value:
            out[key] = value  # the job page's link beats the feed's
    return out


def _from_card(card: dict) -> dict:
    """Last resort: a feed card's text. Lines are title, company, location (a guess)."""
    lines = [str(x).strip() for x in card.get("lines") or [] if str(x).strip()]
    jid = card.get("id") or (_JOB_PATH.search(card.get("href") or "") or [None, ""])[1]
    text = " ".join(lines)
    score = re.search(r"(\d{2,3})\s*%", text)
    mode = "remote" if re.search(r"\bremote\b", text, re.I) else ""
    place = next((l for l in lines[2:6] if re.search(r"united states|\bus\b|usa|canada|remote|,\s*[A-Z]{2}\b", l, re.I)), "")
    return {
        "jobright_id": jid or "", "jobright_url": f"{BASE}/jobs/info/{jid}" if jid else "",
        "role": lines[0] if lines else "", "company": lines[1] if len(lines) > 1 else "",
        "location": place if (not mode or "remote" in place.lower()) else f"Remote, {place}".rstrip(", "),
        "place": place, "work_mode": mode, "salary": "", "posted": "", "seniority": "", "employment_type": "",
        "company_size": "", "jd_text": "", "apply_url": "", "pending_links": [],
        "match_score": int(score.group(1)) if score and int(score.group(1)) <= 100 else None,
        "data_from": "card",
    }


def jobs_from_dump(dump: dict, now: datetime) -> list[dict]:
    """Clean listings from the browser dump, one per Jobright id. Feed listings come first in feed
    order, then search listings, newest first. Each carries `source` ("feed" or "search"): a job
    in both counts as feed, and `also_in_search` says so."""
    resolved = dump.get("resolved") or {}
    by_id: dict[str, dict] = {}
    order: list[str] = []

    def add(record: dict, source: str = "feed") -> None:
        jid = _job_id(record.get("jobResult") if isinstance(record.get("jobResult"), dict) else record)
        if not jid:
            return
        row = normalize(record, now, resolved=resolved.get(jid, ""))
        row["source"] = source
        if jid in by_id:
            if source == "search" and by_id[jid]["source"] == "feed":
                by_id[jid]["also_in_search"] = True
            by_id[jid] = _merge(by_id[jid], row)
        else:
            by_id[jid] = row
            order.append(jid)

    for response in dump.get("feed_api") or []:
        for record in find_jobs(response.get("json")):
            add(record)
    for record in find_jobs(dump.get("next_data")):
        add(record)
    # Search results, after the feed so a listing in both is a feed listing. Search cards are
    # the last resort, as for the feed, and never override a JSON record.
    for search in dump.get("searches") or []:
        for response in search.get("api") or []:
            for record in find_jobs(response.get("json")):
                add(record, "search")
        for record in find_jobs(search.get("next_data")):
            add(record, "search")
    card_source = {}
    for search in dump.get("searches") or []:
        for card in search.get("cards") or []:
            card_source.setdefault(_from_card(card)["jobright_id"], "search")
    for card in dump.get("cards") or []:
        card_source[_from_card(card)["jobright_id"]] = "feed"
    for jid, detail in (dump.get("details") or {}).items():
        records = find_jobs(detail.get("page_props")) + find_jobs(json_objects_in(detail.get("flight") or ""))
        for record in records:
            inner = record.get("jobResult") if isinstance(record.get("jobResult"), dict) else record
            if _job_id(inner) == jid:
                add(record, by_id[jid]["source"] if jid in by_id else card_source.get(jid, "feed"))
        if jid in by_id and detail.get("text") and len(by_id[jid].get("jd_text") or "") < 200:
            by_id[jid]["jd_text"] = _text(detail["text"])[:20000]
    for card in dump.get("cards") or []:
        row = _from_card(card)
        jid = row["jobright_id"]
        if jid and jid not in by_id and row["role"]:
            row["source"] = "feed"
            by_id[jid] = row
            order.append(jid)
    for search in dump.get("searches") or []:
        for card in search.get("cards") or []:
            row = _from_card(card)
            jid = row["jobright_id"]
            if jid and row["role"] and jid not in by_id:
                row["source"] = "search"
                by_id[jid] = row
                order.append(jid)
            elif jid in by_id and by_id[jid]["source"] == "feed":
                by_id[jid]["also_in_search"] = True
    for jid in order:  # a link resolved by the browser after the feed was read
        if resolved.get(jid) and not by_id[jid].get("apply_url"):
            by_id[jid]["apply_url"] = clean_apply_url(resolved[jid]) if not on_jobright(resolved[jid]) else ""
    feed = [by_id[j] for j in order if by_id[j]["source"] == "feed"]
    found = [by_id[j] for j in order if by_id[j]["source"] == "search"]
    found.sort(key=lambda j: j.get("posted") or "", reverse=True)  # newest first, undated last
    return feed + found


# --- screening and dedupe -------------------------------------------------------------------


def _norm_role(role: str) -> str:
    role = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", (role or "").lower())
    role = re.sub(r"\bremote\b|\bus\b|\busa\b|\bunited states\b", " ", role)
    return re.sub(r"[^a-z0-9]+", " ", role).strip()


_LEGAL = re.compile(r"[,.]?\s+(?:inc|llc|ltd|limited|corp|corporation|co|gmbh|plc|pbc)\.?\s*$", re.I)


def _company_key(name: str) -> str:
    base = (name or "").lower().split("(")[0].strip()
    return re.sub(r"[^a-z0-9]", "", _LEGAL.sub("", base))


@dataclass
class DossierIndex:
    urls: set
    pairs: set
    applied_companies: set
    open_companies: set
    jobright_ids: set

    @classmethod
    def build(cls, dossiers: list[dict]) -> "DossierIndex":
        from app.job_store import canonical_job_url

        closed = {"skipped", "archived"}
        urls, pairs, applied, open_, ids = set(), set(), set(), set(), set()
        for d in dossiers or []:
            for key in ("job_url", "apply_url"):
                if d.get(key):
                    urls.add(canonical_job_url(d[key]))
                    found = _JOB_PATH.search(d[key]) if on_jobright(d[key]) else None
                    if found:
                        ids.add(found.group(1))
            company = _company_key(d.get("company", ""))
            pairs.add((company, _norm_role(d.get("role", ""))))
            if d.get("status") in {"applied", "interview", "offer"}:
                applied.add(company)
            if d.get("status") not in closed:
                open_.add(company)
        return cls(urls, pairs, applied, open_, ids)


def screen(job: dict, now: datetime, settings: Settings) -> str:
    """Why this listing is not captured, or '' when it passes. Same rules as auto_capture."""
    from app.pipeline.tasks import _AC_NON_US, _AC_NOT_WHERE, _AC_ROLE, _AC_SKIP_ROLE, _AC_WHERE
    from app.ranking import is_blocked_company, is_yc_listing
    from app.regions import classify_location

    company, role, where = job.get("company") or "", job.get("role") or "", job.get("location") or ""
    if not company or not role:
        return "missing company or title"
    if is_blocked_company(company) or _AGGREGATOR.search(company):
        return "staffing firm or reseller"
    if is_yc_listing("", company, job.get("apply_url", "")):
        return "YC set aside"
    if not _AC_ROLE.search(role):
        return "not a software role"
    if _AC_SKIP_ROLE.search(role):
        return "senior, intern or non engineering title"
    if job.get("seniority") and _SENIOR.search(job["seniority"]) and not re.search(r"entry|junior|mid|associate", job["seniority"], re.I):
        return f"seniority: {job['seniority']}"
    if _INTERN.search(job.get("employment_type") or ""):
        return "internship"
    if job.get("work_mode") in {"hybrid", "on site"}:
        return job["work_mode"]
    if _NOT_REMOTE_MODE.search(role):
        return "title says hybrid or on site"
    floor = int(os.environ.get("JM_JOBRIGHT_MIN_MATCH") or 60)
    if job.get("match_score") is not None and job["match_score"] < floor:
        return f"Jobright match under {floor}"
    if not _AC_WHERE.search(where):
        return "not marked remote"
    if _AC_NOT_WHERE.search(f"{where} {role}") or _AC_NON_US.search(f"{where} {role}"):
        return "outside the US"
    tier = classify_location(where, description=job.get("jd_text") or "")
    if tier.tier not in {"A", "A2"}:
        return f"tier {tier.tier} ({tier.region or tier.reason or 'unknown'})"
    if job.get("posted") and settings.max_age_days:
        try:
            age = (now.date() - datetime.strptime(job["posted"], "%Y-%m-%d").date()).days
        except ValueError:
            age = 0
        if age > settings.max_age_days:
            return f"posted {age} days ago"
    return ""


def duplicate(job: dict, index: DossierIndex, taken: set) -> str:
    from app.job_store import canonical_job_url

    company = _company_key(job.get("company", ""))
    if job.get("jobright_id") in index.jobright_ids:
        return "already a dossier (jobright id)"
    for url in (job.get("apply_url"), job.get("jobright_url")):
        if url and canonical_job_url(url) in index.urls:
            return "already a dossier (apply url)"
    if (company, _norm_role(job.get("role", ""))) in index.pairs:
        return "already a dossier (company and role)"
    if company in index.applied_companies:
        return "already applied at this company"
    if company in index.open_companies:
        return "company already tracked"
    if company in taken:
        return "second role at the same company this run"
    return ""


def plan(jobs: list[dict], dossiers: list[dict], now: datetime, settings: Settings, *,
         cap: int, seen_ids: set | None = None) -> list[dict]:
    """A decision per listing: capture, drop (with the reason), or over_cap."""
    index = DossierIndex.build(dossiers)
    seen_ids = seen_ids or set()
    taken: set = set()
    decisions = []
    for job in jobs:
        if job.get("jobright_id") in seen_ids:
            decisions.append({"action": "drop", "reason": "decided in an earlier run", "job": job})
            continue
        reason = screen(job, now, settings) or duplicate(job, index, taken)
        if reason:
            decisions.append({"action": "drop", "reason": reason, "job": job})
            continue
        if cap <= 0:
            decisions.append({"action": "over_cap", "reason": "daily cap reached", "job": job})
            continue
        cap -= 1
        taken.add(_company_key(job["company"]))
        decisions.append({"action": "capture", "reason": "", "job": job})
    return decisions


# Reasons that will not change on the next run, so the job page is not fetched again.
def settled(decision: dict) -> bool:
    return decision["action"] == "capture" or (
        decision["action"] == "drop" and decision["reason"] not in {"decided in an earlier run"}
        and decision["job"].get("data_from") == "json")


def research_body(job: dict, session: str) -> dict:
    """The POST /api/research payload: the employer link is the identity when known."""
    url = job.get("apply_url") or job.get("jobright_url")
    bits = [f"Jobright match {job['match_score']}%" if job.get("match_score") is not None else "",
            f"Jobright page {job['jobright_url']}" if job.get("jobright_url") else "",
            "" if job.get("apply_url") else "employer apply link not resolved yet",
            "found by Jobright search" if job.get("source") == "search" else "",
            f"seniority {job['seniority']}" if job.get("seniority") else "",
            f"company size {job['company_size']}" if job.get("company_size") else "",
            f"staged by jobright_collect ({session})"]
    return {
        "company": job["company"], "role": job["role"], "url": url, "source": SOURCE,
        "location": job.get("location", ""), "salary": job.get("salary", ""), "posted": job.get("posted", ""),
        "jd_text": job.get("jd_text", ""), "notes": ". ".join(b for b in bits if b), "preset": "jobright",
    }


def status_text(state: dict, now: datetime, settings: Settings) -> str:
    ok, why = may_run(state, now, settings)
    lines = ["## Jobright collector", "",
             f"- next run: {'due now' if ok else why}",
             f"- captured today: {state.get('captured_today', 0) if state.get('day') == _local_day(now) else 0}"
             f" of {settings.daily_cap}",
             f"- last run: {state.get('last_run') or 'never'}",
             f"- Jobright ids decided: {len(state.get('seen_ids') or [])}"]
    if state.get("blocked"):
        lines.append(f"- NEEDS HARSH: {state['blocked'].get('reason')} ({state['blocked'].get('detail', '')})")
    if state.get("selector_streak", 0) >= SELECTOR_ALERT_STREAK:
        lines.append(f"- {state['selector_streak']} runs in a row found no jobs: Jobright layout may have changed")
    return "\n".join(lines)
