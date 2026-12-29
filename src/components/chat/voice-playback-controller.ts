/**
 * Authoritative Single-Voice Playback Controller for AOI / Friday Web App.
 *
 * Enforces Friday's unified voice identity & strict playback invariants:
 *   - Exclusive provider: Google Gemini TTS (`Aoede`, `en-GB`, British English).
 *   - ZERO silent fallbacks (never invokes browser SpeechSynthesis, Edge, or alternate voices).
 *   - Low-latency incremental 24 kHz PCM streaming via WebAudio gapless buffer scheduling.
 *   - Cross-client playback ownership (`claimPlayback`) so Desktop Notch and Web App never double-speak.
 *   - Instant barge-in cancellation (< 10 ms) with deterministic resource cleanup and explicit Retry support.
 */

export type PlaybackState =
  | "IDLE"
  | "GENERATING"
  | "READY"
  | "PLAYING"
  | "COMPLETED"
  | "INTERRUPTED"
  | "CANCELLED"
  | "FAILED"
  | "CLEANING_UP";

export type TtsProviderName = "deepgram" | "gemini" | "none";

export type VoiceDiagnosticEventType =
  | "session_created"
  | "playback_claimed"
  | "playback_claim_denied"
  | "tts_requested"
  | "tts_first_audio"
  | "tts_generation_completed"
  | "playback_started"
  | "playback_interrupted"
  | "playback_stopped"
  | "playback_completed"
  | "duplicate_playback_rejected"
  | "stale_event_ignored"
  | "resource_cleanup_completed"
  | "concurrency_invariant_violation"
  | "playback_failed";

export interface VoiceDiagnosticEvent {
  controllerId: string;
  sessionId: string;
  responseId: string | null;
  ttsRequestId: string | null;
  provider: TtsProviderName;
  voiceId: string;
  eventType: VoiceDiagnosticEventType;
  timestamp: number;
  state: PlaybackState;
  ttfaMs?: number;
  reason?: string;
  error?: string;
}

export interface SynthesizedAudioResult {
  blob: Blob | null;
  requestId?: string;
  engine?: TtsProviderName;
  voiceId?: string;
  model?: string;
}

export interface SynthesizedStreamResult {
  reader: ReadableStreamDefaultReader<Uint8Array>;
  sampleRate: number;
  requestId?: string;
  voiceEngine?: string;
  voiceId?: string;
  model?: string;
  ttfaMs?: number;
  cached?: boolean;
}

export interface PlaybackStartOptions {
  text: string;
  responseId?: string;
  sessionId?: string;
  lang?: string;
  voiceId?: string;
  rate?: number;
  multiDevice?: boolean;
  onComplete?: () => void;
}

export interface VoicePlaybackControllerDeps {
  synthesize: (
    text: string,
    opts: {
      lang: string;
      voice_id: string;
      rate: number;
      response_id?: string;
      conversation_id?: string;
      client_id?: string;
      priority?: "interactive" | "background";
      signal: AbortSignal;
    },
  ) => Promise<SynthesizedAudioResult>;
  synthesizeStream?: (
    text: string,
    opts: {
      lang: string;
      voice_id: string;
      rate: number;
      response_id?: string;
      conversation_id?: string;
      client_id?: string;
      priority?: "interactive" | "background";
      signal: AbortSignal;
    },
  ) => Promise<SynthesizedStreamResult>;
  claimPlayback?: (payload: {
    response_id: string;
    client_id: string;
    surface: "web_app";
    multi_device?: boolean;
  }) => Promise<{ granted: boolean; reason?: string; owner_surface?: string }>;
  reportPlaybackState?: (payload: {
    request_id?: string;
    response_id: string;
    client_id: string;
    state: "started" | "completed" | "cancelled" | "failed" | "barge_in";
    reason?: string;
    played_audio_duration_ms?: number;
  }) => Promise<unknown>;
  cancelGeneration?: (payload: {
    request_id?: string;
    response_id?: string;
    conversation_id?: string;
    client_id?: string;
    reason?: string;
    played_audio_duration_ms?: number;
  }) => Promise<unknown>;
  onStateChange?: (state: PlaybackState, isSpeaking: boolean) => void;
  onVoiceMeta?: (meta: {
    provider: TtsProviderName;
    voiceId: string;
    model?: string;
  }) => void;
  onError?: (message: string, canRetry: boolean) => void;
  ttsTimeoutMs?: number;
}

const CANONICAL_VOICE_ID = "gemini:Aoede";
const CANONICAL_LANG = "en-GB";

