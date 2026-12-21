import * as React from "react";

import { ApiAuthError, nexusApi } from "@/lib/api";
import {
  NOTIFICATION_SEVERITY_RANK,
  playNotificationCue,
  readLocalNotificationMute,
  resolveNotificationPresentation,
} from "@/lib/notificationContract";
import type {
  CanonicalReminder,
  NotificationPresentation,
  ReminderSettings,
  ReminderSyncEvent,
  ReminderViewFilter,
} from "@/types/nexus";

export type ReminderSyncStatus = "idle" | "connecting" | "live" | "reconnecting" | "offline";

export const REMINDER_SYNC_DOM_EVENT = "aoi-reminders-synced";
export const REMINDER_BROADCAST_CHANNEL = "aoi-reminder-notifications";
const TAB_ID = `tab-${Math.random().toString(36).slice(2, 10)}`;
const LS_DEDUP_KEY = "aoi.notif.osDedup.v1";

const IS_JSDOM =
  typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent);

export interface IncomingNotificationAlert {
  notificationId: string;
  reminder: CanonicalReminder;
  presentation: NotificationPresentation;
  receivedAtMs: number;
  seq: number;
}

export interface UseReminderSyncOptions {
  enabled?: boolean;
  onExternalChange?: (event: ReminderSyncEvent) => void;
  onAuthRequired?: () => void;
}

export interface ReminderSyncController {
  reminders: CanonicalReminder[];
  incomingAlerts: IncomingNotificationAlert[];
  settings: ReminderSettings | null;
  counts: Record<ReminderViewFilter, number> & { active?: number; attention?: number };
  latestSeq: number;
  status: ReminderSyncStatus;
  lastError: string | null;
  conflictNotice: string | null;
  clearConflictNotice: () => void;
  dismissAlertLocally: (reminderId: string) => void;
  pushPreviewAlert: (reminder: CanonicalReminder) => void;
  refresh: () => Promise<void>;
  ackReminder: (id: string) => Promise<void>;
  dismissReminder: (id: string) => Promise<void>;
  snoozeReminder: (id: string, minutes?: number) => Promise<void>;
  completeReminder: (id: string, syncTask?: boolean) => Promise<void>;
  cancelReminder: (id: string, scope?: "series" | "future" | "single") => Promise<void>;
  updateReminderSafe: (
    id: string,
    patch: Record<string, unknown>,
  ) => Promise<{ ok: boolean; conflict: boolean; reminder?: CanonicalReminder }>;
}

const EMPTY_COUNTS: Record<ReminderViewFilter, number> & { active?: number; attention?: number } = {
  all: 0,
  active: 0,
  upcoming: 0,
  due: 0,
  overdue: 0,
  attention: 0,
  snoozed: 0,
  recurring: 0,
  completed: 0,
  failed: 0,
  history: 0,
};

function mergeReminderSnapshot(
  current: CanonicalReminder[],
  incoming: CanonicalReminder,
): CanonicalReminder[] {
  const idx = current.findIndex((item) => item.id === incoming.id);
  if (idx === -1) {
    return [...current, incoming].sort(
      (a, b) => (a.scheduled_at_ms ?? a.created_at_ms) - (b.scheduled_at_ms ?? b.created_at_ms),
    );
  }
  const existing = current[idx];
  // Never let a stale revision overwrite a newer canonical server state
  if (existing.revision > incoming.revision) {
    return current;
  }
  const next = [...current];
  next[idx] = incoming;
  return next.sort(
    (a, b) => (a.scheduled_at_ms ?? a.created_at_ms) - (b.scheduled_at_ms ?? b.created_at_ms),
  );
}

function claimOsNotificationSlot(notifKey: string): boolean {
  if (typeof window === "undefined") return true;
  try {
    const raw = window.localStorage.getItem(LS_DEDUP_KEY);
    const parsed = raw ? (JSON.parse(raw) as Record<string, number>) : {};
    const now = Date.now();
    // Prune entries older than 5 minutes
    const clean: Record<string, number> = {};
    for (const [k, ts] of Object.entries(parsed)) {
      if (typeof ts === "number" && now - ts < 300_000) clean[k] = ts;
    }
    if (clean[notifKey]) return false;
    clean[notifKey] = now;
    window.localStorage.setItem(LS_DEDUP_KEY, JSON.stringify(clean));
    return true;
  } catch {
    return true;
  }
}

