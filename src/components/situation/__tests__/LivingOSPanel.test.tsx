import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LivingOSPanel } from "../LivingOSPanel";
import { ReminderUndoSnackbar } from "@/components/reminders/ReminderUndoSnackbar";
import { livingApi } from "@/lib/livingApi";

describe("LivingOSPanel & ReminderUndoSnackbar", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });
  it("renders Adaptive Today, switches to Focus & Receipts tabs using real API data", async () => {
    vi.spyOn(livingApi, "getToday").mockResolvedValue({
      ok: true,
      active_focus: null,
      overdue_reminders: [],
      upcoming_reminders: [{ id: "r1", title: "Lab demo", priority: "high" }],
      momentum_metrics: {
        focus_minutes_week: 90,
        focus_minutes_prev_week: 45,
        focus_delta_min: 45,
        completed_sessions_week: 2,
        reminders_completed_week: 5,
        reminders_completed_prev_week: 3,
        reminder_completion_rate_pct: 83,
        reminders_snoozed_week: 1,
        reminders_rescheduled_week: 0,
        tasks_completed_week: 4,
        overdue_commitments: 0,
        active_commitments: 3,
      },
      observations: [{ tone: "positive", text: "Focus time rose from 45m to 90m this week.", basis: "aoi_focus_sessions" }],
      forecast_5d: [],
      service_health: "healthy",
      suggested_next_action: { kind: "upcoming_reminder", title: "Prepare for: Lab demo", entity_id: "r1" },
    });
    vi.spyOn(livingApi, "getFocus").mockResolvedValue({
      ok: true,
      active: null,
      sessions: [],
      summary: { completed_count: 2, total_minutes: 90, total_hours: 1.5, week_minutes: 90, week_hours: 1.5, by_project_minutes: {}, weekly_trend: [], definition: "completed only" },
    });
    vi.spyOn(livingApi, "getActivityCity").mockResolvedValue({ ok: true, days: [], totals: { total: 5, focus: 2, reminders: 3, tasks: 0 }, note: "verified" });
    vi.spyOn(livingApi, "getTimeline").mockResolvedValue({ ok: true, items: [], count: 0 });
    vi.spyOn(livingApi, "getMomentum").mockResolvedValue({
      ok: true,
      window_days: 7,
      metrics: {
        focus_minutes_week: 90,
        focus_minutes_prev_week: 45,
        focus_delta_min: 45,
        completed_sessions_week: 2,
        reminders_completed_week: 5,
        reminders_completed_prev_week: 3,
        reminder_completion_rate_pct: 83,
        reminders_snoozed_week: 1,
        reminders_rescheduled_week: 0,
        tasks_completed_week: 4,
        overdue_commitments: 0,
        active_commitments: 3,
      },
      definitions: { note: "Descriptive context only." },
      observations: [{ tone: "positive", text: "Focus time rose from 45m to 90m this week.", basis: "aoi_focus_sessions" }],
    });
    vi.spyOn(livingApi, "getConnections").mockResolvedValue({ ok: true, connections: [] });
    vi.spyOn(livingApi, "getWeeklyReceipt").mockResolvedValue({
      ok: true,
      week_key: "2026-W52",
      cached: false,
      generated_at_ms: Date.now(),
      receipt: {
        week_key: "2026-W52",
        generated_at: new Date().toISOString(),
        metrics: {
          focus_minutes_week: 90,
          focus_minutes_prev_week: 45,
          focus_delta_min: 45,
          completed_sessions_week: 2,
          reminders_completed_week: 5,
          reminders_completed_prev_week: 3,
          reminder_completion_rate_pct: 83,
          reminders_snoozed_week: 1,
          reminders_rescheduled_week: 0,
          tasks_completed_week: 4,
          overdue_commitments: 0,
          active_commitments: 3,
        },
        activity_totals_7d: { total: 5 },
        observations: [],
        definitions: { note: "Descriptive context only." },
        tokens: { available: false },
      },
    });

    render(<LivingOSPanel />);
    expect(await screen.findByText(/Prepare for: Lab demo/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /^Momentum$/i }));
    expect(await screen.findByText(/Focus time rose from 45m to 90m/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /^Receipts$/i }));
    expect(await screen.findByText(/Weekly Receipts · 2026-W52/i)).toBeInTheDocument();
  });

  it("triggers Undo callback within the 5-second grace window", async () => {
    const onUndo = vi.fn().mockResolvedValue(undefined);
    const onExpire = vi.fn();
    render(
      <ReminderUndoSnackbar
        item={{
          reminderId: "rem-u1",
          title: "Email advisor",
          action: "done",
          previousState: "due",
          revision: 2,
          expiresAtMs: Date.now() + 5000,
        }}
        onUndo={onUndo}
        onExpire={onExpire}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: /^Undo$/i }));
    await waitFor(() => expect(onUndo).toHaveBeenCalledTimes(1));
  });
});
