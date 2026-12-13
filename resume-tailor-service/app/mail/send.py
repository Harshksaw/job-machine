"""Send email (HTML with a plain text fallback, link buttons, attachments) through Gmail, behind a preview and a confirm token.

Separate from `gmail.py` on purpose: that module stays read only for mail sync. Sending
has its own scope (`gmail.send`), its own token file and its own consent run
(`scripts/gmail_auth.py --send`), so a read token can never send and a send token is
never used to read.

Two steps, because a sent email cannot be taken back:

1. `preview(...)` validates the message and returns what would go out plus a
   `confirm_token`, a hash of the exact recipients, subject, body and attachment bytes.
2. `send(..., confirm_token=...)` sends only when the token still matches. Whoever
   approves (Harsh) approves exactly what the preview showed; any edit changes the
   token and the send is refused.

Guards: house style (no dashes, no hyphenated compounds, see `house_style.py`),
attachments only from the allowed folders, a size cap, and one send per recipient and
subject unless `allow_repeat` is set. Paths come from the environment and default under
`resume-tailor-service/data/`, which is gitignored:

- `GMAIL_SEND_TOKEN_FILE`: the send token (default `data/gmail_send_token.json`).
- `GMAIL_ATTACH_DIRS`: extra attachment folders, `os.pathsep` separated.
- `GMAIL_SENT_LOG`: the sent log (default `data/sent_mail.jsonl`).
- `GMAIL_DAILY_CAP`: most emails per UTC day (default 15), counted from the sent log.
- `GMAIL_MIN_GAP_SECONDS`: least wait between two sends (default 600), so mail trickles
  out instead of arriving in a burst. A refused send says how long to wait.
"""
from __future__ import annotations

import base64
import hashlib
import html as html_lib
import json
import mimetypes
import os
import re
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

import httpx

from app.house_style import strip_dashes, unhyphenate
from app.mail.gmail import API, DATA_DIR, GmailError, GmailNotConfigured, save_token

SEND_SCOPES = ["https://www.googleapis.com/auth/gmail.send"]
MAX_ATTACHMENT_BYTES = 15 * 1024 * 1024  # Gmail's limit is 25 MB for the whole message
MAX_RECIPIENTS = 5
MAX_LINKS = 4
DEFAULT_DAILY_CAP = 15
DEFAULT_MIN_GAP_SECONDS = 600
_ADDRESS = re.compile(r"[^@\s<>,;]+@[^@\s<>,;]+\.[A-Za-z]{2,}")

Post = Callable[[str, dict], dict]


class SendRefused(ValueError):
    """The message broke a rule; nothing was sent."""


def send_token_file() -> Path:
    return Path(os.environ.get("GMAIL_SEND_TOKEN_FILE") or DATA_DIR / "gmail_send_token.json").expanduser()


def sent_log_file() -> Path:
    return Path(os.environ.get("GMAIL_SENT_LOG") or DATA_DIR / "sent_mail.jsonl").expanduser()


def attachment_dirs() -> list[Path]:
    extra = [Path(p).expanduser() for p in os.environ.get("GMAIL_ATTACH_DIRS", "").split(os.pathsep) if p]
    return [DATA_DIR.resolve(), *(p.resolve() for p in extra)]


# --- validation ------------------------------------------------------------------------


def _addresses(value: str | list[str], label: str) -> list[str]:
    items = value if isinstance(value, list) else re.split(r"[,;]", value or "")
    out = [item.strip() for item in items if item and item.strip()]
    for item in out:
        if not _ADDRESS.fullmatch(item):
            raise SendRefused(f"{label} address {item!r} is not valid")
    return out


def _house_style(label: str, text: str) -> None:
    if strip_dashes(text) != text:
        raise SendRefused(f"{label} has a dash; rewrite it with a comma or a full stop")
    if unhyphenate(text) != text:
        raise SendRefused(f"{label} has a hyphenated word; write it as one word or two")


def _links(links: list[dict] | None) -> list[dict]:
    out = []
    for item in links or []:
        label, url = str(item.get("label", "")).strip(), str(item.get("url", "")).strip()
        parsed = urlparse(url)
        if not label or parsed.scheme != "https" or not parsed.netloc or " " in url:
            raise SendRefused(f"link {item!r} needs a label and a full https URL")
        _house_style("link label", label)
        out.append({"label": label, "url": url})
    if len(out) > MAX_LINKS:
        raise SendRefused(f"more than {MAX_LINKS} links")
    return out


