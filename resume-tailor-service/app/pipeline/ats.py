"""Applicant tracking system helpers for the code steps: tell which ATS or job board a URL
belongs to, and fetch a posting's full description from the public endpoints listed in
docs/AGENT-PLAYBOOK.md ("Fetching full JD text without a browser").

Every network call goes through one `Http` callable, `(method, url) -> (status,
final_url, body)`, so tests replay recorded payloads and never reach a live site. The
default `http` is plain urllib: a timeout, an honest User-Agent, redirects followed, and
any network trouble returned as status 0 instead of raised.
"""
from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Callable
from urllib.parse import urlsplit

from app.models import FormField

Http = Callable[[str, str], tuple[int, str, str]]

USER_AGENT = "job-machine-pipeline/1.0 (personal job search)"
TIMEOUT = 20
_MAX_BODY = 2_000_000


def http(method: str, url: str) -> tuple[int, str, str]:
    request = urllib.request.Request(url, method=method, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            body = response.read(_MAX_BODY) if method != "HEAD" else b""
            return response.status, response.geturl(), body.decode("utf-8", "ignore")
    except urllib.error.HTTPError as error:
        return error.code, error.geturl() or url, ""
    except Exception:  # network trouble is "no answer", never a crash
        return 0, url, ""


@dataclass(frozen=True)
class Posting:
    kind: str  # ashby, greenhouse, lever, linkedin
    org: str
    id: str


_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_PATTERNS = (
    ("ashby", re.compile(rf"^https?://jobs\.ashbyhq\.com/([^/?#]+)/({_UUID})", re.I)),
    ("greenhouse", re.compile(r"^https?://(?:[\w-]+\.)*greenhouse\.io/([\w-]+)/jobs/(\d+)", re.I)),
    ("lever", re.compile(rf"^https?://jobs\.(?:eu\.)?lever\.co/([^/?#]+)/({_UUID})", re.I)),
)
_LINKEDIN = re.compile(r"(?:/view/(?:[^/?]*-)?|currentJobId=)(\d{8,})")

# Hosts of employer side applicant tracking systems other than the three with public
# JSON APIs. A URL on one of these with a posting path counts as the employer's own
# application page.
OTHER_ATS_HOSTS = (
    "myworkdayjobs.com", "workable.com", "smartrecruiters.com", "rippling.com",
    "bamboohr.com", "recruitee.com", "breezy.hr", "jazzhr.com", "applytojob.com",
    "teamtailor.com", "personio.de", "personio.com", "icims.com", "jobvite.com",
    "workforcenow.adp.com", "ultipro.com", "pinpointhq.com", "dover.com", "gem.com",
)
# Job boards and aggregators: a listing there is not the employer's application page.
BOARD_HOSTS = (
    "himalayas.app", "remotive.com", "remotive.io", "jobicy.com", "remoteok.com",
    "remoteok.io", "workingnomads.com", "workingnomads.co", "wellfound.com", "angel.co",
)
AGGREGATOR_HOSTS = BOARD_HOSTS + (
    "linkedin.com", "indeed.com", "glassdoor.com", "ziprecruiter.com", "ycombinator.com",
    "google.com", "monster.com", "simplyhired.com", "builtin.com", "dice.com",
)
_CAREERS_WORDS = re.compile(r"career|jobs?\b|/job/|join|apply|position|opening|vacanc|hiring|work-with-us", re.I)
_DEAD_MARKERS = re.compile(r"job_not_found|closed_job|not[-_]found|error=", re.I)


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def _on(host: str, domains: tuple[str, ...]) -> bool:
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def detect(url: str) -> Posting | None:
    """The ATS posting behind a URL, when its description can be fetched by API."""
    url = (url or "").strip()
    for kind, pattern in _PATTERNS:
        match = pattern.search(url)
        if match:
            return Posting(kind, match.group(1), match.group(2).lower())
    if _on(_host(url), ("linkedin.com",)):
        match = _LINKEDIN.search(url)
        if match:
            return Posting("linkedin", "", match.group(1))
    return None


def is_board(url: str) -> bool:
    return _on(_host(url), BOARD_HOSTS)


def is_ats_posting(url: str) -> bool:
    """True when the URL is an employer's own posting on an applicant tracking system."""
    posting = detect(url)
    if posting is not None:
        return posting.kind != "linkedin"
    host = _host(url)
    if not _on(host, OTHER_ATS_HOSTS) or _DEAD_MARKERS.search(url):
        return False
    path = [part for part in urlsplit(url).path.split("/") if part]
    return len(path) >= 2


def is_careers_page(url: str) -> bool:
    """A page on the employer's own site that looks like a job or careers page."""
    host = _host(url)
    if not host or _on(host, AGGREGATOR_HOSTS) or _DEAD_MARKERS.search(url):
        return False
    if any(_on(host, (domain,)) for domain in ("ashbyhq.com", "greenhouse.io", "lever.co")):
        return False  # an ATS index or dead link, not a posting
    if _on(host, OTHER_ATS_HOSTS):
        return is_ats_posting(url)
    parts = urlsplit(url)
    return bool(_CAREERS_WORDS.search(parts.path)) or host.split(".")[0] in ("careers", "jobs")


_BLOCK_TAGS = re.compile(r"<\s*(br|/p|/div|/li|/h\d|/ul|/ol|/tr|/section)\b[^>]*>", re.I)


def html_to_text(raw: str) -> str:
    text = re.sub(r"<(script|style)\b.*?</\1\s*>", " ", raw or "", flags=re.I | re.S)
    text = re.sub(r"<\s*li\b[^>]*>", "\n- ", text, flags=re.I)
    text = _BLOCK_TAGS.sub("\n", text)
    text = html.unescape(re.sub(r"<[^>]+>", " ", text)).replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _json(body: str) -> object:
    try:
        return json.loads(body)
    except ValueError:
        return None


@dataclass(frozen=True)
class PostingDetails:
    kind: str = ""
    description: str = ""
    compensation: str = ""
    form_fields: tuple[FormField, ...] = ()


_CURRENCY_PREFIX = {
    "USD": "$",
    "CAD": "CA$",
    "EUR": "€",
    "GBP": "£",
}


def _format_range(low: float | int | None, high: float | int | None, currency: str = "USD") -> str:
    cur = (currency or "USD").strip().upper()
    prefix = _CURRENCY_PREFIX.get(cur, "")
    lo = int(round(low)) if isinstance(low, (int, float)) and low > 0 else 0
    hi = int(round(high)) if isinstance(high, (int, float)) and high > 0 else 0
    if lo and hi:
        lo_s, hi_s = f"{prefix}{lo:,}", f"{prefix}{hi:,}"
        return f"{lo_s} - {hi_s} {cur}"
    if lo:
        return f"{prefix}{lo:,} {cur}"
    if hi:
        return f"{prefix}{hi:,} {cur}"
    return ""


def _normalize_dashes(text: str) -> str:
    return re.sub(r"\s*[–—]\s*", " - ", (text or "").strip())


def _infer_text_kind(label: str, name: str = "") -> str:
    blob = f"{label} {name}".lower()
    if "email" in blob or "e-mail" in blob:
        return "email"
    if "phone" in blob or re.search(r"\btel\b", blob):
        return "phone"
    if re.search(r"\b(url|website|linkedin|github|portfolio)\b", blob):
        return "url"
    return "text"


def _dedupe_fields(fields: list[FormField]) -> list[FormField]:
    seen: set[tuple[str, str]] = set()
    out: list[FormField] = []
    for field in fields:
        key = (field.label.lower(), field.kind)
        if key not in seen:
            seen.add(key)
            out.append(field)
    return out


def _clean_label(raw: str) -> tuple[str, bool]:
    text = " ".join((raw or "").split())
    has_star = bool(re.search(r"[*✱]", text))
    text = re.sub(r"\s*[*✱]\s*$", "", text).strip()
    return text, has_star


def _extract_js_json(html_text: str, marker: str) -> dict | None:
    pos = html_text.find(marker)
    if pos < 0:
        return None
    eq = html_text.find("=", pos + len(marker))
    if eq < 0:
        return None
    start = html_text.find("{", eq)
    if start < 0:
        return None
    depth = 0
    in_string: str | None = None
    escaped = False
    for i in range(start, len(html_text)):
        ch = html_text[i]
        if in_string is not None:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_string:
                in_string = None
            continue
        if ch in ('"', "'"):
            in_string = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    data = json.loads(html_text[start:i + 1])
                except ValueError:
                    return None
                return data if isinstance(data, dict) else None
    return None


def _parse_greenhouse_questions(data: dict) -> list[FormField]:
    fields: list[FormField] = []
    for group in (data.get("questions") or [], data.get("location_questions") or []):
        if not isinstance(group, list):
            continue
        for q in group:
            if not isinstance(q, dict):
                continue
            entries = q.get("fields") or []
            chosen = next(
                (f for f in entries if isinstance(f, dict) and f.get("type") != "input_hidden"),
                None,
            )
            if chosen is None:
                continue
            label, has_star = _clean_label(q.get("label") or "")
            if not label:
                continue
            required = bool(q.get("required")) or has_star
            gtype = (chosen.get("type") or "").strip()
            options = [
                str(v.get("label")).strip()
                for v in (chosen.get("values") or [])
                if isinstance(v, dict) and str(v.get("label") or "").strip()
            ]
            if gtype == "input_text":
                kind = _infer_text_kind(label, str(chosen.get("name") or ""))
                options = []
            elif gtype == "textarea":
                kind = "textarea"
                options = []
            elif gtype == "input_file":
                kind = "file"
                options = []
            elif gtype == "multi_value_single_select":
                kind = "select"
            elif gtype == "multi_value_multi_select":
                kind = "checkbox"
            else:
                kind = "other"
                options = []
            fields.append(FormField(label=label, kind=kind, required=required, options=options))
    return _dedupe_fields(fields)


def _greenhouse_compensation(data: dict) -> str:
    for item in data.get("pay_input_ranges") or []:
        if not isinstance(item, dict):
            continue
        lo_cents = item.get("min_cents")
        hi_cents = item.get("max_cents")
        lo = lo_cents / 100 if isinstance(lo_cents, (int, float)) else None
        hi = hi_cents / 100 if isinstance(hi_cents, (int, float)) else None
        formatted = _format_range(lo, hi, str(item.get("currency_type") or "USD"))
        if formatted:
            return formatted
    return ""


def _parse_ashby_form(app_data: dict) -> list[FormField]:
    posting = app_data.get("posting") if isinstance(app_data.get("posting"), dict) else {}
    form = posting.get("applicationForm") or app_data.get("applicationForm")
    if not isinstance(form, dict):
        return []
    entries: list[dict] = []
    for section in form.get("sections") or []:
        if isinstance(section, dict):
            entries.extend(e for e in (section.get("fieldEntries") or []) if isinstance(e, dict))
    entries.extend(e for e in (form.get("fieldEntries") or []) if isinstance(e, dict))

    fields: list[FormField] = []
    for entry in entries:
        if entry.get("isHidden"):
            continue
        field = entry.get("field") or {}
        if not isinstance(field, dict):
            continue
        label, has_star = _clean_label(str(field.get("title") or ""))
        if not label:
            continue
        required = bool(entry.get("isRequired")) or has_star
        atype = str(field.get("type") or "").strip()
        raw_options = [
            str(v.get("label")).strip()
            for v in (field.get("selectableValues") or [])
            if isinstance(v, dict) and str(v.get("label") or "").strip()
        ]
        if atype in ("String", "Location"):
            kind = _infer_text_kind(label, str(field.get("path") or ""))
            options: list[str] = []
        elif atype == "Email":
            kind, options = "email", []
        elif atype == "Phone":
            kind, options = "phone", []
        elif atype == "LongText":
            kind, options = "textarea", []
        elif atype == "File":
            kind, options = "file", []
        elif atype == "ValueSelect":
            kind, options = "select", raw_options
        elif atype == "MultiValueSelect":
            kind, options = "checkbox", raw_options
        elif atype == "Boolean":
            kind, options = "radio", ["Yes", "No"]
        elif atype == "Number":
            kind, options = "number", []
        elif atype == "Date":
            kind, options = "date", []
        else:
            kind, options = "other", []
        fields.append(FormField(label=label, kind=kind, required=required, options=options))
    return _dedupe_fields(fields)


def _ashby_form_fields(posting: Posting, get: Http) -> list[FormField]:
    status, _, body = get("GET", f"https://jobs.ashbyhq.com/{posting.org}/{posting.id}/application")
    if status != 200 or not body:
        return []
    app_data = _extract_js_json(body, "window.__appData")
    return _parse_ashby_form(app_data) if app_data else []


class _LeverFormParser(HTMLParser):
    """Extract application questions from a Lever /apply HTML page."""

    _IGNORE_TYPES = frozenset({"hidden", "submit", "button", "reset", "image"})
    _INPUT_KIND = {
        "file": "file",
        "email": "email",
        "tel": "phone",
        "url": "url",
        "number": "number",
        "date": "date",
        "radio": "radio",
        "checkbox": "checkbox",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.fields: list[FormField] = []
        self._li_depth = 0
        self._q_depth: int | None = None
        self._q: dict | None = None
        self._label_depth: int | None = None
        self._label_buf: list[str] = []
        self._req_depth: int | None = None
        self._in_select = False
        self._in_option = False
        self._option_value = ""
        self._option_buf: list[str] = []
        self._in_opt_label = False
        self._opt_label_buf: list[str] = []
        self._pending_opt_input_idx: int | None = None
        self._div_depth = 0

    def _classes(self, attrs_dict: dict[str, str | None]) -> set[str]:
        return set((attrs_dict.get("class") or "").split())

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_dict = dict(attrs)
        classes = self._classes(attrs_dict)
        if tag == "li":
            self._li_depth += 1
            if self._q_depth is None and "application-question" in classes:
                self._q_depth = self._li_depth
                self._q = {"label": "", "kind": "", "name": "", "required": False, "options": []}
            return
        if self._q is None:
            return
        if tag == "div":
            self._div_depth += 1
            if self._label_depth is None and "application-label" in classes:
                self._label_depth = self._div_depth
                self._label_buf = []
        if tag == "span" and ("required" in classes):
            self._q["required"] = True
        if tag == "label":
            if self._label_depth is None and ("application-label" in classes or not self._q["label"]):
                self._label_depth = -1
                self._label_buf = []
            else:
                self._in_opt_label = True
                self._opt_label_buf = []
                self._pending_opt_input_idx = None
            return
        if tag == "textarea":
            if not self._q["kind"]:
                self._q["kind"] = "textarea"
            if "required" in attrs_dict:
                self._q["required"] = True
        elif tag == "select":
            self._in_select = True
            if not self._q["kind"]:
                self._q["kind"] = "select"
            if "required" in attrs_dict:
                self._q["required"] = True
        elif tag == "option" and self._in_select:
            self._in_option = True
            self._option_value = (attrs_dict.get("value") or "").strip()
            self._option_buf = []
        elif tag == "input":
            itype = (attrs_dict.get("type") or "text").strip().lower()
            name = (attrs_dict.get("name") or "").strip()
            ident = f"{name} {attrs_dict.get('id') or ''} {attrs_dict.get('class') or ''}".lower()
            if itype in self._IGNORE_TYPES or "captcha" in ident:
                return
            if "required" in attrs_dict:
                self._q["required"] = True
            if not self._q["name"] and name:
                self._q["name"] = name
            mapped = self._INPUT_KIND.get(itype, "text")
            if not self._q["kind"]:
                self._q["kind"] = mapped
            if itype in ("radio", "checkbox"):
                val = (attrs_dict.get("value") or "").strip()
                if self._in_opt_label:
                    self._pending_opt_input_idx = len(self._q["options"])
                    self._q["options"].append(val)
                elif val and val.lower() != "on":
                    self._q["options"].append(val)

    def handle_data(self, data: str) -> None:
        if self._q is None:
            return
        if self._label_depth is not None:
            self._label_buf.append(data)
        if self._in_opt_label:
            self._opt_label_buf.append(data)
        if self._in_option:
            self._option_buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._q is None:
            return
        if tag == "option" and self._in_option:
            text = " ".join("".join(self._option_buf).split())
            lower = text.lower().strip("-. ")
            if text and lower not in ("select", "select...", "choose", "please select"):
                if self._option_value != "" or lower != "":
                    if not (self._option_value == "" and lower.startswith("select")):
                        self._q["options"].append(text)
            self._in_option = False
            self._option_buf = []
        elif tag == "select":
            self._in_select = False
        elif tag == "label":
            if self._in_opt_label:
                text = " ".join("".join(self._opt_label_buf).split())
                if text:
                    if self._pending_opt_input_idx is not None and self._pending_opt_input_idx < len(self._q["options"]):
                        self._q["options"][self._pending_opt_input_idx] = text
                    elif self._q["kind"] in ("radio", "checkbox"):
                        self._q["options"].append(text)
                self._in_opt_label = False
                self._opt_label_buf = []
                self._pending_opt_input_idx = None
            elif self._label_depth == -1:
                label_text = " ".join("".join(self._label_buf).split())
                if label_text and not self._q["label"]:
                    self._q["label"] = label_text
                self._label_depth = None
                self._label_buf = []
        elif tag == "div":
            if self._label_depth == self._div_depth:
                label_text = " ".join("".join(self._label_buf).split())
                if label_text and not self._q["label"]:
                    self._q["label"] = label_text
                self._label_depth = None
                self._label_buf = []
            self._div_depth = max(0, self._div_depth - 1)
        elif tag == "li":
            if self._li_depth == self._q_depth:
                self._flush()
                self._q_depth = None
                self._q = None
                self._label_depth = None
                self._in_select = False
                self._in_option = False
                self._in_opt_label = False
            self._li_depth = max(0, self._li_depth - 1)

    def _flush(self) -> None:
        q = self._q
        if not q or not q["kind"]:
            return
        label, has_star = _clean_label(q["label"])
        if not label:
            return
        kind = _infer_text_kind(label, q["name"]) if q["kind"] == "text" else q["kind"]
        options = [o for o in q["options"] if o]
        self.fields.append(FormField(
            label=label, kind=kind, required=bool(q["required"]) or has_star, options=options,
        ))


def _lever_form_fields(posting: Posting, get: Http, host: str) -> list[FormField]:
    apply_host = "jobs.eu.lever.co" if ".eu." in host else "jobs.lever.co"
    status, _, body = get("GET", f"https://{apply_host}/{posting.org}/{posting.id}/apply")
    if status != 200 or not body:
        return []
    parser = _LeverFormParser()
    parser.feed(body)
    return _dedupe_fields(parser.fields)


def _ashby_details(posting: Posting, get: Http, *, include_form: bool = False) -> PostingDetails:
    status, _, body = get("GET", f"https://api.ashbyhq.com/posting-api/job-board/{posting.org}?includeCompensation=true")
    if status != 200:
        status, _, body = get("GET", f"https://api.ashbyhq.com/posting-api/job-board/{posting.org}")
    data = _json(body) if status == 200 else None
    description = ""
    compensation = ""
    for job in (data or {}).get("jobs", []) if isinstance(data, dict) else []:
        if str(job.get("id", "")).lower() == posting.id:
            plain = (job.get("descriptionPlain") or "").strip()
            description = plain or html_to_text(job.get("descriptionHtml") or "")
            comp = job.get("compensation")
            if isinstance(comp, dict):
                summary = comp.get("compensationTierSummary") or comp.get("scrapeableCompensationSalarySummary") or ""
                compensation = _normalize_dashes(str(summary))
            break
    fields = tuple(_ashby_form_fields(posting, get)) if include_form else ()
    return PostingDetails(kind=posting.kind, description=description.strip(), compensation=compensation, form_fields=fields)


def _greenhouse_details(posting: Posting, get: Http) -> PostingDetails:
    base = f"https://boards-api.greenhouse.io/v1/boards/{posting.org}/jobs/{posting.id}"
    status, _, body = get("GET", f"{base}?questions=true")
    if status != 200:
        status, _, body = get("GET", base)
    data = _json(body) if status == 200 else None
    if not isinstance(data, dict):
        return PostingDetails(kind=posting.kind)
    # The API escapes the HTML once, so unescape before stripping tags.
    description = html_to_text(html.unescape(data.get("content") or ""))
    compensation = _greenhouse_compensation(data)
    form_fields = tuple(_parse_greenhouse_questions(data))
    return PostingDetails(kind=posting.kind, description=description.strip(), compensation=compensation, form_fields=form_fields)


def _lever_details(posting: Posting, get: Http, host: str, *, include_form: bool = False) -> PostingDetails:
    api = "api.eu.lever.co" if ".eu." in host else "api.lever.co"
    status, _, body = get("GET", f"https://{api}/v0/postings/{posting.org}/{posting.id}")
    data = _json(body) if status == 200 else None
    description = ""
    compensation = ""
    if isinstance(data, dict):
        parts = [(data.get("descriptionPlain") or "").strip() or html_to_text(data.get("description") or "")]
        for section in data.get("lists") or []:
            heading = (section.get("text") or "").strip()
            items = html_to_text(section.get("content") or "")
            parts.append(f"{heading}\n{items}".strip())
        parts.append((data.get("additionalPlain") or "").strip() or html_to_text(data.get("additional") or ""))
        description = "\n\n".join(part for part in parts if part).strip()
        salary = data.get("salaryRange")
        if isinstance(salary, dict):
            compensation = _format_range(salary.get("min"), salary.get("max"), str(salary.get("currency") or "USD"))
    fields = tuple(_lever_form_fields(posting, get, host)) if include_form else ()
    return PostingDetails(kind=posting.kind, description=description, compensation=compensation, form_fields=fields)


def _linkedin(posting: Posting, get: Http) -> str:
    status, _, body = get("GET", f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{posting.id}")
    if status != 200:
        return ""
    match = re.search(r'class="show-more-less-html__markup[^"]*"[^>]*>(.*?)</div>', body, re.S)
    return html_to_text(match.group(1)) if match else ""


def fetch_details(url: str, get: Http = http, *, include_form: bool = False) -> PostingDetails:
    """Structured description, compensation and form fields for a supported posting URL."""
    posting = detect(url)
    if posting is None:
        return PostingDetails()
    try:
        if posting.kind == "ashby":
            return _ashby_details(posting, get, include_form=include_form)
        if posting.kind == "greenhouse":
            return _greenhouse_details(posting, get)
        if posting.kind == "lever":
            return _lever_details(posting, get, _host(url), include_form=include_form)
        return PostingDetails(kind=posting.kind, description=_linkedin(posting, get).strip())
    except Exception:  # a malformed payload or network error is "no text", not a crash
        return PostingDetails(kind=posting.kind)


def fetch_form_fields(url: str, get: Http = http) -> tuple[str, list[FormField]]:
    """(ats_kind, form_fields) extracted deterministically without a browser agent."""
    posting = detect(url)
    if posting is None or posting.kind == "linkedin":
        return "", []
    try:
        if posting.kind == "greenhouse":
            return posting.kind, list(_greenhouse_details(posting, get).form_fields)
        if posting.kind == "ashby":
            return posting.kind, _ashby_form_fields(posting, get)
        if posting.kind == "lever":
            return posting.kind, _lever_form_fields(posting, get, _host(url))
    except Exception:
        return posting.kind, []
    return "", []


def fetch_description(url: str, get: Http = http) -> tuple[str, str]:
    """(kind, plain text) for a supported posting URL, or ("", "") when none answers."""
    details = fetch_details(url, get, include_form=False)
    return details.kind, details.description
