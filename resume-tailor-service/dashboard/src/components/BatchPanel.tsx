import { useEffect, useState } from "react";
import { Layers } from "lucide-react";
import { ApiError, PipelineError, enqueuePacketBatch, previewPacketBatch, previewPacketJobs } from "../api";
import { MAX_BATCH, batchFilter, queueLabel, type BatchForm } from "../lib/batch";
import type { BatchPreview } from "../types";

// Dossier statuses a batch is usually drawn from (app/models.py JOB_STATUSES).
const STATUSES = ["", "discovered", "researching", "ready"];

function errorText(error: unknown): string {
  if (error instanceof PipelineError) return error.lines.join("; ");
  if (error instanceof ApiError || error instanceof Error) return error.message;
  return "Request failed.";
}

/** Pick dossiers by status and fit, preview exactly which would run and which already
 * have a run, then queue that list. The preview queues nothing. */
export default function BatchPanel({
  selected,
  onClearSelected,
  onQueued,
}: {
  /** dossier ids ticked on the Flow treemap; when any, they replace the filter */
  selected: string[];
  onClearSelected: () => void;
  onQueued: () => void;
}) {
  const [form, setForm] = useState<BatchForm>({ status: "", minFit: "6", limit: "10" });
  const [preview, setPreview] = useState<BatchPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  // A preview of the old picks must not stay on screen after the picks change.
  useEffect(() => {
    setPreview(null);
  }, [selected]);

  const change = (patch: Partial<BatchForm>) => {
    setForm((current) => ({ ...current, ...patch }));
    setPreview(null);
    setNotice("");
  };

  const run = async (work: () => Promise<void>) => {
    setBusy(true);
    setError("");
    try {
      await work();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const count = preview?.would_queue.length ?? 0;

  return (
    <section className="jm-panel p-4" aria-label="Batch runs">
      <h3 className="flex items-center gap-2 border-b border-zinc-600 pb-2 text-sm font-semibold text-zinc-100">
        <Layers className="h-4 w-4 text-teal-300" aria-hidden /> Run a batch of dossiers
      </h3>
      <p className="mt-2 text-xs text-zinc-400">
        Picks dossiers by tier, hiring location, then fit (never applied, skipped or archived ones unless you pick that status), and runs the packet pipeline on each: fetch, eligibility, fit, kit and form answers. It
        stops at packet ready; nothing is sent.
      </p>
      {selected.length > 0 && (
        <p className="mt-3 flex flex-wrap items-center gap-2 rounded-md border border-teal-800 bg-teal-950/40 px-3 py-2 text-xs text-teal-100">
          {selected.length} {selected.length === 1 ? "dossier" : "dossiers"} picked on the Flow treemap. The filter below is ignored
          until you clear them.
          <button type="button" className="jm-btn-ghost ml-auto h-6 px-2 text-xs" onClick={() => { onClearSelected(); setPreview(null); }}>
            Clear picks
          </button>
        </p>
      )}
      <div className="mt-3 flex flex-wrap items-end gap-3">
        <label className="text-xs text-zinc-400">
          Status
          <select className="jm-input mt-1 h-8 w-36 py-0 text-xs" value={form.status} onChange={(e) => change({ status: e.target.value })}>
            {STATUSES.map((value) => (
              <option key={value} value={value}>
                {value || "any open"}
              </option>
            ))}
          </select>
        </label>
        <label className="text-xs text-zinc-400">
          Minimum fit
          <input className="jm-input mt-1 h-8 w-20 py-0 text-xs" inputMode="numeric" value={form.minFit} onChange={(e) => change({ minFit: e.target.value })} />
        </label>
        <label className="text-xs text-zinc-400">
          How many (up to {MAX_BATCH})
          <input className="jm-input mt-1 h-8 w-20 py-0 text-xs" inputMode="numeric" value={form.limit} onChange={(e) => change({ limit: e.target.value })} />
        </label>
        <button
          type="button"
          className="jm-btn-secondary h-8 px-3 text-xs"
          disabled={busy}
          onClick={() =>
            void run(async () =>
              setPreview(selected.length > 0 ? await previewPacketJobs(selected) : await previewPacketBatch(batchFilter(form))),
            )
          }
        >
          Preview
        </button>
        <button
          type="button"
          className="jm-btn-primary h-8 px-3 text-xs"
          disabled={busy || count === 0}
          onClick={() =>
            void run(async () => {
              const result = await enqueuePacketBatch(preview!.would_queue.map((row) => row.job_id));
              setNotice(`Queued ${result.queued.length} ${result.queued.length === 1 ? "run" : "runs"}${result.skipped.length ? `, skipped ${result.skipped.length}` : ""}.`);
              setPreview(null);
              if (selected.length > 0) onClearSelected();
              onQueued();
            })
          }
        >
          {queueLabel(count)}
        </button>
      </div>
      {error && (
        <p role="alert" className="mt-2 text-xs text-rose-300">
          {error}
        </p>
      )}
      {notice && <p className="mt-2 text-xs text-teal-300">{notice}</p>}
      {preview && (
        <div className="mt-3 text-xs">
          {preview.would_queue.length === 0 && <p className="text-zinc-500">No dossier matches, or each already has a run.</p>}
          <ul className="divide-y divide-zinc-800">
            {preview.would_queue.map((row) => (
              <li key={row.job_id} className="flex gap-2 py-1.5">
                <span className="font-medium text-zinc-100">{row.company}</span>
                <span className="truncate text-zinc-400">{row.role}</span>
                <span className="ml-auto shrink-0 tabular-nums text-zinc-300">fit {row.fit_score ?? "n/a"}</span>
              </li>
            ))}
          </ul>
          {preview.skipped.length > 0 && (
            <p className="mt-2 text-zinc-500">
              Skipped, already queued or running: {preview.skipped.map((row) => row.company).join(", ")}.
            </p>
          )}
        </div>
      )}
    </section>
  );
}
