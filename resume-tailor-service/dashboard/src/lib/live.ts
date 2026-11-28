// Pure helpers for the live board on the Pipeline tab. No React, so they run under node --test.
import type { LiveSnapshot, LiveStep } from "../types";

export interface LiveLane {
  adapter: string;
  steps: LiveStep[];
}

/** One lane per adapter, in config order, then any adapter running something that the
 * config does not list, then a "code" lane for steps no agent runs (only when busy). */
export function liveLanes(live: LiveSnapshot, adapters: string[]): LiveLane[] {
  const byAdapter = new Map<string, LiveStep[]>();
  for (const name of adapters) byAdapter.set(name, []);
  const code: LiveStep[] = [];
  for (const entry of live.running) {
    if (!entry.adapter) {
      code.push(entry);
      continue;
    }
    if (!byAdapter.has(entry.adapter)) byAdapter.set(entry.adapter, []);
    byAdapter.get(entry.adapter)!.push(entry);
  }
  const oldestFirst = (a: LiveStep, b: LiveStep) => Date.parse(a.started_at) - Date.parse(b.started_at);
  const lanes = Array.from(byAdapter, ([adapter, steps]) => ({ adapter, steps: steps.sort(oldestFirst) }));
  if (code.length > 0) lanes.push({ adapter: "code", steps: code.sort(oldestFirst) });
  return lanes;
}

export function elapsedLabel(startedAt: string, now: Date = new Date()): string {
  const start = Date.parse(startedAt);
  if (Number.isNaN(start)) return "";
  const seconds = Math.max(0, Math.floor((now.getTime() - start) / 1000));
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ${seconds % 60}s`;
  return `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}
