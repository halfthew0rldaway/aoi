import type { DesktopSettings, MiniAppId } from "../types";
import {
  CANONICAL_SEVERITY_RANK,
  type CanonicalMotionProfile,
  type CanonicalSeverity,
} from "./notificationContract";

export function shouldShowNotificationInGameMode(
  ev: Pick<FridayNotificationEvent, "category" | "priority" | "source">,
  settings: DesktopSettings,
): boolean {
  if (ev.priority === "high") {
    return settings.gameModeNotifyCritical !== false;
  }
  if (ev.category === "media_track") {
    return Boolean(settings.gameModeNotifyMedia);
  }
  if (ev.category === "water_reminder" || ev.category === "water_goal" || ev.category === "prayer_time" || ev.category === "prayer_upcoming" || ev.category === "todo_deadline" || ev.category === "todo_done") {
    return settings.gameModeNotifyReminders !== false;
  }
  if (ev.source === "aoi") {
    return settings.gameModeNotifyMessages !== false;
  }
  return settings.gameModeNotifyCritical !== false;
}

/**
 * In-Notch Focus Mode notification suppression.
 * Strictly internal to Friday Notch — never mutates Windows Focus Assist / DND settings.
 */
export function shouldShowNotificationInFocusMode(
  ev: Pick<FridayNotificationEvent, "category" | "priority" | "source" | "severity" | "isOverdue">,
  settings: DesktopSettings,
): boolean {
  if (settings.focusModeSuppressLowNotifications === false) return true;
  if (ev.priority === "high" || ev.isOverdue) return true;
  if (ev.severity && CANONICAL_SEVERITY_RANK[ev.severity] >= 3) return true;
  if (ev.category === "prayer_time" || ev.category === "prayer_upcoming" || ev.category === "todo_deadline") {
    return true;
  }
  // Quietly suppress low-priority media, system HUD chatter, and casual reminders during deep focus
  if (ev.category === "media_track" || ev.category === "water_reminder" || ev.category === "system_hud") {
    return false;
  }
  return ev.priority !== "low";
}

export type NotificationSource = "water" | "prayer" | "todo" | "media" | "aoi" | "system";

export type NotificationCategory =
  | "water_goal"
  | "water_reminder"
  | "prayer_time"
  | "prayer_upcoming"
  | "todo_done"
  | "todo_deadline"
  | "media_track"
  | "network_incident"
  | "network_recovered"
  | "system_resource"
  | "system_hud";

export type NotificationUrgency = "normal" | "unread" | "important" | "critical" | "resolved";

export type NotificationPriority = "high" | "normal" | "low";

export interface FridayNotificationEvent {
  id: string;
  notificationId?: string;
  source: NotificationSource;
  category: NotificationCategory;
  title: string;
  body?: string;
  sourceApp?: string;
  artworkDataUrl?: string | null;
  priority: NotificationPriority;
  urgency?: NotificationUrgency;
  severity?: CanonicalSeverity;
  incidentId?: string;
  outlineHex?: string;
  motionProfile?: CanonicalMotionProfile;
  shakeRepeats?: number;
  dueLabel?: string;
  isOverdue?: boolean;
  overdueMinutes?: number;
  actionable?: boolean;
  availableActions?: string[];
  dedupKey: string;
  timestampMs: number;
  durationMs: number;
  targetTab?: MiniAppId;
  reminderId?: string;
  taskId?: string;
  revision?: number;
}

const PRIORITY_RANK: Record<NotificationPriority, number> = {
  high: 3,
  normal: 2,
  low: 1,
};

function eventRank(ev: FridayNotificationEvent): number {
  if (ev.severity) return CANONICAL_SEVERITY_RANK[ev.severity] + 10;
  return PRIORITY_RANK[ev.priority];
}

export function shouldPreemptActiveNotification(
  active: FridayNotificationEvent | null,
  incoming: FridayNotificationEvent,
): boolean {
  if (!active) return true;
  if (incoming.reminderId && active.reminderId === incoming.reminderId) return true;
  const activeSev = active.severity ? CANONICAL_SEVERITY_RANK[active.severity] : PRIORITY_RANK[active.priority];
  const incomingSev = incoming.severity ? CANONICAL_SEVERITY_RANK[incoming.severity] : PRIORITY_RANK[incoming.priority];
  // Urgent/critical always preempts lower-severity or media notifications cleanly
  return incomingSev >= 4 && incomingSev > activeSev;
}

export class NotificationQueue {
  private queue: FridayNotificationEvent[] = [];
  private recentDedup = new Map<string, number>();

