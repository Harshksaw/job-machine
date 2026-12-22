import test from "node:test";
import assert from "node:assert/strict";
import {
  applyBulletOverride,
  moveBulletId,
  toggleBulletId,
  wordDiff,
} from "../src/lib/resumeEditor.ts";

test("wordDiff reports unchanged, removed, and added words ignoring bold markers", () => {
  const tokens = wordDiff("Built **fast** APIs for 10K users.", "Shipped fast APIs for 10K users.");
  assert.deepEqual(tokens, [
    { kind: "del", text: "Built" },
    { kind: "add", text: "Shipped" },
    { kind: "same", text: "fast" },
    { kind: "same", text: "APIs" },
    { kind: "same", text: "for" },
    { kind: "same", text: "10K" },
    { kind: "same", text: "users." },
  ]);
});

test("toggleBulletId adds missing ids and removes existing ids", () => {
  assert.deepEqual(toggleBulletId(["a", "b"], "c"), ["a", "b", "c"]);
  assert.deepEqual(toggleBulletId(["a", "b"], "a"), ["b"]);
});

test("moveBulletId swaps neighbors and ignores bounds", () => {
  assert.deepEqual(moveBulletId(["a", "b", "c"], "b", -1), ["b", "a", "c"]);
  assert.deepEqual(moveBulletId(["a", "b", "c"], "b", 1), ["a", "c", "b"]);
  assert.deepEqual(moveBulletId(["a", "b"], "a", -1), ["a", "b"]);
  assert.deepEqual(moveBulletId(["a", "b"], "b", 1), ["a", "b"]);
});

test("applyBulletOverride stores edits and clears matching or blank text", () => {
  const added = applyBulletOverride({}, "b1", "Original text", "Reworded text");
  assert.deepEqual(added, { b1: "Reworded text" });
  const reset = applyBulletOverride(added, "b1", "Original text", "  Original text  ");
  assert.deepEqual(reset, {});
  const cleared = applyBulletOverride(added, "b1", "Original text", "   ");
  assert.deepEqual(cleared, {});
});
