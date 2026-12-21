import type { DesktopSettings, MiniAppId } from "../types";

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

export type NotificationSource = "water" | "prayer" | "todo" | "media" | "aoi" | "system";

export type NotificationCategory =
  | "water_goal"
  | "water_reminder"
  | "prayer_time"
  | "prayer_upcoming"
  | "todo_done"
  | "todo_deadline"
  | "media_track"
  | "system_hud";

export type NotificationPriority = "high" | "normal" | "low";

export interface FridayNotificationEvent {
  id: string;
  source: NotificationSource;
  category: NotificationCategory;
  title: string;
  body?: string;
  artworkDataUrl?: string | null;
  priority: NotificationPriority;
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
      const pDiff = PRIORITY_RANK[b.priority] - PRIORITY_RANK[a.priority];
      return pDiff !== 0 ? pDiff : a.timestampMs - b.timestampMs;
    });

    if (this.queue.length > 6) {
      this.queue.length = 6;
    }
    return true;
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
    this.items = [
      { ...ev, read: false },
      ...this.items.filter(
        (x) =>
          x.dedupKey !== ev.dedupKey &&
          (!ev.reminderId || x.reminderId !== ev.reminderId),
      ),
    ].slice(0, 30);
    this.notify();
  }

  list(): StoredNotification[] {
    return this.items;
  }

  markRead(id: string): void {
    this.items = this.items.map((x) => (x.id === id ? { ...x, read: true } : x));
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
