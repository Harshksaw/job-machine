"""Standing answers: rules Harsh gave once, applied without a model.

The answers file here is synthetic. No real number or link appears in this test."""
from datetime import date
from types import SimpleNamespace

import pytest

from app import standing_answers as sa

ANSWERS = """# answers

| Label looks like | Answer |
|---|---|
| GitHub | https://github.com/example-user |
| LinkedIn | https://linkedin.com/in/example-user |
| Website, portfolio | https://example.invalid |

## Standing rules (test)

```
salary_small: 70000
salary_small_remote: 60000
salary_large: 100000
salary_currency: USD
cad_per_usd: 1.5
eur_per_usd: 0.9
small_company_max_employees: 200
```

## STILL NEED FROM HARSH
"""


@pytest.fixture
def path(tmp_path):
    p = tmp_path / "PERSONAL-ANSWERS.md"
    p.write_text(ANSWERS)
    return p


def job(**kw):
    base = dict(location="Kelowna, BC", work_mode="onsite", compensation="", jd_text="", company_context="")
    return SimpleNamespace(**{**base, **kw})


def ask(question, path, j=None, **kw):
    return sa.resolve(j or job(), question, answers_path=path, **kw)


def test_sponsorship_is_always_no(path):
    assert ask("Do you require visa sponsorship now or in the future?", path).answer == "No"
    assert ask("Will you require work authorization of any kind?", path).answer == "No"
    assert ask("Do you need sponsorship?", path, options=["Yes", "No"]).answer == "No"


def test_authorization_needs_a_known_country(path):
    both = "Are you legally authorized to work here, and do you need sponsorship?"
    assert ask(both, path) is None
    answer = ask(both, path, job(location="Remote, Canada")).answer
    assert answer.startswith("Yes") and "Canada" in answer and "do not need sponsorship" in answer
    assert ask("Are you authorized to work in the United States?", path).answer == "Yes"


def test_how_did_you_hear(path):
    q = "How did you hear about us?"
    assert ask(q, path).answer == "Company careers page"
    assert ask(q, path, options=["Indeed", "LinkedIn", "Company careers page"]).answer == "Company careers page"
    assert ask(q, path, options=["Indeed", "LinkedIn", "Other"]).answer == "LinkedIn"
    assert ask(q + " (optional)", path).blank
    assert ask(q, path, options=["Indeed", "Glassdoor"]) is None


def test_consent_ticked_but_declarations_stay_with_harsh(path):
    assert ask("I agree that Acme may use this application to consider me for jobs", path).answer == "Yes"
    assert ask("I agree to the privacy policy", path, required=False).blank
    for q in ("Are you subject to a non compete agreement? I agree to disclose",
              "Do you have a relative who works at Acme? I acknowledge",
              "I consent to a background check"):
        assert ask(q, path) is None


def test_salary_by_company_size_and_remote(path):
    q = "What are your salary expectations?"
    assert ask(q, path).answer == "70,000 USD, open to discuss"
    assert ask(q, path, job(work_mode="remote")).answer == "60,000 USD, open to discuss"
    big = job(company_context="Acme has 5,000 employees worldwide")
    assert ask(q, path, big).answer == "100,000 USD, open to discuss"
    assert ask(q, path, job(company_context="a team of 30 people")).answer.startswith("70,000")
    assert ask(q, path, kind="number").answer == "70000"


def test_salary_currency_period_optional_and_band(path):
    assert ask("Expected salary (CAD)?", path, kind="number").answer == "105000"
    assert ask("Salary expectations per month in USD, digits only", path).answer == "5800"
    assert ask("Salary expectations (optional)", path).blank
    banded = job(compensation="$100,000 - $150,000")
    assert ask("Expected salary?", path, banded, kind="number").answer == "120000"
    assert ask("Expected salary (optional)", path, banded, kind="number").answer == "120000"
    assert ask("What is your hourly rate expectation salary?", path) is None


def test_salary_stays_silent_without_the_numbers(tmp_path):
    empty = tmp_path / "none.md"
    empty.write_text("# nothing here\n")
    assert sa.resolve(job(), "What are your salary expectations?", answers_path=empty) is None
    assert sa.resolve(job(), "What are your salary expectations?", answers_path=tmp_path / "missing.md") is None


def test_start_date_is_two_weeks_after_the_next_monday(path):
    sunday = date(2026, 12, 20)
    assert sa.start_date(sunday) == date(2027, 1, 4)
    assert sa.start_date(date(2026, 12, 12)) == date(2026, 12, 28)  # the worked example in PERSONAL-ANSWERS
    assert ask("When can you start?", path, today=sunday).answer == "Monday, January 4, 2027"
    assert ask("Date Available", path, kind="date", today=sunday).answer == "2027-01-04"
    assert ask("How soon can you start?", path, today=sunday).answer == "2 weeks"
    assert ask("What is your notice period?", path) is None
    assert ask("What is your availability for interview times?", path) is None


def test_links_only_for_short_labels(path):
    assert ask("Github URL", path).answer == "https://github.com/example-user"
    assert ask("LinkedIn profile", path).answer == "https://linkedin.com/in/example-user"
    assert ask("Repo URL for your private GitHub puzzle solution shared with the team", path) is None


def test_unrelated_questions_are_left_alone(path):
    assert ask("What are the 3 hardest CI problems you have solved?", path) is None
    assert ask("Pronouns", path) is None


def test_salary_band_ignores_bare_ranges_in_jd_and_detects_local_currency(path):
    q = "Expected salary?"
    noisy = job(jd_text="We serve 20,000 to 50,000 users and handle 100k - 200k daily requests.")
    assert ask(q, path, noisy).answer == "70,000 USD, open to discuss"
    bare_comp = job(compensation="100,000 - 150,000")
    assert ask(q, path, bare_comp, kind="number").answer == "120000"
    jd_currency = job(jd_text="Must know AutoCAD software. Pay: $120,000 - $150,000 USD.")
    assert ask(q, path, jd_currency).answer == "132,000 USD, open to discuss"
    eur = job(jd_text="Compensation: €80,000 - €100,000 per year.")
    assert ask(q, path, eur).answer == "88,000 EUR, open to discuss"
    gbp = job(jd_text="Salary band: £70,000 - £90,000.")
    assert ask(q, path, gbp).answer == "78,000 GBP, open to discuss"


def test_headcount_ignores_users_and_checks_known_big_companies(path):
    q = "What are your salary expectations?"
    small_users = job(jd_text="We are helping 500,000+ people manage their time.")
    assert ask(q, path, small_users).answer == "70,000 USD, open to discuss"
    big_name = job(company="Stripe", company_context="")
    assert ask(q, path, big_name).answer == "100,000 USD, open to discuss"



def test_salary_picks_a_negotiable_option_when_the_form_offers_one(path):
    """Harsh, 2026-12-30: if the form has an open to discuss choice, take it."""
    q = "What are your salary expectations?"
    opts = ["$50,000 - $70,000", "$70,000 - $90,000", "Negotiable / open to discuss"]
    assert ask(q, path, options=opts, kind="select").answer == "Negotiable / open to discuss"
    assert ask(q, path, options=["Under 60k", "Prefer to discuss"], kind="select").answer == "Prefer to discuss"
    banded = job(compensation="$100,000 - $150,000")
    assert ask(q, path, banded, options=opts, kind="select").answer == "Negotiable / open to discuss"
