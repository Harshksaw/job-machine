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
