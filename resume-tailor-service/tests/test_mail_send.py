import base64
import email
import email.policy
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.mail import send
from app.pipeline import api


@pytest.fixture(autouse=True)
def sandbox(monkeypatch, tmp_path):
    monkeypatch.setattr(send, "DATA_DIR", tmp_path)
    monkeypatch.setenv("GMAIL_SENT_LOG", str(tmp_path / "sent.jsonl"))
    monkeypatch.delenv("GMAIL_ATTACH_DIRS", raising=False)
    monkeypatch.setenv("GMAIL_MIN_GAP_SECONDS", "0")
    monkeypatch.setenv("GMAIL_DAILY_CAP", "100")
    (tmp_path / "resume.pdf").write_bytes(b"%PDF-1.4 fake")
    return tmp_path


class FakePost:
    def __init__(self):
        self.calls = []

    def __call__(self, path, payload):
        self.calls.append((path, payload))
        return {"id": "gm123"}


ARGS = dict(to=["rec@example.com"], subject="Backend role", body="Hi, I applied last week. Resume attached.")


def test_preview_returns_facts_and_token_without_sending(sandbox):
    facts = send.preview(**ARGS, attachments=[str(sandbox / "resume.pdf")])
    assert facts["to"] == ["rec@example.com"]
    assert facts["attachments"] == [{"name": "resume.pdf", "bytes": 13}]
    assert facts["sendable"] and not facts["already_sent"]
    assert len(facts["confirm_token"]) == 24


def test_send_needs_the_token_of_the_exact_message(sandbox):
    post = FakePost()
    path = str(sandbox / "resume.pdf")
    token = send.preview(**ARGS, attachments=[path])["confirm_token"]
    with pytest.raises(send.SendRefused, match="confirm_token"):
        send.send(**ARGS, attachments=[path], post=post)
    with pytest.raises(send.SendRefused, match="stale"):
        send.send(**{**ARGS, "body": "Hi, a different body."}, attachments=[path], confirm_token=token, post=post)
    assert post.calls == []


def test_send_builds_a_mime_message_with_the_attachment_and_logs_it(sandbox):
    post = FakePost()
    path = str(sandbox / "resume.pdf")
    token = send.preview(**ARGS, attachments=[path])["confirm_token"]
    result = send.send(**ARGS, attachments=[path], confirm_token=token, job_id="", post=post)
    assert result == {"sent": True, "gmail_id": "gm123", "to": ["rec@example.com"],
                      "subject": "Backend role", "attachments": ["resume.pdf"]}
    (route, payload), = post.calls
    assert route == "messages/send"
    message = email.message_from_bytes(base64.urlsafe_b64decode(payload["raw"]))
    assert message["To"] == "rec@example.com" and message["Subject"] == "Backend role"
    names = [part.get_filename() for part in message.walk() if part.get_filename()]
    assert names == ["resume.pdf"]
    row = json.loads((sandbox / "sent.jsonl").read_text().splitlines()[0])
    assert row["gmail_id"] == "gm123" and row["to"] == ["rec@example.com"]


def test_a_repeat_is_refused_unless_allowed(sandbox):
    post = FakePost()
    token = send.preview(**ARGS)["confirm_token"]
    send.send(**ARGS, confirm_token=token, post=post)
    assert send.preview(**ARGS)["sendable"] is False
    with pytest.raises(send.SendRefused, match="already sent"):
        send.send(**ARGS, confirm_token=token, post=post)
    send.send(**ARGS, confirm_token=token, allow_repeat=True, post=post)
    assert len(post.calls) == 2


@pytest.mark.parametrize("field,value,message", [
    ("subject", "Backend role — hello", "dash"),
    ("body", "I built a fault-tolerant system.", "hyphenated"),
    ("to", ["not an address"], "not valid"),
    ("to", [], "no recipient"),
    ("body", "  ", "must not be empty"),
])
def test_house_style_and_shape_rules(field, value, message):
    with pytest.raises(send.SendRefused, match=message):
        send.preview(**{**ARGS, field: value})


