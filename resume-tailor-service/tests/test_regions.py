import pytest

from app.regions import IN_PERSON_RANK, Classification, classify_location, is_india


@pytest.mark.parametrize(
    "location, tier, region",
    [
        # Tier A: open to Canada, or anywhere.
        ("Canada", "A", "canada"),
        ("Remote - Canada", "A", "canada"),
        ("USA, Canada", "A", "canada"),
        ("North America", "A", "americas"),
        ("Toronto, ON", "A", "canada"),
        ("Americas", "A", "americas"),
        ("Worldwide", "A", "worldwide"),
        ("Anywhere in the World", "A", "worldwide"),
        ("Global", "A", "worldwide"),
        ("Europe, Canada", "A", "canada"),
        ("", "unknown", "unspecified"),
        ("Remote", "unknown", "unspecified"),
        # Tier A2: limited to US, UK, Australia, New Zealand or another non India country.
        ("USA", "A2", "us"),
        ("US", "A2", "us"),
        ("United States", "A2", "us"),
        ("US Only", "A2", "us"),
        ("Remote (U.S.)", "A2", "us"),
        ("US time zones", "unknown", "unspecified"),
        ("United Kingdom", "A2", "uk"),
        ("UK", "A2", "uk"),
        ("London, England", "A2", "uk"),
        ("Belfast, Northern Ireland", "A2", "uk"),
        ("Australia", "A2", "australia"),
        ("New Zealand", "A2", "new zealand"),
        ("NZ", "A2", "new zealand"),
        ("Brazil", "A2", "other"),
        ("LATAM", "A2", "other"),
        ("Latin America", "A2", "other"),
        ("Philippines", "A2", "other"),
        ("UK, Germany", "A2", "uk"),
        ("Australia, New Zealand", "A2", "australia"),
        ("US or Europe", "A2", "us"),
        # Tier E: Europe, last priority but kept.
        ("Europe", "E", "europe"),
        ("EU", "E", "europe"),
        ("EMEA", "E", "europe"),
        ("Germany", "E", "europe"),
        ("Berlin, Germany", "E", "europe"),
        ("Ireland", "E", "europe"),
        ("Netherlands", "E", "europe"),
        ("Switzerland", "E", "europe"),
        ("Norway", "E", "europe"),
        ("Iceland", "E", "europe"),
        ("Liechtenstein", "E", "europe"),
        ("Czechia", "E", "europe"),
        ("Spain, Portugal, Poland", "E", "europe"),
        ("Remote (CET +/- 2 hours)", "unknown", "unspecified"),
    ],
)
def test_classify_location_tiers(location, tier, region):
    result = classify_location(location)
    assert isinstance(result, Classification)
    assert (result.tier, result.region) == (tier, region), location
    assert result.reason == ""


@pytest.mark.parametrize(
    "location",
    ["India", "Bengaluru, India", "Bangalore", "US, India", "Worldwide, India",
     "Canada or India", "Remote - Hyderabad", "Europe, India"],
)
def test_india_is_dropped_even_with_another_match(location):
    result = classify_location(location)
    assert (result.tier, result.reason) == ("drop", "india")


@pytest.mark.parametrize("location", ["Hybrid - London, UK", "On-site, Austin", "Onsite", "Hybrid, Sydney, Australia"])
def test_hybrid_or_onsite_outside_canada_and_the_us_is_dropped(location):
    result = classify_location(location)
    assert (result.tier, result.reason) == ("drop", "not remote")


@pytest.mark.parametrize("location,remote,tier,region", [
    ("Hybrid - Toronto", "Remote - Toronto", "A", "canada"),
    ("Vancouver, British Columbia, Canada (Hybrid)", "Vancouver, British Columbia, Canada (Remote)", "A", "canada"),
    ("On-site, New York, USA", "Remote, New York, USA", "A2", "us"),
])
def test_hybrid_or_onsite_in_canada_or_the_us_is_kept_and_sorts_after_remote(location, remote, tier, region):
    result = classify_location(location)
    assert (result.tier, result.region, result.reason) == (tier, region, "")
    assert result.rank == classify_location(remote).rank + IN_PERSON_RANK


def test_us_match_is_strict():
    # Lowercase "us" in prose is not the United States.
    assert classify_location("Come work with us").region == "other"
    assert classify_location("Join us anywhere").tier == "A"
    # Indiana is a US state, not India.
    assert classify_location("Indianapolis, Indiana").tier != "drop"
    assert not is_india("Indiana")
    assert is_india("Pune, India")


def test_remote_scope_is_read_with_location():
    assert classify_location("Remote", "Canada").tier == "A"
    assert classify_location("Remote", "Germany").tier == "E"
    assert classify_location("Remote", "US, India").reason == "india"


