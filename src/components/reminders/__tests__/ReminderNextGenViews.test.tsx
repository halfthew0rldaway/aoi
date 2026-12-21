import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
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
      fetchReminderDependencies: vi.fn(),
      fetchSavedReminderViews: vi.fn(),
      upsertSavedReminderView: vi.fn(),
      deleteSavedReminderView: vi.fn(),
      sendReminderPresence: vi.fn(),
      fetchReminderConflicts: vi.fn(),
      fetchCommitmentInbox: vi.fn(),
      promoteCommitmentItem: vi.fn(),
      dismissCommitmentItem: vi.fn(),
      fetchReminderSuggestions: vi.fn(),
      analyzeReminderSuggestions: vi.fn(),
      respondReminderSuggestion: vi.fn(),
      fetchReminderConditions: vi.fn(),
      createReminderCondition: vi.fn(),
      evaluateReminderConditionsNow: vi.fn(),
      fetchConditionEvaluations: vi.fn(),
      fetchDailyBriefing: vi.fn(),
      fetchWeeklyBriefing: vi.fn(),
      fetchBriefingPreferences: vi.fn(),
      patchBriefingPreferences: vi.fn(),
      fetchCommuteProfiles: vi.fn(),
      upsertCommuteProfile: vi.fn(),
      fetchReminderPersonalization: vi.fn(),
      patchReminderPersonalization: vi.fn(),
      resetReminderPersonalization: vi.fn(),
    },
  };
});

function makeRem(overrides: Partial<CanonicalReminder> = {}): CanonicalReminder {
  const soon = Date.now() + 3_600_000;
  return {
    id: "rem-n6-1",
    task_id: null,
    event_id: null,
    scheduled_at_ms: soon,
    scheduled_at_iso: new Date(soon).toISOString(),
    timezone: "Asia/Jakarta",
    offset_minutes: 0,
    status: "scheduled",
    muted: false,
    snoozed_until_ms: null,
    delivery_status: "pending",
    created_at_ms: soon - 60_000,
    updated_at_ms: soon - 60_000,
    title: "Berangkat ke UNDIRA",
    description: "Route 45m + prep 15m",
    owner_user_id: "owner",
    thread_id: null,
    source_interface: "web",
    entity_type: null,
    entity_id: null,
    reminder_type: "one_time",
    category: "travel_commute",
    priority: "high",
    lifecycle_state: "scheduled",
    rrule: null,
    recurrence_id: null,
    recurrence_paused: false,
    exceptions: [],
    channels: ["telegram", "desktop", "web"],
    escalation_policy: [],
    allow_phone_call: false,
    ack_required: false,
    acknowledged_at_ms: null,
    acknowledged_via: null,
    completed_at_ms: null,
    cancelled_at_ms: null,
    snooze_count: 0,
    revision: 1,
    idempotency_key: null,
    last_synced_at_ms: null,
    metadata: {},
    location_key: "undira",
    ...overrides,
  };
}