function getSystemReducedMotion(): boolean {
  if (typeof window === "undefined" || !window.matchMedia) return false;
  try {
    return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  } catch {
    return false;
  }
}

function isTerminalOrCleared(evType: string, rem?: CanonicalReminder): boolean {
  if (["acknowledged", "completed", "cancelled", "dismissed", "snoozed"].includes(evType)) {
    return true;
  }
  if (!rem) return false;
  if (["acknowledged", "completed", "cancelled", "expired", "snoozed"].includes(rem.lifecycle_state)) {
    return true;
  }
  if (Boolean(rem.metadata?.active_notification_dismissed) || rem.muted) {
    return true;
  }
  return false;
}

function sortAlerts(alerts: IncomingNotificationAlert[]): IncomingNotificationAlert[] {
  return [...alerts].sort((a, b) => {
    const rankDiff =
      (NOTIFICATION_SEVERITY_RANK[b.presentation.severity] ?? 0) -
      (NOTIFICATION_SEVERITY_RANK[a.presentation.severity] ?? 0);
    if (rankDiff !== 0) return rankDiff;
    return b.receivedAtMs - a.receivedAtMs;
  });
}

function isConflictError(err: unknown): err is Error & { status: number; current: CanonicalReminder } {
  return Boolean(
    err &&
      typeof err === "object" &&
      (err as { status?: number }).status === 409 &&
      (err as { current?: CanonicalReminder }).current,
  );
}

/**
 * Single app-wide canonical reminder synchronization hook.
 *
 * Maintains a resilient SSE connection to `GET /api/reminders/stream` with
 * `Last-Event-ID` cursor replay, visibility/online catch-up, conflict-safe
 * optimistic updates with rollback (409 reconciliation), BroadcastChannel
 * multi-tab notification deduplication & live action sync, and the incoming
 * urgent alert queue feeding `IncomingNotificationOverlay`.
 */
