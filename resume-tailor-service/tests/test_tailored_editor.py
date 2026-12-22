"""Tests for the Overleaf-style LaTeX editor, 5 verification gates, AI variations, and approval gate."""
from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import dashboard, fillers, job_store, render, tailor
from app.bank import load_bank
from app.errors import PdfCompileError
from app.models import (
    JobSelection,
    JobWorkspaceInput,
    Manifest,
    ProjectSelection,
    TailoredResumeMeta,
)
from app.render_tex import render_tex
from app.validate import validate_manifest

FIXTURE_BANK = Path(__file__).parent / "fixtures" / "sample_bank.yaml"
TEMPLATE_DIR = Path(__file__).resolve().parents[1] / "templates"


def _manifest(**over) -> Manifest:
    data = {
        "summary": "Engineer who cut latency 40 percent on a 500 widget/hour pipeline.",
        "job_selections": [JobSelection(job_id="acme", bullet_ids=["acme.bullet.1", "acme.bullet.2"])],
        "project_selections": [ProjectSelection(project_id="widgetizer", bullet_ids=["project.widgetizer.bullet.1"])],
        "achievement_ids": ["achievement.1"],
        "skill_ids": ["skill.languages"],
        "job_trim_priority": ["acme"],
        "bullet_overrides": {},
    }
    data.update(over)
    return Manifest(**data)


