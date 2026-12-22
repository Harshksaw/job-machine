import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  CheckCircle2,
  Code2,
  Download,
  FileArchive,
  FileOutput,
  FileText,
  GitCompare,
  Loader2,
  Play,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  X,
} from "lucide-react";
import type { JobWorkspace, Manifest, ResumeBank } from "../types";
import {
  TailoredCompileError,
  apiFetch,
  approveTailoredResume,
  downloadOverleafZip,
  getApiToken,
  getTailoredWorkspace,
  loadResumeBank,
  saveTailoredManifest,
  saveTailoredTex,
  suggestTailoredVariations,
  type BulletVariation,
  type LatexCompileError,
  type TailoredWorkspace,
} from "../api";
import LatexEditor from "./LatexEditor";
import {
  applyBulletOverride,
  moveBulletId,
  toggleBulletId,
  wordDiff,
} from "../lib/resumeEditor";

type LeftMode = "structured" | "tex" | "diff";
type RightMode = "pdf" | "ats";

interface Props {
  job: JobWorkspace;
  busy: boolean;
  onTailor: () => Promise<void>;
  onWorkspaceChanged?: (ws: TailoredWorkspace) => void;
}

function DiffText({ original, edited }: { original: string; edited: string }) {
  const tokens = useMemo(() => wordDiff(original, edited), [original, edited]);
  return (
    <span className="leading-relaxed">
      {tokens.map((tok, i) => (
        <span
          key={i}
          className={
            tok.kind === "add"
              ? "rounded bg-emerald-950/80 px-0.5 text-emerald-300"
              : tok.kind === "del"
                ? "rounded bg-rose-950/70 px-0.5 text-rose-300 line-through"
                : "text-zinc-300"
          }
        >
          {tok.text}{" "}
        </span>
      ))}
    </span>
  );
}

