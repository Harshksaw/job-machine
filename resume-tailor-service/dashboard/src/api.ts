// Same-origin API client. The service is local-only and unauthenticated, so
// requests are plain fetch with no Authorization header.

import type { BatchFilter } from "./lib/batch";
import { formatApiDetail } from "./lib/agents";
import type {
  AdapterStatus,
  BatchPreview,
  LiveSnapshot,
  ApplicationAnswerInput,
  FollowUpNudge,
  JobActivityInput,
  JobDecision,
  JobSummary,
  JobWorkspace,
  JobWorkspaceInput,
  Manifest,
  Person,
  PersonInput,
  PipelineConfig,
  PipelineEnqueueResult,
  PipelineFunnel,
  PipelineRunDetail,
  PipelineRunSummary,
  PipelineStats,
  PipelineStep,
  PipelineVersion,
  PipelineWorkerStatus,
  ResumeBank,
  TailoredResumeMeta,
  TailorResponse,
  MonitorSnapshot,
  WatcherSnapshot,
  WordingEntry,
  WordingScope,
} from "./types";

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export const API_TOKEN_STORAGE_KEY = "jm:api-token";

export function getApiToken(): string {
  try {
    return window.localStorage.getItem(API_TOKEN_STORAGE_KEY) || "";
  } catch {
    return "";
  }
}

export function setApiToken(token: string): void {
  try {
    if (token.trim()) window.localStorage.setItem(API_TOKEN_STORAGE_KEY, token.trim());
    else window.localStorage.removeItem(API_TOKEN_STORAGE_KEY);
  } catch {
    /* ignore storage errors */
  }
}

export async function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const token = getApiToken();
  if (!token) return fetch(path, init);
  const headers = new Headers(init.headers);
  if (!headers.has("Authorization")) headers.set("Authorization", `Bearer ${token}`);
  return fetch(path, { ...init, headers });
}

async function errorMessage(res: Response, fallback: string): Promise<string> {
  try {
    const payload = (await res.json()) as { detail?: string };
    return typeof payload.detail === "string" ? payload.detail : fallback;
  } catch {
    return fallback;
  }
}

async function jsonRequest<T>(
  path: string,
  init: RequestInit = {},
  fallback = "Request failed."
): Promise<T> {
  const res = await apiFetch(path, init);
  if (!res.ok) {
    throw new ApiError(await errorMessage(res, fallback), res.status);
  }
  return (await res.json()) as T;
}

export async function fetchTailored(id: string): Promise<TailoredResumeMeta> {
  const res = await apiFetch(`/api/tailored/${encodeURIComponent(id)}`);
  if (!res.ok) {
    const msg =
      res.status === 404
        ? "Tailored resume not found."
        : res.status === 400
          ? "Invalid tailored resume id."
          : `Failed to load tailored resume (HTTP ${res.status}).`;
    throw new ApiError(msg, res.status);
  }
  return (await res.json()) as TailoredResumeMeta;
}

// The resume bank rarely changes across a session, so cache the in-flight
// promise once. A failed fetch resets the cache so it can be retried.
let bankPromise: Promise<ResumeBank> | null = null;

export function loadResumeBank(): Promise<ResumeBank> {
  if (!bankPromise) {
    bankPromise = (async () => {
      const res = await apiFetch("/api/resume-bank");
      if (!res.ok) {
        throw new ApiError(`Failed to load resume bank (HTTP ${res.status}).`, res.status);
      }
      return (await res.json()) as ResumeBank;
    })().catch((err) => {
      bankPromise = null;
      throw err;
    });
  }
  return bankPromise;
}

export async function listPeople(company?: string, jobId?: string): Promise<Person[]> {
  const params = new URLSearchParams();
  if (company) params.set("company", company);
  if (jobId) params.set("job_id", jobId);
  const query = params.toString();
  const res = await apiFetch(query ? `/api/people?${query}` : "/api/people");
  if (!res.ok) throw new ApiError(`Failed to load people (HTTP ${res.status}).`, res.status);
  return (await res.json()) as Person[];
}

export function listJobPeople(jobId: string): Promise<Person[]> {
  return jsonRequest<Person[]>(
    `/api/jobs/${encodeURIComponent(jobId)}/people`,
    {},
    "Failed to load people for this job."
  );
}

export function addJobPerson(jobId: string, body: PersonInput, session = "Inbox"): Promise<Person> {
  const query = session ? `?session=${encodeURIComponent(session)}` : "";
  return jsonRequest<Person>(
    `/api/jobs/${encodeURIComponent(jobId)}/people${query}`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
    "Failed to save this person on the job."
  );
}

