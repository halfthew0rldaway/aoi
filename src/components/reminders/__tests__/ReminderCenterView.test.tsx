import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ReminderCenterView } from "@/components/reminders/ReminderCenterView";
import type { ReminderSyncController } from "@/hooks/useReminderSync";
import { nexusApi } from "@/lib/api";
import type { CanonicalReminder } from "@/types/nexus";

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ...actual,
    nexusApi: {
      ...actual.nexusApi,
      fetchReminders: vi.fn(),
      fetchReminderDetail: vi.fn(),
      createReminder: vi.fn(),
      parseReminderNL: vi.fn(),
      previewReminderEscalation: vi.fn(),
      ackReminder: vi.fn(),
      snoozeReminder: vi.fn(),
      completeReminder: vi.fn(),
      cancelReminder: vi.fn(),
      bulkReminderAction: vi.fn(),
      fetchReminderSettings: vi.fn(),
      fetchReminderCategories: vi.fn(),
      fetchPhoneRingStatus: vi.fn(),
      fetchReminderDiagnostics: vi.fn(),
    },
  };
});

function makeReminder(overrides: Partial<CanonicalReminder> = {}): CanonicalReminder {
  return {
    id: "rem-wake-1",
    task_id: null,
    event_id: null,
    scheduled_at_ms: 1_798_000_000_000,
    scheduled_at_iso: "2026-12-22T07:00:00+07:00",
    timezone: "Asia/Jakarta",
    offset_minutes: 0,
    status: "scheduled",
    muted: false,
    snoozed_until_ms: null,
    delivery_status: "pending",
    created_at_ms: 1_797_990_000_000,
    updated_at_ms: 1_797_990_000_000,
    title: "Bangun Pagi",
    description: "Siap-siap kuliah",
    owner_user_id: "owner",
    thread_id: null,
    source_interface: "web",
    entity_type: null,
    entity_id: null,
    reminder_type: "wake_up",
    category: "wake_up",
    priority: "urgent",
    lifecycle_state: "notified",
    rrule: null,
    recurrence_id: null,
    recurrence_paused: false,
    exceptions: [],
    channels: ["telegram", "desktop", "web", "phone_call"],
    escalation_policy: [
      { delay_min: 0, channel: "telegram", require_ack: true },
      { delay_min: 3, channel: "desktop", require_ack: true },
      { delay_min: 5, channel: "phone_call", require_ack: true, ring_duration_sec: 15 },
    ],
    allow_phone_call: true,
    ack_required: true,
    acknowledged_at_ms: null,
    acknowledged_via: null,
    completed_at_ms: null,
    cancelled_at_ms: null,
    snooze_count: 0,
    revision: 2,
    idempotency_key: null,
    last_synced_at_ms: 1_797_990_000_000,
    metadata: {},
    ...overrides,
  };
}

function makeSyncController(reminders: CanonicalReminder[]): ReminderSyncController {
  return {
    reminders,
    incomingAlerts: [],
    settings: null,
    counts: {
      all: reminders.length,
      upcoming: 1,
      due: 1,
      overdue: 0,
      snoozed: 0,
      recurring: 0,
      completed: 0,
      failed: 0,
      history: reminders.length,
    },
    latestSeq: 12,
    status: "live",
    lastError: null,
    conflictNotice: null,
    clearConflictNotice: vi.fn(),
    dismissAlertLocally: vi.fn(),
    pushPreviewAlert: vi.fn(),
    refresh: vi.fn().mockResolvedValue(undefined),
    ackReminder: vi.fn().mockResolvedValue(undefined),
    dismissReminder: vi.fn().mockResolvedValue(undefined),
    snoozeReminder: vi.fn().mockResolvedValue(undefined),
    completeReminder: vi.fn().mockResolvedValue(undefined),
    cancelReminder: vi.fn().mockResolvedValue(undefined),
    updateReminderSafe: vi.fn().mockResolvedValue({ ok: true, conflict: false }),
  };
}

