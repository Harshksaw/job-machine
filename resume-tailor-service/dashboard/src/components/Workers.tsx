import { useCallback, useEffect, useRef, useState } from "react";
import { Cpu, ScrollText } from "lucide-react";
import {
  getPipelineWorker,
  getWorkerLog,
  getWorkers,
  startWorkflow,
  stopWorker,
  triggerReconciler,
  type WorkerRow,
  type WorkersSnapshot,
  type WorkerState,
} from "../api";
import type { PipelineWorkerStatus } from "../types";
import { ago } from "../lib/activity";

const POLL_MS = 3_000;

const STATE_STYLE: Record<WorkerState, { dot: string; badge: string; label: string }> = {
  working: { dot: "bg-emerald-400 animate-pulse", badge: "bg-emerald-950/60 text-emerald-300 border-emerald-700/60", label: "Working" },
  quiet: { dot: "bg-amber-400", badge: "bg-amber-950/60 text-amber-300 border-amber-700/60", label: "Quiet" },
  stalled: { dot: "bg-rose-500", badge: "bg-rose-950/60 text-rose-300 border-rose-700/60", label: "Stalled" },
  stopped: { dot: "bg-zinc-500", badge: "bg-zinc-800 text-zinc-300 border-zinc-700", label: "Stopped" },
  queued: { dot: "bg-sky-400", badge: "bg-sky-950/60 text-sky-300 border-sky-700/60", label: "Waiting for a slot" },
};

function duration(seconds: number | null | undefined): string {
  if (seconds == null) return "no output yet";
  if (seconds < 60) return `${seconds}s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
  return `${Math.floor(seconds / 3600)}h ${Math.floor((seconds % 3600) / 60)}m`;
}

function since(iso: string | null | undefined, now: number): string {
  const then = iso ? Date.parse(iso) : NaN;
  return Number.isNaN(then) ? "" : duration(Math.max(0, Math.round((now - then) / 1000)));
}

function StateBadge({ state }: { state: WorkerState }) {
  const style = STATE_STYLE[state];
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11px] font-medium ${style.badge}`}>
      <span className={`h-1.5 w-1.5 rounded-full ${style.dot}`} aria-hidden />
      {style.label}
    </span>
  );
}

