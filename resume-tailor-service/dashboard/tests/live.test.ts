import assert from "node:assert/strict";
import test from "node:test";

import { elapsedLabel, liveLanes } from "../src/lib/live.ts";
import type { LiveStep } from "../src/types.ts";

function step(adapter: string, name: string, startedAt = "2026-11-27T10:00:00+00:00"): LiveStep {
  return {
    run_id: `r-${name}`, job_id: `j-${name}`, company: "Acme", role: "Engineer",
    pipeline: "packet", step: name, adapter, started_at: startedAt,
  };
}

test("every named adapter gets a lane, busy or idle, and busy lanes list their steps", () => {
  const lanes = liveLanes({ running: [step("gemini", "fit_score")], queued: 2 }, ["claude", "gemini"]);
  assert.deepEqual(lanes.map((lane) => [lane.adapter, lane.steps.length]), [["claude", 0], ["gemini", 1]]);
});

test("steps with no adapter land in a code lane, shown only when it has steps", () => {
  const idle = liveLanes({ running: [], queued: 0 }, ["claude"]);
  assert.deepEqual(idle.map((lane) => lane.adapter), ["claude"]);
  const busy = liveLanes({ running: [step("", "fetch_jd")], queued: 0 }, ["claude"]);
  assert.deepEqual(busy.map((lane) => [lane.adapter, lane.steps.length]), [["claude", 0], ["code", 1]]);
});

test("an adapter missing from the config still shows when it is running something", () => {
  const lanes = liveLanes({ running: [step("opencode", "kit")], queued: 0 }, ["claude"]);
  assert.deepEqual(lanes.map((lane) => lane.adapter), ["claude", "opencode"]);
});

test("longest running step comes first in a lane", () => {
  const lanes = liveLanes(
    { running: [step("claude", "late", "2026-11-27T10:05:00+00:00"), step("claude", "early", "2026-11-27T10:00:00+00:00")], queued: 0 },
    ["claude"],
  );
  assert.deepEqual(lanes[0].steps.map((s) => s.step), ["early", "late"]);
});

test("elapsed time reads as seconds, minutes, then hours", () => {
  const start = "2026-11-27T10:00:00+00:00";
  const at = (ms: number) => new Date(Date.parse(start) + ms);
  assert.equal(elapsedLabel(start, at(7_000)), "7s");
  assert.equal(elapsedLabel(start, at(125_000)), "2m 5s");
  assert.equal(elapsedLabel(start, at(3_900_000)), "1h 5m");
  assert.equal(elapsedLabel("", at(1000)), "");
  assert.equal(elapsedLabel(start, at(-5000)), "0s");
});
