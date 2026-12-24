import { describe, expect, it } from "vitest";
import {
  DEFAULT_MINISKYDIVE_FLAGS,
  detectMidTurnCorrection,
  LocalWakeWordGate,
  mapVoiceSnapshotToNotchState,
  matchSpeculativeFastPath,
  SpeculativeTurnCoordinator,
} from "../lib/miniskydiveAdapter";

describe("miniskydiveAdapter", () => {
  it("defaults every feature flag to false", () => {
    expect(DEFAULT_MINISKYDIVE_FLAGS.enabled).toBe(false);
    expect(DEFAULT_MINISKYDIVE_FLAGS.voiceEnabled).toBe(false);
    expect(DEFAULT_MINISKYDIVE_FLAGS.wakewordEnabled).toBe(false);
    expect(DEFAULT_MINISKYDIVE_FLAGS.computerUseEnabled).toBe(false);
    expect(DEFAULT_MINISKYDIVE_FLAGS.notchEnabled).toBe(false);
    expect(DEFAULT_MINISKYDIVE_FLAGS.nocaExecutionEnabled).toBe(false);
  });

  it("maps every real voice snapshot and error condition across all 15 Notch states", () => {
    expect(mapVoiceSnapshotToNotchState({ state: "idle", partialTranscript: "", errorText: null })).toBe("idle");
    expect(mapVoiceSnapshotToNotchState({ state: "wake_detected", partialTranscript: "", errorText: null })).toBe("wake_detected");
    expect(mapVoiceSnapshotToNotchState({ state: "listening", partialTranscript: "", errorText: null })).toBe("listening");
    expect(mapVoiceSnapshotToNotchState({ state: "listening", partialTranscript: "open chr", errorText: null })).toBe("partial_transcription");
    expect(mapVoiceSnapshotToNotchState({ state: "understanding", partialTranscript: "", errorText: null })).toBe("understanding_intent");
    expect(mapVoiceSnapshotToNotchState({ state: "thinking", partialTranscript: "", errorText: null })).toBe("thinking");
    expect(mapVoiceSnapshotToNotchState({ state: "executing", partialTranscript: "", errorText: null })).toBe("executing_action");
    expect(mapVoiceSnapshotToNotchState({ state: "executing", partialTranscript: "", errorText: null }, { observing: true })).toBe("observing_verifying");
    expect(mapVoiceSnapshotToNotchState({ state: "speaking", partialTranscript: "", errorText: null })).toBe("speaking");
    expect(mapVoiceSnapshotToNotchState({ state: "interrupted", partialTranscript: "", errorText: null })).toBe("interrupted");
    expect(mapVoiceSnapshotToNotchState({ state: "awaiting_confirmation", partialTranscript: "", errorText: null })).toBe("awaiting_confirmation");
    expect(mapVoiceSnapshotToNotchState({ state: "completed", partialTranscript: "", errorText: null })).toBe("completed");
    expect(mapVoiceSnapshotToNotchState({ state: "error", partialTranscript: "", errorText: "boom" })).toBe("failed");
    expect(mapVoiceSnapshotToNotchState({ state: "error", partialTranscript: "", errorText: "microphone denied" })).toBe("mic_unavailable");
    expect(mapVoiceSnapshotToNotchState({ state: "error", partialTranscript: "", errorText: "network offline" })).toBe("connection_unavailable");
  });

  it("handles 'Friday, open Chrome' then 'Wait, not Chrome. Open VS Code.' cleanly", () => {
    const enabledFlags = { ...DEFAULT_MINISKYDIVE_FLAGS, enabled: true, voiceEnabled: true };
    const coord = new SpeculativeTurnCoordinator();

    // Disabled flags do nothing
    expect(
      coord.handleUtterance("Friday, open Chrome.", { flags: DEFAULT_MINISKYDIVE_FLAGS, isPartial: true }).action,
    ).toBe("ignore");

    // Partial fast path opens Chrome immediately without LLM wait
    const first = coord.handleUtterance("Friday, open Chrome", { flags: enabledFlags, isPartial: true });
    expect(first.action).toBe("execute");
    expect(first.command?.target).toBe("Google Chrome");
    expect(first.notchState).toBe("executing_action");

    // Duplicate partial for same command suppressed
    const dup = coord.handleUtterance("Friday, open Chrome please", { flags: enabledFlags, isPartial: false });
    expect(dup.action).toBe("ignore");
    expect(dup.reason).toBe("duplicate_speculative_suppressed");

    // Mid-turn correction supersedes Chrome and launches VS Code
    const corr = coord.handleUtterance("Wait, not Chrome. Open VS Code.", { flags: enabledFlags, isPartial: false });
    expect(corr.action).toBe("supersede");
    expect(corr.cancelledTarget?.toLowerCase()).toBe("chrome");
    expect(corr.command?.target).toBe("Visual Studio Code");
    expect(corr.generation).toBeGreaterThan(first.generation);

    // Indonesian negation & destructive commands never trigger speculative execution
    expect(matchSpeculativeFastPath("jangan buka Chrome")).toBeNull();
    expect(matchSpeculativeFastPath("delete Chrome")).toBeNull();
    expect(detectMidTurnCorrection("Tunggu, bukan Chrome, buka Spotify").replacement?.target).toBe("Spotify");

    const intr = coord.interrupt();
    expect(intr.cancelledTarget).toBe("Visual Studio Code");
  });

  it("gates local wake-word hits with cooldown, sensitivity, and mic disable", () => {
    const gate = new LocalWakeWordGate({ enabled: true, micEnabled: true, cooldownMs: 2500, sensitivity: 0.7 });
    const h1 = gate.evaluate("Hey Friday, open Chrome.", 1000, 0.9);
    expect(h1.matched).toBe(true);
    expect(h1.remainder).toBe("open chrome");

    expect(gate.evaluate("Hey Friday open Chrome", 1800, 0.95).reason).toBe("cooldown_active");
    expect(gate.evaluate("Friday", 5000, 0.4).reason).toBe("below_sensitivity");

    const off = new LocalWakeWordGate({ enabled: true, micEnabled: false });
    expect(off.evaluate("Hey Friday", 1000, 0.99).reason).toBe("mic_disabled");
  });
});
