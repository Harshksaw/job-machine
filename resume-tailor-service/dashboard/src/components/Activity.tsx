import { useCallback, useEffect, useMemo, useState } from "react";
import { Activity as ActivityIcon, Bot, Gauge, ListChecks, RefreshCw, ScrollText } from "lucide-react";
import {
  getSystemStats,
  listJobs,
  listPipelineAdapters,
  listSessionEvents,
  listWorkflows,
  startWorkflow,
  type SessionEventRow,
  type SystemStats,
  type Workflow,
} from "../api";
import type { JobSummary } from "../types";
import { ago, groupWorkflows, runningByTool, usageBar, type UsageBar } from "../lib/activity";
import LiveBoard from "./LiveBoard";
import NeedsAction from "./NeedsAction";

const POLL_MS = 5_000;
const AUTO_KEY = "jm-activity-auto";

type Agent = NonNullable<NonNullable<SystemStats["ai_usage"]>["agents"]>[number];
type Provider = NonNullable<SystemStats["ai_usage"]>["providers"][number];

const BAR_FILL: Record<UsageBar["tone"], string> = {
  ok: "bg-teal-400",
  warn: "bg-amber-400",
  over: "bg-red-500",
  none: "bg-zinc-600",
};
const BAR_TEXT: Record<UsageBar["tone"], string> = {
  ok: "text-zinc-300",
  warn: "text-amber-300",
  over: "text-red-300",
  none: "text-zinc-500",
};

function Meter({ name, spent, budget }: { name: string; spent: number; budget: number | null }) {
  const bar = usageBar(spent, budget);
  return (
    <div>
      <div className="flex items-baseline justify-between text-xs">
        <span className="text-zinc-400">{name}</span>
        <span className="tabular-nums text-zinc-200">
          ${spent.toFixed(2)}
          {budget ? ` of $${budget}` : ""}
        </span>
      </div>
      <div
        className="mt-1 h-2 overflow-hidden rounded-full bg-zinc-800"
        role="progressbar"
        aria-label={`${name} spend`}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(bar.pct)}
      >
        <div className={`h-full rounded-full transition-all ${BAR_FILL[bar.tone]}`} style={{ width: `${bar.tone === "none" ? 0 : Math.max(bar.pct, 2)}%` }} />
      </div>
      <p className={`mt-0.5 text-[11px] ${BAR_TEXT[bar.tone]}`}>{bar.label}</p>
    </div>
  );
}

function readAuto(): boolean {
  try {
    return window.localStorage.getItem(AUTO_KEY) !== "off";
  } catch {
    return true;
  }
}

const STATUS_STYLE: Record<string, string> = {
  ok: "bg-emerald-950/60 text-emerald-300 border border-emerald-700/60",
  idle: "bg-zinc-800 text-zinc-300 border border-zinc-700",
  blocked: "bg-amber-950/60 text-amber-300 border border-amber-700/60",
};

function Section({ icon: Icon, title, note, children }: { icon: typeof Bot; title: string; note?: string; children: React.ReactNode }) {
  return (
    <section className="jm-panel p-4" aria-label={title}>
      <h2 className="jm-section-title">
        <Icon className="h-4 w-4 text-teal-300" aria-hidden />
        {title}
        {note && <span className="ml-auto text-[11px] font-normal normal-case tracking-normal text-zinc-400">{note}</span>}
      </h2>
      {children}
    </section>
  );
}

