"""Where a remote role may be held from, and which tier that puts it in.

Policy (AGENTS.md, search policy since 2026-12-07): remote roles only, outside Canada.
Skip hybrid and on site roles everywhere, and skip any role whose hiring location is
only Canada (remote ones included). A remote role open to the US or worldwide stays in
even when Canada is also listed. Country order: US, worldwide, UK, Australia, New
Zealand, any other country, Europe last. Nothing based in India.

    classify_location("US, Canada")      -> tier A,  region us
    classify_location("Worldwide")       -> tier A,  region worldwide
    classify_location("United Kingdom")  -> tier A2, region uk
    classify_location("Germany")         -> tier E,  region europe
    classify_location("Canada")          -> tier drop, reason canada only
    classify_location("Hybrid - Austin") -> tier drop, reason not remote
    classify_location("US, India")       -> tier drop, reason india

A listing without a hiring location stays unknown for research.
Tier A: remote open to the US/worldwide/other AND Canada (or anywhere). Tier A2: remote
limited to the US, UK, Australia, New Zealand or another country outside India and
Europe. Tier E: limited to Europe (EU, EEA, Switzerland and the rest of geographic Europe
outside the UK); kept, but last. India excludes a role even when another region also
matches.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timezone


@dataclass(frozen=True)
class Classification:
    tier: str  # "A", "A2", "E", "unknown" or "drop"
    region: str  # canada, worldwide, unspecified, us, uk, australia, new zealand, other, europe, ""
    reason: str = ""  # why it was dropped; empty when kept
    rank: int = 99  # country order: lower is worked first


# Lower rank is worked first within the same tier (AGENTS.md: US first, then worldwide,
# then UK, Australia, New Zealand, any other country, Europe last).
RANK = {
    "us": 0, "americas": 1, "worldwide": 2,
    "uk": 3, "australia": 4, "new zealand": 5, "other": 6, "europe": 7,
    "unspecified": 8, "canada": 9,
}

_INDIA = re.compile(
    r"\bindia\b|\bbengaluru\b|\bbangalore\b|\bmumbai\b|\bhyderabad\b|\bpune\b|\bdelhi\b|"
    r"\bchennai\b|\bgurgaon\b|\bgurugram\b|\bnoida\b|\bkolkata\b|\bahmedabad\b",
    re.I,
)
# Added to the rank of a hybrid or on site role, so it sorts after every remote role.
IN_PERSON_RANK = 10
_NOT_REMOTE = re.compile(r"\bhybrid\b|\bon.?site\b|\bin.?office\b|\bin.person\b", re.I)
# Flexible remote phrases ("remote or on-site", "onsite or remote", "Remote in the US, or hybrid NY/SF")
# allow working remotely and must NOT be dropped as in-person only.
_FLEXIBLE_REMOTE = re.compile(
    r"\bremote\b[^.;\n]{0,40}\bor\b[^.;\n]{0,20}\b(?:on.?site|hybrid|in.?office|in.person)\b"
    r"|\b(?:on.?site|hybrid|in.?office|in.person)\b[^.;\n]{0,20}\bor\b[^.;\n]{0,20}\bremote\b"
    r"|\bremote\s+(?:ok|optional|available|friendly|eligible)\b"
    r"|\boption(?:al)?\s+to\s+work\s+remote\b",
    re.I,
)


def is_not_remote(text: str | None) -> bool:
    """True when the text mandates hybrid/on-site without offering a remote option."""
    raw = text or ""
    if _FLEXIBLE_REMOTE.search(raw):
        return False
    return bool(_NOT_REMOTE.search(raw))

_CANADA = re.compile(
    r"\bcanada\b|\bcanadian\b|\btoronto\b|\bvancouver\b|\bmontreal\b|\bcalgary\b|\bottawa\b|"
    r"\bedmonton\b|\bmontréal\b|\bquébec\b|\bquebec\b",
    re.I,
)
_AMERICAS = re.compile(r"\bnorth america\b|(?<!latin )(?<!south )(?<!central )\bamericas\b", re.I)
_WORLDWIDE = re.compile(r"\bworld.?wide\b|\banywhere\b|\bglobal(ly)?\b|\bworld\b", re.I)
# Strict: uppercase "US" only, so prose such as "work with us" never reads as the US.
# Also match two-letter US state abbreviations after a comma (excluding CA, which can mean Canada).
_US_CASED = re.compile(
    r"(?<![A-Za-z])US(?![A-Za-z])"
    r"|,\s*(?:AL|AK|AZ|AR|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|DC)\b"
)
_US = re.compile(
    r"\bunited states\b|\busa\b|(?<![a-z])u\.s\.(a\.?)?|"
    r"(?<!north )(?<!latin )(?<!south )(?<!central )\bamerica\b(?!s)|"
    # US states (excluding bare "Georgia" to avoid the country; Georgia cities/codes match below).
    r"\balabama\b|\balaska\b|\barizona\b|\barkansas\b|\bcalifornia\b|\bcolorado\b|\bconnecticut\b|"
    r"\bdelaware\b|\bflorida\b|\bhawaii\b|\bidaho\b|\billinois\b|\bindiana\b|\biowa\b|\bkansas\b|"
    r"\bkentucky\b|\blouisiana\b|\bmaine\b|\bmaryland\b|\bmassachusetts\b|\bmichigan\b|\bminnesota\b|"
    r"\bmississippi\b|\bmissouri\b|\bmontana\b|\bnebraska\b|\bnevada\b|\bnew hampshire\b|"
    r"\bnew jersey\b|\bnew mexico\b|\bnew york\b|\bnorth carolina\b|\bnorth dakota\b|\bohio\b|"
    r"\boklahoma\b|\boregon\b|\bpennsylvania\b|\brhode island\b|\bsouth carolina\b|\bsouth dakota\b|"
    r"\btennessee\b|\btexas\b|\butah\b|\bvermont\b|\bvirginia\b|\bwashington\b|\bwest virginia\b|"
    r"\bwisconsin\b|\bwyoming\b|\bdistrict of columbia\b|"
    # Major US tech hubs and cities.
    r"\bsan francisco\b|\bnyc\b|\bbrooklyn\b|\bmanhattan\b|\blos angeles\b|\bseattle\b|\baustin\b|"
    r"\bboston\b|\bchicago\b|\bmiami\b|\bdenver\b|\batlanta\b|\bdallas\b|\bhouston\b|"
    r"\bphiladelphia\b|\bphoenix\b|\bsan diego\b|\bsan jose\b|\bpalo alto\b|\bmountain view\b|"
    r"\bmenlo park\b|\bsunnyvale\b|\bcupertino\b|\bredwood city\b|\bsanta clara\b|\bbay area\b|"
    r"\bsilicon valley\b|\bsalt lake city\b|\braleigh\b|\bdurham\b|\bcharlotte\b|\bnashville\b|"
    r"\bminneapolis\b|\bdetroit\b|\bpittsburgh\b|\bcolumbus\b|\bindianapolis\b|\bbaltimore\b|"
    r"\bboulder\b|\bscottsdale\b|\birvine\b|\bsanta monica\b|\bculver city\b|\bbellevue\b|"
    r"\bkirkland\b|\bredmond\b|\bstamford\b|\bnew haven\b",
    re.I,
)
_UK = re.compile(
    r"\bunited kingdom\b|\buk\b|\bu\.k\.|\bgreat britain\b|\bbritain\b|\bengland\b|"
    r"\bscotland\b|\bwales\b|\bnorthern ireland\b|\blondon\b",
    re.I,
)
_AUSTRALIA = re.compile(r"\baustralia\b|\baustralian\b|\banz\b|\bsydney\b|\bmelbourne\b", re.I)
_NEW_ZEALAND = re.compile(r"\bnew zealand\b|\bnz\b|\baotearoa\b|\bauckland\b|\bwellington\b", re.I)
_OTHER = re.compile(
    r"\blatam\b|\blatin america\b|\bsouth america\b|\bcentral america\b|\bapac\b|\basia\b|"
    r"\bafrica\b|\bmiddle east\b",
    re.I,
)
# EU 27, EEA (Iceland, Liechtenstein, Norway), Switzerland and the rest of geographic Europe
# outside the UK (Balkans, Ukraine, Moldova, microstates), plus the usual region words and
# big tech cities. The UK is not here: it is Tier A2. "Ireland" only when not
# "Northern Ireland", which is the UK.
_EUROPE = re.compile(
    r"\beurope\b|\beuropean\b|\beu\b|\beea\b|\bemea\b|\bschengen\b|\bcet\b|\bcest\b|"
    r"\baustria\b|\bbelgium\b|\bbulgaria\b|\bcroatia\b|\bcyprus\b|\bczech republic\b|\bczechia\b|"
    r"\bdenmark\b|\bestonia\b|\bfinland\b|\bfrance\b|\bgermany\b|\bdeutschland\b|\bgreece\b|"
    r"\bhungary\b|(?<!northern )\bireland\b|\bitaly\b|\blatvia\b|\blithuania\b|\bluxembourg\b|"
    r"\bmalta\b|\bnetherlands\b|\bholland\b|\bpoland\b|\bportugal\b|\bromania\b|\bslovakia\b|"
    r"\bslovenia\b|\bspain\b|\bsweden\b|\biceland\b|\bliechtenstein\b|\bnorway\b|"
    r"\bswitzerland\b|\bberlin\b|\bmunich\b|\bparis\b|\bamsterdam\b|\bmadrid\b|\bbarcelona\b|"
    r"\blisbon\b|\bdublin\b|\bwarsaw\b|\bstockholm\b|\bcopenhagen\b|\bzurich\b|\bvienna\b|"
    r"\bprague\b|\balbania\b|\bandorra\b|\bbelarus\b|\bbosnia\b|\bherzegovina\b|\bkosovo\b|"
    r"\bmoldova\b|\bmonaco\b|\bmontenegro\b|\bmacedonia\b|\bsan marino\b|\bserbia\b|"
    r"\bukraine\b|\bvatican\b|\bbelgrade\b|\bkyiv\b|\bkiev\b|\bsarajevo\b|\btirana\b|"
    r"\bskopje\b|\bchisinau\b|\bpodgorica\b|\blviv\b|\bnovi sad\b",
    re.I,
)
# Words that carry no place, so "Remote" or "Remote - " alone reads as unspecified.
_FILLER = re.compile(
    r"\bunspecified\b|\bunknown\b|\bremote\b|\bonly\b|\bbased\b|\bfully\b|\bfirst\b|\bjob\b|\btime ?zones?\b|[^a-z]+", re.I
)


# Where the company itself is based, read from the job description: "headquartered in X",
# "HQ is in X", "based in X", "X-based". Only the first place in the phrase counts.
_BASE_IN = re.compile(
    r"\b(?:headquartered|headquarters|hq|based|located)\s+(?:(?:is|are)\s+)?(?:in|out of)\s+"
    r"(?:the\s+)?(?P<place>[^.,;:\n()]{1,60})",
    re.I,
)
_OTHER_SUBJECT = re.compile(
    r"\b(?:customers?|clients?|merchants?|partners?|users?|suppliers?)\s+"
    r"(?:(?:who|that|which)\s+)?(?:(?:are|is)\s+)?$", re.I,
)
# "X-based" counts only when it describes the company: followed (after at most two words,
# such as "AI" or "software") by a company noun, or ending the clause. "India based
# customers" or "Berlin-based partners" says nothing about where the company is.
_PLACE_BASED = re.compile(
    r"\b(?P<place>[a-z]+(?: [a-z]+)?)[ -]based\b"
    r"(?=(?:\s+[\w-]+){0,2}?\s+(?:company|companies|startup|start-up|scale-?up|team|studio|firm|"
    r"agency|business|organi[sz]ation|consultancy|fintech|saas|employer|lab|group|venture|"
    r"enterprise|corporation|platform|product company)\b|\s*(?:[.,;:!)]|$))",
    re.I,
)


def company_base(description: str | None) -> str:
    """'india' or 'europe' when the description says the company is based there, else ''."""
    description = description or ""
    base = ""
    for pattern in (_BASE_IN, _PLACE_BASED):
        for match in pattern.finditer(description):
            if pattern is _BASE_IN and _OTHER_SUBJECT.search(description[:match.start()]):
                continue
            place = re.split(r"\s+(?:and|or|with|but)\s+", match.group("place"), maxsplit=1)[0]
            if is_india(place):
                return "india"
            if _EUROPE.search(place) and not _UK.search(place):
                base = "europe"
    return base


def is_india(text: str | None) -> bool:
    """True when the text names India or a major Indian city. 'Indiana' is not India."""
    return bool(_INDIA.search(text or ""))


def _drop(reason: str) -> Classification:
    return Classification("drop", "", reason, RANK.get("drop", 99))


def _kept(tier: str, region: str) -> Classification:
    return Classification(tier, region, "", RANK[region])


def classify_location(location: str, remote_scope: str = "", *, description: str = "") -> Classification:
    """Tier a remote listing from its location text and optional remote scope.

    `description` (the job description) is read only for where the company is based: an
    India based company is dropped, a European company drops to Tier E.
    """
    # An India location or explicit hybrid/on site mode remains an exclusion even
    # when another field lists a broader hiring scope.
    raw_location = _EXCLUDED.sub(" ", _SCHEDULE.sub(" ", location or ""))
    if is_india(raw_location):
        return _drop("india")
    if is_not_remote(f"{raw_location} {remote_scope or ''}"):
        # Remote roles only since 2026-12-07: skip hybrid and on site roles everywhere.
        return _drop("not remote")
    where = _classify_place(location, remote_scope)
    if where.tier == "drop":
        return where
    base = company_base(description)
    if base == "india":
        return _drop("india")
    if base == "europe":
        return Classification("E", "europe", rank=where.rank)
    return where


# "excluding Canada", "except India", "not open to Canada": the places named up to the next
# comma or full stop are carved out, never read as where the role may be held from.
_EXCLUDED = re.compile(
    r"\b(?:exclud(?:e|es|ed|ing)|except(?:\s+for)?|not\s+(?:open\s+to|available\s+(?:in|to)|in))\s+"
    r"(?P<places>[^.,;()]*)",
    re.I,
)
# A work authorization clause ties "worldwide" to whichever country it names.
_WORK_AUTH = re.compile(
    r"work authori[sz]ation|work permit|right to work|authori[sz]ed to work|eligible to work", re.I
)


# Scheduling clauses describe the hours a hire works, independent of residency.
_SCHEDULE = re.compile(
    r"\b(?:US|U\.S\.|UK|Canadian|Canada|North American?|European|Europe|Australian|India|Indian|"
    r"Pacific|Eastern|Central|Mountain|London|Sydney|New York|Tokyo)"
    r"\s+(?:(?:Eastern|Pacific|Central|Mountain)\s+)?(?:(?:business|working|office|core|local)\s+)?(?:hours|time(?:[ -]?zones?)?)\b"
    r"|\b(?:UTC|GMT|CET|CEST|PST|PDT|EST|EDT|PT|ET)\b(?:\s*(?:\+/-|[+-])\s*\d+(?::\d+)?)?",
    re.I,
)
_SCOPE_FILLER = re.compile(r"\b(?:must|be|able|to|work|available|during|overlap|with|some|required|hours?|business|working|core|time|zones?)\b", re.I)


def _without_schedule(value: str) -> str:
    if not _SCHEDULE.search(value):
        return value
    rest = _SCHEDULE.sub(" ", value)
    return rest if _FILLER.sub("", _SCOPE_FILLER.sub(" ", rest)) else ""


def _classify_place(location: str, remote_scope: str) -> Classification:
    # An explicit hiring scope is stronger evidence than an office or board location.
    scope = _without_schedule((remote_scope or "").strip())
    text = scope if scope and _FILLER.sub("", scope) else _without_schedule(location or "")
    excluded = " ".join(match.group("places") for match in _EXCLUDED.finditer(text))
    text = _EXCLUDED.sub(" ", text)
    no_canada = bool(_CANADA.search(excluded) or _AMERICAS.search(excluded))
    if is_india(text):
        return _drop("india")
    # Hybrid and on site wording is judged by classify_location, which knows the place.
    text = _NOT_REMOTE.sub(" ", text)
    # Broad region and marketing terms can accompany a narrower residence requirement.
    # Retain the full country list in e.g. "Canada and US residents only".
    if re.search(r"\b(?:US|USA|UK|Canada|Australia|New Zealand|United States|United Kingdom)"
                 r"\s+(?:residents?\s+)?only\b", text, re.I):
        text = _AMERICAS.sub(" ", _WORLDWIDE.sub(" ", text))
    has_canada = bool(_CANADA.search(text)) and not no_canada
    has_americas = bool(_AMERICAS.search(text)) and not no_canada
    limited_anywhere = re.search(r"\banywhere (?:in|within)\b(?! (?:the )?world\b)", text, re.I)
    worldwide = bool(_WORLDWIDE.search(text)) and not limited_anywhere
    open_worldwide = worldwide and not no_canada and not _WORK_AUTH.search(text)
    if _US_CASED.search(text) or _US.search(text):
        return _kept("A" if (has_canada or open_worldwide) else "A2", "us")
    if has_americas:
        return _kept("A", "americas")
    if open_worldwide:
        return _kept("A", "worldwide")
    if _UK.search(text):
        return _kept("A" if has_canada else "A2", "uk")
    if _AUSTRALIA.search(text):
        return _kept("A" if has_canada else "A2", "australia")
    if _NEW_ZEALAND.search(text):
        return _kept("A" if has_canada else "A2", "new zealand")
    if _OTHER.search(text):
        return _kept("A" if has_canada else "A2", "other")
    if _EUROPE.search(text):
        return _kept("A" if has_canada else "E", "europe")
    if has_canada:
        # Canada-only hiring location is skipped under the 2026-12-07 search policy.
        return _drop("canada only")
    if no_canada:
        # Open elsewhere but Canada is carved out: never Tier A.
        return _kept("A2", "other")
    if worldwide:
        return _kept("unknown", "unspecified")
    if not _FILLER.sub("", text):
        return _kept("unknown", "unspecified")
    # A place we do not list (Brazil, Philippines, a city): another non India country.
    return _kept("A2", "other")


def open_to_canada(location: str, remote_scope: str = "") -> bool | None:
    """True when the place itself lets someone living in Canada take the role (Tier A by
    place alone, or Canada-only; the company base does not change this fact)."""
    where = _classify_place(location, remote_scope)
    if where.tier == "unknown":
        return None
    return where.tier == "A" or where.reason == "canada only"


def tag_item(item: dict) -> Classification:
    """Set `tier`, `region` and `open_to_canada` on a research item from its `location`,
    `remote_scope` and `jd_text`. Returns the classification; tier "drop" means do not stage."""
    location, scope = item.get("location") or "", item.get("remote_scope") or ""
    where = classify_location(location, scope, description=item.get("jd_text") or "")
    item["tier"], item["region"] = where.tier, where.region
    item["open_to_canada"] = open_to_canada(location, scope)
    return where


_REVIEWED_TIER = re.compile(r"^\s*tier\s+(a2|a|b|e)\b", re.I)


def reviewed_tier(*fields: str | None) -> str:
    """The work tier assigned at the start of a research brief or next action."""
    for field in fields:
        match = _REVIEWED_TIER.match(field or "")
        if match:
            return match.group(1).upper()
    return ""


def work_priority_tier(tier: str, fit: int | None, work_mode: str, posted: str,
                       today: date | None = None) -> str:
    """Apply the fresh European role exception when the queue is read, as of `today`."""
    if tier != "E" or (fit or 0) < 8 or (work_mode or "").strip().lower() not in {
        "remote", "fully remote", "remote solely", "remote only",
    }:
        return tier
    try:
        age = (today or datetime.now(timezone.utc).date()) - date.fromisoformat((posted or "")[:10])
    except ValueError:
        return tier
    return "A2" if 0 <= age.days <= 14 else tier

_TIER_ORDER = {"A": 0, "A2": 1, "B": 2, "E": 3, "unknown": 4, "drop": 5}
_LOCATION_LABELS = {
    "canada": "Hires in Canada", "americas": "Hiring region includes Canada",
    "worldwide": "Hires worldwide", "us": "Hires in the US", "uk": "Hires in the UK",
    "australia": "Hires in Australia", "new zealand": "Hires in New Zealand",
    "europe": "Hires in Europe", "other": "Other hiring region",
    "unspecified": "Hiring location unconfirmed",
}


@dataclass(frozen=True)
class HiringPriority:
    tier_rank: int
    location_rank: int
    label: str

    @property
    def order(self) -> tuple[int, int]:
        return self.tier_rank, self.location_rank


def hiring_priority(job: dict, assigned: str = "") -> HiringPriority:
    discovery = job.get("discovery_region") or {}
    scope = discovery.get("remote_scope") or job.get("remote_scope") or ""
    location = job.get("location") or ""
    # An office or HQ says where the employer sits, not where it hires. Kept for dossiers captured
    # from Fantastic Jobs (integration removed): their `location` is the office list.
    if "fantastic jobs" in (job.get("source") or "").lower() or re.search(
        r"\b(?:office|headquarters|HQ)\b", location, re.I
    ):
        location = ""
    place = _classify_place(location, scope)
    tier = assigned or job.get("reviewed_tier") or reviewed_tier(job.get("next_action"))
    if not tier:
        legacy = re.findall(r"\bTier (A2|A|B|E)\b", job.get("notes") or "")
        tier = discovery.get("tier") or job.get("tier") or (legacy[-1] if legacy else place.tier)
    tier = work_priority_tier(tier, job.get("fit_score"), job.get("work_mode") or "",
                              discovery.get("posted") or job.get("posted") or "")
    return HiringPriority(_TIER_ORDER.get(tier, 4), place.rank,
                          _LOCATION_LABELS.get(place.region, "Outside search policy"))
