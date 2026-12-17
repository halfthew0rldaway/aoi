import * as React from "react";
import { Activity, Box, Calendar as CalendarIcon, LayoutGrid, RotateCcw } from "lucide-react";

import type { WorkerActivityDay } from "@/types/nexus";

type ActivityRange = 4 | 12;

const CITY_EMERALD_PALETTE = [
  { top: "#1e2228", left: "#15181d", right: "#181c22" }, // level 0
  { top: "#2d6a4f", left: "#1b4332", right: "#24553f" }, // level 1
  { top: "#40916c", left: "#245c43", right: "#317757" }, // level 2
  { top: "#52b788", left: "#2d7a58", right: "#3e9b70" }, // level 3
  { top: "#74c69d", left: "#3d946b", right: "#58b084" }, // level 4
  { top: "#95d5b2", left: "#52ad80", right: "#73c49a" }, // level 5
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

function formatDate(isoDate: string): string {
  const parsed = new Date(`${isoDate}T12:00:00Z`);
  if (Number.isNaN(parsed.getTime())) return isoDate;
  return parsed.toLocaleDateString("en-GB", { day: "numeric", month: "short" });
}

export interface ActivityCityCardProps {
  days: WorkerActivityDay[];
  title?: string;
  subtitle?: string;
  className?: string;
  embedded?: boolean;
}

export function ActivityCityCard({
  days,
  title = "Activity City",
  subtitle = "Daily recorded system, research, and knowledge cadence.",
  className = "",
  embedded = false,
}: ActivityCityCardProps) {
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
  const viewHeight = mode === "heatmap" ? 42 + 7 * 17 : height;
  const weekdayNames = ["M", "T", "W", "T", "F", "S", "S"];
  const isOrbited = orbit.x !== 0 || orbit.y !== 0;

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

  return (
    <section
      className={
        embedded
          ? `flex min-w-0 flex-col justify-between ${className}`
          : `surface-card flex h-full min-w-0 flex-col justify-between p-4 sm:p-5 ${className}`
      }
      aria-labelledby={embedded ? undefined : "activity-city-title"}
      aria-label={embedded ? title : undefined}
    >
      <div>
        <div className="flex flex-wrap items-start justify-between gap-3">
          {!embedded ? (
            <div className="flex items-start gap-3">
              <div className="flex size-9 shrink-0 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] text-emerald-600 dark:text-emerald-300">
                <Activity className="size-4" strokeWidth={1.6} aria-hidden="true" />
              </div>
              <div>
                <h3 id="activity-city-title" className="text-sm font-semibold tracking-tight text-[var(--text-primary)]">
                  {title}
                </h3>
                <p className="mt-0.5 text-xs text-[var(--text-secondary)]">{subtitle}</p>
              </div>
            </div>
          ) : (
            <div className="text-xs text-[var(--text-muted)]">
              4-week / 12-week cadence · 3D / 2D skyline
            </div>
          )}

          <div className="flex flex-wrap items-center gap-2">
            <div className="inline-flex rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-0.5" role="group" aria-label="Activity city range">
              {([4, 12] as const).map((weeks) => (
                <button
                  key={weeks}
                  type="button"
                  aria-pressed={range === weeks}
                  onClick={() => setRange(weeks)}
                  className={`min-h-8 rounded-md px-2.5 text-xs font-medium transition-colors ${
                    range === weeks
                      ? "bg-[var(--surface-3)] text-[var(--text-primary)]"
                      : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                  }`}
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
                className={`inline-flex min-h-8 items-center gap-1.5 rounded-md px-2.5 text-xs font-medium transition-colors ${
                  mode === "city"
                    ? "bg-[var(--surface-3)] text-[var(--text-primary)]"
                    : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                }`}
              >
                <Box className="size-3.5" aria-hidden="true" />
                <span>3D</span>
              </button>
              <button
                type="button"
                aria-pressed={mode === "heatmap"}
                aria-label="heatmap"
                onClick={() => setMode("heatmap")}
                className={`inline-flex min-h-8 items-center gap-1.5 rounded-md px-2.5 text-xs font-medium transition-colors ${
                  mode === "heatmap"
                    ? "bg-[var(--surface-3)] text-[var(--text-primary)]"
                    : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                }`}
              >
                <LayoutGrid className="size-3.5" aria-hidden="true" />
                <span>2D</span>
              </button>
            </div>
          </div>
        </div>

        {/* Balanced 3-Column KPI Strip */}
        <div className="mt-4 grid grid-cols-3 divide-x divide-[var(--border-subtle)] border-y border-[var(--border-subtle)] py-3">
          <div className="pr-3">
            <div className="text-[11px] text-[var(--text-muted)]">Total activity</div>
            <div className="mt-0.5 font-mono-tabular text-base font-semibold tracking-tight text-[var(--text-primary)] sm:text-lg">
              {totalActivity} <span className="text-xs font-normal text-[var(--text-secondary)]">events</span>
            </div>
          </div>
          <div className="px-3">
            <div className="text-[11px] text-[var(--text-muted)]">Daily average</div>
            <div className="mt-0.5 font-mono-tabular text-base font-semibold tracking-tight text-[var(--text-primary)] sm:text-lg">
              {dailyAverage.toFixed(1)} <span className="text-xs font-normal text-[var(--text-secondary)]">/ day</span>
            </div>
          </div>
          <div className="pl-3">
            <div className="text-[11px] text-[var(--text-muted)]">Best streak</div>
            <div className="mt-0.5 font-mono-tabular text-base font-semibold tracking-tight text-[var(--text-primary)] sm:text-lg">
              {bestStreak} <span className="text-xs font-normal text-[var(--text-secondary)]">days</span>
            </div>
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
                style={{
                  transform: mode === "city" ? `perspective(720px) rotateX(${orbit.y}deg) rotateY(${orbit.x}deg)` : undefined,
                  transformOrigin: "center",
                  touchAction: mode === "city" ? "pan-y" : "auto",
                }}
                className={`mx-auto block h-auto max-h-[240px] min-w-[260px] w-full max-w-[490px] overflow-visible ${
                  mode === "city" ? "cursor-grab active:cursor-grabbing transition-transform duration-200 motion-reduce:transition-none" : ""
                }`}
              >
                {mode === "heatmap" &&
                  weekdayNames.map((name, index) => (
                    <text key={`${name}-${index}`} x="10" y={31 + index * 17} fill="var(--text-muted)" fontSize="8" textAnchor="middle">
                      {name}
                    </text>
                  ))}
                {grid}
              </svg>
            </div>
          </>
        ) : (
          <div className="mt-4 rounded-lg border border-dashed border-[var(--border-default)] px-4 py-8 text-center text-xs text-[var(--text-secondary)]">
            Activity skyline will populate as daily runs, research, and knowledge events are recorded.
          </div>
        )}
      </div>

      {sortedDays.length > 0 && (
        <div className="mt-3 flex flex-wrap items-center justify-between gap-3 border-t border-[var(--border-subtle)] pt-3">
          <div className="min-w-0">
            <p className="text-xs font-medium text-[var(--text-primary)]">
              {selectedDay ? formatDate(selectedDay.date) : "Select a day"}
            </p>
            {selectedDay && (
              <p className="mt-0.5 text-xs text-[var(--text-secondary)]">
                {selectedDay.intel_ingestion} Intel items · {selectedDay.automations} automations · {selectedDay.research} research
              </p>
            )}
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
      )}
    </section>
  );
}
