import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  VoicePlaybackController,
  type SynthesizedAudioResult,
} from "@/components/chat/voice-playback-controller";

class FakeAudioElement {
  static instances: FakeAudioElement[] = [];
  static activePlayingCount = 0;
  static maxConcurrentPlaying = 0;

  src: string;
  playing = false;
  paused = true;
  onended: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onpause: (() => void) | null = null;

  constructor(src: string) {
    this.src = src;
    FakeAudioElement.instances.push(this);
  }

  play(): Promise<void> {
    this.playing = true;
    this.paused = false;
    FakeAudioElement.activePlayingCount += 1;
    FakeAudioElement.maxConcurrentPlaying = Math.max(
      FakeAudioElement.maxConcurrentPlaying,
      FakeAudioElement.activePlayingCount,
    );
    return Promise.resolve();
  }

  pause(): void {
    if (this.playing) {
      this.playing = false;
      this.paused = true;
      FakeAudioElement.activePlayingCount = Math.max(
        0,
        FakeAudioElement.activePlayingCount - 1,
      );
    }
  }

  removeAttribute(attr: string): void {
    if (attr === "src") {
      this.src = "";
      this.onerror?.();
    }
  }

  load(): void {
    // no-op
  }

  finishNaturally(): void {
    this.pause();
    this.onended?.();
  }

  failPlayback(): void {
    this.pause();
    this.onerror?.();
  }
}

