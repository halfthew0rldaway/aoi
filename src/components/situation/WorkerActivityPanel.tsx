import * as React from "react";
import {
  Activity,
  AlertTriangle,
  Box,
  Calendar as CalendarIcon,
  Check,
  Clock3,
  LayoutGrid,
  LoaderCircle,
  RotateCcw,
  RefreshCw,
  Workflow,
} from "lucide-react";

import { PaginationControls } from "@/components/ui/pagination-controls";
import { ApiAuthError, nexusApi } from "@/lib/api";
import type {
  WorkerActivityDay,
  WorkerActivityItem,
  WorkerActivityResponse,
  WorkerActivityRun,
  WorkerActivityStatus,
} from "@/types/nexus";
const LazyWorkerWorkflowCanvas = React.lazy(() =>
  import("./WorkerWorkflowCanvas").then((mod) => ({ default: mod.WorkerWorkflowCanvas })),
);

type ActivityRange = 4 | 12;

export interface WorkerActivityPanelProps {
  onAuthRequired: () => void;
  onRunAutomation: (jobId: string) => void;
  runningJobId?: string | null;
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
  waiting_authorization: "Waiting for authorization",
  retrying: "Retrying",
  paused: "Paused",
  completed: "Completed",
  partially_completed: "Partially complete",
  failed: "Failed",
  cancelled: "Cancelled",
  stale: "Stale after restart",
  unknown: "Unknown",
};

const STATUS_CLASS: Record<WorkerActivityStatus, string> = {
  idle: "text-[var(--text-muted)]",
  scheduled: "text-[var(--text-secondary)]",
  queued: "text-[var(--text-secondary)]",
  running: "text-[var(--accent-soft)]",
  waiting_resources: "text-[var(--status-warning)]",
  waiting_authorization: "text-[var(--status-warning)]",
  retrying: "text-[var(--status-warning)]",
  paused: "text-[var(--text-secondary)]",
  completed: "text-[var(--status-success)]",
  partially_completed: "text-[var(--status-warning)]",
  failed: "text-[var(--status-danger)]",
  cancelled: "text-[var(--text-muted)]",
  stale: "text-[var(--status-warning)]",
  unknown: "text-[var(--text-muted)]",
};

function formatDate(date: string): string {
  const parsed = new Date(`${date}T12:00:00+07:00`);
  return Number.isNaN(parsed.getTime())
    ? date
    : new Intl.DateTimeFormat("en-GB", {
        weekday: "short",
        day: "numeric",
        month: "short",
        year: "numeric",
      }).format(parsed);
}

function formatTime(date: string | null | undefined): string {
  if (!date) return "—";
  const parsed = new Date(date);
  return Number.isNaN(parsed.getTime())
    ? date
    : new Intl.DateTimeFormat("en-GB", {
        day: "numeric",
        month: "short",
        hour: "2-digit",
        minute: "2-digit",
        timeZone: "Asia/Jakarta",
      }).format(parsed);
}

function formatElapsed(milliseconds: number | null): string | null {
  if (milliseconds === null || !Number.isFinite(milliseconds)) return null;
  const seconds = Math.max(0, Math.floor(milliseconds / 1000));
  if (seconds < 60) return `${seconds}s elapsed`;
  const minutes = Math.floor(seconds / 60);
  const remainingSeconds = seconds % 60;
  if (minutes < 60) return `${minutes}m ${remainingSeconds}s elapsed`;
  return `${Math.floor(minutes / 60)}h ${minutes % 60}m elapsed`;
}

function unitSummary(units: Record<string, number> | null): string | null {
  if (!units) return null;
  const labels: Record<string, string> = {
    processed: "processed",
    scanned: "scanned",
    created: "created",
    merged: "merged",
    rejected: "rejected",
    failed: "failed",
  };
  const parts = Object.entries(units)
    .filter(([, count]) => Number.isFinite(count))
    .map(([key, count]) => `${count} ${labels[key] ?? key.replaceAll("_", " ")}`);
  return parts.length ? parts.join(" · ") : null;
}

