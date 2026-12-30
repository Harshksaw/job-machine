import { useCallback, useEffect, useState } from "react";
import { MessageSquareQuote, Plus, Sparkles, Trash2 } from "lucide-react";
import {
  addWordingRule,
  deleteWordingEntry,
  listWordingFeedback,
  synthesizeWordingRules,
  updateWordingEntry,
} from "../api";
import type { WordingEntry, WordingScope } from "../types";

const SCOPES: { value: WordingScope; label: string }[] = [
  { value: "all", label: "All text" },
  { value: "outreach", label: "LinkedIn outreach" },
  { value: "email", label: "Cold email" },
  { value: "cover_letter", label: "Cover letter" },
  { value: "answer", label: "Form answer" },
];

export default function WordingFeedback() {
  const [entries, setEntries] = useState<WordingEntry[]>([]);
  const [ruleText, setRuleText] = useState("");
  const [scope, setScope] = useState<WordingScope>("all");
  const [noteText, setNoteText] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      setEntries(await listWordingFeedback());
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load wording feedback.");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const act = async (fn: () => Promise<unknown>, okMsg: string) => {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await fn();
      setNotice(okMsg);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Action failed.");
    } finally {
      setBusy(false);
    }
  };

  const rules = entries.filter((e) => e.kind === "rule");
  const edits = entries.filter((e) => e.kind === "edit");
  const unsynthesizedCount = edits.filter((e) => !e.synthesized).length;

  return (
    <section className="jm-panel p-4" aria-label="Wording feedback and voice rules">
      <div className="mb-3 flex flex-wrap items-center gap-2 border-b border-zinc-600 pb-2">
        <h2 className="flex items-center gap-2 text-sm font-semibold text-zinc-100">
          <MessageSquareQuote className="h-4 w-4 text-teal-300" aria-hidden /> Wording feedback and voice rules
        </h2>
        <button
          type="button"
          className="jm-btn-secondary ml-auto h-7 px-2.5 text-xs"
          disabled={busy || unsynthesizedCount === 0}
          onClick={() =>
            void act(async () => {
              const res = await synthesizeWordingRules();
              if (res.proposed.length === 0) {
                setNotice("No new rules proposed.");
              }
            }, "Proposed rules created (disabled until you enable them).")
          }
        >
          <Sparkles className="h-3.5 w-3.5" aria-hidden />
          Synthesize rules ({unsynthesizedCount} new edits)
        </button>
      </div>

      <p className="text-xs text-zinc-400">
        Edits you make to cover letters, form answers, LinkedIn notes, and cold emails are captured automatically.
        Enabled rules and recent corrections are injected into generation and review prompts.
      </p>

      <form
        className="mt-3 flex flex-wrap items-center gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          if (!ruleText.trim()) return;
          void act(async () => {
            await addWordingRule(ruleText.trim(), scope, noteText.trim());
            setRuleText("");
            setNoteText("");
          }, "Rule saved.");
        }}
      >
        <select
          className="jm-input h-9 w-auto py-0 text-xs"
          value={scope}
          onChange={(e) => setScope(e.target.value as WordingScope)}
          aria-label="Wording rule scope"
        >
          {SCOPES.map((s) => (
            <option key={s.value} value={s.value}>
              {s.label}
            </option>
          ))}
        </select>
        <input
          type="text"
          className="jm-input min-w-[16rem] flex-1 text-xs"
          value={ruleText}
          onChange={(e) => setRuleText(e.target.value)}
          placeholder="Add a rule, e.g. Keep LinkedIn notes under 220 characters"
          aria-label="New wording rule"
        />
        <input
          type="text"
          className="jm-input w-48 text-xs"
          value={noteText}
          onChange={(e) => setNoteText(e.target.value)}
          placeholder="Optional note"
          aria-label="Optional rule note"
        />
        <button type="submit" className="jm-btn-secondary h-9 px-3 text-xs" disabled={busy || !ruleText.trim()}>
          <Plus className="h-3.5 w-3.5" aria-hidden /> Add rule
        </button>
      </form>

      {notice && <p className="mt-2 text-xs text-teal-300">{notice}</p>}
      {error && (
        <p role="alert" className="mt-2 text-xs text-rose-300">
          {error}
        </p>
      )}

      <div className="mt-4 space-y-4">
        <div>
          <h3 className="text-xs font-semibold text-zinc-300">Rules ({rules.length})</h3>
          {rules.length === 0 ? (
            <p className="mt-1 text-xs text-zinc-500">No rules yet.</p>
          ) : (
            <ul className="mt-1.5 divide-y divide-zinc-800 text-xs">
              {rules.map((entry) => (
                <li key={entry.id} className="flex flex-wrap items-center gap-2 py-2">
                  <label className="flex cursor-pointer items-center gap-2">
                    <input
                      type="checkbox"
                      checked={entry.enabled}
                      disabled={busy}
                      onChange={() =>
                        void act(
                          () => updateWordingEntry(entry.id, { enabled: !entry.enabled }),
                          entry.enabled ? "Rule disabled." : "Rule enabled."
                        )
                      }
                    />
                    <span className="rounded border border-zinc-700 px-1.5 py-0.5 text-[10px] text-zinc-300">
                      {entry.scope}
                    </span>
                  </label>
                  {entry.source === "synthesized" && !entry.enabled && (
                    <span className="rounded border border-amber-700/70 bg-amber-950/50 px-1.5 py-0.5 text-[10px] text-amber-200">
                      proposed
                    </span>
                  )}
                  <span className={entry.enabled ? "min-w-0 flex-1 text-zinc-100" : "min-w-0 flex-1 text-zinc-500"}>
                    {entry.rule}
                    {entry.note && <span className="ml-2 text-zinc-500">({entry.note})</span>}
                  </span>
                  <button
                    type="button"
                    className="jm-btn-ghost h-6 px-2 text-xs text-zinc-400 hover:text-rose-300"
                    disabled={busy}
                    aria-label="Delete rule"
                    onClick={() => void act(() => deleteWordingEntry(entry.id), "Rule deleted.")}
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div>
          <h3 className="text-xs font-semibold text-zinc-300">Captured edits ({edits.length})</h3>
          {edits.length === 0 ? (
            <p className="mt-1 text-xs text-zinc-500">No edits captured yet.</p>
          ) : (
            <ul className="mt-1.5 divide-y divide-zinc-800 text-xs">
              {edits.slice(0, 12).map((entry) => (
                <li key={entry.id} className="space-y-1 py-2.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <input
                      type="checkbox"
                      checked={entry.enabled}
                      disabled={busy}
                      aria-label="Include edit in prompts"
                      onChange={() =>
                        void act(
                          () => updateWordingEntry(entry.id, { enabled: !entry.enabled }),
                          entry.enabled ? "Edit excluded from prompts." : "Edit included in prompts."
                        )
                      }
                    />
                    <span className="rounded border border-zinc-700 px-1.5 py-0.5 text-[10px] text-zinc-300">
                      {entry.scope}
                    </span>
                    {(entry.company || entry.role) && (
                      <span className="text-zinc-400">
                        {entry.company}
                        {entry.role ? ` / ${entry.role}` : ""}
                      </span>
                    )}
                    {entry.synthesized && (
                      <span className="rounded border border-teal-700/60 px-1.5 py-0.5 text-[10px] text-teal-300">
                        synthesized
                      </span>
                    )}
                    <button
                      type="button"
                      className="jm-btn-ghost ml-auto h-6 px-2 text-xs text-zinc-400 hover:text-rose-300"
                      disabled={busy}
                      aria-label="Delete edit"
                      onClick={() => void act(() => deleteWordingEntry(entry.id), "Edit deleted.")}
                    >
                      <Trash2 className="h-3.5 w-3.5" aria-hidden />
                    </button>
                  </div>
                  <p className="text-zinc-500">
                    <span className="font-semibold text-zinc-400">Before:</span> {entry.before}
                  </p>
                  <p className="text-zinc-200">
                    <span className="font-semibold text-teal-300">After:</span> {entry.after}
                  </p>
                  {entry.note && <p className="text-zinc-400">Note: {entry.note}</p>}
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </section>
  );
}
