import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { VOICE_ENDPOINTING_PROFILES, resolveEndpointingProfile } from "../lib/audioPipeline";
import { desktopBridge } from "../lib/bridge";
import { VoiceTurnClock } from "../lib/voiceClock";
import { FridayVoiceController } from "../lib/voiceController";
import { evaluateVoiceDecision } from "../lib/voiceDecisionGate";
import type { DesktopSettings } from "../types";

const TEST_SETTINGS: DesktopSettings = {
  alwaysOnTop: true,
  launchAtStartup: false,
  autoHideNotch: false,
  compactMode: false,
  soundEnabled: false,
  soundVolume: 0.5,
  voiceAutoSpeak: false,
  voiceLang: "auto",
  voiceId: "en-US-AvaMultilingualNeural",
  voiceRate: 1.04,
  voiceVolume: 0.9,
  permissions: {
    microphone: true,
    notifications: true,
    clipboard: true,
    mediaControl: true,
    localActions: true,
  },
} as unknown as DesktopSettings;

describe("Product Direction: Voice-First Action Assistant Scenarios", () => {
  beforeEach(() => {
    (globalThis as unknown as { window: Record<string, unknown> }).window = {
      dispatchEvent: vi.fn(),
    };
    vi.spyOn(desktopBridge, "listenChatStream").mockResolvedValue(() => {});
    vi.spyOn(desktopBridge, "localListApps").mockResolvedValue([]);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("executes direct desktop commands ('Open Chrome', 'Mute the volume', 'Open my Friday project in Antigravity') and verifies results", async () => {
    const launchSpy = vi
      .spyOn(desktopBridge, "localLaunchApp")
      .mockResolvedValue({ ok: true, message: "Launched Chrome." } as never);
    const muteSpy = vi.spyOn(desktopBridge, "setSystemMute").mockResolvedValue(undefined as never);

    const ctrl = new FridayVoiceController(TEST_SETTINGS);

    await ctrl.handleTranscript("Open Chrome");
    expect(launchSpy).toHaveBeenCalledWith("Chrome");
    expect(ctrl.getSnapshot().state).toBe("completed");
    expect(ctrl.getSnapshot().action?.verified).toBe(true);
    expect(ctrl.getSnapshot().action?.actionLabel).toContain("Chrome");

    await ctrl.handleTranscript("Mute the volume");
    expect(muteSpy).toHaveBeenCalledWith(true);
    expect(ctrl.getSnapshot().state).toBe("completed");
    expect(ctrl.getSnapshot().action?.capability).toBe("local.set_mute");

    await ctrl.handleTranscript("Open my Friday project in Antigravity");
    expect(launchSpy).toHaveBeenLastCalledWith("Antigravity", "Friday project");
    expect(ctrl.getSnapshot().state).toBe("completed");
  });

  it("reports failure honestly when a desktop capability fails (never pretends success)", async () => {
    vi.spyOn(desktopBridge, "localLaunchApp").mockResolvedValue({
      ok: false,
      message: "Application 'NonExistentApp' is not installed.",
    } as never);

    const ctrl = new FridayVoiceController(TEST_SETTINGS);
    await ctrl.handleTranscript("Open NonExistentApp");
    expect(ctrl.getSnapshot().state).toBe("error");
    expect(ctrl.getSnapshot().action?.verified).toBe(false);
    expect(ctrl.getSnapshot().errorText).toContain("not installed");
  });

  it("executes Personal OS commands ('Create a reminder tomorrow at 8', 'What's on my schedule today?')", async () => {
    const postSpy = vi
      .spyOn(desktopBridge, "aoiPost")
      .mockResolvedValueOnce({ ok: true, handled: true, summary: "Reminder created for tomorrow at 08:00." })
      .mockResolvedValueOnce({ ok: true, handled: true, summary: "Today: 2 tasks, 1 meeting at 14:00." });

    const ctrl = new FridayVoiceController(TEST_SETTINGS);
    await ctrl.handleTranscript("Create a reminder tomorrow at 8");
    expect(postSpy).toHaveBeenNthCalledWith(
      1,
      "/api/os/nl",
      expect.objectContaining({ text: "Create a reminder tomorrow at 8" }),
    );
    expect(ctrl.getSnapshot().state).toBe("completed");
    expect(ctrl.getSnapshot().action?.verified).toBe(true);

    await ctrl.handleTranscript("What's on my schedule today?");
    expect(postSpy).toHaveBeenNthCalledWith(
      2,
      "/api/os/nl",
      expect.objectContaining({ text: "What's on my schedule today?" }),
    );
    expect(ctrl.getSnapshot().state).toBe("completed");
  });

  it("enforces awaiting_confirmation with Approve UI flow for risky Personal OS mutations ('Archive completed tasks')", async () => {
    const postSpy = vi
      .spyOn(desktopBridge, "aoiPost")
      .mockResolvedValueOnce({
        ok: true,
        handled: true,
        requires_confirmation: true,
        confirmation_token: "tok-archive-123",
        summary: "Archive 4 completed tasks? Confirm to proceed.",
      })
      .mockResolvedValueOnce({
        ok: true,
        handled: true,
        summary: "Archived 4 completed tasks.",
      });

    const ctrl = new FridayVoiceController(TEST_SETTINGS);
    await ctrl.handleTranscript("Archive completed tasks");
    expect(ctrl.getSnapshot().state).toBe("awaiting_confirmation");
    expect(ctrl.getSnapshot().action?.pendingConfirmation).toBe(true);

    // User approves via Shelf button
    ctrl.approvePendingConfirmation();
    await new Promise((r) => setTimeout(r, 20));
    expect(postSpy).toHaveBeenLastCalledWith(
      "/api/os/nl",
      expect.objectContaining({ confirmation_token: "tok-archive-123" }),
    );
    expect(ctrl.getSnapshot().state).toBe("completed");
    expect(ctrl.getSnapshot().action?.verified).toBe(true);
  });

  it("routes web search requests ('Search for used iPhone 11 prices') as an explicit web_search action", async () => {
    vi.spyOn(desktopBridge, "aoiGet").mockResolvedValue({ threads: [{ id: "thr-1" }] });
    const streamSpy = vi.spyOn(desktopBridge, "aoiChatStream").mockResolvedValue(undefined as never);

    const ctrl = new FridayVoiceController(TEST_SETTINGS);
    await ctrl.handleTranscript("Search for used iPhone 11 prices");
    expect(streamSpy).toHaveBeenCalledTimes(1);
    expect(ctrl.getSnapshot().state).toBe("executing");
    expect(ctrl.getSnapshot().action?.capability).toBe("aoi.web_search");
    expect(ctrl.getSnapshot().action?.actionLabel).toContain("used iPhone 11 prices");
  });

  it("gathers real local device metrics before diagnosing hardware issues ('Why is my laptop overheating?')", async () => {
    const metricsSpy = vi.spyOn(desktopBridge, "getLocalDeviceMetrics").mockResolvedValue({
      cpuPercent: 92,
      ramUsedGb: 14.2,
      ramTotalGb: 16,
    } as never);
    vi.spyOn(desktopBridge, "aoiGet").mockResolvedValue({ threads: [{ id: "thr-1" }] });
    const streamSpy = vi.spyOn(desktopBridge, "aoiChatStream").mockResolvedValue(undefined as never);

    const ctrl = new FridayVoiceController(TEST_SETTINGS);
    await ctrl.handleTranscript("Why is my laptop overheating?");
    expect(metricsSpy).toHaveBeenCalledTimes(1);
    expect(streamSpy).toHaveBeenCalledWith(
      expect.any(String),
      [
        expect.objectContaining({
          content: expect.stringContaining("CPU 92%"),
        }),
      ],
      "thr-1",
      undefined,
      "desktop_notch",
      true,
    );
    expect(ctrl.getSnapshot().action?.capability).toBe("local.device_diagnosis");
  });

  it("executes multi-step local commands in order and reports honest partial completion on failure", async () => {
    const launchSpy = vi
      .spyOn(desktopBridge, "localLaunchApp")
      .mockResolvedValueOnce({ ok: true, message: "Launched Chrome." } as never)
      .mockResolvedValueOnce({ ok: false, message: "App MissingApp not found." } as never);
    const muteSpy = vi.spyOn(desktopBridge, "setSystemMute").mockResolvedValue(undefined as never);

    const ctrl = new FridayVoiceController(TEST_SETTINGS);
    await ctrl.handleTranscript("Open Chrome and mute the volume");
    expect(launchSpy).toHaveBeenCalledTimes(1);
    expect(muteSpy).toHaveBeenCalledTimes(1);
    expect(ctrl.getSnapshot().state).toBe("completed");
    expect(ctrl.getSnapshot().action?.steps?.map((s) => s.status)).toEqual(["done", "done"]);

    // Partial failure: step 1 fails -> step 2 is skipped, never executed
    muteSpy.mockClear();
    await ctrl.handleTranscript("Open MissingApp and mute the volume");
    expect(muteSpy).not.toHaveBeenCalled();
    expect(ctrl.getSnapshot().state).toBe("error");
    expect(ctrl.getSnapshot().action?.steps?.map((s) => s.status)).toEqual(["failed", "skipped"]);
    expect(ctrl.getSnapshot().errorText).toContain("Completed 0/2 steps");
  });

  it("supports contextual follow-up ('Repeat that') and cancels safely during execution", async () => {
    const muteSpy = vi.spyOn(desktopBridge, "setSystemMute").mockResolvedValue(undefined as never);
    const ctrl = new FridayVoiceController(TEST_SETTINGS);

    await ctrl.handleTranscript("Mute the volume");
    expect(muteSpy).toHaveBeenCalledTimes(1);

    await ctrl.handleTranscript("Repeat that");
    expect(muteSpy).toHaveBeenCalledTimes(2);

    // Cancellation during active execution
    let resolveSlow!: (v: { ok: boolean; message: string }) => void;
    vi.spyOn(desktopBridge, "localLaunchApp").mockReturnValueOnce(
      new Promise((r) => {
        resolveSlow = r;
      }) as never,
    );
    const pending = ctrl.handleTranscript("Open Blender");
    await Promise.resolve();
    expect(ctrl.emergencyCancel("double_esc")).toBe(true);
    expect(ctrl.getSnapshot().state).toBe("interrupted");
    resolveSlow({ ok: true, message: "Launched Blender." });
    await pending;
    // Cancelled state must NOT be overwritten by late completion
    expect(ctrl.getSnapshot().state).toBe("interrupted");
  });

  it("safely distinguishes conversational questions, hypotheticals, negations, and low-confidence ambiguous requests", () => {
    expect(evaluateVoiceDecision({ text: "Explain how Raft consensus works" }).route).toBe("llm_planner");
    expect(evaluateVoiceDecision({ text: "What if I delete all tasks tomorrow?" }).route).toBe("llm_planner");
    expect(evaluateVoiceDecision({ text: "Don't mute the volume" }).route).toBe("no_op");
    expect(evaluateVoiceDecision({ text: "Jangan hapus reminder itu" }).route).toBe("no_op");
    expect(evaluateVoiceDecision({ text: "Open Chrome", confidence: 0.35 }).route).toBe("clarify");
  });

  it("Stage A/B: separates Command vs Conversation mode endpointing profiles and capture-stage telemetry", () => {
    const cmdProfile = resolveEndpointingProfile({ mode: "command" });
    const chatProfile = resolveEndpointingProfile({ mode: "conversation" });
    expect(cmdProfile.shortHangoverMs).toBeLessThan(chatProfile.shortHangoverMs);
    expect(cmdProfile.longHangoverMs).toBeLessThan(chatProfile.longHangoverMs);
    expect(VOICE_ENDPOINTING_PROFILES.command.shortHangoverMs).toBe(650);
    expect(VOICE_ENDPOINTING_PROFILES.conversation.shortHangoverMs).toBe(900);

    const ctrl = new FridayVoiceController(TEST_SETTINGS);
    expect(ctrl.getVoiceMode()).toBe("command");
    ctrl.setVoiceMode("conversation");
    expect(ctrl.getVoiceMode()).toBe("conversation");
    expect(ctrl.getSnapshot().voiceMode).toBe("conversation");

    const clock = new VoiceTurnClock("turn-cap");
    clock.setMetadata({ voiceMode: "command" });
    clock.mark("firstAudioFrame", 100);
    clock.mark("firstSpeechDetected", 160);
    clock.mark("speechEnd", 1100);
    clock.mark("speechEndpointDetected", 1400);
    clock.mark("sttRequestSent", 1410);
    clock.mark("finalTranscript", 1810);
    const summary = clock.finish("native_local");
    expect(summary.voiceMode).toBe("command");
    expect(summary.clocks.endpointLatencyMs).toBe(300);
    expect(summary.clocks.sttLatencyMs).toBe(400);
  });

  it("Stage C: opens Chrome and creates 5 ordered tabs (YouTube, Spotify, Google, Gmail, Drive) with verification", async () => {
    const launchSpy = vi
      .spyOn(desktopBridge, "localLaunchApp")
      .mockResolvedValue({ ok: true, message: "Launched Chrome." } as never);
    const urlSpy = vi
      .spyOn(desktopBridge, "localOpenUrl")
      .mockResolvedValue({ ok: true, message: "Opened URL." } as never);

    const ctrl = new FridayVoiceController(TEST_SETTINGS);
    await ctrl.handleTranscript("Open Chrome and create five tabs for YouTube, Spotify, Google, Gmail, and Drive");

    expect(launchSpy).toHaveBeenCalledWith("Chrome");
    expect(urlSpy.mock.calls.map((c) => c[0])).toEqual([
      "https://www.youtube.com",
      "https://open.spotify.com",
      "https://www.google.com",
      "https://mail.google.com",
      "https://drive.google.com",
    ]);
    expect(ctrl.getSnapshot().state).toBe("completed");
    expect(ctrl.getSnapshot().action?.verified).toBe(true);
    expect(ctrl.getSnapshot().action?.steps?.every((s) => s.status === "done")).toBe(true);
  });

  it("Stage C: closes apps natively via localCloseApp and reports Spotify track/queue limitations honestly", async () => {
    const closeSpy = vi
      .spyOn(desktopBridge, "localCloseApp")
      .mockResolvedValue({ ok: true, status: "closed", message: "Closed Notepad.", totalMs: 8 } as never);
    const launchSpy = vi
      .spyOn(desktopBridge, "localLaunchApp")
      .mockResolvedValue({ ok: true, message: "Launched Spotify." } as never);

    const ctrl = new FridayVoiceController(TEST_SETTINGS);
    await ctrl.handleTranscript("Close Notepad");
    expect(closeSpy).toHaveBeenCalledWith("Notepad");
    expect(ctrl.getSnapshot().state).toBe("completed");

    await ctrl.handleTranscript("Open Spotify, play Bohemian Rhapsody, then add Starboy to the queue");
    expect(launchSpy).toHaveBeenCalledWith("Spotify");
    expect(ctrl.getSnapshot().action?.verified).toBe(false);
    // Natural, honest everyday response (no developer/API jargon leaked to user)
    expect(ctrl.getSnapshot().responseText).toContain("Spotify is open");
    expect(ctrl.getSnapshot().responseText).not.toMatch(/\b(?:API|adapter|protocol|endpoint)\b/i);
    expect(ctrl.getSnapshot().action?.steps?.map((s) => s.status)).toEqual(["done", "skipped", "skipped"]);
  });

  it("Stage D: orchestrates mixed local + Personal OS commands and pauses cleanly for risky confirmations", async () => {
    const launchSpy = vi
      .spyOn(desktopBridge, "localLaunchApp")
      .mockResolvedValue({ ok: true, message: "Launched Chrome." } as never);
    const muteSpy = vi.spyOn(desktopBridge, "setSystemMute").mockResolvedValue(undefined as never);
    const postSpy = vi
      .spyOn(desktopBridge, "aoiPost")
      .mockResolvedValueOnce({ ok: true, handled: true, summary: "Reminder created for tomorrow at 08:00." })
      .mockResolvedValueOnce({
        ok: true,
        handled: true,
        requires_confirmation: true,
        confirmation_token: "tok-cross-99",
        summary: "Archive 3 completed tasks?",
      });

    const ctrl = new FridayVoiceController(TEST_SETTINGS);
    await ctrl.handleTranscript("Open Chrome and create a reminder tomorrow at 8");
    expect(launchSpy).toHaveBeenCalledWith("Chrome", undefined);
    expect(postSpy).toHaveBeenCalledWith(
      "/api/os/nl",
      expect.objectContaining({ text: "create a reminder tomorrow at 8" }),
    );
    expect(ctrl.getSnapshot().state).toBe("completed");
    expect(ctrl.getSnapshot().action?.steps?.map((s) => s.status)).toEqual(["done", "done"]);

    // Mixed command where step 1 (local mute) completes and step 2 (archive completed tasks) requires confirmation
    await ctrl.handleTranscript("Mute the volume and archive completed tasks");
    expect(muteSpy).toHaveBeenCalledWith(true);
    expect(ctrl.getSnapshot().state).toBe("awaiting_confirmation");
    expect(ctrl.getSnapshot().action?.pendingConfirmation).toBe(true);
    expect(ctrl.getSnapshot().action?.steps?.map((s) => s.status)).toEqual(["done", "pending"]);
  });

  it("Phase 9: routes spoken multi-turn clarification follow-up ('Sore aja') deterministically back to canonical /api/os/nl", async () => {
    const postSpy = vi
      .spyOn(desktopBridge, "aoiPost")
      .mockResolvedValueOnce({
        ok: true,
        handled: true,
        needs_clarification: true,
        clarification_question: "Jam berapa pengingatnya?",
      })
      .mockResolvedValueOnce({
        ok: true,
        handled: true,
        summary: "Sip, sudah disimpan: Bayar listrik (16:00 WIB).",
      });

    const ctrl = new FridayVoiceController(TEST_SETTINGS);
    await ctrl.handleTranscript("Ingetin gw bayar listrik besok");
    expect(ctrl.getSnapshot().state).toBe("clarifying");
    expect(ctrl.getSnapshot().clarificationReason).toBe("Jam berapa pengingatnya?");

    // Follow-up spoken reply routes directly back to /api/os/nl (NOT generic LLM chat!)
    await ctrl.handleTranscript("Sore aja");
    expect(postSpy).toHaveBeenLastCalledWith(
      "/api/os/nl",
      expect.objectContaining({ text: "Sore aja", client_surface: "desktop_voice" }),
    );
    expect(ctrl.getSnapshot().state).toBe("completed");
  });
});
