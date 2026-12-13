"""The run planner: a pure function from (profile, dossier summaries) to ordered items.

No model decides what gets worked. Every dossier that reaches a stage's status filter
becomes one item, `selected`, `excluded` (with a reason code) or `cap_reached`, so a run
log shows why a role was or was not touched. Ties break on the dossier id, so the same
inputs always give the same plan.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import date, datetime, timezone
from typing import Callable

from app import job_store
from app.models import JobSummary
from app.pipeline.profiles import DISCOVER_SOURCES, RunProfile, Stage
from app.ranking import (
    BIG_NAMES,
    YC_MAX_YEARS,
    is_big_company,
    is_blocked_company,
    is_yc_listing,
    rank_job,
)
from app.regions import _classify_place, classify_location, is_not_remote, open_to_canada
from app.titles import SENIOR_TITLE

# Past the point where any stage may act. `applying` stays open: a filled form waits there.
CLOSED_STATUSES = frozenset({"applied", "outreach", "interview", "offer", "rejected", "skipped", "archived"})
STAGE_STATUSES = {
    "research": ("discovered", "researching"),
    "kit": ("researching", "ready"),
    "apply_fill": ("ready", "applying"),
    "outreach_draft": ("ready", "applying", "researching"),
}
_TIER_RANK = {"A": 0, "A2": 1, "B": 2, "E": 3, "unknown": 4}
_RANK_TIER = {0: "A", 1: "A2", 2: "B", 3: "E"}
_FOUNDING = re.compile(r"\b(?:founding|co-?founder|founder)\b", re.I)
_YEARS = re.compile(r"(\d{1,2})\s*\+?\s*(?:years|yrs)\b", re.I)
_COUNTRY = {"canada": "CA", "us": "US"}
# Kept as an alias for tests/importers; canonical list lives in app.ranking.BIG_NAMES.
_BIG_NAMES = BIG_NAMES

YearsLookup = Callable[[str], int | None]


def tier_of(job: JobSummary) -> tuple[str, str]:
    """The work tier and where it came from: the reviewed tier a person or agent wrote,
    else the one the location classifier gives."""
    if job.reviewed_tier:
        return job.reviewed_tier, "reviewed"
    return _RANK_TIER.get(job.hiring_priority.tier_rank, "unknown"), "classified"


def work_mode_of(job: JobSummary) -> str:
    mode = (job.work_mode or "").lower()
    if "remote" in mode and not is_not_remote(mode):
        return "remote"
    if "hybrid" in mode:
        return "hybrid"
    if re.search(r"on.?site|in.?office|in.person", mode):
        return "onsite"
    if "remote" in mode:
        return "remote"
    return "unknown"


def is_yc(job: JobSummary) -> bool:
    return is_yc_listing(job.source, job.company, job.job_url)


def is_big(job: JobSummary) -> bool:
    return is_big_company(job.company, job.priority, getattr(job, "notes", "") or "")


def years_required(jd_text: str) -> int | None:
    """The largest years of experience the JD asks for, or None when it names none."""
    found = [int(n) for n in _YEARS.findall(jd_text or "") if int(n) <= 15]
    return max(found) if found else None


def jd_years(job_id: str) -> int | None:
    job = job_store.get_job(job_id)
    return years_required(job.jd_text) if job else None


def _posted(job: JobSummary) -> date | None:
    region = job.discovery_region
    for raw in (getattr(region, "posted", "") or "", job.created_at or ""):
        try:
            return date.fromisoformat(raw[:10])
        except ValueError:
            continue
    return None


def _terms(values: list[str]) -> re.Pattern | None:
    return re.compile(r"\b(?:" + "|".join(re.escape(v) for v in values) + r")\b", re.I) if values else None


def _min_fit(profile: RunProfile, tier: str) -> int | None:
    rules = profile.select.min_fit
    return rules.get(tier, rules.get("default"))


def _exclusion(profile: RunProfile, stage: Stage, job: JobSummary, *, busy: set[str],
               years: YearsLookup | None, today: date) -> tuple[str, dict]:
    """The first reason this dossier cannot be worked in this stage, or ""."""
    select = profile.select
    tier, tier_source = tier_of(job)
    mode = work_mode_of(job)
    ranked = rank_job(job, tier=tier, today=today, apply_hard_filter=False)
    inputs = {
        "tier": tier, "tier_source": tier_source, "fit": job.fit_score, "status": job.status,
        "source": job.source, "work_mode": mode, "big_company": is_big(job),
        "rank_bucket": ranked.bucket, "rank_score": ranked.score, "rank_breakdown": ranked.breakdown,
        "effort": ranked.effort, "effort_reason": ranked.effort_reason,
    }
    if job.status in CLOSED_STATUSES:
        return "already_closed", inputs
    if job.id in busy:
        return "run_active", inputs
    if is_blocked_company(job.company):
        return "blocked_company", inputs
    if SENIOR_TITLE.search(job.role or ""):
        return "senior_title", inputs
    for source in select.exclude_sources:
        hit = is_yc(job) if source.lower() == "yc" else source.lower() in f"{job.source} {job.job_url}".lower()
        if hit:
            return f"{source.lower()}_excluded", inputs
    if (include := _terms(select.title_include)) and not include.search(job.role or ""):
        return "title_not_included", inputs
    if (drop := _terms(select.title_exclude)) and drop.search(job.role or ""):
        return "title_excluded", inputs
    # Policy (2026-12-07): remote only outside Canada unless the profile explicitly allows onsite/hybrid.
    explicit_in_person = bool(set(select.work_modes) & {"hybrid", "onsite"}) or bool(select.onsite_countries)
    if mode in ("hybrid", "onsite") and not explicit_in_person:
        return "not_remote", inputs
    discovery = job.discovery_region
    scope = (getattr(discovery, "remote_scope", "") if discovery else "") or ""
    where = classify_location(job.location or "", scope)
    if where.tier == "drop":
        if where.reason == "india":
            return "india_excluded", inputs
        if where.reason == "canada only" and not (explicit_in_person and "CA" in select.onsite_countries):
            return "canada_only", inputs
        if where.reason == "not remote" and not explicit_in_person:
            return "not_remote", inputs
    if is_yc(job):
        if _FOUNDING.search(job.role or ""):
            return "yc_level_out", inputs
        if open_to_canada(job.location or "", scope) is False:
            return "yc_us_only", inputs
    if select.tiers and tier not in select.tiers:
        return "tier_out", inputs
    if select.work_modes and mode not in select.work_modes:
        return "work_mode_out", inputs
    if select.onsite_countries and mode in ("hybrid", "onsite"):
        place = _classify_place(job.location or "", "")
        region = "canada" if place.reason == "canada only" else place.region
        if _COUNTRY.get(region) not in select.onsite_countries:
            return "onsite_country_out", inputs
    floor = _min_fit(profile, tier)
    if stage.stage == "apply_fill":
        floor = max(floor or 0, job_store.FIT_APPLY_FLOOR)
    if floor and (job.fit_score or 0) < floor:
        return "fit_below", inputs
    if select.company_size == "small_only" and inputs["big_company"]:
        return "big_company_excluded", inputs
    if select.max_age_days is not None:
        posted = _posted(job)
        if posted is not None and (today - posted).days > select.max_age_days:
            return "too_old", inputs
    if select.require_no_people and job.person_count:
        return "has_people", inputs
    max_years = select.max_years_required
    if is_yc(job):
        max_years = min(max_years, YC_MAX_YEARS) if max_years is not None else YC_MAX_YEARS
    if max_years is not None and years is not None:
        needed = years(job.id)
        if needed is not None and needed > max_years:
            reason = "yc_level_out" if is_yc(job) and (select.max_years_required is None or needed <= select.max_years_required) else "too_much_experience"
            return reason, {**inputs, "years_required": needed}
    return "", inputs


def _sort_key(profile: RunProfile, job: JobSummary, *, today: date | None = None) -> tuple:
    tier, _ = tier_of(job)
    ranked = rank_job(job, tier=tier, today=today, apply_hard_filter=False)
    parts = {
        "hybrid_score": ranked.sort_key,
        "tier": _TIER_RANK[tier],
        "hiring_location": job.hiring_priority.location_rank,
        "company_size": 1 if is_big(job) else 0,
        "fit_desc": -(job.fit_score or 0),
        "posted_desc": -(_posted(job) or date.min).toordinal(),
        "created_asc": job.created_at or "",
    }
    return (*(parts[key] for key in profile.order), job.id)


def plan(profile: RunProfile, jobs: list[JobSummary], *, busy: set[str] | None = None,
         years: YearsLookup | None = None, today: date | None = None) -> tuple[list[dict], dict]:
    """Ordered items for every stage, plus a summary of counts by decision and reason."""
    busy = busy or set()
    today = today or datetime.now(timezone.utc).date()
    items: list[dict] = []
    for stage in profile.stages:
        if stage.stage == "discover":
            for source in (s for s in profile.sources if s in DISCOVER_SOURCES):
                decision = "selected" if stage.max_items > 0 else "cap_reached"
                items.append({"stage": "discover", "ref_kind": "task", "ref_id": source, "company": "", "role": "",
                              "decision": decision, "reason": "" if decision == "selected" else "cap", "inputs": {}})
            continue
        # Dossiers outside the status filter are counted nowhere: a profile over 1,000
        # dossiers must not write 1,000 rows of "wrong status".
        statuses = set(stage.statuses or profile.select.statuses or STAGE_STATUSES[stage.stage])
        taken = 0
        for job in sorted((j for j in jobs if j.status in statuses), key=lambda j: _sort_key(profile, j, today=today)):
            reason, inputs = _exclusion(profile, stage, job, busy=busy, years=years, today=today)
            if reason:
                decision = "excluded"
            elif taken >= stage.max_items:
                decision, reason = "cap_reached", "cap"
            else:
                decision, taken = "selected", taken + 1
            items.append({"stage": stage.stage, "ref_kind": "job", "ref_id": job.id, "company": job.company,
                          "role": job.role, "decision": decision, "reason": reason, "inputs": inputs})
    return items, summarize(items)


def summarize(items: list[dict]) -> dict:
    summary: dict = {}
    for stage in dict.fromkeys(item["stage"] for item in items):
        rows = [item for item in items if item["stage"] == stage]
        counts = Counter(item["decision"] for item in rows)
        summary[stage] = {
            "selected": counts["selected"], "excluded": counts["excluded"], "cap_reached": counts["cap_reached"],
            "reasons": dict(Counter(item["reason"] for item in rows if item["reason"])),
        }
    return summary