function StatusIcon({ status }: { status: WorkerActivityStatus }) {
  if (status === "running") {
    return <LoaderCircle className="size-3.5 animate-spin motion-reduce:animate-none" aria-hidden="true" />;
  }
  if (status === "failed" || status === "waiting_resources" || status === "waiting_authorization") {
    return <AlertTriangle className="size-3.5" aria-hidden="true" />;
  }
  if (status === "completed") {
    return <Check className="size-3.5" aria-hidden="true" />;
  }
  return <Clock3 className="size-3.5" aria-hidden="true" />;
}

const CITY_EMERALD_PALETTE = [
  { top: "#1e2228", left: "#15181d", right: "#181c22" }, // level 0 (empty lot)
  { top: "#2d6a4f", left: "#1b4332", right: "#24553f" }, // level 1
  { top: "#40916c", left: "#245c43", right: "#317757" }, // level 2
  { top: "#52b788", left: "#2d7a58", right: "#3e9b70" }, // level 3
  { top: "#74c69d", left: "#3d946b", right: "#58b084" }, // level 4
  { top: "#95d5b2", left: "#52ad80", right: "#73c49a" }, // level 5 (peak)
];

function emeraldLevel(count: number, peak: number): number {
  if (count <= 0) return 0;
  const ratio = count / Math.max(1, peak);
  if (ratio >= 0.8) return 5;
  if (ratio >= 0.6) return 4;
  if (ratio >= 0.4) return 3;
  if (ratio >= 0.2) return 2;
  return 1;
}

