"""Quick fill: deterministic basic details on an ATS form through Ego Lite. Never submits.

    pick_filler(url)        -> "ashby" | "greenhouse" | "lever" | "unsupported"
    build_payload(job, ...) -> JSON the browser script reads (values from PERSONAL-ANSWERS.md)
    run_filler(ats, payload) -> parsed result of `ego-browser nodejs` on scripts/<ats>.js
    quick_fill(job_id)      -> gates, claim, fill, one handoff activity, next action

Personal values are read at runtime from the gitignored `docs/PERSONAL-ANSWERS.md` and
only ever travel on the script's stdin. Results name fields, never their values, so the
dossier activity and any log line stay free of personal data. A label the answers file
does not cover is left blank and listed; free text questions are always left for Harsh.
"""
from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from app import job_store
from app.models import JobActivityInput, JobWorkspace

REPO = Path(__file__).resolve().parents[3]
ANSWERS_PATH = REPO / "docs" / "PERSONAL-ANSWERS.md"
RESUME_PATH = REPO / "resume.pdf"
SCRIPTS_DIR = Path(__file__).resolve().parent / "scripts"
SUPPORTED = ("ashby", "greenhouse", "lever")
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
    return "unsupported"


def form_url(ats: str, url: str) -> str:
    """The page that holds the form: Ashby and Lever keep it one segment below the posting."""
    parts = urlsplit(url.strip())
    path = parts.path.rstrip("/")
    suffix = {"ashby": "/application", "lever": "/apply"}.get(ats)
    if suffix and not path.endswith(suffix):
        path += suffix
    return urlunsplit((parts.scheme or "https", parts.netloc, path, parts.query, ""))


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
    resume = resume_path or RESUME_PATH
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H%M%S")
    return {
        "ats": ats,
        "url": form_url(ats, url) if ats != "unsupported" else url,
        "company": job.company,
        "role": job.role,
        "fields": {key: answers.get(key, "") for key in FIELD_KEYS},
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
    for key in ("captcha", "finish", "elapsed_ms"):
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
    if result.get("captcha"):
        lines.append("Captcha on the page: Harsh submits by hand.")
    if result["errors"]:
        lines.append("Errors: " + "; ".join(result["errors"]))
    lines.append("Not submitted. Gmail unchecked, verify before Submit.")
    return "\n".join(lines)


def quick_fill(
    job_id: str,
    *,
    session: str = "",
    finish: str = "handoff",
    runner=subprocess.run,
    answers_path: Path | None = None,
    resume_path: Path | None = None,
) -> dict:
    session = session or f"quick fill {datetime.now().strftime('%Y-%m-%d')}"
    job = job_store.get_job(job_id)
    if job is None:
        raise LookupError("job not found")
    ats = pick_filler(job.apply_url or job.job_url)
    if ats == "unsupported":
        return {"status": "unsupported", "ats": ats, "url": job.apply_url or job.job_url}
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
