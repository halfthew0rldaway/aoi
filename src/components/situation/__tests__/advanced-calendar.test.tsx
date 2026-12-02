import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  ApiAuthError: class ApiAuthError extends Error {},
  fetchCalendarEvents: vi.fn(),
  fetchGoogleAccounts: vi.fn(),
  fetchGoogleCalendars: vi.fn(),
  saveGoogleCalendarSelection: vi.fn(),
  syncGoogleCalendars: vi.fn(),
  startGoogleOAuth: vi.fn(),
  pushPocketDockTasks: vi.fn(),
  createCalendarEvent: vi.fn(),
  updateCalendarEvent: vi.fn(),
  deleteCalendarEvent: vi.fn(),
  createCalendarFeedToken: vi.fn(),
  revokeCalendarFeedToken: vi.fn(),
}));

vi.mock("@/lib/api", () => ({
  ApiAuthError: mocks.ApiAuthError,
  nexusApi: mocks,
}));

import { AdvancedCalendarView } from "../AdvancedCalendarView";
import type { PocketDockTask, UnifiedCalendarSnapshot } from "@/types/nexus";

const task: PocketDockTask = {
  id: "task-1",
  title: "Review the research outline",
  notes: "Keep this in PocketDock",
  statusName: "TODO",
  priorityWeight: 2,
  dueAt: null,
  serializedTags: "[]",
  sourcePocketItemId: "remote-1",
  createdAt: 1,
  updatedAt: 1,
  completedAt: null,
};

function calendarSnapshot(): UnifiedCalendarSnapshot {
  return {
    ok: true,
    events: [],
    tasks: [task],
    task_source: "pocketdock",
    system_schedules: [],
    campus_events: [],
    google_events: [],
    google_status: { available: false, accounts: [] },
  };
}

function mockCalendarApi() {
  mocks.fetchCalendarEvents.mockResolvedValue(calendarSnapshot());
  mocks.fetchGoogleAccounts.mockResolvedValue({
    ok: true,
    oauth: { configured: false, has_client_id: false, has_client_secret: false, redirect_uri: "", setup_steps: [] },
    accounts: [],
  });
  mocks.fetchGoogleCalendars.mockResolvedValue({ ok: true, calendars: [] });
  mocks.saveGoogleCalendarSelection.mockResolvedValue({ ok: true });
  mocks.syncGoogleCalendars.mockResolvedValue({ ok: true, synced: 0 });
  mocks.startGoogleOAuth.mockResolvedValue({ ok: false });
  mocks.pushPocketDockTasks.mockImplementation(async (items: PocketDockTask[]) => ({ ok: true, tasks: items }));
  mocks.createCalendarEvent.mockResolvedValue({ ok: true, event: { id: "new-event" } });
  mocks.updateCalendarEvent.mockResolvedValue({ ok: true, event: { id: "event-1" } });
  mocks.deleteCalendarEvent.mockResolvedValue({ ok: true, deleted: true });
  mocks.createCalendarFeedToken.mockResolvedValue({ ok: true, token: "private-feed-token" });
  mocks.revokeCalendarFeedToken.mockResolvedValue({ ok: true, revoked: true });
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("AdvancedCalendarView", () => {
  it("creates recurring AOI events with reminders", async () => {
    mockCalendarApi();
    const user = userEvent.setup();
    render(<AdvancedCalendarView onAuthRequired={vi.fn()} />);

    await screen.findByText("Tasks to place");
    await user.click(screen.getByRole("button", { name: "Create calendar event" }));
    await user.type(screen.getByLabelText("Title"), "Weekly research review");
    await user.selectOptions(screen.getByLabelText("Repeat"), "FREQ=WEEKLY");
    await user.selectOptions(screen.getByLabelText("Reminder"), "15");
    await user.click(screen.getByRole("button", { name: "Save event" }));

    await waitFor(() => expect(mocks.createCalendarEvent).toHaveBeenCalledOnce());
    expect(mocks.createCalendarEvent).toHaveBeenCalledWith(expect.objectContaining({
      title: "Weekly research review",
      recurrence_rule: "FREQ=WEEKLY",
      reminder_minutes: 15,
      timezone: "Asia/Jakarta",
    }));
  }, 15_000);

  it("writes a scheduled time block and deadline to the original PocketDock task", async () => {
    mockCalendarApi();
    const user = userEvent.setup();
    render(<AdvancedCalendarView onAuthRequired={vi.fn()} />);

    await screen.findByText("Review the research outline");
    await user.click(screen.getByRole("button", { name: "Schedule" }));
    await user.clear(screen.getByLabelText("Starts"));
    await user.type(screen.getByLabelText("Starts"), "2026-12-03T10:30");
    await user.click(screen.getByRole("button", { name: "Save event" }));

    await waitFor(() => expect(mocks.createCalendarEvent).toHaveBeenCalledOnce());
    expect(mocks.pushPocketDockTasks).toHaveBeenCalledWith([
      expect.objectContaining({ id: "task-1", dueAt: expect.any(Number) }),
    ]);
    expect(mocks.createCalendarEvent).toHaveBeenCalledWith(expect.objectContaining({
      task_id: "task-1",
      title: task.title,
    }));
  });

  it("requires confirmation before deleting an AOI event", async () => {
    mockCalendarApi();
    const nextHour = new Date(Date.now() + 60 * 60 * 1000);
    const start = nextHour.toISOString();
    const end = new Date(nextHour.getTime() + 60 * 60 * 1000).toISOString();
    mocks.fetchCalendarEvents.mockResolvedValue({
      ...calendarSnapshot(),
      events: [{ id: "event-1", title: "Review session", start_iso: start, end_iso: end, notes: "", revision: 1 }],
    });
    const user = userEvent.setup();
    render(<AdvancedCalendarView onAuthRequired={vi.fn()} />);

    await user.click(await screen.findByRole("button", { name: /Review session, aoi calendar/i }));
    await user.click(screen.getByRole("button", { name: "Delete" }));
    expect(mocks.deleteCalendarEvent).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Confirm delete" }));

    await waitFor(() => expect(mocks.deleteCalendarEvent).toHaveBeenCalledWith("event-1", { expected_revision: 1 }));
  });

  it("opens the Google calendar panel as a read-only integration", async () => {
    mockCalendarApi();
    mocks.fetchGoogleAccounts.mockResolvedValue({
      ok: true,
      oauth: { configured: true, has_client_id: true, has_client_secret: true, redirect_uri: "", setup_steps: [] },
      accounts: [{
        account_key: "college_workspace", label: "College Workspace", namespace: "college_workspace", description: "Academic account",
        connected: true, calendar_access: true, status: "connected", scopes: ["calendar.readonly"], has_write_scope: false,
        indexing_enabled: false, auto_sync_enabled: false, indexing_paused: false, selected_targets_count: 0, indexed_docs_count: 0,
      }],
    });
    mocks.fetchGoogleCalendars.mockResolvedValue({ ok: true, calendars: [{ id: "primary", name: "Primary", timezone: "Asia/Jakarta", selected: true, primary_calendar: true }] });
    const user = userEvent.setup();
    render(<AdvancedCalendarView onAuthRequired={vi.fn()} />);

    await user.click(await screen.findByRole("button", { name: /Google Calendar read-only/i }));
    expect(await screen.findByText("Primary · primary")).toBeInTheDocument();
    expect(mocks.fetchGoogleCalendars).toHaveBeenCalledWith("college_workspace");
    expect(mocks.updateCalendarEvent).not.toHaveBeenCalled();
  });
});
