import * as React from "react";

import { stripMarkdownForSpeech } from "@/components/chat/chat-storage";
import {
  VoicePlaybackController,
  type PlaybackState,
  type TtsProviderName,
  type VoiceDiagnosticEvent,
} from "@/components/chat/voice-playback-controller";
import { nexusApi } from "@/lib/api";

export type VoiceLanguage = "en-GB" | "auto" | "en-US" | "id-ID";

export const CANONICAL_FRIDAY_VOICE_ID = "deepgram:jess";
export const CANONICAL_FRIDAY_VOICE_LABEL = "Friday · Deepgram Jess (American English)";

export const VOICE_PRESETS = [
  { id: "deepgram:jess", label: "Friday · Deepgram Jess (American English)" },
  { id: "deepgram:sienna", label: "Friday · Deepgram Sienna (American English)" },
] as const;

const STORAGE_VOICE_PRESET_KEY = "nexus_friday_voice_v1";
const STORAGE_VOICE_LANG_KEY = "nexus_friday_lang_v1";
const STORAGE_VOICE_RATE_KEY = "nexus_friday_rate_v1";
const STORAGE_VOICE_AUTOSPEAK_KEY = "nexus_friday_autospeak_v1";

export function getSavedVoiceConfig(): {
  voiceId: string;
  lang: VoiceLanguage;
  rate: number;
} {
  // Always enforce Friday's single canonical Gemini Aoede identity (never legacy Kore/Edge/browser)
  const voiceId = CANONICAL_FRIDAY_VOICE_ID;
  const rawLang = readStorageStr(STORAGE_VOICE_LANG_KEY, "en-GB");
  const lang: VoiceLanguage =
    rawLang === "en-GB" || rawLang === "en-US" || rawLang === "id-ID" || rawLang === "auto"
      ? rawLang
      : "en-GB";
  const n = Number(readStorageStr(STORAGE_VOICE_RATE_KEY, "1.0"));
  const rate = Number.isFinite(n) && n >= 0.75 && n <= 1.5 ? n : 1.0;
  return { voiceId, lang, rate };
}

function readStorageStr(key: string, fallback: string): string {
  if (typeof window === "undefined" || !window.localStorage) return fallback;
  try {
    return window.localStorage.getItem(key) ?? fallback;
  } catch {
    return fallback;
  }
}

function writeStorageStr(key: string, value: string): void {
  if (typeof window === "undefined" || !window.localStorage) return;
  try {
    window.localStorage.setItem(key, value);
  } catch {
    // ignore storage quota
  }
}

interface SpeechRecognitionAlternativeLike {
  transcript: string;
  confidence?: number;
}

interface SpeechRecognitionResultLike {
  isFinal: boolean;
  length: number;
  [index: number]: SpeechRecognitionAlternativeLike;
}

interface SpeechRecognitionEventLike {
  resultIndex: number;
  results: {
    length: number;
    [index: number]: SpeechRecognitionResultLike;
  };
}

interface SpeechRecognitionErrorEventLike {
  error: string;
}

interface SpeechRecognitionLike {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  maxAlternatives?: number;
  onstart: (() => void) | null;
  onend: (() => void) | null;
  onerror: ((event: SpeechRecognitionErrorEventLike) => void) | null;
  onresult: ((event: SpeechRecognitionEventLike) => void) | null;
  start: () => void;
  stop: () => void;
  abort: () => void;
}

type SpeechRecognitionCtor = new () => SpeechRecognitionLike;

function getSpeechRecognitionCtor(): SpeechRecognitionCtor | null {
  if (typeof window === "undefined") return null;
  const win = window as unknown as {
    SpeechRecognition?: SpeechRecognitionCtor;
    webkitSpeechRecognition?: SpeechRecognitionCtor;
  };
  return win.SpeechRecognition ?? win.webkitSpeechRecognition ?? null;
}

function canRecordMedia(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof navigator !== "undefined" &&
    Boolean(navigator.mediaDevices?.getUserMedia) &&
    typeof MediaRecorder !== "undefined"
  );
}

export interface UseFridayVoiceOptions {
  onFinalTranscript?: (text: string) => void;
}

