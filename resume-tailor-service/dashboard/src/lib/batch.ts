// Pure helpers for the batch panel on the Pipeline tab. No React, so they run under node --test.
export const MAX_BATCH = 50;
const DEFAULT_LIMIT = 20;

export interface BatchForm {
  status: string;
  minFit: string;
  limit: string;
}

export interface BatchFilter {
  status: string;
  min_fit?: number;
  limit: number;
}

function whole(text: string): number | null {
  const value = Number.parseFloat(text);
  return Number.isFinite(value) ? Math.round(value) : null;
}

/** The API's run filter from the form fields, clamped to its limits (fit 1 to 10, limit 1 to 50). */
export function batchFilter(form: BatchForm): BatchFilter {
  const fit = whole(form.minFit);
  const limit = whole(form.limit);
  const filter: BatchFilter = {
    status: form.status,
    limit: limit === null ? DEFAULT_LIMIT : Math.min(MAX_BATCH, Math.max(1, limit)),
  };
  if (fit !== null) filter.min_fit = Math.min(10, Math.max(1, fit));
  return filter;
}

export function queueLabel(count: number): string {
  if (count === 0) return "Nothing to queue";
  return `Queue ${count} ${count === 1 ? "run" : "runs"}`;
}
