/**
 * Pure voice session snapshot types, initializers, and phase-derivation helpers.
 *
 * Extracted from `voiceController.ts` so UI consumers and tests can depend on
 * voice state models without importing the full WebAudio / Tauri controller.
 */

import type { LiveAudioDiagnostics, VoiceCaptureMode } from "./audioPipeline";
import {
  createInitialStreamsMap,
  type CoordinatorAppContext,
  type CoordinatorEntityContext,
  type CoordinatorSlotState,
  type CoordinatorStreamsMap,
  type CoordinatorTaskPlan,
} from "./conversationClient";
import type { ContextualResolutionResult } from "./phoneticResolver";
import type { BargeInLatencyMetrics } from "./voiceClock";
import type { FridayExpression } from "../types";

export type VoiceState =
  | "idle"
  | "initializing_mic"
  | "connecting_provider"
  | "wake_detected"
  | "listening"
  | "speech_detected"
  | "transcribing"
  | "understanding"
  | "clarifying"
  | "awaiting_confirmation"
  | "thinking"
  | "executing"
  | "completed"
  | "speaking"
  | "interrupted"
  | "cancelled"
  | "provider_disconnected"
  | "error";

export interface ActionStepFeedback {
  label: string;
  status: "pending" | "running" | "done" | "failed" | "skipped";
  detail?: string;
}

export interface ActionFeedback {
  intent: string;
  actionLabel: string;
  capability: string;
  verified: boolean;
  steps?: ActionStepFeedback[];
  pendingConfirmation?: boolean;
  candidates?: Array<{ id: string; displayName: string }>;
}

export type VoicePhase =
  | "IDLE"
  | "INITIALIZING"
  | "MICROPHONE_READY"
  | "WAKE_LISTENING"
  | "LISTENING"
  | "USER_SPEAKING"
  | "FINALIZING_UTTERANCE"
  | "PROCESSING"
  | "ASSISTANT_THINKING"
  | "TTS_GENERATING"
  | "ASSISTANT_SPEAKING"
  | "INTERRUPTING"
  | "STOPPING"
  | "AWAITING_USER"
  | "RECOVERING"
  | "DEGRADED"
  | "UNAVAILABLE";

export interface VoiceSnapshot {
  state: VoiceState;
  voicePhase: VoicePhase;
  voiceMode: VoiceCaptureMode;
  voiceSessionActive: boolean;
  conversationId: string;
  partialTranscript: string;
  stableTranscript: string;
  provisionalTranscript: string;
  preparedIntentLabel: string | null;
  rawTranscript: string;
  finalTranscript: string;
  responseText: string;
  errorText: string | null;
  action: ActionFeedback | null;
  micLevel: number;
  wakeActive: boolean;
  wakeOperational: boolean;
  wakeInferenceActive: boolean;
  framesArriving: boolean;
  recoveryState: string;
  recoveryTargetSubsystem: "capture" | "detector" | null;
  failureDiagnosis: string | null;
  recoveryAttempts: number;
  nextRetryInMs: number | null;
  audioCondition: string;
  captureThreadState: string;
  inferenceThreadState: string;
  lastFrameAgeMs: number | null;
  lastFailureReason: string | null;
  privacyPaused: boolean;
  privacyPauseReason: string;
  globallyMuted: boolean;
  activeSessionId: string | null;
  captureMode: "local_stream" | "remote_cloud" | "recorder";
  lastLatencyMs: number | null;
  firstPartialMs: number | null;
  speechEndToFinalMs: number | null;
  intentResolveMs: number | null;
  confidence: number | null;
  detectedLanguage: string | null;
  engineUsed: string | null;
  deviceUsed: string | null;
  usedFallback: boolean;
  clarificationReason: string | null;
  audioWarning: string | null;
  ttsError: string | null;
  canRetryTts: boolean;
  voiceProvider: "deepgram" | "gemini";
  sttProvider: string;
  ttsProvider: string;
  geminiVoiceStatus: string;
  voiceName: string;
  diagnostics: LiveAudioDiagnostics | null;
  activeTask: CoordinatorTaskPlan | null;
  activeTasks: CoordinatorTaskPlan[];
  recentTasks: CoordinatorTaskPlan[];
  slotState: CoordinatorSlotState | null;
  appContext: CoordinatorAppContext | null;
  entityContext: CoordinatorEntityContext | null;
  streams: CoordinatorStreamsMap;
  pendingOptions: string[];
  wakeAckText: string | null;
  correctionFeedback: {
    raw: string;
    resolved: string;
    confidence: number;
    reason: string;
  } | null;
  fullDuplexActive: boolean;
  fullDuplexMode: "full_duplex" | "degraded_half_duplex";
  resolutionDetail: ContextualResolutionResult | null;
  lastBargeInMetrics: BargeInLatencyMetrics | null;
}

