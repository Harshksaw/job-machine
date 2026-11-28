"""Email drafts waiting in the dashboard Outbox for Harsh to review and send.

Stored like the people records, through `app.doc_store`: a local JSON file by default,
rows in Postgres when DATABASE_URL is set. A draft holds exactly what `app.mail.send`
needs. Sending is still the two step preview and confirm token in `send.py`; the
Outbox only keeps the draft between those steps so the review happens on screen.
"""
from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from app import doc_store

BASE_DIR = Path(__file__).resolve().parents[2]
STORE_PATH = BASE_DIR / "data" / "mail_drafts.json"
_LOCK = threading.RLock()
_COLLECTION = "mail_drafts"
_BACKEND_OVERRIDE = None


class DraftLink(BaseModel):
    label: str
    url: str


class DraftInput(BaseModel):
    to: list[str]
    subject: str
    body: str
    cc: list[str] = Field(default_factory=list)
    attachments: list[str] = Field(default_factory=list)
    links: list[DraftLink] = Field(default_factory=list)
    job_id: str = ""
    person_id: str = ""
    note: str = ""


class MailDraft(DraftInput):
    id: str
    status: Literal["draft", "sent"] = "draft"
    created_at: str
    updated_at: str
    sent_at: str | None = None
    gmail_id: str = ""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read() -> list[dict]:
    try:
        data = json.loads(STORE_PATH.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError, OSError):
        return []
    return [row for row in data if isinstance(row, dict)] if isinstance(data, list) else []


def _write(items: list[dict]) -> None:
    STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE_PATH.with_name(STORE_PATH.name + ".tmp")
    tmp.write_text(json.dumps(items, indent=2), encoding="utf-8")
    os.replace(tmp, STORE_PATH)


_JSON_BACKEND = doc_store.JsonFileBackend(lambda: _read(), lambda items: _write(items), _LOCK)


def _store():
    return _BACKEND_OVERRIDE or doc_store.sql_backend_from_env() or _JSON_BACKEND


def _index(draft: MailDraft) -> dict:
    return {"sort_key": draft.created_at}


def list_drafts(status: str = "") -> list[MailDraft]:
    store = _store()
    rows = _read() if store is _JSON_BACKEND else store.all(_COLLECTION)
    out = []
    for raw in rows:
        try:
            draft = MailDraft.model_validate(raw)
        except ValueError:
            continue
        if not status or draft.status == status:
            out.append(draft)
    return sorted(out, key=lambda d: d.created_at, reverse=True)


def get_draft(draft_id: str) -> MailDraft | None:
    return next((d for d in list_drafts() if d.id == draft_id), None)


def add_draft(data: DraftInput) -> MailDraft:
    with _store().transaction(_COLLECTION) as tx:
        now = _now()
        draft = MailDraft(**data.model_dump(), id=uuid.uuid4().hex, created_at=now, updated_at=now)
        tx.put(draft.model_dump(), _index(draft))
        return draft


def update_draft(draft_id: str, data: DraftInput) -> MailDraft | None:
    with _store().transaction(_COLLECTION) as tx:
        raw = tx.get(draft_id)
        if raw is None:
            return None
        current = MailDraft.model_validate(raw)
        if current.status == "sent":
            raise ValueError("a sent draft cannot be edited")
        draft = MailDraft(**{**current.model_dump(), **data.model_dump(), "updated_at": _now()})
        tx.put(draft.model_dump(), _index(draft))
        return draft


def mark_sent(draft_id: str, gmail_id: str) -> MailDraft | None:
    with _store().transaction(_COLLECTION) as tx:
        raw = tx.get(draft_id)
        if raw is None:
            return None
        now = _now()
        draft = MailDraft.model_validate(raw).model_copy(
            update={"status": "sent", "sent_at": now, "updated_at": now, "gmail_id": gmail_id})
        tx.put(draft.model_dump(), _index(draft))
        return draft


def delete_draft(draft_id: str) -> bool:
    with _store().transaction(_COLLECTION) as tx:
        return tx.delete(draft_id)
