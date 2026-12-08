import { useCallback, useEffect, useState } from "react";
import Workflows from "./Workflows";
import { Bot } from "lucide-react";
import {
  dismissResearch,
  listResearch,
  promoteResearch,
  type ResearchItem,
  getAgentOptions,
  listAgentRuns,
  startAgent,
  type AgentOptions,
  type AgentRun,
} from "../api";

interface Props {
  onJobsChanged: () => void;
  onOpenDossier: (jobId: string) => void;
}

export default function Search({ onJobsChanged, onOpenDossier }: Props) {
  const [options, setOptions] = useState<AgentOptions | null>(null);
  const [runs, setRuns] = useState<AgentRun[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [research, setResearch] = useState<ResearchItem[]>([]);
  const loadResearch = useCallback(() => listResearch().then(setResearch).catch(() => {}), []);

  const refresh = useCallback(async () => {
    try {
      const [o, r] = await Promise.all([getAgentOptions(), listAgentRuns()]);
      setOptions(o);
      setRuns(r);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Failed to load.");
    }
  }, []);

  useEffect(() => {
    void loadResearch();
  }, [loadResearch]);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => {
      if (document.visibilityState !== "visible") return;
      void listAgentRuns().then(setRuns).catch(() => {});
    }, 60_000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const agent = async (tool: string, task: string) => {
    setBusy(`${tool}:${task}`);
    setMessage(null);
    try {
      const started = await startAgent(tool, task);
      setMessage(`Started ${tool} (pid ${started.pid}). Log: logs/agents/${started.log}`);
      setRuns(await listAgentRuns());
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Failed to start the agent.");
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="h-full space-y-4 overflow-y-auto">
      <Workflows onOpenDossier={onOpenDossier} />
      <section className="jm-panel space-y-3 p-4">
        <h2 className="flex items-center gap-2 text-sm font-semibold text-zinc-100">
          <Bot className="h-4 w-4 text-teal-300" aria-hidden /> Agents
        </h2>
        <p className="text-xs text-zinc-400">
          Starts a fixed task in the background. Agents never submit applications or send outreach from here.
        </p>
        <div className="flex flex-wrap gap-2">
          {options?.tasks.flatMap((task) =>
            options.tools.map((tool) => (
              <button
                key={`${tool}:${task.id}`}
                type="button"
                disabled={busy !== null}
                onClick={() => void agent(tool, task.id)}
                className="jm-btn-secondary h-9 px-3 text-sm disabled:opacity-50"
                title={task.superseded_by ? `Superseded by ${task.superseded_by}` : undefined}
              >
                {task.label} · {tool}
                {task.superseded_by && <span className="ml-1 text-xs text-amber-300">(superseded)</span>}
              </button>
            ))
          )}
        </div>
        {options?.tasks.some((task) => task.superseded_by) && (
          <p className="text-xs text-amber-300">
            Tasks marked superseded are now done by the pipeline (Pipeline tab). They still work and stay until the
            pipeline has run cleanly for a week.
          </p>
        )}
        {runs.length > 0 && (
          <div className="space-y-2">
            {runs.map((run) => (
              <details key={run.log} className="rounded-lg border border-zinc-800 bg-zinc-950 p-2 text-xs">
                <summary className="cursor-pointer text-zinc-300">
                  {run.started} · {run.tool} · {run.task}
                </summary>
                <pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap text-zinc-400">
                  {run.tail || "(no output yet)"}
                </pre>
              </details>
            ))}
          </div>
        )}
      </section>

      <section className="jm-panel space-y-2 p-4">
        <h2 className="text-sm font-semibold text-zinc-100">Research ({research.length} new)</h2>
        <p className="text-xs text-zinc-400">
          Staged finds from research presets and agent portal sweeps. Promote makes a discovered dossier; amber means the
          employer may not hire from Canada.
        </p>
        <ul className="divide-y divide-zinc-800">
          {research.map((item) => (
            <li key={item.id} className="flex flex-wrap items-center gap-2 py-2 text-sm">
              <a href={item.url} target="_blank" rel="noreferrer" className="font-medium text-zinc-100 hover:underline">
                {item.company} · {item.role}
              </a>
              <span title={item.remote_scope} className={item.open_to_canada ? "text-xs text-teal-300" : "text-xs text-amber-300"}>
                {item.hiring_label || item.remote_scope || "Hiring location unconfirmed"}
              </span>
              <span className="text-xs text-zinc-500">
                {item.preset} {item.posted} {item.salary}
              </span>
              {item.tracked_dossier && <span className="text-xs text-zinc-500">already tracked</span>}
              <span className="ml-auto flex gap-2">
                <button
                  type="button"
                  className="jm-btn-secondary h-7 px-2 text-xs"
                  onClick={() => void promoteResearch(item.id).then(() => { void loadResearch(); onJobsChanged(); })}
                >
                  Promote
                </button>
                <button
                  type="button"
                  className="jm-btn-ghost h-7 px-2 text-xs"
                  onClick={() => void dismissResearch(item.id).then(() => void loadResearch())}
                >
                  Dismiss
                </button>
              </span>
            </li>
          ))}
        </ul>
      </section>

      {message && <p className="text-sm text-amber-300">{message}</p>}
    </div>
  );
}
