"""The `job-machine` MCP server (spec 13.3): dossier and pipeline tools for any agent.

    cd resume-tailor-service
    uv run python -m app.mcp_server            # stdio transport

Claude Code, Cursor, Codex, Antigravity and in process agents all get the same tools
instead of curl instructions. It talks HTTP to the service at `JOB_MACHINE_API`
(default http://127.0.0.1:8420), so it works against whichever copy of the service is
running and holds no data of its own.

Tools: get_dossier, list_dossiers, patch_dossier, quick_fill, enqueue_run, run_status,
preview_email, send_email, search_mail_events (also as search_mail, the spec name). `patch_dossier` changes only the fields the caller names and never
sets status `applied` (that is an `applied` activity after a real submission, AGENTS.md
rule 8). `send_email` sends only with the confirm token of an approved `preview_email`.
`search_mail_events` reads stored mail sync results, never Gmail.
"""
from __future__ import annotations

import os
from typing import Any

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from app import service_url

DEFAULT_API = service_url.DEFAULT_API
# The service's guard header for writes (app/search.py _require_dashboard).
_WRITE_HEADERS = {"X-Job-Machine": "dashboard"}
# Fields a patch may never touch: identity, history, and the application record.
_READ_ONLY = frozenset({"id", "activities", "revisions", "created_at", "updated_at"})
_LIST_FIELDS = ("id", "company", "role", "status", "fit_score", "priority", "location", "work_mode",
                "job_url", "next_action", "deadline", "updated_at")
MAX_LIST = 200


class Api:
    """Thin client over the service routes the tools use."""

    def __init__(self, client: httpx.Client | None = None, base_url: str | None = None):
        base = (base_url or service_url.api_url()).rstrip("/")
        self._client = client or httpx.Client(base_url=base, timeout=30)

    def request(self, method: str, path: str, **kwargs) -> Any:
        kwargs["headers"] = service_url.api_headers(kwargs.get("headers"))
        try:
            response = self._client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise ToolError(f"job machine service unreachable: {type(exc).__name__}") from exc
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail", response.text)
            except ValueError:
                detail = response.text
            raise ToolError(f"HTTP {response.status_code}: {str(detail)[:300]}")
        return response.json() if response.content else None


def _safe_id(value: str, label: str) -> str:
    value = (value or "").strip()
    if not value or not all(ch.isalnum() or ch in "-_" for ch in value):
        raise ToolError(f"invalid {label} {value!r}")
    return value


