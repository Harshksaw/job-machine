"""The outreach draft step updates a contact it already has without crashing."""
from types import SimpleNamespace

from app import job_store, people_store, session_store
from app.models import JobCaptureInput, PersonInput
from app.pipeline.steps_agent import OutreachDraft, OutreachDraftOutput, _finish_outreach_draft


def test_redraft_for_existing_contact_updates_it_to_queued(monkeypatch, tmp_path):
    monkeypatch.setattr(job_store, "STORE_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(people_store, "STORE_PATH", tmp_path / "people.json")
    monkeypatch.setattr(session_store, "STORE_PATH", tmp_path / "sessions.jsonl")
    job, _ = job_store.capture_job(JobCaptureInput(
        company="Acme", role="Backend Engineer", job_url="https://example.com/jobs/1", jd_text="A" * 120))
    saved = people_store.add_person(PersonInput(
        name="Dana Lee", company="Acme", role=job.role, job_id=job.id,
        linkedin_url="https://www.linkedin.com/in/dana", hook="ships the billing API", status="to-reach"))

    ctx = SimpleNamespace(job=job, run=SimpleNamespace(id="run1"))
    out = OutreachDraftOutput(drafts=[OutreachDraft(
        name="Dana Lee", title="Engineer", url="https://www.linkedin.com/in/dana", message="Hi Dana")])
    result = _finish_outreach_draft(out, ctx)

    assert result.output["drafted"] == 1
    updated = people_store.people_for_job(job.id, "Acme", job.role)[0]
    assert updated.id == saved.id
    assert updated.status == "queued"
    assert updated.message == "Hi Dana"
    assert updated.hook == "ships the billing API"
