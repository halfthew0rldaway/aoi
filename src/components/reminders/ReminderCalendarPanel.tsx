import * as React from "react";
import {
  AlertTriangle,
  Calendar as CalendarIcon,
  ChevronLeft,
  ChevronRight,
  GripVertical,
  RefreshCw,
} from "lucide-react";

import { ApiAuthError, nexusApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { CanonicalReminder } from "@/types/nexus";

export interface ReminderCalendarPanelProps {
  latestSeq: number;
  onAuthRequired: () => void;
  onSelectReminder: (reminder: CanonicalReminder) => void;
  onMutated: () => Promise<void>;
}

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"] as const;

function dateKey(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function buildMonthGrid(year: number, month: number): Date[] {
  const first = new Date(year, month, 1);
  const startOffset = (first.getDay() + 6) % 7; // Monday = 0
  const gridStart = new Date(year, month, 1 - startOffset);
  return Array.from({ length: 42 }, (_, idx) => new Date(gridStart.getFullYear(), gridStart.getMonth(), gridStart.getDate() + idx));
}

export function ReminderCalendarPanel({
  latestSeq,
  onAuthRequired,
  onSelectReminder,
  onMutated,
}: ReminderCalendarPanelProps) {
  const [cursor, setCursor] = React.useState(() => {
    const n = new Date();
    return new Date(n.getFullYear(), n.getMonth(), 1);
  });
  const [reminders, setReminders] = React.useState<CanonicalReminder[]>([]);
  const [selectedDay, setSelectedDay] = React.useState(() => dateKey(new Date()));
  const [loading, setLoading] = React.useState(true);
  const [notice, setNotice] = React.useState<string | null>(null);
  const [draggingId, setDraggingId] = React.useState<string | null>(null);
  const [pendingMove, setPendingMove] = React.useState<{
    rem: CanonicalReminder;
    targetDayKey: string;
    newMs: number;
  } | null>(null);
  const [moveBusy, setMoveBusy] = React.useState(false);

  const load = React.useCallback(async () => {
    setLoading(true);
    try {
      const res = await nexusApi.fetchReminders({ view: "active", page: 1, page_size: 200 });
      setReminders(res.items);
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setNotice(err instanceof Error ? err.message : "Failed to load calendar reminders.");
    } finally {
      setLoading(false);
    }
  }, [onAuthRequired]);

  React.useEffect(() => {
    void load();
  }, [load, latestSeq]);

  const byDay = React.useMemo(() => {
    const m = new Map<string, CanonicalReminder[]>();
    for (const r of reminders) {
      if (!r.scheduled_at_ms) continue;
      const k = dateKey(new Date(r.scheduled_at_ms));
      const arr = m.get(k) || [];
      arr.push(r);
      m.set(k, arr);
    }
    return m;
  }, [reminders]);

  const gridDays = React.useMemo(() => buildMonthGrid(cursor.getFullYear(), cursor.getMonth()), [cursor]);
  const todayKey = dateKey(new Date());
  const selectedDayItems = byDay.get(selectedDay) || [];

  const executeMove = async (rem: CanonicalReminder, newMs: number, targetDayKey: string) => {
    setMoveBusy(true);
    setNotice(null);
    try {
      const res = await nexusApi.updateReminder(rem.id, {
        expected_revision: rem.revision,
        scheduled_at_ms: newMs,
      });
      if (!res.ok && res.conflict) {
        setNotice(`Conflict while rescheduling '${rem.title}' — reloaded latest state.`);
      } else {
        setNotice(`Rescheduled '${rem.title}' to ${targetDayKey}.`);
      }
      setPendingMove(null);
      await Promise.all([load(), onMutated()]);
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setNotice(err instanceof Error ? err.message : "Reschedule failed.");
    } finally {
      setMoveBusy(false);
    }
  };

  const handleDropOnDay = (targetDay: Date) => {
    if (!draggingId) return;
    const rem = reminders.find((r) => r.id === draggingId);
    setDraggingId(null);
    if (!rem || !rem.scheduled_at_ms) return;
    const orig = new Date(rem.scheduled_at_ms);
    const tKey = dateKey(targetDay);
    if (tKey === dateKey(orig)) return;
    const nextDate = new Date(
      targetDay.getFullYear(),
      targetDay.getMonth(),
      targetDay.getDate(),
      orig.getHours(),
      orig.getMinutes(),
      0,
      0,
    );
    const newMs = nextDate.getTime();
    // Safe drag-to-reschedule: confirm before moving recurring or escalating reminders!
    if (rem.rrule || rem.escalation_policy.length > 0 || rem.allow_phone_call) {
      setPendingMove({ rem, targetDayKey: tKey, newMs });
      return;
    }
    void executeMove(rem, newMs, tKey);
  };

  return (
    <div className="grid min-h-0 flex-1 grid-cols-1 gap-3 p-4 lg:grid-cols-12 lg:overflow-hidden">
      {/* Left 8 cols: Monthly Calendar Grid */}
      <section className="flex min-h-0 flex-col rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] shadow-[var(--shadow-memphis-sm)] lg:col-span-8 lg:overflow-hidden">
        <div className="flex shrink-0 items-center justify-between border-b-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-3.5 py-2">
          <div className="flex items-center gap-2">
            <CalendarIcon className="size-4 text-[var(--memphis-cobalt)]" />
            <h3 className="font-display text-sm font-bold text-[var(--text-primary)]">
              {cursor.toLocaleDateString(undefined, { month: "long", year: "numeric" })}
            </h3>
            <span className="hidden font-mono text-[11px] text-[var(--text-secondary)] sm:inline">
              Drag a reminder chip onto any day to reschedule
            </span>
          </div>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              aria-label="Previous month"
              onClick={() => setCursor((d) => new Date(d.getFullYear(), d.getMonth() - 1, 1))}
              className="inline-flex size-7 items-center justify-center rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] text-[var(--text-primary)]"
            >
              <ChevronLeft className="size-4" />
            </button>
            <button
              type="button"
              onClick={() => {
                const n = new Date();
                setCursor(new Date(n.getFullYear(), n.getMonth(), 1));
                setSelectedDay(dateKey(n));
              }}
              className="h-7 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-2.5 font-display text-xs font-bold text-[#171717]"
            >
              Today
            </button>
            <button
              type="button"
              aria-label="Next month"
              onClick={() => setCursor((d) => new Date(d.getFullYear(), d.getMonth() + 1, 1))}
              className="inline-flex size-7 items-center justify-center rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] text-[var(--text-primary)]"
            >
              <ChevronRight className="size-4" />
            </button>
          </div>
        </div>

        {notice && (
          <div className="shrink-0 border-b border-[var(--memphis-ink-border)]/30 bg-[var(--memphis-teal)]/15 px-3 py-1.5 text-xs text-[var(--text-primary)]">
            {notice}
          </div>
        )}

        {pendingMove && (
          <div
            role="alertdialog"
            aria-label="Confirm reminder reschedule"
            className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)]/30 px-3.5 py-2 text-xs text-[var(--text-primary)]"
          >
            <span className="inline-flex items-center gap-1.5 font-medium">
              <AlertTriangle className="size-4 text-[var(--memphis-coral)]" />
              Move recurring/escalating reminder <strong>{pendingMove.rem.title}</strong> to{" "}
              <code className="font-mono font-bold">{pendingMove.targetDayKey}</code>?
            </span>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                disabled={moveBusy}
                onClick={() => void executeMove(pendingMove.rem, pendingMove.newMs, pendingMove.targetDayKey)}
                className="h-7 rounded-[5px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)] px-2.5 font-display text-xs font-bold text-white"
              >
                Confirm Move
              </button>
              <button
                type="button"
                disabled={moveBusy}
                onClick={() => setPendingMove(null)}
                className="h-7 rounded-[5px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-2.5 font-display text-xs font-bold text-[var(--text-primary)]"
              >
                Cancel
              </button>
            </div>
          </div>
        )}

        <div className="grid shrink-0 grid-cols-7 border-b border-[var(--memphis-ink-border)]/40 bg-[var(--surface-2)]/60">
          {WEEKDAYS.map((wd) => (
            <div key={wd} className="px-2 py-1.5 text-center font-mono text-[11px] font-bold uppercase text-[var(--text-secondary)]">
              {wd}
            </div>
          ))}
        </div>

        <div className="grid min-h-0 flex-1 grid-cols-7 auto-rows-fr overflow-y-auto">
          {gridDays.map((day) => {
            const k = dateKey(day);
            const inMonth = day.getMonth() === cursor.getMonth();
            const isToday = k === todayKey;
            const isSel = k === selectedDay;
            const dayItems = byDay.get(k) || [];
            return (
              <div
                key={k}
                onClick={() => setSelectedDay(k)}
                onDragOver={(e) => e.preventDefault()}
                onDrop={(e) => {
                  e.preventDefault();
                  handleDropOnDay(day);
                }}
                className={cn(
                  "flex min-h-[78px] min-w-0 cursor-pointer flex-col border-b border-r border-[var(--memphis-ink-border)]/25 p-1.5 transition-colors",
                  !inMonth && "opacity-45",
                  isSel && "bg-[var(--memphis-mustard)]/20",
                  !isSel && "hover:bg-[var(--surface-2)]/60",
                )}
              >
                <div className="flex items-center justify-between">
                  <span
                    className={cn(
                      "inline-flex size-5 items-center justify-center rounded-[4px] font-mono text-[11px] font-bold font-mono-tabular",
                      isToday
                        ? "border border-[var(--memphis-ink-border)] bg-[var(--memphis-cobalt)] text-white"
                        : "text-[var(--text-primary)]",
                    )}
                  >
                    {day.getDate()}
                  </span>
                  {dayItems.length > 0 && (
                    <span className="font-mono text-[10px] font-mono-tabular text-[var(--text-secondary)]">
                      {dayItems.length}
                    </span>
                  )}
                </div>
                <div className="mt-1 space-y-1">
                  {dayItems.slice(0, 2).map((rem) => (
                    <div
                      key={rem.id}
                      draggable
                      onDragStart={() => setDraggingId(rem.id)}
                      onClick={(e) => {
                        e.stopPropagation();
                        onSelectReminder(rem);
                      }}
                      title={`Drag to reschedule — ${rem.title}`}
                      className={cn(
                        "flex items-center gap-1 truncate rounded-[4px] border border-[var(--memphis-ink-border)] px-1 py-0.5 text-[10px] font-medium",
                        rem.priority === "critical" || rem.priority === "urgent"
                          ? "bg-[var(--memphis-coral)] text-white"
                          : "bg-[var(--surface-2)] text-[var(--text-primary)]",
                      )}
                    >
                      <GripVertical className="size-2.5 shrink-0 opacity-65" />
                      <span className="truncate">{rem.title}</span>
                    </div>
                  ))}
                  {dayItems.length > 2 && (
                    <div className="font-mono text-[10px] text-[var(--text-secondary)]">+{dayItems.length - 2} more</div>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </section>

      {/* Right 4 cols: Selected Day Agenda */}
      <aside className="flex min-h-0 flex-col rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] shadow-[var(--shadow-memphis-sm)] lg:col-span-4 lg:overflow-hidden">
        <div className="flex shrink-0 items-center justify-between border-b-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-3.5 py-2">
          <div>
            <h4 className="font-display text-xs font-bold uppercase tracking-wide text-[var(--text-primary)]">
              Day Agenda
            </h4>
            <p className="font-mono text-[11px] text-[var(--text-secondary)]">{selectedDay}</p>
          </div>
          <button
            type="button"
            onClick={() => void load()}
            disabled={loading}
            className="inline-flex size-7 items-center justify-center rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)]"
          >
            <RefreshCw className={cn("size-3.5", loading && "animate-spin")} />
          </button>
        </div>
        <div className="min-h-0 flex-1 space-y-2 overflow-y-auto p-3">
          {selectedDayItems.length === 0 ? (
            <p className="py-8 text-center text-xs text-[var(--text-secondary)]">No reminders scheduled on {selectedDay}.</p>
          ) : (
            selectedDayItems.map((rem) => (
              <button
                key={rem.id}
                type="button"
                onClick={() => onSelectReminder(rem)}
                className="w-full rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] p-2.5 text-left transition-transform hover:-translate-y-[1px]"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-display text-xs font-bold text-[var(--text-primary)]">{rem.title}</span>
                  <span className="font-mono text-[11px] font-mono-tabular text-[var(--text-secondary)]">
                    {rem.scheduled_at_ms
                      ? new Date(rem.scheduled_at_ms).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })
                      : "—"}
                  </span>
                </div>
                <div className="mt-1 flex items-center gap-1.5 font-mono text-[10px] uppercase text-[var(--text-secondary)]">
                  <span>{rem.category}</span>
                  <span>·</span>
                  <span>{rem.priority}</span>
                  {rem.rrule && (
                    <>
                      <span>·</span>
                      <span>recurring</span>
                    </>
                  )}
                </div>
              </button>
            ))
          )}
        </div>
      </aside>
    </div>
  );
}
