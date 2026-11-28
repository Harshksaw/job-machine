// Squarified treemap layout for the Flow tab. No React, so it runs under node --test.
import type { FunnelNode } from "../types";

export interface TreemapItem {
  /** the path of keys from the top, joined with "/" */
  id: string;
  label: string;
  value: number;
  /** null for the remainder tile */
  node: FunnelNode | null;
  /** the "and N more" tile of a stage that lists only its top jobs */
  more?: boolean;
}

export interface Frame {
  x: number;
  y: number;
  w: number;
  h: number;
}

export type TreemapTile = TreemapItem & Frame;

/** The worst aspect ratio in a row laid along a side of length `side`. */
function worst(row: number[], side: number): number {
  const total = row.reduce((sum, value) => sum + value, 0);
  const max = Math.max(...row);
  const min = Math.min(...row);
  return Math.max((side * side * max) / (total * total), (total * total) / (side * side * min));
}

/** Lay items out in `frame`, largest first, so that tile area follows value and tiles
 * stay close to square (Bruls, Huizing and van Wijk). Items with no value are dropped. */
export function squarify(items: TreemapItem[], frame: Frame): TreemapTile[] {
  const sorted = items.filter((entry) => entry.value > 0).sort((a, b) => b.value - a.value);
  const total = sorted.reduce((sum, entry) => sum + entry.value, 0);
  if (sorted.length === 0 || frame.w <= 0 || frame.h <= 0) return [];
  const scale = (frame.w * frame.h) / total;
  const areas = sorted.map((entry) => entry.value * scale);
  const tiles: TreemapTile[] = [];
  let { x, y, w, h } = frame;
  let start = 0;
  while (start < sorted.length) {
    const side = Math.min(w, h);
    let end = start + 1;
    while (end < sorted.length && worst(areas.slice(start, end + 1), side) <= worst(areas.slice(start, end), side)) end++;
    const rowAreas = areas.slice(start, end);
    const rowTotal = rowAreas.reduce((sum, value) => sum + value, 0);
    const thickness = rowTotal / side;
    let offset = 0;
    rowAreas.forEach((area, index) => {
      const length = area / thickness;
      const tile = w >= h ? { x, y: y + offset, w: thickness, h: length } : { x: x + offset, y, w: length, h: thickness };
      tiles.push({ ...sorted[start + index], ...tile });
      offset += length;
    });
    if (w >= h) {
      x += thickness;
      w -= thickness;
    } else {
      y += thickness;
      h -= thickness;
    }
    start = end;
  }
  return tiles;
}

/** One level of the treemap: a tile per child, sized by its count. When the children
 * are job rows (the API lists only a stage's top jobs) and the parent holds more, a
 * remainder tile stands for the rest. */
export function treemapItems(nodes: FunnelNode[], parent: string, parentCount?: number): TreemapItem[] {
  const items: TreemapItem[] = [];
  for (const node of nodes) {
    const value = node.kind === "job" ? 1 : node.count;
    if (value > 0) items.push({ id: parent ? `${parent}/${node.key}` : node.key, label: node.label, value, node });
  }
  const jobs = nodes.length > 0 && nodes.every((node) => node.kind === "job");
  if (jobs && parentCount !== undefined && parentCount > nodes.length) {
    items.push({
      id: `${parent}/__more`,
      label: `${parentCount - nodes.length} more`,
      value: parentCount - nodes.length,
      node: null,
      more: true,
    });
  }
  return items;
}
