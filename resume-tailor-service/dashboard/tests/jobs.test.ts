import assert from "node:assert/strict";
import test from "node:test";

import { inInboxQueue, inboxBlocker, sortInbox } from "../src/lib/jobs.ts";

test("needs-you includes blocked answers and queued outreach", () => {
  assert.equal(
    inInboxQueue({ status: "applying", needs_user_input: true }, "needs-you"),
    true
  );
  assert.equal(
    inInboxQueue(
      { status: "applied", needs_user_input: false, queued_person_count: 2 },
      "needs-you"
    ),
    true
  );
  assert.equal(
    inInboxQueue(
      { status: "applied", needs_user_input: false, queued_person_count: 0 },
      "needs-you"
    ),
    false
  );
  assert.equal(
    inInboxQueue({ status: "skipped", needs_user_input: true }, "needs-you"),
    false
  );
});

test("follow-up queue includes only server-eligible application nudges", () => {
  assert.equal(
    inInboxQueue({ status: "applied", follow_up_eligible: true }, "follow-up"),
    true
  );
  assert.equal(
    inInboxQueue({ status: "applied", follow_up_eligible: false }, "follow-up"),
    false
  );
  assert.equal(
    inInboxQueue({ status: "rejected", follow_up_eligible: false }, "follow-up"),
    false
  );
});

test("inboxBlocker prefers the action a human needs to take", () => {
  assert.equal(
    inboxBlocker({
      needs_user_input: true,
      next_action: "Confirm salary band",
    }),
    "Confirm salary band"
  );
  assert.equal(
    inboxBlocker({ needs_user_input: true, next_action: "" }),
    "Needs your input"
  );
  assert.equal(
    inboxBlocker({ queued_person_count: 2, next_action: "Apply" }),
    "2 outreach waiting approval"
  );
  assert.equal(
    inboxBlocker({ next_action: "Hold for later", notes: "ignored" }),
    "Hold for later"
  );
});

test("tier and hiring location precede fit in the Inbox", () => {
  const job = (name: string, tier: number, region: number, fit: number) => ({
    name, fit_score: fit, updated_at: "", priority: "normal",
    hiring_priority: { tier_rank: tier, location_rank: region, label: name },
  });
  const jobs = [job("Other tier", 3, 0, 10), job("Worldwide", 0, 2, 9),
    job("Canada", 0, 0, 7), job("Canada higher fit", 0, 0, 8)];
  assert.deepEqual(sortInbox(jobs).map(j => j.name),
    ["Canada higher fit", "Canada", "Worldwide", "Other tier"]);
});
