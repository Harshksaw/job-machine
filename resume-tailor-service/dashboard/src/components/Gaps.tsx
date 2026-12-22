import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, Check, CheckCircle2, Copy, ExternalLink, RefreshCw, Save, Sparkles, Zap } from "lucide-react";
import { draftGap, listGaps, markGapApplied, runQuickFill, saveGapAnswer, savePersonalAnswer } from "../api";
import type { Gap, GapRow, GapsResponse } from "../api";

type GapFilter = "all" | "needs_input" | "ready" | "has_space";

const SOURCE_BADGE: Record<Exclude<Gap["source"], "">, { label: string; cls: string }> = {
  standing: { label: "Standing rule", cls: "border-teal-700 bg-teal-950/60 text-teal-200" },
  personal: { label: "Personal", cls: "border-purple-700 bg-purple-950/60 text-purple-200" },
  answers: { label: "Saved answer", cls: "border-sky-700 bg-sky-950/60 text-sky-200" },
};

const QUICK_FILL_URL = /^https?:\/\/(?:www\.)?(?:jobs\.ashbyhq\.com|(?:job-)?boards\.greenhouse\.io|jobs\.lever\.co|wellfound\.com\/jobs\/\d+)/i;

interface Props {
  onOpenDossier: (jobId: string, tab?: "overview" | "resume") => void;
  onJobsChanged: () => void;
}

const KIND_LABEL: Record<Gap["kind"], string> = {
  free_text: "Free text",
  choice: "Choice",
  personal: "Personal",
  other: "Other",
};

const KIND_STYLE: Record<Gap["kind"], string> = {
  free_text: "border-sky-700 bg-sky-950/60 text-sky-200",
  choice: "border-amber-700 bg-amber-950/60 text-amber-200",
  personal: "border-purple-700 bg-purple-950/60 text-purple-200",
  other: "border-zinc-600 bg-zinc-800 text-zinc-200",
};

const message = (err: unknown, fallback: string) => (err instanceof Error ? err.message : fallback);
const gapKey = (jobId: string, label: string) => `${jobId}::${label}`;

