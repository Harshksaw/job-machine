import { useEffect, useState } from "react";
import { listWorkflows, startWorkflow, type Workflow } from "../api";

export default function Workflows({ onOpenDossier }: { onOpenDossier: (id: string) => void }) {
  const [runs, setRuns] = useState<Workflow[]>([]);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    const poll = async () => {
      try {
        const rows = await listWorkflows();
        if (active) { setRuns(rows); setError(""); }
      } catch {
        if (active) setError("Could not refresh workflow status.");
      }
    };
    void poll();
    const timer = setInterval(() => void poll(), 5000);
    return () => { active = false; clearInterval(timer); };
  }, []);
  async function retry(row: Workflow) {
    try {
      await startWorkflow(row.job_id, row.goal, row.id);
      setRuns(await listWorkflows());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Retry failed.");
    }
  }
  return <section className="jm-panel space-y-3 p-4">
    <h2 className="text-sm font-semibold">Workflows</h2>
    {error && <p role="alert">{error}</p>}
    {!runs.length && <p className="text-xs text-zinc-400">Start an automatic pipeline from a dossier or assign research from Claude.</p>}
    {runs.map(row => <article key={row.id} className="space-y-1 border-t border-zinc-800 pt-2 text-sm">
      <button className="text-teal-300" onClick={() => onOpenDossier(row.job_id)}>{row.company} · {row.role}</button>
      <p>{row.status} · {row.stage} {row.tool && `· ${row.tool}`}</p>
      <p className="text-xs text-zinc-400">{row.detail}</p>
      {(row.quiet_minutes ?? 0) >= 5 && <p className="text-xs text-amber-700">No new log output for {row.quiet_minutes} minutes.</p>}
      <details className="text-xs"><summary>Run history</summary>
        {row.events.map((event, i) => <p key={i}>{new Date(event.at).toLocaleTimeString()} · {event.stage} {event.tool} · {event.detail}</p>)}
        {row.log && <p>logs/agents/{row.log}</p>}
      </details>
      {row.status === "blocked" && <button className="jm-btn-secondary" onClick={() => void retry(row)}>Retry this stage</button>}
    </article>)}
  </section>;
}
