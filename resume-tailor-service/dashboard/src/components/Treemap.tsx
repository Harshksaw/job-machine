import { useMemo, useState } from "react";
import { dossierIds } from "../lib/selection";
import { squarify, treemapItems } from "../lib/treemap";
import type { FunnelNode } from "../types";

const FRAME = { x: 0, y: 0, w: 100, h: 56 };

const GOOD = new Set(["ready", "packet_ready", "applying", "applied", "outreach", "interview", "offer"]);
const REVIEW = new Set(["retained", "eligible"]);
const BAD = new Set(["ineligible", "dismissed", "run_failed", "rejected", "closed"]);

function tileTone(node: FunnelNode | null): string {
  if (!node) return "border-zinc-700 bg-zinc-800/60 text-zinc-300";
  const key = node.kind === "job" ? (node.job?.status ?? "") : node.kind === "stage" ? node.key : "";
  if (GOOD.has(key)) return "border-teal-700 bg-teal-950/70 text-teal-100 hover:bg-teal-900/70";
  if (REVIEW.has(key)) return "border-amber-700 bg-amber-950/70 text-amber-100 hover:bg-amber-900/70";
  if (BAD.has(key) || node.kind === "dropped" || node.kind === "reason") {
    return "border-rose-700 bg-rose-950/70 text-rose-100 hover:bg-rose-900/70";
  }
  return "border-zinc-600 bg-zinc-800 text-zinc-100 hover:bg-zinc-700";
}

/** Walk the zoom path (ids are key paths) down to the node whose children are shown. */
function descend(nodes: FunnelNode[], path: string[]): { nodes: FunnelNode[]; parent: FunnelNode | null } {
  let level = nodes;
  let parent: FunnelNode | null = null;
  for (const key of path) {
    const next = level.find((node) => node.key === key);
    if (!next) break;
    parent = next;
    level = next.children;
  }
  return { nodes: level, parent };
}

export default function Treemap({
  tree,
  onOpenDossier,
  selected,
  onToggle,
}: {
  tree: FunnelNode[];
  onOpenDossier: (jobId: string) => void;
  /** dossier ids ticked for a batch */
  selected: string[];
  onToggle: (ids: string[]) => void;
}) {
  const [path, setPath] = useState<string[]>([]);
  const { nodes, parent } = useMemo(() => descend(tree, path), [tree, path]);
  const tiles = useMemo(
    () => squarify(treemapItems(nodes, path.join("/"), parent?.count), FRAME),
    [nodes, path, parent],
  );
  const crumbs = useMemo(() => {
    const out: { label: string; depth: number }[] = [];
    let level = tree;
    path.forEach((key, index) => {
      const hit = level.find((node) => node.key === key);
      if (!hit) return;
      out.push({ label: hit.label, depth: index + 1 });
      level = hit.children;
    });
    return out;
  }, [tree, path]);

  const open = (key: string, node: FunnelNode | null, shift: boolean) => {
    if (!node) return;
    if (shift) {
      onToggle(dossierIds(node));
      return;
    }
    if (node.kind === "job") {
      if (node.job?.dossier) onOpenDossier(node.job.id);
      return;
    }
    if (node.children.length > 0) setPath((current) => [...current, key]);
  };

  return (
    <div>
      <nav className="flex flex-wrap items-center gap-1 text-xs text-zinc-400" aria-label="Treemap path">
        <button type="button" className="text-teal-200 hover:underline" onClick={() => setPath([])}>
          All sources
        </button>
        {crumbs.map((crumb) => (
          <span key={crumb.depth} className="flex items-center gap-1">
            <span aria-hidden>/</span>
            <button
              type="button"
              className="text-teal-200 hover:underline"
              onClick={() => setPath((current) => current.slice(0, crumb.depth))}
            >
              {crumb.label}
            </button>
          </span>
        ))}
        {parent && <span className="ml-auto tabular-nums text-zinc-500">{parent.count} listings</span>}
      </nav>
      {tiles.length === 0 ? (
        <p className="mt-3 text-sm text-zinc-500">No listings in this range.</p>
      ) : (
        <div className="relative mt-2 w-full overflow-hidden rounded-md bg-zinc-950" style={{ paddingBottom: `${FRAME.h}%` }}>
          {tiles.map((tile) => {
            const node = tile.node;
            const clickable = node !== null && (node.children.length > 0 || (node.kind === "job" && node.job?.dossier));
            const key = node ? node.key : "";
            const ids = node ? dossierIds(node) : [];
            const ticked = ids.filter((id) => selected.includes(id)).length;
            return (
              <button
                key={tile.id}
                type="button"
                disabled={!clickable && ids.length === 0}
                className={`absolute flex flex-col items-start justify-start overflow-hidden border p-1.5 text-left text-xs ${tileTone(node)} ${clickable ? "cursor-pointer" : "cursor-default"} ${ticked > 0 ? "ring-2 ring-inset ring-teal-300" : ""}`}
                style={{
                  left: `${tile.x}%`,
                  top: `${(tile.y / FRAME.h) * 100}%`,
                  width: `${tile.w}%`,
                  height: `${(tile.h / FRAME.h) * 100}%`,
                }}
                title={node?.kind === "job" && node.job ? `${node.job.company}, ${node.job.role} (${node.job.status})` : `${tile.label}: ${tile.value}`}
                onClick={(event) => open(key, node, event.shiftKey)}
              >
                <span className="w-full truncate font-medium">{tile.label}</span>
                {node?.kind !== "job" && <span className="tabular-nums opacity-80">{tile.value}</span>}
                {ticked > 0 && (
                  <span className="mt-auto rounded bg-teal-300 px-1 text-[10px] font-semibold text-zinc-900">
                    {node?.kind === "job" ? "picked" : `${ticked} picked`}
                  </span>
                )}
              </button>
            );
          })}
        </div>
      )}
      <p className="mt-2 text-xs text-zinc-500">
        Area is the number of listings. Click a tile to zoom in, a job to open its dossier. Shift click a tile to pick its listed dossiers for a batch. Teal is moving on or done, amber
        is kept for review, red is stopped.
      </p>
    </div>
  );
}
