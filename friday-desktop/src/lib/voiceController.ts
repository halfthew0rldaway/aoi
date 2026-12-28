/**
 * Unified Voice-First Companion Controller for Friday Desktop.
 *
 * Architecture (Phases 1–8):
 * 1. Adaptive WebAudio DSP Capture (85Hz high-pass, soft compressor, 380ms pre-roll, noise-floor + ZCR VAD).
 * 2. Live Streaming Partial Transcription via local GPU/CPU faster-whisper (every ~750ms while speaking).
 * 3. Adaptive Recognition Routing (Local faster-whisper primary -> AOI Cloud fallback on low confidence).
 * 4. Dynamic Contextual Vocabulary (installed apps + custom vocab) & Two-Layer Correction (raw vs interpreted).
 * 5. Low-Confidence Clarification Gate (never blindly executes uncertain system commands).
 * 6. Fast Tier 1/2 native Rust execution (< 25ms) or canonical AOI /api/chat/stream with sentence-level TTS.
 * 7. Instant barge-in interruption (< 50ms).
 */

import {
  AdaptiveAudioCapture,
  encodePcm16Wav,
  resolveEndpointingProfile,
  uint8ToBase64,
  type EndpointingProfile,
  type LiveAudioDiagnostics,
  type VoiceCaptureMode,
} from "./audioPipeline";
import { desktopBridge } from "./bridge";
import { classifyIntent } from "./capabilityRouter";
import { playFridaySfx, soundManager } from "./sfx";
import { ActionStreamGuard } from "./actionStreamGuard";
import { VoiceTurnClock, voiceClockStore, type VoiceTurnSummary } from "./voiceClock";
import { evaluateVoiceDecision } from "./voiceDecisionGate";
import { buildContextualVocabulary, interpretTranscript } from "./voiceContext";
import {
  resolveContextualEntities,
  saveConfirmedPronunciationAlias,
  type AppCatalogCandidate,
  type ContextualResolutionResult,
} from "./phoneticResolver";
import {
  SpeechSentenceChunker,
  extractSpeakableSentences,
  normalizeForSpeech,
} from "./speechNormalizer";
import {
  DEFAULT_MINISKYDIVE_FLAGS,
  detectExplicitCancellation,
  extractRemainingClauseAfterEarlyAction,
  mapVoiceSnapshotToNotchState,
  SpeculativeTurnCoordinator,
  type ExecutionLedgerEntry,
  type MiniSkydiveDesktopFlags,
  type NotchInteractionState,
  type SpeculativeAction,
} from "./miniskydiveAdapter";
import {
  createInitialStreamsMap,
  DesktopConversationClient,
  type CoordinatorAppContext,
  type CoordinatorDialogue,
  type CoordinatorEntityContext,
  type CoordinatorSlotState,
  type CoordinatorStreamsMap,
  type CoordinatorTaskPlan,
} from "./conversationClient";
import type { DesktopSettings, FridayExpression } from "../types";

export { encodePcm16Wav };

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

export interface VoiceSnapshot {
  state: VoiceState;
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
}

export function createInitialVoiceSnapshot(): VoiceSnapshot {
  return {
    state: "idle",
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
  };
}

/**
 * Longest-common-prefix streaming partial stabilizer (zero flicker, zero duplicated words).
 */
export function stabilizePartialTranscript(
  prevPartial: string,
  nextPartial: string,
): { stableText: string; provisionalText: string; isContinuing: boolean } {
  const prevWords = prevPartial.trim().split(/\s+/).filter(Boolean);
  const nextWords = nextPartial.trim().split(/\s+/).filter(Boolean);
  let common = 0;
  const limit = Math.min(prevWords.length, nextWords.length);
  while (
    common < limit &&
    prevWords[common].toLowerCase().replace(/[.,!?]+$/g, "") ===
      nextWords[common].toLowerCase().replace(/[.,!?]+$/g, "")
  ) {
    common += 1;
  }
  const stableText = nextWords.slice(0, common).join(" ");
  const provisionalText = nextWords.slice(common).join(" ");
  const lastWord = (nextWords[nextWords.length - 1] || "").toLowerCase().replace(/[.,!?]+$/g, "");
  const isContinuing = /^(terus|dan|yang|kalau|kalo|sama|buat|untuk|and|then|with|to|in|for|or)$/.test(lastWord);
  return { stableText, provisionalText, isContinuing };
}

function previewSpeculativeIntent(text: string): string | null {
  const clean = text.trim();
  if (clean.length < 5) return null;
  const routed = classifyIntent(clean);
  if (routed.provider !== "native_local") return null;
  switch (routed.capabilityId) {
    case "local.launch_app":
      return `Ready: Open ${routed.query}`;
    case "local.set_volume":
      return `Ready: Volume ${routed.level}%`;
    case "local.adjust_volume":
      return routed.delta > 0 ? `Ready: Volume +${routed.delta}%` : `Ready: Volume ${routed.delta}%`;
    case "local.set_mute":
      return routed.muted ? "Ready: Mute audio" : "Ready: Unmute audio";
    case "local.device_metrics":
      return "Ready: Check PC metrics";
    case "local.take_screenshot":
      return "Ready: Take screenshot";
    case "local.media_control":
      return `Ready: Media ${routed.mediaAction}`;
    default:
      return null;
  }
}

