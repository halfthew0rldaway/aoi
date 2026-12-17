import * as React from "react";
import {
  Activity,
  AlertTriangle,
  Clock,
  Moon,
  Pause,
  Play,
  RefreshCw,
  ShieldAlert,
  Sliders,
  Sparkles,
  X,
  Zap,
} from "lucide-react";

import { DataTable, type DataTableColumn } from "@/components/ui/data-table";
import { EditorialPageHeader } from "@/components/ui/editorial-header";
import { EditorialSection } from "@/components/ui/editorial-section";
import { KeyValueStrip } from "@/components/ui/key-value-strip";
import { ApiAuthError, nexusApi } from "@/lib/api";
import type { ControlFeatureItem, ControlOverviewResponse } from "@/types/nexus";

export interface ControlCenterViewProps {
  onAuthRequired?: () => void;
}

const ALL_DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"] as const;

function fmtNum(n: number | undefined | null): string {
  const v = Number(n || 0);
  if (v >= 1_000_000) return `${(v / 1_000_000).toFixed(2)}M`;
  if (v >= 1_000) return `${(v / 1_000).toFixed(1)}K`;
  return String(v);
}

function fmtDuration(seconds: number): string {
  if (!seconds || seconds <= 0) return "—";
  const d = Math.floor(seconds / 86400);
  const h = Math.floor((seconds % 86400) / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  if (d > 0) return `${d}d ${h}h`;
  if (h > 0) return `${h}h ${m}m`;
  return `${m}m ${Math.floor(seconds % 60)}s`;
}

function StatePill({ state }: { state: ControlFeatureItem["live_state"] }) {
  if (state === "running") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-sky-500/40 bg-sky-500/15 px-2.5 py-0.5 font-mono text-[10.5px] font-medium text-sky-700 dark:text-sky-200">
        <span className="size-1.5 animate-ping rounded-full bg-sky-500 dark:bg-sky-400" />
        RUNNING NOW
      </span>
    );
  }
  if (state === "active") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-0.5 font-mono text-[10.5px] font-medium text-emerald-700 dark:text-emerald-200">
        <span className="size-1.5 rounded-full bg-emerald-500 dark:bg-emerald-400" />
        ACTIVE
      </span>
    );
  }
  if (state === "sleeping") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-indigo-500/40 bg-indigo-500/15 px-2.5 py-0.5 font-mono text-[10.5px] font-medium text-indigo-700 dark:text-indigo-200">
        <Moon className="size-3" />
        SLEEPING (SCHEDULE)
      </span>
    );
  }
  if (state === "budget_capped") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-rose-500/45 bg-rose-500/15 px-2.5 py-0.5 font-mono text-[10.5px] font-medium text-rose-700 dark:text-rose-200">
        <ShieldAlert className="size-3" />
        BUDGET CAPPED
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-500/45 bg-amber-500/15 px-2.5 py-0.5 font-mono text-[10.5px] font-medium text-amber-700 dark:text-amber-200">
      <Pause className="size-3" />
      PAUSED
    </span>
  );
}

