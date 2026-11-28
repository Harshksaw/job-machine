import { useEffect, useMemo, useState } from "react";
import { ganttChart } from "../lib/gantt";
import { formatMs } from "../lib/pipeline";
import type { PipelineRunDetail } from "../types";

function barTone(outcome: string): string {
  if (outcome === "running") return "bg-teal-400/80 animate-pulse";
  if (outcome === "ok") return "bg-teal-600";
  if (outcome === "unavailable" || outcome === "timeout") return "bg-amber-600";
  return "bg-rose-600";
}

/** Duration bars for one run: a row per step on a shared time axis, a bar per attempt,
 * labelled with the adapter. Redraws every second while the run is going. */
export default function Gantt({ run, active }: { run: PipelineRunDetail; active: boolean }) {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    if (!active) return;
    const timer = window.setInterval(() => setNow(new Date()), 1_000);
    return () => window.clearInterval(timer);
  }, [active]);
  const chart = useMemo(() => ganttChart(run, now), [run, now]);
  if (chart.spanMs === 0) return null;
  return (
    <div aria-label="Step durations" className="space-y-1">
      {chart.rows.map((row) => (
        <div key={row.step} className="flex items-center gap-2 text-xs">
          <span className="w-28 shrink-0 truncate text-zinc-400">{row.step}</span>
          <div className="relative h-5 flex-1 rounded bg-zinc-900">
            {row.bars.map((bar, index) => (
              <div
                key={index}
                className={`absolute top-0.5 flex h-4 items-center overflow-hidden rounded px-1 text-[10px] text-zinc-50 ${barTone(bar.outcome)}`}
                style={{ left: `${bar.startPct}%`, width: `${Math.min(bar.widthPct, 100 - bar.startPct)}%` }}
                title={`${row.step} on ${bar.adapter}: ${bar.outcome}, ${formatMs(bar.ms)}`}
              >
                <span className="truncate">{bar.adapter}</span>
              </div>
            ))}
          </div>
          <span className="w-14 shrink-0 text-right tabular-nums text-zinc-500">
            {formatMs(row.bars.reduce((sum, bar) => sum + bar.ms, 0) || null)}
          </span>
        </div>
      ))}
      <p className="ml-[7.5rem] text-[11px] text-zinc-500">Total {formatMs(chart.spanMs)}. Amber means the adapter was unavailable or timed out, red means it failed.</p>
    </div>
  );
}
