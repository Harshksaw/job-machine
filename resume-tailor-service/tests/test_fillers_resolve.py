"""Apply URL resolution: the Himalayas page parser (saved synthetic fixtures), the public ATS
board search, embed mapping and the redirect trap checks. Every HTTP call is faked."""
import json
from pathlib import Path

import pytest

from app.fillers import resolve as r

FIXTURES = Path(__file__).parent / "fixtures" / "himalayas"
HIM = "https://himalayas.app/companies/acme/jobs/backend-engineer"
UUID = "11111111-2222-3333-4444-555555555555"


def _page(name):
    return (FIXTURES / name).read_text()


def _http(routes):
    calls = []

    def get(method, url):
        calls.append(url)
        for prefix, answer in routes.items():
            if url.startswith(prefix):
                status, body = answer[:2]
                final = answer[2] if len(answer) > 2 else url
                return status, final, body if isinstance(body, str) else json.dumps(body)
        return 404, url, ""
    get.calls = calls
    return get


def _ashby_board(title="Backend Engineer", text="Acme Labs builds tools for teams."):
    return {"jobs": [{"id": UUID, "title": title, "jobUrl": f"https://jobs.ashbyhq.com/acmelabs/{UUID}",
                      "descriptionPlain": text, "location": "Remote"}]}


# Routing

@pytest.mark.parametrize("url,want", [
    (HIM, True),
    (HIM + "?utm_source=api", True),
    ("https://himalayas.app/companies/acme", False),
    ("https://acme.com/careers/job?gh_jid=8910846002", True),
    ("https://acme.com/careers?ashby_jid=" + UUID, True),
    ("https://acme.com/careers?gh_jid=abc", False),
    ("https://job-boards.greenhouse.io/acme/jobs/1?gh_jid=1", False),
    ("https://jobs.ashbyhq.com/acme/" + UUID, False),
    ("", False),
])
def test_needs_resolve(url, want):
    assert r.needs_resolve(url) is want


# The page parser

def test_parses_the_flight_payload_link_and_the_ld_json_company():
    info = r.parse_himalayas(_page("flight_link.html"))
    assert info["links"] == [f"https://jobs.ashbyhq.com/acmelabs/{UUID}"]  # utm stripped, signup link ignored
    assert info["company"] == "Acme Labs" and info["domain"] == "acmelabs.example"
    assert info["title"] == "Backend Engineer" and info["direct_apply"] is False


def test_parses_next_data_first_and_keeps_the_posting_query():
    info = r.parse_himalayas(_page("next_data.html"))
    assert info["links"] == ["https://job-boards.greenhouse.io/acme/jobs/4242?gh_src=abc"]


def test_a_page_with_no_outbound_apply_link():
    info = r.parse_himalayas(_page("no_link.html"))
    assert info["links"] == [] and info["domain"] == "acmehq.example"


def test_a_cloudflare_challenge_is_blocked():
    assert r.blocked(200, _page("challenge.html"))
    assert r.blocked(403, "") and not r.blocked(200, _page("no_link.html"))
    assert r.parse_himalayas(_page("challenge.html"))["links"] == []


# Names and titles

def test_company_and_title_matching():
    assert r.mentions_company("Just Eat Takeaway.com", "Join Just Eat Takeaway, Europe's ...")
    assert r.mentions_company("Semi Analysis", "at SemiAnalysis we")
    assert not r.mentions_company("Fly", "Butterfly Inc is hiring")
    assert r.title_score("Jr DevOps Engineer (100% Remote)", "Junior DevOps Engineer") == 1
    assert r.title_score("Full-Stack Software Engineer - Node.js", "Full Stack Software Engineer, Node.js") == 1
    assert r.title_score("Software Engineer", "Senior Software Engineer") < r.TITLE_MATCH


# Resolution

def test_page_link_is_verified_and_resolved():
    get = _http({HIM: (200, _page("flight_link.html")),
                 "https://api.ashbyhq.com/posting-api/job-board/acmelabs": (200, _ashby_board())})
    res = r.resolve(HIM, "Acme Labs", "Backend Engineer", get=get)
    assert res.status == "resolved" and res.ats == "ashby" and res.method == "page link"
    assert res.url == f"https://jobs.ashbyhq.com/acmelabs/{UUID}"


def test_redirect_trap_to_another_company_is_refused():
    board = _ashby_board(text="Globex builds rockets.")
    get = _http({HIM: (200, _page("flight_link.html")),
                 "https://api.ashbyhq.com/posting-api/job-board/acmelabs": (200, board)})
    res = r.resolve(HIM, "Acme Labs", "Backend Engineer", get=get)
    assert res.status == "failed" and "does not name Acme Labs" in res.reason


def test_page_link_with_another_role_is_refused():
    get = _http({HIM: (200, _page("flight_link.html")),
                 "https://api.ashbyhq.com/posting-api/job-board/acmelabs": (200, _ashby_board(title="Head of Sales"))})
    res = r.resolve(HIM, "Acme Labs", "Backend Engineer", get=get)
    assert res.status == "failed" and "does not match the role" in res.reason


