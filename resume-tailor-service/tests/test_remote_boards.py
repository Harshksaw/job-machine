import importlib.util
import json
import shutil
import subprocess
from pathlib import Path

import pytest

SERVICE = Path(__file__).resolve().parents[1]
SCRIPT = SERVICE / "scripts" / "remote_boards.py"
spec = importlib.util.spec_from_file_location("remote_boards", SCRIPT)
remote_boards = importlib.util.module_from_spec(spec)
spec.loader.exec_module(remote_boards)

JD = "Build and ship product features. " * 20  # over the 300 character floor


def _row(location, role="Software Engineer", company="Acme", url=None, posted="2026-11-20"):
    return {
        "source": "Test", "company": company, "role": role,
        "job_url": url or f"https://example.com/{company}/{location or 'none'}",
        "location": location, "seniority": "", "salary": "", "posted": posted, "jd_text": JD,
    }


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(url):
        raise AssertionError(f"network call in a test: {url}")
    monkeypatch.setattr(remote_boards, "fetch_json", refuse)
    monkeypatch.setattr(remote_boards.time, "sleep", lambda _: None)


def test_himalayas_and_jobicy_do_not_filter_to_canada_server_side(monkeypatch):
    urls = []

    def fake(url):
        urls.append(url)
        return {"jobs": []}
    monkeypatch.setattr(remote_boards, "fetch_json", fake)
    remote_boards.himalayas()
    remote_boards.jobicy()
    assert any("himalayas.app" in u for u in urls)
    assert any("jobicy.com" in u for u in urls)
    assert not [u for u in urls if "country=" in u.lower() or "geo=" in u.lower()]


def test_himalayas_reads_location_objects_and_strings(monkeypatch):
    jobs = [
        {"guid": "g1", "title": "Software Engineer", "companyName": "A",
         "locationRestrictions": [{"name": "United Kingdom"}, {"name": "Germany"}]},
        {"guid": "g2", "title": "Developer", "companyName": "B", "locationRestrictions": ["Canada"]},
        {"guid": "g3", "title": "Developer", "companyName": "C", "locationRestrictions": []},
    ]
    calls = []

    def fake(url):
        calls.append(url)
        return {"jobs": jobs if len(calls) == 1 else []}
    monkeypatch.setattr(remote_boards, "fetch_json", fake)
    rows = remote_boards.himalayas()
    assert [r["location"] for r in rows] == ["United Kingdom, Germany", "Canada", "Worldwide"]


def test_harvest_tiers_every_row_and_counts_per_source():
    rows = {
        "Board1": [
            _row("US, Canada", company="UsCan"),
            _row("Canada", company="CanOnly"),
            _row("USA", company="Usa"),
            _row("Germany", company="Ger"),
            _row("US, India", company="Ind"),
            _row("Worldwide", role="Senior Software Engineer", company="Sen"),
            _row("Worldwide", company="Canonical"),
        ],
        "Board2": [
            _row("New Zealand", company="Nzl"),
            _row("Worldwide", company="Wld", posted="2020-01-01"),
        ],
    }
    sources = [(name, (lambda got=got: got)) for name, got in rows.items()]
    kept, summary = remote_boards.harvest(sources, since="2026-11-01", known_jobs=[])

    assert [(r["company"], r["tier"], r["region"]) for r in kept] == [
        ("UsCan", "A", "us"), ("Usa", "A2", "us"), ("Nzl", "A2", "new zealand"), ("Ger", "E", "europe"),
    ]
    assert set(summary) == {"run_at", "sources"}
    assert summary["sources"]["Board1"] == {
        "fetched": 7, "kept": {"A": 1, "A2": 1, "E": 1, "unknown": 0},
        "dropped": {"canada only": 1, "india": 1, "title": 1, "blocked company": 1},
    }
    assert summary["sources"]["Board2"] == {
        "fetched": 2, "kept": {"A": 0, "A2": 1, "E": 0, "unknown": 0}, "dropped": {"stale": 1},
    }


def test_harvest_records_a_failed_board_and_keeps_going():
    def broken():
        raise RuntimeError("HTTP 500")
    kept, summary = remote_boards.harvest(
        [("Dead", broken), ("Live", lambda: [_row("Worldwide")])], since="2026-11-01", known_jobs=[])
    assert len(kept) == 1
    assert summary["sources"]["Dead"]["fetched"] == 0
    assert "HTTP 500" in summary["sources"]["Dead"]["error"]


def test_main_writes_output_and_summary_to_data_by_default(tmp_path, monkeypatch, capsys):
    out = tmp_path / "data" / "remote_candidates.json"
    monkeypatch.setattr(remote_boards, "DEFAULT_OUT", out)
    monkeypatch.setattr(remote_boards, "SOURCES", (("Only", lambda: [_row("UK", posted="")]),))
    monkeypatch.setattr(remote_boards, "load_jobs", lambda: [])
    remote_boards.main([])

    rows = json.loads(out.read_text())
    assert [(r["tier"], r["region"]) for r in rows] == [("A2", "uk")]
    summary = json.loads(remote_boards.summary_path(out).read_text())
    assert summary["sources"]["Only"]["kept"] == {"A": 0, "A2": 1, "E": 0, "unknown": 0}
    assert "Only: fetched 1" in capsys.readouterr().err