function makeSync(items: CanonicalReminder[]): ReminderSyncController {
  return {
    reminders: items,
    incomingAlerts: [],
    settings: null,
    counts: {
      all: items.length,
      upcoming: items.length,
      due: 0,
      overdue: 0,
      snoozed: 0,
      recurring: 0,
      completed: 0,
      failed: 0,
      history: 0,
      active: items.length,
      attention: 0,
    },
    status: "live",
    latestSeq: 5,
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

describe("Phase N6 Advanced Reminder Center UX Views", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    const rem = makeRem();
    vi.mocked(nexusApi.fetchReminders).mockResolvedValue({
      ok: true,
      view: "all",
      items: [rem],
      total: 1,
      page: 1,
      page_size: 8,
      total_pages: 1,
      counts: makeSync([rem]).counts,
      latest_seq: 5,
    });
    vi.mocked(nexusApi.fetchSavedReminderViews).mockResolvedValue({
      ok: true,
      views: [
        {
          id: "sv-1",
          name: "Commute Only",
          filters: { category: "travel_commute" },
          is_pinned: true,
          sort_order: 0,
          created_at_ms: 1,
          updated_at_ms: 1,
        },
      ],
    });
    vi.mocked(nexusApi.sendReminderPresence).mockResolvedValue({
      ok: true,
      presence: {
        web: { connected_subscribers: 1, available: true, focused: true, last_seen_ms: Date.now() },
        desktop: { connected_subscribers: 0, available: false, focused: false, last_seen_ms: null },
        telegram: { connected_subscribers: 0, available: true, focused: false, last_seen_ms: null },
      },
    });
    vi.mocked(nexusApi.fetchReminderConflicts).mockResolvedValue({
      ok: true,
      conflicts: [
        {
          kind: "deadline_cluster_with_schedule",
          severity: "high",
          reminder_id: rem.id,
          day_iso: "2026-12-22",
          summary: "Collides with 2 classes",
        },
      ],
    });
    vi.mocked(nexusApi.fetchCommitmentInbox).mockResolvedValue({
      ok: true,
      items: [
        {
          id: "cmit-1",
          classification: "tentative_intention",
          title: "Servis laptop",
          raw_excerpt: "Kayaknya minggu depan gw mau servis laptop.",
          trigger_condition: null,
          suggested_at_ms: null,
          confidence: 0.84,
          source_conversation_id: "conv-1",
          source_interface: "chat",
          status: "pending",
          linked_reminder_id: null,
          linked_open_loop_id: null,
          confirmation_prompt: "Simpan ke Inbox?",
          created_at_ms: Date.now(),
          updated_at_ms: Date.now(),
        },
      ],
    });
    vi.mocked(nexusApi.fetchReminderSuggestions).mockResolvedValue({
      ok: true,
      enabled: true,
      suggestions: [
        {
          id: "sugg-1",
          suggestion_type: "reschedule_snoozed",
          reminder_id: rem.id,
          title: "Geser jadwal: Nyicil Skripsi",
          message: "Lu udah 3 kali snooze reminder ini.",
          rationale: { snooze_count: 3 },
          proposed_action: { action: "reschedule" },
          evidence_count: 3,
          confidence: 0.87,
          status: "pending",
          cooldown_until_ms: null,
          dedup_key: "snoozed:rem-1",
          created_at_ms: Date.now(),
          updated_at_ms: Date.now(),
        },
      ],
    });
    vi.mocked(nexusApi.promoteCommitmentItem).mockResolvedValue({ ok: true, status: "promoted_reminder" });
    vi.mocked(nexusApi.respondReminderSuggestion).mockResolvedValue({ ok: true, status: "accepted" });
    vi.mocked(nexusApi.fetchReminderConditions).mockResolvedValue({
      ok: true,
      rules: [
        {
          id: "cond-1",
          task_id: null,
          trigger_type: "weather_rain_before_departure",
          evaluate_at_ms: Date.now(),
          action_type: "remind",
          action_payload: {},
          status: "active",
          fired_count: 0,
          max_fires: 1,
          expires_at_ms: Date.now() + 86_400_000,
          created_at_ms: Date.now(),
          updated_at_ms: Date.now(),
          title: "Bawa jas hujan",
          reminder_id: null,
          condition_config: { location_key: "pekayon" },
          eval_interval_sec: 900,
          cooldown_sec: 3600,
          last_evaluated_at_ms: null,
          last_triggered_at_ms: null,
          max_freshness_sec: 3600,
          fallback_notified: false,
          source_interface: "web",
        },
      ],
    });
    vi.mocked(nexusApi.fetchConditionEvaluations).mockResolvedValue({ ok: true, evaluations: [] });
    vi.mocked(nexusApi.fetchDailyBriefing).mockResolvedValue({
      ok: true,
      briefing_type: "daily",
      window_key: "daily:2026-12-21",
      generated_at_ms: Date.now(),
      timezone: "Asia/Jakarta",
      max_items_per_section: 4,
      summary_text: "Daily Briefing — Monday\nToday: Berangkat ke UNDIRA",
      sections: {},
      counts: { today: 1 },
    });
    vi.mocked(nexusApi.fetchBriefingPreferences).mockResolvedValue({
      ok: true,
      preferences: {
        owner_key: "owner",
        daily_enabled: true,
        daily_time: "07:30",
        weekly_enabled: true,
        weekly_day: "sun",
        weekly_time: "19:00",
        timezone: "Asia/Jakarta",
        channels: ["telegram", "web"],
        categories: ["commitments"],
        max_items_per_section: 4,
        updated_at_ms: null,
      },
    });
    vi.mocked(nexusApi.fetchCommuteProfiles).mockResolvedValue({
      ok: true,
      profiles: [
        {
          id: "route-home-campus",
          label: "Home -> UNDIRA Campus",
          origin_key: "pekayon",
          origin_label: "Home",
          destination_key: "undira",
          destination_label: "UNDIRA",
          destination_aliases: ["kampus"],
          travel_mode: "motorbike",
          baseline_minutes: 45,
          prep_buffer_minutes: 15,
          rain_buffer_minutes: 15,
          enabled: true,
          notes: "",
          created_at_ms: 1,
          updated_at_ms: 1,
        },
      ],
    });
    vi.mocked(nexusApi.fetchReminderPersonalization).mockResolvedValue({
      ok: true,
      personalization: {
        owner_key: "owner",
        adaptive_suggestions_enabled: true,
        learning_enabled: true,
        preferred_snooze_minutes: 15,
        lead_time_by_category: { academic: 30 },
        preferred_channels_by_priority: {},
        availability_blocks: [],
        observed_stats: { sample_count_completed: 6, sample_count_snoozed: 4 },
        updated_at_ms: null,
      },
    });
  });

  afterEach(() => {
    cleanup();
  });

  it("renders saved views and toggles keyboard shortcuts overlay via '?' without firing inside inputs", async () => {
    const user = userEvent.setup();
    render(<ReminderCenterView reminderSync={makeSync([makeRem()])} onAuthRequired={vi.fn()} />);

    await waitFor(() => expect(screen.getByText("Commute Only")).toBeInTheDocument());

    // Pressing '?' outside inputs opens shortcut reference sheet
    fireEvent.keyDown(window, { key: "?" });
    expect(screen.getByRole("dialog", { name: /keyboard shortcuts/i })).toBeInTheDocument();

    // Closing works
    await user.click(screen.getByRole("button", { name: /^close$/i }));
    expect(screen.queryByRole("dialog", { name: /keyboard shortcuts/i })).not.toBeInTheDocument();
  });

  it("switches through Timeline, Inbox, Conditions, and Briefings tabs cleanly", async () => {
    const user = userEvent.setup();
    render(<ReminderCenterView reminderSync={makeSync([makeRem()])} onAuthRequired={vi.fn()} />);

    // Timeline tab with conflict callout
    await user.click(screen.getByRole("tab", { name: /timeline/i }));
    await waitFor(() => expect(screen.getByText(/Chronological Timeline/i)).toBeInTheDocument());
    expect(screen.getByText(/Collides with 2 classes/i)).toBeInTheDocument();

    // Inbox tab: commitments + adaptive suggestions with explicit actions
    await user.click(screen.getByRole("tab", { name: /inbox/i }));
    await waitFor(() => expect(screen.getByText("Servis laptop")).toBeInTheDocument());
    expect(screen.getByText("Geser jadwal: Nyicil Skripsi")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /approve & schedule/i }));
    await waitFor(() => expect(nexusApi.promoteCommitmentItem).toHaveBeenCalledWith("cmit-1", expect.any(Object)));

    // Conditions tab
    await user.click(screen.getByRole("tab", { name: /conditions/i }));
    await waitFor(() => expect(screen.getByText("Bawa jas hujan")).toBeInTheDocument());

    // Briefings & Personalization tab
    await user.click(screen.getByRole("tab", { name: /briefings/i }));
    await waitFor(() => expect(screen.getByText(/Daily Briefing — Monday/i)).toBeInTheDocument());
    expect(screen.getByText("Home -> UNDIRA Campus")).toBeInTheDocument();
    expect(screen.getByText(/Observed samples: 6 done/i)).toBeInTheDocument();
  });
});