describe("ReminderCenterView", () => {
  afterEach(() => {
    cleanup();
  });

  beforeEach(() => {
    vi.clearAllMocks();
    const r1 = makeReminder();
    vi.mocked(nexusApi.fetchReminders).mockResolvedValue({
      ok: true,
      view: "all",
      items: [r1],
      total: 1,
      page: 1,
      page_size: 8,
      total_pages: 1,
      counts: {
        all: 1,
        upcoming: 1,
        due: 1,
        overdue: 0,
        snoozed: 0,
        recurring: 0,
        completed: 0,
        failed: 0,
        history: 1,
      },
      latest_seq: 12,
    });
    vi.mocked(nexusApi.ackReminder).mockResolvedValue({
      ok: true,
      reminder: makeReminder({ lifecycle_state: "acknowledged", revision: 3 }),
      cancelled_jobs: 1,
    });
    vi.mocked(nexusApi.parseReminderNL).mockResolvedValue({
      ok: true,
      intents: ["CREATE_REMINDER"],
      plans: [{ action: "create", title: "Bangun", scheduled_local_iso: "2026-12-22T07:00+07:00" }],
      executed: [],
      reminders: [],
      needs_clarification: false,
      clarification_requests: [],
      confidence: 0.96,
      phone_call_warning: "Phone wake-up calling is currently OFF.",
      conversational_preview: "Prepared 1 reminder(s): Bangun @ 2026-12-22T07:00",
    });
    vi.mocked(nexusApi.previewReminderEscalation).mockResolvedValue({
      ok: true,
      timezone: "Asia/Jakarta",
      base_at_ms: 1_798_000_000_000,
      base_at_iso: "2026-12-22T07:00+07:00",
      phone_ready: false,
      stops_immediately_on_ack: true,
      steps: [
        {
          step_idx: 0,
          delay_min: 0,
          fire_at_ms: 1_798_000_000_000,
          fire_at_iso: "2026-12-22T07:00+07:00",
          fire_at_label: "07:00 WIB",
          channel: "telegram",
          effective_channel: "telegram",
          require_ack: true,
          ring_duration_sec: null,
          gated_reason: null,
        },
      ],
      warnings: ["Step 3 (phone_call) will fall back to Telegram until enabled."],
    });
    vi.mocked(nexusApi.fetchReminderSettings).mockResolvedValue({
      ok: true,
      settings: {
        owner_key: "owner",
        timezone: "Asia/Jakarta",
        quiet_hours: { enabled: true, start: "23:00", end: "06:00", timezone: "Asia/Jakarta" },
        default_channels: ["telegram", "desktop", "web"],
        default_escalation: [],
        default_snooze_minutes: 15,
        retry_max_attempts: 4,
        phone_call_enabled: false,
        phone_provider: "twilio",
        verified_phone_masked: null,
        phone_verified: false,
        phone_verified_at_ms: null,
        ring_duration_sec: 15,
        max_call_attempts: 2,
        retry_interval_sec: 180,
        daily_call_cap: 3,
        monthly_call_cap: 30,
        call_quiet_hours_policy: "block_unless_wakeup",
        allowed_call_priorities: ["urgent", "critical"],
        answer_counts_as_ack: true,
      },
    });
    vi.mocked(nexusApi.fetchReminderCategories).mockResolvedValue({
      ok: true,
      categories: [
        {
          id: "wake_up",
          label: "Wake-Up",
          color_token: "mustard",
          default_priority: "urgent",
          default_channels: ["telegram", "desktop", "web"],
          default_escalation: [],
          is_custom: false,
          updated_at_ms: 1,
        },
      ],
    });
    vi.mocked(nexusApi.fetchPhoneRingStatus).mockResolvedValue({
      ok: true,
      phone_call_enabled: false,
      phone_verified: false,
      verified_phone_masked: null,
      phone_verified_at_ms: null,
      provider: "twilio",
      provider_configured: false,
      provider_issue: "missing_env:TWILIO_ACCOUNT_SID",
      env_kill_switch_enabled: false,
      ready_to_dial: false,
      ring_duration_sec: 15,
      max_call_attempts: 2,
      retry_interval_sec: 180,
      daily_call_cap: 3,
      monthly_call_cap: 30,
      daily_used: 0,
      monthly_used: 0,
      call_quiet_hours_policy: "block_unless_wakeup",
      allowed_call_priorities: ["urgent", "critical"],
      answer_counts_as_ack: true,
      last_call: null,
      webhook_url_configured: false,
      carrier_limitation_note: "Short-ring flash mode with zero audio/TTS.",
    });
    vi.mocked(nexusApi.fetchReminderDiagnostics).mockResolvedValue({
      ok: true,
      scheduler: {
        ok: true,
        worker_id: "aoi-worker-1",
        counts: { queued: 2, delivered: 10 },
        overdue_pending: 0,
        next_run_at_ms: 1_798_000_000_000,
        open_dead_letters: 0,
        recent_errors: [],
      },
      reminder_counts: { scheduled: 2 },
      channels_7d: { telegram: { sent: 8 } },
      dead_letters: [],
      recent_failures: [],
      last_phone_call: null,
      phone_call_enabled: false,
      phone_verified: false,
      verified_phone_masked: null,
      latest_event_seq: 12,
    });
  });

  it("renders canonical queue, NL preview, escalation preview, Settings, and Diagnostics tabs", async () => {
    const user = userEvent.setup();
    const sync = makeSyncController([makeReminder()]);

    render(
      <ReminderCenterView reminderSync={sync} onAuthRequired={vi.fn()} />,
    );

    expect(await screen.findByText("Bangun Pagi")).toBeInTheDocument();
    expect(screen.getByText(/Live · #12/i)).toBeInTheDocument();

    // Quick Ack action calls canonical endpoint
    await user.click(screen.getByRole("button", { name: /^Ack$/i }));
    await waitFor(() => {
      expect(nexusApi.ackReminder).toHaveBeenCalledWith("rem-wake-1", "web");
    });

    // NL Quick-Add Preview
    await user.type(
      screen.getByLabelText("Natural language reminder input"),
      "Besok jam 7 bangunin gw",
    );
    await user.click(screen.getByRole("button", { name: /Preview Parse/i }));
    expect(await screen.findByText(/Prepared 1 reminder/i)).toBeInTheDocument();

    // Escalation Wake-Up preset + Wall-clock preview
    await user.click(screen.getByRole("button", { name: /Wake-Up Preset/i }));
    await user.click(screen.getByRole("button", { name: /Preview Wall-Clock Timeline/i }));
    expect(await screen.findByText(/07:00 WIB/i)).toBeInTheDocument();

    // Switch to Settings tab -> verifies Phone Wake-Up Ring defaults OFF & honest carrier note shown
    await user.click(screen.getByRole("tab", { name: /Settings/i }));
    expect(await screen.findByText(/Automated Phone Wake-Up Ring/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/Enable automated phone wake-up calls/i)).toBeDisabled();

    // Switch to Diagnostics tab -> renders worker ID and 7-day telemetry
    await user.click(screen.getByRole("tab", { name: /Diagnostics/i }));
    expect(await screen.findByText(/aoi-worker-1/i)).toBeInTheDocument();
    expect(screen.getByText(/No dead-lettered jobs/i)).toBeInTheDocument();
  });

  it("requires explicit confirmation before destructive bulk cancel and deduplicates attention count", async () => {
    const user = userEvent.setup();
    const r1 = makeReminder({ id: "rem-bulk-1", title: "Bulk Target" });
    vi.mocked(nexusApi.fetchReminders).mockResolvedValue({
      ok: true,
      view: "all",
      items: [r1],
      total: 1,
      page: 1,
      page_size: 8,
      total_pages: 1,
      counts: {
        all: 1,
        upcoming: 0,
        due: 1,
        overdue: 1,
        attention: 1,
        snoozed: 0,
        recurring: 0,
        completed: 0,
        failed: 0,
        history: 0,
      },
      latest_seq: 12,
    });
    vi.mocked(nexusApi.bulkReminderAction).mockResolvedValue({
      ok: true,
      succeeded: 1,
      total: 1,
    });

    const sync = makeSyncController([r1]);
    sync.counts.due = 1;
    sync.counts.overdue = 1;
    sync.counts.attention = 1;

    render(<ReminderCenterView reminderSync={sync} onAuthRequired={vi.fn()} />);

    expect(await screen.findByText("Bulk Target")).toBeInTheDocument();
    // Attention badge MUST show deduplicated 1 (not 1+1=2!)
    expect(screen.getByText(/1 need attention/i)).toBeInTheDocument();

    // Select item & click Cancel -> MUST NOT call bulkReminderAction until confirmed!
    await user.click(screen.getByLabelText("Select Bulk Target"));
    await user.click(screen.getByRole("button", { name: /^Cancel$/i }));
    expect(nexusApi.bulkReminderAction).not.toHaveBeenCalled();
    expect(screen.getByRole("alertdialog", { name: /Confirm bulk cancel/i })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Confirm Cancel \(1\)/i }));
    await waitFor(() => {
      expect(nexusApi.bulkReminderAction).toHaveBeenCalledWith({
        reminder_ids: ["rem-bulk-1"],
        action: "cancel",
        minutes: undefined,
      });
    });
  });

  it("shows recoverable error state in Settings instead of infinite spinner when load fails", async () => {
    const user = userEvent.setup();
    vi.mocked(nexusApi.fetchReminderSettings).mockRejectedValueOnce(new Error("Bridge offline 503"));
    const sync = makeSyncController([makeReminder()]);

    render(<ReminderCenterView reminderSync={sync} onAuthRequired={vi.fn()} />);
    await user.click(screen.getByRole("tab", { name: /Settings/i }));

    expect(await screen.findByText(/Could not load reminder settings/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Retry/i })).toBeInTheDocument();
  });
});
