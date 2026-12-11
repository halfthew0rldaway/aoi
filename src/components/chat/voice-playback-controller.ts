/**
 * Authoritative Single-Voice Playback Controller for AOI / Friday.
 *
 * Enforces the strict invariant:
 *   One conversation session -> One playback controller -> At most ONE active audio output.
 *
 * Eliminates:
 *   - Duplicate playback from repeated SSE `done` events (responseId deduplication)
 *   - Browser SpeechSynthesis firing on `audio.onerror` during `src = ""` cleanup
 *   - Watchdog resolving without cancelling `window.speechSynthesis`
 *   - Late/stale TTS responses overriding newer turns or cancelled sessions
 *   - Voice flip-flopping mid-conversation when Gemini hits 429 cooldown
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

export type TtsProviderName = "gemini" | "edge" | "espeak" | "browser" | "none";

export type VoiceDiagnosticEventType =
  | "session_created"
  | "tts_requested"
  | "tts_generation_completed"
  | "playback_started"
  | "playback_interrupted"
  | "playback_stopped"
  | "playback_completed"
  | "fallback_activated"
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
  reason?: string;
  error?: string;
}

export interface SynthesizedAudioResult {
  blob: Blob | null;
  engine?: TtsProviderName;
  voiceId?: string;
  fallbackFrom?: string;
}

export interface PlaybackStartOptions {
  text: string;
  responseId?: string;
  sessionId?: string;
  lang: string;
  voiceId: string;
  rate: number;
  selectedBrowserVoiceUri?: string;
  browserVoices?: SpeechSynthesisVoice[];
  onComplete?: () => void;
}

export interface VoicePlaybackControllerDeps {
  synthesize: (
    text: string,
    opts: { lang: string; voice_id?: string; rate: number; signal: AbortSignal },
  ) => Promise<SynthesizedAudioResult>;
  onStateChange?: (state: PlaybackState, isSpeaking: boolean) => void;
  onVoiceMeta?: (meta: {
    provider: TtsProviderName;
    voiceId?: string;
    fallbackFrom?: string;
  }) => void;
  onError?: (message: string) => void;
  ttsTimeoutMs?: number;
  browserWatchdogMs?: number;
}

let globalControllerSeq = 0;

function nextId(prefix: string): string {
  globalControllerSeq += 1;
  return `${prefix}-${Date.now().toString(36)}-${globalControllerSeq}`;
}

function splitSpeechChunks(text: string, maxLen = 220): string[] {
  if (text.length <= maxLen) return [text];
  const sentences = text.split(/(?<=[.!?])\s+/);
  const chunks: string[] = [];
  let buf = "";
  for (const s of sentences) {
    if ((buf + " " + s).trim().length <= maxLen) {
      buf = (buf + " " + s).trim();
    } else {
      if (buf) chunks.push(buf);
      buf = s.slice(0, maxLen);
    }
  }
  if (buf) chunks.push(buf);
  return chunks.length > 0 ? chunks : [text.slice(0, maxLen)];
}

export class VoicePlaybackController {
  readonly controllerId: string;
  private sessionId: string;
  private state: PlaybackState = "IDLE";
  private generationToken = 0;
  private activeResponseId: string | null = null;
  private activeTtsRequestId: string | null = null;
  private activeProvider: TtsProviderName = "none";
  private activeVoiceId = "";
  /** Pinned fallback voice for the current session to prevent Gemini<->Edge flip-flopping. */
  private sessionFallbackVoiceId: string | null = null;
  private handledResponseIds = new Set<string>();

  private activeAbort: AbortController | null = null;
  private activeTimeoutId: number | null = null;
  private activeWatchdogId: number | null = null;
  private activeAudio: HTMLAudioElement | null = null;
  private activeObjectUrl: string | null = null;
  private activePlaybackCancel: (() => void) | null = null;
  private activeSourceCount = 0;
  private disposed = false;

  private diagnostics: VoiceDiagnosticEvent[] = [];
  private readonly maxDiagnostics = 80;
  private readonly deps: VoicePlaybackControllerDeps;

  constructor(deps: VoicePlaybackControllerDeps, initialSessionId?: string) {
    this.deps = deps;
    this.controllerId = nextId("vpc");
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

  /** Reset session identity (e.g. when switching conversations or explicitly changing voice preset). */
  resetSession(newSessionId?: string, reason = "session_reset"): void {
    this.stop(reason, "CANCELLED");
    this.sessionId = newSessionId || nextId("vsess");
    this.sessionFallbackVoiceId = null;
    this.handledResponseIds.clear();
    this.log("session_created", { reason });
  }

  /** Clear any session-pinned fallback voice (call when user manually picks a new voice preset). */
  clearVoiceLock(): void {
    this.sessionFallbackVoiceId = null;
  }

  private setState(next: PlaybackState): void {
    this.state = next;
    const speaking = next === "GENERATING" || next === "READY" || next === "PLAYING";
    this.deps.onStateChange?.(next, speaking);
  }

  private log(
    eventType: VoiceDiagnosticEventType,
    extra?: { reason?: string; error?: string },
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
      ...(extra?.reason ? { reason: extra.reason } : {}),
      ...(extra?.error ? { error: extra.error } : {}),
    };
    this.diagnostics.push(entry);
    if (this.diagnostics.length > this.maxDiagnostics) {
      this.diagnostics.shift();
    }
  }

  private browserSynthAvailable(): boolean {
    return (
      typeof window !== "undefined" &&
      typeof window.speechSynthesis !== "undefined" &&
      typeof window.SpeechSynthesisUtterance !== "undefined"
    );
  }

  private cancelBrowserSynth(): void {
    if (!this.browserSynthAvailable()) return;
    try {
      window.speechSynthesis.cancel();
    } catch {
      // ignore
    }
  }

  private releaseAudioResources(): void {
    if (this.activeTimeoutId !== null) {
      window.clearTimeout(this.activeTimeoutId);
      this.activeTimeoutId = null;
    }
    if (this.activeWatchdogId !== null) {
      window.clearTimeout(this.activeWatchdogId);
      this.activeWatchdogId = null;
    }
    if (this.activeAudio) {
      const audio = this.activeAudio;
      this.activeAudio = null;
      // CRITICAL: detach handlers BEFORE clearing src so browsers do NOT fire spurious onerror -> browser fallback!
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
    this.cancelBrowserSynth();
    this.activeSourceCount = 0;
    if (this.activePlaybackCancel) {
      const cancelPending = this.activePlaybackCancel;
      this.activePlaybackCancel = null;
      cancelPending();
    }
  }

  /**
   * Immediately stop and invalidate any in-flight generation or active audio playback.
   */
  stop(
    reason = "user_stopped",
    terminalState: "INTERRUPTED" | "CANCELLED" = "CANCELLED",
  ): void {
    const wasActive =
      this.state === "GENERATING" ||
      this.state === "READY" ||
      this.state === "PLAYING" ||
      this.activeAbort !== null ||
      this.activeAudio !== null;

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
      this.setState("CLEANING_UP");
    }

    this.releaseAudioResources();
    this.activeResponseId = null;
    this.activeTtsRequestId = null;

    if (wasActive) {
      this.log("resource_cleanup_completed", { reason });
    }
    this.setState("IDLE");
  }

  /** Interrupt active playback (e.g. user starts speaking or sends a new message). */
  interrupt(reason = "user_interrupted"): void {
    this.stop(reason, "INTERRUPTED");
  }

  /** Permanently dispose controller on unmount. */
  dispose(): void {
    this.disposed = true;
    this.stop("component_unmount", "CANCELLED");
  }

  /**
   * Authoritative single-response playback entrypoint.
   * Deduplicates by `responseId`, supersedes any older playback, generates audio once,
   * and enforces at-most-one audible source.
   */
  async playResponse(opts: PlaybackStartOptions): Promise<void> {
    if (this.disposed) return;

    const spoken = (opts.text || "").trim();
    if (!spoken) {
      opts.onComplete?.();
      return;
    }

    // If caller switched conversations, reset session cleanly
    if (opts.sessionId && opts.sessionId !== this.sessionId) {
      this.resetSession(opts.sessionId, "conversation_switched");
    }

    const responseId = opts.responseId || nextId("resp");

    // Reject duplicate playback requests for the exact same responseId within this session
    if (opts.responseId && this.handledResponseIds.has(opts.responseId)) {
      this.log("duplicate_playback_rejected", { reason: `duplicate_response:${opts.responseId}` });
      return;
    }

    // Supersede any existing active/pending playback before starting the new response
    if (
      this.state === "GENERATING" ||
      this.state === "READY" ||
      this.state === "PLAYING" ||
      this.activeAudio !== null ||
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
    const effectiveVoiceId = this.sessionFallbackVoiceId || opts.voiceId || "";

    this.activeResponseId = responseId;
    this.activeTtsRequestId = reqId;
    this.activeVoiceId = effectiveVoiceId;
    this.activeProvider = effectiveVoiceId.startsWith("gemini:") ? "gemini" : "edge";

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

    let synthResult: SynthesizedAudioResult = { blob: null };
    try {
      synthResult = await this.deps.synthesize(spoken, {
        lang: opts.lang,
        voice_id: effectiveVoiceId || undefined,
        rate: opts.rate,
        signal: ac.signal,
      });
    } catch (err) {
      if (this.isStale(token, ac)) {
        this.log("stale_event_ignored", { reason: "synthesize_rejected_after_cancel" });
        return;
      }
      synthResult = { blob: null };
      this.log("playback_failed", {
        reason: "tts_request_error",
        error: err instanceof Error ? err.message : "TTS synthesis failed",
      });
    } finally {
      if (this.activeTimeoutId !== null) {
        window.clearTimeout(this.activeTimeoutId);
        this.activeTimeoutId = null;
      }
      if (this.activeAbort === ac) {
        this.activeAbort = null;
      }
    }

    // Re-check staleness after async TTS generation returns
    if (this.isStale(token, ac)) {
      this.log("stale_event_ignored", { reason: "late_tts_response_discarded" });
      return;
    }

    this.log("tts_generation_completed");
    this.setState("READY");

    // Apply server-resolved voice metadata and pin fallback voice for the session
    if (synthResult.engine) {
      this.activeProvider = synthResult.engine;
    }
    if (synthResult.voiceId) {
      this.activeVoiceId = synthResult.voiceId;
    }
    if (synthResult.fallbackFrom && synthResult.voiceId) {
      this.sessionFallbackVoiceId = synthResult.voiceId;
      this.log("fallback_activated", {
        reason: `${synthResult.fallbackFrom} -> ${synthResult.voiceId}`,
      });
    }
    if (synthResult.engine || synthResult.voiceId || synthResult.fallbackFrom) {
      this.deps.onVoiceMeta?.({
        provider: this.activeProvider,
        voiceId: synthResult.voiceId,
        fallbackFrom: synthResult.fallbackFrom,
      });
    }

    const blob = synthResult.blob;
    const canPlayBlob =
      Boolean(blob && blob.size > 0) && typeof URL.createObjectURL === "function";

    if (canPlayBlob && blob) {
      const outcome = await this.playAudioBlob(blob, token);
      if (this.isStale(token)) {
        return;
      }
      if (outcome === "fallback") {
        this.log("fallback_activated", { reason: "audio_element_failed_browser_fallback" });
        await this.playBrowserSpeech(spoken, opts, token);
      } else if (outcome === "blocked") {
        this.setState("FAILED");
        this.setState("IDLE");
        return;
      }
    } else {
      this.log("fallback_activated", { reason: "empty_or_failed_tts_blob_browser_fallback" });
      await this.playBrowserSpeech(spoken, opts, token);
    }

    if (this.isStale(token)) {
      return;
    }

    this.setState("COMPLETED");
    this.log("playback_completed");
    this.setState("CLEANING_UP");
    this.releaseAudioResources();
    this.log("resource_cleanup_completed", { reason: "completed" });
    this.activeResponseId = null;
    this.activeTtsRequestId = null;
    this.setState("IDLE");
    opts.onComplete?.();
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

  private playAudioBlob(
    blob: Blob,
    token: number,
  ): Promise<"ended" | "fallback" | "blocked" | "cancelled"> {
    return new Promise((resolve) => {
      if (this.isStale(token)) {
        resolve("cancelled");
        return;
      }

      // Ensure browser speechSynthesis is silent before starting HTMLAudioElement
      this.cancelBrowserSynth();
      this.assertSingleAudioSource();

      const url = URL.createObjectURL(blob);
      this.activeObjectUrl = url;

      let settled = false;
      const done = (result: "ended" | "fallback" | "blocked" | "cancelled") => {
        if (settled) return;
        settled = true;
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

        audio.onended = () => done("ended");
        audio.onerror = () => {
          if (this.isStale(token)) {
            done("cancelled");
          } else {
            done("fallback");
          }
        };

        Promise.resolve(audio.play()).catch((err: unknown) => {
          if (this.isStale(token)) {
            done("cancelled");
            return;
          }
          const name = err instanceof Error ? err.name : "";
          if (name === "NotAllowedError") {
            this.deps.onError?.(
              "Browser blocked audio autoplay — tap Speak or the orb to play Friday's voice.",
            );
            done("blocked");
            return;
          }
          done("fallback");
        });
      } catch {
        done("fallback");
      }
    });
  }

  private playBrowserSpeech(
    spoken: string,
    opts: PlaybackStartOptions,
    token: number,
  ): Promise<void> {
    return new Promise((resolve) => {
      if (!this.browserSynthAvailable() || this.isStale(token)) {
        resolve();
        return;
      }

      this.releaseAudioResources();
      this.assertSingleAudioSource();
      this.activeProvider = "browser";
      this.activeVoiceId = opts.selectedBrowserVoiceUri || "browser:default";
      this.deps.onVoiceMeta?.({ provider: "browser", voiceId: "Browser Fallback Speech" });
      this.setState("PLAYING");
      this.log("playback_started");

      const chunks = splitSpeechChunks(spoken);
      let idx = 0;
      let settled = false;

      const done = () => {
        if (settled) return;
        settled = true;
        if (this.activePlaybackCancel === done) {
          this.activePlaybackCancel = null;
        }
        if (this.activeWatchdogId !== null) {
          window.clearTimeout(this.activeWatchdogId);
          this.activeWatchdogId = null;
        }
        this.activeSourceCount = 0;
        resolve();
      };
      this.activePlaybackCancel = done;

      const speakNext = () => {
        if (this.isStale(token) || idx >= chunks.length) {
          done();
          return;
        }
        const chunk = chunks[idx];
        idx += 1;

        try {
          const utterance = new SpeechSynthesisUtterance(chunk);
          utterance.lang = opts.lang === "auto" ? "id-ID" : opts.lang;
          utterance.rate = opts.rate;
          const chosen = opts.browserVoices?.find(
            (v) => v.voiceURI === opts.selectedBrowserVoiceUri,
          );
          if (chosen) {
            utterance.voice = chosen;
          }

          if (this.activeWatchdogId !== null) {
            window.clearTimeout(this.activeWatchdogId);
          }
          this.activeWatchdogId = window.setTimeout(() => {
            // CRITICAL: cancel browser speechSynthesis on watchdog timeout so it NEVER overlaps the next turn!
            this.cancelBrowserSynth();
            done();
          }, this.deps.browserWatchdogMs ?? 22000);

          utterance.onend = () => {
            if (this.activeWatchdogId !== null) {
              window.clearTimeout(this.activeWatchdogId);
              this.activeWatchdogId = null;
            }
            speakNext();
          };
          utterance.onerror = () => {
            if (this.activeWatchdogId !== null) {
              window.clearTimeout(this.activeWatchdogId);
              this.activeWatchdogId = null;
            }
            done();
          };
          window.speechSynthesis.speak(utterance);
        } catch {
          done();
        }
      };

      try {
        this.cancelBrowserSynth();
        speakNext();
      } catch {
        done();
      }
    });
  }
}
