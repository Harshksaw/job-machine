import { Check } from "lucide-react";
import type { JobWorkspace } from "../types";
import { ago } from "../lib/activity";
import { jobProgress, type MilestoneState } from "../lib/progress";

const DOT: Record<MilestoneState, string> = {
  done: "border-teal-500 bg-teal-500 text-zinc-950",
  current: "border-amber-400 bg-zinc-900 text-amber-300 ring-2 ring-amber-400/30",
  gap: "border-dashed border-zinc-600 bg-zinc-900 text-zinc-500",
  todo: "border-zinc-700 bg-zinc-900 text-zinc-600",
};

const LABEL: Record<MilestoneState, string> = {
  done: "text-zinc-200",
  current: "text-amber-200",
  gap: "text-zinc-500",
  todo: "text-zinc-500",
};

const short = (iso: string | null) =>
  iso && !Number.isNaN(Date.parse(iso))
    ? new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric" })
    : "";

/** A progress meter and a milestone timeline for one dossier, shown at the top of the job card. */
export default function JobProgress({ job }: { job: JobWorkspace }) {
  const progress = jobProgress(job);
  const bar = progress.stopped ? "bg-zinc-500" : "bg-teal-500";
  return (
    <section aria-label="Job progress" className="rounded-lg border border-zinc-800 bg-zinc-950/40 px-3 py-3">
      <div className="flex items-baseline justify-between gap-3 text-xs">
        <span className={`font-medium ${progress.stopped ? "text-zinc-300" : "text-zinc-100"}`}>
          {progress.headline}
          <span className="ml-2 font-normal text-zinc-500">{progress.percent}%</span>
        </span>
        <span className="text-zinc-500" title={job.updated_at}>
          updated {ago(job.updated_at, Date.now())}
        </span>
      </div>
      <div
        role="progressbar"
        aria-label="Progress through the application journey"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={progress.percent}
        className="mt-2 h-1.5 overflow-hidden rounded-full bg-zinc-800"
      >
        <div className={`h-full rounded-full transition-[width] ${bar}`} style={{ width: `${progress.percent}%` }} />
      </div>
      <ol className="mt-3 grid grid-cols-4 gap-x-1 gap-y-3 sm:grid-cols-8">
        {progress.milestones.map((m) => (
          <li key={m.key} className="flex min-w-0 flex-col items-center gap-1 text-center" title={m.detail || m.label}>
            <span className={`flex h-5 w-5 items-center justify-center rounded-full border text-[10px] ${DOT[m.state]}`}>
              {m.state === "done" ? <Check className="h-3 w-3" strokeWidth={3} /> : null}
            </span>
            <span className={`w-full truncate text-[11px] leading-tight ${LABEL[m.state]}`}>{m.label}</span>
            <span className="h-3 text-[10px] leading-3 text-zinc-500">{m.state === "done" ? short(m.at) : ""}</span>
          </li>
        ))}
      </ol>
      {progress.next && (
        <p className="mt-2 border-t border-zinc-800 pt-2 text-xs text-zinc-400">
          <span className="text-zinc-500">Next: </span>
          {progress.next}
        </p>
      )}
    </section>
  );
}
