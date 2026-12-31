"""Code steps of the packet pipeline: plain Python, no LLM.

Each builder returns a `StepSpec(kind="code")` whose result writes only the fields the
step owns. Network calls go through an injectable `ats.Http` so tests never touch a
live site.

Design: docs/superpowers/specs/2026-11-26-agent-orchestrator-design.md section 4.
"""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

from app import job_store
from app.models import JobActivityInput, JobWorkspace
from app.pipeline import ats, obscura
from app.pipeline.runner import Pipeline, StepContext, StepFailed, StepResult, StepSpec

# Below this a JD is too thin to score or tailor against; the agent fallback takes over.
JD_MIN_CHARS = 800
# Statuses that mean the application already went out.
_SUBMITTED_STATUSES = frozenset({"applied", "interview", "offer", "rejected"})


def _session(ctx: StepContext) -> str:
    return f"pipeline {ctx.run.id}"


_APPLIED = "already applied"
_OWN = "own claim"


def _claim_conflict(job: JobWorkspace, session: str, allow_applied: bool = False) -> str:
    """"" when the run may claim the dossier, else why not. The claim window and which
    claims count as released live in job_store.claim_conflict, shared with workflows and
    quick fill. `allow_applied` is for outreach: contacting a company after applying is
    the follow up, so only the apply pipeline stops at an applied dossier."""
    if not allow_applied and (job.status in _SUBMITTED_STATUSES or any(a.kind == "applied" for a in job.activities)):
        return _APPLIED
    blocking, own = job_store.claim_conflict(job, session)
    if blocking:
        return f"claimed by another session: {blocking}"[:200]
    return _OWN if own else ""


def _claim(ctx: StepContext, allow_applied: bool = False) -> StepResult:
    """Claim the dossier for this run, the way interactive agents do (AGENTS.md).

    The check runs on the dossier as it is inside the write transaction, not on the step
    snapshot, so two runs cannot both claim it. The claim is an activity, not a field
    write, so it goes through `job_store.add_activity_unless` and sits outside the
    runner's owned field check, which covers `StepResult.writes` only."""
    session = _session(ctx)
    job, conflict = job_store.add_activity_unless(
        ctx.job.id,
        JobActivityInput(kind="note", title=f"Claimed by {session}", session=session,
                         external_id=f"pipeline-claim-{ctx.run.id}"),
        lambda current: _claim_conflict(current, session, allow_applied),
    )
    if job is None:
        raise StepFailed(f"dossier {ctx.job.id} no longer exists")
    if conflict == _APPLIED:
        return StepResult(output={"claimed": False}, stop="cancelled", reason=_APPLIED)
    if conflict and conflict != _OWN:
        raise StepFailed(conflict)
    return StepResult(output={"claimed": True})


def claim_step(deps: tuple[str, ...] = (), allow_applied: bool = False) -> StepSpec:
    if allow_applied:
        return StepSpec("claim", "code", deps=deps, run=lambda ctx: _claim(ctx, allow_applied=True))
    return StepSpec("claim", "code", deps=deps, run=_claim)


def _urls(ctx: StepContext) -> list[str]:
    seen: list[str] = []
    for url in (ctx.job.apply_url, ctx.job.job_url):
        url = (url or "").strip()
        if url and url not in seen:
            seen.append(url)
    return seen


