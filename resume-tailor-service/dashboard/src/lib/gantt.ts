// Pure layout for the run timeline bars. No React, so it runs under node --test.
import type { PipelineRunDetail } from "../types";

export interface GanttBar {
  /** "code" for steps no agent ran */
  adapter: string;
  outcome: string;
  startPct: number;
  widthPct: number;
  ms: number;
  running: boolean;
}

export interface GanttRow {
  step: string;
  status: string;
  bars: GanttBar[];
}

export interface GanttChart {
  rows: GanttRow[];
  spanMs: number;
}

const MIN_WIDTH_PCT = 0.5;

function ms(iso: string): number {
  return iso ? Date.parse(iso) : NaN;
}

interface RawBar {
  adapter: string;
  outcome: string;
  from: number;
  to: number;
  running: boolean;
}

/** One bar per attempt of an agent step, one per code step, and an open bar (to `now`)
 * for a step still running. All bars share one axis from the earliest start to the
 * latest finish (to `now` while the run is going). */
export function ganttChart(run: PipelineRunDetail, now: Date = new Date()): GanttChart {
  const raw = new Map<string, RawBar[]>();
  for (const step of run.order) {
    const state = run.steps[step];
    const bars: RawBar[] = [];
    for (const attempt of run.attempts.filter((entry) => entry.step === step)) {
      const from = ms(attempt.started_at);
      if (!Number.isNaN(from)) {
        bars.push({ adapter: attempt.adapter, outcome: attempt.outcome, from, to: from + attempt.duration_ms, running: false });
      }
    }
    const started = ms(state?.started_at ?? "");
    if (state?.status === "running" && !Number.isNaN(started)) {
      const last = bars.length > 0 ? bars[bars.length - 1].to : started;
      bars.push({ adapter: state.adapter || "code", outcome: "running", from: Math.max(started, last), to: now.getTime(), running: true });
    } else if (bars.length === 0 && state?.status !== "skipped" && state?.status !== "pending" && !Number.isNaN(started)) {
      const finished = ms(state?.finished_at ?? "");
      bars.push({
        adapter: state?.adapter || "code",
        outcome: state?.status === "failed" ? "error" : "ok",
        from: started,
        to: Number.isNaN(finished) ? started : finished,
        running: false,
      });
    }
    raw.set(step, bars);
  }
  const all = Array.from(raw.values()).flat();
  if (all.length === 0) return { rows: run.order.map((step) => ({ step, status: run.steps[step]?.status ?? "pending", bars: [] })), spanMs: 0 };
  const origin = Math.min(...all.map((bar) => bar.from));
  const end = Math.max(...all.map((bar) => bar.to));
  const span = Math.max(end - origin, 1);
  return {
    spanMs: end - origin,
    rows: run.order.map((step) => ({
      step,
      status: run.steps[step]?.status ?? "pending",
      bars: (raw.get(step) ?? []).map((bar) => ({
        adapter: bar.adapter,
        outcome: bar.outcome,
        startPct: ((bar.from - origin) / span) * 100,
        widthPct: Math.max(((bar.to - bar.from) / span) * 100, MIN_WIDTH_PCT),
        ms: bar.to - bar.from,
        running: bar.running,
      })),
    })),
  };
}
