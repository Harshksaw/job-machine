"""Read-only dashboard API.

Mounting this router (and StaticFiles) is a later task — `main.py` is left
untouched here. Tests build their own ``FastAPI()`` and ``include_router`` it.

The join key between an application and a tailored resume is
``safe_slug(company, role)``; when several output dirs share a key the most
recent ``created_at`` wins. ``index_tailored`` is a pure function so it can be
unit-tested against a temp dir. ``OUTPUT_DIR`` is referenced at module level
so tests can monkeypatch it.
"""

import io
import json
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from app import job_store, render, tailor
from app.bank import load_bank
from app.errors import CannotFitOnePageError, ClaudeCliError, PdfCompileError
from app.models import JobActivityInput, Manifest, TailoredResumeMeta
from app.render_tex import render_tex
from app.search import _require_dashboard
from app.slug import safe_slug
from app.validate import validate_manifest

BASE_DIR = Path(__file__).resolve().parent.parent
BANK_PATH = BASE_DIR / "content" / "resume_bank.yaml"
TEMPLATE_DIR = BASE_DIR / "templates"
CLS_PATH = TEMPLATE_DIR / "resume.cls"
OUTPUT_DIR = BASE_DIR / "output"

# Module-level compiler hooks so tests can mock pdflatex deterministically.
_compile_pdf = render.compile_pdf
_render_and_fit = render.render_and_fit

_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")

router = APIRouter()


def index_tailored(output_dir: Path) -> dict[str, str]:
    """Map ``safe_slug(company, role)`` -> output dir name for every dir under
    ``output_dir`` holding a readable ``meta.json``. Most recent ``created_at``
    wins on collisions. Dirs without/with corrupt ``meta.json`` are skipped.
    """
    best: dict[str, tuple[str, str]] = {}  # key -> (dir_name, created_at)
    if not output_dir.is_dir():
        return {}

    for child in sorted(output_dir.iterdir()):
        if not child.is_dir():
            continue
        meta_path = child / "meta.json"
        if not meta_path.is_file():
            continue
        try:
            meta = TailoredResumeMeta.model_validate_json(
                meta_path.read_text(encoding="utf-8")
            )
        except (OSError, ValueError):
            continue  # missing/corrupt/invalid meta.json -> skip, never crash

        key = safe_slug(meta.company, meta.role)
        current = best.get(key)
        if current is None or meta.created_at > current[1]:
            best[key] = (child.name, meta.created_at)

    return {key: dir_name for key, (dir_name, _) in best.items()}


def _resolve_dir(resume_id: str) -> Path:
    """Validate ``resume_id`` and return its dir inside OUTPUT_DIR (400 if not).

    Rejects anything that isn't a single ``[A-Za-z0-9._-]+`` segment or that
    contains ``..``, then confirms the resolved path stays directly under
    OUTPUT_DIR.
    """
    if ".." in resume_id or not _ID_RE.match(resume_id):
        raise HTTPException(status_code=400, detail="invalid tailored resume id")
    base = OUTPUT_DIR.resolve()
    candidate = (base / resume_id).resolve()
    if candidate.parent != base:
        raise HTTPException(status_code=400, detail="invalid tailored resume id")
    return candidate


