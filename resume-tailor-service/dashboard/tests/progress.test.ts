import assert from "node:assert/strict";
import test from "node:test";

import { jobProgress } from "../src/lib/progress.ts";

const act = (kind: string, title: string, at = "2026-12-02T10:00:00Z") => ({
  id: title, kind, title, detail: "", session: "", occurred_at: null, external_id: null, created_at: at,
});

const job = (over: Record<string, unknown> = {}) =>
  ({
    status: "discovered", fit_score: null, research_brief: "", cover_letter: "", next_action: "",
    source: "Wellfound", created_at: "2026-12-01T08:00:00Z", updated_at: "2026-12-02T10:00:00Z",
    activities: [], ...over,
  }) as never;

const states = (p: ReturnType<typeof jobProgress>) => p.milestones.map((m) => m.state).join(",");

test("a new dossier is found, with researching as the next step", () => {
  const p = jobProgress(job());
  assert.equal(states(p), "done,current,todo,todo,todo,todo,todo,todo");
  assert.equal(p.headline, "At Found");
  assert.equal(p.percent, 13);
});

test("a researched dossier with a kit moves the meter and shows the fit", () => {
  const p = jobProgress(job({ status: "ready", fit_score: 8, research_brief: "a brief", cover_letter: "a letter" }));
  assert.equal(states(p), "done,done,done,current,todo,todo,todo,todo");
  assert.equal(p.milestones[1].detail, "Fit 8/10");
  assert.equal(p.percent, 38);
});

test("an applied dossier takes its date from the applied event", () => {
  const p = jobProgress(job({
    status: "applied", fit_score: 7, research_brief: "b", cover_letter: "l",
    activities: [act("note", "Form handoff", "2026-12-02T09:00:00Z"), act("applied", "Applied: Acme", "2026-12-02T12:00:00Z")],
  }));
  assert.equal(p.headline, "At Applied");
  assert.equal(p.milestones[4].at, "2026-12-02T12:00:00Z");
  assert.equal(p.milestones[3].state, "done");
});

test("a step that was skipped over shows as a gap and does not hold the meter back", () => {
  const p = jobProgress(job({ status: "applied", activities: [act("applied", "Applied: Acme")] }));
  assert.equal(p.milestones[1].state, "gap");
  assert.equal(p.milestones[2].state, "gap");
  assert.equal(p.headline, "At Applied");
});

test("outreach counts only once it was sent, a draft alone does not", () => {
  const drafted = jobProgress(job({ activities: [act("outreach", "Outreach drafted: Sam")] }));
  assert.equal(drafted.milestones[5].state, "todo");
  assert.equal(drafted.milestones[5].detail, "Drafted, not sent");
  const sent = jobProgress(job({ activities: [act("outreach", "Outreach sent: Sam")] }));
  assert.equal(sent.milestones[5].state, "done");
});

test("a rejected dossier says it stopped and has no next step", () => {
  const p = jobProgress(job({ status: "rejected", fit_score: 7, research_brief: "b" }));
  assert.equal(p.stopped, "Rejected");
  assert.equal(p.headline, "Stopped: Rejected");
  assert.ok(!p.milestones.some((m) => m.state === "current"));
});

test("the next action is trimmed to one line", () => {
  assert.equal(jobProgress(job({ next_action: "x".repeat(300) })).next.length, 140);
});
