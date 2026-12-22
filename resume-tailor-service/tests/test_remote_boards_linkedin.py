import importlib.util
import urllib.error
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "remote_boards.py"
spec = importlib.util.spec_from_file_location("remote_boards_li", SCRIPT)
rb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rb)


def _card(job_id, role, company, where):
    return f"""<li><div class="base-card" data-entity-urn="urn:li:jobPosting:{job_id}">
      <h3 class="base-search-card__title">
        {role}
      </h3>
      <h4 class="base-search-card__subtitle"><a class="hidden-nested-link" href="x">
        {company}
      </a></h4>
      <span class="job-search-card__location">
        {where}
      </span><time class="job-search-card__listdate" datetime="2026-12-20">2 days ago</time></div></li>"""


def test_cards_become_remote_rows_with_a_view_link():
    page = _card(111, "Software Engineer", "Acme &amp; Co", "United States") + _card(222, "AI Engineer", "Beta", "Remote")
    rows = rb.parse_linkedin_cards(page, "United States")
    assert [r["company"] for r in rows] == ["Acme & Co", "Beta"]
    assert rows[0]["location"] == "Remote, United States"
    assert rows[1]["location"] == "Remote"
    assert rows[0]["job_url"] == "https://www.linkedin.com/jobs/view/111"
    assert rows[0]["posted"] == "2026-12-20"


def test_a_429_ends_the_crawl_and_keeps_what_came_back():
    full = "".join(_card(i, "Software Engineer", f"Co{i}", "United States") for i in range(10))
    calls = []

    def get(url):
        calls.append(url)
        if len(calls) == 2:
            raise urllib.error.HTTPError(url, 429, "Too Many Requests", {}, None)
        return full

    rows = rb.linkedin(get=get, sleep=lambda s: None)
    assert len(rows) == 10 and len(calls) == 2
