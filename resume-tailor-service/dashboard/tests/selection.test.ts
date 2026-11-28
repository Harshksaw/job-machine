import assert from "node:assert/strict";
import test from "node:test";

import { MAX_SELECTION, dossierIds, toggleIds } from "../src/lib/selection.ts";
import type { FunnelNode } from "../src/types.ts";

function job(id: string, dossier = true): FunnelNode {
  return {
    key: id, label: id, kind: "job", count: 1, children: [],
    job: { id, company: "Acme", role: "Engineer", fit_score: 8, status: "ready", dossier },
  } as FunnelNode;
}

function group(key: string, children: FunnelNode[]): FunnelNode {
  return { key, label: key, kind: "stage", count: children.length, children } as FunnelNode;
}

test("dossierIds collects dossier jobs at any depth and skips research items", () => {
  const tree = group("linkedin", [group("ready", [job("a"), job("b", false)]), group("eligible", [job("c")])]);
  assert.deepEqual(dossierIds(tree), ["a", "c"]);
  assert.deepEqual(dossierIds(job("z")), ["z"]);
  assert.deepEqual(dossierIds(job("z", false)), []);
});

test("toggling ids that are all selected removes them, otherwise it adds the missing ones", () => {
  assert.deepEqual(toggleIds(["a"], ["b", "c"]), ["a", "b", "c"]);
  assert.deepEqual(toggleIds(["a", "b", "c"], ["b", "c"]), ["a"]);
  assert.deepEqual(toggleIds(["a", "b"], ["b", "c"]), ["a", "b", "c"]);
});

test("the selection never exceeds what one batch accepts and never repeats an id", () => {
  const many = Array.from({ length: MAX_SELECTION + 10 }, (_, i) => `j${i}`);
  assert.equal(toggleIds([], many).length, MAX_SELECTION);
  assert.deepEqual(toggleIds(["a"], ["a", "a"]), []);
  assert.deepEqual(toggleIds([], ["x", "x"]), ["x"]);
});
