import hashlib
import os
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path
import pypdf
from app.bank import ResumeBank, bank_text_blob
from app.models import Manifest
from app.render_tex import render_tex
from app.errors import PdfCompileError, CannotFitOnePageError
from app.validate import _NUMERIC_RE

FORBIDDEN_TEX_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("shell execution (\\write18)", re.compile(r"\\(?:immediate\s*)?write18\b", re.I)),
    ("file output (\\openout)", re.compile(r"\\openout\b", re.I)),
    ("file input stream (\\openin)", re.compile(r"\\openin\b", re.I)),
    ("stream read (\\read)", re.compile(r"\\read\b", re.I)),
    ("file include (\\include)", re.compile(r"\\include\b", re.I)),
    ("verbatim file read (\\verbatiminput)", re.compile(r"\\verbatiminput\b", re.I)),
    ("listing file read (\\lstinputlisting)", re.compile(r"\\lstinputlisting\b", re.I)),
    ("package import (\\import)", re.compile(r"\\(?:sub)?import\b", re.I)),
    ("path traversal or absolute \\input", re.compile(r"\\input\s*\{?\s*(?:/|~|\.\.)", re.I)),
)

_JD_STOPWORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "are", "you", "your",
    "will", "have", "has", "our", "who", "what", "when", "where", "how", "why",
    "not", "but", "can", "all", "any", "into", "more", "than", "also", "able",
    "work", "working", "team", "teams", "role", "company", "build", "building",
    "experience", "years", "strong", "using", "used", "such", "across", "their",
    "they", "them", "about", "other", "well", "good", "great", "including",
    "skills", "required", "preferred", "plus", "help", "make", "like", "time",
    "new", "one", "two", "high", "must", "should", "would", "could", "being",
    "been", "were", "was", "over", "under", "through", "between", "within",
    "both", "each", "every", "most", "some", "many", "very", "just", "only",
    "own", "part", "join", "looking", "seeking", "software", "engineer",
    "engineering", "developer", "position", "remote", "benefits", "salary",
    "equal", "opportunity", "employer", "please", "apply", "job", "description",
})
_JD_TOKEN_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9.+#-]{2,}\b")
_LATEX_ERR_LINE_RE = re.compile(r"^l\.(\d+)\b")


def sanitize_tex_source(tex_source: str) -> list[str]:
    """Return human-readable safety violations for raw LaTeX source (empty if safe)."""
    violations: list[str] = []
    # Strip LaTeX comments (lines starting with unescaped %) before scanning
    uncommented = "\n".join(re.sub(r"(?<!\\)%.*$", "", line) for line in (tex_source or "").splitlines())
    for label, pattern in FORBIDDEN_TEX_PATTERNS:
        if pattern.search(uncommented):
            violations.append(label)
    return violations


def parse_latex_errors(log_text: str) -> list[dict]:
    """Parse `! <message>` and `l.<line>` blocks from a pdflatex log or stderr/stdout."""
    errors: list[dict] = []
    lines = (log_text or "").splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("!"):
            msg = line[1:].strip()
            err_line: int | None = None
            for j in range(i + 1, min(i + 8, len(lines))):
                m = _LATEX_ERR_LINE_RE.match(lines[j].strip())
                if m:
                    err_line = int(m.group(1))
                    break
                if lines[j].strip().startswith("!"):
                    break
            errors.append({"line": err_line, "message": msg or "LaTeX compile error"})
        i += 1
    if not errors:
        tail = (log_text or "").strip()[-400:] or "pdflatex failed without an error line"
        errors.append({"line": None, "message": tail})
    return errors


def _jd_keywords(jd_text: str, limit: int = 25) -> list[str]:
    if not (jd_text or "").strip():
        return []
    counts: Counter[str] = Counter()
    display: dict[str, str] = {}
    for raw in _JD_TOKEN_RE.findall(jd_text):
        tok = raw.rstrip(".-")
        low = tok.lower()
        if len(low) < 3 or low in _JD_STOPWORDS:
            continue
        counts[low] += 1
        display.setdefault(low, tok)
    return [display[k] for k, _ in counts.most_common(limit)]


