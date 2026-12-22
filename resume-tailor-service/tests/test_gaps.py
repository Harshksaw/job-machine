"""Gaps queue: collection from handoffs, personal answers, answer save, mark applied.

Every personal value here is synthetic and lives in a temp PERSONAL-ANSWERS file."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import application_kit, fillers, gaps, job_store, session_store
from app.models import (
    ApplicationAnswerInput,
    GeneratedAnswer,
    JobActivityInput,
    JobWorkspaceInput,
)

ASHBY = "https://jobs.ashbyhq.com/acme/11111111-2222-3333-4444-555555555555"
SYNTHETIC = """# answers

| Label looks like | Answer |
|---|---|
| Email | testy@example.invalid |
| LinkedIn | https://linkedin.com/in/testy-example |
| School, university | Sample College |

## STILL NEED FROM HARSH

- [ ] Level:
- [x] Earliest start: Sometime 2099
"""
HEADERS = {"X-Job-Machine": "dashboard"}


@pytest.fixture
def store(monkeypatch, tmp_path):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(session_store, "STORE_PATH", tmp_path / "sessions.jsonl")
    path = tmp_path / "PERSONAL-ANSWERS.md"
    path.write_text(SYNTHETIC)
    monkeypatch.setattr(gaps, "ANSWERS_PATH", path)
    return path


@pytest.fixture
def client(store):
    app = FastAPI()
    app.include_router(gaps.router)
    return TestClient(app)


def _job(**over):
    data = {"company": "Acme", "role": "Software Engineer", "job_url": ASHBY, "status": "ready", "fit_score": 7}
    data.update(over)
    return job_store.add_job(JobWorkspaceInput(**data))


def _handoff(job_id, *, questions=(), blanks=(), space=51):
    result = {
        "spaceId": space, "url": ASHBY + "/application",
        "filled": [{"label": "Email", "field": "email"}],
        "blanks": list(blanks), "questions": list(questions), "errors": [], "captcha": True,
    }
    job_store.add_activity(job_id, JobActivityInput(
        kind="note", title=fillers.HANDOFF_TITLE, detail=fillers._handoff_detail(result), session="quick fill"))


def _row(job_id):
    return next(r for r in gaps.gap_rows() if r["job_id"] == job_id)


# Collection


def test_quick_fill_handoff_becomes_gaps(store):
    job = _job()
    _handoff(job.id, questions=[{"label": "Why Acme?", "required": True},
                                {"label": "Anything else?", "required": False}],
             blanks=[{"label": "Are you 18?", "reason": "voluntary self ID, left blank"},
                     {"label": "Preferred office (pick one)", "reason": "unmatched select"},
                     {"label": "Cover letter file", "reason": "file field left for Harsh"}])
    row = _row(job.id)
    assert row["spaceId"] == "51"
    assert row["apply_url"] == ASHBY + "/application"
    assert row["handoff"]["kind"] == "quick_fill" and row["handoff"]["captcha"] is True
    by_label = {g["label"]: g for g in row["gaps"]}
    assert by_label["Why Acme?"]["kind"] == "free_text" and by_label["Why Acme?"]["required"] is True
    assert by_label["Anything else?"]["required"] is False
    assert by_label["Preferred office (pick one)"]["kind"] == "choice"
    assert by_label["Cover letter file"]["kind"] == "other"
    assert "Are you 18?" not in by_label  # demographic stays blank on purpose


def test_parse_quick_fill_detail_round_trips():
    detail = fillers._handoff_detail({
        "spaceId": 7, "url": "https://x", "filled": [],
        "blanks": [{"label": "Office (Toronto)", "reason": "unmatched radio"}],
        "questions": [{"label": "Why us?", "required": True}], "errors": [],
    })
    parsed = gaps.parse_quick_fill(detail)
    assert parsed["spaceId"] == "7" and parsed["url"] == "https://x"
    assert parsed["blanks"] == [{"label": "Office (Toronto)", "reason": "unmatched radio"}]
    assert parsed["questions"] == [{"label": "Why us?", "required": True}]


def test_agent_handoff_space_and_closed_flag(store):
    job = _job(status="applying", next_action="Browser space 12 was closed to save memory.")
    job_store.add_activity(job.id, JobActivityInput(
        kind="note", title="Form filled, handed off (spaceId 12)", detail="Not submitted."))
    row = _row(job.id)
    assert row["spaceId"] == "12" and row["space_closed"] is True
    assert row["handoff"]["kind"] == "agent"


def test_free_text_draft_comes_from_saved_answers(store):
    job = _job()
    job_store.add_answer(job.id, ApplicationAnswerInput(question="Why do you want to join Acme?",
                                                        answer="I like what Acme builds."))
    _handoff(job.id, questions=[{"label": "Why do you want to join Acme", "required": True}])
    gap = _row(job.id)["gaps"][0]
    assert gap["draft"] == "I like what Acme builds." and gap["source"] == "answers"
    assert gap["errors"] == []


def test_draft_rule_errors_are_reported(store):
    job = _job()
    job_store.add_answer(job.id, ApplicationAnswerInput(question="Why Acme?",
                                                        answer="I am a full-stack builder — truly."))
    _handoff(job.id, questions=[{"label": "Why Acme?", "required": True}])
    errors = _row(job.id)["gaps"][0]["errors"]
    assert any("em dash" in e for e in errors)
    assert any("hyphen" in e.lower() for e in errors)


def test_needs_user_input_answers_are_gaps(store):
    job = _job()
    job_store.add_answer(job.id, ApplicationAnswerInput(
        question="Describe your favourite project", needs_user_input=True, clarification="Pick one"))
    job_store.add_answer(job.id, ApplicationAnswerInput(question="Done one", answer="Fine."))
    row = _row(job.id)
    assert [g["label"] for g in row["gaps"]] == ["Describe your favourite project"]
    assert row["gaps"][0]["note"] == "Pick one"


def test_applied_dossiers_are_left_out(store):
    job = _job()
    _handoff(job.id, questions=[{"label": "Why Acme?", "required": True}])
    job_store.add_activity(job.id, JobActivityInput(kind="applied", title="Submitted"))
    assert all(r["job_id"] != job.id for r in gaps.gap_rows())


def test_rows_sorted_by_fit(store):
    low, high = _job(company="Low", fit_score=6), _job(company="High", fit_score=9)
    for job in (low, high):
        _handoff(job.id, questions=[{"label": "Why?", "required": True}])
    ids = [r["job_id"] for r in gaps.gap_rows()]
    assert ids.index(high.id) < ids.index(low.id)


# Personal gaps


def test_personal_gaps_never_drafted_from_answers_or_llm(store, monkeypatch):
    job = _job()
    # A saved dossier answer for a salary question must not become the draft.
    job_store.add_answer(job.id, ApplicationAnswerInput(question="What are your salary expectations?",
                                                        answer="A made up number"))
    _handoff(job.id, questions=[{"label": "What are your salary expectations?", "required": True},
                                {"label": "Date of birth", "required": True}])
    called = []
    monkeypatch.setattr(application_kit, "generate_answer", lambda *a, **k: called.append(1))
    for gap in _row(job.id)["gaps"]:
        assert gap["kind"] == "personal"
        assert gap["draft"] == ""
        assert gap["note"] == gaps.PERSONAL_NOTE
    assert called == []


def test_personal_gap_drafted_only_from_personal_answers(store):
    job = _job()
    _handoff(job.id, questions=[{"label": "Earliest start", "required": True},
                                {"label": "Email", "required": True}],
             blanks=[{"label": "French level", "reason": "no answer saved for french"}])
    by_label = {g["label"]: g for g in _row(job.id)["gaps"]}
    assert by_label["Earliest start"]["draft"] == "Sometime 2099"
    assert by_label["Earliest start"]["source"] == "personal"
    assert by_label["Email"]["draft"] == "testy@example.invalid"
    assert by_label["French level"]["kind"] == "personal" and by_label["French level"]["draft"] == ""


def test_one_word_row_does_not_match_inside_an_essay(store):
    assert gaps.lookup_personal("Explain your high school performance and university results") == ""
    assert gaps.lookup_personal("University") == "Sample College"


def test_personal_post_appends_and_is_reused(client, store):
    job = _job()
    _handoff(job.id, questions=[{"label": "Desired pay range", "required": True}])
    assert _row(job.id)["gaps"][0]["draft"] == ""
    res = client.post("/api/gaps/personal", headers=HEADERS,
                      json={"label": "Desired pay range", "answer": "Open | flexible", "job_id": job.id})
    assert res.status_code == 200
    text = store.read_text()
    assert gaps.PERSONAL_SECTION in text and "| Desired pay range | Open / flexible |" in text
    assert _row(job.id)["gaps"][0]["draft"] == "Open / flexible"
    # The value never lands on the dossier.
    assert "Open / flexible" not in job_store.get_job(job.id).model_dump_json()
    # A second answer goes into the same table.
    client.post("/api/gaps/personal", headers=HEADERS, json={"label": "Notice period", "answer": "Two weeks"})
    assert store.read_text().count(gaps.PERSONAL_SECTION) == 1


def test_personal_post_needs_header(client):
    assert client.post("/api/gaps/personal", json={"label": "a", "answer": "b"}).status_code == 403


# Answer save


def test_answer_save_patches_one_answer(client, store):
    job = _job(cover_letter="Keep me.")
    job_store.add_answer(job.id, ApplicationAnswerInput(question="Why Acme?", needs_user_input=True))
    job_store.add_answer(job.id, ApplicationAnswerInput(question="Other", answer="Untouched."))
    res = client.post(f"/api/gaps/{job.id}/answer", headers=HEADERS,
                      json={"question": "why  acme?", "answer": "Because the product is fun."})
    assert res.status_code == 200 and res.json()["errors"] == []
    saved = job_store.get_job(job.id)
    assert saved.cover_letter == "Keep me."
    answers = {a.question: a for a in saved.application_answers}
    assert len(answers) == 2
    assert answers["Why Acme?"].answer == "Because the product is fun."
    assert answers["Why Acme?"].needs_user_input is False
    assert answers["Other"].answer == "Untouched."


def test_answer_save_adds_new_and_reports_rule_errors(client, store):
    job = _job()
    res = client.post(f"/api/gaps/{job.id}/answer", headers=HEADERS,
                      json={"question": "Anything else?", "answer": "A human-in-the-loop fan"})
    assert res.status_code == 200 and res.json()["errors"]
    assert job_store.get_job(job.id).application_answers[0].question == "Anything else?"


def test_answer_save_refuses_personal(client, store):
    job = _job()
    res = client.post(f"/api/gaps/{job.id}/answer", headers=HEADERS,
                      json={"question": "Salary expectations", "answer": "lots"})
    assert res.status_code == 422
    assert job_store.get_job(job.id).application_answers == []


def test_draft_endpoint_uses_answers_machinery(client, store, monkeypatch):
    job = _job()
    seen = {}

    def fake(job_arg, bank, question, constraints):
        seen["question"] = question
        return GeneratedAnswer(answer="Short real reply.", source_ids=["x"])

    monkeypatch.setattr(application_kit, "generate_answer", fake)
    monkeypatch.setattr(gaps, "load_bank", lambda path: None)
    res = client.post(f"/api/gaps/{job.id}/draft", headers=HEADERS, json={"question": "Why Acme?"})
    assert res.status_code == 200
    assert res.json() == {"draft": "Short real reply.", "needs_user_input": False, "note": "", "errors": []}
    assert seen["question"] == "Why Acme?"
    assert client.post(f"/api/gaps/{job.id}/draft", headers=HEADERS,
                       json={"question": "Date of birth"}).status_code == 422


# Mark applied


def test_applied_only_with_explicit_confirm(client, store):
    job = _job()
    _handoff(job.id, questions=[{"label": "Why Acme?", "required": True}])
    assert gaps.gap_rows()  # listing never marks anything
    assert job_store.get_job(job.id).status == "ready"
    assert client.post(f"/api/gaps/{job.id}/applied", headers=HEADERS, json={}).status_code == 400
    assert client.post(f"/api/gaps/{job.id}/applied", json={"confirm": True}).status_code == 403
    assert job_store.get_job(job.id).status == "ready"
    res = client.post(f"/api/gaps/{job.id}/applied", headers=HEADERS, json={"confirm": True})
    assert res.status_code == 200 and res.json()["status"] == "applied"
    saved = job_store.get_job(job.id)
    assert saved.status == "applied"
    assert [a.kind for a in saved.activities].count("applied") == 1
    again = client.post(f"/api/gaps/{job.id}/applied", headers=HEADERS, json={"confirm": True})
    assert again.status_code == 409
    assert all(r["job_id"] != job.id for r in gaps.gap_rows())


def test_duplicate_of_applied_dossier_is_flagged(store):
    done = _job(status="applied", job_url="https://example.com/a")
    job = _job(job_url="https://example.com/b")
    _handoff(job.id, questions=[{"label": "Why?", "required": True}])
    assert _row(job.id)["duplicate_of"] == done.id


def test_standing_rule_fills_gap_draft_when_missing_from_personal_table(store):
    job = _job(location="Remote, United States")
    _handoff(
        job.id,
        questions=[{"label": "Do you require visa sponsorship?", "required": True}],
        blanks=[{"label": "How did you hear about us?", "reason": "unmatched select"}],
    )
    by_label = {g["label"]: g for g in _row(job.id)["gaps"]}
    assert by_label["Do you require visa sponsorship?"]["draft"] == "No"
    assert by_label["Do you require visa sponsorship?"]["source"] == "standing"
    assert by_label["How did you hear about us?"]["draft"] == "Company careers page"
    assert by_label["How did you hear about us?"]["source"] == "standing"
    # Existing personal answer wins over standing rule ("Earliest start" is in SYNTHETIC).
    _handoff(job.id, questions=[{"label": "Earliest start", "required": True}])
    earliest = {g["label"]: g for g in _row(job.id)["gaps"]}["Earliest start"]
    assert earliest["draft"] == "Sometime 2099"
    assert earliest["source"] == "personal"


def test_gap_row_reports_canonical_and_approved_tailored_resume_status(store, monkeypatch, tmp_path):
    import hashlib
    import json
    from app import dashboard
    from app.models import JobSelection, Manifest, ProjectSelection, TailoredResumeMeta

    monkeypatch.setattr(dashboard, "OUTPUT_DIR", tmp_path / "output")
    rid = "acme-swe-123456"
    out_dir = dashboard.OUTPUT_DIR / rid
    out_dir.mkdir(parents=True, exist_ok=True)
    pdf = out_dir / "resume.pdf"
    pdf.write_bytes(b"%PDF-1.4 sample")

    def write_meta(approved: bool, pages: int = 1):
        meta = TailoredResumeMeta(
            company="Acme",
            role="SWE",
            jd_text="jd",
            pdf_path=str(pdf),
            manifest=Manifest(
                summary="s",
                job_selections=[JobSelection(job_id="acme", bullet_ids=["b1"])],
                project_selections=[ProjectSelection(project_id="p1", bullet_ids=["pb1"])],
                achievement_ids=[],
                job_trim_priority=["acme"],
            ),
            pages=pages,
            created_at="2026-12-21T00:00:00+00:00",
            approved=approved,
            approved_sha256=hashlib.sha256(pdf.read_bytes()).hexdigest() if approved else "",
        )
        (out_dir / "meta.json").write_text(json.dumps(meta.model_dump()), encoding="utf-8")

    j_canon = _job(job_url="https://example.com/canon")
    _handoff(j_canon.id, questions=[{"label": "Why?", "required": True}])
    assert _row(j_canon.id)["resume_status"]["kind"] == "canonical"

    write_meta(approved=False, pages=2)
    j_draft = _job(job_url="https://example.com/draft", tailored_resume_id=rid)
    _handoff(j_draft.id, questions=[{"label": "Why?", "required": True}])
    rs_draft = _row(j_draft.id)["resume_status"]
    assert rs_draft == {"kind": "tailored_unapproved", "resume_id": rid, "pages": 2, "approved": False}

    write_meta(approved=True, pages=1)
    rs_ok = _row(j_draft.id)["resume_status"]
    assert rs_ok == {"kind": "tailored_approved", "resume_id": rid, "pages": 1, "approved": True}
