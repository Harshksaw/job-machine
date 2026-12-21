"""Tests for zero-token ATS form schema and compensation extraction."""
import json

from app.pipeline import ats


class FakeHttp:
    def __init__(self, routes):
        self.routes = dict(routes)
        self.calls = []

    def __call__(self, method, url):
        self.calls.append((method, url))
        if (method, url) in self.routes:
            return self.routes[(method, url)]
        if url in self.routes:
            return self.routes[url]
        return 404, url, ""


GH_URL = "https://boards.greenhouse.io/acme/jobs/4012345"
GH_API = "https://boards-api.greenhouse.io/v1/boards/acme/jobs/4012345"
ASHBY_ID = "11111111-2222-3333-4444-555555555555"
ASHBY_URL = f"https://jobs.ashbyhq.com/acme/{ASHBY_ID}"
ASHBY_API = "https://api.ashbyhq.com/posting-api/job-board/acme"
LEVER_ID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
LEVER_URL = f"https://jobs.lever.co/acme/{LEVER_ID}"
LEVER_API = f"https://api.lever.co/v0/postings/acme/{LEVER_ID}"


def test_greenhouse_extracts_questions_and_compensation_skipping_hidden_and_compliance():
    payload = {
        "content": "<p>Build backend systems.</p>",
        "pay_input_ranges": [{"min_cents": 12000000, "max_cents": 16000000, "currency_type": "USD"}],
        "questions": [
            {"label": "First Name", "required": True, "fields": [{"name": "first_name", "type": "input_text"}]},
            {"label": "Email", "required": True, "fields": [{"name": "email", "type": "input_text"}]},
            {"label": "Phone", "required": False, "fields": [{"name": "phone", "type": "input_text"}]},
            {"label": "LinkedIn Profile", "required": False, "fields": [{"name": "q_1", "type": "input_text"}]},
            {"label": "Why Acme?", "required": True, "fields": [{"name": "q_2", "type": "textarea"}]},
            {"label": "Resume/CV", "required": True, "fields": [{"name": "resume", "type": "input_file"}]},
            {
                "label": "Do you require sponsorship?",
                "required": True,
                "fields": [
                    {
                        "name": "q_3",
                        "type": "multi_value_single_select",
                        "values": [{"label": "Yes"}, {"label": "No"}],
                    }
                ],
            },
            {
                "label": "Regions",
                "required": False,
                "fields": [
                    {
                        "name": "q_4",
                        "type": "multi_value_multi_select",
                        "values": [{"label": "US"}, {"label": "Canada"}],
                    }
                ],
            },
            {"label": "Hidden tracker", "required": False, "fields": [{"name": "h", "type": "input_hidden"}]},
        ],
        "location_questions": [
            {"label": "City", "required": True, "fields": [{"name": "city", "type": "input_text"}]}
        ],
        "compliance": [{"description": "EEOC"}],
        "demographic_questions": {"questions": [{"label": "Gender"}]},
    }
    http = FakeHttp({f"{GH_API}?questions=true": (200, f"{GH_API}?questions=true", json.dumps(payload))})
    details = ats.fetch_details(GH_URL, http)
    assert details.kind == "greenhouse"
    assert details.compensation == "$120,000 - $160,000 USD"
    by_label = {f.label: f for f in details.form_fields}
    assert by_label["First Name"].kind == "text" and by_label["First Name"].required
    assert by_label["Email"].kind == "email"
    assert by_label["Phone"].kind == "phone"
    assert by_label["LinkedIn Profile"].kind == "url"
    assert by_label["Why Acme?"].kind == "textarea"
    assert by_label["Resume/CV"].kind == "file"
    assert by_label["Do you require sponsorship?"].kind == "select"
    assert by_label["Do you require sponsorship?"].options == ["Yes", "No"]
    assert by_label["Regions"].kind == "checkbox" and by_label["Regions"].options == ["US", "Canada"]
    assert "City" in by_label
    assert "Hidden tracker" not in by_label
    assert "Gender" not in by_label


def test_greenhouse_falls_back_to_base_endpoint_when_questions_param_fails():
    payload = {"content": "<p>Fallback posting.</p>"}
    http = FakeHttp({GH_API: (200, GH_API, json.dumps(payload))})
    details = ats.fetch_details(GH_URL, http)
    assert details.description == "Fallback posting."
    assert details.form_fields == ()
    assert [u for _, u in http.calls] == [f"{GH_API}?questions=true", GH_API]


