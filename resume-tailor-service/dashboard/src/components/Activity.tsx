import { useCallback, useEffect, useMemo, useState } from "react";
import { Activity as ActivityIcon, Bot, ListChecks, RefreshCw, ScrollText } from "lucide-react";
import {
  getSystemStats,
  listPipelineAdapters,
  listSessionEvents,
  listSessions,
  listWorkflows,
  saveClaudeUsage,
  startWorkflow,
  type SessionEventRow,
  type SessionSummaryRow,
  type SystemStats,
  type ToolLimit,
  type ToolWindow,
  type Workflow,
} from "../api";
import { ago, groupWorkflows, runningByTool } from "../lib/activity";
import LiveBoard from "./LiveBoard";

const POLL_MS = 5_000;
const AUTO_KEY = "jm-activity-auto";

type Agent = NonNullable<NonNullable<SystemStats["ai_usage"]>["agents"]>[number];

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

function formatReset(win?: ToolWindow | null): string {
  if (!win) return "";
  if (win.resets_text) return `resets ${win.resets_text}`;
  if (!win.resets_at) return "";
  const date = new Date(win.resets_at);
  if (Number.isNaN(date.getTime())) return "";
  return `resets ${date.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}`;
}

function QuotaBar({ label, win }: { label: string; win: ToolWindow }) {
  const pct = Math.max(0, Math.min(100, win.used_pct ?? 0));
  const tone = pct >= 90 ? "bg-rose-500" : pct >= 75 ? "bg-amber-400" : "bg-teal-400";
  const reset = formatReset(win);
  return (
    <div>
      <div className="flex items-baseline justify-between text-xs">
        <span className="text-zinc-300">{label}</span>
        <span className="tabular-nums text-zinc-100">{Math.round(pct)}% used</span>
      </div>
      <div
        className="mt-1 h-1.5 overflow-hidden rounded-full bg-zinc-800"
        role="progressbar"
        aria-label={`${label} usage`}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(pct)}
      >
        <div className={`h-full rounded-full ${tone}`} style={{ width: `${Math.max(pct, pct > 0 ? 3 : 0)}%` }} />
      </div>
      {reset && <p className="mt-0.5 text-[11px] text-zinc-400">{reset}</p>}
    </div>
  );
}

