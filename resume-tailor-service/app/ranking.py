"""Hybrid filtering, ranking, and effort tiering for job dossiers.

Three pure deterministic layers (zero LLM calls):

1. Hard filter ("what not to rank"):
   - Blocked companies: Canonical, micro1 (AGENTS.md 2026-12-07).
   - Seniority: SENIOR_TITLE (senior, sr, staff, principal, lead, manager, director, etc.).
   - Work mode: hybrid or on-site anywhere (remote only since 2026-12-07).
   - Region: India (location or HQ), Canada-only remote.
   - YC / Work at a Startup (rule 9): entry level only (0-2 years, no founding/founder
     titles), remote anywhere or open to Canada (US-only remote skipped at YC).

2. Hybrid ranking ("what to select"):
   Hard tier buckets worked in strict order, with a weighted 0-100 priority score inside
   each bucket:
   - Bucket 0: Tier A (remote open to US/worldwide/other + Canada, non-YC)
   - Bucket 1: Tier A2 (US/UK/AU/NZ/other remote, or fresh fit 8+ Europe <= 14d, non-YC)
   - Bucket 2: Tier E (Europe remote or European company, non-YC)
   - Bucket 3: Unknown (hiring location unconfirmed, kept for review)
   - Bucket 4: YC (eligible entry-level YC roles, worked last per rule 9)

   Weighted score inside each bucket (0-100):
   - fit_score : 0-50 pts  (fit / 10 * 50; unscored = 25)
   - location  : 0-20 pts  (US 20, Americas 18, Worldwide 16, UK 13, AU 11, NZ 9, Other 7, Europe 4, Unspecified 5)
   - startup   : 0-15 pts  (small startup 15, big company 0)
   - freshness : 0-15 pts  (<=3d: 15, <=7d: 12, <=14d: 8, <=21d: 4, >21d: 0; unknown: 6)

3. Effort allocation ("effort for each"):
   - "drop"       : fails hard filter (cost 0, never ranked or sent to LLM).
   - "park"       : passes hard filter, fit below floor (<6, or <7 for Tier A2).
   - "unscored"   : passes hard filter, fit not scored yet.
   - "light"      : fast apply (kit + form_fields + answers + brief; skips company_pages,
                    company_context, people, review, repair).
   - "standard"   : full packet without people mining.
   - "high_touch" : full packet + people mining + outreach eligible.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any

from app.regions import classify_location, is_not_remote, open_to_canada, work_priority_tier
from app.titles import SENIOR_TITLE

# Bump whenever hard-filter policy changes so skipped dossiers can be re-evaluated.
POLICY_VERSION = "2026-12-08"

# Companies explicitly excluded by Harsh (AGENTS.md 2026-12-07) plus AI-trainer/rater spam.
BLOCKED_COMPANIES = frozenset({
    "the brixton group", "brixton group",  # IT staffing (2026-12-30)
    "canonical", "micro1",
    "welo global", "dataannotation", "data annotation", "outlier", "outlier ai",
    "alignerr", "remotasks",
    # Staffing firms and job aggregators that repost other companies' roles (2026-12-22).
    "ampcus", "strategic employment partners", "pro integrate", "alois", "synthires",
    "crossing hurdles", "remote hunter", "taskverse", "talentally", "sotalent", "jobgether",
    "talenthop", "joinrs", "torentify", "raas infotek",
    "mayflower recruitment", "huxley", "client server", "pinnacle group", "idr", "idr, inc.", "shrinq consulting group", "shrinq consulting group inc", "remote hunter",
})

# Employers counted as big companies (1,000+ staff; worked at lower priority after small startups).
BIG_NAMES = frozenset({
    # Large employers that reached the ready list on 2026-12-30.
    "optum", "unitedhealth", "unitedhealth group", "venmo", "highmark health", "iheartmedia",
    "bnsf railway", "cencora", "zayo group", "gainwell technologies", "insperity", "bae systems",
    "lumen technologies", "shi international", "sophos", "surescripts", "skydance", "relativity",
    "security benefit", "jeppesen foreflight", "jeppesen", "hagerty", "milliman", "hunter industries",
    "vercel", "huntington national bank", "truist", "the home depot", "elevenlabs",
    "motorola solutions", "motorola", "audible", "jpmorganchase", "jpmorgan chase", "future plc",
    "languageline solutions", "wiley", "john wiley & sons",
    "google", "alphabet", "amazon", "aws", "microsoft", "meta", "apple", "netflix", "oracle",
    "ibm", "salesforce", "adobe", "intel", "nvidia", "cisco", "sap", "dell", "vmware", "uber",
    "lyft", "airbnb", "stripe", "shopify", "paypal", "ebay", "linkedin", "tesla", "spotify",
    "accenture", "deloitte", "pwc", "kpmg", "ey", "capgemini", "infosys", "tcs", "wipro",
    "cognizant", "rbc", "td", "bmo", "scotiabank", "cibc", "jpmorgan", "goldman sachs",
    "morgan stanley", "citi", "wells fargo", "bank of america", "openai", "anthropic",
    "databricks", "snowflake", "atlassian", "workday", "servicenow", "intuit", "walmart",
    # Mid-large employers (1,000+ staff) verified in backlog audit.
    "mercury", "upstart", "samsara", "csc generation", "regrello",
    "palantir", "doordash", "instacart", "coinbase", "robinhood", "plaid", "affirm", "klarna",
    "brex", "rippling", "gusto", "deel", "figma", "canva", "notion", "datadog", "cloudflare",
    "mongodb", "elastic", "confluent", "hashicorp", "twilio", "okta", "crowdstrike",
    "palo alto networks", "zscaler", "fortinet", "hubspot", "zendesk", "dropbox", "box",
    "docusign", "zoom", "slack", "pinterest", "snap", "reddit", "discord", "roblox",
    "epic games", "unity", "electronic arts", "activision", "blizzard", "hp", "hpe", "lenovo",
    "sony", "samsung", "siemens", "bosch", "honeywell", "lockheed", "northrop", "raytheon",
    "boeing", "ford", "general motors", "rivian", "waymo", "cruise", "toast", "square",
    "block", "chime", "sofi", "nubank", "revolut", "wise", "adyen", "marqeta", "ramp",
    "carta", "airtable", "asana", "monday", "gitlab", "github", "scale ai", "anduril",
    "spacex", "citadel", "two sigma", "jane street", "hudson river trading", "jump trading",
    "bloomberg", "expedia", "booking", "tripadvisor", "zillow", "redfin", "opendoor",
    "chewy", "wayfair", "etsy", "target", "costco", "home depot", "nike", "disney",
    "comcast", "verizon", "at&t", "t-mobile",
})

# ycombinator.com/companies is a YC company page; news.ycombinator.com (Hacker News) is not YC.
_YC = re.compile(r"\b(?:yc\s?[a-z]?\d{0,2}|y combinator|work at a startup|workatastartup)\b|ycombinator\.com/companies", re.I)
_FOUNDING = re.compile(r"\b(?:founding|co-?founder|founder)\b", re.I)
_PARENS = re.compile(r"\(([^)]{2,40})\)")
_HEADCOUNT = re.compile(
    r"\b(\d{1,3}(?:,\d{3})+|\d{4,})\s*\+?\s*(?:employees?|staff|people|team members|engineers)\b",
    re.I,
)
_SMALL_HEADCOUNT = re.compile(r"\b(\d{1,3})\s*(?:employees?|staff)\b", re.I)
_CITIZENSHIP_CLEARANCE = re.compile(
    r"\b(?:u\.?s\.?\s+)?citizens?\s+only\b"
    r"|\b(?:must|required\s+to)\s+be\s+(?:a\s+)?u\.?s\.?\s+citizen\b"
    r"|\bu\.?s\.?\s+citizenship\s+(?:is\s+)?required\b"
    r"|\bu\.?s\.?\s+citizens?\s+or\s+(?:lawful\s+)?(?:permanent\s+residents?|green\s+card)\b"
    r"|\bgreen\s+card\s+holders?\s+only\b"
    r"|\b(?:(?:active|current)\s+|must\s+(?:hold|have|possess|obtain|be\s+eligible\s+for)\s+(?:an?\s+)?(?:active\s+)?)"
    r"(?:secret|top\s+secret|ts/sci|dod|federal|security)\s+clearance\b"
    r"|\bsecurity\s+clearance\s+(?:is\s+)?required\b"
    r"|\bitar\b[^.\n]{0,60}\b(?:u\.?s\.?\s+person|citizen|required|compliance|restricted|export)\b"
    r"|\b(?:u\.?s\.?\s+person|export\s+control(?:led)?)\b[^.\n]{0,60}\bitar\b",
    re.I,
)
_YEARS_RANGE = re.compile(
    r"\b(\d{1,2})\s*(?:-|to|–)\s*(\d{1,2})\s*\+?\s*(?:years?|yrs?)\s+(?:of\s+)?"
    r"(?:relevant|professional|industry|hands-on|software|engineering|backend|frontend|full.?stack|production|working|work|experience)",
    re.I,
)
_YEARS_MIN = re.compile(
    r"(?:at\s+least|minimum(?:\s+of)?|requires?)\s+(\d{1,2})\s*\+?\s*(?:years?|yrs?)\b"
    r"|\b(\d{1,2})\s*\+\s*(?:years?|yrs?)\s+(?:of\s+)?"
    r"(?:relevant|professional|industry|hands-on|software|engineering|backend|frontend|full.?stack|production|working|work|experience)",
    re.I,
)
HARD_DROP_MIN_YEARS = 5

# Hard tier bucket order: lower is worked first.
BUCKET_ORDER = {"A": 0, "A2": 1, "B": 2, "E": 2, "unknown": 3, "yc": 4}
BUCKET_LABELS = {
    0: "Tier A (US/worldwide + Canada)",
    1: "Tier A2 (US/UK/AU/NZ/other)",
    2: "Tier E (Europe)",
    3: "Unknown location",
    4: "YC (entry level, worked last)",
}

# Location preference points (0-20) within a bucket.
LOCATION_POINTS = {
    "us": 20,
    "americas": 18,
    "worldwide": 16,
    "uk": 13,
    "australia": 11,
    "new zealand": 9,
    "other": 7,
    "unspecified": 5,
    "europe": 4,
    "canada": 0,
}

FIT_FLOOR = 6
TIER_A2_FIT_FLOOR = 7
YC_MAX_YEARS = 2

# Effort tiers in ascending order of work performed.
EFFORT_TIERS = ("drop", "park", "unscored", "light", "standard", "high_touch")


@dataclass(frozen=True)
class RankResult:
    bucket: int
    bucket_label: str
    score: int  # 0-100 weighted priority score inside the bucket
    breakdown: dict[str, int]
    effort: str  # drop, park, unscored, light, standard, high_touch
    effort_reason: str
    drop_reason: str = ""

    @property
    def sort_key(self) -> tuple[int, int]:
        """Tuple for ascending sort: lower bucket first, higher score first."""
        return (self.bucket, -self.score)


def _get(obj: Any, key: str, default: Any = "") -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _company_norm(company: str) -> str:
    return re.sub(r"\s+", " ", (company or "").strip().lower())


def is_blocked_company(company: str) -> bool:
    name = _company_norm(company)
    if not name:
        return False
    # Any "... Staffing ..." name is a staffing firm reposting someone else's role
    # (4 Staffing Corp, 2026-12-30), the same rule the LinkedIn sweep applies.
    return (name in BLOCKED_COMPANIES or any(name.startswith(f"{b} ") for b in BLOCKED_COMPANIES)
            or bool(re.search(r"\bstaffing\b", name)))


def is_big_company(company: str, priority: str = "", context: str = "") -> bool:
    name = _company_norm(company)
    named = name in BIG_NAMES or any(name.startswith(f"{n} ") for n in BIG_NAMES)
    if not named:
        for match in _PARENS.finditer(name):
            inner = match.group(1).strip()
            if inner in BIG_NAMES or any(inner.startswith(f"{n} ") for n in BIG_NAMES):
                named = True
                break
    if named:
        return True
    if context:
        if any(int(match.group(1).replace(",", "")) >= 1000 for match in _HEADCOUNT.finditer(context)):
            return True
        if _SMALL_HEADCOUNT.search(context):
            return False
    return (priority or "").lower() == "low"


def has_citizenship_or_clearance_gate(jd_text: str) -> bool:
    """True when the JD explicitly mandates US citizenship, green card only, clearance, or ITAR."""
    return bool(_CITIZENSHIP_CLEARANCE.search(jd_text or ""))


def extract_min_years(jd_text: str) -> int | None:
    """Extract the highest stated *minimum* years of experience from a JD (ranges use the lower bound)."""
    text = jd_text or ""
    found: list[int] = []
    for match in _YEARS_RANGE.finditer(text):
        low = int(match.group(1))
        if low <= 15:
            found.append(low)
    rest = _YEARS_RANGE.sub(" ", text)
    for match in _YEARS_MIN.finditer(rest):
        val = int(match.group(1) or match.group(2))
        if val <= 15:
            found.append(val)
    return max(found) if found else None


def is_yc_listing(source: str = "", company: str = "", url: str = "") -> bool:
    return bool(_YC.search(f"{source} {company} {url}"))


def hard_filter(
    *,
    company: str = "",
    role: str = "",
    location: str = "",
    remote_scope: str = "",
    work_mode: str = "",
    source: str = "",
    url: str = "",
    jd_text: str = "",
    years_required: int | None = None,
) -> str:
    """Return a drop reason code if the listing must not be ranked, else ''."""
    if is_blocked_company(company):
        return "blocked_company"
    if SENIOR_TITLE.search(role or ""):
        return "senior_title"
    if is_not_remote(work_mode or ""):
        return "not_remote"

    where = classify_location(location or "", remote_scope or "", description=jd_text or "")
    if where.tier == "drop":
        return where.reason.replace(" ", "_")

    if has_citizenship_or_clearance_gate(jd_text):
        return "citizenship_clearance"

    min_years = years_required if years_required is not None else extract_min_years(jd_text)

    if is_yc_listing(source, company, url):
        if _FOUNDING.search(role or ""):
            return "yc_level_out"
        if min_years is not None and min_years > YC_MAX_YEARS:
            return "yc_level_out"
        # Rule 9: YC must be remote anywhere or open to Canada; US-only remote is a skip.
        can_canada = open_to_canada(location or "", remote_scope or "")
        if can_canada is False:
            return "yc_us_only"

    if min_years is not None and min_years >= HARD_DROP_MIN_YEARS:
        return "too_much_experience"

    return ""


def freshness_points(posted: date | None, today: date) -> int:
    """0-15 points based on posting age."""
    if posted is None:
        return 6
    age = (today - posted).days
    if age <= 3:
        return 15
    if age <= 7:
        return 12
    if age <= 14:
        return 8
    if age <= 21:
        return 4
    return 0


def effort_for(
    *,
    fit: int | None,
    tier: str,
    big_company: bool = False,
    yc: bool = False,
    drop_reason: str = "",
) -> tuple[str, str]:
    """Map a job's attributes to one of the effort tiers and a plain reason."""
    if drop_reason:
        return "drop", f"filtered out ({drop_reason})"
    if fit is None:
        return "unscored", "needs fit score"

    floor = TIER_A2_FIT_FLOOR if tier == "A2" else FIT_FLOOR
    if fit < floor:
        return "park", f"fit {fit}/10 below {tier} floor ({floor})"

    if fit >= 9:
        return "high_touch", f"top fit ({fit}/10)"
    if fit >= 8 and not big_company and tier != "E":
        label = "YC startup" if yc else "small startup"
        return "high_touch", f"fit {fit}/10 at {label}"
    if fit >= 8 and big_company:
        return "standard", f"fit {fit}/10 at big company"
    if tier == "E":
        return "light", f"Tier E (Europe) with fit {fit}/10"
    if big_company:
        return "light", f"big company with fit {fit}/10"
    if tier == "A2" and fit == TIER_A2_FIT_FLOOR:
        return "light", f"Tier A2 floor fit ({fit}/10)"
    if fit == FIT_FLOOR:
        return "light", f"borderline fit ({fit}/10)"
    return "standard", f"fit {fit}/10 solid match"


