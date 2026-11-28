import assert from "node:assert/strict";
import test from "node:test";

import { ganttChart } from "../src/lib/gantt.ts";
import type { PipelineAttempt, PipelineRunDetail } from "../src/types.ts";

const T0 = Date.parse("2026-11-27T10:00:00+00:00");
const iso = (seconds: number) => new Date(T0 + seconds * 1000).toISOString();

function attempt(step: string, adapter: string, from: number, seconds: number, outcome = "ok"): PipelineAttempt {
  return {
    id: `${step}-${adapter}-${from}`, run_id: "r", job_id: "j", step, adapter, model: "", prompt_version: "",
    started_at: iso(from), duration_ms: seconds * 1000, outcome, error: "", tokens_in: null, tokens_out: null,
    cost: null, output_ref: "",
  };
}

function run(patch: Partial<PipelineRunDetail>): PipelineRunDetail {
  return {
    id: "r", job_id: "j", pipeline: "packet", status: "packet_ready", order: ["fetch_jd", "fit_score"],
    steps: {
      fetch_jd: { status: "done", output: null, error: "", adapter: "", started_at: iso(0), finished_at: iso(10) },
      fit_score: { status: "done", output: null, error: "", adapter: "claude", started_at: iso(10), finished_at: iso(40) },
    },
    terminal_reason: "", lease_owner: "", lease_until: "", created_at: iso(0), updated_at: iso(40),
    attempts: [attempt("fit_score", "claude", 10, 30)],
    ...patch,
  } as PipelineRunDetail;
}

test("bars sit on one shared axis from the first start to the last finish", () => {
  const chart = ganttChart(run({}), new Date(T0 + 60_000));
  assert.equal(chart.spanMs, 40_000);
  const [fetch, fit] = chart.rows;
  assert.deepEqual([fetch.step, fetch.bars[0].adapter, fetch.bars[0].startPct, fetch.bars[0].widthPct], ["fetch_jd", "code", 0, 25]);
  assert.deepEqual([fit.bars[0].adapter, fit.bars[0].startPct, fit.bars[0].widthPct], ["claude", 25, 75]);
});

test("a step tried on two adapters shows one bar per attempt", () => {
  const chart = ganttChart(
    run({ attempts: [attempt("fit_score", "gemini", 10, 5, "unavailable"), attempt("fit_score", "claude", 15, 25)] }),
    new Date(T0 + 60_000),
  );
  assert.deepEqual(chart.rows[1].bars.map((bar) => [bar.adapter, bar.outcome]), [["gemini", "unavailable"], ["claude", "ok"]]);
});

test("a step still running gets an open bar that reaches now", () => {
  const live = run({
    status: "running",
    steps: {
      fetch_jd: { status: "done", output: null, error: "", adapter: "", started_at: iso(0), finished_at: iso(10) },
      fit_score: { status: "running", output: null, error: "", adapter: "claude", started_at: iso(10), finished_at: "" },
    },
    attempts: [],
  });
  const chart = ganttChart(live, new Date(T0 + 30_000));
  assert.equal(chart.spanMs, 30_000);
  const bar = chart.rows[1].bars[0];
  assert.equal(bar.running, true);
  assert.equal(bar.adapter, "claude");
  assert.ok(Math.abs(bar.widthPct - (20 / 30) * 100) < 1e-9);
});

test("pending and skipped steps have no bars, and a run that never started has an empty axis", () => {
  const idle = run({
    status: "queued",
    steps: {
      fetch_jd: { status: "pending", output: null, error: "", adapter: "", started_at: "", finished_at: "" },
      fit_score: { status: "skipped", output: null, error: "", adapter: "", started_at: "", finished_at: iso(1) },
    },
    attempts: [],
  });
  const chart = ganttChart(idle, new Date(T0));
  assert.equal(chart.spanMs, 0);
  assert.deepEqual(chart.rows.map((row) => row.bars.length), [0, 0]);
});

test("a very short bar is still wide enough to see", () => {
  const chart = ganttChart(run({ attempts: [attempt("fit_score", "claude", 10, 0)] }), new Date(T0 + 60_000));
  assert.ok(chart.rows[1].bars[0].widthPct >= 0.5);
});