function Section({
  icon: Icon,
  title,
  note,
  action,
  children,
}: {
  icon: typeof Bot;
  title: string;
  note?: string;
  action?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <section className="jm-panel p-4" aria-label={title}>
      <h2 className="jm-section-title">
        <Icon className="h-4 w-4 text-teal-300" aria-hidden />
        {title}
        {note && <span className="ml-auto text-xs font-normal text-zinc-400">{note}</span>}
        {action && <span className={note ? "ml-2" : "ml-auto"}>{action}</span>}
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
  const [limits, setLimits] = useState<{ codex?: ToolLimit | null; claude?: ToolLimit | null }>({});
  const [adapterNames, setAdapterNames] = useState<string[]>([]);
  const [sessions, setSessions] = useState<SessionSummaryRow[]>([]);
  const [sessionFilter, setSessionFilter] = useState<string>("");
  const [events, setEvents] = useState<SessionEventRow[]>([]);
  const [updatedAt, setUpdatedAt] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const [loading, setLoading] = useState(false);
  const [auto, setAuto] = useState(readAuto);
  const [now, setNow] = useState(() => Date.now());
  const [pastingClaude, setPastingClaude] = useState(false);
  const [claudeText, setClaudeText] = useState("");
  const [claudeError, setClaudeError] = useState("");
  const [savingClaude, setSavingClaude] = useState(false);
  const [refreshingLimits, setRefreshingLimits] = useState(false);

  const load = useCallback(async (forceStats = false) => {
    setLoading(true);
    const [wf, stats, ev, adapters, sess] = await Promise.allSettled([
      listWorkflows(),
      getSystemStats(forceStats),
      listSessionEvents(30, sessionFilter || undefined),
      listPipelineAdapters(),
      listSessions(),
    ]);
    if (wf.status === "fulfilled") setWorkflows(wf.value);
    if (stats.status === "fulfilled") {
      setAgents(stats.value.ai_usage?.agents ?? []);
      setLimits(stats.value.ai_usage?.limits ?? {});
    }
    if (ev.status === "fulfilled") setEvents(ev.value);
    if (adapters.status === "fulfilled") setAdapterNames(adapters.value.map((a) => a.name));
    if (sess.status === "fulfilled") setSessions(sess.value);
    setFailed([wf, stats, ev].some((result) => result.status === "rejected"));
    if ([wf, stats, ev].some((result) => result.status === "fulfilled")) setUpdatedAt(new Date().toISOString());
    setLoading(false);
  }, [sessionFilter]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!auto) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void load();
    }, POLL_MS);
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

  async function refreshLimits() {
    setRefreshingLimits(true);
    try {
      const stats = await getSystemStats(true);
      setAgents(stats.ai_usage?.agents ?? []);
      setLimits(stats.ai_usage?.limits ?? {});
      setUpdatedAt(new Date().toISOString());
    } finally {
      setRefreshingLimits(false);
    }
  }

  async function submitClaudeUsage(event: React.FormEvent) {
    event.preventDefault();
    if (!claudeText.trim()) return;
    setSavingClaude(true);
    setClaudeError("");
    try {
      const saved = await saveClaudeUsage(claudeText);
      setLimits((current) => ({ ...current, claude: saved }));
      setClaudeText("");
      setPastingClaude(false);
    } catch (err) {
      setClaudeError(err instanceof Error ? err.message : "Could not parse /usage output.");
    } finally {
      setSavingClaude(false);
    }
  }

  const groups = useMemo(() => groupWorkflows(workflows), [workflows]);
  const held = useMemo(() => runningByTool(workflows), [workflows]);
  const jobTitle = useMemo(() => new Map(workflows.map((row) => [row.job_id, `${row.company} · ${row.role}`])), [workflows]);

  const renderRow = (row: Workflow, showRetry = false) => (
    <li key={row.id} className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 border-t border-zinc-800 py-2 first:border-t-0">
      <button type="button" className="text-left text-sm font-medium text-teal-300 hover:underline" onClick={() => onOpenDossier(row.job_id)}>
        {row.company} · {row.role}
      </button>
      <span className="text-xs text-zinc-300">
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
      {row.detail && <p className="jm-secondary w-full truncate text-xs text-zinc-400">{row.detail}</p>}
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
        <p className="py-2 text-xs text-zinc-400">None</p>
      ) : (
        <ul>{rows.map((row) => renderRow(row, showRetry))}</ul>
      )}
    </div>
  );

  return (
    <div className="h-full space-y-3 overflow-y-auto pr-1">
      <div className="jm-panel flex flex-wrap items-center gap-3 px-4 py-2.5" role="status" aria-live="polite">
        <span className={`h-2 w-2 rounded-full ${failed ? "bg-amber-400" : auto ? "animate-pulse bg-emerald-400" : "bg-zinc-500"}`} aria-hidden />
        <span className="text-sm font-medium text-zinc-100">
          {failed ? "Some data could not refresh" : auto ? "Live" : "Paused"}
        </span>
        <span className="text-xs text-zinc-400">Updated {ago(updatedAt, now)}</span>
        <div className="ml-auto flex items-center gap-2">
          <button type="button" className="jm-btn-ghost h-8 px-2 text-xs" onClick={toggleAuto} aria-pressed={auto}>
            Auto refresh every {POLL_MS / 1000}s: {auto ? "on" : "off"}
          </button>
          <button type="button" className="jm-btn-secondary h-8 px-3 text-xs" onClick={() => void load(true)}>
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} aria-hidden />
            Refresh now
          </button>
        </div>
      </div>

      <LiveBoard adapters={adapterNames} onOpenRun={() => onOpenPipeline?.()} />

      <Section
        icon={Bot}
        title="Agents and limits"
        note="auto-refreshes every 5s"
        action={
          <button
            type="button"
            onClick={() => void refreshLimits()}
            disabled={refreshingLimits}
            className="jm-btn-secondary h-7 px-2.5 text-xs font-normal"
          >
            <RefreshCw className={`h-3 w-3 ${refreshingLimits ? "animate-spin" : ""}`} aria-hidden />
            Refresh limits
          </button>
        }
      >
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
          {agents.length === 0 && <p className="text-xs text-zinc-400">No agent data yet.</p>}
          {agents.map((agent) => {
            const quota = agent.tool === "codex" ? limits.codex : agent.tool === "claude" ? limits.claude : null;
            return (
              <div key={agent.tool} className="flex flex-col gap-2 rounded-lg border border-zinc-800 bg-zinc-950/40 p-3">
                <div className="flex items-center gap-2">
                  <span className="text-sm font-semibold capitalize text-zinc-50">{agent.tool}</span>
                  <span className={`ml-auto rounded-full px-2 py-0.5 text-[11px] font-medium ${STATUS_STYLE[agent.status] ?? STATUS_STYLE.idle}`}>
                    {agent.label}
                  </span>
                </div>
                <p className="text-xs text-zinc-200">
                  {held[agent.tool] ? `${held[agent.tool]} running now` : "Nothing running"}
                </p>
                <p className="text-xs text-zinc-400">
                  {agent.detail ? `${agent.detail} · ` : ""}
                  {agent.at ? `last run ${ago(agent.at, now)}` : "never run"}
                </p>

                {quota && (quota.five_hour || quota.weekly) && (
                  <div className="mt-1 space-y-2 border-t border-zinc-800 pt-2">
                    {quota.five_hour && <QuotaBar label="5-hour window" win={quota.five_hour} />}
                    {quota.weekly && <QuotaBar label="Weekly window" win={quota.weekly} />}
                    {quota.updated_at && (
                      <p className="text-[11px] text-zinc-400">
                        Reading {ago(quota.updated_at, now)}
                        {quota.plan ? ` · ${quota.plan}` : ""}
                      </p>
                    )}
                  </div>
                )}

                {agent.tool === "claude" && (
                  <div className="mt-auto pt-1">
                    {!pastingClaude ? (
                      <button
                        type="button"
                        onClick={() => setPastingClaude(true)}
                        className="text-xs font-medium text-teal-300 hover:underline"
                      >
                        {quota ? "Update /usage" : "Paste /usage limits"}
                      </button>
                    ) : (
                      <form onSubmit={(e) => void submitClaudeUsage(e)} className="space-y-1.5 border-t border-zinc-800 pt-2">
                        <label htmlFor="claude-usage-paste" className="visually-hidden">
                          Paste Claude /usage output
                        </label>
                        <textarea
                          id="claude-usage-paste"
                          rows={3}
                          value={claudeText}
                          onChange={(e) => setClaudeText(e.target.value)}
                          placeholder="Paste output from /usage in Claude Code..."
                          className="jm-input text-xs"
                        />
                        {claudeError && <p className="text-xs text-rose-300">{claudeError}</p>}
                        <div className="flex gap-1.5">
                          <button type="submit" disabled={savingClaude} className="jm-btn-primary h-7 px-2.5 text-xs">
                            {savingClaude ? "Saving..." : "Save"}
                          </button>
                          <button
                            type="button"
                            onClick={() => { setPastingClaude(false); setClaudeError(""); }}
                            className="jm-btn-ghost h-7 px-2 text-xs"
                          >
                            Cancel
                          </button>
                        </div>
                      </form>
                    )}
                  </div>
                )}
              </div>
            );
          })}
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

      <div className="jm-secondary">
        <Section icon={ScrollText} title="Recent events" note={sessionFilter ? `filtered to ${sessionFilter}` : "newest first, from every session"}>
          {sessions.length > 0 && (
            <div className="mb-3 flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                onClick={() => setSessionFilter("")}
                aria-pressed={sessionFilter === ""}
                className="jm-tab h-7 px-2 text-xs"
              >
                All sessions ({sessions.length})
              </button>
              {sessions.slice(0, 8).map((s) => (
                <button
                  key={s.session}
                  type="button"
                  onClick={() => setSessionFilter((cur) => (cur === s.session ? "" : s.session))}
                  aria-pressed={sessionFilter === s.session}
                  className="jm-tab h-7 px-2 text-xs"
                  title={`Last activity ${ago(s.last_event_at, now)}`}
                >
                  {s.session} ({s.event_count})
                </button>
              ))}
            </div>
          )}
          {events.length === 0 ? (
            <p className="text-xs text-zinc-400">No events yet.</p>
          ) : (
            <ul>
              {events.map((event) => (
                <li key={event.id} className="flex flex-wrap items-baseline gap-x-3 border-t border-zinc-800 py-1.5 first:border-t-0">
                  <span className="w-16 shrink-0 text-xs tabular-nums text-zinc-400">{ago(event.created_at, now)}</span>
                  <span className="rounded bg-zinc-800 px-1.5 text-[11px] text-zinc-200">{event.kind}</span>
                  <span className="min-w-0 flex-1 truncate text-sm text-zinc-100">{event.title}</span>
                  {event.job_id && (
                    <button type="button" className="max-w-[16rem] truncate text-xs text-teal-300 hover:underline" onClick={() => onOpenDossier(event.job_id!)}>
                      {jobTitle.get(event.job_id) ?? "Open dossier"}
                    </button>
                  )}
                  <span className="w-full truncate text-xs text-zinc-400 sm:w-auto sm:max-w-[14rem]">{event.session}</span>
                </li>
              ))}
            </ul>
          )}
        </Section>
      </div>

      <p className="jm-secondary flex items-center gap-1.5 pb-2 text-[11px] text-zinc-400">
        <ActivityIcon className="h-3 w-3" aria-hidden /> Auto refresh pauses while this browser tab is hidden and catches up when you return.
      </p>
    </div>
  );
}