async function writePerson(path: string, method: string, body: PersonInput): Promise<Person> {
  const res = await apiFetch(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new ApiError(`Failed to save person (HTTP ${res.status}).`, res.status);
  return (await res.json()) as Person;
}

export function createPerson(body: PersonInput): Promise<Person> {
  return writePerson("/api/people", "POST", body);
}

export function updatePerson(id: string, body: PersonInput): Promise<Person> {
  return writePerson(`/api/people/${encodeURIComponent(id)}`, "PUT", body);
}

export async function deletePerson(id: string): Promise<void> {
  const res = await apiFetch(`/api/people/${encodeURIComponent(id)}`, { method: "DELETE" });
  if (!res.ok) throw new ApiError(`Failed to delete person (HTTP ${res.status}).`, res.status);
}

export function listJobs(): Promise<JobSummary[]> {
  return jsonRequest<JobSummary[]>("/api/jobs", {}, "Failed to load job dossiers.");
}

export function listFollowUpNudges(): Promise<FollowUpNudge[]> {
  return jsonRequest<FollowUpNudge[]>(
    "/api/jobs/follow-ups",
    {},
    "Failed to load follow up queue."
  );
}

export interface ApplySheet {
  markdown: string;
  keywords_on_resume: string[];
  keywords_not_on_bank: string[];
}

export function getApplySheet(id: string): Promise<ApplySheet> {
  return jsonRequest<ApplySheet>(
    `/api/jobs/${encodeURIComponent(id)}/apply-sheet`,
    {},
    "Failed to load the apply sheet."
  );
}

export function getJob(id: string): Promise<JobWorkspace> {
  return jsonRequest<JobWorkspace>(
    `/api/jobs/${encodeURIComponent(id)}`,
    {},
    "Failed to load the job dossier."
  );
}

export function createJob(
  body: JobWorkspaceInput,
  session = ""
): Promise<JobWorkspace> {
  const query = session ? `?session=${encodeURIComponent(session)}` : "";
  return jsonRequest<JobWorkspace>(
    `/api/jobs${query}`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
    "Failed to create the job dossier."
  );
}

export function updateJob(
  id: string,
  body: JobWorkspaceInput,
  session = ""
): Promise<JobWorkspace> {
  const query = session ? `?session=${encodeURIComponent(session)}` : "";
  return jsonRequest<JobWorkspace>(
    `/api/jobs/${encodeURIComponent(id)}${query}`,
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
    "Failed to save the job dossier."
  );
}

export async function deleteJob(id: string): Promise<void> {
  const res = await apiFetch(`/api/jobs/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
  if (!res.ok) {
    throw new ApiError(
      await errorMessage(res, "Failed to delete the job dossier."),
      res.status
    );
  }
}

export function addJobActivity(
  id: string,
  body: JobActivityInput
): Promise<JobWorkspace> {
  return jsonRequest<JobWorkspace>(
    `/api/jobs/${encodeURIComponent(id)}/activity`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
    "Failed to add activity."
  );
}

export function restoreJobRevision(
  id: string,
  revisionId: string,
  session = ""
): Promise<JobWorkspace> {
  const query = session ? `?session=${encodeURIComponent(session)}` : "";
  return jsonRequest<JobWorkspace>(
    `/api/jobs/${encodeURIComponent(id)}/restore/${encodeURIComponent(revisionId)}${query}`,
    { method: "POST" },
    "Failed to restore the revision."
  );
}

export function generateJobKit(
  id: string,
  session = ""
): Promise<JobWorkspace> {
  const query = session ? `?session=${encodeURIComponent(session)}` : "";
  return jsonRequest<JobWorkspace>(
    `/api/jobs/${encodeURIComponent(id)}/generate-kit${query}`,
    { method: "POST" },
    "Failed to generate the application kit."
  );
}

export function tailorJob(
  job: JobWorkspace,
  session = ""
): Promise<TailorResponse> {
  return jsonRequest<TailorResponse>(
    "/tailor",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        jd_text: job.jd_text,
        company: job.company,
        role: job.role,
        job_url: job.job_url || null,
        job_id: job.id,
        session,
      }),
    },
    "Failed to tailor the resume."
  );
}

export function addApplicationAnswer(
  jobId: string,
  body: ApplicationAnswerInput,
  session = ""
): Promise<JobWorkspace> {
  const query = session ? `?session=${encodeURIComponent(session)}` : "";
  return jsonRequest<JobWorkspace>(
    `/api/jobs/${encodeURIComponent(jobId)}/answers${query}`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
    "Failed to add the application answer."
  );
}

export function generateApplicationAnswer(
  jobId: string,
  question: string,
  constraints: string,
  session = ""
): Promise<JobWorkspace> {
  return jsonRequest<JobWorkspace>(
    `/api/jobs/${encodeURIComponent(jobId)}/answers/generate`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, constraints, session }),
    },
    "Failed to draft the application answer."
  );
}

export function updateApplicationAnswer(
  jobId: string,
  answerId: string,
  body: ApplicationAnswerInput,
  session = ""
): Promise<JobWorkspace> {
  const query = session ? `?session=${encodeURIComponent(session)}` : "";
  return jsonRequest<JobWorkspace>(
    `/api/jobs/${encodeURIComponent(jobId)}/answers/${encodeURIComponent(answerId)}${query}`,
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
    "Failed to update the application answer."
  );
}

export async function deleteApplicationAnswer(
  jobId: string,
  answerId: string,
  session = ""
): Promise<void> {
  const query = session ? `?session=${encodeURIComponent(session)}` : "";
  const res = await apiFetch(
    `/api/jobs/${encodeURIComponent(jobId)}/answers/${encodeURIComponent(answerId)}${query}`,
    { method: "DELETE" }
  );
  if (!res.ok) {
    throw new ApiError(
      await errorMessage(res, "Failed to delete the application answer."),
      res.status
    );
  }
}

export function decideJob(
  jobId: string,
  decision: JobDecision,
  session = "Inbox"
): Promise<JobWorkspace> {
  return jsonRequest<JobWorkspace>(
    `/api/jobs/${encodeURIComponent(jobId)}/decision`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decision, session }),
    },
    "Failed to save the inbox decision."
  );
}

// Search tab. POSTs carry X-Job-Machine so a cross site page cannot trigger them.
export interface AgentOptions {
  // superseded_by is set when the orchestrator pipeline replaced the task (M7).
  tasks: { id: string; label: string; superseded_by?: string }[];
  tools: string[];
}

export interface AgentRun {
  log: string;
  started: string;
  tool: string;
  task: string;
  tail: string;
}

const DASHBOARD_POST = {
  method: "POST",
  headers: { "Content-Type": "application/json", "X-Job-Machine": "dashboard" },
};

export function getAgentOptions(): Promise<AgentOptions> {
  return jsonRequest("/api/agents/options", {}, "Failed to load the agent options.");
}

export function startAgent(
  tool: string,
  task: string,
  jobId?: string
): Promise<{ pid: number; log: string }> {
  return jsonRequest(
    "/api/agents/run",
    { ...DASHBOARD_POST, body: JSON.stringify({ tool, task, job_id: jobId ?? null }) },
    "Failed to start the agent."
  );
}

export function listAgentRuns(): Promise<AgentRun[]> {
  return jsonRequest("/api/agents/runs", {}, "Failed to load agent runs.");
}

export interface ResearchItem {
  id: string;
  preset: string;
  source: string;
  company: string;
  role: string;
  url: string;
  location: string;
  remote_scope: string;
  open_to_canada: boolean | null;
  hiring_label?: string;
  salary: string;
  posted: string;
  status: string;
  tracked_dossier: string | null;
}

export function listResearch(status = "new"): Promise<ResearchItem[]> {
  return jsonRequest(`/api/research?status=${encodeURIComponent(status)}`, {}, "Failed to load research.");
}

export function promoteResearch(id: string): Promise<{ dossier_id: string }> {
  return jsonRequest(`/api/research/${encodeURIComponent(id)}/promote`, { ...DASHBOARD_POST }, "Failed to promote.");
}

export function dismissResearch(id: string): Promise<{ ok: boolean }> {
  return jsonRequest(`/api/research/${encodeURIComponent(id)}/dismiss`, { ...DASHBOARD_POST }, "Failed to dismiss.");
}

export interface ToolWindow {
  used_pct: number | null;
  resets_at?: string | null;
  resets_text?: string | null;
}

export interface ToolLimit {
  plan?: string | null;
  five_hour?: ToolWindow | null;
  weekly?: ToolWindow | null;
  updated_at?: string | null;
}

export interface SystemStats {
  generated_at: string;
  totals: {
    dossiers: number;
    applied: number;
    responded: number;
    rejected: number;
    waiting: number;
    response_rate: number | null;
  };
  today?: {
    date: string;
    counts: Record<string, number>;
    items: { kind: string; company: string; role: string; title: string; at: string }[];
    runs: { completed: number; blocked: number; running: number; by_tool: Record<string, number> };
  } | null;
  by_status: Record<string, number>;
  by_source: { source: string; applied: number; responded: number; rejected: number; response_rate: number | null }[];
  by_fit: { fit: number; tracked: number; applied: number; responded: number; response_rate: number | null }[];
  weekly: { week: string; applied: number }[];
  backlog: { strong_unapplied: number; research_new: number };
  people: Record<string, number>;
  ai_usage: {
    generated_at: string | null;
    providers: {
      provider: string;
      day: number;
      week: number;
      calls_day: number;
      day_budget: number | null;
      week_budget: number | null;
    }[];
    agents?: {
      tool: string;
      status: "ok" | "blocked" | "idle";
      label: string;
      detail: string;
      at: string | null;
    }[];
    limits?: {
      codex?: ToolLimit | null;
      claude?: ToolLimit | null;
    };
  } | null;
  service: { started_at: string; database: string };
}

export interface ConnectionInfo {
  id: string;
  label: string;
  what: string;
}

export interface ConnectionResult {
  id: string;
  status: "ok" | "warn" | "fail";
  detail: string;
  ms: number;
}

export interface TelemetrySpan {
  name: string;
  kind: "request" | "call";
  status: number | null;
  duration_ms: number;
  started_at: string;
  error: boolean;
  trace_id: string;
}

export interface TelemetrySummary {
  enabled: boolean;
  service: string;
  exporter: string | null;
  buffered: number;
  buffer_size: number;
  since: string | null;
  routes: {
    name: string;
    kind: "request" | "call";
    count: number;
    errors: number;
    p50_ms: number;
    p95_ms: number;
    max_ms: number;
  }[];
  recent_errors: TelemetrySpan[];
  slowest: TelemetrySpan[];
}

export function getSystemStats(refresh = false): Promise<SystemStats> {
  return jsonRequest(`/api/system/stats${refresh ? "?refresh=true" : ""}`, {}, "Failed to load stats.");
}

export function saveClaudeUsage(text: string): Promise<ToolLimit> {
  return jsonRequest(
    "/api/system/claude-usage",
    {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Job-Machine": "dashboard" },
      body: JSON.stringify({ text }),
    },
    "Failed to parse Claude /usage output."
  );
}

export function listConnections(): Promise<ConnectionInfo[]> {
  return jsonRequest("/api/system/connections", {}, "Failed to load connections.");
}

export function checkConnection(id: string): Promise<ConnectionResult> {
  return jsonRequest(
    `/api/system/connections/${encodeURIComponent(id)}/check`,
    { ...DASHBOARD_POST },
    "Check failed."
  );
}

export function getTelemetry(): Promise<TelemetrySummary> {
  return jsonRequest("/api/system/telemetry", {}, "Failed to load telemetry.");
}

export interface Workflow {
  id: string;
  job_id: string;
  company: string;
  role: string;
  goal: "research" | "prepare";
  stage: string;
  tool: string;
  status: string;
  detail: string;
  updated: string;
  log?: string;
  quiet_minutes?: number;
  events: { at: string; stage: string; tool: string; detail: string }[];
}

export function startWorkflow(job_id: string, goal: Workflow["goal"], retry?: string): Promise<Workflow> {
  return jsonRequest("/api/workflows", { ...DASHBOARD_POST, body: JSON.stringify({ job_id, goal, retry }) });
}

export function listWorkflows(): Promise<Workflow[]> {
  return jsonRequest("/api/workflows");
}

export interface SessionEventRow {
  id: string;
  session: string;
  kind: string;
  title: string;
  detail: string;
  job_id: string | null;
  created_at: string;
}

export interface SessionSummaryRow {
  session: string;
  event_count: number;
  last_event_at: string;
  last_title?: string;
}

export function listSessions(): Promise<SessionSummaryRow[]> {
  return jsonRequest("/api/sessions", {}, "Failed to load sessions.");
}

export function listSessionEvents(limit = 30, session?: string): Promise<SessionEventRow[]> {
  const qs = new URLSearchParams({ limit: String(limit) });
  if (session) qs.set("session", session);
  return jsonRequest(`/api/sessions/events?${qs.toString()}`, {}, "Failed to load recent events.");
}

// Agents and models settings (/api/pipeline/*). Writes carry X-Job-Machine like the
// other dashboard writes. A rejected save keeps every validation line in `lines`.
export class PipelineError extends ApiError {
  lines: string[];
  constructor(lines: string[], status: number) {
    super(lines.join("; "), status);
    this.name = "PipelineError";
    this.lines = lines;
  }
}

async function pipelineRequest<T>(path: string, init: RequestInit, fallback: string): Promise<T> {
  const res = await apiFetch(path, init);
  if (!res.ok) {
    let lines: string[] = [];
    try {
      lines = formatApiDetail(((await res.json()) as { detail?: unknown }).detail);
    } catch {
      // not JSON; fall back below
    }
    throw new PipelineError(lines.length ? lines : [`${fallback} (HTTP ${res.status})`], res.status);
  }
  return (await res.json()) as T;
}

const DASHBOARD_WRITE = { "Content-Type": "application/json", "X-Job-Machine": "dashboard" };

export function getPipelineConfig(): Promise<PipelineConfig> {
  return pipelineRequest("/api/pipeline/config", {}, "Failed to load agent settings.");
}

export function savePipelineConfig(config: PipelineConfig): Promise<PipelineConfig> {
  return pipelineRequest(
    "/api/pipeline/config",
    { method: "PUT", headers: DASHBOARD_WRITE, body: JSON.stringify(config) },
    "Failed to save agent settings."
  );
}

export function listPipelineVersions(): Promise<PipelineVersion[]> {
  return pipelineRequest("/api/pipeline/config/versions", {}, "Failed to load version history.");
}

export function rollbackPipelineConfig(version: number): Promise<PipelineConfig> {
  return pipelineRequest(
    `/api/pipeline/config/rollback/${encodeURIComponent(String(version))}`,
    { method: "POST", headers: DASHBOARD_WRITE },
    "Rollback failed."
  );
}

export function resetPipelineConfig(): Promise<PipelineConfig> {
  return pipelineRequest(
    "/api/pipeline/config/reset",
    { method: "POST", headers: DASHBOARD_WRITE },
    "Reset failed."
  );
}

export function listPipelineAdapters(): Promise<AdapterStatus[]> {
  return pipelineRequest("/api/pipeline/adapters", {}, "Failed to load adapters.");
}

export function getPipelineLive(): Promise<LiveSnapshot> {
  return pipelineRequest("/api/pipeline/live", {}, "Failed to load the live board.");
}

export function listPipelineSteps(): Promise<PipelineStep[]> {
  return pipelineRequest("/api/pipeline/steps", {}, "Failed to load steps.");
}

export interface AdapterTestResponse {
  adapter: string;
  outcome: string;
  error: string;
  model: string;
  duration_ms: number;
  attempt_id: string;
}

export function testPipelineAdapter(name: string): Promise<AdapterTestResponse> {
  return pipelineRequest(
    `/api/pipeline/adapters/${encodeURIComponent(name)}/test`,
    { method: "POST", headers: DASHBOARD_WRITE },
    "Test failed."
  );
}

// Pipeline runs (M6). Runs only queue here; the worker pool executes them when
// PIPELINE_WORKERS > 0 on the service.
export function listPipelineRuns(
  params: { job_id?: string; pipeline?: string; status?: string; limit?: number } = {}
): Promise<PipelineRunSummary[]> {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") query.set(key, String(value));
  }
  const suffix = query.toString() ? `?${query}` : "";
  return pipelineRequest(`/api/pipeline/runs${suffix}`, {}, "Failed to load pipeline runs.");
}

export function getPipelineRun(id: string): Promise<PipelineRunDetail> {
  return pipelineRequest(`/api/pipeline/runs/${encodeURIComponent(id)}`, {}, "Failed to load the run.");
}

export function enqueuePipelineRuns(pipeline: string, jobIds: string[] = []): Promise<PipelineEnqueueResult> {
  return pipelineRequest(
    "/api/pipeline/runs",
    { method: "POST", headers: DASHBOARD_WRITE, body: JSON.stringify({ pipeline, job_ids: jobIds }) },
    "Failed to queue the run."
  );
}

export function previewPacketBatch(filter: BatchFilter): Promise<BatchPreview> {
  return pipelineRequest(
    "/api/pipeline/runs",
    { method: "POST", headers: DASHBOARD_WRITE, body: JSON.stringify({ pipeline: "packet", filter, dry_run: true }) },
    "Failed to preview the batch."
  );
}

/** Preview a hand picked list of dossiers (ticked on the treemap): which would queue, which already have a run. */
export function previewPacketJobs(jobIds: string[]): Promise<BatchPreview> {
  return pipelineRequest(
    "/api/pipeline/runs",
    { method: "POST", headers: DASHBOARD_WRITE, body: JSON.stringify({ pipeline: "packet", job_ids: jobIds, dry_run: true }) },
    "Failed to preview the batch."
  );
}

/** Queue packet runs for exactly these dossiers (the previewed list), not a fresh filter. */
export function enqueuePacketBatch(jobIds: string[]): Promise<PipelineEnqueueResult> {
  return enqueuePipelineRuns("packet", jobIds);
}

export function retryPipelineRun(id: string, step?: string): Promise<{ run: PipelineRunDetail; reset: string[] }> {
  return pipelineRequest(
    `/api/pipeline/runs/${encodeURIComponent(id)}/retry`,
    { method: "POST", headers: DASHBOARD_WRITE, body: JSON.stringify(step ? { step } : {}) },
    "Retry failed."
  );
}

export function cancelPipelineRun(id: string): Promise<{ run: PipelineRunDetail; killed: number }> {
  return pipelineRequest(
    `/api/pipeline/runs/${encodeURIComponent(id)}/cancel`,
    { method: "POST", headers: DASHBOARD_WRITE },
    "Cancel failed."
  );
}

export function getPipelineStats(since = ""): Promise<PipelineStats> {
  const suffix = since ? `?since=${encodeURIComponent(since)}` : "";
  return pipelineRequest(`/api/pipeline/stats${suffix}`, {}, "Failed to load pipeline stats.");
}

export function getPipelineWorker(): Promise<PipelineWorkerStatus> {
  return pipelineRequest("/api/pipeline/worker", {}, "Failed to load worker status.");
}

export function getPipelineFunnel(since = "", until = ""): Promise<PipelineFunnel> {
  const query = new URLSearchParams();
  if (since) query.set("since", since);
  if (until) query.set("until", until);
  const suffix = query.toString() ? `?${query}` : "";
  return pipelineRequest(`/api/pipeline/funnel${suffix}`, {}, "Failed to load the flow counts.");
}

// Outbox: email drafts reviewed on screen, sent with the token of the previewed content.
export interface MailLink {
  label: string;
  url: string;
}

export interface MailDraftInput {
  to: string[];
  subject: string;
  body: string;
  cc: string[];
  attachments: string[];
  links: MailLink[];
  job_id: string;
  person_id: string;
  note: string;
}

export interface MailDraft extends MailDraftInput {
  id: string;
  status: "draft" | "sent";
  created_at: string;
  updated_at: string;
  sent_at: string | null;
  gmail_id: string;
}

export interface MailPreview {
  to: string[];
  cc: string[];
  subject: string;
  body: string;
  links: MailLink[];
  attachments: { name: string; bytes: number }[];
  confirm_token: string;
  already_sent: boolean;
  sendable: boolean;
  draft_status: string;
  html: string;
}

export interface MailAttachment {
  name: string;
  path: string;
  bytes: number;
}

export interface MailStatus {
  state: Record<string, unknown>;
  runs: {
    id: string;
    status: string;
    terminal_reason?: string | null;
    created_at?: string;
  }[];
}

export interface MailEvent {
  id?: string;
  company?: string;
  outcome?: string;
  status?: string;
  subject?: string;
  from?: string;
  received_at?: string;
  created_at?: string;
}

export function getMailStatus(): Promise<MailStatus> {
  return pipelineRequest("/api/pipeline/mail/status", {}, "Failed to load mail status.");
}

export function listMailEvents(limit = 25): Promise<MailEvent[]> {
  return pipelineRequest(`/api/pipeline/mail/events?limit=${limit}`, {}, "Failed to load mail events.");
}

export function listMailDrafts(): Promise<MailDraft[]> {
  return pipelineRequest("/api/pipeline/mail/drafts", {}, "Failed to load email drafts.");
}

export function listMailAttachments(): Promise<MailAttachment[]> {
  return pipelineRequest("/api/pipeline/mail/attachments", {}, "Failed to load attachments.");
}

export function saveMailDraft(body: MailDraftInput, id?: string): Promise<MailDraft> {
  return pipelineRequest(
    id ? `/api/pipeline/mail/drafts/${encodeURIComponent(id)}` : "/api/pipeline/mail/drafts",
    { method: id ? "PUT" : "POST", headers: DASHBOARD_WRITE, body: JSON.stringify(body) },
    "Failed to save the draft.",
  );
}

export async function deleteMailDraft(id: string): Promise<void> {
  const res = await apiFetch(`/api/pipeline/mail/drafts/${encodeURIComponent(id)}`, {
    method: "DELETE",
    headers: DASHBOARD_WRITE,
  });
  if (!res.ok) throw new ApiError(await errorMessage(res, "Failed to delete the draft."), res.status);
}

export function previewMailDraft(id: string): Promise<MailPreview> {
  return pipelineRequest(
    `/api/pipeline/mail/drafts/${encodeURIComponent(id)}/preview`,
    { method: "POST", headers: DASHBOARD_WRITE },
    "Failed to preview the draft.",
  );
}

export function sendMailDraft(id: string, confirmToken: string): Promise<{ sent: boolean; gmail_id: string }> {
  return pipelineRequest(
    `/api/pipeline/mail/drafts/${encodeURIComponent(id)}/send`,
    { method: "POST", headers: DASHBOARD_WRITE, body: JSON.stringify({ confirm_token: confirmToken }) },
    "Failed to send the email.",
  );
}

export type WorkerState = "working" | "quiet" | "stalled" | "stopped" | "queued";

export interface WorkerRow {
  id: string;
  kind: "workflow" | "lane" | "file";
  name: string;
  state: WorkerState;
  quiet_seconds: number | null;
  log: string;
  log_size?: number;
  started?: string | null;
  updated?: string;
  job_id?: string;
  goal?: string;
  stage?: string;
  step?: number;
  steps?: number;
  tool?: string;
  status?: string;
  detail?: string;
  batches_today?: number;
  last_line?: string;
}

export interface WorkersSnapshot {
  slots: number;
  workflows: WorkerRow[];
  finished: WorkerRow[];
  lanes: WorkerRow[];
  logs: WorkerRow[];
  now: string;
}

export function getWorkers(): Promise<WorkersSnapshot> {
  return jsonRequest("/api/workers", {}, "Failed to load workers.");
}

export function getWorkerLog(kind: WorkerRow["kind"], name: string, lines = 200): Promise<{ lines: string[]; size: number; quiet_seconds: number | null }> {
  const qs = new URLSearchParams({ kind, name, lines: String(lines) });
  return jsonRequest(`/api/workers/log?${qs.toString()}`, {}, "Failed to load the log.");
}

export function stopWorker(id: string): Promise<Workflow> {
  return jsonRequest(`/api/workers/${id}/stop`, { ...DASHBOARD_POST }, "Failed to stop the worker.");
}

// Run profiles (/api/pipeline/profiles): saved recipes for a day's work. `plan` only
// logs a dry run; `run` follows the profile unless `dry_run` is passed.
export type RunProfileDoc = Record<string, unknown> & { name: string; version: number; dry_run: boolean; enabled: boolean };
export interface ProfileItem {
  id: string;
  stage: string;
  ref_kind: string;
  ref_id: string;
  company: string;
  role: string;
  decision: "selected" | "excluded" | "cap_reached";
  reason: string;
  outcome: string;
  detail: string;
  child_ref: string;
}
export interface ProfileRun {
  id: string;
  profile: string;
  profile_version: number;
  trigger: string;
  dry_run: boolean;
  status: string;
  stop_reason: string;
  created_at: string;
  summary: Record<string, { selected: number; excluded: number; cap_reached: number; reasons: Record<string, number> }>;
  counters: Record<string, number>;
  items?: ProfileItem[];
}

export function listRunProfiles(): Promise<RunProfileDoc[]> {
  return pipelineRequest("/api/pipeline/profiles", {}, "Failed to load run profiles.");
}

export function saveRunProfile(profile: RunProfileDoc): Promise<RunProfileDoc> {
  return pipelineRequest(
    `/api/pipeline/profiles/${encodeURIComponent(profile.name)}`,
    { method: "PUT", headers: DASHBOARD_WRITE, body: JSON.stringify(profile) },
    "Failed to save the profile."
  );
}

export function planRunProfile(name: string): Promise<ProfileRun> {
  return pipelineRequest(
    `/api/pipeline/profiles/${encodeURIComponent(name)}/plan`,
    { method: "POST", headers: DASHBOARD_WRITE },
    "Failed to plan the profile."
  );
}

export function startRunProfile(name: string, dryRun: boolean): Promise<ProfileRun> {
  return pipelineRequest(
    `/api/pipeline/profiles/${encodeURIComponent(name)}/runs`,
    { method: "POST", headers: DASHBOARD_WRITE, body: JSON.stringify({ dry_run: dryRun }) },
    "Failed to run the profile."
  );
}

export function listProfileRuns(profile = ""): Promise<ProfileRun[]> {
  const qs = new URLSearchParams({ profile, limit: "15" });
  return pipelineRequest(`/api/pipeline/profile-runs?${qs.toString()}`, {}, "Failed to load profile runs.");
}

// Gaps queue: what Harsh still types into a filled form before he submits it.
export type GapKind = "free_text" | "choice" | "personal" | "other";

export interface Gap {
  label: string;
  required: boolean;
  kind: GapKind;
  draft: string;
  source: "" | "answers" | "personal" | "standing";
  note: string;
  errors: string[];
}

export interface GapResumeStatus {
  kind: "canonical" | "tailored_approved" | "tailored_unapproved";
  resume_id: string | null;
  pages: number;
  approved: boolean;
}

export interface GapRow {
  job_id: string;
  company: string;
  role: string;
  fit: number | null;
  status: string;
  spaceId: string | null;
  space_closed: boolean;
  apply_url: string;
  next_action: string;
  handoff: { kind: "quick_fill" | "agent"; title: string; created_at: string; summary: string; captcha: boolean } | null;
  duplicate_of: string | null;
  resume_status?: GapResumeStatus;
  gaps: Gap[];
}

export interface GapsResponse {
  rows: GapRow[];
  dossiers: number;
  gaps: number;
  personal_blank: number;
}

export function listGaps(): Promise<GapsResponse> {
  return jsonRequest("/api/gaps", {}, "Failed to load the gaps queue.");
}

export function draftGap(jobId: string, question: string): Promise<{ draft: string; needs_user_input: boolean; note: string; errors: string[] }> {
  return jsonRequest(
    `/api/gaps/${encodeURIComponent(jobId)}/draft`,
    { ...DASHBOARD_POST, body: JSON.stringify({ question }) },
    "Failed to draft the answer."
  );
}

export function saveGapAnswer(jobId: string, question: string, answer: string): Promise<{ ok: boolean; errors: string[] }> {
  return jsonRequest(
    `/api/gaps/${encodeURIComponent(jobId)}/answer`,
    { ...DASHBOARD_POST, body: JSON.stringify({ question, answer }) },
    "Failed to save the answer."
  );
}

export function savePersonalAnswer(label: string, answer: string, jobId = ""): Promise<{ ok: boolean }> {
  return jsonRequest(
    "/api/gaps/personal",
    { ...DASHBOARD_POST, body: JSON.stringify({ label, answer, job_id: jobId }) },
    "Failed to save the personal answer."
  );
}

export function markGapApplied(jobId: string): Promise<{ ok: boolean; status: string }> {
  return jsonRequest(
    `/api/gaps/${encodeURIComponent(jobId)}/applied`,
    { ...DASHBOARD_POST, body: JSON.stringify({ confirm: true }) },
    "Failed to mark applied."
  );
}

export interface QuickFillResult {
  status: string;
  ats: string;
  spaceId?: number | null;
  url?: string;
  filled?: { label: string; field: string }[];
  blanks?: { label: string; reason: string; required?: boolean }[];
  questions?: { label: string; required?: boolean }[];
  errors?: string[];
  verified_count?: number;
  hallucinations?: string[];
  captcha?: boolean;
}

export function runQuickFill(jobId: string, session = "Dashboard quick fill"): Promise<QuickFillResult> {
  return jsonRequest(
    `/api/jobs/${encodeURIComponent(jobId)}/quick-fill`,
    { ...DASHBOARD_POST, body: JSON.stringify({ session }) },
    "Quick fill failed."
  );
}

export interface QuotaRow {
  provider: string;
  allowed: boolean;
  reason: string;
  rpm_used: number;
  rpm_limit: number | null;
  day_used: number;
  day_limit: number | null;
  day_tokens_in?: number;
  day_tokens_out?: number;
  month_used: number;
  month_limit: number | null;
  headroom_pct?: number;
  cooldown_seconds: number;
  cooldown_reason: string;
  unlimited: boolean;
}

export function getPipelineQuotas(): Promise<Record<string, QuotaRow>> {
  return pipelineRequest("/api/pipeline/quotas", {}, "Failed to load provider quotas.");
}

export function getWatcherStatus(): Promise<WatcherSnapshot> {
  return pipelineRequest("/api/pipeline/watcher", {}, "Failed to load watcher status.");
}

export function getMonitorSnapshot(): Promise<MonitorSnapshot> {
  return pipelineRequest("/api/pipeline/monitor", {}, "Failed to load mission control monitor.");
}

export function runWatcherCycle(dryRun = false, autoRefill = true): Promise<Record<string, unknown>> {
  return pipelineRequest(
    "/api/pipeline/watcher/run",
    { ...DASHBOARD_POST, body: JSON.stringify({ dry_run: dryRun, auto_refill: autoRefill }) },
    "Failed to run watcher cycle."
  );
}

export function listWordingFeedback(params?: {
  kind?: string;
  scope?: string;
  enabledOnly?: boolean;
}): Promise<WordingEntry[]> {
  const query = new URLSearchParams();
  if (params?.kind) query.set("kind", params.kind);
  if (params?.scope) query.set("scope", params.scope);
  if (params?.enabledOnly) query.set("enabled_only", "true");
  const suffix = query.toString() ? `?${query.toString()}` : "";
  return pipelineRequest(`/api/pipeline/wording${suffix}`, {}, "Failed to load wording feedback.");
}

export function addWordingRule(rule: string, scope: WordingScope, note = ""): Promise<WordingEntry> {
  return pipelineRequest(
    "/api/pipeline/wording/rules",
    { ...DASHBOARD_POST, body: JSON.stringify({ rule, scope, note, source: "user", enabled: true }) },
    "Failed to save wording rule."
  );
}

export function updateWordingEntry(
  id: string,
  patch: { enabled?: boolean; rule?: string; note?: string; scope?: WordingScope }
): Promise<WordingEntry> {
  return pipelineRequest(
    `/api/pipeline/wording/${encodeURIComponent(id)}`,
    {
      method: "PATCH",
      headers: DASHBOARD_WRITE,
      body: JSON.stringify(patch),
    },
    "Failed to update wording entry."
  );
}

export function deleteWordingEntry(id: string): Promise<void> {
  return apiFetch(`/api/pipeline/wording/${encodeURIComponent(id)}`, {
    method: "DELETE",
    headers: DASHBOARD_WRITE,
  }).then(async (res) => {
    if (!res.ok) throw new ApiError(await errorMessage(res, "Failed to delete wording entry."), res.status);
  });
}

export function synthesizeWordingRules(): Promise<{ proposed: WordingEntry[] }> {
  return pipelineRequest(
    "/api/pipeline/wording/synthesize",
    { ...DASHBOARD_POST, body: "{}" },
    "Failed to synthesize wording rules."
  );
}

export interface QuarantineRow {
  job_id: string;
  reason: string;
  at: string;
  until: number;
  seconds_left: number;
}

export interface ReconcileAction {
  kind: string;
  job_id?: string;
  run_id?: string;
  company?: string;
  role?: string;
  step?: string;
  reason?: string;
  count?: number;
  dry_run?: boolean;
}

export interface ReconcileReport {
  at: string;
  dry_run: boolean;
  workers: number;
  active_packet_runs: number;
  free_slots: number;
  healthy_adapter: boolean;
  actions: ReconcileAction[];
  quarantined_count: number;
}

export interface ReconcilerStatus {
  enabled: boolean;
  interval_seconds: number;
  last: ReconcileReport | null;
  quarantines: QuarantineRow[];
}

export function getReconcilerStatus(): Promise<ReconcilerStatus> {
  return pipelineRequest("/api/pipeline/reconciler", {}, "Failed to load reconciler status.");
}

export function triggerReconciler(dryRun = false, autoRefill = true): Promise<ReconcileReport> {
  return pipelineRequest(
    "/api/pipeline/reconciler/run",
    { method: "POST", headers: DASHBOARD_WRITE, body: JSON.stringify({ dry_run: dryRun, auto_refill: autoRefill }) },
    "Failed to run reconciler."
  );
}

export function clearQuarantine(jobId: string): Promise<{ cleared: boolean; job_id: string }> {
  return pipelineRequest(
    `/api/pipeline/reconciler/quarantine/${encodeURIComponent(jobId)}`,
    { method: "DELETE", headers: DASHBOARD_WRITE },
    "Failed to clear quarantine."
  );
}

// ---------------------------------------------------------------------------
// Overleaf-style tailored resume editor & verification API
// ---------------------------------------------------------------------------

export interface TailoredAtsChecks {
  has_text: boolean;
  no_bitmap_garble: boolean;
  has_email: boolean;
  has_phone: boolean;
  has_name: boolean;
}

export interface TailoredVerification {
  pages: number;
  one_page_ok: boolean;
  ats_ok: boolean;
  ats_checks: TailoredAtsChecks;
  extracted_text: string;
  untraceable_warnings: string[];
  jd_matched: string[];
  jd_total: number;
  pdf_sha256: string;
}

export interface TailoredDiffItem {
  id: string;
  original: string;
  current: string;
}

export interface TailoredWorkspace {
  resume_id: string;
  meta: TailoredResumeMeta;
  tex: string;
  verification: TailoredVerification;
  diffs: TailoredDiffItem[];
}

export interface LatexCompileError {
  line: number | null;
  message: string;
}

export interface BulletVariation {
  text: string;
  valid: boolean;
  untraceable: string[];
}

export class TailoredCompileError extends Error {
  errors: LatexCompileError[];
  constructor(message: string, errors: LatexCompileError[]) {
    super(message);
    this.name = "TailoredCompileError";
    this.errors = errors;
  }
}

async function parseCompileErrors(res: Response, fallback: string): Promise<TailoredCompileError> {
  try {
    const body = (await res.json()) as { detail?: unknown };
    const detail = body.detail;
    if (detail && typeof detail === "object" && "errors" in detail && Array.isArray((detail as { errors: unknown[] }).errors)) {
      const errs = (detail as { errors: unknown[] }).errors.map((e) =>
        typeof e === "string"
          ? { line: null, message: e }
          : (e as LatexCompileError)
      );
      return new TailoredCompileError(errs.map((e) => e.message).join("; ") || fallback, errs);
    }
    if (typeof detail === "string") {
      return new TailoredCompileError(detail, [{ line: null, message: detail }]);
    }
  } catch {
    /* ignore parse error */
  }
  return new TailoredCompileError(fallback, [{ line: null, message: fallback }]);
}

export function getTailoredWorkspace(id: string): Promise<TailoredWorkspace> {
  return jsonRequest<TailoredWorkspace>(
    `/api/tailored/${encodeURIComponent(id)}/workspace`,
    {},
    "Failed to load resume editor workspace."
  );
}

export async function saveTailoredManifest(
  id: string,
  manifest: Manifest,
  autoFit = true
): Promise<TailoredWorkspace> {
  const res = await apiFetch(`/api/tailored/${encodeURIComponent(id)}/manifest`, {
    method: "PUT",
    headers: DASHBOARD_WRITE,
    body: JSON.stringify({ manifest, auto_fit: autoFit }),
  });
  if (!res.ok) throw await parseCompileErrors(res, "Failed to compile manifest.");
  return (await res.json()) as TailoredWorkspace;
}

export async function saveTailoredTex(id: string, tex: string): Promise<TailoredWorkspace> {
  const res = await apiFetch(`/api/tailored/${encodeURIComponent(id)}/tex`, {
    method: "PUT",
    headers: DASHBOARD_WRITE,
    body: JSON.stringify({ tex }),
  });
  if (!res.ok) throw await parseCompileErrors(res, "LaTeX compile failed.");
  return (await res.json()) as TailoredWorkspace;
}

export function suggestTailoredVariations(
  id: string,
  targetId: string,
  currentText: string,
  instruction = ""
): Promise<{ target_id: string; original: string; variations: BulletVariation[] }> {
  return jsonRequest(
    `/api/tailored/${encodeURIComponent(id)}/variations`,
    {
      method: "POST",
      headers: DASHBOARD_WRITE,
      body: JSON.stringify({ target_id: targetId, current_text: currentText, instruction }),
    },
    "Failed to generate variations."
  );
}

export function approveTailoredResume(
  id: string,
  jobId?: string
): Promise<TailoredWorkspace> {
  return jsonRequest<TailoredWorkspace>(
    `/api/tailored/${encodeURIComponent(id)}/approve`,
    {
      method: "POST",
      headers: DASHBOARD_WRITE,
      body: JSON.stringify({ job_id: jobId || null, session: "dashboard" }),
    },
    "Failed to approve tailored resume."
  );
}

export async function downloadOverleafZip(id: string): Promise<void> {
  const res = await apiFetch(`/api/tailored/${encodeURIComponent(id)}/overleaf.zip`);
  if (!res.ok) {
    throw new ApiError(await errorMessage(res, "Failed to download Overleaf zip."), res.status);
  }
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${id}-overleaf.zip`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