_FONT = "-apple-system,'Segoe UI',Helvetica,Arial,sans-serif"
_INK, _MUTED, _HAIRLINE, _SURFACE, _ACCENT = "#1c1917", "#78716c", "#e7e5e4", "#fafaf9", "#1d4ed8"
_BUTTON = ("display:inline-block;margin:4px 8px 4px 0;padding:9px 16px;border-radius:8px;"
           "text-decoration:none;font-weight:600;font-size:14px;")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_STAT_LINE = re.compile(r"^([^|\n]{1,16}?) \| (.+)$")


def _inline(text: str) -> str:
    """Escape, then turn **bold** into a strong tag and keep single line breaks."""
    safe = html_lib.escape(text)
    return _BOLD.sub(rf'<strong style="color:{_INK}">\1</strong>', safe).replace("\n", "<br>")


def _stats(block: str) -> list[tuple[str, str]] | None:
    """`figure | what it is` lines, two to four of them, make the one highlighted row."""
    lines = block.split("\n")
    found = [_STAT_LINE.match(line.strip()) for line in lines]
    if 2 <= len(lines) <= 4 and all(found):
        return [(m.group(1), m.group(2)) for m in found]
    return None


def _plain(text: str) -> str:
    """The same body as plain text: no bold markers, no callout arrows, stats as lines."""
    text = _BOLD.sub(r"\1", re.sub(r"(?m)^> ?", "", text))
    return re.sub(r"(?m)^([^|\n]{1,16}?) \| (.+)$", r"\1: \2", text)


def render_html(body: str, links: list[dict]) -> str:
    """The body as light HTML on a quiet card: warm neutrals, one accent on the first
    button, no gradients, glows or images, inline styles only, and an explicit white
    card so dark mode clients stay readable.

    Markup in the body, all optional: `**bold**`; a paragraph starting with `> ` is a
    quiet pull quote; two to four lines of `figure | what it is` become a row of
    figures, the one bright thing in the email; a paragraph starting with `P.S.` is
    set small and muted."""
    blocks = []
    for block in re.split(r"\n\s*\n", body):
        block = block.strip()
        if not block:
            continue
        stats = _stats(block)
        if stats:
            cells = "".join(
                f'<div style="display:inline-block;vertical-align:top;min-width:150px;margin:0 20px 12px 0">'
                f'<div style="font-size:24px;line-height:1.2;font-weight:600;color:{_INK}">{html_lib.escape(n)}</div>'
                f'<div style="font-size:13px;line-height:1.4;color:{_MUTED};margin-top:2px">{html_lib.escape(label)}</div></div>'
                for n, label in stats)
            blocks.append(f'<div style="margin:4px 0 16px;padding:16px 18px 4px;background:{_SURFACE};'
                          f'border:1px solid {_HAIRLINE};border-radius:12px">{cells}</div>')
        elif block.startswith(">"):
            text = _inline(re.sub(r"(?m)^> ?", "", block))
            blocks.append(f'<p style="margin:0 0 16px;padding:2px 0 2px 14px;border-left:3px solid {_HAIRLINE};'
                          f'color:{_INK};font-weight:500">{text}</p>')
        elif block.startswith("P.S."):
            blocks.append(f'<p style="margin:20px 0 0;padding-top:14px;border-top:1px solid {_HAIRLINE};'
                          f'font-size:13px;color:{_MUTED}">{_inline(block)}</p>')
        else:
            blocks.append(f'<p style="margin:0 0 16px">{_inline(block)}</p>')
    buttons = "".join(
        f'<a href="{html_lib.escape(link["url"], quote=True)}" style="{_BUTTON}'
        + (f'background:{_ACCENT};color:#ffffff;border:1px solid {_ACCENT}"' if i == 0
           else f'background:#ffffff;color:{_INK};border:1px solid {_HAIRLINE}"')
        + f'>{html_lib.escape(link["label"])}</a>'
        for i, link in enumerate(links))
    row = f'<div style="margin:4px 0 0">{buttons}</div>' if buttons else ""
    return (f'<div style="background:#ffffff;border:1px solid {_HAIRLINE};border-radius:12px;'
            f'padding:24px 28px;max-width:560px;font-family:{_FONT};font-size:15px;line-height:1.65;'
            f'color:{_INK}">{"".join(blocks)}{row}</div>')


