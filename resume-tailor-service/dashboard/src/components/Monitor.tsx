import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  Cpu,
  Gauge,
  Laptop,
  Mail,
  Pause,
  Play,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  Zap,
} from "lucide-react";
import type { MonitorAlert, MonitorQuotaRow, MonitorSnapshot } from "../types";
import { enqueuePipelineRuns, getMonitorSnapshot, runWatcherCycle } from "../api";

interface MonitorProps {
  onOpenDossier: (jobId: string) => void;
  onOpenPipeline: () => void;
}

function fmtAge(seconds: number | null | undefined): string {
  if (seconds == null) return "never";
  const sec = Math.max(0, Math.floor(seconds));
  if (sec < 60) return `${sec}s`;
  if (sec < 3600) return `${Math.floor(sec / 60)}m`;
  if (sec < 86400) return `${Math.floor(sec / 3600)}h ${Math.floor((sec % 3600) / 60)}m`;
  return `${Math.floor(sec / 86400)}d`;
}

function alertStyle(severity: MonitorAlert["severity"]): string {
  if (severity === "critical") return "border-rose-700/80 bg-rose-950/50 text-rose-100";
  if (severity === "warn") return "border-amber-700/80 bg-amber-950/40 text-amber-100";
  return "border-sky-700/70 bg-sky-950/35 text-sky-100";
}

function taskBadge(status: string | null): string {
  if (status === "completed") return "border-emerald-700/70 bg-emerald-950/50 text-emerald-200";
  if (status === "running" || status === "queued") return "border-teal-700/70 bg-teal-950/50 text-teal-200";
  if (status === "failed") return "border-rose-700/70 bg-rose-950/50 text-rose-200";
  return "border-zinc-700 bg-zinc-900 text-zinc-400";
}

function barColor(pct: number): string {
  if (pct >= 50) return "bg-emerald-500";
  if (pct >= 20) return "bg-amber-400";
  return "bg-rose-500";
}

