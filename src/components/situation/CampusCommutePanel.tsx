import * as React from "react";
import { motion } from "motion/react";
import {
  Activity,
  BookOpen,
  CalendarClock,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Clock,
  Copy,
  ExternalLink,
  GitBranch,
  GraduationCap,
  MapPin,
  RefreshCw,
  Tag,
} from "lucide-react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import {
  asRecord,
  extractArray,
  extractProfileSummary,
} from "@/components/situation/pulse-helpers";
import { Badge } from "@/components/ui/badge";
import { EmptyState } from "@/components/ui/empty-state";
import { ScrollArea } from "@/components/ui/scroll-area";
import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import {
  extractHealthBaseline,
  formatShortTimestamp,
  humanizeJourneyType,
  humanizeSlug,
  stripEmojis,
} from "@/lib/humanize";
import { cn } from "@/lib/utils";
import type { JourneyEntry, PulseData } from "@/types/nexus";

export interface CampusCommutePanelProps {
  pulse: PulseData | null;
  radarSyncing?: boolean;
  campusError?: string | null;
  onRefresh?: () => void;
  onSyncCampus?: () => void;
  onCancelCampus?: () => void;
  onAskFriday?: import("@/types/nexus").AskFriday;
  syncFeedback?: string | null;
  campusSyncBusy?: boolean;
  onSyncRadar?: () => void;
}

type RadarTab = "journey" | "deals" | "github";

const JOURNEY_PAGE_SIZE = 5;

function campusLink(value: string | undefined, kind: "activity" | "course"): string | undefined {
  if (!value) return;
  try {
    const url = new URL(value);
    if (url.origin !== "https://kuliahonline.undira.ac.id" || url.username || url.password) return;
    const supportedPath = kind === "course" ? /^\/course\/view\.php$/ : /^\/mod\/(assign|quiz|forum)\/view\.php$/;
    return supportedPath.test(url.pathname) ? value : undefined;
  } catch {
    return undefined;
  }
}

function formatGenericItem(item: unknown): {
  primary: string;
  secondary?: string;
  url?: string;
  badge?: string;
  discountPct?: number;
  starsToday?: number;
  quickTry?: string;
} {
  if (typeof item === "string" || typeof item === "number") {
    return { primary: stripEmojis(String(item)) };
  }
  const rec = asRecord(item);
  if (!rec) {
    return { primary: stripEmojis(String(item)) };
  }
  const primary = stripEmojis(
    String(
      rec.title ?? rec.course ?? rec.name ?? rec.repo ?? rec.subject ?? "Item",
    ),
  );
  const secondaryParts: string[] = [];
  for (const field of [
    "time",
    "room",
    "due",
    "original_idr",
    "final_idr",
    "price_idr",
    "price",
    "discount",
    "end_date",
    "stars_gained",
    "stars",
    "summary",
    "description",
    "status",
  ]) {
    const val = rec[field];
    if (val !== undefined && val !== null && String(val).trim() !== "") {
      secondaryParts.push(stripEmojis(String(val)));
    }
  }
  const badge =
    typeof rec.platform === "string"
      ? rec.platform
      : typeof rec.language === "string"
        ? rec.language
        : typeof rec.discount_pct === "number" && rec.discount_pct > 0
          ? `-${rec.discount_pct}%`
          : undefined;

  return {
    primary,
    secondary:
      secondaryParts.length > 0 ? secondaryParts.join(" · ") : undefined,
    url: typeof rec.url === "string" ? rec.url : undefined,
    badge,
    discountPct:
      typeof rec.discount_pct === "number" ? rec.discount_pct : undefined,
    starsToday:
      typeof rec.stars_today_num === "number" ? rec.stars_today_num : undefined,
    quickTry:
      typeof rec.quick_try === "string" && rec.quick_try.trim()
        ? rec.quick_try.trim()
        : undefined,
  };
}

function formatJourneyTitle(raw: string): string {
  const cleaned = stripEmojis(raw);
  if (/^[a-z0-9_-]+$/i.test(cleaned) && /[-_]/.test(cleaned)) {
    return humanizeSlug(cleaned);
  }
  return cleaned;
}

