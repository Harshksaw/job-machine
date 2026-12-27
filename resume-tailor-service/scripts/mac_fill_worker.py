#!/usr/bin/env python3
"""Mac thin-node fill worker for hybrid Linux VPS + Mac deployments.

Polls the remote Job Machine API (`JOB_MACHINE_API`, e.g. over Tailscale) for `ready`
dossiers on supported ATS forms (Ashby, Greenhouse, Lever, Wellfound), runs local Ego
Lite Quick Fill using this Mac's `docs/PERSONAL-ANSWERS.md` and `./resume.pdf` (so PII
never needs to live on the VPS), and posts only field labels/handoff status back.

    JOB_MACHINE_API=http://100.x.y.z:8420 .venv/bin/python scripts/mac_fill_worker.py --once
    JOB_MACHINE_API=http://100.x.y.z:8420 .venv/bin/python scripts/mac_fill_worker.py --every 60 --limit 3
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
import os

SERVICE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVICE))

from app import fillers, job_store, service_url  # noqa: E402
from app.models import JobWorkspace  # noqa: E402

SETTLED = frozenset({"applied", "interview", "offer", "rejected"})
DEFAULT_MIN_FIT = 6
ERROR_TITLE = "Quick fill error (Mac worker)"
DEFAULT_STATE_PATH = SERVICE / "data" / "mac_fill_state.json"
DEFAULT_MAX_ATTEMPTS = 2
DEFAULT_COOLDOWN_SECONDS = 6 * 3600


def _load_state(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("cooldowns"), dict):
            return data
    except (OSError, ValueError):
        pass
    return {"cooldowns": {}}


def _save_state(path: Path, state: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def _record_cooldown(path: Path, job_id: str, reason: str, *, now: float, cooldown_seconds: int) -> None:
    state = _load_state(path)
    cooldowns = state.setdefault("cooldowns", {})
    prev = cooldowns.get(job_id) or {}
    attempts = int(prev.get("attempts") or 0) + 1
    cooldowns[job_id] = {
        "attempts": attempts,
        "until": now + max(60, cooldown_seconds),
        "reason": str(reason or "error")[:200],
    }
    _save_state(path, state)


def _clear_cooldown(path: Path, job_id: str) -> None:
    state = _load_state(path)
    cooldowns = state.get("cooldowns") or {}
    if job_id in cooldowns:
        del cooldowns[job_id]
        _save_state(path, state)


def _headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    base = {"X-Job-Machine": "dashboard", "Content-Type": "application/json"}
    if extra:
        base.update(extra)
    return service_url.api_headers(base)


def _needs_fill(
    job: JobWorkspace,
    min_fit: int,
    session: str = "",
    *,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> bool:
    if job.status != "ready":
        return False
    if (job.fit_score or 0) < min_fit:
        return False
    if any(a.kind == "applied" for a in job.activities):
        return False
    if any(a.title == fillers.HANDOFF_TITLE for a in job.activities):
        return False
    if sum(1 for a in job.activities if a.title == ERROR_TITLE) >= max_attempts:
        return False
    if session:
        blocking, _ = job_store.claim_conflict(job, session)
        if blocking:
            return False
    url = (job.apply_url or job.job_url or "").strip()
    return fillers.pick_filler(url) != "unsupported"


def run_cycle(
    *,
    client: httpx.Client | None = None,
    limit: int = 3,
    min_fit: int = DEFAULT_MIN_FIT,
    dry_run: bool = False,
    runner=None,
    answers_path: Path | None = None,
    resume_path: Path | None = None,
    state_path: Path | None = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    cooldown_seconds: int = DEFAULT_COOLDOWN_SECONDS,
    now: float | None = None,
) -> list[dict]:
    base = service_url.api_url()
    own = client is None
    # The full job list is about 3 MB; over a Tailscale relay it can take 30 s or more.
    http = client or httpx.Client(base_url=base, timeout=float(os.environ.get("JM_HTTP_TIMEOUT", "120")))

    # Pipeline runs live on the VPS, not in this Mac's store: ask the API whether the run
    # behind a "Claimed by pipeline <id>" activity has finished, so its claim stops blocking.
    def _run_status(run_id: str) -> str | None:
        resp = http.get(f"/api/pipeline/runs/{run_id}", headers=_headers())
        return resp.json().get("status") if resp.status_code == 200 else None

    job_store.PIPELINE_RUN_STATUS = _run_status
    sp = state_path or DEFAULT_STATE_PATH
    ts = time.time() if now is None else now
    state = _load_state(sp)
    cooldowns = state.get("cooldowns") or {}
    results: list[dict] = []
    try:
        resp = http.get("/api/jobs", headers=_headers())
        resp.raise_for_status()
        summaries = resp.json() if isinstance(resp.json(), list) else []
        applied_companies = {
            (row.get("company") or "").strip().lower()
            for row in summaries
            if row.get("status") in ("applied", "interview") and (row.get("company") or "").strip()
        }
        ready_rows = [
            row for row in summaries
            if row.get("id")
            and row.get("status") == "ready"
            and (row.get("company") or "").strip().lower() not in applied_companies
        ]
        ready_rows.sort(
            key=lambda row: (
                row.get("hiring_priority", {}).get("order", 99)
                if isinstance(row.get("hiring_priority"), dict)
                else 99,
                -(row.get("fit_score") or 0),
            )
        )
        session = f"mac fill worker {datetime.now(timezone.utc):%Y-%m-%d}"
        candidates: list[JobWorkspace] = []
        for row in ready_rows:
            job_id = row.get("id")
            if not job_id or row.get("status") in SETTLED:
                continue
            cd = cooldowns.get(job_id) or {}
            if float(cd.get("until") or 0.0) > ts:
                continue
            detail_resp = http.get(f"/api/jobs/{job_id}", headers=_headers())
            if detail_resp.status_code != 200:
                continue
            job = JobWorkspace.model_validate(detail_resp.json())
            if (job.company or "").strip().lower() in applied_companies:
                continue
            if _needs_fill(job, min_fit, session=session, max_attempts=max_attempts):
                candidates.append(job)
            if len(candidates) >= limit:
                break

        for job in candidates:
            url = (job.apply_url or job.job_url or "").strip()
            ats = fillers.pick_filler(url)
            if dry_run:
                results.append({"job_id": job.id, "company": job.company, "ats": ats, "status": "would_fill"})
                continue
            try:
                claim_resp = http.post(
                    f"/api/jobs/{job.id}/workflow-claim",
                    headers=_headers(),
                    json={"session": session, "filling": True},
                )
            except httpx.HTTPError as exc:
                _record_cooldown(sp, job.id, f"claim failed: {exc}", now=ts, cooldown_seconds=cooldown_seconds)
                results.append({"job_id": job.id, "company": job.company, "ats": ats, "status": "claim_error", "spaceId": None})
                continue
            if claim_resp.status_code == 409:
                continue
            if claim_resp.status_code >= 400:
                _record_cooldown(
                    sp,
                    job.id,
                    f"claim HTTP {claim_resp.status_code}",
                    now=ts,
                    cooldown_seconds=cooldown_seconds,
                )
                results.append({"job_id": job.id, "company": job.company, "ats": ats, "status": "claim_error", "spaceId": None})
                continue

            payload = fillers.build_payload(job, answers_path=answers_path, resume_path=resume_path)
            fill_kwargs = {"runner": runner} if runner is not None else {}
            res = fillers.run_filler(ats, payload, **fill_kwargs)
            if not payload["resume"]:
                res["errors"].append("resume.pdf not found")
            flags = list(res.get("hallucination_flags") or [])
            if flags:
                res["ok"] = False
                res["errors"].append(f"DOM verification flagged possible hallucination on: {', '.join(flags)}")
            status = "filled" if not res["errors"] else "error"
            res.update(status=status, ats=ats, session=session)
            detail = fillers._handoff_detail(res)
            title = ERROR_TITLE if (status == "error" and res.get("spaceId") is None) else fillers.HANDOFF_TITLE
            write_failed = ""
            try:
                post_resp = http.post(
                    f"/api/jobs/{job.id}/activity",
                    headers=_headers(),
                    json={"kind": "note", "title": title, "detail": detail, "session": session},
                )
                post_resp.raise_for_status()
                if res.get("spaceId") is not None:
                    patch_resp = http.patch(
                        f"/api/jobs/{job.id}",
                        params={"session": session},
                        headers=_headers(),
                        json={"next_action": fillers.NEXT_ACTION.format(space=res["spaceId"])},
                    )
                    patch_resp.raise_for_status()
            except httpx.HTTPError as exc:
                write_failed = f"vps write failed: {exc}"

            if write_failed or status == "error" or res.get("spaceId") is None:
                reason = write_failed or "; ".join(res.get("errors") or []) or "missing spaceId"
                _record_cooldown(sp, job.id, reason, now=ts, cooldown_seconds=cooldown_seconds)
            else:
                _clear_cooldown(sp, job.id)
            results.append({
                "job_id": job.id,
                "company": job.company,
                "ats": ats,
                "status": "write_error" if write_failed else status,
                "spaceId": res.get("spaceId"),
            })
        return results
    finally:
        if own:
            http.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--every", type=int, default=60)
    parser.add_argument("--limit", type=int, default=3)
    parser.add_argument("--min-fit", type=int, default=DEFAULT_MIN_FIT)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    while True:
        try:
            rows = run_cycle(limit=args.limit, min_fit=args.min_fit, dry_run=args.dry_run)
            print(f"{datetime.now():%H:%M} mac-fill-worker: {rows}", flush=True)
        except Exception as exc:
            print(f"{datetime.now():%H:%M} mac-fill-worker error: {exc}", flush=True)
        if args.once:
            return 0
        time.sleep(max(10, args.every))


if __name__ == "__main__":
    raise SystemExit(main())
