import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SpeechSentenceChunker, normalizeForSpeech } from "../lib/speechNormalizer";
import { VoiceTurnClock, voiceClockStore } from "../lib/voiceClock";
import { FridayVoiceController } from "../lib/voiceController";
import { desktopBridge } from "../lib/bridge";
import type { DesktopSettings } from "../types";

const BASE_SETTINGS: DesktopSettings = {
  alwaysOnTop: true,
  launchAtStartup: false,
  autoHideNotch: false,
  compactMode: false,
  soundEnabled: false,
  soundVolume: 0.5,
  voiceAutoSpeak: true,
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

class FakeAudio {
  public static instances: FakeAudio[] = [];
  public src: string;
  public volume = 1;
  public paused = false;
  public playCalls = 0;
  public onplaying: (() => void) | null = null;
  public onended: (() => void) | null = null;
  public onerror: (() => void) | null = null;
  public autoPlay = true;
  public failPlay = false;

  constructor(src: string) {
    this.src = src;
    FakeAudio.instances.push(this);
  }

  public play(): Promise<void> {
    this.playCalls += 1;
    if (this.failPlay) {
      return Promise.reject(new Error("autoplay blocked"));
    }
    return Promise.resolve();
  }

  public triggerPlaying(): void {
    this.onplaying?.();
  }

  public triggerEnded(): void {
    this.onended?.();
  }

  public pause(): void {
    this.paused = true;
  }
}

describe("Phase E: Speech Normalization & Streaming Sentence Chunker", () => {
  it("normalizes markdown, links, bare URLs, code blocks, and WIB without translating English terms", () => {
    const raw =
      "### Status Server\n- **CPU** di `18.5%` dan **VRAM** aman.\n- Cek [Dashboard AOI](https://168-110-201-48.sslip.io/ops) atau https://github.com/bleu/aoi/pull/42 jam 19.00 WIB.\n```ts\nconsole.log('hi');\n```";
    const out = normalizeForSpeech(raw);
    expect(out).not.toContain("###");
    expect(out).not.toContain("**");
    expect(out).not.toContain("`");
    expect(out).not.toContain("https://");
    expect(out).toContain("Dashboard AOI");
    expect(out).toContain("github.com");
    expect(out).toContain("CPU");
    expect(out).toContain("VRAM");
    expect(out).toContain("W.I.B.");
    expect(out).toContain("code snippet shown on screen.");
  });

  it("emits short Indonesian first sentences quickly without splitting decimals, versions, or abbreviations", () => {
    const chunker = new SpeechSentenceChunker();
    // Short first Indonesian sentence should flush immediately for low TTFA
    expect(chunker.push("Sip, beres. ")).toEqual(["Sip, beres."]);
    // Decimals, versions, and abbreviations must NOT split prematurely
    expect(chunker.push("Versi v1.2.0 dari Dr. Budi butuh 3.14 GB RAM ")).toEqual([]);
    expect(chunker.push("di server Batam. ")).toEqual([
      "Versi v1.2.0 dari Dr. Budi butuh 3.14 GB RAM di server Batam.",
    ]);
    expect(chunker.flush()).toEqual([]);
  });

  it("handles mixed Indonesian-English technical speech and long run-on clauses without stalling", () => {
    const chunker = new SpeechSentenceChunker({ maxClauseChars: 80, hardMaxChars: 120 });
    const text =
      "Oke gw udah cek PocketDock API dan benchmark Faster-Whisper, hasilnya latency turun drastis, sekarang kita pakai cloud-first routing supaya RTX 2060 tetap dingin.";
    const parts = [...chunker.push(text), ...chunker.flush()];
    expect(parts.length).toBeGreaterThanOrEqual(2);
    expect(parts.join(" ")).toContain("PocketDock API");
    expect(parts.join(" ")).toContain("RTX 2060");
  });
});

describe("Phase E: Streaming Playback Ordering, Fallback, Six-Clock & Cancellation", () => {
  const origAudio = globalThis.Audio;
  let spokenFallbackTexts: string[] = [];
  let speechCancelCount = 0;

  beforeEach(() => {
    FakeAudio.instances = [];
    spokenFallbackTexts = [];
    speechCancelCount = 0;
    voiceClockStore.clear();

    (globalThis as unknown as { Audio: typeof FakeAudio }).Audio = FakeAudio;
    (globalThis as unknown as { window: Record<string, unknown> }).window = {
      dispatchEvent: vi.fn(),
      speechSynthesis: {
        speak: (u: { text: string; onstart?: () => void; onend?: () => void }) => {
          spokenFallbackTexts.push(u.text);
          u.onstart?.();
          u.onend?.();
        },
        cancel: () => {
          speechCancelCount += 1;
        },
      },
    };
    (globalThis as unknown as { SpeechSynthesisUtterance: unknown }).SpeechSynthesisUtterance = class {
      public text: string;
      public rate = 1;
      public volume = 1;
      public onstart?: () => void;
      public onend?: () => void;
      public onerror?: () => void;
      constructor(text: string) {
        this.text = text;
      }
    };

    vi.spyOn(desktopBridge, "listenChatStream").mockResolvedValue(() => {});
    vi.spyOn(desktopBridge, "localListApps").mockResolvedValue([]);
    vi.spyOn(desktopBridge, "aoiPost").mockResolvedValue({ ok: true, granted: true });
    vi.spyOn(desktopBridge, "aoiVoiceTtsCancel").mockResolvedValue(false);
  });

  afterEach(() => {
    (globalThis as unknown as { Audio: typeof Audio }).Audio = origAudio;
    vi.restoreAllMocks();
  });

  it("preserves strict playback order with Gemini Aoede and marks firstSpokenResponse ONLY on audio.onplaying", async () => {
    let resolveChunk1!: (v: string) => void;
    let resolveChunk2!: (v: string) => void;
    const p1 = new Promise<string>((r) => {
      resolveChunk1 = r;
    });
    const p2 = new Promise<string>((r) => {
      resolveChunk2 = r;
    });
    const ttsSpy = vi
      .spyOn(desktopBridge, "aoiVoiceTts")
      .mockReturnValueOnce(p1)
      .mockReturnValueOnce(p2);

    const ctrl = new FridayVoiceController(BASE_SETTINGS);
    const clock = new VoiceTurnClock("turn-order");
    clock.mark("speechEnd", 100);
    (ctrl as unknown as { turnClock: VoiceTurnClock | null; pendingClockRoute: string | null }).turnClock = clock;
    (ctrl as unknown as { pendingClockRoute: string | null }).pendingClockRoute = "llm_planner";

    // Queue two sentences in order
    (ctrl as unknown as { enqueueSpeak: (s: string, g: number) => void }).enqueueSpeak("First sentence.", 0);
    (ctrl as unknown as { enqueueSpeak: (s: string, g: number) => void }).enqueueSpeak("Second sentence.", 0);
    await new Promise((r) => setTimeout(r, 15));
    expect(ttsSpy).toHaveBeenCalledTimes(1);
    // Passes empty lang/voice_id so server enforces active canonical provider (Deepgram Jess or Gemini Aoede on rollback)
    expect(ttsSpy.mock.calls[0]?.[1]).toBe("");
    expect(ttsSpy.mock.calls[0]?.[2]).toBe("");

    // Before audio actually starts playing, firstSpokenResponse MUST still be null
    expect(clock.computeClocks().feedbackSpokenMs).toBeNull();
    expect(clock.computeClocks().ttsFirstAudibleMs).toBeNull();

    // Chunk 1 arrives -> Audio #1 plays first
    resolveChunk1("data:audio/wav;base64,CHUNK1");
    await new Promise((r) => setTimeout(r, 15));
    expect(FakeAudio.instances.length).toBe(1);
    expect(FakeAudio.instances[0].src).toContain("CHUNK1");
    expect(clock.computeClocks().feedbackSpokenMs).toBeNull();

    FakeAudio.instances[0].triggerPlaying();
    expect(clock.computeClocks().feedbackSpokenMs).not.toBeNull();
    expect(clock.computeClocks().ttsFirstAudibleMs).not.toBeNull();

    // Chunk 1 ends -> Chunk 2 requested and played next in strict order
    FakeAudio.instances[0].triggerEnded();
    resolveChunk2("data:audio/wav;base64,CHUNK2");
    await new Promise((r) => setTimeout(r, 20));
    expect(ttsSpy).toHaveBeenCalledTimes(2);
    expect(FakeAudio.instances.length).toBe(2);
    expect(FakeAudio.instances[1].src).toContain("CHUNK2");
    FakeAudio.instances[1].triggerPlaying();
    FakeAudio.instances[1].triggerEnded();
    await new Promise((r) => setTimeout(r, 15));

    // Turn summary recorded with Gemini provider and privacy invariant (no transcript/audio)
    const summaries = voiceClockStore.list();
    expect(summaries.length).toBe(1);
    expect(summaries[0].ttsProvider).toBe("gemini");
    expect(summaries[0].clocks.feedbackSpokenMs).not.toBeNull();
    expect(summaries[0].clocks.maxChunkGapMs).not.toBeNull();
    expect(JSON.stringify(summaries[0])).not.toContain("First sentence");
  });

  it("NEVER falls back to browser speechSynthesis when Gemini TTS fails, and exposes explicit retry", async () => {
    vi.spyOn(desktopBridge, "aoiVoiceTts").mockRejectedValueOnce(new Error("Gemini Aoede unavailable"));
    const ctrl = new FridayVoiceController(BASE_SETTINGS);

    (ctrl as unknown as { enqueueSpeak: (s: string, g: number) => void }).enqueueSpeak("Volume set to 40 percent.", 0);
    await new Promise((r) => setTimeout(r, 25));

    // Strict zero-fallback guarantee: browser speechSynthesis MUST remain completely silent
    expect(spokenFallbackTexts).toEqual([]);
    expect(FakeAudio.instances.length).toBe(0);
    expect(ctrl.getSnapshot().canRetryTts).toBe(true);
    expect(ctrl.getSnapshot().ttsError).toContain("Aoede");
  });

  it("stops audio immediately on emergencyCancel, blocks late TTS chunks, and is idempotent", async () => {
    let resolveLate!: (v: string) => void;
    const latePromise = new Promise<string>((r) => {
      resolveLate = r;
    });
    const cancelSpy = vi.spyOn(desktopBridge, "aoiVoiceTtsCancel").mockResolvedValue(false);
    vi.spyOn(desktopBridge, "aoiVoiceTts")
      .mockResolvedValueOnce("data:audio/wav;base64,ACTIVE")
      .mockReturnValueOnce(latePromise);

    const ctrl = new FridayVoiceController(BASE_SETTINGS);
    const clock = new VoiceTurnClock("turn-cancel");
    clock.mark("speechEnd", 10);
    (ctrl as unknown as { turnClock: VoiceTurnClock | null }).turnClock = clock;

    (ctrl as unknown as { enqueueSpeak: (s: string, g: number) => void }).enqueueSpeak("Active sentence.", 0);
    (ctrl as unknown as { enqueueSpeak: (s: string, g: number) => void }).enqueueSpeak("Late sentence.", 0);
    await new Promise((r) => setTimeout(r, 20));
    expect(FakeAudio.instances.length).toBe(1);
    FakeAudio.instances[0].triggerPlaying();

    // Emergency cancel mid-playback
    const cancelled = ctrl.emergencyCancel("double_esc");
    expect(cancelled).toBe(true);
    expect(FakeAudio.instances[0].paused).toBe(true);
    expect(FakeAudio.instances[0].src).toBe("");
    expect(cancelSpy).toHaveBeenCalled();

    // Late TTS response arrives AFTER cancellation -> must NOT create or play a new Audio element
    resolveLate("data:audio/wav;base64,LATE_STALE");
    await new Promise((r) => setTimeout(r, 20));
    expect(FakeAudio.instances.length).toBe(1);

    // Recorded telemetry includes cancelAudioStopMs
    const summaries = voiceClockStore.list();
    expect(summaries[0]?.route).toBe("cancelled");
    expect(summaries[0]?.clocks.cancelAudioStopMs).not.toBeNull();

    // Idempotent second cancel when idle
    ctrl.interrupt(false);
    expect(ctrl.emergencyCancel("double_esc")).toBe(false);
  });

  it("prevents overlapping playback when a new turn interrupts active TTS", async () => {
    vi.spyOn(desktopBridge, "aoiVoiceTts")
      .mockResolvedValueOnce("data:audio/wav;base64,OLD_TURN")
      .mockResolvedValueOnce("data:audio/wav;base64,NEW_TURN");

    const ctrl = new FridayVoiceController(BASE_SETTINGS);
    (ctrl as unknown as { enqueueSpeak: (s: string, g: number) => void }).enqueueSpeak("Old turn.", 0);
    await new Promise((r) => setTimeout(r, 20));
    expect(FakeAudio.instances.length).toBe(1);
    FakeAudio.instances[0].triggerPlaying();

    // Interrupt & start new turn (generation increments to 1)
    ctrl.interrupt(false);
    expect(FakeAudio.instances[0].paused).toBe(true);

    (ctrl as unknown as { enqueueSpeak: (s: string, g: number) => void }).enqueueSpeak("New turn.", 1);
    await new Promise((r) => setTimeout(r, 20));
    expect(FakeAudio.instances.length).toBe(2);
    expect(FakeAudio.instances[1].src).toContain("NEW_TURN");
    expect(FakeAudio.instances[1].paused).toBe(false);
  });
});
