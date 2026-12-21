import { describe, expect, it } from "vitest";
import {
  NotificationQueue,
  shouldPreemptActiveNotification,
  type FridayNotificationEvent,
} from "../lib/notificationBus";
import {
  DESKTOP_SEVERITY_PROFILES,
  normalizeSeverity,
  resolveNotchMotionClass,
} from "../lib/notificationContract";

function makeEv(overrides: Partial<FridayNotificationEvent> = {}): FridayNotificationEvent {
  return {
    id: `ev-${Math.random().toString(36).slice(2, 6)}`,
    source: "todo",
    category: "todo_deadline",
    title: "Reminder",
    priority: "normal",
    severity: "normal",
    dedupKey: `dk-${Math.random().toString(36).slice(2, 6)}`,
    timestampMs: Date.now(),
    durationMs: 8000,
    reminderId: "rem-1",
    revision: 1,
    ...overrides,
  };
}

describe("Friday Desktop unified notification experience", () => {
  it("keeps 6-tier severity, finite shake counts, and reduced-motion safety", () => {
    expect(normalizeSeverity("critical")).toBe("critical");
    expect(normalizeSeverity("urgent")).toBe("urgent");
    expect(DESKTOP_SEVERITY_PROFILES.critical.shakeRepeats).toBe(3);
    expect(DESKTOP_SEVERITY_PROFILES.urgent.shakeRepeats).toBe(2);
    expect(DESKTOP_SEVERITY_PROFILES.high.shakeRepeats).toBe(1);
    expect(DESKTOP_SEVERITY_PROFILES.normal.shakeRepeats).toBe(0);

    expect(resolveNotchMotionClass("shake_strong", { reducedMotion: true })).toBe(
      "fd-notif-motion-fade",
    );
    expect(resolveNotchMotionClass("shake_strong", { shakeEnabled: false })).toBe(
      "fd-notif-motion-pulse",
    );
    expect(resolveNotchMotionClass("shake_medium")).toBe("fd-notif-motion-shake-medium");
  });

  it("preempts lower-severity alerts with urgent/critical and updates queued reminders on reschedule", () => {
    const normal = makeEv({ id: "n1", reminderId: "rem-n", severity: "normal", dedupKey: "d-n" });
    const critical = makeEv({
      id: "c1",
      reminderId: "rem-c",
      severity: "critical",
      priority: "high",
      dedupKey: "d-c",
    });

    expect(shouldPreemptActiveNotification(normal, critical)).toBe(true);
    expect(shouldPreemptActiveNotification(critical, normal)).toBe(false);

    const q = new NotificationQueue();
    q.enqueue(normal);
    q.enqueue(critical);
    expect(q.peek()?.id).toBe("c1");

    const updated = q.updateByReminderId("rem-n", { title: "Rescheduled meeting", revision: 2 });
    expect(updated).toBe(true);
    q.removeByReminderId("rem-c");
    expect(q.next()?.title).toBe("Rescheduled meeting");
  });
});
