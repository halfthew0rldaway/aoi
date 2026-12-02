import * as React from "react";
import {
  Activity,
  AlertTriangle,
  Check,
  Clock3,
  LoaderCircle,
  Play,
  RefreshCw,
  Workflow,
} from "lucide-react";

import { ActivityCityCard } from "@/components/situation/ActivityCityCard";
import { PaginationControls } from "@/components/ui/pagination-controls";
import { ApiAuthError, nexusApi } from "@/lib/api";
import type {
  WorkerActivityItem,
  WorkerActivityResponse,
  WorkerActivityRun,
  WorkerActivityStatus,
} from "@/types/nexus";

const LazyWorkerWorkflowCanvas = React.lazy(() =>
  import("./WorkerWorkflowCanvas").then((mod) => ({ default: mod.WorkerWorkflowCanvas })),
);

export interface WorkerActivityPanelProps {
  onAuthRequired: () => void;
  onRunAutomation: (jobId: string) => void;
  runningJobId?: string | null;
  showActivityCity?: boolean;
  onSnapshotLoaded?: (snapshot: WorkerActivityResponse) => void;
}

const RUNNABLE_JOBS: Record<string, string> = {
  intel_feed: "intel_crawl",
  morning_brief: "morning_brief",
  commute_refresh: "commute_refresh",
  telegram_inbound: "telegram_inbound",
  dream_consolidation: "dream_consolidation",
  knowledge_curation: "knowledge_curation",
  sqlite_backup: "sqlite_backup",
};

const STATUS_LABEL: Record<WorkerActivityStatus, string> = {
  idle: "Idle",
  scheduled: "Scheduled",
  queued: "Queued",
  running: "Running",
  waiting_resources: "Waiting for resources",
  waiting_authorization: "Waiting for approval",
  retrying: "Retrying",
  paused: "Paused",
  completed: "Completed",
  partially_completed: "Partial",
  failed: "Failed",
  cancelled: "Cancelled",
  stale: "Stale",
  unknown: "Unknown",
};

const STATUS_CLASS: Record<WorkerActivityStatus, string> = {
  idle: "text-[var(--text-muted)]",
  scheduled: "text-[var(--text-secondary)]",
  queued: "text-[var(--accent-soft)]",
  running: "text-emerald-300",
  waiting_resources: "text-[var(--status-warning)]",
  waiting_authorization: "text-[var(--status-warning)]",
  retrying: "text-[var(--status-warning)]",
  paused: "text-[var(--text-muted)]",
  completed: "text-[var(--status-success)]",
  partially_completed: "text-[var(--status-warning)]",
  failed: "text-[var(--status-danger)]",
  cancelled: "text-[var(--text-muted)]",
  stale: "text-[var(--status-warning)]",
  unknown: "text-[var(--text-muted)]",
};

function formatTime(iso?: string | null): string {
  if (!iso) return "Not yet";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return parsed.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
}

function formatElapsed(ms?: number | null): string | null {
  if (typeof ms !== "number" || ms < 0) return null;
  const seconds = Math.round(ms / 1000);
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  const rem = seconds % 60;
  return rem ? `${minutes}m ${rem}s` : `${minutes}m`;
}

function unitSummary(units?: Record<string, number> | null): string | null {
  if (!units) return null;
  const parts = Object.entries(units)
    .filter(([, value]) => typeof value === "number" && Number.isFinite(value))
    .slice(0, 3)
    .map(([key, value]) => `${value} ${key.replaceAll("_", " ")}`);
  return parts.length ? parts.join(" · ") : null;
}

function StatusIcon({ status }: { status: WorkerActivityStatus }) {
  if (status === "running") {
    return <LoaderCircle className="size-3.5 animate-spin motion-reduce:animate-none" aria-hidden="true" />;
  }
  if (status === "completed") return <Check className="size-3.5" aria-hidden="true" />;
  if (status === "failed" || status === "waiting_resources" || status === "waiting_authorization") {
    return <AlertTriangle className="size-3.5" aria-hidden="true" />;
  }
  return <Clock3 className="size-3.5" aria-hidden="true" />;
}