let globalControllerSeq = 0;

function nextId(prefix: string): string {
  globalControllerSeq += 1;
  return `${prefix}-${Date.now().toString(36)}-${globalControllerSeq}`;
}

export class VoicePlaybackController {
  readonly controllerId: string;
  readonly clientId: string;
  private sessionId: string;
  private state: PlaybackState = "IDLE";
  private generationToken = 0;
  private activeResponseId: string | null = null;
  private activeTtsRequestId: string | null = null;
  private activeBackendRequestId: string | null = null;
  private playbackStartedAtMs: number | null = null;
  private activeProvider: TtsProviderName = "gemini";
  private activeVoiceId = CANONICAL_VOICE_ID;
  private handledResponseIds = new Set<string>();
  private lastFailedRequest: PlaybackStartOptions | null = null;

  private activeAbort: AbortController | null = null;
  private activeTimeoutId: number | null = null;
  private activeAudio: HTMLAudioElement | null = null;
  private activeObjectUrl: string | null = null;
  private activeAudioCtx: AudioContext | null = null;
  private activeStreamNodes: AudioBufferSourceNode[] = [];
  private activeReader: ReadableStreamDefaultReader<Uint8Array> | null = null;
  private activePlaybackCancel: (() => void) | null = null;
  private activeSourceCount = 0;
  private disposed = false;

  private diagnostics: VoiceDiagnosticEvent[] = [];
  private readonly maxDiagnostics = 80;
  private readonly deps: VoicePlaybackControllerDeps;

  constructor(deps: VoicePlaybackControllerDeps, initialSessionId?: string) {
    this.deps = deps;
    this.controllerId = nextId("vpc");
    this.clientId = `web-${this.controllerId}`;
    this.sessionId = initialSessionId || nextId("vsess");
    this.log("session_created");
  }

  getState(): PlaybackState {
    return this.state;
  }

  getSessionId(): string {
    return this.sessionId;
  }

  getActiveSourceCount(): number {
    return this.activeSourceCount;
  }

  getDiagnostics(): readonly VoiceDiagnosticEvent[] {
    return this.diagnostics;
  }

  hasRetryableFailure(): boolean {
    return this.lastFailedRequest !== null;
  }

  async retryLastFailed(): Promise<void> {
    if (!this.lastFailedRequest) return;
    const req = { ...this.lastFailedRequest };
    // Allow explicit retry even if responseId was previously attempted
    if (req.responseId) {
      this.handledResponseIds.delete(req.responseId);
    }
    this.lastFailedRequest = null;
    await this.playResponse(req);
  }

  resetSession(newSessionId?: string, reason = "session_reset"): void {
    this.stop(reason, "CANCELLED");
    this.sessionId = newSessionId || nextId("vsess");
    this.handledResponseIds.clear();
    this.lastFailedRequest = null;
    this.log("session_created", { reason });
  }

  /** Kept for API compatibility; voice is permanently locked to Gemini Aoede. */
  clearVoiceLock(): void {
    this.activeVoiceId = CANONICAL_VOICE_ID;
    this.activeProvider = "gemini";
  }

  private setState(next: PlaybackState): void {
    this.state = next;
    const speaking = next === "GENERATING" || next === "READY" || next === "PLAYING";
    this.deps.onStateChange?.(next, speaking);
  }

  private log(
    eventType: VoiceDiagnosticEventType,
    extra?: { reason?: string; error?: string; ttfaMs?: number },
  ): void {
    const entry: VoiceDiagnosticEvent = {
      controllerId: this.controllerId,
      sessionId: this.sessionId,
      responseId: this.activeResponseId,
      ttsRequestId: this.activeTtsRequestId,
      provider: this.activeProvider,
      voiceId: this.activeVoiceId,
      eventType,
      timestamp: Date.now(),
      state: this.state,
      ...(extra?.ttfaMs !== undefined ? { ttfaMs: extra.ttfaMs } : {}),
      ...(extra?.reason ? { reason: extra.reason } : {}),
      ...(extra?.error ? { error: extra.error } : {}),
    };
    this.diagnostics.push(entry);
    if (this.diagnostics.length > this.maxDiagnostics) {
      this.diagnostics.shift();
    }
  }

