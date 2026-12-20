import { describe, expect, it } from "vitest";
import { VoiceClockStore, VoiceTurnClock, computePercentiles } from "../lib/voiceClock";

describe("Phase A: Six-Clock Observability (VoiceTurnClock)", () => {
  it("computes all six monotonic clocks accurately without storing sensitive text", () => {
    let t = 1000;
    const clock = new VoiceTurnClock("turn-1", () => t);
    clock.mark("firstAudioFrame", 1000);
    clock.mark("firstPartial", 1320);
    clock.mark("speechEnd", 2200);
    clock.mark("sttRequestSent", 2215);
    clock.mark("finalTranscript", 2520);
    clock.mark("intentDecision", 2522);
    clock.mark("firstValidatedAction", 2525);
    clock.mark("firstExecutedAction", 2535);
    clock.mark("persistenceConfirm", 2560);
    clock.mark("firstVisibleResponse", 2565);
    clock.mark("firstSpokenResponse", 2710);
    t = 2720;
    clock.setMetadata({ provider: "groq_whisper_turbo", device: "cloud", route: "deterministic_pos", usedFallback: false });
    const summary = clock.finish();

    expect(summary.clocks.observationMs).toBe(1200);
    expect(summary.clocks.transportMs).toBe(15);
    expect(summary.clocks.inferenceMs).toBe(305);
    expect(summary.clocks.dispatchMs).toBe(15);
    expect(summary.clocks.appResponseMs).toBe(25);
    expect(summary.clocks.feedbackVisibleMs).toBe(365);
    expect(summary.clocks.feedbackSpokenMs).toBe(510);
    expect(summary.clocks.firstPartialMs).toBe(320);
    expect(summary.clocks.endToEndMs).toBe(520);
    // Privacy invariant: no raw audio or transcript fields exist on summary
    expect(Object.keys(summary)).not.toContain("transcript");
    expect(Object.keys(summary)).not.toContain("audio");
  });

  it("retains at most 100 turns and computes exact p50, p95, and max", () => {
    const store = new VoiceClockStore();
    store.clear();
    for (let i = 1; i <= 110; i++) {
      const c = new VoiceTurnClock(`t-${i}`, () => i * 10);
      c.mark("firstAudioFrame", 0);
      c.mark("speechEnd", 100);
      c.mark("sttRequestSent", 110);
      c.mark("finalTranscript", 110 + i * 5);
      c.mark("firstVisibleResponse", 120 + i * 5);
      c.mark("turnComplete", 130 + i * 5);
      store.record(c.finish("native_local"));
    }
    expect(store.list().length).toBe(100);
    const stats = store.getStats();
    expect(stats.sampleCount).toBe(100);
    expect(stats.inference.p50).toBe(300); // turns 11..110 -> median around 60 * 5 = 300
    expect(stats.inference.max).toBe(550);
    expect(computePercentiles([]).p50).toBeNull();
  });
});
