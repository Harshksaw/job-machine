"""Standing answers: form questions Harsh has already ruled on, answered without a model.

    resolve(job, question, options=(), kind="text", required=None) -> Standing | None

None means no standing rule covers the question, so it goes on to the model or to Harsh.
A Standing with blank=True means the rule says leave the field empty. Sponsorship is always
No, "how did you hear" is the careers page else LinkedIn, consent boxes are ticked, salary
follows the band or the size of the company, and the start date is two weeks out.

Every personal value is read at runtime from the gitignored `docs/PERSONAL-ANSWERS.md`
(the "Standing rules" block for numbers, the form field index for links), never from this
file, because the repo is public. A missing number means that rule stays silent.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from app.models import JobWorkspace
from app.ranking import is_big_company

ANSWERS_PATH = Path(__file__).resolve().parents[2] / "docs" / "PERSONAL-ANSWERS.md"
RULES_HEADING = "## Standing rules"
START_LEAD_DAYS = 14


@dataclass(frozen=True)
class Standing:
    answer: str = ""
    blank: bool = False
    note: str = ""


_SPONSOR = re.compile(r"\bsponsor\w*|\brequire\b.{0,40}\b(work )?(authori[sz]ation|permit)\b", re.I)
_AUTH = re.compile(r"\b(legally |currently )?(authori[sz]ed|eligible|permitted|allowed) to work\b|\bright to work\b", re.I)
_HEAR = re.compile(r"\b(how|where) did you (hear|find|learn|discover)\b|\bhear(d)? about (us|this|the|our)\b", re.I)
_CONSENT = re.compile(r"\b(i )?(agree|consent|acknowledge)\b|\bprivacy (policy|notice)\b", re.I)
# A consent box that is really a statement about a fact: those stay with Harsh.
_DECLARATION = re.compile(
    r"non.?compet|restriction|employment agreement|relative|family member|worked (for|at)|"
    r"personally know|criminal|convict|conflict of interest|currently employed|"
    r"background check|security clearance", re.I)
_SALARY = re.compile(r"\bsalary|\bcompensation\b|pay expectation|expected pay|desired pay", re.I)
_HOURLY = re.compile(r"hourly|per hour|/\s*hr|an hour|\bhr\b", re.I)
_START = re.compile(r"start date|earliest start|date available|when can you start|available to start|how soon|desired start|your availability", re.I)
_WEEKS = re.compile(r"how soon|weeks|how long|how many days", re.I)
_OPTIONAL = re.compile(r"\(optional\)|\boptional\b", re.I)
_REQUIRED = re.compile(r"\[required\]|\(required\)|\brequired\b|\*", re.I)
_GITHUB = re.compile(r"\bgit ?hub\b", re.I)
_LINKEDIN = re.compile(r"\blinked ?in\b", re.I)
_SITE = re.compile(r"\b(personal )?(website|portfolio|site)\b", re.I)
_MAX_LINK_WORDS = 6


def _read(path: Path | None) -> str:
    try:
        return (path or ANSWERS_PATH).read_text()
    except OSError:
        return ""


def _rules(text: str) -> dict[str, str]:
    """`key: value` lines of the fenced block under the Standing rules heading."""
    start = text.find(RULES_HEADING)
    if start < 0:
        return {}
    section = text[start + len(RULES_HEADING):].split("\n## ", 1)[0]
    fence = re.search(r"```\n(.*?)```", section, re.S)
    rows = (fence.group(1) if fence else "").splitlines()
    return {k.strip(): v.strip() for k, _, v in (row.partition(":") for row in rows if ":" in row)}


def _table(text: str) -> dict[str, str]:
    """Rows of the form field index: lower cased label to answer."""
    rows: dict[str, str] = {}
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.lstrip().startswith("|") and len(cells) >= 2 and cells[0] and not set(cells[0]) <= {"-", " "}:
            rows.setdefault(cells[0].lower(), cells[1])
    return rows


def _number(rules: dict[str, str], key: str) -> float | None:
    try:
        return float(rules[key])
    except (KeyError, ValueError):
        return None


def _pick(options, *wanted: str) -> str | None:
    """The first option matching a wanted pattern, tried in order."""
    for pattern in wanted:
        for option in options:
            if re.search(pattern, option, re.I):
                return option
    return None


def _is_optional(question: str, required: bool | None) -> bool:
    if required is True or _REQUIRED.search(question):
        return False
    return required is False or bool(_OPTIONAL.search(question))


def _place(job: JobWorkspace, question: str) -> str | None:
    """Canada or the United States, from the question first and then the job. None otherwise."""
    for text in (question, f"{job.location} {job.work_mode}"):
        low = f" {text.lower()} "
        if "canada" in low:
            return "Canada"
        if re.search(r"united states|\bu\.?s\.?a?\b|\bamerica\b", low):
            return "the United States"
    return None


def _sponsorship(job: JobWorkspace, question: str, options) -> Standing | None:
    if not _SPONSOR.search(question):
        return None
    if _AUTH.search(question):
        place = _place(job, question)
        if place is None:
            return None
        if options:
            yes = _pick(options, r"^yes\b")
            return Standing(yes) if yes else None
        return Standing(f"Yes, I am authorized to work in {place}, and I do not need sponsorship.")
    return Standing(_pick(options, r"^no\b", r"\bnot? (require|need)") or "No")


def _authorization(job: JobWorkspace, question: str, options) -> Standing | None:
    if not _AUTH.search(question) or _SPONSOR.search(question) or _place(job, question) is None:
        return None
    return Standing(_pick(options, r"^yes\b") or "Yes")


def _hear(question: str, options, optional: bool) -> Standing | None:
    if not _HEAR.search(question):
        return None
    if optional:
        return Standing(blank=True, note="Optional: left blank by standing rule")
    if options:
        choice = _pick(options, r"career", r"company (web)?site|corporate|official", r"linkedin", r"^other")
        return Standing(choice) if choice else None
    return Standing("Company careers page")


def _consent(question: str, options, optional: bool) -> Standing | None:
    if not _CONSENT.search(question) or _DECLARATION.search(question):
        return None
    if optional:
        return Standing(blank=True, note="Optional consent: left unticked by standing rule")
    return Standing(_pick(options, r"^(yes|i agree|agree|i consent)") or "Yes")


_MONEY_PREFIX = r"(?:CA\$|C\$|US\$|\$|€|£|\bUSD\b|\bCAD\b|\bEUR\b|\bGBP\b)\s?"
_MONEY_SUFFIX = r"\s?(?:\bUSD\b|\bCAD\b|\bEUR\b|\bGBP\b)"
_AMOUNT = r"(?:\d{2,3}(?:,\d{3})+|\d{2,3}\s?[kK])"
_RANGE_SEP = r"\s*(?:-|–|—|\bto\b)\s*"
_BAND_CURRENCY = re.compile(
    rf"(?:{_MONEY_PREFIX}(?P<lo1>{_AMOUNT}){_RANGE_SEP}(?:{_MONEY_PREFIX})?(?P<hi1>{_AMOUNT})"
    rf"|(?P<lo2>{_AMOUNT}){_RANGE_SEP}(?P<hi2>{_AMOUNT}){_MONEY_SUFFIX})",
    re.I,
)
_BAND_BARE = re.compile(rf"(?P<lo>{_AMOUNT}){_RANGE_SEP}(?P<hi>{_AMOUNT})", re.I)
_STAFF_COUNT = re.compile(
    r"(\d[\d,]*)\+?\s*(?:employees?|staff|team members|engineers)\b"
    r"|\b(?:team|company|org(?:anization)?)\s+of\s+(?:about\s+|around\s+|over\s+|nearly\s+)?"
    r"(\d[\d,]*)\+?\s*(?:people|employees?|staff|members|engineers)\b",
    re.I,
)


def _amount(raw: str) -> float:
    raw = raw.replace(",", "").replace(" ", "").lower()
    return float(raw[:-1]) * 1000 if raw.endswith("k") else float(raw)


def _detect_currency(snippet: str) -> str:
    if re.search(r"ca\$|c\$|\bcad\b", snippet, re.I):
        return "CAD"
    if re.search(r"€|\beur\b", snippet, re.I):
        return "EUR"
    if re.search(r"£|\bgbp\b", snippet, re.I):
        return "GBP"
    return "USD"


def _band(job: JobWorkspace) -> tuple[float, float, str] | None:
    comp = job.compensation or ""
    if comp:
        for regex in (_BAND_CURRENCY, _BAND_BARE):
            match = regex.search(comp)
            if match:
                if regex is _BAND_CURRENCY:
                    lo_raw = match.group("lo1") or match.group("lo2")
                    hi_raw = match.group("hi1") or match.group("hi2")
                else:
                    lo_raw = match.group("lo")
                    hi_raw = match.group("hi")
                low, high = _amount(lo_raw), _amount(hi_raw)
                if 20_000 <= low <= high <= 1_000_000:
                    snippet = comp[max(0, match.start() - 12):min(len(comp), match.end() + 12)]
                    return low, high, _detect_currency(snippet)
    jd = job.jd_text or ""
    if jd:
        match = _BAND_CURRENCY.search(jd)
        if match:
            lo_raw = match.group("lo1") or match.group("lo2")
            hi_raw = match.group("hi1") or match.group("hi2")
            low, high = _amount(lo_raw), _amount(hi_raw)
            if 20_000 <= low <= high <= 1_000_000:
                snippet = jd[max(0, match.start() - 12):min(len(jd), match.end() + 12)]
                return low, high, _detect_currency(snippet)
    return None


def _employees(job: JobWorkspace) -> int | None:
    for text in (job.company_context or "", job.jd_text or ""):
        hits = [int((m.group(1) or m.group(2)).replace(",", "")) for m in _STAFF_COUNT.finditer(text)]
        if hits:
            return max(hits)
    return None


def _is_remote(job: JobWorkspace) -> bool:
    return "remote" in f"{job.work_mode} {job.location}".lower()


def _no_band_value(job: JobWorkspace, question: str, rules: dict[str, str]) -> tuple[float, str] | None:
    small, remote_small, large = (_number(rules, k) for k in ("salary_small", "salary_small_remote", "salary_large"))
    staff = _employees(job)
    known_big = is_big_company(getattr(job, "company", "") or "", getattr(job, "priority", "") or "")
    big = known_big or (staff is not None and staff > (_number(rules, "small_company_max_employees") or 200))
    value = large if big else (remote_small if _is_remote(job) and remote_small else small)
    if value is None:
        return None
    currency = rules.get("salary_currency", "USD").upper()
    wanted = "CAD" if re.search(r"\bcad\b|ca\$|canadian", question, re.I) else "EUR" if re.search(r"\beur\b|€|euro", question, re.I) else currency
    if wanted != currency:
        rate = _number(rules, "cad_per_usd" if wanted == "CAD" else "eur_per_usd")
        if currency != "USD" or rate is None:
            return None
        value, currency = round(value * rate / 1000) * 1000, wanted
    return value, currency


def _salary(job: JobWorkspace, question: str, optional: bool, kind: str, rules: dict[str, str],
            options=()) -> Standing | None:
    if not _SALARY.search(question) or _HOURLY.search(question):
        return None
    # Harsh, 2026-12-30: a choice to discuss pay beats any number, band or not.
    open_choice = _pick(options, r"negotiab", r"open to discuss|prefer to discuss|to be discussed|discuss", r"\bopen\b|flexible")
    if open_choice:
        return Standing(open_choice)
    band = _band(job)
    if band is not None:
        low, high, currency = band
        value = round((low + 0.4 * (high - low)) / 1000) * 1000
    elif optional:
        return Standing(blank=True, note="Optional salary: left blank by standing rule")
    else:
        found = _no_band_value(job, question, rules)
        if found is None:
            return None
        value, currency = found
    if re.search(r"per month|monthly|a month", question, re.I):
        value = round(value / 12 / 100) * 100
    if kind == "number" or re.search(r"\b(digits?|numeric|number)\b", question, re.I):
        return Standing(str(int(value)))
    return Standing(f"{int(value):,} {currency}, open to discuss")


def start_date(today: date | None = None) -> date:
    """Two weeks counted from the Monday after the form is filled (PERSONAL-ANSWERS, 2026-12-12)."""
    today = today or date.today()
    return today + timedelta(days=(7 - today.weekday()) or 7) + timedelta(days=START_LEAD_DAYS)


def _start(question: str, kind: str, options, today: date | None) -> Standing | None:
    if not _START.search(question) or re.search(r"notice period|time ?zone|overlap|interview|hours|schedule", question, re.I):
        return None
    if kind == "select" and options:
        return None
    if _WEEKS.search(question) and not re.search(r"date", question, re.I):
        return Standing("2 weeks")
    day = start_date(today)
    return Standing(day.isoformat() if kind == "date" else f"{day:%A, %B} {day.day}, {day.year}")


def _link(question: str, table: dict[str, str]) -> Standing | None:
    if len(question.split()) > _MAX_LINK_WORDS:
        return None
    for pattern, key in ((_GITHUB, "github"), (_LINKEDIN, "linkedin"), (_SITE, "website, portfolio")):
        if pattern.search(question):
            value = next((v for k, v in table.items() if k.startswith(key)), "")
            return Standing(value) if value.startswith("http") else None
    return None


def resolve(
    job: JobWorkspace,
    question: str,
    options=(),
    kind: str = "text",
    required: bool | None = None,
    *,
    answers_path: Path | None = None,
    today: date | None = None,
) -> Standing | None:
    text = _read(answers_path)
    optional = _is_optional(question, required)
    return (
        _sponsorship(job, question, options)
        or _authorization(job, question, options)
        or _hear(question, options, optional)
        or _consent(question, options, optional)
        or _salary(job, question, optional, kind, _rules(text), options)
        or _start(question, kind, options, today)
        or _link(question, _table(text))
    )