def _parse_date(raw: str) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def rank_job(
    job: Any,
    *,
    tier: str = "",
    fit: int | None = None,
    years_required: int | None = None,
    today: date | None = None,
    apply_hard_filter: bool = True,
) -> RankResult:
    """Compute the hard bucket, 0-100 weighted priority score, and effort tier for a job."""
    today = today or datetime.now(timezone.utc).date()
    company = _get(job, "company", "") or ""
    role = _get(job, "role", "") or ""
    location = _get(job, "location", "") or ""
    work_mode = _get(job, "work_mode", "") or ""
    source = _get(job, "source", "") or ""
    url = _get(job, "job_url", "") or ""
    jd_text = _get(job, "jd_text", "") or ""
    priority = _get(job, "priority", "") or ""
    discovery = _get(job, "discovery_region", None)
    remote_scope = (
        (_get(discovery, "remote_scope", "") if discovery else "")
        or _get(job, "remote_scope", "")
        or ""
    )
    posted_raw = (
        (_get(discovery, "posted", "") if discovery else "")
        or _get(job, "posted", "")
        or _get(job, "created_at", "")
        or ""
    )
    posted = _parse_date(posted_raw)
    score_val = fit if fit is not None else _get(job, "fit_score", None)

    drop_reason = ""
    if apply_hard_filter:
        drop_reason = hard_filter(
            company=company, role=role, location=location, remote_scope=remote_scope,
            work_mode=work_mode, source=source, url=url, jd_text=jd_text,
            years_required=years_required,
        )

    where = classify_location(location, remote_scope, description=jd_text)
    effective_tier = tier or _get(job, "reviewed_tier", "") or (
        _get(discovery, "tier", "") if discovery else ""
    ) or _get(job, "tier", "") or where.tier
    if effective_tier == "drop":
        effective_tier = "unknown"
    effective_tier = work_priority_tier(effective_tier, score_val, work_mode, posted_raw, today)

    yc = is_yc_listing(source, company, url)
    context_text = f"{_get(job, 'company_context', '') or ''} {_get(job, 'notes', '') or ''}"
    big = is_big_company(company, priority, context_text)

    bucket = BUCKET_ORDER["yc"] if yc else BUCKET_ORDER.get(effective_tier, 3)
    fit_pts = round((score_val / 10) * 50) if isinstance(score_val, int) else 25
    loc_pts = LOCATION_POINTS.get(where.region, 5)
    startup_pts = 0 if big else 15
    fresh_pts = freshness_points(posted, today)
    total = fit_pts + loc_pts + startup_pts + fresh_pts
    breakdown = {
        "fit": fit_pts,
        "location": loc_pts,
        "startup": startup_pts,
        "freshness": fresh_pts,
    }

    effort, effort_reason = effort_for(
        fit=score_val if isinstance(score_val, int) else None,
        tier=effective_tier,
        big_company=big,
        yc=yc,
        drop_reason=drop_reason,
    )
    return RankResult(
        bucket=bucket,
        bucket_label=BUCKET_LABELS.get(bucket, "Unknown"),
        score=total,
        breakdown=breakdown,
        effort=effort,
        effort_reason=effort_reason,
        drop_reason=drop_reason,
    )
