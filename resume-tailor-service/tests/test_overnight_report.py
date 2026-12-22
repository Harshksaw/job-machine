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