function LogPane({ worker }: { worker: WorkerRow | null }) {
  const [lines, setLines] = useState<string[]>([]);
  const [quiet, setQuiet] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [follow, setFollow] = useState(true);
  const box = useRef<HTMLPreElement>(null);

  const key = worker ? `${worker.kind}:${worker.kind === "workflow" ? worker.id : worker.log}` : "";

  useEffect(() => {
    if (!worker) return;
    let alive = true;
    const name = worker.kind === "workflow" ? worker.id : worker.log;
    const pull = async () => {
      if (!name || document.visibilityState !== "visible") return;
      try {
        const result = await getWorkerLog(worker.kind, name);
        if (!alive) return;
        setLines(result.lines);
        setQuiet(result.quiet_seconds);
        setError("");
      } catch (err) {
        if (alive) setError(err instanceof Error ? err.message : "Could not load the log.");
      }
    };
    setLines([]);
    void pull();
    const timer = window.setInterval(() => void pull(), POLL_MS);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
    // The worker object changes every poll; its identity is the key.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  useEffect(() => {
    if (follow && box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [lines, follow]);

  return (
    <section className="jm-panel flex min-h-0 flex-col p-4" aria-label="Live log">
      <h2 className="jm-section-title">
        <ScrollText className="h-4 w-4 text-teal-300" aria-hidden />
        Live log
        {worker && <span className="ml-2 truncate text-xs font-normal text-zinc-300">{worker.name}</span>}
        <label className="ml-auto flex items-center gap-1.5 text-xs font-normal text-zinc-300">
          <input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} />
          Follow
        </label>
      </h2>
      {!worker ? (
        <p className="mt-3 text-xs text-zinc-400">Pick a worker to watch its output.</p>
      ) : (
        <>
          <p className="mt-1 text-[11px] text-zinc-400">
            {error ? <span className="text-rose-300">{error}</span> : quiet == null ? "No log file yet." : `Last output ${duration(quiet)} ago · refreshes every ${POLL_MS / 1000}s`}
          </p>
          <pre
            ref={box}
            className="mt-2 min-h-[16rem] flex-1 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-zinc-800 bg-zinc-950 p-3 font-mono text-[11px] leading-relaxed text-zinc-200"
          >
            {lines.length ? lines.join("\n") : "Nothing written yet."}
          </pre>
        </>
      )}
    </section>
  );
}

export default function Workers({ onOpenDossier }: { onOpenDossier: (id: string) => void }) {
  const [snap, setSnap] = useState<WorkersSnapshot | null>(null);
  const [poolStatus, setPoolStatus] = useState<PipelineWorkerStatus | null>(null);
  const [failed, setFailed] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const [selected, setSelected] = useState<string>("");

  const load = useCallback(async () => {
    try {
      const [w, p] = await Promise.all([getWorkers(), getPipelineWorker().catch(() => null)]);
      setSnap(w);
      setPoolStatus(p);
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void load();
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [load]);

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1_000);
    return () => window.clearInterval(timer);
  }, []);

  async function retry(w: WorkerRow) {
    if (!w.job_id || (w.goal !== "research" && w.goal !== "prepare")) return;
    try {
      await startWorkflow(w.job_id, w.goal, w.id);
    } finally {
      void load();
    }
  }

  async function stop(w: WorkerRow, reconcile = false) {
    if (!window.confirm(`${reconcile ? "Stop and reconcile" : "Stop"} ${w.name}? You can retry the stage afterwards.`)) return;
    try {
      await stopWorker(w.id);
      if (reconcile) await triggerReconciler(false, true);
    } finally {
      void load();
    }
  }

  const all = snap ? [...snap.workflows, ...snap.lanes, ...snap.finished, ...snap.logs] : [];
  const idOf = (w: WorkerRow) => `${w.kind}:${w.id}`;
  const current = all.find((w) => idOf(w) === selected) ?? snap?.workflows.find((w) => w.state !== "queued") ?? snap?.lanes.find((w) => w.state !== "stopped") ?? null;

  const count = (state: WorkerState) => [...(snap?.workflows ?? []), ...(snap?.lanes ?? [])].filter((w) => w.state === state).length;
  const busySlots = snap?.workflows.filter((w) => w.status === "running").length ?? 0;

  const pick = (w: WorkerRow) => (
    <button
      type="button"
      onClick={() => setSelected(idOf(w))}
      aria-pressed={current ? idOf(current) === idOf(w) : false}
      className={`w-full rounded-lg border p-3 text-left transition ${
        current && idOf(current) === idOf(w) ? "border-teal-500/70 bg-zinc-900" : "border-zinc-800 bg-zinc-950/40 hover:border-zinc-600"
      }`}
    >
      <div className="flex items-center gap-2">
        <span className="min-w-0 flex-1 truncate text-sm font-semibold text-zinc-50">{w.name}</span>
        <StateBadge state={w.state} />
      </div>
      {w.kind === "workflow" && (
        <>
          <p className="mt-1.5 text-xs text-zinc-200">
            {w.goal} · step {w.step || "?"} of {w.steps}: <span className="font-medium text-teal-200">{w.stage}</span>
            {w.tool ? ` · on ${w.tool}` : " · choosing a worker"}
          </p>
          <div className="mt-1.5 flex gap-1" aria-hidden>
            {Array.from({ length: w.steps ?? 0 }, (_, i) => (
              <span key={i} className={`h-1 flex-1 rounded-full ${i + 1 < (w.step ?? 0) ? "bg-emerald-500" : i + 1 === w.step ? "bg-teal-400" : "bg-zinc-700"}`} />
            ))}
          </div>
          <p className="mt-1.5 text-[11px] text-zinc-400">
            Running {since(w.started, now)} · last output {w.quiet_seconds == null ? "none yet" : `${duration(w.quiet_seconds)} ago`}
          </p>
          {w.detail && <p className="mt-0.5 truncate text-[11px] text-zinc-400">{w.detail}</p>}
        </>
      )}
      {w.kind === "lane" && (
        <p className="mt-1.5 text-xs text-zinc-300">
          {w.state === "stopped" ? "Not running" : `Running ${since(w.started, now)}`}
          {w.batches_today ? ` · ${w.batches_today} batches today` : ""}
          {w.quiet_seconds != null ? ` · last output ${duration(w.quiet_seconds)} ago` : ""}
        </p>
      )}
      {w.kind === "lane" && w.last_line && <p className="mt-0.5 truncate font-mono text-[11px] text-zinc-400">{w.last_line}</p>}
      {w.kind === "file" && <p className="mt-1 text-[11px] text-zinc-400">last output {duration(w.quiet_seconds)} ago</p>}
    </button>
  );

  return (
    <div className="grid h-full min-h-0 gap-3 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]">
      <div className="min-h-0 space-y-3 overflow-y-auto pr-1">
        <div className="jm-panel flex flex-wrap items-center gap-x-4 gap-y-1 px-4 py-2.5" role="status" aria-live="polite">
          <Cpu className="h-4 w-4 text-teal-300" aria-hidden />
          <span className="text-sm font-medium text-zinc-100">
            {snap ? `${busySlots} of ${snap.slots} worker slots busy` : "Loading workers"}
          </span>
          {(["working", "quiet", "stalled", "stopped"] as WorkerState[]).map((s) => (
            <span key={s} className="flex items-center gap-1.5 text-xs text-zinc-300">
              <span className={`h-2 w-2 rounded-full ${STATE_STYLE[s].dot.replace(" animate-pulse", "")}`} aria-hidden />
              {count(s)} {s}
            </span>
          ))}
          {poolStatus && (
            <span className="rounded-full border border-zinc-700 bg-zinc-900 px-2 py-0.5 text-xs text-zinc-300 tabular-nums">
              Pipeline pool: {poolStatus.running ? `${poolStatus.workers}/${poolStatus.max_workers}` : "off"}
            </span>
          )}
          {failed && <span className="ml-auto text-xs text-amber-300">Could not refresh, showing the last snapshot</span>}
        </div>

        <section className="jm-panel p-4" aria-label="Workflow workers">
          <h2 className="jm-section-title">Workflow workers <span className="ml-auto text-xs font-normal text-zinc-400">research and prepare assignments</span></h2>
          {snap && snap.workflows.length === 0 && <p className="mt-2 text-xs text-zinc-400">No workflow is running or waiting.</p>}
          <ul className="mt-2 space-y-2">
            {snap?.workflows.map((w) => (
              <li key={w.id}>
                {pick(w)}
                <div className="mt-1 flex justify-end gap-1.5">
                  {w.state === "stalled" && (
                    <button
                      type="button"
                      className="jm-btn-primary h-6 px-2 text-xs"
                      onClick={() => void stop(w, true)}
                    >
                      Stop &amp; Reconcile
                    </button>
                  )}
                  <button
                    type="button"
                    className="jm-btn-ghost h-6 px-2 text-xs"
                    onClick={() => void stop(w)}
                  >
                    Stop
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </section>

        <section className="jm-panel p-4" aria-label="Lanes">
          <h2 className="jm-section-title">Lanes <span className="ml-auto text-xs font-normal text-zinc-400">batch agents: apply, outreach, score</span></h2>
          <ul className="mt-2 space-y-2">
            {snap?.lanes.map((w) => <li key={w.id}>{pick(w)}</li>)}
          </ul>
        </section>

        <section className="jm-panel p-4" aria-label="Recently finished">
          <h2 className="jm-section-title">Recently finished</h2>
          {snap && snap.finished.length === 0 && <p className="mt-2 text-xs text-zinc-400">Nothing yet.</p>}
          <ul className="mt-2 space-y-2">
            {snap?.finished.map((w) => (
              <li key={w.id} className="flex flex-wrap items-center gap-2">
                <span className={`h-2 w-2 rounded-full ${w.status === "blocked" ? "bg-amber-400" : "bg-emerald-400"}`} aria-hidden />
                <button type="button" className="min-w-0 flex-1 truncate text-left text-sm text-teal-300 hover:underline" onClick={() => w.job_id && onOpenDossier(w.job_id)}>
                  {w.name}
                </button>
                <span className="text-xs text-zinc-400">{w.status} · {ago(w.updated, now)}</span>
                {w.log && (
                  <button type="button" className="jm-btn-ghost h-6 px-2 text-xs" onClick={() => setSelected(idOf(w))}>Log</button>
                )}
                {w.status === "blocked" && (
                  <button type="button" className="jm-btn-secondary h-6 px-2 text-xs" onClick={() => void retry(w)}>Retry stage</button>
                )}
                {w.status === "blocked" && w.detail && <p className="w-full truncate text-[11px] text-amber-300">{w.detail}</p>}
              </li>
            ))}
          </ul>
        </section>

        <section className="jm-panel p-4" aria-label="Other logs">
          <h2 className="jm-section-title">Other background logs <span className="ml-auto text-xs font-normal text-zinc-400">newest first</span></h2>
          <ul className="mt-2 space-y-2">
            {snap?.logs.map((w) => <li key={w.id}>{pick(w)}</li>)}
          </ul>
        </section>
      </div>

      <LogPane worker={current} />
    </div>
  );
}