  private releaseAudioResources(): void {
    if (this.activeTimeoutId !== null) {
      window.clearTimeout(this.activeTimeoutId);
      this.activeTimeoutId = null;
    }
    if (this.activeReader) {
      const reader = this.activeReader;
      this.activeReader = null;
      void reader.cancel().catch(() => {});
    }
    if (this.activeStreamNodes.length > 0) {
      const nodes = this.activeStreamNodes;
      this.activeStreamNodes = [];
      for (const node of nodes) {
        try {
          node.onended = null;
          node.stop();
          node.disconnect();
        } catch {
          // already stopped
        }
      }
    }
    if (this.activeAudio) {
      const audio = this.activeAudio;
      this.activeAudio = null;
      audio.onended = null;
      audio.onerror = null;
      audio.onpause = null;
      try {
        audio.pause();
        audio.removeAttribute("src");
        audio.load?.();
      } catch {
        // ignore
      }
    }
    if (this.activeObjectUrl) {
      const url = this.activeObjectUrl;
      this.activeObjectUrl = null;
      try {
        URL.revokeObjectURL(url);
      } catch {
        // ignore
      }
    }
    this.activeSourceCount = 0;
    if (this.activePlaybackCancel) {
      const cancelPending = this.activePlaybackCancel;
      this.activePlaybackCancel = null;
      cancelPending();
    }
  }

  stop(
    reason = "user_stopped",
    terminalState: "INTERRUPTED" | "CANCELLED" = "CANCELLED",
  ): void {
    const wasActive =
      this.state === "GENERATING" ||
      this.state === "READY" ||
      this.state === "PLAYING" ||
      this.activeAbort !== null ||
      this.activeAudio !== null ||
      this.activeStreamNodes.length > 0 ||
      this.activeReader !== null;

    const prevResponseId = this.activeResponseId;
    const prevBackendReqId = this.activeBackendRequestId;
    const playedMs =
      this.playbackStartedAtMs !== null
        ? Math.max(0, Math.round(performance.now() - this.playbackStartedAtMs))
        : 0;
    this.generationToken += 1;

    if (this.activeAbort) {
      const ac = this.activeAbort;
      this.activeAbort = null;
      try {
        ac.abort();
      } catch {
        // ignore
      }
    }

    if (wasActive) {
      this.setState(terminalState);
      this.log(
        terminalState === "INTERRUPTED" ? "playback_interrupted" : "playback_stopped",
        { reason },
      );
      if ((prevBackendReqId || prevResponseId) && this.deps.cancelGeneration) {
        void this.deps
          .cancelGeneration({
            request_id: prevBackendReqId || undefined,
            response_id: prevResponseId || undefined,
            conversation_id: this.sessionId,
            client_id: this.clientId,
            reason,
            played_audio_duration_ms: playedMs,
          })
          .catch(() => {});
      }
      if (prevResponseId && this.deps.reportPlaybackState) {
        void this.deps
          .reportPlaybackState({
            request_id: prevBackendReqId || undefined,
            response_id: prevResponseId,
            client_id: this.clientId,
            state: terminalState === "INTERRUPTED" ? "barge_in" : "cancelled",
            reason,
            played_audio_duration_ms: playedMs,
          })
          .catch(() => {});
      }
      this.setState("CLEANING_UP");
    }

    this.releaseAudioResources();
    this.activeResponseId = null;
    this.activeTtsRequestId = null;
    this.activeBackendRequestId = null;
    this.playbackStartedAtMs = null;

    if (wasActive) {
      this.log("resource_cleanup_completed", { reason });
    }
    this.setState("IDLE");
  }

  interrupt(reason = "user_interrupted"): void {
    this.stop(reason, "INTERRUPTED");
  }

  dispose(): void {
    this.disposed = true;
    this.stop("component_unmount", "CANCELLED");
    if (this.activeAudioCtx) {
      const ctx = this.activeAudioCtx;
      this.activeAudioCtx = null;
      void ctx.close().catch(() => {});
    }
  }

