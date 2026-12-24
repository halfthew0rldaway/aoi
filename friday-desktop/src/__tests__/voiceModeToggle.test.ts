import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AdaptiveAudioCapture } from "../lib/audioPipeline";
import { desktopBridge } from "../lib/bridge";
import { FridayVoiceController, normalizeVoiceMode } from "../lib/voiceController";
import { evaluateVoiceDecision } from "../lib/voiceDecisionGate";
import type { DesktopSettings } from "../types";

function makeSettings(overrides: Partial<DesktopSettings> = {}): DesktopSettings {
  return {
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
    ...overrides,
  } as unknown as DesktopSettings;
}

describe("Functional Cmd | Chat Mode Toggle — Runtime Behavior & Persistence", () => {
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

  it("defaults to Command Mode for new/invalid saved settings and restores persisted Conversation Mode on restart", () => {
    expect(normalizeVoiceMode(undefined)).toBe("command");
    expect(normalizeVoiceMode("broken_mode")).toBe("command");
    expect(normalizeVoiceMode("chat")).toBe("conversation");
    expect(normalizeVoiceMode("conversation")).toBe("conversation");

    const freshCtrl = new FridayVoiceController(makeSettings());
    expect(freshCtrl.getVoiceMode()).toBe("command");
    expect(freshCtrl.getSnapshot().voiceMode).toBe("command");

    const restoredCtrl = new FridayVoiceController(makeSettings({ voiceMode: "conversation" }));
    expect(restoredCtrl.getVoiceMode()).toBe("conversation");
    expect(restoredCtrl.getSnapshot().voiceMode).toBe("conversation");
    expect(restoredCtrl.getActiveEndpointingProfile()).toMatchObject({
      preRollMs: 360,
      shortHangoverMs: 900,
      longHangoverMs: 1400,
    });
  });

  it("live-reconfigures the active AdaptiveAudioCapture endpointing profile during listening without dropping capture", () => {
    const ctrl = new FridayVoiceController(makeSettings({ voiceMode: "command" }));
    const liveCapture = new AdaptiveAudioCapture({
      onLevel: () => {},
      onSpeechEnd: () => {},
      onError: () => {},
    });
    // Attach an active capture session simulating live listening
    (ctrl as unknown as { capture: AdaptiveAudioCapture | null }).capture = liveCapture;
    expect(ctrl.getActiveEndpointingProfile()).toMatchObject({
      preRollMs: 320,
      shortHangoverMs: 650,
      longHangoverMs: 950,
    });

    // Switch Cmd -> Chat while actively listening
    ctrl.setVoiceMode("conversation");
    expect(liveCapture.getMode()).toBe("conversation");
    expect(ctrl.getActiveEndpointingProfile()).toMatchObject({
      preRollMs: 360,
      shortHangoverMs: 900,
      longHangoverMs: 1400,
    });
    // Same capture instance preserved (no duplicate mic session created!)
    expect((ctrl as unknown as { capture: AdaptiveAudioCapture | null }).capture).toBe(liveCapture);

    // Switch Chat -> Cmd while actively listening
    ctrl.setVoiceMode("command");
    expect(liveCapture.getMode()).toBe("command");
    expect(ctrl.getActiveEndpointingProfile()).toMatchObject({
      preRollMs: 320,
      shortHangoverMs: 650,
      longHangoverMs: 950,
    });
  });

  it("changes VoiceDecisionGate routing policy between Command Mode and Conversation Mode", () => {
    const reflectiveUtterance = "I was wondering about my schedule today, what do you think?";
    // Command Mode prioritizes deterministic Personal OS lookup
    expect(evaluateVoiceDecision({ text: reflectiveUtterance, voiceMode: "command" }).route).toBe(
      "deterministic_pos",
    );
    // Conversation Mode prioritizes contextual LLM reasoning for discussion
    expect(evaluateVoiceDecision({ text: reflectiveUtterance, voiceMode: "conversation" }).route).toBe(
      "llm_planner",
    );
    // Explicit imperative commands still work in Conversation Mode when directly requested
    expect(evaluateVoiceDecision({ text: "Open Chrome", voiceMode: "conversation" }).route).toBe(
      "native_local",
    );
  });

  it("preserves executing actions, pending confirmation tokens, and conversation history when switching modes", async () => {
    let resolveLaunch!: (v: { ok: boolean; message: string }) => void;
    vi.spyOn(desktopBridge, "localLaunchApp").mockReturnValueOnce(
      new Promise((r) => {
        resolveLaunch = r;
      }) as never,
    );

    const ctrl = new FridayVoiceController(makeSettings({ voiceMode: "command" }));
    (ctrl as unknown as { activeThreadId: string | null }).activeThreadId = "thr-shared-42";
    (ctrl as unknown as { pendingConfirmationToken: string | null }).pendingConfirmationToken = "tok-keep-1";

    const runPromise = ctrl.handleTranscript("Open Chrome");
    await Promise.resolve();

    // Switch modes mid-execution -> must NOT cancel or corrupt active action or lose thread/token
    ctrl.setVoiceMode("conversation");
    expect(ctrl.getVoiceMode()).toBe("conversation");
    expect((ctrl as unknown as { activeThreadId: string | null }).activeThreadId).toBe("thr-shared-42");
    expect((ctrl as unknown as { pendingConfirmationToken: string | null }).pendingConfirmationToken).toBe(
      "tok-keep-1",
    );

    resolveLaunch({ ok: true, message: "Launched Chrome." });
    await runPromise;
    expect(ctrl.getSnapshot().state).toBe("completed");
    expect(ctrl.getSnapshot().action?.verified).toBe(true);
  });
});
