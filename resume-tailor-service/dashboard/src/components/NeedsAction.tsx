import { useMemo, useState } from "react";
import { AlertTriangle, CheckCircle2 } from "lucide-react";
import {
  APPLYING_STALE_HOURS,
  QUEUE_LONG_MIN,
  RUN_LONG_MIN,
  RUN_QUIET_MIN,
  runAttention,
  staleApplications,
  type AttentionItem,
  type AttentionJob,
  type AttentionRun,
} from "../lib/activity";

type Tab = "runs" | "applications";

const KIND_LABEL: Record<AttentionItem["kind"], string> = {
  blocked: "Blocked",
  stuck: "Taking too long",
  quiet: "Gone quiet",
  "queued-long": "Waiting in queue",
  "stale-application": "No movement",
};

const KIND_STYLE: Record<AttentionItem["kind"], string> = {
  blocked: "bg-red-500/15 text-red-300",
  stuck: "bg-red-500/15 text-red-300",
  quiet: "bg-amber-500/15 text-amber-300",
  "queued-long": "bg-amber-500/15 text-amber-300",
  "stale-application": "bg-amber-500/15 text-amber-300",
};

interface Props {
  runs: AttentionRun[];
  jobs: AttentionJob[];
  now: number;
  onOpenDossier: (id: string) => void;
  onRetry: (workflowId: string, jobId: string) => void;
}

export default function NeedsAction({ runs, jobs, now, onOpenDossier, onRetry }: Props) {
  const runItems = useMemo(() => runAttention(runs, now), [runs, now]);
  const appItems = useMemo(() => staleApplications(jobs, now), [jobs, now]);
  const [tab, setTab] = useState<Tab>("runs");
  const urgent = runItems.some((item) => item.severity === "high");
  const total = runItems.length + appItems.length;

  if (total === 0) {
    return (
      <section className="jm-panel flex items-center gap-2 px-4 py-2.5 text-sm text-emerald-300" aria-label="Needs action">
        <CheckCircle2 className="h-4 w-4" aria-hidden />
        Nothing is stuck. Every run is moving and no application has stalled.
      </section>
    );
  }

  // Open on whichever tab has the urgent items, never on an empty one.
  const shown: Tab = tab === "runs" && runItems.length === 0 ? "applications" : tab === "applications" && appItems.length === 0 ? "runs" : tab;
  const items = shown === "runs" ? runItems : appItems;

  return (
    <section
      className={`jm-panel border-l-4 p-4 ${urgent ? "border-l-red-500" : "border-l-amber-400"}`}
      aria-label="Needs action"
      role="alert"
    >
      <h2 className="mb-3 flex items-center gap-2 text-sm font-semibold text-zinc-100">
        <AlertTriangle className={`h-4 w-4 ${urgent ? "text-red-400" : "text-amber-300"}`} aria-hidden />
        Needs action
        <span className="rounded-full bg-zinc-800 px-2 text-xs tabular-nums text-zinc-200">{total}</span>
        <span className="ml-auto hidden text-[11px] font-normal text-zinc-400 md:inline">
          runs over {RUN_LONG_MIN}m, quiet over {RUN_QUIET_MIN}m, queued over {QUEUE_LONG_MIN}m, applying over {APPLYING_STALE_HOURS}h
        </span>
      </h2>

      <div role="tablist" aria-label="Needs action groups" className="mb-2.5 jm-tab-bar">
        {(
          [
            ["runs", "Agent runs", runItems.length],
            ["applications", "Applications", appItems.length],
          ] as const
        ).map(([id, label, count]) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={shown === id}
            onClick={() => setTab(id)}
            className={`jm-tab h-8.5 px-3.5 text-xs font-semibold ${
              shown === id
                ? "bg-zinc-800 text-white ring-1 ring-inset ring-zinc-500 shadow-sm"
                : "text-zinc-300 hover:text-white"
            }`}
          >
            <span>{label}</span>
            <span className={`ml-1.5 tabular-nums text-xs font-semibold px-1.5 py-0.2 rounded-full border ${
              shown === id
                ? "bg-zinc-700 text-white border-zinc-500"
                : "bg-zinc-800 text-zinc-300 border-zinc-600/70"
            }`}>{count}</span>
          </button>
        ))}
      </div>

      <ul role="tabpanel" className="max-h-72 overflow-y-auto">
        {items.slice(0, shown === "applications" ? 40 : 20).map((item) => (
          <li key={item.key} className="flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-zinc-800 py-2 first:border-t-0">
            <span className={`rounded-full px-2 py-0.5 text-[11px] ${KIND_STYLE[item.kind]}`}>{KIND_LABEL[item.kind]}</span>
            <button type="button" className="text-left text-sm text-teal-300 hover:underline" onClick={() => onOpenDossier(item.job_id)}>
              {item.title}
            </button>
            <span className="min-w-0 flex-1 truncate text-xs text-zinc-400">{item.reason}</span>
            <div className="ml-auto flex gap-1.5">
              {item.retryable && item.workflowId && (
                <button type="button" className="jm-btn-secondary h-7 px-2 text-xs" onClick={() => onRetry(item.workflowId!, item.job_id)}>
                  Retry stage
                </button>
              )}
              <button type="button" className="jm-btn-ghost h-7 px-2 text-xs" onClick={() => onOpenDossier(item.job_id)}>
                Open dossier
              </button>
            </div>
          </li>
        ))}
        {items.length > (shown === "applications" ? 40 : 20) && (
          <li className="border-t border-zinc-800 py-2 text-xs text-zinc-500">
            Showing the worst {shown === "applications" ? 40 : 20} of {items.length}.
          </li>
        )}
      </ul>
    </section>
  );
}