@router.get(
    "/api/tailored/{resume_id}",
    response_model=TailoredResumeMeta,
    response_model_exclude={"pdf_path"},  # server-absolute path; UI ignores it
)
def get_tailored(resume_id: str) -> TailoredResumeMeta:
    meta_path = _resolve_dir(resume_id) / "meta.json"
    if not meta_path.is_file():
        raise HTTPException(status_code=404, detail="tailored resume not found")
    try:
        return TailoredResumeMeta.model_validate_json(
            meta_path.read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        raise HTTPException(status_code=404, detail="tailored resume not found")


@router.get("/api/tailored/{resume_id}/pdf")
def get_tailored_pdf(resume_id: str) -> FileResponse:
    pdf_path = _resolve_dir(resume_id) / "resume.pdf"
    if not pdf_path.is_file():
        raise HTTPException(status_code=404, detail="tailored resume pdf not found")
    return FileResponse(pdf_path, media_type="application/pdf", headers={"Cache-Control": "no-store"})


class ManifestUpdateRequest(BaseModel):
    manifest: Manifest
    auto_fit: bool = True


class TexUpdateRequest(BaseModel):
    tex: str


class VariationsRequest(BaseModel):
    target_id: str
    current_text: str = ""
    instruction: str = ""


class ApproveTailoredRequest(BaseModel):
    job_id: str | None = None
    session: str = "dashboard"


def _load_meta(work_dir: Path) -> TailoredResumeMeta:
    meta_path = work_dir / "meta.json"
    if not meta_path.is_file():
        raise HTTPException(status_code=404, detail="tailored resume not found")
    try:
        return TailoredResumeMeta.model_validate_json(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise HTTPException(status_code=404, detail="tailored resume not found")


def _save_meta(work_dir: Path, meta: TailoredResumeMeta) -> None:
    meta_path = work_dir / "meta.json"
    tmp = meta_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(meta.model_dump(), indent=2), encoding="utf-8")
    tmp.replace(meta_path)


def _bank_bullet_map(bank) -> dict[str, str]:
    bullets: dict[str, str] = {}
    for job in bank.jobs:
        for b in job.bullets:
            bullets[b.id] = b.text
    for proj in bank.projects:
        for b in proj.bullets:
            bullets[b.id] = b.text
    for b in bank.achievements:
        bullets[b.id] = b.text
    return bullets


def _empty_verification(pages: int = 0) -> dict:
    return {
        "pages": pages,
        "one_page_ok": pages == 1,
        "ats_ok": False,
        "ats_checks": {
            "has_text": False,
            "no_bitmap_garble": False,
            "has_email": False,
            "has_phone": False,
            "has_name": False,
        },
        "extracted_text": "",
        "untraceable_warnings": [],
        "jd_matched": [],
        "jd_total": 0,
        "pdf_sha256": "",
    }


def _workspace_payload(resume_id: str, work_dir: Path, meta: TailoredResumeMeta) -> dict:
    bank = load_bank(BANK_PATH)
    tex_path = work_dir / "resume.tex"
    if not tex_path.is_file():
        tex_text = render_tex(meta.manifest, bank, TEMPLATE_DIR)
        try:
            tex_path.write_text(tex_text, encoding="utf-8")
        except OSError:
            pass
    else:
        tex_text = tex_path.read_text(encoding="utf-8", errors="replace")

    pdf_path = work_dir / "resume.pdf"
    if pdf_path.is_file():
        try:
            verification = render.verify_compiled_pdf(pdf_path, bank, meta.jd_text)
        except Exception:
            verification = _empty_verification(meta.pages)
    else:
        verification = _empty_verification(meta.pages)

    bank_bullets = _bank_bullet_map(bank)
    diffs: list[dict[str, str]] = [
        {"id": "summary", "original": "(generated from bank facts)", "current": meta.manifest.summary}
    ]
    for bid, edited in (meta.manifest.bullet_overrides or {}).items():
        if bid in bank_bullets and edited.strip() != bank_bullets[bid].strip():
            diffs.append({"id": bid, "original": bank_bullets[bid], "current": edited})

    return {
        "resume_id": resume_id,
        "meta": meta.model_dump(exclude={"pdf_path"}),
        "tex": tex_text,
        "verification": verification,
        "diffs": diffs,
    }


@router.get("/api/tailored/{resume_id}/workspace")
def get_tailored_workspace(resume_id: str) -> dict:
    work_dir = _resolve_dir(resume_id)
    meta = _load_meta(work_dir)
    return _workspace_payload(resume_id, work_dir, meta)


@router.put("/api/tailored/{resume_id}/manifest")
def put_tailored_manifest(
    resume_id: str,
    req: ManifestUpdateRequest,
    x_job_machine: str | None = Header(default=None),
) -> dict:
    _require_dashboard(x_job_machine)
    work_dir = _resolve_dir(resume_id)
    meta = _load_meta(work_dir)
    bank = load_bank(BANK_PATH)

    errors = validate_manifest(req.manifest, bank)
    if errors:
        raise HTTPException(status_code=422, detail={"errors": errors})

    try:
        if req.auto_fit:
            pdf_path, final_manifest, pages = _render_and_fit(
                req.manifest, bank, TEMPLATE_DIR, CLS_PATH, work_dir
            )
        else:
            tex_source = render_tex(req.manifest, bank, TEMPLATE_DIR)
            pdf_path = _compile_pdf(tex_source, work_dir, CLS_PATH)
            final_manifest = req.manifest
            pages = render.count_pages(pdf_path)
    except CannotFitOnePageError as exc:
        raise HTTPException(status_code=422, detail={"errors": [{"line": None, "message": str(exc)}]})
    except PdfCompileError as exc:
        raise HTTPException(status_code=422, detail={"errors": render.parse_latex_errors(str(exc))})

    updated = meta.model_copy(update={
        "manifest": final_manifest,
        "pdf_path": str(pdf_path),
        "pages": pages,
        "approved": False,
        "approved_at": None,
        "approved_sha256": "",
        "has_custom_tex": False,
    })
    _save_meta(work_dir, updated)
    return _workspace_payload(resume_id, work_dir, updated)


@router.put("/api/tailored/{resume_id}/tex")
def put_tailored_tex(
    resume_id: str,
    req: TexUpdateRequest,
    x_job_machine: str | None = Header(default=None),
) -> dict:
    _require_dashboard(x_job_machine)
    work_dir = _resolve_dir(resume_id)
    meta = _load_meta(work_dir)

    issues = render.sanitize_tex_source(req.tex)
    if issues:
        raise HTTPException(
            status_code=422,
            detail={"errors": [{"line": None, "message": f"Blocked unsafe LaTeX: {msg}"} for msg in issues]},
        )

    try:
        pdf_path = _compile_pdf(req.tex, work_dir, CLS_PATH)
        pages = render.count_pages(pdf_path)
    except PdfCompileError as exc:
        raise HTTPException(status_code=422, detail={"errors": render.parse_latex_errors(str(exc))})

    updated = meta.model_copy(update={
        "pdf_path": str(pdf_path),
        "pages": pages,
        "approved": False,
        "approved_at": None,
        "approved_sha256": "",
        "has_custom_tex": True,
    })
    _save_meta(work_dir, updated)
    return _workspace_payload(resume_id, work_dir, updated)


@router.post("/api/tailored/{resume_id}/variations")
def post_tailored_variations(
    resume_id: str,
    req: VariationsRequest,
    x_job_machine: str | None = Header(default=None),
) -> dict:
    _require_dashboard(x_job_machine)
    work_dir = _resolve_dir(resume_id)
    meta = _load_meta(work_dir)
    bank = load_bank(BANK_PATH)
    bank_bullets = _bank_bullet_map(bank)

    target_id = (req.target_id or "").strip()
    if target_id == "summary":
        current = req.current_text.strip() or meta.manifest.summary
        selected_refs: list[str] = []
        for js in meta.manifest.job_selections:
            for bid in js.bullet_ids:
                if bid in bank_bullets:
                    selected_refs.append(bank_bullets[bid])
        for ps in meta.manifest.project_selections:
            for bid in ps.bullet_ids:
                if bid in bank_bullets:
                    selected_refs.append(bank_bullets[bid])
        original = "\n".join(selected_refs) or current
    else:
        if target_id not in bank_bullets:
            raise HTTPException(status_code=422, detail=f"unknown bullet_id {target_id!r}")
        original = bank_bullets[target_id]
        current = req.current_text.strip() or (meta.manifest.bullet_overrides or {}).get(target_id) or original

    try:
        variations = tailor.suggest_variations(
            target_id=target_id,
            current_text=current,
            original_bank_text=original,
            jd_text=meta.jd_text,
            company=meta.company,
            role=meta.role,
            bank=bank,
            instruction=req.instruction,
        )
    except ClaudeCliError as exc:
        raise HTTPException(status_code=502, detail=f"model call failed: {exc}")
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=f"variation generation failed: {exc}")

    return {"target_id": target_id, "original": original, "variations": variations}


