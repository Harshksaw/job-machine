// Pure helpers for ticking jobs on the Flow treemap and queueing them from the Pipeline
// tab. No React, so they run under node --test.
import type { FunnelNode } from "../types";

/** One batch takes at most this many dossiers (the API's MAX_ENQUEUE, same as MAX_BATCH in
 * batch.ts; not imported so this file runs under node --test without a runtime import). */
export const MAX_SELECTION = 50;

/** The dossier ids at or under a node. Research items that are not dossiers yet cannot
 * be run, so they are left out. */
export function dossierIds(node: FunnelNode): string[] {
  if (node.kind === "job") return node.job?.dossier ? [node.job.id] : [];
  return node.children.flatMap(dossierIds);
}

/** Clicking a tile: when every id is already selected, drop them; otherwise add the
 * missing ones, keeping order, with no repeats and no more than MAX_SELECTION. */
export function toggleIds(current: string[], ids: string[]): string[] {
  const unique = Array.from(new Set(ids));
  if (unique.length > 0 && unique.every((id) => current.includes(id))) {
    return current.filter((id) => !unique.includes(id));
  }
  const next = [...current];
  for (const id of unique) {
    if (!next.includes(id) && next.length < MAX_SELECTION) next.push(id);
  }
  return next;
}