def fetch_jd_step(http: ats.Http | None = None, deps: tuple[str, ...] = (),
                  render: Callable[[str], obscura.Render] | None = None) -> StepSpec:
    def fetch(ctx: StepContext) -> StepResult:
        existing = (ctx.job.jd_text or "").strip()
        if len(existing) >= JD_MIN_CHARS:
            return StepResult(output={"source": "existing"})
        best_kind, best = "", ""
        best_comp = ""
        best_fields: list = []
        get = ats.http if http is None else http
        for url in _urls(ctx):
            details = ats.fetch_details(url, get, include_form=False)
            if len(details.description) > len(best):
                best_kind, best = details.kind, details.description
            if details.compensation and not best_comp:
                best_comp = details.compensation
            if details.form_fields and not best_fields:
                best_fields = list(details.form_fields)
        tried: list[str] = []
        render_page = render if render is not None else (obscura.render if obscura.enabled() else None)
        if render_page is not None and len(best) < JD_MIN_CHARS:
            for url in _urls(ctx):
                page = render_page(url)
                tried.append(page.kind)
                if page.kind == "ok" and len(page.text) > len(best):
                    best_kind, best = "obscura", page.text
        writes: dict = {}
        if len(best) > len(existing):
            writes["jd_text"] = best
        if best_comp and not (ctx.job.compensation or "").strip():
            writes["compensation"] = best_comp
        if best_fields and not ctx.job.form_fields:
            writes["form_fields"] = [field.model_dump() for field in best_fields]
        chars = len(best) if "jd_text" in writes else len(existing)
        output: dict = {"source": best_kind if "jd_text" in writes else "existing", "chars": chars}
        if "compensation" in writes:
            output["compensation"] = best_comp
        if "form_fields" in writes:
            output["form_fields"] = len(best_fields)
        if tried and best_kind != "obscura":
            output["render"] = "blocked" if "blocked" in tried else tried[-1]
        if chars < JD_MIN_CHARS:
            # The agent fallback (M4) picks this up; the step itself does not fail.
            output["needs_agent"] = True
        return StepResult(output=output, writes=writes)

    return StepSpec("fetch_jd", "code", deps=deps, owns=("jd_text", "compensation", "form_fields"), run=fetch)


# --- company_pages: the employer's own public pages, fetched ahead of company_context ---

PAGE_CHARS = 3000  # kept per page
MAX_EXTRA_PAGES = 2  # about and team, after the home page
# Links that are not the employer: job boards, ATS hosts, social and data sites.
_NOT_EMPLOYER = (
    "linkedin.com", "twitter.com", "x.com", "facebook.com", "instagram.com", "youtube.com", "github.com",
    "wellfound.com", "ycombinator.com", "ashbyhq.com", "greenhouse.io", "lever.co", "workable.com",
    "himalayas.app", "indeed.com", "crunchbase.com", "glassdoor.com",
)