def test_attachments_must_sit_in_an_allowed_folder(sandbox, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside") / "secret.txt"
    outside.write_text("nope")
    with pytest.raises(send.SendRefused, match="outside the allowed folders"):
        send.preview(**ARGS, attachments=[str(outside)])
    with pytest.raises(send.SendRefused, match="does not exist"):
        send.preview(**ARGS, attachments=[str(sandbox / "missing.pdf")])


def test_attachment_size_cap(sandbox, monkeypatch):
    monkeypatch.setattr(send, "MAX_ATTACHMENT_BYTES", 5)
    with pytest.raises(send.SendRefused, match="over"):
        send.preview(**ARGS, attachments=[str(sandbox / "resume.pdf")])


def test_too_many_recipients():
    with pytest.raises(send.SendRefused, match="recipients"):
        send.preview(**{**ARGS, "to": [f"a{i}@example.com" for i in range(6)]})


def test_send_logs_an_activity_on_the_dossier(sandbox, monkeypatch):
    seen = []
    from app import job_store
    monkeypatch.setattr(job_store, "add_activity", lambda job_id, data: seen.append((job_id, data)))
    token = send.preview(**ARGS)["confirm_token"]
    send.send(**ARGS, confirm_token=token, job_id="job1", post=FakePost())
    (job_id, data), = seen
    assert job_id == "job1" and data.kind == "email_sent" and data.detail == "Backend role"
    assert data.external_id == "gmail:gm123"


def test_scopes_are_send_only_and_token_is_separate(monkeypatch):
    from app.mail import gmail
    assert send.SEND_SCOPES == ["https://www.googleapis.com/auth/gmail.send"]
    assert gmail.SCOPES == ["https://www.googleapis.com/auth/gmail.readonly"]
    monkeypatch.delenv("GMAIL_SEND_TOKEN_FILE", raising=False)
    assert send.send_token_file().name == "gmail_send_token.json"
    assert send.send_token_file() != gmail.token_file()


def test_routes_guard_header_and_map_errors(monkeypatch):
    app = FastAPI()
    app.include_router(api.router)
    client = TestClient(app)
    body = {**ARGS}
    assert client.post("/api/pipeline/mail/send/preview", json=body).status_code == 403
    guard = {"X-Job-Machine": "dashboard"}
    preview = client.post("/api/pipeline/mail/send/preview", json=body, headers=guard)
    assert preview.status_code == 200
    bad = client.post("/api/pipeline/mail/send", json=body, headers=guard)
    assert bad.status_code == 422 and "confirm_token" in bad.json()["detail"]
    token = preview.json()["confirm_token"]

    def no_token(self, path, payload):
        raise send.GmailNotConfigured("no send token")

    monkeypatch.setattr(send.HttpPost, "__call__", no_token)
    missing = client.post("/api/pipeline/mail/send", json={**body, "confirm_token": token}, headers=guard)
    assert missing.status_code == 503


LINKS = [{"label": "GitHub", "url": "https://github.com/example"},
         {"label": "Portfolio", "url": "https://example.com/work?a=1&b=2"}]


def test_message_is_html_with_plain_fallback_buttons_and_attachment(sandbox):
    post = FakePost()
    path = str(sandbox / "resume.pdf")
    token = send.preview(**ARGS, attachments=[path], links=LINKS)["confirm_token"]
    send.send(**ARGS, attachments=[path], links=LINKS, confirm_token=token, post=post)
    message = email.message_from_bytes(base64.urlsafe_b64decode(post.calls[0][1]["raw"]), policy=email.policy.default)
    assert message.get_content_type() == "multipart/mixed"
    plain = next(p for p in message.walk() if p.get_content_type() == "text/plain").get_content()
    page = next(p for p in message.walk() if p.get_content_type() == "text/html").get_content()
    assert "GitHub: https://github.com/example" in plain and "Portfolio: https://example.com/work?a=1&b=2" in plain
    assert 'href="https://github.com/example"' in page and "a=1&amp;b=2" in page
    assert "<img" not in page and "<script" not in page
    assert [p.get_filename() for p in message.walk() if p.get_filename()] == ["resume.pdf"]


def test_html_escapes_the_body_and_keeps_paragraphs():
    page = send.render_html("Hi <b>there</b>\nsecond line\n\nNew paragraph", [])
    assert "&lt;b&gt;there&lt;/b&gt;" in page and "<br>" in page and page.count("<p ") == 2


def test_callout_bold_and_ps_render_and_the_plain_text_is_clean(sandbox):
    body = "Hi,\n\nThis is **the point**.\n\n> Which one is it?\n\nP.S. No tracking pixel."
    page = send.render_html(body, LINKS[:1])
    assert "<strong" in page and "border-left:3px" in page and "font-size:13px" in page
    assert page.index("background:#1d4ed8") < page.index("GitHub")  # first button carries the accent
    assert "gradient" not in page and "box-shadow" not in page
    message, _ = send.build(**ARGS | {"body": body}, links=LINKS)
    plain = next(p for p in message.walk() if p.get_content_type() == "text/plain").get_content()
    assert "**" not in plain and "> " not in plain and "Which one is it?" in plain


def test_links_change_the_confirm_token_and_are_validated():
    base = send.preview(**ARGS)["confirm_token"]
    assert send.preview(**ARGS, links=LINKS)["confirm_token"] != base
    for bad in ([{"label": "x", "url": "http://insecure.com"}], [{"label": "", "url": "https://a.com"}],
                [{"label": "x", "url": "javascript:alert(1)"}], [{"label": "Full-stack work", "url": "https://a.com"}],
                [{"label": str(i), "url": "https://a.com"} for i in range(5)]):
        with pytest.raises(send.SendRefused):
            send.preview(**ARGS, links=bad)


def test_figure_lines_become_one_row_and_read_cleanly_as_plain_text():
    body = "Hi,\n\n30s to 1.5s | video seek time\n12K+ users | search platform\n1,500+ | staff use it daily\n\nThanks"
    page = send.render_html(body, [])
    assert page.count("font-size:24px") == 3 and "video seek time" in page
    assert "30s to 1.5s | video" not in page
    message, _ = send.build(**ARGS | {"body": body})
    plain = next(p for p in message.walk() if p.get_content_type() == "text/plain").get_content()
    assert "30s to 1.5s: video seek time" in plain and "|" not in plain
    assert send.render_html("one | line only", []).count("font-size:24px") == 0


def test_sends_are_spaced_and_capped_per_day(sandbox, monkeypatch):
    post = FakePost()
    monkeypatch.setenv("GMAIL_MIN_GAP_SECONDS", "600")
    monkeypatch.setenv("GMAIL_DAILY_CAP", "2")
    first = dict(ARGS, to=["a@example.com"])
    second = dict(ARGS, to=["b@example.com"])
    send.send(**first, confirm_token=send.preview(**first)["confirm_token"], post=post)
    facts = send.preview(**second)
    assert facts["sendable"] is False and facts["pacing"]["blocked"] == "min_gap"
    with pytest.raises(send.SendRefused, match="too soon"):
        send.send(**second, confirm_token=facts["confirm_token"], post=post)
    monkeypatch.setenv("GMAIL_MIN_GAP_SECONDS", "0")
    send.send(**second, confirm_token=facts["confirm_token"], post=post)
    third = dict(ARGS, to=["c@example.com"])
    with pytest.raises(send.SendRefused, match="daily cap"):
        send.send(**third, confirm_token=send.preview(**third)["confirm_token"], post=post)
    assert len(post.calls) == 2
