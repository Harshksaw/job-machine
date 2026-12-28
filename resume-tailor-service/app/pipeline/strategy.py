"""Closed-loop strategy report and daily unblock digest.

Reads dossiers, people, pipeline runs, adapter health, quotas, and reconciler
quarantines to produce:
1. Per-source yield metrics and concrete recommendations (boost / keep / throttle).
2. Ready-backlog ATS breakdown (Quick Fill supported vs manual/agent portals).
3. A single "Needs Harsh" unblock queue (queued outreach drafts, stalled applying
   handoffs, high-fit non-Quick-Fill ready roles, and system blockers).

Read-only: never mutates dossiers, people, or config.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from app import fillers, job_store, people_store, ranking
from app.pipeline import config as config_module
from app.pipeline import funnel, quotas, reconciler
from app.pipeline import router as router_module
from app.pipeline import store

_NON_QF_ATS_PATTERNS = (
    ("workday", ("myworkdayjobs.com", "myworkday.com")),
    ("workable", ("apply.workable.com", "workable.com")),
    ("ultipro", ("ultipro.com", "ukg.net")),
    ("icims", ("icims.com",)),
    ("smartrecruiters", ("smartrecruiters.com",)),
    ("bamboohr", ("bamboohr.com",)),
    ("breezy", ("breezy.hr",)),
    ("rippling", ("ats.rippling.com", "rippling.com")),
    ("linkedin", ("linkedin.com",)),
    ("yc", ("workatastartup.com",)),
)


def classify_ats(url: str) -> tuple[str, bool]:
    """Return (ats_name, quick_fill_supported) for a job URL."""
    qf = fillers.pick_filler(url)
    if qf != "unsupported":
        return qf, True
    host = urlsplit((url or "").strip()).netloc.lower().removeprefix("www.")
    for name, suffixes in _NON_QF_ATS_PATTERNS:
        if any(host == s or host.endswith("." + s) for s in suffixes):
            return name, False
    return ("other" if host else "missing_url"), False


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _recommend_source(row: dict) -> tuple[str, str]:
    total = row["total"]
    if total < 5:
        return "insufficient_data", f"only {total} listings in window"
    positive = row["ready"] + row["applying"] + row["applied"] + row["interview"] + row["offer"]
    pos_rate = positive / total
    if row["interview"] > 0 or row["offer"] > 0:
        return "boost", f"{row['interview']} interview(s), {int(pos_rate * 100)}% actionable"
    if pos_rate >= 0.30 and (row["avg_fit"] or 0) >= 6.5:
        return "boost", f"{int(pos_rate * 100)}% actionable, avg fit {row['avg_fit']}"
    if pos_rate < 0.08 and total >= 10:
        return "throttle", f"only {int(pos_rate * 100)}% actionable across {total} listings"
    return "keep", f"{int(pos_rate * 100)}% actionable"


def build_strategy(days: int = 14, now: datetime | None = None) -> dict:
    """Compute source yield, ATS backlog split, and the daily Needs Harsh unblock queue."""
    ts = now or datetime.now(timezone.utc)
    cutoff = ts - timedelta(days=days) if days > 0 else None

    all_jobs = job_store.load_jobs()
    try:
        all_people = people_store.load_people()
    except Exception:
        all_people = []

    jobs_by_id = {j.id: j for j in all_jobs}

    # 1. Source yield (in window if days > 0, else all-time)
    source_buckets: dict[str, dict] = defaultdict(lambda: {
        "total": 0, "discovered": 0, "researching": 0, "ready": 0, "applying": 0,
        "applied": 0, "interview": 0, "offer": 0, "rejected": 0, "skipped": 0,
        "high_fit": 0, "_fits": [],
    })
    for job in all_jobs:
        stamp = _parse_dt(job.updated_at) or _parse_dt(job.created_at)
        if cutoff is not None and stamp is not None and stamp < cutoff:
            continue
        src = funnel.source_key(job.source)
        b = source_buckets[src]
        b["total"] += 1
        st = (job.status or "").lower()
        if st in b:
            b[st] += 1
        if job.fit_score is not None:
            b["_fits"].append(job.fit_score)
            if job.fit_score >= 7:
                b["high_fit"] += 1

    sources: list[dict] = []
    for src, b in source_buckets.items():
        fits = b.pop("_fits")
        b["source"] = src
        b["avg_fit"] = round(sum(fits) / len(fits), 2) if fits else None
        positive = b["ready"] + b["applying"] + b["applied"] + b["interview"] + b["offer"]
        b["actionable_rate"] = round(positive / b["total"], 3) if b["total"] else 0.0
        rec, reason = _recommend_source(b)
        b["recommendation"] = rec
        b["reason"] = reason
        sources.append(b)
    sources.sort(key=lambda r: (-r["interview"], -r["actionable_rate"], -r["total"]))

    # 2. Ready backlog ATS split + high-fit manual-ATS queue
    ats_counts: Counter[str] = Counter()
    quick_fill_ready = 0
    manual_ready = 0
    manual_ready_high_fit: list[tuple[tuple, dict]] = []

    for job in all_jobs:
        if job.status != "ready" or (job.fit_score or 0) < 6:
            continue
        ats_name, is_qf = classify_ats(job.job_url)
        ats_counts[ats_name] += 1
        if is_qf:
            quick_fill_ready += 1
        else:
            manual_ready += 1
            if (job.fit_score or 0) >= 7:
                ranked = ranking.rank_job(job)
                manual_ready_high_fit.append((
                    ranked.sort_key,
                    {
                        "job_id": job.id,
                        "company": job.company,
                        "role": job.role,
                        "fit_score": job.fit_score,
                        "ats": ats_name,
                        "job_url": job.job_url,
                        "effort": ranked.effort,
                    },
                ))
    manual_ready_high_fit.sort(key=lambda pair: pair[0])

    # 3. Stalled applying handoffs
    applying_handoffs: list[dict] = []
    for job in all_jobs:
        if job.status != "applying":
            continue
        updated = _parse_dt(job.updated_at) or _parse_dt(job.created_at)
        hours = round((ts - updated).total_seconds() / 3600.0, 1) if updated else None
        applying_handoffs.append({
            "job_id": job.id,
            "company": job.company,
            "role": job.role,
            "fit_score": job.fit_score,
            "hours_waiting": hours,
            "next_action": (job.next_action or "")[:200],
        })
    applying_handoffs.sort(key=lambda x: -(x["hours_waiting"] or 0.0))

    # 4. Queued outreach drafts awaiting approval
    outreach_drafts: list[dict] = []
    for p in all_people:
        if (p.status or "").lower() != "queued":
            continue
        job = jobs_by_id.get(p.job_id or "")
        outreach_drafts.append({
            "person_id": p.id,
            "name": p.name,
            "company": p.company,
            "role": p.role,
            "job_id": p.job_id,
            "job_role": job.role if job else "",
            "has_linkedin_url": bool((p.linkedin_url or "").strip()),
            "has_draft": bool((p.message or "").strip()),
        })
    outreach_drafts.sort(key=lambda x: (not x["has_linkedin_url"], x["company"].lower(), x["name"].lower()))

    # 4b. Cold email drafts waiting in dashboard Outbox
    email_drafts: list[dict] = []
    try:
        from app.mail import drafts as mail_drafts

        for d in mail_drafts.list_drafts(status="draft"):
            job = jobs_by_id.get(d.job_id or "")
            email_drafts.append({
                "draft_id": d.id,
                "to": list(d.to),
                "subject": d.subject,
                "company": job.company if job else "",
                "role": job.role if job else "",
                "job_id": d.job_id,
                "person_id": d.person_id,
            })
    except Exception:
        pass

    # 5. System blockers (unhealthy adapters, cooling quotas, active quarantines)
    system_blockers: list[dict] = []
    try:
        cfg = config_module.load_config()
        blocked = router_module.HEALTH.blocked_families()
        for spec in cfg.adapters.values():
            if not spec.enabled:
                continue
            h = router_module.HEALTH.status(spec, blocked)
            if not h.get("healthy"):
                system_blockers.append({
                    "kind": "adapter_unhealthy",
                    "target": spec.name,
                    "detail": str(h.get("reason") or "unhealthy"),
                })
    except Exception:
        pass

    try:
        qsnap = quotas.snapshot()
        for name, info in qsnap.items():
            if isinstance(info, dict) and info.get("allowed") is False:
                system_blockers.append({
                    "kind": "quota_cooling",
                    "target": name,
                    "detail": f"cooling {info.get('cooldown_seconds', 0)}s ({info.get('day_used', 0)}/{info.get('day_limit', '?')} today)",
                })
    except Exception:
        pass

    quarantines = reconciler.active_quarantines(now=ts.timestamp())
    if quarantines:
        system_blockers.append({
            "kind": "quarantined_dossiers",
            "target": "reconciler",
            "detail": f"{len(quarantines)} dossier(s) quarantined",
        })

    # 6. Pipeline status snapshot
    runs = store.list_runs()
    run_counts = Counter(r.status for r in runs)

    return {
        "generated_at": ts.isoformat(),
        "window_days": days,
        "totals": {
            "dossiers": len(all_jobs),
            "ready_quick_fill": quick_fill_ready,
            "ready_manual_ats": manual_ready,
            "applying_waiting": len(applying_handoffs),
            "outreach_awaiting_approval": len(outreach_drafts),
            "email_drafts_waiting": len(email_drafts),
            "quarantined": len(quarantines),
        },
        "ats_breakdown": dict(ats_counts.most_common()),
        "sources": sources,
        "pipeline_runs": dict(run_counts),
        "needs_harsh": {
            "outreach_drafts": outreach_drafts,
            "email_drafts": email_drafts,
            "applying_handoffs": applying_handoffs,
            "manual_ready_high_fit": [item for _, item in manual_ready_high_fit[:20]],
            "system_blockers": system_blockers,
        },
    }


def render_markdown(report: dict) -> str:
    """Format a strategy report as a concise, scannable daily markdown digest."""
    t = report["totals"]
    nh = report["needs_harsh"]
    lines = [
        f"# Job Machine Strategy & Unblock Digest ({report['generated_at'][:10]})",
        "",
        f"Window: last {report['window_days']} days | Dossiers: {t['dossiers']} | "
        f"Ready (Quick Fill): {t['ready_quick_fill']} | Ready (Manual ATS): {t['ready_manual_ats']} | "
        f"Applying waiting: {t['applying_waiting']} | Outreach queued: {t['outreach_awaiting_approval']} | "
        f"Email Outbox: {t.get('email_drafts_waiting', 0)} | "
        f"Quarantined: {t['quarantined']}",
        "",
    ]

    if nh["system_blockers"]:
        lines.append("## System blockers")
        for b in nh["system_blockers"]:
            lines.append(f"- **{b['kind']}** (`{b['target']}`): {b['detail']}")
        lines.append("")

    lines.append("## Source yield and recommendations")
    if report["sources"]:
        lines.append("| Source | Total | Ready | Applied | Interview | Avg fit | Actionable | Recommendation |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|---|")
        for s in report["sources"]:
            fit = f"{s['avg_fit']:.1f}" if s["avg_fit"] is not None else "-"
            pct = f"{int(s['actionable_rate'] * 100)}%"
            lines.append(
                f"| {s['source']} | {s['total']} | {s['ready']} | {s['applied']} | "
                f"{s['interview']} | {fit} | {pct} | {s['recommendation']} ({s['reason']}) |"
            )
    else:
        lines.append("No listings in window.")
    lines.append("")

    lines.append("## Ready backlog by ATS")
    if report["ats_breakdown"]:
        parts = [f"{k}: {v}" for k, v in report["ats_breakdown"].items()]
        lines.append(", ".join(parts))
    else:
        lines.append("No ready fit 6+ dossiers.")
    lines.append("")

    lines.append(f"## Needs Harsh: Outreach drafts awaiting approval ({len(nh['outreach_drafts'])})")
    if nh["outreach_drafts"]:
        for p in nh["outreach_drafts"][:20]:
            li = "LinkedIn URL ok" if p["has_linkedin_url"] else "MISSING LinkedIn URL"
            lines.append(f"- {p['company']} ({p['job_role'] or p['role']}): {p['name']} [{li}]")
    else:
        lines.append("None.")
    lines.append("")

    lines.append(f"## Needs Harsh: Cold email drafts in Outbox ({len(nh.get('email_drafts') or [])})")
    if nh.get("email_drafts"):
        for d in nh["email_drafts"][:20]:
            to_str = ", ".join(d.get("to") or [])
            who = f"{d['company']} ({d['role']})" if d.get("company") else "General"
            lines.append(f"- {who}: to `{to_str}` | {d['subject']}")
    else:
        lines.append("None.")
    lines.append("")

    lines.append(f"## Needs Harsh: Applying handoffs waiting ({len(nh['applying_handoffs'])})")
    if nh["applying_handoffs"]:
        for j in nh["applying_handoffs"][:20]:
            hrs = f"{j['hours_waiting']}h" if j["hours_waiting"] is not None else "?"
            nxt = f" -> {j['next_action']}" if j["next_action"] else ""
            lines.append(f"- {j['company']} ({j['role']}, fit {j['fit_score'] or '?'}, {hrs}){nxt}")
    else:
        lines.append("None.")
    lines.append("")

    lines.append(f"## Needs Harsh: High-fit manual ATS roles ({len(nh['manual_ready_high_fit'])})")
    if nh["manual_ready_high_fit"]:
        for j in nh["manual_ready_high_fit"][:15]:
            lines.append(f"- [{j['ats']}] {j['company']} ({j['role']}, fit {j['fit_score']}): {j['job_url']}")
    else:
        lines.append("None.")
    lines.append("")

    return "\n".join(lines)