export default function Monitor({ onOpenDossier, onOpenPipeline }: MonitorProps) {
  const [snap, setSnap] = useState<MonitorSnapshot | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [loading, setLoading] = useState(false);
  const [actionNote, setActionNote] = useState<string | null>(null);
  const [busyAction, setBusyAction] = useState<"watcher" | "mail" | null>(null);
  const [lastFetchedAt, setLastFetchedAt] = useState<number | null>(null);
  const [tick, setTick] = useState(0);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const next = await getMonitorSnapshot();
      setSnap(next);
      setError(null);
      setLastFetchedAt(Date.now());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load monitor.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!autoRefresh) return;
    const poll = window.setInterval(() => {
      if (document.visibilityState === "visible") {
        void load();
      }
    }, 4000);
    return () => window.clearInterval(poll);
  }, [autoRefresh, load]);

  useEffect(() => {
    const t = window.setInterval(() => setTick((n) => n + 1), 1000);
    return () => window.clearInterval(t);
  }, []);

  const handleRunWatcher = useCallback(async () => {
    setBusyAction("watcher");
    setActionNote(null);
    try {
      await runWatcherCycle(false, true);
      setActionNote("Watcher cycle finished.");
      await load();
    } catch (err) {
      setActionNote(err instanceof Error ? err.message : "Watcher cycle failed.");
    } finally {
      setBusyAction(null);
    }
  }, [load]);

  const handleSyncMail = useCallback(async () => {
    setBusyAction("mail");
    setActionNote(null);
    try {
      await enqueuePipelineRuns("mail_sync");
      setActionNote("mail_sync queued at top priority.");
      await load();
    } catch (err) {
      setActionNote(err instanceof Error ? err.message : "Could not queue mail_sync.");
    } finally {
      setBusyAction(null);
    }
  }, [load]);

  const secondsSinceFetch = lastFetchedAt ? Math.max(0, Math.floor((Date.now() - lastFetchedAt) / 1000)) : null;
  void tick;

  const pacing = snap?.watcher.pacing;
  const emailPacing = snap?.email.pacing;
  const mac = snap?.mac;
  const qBy = snap?.live.queued_by_pipeline;
  const quotas = snap?.watcher.quotas ?? {};
  const quotaRows: [string, MonitorQuotaRow][] = Object.entries(quotas).filter(
    ([key, row]) => row.day_used > 0 || row.cooldown_seconds > 0 || key.startsWith("gemini:")
  );
  const planEntries = Object.entries(snap?.watcher.plan_limits ?? {}).filter(([, val]) => val != null);

  return (
    <div className="flex h-full flex-col gap-3 overflow-y-auto pr-1">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-zinc-700/80 bg-surface px-4 py-3">
        <div className="flex items-center gap-2.5">
          <span className="flex h-8 w-8 items-center justify-center rounded-lg border border-teal-700/70 bg-teal-950/60 text-teal-300">
            <Gauge className="h-4 w-4" aria-hidden />
          </span>
          <div>
            <h1 className="text-sm font-semibold text-white">Mission Control</h1>
            <p className="text-xs text-zinc-400">
              {autoRefresh ? "Live 4s poll" : "Paused"}
              {secondsSinceFetch != null ? ` · updated ${secondsSinceFetch}s ago` : ""}
              {actionNote ? ` · ${actionNote}` : ""}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => void handleRunWatcher()}
            disabled={busyAction !== null}
            className="jm-btn h-8 rounded-lg border border-zinc-700 bg-zinc-900 px-3 text-xs text-zinc-200 hover:border-teal-500 hover:text-white disabled:opacity-50"
          >
            <Zap className="h-3.5 w-3.5 text-teal-300" aria-hidden />
            {busyAction === "watcher" ? "Running..." : "Run watcher"}
          </button>
          <button
            type="button"
            onClick={() => void handleSyncMail()}
            disabled={busyAction !== null}
            className="jm-btn h-8 rounded-lg border border-zinc-700 bg-zinc-900 px-3 text-xs text-zinc-200 hover:border-sky-500 hover:text-white disabled:opacity-50"
          >
            <Mail className="h-3.5 w-3.5 text-sky-300" aria-hidden />
            {busyAction === "mail" ? "Queueing..." : "Sync Gmail"}
          </button>
          <button
            type="button"
            onClick={() => setAutoRefresh((v) => !v)}
            className={`jm-btn h-8 rounded-lg border px-2.5 text-xs ${
              autoRefresh
                ? "border-emerald-700/80 bg-emerald-950/50 text-emerald-200"
                : "border-zinc-700 bg-zinc-900 text-zinc-300"
            }`}
          >
            {autoRefresh ? <Pause className="h-3.5 w-3.5" aria-hidden /> : <Play className="h-3.5 w-3.5" aria-hidden />}
            {autoRefresh ? "Live" : "Paused"}
          </button>
          <button
            type="button"
            onClick={() => void load()}
            className="jm-btn h-8 rounded-lg border border-zinc-700 bg-zinc-900 px-2.5 text-xs text-zinc-200 hover:border-zinc-500"
            aria-label="Refresh monitor"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin text-teal-300" : "text-zinc-400"}`} aria-hidden />
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-lg border border-rose-700/80 bg-rose-950/50 px-3 py-2 text-xs text-rose-100">
          {error}
        </div>
      )}

      {/* Vitals Strip */}
      <div className="grid grid-cols-2 gap-2.5 md:grid-cols-3 xl:grid-cols-6">
        <div className="rounded-xl border border-zinc-700/80 bg-surface p-3">
          <div className="flex items-center justify-between text-[11px] font-medium uppercase tracking-wide text-zinc-400">
            <span>Workers</span>
            <Cpu className="h-3.5 w-3.5 text-teal-300" aria-hidden />
          </div>
          <div className="mt-1 text-xl font-bold tabular-nums text-white">
            {snap ? `${snap.worker_pool.workers}/${snap.worker_pool.max_workers}` : "..."}
          </div>
          <div className="mt-0.5 truncate text-[11px] text-zinc-400">
            {pacing ? `pace ${pacing.recommended}/${pacing.configured} · ${pacing.reason}` : "loading pacing"}
          </div>
        </div>

        <div className="rounded-xl border border-zinc-700/80 bg-surface p-3">
          <div className="flex items-center justify-between text-[11px] font-medium uppercase tracking-wide text-zinc-400">
            <span>Queue</span>
            <Clock className="h-3.5 w-3.5 text-sky-300" aria-hidden />
          </div>
          <div className="mt-1 text-xl font-bold tabular-nums text-white">
            {snap ? snap.live.queued_total : "..."}
          </div>
          <div className="mt-0.5 text-[11px] tabular-nums text-zinc-400">
            {qBy ? `T:${qBy.task} P:${qBy.packet} O:${qBy.outreach}` : "loading queue"}
          </div>
        </div>

        <div className="rounded-xl border border-zinc-700/80 bg-surface p-3">
          <div className="flex items-center justify-between text-[11px] font-medium uppercase tracking-wide text-zinc-400">
            <span>Email Today</span>
            <Mail className="h-3.5 w-3.5 text-emerald-300" aria-hidden />
          </div>
          <div className="mt-1 text-xl font-bold tabular-nums text-white">
            {emailPacing ? `${emailPacing.sent_today}/${emailPacing.daily_cap}` : "..."}
          </div>
          <div className="mt-0.5 text-[11px] tabular-nums text-zinc-400">
            {emailPacing
              ? `${emailPacing.wait_seconds > 0 ? `wait ${fmtAge(emailPacing.wait_seconds)}` : "ready"} · drafts ${snap?.email.drafts.draft ?? 0}`
              : "loading email"}
          </div>
        </div>

        <div className="rounded-xl border border-zinc-700/80 bg-surface p-3">
          <div className="flex items-center justify-between text-[11px] font-medium uppercase tracking-wide text-zinc-400">
            <span>Mac Loop</span>
            <Laptop className="h-3.5 w-3.5 text-zinc-300" aria-hidden />
          </div>
          <div className="mt-1 flex items-center gap-1.5 text-lg font-bold tabular-nums text-white">
            <span>{mac?.seen ? `${mac.cpu_pct != null ? Math.round(mac.cpu_pct) : "?"}%` : "off"}</span>
            {mac?.linkedin_breaker === "stopped" && (
              <span className="rounded border border-rose-700 bg-rose-950/70 px-1.5 py-0.5 text-[10px] font-semibold text-rose-200">
                LI STOP
              </span>
            )}
          </div>
          <div className="mt-0.5 truncate text-[11px] text-zinc-400">
            {mac?.seen
              ? `${mac.stale ? "stale " : ""}${fmtAge(mac.age_seconds)} ago · paused ${mac.cpu_guard_paused}`
              : "no heartbeat yet"}
          </div>
        </div>

        <div className="rounded-xl border border-zinc-700/80 bg-surface p-3">
          <div className="flex items-center justify-between text-[11px] font-medium uppercase tracking-wide text-zinc-400">
            <span>Needs Harsh</span>
            <ShieldAlert className="h-3.5 w-3.5 text-amber-300" aria-hidden />
          </div>
          <div className="mt-1 text-xl font-bold tabular-nums text-white">
            {snap ? snap.email.mail_sync.waiting_on_harsh + snap.watcher.stuck_applying_count : "..."}
          </div>
          <div className="mt-0.5 text-[11px] tabular-nums text-zinc-400">
            {snap
              ? `mail ${snap.email.mail_sync.waiting_on_harsh} · stuck ${snap.watcher.stuck_applying_count}`
              : "loading"}
          </div>
        </div>

        <div className="rounded-xl border border-zinc-700/80 bg-surface p-3">
          <div className="flex items-center justify-between text-[11px] font-medium uppercase tracking-wide text-zinc-400">
            <span>Wording</span>
            <Sparkles className="h-3.5 w-3.5 text-purple-300" aria-hidden />
          </div>
          <div className="mt-1 text-xl font-bold tabular-nums text-white">
            {snap ? snap.watcher.wording.active_rules : "..."}
          </div>
          <div className="mt-0.5 text-[11px] tabular-nums text-zinc-400">
            {snap
              ? `edits ${snap.watcher.wording.unsynthesized_edits} · quar ${(snap.reconciler.quarantines ?? snap.reconciler.quarantined)?.length ?? 0}`
              : "loading"}
          </div>
        </div>
      </div>

      {/* Main grid */}
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
        {/* Alerts */}
        <section className="rounded-xl border border-zinc-700/80 bg-surface p-3.5">
          <div className="mb-2.5 flex items-center justify-between">
            <h2 className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-zinc-200">
              <AlertTriangle className="h-3.5 w-3.5 text-amber-300" aria-hidden />
              Alerts ({snap?.alerts.length ?? 0})
            </h2>
            {snap && (
              <div className="flex items-center gap-1.5 text-[11px] tabular-nums">
                <span className="text-rose-300">C:{snap.alert_counts.critical}</span>
                <span className="text-amber-300">W:{snap.alert_counts.warn}</span>
                <span className="text-sky-300">I:{snap.alert_counts.info}</span>
              </div>
            )}
          </div>
          <div className="flex flex-col gap-1.5">
            {!snap || snap.alerts.length === 0 ? (
              <div className="flex items-center gap-2 rounded-lg border border-emerald-800/60 bg-emerald-950/30 px-3 py-2 text-xs text-emerald-200">
                <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden />
                All clear. No active alerts.
              </div>
            ) : (
              snap.alerts.map((alert, idx) => (
                <div
                  key={`${alert.code}-${idx}`}
                  className={`flex items-start justify-between gap-2 rounded-lg border px-3 py-2 text-xs ${alertStyle(alert.severity)}`}
                >
                  <div className="min-w-0">
                    <div className="font-semibold">{alert.title}</div>
                    <div className="mt-0.5 text-[11px] opacity-85">{alert.detail}</div>
                  </div>
                  {alert.job_id && (
                    <button
                      type="button"
                      onClick={() => onOpenDossier(alert.job_id!)}
                      className="shrink-0 rounded border border-white/20 bg-black/20 px-2 py-0.5 text-[11px] font-medium hover:bg-black/40"
                    >
                      Open
                    </button>
                  )}
                </div>
              ))
            )}
          </div>
        </section>

        {/* Live Running Steps */}
        <section className="rounded-xl border border-zinc-700/80 bg-surface p-3.5">
          <div className="mb-2.5 flex items-center justify-between">
            <h2 className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-zinc-200">
              <Cpu className="h-3.5 w-3.5 text-teal-300" aria-hidden />
              Live Steps ({snap?.live.running.length ?? 0})
            </h2>
            <button
              type="button"
              onClick={onOpenPipeline}
              className="text-[11px] font-medium text-teal-300 hover:text-teal-200"
            >
              Open Pipeline
            </button>
          </div>
          {!snap || snap.live.running.length === 0 ? (
            <div className="rounded-lg border border-zinc-800 bg-zinc-950/50 px-3 py-6 text-center text-xs text-zinc-400">
              Workers are idle right now.
            </div>
          ) : (
            <div className="flex flex-col gap-1.5">
              {snap.live.running.map((step) => (
                <div
                  key={`${step.run_id}-${step.step}`}
                  className="flex items-center justify-between gap-2 rounded-lg border border-zinc-800 bg-zinc-950/60 px-3 py-2 text-xs"
                >
                  <div className="min-w-0">
                    <div className="truncate font-medium text-white">
                      {step.company || step.role || step.job_id}
                      {step.company && step.role ? ` · ${step.role}` : ""}
                    </div>
                    <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[11px] text-zinc-400">
                      <span className="rounded border border-zinc-700 bg-zinc-900 px-1.5 py-0.5 text-zinc-200">
                        {step.pipeline}.{step.step}
                      </span>
                      <span className="rounded border border-teal-800/70 bg-teal-950/40 px-1.5 py-0.5 text-teal-200">
                        {step.adapter || "pending"}
                      </span>
                    </div>
                  </div>
                  <div className="shrink-0 text-right tabular-nums text-[11px] text-zinc-300">
                    {fmtAge(step.elapsed_seconds)}
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>

        {/* Scheduled Tasks & Email Health */}
        <section className="rounded-xl border border-zinc-700/80 bg-surface p-3.5">
          <h2 className="mb-2.5 flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-zinc-200">
            <Clock className="h-3.5 w-3.5 text-sky-300" aria-hidden />
            Scheduled Tasks & Mail Sync
          </h2>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-zinc-800 text-[11px] text-zinc-400">
                  <th className="pb-1.5 font-medium">Task</th>
                  <th className="pb-1.5 font-medium">Schedule</th>
                  <th className="pb-1.5 font-medium">Status</th>
                  <th className="pb-1.5 text-right font-medium">Last Run</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-800/70">
                {(snap?.tasks ?? []).map((task) => (
                  <tr key={task.name}>
                    <td className="py-1.5 font-medium text-zinc-100">{task.name}</td>
                    <td className="py-1.5 tabular-nums text-zinc-400">
                      {task.enabled && task.every_minutes ? `every ${task.every_minutes}m` : "off"}
                    </td>
                    <td className="py-1.5">
                      <span className={`inline-block rounded border px-1.5 py-0.5 text-[11px] ${taskBadge(task.last_status)}`}>
                        {task.last_status ?? "never"}
                      </span>
                    </td>
                    <td className="py-1.5 text-right tabular-nums text-zinc-400">{fmtAge(task.age_seconds)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {snap && snap.email.mail_sync.recent_needs_harsh.length > 0 && (
            <div className="mt-3 border-t border-zinc-800 pt-2.5">
              <div className="mb-1.5 text-[11px] font-medium uppercase tracking-wide text-amber-300">
                Recent mail needing review
              </div>
              <div className="flex flex-col gap-1">
                {snap.email.mail_sync.recent_needs_harsh.map((ev) => (
                  <div key={ev.id} className="flex items-center justify-between gap-2 text-[11px] text-zinc-300">
                    <span className="truncate">
                      <strong className="text-white">{ev.company || "Mail"}</strong>: {ev.subject || ev.outcome}
                    </span>
                    {ev.job_id && (
                      <button
                        type="button"
                        onClick={() => onOpenDossier(ev.job_id)}
                        className="shrink-0 text-teal-300 hover:underline"
                      >
                        Open
                      </button>
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}
        </section>

        {/* Quotas & Plan Headroom */}
        <section className="rounded-xl border border-zinc-700/80 bg-surface p-3.5">
          <h2 className="mb-2.5 flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-zinc-200">
            <Zap className="h-3.5 w-3.5 text-emerald-300" aria-hidden />
            Quotas & Plan Headroom
          </h2>
          <div className="flex flex-col gap-2.5">
            {planEntries.map(([family, info]) => {
              if (!info) return null;
              const pct = Math.max(0, Math.min(100, info.remaining_pct));
              return (
                <div key={family}>
                  <div className="flex items-center justify-between text-[11px]">
                    <span className="font-medium text-zinc-200">
                      plan:{family}
                      {info.harvest_boost && (
                        <span className="ml-1.5 rounded bg-emerald-950 px-1 py-0.5 text-[10px] text-emerald-300">
                          harvest
                        </span>
                      )}
                    </span>
                    <span className="tabular-nums text-zinc-400">{pct.toFixed(1)}% left</span>
                  </div>
                  <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-zinc-800">
                    <div className={`h-full ${barColor(pct)}`} style={{ width: `${pct}%` }} />
                  </div>
                </div>
              );
            })}

            {quotaRows.map(([key, q]) => {
              const pct = Math.max(0, Math.min(100, q.headroom_pct ?? 100));
              const toks = (q.day_tokens_in ?? 0) + (q.day_tokens_out ?? 0);
              return (
                <div key={key}>
                  <div className="flex items-center justify-between gap-2 text-[11px]">
                    <span className="truncate font-medium text-zinc-200">{key}</span>
                    <span className="shrink-0 tabular-nums text-zinc-400">
                      {q.cooldown_seconds > 0
                        ? `cooling ${fmtAge(q.cooldown_seconds)}`
                        : `${q.day_used}${q.day_limit ? `/${q.day_limit}` : ""}${toks >= 1000 ? ` · ${Math.floor(toks / 1000)}k tok` : ""}`}
                    </span>
                  </div>
                  <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-zinc-800">
                    <div
                      className={`h-full ${q.cooldown_seconds > 0 ? "bg-rose-500" : barColor(pct)}`}
                      style={{ width: `${q.cooldown_seconds > 0 ? 100 : pct}%` }}
                    />
                  </div>
                </div>
              );
            })}

            {planEntries.length === 0 && quotaRows.length === 0 && (
              <div className="text-xs text-zinc-400">No active quota usage reported yet.</div>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
