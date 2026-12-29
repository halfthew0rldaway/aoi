/**
 * Six-Clock Monotonic Voice Observability (`VoiceTurnClock`).
 *
 * Adapted from Freefall's `clock.py` for Friday Desktop's voice-first lifecycle:
 *   1. observation   (firstAudioFrame -> speechEnd)
 *   2. transport     (speechEnd -> sttRequestSent)
 *   3. inference     (sttRequestSent -> finalTranscript / plannerFirstToken)
 *   4. dispatch      (finalTranscript -> intentDecision -> firstExecutedAction)
 *   5. appResponse   (firstExecutedAction -> persistenceConfirm)
 *   6. feedback      (speechEnd -> firstVisibleResponse / firstSpokenResponse -> turnComplete)
 *
 * Privacy invariant: stores timing + provider metadata ONLY (last 100 turns).
 * Never persists raw audio, transcripts, credentials, or screen content.
 */

export type VoiceClockMark =
  | "firstAudioFrame"
  | "firstSpeechDetected"
  | "speechEnd"
  | "speechEndpointDetected"
  | "sttRequestSent"
  | "firstPartial"
  | "finalTranscript"
  | "intentDecision"
  | "firstPlannerChunk"
  | "plannerFirstToken"
  | "firstActionParsed"
  | "firstValidatedAction"
  | "firstExecutedAction"
  | "persistenceConfirm"
  | "streamDivergence"
  | "actionRejected"
  | "actionQueueComplete"
  | "firstVisibleResponse"
  | "firstSpeakableSentence"
  | "ttsRequestStart"
  | "firstAudioChunk"
  | "firstSpokenResponse"
  | "speechComplete"
  | "cancelRequested"
  | "cancelAudioStopped"
  | "cancelCompleted"
  | "bargeInSpeechOnset"
  | "bargeInVadDetected"
  | "bargeInTtsCancelStart"
  | "bargeInAudioSilent"
  | "bargeInListeningReady"
  | "turnComplete";

export interface BargeInLatencyMetrics {
  utteranceId: string;
  responseId: string | null;
  via: string;
  speechOnsetToVadMs: number | null;
  vadToTtsCancelMs: number | null;
  ttsCancelToSilenceMs: number | null;
  speechOnsetToListeningMs: number | null;
  recordedAtMonoMs: number;
}

export interface SixClockDurations {
  observationMs: number | null;
  endpointLatencyMs: number | null;
  sttLatencyMs: number | null;
  transportMs: number | null;
  inferenceMs: number | null;
  dispatchMs: number | null;
  appResponseMs: number | null;
  feedbackVisibleMs: number | null;
  feedbackSpokenMs: number | null;
  firstPartialMs: number | null;
  cancelLatencyMs: number | null;
  cancelAudioStopMs: number | null;
  ttsSynthMs: number | null;
  ttsFirstAudibleMs: number | null;
  maxChunkGapMs: number | null;
  endToEndMs: number | null;
}

export interface VoiceTurnSummary {
  turnId: string;
  recordedAtIso: string;
  provider: string;
  ttsProvider?: string;
  voiceMode?: "command" | "conversation";
  device: string;
  route: "native_local" | "deterministic_pos" | "llm_planner" | "error" | "cancelled";
  usedFallback: boolean;
  clocks: SixClockDurations;
}

export interface ClockPercentileStats {
  count: number;
  p50: number | null;
  p95: number | null;
  max: number | null;
}

export interface SixClockAggregateStats {
  sampleCount: number;
  observation: ClockPercentileStats;
  transport: ClockPercentileStats;
  inference: ClockPercentileStats;
  dispatch: ClockPercentileStats;
  appResponse: ClockPercentileStats;
  feedbackVisible: ClockPercentileStats;
  feedbackSpoken: ClockPercentileStats;
  firstPartial: ClockPercentileStats;
  endToEnd: ClockPercentileStats;
}

const STORAGE_KEY = "friday_voice_six_clock_v1";
const MAX_TURNS = 100;