def verify_compiled_pdf(pdf_path: Path, bank: ResumeBank, jd_text: str = "") -> dict:
    """Verify page count, ATS Unicode extractability, JD keyword match, and numeric traceability."""
    raw_bytes = pdf_path.read_bytes()
    sha256 = hashlib.sha256(raw_bytes).hexdigest()
    reader = pypdf.PdfReader(str(pdf_path))
    pages = len(reader.pages)
    extracted_text = "\n\n".join((p.extract_text() or "") for p in reader.pages).strip()
    extracted_lower = extracted_text.lower()
    extracted_digits = re.sub(r"\D+", "", extracted_text)

    has_text = len(extracted_text) >= 100
    no_bitmap_garble = "\x88" not in extracted_text and "\ufffd" not in extracted_text
    has_email = bank.contact.email.lower() in extracted_lower if bank.contact.email else True
    phone_digits = re.sub(r"\D+", "", bank.contact.phone)[-7:] if bank.contact.phone else ""
    has_phone = bool(phone_digits) and phone_digits in extracted_digits if phone_digits else True
    name_first = bank.contact.name.split()[0].lower() if bank.contact.name.strip() else ""
    has_name = name_first in extracted_lower if name_first else True
    ats_ok = all((has_text, no_bitmap_garble, has_email, has_phone, has_name))

    keywords = _jd_keywords(jd_text, limit=25)
    jd_matched = [kw for kw in keywords if re.search(rf"\b{re.escape(kw.lower())}\b", extracted_lower)]

    bank_lower = bank_text_blob(bank).lower()
    dates_lower = " ".join([bank.education.date, *(j.dates for j in bank.jobs)]).lower()
    trace_corpus = f"{bank_lower} {dates_lower}"
    contact_digits_blob = re.sub(r"\D+", " ", f"{bank.contact.phone} {bank.contact.location}")
    warnings: list[str] = []
    seen_nums: set[str] = set()
    for num in _NUMERIC_RE.findall(extracted_text):
        low_num = num.lower().strip()
        if not low_num or low_num in seen_nums:
            continue
        seen_nums.add(low_num)
        digits_only = re.sub(r"\D+", "", low_num)
        if digits_only and digits_only in contact_digits_blob:
            continue
        if low_num not in trace_corpus:
            warnings.append(num)
            if len(warnings) >= 10:
                break

    return {
        "pages": pages,
        "one_page_ok": pages == 1,
        "ats_ok": ats_ok,
        "ats_checks": {
            "has_text": has_text,
            "no_bitmap_garble": no_bitmap_garble,
            "has_email": has_email,
            "has_phone": has_phone,
            "has_name": has_name,
        },
        "extracted_text": extracted_text[:12000],
        "untraceable_warnings": warnings,
        "jd_matched": jd_matched[:20],
        "jd_total": len(keywords),
        "pdf_sha256": sha256,
    }


def compile_pdf(tex_source: str, work_dir: Path, cls_path: Path) -> Path:
    issues = sanitize_tex_source(tex_source)
    if issues:
        raise PdfCompileError("Refused unsafe LaTeX command: " + "; ".join(issues))

    work_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy(cls_path, work_dir / "resume.cls")
    tex_file = work_dir / "resume.tex"
    tex_file.write_text(tex_source, encoding="utf-8")

    pdf_path = work_dir / "resume.pdf"
    log_path = work_dir / "resume.log"
    # Remove any stale output from a previous compile attempt in this work_dir so that
    # pdf_path.exists() below is genuine evidence of *this* run's success, not a leftover
    # from an earlier trim iteration that pdflatex failed to overwrite.
    pdf_path.unlink(missing_ok=True)
    log_path.unlink(missing_ok=True)

    env = dict(os.environ)
    texbin = "/Library/TeX/texbin"
    if os.path.isdir(texbin) and texbin not in env.get("PATH", "").split(os.pathsep):
        env["PATH"] = f"{texbin}{os.pathsep}{env.get('PATH', '')}"

    timeout = 30
    result = None
    for _ in range(2):  # twice so hyperref cross-references settle
        try:
            result = subprocess.run(
                ["pdflatex", "-no-shell-escape", "-interaction=nonstopmode", "-halt-on-error", tex_file.name],
                cwd=work_dir,
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
            )
        except subprocess.TimeoutExpired as exc:
            raise PdfCompileError(f"pdflatex timed out after {timeout}s") from exc
        except OSError as exc:
            raise PdfCompileError(f"failed to run pdflatex: {exc}") from exc

    if not pdf_path.exists():
        tail = log_path.read_text(encoding="utf-8", errors="replace")[-3000:] if log_path.exists() else (result.stdout[-3000:] if result else "")
        raise PdfCompileError(tail)
    return pdf_path


def count_pages(pdf_path: Path) -> int:
    reader = pypdf.PdfReader(str(pdf_path))
    return len(reader.pages)


def trim_one_item(manifest: Manifest) -> Manifest | None:
    m = manifest.model_copy(deep=True)

    if m.project_selections:
        m.project_selections.pop()
        return m

    if m.achievement_ids:
        m.achievement_ids.pop()
        return m

    if len(m.skill_ids) > 3:
        m.skill_ids.pop()
        return m

    for job_id in m.job_trim_priority:
        for js in m.job_selections:
            if js.job_id == job_id and len(js.bullet_ids) > 1:
                js.bullet_ids.pop()
                return m

    return None


def render_and_fit(
    manifest: Manifest,
    bank: ResumeBank,
    template_dir: Path,
    cls_path: Path,
    work_dir: Path,
    max_trim_attempts: int = 6,
) -> tuple[Path, Manifest, int]:
    current = manifest
    for _ in range(max_trim_attempts + 1):
        tex_source = render_tex(current, bank, template_dir)
        pdf_path = compile_pdf(tex_source, work_dir, cls_path)
        pages = count_pages(pdf_path)
        if pages <= 1:
            return pdf_path, current, pages
        trimmed = trim_one_item(current)
        if trimmed is None:
            break
        current = trimmed
    raise CannotFitOnePageError(
        f"could not fit resume to one page after {max_trim_attempts} trim attempts"
    )
