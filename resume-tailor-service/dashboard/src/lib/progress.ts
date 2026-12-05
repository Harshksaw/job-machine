import type { JobActivity, JobWorkspace } from "../types";

export type MilestoneState = "done" | "current" | "todo" | "gap";

export interface Milestone {
  key: string;
  label: string;
  state: MilestoneState;
  at: string | null;
  detail: string;
}

export interface JobProgress {
  milestones: Milestone[];
  percent: number;
  headline: string;
  stopped: string | null;
  next: string;
}

const STOPPED: Record<string, string> = { rejected: "Rejected", skipped: "Skipped", archived: "Archived" };
const AFTER_APPLY = new Set(["applied", "outreach", "interview", "offer"]);
const FROM_FILL = new Set(["applying", ...AFTER_APPLY]);

const text = (value: string | null | undefined) => (value ?? "").trim();

/** The earliest activity the test accepts, by the time it was recorded. */
function earliest(job: JobWorkspace, test: (a: JobActivity) => boolean): JobActivity | undefined {
  return [...(job.activities ?? [])]
    .filter(test)
    .sort((a, b) => Date.parse(a.occurred_at ?? a.created_at) - Date.parse(b.occurred_at ?? b.created_at))[0];
}

const when = (a: JobActivity | undefined) => (a ? (a.occurred_at ?? a.created_at) : null);

/**
 * Where a dossier is on its journey: eight milestones read from the fields and activity events the
 * dossier already holds. The meter shows the furthest milestone reached, so a gap (applied without a
 * saved brief, say) is shown as skipped and does not hold the bar back.
 */
export function jobProgress(job: JobWorkspace): JobProgress {
  const researched = earliest(job, (a) => a.kind === "research");
  const kit = earliest(job, (a) => /kit|cover letter/i.test(a.title));
  const filled = earliest(job, (a) => /handoff|form filled|filled/i.test(a.title));
  const applied = earliest(job, (a) => a.kind === "applied");
  const sent = earliest(job, (a) => a.kind === "outreach" && /sent/i.test(a.title));
  const drafted = earliest(job, (a) => a.kind === "outreach");
  const replied = earliest(job, (a) => a.kind === "reply" || a.kind === "interview");

  const evidence: Omit<Milestone, "state">[] = [
    { key: "discovered", label: "Found", at: job.created_at, detail: job.source ? `From ${job.source}` : "Captured" },
    {
      key: "researched", label: "Researched", at: when(researched),
      detail: text(job.research_brief) && job.fit_score != null ? `Fit ${job.fit_score}/10` : "",
    },
    { key: "kit", label: "Kit", at: when(kit), detail: text(job.cover_letter) ? "Cover letter saved" : "" },
    {
      key: "filled", label: "Form filled", at: when(filled),
      detail: FROM_FILL.has(job.status) || filled ? (filled?.title ?? "Form handed off") : "",
    },
    {
      key: "applied", label: "Applied", at: when(applied),
      detail: AFTER_APPLY.has(job.status) || applied ? (applied?.title ?? "Applied") : "",
    },
    {
      key: "outreach", label: "Reached out", at: when(sent),
      detail: sent ? sent.title : drafted ? "Drafted, not sent" : "",
    },
    {
      key: "replied", label: "Reply", at: when(replied),
      detail: ["interview", "offer"].includes(job.status) || replied ? (replied?.title ?? "In conversation") : "",
    },
    { key: "offer", label: "Offer", at: null, detail: job.status === "offer" ? "Offer" : "" },
  ];

  const reached = evidence.map((m, i) => {
    if (i === 0) return true;
    if (m.key === "researched") return Boolean(text(job.research_brief) && job.fit_score != null);
    if (m.key === "kit") return Boolean(text(job.cover_letter));
    if (m.key === "filled") return FROM_FILL.has(job.status) || Boolean(filled);
    if (m.key === "applied") return AFTER_APPLY.has(job.status) || Boolean(applied);
    if (m.key === "outreach") return Boolean(sent);
    if (m.key === "replied") return ["interview", "offer"].includes(job.status) || Boolean(replied);
    return job.status === "offer";
  });
  const furthest = reached.lastIndexOf(true);
  const stopped = STOPPED[job.status] ?? null;

  const milestones: Milestone[] = evidence.map((m, i) => {
    let state: MilestoneState = "todo";
    if (reached[i]) state = "done";
    else if (i < furthest) state = "gap";
    else if (i === furthest + 1 && !stopped) state = "current";
    return { ...m, state };
  });

  const here = milestones[furthest];
  return {
    milestones,
    percent: Math.round(((furthest + 1) / milestones.length) * 100),
    headline: stopped ? `Stopped: ${stopped}` : `At ${here.label}`,
    stopped,
    next: text(job.next_action).slice(0, 140),
  };
}