function ActivityCity({ days }: { days: WorkerActivityDay[] }) {
  const [range, setRange] = React.useState<ActivityRange>(12);
  const [mode, setMode] = React.useState<"city" | "heatmap">("city");
  const [orbit, setOrbit] = React.useState({ x: 0, y: 0 });
  const pointerOrigin = React.useRef<{ x: number; y: number; orbitX: number; orbitY: number } | null>(null);
  const suppressCellClick = React.useRef(false);
  const sortedDays = React.useMemo(
    () => [...days].sort((a, b) => a.date.localeCompare(b.date)).slice(-(range * 7)),
    [days, range],
  );
  const fallbackDate = sortedDays.at(-1)?.date ?? "";
  const [selectedDate, setSelectedDate] = React.useState("");
  const selectedDay =
    sortedDays.find((day) => day.date === selectedDate) ??
    sortedDays.find((day) => day.date === fallbackDate) ??
    null;
  const countFor = (day: WorkerActivityDay) =>
    day.automations + day.intel_ingestion + day.research;
  const peak = Math.max(1, ...sortedDays.map(countFor));

  // Focus City style KPI stats (grounded strictly in recorded runs, never focus minutes)
  const totalActivity = React.useMemo(
    () => sortedDays.reduce((sum, day) => sum + countFor(day), 0),
    [sortedDays],
  );
  const dailyAverage = sortedDays.length ? totalActivity / sortedDays.length : 0;
  const bestStreak = React.useMemo(() => {
    let best = 0;
    let cur = 0;
    for (const day of sortedDays) {
      if (countFor(day) > 0) {
        cur += 1;
        if (cur > best) best = cur;
      } else {
        cur = 0;
      }
    }
    return best;
  }, [sortedDays]);

  const dateRangeLabel =
    sortedDays.length >= 2
      ? `${formatDate(sortedDays[0].date)} — ${formatDate(sortedDays[sortedDays.length - 1].date)}`
      : sortedDays.length === 1
        ? formatDate(sortedDays[0].date)
        : "";

  const firstDate = sortedDays[0]?.date ? new Date(`${sortedDays[0].date}T12:00:00Z`) : null;
  const firstWeekday = firstDate && !Number.isNaN(firstDate.getTime()) ? (firstDate.getUTCDay() + 6) % 7 : 0;
  const weekCount = Math.max(1, Math.ceil((sortedDays.length + firstWeekday) / 7));
  const tileWidth = 26;
  const tileHeight = 14;
  const left = 12 + 6 * (tileWidth / 2);
  const top = 54;
  const width = 40 + (weekCount + 6) * tileWidth / 2;
  const height = 82 + (weekCount + 6) * tileHeight / 2;
  const viewWidth = mode === "heatmap" ? 50 + weekCount * 17 : width;

  const grid = sortedDays.map((day, index) => {
    const parsed = new Date(`${day.date}T12:00:00Z`);
    const weekday = Number.isNaN(parsed.getTime()) ? index % 7 : (parsed.getUTCDay() + 6) % 7;
    const week = Math.floor((index + firstWeekday) / 7);
    const count = countFor(day);
    const lvl = emeraldLevel(count, peak);
    const colors = CITY_EMERALD_PALETTE[lvl];
    const towerHeight = count ? 7 + Math.round((Math.sqrt(count) / Math.sqrt(peak)) * 34) : 0;
    const x = left + (week - weekday) * (tileWidth / 2);
    const baseY = top + (week + weekday) * (tileHeight / 2);
    const surfaceY = baseY - towerHeight;
    const selected = selectedDay?.date === day.date;
    const label = `${formatDate(day.date)}: ${day.automations} automations, ${day.intel_ingestion} Intel items, ${day.research} research sessions`;
    if (mode === "heatmap") {
      const heatX = 32 + week * 17;
      const heatY = 21 + weekday * 17;
      return (
        <g
          key={day.date}
          role="button"
          tabIndex={0}
          aria-label={label}
          aria-pressed={selected}
          onClick={() => { if (!suppressCellClick.current) setSelectedDate(day.date); }}
          onKeyDown={(event) => {
            if (event.key === "Enter" || event.key === " ") {
              event.preventDefault();
              setSelectedDate(day.date);
            }
          }}
          className="cursor-pointer outline-none focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent-soft)]"
        >
          <title>{label}</title>
          <rect
            x={heatX}
            y={heatY}
            width={13}
            height={13}
            rx={2.5}
            fill={colors.top}
            stroke={selected ? "#f8fafc" : "rgba(255,255,255,0.06)"}
            strokeWidth={selected ? 1.6 : 0.6}
            vectorEffect="non-scaling-stroke"
          />
        </g>
      );
    }
    const points = `${x},${surfaceY} ${x + tileWidth / 2},${surfaceY + tileHeight / 2} ${x},${surfaceY + tileHeight} ${x - tileWidth / 2},${surfaceY + tileHeight / 2}`;
    const leftFace = `${x - tileWidth / 2},${surfaceY + tileHeight / 2} ${x},${surfaceY + tileHeight} ${x},${baseY + tileHeight} ${x - tileWidth / 2},${baseY + tileHeight / 2}`;
    const rightFace = `${x + tileWidth / 2},${surfaceY + tileHeight / 2} ${x},${surfaceY + tileHeight} ${x},${baseY + tileHeight} ${x + tileWidth / 2},${baseY + tileHeight / 2}`;
    return (
      <g
        key={day.date}
        role="button"
        tabIndex={0}
        aria-label={label}
        aria-pressed={selected}
        onClick={() => { if (!suppressCellClick.current) setSelectedDate(day.date); }}
        onKeyDown={(event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            setSelectedDate(day.date);
          }
        }}
        className="cursor-pointer outline-none focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent-soft)]"
      >
        <title>{`${formatDate(day.date)} · ${day.automations} automations · ${day.intel_ingestion} Intel items · ${day.research} research sessions`}</title>
        {towerHeight > 0 && (
          <>
            <polygon points={leftFace} fill={colors.left} />
            <polygon points={rightFace} fill={colors.right} />
          </>
        )}
        <polygon
          points={points}
          fill={colors.top}
          stroke={selected ? "#f8fafc" : "rgba(0,0,0,0.38)"}
          strokeWidth={selected ? 1.8 : 0.6}
          vectorEffect="non-scaling-stroke"
        />
        {towerHeight > 0 && (
          <path
            d={`M ${x - tileWidth / 2} ${surfaceY + tileHeight / 2} L ${x} ${surfaceY + tileHeight} L ${x + tileWidth / 2} ${surfaceY + tileHeight / 2}`}
            fill="none"
            stroke={selected ? "#ffffff" : "rgba(255,255,255,0.22)"}
            strokeWidth={selected ? "1.1" : "0.55"}
          />
        )}
      </g>
    );
  });
  const viewHeight = mode === "heatmap" ? 42 + 7 * 17 : height;
  const weekdayNames = ["M", "T", "W", "T", "F", "S", "S"];
  const isOrbited = orbit.x !== 0 || orbit.y !== 0;

  return (
    <section className="min-w-0 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-4 sm:p-5" aria-labelledby="activity-city-title">
      {/* 21st.dev Focus City Header */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-start gap-3">
          <div className="flex size-9 shrink-0 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] text-emerald-300">
            <Activity className="size-4" strokeWidth={1.6} aria-hidden="true" />
          </div>
          <div>
            <h3 id="activity-city-title" className="text-sm font-semibold tracking-tight text-[var(--text-primary)]">
              Activity city
            </h3>
            <p className="mt-0.5 text-xs text-[var(--text-secondary)]">
              One day. One building. Height is recorded execution count, never focus time.
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-0.5" role="group" aria-label="Activity city range">
            {([4, 12] as const).map((weeks) => (
              <button
                key={weeks}
                type="button"
                aria-pressed={range === weeks}
                onClick={() => setRange(weeks)}
                className={`min-h-8 rounded-md px-2.5 text-xs font-medium transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent-soft)] ${range === weeks ? "bg-[var(--surface-3)] text-[var(--text-primary)]" : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"}`}
              >
                {weeks} weeks
              </button>
            ))}
          </div>
          <div className="inline-flex rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-0.5" role="group" aria-label="Activity visualization">
            <button
              type="button"
              aria-pressed={mode === "city"}
              aria-label="city"
              onClick={() => setMode("city")}
              className={`inline-flex min-h-8 items-center gap-1.5 rounded-md px-2.5 text-xs font-medium transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent-soft)] ${mode === "city" ? "bg-[var(--surface-3)] text-[var(--text-primary)]" : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"}`}
            >
              <Box className="size-3.5" aria-hidden="true" />
              <span>3D</span>
            </button>
            <button
              type="button"
              aria-pressed={mode === "heatmap"}
              aria-label="heatmap"
              onClick={() => setMode("heatmap")}
              className={`inline-flex min-h-8 items-center gap-1.5 rounded-md px-2.5 text-xs font-medium transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent-soft)] ${mode === "heatmap" ? "bg-[var(--surface-3)] text-[var(--text-primary)]" : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"}`}
            >
              <LayoutGrid className="size-3.5" aria-hidden="true" />
              <span>2D</span>
            </button>
          </div>
        </div>
      </div>

      {/* 3-Column KPI Strip (Focus City layout) */}
      <div className="mt-4 grid grid-cols-3 divide-x divide-[var(--border-subtle)] border-y border-[var(--border-subtle)] py-3">
        <div className="pr-3">
          <div className="text-[11px] text-[var(--text-muted)]">Total activity</div>
          <div className="mt-1 font-mono-tabular text-lg font-semibold tracking-tight text-[var(--text-primary)] sm:text-xl">
            {totalActivity} <span className="text-xs font-normal text-[var(--text-secondary)]">runs</span>
          </div>
          <div className="text-[11px] text-[var(--text-muted)]">across {range} weeks</div>
        </div>
        <div className="px-3">
          <div className="text-[11px] text-[var(--text-muted)]">Daily average</div>
          <div className="mt-1 font-mono-tabular text-lg font-semibold tracking-tight text-[var(--text-primary)] sm:text-xl">
            {dailyAverage.toFixed(1)} <span className="text-xs font-normal text-[var(--text-secondary)]">/ day</span>
          </div>
          <div className="text-[11px] text-[var(--text-muted)]">per calendar day</div>
        </div>
        <div className="pl-3">
          <div className="text-[11px] text-[var(--text-muted)]">Best streak</div>
          <div className="mt-1 font-mono-tabular text-lg font-semibold tracking-tight text-[var(--text-primary)] sm:text-xl">
            {bestStreak} <span className="text-xs font-normal text-[var(--text-secondary)]">days</span>
          </div>
          <div className="text-[11px] text-[var(--text-muted)]">consecutive active</div>
        </div>
      </div>

      {sortedDays.length ? (
        <>
          <div className="mt-3 flex items-center justify-between gap-2 text-[11px] text-[var(--text-muted)]">
            <span className="inline-flex items-center gap-1.5">
              <CalendarIcon className="size-3" aria-hidden="true" />
              {dateRangeLabel}
            </span>
            {mode === "city" && (
              <span className="inline-flex items-center gap-2">
                <span>Drag to orbit</span>
                {isOrbited && (
                  <button
                    type="button"
                    onClick={() => setOrbit({ x: 0, y: 0 })}
                    className="inline-flex items-center gap-1 rounded border border-[var(--border-subtle)] px-1.5 py-0.5 text-[10px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                    aria-label="Reset city angle"
                  >
                    <RotateCcw className="size-2.5" />
                    Reset
                  </button>
                )}
              </span>
            )}
          </div>

          <div className="mt-2 overflow-x-auto overscroll-x-contain rounded-lg bg-[var(--bg-base)]/60 px-2 py-3">
            <svg
              role="group"
              aria-label={`Activity ${mode}, ${range} weeks`}
              viewBox={`0 0 ${viewWidth} ${viewHeight}`}
              onPointerDown={(event) => {
                if (mode !== "city" || event.button !== 0) return;
                pointerOrigin.current = { x: event.clientX, y: event.clientY, orbitX: orbit.x, orbitY: orbit.y };
                event.currentTarget.setPointerCapture?.(event.pointerId);
              }}
              onPointerMove={(event) => {
                const origin = pointerOrigin.current;
                if (!origin || event.buttons !== 1) return;
                const dx = event.clientX - origin.x;
                const dy = event.clientY - origin.y;
                if (Math.abs(dx) + Math.abs(dy) > 5) suppressCellClick.current = true;
                setOrbit({
                  x: Math.max(-24, Math.min(24, origin.orbitX + dx * 0.22)),
                  y: Math.max(-18, Math.min(18, origin.orbitY - dy * 0.18)),
                });
              }}
              onPointerUp={() => {
                pointerOrigin.current = null;
                if (suppressCellClick.current) window.setTimeout(() => { suppressCellClick.current = false; }, 180);
              }}
              onPointerCancel={() => { pointerOrigin.current = null; suppressCellClick.current = false; }}
              style={{ transform: mode === "city" ? `perspective(720px) rotateX(${orbit.y}deg) rotateY(${orbit.x}deg)` : undefined, transformOrigin: "center", touchAction: mode === "city" ? "pan-y" : "auto" }}
              className={`mx-auto block h-auto max-h-[250px] min-w-[260px] w-full max-w-[490px] overflow-visible ${mode === "city" ? "cursor-grab active:cursor-grabbing transition-transform duration-200 motion-reduce:transition-none" : ""}`}
            >
              {mode === "heatmap" && weekdayNames.map((name, index) => <text key={`${name}-${index}`} x="10" y={31 + index * 17} fill="var(--text-muted)" fontSize="8" textAnchor="middle">{name}</text>)}
              {grid}
            </svg>
          </div>

          <div className="mt-3 flex flex-wrap items-end justify-between gap-3 border-t border-[var(--border-subtle)] pt-3">
            <div>
              <p className="text-xs font-medium text-[var(--text-primary)]">
                {selectedDay ? formatDate(selectedDay.date) : "No day selected"}
              </p>
              {selectedDay ? (
                <p className="mt-0.5 text-xs text-[var(--text-secondary)]">
                  {selectedDay.intel_ingestion} Intel items · {selectedDay.automations} automations · {selectedDay.research} research
                </p>
              ) : null}
            </div>
            <div className="flex items-center gap-1.5 text-[11px] text-[var(--text-muted)]" aria-label="Activity intensity legend">
              <span>0</span>
              {CITY_EMERALD_PALETTE.map((c, idx) => (
                <span
                  key={idx}
                  className="inline-block size-2.5 rounded-[2px] border border-white/10"
                  style={{ backgroundColor: c.top }}
                />
              ))}
              <span>{peak}+</span>
            </div>
          </div>
        </>
      ) : (
        <div className="mt-4 rounded-md border border-dashed border-[var(--border-default)] px-3 py-6 text-center text-xs text-[var(--text-secondary)]">
          Activity will appear here after AOI records a run.
        </div>
      )}
    </section>
  );
}