def test_default_output_lives_in_the_gitignored_data_folder():
    assert remote_boards.DEFAULT_OUT == SERVICE / "data" / "remote_candidates.json"


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
@pytest.mark.parametrize("path", [
    "resume-tailor-service/data/remote_candidates.json",
    "resume-tailor-service/data/remote_candidates.summary.json",
    "remote_candidates.json",
    "remote_candidates.summary.json",
    "resume-tailor-service/remote_candidates.json",
    "resume-tailor-service/remote_candidates.summary.json",
])
def test_harvest_outputs_are_gitignored(path):
    repo = SERVICE.parent
    result = subprocess.run(["git", "check-ignore", "-q", "--no-index", path], cwd=repo)
    assert result.returncode == 0, f"{path} is not gitignored"


def test_harvest_reads_company_base_from_the_description():
    india = _row("Worldwide", company="Ind")
    india["jd_text"] = "We are headquartered in Pune, India. " + JD
    europe = _row("Worldwide", company="Eur")
    europe["jd_text"] = "We are a Berlin-based startup. " + JD
    kept, summary = remote_boards.harvest([("B", lambda: [india, europe])], since="2026-11-01", known_jobs=[])
    assert [(r["company"], r["tier"]) for r in kept] == [("Eur", "E")]
    assert summary["sources"]["B"]["dropped"] == {"india": 1}


def test_internal_tools_and_distinct_specializations_survive_a_thin_feed():
    rows = [_row("Worldwide", role=f"Software Engineer ({team})", url=f"https://example.com/{i}")
            for i, team in enumerate(("Internal Tools", "Mobile"))]
    for row in rows:
        row.update(seniority="Senior", jd_text="See employer listing")
    kept, _ = remote_boards.harvest([("Board", lambda: rows)], since="2026-01-01", known_jobs=[])
    assert [row["role"] for row in kept] == [row["role"] for row in rows]
    assert all(row["needs_full_jd"] for row in kept)


def test_linkedin_removed_from_default_sources():
    names = [name for name, _ in remote_boards.SOURCES]
    assert "LinkedIn" not in names
    assert "Workable" in names
    assert "Hacker News" in names
    assert "We Work Remotely" in names


def test_workable_hn_and_wwr_parsers(monkeypatch):
    monkeypatch.setattr(remote_boards, "fetch_json", lambda url: (
        {"jobs": [{
            "id": "w1", "title": "Software Engineer",
            "company": {"title": "Acme"}, "url": "https://jobs.workable.com/view/w1",
            "locations": ["TELECOMMUTE", "United States"],
            "location": {"countryName": "United States"},
            "created": "2026-12-20T00:00:00Z",
            "description": "<p>Build backend services.</p>",
        }]} if "workable.com" in url else
        {"hits": [{"objectID": "999"}]} if "search_by_date" in url else
        {"children": [{
            "id": 123, "created_at": "2026-12-01T17:00:00Z",
            "text": "BetaCo | Full Stack Engineer | REMOTE (US/Canada)<p>Apply at https://betaco.example/jobs/1</p>",
        }]}
    ))
    monkeypatch.setattr(remote_boards, "fetch_text", lambda url: """<?xml version="1.0"?>
        <rss><channel>
          <item>
            <title>Proxify AB: Senior Python Dev</title>
            <region>Anywhere in the World</region>
            <guid>https://weworkremotely.com/remote-jobs/proxify</guid>
            <description>&lt;p&gt;Skip marketplace&lt;/p&gt;</description>
          </item>
          <item>
            <title>GammaCo: Backend Engineer</title>
            <region>Anywhere in the World</region>
            <pubDate>Wed, 30 Dec 2026 11:57:29 +0000</pubDate>
            <guid>https://weworkremotely.com/remote-jobs/gammaco-backend?utm_source=rss</guid>
            <description>&lt;p&gt;Ship APIs.&lt;/p&gt;</description>
          </item>
        </channel></rss>""")

    w_rows = remote_boards.workable()
    assert len(w_rows) == 1 and w_rows[0]["company"] == "Acme" and w_rows[0]["location"] == "United States"

    hn_rows = remote_boards.hacker_news()
    assert len(hn_rows) == 1 and hn_rows[0]["company"] == "BetaCo" and hn_rows[0]["job_url"] == "https://betaco.example/jobs/1"

    wwr_rows = remote_boards.we_work_remotely()
    assert len(wwr_rows) == 1 and wwr_rows[0]["company"] == "GammaCo" and "?utm_" not in wwr_rows[0]["job_url"]
