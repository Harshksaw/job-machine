import { useEffect, useMemo, useRef, useState } from "react";
import { Check, Copy, Search } from "lucide-react";

const SECTIONS = ["Summary", "Experience", "Projects", "Technical Skills", "Achievements", "Education"];

interface Props {
  value: string;
  onChange: (next: string) => void;
  onCompile: () => void;
  errorLines: Set<number>;
  jumpToLine: number | null;
  onJumpHandled: () => void;
}

export default function LatexEditor({
  value,
  onChange,
  onCompile,
  errorLines,
  jumpToLine,
  onJumpHandled,
}: Props) {
  const areaRef = useRef<HTMLTextAreaElement | null>(null);
  const gutterRef = useRef<HTMLDivElement | null>(null);
  const [copied, setCopied] = useState(false);
  const [query, setQuery] = useState("");

  const lines = useMemo(() => value.split("\n"), [value]);

  const scrollToLine = (lineNo: number) => {
    const area = areaRef.current;
    if (!area || lineNo < 1) return;
    const clamped = Math.min(lineNo, lines.length);
    let offset = 0;
    for (let i = 0; i < clamped - 1; i++) {
      offset += lines[i].length + 1;
    }
    area.focus();
    area.setSelectionRange(offset, offset + (lines[clamped - 1]?.length ?? 0));
    const lineHeight = 20;
    area.scrollTop = Math.max(0, (clamped - 4) * lineHeight);
    if (gutterRef.current) gutterRef.current.scrollTop = area.scrollTop;
  };

  useEffect(() => {
    if (jumpToLine !== null && jumpToLine >= 1) {
      scrollToLine(jumpToLine);
      onJumpHandled();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jumpToLine]);

  const jumpToSection = (section: string) => {
    const target = `\\begin{rSection}{${section}}`.toLowerCase();
    const idx = lines.findIndex((line) => line.toLowerCase().includes(target));
    if (idx >= 0) scrollToLine(idx + 1);
  };

  const findNext = () => {
    const needle = query.trim().toLowerCase();
    if (!needle) return;
    const area = areaRef.current;
    const cursorLine = area
      ? value.slice(0, area.selectionEnd).split("\n").length
      : 0;
    let idx = lines.findIndex(
      (line, i) => i >= cursorLine && line.toLowerCase().includes(needle)
    );
    if (idx < 0) idx = lines.findIndex((line) => line.toLowerCase().includes(needle));
    if (idx >= 0) scrollToLine(idx + 1);
  };

  const copyTex = async () => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      /* ignore clipboard error */
    }
  };

  const onKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "s") {
      event.preventDefault();
      onCompile();
      return;
    }
    if (event.key === "Tab") {
      event.preventDefault();
      const target = event.currentTarget;
      const start = target.selectionStart;
      const end = target.selectionEnd;
      const next = value.slice(0, start) + "  " + value.slice(end);
      onChange(next);
      window.requestAnimationFrame(() => {
        target.selectionStart = start + 2;
        target.selectionEnd = start + 2;
      });
    }
  };

  return (
    <div className="flex h-full min-h-[34rem] flex-col">
      <div className="flex flex-wrap items-center gap-1.5 border-b border-zinc-800 bg-zinc-950/60 px-3 py-2">
        {SECTIONS.map((section) => (
          <button
            key={section}
            type="button"
            onClick={() => jumpToSection(section)}
            className="rounded border border-zinc-700/80 bg-zinc-900 px-2 py-0.5 text-[11px] text-zinc-300 hover:border-teal-700 hover:text-white"
          >
            {section}
          </button>
        ))}
        <div className="ml-auto flex items-center gap-1.5">
          <div className="flex items-center rounded border border-zinc-700 bg-zinc-900 px-1.5 py-0.5">
            <Search className="mr-1 h-3 w-3 text-zinc-500" aria-hidden />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  findNext();
                }
              }}
              placeholder="Find..."
              aria-label="Find in LaTeX"
              className="w-24 bg-transparent text-[11px] text-zinc-200 placeholder:text-zinc-500 focus:outline-none"
            />
          </div>
          <button
            type="button"
            onClick={() => void copyTex()}
            className="inline-flex items-center gap-1 rounded border border-zinc-700 px-2 py-0.5 text-[11px] text-zinc-300 hover:bg-zinc-800 hover:text-white"
          >
            {copied ? <Check className="h-3 w-3 text-emerald-400" /> : <Copy className="h-3 w-3" />}
            {copied ? "Copied" : "Copy .tex"}
          </button>
        </div>
      </div>

      <div className="relative flex min-h-0 flex-1 overflow-hidden bg-zinc-950 font-mono text-xs leading-5">
        <div
          ref={gutterRef}
          aria-hidden
          className="select-none overflow-hidden border-r border-zinc-800 bg-zinc-950/90 py-3 pl-2 pr-2.5 text-right text-[11px] leading-5 text-zinc-600 tabular-nums"
          style={{ minWidth: "3rem" }}
        >
          {lines.map((_, i) => {
            const lineNo = i + 1;
            const isErr = errorLines.has(lineNo);
            return (
              <div
                key={lineNo}
                className={
                  isErr
                    ? "-mx-2 bg-rose-950/80 px-2 font-semibold text-rose-300"
                    : ""
                }
              >
                {lineNo}
              </div>
            );
          })}
        </div>
        <textarea
          ref={areaRef}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={onKeyDown}
          onScroll={(e) => {
            if (gutterRef.current) gutterRef.current.scrollTop = e.currentTarget.scrollTop;
          }}
          spellCheck={false}
          aria-label="Raw LaTeX source editor"
          className="min-h-[30rem] w-full flex-1 resize-none overflow-auto whitespace-pre bg-zinc-950 p-3 font-mono text-xs leading-5 text-zinc-100 focus:outline-none"
        />
      </div>

      <div className="flex items-center justify-between border-t border-zinc-800 bg-zinc-950/70 px-3 py-1.5 text-[11px] text-zinc-500">
        <span>{lines.length} lines · Tab inserts 2 spaces</span>
        <span>Cmd/Ctrl+S compiles with pdflatex (-no-shell-escape)</span>
      </div>
    </div>
  );
}
