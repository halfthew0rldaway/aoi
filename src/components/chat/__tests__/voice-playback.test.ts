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
      // Simulate real browsers firing error on emptied src if handler wasn't detached!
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

class FakeUtterance {
  text: string;
  lang = "en-US";
  rate = 1;
  voice: unknown = null;
  onend: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(text: string) {
    this.text = text;
  }
}

describe("VoicePlaybackController — single-voice concurrency & lifecycle invariants", () => {
  const createdUrls: string[] = [];
  const revokedUrls: string[] = [];
  let synthSpoken: FakeUtterance[] = [];
  let synthCancelCount = 0;

  beforeEach(() => {
    FakeAudioElement.instances = [];
    FakeAudioElement.activePlayingCount = 0;
    FakeAudioElement.maxConcurrentPlaying = 0;
    createdUrls.length = 0;
    revokedUrls.length = 0;
    synthSpoken = [];
    synthCancelCount = 0;

    vi.stubGlobal("Audio", FakeAudioElement);
    vi.stubGlobal("SpeechSynthesisUtterance", FakeUtterance);
    Object.defineProperty(window, "speechSynthesis", {
      configurable: true,
      value: {
        speak: (u: FakeUtterance) => {
          synthSpoken.push(u);
        },
        cancel: () => {
          synthCancelCount += 1;
        },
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

  const makeBlob = () => new Blob(["fake-audio-bytes"], { type: "audio/mpeg" });

  it("1. plays one response cleanly with exact lifecycle and zero resource leaks", async () => {
    const states: string[] = [];
    const onComplete = vi.fn();
    const ctrl = new VoicePlaybackController({
      synthesize: async () => ({ blob: makeBlob(), engine: "gemini", voiceId: "gemini:Kore" }),
      onStateChange: (s) => states.push(s),
    });

    const p = ctrl.playResponse({
      text: "Hello Bleu, everything is green.",
      responseId: "resp-1",
      lang: "en-US",
      voiceId: "gemini:Kore",
      rate: 1.06,
      onComplete,
    });

    await vi.waitFor(() => expect(FakeAudioElement.instances).toHaveLength(1));
    expect(ctrl.getState()).toBe("PLAYING");
    expect(FakeAudioElement.maxConcurrentPlaying).toBe(1);

    FakeAudioElement.instances[0].finishNaturally();
    await p;

    expect(onComplete).toHaveBeenCalledTimes(1);
    expect(ctrl.getState()).toBe("IDLE");
    expect(ctrl.getActiveSourceCount()).toBe(0);
    expect(revokedUrls).toEqual(createdUrls);
    expect(synthSpoken).toHaveLength(0);
    expect(states).toContain("GENERATING");
    expect(states).toContain("PLAYING");
    expect(states).toContain("COMPLETED");
  });

  it("2. two rapid responses supersede cleanly and NEVER overlap or trigger spurious browser fallback", async () => {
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

    const p1 = ctrl.playResponse({
      text: "First response",
      responseId: "resp-1",
      lang: "en-US",
      voiceId: "gemini:Kore",
      rate: 1.06,
    });
    const p2 = ctrl.playResponse({
      text: "Second response",
      responseId: "resp-2",
      lang: "en-US",
      voiceId: "gemini:Kore",
      rate: 1.06,
    });

    // Late first response arrives AFTER second response superseded it
    resolveFirst({ blob: makeBlob(), engine: "gemini", voiceId: "gemini:Kore" });
    await p1;
    expect(FakeAudioElement.instances).toHaveLength(0);

    // Second response arrives and plays exclusively
    resolveSecond({ blob: makeBlob(), engine: "gemini", voiceId: "gemini:Kore" });
    await vi.waitFor(() => expect(FakeAudioElement.instances).toHaveLength(1));
    FakeAudioElement.instances[0].finishNaturally();
    await p2;

    expect(FakeAudioElement.maxConcurrentPlaying).toBe(1);
    expect(synthSpoken).toHaveLength(0);
  });

  it("3. duplicate responseId events are rejected and never play twice", async () => {
    const synthMock = vi.fn(async () => ({
      blob: makeBlob(),
      engine: "edge" as const,
      voiceId: "en-US-AvaMultilingualNeural",
    }));
    const ctrl = new VoicePlaybackController({ synthesize: synthMock });

    const p1 = ctrl.playResponse({
      text: "Hello once",
      responseId: "dup-resp-42",
      lang: "auto",
      voiceId: "en-US-AvaMultilingualNeural",
      rate: 1.06,
    });
    await vi.waitFor(() => expect(FakeAudioElement.instances).toHaveLength(1));
    FakeAudioElement.instances[0].finishNaturally();
    await p1;

    // Duplicate SSE done event for the same responseId
    await ctrl.playResponse({
      text: "Hello once",
      responseId: "dup-resp-42",
      lang: "auto",
      voiceId: "en-US-AvaMultilingualNeural",
      rate: 1.06,
    });

    expect(synthMock).toHaveBeenCalledTimes(1);
    expect(
      ctrl.getDiagnostics().some((d) => d.eventType === "duplicate_playback_rejected"),
    ).toBe(true);
  });

  it("4. interrupting active playback detaches onerror so browser SpeechSynthesis NEVER starts on cleanup", async () => {
    const ctrl = new VoicePlaybackController({
      synthesize: async () => ({ blob: makeBlob(), engine: "gemini", voiceId: "gemini:Kore" }),
    });

    const p = ctrl.playResponse({
      text: "Long reply that gets interrupted",
      responseId: "resp-int",
      lang: "en-US",
      voiceId: "gemini:Kore",
      rate: 1.06,
    });
    await vi.waitFor(() => expect(FakeAudioElement.instances).toHaveLength(1));

    // User interrupts — removeAttribute("src") in FakeAudioElement would fire onerror if not detached!
    ctrl.interrupt("user_started_speaking");
    await p;

    expect(FakeAudioElement.activePlayingCount).toBe(0);
    expect(synthSpoken).toHaveLength(0);
    expect(ctrl.getState()).toBe("IDLE");
    expect(revokedUrls).toEqual(createdUrls);
  });

  it("5. pins fallback voice for the session so Gemini 429 never flip-flops back and forth", async () => {
    const requestedVoices: Array<string | undefined> = [];
    const ctrl = new VoicePlaybackController({
      synthesize: async (_text, opts) => {
        requestedVoices.push(opts.voice_id);
        if (opts.voice_id === "gemini:Kore") {
          return {
            blob: makeBlob(),
            engine: "edge",
            voiceId: "en-US-AvaMultilingualNeural",
            fallbackFrom: "gemini:Kore",
          };
        }
        return {
          blob: makeBlob(),
          engine: "edge",
          voiceId: "en-US-AvaMultilingualNeural",
        };
      },
    });

    const p1 = ctrl.playResponse({
      text: "Turn one",
      responseId: "t-1",
      lang: "auto",
      voiceId: "gemini:Kore",
      rate: 1.06,
    });
    await vi.waitFor(() => expect(FakeAudioElement.instances).toHaveLength(1));
    FakeAudioElement.instances[0].finishNaturally();
    await p1;

    // Turn two in the SAME session must stay pinned to Edge Ava instead of re-probing Gemini!
    const p2 = ctrl.playResponse({
      text: "Turn two",
      responseId: "t-2",
      lang: "auto",
      voiceId: "gemini:Kore",
      rate: 1.06,
    });
    await vi.waitFor(() => expect(FakeAudioElement.instances).toHaveLength(2));
    FakeAudioElement.instances[1].finishNaturally();
    await p2;

    expect(requestedVoices).toEqual(["gemini:Kore", "en-US-AvaMultilingualNeural"]);
  });

  it("6. switching conversations isolates sessions and stops previous audio", async () => {
    const ctrl = new VoicePlaybackController({
      synthesize: async () => ({ blob: makeBlob(), engine: "edge", voiceId: "en-US-AvaMultilingualNeural" }),
    }, "thread-A");

    const pA = ctrl.playResponse({
      text: "Thread A speaking",
      responseId: "a-1",
      sessionId: "thread-A",
      lang: "auto",
      voiceId: "en-US-AvaMultilingualNeural",
      rate: 1.06,
    });
    await vi.waitFor(() => expect(FakeAudioElement.instances).toHaveLength(1));

    const pB = ctrl.playResponse({
      text: "Thread B speaking",
      responseId: "b-1",
      sessionId: "thread-B",
      lang: "auto",
      voiceId: "en-US-AvaMultilingualNeural",
      rate: 1.06,
    });
    await pA;
    await vi.waitFor(() => expect(FakeAudioElement.instances).toHaveLength(2));
    expect(FakeAudioElement.instances[0].paused).toBe(true);
    expect(FakeAudioElement.activePlayingCount).toBe(1);

    FakeAudioElement.instances[1].finishNaturally();
    await pB;
    expect(ctrl.getSessionId()).toBe("thread-B");
  });

  it("7. primary failure falls back to browser speechSynthesis once and cancels on dispose", async () => {
    const ctrl = new VoicePlaybackController({
      synthesize: async () => ({ blob: null }),
    });

    const p = ctrl.playResponse({
      text: "Fallback test",
      responseId: "fb-1",
      lang: "en-US",
      voiceId: "gemini:Kore",
      rate: 1.06,
    });

    await vi.waitFor(() => expect(synthSpoken).toHaveLength(1));
    expect(FakeAudioElement.instances).toHaveLength(0);

    ctrl.dispose();
    await p;

    expect(synthCancelCount).toBeGreaterThanOrEqual(2);
    expect(ctrl.getActiveSourceCount()).toBe(0);
  });
});