export interface FridayVoiceControls {
  sttSupported: boolean;
  ttsSupported: boolean;
  isListening: boolean;
  isTranscribing: boolean;
  isSpeaking: boolean;
  playbackState: PlaybackState;
  ttsBackend: "deepgram" | "gemini";
  sttProvider: string;
  geminiVoiceStatus: string;
  connectingProvider: boolean;
  providerDisconnected: boolean;
  activeVoiceLabel: string;
  voiceFallbackNotice: string | null;
  canRetrySpeech: boolean;
  retryLastSpeech: () => void;
  openclawSynced: boolean;
  interimTranscript: string;
  audioLevel: number;
  lang: VoiceLanguage;
  setLang: (lang: VoiceLanguage) => void;
  voicePreset: string;
  setVoicePreset: (voiceId: string) => void;
  autoSpeak: boolean;
  setAutoSpeak: (next: boolean) => void;
  speechRate: number;
  setSpeechRate: (rate: number) => void;
  voices: SpeechSynthesisVoice[];
  selectedVoiceUri: string;
  setSelectedVoiceUri: (uri: string) => void;
  voiceError: string | null;
  clearVoiceError: () => void;
  startListening: (overrideCallback?: (text: string) => void) => Promise<void>;
  stopListening: () => void;
  speak: (
    text: string,
    onComplete?: () => void,
    meta?: { responseId?: string; sessionId?: string },
  ) => void;
  beginSpeechStream: () => void;
  enqueueSpeech: (chunkText: string) => void;
  flushSpeechQueue: (tailText: string, onComplete?: () => void) => void;
  stopSpeaking: (reason?: string) => void;
  resetVoiceSession: (sessionId?: string) => void;
  getVoiceDiagnostics: () => readonly VoiceDiagnosticEvent[];
}

