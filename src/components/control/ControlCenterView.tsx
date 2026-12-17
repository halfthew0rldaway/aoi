import * as React from "react";
import {
  Activity,
  AlertTriangle,
  Clock,
  Cpu,
  Gauge,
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
      <span className="inline-flex items-center gap-1.5 rounded-full border border-sky-500/40 bg-sky-500/15 px-2.5 py-0.5 font-mono text-[11px] font-medium text-sky-200">
        <span className="size-2 animate-ping rounded-full bg-sky-400" />
        RUNNING NOW
      </span>
    );
  }
  if (state === "active") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-0.5 font-mono text-[11px] font-medium text-emerald-200">
        <span className="size-2 rounded-full bg-emerald-400" />
        ACTIVE
      </span>
    );
  }
  if (state === "sleeping") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-indigo-500/40 bg-indigo-500/15 px-2.5 py-0.5 font-mono text-[11px] font-medium text-indigo-200">
        <Moon className="size-3" />
        SLEEPING (SCHEDULE)
      </span>
    );
  }
  if (state === "budget_capped") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-rose-500/45 bg-rose-500/15 px-2.5 py-0.5 font-mono text-[11px] font-medium text-rose-200">
        <ShieldAlert className="size-3" />
        BUDGET CAPPED
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-500/45 bg-amber-500/15 px-2.5 py-0.5 font-mono text-[11px] font-medium text-amber-200">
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
  const FEATURES_PAGE_SIZE = 4;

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

  return (
    <div className="flex h-full min-h-0 w-full flex-1 flex-col gap-3.5 p-4 sm:p-5 lg:overflow-hidden lg:px-7">
      {/* Header */}
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] px-4 py-3.5">
        <div className="flex items-center gap-3.5">
          <div className="flex size-10 items-center justify-center rounded-xl border border-[var(--editorial-warm)]/30 bg-[var(--editorial-warm-soft)] text-[var(--editorial-warm)]">
            <Gauge className="size-5" />
          </div>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="font-display text-lg font-semibold text-[var(--text-primary)]">Token Usage &amp; Core Ops Control</h1>
              <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-0.5 font-mono text-[11px] text-emerald-300">
                {activeCount} active
              </span>
              {pausedCount > 0 && (
                <span className="rounded-full border border-amber-500/35 bg-amber-500/15 px-2.5 py-0.5 font-mono text-[11px] text-amber-200">
                  {pausedCount} paused
                </span>
              )}
            </div>
            <p className="mt-0.5 text-[13px] text-[var(--text-secondary)]">
              Real-time LLM token telemetry, active-hours WIB scheduling, daily token caps, and live pause/resume for every AOI engine.
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={busyId === "global" || allBgPaused}
            title={allBgPaused ? "Semua background engine sudah dalam kondisi PAUSED" : "Pause semua background engine sekaligus"}
            onClick={() => void handleGlobalFreeze(true)}
            className={`inline-flex h-9 items-center gap-1.5 rounded-lg border px-3.5 text-[13px] font-medium transition-colors ${
              allBgPaused
                ? "cursor-not-allowed border-[var(--border-subtle)] bg-[var(--surface-2)]/75 text-[var(--text-muted)]"
                : "border-amber-500/40 bg-amber-500/15 text-amber-200 hover:bg-amber-500/25 disabled:opacity-50"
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
                ? "cursor-not-allowed border-[var(--border-subtle)] bg-[var(--surface-2)]/75 text-[var(--text-muted)]"
                : "border-emerald-500/40 bg-emerald-500/15 text-emerald-200 hover:bg-emerald-500/25 disabled:opacity-50"
            }`}
          >
            <Play className="size-3.5" />
            <span>{allBgActive ? "All Active" : "Resume All"}</span>
          </button>
          <button
            type="button"
            onClick={() => void load()}
            className="flex size-9 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-2)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
            aria-label="Refresh control center"
          >
            <RefreshCw className={`size-4 ${loading ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>

      {error && (
        <div role="alert" className="flex items-center justify-between rounded-lg border border-rose-500/35 bg-rose-500/10 px-4 py-2.5 text-[13px] text-rose-200">
          <div className="flex items-center gap-2">
            <AlertTriangle className="size-4 shrink-0" />
            <span>{error}</span>
          </div>
          <button type="button" onClick={() => setError(null)}><X className="size-4" /></button>
        </div>
      )}

      {notice && (
        <div className="flex items-center justify-between rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-4 py-2.5 text-[13px] text-emerald-200">
          <span>{notice}</span>
          <button type="button" onClick={() => setNotice(null)}><X className="size-4" /></button>
        </div>
      )}

      {/* Token Telemetry KPI Strip */}
      {data && (
        <div className="grid shrink-0 grid-cols-2 gap-2.5 lg:grid-cols-4">
          <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] px-3.5 py-2.5">
            <div className="text-[10px] uppercase tracking-wider text-[var(--text-muted)]">Tokens Today ({data.usage.date_wib})</div>
            <div className="mt-0.5 font-mono text-xl font-semibold text-[var(--text-primary)]">{fmtNum(data.usage.today.total_tokens)}</div>
            <div className="mt-0.5 font-mono text-[10px] text-[var(--text-muted)]">
              {data.usage.today.turns} calls · in {fmtNum(data.usage.today.prompt_tokens)} / out {fmtNum(data.usage.today.completion_tokens)}
            </div>
          </div>
          <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] px-3.5 py-2.5">
            <div className="text-[10px] uppercase tracking-wider text-[var(--text-muted)]">Tokens This Month ({data.usage.month_wib})</div>
            <div className="mt-0.5 font-mono text-xl font-semibold text-sky-300">{fmtNum(data.usage.month.total_tokens)}</div>
            <div className="mt-0.5 font-mono text-[10px] text-[var(--text-muted)]">
              {data.usage.month.turns} calls · cached {fmtNum(data.usage.month.cached_tokens)}
            </div>
          </div>
          <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] px-3.5 py-2.5">
            <div className="text-[10px] uppercase tracking-wider text-[var(--text-muted)]">All-Time Total Tokens</div>
            <div className="mt-0.5 font-mono text-xl font-semibold text-emerald-300">{fmtNum(data.usage.all_time.total_tokens)}</div>
            <div className="mt-0.5 font-mono text-[10px] text-[var(--text-muted)]">{data.usage.all_time.turns} recorded turns</div>
          </div>
          <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] px-3.5 py-2.5">
            <div className="text-[10px] uppercase tracking-wider text-[var(--text-muted)]">Live Runtime Flags</div>
            <div className="mt-1 flex flex-wrap gap-1.5 font-mono text-[10px]">
              <span className={`rounded px-2 py-0.5 ${data.intel_scheduler_running ? "bg-emerald-500/15 text-emerald-300" : "bg-amber-500/15 text-amber-300"}`}>
                Intel Scheduler: {data.intel_scheduler_running ? "ON" : "PAUSED"}
              </span>
              <span className={`rounded px-2 py-0.5 ${data.browser_enabled ? "bg-emerald-500/15 text-emerald-300" : "bg-amber-500/15 text-amber-300"}`}>
                Playwright: {data.browser_enabled ? "ON" : "PAUSED"}
              </span>
            </div>
          </div>
        </div>
      )}

      {/* Dual-Pane Cockpit: Core Engines (Left, independent scroll + pagination) & Analytics/Events (Right, independent scroll) */}
      <div className="grid min-h-0 flex-1 grid-cols-1 gap-4 lg:grid-cols-12 lg:overflow-hidden">
        {/* Left Pane: Core Engines & Cron Schedule Grid */}
        <div className="flex min-h-0 flex-col gap-3 overflow-hidden rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)]/70 p-4 lg:col-span-8">
          <div className="flex shrink-0 flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
              <Cpu className="size-4 text-emerald-400" />
              <span>Core AOI Features & Active-Hours Scheduler ({filteredFeatures.length})</span>
            </div>
            <div className="flex items-center gap-1">
              {(["all", "active", "paused", "sleeping"] as const).map((st) => (
                <button
                  key={st}
                  type="button"
                  onClick={() => setStateFilter(st)}
                  className={`rounded-md px-2.5 py-1 font-mono text-[11px] capitalize ${
                    stateFilter === st
                      ? "bg-emerald-500/20 text-emerald-200"
                      : "bg-[var(--surface-2)] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  {st}
                </button>
              ))}
            </div>
          </div>

          <div className="grid min-h-0 flex-1 content-start grid-cols-1 gap-3 overflow-y-auto pr-1 xl:grid-cols-2">
            {pagedFeatures.map((f) => {
            const isPaused = f.live_state === "paused";
            return (
              <div
                key={f.feature_id}
                className={`flex flex-col justify-between gap-3.5 rounded-xl border p-5 transition-colors ${
                  isPaused
                    ? "border-amber-500/30 bg-[#12100d]"
                    : f.live_state === "budget_capped"
                      ? "border-rose-500/35 bg-[#140d0e]"
                      : "border-[var(--border-subtle)] bg-[var(--surface-1)]"
                }`}
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="text-sm font-semibold text-[var(--text-primary)]">{f.human_name}</h3>
                      <StatePill state={f.live_state} />
                    </div>
                    <div className="mt-1 font-mono text-[11px] text-sky-300/80">{f.function_name}</div>
                    <p className="mt-1.5 text-[13px] leading-relaxed text-[var(--text-secondary)]">{f.human_desc}</p>
                    {isPaused && f.paused_at && (
                      <div className="mt-1.5 font-mono text-[11px] text-amber-300/90">
                        Paused at {f.paused_at.slice(0, 19).replace("T", " ")} UTC {f.paused_reason ? `· ${f.paused_reason}` : ""}
                      </div>
                    )}
                  </div>
                </div>

                {/* Telemetry & Schedule Row */}
                <div className="grid grid-cols-2 gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-2)] p-3 font-mono text-[11px] sm:grid-cols-4">
                  <div>
                    <div className="text-[10px] text-[var(--text-muted)]">Tokens (Today / Mo)</div>
                    <div className="mt-0.5 text-[var(--text-primary)]">
                      {f.uses_llm_tokens ? `${fmtNum(f.tokens_today)} / ${fmtNum(f.tokens_month)}` : "0 (Local)"}
                    </div>
                  </div>
                  <div>
                    <div className="text-[10px] text-[var(--text-muted)]">Active Uptime</div>
                    <div className="mt-0.5 text-emerald-300">{isPaused ? "PAUSED" : fmtDuration(f.uptime_seconds)}</div>
                  </div>
                  <div>
                    <div className="text-[10px] text-[var(--text-muted)]">Runs / Runtime</div>
                    <div className="mt-0.5 text-[var(--text-primary)]">
                      {f.total_runs}x · {f.total_runtime_seconds}s
                    </div>
                  </div>
                  <div>
                    <div className="text-[10px] text-[var(--text-muted)]">Schedule (WIB)</div>
                    <div className="mt-0.5 text-sky-300">
                      {f.schedule_enabled ? `${f.active_start_wib}–${f.active_end_wib}` : "24/7 Always"}
                      {f.interval_minutes > 0 ? ` · ${f.interval_minutes}m` : ""}
                    </div>
                  </div>
                </div>

                {/* Controls Footer */}
                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-subtle)] pt-3">
                  <div className="truncate font-mono text-[11px] text-[var(--text-muted)]">
                    {f.last_run_at
                      ? `Last run: ${f.last_run_at.slice(0, 19).replace("T", " ")} (${f.last_run_duration_ms}ms) · ${f.last_run_note || f.last_run_status}`
                      : f.daily_token_cap > 0
                        ? `Daily cap: ${fmtNum(f.daily_token_cap)} tokens`
                        : "Waiting for next cycle"}
                  </div>
                  <div className="flex items-center gap-2">
                    {(() => {
                      const isRunningNow = f.live_state === "running" || busyId === `run:${f.feature_id}`;
                      const isCapped = f.live_state === "budget_capped";
                      const runDisabled = isRunningNow || isPaused || isCapped;
                      const runTitle = isRunningNow
                        ? "Sedang berjalan sekarang — tunggu siklus selesai"
                        : isPaused
                          ? "Fitur sedang di-pause — klik Start / Resume dulu sebelum Run Now"
                          : isCapped
                            ? "Daily token cap tercapai — naikkan cap di Schedule untuk menjalankan"
                            : "Jalankan 1 siklus secara manual sekarang";
                      return (
                        <>
                          <button
                            type="button"
                            disabled={busyId === f.feature_id || isRunningNow}
                            title={
                              isRunningNow
                                ? "Tunggu run selesai sebelum mengubah status"
                                : isPaused
                                  ? "Aktifkan kembali engine ini"
                                  : "Hentikan sementara engine ini"
                            }
                            onClick={() => void handleToggle(f)}
                            className={`inline-flex h-8 items-center gap-1.5 rounded-lg border px-3 text-xs font-medium transition-colors ${
                              isRunningNow
                                ? "cursor-not-allowed border-[var(--border-subtle)] bg-[var(--surface-2)]/75 text-[var(--text-muted)]"
                                : isPaused
                                  ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-200 hover:bg-emerald-500/25"
                                  : "border-amber-500/40 bg-amber-500/15 text-amber-200 hover:bg-amber-500/25"
                            }`}
                          >
                            {isPaused ? <Play className="size-3.5" /> : <Pause className="size-3.5" />}
                            <span>{isPaused ? "Start / Resume" : "Pause"}</span>
                          </button>
                          <button
                            type="button"
                            onClick={() => setEditing({ ...f })}
                            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--border-default)] bg-[var(--surface-2)] px-3 text-xs text-[var(--text-primary)] hover:border-[var(--border-strong)]"
                          >
                            <Sliders className="size-3.5" />
                            <span>Schedule</span>
                          </button>
                          {f.can_run_now ? (
                            <button
                              type="button"
                              disabled={runDisabled}
                              title={runTitle}
                              onClick={() => void handleRunNow(f)}
                              className={`inline-flex h-8 items-center gap-1 rounded-lg border px-3 text-xs font-medium transition-colors ${
                                runDisabled
                                  ? "cursor-not-allowed border-[var(--border-subtle)] bg-[var(--surface-2)]/75 text-[var(--text-muted)]"
                                  : "border-sky-500/35 bg-sky-500/10 text-sky-200 hover:bg-sky-500/20"
                              }`}
                            >
                              {isRunningNow ? (
                                <RefreshCw className="size-3.5 animate-spin text-sky-400" />
                              ) : (
                                <Zap className="size-3.5" />
                              )}
                              <span>
                                {isRunningNow
                                  ? "Running..."
                                  : isCapped
                                    ? "Cap Reached"
                                    : isPaused
                                      ? "Paused"
                                      : "Run Now"}
                              </span>
                            </button>
                          ) : (
                            <button
                              type="button"
                              disabled
                              title={
                                isPaused
                                  ? "Service ini sedang di-pause. Klik Start / Resume untuk mengaktifkan."
                                  : "Service ini selalu aktif (on-demand / live) — tidak perlu tombol Run manual."
                              }
                              className="inline-flex h-8 cursor-not-allowed items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-2)]/60 px-3 text-xs text-[var(--text-muted)]"
                            >
                              <span
                                className={`size-1.5 rounded-full ${isPaused ? "bg-amber-500/50" : "bg-emerald-500/60"}`}
                              />
                              <span>{isPaused ? "Stopped" : "Already Live"}</span>
                            </button>
                          )}
                        </>
                      );
                    })()}
                  </div>
                </div>
              </div>
            );
            })}
          </div>

          {filteredFeatures.length > FEATURES_PAGE_SIZE && (
            <div className="flex shrink-0 items-center justify-between border-t border-[var(--border-subtle)] pt-2.5 font-mono text-[11px] text-[var(--text-muted)]">
              <span>
                Showing {(safeFeaturePage - 1) * FEATURES_PAGE_SIZE + 1}–{Math.min(safeFeaturePage * FEATURES_PAGE_SIZE, filteredFeatures.length)} of {filteredFeatures.length} features
              </span>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  disabled={safeFeaturePage <= 1}
                  onClick={() => setFeaturePage((p) => Math.max(1, p - 1))}
                  className="rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2.5 py-1 text-[var(--text-primary)] hover:border-[var(--border-strong)] disabled:cursor-not-allowed disabled:opacity-40"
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
        </div>

        {/* Right Pane: Over-Time Chart + Top Models + Recent Events (Independent Scroll) */}
        {data && (
          <div className="flex min-h-0 flex-col gap-3.5 overflow-y-auto pr-1 lg:col-span-4">
            <div className="shrink-0 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-4">
              <div className="mb-3 flex items-center justify-between">
                <div className="flex items-center gap-2 text-xs font-semibold text-[var(--text-primary)]">
                  <Activity className="size-4 text-sky-400" />
                  <span>Tokens Over Time (WIB)</span>
                </div>
                <div className="flex items-center gap-1">
                  {[7, 14, 30].map((d) => (
                    <button
                      key={d}
                      type="button"
                      onClick={() => setDaysRange(d)}
                      className={`rounded-md px-2 py-0.5 font-mono text-[10px] ${
                        daysRange === d ? "bg-sky-500/20 text-sky-200" : "bg-[var(--surface-2)] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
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