@router.post("/api/tailored/{resume_id}/approve")
def post_tailored_approve(
    resume_id: str,
    req: ApproveTailoredRequest | None = None,
    x_job_machine: str | None = Header(default=None),
) -> dict:
    _require_dashboard(x_job_machine)
    opts = req or ApproveTailoredRequest()
    work_dir = _resolve_dir(resume_id)
    meta = _load_meta(work_dir)
    pdf_path = work_dir / "resume.pdf"
    if not pdf_path.is_file():
        raise HTTPException(status_code=404, detail="tailored resume pdf not found")

    bank = load_bank(BANK_PATH)
    ver = render.verify_compiled_pdf(pdf_path, bank, meta.jd_text)
    if ver["pages"] != 1:
        raise HTTPException(status_code=422, detail=f"Resume must fit on 1 page before approval (got {ver['pages']})")
    if not ver["ats_ok"]:
        failed = [k for k, ok in ver["ats_checks"].items() if not ok]
        raise HTTPException(status_code=422, detail=f"ATS extraction check failed: {', '.join(failed)}")

    updated = meta.model_copy(update={
        "pages": 1,
        "approved": True,
        "approved_at": datetime.now(timezone.utc).isoformat(),
        "approved_sha256": ver["pdf_sha256"],
    })
    _save_meta(work_dir, updated)

    if opts.job_id and job_store.get_job(opts.job_id) is not None:
        overrides_n = len(updated.manifest.bullet_overrides or {})
        detail = (
            f"Resume ID: {resume_id}\n"
            f"Pages: 1 | ATS checks: OK | SHA-256: {ver['pdf_sha256'][:12]}\n"
            f"Reworded bullets: {overrides_n} | Custom .tex: {'yes' if updated.has_custom_tex else 'no'}"
        )
        job_store.add_activity(
            opts.job_id,
            JobActivityInput(
                kind="decision",
                title="Approved tailored resume PDF",
                detail=detail,
                session=opts.session or "dashboard",
            ),
        )
    return _workspace_payload(resume_id, work_dir, updated)


