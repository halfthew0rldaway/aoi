import { beforeEach, describe, expect, it } from "vitest";
import {
  buildNotificationActivityBuckets,
  resolveNotificationUrgency,
} from "../components/GlanceAlertsView";
import {
  notificationHistory,
  type FridayNotificationEvent,
  type StoredNotification,
} from "../lib/notificationBus";

function makeNotif(overrides: Partial<StoredNotification> = {}): StoredNotification {
  return {
    id: `n-${Math.random().toString(36).slice(2, 8)}`,
    source: "system",
    category: "network_incident",
    title: "Network Packet Loss",
    body: "4.5% packet loss over the recent window",
    priority: "high",
    severity: "high",
    urgency: "important",
    dedupKey: `dedup-${Math.random().toString(36).slice(2, 8)}`,
    timestampMs: Date.now(),
    durationMs: 5000,
    read: false,
    ...overrides,
  };
}

describe("Notifications Notch activity buckets & urgency", () => {
  it("produces 12 chronological buckets with zero fabricated activity on empty hours", () => {
    const nowMs = Date.UTC(2026, 11, 25, 14, 30, 0); // 21:30 WIB
    const emptyBuckets = buildNotificationActivityBuckets([], nowMs);
    expect(emptyBuckets).toHaveLength(12);
    expect(emptyBuckets.every((b) => b.count === 0 && b.unreadCount === 0)).toBe(true);
    expect(emptyBuckets[11].isCurrentHour).toBe(true);
    expect(emptyBuckets[0].isCurrentHour).toBe(false);
  });

  it("places notifications into exact chronological buckets and tracks highest urgency", () => {
    const nowMs = Date.UTC(2026, 11, 25, 14, 30, 0);
    const twoHoursAgo = nowMs - 2 * 3600 * 1000;
    const items: StoredNotification[] = [
      makeNotif({
        id: "a1",
        timestampMs: nowMs - 10 * 60 * 1000,
        urgency: "critical",
        severity: "critical",
        title: "Local Gateway Unreachable",
        read: false,
      }),
      makeNotif({
        id: "a2",
        timestampMs: nowMs - 5 * 60 * 1000,
        urgency: "resolved",
        category: "network_recovered",
        title: "Network Connectivity Restored",
        read: true,
      }),
      makeNotif({
        id: "a3",
        timestampMs: twoHoursAgo,
        urgency: "important",
        title: "Elevated Network Latency",
        read: false,
      }),
    ];

    const buckets = buildNotificationActivityBuckets(items, nowMs);
    // Current hour bucket (index 11) has 2 events, 1 unread, highest urgency critical
    expect(buckets[11].count).toBe(2);
    expect(buckets[11].unreadCount).toBe(1);
    expect(buckets[11].urgency).toBe("critical");

    // 2 hours ago bucket (index 9) has 1 event, 1 unread, urgency important
    expect(buckets[9].count).toBe(1);
    expect(buckets[9].unreadCount).toBe(1);
    expect(buckets[9].urgency).toBe("important");

    // All other 10 hours strictly have count === 0
    const nonEmpty = buckets.filter((b) => b.count > 0);
    expect(nonEmpty).toHaveLength(2);
  });

  it("resolves semantic urgency accurately across categories and read state", () => {
    expect(
      resolveNotificationUrgency(
        makeNotif({ urgency: undefined, category: "network_recovered", severity: "informational", read: true }),
      ),
    ).toBe("resolved");
    expect(
      resolveNotificationUrgency(
        makeNotif({ urgency: undefined, category: "network_incident", severity: "critical", read: false }),
      ),
    ).toBe("critical");
    expect(
      resolveNotificationUrgency(
        makeNotif({ urgency: undefined, category: "media_track", severity: "normal", priority: "normal", read: false }),
      ),
    ).toBe("unread");
    expect(
      resolveNotificationUrgency(
        makeNotif({ urgency: undefined, category: "media_track", severity: "normal", priority: "normal", read: true }),
      ),
    ).toBe("normal");
  });
});

describe("NotificationHistoryStore incident deduplication & read/dismiss semantics", () => {
  beforeEach(() => {
    notificationHistory.clearAll();
  });

  it("deduplicates incident escalations in place without creating duplicate alerts", () => {
    const base: FridayNotificationEvent = {
      id: "ev-1",
      source: "system",
      category: "network_incident",
      title: "Elevated Network Latency",
      body: "Average RTT is 145 ms.",
      priority: "high",
      severity: "high",
      urgency: "important",
      incidentId: "inc-101",
      dedupKey: "net-inc-inc-101",
      timestampMs: 1_700_000_000_000,
      durationMs: 5000,
      targetTab: "device",
    };

    notificationHistory.record(base);
    expect(notificationHistory.list()).toHaveLength(1);

    // Same incident escalates to critical -> updates single entry in place
    notificationHistory.record({
      ...base,
      id: "ev-2",
      title: "Internet Connectivity Unavailable",
      severity: "critical",
      urgency: "critical",
      timestampMs: 1_700_000_020_000,
    });

    const list = notificationHistory.list();
    expect(list).toHaveLength(1);
    expect(list[0].id).toBe("ev-2");
    expect(list[0].urgency).toBe("critical");
    expect(list[0].incidentId).toBe("inc-101");
  });

  it("markAllRead marks every entry read without deleting notifications, and dismiss removes only selected entry", () => {
    notificationHistory.record(makeNotif({ id: "x1", dedupKey: "k1", title: "One" }));
    notificationHistory.record(makeNotif({ id: "x2", dedupKey: "k2", title: "Two" }));
    expect(notificationHistory.list().filter((n) => !n.read)).toHaveLength(2);

    notificationHistory.markAllRead();
    expect(notificationHistory.list()).toHaveLength(2);
    expect(notificationHistory.list().every((n) => n.read)).toBe(true);

    notificationHistory.dismiss("x1");
    expect(notificationHistory.list().map((n) => n.id)).toEqual(["x2"]);
  });
});