def test_rank_follows_country_order():
    order = ["Canada", "USA", "UK", "Australia", "New Zealand", "Brazil", "Germany"]
    ranks = [classify_location(place).rank for place in order]
    assert ranks == sorted(ranks)
    assert len(set(ranks)) == len(ranks)


@pytest.mark.parametrize("location, description, tier, region, reason", [
    # The company base in the description overrides an open location.
    ("Worldwide", "We are a startup headquartered in Bengaluru, India.", "drop", "", "india"),
    ("Canada", "Acme is an India based fintech.", "drop", "", "india"),
    ("Worldwide", "We are headquartered in Berlin, Germany and hire anywhere.", "E", "europe", ""),
    ("USA", "Our HQ is in Amsterdam.", "E", "europe", ""),
    ("Worldwide", "A Paris-based team building tools.", "E", "europe", ""),
    # No base sentence, or a base outside India and Europe, leaves the location tier alone.
    ("Worldwide", "We build developer tools. Offices in London and Toronto.", "A", "worldwide", ""),
    ("Worldwide", "We are headquartered in London, UK.", "A", "worldwide", ""),
    ("USA", "Based in San Francisco, we sell to India and Europe.", "A2", "us", ""),
    ("Worldwide", "", "A", "worldwide", ""),
    # "X based" names the company only when it describes the company, not its customers.
    ("Canada", "We build tools for India based customers and Berlin-based partners.", "A", "canada", ""),
    ("Worldwide", "We help India-based merchants get paid.", "A", "worldwide", ""),
    ("Worldwide", "We are a Berlin-based AI startup.", "E", "europe", ""),
    ("Worldwide", "Our team is fully remote and Lisbon based.", "E", "europe", ""),
])
def test_company_base_in_description(location, description, tier, region, reason):
    result = classify_location(location, description=description)
    assert (result.tier, result.region, result.reason) == (tier, region, reason)


@pytest.mark.parametrize("location", ["Serbia", "Ukraine", "Remote, Belgrade", "Bosnia and Herzegovina",
                                      "Montenegro", "North Macedonia", "Albania", "Moldova", "Kyiv"])
def test_european_countries_outside_the_eu_are_tier_e(location):
    assert classify_location(location).tier == "E"


def test_a_company_based_in_serbia_is_tier_e():
    assert classify_location("Worldwide", description="A Belgrade-based studio.").tier == "E"


@pytest.mark.parametrize("location, tier, region", [
    # A named exclusion is not an opening: Canada excluded is never Tier A.
    ("Global remote, excluding Canada", "A2", "other"),
    ("Worldwide except Canada", "A2", "other"),
    ("Remote, not open to Canada", "A2", "other"),
    # India excluded is not an India role.
    ("Worldwide, excluding India", "A", "worldwide"),
    ("US, except India", "A2", "us"),
    # Worldwide with one country's work authorization required is that country only.
    ("Worldwide, US work authorization required", "A2", "us"),
    ("Anywhere, must have the right to work in the UK", "A2", "uk"),
    ("Worldwide, Canadian work authorization required", "A", "canada"),
])
def test_exclusions_and_work_authorization_narrow_the_place(location, tier, region):
    where = classify_location(location)
    assert (where.tier, where.region) == (tier, region)


def test_customer_location_is_not_the_company_base():
    assert classify_location("Canada", description="We serve customers based in India.").region == "canada"


def test_bare_remote_is_kept_for_research_without_confirming_canada():
    from app.regions import tag_item
    item = {"location": "Remote"}
    assert tag_item(item).tier == "unknown"
    assert item["open_to_canada"] is None

@pytest.mark.parametrize("scope, region", [
    ("Canada, UK hours", "canada"),
    ("Anywhere in the US", "us"),
    ("North America (US residents only)", "us"),
    ("Worldwide, US work authorization required, UK hours", "us"),
    ("Worldwide, work European hours", "worldwide"),
    ("Must be available during US Eastern business hours", "unspecified"),
])
def test_hiring_location_is_separate_from_team_hours(scope, region):
    assert classify_location("Remote", scope).region == region


def test_reviewed_europe_tier_sorts_by_actual_hiring_scope_before_fit():
    from app.regions import hiring_priority
    scopes = ["Germany", "", "Worldwide", "Canada", "North America"]
    rows = [{"reviewed_tier": "E", "source": "Fantastic Jobs (ats)", "location": "Berlin",
             "discovery_region": {"tier": "E", "remote_scope": scope}} for scope in scopes]
    ranked = sorted(rows, key=lambda row: hiring_priority(row).order)
    assert [row["discovery_region"]["remote_scope"] for row in ranked] == [
        "Canada", "North America", "Worldwide", "Germany", ""]
