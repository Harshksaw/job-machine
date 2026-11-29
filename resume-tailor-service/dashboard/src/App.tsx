import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity as ActivityIcon,
  Cpu,
  BriefcaseBusiness,
  Columns3,
  Eye,
  EyeOff,
  GitFork,
  Inbox as InboxIcon,
  List,
  Radio,
  RefreshCw,
  Search as SearchIcon,
  Settings as SettingsIcon,
  Users,
  Workflow,
  type LucideIcon,
} from "lucide-react";
import type { JobSummary, Person } from "./types";
import { listJobs, listPeople } from "./api";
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
import { toggleIds } from "./lib/selection";

type View = "inbox" | "workspace" | "board" | "people" | "search" | "pipeline" | "flow" | "activity" | "workers" | "settings";
type NavGroup = "inbox" | "jobs" | "people" | "search" | "automation" | "activity" | "settings";

const CLOSED = new Set(["rejected", "skipped", "archived"]);

function viewFromHash(): View {
  const head = window.location.hash.replace(/^#/, "").split("/")[0];
  return head === "workspace" ||
    head === "board" ||
    head === "people" ||
    head === "search" ||
    head === "pipeline" ||
    head === "flow" ||
    head === "activity" ||
    head === "workers" ||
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
  const [workspaceFocusId, setWorkspaceFocusId] = useState<string | null>(null);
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

  const refreshAll = useCallback(async () => {
    setRefreshing(true);
    await Promise.all([loadJobs(), loadPeople()]);
    setRefreshing(false);
  }, [loadJobs, loadPeople]);

  useEffect(() => {
    const onHash = () => setView(viewFromHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  useEffect(() => {
    void refreshAll();
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void loadJobs();
    }, 60_000);
    return () => window.clearInterval(timer);
  }, [refreshAll, loadJobs]);

  const go = useCallback((next: View) => {
    setView(next);
    if (viewFromHash() !== next || !window.location.hash) {
      window.history.pushState(null, "", `#${next}`);
    }
  }, []);

  const openDossier = useCallback(
    (jobId: string) => {
      setWorkspaceFocusId(jobId);
      go("workspace");
    },
    [go]
  );

  const consumeWorkspaceFocus = useCallback(() => setWorkspaceFocusId(null), []);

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

  const navItems: {
    group: NavGroup;
    target: View;
    label: string;
    icon: LucideIcon;
    count: number;
  }[] = [
    { group: "inbox", target: "inbox", label: "Inbox", icon: InboxIcon, count: counts.inbox },
    { group: "jobs", target: "workspace", label: "Jobs", icon: BriefcaseBusiness, count: counts.jobs },
    { group: "people", target: "people", label: "People", icon: Users, count: counts.people },
    { group: "search", target: "search", label: "Discover", icon: SearchIcon, count: 0 },
    { group: "automation", target: "pipeline", label: "Automation", icon: Workflow, count: 0 },
    { group: "activity", target: "activity", label: "Activity", icon: Radio, count: 0 },
  ];

  return (
    <div className="flex h-full flex-col bg-canvas text-ink">
      <a href="#content" className="skip-link">
        Skip to content
      </a>

      <header className="flex shrink-0 items-center gap-4 border-b border-zinc-700 bg-surface px-4 lg:px-6">
        <button
          type="button"
          onClick={() => go("inbox")}
          className="flex shrink-0 items-center gap-2.5 py-2.5 text-left"
        >
          <span className="flex h-7 w-7 items-center justify-center rounded-md bg-teal-600 text-white">
            <BriefcaseBusiness className="h-3.5 w-3.5" aria-hidden />
          </span>
          <span className="text-sm font-semibold tracking-tight text-zinc-50">
            Job Machine
          </span>
        </button>

        <nav
          aria-label="Primary"
          className="flex min-w-0 flex-1 items-center gap-1 overflow-x-auto"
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
                className="jm-nav-tab py-3"
              >
                <Icon
                  className={`h-4 w-4 ${active ? "text-teal-300" : "text-zinc-400"}`}
                  aria-hidden
                />
                <span>{item.label}</span>
                {item.count > 0 && (
                  <span
                    className={`rounded-full px-1.5 py-0.5 text-[11px] font-medium leading-none tabular-nums ${
                      item.group === "inbox" || item.group === "people"
                        ? "bg-teal-950 text-teal-200 ring-1 ring-inset ring-teal-700"
                        : "jm-secondary bg-zinc-800 text-zinc-200"
                    }`}
                  >
                    {item.count}
                  </span>
                )}
              </button>
            );
          })}
        </nav>

        <div className="flex shrink-0 items-center gap-1.5">
          {activeGroup === "jobs" && (
            <div
              role="group"
              aria-label="Jobs view mode"
              className="hidden items-center gap-0.5 rounded-md border border-zinc-700 bg-zinc-900 p-0.5 sm:flex"
            >
              <button
                type="button"
                onClick={() => go("workspace")}
                aria-pressed={view === "workspace"}
                className="jm-tab h-7 px-2 text-xs"
              >
                <List className="h-3.5 w-3.5" aria-hidden />
                List
              </button>
              <button
                type="button"
                onClick={() => go("board")}
                aria-pressed={view === "board"}
                className="jm-tab h-7 px-2 text-xs"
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
              className="hidden items-center gap-0.5 rounded-md border border-zinc-700 bg-zinc-900 p-0.5 sm:flex"
            >
              <button
                type="button"
                onClick={() => go("pipeline")}
                aria-pressed={view === "pipeline"}
                className="jm-tab h-7 px-2 text-xs"
              >
                <Workflow className="h-3.5 w-3.5" aria-hidden />
                Runs
              </button>
              <button
                type="button"
                onClick={() => go("flow")}
                aria-pressed={view === "flow"}
                className="jm-tab h-7 px-2 text-xs"
              >
                <GitFork className="h-3.5 w-3.5" aria-hidden />
                Flow
              </button>
              <button
                type="button"
                onClick={() => go("activity")}
                aria-pressed={view === "activity"}
                className="jm-tab h-7 px-2 text-xs"
              >
                <ActivityIcon className="h-3.5 w-3.5" aria-hidden />
                Activity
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

          <button
            type="button"
            onClick={() => setHideSecondary((v) => !v)}
            aria-pressed={hideSecondary}
            title={hideSecondary ? "Show secondary details" : "Hide secondary details"}
            className={`jm-btn h-8 px-2.5 text-xs ${
              hideSecondary
                ? "border border-teal-700 bg-teal-950/80 text-teal-200"
                : "text-zinc-300 hover:bg-zinc-800 hover:text-zinc-50"
            }`}
          >
            {hideSecondary ? (
              <EyeOff className="h-3.5 w-3.5" aria-hidden />
            ) : (
              <Eye className="h-3.5 w-3.5" aria-hidden />
            )}
            <span className="hidden sm:inline">
              {hideSecondary ? "Minimal" : "Hide extra"}
            </span>
          </button>

          <button
            type="button"
            onClick={() => void refreshAll()}
            className="jm-btn-ghost h-8 px-2 text-xs text-zinc-300"
            title="Refresh jobs and contacts"
            aria-label="Refresh"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} aria-hidden />
            <span className="jm-secondary hidden tabular-nums md:inline">{jobs.length}</span>
          </button>

          <button
            type="button"
            onClick={() => go("settings")}
            aria-current={activeGroup === "settings" ? "page" : undefined}
            className={`jm-nav-tab py-3 ${activeGroup === "settings" ? "text-zinc-50" : ""}`}
            aria-label="Settings"
          >
            <SettingsIcon
              className={`h-4 w-4 ${activeGroup === "settings" ? "text-teal-300" : "text-zinc-400"}`}
              aria-hidden
            />
            <span className="hidden md:inline">Settings</span>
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
        ) : view === "workspace" ? (
          <JobWorkspace
            focusJobId={workspaceFocusId}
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
        ) : view === "settings" ? (
          <Settings />
        ) : (
          <div className="h-full overflow-y-auto">
        ) : view === "workers" ? (
          <Workers onOpenDossier={openDossier} />
            <People people={people} companies={companies} onChanged={() => void refreshAll()} />
          </div>
        )}
      </main>
    </div>
  );
}
