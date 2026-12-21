import * as React from "react";
import {
  Activity,
  CalendarClock,
  CheckCircle2,
  Clock,
  GitBranch,
  Pause,
  PhoneOff,
  Play,
  Plus,
  ReceiptText,
  RefreshCw,
  Square,
  Trash2,
  TrendingUp,
} from "lucide-react";

import { ActivityCityCard } from "@/components/situation/ActivityCityCard";
import { nexusApi } from "@/lib/api";
import {
  livingApi,
  type ActivityCityDayReal,
  type FocusOverviewResponse,
  type KnowledgeConnection,
  type LivingTimelineItem,
  type LivingTodayResponse,
  type MomentumResponse,
  type WeeklyReceiptResponse,
} from "@/lib/livingApi";
import { cn } from "@/lib/utils";
import type { WorkerActivityDay } from "@/types/nexus";

type LivingTab = "today" | "focus" | "city" | "momentum" | "connections" | "receipts";

function formatClock(totalSec: number): string {
  const s = Math.max(0, Math.floor(totalSec));
  const hh = Math.floor(s / 3600);
  const mm = Math.floor((s % 3600) / 60);
  const ss = s % 60;
  return hh > 0
    ? `${hh}:${String(mm).padStart(2, "0")}:${String(ss).padStart(2, "0")}`
    : `${String(mm).padStart(2, "0")}:${String(ss).padStart(2, "0")}`;
}

function toCityCardDays(days: ActivityCityDayReal[]): WorkerActivityDay[] {
  return days.map((d) => ({
    date: d.date,
    automations: d.focus + d.reminders,
    intel_ingestion: d.tasks + d.coding + d.milestones,
    research: d.academic + d.knowledge,
  }));
}