def _setup_workspace(monkeypatch, tmp_path: Path) -> tuple[TestClient, Path, str]:
    monkeypatch.setattr(dashboard, "BANK_PATH", FIXTURE_BANK)
    monkeypatch.setattr(dashboard, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")

    resume_id = "acme-swe-deadbeef"
    work_dir = dashboard.OUTPUT_DIR / resume_id
    work_dir.mkdir(parents=True, exist_ok=True)
    pdf_bytes = b"%PDF-1.4 fake-pdf-v1"
    pdf_path = work_dir / "resume.pdf"
    pdf_path.write_bytes(pdf_bytes)
    bank = load_bank(FIXTURE_BANK)
    manifest = _manifest()
    (work_dir / "resume.tex").write_text(render_tex(manifest, bank, TEMPLATE_DIR), encoding="utf-8")

    meta = TailoredResumeMeta(
        company="Acme",
        role="SWE",
        jd_text="Seeking an engineer skilled in widget latency optimization.",
        pdf_path=str(pdf_path),
        manifest=manifest,
        pages=1,
        created_at="2026-12-21T00:00:00+00:00",
    )
    (work_dir / "meta.json").write_text(json.dumps(meta.model_dump(), indent=2), encoding="utf-8")

    def fake_verify(path: Path, _bank, _jd=""):
        raw = path.read_bytes()
        return {
            "pages": 1,
            "one_page_ok": True,
            "ats_ok": True,
            "ats_checks": {
                "has_text": True,
                "no_bitmap_garble": True,
                "has_email": True,
                "has_phone": True,
                "has_name": True,
            },
            "extracted_text": "Jane Doe jane@example.com 555-0100 widget latency pipeline",
            "untraceable_warnings": [],
            "jd_matched": ["widget", "latency"],
            "jd_total": 4,
            "pdf_sha256": hashlib.sha256(raw).hexdigest(),
        }

    def fake_compile(tex_source: str, wdir: Path, cls_path: Path) -> Path:
        issues = render.sanitize_tex_source(tex_source)
        if issues:
            raise PdfCompileError("Refused unsafe LaTeX command: " + "; ".join(issues))
        if "\\badmacro" in tex_source:
            raise PdfCompileError("! Undefined control sequence.\nl.12 \\badmacro\n")
        wdir.mkdir(parents=True, exist_ok=True)
        (wdir / "resume.tex").write_text(tex_source, encoding="utf-8")
        out = wdir / "resume.pdf"
        out.write_bytes(b"%PDF-1.4 compiled-" + tex_source[:24].encode("utf-8"))
        return out

    def fake_render_and_fit(m, b, tdir, cpath, wdir, max_trim_attempts=6):
        tex = render_tex(m, b, tdir)
        out = fake_compile(tex, wdir, cpath)
        return out, m, 1

    monkeypatch.setattr(render, "verify_compiled_pdf", fake_verify)
    monkeypatch.setattr(render, "count_pages", lambda _: 1)
    monkeypatch.setattr(dashboard, "_compile_pdf", fake_compile)
    monkeypatch.setattr(dashboard, "_render_and_fit", fake_render_and_fit)

    app = FastAPI()
    app.include_router(dashboard.router)
    return TestClient(app), work_dir, resume_id


def test_bullet_override_validation_and_latex_emphasis():
    bank = load_bank(FIXTURE_BANK)
    good = _manifest(bullet_overrides={"acme.bullet.1": "Reduced **latency** by 40 percent on **widget** pipeline."})
    assert validate_manifest(good, bank) == []
    tex = render_tex(good, bank, TEMPLATE_DIR)
    assert r"\textbf{latency}" in tex

    bad_num = _manifest(bullet_overrides={"acme.bullet.1": "Reduced latency by 999 percent."})
    assert any("999" in e for e in validate_manifest(bad_num, bank))

    bad_tool = _manifest(bullet_overrides={"acme.bullet.1": "Migrated traffic to QuantumDB."})
    assert any("QuantumDB" in e for e in validate_manifest(bad_tool, bank))

    bad_dash = _manifest(bullet_overrides={"acme.bullet.1": "Cut latency \u2014 fast."})
    assert any("em dash" in e for e in validate_manifest(bad_dash, bank))

    bad_id = _manifest(bullet_overrides={"ghost.bullet.9": "Some text."})
    assert any("unknown override bullet_id" in e for e in validate_manifest(bad_id, bank))


def test_latex_sanitizer_and_error_parser():
    safe = r"\documentclass{resume}\begin{document}\input{glyphtounicode}Hello\end{document}"
    assert render.sanitize_tex_source(safe) == []
    assert render.sanitize_tex_source(r"% \write18{ls} commented out") == []

    for dangerous in (
        r"\write18{whoami}",
        r"\immediate\write18{id}",
        r"\openin\foo=/etc/passwd",
        r"\input{/etc/passwd}",
        r"\input{../../secret.tex}",
        r"\include{other}",
    ):
        assert render.sanitize_tex_source(dangerous), f"should block {dangerous}"

    log = "! Undefined control sequence.\n<recently read> \\foo\nl.42 \\foo bar\n"
    parsed = render.parse_latex_errors(log)
    assert parsed == [{"line": 42, "message": "Undefined control sequence."}]


def test_suggest_variations_filters_untraceable_variants():
    bank = load_bank(FIXTURE_BANK)

    def fake_complete(_prompt: str) -> str:
        return json.dumps({
            "variations": [
                "Cut **latency** by 40 percent on the widget pipeline.",
                "Cut latency by 99 percent using QuantumDB.",
                "Lowered widget pipeline latency by 40 percent.",
            ]
        })

    items = tailor.suggest_variations(
        target_id="acme.bullet.1",
        current_text="Cut latency 40 percent.",
        original_bank_text="Cut latency 40 percent on a widget pipeline.",
        jd_text="Need low latency widget engineers.",
        company="Acme",
        role="SWE",
        bank=bank,
        complete=fake_complete,
    )
    assert len(items) == 2
    assert all(item["valid"] for item in items)
    assert all("99" not in item["text"] and "QuantumDB" not in item["text"] for item in items)


def test_workspace_routes_approve_zip_and_quick_fill_gate(monkeypatch, tmp_path):
    client, work_dir, resume_id = _setup_workspace(monkeypatch, tmp_path)
    headers = {"X-Job-Machine": "dashboard"}

    # Mutating routes require dashboard header
    assert client.put(f"/api/tailored/{resume_id}/tex", json={"tex": "x"}).status_code == 403

    # Workspace loads cleanly
    ws = client.get(f"/api/tailored/{resume_id}/workspace")
    assert ws.status_code == 200
    body = ws.json()
    assert body["verification"]["pages"] == 1
    assert body["verification"]["ats_ok"] is True

    # Unsafe TeX blocked with 422
    bad_tex = client.put(f"/api/tailored/{resume_id}/tex", headers=headers, json={"tex": r"\write18{id}"})
    assert bad_tex.status_code == 422

    # Compile error returns structured line number
    err_tex = client.put(f"/api/tailored/{resume_id}/tex", headers=headers, json={"tex": r"\badmacro"})
    assert err_tex.status_code == 422
    assert err_tex.json()["detail"]["errors"][0]["line"] == 12

    # Valid raw TeX compiles and marks has_custom_tex=True, approved=False
    ok_tex = client.put(f"/api/tailored/{resume_id}/tex", headers=headers, json={"tex": r"\documentclass{resume}\begin{document}Hi\end{document}"})
    assert ok_tex.status_code == 200
    assert ok_tex.json()["meta"]["has_custom_tex"] is True
    assert ok_tex.json()["meta"]["approved"] is False

    # Approval logs activity on dossier and stamps SHA-256
    job = job_store.add_job(JobWorkspaceInput(
        company="Acme", role="SWE", job_url="https://jobs.ashbyhq.com/acme/11111111-2222-3333-4444-555555555555",
        tailored_resume_id=resume_id, status="ready",
    ))

    # Before approval, Quick Fill must NOT use tailored PDF
    assert fillers._approved_tailored_pdf(job) is None

    approved = client.post(f"/api/tailored/{resume_id}/approve", headers=headers, json={"job_id": job.id})
    assert approved.status_code == 200
    assert approved.json()["meta"]["approved"] is True
    assert any(a.title == "Approved tailored resume PDF" for a in job_store.get_job(job.id).activities)

    # After approval with intact SHA-256, Quick Fill uses tailored PDF
    assert fillers._approved_tailored_pdf(job) == (work_dir / "resume.pdf").resolve()

    # Tampering with PDF bytes invalidates SHA-256 gate immediately
    (work_dir / "resume.pdf").write_bytes(b"%PDF-1.4 tampered")
    assert fillers._approved_tailored_pdf(job) is None

    # Overleaf zip contains resume.tex + resume.cls
    z = client.get(f"/api/tailored/{resume_id}/overleaf.zip")
    assert z.status_code == 200 and z.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(z.content)) as zf:
        assert set(zf.namelist()) == {"resume.tex", "resume.cls"}

    # Manifest edit resets approved=False and refuses approval when pages != 1
    upd = _manifest(bullet_overrides={"acme.bullet.1": "Cut **latency** 40 percent."})
    m_res = client.put(f"/api/tailored/{resume_id}/manifest", headers=headers, json={"manifest": upd.model_dump(), "auto_fit": True})
    assert m_res.status_code == 200
    assert m_res.json()["meta"]["approved"] is False
    assert m_res.json()["meta"]["has_custom_tex"] is False

    monkeypatch.setattr(render, "verify_compiled_pdf", lambda p, b, j="": {"pages": 2, "one_page_ok": False, "ats_ok": True, "ats_checks": {}, "extracted_text": "", "untraceable_warnings": [], "jd_matched": [], "jd_total": 0, "pdf_sha256": "abc"})
    refused = client.post(f"/api/tailored/{resume_id}/approve", headers=headers, json={"job_id": job.id})
    assert refused.status_code == 422
    assert "1 page" in refused.json()["detail"]
