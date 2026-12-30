import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "apply_sheets.py"
spec = importlib.util.spec_from_file_location("apply_sheets", SCRIPT)
sheets = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sheets)

TEXT = "built rag pipelines with go and typescript on aws. kubernetes deploys. react front end."


def test_keywords_split_into_on_resume_and_not_on_bank():
    have, missing = sheets.split_keywords(["Go", "RAG pipelines", "PHP", "go", "Laravel framework"], TEXT)
    assert have == ["Go", "RAG pipelines"]
    assert missing == ["PHP", "Laravel framework"]


def test_short_words_do_not_match_inside_other_words():
    assert not sheets.on_bank("Gopher", TEXT)
    assert sheets.on_bank("AWS", TEXT)


def test_sheet_lists_rewording_for_partial_and_gaps_never_as_claims():
    job = {"company": "Acme", "role": "SWE", "fit_score": 8, "status": "ready", "apply_url": "https://x",
           "cover_letter": "Hi Acme.",
           "fit_analysis": {"verdict": "Good fit.", "keywords": ["Go", "PHP"],
                            "evidence": [{"requirement": "Event driven systems", "strength": "partial",
                                          "proof": "Go batch worker"},
                                         {"requirement": "PHP", "strength": "gap"}],
                            "gaps": ["PHP", "Kafka"], "positioning": ["Lead with the RAG work"]}}
    people = [{"name": "Ann", "title": "CTO", "status": "queued", "linkedin_url": "https://li/ann",
               "message": "Hi Ann."}]
    out = sheets.sheet(job, people, TEXT)
    assert "- Go" in out and "Not on the resume bank" in out and "- PHP" in out
    assert '"Event driven systems"' in out
    assert out.count("- PHP") == 2 and "- Kafka" in out  # keyword list once, gap list once
    assert "Hi Acme." in out and "Ann (CTO), queued, https://li/ann" in out and "> Hi Ann." in out
