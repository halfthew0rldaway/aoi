import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useReminderSync } from "@/hooks/useReminderSync";
import { nexusApi } from "@/lib/api";
import type { CanonicalReminder, ReminderListResponse } from "@/types/nexus";

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ...actual,
    nexusApi: {
      ...actual.nexusApi,
      fetchReminders: vi.fn(),
      streamReminderEvents: vi.fn(),
      ackReminder: vi.fn(),
      snoozeReminder: vi.fn(),
      completeReminder: vi.fn(),
      cancelReminder: vi.fn(),
      updateReminder: vi.fn(),
    },
  };
});

function makeRem(overrides: Partial<CanonicalReminder> = {}): CanonicalReminder {
  return {
    id: "rem-sync-1",
    task_id: null,
    event_id: null,
    scheduled_at_ms: 1_800_000_000_000,
    scheduled_at_iso: "2026-12-22T07:00:00+07:00",
    timezone: "Asia/Jakarta",
    offset_minutes: 0,
    status: "scheduled",
    muted: false,
    snoozed_until_ms: null,
    delivery_status: "pending",
    created_at_ms: 1_799_000_000_000,
    updated_at_ms: 1_799_000_000_000,
    title: "Sync Test",
    description: "",
    owner_user_id: "owner",
    thread_id: null,
    source_interface: "web",
    entity_type: null,
    entity_id: null,
    reminder_type: "one_time",
    category: "personal",
    priority: "normal",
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
    last_synced_at_ms: 1_799_000_000_000,
    metadata: {},
    ...overrides,
  };
}

function makeListResponse(items: CanonicalReminder[], latestSeq = 5): ReminderListResponse {
  return {
    ok: true,
    view: "active",
    items,
    total: items.length,
    page: 1,
    page_size: 200,
    total_pages: 1,
    counts: {
      all: items.length,
      active: items.length,
      upcoming: items.length,
      due: 0,
      overdue: 0,
      attention: 0,
      snoozed: 0,
      recurring: 0,
      completed: 0,
      failed: 0,
      history: 0,
    },
    latest_seq: latestSeq,
  };
}

describe("useReminderSync hardening", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("queries view=active and merges newer local revisions safely without stale overwrite", async () => {
    const rev1 = makeRem({ revision: 1, title: "Old Title" });
    const rev3 = makeRem({ revision: 3, title: "Newer Title" });

    let resolveFirst!: (val: ReminderListResponse) => void;
    const firstPromise = new Promise<ReminderListResponse>((resolve) => {
      resolveFirst = resolve;
    });

    vi.mocked(nexusApi.fetchReminders)
      .mockReturnValueOnce(firstPromise)
      .mockResolvedValueOnce(makeListResponse([rev3], 8));

    const { result } = renderHook(() => useReminderSync({ enabled: true }));

    // Trigger a first refresh that stays in-flight, then a second newer refresh that finishes first
    const p1 = result.current.refresh();
    await act(async () => {
      await result.current.refresh();
    });
    expect(result.current.reminders[0]?.title).toBe("Newer Title");
    expect(result.current.latestSeq).toBe(8);

    // Resolving the stale earlier refresh MUST NOT overwrite revision 3 with revision 1
    await act(async () => {
      resolveFirst(makeListResponse([rev1], 5));
      await p1;
    });
    expect(result.current.reminders[0]?.title).toBe("Newer Title");
    expect(result.current.reminders[0]?.revision).toBe(3);
    expect(nexusApi.fetchReminders).toHaveBeenCalledWith(
      { view: "active", page_size: 200 },
      expect.any(AbortSignal),
    );
  });

  it("reconciles HTTP 409 revision conflicts without overwriting newer server state", async () => {
    const serverNewer = makeRem({ revision: 5, title: "Edited on Telegram", source_interface: "telegram" });
    vi.mocked(nexusApi.fetchReminders).mockResolvedValue(makeListResponse([makeRem({ revision: 2 })], 5));
    vi.mocked(nexusApi.updateReminder).mockResolvedValue({
      ok: false,
      conflict: true,
      detail: "Revision conflict",
      current: serverNewer,
    });

    const { result } = renderHook(() => useReminderSync({ enabled: true }));
    await act(async () => {
      await result.current.refresh();
    });

    let outcome: Awaited<ReturnType<typeof result.current.updateReminderSafe>> | undefined;
    await act(async () => {
      outcome = await result.current.updateReminderSafe("rem-sync-1", { title: "Stale Web Edit" });
    });

    expect(outcome?.conflict).toBe(true);
    expect(result.current.reminders[0]?.title).toBe("Edited on Telegram");
    expect(result.current.conflictNotice).toMatch(/telegram/i);
    await waitFor(() => {
      expect(result.current.reminders[0]?.revision).toBe(5);
    });
  });
});