describe("VoicePlaybackController — Unified Gemini Aoede identity & zero-fallback invariants", () => {
  const createdUrls: string[] = [];
  const revokedUrls: string[] = [];
  let synthSpokenCount = 0;

  beforeEach(() => {
    FakeAudioElement.instances = [];
    FakeAudioElement.activePlayingCount = 0;
    FakeAudioElement.maxConcurrentPlaying = 0;
    createdUrls.length = 0;
    revokedUrls.length = 0;
    synthSpokenCount = 0;

    vi.stubGlobal("Audio", FakeAudioElement);
    Object.defineProperty(window, "speechSynthesis", {
      configurable: true,
      value: {
        speak: () => {
          synthSpokenCount += 1;
        },
        cancel: () => {},
        getVoices: () => [],
      },
    });
    vi.spyOn(URL, "createObjectURL").mockImplementation(() => {
      const url = `blob:test-${createdUrls.length + 1}`;
      createdUrls.push(url);
      return url;
    });
    vi.spyOn(URL, "revokeObjectURL").mockImplementation((u: string) => {
      revokedUrls.push(u);
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  const makeBlob = () => new Blob(["RIFFfake-aoede-wav"], { type: "audio/wav" });

  it("1. always requests gemini:Aoede en-GB and completes cleanly with zero resource leaks", async () => {
    const states: string[] = [];
    const requested: Array<{ voice_id: string; lang: string }> = [];
    const onComplete = vi.fn();
    const ctrl = new VoicePlaybackController({
      synthesize: async (_text, opts) => {
        requested.push({ voice_id: opts.voice_id, lang: opts.lang });
        return { blob: makeBlob(), engine: "gemini", voiceId: "gemini:Aoede" };
      },
      onStateChange: (s) => states.push(s),
    });

    const p = ctrl.playResponse({
      text: "Good evening. Everything is running smoothly.",
      responseId: "resp-1",
      lang: "en-US",
      voiceId: "gemini:Kore",
      rate: 1.0,
      onComplete,
    });

    await vi.waitFor(() => expect(FakeAudioElement.instances).toHaveLength(1));
    expect(requested).toEqual([{ voice_id: "gemini:Aoede", lang: "en-GB" }]);
    expect(ctrl.getState()).toBe("PLAYING");
    expect(FakeAudioElement.maxConcurrentPlaying).toBe(1);

    FakeAudioElement.instances[0].finishNaturally();
    await p;

    expect(onComplete).toHaveBeenCalledTimes(1);
    expect(ctrl.getState()).toBe("IDLE");
    expect(ctrl.getActiveSourceCount()).toBe(0);
    expect(revokedUrls).toEqual(createdUrls);
    expect(synthSpokenCount).toBe(0);
    expect(states).toContain("GENERATING");
    expect(states).toContain("PLAYING");
    expect(states).toContain("COMPLETED");
  });

  it("2. two rapid responses supersede cleanly and never overlap", async () => {
    let resolveFirst!: (v: SynthesizedAudioResult) => void;
    let resolveSecond!: (v: SynthesizedAudioResult) => void;
    let callIdx = 0;

    const ctrl = new VoicePlaybackController({
      synthesize: () =>
        new Promise((resolve) => {
          callIdx += 1;
          if (callIdx === 1) resolveFirst = resolve;
          else resolveSecond = resolve;
        }),
    });

    const p1 = ctrl.playResponse({ text: "First response", responseId: "resp-1" });
    const p2 = ctrl.playResponse({ text: "Second response", responseId: "resp-2" });

    resolveFirst({ blob: makeBlob(), engine: "gemini", voiceId: "gemini:Aoede" });
    await p1;
    expect(FakeAudioElement.instances).toHaveLength(0);

    resolveSecond({ blob: makeBlob(), engine: "gemini", voiceId: "gemini:Aoede" });
    await vi.waitFor(() => expect(FakeAudioElement.instances).toHaveLength(1));
    FakeAudioElement.instances[0].finishNaturally();
    await p2;

    expect(FakeAudioElement.maxConcurrentPlaying).toBe(1);
    expect(synthSpokenCount).toBe(0);
  });

  it("3. cross-client playback claim denial prevents duplicate speech when Desktop Notch owns responseId", async () => {
    const synthMock = vi.fn(async () => ({
      blob: makeBlob(),
      engine: "gemini" as const,
      voiceId: "gemini:Aoede",
    }));
    const ctrl = new VoicePlaybackController({
      synthesize: synthMock,
      claimPlayback: async () => ({
        granted: false,
        reason: "already_claimed",
        owner_surface: "desktop_notch",
      }),
    });

    await ctrl.playResponse({
      text: "Already spoken on Desktop Notch.",
      responseId: "shared-resp-99",
    });

    expect(synthMock).not.toHaveBeenCalled();
    expect(FakeAudioElement.instances).toHaveLength(0);
    expect(
      ctrl.getDiagnostics().some((d) => d.eventType === "playback_claim_denied"),
    ).toBe(true);
  });

  it("4. barge-in interrupt cancels immediately and reports barge_in state", async () => {
    const reported: string[] = [];
    const ctrl = new VoicePlaybackController({
      synthesize: async () => ({ blob: makeBlob(), engine: "gemini", voiceId: "gemini:Aoede" }),
      reportPlaybackState: async (p) => {
        reported.push(p.state);
      },
    });

    const p = ctrl.playResponse({ text: "Long reply", responseId: "resp-int" });
    await vi.waitFor(() => expect(FakeAudioElement.instances).toHaveLength(1));

    ctrl.interrupt("user_started_speaking");
    await p;

    expect(FakeAudioElement.activePlayingCount).toBe(0);
    expect(synthSpokenCount).toBe(0);
    expect(ctrl.getState()).toBe("IDLE");
    expect(revokedUrls).toEqual(createdUrls);
    expect(reported).toContain("barge_in");
  });

  it("5. Gemini TTS failure NEVER falls back to browser speechSynthesis and exposes explicit retry", async () => {
    let attempt = 0;
    const errors: Array<{ msg: string; canRetry: boolean }> = [];
    const ctrl = new VoicePlaybackController({
      synthesize: async () => {
        attempt += 1;
        if (attempt === 1) {
          throw new Error("Friday's Gemini Aoede voice service is temporarily rate-limited.");
        }
        return { blob: makeBlob(), engine: "gemini", voiceId: "gemini:Aoede" };
      },
      onError: (msg, canRetry) => errors.push({ msg, canRetry }),
    });

    await ctrl.playResponse({ text: "Failure test", responseId: "fail-1" });

    // CRITICAL: zero browser speech synthesis fallback!
    expect(synthSpokenCount).toBe(0);
    expect(FakeAudioElement.instances).toHaveLength(0);
    expect(ctrl.getState()).toBe("IDLE");
    expect(ctrl.hasRetryableFailure()).toBe(true);
    expect(errors).toHaveLength(1);
    expect(errors[0].canRetry).toBe(true);
    expect(errors[0].msg).toContain("Aoede");

    // Explicit retry succeeds with Gemini Aoede
    const retryP = ctrl.retryLastFailed();
    await vi.waitFor(() => expect(FakeAudioElement.instances).toHaveLength(1));
    FakeAudioElement.instances[0].finishNaturally();
    await retryP;

    expect(ctrl.hasRetryableFailure()).toBe(false);
    expect(synthSpokenCount).toBe(0);
  });

  it("6. switching conversations isolates sessions and stops previous audio", async () => {
    const ctrl = new VoicePlaybackController(
      {
        synthesize: async () => ({ blob: makeBlob(), engine: "gemini", voiceId: "gemini:Aoede" }),
      },
      "thread-A",
    );

    const pA = ctrl.playResponse({
      text: "Thread A speaking",
      responseId: "a-1",
      sessionId: "thread-A",
    });
    await vi.waitFor(() => expect(FakeAudioElement.instances).toHaveLength(1));

    const pB = ctrl.playResponse({
      text: "Thread B speaking",
      responseId: "b-1",
      sessionId: "thread-B",
    });
    await pA;
    await vi.waitFor(() => expect(FakeAudioElement.instances).toHaveLength(2));
    expect(FakeAudioElement.instances[0].paused).toBe(true);
    expect(FakeAudioElement.activePlayingCount).toBe(1);

    FakeAudioElement.instances[1].finishNaturally();
    await pB;
    expect(ctrl.getSessionId()).toBe("thread-B");
  });
});
