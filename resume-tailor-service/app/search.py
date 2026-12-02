"""Dashboard Search tab: Fantastic Jobs presets and agent launches."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from app import agent_runs, fantastic, fillers, job_store, research_store, workflows
from app.fillers import learn
from app.pipeline import funnel
from app.regions import classify_location, hiring_priority
from app.models import DiscoveryRegion, JobCaptureInput

router = APIRouter()

# Browsers cannot attach a custom header to a cross site request without a CORS
# preflight, and this service grants none, so requiring it blocks drive by POSTs.
_DASHBOARD_HEADER = "dashboard"


def _require_dashboard(value: str | None) -> None:
    if value != _DASHBOARD_HEADER:
        raise HTTPException(status_code=403, detail="missing X-Job-Machine header")


class SearchRequest(BaseModel):
    preset: str
    limit: int = Field(default=25, ge=1, le=fantastic.MAX_LIMIT)
    time_frame: str = "7d"


class AgentRequest(BaseModel):
    tool: str
    task: str
    job_id: str | None = None


@router.get("/api/search/presets")
def presets() -> dict:
    return {
        "presets": [
            {"id": key, "label": p["label"], "stage": p.get("stage", "dossier"),
             "default_limit": p.get("default_limit", 20)}
            for key, p in fantastic.PRESETS.items()
        ],
        # superseded_by: the pipeline replaced this task (M7); the UI shows a hint.
        "tasks": [{"id": key, "label": t["label"], "superseded_by": t.get("superseded_by", "")}
                  for key, t in agent_runs.TASKS.items()],
        "tools": list(agent_runs.TOOLS),
    }


@router.get("/api/search/usage")
def usage() -> dict:
    return fantastic.usage_summary()


@router.post("/api/search/run")
def run(data: SearchRequest, x_job_machine: str | None = Header(default=None)) -> dict:
    _require_dashboard(x_job_machine)
    try:
        return fantastic.run_search(data.preset, data.limit, data.time_frame)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except RuntimeError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


@router.post("/api/agents/run")
def run_agent(data: AgentRequest, x_job_machine: str | None = Header(default=None)) -> dict:
    _require_dashboard(x_job_machine)
    try:
        return agent_runs.start(data.tool, data.task, data.job_id)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@router.get("/api/agents/runs")
def runs() -> list[dict]:
    return agent_runs.recent()


class WorkflowClaim(BaseModel):
    session: str = Field(pattern=r"^Workflow [0-9a-f]{32}$")
    filling: bool


@router.post("/api/jobs/{job_id}/workflow-claim")
def claim_workflow(job_id: str, data: WorkflowClaim, x_job_machine: str | None = Header(default=None)):
    _require_dashboard(x_job_machine)
    try:
        return job_store.claim_pipeline_job(job_id, data.session, filling=data.filling)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


class QuickFillRequest(BaseModel):
    session: str = Field(default="", max_length=120)
    # handoff gives the filled TaskSpace to Harsh; close is for test runs only.
    finish: Literal["handoff", "close"] = "handoff"


@router.post("/api/jobs/{job_id}/quick-fill")
def quick_fill(
    job_id: str,
    data: QuickFillRequest | None = None,
    x_job_machine: str | None = Header(default=None),
) -> dict:
    """Fill the basic details of the dossier's ATS form in Ego Lite. Never submits."""
    _require_dashboard(x_job_machine)
    data = data or QuickFillRequest()
    try:
        return fillers.quick_fill(job_id, session=data.session, finish=data.finish)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except fillers.QuickFillRefused as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.post("/api/quick-fill/learn")
def quick_fill_learn(x_job_machine: str | None = Header(default=None)) -> list[dict]:
    """Read handed back quick fill spaces now; spaces Harsh still holds are left alone."""
    _require_dashboard(x_job_machine)
    return learn.learn_from_handoffs()


@router.get("/api/quick-fill/learned")
def quick_fill_learned(status: str = "pending") -> dict:
    return learn.list_learned(status)


class LearnApproveRequest(BaseModel):
    # None approves every learned answer for the dossier.
    labels: list[str] | None = None


@router.post("/api/quick-fill/learned/{job_id}/approve")
def quick_fill_learned_approve(
    job_id: str,
    data: LearnApproveRequest | None = None,
    x_job_machine: str | None = Header(default=None),
) -> dict:
    """Harsh's OK: append the chosen learned answers to docs/PERSONAL-ANSWERS.md."""
    _require_dashboard(x_job_machine)
    try:
        return learn.approve(job_id, (data or LearnApproveRequest()).labels)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


class ResolveApplyRequest(BaseModel):
    session: str = Field(default="", max_length=120)
    # False keeps it to plain HTTP; True may read a Cloudflare guarded page in Ego Lite.
    browser: bool = False


