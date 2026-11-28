// Pure helpers for the Activity tab. No React, so they run under node --test.

export interface ActivityWorkflow {
  id: string;
  status: string;
  tool: string;
  updated: string;
}

export interface WorkflowGroups<T extends ActivityWorkflow> {
  running: T[];
  queued: T[];
  blocked: T[];
  completed: T[];
}

const newestFirst = (a: ActivityWorkflow, b: ActivityWorkflow) => Date.parse(b.updated) - Date.parse(a.updated);

/** Splits workflows by state. Anything that is not queued, blocked or completed counts as running. */
export function groupWorkflows<T extends ActivityWorkflow>(rows: T[], completedLimit = 6): WorkflowGroups<T> {
  const groups: WorkflowGroups<T> = { running: [], queued: [], blocked: [], completed: [] };
  for (const row of rows) {
    if (row.status === "queued") groups.queued.push(row);
    else if (row.status === "blocked") groups.blocked.push(row);
    else if (row.status === "completed") groups.completed.push(row);
    else groups.running.push(row);
  }
  groups.running.sort(newestFirst);
  groups.queued.sort(newestFirst);
  groups.blocked.sort(newestFirst);
  groups.completed.sort(newestFirst);
  groups.completed = groups.completed.slice(0, completedLimit);
  return groups;
}

/** How many running workflows each tool holds, keyed by tool name. */
export function runningByTool(rows: ActivityWorkflow[]): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const row of rows) {
    if (row.status === "queued" || row.status === "blocked" || row.status === "completed") continue;
    if (!row.tool) continue;
    counts[row.tool] = (counts[row.tool] ?? 0) + 1;
  }
  return counts;
}

export interface UsageBar {
  /** Fill, 0 to 100. The bar never overflows even when spend is over budget. */
  pct: number;
  tone: "ok" | "warn" | "over" | "none";
  /** "$4.20 left", "over by $146.06", or "no limit set". */
  label: string;
}

const dollars = (value: number) => `$${value.toFixed(2)}`;

/** One usage bar. A missing or zero budget has no limit to measure against. */
export function usageBar(spent: number, budget: number | null | undefined): UsageBar {
  if (!budget || budget <= 0) return { pct: 0, tone: "none", label: "no limit set" };
  const ratio = spent / budget;
  const pct = Math.min(100, Math.max(0, ratio * 100));
  if (ratio >= 1) return { pct, tone: "over", label: spent > budget ? `over by ${dollars(spent - budget)}` : "limit reached" };
  return { pct, tone: ratio >= 0.8 ? "warn" : "ok", label: `${dollars(budget - spent)} left` };
}

/** "4s ago", "3m ago", "2h ago". A missing or future time reads as "just now". */
export function ago(iso: string | null | undefined, now: number): string {
  const then = iso ? Date.parse(iso) : NaN;
  if (Number.isNaN(then)) return "never";
  const seconds = Math.max(0, Math.round((now - then) / 1000));
  if (seconds < 3) return "just now";
  if (seconds < 60) return `${seconds}s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`;
  return `${Math.floor(seconds / 86400)}d ago`;
}

// Thresholds for "this is taking too long". One place, so the dashboard and tests agree.
export const RUN_LONG_MIN = 25;
export const RUN_QUIET_MIN = 10;
export const QUEUE_LONG_MIN = 30;
export const APPLYING_STALE_HOURS = 24;

export interface AttentionRun extends ActivityWorkflow {
  job_id: string;
  company: string;
  role: string;
  stage: string;
  detail: string;
  quiet_minutes?: number;
  events: { at: string }[];
}

export interface AttentionJob {
  id: string;
  company: string;
  role: string;
  status: string;
  updated_at: string;
}

export interface AttentionItem {
  key: string;
  kind: "blocked" | "stuck" | "quiet" | "queued-long" | "stale-application";
  severity: "high" | "medium";
  job_id: string;
  title: string;
  reason: string;
  /** Present for workflow items, so the UI can offer Retry. */
  workflowId?: string;
  retryable?: boolean;
  /** Minutes the item has been waiting, used to sort the worst first. */
  minutes: number;
}

const minutesSince = (iso: string | undefined, now: number) => {
  const then = iso ? Date.parse(iso) : NaN;
  return Number.isNaN(then) ? 0 : Math.max(0, Math.round((now - then) / 60_000));
};

const span = (minutes: number) => (minutes < 60 ? `${minutes}m` : `${Math.floor(minutes / 60)}h ${minutes % 60}m`);

/** Workflows that need a person: blocked, running too long, gone quiet, or waiting too long in the queue. */
export function runAttention(runs: AttentionRun[], now: number): AttentionItem[] {
  const items: AttentionItem[] = [];
  for (const run of runs) {
    const title = `${run.company} · ${run.role}`;
    const base = { key: run.id, job_id: run.job_id, title, workflowId: run.id };
    if (run.status === "blocked") {
      items.push({ ...base, kind: "blocked", severity: "high", retryable: true, minutes: minutesSince(run.updated, now),
        reason: run.detail || "Blocked, no reason recorded" });
    } else if (run.status === "queued") {
      const waited = minutesSince(run.events[run.events.length - 1]?.at ?? run.updated, now);
      if (waited >= QUEUE_LONG_MIN) {
        items.push({ ...base, kind: "queued-long", severity: "medium", minutes: waited,
          reason: `Waiting ${span(waited)} for a worker slot` });
      }
    } else if (run.status !== "completed") {
      const elapsed = minutesSince(run.events[0]?.at, now);
      const quiet = run.quiet_minutes ?? 0;
      if (elapsed >= RUN_LONG_MIN) {
        items.push({ ...base, kind: "stuck", severity: "high", minutes: elapsed,
          reason: `Running ${span(elapsed)} in ${run.stage}${run.tool ? ` on ${run.tool}` : ""}` });
      } else if (quiet >= RUN_QUIET_MIN) {
        items.push({ ...base, kind: "quiet", severity: "medium", minutes: quiet,
          reason: `No log output for ${span(quiet)} in ${run.stage}` });
      }
    }
  }
  return items.sort((a, b) => (a.severity === b.severity ? b.minutes - a.minutes : a.severity === "high" ? -1 : 1));
}

/** Dossiers sitting in `applying` for a day or more, oldest first. */
export function staleApplications(jobs: AttentionJob[], now: number, hours = APPLYING_STALE_HOURS): AttentionItem[] {
  return jobs
    .filter((job) => job.status === "applying" && minutesSince(job.updated_at, now) >= hours * 60)
    .map((job): AttentionItem => {
      const minutes = minutesSince(job.updated_at, now);
      return { key: job.id, kind: "stale-application", severity: "medium", job_id: job.id, minutes,
        title: `${job.company} · ${job.role}`,
        reason: `In applying for ${minutes >= 2880 ? `${Math.floor(minutes / 1440)} days` : span(minutes)} with no update` };
    })
    .sort((a, b) => b.minutes - a.minutes);
}