def _attachment(path: str) -> tuple[Path, bytes]:
    resolved = Path(path).expanduser().resolve()
    if not any(resolved.is_relative_to(root) for root in attachment_dirs()):
        raise SendRefused(f"attachment {path!r} is outside the allowed folders")
    if not resolved.is_file():
        raise SendRefused(f"attachment {path!r} does not exist")
    data = resolved.read_bytes()
    if len(data) > MAX_ATTACHMENT_BYTES:
        raise SendRefused(f"attachment {resolved.name!r} is over {MAX_ATTACHMENT_BYTES // (1024 * 1024)} MB")
    return resolved, data


def build(to: str | list[str], subject: str, body: str, attachments: list[str] | None = None,
          cc: str | list[str] = "", links: list[dict] | None = None) -> tuple[EmailMessage, dict]:
    """Validate and assemble the message. Returns it with the facts a preview shows."""
    recipients = _addresses(to, "to")
    copies = _addresses(cc, "cc")
    if not recipients:
        raise SendRefused("no recipient")
    if len(recipients) + len(copies) > MAX_RECIPIENTS:
        raise SendRefused(f"more than {MAX_RECIPIENTS} recipients")
    subject, body = (subject or "").strip(), (body or "").strip()
    if not subject or not body:
        raise SendRefused("subject and body must not be empty")
    if "\n" in subject or "\r" in subject:
        raise SendRefused("subject must be one line")
    _house_style("subject", subject)
    _house_style("body", body)

    message = EmailMessage()
    message["To"] = ", ".join(recipients)
    if copies:
        message["Cc"] = ", ".join(copies)
    message["Subject"] = subject
    buttons = _links(links)
    plain = _plain(body) + "".join(f"\n\n{link['label']}: {link['url']}" for link in buttons[:1]) \
        + "".join(f"\n{link['label']}: {link['url']}" for link in buttons[1:])
    message.set_content(plain)
    message.add_alternative(render_html(body, buttons), subtype="html")

    digest = hashlib.sha256(json.dumps([recipients, copies, subject, body, buttons]).encode())
    files = []
    for path in attachments or []:
        resolved, data = _attachment(path)
        mime, _ = mimetypes.guess_type(resolved.name)
        maintype, _, subtype = (mime or "application/octet-stream").partition("/")
        message.add_attachment(data, maintype=maintype, subtype=subtype, filename=resolved.name)
        digest.update(hashlib.sha256(data).digest())
        files.append({"name": resolved.name, "bytes": len(data)})
    facts = {"to": recipients, "cc": copies, "subject": subject, "body": body, "attachments": files,
             "links": buttons, "confirm_token": digest.hexdigest()[:24]}
    return message, facts


# --- sent log --------------------------------------------------------------------------


def _sent_before(recipients: list[str], subject: str) -> bool:
    path = sent_log_file()
    if not path.is_file():
        return False
    wanted = {r.lower() for r in recipients}
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if row.get("subject") == subject and wanted & {r.lower() for r in row.get("to", [])}:
            return True
    return False


def _env_int(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, default)))
    except ValueError:
        return default


def pacing(now: datetime | None = None) -> dict:
    """How the sent log stands against the daily cap and the minimum gap.

    `wait_seconds` is 0 when a send may go now, otherwise how long until it may.
    `blocked` is `daily_cap` (wait until tomorrow UTC) or `min_gap` or empty.
    """
    now = now or datetime.now(timezone.utc)
    cap, gap = _env_int("GMAIL_DAILY_CAP", DEFAULT_DAILY_CAP), _env_int("GMAIL_MIN_GAP_SECONDS", DEFAULT_MIN_GAP_SECONDS)
    times: list[datetime] = []
    path = sent_log_file()
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                times.append(datetime.fromisoformat(json.loads(line)["at"]))
            except (json.JSONDecodeError, KeyError, ValueError, TypeError):
                continue
    today = [t for t in times if t.date() == now.date()]
    out = {"sent_today": len(today), "daily_cap": cap, "wait_seconds": 0, "blocked": ""}
    if len(today) >= cap:
        tomorrow = datetime.combine(now.date(), datetime.min.time(), tzinfo=timezone.utc).timestamp() + 86400
        return {**out, "wait_seconds": int(tomorrow - now.timestamp()), "blocked": "daily_cap"}
    if times and gap:
        wait = int(max(times).timestamp() + gap - now.timestamp())
        if wait > 0:
            return {**out, "wait_seconds": wait, "blocked": "min_gap"}
    return out