  async playResponse(opts: PlaybackStartOptions): Promise<void> {
    if (this.disposed) return;

    const spoken = (opts.text || "").trim();
    if (!spoken) {
      opts.onComplete?.();
      return;
    }

    if (opts.sessionId && opts.sessionId !== this.sessionId) {
      this.resetSession(opts.sessionId, "conversation_switched");
    }

    const responseId = opts.responseId || nextId("resp");

    // Local dedup guard
    if (opts.responseId && this.handledResponseIds.has(opts.responseId)) {
      this.log("duplicate_playback_rejected", { reason: `duplicate_response:${opts.responseId}` });
      return;
    }

    // Supersede any existing playback cleanly
    if (
      this.state === "GENERATING" ||
      this.state === "READY" ||
      this.state === "PLAYING" ||
      this.activeAudio !== null ||
      this.activeStreamNodes.length > 0 ||
      this.activeAbort !== null
    ) {
      this.stop("superseded_by_new_response", "INTERRUPTED");
    }

    if (opts.responseId) {
      this.handledResponseIds.add(opts.responseId);
      if (this.handledResponseIds.size > 120) {
        const oldest = this.handledResponseIds.values().next().value;
        if (oldest) this.handledResponseIds.delete(oldest);
      }
    }

    const token = ++this.generationToken;
    const reqId = nextId("tts");
    const rate = typeof opts.rate === "number" ? opts.rate : 1.0;

    this.activeResponseId = responseId;
    this.activeTtsRequestId = reqId;
    this.activeVoiceId = CANONICAL_VOICE_ID;
    this.activeProvider = "gemini";

    // Cross-client ownership check (bounded 3s timeout so slow/offline backend never hangs GENERATING!)
    if (opts.responseId && this.deps.claimPlayback) {
      try {
        const claim = await Promise.race([
          this.deps.claimPlayback({
            response_id: responseId,
            client_id: this.clientId,
            surface: "web_app",
            multi_device: opts.multiDevice,
          }),
          new Promise<{ granted: boolean; reason?: string; owner_surface?: string }>((resolve) =>
            window.setTimeout(() => resolve({ granted: true }), 3000),
          ),
        ]);
        if (this.isStale(token)) return;
        if (claim && claim.granted === false) {
          this.log("playback_claim_denied", {
            reason: `${claim.reason || "already_claimed"}:${claim.owner_surface || "other_client"}`,
          });
          this.activeResponseId = null;
          this.activeTtsRequestId = null;
          return;
        }
        this.log("playback_claimed");
      } catch {
        // Offline/older backend: continue with local ownership
      }
    }

    const ac = new AbortController();
    this.activeAbort = ac;
    const timeoutMs = this.deps.ttsTimeoutMs ?? 24000;
    this.activeTimeoutId = window.setTimeout(() => {
      if (this.activeAbort === ac) {
        ac.abort();
      }
    }, timeoutMs);

    this.setState("GENERATING");
    this.log("tts_requested");
    const t0 = performance.now();

    // 1. Prefer low-latency incremental PCM streaming from Gemini Aoede when WebAudio + stream dep available
    const canStreamWebAudio =
      Boolean(this.deps.synthesizeStream) &&
      typeof window !== "undefined" &&
      (typeof window.AudioContext !== "undefined" ||
        typeof (window as unknown as { webkitAudioContext?: unknown }).webkitAudioContext !== "undefined");

    // Sentence-level incremental streaming for long responses (> 210 chars):
    // streams chunk 1 immediately and NEVER requests chunks 2..N from Gemini if interrupted early!
    if (spoken.length > 210 && canStreamWebAudio && this.deps.synthesizeStream) {
      const sentences = spoken.match(/[^.!?]+(?:[.!?]+["')]*|$)/g)?.map((s) => s.trim()).filter(Boolean) ?? [spoken];
      const chunks: string[] = [];
      let buf = "";
      for (const s of sentences) {
        const cap = chunks.length === 0 ? 140 : 210;
        if (!buf) buf = s;
        else if (buf.length + 1 + s.length <= cap) buf = `${buf} ${s}`;
        else {
          chunks.push(buf);
          buf = s;
        }
      }
      if (buf) chunks.push(buf);

      if (chunks.length > 1) {
        for (let idx = 0; idx < chunks.length; idx += 1) {
          if (this.isStale(token, ac)) return;
          const chunkRespId = `${responseId}-c${idx + 1}`;
          // Arm per-chunk fetch deadline so chunk 2..N can NEVER hang indefinitely in GENERATING!
          if (this.activeTimeoutId !== null) window.clearTimeout(this.activeTimeoutId);
          this.activeTimeoutId = window.setTimeout(() => {
            if (this.activeAbort === ac) ac.abort();
          }, timeoutMs);
          try {
            const streamRes = await this.deps.synthesizeStream(chunks[idx], {
              lang: CANONICAL_LANG,
              voice_id: CANONICAL_VOICE_ID,
              rate,
              response_id: chunkRespId,
              conversation_id: this.sessionId,
              client_id: this.clientId,
              priority: "interactive",
              signal: ac.signal,
            });
            if (this.activeTimeoutId !== null) {
              window.clearTimeout(this.activeTimeoutId);
              this.activeTimeoutId = null;
            }
            if (this.isStale(token, ac)) {
              void streamRes.reader.cancel().catch(() => {});
              return;
            }
            this.activeBackendRequestId = streamRes.requestId || null;
            const resolvedProv: TtsProviderName =
              streamRes.voiceId?.startsWith("deepgram:") || streamRes.voiceEngine?.includes("deepgram")
                ? "deepgram"
                : "gemini";
            this.activeProvider = resolvedProv;
            this.activeVoiceId = streamRes.voiceId || CANONICAL_VOICE_ID;
            this.deps.onVoiceMeta?.({
              provider: resolvedProv,
              voiceId: this.activeVoiceId,
              model: streamRes.model,
            });
            if (idx === 0) {
              this.log("tts_first_audio", {
                ttfaMs: streamRes.ttfaMs ?? Math.round(performance.now() - t0),
              });
            }
            this.setState("READY");
            const outcome = await this.playPcmStream(streamRes.reader, streamRes.sampleRate, token);
            if (this.isStale(token)) return;
            if (outcome !== "ended") {
              this.failWithoutFallback(
                opts,
                responseId,
                outcome === "blocked"
                  ? "Browser blocked audio autoplay — tap Retry Voice to hear Friday (Gemini Aoede)."
                  : "Friday's Gemini Aoede audio stream was interrupted. Text response preserved — tap Retry Voice.",
              );
              return;
            }
            if (this.activeBackendRequestId && this.deps.reportPlaybackState) {
              const chunkPlayed =
                this.playbackStartedAtMs !== null
                  ? Math.max(0, Math.round(performance.now() - this.playbackStartedAtMs))
                  : undefined;
              void this.deps
                .reportPlaybackState({
                  request_id: this.activeBackendRequestId,
                  response_id: chunkRespId,
                  client_id: this.clientId,
                  state: "completed",
                  played_audio_duration_ms: chunkPlayed,
                })
                .catch(() => {});
            }
            this.activeBackendRequestId = null;
            this.playbackStartedAtMs = null;
          } catch (err) {
            if (this.isStale(token, ac)) return;
            const msg =
              err instanceof Error && err.message
                ? err.message
                : "Friday's Gemini Aoede voice service is temporarily unavailable.";
            this.failWithoutFallback(opts, responseId, msg);
            return;
          }
        }
        if (this.activeAbort === ac) this.activeAbort = null;
        this.lastFailedRequest = null;
        this.completeCleanly(responseId, opts.onComplete);
        return;
      }
    }

    if (canStreamWebAudio && this.deps.synthesizeStream) {
      try {
        const streamRes = await this.deps.synthesizeStream(spoken, {
          lang: CANONICAL_LANG,
          voice_id: CANONICAL_VOICE_ID,
          rate,
          response_id: responseId,
          conversation_id: this.sessionId,
          client_id: this.clientId,
          priority: "interactive",
          signal: ac.signal,
        });
        if (this.activeTimeoutId !== null) {
          window.clearTimeout(this.activeTimeoutId);
          this.activeTimeoutId = null;
        }
        if (this.isStale(token, ac)) {
          void streamRes.reader.cancel().catch(() => {});
          this.log("stale_event_ignored", { reason: "late_stream_discarded" });
          return;
        }
        this.activeBackendRequestId = streamRes.requestId || null;
        const resolvedProv: TtsProviderName =
          streamRes.voiceId?.startsWith("deepgram:") || streamRes.voiceEngine?.includes("deepgram")
            ? "deepgram"
            : "gemini";
        this.activeProvider = resolvedProv;
        this.activeVoiceId = streamRes.voiceId || CANONICAL_VOICE_ID;
        this.deps.onVoiceMeta?.({
          provider: resolvedProv,
          voiceId: this.activeVoiceId,
          model: streamRes.model,
        });
        this.log("tts_first_audio", {
          ttfaMs: streamRes.ttfaMs ?? Math.round(performance.now() - t0),
        });
        this.setState("READY");

        const outcome = await this.playPcmStream(streamRes.reader, streamRes.sampleRate, token);
        if (this.activeAbort === ac) this.activeAbort = null;
        if (this.isStale(token)) return;
        if (outcome === "ended") {
          this.lastFailedRequest = null;
          this.completeCleanly(responseId, opts.onComplete);
          return;
        }
        if (outcome === "blocked") {
          this.failWithoutFallback(
            opts,
            responseId,
            "Browser blocked audio autoplay — tap Retry Voice to hear Friday (Gemini Aoede).",
          );
          return;
        }
        this.failWithoutFallback(
          opts,
          responseId,
          "Friday's Gemini Aoede audio stream was interrupted. Text response preserved — tap Retry Voice.",
        );
        return;
      } catch (err) {
        if (this.isStale(token, ac)) {
          this.log("stale_event_ignored", { reason: "stream_aborted" });
          return;
        }
        const status = (err as { status?: number })?.status;
        // Only fall back to same-provider `/api/voice/tts` WAV if `/stream` endpoint returned 404/405
        if (status !== 404 && status !== 405) {
          if (this.activeTimeoutId !== null) {
            window.clearTimeout(this.activeTimeoutId);
            this.activeTimeoutId = null;
          }
          if (this.activeAbort === ac) this.activeAbort = null;
          const msg =
            err instanceof Error && err.message
              ? err.message
              : "Friday's Gemini Aoede voice service is temporarily unavailable.";
          this.failWithoutFallback(opts, responseId, msg);
          return;
        }
      }
    }

    // 2. Canonical batch Gemini Aoede WAV playback (same provider, same Aoede voice, zero fallback)
    let synthResult: SynthesizedAudioResult = { blob: null };
    let synthErrorMsg = "Friday's Gemini Aoede voice service is temporarily unavailable.";
    try {
      synthResult = await this.deps.synthesize(spoken, {
        lang: CANONICAL_LANG,
        voice_id: CANONICAL_VOICE_ID,
        rate,
        response_id: responseId,
        conversation_id: this.sessionId,
        client_id: this.clientId,
        priority: "interactive",
        signal: ac.signal,
      });
    } catch (err) {
      if (this.isStale(token, ac)) {
        this.log("stale_event_ignored", { reason: "synthesize_rejected_after_cancel" });
        return;
      }
      if (err instanceof Error && err.message) {
        synthErrorMsg = err.message;
      }
      synthResult = { blob: null };
    } finally {
      if (this.activeTimeoutId !== null) {
        window.clearTimeout(this.activeTimeoutId);
        this.activeTimeoutId = null;
      }
      if (this.activeAbort === ac) {
        this.activeAbort = null;
      }
    }

    if (this.isStale(token, ac)) {
      this.log("stale_event_ignored", { reason: "late_tts_response_discarded" });
      return;
    }

    this.activeBackendRequestId = synthResult.requestId || null;
    this.log("tts_generation_completed", { ttfaMs: Math.round(performance.now() - t0) });
    this.setState("READY");

    this.deps.onVoiceMeta?.({
      provider: "gemini",
      voiceId: synthResult.voiceId || CANONICAL_VOICE_ID,
      model: synthResult.model,
    });

    const blob = synthResult.blob;
    const canPlayBlob =
      Boolean(blob && blob.size > 0) && typeof URL.createObjectURL === "function";

    if (!canPlayBlob || !blob) {
      this.failWithoutFallback(opts, responseId, synthErrorMsg);
      return;
    }

    const outcome = await this.playAudioBlob(blob, token, responseId);
    if (this.isStale(token)) return;

    if (outcome === "ended") {
      this.lastFailedRequest = null;
      this.completeCleanly(responseId, opts.onComplete);
      return;
    }

    if (outcome === "blocked") {
      this.failWithoutFallback(
        opts,
        responseId,
        "Browser blocked audio autoplay — tap Retry Voice to hear Friday (Gemini Aoede).",
      );
      return;
    }

    this.failWithoutFallback(
      opts,
      responseId,
      "Audio playback failed for Friday's Gemini Aoede response. Text response preserved — tap Retry Voice.",
    );
  }

  private completeCleanly(responseId: string, onComplete?: () => void): void {
    const playedMs =
      this.playbackStartedAtMs !== null
        ? Math.max(0, Math.round(performance.now() - this.playbackStartedAtMs))
        : undefined;
    const reqId = this.activeBackendRequestId;
    this.setState("COMPLETED");
    this.log("playback_completed");
    if (this.deps.reportPlaybackState) {
      void this.deps
        .reportPlaybackState({
          request_id: reqId || undefined,
          response_id: responseId,
          client_id: this.clientId,
          state: "completed",
          played_audio_duration_ms: playedMs,
        })
        .catch(() => {});
    }
    this.setState("CLEANING_UP");
    this.releaseAudioResources();
    this.log("resource_cleanup_completed", { reason: "completed" });
    this.activeResponseId = null;
    this.activeTtsRequestId = null;
    this.activeBackendRequestId = null;
    this.playbackStartedAtMs = null;
    this.setState("IDLE");
    onComplete?.();
  }

  /**
   * Explicit failure path: NEVER silently switches to browser SpeechSynthesis or another voice.
   * Preserves the text response and exposes retry metadata.
   */
  private failWithoutFallback(
    opts: PlaybackStartOptions,
    responseId: string,
    message: string,
  ): void {
    this.lastFailedRequest = { ...opts, responseId };
    this.setState("FAILED");
    this.log("playback_failed", { reason: "gemini_tts_unavailable_no_fallback", error: message });
    if (this.deps.reportPlaybackState) {
      void this.deps
        .reportPlaybackState({
          response_id: responseId,
          client_id: this.clientId,
          state: "failed",
          reason: message.slice(0, 140),
        })
        .catch(() => {});
    }
    this.releaseAudioResources();
    this.activeResponseId = null;
    this.activeTtsRequestId = null;
    this.setState("IDLE");
    this.deps.onError?.(message, true);
  }

  private isStale(token: number, ac?: AbortController): boolean {
    return this.disposed || token !== this.generationToken || Boolean(ac?.signal.aborted);
  }

  private assertSingleAudioSource(): void {
    if (this.activeSourceCount > 0) {
      this.log("concurrency_invariant_violation", {
        reason: `activeSourceCount=${this.activeSourceCount}`,
      });
      this.releaseAudioResources();
    }
    this.activeSourceCount = 1;
  }

  private getOrCreateAudioContext(): AudioContext | null {
    if (typeof window === "undefined") return null;
    const Ctor =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!Ctor) return null;
    if (!this.activeAudioCtx || this.activeAudioCtx.state === "closed") {
      this.activeAudioCtx = new Ctor();
    }
    return this.activeAudioCtx;
  }

  private async playPcmStream(
    reader: ReadableStreamDefaultReader<Uint8Array>,
    sampleRate: number,
    token: number,
  ): Promise<"ended" | "failed" | "blocked" | "cancelled"> {
    if (this.isStale(token)) {
      void reader.cancel().catch(() => {});
      return "cancelled";
    }
    const ctx = this.getOrCreateAudioContext();
    if (!ctx) {
      void reader.cancel().catch(() => {});
      return "failed";
    }
    if (ctx.state === "suspended") {
      try {
        await Promise.race([
          ctx.resume(),
          new Promise<never>((_, reject) =>
            window.setTimeout(() => reject(new Error("AudioContext resume timed out")), 2500),
          ),
        ]);
      } catch {
        void reader.cancel().catch(() => {});
        return "blocked";
      }
    }
    if (this.isStale(token)) {
      void reader.cancel().catch(() => {});
      return "cancelled";
    }

    this.assertSingleAudioSource();
    this.activeReader = reader;
    this.playbackStartedAtMs = performance.now();
    this.setState("PLAYING");
    this.log("playback_started");
    if (this.activeResponseId && this.deps.reportPlaybackState) {
      void this.deps
        .reportPlaybackState({
          request_id: this.activeBackendRequestId || undefined,
          response_id: this.activeResponseId,
          client_id: this.clientId,
          state: "started",
        })
        .catch(() => {});
    }

    let leftoverByte: number | null = null;
    let nextStartTime = ctx.currentTime + 0.025;
    let scheduledAny = false;
    let lastNode: AudioBufferSourceNode | null = null;

    try {
      while (true) {
        let readTimeoutId: number | null = null;
        const { done, value } = await Promise.race([
          reader.read(),
          new Promise<never>((_, reject) => {
            readTimeoutId = window.setTimeout(
              () => reject(new Error("TTS PCM stream read timed out")),
              12_000,
            );
          }),
        ]).finally(() => {
          if (readTimeoutId !== null) window.clearTimeout(readTimeoutId);
        });
        if (this.isStale(token)) {
          this.releaseAudioResources();
          return "cancelled";
        }
        if (done) break;
        if (!value || value.byteLength === 0) continue;

        // Combine any trailing odd byte from previous chunk so Int16 LE alignment stays exact
        let bytes = value;
        if (leftoverByte !== null) {
          const merged = new Uint8Array(value.byteLength + 1);
          merged[0] = leftoverByte;
          merged.set(value, 1);
          bytes = merged;
          leftoverByte = null;
        }
        const usableLen = bytes.byteLength - (bytes.byteLength % 2);
        if (bytes.byteLength % 2 === 1) {
          leftoverByte = bytes[bytes.byteLength - 1];
        }
        if (usableLen < 2) continue;

        const sampleCount = usableLen / 2;
        const view = new DataView(bytes.buffer, bytes.byteOffset, usableLen);
        const audioBuf = ctx.createBuffer(1, sampleCount, sampleRate);
        const chan = audioBuf.getChannelData(0);
        for (let i = 0; i < sampleCount; i++) {
          chan[i] = view.getInt16(i * 2, true) / 32768;
        }

        const src = ctx.createBufferSource();
        src.buffer = audioBuf;
        src.connect(ctx.destination);
        const startAt = Math.max(ctx.currentTime + 0.01, nextStartTime);
        src.start(startAt);
        nextStartTime = startAt + audioBuf.duration;
        this.activeStreamNodes.push(src);
        lastNode = src;
        scheduledAny = true;
        src.onended = () => {
          const idx = this.activeStreamNodes.indexOf(src);
          if (idx >= 0) this.activeStreamNodes.splice(idx, 1);
          try {
            src.disconnect();
          } catch {}
        };
      }
    } catch {
      if (this.isStale(token)) {
        this.releaseAudioResources();
        return "cancelled";
      }
      this.releaseAudioResources();
      return "failed";
    } finally {
      if (this.activeReader === reader) this.activeReader = null;
    }

    if (!scheduledAny || !lastNode) {
      this.releaseAudioResources();
      return "failed";
    }

    // Wait for final scheduled PCM buffer to finish playing (or cancel immediately on barge-in)
    return new Promise((resolve) => {
      if (this.isStale(token)) {
        this.releaseAudioResources();
        resolve("cancelled");
        return;
      }
      let settled = false;
      let tailFailsafeId: number | null = null;
      const doneWait = (res: "ended" | "cancelled") => {
        if (settled) return;
        settled = true;
        if (tailFailsafeId !== null) {
          window.clearTimeout(tailFailsafeId);
          tailFailsafeId = null;
        }
        if (this.activePlaybackCancel === cancelWait) this.activePlaybackCancel = null;
        this.releaseAudioResources();
        resolve(res);
      };
      const cancelWait = () => doneWait("cancelled");
      this.activePlaybackCancel = cancelWait;

      const remainingMs = Math.max(0, (nextStartTime - ctx.currentTime) * 1000);
      if (remainingMs <= 12) {
        doneWait("ended");
        return;
      }
      // Bounded failsafe timer so suspended AudioContext / audio-device swap never leaves PLAYING stuck!
      tailFailsafeId = window.setTimeout(() => doneWait("ended"), Math.min(45_000, remainingMs + 2500));
      const prevOnEnded = lastNode!.onended;
      lastNode!.onended = (ev) => {
        prevOnEnded?.call(lastNode!, ev);
        doneWait("ended");
      };
    });
  }

  private playAudioBlob(
    blob: Blob,
    token: number,
    responseId: string,
  ): Promise<"ended" | "failed" | "blocked" | "cancelled"> {
    return new Promise((resolve) => {
      if (this.isStale(token)) {
        resolve("cancelled");
        return;
      }

      this.assertSingleAudioSource();

      const url = URL.createObjectURL(blob);
      this.activeObjectUrl = url;

      let settled = false;
      let playFailsafeId: number | null = window.setTimeout(() => done("ended"), 45_000);
      const done = (result: "ended" | "failed" | "blocked" | "cancelled") => {
        if (settled) return;
        settled = true;
        if (playFailsafeId !== null) {
          window.clearTimeout(playFailsafeId);
          playFailsafeId = null;
        }
        if (this.activePlaybackCancel === cancelPending) {
          this.activePlaybackCancel = null;
        }
        this.releaseAudioResources();
        resolve(result);
      };
      const cancelPending = () => done("cancelled");
      this.activePlaybackCancel = cancelPending;

      try {
        const audio = new Audio(url);
        this.activeAudio = audio;
        this.setState("PLAYING");
        this.log("playback_started");
        if (this.deps.reportPlaybackState) {
          void this.deps
            .reportPlaybackState({
              response_id: responseId,
              client_id: this.clientId,
              state: "started",
            })
            .catch(() => {});
        }

        audio.onended = () => done("ended");
        audio.onerror = () => {
          done(this.isStale(token) ? "cancelled" : "failed");
        };

        Promise.resolve(audio.play()).catch((err: unknown) => {
          if (this.isStale(token)) {
            done("cancelled");
            return;
          }
          const name = err instanceof Error ? err.name : "";
          done(name === "NotAllowedError" ? "blocked" : "failed");
        });
      } catch {
        done("failed");
      }
    });
  }
}
