import { describe, expect, it } from "vitest";
import {
  classifyIntentExecutionClass,
  DEFAULT_MINISKYDIVE_FLAGS,
  detectExplicitCancellation,
  detectMidTurnCorrection,
  extractRemainingClauseAfterEarlyAction,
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
    expect(DEFAULT_MINISKYDIVE_FLAGS.streamingEnabled).toBe(false);
    expect(DEFAULT_MINISKYDIVE_FLAGS.earlyExecutionEnabled).toBe(false);
    expect(DEFAULT_MINISKYDIVE_FLAGS.computerUseEnabled).toBe(false);
    expect(DEFAULT_MINISKYDIVE_FLAGS.notchEnabled).toBe(false);
    expect(DEFAULT_MINISKYDIVE_FLAGS.nocaExecutionEnabled).toBe(false);
  });

  it("maps every real voice snapshot and error condition across all 19 Notch states", () => {
    expect(mapVoiceSnapshotToNotchState({ state: "idle", partialTranscript: "", errorText: null })).toBe("idle");
    expect(mapVoiceSnapshotToNotchState({ state: "initializing_mic", partialTranscript: "", errorText: null })).toBe("initializing_mic");
    expect(mapVoiceSnapshotToNotchState({ state: "idle", partialTranscript: "", errorText: null, wakeActive: true })).toBe("wake_listening");
    expect(mapVoiceSnapshotToNotchState({ state: "wake_detected", partialTranscript: "", errorText: null })).toBe("wake_detected");
    expect(mapVoiceSnapshotToNotchState({ state: "listening", partialTranscript: "", errorText: null })).toBe("listening");
    expect(mapVoiceSnapshotToNotchState({ state: "speech_detected", partialTranscript: "", errorText: null })).toBe("speech_detected");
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
    expect(mapVoiceSnapshotToNotchState({ state: "error", partialTranscript: "", errorText: "Voice provider unavailable" })).toBe("asr_unavailable");
    expect(mapVoiceSnapshotToNotchState({ state: "error", partialTranscript: "", errorText: "network offline" })).toBe("connection_unavailable");
    expect(mapVoiceSnapshotToNotchState({ state: "idle", partialTranscript: "", errorText: null, privacyPaused: true })).toBe("game_mode_paused");
    expect(mapVoiceSnapshotToNotchState({ state: "listening", partialTranscript: "", errorText: null, globallyMuted: true })).toBe("globally_muted");
  });

  it("enforces partial stability gate, execution ledger deduplication, compound remainder & correction", () => {
    const earlyFlags = {
      ...DEFAULT_MINISKYDIVE_FLAGS,
      enabled: true,
      voiceEnabled: true,
      streamingEnabled: true,
      earlyExecutionEnabled: true,
    };
    const coord = new SpeculativeTurnCoordinator();
    coord.startSession("sess-1");

    // Disabled flags do nothing
    expect(
      coord.handleUtterance("Hey Friday, open Chrome.", { flags: DEFAULT_MINISKYDIVE_FLAGS, isPartial: true }).action,
    ).toBe("ignore");

    // Single transient partial waits for stability
    const cand = coord.handleUtterance("Open Chrome", { flags: earlyFlags, isPartial: true, sessionId: "sess-1" });
    expect(cand.action).toBe("ignore");
    expect(cand.lifecycleState).toBe("candidate");
    expect(cand.reason).toBe("awaiting_partial_stability");

    // Second stable partial OR continuation clause ("and search...") dispatches Class A immediately
    const first = coord.handleUtterance("Open Chrome and search for the latest Ryzen", {
      flags: earlyFlags,
      isPartial: true,
      sessionId: "sess-1",
    });
    expect(first.action).toBe("execute");
    expect(first.executionClass).toBe("A_safe_reversible");
    expect(first.command?.target).toBe("Google Chrome");
    expect(first.notchState).toBe("executing_action");

    // Final compound utterance suppresses duplicate Chrome launch & extracts search remainder
    const full = "Open Chrome and search for the latest Ryzen processor benchmarks.";
    const dup = coord.handleUtterance(full, { flags: earlyFlags, isPartial: false, sessionId: "sess-1" });
    expect(dup.action).toBe("ignore");
    expect(dup.reason).toBe("duplicate_speculative_suppressed");
    expect(extractRemainingClauseAfterEarlyAction(full, "open_app:google chrome")).toBe(
      "search for the latest Ryzen processor benchmarks",
    );

    // Acceptance scenario correction: "Actually, wait. Use Firefox instead."
    const corr = coord.handleUtterance("Actually, wait. Use Firefox instead.", {
      flags: earlyFlags,
      isPartial: false,
      sessionId: "sess-1",
    });
    expect(corr.action).toBe("supersede");
    expect(corr.command?.target).toBe("Mozilla Firefox");
    expect(corr.generation).toBeGreaterThan(first.generation);

    // Ledger records supersession cleanly
    const ledger = coord.getLedger();
    expect(ledger.length).toBe(2);
    expect(ledger[0].lifecycleState).toBe("superseded");
    expect(ledger[0].supersededBy).toBe(ledger[1].intentId);

    // Explicit cancellations & Class B/C safety guards
    expect(detectExplicitCancellation("Wait, don't do that.")).toBe(true);
    expect(detectExplicitCancellation("Actually, never mind.")).toBe(true);
    expect(classifyIntentExecutionClass("Delete all files")).toBe("C_consequential");
    expect(classifyIntentExecutionClass("Open that")).toBe("B_ambiguous");
    expect(matchSpeculativeFastPath("delete Chrome")).toBeNull();
    expect(matchSpeculativeFastPath("jangan buka Chrome")).toBeNull();
    expect(detectMidTurnCorrection("Tunggu, bukan Chrome, buka Spotify").replacement?.target).toBe("Spotify");

    const cancelRes = coord.handleUtterance("Cancel that.", { flags: earlyFlags, isPartial: false, sessionId: "sess-1" });
    expect(cancelRes.action).toBe("cancel");
    expect(cancelRes.lifecycleState).toBe("cancelled");
  });

  it("gates local wake-word hits with cooldown, sensitivity, and mic disable", () => {
    const gate = new LocalWakeWordGate({ enabled: true, micEnabled: true, cooldownMs: 2500, sensitivity: 0.7 });
    const h1 = gate.evaluate("Hey Friday, open Chrome.", 1000, 0.9);
    expect(h1.matched).toBe(true);
    expect(h1.remainder).toBe("open chrome");

    // Normal conversation mentioning bare "Friday" does NOT trigger default "hey friday" phrase
    expect(gate.evaluate("I have a meeting on Friday afternoon", 5000, 0.95).matched).toBe(false);
    expect(gate.evaluate("Hey Friday open Chrome", 1800, 0.95).reason).toBe("cooldown_active");
    expect(gate.evaluate("Hey Friday", 5000, 0.4).reason).toBe("below_sensitivity");

    const off = new LocalWakeWordGate({ enabled: true, micEnabled: false });
    expect(off.evaluate("Hey Friday", 1000, 0.99).reason).toBe("mic_disabled");
  });
});
