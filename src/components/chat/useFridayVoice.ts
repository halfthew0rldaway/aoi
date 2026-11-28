import * as React from "react";

import { stripMarkdownForSpeech } from "@/components/chat/chat-storage";
import { nexusApi } from "@/lib/api";

export type VoiceLanguage = "auto" | "en-US" | "id-ID";

export const VOICE_PRESETS = [
  { id: "gemini:Kore", label: "Gemini Kore (Warm & Sharp)" },
  { id: "gemini:Aoede", label: "Gemini Aoede (Expressive Natural)" },
  { id: "gemini:Puck", label: "Gemini Puck (Conversational Casual)" },
  { id: "gemini:Fenrir", label: "Gemini Fenrir (Deep Male)" },
  { id: "en-US-AvaMultilingualNeural", label: "Edge Ava Bilingual (ID/EN)" },
  { id: "en-US-EmmaMultilingualNeural", label: "Edge Emma (Conversational)" },
  { id: "en-US-AndrewMultilingualNeural", label: "Edge Andrew Bilingual (Male)" },
  { id: "id-ID-GadisNeural", label: "Edge Gadis (Pure ID)" },
  { id: "id-ID-ArdiNeural", label: "Edge Ardi (Pure ID Male)" },
  { id: "en-US-JennyNeural", label: "Edge Jenny (EN)" },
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
  const rawPreset = readStorageStr(STORAGE_VOICE_PRESET_KEY, "gemini:Kore");
  const voiceId = VOICE_PRESETS.some((p) => p.id === rawPreset)
    ? rawPreset
    : "gemini:Kore";
  const rawLang = readStorageStr(STORAGE_VOICE_LANG_KEY, "auto");
  const lang: VoiceLanguage =
    rawLang === "en-US" || rawLang === "id-ID" ? rawLang : "auto";
  const n = Number(readStorageStr(STORAGE_VOICE_RATE_KEY, "1.06"));
  const rate = Number.isFinite(n) && n >= 0.75 && n <= 1.5 ? n : 1.06;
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

export interface UseFridayVoiceOptions {
  onFinalTranscript?: (text: string) => void;
}

export interface FridayVoiceControls {
  sttSupported: boolean;
  ttsSupported: boolean;
  isListening: boolean;
  isTranscribing: boolean;
  isSpeaking: boolean;
  ttsBackend: "gemini" | "edge" | "espeak" | "browser";
  activeVoiceLabel: string;
  voiceFallbackNotice: string | null;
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
  speak: (text: string, onComplete?: () => void) => void;
  beginSpeechStream: () => void;
  enqueueSpeech: (chunkText: string) => void;
  flushSpeechQueue: (tailText: string, onComplete?: () => void) => void;
  stopSpeaking: () => void;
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

  const browserTtsAvailable = React.useMemo(
    () =>
      typeof window !== "undefined" &&
      typeof window.speechSynthesis !== "undefined" &&
      typeof window.SpeechSynthesisUtterance !== "undefined",
    [],
  );
  const ttsSupported = typeof window !== "undefined";

  const initialVoicePreset = React.useMemo(() => getSavedVoiceConfig().voiceId, []);
  const [isListening, setIsListening] = React.useState(false);
  const [isTranscribing, setIsTranscribing] = React.useState(false);
  const [isSpeaking, setIsSpeaking] = React.useState(false);
  const [ttsBackend, setTtsBackend] = React.useState<
    "gemini" | "edge" | "espeak" | "browser"
  >(() => (initialVoicePreset.startsWith("gemini:") ? "gemini" : "edge"));
  const [activeVoiceLabel, setActiveVoiceLabel] = React.useState(() => {
    const preset = VOICE_PRESETS.find((v) => v.id === initialVoicePreset);
    return preset?.label ?? initialVoicePreset;
  });
  const [voiceFallbackNotice, setVoiceFallbackNotice] = React.useState<string | null>(
    null,
  );
  const [openclawSynced, setOpenclawSynced] = React.useState(false);
  const [interimTranscript, setInterimTranscript] = React.useState("");
  const [audioLevel, setAudioLevel] = React.useState(0);

  const [lang, setLangState] = React.useState<VoiceLanguage>(() => {
    const saved = readStorageStr(STORAGE_VOICE_LANG_KEY, "auto");
    return saved === "en-US" || saved === "id-ID" ? saved : "auto";
  });
  const [voicePreset, setVoicePresetState] = React.useState<string>(
    () => initialVoicePreset,
  );
  const [autoSpeak, setAutoSpeakState] = React.useState<boolean>(() => {
    return readStorageStr(STORAGE_VOICE_AUTOSPEAK_KEY, "true") !== "false";
  });
  const [speechRate, setSpeechRateState] = React.useState<number>(() => {
    const n = Number(readStorageStr(STORAGE_VOICE_RATE_KEY, "1.06"));
    return Number.isFinite(n) && n >= 0.75 && n <= 1.5 ? n : 1.06;
  });

  const [voices, setVoices] = React.useState<SpeechSynthesisVoice[]>([]);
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
    (next: string) => {
      lockedTurnVoiceRef.current = null;
      setVoicePresetState(next);
      writeStorageStr(STORAGE_VOICE_PRESET_KEY, next);
      const preset = VOICE_PRESETS.find((v) => v.id === next);
      setActiveVoiceLabel(preset?.label ?? next);
      setTtsBackend(next.startsWith("gemini:") ? "gemini" : "edge");
      setVoiceFallbackNotice(null);
      syncPrefsRemote({ voice_preset: next });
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

  const audioElemRef = React.useRef<HTMLAudioElement | null>(null);
  const audioUrlRef = React.useRef<string | null>(null);
  const ttsAbortsRef = React.useRef<Set<AbortController>>(new Set());
  const ttsWatchdogRef = React.useRef<number | null>(null);
  const speakTokenRef = React.useRef(0);
  const lockedTurnVoiceRef = React.useRef<string | null>(null);
  const queueChainRef = React.useRef<Promise<void>>(Promise.resolve());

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

  React.useEffect(() => {
    if (!browserTtsAvailable) return;
    const synth = window.speechSynthesis;
    const loadVoices = () => {
      try {
        setVoices(synth.getVoices());
      } catch {
        setVoices([]);
      }
    };
    loadVoices();
    synth.addEventListener?.("voiceschanged", loadVoices);
    return () => {
      synth.removeEventListener?.("voiceschanged", loadVoices);
    };
  }, [browserTtsAvailable]);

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
      streamRef.current = stream;
      attachMicMeter(stream);
    } catch {
      // Progressive enhancement
    }
  }, [attachMicMeter]);

  const cleanupAudioElement = React.useCallback(() => {
    if (ttsWatchdogRef.current !== null) {
      window.clearTimeout(ttsWatchdogRef.current);
      ttsWatchdogRef.current = null;
    }
    if (audioElemRef.current) {
      try {
        audioElemRef.current.pause();
        audioElemRef.current.src = "";
      } catch {
        // ignore
      }
      audioElemRef.current = null;
    }
    if (audioUrlRef.current) {
      try {
        URL.revokeObjectURL(audioUrlRef.current);
      } catch {
        // ignore
      }
      audioUrlRef.current = null;
    }
  }, []);

  const stopSpeaking = React.useCallback(() => {
    speakTokenRef.current += 1;
    lockedTurnVoiceRef.current = null;
    for (const ac of ttsAbortsRef.current) {
      ac.abort();
    }
    ttsAbortsRef.current.clear();
    queueChainRef.current = Promise.resolve();
    cleanupAudioElement();
    if (browserTtsAvailable) {
      try {
        window.speechSynthesis.cancel();
      } catch {
        // ignore
      }
    }
    setIsSpeaking(false);
  }, [browserTtsAvailable, cleanupAudioElement]);

  const stopListening = React.useCallback(() => {
    if (recognitionRef.current) {
      try {
        recognitionRef.current.stop();
      } catch {
        // ignore
      }
      recognitionRef.current = null;
    }
    if (recorderRef.current && recorderRef.current.state !== "inactive") {
      try {
        recorderRef.current.stop();
      } catch {
        // ignore
      }
    } else {
      stopMicMeter();
    }
    setIsListening(false);
    setInterimTranscript("");
  }, [stopMicMeter]);

  const startMediaRecorderStt = React.useCallback(async () => {
    if (!canRecordMedia()) {
      setVoiceError(
        "Microphone recording is unavailable in this browser (HTTPS required on non-localhost). Type your message instead.",
      );
      return;
    }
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
        if (ev.data && ev.data.size > 0) {
          recorderChunksRef.current.push(ev.data);
        }
      };

      recorder.onstop = async () => {
        const chunks = recorderChunksRef.current;
        const type = recorder.mimeType || "audio/webm";
        recorderChunksRef.current = [];
        recorderRef.current = null;
        stopMicMeter();
        setIsListening(false);
        setInterimTranscript("");

        if (chunks.length === 0) return;
        const blob = new Blob(chunks, { type });
        if (blob.size < 128) return;

        setIsTranscribing(true);
        try {
          const res = await nexusApi.transcribeAudioBlob(blob, lang);
          if (res.ok && res.text) {
            emitTranscript(res.text);
          } else {
            setVoiceError(
              res.error || "Could not transcribe speech. Try again or type below.",
            );
          }
        } catch {
          setVoiceError(
            "Voice transcription request failed. Type below or try again.",
          );
        } finally {
          setIsTranscribing(false);
        }
      };

      recorder.start(250);
      setIsListening(true);
      setInterimTranscript("Recording audio... pause or tap Stop when finished");
      attachMicMeter(stream, () => {
        if (recorderRef.current && recorderRef.current.state !== "inactive") {
          recorderRef.current.stop();
        }
      });
      maxRecTimerRef.current = window.setTimeout(() => {
        if (recorderRef.current && recorderRef.current.state !== "inactive") {
          recorderRef.current.stop();
        }
      }, 22000);
    } catch {
      stopMicMeter();
      setIsListening(false);
      setVoiceError(
        "Microphone permission denied or unavailable. Check browser permissions or type below.",
      );
    }
  }, [attachMicMeter, emitTranscript, lang, stopMicMeter]);

  const startListening = React.useCallback(
    async (overrideCallback?: (text: string) => void) => {
      setVoiceError(null);
      stopSpeaking();
      stopListening();
      overrideCallbackRef.current = overrideCallback ?? null;

      const Ctor = getSpeechRecognitionCtor();
      if (!Ctor) {
        await startMediaRecorderStt();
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
          if (fellBackToRecorder) return;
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

  const playWithBrowserSynth = React.useCallback(
    (spoken: string, token: number): Promise<void> =>
      new Promise((resolve) => {
        if (!browserTtsAvailable || token !== speakTokenRef.current) {
          resolve();
          return;
        }
        setTtsBackend("browser");
        setActiveVoiceLabel("Browser Fallback Speech");
        const chunks = splitSpeechChunks(spoken);
        let idx = 0;

        const speakNext = () => {
          if (token !== speakTokenRef.current || idx >= chunks.length) {
            resolve();
            return;
          }
          const chunk = chunks[idx];
          idx += 1;

          try {
            const utterance = new SpeechSynthesisUtterance(chunk);
            utterance.lang = lang === "auto" ? "id-ID" : lang;
            utterance.rate = speechRate;
            const chosen = voices.find((v) => v.voiceURI === selectedVoiceUri);
            if (chosen) {
              utterance.voice = chosen;
            }

            if (ttsWatchdogRef.current !== null) {
              window.clearTimeout(ttsWatchdogRef.current);
            }
            ttsWatchdogRef.current = window.setTimeout(() => {
              resolve();
            }, 22000);

            utterance.onend = () => {
              if (ttsWatchdogRef.current !== null) {
                window.clearTimeout(ttsWatchdogRef.current);
                ttsWatchdogRef.current = null;
              }
              speakNext();
            };
            utterance.onerror = () => {
              if (ttsWatchdogRef.current !== null) {
                window.clearTimeout(ttsWatchdogRef.current);
                ttsWatchdogRef.current = null;
              }
              resolve();
            };
            window.speechSynthesis.speak(utterance);
          } catch {
            resolve();
          }
        };

        try {
          window.speechSynthesis.cancel();
          speakNext();
        } catch {
          resolve();
        }
      }),
    [browserTtsAvailable, lang, selectedVoiceUri, speechRate, voices],
  );

  const playBlobOnce = React.useCallback(
    (
      blob: Blob | null,
      spoken: string,
      token: number,
    ): Promise<void> =>
      new Promise((resolve) => {
        if (token !== speakTokenRef.current) {
          resolve();
          return;
        }
        if (!blob || blob.size === 0 || typeof URL.createObjectURL !== "function") {
          void playWithBrowserSynth(spoken, token).then(resolve);
          return;
        }

        const enriched = blob as Blob & {
          voiceEngine?: string;
          voiceId?: string;
          voiceFallbackFrom?: string;
        };
        if (enriched.voiceEngine === "gemini" || enriched.voiceEngine === "edge" || enriched.voiceEngine === "espeak") {
          setTtsBackend(enriched.voiceEngine);
        }
        if (enriched.voiceId) {
          lockedTurnVoiceRef.current = enriched.voiceId;
          const preset = VOICE_PRESETS.find((v) => v.id === enriched.voiceId);
          setActiveVoiceLabel(preset?.label ?? enriched.voiceId);
        }
        if (enriched.voiceFallbackFrom) {
          const fromPreset = VOICE_PRESETS.find(
            (v) => v.id === enriched.voiceFallbackFrom,
          );
          setVoiceFallbackNotice(
            `Rate-limited fallback from ${fromPreset?.label ?? enriched.voiceFallbackFrom}`,
          );
        } else {
          setVoiceFallbackNotice(null);
        }

        const url = URL.createObjectURL(blob);
        audioUrlRef.current = url;
        const finish = (useFallback: boolean) => {
          cleanupAudioElement();
          if (useFallback && token === speakTokenRef.current) {
            void playWithBrowserSynth(spoken, token).then(resolve);
          } else {
            resolve();
          }
        };

        try {
          const audio = new Audio(url);
          audioElemRef.current = audio;
          audio.onended = () => finish(false);
          audio.onerror = () => finish(true);
          Promise.resolve(audio.play()).catch((err: unknown) => {
            const name = err instanceof Error ? err.name : "";
            if (name === "NotAllowedError") {
              setVoiceError(
                "Browser blocked audio autoplay — tap Speak or the orb to play Friday's voice.",
              );
              finish(false);
              return;
            }
            finish(true);
          });
        } catch {
          finish(true);
        }
      }),
    [cleanupAudioElement, playWithBrowserSynth],
  );

  const enqueueSpeech = React.useCallback(
    (chunkText: string) => {
      const spoken = stripMarkdownForSpeech(chunkText);
      if (!spoken) return;

      const token = speakTokenRef.current;
      const ac = new AbortController();
      const timeoutId = window.setTimeout(() => ac.abort(), 24000);
      ttsAbortsRef.current.add(ac);
      setVoiceError(null);
      setIsSpeaking(true);

      // Lock to chunk 1's actual server-resolved voice ID so sequential chunks NEVER flip voices
      const effectiveVoiceId = lockedTurnVoiceRef.current || voicePreset || undefined;

      const blobPromise = nexusApi
        .synthesizeSpeechBlob(spoken, {
          lang,
          voice_id: effectiveVoiceId,
          rate: speechRate,
          signal: ac.signal,
        })
        .catch(() => null)
        .finally(() => {
          window.clearTimeout(timeoutId);
          ttsAbortsRef.current.delete(ac);
        });

      queueChainRef.current = queueChainRef.current
        .then(async () => {
          if (token !== speakTokenRef.current || ac.signal.aborted) return;
          const blob = await blobPromise;
          if (token !== speakTokenRef.current || ac.signal.aborted) return;
          await playBlobOnce(blob, spoken, token);
        })
        .catch(() => {});
    },
    [lang, playBlobOnce, speechRate, voicePreset],
  );

  const beginSpeechStream = React.useCallback(() => {
    stopSpeaking();
  }, [stopSpeaking]);

  const flushSpeechQueue = React.useCallback(
    (tailText: string, onComplete?: () => void) => {
      if (tailText.trim()) {
        enqueueSpeech(tailText);
      }
      const token = speakTokenRef.current;
      queueChainRef.current = queueChainRef.current.then(() => {
        if (token === speakTokenRef.current) {
          lockedTurnVoiceRef.current = null;
          setIsSpeaking(false);
          onComplete?.();
        }
      });
    },
    [enqueueSpeech],
  );

  const speak = React.useCallback(
    (rawText: string, onComplete?: () => void) => {
      const spoken = stripMarkdownForSpeech(rawText);
      if (!spoken) {
        onComplete?.();
        return;
      }
      stopSpeaking();
      flushSpeechQueue(spoken, onComplete);
    },
    [flushSpeechQueue, stopSpeaking],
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
      for (const ac of ttsAbortsRef.current) {
        ac.abort();
      }
      ttsAbortsRef.current.clear();
      cleanupAudioElement();
      stopMicMeter();
      if (browserTtsAvailable) {
        try {
          window.speechSynthesis.cancel();
        } catch {
          // ignore
        }
      }
    };
  }, [browserTtsAvailable, cleanupAudioElement, stopMicMeter]);

  React.useEffect(() => {
    let active = true;
    void nexusApi
      .fetchPreferences()
      .then((res) => {
        if (!active || !res?.ok || !res.preferences) return;
        setOpenclawSynced(Boolean(res.sync?.openclaw_reachable));
        const p = res.preferences;
        if (p.voice_preset && VOICE_PRESETS.some((v) => v.id === p.voice_preset)) {
          setVoicePresetState(p.voice_preset);
          writeStorageStr(STORAGE_VOICE_PRESET_KEY, p.voice_preset);
          const preset = VOICE_PRESETS.find((v) => v.id === p.voice_preset);
          if (preset) setActiveVoiceLabel(preset.label);
          setTtsBackend(p.voice_preset.startsWith("gemini:") ? "gemini" : "edge");
        }
        if (p.voice_lang === "auto" || p.voice_lang === "en-US" || p.voice_lang === "id-ID") {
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

    const onStorage = (e: StorageEvent) => {
      if (e.key === STORAGE_VOICE_PRESET_KEY && e.newValue) {
        if (VOICE_PRESETS.some((v) => v.id === e.newValue)) {
          lockedTurnVoiceRef.current = null;
          setVoicePresetState(e.newValue);
          const preset = VOICE_PRESETS.find((v) => v.id === e.newValue);
          if (preset) setActiveVoiceLabel(preset.label);
          setTtsBackend(e.newValue.startsWith("gemini:") ? "gemini" : "edge");
        }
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
    ttsBackend,
    activeVoiceLabel,
    voiceFallbackNotice,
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
  };
}
