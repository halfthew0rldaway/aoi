import * as React from "react";
import { motion } from "motion/react";
import {
  Activity,
  BookOpen,
  CalendarClock,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Clock,
  GitBranch,
  GraduationCap,
  MapPin,
  Tag,
} from "lucide-react";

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
  onRefresh?: () => void;
  onSyncCampus?: () => void;
}

type RadarTab = "journey" | "deals" | "github";

const JOURNEY_PAGE_SIZE = 5;

function formatGenericItem(item: unknown): {
  primary: string;
  secondary?: string;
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
    "price_idr",
    "price",
    "discount",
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
  return {
    primary,
    secondary:
      secondaryParts.length > 0 ? secondaryParts.join(" · ") : undefined,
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
  onRefresh,
  onSyncCampus,
}: CampusCommutePanelProps) {
  const reducedMotion = usePrefersReducedMotion();
  const [radarTab, setRadarTab] = React.useState<RadarTab>("journey");
  const [journeyPage, setJourneyPage] = React.useState(0);
  const [expandedJourneyKey, setExpandedJourneyKey] = React.useState<
    string | null
  >(null);

  const profileUser = asRecord(pulse?.profile?.user);
  const metrics = asRecord(profileUser?.metrics);
  const healthBaseline = extractHealthBaseline(metrics);
  const profileSummary = React.useMemo(
    () => extractProfileSummary(pulse?.profile ?? null),
    [pulse?.profile],
  );

  const campusSchedule = extractArray(pulse?.campus ?? null, [
    "schedule",
    "classes",
    "today",
  ]);
  const campusTasks = extractArray(pulse?.campus ?? null, [
    "tasks",
    "assignments",
    "pending",
  ]);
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
      {/* Card 1: UNDIRA & Commute + Baseline Health */}
      <motion.article
        {...cardMotion(0.08)}
        className="@container/card surface-card flex min-w-0 flex-col overflow-hidden transition-colors duration-200 hover:border-[var(--border-default)] lg:h-[468px]"
      >
        <header className="flex h-12 shrink-0 items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-4">
          <div className="flex min-w-0 items-center gap-2">
            <GraduationCap
              className="size-4 shrink-0 text-[var(--text-secondary)]"
              strokeWidth={1.5}
            />
            <h2 className="truncate text-sm font-medium text-[var(--text-primary)]">
              UNDIRA &amp; Commute
            </h2>
          </div>
          <Badge variant={pulse?.campus ? "success" : "neutral"}>
            {pulse?.campus ? "Live" : "Profile"}
          </Badge>
        </header>

        <ScrollArea className="min-h-0 flex-1">
          <div className="divide-y divide-[var(--border-subtle)]">
            {/* Commute & Workplace */}
            <div className="space-y-3 p-4">
              <dl className="grid grid-cols-1 gap-2.5 @[320px]/card:grid-cols-2">
                <div className="min-w-0 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-3">
                  <dt className="flex items-center gap-1.5 text-xs text-[var(--text-secondary)]">
                    <MapPin className="size-3.5 shrink-0" strokeWidth={1.5} />
                    <span className="truncate">Schedule Window</span>
                  </dt>
                  <dd className="mt-1 truncate text-[13px] font-medium text-[var(--text-primary)]">
                    {profileSummary.scheduleWindow}
                  </dd>
                </div>
                <div className="min-w-0 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-3">
                  <dt className="flex items-center gap-1.5 text-xs text-[var(--text-secondary)]">
                    <Clock className="size-3.5 shrink-0" strokeWidth={1.5} />
                    <span className="truncate">Workplace</span>
                  </dt>
                  <dd className="mt-1 truncate text-[13px] font-medium text-[var(--text-primary)]">
                    {profileSummary.workplaceLabel}
                    {profileSummary.workHoursLabel
                      ? ` · ${profileSummary.workHoursLabel}`
                      : ""}
                  </dd>
                </div>
              </dl>

              {/* Baseline Health Stat Block */}
              {healthBaseline ? (
                <div className="space-y-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="flex items-center gap-1.5 text-xs font-medium text-[var(--text-secondary)]">
                      <Activity className="size-3.5" strokeWidth={1.5} />
                      <span>Baseline Health</span>
                    </span>
                    {healthBaseline.targetLabel && (
                      <Badge variant="accent">
                        {healthBaseline.targetLabel}
                      </Badge>
                    )}
                  </div>

                  <div className="grid grid-cols-3 gap-2">
                    {healthBaseline.heightCm !== null && (
                      <div className="min-w-0">
                        <span className="block text-xs text-[var(--text-muted)]">
                          Height
                        </span>
                        <span className="font-mono-tabular text-[13px] font-medium text-[var(--text-primary)]">
                          {healthBaseline.heightCm} cm
                        </span>
                      </div>
                    )}
                    {healthBaseline.weightKg !== null && (
                      <div className="min-w-0">
                        <span className="block text-xs text-[var(--text-muted)]">
                          Weight
                        </span>
                        <span className="font-mono-tabular text-[13px] font-medium text-[var(--text-primary)]">
                          {healthBaseline.weightKg} kg
                        </span>
                      </div>
                    )}
                    {healthBaseline.bmi !== null && (
                      <div className="min-w-0">
                        <span className="block text-xs text-[var(--text-muted)]">
                          BMI
                        </span>
                        <span className="font-mono-tabular text-[13px] font-medium text-[var(--text-primary)]">
                          {healthBaseline.bmi}
                        </span>
                      </div>
                    )}
                  </div>

                  {healthBaseline.progressPct !== null &&
                    healthBaseline.healthyCeilingKg !== null && (
                      <div className="space-y-1">
                        <div className="flex items-center justify-between text-xs text-[var(--text-secondary)]">
                          <span>Healthy BMI target</span>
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
                          className="h-1.5 w-full overflow-hidden rounded-full bg-white/[0.08]"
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
                {pulse?.campus && (
                  <span className="font-mono-tabular text-xs text-[var(--text-muted)]">
                    {campusSchedule.length + campusTasks.length} items
                  </span>
                )}
              </div>

              {!pulse?.campus ? (
                <EmptyState
                  compact
                  icon={<CalendarClock className="size-4" strokeWidth={1.5} />}
                  title="Campus schedule not synced"
                  description="Live UNDIRA classes and assignment deadlines appear when the VPS bridge syncs."
                  action={
                    onSyncCampus || onRefresh
                      ? {
                          label: onSyncCampus ? "Inspect Fedora Sync" : "Refresh",
                          onClick: () =>
                            onSyncCampus ? onSyncCampus() : onRefresh?.(),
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
                        return (
                          <li
                            key={`${row.primary}-${idx}`}
                            className="px-3 py-2.5"
                          >
                            <div className="text-[13px] font-medium text-[var(--text-primary)]">
                              {row.primary}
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
                        return (
                          <li
                            key={`${row.primary}-${idx}`}
                            className="px-3 py-2.5"
                          >
                            <div className="text-[13px] font-medium text-[var(--text-primary)]">
                              {row.primary}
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
                </div>
              )}
            </div>
          </div>
        </ScrollArea>
      </motion.article>

      {/* Card 2: Radar & Learning Journey */}
      <motion.article
        {...cardMotion(0.14)}
        className="@container/card surface-card flex min-w-0 flex-col overflow-hidden transition-colors duration-200 hover:border-[var(--border-default)] lg:h-[468px]"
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
          <span className="shrink-0 font-mono-tabular text-xs text-[var(--text-muted)]">
            {journeyEntries.length} milestones
          </span>
        </header>

        {/* Dedicated sub-bar for animated tabs so header never crowds or wraps */}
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
                >
                  {gamingDeals.length > 0 ? (
                    <ul className="divide-y divide-[var(--border-subtle)] rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/40">
                      {gamingDeals.map((deal, idx) => {
                        const row = formatGenericItem(deal);
                        return (
                          <li
                            key={`${row.primary}-${idx}`}
                            className="px-3.5 py-3"
                          >
                            <div className="text-[13px] font-medium text-[var(--text-primary)]">
                              {row.primary}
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
                  ) : (
                    <EmptyState
                      icon={<Tag className="size-4" strokeWidth={1.5} />}
                      title="No gaming deals cached"
                      description="Steam and Dota 2 IDR price drops populate when the live VPS radar syncs."
                      action={
                        onRefresh
                          ? { label: "Refresh Radar", onClick: onRefresh }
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
                >
                  {githubRepos.length > 0 ? (
                    <ul className="divide-y divide-[var(--border-subtle)] rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/40">
                      {githubRepos.map((repo, idx) => {
                        const row = formatGenericItem(repo);
                        return (
                          <li
                            key={`${row.primary}-${idx}`}
                            className="px-3.5 py-3"
                          >
                            <div className="font-mono text-[13px] font-medium text-[var(--text-primary)]">
                              {row.primary}
                            </div>
                            {row.secondary && (
                              <div className="mt-0.5 text-xs text-[var(--text-secondary)]">
                                {row.secondary}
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
                        onRefresh
                          ? { label: "Refresh Radar", onClick: onRefresh }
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
