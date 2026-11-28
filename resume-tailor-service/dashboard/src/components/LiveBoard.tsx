import { useCallback, useEffect, useMemo, useState } from "react";
import { Radio } from "lucide-react";
import { getPipelineLive } from "../api";
import { elapsedLabel, liveLanes } from "../lib/live";
import type { LiveSnapshot } from "../types";

const BUSY_POLL_MS = 3_000;
const IDLE_POLL_MS = 30_000;

/** Which agent is on which step right now: one lane per adapter, polled every 3s while
 * anything runs or waits and every 30s otherwise. */
export default function LiveBoard({ adapters, onOpenRun }: { adapters: string[]; onOpenRun: (runId: string) => void }) {
  const [live, setLive] = useState<LiveSnapshot | null>(null);
  const [failed, setFailed] = useState(false);
  const [now, setNow] = useState(() => new Date());

  const load = useCallback(async () => {
    try {
      setLive(await getPipelineLive());
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }, []);

  const busy = live !== null && (live.running.length > 0 || live.queued > 0);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void load();
    }, busy ? BUSY_POLL_MS : IDLE_POLL_MS);
    return () => window.clearInterval(timer);
  }, [load, busy]);

  useEffect(() => {
    if (!busy) return;
    const timer = window.setInterval(() => setNow(new Date()), 1_000);
    return () => window.clearInterval(timer);
  }, [busy]);

  const lanes = useMemo(() => (live ? liveLanes(live, adapters) : []), [live, adapters]);

  return (
    <section className="jm-panel p-4" aria-label="Live board">
      <h3 className="flex items-center gap-2 border-b border-zinc-600 pb-2 text-sm font-semibold text-zinc-100">
        <Radio className={`h-4 w-4 ${busy ? "text-teal-300" : "text-zinc-500"}`} aria-hidden /> Live board
        {live && (
          <span className="ml-auto text-xs font-normal text-zinc-400">
            {live.running.length} running · {live.queued} queued
          </span>
        )}
      </h3>
      {failed && <p className="mt-2 text-xs text-rose-300">Could not reach the live board; showing the last snapshot.</p>}
      {live === null && !failed && <p className="mt-2 text-sm text-zinc-500">Loading.</p>}
      <ul className="mt-3 grid gap-3 md:grid-cols-2 xl:grid-cols-3">
        {lanes.map((lane) => (
          <li key={lane.adapter} className="rounded-lg border border-zinc-700 bg-zinc-900/60 p-3">
            <div className="flex items-center gap-2 text-sm">
              <span className={`h-2 w-2 rounded-full ${lane.steps.length > 0 ? "bg-teal-400" : "bg-zinc-600"}`} aria-hidden />
              <span className="font-medium text-zinc-100">{lane.adapter}</span>
              <span className="ml-auto text-xs text-zinc-500">{lane.steps.length > 0 ? `${lane.steps.length} busy` : "idle"}</span>
            </div>
            <ul className="mt-2 space-y-1">
              {lane.steps.map((entry) => (
                <li key={`${entry.run_id}:${entry.step}`}>
                  <button
                    type="button"
                    className="flex w-full items-baseline gap-2 text-left text-xs hover:text-teal-200"
                    onClick={() => onOpenRun(entry.run_id)}
                  >
                    <span className="font-medium text-zinc-100">{entry.step}</span>
                    <span className="truncate text-zinc-400">{entry.company ? `${entry.company}, ${entry.role}` : entry.role}</span>
                    <span className="ml-auto shrink-0 tabular-nums text-teal-200">{elapsedLabel(entry.started_at, now)}</span>
                  </button>
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ul>
    </section>
  );
}