export function useFridayVoice(
  options: UseFridayVoiceOptions = {},
): FridayVoiceControls {
  const browserSttAvailable = React.useMemo(
    () => getSpeechRecognitionCtor() !== null,
    [],
  );
  const recorderSttAvailable = React.useMemo(() => canRecordMedia(), []);
  const sttSupported = browserSttAvailable || recorderSttAvailable;

  const ttsSupported = typeof window !== "undefined";

  const initialVoicePreset = CANONICAL_FRIDAY_VOICE_ID;
  const [isListening, setIsListening] = React.useState(false);
  const [isTranscribing, setIsTranscribing] = React.useState(false);
  const [isSpeaking, setIsSpeaking] = React.useState(false);
  const [playbackState, setPlaybackState] = React.useState<PlaybackState>("IDLE");
  const [ttsBackend, setTtsBackend] = React.useState<"deepgram" | "gemini">("deepgram");
  const [sttProvider, setSttProvider] = React.useState<string>("deepgram_nova3");
  const [geminiVoiceStatus, setGeminiVoiceStatus] = React.useState<string>("disabled_temporarily");
  const [connectingProvider, setConnectingProvider] = React.useState(false);
  const [providerDisconnected, setProviderDisconnected] = React.useState(false);
  const [activeVoiceLabel, setActiveVoiceLabel] = React.useState(CANONICAL_FRIDAY_VOICE_LABEL);
  const [voiceFallbackNotice] = React.useState<string | null>(null);
  const [canRetrySpeech, setCanRetrySpeech] = React.useState(false);
  const [openclawSynced, setOpenclawSynced] = React.useState(false);
  const [interimTranscript, setInterimTranscript] = React.useState("");
  const [audioLevel, setAudioLevel] = React.useState(0);

  const [lang, setLangState] = React.useState<VoiceLanguage>(() => {
    const saved = readStorageStr(STORAGE_VOICE_LANG_KEY, "en-GB");
    return saved === "en-GB" || saved === "en-US" || saved === "id-ID" || saved === "auto"
      ? saved
      : "en-GB";
  });
  const [voicePreset, setVoicePresetState] = React.useState<string>(initialVoicePreset);
  const [autoSpeak, setAutoSpeakState] = React.useState<boolean>(() => {
    return readStorageStr(STORAGE_VOICE_AUTOSPEAK_KEY, "true") !== "false";
  });
  const [speechRate, setSpeechRateState] = React.useState<number>(() => {
    const n = Number(readStorageStr(STORAGE_VOICE_RATE_KEY, "1.0"));
    return Number.isFinite(n) && n >= 0.75 && n <= 1.5 ? n : 1.0;
  });

  const [voices] = React.useState<SpeechSynthesisVoice[]>([]);
  const [selectedVoiceUri, setSelectedVoiceUri] = React.useState("");
  const [voiceError, setVoiceError] = React.useState<string | null>(null);

  const syncPrefsRemote = React.useCallback(
    (patch: {
      voice_preset?: string;
      voice_lang?: string;
      voice_rate?: number;
      auto_speak?: boolean;
    }) => {
      void nexusApi
        .savePreferences(patch)
        .then((res) => {
          if (res?.ok) {
            setOpenclawSynced(Boolean(res.sync?.openclaw_reachable));
          }
        })
        .catch(() => {
          // offline / unauthenticated fallback stays in localStorage
        });
    },
    [],
  );

  const setLang = React.useCallback(
    (next: VoiceLanguage) => {
      setLangState(next);
      writeStorageStr(STORAGE_VOICE_LANG_KEY, next);
      syncPrefsRemote({ voice_lang: next });
    },
    [syncPrefsRemote],
  );

  const setVoicePreset = React.useCallback(
    (_next: string) => {
      controllerRef.current?.clearVoiceLock();
      setVoicePresetState(CANONICAL_FRIDAY_VOICE_ID);
      writeStorageStr(STORAGE_VOICE_PRESET_KEY, CANONICAL_FRIDAY_VOICE_ID);
      setActiveVoiceLabel(CANONICAL_FRIDAY_VOICE_LABEL);
      syncPrefsRemote({ voice_preset: CANONICAL_FRIDAY_VOICE_ID });
    },
    [syncPrefsRemote],
  );

  const setAutoSpeak = React.useCallback(
    (next: boolean) => {
      setAutoSpeakState(next);
      writeStorageStr(STORAGE_VOICE_AUTOSPEAK_KEY, String(next));
      syncPrefsRemote({ auto_speak: next });
    },
    [syncPrefsRemote],
  );

  const setSpeechRate = React.useCallback(
    (next: number) => {
      const clamped = Math.max(0.75, Math.min(1.5, Number(next) || 1.06));
      setSpeechRateState(clamped);
      writeStorageStr(STORAGE_VOICE_RATE_KEY, String(clamped));
      syncPrefsRemote({ voice_rate: clamped });
    },
    [syncPrefsRemote],
  );

  const recognitionRef = React.useRef<SpeechRecognitionLike | null>(null);
  const recorderRef = React.useRef<MediaRecorder | null>(null);
  const recorderChunksRef = React.useRef<Blob[]>([]);
  const streamRef = React.useRef<MediaStream | null>(null);
  const audioCtxRef = React.useRef<AudioContext | null>(null);
  const rafRef = React.useRef<number | null>(null);
  const maxRecTimerRef = React.useRef<number | null>(null);
  const startingListenRef = React.useRef(false);
  const listenGenRef = React.useRef(0);
  const sttAbortRef = React.useRef<AbortController | null>(null);
  const bufferedStreamChunksRef = React.useRef<string[]>([]);

  const controllerRef = React.useRef<VoicePlaybackController | null>(null);
  if (!controllerRef.current) {
    controllerRef.current = new VoicePlaybackController({
      synthesizeStream: async (spoken, opts) => {
        return nexusApi.synthesizeSpeechStream(spoken, opts);
      },
      synthesize: async (spoken, opts) => {
        const blob = await nexusApi.synthesizeSpeechBlob(spoken, opts);
        if (!blob) return { blob: null };
        const enriched = blob as Blob & {
          requestId?: string;
          voiceEngine?: TtsProviderName;
          voiceId?: string;
          voiceModel?: string;
        };
        return {
          blob,
          requestId: enriched.requestId,
          engine: (enriched.voiceEngine === "gemini" ? "gemini" : "deepgram") as TtsProviderName,
          voiceId: enriched.voiceId || CANONICAL_FRIDAY_VOICE_ID,
          model: enriched.voiceModel,
        };
      },
      claimPlayback: async (payload) => {
        return nexusApi.claimVoicePlayback(payload);
      },
      reportPlaybackState: async (payload) => {
        return nexusApi.reportVoicePlaybackState(payload);
      },
      cancelGeneration: async (payload) => {
        return nexusApi.cancelVoiceGeneration(payload);
      },
      onStateChange: (nextState, speaking) => {
        setPlaybackState(nextState);
        setIsSpeaking(speaking);
        if (nextState === "PLAYING" || nextState === "COMPLETED") {
          setCanRetrySpeech(false);
          setVoiceError(null);
          setProviderDisconnected(false);
        }
      },
      onVoiceMeta: ({ provider, voiceId }) => {
        if (provider === "gemini") {
          setTtsBackend("gemini");
          setActiveVoiceLabel("Friday · Gemini Aoede (British English)");
        } else {
          setTtsBackend("deepgram");
          setActiveVoiceLabel(
            voiceId?.includes("sienna")
              ? "Friday · Deepgram Sienna (American English)"
              : "Friday · Deepgram Jess (American English)",
          );
        }
      },
      onError: (msg, canRetry) => {
        setVoiceError(msg);
        setCanRetrySpeech(Boolean(canRetry));
      },
    });
  }

  const onFinalRef = React.useRef(options.onFinalTranscript);
  const overrideCallbackRef = React.useRef<((text: string) => void) | null>(
    null,
  );

  React.useEffect(() => {
    onFinalRef.current = options.onFinalTranscript;
  }, [options.onFinalTranscript]);

  const emitTranscript = React.useCallback((text: string) => {
    const cleaned = text.trim();
    if (!cleaned) return;
    const override = overrideCallbackRef.current;
    overrideCallbackRef.current = null;
    if (override) {
      override(cleaned);
    } else {
      onFinalRef.current?.(cleaned);
    }
  }, []);

  const stopMicMeter = React.useCallback(() => {
    if (rafRef.current !== null) {
      window.cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }
    if (maxRecTimerRef.current !== null) {
      window.clearTimeout(maxRecTimerRef.current);
      maxRecTimerRef.current = null;
    }
    if (streamRef.current) {
      for (const track of streamRef.current.getTracks()) {
        track.stop();
      }
      streamRef.current = null;
    }
    if (audioCtxRef.current) {
      void audioCtxRef.current.close().catch(() => {});
      audioCtxRef.current = null;
    }
    setAudioLevel(0);
  }, []);

  const attachMicMeter = React.useCallback(
    (stream: MediaStream, onSilenceAutoStop?: () => void) => {
      try {
        const AudioCtx =
          window.AudioContext ||
          (window as unknown as { webkitAudioContext?: typeof AudioContext })
            .webkitAudioContext;
        if (!AudioCtx) return;
        const ctx = new AudioCtx();
        audioCtxRef.current = ctx;
        const source = ctx.createMediaStreamSource(stream);
        const analyser = ctx.createAnalyser();
        analyser.fftSize = 512;
        analyser.smoothingTimeConstant = 0.35;
        source.connect(analyser);
        const data = new Uint8Array(analyser.frequencyBinCount);

        // Focus VAD on human speech band (300 Hz - 3400 Hz) to ignore fan/AC rumble
        const hzPerBin = (ctx.sampleRate || 48000) / analyser.fftSize;
        const minBin = Math.max(1, Math.floor(300 / hzPerBin));
        const maxBin = Math.min(data.length - 1, Math.ceil(3400 / hzPerBin));
        const bandCount = Math.max(1, maxBin - minBin + 1);

        const startedAt = Date.now();
        let heardSpeech = false;
        let lastSoundAt = startedAt;
        let noiseFloor = 0.02;
        let noiseSamples = 0;

        const sample = () => {
          analyser.getByteFrequencyData(data);
          let sum = 0;
          for (let i = minBin; i <= maxBin; i += 1) {
            sum += data[i];
          }
          const level = Math.min(1, (sum / bandCount / 255) * 2.8);
          setAudioLevel(level);

          if (onSilenceAutoStop) {
            const now = Date.now();
            const elapsed = now - startedAt;
            if (elapsed < 350) {
              noiseSamples += 1;
              noiseFloor = noiseFloor + (level - noiseFloor) / noiseSamples;
            }
            const speechThreshold = Math.max(0.045, Math.min(0.18, noiseFloor * 1.9));
            if (level > speechThreshold) {
              heardSpeech = true;
              lastSoundAt = now;
            } else if (
              heardSpeech &&
              elapsed > 950 &&
              now - lastSoundAt > 1450
            ) {
              onSilenceAutoStop();
              return;
            } else if (!heardSpeech && elapsed > 6500) {
              onSilenceAutoStop();
              return;
            }
          }

          rafRef.current = window.requestAnimationFrame(sample);
        };
        rafRef.current = window.requestAnimationFrame(sample);
      } catch {
        // Progressive meter only
      }
    },
    [],
  );

  const startMicMeter = React.useCallback(async () => {
    if (
      typeof navigator === "undefined" ||
      !navigator.mediaDevices ||
      typeof navigator.mediaDevices.getUserMedia !== "function"
    ) {
      return;
    }
    const gen = listenGenRef.current;
    try {
      let stream: MediaStream;
      try {
        stream = await navigator.mediaDevices.getUserMedia({
          audio: {
            echoCancellation: true,
            noiseSuppression: true,
            autoGainControl: true,
            channelCount: 1,
          },
        });
      } catch {
        stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      }
      if (gen !== listenGenRef.current) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }
      streamRef.current = stream;
      attachMicMeter(stream);
    } catch {
      // Progressive enhancement
    }
  }, [attachMicMeter]);

  const stopSpeaking = React.useCallback((reason = "user_stopped") => {
    bufferedStreamChunksRef.current = [];
    controllerRef.current?.stop(reason, reason.includes("interrupt") ? "INTERRUPTED" : "CANCELLED");
  }, []);

  const resetVoiceSession = React.useCallback((sessionId?: string) => {
    bufferedStreamChunksRef.current = [];
    controllerRef.current?.resetSession(sessionId, "conversation_switched");
  }, []);

  const getVoiceDiagnostics = React.useCallback(
    () => controllerRef.current?.getDiagnostics() ?? [],
    [],
  );

  const stopListening = React.useCallback(() => {
    // Bump listen generation FIRST so any pending getUserMedia / recorder.onstop / STT upload is discarded!
    listenGenRef.current += 1;
    startingListenRef.current = false;
    if (sttAbortRef.current) {
      try {
        sttAbortRef.current.abort();
      } catch {}
      sttAbortRef.current = null;
    }
    if (recognitionRef.current) {
      const rec = recognitionRef.current;
      recognitionRef.current = null;
      rec.onresult = null;
      rec.onend = null;
      rec.onerror = null;
      try {
        rec.abort();
      } catch {
        try {
          rec.stop();
        } catch {}
      }
    }
    if (recorderRef.current) {
      const mr = recorderRef.current;
      recorderRef.current = null;
      mr.onstop = null;
      mr.ondataavailable = null;
      recorderChunksRef.current = [];
      if (mr.state !== "inactive") {
        try {
          mr.stop();
        } catch {
          // ignore
        }
      }
    }
    stopMicMeter();
    setConnectingProvider(false);
    setIsTranscribing(false);
    setIsListening(false);
    setInterimTranscript("");
  }, [stopMicMeter]);

  const startMediaRecorderStt = React.useCallback(async (myGen = listenGenRef.current) => {
    if (!canRecordMedia()) {
      setVoiceError(
        "Microphone recording is unavailable in this browser (HTTPS required on non-localhost). Type your message instead.",
      );
      return;
    }
    const getUserMediaBounded = (constraints: MediaStreamConstraints) =>
      Promise.race([
        navigator.mediaDevices.getUserMedia(constraints),
        new Promise<never>((_, reject) =>
          window.setTimeout(() => reject(new Error("Microphone initialization timed out.")), 6000),
        ),
      ]);
    try {
      let stream: MediaStream;
      try {
        stream = await getUserMediaBounded({
          audio: {
            echoCancellation: true,
            noiseSuppression: true,
            autoGainControl: true,
            channelCount: 1,
          },
        });
      } catch {
        if (myGen !== listenGenRef.current) return;
        stream = await getUserMediaBounded({ audio: true });
      }
      if (myGen !== listenGenRef.current) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }
      streamRef.current = stream;
      const mimeType = [
        "audio/webm;codecs=opus",
        "audio/webm",
        "audio/ogg;codecs=opus",
      ].find(
        (m) =>
          typeof MediaRecorder.isTypeSupported === "function" &&
          MediaRecorder.isTypeSupported(m),
      );
      const recorder = mimeType
        ? new MediaRecorder(stream, { mimeType })
        : new MediaRecorder(stream);

      recorderChunksRef.current = [];
      recorderRef.current = recorder;

      recorder.ondataavailable = (ev) => {
        if (myGen !== listenGenRef.current) return;
        if (ev.data && ev.data.size > 0) {
          recorderChunksRef.current.push(ev.data);
        }
      };

      recorder.onstop = async () => {
        const chunks = recorderChunksRef.current;
        const type = recorder.mimeType || "audio/webm";
        recorderChunksRef.current = [];
        if (recorderRef.current === recorder) recorderRef.current = null;
        stopMicMeter();
        if (myGen !== listenGenRef.current) return;
        setIsListening(false);
        setInterimTranscript("");

        if (chunks.length === 0) return;
        const blob = new Blob(chunks, { type });
        if (blob.size < 128) return;

        const sttAc = new AbortController();
        sttAbortRef.current = sttAc;
        setConnectingProvider(true);
        setIsTranscribing(true);
        try {
          const res = await nexusApi.transcribeAudioBlob(blob, lang, sttAc.signal);
          if (myGen !== listenGenRef.current) return;
          setConnectingProvider(false);
          if (res.ok && res.text) {
            setProviderDisconnected(false);
            emitTranscript(res.text);
          } else {
            if (/disconnect|unreachable|network|503|502/i.test(String(res.error || ""))) {
              setProviderDisconnected(true);
            }
            setVoiceError(
              res.error || "Could not transcribe speech. Try again or type below.",
            );
          }
        } catch {
          if (myGen !== listenGenRef.current) return;
          setConnectingProvider(false);
          setProviderDisconnected(true);
          setVoiceError(
            "Voice transcription request failed or timed out. Type below or try again.",
          );
        } finally {
          if (sttAbortRef.current === sttAc) sttAbortRef.current = null;
          if (myGen === listenGenRef.current) {
            setConnectingProvider(false);
            setIsTranscribing(false);
          }
        }
      };

      recorder.start(250);
      setIsListening(true);
      setInterimTranscript("Recording audio... pause or tap Stop when finished");
      attachMicMeter(stream, () => {
        if (myGen === listenGenRef.current && recorderRef.current === recorder && recorder.state !== "inactive") {
          recorder.stop();
        }
      });
      maxRecTimerRef.current = window.setTimeout(() => {
        if (myGen === listenGenRef.current && recorderRef.current === recorder && recorder.state !== "inactive") {
          recorder.stop();
        }
      }, 22000);
    } catch {
      if (myGen !== listenGenRef.current) return;
      stopMicMeter();
      setIsListening(false);
      setVoiceError(
        "Microphone permission denied or unavailable. Check browser permissions or type below.",
      );
    }
  }, [attachMicMeter, emitTranscript, lang, stopMicMeter]);

  const startListening = React.useCallback(
    async (overrideCallback?: (text: string) => void) => {
      if (startingListenRef.current) return;
      startingListenRef.current = true;
      try {
      setVoiceError(null);
      stopSpeaking("user_started_speaking");
      stopListening();
      const myGen = listenGenRef.current;
      overrideCallbackRef.current = overrideCallback ?? null;

      const Ctor = getSpeechRecognitionCtor();
      if (!Ctor) {
        await startMediaRecorderStt(myGen);
        return;
      }

      try {
        const rec = new Ctor();
        rec.lang = lang === "auto" ? "id-ID" : lang;
        rec.continuous = false;
        rec.interimResults = true;
        rec.maxAlternatives = 3;

        let committed = "";
        let latestInterim = "";
        let fellBackToRecorder = false;

        rec.onstart = () => {
          setIsListening(true);
          setInterimTranscript("");
        };

        rec.onresult = (event) => {
          let interim = "";
          let finalText = "";
          for (let i = event.resultIndex; i < event.results.length; i += 1) {
            const res = event.results[i];
            let bestAlt = res[0];
            for (let a = 1; a < res.length; a += 1) {
              const cand = res[a];
              if (
                typeof cand?.confidence === "number" &&
                cand.confidence > (bestAlt?.confidence ?? 0)
              ) {
                bestAlt = cand;
              }
            }
            const text = bestAlt?.transcript ?? "";
            if (res.isFinal) {
              finalText += text;
            } else {
              interim += text;
            }
          }
          if (finalText.trim()) {
            committed = `${committed} ${finalText}`.trim();
          }
          latestInterim = interim.trim();
          setInterimTranscript((committed + " " + interim).trim());
        };

        rec.onerror = (event) => {
          const code = event.error;
          if (
            (code === "network" ||
              code === "service-not-allowed" ||
              (code === "no-speech" && !committed.trim())) &&
            canRecordMedia()
          ) {
            fellBackToRecorder = true;
            try {
              rec.abort();
            } catch {
              // ignore
            }
            recognitionRef.current = null;
            stopMicMeter();
            void startMediaRecorderStt();
            return;
          }
          if (code === "not-allowed") {
            setVoiceError(
              "Microphone permission was denied. Allow mic access in your browser bar or type below.",
            );
          } else if (code === "audio-capture") {
            setVoiceError(
              "No active microphone was detected. Connect an input device or type below.",
            );
          } else if (code === "no-speech") {
            setVoiceError("No speech detected. Tap the orb or mic to try again.");
          } else if (code !== "aborted") {
            setVoiceError(`Voice input interrupted (${code}).`);
          }
          stopMicMeter();
          setIsListening(false);
        };

        rec.onend = () => {
          if (fellBackToRecorder || myGen !== listenGenRef.current) return;
          stopMicMeter();
          setIsListening(false);
          const finalPayload = (committed || latestInterim).trim();
          setInterimTranscript("");
          recognitionRef.current = null;
          if (finalPayload) {
            emitTranscript(finalPayload);
          } else {
            overrideCallbackRef.current = null;
          }
        };

        recognitionRef.current = rec;
        rec.start();
        void startMicMeter();
      } catch {
        await startMediaRecorderStt();
      }
      } finally {
        startingListenRef.current = false;
      }
    },
    [
      emitTranscript,
      lang,
      startMediaRecorderStt,
      startMicMeter,
      stopListening,
      stopMicMeter,
      stopSpeaking,
    ],
  );

  const speak = React.useCallback(
    (
      rawText: string,
      onComplete?: () => void,
      meta?: { responseId?: string; sessionId?: string },
    ) => {
      const spoken = stripMarkdownForSpeech(rawText);
      if (!spoken) {
        onComplete?.();
        return;
      }
      setVoiceError(null);
      setCanRetrySpeech(false);
      void controllerRef.current?.playResponse({
        text: spoken,
        responseId: meta?.responseId,
        sessionId: meta?.sessionId,
        lang: "en-GB",
        voiceId: CANONICAL_FRIDAY_VOICE_ID,
        rate: speechRate,
        onComplete,
      });
    },
    [speechRate],
  );

  const retryLastSpeech = React.useCallback(() => {
    setVoiceError(null);
    setCanRetrySpeech(false);
    void controllerRef.current?.retryLastFailed();
  }, []);

  const beginSpeechStream = React.useCallback(() => {
    bufferedStreamChunksRef.current = [];
    controllerRef.current?.stop("begin_speech_stream", "INTERRUPTED");
  }, []);

  const enqueueSpeech = React.useCallback((chunkText: string) => {
    const cleaned = chunkText.trim();
    if (cleaned) {
      bufferedStreamChunksRef.current.push(cleaned);
    }
  }, []);

  const flushSpeechQueue = React.useCallback(
    (tailText: string, onComplete?: () => void) => {
      const parts = [...bufferedStreamChunksRef.current];
      bufferedStreamChunksRef.current = [];
      if (tailText.trim()) {
        parts.push(tailText.trim());
      }
      const combined = parts.join(" ").trim();
      if (!combined) {
        onComplete?.();
        return;
      }
      speak(combined, onComplete);
    },
    [speak],
  );

  React.useEffect(() => {
    return () => {
      if (recognitionRef.current) {
        try {
          recognitionRef.current.abort();
        } catch {
          // ignore
        }
      }
      if (recorderRef.current && recorderRef.current.state !== "inactive") {
        try {
          recorderRef.current.stop();
        } catch {
          // ignore
        }
      }
      controllerRef.current?.dispose();
      stopMicMeter();
    };
  }, [stopMicMeter]);

  React.useEffect(() => {
    let active = true;
    void nexusApi
      .fetchPreferences()
      .then((res) => {
        if (!active || !res?.ok || !res.preferences) return;
        setOpenclawSynced(Boolean(res.sync?.openclaw_reachable));
        const p = res.preferences;
        setVoicePresetState(CANONICAL_FRIDAY_VOICE_ID);
        writeStorageStr(STORAGE_VOICE_PRESET_KEY, CANONICAL_FRIDAY_VOICE_ID);
        setActiveVoiceLabel(CANONICAL_FRIDAY_VOICE_LABEL);
        if (p.voice_lang === "en-GB" || p.voice_lang === "auto" || p.voice_lang === "en-US" || p.voice_lang === "id-ID") {
          setLangState(p.voice_lang);
          writeStorageStr(STORAGE_VOICE_LANG_KEY, p.voice_lang);
        }
        if (typeof p.voice_rate === "number" && p.voice_rate >= 0.75 && p.voice_rate <= 1.5) {
          setSpeechRateState(p.voice_rate);
          writeStorageStr(STORAGE_VOICE_RATE_KEY, String(p.voice_rate));
        }
        if (typeof p.auto_speak === "boolean") {
          setAutoSpeakState(p.auto_speak);
          writeStorageStr(STORAGE_VOICE_AUTOSPEAK_KEY, String(p.auto_speak));
        }
      })
      .catch(() => {
        // ignore if offline/snapshot
      });

    void nexusApi
      .getVoiceConfig()
      .then((res) => {
        if (!active || !res?.ok || !res.config) return;
        const cfg = res.config;
        const isGem = cfg.voice_provider === "gemini" || cfg.provider === "gemini";
        setTtsBackend(isGem ? "gemini" : "deepgram");
        if (cfg.stt_provider) setSttProvider(cfg.stt_provider);
        if (cfg.gemini_voice_status) setGeminiVoiceStatus(cfg.gemini_voice_status);
        if (isGem) {
          setVoicePresetState("gemini:Aoede");
          setActiveVoiceLabel("Friday · Gemini Aoede (British English)");
        } else {
          const isSienna = String(cfg.voice_id || cfg.voice || "").toLowerCase().includes("sienna");
          setVoicePresetState(isSienna ? "deepgram:sienna" : "deepgram:jess");
          setActiveVoiceLabel(
            isSienna
              ? "Friday · Deepgram Sienna (American English)"
              : "Friday · Deepgram Jess (American English)",
          );
        }
      })
      .catch(() => {
        // offline fallback keeps default
      });

    const onStorage = (e: StorageEvent) => {
      if (e.key === STORAGE_VOICE_PRESET_KEY) {
        controllerRef.current?.clearVoiceLock();
        setVoicePresetState(CANONICAL_FRIDAY_VOICE_ID);
        setActiveVoiceLabel(CANONICAL_FRIDAY_VOICE_LABEL);
      }
    };
    window.addEventListener("storage", onStorage);
    return () => {
      active = false;
      window.removeEventListener("storage", onStorage);
    };
  }, []);

  return {
    sttSupported,
    ttsSupported,
    isListening,
    isTranscribing,
    isSpeaking,
    playbackState,
    ttsBackend,
    sttProvider,
    geminiVoiceStatus,
    connectingProvider,
    providerDisconnected,
    activeVoiceLabel,
    voiceFallbackNotice,
    canRetrySpeech,
    retryLastSpeech,
    openclawSynced,
    interimTranscript,
    audioLevel,
    lang,
    setLang,
    voicePreset,
    setVoicePreset,
    autoSpeak,
    setAutoSpeak,
    speechRate,
    setSpeechRate,
    voices,
    selectedVoiceUri,
    setSelectedVoiceUri,
    voiceError,
    clearVoiceError: () => setVoiceError(null),
    startListening,
    stopListening,
    speak,
    beginSpeechStream,
    enqueueSpeech,
    flushSpeechQueue,
    stopSpeaking,
    resetVoiceSession,
    getVoiceDiagnostics,
  };
}
