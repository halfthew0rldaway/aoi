import * as React from "react";

import { stripMarkdownForSpeech } from "@/components/chat/chat-storage";

interface SpeechRecognitionAlternativeLike {
  transcript: string;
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

export interface UseFridayVoiceOptions {
  onFinalTranscript?: (text: string) => void;
}

export interface FridayVoiceControls {
  sttSupported: boolean;
  ttsSupported: boolean;
  isListening: boolean;
  isSpeaking: boolean;
  interimTranscript: string;
  audioLevel: number;
  lang: "en-US" | "id-ID";
  setLang: (lang: "en-US" | "id-ID") => void;
  autoSpeak: boolean;
  setAutoSpeak: (next: boolean) => void;
  speechRate: number;
  setSpeechRate: (rate: number) => void;
  voices: SpeechSynthesisVoice[];
  selectedVoiceUri: string;
  setSelectedVoiceUri: (uri: string) => void;
  voiceError: string | null;
  clearVoiceError: () => void;
  startListening: () => Promise<void>;
  stopListening: () => void;
  speak: (text: string, onComplete?: () => void) => void;
  stopSpeaking: () => void;
}

export function useFridayVoice(
  options: UseFridayVoiceOptions = {},
): FridayVoiceControls {
  const sttSupported = React.useMemo(
    () => getSpeechRecognitionCtor() !== null,
    [],
  );
  const ttsSupported = React.useMemo(
    () =>
      typeof window !== "undefined" &&
      typeof window.speechSynthesis !== "undefined" &&
      typeof window.SpeechSynthesisUtterance !== "undefined",
    [],
  );

  const [isListening, setIsListening] = React.useState(false);
  const [isSpeaking, setIsSpeaking] = React.useState(false);
  const [interimTranscript, setInterimTranscript] = React.useState("");
  const [audioLevel, setAudioLevel] = React.useState(0);
  const [lang, setLang] = React.useState<"en-US" | "id-ID">("en-US");
  const [autoSpeak, setAutoSpeak] = React.useState(true);
  const [speechRate, setSpeechRate] = React.useState(1.04);
  const [voices, setVoices] = React.useState<SpeechSynthesisVoice[]>([]);
  const [selectedVoiceUri, setSelectedVoiceUri] = React.useState("");
  const [voiceError, setVoiceError] = React.useState<string | null>(null);

  const recognitionRef = React.useRef<SpeechRecognitionLike | null>(null);
  const streamRef = React.useRef<MediaStream | null>(null);
  const audioCtxRef = React.useRef<AudioContext | null>(null);
  const rafRef = React.useRef<number | null>(null);
  const onFinalRef = React.useRef(options.onFinalTranscript);

  React.useEffect(() => {
    onFinalRef.current = options.onFinalTranscript;
  }, [options.onFinalTranscript]);

  // Populate available SpeechSynthesis voices cleanly
  React.useEffect(() => {
    if (!ttsSupported) return;
    const synth = window.speechSynthesis;
    const loadVoices = () => {
      try {
        const list = synth.getVoices();
        setVoices(list);
      } catch {
        setVoices([]);
      }
    };
    loadVoices();
    synth.addEventListener?.("voiceschanged", loadVoices);
    return () => {
      synth.removeEventListener?.("voiceschanged", loadVoices);
    };
  }, [ttsSupported]);

  const stopMicMeter = React.useCallback(() => {
    if (rafRef.current !== null) {
      window.cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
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

  const startMicMeter = React.useCallback(async () => {
    if (
      typeof navigator === "undefined" ||
      !navigator.mediaDevices ||
      typeof navigator.mediaDevices.getUserMedia !== "function"
    ) {
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;
      const AudioCtx =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext?: typeof AudioContext })
          .webkitAudioContext;
      if (!AudioCtx) return;
      const ctx = new AudioCtx();
      audioCtxRef.current = ctx;
      const source = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 256;
      source.connect(analyser);
      const data = new Uint8Array(analyser.frequencyBinCount);

      const sample = () => {
        analyser.getByteFrequencyData(data);
        let sum = 0;
        for (let i = 0; i < data.length; i += 1) {
          sum += data[i];
        }
        const avg = sum / data.length / 255;
        setAudioLevel(Math.min(1, avg * 2.4));
        rafRef.current = window.requestAnimationFrame(sample);
      };
      rafRef.current = window.requestAnimationFrame(sample);
    } catch {
      // Meter is progressive enhancement; SpeechRecognition handles its own errors cleanly.
    }
  }, []);

  const stopSpeaking = React.useCallback(() => {
    if (ttsSupported) {
      try {
        window.speechSynthesis.cancel();
      } catch {
        // ignore
      }
    }
    setIsSpeaking(false);
  }, [ttsSupported]);

  const stopListening = React.useCallback(() => {
    if (recognitionRef.current) {
      try {
        recognitionRef.current.stop();
      } catch {
        // ignore
      }
      recognitionRef.current = null;
    }
    stopMicMeter();
    setIsListening(false);
    setInterimTranscript("");
  }, [stopMicMeter]);

  const startListening = React.useCallback(async () => {
    setVoiceError(null);
    stopSpeaking();

    const Ctor = getSpeechRecognitionCtor();
    if (!Ctor) {
      setVoiceError(
        "Browser Speech Recognition is unavailable here. Use the keyboard input below — Friday can still speak replies aloud.",
      );
      return;
    }

    stopListening();

    try {
      const rec = new Ctor();
      rec.lang = lang;
      rec.continuous = false;
      rec.interimResults = true;

      let committed = "";

      rec.onstart = () => {
        setIsListening(true);
        setInterimTranscript("");
      };

      rec.onresult = (event) => {
        let interim = "";
        let finalText = "";
        for (let i = event.resultIndex; i < event.results.length; i += 1) {
          const res = event.results[i];
          const text = res[0]?.transcript ?? "";
          if (res.isFinal) {
            finalText += text;
          } else {
            interim += text;
          }
        }
        if (finalText.trim()) {
          committed = `${committed} ${finalText}`.trim();
        }
        setInterimTranscript((committed + " " + interim).trim());
      };

      rec.onerror = (event) => {
        const code = event.error;
        if (code === "not-allowed" || code === "service-not-allowed") {
          setVoiceError(
            "Microphone permission was denied. Allow mic access in your browser bar or type below.",
          );
        } else if (code === "audio-capture") {
          setVoiceError(
            "No active microphone was detected. Connect an input device or type below.",
          );
        } else if (code === "no-speech") {
          setVoiceError("No speech detected. Tap the orb to try again.");
        } else if (code !== "aborted") {
          setVoiceError(`Voice input interrupted (${code}).`);
        }
        stopMicMeter();
        setIsListening(false);
      };

      rec.onend = () => {
        stopMicMeter();
        setIsListening(false);
        const finalPayload = committed.trim();
        setInterimTranscript("");
        recognitionRef.current = null;
        if (finalPayload) {
          onFinalRef.current?.(finalPayload);
        }
      };

      recognitionRef.current = rec;
      rec.start();
      void startMicMeter();
    } catch {
      setVoiceError(
        "Unable to start voice recognition. Type below to continue with Friday.",
      );
      stopMicMeter();
      setIsListening(false);
    }
  }, [lang, startMicMeter, stopListening, stopMicMeter, stopSpeaking]);

  const speak = React.useCallback(
    (rawText: string, onComplete?: () => void) => {
      if (!ttsSupported) {
        onComplete?.();
        return;
      }
      const spoken = stripMarkdownForSpeech(rawText);
      if (!spoken) {
        onComplete?.();
        return;
      }
      try {
        window.speechSynthesis.cancel();
        const utterance = new SpeechSynthesisUtterance(spoken);
        utterance.lang = lang;
        utterance.rate = speechRate;
        const chosen = voices.find((v) => v.voiceURI === selectedVoiceUri);
        if (chosen) {
          utterance.voice = chosen;
        }
        utterance.onstart = () => setIsSpeaking(true);
        utterance.onend = () => {
          setIsSpeaking(false);
          onComplete?.();
        };
        utterance.onerror = () => {
          setIsSpeaking(false);
          onComplete?.();
        };
        setIsSpeaking(true);
        window.speechSynthesis.speak(utterance);
      } catch {
        setIsSpeaking(false);
        onComplete?.();
      }
    },
    [lang, selectedVoiceUri, speechRate, ttsSupported, voices],
  );

  // Clean up mic and speech synthesis on unmount
  React.useEffect(() => {
    return () => {
      if (recognitionRef.current) {
        try {
          recognitionRef.current.abort();
        } catch {
          // ignore
        }
      }
      stopMicMeter();
      if (ttsSupported) {
        try {
          window.speechSynthesis.cancel();
        } catch {
          // ignore
        }
      }
    };
  }, [stopMicMeter, ttsSupported]);

  return {
    sttSupported,
    ttsSupported,
    isListening,
    isSpeaking,
    interimTranscript,
    audioLevel,
    lang,
    setLang,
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
    stopSpeaking,
  };
}
