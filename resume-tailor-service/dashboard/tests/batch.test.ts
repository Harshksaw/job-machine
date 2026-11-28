import assert from "node:assert/strict";
import test from "node:test";

import { MAX_BATCH, batchFilter, queueLabel } from "../src/lib/batch.ts";

test("blank fields leave the filter open and the limit defaults to 20", () => {
  assert.deepEqual(batchFilter({ status: "", minFit: "", limit: "" }), { status: "", limit: 20 });
});

test("min fit and limit are clamped to what the API accepts", () => {
  assert.deepEqual(batchFilter({ status: "ready", minFit: "11", limit: "500" }), { status: "ready", min_fit: 10, limit: MAX_BATCH });
  assert.deepEqual(batchFilter({ status: "", minFit: "0", limit: "0" }), { status: "", min_fit: 1, limit: 1 });
  assert.deepEqual(batchFilter({ status: "", minFit: "7.6", limit: "12.4" }), { status: "", min_fit: 8, limit: 12 });
});

test("junk numbers are treated as blank", () => {
  assert.deepEqual(batchFilter({ status: "", minFit: "abc", limit: "x" }), { status: "", limit: 20 });
});

test("the queue button says what it will do", () => {
  assert.equal(queueLabel(0), "Nothing to queue");
  assert.equal(queueLabel(1), "Queue 1 run");
  assert.equal(queueLabel(14), "Queue 14 runs");
});