export function formatActionLabel(routed: ReturnType<typeof classifyIntent>): string {
  switch (routed.capabilityId) {
    case "local.launch_app":
      return routed.folderArg ? `Open ${routed.folderArg} in ${routed.query}` : `Launch ${routed.query}`;
    case "local.close_app":
      return `Close ${routed.query}`;
    case "local.open_browser_tabs":
      return routed.browser
        ? `Open ${routed.tabs.length} tabs in ${routed.browser}`
        : `Open ${routed.tabs.length} browser tabs`;
    case "local.spotify_workflow":
      return routed.queueQuery
        ? `Spotify: play & queue`
        : `Spotify: play ${routed.playQuery || ""}`.trim();
    case "local.open_url":
      return `Open ${routed.url}`;
    case "local.open_folder":
      return `Open folder ${routed.folder}`;
    case "local.set_volume":
      return `Set volume to ${routed.level}%`;
    case "local.adjust_volume":
      return routed.delta > 0 ? `Increase volume (+${routed.delta}%)` : `Decrease volume (${routed.delta}%)`;
    case "local.set_mute":
      return routed.muted ? "Mute system audio" : "Unmute system audio";
    case "local.device_metrics":
      return "Inspect local PC metrics";
    case "local.device_diagnosis":
      return "Diagnose local PC metrics";
    case "local.take_screenshot":
      return "Capture screenshot";
    case "local.media_control":
      return `Media: ${routed.mediaAction.replace("_", "/")}`;
    case "local.lock_pc":
      return "Lock computer";
    case "aoi.web_search":
      return `Web search: ${routed.query.slice(0, 32)}`;
    default:
      return "AOI Assistant";
  }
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

export function matchWakePhrase(
  rawTranscript: string,
  wakePhrase = "hey friday",
): { matched: boolean; remainder: string } {
  const cleanPhrase = wakePhrase.trim().toLowerCase() || "hey friday";
  const normalized = rawTranscript
    .toLowerCase()
    .replace(/[.,!?]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();

  const variants = new Set<string>([cleanPhrase]);
  if (cleanPhrase === "hey friday") {
    variants.add("hei friday");
    variants.add("hi friday");
    variants.add("hai friday");
    variants.add("ok friday");
    variants.add("okay friday");
  }

  for (const v of variants) {
    const idx = normalized.indexOf(v);
    if (idx >= 0) {
      const remainder = normalized.slice(idx + v.length).trim();
      return { matched: true, remainder };
    }
  }
  return { matched: false, remainder: "" };
}

export function extractReadySentences(buffer: string): { sentences: string[]; remainder: string } {
  return extractSpeakableSentences(buffer, 0, { firstChunkMinChars: 18, subsequentChunkMinChars: 22 });
}

export function normalizeVoiceMode(raw: unknown): VoiceCaptureMode {
  if (raw === "conversation" || raw === "chat") return "conversation";
  return "command";
}

const TERMINAL_VOICE_TASK_STATUSES: ReadonlySet<string> = new Set([
  "verified",
  "failed",
  "cancelled",
  "superseded",
  "partially_completed",
]);

const CHROME_SEARCH_REPLIES: ReadonlyArray<(q: string) => string> = [
  (q) => `Searching Google for ${q}.`,
  (q) => `Pulled up ${q} in Chrome.`,
  (q) => `On it — searching ${q}.`,
  (q) => `Here's ${q} in Chrome.`,
];
let lastChromeSearchIdx = 0;

export function extractFastChromeSearchQuery(raw: string, activeApp = ""): string | null {
  const clean = (raw || "").trim().replace(/\s+/g, " ");
  if (!clean) return null;
  if (/\b(?:spotify|youtube|yt|vlc|soundcloud|apple\s+music|word|excel|discord)\b/i.test(clean)) {
    return null;
  }
  const explicitBrowser =
    /\b(?:in|on)\s+(?:google\s+)?(?:chrome|edge|firefox)\b/i.test(clean) ||
    /^(?:(?:and|then|also|so|now|okay|ok|well|please|can\s+you|could\s+you)[,.\s]+)*google\s+/i.test(clean);
  const appLower = (activeApp || "").toLowerCase();
  const browserActive =
    appLower.includes("chrome") || appLower.includes("edge") || appLower.includes("firefox");
  if (!explicitBrowser && !browserActive) return null;
  if (!explicitBrowser && /\b(?:song|track|album|playlist|lyrics|music|podcast)\b/i.test(clean)) {
    return null;
  }
  const m = clean.match(
    /^(?:(?:and|then|also|so|now|okay|ok|well|please|can\s+you|could\s+you|(?:in|on)\s+(?:google\s+)?(?:chrome|edge|firefox))[,.\s]+)*(?:search(?:\s+for)?|look\s+up|google)\s+(.+)$/i,
  );
  if (!m) return null;
  const query = m[1]
    .replace(/\s+(?:on|in)\s+(?:google\s+)?(?:chrome|edge|firefox|google|the\s+browser)\b/gi, "")
    .replace(/\s+(?:please|for\s+me)\s*[.!?]*$/i, "")
    .replace(/[.!?]+$/g, "")
    .trim();
  if (!query || query.length > 140) return null;
  if (/^(?:it|that|this|them|her|him|one)$/i.test(query)) return null;
  return query;
}

const SUBTLE_WAKE_ACKS: ReadonlyArray<string> = [
  "Yeah?",
  "I'm here.",
  "Go ahead.",
  "Listening.",
  "What's up?",
  "Ready.",
];
let subtleWakeAckIdx = 0;

function pickSubtleWakeAck(): string {
  const phrase = SUBTLE_WAKE_ACKS[subtleWakeAckIdx % SUBTLE_WAKE_ACKS.length];
  subtleWakeAckIdx += 1;
  return phrase;
}

/**
 * Strip one or more leading wake phrases ("Hey Friday, Friday, open Spotify." -> "open Spotify.")
 * without destroying genuine commands; returns `{ hadWake, remainder }`.
 */
export function stripRepeatedWakePhrases(
  rawText: string,
  wakePhrase = "hey friday",
): { hadWake: boolean; remainder: string } {
  let text = (rawText || "").trim().replace(/\s+/g, " ");
  if (!text) return { hadWake: false, remainder: "" };
  const esc = wakePhrase
    .trim()
    .toLowerCase()
    .replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const wakePrefixRe = new RegExp(
    `^(?:(?:${esc}|hey\\s+friday|hei\\s+friday|hay\\s+friday|hi\\s+friday|ok(?:ay)?\\s+friday|friday)[,.:;!?\\s—–-]+)+`,
    "i",
  );
  const exactWakeRe = new RegExp(
    `^(?:${esc}|hey\\s+friday|hei\\s+friday|hay\\s+friday|hi\\s+friday|ok(?:ay)?\\s+friday|friday)[,.:;!?\\s—–-]*$`,
    "i",
  );
  if (exactWakeRe.test(text)) {
    return { hadWake: true, remainder: "" };
  }
  const next = text.replace(wakePrefixRe, "").trim();
  if (next !== text) {
    return { hadWake: true, remainder: next };
  }
  return { hadWake: false, remainder: text };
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

function isActiveVoiceTurnState(state: VoiceState): boolean {
  return ACTIVE_VOICE_TURN_STATES.has(state);
}

export class FridayVoiceController {
  private settings: DesktopSettings;
  private snapshot: VoiceSnapshot = createInitialVoiceSnapshot();
  private listeners = new Set<(snap: VoiceSnapshot) => void>();
  private generation = 0;
  private disposed = false;
  private activeReqGen = 0;
  private voiceMode: VoiceCaptureMode = "command";

  private capture: AdaptiveAudioCapture | null = null;
  private partialInFlight = false;
  private partialSeq = 0;
  private lastPartialRaw = "";
  private listenStartedAt = 0;
  private firstPartialRecorded = false;
  private lastTurnWasConversational = false;
  private idleReturnTimer: number | null = null;
  private lastLevelEmitAt = 0;
  private lastLevelEmitted = 0;

  // Dynamic contextual vocabulary, installed app catalog & registered native protocols
  private cachedAppNames: string[] = [];
  private indexedAppCatalog: AppCatalogCandidate[] = [];
  private registeredProtocols: string[] = [];
  private appsFetchedAt = 0;
  private lastRawEntitySpan = "";
  private lastEntityCategory: "application" | "music" | "entity" = "application";

  // Streaming Gemini Aoede TTS playback queue (single authoritative audio path — ZERO browser/SAPI fallback!)
  private readonly desktopClientId = `desktop-notch-${Math.random().toString(36).slice(2, 8)}`;
  private ttsQueue: Array<{
    gen: number;
    text: string;
    responseId: string;
    clock: VoiceTurnClock | null;
    priority?: "interactive" | "background";
    mode?: "wake_ack" | "short_ack" | "normal";
  }> = [];
  private ttsPlaying = false;
  private currentAudio: HTMLAudioElement | null = null;
  private ttsAudioCtx: AudioContext | null = null;
  private ttsStreamNodes: AudioBufferSourceNode[] = [];
  private activeTtsRequestId: string | null = null;
  private activeTtsPlaybackStartedAt: number | null = null;
  private activeTtsStreamId: string | null = null;
  private activeTtsResponseId: string | null = null;
  private claimedTurnGen: number | null = null;
  private claimedTurnGranted = true;
  private prefetchedTts: {
    gen: number;
    responseId: string;
    streamId: string;
    chunks: Array<{
      pcmB64: string;
      sampleRate: number;
      requestId: string;
      voiceId: string;
      provider: string;
    }>;
    done: boolean;
    cancelled: boolean;
    error: string | null;
    httpStatus?: number | null;
    onUpdate: (() => void) | null;
    dispose: () => void;
  } | null = null;
  private lastFailedTtsText: string | null = null;
  private currentPlaybackAbort: (() => void) | null = null;
  private streamChunker = new SpeechSentenceChunker();
  private activeReqId: string | null = null;
  private activeThreadId: string | null = null;
  private pendingConfirmationToken: string | null = null;
  private pendingPosClarification = false;
  private lastActionText: string | null = null;
  private turnClock: VoiceTurnClock | null = null;
  private pendingClockRoute: VoiceTurnSummary["route"] | null = null;
  private turnAbort: AbortController | null = null;
  private streamGuard: ActionStreamGuard | null = null;
  private unlistenChat: (() => void) | null = null;
  private unlistenDaemon: (() => void) | null = null;
  private unlistenConversation: (() => void) | null = null;
  private daemonActive = false;
  private daemonReachable = false;
  private privacyPollTimer: ReturnType<typeof setInterval> | null = null;
  private listenWatchdogTimer: ReturnType<typeof setTimeout> | null = null;
  private miniSkydiveFlags: MiniSkydiveDesktopFlags = { ...DEFAULT_MINISKYDIVE_FLAGS };
  private speculativeCoord = new SpeculativeTurnCoordinator();
  private conversationClient!: DesktopConversationClient;

  public setMiniSkydiveFlags(patch: Partial<MiniSkydiveDesktopFlags>): void {
    this.miniSkydiveFlags = { ...this.miniSkydiveFlags, ...patch };
    if (!this.miniSkydiveFlags.enabled) {
      this.speculativeCoord.interrupt();
    }
  }

  public getMiniSkydiveFlags(): MiniSkydiveDesktopFlags {
    return { ...this.miniSkydiveFlags };
  }

  public getExecutionLedger(): ReadonlyArray<ExecutionLedgerEntry> {
    return this.speculativeCoord.getLedger();
  }

  public getNotchInteractionState(opts?: {
    micUnavailable?: boolean;
    asrUnavailable?: boolean;
    connectionUnavailable?: boolean;
    observing?: boolean;
  }): NotchInteractionState {
    return mapVoiceSnapshotToNotchState(this.snapshot, opts);
  }

  private finishedTurnClearPatch(clearTerminalActiveTask = true): Partial<VoiceSnapshot> {
    const clearActive =
      clearTerminalActiveTask &&
      Boolean(this.snapshot.activeTask && TERMINAL_VOICE_TASK_STATUSES.has(this.snapshot.activeTask.status));
    return {
      partialTranscript: "",
      stableTranscript: "",
      provisionalTranscript: "",
      finalTranscript: "",
      rawTranscript: "",
      responseText: "",
      wakeAckText: null,
      errorText: null,
      clarificationReason: null,
      preparedIntentLabel: null,
      pendingOptions: this.conversationClient.hasPendingApproval() ? this.snapshot.pendingOptions : [],
      action: null,
      micLevel: 0,
      streams: createInitialStreamsMap(),
      ...(clearActive ? { activeTask: null } : {}),
    };
  }

  public clearPastJobs(): void {
    const hasLiveTask =
      this.conversationClient.hasLiveTask() ||
      this.snapshot.activeTasks.some((t) => !TERMINAL_VOICE_TASK_STATUSES.has(t.status)) ||
      Boolean(
        this.snapshot.activeTask && !TERMINAL_VOICE_TASK_STATUSES.has(this.snapshot.activeTask.status),
      );
    if (hasLiveTask) {
      void this.conversationClient.cancelActiveTask(false);
    }
    this.clearIdleReturnTimer();
    this.conversationClient.clearCompletedTasks(true);
    const keepVoice = isActiveVoiceTurnState(this.snapshot.state) && !this.snapshot.globallyMuted;
    this.emit({
      ...this.finishedTurnClearPatch(true),
      activeTask: null,
      activeTasks: [],
      recentTasks: [],
      pendingOptions: [],
      ...(keepVoice ? {} : { state: "idle", voiceSessionActive: false }),
    });
  }

  public setGlobalMute(muted: boolean): void {
    const hadDaemon = this.daemonActive;
    this.settings = { ...this.settings, voiceGlobalMute: muted };
    if (muted) {
      this.generation += 1;
      this.clearIdleReturnTimer();
      this.stopCaptureHardware();
      this.stopTtsPlayback("globally_muted");
      this.activeReqId = null;
      this.partialInFlight = false;
      this.emit({
        globallyMuted: true,
        wakeActive: false,
        wakeOperational: false,
        wakeInferenceActive: false,
        voiceSessionActive: false,
        state: "idle",
        partialTranscript: "",
        errorText: null,
        micLevel: 0,
      });
    } else {
      // Clean unmute: clear sticky mute/offline error and re-arm daemon listener immediately
      this.emit({
        globallyMuted: false,
        errorText: null,
        lastFailureReason: null,
        ...(this.snapshot.engineUsed === "daemon_unavailable" ? { engineUsed: "deepgram_nova3" } : {}),
        ...(this.snapshot.state === "error" ? { state: "idle" } : {}),
        micLevel: 0,
      });
      this.syncWakeListener();
    }
    if (hadDaemon || this.daemonActive) {
      void desktopBridge
        .voiceDaemonCommand("/control/mute", { muted })
        .then(() => this.pollPrivacyPolicy())
        .catch(() => {
          void this.pollPrivacyPolicy();
        });
    }
  }

  public setGameModeOverride(override: boolean): void {
    this.settings = { ...this.settings, voiceGameModeManualOverride: override };
    void this.pollPrivacyPolicy();
  }

  public async launchCandidate(displayName: string): Promise<void> {
    const clean = displayName.trim();
    if (!clean) return;
    const myGen = ++this.generation;
    this.emit({
      state: "executing",
      errorText: null,
      action: {
        intent: "local.launch_app",
        actionLabel: `Launch ${clean}`,
        capability: "local.launch_app",
        verified: false,
      },
    });
    const res = await desktopBridge.localLaunchApp(clean);
    if (myGen !== this.generation) return;
    const ok = res.ok !== false;
    this.emit({
      state: ok ? "completed" : "error",
      responseText: ok ? res.message || `Launched ${clean}.` : "",
      errorText: ok ? null : res.message || `Could not launch ${clean}.`,
      action: {
        intent: "local.launch_app",
        actionLabel: `Launch ${clean}`,
        capability: "local.launch_app",
        verified: ok,
      },
    });
    if (ok) {
      void this.conversationClient.syncAppContext(clean, {
        bridgeConfigured: Boolean(this.settings.aoiBaseUrl),
        action: "launched",
        verified: true,
        registeredProtocols: this.registeredProtocols,
      });
      soundManager.playEvent("todo.complete", this.settings);
      this.scheduleReturnToIdle(1800, myGen);
    }
  }

  constructor(settings: DesktopSettings) {
    this.settings = settings;
    this.voiceMode = normalizeVoiceMode(settings.voiceMode);
    this.snapshot = { ...this.snapshot, voiceMode: this.voiceMode };
    this.conversationClient = new DesktopConversationClient(
      this.desktopClientId,
      this.activeThreadId || "desktop-voice",
      {
        onTaskUpdated: (task, allTasks) => this.handleCoordinatorTaskUpdate(task, allTasks),
        onDialogue: (dlg, task) => this.handleCoordinatorDialogue(dlg, task),
        onContextUpdated: ({ slotState, pendingOptions, appContext, entityContext, streams }) =>
          this.emit({
            slotState,
            pendingOptions,
            ...(appContext !== undefined ? { appContext } : {}),
            ...(entityContext !== undefined ? { entityContext } : {}),
            ...(streams ? { streams } : {}),
          }),
      },
    );
    this.bindChatStream();
    void desktopBridge
      .listenConversationEvents((ev) => this.conversationClient.handleStreamEvent(ev))
      .then((fn) => {
        if (this.disposed) {
          fn();
          return;
        }
        this.unlistenConversation = fn;
      })
      .catch(() => {});
    void this.refreshContextualApps();
  }

  public approveCoordinatorStep(stepId: string, approved: boolean): void {
    void this.conversationClient.approveStep(stepId, approved);
  }

  public cancelCoordinatorTask(modificationsOnly = false, taskId?: string): void {
    if (taskId) {
      void this.conversationClient.cancelTaskById(taskId, modificationsOnly);
      return;
    }
    void this.conversationClient.cancelActiveTask(modificationsOnly);
  }

  public selectVoiceOption(optionText: string): void {
    const clean = optionText.trim();
    if (!clean) return;
    this.emit({ pendingOptions: [], clarificationReason: null });
    void this.handleTranscript(clean);
  }

  private mapCoordinatorSteps(task: CoordinatorTaskPlan): ActionStepFeedback[] {
    return task.steps.map((s) => ({
      label: s.title,
      status:
        s.status === "verified"
          ? "done"
          : s.status === "running" || s.status === "started" || s.status === "awaiting_client"
            ? "running"
            : s.status === "failed" || s.status === "blocked"
              ? "failed"
              : s.status === "cancelled" || s.status === "superseded"
                ? "skipped"
                : "pending",
      detail: s.summary || s.error || undefined,
    }));
  }

  private handleCoordinatorTaskUpdate(
    task: CoordinatorTaskPlan | null,
    allTasks?: { active: CoordinatorTaskPlan[]; recent: CoordinatorTaskPlan[] },
  ): void {
    const activeList = allTasks?.active ?? (task ? [task] : []);
    const recentList = allTasks?.recent ?? (task ? [task] : []);
    if (!task) {
      this.emit({ activeTask: null, activeTasks: activeList, recentTasks: recentList });
      return;
    }
    const awaiting = task.steps.some((s) => s.status === "awaiting_approval");
    const verified = task.status === "verified";
    const running = task.status === "running" || task.status === "started";
    const planned = task.status === "planned";
    const hasLive = activeList.length > 0 || running || planned || awaiting;
    const voiceTurnActive = isActiveVoiceTurnState(this.snapshot.state);
    const hydratingTerminalWhileIdle =
      !hasLive && this.snapshot.state === "idle" && !this.ttsPlaying && !this.activeReqId;
    const nextState: VoiceState = awaiting
      ? "awaiting_confirmation"
      : running
        ? voiceTurnActive
          ? this.snapshot.state
          : "executing"
        : planned
          ? voiceTurnActive
            ? this.snapshot.state
            : "thinking"
          : voiceTurnActive || hydratingTerminalWhileIdle
            ? this.snapshot.state
            : verified
              ? "completed"
              : task.status === "failed"
                ? "error"
                : task.status === "cancelled"
                  ? "cancelled"
                  : this.snapshot.state;
    this.emit({
      state: nextState,
      ...(nextState === "error" && task.findings_summary ? { errorText: task.findings_summary } : {}),
      voiceSessionActive: hasLive || voiceTurnActive || this.ttsPlaying || Boolean(this.activeReqId),
      conversationId: this.conversationClient.getConversationId(),
      activeTask: task,
      activeTasks: activeList,
      recentTasks: recentList,
      action: {
        intent: `coordinator.${task.domain}`,
        actionLabel: awaiting
          ? `Approval needed (v${task.plan_version})`
          : verified
            ? `Verified · ${task.goal.slice(0, 44)}`
            : `${task.goal.slice(0, 40)} · v${task.plan_version}`,
        capability: `coordinator.${task.domain}`,
        verified,
        pendingConfirmation: awaiting,
        steps: this.mapCoordinatorSteps(task),
      },
    });
    if (!hasLive && !voiceTurnActive && !this.ttsPlaying && !this.activeReqId) {
      // Hold Voice Notch visible briefly after opening an app/completing a task so the user
      // isn't kicked back to Media/Apps before speaking their follow-up command!
      const holdMs = this.conversationClient.isAwaitingContinuation()
        ? 8000
        : verified
          ? 4500
          : 2500;
      this.scheduleReturnToIdle(holdMs, this.generation);
    }
  }

  private handleCoordinatorDialogue(
    dlg: CoordinatorDialogue,
    task: CoordinatorTaskPlan | null,
  ): void {
    if (dlg.preempt_progress) {
      this.ttsQueue = this.ttsQueue.filter((item) => item.priority !== "background");
    }
    const patch: Partial<VoiceSnapshot> = {
      responseText: dlg.display_text,
      activeTask: task ?? this.snapshot.activeTask,
    };
    if (dlg.mode === "wake_ack") {
      patch.wakeAckText = dlg.display_text;
    }
    const voiceTurnActive = isActiveVoiceTurnState(this.snapshot.state);
    if (dlg.category === "clarification_question") {
      patch.clarificationReason = dlg.display_text;
      if (!voiceTurnActive) patch.state = "clarifying";
    } else if (dlg.category === "completion_summary" && !voiceTurnActive) {
      patch.state = "completed";
    }
    this.emit(patch);

    if (dlg.mode === "wake_ack") {
      // Visual ack text only here — instant local chime fires right on wake_detected,
      // and we never block or talk over the user with a ~3s remote VPS TTS ack.
      return;
    }
    const isFillerShortAck =
      (dlg.mode === "short_ack" || dlg.category === "short_ack") &&
      (dlg.spoken_text || "").trim().length <= 24;
    if (isFillerShortAck) {
      // Skip 2.7-4.2s cloud TTS for brief fillers like "On it." / "Sure." so they never
      // talk over follow-up commands or delay the real answer!
      return;
    }
    const ownedByUs =
      !dlg.playback_owner_client_id || dlg.playback_owner_client_id === this.desktopClientId;
    if (ownedByUs && this.settings.voiceAutoSpeak !== false && dlg.speakable && dlg.spoken_text) {
      this.enqueueSpeak(dlg.spoken_text, this.generation, dlg.response_id, dlg.priority, dlg.mode);
    }
  }

  public updateSettings(next: DesktopSettings): void {
    const profileChanged = next.voiceSttProfile !== this.settings.voiceSttProfile;
    const daemonCfgChanged =
      next.voiceMiniskydiveEnabled !== this.settings.voiceMiniskydiveEnabled ||
      next.voiceStreamingEnabled !== this.settings.voiceStreamingEnabled ||
      next.voiceEarlyExecutionEnabled !== this.settings.voiceEarlyExecutionEnabled ||
      next.wakeWordEnabled !== this.settings.wakeWordEnabled ||
      next.wakePhrase !== this.settings.wakePhrase ||
      next.wakeSensitivity !== this.settings.wakeSensitivity ||
      next.voiceSilenceTimeoutSec !== this.settings.voiceSilenceTimeoutSec ||
      next.voiceGameModeAutoPause !== this.settings.voiceGameModeAutoPause ||
      next.voiceGameModeManualOverride !== this.settings.voiceGameModeManualOverride ||
      next.gameModeVoiceEnabled !== this.settings.gameModeVoiceEnabled ||
      next.voiceGlobalMute !== this.settings.voiceGlobalMute ||
      next.voiceMicDeviceId !== this.settings.voiceMicDeviceId ||
      next.voiceBargeInEnabled !== this.settings.voiceBargeInEnabled ||
      next.permissions.microphone !== this.settings.permissions.microphone;
    this.settings = next;
    const streamingOn = Boolean(next.voiceMiniskydiveEnabled || next.voiceStreamingEnabled);
    const wakeOn = Boolean(
      next.wakeWordEnabled && next.permissions.microphone && !next.voiceGlobalMute,
    );
    this.setMiniSkydiveFlags({
      enabled: streamingOn || wakeOn,
      voiceEnabled: streamingOn || wakeOn,
      wakewordEnabled: wakeOn,
      streamingEnabled: streamingOn || wakeOn,
      earlyExecutionEnabled: Boolean(next.voiceEarlyExecutionEnabled ?? next.voiceMiniskydiveEnabled),
      computerUseEnabled: Boolean(next.voiceMiniskydiveEnabled && next.voiceMiniskydiveComputerUse),
      notchEnabled: streamingOn || wakeOn,
    });
    if (Boolean(next.voiceGlobalMute) !== this.snapshot.globallyMuted) {
      this.setGlobalMute(Boolean(next.voiceGlobalMute));
    }
    if (next.voiceMode !== undefined) {
      const normalized = normalizeVoiceMode(next.voiceMode);
      if (normalized !== this.voiceMode) {
        this.setVoiceMode(normalized);
      }
    }
    if (profileChanged && next.voiceSttProfile) {
      void desktopBridge.voiceSttSetProfile(next.voiceSttProfile);
    }
    if (daemonCfgChanged) {
      this.syncWakeListener();
    }
  }

  public subscribe(listener: (snap: VoiceSnapshot) => void): () => void {
    this.listeners.add(listener);
    listener(this.snapshot);
    return () => {
      this.listeners.delete(listener);
    };
  }

  public getSnapshot(): VoiceSnapshot {
    return this.snapshot;
  }

  public getVoiceMode(): VoiceCaptureMode {
    return this.voiceMode;
  }

  public getActiveEndpointingProfile(): EndpointingProfile {
    return this.capture
      ? this.capture.getActiveProfile()
      : resolveEndpointingProfile({ mode: this.voiceMode });
  }

  public setVoiceMode(mode: VoiceCaptureMode): void {
    const normalized = normalizeVoiceMode(mode);
    if (this.voiceMode === normalized && this.snapshot.voiceMode === normalized) return;
    this.voiceMode = normalized;
    // Live-reconfigure active audio capture session without dropping audio or interrupting actions
    if (this.capture) {
      this.capture.setMode(normalized);
    }
    this.turnClock?.setMetadata({ voiceMode: normalized });
    this.emit({ voiceMode: normalized });
  }

  private emit(patch: Partial<VoiceSnapshot>): void {
    this.snapshot = { ...this.snapshot, ...patch };
    for (const fn of this.listeners) fn(this.snapshot);
  }

  private clearIdleReturnTimer(): void {
    if (this.idleReturnTimer !== null) {
      globalThis.clearTimeout(this.idleReturnTimer);
      this.idleReturnTimer = null;
    }
  }

  public getConversationId(): string {
    return this.activeThreadId || this.conversationClient.getConversationId() || "desktop-voice";
  }

  private async ensureCanonicalConversationId(): Promise<string> {
    if (!this.activeThreadId) {
      try {
        const res = await desktopBridge.aoiGet<{ threads?: Array<{ id: string }> }>("/api/chat/threads?limit=1");
        this.activeThreadId = res?.threads?.[0]?.id || "desktop-voice";
      } catch {
        this.activeThreadId = "desktop-voice";
      }
    }
    this.conversationClient.setConversationId(this.activeThreadId);
    if (this.snapshot.conversationId !== this.activeThreadId) {
      this.emit({ conversationId: this.activeThreadId });
    }
    return this.activeThreadId;
  }

  /**
   * Explicitly end the active voice session and return the Notch to idle.
   * This is the ONLY normal transition that closes the voice workspace when
   * tasks are done or the user clicks End/Close.
   */
  private clearListenWatchdog(): void {
    if (this.listenWatchdogTimer) {
      clearTimeout(this.listenWatchdogTimer);
      this.listenWatchdogTimer = null;
    }
  }

  private armListenWatchdog(timeoutMs = 9500): void {
    this.clearListenWatchdog();
    const myGen = this.generation;
    this.listenWatchdogTimer = globalThis.setTimeout(() => {
      this.listenWatchdogTimer = null;
      if (myGen !== this.generation) return;
      const st = this.snapshot.state;
      if (
        st !== "listening" &&
        st !== "speech_detected" &&
        st !== "wake_detected" &&
        st !== "connecting_provider"
      ) {
        return;
      }
      if (this.daemonActive && this.daemonReachable) {
        void desktopBridge.voiceDaemonCommand("/control/stop-listening", {
          reason: "client_listen_watchdog",
        });
      }
      this.stopCaptureHardware();
      this.emit({
        state: this.conversationClient.hasLiveTask() ? "executing" : "idle",
        voiceSessionActive: this.conversationClient.hasLiveTask(),
        partialTranscript: "",
        stableTranscript: "",
        provisionalTranscript: "",
        preparedIntentLabel: null,
        micLevel: 0,
      });
    }, timeoutMs);
  }

  public endVoiceSession(cancelTasks = false): void {
    this.generation += 1;
    this.clearIdleReturnTimer();
    this.clearListenWatchdog();
    this.stopTtsPlayback("session_ended");
    this.stopCaptureHardware();
    this.activeReqId = null;
    this.partialInFlight = false;
    if (cancelTasks && (this.conversationClient.hasLiveTask() || this.conversationClient.hasPendingApproval())) {
      void this.conversationClient.cancelActiveTask(false);
    }
    if (this.daemonActive) {
      void desktopBridge.voiceDaemonCommand("/control/emergency-stop", {});
    }
    this.emit({
      ...this.finishedTurnClearPatch(true),
      state: "idle",
      voiceSessionActive: false,
      fullDuplexActive: false,
    });
  }

  private scheduleReturnToIdle(delayMs: number, gen: number): void {
    this.clearIdleReturnTimer();
    const effectiveDelay = delayMs;
    this.idleReturnTimer = globalThis.setTimeout(() => {
      this.idleReturnTimer = null;
      if (gen !== this.generation) return;
      const hasLiveActive = this.snapshot.activeTasks.some((t) => !TERMINAL_VOICE_TASK_STATUSES.has(t.status));
      if (
        this.ttsPlaying ||
        this.activeReqId ||
        this.conversationClient.hasLiveTask() ||
        this.conversationClient.hasPendingApproval() ||
        hasLiveActive ||
        (this.snapshot.state === "clarifying" && this.snapshot.pendingOptions.length > 0) ||
        this.snapshot.action?.pendingConfirmation ||
        isActiveVoiceTurnState(this.snapshot.state) ||
        this.snapshot.state === "executing" ||
        this.snapshot.state === "thinking" ||
        this.snapshot.state === "understanding" ||
        this.snapshot.state === "awaiting_confirmation" ||
        this.snapshot.state === "clarifying"
      ) {
        return;
      }
      this.emit({
        ...this.finishedTurnClearPatch(true),
        state: "idle",
        voiceSessionActive: false,
      });
    }, effectiveDelay);
  }

  private async refreshContextualApps(): Promise<void> {
    if (Date.now() - this.appsFetchedAt < 120_000 && this.cachedAppNames.length > 0) return;
    try {
      const [apps, protocols] = await Promise.all([
        desktopBridge.localListApps(),
        desktopBridge.localListRegisteredProtocols().catch(() => [] as string[]),
      ]);
      this.registeredProtocols = protocols;
      this.indexedAppCatalog = apps.map((a) => ({
        id: a.id,
        displayName: a.displayName,
        aliases: a.aliases || [],
      }));
      this.cachedAppNames = apps
        .slice(0, 40)
        .map((a) => a.displayName)
        .filter(Boolean);
      this.appsFetchedAt = Date.now();
      if (this.daemonActive && this.cachedAppNames.length > 0) {
        const aliases = apps
          .slice(0, 20)
          .flatMap((a) => a.aliases || [])
          .filter(Boolean)
          .slice(0, 20);
        void desktopBridge.voiceDaemonCommand("/config", {
          app_names: this.cachedAppNames.slice(0, 20),
          aliases,
        });
      }
    } catch {
      // Non-fatal
    }
  }

  private bindChatStream(): void {
    void desktopBridge
      .listenChatStream((chunk) => {
        if (!this.activeReqId || chunk.requestId !== this.activeReqId) return;
        const gen = this.activeReqGen;
        if (gen !== this.generation) return;
        if (
          chunk.event === "tool_start" ||
          chunk.event === "tool_call" ||
          chunk.event === "tool_status"
        ) {
          const toolName = String(chunk.data?.tool || chunk.data?.name || "capability");
          this.turnClock?.mark("firstExecutedAction");
          this.emit({
            state: "executing",
            action: {
              intent: toolName,
              actionLabel: `Running ${toolName.replace(/_/g, " ")}`,
              capability: `aoi.${toolName}`,
              verified: false,
            },
          });
          return;
        }
        if (chunk.event === "tool_end" || chunk.event === "tool_result") {
          const toolName = String(chunk.data?.tool || chunk.data?.name || this.snapshot.action?.intent || "capability");
          const ok = chunk.data?.ok !== false;
          this.turnClock?.mark("persistenceConfirm");
          this.emit({
            action: {
              intent: toolName,
              actionLabel: `${ok ? "Verified" : "Failed"}: ${toolName.replace(/_/g, " ")}`,
              capability: `aoi.${toolName}`,
              verified: ok,
            },
          });
          return;
        }
        if (chunk.event === "token" || chunk.event === "delta" || chunk.event === "message") {
          const rawPiece =
            typeof chunk.data?.delta === "string"
              ? chunk.data.delta
              : typeof chunk.data?.text === "string"
                ? chunk.data.text
                : typeof chunk.data?.content === "string"
                  ? chunk.data.content
                  : "";
          if (!rawPiece) return;
          const offset = typeof chunk.data?.offset === "number" ? chunk.data.offset : undefined;
          const attempt = typeof chunk.data?.attempt === "number" ? chunk.data.attempt : undefined;
          const piece = this.streamGuard
            ? this.streamGuard.feedTextChunk(
                offset !== undefined ? { text: rawPiece, offset, attempt } : rawPiece,
                gen,
              )
            : rawPiece;
          if (this.streamGuard?.divergedReason) {
            this.activeReqId = null;
            this.streamGuard = null;
            this.emit({ state: "error", errorText: "Stream diverged — halted safely." });
            return;
          }
          if (!piece) return;
          this.turnClock?.mark("plannerFirstToken");
          this.turnClock?.mark("firstVisibleResponse");
          const nextFull = this.snapshot.responseText + piece;
          this.emit({ responseText: nextFull });
          if (this.settings.voiceAutoSpeak !== false) {
            const sentences = this.streamChunker.push(piece);
            for (const s of sentences) {
              this.enqueueSpeak(s, gen);
            }
          }
        } else if (chunk.event === "error") {
          const err = String(chunk.data?.error || "AOI connection failed");
          this.activeReqId = null;
          if (this.daemonActive) {
            void desktopBridge.voiceDaemonCommand("/control/executing", { executing: false });
          }
          this.streamChunker.reset();
          this.finalizeTurnClock("error");
          this.emit({ state: "error", errorText: err });
          playFridaySfx("error_gentle", this.settings.soundEnabled, this.settings.soundVolume);
        } else if (chunk.event === "done") {
          this.activeReqId = null;
          if (this.daemonActive) {
            void desktopBridge.voiceDaemonCommand("/control/executing", { executing: false });
          }
          this.streamGuard = null;
          if (typeof chunk.data?.thread_id === "string") {
            this.activeThreadId = chunk.data.thread_id;
          }
          if (this.turnClock) {
            this.turnClock.mark("persistenceConfirm");
            this.turnClock.mark("firstVisibleResponse");
          }
          const leftovers = this.streamChunker.flush();
          if (leftovers.length > 0 && this.settings.voiceAutoSpeak !== false) {
            for (const s of leftovers) {
              this.enqueueSpeak(s, gen);
            }
          }
          const willSpeak = this.settings.voiceAutoSpeak !== false && (this.ttsPlaying || this.ttsQueue.length > 0);
          if (!willSpeak) {
            this.finalizeTurnClock("llm_planner");
            if (this.snapshot.action && !this.snapshot.errorText) {
              this.emit({
                state: "completed",
                action: { ...this.snapshot.action, verified: true },
              });
            }
            this.scheduleReturnToIdle(2200, gen);
          } else {
            this.pendingClockRoute = "llm_planner";
          }
        }
      })
      .then((fn) => {
        this.unlistenChat = fn;
      });
  }

  private finalizeTurnClock(route: VoiceTurnSummary["route"]): void {
    this.pendingClockRoute = null;
    if (!this.turnClock) return;
    if (!this.turnClock.isFinalized()) {
      voiceClockStore.record(this.turnClock.finish(route));
    }
    this.turnClock = null;
  }

  private stopTtsPlayback(reason = "barge_in"): void {
    const prevResp = this.activeTtsResponseId;
    const prevReq = this.activeTtsRequestId;
    const playedMs =
      this.activeTtsPlaybackStartedAt !== null
        ? Math.max(0, Math.round(performance.now() - this.activeTtsPlaybackStartedAt))
        : 0;
    this.activeTtsResponseId = null;
    this.activeTtsRequestId = null;
    this.activeTtsPlaybackStartedAt = null;
    this.activeTtsStreamId = null;
    this.claimedTurnGen = null;
    this.claimedTurnGranted = true;
    this.clearPrefetchedTts();
    this.streamChunker.reset();
    this.ttsQueue = [];
    this.ttsPlaying = false;
    void desktopBridge
      .aoiVoiceTtsCancel({
        requestId: prevReq || undefined,
        responseId: prevResp || undefined,
        clientId: this.desktopClientId,
        reason,
        playedAudioDurationMs: playedMs,
      })
      .catch(() => {});
    if ((prevResp || prevReq) && this.settings.aoiBaseUrl) {
      void desktopBridge
        .aoiPost("/api/voice/playback/state", {
          request_id: prevReq || "",
          response_id: prevResp || "",
          client_id: this.desktopClientId,
          state: reason === "barge_in" ? "barge_in" : "cancelled",
          reason,
          played_audio_duration_ms: playedMs,
        })
        .catch(() => {});
    }
    if (this.daemonActive) {
      void desktopBridge.voiceDaemonCommand("/control/speaking", { speaking: false });
    }
    if (this.ttsStreamNodes.length > 0) {
      const nodes = this.ttsStreamNodes;
      this.ttsStreamNodes = [];
      for (const n of nodes) {
        try {
          n.onended = null;
          n.stop();
          n.disconnect();
        } catch {}
      }
    }
    if (this.currentAudio) {
      const audio = this.currentAudio;
      this.currentAudio = null;
      try {
        audio.onplaying = null;
        audio.onended = null;
        audio.onerror = null;
        audio.pause();
        audio.src = "";
      } catch {}
    }
    if (this.currentPlaybackAbort) {
      const abort = this.currentPlaybackAbort;
      this.currentPlaybackAbort = null;
      abort();
    }
  }

  public retryLastSpeech(): void {
    const text = this.lastFailedTtsText;
    if (!text) return;
    this.lastFailedTtsText = null;
    this.emit({ ttsError: null, canRetryTts: false });
    this.enqueueSpeak(text, this.generation, `retry-${Date.now()}`);
  }

  /**
   * Stop ONLY speech output and cancel backend TTS generation while preserving the
   * active conversation, background tasks, and standby/listening microphone state.
   */
  public stopSpeakingOnly(reason = "user_stopped_speaking"): void {
    this.generation += 1;
    this.stopTtsPlayback(reason);
    if (this.snapshot.state === "speaking") {
      const keepExecuting = this.conversationClient.hasLiveTask() || this.snapshot.activeTasks.length > 0;
      this.emit({
        state: keepExecuting ? "executing" : "completed",
        fullDuplexActive: false,
      });
    }
  }

  /**
   * Instant barge-in / interruption: stops TTS, active LLM stream & mic cleanly in < 50ms.
   * Preserves active Friday 3.0 background diagnostic/planning tasks so the user can add
   * requirements, ask interim questions, or redirect without restarting completed checks!
   */
  public interrupt(relisten = false): void {
    const t0 = performance.now();
    this.generation += 1;
    this.clearIdleReturnTimer();
    this.streamGuard?.cancel("interrupted");
    this.streamGuard = null;
    this.speculativeCoord.interrupt();
    if (this.miniSkydiveFlags.enabled && this.settings.aoiBaseUrl) {
      void desktopBridge.aoiPost("/api/integrations/miniskydive/control/stop", {}).catch(() => {});
    }
    if (this.daemonActive) {
      void desktopBridge.voiceDaemonCommand("/control/emergency-stop", {});
    }
    this.activeReqId = null;
    this.partialInFlight = false;
    this.stopTtsPlayback("barge_in");
    const bargeInMs = Math.round((performance.now() - t0) * 100) / 100;
    if (this.settings.aoiBaseUrl && this.conversationClient.hasLiveTask()) {
      this.conversationClient.notifyInterrupt(bargeInMs, false);
    }
    this.finalizeTurnClock("cancelled");
    this.stopCaptureHardware();
    if (relisten) {
      this.emit({
        state: "interrupted",
        partialTranscript: "",
        errorText: null,
        clarificationReason: null,
        micLevel: 0,
      });
      void this.startListening();
    } else {
      const hasLive = this.conversationClient.hasLiveTask() || this.snapshot.activeTasks.length > 0;
      this.emit({
        state: hasLive ? "executing" : "idle",
        voiceSessionActive: hasLive,
        partialTranscript: "",
        responseText: hasLive ? this.snapshot.responseText : "",
        errorText: null,
        clarificationReason: null,
        micLevel: 0,
      });
    }
  }

  /**
   * Phase B — Idempotent emergency cancellation (triggered by double-Esc or programmatic abort).
   * Stops active LLM/planner streams, pending voice actions, TTS playback, mic capture,
   * and invalidates pending confirmation tokens without falsely rolling back committed actions.
   */
  public emergencyCancel(_source = "double_esc"): boolean {
    const hasWork =
      this.snapshot.state !== "idle" ||
      this.activeReqId !== null ||
      this.capture !== null ||
      this.ttsPlaying ||
      this.ttsQueue.length > 0 ||
      this.currentAudio !== null ||
      this.pendingConfirmationToken !== null;
    if (!hasWork) return false;

    this.turnClock?.mark("cancelRequested");
    this.generation += 1;
    this.clearIdleReturnTimer();
    this.clearListenWatchdog();
    if (this.turnAbort) {
      try {
        this.turnAbort.abort();
      } catch {}
      this.turnAbort = null;
    }
    this.streamGuard?.cancel(_source);
    this.streamGuard = null;
    this.speculativeCoord.interrupt();
    if (this.conversationClient.hasLiveTask() || this.conversationClient.hasPendingApproval()) {
      void this.conversationClient.cancelActiveTask(false);
    }
    if (this.miniSkydiveFlags.enabled && this.settings.aoiBaseUrl) {
      void desktopBridge.aoiPost("/api/integrations/miniskydive/emergency-stop", {}).catch(() => {});
    }
    if (this.daemonActive) {
      void desktopBridge.voiceDaemonCommand("/control/emergency-stop", {});
    }
    this.activeReqId = null;
    this.pendingConfirmationToken = null;
    this.pendingPosClarification = false;
    this.partialInFlight = false;
    this.stopTtsPlayback();
    this.turnClock?.mark("cancelAudioStopped");
    this.stopCaptureHardware();

    if (this.turnClock) {
      this.turnClock.mark("cancelCompleted");
      this.finalizeTurnClock("cancelled");
    }
    this.emit({
      state: "interrupted",
      partialTranscript: "",
      provisionalTranscript: "",
      preparedIntentLabel: null,
      responseText: "Cancelled.",
      errorText: null,
      clarificationReason: null,
      action: this.snapshot.action
        ? { ...this.snapshot.action, verified: false, pendingConfirmation: false }
        : null,
      micLevel: 0,
    });
    soundManager.playEvent("ui.click", this.settings);
    this.scheduleReturnToIdle(1200, this.generation);
    return true;
  }

  /**
   * Approve a pending Personal OS confirmation token directly from the Shelf UI.
   */
  public approvePendingConfirmation(): void {
    if (!this.pendingConfirmationToken) return;
    void this.executeInterpretedUtterance("yes", this.generation, 1.0);
  }

  /**
   * Reject/cancel a pending Personal OS confirmation token directly from the Shelf UI.
   */
  public rejectPendingConfirmation(): void {
    if (!this.pendingConfirmationToken) return;
    void this.executeInterpretedUtterance("cancel", this.generation, 1.0);
  }

  /**
   * Confirm a low-confidence interpreted utterance and execute it immediately.
   */
  public confirmClarification(editedText?: string): void {
    const target = (editedText ?? this.snapshot.finalTranscript).trim();
    if (!target) return;
    this.emit({ clarificationReason: null });
    void this.executeInterpretedUtterance(target, this.generation);
  }

  /**
   * Start listening with ultra-responsive 21ms DSP capture, 280ms streaming partials,
   * and optional silent follow-up turn timeout for continuous ChatGPT-like conversation.
   */
  public async startListening(followUpTimeoutMs = 0): Promise<void> {
    if (!this.settings.permissions.microphone) {
      this.emit({
        state: "error",
        errorText: "Microphone permission is off. Enable it in Tray menu or Settings → Voice.",
      });
      return;
    }
    if (this.settings.voiceGlobalMute) {
      this.emit({
        state: "idle",
        globallyMuted: true,
        errorText: "Microphone is globally muted — unmute to speak.",
      });
      return;
    }

    // Single authoritative microphone owner: if daemon flag went briefly stale after a restart,
    // probe loopback /health once before falling back to WebView2 getUserMedia + batch HTTP STT!
    if (this.daemonActive && !this.daemonReachable && followUpTimeoutMs === 0) {
      try {
        const probe = await desktopBridge.voiceDaemonHealth();
        if (probe?.reachable) {
          this.daemonReachable = true;
        }
      } catch {
        // Proceed to browser capture fallback only when daemon is truly unreachable
      }
    }

    if (this.daemonActive && this.daemonReachable && followUpTimeoutMs === 0) {
      this.generation += 1;
      this.activeReqId = null;
      this.clearIdleReturnTimer();
      this.stopTtsPlayback();
      this.stopCaptureHardware();
      this.speculativeCoord.resetTurn();
      this.emit({
        ...this.finishedTurnClearPatch(true),
        state: "initializing_mic",
        voiceSessionActive: true,
      });
      soundManager.playEvent("ui.click", this.settings);
      const res = await desktopBridge.voiceDaemonCommand("/control/start-listening", {
        reason: "push_to_talk",
      });
      if (res && res.ok === true) {
        this.emit({
          state: "listening",
          activeSessionId: typeof res.session_id === "string" ? res.session_id : this.snapshot.activeSessionId,
          engineUsed:
            this.snapshot.engineUsed && this.snapshot.engineUsed !== "daemon_unavailable"
              ? this.snapshot.engineUsed
              : "deepgram_nova3",
          errorText: null,
        });
        return;
      }
      // Do NOT poison daemonReachable on explicit policy refusals (muted/disabled/privacy paused)!
      const refuseReason = typeof res?.reason === "string" ? res.reason : "";
      if (refuseReason === "mic_muted" || refuseReason === "mic_disabled" || refuseReason === "privacy_paused") {
        this.emit({
          state: "idle",
          voiceSessionActive: false,
          globallyMuted: refuseReason === "mic_muted" ? true : this.snapshot.globallyMuted,
          errorText:
            refuseReason === "mic_muted"
              ? "Microphone is muted — click the mic button to unmute."
              : refuseReason === "mic_disabled"
                ? "Microphone permission is off in Settings → Voice."
                : "Microphone is paused for privacy.",
        });
        return;
      }
      // Daemon transport failed -> gracefully fall back to browser capture below
      this.daemonReachable = false;
    }

    this.clearIdleReturnTimer();
    if (this.snapshot.state === "speaking" || this.snapshot.state === "thinking") {
      this.interrupt(false);
    } else {
      this.stopCaptureHardware();
    }

    void this.refreshContextualApps();

    const myGen = ++this.generation;
    this.partialInFlight = false;
    this.partialSeq = 0;
    this.lastPartialRaw = "";
    this.listenStartedAt = performance.now();
    this.firstPartialRecorded = false;

    const provider = this.settings.voiceSttProvider || "auto";
    const localPartialsSupported = provider === "local";
    // Show "Starting mic…" until getUserMedia + AudioContext actually succeed (never fake Listening!).
    this.emit({
      state: "initializing_mic",
      voiceMode: this.voiceMode,
      partialTranscript: "",
      stableTranscript: "",
      provisionalTranscript: "",
      preparedIntentLabel: null,
      rawTranscript: "",
      finalTranscript: "",
      responseText: "",
      errorText: null,
      clarificationReason: null,
      audioWarning: null,
      micLevel: 0,
      confidence: null,
      detectedLanguage: null,
      firstPartialMs: null,
      speechEndToFinalMs: null,
      intentResolveMs: null,
      usedFallback: false,
      captureMode: provider === "remote" ? "remote_cloud" : "local_stream",
    });
    if (followUpTimeoutMs === 0) {
      soundManager.playEvent("ui.click", this.settings);
    }

    const vocab = buildContextualVocabulary(
      this.cachedAppNames,
      this.settings.voiceCustomVocab || "",
    );
    const lang = this.settings.voiceLang || "auto";
    this.turnClock = new VoiceTurnClock();
    this.turnClock.setMetadata({ voiceMode: this.voiceMode });
    this.turnClock.mark("firstAudioFrame", this.listenStartedAt);

    const capture = new AdaptiveAudioCapture({
      onReady: (deviceLabel) => {
        if (myGen !== this.generation) return;
        this.emit({
          state: "listening",
          deviceUsed: deviceLabel,
          errorText: null,
        });
      },
      onLevel: (level, speechActive, diag) => {
        if (myGen !== this.generation) return;
        if (speechActive && (this.snapshot.state === "listening" || this.snapshot.state === "initializing_mic")) {
          this.turnClock?.mark("firstSpeechDetected");
        }
        const nextState: VoiceState =
          speechActive && (this.snapshot.state === "listening" || this.snapshot.state === "initializing_mic")
            ? "speech_detected"
            : this.snapshot.state;
        const nowTs = Date.now();
        const stateChanged = nextState !== this.snapshot.state;
        const droppedToZero = level === 0 && this.lastLevelEmitted > 0;
        const levelDelta = Math.abs(level - this.lastLevelEmitted);
        if (!stateChanged && !droppedToZero && (nowTs - this.lastLevelEmitAt < 60 || levelDelta < 0.015)) {
          return;
        }
        this.lastLevelEmitAt = nowTs;
        this.lastLevelEmitted = level;
        this.emit({
          state: nextState,
          micLevel: level,
          audioWarning: diag.warning,
          diagnostics: diag,
        });
      },
      onPartialAudio: (wavBytes) => {
        // Avoid duplicate cloud HTTP requests on non-streaming cloud STT providers
        if (myGen !== this.generation || this.partialInFlight || !localPartialsSupported) return;
        this.partialInFlight = true;
        const seq = ++this.partialSeq;
        const b64 = uint8ToBase64(wavBytes);
        void desktopBridge
          .voiceSttTranscribe(b64, {
            lang,
            hotwords: vocab.hotwords,
            prompt: vocab.prompt,
            isPartial: true,
          })
          .then((res) => {
            if (myGen !== this.generation || seq !== this.partialSeq) return;
            const text = res.text?.trim() || "";
            if (res.ok && text) {
              const { stableText, provisionalText, isContinuing } = stabilizePartialTranscript(
                this.lastPartialRaw,
                text,
              );
              this.lastPartialRaw = text;
              this.capture?.setContinuationHint(isContinuing);
              const preparedIntentLabel = previewSpeculativeIntent(stableText || text);
              const timing = this.capture?.getTimingMetrics();
              const patch: Partial<VoiceSnapshot> = {
                partialTranscript: text,
                stableTranscript: stableText,
                provisionalTranscript: provisionalText,
                preparedIntentLabel,
                detectedLanguage: res.language || null,
                engineUsed: res.engine || null,
                deviceUsed: res.device || null,
              };
              if (!this.firstPartialRecorded) {
                this.firstPartialRecorded = true;
                this.turnClock?.mark("firstPartial");
                const onsetBase = timing?.firstSpeechAt || this.listenStartedAt;
                patch.firstPartialMs = Math.round(performance.now() - onsetBase);
              }
              this.emit(patch);
            }
          })
          .catch(() => {
            // Partial streaming is best-effort; final decode handles fallback cleanly
          })
          .finally(() => {
            this.partialInFlight = false;
          });
      },
      onSpeechEnd: (wavBytes, diag) => {
        if (myGen !== this.generation) return;
        const timing = this.capture?.getTimingMetrics();
        const speechEndAt = timing?.lastSpeechAt || performance.now();
        const endpointAt = timing?.endpointDetectedAt || performance.now();
        this.turnClock?.mark("speechEnd", speechEndAt);
        this.turnClock?.mark("speechEndpointDetected", endpointAt);
        this.capture = null;
        void this.transcribeFinalClip(myGen, wavBytes, diag, vocab, lang, speechEndAt);
      },
      onError: (msg) => {
        if (myGen !== this.generation) return;
        this.capture = null;
        if (msg === "__FOLLOWUP_TIMEOUT__") {
          this.emit({ state: "idle", micLevel: 0, errorText: null });
          return;
        }
        this.emit({ state: "error", errorText: msg, micLevel: 0 });
      },
    });

    this.capture = capture;
    await capture.start({
      mode: this.voiceMode,
      deviceId: this.settings.voiceMicDeviceId || undefined,
      noiseSuppression: this.settings.voiceNoiseSuppression !== false,
      partialIntervalMs: this.voiceMode === "command" ? 240 : 320,
      noSpeechTimeoutMs: followUpTimeoutMs,
    });
  }

  private async transcribeFinalClip(
    myGen: number,
    wavBytes: Uint8Array,
    diag: LiveAudioDiagnostics,
    vocab: { hotwords: string; prompt: string },
    lang: string,
    speechEndAt: number,
  ): Promise<void> {
    this.emit({
      state: "transcribing",
      micLevel: 0,
      diagnostics: diag,
      audioWarning: diag.warning,
    });

    try {
      const b64 = uint8ToBase64(wavBytes);
      this.turnClock?.mark("sttRequestSent");
      const res = await desktopBridge.voiceSttTranscribe(b64, {
        lang,
        hotwords: vocab.hotwords,
        prompt: vocab.prompt,
        isPartial: false,
      });
      if (myGen !== this.generation) return;
      this.turnClock?.mark("finalTranscript");
      this.turnClock?.setMetadata({
        provider: res.engine || "unknown",
        device: res.device || "unknown",
        usedFallback: Boolean(res.usedFallback),
      });

      const speechEndToFinalMs = Math.round(performance.now() - speechEndAt);
      if (!res.ok || !res.text.trim()) {
        const rawErr = res.error || diag.warning || "";
        const isBlankSpeech =
          /HTTP\s*422|empty transcript|no speech|"text":""/i.test(rawErr) || !rawErr.trim();
        const errDetail = isBlankSpeech
          ? "Didn't catch that — try speaking again."
          : rawErr.replace(/\{.*$/, "").trim() || "Speech recognition unavailable.";
        this.emit({
          state: "error",
          errorText: errDetail,
          engineUsed: res.engine || null,
          deviceUsed: res.device || null,
          lastLatencyMs: res.latencyMs || null,
          speechEndToFinalMs,
        });
        this.scheduleReturnToIdle(2500, myGen);
        return;
      }

      // Phase 1–3: Two-Layer + Contextual Phonetic Entity Resolution (preserves rawTranscript verbatim!)
      const tIntent = performance.now();
      const resolved = this.applyContextualPhoneticResolution(res.text, res.confidence);
      const interpreted = interpretTranscript(
        resolved.normalizedTranscript || res.text,
        res.confidence,
        this.settings.voiceCustomVocab || "",
      );
      this.turnClock?.mark("intentDecision");
      const intentResolveMs = Math.max(1, Math.round(performance.now() - tIntent));

      this.emit({
        rawTranscript: res.text.trim(),
        finalTranscript: interpreted.interpretedTranscript,
        partialTranscript: interpreted.interpretedTranscript,
        stableTranscript: interpreted.interpretedTranscript,
        provisionalTranscript: "",
        preparedIntentLabel: null,
        confidence: res.confidence,
        detectedLanguage: res.language || null,
        engineUsed: res.engine || null,
        deviceUsed: res.device || null,
        usedFallback: res.usedFallback,
        lastLatencyMs: res.latencyMs,
        speechEndToFinalMs,
        intentResolveMs,
        correctionFeedback: resolved.correctionFeedback,
        resolutionDetail: resolved,
      });

      if (resolved.explicitCorrection) {
        await this.handleConfirmedCorrection(resolved.explicitCorrection, myGen);
        return;
      }

      if (
        (resolved.actionTier === "clarify" || resolved.actionTier === "ambiguous") &&
        resolved.clarificationPrompt
      ) {
        this.emit({
          state: "clarifying",
          responseText: resolved.clarificationPrompt,
          clarificationReason: resolved.clarificationPrompt,
          pendingOptions: resolved.clarificationOptions,
        });
        if (this.settings.voiceAutoSpeak !== false) {
          this.enqueueSpeak(resolved.clarificationPrompt, myGen, undefined, "interactive", "short_ack");
        }
        return;
      }

      if (interpreted.needsClarification) {
        this.emit({
          state: "clarifying",
          clarificationReason: interpreted.clarificationReason,
        });
        return;
      }

      await this.executeInterpretedUtterance(interpreted.interpretedTranscript, myGen, res.confidence);
    } catch (err) {
      if (myGen !== this.generation) return;
      this.emit({
        state: "error",
        errorText: `Speech transcription error: ${String(err)}`,
      });
    }
  }

  public stopListening(): void {
    // Ends ONLY the current speech capture turn — never cancels unrelated running background tasks!
    if (this.capture) {
      this.capture.finishNow();
    }
    if (this.daemonActive && this.daemonReachable) {
      void desktopBridge.voiceDaemonCommand("/control/stop-listening", { reason: "finish_speaking" });
    }
  }

  private stopCaptureHardware(): void {
    if (this.capture) {
      this.capture.stop(false);
      this.capture = null;
    }
  }

  private applyContextualPhoneticResolution(
    rawText: string,
    confidence: number,
  ): ContextualResolutionResult {
    const res = resolveContextualEntities({
      rawTranscript: rawText,
      asrConfidence: confidence,
      installedApps: this.indexedAppCatalog,
      activeDomain: this.conversationClient.getSlotState()?.active_domain || "",
    });
    if (res.resolvedEntities.length > 0 && !res.explicitCorrection) {
      this.lastRawEntitySpan = res.resolvedEntities[0].rawSpan;
      this.lastEntityCategory = res.resolvedEntities[0].category;
    } else if (res.phoneticCandidates.length > 0 && !res.explicitCorrection) {
      this.lastRawEntitySpan = res.phoneticCandidates[0].rawSpan;
      this.lastEntityCategory = res.phoneticCandidates[0].category;
    }
    return res;
  }

  private async handleConfirmedCorrection(
    corr: { canonical: string; category: "application" | "entity" },
    myGen: number,
  ): Promise<void> {
    const prevSpan = this.lastRawEntitySpan;
    this.lastRawEntitySpan = "";
    const matchedApp = this.indexedAppCatalog.find(
      (a) => a.displayName.toLowerCase() === corr.canonical.toLowerCase(),
    );
    if (prevSpan && prevSpan.toLowerCase() !== corr.canonical.toLowerCase()) {
      saveConfirmedPronunciationAlias({
        variant: prevSpan,
        canonical: corr.canonical,
        appId: matchedApp?.id,
        category: this.lastEntityCategory || corr.category,
      });
      if (matchedApp?.id) {
        void desktopBridge.localAddAlias(matchedApp.id, prevSpan).catch(() => {});
      }
      if (this.settings.aoiBaseUrl) {
        void desktopBridge
          .aoiPost("/api/conversation/aliases", {
            variant: prevSpan,
            canonical: corr.canonical,
            category: this.lastEntityCategory || corr.category,
          })
          .catch(() => {});
      }
      this.emit({
        correctionFeedback: {
          raw: prevSpan,
          resolved: corr.canonical,
          confidence: 0.98,
          reason: "user_confirmed_alias",
        },
      });
    }
    await this.executeInterpretedUtterance(`Open ${corr.canonical}`, myGen, 0.98);
  }

  /**
   * Public entrypoint for direct transcript execution (used by tests & wake-word triggers).
   */
  public async handleTranscript(rawText: string, confidence?: number): Promise<void> {
    const asrConf =
      typeof confidence === "number" && Number.isFinite(confidence) && confidence > 0
        ? Math.max(0.05, Math.min(1.0, confidence))
        : 0.9;
    const stripped = stripRepeatedWakePhrases(rawText, this.settings.wakePhrase || "hey friday");
    if (stripped.hadWake && !stripped.remainder) {
      // User only called "Hey Friday" / "Friday" and paused — acknowledge subtly and stay listening!
      this.emit({
        state: "listening",
        voiceSessionActive: true,
        wakeAckText: pickSubtleWakeAck(),
        partialTranscript: "",
        finalTranscript: "",
        errorText: null,
      });
      this.armListenWatchdog();
      return;
    }
    const cleanInput = stripped.remainder || rawText;
    const resolved = this.applyContextualPhoneticResolution(cleanInput, asrConf);
    const interpreted = interpretTranscript(
      resolved.normalizedTranscript || cleanInput,
      asrConf,
      this.settings.voiceCustomVocab || "",
    );
    if (!interpreted.interpretedTranscript) return;
    this.emit({
      rawTranscript: rawText.trim(),
      finalTranscript: interpreted.interpretedTranscript,
      partialTranscript: interpreted.interpretedTranscript,
      errorText: null,
      micLevel: 0,
      correctionFeedback: resolved.correctionFeedback,
      resolutionDetail: resolved,
    });
    if (resolved.explicitCorrection) {
      await this.handleConfirmedCorrection(resolved.explicitCorrection, this.generation);
      return;
    }
    if (
      (resolved.actionTier === "clarify" || resolved.actionTier === "ambiguous") &&
      resolved.clarificationPrompt
    ) {
      this.emit({
        state: "clarifying",
        responseText: resolved.clarificationPrompt,
        clarificationReason: resolved.clarificationPrompt,
        pendingOptions: resolved.clarificationOptions,
      });
      if (this.settings.voiceAutoSpeak !== false) {
        this.enqueueSpeak(resolved.clarificationPrompt, this.generation, undefined, "interactive", "short_ack");
      }
      return;
    }
    await this.executeInterpretedUtterance(interpreted.interpretedTranscript, this.generation, asrConf);
  }

  private async executeSingleLocalAction(
    routed: ReturnType<typeof classifyIntent>,
  ): Promise<{ ok: boolean; reply: string; candidates?: Array<{ id: string; displayName: string }> }> {
    if (routed.provider !== "native_local") {
      return { ok: false, reply: "Requested capability is not available locally." };
    }
    if (routed.capabilityId === "local.launch_app") {
      const res = await desktopBridge.localLaunchApp(routed.query, routed.folderArg);
      const cands =
        res.status === "ambiguous" && Array.isArray(res.candidates)
          ? res.candidates.map((c) => ({ id: c.id, displayName: c.displayName }))
          : undefined;
      if (res.ok !== false) {
        void this.conversationClient.syncAppContext(routed.query, {
          bridgeConfigured: Boolean(this.settings.aoiBaseUrl),
          action: "launched",
          verified: true,
          registeredProtocols: this.registeredProtocols,
        });
      }
      return {
        ok: res.ok !== false,
        reply:
          res.ok === false
            ? res.message || `I couldn't open ${routed.query}. Want me to try again?`
            : `${routed.query} is open.`,
        candidates: cands,
      };
    }
    if (routed.capabilityId === "local.close_app") {
      const res = await desktopBridge.localCloseApp(routed.query);
      return { ok: res.ok !== false, reply: res.message || (res.ok === false ? `Could not close ${routed.query}.` : `Closed ${routed.query}.`) };
    }
    if (routed.capabilityId === "local.open_url") {
      const res = await desktopBridge.localOpenUrl(routed.url);
      return { ok: res.ok !== false, reply: res.message || `Opened ${routed.url}.` };
    }
    if (routed.capabilityId === "local.open_folder") {
      const res = await desktopBridge.localOpenFolder(routed.folder);
      return { ok: res.ok !== false, reply: res.message || `Opened folder ${routed.folder}.` };
    }
    if (routed.capabilityId === "local.media_control") {
      await desktopBridge.sendMediaCommand(routed.mediaAction);
      return {
        ok: true,
        reply:
          routed.mediaAction === "next"
            ? "Skipped to next track."
            : routed.mediaAction === "previous"
              ? "Back to previous track."
              : "Toggled playback.",
      };
    }
    if (routed.capabilityId === "local.set_volume") {
      await desktopBridge.setSystemVolume(routed.level);
      return { ok: true, reply: `Volume set to ${routed.level}%.` };
    }
    if (routed.capabilityId === "local.adjust_volume") {
      const [curVol] = await desktopBridge.getSystemVolume();
      const next = Math.max(0, Math.min(100, Math.round(curVol + routed.delta)));
      await desktopBridge.setSystemVolume(next);
      return {
        ok: true,
        reply: `${routed.delta > 0 ? "Volume increased" : "Volume decreased"} to ${next}%.`,
      };
    }
    if (routed.capabilityId === "local.set_mute") {
      await desktopBridge.setSystemMute(routed.muted);
      return { ok: true, reply: routed.muted ? "System audio muted." : "System audio unmuted." };
    }
    if (routed.capabilityId === "local.lock_pc") {
      await desktopBridge.localLockPc();
      return { ok: true, reply: "Locking your computer." };
    }
    if (routed.capabilityId === "local.take_screenshot") {
      const saved = await desktopBridge.localTakeScreenshot();
      return {
        ok: Boolean(saved),
        reply: saved ? `Screenshot saved to ${saved.split("\\").pop()}.` : "Screenshot failed.",
      };
    }
    if (routed.capabilityId === "local.device_metrics") {
      const m = await desktopBridge.getLocalDeviceMetrics();
      return {
        ok: true,
        reply: `CPU ${m.cpuPercent.toFixed(0)}%, RAM ${m.ramUsedGb.toFixed(1)}/${m.ramTotalGb.toFixed(0)} GB.`,
      };
    }
    return { ok: false, reply: "Unsupported local capability." };
  }

  private async executeInterpretedUtterance(
    text: string,
    myGen: number,
    confidence: number | null = null,
  ): Promise<void> {
    if (!text) return;
    const t0 = performance.now();
    this.turnAbort = new AbortController();
    this.emit({ state: "understanding", voiceSessionActive: true, errorText: null, clarificationReason: null });

    // Ensure one canonical conversationId across Coordinator, Chat, Personal OS, and TTS
    const canonicalConvId = await this.ensureCanonicalConversationId();

    // ── Instant local Chrome/Google search fast-path (<0.3s, skips slow planning stall) ─
    const activeCtx = this.conversationClient.getAppContext() ?? this.snapshot.appContext;
    const activeAppLabel = !activeCtx?.expired
      ? activeCtx?.last_launched_app || activeCtx?.task_bound_app || ""
      : "";
    const fastChromeQuery = !this.pendingConfirmationToken
      ? extractFastChromeSearchQuery(text, activeAppLabel)
      : null;
    if (fastChromeQuery) {
      this.lastTurnWasConversational = false;
      this.turnClock?.mark("firstValidatedAction");
      const searchUrl = `https://www.google.com/search?q=${encodeURIComponent(fastChromeQuery)}`;
      const res = await desktopBridge.localOpenUrl(searchUrl);
      if (myGen !== this.generation) return;
      if (res.ok !== false) {
        void this.conversationClient.syncAppContext("Google Chrome", {
          bridgeConfigured: Boolean(this.settings.aoiBaseUrl),
          action: "launched",
          verified: true,
          registeredProtocols: this.registeredProtocols,
        });
        const reply =
          CHROME_SEARCH_REPLIES[lastChromeSearchIdx++ % CHROME_SEARCH_REPLIES.length](fastChromeQuery);
        this.turnClock?.mark("intentDecision");
        this.turnClock?.mark("firstVisibleResponse");
        this.emit({
          state: "completed",
          voiceSessionActive: true,
          responseText: reply,
          errorText: null,
          action: {
            intent: "local.open_url",
            actionLabel: `Search "${fastChromeQuery}" in Chrome`,
            capability: "local.open_url",
            verified: true,
          },
          lastLatencyMs: Math.round(performance.now() - t0),
        });
        if (this.settings.voiceAutoSpeak !== false) {
          this.pendingClockRoute = "deterministic_pos";
          this.enqueueSpeak(reply, myGen);
        } else {
          this.finalizeTurnClock("deterministic_pos");
          this.scheduleReturnToIdle(2600, myGen);
        }
        return;
      }
    }

    // ── Friday 3.0 Coordinated Multi-Step Planning, App-Context Continuity & Live Follow-ups ─
    if (!this.pendingConfirmationToken && this.conversationClient.shouldHandle(text)) {
      this.conversationClient.setConversationId(canonicalConvId);
      let foregroundApp: string | null = null;
      let runningApps: string[] = [];
      try {
        const snap = await desktopBridge.getActivityLiveStatus();
        if (snap?.currentDisplayName) foregroundApp = snap.currentDisplayName;
        const ws = await desktopBridge.getWorkspaceSnapshot();
        if (!foregroundApp && ws?.focusedWindow?.displayName) {
          foregroundApp = ws.focusedWindow.displayName;
        }
        const runningSet = new Set<string>();
        if (ws?.focusedWindow?.displayName) runningSet.add(ws.focusedWindow.displayName);
        for (const w of ws?.visibleOtherMonitors ?? []) {
          if (w.displayName) runningSet.add(w.displayName);
        }
        for (const d of ws?.appDurations ?? []) {
          if (d.isRunning && d.displayName) runningSet.add(d.displayName);
        }
        runningApps = Array.from(runningSet);
      } catch {
        // Non-fatal
      }
      if (myGen !== this.generation) return;
      const coordRes = await this.conversationClient.submitUtterance(text, {
        bridgeConfigured: Boolean(this.settings.aoiBaseUrl),
        asrConfidence: confidence ?? 0.92,
        installedApps: this.cachedAppNames,
        foregroundApp,
        runningApps,
        registeredProtocols: this.registeredProtocols,
      });
      if (coordRes && myGen === this.generation) {
        this.lastTurnWasConversational = true;
        if (this.turnClock) {
          this.turnClock.mark("intentDecision");
          this.turnClock.mark("firstVisibleResponse");
        }
        this.emit({ lastLatencyMs: Math.round(performance.now() - t0) });
        return;
      }
    }

    const decision = evaluateVoiceDecision({
      text,
      voiceMode: this.voiceMode,
      isPartial: false,
      confidence,
      hasPendingConfirmation: Boolean(this.pendingConfirmationToken),
      hasPendingClarification: this.pendingPosClarification,
      lastActionText: this.lastActionText,
    });
    this.turnClock?.mark("intentDecision");

    if (!decision.allowExecution) {
      if (decision.route === "clarify") {
        this.emit({
          state: "clarifying",
          clarificationReason: "Confidence too low for automatic action — please confirm.",
          action: {
            intent: decision.intent,
            actionLabel: decision.localRoute ? formatActionLabel(decision.localRoute) : "Clarify command",
            capability: decision.intent,
            verified: false,
          },
        });
        return;
      }
      const reply =
        decision.localRoute?.capabilityId === "security.blocked_high_risk"
          ? decision.localRoute.reason
          : "Got it, no changes were made.";
      if (this.turnClock) {
        this.turnClock.mark("firstVisibleResponse");
        this.finalizeTurnClock("deterministic_pos");
      }
      this.emit({
        state: decision.localRoute?.capabilityId === "security.blocked_high_risk" ? "error" : "completed",
        responseText: decision.localRoute?.capabilityId === "security.blocked_high_risk" ? "" : reply,
        errorText: decision.localRoute?.capabilityId === "security.blocked_high_risk" ? reply : null,
        action: {
          intent: decision.intent,
          actionLabel:
            decision.localRoute?.capabilityId === "security.blocked_high_risk"
              ? "Blocked high-risk action"
              : "No changes made",
          capability: decision.intent,
          verified: decision.localRoute?.capabilityId !== "security.blocked_high_risk",
        },
        lastLatencyMs: Math.round(performance.now() - t0),
      });
      if (this.settings.voiceAutoSpeak !== false && reply) this.enqueueSpeak(reply, myGen);
      else this.scheduleReturnToIdle(1800, myGen);
      return;
    }

    // ── Cross-Capability Multi-Step Orchestration (Local + Personal OS) ────
    if (decision.route === "cross_capability_multi" && decision.crossSteps?.length) {
      const steps: ActionStepFeedback[] = decision.crossSteps.map((s) => ({
        label:
          s.decision.route === "native_local" && s.decision.localRoute
            ? formatActionLabel(s.decision.localRoute)
            : `Personal OS: ${s.text.slice(0, 28)}`,
        status: "pending",
      }));
      this.lastTurnWasConversational = false;
      this.turnClock?.mark("firstValidatedAction");
      this.emit({
        state: "executing",
        action: {
          intent: "cross_capability.multi_step",
          actionLabel: `Running ${steps.length} orchestrated steps`,
          capability: "cross_capability.multi_step",
          verified: false,
          steps: [...steps],
        },
      });
      const replies: string[] = [];
      let completedCount = 0;
      let failedIdx = -1;
      let pausedForConfirmation = false;

      for (let i = 0; i < decision.crossSteps.length; i += 1) {
        if (myGen !== this.generation) return;
        const item = decision.crossSteps[i];
        steps[i] = { ...steps[i], status: "running" };
        this.emit({
          state: "executing",
          action: {
            intent: "cross_capability.multi_step",
            actionLabel: steps[i].label,
            capability: item.decision.intent,
            verified: false,
            steps: [...steps],
          },
        });
        this.turnClock?.mark("firstExecutedAction");
        try {
          if (item.decision.route === "native_local" && item.decision.localRoute) {
            const res = await this.executeSingleLocalAction(item.decision.localRoute);
            if (myGen !== this.generation) return;
            if (res.ok) {
              steps[i] = { ...steps[i], status: "done", detail: res.reply };
              replies.push(res.reply);
              completedCount += 1;
            } else {
              steps[i] = { ...steps[i], status: "failed", detail: res.reply };
              replies.push(res.reply);
              failedIdx = i;
              break;
            }
          } else if (item.decision.route === "deterministic_pos") {
            const nlRes = await desktopBridge.aoiPost<{
              ok?: boolean;
              handled?: boolean;
              requires_confirmation?: boolean;
              confirmation_token?: string;
              summary?: string;
              error?: string;
              message?: string;
            }>("/api/os/nl", {
              text: item.text,
              thread_id: this.activeThreadId || "desktop-voice",
              client_surface: "desktop_voice",
            });
            if (myGen !== this.generation) return;
            if (nlRes?.requires_confirmation && nlRes.confirmation_token) {
              this.pendingConfirmationToken = nlRes.confirmation_token;
              steps[i] = { ...steps[i], status: "pending", detail: "Approval required" };
              pausedForConfirmation = true;
              const confirmPrompt = nlRes.summary || "Confirm this Personal OS action?";
              this.emit({
                state: "awaiting_confirmation",
                responseText: `${completedCount > 0 ? `Completed ${completedCount} step(s). ` : ""}${confirmPrompt}`,
                action: {
                  intent: "cross_capability.multi_step",
                  actionLabel: "Approval required for next step",
                  capability: "personal_os.nl",
                  verified: false,
                  pendingConfirmation: true,
                  steps: [...steps],
                },
                lastLatencyMs: Math.round(performance.now() - t0),
              });
              break;
            }
            const ok = nlRes?.ok !== false && nlRes?.handled !== false;
            const rep = ok
              ? nlRes?.summary || "Personal OS updated."
              : nlRes?.message || nlRes?.error || "Personal OS step failed.";
            if (ok) {
              steps[i] = { ...steps[i], status: "done", detail: rep };
              replies.push(rep);
              completedCount += 1;
              window.dispatchEvent(new CustomEvent("friday-tasks-updated"));
            } else {
              steps[i] = { ...steps[i], status: "failed", detail: rep };
              replies.push(rep);
              failedIdx = i;
              break;
            }
          }
        } catch (err) {
          steps[i] = { ...steps[i], status: "failed", detail: String(err) };
          replies.push(String(err));
          failedIdx = i;
          break;
        }
      }

      if (pausedForConfirmation) return;
      if (failedIdx >= 0) {
        for (let j = failedIdx + 1; j < steps.length; j += 1) {
          steps[j] = { ...steps[j], status: "skipped" };
        }
      }
      const allOk = failedIdx < 0;
      const elapsed = Math.round(performance.now() - t0);
      const summary = allOk
        ? replies.join(" ")
        : `Completed ${completedCount}/${steps.length} steps. Stopped at: ${steps[failedIdx].label} (${steps[failedIdx].detail || "failed"}).`;
      if (this.turnClock) {
        this.turnClock.mark("persistenceConfirm");
        this.turnClock.mark("firstVisibleResponse");
      }
      this.emit({
        state: allOk ? "completed" : "error",
        responseText: allOk ? summary : "",
        errorText: allOk ? null : summary,
        action: {
          intent: "cross_capability.multi_step",
          actionLabel: allOk ? `Completed ${steps.length} steps` : `Partial (${completedCount}/${steps.length} done)`,
          capability: "cross_capability.multi_step",
          verified: allOk,
          steps: [...steps],
        },
        lastLatencyMs: elapsed,
      });
      if (allOk) soundManager.playEvent("todo.complete", this.settings);
      if (this.settings.voiceAutoSpeak !== false && summary) {
        this.pendingClockRoute = allOk ? "deterministic_pos" : "error";
        this.enqueueSpeak(summary, myGen);
      } else {
        this.finalizeTurnClock(allOk ? "deterministic_pos" : "error");
        this.scheduleReturnToIdle(2400, myGen);
      }
      return;
    }

    // ── Browser Multi-Tab Workflow (Verified Ordered Opening) ──────────────
    if (
      decision.route === "native_local" &&
      decision.localRoute?.provider === "native_local" &&
      decision.localRoute.capabilityId === "local.open_browser_tabs"
    ) {
      const flow = decision.localRoute;
      const steps: ActionStepFeedback[] = [
        ...(flow.browser ? [{ label: `Launch ${flow.browser}`, status: "pending" as const }] : []),
        ...flow.tabs.map((tab) => ({ label: tab.label, status: "pending" as const })),
      ];
      this.lastTurnWasConversational = false;
      this.turnClock?.mark("firstValidatedAction");
      this.emit({
        state: "executing",
        action: {
          intent: "local.open_browser_tabs",
          actionLabel: formatActionLabel(flow),
          capability: "local.open_browser_tabs",
          verified: false,
          steps: [...steps],
        },
      });
      let stepIdx = 0;
      let openedCount = 0;
      let failedDetail: string | null = null;

      if (flow.browser) {
        steps[stepIdx] = { ...steps[stepIdx], status: "running" };
        this.emit({
          state: "executing",
          action: {
            intent: "local.open_browser_tabs",
            actionLabel: `Launching ${flow.browser}`,
            capability: "local.launch_app",
            verified: false,
            steps: [...steps],
          },
        });
        this.turnClock?.mark("firstExecutedAction");
        try {
          const bRes = await desktopBridge.localLaunchApp(flow.browser);
          if (myGen !== this.generation) return;
          if (bRes.ok === false) {
            steps[stepIdx] = { ...steps[stepIdx], status: "failed", detail: bRes.message };
            failedDetail = bRes.message || `Could not launch ${flow.browser}.`;
          } else {
            steps[stepIdx] = { ...steps[stepIdx], status: "done" };
          }
        } catch (err) {
          steps[stepIdx] = { ...steps[stepIdx], status: "failed", detail: String(err) };
          failedDetail = String(err);
        }
        stepIdx += 1;
      }

      if (!failedDetail) {
        for (const tab of flow.tabs) {
          if (myGen !== this.generation) return;
          steps[stepIdx] = { ...steps[stepIdx], status: "running" };
          this.emit({
            state: "executing",
            action: {
              intent: "local.open_browser_tabs",
              actionLabel: `Opening ${tab.label}`,
              capability: "local.open_url",
              verified: false,
              steps: [...steps],
            },
          });
          this.turnClock?.mark("firstExecutedAction");
          try {
            const tRes = await desktopBridge.localOpenUrl(tab.url);
            if (myGen !== this.generation) return;
            if (tRes.ok === false) {
              steps[stepIdx] = { ...steps[stepIdx], status: "failed", detail: tRes.message };
              failedDetail = `Failed opening ${tab.label}: ${tRes.message}`;
              break;
            }
            steps[stepIdx] = { ...steps[stepIdx], status: "done" };
            openedCount += 1;
          } catch (err) {
            steps[stepIdx] = { ...steps[stepIdx], status: "failed", detail: String(err) };
            failedDetail = `Failed opening ${tab.label}: ${String(err)}`;
            break;
          }
          stepIdx += 1;
        }
      }

      if (failedDetail) {
        for (let j = stepIdx; j < steps.length; j += 1) {
          if (steps[j].status === "pending") steps[j] = { ...steps[j], status: "skipped" };
        }
      }

      const allOk = !failedDetail && openedCount === flow.tabs.length;
      const elapsed = Math.round(performance.now() - t0);
      const labels = flow.tabs.map((t) => t.label).join(", ");
      const summary = allOk
        ? `Opened ${openedCount} tabs${flow.browser ? ` in ${flow.browser}` : ""}: ${labels}.`
        : `Opened ${openedCount}/${flow.tabs.length} tabs. ${failedDetail}`;
      if (this.turnClock) {
        this.turnClock.mark("persistenceConfirm");
        this.turnClock.mark("firstVisibleResponse");
      }
      this.emit({
        state: allOk ? "completed" : "error",
        responseText: allOk ? summary : "",
        errorText: allOk ? null : summary,
        action: {
          intent: "local.open_browser_tabs",
          actionLabel: allOk
            ? `Opened ${openedCount} tabs`
            : `Partial (${openedCount}/${flow.tabs.length} tabs)`,
          capability: "local.open_browser_tabs",
          verified: allOk,
          steps: [...steps],
        },
        lastLatencyMs: elapsed,
      });
      if (allOk) soundManager.playEvent("todo.complete", this.settings);
      if (this.settings.voiceAutoSpeak !== false && summary) {
        this.pendingClockRoute = allOk ? "native_local" : "error";
        this.enqueueSpeak(summary, myGen);
      } else {
        this.finalizeTurnClock(allOk ? "native_local" : "error");
        this.scheduleReturnToIdle(2400, myGen);
      }
      return;
    }

    // ── Spotify Play / Queue Workflow (Honest Native Launch + API/Node Guard) ─
    if (
      decision.route === "native_local" &&
      decision.localRoute?.provider === "native_local" &&
      decision.localRoute.capabilityId === "local.spotify_workflow"
    ) {
      const flow = decision.localRoute;
      const steps: ActionStepFeedback[] = [
        { label: "Launch Spotify", status: "running" },
        ...(flow.playQuery ? [{ label: `Play: ${flow.playQuery}`, status: "pending" as const }] : []),
        ...(flow.queueQuery ? [{ label: `Queue: ${flow.queueQuery}`, status: "pending" as const }] : []),
      ];
      this.lastTurnWasConversational = false;
      this.turnClock?.mark("firstValidatedAction");
      this.turnClock?.mark("firstExecutedAction");
      this.emit({
        state: "executing",
        action: {
          intent: "local.spotify_workflow",
          actionLabel: "Launching Spotify",
          capability: "local.spotify_workflow",
          verified: false,
          steps: [...steps],
        },
      });
      const launchRes = await desktopBridge.localLaunchApp("Spotify").catch((err) => ({
        ok: false,
        message: String(err),
      }));
      if (myGen !== this.generation) return;
      if (launchRes.ok === false) {
        steps[0] = { ...steps[0], status: "failed", detail: launchRes.message };
        for (let j = 1; j < steps.length; j += 1) steps[j] = { ...steps[j], status: "skipped" };
        this.finalizeTurnClock("error");
        this.emit({
          state: "error",
          errorText: `Could not launch Spotify: ${launchRes.message}`,
          action: {
            intent: "local.spotify_workflow",
            actionLabel: "Spotify launch failed",
            capability: "local.spotify_workflow",
            verified: false,
            steps: [...steps],
          },
          lastLatencyMs: Math.round(performance.now() - t0),
        });
        return;
      }

      steps[0] = { ...steps[0], status: "done" };
      // Route playback directly into the Spotify desktop app via native `spotify:` URI protocol!
      // NEVER silently substitute a browser when Spotify was requested.
      const playQuery = flow.playQuery || flow.queueQuery || "";
      let openedInSpotify = false;
      let playErr = "";
      if (playQuery) {
        steps[1] = { ...steps[1], status: "running" };
        const uri = `spotify:search:${encodeURIComponent(playQuery)}`;
        const uriRes = await desktopBridge.localOpenAppUri(uri).catch((err) => ({
          ok: false,
          status: "failed",
          message: String(err),
        }));
        if (myGen !== this.generation) return;
        openedInSpotify = uriRes.ok !== false;
        if (openedInSpotify) {
          steps[1] = { ...steps[1], status: "done", detail: "Opened search in Spotify" };
        } else {
          playErr = uriRes.message || "Spotify didn't respond.";
          const isUnavailable = uriRes.status === "unavailable" || uriRes.status === "not_registered";
          steps[1] = { ...steps[1], status: isUnavailable ? "skipped" : "failed", detail: playErr };
        }
      }
      if (flow.queueQuery && steps.length > 2) {
        steps[2] = { ...steps[2], status: "skipped", detail: "Adding to the queue isn't supported automatically yet" };
      }
      void this.conversationClient.syncAppContext("Spotify", {
        bridgeConfigured: Boolean(this.settings.aoiBaseUrl),
        action: "launched",
        verified: true,
        registeredProtocols: this.registeredProtocols,
      });
      const verifiedAll = false; // Opening spotify:search: URI never verifies active playback
      const naturalMsg = openedInSpotify
        ? flow.queueQuery
          ? `Opened ${playQuery} in Spotify. I can't add ${flow.queueQuery} to the queue automatically yet.`
          : `Opened ${playQuery} in Spotify.`
        : playErr
          ? `Spotify is open, but I couldn't pull up ${playQuery}. Want me to try YouTube instead?`
          : "Spotify is open.";
      if (this.turnClock) {
        this.turnClock.mark("persistenceConfirm");
        this.turnClock.mark("firstVisibleResponse");
      }
      this.emit({
        state: "completed",
        responseText: naturalMsg,
        action: {
          intent: "local.spotify_workflow",
          actionLabel: openedInSpotify ? `Spotify · ${playQuery}` : "Spotify open",
          capability: "local.spotify_workflow",
          verified: verifiedAll,
          steps: [...steps],
        },
        lastLatencyMs: Math.round(performance.now() - t0),
      });
      if (this.settings.voiceAutoSpeak !== false) {
        this.pendingClockRoute = "native_local";
        this.enqueueSpeak(naturalMsg, myGen);
      } else {
        this.finalizeTurnClock("native_local");
        this.scheduleReturnToIdle(2800, myGen);
      }
      return;
    }

    // ── Multi-Step Local Fast Path (Ordered, Stop-on-Failure, Verified) ─────
    if (decision.route === "native_local_multi" && decision.compoundLocalSteps?.length) {
      const steps: ActionStepFeedback[] = decision.compoundLocalSteps.map((s) => ({
        label: formatActionLabel(s),
        status: "pending",
      }));
      this.lastTurnWasConversational = false;
      this.turnClock?.mark("firstValidatedAction");
      this.emit({
        state: "executing",
        action: {
          intent: "local.multi_step",
          actionLabel: `Running ${steps.length} local steps`,
          capability: "local.multi_step",
          verified: false,
          steps: [...steps],
        },
      });
      const replies: string[] = [];
      let completedCount = 0;
      let failedIdx = -1;
      for (let i = 0; i < decision.compoundLocalSteps.length; i += 1) {
        if (myGen !== this.generation) return;
        steps[i] = { ...steps[i], status: "running" };
        this.emit({
          state: "executing",
          action: {
            intent: "local.multi_step",
            actionLabel: steps[i].label,
            capability: decision.compoundLocalSteps[i].capabilityId,
            verified: false,
            steps: [...steps],
          },
        });
        this.turnClock?.mark("firstExecutedAction");
        try {
          const res = await this.executeSingleLocalAction(decision.compoundLocalSteps[i]);
          if (myGen !== this.generation) return;
          if (res.ok) {
            steps[i] = { ...steps[i], status: "done", detail: res.reply };
            replies.push(res.reply);
            completedCount += 1;
          } else {
            steps[i] = { ...steps[i], status: "failed", detail: res.reply };
            replies.push(res.reply);
            failedIdx = i;
            break;
          }
        } catch (err) {
          steps[i] = { ...steps[i], status: "failed", detail: String(err) };
          replies.push(String(err));
          failedIdx = i;
          break;
        }
      }
      if (failedIdx >= 0) {
        for (let j = failedIdx + 1; j < steps.length; j += 1) {
          steps[j] = { ...steps[j], status: "skipped" };
        }
      }
      const allOk = failedIdx < 0;
      if (allOk) this.lastActionText = text;
      const elapsed = Math.round(performance.now() - t0);
      const summary = allOk
        ? replies.join(" ")
        : `Completed ${completedCount}/${steps.length} steps. Stopped at: ${steps[failedIdx].label} (${steps[failedIdx].detail || "failed"}).`;
      if (this.turnClock) {
        this.turnClock.mark("persistenceConfirm");
        this.turnClock.mark("firstVisibleResponse");
      }
      this.emit({
        state: allOk ? "completed" : "error",
        responseText: allOk ? summary : "",
        errorText: allOk ? null : summary,
        action: {
          intent: "local.multi_step",
          actionLabel: allOk ? `Completed ${steps.length} actions` : `Partial (${completedCount}/${steps.length} done)`,
          capability: "local.multi_step",
          verified: allOk,
          steps: [...steps],
        },
        lastLatencyMs: elapsed,
      });
      if (allOk) soundManager.playEvent("todo.complete", this.settings);
      if (this.settings.voiceAutoSpeak !== false && summary) {
        this.pendingClockRoute = allOk ? "native_local" : "error";
        this.enqueueSpeak(summary, myGen);
      } else {
        this.finalizeTurnClock(allOk ? "native_local" : "error");
        this.scheduleReturnToIdle(2400, myGen);
      }
      return;
    }

    // ── Local Fast Path (Zero LLM / Zero OpenClaw — Verified!) ─────────────
    if (decision.route === "native_local" && decision.localRoute && decision.localRoute.provider === "native_local") {
      const routed = decision.localRoute;
      const actionLabel = formatActionLabel(routed);
      this.lastTurnWasConversational = false;
      this.turnClock?.mark("firstValidatedAction");
      this.emit({
        state: "executing",
        clarificationReason: null,
        action: {
          intent: routed.capabilityId,
          actionLabel,
          capability: routed.capabilityId,
          verified: false,
        },
      });
      try {
        this.turnClock?.mark("firstExecutedAction");
        const { ok, reply, candidates } = await this.executeSingleLocalAction(routed);
        const elapsed = Math.round(performance.now() - t0);
        if (myGen !== this.generation) return;
        if (ok) this.lastActionText = text;
        if (this.turnClock) {
          this.turnClock.mark("persistenceConfirm");
          this.turnClock.mark("firstVisibleResponse");
        }
        this.emit({
          state: ok ? "completed" : "error",
          responseText: ok ? reply : "",
          errorText: ok ? null : reply,
          action: {
            intent: routed.capabilityId,
            actionLabel,
            capability: routed.capabilityId,
            verified: ok,
            candidates,
          },
          lastLatencyMs: elapsed,
        });
        if (ok) soundManager.playEvent("todo.complete", this.settings);
        if (this.settings.voiceAutoSpeak !== false && reply) {
          this.pendingClockRoute = ok ? "native_local" : "error";
          this.enqueueSpeak(reply, myGen);
        } else {
          this.finalizeTurnClock(ok ? "native_local" : "error");
          this.scheduleReturnToIdle(2000, myGen);
        }
      } catch (err) {
        if (myGen !== this.generation) return;
        this.finalizeTurnClock("error");
        this.emit({
          state: "error",
          errorText: String(err),
          action: {
            intent: routed.capabilityId,
            actionLabel,
            capability: routed.capabilityId,
            verified: false,
          },
        });
      }
      return;
    }

    // ── Pending Confirmation Follow-up (Bound Single-Use Token) ───────────────
    if (decision.route === "cancel_pending" && this.pendingConfirmationToken) {
      this.pendingConfirmationToken = null;
      const reply = "Cancelled.";
      if (this.turnClock) {
        this.turnClock.mark("firstVisibleResponse");
        this.finalizeTurnClock("cancelled");
      }
      this.emit({
        state: "cancelled",
        responseText: reply,
        action: {
          intent: "cancel_confirmation",
          actionLabel: "Action cancelled",
          capability: "personal_os.confirm",
          verified: true,
          pendingConfirmation: false,
        },
      });
      if (this.settings.voiceAutoSpeak !== false) this.enqueueSpeak(reply, myGen);
      else this.scheduleReturnToIdle(2000, myGen);
      return;
    }
    if (decision.route === "confirm_pending" && this.pendingConfirmationToken) {
      const tok = this.pendingConfirmationToken;
      this.pendingConfirmationToken = null;
      this.emit({
        state: "executing",
        action: {
          intent: "confirm_token",
          actionLabel: "Executing confirmed action",
          capability: "personal_os.confirm",
          verified: false,
          pendingConfirmation: false,
        },
      });
      try {
        this.turnClock?.mark("firstValidatedAction");
        this.turnClock?.mark("firstExecutedAction");
        const cRes = await desktopBridge.aoiPost<{
          ok?: boolean;
          handled?: boolean;
          summary?: string;
          message?: string;
          error?: string;
        }>("/api/os/nl", {
          text,
          thread_id: this.activeThreadId || "desktop-voice",
          client_surface: "desktop_voice",
          confirmation_token: tok,
        });
        if (myGen === this.generation) {
          const ok = cRes?.ok !== false;
          const reply = ok
            ? cRes?.summary || "Confirmed."
            : cRes?.message || cRes?.error || "Confirmation failed or expired.";
          if (this.turnClock) {
            this.turnClock.mark("persistenceConfirm");
            this.turnClock.mark("firstVisibleResponse");
          }
          this.emit({
            state: ok ? "completed" : "error",
            responseText: ok ? reply : "",
            errorText: ok ? null : reply,
            action: {
              intent: "confirm_token",
              actionLabel: ok ? "Confirmed action completed" : "Confirmation failed",
              capability: "personal_os.confirm",
              verified: ok,
              pendingConfirmation: false,
            },
          });
          if (ok) {
            window.dispatchEvent(new CustomEvent("friday-tasks-updated"));
            soundManager.playEvent("todo.complete", this.settings);
          }
          if (this.settings.voiceAutoSpeak !== false && reply) {
            this.pendingClockRoute = ok ? "deterministic_pos" : "error";
            this.enqueueSpeak(reply, myGen);
          } else {
            this.finalizeTurnClock(ok ? "deterministic_pos" : "error");
            this.scheduleReturnToIdle(2200, myGen);
          }
          return;
        }
      } catch {
        // Fall through if offline
      }
    }

    // ── Fast Canonical Personal OS & Task NL Path (Zero LLM!) ───────────────
    if (decision.route === "deterministic_pos") {
      this.emit({
        state: "executing",
        action: {
          intent: decision.intent,
          actionLabel:
            decision.intent === "personal_os_read"
              ? "Checking Personal OS"
              : decision.intent === "personal_os_risky_mutation"
                ? "Preparing Personal OS change"
                : "Updating Personal OS",
          capability: "personal_os.nl",
          verified: false,
        },
      });
      try {
        const nlRes = await desktopBridge.aoiPost<{
          ok?: boolean;
          handled?: boolean;
          needs_clarification?: boolean;
          requires_confirmation?: boolean;
          confirmation_token?: string;
          clarification_question?: string;
          summary?: string;
          error?: string;
          message?: string;
        }>("/api/os/nl", {
          text,
          thread_id: this.activeThreadId || "desktop-voice",
          client_surface: "desktop_voice",
        });
        if (nlRes?.handled && myGen === this.generation) {
          const ok = nlRes.ok !== false;
          const awaitingConfirm = Boolean(ok && nlRes.requires_confirmation && nlRes.confirmation_token);
          const needsClarify = Boolean(ok && nlRes.needs_clarification);
          this.pendingPosClarification = needsClarify;
          if (awaitingConfirm && nlRes.confirmation_token) {
            this.pendingConfirmationToken = nlRes.confirmation_token;
          } else {
            this.pendingConfirmationToken = null;
          }
          const reply = !ok
            ? nlRes.message || nlRes.error || "Could not process that request."
            : needsClarify
              ? nlRes.clarification_question || "Could you clarify the schedule?"
              : nlRes.summary || "Done.";
          const elapsed = Math.round(performance.now() - t0);
          this.lastTurnWasConversational = Boolean(needsClarify || awaitingConfirm);
          if (this.turnClock) {
            this.turnClock.mark("firstValidatedAction");
            this.turnClock.mark("firstExecutedAction");
            this.turnClock.mark("persistenceConfirm");
            this.turnClock.mark("firstVisibleResponse");
          }
          const nextState: VoiceState = !ok
            ? "error"
            : awaitingConfirm
              ? "awaiting_confirmation"
              : needsClarify
                ? "clarifying"
                : "completed";
          this.emit({
            state: nextState,
            responseText: ok ? reply : "",
            errorText: ok ? null : reply,
            clarificationReason: needsClarify ? reply : null,
            action: {
              intent: decision.intent,
              actionLabel: awaitingConfirm
                ? "Approval required"
                : needsClarify
                  ? "Needs clarification"
                  : ok
                    ? "Personal OS updated"
                    : "Personal OS failed",
              capability: "personal_os.nl",
              verified: ok && !awaitingConfirm && !needsClarify,
              pendingConfirmation: awaitingConfirm,
            },
            lastLatencyMs: elapsed,
          });
          if (ok && !needsClarify && !awaitingConfirm) {
            window.dispatchEvent(new CustomEvent("friday-tasks-updated"));
            soundManager.playEvent("todo.complete", this.settings);
          }
          if (this.settings.voiceAutoSpeak !== false && reply) {
            this.pendingClockRoute = ok ? "deterministic_pos" : "error";
            this.enqueueSpeak(reply, myGen);
          } else if (!awaitingConfirm && !needsClarify) {
            this.finalizeTurnClock(ok ? "deterministic_pos" : "error");
            this.scheduleReturnToIdle(2200, myGen);
          }
          return;
        }
      } catch {
        // Graceful fallback to AOI Chat if VPS hasn't deployed /api/os/nl yet
      }
    }

    // ── Local Hardware Diagnosis -> Gather Real Telemetry Before AOI Reasoning ─
    let llmContent = text;
    let initialAction: ActionFeedback | null = null;
    if (decision.route === "local_diagnose_then_llm") {
      this.emit({
        state: "executing",
        responseText: "",
        clarificationReason: null,
        action: {
          intent: "local.device_diagnosis",
          actionLabel: "Gathering local PC metrics",
          capability: "local.device_metrics",
          verified: false,
        },
      });
      try {
        const m = await desktopBridge.getLocalDeviceMetrics();
        if (myGen !== this.generation) return;
        const summaryLine = `CPU ${m.cpuPercent.toFixed(0)}%, RAM ${m.ramUsedGb.toFixed(1)}/${m.ramTotalGb.toFixed(0)} GB`;
        llmContent = `${text}\n\n[Live Local Windows Telemetry: ${summaryLine}]`;
        initialAction = {
          intent: "local.device_diagnosis",
          actionLabel: `Diagnosing (${summaryLine})`,
          capability: "local.device_diagnosis",
          verified: true,
        };
      } catch {
        initialAction = {
          intent: "local.device_diagnosis",
          actionLabel: "Diagnosing device issue",
          capability: "local.device_diagnosis",
          verified: false,
        };
      }
    } else if (decision.intent === "aoi.web_search" && decision.localRoute) {
      initialAction = {
        intent: "aoi.web_search",
        actionLabel: formatActionLabel(decision.localRoute),
        capability: "aoi.web_search",
        verified: false,
      };
    }

    // ── AOI Intelligence Path (Canonical Shared Thread + Streaming TTS) ─────
    this.lastTurnWasConversational = true;
    this.emit({
      state: initialAction ? "executing" : "thinking",
      responseText: "",
      clarificationReason: null,
      action: initialAction,
    });
    this.streamChunker.reset();
    const reqId = `voice-${Date.now()}`;
    this.activeReqId = reqId;
    this.activeReqGen = myGen;
    this.streamGuard?.cancel("superseded_by_new_turn");
    this.streamGuard = new ActionStreamGuard(reqId, myGen, this.turnClock ?? undefined);
    if (!this.activeThreadId) {
      try {
        const res = await desktopBridge.aoiGet<{ threads?: Array<{ id: string }> }>("/api/chat/threads?limit=1");
        this.activeThreadId = res?.threads?.[0]?.id || `thr-voice-${Date.now()}`;
      } catch {
        this.activeThreadId = `thr-voice-${Date.now()}`;
      }
    }
    try {
      if (this.daemonActive) {
        void desktopBridge.voiceDaemonCommand("/control/executing", { executing: true });
      }
      await desktopBridge.aoiChatStream(
        reqId,
        [{ role: "user", content: llmContent }],
        this.activeThreadId,
        undefined,
        "desktop_notch",
        true,
      );
      if (myGen === this.generation) {
        this.emit({ lastLatencyMs: Math.round(performance.now() - t0) });
      }
    } catch (err) {
      this.activeReqId = null;
      if (this.daemonActive) {
        void desktopBridge.voiceDaemonCommand("/control/executing", { executing: false });
      }
      if (myGen !== this.generation) return;
      this.finalizeTurnClock("error");
      this.emit({
        state: "error",
        errorText: `AOI unreachable: ${String(err)}`,
        action: initialAction ? { ...initialAction, verified: false } : null,
      });
    }
  }

  private enqueueSpeak(
    sentence: string,
    gen: number,
    responseIdOverride?: string,
    priority: "interactive" | "background" = "interactive",
    mode: "wake_ack" | "short_ack" | "normal" = "normal",
  ): void {
    const clean = normalizeForSpeech(sentence);
    if (!clean || gen !== this.generation) return;
    const clock = this.turnClock;
    clock?.mark("firstSpeakableSentence");
    clock?.mark("ttsRequestStart");
    const responseId =
      responseIdOverride ||
      `${this.activeReqId || `desktop-${gen}`}-s${this.ttsQueue.length + 1}`;
    this.emit({ ttsError: null, canRetryTts: false });
    if (priority === "interactive") {
      // Preempt queued low-priority background narration when an interactive answer arrives
      this.ttsQueue = this.ttsQueue.filter((item) => item.priority !== "background");
    }
    // Sentence-level incremental chunking: queue multi-sentence replies as coherent chunks so
    // interrupting during chunk 1 prevents chunks 2..N from EVER being dispatched to Gemini!
    const parts: string[] = [];
    if (clean.length > 180 && mode === "normal") {
      const split = extractSpeakableSentences(clean, 0, {
        firstChunkMinChars: 35,
        subsequentChunkMinChars: 45,
      });
      for (const s of split.sentences) {
        if (s.trim()) parts.push(s.trim());
      }
      if (split.remainder.trim()) {
        if (parts.length > 0 && split.remainder.trim().length < 28) {
          parts[parts.length - 1] = `${parts[parts.length - 1]} ${split.remainder.trim()}`;
        } else {
          parts.push(split.remainder.trim());
        }
      }
    }
    if (parts.length === 0) {
      parts.push(clean);
    }
    parts.forEach((chunkText, idx) => {
      const chunkRespId = parts.length === 1 ? responseId : `${responseId}-c${idx + 1}`;
      this.ttsQueue.push({ gen, text: chunkText, responseId: chunkRespId, clock, priority, mode });
    });
    if (!this.ttsPlaying) {
      void this.pumpTtsQueue();
    } else if (this.activeTtsPlaybackStartedAt !== null && !this.prefetchedTts && this.ttsQueue.length > 0) {
      // Current sentence is already playing audibly -> immediately prefetch the next 1 sentence
      // so the inter-sentence network gap drops from ~600ms to ~0ms without wasting synthesis on 3..N!
      this.maybePrefetchNext(gen);
    }
  }

  private clearPrefetchedTts(): void {
    if (this.prefetchedTts) {
      const h = this.prefetchedTts;
      this.prefetchedTts = null;
      h.onUpdate = null;
      try {
        h.dispose();
      } catch {}
    }
  }

  private maybePrefetchNext(gen: number): void {
    if (this.prefetchedTts || gen !== this.generation || this.ttsQueue.length === 0) return;
    const peek = this.ttsQueue[0];
    if (!peek || peek.gen !== gen || !peek.text.trim()) return;
    if (typeof desktopBridge.listenTtsStreamChunk !== "function" || typeof desktopBridge.aoiVoiceTtsStream !== "function") {
      return;
    }
    const streamId = `tts-pre-${gen}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
    let unlisten: (() => void) | null = null;
    let disposed = false;
    const handle = {
      gen: peek.gen,
      responseId: peek.responseId,
      streamId,
      chunks: [] as Array<{
        pcmB64: string;
        sampleRate: number;
        requestId: string;
        voiceId: string;
        provider: string;
      }>,
      done: false,
      cancelled: false,
      error: null as string | null,
      httpStatus: undefined as number | null | undefined,
      onUpdate: null as (() => void) | null,
      dispose: () => {
        if (disposed) return;
        disposed = true;
        handle.onUpdate = null;
        unlisten?.();
        unlisten = null;
      },
    };
    this.prefetchedTts = handle;
    void desktopBridge
      .listenTtsStreamChunk((chunk) => {
        if (disposed || chunk.streamId !== streamId) return;
        if (gen !== this.generation || chunk.cancelled) {
          handle.cancelled = true;
          handle.done = true;
          handle.onUpdate?.();
          handle.dispose();
          return;
        }
        if (chunk.error) {
          handle.error = chunk.error;
          handle.httpStatus = chunk.httpStatus;
          handle.done = true;
          handle.onUpdate?.();
          handle.dispose();
          return;
        }
        if (chunk.pcmB64) {
          handle.chunks.push({
            pcmB64: chunk.pcmB64,
            sampleRate: chunk.sampleRate || 24000,
            requestId: chunk.requestId || "",
            voiceId: chunk.voiceId || "",
            provider: chunk.provider || "deepgram",
          });
        }
        if (chunk.done) {
          handle.done = true;
          handle.onUpdate?.();
          handle.dispose();
          return;
        }
        handle.onUpdate?.();
      })
      .then((fn) => {
        if (disposed || this.prefetchedTts !== handle) {
          fn();
          return;
        }
        unlisten = fn;
        void desktopBridge
          .aoiVoiceTtsStream({
            streamId,
            text: peek.text,
            rate: this.settings.voiceRate || 1.0,
            responseId: peek.responseId,
            clientId: this.desktopClientId,
            conversationId: this.activeThreadId || "desktop-voice",
          })
          .catch(() => {
            if (!disposed) {
              handle.error = "Prefetch stream request failed.";
              handle.done = true;
              handle.onUpdate?.();
              handle.dispose();
            }
          });
      })
      .catch(() => {
        if (!disposed) {
          handle.error = "Prefetch listener failed.";
          handle.done = true;
          handle.onUpdate?.();
          handle.dispose();
        }
      });
  }

  private getOrCreateTtsAudioContext(): AudioContext | null {
    if (typeof window === "undefined") return null;
    const Ctor =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!Ctor) return null;
    if (!this.ttsAudioCtx || this.ttsAudioCtx.state === "closed") {
      this.ttsAudioCtx = new Ctor();
    }
    return this.ttsAudioCtx;
  }

  private async claimDesktopPlayback(responseId: string): Promise<boolean> {
    if (!responseId || !this.settings.aoiBaseUrl) return true;
    try {
      const res = await desktopBridge.aoiPost<{ granted?: boolean }>("/api/voice/playback/claim", {
        response_id: responseId,
        client_id: this.desktopClientId,
        surface: "desktop_notch",
        multi_device: false,
      });
      return res?.granted !== false;
    } catch {
      // Allow local playback if backend predates /playback/claim
      return true;
    }
  }

  private reportDesktopPlaybackState(
    responseId: string,
    state: "started" | "completed" | "cancelled" | "failed" | "barge_in",
    reason = "",
    requestId = "",
    playedAudioDurationMs?: number,
  ): void {
    if ((!responseId && !requestId) || !this.settings.aoiBaseUrl) return;
    if (responseId && (state === "started" || state === "completed" || state === "barge_in")) {
      this.conversationClient.reportPlaybackLifecycle(
        responseId,
        state === "barge_in" ? "interrupted" : state,
        reason,
      );
    }
    void desktopBridge
      .aoiPost("/api/voice/playback/state", {
        request_id: requestId || this.activeTtsRequestId || "",
        response_id: responseId,
        client_id: this.desktopClientId,
        state,
        reason,
        ...(playedAudioDurationMs !== undefined
          ? { played_audio_duration_ms: Math.max(0, Math.round(playedAudioDurationMs)) }
          : {}),
      })
      .catch(() => {});
  }

  private async pumpTtsQueue(): Promise<void> {
    this.ttsPlaying = true;
    let lastGen = this.generation;
    let prevChunkEndedAt: number | null = null;
    while (this.ttsQueue.length > 0) {
      const next = this.ttsQueue.shift()!;
      lastGen = next.gen;
      if (next.gen !== this.generation) {
        this.ttsQueue = [];
        break;
      }
      const effectiveMode = next.mode || "normal";
      const nonBlockingAck = effectiveMode === "wake_ack" || effectiveMode === "short_ack";

      // Cross-client ownership check ONCE per turn (avoids a 200-400ms Tailscale roundtrip before every sentence!)
      let granted = true;
      if (this.claimedTurnGen === next.gen) {
        granted = this.claimedTurnGranted;
      } else {
        granted = await this.claimDesktopPlayback(next.responseId);
        if (next.gen !== this.generation) {
          this.ttsQueue = [];
          break;
        }
        this.claimedTurnGen = next.gen;
        this.claimedTurnGranted = granted;
      }
      if (!granted) {
        continue;
      }

      if (this.daemonActive) {
        void desktopBridge.voiceDaemonCommand("/control/speaking", {
          speaking: true,
          mode: effectiveMode,
          spoken_text: next.text,
        });
      }

      this.activeTtsResponseId = next.responseId;
      const keepHotListening =
        nonBlockingAck &&
        this.daemonActive &&
        this.daemonReachable &&
        this.settings.voiceBargeInEnabled !== false &&
        !this.settings.voiceGlobalMute;
      if (keepHotListening) {
        this.emit({
          fullDuplexActive: true,
          fullDuplexMode: "full_duplex",
        });
      } else if (
        this.snapshot.state !== "awaiting_confirmation" &&
        this.snapshot.state !== "completed" &&
        this.snapshot.state !== "error" &&
        this.snapshot.state !== "cancelled"
      ) {
        this.emit({
          state: "speaking",
          fullDuplexActive: false,
          fullDuplexMode:
            this.settings.voiceBargeInEnabled === false || !this.daemonActive
              ? "degraded_half_duplex"
              : "full_duplex",
        });
      }

      // Consume matching 1-sentence lookahead prefetch if already buffered while the prior sentence played
      const matchedPrefetch =
        this.prefetchedTts &&
        this.prefetchedTts.gen === next.gen &&
        this.prefetchedTts.responseId === next.responseId
          ? this.prefetchedTts
          : null;
      if (matchedPrefetch) {
        this.prefetchedTts = null;
      } else if (this.prefetchedTts && this.prefetchedTts.gen !== next.gen) {
        this.clearPrefetchedTts();
      }

      // 1. Prefer low-latency incremental 24 kHz PCM streaming (`/api/voice/tts/stream` or local daemon)
      let outcome = await this.playStreamedGeminiTts(
        next.text,
        next.responseId,
        next.gen,
        next.clock,
        prevChunkEndedAt,
        matchedPrefetch,
        () => this.maybePrefetchNext(next.gen),
      );
      matchedPrefetch?.dispose();
      if (next.gen !== this.generation) {
        this.ttsQueue = [];
        break;
      }

      // 2. If backend returned 404/405 for `/stream`, use canonical same-provider `/api/voice/tts` WAV (ZERO Gemini fallback when disabled!)
      if (outcome.fallbackToBatch) {
        try {
          const dataUrl = await desktopBridge.aoiVoiceTts(
            next.text,
            "",
            "",
            this.settings.voiceRate || 1.0,
            next.responseId,
            this.desktopClientId,
            this.activeThreadId || "desktop-voice",
          );
          if (next.gen !== this.generation) {
            this.ttsQueue = [];
            break;
          }
          if (dataUrl) {
            next.clock?.mark("firstAudioChunk");
            this.reportDesktopPlaybackState(next.responseId, "started");
            const played = await this.playAudioDataUrl(dataUrl, next.gen, next.clock, prevChunkEndedAt);
            outcome = played
              ? { ok: true, fallbackToBatch: false }
              : { ok: false, fallbackToBatch: false, error: "Friday voice audio playback failed." };
          } else {
            outcome = { ok: false, fallbackToBatch: false, error: "Friday voice service unavailable." };
          }
        } catch (err) {
          outcome = {
            ok: false,
            fallbackToBatch: false,
            error: err instanceof Error ? err.message : "Friday voice service unavailable.",
          };
        }
      }

      if (next.gen !== this.generation) {
        this.ttsQueue = [];
        break;
      }

      if (outcome.ok) {
        const playedMs =
          this.activeTtsPlaybackStartedAt !== null
            ? Math.max(0, Math.round(performance.now() - this.activeTtsPlaybackStartedAt))
            : undefined;
        this.lastFailedTtsText = null;
        this.reportDesktopPlaybackState(
          next.responseId,
          "completed",
          "",
          this.activeTtsRequestId || "",
          playedMs,
        );
        prevChunkEndedAt = performance.now();
      } else {
        // STRICT NO-FALLBACK RULE: never speak using browser speechSynthesis, SAPI, or disabled Gemini!
        // Preserve the text response intact and offer an explicit Retry action.
        const errMsg = outcome.error || "Friday's active voice service is temporarily unavailable.";
        this.lastFailedTtsText = next.text;
        this.reportDesktopPlaybackState(
          next.responseId,
          "failed",
          errMsg.slice(0, 120),
          this.activeTtsRequestId || "",
        );
        this.emit({
          ttsError: errMsg,
          canRetryTts: true,
        });
        this.ttsQueue = [];
        break;
      }
      this.activeTtsResponseId = null;
      this.activeTtsRequestId = null;
      this.activeTtsPlaybackStartedAt = null;
    }
    this.activeTtsResponseId = null;
    this.activeTtsRequestId = null;
    this.activeTtsPlaybackStartedAt = null;
    this.claimedTurnGen = null;
    this.claimedTurnGranted = true;
    this.clearPrefetchedTts();
    this.ttsPlaying = false;
    this.emit({ fullDuplexActive: false });
    const hasFinishedTurn = !this.activeReqId && lastGen === this.generation;
    const needsFollowUpListen =
      hasFinishedTurn &&
      (this.conversationClient.hasLiveTask() ||
        this.conversationClient.hasPendingApproval() ||
        this.conversationClient.isAwaitingContinuation() ||
        this.snapshot.state === "clarifying" ||
        this.lastTurnWasConversational);
    const canFollowUpListen =
      needsFollowUpListen &&
      this.settings.permissions.microphone &&
      !this.settings.voiceGlobalMute &&
      !this.snapshot.privacyPaused;
    if (this.daemonActive) {
      void desktopBridge.voiceDaemonCommand("/control/speaking", {
        speaking: false,
        keep_listening: canFollowUpListen,
      });
    }
    if (hasFinishedTurn) {
      if (this.turnClock && this.pendingClockRoute) {
        this.turnClock.mark("speechComplete");
        this.finalizeTurnClock(this.pendingClockRoute);
      }

      if (
        this.snapshot.state === "speaking" ||
        this.snapshot.state === "completed" ||
        this.snapshot.state === "cancelled" ||
        this.snapshot.state === "executing" ||
        this.snapshot.state === "awaiting_confirmation" ||
        this.snapshot.state === "clarifying"
      ) {
        if (canFollowUpListen && this.daemonActive && this.daemonReachable) {
          // Keep the voice conversation open so Bleu can reply naturally without saying "Hey Friday" again;
          // if Bleu says nothing, the daemon's silence_timeout_s cleanly returns to wake_listening -> idle.
          this.lastTurnWasConversational = false;
          this.clearIdleReturnTimer();
          const nextState: VoiceState =
            this.snapshot.state === "awaiting_confirmation" || this.snapshot.state === "clarifying"
              ? this.snapshot.state
              : this.conversationClient.hasLiveTask()
                ? "executing"
                : "listening";
          this.emit({
            state: nextState,
            voiceSessionActive: true,
          });
          if (nextState === "listening") {
            const watchMs = Math.max(9500, Math.round((this.settings.voiceSilenceTimeoutSec ?? 6.5) * 1000) + 2500);
            this.armListenWatchdog(watchMs);
          }
        } else if (canFollowUpListen && !(this.daemonActive && this.daemonReachable)) {
          this.lastTurnWasConversational = false;
          const timeoutMs = Math.max(4000, Math.round((this.settings.voiceSilenceTimeoutSec ?? 6.5) * 1000));
          void this.startListening(timeoutMs);
        } else if (this.snapshot.state === "speaking") {
          // Promptly leave "speaking" for one-shot commands so voice never looks stuck speaking.
          this.emit({
            state: this.conversationClient.hasLiveTask() ? "executing" : "idle",
          });
          if (!this.conversationClient.hasLiveTask() && !this.conversationClient.hasPendingApproval()) {
            this.scheduleReturnToIdle(this.conversationClient.isAwaitingContinuation() ? 4500 : 1800, lastGen);
          }
        } else if (!this.conversationClient.hasLiveTask() && !this.conversationClient.hasPendingApproval()) {
          this.scheduleReturnToIdle(this.conversationClient.isAwaitingContinuation() ? 4500 : 1800, lastGen);
        }
      }
    }
  }

  private async playStreamedGeminiTts(
    text: string,
    responseId: string,
    gen: number,
    clock: VoiceTurnClock | null,
    prevChunkEndedAt: number | null,
    prefetch: {
      gen: number;
      responseId: string;
      streamId: string;
      chunks: Array<{
        pcmB64: string;
        sampleRate: number;
        requestId: string;
        voiceId: string;
        provider: string;
      }>;
      done: boolean;
      cancelled: boolean;
      error: string | null;
      httpStatus?: number | null;
      onUpdate: (() => void) | null;
      dispose: () => void;
    } | null = null,
    onReadyForLookahead?: () => void,
  ): Promise<{ ok: boolean; fallbackToBatch: boolean; error?: string }> {
    const ctx = this.getOrCreateTtsAudioContext();
    if (!ctx) {
      return { ok: false, fallbackToBatch: true };
    }
    try {
      if (ctx.state === "suspended") {
        await ctx.resume();
      }
    } catch {
      return { ok: false, fallbackToBatch: true };
    }

    const streamId = prefetch?.streamId || `tts-${gen}-${Date.now().toString(36)}`;
    this.activeTtsStreamId = streamId;
    const gainNode = ctx.createGain();
    gainNode.gain.value = Math.max(0, Math.min(1, this.settings.voiceVolume ?? 0.92));
    gainNode.connect(ctx.destination);

    return new Promise((resolve) => {
      let settled = false;
      let unlisten: (() => void) | null = null;
      let leftoverByte: number | null = null;
      let nextStartTime = ctx.currentTime + 0.025;
      let startedAudible = false;
      let lookaheadTriggered = false;
      let lastNode: AudioBufferSourceNode | null = null;
      let tailTimer: ReturnType<typeof setTimeout> | null = null;
      let chunkIdleTimer: ReturnType<typeof setTimeout> | null = null;
      const triggerLookahead = () => {
        if (lookaheadTriggered) return;
        lookaheadTriggered = true;
        onReadyForLookahead?.();
      };
      const armChunkIdleTimer = () => {
        if (chunkIdleTimer) clearTimeout(chunkIdleTimer);
        // Rolling 12s mid-stream stall failsafe so a dropped HTTP/SSE TTS stream can never hang pumpTtsQueue
        chunkIdleTimer = globalThis.setTimeout(() => {
          if (!settled) {
            finish({ ok: startedAudible, fallbackToBatch: !startedAudible, error: "TTS chunk stream stalled." }, !startedAudible);
          }
        }, 12000);
      };
      const stallTimer = globalThis.setTimeout(() => {
        if (!settled && !startedAudible) {
          finish({ ok: false, fallbackToBatch: true, error: "TTS stream timed out." }, true);
        }
      }, 10000);

      const finish = (
        res: { ok: boolean; fallbackToBatch: boolean; error?: string },
        disconnectGain = false,
      ) => {
        if (settled) return;
        settled = true;
        clearTimeout(stallTimer);
        if (chunkIdleTimer) {
          clearTimeout(chunkIdleTimer);
          chunkIdleTimer = null;
        }
        if (tailTimer) {
          clearTimeout(tailTimer);
          tailTimer = null;
        }
        if (this.activeTtsStreamId === streamId) this.activeTtsStreamId = null;
        if (this.currentPlaybackAbort === abortFn) this.currentPlaybackAbort = null;
        if (prefetch) prefetch.onUpdate = null;
        unlisten?.();
        unlisten = null;
        // Disconnect immediately on cancel/barge-in/error; on natural completion let WebAudio drain cleanly.
        if (disconnectGain) {
          try {
            gainNode.disconnect();
          } catch {}
        }
        resolve(res);
      };

      const abortFn = () => finish({ ok: true, fallbackToBatch: false }, true);
      this.currentPlaybackAbort = abortFn;

      const handleChunk = (chunk: {
        pcmB64?: string;
        sampleRate?: number;
        requestId?: string;
        voiceId?: string;
        provider?: string;
        done?: boolean;
        cancelled?: boolean;
        error?: string | null;
        httpStatus?: number | null;
      }) => {
        if (settled) return;
        if (gen !== this.generation || chunk.cancelled) {
          finish({ ok: true, fallbackToBatch: false }, true);
          return;
        }
        if (chunk.error) {
          const isNoStreamRoute = chunk.httpStatus === 404 || chunk.httpStatus === 405;
          finish(
            {
              ok: false,
              fallbackToBatch: isNoStreamRoute && !startedAudible,
              error: chunk.error,
            },
            true,
          );
          return;
        }
        if (chunk.pcmB64) {
          armChunkIdleTimer();
          try {
            const bin = atob(chunk.pcmB64);
            const raw = new Uint8Array(bin.length);
            for (let i = 0; i < bin.length; i++) raw[i] = bin.charCodeAt(i);
            let bytes = raw;
            if (leftoverByte !== null) {
              const merged = new Uint8Array(raw.length + 1);
              merged[0] = leftoverByte;
              merged.set(raw, 1);
              bytes = merged;
              leftoverByte = null;
            }
            const usableLen = bytes.byteLength - (bytes.byteLength % 2);
            if (bytes.byteLength % 2 === 1) {
              leftoverByte = bytes[bytes.byteLength - 1];
            }
            if (usableLen >= 2) {
              const samples = usableLen / 2;
              const view = new DataView(bytes.buffer, bytes.byteOffset, usableLen);
              const audioBuf = ctx.createBuffer(1, samples, chunk.sampleRate || 24000);
              const ch = audioBuf.getChannelData(0);
              for (let i = 0; i < samples; i++) {
                ch[i] = view.getInt16(i * 2, true) / 32768;
              }
              const src = ctx.createBufferSource();
              src.buffer = audioBuf;
              src.connect(gainNode);
              const startAt = Math.max(ctx.currentTime + 0.01, nextStartTime);
              src.start(startAt);
              nextStartTime = startAt + audioBuf.duration;
              this.ttsStreamNodes.push(src);
              lastNode = src;
              src.onended = () => {
                const idx = this.ttsStreamNodes.indexOf(src);
                if (idx >= 0) this.ttsStreamNodes.splice(idx, 1);
                try {
                  src.disconnect();
                } catch {}
              };
              if (chunk.requestId && !this.activeTtsRequestId) {
                this.activeTtsRequestId = chunk.requestId;
              }
              if (!startedAudible) {
                startedAudible = true;
                this.activeTtsPlaybackStartedAt = performance.now();
                clock?.mark("firstAudioChunk");
                if (prevChunkEndedAt !== null) {
                  clock?.recordChunkGap(performance.now() - prevChunkEndedAt);
                }
                const activeProv = chunk.provider === "gemini" ? "gemini" : "deepgram";
                const vLabel =
                  chunk.voiceId?.includes("pandora")
                    ? "Pandora"
                    : chunk.voiceId?.includes("draco")
                      ? "Draco"
                      : chunk.voiceId?.includes("sienna")
                        ? "Sienna"
                        : chunk.voiceId?.includes("Aoede")
                          ? "Aoede"
                          : "Jess";
                clock?.setMetadata({ ttsProvider: activeProv });
                clock?.mark("firstSpokenResponse");
                this.emit({
                  voiceProvider: activeProv,
                  voiceName: vLabel,
                  ttsProvider: activeProv === "deepgram" ? `deepgram_${vLabel.toLowerCase()}` : "gemini_aoede",
                });
                this.reportDesktopPlaybackState(
                  responseId,
                  "started",
                  "",
                  chunk.requestId || this.activeTtsRequestId || "",
                );
                // Begin prefetching the next 1 sentence as soon as audible playback starts!
                triggerLookahead();
              }
            }
          } catch {
            finish({ ok: false, fallbackToBatch: !startedAudible, error: "PCM decode error." }, true);
            return;
          }
        }
        if (chunk.done) {
          triggerLookahead();
          if (!startedAudible || !lastNode) {
            finish({ ok: false, fallbackToBatch: true }, true);
            return;
          }
          const remainingMs = Math.max(0, (nextStartTime - ctx.currentTime) * 1000);
          if (remainingMs <= 12) {
            finish({ ok: true, fallbackToBatch: false }, false);
            return;
          }
          const tailNode = lastNode;
          const prevEnd = tailNode.onended;
          tailNode.onended = (ev) => {
            prevEnd?.call(tailNode, ev);
            finish({ ok: true, fallbackToBatch: false }, false);
          };
          // Failsafe if AudioContext suspends or WebAudio misses tailNode.onended (never cap natural replies at 8s)
          tailTimer = globalThis.setTimeout(
            () => finish({ ok: true, fallbackToBatch: false }, false),
            Math.max(400, Math.min(45000, Math.round(remainingMs + 1500))),
          );
        }
      };

      if (prefetch) {
        let cursor = 0;
        const drainPrefetch = () => {
          while (!settled && cursor < prefetch.chunks.length) {
            const c = prefetch.chunks[cursor++];
            handleChunk(c);
          }
          if (!settled && prefetch.done) {
            handleChunk({
              done: true,
              cancelled: prefetch.cancelled,
              error: prefetch.error,
              httpStatus: prefetch.httpStatus,
            });
          }
        };
        prefetch.onUpdate = drainPrefetch;
        drainPrefetch();
        return;
      }

      void desktopBridge
        .listenTtsStreamChunk((chunk) => {
          if (chunk.streamId !== streamId || settled) return;
          handleChunk(chunk);
        })
        .then((fn) => {
          if (settled) {
            fn();
            return;
          }
          unlisten = fn;
          void desktopBridge
            .aoiVoiceTtsStream({
              streamId,
              text,
              rate: this.settings.voiceRate || 1.0,
              responseId,
              clientId: this.desktopClientId,
              conversationId: this.activeThreadId || "desktop-voice",
            })
            .catch(() => {
              finish({ ok: false, fallbackToBatch: true }, true);
            });
        })
        .catch(() => {
          finish({ ok: false, fallbackToBatch: true }, true);
        });
    });
  }

  private playAudioDataUrl(
    dataUrl: string,
    gen: number,
    clock: VoiceTurnClock | null,
    prevChunkEndedAt: number | null,
  ): Promise<boolean> {
    return new Promise((resolve) => {
      if (gen !== this.generation || typeof Audio === "undefined") {
        resolve(false);
        return;
      }
      const audio = new Audio(dataUrl);
      audio.volume = Math.max(0, Math.min(1, this.settings.voiceVolume ?? 0.92));
      this.currentAudio = audio;
      let settled = false;
      let startedAudible = false;
      // Bounded 45s safety timer so a stuck Audio element can never hang pumpTtsQueue forever
      const maxPlayTimer = globalThis.setTimeout(() => finish(startedAudible), 45000);

      const finish = (ok: boolean) => {
        if (settled) return;
        settled = true;
        clearTimeout(maxPlayTimer);
        audio.onplaying = null;
        audio.onended = null;
        audio.onerror = null;
        if (this.currentAudio === audio) this.currentAudio = null;
        if (this.currentPlaybackAbort === abortFn) this.currentPlaybackAbort = null;
        resolve(ok);
      };

      const abortFn = () => finish(true);
      this.currentPlaybackAbort = abortFn;

      audio.onplaying = () => {
        if (gen !== this.generation) {
          try {
            audio.pause();
            audio.src = "";
          } catch {}
          finish(true);
          return;
        }
        startedAudible = true;
        if (prevChunkEndedAt !== null) {
          clock?.recordChunkGap(performance.now() - prevChunkEndedAt);
        }
        clock?.setMetadata({ ttsProvider: "gemini" });
        clock?.mark("firstSpokenResponse");
      };
      audio.onended = () => finish(true);
      audio.onerror = () => finish(startedAudible);

      void Promise.resolve(audio.play())
        .then(() => {
          if (gen !== this.generation) {
            try {
              audio.pause();
              audio.src = "";
            } catch {}
            finish(true);
          }
        })
        .catch(() => finish(false));
    });
  }

  private async dispatchSpeculativeClassA(
    cmd: SpeculativeAction,
    intentId: string,
    myGen: number,
  ): Promise<void> {
    if (this.daemonActive) {
      void desktopBridge.voiceDaemonCommand("/control/executing", { executing: true });
    }
    const label =
      cmd.verb === "open_app"
        ? `Launching ${cmd.target}`
        : cmd.verb === "open_url"
          ? `Opening ${cmd.target}`
          : cmd.verb === "volume_up"
            ? "Volume +10%"
            : cmd.verb === "volume_down"
              ? "Volume -10%"
              : cmd.verb === "set_mute"
                ? cmd.target === "true"
                  ? "Mute audio"
                  : "Unmute audio"
                : cmd.verb === "media_play_pause"
                  ? "Toggle media"
                  : "Check weather";
    this.emit({
      preparedIntentLabel: label,
      action: {
        intent: `speculative.${cmd.verb}`,
        actionLabel: label,
        capability: cmd.verb,
        verified: false,
      },
    });
    let ok = false;
    try {
      if (cmd.verb === "open_app") {
        const r = await desktopBridge.localLaunchApp(cmd.target);
        ok = r.ok !== false;
      } else if (cmd.verb === "open_url") {
        const r = await desktopBridge.localOpenUrl(cmd.target);
        ok = r.ok !== false;
      } else if (cmd.verb === "volume_up" || cmd.verb === "volume_down") {
        const qc = await desktopBridge.getQuickControls();
        const delta = cmd.verb === "volume_up" ? 10 : -10;
        await desktopBridge.setSystemVolume(Math.max(0, Math.min(100, Math.round((qc.volume ?? 50) + delta))));
        ok = true;
      } else if (cmd.verb === "set_mute") {
        await desktopBridge.setSystemMute(cmd.target === "true");
        ok = true;
      } else if (cmd.verb === "media_play_pause") {
        await desktopBridge.sendMediaCommand("play_pause");
        ok = true;
      } else if (cmd.verb === "check_weather") {
        window.dispatchEvent(new CustomEvent("friday-open-weather"));
        ok = true;
      }
    } catch {
      ok = false;
    } finally {
      this.speculativeCoord.markVerified(intentId, ok);
      if (this.daemonActive) {
        void desktopBridge.voiceDaemonCommand("/control/executing", { executing: false });
      }
    }
    if (myGen !== this.generation) return;
    this.emit({
      action: {
        intent: `speculative.${cmd.verb}`,
        actionLabel: ok ? `${label} (early)` : `${label} failed`,
        capability: cmd.verb,
        verified: ok,
      },
    });
  }

  private applyRuntimeHealth(
    health: {
      reachable?: boolean;
      wakeDetectionOperational?: boolean;
      audioFramesArriving?: boolean;
      wakeInferenceActive?: boolean;
      recoveryState?: string;
      targetSubsystem?: string | null;
      failureDiagnosis?: string;
      recoveryAttempts?: number;
      nextRetryInMs?: number | null;
      audioCondition?: string;
      captureThreadState?: string;
      inferenceThreadState?: string;
      lastFrameAgeMs?: number | null;
      deviceName?: string;
      lastFailureReason?: string | null;
      privacyPaused?: boolean;
      privacyPauseReason?: string;
      micMuted?: boolean;
      voiceProvider?: string;
      sttProvider?: string;
      ttsProvider?: string;
      geminiVoiceStatus?: string;
    },
    policyOverrides?: { paused?: boolean; pauseReason?: string; muted?: boolean },
  ): void {
    this.daemonReachable = Boolean(health.reachable);
    if (!health.reachable) {
      if (this.snapshot.wakeActive || this.snapshot.wakeOperational || this.snapshot.framesArriving) {
        this.emit({
          wakeActive: false,
          wakeOperational: false,
          wakeInferenceActive: false,
          framesArriving: false,
          recoveryState: "RECOVERY_FAILED",
          recoveryTargetSubsystem: "capture",
          lastFailureReason: "Voice daemon unreachable",
        });
      }
      return;
    }

    const paused = policyOverrides?.paused ?? Boolean(health.privacyPaused);
    const pauseReason = policyOverrides?.pauseReason ?? String(health.privacyPauseReason || "");
    const muted = policyOverrides?.muted ?? Boolean(health.micMuted);
    const recState = String(health.recoveryState || "HEALTHY");
    const sub: "capture" | "detector" | null =
      health.targetSubsystem === "detector"
        ? "detector"
        : health.targetSubsystem === "capture"
          ? "capture"
          : null;
    const framesArriving = Boolean(health.audioFramesArriving);
    const inferenceActive = Boolean(health.wakeInferenceActive ?? (framesArriving && recState === "HEALTHY"));
    const operational = Boolean(
      health.wakeDetectionOperational &&
        framesArriving &&
        inferenceActive &&
        recState === "HEALTHY" &&
        !paused &&
        !muted,
    );
    const vProv: "deepgram" | "gemini" = health.voiceProvider === "gemini" ? "gemini" : "deepgram";
    const ttsProv = health.ttsProvider || (vProv === "deepgram" ? "deepgram_jess" : "gemini_aoede");
    const vName = ttsProv.includes("sienna") ? "Sienna" : vProv === "gemini" ? "Aoede" : "Jess";

    this.emit({
      privacyPaused: paused,
      privacyPauseReason: pauseReason,
      globallyMuted: muted,
      wakeOperational: operational,
      wakeInferenceActive: inferenceActive,
      framesArriving,
      wakeActive: operational,
      recoveryState: recState,
      recoveryTargetSubsystem: sub,
      failureDiagnosis: health.failureDiagnosis || null,
      recoveryAttempts: Number(health.recoveryAttempts ?? 0),
      nextRetryInMs: typeof health.nextRetryInMs === "number" ? health.nextRetryInMs : null,
      audioCondition: String(health.audioCondition || ""),
      captureThreadState: String(health.captureThreadState || ""),
      inferenceThreadState: String(health.inferenceThreadState || ""),
      lastFrameAgeMs: typeof health.lastFrameAgeMs === "number" ? health.lastFrameAgeMs : null,
      deviceUsed: health.deviceName || this.snapshot.deviceUsed,
      lastFailureReason: health.lastFailureReason || null,
      ...(this.snapshot.engineUsed === "daemon_unavailable"
        ? { engineUsed: health.sttProvider || (vProv === "deepgram" ? "deepgram_nova3" : "gemini_flash") }
        : {}),
      voiceProvider: vProv,
      sttProvider: health.sttProvider || (vProv === "deepgram" ? "deepgram_nova3" : "gemini_flash"),
      ttsProvider: ttsProv,
      geminiVoiceStatus: health.geminiVoiceStatus || (vProv === "deepgram" ? "disabled_temporarily" : "enabled"),
      voiceName: vName,
    });
  }

  private async pollPrivacyPolicy(): Promise<void> {
    // Phase 4: Read-only health hydration only! Rust supervisor is the sole owner of
    // daemon startup, SSE streaming, /config sync, and centralized privacy/mute policy.
    if (!this.daemonActive) return;
    const health = await desktopBridge.voiceDaemonHealth();
    this.applyRuntimeHealth(health);
  }

  private handleDaemonEvent(evt: Record<string, unknown>): void {
    const type = String(evt.type || "");
    if (!type || type === "keepalive") return;
    const sessId = typeof evt.session_id === "string" ? evt.session_id : this.snapshot.activeSessionId;

    if (type === "runtime_health") {
      const h = evt.health as Record<string, unknown> | undefined;
      if (h && typeof h === "object") {
        this.applyRuntimeHealth(h as Parameters<FridayVoiceController["applyRuntimeHealth"]>[0], {
          paused: typeof evt.policyPaused === "boolean" ? evt.policyPaused : undefined,
          pauseReason: typeof evt.policyPauseReason === "string" ? evt.policyPauseReason : undefined,
          muted: typeof evt.policyMuted === "boolean" ? evt.policyMuted : undefined,
        });
      }
      return;
    }
    if (type === "capture_recovering") {
      this.emit({
        wakeActive: false,
        wakeOperational: false,
        wakeInferenceActive: false,
        recoveryState: String(evt.recovery_state || "REINITIALIZE_CAPTURE"),
        recoveryTargetSubsystem: "capture",
        failureDiagnosis: String(evt.diagnosis || "capture_stalled"),
        recoveryAttempts: Number(evt.attempt ?? this.snapshot.recoveryAttempts + 1),
      });
      return;
    }
    if (type === "detector_recovering") {
      this.emit({
        wakeActive: false,
        wakeOperational: false,
        wakeInferenceActive: false,
        recoveryState: String(evt.recovery_state || "RESTART_DETECTOR"),
        recoveryTargetSubsystem: "detector",
        failureDiagnosis: String(evt.diagnosis || "detector_stalled"),
        recoveryAttempts: Number(evt.attempt ?? this.snapshot.recoveryAttempts + 1),
      });
      return;
    }
    if (type === "recovery_state_changed") {
      const recState = String(evt.recovery_state || "HEALTHY");
      const sub: "capture" | "detector" | null =
        evt.target_subsystem === "detector"
          ? "detector"
          : evt.target_subsystem === "capture"
            ? "capture"
            : null;
      const isHealthy = recState === "HEALTHY";
      this.emit({
        recoveryState: recState,
        recoveryTargetSubsystem: isHealthy ? null : sub,
        failureDiagnosis: typeof evt.diagnosis === "string" ? evt.diagnosis : this.snapshot.failureDiagnosis,
        recoveryAttempts: typeof evt.attempt === "number" ? evt.attempt : this.snapshot.recoveryAttempts,
        nextRetryInMs: typeof evt.next_retry_in_ms === "number" ? evt.next_retry_in_ms : null,
        ...(isHealthy
          ? {}
          : {
              wakeActive: false,
              wakeOperational: false,
              wakeInferenceActive: false,
            }),
      });
      if (isHealthy) {
        void this.pollPrivacyPolicy();
      }
      return;
    }
    if (type === "recovery_verified") {
      this.emit({
        recoveryState: "HEALTHY",
        recoveryTargetSubsystem: null,
        failureDiagnosis: null,
        recoveryAttempts: 0,
        nextRetryInMs: null,
        errorText: this.snapshot.state === "error" ? null : this.snapshot.errorText,
        lastFailureReason: null,
        state: this.snapshot.state === "error" ? "idle" : this.snapshot.state,
      });
      void this.pollPrivacyPolicy();
      return;
    }
    if (type === "wake_detector_unavailable") {
      this.emit({
        wakeActive: false,
        wakeOperational: false,
        wakeInferenceActive: false,
        recoveryState: "RECOVERY_FAILED",
        recoveryTargetSubsystem: "detector",
        lastFailureReason: String(evt.error || "wake_detector_unavailable"),
        nextRetryInMs: typeof evt.next_retry_in_ms === "number" ? evt.next_retry_in_ms : null,
      });
      return;
    }
    if (type === "sse_stalled_reconnecting") {
      this.emit({
        wakeActive: false,
        wakeOperational: false,
        lastFailureReason: "Reconnecting voice event stream…",
      });
      return;
    }
    if (type === "connected" || type === "mic_ready" || type === "mic_recovered") {
      this.daemonReachable = true;
      this.emit({
        deviceUsed: typeof evt.device === "string" && evt.device ? evt.device : this.snapshot.deviceUsed,
        errorText:
          this.snapshot.state === "error" || this.snapshot.state === "provider_disconnected"
            ? null
            : this.snapshot.errorText,
        lastFailureReason: null,
        ...(this.snapshot.engineUsed === "daemon_unavailable"
          ? { engineUsed: this.snapshot.sttProvider || "deepgram_nova3" }
          : {}),
        state:
          this.snapshot.state === "error" || this.snapshot.state === "provider_disconnected"
            ? "idle"
            : this.snapshot.state,
      });
      void this.pollPrivacyPolicy();
      return;
    }
    if (type === "daemon_unavailable") {
      this.daemonReachable = false;
      this.emit({
        wakeActive: false,
        wakeOperational: false,
        wakeInferenceActive: false,
        framesArriving: false,
        recoveryState: "RECOVERY_FAILED",
        recoveryTargetSubsystem: "capture",
        lastFailureReason: String(evt.reason || "daemon_unavailable"),
        engineUsed: "daemon_unavailable",
      });
      return;
    }
    if (type === "mic_unavailable") {
      this.emit({
        wakeActive: false,
        wakeOperational: false,
        wakeInferenceActive: false,
        framesArriving: false,
        recoveryState: "RECOVERY_FAILED",
        recoveryTargetSubsystem: "capture",
        lastFailureReason: String(evt.error || "mic_unavailable"),
        nextRetryInMs: typeof evt.next_retry_in_ms === "number" ? evt.next_retry_in_ms : null,
        state: this.snapshot.state === "listening" ? "error" : this.snapshot.state,
        errorText:
          this.snapshot.state === "listening"
            ? "Microphone unavailable — reconnect device or check Settings."
            : this.snapshot.errorText,
        micLevel: 0,
      });
      return;
    }
    if (type === "privacy_paused") {
      const reason = String(evt.reason || "gaming");
      this.emit({
        privacyPaused: true,
        privacyPauseReason: reason,
        wakeActive: false,
        state: "idle",
        micLevel: 0,
      });
      return;
    }
    if (type === "privacy_resumed") {
      this.emit({
        privacyPaused: false,
        privacyPauseReason: "",
        wakeActive: Boolean(this.settings.wakeWordEnabled && !this.settings.voiceGlobalMute),
      });
      return;
    }
    if (type === "globally_muted") {
      const muted = Boolean(evt.muted);
      this.emit({
        globallyMuted: muted,
        wakeActive: muted ? false : Boolean(this.settings.wakeWordEnabled && !this.snapshot.privacyPaused),
        state: muted ? "idle" : this.snapshot.state,
        micLevel: 0,
      });
      return;
    }
    if (type === "mic_level") {
      const level = Number(evt.level ?? 0);
      const nowTs = Date.now();
      const droppedToZero = level === 0 && this.lastLevelEmitted > 0;
      if (!droppedToZero && (nowTs - this.lastLevelEmitAt < 60 || Math.abs(level - this.lastLevelEmitted) < 0.015)) {
        return;
      }
      this.lastLevelEmitAt = nowTs;
      this.lastLevelEmitted = level;
      this.emit({ micLevel: level });
      return;
    }
    if (type === "session_started") {
      const nextSess = typeof evt.session_id === "string" ? evt.session_id : `sess-${Date.now()}`;
      this.speculativeCoord.startSession(nextSess);
      this.emit({ activeSessionId: nextSess, voiceSessionActive: true });
      return;
    }
    if (type === "session_ended") {
      this.clearListenWatchdog();
      this.speculativeCoord.resetTurn();
      const hasLiveActive = this.snapshot.activeTasks.some((t) => !TERMINAL_VOICE_TASK_STATUSES.has(t.status));
      const keepActive =
        this.conversationClient.hasLiveTask() ||
        this.conversationClient.hasPendingApproval() ||
        hasLiveActive ||
        this.ttsPlaying ||
        Boolean(this.activeReqId) ||
        (this.snapshot.state === "clarifying" && this.snapshot.pendingOptions.length > 0) ||
        this.snapshot.state === "executing" ||
        this.snapshot.state === "thinking" ||
        this.snapshot.state === "understanding" ||
        this.snapshot.state === "clarifying" ||
        this.snapshot.state === "awaiting_confirmation";
      this.emit({
        ...(keepActive ? {} : this.finishedTurnClearPatch(true)),
        activeSessionId: null,
        state: keepActive ? this.snapshot.state : "idle",
        voiceSessionActive: keepActive,
        micLevel: 0,
        partialTranscript: "",
        stableTranscript: "",
        provisionalTranscript: "",
        preparedIntentLabel: null,
      });
      if (keepActive && !this.conversationClient.hasLiveTask() && !this.ttsPlaying && !this.activeReqId) {
        this.scheduleReturnToIdle(15000, this.generation);
      }
      return;
    }
    if (type === "wake_detected") {
      this.clearIdleReturnTimer();
      if (this.ttsPlaying || this.ttsQueue.length > 0) {
        this.stopTtsPlayback("barge_in");
      }
      this.generation += 1;
      this.activeReqId = null;
      const nextSess = typeof evt.session_id === "string" ? evt.session_id : `sess-${Date.now()}`;
      this.speculativeCoord.startSession(nextSess);
      const detectMs = typeof evt.detect_ms === "number" ? Math.round(evt.detect_ms) : null;
      const triggerKind = evt.trigger === "clap" ? "clap" : "sherpa_onnx_kws";
      // Instant (<15ms) local chime + subtle varied visual ack — zero 3s remote TTS stall or text overwrite!
      soundManager.playEvent("island.expand", this.settings);
      this.emit({
        ...this.finishedTurnClearPatch(true),
        state: "wake_detected",
        voiceSessionActive: true,
        activeSessionId: nextSess,
        detectedLanguage: "en",
        engineUsed: triggerKind,
        wakeAckText: pickSubtleWakeAck(),
        lastLatencyMs: detectMs,
      });
      this.armListenWatchdog();
      return;
    }
    if (type === "speaking") {
      const fdMode =
        evt.full_duplex_mode === "degraded_half_duplex" ? "degraded_half_duplex" : "full_duplex";
      const listenActive = Boolean(evt.listening_active);
      this.emit({ fullDuplexMode: fdMode, fullDuplexActive: listenActive });
      return;
    }
    if (type === "connecting_provider") {
      this.emit({
        state: "connecting_provider",
        errorText: null,
        engineUsed: String(evt.provider || "deepgram_nova3"),
      });
      return;
    }
    if (type === "provider_connected") {
      this.emit({
        state: "listening",
        errorText: null,
        engineUsed: String(evt.provider || "deepgram_nova3"),
      });
      return;
    }
    if (type === "stt_fallback_activated") {
      this.emit({
        state: "listening",
        engineUsed: String(evt.fallback || "local_sherpa"),
        errorText: null,
        lastFailureReason: null,
      });
      return;
    }
    if (type === "provider_disconnected") {
      const errDetail = String(evt.error || "Deepgram provider disconnected");
      const fallback = String(evt.fallback_policy || "").toLowerCase();
      if (fallback === "local_sherpa") {
        // Stay hot in listening while daemon seamlessly switches to local Sherpa ASR!
        this.emit({
          state: "listening",
          engineUsed: "local_sherpa",
          errorText: null,
          lastFailureReason: errDetail,
        });
        return;
      }
      this.emit({
        state: "provider_disconnected",
        errorText: errDetail,
        lastFailureReason: errDetail,
        micLevel: 0,
      });
      this.scheduleReturnToIdle(1500, this.generation);
      return;
    }
    if (type === "speech_started") {
      if (this.snapshot.state === "listening" || this.snapshot.state === "connecting_provider") {
        this.emit({ state: "speech_detected" });
        this.armListenWatchdog();
      }
      return;
    }
    if (type === "listening") {
      this.clearIdleReturnTimer();
      this.emit({
        state: "listening",
        voiceSessionActive: true,
        errorText: null,
        engineUsed: typeof evt.provider === "string" ? evt.provider : this.snapshot.engineUsed,
      });
      this.armListenWatchdog();
      return;
    }
    if (type === "partial_transcription") {
      if (sessId && this.snapshot.activeSessionId && sessId !== this.snapshot.activeSessionId) return;
      const text = String(evt.text || "");
      if (!text) return;
      this.armListenWatchdog();
      const stab = stabilizePartialTranscript(this.snapshot.partialTranscript, text);
      // Contextual phonetic resolution on stable partial segments (high-confidence safe apps only!)
      let evalText = text;
      let partialCorrection = this.snapshot.correctionFeedback;
      const asrConf = typeof evt.confidence === "number" ? evt.confidence : 0.9;
      if (stab.stableText || text.split(/\s+/).length >= 2) {
        const pRes = resolveContextualEntities({
          rawTranscript: text,
          asrConfidence: asrConf,
          installedApps: this.indexedAppCatalog,
          activeDomain: this.conversationClient.getSlotState()?.active_domain || "",
        });
        if (pRes.actionTier === "auto_resolve" && pRes.normalizedTranscript) {
          evalText = pRes.normalizedTranscript;
          if (pRes.correctionFeedback) partialCorrection = pRes.correctionFeedback;
        }
      }
      this.emit({
        state: "speech_detected",
        partialTranscript: text,
        stableTranscript: stab.stableText,
        provisionalTranscript: stab.provisionalText,
        confidence: asrConf,
        detectedLanguage: "en-US",
        engineUsed: typeof evt.provider === "string" ? evt.provider : "deepgram_nova3",
        preparedIntentLabel: previewSpeculativeIntent(evalText),
        correctionFeedback: partialCorrection,
      });
      if (this.settings.aoiBaseUrl && (stab.stableText || text.length >= 10)) {
        this.conversationClient.reportPartialTranscript(stab.stableText || evalText);
      }
      // Skydive-style mid-speech execution: ONLY stable Class A safe reversible actions!
      const decision = this.speculativeCoord.handleUtterance(evalText, {
        flags: this.miniSkydiveFlags,
        isPartial: true,
        sessionId: sessId ?? undefined,
      });
      if (decision.action === "cancel") {
        this.emergencyCancel("partial_voice_cancel");
        return;
      }
      if ((decision.action === "execute" || decision.action === "supersede") && decision.command && decision.intentId) {
        void this.dispatchSpeculativeClassA(decision.command, decision.intentId, this.generation);
      }
      return;
    }
    if (type === "final_transcription") {
      if (sessId && this.snapshot.activeSessionId && sessId !== this.snapshot.activeSessionId) return;
      this.clearListenWatchdog();
      const text = String(evt.text || "").trim();
      if (!text) return;
      const finalConf = typeof evt.confidence === "number" ? evt.confidence : undefined;
      if (evt.is_cancellation || detectExplicitCancellation(text)) {
        this.emergencyCancel("voice_cancel");
        return;
      }
      if (evt.is_goodbye) {
        this.emit({ state: "completed", responseText: "Standing by.", finalTranscript: text });
        this.scheduleReturnToIdle(1200, this.generation);
        return;
      }
      const alreadyExecuted = this.speculativeCoord.getExecutedKeys();
      const decision = this.speculativeCoord.handleUtterance(text, {
        flags: this.miniSkydiveFlags,
        isPartial: false,
        sessionId: sessId ?? undefined,
      });
      if (decision.action === "supersede" && decision.command) {
        this.emit({
          state: "interrupted",
          finalTranscript: text,
          responseText: `Switching to ${decision.command.target}.`,
        });
        const cmdText =
          decision.command.verb === "open_app" || decision.command.verb === "open_url"
            ? `open ${decision.command.target}`
            : text;
        void this.handleTranscript(cmdText, finalConf);
        return;
      }
      // If a Class-A prefix (e.g. "open Chrome") already launched mid-speech, NEVER launch it twice!
      // Run only the remaining clause (e.g. "search for the latest Ryzen processor benchmarks") if present.
      if (decision.reason === "duplicate_speculative_suppressed" && alreadyExecuted.length > 0) {
        const remainder = extractRemainingClauseAfterEarlyAction(text, alreadyExecuted[0]);
        if (remainder) {
          this.emit({ finalTranscript: text });
          void this.handleTranscript(remainder, finalConf);
        } else {
          this.emit({
            state: "completed",
            finalTranscript: text,
            responseText: this.snapshot.action?.actionLabel || "Done.",
          });
        }
        return;
      }
      void this.handleTranscript(text, finalConf);
      return;
    }
    if (type === "barge_in") {
      const t0 = performance.now();
      this.generation += 1;
      this.stopTtsPlayback("barge_in");
      this.speculativeCoord.interrupt("barge_in");
      const bargeInMs = Math.round((performance.now() - t0) * 100) / 100;
      if (this.settings.aoiBaseUrl && this.conversationClient.hasLiveTask()) {
        this.conversationClient.notifyInterrupt(bargeInMs, false);
      }
      this.emit({
        state: "interrupted",
        partialTranscript: "",
        errorText: null,
        micLevel: 0,
      });
      return;
    }
    if (type === "listen_timeout") {
      if (this.snapshot.state === "listening" || this.snapshot.state === "wake_detected") {
        this.emit({ state: "idle", micLevel: 0, partialTranscript: "" });
      }
      return;
    }
    if (type === "interrupted") {
      this.emit({ state: "interrupted", micLevel: 0, partialTranscript: "" });
      this.scheduleReturnToIdle(900, this.generation);
    }
  }

  public syncWakeListener(): void {
    // Phase 4 & 9: The Notch is strictly a subscriber to the persistent native Rust audio runtime.
    // Mounting, expanding, collapsing, or unmounting UI MUST NEVER start, stop, or own capture/wake!
    const wantsDaemon = Boolean(
      (this.settings.voiceMiniskydiveEnabled || this.settings.voiceStreamingEnabled || this.settings.wakeWordEnabled) &&
        this.settings.permissions.microphone,
    );
    if (!wantsDaemon) {
      if (this.privacyPollTimer) {
        clearInterval(this.privacyPollTimer);
        this.privacyPollTimer = null;
      }
      if (this.daemonActive) {
        this.daemonActive = false;
        this.daemonReachable = false;
        this.unlistenDaemon?.();
        this.unlistenDaemon = null;
      }
      if (this.snapshot.wakeActive || this.snapshot.privacyPaused) {
        this.emit({
          wakeActive: false,
          wakeOperational: false,
          wakeInferenceActive: false,
          privacyPaused: false,
          privacyPauseReason: "",
        });
      }
      return;
    }

    this.daemonActive = true;
    if (!this.unlistenDaemon) {
      void desktopBridge
        .listenVoiceDaemonEvent((evt) => this.handleDaemonEvent(evt))
        .then((fn) => {
          if (this.disposed || !this.daemonActive) {
            fn();
            return;
          }
          this.unlistenDaemon = fn;
        });
    }
    // Single read-only hydration; subsequent updates stream live from Rust supervisor's `runtime_health` & SSE events
    void this.pollPrivacyPolicy();
  }

  public dispose(): void {
    this.disposed = true;
    this.clearListenWatchdog();
    if (this.privacyPollTimer) {
      clearInterval(this.privacyPollTimer);
      this.privacyPollTimer = null;
    }
    if (this.daemonActive) {
      this.daemonActive = false;
      this.daemonReachable = false;
      // NEVER stop Rust's persistent SSE stream on UI unmount!
      this.unlistenDaemon?.();
      this.unlistenDaemon = null;
    }
    this.interrupt(false);
    this.unlistenChat?.();
    this.unlistenConversation?.();
    this.unlistenConversation = null;
    if (this.ttsAudioCtx) {
      void this.ttsAudioCtx.close().catch(() => {});
      this.ttsAudioCtx = null;
    }
  }
}
