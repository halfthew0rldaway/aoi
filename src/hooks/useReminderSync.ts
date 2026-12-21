import * as React from "react";

import { ApiAuthError, nexusApi } from "@/lib/api";
import type {
  CanonicalReminder,
  ReminderSyncEvent,
  ReminderViewFilter,
} from "@/types/nexus";

export type ReminderSyncStatus = "idle" | "connecting" | "live" | "reconnecting" | "offline";

export const REMINDER_SYNC_DOM_EVENT = "aoi-reminders-synced";

const IS_JSDOM =
  typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent);

export interface UseReminderSyncOptions {
  enabled?: boolean;
  onExternalChange?: (event: ReminderSyncEvent) => void;
  onAuthRequired?: () => void;
}

export interface ReminderSyncController {
  reminders: CanonicalReminder[];
  counts: Record<ReminderViewFilter, number> & { active?: number; attention?: number };
  latestSeq: number;
  status: ReminderSyncStatus;
  lastError: string | null;
  conflictNotice: string | null;
  clearConflictNotice: () => void;
  refresh: () => Promise<void>;
  ackReminder: (id: string) => Promise<void>;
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

/**
 * Single app-wide canonical reminder synchronization hook.
 *
 * Maintains a resilient SSE connection to `GET /api/reminders/stream` with
 * `Last-Event-ID` cursor replay, visibility/online catch-up, conflict-safe
 * optimistic updates (409 reconciliation), and cross-surface DOM notification
 * (`aoi-reminders-synced`) so Web App, Calendar, PocketDock, and Personal OS stay aligned.
 */
export function useReminderSync({
  enabled = true,
  onExternalChange,
  onAuthRequired,
}: UseReminderSyncOptions = {}): ReminderSyncController {
  const [reminders, setReminders] = React.useState<CanonicalReminder[]>([]);
  const [counts, setCounts] = React.useState<Record<ReminderViewFilter, number> & { active?: number; attention?: number }>(EMPTY_COUNTS);
  const [latestSeq, setLatestSeq] = React.useState<number>(0);
  const [status, setStatus] = React.useState<ReminderSyncStatus>("idle");
  const [lastError, setLastError] = React.useState<string | null>(null);
  const [conflictNotice, setConflictNotice] = React.useState<string | null>(null);

  const latestSeqRef = React.useRef<number>(0);
  const remindersRef = React.useRef<CanonicalReminder[]>([]);
  remindersRef.current = reminders;
  const onExternalChangeRef = React.useRef(onExternalChange);
  onExternalChangeRef.current = onExternalChange;
  const onAuthRequiredRef = React.useRef(onAuthRequired);
  onAuthRequiredRef.current = onAuthRequired;
  const seenBrowserNotifIdsRef = React.useRef<Set<string>>(new Set());
  const refreshGenRef = React.useRef<number>(0);
  const refreshAbortRef = React.useRef<AbortController | null>(null);
  const debouncedRefreshTimerRef = React.useRef<number | null>(null);
  const replayCutoffSeqRef = React.useRef<number>(0);

  const broadcastDomSync = React.useCallback((detail: Record<string, unknown>) => {
    if (typeof window !== "undefined") {
      window.dispatchEvent(new CustomEvent(REMINDER_SYNC_DOM_EVENT, { detail }));
    }
  }, []);

  const refresh = React.useCallback(async () => {
    const gen = ++refreshGenRef.current;
    refreshAbortRef.current?.abort();
    const ctrl = new AbortController();
    refreshAbortRef.current = ctrl;
    try {
      // Fetch active reminders so >200 historical items never push due/overdue reminders out of view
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
        // Never jump latestSeqRef past events that are about to be replayed!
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

      const rem = ev.payload?.reminder as CanonicalReminder | undefined;
      if (rem && typeof rem.id === "string") {
        setReminders((prev) => mergeReminderSnapshot(prev, rem));
        // Fire Web OS Notification only for LIVE delivery/escalation events (never historical replays)
        if (
          !isHistoricalReplay &&
          (ev.event_type === "delivery_updated" || ev.event_type === "escalation_step") &&
          (rem.lifecycle_state === "notified" || rem.lifecycle_state === "escalating") &&
          typeof window !== "undefined" &&
          "Notification" in window &&
          Notification.permission === "granted"
        ) {
          const notifKey = `${rem.id}:${ev.seq}`;
          if (!seenBrowserNotifIdsRef.current.has(notifKey)) {
            seenBrowserNotifIdsRef.current.add(notifKey);
            try {
              new Notification(`Friday Reminder · ${rem.title}`, {
                body: rem.description || rem.scheduled_at_iso || "Requires your attention",
                tag: `aoi-rem-${rem.id}`,
              });
            } catch {
              // ignore browser notification failures
            }
          }
        }
      }

      // Debounced lightweight refresh & DOM sync broadcast so replay bursts don't thrash Calendar
      scheduleDebouncedRefresh();
      onExternalChangeRef.current?.(ev);
      if (!isHistoricalReplay) {
        broadcastDomSync({ event: ev });
      }
    },
    [broadcastDomSync, scheduleDebouncedRefresh],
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
        if (!cancelled) {
          setStatus("reconnecting");
        }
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
      if (!streamActive) {
        void connect();
      } else {
        void refresh();
      }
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
      if (reconnectTimer !== null) {
        window.clearTimeout(reconnectTimer);
      }
      if (debouncedRefreshTimerRef.current !== null) {
        window.clearTimeout(debouncedRefreshTimerRef.current);
      }
      window.removeEventListener("online", handleReconnectSignal);
      window.removeEventListener("offline", handleOffline);
      document.removeEventListener("visibilitychange", handleReconnectSignal);
    };
  }, [enabled, refresh, applySyncEvent]);