@router.get("/api/tailored/{resume_id}/overleaf.zip")
def get_overleaf_zip(resume_id: str) -> Response:
    work_dir = _resolve_dir(resume_id)
    meta = _load_meta(work_dir)
    tex_path = work_dir / "resume.tex"
    if not tex_path.is_file():
        bank = load_bank(BANK_PATH)
        tex_source = render_tex(meta.manifest, bank, TEMPLATE_DIR)
    else:
        tex_source = tex_path.read_text(encoding="utf-8", errors="replace")

    cls_file = work_dir / "resume.cls"
    if not cls_file.is_file():
        cls_file = CLS_PATH
    cls_bytes = cls_file.read_bytes()

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("resume.tex", tex_source.encode("utf-8"))
        zf.writestr("resume.cls", cls_bytes)

    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{resume_id}-overleaf.zip"'},
    )


@router.get("/api/resume-bank")
def get_resume_bank() -> dict:
    """Bank jobs/projects/achievements as id+text so the UI can resolve manifest
    IDs. Deliberately excludes contact and education.
    """
    bank = load_bank(BANK_PATH)
    return {
        "jobs": [
            {
                "id": job.id,
                "company": job.company,
                "title": job.title,
                "bullets": [{"id": b.id, "text": b.text} for b in job.bullets],
            }
            for job in bank.jobs
        ],
        "projects": [
            {
                "id": project.id,
                "name": project.name,
                "bullets": [{"id": b.id, "text": b.text} for b in project.bullets],
            }
            for project in bank.projects
        ],
        "achievements": [{"id": b.id, "text": b.text} for b in bank.achievements],
        "skills": [
            {"id": skill.id, "category": skill.category, "items": skill.items}
            for skill in bank.skills
        ],
    }
