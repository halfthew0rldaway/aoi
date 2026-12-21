import * as React from "react";
import {
  BellRing,
  Check,
  CheckCheck,
  Clock,
  ExternalLink,
  X,
} from "lucide-react";

import type { IncomingNotificationAlert } from "@/hooks/useReminderSync";
import {
  getNotificationMotionClass,
  SEVERITY_VISUAL_PROFILES,
} from "@/lib/notificationContract";
import { cn } from "@/lib/utils";

export interface IncomingNotificationOverlayProps {
  alerts: IncomingNotificationAlert[];
  onDone: (id: string) => Promise<void>;
  onAck: (id: string) => Promise<void>;
  onSnooze: (id: string, minutes: number) => Promise<void>;
  onDismiss: (id: string) => Promise<void>;
  onDismissLocal: (id: string) => void;
  onOpenDetails: (id: string) => void;
}

const SNOOZE_PRESETS = [5, 15, 30, 60] as const;
const MAX_VISIBLE = 3;

export function IncomingNotificationOverlay({
  alerts,
  onDone,
  onAck,
  onSnooze,
  onDismiss,
  onDismissLocal,
  onOpenDetails,
}: IncomingNotificationOverlayProps) {
  const [busyKey, setBusyKey] = React.useState<string | null>(null);
  const [openSnoozeId, setOpenSnoozeId] = React.useState<string | null>(null);
  const [errorNote, setErrorNote] = React.useState<string | null>(null);

  const visibleAlerts = alerts.slice(0, MAX_VISIBLE);
  const hiddenCount = Math.max(0, alerts.length - MAX_VISIBLE);

  // Auto-dismiss only non-sticky severities (informational / low / normal / high)
  React.useEffect(() => {
    const timers: number[] = [];
    for (const alert of visibleAlerts) {
      const ms = alert.presentation.auto_dismiss_ms;
      if (ms > 0 && !alert.notificationId.startsWith("preview-")) {
        timers.push(
          window.setTimeout(() => {
            onDismissLocal(alert.reminder.id);
          }, ms),
        );
      }
    }
    return () => {
      timers.forEach((t) => window.clearTimeout(t));
    };
  }, [visibleAlerts, onDismissLocal]);

  // Escape dismisses the top-most visible alert safely
  React.useEffect(() => {
    if (visibleAlerts.length === 0) return;
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") {
        if (openSnoozeId) {
          setOpenSnoozeId(null);
          return;
        }
        const top = visibleAlerts[0];
        if (!top) return;
        if (top.notificationId.startsWith("preview-")) {
          onDismissLocal(top.reminder.id);
        } else {
          void onDismiss(top.reminder.id).catch(() => onDismissLocal(top.reminder.id));
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [visibleAlerts, openSnoozeId, onDismiss, onDismissLocal]);

  if (visibleAlerts.length === 0) return null;

  const runAction = async (
    alert: IncomingNotificationAlert,
    label: string,
    fn: () => Promise<void>,
  ) => {
    const key = `${alert.notificationId}:${label}`;
    if (busyKey === key) return;
    setErrorNote(null);
    if (alert.notificationId.startsWith("preview-")) {
      onDismissLocal(alert.reminder.id);
      return;
    }
    setBusyKey(key);
    try {
      await fn();
    } catch (err) {
      setErrorNote(err instanceof Error ? err.message : `Could not ${label} reminder.`);
    } finally {
      setBusyKey(null);
    }
  };

  return (
    <div
      data-testid="incoming-notification-overlay"
      aria-live="assertive"
      aria-label="Live reminders and urgent alerts"
      className="pointer-events-none fixed right-3 top-16 z-[80] flex w-[min(360px,calc(100vw-24px))] flex-col gap-2.5 sm:right-5"
    >
      {visibleAlerts.map((alert) => {
        const { reminder, presentation } = alert;
        const visual = SEVERITY_VISUAL_PROFILES[presentation.severity];
        const motionCls = getNotificationMotionClass(presentation);
        const isPreview = alert.notificationId.startsWith("preview-");
        const isUrgent =
          presentation.severity === "urgent" || presentation.severity === "critical";
        const busyThis = busyKey?.startsWith(`${alert.notificationId}:`) ?? false;

        return (
          <div
            key={alert.notificationId}
            role={isUrgent ? "alertdialog" : "alert"}
            aria-label={`${visual.label} reminder: ${reminder.title}`}
            data-severity={presentation.severity}
            data-motion={presentation.motion_profile}
            style={
              {
                borderColor: visual.outlineCssVar,
                "--aoi-shake-repeats": String(presentation.shake_repeats),
              } as React.CSSProperties
            }
            className={cn(
              "pointer-events-auto rounded-[10px] border-2 bg-[var(--surface-1)] p-3 text-[var(--text-primary)] shadow-[var(--shadow-memphis-md)]",
              motionCls,
            )}
          >
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span
                    className={cn(
                      "inline-flex items-center gap-1 rounded-[4px] border border-[var(--memphis-ink-border)] px-1.5 py-0.5 font-mono text-[9.5px] font-bold uppercase tracking-wide",
                      visual.badgeBgClass,
                      visual.badgeTextClass,
                    )}
                  >
                    <BellRing className="size-2.5" />
                    <span>{visual.label}</span>
                  </span>
                  <span
                    className={cn(
                      "font-mono text-[10px] font-semibold",
                      presentation.is_overdue
                        ? "text-[var(--memphis-coral)]"
                        : "text-[var(--text-secondary)]",
                    )}
                  >
                    {presentation.due_label}
                  </span>
                  {isPreview && (
                    <span className="font-mono text-[9.5px] uppercase text-[var(--text-muted)]">
                      Preview
                    </span>
                  )}
                </div>
                <p className="mt-1.5 truncate font-display text-[13.5px] font-bold leading-snug text-[var(--text-primary)]">
                  {reminder.title}
                </p>
                {reminder.description && (
                  <p className="mt-0.5 line-clamp-2 text-[11.5px] leading-snug text-[var(--text-secondary)]">
                    {reminder.description}
                  </p>
                )}
              </div>

              <button
                type="button"
                aria-label={`Dismiss ${reminder.title}`}
                disabled={busyThis}
                onClick={() =>
                  void runAction(alert, "dismiss", () => onDismiss(reminder.id))
                }
                className="inline-flex size-7 shrink-0 items-center justify-center rounded-[5px] border border-[var(--border-default)] bg-[var(--surface-2)] text-[var(--text-secondary)] transition-colors hover:border-[var(--memphis-ink-border)] hover:text-[var(--text-primary)] disabled:opacity-40"
              >
                <X className="size-3.5" />
              </button>
            </div>

            {errorNote && (
              <p role="status" className="mt-2 font-mono text-[10px] text-[var(--memphis-coral)]">
                {errorNote}
              </p>
            )}

            <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                disabled={busyThis}
                onClick={() => void runAction(alert, "done", () => onDone(reminder.id))}
                className="inline-flex h-7 items-center gap-1 rounded-[5px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mint)] px-2 font-display text-[11px] font-bold text-[#171717] transition-transform active:translate-y-px disabled:opacity-45"
              >
                <CheckCheck className="size-3" />
                <span>Done</span>
              </button>
              <button
                type="button"
                disabled={busyThis}
                onClick={() => void runAction(alert, "ack", () => onAck(reminder.id))}
                className="inline-flex h-7 items-center gap-1 rounded-[5px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2 font-display text-[11px] font-bold text-[var(--text-primary)] transition-transform active:translate-y-px disabled:opacity-45"
              >
                <Check className="size-3" />
                <span>Ack</span>
              </button>
              <button
                type="button"
                disabled={busyThis}
                onClick={() =>
                  setOpenSnoozeId((cur) =>
                    cur === alert.notificationId ? null : alert.notificationId,
                  )
                }
                aria-expanded={openSnoozeId === alert.notificationId}
                className="inline-flex h-7 items-center gap-1 rounded-[5px] border border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-2 font-mono text-[10.5px] font-bold text-[#171717] disabled:opacity-45"
              >
                <Clock className="size-3" />
                <span>Snooze</span>
              </button>
              <button
                type="button"
                onClick={() => {
                  onOpenDetails(reminder.id);
                  if (isPreview) onDismissLocal(reminder.id);
                }}
                className="ml-auto inline-flex h-7 items-center gap-1 rounded-[5px] border border-[var(--border-default)] bg-transparent px-2 font-mono text-[10px] font-semibold text-[var(--text-secondary)] hover:border-[var(--memphis-ink-border)] hover:text-[var(--text-primary)]"
              >
                <ExternalLink className="size-3" />
                <span>Details</span>
              </button>
            </div>

            {openSnoozeId === alert.notificationId && (
              <div className="mt-2 flex flex-wrap items-center gap-1 border-t border-[var(--border-subtle)] pt-2">
                {SNOOZE_PRESETS.map((mins) => (
                  <button
                    key={mins}
                    type="button"
                    disabled={busyThis}
                    onClick={() => {
                      setOpenSnoozeId(null);
                      void runAction(alert, `snooze-${mins}`, () => onSnooze(reminder.id, mins));
                    }}
                    className="rounded-[4px] border border-[var(--memphis-ink-border)] bg-[var(--bg-base)] px-2 py-0.5 font-mono text-[10px] font-bold text-[var(--text-primary)] hover:bg-[var(--memphis-mustard)] hover:text-[#171717] disabled:opacity-45"
                  >
                    +{mins >= 60 ? `${mins / 60}h` : `${mins}m`}
                  </button>
                ))}
              </div>
            )}
          </div>
        );
      })}

      {hiddenCount > 0 && (
        <button
          type="button"
          onClick={() => onOpenDetails(alerts[MAX_VISIBLE].reminder.id)}
          className="pointer-events-auto self-end rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2.5 py-1 font-mono text-[10.5px] font-bold text-[var(--text-primary)] shadow-[var(--shadow-memphis-xs)]"
        >
          +{hiddenCount} more active reminder{hiddenCount > 1 ? "s" : ""}
        </button>
      )}
    </div>
  );
}

export default IncomingNotificationOverlay;