function WorkerCard({
  worker,
  onRunAutomation,
  runningJobId,
}: {
  worker: WorkerActivityItem;
  onRunAutomation: (jobId: string) => void;
  runningJobId: string | null;
}) {
  const jobId = RUNNABLE_JOBS[worker.id];
  const units = unitSummary(worker.completed_units);
  const elapsed = formatElapsed(worker.elapsed_ms);
  const activelyRunning = worker.status === "running";
  const recentErrors = Array.isArray(worker.recent_errors) ? worker.recent_errors : [];
  const numericProgress =
    typeof worker.progress === "number" && Number.isFinite(worker.progress)
      ? Math.min(100, Math.max(0, worker.progress))
      : null;

  return (
    <li className="flex h-full min-w-0 flex-col justify-between rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/75 p-3.5 transition-colors hover:border-[var(--border-default)]">
      <div>
        {/* Row 1: Title + Status */}
        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2">
            <span className={`shrink-0 ${STATUS_CLASS[worker.status]}`}>
              <StatusIcon status={worker.status} />
            </span>
            <h4 className="truncate text-[13px] font-semibold text-[var(--text-primary)]">
              {worker.name}
            </h4>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {elapsed ? (
              <span className="font-mono-tabular text-[11px] text-[var(--text-muted)]">{elapsed}</span>
            ) : null}
            <span className={`text-[11px] font-medium ${STATUS_CLASS[worker.status]}`}>
              {STATUS_LABEL[worker.status]}
            </span>
          </div>
        </div>

        {/* Row 2: Activity description */}
        <p className="mt-1.5 line-clamp-2 text-xs leading-5 text-[var(--text-secondary)]">
          {worker.activity || worker.purpose}
        </p>

        {worker.status === "waiting_resources" && worker.resource_deferral ? (
          <p className="mt-1 text-[11px] text-[var(--status-warning)]">{worker.resource_deferral}</p>
        ) : null}

        {/* Row 3: Honest horizontal progress bar track */}
        <div className="mt-3">
          {activelyRunning ? (
            numericProgress === null ? (
              <div className="space-y-1" aria-label="Progress not measurable">
                <div className="relative h-1.5 w-full overflow-hidden rounded-full bg-[var(--surface-3)]">
                  <span className="absolute inset-y-0 left-0 w-1/3 animate-[worker-travel_1.8s_ease-in-out_infinite] rounded-full bg-emerald-400 motion-reduce:animate-none" />
                </div>
                <div className="flex items-center justify-between text-[10px] text-[var(--text-muted)]">
                  <span>{worker.stage ? `Stage: ${worker.stage.replaceAll("_", " ")}` : "Active"}</span>
                  <span>Progress not measurable</span>
                </div>
              </div>
            ) : (
              <div className="space-y-1">
                <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--surface-3)]">
                  <span
                    className="block h-full rounded-full bg-emerald-400 transition-[width] duration-500 ease-out"
                    style={{ width: `${numericProgress}%` }}
                  />
                </div>
                <div className="flex items-center justify-between text-[10px] text-[var(--text-muted)]">
                  <span>{worker.stage ? `Stage: ${worker.stage.replaceAll("_", " ")}` : "Running"}</span>
                  <span className="font-mono-tabular text-[var(--text-secondary)]">{Math.round(numericProgress)}%</span>
                </div>
              </div>
            )
          ) : (
            <div className="h-1 w-full overflow-hidden rounded-full bg-[var(--surface-2)]">
              <span
                className={`block h-full rounded-full ${
                  worker.status === "completed"
                    ? "w-full bg-emerald-500/55"
                    : worker.status === "failed"
                      ? "w-full bg-rose-500/55"
                      : worker.status === "waiting_resources"
                        ? "w-2/5 bg-amber-400/55"
                        : "w-0"
                }`}
              />
            </div>
          )}
        </div>
      </div>

      {/* Row 4: Metadata + Action */}
      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-subtle)]/70 pt-2.5">
        <div className="flex min-w-0 flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[11px] text-[var(--text-muted)]">
          {units ? <span className="font-mono-tabular text-[var(--text-secondary)]">{units}</span> : null}
          {worker.schedule ? <span>{worker.schedule}</span> : null}
          {worker.last_success ? <span>Last ok {formatTime(worker.last_success)}</span> : null}
        </div>
        {jobId ? (
          <button
            type="button"
            disabled={runningJobId !== null || activelyRunning}
            onClick={() => onRunAutomation(jobId)}
            className="inline-flex h-7 shrink-0 items-center gap-1 rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] px-2.5 text-[11px] font-medium text-[var(--text-secondary)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--text-primary)] disabled:cursor-not-allowed disabled:opacity-45"
          >
            <Play className="size-3 text-emerald-300" aria-hidden="true" />
            <span>{runningJobId === jobId ? "Starting…" : "Run"}</span>
          </button>
        ) : null}
      </div>

      {recentErrors.length ? (
        <details className="mt-2 text-xs">
          <summary className="w-fit cursor-pointer text-[11px] text-[var(--status-danger)]">
            {recentErrors.length} recent error{recentErrors.length === 1 ? "" : "s"}
          </summary>
          <ul className="mt-1 space-y-1 text-[11px] text-[var(--text-secondary)]">
            {recentErrors.map((error, index) => (
              <li key={`${error.at ?? "error"}-${index}`}>
                {error.summary} · {formatTime(error.at)}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </li>
  );
}

function RunHistory({ runs }: { runs: WorkerActivityRun[] }) {
  const [open, setOpen] = React.useState(false);
  const [page, setPage] = React.useState(1);
  const pageSize = 6;
  const pagedRuns = runs.slice((page - 1) * pageSize, page * pageSize);

  return (
    <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/50 px-3.5 py-2.5">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
        className="flex min-h-7 w-full items-center justify-between gap-2 text-left text-xs font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
      >
        <span>
          Recent executions <span className="font-mono-tabular text-[var(--text-muted)]">({runs.length})</span>
        </span>
        <span aria-hidden="true" className="text-sm leading-none">
          {open ? "−" : "+"}
        </span>
      </button>
      {open ? (
        runs.length ? (
          <>
            <ul className="mt-2 divide-y divide-[var(--border-subtle)]">
              {pagedRuns.map((run) => (
                <li key={run.id} className="grid grid-cols-[minmax(0,1fr)_auto] gap-x-3 py-2 text-xs">
                  <span className="truncate font-medium text-[var(--text-primary)]">
                    {run.job_id.replaceAll("_", " ")}
                  </span>
                  <span
                    className={
                      run.status === "ok"
                        ? "text-[var(--status-success)]"
                        : run.status === "error"
                          ? "text-[var(--status-danger)]"
                          : "text-[var(--text-secondary)]"
                    }
                  >
                    {run.status}
                  </span>
                  <span className="col-span-2 truncate text-[var(--text-secondary)]">{run.summary}</span>
                  <span className="text-[11px] text-[var(--text-muted)]">
                    {formatTime(run.finished_at || run.started_at || run.ran_at)}
                  </span>
                  <span className="text-right font-mono-tabular text-[11px] text-[var(--text-muted)]">
                    {run.source || "manual"} · {Math.round(run.duration_ms / 1000)}s
                  </span>
                </li>
              ))}
            </ul>
            <PaginationControls
              page={page}
              pageSize={pageSize}
              totalItems={runs.length}
              onPageChange={setPage}
              itemLabel="executions"
              className="mt-2"
            />
          </>
        ) : (
          <p className="py-3 text-xs text-[var(--text-muted)]">No execution history recorded yet.</p>
        )
      ) : null}
    </div>
  );
}

function SnapshotContents({
  snapshot,
  onRunAutomation,
  runningJobId,
  showActivityCity,
}: {
  snapshot: WorkerActivityResponse;
  onRunAutomation: (jobId: string) => void;
  runningJobId: string | null;
  showActivityCity: boolean;
}) {
  const [showWorkflow, setShowWorkflow] = React.useState(false);
  const [workerPage, setWorkerPage] = React.useState(1);
  const workerPageSize = 6;
  const workers = [...(Array.isArray(snapshot.workers) ? snapshot.workers : [])].sort((a, b) => {
    const priority = (status: WorkerActivityStatus) =>
      status === "running" ? 0 : status === "waiting_resources" ? 1 : status === "failed" ? 2 : 3;
    return priority(a.status) - priority(b.status) || a.name.localeCompare(b.name);
  });
  const activityDays = Array.isArray(snapshot.activity_days) ? snapshot.activity_days : [];
  const recentRuns = Array.isArray(snapshot.recent_runs) ? snapshot.recent_runs : [];
  const pagedWorkers = workers.slice((workerPage - 1) * workerPageSize, workerPage * workerPageSize);
  const activeCount = workers.filter((worker) => worker.status === "running").length;
  const waitingCount = workers.filter((worker) => worker.status.startsWith("waiting_")).length;
  const intel = workers.find((worker) => worker.id === "intel_feed");

  return (
    <div className="space-y-4">
      {showActivityCity ? <ActivityCityCard days={activityDays} /> : null}

      {/* Uniform 2-Column Worker Progress Grid */}
      <div className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-xs text-[var(--text-secondary)]">
            <Activity className="size-3.5 text-emerald-300" aria-hidden="true" />
            <span>
              <strong className="font-semibold text-[var(--text-primary)]">{activeCount}</strong> running ·{" "}
              <strong className="font-semibold text-[var(--text-primary)]">{waitingCount}</strong> waiting ·{" "}
              <strong className="font-semibold text-[var(--text-primary)]">{workers.length}</strong> total workers
            </span>
          </div>
          <span className="font-mono-tabular text-[11px] text-[var(--text-muted)]">
            Updated {formatTime(snapshot.checked_at)}
          </span>
        </div>

        {workers.length ? (
          <>
            <ul className="grid grid-cols-1 gap-3 md:grid-cols-2">
              {pagedWorkers.map((worker) => (
                <WorkerCard
                  key={worker.id}
                  worker={worker}
                  onRunAutomation={onRunAutomation}
                  runningJobId={runningJobId}
                />
              ))}
            </ul>
            <PaginationControls
              page={workerPage}
              pageSize={workerPageSize}
              totalItems={workers.length}
              onPageChange={setWorkerPage}
              itemLabel="workers"
            />
          </>
        ) : (
          <p className="py-6 text-center text-xs text-[var(--text-secondary)]">No workers are registered.</p>
        )}
      </div>

      {/* n8n-Inspired Live Execution Workflow Canvas */}
      {intel ? (
        <section
          className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-3.5"
          aria-labelledby="workflow-title"
        >
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h3 id="workflow-title" className="text-[13px] font-semibold text-[var(--text-primary)]">
                Execution Pipeline (Intel Feed Workflow)
              </h3>
              <p className="mt-0.5 text-xs text-[var(--text-secondary)]">
                Node-based pipeline mapped to the crawler’s live stages. Unreported steps remain dashed.
              </p>
            </div>
            <button
              type="button"
              aria-expanded={showWorkflow}
              onClick={() => setShowWorkflow((value) => !value)}
              className="inline-flex h-8 items-center gap-1.5 rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] px-3 text-xs font-medium text-[var(--text-secondary)] transition-colors hover:text-[var(--text-primary)]"
            >
              <Workflow className="size-3.5 text-[var(--accent-soft)]" aria-hidden="true" />
              <span>{showWorkflow ? "Hide workflow" : "Inspect workflow"}</span>
            </button>
          </div>
          {showWorkflow ? (
            <React.Suspense
              fallback={
                <div className="mt-3 flex h-[220px] items-center justify-center rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] text-xs text-[var(--text-muted)]">
                  Loading workflow pipeline…
                </div>
              }
            >
              <div className="mt-3">
                <LazyWorkerWorkflowCanvas worker={intel} />
              </div>
            </React.Suspense>
          ) : null}
        </section>
      ) : null}

      <RunHistory runs={recentRuns} />
    </div>
  );
}

export function WorkerActivityPanel({
  onAuthRequired,
  onRunAutomation,
  runningJobId = null,
  showActivityCity = true,
  onSnapshotLoaded,
}: WorkerActivityPanelProps) {
  const [snapshot, setSnapshot] = React.useState<WorkerActivityResponse | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [refreshing, setRefreshing] = React.useState(false);
  const sequence = React.useRef(0);

  const loadSnapshot = React.useCallback(
    async (quiet = false) => {
      if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
      const currentSequence = ++sequence.current;
      if (quiet) setRefreshing(true);
      else setLoading(true);
      setError(null);
      try {
        const next = await nexusApi.fetchWorkerActivity();
        if (currentSequence === sequence.current) {
          setSnapshot(next);
          onSnapshotLoaded?.(next);
        }
      } catch (err) {
        if (currentSequence !== sequence.current) return;
        if (err instanceof ApiAuthError) onAuthRequired();
        setError(err instanceof Error ? err.message : "Worker activity could not be loaded.");
      } finally {
        if (currentSequence === sequence.current) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    },
    [onAuthRequired, onSnapshotLoaded],
  );

  React.useEffect(() => {
    void loadSnapshot();
    const timer = window.setInterval(() => void loadSnapshot(true), 30_000);
    const handleVisibility = () => {
      if (document.visibilityState === "visible") void loadSnapshot(true);
    };
    document.addEventListener("visibilitychange", handleVisibility);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", handleVisibility);
      sequence.current += 1;
    };
  }, [loadSnapshot]);

  return (
    <section className="space-y-3" aria-labelledby="worker-activity-heading">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <h2 id="worker-activity-heading" className="text-sm font-semibold tracking-tight text-[var(--text-primary)]">
            Living worker activity
          </h2>
          <p className="mt-0.5 text-xs text-[var(--text-secondary)]">
            Real-time worker progress bars and execution pipeline backed by runtime telemetry.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadSnapshot()}
          disabled={loading || refreshing}
          className="inline-flex h-8 items-center gap-1.5 rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] px-3 text-xs font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] disabled:opacity-50"
        >
          <RefreshCw className={`size-3.5 ${refreshing ? "animate-spin motion-reduce:animate-none" : ""}`} aria-hidden="true" />
          <span>Refresh</span>
        </button>
      </div>

      {error ? (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[var(--status-danger)]/35 bg-[var(--status-danger-bg)] px-3.5 py-2.5"
        >
          <span className="text-xs text-[var(--text-primary)]">{error}</span>
          <button
            type="button"
            onClick={() => void loadSnapshot()}
            className="inline-flex h-8 items-center rounded-md border border-[var(--border-default)] bg-[var(--bg-base)] px-3 text-xs text-[var(--text-primary)]"
          >
            Retry worker snapshot
          </button>
        </div>
      ) : null}

      {loading && !snapshot ? (
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          <div className="h-32 animate-pulse rounded-lg bg-[var(--surface-2)]" />
          <div className="h-32 animate-pulse rounded-lg bg-[var(--surface-2)]" />
        </div>
      ) : snapshot ? (
        <SnapshotContents
          snapshot={snapshot}
          onRunAutomation={onRunAutomation}
          runningJobId={runningJobId}
          showActivityCity={showActivityCity}
        />
      ) : null}
    </section>
  );
}

export default WorkerActivityPanel;
