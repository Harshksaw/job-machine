"""Run profiles: a saved, versioned description of one kind of day's work.

A profile says which dossiers to pick (select), in which order, which stages to run on
them and how many, and when to stop. It never names a model or a CLI: which agent does a
step stays in Settings (`pipeline_config`), so swapping an agent changes every profile at
once. `planner.plan` turns a profile into ordered items with a reason for each decision;
`profile_runner` executes them through the existing packet pipeline and workflows.

Storage is the shared document store (Postgres when DATABASE_URL is set, JSON files
otherwise), in three collections:

    run_profiles       one document per saved version, `id = <name>:<version>`
    profile_runs       one document per run, with a frozen snapshot of the profile
    profile_run_items  one document per planned item, `match_key = <run id>`
"""
from __future__ import annotations

import json
import threading
import uuid
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app import doc_store
from app.pipeline.models import now_iso

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
PROFILES = "run_profiles"
RUNS = "profile_runs"
ITEMS = "profile_run_items"

# Code sources `discover` can start today. Fantastic Jobs stays on the dashboard presets,
# which enforce its 500 job budget.
DISCOVER_SOURCES = ("remote_boards", "ats_watchlist")
MAX_ITEMS = 50
TIERS = ("A", "A2", "B", "E", "unknown")

Tier = Literal["A", "A2", "B", "E", "unknown"]
WorkMode = Literal["remote", "hybrid", "onsite", "unknown"]
OrderKey = Literal["tier", "hiring_location", "company_size", "fit_desc", "posted_desc", "created_asc"]
OpenStatus = Literal["discovered", "researching", "ready", "applying"]

_LOCK = threading.RLock()
_JSON_BACKENDS: dict[Path, doc_store.JsonFileBackend] = {}
# Tests set this to a SqlBackend to run the same logic against SQL.
_BACKEND_OVERRIDE = None


class ProfileNotFound(KeyError):
    pass