def _log_sent(facts: dict, message_id: str, job_id: str) -> None:
    path = sent_log_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "to": facts["to"],
           "subject": facts["subject"], "attachments": [f["name"] for f in facts["attachments"]],
           "gmail_id": message_id, "job_id": job_id}
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row) + "\n")


# --- the two steps ---------------------------------------------------------------------


def preview(to: str | list[str], subject: str, body: str, attachments: list[str] | None = None,
            cc: str | list[str] = "", links: list[dict] | None = None, *, allow_repeat: bool = False) -> dict:
    """What would be sent, and the token that approves exactly that. Sends nothing."""
    _, facts = build(to, subject, body, attachments, cc, links)
    facts["already_sent"] = _sent_before(facts["to"], facts["subject"])
    facts["pacing"] = pacing()
    facts["sendable"] = (allow_repeat or not facts["already_sent"]) and not facts["pacing"]["blocked"]
    return facts


def send(to: str | list[str], subject: str, body: str, attachments: list[str] | None = None,
         cc: str | list[str] = "", links: list[dict] | None = None, *, confirm_token: str = "", job_id: str = "",
         allow_repeat: bool = False, post: Post | None = None) -> dict:
    message, facts = build(to, subject, body, attachments, cc, links)
    if not confirm_token or confirm_token != facts["confirm_token"]:
        raise SendRefused("confirm_token missing or stale; run a preview and have Harsh approve it")
    if _sent_before(facts["to"], facts["subject"]) and not allow_repeat:
        raise SendRefused("this subject was already sent to a recipient; set allow_repeat to send again")
    slow = pacing()
    if slow["blocked"] == "daily_cap":
        raise SendRefused(f"daily cap of {slow['daily_cap']} emails reached; try again in {slow['wait_seconds']} seconds")
    if slow["blocked"]:
        raise SendRefused(f"too soon after the last email; wait {slow['wait_seconds']} more seconds")
    raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
    reply = (post or HttpPost())("messages/send", {"raw": raw})
    message_id = str(reply.get("id", ""))
    _log_sent(facts, message_id, job_id)
    if job_id:
        _log_activity(job_id, facts, message_id)
    return {"sent": True, "gmail_id": message_id, "to": facts["to"], "subject": facts["subject"],
            "attachments": [f["name"] for f in facts["attachments"]]}


def _log_activity(job_id: str, facts: dict, message_id: str) -> None:
    from app import job_store
    from app.models import JobActivityInput

    job_store.add_activity(job_id, JobActivityInput(
        kind="email_sent", title=f"Emailed {', '.join(facts['to'])}", detail=facts["subject"],
        session="mail send", external_id=f"gmail:{message_id}" if message_id else None))


# --- the real transport ----------------------------------------------------------------


def load_send_credentials(path: Path | None = None):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    path = path or send_token_file()
    if not path.is_file():
        raise GmailNotConfigured(f"no send token at {path}; run `uv run python scripts/gmail_auth.py --send` once")
    creds = Credentials.from_authorized_user_file(str(path), SEND_SCOPES)
    if not creds.valid:
        if not (creds.expired and creds.refresh_token):
            raise GmailNotConfigured("the send token is not usable; run scripts/gmail_auth.py --send again")
        creds.refresh(Request())
        save_token(creds, path)
    return creds


class HttpPost:
    """POST JSON to the Gmail REST API with the send token."""

    def __init__(self, credentials=None, *, timeout: float = 60,
                 post: Callable[..., httpx.Response] = httpx.post):
        self._creds, self._timeout, self._post = credentials, timeout, post

    def __call__(self, path: str, payload: dict) -> dict:
        response = None
        for attempt in range(2):
            if self._creds is None or attempt:
                self._creds = load_send_credentials()
            headers = {"Authorization": f"Bearer {self._creds.token}"}
            try:
                response = self._post(f"{API}/{path}", json=payload, headers=headers, timeout=self._timeout)
            except httpx.HTTPError as exc:
                raise GmailError(f"Gmail send failed: {type(exc).__name__}") from exc
            if response.status_code != 401:
                break
        if response.status_code != 200:
            raise GmailError(f"Gmail API HTTP {response.status_code}: {response.text[:200]}")
        return response.json()