@router.post("/api/jobs/{job_id}/resolve-apply")
def resolve_apply(
    job_id: str,
    data: ResolveApplyRequest | None = None,
    x_job_machine: str | None = Header(default=None),
) -> dict:
    """Resolve a Himalayas page or ?gh_jid / ?ashby_jid embed to the employer's posting and
    PATCH apply_url. Writes only apply_url plus one activity; never opens a form."""
    _require_dashboard(x_job_machine)
    data = data or ResolveApplyRequest()
    try:
        return fillers.resolve_apply_url(job_id, session=data.session, browser=data.browser)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


class WorkflowRequest(BaseModel):
    job_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    goal: Literal["research", "prepare", "fill", "submit"] = "research"
    retry: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    exclude: list[str] = Field(default_factory=list, max_length=10)


@router.post("/api/workflows")
def start_workflow(data: WorkflowRequest, x_job_machine: str | None = Header(default=None)) -> dict:
    _require_dashboard(x_job_machine)
    try:
        return workflows.start(data.job_id, data.goal, data.retry, data.exclude)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.get("/api/workflows")
def list_workflows() -> list[dict]:
    return workflows.recent()


class ResearchItem(BaseModel):
    """What a portal sweep (Cursor, OpenCode, Claude) stages for review."""

    company: str
    role: str
    url: str
    source: str
    location: str = ""
    remote_scope: str = ""
    open_to_canada: bool | None = None
    visa: str | None = None
    salary: str = ""
    posted: str = ""
    jd_text: str = ""
    notes: str = ""
    preset: str = "portal-sweep"


@router.get("/api/research")
def research(preset: str | None = None, status: str | None = None) -> list[dict]:
    items = research_store.list_items(preset, status)
    rows = []
    for item in items:
        row = {k: v for k, v in item.items() if k != "jd_text"}
        rank = hiring_priority(row)
        rows.append((rank.order, {**row, "hiring_label": rank.label}))
    return [row for _, row in sorted(rows, key=lambda entry: entry[0])]


@router.post("/api/research", status_code=201)
def add_research(data: ResearchItem, x_job_machine: str | None = Header(default=None)) -> dict:
    _require_dashboard(x_job_machine)
    item = data.model_dump()
    region = _discovery_region(item)
    item.update(tier=region.tier, region=region.region)
    tracked = job_store.find_matching_job(data.company, data.role, data.url)
    item["tracked_dossier"] = tracked.id if tracked else None
    doc, created = research_store.add(item)
    return {"created": created, "item": {k: v for k, v in doc.items() if k != "jd_text"}}


def _discovery_region(item: dict) -> DiscoveryRegion:
    tier, region = item.get("tier"), item.get("region") or ""
    scope = item.get("remote_scope") or ""
    if tier == "A" and region == "unspecified":
        tier = "unknown"
    if tier not in {"A", "A2", "E", "drop", "unknown"}:
        where = classify_location(item.get("location") or "", scope, description=item.get("jd_text") or "")
        tier, region = where.tier, where.region
        if tier == "A" and item.get("open_to_canada") is False:
            tier, region = "unknown", "unspecified"
    return DiscoveryRegion(tier=tier, region=region, remote_scope=scope, posted=item.get("posted") or "")


@router.post("/api/research/{item_id}/promote")
def promote(item_id: str, x_job_machine: str | None = Header(default=None)) -> dict:
    _require_dashboard(x_job_machine)
    item = research_store.get(item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="research item not found")
    region = _discovery_region(item)
    job, created = job_store.capture_job(JobCaptureInput(
        discovery_region=region,
        company=item["company"], role=item["role"], job_url=item.get("url", ""),
        source=item.get("source", "Research"), location=item.get("location", ""),
        work_mode="remote" if ("remote" in item.get("preset", "") or
                               item.get("source") in {"Himalayas", "Remotive", "Jobicy", "Working Nomads", "Remote OK"}) else "",
        jd_text=item.get("jd_text", ""),
        notes=f"Promoted from research ({item.get('preset')}). Remote scope: {item.get('remote_scope') or 'unspecified'}. "
              f"Open to Canada: {item.get('open_to_canada')}. Tier {region.tier} ({region.region or 'unknown'}). Needs a fit score.",
        next_action="Score fit (AGENTS.md rule 2)",
        session=f"Research {item.get('preset')}",
    ))
    research_store.set_status(item_id, "promoted", dossier_id=job.id)
    funnel.record_safely("promoted", item_id=item_id, job_id=job.id, source=item.get("source", ""))
    return {"dossier_id": job.id, "created": created}


@router.post("/api/research/{item_id}/dismiss")
def dismiss(item_id: str, x_job_machine: str | None = Header(default=None)) -> dict:
    _require_dashboard(x_job_machine)
    item = research_store.set_status(item_id, "dismissed")
    if item is None:
        raise HTTPException(status_code=404, detail="research item not found")
    funnel.record_safely("dismissed", item_id=item_id, source=item.get("source", ""))
    return {"ok": True}