  const ackReminder = React.useCallback(
    async (id: string) => {
      const res = await nexusApi.ackReminder(id, "web");
      setReminders((prev) => mergeReminderSnapshot(prev, res.reminder));
      broadcastDomSync({ action: "ack", reminder: res.reminder });
      await refresh();
    },
    [broadcastDomSync, refresh],
  );

  const snoozeReminder = React.useCallback(
    async (id: string, minutes?: number) => {
      const res = await nexusApi.snoozeReminder(id, { minutes, source_interface: "web" });
      setReminders((prev) => mergeReminderSnapshot(prev, res.reminder));
      broadcastDomSync({ action: "snooze", reminder: res.reminder });
      await refresh();
    },
    [broadcastDomSync, refresh],
  );

  const completeReminder = React.useCallback(
    async (id: string, syncTask = true) => {
      const res = await nexusApi.completeReminder(id, { sync_task: syncTask, source_interface: "web" });
      setReminders((prev) => mergeReminderSnapshot(prev, res.reminder));
      broadcastDomSync({ action: "complete", reminder: res.reminder });
      await refresh();
    },
    [broadcastDomSync, refresh],
  );

  const cancelReminder = React.useCallback(
    async (id: string, scope: "series" | "future" | "single" = "series") => {
      const res = await nexusApi.cancelReminder(id, { scope, source_interface: "web" });
      setReminders((prev) => mergeReminderSnapshot(prev, res.reminder));
      broadcastDomSync({ action: "cancel", reminder: res.reminder });
      await refresh();
    },
    [broadcastDomSync, refresh],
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
        // Reconcile canonical server state immediately instead of overwriting it
        setReminders((prev) => mergeReminderSnapshot(prev, res.current));
        setConflictNotice(
          `Updated from another device (${res.current.source_interface}) — reloaded latest revision #${res.current.revision}.`,
        );
        broadcastDomSync({ action: "conflict_reconciled", reminder: res.current });
        return { ok: false, conflict: true, reminder: res.current };
      }
      setReminders((prev) => mergeReminderSnapshot(prev, res.reminder));
      setConflictNotice(null);
      broadcastDomSync({ action: "update", reminder: res.reminder });
      await refresh();
      return { ok: true, conflict: false, reminder: res.reminder };
    },
    [broadcastDomSync, refresh],
  );

  return {
    reminders,
    counts,
    latestSeq,
    status,
    lastError,
    conflictNotice,
    clearConflictNotice: () => setConflictNotice(null),
    refresh,
    ackReminder,
    snoozeReminder,
    completeReminder,
    cancelReminder,
    updateReminderSafe,
  };
}
