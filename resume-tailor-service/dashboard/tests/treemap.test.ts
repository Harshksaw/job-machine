import assert from "node:assert/strict";
import test from "node:test";

import { squarify, treemapItems, type TreemapItem } from "../src/lib/treemap.ts";
import type { FunnelNode } from "../src/types.ts";

function node(key: string, count: number, children: FunnelNode[] = [], kind = "stage"): FunnelNode {
  return { key, label: key, kind, count, children } as FunnelNode;
}

function item(id: string, value: number): TreemapItem {
  return { id, label: id, value, node: null };
}

const frame = { x: 0, y: 0, w: 100, h: 60 };

test("tiles fill the frame and each area follows its value", () => {
  const tiles = squarify([item("a", 6), item("b", 6), item("c", 3), item("d", 2), item("e", 2), item("f", 1)], frame);
  assert.equal(tiles.length, 6);
  const total = tiles.reduce((sum, tile) => sum + tile.w * tile.h, 0);
  assert.ok(Math.abs(total - 100 * 60) < 1e-6);
  const a = tiles.find((tile) => tile.id === "a")!;
  assert.ok(Math.abs(a.w * a.h - (6 / 20) * 6000) < 1e-6);
});

test("every tile stays inside the frame", () => {
  const tiles = squarify([item("a", 5), item("b", 3), item("c", 1), item("d", 1)], frame);
  for (const tile of tiles) {
    assert.ok(tile.x >= -1e-9 && tile.y >= -1e-9);
    assert.ok(tile.x + tile.w <= frame.w + 1e-9 && tile.y + tile.h <= frame.h + 1e-9);
  }
});

test("zero and negative values are skipped, empty input gives no tiles", () => {
  assert.deepEqual(squarify([item("a", 0), item("b", -2)], frame), []);
  assert.deepEqual(squarify([], frame), []);
  assert.equal(squarify([item("a", 4), item("z", 0)], frame).length, 1);
});

test("a single item takes the whole frame", () => {
  const [tile] = squarify([item("a", 9)], frame);
  assert.deepEqual([tile.x, tile.y, tile.w, tile.h], [0, 0, 100, 60]);
});

test("items are sized by node count and ids are paths", () => {
  const items = treemapItems([node("linkedin", 3, [node("A", 3)], "source"), node("empty", 0)], "");
  assert.deepEqual(items.map((i) => [i.id, i.value]), [["linkedin", 3]]);
  const inner = treemapItems(items[0].node!.children, "linkedin");
  assert.deepEqual(inner.map((i) => i.id), ["linkedin/A"]);
});

test("a stage listing fewer jobs than its count gets a remainder tile", () => {
  const stage = node("ready", 25, [node("j1", 1, [], "job"), node("j2", 1, [], "job")]);
  const items = treemapItems(stage.children, "ready", stage.count);
  assert.deepEqual(items.map((i) => [i.id, i.value, Boolean(i.more)]), [
    ["ready/j1", 1, false],
    ["ready/j2", 1, false],
    ["ready/__more", 23, true],
  ]);
});

test("no remainder tile when every job is listed", () => {
  const stage = node("ready", 2, [node("j1", 1, [], "job"), node("j2", 1, [], "job")]);
  assert.equal(treemapItems(stage.children, "ready", stage.count).length, 2);
});
