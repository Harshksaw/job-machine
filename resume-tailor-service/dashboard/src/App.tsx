import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity as ActivityIcon,
  Cpu,
  BriefcaseBusiness,
  Columns3,
  Eye,
  EyeOff,
  Gauge,
  GitFork,
  Inbox as InboxIcon,
  List,
  ListChecks,
  Radio,
  RefreshCw,
  Search as SearchIcon,
  Settings as SettingsIcon,
  Users,
  Workflow,
  type LucideIcon,
} from "lucide-react";
import type { JobSummary, Person } from "./types";
import { getWorkers, listGaps, listJobs, listPeople, type WorkersSnapshot } from "./api";
import { inInboxQueue } from "./lib/jobs";
import Board from "./components/Board";
import People from "./components/People";
import JobWorkspace from "./components/JobWorkspace";
import Inbox from "./components/Inbox";
import Search from "./components/Search";
import Settings from "./components/Settings";
import Pipeline from "./components/Pipeline";
import Flow from "./components/Flow";
import Activity from "./components/Activity";
import Workers from "./components/Workers";
import Monitor from "./components/Monitor";
import Gaps from "./components/Gaps";
import { toggleIds } from "./lib/selection";

type View = "inbox" | "gaps" | "workspace" | "board" | "people" | "search" | "pipeline" | "flow" | "activity" | "workers" | "monitor" | "settings";
type NavGroup = "inbox" | "gaps" | "jobs" | "people" | "search" | "automation" | "activity" | "monitor" | "settings";

const CLOSED = new Set(["rejected", "skipped", "archived"]);