export function CampusCommutePanel({
  pulse,
  radarSyncing = false,
  campusError,
  onRefresh,
  onSyncCampus,
  onCancelCampus,
  onAskFriday,
  syncFeedback,
  campusSyncBusy,
  onSyncRadar,
}: CampusCommutePanelProps) {
  const reducedMotion = usePrefersReducedMotion();
  const [radarTab, setRadarTab] = React.useState<RadarTab>("journey");
  const [journeyPage, setJourneyPage] = React.useState(0);
  const [expandedJourneyKey, setExpandedJourneyKey] = React.useState<
    string | null
  >(null);
  const [copiedKey, setCopiedKey] = React.useState<string | null>(null);

  const profileUser = asRecord(pulse?.profile?.user);
  const metrics = asRecord(profileUser?.metrics);
  const ageNum = typeof profileUser?.age === "number" ? profileUser.age : 22;
  const healthBaseline = extractHealthBaseline(metrics);
  const profileSummary = React.useMemo(
    () => extractProfileSummary(pulse?.profile ?? null),
    [pulse?.profile],
  );

  // Interactive Weight & Deficit Trajectory State (persisted to localStorage)
  const [targetWeightKg, setTargetWeightKg] = React.useState<number>(() => {
    try {
      const saved = window.localStorage.getItem("aoi.health.targetWeightKg");
      const parsed = saved ? Number(saved) : NaN;
      if (Number.isFinite(parsed) && parsed >= 40 && parsed <= 180) return parsed;
    } catch {
      // ignore storage unavailability
    }
    return 69;
  });
  const [dailyDeficitKcal, setDailyDeficitKcal] = React.useState<number>(() => {
    try {
      const saved = window.localStorage.getItem("aoi.health.dailyDeficitKcal");
      const parsed = saved ? Number(saved) : NaN;
      if (Number.isFinite(parsed) && parsed >= 100 && parsed <= 1500) return parsed;
    } catch {
      // ignore storage unavailability
    }
    return 500;
  });

  React.useEffect(() => {
    try {
      const hasSaved = window.localStorage.getItem("aoi.health.targetWeightKg");
      if (!hasSaved && healthBaseline?.healthyCeilingKg) {
        setTargetWeightKg(Math.round(healthBaseline.healthyCeilingKg));
      }
    } catch {
      if (healthBaseline?.healthyCeilingKg) {
        setTargetWeightKg(Math.round(healthBaseline.healthyCeilingKg));
      }
    }
  }, [healthBaseline?.healthyCeilingKg]);

  React.useEffect(() => {
    try {
      window.localStorage.setItem("aoi.health.targetWeightKg", String(targetWeightKg));
    } catch {
      // ignore
    }
  }, [targetWeightKg]);

  React.useEffect(() => {
    try {
      window.localStorage.setItem("aoi.health.dailyDeficitKcal", String(dailyDeficitKcal));
    } catch {
      // ignore
    }
  }, [dailyDeficitKcal]);

  const weightPlan = React.useMemo(() => {
    if (
      !healthBaseline ||
      healthBaseline.weightKg === null ||
      healthBaseline.heightCm === null
    ) {
      return null;
    }
    const startKg = healthBaseline.weightKg;
    const heightCm = healthBaseline.heightCm;
    const bmr = Math.round(10 * startKg + 6.25 * heightCm - 5 * ageNum + 5);
    const tdee = Math.round(bmr * 1.35);
    const targetCalories = Math.max(1350, tdee - dailyDeficitKcal);
    const loseKg = Math.max(0, startKg - targetWeightKg);
    const weeks =
      loseKg > 0
        ? Math.max(1, Math.ceil((loseKg * 7700) / (dailyDeficitKcal * 7)))
        : 0;

    const points: Array<{ week: string; kg: number }> = [];
    const steps = 6;
    for (let i = 0; i <= steps; i++) {
      const ratio = i / steps;
      const wNum = Math.round(weeks * ratio);
      const projectedKg = Number((startKg - loseKg * ratio).toFixed(1));
      points.push({
        week: i === 0 ? "Now" : `W${wNum}`,
        kg: projectedKg,
      });
    }

    return {
      bmr,
      tdee,
      targetCalories,
      weeks,
      loseKg: Number(loseKg.toFixed(1)),
      points,
    };
  }, [ageNum, dailyDeficitKcal, healthBaseline, targetWeightKg]);

  const legacySchedule = extractArray(pulse?.campus ?? null, [
    "schedule",
    "classes",
    "today",
  ]);
  const legacyTasks = extractArray(pulse?.campus ?? null, [
    "tasks",
    "assignments",
    "pending",
  ]);
  const courses = extractArray(pulse?.campus ?? null, ["courses"]);
  const campusSchedule = legacySchedule.length ? legacySchedule : courses;
  const campusTasks = legacyTasks.length ? legacyTasks : courses.flatMap((course) => {
    const record = asRecord(course);
    return ["assignments", "quizzes", "forums"].flatMap((group) =>
      extractArray(record, [group]).filter((activity) => asRecord(activity)?.needs_action === true),
    );
  });
  const gamingDeals = extractArray(pulse?.gaming ?? null, [
    "deals",
    "items",
    "games",
  ]);
  const githubRepos = extractArray(pulse?.github ?? null, [
    "repos",
    "items",
    "trending",
  ]);

  const dealsChartData = React.useMemo(() => {
    return gamingDeals
      .map((item) => formatGenericItem(item))
      .filter((d) => typeof d.discountPct === "number" && d.discountPct > 0)
      .slice(0, 6)
      .map((d) => ({
        name: d.primary.length > 14 ? `${d.primary.slice(0, 13)}…` : d.primary,
        discount: d.discountPct ?? 0,
        fullTitle: d.primary,
        fill: (d.discountPct ?? 0) >= 100 ? "#22c55e" : "#3b82f6",
      }));
  }, [gamingDeals]);

  const githubChartData = React.useMemo(() => {
    return githubRepos
      .map((item) => formatGenericItem(item))
      .filter((r) => typeof r.starsToday === "number" && r.starsToday > 0)
      .slice(0, 6)
      .map((r) => {
        const shortRepo = r.primary.split("/").pop() || r.primary;
        return {
          name: shortRepo.length > 14 ? `${shortRepo.slice(0, 13)}…` : shortRepo,
          starsToday: r.starsToday ?? 0,
          fullRepo: r.primary,
        };
      });
  }, [githubRepos]);

  // Deduplicate repeated titles while preserving newest entry first
  const journeyEntries: JourneyEntry[] = React.useMemo(() => {
    const reversed = [...(pulse?.journey ?? [])].reverse();
    const seen = new Set<string>();
    const unique: JourneyEntry[] = [];
    for (const entry of reversed) {
      const key = `${entry.type}::${entry.title}`.toLowerCase();
      if (seen.has(key)) continue;
      seen.add(key);
      unique.push(entry);
    }
    return unique;
  }, [pulse?.journey]);

  const totalPages = Math.max(
    1,
    Math.ceil(journeyEntries.length / JOURNEY_PAGE_SIZE),
  );
  const safePage = Math.min(journeyPage, totalPages - 1);
  const pageEntries = journeyEntries.slice(
    safePage * JOURNEY_PAGE_SIZE,
    (safePage + 1) * JOURNEY_PAGE_SIZE,
  );

  React.useEffect(() => {
    setJourneyPage(0);
  }, [journeyEntries.length]);

  const handleCopyCommand = async (key: string, command: string) => {
    try {
      await navigator.clipboard.writeText(command);
      setCopiedKey(key);
      window.setTimeout(() => {
        setCopiedKey((prev) => (prev === key ? null : prev));
      }, 1800);
    } catch {
      // Ignore clipboard failures in restricted environments
    }
  };

  const cardMotion = (delay: number) =>
    reducedMotion
      ? {}
      : {
          initial: { opacity: 0, y: 8 },
          animate: { opacity: 1, y: 0 },
          transition: { duration: 0.24, delay, ease: "easeOut" as const },
        };

  return (
    <section
      aria-label="Campus, Commute, and Radar"
      className="grid grid-cols-1 gap-4 lg:grid-cols-2 lg:items-stretch"
    >
      {/* Card 1: UNDIRA & Commute + Interactive Health Planner */}
      <motion.article
        {...cardMotion(0.08)}
        className="@container/card surface-card flex min-w-0 flex-col overflow-hidden transition-colors duration-200 hover:border-[var(--border-default)] lg:h-[540px]"
      >
        <header className="flex h-12 shrink-0 items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-4">
          <div className="flex min-w-0 items-center gap-2">
            <GraduationCap
              className="size-4 shrink-0 text-[var(--text-secondary)]"
              strokeWidth={1.5}
            />
            <h2 className="truncate text-sm font-medium text-[var(--text-primary)]">
              UNDIRA, Commute &amp; Health
            </h2>
          </div>
          <Badge variant={pulse?.campus ? "success" : "neutral"}>
            {pulse?.campus ? "Live" : "Profile"}
          </Badge>
        </header>

        <ScrollArea className="min-h-0 flex-1">
          <div className="divide-y divide-[var(--border-subtle)]">
            {/* Commute & Workplace (non-clipped wrapping text) */}
            <div className="space-y-3 p-4">
              <dl className="grid grid-cols-1 gap-2.5 @[340px]/card:grid-cols-2">
                <div className="min-w-0 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-3">
                  <dt className="flex items-center gap-1.5 text-xs text-[var(--text-secondary)]">
                    <MapPin className="size-3.5 shrink-0" strokeWidth={1.5} />
                    <span>Schedule Window</span>
                  </dt>
                  <dd className="mt-1 break-words text-[13px] font-medium leading-snug text-[var(--text-primary)]">
                    {profileSummary.scheduleWindow}
                  </dd>
                </div>
                <div className="min-w-0 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-3">
                  <dt className="flex items-center gap-1.5 text-xs text-[var(--text-secondary)]">
                    <Clock className="size-3.5 shrink-0" strokeWidth={1.5} />
                    <span>Workplace</span>
                  </dt>
                  <dd className="mt-1 break-words text-[13px] font-medium leading-snug text-[var(--text-primary)]">
                    {profileSummary.workplaceLabel}
                    {profileSummary.workHoursLabel
                      ? ` · ${profileSummary.workHoursLabel}`
                      : ""}
                  </dd>
                </div>
              </dl>

              {/* Interactive Weight & Calorie Deficit Planner */}
              {healthBaseline && weightPlan ? (
                <div className="space-y-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="flex items-center gap-1.5 text-xs font-medium text-[var(--text-secondary)]">
                      <Activity className="size-3.5" strokeWidth={1.5} />
                      <span>Weight Trajectory Planner</span>
                    </span>
                    {healthBaseline.targetLabel && (
                      <Badge variant="accent">
                        {healthBaseline.targetLabel}
                      </Badge>
                    )}
                  </div>

                  <div className="grid grid-cols-2 gap-2 text-center sm:grid-cols-4">
                    <div className="rounded border border-[var(--border-subtle)] bg-[var(--surface-1)]/60 px-2 py-1.5">
                      <span className="block text-[10px] text-[var(--text-muted)]">
                        Current
                      </span>
                      <span className="font-mono-tabular text-xs font-medium text-[var(--text-primary)]">
                        {healthBaseline.weightKg} kg
                      </span>
                    </div>
                    <div className="rounded border border-[var(--border-subtle)] bg-[var(--surface-1)]/60 px-2 py-1.5">
                      <span className="block text-[10px] text-[var(--text-muted)]">
                        BMI
                      </span>
                      <span className="font-mono-tabular text-xs font-medium text-[var(--text-primary)]">
                        {healthBaseline.bmi}
                      </span>
                    </div>
                    <div className="rounded border border-[var(--border-subtle)] bg-[var(--surface-1)]/60 px-2 py-1.5">
                      <span className="block text-[10px] text-[var(--text-muted)]">
                        Daily Cap
                      </span>
                      <span className="font-mono-tabular text-xs font-medium text-[var(--accent-soft)]">
                        {weightPlan.targetCalories} kcal
                      </span>
                    </div>
                    <div className="rounded border border-[var(--border-subtle)] bg-[var(--surface-1)]/60 px-2 py-1.5">
                      <span className="block text-[10px] text-[var(--text-muted)]">
                        ETA
                      </span>
                      <span className="font-mono-tabular text-xs font-medium text-[var(--status-success)]">
                        {weightPlan.weeks}w
                      </span>
                    </div>
                  </div>

                  {/* Interactive Deficit & Target Controls */}
                  <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                    <div className="flex items-center gap-1">
                      <span className="text-[var(--text-muted)]">Target:</span>
                      {[65, 69, 75, 82].map((kg) => (
                        <button
                          key={kg}
                          type="button"
                          onClick={() => setTargetWeightKg(kg)}
                          className={cn(
                            "rounded border px-1.5 py-0.5 font-mono-tabular transition-colors",
                            targetWeightKg === kg
                              ? "border-[var(--accent-signal)] bg-[var(--accent-signal)]/20 text-[var(--text-primary)]"
                              : "border-[var(--border-subtle)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                          )}
                        >
                          {kg}kg
                        </button>
                      ))}
                    </div>
                    <div className="flex items-center gap-1">
                      <span className="text-[var(--text-muted)]">Deficit:</span>
                      {[300, 500, 750].map((kcal) => (
                        <button
                          key={kcal}
                          type="button"
                          onClick={() => setDailyDeficitKcal(kcal)}
                          className={cn(
                            "rounded border px-1.5 py-0.5 font-mono-tabular transition-colors",
                            dailyDeficitKcal === kcal
                              ? "border-[var(--accent-signal)] bg-[var(--accent-signal)]/20 text-[var(--text-primary)]"
                              : "border-[var(--border-subtle)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                          )}
                        >
                          -{kcal}
                        </button>
                      ))}
                    </div>
                  </div>

                  {/* Real Weight Trajectory Curve */}
                  <div
                    role="img"
                    aria-label={`Projected weight curve to ${targetWeightKg}kg`}
                    className="h-[100px] w-full min-w-0"
                  >
                    <ResponsiveContainer width="100%" height="100%">
                      <AreaChart
                        data={weightPlan.points}
                        margin={{ top: 4, right: 8, left: -24, bottom: 0 }}
                      >
                        <defs>
                          <linearGradient id="weightGrad" x1="0" y1="0" x2="0" y2="1">
                            <stop offset="5%" stopColor="#22c55e" stopOpacity={0.3} />
                            <stop offset="95%" stopColor="#22c55e" stopOpacity={0} />
                          </linearGradient>
                        </defs>
                        <CartesianGrid
                          stroke="var(--chart-grid)"
                          strokeDasharray="3 3"
                          vertical={false}
                        />
                        <XAxis
                          dataKey="week"
                          tick={{ fill: "#71717a", fontSize: 10 }}
                          axisLine={false}
                          tickLine={false}
                        />
                        <YAxis
                          domain={["dataMin - 2", "dataMax + 2"]}
                          tick={{ fill: "#71717a", fontSize: 10 }}
                          axisLine={false}
                          tickLine={false}
                        />
                        <Tooltip
                          cursor={{
                            stroke: "var(--border-strong)",
                            strokeDasharray: "3 3",
                          }}
                          formatter={(val) => [`${val} kg`, "Projected"]}
                          contentStyle={{
                            backgroundColor: "var(--chart-tooltip-bg)",
                            border: "1px solid var(--chart-tooltip-border)",
                            borderRadius: "8px",
                            fontSize: "11px",
                            color: "var(--text-primary)",
                          }}
                        />
                        <Area
                          type="monotone"
                          dataKey="kg"
                          stroke="#22c55e"
                          strokeWidth={2}
                          fill="url(#weightGrad)"
                          isAnimationActive={!reducedMotion}
                        />
                      </AreaChart>
                    </ResponsiveContainer>
                  </div>

                  {healthBaseline.progressPct !== null &&
                    healthBaseline.healthyCeilingKg !== null && (
                      <div className="space-y-1">
                        <div className="flex items-center justify-between text-xs text-[var(--text-secondary)]">
                          <span>
                            Healthy BMI target (BMR {weightPlan.bmr} · TDEE{" "}
                            {weightPlan.tdee} kcal)
                          </span>
                          <span className="font-mono-tabular">
                            ≤ {healthBaseline.healthyCeilingKg} kg
                          </span>
                        </div>
                        <div
                          role="progressbar"
                          aria-label="Healthy BMI progress"
                          aria-valuenow={healthBaseline.progressPct}
                          aria-valuemin={0}
                          aria-valuemax={100}
                          className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--surface-3)]"
                        >
                          <motion.div
                            initial={reducedMotion ? false : { width: 0 }}
                            animate={{
                              width: `${Math.max(8, healthBaseline.progressPct)}%`,
                            }}
                            transition={{ duration: 0.6, ease: "easeOut" }}
                            className="h-full rounded-full bg-[var(--accent-signal)]"
                          />
                        </div>
                      </div>
                    )}
                </div>
              ) : metrics && Object.keys(metrics).length > 0 ? (
                <dl className="grid grid-cols-2 gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-3">
                  {Object.entries(metrics).map(([k, v]) => (
                    <div key={k} className="min-w-0">
                      <dt className="truncate text-xs text-[var(--text-secondary)]">
                        {humanizeSlug(k)}
                      </dt>
                      <dd className="mt-0.5 truncate font-mono-tabular text-[13px] font-medium text-[var(--text-primary)]">
                        {stripEmojis(String(v))}
                      </dd>
                    </div>
                  ))}
                </dl>
              ) : null}

              {profileSummary.triggers.length > 0 && (
                <div className="flex flex-wrap gap-1.5">
                  {profileSummary.triggers.map((trigger) => (
                    <Badge key={trigger} variant="neutral">
                      {trigger}
                    </Badge>
                  ))}
                </div>
              )}
            </div>

            {/* Campus Schedule & Tasks */}
            <div className="space-y-3 p-4">
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-[13px] font-medium text-[var(--text-secondary)]">
                  Campus Schedule &amp; Tasks
                </h3>
                {onSyncCampus ? (
                  <div className="flex items-center gap-2">
                    <button type="button" onClick={onSyncCampus} disabled={campusSyncBusy}
                      className="text-xs font-medium text-[var(--accent-soft)] hover:underline disabled:opacity-50">
                      Sync KULON
                    </button>
                    {onCancelCampus && (
                      <button type="button" onClick={onCancelCampus} disabled={campusSyncBusy}
                        className="text-xs font-medium text-[var(--text-secondary)] hover:underline disabled:opacity-50">
                        Cancel sync
                      </button>
                    )}
                  </div>
                ) : pulse?.campus ? (
                  <span className="font-mono-tabular text-xs text-[var(--text-muted)]">
                    {campusSchedule.length + campusTasks.length} items
                  </span>
                ) : onSyncRadar ? (
                  <button
                    type="button"
                    onClick={onSyncRadar}
                    disabled={radarSyncing}
                    className="inline-flex items-center gap-1 text-xs font-medium text-[var(--accent-soft)] hover:text-[var(--text-primary)] disabled:opacity-50"
                  >
                    <RefreshCw
                      className={radarSyncing ? "size-3 animate-spin" : "size-3"}
                      strokeWidth={1.5}
                    />
                    <span>Sync Kulon</span>
                  </button>
                ) : null}
              </div>
              {syncFeedback && <p role="status" className="text-xs text-[var(--text-secondary)]">{syncFeedback}</p>}

              {!pulse?.campus ? (
                <EmptyState
                  compact
                  icon={<CalendarClock className="size-4" strokeWidth={1.5} />}
                  title="Campus schedule not synced"
                  description={
                    campusError ||
                    "Live UNDIRA classes and assignment deadlines appear when the VPS bridge syncs."
                  }
                  action={
                    !onSyncCampus && (onSyncRadar || onRefresh)
                      ? {
                          label: onSyncRadar ? "Refresh campus cache" : "Refresh",
                          onClick: () => (onSyncRadar ?? onRefresh)?.(),
                        }
                      : undefined
                  }
                />
              ) : campusSchedule.length === 0 && campusTasks.length === 0 ? (
                <EmptyState
                  compact
                  icon={<CalendarClock className="size-4" strokeWidth={1.5} />}
                  title="Schedule is clear"
                  description="No active classes or pending campus tasks in the latest sync."
                />
              ) : (
                <div className="space-y-3">
                  {campusSchedule.length > 0 && (
                    <ul className="divide-y divide-[var(--border-subtle)] rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/50">
                      {campusSchedule.map((entry, idx) => {
                        const row = formatGenericItem(entry);
                        const url = campusLink(row.url, "course");
                        return (
                          <li
                            key={`${row.primary}-${idx}`}
                            className="px-3 py-2.5"
                          >
                            <div className="text-[13px] font-medium text-[var(--text-primary)]">
                              {url ? <a href={url} target="_blank" rel="noreferrer" className="hover:underline">{row.primary}</a> : row.primary}
                            </div>
                            {row.secondary && (
                              <div className="mt-0.5 font-mono-tabular text-xs text-[var(--text-secondary)]">
                                {row.secondary}
                              </div>
                            )}
                          </li>
                        );
                      })}
                    </ul>
                  )}

                  {campusTasks.length > 0 && (
                    <ul className="divide-y divide-[var(--border-subtle)] rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/50">
                      {campusTasks.map((task, idx) => {
                        const row = formatGenericItem(task);
                        const url = campusLink(row.url, "activity");
                        return (
                          <li
                            key={`${row.primary}-${idx}`}
                            className="px-3 py-2.5"
                          >
                            <div className="text-[13px] font-medium text-[var(--text-primary)]">
                              {url ? <a href={url} target="_blank" rel="noreferrer" className="hover:underline">{row.primary}</a> : row.primary}
                            </div>
                            {row.secondary && (
                              <div className="mt-0.5 font-mono-tabular text-xs text-[var(--text-secondary)]">
                                {row.secondary}
                              </div>
                            )}
                            {url && onAskFriday && (
                              <button type="button" className="mt-1 text-xs text-[var(--accent-soft)] hover:underline"
                                onClick={() => onAskFriday("Jelaskan tugas ini dan bantu buat checklist pengerjaannya.", {
                                  kind: "kulon_activity", source_id: url, label: row.primary,
                                })}>
                                Ask Friday
                              </button>
                            )}
                          </li>
                        );
                      })}
                    </ul>
                  )}
                </div>
              )}
            </div>
          </div>
        </ScrollArea>
      </motion.article>

      {/* Card 2: Radar & Learning Journey with Live Charts */}
      <motion.article
        {...cardMotion(0.14)}
        className="@container/card surface-card flex min-w-0 flex-col overflow-hidden transition-colors duration-200 hover:border-[var(--border-default)] lg:h-[540px]"
      >
        <header className="flex h-12 shrink-0 items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-4">
          <div className="flex min-w-0 items-center gap-2">
            <BookOpen
              className="size-4 shrink-0 text-[var(--text-secondary)]"
              strokeWidth={1.5}
            />
            <h2 className="truncate text-sm font-medium text-[var(--text-primary)]">
              Radar &amp; Journey
            </h2>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <span className="font-mono-tabular text-xs text-[var(--text-muted)]">
              {journeyEntries.length} milestones
            </span>
            {onSyncRadar && (
              <button
                type="button"
                onClick={onSyncRadar}
                disabled={radarSyncing}
                aria-label="Sync live radar feeds"
                className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2 text-[11px] font-medium text-[var(--text-secondary)] transition-colors hover:border-[var(--border-default)] hover:text-[var(--text-primary)] disabled:opacity-50"
              >
                <RefreshCw
                  className={radarSyncing ? "size-3 animate-spin" : "size-3"}
                  strokeWidth={1.5}
                />
                <span>{radarSyncing ? "Syncing" : "Sync"}</span>
              </button>
            )}
          </div>
        </header>

        {/* Dedicated sub-bar for animated tabs */}
        <div className="shrink-0 border-b border-[var(--border-subtle)] px-4 py-2">
          <div
            role="tablist"
            aria-label="Radar and journey feeds"
            className="grid grid-cols-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-0.5"
          >
            {(
              [
                {
                  id: "journey",
                  label: "Journey",
                  count: journeyEntries.length,
                },
                { id: "deals", label: "Deals", count: gamingDeals.length },
                { id: "github", label: "GitHub", count: githubRepos.length },
              ] as const
            ).map((tab) => {
              const selected = radarTab === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={selected}
                  onClick={() => setRadarTab(tab.id)}
                  className={cn(
                    "relative inline-flex min-h-[32px] items-center justify-center gap-1.5 rounded-md px-2 py-1 text-xs font-medium transition-colors duration-150",
                    selected
                      ? "text-[var(--text-primary)]"
                      : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                  )}
                >
                  {selected && (
                    <motion.span
                      layoutId="radar-tab-pill"
                      transition={
                        reducedMotion
                          ? { duration: 0 }
                          : { type: "spring", visualDuration: 0.22, bounce: 0 }
                      }
                      className="absolute inset-0 rounded-md bg-[var(--surface-2)]"
                    />
                  )}
                  <span className="relative z-10">{tab.label}</span>
                  {tab.count > 0 && (
                    <span className="relative z-10 font-mono-tabular text-[11px] text-[var(--text-muted)]">
                      {tab.count}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        </div>

        <ScrollArea className="min-h-0 flex-1">
          <div className="p-4">
            {radarTab === "journey" && (
              <motion.div
                key="tab-journey"
                initial={reducedMotion ? false : { opacity: 0, y: 4 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.16, ease: "easeOut" }}
              >
                {journeyEntries.length === 0 ? (
                  <EmptyState
                    icon={<BookOpen className="size-4" strokeWidth={1.5} />}
                    title="No learning milestones yet"
                    description="Skills created, learned rules, and protocol changes are recorded here."
                  />
                ) : (
                  <ul className="divide-y divide-[var(--border-subtle)] rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/40">
                    {pageEntries.map((entry, idx) => {
                      const entryKey = `${entry.timestamp}-${entry.title}-${safePage}-${idx}`;
                      const isExpanded = expandedJourneyKey === entryKey;
                      const badgeMeta = humanizeJourneyType(entry.type);
                      const cleanDetails = stripEmojis(entry.details || "");
                      const formattedTime = formatShortTimestamp(
                        entry.timestamp,
                      );

                      return (
                        <li key={entryKey}>
                          <button
                            type="button"
                            aria-expanded={isExpanded}
                            onClick={() =>
                              setExpandedJourneyKey((prev) =>
                                prev === entryKey ? null : entryKey,
                              )
                            }
                            className="flex w-full flex-col gap-1.5 px-3.5 py-3 text-left transition-colors duration-150 hover:bg-[var(--surface-2)]/60"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="min-w-0 truncate text-[13px] font-medium text-[var(--text-primary)]">
                                {formatJourneyTitle(entry.title)}
                              </span>
                              <div className="flex shrink-0 items-center gap-1.5">
                                <Badge variant={badgeMeta.tone}>
                                  {badgeMeta.label}
                                </Badge>
                                <ChevronDown
                                  className={cn(
                                    "size-3.5 text-[var(--text-muted)] transition-transform duration-200",
                                    isExpanded && "rotate-180",
                                  )}
                                  strokeWidth={1.5}
                                />
                              </div>
                            </div>

                            {cleanDetails && (
                              <p
                                className={cn(
                                  "text-xs leading-relaxed text-[var(--text-secondary)]",
                                  !isExpanded && "line-clamp-1",
                                )}
                              >
                                {cleanDetails}
                              </p>
                            )}

                            {formattedTime && (
                              <span className="font-mono-tabular text-[11px] text-[var(--text-muted)]">
                                {formattedTime}
                              </span>
                            )}
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </motion.div>
            )}

            {radarTab === "deals" && (
              <motion.div
                key="tab-deals"
                initial={reducedMotion ? false : { opacity: 0, y: 4 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.16, ease: "easeOut" }}
                className="space-y-3"
              >
                {dealsChartData.length > 0 && (
                  <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/50 p-3">
                    <div className="mb-1 flex items-center justify-between text-[11px] text-[var(--text-muted)]">
                      <span>Discount Depth (%)</span>
                      <span className="font-mono-tabular">
                        {dealsChartData.length} top drops
                      </span>
                    </div>
                    <div
                      role="img"
                      aria-label="Steam and Epic discount chart"
                      className="h-[115px] w-full min-w-0"
                    >
                      <ResponsiveContainer width="100%" height="100%">
                        <BarChart
                          data={dealsChartData}
                          margin={{ top: 4, right: 6, left: -24, bottom: 0 }}
                        >
                          <CartesianGrid
                            stroke="var(--chart-grid)"
                            strokeDasharray="3 3"
                            vertical={false}
                          />
                          <XAxis
                            dataKey="name"
                            tick={{ fill: "var(--chart-axis)", fontSize: 10 }}
                            axisLine={false}
                            tickLine={false}
                          />
                          <YAxis
                            domain={[0, 100]}
                            tick={{ fill: "#71717a", fontSize: 10 }}
                            axisLine={false}
                            tickLine={false}
                            unit="%"
                          />
                          <Tooltip
                            cursor={{ fill: "var(--border-subtle)" }}
                            formatter={(val, _name, item) => [
                              `${val}% off`,
                              item?.payload?.fullTitle || "Deal",
                            ]}
                            contentStyle={{
                              backgroundColor: "var(--chart-tooltip-bg)",
                              border: "1px solid var(--chart-tooltip-border)",
                              borderRadius: "8px",
                              fontSize: "11px",
                              color: "var(--text-primary)",
                            }}
                          />
                          <Bar
                            dataKey="discount"
                            radius={[4, 4, 0, 0]}
                            isAnimationActive={!reducedMotion}
                          >
                            {dealsChartData.map((d) => (
                              <Cell key={d.fullTitle} fill={d.fill} />
                            ))}
                          </Bar>
                        </BarChart>
                      </ResponsiveContainer>
                    </div>
                  </div>
                )}

                {gamingDeals.length > 0 ? (
                  <ul className="divide-y divide-[var(--border-subtle)] rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/40">
                    {gamingDeals.map((deal, idx) => {
                      const row = formatGenericItem(deal);
                      return (
                        <li
                          key={`${row.primary}-${idx}`}
                          className="flex items-start justify-between gap-2 px-3.5 py-3"
                        >
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-2">
                              {row.url ? (
                                <a
                                  href={row.url}
                                  target="_blank"
                                  rel="noreferrer"
                                  className="inline-flex min-w-0 items-center gap-1 text-[13px] font-medium text-[var(--accent-soft)] hover:underline"
                                >
                                  <span className="truncate">{row.primary}</span>
                                  <ExternalLink className="size-3 shrink-0" strokeWidth={1.5} />
                                </a>
                              ) : (
                                <span className="text-[13px] font-medium text-[var(--text-primary)]">
                                  {row.primary}
                                </span>
                              )}
                            </div>
                            {row.secondary && (
                              <div className="mt-0.5 font-mono-tabular text-xs text-[var(--text-secondary)]">
                                {row.secondary}
                              </div>
                            )}
                          </div>
                          {row.badge && (
                            <Badge
                              variant={
                                row.discountPct === 100 ? "success" : "accent"
                              }
                            >
                              {row.badge}
                            </Badge>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                ) : (
                  <EmptyState
                    icon={<Tag className="size-4" strokeWidth={1.5} />}
                    title="No gaming deals cached"
                    description="Steam and Dota 2 IDR price drops populate when the live VPS radar syncs."
                    action={
                      onSyncRadar || onRefresh
                        ? {
                            label: "Refresh Radar",
                            onClick: onSyncRadar || onRefresh!,
                          }
                        : undefined
                    }
                  />
                )}
              </motion.div>
            )}

            {radarTab === "github" && (
              <motion.div
                key="tab-github"
                initial={reducedMotion ? false : { opacity: 0, y: 4 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.16, ease: "easeOut" }}
                className="space-y-3"
              >
                {githubChartData.length > 0 && (
                  <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/50 p-3">
                    <div className="mb-1 flex items-center justify-between text-[11px] text-[var(--text-muted)]">
                      <span>Daily Star Velocity</span>
                      <span className="font-mono-tabular">GitHub Trending</span>
                    </div>
                    <div
                      role="img"
                      aria-label="GitHub trending stars gained today chart"
                      className="h-[115px] w-full min-w-0"
                    >
                      <ResponsiveContainer width="100%" height="100%">
                        <BarChart
                          data={githubChartData}
                          margin={{ top: 4, right: 6, left: -18, bottom: 0 }}
                        >
                          <CartesianGrid
                            stroke="var(--chart-grid)"
                            strokeDasharray="3 3"
                            vertical={false}
                          />
                          <XAxis
                            dataKey="name"
                            tick={{ fill: "var(--chart-axis)", fontSize: 10 }}
                            axisLine={false}
                            tickLine={false}
                          />
                          <YAxis
                            tick={{ fill: "#71717a", fontSize: 10 }}
                            axisLine={false}
                            tickLine={false}
                          />
                          <Tooltip
                            cursor={{ fill: "var(--border-subtle)" }}
                            formatter={(val, _name, item) => [
                              `+${val} stars today`,
                              item?.payload?.fullRepo || "Repo",
                            ]}
                            contentStyle={{
                              backgroundColor: "var(--chart-tooltip-bg)",
                              border: "1px solid var(--chart-tooltip-border)",
                              borderRadius: "8px",
                              fontSize: "11px",
                              color: "var(--text-primary)",
                            }}
                          />
                          <Bar
                            dataKey="starsToday"
                            fill="#3b82f6"
                            radius={[4, 4, 0, 0]}
                            isAnimationActive={!reducedMotion}
                          />
                        </BarChart>
                      </ResponsiveContainer>
                    </div>
                  </div>
                )}

                {githubRepos.length > 0 ? (
                  <ul className="divide-y divide-[var(--border-subtle)] rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/40">
                    {githubRepos.map((repo, idx) => {
                      const row = formatGenericItem(repo);
                      const cmdKey = `${row.primary}-${idx}`;
                      return (
                        <li
                          key={cmdKey}
                          className="space-y-1.5 px-3.5 py-3"
                        >
                          <div className="flex items-start justify-between gap-2">
                            {row.url ? (
                              <a
                                href={row.url}
                                target="_blank"
                                rel="noreferrer"
                                className="inline-flex min-w-0 items-center gap-1 font-mono text-[13px] font-medium text-[var(--accent-soft)] hover:underline"
                              >
                                <span className="truncate">{row.primary}</span>
                                <ExternalLink className="size-3 shrink-0" strokeWidth={1.5} />
                              </a>
                            ) : (
                              <span className="font-mono text-[13px] font-medium text-[var(--text-primary)]">
                                {row.primary}
                              </span>
                            )}
                            {row.badge && (
                              <Badge variant="neutral">{row.badge}</Badge>
                            )}
                          </div>
                          {row.secondary && (
                            <div className="text-xs leading-relaxed text-[var(--text-secondary)]">
                              {row.secondary}
                            </div>
                          )}
                          {row.quickTry && (
                            <div className="flex items-center justify-between gap-2 rounded border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2.5 py-1.5">
                              <code className="truncate font-mono text-[11px] text-[var(--text-secondary)]">
                                {row.quickTry}
                              </code>
                              <button
                                type="button"
                                onClick={() =>
                                  void handleCopyCommand(cmdKey, row.quickTry!)
                                }
                                className="inline-flex shrink-0 items-center gap-1 text-[11px] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                              >
                                {copiedKey === cmdKey ? (
                                  <>
                                    <Check className="size-3 text-[var(--status-success)]" />
                                    <span>Copied</span>
                                  </>
                                ) : (
                                  <>
                                    <Copy className="size-3" />
                                    <span>Copy</span>
                                  </>
                                )}
                              </button>
                            </div>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                ) : (
                  <EmptyState
                    icon={<GitBranch className="size-4" strokeWidth={1.5} />}
                    title="No GitHub trending repos cached"
                    description="Viral engineering repositories sync automatically when the VPS bridge is online."
                    action={
                      onSyncRadar || onRefresh
                        ? {
                            label: "Refresh Radar",
                            onClick: onSyncRadar || onRefresh!,
                          }
                        : undefined
                    }
                  />
                )}
              </motion.div>
            )}
          </div>
        </ScrollArea>

        {radarTab === "journey" && journeyEntries.length > JOURNEY_PAGE_SIZE && (
          <footer className="flex h-11 shrink-0 items-center justify-between border-t border-[var(--border-subtle)] px-4 text-xs text-[var(--text-secondary)]">
            <span className="font-mono-tabular">
              {safePage * JOURNEY_PAGE_SIZE + 1}–
              {Math.min(
                (safePage + 1) * JOURNEY_PAGE_SIZE,
                journeyEntries.length,
              )}{" "}
              of {journeyEntries.length}
            </span>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                aria-label="Previous journey page"
                disabled={safePage === 0}
                onClick={() => setJourneyPage((p) => Math.max(0, p - 1))}
                className="inline-flex size-8 items-center justify-center rounded-md border border-[var(--border-subtle)] bg-[var(--surface-2)] text-[var(--text-primary)] transition-colors duration-150 hover:border-[var(--border-default)] disabled:cursor-not-allowed disabled:opacity-40"
              >
                <ChevronLeft className="size-3.5" strokeWidth={1.5} />
              </button>
              <button
                type="button"
                aria-label="Next journey page"
                disabled={safePage >= totalPages - 1}
                onClick={() =>
                  setJourneyPage((p) => Math.min(totalPages - 1, p + 1))
                }
                className="inline-flex size-8 items-center justify-center rounded-md border border-[var(--border-subtle)] bg-[var(--surface-2)] text-[var(--text-primary)] transition-colors duration-150 hover:border-[var(--border-default)] disabled:cursor-not-allowed disabled:opacity-40"
              >
                <ChevronRight className="size-3.5" strokeWidth={1.5} />
              </button>
            </div>
          </footer>
        )}
      </motion.article>
    </section>
  );
}

export default CampusCommutePanel;
