"""Wording feedback store: learns from Harsh's edits and explicit voice rules.

Uses the shared `app.doc_store` backend (Postgres when DATABASE_URL is set, JSON file
fallback `data/wording_feedback.json` otherwise). Never nest calls to this module inside
another store's transaction, because the SQL backend reuses one transaction per thread.

Two entry kinds live in the `wording_feedback` collection:
- `rule`: an explicit or synthesized wording rule (`enabled=True` rules are injected
  into cover letter, answer, outreach, email, and review prompts).
- `edit`: a captured `before -> after` correction (automatically recorded when Harsh
  edits an AI-generated draft in the dashboard/API, or submitted via MCP).

`synthesize_rules` distills unsynthesized edits into 1 to 3 proposed rules saved with
`enabled=False, source="synthesized"` so nothing activates without Harsh's approval.
"""
from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Literal

from pydantic import BaseModel, Field

from app import doc_store
from app.house_style import strip_dashes

BASE_DIR = Path(__file__).resolve().parent.parent
STORE_PATH = BASE_DIR / "data" / "wording_feedback.json"
_LOCK = threading.RLock()
_COLLECTION = "wording_feedback"
_BACKEND_OVERRIDE = None

Scope = Literal["all", "cover_letter", "answer", "outreach", "email"]
EntryKind = Literal["rule", "edit"]
EntrySource = Literal["user", "auto_edit", "synthesized", "mcp"]

_MAX_SNIPPET_CHARS = 280


class WordingEntry(BaseModel):
    id: str
    kind: EntryKind
    scope: Scope = "all"
    rule: str = ""
    before: str = ""
    after: str = ""
    note: str = ""
    source: EntrySource = "user"
    job_id: str = ""
    person_id: str = ""
    company: str = ""
    role: str = ""
    enabled: bool = True
    synthesized: bool = False
    created_at: str
    updated_at: str


class ProposedRules(BaseModel):
    rules: list[dict] = Field(default_factory=list, max_length=3)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _norm(text: str) -> str:
    return " ".join((text or "").split())


def _clip(text: str, limit: int = _MAX_SNIPPET_CHARS) -> str:
    cleaned = _norm(text)
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[:limit].rstrip() + "..."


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


def _index(entry: WordingEntry) -> dict:
    return {"status": "enabled" if entry.enabled else "disabled", "match_key": entry.scope, "sort_key": entry.created_at}


def list_entries(kind: str = "", scope: str = "", enabled_only: bool = False) -> list[WordingEntry]:
    store = _store()
    rows = _read() if store is _JSON_BACKEND else store.all(_COLLECTION)
    out: list[WordingEntry] = []
    for raw in rows:
        try:
            entry = WordingEntry.model_validate(raw)
        except ValueError:
            continue
        if kind and entry.kind != kind:
            continue
        if scope and entry.scope != scope:
            continue
        if enabled_only and not entry.enabled:
            continue
        out.append(entry)
    return sorted(out, key=lambda e: e.created_at, reverse=True)


def get_entry(entry_id: str) -> WordingEntry | None:
    raw = _store().get(_COLLECTION, entry_id)
    if raw is None:
        return None
    try:
        return WordingEntry.model_validate(raw)
    except ValueError:
        return None


def add_rule(
    rule: str,
    scope: Scope = "all",
    *,
    note: str = "",
    source: EntrySource = "user",
    enabled: bool = True,
) -> WordingEntry:
    cleaned = _norm(strip_dashes(rule or ""))
    if not cleaned:
        raise ValueError("rule must not be blank")
    cleaned_note = _norm(strip_dashes(note or ""))
    key = cleaned.lower()
    with _store().transaction(_COLLECTION) as tx:
        for raw in tx.all():
            try:
                existing = WordingEntry.model_validate(raw)
            except ValueError:
                continue
            if existing.kind == "rule" and existing.scope == scope and _norm(existing.rule).lower() == key:
                if existing.enabled == enabled and (not cleaned_note or existing.note == cleaned_note):
                    return existing
                updated = existing.model_copy(update={
                    "enabled": enabled,
                    "note": cleaned_note or existing.note,
                    "updated_at": _now(),
                })
                tx.put(updated.model_dump(), _index(updated))
                return updated
        now = _now()
        entry = WordingEntry(
            id=uuid.uuid4().hex,
            kind="rule",
            scope=scope,
            rule=cleaned,
            note=cleaned_note,
            source=source,
            enabled=enabled,
            created_at=now,
            updated_at=now,
        )
        tx.put(entry.model_dump(), _index(entry))
        return entry


def record_edit(
    scope: Scope,
    before: str,
    after: str,
    *,
    note: str = "",
    job_id: str = "",
    person_id: str = "",
    company: str = "",
    role: str = "",
    source: EntrySource = "auto_edit",
) -> WordingEntry | None:
    b_raw = (before or "").strip()
    a_raw = (after or "").strip()
    if not b_raw or not a_raw:
        return None
    b_norm = _norm(b_raw)
    a_norm = _norm(a_raw)
    if b_norm == a_norm:
        return None
    cleaned_note = _norm(strip_dashes(note or ""))
    with _store().transaction(_COLLECTION) as tx:
        for raw in tx.all():
            try:
                existing = WordingEntry.model_validate(raw)
            except ValueError:
                continue
            if (
                existing.kind == "edit"
                and existing.scope == scope
                and _norm(existing.before) == b_norm
                and _norm(existing.after) == a_norm
            ):
                if cleaned_note and cleaned_note != existing.note:
                    updated = existing.model_copy(update={"note": cleaned_note, "updated_at": _now()})
                    tx.put(updated.model_dump(), _index(updated))
                    return updated
                return existing
        now = _now()
        entry = WordingEntry(
            id=uuid.uuid4().hex,
            kind="edit",
            scope=scope,
            before=b_raw,
            after=a_raw,
            note=cleaned_note,
            source=source,
            job_id=job_id or "",
            person_id=person_id or "",
            company=company or "",
            role=role or "",
            enabled=True,
            synthesized=False,
            created_at=now,
            updated_at=now,
        )
        tx.put(entry.model_dump(), _index(entry))
        return entry


