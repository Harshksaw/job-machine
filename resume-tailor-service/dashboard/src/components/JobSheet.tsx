import { useEffect, useState } from "react";
import { Copy, Loader2 } from "lucide-react";
import { getApplySheet, type ApplySheet } from "../api";

// The apply sheet: ATS keywords split by what the resume bank backs, rewording suggestions,
// honest gaps, positioning, the cover letter and outreach contacts. Read only.

function inline(text: string) {
  const parts = text.split(/(\*\*[^*]+\*\*|\[[^\]]+\]\([^)]+\))/g);
  return parts.map((part, i) => {
    const bold = part.match(/^\*\*([^*]+)\*\*$/);
    if (bold) return <strong key={i} className="text-zinc-100">{bold[1]}</strong>;
    const link = part.match(/^\[([^\]]+)\]\(([^)]+)\)$/);
    if (link && /^https?:\/\//.test(link[2])) {
      return (
        <a key={i} href={link[2]} target="_blank" rel="noreferrer" className="text-sky-300 underline">
          {link[1]}
        </a>
      );
    }
    return <span key={i}>{part}</span>;
  });
}

function Markdown({ text }: { text: string }) {
  return (
    <div className="space-y-1.5 text-sm leading-relaxed text-zinc-300">
      {text.split("\n").map((line, i) => {
        if (line.startsWith("# ")) return null;
        if (line.startsWith("## "))
          return (
            <h3 key={i} className="pt-4 text-sm font-semibold text-zinc-100">
              {line.slice(3)}
            </h3>
          );
        if (line.startsWith("  > "))
          return (
            <p key={i} className="ml-5 border-l-2 border-zinc-700 pl-3 text-zinc-400">
              {line.slice(4)}
            </p>
          );
        if (line.startsWith("- "))
          return (
            <p key={i} className="ml-1 flex gap-2">
              <span className="text-zinc-600">•</span>
              <span>{inline(line.slice(2))}</span>
            </p>
          );
        if (!line.trim()) return null;
        return (
          <p key={i} className="whitespace-pre-wrap">
            {inline(line)}
          </p>
        );
      })}
    </div>
  );
}

export default function JobSheet({ jobId }: { jobId: string }) {
  const [sheet, setSheet] = useState<ApplySheet | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    let live = true;
    setSheet(null);
    setError(null);
    getApplySheet(jobId)
      .then((s) => live && setSheet(s))
      .catch((e) => live && setError(e instanceof Error ? e.message : String(e)));
    return () => {
      live = false;
    };
  }, [jobId]);

  if (error) return <p className="p-6 text-sm text-rose-300">{error}</p>;
  if (!sheet)
    return (
      <p className="flex items-center gap-2 p-6 text-sm text-zinc-400">
        <Loader2 className="h-4 w-4 animate-spin" /> Loading the apply sheet
      </p>
    );

  return (
    <div className="space-y-5 p-5 sm:p-8">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs text-zinc-500">
          Green: on your resume, use the exact wording. Amber: not on the resume bank, add only if true.
        </span>
        <button
          type="button"
          className="jm-btn-secondary ml-auto h-8 px-3 text-xs"
          onClick={() => {
            void navigator.clipboard.writeText(sheet.markdown);
            setCopied(true);
            setTimeout(() => setCopied(false), 1500);
          }}
        >
          <Copy className="h-4 w-4" aria-hidden /> {copied ? "Copied" : "Copy sheet"}
        </button>
      </div>
      <div className="flex flex-wrap gap-1.5">
        {sheet.keywords_on_resume.map((k) => (
          <span key={`h-${k}`} className="jm-badge bg-emerald-950/60 px-2 py-0.5 text-xs text-emerald-300">
            {k}
          </span>
        ))}
        {sheet.keywords_not_on_bank.map((k) => (
          <span key={`m-${k}`} className="jm-badge bg-amber-950/60 px-2 py-0.5 text-xs text-amber-300">
            {k}
          </span>
        ))}
      </div>
      <Markdown text={sheet.markdown} />
    </div>
  );
}
