import { useState } from "react";
import { ExternalLink, Search, Target, Zap } from "lucide-react";
import { enqueuePipelineRuns, getPipelineConfig, runQuickFill, startAgent, startWorkflow } from "../api";
import { researchQueuedMessage } from "../lib/pipeline";
import type { JobWorkspaceInput } from "../types";
import JobPeople from "./JobPeople";

interface Props {
  jobId: string;
  draft: JobWorkspaceInput;
  onChange: <K extends keyof JobWorkspaceInput>(
    key: K,
    value: JobWorkspaceInput[K]
  ) => void;
  onPeopleChanged?: () => void;
  dirty: boolean;
}

const field = "jm-input mt-1";
const label = "text-sm font-medium text-zinc-300";

export default function JobOverview({ jobId, draft, onChange, onPeopleChanged, dirty }: Props) {
  const analysis = draft.fit_analysis;
  const [researchMessage, setResearchMessage] = useState("");
  const [researching, setResearching] = useState(false);
  const [fillTool, setFillTool] = useState("workflow");
  const [fillMessage, setFillMessage] = useState("");
  const [startingFill, setStartingFill] = useState(false);
  const [quickFilling, setQuickFilling] = useState(false);

  const quickFill = async () => {
    setQuickFilling(true);
    setFillMessage("");
    try {
      const res = await runQuickFill(jobId);
      const filled = res.filled?.length ?? 0;
      const verified = res.verified_count != null ? `, ${res.verified_count} verified` : "";
      const left = (res.questions?.length ?? 0) + (res.blanks?.length ?? 0);
      const space = res.spaceId != null ? ` in Ego Lite space ${res.spaceId}` : "";
      const errs = res.errors?.length ? ` Errors: ${res.errors.join("; ")}` : "";
      setFillMessage(`Quick fill ${res.status}${space}: ${filled} filled${verified}, ${left} left.${errs}`);
    } catch (error) {
      setFillMessage(error instanceof Error ? error.message : "Quick fill failed.");
    } finally {
      setQuickFilling(false);
    }
  };

  const fillApplication = async () => {
    setStartingFill(true);
    setFillMessage("");
    try {
      if (fillTool === "workflow") {
        const run = await startWorkflow(jobId, "prepare");
        setFillMessage(`Assignment ${run.status}. Follow its progress in Search > Workflows.`);
        return;
      }
      const started = await startAgent(fillTool, "fill-application", jobId);
      setFillMessage(`Started. Follow the run in Search > Agents and check this dossier's activity for the handoff. Log: logs/agents/${started.log}`);
    } catch (error) {
      setFillMessage(error instanceof Error ? error.message : "Failed to start the application.");
    } finally {
      setStartingFill(false);
    }
  };

  const research = async () => {
    setResearching(true);
    setResearchMessage("");
    try {
      // Off by default: the old research CLI runs unless "Use the pipeline for research"
      // is on in Settings. If the setting cannot be read, keep the old behavior.
      let viaPipeline = false;
      try {
        viaPipeline = Boolean((await getPipelineConfig()).research_via_pipeline);
      } catch {
        viaPipeline = false;
      }
      if (viaPipeline) {
        setResearchMessage(researchQueuedMessage(await enqueuePipelineRuns("packet", [jobId])));
        return;
      }
      const started = await startAgent("cursor", "research-job", jobId);
      setResearchMessage(
        `Cursor is researching this job (pid ${started.pid}). Reload in a few minutes. Log: logs/agents/${started.log}`
      );
    } catch (error) {
      setResearchMessage(error instanceof Error ? error.message : "Failed to start research.");
    } finally {
      setResearching(false);
    }
  };

  return (
    <div className="divide-y divide-zinc-800">
      <section className="space-y-3 px-4 py-5 lg:px-6">
        <h3 className="text-sm font-semibold text-zinc-100">Fill this application</h3>
        <p className="text-xs text-zinc-400">The agent checks this job, fills supported fields, and hands the form to you. It does not submit.</p>
        <div className="flex flex-wrap items-end gap-2">
          <label className={label}>Agent
            <select className={`${field} block`} value={fillTool} onChange={(event) => setFillTool(event.target.value)}>
              <option value="workflow">Automatic pipeline</option>
              <option value="opencode">OpenCode</option>
              <option value="cursor">Cursor</option>
              <option value="codex">Codex</option>
              <option value="antigravity">Antigravity</option>
            </select>
          </label>
          <button type="button" className="jm-btn-primary" disabled={quickFilling || dirty} onClick={() => void quickFill()}>
            <Zap className="h-4 w-4" aria-hidden />
            {quickFilling ? "Filling..." : "Quick fill (0 tokens)"}
          </button>
          <button type="button" className="jm-btn-secondary" disabled={startingFill || dirty} onClick={() => void fillApplication()}>
            {startingFill ? "Starting..." : "Start agent fill"}
          </button>
        </div>
        {dirty && <p className="text-xs text-amber-300">Save your dossier changes before starting.</p>}
        {fillMessage && <p role="status" className="text-xs text-zinc-400">{fillMessage}</p>}
      </section>
      {((draft.form_fields?.length ?? 0) > 0 || draft.compensation) && (
        <section className="space-y-2 px-4 py-4 lg:px-6">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-sm font-semibold text-zinc-100">Extracted ATS schema</h3>
            {draft.compensation && (
              <span className="rounded-full border border-teal-700 bg-teal-950/60 px-2.5 py-0.5 text-xs font-medium text-teal-200">
                {draft.compensation}
              </span>
            )}
            {(draft.form_fields?.length ?? 0) > 0 && (
              <span className="text-xs text-zinc-400 tabular-nums">
                {draft.form_fields?.length} fields · {draft.form_fields?.filter((f) => f.required).length} required (0 tokens)
              </span>
            )}
          </div>
          {(draft.form_fields?.length ?? 0) > 0 && (
            <details className="rounded-lg border border-zinc-800 bg-zinc-950/40 px-3 py-2">
              <summary className="cursor-pointer text-xs font-medium text-zinc-300 hover:text-white">
                Show form fields
              </summary>
              <ul className="mt-2 divide-y divide-zinc-800/80 text-xs">
                {draft.form_fields?.map((f, idx) => (
                  <li key={`${f.label}-${idx}`} className="flex flex-wrap items-center gap-2 py-1.5">
                    <span className="rounded border border-zinc-700 bg-zinc-900 px-1.5 py-0.5 font-mono text-[11px] text-zinc-300">
                      {f.kind}
                    </span>
                    <span className="text-zinc-100">{f.label}</span>
                    {f.required && <span className="text-rose-300">required</span>}
                    {f.options.length > 0 && (
                      <span className="truncate text-zinc-500">
                        [{f.options.slice(0, 5).join(", ")}{f.options.length > 5 ? `, +${f.options.length - 5}` : ""}]
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            </details>
          )}
        </section>
      )}
      <section className="space-y-3 px-4 py-5 lg:px-6">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-sm font-semibold text-zinc-100">Research brief</h3>
          <button
            type="button"
            className="jm-btn-primary ml-auto inline-flex items-center gap-1.5"
            onClick={() => void research()}
            disabled={researching}
          >
            <Search className="h-4 w-4" />
            {draft.research_brief ? "Research again" : "Research this job"}
          </button>
        </div>
        {draft.discovery_region && (
          <p className="text-xs text-zinc-400">
            Discovery region · {draft.discovery_region.tier === "unknown" ? "Hiring location unconfirmed"
              : draft.discovery_region.tier === "drop" ? "Outside search policy" : `Tier ${draft.discovery_region.tier}`}
            {draft.discovery_region.remote_scope && ` · ${draft.discovery_region.remote_scope}`}
            {draft.discovery_region.posted && ` · Posted ${draft.discovery_region.posted}`}
          </p>
        )}
        {researchMessage && <p className="text-xs text-zinc-400">{researchMessage}</p>}
        <p className="text-xs text-zinc-500">
          The research CLI is superseded by the packet pipeline. With "Use the pipeline for research" on in Settings,
          this button queues a pipeline run instead; off, it starts the CLI as before.
        </p>
        <label className={label}>
          Apply at
          <div className="flex gap-2">
            <input
              className={field}
              value={draft.apply_url}
              onChange={(event) => onChange("apply_url", event.target.value)}
              placeholder="The employer's own application page"
            />
            {draft.apply_url && (
              <a
                className="jm-icon-btn mt-1"
                href={draft.apply_url}
                target="_blank"
                rel="noreferrer"
                aria-label="Open application page"
              >
                <ExternalLink className="h-4 w-4" />
              </a>
            )}
          </div>
        </label>
        <textarea
          className={`${field} min-h-48 resize-y whitespace-pre-wrap text-sm leading-relaxed`}
          value={draft.research_brief}
          onChange={(event) => onChange("research_brief", event.target.value)}
          placeholder="Not researched yet. Research this job fills the summary, apply link, gaps, what to put in each form field, what only you can answer, and people to contact."
          aria-label="Research brief"
        />
      </section>
      {analysis && (
        <section className="space-y-4 px-4 py-5 lg:px-6">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-start">
            <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-md border border-teal-700/60 bg-teal-950/50 text-lg font-semibold text-teal-300">
              {analysis.score}
            </div>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="text-sm font-semibold text-zinc-100">Fit decision</h3>
                <span
                  className={`rounded-md border px-2 py-0.5 text-xs font-medium ${
                    analysis.recommendation === "apply"
                      ? "border-emerald-700 bg-emerald-950/40 text-emerald-300"
                      : "border-amber-700 bg-amber-950/40 text-amber-200"
                  }`}
                >
                  {analysis.recommendation === "apply" ? "Apply" : "Review"}
                </span>
              </div>
              <p className="mt-1 text-sm leading-relaxed text-zinc-300">
                {analysis.verdict}
              </p>
              {analysis.role_thesis && (
                <p className="mt-2 flex gap-2 text-sm leading-relaxed text-zinc-400">
                  <Target className="mt-0.5 h-4 w-4 shrink-0 text-teal-400" />
                  {analysis.role_thesis}
                </p>
              )}
            </div>
          </div>

          {analysis.keywords.length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {analysis.keywords.map((keyword) => (
                <span
                  key={keyword}
                  className="rounded-md border border-cyan-700 bg-cyan-950/40 px-2 py-1 text-xs text-cyan-300"
                >
                  {keyword}
                </span>
              ))}
            </div>
          )}

          {analysis.evidence.length > 0 && (
            <div className="overflow-x-auto rounded-md border border-zinc-700">
              <table className="w-full min-w-[620px] text-left text-sm">
                <thead className="bg-zinc-900/60 border-b border-zinc-700 text-xs uppercase font-semibold text-zinc-300">
                  <tr>
                    <th className="px-3.5 py-2.5 font-medium">Requirement</th>
                    <th className="px-3.5 py-2.5 font-medium">Match</th>
                    <th className="px-3.5 py-2.5 font-medium">Verified proof</th>
                    <th className="px-3.5 py-2.5 font-medium">Sources</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-zinc-700/80">
                  {analysis.evidence.map((item, index) => (
                    <tr key={`${item.requirement}-${index}`}>
                      <td className="px-3.5 py-2.5 text-zinc-200">{item.requirement}</td>
                      <td className="px-3.5 py-2.5">
                        <span
                          className={`rounded-md border px-1.5 py-0.5 text-xs ${
                            item.strength === "strong"
                              ? "border-emerald-700 bg-emerald-950/40 text-emerald-300"
                              : item.strength === "partial"
                                ? "border-amber-700 bg-amber-950/40 text-amber-300"
                                : "border-rose-700 bg-rose-950/40 text-rose-300"
                          }`}
                        >
                          {item.strength}
                        </span>
                      </td>
                      <td className="px-3.5 py-2.5 leading-relaxed text-zinc-300">
                        {item.proof || "No direct evidence"}
                      </td>
                      <td className="px-3.5 py-2.5 font-mono text-[11px] text-zinc-400">
                        {item.source_ids.join(", ") || "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {(analysis.gaps.length > 0 || analysis.positioning.length > 0) && (
            <div className="grid gap-5 md:grid-cols-2">
              <div>
                <h4 className="text-xs font-semibold uppercase text-zinc-300">Gaps</h4>
                <ul className="mt-2 space-y-1.5 text-sm text-zinc-300">
                  {analysis.gaps.map((gap) => (
                    <li key={gap} className="border-l-2 border-rose-700 pl-2">
                      {gap}
                    </li>
                  ))}
                </ul>
              </div>
              <div>
                <h4 className="text-xs font-semibold uppercase text-zinc-300">
                  Positioning
                </h4>
                <ul className="mt-2 space-y-1.5 text-sm text-zinc-300">
                  {analysis.positioning.map((item) => (
                    <li key={item} className="border-l-2 border-teal-800 pl-2">
                      {item}
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          )}
        </section>
      )}

      <section className="grid gap-4 px-4 py-5 sm:grid-cols-2 lg:px-6">
        <label className={label}>
          Job URL
          <input
            className={field}
            value={draft.job_url}
            onChange={(event) => onChange("job_url", event.target.value)}
          />
        </label>
        <label className={label}>
          Source
          <input
            className={field}
            value={draft.source}
            onChange={(event) => onChange("source", event.target.value)}
          />
        </label>
        <label className={label}>
          Location
          <input
            className={field}
            value={draft.location}
            onChange={(event) => onChange("location", event.target.value)}
          />
        </label>
        <label className={label}>
          Work mode
          <input
            className={field}
            value={draft.work_mode}
            onChange={(event) => onChange("work_mode", event.target.value)}
          />
        </label>
        <label className={label}>
          Compensation
          <input
            className={field}
            value={draft.compensation}
            onChange={(event) => onChange("compensation", event.target.value)}
          />
        </label>
        <label className={label}>
          Deadline
          <input
            className={field}
            type="date"
            value={draft.deadline}
            onChange={(event) => onChange("deadline", event.target.value)}
          />
        </label>
        <label className={`${label} sm:col-span-2`}>
          Next action
          <input
            className={field}
            value={draft.next_action}
            onChange={(event) => onChange("next_action", event.target.value)}
            placeholder="Submit application, find hiring manager, follow up"
          />
        </label>
      </section>

      <section className="grid gap-5 px-4 py-5 lg:grid-cols-2 lg:px-6">
        <label className={label}>
          Company context
          <textarea
            className={`${field} min-h-36 resize-y leading-relaxed`}
            value={draft.company_context}
            onChange={(event) => onChange("company_context", event.target.value)}
          />
        </label>
        <label className={label}>
          Why this role
          <textarea
            className={`${field} min-h-36 resize-y leading-relaxed`}
            value={draft.why_this_role}
            onChange={(event) => onChange("why_this_role", event.target.value)}
          />
        </label>
        <label className={`${label} lg:col-span-2`}>
          Notes
          <textarea
            className={`${field} min-h-28 resize-y leading-relaxed`}
            value={draft.notes}
            onChange={(event) => onChange("notes", event.target.value)}
          />
        </label>
      </section>

      <section className="px-4 py-5 lg:px-6">
        <label className={label}>
          Full job description
          <textarea
            className={`${field} min-h-[28rem] resize-y whitespace-pre-wrap font-mono text-sm leading-relaxed`}
            value={draft.jd_text}
            onChange={(event) => onChange("jd_text", event.target.value)}
          />
        </label>
      </section>

      <section className="px-4 py-5 lg:px-6">
        <JobPeople
          jobId={jobId}
          company={draft.company}
          role={draft.role}
          onChanged={onPeopleChanged}
        />
      </section>
    </div>
  );
}