function WorkerRow({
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
  const numericProgress = typeof worker.progress === "number" && Number.isFinite(worker.progress) ? worker.progress : null;
  return (
    <li className="py-3 first:pt-0 last:pb-0">
      <div className="flex items-start gap-2.5">
        <span className={`mt-0.5 shrink-0 ${STATUS_CLASS[worker.status]}`}>
          <StatusIcon status={worker.status} />
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
            <h4 className="text-xs font-semibold text-[var(--text-primary)]">{worker.name}</h4>
            <span className={`text-[11px] ${STATUS_CLASS[worker.status]}`}>{STATUS_LABEL[worker.status]}</span>
            {elapsed ? <span className="text-[11px] text-[var(--text-muted)]">{elapsed}</span> : null}
          </div>
          <p className="mt-0.5 text-xs leading-5 text-[var(--text-secondary)]">
            {worker.activity || worker.purpose}
          </p>
          {worker.status === "waiting_resources" && worker.resource_deferral ? (
            <p className="mt-0.5 text-[11px] text-[var(--status-warning)]">{worker.resource_deferral}</p>
          ) : null}
          {activelyRunning ? (
            numericProgress === null ? (
              <div className="mt-2 flex items-center gap-2" aria-label="Progress not measurable">
                <span className="relative block h-1 w-20 overflow-hidden rounded-full bg-[var(--surface-3)]">
                  <span className="absolute inset-y-0 left-0 w-1/3 animate-[worker-travel_1.8s_ease-in-out_infinite] rounded-full bg-[var(--accent-soft)] motion-reduce:animate-none" />
                </span>
                <span className="text-[11px] text-[var(--text-muted)]">Progress not measurable</span>
              </div>
            ) : (
              <div className="mt-2 flex items-center gap-2">
                <span className="h-1 w-20 overflow-hidden rounded-full bg-[var(--surface-3)]">
                  <span className="block h-full bg-[var(--accent-soft)]" style={{ width: `${Math.min(100, Math.max(0, numericProgress))}%` }} />
                </span>
                <span className="text-[11px] tabular-nums text-[var(--text-secondary)]">{Math.round(numericProgress)}%</span>
              </div>
            )
          ) : null}
          <div className="mt-1.5 flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-[var(--text-muted)]">
            {units ? <span>{units}</span> : null}
            {worker.stage ? <span>Stage: {worker.stage.replaceAll("_", " ")}</span> : null}
            {worker.schedule ? <span>{worker.schedule}</span> : null}
            {worker.last_success ? <span>Last success {formatTime(worker.last_success)}</span> : null}
            {worker.batch_id ? <span>Batch {worker.batch_id}</span> : null}
          </div>
          {recentErrors.length ? (
            <details className="mt-2 text-xs">
              <summary className="w-fit cursor-pointer text-[var(--status-danger)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent-soft)]">
                {recentErrors.length} recent error{recentErrors.length === 1 ? "" : "s"}
              </summary>
              <ul className="mt-1 space-y-1 text-[var(--text-secondary)]">
                {recentErrors.map((error, index) => (
                  <li key={`${error.at ?? "error"}-${index}`}>{error.summary} · {formatTime(error.at)}</li>
                ))}
              </ul>
            </details>
          ) : null}
          {jobId ? (
            <button
              type="button"
              disabled={runningJobId !== null || activelyRunning}
              onClick={() => onRunAutomation(jobId)}
              className="mt-2 inline-flex min-h-8 items-center gap-1.5 rounded border border-[var(--border-default)] bg-[var(--bg-base)] px-2.5 text-xs text-[var(--text-secondary)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--text-primary)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent-soft)] disabled:cursor-not-allowed disabled:opacity-45"
            >
              <Activity className="size-3.5 text-[var(--accent-soft)]" aria-hidden="true" />
              {runningJobId === jobId ? "Starting…" : "Run now"}
            </button>
          ) : null}
        </div>
      </div>
    </li>
  );
}

function RunHistory({ runs }: { runs: WorkerActivityRun[] }) {
  const [open, setOpen] = React.useState(false);
  const [page, setPage] = React.useState(1);
  const pageSize = 6;
  const pagedRuns = runs.slice((page - 1) * pageSize, page * pageSize);
  return (
    <div className="border-t border-[var(--border-subtle)] pt-3">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
        className="flex min-h-8 w-full items-center justify-between gap-2 text-left text-xs font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent-soft)]"
      >
        <span>Recent executions <span className="text-[var(--text-muted)]">{runs.length}</span></span>
        <span aria-hidden="true">{open ? "−" : "+"}</span>
      </button>
      {open ? (
        runs.length ? (
          <>
            <ul className="mt-2 divide-y divide-[var(--border-subtle)]">
              {pagedRuns.map((run) => (
                <li key={run.id} className="grid grid-cols-[minmax(0,1fr)_auto] gap-x-3 py-2 text-xs">
                  <span className="truncate font-medium text-[var(--text-primary)]">{run.job_id.replaceAll("_", " ")}</span>
                  <span className={run.status === "ok" ? "text-[var(--status-success)]" : run.status === "error" ? "text-[var(--status-danger)]" : "text-[var(--text-secondary)]"}>{run.status}</span>
                  <span className="col-span-2 truncate text-[var(--text-secondary)]">{run.summary}</span>
                  <span className="text-[11px] text-[var(--text-muted)]">{formatTime(run.finished_at || run.started_at || run.ran_at)}</span>
                  <span className="text-right text-[11px] text-[var(--text-muted)]">{run.source || "manual"} · {Math.round(run.duration_ms / 1000)}s</span>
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
          <p className="py-3 text-xs text-[var(--text-muted)]">No execution history has been recorded yet.</p>
        )
      ) : null}
    </div>
  );
}

function SnapshotContents({
  snapshot,
  onRunAutomation,
  runningJobId,
}: {
  snapshot: WorkerActivityResponse;
  onRunAutomation: (jobId: string) => void;
  runningJobId: string | null;
}) {
  const [showWorkflow, setShowWorkflow] = React.useState(false);
  const [workerPage, setWorkerPage] = React.useState(1);
  const workerPageSize = 5;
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
    <>
      <div className="grid min-w-0 gap-3 lg:grid-cols-[minmax(0,1.25fr)_minmax(290px,0.75fr)]">
        <ActivityCity days={activityDays} />

        <section className="min-w-0 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-4" aria-labelledby="workers-title">
          <div className="flex flex-wrap items-start justify-between gap-2 border-b border-[var(--border-subtle)] pb-3">
            <div>
              <h3 id="workers-title" className="text-sm font-semibold text-[var(--text-primary)]">Workers</h3>
              <p className="mt-1 text-xs text-[var(--text-secondary)]">
                {activeCount} running · {waitingCount} waiting · {workers.length} known
              </p>
            </div>
            <span className="text-[11px] tabular-nums text-[var(--text-muted)]">Updated {formatTime(snapshot.checked_at)}</span>
          </div>
          {workers.length ? (
            <>
              <ul className="divide-y divide-[var(--border-subtle)]">
                {pagedWorkers.map((worker) => (
                  <WorkerRow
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
                className="mt-2"
              />
            </>
          ) : (
            <p className="py-6 text-center text-xs text-[var(--text-secondary)]">No workers are registered.</p>
          )}
          <RunHistory runs={recentRuns} />
        </section>
      </div>

      {intel ? (
        <section className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3 sm:p-4" aria-labelledby="workflow-title">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h3 id="workflow-title" className="text-sm font-semibold text-[var(--text-primary)]">Intel feed workflow</h3>
              <p className="mt-1 text-xs text-[var(--text-secondary)]">Stages follow the crawler’s live lifecycle. Unreported steps stay unmarked.</p>
            </div>
            <button
              type="button"
              aria-expanded={showWorkflow}
              onClick={() => setShowWorkflow((value) => !value)}
              className="inline-flex min-h-9 items-center gap-2 rounded border border-[var(--border-default)] px-3 text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent-soft)]"
            >
              <Workflow className="size-3.5 text-[var(--accent-soft)]" aria-hidden="true" />
              {showWorkflow ? "Hide workflow" : "Inspect workflow"}
            </button>
          </div>
          {showWorkflow ? (
            <React.Suspense fallback={<div className="h-[240px] rounded-md border border-[var(--border-default)] bg-[var(--bg-base)] p-3 text-xs text-[var(--text-muted)]">Loading workflow diagram...</div>}>
              <LazyWorkerWorkflowCanvas worker={intel} />
            </React.Suspense>
          ) : null}
        </section>
      ) : null}
    </>
  );
}

export function WorkerActivityPanel({
  onAuthRequired,
  onRunAutomation,
  runningJobId = null,
}: WorkerActivityPanelProps) {
  const [snapshot, setSnapshot] = React.useState<WorkerActivityResponse | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [refreshing, setRefreshing] = React.useState(false);
  const sequence = React.useRef(0);

  const loadSnapshot = React.useCallback(async (quiet = false) => {
    if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
    const currentSequence = ++sequence.current;
    if (quiet) setRefreshing(true);
    else setLoading(true);
    setError(null);
    try {
      const next = await nexusApi.fetchWorkerActivity();
      if (currentSequence === sequence.current) setSnapshot(next);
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
  }, [onAuthRequired]);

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
          <h2 id="worker-activity-heading" className="text-base font-semibold tracking-tight text-[var(--text-primary)]">Living worker activity</h2>
          <p className="mt-1 text-xs text-[var(--text-secondary)]">Live state comes from execution records and engine telemetry.</p>
        </div>
        <button
          type="button"
          onClick={() => void loadSnapshot()}
          disabled={loading || refreshing}
          className="inline-flex min-h-9 items-center gap-2 rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-3 text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent-soft)] disabled:opacity-50"
        >
          <RefreshCw className={`size-3.5 ${refreshing ? "animate-spin motion-reduce:animate-none" : ""}`} aria-hidden="true" />
          Refresh
        </button>
      </div>

      {error ? (
        <div role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-[var(--status-danger)]/35 bg-[var(--status-danger-bg)] px-3 py-2.5">
          <p className="text-xs text-[var(--text-primary)]">Worker activity could not be loaded: {error}</p>
          <button type="button" onClick={() => void loadSnapshot()} className="min-h-8 rounded border border-[var(--border-default)] px-2.5 text-xs text-[var(--text-primary)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent-soft)]">
            Retry worker snapshot
          </button>
        </div>
      ) : null}

      {loading && !snapshot ? (
        <div role="status" className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)] px-4 py-8 text-center text-xs text-[var(--text-secondary)]">
          <LoaderCircle className="mx-auto mb-2 size-4 animate-spin motion-reduce:animate-none text-[var(--accent-soft)]" aria-hidden="true" />
          Loading worker snapshot…
        </div>
      ) : snapshot ? (
        <SnapshotContents snapshot={snapshot} onRunAutomation={onRunAutomation} runningJobId={runningJobId} />
      ) : null}
    </section>
  );
}