export function LivingOSPanel() {
  const [tab, setTab] = React.useState<LivingTab>("today");
  const [loading, setLoading] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  const [today, setToday] = React.useState<LivingTodayResponse | null>(null);
  const [focus, setFocus] = React.useState<FocusOverviewResponse | null>(null);
  const [cityDays, setCityDays] = React.useState<ActivityCityDayReal[]>([]);
  const [cityTotals, setCityTotals] = React.useState<Record<string, number>>({});
  const [timeline, setTimeline] = React.useState<LivingTimelineItem[]>([]);
  const [momentum, setMomentum] = React.useState<MomentumResponse | null>(null);
  const [connections, setConnections] = React.useState<KnowledgeConnection[]>([]);
  const [receipt, setReceipt] = React.useState<WeeklyReceiptResponse | null>(null);
  const [weatherNote, setWeatherNote] = React.useState<string | null>(null);
  const [shiftedId, setShiftedId] = React.useState<string | null>(null);

  // Focus form
  const [focusTitle, setFocusTitle] = React.useState("");
  const [focusMinutes, setFocusMinutes] = React.useState(45);
  const [focusDnd, setFocusDnd] = React.useState(true);
  const [nowTick, setNowTick] = React.useState(() => Date.now());

  // Timeline filter
  const [tlDomain, setTlDomain] = React.useState("");
  const [tlQuery, setTlQuery] = React.useState("");

  // Connection form
  const [edgeSrcType, setEdgeSrcType] = React.useState("project");
  const [edgeSrcId, setEdgeSrcId] = React.useState("");
  const [edgeRel, setEdgeRel] = React.useState("has_task");
  const [edgeTgtType, setEdgeTgtType] = React.useState("task");
  const [edgeTgtId, setEdgeTgtId] = React.useState("");

  const loadAll = React.useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [tRes, fRes, cRes, tlRes, mRes, kRes, rRes] = await Promise.all([
        livingApi.getToday(),
        livingApi.getFocus(),
        livingApi.getActivityCity(84),
        livingApi.getTimeline({ days: 14, domain: tlDomain || undefined, q: tlQuery || undefined }),
        livingApi.getMomentum(),
        livingApi.getConnections(),
        livingApi.getWeeklyReceipt(false),
      ]);
      setToday(tRes);
      setFocus(fRes);
      setCityDays(cRes.days);
      setCityTotals(cRes.totals);
      setTimeline(tlRes.items);
      setMomentum(mRes);
      setConnections(kRes.connections);
      setReceipt(rRes);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load Living Personal OS state.");
    } finally {
      setLoading(false);
    }
  }, [tlDomain, tlQuery]);

  React.useEffect(() => {
    void loadAll();
    if (typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent)) return;
    void fetch("/api/weather/alerts", { credentials: "same-origin" })
      .then((r) => (r.ok ? r.json() : null))
      .then((d: { alerts?: Array<{ title?: string; severity?: string }> } | null) => {
        const hit = (d?.alerts ?? []).find((a) => /rain|storm|hujan|petir|cuaca/i.test(String(a.title || "")));
        if (hit?.title) setWeatherNote(hit.title);
      })
      .catch(() => {});
  }, [loadAll]);

  // Smooth timestamp-authoritative countdown tick (never drifts after sleep/refresh)
  React.useEffect(() => {
    if (focus?.active?.status !== "running") return;
    const id = window.setInterval(() => setNowTick(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [focus?.active?.status]);

  const activeFocus = focus?.active ?? null;
  const liveRemainingSec = React.useMemo(() => {
    if (!activeFocus) return 0;
    if (activeFocus.status === "running" && activeFocus.ends_at_ms) {
      return Math.max(0, Math.round((activeFocus.ends_at_ms - nowTick) / 1000));
    }
    return activeFocus.remaining_sec;
  }, [activeFocus, nowTick]);

  const tabs: ReadonlyArray<{ id: LivingTab; label: string }> = [
    { id: "today", label: "Today" },
    { id: "focus", label: "Focus" },
    { id: "city", label: "City & Timeline" },
    { id: "momentum", label: "Momentum" },
    { id: "connections", label: "Connections" },
    { id: "receipts", label: "Receipts" },
  ];

  const handleStartFocus = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await livingApi.startFocus({
        title: focusTitle.trim() || "Deep Work Session",
        duration_min: focusMinutes,
        dnd_enabled: focusDnd,
        source_interface: "web",
        replace_active: false,
      });
      setFocusTitle("");
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start focus session.");
    }
  };

  const handleAddEdge = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!edgeSrcId.trim() || !edgeTgtId.trim()) return;
    try {
      await livingApi.createConnection({
        source_type: edgeSrcType,
        source_id: edgeSrcId.trim(),
        relation: edgeRel.trim() || "related_to",
        target_type: edgeTgtType,
        target_id: edgeTgtId.trim(),
      });
      setEdgeSrcId("");
      setEdgeTgtId("");
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create connection.");
    }
  };

  return (
    <div className="space-y-4">
      {/* Compact Memphis Header & Sub-Tabs */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-2.5 shadow-[var(--shadow-memphis-xs)]">
        <div className="flex flex-wrap items-center gap-1.5">
          {tabs.map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setTab(t.id)}
              className={cn(
                "rounded-[6px] border-2 px-2.5 py-1 font-mono text-[10.5px] font-bold uppercase tracking-wider transition-all",
                tab === t.id
                  ? "border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] text-[#171717] shadow-[2px_2px_0_var(--memphis-shadow)]"
                  : "border-transparent bg-transparent text-[var(--text-secondary)] hover:border-[var(--memphis-ink-border)] hover:bg-[var(--surface-2)]",
              )}
            >
              {t.label}
            </button>
          ))}
        </div>
        <button
          type="button"
          onClick={() => void loadAll()}
          disabled={loading}
          className="inline-flex h-7 items-center gap-1 rounded-[5px] border border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2 font-mono text-[10px] font-semibold text-[var(--text-primary)] disabled:opacity-50"
        >
          <RefreshCw className={cn("size-3", loading && "animate-spin")} />
          <span>Sync</span>
        </button>
      </div>

      {error && (
        <div role="alert" className="rounded-[8px] border-2 border-[var(--memphis-coral)] bg-[var(--memphis-coral-bg)] px-3 py-2 text-xs text-[var(--text-primary)]">
          {error}
        </div>
      )}

      {/* Adaptive Today */}
      {tab === "today" && (
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-3">
          <div className="rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-3.5 shadow-[var(--shadow-memphis-xs)]">
            <div className="flex items-center justify-between font-mono text-[10px] uppercase text-[var(--text-muted)]">
              <span>Suggested Next</span>
              <span className="rounded bg-[var(--memphis-teal)] px-1.5 py-0.5 font-bold text-[#171717]">
                {today?.service_health ?? "checking"}
              </span>
            </div>
            <p className="mt-2 font-display text-sm font-bold text-[var(--text-primary)]">
              {today?.suggested_next_action?.title ?? "All clear — start a focus block or review projects."}
            </p>
            <div className="mt-2 text-[11px] text-[var(--text-secondary)]">
              Overdue: <strong>{today?.overdue_reminders.length ?? 0}</strong> · Upcoming:{" "}
              <strong>{today?.upcoming_reminders.length ?? 0}</strong>
            </div>
          </div>

          <div className="rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-3.5 shadow-[var(--shadow-memphis-xs)]">
            <div className="flex items-center gap-1.5 font-mono text-[10px] uppercase text-[var(--text-muted)]">
              <Clock className="size-3.5" />
              <span>Active Focus</span>
            </div>
            {activeFocus ? (
              <div className="mt-2 space-y-1">
                <p className="font-display text-sm font-bold">{activeFocus.title}</p>
                <p className="font-mono text-lg font-bold text-[var(--memphis-teal)]">
                  {formatClock(liveRemainingSec)}
                </p>
                {activeFocus.dnd_active && (
                  <span className="inline-block rounded border border-[var(--memphis-ink-border)] bg-[var(--memphis-lavender)] px-1.5 py-0.5 font-mono text-[9px] font-bold text-[#171717]">
                    DND ACTIVE (TEMP)
                  </span>
                )}
              </div>
            ) : (
              <p className="mt-2 text-xs text-[var(--text-secondary)]">
                No active focus session. Switch to Focus tab to start one.
              </p>
            )}
          </div>

          <div className="rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-3.5 shadow-[var(--shadow-memphis-xs)]">
            <div className="flex items-center gap-1.5 font-mono text-[10px] uppercase text-[var(--text-muted)]">
              <PhoneOff className="size-3.5" />
              <span>Wake-Up Ring (Optional)</span>
            </div>
            <p className="mt-1.5 text-xs text-[var(--text-secondary)]">
              Status: <strong>OFF by default</strong>. Requires Twilio credentials, explicit opt-in, and verified +62 number in Reminder Settings.
            </p>
          </div>

          {weatherNote && today?.upcoming_reminders[0]?.scheduled_at_ms && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] border-2 border-[var(--memphis-cobalt)] bg-[var(--memphis-cobalt-bg)] p-3 md:col-span-2 lg:col-span-3">
              <div className="text-xs text-[var(--text-primary)]">
                <strong>Weather advisory:</strong> {weatherNote}. Upcoming reminder{" "}
                <em>{today.upcoming_reminders[0].title}</em> may benefit from an earlier departure buffer.
              </div>
              <button
                type="button"
                disabled={shiftedId === today.upcoming_reminders[0].id}
                onClick={() => {
                  const target = today.upcoming_reminders[0];
                  const nextMs = Number(target.scheduled_at_ms) - 15 * 60_000;
                  void nexusApi
                    .updateReminder(target.id, { scheduled_at_ms: nextMs, source_interface: "web" })
                    .then(() => {
                      setShiftedId(target.id);
                      void loadAll();
                    })
                    .catch(() => {});
                }}
                className="shrink-0 rounded-[5px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-2.5 py-1 font-mono text-[10.5px] font-bold text-[#171717] disabled:opacity-50"
              >
                {shiftedId === today.upcoming_reminders[0].id ? "Shifted -15m" : "Shift -15m"}
              </button>
            </div>
          )}
        </div>
      )}

      {/* Focus / Deep-Work Sessions */}
      {tab === "focus" && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
          <div className="space-y-3 rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-4 lg:col-span-5">
            <h4 className="font-display text-sm font-bold">Focus Session Control</h4>
            {activeFocus ? (
              <div className="space-y-3">
                <div className="rounded-[8px] border-2 border-[var(--memphis-teal)] bg-[var(--bg-base)] p-3">
                  <div className="flex items-center justify-between">
                    <span className="font-display text-sm font-bold">{activeFocus.title}</span>
                    <span className="rounded bg-[var(--memphis-teal)] px-1.5 py-0.5 font-mono text-[9px] font-bold uppercase text-[#171717]">
                      {activeFocus.status}
                    </span>
                  </div>
                  <p className="mt-1 font-mono text-3xl font-bold tabular-nums">{formatClock(liveRemainingSec)}</p>
                  <div className="mt-2 h-2 overflow-hidden rounded-full bg-[var(--surface-2)]">
                    <div className="h-full bg-[var(--memphis-teal)] transition-all" style={{ width: `${activeFocus.progress_pct}%` }} />
                  </div>
                </div>
                <div className="flex flex-wrap gap-2">
                  {activeFocus.status === "running" ? (
                    <button type="button" onClick={() => void livingApi.pauseFocus(activeFocus.id).then(loadAll)} className="inline-flex h-8 items-center gap-1 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-3 font-mono text-[11px] font-bold text-[#171717]">
                      <Pause className="size-3.5" /> Pause
                    </button>
                  ) : (
                    <button type="button" onClick={() => void livingApi.resumeFocus(activeFocus.id).then(loadAll)} className="inline-flex h-8 items-center gap-1 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-teal)] px-3 font-mono text-[11px] font-bold text-[#171717]">
                      <Play className="size-3.5" /> Resume
                    </button>
                  )}
                  <button type="button" onClick={() => void livingApi.extendFocus(activeFocus.id, 15).then(loadAll)} className="inline-flex h-8 items-center rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2.5 font-mono text-[11px] font-bold">
                    +15m
                  </button>
                  <button type="button" onClick={() => void livingApi.completeFocus(activeFocus.id).then(loadAll)} className="inline-flex h-8 items-center gap-1 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mint)] px-3 font-mono text-[11px] font-bold text-[#171717]">
                    <CheckCircle2 className="size-3.5" /> Complete
                  </button>
                  <button type="button" onClick={() => void livingApi.cancelFocus(activeFocus.id).then(loadAll)} className="inline-flex h-8 items-center gap-1 rounded-[6px] border border-[var(--border-default)] px-2.5 font-mono text-[11px] text-[var(--text-secondary)]">
                    <Square className="size-3" /> Cancel
                  </button>
                </div>
              </div>
            ) : (
              <form onSubmit={(e) => void handleStartFocus(e)} className="space-y-2.5">
                <input
                  value={focusTitle}
                  onChange={(e) => setFocusTitle(e.target.value)}
                  placeholder="e.g. Skripsi Chapter 4"
                  className="h-9 w-full rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)] px-2.5 text-xs"
                />
                <div className="flex items-center gap-2">
                  <input
                    type="number"
                    min={5}
                    max={240}
                    value={focusMinutes}
                    onChange={(e) => setFocusMinutes(Number(e.target.value) || 45)}
                    className="h-9 w-24 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)] px-2 font-mono text-xs"
                  />
                  <span className="text-xs text-[var(--text-secondary)]">minutes</span>
                  <label className="ml-auto flex items-center gap-1.5 text-xs">
                    <input type="checkbox" checked={focusDnd} onChange={(e) => setFocusDnd(e.target.checked)} />
                    Temp DND
                  </label>
                </div>
                <button type="submit" className="inline-flex h-9 w-full items-center justify-center gap-1.5 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-teal)] font-display text-xs font-bold text-[#171717] shadow-[var(--shadow-memphis-xs)]">
                  <Play className="size-3.5" /> Start Focus Session
                </button>
              </form>
            )}
          </div>

          <div className="space-y-2.5 rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-4 lg:col-span-7">
            <div className="flex items-center justify-between">
              <h4 className="font-display text-sm font-bold">Completed Focus History</h4>
              <span className="font-mono text-[10.5px] text-[var(--text-secondary)]">
                {focus?.summary.completed_count ?? 0} sessions · {focus?.summary.week_minutes ?? 0}m this week
              </span>
            </div>
            <ul className="max-h-56 space-y-1.5 overflow-y-auto">
              {(focus?.sessions ?? []).length === 0 ? (
                <li className="text-xs text-[var(--text-muted)]">No recorded sessions yet.</li>
              ) : (
                (focus?.sessions ?? []).map((s) => (
                  <li key={s.id} className="flex items-center justify-between rounded-[6px] border border-[var(--border-subtle)] bg-[var(--bg-base)] px-3 py-2 text-xs">
                    <span className="truncate font-semibold">{s.title}</span>
                    <span className="shrink-0 font-mono text-[10px] uppercase text-[var(--text-secondary)]">
                      {s.status} · {Math.round(s.elapsed_sec / 60)}m
                    </span>
                  </li>
                ))
              )}
            </ul>
          </div>
        </div>
      )}

      {/* Real Activity City & Unified Timeline */}
      {tab === "city" && (
        <div className="space-y-4">
          <ActivityCityCard
            days={toCityCardDays(cityDays)}
            title="Verified Personal Activity City"
            subtitle={`Backed by AOI Event Fabric (${cityTotals.total ?? 0} verified events · focus: ${cityTotals.focus ?? 0}, reminders: ${cityTotals.reminders ?? 0}, tasks: ${cityTotals.tasks ?? 0}).`}
          />
          <div className="space-y-2.5 rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h4 className="flex items-center gap-1.5 font-display text-sm font-bold">
                <Activity className="size-4 text-[var(--memphis-teal)]" /> Unified Event Timeline
              </h4>
              <div className="flex items-center gap-2">
                <select value={tlDomain} onChange={(e) => setTlDomain(e.target.value)} className="h-7 rounded border border-[var(--memphis-ink-border)] bg-[var(--bg-base)] px-2 font-mono text-[10px]">
                  <option value="">All domains</option>
                  <option value="focus_session">Focus</option>
                  <option value="reminder">Reminders</option>
                  <option value="task">Tasks</option>
                  <option value="knowledge">Knowledge</option>
                </select>
                <input value={tlQuery} onChange={(e) => setTlQuery(e.target.value)} placeholder="Search events..." className="h-7 w-36 rounded border border-[var(--memphis-ink-border)] bg-[var(--bg-base)] px-2 text-xs" />
              </div>
            </div>
            <ul className="max-h-64 space-y-1.5 overflow-y-auto">
              {timeline.length === 0 ? (
                <li className="text-xs text-[var(--text-muted)]">No matching verified events yet.</li>
              ) : (
                timeline.map((ev) => (
                  <li key={ev.id} className="flex items-center justify-between gap-2 rounded-[6px] border border-[var(--border-subtle)] bg-[var(--bg-base)] px-3 py-1.5 text-xs">
                    <div className="min-w-0">
                      <span className="font-semibold">{ev.title}</span>
                      <span className="ml-2 font-mono text-[10px] text-[var(--text-muted)]">{ev.event_type}</span>
                    </div>
                    <span className="shrink-0 font-mono text-[10px] text-[var(--text-secondary)]">
                      {ev.verified ? "verified" : "inferred"} · {ev.occurred_at.slice(5, 16).replace("T", " ")}
                    </span>
                  </li>
                ))
              )}
            </ul>
          </div>
        </div>
      )}

      {/* Momentum Engine */}
      {tab === "momentum" && momentum && (
        <div className="space-y-3">
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            {[
              { k: "Focus (7d)", v: `${momentum.metrics.focus_minutes_week}m` },
              { k: "Reminders Done", v: String(momentum.metrics.reminders_completed_week) },
              { k: "Completion Rate", v: momentum.metrics.reminder_completion_rate_pct === null ? "—" : `${momentum.metrics.reminder_completion_rate_pct}%` },
              { k: "Overdue Now", v: String(momentum.metrics.overdue_commitments) },
            ].map((m) => (
              <div key={m.k} className="rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-3 shadow-[var(--shadow-memphis-xs)]">
                <p className="font-mono text-[10px] uppercase text-[var(--text-muted)]">{m.k}</p>
                <p className="mt-1 font-display text-xl font-bold tabular-nums">{m.v}</p>
              </div>
            ))}
          </div>
          <div className="rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-3.5">
            <h4 className="flex items-center gap-1.5 font-display text-sm font-bold">
              <TrendingUp className="size-4 text-[var(--memphis-cobalt)]" /> Evidence-Backed Observations
            </h4>
            <ul className="mt-2 space-y-1.5 text-xs">
              {momentum.observations.map((obs, i) => (
                <li key={i} className="rounded-[6px] border border-[var(--border-subtle)] bg-[var(--bg-base)] px-3 py-2">
                  <span>{obs.text}</span>
                  <span className="ml-2 font-mono text-[9.5px] text-[var(--text-muted)]">({obs.basis})</span>
                </li>
              ))}
            </ul>
          </div>
        </div>
      )}

      {/* Living Knowledge Connections */}
      {tab === "connections" && (
        <div className="space-y-3 rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-4">
          <h4 className="flex items-center gap-1.5 font-display text-sm font-bold">
            <GitBranch className="size-4 text-[var(--memphis-cobalt)]" /> Living Knowledge Connections
          </h4>
          <form onSubmit={(e) => void handleAddEdge(e)} className="flex flex-wrap items-center gap-2">
            <input value={edgeSrcId} onChange={(e) => setEdgeSrcId(e.target.value)} placeholder="Source ID (e.g. proj-skripsi)" className="h-8 rounded border border-[var(--memphis-ink-border)] bg-[var(--bg-base)] px-2 text-xs" />
            <input value={edgeRel} onChange={(e) => setEdgeRel(e.target.value)} placeholder="relation" className="h-8 w-28 rounded border border-[var(--memphis-ink-border)] bg-[var(--bg-base)] px-2 font-mono text-xs" />
            <input value={edgeTgtId} onChange={(e) => setEdgeTgtId(e.target.value)} placeholder="Target ID (e.g. rem-123)" className="h-8 rounded border border-[var(--memphis-ink-border)] bg-[var(--bg-base)] px-2 text-xs" />
            <button type="submit" onClick={() => { setEdgeSrcType("project"); setEdgeTgtType("task"); }} className="inline-flex h-8 items-center gap-1 rounded-[5px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-cobalt)] px-2.5 font-mono text-[10.5px] font-bold text-white">
              <Plus className="size-3" /> Link
            </button>
          </form>
          <ul className="max-h-56 space-y-1.5 overflow-y-auto">
            {connections.length === 0 ? (
              <li className="text-xs text-[var(--text-muted)]">No confirmed entity links yet.</li>
            ) : (
              connections.map((c) => (
                <li key={c.id} className="flex items-center justify-between gap-2 rounded-[6px] border border-[var(--border-subtle)] bg-[var(--bg-base)] px-3 py-1.5 font-mono text-[11px]">
                  <span className="truncate">
                    {c.source_type}:{c.source_id} <strong>→ {c.relation} →</strong> {c.target_type}:{c.target_id}
                  </span>
                  <button type="button" aria-label="Remove connection" onClick={() => void livingApi.deleteConnection(c.id).then(loadAll)} className="text-[var(--text-muted)] hover:text-[var(--memphis-coral)]">
                    <Trash2 className="size-3.5" />
                  </button>
                </li>
              ))
            )}
          </ul>
        </div>
      )}

      {/* Sunday Receipts Weekly Digest */}
      {tab === "receipts" && receipt && (
        <div className="rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-4 shadow-[var(--shadow-memphis-xs)]">
          <div className="flex items-center justify-between">
            <h4 className="flex items-center gap-1.5 font-display text-sm font-bold">
              <ReceiptText className="size-4 text-[var(--memphis-mustard)]" /> Weekly Receipts · {receipt.week_key}
            </h4>
            <button type="button" onClick={() => void livingApi.getWeeklyReceipt(true).then(setReceipt)} className="rounded border border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2 py-0.5 font-mono text-[10px]">
              Refresh
            </button>
          </div>
          <div className="mt-3 grid grid-cols-2 gap-2 font-mono text-xs sm:grid-cols-4">
            <div className="rounded bg-[var(--bg-base)] p-2">Focus: <strong>{receipt.receipt.metrics.focus_minutes_week}m</strong></div>
            <div className="rounded bg-[var(--bg-base)] p-2">Done: <strong>{receipt.receipt.metrics.reminders_completed_week}</strong></div>
            <div className="rounded bg-[var(--bg-base)] p-2">Snoozed: <strong>{receipt.receipt.metrics.reminders_snoozed_week}</strong></div>
            <div className="rounded bg-[var(--bg-base)] p-2">City Total: <strong>{receipt.receipt.activity_totals_7d.total ?? 0}</strong></div>
          </div>
          <p className="mt-2 flex items-center gap-1 font-mono text-[10px] text-[var(--text-muted)]">
            <CalendarClock className="size-3" /> {receipt.receipt.definitions.note}
          </p>
        </div>
      )}
    </div>
  );
}

export default LivingOSPanel;
