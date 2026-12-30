import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "email_autosend.py"
spec = importlib.util.spec_from_file_location("email_autosend", SCRIPT)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

JOB = {"id": "j1", "status": "ready", "company": "OpenBuilder", "priority": "", "company_context": "", "notes": ""}
PERSON = {"id": "p1", "name": "Paul Li", "email": "paul@theopenbuilder.com"}


def _draft(**kw):
    d = {"id": "d1", "to": ["paul@theopenbuilder.com"], "body": "Hi Paul,\n\nQuestion.\n\nHarsh", "person_id": "p1"}
    d.update(kw)
    return d


def test_good_draft_passes():
    assert mod.check(_draft(), JOB, PERSON, set()) == ""


def test_mismatched_address_is_skipped():
    person = {"name": "James Yurkovich", "email": "eglass@buckinstitute.org"}
    draft = _draft(to=["eglass@buckinstitute.org"], body="Hi James,\n\nx")
    assert "match" in mod.check(draft, JOB, person, set())


def test_literal_backslash_n_and_greeting_and_repeat_and_edu():
    assert "backslash" in mod.check(_draft(body="Hi Paul,\\n\\nx"), JOB, PERSON, set())
    assert "greeting" in mod.check(_draft(body="Hello there"), JOB, PERSON, set())
    assert "already" in mod.check(_draft(), JOB, PERSON, {"theopenbuilder.com"})
    edu = {"name": "Richard Pink", "email": "richard.pink@rochester.edu"}
    assert "university" in mod.check(_draft(to=["richard.pink@rochester.edu"], body="Hi Richard,\n\nx"), JOB, edu, set())
    assert "status" in mod.check(_draft(), {**JOB, "status": "skipped"}, PERSON, set())


def test_name_matching():
    assert mod.email_matches_name("mhumelsine@isf.com", "Michael Humelsine")
    assert mod.email_matches_name("nasr@sarj.ai", "Nasr Maswood")
    assert not mod.email_matches_name("careers@sarj.ai", "Nasr Maswood")


def test_draft_model_turns_literal_backslash_n_into_line_breaks():
    from app.pipeline.steps_agent import ColdEmailDraft

    d = ColdEmailDraft(name="Paul Li", title="Cofounder", to="paul@x.com", subject="Hi", body="Hi Paul,\\n\\nA question.\\n\\nHarsh", note="n")
    assert "\\n" not in d.body and d.body.count("\n") == 4


def test_clean_body_drops_repeated_subject_and_fixes_breaks():
    body = mod.clean_body("Junior Dev at Acquill\n\nHi Richard, question.\\n\\nHarsh", "Junior Dev at Acquill")
    assert body.startswith("Hi Richard,") and "\\n" not in body


def test_free_mail_domain_does_not_block_other_companies():
    person = {"name": "Richard Gao", "email": "richgao547@gmail.com"}
    draft = _draft(to=["richgao547@gmail.com"], body="Hi Richard,\n\nx")
    assert mod.check(draft, JOB, person, {"gmail.com"}) == ""


def test_unsupported_scale_claims_are_caught():
    from scripts.email_autosend import unsupported_scale
    assert unsupported_scale("I built a platform serving thousands of daily active users.")
    assert unsupported_scale("It handled 5,000 users a day.")
    assert unsupported_scale("used by hundreds of staff")
    assert not unsupported_scale("campaigns across 30K+ users")
    assert not unsupported_scale("I built the retrieval layer for OC Connect.")
