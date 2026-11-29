"""`/api/pipeline/profiles` and `/api/pipeline/profile-runs`: save, plan and run run profiles.

Any agent or the dashboard reaches the same routes (the `job-machine` MCP server wraps
them), so a profile behaves the same whichever agent triggers it. Writes need the
`X-Job-Machine: dashboard` header like the other pipeline writes. `plan` never queues
anything. `run` follows the profile's `dry_run` unless the caller overrides it, and a
new profile is saved with `dry_run: true`.
"""
from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from app.pipeline import profile_runner, profiles
from app.pipeline.profiles import RunProfile
from app.search import _require_dashboard

router = APIRouter(prefix="/api/pipeline")


class RunOverride(BaseModel):
    # None follows the profile. False is the only way to dispatch a profile marked dry_run.
    dry_run: bool | None = None


def _profile_or_404(name: str, version: int | None = None) -> RunProfile:
    try:
        return profiles.get_profile(name, version)
    except profiles.ProfileNotFound as error:
        raise HTTPException(status_code=404, detail=f"no profile {error.args[0]}") from error


@router.get("/profile-schema")
def get_schema() -> dict:
    """The JSON Schema of a profile, for agents and the dashboard editor to validate against."""
    return RunProfile.model_json_schema()


@router.get("/profiles")
def get_profiles() -> list[dict]:
    return [profile.model_dump(mode="json") for profile in profiles.list_profiles()]


@router.get("/profiles/{name}")
def get_profile(name: str, version: int | None = None) -> dict:
    return _profile_or_404(name, version).model_dump(mode="json")


@router.get("/profiles/{name}/versions")
def get_versions(name: str) -> list[dict]:
    try:
        return profiles.list_versions(name)
    except profiles.ProfileNotFound as error:
        raise HTTPException(status_code=404, detail=f"no profile {error.args[0]}") from error


@router.put("/profiles/{name}")
def put_profile(name: str, data: RunProfile, x_job_machine: str | None = Header(default=None)) -> dict:
    """Save a new version. The name in the path and the body must agree."""
    _require_dashboard(x_job_machine)
    if data.name != name:
        raise HTTPException(status_code=422, detail="profile name does not match the path")
    return profiles.save_profile(data).model_dump(mode="json")


@router.post("/profiles/{name}/plan")
def post_plan(name: str, x_job_machine: str | None = Header(default=None)) -> dict:
    """Plan and log a dry run: every decision with its reason, nothing queued."""
    _require_dashboard(x_job_machine)
    return profile_runner.describe(profile_runner.start(_profile_or_404(name), dry_run=True)["id"])


@router.post("/profiles/{name}/runs", status_code=201)
def post_run(name: str, data: RunOverride | None = None, x_job_machine: str | None = Header(default=None)) -> dict:
    _require_dashboard(x_job_machine)
    override = data.dry_run if data else None
    return profile_runner.describe(profile_runner.start(_profile_or_404(name), dry_run=override)["id"])


@router.get("/profile-runs")
def get_runs(profile: str = "", limit: int = 50) -> list[dict]:
    return profiles.list_runs(profile, max(1, min(limit, 500)))


@router.get("/profile-runs/{run_id}")
def get_run(run_id: str) -> dict:
    try:
        return profile_runner.describe(run_id)
    except profiles.ProfileNotFound as error:
        raise HTTPException(status_code=404, detail=f"no profile run {error.args[0]}") from error
