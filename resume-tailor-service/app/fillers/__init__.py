"""Quick fill: deterministic basic details on an ATS form through Ego Lite. Never submits.

    pick_filler(url)        -> "ashby" | "greenhouse" | "lever" | "wellfound" | "unsupported"
    resolve_apply_url(id)   -> a Himalayas page or ?gh_jid/?ashby_jid embed resolved to the
                               employer's own posting, PATCHed onto apply_url once (resolve.py)
    build_payload(job, ...) -> JSON the browser script reads (values from PERSONAL-ANSWERS.md)
    run_filler(ats, payload) -> parsed result of `ego-browser nodejs` on scripts/<ats>.js
    quick_fill(job_id)      -> gates, claim, fill, one handoff activity, next action

Personal values are read at runtime from the gitignored `docs/PERSONAL-ANSWERS.md` and
only ever travel on the script's stdin. Results name fields, never their values, so the
dossier activity and any log line stay free of personal data. A label the answers file
does not cover is left blank and listed; free text questions are always left for Harsh.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
from datetime import datetime, timezone
import os
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from app import job_store, standing_answers
from app.fillers import resolve as resolver
from app.models import JobActivityInput, JobWorkspace

HALLUCINATION_PATTERNS = (
    ("sawhney", re.compile(r"\bsawhney\b", re.I)),
    ("example.com", re.compile(r"\bexample\.com\b", re.I)),
    ("latin america (remote)", re.compile(r"latin america\s*\(remote\)", re.I)),
    ("6+ years", re.compile(r"\b6\+\s*years\b", re.I)),
)


def scan_hallucinations(texts: list[str] | tuple[str, ...]) -> list[str]:
    """Return names of known LLM fabrications found in the supplied texts."""
    blob = "\n".join(str(t or "") for t in texts)
    return [name for name, pat in HALLUCINATION_PATTERNS if pat.search(blob)]

REPO = Path(__file__).resolve().parents[3]
ANSWERS_PATH = REPO / "docs" / "PERSONAL-ANSWERS.md"
# PERSONAL-ANSWERS.md names Harshksaw.pdf (in ~/Downloads) as the resume to upload; the repo's
# resume.pdf is an older copy, kept only as the fallback when that file is missing.
def _default_resume_path() -> Path:
    candidate = Path(os.environ.get("JM_RESUME_PDF") or Path.home() / "Downloads" / "Harshksaw.pdf")
    try:
        if candidate.is_file():
            return candidate
    except OSError:
        pass
    return REPO / "resume.pdf"


RESUME_PATH = _default_resume_path()
SCRIPTS_DIR = Path(__file__).resolve().parent / "scripts"
SUPPORTED = ("ashby", "greenhouse", "lever", "wellfound")
TIMEOUT_S = 90
# The script stops filling a little before the hard timeout so it can still report.
SCRIPT_BUDGET_MS = 70_000
HANDOFF_TITLE = "Quick fill handoff (not submitted)"
NEXT_ACTION = (
    "Review the quick fill in Ego Lite space {space}, answer the listed questions and blanks, "
    "then submit by hand. Gmail unchecked, verify before Submit."
)
# Statuses where an application already went out (AGENTS.md rule 8).
_SETTLED = frozenset({"applied", "interview", "offer", "rejected"})

# Form field index rows -> payload keys. Matched on the start of the "Label looks like"
# cell, lower case, so a reworded answer cell never changes which key it fills.
_INDEX_ROWS = {
    "legal first name": "first_name",
    "legal last name": "last_name",
    "preferred name": "preferred_name",
    "email": "email",
    "phone": "phone",
    "residence country": "country",
    "city, location": "location",
    "linkedin": "linkedin",
    "github": "github",
    "website, portfolio": "website",
    "authorized to work in canada": "authorized_canada",
    "need sponsorship now or in the future": "sponsorship",
}
FIELD_KEYS = tuple(dict.fromkeys(_INDEX_ROWS.values())) + ("full_name",)


class QuickFillRefused(Exception):
    """A gate said no. Nothing was claimed or opened."""


def pick_filler(url: str) -> str:
    host = urlsplit((url or "").strip()).netloc.lower().removeprefix("www.")
    if host == "jobs.ashbyhq.com":
        return "ashby"
    if host in {"boards.greenhouse.io", "job-boards.greenhouse.io"}:
        return "greenhouse"
    if host == "jobs.lever.co":
        return "lever"
    if host == "wellfound.com" and re.search(r"/jobs/\d+", urlsplit(url.strip()).path):
        return "wellfound"
    return "unsupported"


def form_url(ats: str, url: str) -> str:
    """The page that holds the form: Ashby and Lever keep it one segment below the posting."""
    parts = urlsplit(url.strip())
    path = parts.path.rstrip("/")
    suffix = {"ashby": "/application", "lever": "/apply"}.get(ats)
    if suffix and not path.endswith(suffix):
        path += suffix
    # Wellfound's apply panel opens from the job page itself; its query is only tracking.
    query = "" if ats == "wellfound" else parts.query
    return urlunsplit((parts.scheme or "https", parts.netloc, path, query, ""))


def _clean(cell: str) -> str:
    """First sentence of an answer cell: "7785550100. Set the code..." -> "7785550100"."""
    text = cell.strip().strip("`").strip()
    text = re.split(r"\.\s", text, maxsplit=1)[0]
    return text.rstrip(".").strip()


def read_answers(path: Path | None = None) -> dict[str, str]:
    """Payload values from the form field index. Missing file or row -> no key."""
    path = path or ANSWERS_PATH
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    found: dict[str, str] = {}
    for line in text.splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) < 2:
            continue
        label = cells[0].lower()
        for prefix, key in _INDEX_ROWS.items():
            if key not in found and label.startswith(prefix):
                value = _clean(cells[1])
                if value:
                    found[key] = value
    if found.get("first_name") and found.get("last_name"):
        found["full_name"] = f"{found['first_name']} {found['last_name']}"
    return found


def _standing_payload(job: JobWorkspace, answers_path: Path | None) -> dict[str, str]:
    path = answers_path or ANSWERS_PATH
    def val(q: str, *, kind: str = "text", required: bool | None = True) -> str:
        found = standing_answers.resolve(job, q, kind=kind, required=required, answers_path=path)
        return found.answer if (found is not None and not found.blank) else ""

    return {
        "sponsorship": val("Do you require visa sponsorship?"),
        "authorized_canada": val("Are you legally authorized to work in Canada?"),
        "authorized_us": val("Are you legally authorized to work in the United States?"),
        "hear": val("How did you hear about us?"),
        "consent": val("I agree to the privacy policy"),
        "salary": val("What are your salary expectations?"),
        "salary_numeric": val("What are your salary expectations?", kind="number"),
        "start_date": val("When can you start?"),
        "start_date_iso": val("Date available", kind="date"),
        "start_weeks": val("How soon can you start?"),
        "demographics": demographics(path),
    }


def demographics(path: Path) -> dict[str, str]:
    """Self ID answers Harsh set in the local standing rules (2026-12-24): gender, hispanic,
    race, veteran, disability. They live in the gitignored answers file, never in code."""
    rules = standing_answers._rules(standing_answers._read(path))
    return {k: rules[k] for k in ("gender", "hispanic", "race", "veteran", "disability") if rules.get(k)}


def _approved_tailored_pdf(job: JobWorkspace) -> Path | None:
    """Return the tailored PDF only when explicitly approved, 1 page, and SHA-256 intact."""
    resume_id = (job.tailored_resume_id or "").strip()
    if not resume_id or ".." in resume_id or "/" in resume_id or "\\" in resume_id:
        return None
    from app import dashboard
    from app.models import TailoredResumeMeta

    base = dashboard.OUTPUT_DIR.resolve()
    out_dir = (base / resume_id).resolve()
    if out_dir.parent != base:
        return None
    meta_path = out_dir / "meta.json"
    pdf_file = out_dir / "resume.pdf"
    if not meta_path.is_file() or not pdf_file.is_file():
        return None
    try:
        meta = TailoredResumeMeta.model_validate_json(meta_path.read_text(encoding="utf-8"))
        if not meta.approved or meta.pages != 1 or not meta.approved_sha256:
            return None
        digest = hashlib.sha256(pdf_file.read_bytes()).hexdigest()
        return pdf_file if digest == meta.approved_sha256 else None
    except (OSError, ValueError):
        return None


def build_payload(
    job: JobWorkspace,
    *,
    answers_path: Path | None = None,
    resume_path: Path | None = None,
    finish: str = "handoff",
    space_name: str = "",
) -> dict:
    url = (job.apply_url or job.job_url or "").strip()
    ats = pick_filler(url)
    answers = read_answers(answers_path)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H%M%S")
    warnings: list[str] = []
    if resume_path is not None:
        resume = resume_path
    else:
        approved_pdf = _approved_tailored_pdf(job)
        if approved_pdf is not None:
            resume = approved_pdf
        else:
            resume = RESUME_PATH
            if (job.tailored_resume_id or "").strip():
                warnings.append("tailored resume not approved yet; using canonical resume.pdf")
    cover_letter = (job.cover_letter or "").strip()
    if cover_letter:
        bad = scan_hallucinations([cover_letter])
        if bad:
            warnings.append(f"cover_letter withheld due to flagged text: {', '.join(bad)}")
            cover_letter = ""
    saved_answers: list[dict[str, str]] = []
    for item in getattr(job, "application_answers", None) or []:
        if getattr(item, "needs_user_input", False):
            continue
        ans_text = (getattr(item, "answer", "") or "").strip()
        q_text = (getattr(item, "question", "") or "").strip()
        if not q_text or not ans_text:
            continue
        bad = scan_hallucinations([ans_text])
        if bad:
            warnings.append(f"answer withheld for {q_text[:60]}: {', '.join(bad)}")
            continue
        saved_answers.append({"question": q_text, "answer": ans_text})
    return {
        "ats": ats,
        "url": form_url(ats, url) if ats != "unsupported" else url,
        "company": job.company,
        "role": job.role,
        "fields": {key: answers.get(key, "") for key in FIELD_KEYS},
        "cover_letter": cover_letter,
        "answers": saved_answers,
        "standing": _standing_payload(job, answers_path),
        "warnings": warnings,
        "resume": str(resume) if resume.is_file() else "",
        "finish": finish,
        "space_name": space_name or f"quick fill {job.company} {stamp}",
        "budget_ms": SCRIPT_BUDGET_MS,
    }


def script_text(ats: str, payload: dict) -> str:
    if ats not in SUPPORTED:
        raise ValueError(f"no quick fill script for {ats}")
    common = (SCRIPTS_DIR / "common.js").read_text(encoding="utf-8")
    body = (SCRIPTS_DIR / f"{ats}.js").read_text(encoding="utf-8")
    # ego-browser scripts do not inherit the environment, so the payload is inlined.
    return f"const PAYLOAD = {json.dumps(payload)};\n{common}\n{body}\n"


def parse_result(stdout: str) -> dict:
    """The script prints one `{"quick_fill": 1, ...}` line, and a `quick_fill_space` line
    as soon as its TaskSpace exists so a timeout still says which space to look at."""
    result: dict | None = None
    space = None
    for line in (stdout or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict) and "quick_fill_space" in data:
            space = data["quick_fill_space"]
        elif isinstance(data, dict) and data.get("quick_fill") == 1:
            result = data
    if result is None:
        return {"ok": False, "spaceId": space, "url": "", "filled": [], "blanks": [],
                "questions": [], "errors": ["script printed no result"]}
    out = {
        "ok": not result.get("errors"),
        "spaceId": result.get("spaceId", space),
        "url": result.get("url", ""),
        "filled": list(result.get("filled") or []),
        "blanks": list(result.get("blanks") or []),
        "questions": list(result.get("questions") or []),
        "errors": list(result.get("errors") or []),
    }
    for key in ("captcha", "finish", "elapsed_ms", "notes", "sent_check", "panel",
                "verified_count", "hallucination_flags"):
        if key in result:
            out[key] = result[key]
    return out


def run_filler(ats: str, payload: dict, *, timeout: int = TIMEOUT_S, runner=subprocess.run) -> dict:
    script = script_text(ats, payload)
    try:
        proc = runner(
            ["ego-browser", "nodejs"],
            input=script,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError:
        return parse_result("") | {"errors": ["ego-browser is not installed"]}
    except subprocess.TimeoutExpired as exc:
        result = parse_result(_text(exc.stdout) + "\n" + _text(exc.stderr))
        result["ok"] = False
        result["errors"] = [f"timed out after {timeout}s"]
        return result
    # `ego-browser nodejs` prints the script's console.log on stderr, so read both.
    result = parse_result(_text(proc.stdout) + "\n" + _text(proc.stderr))
    if proc.returncode != 0:
        result["ok"] = False
        result["errors"].append(f"ego-browser exited {proc.returncode}")
        # The last non JSON line is ego-browser's own diagnostic, never the payload.
        tail = [line for line in _text(proc.stderr).strip().splitlines() if not line.startswith("{")][-1:]
        if tail:
            result["errors"].append(tail[0][:300])
    return result


def _text(stream) -> str:
    return stream.decode(errors="replace") if isinstance(stream, bytes) else (stream or "")


def _already_applied(job: JobWorkspace) -> str:
    """Rule 8 across dossiers: the same company and role, or the same posting, applied."""
    if job.status in _SETTLED or any(a.kind == "applied" for a in job.activities):
        return "Dossier is closed or already applied"
    key = job_store._job_key(job.company, job.role)
    url = job_store.canonical_job_url(job.job_url)
    for other in job_store.load_jobs():
        if other.id == job.id:
            continue
        same = job_store._job_key(other.company, other.role) == key or (
            url and job_store.canonical_job_url(other.job_url) == url
        )
        if same and (other.status in _SETTLED or any(a.kind == "applied" for a in other.activities)):
            return f"Same company and role already applied on dossier {other.id}"
    return ""


def _handoff_detail(result: dict) -> str:
    def labels(items, fmt):
        return "; ".join(fmt(item) for item in items) or "none"

    lines = [
        f"Ego Lite spaceId: {result.get('spaceId')}",
        f"Form: {result.get('url', '')}",
        "Filled: " + labels(result["filled"], lambda f: f"{f.get('label')} ({f.get('field')})"),
        "Blanks: " + labels(result["blanks"], lambda b: f"{b.get('label')} ({b.get('reason')})"),
        "Free text questions: "
        + labels(result["questions"], lambda q: f"{q.get('label')}{' [required]' if q.get('required') else ''}"),
    ]
    if result.get("notes"):
        lines.append("Notes: " + "; ".join(result["notes"]))
    if result.get("sent_check"):
        lines.append(f"Send check: {result['sent_check']}")
    if result.get("verified_count") is not None:
        lines.append(f"DOM verified fields: {result['verified_count']}")
    if result.get("hallucination_flags"):
        lines.append("Hallucination check FAILED on fields: " + ", ".join(result["hallucination_flags"]))
    if result.get("captcha"):
        lines.append("Captcha on the page: Harsh submits by hand.")
    if result["errors"]:
        lines.append("Errors: " + "; ".join(result["errors"]))
    lines.append("Not submitted. Gmail unchecked, verify before Submit.")
    return "\n".join(lines)


# --- apply URL resolution (Himalayas pages, ?gh_jid / ?ashby_jid embeds) -----------------

RESOLVED_TITLE = "Apply URL resolved"
UNRESOLVED_TITLE = "Apply URL not resolved"
_READ_PAGE_JS = """
const task = await taskSpace(PAYLOAD.space_name);
let out = { resolve_page: 1, html: "", error: "" };
try {
  const page = task.page("p1");
  await page.goto(PAYLOAD.url, { timeout: 30000 });
  await page.waitForFunction(() => !/just a moment/i.test(document.title), undefined, { timeout: 25000 });
  await page.waitForTimeout(1500);
  out.html = await page.evaluate(() => document.documentElement.outerHTML);
} catch (error) {
  out.error = String(error.message || error).slice(0, 200);
}
await task.finish({ keep: [] });
console.log(JSON.stringify(out));
"""


def read_page_in_ego(url: str, *, runner=subprocess.run, timeout: int = 75) -> str:
    """The page HTML as Ego Lite renders it (past a Cloudflare check), read only. Opens one
    TaskSpace, never clicks, and closes it. "" on any failure."""
    payload = {"url": url, "space_name": f"resolve apply {datetime.now(timezone.utc):%Y-%m-%d %H%M%S}"}
    script = f"const PAYLOAD = {json.dumps(payload)};\n{_READ_PAGE_JS}"
    try:
        proc = runner(["ego-browser", "nodejs"], input=script, capture_output=True, text=True, timeout=timeout)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return ""
    for line in (_text(proc.stdout) + "\n" + _text(proc.stderr)).splitlines():
        if line.startswith('{"resolve_page"'):
            try:
                return json.loads(line).get("html") or ""
            except ValueError:
                return ""
    return ""


def resolve_apply_url(
    job_id: str,
    *,
    session: str = "",
    browser: bool = False,
    get=None,
    read_page=None,
    cache: dict | None = None,
) -> dict:
    """Resolve the dossier's board or embed link to the employer's posting and PATCH it onto
    apply_url (field level, never a full PUT) with one activity, so it resolves once. A
    refusal is logged once per link and writes nothing else. Never opens a form."""
    session = session or f"resolve apply {datetime.now():%Y-%m-%d}"
    job = job_store.get_job(job_id)
    if job is None:
        raise LookupError("job not found")
    source = (job.apply_url or job.job_url or "").strip()
    if not resolver.needs_resolve(source):
        return {"status": "skipped", "reason": "apply URL needs no resolution", "url": source,
                "ats": pick_filler(source)}
    if job.status in _SETTLED or any(a.kind == "applied" for a in job.activities):
        return {"status": "skipped", "reason": "Dossier is closed or already applied", "url": source}
    reader = read_page if read_page is not None else (read_page_in_ego if browser else None)
    result = resolver.resolve(source, job.company, job.role, get=get or resolver.ats.http,
                              read_page=reader, cache=cache)
    out = result.as_dict() | {"from": source}
    if result.status == "resolved":
        job_store.patch_job(job_id, {"apply_url": result.url}, reason=RESOLVED_TITLE,
                            activity_kind="research", session=session)
        job_store.add_activity(job_id, JobActivityInput(
            kind="research", title=f"{RESOLVED_TITLE} ({result.ats})", session=session,
            detail=f"From: {source}\nTo: {result.url}\nHow: {result.method}, checked the posting "
                   f"is open and names {job.company} and the role.",
        ))
        out["filler"] = pick_filler(result.url)
    else:
        job_store.add_activity(job_id, JobActivityInput(
            kind="note", title=UNRESOLVED_TITLE, session=session,
            detail=f"From: {source}\nReason: {result.reason}\nTried: {', '.join(result.tried) or 'nothing'}",
            external_id=f"apply-resolve:{job_store.canonical_job_url(source)}:{result.reason[:60]}",
        ))
    return out


def quick_fill(
    job_id: str,
    *,
    session: str = "",
    finish: str = "handoff",
    runner=subprocess.run,
    answers_path: Path | None = None,
    resume_path: Path | None = None,
    resolve_browser: bool = True,
    resolve_get=None,
    resolve_read_page=None,
) -> dict:
    session = session or f"quick fill {datetime.now().strftime('%Y-%m-%d')}"
    job = job_store.get_job(job_id)
    if job is None:
        raise LookupError("job not found")
    url = job.apply_url or job.job_url
    if resolver.needs_resolve(url):
        reason = _already_applied(job)
        if reason:
            raise QuickFillRefused(reason)
        read = resolve_read_page or (
            (lambda page_url: read_page_in_ego(page_url, runner=runner)) if resolve_browser else None
        )
        resolved = resolve_apply_url(job_id, session=session, get=resolve_get, read_page=read)
        if resolved["status"] != "resolved":
            return {"status": "unsupported", "ats": "unsupported", "url": url,
                    "resolve": resolved}
        job = job_store.get_job(job_id)
        url = job.apply_url
    ats = pick_filler(url)
    if ats == "unsupported":
        return {"status": "unsupported", "ats": ats, "url": url}
    reason = _already_applied(job)
    if reason:
        raise QuickFillRefused(reason)
    try:
        job = job_store.claim_pipeline_job(job_id, session, filling=False)
    except ValueError as error:
        raise QuickFillRefused(str(error)) from error

    payload = build_payload(
        job, answers_path=answers_path, resume_path=resume_path, finish=finish
    )
    missing = [key for key, value in payload["fields"].items() if not value]
    result = run_filler(ats, payload, runner=runner)
    if not payload["resume"]:
        result["errors"].append("resume.pdf not found")
    hallucinations = list(result.get("hallucination_flags") or [])
    if hallucinations:
        result["hallucinations"] = hallucinations
        result["ok"] = False
        result["errors"].append(f"DOM verification flagged possible hallucination on: {', '.join(hallucinations)}")
    if payload.get("warnings"):
        result.setdefault("notes", []).extend(payload["warnings"])
    result.update(status="filled" if not result["errors"] else "error", ats=ats, session=session)
    if missing:
        result["missing_answers"] = missing

    job_store.add_activity(
        job_id,
        JobActivityInput(kind="note", title=HANDOFF_TITLE, detail=_handoff_detail(result), session=session),
    )
    if result.get("spaceId") is not None:
        job_store.patch_job(
            job_id,
            {"next_action": NEXT_ACTION.format(space=result["spaceId"])},
            reason="Quick fill handoff",
            session=session,
        )
    return result