def _host(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def pick_company_site(links: tuple[str, ...], job_host: str, company: str) -> str:
    """Origin of the link most likely to be the employer's own site, or "". A host that
    contains the company name wins; else the first link that is not a board or social site."""
    slug = re.sub(r"[^a-z0-9]", "", company.lower())
    job_host = job_host[4:] if job_host.startswith("www.") else job_host
    candidates: list[str] = []
    for url in links:
        host = _host(url)
        if not host or host == job_host or any(host == bad or host.endswith("." + bad) for bad in _NOT_EMPLOYER):
            continue
        origin = f"{urlparse(url).scheme}://{urlparse(url).hostname}/"
        if origin not in candidates:
            candidates.append(origin)
    for origin in candidates:
        if slug and slug in _host(origin).replace("-", ""):
            return origin
    return candidates[0] if candidates else ""


def _page_kind(url: str) -> str:
    path = (urlparse(url).path or "").lower()
    if "about" in path:
        return "about"
    if "team" in path or "people" in path:
        return "team"
    return ""


def company_pages_step(deps: tuple[str, ...] = (),
                       render: Callable[[str], obscura.Render] | None = None) -> StepSpec:
    """Fetch the employer's home, about and team pages through Obscura (public pages only)
    and keep trimmed text in the step output, where company_context reads it. Never fails
    the run: with Obscura off, blocked or the site unknown it records why and moves on."""

    def fetch(ctx: StepContext) -> StepResult:
        render_page = render if render is not None else (obscura.render if obscura.enabled() else None)
        if render_page is None:
            return StepResult(output={"pages": [], "skipped": "obscura off"})
        urls = _urls(ctx)
        blocked, links = 0, ()
        for url in urls:
            page = render_page(url)
            blocked += page.kind == "blocked"
            if page.kind == "ok":
                links += page.links
        site = pick_company_site(links, _host(urls[0]) if urls else "", ctx.job.company if ctx.job else "")
        output: dict = {"pages": []}
        if blocked:
            output["blocked"] = blocked
        if not site:
            output["skipped"] = "no company site found"
            return StepResult(output=output)
        output["site"] = site
        home = render_page(site)
        if home.kind != "ok":
            blocked += home.kind == "blocked"
            if blocked:
                output["blocked"] = blocked
            return StepResult(output=output)
        output["pages"].append({"url": site, "kind": "home", "text": home.text[:PAGE_CHARS]})
        wanted, seen = [], {""}
        for url in home.links:
            kind = _page_kind(url)
            if kind not in seen and _host(url) == _host(site):
                seen.add(kind)
                wanted.append((kind, url))
        for kind, url in wanted[:MAX_EXTRA_PAGES]:
            page = render_page(url)
            blocked += page.kind == "blocked"
            if page.kind == "ok":
                output["pages"].append({"url": url, "kind": kind, "text": page.text[:PAGE_CHARS]})
        if blocked:
            output["blocked"] = blocked
        return StepResult(output=output)

    from app.pipeline.steps_agent import is_deep_effort

    return StepSpec("company_pages", "code", deps=deps, run=fetch, when=is_deep_effort)


Check = Callable[[str], tuple[str, str]]
_LIVENESS_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_liveness.py"
_check: Check | None = None


def _default_check() -> Check:
    """`check(url)` from scripts/check_liveness.py, loaded once by path (scripts/ is not
    a package), so the nightly sweep and this step share one implementation."""
    global _check
    if _check is None:
        spec = importlib.util.spec_from_file_location("check_liveness", _LIVENESS_SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _check = module.check
    return _check


_AGGREGATOR_HOSTS = (
    "linkedin.com", "wellfound.com", "indeed.com", "ziprecruiter.com",
    "remotive.com", "himalayas.app", "jobicy.com", "remoteok.com", "workingnomads.com",
)


def _is_aggregator(url: str) -> bool:
    host = _host(url)
    return bool(host) and any(host == agg or host.endswith("." + agg) for agg in _AGGREGATOR_HOSTS)


def liveness_step(check: Check | None = None, deps: tuple[str, ...] = ()) -> StepSpec:
    def live(ctx: StepContext) -> StepResult:
        apply_url = (ctx.job.apply_url or "").strip()
        url = (apply_url or ctx.job.job_url or "").strip()
        state, evidence = (check or _default_check())(url)
        output: dict = {"state": state, "evidence": evidence}
        if state != "closed":
            return StepResult(output=output)
        if not apply_url and _is_aggregator(url) and (ctx.job.fit_score or 0) >= 7:
            line = f"Pipeline {ctx.run.id}: aggregator_closed_check_ats ({evidence}) at {url}"
            return StepResult(
                output={"state": "aggregator_closed_check_ats", "evidence": evidence, "check_ats": True},
                writes={"notes": job_store.append_note(line)},
            )
        line = f"Pipeline {ctx.run.id}: posting closed ({evidence}) at {url}"
        return StepResult(
            output=output,
            writes={"notes": job_store.append_note(line)},
            stop="closed_posting",
            reason=f"posting closed: {evidence}",
        )

    return StepSpec("liveness", "code", deps=deps, owns=("notes",), run=live)


def _follow(url: str, get: ats.Http) -> tuple[str, str]:
    """Final URL after redirects, trying HEAD then GET; ("", why) when neither answers."""
    why = "no answer"
    for method in ("HEAD", "GET"):
        try:
            status, final, _ = get(method, url)
        except Exception as exc:
            why = f"{method} failed: {type(exc).__name__}"
            continue
        if 200 <= status < 400 and final:
            if ats.is_ats_posting(final) or ats.is_careers_page(final):
                return final, ""
            why = f"redirect ended at {final}, not an employer posting"
        else:
            why = f"{method} http {status}"
    return "", why


def resolve_apply_url_step(http: ats.Http | None = None, deps: tuple[str, ...] = ()) -> StepSpec:
    def resolve(ctx: StepContext) -> StepResult:
        current = (ctx.job.apply_url or "").strip()
        if current:
            return StepResult(output={"apply_url": current, "source": "existing"})
        job_url = (ctx.job.job_url or "").strip()
        if ats.is_ats_posting(job_url):
            return StepResult(output={"apply_url": job_url, "source": "job_url"},
                              writes={"apply_url": job_url})
        if ats.is_board(job_url):
            final, why = _follow(job_url, ats.http if http is None else http)
            if final:
                return StepResult(output={"apply_url": final, "source": "redirect"},
                                  writes={"apply_url": final})
            reason = f"board listing did not lead to the employer: {why}"
        elif job_url:
            reason = "job_url is not an ATS posting or a known board"
        else:
            reason = "dossier has no job_url"
        # Left empty for the agent fallback (M4); an unconfirmed URL is never written.
        return StepResult(output={"needs_agent": True, "reason": reason[:300]})

    return StepSpec("resolve_apply_url", "code", deps=deps, owns=("apply_url",), run=resolve)


MISSING = "not available yet"
# A brief may move a dossier to "ready" only from these; anything later is Harsh's call.
_BRIEF_FROM = frozenset({"discovered", "researching"})


def _clean(text: object) -> str:
    """One line of brief text: no em dashes (AGENTS.md working style), no newlines."""
    value = re.sub(r"\s*\u2014\s*", ", ", str(text or ""))
    return " ".join(value.split())


def _section(title: str, lines: list[str], empty: str = MISSING) -> str:
    return "\n".join([title, *(lines or [empty])])


def _summary(ctx: StepContext) -> list[str]:
    job = ctx.job
    lines = [_clean(f"{job.role} at {job.company}")]
    where = ", ".join(_clean(v) for v in (job.location, job.work_mode) if (v or "").strip())
    if where:
        lines.append(f"Where: {where}")
    if (job.compensation or "").strip():
        lines.append(f"Pay: {_clean(job.compensation)}")
    score = job.fit_analysis.score if job.fit_analysis else job.fit_score
    if score is not None:
        verdict = _clean(job.fit_analysis.verdict) if job.fit_analysis else ""
        lines.append(f"Fit: {score}/10" + (f", {verdict}" if verdict else ""))
        from app.pipeline.steps_agent import effort_for_context

        effort, effort_reason = effort_for_context(ctx)
        if effort != "unscored":
            lines.append(_clean(f"Effort: {effort} ({effort_reason})"))
    else:
        lines.append(f"Fit: {MISSING}")
    live = ctx.outputs.get("liveness") or {}
    if live.get("state"):
        lines.append(_clean(f"Posting check: {live['state']} ({live.get('evidence', '')})"))
    jd = ctx.outputs.get("fetch_jd") or {}
    if jd.get("needs_agent"):
        lines.append(f"Job description: short or missing, full text {MISSING}")
    return lines


def _apply_at(ctx: StepContext) -> list[str]:
    job = ctx.job
    apply_url, job_url = (job.apply_url or "").strip(), (job.job_url or "").strip()
    reason = _clean((ctx.outputs.get("resolve_apply_url") or {}).get("reason", ""))
    if not (apply_url or job_url or reason):
        return []
    lines = [_clean(apply_url) if apply_url else MISSING + (f" ({reason})" if reason else "")]
    if job_url and job_url != apply_url:
        lines.append(f"Listing: {_clean(job_url)}")
    return lines


def _gaps(ctx: StepContext) -> list[str]:
    gaps = ctx.job.fit_analysis.gaps if ctx.job.fit_analysis else []
    return [f"- {_clean(gap)}" for gap in gaps if str(gap).strip()]


def _put_in(ctx: StepContext) -> list[str]:
    lines = []
    if (ctx.job.cover_letter or "").strip():
        lines.append("- Cover letter: ready in the dossier")
    for answer in ctx.job.application_answers:
        if answer.needs_user_input:
            continue
        lines.append(f"- {_clean(answer.question)}")
        lines.append(f"  {_clean(answer.answer) or MISSING}")
    return lines


def _needs_harsh(ctx: StepContext) -> list[str]:
    lines = []
    for answer in ctx.job.application_answers:
        if answer.needs_user_input:
            why = _clean(answer.clarification)
            lines.append(f"- {_clean(answer.question)}" + (f": {why}" if why else ""))
    review = ctx.outputs.get("review") or {}
    if review.get("pass") is False:
        for issue in review.get("issues") or []:
            if isinstance(issue, dict):
                lines.append(_clean(
                    f"- Review, {issue.get('field', 'packet')}: {issue.get('problem', '')}"
                    + (f" (fix: {issue['fix']})" if issue.get("fix") else "")
                ))
    repaired = (ctx.outputs.get("repair") or {}).get("repaired") or []
    if repaired:
        lines.append(_clean("- Repaired once after review, check again: " + ", ".join(map(str, repaired))))
    form = ctx.outputs.get("form_fields") or {}
    if form.get("note"):
        lines.append(_clean(f"- Form not fully read: {form['note']}"))
    return lines


def _people(ctx: StepContext) -> list[str]:
    found = (ctx.outputs.get("people") or {}).get("people") or []
    lines = []
    for person in found:
        if isinstance(person, dict) and (person.get("name") or "").strip():
            bits = [person.get(key) for key in ("name", "title", "url") if (person.get(key) or "").strip()]
            lines.append("- " + _clean(", ".join(bits)))
    return lines


def _brief_text(ctx: StepContext) -> str:
    return "\n\n".join([
        _section("SUMMARY", _summary(ctx)),
        _section("APPLY AT", _apply_at(ctx)),
        _section("GAPS", _gaps(ctx)),
        _section("WHAT TO PUT IN", _put_in(ctx)),
        _section("NEEDS HARSH", _needs_harsh(ctx),
                 "nothing flagged" if ctx.job.application_answers or "review" in ctx.outputs else MISSING),
        _section("PEOPLE", _people(ctx)),
    ]) + "\n"


def brief_step(deps: tuple[str, ...] = (), mark_ready: bool = True) -> StepSpec:
    """`mark_ready=False` writes the brief only and leaves status alone, for a pipeline
    that has not run eligibility and fit_score yet (rule 2: no fit, no ready)."""

    def brief(ctx: StepContext) -> StepResult:
        writes: dict = {"research_brief": _brief_text(ctx)}
        status = ctx.job.status
        missing_jd = (ctx.outputs.get("kit") or {}).get("skipped") == "missing_jd"
        if mark_ready and not missing_jd and status in _BRIEF_FROM:
            status = writes["status"] = "ready"
        return StepResult(output={"status": status}, writes=writes)

    owns = ("research_brief", "status") if mark_ready else ("research_brief",)
    return StepSpec("brief", "code", deps=deps, owns=owns, run=brief)


def code_steps(
    http: ats.Http | None = None, check: Check | None = None, *, mark_ready: bool = False
) -> tuple[StepSpec, ...]:
    """The code steps of section 4 as one chain, without the agent steps (the full
    chain is `pipelines.PACKET_PIPELINE`). Eligibility and fit_score have not run, so
    brief must not mark the dossier ready and `mark_ready` defaults to False."""
    return (*intake_steps(http, check), brief_step(deps=("liveness",), mark_ready=mark_ready))


def intake_steps(http: ats.Http | None = None, check: Check | None = None) -> tuple[StepSpec, ...]:
    """claim -> resolve_apply_url -> fetch_jd -> liveness. Resolving first (owner ruling,
    M4) means a board listing gets its JD and its liveness check from the employer ATS."""
    return (
        claim_step(),
        resolve_apply_url_step(http, deps=("claim",)),
        fetch_jd_step(http, deps=("resolve_apply_url",)),
        liveness_step(check, deps=("fetch_jd",)),
    )


# Code steps only, with the real network: for a live dry run on one dossier. The run
# ends packet_ready, but the dossier keeps its status and only gains a brief.
PACKET_CODE_PIPELINE = Pipeline("packet_code", code_steps())
