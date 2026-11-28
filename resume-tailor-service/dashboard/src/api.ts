// Same-origin API client. The service is local-only and unauthenticated, so
// requests are plain fetch with no Authorization header.

import type {
  ApplicationAnswerInput,
  FollowUpNudge,
  JobActivityInput,
  JobDecision,
  JobSummary,
  JobWorkspace,
  JobWorkspaceInput,
  Person,
  PersonInput,
  ResumeBank,
  TailoredResumeMeta,
  TailorResponse,
} from "./types";

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export async function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  return fetch(path, init);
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
export interface SearchOptions {
  presets: { id: string; label: string; stage: string; default_limit: number }[];
  tasks: { id: string; label: string }[];
  tools: string[];
}

export interface SearchUsage {
  jobs_used: number;
  requests_used: number;
  jobs_left: number;
  requests_left: number;
  configured: boolean;
  runs: { at: string; preset: string; fetched: number; new: number }[];
}

export interface SearchResult {
  fetched: number;
  new: { id: string; company: string; role: string }[];
  duplicates: string[];
  usage: SearchUsage;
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

export function getSearchOptions(): Promise<SearchOptions> {
  return jsonRequest("/api/search/presets", {}, "Failed to load search presets.");
}

export function getSearchUsage(): Promise<SearchUsage> {
  return jsonRequest("/api/search/usage", {}, "Failed to load search usage.");
}

export function runSearch(preset: string, limit: number, timeFrame: string): Promise<SearchResult> {
  return jsonRequest(
    "/api/search/run",
    { ...DASHBOARD_POST, body: JSON.stringify({ preset, limit, time_frame: timeFrame }) },
    "Search failed."
  );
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
