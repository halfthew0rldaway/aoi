import { describe, expect, it } from "vitest";
import {
  NotificationQueue,
  shouldShowNotificationInGameMode,
  type FridayNotificationEvent,
} from "../lib/notificationBus";
import type { DesktopSettings } from "../types";

function makeEvent(overrides: Partial<FridayNotificationEvent>): FridayNotificationEvent {
  return {
    id: overrides.id ?? "ev-1",
    source: overrides.source ?? "system",
    category: overrides.category ?? "system_hud",
    title: overrides.title ?? "Test",
    priority: overrides.priority ?? "normal",
    dedupKey: overrides.dedupKey ?? "key-1",
    timestampMs: overrides.timestampMs ?? 1000,
    durationMs: overrides.durationMs ?? 2500,
    ...overrides,
  };
}

describe("NotificationQueue", () => {
  it("deduplicates repeated events with the same dedupKey within window", () => {
    const q = new NotificationQueue();
    expect(q.enqueue(makeEvent({ dedupKey: "prayer-subuh" }), 1000)).toBe(true);
    expect(q.enqueue(makeEvent({ dedupKey: "prayer-subuh" }), 3000)).toBe(false);
    expect(q.size()).toBe(1);
    // Accepted again after dedup window expires
    expect(q.enqueue(makeEvent({ dedupKey: "prayer-subuh" }), 12000)).toBe(true);
  });

  it("orders higher-priority notifications ahead of lower-priority ones", () => {
    const q = new NotificationQueue();
    q.enqueue(makeEvent({ id: "low", priority: "low", dedupKey: "k1", category: "water_reminder" }), 1000);
    q.enqueue(makeEvent({ id: "high", priority: "high", dedupKey: "k2", category: "prayer_time" }), 1001);
    q.enqueue(makeEvent({ id: "norm", priority: "normal", dedupKey: "k3", category: "water_goal" }), 1002);

    expect(q.next()?.id).toBe("high");
    expect(q.next()?.id).toBe("norm");
    expect(q.next()?.id).toBe("low");
  });

  it("coalesces rapid media track-change notifications to the latest track", () => {
    const q = new NotificationQueue();
    q.enqueue(makeEvent({ id: "t1", category: "media_track", title: "Song A", dedupKey: "media-a" }), 1000);
    q.enqueue(makeEvent({ id: "t2", category: "media_track", title: "Song B", dedupKey: "media-b" }), 1200);
    q.enqueue(makeEvent({ id: "t3", category: "media_track", title: "Song C", dedupKey: "media-c" }), 1400);

    expect(q.size()).toBe(1);
    expect(q.next()?.title).toBe("Song C");
  });

  it("filters notifications cleanly during Game Mode by category and priority", () => {
    const cfg = {
      gameModeNotifyCritical: true,
      gameModeNotifyMessages: true,
      gameModeNotifyReminders: true,
      gameModeNotifyMedia: false,
    } as DesktopSettings;

    expect(shouldShowNotificationInGameMode(makeEvent({ category: "media_track", priority: "low" }), cfg)).toBe(false);
    expect(shouldShowNotificationInGameMode(makeEvent({ category: "prayer_time", priority: "high" }), cfg)).toBe(true);
    expect(shouldShowNotificationInGameMode(makeEvent({ category: "water_reminder", priority: "normal" }), cfg)).toBe(true);
    expect(shouldShowNotificationInGameMode(makeEvent({ source: "aoi", priority: "normal" }), cfg)).toBe(true);
    expect(
      shouldShowNotificationInGameMode(makeEvent({ category: "media_track", priority: "low" }), {
        ...cfg,
        gameModeNotifyMedia: true,
      }),
    ).toBe(true);
  });
});