export function useReminderSync({
  enabled = true,
  onExternalChange,
  onAuthRequired,
}: UseReminderSyncOptions = {}): ReminderSyncController {
  const [reminders, setReminders] = React.useState<CanonicalReminder[]>([]);
  const [incomingAlerts, setIncomingAlerts] = React.useState<IncomingNotificationAlert[]>([]);
  const [settings, setSettings] = React.useState<ReminderSettings | null>(null);
  const [counts, setCounts] = React.useState<Record<ReminderViewFilter, number> & { active?: number; attention?: number }>(EMPTY_COUNTS);
  const [latestSeq, setLatestSeq] = React.useState<number>(0);
  const [status, setStatus] = React.useState<ReminderSyncStatus>("idle");
  const [lastError, setLastError] = React.useState<string | null>(null);
  const [conflictNotice, setConflictNotice] = React.useState<string | null>(null);

  const latestSeqRef = React.useRef<number>(0);
  const remindersRef = React.useRef<CanonicalReminder[]>([]);
  remindersRef.current = reminders;
  const settingsRef = React.useRef<ReminderSettings | null>(null);
  settingsRef.current = settings;
  const onExternalChangeRef = React.useRef(onExternalChange);
  onExternalChangeRef.current = onExternalChange;
  const onAuthRequiredRef = React.useRef(onAuthRequired);
  onAuthRequiredRef.current = onAuthRequired;
  const seenBrowserNotifIdsRef = React.useRef<Set<string>>(new Set());
  const refreshGenRef = React.useRef<number>(0);
  const refreshAbortRef = React.useRef<AbortController | null>(null);
  const debouncedRefreshTimerRef = React.useRef<number | null>(null);
  const replayCutoffSeqRef = React.useRef<number>(0);
  const bcRef = React.useRef<BroadcastChannel | null>(null);

  const broadcastDomSync = React.useCallback((detail: Record<string, unknown>) => {
    if (typeof window !== "undefined") {
      window.dispatchEvent(new CustomEvent(REMINDER_SYNC_DOM_EVENT, { detail }));
    }
  }, []);

  const postCrossTab = React.useCallback((msg: Record<string, unknown>) => {
    try {
      bcRef.current?.postMessage({ ...msg, tabId: TAB_ID, ts: Date.now() });
    } catch {
      // BroadcastChannel unsupported or closed
    }
  }, []);

  const removeIncomingAlert = React.useCallback((reminderId: string) => {
    setIncomingAlerts((prev) => prev.filter((a) => a.reminder.id !== reminderId));
  }, []);

  const enqueueIncomingAlert = React.useCallback(
    (rem: CanonicalReminder, seq: number, opts?: { isPreview?: boolean; fromCrossTab?: boolean }) => {
      if (!opts?.isPreview && readLocalNotificationMute()) return;
      const pres = resolveNotificationPresentation(rem, {
        settings: settingsRef.current,
        systemPrefersReduced: getSystemReducedMotion(),
      });
      if (!pres.actionable && !opts?.isPreview) {
        removeIncomingAlert(rem.id);
        return;
      }
      setIncomingAlerts((prev) => {
        const filtered = prev.filter((a) => a.reminder.id !== rem.id);
        return sortAlerts([
          ...filtered,
          {
            notificationId: pres.notification_id,
            reminder: rem,
            presentation: pres,
            receivedAtMs: Date.now(),
            seq,
          },
        ]);
      });
      if (!opts?.fromCrossTab && !opts?.isPreview) {
        const soundOk = Boolean(settingsRef.current?.sound_enabled) && !readLocalNotificationMute();
        playNotificationCue(pres.sound_cue, soundOk);
      }
    },
    [removeIncomingAlert],
  );

  // Set up BroadcastChannel multi-tab coordination & deduplication
  React.useEffect(() => {
    if (typeof window === "undefined" || typeof BroadcastChannel === "undefined") return;
    let bc: BroadcastChannel;
    try {
      bc = new BroadcastChannel(REMINDER_BROADCAST_CHANNEL);
    } catch {
      return;
    }
    bcRef.current = bc;
    bc.onmessage = (e: MessageEvent) => {
      const data = e.data as {
        type?: string;
        tabId?: string;
        reminderId?: string;
        reminder?: CanonicalReminder;
        settings?: ReminderSettings;
        seq?: number;
      };
      if (!data || data.tabId === TAB_ID) return;
      if (data.type === "alert_cleared" && data.reminderId) {
        removeIncomingAlert(data.reminderId);
        if (data.reminder) {
          setReminders((prev) => mergeReminderSnapshot(prev, data.reminder!));
        }
      } else if (data.type === "reminder_updated" && data.reminder) {
        setReminders((prev) => mergeReminderSnapshot(prev, data.reminder!));
        if (
          ["acknowledged", "completed", "cancelled", "expired", "snoozed"].includes(data.reminder.lifecycle_state) ||
          Boolean(data.reminder.metadata?.active_notification_dismissed)
        ) {
          removeIncomingAlert(data.reminder.id);
        } else {
          // Reflect rescheduled/updated text inside active alert card without re-shaking
          setIncomingAlerts((prev) =>
            prev.map((a) =>
              a.reminder.id === data.reminder!.id
                ? {
                    ...a,
                    reminder: data.reminder!,
                    presentation: resolveNotificationPresentation(data.reminder!, {
                      settings: settingsRef.current,
                      systemPrefersReduced: getSystemReducedMotion(),
                    }),
                  }
                : a,
            ),
          );
        }
      } else if (data.type === "settings_updated" && data.settings) {
        setSettings(data.settings);
      } else if (data.type === "incoming_alert" && data.reminder) {
        enqueueIncomingAlert(data.reminder, Number(data.seq ?? 0), { fromCrossTab: true });
      }
    };
    return () => {
      bc.close();
      bcRef.current = null;
    };
  }, [enqueueIncomingAlert, removeIncomingAlert]);

  const refresh = React.useCallback(async () => {
    const gen = ++refreshGenRef.current;
    refreshAbortRef.current?.abort();
    const ctrl = new AbortController();
    refreshAbortRef.current = ctrl;
    try {
      const res = await nexusApi.fetchReminders({ view: "active" as ReminderViewFilter, page_size: 200 }, ctrl.signal);
      if (gen !== refreshGenRef.current) return;
      setReminders((prev) => {
        const prevMap = new Map(prev.map((r) => [r.id, r]));
        const merged = res.items.map((srv) => {
          const local = prevMap.get(srv.id);
          return local && local.revision > srv.revision ? local : srv;
        });
        return merged.sort(
          (a, b) => (a.scheduled_at_ms ?? a.created_at_ms) - (b.scheduled_at_ms ?? b.created_at_ms),
        );
      });
      // Reconcile incoming alerts against latest server truth
      const activeIds = new Set(res.items.map((r) => r.id));
      const srvMap = new Map(res.items.map((r) => [r.id, r]));
      setIncomingAlerts((prev) =>
        prev
          .filter((a) => {
            if (a.notificationId.startsWith("preview-")) return true;
            if (!activeIds.has(a.reminder.id)) return false;
            const latest = srvMap.get(a.reminder.id);
            if (!latest) return false;
            return !isTerminalOrCleared("", latest);
          })
          .map((a) => {
            const latest = srvMap.get(a.reminder.id);
            if (!latest || latest.revision <= a.reminder.revision) return a;
            return {
              ...a,
              reminder: latest,
              presentation: resolveNotificationPresentation(latest, {
                settings: settingsRef.current,
                systemPrefersReduced: getSystemReducedMotion(),
              }),
            };
          }),
      );
      setCounts(res.counts);
      if (typeof res.latest_seq === "number" && res.latest_seq > latestSeqRef.current) {
        latestSeqRef.current = res.latest_seq;
        setLatestSeq(res.latest_seq);
      }
      setLastError(null);
    } catch (err) {
      if (ctrl.signal.aborted || gen !== refreshGenRef.current) return;
      if (err instanceof ApiAuthError) {
        if (err.recoverable) onAuthRequiredRef.current?.();
        return;
      }
      setLastError(err instanceof Error ? err.message : "Failed to sync reminders");
    }
  }, []);

  // Load canonical notification experience settings once on mount (outside jsdom auto-storm)
  React.useEffect(() => {
    if (!enabled || IS_JSDOM) return;
    let active = true;
    void nexusApi
      .fetchReminderSettings()
      .then((res) => {
        if (active && res.settings) setSettings(res.settings);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [enabled]);

  const scheduleDebouncedRefresh = React.useCallback(() => {
    if (typeof window === "undefined") {
      void refresh();
      return;
    }
    if (debouncedRefreshTimerRef.current !== null) {
      window.clearTimeout(debouncedRefreshTimerRef.current);
    }
    debouncedRefreshTimerRef.current = window.setTimeout(() => {
      debouncedRefreshTimerRef.current = null;
      void refresh();
    }, 300);
  }, [refresh]);

  const applySyncEvent = React.useCallback(
    (eventName: string, raw: Record<string, unknown>) => {
      if (eventName === "resync_required") {
        setStatus("live");
        scheduleDebouncedRefresh();
        return;
      }
      if (eventName === "sync_ready") {
        const replayedCount = Number(raw.replayed_count ?? 0);
        const seq = Number(raw.latest_seq ?? 0);
        if (replayedCount > 0) {
          replayCutoffSeqRef.current = Math.max(replayCutoffSeqRef.current, seq);
        } else if (seq > latestSeqRef.current) {
          latestSeqRef.current = seq;
          setLatestSeq(seq);
        }
        setStatus("live");
        return;
      }
      if (eventName === "heartbeat") {
        const seq = Number(raw.latest_seq ?? 0);
        if (seq > latestSeqRef.current) {
          latestSeqRef.current = seq;
          setLatestSeq(seq);
        }
        setStatus("live");
        return;
      }

      const ev = raw as unknown as ReminderSyncEvent;
      const isHistoricalReplay = typeof ev.seq === "number" && ev.seq <= replayCutoffSeqRef.current;
      if (typeof ev.seq === "number" && ev.seq > latestSeqRef.current) {
        latestSeqRef.current = ev.seq;
        setLatestSeq(ev.seq);
      }

      if (ev.event_type === "settings_updated" && ev.payload && typeof ev.payload === "object") {
        const nextSettings = (ev.payload as { settings?: ReminderSettings }).settings;
        if (nextSettings) {
          setSettings(nextSettings);
          postCrossTab({ type: "settings_updated", settings: nextSettings });
        }
      }

      const rem = ev.payload?.reminder as CanonicalReminder | undefined;
      if (rem && typeof rem.id === "string") {
        const mergedRem: CanonicalReminder = ev.payload?.notification
          ? { ...rem, notification_presentation: ev.payload.notification }
          : rem;
        setReminders((prev) => mergeReminderSnapshot(prev, mergedRem));

        if (isTerminalOrCleared(ev.event_type, mergedRem)) {
          removeIncomingAlert(mergedRem.id);
          postCrossTab({ type: "alert_cleared", reminderId: mergedRem.id, reminder: mergedRem });
        } else if (ev.event_type === "rescheduled" || ev.event_type === "updated") {
          setIncomingAlerts((prev) =>
            prev.map((a) =>
              a.reminder.id === mergedRem.id
                ? {
                    ...a,
                    reminder: mergedRem,
                    presentation: resolveNotificationPresentation(mergedRem, {
                      settings: settingsRef.current,
                      systemPrefersReduced: getSystemReducedMotion(),
                    }),
                  }
                : a,
            ),
          );
          postCrossTab({ type: "reminder_updated", reminder: mergedRem });
        } else if (
          !isHistoricalReplay &&
          (ev.event_type === "delivery_updated" || ev.event_type === "escalation_step") &&
          (mergedRem.lifecycle_state === "notified" || mergedRem.lifecycle_state === "escalating")
        ) {
          const notifKey = `${mergedRem.id}:${ev.seq}`;
          if (!seenBrowserNotifIdsRef.current.has(notifKey)) {
            seenBrowserNotifIdsRef.current.add(notifKey);
            enqueueIncomingAlert(mergedRem, ev.seq);
            postCrossTab({ type: "incoming_alert", reminder: mergedRem, seq: ev.seq });

            // Multi-tab deduplicated OS Notification strictly respecting user setting & local mute
            const osEnabled =
              settingsRef.current?.browser_notifications_enabled !== false &&
              !readLocalNotificationMute();
            if (
              osEnabled &&
              claimOsNotificationSlot(notifKey) &&
              typeof window !== "undefined" &&
              "Notification" in window &&
              Notification.permission === "granted"
            ) {
              try {
                const pres = resolveNotificationPresentation(mergedRem, {
                  settings: settingsRef.current,
                });
                new Notification(`Friday Reminder · ${mergedRem.title}`, {
                  body: `${pres.label} · ${mergedRem.description || pres.due_label}`,
                  tag: `aoi-rem-${mergedRem.id}`,
                });
              } catch {
                // ignore browser notification failures
              }
            }
          }
        }
      }

      scheduleDebouncedRefresh();
      onExternalChangeRef.current?.(ev);
      if (!isHistoricalReplay) {
        broadcastDomSync({ event: ev });
      }
    },
    [broadcastDomSync, enqueueIncomingAlert, postCrossTab, removeIncomingAlert, scheduleDebouncedRefresh],
  );

  // Main SSE subscription loop with exponential backoff & resilient visibility/online reconnect
  React.useEffect(() => {
    if (!enabled || IS_JSDOM) return;

    let cancelled = false;
    let streamActive = false;
    let activeAbort: AbortController | null = null;
    let reconnectTimer: number | null = null;
    let backoffMs = 1500;

    const connect = async () => {
      if (cancelled || streamActive) return;
      if (typeof navigator !== "undefined" && navigator.onLine === false) {
        setStatus("offline");
        return;
      }
      streamActive = true;
      setStatus(latestSeqRef.current > 0 ? "reconnecting" : "connecting");
      await refresh();
      if (cancelled) {
        streamActive = false;
        return;
      }

      activeAbort?.abort();
      const ctrl = new AbortController();
      activeAbort = ctrl;

      let shouldRetry = true;
      try {
        await nexusApi.streamReminderEvents({
          sinceSeq: latestSeqRef.current,
          signal: ctrl.signal,
          onEvent: (eventName, data) => {
            backoffMs = 1500;
            applySyncEvent(eventName, data);
          },
        });
        if (!cancelled) setStatus("reconnecting");
      } catch (err) {
        if (cancelled || ctrl.signal.aborted) {
          shouldRetry = false;
        } else if (err instanceof ApiAuthError) {
          setStatus("idle");
          if (err.recoverable) onAuthRequiredRef.current?.();
          shouldRetry = false;
        } else {
          setLastError(err instanceof Error ? err.message : "Reminder stream disconnected");
          setStatus(typeof navigator !== "undefined" && navigator.onLine === false ? "offline" : "reconnecting");
        }
      } finally {
        streamActive = false;
      }

      if (!cancelled && shouldRetry) {
        if (typeof navigator !== "undefined" && navigator.onLine === false) {
          setStatus("offline");
          return;
        }
        const delay = backoffMs;
        backoffMs = Math.min(30_000, Math.round(backoffMs * 1.8));
        reconnectTimer = window.setTimeout(() => {
          reconnectTimer = null;
          void connect();
        }, delay);
      }
    };

    const handleReconnectSignal = () => {
      if (cancelled) return;
      if (typeof document !== "undefined" && document.hidden) return;
      if (typeof navigator !== "undefined" && navigator.onLine === false) {
        setStatus("offline");
        return;
      }
      if (reconnectTimer !== null) {
        window.clearTimeout(reconnectTimer);
        reconnectTimer = null;
      }
      backoffMs = 1500;
      if (!streamActive) void connect();
      else void refresh();
    };

    const handleOffline = () => {
      if (reconnectTimer !== null) {
        window.clearTimeout(reconnectTimer);
        reconnectTimer = null;
      }
      activeAbort?.abort();
      streamActive = false;
      setStatus("offline");
    };

    void connect();
    window.addEventListener("online", handleReconnectSignal);
    window.addEventListener("offline", handleOffline);
    document.addEventListener("visibilitychange", handleReconnectSignal);

    return () => {
      cancelled = true;
      streamActive = false;
      activeAbort?.abort();
      refreshAbortRef.current?.abort();
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer);
      if (debouncedRefreshTimerRef.current !== null) window.clearTimeout(debouncedRefreshTimerRef.current);
      window.removeEventListener("online", handleReconnectSignal);
      window.removeEventListener("offline", handleOffline);
      document.removeEventListener("visibilitychange", handleReconnectSignal);
    };
  }, [enabled, refresh, applySyncEvent]);

  const runOptimisticAction = React.useCallback(
    async (
      id: string,
      actionName: string,
      optimisticPatch: Partial<CanonicalReminder>,
      exec: (expectedRevision?: number) => Promise<{ ok: boolean; reminder: CanonicalReminder }>,
    ) => {
      const prevReminders = remindersRef.current;
      const prevAlerts = incomingAlerts;
      const target = prevReminders.find((r) => r.id === id);

      // Optimistic update + immediate alert dismissal
      if (target) {
        const optRem: CanonicalReminder = {
          ...target,
          ...optimisticPatch,
          metadata: { ...target.metadata, ...(optimisticPatch.metadata ?? {}) },
        };
        setReminders((cur) => cur.map((r) => (r.id === id ? optRem : r)));
      }
      removeIncomingAlert(id);

      try {
        const res = await exec(target?.revision);
        setReminders((cur) => mergeReminderSnapshot(cur, res.reminder));
        setConflictNotice(null);
        postCrossTab({ type: "alert_cleared", reminderId: id, reminder: res.reminder });
        broadcastDomSync({ action: actionName, reminder: res.reminder });
        await refresh();
      } catch (err) {
        if (isConflictError(err)) {
          setReminders((cur) => mergeReminderSnapshot(cur, err.current));
          setConflictNotice(
            `Updated from another device (${err.current.source_interface}) — reloaded revision #${err.current.revision}.`,
          );
          postCrossTab({ type: "reminder_updated", reminder: err.current });
          broadcastDomSync({ action: "conflict_reconciled", reminder: err.current });
          return;
        }
        // Rollback optimistic UI state strictly when backend rejects the action
        setReminders(prevReminders);
        setIncomingAlerts(prevAlerts);
        setLastError(err instanceof Error ? err.message : `Failed to ${actionName} reminder`);
        throw err;
      }
    },
    [broadcastDomSync, incomingAlerts, postCrossTab, refresh, removeIncomingAlert],
  );

  const ackReminder = React.useCallback(
    async (id: string) =>
      runOptimisticAction(id, "ack", { lifecycle_state: "acknowledged" }, (rev) =>
        nexusApi.ackReminder(id, "web", { expected_revision: rev }),
      ),
    [runOptimisticAction],
  );

  const dismissReminder = React.useCallback(
    async (id: string) =>
      runOptimisticAction(
        id,
        "dismiss",
        { metadata: { active_notification_dismissed: true } },
        (rev) => nexusApi.dismissReminder(id, { via: "web", expected_revision: rev }),
      ),
    [runOptimisticAction],
  );

  const snoozeReminder = React.useCallback(
    async (id: string, minutes?: number) =>
      runOptimisticAction(
        id,
        "snooze",
        {
          lifecycle_state: "snoozed",
          snoozed_until_ms: Date.now() + (minutes ?? 15) * 60_000,
        },
        (rev) =>
          nexusApi.snoozeReminder(id, {
            minutes,
            source_interface: "web",
            expected_revision: rev,
          }),
      ),
    [runOptimisticAction],
  );

  const completeReminder = React.useCallback(
    async (id: string, syncTask = true) =>
      runOptimisticAction(id, "complete", { lifecycle_state: "completed" }, (rev) =>
        nexusApi.completeReminder(id, {
          sync_task: syncTask,
          source_interface: "web",
          expected_revision: rev,
        }),
      ),
    [runOptimisticAction],
  );

  const cancelReminder = React.useCallback(
    async (id: string, scope: "series" | "future" | "single" = "series") =>
      runOptimisticAction(id, "cancel", { lifecycle_state: "cancelled" }, (rev) =>
        nexusApi.cancelReminder(id, {
          scope,
          source_interface: "web",
          expected_revision: rev,
        }),
      ),
    [runOptimisticAction],
  );

  const updateReminderSafe = React.useCallback(
    async (id: string, patch: Record<string, unknown>) => {
      const local = remindersRef.current.find((r) => r.id === id);
      const res = await nexusApi.updateReminder(id, {
        ...patch,
        expected_revision: local?.revision,
        source_interface: "web",
      });
      if (res.conflict) {
        setReminders((prev) => mergeReminderSnapshot(prev, res.current));
        setConflictNotice(
          `Updated from another device (${res.current.source_interface}) — reloaded latest revision #${res.current.revision}.`,
        );
        postCrossTab({ type: "reminder_updated", reminder: res.current });
        broadcastDomSync({ action: "conflict_reconciled", reminder: res.current });
        return { ok: false, conflict: true, reminder: res.current };
      }
      setReminders((prev) => mergeReminderSnapshot(prev, res.reminder));
      setConflictNotice(null);
      postCrossTab({ type: "reminder_updated", reminder: res.reminder });
      broadcastDomSync({ action: "update", reminder: res.reminder });
      await refresh();
      return { ok: true, conflict: false, reminder: res.reminder };
    },
    [broadcastDomSync, postCrossTab, refresh],
  );

  const pushPreviewAlert = React.useCallback((rem: CanonicalReminder) => {
    const pres = resolveNotificationPresentation(rem, {
      settings: settingsRef.current,
      systemPrefersReduced: getSystemReducedMotion(),
    });
    const previewId = `preview-${rem.id}-${Date.now()}`;
    setIncomingAlerts((prev) =>
      sortAlerts([
        ...prev.filter((a) => !a.notificationId.startsWith(`preview-${rem.id}`)),
        {
          notificationId: previewId,
          reminder: rem,
          presentation: { ...pres, notification_id: previewId, actionable: true },
          receivedAtMs: Date.now(),
          seq: latestSeqRef.current,
        },
      ]),
    );
    const soundOk = Boolean(settingsRef.current?.sound_enabled) && !readLocalNotificationMute();
    playNotificationCue(pres.sound_cue, soundOk);
  }, []);

  return {
    reminders,
    incomingAlerts,
    settings,
    counts,
    latestSeq,
    status,
    lastError,
    conflictNotice,
    clearConflictNotice: () => setConflictNotice(null),
    dismissAlertLocally: removeIncomingAlert,
    pushPreviewAlert,
    refresh,
    ackReminder,
    dismissReminder,
    snoozeReminder,
    completeReminder,
    cancelReminder,
    updateReminderSafe,
  };
}
