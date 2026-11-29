import importlib.util
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path


SCRIPT = Path(__file__).parents[1] / "scripts" / "check_liveness.py"
SPEC = importlib.util.spec_from_file_location("check_liveness", SCRIPT)
assert SPEC and SPEC.loader
liveness = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(liveness)


def test_nightly_deletes_only_explicitly_closed(monkeypatch):
    old = (datetime.now(UTC) - timedelta(days=31)).isoformat()
    jobs = [
        {"id": "closed", "job_url": "https://closed.example/job", "status": "ready", "updated_at": old},
        {"id": "unknown", "job_url": "https://unknown.example/job", "status": "ready", "updated_at": old},
        {"id": "applied", "job_url": "https://applied.example/job", "status": "applied", "updated_at": old},
    ]
    deleted = []

    def api_request(url, *, method="GET"):
        if method == "GET":
            return 200, json.dumps(jobs)
        deleted.append(url)
        return 204, ""

    monkeypatch.setattr(liveness, "_api_request", api_request)
    monkeypatch.setattr(
        liveness,
        "check",
        lambda url, role="": ("closed", "gone") if "closed" in url else ("unknown", "unavailable"),
    )

    report = liveness.run_nightly("http://service", older_than_days=30)

    assert report["results"]["closed"]["action"] == "deleted"
    assert report["results"]["unknown"]["action"] == "retained"
    assert "applied" not in report["results"]
    assert deleted == ["http://service/api/jobs/closed"]


def test_nightly_dry_run_does_not_delete(monkeypatch):
    old = (datetime.now(UTC) - timedelta(days=31)).isoformat()
    monkeypatch.setattr(
        liveness, "_api_request", lambda url, *, method="GET": (200, json.dumps([
            {"id": "closed", "job_url": "https://closed.example/job", "status": "ready", "updated_at": old}
        ])) if method == "GET" else (_ for _ in ()).throw(AssertionError("must not delete"))
    )
    monkeypatch.setattr(liveness, "check", lambda url, role="": ("closed", "gone"))

    report = liveness.run_nightly("http://service", older_than_days=30, dry_run=True)

    assert report["results"]["closed"]["action"] == "would_delete"


def test_liveness_check_preserves_unknown_for_network_error(monkeypatch):
    monkeypatch.setattr(liveness, "_get", lambda url: (0, url, "offline"))

    assert liveness.check("https://boards.greenhouse.io/acme/jobs/123") == (
        "unknown", "greenhouse http 0"
    )


def test_wellfound_bare_url_is_never_closed(monkeypatch):
    calls = []
    monkeypatch.setattr(liveness, "_get", lambda url: calls.append(url) or (404, url, ""))
    monkeypatch.setattr(liveness.time, "sleep", lambda _: None)

    # A bare /jobs/<id> 404s even for live roles, and with no title there is no slug to try.
    assert liveness.check("https://wellfound.com/jobs/4612846")[0] == "unknown"
    assert calls == []
    # With the role title the slug form is checked, and only 410 means closed.
    assert liveness.check("https://wellfound.com/jobs/4612846", "Machine Learning Engineer")[0] == "unknown"
    assert calls == ["https://wellfound.com/jobs/4612846-machine-learning-engineer"]


def test_wellfound_slug_410_is_closed_and_200_is_live(monkeypatch):
    monkeypatch.setattr(liveness.time, "sleep", lambda _: None)
    monkeypatch.setattr(liveness, "_get", lambda url: (410, url, ""))
    assert liveness.check("https://wellfound.com/jobs/1-founding-engineer") == ("closed", "wellfound 410 gone")
    monkeypatch.setattr(liveness, "_get", lambda url: (200, url, ""))
    assert liveness.check("https://wellfound.com/jobs/1-founding-engineer") == ("live", "wellfound 200")
    monkeypatch.setattr(liveness, "_get", lambda url: (429, url, ""))
    assert liveness.check("https://wellfound.com/jobs/1-founding-engineer")[0] == "unknown"


def test_wellfound_slug_ignores_the_company_suffix(monkeypatch):
    assert liveness._wellfound_slug("Founding Frontend Engineer @MathGPT") == "founding-frontend-engineer"