def build_server(api: Api | None = None) -> MCPServer:
    api = api or Api()
    server = MCPServer(
        "job-machine",
        instructions=(
            "Dossiers and pipeline runs of Harsh's job search service. Read AGENTS.md before "
            "acting on a dossier. These tools never submit applications. send_email sends real mail: call preview_email, show Harsh the preview, and send only after he approves it."
        ),
    )

    @server.tool()
    def get_dossier(job_id: str, include_revisions: bool = False) -> dict:
        """One dossier by id: fields, answers and activities (revisions only when asked)."""
        job = api.request("GET", f"/api/jobs/{_safe_id(job_id, 'job id')}")
        if not include_revisions:
            job.pop("revisions", None)
        return job

    @server.tool()
    def list_dossiers(status: str = "", q: str = "", min_fit: int | None = None, limit: int = 50) -> list[dict]:
        """Dossier summaries, optionally by status, a text match on company, role, source,
        location or next action, and a minimum fit score. Newest first, at most 200."""
        params = {key: value for key, value in (("status", status), ("q", q)) if value}
        jobs = api.request("GET", "/api/jobs", params=params)
        if min_fit is not None:
            jobs = [job for job in jobs if (job.get("fit_score") or 0) >= min_fit]
        jobs.sort(key=lambda job: job.get("updated_at") or "", reverse=True)
        return [{key: job.get(key) for key in _LIST_FIELDS} for job in jobs[:max(0, min(limit, MAX_LIST))]]

    @server.tool()
    def patch_dossier(job_id: str, fields: dict[str, Any], session: str = "mcp") -> dict:
        """Change only the named dossier fields (PATCH): fields left out are untouched.
        The caller owns what it sends. Never sets status `applied`; log a real submission
        as an `applied` activity instead (AGENTS.md rule 8)."""
        if not fields:
            raise ToolError("no fields to change")
        blocked = sorted(set(fields) & _READ_ONLY)
        if blocked:
            raise ToolError(f"read only fields: {', '.join(blocked)}")
        if str(fields.get("status", "")).strip().lower() == "applied":
            raise ToolError("patch_dossier never sets status applied")
        job = api.request("PATCH", f"/api/jobs/{_safe_id(job_id, 'job id')}", json=fields,
                          params={"session": session or "mcp"})
        job.pop("revisions", None)
        return job

    @server.tool()
    def quick_fill(job_id: str, session: str = "") -> dict:
        """Fill the basic details (name, contact, links, resume, Canada work authorization)
        of the dossier's Ashby, Greenhouse or Lever form in Ego Lite and hand the space to
        Harsh. Never submits. Free text questions are listed, not answered."""
        return api.request("POST", f"/api/jobs/{_safe_id(job_id, 'job id')}/quick-fill",
                           json={"session": session}, headers=_WRITE_HEADERS, timeout=120)

    @server.tool()
    def enqueue_run(pipeline: str, job_ids: list[str] | None = None) -> dict:
        """Queue a pipeline run: `packet` with dossier ids, or a task pipeline
        (mail_sync, liveness_sweep, remote_boards, ats_watchlist) with none."""
        ids = [_safe_id(job_id, "job id") for job_id in job_ids or []]
        return api.request("POST", "/api/pipeline/runs", json={"pipeline": pipeline, "job_ids": ids},
                           headers=_WRITE_HEADERS)

    @server.tool()
    def run_status(run_id: str = "", job_id: str = "", pipeline: str = "", limit: int = 20) -> dict:
        """One run with its steps and attempts by id, or `{"runs": [...]}`, the newest
        runs filtered by dossier id or pipeline name."""
        if run_id:
            return api.request("GET", f"/api/pipeline/runs/{_safe_id(run_id, 'run id')}")
        params: dict = {"limit": max(1, min(limit, 500))}
        if job_id:
            params["job_id"] = job_id
        if pipeline:
            params["pipeline"] = pipeline
        return {"runs": api.request("GET", "/api/pipeline/runs", params=params)}

    @server.tool()
    def list_profiles(name: str = "") -> dict:
        """One saved run profile by name, or `{"profiles": [...]}`, the newest version of
        each. A profile is the agent neutral recipe for a day's work: which dossiers, what
        order, which stages."""
        if name:
            return api.request("GET", f"/api/pipeline/profiles/{_safe_id(name, 'profile name')}")
        return {"profiles": api.request("GET", "/api/pipeline/profiles")}

    @server.tool()
    def profile_schema() -> dict:
        """The JSON Schema a run profile must satisfy. Read it before save_profile."""
        return api.request("GET", "/api/pipeline/profile-schema")

    @server.tool()
    def save_profile(profile: dict[str, Any]) -> dict:
        """Save a new version of a run profile (validated against profile_schema). Profiles
        default to dry_run true, so saving one never queues work."""
        name = _safe_id(str(profile.get("name", "")), "profile name")
        return api.request("PUT", f"/api/pipeline/profiles/{name}", json=profile, headers=_WRITE_HEADERS)

    @server.tool()
    def plan_profile(name: str) -> dict:
        """Dry run a profile against the live dossiers: every item with its decision and
        reason code, nothing queued. Do this before run_profile."""
        return api.request("POST", f"/api/pipeline/profiles/{_safe_id(name, 'profile name')}/plan",
                           headers=_WRITE_HEADERS)

    @server.tool()
    def run_profile(name: str, dry_run: bool = True) -> dict:
        """Run a profile. Defaults to a dry run; pass dry_run false to queue the selected
        items through the packet pipeline and workflows. Never submits an application."""
        return api.request("POST", f"/api/pipeline/profiles/{_safe_id(name, 'profile name')}/runs",
                           json={"dry_run": dry_run}, headers=_WRITE_HEADERS)

    @server.tool()
    def profile_run_status(run_id: str = "", profile: str = "", limit: int = 20) -> dict:
        """One profile run with its items by id, or `{"runs": [...]}`, the newest runs
        (optionally of one profile)."""
        if run_id:
            return api.request("GET", f"/api/pipeline/profile-runs/{_safe_id(run_id, 'run id')}")
        return {"runs": api.request("GET", "/api/pipeline/profile-runs",
                                    params={"profile": profile, "limit": max(1, min(limit, 500))})}

    @server.tool()
    def search_mail_events(company: str = "", outcome: str = "", status: str = "", since: str = "",
                           q: str = "", limit: int = 50) -> list[dict]:
        """Stored mail sync results, newest first. `outcome` is rejected, interview,
        assessment or reply; `status` is written, duplicate, held, unmatched or ignored;
        `since` is YYYY-MM-DD. Reads what mail sync stored, never the inbox."""
        params = {key: value for key, value in (("company", company), ("outcome", outcome), ("status", status),
                                                 ("since", since), ("q", q)) if value}
        params["limit"] = max(1, min(limit, 500))
        return api.request("GET", "/api/pipeline/mail/events", params=params)

    @server.tool()
    def preview_email(to: list[str], subject: str, body: str, attachments: list[str] | None = None,
                      cc: list[str] | None = None, links: list[dict[str, str]] | None = None,
                      job_id: str = "") -> dict:
        """Check an email and return exactly what would be sent, with a `confirm_token`.
        Sends nothing. Show the preview to Harsh; only his approval allows `send_email`.
        Attachments are paths under resume-tailor-service/data/ (or GMAIL_ATTACH_DIRS).
        `links` is up to 4 `{label, url}` buttons (https only). The mail goes out as light HTML with
        a plain text fallback. Dashes and hyphenated words are refused (house style)."""
        return api.request("POST", "/api/pipeline/mail/send/preview", headers=_WRITE_HEADERS,
                           json={"to": to, "subject": subject, "body": body, "cc": cc or [],
                                 "attachments": attachments or [], "links": links or [],
                                 "job_id": job_id})

    @server.tool()
    def send_email(to: list[str], subject: str, body: str, confirm_token: str,
                   attachments: list[str] | None = None, cc: list[str] | None = None,
                   links: list[dict[str, str]] | None = None, job_id: str = "", allow_repeat: bool = False) -> dict:
        """SENDS a real email. `confirm_token` must come from `preview_email` of this exact
        message and Harsh must have approved that preview; an edit makes it stale. With
        `job_id` the send is logged on the dossier. Refuses a repeat of the same subject to
        the same recipient unless `allow_repeat`."""
        if not confirm_token:
            raise ToolError("confirm_token is required; call preview_email first")
        return api.request("POST", "/api/pipeline/mail/send", headers=_WRITE_HEADERS,
                           json={"to": to, "subject": subject, "body": body, "cc": cc or [],
                                 "attachments": attachments or [], "links": links or [],
                                 "job_id": job_id, "allow_repeat": allow_repeat, "confirm_token": confirm_token})

    @server.tool()
    def watcher_status() -> dict:
        """Unified zero-token Watcher snapshot: credit pacing, per-model quotas, plan
        headroom, active/deferred pipelines, legacy workflows, stuck applying dossiers,
        and wording feedback counts."""
        return api.request("GET", "/api/pipeline/watcher")

    @server.tool()
    def monitor_status() -> dict:
        """Unified Mission Control snapshot across live steps, queue breakdown, email pacing,
        mail_sync alerts, scheduled tasks, quotas, and Mac autonomous loop heartbeat."""
        return api.request("GET", "/api/pipeline/monitor")

    @server.tool()
    def list_wording_feedback(scope: str = "", kind: str = "") -> list[dict]:
        """List saved wording rules and captured before/after edits."""
        params = {key: value for key, value in (("scope", scope), ("kind", kind)) if value}
        return api.request("GET", "/api/pipeline/wording", params=params)

    @server.tool()
    def add_wording_feedback(rule: str = "", scope: str = "all", before: str = "",
                             after: str = "", note: str = "") -> dict:
        """Save an explicit wording rule OR a before/after phrasing correction so future
        cover letters, answers, outreach notes, emails, and reviews follow your voice."""
        if rule.strip():
            return api.request(
                "POST",
                "/api/pipeline/wording/rules",
                headers=_WRITE_HEADERS,
                json={"rule": rule, "scope": scope or "all", "note": note, "source": "mcp", "enabled": True},
            )
        if before.strip() and after.strip():
            return api.request(
                "POST",
                "/api/pipeline/wording/edits",
                headers=_WRITE_HEADERS,
                json={"scope": scope or "all", "before": before, "after": after, "note": note, "source": "mcp"},
            )
        raise ToolError("provide either rule or both before and after")

    # The name spec 13.3 uses, for clients built against the spec.
    server.tool(name="search_mail", description="Same as search_mail_events: stored mail sync results, "
                "never the inbox.")(search_mail_events)

    return server


def main() -> None:
    build_server().run("stdio")


if __name__ == "__main__":
    main()
