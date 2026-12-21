import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { IncomingNotificationOverlay } from "../IncomingNotificationOverlay";
import type { IncomingNotificationAlert } from "@/hooks/useReminderSync";
import {
  getNotificationMotionClass,
  resolveNotificationPresentation,
} from "@/lib/notificationContract";
import type { CanonicalReminder } from "@/types/nexus";

function makeReminder(overrides: Partial<CanonicalReminder> = {}): CanonicalReminder {
  const now = Date.now();
  return {
    id: "rem-test-1",
    task_id: null,
    event_id: null,
    scheduled_at_ms: now - 120_000,
    scheduled_at_iso: new Date(now).toISOString(),
    timezone: "Asia/Jakarta",
    offset_minutes: 0,
    status: "notified",
    muted: false,
    snoozed_until_ms: null,
    delivery_status: "delivered",
    created_at_ms: now,
    updated_at_ms: now,
    title: "Wake up for seminar",
    description: "Bring printed draft",
    owner_user_id: "owner",
    thread_id: null,
    source_interface: "web",
    entity_type: null,
    entity_id: null,
    reminder_type: "wake_up",
    category: "academic",
    priority: "critical",
    lifecycle_state: "escalating",
    rrule: null,
    recurrence_id: null,
    recurrence_paused: false,
    exceptions: [],
    channels: ["telegram", "desktop", "web"],
    escalation_policy: [],
    allow_phone_call: false,
    ack_required: true,
    acknowledged_at_ms: null,
    acknowledged_via: null,
    completed_at_ms: null,
    cancelled_at_ms: null,
    snooze_count: 0,
    revision: 2,
    idempotency_key: null,
    last_synced_at_ms: now,
    metadata: {},
    ...overrides,
  };
}

describe("IncomingNotificationOverlay & canonical contract", () => {
  it("maps 6-tier severity, finite shake repeats, and reduced-motion override", () => {
    const crit = makeReminder();
    const pCrit = resolveNotificationPresentation(crit, {
      settings: { notification_animation_enabled: true, notch_shake_enabled: true, sound_enabled: false },
    });
    expect(pCrit.severity).toBe("critical");
    expect(pCrit.motion_profile).toBe("shake_strong");
    expect(pCrit.shake_repeats).toBe(3);
    expect(pCrit.sound_cue).toBe("none");
    expect(getNotificationMotionClass(pCrit)).toBe("aoi-notif-shake-strong");

    const pReduced = resolveNotificationPresentation(crit, {
      settings: { reduced_motion_override: "always" },
    });
    expect(pReduced.motion_profile).toBe("fade");
    expect(pReduced.shake_repeats).toBe(0);
    expect(getNotificationMotionClass(pReduced)).toBe("aoi-notif-fade");

    const pInfo = resolveNotificationPresentation(
      makeReminder({ priority: "low", reminder_type: "one_time", lifecycle_state: "draft" }),
    );
    expect(pInfo.severity).toBe("informational");
    expect(pInfo.shake_repeats).toBe(0);
  });

  it("renders urgent alert with Done, Ack, Snooze presets, Dismiss, Details, and +N overflow", async () => {
    const alerts: IncomingNotificationAlert[] = [0, 1, 2, 3].map((idx) => {
      const rem = makeReminder({ id: `rem-${idx}`, title: `Alert ${idx}` });
      return {
        notificationId: `notif-rem-${idx}-r2`,
        reminder: rem,
        presentation: resolveNotificationPresentation(rem),
        receivedAtMs: Date.now() - idx * 1000,
        seq: idx + 1,
      };
    });

    const onDone = vi.fn().mockResolvedValue(undefined);
    const onAck = vi.fn().mockResolvedValue(undefined);
    const onSnooze = vi.fn().mockResolvedValue(undefined);
    const onDismiss = vi.fn().mockResolvedValue(undefined);
    const onDismissLocal = vi.fn();
    const onOpenDetails = vi.fn();

    render(
      <IncomingNotificationOverlay
        alerts={alerts}
        onDone={onDone}
        onAck={onAck}
        onSnooze={onSnooze}
        onDismiss={onDismiss}
        onDismissLocal={onDismissLocal}
        onOpenDetails={onOpenDetails}
      />,
    );

    expect(screen.getByText("Alert 0")).toBeInTheDocument();
    expect(screen.getByText("+1 more active reminder")).toBeInTheDocument();

    fireEvent.click(screen.getAllByRole("button", { name: /^Done$/i })[0]);
    await waitFor(() => expect(onDone).toHaveBeenCalledWith("rem-0"));

    fireEvent.click(screen.getAllByRole("button", { name: /^Ack$/i })[0]);
    await waitFor(() => expect(onAck).toHaveBeenCalledWith("rem-0"));

    fireEvent.click(screen.getAllByRole("button", { name: /^Snooze$/i })[0]);
    fireEvent.click(screen.getByRole("button", { name: "+30m" }));
    await waitFor(() => expect(onSnooze).toHaveBeenCalledWith("rem-0", 30));

    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(onDismiss).toHaveBeenCalledWith("rem-0"));
  });
});