  /**
   * Enqueue a notification with deduplication & same-category coalescing (e.g. rapid track skips).
   * Returns `true` if accepted, `false` if suppressed as duplicate.
   */
  enqueue(
    event: FridayNotificationEvent,
    nowMs = Date.now(),
    dedupWindowMs = 8000,
  ): boolean {
    // Prune expired dedup keys
    for (const [k, ts] of this.recentDedup.entries()) {
      if (nowMs - ts > dedupWindowMs) {
        this.recentDedup.delete(k);
      }
    }

    const prevTs = this.recentDedup.get(event.dedupKey);
    if (prevTs !== undefined && nowMs - prevTs < dedupWindowMs) {
      return false;
    }
    this.recentDedup.set(event.dedupKey, nowMs);

    // Coalesce rapid updates of the same category (e.g. skipping songs rapidly)
    if (event.category === "media_track" || event.category === "system_hud") {
      this.queue = this.queue.filter((item) => item.category !== event.category);
    }

    this.queue.push(event);
    this.queue.sort((a, b) => {
      const pDiff = eventRank(b) - eventRank(a);
      return pDiff !== 0 ? pDiff : a.timestampMs - b.timestampMs;
    });

    if (this.queue.length > 8) {
      this.queue.length = 8;
    }
    return true;
  }

  requeueFront(event: FridayNotificationEvent): void {
    this.queue = [event, ...this.queue.filter((x) => x.id !== event.id)].slice(0, 8);
  }

  updateByReminderId(
    reminderId: string,
    patch: Partial<FridayNotificationEvent>,
  ): boolean {
    let updated = false;
    this.queue = this.queue.map((item) => {
      if (item.reminderId !== reminderId) return item;
      updated = true;
      return { ...item, ...patch };
    });
    return updated;
  }

  next(): FridayNotificationEvent | null {
    return this.queue.shift() ?? null;
  }

  peek(): FridayNotificationEvent | null {
    return this.queue[0] ?? null;
  }

  size(): number {
    return this.queue.length;
  }

  removeByReminderId(reminderId: string): void {
    this.queue = this.queue.filter((item) => item.reminderId !== reminderId);
  }

  clear(): void {
    this.queue = [];
    this.recentDedup.clear();
  }
}

export interface StoredNotification extends FridayNotificationEvent {
  read: boolean;
}

class NotificationHistoryStore {
  private items: StoredNotification[] = [];
  private listeners = new Set<() => void>();

  record(ev: FridayNotificationEvent): void {
    // Deduplicate/update in place for same dedupKey or reminderId (prevents incident alert spam)
    this.items = [
      { ...ev, read: false },
      ...this.items.filter(
        (x) =>
          x.dedupKey !== ev.dedupKey &&
          (!ev.reminderId || x.reminderId !== ev.reminderId),
      ),
    ].slice(0, 40);
    this.notify();
  }

  list(): StoredNotification[] {
    return this.items;
  }

  markRead(id: string): void {
    let changed = false;
    this.items = this.items.map((x) => {
      if (x.id === id && !x.read) {
        changed = true;
        return { ...x, read: true };
      }
      return x;
    });
    if (changed) this.notify();
  }

  markAllRead(): void {
    if (!this.items.some((x) => !x.read)) return;
    this.items = this.items.map((x) => (x.read ? x : { ...x, read: true }));
    this.notify();
  }

  dismiss(id: string): void {
    this.items = this.items.filter((x) => x.id !== id);
    this.notify();
  }

  dismissByReminderId(reminderId: string): void {
    const before = this.items.length;
    this.items = this.items.filter((x) => x.reminderId !== reminderId);
    if (this.items.length !== before) {
      this.notify();
    }
  }

  clearAll(): void {
    this.items = [];
    this.notify();
  }

  subscribe(fn: () => void): () => void {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  private notify(): void {
    for (const fn of this.listeners) fn();
  }
}

export const notificationHistory = new NotificationHistoryStore();

export function dispatchFridayNotification(
  partial: Omit<FridayNotificationEvent, "id" | "timestampMs" | "durationMs"> & {
    durationMs?: number;
  },
): void {
  const ev: FridayNotificationEvent = {
    ...partial,
    id: `fn-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
    timestampMs: Date.now(),
    durationMs: partial.durationMs ?? (partial.category === "media_track" ? 3200 : 2800),
  };
  notificationHistory.record(ev);
  window.dispatchEvent(new CustomEvent<FridayNotificationEvent>("friday-typed-notify", { detail: ev }));
}