function viewFromHash(): View {
  const head = window.location.hash.replace(/^#/, "").split("/")[0];
  return head === "gaps" ||
    head === "workspace" ||
    head === "board" ||
    head === "people" ||
    head === "search" ||
    head === "pipeline" ||
    head === "flow" ||
    head === "activity" ||
    head === "workers" ||
    head === "monitor" ||
    head === "settings"
    ? head
    : "inbox";
}

function groupForView(view: View): NavGroup {
  if (view === "workspace" || view === "board") return "jobs";
  if (view === "pipeline" || view === "flow") return "automation";
  if (view === "workers") return "activity";
  return view;
}

export default function App() {
  const [view, setView] = useState<View>(viewFromHash);
  const [jobs, setJobs] = useState<JobSummary[]>([]);
  const [people, setPeople] = useState<Person[]>([]);
  const [gapCount, setGapCount] = useState(0);
  const [workersSnap, setWorkersSnap] = useState<WorkersSnapshot | null>(null);
  const [workspaceFocusId, setWorkspaceFocusId] = useState<string | null>(null);
  const [workspaceFocusTab, setWorkspaceFocusTab] = useState<"overview" | "resume" | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [hideSecondary, setHideSecondary] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem("jm:hide-secondary") === "1";
    } catch {
      return false;
    }
  });
  // Dossiers ticked on the Flow treemap, queued from the Pipeline tab.
  const [batchIds, setBatchIds] = useState<string[]>([]);

  useEffect(() => {
    document.body.classList.toggle("jm-hide-secondary", hideSecondary);
    try {
      window.localStorage.setItem("jm:hide-secondary", hideSecondary ? "1" : "0");
    } catch {
      /* ignore storage errors */
    }
  }, [hideSecondary]);

  const loadJobs = useCallback(async () => {
    try {
      setJobs(await listJobs());
    } catch {
      /* the views surface their own load errors */
    }
  }, []);

  const loadPeople = useCallback(async () => {
    try {
      setPeople(await listPeople());
    } catch {
      /* the People view shows an empty state */
    }
  }, []);

  const loadStatus = useCallback(async () => {
    try {
      const [g, w] = await Promise.all([listGaps(), getWorkers()]);
      setGapCount(g.gaps);
      setWorkersSnap(w);
    } catch {
      /* individual views show errors */
    }
  }, []);

  const refreshAll = useCallback(async () => {
    setRefreshing(true);
    await Promise.all([loadJobs(), loadPeople(), loadStatus()]);
    setRefreshing(false);
  }, [loadJobs, loadPeople, loadStatus]);

  useEffect(() => {
    const onHash = () => setView(viewFromHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  useEffect(() => {
    void refreshAll();
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") {
        void loadJobs();
        void loadStatus();
      }
    }, 60_000);
    return () => window.clearInterval(timer);
  }, [refreshAll, loadJobs, loadStatus]);

  const go = useCallback((next: View) => {
    setView(next);
    if (viewFromHash() !== next || !window.location.hash) {
      window.history.pushState(null, "", `#${next}`);
    }
  }, []);

  const openDossier = useCallback(
    (jobId: string, initialTab?: "overview" | "resume") => {
      setWorkspaceFocusId(jobId);
      setWorkspaceFocusTab(initialTab ?? null);
      go("workspace");
    },
    [go]
  );

  const consumeWorkspaceFocus = useCallback(() => {
    setWorkspaceFocusId(null);
    setWorkspaceFocusTab(null);
  }, []);

  const companies = useMemo(
    () => Array.from(new Set(jobs.map((job) => job.company).filter(Boolean))).sort(),
    [jobs]
  );

  const counts = useMemo(
    () => ({
      inbox: jobs.filter((job) => inInboxQueue(job, "needs-you")).length,
      jobs: jobs.filter((job) => !CLOSED.has(job.status)).length,
      people: people.filter((person) => person.status === "queued").length,
    }),
    [jobs, people]
  );

  const activeGroup = groupForView(view);

  const activeWorkers = workersSnap?.workflows.filter((w) => w.status === "running").length ?? 0;
  const stalledWorkers = workersSnap?.workflows.filter((w) => w.state === "stalled").length ?? 0;

  const navItems: {
    group: NavGroup;
    target: View;
    label: string;
    icon: LucideIcon;
    count: number;
  }[] = [
    { group: "inbox", target: "inbox", label: "Inbox", icon: InboxIcon, count: counts.inbox },
    { group: "gaps", target: "gaps", label: "Gaps", icon: ListChecks, count: gapCount },
    { group: "jobs", target: "workspace", label: "Jobs", icon: BriefcaseBusiness, count: counts.jobs },
    { group: "people", target: "people", label: "People", icon: Users, count: counts.people },
    { group: "search", target: "search", label: "Discover", icon: SearchIcon, count: 0 },
    { group: "automation", target: "pipeline", label: "Automation", icon: Workflow, count: 0 },
    { group: "monitor", target: "monitor", label: "Monitor", icon: Gauge, count: activeWorkers },
    { group: "activity", target: "activity", label: "Activity", icon: Radio, count: 0 },
  ];

  return (
    <div className="flex h-full flex-col bg-canvas text-ink">
      <a href="#content" className="skip-link">
        Skip to content
      </a>

      <header className="flex h-14 shrink-0 items-center gap-3 border-b border-zinc-700/80 bg-surface px-4 lg:px-6 shadow-sm">
        <button
          type="button"
          onClick={() => go("inbox")}
          className="flex shrink-0 items-center gap-2.5 text-left rounded-md p-1 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-teal-400"
        >
          <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-teal-600 text-white shadow-sm">
            <BriefcaseBusiness className="h-4 w-4" aria-hidden />
          </span>
          <span className="text-sm font-bold tracking-tight text-white hidden sm:inline">
            Job Machine
          </span>
        </button>

        <nav
          aria-label="Primary"
          className="flex min-w-0 flex-1 items-center overflow-x-auto rounded-lg border border-zinc-700 bg-zinc-950/70 p-1 divide-x divide-zinc-700/80 shadow-sm"
        >
          {navItems.map((item) => {
            const Icon = item.icon;
            const active = activeGroup === item.group;
            return (
              <button
                key={item.group}
                type="button"
                onClick={() => go(item.target)}
                aria-current={active ? "page" : undefined}
                className="jm-nav-tab h-8.5 px-3 text-xs sm:text-sm"
              >
                <Icon
                  className={`h-4 w-4 shrink-0 ${active ? "text-teal-300" : "text-zinc-400"}`}
                  aria-hidden
                />
                <span className="font-medium">{item.label}</span>
                {item.count > 0 && (
                  <span
                    className={`rounded-full px-2 py-0.5 text-xs font-semibold leading-none tabular-nums border ${
                      item.group === "gaps"
                        ? "bg-amber-950 text-amber-200 border-amber-600 shadow-sm"
                        : item.group === "inbox" || item.group === "people"
                          ? "bg-teal-950 text-teal-200 border-teal-600 shadow-sm"
                          : "jm-secondary bg-zinc-800 text-zinc-200 border-zinc-600"
                    }`}
                  >
                    {item.count}
                  </span>
                )}
              </button>
            );
          })}
        </nav>

        <div className="flex shrink-0 items-center gap-2">
          {activeGroup === "jobs" && (
            <div
              role="group"
              aria-label="Jobs view mode"
              className="hidden items-center rounded-lg border border-zinc-700 bg-zinc-950/70 p-1 divide-x divide-zinc-700 sm:flex shadow-sm"
            >
              <button
                type="button"
                onClick={() => go("workspace")}
                aria-pressed={view === "workspace"}
                className="jm-tab h-8 px-2.5 text-xs"
              >
                <List className="h-3.5 w-3.5" aria-hidden />
                List
              </button>
              <button
                type="button"
                onClick={() => go("board")}
                aria-pressed={view === "board"}
                className="jm-tab h-8 px-2.5 text-xs"
              >
                <Columns3 className="h-3.5 w-3.5" aria-hidden />
                Board
              </button>
            </div>
          )}

          {activeGroup === "automation" && (
            <div
              role="group"
              aria-label="Automation view mode"
              className="hidden items-center rounded-lg border border-zinc-700 bg-zinc-950/70 p-1 divide-x divide-zinc-700 sm:flex shadow-sm"
            >
              <button
                type="button"
                onClick={() => go("pipeline")}
                aria-pressed={view === "pipeline"}
                className="jm-tab h-8 px-2.5 text-xs"
              >
                <Workflow className="h-3.5 w-3.5" aria-hidden />
                Runs
              </button>
              <button
                type="button"
                onClick={() => go("flow")}
                aria-pressed={view === "flow"}
                className="jm-tab h-8 px-2.5 text-xs"
              >
                <GitFork className="h-3.5 w-3.5" aria-hidden />
                Flow
              </button>
            </div>
          )}

          {activeGroup === "activity" && (
            <div
              role="group"
              aria-label="Activity view mode"
              className="hidden items-center rounded-lg border border-zinc-700 bg-zinc-950/70 p-1 divide-x divide-zinc-700 sm:flex shadow-sm"
            >
              <button
                type="button"
                onClick={() => go("activity")}
                aria-pressed={view === "activity"}
                className="jm-tab h-8 px-2.5 text-xs"
              >
                <ActivityIcon className="h-3.5 w-3.5" aria-hidden />
                Feed
              </button>
              <button
                type="button"
                onClick={() => go("workers")}
                aria-pressed={view === "workers"}
                className="jm-tab h-8 px-2.5 text-xs"
              >
                <Cpu className="h-3.5 w-3.5" aria-hidden />
                Workers
              </button>
            </div>
          )}

          {workersSnap && (activeWorkers > 0 || stalledWorkers > 0) && (
            <button
              type="button"
              onClick={() => go("workers")}
              className={`hidden h-8.5 items-center gap-1.5 rounded-lg border px-2.5 text-xs font-medium lg:inline-flex ${
                stalledWorkers > 0
                  ? "border-rose-600 bg-rose-950/60 text-rose-200"
                  : "border-emerald-700/70 bg-emerald-950/40 text-emerald-200"
              }`}
              title="Open Workers monitor"
            >
              <span
                className={`h-2 w-2 rounded-full ${stalledWorkers > 0 ? "bg-rose-400" : "bg-emerald-400 animate-pulse"}`}
                aria-hidden
              />
              {stalledWorkers > 0 ? `${stalledWorkers} stalled` : `${activeWorkers} running`}
            </button>
          )}

          <button
            type="button"
            onClick={() => setHideSecondary((v) => !v)}
            aria-pressed={hideSecondary}
            title={hideSecondary ? "Show secondary details" : "Hide secondary details"}
            className={`jm-btn h-8.5 rounded-lg border px-3 text-xs ${
              hideSecondary
                ? "border-teal-600 bg-teal-950/80 text-teal-200 font-semibold"
                : "border-zinc-700 bg-zinc-900 text-zinc-200 hover:border-zinc-500 hover:bg-zinc-800 hover:text-white"
            }`}
          >
            {hideSecondary ? (
              <EyeOff className="h-3.5 w-3.5 text-teal-300" aria-hidden />
            ) : (
              <Eye className="h-3.5 w-3.5 text-zinc-400" aria-hidden />
            )}
            <span className="hidden sm:inline">
              {hideSecondary ? "Minimal" : "Hide extra"}
            </span>
          </button>

          <button
            type="button"
            onClick={() => void refreshAll()}
            className="jm-btn h-8.5 rounded-lg border border-zinc-700 bg-zinc-900 px-2.5 text-xs text-zinc-200 hover:border-zinc-500 hover:bg-zinc-800 hover:text-white"
            title="Refresh jobs and contacts"
            aria-label="Refresh"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin text-teal-300" : "text-zinc-400"}`} aria-hidden />
            <span className="jm-secondary hidden tabular-nums md:inline font-semibold text-zinc-200">{jobs.length}</span>
          </button>

          <button
            type="button"
            onClick={() => go("settings")}
            aria-current={activeGroup === "settings" ? "page" : undefined}
            className={`jm-btn h-8.5 rounded-lg border px-3 text-xs transition-colors ${
              activeGroup === "settings"
                ? "border-zinc-500 bg-zinc-800 text-white font-semibold ring-1 ring-zinc-500"
                : "border-zinc-700 bg-zinc-900 text-zinc-300 hover:border-zinc-500 hover:bg-zinc-800 hover:text-white"
            }`}
            aria-label="Settings"
          >
            <SettingsIcon
              className={`h-4 w-4 ${activeGroup === "settings" ? "text-teal-300" : "text-zinc-400"}`}
              aria-hidden
            />
            <span className="hidden md:inline font-medium">Settings</span>
          </button>
        </div>
      </header>

      <main id="content" tabIndex={-1} className="min-h-0 flex-1 overflow-hidden p-3 lg:p-4">
        {view === "inbox" ? (
          <Inbox
            onOpenDossier={openDossier}
            onPeopleChanged={() => void refreshAll()}
            onJobsChanged={() => void loadJobs()}
          />
        ) : view === "gaps" ? (
          <Gaps onOpenDossier={openDossier} onJobsChanged={() => void loadJobs()} />
        ) : view === "workspace" ? (
          <JobWorkspace
            focusJobId={workspaceFocusId}
            focusTab={workspaceFocusTab}
            onFocusConsumed={consumeWorkspaceFocus}
            onPeopleChanged={() => void refreshAll()}
          />
        ) : view === "board" ? (
          <Board jobs={jobs} onOpen={openDossier} />
        ) : view === "search" ? (
          <Search onJobsChanged={() => void loadJobs()} onOpenDossier={openDossier} />
        ) : view === "pipeline" ? (
          <Pipeline batchIds={batchIds} onClearBatch={() => setBatchIds([])} />
        ) : view === "flow" ? (
          <Flow
            onOpenDossier={openDossier}
            selected={batchIds}
            onToggle={(ids) => setBatchIds((current) => toggleIds(current, ids))}
          />
        ) : view === "activity" ? (
          <Activity onOpenDossier={openDossier} onOpenPipeline={() => go("pipeline")} />
        ) : view === "workers" ? (
          <Workers onOpenDossier={openDossier} />
        ) : view === "monitor" ? (
          <Monitor onOpenDossier={openDossier} onOpenPipeline={() => go("pipeline")} />
        ) : view === "settings" ? (
          <Settings />
        ) : (
          <div className="h-full overflow-y-auto">
            <People people={people} companies={companies} onChanged={() => void refreshAll()} />
          </div>
        )}
      </main>
    </div>
  );
}
