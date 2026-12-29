import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DEFAULT_SETTINGS, desktopBridge } from "../lib/bridge";
import {
  DesktopConversationClient,
  type CoordinatorPlanStep,
  type CoordinatorTaskPlan,
} from "../lib/conversationClient";
import { FridayVoiceController } from "../lib/voiceController";

describe("Voice Post-Task Handoff, Rearming & Cross-App Reliability", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("rearms daemon standby immediately with monotonic client_seq after one-shot task completion", async () => {
    const daemonCalls: Array<{ endpoint: string; payload: Record<string, unknown> }> = [];
    vi.spyOn(desktopBridge, "voiceDaemonCommand").mockImplementation(async (endpoint, payload) => {
      daemonCalls.push({ endpoint, payload: (payload || {}) as Record<string, unknown> });
      return { ok: true, state: "wake_listening", rearm_ms: 0.8 };
    });

    const ctrl = new FridayVoiceController(DEFAULT_SETTINGS);
    const internal = ctrl as unknown as {
      daemonActive: boolean;
      daemonReachable: boolean;
      handleCoordinatorTaskUpdate: (
        t: CoordinatorTaskPlan | null,
        all?: { active: CoordinatorTaskPlan[]; recent: CoordinatorTaskPlan[] },
      ) => void;
    };
    internal.daemonActive = true;
    internal.daemonReachable = true;

    const verifiedTask: CoordinatorTaskPlan = {
      task_id: "tsk-spotify-1",
      conversation_id: "conv-1",
      goal: "Open Spotify",
      required_outcome: "Spotify open",
      domain: "music",
      plan_version: 1,
      status: "verified",
      no_modify_constraint: false,
      steps: [],
      findings_summary: "Spotify is open.",
      recommended_next_step: "",
      updated_at_ms: Date.now(),
    };

    // 1. Simulate task running (active list non-empty -> must NOT rearm yet)
    const runningTask: CoordinatorTaskPlan = {
      ...verifiedTask,
      status: "running",
    };
    internal.handleCoordinatorTaskUpdate(runningTask, { active: [runningTask], recent: [] });
    expect(daemonCalls.some((c) => c.endpoint === "/control/rearm")).toBe(false);

    // 2. Simulate task transitioning to terminal verified without pending TTS -> immediate /control/rearm
    internal.handleCoordinatorTaskUpdate(verifiedTask, { active: [], recent: [verifiedTask] });
    const rearm1 = daemonCalls.find((c) => c.endpoint === "/control/rearm");
    expect(rearm1).toBeDefined();
    expect(rearm1?.payload.reason).toBe("task_completed_no_tts");
    const seq1 = Number(rearm1?.payload.client_seq);
    expect(seq1).toBeGreaterThan(0);

    // 3. partially_completed and blocked terminal states also trigger immediate cleanup & monotonic client_seq rearm
    daemonCalls.length = 0;
    const partialTask: CoordinatorTaskPlan = {
      ...verifiedTask,
      task_id: "tsk-partial-2",
      status: "partially_completed",
    };
    internal.handleCoordinatorTaskUpdate(partialTask, { active: [], recent: [partialTask] });
    const rearm2 = daemonCalls.find((c) => c.endpoint === "/control/rearm");
    expect(rearm2).toBeDefined();
    const seq2 = Number(rearm2?.payload.client_seq);
    expect(seq2).toBeGreaterThan(seq1);

    daemonCalls.length = 0;
    const blockedTask: CoordinatorTaskPlan = {
      ...verifiedTask,
      task_id: "tsk-blocked-3",
      status: "blocked",
    };
    internal.handleCoordinatorTaskUpdate(blockedTask, { active: [], recent: [blockedTask] });
    const rearm3 = daemonCalls.find((c) => c.endpoint === "/control/rearm");
    expect(rearm3).toBeDefined();
    expect(Number(rearm3?.payload.client_seq)).toBeGreaterThan(seq2);

    ctrl.dispose();
  });

  it("clears daemon speaking lock on dispose even if TTS generation was interrupted mid-flight", () => {
    const daemonCalls: Array<{ endpoint: string; payload: Record<string, unknown> }> = [];
    vi.spyOn(desktopBridge, "voiceDaemonCommand").mockImplementation(async (endpoint, payload) => {
      daemonCalls.push({ endpoint, payload: (payload || {}) as Record<string, unknown> });
      return { ok: true };
    });

    const ctrl = new FridayVoiceController(DEFAULT_SETTINGS);
    const internal = ctrl as unknown as {
      daemonActive: boolean;
      daemonReachable: boolean;
      daemonNotifiedSpeaking: boolean;
    };
    internal.daemonActive = true;
    internal.daemonReachable = true;
    internal.daemonNotifiedSpeaking = true;
    ctrl.dispose();

    const rearmOnDispose = daemonCalls.find((c) => c.endpoint === "/control/rearm");
    expect(rearmOnDispose).toBeDefined();
    expect(rearmOnDispose?.payload.reason).toBe("ui_unmount");
    expect(typeof rearmOnDispose?.payload.client_seq).toBe("number");
  });

  it("expires awaitingContinuation after 15s TTL and supports explicit clearContinuation", () => {
    vi.useFakeTimers();
    const client = new DesktopConversationClient("desktop-test", "conv-ttl", {
      onTaskUpdated: () => {},
      onDialogue: () => {},
    });
    expect(client.isAwaitingContinuation()).toBe(false);

    const internal = client as unknown as {
      slotState: { awaiting_continuation: boolean; updated_at_ms: number } | null;
    };
    internal.slotState = { awaiting_continuation: true, updated_at_ms: Date.now() };
    expect(client.isAwaitingContinuation()).toBe(true);

    // Still active at 10s
    vi.advanceTimersByTime(10_000);
    expect(client.isAwaitingContinuation()).toBe(true);

    // Expires cleanly past 15s TTL so voice never stays stuck in listening
    vi.advanceTimersByTime(6_000);
    expect(client.isAwaitingContinuation()).toBe(false);

    // Explicit clearContinuation also clears immediately
    internal.slotState = { awaiting_continuation: true, updated_at_ms: Date.now() };
    expect(client.isAwaitingContinuation()).toBe(true);
    client.clearContinuation();
    expect(client.isAwaitingContinuation()).toBe(false);
  });

  it("routes local.open_folder, Edge/Chrome browser hotkeys, and cancelTaskById input-lease cancellation", async () => {
    const client = new DesktopConversationClient("desktop-test", "conv-apps", {
      onTaskUpdated: () => {},
      onDialogue: () => {},
    });

    const openFolderSpy = vi.spyOn(desktopBridge, "localOpenFolder").mockResolvedValue({
      ok: true,
      status: "opened",
      message: "Opened Downloads.",
      capabilityId: "local.open_folder",
      provider: "native_local",
      resolveMs: 2,
      execMs: 14,
      totalMs: 16,
    });
    const browserHotkeySpy = vi.spyOn(desktopBridge, "localBrowserHotkey").mockResolvedValue({
      ok: true,
      verified: true,
      status: "verified",
      message: "Sent ctrl+t to Microsoft Edge.",
      targetWindow: "Microsoft Edge",
      totalMs: 18,
    });
    const cancelLeaseSpy = vi.spyOn(desktopBridge, "desktopCancelInputLease").mockResolvedValue(true);
    vi.spyOn(desktopBridge, "aoiPost").mockResolvedValue({ ok: true });

    const runStep = (client as unknown as {
      executeNativeStep: (step: CoordinatorPlanStep) => Promise<{ ok: boolean; summary: string; evidence: Record<string, unknown> }>;
    }).executeNativeStep.bind(client);

    // 1. local.open_folder -> native File Explorer handler
    const folderRes = await runStep({
      step_id: "s-folder",
      title: "Open Downloads",
      capability: "local.open_folder",
      executor_target: "desktop_local",
      args: { folder: "Downloads" },
      depends_on: [],
      risk_class: "read_only",
      requires_approval: false,
      status: "awaiting_client",
      summary: "",
    });
    expect(folderRes.ok).toBe(true);
    expect(openFolderSpy).toHaveBeenCalledWith("Downloads");

    // 2. local.browser.tab_control respects Microsoft Edge (never hardcodes Chrome!)
    const tabRes = await runStep({
      step_id: "s-tab",
      title: "New tab",
      capability: "local.browser.tab_control",
      executor_target: "desktop_local",
      args: { tab_action: "new_tab", target_app: "Microsoft Edge" },
      depends_on: [],
      risk_class: "safe_local",
      requires_approval: false,
      status: "awaiting_client",
      summary: "",
    });
    expect(tabRes.ok).toBe(true);
    expect(browserHotkeySpy).toHaveBeenCalledWith("Microsoft Edge", ["ctrl", "t"]);

    // 3. local.browser.go_back without previous_url invokes allowlisted Alt+Left on actual browser
    const backRes = await runStep({
      step_id: "s-back",
      title: "Go back",
      capability: "local.browser.go_back",
      executor_target: "desktop_local",
      args: { target_app: "Microsoft Edge" },
      depends_on: [],
      risk_class: "safe_local",
      requires_approval: false,
      status: "awaiting_client",
      summary: "",
    });
    expect(backRes.ok).toBe(true);
    expect(browserHotkeySpy).toHaveBeenCalledWith("Microsoft Edge", ["alt", "left"]);

    // 4. cancelTaskById immediately cancels any active native Rust input lease
    await client.cancelTaskById("tsk-active-99");
    expect(cancelLeaseSpy).toHaveBeenCalled();
  });
});