def update_entry(
    entry_id: str,
    *,
    enabled: bool | None = None,
    rule: str | None = None,
    note: str | None = None,
    scope: Scope | None = None,
) -> WordingEntry | None:
    with _store().transaction(_COLLECTION) as tx:
        raw = tx.get(entry_id)
        if raw is None:
            return None
        current = WordingEntry.model_validate(raw)
        updates: dict = {"updated_at": _now()}
        if enabled is not None:
            updates["enabled"] = bool(enabled)
        if rule is not None:
            cleaned = _norm(strip_dashes(rule))
            if not cleaned:
                raise ValueError("rule must not be blank")
            updates["rule"] = cleaned
        if note is not None:
            updates["note"] = _norm(strip_dashes(note))
        if scope is not None:
            updates["scope"] = scope
        updated = current.model_copy(update=updates)
        tx.put(updated.model_dump(), _index(updated))
        return updated


def delete_entry(entry_id: str) -> bool:
    with _store().transaction(_COLLECTION) as tx:
        return tx.delete(entry_id)


def prompt_block(scope: str, *, max_rules: int = 12, max_examples: int = 4) -> str:
    """Compact prompt section with active rules and recent before/after corrections."""
    entries = list_entries(enabled_only=True)
    if not entries:
        return ""
    if scope == "all":
        rules = [e for e in entries if e.kind == "rule"]
        edits = [e for e in entries if e.kind == "edit"]
    else:
        rules = [e for e in entries if e.kind == "rule" and e.scope in ("all", scope)]
        edits = [e for e in entries if e.kind == "edit" and e.scope == scope]

    # Prefer scope-specific rules ahead of global rules, newest first within each group.
    rules.sort(key=lambda e: (0 if e.scope == scope else 1, e.created_at), reverse=False)
    selected_rules = rules[:max_rules]
    selected_edits = edits[:max_examples]
    if not selected_rules and not selected_edits:
        return ""

    lines: list[str] = []
    if selected_rules:
        lines.append("Wording rules:")
        for item in selected_rules:
            tag = f"[{item.scope}] " if item.scope != "all" else ""
            lines.append(f"- {tag}{item.rule}")
    if selected_edits:
        if lines:
            lines.append("")
        lines.append("Recent wording corrections (avoid the old phrasing, match the edited style):")
        for item in selected_edits:
            note = f" (note: {item.note})" if item.note else ""
            lines.append(f'- [{item.scope}] Avoid: "{_clip(item.before)}" -> Prefer: "{_clip(item.after)}"{note}')
    return "\n".join(lines)


def _synth_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "rules": {
                "type": "array",
                "maxItems": 3,
                "items": {
                    "type": "object",
                    "properties": {
                        "scope": {"type": "string", "enum": ["all", "cover_letter", "answer", "outreach", "email"]},
                        "rule": {"type": "string"},
                    },
                    "required": ["scope", "rule"],
                },
            }
        },
        "required": ["rules"],
    }


def _synth_prompt(edits: list[WordingEntry]) -> str:
    examples = []
    for i, edit in enumerate(edits[:12], 1):
        note = f"\n  Note: {edit.note}" if edit.note else ""
        examples.append(
            f"{i}. [{edit.scope}]\n  Before: {_clip(edit.before, 350)}\n  After: {_clip(edit.after, 350)}{note}"
        )
    return (
        "Distill 1 to 3 short, reusable writing rules from these edits a candidate made to AI drafts.\n"
        "Each rule must be concrete and general (never mention a specific company, person, or job title).\n"
        "No em dashes and no hyphenated compound words.\n\n"
        + "\n".join(examples)
        + '\n\nReturn ONLY JSON: {"rules": [{"scope": "all|cover_letter|answer|outreach|email", "rule": "..."}]}'
    )


def synthesize_rules(*, complete: Callable[[str], str] | None = None) -> list[WordingEntry]:
    """Turn unsynthesized edits into disabled proposed rules for Harsh to review."""
    from app import llm

    edits = [e for e in list_entries(kind="edit") if not e.synthesized]
    if not edits:
        return []
    fn = complete or llm.completer("cheap", _synth_schema(), step="wording_synthesize")
    raw = fn(_synth_prompt(edits))
    text = (raw or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text
        text = text.rsplit("```", 1)[0].strip()
        if text.startswith("json"):
            text = text[4:].strip()
    payload = json.loads(text)
    items = payload.get("rules") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise ValueError("synthesis reply must contain a rules list")

    valid_scopes = {"all", "cover_letter", "answer", "outreach", "email"}
    created: list[WordingEntry] = []
    for item in items[:3]:
        if not isinstance(item, dict):
            continue
        rule_text = _norm(strip_dashes(str(item.get("rule") or "")))
        scope_val = str(item.get("scope") or "all").strip().lower()
        if scope_val not in valid_scopes:
            scope_val = "all"
        if not rule_text:
            continue
        created.append(add_rule(rule_text, scope_val, source="synthesized", enabled=False))

    edit_ids = {e.id for e in edits}
    with _store().transaction(_COLLECTION) as tx:
        now = _now()
        for eid in edit_ids:
            raw_row = tx.get(eid)
            if raw_row is None:
                continue
            row = WordingEntry.model_validate(raw_row).model_copy(update={"synthesized": True, "updated_at": now})
            tx.put(row.model_dump(), _index(row))
    return created