export default function JobResume({ job, busy, onTailor, onWorkspaceChanged }: Props) {
  const id = job.tailored_resume_id;
  const [workspace, setWorkspace] = useState<TailoredWorkspace | null>(null);
  const [bank, setBank] = useState<ResumeBank | null>(null);
  const [manifestDraft, setManifestDraft] = useState<Manifest | null>(null);
  const [texDraft, setTexDraft] = useState("");
  const [leftMode, setLeftMode] = useState<LeftMode>("structured");
  const [rightMode, setRightMode] = useState<RightMode>("pdf");
  const [loading, setLoading] = useState(Boolean(id));
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [compileErrors, setCompileErrors] = useState<LatexCompileError[]>([]);
  const [jumpToLine, setJumpToLine] = useState<number | null>(null);
  const [compileStamp, setCompileStamp] = useState(0);
  const [pdfUrl, setPdfUrl] = useState("");

  // AI variation drawer state
  const [varTarget, setVarTarget] = useState<{
    id: string;
    label: string;
    original: string;
    current: string;
  } | null>(null);
  const [varInstruction, setVarInstruction] = useState("");
  const [varLoading, setVarLoading] = useState(false);
  const [varItems, setVarItems] = useState<BulletVariation[]>([]);

  useEffect(() => {
    if (!id) {
      setWorkspace(null);
      setBank(null);
      setManifestDraft(null);
      setTexDraft("");
      setLoading(false);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError("");
    setCompileErrors([]);
    Promise.all([getTailoredWorkspace(id), loadResumeBank()])
      .then(([ws, nextBank]) => {
        if (cancelled) return;
        setWorkspace(ws);
        setBank(nextBank);
        setManifestDraft(structuredClone(ws.meta.manifest));
        setTexDraft(ws.tex);
        setCompileStamp(Date.now());
        setLoading(false);
        onWorkspaceChanged?.(ws);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : "Failed to load resume workspace.");
        setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [id]);

  // Refresh PDF preview (Blob URL when Bearer token is configured, cache-busted path otherwise)
  useEffect(() => {
    if (!id) {
      setPdfUrl("");
      return;
    }
    const rawUrl = `/api/tailored/${encodeURIComponent(id)}/pdf?v=${compileStamp}`;
    if (!getApiToken()) {
      setPdfUrl(rawUrl);
      return;
    }
    let cancelled = false;
    let objectUrl = "";
    apiFetch(rawUrl)
      .then((res) => (res.ok ? res.blob() : null))
      .then((blob) => {
        if (!blob || cancelled) return;
        objectUrl = URL.createObjectURL(blob);
        setPdfUrl(objectUrl);
      })
      .catch(() => {
        /* ignore fetch error */
      });
    return () => {
      cancelled = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [id, compileStamp]);

  const structuredDirty = useMemo(() => {
    if (!workspace || !manifestDraft) return false;
    return JSON.stringify(manifestDraft) !== JSON.stringify(workspace.meta.manifest);
  }, [workspace, manifestDraft]);

  const texDirty = useMemo(() => {
    if (!workspace) return false;
    return texDraft !== workspace.tex;
  }, [workspace, texDraft]);

  const errorLineSet = useMemo(() => {
    const s = new Set<number>();
    for (const e of compileErrors) {
      if (typeof e.line === "number" && e.line > 0) s.add(e.line);
    }
    return s;
  }, [compileErrors]);

  const bankBullets = useMemo(() => {
    const map = new Map<string, string>();
    if (!bank) return map;
    for (const j of bank.jobs) for (const b of j.bullets) map.set(b.id, b.text);
    for (const p of bank.projects) for (const b of p.bullets) map.set(b.id, b.text);
    for (const a of bank.achievements) map.set(a.id, a.text);
    return map;
  }, [bank]);

  const syncWorkspace = (ws: TailoredWorkspace, message: string) => {
    setWorkspace(ws);
    setManifestDraft(structuredClone(ws.meta.manifest));
    setTexDraft(ws.tex);
    setCompileErrors([]);
    setCompileStamp(Date.now());
    setError("");
    setNotice(message);
    onWorkspaceChanged?.(ws);
    window.setTimeout(() => setNotice(""), 2600);
  };

  const compileStructured = async (autoFit: boolean) => {
    if (!id || !manifestDraft || !workspace) return;
    if (
      workspace.meta.has_custom_tex &&
      !window.confirm("You edited raw LaTeX manually. Re-compiling Structured mode will overwrite those .tex edits. Continue?")
    ) {
      return;
    }
    setWorking(true);
    setError("");
    setCompileErrors([]);
    try {
      const ws = await saveTailoredManifest(id, manifestDraft, autoFit);
      syncWorkspace(
        ws,
        autoFit
          ? `Compiled & fitted to ${ws.verification.pages} page.`
          : `Compiled (${ws.verification.pages} page${ws.verification.pages === 1 ? "" : "s"}).`
      );
    } catch (err) {
      if (err instanceof TailoredCompileError) {
        setCompileErrors(err.errors);
        setError(err.message);
      } else {
        setError(err instanceof Error ? err.message : "Failed to compile.");
      }
    } finally {
      setWorking(false);
    }
  };

  const compileRawTex = async () => {
    if (!id) return;
    setWorking(true);
    setError("");
    setCompileErrors([]);
    try {
      const ws = await saveTailoredTex(id, texDraft);
      syncWorkspace(
        ws,
        `LaTeX compiled (${ws.verification.pages} page${ws.verification.pages === 1 ? "" : "s"}).`
      );
    } catch (err) {
      if (err instanceof TailoredCompileError) {
        setCompileErrors(err.errors);
        setError(err.message);
      } else {
        setError(err instanceof Error ? err.message : "LaTeX compile failed.");
      }
    } finally {
      setWorking(false);
    }
  };

  const approve = async () => {
    if (!id) return;
    setWorking(true);
    setError("");
    try {
      const ws = await approveTailoredResume(id, job.id);
      syncWorkspace(ws, "Approved! Quick Fill will upload this exact 1-page PDF for this job.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Approval failed.");
    } finally {
      setWorking(false);
    }
  };

  const openVariations = async (
    targetId: string,
    label: string,
    original: string,
    current: string,
    instruction = ""
  ) => {
    if (!id) return;
    setVarTarget({ id: targetId, label, original, current });
    setVarInstruction(instruction);
    setVarLoading(true);
    setVarItems([]);
    setError("");
    try {
      const res = await suggestTailoredVariations(id, targetId, current, instruction);
      setVarItems(res.variations);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not generate variations.");
    } finally {
      setVarLoading(false);
    }
  };

  const applyVariation = (text: string) => {
    if (!varTarget || !manifestDraft) return;
    if (varTarget.id === "summary") {
      setManifestDraft({ ...manifestDraft, summary: text.replace(/\*\*/g, "") });
    } else {
      const overrides = applyBulletOverride(
        manifestDraft.bullet_overrides ?? {},
        varTarget.id,
        varTarget.original,
        text
      );
      setManifestDraft({ ...manifestDraft, bullet_overrides: overrides });
    }
    setVarTarget(null);
    setNotice("Variation applied to draft. Click Compile to update the PDF.");
  };

  const updateBulletText = (bid: string, original: string, nextText: string) => {
    if (!manifestDraft) return;
    const overrides = applyBulletOverride(
      manifestDraft.bullet_overrides ?? {},
      bid,
      original,
      nextText
    );
    setManifestDraft({ ...manifestDraft, bullet_overrides: overrides });
  };

  const renderBulletRow = (
    bid: string,
    original: string,
    selectedIds: string[],
    onChangeIds: (next: string[]) => void
  ) => {
    if (!manifestDraft) return null;
    const included = selectedIds.includes(bid);
    const overrideText = manifestDraft.bullet_overrides?.[bid];
    const currentText = overrideText ?? original;
    const isModified = overrideText !== undefined && overrideText.trim() !== original.trim();
    return (
      <div
        key={bid}
        className={`rounded-md border p-2 text-xs transition ${
          included
            ? "border-zinc-700/90 bg-zinc-900/50"
            : "border-zinc-800/70 bg-zinc-950/30 opacity-60"
        }`}
      >
        <div className="flex items-start gap-2">
          <input
            type="checkbox"
            checked={included}
            onChange={() => onChangeIds(toggleBulletId(selectedIds, bid))}
            className="mt-1 shrink-0 accent-teal-500"
            aria-label={`Include bullet ${bid}`}
          />
          <textarea
            value={currentText}
            onChange={(e) => updateBulletText(bid, original, e.target.value)}
            rows={Math.max(2, Math.ceil(currentText.length / 88))}
            className="w-full resize-y rounded border border-transparent bg-transparent px-1 py-0.5 text-xs leading-relaxed text-zinc-200 focus:border-teal-700 focus:bg-zinc-950 focus:outline-none"
            aria-label={`Edit bullet ${bid}`}
          />
        </div>
        <div className="mt-1.5 flex flex-wrap items-center gap-1.5 pl-6">
          <span className="font-mono text-[10px] text-zinc-500">{bid}</span>
          {isModified && (
            <span className="rounded border border-amber-700/70 bg-amber-950/50 px-1.5 py-0.5 text-[10px] text-amber-200">
              Modified
            </span>
          )}
          <div className="ml-auto flex items-center gap-1">
            {included && (
              <>
                <button
                  type="button"
                  title="Move up"
                  onClick={() => onChangeIds(moveBulletId(selectedIds, bid, -1))}
                  className="rounded p-0.5 text-zinc-400 hover:bg-zinc-800 hover:text-white"
                >
                  <ArrowUp className="h-3 w-3" />
                </button>
                <button
                  type="button"
                  title="Move down"
                  onClick={() => onChangeIds(moveBulletId(selectedIds, bid, 1))}
                  className="rounded p-0.5 text-zinc-400 hover:bg-zinc-800 hover:text-white"
                >
                  <ArrowDown className="h-3 w-3" />
                </button>
              </>
            )}
            {isModified && (
              <button
                type="button"
                title="Reset to bank text"
                onClick={() => updateBulletText(bid, original, original)}
                className="inline-flex items-center gap-0.5 rounded px-1.5 py-0.5 text-[10px] text-zinc-400 hover:bg-zinc-800 hover:text-white"
              >
                <RotateCcw className="h-3 w-3" /> Reset
              </button>
            )}
            <button
              type="button"
              onClick={() => void openVariations(bid, bid, original, currentText)}
              className="inline-flex items-center gap-1 rounded border border-teal-800/70 bg-teal-950/40 px-1.5 py-0.5 text-[10px] text-teal-200 hover:bg-teal-900/60"
            >
              <Sparkles className="h-3 w-3" /> AI variations
            </button>
          </div>
        </div>
      </div>
    );
  };

  if (!id) {
    return (
      <div className="flex min-h-[32rem] flex-col items-center justify-center gap-4 px-6 text-center">
        <FileOutput className="h-9 w-9 text-zinc-400" />
        <div>
          <h3 className="text-sm font-semibold text-zinc-200">No tailored resume</h3>
          <p className="mt-1 text-xs text-zinc-400">
            {job.jd_text.trim()
              ? "Generate a LaTeX resume from the saved job description."
              : "Save the full job description first."}
          </p>
        </div>
        <button
          type="button"
          onClick={() => void onTailor()}
          disabled={busy || job.jd_text.trim().length < 80}
          className="inline-flex items-center gap-2 rounded-md bg-teal-600 px-3 py-2 text-sm font-medium text-white hover:bg-teal-500 disabled:cursor-not-allowed disabled:opacity-40"
        >
          {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <FileOutput className="h-4 w-4" />}
          {busy ? "Tailoring..." : "Tailor resume"}
        </button>
      </div>
    );
  }

  const ver = workspace?.verification;
  const meta = workspace?.meta;
  const canApprove = Boolean(
    ver && ver.pages === 1 && ver.ats_ok && !structuredDirty && !texDirty && !working
  );

  return (
    <div className="flex min-h-[calc(100vh-14rem)] flex-col">
      {/* Top verification & Overleaf action bar */}
      <div className="flex flex-wrap items-center gap-2 border-b border-zinc-700/80 bg-zinc-950/60 px-4 py-2.5">
        <div role="tablist" aria-label="Editor mode" className="flex rounded-md border border-zinc-700 bg-zinc-900 p-0.5 text-xs">
          {([
            ["structured", "Structured + AI", FileText],
            ["tex", "Raw LaTeX", Code2],
            ["diff", "Diff vs Bank", GitCompare],
          ] as const).map(([mode, label, Icon]) => (
            <button
              key={mode}
              type="button"
              role="tab"
              aria-selected={leftMode === mode}
              onClick={() => setLeftMode(mode)}
              className={`inline-flex items-center gap-1 rounded px-2.5 py-1 transition ${
                leftMode === mode ? "bg-zinc-700 text-white" : "text-zinc-400 hover:text-zinc-200"
              }`}
            >
              <Icon className="h-3.5 w-3.5" aria-hidden />
              {label}
            </button>
          ))}
        </div>

        {ver && (
          <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
            <span
              className={`rounded-full border px-2 py-0.5 font-medium tabular-nums ${
                ver.pages === 1
                  ? "border-emerald-700 bg-emerald-950/60 text-emerald-200"
                  : "border-rose-700 bg-rose-950/60 text-rose-200"
              }`}
            >
              {ver.pages} {ver.pages === 1 ? "page" : "pages (overflow)"}
            </span>
            <span
              className={`rounded-full border px-2 py-0.5 font-medium ${
                ver.ats_ok
                  ? "border-emerald-700 bg-emerald-950/60 text-emerald-200"
                  : "border-rose-700 bg-rose-950/60 text-rose-200"
              }`}
            >
              {ver.ats_ok ? "ATS Unicode OK" : "ATS check failed"}
            </span>
            {ver.jd_total > 0 && (
              <span className="rounded-full border border-cyan-800 bg-cyan-950/50 px-2 py-0.5 text-cyan-200 tabular-nums">
                {ver.jd_matched.length}/{ver.jd_total} JD terms
              </span>
            )}
            {meta?.approved && !structuredDirty && !texDirty && (
              <span className="inline-flex items-center gap-1 rounded-full border border-teal-600 bg-teal-950/70 px-2 py-0.5 text-teal-200">
                <ShieldCheck className="h-3 w-3" aria-hidden /> Approved for Quick Fill
              </span>
            )}
          </div>
        )}

        <div className="ml-auto flex flex-wrap items-center gap-1.5">
          {leftMode === "tex" ? (
            <button
              type="button"
              onClick={() => void compileRawTex()}
              disabled={working}
              className="inline-flex items-center gap-1 rounded-md bg-teal-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-teal-500 disabled:opacity-40"
            >
              {working ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
              Compile .tex
            </button>
          ) : (
            <>
              <button
                type="button"
                onClick={() => void compileStructured(false)}
                disabled={working || !manifestDraft}
                className="inline-flex items-center gap-1 rounded-md border border-zinc-700 px-2.5 py-1 text-xs text-zinc-200 hover:bg-zinc-800 disabled:opacity-40"
              >
                {working ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
                Compile
              </button>
              <button
                type="button"
                onClick={() => void compileStructured(true)}
                disabled={working || !manifestDraft}
                className="inline-flex items-center gap-1 rounded-md bg-teal-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-teal-500 disabled:opacity-40"
              >
                Auto-Fit 1 Page
              </button>
            </>
          )}

          <button
            type="button"
            onClick={() => void approve()}
            disabled={!canApprove}
            title={
              structuredDirty || texDirty
                ? "Compile your changes before approving"
                : ver?.pages !== 1
                  ? "Resume must fit on 1 page"
                  : !ver?.ats_ok
                    ? "Fix ATS extraction check first"
                    : "Approve this exact PDF for Quick Fill"
            }
            className="inline-flex items-center gap-1 rounded-md border border-emerald-700 bg-emerald-950/60 px-2.5 py-1 text-xs font-medium text-emerald-200 hover:bg-emerald-900/60 disabled:cursor-not-allowed disabled:opacity-40"
          >
            <CheckCircle2 className="h-3.5 w-3.5" aria-hidden />
            {meta?.approved && !structuredDirty && !texDirty ? "Approved" : "Approve PDF"}
          </button>

          <button
            type="button"
            onClick={() => void downloadOverleafZip(id)}
            className="inline-flex items-center gap-1 rounded-md border border-zinc-700 px-2 py-1 text-xs text-zinc-300 hover:bg-zinc-800 hover:text-white"
            title="Download resume.tex + resume.cls for Overleaf"
          >
            <FileArchive className="h-3.5 w-3.5" aria-hidden /> Overleaf .zip
          </button>

          <a
            href={pdfUrl || undefined}
            target="_blank"
            rel="noopener noreferrer"
            className={`rounded-md p-1.5 text-zinc-400 hover:bg-zinc-800 hover:text-white ${
              pdfUrl ? "" : "pointer-events-none opacity-40"
            }`}
            aria-label="Open tailored resume PDF"
            title="Open PDF"
          >
            <Download className="h-4 w-4" />
          </a>

          <button
            type="button"
            onClick={() => void onTailor()}
            disabled={busy}
            className="inline-flex items-center gap-1 rounded-md border border-zinc-700 px-2 py-1 text-xs text-zinc-300 hover:bg-zinc-800 disabled:opacity-40"
            title="Regenerate AI selection from bank"
          >
            {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
          </button>
        </div>
      </div>

      {/* Notices & compiler errors */}
      {notice && (
        <div className="border-b border-teal-800/70 bg-teal-950/50 px-4 py-1.5 text-xs text-teal-200">
          {notice}
        </div>
      )}
      {(error || compileErrors.length > 0) && (
        <div role="alert" className="space-y-1 border-b border-rose-800/80 bg-rose-950/50 px-4 py-2 text-xs text-rose-200">
          {compileErrors.length > 0 ? (
            compileErrors.map((ce, i) => (
              <div key={i} className="flex items-start gap-2">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                {ce.line ? (
                  <button
                    type="button"
                    onClick={() => {
                      setLeftMode("tex");
                      setJumpToLine(ce.line);
                    }}
                    className="text-left underline decoration-rose-400/70 hover:text-white"
                  >
                    Line {ce.line}: {ce.message}
                  </button>
                ) : (
                  <span>{ce.message}</span>
                )}
              </div>
            ))
          ) : (
            <div className="flex items-center gap-2">
              <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
              {error}
            </div>
          )}
        </div>
      )}

      {/* Split pane */}
      <div className="grid flex-1 grid-cols-1 lg:grid-cols-[minmax(0,1fr)_minmax(460px,1fr)]">
        {/* Left pane */}
        <div className="flex min-h-0 flex-col border-b border-zinc-700/80 lg:border-b-0 lg:border-r lg:border-zinc-700/80">
          {loading ? (
            <div className="flex items-center justify-center gap-2 py-24 text-sm text-zinc-500">
              <Loader2 className="h-4 w-4 animate-spin" />
              Loading workspace...
            </div>
          ) : leftMode === "tex" ? (
            <LatexEditor
              value={texDraft}
              onChange={setTexDraft}
              onCompile={() => void compileRawTex()}
              errorLines={errorLineSet}
              jumpToLine={jumpToLine}
              onJumpHandled={() => setJumpToLine(null)}
            />
          ) : leftMode === "diff" ? (
            <div className="space-y-3 overflow-y-auto p-4 text-xs">
              <p className="text-zinc-400">
                Word-level diff against canonical <code>resume_bank.yaml</code>.
                {meta?.has_custom_tex && " Raw LaTeX has manual edits; check the ATS plain text tab for the exact rendered output."}
              </p>
              {workspace?.diffs.map((item) => (
                <div key={item.id} className="rounded-md border border-zinc-700 bg-zinc-900/50 p-3">
                  <div className="mb-1.5 font-mono text-[11px] font-semibold text-teal-300">
                    {item.id}
                  </div>
                  {item.id === "summary" ? (
                    <p className="leading-relaxed text-zinc-200">{item.current}</p>
                  ) : (
                    <DiffText original={item.original} edited={item.current} />
                  )}
                </div>
              ))}
              {workspace && workspace.diffs.length === 1 && (
                <p className="text-zinc-500">No bullets reworded yet; all selected bullets match your bank verbatim.</p>
              )}
            </div>
          ) : (
            manifestDraft &&
            bank && (
              <div className="space-y-5 overflow-y-auto p-4">
                {meta?.has_custom_tex && (
                  <div className="rounded-md border border-amber-700/70 bg-amber-950/40 px-3 py-2 text-xs text-amber-200">
                    This artifact has custom raw LaTeX edits. Compiling from Structured mode will overwrite them.
                  </div>
                )}

                {/* Summary */}
                <section className="space-y-2">
                  <div className="flex items-center justify-between">
                    <h3 className="text-xs font-semibold uppercase text-zinc-400">Summary</h3>
                    <button
                      type="button"
                      onClick={() =>
                        void openVariations(
                          "summary",
                          "Summary",
                          workspace?.diffs.find((d) => d.id === "summary")?.current || manifestDraft.summary,
                          manifestDraft.summary
                        )
                      }
                      className="inline-flex items-center gap-1 rounded border border-teal-800/70 bg-teal-950/40 px-2 py-0.5 text-[11px] text-teal-200 hover:bg-teal-900/60"
                    >
                      <Sparkles className="h-3 w-3" /> AI variations
                    </button>
                  </div>
                  <textarea
                    value={manifestDraft.summary}
                    onChange={(e) => setManifestDraft({ ...manifestDraft, summary: e.target.value })}
                    rows={3}
                    className="w-full resize-y rounded-md border border-zinc-700 bg-zinc-950 p-2.5 text-xs leading-relaxed text-zinc-100 focus:border-teal-600 focus:outline-none"
                    aria-label="Edit summary"
                  />
                </section>

                {/* Experience */}
                <section className="space-y-3">
                  <h3 className="text-xs font-semibold uppercase text-zinc-400">Experience</h3>
                  {bank.jobs.map((bJob) => {
                    const selIdx = manifestDraft.job_selections.findIndex((s) => s.job_id === bJob.id);
                    const selIds = selIdx >= 0 ? manifestDraft.job_selections[selIdx].bullet_ids : [];
                    const setSelIds = (nextIds: string[]) => {
                      const nextJobs = [...manifestDraft.job_selections];
                      if (selIdx >= 0) nextJobs[selIdx] = { ...nextJobs[selIdx], bullet_ids: nextIds };
                      else nextJobs.push({ job_id: bJob.id, bullet_ids: nextIds });
                      setManifestDraft({ ...manifestDraft, job_selections: nextJobs });
                    };
                    const ordered = [
                      ...selIds.map((bid) => bJob.bullets.find((b) => b.id === bid)).filter((b): b is NonNullable<typeof b> => Boolean(b)),
                      ...bJob.bullets.filter((b) => !selIds.includes(b.id)),
                    ];
                    return (
                      <div key={bJob.id} className="space-y-1.5">
                        <div className="text-xs font-semibold text-zinc-200">
                          {bJob.title} <span className="font-normal text-zinc-400">· {bJob.company}</span>
                        </div>
                        {ordered.map((b) => renderBulletRow(b.id, b.text, selIds, setSelIds))}
                      </div>
                    );
                  })}
                </section>

                {/* Projects */}
                <section className="space-y-3">
                  <h3 className="text-xs font-semibold uppercase text-zinc-400">Projects</h3>
                  {bank.projects.map((bProj) => {
                    const selIdx = manifestDraft.project_selections.findIndex((s) => s.project_id === bProj.id);
                    const selIds = selIdx >= 0 ? manifestDraft.project_selections[selIdx].bullet_ids : [];
                    const setSelIds = (nextIds: string[]) => {
                      const nextProjs = [...manifestDraft.project_selections];
                      if (nextIds.length === 0 && selIdx >= 0) {
                        nextProjs.splice(selIdx, 1);
                      } else if (selIdx >= 0) {
                        nextProjs[selIdx] = { ...nextProjs[selIdx], bullet_ids: nextIds };
                      } else if (nextIds.length > 0) {
                        nextProjs.push({ project_id: bProj.id, bullet_ids: nextIds });
                      }
                      setManifestDraft({ ...manifestDraft, project_selections: nextProjs });
                    };
                    const ordered = [
                      ...selIds.map((bid) => bProj.bullets.find((b) => b.id === bid)).filter((b): b is NonNullable<typeof b> => Boolean(b)),
                      ...bProj.bullets.filter((b) => !selIds.includes(b.id)),
                    ];
                    return (
                      <div key={bProj.id} className="space-y-1.5">
                        <div className="text-xs font-semibold text-zinc-200">{bProj.name}</div>
                        {ordered.map((b) => renderBulletRow(b.id, b.text, selIds, setSelIds))}
                      </div>
                    );
                  })}
                </section>

                {/* Achievements */}
                <section className="space-y-1.5">
                  <h3 className="text-xs font-semibold uppercase text-zinc-400">Achievements</h3>
                  {bank.achievements.map((a) =>
                    renderBulletRow(a.id, a.text, manifestDraft.achievement_ids, (nextIds) =>
                      setManifestDraft({ ...manifestDraft, achievement_ids: nextIds })
                    )
                  )}
                </section>

                {/* Skills */}
                <section className="space-y-1.5">
                  <h3 className="text-xs font-semibold uppercase text-zinc-400">Technical Skills</h3>
                  <div className="flex flex-wrap gap-1.5">
                    {bank.skills.map((skill) => {
                      const active = manifestDraft.skill_ids.includes(skill.id);
                      return (
                        <button
                          key={skill.id}
                          type="button"
                          onClick={() =>
                            setManifestDraft({
                              ...manifestDraft,
                              skill_ids: toggleBulletId(manifestDraft.skill_ids, skill.id),
                            })
                          }
                          className={`rounded-md border px-2 py-1 text-xs transition ${
                            active
                              ? "border-teal-600 bg-teal-950/60 text-teal-200"
                              : "border-zinc-700 bg-zinc-900/40 text-zinc-400 hover:text-zinc-200"
                          }`}
                        >
                          {skill.category}
                        </button>
                      );
                    })}
                  </div>
                </section>

                {/* Reference unused var guard */}
                {bankBullets.size === 0 && null}
              </div>
            )
          )}
        </div>

        {/* Right pane: Live PDF or ATS plain-text viewer */}
        <div className="flex min-h-[42rem] flex-col">
          <div className="flex items-center gap-2 border-b border-zinc-800 bg-zinc-950/40 px-3 py-1.5">
            <div className="flex rounded border border-zinc-700 bg-zinc-900 p-0.5 text-[11px]">
              <button
                type="button"
                onClick={() => setRightMode("pdf")}
                className={`rounded px-2 py-0.5 ${rightMode === "pdf" ? "bg-zinc-700 text-white" : "text-zinc-400 hover:text-white"}`}
              >
                Live PDF
              </button>
              <button
                type="button"
                onClick={() => setRightMode("ats")}
                className={`rounded px-2 py-0.5 ${rightMode === "ats" ? "bg-zinc-700 text-white" : "text-zinc-400 hover:text-white"}`}
              >
                What ATS Sees
              </button>
            </div>
            {(structuredDirty || texDirty) && (
              <span className="ml-auto text-[11px] text-amber-300">Unsaved edits (recompile to update PDF)</span>
            )}
          </div>

          {rightMode === "pdf" ? (
            <div className="min-h-[40rem] flex-1 bg-white">
              {pdfUrl ? (
                <iframe
                  key={`${id}-${compileStamp}`}
                  title={`Tailored resume for ${job.company}`}
                  src={pdfUrl}
                  className="h-full min-h-[40rem] w-full border-0"
                />
              ) : (
                <div className="flex h-full min-h-[40rem] items-center justify-center bg-zinc-950 text-sm text-zinc-500">
                  Loading PDF...
                </div>
              )}
            </div>
          ) : (
            <div className="flex-1 space-y-4 overflow-y-auto bg-zinc-950 p-4 text-xs">
              {ver && (
                <>
                  <div className="flex flex-wrap gap-2">
                    {Object.entries(ver.ats_checks).map(([key, ok]) => (
                      <span
                        key={key}
                        className={`rounded-full border px-2 py-0.5 text-[11px] ${
                          ok
                            ? "border-emerald-700 bg-emerald-950/60 text-emerald-200"
                            : "border-rose-700 bg-rose-950/60 text-rose-200"
                        }`}
                      >
                        {ok ? "OK" : "FAIL"} · {key.replace(/_/g, " ")}
                      </span>
                    ))}
                  </div>
                  {ver.untraceable_warnings.length > 0 && (
                    <div className="rounded-md border border-amber-700/70 bg-amber-950/40 p-2.5 text-amber-200">
                      Numbers in PDF not found verbatim in bank:{" "}
                      <strong>{ver.untraceable_warnings.join(", ")}</strong>
                    </div>
                  )}
                  {ver.jd_matched.length > 0 && (
                    <div className="space-y-1">
                      <div className="text-[11px] font-semibold uppercase text-zinc-400">
                        Matched JD terms ({ver.jd_matched.length}/{ver.jd_total})
                      </div>
                      <div className="flex flex-wrap gap-1">
                        {ver.jd_matched.map((kw) => (
                          <span key={kw} className="rounded border border-cyan-800 bg-cyan-950/50 px-1.5 py-0.5 text-[11px] text-cyan-200">
                            {kw}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}
                  <pre className="whitespace-pre-wrap rounded-md border border-zinc-800 bg-zinc-900/60 p-3 font-mono text-[11px] leading-relaxed text-zinc-200">
                    {ver.extracted_text || "(No text extracted)"}
                  </pre>
                </>
              )}
            </div>
          )}
        </div>
      </div>

      {/* AI Variation Modal */}
      {varTarget && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="AI wording variations"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4"
        >
          <div className="w-full max-w-2xl rounded-lg border border-zinc-700 bg-zinc-900 p-4 shadow-2xl">
            <div className="flex items-center justify-between border-b border-zinc-800 pb-2.5">
              <div className="flex items-center gap-2 text-sm font-semibold text-white">
                <Sparkles className="h-4 w-4 text-teal-300" />
                AI wording variations · <span className="font-mono text-xs text-teal-300">{varTarget.label}</span>
              </div>
              <button
                type="button"
                onClick={() => setVarTarget(null)}
                className="rounded p-1 text-zinc-400 hover:bg-zinc-800 hover:text-white"
                aria-label="Close"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="mt-3 flex gap-2">
              <input
                type="text"
                value={varInstruction}
                onChange={(e) => setVarInstruction(e.target.value)}
                placeholder="Optional guidance (e.g. emphasize API latency, shorter wording)"
                className="w-full rounded-md border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-xs text-zinc-100 placeholder:text-zinc-500 focus:border-teal-600 focus:outline-none"
              />
              <button
                type="button"
                disabled={varLoading}
                onClick={() =>
                  void openVariations(
                    varTarget.id,
                    varTarget.label,
                    varTarget.original,
                    varTarget.current,
                    varInstruction
                  )
                }
                className="shrink-0 rounded-md bg-teal-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-teal-500 disabled:opacity-40"
              >
                {varLoading ? "Thinking..." : "Regenerate"}
              </button>
            </div>

            <div className="mt-4 max-h-[60vh] space-y-2.5 overflow-y-auto">
              {varLoading ? (
                <div className="flex items-center justify-center gap-2 py-8 text-xs text-zinc-400">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  Generating fact-checked variations...
                </div>
              ) : varItems.length === 0 ? (
                <p className="py-6 text-center text-xs text-zinc-500">No variations returned.</p>
              ) : (
                varItems.map((item, idx) => (
                  <div
                    key={idx}
                    className={`rounded-md border p-3 text-xs ${
                      item.valid
                        ? "border-zinc-700 bg-zinc-950/70"
                        : "border-rose-800/80 bg-rose-950/30"
                    }`}
                  >
                    <div className="mb-2">
                      {varTarget.id === "summary" ? (
                        <p className="leading-relaxed text-zinc-200">{item.text}</p>
                      ) : (
                        <DiffText original={varTarget.original} edited={item.text} />
                      )}
                    </div>
                    <div className="flex items-center justify-between gap-2">
                      {item.valid ? (
                        <span className="text-[11px] text-emerald-300">Fact check passed</span>
                      ) : (
                        <span className="text-[11px] text-rose-300">
                          Untraceable: {item.untraceable.join(", ")}
                        </span>
                      )}
                      <button
                        type="button"
                        disabled={!item.valid}
                        onClick={() => applyVariation(item.text)}
                        className="rounded-md bg-teal-600 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-teal-500 disabled:cursor-not-allowed disabled:opacity-40"
                      >
                        Use this wording
                      </button>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