class Schedule(BaseModel):
    days: list[Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]] = Field(default_factory=list)
    at: str = Field(default="09:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    tz: str = "America/Vancouver"


class Select(BaseModel):
    """Which dossiers a run may touch. Empty lists mean no restriction."""

    statuses: list[OpenStatus] = Field(default_factory=list)
    title_include: list[str] = Field(default_factory=list)
    title_exclude: list[str] = Field(default_factory=list)
    # Drops a dossier whose JD asks for more years than this. Unknown years pass.
    max_years_required: int | None = Field(default=None, ge=0, le=15)
    tiers: list[Tier] = Field(default_factory=list)
    work_modes: list[WorkMode] = Field(default_factory=list)
    # With hybrid or onsite roles, only these hiring countries qualify.
    onsite_countries: list[Literal["CA", "US"]] = Field(default_factory=list)
    # Minimum fit by tier, with "default" for any tier not named, e.g. {"A": 8, "default": 7}.
    min_fit: dict[str, int] = Field(default_factory=dict)
    company_size: Literal["prefer_small", "small_only", "any"] = "any"
    exclude_sources: list[str] = Field(default_factory=list)
    max_age_days: int | None = Field(default=None, ge=1, le=365)
    require_no_people: bool = False

    @model_validator(mode="after")
    def _check(self) -> Select:
        names = {*TIERS, "default"}
        if any(key not in names or not 1 <= value <= 10 for key, value in self.min_fit.items()):
            raise ValueError(f"min_fit needs keys from {sorted(names)} with values 1 to 10")
        return self


class Stage(BaseModel):
    stage: Literal["discover", "research", "kit", "apply_fill", "outreach_draft"]
    max_items: int = Field(ge=0, le=MAX_ITEMS)
    # Agents to leave out of a workflow stage. Which agent runs is never set here: it
    # lives in Settings, so one change there applies to every profile.
    exclude_agents: list[str] = Field(default_factory=list, max_length=10)
    # Replaces select.statuses for this stage when set.
    statuses: list[OpenStatus] = Field(default_factory=list)


class Budget(BaseModel):
    max_agent_runs: int | None = Field(default=None, ge=0, le=500)


class StopWhen(BaseModel):
    consecutive_failures: int = Field(default=3, ge=1, le=20)


class RunProfile(BaseModel):
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{2,39}$")
    description: str = Field(default="", max_length=500)
    enabled: bool = True
    # A new profile only plans until someone sets this to false on purpose.
    dry_run: bool = True
    schedule: Schedule | None = None
    sources: list[str] = Field(default_factory=lambda: ["existing"])
    select: Select = Field(default_factory=Select)
    order: list[OrderKey] = Field(default_factory=lambda: ["tier", "hiring_location", "company_size", "fit_desc"])
    stages: list[Stage] = Field(min_length=1)
    budget: Budget = Field(default_factory=Budget)
    stop_when: StopWhen = Field(default_factory=StopWhen)
    version: int = 0
    updated_at: str = ""

    @model_validator(mode="after")
    def _check(self) -> RunProfile:
        errors = []
        stages = [stage.stage for stage in self.stages]
        if len(set(stages)) != len(stages):
            errors.append("each stage may appear once")
        allowed = {"existing", *DISCOVER_SOURCES}
        errors += [f"unknown source {name!r}; one of {', '.join(sorted(allowed))}"
                   for name in self.sources if name not in allowed]
        if "discover" in stages and not set(self.sources) & set(DISCOVER_SOURCES):
            errors.append(f"discover needs a source: {', '.join(DISCOVER_SOURCES)}")
        if errors:
            raise ValueError("; ".join(errors))
        return self


# --- storage ---------------------------------------------------------------------------


def _read(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def _write(path: Path, items: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, indent=1), encoding="utf-8")
    tmp.replace(path)


def _store(collection: str):
    backend = _BACKEND_OVERRIDE or doc_store.sql_backend_from_env()
    if backend is not None:
        return backend
    path = DATA_DIR / f"{collection}.json"
    with _LOCK:
        if path not in _JSON_BACKENDS:
            _JSON_BACKENDS[path] = doc_store.JsonFileBackend(
                lambda: _read(path), lambda items: _write(path, items), threading.RLock()
            )
        return _JSON_BACKENDS[path]


def _profile_from(doc: dict) -> RunProfile:
    return RunProfile.model_validate({**doc["profile"], "version": doc["version"], "updated_at": doc["updated_at"]})


def save_profile(profile: RunProfile, note: str = "saved") -> RunProfile:
    """Append a new version of the named profile. Older versions stay readable."""
    profile = RunProfile.model_validate(profile.model_dump(mode="json"))
    with _store(PROFILES).transaction(PROFILES) as tx:
        version = max((d["version"] for d in tx.all() if d["name"] == profile.name), default=0) + 1
        body = profile.model_dump(mode="json", exclude={"version", "updated_at"})
        doc = {"id": f"{profile.name}:{version:05d}", "name": profile.name, "version": version,
               "updated_at": now_iso(), "note": note, "profile": body}
        tx.put(doc, {"match_key": profile.name, "status": "profile", "sort_key": doc["id"]})
        return _profile_from(doc)


def get_profile(name: str, version: int | None = None) -> RunProfile:
    docs = [d for d in _store(PROFILES).all(PROFILES) if d["name"] == name]
    if version is not None:
        docs = [d for d in docs if d["version"] == version]
    if not docs:
        raise ProfileNotFound(name if version is None else f"{name} v{version}")
    return _profile_from(max(docs, key=lambda d: d["version"]))


def list_profiles() -> list[RunProfile]:
    """The newest version of each profile, by name."""
    newest: dict[str, dict] = {}
    for doc in _store(PROFILES).all(PROFILES):
        if doc["name"] not in newest or doc["version"] > newest[doc["name"]]["version"]:
            newest[doc["name"]] = doc
    return [_profile_from(newest[name]) for name in sorted(newest)]


def list_versions(name: str) -> list[dict]:
    docs = sorted((d for d in _store(PROFILES).all(PROFILES) if d["name"] == name),
                  key=lambda d: d["version"], reverse=True)
    if not docs:
        raise ProfileNotFound(name)
    return [{"version": d["version"], "updated_at": d["updated_at"], "note": d.get("note", "")} for d in docs]


# --- run log ---------------------------------------------------------------------------


def create_run(profile: RunProfile, *, trigger: str, dry_run: bool, items: list[dict], summary: dict) -> dict:
    """Log a planned run with its frozen profile snapshot and every decision, selected or not."""
    run_id = uuid.uuid4().hex
    run = {
        "id": run_id, "profile": profile.name, "profile_version": profile.version,
        "snapshot": profile.model_dump(mode="json"), "trigger": trigger, "dry_run": dry_run,
        "status": "planned", "summary": summary, "counters": {}, "stop_reason": "",
        "created_at": now_iso(), "started_at": "", "finished_at": "",
    }
    with _store(RUNS).transaction(RUNS) as tx:
        tx.put(run, {"match_key": profile.name, "status": "planned", "sort_key": run["created_at"]})
    with _store(ITEMS).transaction(ITEMS) as tx:
        for rank, item in enumerate(items):
            doc = {"outcome": "", "child_ref": "", "detail": "", **item,
                   "id": f"{run_id}:{rank:04d}", "run_id": run_id, "rank": rank}
            tx.put(doc, {"match_key": run_id, "status": item["decision"], "sort_key": f"{rank:04d}"})
    return run


def update_run(run_id: str, **changes) -> dict:
    with _store(RUNS).transaction(RUNS) as tx:
        run = tx.get(run_id)
        if run is None:
            raise ProfileNotFound(run_id)
        run.update(changes)
        tx.put(run, {"match_key": run["profile"], "status": run["status"], "sort_key": run["created_at"]})
        return run


def update_item(item_id: str, **changes) -> dict:
    with _store(ITEMS).transaction(ITEMS) as tx:
        item = tx.get(item_id)
        if item is None:
            raise ProfileNotFound(item_id)
        item.update(changes)
        tx.put(item, {"match_key": item["run_id"], "status": item["decision"], "sort_key": f"{item['rank']:04d}"})
        return item


def get_run(run_id: str) -> dict:
    run = _store(RUNS).get(RUNS, run_id)
    if run is None:
        raise ProfileNotFound(run_id)
    return run


def list_runs(profile: str = "", limit: int = 50) -> list[dict]:
    runs = [r for r in _store(RUNS).all(RUNS) if not profile or r["profile"] == profile]
    runs.sort(key=lambda r: r["created_at"], reverse=True)
    return [{k: v for k, v in r.items() if k != "snapshot"} for r in runs[:limit]]


def list_items(run_id: str) -> list[dict]:
    return sorted((i for i in _store(ITEMS).all(ITEMS) if i["run_id"] == run_id), key=lambda i: i["rank"])