def test_a_company_site_link_that_redirects_off_the_posting_is_refused():
    page = _page("no_link.html").replace(
        '<a href="https://acmehq.example/privacy">Privacy policy</a>',
        '<a href="https://acmehq.example/careers/backend">Apply on company site</a>')
    get = _http({HIM: (200, page),
                 "https://acmehq.example/careers/backend": (200, "<title>Home</title>", "https://www.indeed.com/q-acme")})
    res = r.resolve(HIM, "Acme", "Backend Engineer", get=get)
    assert res.status == "failed" and "redirected to https://www.indeed.com" in res.reason


def test_blocked_page_falls_back_to_the_ats_board_search():
    job = {"id": 77, "title": "Backend Engineer", "company_name": "Acme", "content": "&lt;p&gt;Acme&lt;/p&gt;",
           "absolute_url": "https://acme.example/careers?gh_jid=77", "location": {"name": "Remote"}}
    get = _http({HIM: (403, ""),
                 "https://boards-api.greenhouse.io/v1/boards/acme/jobs/77": (200, job),
                 "https://boards-api.greenhouse.io/v1/boards/acme/jobs": (200, {"jobs": [job]})})
    res = r.resolve(HIM, "Acme", "Backend Engineer", get=get)
    assert res.status == "resolved" and res.method == "ats board search"
    # The company embeds its board, so the Greenhouse form itself is the apply page.
    assert res.url == "https://job-boards.greenhouse.io/embed/job_app?for=acme&token=77"
    assert "page http blocked (403)" in res.tried


def test_browser_reader_runs_only_when_http_is_blocked():
    seen = []
    get = _http({HIM: (200, _page("flight_link.html")),
                 "https://api.ashbyhq.com/posting-api/job-board/acmelabs": (200, _ashby_board())})
    r.resolve(HIM, "Acme Labs", "Backend Engineer", get=get, read_page=lambda u: seen.append(u) or "")
    assert seen == []
    get = _http({HIM: (403, ""), "https://api.ashbyhq.com/posting-api/job-board/acmelabs": (200, _ashby_board())})
    res = r.resolve(HIM, "Acme Labs", "Backend Engineer", get=get,
                    read_page=lambda u: seen.append(u) or _page("flight_link.html"))
    assert seen == [HIM] and res.status == "resolved" and "page browser" in res.tried


def test_same_title_in_two_regions_prefers_the_americas_and_refuses_a_tie():
    def job(n, loc):
        return {"id": n, "title": "Backend Engineer", "company_name": "Acme", "content": "Acme",
                "absolute_url": f"https://job-boards.greenhouse.io/acme/jobs/{n}", "location": {"name": loc}}
    jobs = [job(1, "Home based - EMEA"), job(2, "Home based - Americas")]
    get = _http({HIM: (403, ""), "https://boards-api.greenhouse.io/v1/boards/acme/jobs/2": (200, jobs[1]),
                 "https://boards-api.greenhouse.io/v1/boards/acme/jobs": (200, {"jobs": jobs})})
    assert r.resolve(HIM, "Acme", "Backend Engineer", get=get).url.endswith("/jobs/2")
    tie = [job(1, "Berlin"), job(2, "Paris")]
    get = _http({HIM: (403, ""), "https://boards-api.greenhouse.io/v1/boards/acme/jobs": (200, {"jobs": tie})})
    res = r.resolve(HIM, "Acme", "Backend Engineer", get=get)
    assert res.status == "failed" and "ambiguous" in res.reason


def test_nothing_found_explains_why():
    res = r.resolve(HIM, "Acme", "Backend Engineer", get=_http({HIM: (403, "")}))
    assert res.status == "failed" and "Cloudflare" in res.reason and "acme" in res.reason


# Embeds

def test_gh_jid_embed_maps_to_the_greenhouse_form():
    job = {"id": 8910846002, "title": "Forward Deployed Engineer", "company_name": "Databricks", "content": "",
           "absolute_url": "https://databricks.com/company/careers/job?gh_jid=8910846002"}
    get = _http({"https://boards-api.greenhouse.io/v1/boards/databricks/jobs/8910846002": (200, job)})
    res = r.resolve("https://databricks.com/company/careers/job?gh_jid=8910846002", "Databricks",
                    "Forward Deployed Engineer", get=get)
    assert res.status == "resolved" and res.method == "embed"
    assert res.url == "https://job-boards.greenhouse.io/embed/job_app?for=databricks&token=8910846002"


def test_gh_jid_embed_on_another_companys_board_is_refused():
    job = {"id": 5, "title": "Engineer", "company_name": "Globex", "content": "Globex"}
    get = _http({"https://boards-api.greenhouse.io/v1/boards/acme/jobs/5": (200, job)})
    res = r.resolve("https://acme.com/jobs?gh_jid=5", "Acme", "Engineer", get=get)
    assert res.status == "failed" and "is not Acme" in res.reason


def test_ashby_jid_embed_maps_to_the_hosted_posting():
    get = _http({"https://api.ashbyhq.com/posting-api/job-board/acmelabs": (200, _ashby_board())})
    res = r.resolve(f"https://careers.acmelabs.example/open?ashby_jid={UUID}", "Acme Labs", "Backend Engineer", get=get)
    assert res.status == "resolved" and res.url == f"https://jobs.ashbyhq.com/acmelabs/{UUID}"


def test_embed_without_a_derivable_board_is_unsupported():
    res = r.resolve("https://acme.com/jobs?gh_jid=5", "Acme", "Engineer", get=_http({}))
    assert res.status == "unsupported" and "no greenhouse board slug" in res.reason