export function ControlCenterView({ onAuthRequired }: ControlCenterViewProps) {
  const [data, setData] = React.useState<ControlOverviewResponse | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [error, setError] = React.useState<string | null>(null);
  const [notice, setNotice] = React.useState<string | null>(null);
  const [daysRange, setDaysRange] = React.useState(14);
  const [busyId, setBusyId] = React.useState<string | null>(null);
  const [editing, setEditing] = React.useState<ControlFeatureItem | null>(null);
  const [stateFilter, setStateFilter] = React.useState<"all" | "active" | "paused" | "sleeping">("all");
  const [featurePage, setFeaturePage] = React.useState(1);
  const FEATURES_PAGE_SIZE = 8;

  React.useEffect(() => {
    setFeaturePage(1);
  }, [stateFilter]);

  const load = React.useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await nexusApi.fetchControlOverview(daysRange);
      setData(res);
    } catch (err) {
      if (err instanceof ApiAuthError) {
        onAuthRequired?.();
        return;
      }
      setError(err instanceof Error ? err.message : "Failed to load Token & Ops Control Center.");
    } finally {
      setLoading(false);
    }
  }, [daysRange, onAuthRequired]);

  React.useEffect(() => {
    void load();
  }, [load]);

  const handleToggle = async (f: ControlFeatureItem) => {
    setBusyId(f.feature_id);
    setError(null);
    try {
      const nextEnabled = !f.enabled;
      await nexusApi.patchControlFeature(f.feature_id, {
        enabled: nextEnabled,
        paused_reason: nextEnabled ? "" : "Paused manually from Token & Ops Control",
      });
      setNotice(
        nextEnabled
          ? `Resumed "${f.human_name}" — now active.`
          : `Paused "${f.human_name}" — background execution stopped.`,
      );
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to toggle feature.");
    } finally {
      setBusyId(null);
    }
  };

  const handleRunNow = async (f: ControlFeatureItem) => {
    setBusyId(`run:${f.feature_id}`);
    setError(null);
    try {
      const res = await nexusApi.runControlFeatureNow(f.feature_id);
      setNotice(`Ran "${f.human_name}": ${res.note}`);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : `Run failed for ${f.human_name}`);
    } finally {
      setBusyId(null);
    }
  };

  const handleSaveSchedule = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editing) return;
    setBusyId(editing.feature_id);
    setError(null);
    try {
      await nexusApi.patchControlFeature(editing.feature_id, {
        schedule_enabled: editing.schedule_enabled,
        active_start_wib: editing.active_start_wib,
        active_end_wib: editing.active_end_wib,
        days_of_week: editing.days_of_week,
        interval_minutes: editing.interval_minutes,
        daily_token_cap: editing.daily_token_cap,
      });
      setNotice(`Saved schedule for "${editing.human_name}".`);
      setEditing(null);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save schedule.");
    } finally {
      setBusyId(null);
    }
  };

  const handleGlobalFreeze = async (freeze: boolean) => {
    setBusyId("global");
    setError(null);
    try {
      const res = freeze ? await nexusApi.freezeAllBackground() : await nexusApi.resumeAllBackground();
      setNotice(
        freeze
          ? `Frozen ${res.affected.length} background engines (Friday Chat stays active).`
          : `Resumed ${res.affected.length} background engines.`,
      );
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Global toggle failed.");
    } finally {
      setBusyId(null);
    }
  };

  const maxDayTokens = React.useMemo(
    () => Math.max(1, ...(data?.timeline ?? []).map((d) => d.total_tokens)),
    [data],
  );

  const pausedCount = (data?.features ?? []).filter((f) => f.live_state === "paused").length;
  const activeCount = (data?.features ?? []).filter((f) => f.live_state === "active" || f.live_state === "running").length;
  const backgroundFeatures = React.useMemo(
    () => (data?.features ?? []).filter((f) => f.feature_id !== "friday_chat"),
    [data],
  );
  const allBgPaused = backgroundFeatures.length > 0 && backgroundFeatures.every((f) => !f.enabled);
  const allBgActive = backgroundFeatures.length > 0 && backgroundFeatures.every((f) => f.enabled);
  const anyRunningNow = (data?.features ?? []).some((f) => f.live_state === "running");

  const filteredFeatures = React.useMemo(() => {
    const all = data?.features ?? [];
    if (stateFilter === "all") return all;
    if (stateFilter === "active") return all.filter((f) => f.live_state === "active" || f.live_state === "running");
    return all.filter((f) => f.live_state === stateFilter);
  }, [data, stateFilter]);

  const totalFeaturePages = Math.max(1, Math.ceil(filteredFeatures.length / FEATURES_PAGE_SIZE));
  const safeFeaturePage = Math.min(featurePage, totalFeaturePages);
  const pagedFeatures = React.useMemo(
    () => filteredFeatures.slice((safeFeaturePage - 1) * FEATURES_PAGE_SIZE, safeFeaturePage * FEATURES_PAGE_SIZE),
    [filteredFeatures, safeFeaturePage],
  );

  React.useEffect(() => {
    const intervalMs = anyRunningNow ? 4000 : 20000;
    const timer = window.setInterval(() => {
      void load();
    }, intervalMs);
    return () => window.clearInterval(timer);
  }, [anyRunningNow, load]);

  const engineColumns: DataTableColumn<ControlFeatureItem>[] = React.useMemo(
    () => [
      {
        key: "human_name",
        header: "Engine & State",
        sortValue: (f) => f.human_name,
        render: (f) => (
          <div className="min-w-0 max-w-[260px] space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium text-[var(--text-primary)]">{f.human_name}</span>
              <StatePill state={f.live_state} />
            </div>
            <div className="truncate font-mono text-[10.5px] text-[var(--accent-soft)]">
              {f.function_name}
            </div>
            <p className="line-clamp-1 text-[11px] text-[var(--text-muted)]">{f.human_desc}</p>
          </div>
        ),
      },
      {
        key: "schedule",
        header: "Schedule (WIB)",
        sortValue: (f) => (f.schedule_enabled ? f.active_start_wib : "00:00"),
        render: (f) => (
          <div className="whitespace-nowrap font-mono text-[11px] tabular-nums text-[var(--text-secondary)]">
            <div>
              {f.schedule_enabled ? `${f.active_start_wib}–${f.active_end_wib}` : "24/7 Always"}
              {f.interval_minutes > 0 ? ` · ${f.interval_minutes}m` : ""}
            </div>
            <div className="text-[10px] text-[var(--text-muted)]">
              {f.live_state === "paused" ? "PAUSED" : `Up ${fmtDuration(f.uptime_seconds)} · ${f.total_runs}x`}
            </div>
          </div>
        ),
      },
      {
        key: "tokens_today",
        header: "Tokens (Day / Mo)",
        align: "right",
        numeric: true,
        sortValue: (f) => f.tokens_today ?? 0,
        render: (f) => (
          <div className="whitespace-nowrap font-mono text-xs tabular-nums text-[var(--text-primary)]">
            {f.uses_llm_tokens ? `${fmtNum(f.tokens_today)} / ${fmtNum(f.tokens_month)}` : "0 (Local)"}
            {f.daily_token_cap > 0 && (
              <div className="text-[10px] text-[var(--text-muted)]">
                cap {fmtNum(f.daily_token_cap)}
              </div>
            )}
          </div>
        ),
      },
      {
        key: "controls",
        header: "Controls",
        align: "right",
        render: (f) => {
          const isPaused = f.live_state === "paused";
          const isRunningNow = f.live_state === "running" || busyId === `run:${f.feature_id}`;
          const isCapped = f.live_state === "budget_capped";
          const runDisabled = isRunningNow || isPaused || isCapped;
          return (
            <div className="flex flex-wrap items-center justify-end gap-1.5">
              <button
                type="button"
                disabled={busyId === f.feature_id || isRunningNow}
                onClick={() => void handleToggle(f)}
                className={`inline-flex h-7 items-center gap-1 whitespace-nowrap rounded-md border px-2 text-[11px] font-medium transition-colors ${
                  isRunningNow
                    ? "cursor-not-allowed border-[var(--border-subtle)] bg-[var(--surface-2)] text-[var(--text-muted)]"
                    : isPaused
                      ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-700 hover:bg-emerald-500/25 dark:text-emerald-200"
                      : "border-amber-500/40 bg-amber-500/15 text-amber-700 hover:bg-amber-500/25 dark:text-amber-200"
                }`}
              >
                {isPaused ? <Play className="size-3" /> : <Pause className="size-3" />}
                <span>{isPaused ? "Start / Resume" : "Pause"}</span>
              </button>
              <button
                type="button"
                onClick={() => setEditing({ ...f })}
                className="inline-flex h-7 items-center gap-1 whitespace-nowrap rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 text-[11px] text-[var(--text-secondary)] hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
              >
                <Sliders className="size-3" />
                <span>Schedule</span>
              </button>
              {f.can_run_now ? (
                <button
                  type="button"
                  disabled={runDisabled}
                  onClick={() => void handleRunNow(f)}
                  className={`inline-flex h-7 items-center gap-1 whitespace-nowrap rounded-md border px-2 text-[11px] font-medium transition-colors ${
                    runDisabled
                      ? "cursor-not-allowed border-[var(--border-subtle)] bg-[var(--surface-2)] text-[var(--text-muted)]"
                      : "border-sky-500/35 bg-sky-500/10 text-sky-700 hover:bg-sky-500/20 dark:text-sky-200"
                  }`}
                >
                  {isRunningNow ? (
                    <RefreshCw className="size-3 animate-spin" />
                  ) : (
                    <Zap className="size-3" />
                  )}
                  <span>
                    {isRunningNow ? "Running..." : isCapped ? "Cap Reached" : isPaused ? "Paused" : "Run Now"}
                  </span>
                </button>
              ) : (
                <span className="inline-flex h-7 items-center whitespace-nowrap px-1 font-mono text-[10px] text-[var(--text-muted)]">
                  {isPaused ? "Stopped" : "Already Live"}
                </span>
              )}
            </div>
          );
        },
      },
    ],
    [busyId],
  );

  return (
    <div className="flex h-full min-h-0 w-full flex-1 flex-col gap-5 p-4 sm:p-6 lg:overflow-hidden lg:px-8">
      {/* Unboxed Editorial Header */}
      <div className="shrink-0">
        <EditorialPageHeader
        tone="cobalt"
          eyebrow="OPERATIONS · TOKEN TELEMETRY & SCHEDULING"
          title="Token Usage & Core Ops Control"
          subtitle="Real-time LLM token telemetry, active-hours WIB scheduling, daily token caps, and live pause/resume for every AOI engine."
          meta={
            <>
              <span className="font-mono-tabular text-emerald-600 dark:text-emerald-300">
                {activeCount} active
              </span>
              {pausedCount > 0 && (
                <>
                  <span aria-hidden="true">·</span>
                  <span className="font-mono-tabular text-amber-600 dark:text-amber-300">
                    {pausedCount} paused
                  </span>
                </>
              )}
            </>
          }
          actions={
            <>
              <button
                type="button"
                disabled={busyId === "global" || allBgPaused}
                title={allBgPaused ? "Semua background engine sudah dalam kondisi PAUSED" : "Pause semua background engine sekaligus"}
                onClick={() => void handleGlobalFreeze(true)}
                className={`inline-flex h-9 items-center gap-1.5 rounded-lg border px-3.5 text-[13px] font-medium transition-colors ${
                  allBgPaused
                    ? "cursor-not-allowed border-[var(--border-subtle)] bg-[var(--surface-2)] text-[var(--text-muted)]"
                    : "border-amber-500/40 bg-amber-500/15 text-amber-700 hover:bg-amber-500/25 disabled:opacity-50 dark:text-amber-200"
                }`}
              >
                <Pause className="size-3.5" />
                <span>{allBgPaused ? "All Background Paused" : "Freeze All Background"}</span>
              </button>
              <button
                type="button"
                disabled={busyId === "global" || allBgActive}
                title={allBgActive ? "Semua background engine sudah berjalan aktif" : "Jalankan kembali semua background engine"}
                onClick={() => void handleGlobalFreeze(false)}
                className={`inline-flex h-9 items-center gap-1.5 rounded-lg border px-3.5 text-[13px] font-medium transition-colors ${
                  allBgActive
                    ? "cursor-not-allowed border-[var(--border-subtle)] bg-[var(--surface-2)] text-[var(--text-muted)]"
                    : "border-emerald-500/40 bg-emerald-500/15 text-emerald-700 hover:bg-emerald-500/25 disabled:opacity-50 dark:text-emerald-200"
                }`}
              >
                <Play className="size-3.5" />
                <span>{allBgActive ? "All Active" : "Resume All"}</span>
              </button>
              <button
                type="button"
                onClick={() => void load()}
                className="aoi-btn-secondary flex size-9 items-center justify-center p-0"
                aria-label="Refresh control center"
              >
                <RefreshCw className={`size-4 ${loading ? "animate-spin" : ""}`} />
              </button>
            </>
          }
        />
      </div>

      {error && (
        <div role="alert" className="flex shrink-0 items-center justify-between rounded-lg border border-rose-500/35 bg-rose-500/10 px-4 py-2.5 text-[13px] text-rose-700 dark:text-rose-200">
          <div className="flex items-center gap-2">
            <AlertTriangle className="size-4 shrink-0" />
            <span>{error}</span>
          </div>
          <button type="button" onClick={() => setError(null)}><X className="size-4" /></button>
        </div>
      )}

      {notice && (
        <div className="flex shrink-0 items-center justify-between rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-4 py-2.5 text-[13px] text-emerald-700 dark:text-emerald-200">
          <span>{notice}</span>
          <button type="button" onClick={() => setNotice(null)}><X className="size-4" /></button>
        </div>
      )}

      {/* Unboxed Borderless Token Telemetry KPI Strip */}
      {data && (
        <div className="shrink-0">
          <KeyValueStrip
            items={[
              {
                label: `Tokens Today (${data.usage.date_wib})`,
                value: fmtNum(data.usage.today.total_tokens),
                detail: `${data.usage.today.turns} calls · in ${fmtNum(data.usage.today.prompt_tokens)} / out ${fmtNum(data.usage.today.completion_tokens)}`,
              },
              {
                label: `Tokens This Month (${data.usage.month_wib})`,
                value: fmtNum(data.usage.month.total_tokens),
                detail: `${data.usage.month.turns} calls · cached ${fmtNum(data.usage.month.cached_tokens)}`,
                tone: "accent",
              },
              {
                label: "All-Time Total Tokens",
                value: fmtNum(data.usage.all_time.total_tokens),
                detail: `${data.usage.all_time.turns} recorded turns`,
                tone: "success",
              },
              {
                label: "Intel Scheduler",
                value: data.intel_scheduler_running ? "ON" : "PAUSED",
                detail: `Playwright: ${data.browser_enabled ? "ON" : "PAUSED"}`,
                tone: data.intel_scheduler_running ? "success" : "warning",
              },
            ]}
          />
        </div>
      )}

      {/* Asymmetric 8/4 Dual-Pane Swiss Cockpit */}
      <div className="grid min-h-0 flex-1 grid-cols-1 gap-6 lg:grid-cols-12 lg:overflow-hidden">
        {/* Left 8-Col Pane: Sortable Core Engines DataTable */}
        <div className="flex min-h-0 flex-col gap-3 overflow-hidden lg:col-span-8">
          <EditorialSection
            index="01"
            title={`Core AOI Features & Active-Hours Scheduler (${filteredFeatures.length})`}
            actions={
              <div className="flex items-center gap-1">
                {(["all", "active", "paused", "sleeping"] as const).map((st) => (
                  <button
                    key={st}
                    type="button"
                    onClick={() => setStateFilter(st)}
                    className={`rounded-md px-2.5 py-1 font-mono text-[11px] capitalize transition-colors ${
                      stateFilter === st
                        ? "bg-[var(--accent-signal)]/15 text-[var(--accent-soft)]"
                        : "text-[var(--text-muted)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                    }`}
                  >
                    {st}
                  </button>
                ))}
              </div>
            }
            className="flex min-h-0 flex-1 flex-col"
          >
            <div className="min-h-0 flex-1 overflow-y-auto pr-1">
              <DataTable
                compact
                columns={engineColumns}
                rows={pagedFeatures}
                rowKey={(f) => f.feature_id}
                ariaLabel="Core AOI engines"
                emptyMessage="No engines match this filter."
              />
            </div>

            {filteredFeatures.length > FEATURES_PAGE_SIZE && (
              <div className="mt-2 flex shrink-0 items-center justify-between border-t border-[var(--border-subtle)] pt-2.5 font-mono text-[11px] text-[var(--text-muted)]">
                <span>
                  Showing {(safeFeaturePage - 1) * FEATURES_PAGE_SIZE + 1}–{Math.min(safeFeaturePage * FEATURES_PAGE_SIZE, filteredFeatures.length)} of {filteredFeatures.length} features
                </span>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    disabled={safeFeaturePage <= 1}
                    onClick={() => setFeaturePage((p) => Math.max(1, p - 1))}
                    className="rounded border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2.5 py-1 text-[var(--text-primary)] hover:border-[var(--border-strong)] disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    Prev
                </button>
                <span className="px-1 text-[var(--text-secondary)]">
                  {safeFeaturePage}/{totalFeaturePages}
                </span>
                <button
                  type="button"
                  disabled={safeFeaturePage >= totalFeaturePages}
                  onClick={() => setFeaturePage((p) => Math.min(totalFeaturePages, p + 1))}
                  className="rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2.5 py-1 text-[var(--text-primary)] hover:border-[var(--border-strong)] disabled:cursor-not-allowed disabled:opacity-40"
                >
                  Next
                </button>
              </div>
            </div>
            )}
          </EditorialSection>
        </div>

        {/* Right Pane: Over-Time Chart + Top Models + Recent Events (Independent Scroll) */}
        {data && (
          <div className="flex min-h-0 flex-col gap-5 overflow-y-auto pr-1 lg:col-span-4 lg:border-l lg:border-[var(--border-subtle)] lg:pl-6">
            <div className="shrink-0 border-t border-[var(--border-subtle)] pt-3">
              <div className="mb-3 flex items-center justify-between">
                <div className="flex items-center gap-2 text-xs font-semibold text-[var(--text-primary)]">
                  <Activity className="size-4 text-[var(--accent-soft)]" />
                  <span>Tokens Over Time (WIB)</span>
                </div>
                <div className="flex items-center gap-1">
                  {[7, 14, 30].map((d) => (
                    <button
                      key={d}
                      type="button"
                      onClick={() => setDaysRange(d)}
                      className={`rounded-md px-2 py-0.5 font-mono text-[10px] ${
                        daysRange === d
                          ? "bg-[var(--accent-signal)]/15 text-[var(--accent-soft)]"
                          : "text-[var(--text-muted)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                      }`}
                    >
                      {d}d
                    </button>
                  ))}
                </div>
              </div>
              <div className="flex h-32 items-end gap-1">
                {data.timeline.map((day) => {
                  const hPct = Math.max(4, Math.round((day.total_tokens / maxDayTokens) * 100));
                  return (
                    <div
                      key={day.date_wib}
                      className="group relative flex h-full flex-1 flex-col items-center justify-end gap-1"
                      title={`${day.date_wib}: ${day.total_tokens.toLocaleString()} tokens (${day.turns} turns)`}
                    >
                      <div
                        className="w-full rounded-t bg-sky-500/60 transition-colors group-hover:bg-sky-400"
                        style={{ height: `${day.total_tokens > 0 ? hPct : 3}%` }}
                      />
                      <span className="font-mono text-[8px] text-[var(--text-muted)]">{day.date_wib.slice(8)}</span>
                    </div>
                  );
                })}
              </div>
            </div>

            <div className="shrink-0 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-4">
              <div className="mb-2.5 flex items-center gap-2 text-xs font-semibold text-[var(--text-primary)]">
                <Sparkles className="size-4 text-amber-400" />
                <span>Top Models This Month</span>
              </div>
              <div className="flex flex-col gap-1.5">
                {data.usage.by_model_month.length === 0 ? (
                  <p className="text-xs text-[var(--text-muted)]">No token events recorded this month yet.</p>
                ) : (
                  data.usage.by_model_month.slice(0, 6).map((m) => (
                    <div key={`${m.provider}:${m.model}`} className="flex items-center justify-between rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-2)] px-3 py-1.5 text-xs">
                      <div className="min-w-0">
                        <div className="truncate font-mono text-[var(--text-primary)]">{m.model}</div>
                        <div className="text-[10px] text-[var(--text-muted)]">{m.provider} · {m.turns} calls</div>
                      </div>
                      <span className="shrink-0 font-mono font-semibold text-sky-300">{fmtNum(m.total_tokens)}</span>
                    </div>
                  ))
                )}
              </div>
            </div>

            {data.events.length > 0 && (
              <div className="shrink-0 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-4">
                <div className="mb-2.5 flex items-center gap-2 text-xs font-semibold text-[var(--text-primary)]">
                  <Clock className="size-4 text-[var(--text-muted)]" />
                  <span>Recent Control Events</span>
                </div>
                <div className="flex flex-col gap-1.5">
                  {data.events.slice(0, 8).map((ev) => (
                    <div key={ev.id} className="flex items-center justify-between gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2.5 py-1.5 text-xs">
                      <div className="min-w-0">
                        <span className="font-mono text-[11px] font-semibold text-emerald-300">{ev.action}</span>
                        <span className="ml-1.5 font-mono text-[11px] text-[var(--text-primary)]">{ev.feature_id}</span>
                        {ev.detail && <div className="truncate text-[10px] text-[var(--text-muted)]">{ev.detail}</div>}
                      </div>
                      <span className="shrink-0 font-mono text-[9px] text-[var(--text-muted)]">{ev.created_at.slice(11, 19)}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
      </div>

      {/* Schedule Editor Modal */}
      {editing && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-[var(--overlay-backdrop)] p-4 backdrop-blur-xs">
          <form
            onSubmit={(e) => void handleSaveSchedule(e)}
            className="flex w-full max-w-lg flex-col gap-4 rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] p-5 text-[13px]"
          >
            <div className="flex items-center justify-between">
              <div>
                <h3 className="text-base font-semibold text-[var(--text-primary)]">Schedule: {editing.human_name}</h3>
                <p className="font-mono text-[11px] text-sky-300/80">{editing.function_name}</p>
              </div>
              <button type="button" onClick={() => setEditing(null)} className="text-[var(--text-muted)] hover:text-[var(--text-primary)]">
                <X className="size-4" />
              </button>
            </div>

            <label className="flex items-center gap-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-2)] p-3 text-[var(--text-primary)]">
              <input
                type="checkbox"
                checked={editing.schedule_enabled}
                onChange={(e) => setEditing({ ...editing, schedule_enabled: e.target.checked })}
              />
              <span>Restrict to Active Hours Window (WIB) — sleeps outside these hours</span>
            </label>

            <div className="grid grid-cols-2 gap-3">
              <label className="flex flex-col gap-1">
                <span className="text-xs text-[var(--text-muted)]">Start Time (WIB)</span>
                <input
                  type="time"
                  value={editing.active_start_wib}
                  onChange={(e) => setEditing({ ...editing, active_start_wib: e.target.value })}
                  className="h-9 rounded-lg border border-[var(--border-default)] bg-[var(--surface-2)] px-3 font-mono text-[var(--text-primary)]"
                />
              </label>
              <label className="flex flex-col gap-1">
                <span className="text-xs text-[var(--text-muted)]">End Time (WIB)</span>
                <input
                  type="time"
                  value={editing.active_end_wib}
                  onChange={(e) => setEditing({ ...editing, active_end_wib: e.target.value })}
                  className="h-9 rounded-lg border border-[var(--border-default)] bg-[var(--surface-2)] px-3 font-mono text-[var(--text-primary)]"
                />
              </label>
            </div>

            <div>
              <div className="mb-1.5 text-xs text-[var(--text-muted)]">Active Days</div>
              <div className="flex flex-wrap gap-1.5">
                {ALL_DAYS.map((d) => {
                  const on = editing.days_of_week.includes(d);
                  return (
                    <button
                      key={d}
                      type="button"
                      onClick={() =>
                        setEditing({
                          ...editing,
                          days_of_week: on
                            ? editing.days_of_week.filter((x) => x !== d)
                            : [...editing.days_of_week, d],
                        })
                      }
                      className={`rounded-md border px-2.5 py-1 font-mono text-xs uppercase ${
                        on
                          ? "border-sky-500/40 bg-sky-500/20 text-sky-200"
                          : "border-[var(--border-subtle)] bg-[var(--surface-2)] text-[var(--text-muted)]"
                      }`}
                    >
                      {d}
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <label className="flex flex-col gap-1">
                <span className="text-xs text-[var(--text-muted)]">Interval (minutes, 0 = on-demand)</span>
                <input
                  type="number"
                  min={0}
                  max={1440}
                  value={editing.interval_minutes}
                  onChange={(e) => setEditing({ ...editing, interval_minutes: Number(e.target.value) })}
                  className="h-9 rounded-lg border border-[var(--border-default)] bg-[var(--surface-2)] px-3 font-mono text-[var(--text-primary)]"
                />
              </label>
              <label className="flex flex-col gap-1">
                <span className="text-xs text-[var(--text-muted)]">Daily Token Cap (0 = unlimited)</span>
                <input
                  type="number"
                  min={0}
                  step={1000}
                  value={editing.daily_token_cap}
                  onChange={(e) => setEditing({ ...editing, daily_token_cap: Number(e.target.value) })}
                  className="h-9 rounded-lg border border-[var(--border-default)] bg-[var(--surface-2)] px-3 font-mono text-[var(--text-primary)]"
                />
              </label>
            </div>

            <div className="flex justify-end gap-2 border-t border-[var(--border-subtle)] pt-3">
              <button
                type="button"
                onClick={() => setEditing(null)}
                className="h-9 rounded-lg border border-[var(--border-default)] px-4 text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={busyId === editing.feature_id}
                className="h-9 rounded-lg border border-emerald-500/40 bg-emerald-500/20 px-4 text-xs font-medium text-emerald-200 hover:bg-emerald-500/30"
              >
                Save Schedule
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}

export default ControlCenterView;