export default function Activity({
  onOpenDossier,
  onOpenPipeline,
}: {
  onOpenDossier: (id: string) => void;
  onOpenPipeline?: () => void;
}) {
  const [workflows, setWorkflows] = useState<Workflow[]>([]);
  const [agents, setAgents] = useState<Agent[]>([]);
  const [providers, setProviders] = useState<Provider[]>([]);
  const [jobs, setJobs] = useState<JobSummary[]>([]);
  const [adapterNames, setAdapterNames] = useState<string[]>([]);
  const [events, setEvents] = useState<SessionEventRow[]>([]);
  const [updatedAt, setUpdatedAt] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const [loading, setLoading] = useState(false);
  const [auto, setAuto] = useState(readAuto);
  const [now, setNow] = useState(() => Date.now());

  const load = useCallback(async () => {
    setLoading(true);
    const [wf, stats, ev, adapters, jobRows] = await Promise.allSettled([
      listWorkflows(),
      getSystemStats(),
      listSessionEvents(30),
      listPipelineAdapters(),
      listJobs(),
    ]);
    if (wf.status === "fulfilled") setWorkflows(wf.value);
    if (stats.status === "fulfilled") {
      setAgents(stats.value.ai_usage?.agents ?? []);
      setProviders(stats.value.ai_usage?.providers ?? []);
    }
    if (ev.status === "fulfilled") setEvents(ev.value);
    if (jobRows.status === "fulfilled") setJobs(jobRows.value);
    if (adapters.status === "fulfilled") setAdapterNames(adapters.value.map((a) => a.name));
    setFailed([wf, stats, ev].some((result) => result.status === "rejected"));
    if ([wf, stats, ev].some((result) => result.status === "fulfilled")) setUpdatedAt(new Date().toISOString());
    setLoading(false);
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!auto) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void load();
    }, POLL_MS);
    // Catch up at once when the tab becomes visible again.
    const onVisible = () => {
      if (document.visibilityState === "visible") void load();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [auto, load]);

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1_000);
    return () => window.clearInterval(timer);
  }, []);

  function toggleAuto() {
    const next = !auto;
    setAuto(next);
    try {
      window.localStorage.setItem(AUTO_KEY, next ? "on" : "off");
    } catch {
      /* the choice just does not persist */
    }
  }

  async function retry(row: Workflow) {
    try {
      await startWorkflow(row.job_id, row.goal, row.id);
    } finally {
      void load();
    }
  }

  const groups = useMemo(() => groupWorkflows(workflows), [workflows]);
  const held = useMemo(() => runningByTool(workflows), [workflows]);
  const jobTitle = useMemo(() => new Map(workflows.map((row) => [row.job_id, `${row.company} · ${row.role}`])), [workflows]);

  const renderRow = (row: Workflow, showRetry = false) => (
    <li key={row.id} className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 border-t border-zinc-800 py-2 first:border-t-0">
      <button type="button" className="text-left text-sm text-teal-300 hover:underline" onClick={() => onOpenDossier(row.job_id)}>
        {row.company} · {row.role}
      </button>
      <span className="text-xs text-zinc-400">
        {row.goal} · {row.stage}
        {row.tool && ` · ${row.tool}`} · {ago(row.updated, now)}
      </span>
      {(row.quiet_minutes ?? 0) >= 5 && row.status === "running" && (
        <span className="text-xs text-amber-300">quiet {row.quiet_minutes}m</span>
      )}
      {showRetry && (
        <button type="button" className="jm-btn-secondary ml-auto h-7 px-2 text-xs" onClick={() => void retry(row)}>
          Retry stage
        </button>
      )}
      {row.detail && <p className="w-full truncate text-xs text-zinc-500">{row.detail}</p>}
    </li>
  );

  const column = (label: string, rows: Workflow[], tone: string, showRetry = false) => (
    <div className="min-w-0 rounded-lg border border-zinc-800 bg-zinc-950/40 p-3">
      <h3 className="mb-1 flex items-center gap-2 text-xs font-semibold text-zinc-200">
        <span className={`h-2 w-2 rounded-full ${tone}`} aria-hidden />
        {label}
        <span className="ml-auto tabular-nums text-zinc-400">{rows.length}</span>
      </h3>
      {rows.length === 0 ? (
        <p className="py-2 text-xs text-zinc-500">None</p>
      ) : (
        <ul>{rows.map((row) => renderRow(row, showRetry))}</ul>
      )}
    </div>
  );

  return (
    <div className="h-full space-y-3 overflow-y-auto pr-1">
      <div className="jm-panel flex flex-wrap items-center gap-3 px-4 py-2.5" role="status" aria-live="polite">
        <span className={`h-2 w-2 rounded-full ${failed ? "bg-amber-400" : auto ? "animate-pulse bg-emerald-400" : "bg-zinc-500"}`} aria-hidden />
        <span className="text-sm text-zinc-200">
          {failed ? "Some data could not refresh" : auto ? "Live" : "Paused"}
        </span>
        <span className="text-xs text-zinc-400">Updated {ago(updatedAt, now)}</span>
        <div className="ml-auto flex items-center gap-2">
          <button type="button" className="jm-btn-ghost h-8 px-2 text-xs" onClick={toggleAuto} aria-pressed={auto}>
            Auto refresh every {POLL_MS / 1000}s: {auto ? "on" : "off"}
          </button>
          <button type="button" className="jm-btn-secondary h-8 px-3 text-xs" onClick={() => void load()}>
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} aria-hidden />
            Refresh now
          </button>
        </div>
      </div>

      <NeedsAction
        runs={workflows}
        jobs={jobs}
        now={now}
        onOpenDossier={onOpenDossier}
        onRetry={(workflowId, jobId) => {
          const row = workflows.find((item) => item.id === workflowId && item.job_id === jobId);
          if (row) void retry(row);
        }}
      />

      <LiveBoard adapters={adapterNames} onOpenRun={() => onOpenPipeline?.()} />

      <div className="jm-secondary">
        <Section icon={Gauge} title="Usage and limits" note="spend today and this week against your budgets">
        {providers.length === 0 ? (
          <p className="text-xs text-zinc-500">No usage recorded yet.</p>
        ) : (
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
            {providers.map((row) => {
              const blocked = agents.find((agent) => agent.tool === row.provider && agent.status === "blocked");
              return (
                <div key={row.provider} className="rounded-lg border border-zinc-800 bg-zinc-950/40 p-3">
                  <div className="mb-2 flex items-center gap-2">
                    <span className="text-sm font-medium text-zinc-100">{row.provider}</span>
                    <span className="text-[11px] text-zinc-500">{row.calls_day} calls today</span>
                    {blocked && (
                      <span className="ml-auto rounded-full bg-amber-950/60 px-2 py-0.5 text-[11px] text-amber-300">
                        {blocked.label}
                        {blocked.label === "Usage limit hit" && blocked.detail ? ` · ${blocked.detail.toLowerCase()}` : ""}
                      </span>
                    )}
                  </div>
                  <div className="space-y-2.5">
                    <Meter name="Today" spent={row.day} budget={row.day_budget} />
                    <Meter name="This week" spent={row.week} budget={row.week_budget} />
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </Section>
      </div>

      <Section icon={Bot} title="Agents" note="health from each tool's latest run">
        <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-5">
          {agents.length === 0 && <p className="text-xs text-zinc-500">No agent data yet.</p>}
          {agents.map((agent) => (
            <div key={agent.tool} className="rounded-lg border border-zinc-800 bg-zinc-950/40 p-3">
              <div className="flex items-center gap-2">
                <span className="text-sm font-medium capitalize text-zinc-100">{agent.tool}</span>
                <span className={`ml-auto rounded-full px-2 py-0.5 text-[11px] ${STATUS_STYLE[agent.status] ?? STATUS_STYLE.idle}`}>
                  {agent.label}
                </span>
              </div>
              <p className="mt-1 text-xs text-zinc-300">
                {held[agent.tool] ? `${held[agent.tool]} running now` : "Nothing running"}
              </p>
              <p className="text-xs text-zinc-500">
                {agent.detail && `${agent.detail} · `}
                last run {ago(agent.at, now)}
              </p>
            </div>
          ))}
        </div>
      </Section>

      <Section icon={ListChecks} title="Workflows" note={`${workflows.length} assignments · two run at a time`}>
        <div className="grid gap-3 lg:grid-cols-2">
          {column("Running", groups.running, "bg-teal-400")}
          {column("Queued", groups.queued, "bg-zinc-400")}
          {column("Blocked", groups.blocked, "bg-amber-400", true)}
          {column("Recently completed", groups.completed, "bg-emerald-400")}
        </div>
      </Section>

      <Section icon={ScrollText} title="Recent events" note="newest first, from every session">
        {events.length === 0 ? (
          <p className="text-xs text-zinc-500">No events yet.</p>
        ) : (
          <ul>
            {events.map((event) => (
              <li key={event.id} className="flex flex-wrap items-baseline gap-x-3 border-t border-zinc-800 py-1.5 first:border-t-0">
                <span className="w-16 shrink-0 text-xs tabular-nums text-zinc-500">{ago(event.created_at, now)}</span>
                <span className="rounded bg-zinc-800 px-1.5 text-[11px] text-zinc-300">{event.kind}</span>
                <span className="min-w-0 flex-1 truncate text-sm text-zinc-200">{event.title}</span>
                {event.job_id && (
                  <button type="button" className="max-w-[16rem] truncate text-xs text-teal-300 hover:underline" onClick={() => onOpenDossier(event.job_id!)}>
                    {jobTitle.get(event.job_id) ?? "Open dossier"}
                  </button>
                )}
                <span className="w-full truncate text-xs text-zinc-500 sm:w-auto sm:max-w-[14rem]">{event.session}</span>
              </li>
            ))}
          </ul>
        )}
      </Section>
      <p className="flex items-center gap-1.5 pb-2 text-[11px] text-zinc-500">
        <ActivityIcon className="h-3 w-3" aria-hidden /> Auto refresh pauses while this browser tab is hidden and catches up when you return.
      </p>
    </div>
  );
}