export function deriveVoicePhase(
  state: VoiceState,
  opts?: {
    ttsGenerating?: boolean;
    ttsPlaying?: boolean;
    recoveryState?: string;
    awaitingUser?: boolean;
    wakeOperational?: boolean;
    framesArriving?: boolean;
  },
): VoicePhase {
  const rec = opts?.recoveryState;
  if (rec === "RECOVERY_FAILED" || rec === "BACKOFF_RETRY") {
    return "UNAVAILABLE";
  }
  if (rec === "DEGRADED") {
    if (state === "idle" || state === "error" || state === "provider_disconnected") {
      return "DEGRADED";
    }
  }
  if (
    rec &&
    rec !== "HEALTHY" &&
    (state === "idle" ||
      state === "error" ||
      state === "provider_disconnected" ||
      state === "initializing_mic" ||
      state === "listening" ||
      state === "speech_detected")
  ) {
    return "RECOVERING";
  }
  switch (state) {
    case "initializing_mic":
    case "connecting_provider":
      return "INITIALIZING";
    case "listening":
    case "wake_detected":
      return "LISTENING";
    case "speech_detected":
      return "USER_SPEAKING";
    case "transcribing":
      return "FINALIZING_UTTERANCE";
    case "understanding":
      return "PROCESSING";
    case "thinking":
      return "ASSISTANT_THINKING";
    case "speaking":
      return opts?.ttsGenerating ? "TTS_GENERATING" : "ASSISTANT_SPEAKING";
    case "interrupted":
      return "INTERRUPTING";
    case "clarifying":
    case "awaiting_confirmation":
      return "AWAITING_USER";
    case "executing":
      if (opts?.ttsGenerating) return "TTS_GENERATING";
      if (opts?.ttsPlaying) return "ASSISTANT_SPEAKING";
      return opts?.awaitingUser ? "AWAITING_USER" : "LISTENING";
    case "idle":
    case "completed":
    case "cancelled":
    case "error":
    case "provider_disconnected":
    default:
      if (opts?.ttsGenerating) return "TTS_GENERATING";
      if (opts?.ttsPlaying) return "ASSISTANT_SPEAKING";
      if (opts?.awaitingUser) return "AWAITING_USER";
      if (state === "idle" && opts?.wakeOperational && opts?.framesArriving) {
        return "WAKE_LISTENING";
      }
      return "IDLE";
  }
}

export function createInitialVoiceSnapshot(): VoiceSnapshot {
  return {
    state: "idle",
    voicePhase: "IDLE",
    voiceMode: "command",
    voiceSessionActive: false,
    conversationId: "desktop-voice",
    partialTranscript: "",
    stableTranscript: "",
    provisionalTranscript: "",
    preparedIntentLabel: null,
    rawTranscript: "",
    finalTranscript: "",
    responseText: "",
    errorText: null,
    action: null,
    micLevel: 0,
    wakeActive: false,
    wakeOperational: false,
    wakeInferenceActive: false,
    framesArriving: false,
    recoveryState: "HEALTHY",
    recoveryTargetSubsystem: null,
    failureDiagnosis: null,
    recoveryAttempts: 0,
    nextRetryInMs: null,
    audioCondition: "",
    captureThreadState: "stopped",
    inferenceThreadState: "stopped",
    lastFrameAgeMs: null,
    lastFailureReason: null,
    privacyPaused: false,
    privacyPauseReason: "",
    globallyMuted: false,
    activeSessionId: null,
    captureMode: "local_stream",
    lastLatencyMs: null,
    firstPartialMs: null,
    speechEndToFinalMs: null,
    intentResolveMs: null,
    confidence: null,
    detectedLanguage: null,
    engineUsed: null,
    deviceUsed: null,
    usedFallback: false,
    clarificationReason: null,
    audioWarning: null,
    ttsError: null,
    canRetryTts: false,
    voiceProvider: "deepgram",
    sttProvider: "deepgram_nova3",
    ttsProvider: "deepgram_jess",
    geminiVoiceStatus: "disabled_temporarily",
    voiceName: "Jess",
    diagnostics: null,
    activeTask: null,
    activeTasks: [],
    recentTasks: [],
    slotState: null,
    appContext: null,
    entityContext: null,
    streams: createInitialStreamsMap(),
    pendingOptions: [],
    wakeAckText: null,
    correctionFeedback: null,
    fullDuplexActive: false,
    fullDuplexMode: "full_duplex",
    resolutionDetail: null,
    lastBargeInMetrics: null,
  };
}

export function voiceStateToExpression(state: VoiceState): FridayExpression {
  switch (state) {
    case "initializing_mic":
    case "connecting_provider":
    case "wake_detected":
      return "curious";
    case "listening":
    case "speech_detected":
    case "transcribing":
    case "understanding":
      return "curious";
    case "clarifying":
    case "awaiting_confirmation":
      return "thinking";
    case "thinking":
      return "thinking";
    case "executing":
    case "completed":
      return "happy";
    case "speaking":
      return "happy";
    case "interrupted":
    case "cancelled":
      return "surprised";
    case "provider_disconnected":
    case "error":
      return "annoyed";
    default:
      return "neutral";
  }
}

export function normalizeVoiceMode(raw: unknown): VoiceCaptureMode {
  if (raw === "conversation" || raw === "chat") return "conversation";
  return "command";
}

const ACTIVE_VOICE_TURN_STATES: ReadonlySet<VoiceState> = new Set<VoiceState>([
  "initializing_mic",
  "connecting_provider",
  "wake_detected",
  "listening",
  "speech_detected",
  "transcribing",
  "speaking",
]);

export function isActiveVoiceTurnState(state: VoiceState): boolean {
  return ACTIVE_VOICE_TURN_STATES.has(state);
}
