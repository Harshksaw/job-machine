import { useCallback, useEffect, useState } from "react";
import { CalendarClock, Play, RefreshCw, Save } from "lucide-react";
import {
  PipelineError,
  listProfileRuns,
  listRunProfiles,
  planRunProfile,
  saveRunProfile,
  startRunProfile,
  type ProfileRun,
  type RunProfileDoc,
} from "../api";

const HEADING = "flex items-center gap-2 border-b border-zinc-600 pb-2 text-sm font-semibold text-zinc-100";

const TEMPLATE = {
  name: "new-profile",
  description: "",
  enabled: true,
  dry_run: true,
  schedule: { days: ["tue"], at: "10:00", tz: "America/Vancouver" },
  sources: ["existing"],
  select: { tiers: ["A"], min_fit: { A: 8 }, exclude_sources: ["yc"], company_size: "prefer_small" },
  order: ["tier", "hiring_location", "company_size", "fit_desc"],
  stages: [{ stage: "apply_fill", max_items: 6 }],
  stop_when: { consecutive_failures: 2 },
};

// The editor shows the recipe only; the service owns version and updated_at.
function editable(profile: RunProfileDoc): string {
  const { version: _v, updated_at: _u, ...rest } = profile as Record<string, unknown>;
  return JSON.stringify(rest, null, 2);
}

function when(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime())
    ? iso
    : date.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

export default function RunProfiles() {
  const [profiles, setProfiles] = useState<RunProfileDoc[]>([]);
  const [selected, setSelected] = useState("");
  const [text, setText] = useState(JSON.stringify(TEMPLATE, null, 2));
  const [result, setResult] = useState<ProfileRun | null>(null);
  const [runs, setRuns] = useState<ProfileRun[]>([]);
  const [reviewed, setReviewed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [list, recent] = await Promise.all([listRunProfiles(), listProfileRuns()]);
      setProfiles(list);
      setRuns(recent);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Failed to load run profiles.");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const pick = (name: string) => {
    const profile = profiles.find((p) => p.name === name);
    setSelected(name);
    setText(profile ? editable(profile) : JSON.stringify(TEMPLATE, null, 2));
    setResult(null);
    setReviewed(false);
    setMessage(null);
  };

  const act = async (work: () => Promise<void>) => {
    setBusy(true);
    setMessage(null);
    try {
      await work();
    } catch (error) {
      setMessage(error instanceof PipelineError ? error.lines.join("; ") : error instanceof Error ? error.message : "Failed.");
    } finally {
      setBusy(false);
    }
  };

  const save = () =>
    act(async () => {
      const saved = await saveRunProfile(JSON.parse(text) as RunProfileDoc);
      setSelected(saved.name);
      setMessage(`Saved ${saved.name} version ${saved.version}.`);
      await load();
    });

  const plan = () =>
    act(async () => {
      setResult(await planRunProfile(selected));
      setReviewed(false);
      await load();
    });

  const run = () =>
    act(async () => {
      setResult(await startRunProfile(selected, false));
      setReviewed(false);
      await load();
    });

  return (
    <section className="jm-panel space-y-3 p-4" aria-label="Run profiles">
      <div className="flex items-center justify-between">
        <h2 className={`${HEADING} flex-1`}>
          <CalendarClock className="h-4 w-4" aria-hidden /> Run profiles
        </h2>
        <button type="button" className="jm-tab h-8 px-2.5 text-xs" onClick={() => void load()} aria-label="Reload profiles">
          <RefreshCw className="h-3.5 w-3.5" aria-hidden />
        </button>
      </div>
      <p className="text-xs text-zinc-400">
        A profile is the saved recipe for one kind of day: which dossiers, in what order, which stages and how many. It never
        picks the agent; that stays in Agents above. Plan first, read the reasons, then run.
      </p>

      <div className="flex flex-wrap gap-2">
        {profiles.map((p) => (
          <button
            key={p.name}
            type="button"
            className={`jm-tab h-8 px-2.5 text-xs ${selected === p.name ? "jm-tab-active" : ""}`}
            onClick={() => pick(p.name)}
          >
            {p.name} v{p.version}
            {p.dry_run ? " (dry)" : ""}
          </button>
        ))}
        <button type="button" className="jm-tab h-8 px-2.5 text-xs" onClick={() => pick("")}>
          New profile
        </button>
      </div>

      <textarea
        aria-label="Profile JSON"
        className="h-64 w-full rounded border border-zinc-600 bg-zinc-950 p-2 font-mono text-xs text-zinc-100"
        value={text}
        onChange={(event) => setText(event.target.value)}
        spellCheck={false}
      />

      <div className="flex flex-wrap items-center gap-2">
        <button type="button" className="jm-tab h-8 px-3 text-xs" disabled={busy} onClick={() => void save()}>
          <Save className="mr-1 inline h-3.5 w-3.5" aria-hidden /> Save version
        </button>
        <button type="button" className="jm-tab h-8 px-3 text-xs" disabled={busy || !selected} onClick={() => void plan()}>
          Dry run plan
        </button>
        <label className="flex items-center gap-1 text-xs text-zinc-300">
          <input type="checkbox" checked={reviewed} onChange={(event) => setReviewed(event.target.checked)} />I read the plan
        </label>
        <button
          type="button"
          className="jm-tab h-8 px-3 text-xs"
          disabled={busy || !selected || !reviewed}
          onClick={() => void run()}
        >
          <Play className="mr-1 inline h-3.5 w-3.5" aria-hidden /> Queue the selected work
        </button>
      </div>
      {message && <p className="text-xs text-amber-200" role="status">{message}</p>}

      {result && (
        <div className="space-y-2">
          <p className="text-xs font-semibold text-zinc-100">
            {result.dry_run ? "Plan (nothing queued)" : `Run ${result.status}`}
            {result.stop_reason ? `: ${result.stop_reason}` : ""}
          </p>
          {Object.entries(result.summary).map(([stage, s]) => (
            <p key={stage} className="text-xs text-zinc-300">
              <span className="font-semibold">{stage}</span>: {s.selected} selected, {s.excluded} excluded, {s.cap_reached} over the
              cap
              {Object.keys(s.reasons).length > 0 &&
                ` (${Object.entries(s.reasons).map(([k, v]) => `${k} ${v}`).join(", ")})`}
            </p>
          ))}
          <div className="max-h-72 overflow-auto rounded border border-zinc-700">
            <table className="w-full text-xs">
              <thead className="sticky top-0 bg-zinc-900 text-left text-zinc-400">
                <tr><th className="p-1.5">Stage</th><th>Company</th><th>Role</th><th>Decision</th><th>Reason</th><th>Outcome</th></tr>
              </thead>
              <tbody>
                {(result.items ?? []).slice(0, 150).map((item) => (
                  <tr key={item.id} className="border-t border-zinc-800 text-zinc-200">
                    <td className="p-1.5">{item.stage}</td>
                    <td>{item.company || item.ref_id}</td>
                    <td>{item.role}</td>
                    <td>{item.decision}</td>
                    <td>{item.reason}</td>
                    <td title={item.detail}>{item.outcome}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {runs.length > 0 && (
        <div>
          <p className="jm-section-title">Recent profile runs</p>
          <ul className="mt-1 space-y-0.5 text-xs text-zinc-300">
            {runs.map((r) => (
              <li key={r.id}>
                {when(r.created_at)}: {r.profile} v{r.profile_version}, {r.trigger}, {r.dry_run ? "dry run" : r.status}
                {r.counters?.queued ? `, ${r.counters.queued} queued` : ""}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
