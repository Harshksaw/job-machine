import assert from "node:assert/strict";
import test from "node:test";

import { ago, groupWorkflows, runAttention, runningByTool, staleApplications, usageBar } from "../src/lib/activity.ts";

test("usageBar shows what is left, warns at 80 percent and caps when over", () => {
  assert.deepEqual(usageBar(5, 20), { pct: 25, tone: "ok", label: "$15.00 left" });
  assert.equal(usageBar(17, 20).tone, "warn");
  const over = usageBar(246.0642, 100);
  assert.equal(over.pct, 100);
  assert.equal(over.tone, "over");
  assert.equal(over.label, "over by $146.06");
  assert.equal(usageBar(20, 20).label, "limit reached");
  assert.deepEqual(usageBar(3, null), { pct: 0, tone: "none", label: "no limit set" });
});

const row = (id: string, status: string, tool = "", updated = "2026-11-28T10:00:00Z") => ({ id, status, tool, updated });

test("groupWorkflows splits by state and sorts newest first", () => {
  const groups = groupWorkflows([
    row("a", "running", "opencode", "2026-11-28T10:00:00Z"),
    row("b", "running", "cursor", "2026-11-28T11:00:00Z"),
    row("c", "queued"),
    row("d", "blocked"),
    row("e", "completed"),
  ]);
  assert.deepEqual(groups.running.map((r) => r.id), ["b", "a"]);
  assert.equal(groups.queued.length, 1);
  assert.equal(groups.blocked.length, 1);
  assert.equal(groups.completed.length, 1);
});

test("groupWorkflows caps completed rows", () => {
  const rows = Array.from({ length: 10 }, (_, i) => row(String(i), "completed"));
  assert.equal(groupWorkflows(rows, 4).completed.length, 4);
});

test("runningByTool counts only active workflows with a tool", () => {
  const counts = runningByTool([
    row("a", "running", "opencode"),
    row("b", "running", "opencode"),
    row("c", "queued", "gemini"),
    row("d", "blocked", "codex"),
    row("e", "running", ""),
  ]);
  assert.deepEqual(counts, { opencode: 2 });
});

test("ago formats seconds, minutes, hours and bad input", () => {
  const now = Date.parse("2026-11-28T12:00:00Z");
  assert.equal(ago("2026-11-28T11:59:58Z", now), "just now");
  assert.equal(ago("2026-11-28T11:59:30Z", now), "30s ago");
  assert.equal(ago("2026-11-28T11:55:00Z", now), "5m ago");
  assert.equal(ago("2026-11-28T09:00:00Z", now), "3h ago");
  assert.equal(ago(null, now), "never");
});

const NOW = Date.parse("2026-11-28T12:00:00Z");
const run = (patch: object) => ({
  id: "r", job_id: "j", company: "Acme", role: "Engineer", stage: "research-job", tool: "opencode",
  status: "running", updated: "2026-11-28T11:59:00Z", detail: "", quiet_minutes: 0,
  events: [{ at: "2026-11-28T11:50:00Z" }], ...patch,
});

test("runAttention flags blocked, stuck, quiet and long queued runs, worst first", () => {
  const items = runAttention([
    run({ id: "ok" }),
    run({ id: "blocked", status: "blocked", detail: "Invalid credential" }),
    run({ id: "stuck", events: [{ at: "2026-11-28T11:00:00Z" }] }),
    run({ id: "quiet", quiet_minutes: 12 }),
    run({ id: "queued", status: "queued", events: [{ at: "2026-11-28T11:00:00Z" }] }),
    run({ id: "fresh-queue", status: "queued", events: [{ at: "2026-11-28T11:55:00Z" }] }),
    run({ id: "done", status: "completed", events: [{ at: "2026-11-28T08:00:00Z" }] }),
  ], NOW);
  assert.deepEqual(items.map((i) => i.key), ["stuck", "blocked", "queued", "quiet"]);
  assert.equal(items.find((i) => i.key === "blocked")?.retryable, true);
  assert.match(items[0].reason, /Running 1h 0m in research-job on opencode/);
});

test("staleApplications keeps only applying dossiers older than a day, oldest first", () => {
  const job = (id: string, status: string, updated_at: string) => ({ id, company: id, role: "Dev", status, updated_at });
  const items = staleApplications([
    job("fresh", "applying", "2026-11-28T10:00:00Z"),
    job("old", "applying", "2026-11-27T10:00:00Z"),
    job("older", "applying", "2026-11-25T10:00:00Z"),
    job("applied", "applied", "2026-11-20T10:00:00Z"),
  ], NOW);
  assert.deepEqual(items.map((i) => i.key), ["older", "old"]);
  assert.match(items[0].reason, /3 days/);
});