export default function Gaps({ onOpenDossier, onJobsChanged }: Props) {
  const [data, setData] = useState<GapsResponse | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [onlyGaps, setOnlyGaps] = useState(false);
  const [filter, setFilter] = useState<GapFilter>("all");
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [flash, setFlash] = useState<Record<string, string>>({});
  const [warnings, setWarnings] = useState<Record<string, string[]>>({});
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [done, setDone] = useState<Set<string>>(new Set());
  const cards = useRef<(HTMLElement | null)[]>([]);

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      setData(await listGaps());
    } catch (err) {
      setError(message(err, "Failed to load the gaps queue."));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const summary = useMemo(() => {
    const allRows = (data?.rows ?? []).filter((r) => !done.has(r.job_id));
    let readyCount = 0;
    let standingCount = 0;
    let needsInputCount = 0;
    for (const r of allRows) {
      if (r.gaps.length === 0) readyCount++;
      for (const g of r.gaps) {
        if (g.source === "standing") standingCount++;
        if (!g.draft.trim()) needsInputCount++;
      }
    }
    return { readyCount, standingCount, needsInputCount };
  }, [data, done]);

  const rows = useMemo(() => {
    return (data?.rows ?? []).filter((r) => {
      if (done.has(r.job_id)) return false;
      if (onlyGaps && r.gaps.length === 0) return false;
      if (filter === "needs_input") return r.gaps.some((g) => !g.draft.trim());
      if (filter === "ready") return r.gaps.every((g) => g.draft.trim() !== "");
      if (filter === "has_space") return Boolean(r.spaceId && !r.space_closed);
      return true;
    });
  }, [data, done, onlyGaps, filter]);

  // j and k move between cards when no field has focus.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target && /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName)) return;
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      if (event.key !== "j" && event.key !== "k") return;
      const list = cards.current.filter(Boolean) as HTMLElement[];
      if (!list.length) return;
      const at = list.findIndex((el) => el.contains(document.activeElement));
      const next = event.key === "j" ? Math.min(at + 1, list.length - 1) : Math.max(at - 1, 0);
      list[next].focus();
      list[next].scrollIntoView({ block: "nearest" });
      event.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const valueOf = (row: GapRow, gap: Gap) => edits[gapKey(row.job_id, gap.label)] ?? gap.draft;
  const note = (key: string, text: string) => {
    setFlash((f) => ({ ...f, [key]: text }));
    window.setTimeout(() => setFlash((f) => ({ ...f, [key]: "" })), 1800);
  };

  const copy = async (row: GapRow, gap: Gap) => {
    const key = gapKey(row.job_id, gap.label);
    try {
      await navigator.clipboard.writeText(valueOf(row, gap));
      note(key, "Copied");
    } catch {
      setError("Could not copy. Select the text and copy it by hand.");
    }
  };

  const save = async (row: GapRow, gap: Gap) => {
    const key = gapKey(row.job_id, gap.label);
    const value = valueOf(row, gap).trim();
    if (!value) return;
    setBusyKey(key);
    setError("");
    try {
      if (gap.kind === "personal") {
        await savePersonalAnswer(gap.label, value, row.job_id);
        setWarnings((w) => ({ ...w, [key]: [] }));
        note(key, "Saved to PERSONAL-ANSWERS");
      } else {
        const res = await saveGapAnswer(row.job_id, gap.label, value);
        setWarnings((w) => ({ ...w, [key]: res.errors }));
        note(key, "Saved");
      }
    } catch (err) {
      setError(message(err, "Failed to save."));
    } finally {
      setBusyKey(null);
    }
  };

  const generate = async (row: GapRow, gap: Gap) => {
    const key = gapKey(row.job_id, gap.label);
    setBusyKey(key);
    setError("");
    try {
      const res = await draftGap(row.job_id, gap.label);
      if (res.needs_user_input) {
        setWarnings((w) => ({ ...w, [key]: [res.note || "Needs your own answer"] }));
      } else {
        setEdits((e) => ({ ...e, [key]: res.draft }));
        setWarnings((w) => ({ ...w, [key]: res.errors }));
      }
    } catch (err) {
      setError(message(err, "Failed to draft."));
    } finally {
      setBusyKey(null);
    }
  };

  const applied = async (row: GapRow) => {
    if (!window.confirm(`Did you submit ${row.company}, ${row.role}?\n\nThis logs it as applied. It does not submit anything.`)) return;
    setBusyKey(row.job_id);
    setError("");
    try {
      await markGapApplied(row.job_id);
      setDone((d) => new Set(d).add(row.job_id));
      onJobsChanged();
    } catch (err) {
      setError(message(err, "Failed to mark applied."));
    } finally {
      setBusyKey(null);
    }
  };

  const quickFillRow = async (row: GapRow) => {
    setBusyKey(`qf:${row.job_id}`);
    setError("");
    try {
      const res = await runQuickFill(row.job_id);
      if (res.errors?.length) {
        setError(`Quick fill (${row.company}): ${res.errors.join("; ")}`);
      }
      await load();
      onJobsChanged();
    } catch (err) {
      setError(message(err, "Quick fill failed."));
    } finally {
      setBusyKey(null);
    }
  };

  const copySpace = async (space: string) => {
    try {
      await navigator.clipboard.writeText(space);
    } catch {
      /* the number is on screen */
    }
  };

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto max-w-5xl space-y-3 pb-8">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-base font-semibold text-white">Gaps</h1>
          {data && (
            <span className="text-sm text-zinc-400 tabular-nums">
              {rows.length} forms · {summary.readyCount} ready to submit · {summary.standingCount} standing pre-filled · {summary.needsInputCount} need input
            </span>
          )}
          <div role="group" aria-label="Filter gaps" className="ml-auto flex flex-wrap items-center gap-1 rounded-lg border border-zinc-700 bg-zinc-950/70 p-0.5">
            {([
              ["all", "All"],
              ["needs_input", "Needs input"],
              ["ready", "Ready to paste"],
              ["has_space", "Has Ego space"],
            ] as [GapFilter, string][]).map(([id, text]) => (
              <button
                key={id}
                type="button"
                aria-pressed={filter === id}
                onClick={() => setFilter(id)}
                className={`rounded-md px-2 py-1 text-xs font-medium transition ${
                  filter === id ? "bg-zinc-800 text-white" : "text-zinc-400 hover:text-zinc-200"
                }`}
              >
                {text}
              </button>
            ))}
          </div>
          <label className="flex items-center gap-1.5 text-xs text-zinc-300">
            <input type="checkbox" checked={onlyGaps} onChange={(e) => setOnlyGaps(e.target.checked)} />
            Only with gaps
          </label>
          <button type="button" className="jm-btn-secondary" onClick={() => void load()} disabled={loading}>
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} aria-hidden /> Refresh
          </button>
        </div>
        <p className="text-xs text-zinc-500">
          Open the Ego Lite space, paste each gap, submit by hand, then Mark applied. Keys: j and k move between forms,
          Cmd or Ctrl plus Enter saves the answer you are typing.
        </p>

        {error && (
          <p role="alert" className="rounded-lg border border-rose-700 bg-rose-950/40 px-3 py-2 text-sm text-rose-200">
            {error}
          </p>
        )}
        {data && rows.length === 0 && <p className="jm-panel p-4 text-sm text-zinc-400">Nothing waiting on you.</p>}

        {rows.map((row, index) => (
          <article
            key={row.job_id}
            ref={(el) => {
              cards.current[index] = el;
            }}
            tabIndex={-1}
            aria-label={`${row.company} ${row.role}`}
            className="jm-panel space-y-2 p-3 focus:outline-none focus-visible:ring-2 focus-visible:ring-teal-400"
          >
            <header className="flex flex-wrap items-center gap-2">
              <span className="jm-badge tabular-nums">{row.fit ?? "?"}</span>
              <button type="button" className="text-sm font-semibold text-white hover:underline" onClick={() => onOpenDossier(row.job_id)}>
                {row.company}
              </button>
              <span className="min-w-0 truncate text-sm text-zinc-300">{row.role}</span>
              <button
                type="button"
                onClick={() => onOpenDossier(row.job_id, "resume")}
                title="Open LaTeX resume workspace"
                className={`rounded-full border px-2 py-0.5 text-[11px] font-medium transition hover:brightness-110 ${
                  row.resume_status?.kind === "tailored_approved"
                    ? "border-emerald-700 bg-emerald-950/60 text-emerald-200"
                    : row.resume_status?.kind === "tailored_unapproved"
                      ? "border-amber-700 bg-amber-950/60 text-amber-200"
                      : "border-zinc-700 bg-zinc-900/70 text-zinc-300"
                }`}
              >
                {row.resume_status?.kind === "tailored_approved"
                  ? "LaTeX 1p Approved"
                  : row.resume_status?.kind === "tailored_unapproved"
                    ? `LaTeX draft (${row.resume_status.pages}p · click to approve)`
                    : "Canonical 1p PDF"}
              </button>
              <span className="ml-auto flex flex-wrap items-center gap-2">
                {row.spaceId ? (
                  <button
                    type="button"
                    className={`jm-btn-secondary h-7 px-2 text-xs ${row.space_closed ? "opacity-60" : ""}`}
                    title="Copies the space number"
                    onClick={() => void copySpace(row.spaceId ?? "")}
                  >
                    {row.space_closed ? `Ego Lite space ${row.spaceId} was closed` : `Open in Ego Lite space ${row.spaceId}`}
                  </button>
                ) : QUICK_FILL_URL.test(row.apply_url) ? (
                  <button
                    type="button"
                    className="jm-btn-secondary h-7 px-2 text-xs"
                    disabled={busyKey === `qf:${row.job_id}`}
                    onClick={() => void quickFillRow(row)}
                  >
                    <Zap className="h-3.5 w-3.5 text-teal-300" aria-hidden />
                    {busyKey === `qf:${row.job_id}` ? "Filling..." : "Quick fill"}
                  </button>
                ) : (
                  <span className="text-xs text-zinc-500">No space yet</span>
                )}
                {row.apply_url && (
                  <a className="jm-btn-ghost h-7 px-2 text-xs" href={row.apply_url} target="_blank" rel="noreferrer">
                    <ExternalLink className="h-3.5 w-3.5" aria-hidden /> Form
                  </a>
                )}
                <button
                  type="button"
                  className="jm-btn-primary h-7 px-2 text-xs"
                  disabled={busyKey === row.job_id || Boolean(row.duplicate_of)}
                  onClick={() => void applied(row)}
                >
                  <CheckCircle2 className="h-3.5 w-3.5" aria-hidden /> Mark applied
                </button>
              </span>
            </header>

            {row.duplicate_of && (
              <p className="flex items-center gap-1.5 text-xs text-rose-200">
                <AlertTriangle className="h-3.5 w-3.5" aria-hidden /> Same company and role already applied on another dossier. Do not submit.
              </p>
            )}
            {row.handoff?.captcha && <p className="text-xs text-amber-200">Captcha on the page.</p>}
            {row.next_action && <p className="line-clamp-2 text-xs text-zinc-400">{row.next_action}</p>}
            {row.gaps.length === 0 && <p className="text-xs text-emerald-300">No gaps listed. Review the form and submit.</p>}

            <ul className="space-y-2">
              {row.gaps.map((gap) => {
                const key = gapKey(row.job_id, gap.label);
                const value = valueOf(row, gap);
                const edited = edits[key] !== undefined && edits[key] !== gap.draft;
                const canSave = value.trim() !== "" && (gap.kind !== "personal" || edited || !gap.draft);
                const shown = warnings[key] ?? gap.errors;
                return (
                  <li key={key} className="rounded-md border border-zinc-800 bg-zinc-950/40 p-2">
                    <div className="mb-1 flex flex-wrap items-center gap-2 text-xs">
                      <span className={`rounded border px-1.5 py-0.5 ${KIND_STYLE[gap.kind]}`}>{KIND_LABEL[gap.kind]}</span>
                      {gap.source && SOURCE_BADGE[gap.source] && (
                        <span className={`rounded border px-1.5 py-0.5 ${SOURCE_BADGE[gap.source].cls}`}>
                          {SOURCE_BADGE[gap.source].label}
                        </span>
                      )}
                      {gap.required && <span className="text-rose-300">required</span>}
                      <span className="min-w-0 flex-1 text-sm text-zinc-100">{gap.label}</span>
                      {flash[key] && (
                        <span className="flex items-center gap-1 text-emerald-300">
                          <Check className="h-3 w-3" aria-hidden /> {flash[key]}
                        </span>
                      )}
                    </div>
                    {gap.note && <p className="mb-1 text-xs text-zinc-400">{gap.note}</p>}
                    <textarea
                      className="jm-input w-full text-sm"
                      rows={gap.kind === "free_text" ? 3 : 1}
                      value={value}
                      aria-label={gap.label}
                      placeholder={gap.kind === "personal" ? "Your answer, saved once to PERSONAL-ANSWERS" : "Your answer"}
                      onChange={(e) => setEdits((all) => ({ ...all, [key]: e.target.value }))}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
                          e.preventDefault();
                          if (canSave) void save(row, gap);
                        }
                      }}
                    />
                    {shown.length > 0 && (
                      <ul className="mt-1 space-y-0.5 text-xs text-amber-200">
                        {shown.map((w) => (
                          <li key={w}>{w}</li>
                        ))}
                      </ul>
                    )}
                    <div className="mt-1 flex flex-wrap gap-2">
                      <button type="button" className="jm-btn-secondary h-7 px-2 text-xs" disabled={!value} onClick={() => void copy(row, gap)}>
                        <Copy className="h-3.5 w-3.5" aria-hidden /> Copy
                      </button>
                      <button
                        type="button"
                        className="jm-btn-secondary h-7 px-2 text-xs"
                        disabled={!canSave || busyKey === key}
                        onClick={() => void save(row, gap)}
                      >
                        <Save className="h-3.5 w-3.5" aria-hidden /> {gap.kind === "personal" ? "Save to PERSONAL-ANSWERS" : "Save"}
                      </button>
                      {gap.kind === "free_text" && !value && (
                        <button
                          type="button"
                          className="jm-btn-ghost h-7 px-2 text-xs"
                          disabled={busyKey === key}
                          onClick={() => void generate(row, gap)}
                        >
                          <Sparkles className="h-3.5 w-3.5" aria-hidden /> {busyKey === key ? "Drafting" : "Draft one"}
                        </button>
                      )}
                    </div>
                  </li>
                );
              })}
            </ul>
          </article>
        ))}
      </div>
    </div>
  );
}
