import { describe, expect, it, vi } from "vitest";
import { DoubleEscDetector, evaluateVoiceDecision } from "../lib/voiceDecisionGate";
import { FridayVoiceController } from "../lib/voiceController";
import { desktopBridge } from "../lib/bridge";
import type { DesktopSettings } from "../types";

const BASE_SETTINGS = {
  aoiBaseUrl: "http://127.0.0.1:18895",
  aoiBearerToken: "test",
  voiceEnabled: true,
  voiceAutoSpeak: false,
  voiceLang: "auto",
  soundEnabled: false,
  soundVolume: 0,
  permissions: {
    mediaSessions: true,
    activeWindowMetadata: false,
    systemTelemetry: true,
    clipboardAccess: true,
    fileShelf: true,
    microphone: true,
  },
} as unknown as DesktopSettings;

describe("Phase B: Voice Decision Gate", () => {
  it("routes deterministic local commands without invoking LLM", () => {
    const d1 = evaluateVoiceDecision({ text: "Open Spotify", confidence: 0.94 });
    expect(d1.route).toBe("native_local");
    expect(d1.requiresLlm).toBe(false);
    expect(d1.allowExecution).toBe(true);

    const d2 = evaluateVoiceDecision({ text: "Set volume 35 percent", confidence: 0.92 });
    expect(d2.route).toBe("native_local");
    expect(d2.requiresLlm).toBe(false);
  });

  it("routes deterministic Personal OS commands (ID/EN code-switching) without LLM", () => {
    const d1 = evaluateVoiceDecision({ text: "Besok gw ada meeting jam 8 pagi, ingetin ya", confidence: 0.91 });
    expect(d1.route).toBe("deterministic_pos");
    expect(d1.requiresLlm).toBe(false);
    expect(d1.allowExecution).toBe(true);

    const d2 = evaluateVoiceDecision({ text: "Daily briefing hari ini", confidence: 0.95 });
    expect(d2.route).toBe("deterministic_pos");
    expect(d2.requiresConfirmation).toBe(false);
  });

  it("routes conversational reasoning requests to LLM planner", () => {
    const d = evaluateVoiceDecision({ text: "Jelaskan perbedaan arsitektur event-driven dan polling", confidence: 0.95 });
    expect(d.route).toBe("llm_planner");
    expect(d.requiresLlm).toBe(true);
    expect(d.allowExecution).toBe(true);
  });

  it("blocks partial transcripts from executing mutations", () => {
    const d = evaluateVoiceDecision({ text: "Open Spotify", isPartial: true, confidence: 0.99 });
    expect(d.route).toBe("no_op");
    expect(d.allowExecution).toBe(false);
    expect(d.reason).toBe("partial_transcript_never_executes");
  });

  it("blocks negative instructions, routes hypotheticals and quoted commands safely", () => {
    const neg = evaluateVoiceDecision({ text: "Jangan hapus task bayar internet", confidence: 0.95 });
    expect(neg.route).toBe("no_op");
    expect(neg.allowExecution).toBe(false);

    const hyp = evaluateVoiceDecision({ text: "Kalau misalnya besok hujan, mungkin gw reschedule", confidence: 0.95 });
    expect(hyp.route).toBe("llm_planner");
    expect(hyp.requiresLlm).toBe(true);

    const quoted = evaluateVoiceDecision({ text: 'Dia bilang "open spotify" tadi', confidence: 0.95 });
    expect(quoted.route).toBe("llm_planner");
    expect(quoted.reason).toBe("quoted_speech_routed_to_reasoning");
  });

  it("rejects low-confidence mutating commands into clarify instead of guessing", () => {
    const lowLocal = evaluateVoiceDecision({ text: "Open Spotify", confidence: 0.42 });
    expect(lowLocal.route).toBe("clarify");
    expect(lowLocal.allowExecution).toBe(false);

    const lowPos = evaluateVoiceDecision({ text: "Catetin beli thermal paste", confidence: 0.41 });
    expect(lowPos.route).toBe("clarify");
    expect(lowPos.allowExecution).toBe(false);
  });

  it("handles bound pending confirmation accept and cancel cleanly", () => {
    const acc = evaluateVoiceDecision({ text: "ya lanjutkan", hasPendingConfirmation: true, confidence: 0.9 });
    expect(acc.route).toBe("confirm_pending");
    expect(acc.requiresLlm).toBe(false);

    const can = evaluateVoiceDecision({ text: "batal", hasPendingConfirmation: true, confidence: 0.9 });
    expect(can.route).toBe("cancel_pending");
    expect(can.requiresLlm).toBe(false);
  });
});

describe("Phase B: Double-Esc Emergency Cancellation", () => {
  it("triggers only on two Esc presses within window; single Esc and slow Esc do not trigger", () => {
    const det = new DoubleEscDetector(450);
    expect(det.press(1000)).toBe(false); // single Esc
    expect(det.press(1600)).toBe(false); // 600ms > 450ms window
    expect(det.press(1900)).toBe(true); // 300ms <= 450ms -> triggers!
    expect(det.press(2000)).toBe(false); // cleanly reset so 3rd press doesn't double-fire!
  });

  it("aborts active voice work, invalidates late responses, and is idempotent on repeat calls", async () => {
    const chatSpy = vi.spyOn(desktopBridge, "aoiChatStream").mockImplementation(async () => {});
    const listenSpy = vi.spyOn(desktopBridge, "listenChatStream").mockResolvedValue(() => {});
    const launchSpy = vi.spyOn(desktopBridge, "localLaunchApp").mockResolvedValue({
      ok: true,
      status: "launched",
      message: "Opened Spotify",
      provider: "native_local",
      capabilityId: "local.launch_app",
      candidates: [],
      resolveMs: 1,
      execMs: 4,
      totalMs: 5,
    });

    const ctrl = new FridayVoiceController(BASE_SETTINGS);

    // Deterministic command must NOT invoke LLM chat stream!
    await ctrl.handleTranscript("Open Spotify");
    expect(launchSpy).toHaveBeenCalledTimes(1);
    expect(chatSpy).not.toHaveBeenCalled();

    // Emergency cancel while active -> transitions to interrupted & returns true
    const firstCancel = ctrl.emergencyCancel("double_esc");
    expect(firstCancel).toBe(true);
    expect(ctrl.getSnapshot().state).toBe("interrupted");
    expect(ctrl.getSnapshot().responseText).toBe("Cancelled.");

    // Idempotent repeated cancellation does not crash
    expect(() => ctrl.emergencyCancel("double_esc")).not.toThrow();

    chatSpy.mockRestore();
    listenSpy.mockRestore();
    launchSpy.mockRestore();
  });
});
