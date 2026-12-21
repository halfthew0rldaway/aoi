import * as React from "react";
import {
  AlertTriangle,
  CalendarClock,
  Check,
  CheckCircle2,
  Clock,
  Compass,
  RefreshCw,
  Repeat,
  ShieldAlert,
} from "lucide-react";

import { PaginationControls } from "@/components/ui/pagination-controls";
import { ApiAuthError, nexusApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { CanonicalReminder, ReminderScheduleConflict } from "@/types/nexus";

export interface ReminderTimelineViewProps {
  latestSeq: number;
  onAuthRequired: () => void;
  onSelectReminder: (reminder: CanonicalReminder) => void;
  onQuickAction: (action: "ack" | "snooze" | "complete", rem: CanonicalReminder) => Promise<void>;
}

const PRIORITY_STRIPE: Record<string, string> = {
  critical: "bg-[var(--memphis-coral)]",
  urgent: "bg-[var(--memphis-mustard)]",
  high: "bg-[var(--memphis-cobalt)]",
  normal: "bg-[var(--memphis-teal)]",
  low: "bg-[var(--memphis-mint)]",
};

function dayHeading(ms: number): { key: string; label: string; isPast: boolean } {
  const d = new Date(ms);
  const now = new Date();
  const key = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const todayKey = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
  const tmr = new Date(now.getTime() + 86_400_000);
  const tmrKey = `${tmr.getFullYear()}-${String(tmr.getMonth() + 1).padStart(2, "0")}-${String(tmr.getDate()).padStart(2, "0")}`;
  const pretty = d.toLocaleDateString(undefined, { weekday: "long", month: "short", day: "numeric" });
  if (key === todayKey) return { key, label: `Today — ${pretty}`, isPast: false };
  if (key === tmrKey) return { key, label: `Tomorrow — ${pretty}`, isPast: false };
  return { key, label: pretty, isPast: key < todayKey };
}

export function ReminderTimelineView({
  latestSeq,
  onAuthRequired,
  onSelectReminder,
  onQuickAction,
}: ReminderTimelineViewProps) {
  const [items, setItems] = React.useState<CanonicalReminder[]>([]);
  const [conflicts, setConflicts] = React.useState<ReminderScheduleConflict[]>([]);
  const [horizonDays, setHorizonDays] = React.useState<number>(7);
  const [loading, setLoading] = React.useState(true);
  const [error, setError] = React.useState<string | null>(null);
  const [busyId, setBusyId] = React.useState<string | null>(null);
  const [page, setPage] = React.useState(1);

  const load = React.useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [remRes, confRes] = await Promise.all([
        nexusApi.fetchReminders({ view: "active", page: 1, page_size: 120 }),
        nexusApi.fetchReminderConflicts(horizonDays).catch(() => ({ ok: true, conflicts: [] })),
      ]);
      const now = Date.now();
      const cutoff = now + horizonDays * 86_400_000;
      const scheduled = remRes.items
        .filter((r) => r.scheduled_at_ms != null && r.scheduled_at_ms <= cutoff)
        .sort((a, b) => (a.scheduled_at_ms ?? 0) - (b.scheduled_at_ms ?? 0));
      setItems(scheduled);
      setConflicts(confRes.conflicts || []);
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setError(err instanceof Error ? err.message : "Failed to load timeline.");
    } finally {
      setLoading(false);
    }
  }, [horizonDays, onAuthRequired]);

  React.useEffect(() => {
    void load();
  }, [load, latestSeq]);

  const conflictByReminder = React.useMemo(() => {
    const map = new Map<string, ReminderScheduleConflict[]>();
    for (const c of conflicts) {
      const list = map.get(c.reminder_id) || [];
      list.push(c);
      map.set(c.reminder_id, list);
    }
    return map;
  }, [conflicts]);

  const groupedDays = React.useMemo(() => {
    const map = new Map<string, { key: string; label: string; isPast: boolean; items: CanonicalReminder[] }>();
    for (const rem of items) {
      if (!rem.scheduled_at_ms) continue;
      const h = dayHeading(rem.scheduled_at_ms);
      const existing = map.get(h.key);
      if (existing) existing.items.push(rem);
      else map.set(h.key, { ...h, items: [rem] });
    }
    return Array.from(map.values());
  }, [items]);

  const DAYS_PER_PAGE = 4;
  const totalPages = Math.max(1, Math.ceil(groupedDays.length / DAYS_PER_PAGE));
  const safePage = Math.min(page, totalPages);
  const visibleDays = groupedDays.slice((safePage - 1) * DAYS_PER_PAGE, safePage * DAYS_PER_PAGE);

  const runAction = async (act: "ack" | "snooze" | "complete", rem: CanonicalReminder) => {
    setBusyId(rem.id);
    try {
      await onQuickAction(act, rem);
      await load();
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3 p-4 lg:overflow-hidden">
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-3.5 py-2.5 shadow-[var(--shadow-memphis-sm)]">
        <div className="flex items-center gap-2">
          <CalendarClock className="size-4 text-[var(--memphis-cobalt)]" />
          <h3 className="font-display text-sm font-bold text-[var(--text-primary)]">Chronological Timeline</h3>
          <span className="rounded-[4px] border border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2 py-0.5 font-mono text-[11px] font-mono-tabular text-[var(--text-secondary)]">
            {items.length} scheduled
          </span>
          {conflicts.length > 0 && (
            <span className="inline-flex items-center gap-1 rounded-[4px] border border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)] px-2 py-0.5 font-mono text-[11px] font-bold text-white">
              <AlertTriangle className="size-3" />
              {conflicts.length} conflict{conflicts.length === 1 ? "" : "s"}
            </span>
          )}
        </div>
        <div className="flex items-center gap-2">
          {([1, 7, 14, 30] as const).map((days) => (
            <button
              key={days}
              type="button"
              onClick={() => {
                setHorizonDays(days);
                setPage(1);
              }}
              className={cn(
                "h-7 rounded-[6px] border-2 border-[var(--memphis-ink-border)] px-2.5 font-display text-xs font-bold transition-transform active:translate-y-[1px]",
                horizonDays === days
                  ? "bg-[var(--memphis-mustard)] text-[#171717]"
                  : "bg-[var(--surface-2)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
              )}
            >
              {days === 1 ? "24h" : `${days}d`}
            </button>
          ))}
          <button
            type="button"
            onClick={() => void load()}
            disabled={loading}
            className="inline-flex h-7 items-center gap-1 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2.5 font-display text-xs font-bold text-[var(--text-primary)]"
          >
            <RefreshCw className={cn("size-3.5", loading && "animate-spin")} />
            <span>Refresh</span>
          </button>
        </div>
      </div>

      {error && (
        <div role="alert" className="shrink-0 rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)]/15 px-3 py-2 text-xs text-[var(--text-primary)]">
          {error}
        </div>
      )}

      <div className="min-h-0 flex-1 overflow-y-auto pr-1">
        {loading && items.length === 0 ? (
          <div className="flex items-center justify-center py-12 text-xs text-[var(--text-secondary)]">
            <RefreshCw className="mr-2 size-4 animate-spin" />
            Building timeline…
          </div>
        ) : visibleDays.length === 0 ? (
          <div className="rounded-[10px] border-2 border-dashed border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-8 text-center text-xs text-[var(--text-secondary)]">
            No scheduled reminders within the next {horizonDays} day{horizonDays === 1 ? "" : "s"}.
          </div>
        ) : (
          <div className="space-y-4">
            {visibleDays.map((group) => (
              <section
                key={group.key}
                className="rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] shadow-[var(--shadow-memphis-sm)]"
              >
                <header
                  className={cn(
                    "flex items-center justify-between border-b-2 border-[var(--memphis-ink-border)] px-3.5 py-2",
                    group.isPast ? "bg-[var(--memphis-coral)]/15" : "bg-[var(--surface-2)]",
                  )}
                >
                  <span className="font-display text-xs font-bold uppercase tracking-wide text-[var(--text-primary)]">
                    {group.label}
                  </span>
                  <span className="font-mono text-[11px] font-mono-tabular text-[var(--text-secondary)]">
                    {group.items.length} item{group.items.length === 1 ? "" : "s"}
                  </span>
                </header>
                <div className="divide-y divide-[var(--memphis-ink-border)]/25">
                  {group.items.map((rem) => {
                    const timeStr = rem.scheduled_at_ms
                      ? new Date(rem.scheduled_at_ms).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })
                      : "--:--";
                    const remConflicts = conflictByReminder.get(rem.id) || [];
                    const ctxMeta = (rem.metadata?.context_resolution || rem.context) as Record<string, unknown> | undefined;
                    const isCommute = rem.category === "travel_commute" || Boolean(rem.location_key);
                    return (
                      <div
                        key={rem.id}
                        className="flex flex-wrap items-start justify-between gap-3 px-3.5 py-2.5 transition-colors hover:bg-[var(--surface-2)]/60"
                      >
                        <div className="flex min-w-0 flex-1 items-start gap-3">
                          <div className="flex shrink-0 flex-col items-center pt-0.5">
                            <span className="font-mono text-xs font-bold font-mono-tabular text-[var(--text-primary)]">
                              {timeStr}
                            </span>
                            <span
                              className={cn(
                                "mt-1 h-2.5 w-2.5 rounded-full border border-[var(--memphis-ink-border)]",
                                PRIORITY_STRIPE[rem.priority] || PRIORITY_STRIPE.normal,
                              )}
                            />
                          </div>
                          <div className="min-w-0 flex-1">
                            <button
                              type="button"
                              onClick={() => onSelectReminder(rem)}
                              className="text-left font-display text-sm font-bold text-[var(--text-primary)] hover:underline"
                            >
                              {rem.title}
                            </button>
                            {rem.description && (
                              <p className="mt-0.5 line-clamp-1 text-xs text-[var(--text-secondary)]">
                                {rem.description}
                              </p>
                            )}
                            <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                              <span className="rounded-[4px] border border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-1.5 py-0.5 font-mono text-[10px] uppercase text-[var(--text-secondary)]">
                                {rem.category}
                              </span>
                              {rem.rrule && (
                                <span className="inline-flex items-center gap-1 rounded-[4px] border border-[var(--memphis-ink-border)] bg-[var(--memphis-lavender)]/35 px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-primary)]">
                                  <Repeat className="size-2.5" />
                                  Recurring
                                </span>
                              )}
                              {isCommute && (
                                <span className="inline-flex items-center gap-1 rounded-[4px] border border-[var(--memphis-ink-border)] bg-[var(--memphis-teal)]/30 px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-primary)]">
                                  <Compass className="size-2.5" />
                                  Commute{rem.location_key ? `: ${rem.location_key}` : ""}
                                </span>
                              )}
                              {Boolean(ctxMeta?.resolution_kind) && (
                                <span className="rounded-[4px] border border-[var(--memphis-ink-border)] bg-[var(--memphis-mint)]/35 px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-primary)]">
                                  Context-linked
                                </span>
                              )}
                            </div>
                            {remConflicts.map((c, idx) => (
                              <div
                                key={idx}
                                className="mt-1.5 inline-flex items-center gap-1.5 rounded-[5px] border border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)]/15 px-2 py-0.5 text-[11px] font-medium text-[var(--text-primary)]"
                              >
                                <ShieldAlert className="size-3 shrink-0 text-[var(--memphis-coral)]" />
                                <span>{c.summary}</span>
                              </div>
                            ))}
                          </div>
                        </div>

                        <div className="flex shrink-0 items-center gap-1">
                          <button
                            type="button"
                            disabled={busyId === rem.id}
                            onClick={() => void runAction("ack", rem)}
                            title="Acknowledge"
                            className="inline-flex h-7 items-center gap-1 rounded-[5px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mint)] px-2 font-display text-[11px] font-bold text-[#171717] disabled:opacity-50"
                          >
                            <Check className="size-3" />
                            <span>Ack</span>
                          </button>
                          <button
                            type="button"
                            disabled={busyId === rem.id}
                            onClick={() => void runAction("snooze", rem)}
                            title="Snooze 15m"
                            className="inline-flex h-7 items-center gap-1 rounded-[5px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2 font-mono text-[11px] font-bold text-[var(--text-primary)] disabled:opacity-50"
                          >
                            <Clock className="size-3" />
                            <span>+15m</span>
                          </button>
                          <button
                            type="button"
                            disabled={busyId === rem.id}
                            onClick={() => void runAction("complete", rem)}
                            title="Mark Done"
                            className="inline-flex h-7 items-center gap-1 rounded-[5px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-teal)] px-2 font-display text-[11px] font-bold text-[#171717] disabled:opacity-50"
                          >
                            <CheckCircle2 className="size-3" />
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </section>
            ))}
          </div>
        )}
      </div>

      {totalPages > 1 && (
        <div className="shrink-0">
          <PaginationControls
            page={safePage}
            pageSize={DAYS_PER_PAGE}
            totalItems={groupedDays.length}
            onPageChange={setPage}
            itemLabel="days"
          />
        </div>
      )}
    </div>
  );
}
