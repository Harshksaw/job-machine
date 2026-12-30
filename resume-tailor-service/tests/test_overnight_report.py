import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "overnight_report.py"
spec = importlib.util.spec_from_file_location("overnight_report", SCRIPT)
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)


def test_bank_terms_include_inner_names_and_whole_terms():
    terms = report.bank_terms()
    assert "Kubernetes" in terms and "Go" in terms and "Golang" in terms


def test_gaps_split_into_have_it_and_real_gaps():
    rows = [
        {"company": "A", "role": "SWE", "gaps": ["3+ years of Kubernetes in production", "PHP experience"]},
        {"company": "B", "role": "SWE", "gaps": ["PHP experience", "Deep WordPress core knowledge"]},
    ]
    have, real = report.suggestions(rows, ["Kubernetes", "Go", "React"])
    assert have == [("3+ years of Kubernetes in production", ["Kubernetes"], ["A (SWE)"])]
    assert real[0] == ("PHP experience", ["A (SWE)", "B (SWE)"])


def test_go_does_not_match_inside_other_words():
    assert report.covered_by("Strong Google Cloud skills", ["Go"]) == []
    assert report.covered_by("Experience with Go services", ["Go"]) == ["Go"]


def test_fit_notes_that_are_not_skills_are_left_out():
    rows = [{"company": "C", "role": "SWE", "gaps": [
        "No job description provided", "Located in Canada while the role requires a US location",
        "Company preference is startups", "Nix is not in the ledger"]}]
    have, real = report.suggestions(rows, ["Go"])
    assert have == [] and real == [("Nix is not in the ledger", ["C (SWE)"])]


def test_collect_requests_500_packet_runs_and_skips_deleted_dossiers():
    from datetime import datetime, timedelta, timezone
    import httpx

    now = datetime.now(timezone.utc)
    stamp = now.isoformat()
    seen_params = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/pipeline/runs":
            seen_params.append(dict(request.url.params))
            return httpx.Response(200, json=[
                {"id": "r1", "job_id": "missing-job", "pipeline": "packet", "updated_at": stamp},
            ])
        if request.url.path == "/api/pipeline/runs/r1":
            return httpx.Response(200, json={"id": "r1", "status": "packet_ready", "order": [], "steps": {}})
        if request.url.path == "/api/jobs/missing-job":
            return httpx.Response(404, json={"detail": "not found"})
        return httpx.Response(404)

    with httpx.Client(base_url="http://jm.test", transport=httpx.MockTransport(handler)) as http:
        rows = report.collect(http, now - timedelta(hours=2))

    assert rows == []
    assert seen_params == [{"pipeline": "packet", "limit": "500"}]


def _row(company, role, *, fit=8, score=90, effort="high_touch", drop="", status="packet_ready"):
    from types import SimpleNamespace
    rank = SimpleNamespace(bucket_label="Tier A2", score=score, effort=effort, drop_reason=drop)
    return {"company": company, "role": role, "run_status": status, "fit": fit, "gaps": [],
            "eligible": True, "elig_reason": "", "failed_steps": [], "rank": rank}


def _table(text):
    return [l for l in text.splitlines() if l.startswith("| ") and not l.startswith("| #")]


def test_duplicate_postings_are_listed_once_with_a_count():
    from datetime import datetime, timezone
    rows = [_row("NCC", "AI Software Engineer II (Credit)"),
            _row("ncc", "AI Software Engineer II (Credit)", fit=7, score=85)]
    text = report.render(rows, [], datetime.now(timezone.utc))
    table = _table(text)
    assert len(table) == 1 and "2 dossiers" in table[0]


def test_a_pipe_in_a_name_does_not_shift_the_table():
    from datetime import datetime, timezone
    text = report.render([_row("EA | Risk", "Software Engineer")], [], datetime.now(timezone.utc))
    assert "EA \\| Risk" in _table(text)[0]


def test_filtered_out_roles_leave_the_ranked_table_with_their_reason():
    from datetime import datetime, timezone
    rows = [_row("iHeartMedia", "Software Engineer", fit=7, effort="drop", drop="too_much_experience"),
            _row("Mytra", "Software Engineer", fit=7)]
    text = report.render(rows, [], datetime.now(timezone.utc))
    assert [r for r in _table(text) if "iHeartMedia" in r] == []
    assert "## Filtered out" in text and "iHeartMedia (Software Engineer): too_much_experience" in text


def test_skipped_dossiers_leave_the_ranked_table_with_their_skip_reason():
    from datetime import datetime, timezone
    row = _row("Software Engineer I/II", "Software Engineer I/II")
    row.update(job_status="skipped", skip_reason="Remote Hunter repost")
    text = report.render([row, _row("Mytra", "Software Engineer")], [], datetime.now(timezone.utc))
    assert [r for r in _table(text) if "I/II" in r] == []
    assert "Software Engineer I/II (Software Engineer I/II): skipped, Remote Hunter repost" in text