function diffMs(a?: number, b?: number): number | null {
  if (typeof a !== "number" || typeof b !== "number") return null;
  const d = Math.round(b - a);
  return d >= 0 ? d : 0;
}

export function computePercentiles(values: number[]): ClockPercentileStats {
  if (!values.length) return { count: 0, p50: null, p95: null, max: null };
  const sorted = [...values].sort((a, b) => a - b);
  const n = sorted.length;
  const p50 = sorted[Math.floor((n - 1) * 0.5)];
  const p95 = sorted[Math.floor((n - 1) * 0.95)];
  const max = sorted[n - 1];
  return { count: n, p50, p95, max };
}

export class VoiceTurnClock {
  public readonly turnId: string;
  private marks: Partial<Record<VoiceClockMark, number>> = {};
  private provider = "unknown";
  private ttsProvider: string | undefined = undefined;
  private voiceMode: "command" | "conversation" | undefined = undefined;
  private device = "unknown";
  private route: VoiceTurnSummary["route"] = "llm_planner";
  private usedFallback = false;
  private maxChunkGapMs: number | null = null;
  private utteranceId: string | undefined = undefined;
  private responseId: string | undefined = undefined;
  private finalized = false;

  constructor(
    turnId?: string,
    private readonly nowFn: () => number = () => performance.now(),
  ) {
    this.turnId = turnId || `vt-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
  }

  public mark(name: VoiceClockMark, monoMs?: number): number {
    const t = typeof monoMs === "number" ? monoMs : this.nowFn();
    // Preserve first occurrence for "first*" and "ttsRequestStart" marks so retries/later chunks never overwrite initial TTFA
    if ((name.startsWith("first") || name === "ttsRequestStart") && this.marks[name] !== undefined) {
      return this.marks[name]!;
    }
    this.marks[name] = t;
    return t;
  }

  public recordChunkGap(gapMs: number): void {
    if (!Number.isFinite(gapMs)) return;
    const clamped = Math.max(0, Math.round(gapMs));
    this.maxChunkGapMs = this.maxChunkGapMs === null ? clamped : Math.max(this.maxChunkGapMs, clamped);
  }

  public isFinalized(): boolean {
    return this.finalized;
  }

  public setMetadata(meta: {
    provider?: string;
    ttsProvider?: string;
    voiceMode?: "command" | "conversation";
    device?: string;
    route?: VoiceTurnSummary["route"];
    usedFallback?: boolean;
    utteranceId?: string;
    responseId?: string;
  }): void {
    if (meta.provider) this.provider = meta.provider;
    if (meta.ttsProvider) this.ttsProvider = meta.ttsProvider;
    if (meta.voiceMode) this.voiceMode = meta.voiceMode;
    if (meta.device) this.device = meta.device;
    if (meta.route) this.route = meta.route;
    if (typeof meta.usedFallback === "boolean") this.usedFallback = meta.usedFallback;
    if (meta.utteranceId) this.utteranceId = meta.utteranceId;
    if (meta.responseId) this.responseId = meta.responseId;
  }

  public getCorrelation(): { turnId: string; utteranceId?: string; responseId?: string } {
    return {
      turnId: this.turnId,
      utteranceId: this.utteranceId,
      responseId: this.responseId,
    };
  }

  public computeClocks(): SixClockDurations {
    const m = this.marks;
    const speechBase = m.speechEnd ?? m.firstAudioFrame;
    const sttStart = m.sttRequestSent ?? m.speechEndpointDetected ?? m.speechEnd;
    const actionStart = m.finalTranscript ?? m.intentDecision;
    return {
      observationMs: diffMs(m.firstAudioFrame, m.speechEnd),
      endpointLatencyMs: diffMs(m.speechEnd, m.speechEndpointDetected),
      sttLatencyMs: diffMs(m.sttRequestSent, m.finalTranscript),
      transportMs: diffMs(m.speechEnd, m.sttRequestSent),
      inferenceMs: diffMs(sttStart, m.plannerFirstToken ?? m.finalTranscript),
      dispatchMs: diffMs(actionStart, m.firstExecutedAction ?? m.firstValidatedAction ?? m.intentDecision),
      appResponseMs: diffMs(m.firstExecutedAction, m.persistenceConfirm),
      feedbackVisibleMs: diffMs(speechBase, m.firstVisibleResponse),
      feedbackSpokenMs: diffMs(speechBase, m.firstSpokenResponse),
      firstPartialMs: diffMs(m.firstAudioFrame, m.firstPartial),
      cancelLatencyMs: diffMs(m.cancelRequested, m.cancelCompleted),
      cancelAudioStopMs: diffMs(m.cancelRequested, m.cancelAudioStopped),
      ttsSynthMs: diffMs(m.ttsRequestStart, m.firstAudioChunk),
      ttsFirstAudibleMs: diffMs(m.ttsRequestStart, m.firstSpokenResponse),
      maxChunkGapMs: this.maxChunkGapMs,
      endToEndMs:
        this.route === "cancelled"
          ? diffMs(speechBase, m.cancelCompleted ?? m.turnComplete)
          : diffMs(speechBase, m.turnComplete ?? m.firstSpokenResponse ?? m.firstVisibleResponse),
    };
  }

  public finish(route?: VoiceTurnSummary["route"]): VoiceTurnSummary {
    if (route) this.route = route;
    if (!this.finalized) {
      if (this.marks.turnComplete === undefined) {
        this.marks.turnComplete = this.nowFn();
      }
      this.finalized = true;
    }
    const summary: VoiceTurnSummary = {
      turnId: this.turnId,
      recordedAtIso: new Date().toISOString(),
      provider: this.provider,
      device: this.device,
      route: this.route,
      usedFallback: this.usedFallback,
      clocks: this.computeClocks(),
    };
    if (this.ttsProvider) {
      summary.ttsProvider = this.ttsProvider;
    }
    if (this.voiceMode) {
      summary.voiceMode = this.voiceMode;
    }
    return summary;
  }
}

export class VoiceClockStore {
  private buffer: VoiceTurnSummary[] = [];

  constructor() {
    this.load();
  }

  private load(): void {
    try {
      if (typeof window === "undefined" || !window.localStorage) return;
      const raw = window.localStorage.getItem(STORAGE_KEY);
      if (!raw) return;
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed)) {
        this.buffer = parsed.slice(-MAX_TURNS);
      }
    } catch {
      this.buffer = [];
    }
  }

  private save(): void {
    try {
      if (typeof window === "undefined" || !window.localStorage) return;
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(this.buffer.slice(-MAX_TURNS)));
    } catch {
      // Non-fatal in private/test environments
    }
  }

  public record(summary: VoiceTurnSummary): void {
    this.buffer.push(summary);
    if (this.buffer.length > MAX_TURNS) {
      this.buffer = this.buffer.slice(-MAX_TURNS);
    }
    this.save();
  }

  public list(limit = MAX_TURNS): VoiceTurnSummary[] {
    return this.buffer.slice(-Math.max(1, Math.min(MAX_TURNS, limit)));
  }

  public clear(): void {
    this.buffer = [];
    this.save();
  }

  public getStats(): SixClockAggregateStats {
    const pick = (fn: (c: SixClockDurations) => number | null): number[] =>
      this.buffer
        .map((t) => fn(t.clocks))
        .filter((v): v is number => typeof v === "number" && Number.isFinite(v));

    return {
      sampleCount: this.buffer.length,
      observation: computePercentiles(pick((c) => c.observationMs)),
      transport: computePercentiles(pick((c) => c.transportMs)),
      inference: computePercentiles(pick((c) => c.inferenceMs)),
      dispatch: computePercentiles(pick((c) => c.dispatchMs)),
      appResponse: computePercentiles(pick((c) => c.appResponseMs)),
      feedbackVisible: computePercentiles(pick((c) => c.feedbackVisibleMs)),
      feedbackSpoken: computePercentiles(pick((c) => c.feedbackSpokenMs)),
      firstPartial: computePercentiles(pick((c) => c.firstPartialMs)),
      endToEnd: computePercentiles(pick((c) => c.endToEndMs)),
    };
  }
}

export const voiceClockStore = new VoiceClockStore();