def test_ashby_compensation_fallback_and_appdata_form_extraction():
    board = {
        "jobs": [
            {
                "id": ASHBY_ID,
                "descriptionPlain": "Ashby role description.",
                "compensation": {"compensationTierSummary": "$140K – $180K USD"},
            }
        ]
    }
    app_data = {
        "posting": {
            "applicationForm": {
                "sections": [
                    {
                        "fieldEntries": [
                            {"isRequired": True, "field": {"title": "Name", "type": "String", "path": "_systemfield_name"}},
                            {"isRequired": True, "field": {"title": "Email", "type": "Email", "path": "_systemfield_email"}},
                            {"isRequired": False, "field": {"title": "Resume", "type": "File"}},
                            {"isRequired": True, "field": {"title": "Note with {braces}", "type": "LongText"}},
                            {
                                "isRequired": True,
                                "field": {
                                    "title": "Work mode",
                                    "type": "ValueSelect",
                                    "selectableValues": [{"label": "Remote"}, {"label": "Hybrid"}],
                                },
                            },
                            {"isRequired": False, "field": {"title": "Needs sponsorship?", "type": "Boolean"}},
                            {"isRequired": False, "field": {"title": "Start date", "type": "Date"}},
                            {"isRequired": False, "field": {"title": "Years", "type": "Number"}},
                            {"isHidden": True, "field": {"title": "Internal", "type": "String"}},
                        ]
                    }
                ]
            }
        }
    }
    html_page = f"<html><script>window.__appData = {json.dumps(app_data)};</script></html>"
    http = FakeHttp({
        f"{ASHBY_API}?includeCompensation=true": (200, f"{ASHBY_API}?includeCompensation=true", json.dumps(board)),
        f"{ASHBY_URL}/application": (200, f"{ASHBY_URL}/application", html_page),
    })
    details = ats.fetch_details(ASHBY_URL, http, include_form=True)
    assert details.compensation == "$140K - $180K USD"
    by_label = {f.label: f for f in details.form_fields}
    assert by_label["Name"].kind == "text" and by_label["Name"].required
    assert by_label["Email"].kind == "email"
    assert by_label["Resume"].kind == "file"
    assert by_label["Note with {braces}"].kind == "textarea"
    assert by_label["Work mode"].kind == "select" and by_label["Work mode"].options == ["Remote", "Hybrid"]
    assert by_label["Needs sponsorship?"].kind == "radio" and by_label["Needs sponsorship?"].options == ["Yes", "No"]
    assert by_label["Start date"].kind == "date"
    assert by_label["Years"].kind == "number"
    assert "Internal" not in by_label

    # Base board fallback when ?includeCompensation=true returns 404.
    fallback_http = FakeHttp({ASHBY_API: (200, ASHBY_API, json.dumps({"jobs": [{"id": ASHBY_ID, "descriptionPlain": "Plain."}]}))})
    fb = ats.fetch_details(ASHBY_URL, fallback_http)
    assert fb.description == "Plain."
    assert [u for _, u in fallback_http.calls] == [f"{ASHBY_API}?includeCompensation=true", ASHBY_API]


def test_lever_salary_range_and_html_apply_form_parsing():
    posting = {
        "descriptionPlain": "Lever role.",
        "salaryRange": {"min": 110000, "max": 140000, "currency": "CAD"},
    }
    apply_html = """
    <form>
      <ul>
        <li class="application-question">
          <label><div class="application-label">Full name <span class="required">✱</span></div>
            <input type="text" name="name" required />
          </label>
        </li>
        <li class="application-question">
          <label class="application-label">Email <span class="required">✱</span></label>
          <input type="email" name="email" required />
        </li>
        <li class="application-question">
          <div class="application-label">Resume/CV</div>
          <input type="file" name="resume" />
        </li>
        <li class="application-question custom-question">
          <div class="application-label">Why Lever? *</div>
          <textarea name="cards[0][field0]"></textarea>
        </li>
        <li class="application-question custom-question">
          <div class="application-label">Country</div>
          <select name="country">
            <option value="">Select...</option>
            <option value="ca">Canada</option>
            <option value="us">United States</option>
          </select>
        </li>
        <li class="application-question custom-question">
          <div class="application-label">Need sponsorship?</div>
          <ul>
            <li><label><input type="radio" name="spon" value="yes" /> Yes</label></li>
            <li><label><input type="radio" name="spon" value="no" /> No</label></li>
          </ul>
        </li>
        <li class="application-question">
          <input type="hidden" name="secret" value="1" />
          <input type="text" name="h-captcha-response" />
        </li>
      </ul>
    </form>
    """
    http = FakeHttp({
        LEVER_API: (200, LEVER_API, json.dumps(posting)),
        f"{LEVER_URL}/apply": (200, f"{LEVER_URL}/apply", apply_html),
    })
    details = ats.fetch_details(LEVER_URL, http, include_form=True)
    assert details.compensation == "CA$110,000 - CA$140,000 CAD"
    by_label = {f.label: f for f in details.form_fields}
    assert by_label["Full name"].kind == "text" and by_label["Full name"].required
    assert by_label["Email"].kind == "email" and by_label["Email"].required
    assert by_label["Resume/CV"].kind == "file"
    assert by_label["Why Lever?"].kind == "textarea" and by_label["Why Lever?"].required
    assert by_label["Country"].kind == "select" and by_label["Country"].options == ["Canada", "United States"]
    assert by_label["Need sponsorship?"].kind == "radio" and by_label["Need sponsorship?"].options == ["Yes", "No"]
    assert len(by_label) == 6
