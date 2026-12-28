/**
 * Friday — Progressive Task-Focused Multi-Stream Voice Workspace (`VoiceNotchStage.tsx`).
 *
 * Replaces static 6-box "Standby" clutter with progressive visual hierarchy:
 * 1. Top Control Bar: Live status pill, real-signal mic bars, active app context tag,
 *    on-demand `Details` toggle, `Cmd|Chat` mode toggle (never resets session), mute,
 *    Chat shortcut (never cancels live tasks), End Session, and emergency Stop.
 * 2. Compact Conversation Strip: Honest live transcript (left) + concise Friday
 *    response & grounded option controls (right).
 * 3. Prominent Execution Focus Region: Appears dynamically when a task is planned,
 *    running, awaiting approval, verified, or failed — displaying the target app,
 *    plain-English numbered plan steps, live verification badge, and inline controls.
 *    When idle, renders a calm, uncluttered ready prompt with active app hint.
 * 4. Persistent Active & Recent Tasks Timeline (when tasks exist).
 * 5. On-demand Technical Diagnostics Bar (adapter, capability, honest voice accent,
 *    mic recovery state, latency).
 *
 * Strict flat solid-color visual grammar: zero neon glows, zero gradients, reduced-motion safe.
 */

import * as React from "react";
import {
  Activity,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  ListChecks,
  MessageCircle,
  MessageSquare,
  Mic,
  MicOff,
  Monitor,
  RotateCcw,
  Settings,
  Square,
  X,
} from "lucide-react";
import type { DesktopSettings } from "../types";
import { desktopBridge } from "../lib/bridge";
import type { NotchInteractionState } from "../lib/miniskydiveAdapter";
import type { VoiceSnapshot } from "../lib/voiceController";
import type { VoiceCaptureMode } from "../lib/audioPipeline";
import type { CoordinatorTaskPlan } from "../lib/conversationClient";

export interface VoiceNotchStageProps {
  voiceSnap: VoiceSnapshot;
  mappedState: NotchInteractionState;
  settings: DesktopSettings;
  onChangeMode: (mode: VoiceCaptureMode) => void;
  onToggleGlobalMute: () => void;
  onOpenChat: () => void;
  onEndSession?: () => void;
  onEmergencyCancel: () => void;
  onStartListening: () => void;
  onStopListening: () => void;
  onRetryTts: () => void;
  onResumePrivacy: () => void;
  onLaunchCandidate: (name: string) => void;
  onApproveCoordinatorStep: (stepId: string, approved: boolean) => void;
  onCancelTask?: (taskId: string) => void;
  onClearTasks?: () => void;
  onApproveConfirmation: () => void;
  onRejectConfirmation: () => void;
  onConfirmClarification: () => void;
  onSelectOption: (optionText: string) => void;
  onOpenSettings: () => void;
}

const WAVE_WEIGHTS = [0.42, 0.78, 1.0, 0.84, 0.94, 0.66, 0.44];
const TERMINAL_TASK_STATUSES = new Set([
  "verified",
  "failed",
  "cancelled",
  "superseded",
  "partially_completed",
]);

function statusLabelFor(mapped: NotchInteractionState, snap: VoiceSnapshot): string {
  switch (mapped) {
    case "initializing_mic":
      return "Starting mic…";
    case "connecting_provider":
      return snap.voiceProvider === "deepgram" ? "Connecting to Deepgram…" : "Connecting voice…";
    case "wake_listening":
      return "Ready";
    case "wake_detected":
      return "Hey Friday";
    case "listening":
    case "speech_detected":
      return "Listening";
    case "partial_transcription":
      return "Hearing…";
    case "understanding_intent":
      return snap.state === "clarifying" ? "Awaiting Reply" : "Understanding";
    case "awaiting_confirmation":
      return "Approval Needed";
    case "thinking":
      return "Planning";
    case "executing_action":
      return snap.activeTasks.length > 1
        ? `${snap.activeTasks.length} Tasks Active`
        : snap.activeTask
          ? `Running · v${snap.activeTask.plan_version}`
          : "Executing";
    case "observing_verifying":
      return "Verifying";
    case "speaking":
      return "Speaking";
    case "cancelled":
      return "Cancelled";
    case "interrupted":
      return snap.framesArriving && snap.recoveryState === "HEALTHY"
        ? "Listening"
        : "Interrupted";
    case "completed":
      return "Done";
    case "recovering_microphone":
      return "Recovering microphone";
    case "recovering_wake_detector":
      return "Recovering wake detector";
    case "mic_unavailable":
      return "Microphone unavailable";
    case "wake_detector_unavailable":
      return "Wake detector unavailable";
    case "asr_unavailable":
      return "Speech Unavailable";
    case "provider_disconnected":
      return "Provider Disconnected";
    case "connection_unavailable":
      return "Offline Mode";
    case "game_mode_paused":
      return snap.privacyPauseReason === "discord_voice" ? "Discord Paused" : "Game Mode Paused";
    case "globally_muted":
      return "Mic Muted";
    case "failed":
      return "Attention Needed";
    default:
      return "Ready";
  }
}

function formatElapsed(
  createdAtMs?: number,
  completedAtMs?: number | null,
  status?: string,
): string {
  if (!createdAtMs) return "";
  const isTerminal = status ? TERMINAL_TASK_STATUSES.has(status) : Boolean(completedAtMs);
  if (isTerminal && (!completedAtMs || completedAtMs <= createdAtMs)) {
    return "";
  }
  const end = completedAtMs && completedAtMs > createdAtMs ? completedAtMs : Date.now();
  const sec = Math.max(0, (end - createdAtMs) / 1000);
  if (sec < 10) return `${sec.toFixed(1)}s`;
  if (sec < 60) return `${Math.round(sec)}s`;
  return `${Math.floor(sec / 60)}m ${Math.round(sec % 60)}s`;
}

function formatContextSource(src: string | undefined): string {
  if (!src) return "";
  switch (src) {
    case "explicit_utterance":
      return "Explicit request";
    case "active_task":
      return "Active task";
    case "previous_app_launch":
      return "Previous app launch";
    case "conversation_context":
      return "Conversation context";
    case "foreground_app":
      return "Active window";
    case "user_preference":
      return "Saved preference";
    case "integration_fallback":
      return "Available integration";
    default:
      return src.replace(/_/g, " ");
  }
}

function describeHonestVoiceAccent(snap: VoiceSnapshot): string {
  if (snap.voiceProvider !== "deepgram") {
    return `Gemini · ${snap.voiceName || "Aoede"} (en-GB)`;
  }
  const v = (snap.voiceName || "Jess").trim();
  const low = v.toLowerCase();
  if (low === "pandora") return "Deepgram Pandora · en-GB (British)";
  if (low === "draco") return "Deepgram Draco · en-GB (British)";
  if (low === "sienna") return "Deepgram Sienna · en-US (American)";
  return `Deepgram ${v} · en-US (American)`;
}

/**
 * Infer an explicit target app from a task goal/title so stale `last_launched_app`
 * (e.g. "Word") NEVER leaks onto an active "Spotify. Open Spotify." task pill.
 */
export function inferAppFromGoal(goal: string | undefined | null): string | null {
  const low = (goal || "").toLowerCase();
  if (!low) return null;
  if (/\bspotify\b/.test(low)) return "Spotify";
  if (/\b(?:microsoft\s+)?word\b/.test(low)) return "Microsoft Word";
  if (/\b(?:google\s+)?chrome\b/.test(low)) return "Google Chrome";
  if (/\b(?:vs\s*code|visual\s+studio\s+code)\b/.test(low)) return "Visual Studio Code";
  if (/\bdiscord\b/.test(low)) return "Discord";
  if (/\bfirefox\b/.test(low)) return "Mozilla Firefox";
  if (/\bedge\b/.test(low)) return "Microsoft Edge";
  if (/\bnotepad\b/.test(low)) return "Notepad";
  return null;
}

/**
 * Translate internal pipeline labels (e.g. "Analyze request with AOI") into calm,
 * plain-English user copy while preserving exact strings inside the Details drawer.
 */
export function humanizePipelineText(text: string | undefined | null): string {
  const raw = (text || "").trim();
  if (!raw) return "";
  if (/^analy[sz]e\s+request\s+with\s+aoi$/i.test(raw)) return "Thinking through your request";
  if (/^answer:\s*/i.test(raw)) return raw.replace(/^answer:\s*/i, "").trim() || "Working on your request";
  return raw;
}

export interface DerivedStreamView {
  audioStatus: string;
  audioActive: boolean;
  audioHeadline: string;
  audioDetail: string;
  understandingStatus: string;
  understandingActive: boolean;
  understandingHeadline: string;
  understandingDetail: string;
  targetAppLabel: string | null;
  contextSourceLabel: string;
  planningStatus: string;
  planningActive: boolean;
  planningHeadline: string;
  executionStatus: string;
  executionActive: boolean;
  executionTarget: string;
  executionDeviceLabel: string;
  executionScopeLabel: string;
  routingReasonLabel: string;
  executionHeadline: string;
  executionDetail: string;
  dialogueStatus: string;
  dialogueActive: boolean;
  observerStatus: string;
  hasFocusedTask: boolean;
  verificationBadge: { label: string; tone: "ok" | "run" | "warn" | "err" | "muted" };
  voiceAccentLabel: string;
}

export function deriveMultiStreamView(
  voiceSnap: VoiceSnapshot,
  mappedState: NotchInteractionState,
): DerivedStreamView {
  const streams = voiceSnap.streams;
  const isWake = mappedState === "wake_detected";
  const isListening =
    voiceSnap.state === "listening" ||
    voiceSnap.state === "speech_detected" ||
    voiceSnap.state === "transcribing";
  const isSpeaking = voiceSnap.state === "speaking";
  const micHealthy =
    !voiceSnap.globallyMuted &&
    !voiceSnap.privacyPaused &&
    mappedState !== "mic_unavailable" &&
    mappedState !== "recovering_microphone" &&
    mappedState !== "asr_unavailable";

  // Stream A — Audio Perception (never claims Listening unless mic capture is genuinely healthy)
  const audioStatus = !micHealthy
    ? statusLabelFor(mappedState, voiceSnap)
    : isWake
      ? "Wake detected"
      : voiceSnap.partialTranscript && isListening
        ? "Receiving speech"
        : isListening
          ? "Listening"
          : voiceSnap.finalTranscript
            ? "Captured"
            : voiceSnap.wakeOperational
              ? "Armed"
              : "Ready";
  const audioHeadline = !micHealthy
    ? voiceSnap.lastFailureReason || statusLabelFor(mappedState, voiceSnap)
    : isListening && voiceSnap.partialTranscript
      ? `“${voiceSnap.partialTranscript}”`
      : voiceSnap.finalTranscript
        ? `“${voiceSnap.finalTranscript}”`
        : isListening
          ? "Listening for speech…"
          : voiceSnap.wakeOperational
            ? "Say “Hey Friday” or tap Speak"
            : "Tap Speak to start a command";
  const audioDetail = !micHealthy
    ? voiceSnap.deviceUsed || "Check microphone settings"
    : isListening
      ? voiceSnap.preparedIntentLabel ||
        (voiceSnap.micLevel > 0.02 ? "Voice activity detected" : "Microphone active")
      : voiceSnap.confidence != null
        ? `${Math.round(voiceSnap.confidence * 100)}% confidence${voiceSnap.deviceUsed ? ` · ${voiceSnap.deviceUsed.slice(0, 22)}` : ""}`
        : voiceSnap.deviceUsed || "Local wake-word active";

  // Stream B — Understanding (concise interpretation & target provenance — never CoT)
  // Keep active task context strictly separate from unrelated background/previous app launches
  // (e.g. Word open in background MUST NEVER show as `Context: Word` during a Music/Spotify task!).
  const stUnd = streams?.understanding;
  const undMeta = (stUnd?.meta || {}) as Record<string, unknown>;
  const targetObj = (undMeta.target || {}) as Record<string, unknown>;
  const activeTask = voiceSnap.activeTask;
  const taskIsLive = Boolean(activeTask && !TERMINAL_TASK_STATUSES.has(activeTask.status));
  const domainDefaultApp =
    activeTask?.domain === "music" || activeTask?.domain === "media_playback"
      ? "Spotify"
      : activeTask?.domain === "document"
        ? "Microsoft Word"
        : activeTask?.domain === "browser"
          ? "Google Chrome"
          : null;
  const inferredGoalApp = taskIsLive ? inferAppFromGoal(activeTask?.goal) : null;
  const targetAppLabel =
    (taskIsLive && activeTask?.target_app) ||
    inferredGoalApp ||
    (taskIsLive && domainDefaultApp) ||
    (typeof targetObj.target_app === "string" && targetObj.target_app) ||
    activeTask?.target_app ||
    inferAppFromGoal(activeTask?.goal) ||
    domainDefaultApp ||
    voiceSnap.appContext?.task_bound_app ||
    voiceSnap.appContext?.last_launched_app ||
    null;
  const contextSourceLabel = formatContextSource(
    typeof targetObj.context_source === "string"
      ? targetObj.context_source
      : voiceSnap.appContext?.last_launched_app
        ? "previous_app_launch"
        : undefined,
  );
  const understandingActive =
    voiceSnap.state === "understanding" ||
    voiceSnap.state === "clarifying" ||
    stUnd?.status === "awaiting_clarification";
  const understandingStatus =
    voiceSnap.state === "clarifying" || stUnd?.status === "awaiting_clarification"
      ? "Clarifying"
      : voiceSnap.state === "understanding"
        ? "Interpreting"
        : stUnd && stUnd.status !== "idle"
          ? "Resolved"
          : voiceSnap.action
            ? "Resolved"
            : "Standby";
  const understandingHeadline =
    stUnd && stUnd.headline && stUnd.status !== "idle"
      ? stUnd.headline
      : voiceSnap.action?.actionLabel ||
        (voiceSnap.entityContext?.last_media_query
          ? `Media · ${voiceSnap.entityContext.last_media_query}`
          : "Awaiting command");
  const understandingDetail =
    stUnd && stUnd.detail && stUnd.status !== "idle"
      ? stUnd.detail
      : targetAppLabel
        ? `Target: ${targetAppLabel}${contextSourceLabel ? ` (${contextSourceLabel})` : ""}`
        : "Context ready";

  // Stream C — Planning
  const stPlan = streams?.planning;
  const awaitingApproval = Boolean(activeTask?.steps.some((s) => s.status === "awaiting_approval"));
  const planningActive = voiceSnap.state === "thinking" || awaitingApproval;
  const planningStatus = awaitingApproval
    ? "Approval"
    : voiceSnap.state === "thinking"
      ? "Planning"
      : activeTask
        ? `Plan v${activeTask.plan_version}`
        : stPlan && stPlan.status !== "idle"
          ? "Ready"
          : "Idle";
  const planningHeadline =
    activeTask?.goal ||
    (stPlan && stPlan.status !== "idle" ? stPlan.headline : "No active plan");

  // Stream D — Execution (terminal task status always takes precedence so Cancelled + Completed can never coexist!)
  const stExec = streams?.execution;
  const activeTaskIsTerminal = Boolean(activeTask && TERMINAL_TASK_STATUSES.has(activeTask.status));
  const runningStep = activeTaskIsTerminal
    ? undefined
    : activeTask?.steps.find(
        (s) => s.status === "running" || s.status === "started" || s.status === "awaiting_client",
      );
  const failedStep =
    activeTask?.status === "cancelled" || activeTask?.status === "superseded"
      ? undefined
      : activeTask?.steps.find((s) => s.status === "failed" || s.status === "blocked");
  const executionActive = Boolean(
    !activeTaskIsTerminal && (runningStep || voiceSnap.state === "executing"),
  );
  const executionStatus =
    activeTask?.status === "cancelled" || activeTask?.status === "superseded"
      ? "Cancelled"
      : activeTask?.status === "verified"
        ? "Completed"
        : activeTask?.status === "partially_completed"
          ? "Partial"
          : activeTask?.status === "failed" || failedStep || voiceSnap.state === "error"
            ? "Failed"
            : awaitingApproval
              ? "Approval Needed"
              : runningStep?.status === "awaiting_client"
                ? `Waiting for ${activeTask?.target_app || "app"}`
                : executionActive
                  ? "Running"
                  : !activeTask && voiceSnap.action?.verified
                    ? "Completed"
                    : voiceSnap.state === "cancelled"
                      ? "Cancelled"
                      : "Idle";
  const executionTarget =
    activeTask?.target_app ||
    (typeof stExec?.meta?.target_app === "string" ? stExec.meta.target_app : "") ||
    targetAppLabel ||
    "Desktop";
  const executionHeadline =
    runningStep?.title ||
    failedStep?.title ||
    (stExec && stExec.status !== "idle"
      ? stExec.headline
      : voiceSnap.action?.actionLabel || "Ready to execute");
  const executionDetail =
    failedStep?.error ||
    runningStep?.summary ||
    activeTask?.findings_summary ||
    (stExec && stExec.status !== "idle" ? stExec.detail : "");

  // Stream E — Dialogue
  const dialogueActive = isSpeaking || voiceSnap.state === "clarifying";
  const dialogueStatus = isSpeaking
    ? "Speaking"
    : voiceSnap.state === "clarifying"
      ? "Needs input"
      : voiceSnap.state === "interrupted"
        ? "Interrupted"
        : voiceSnap.responseText
          ? "Ready"
          : "Standby";

  // Stream F — Observer
  const stObs = streams?.observer;
  const observerStatus =
    activeTask?.status === "verified"
      ? "Verified"
      : activeTask?.status === "failed"
        ? "Failed"
        : activeTask && !TERMINAL_TASK_STATUSES.has(activeTask.status)
          ? "Observing"
          : stObs && stObs.status !== "idle"
            ? stObs.status
            : "Idle";

  const hasFocusedTask = Boolean(
    activeTask ||
      (voiceSnap.action &&
        (voiceSnap.action.steps?.length ||
          voiceSnap.state === "executing" ||
          voiceSnap.state === "completed" ||
          voiceSnap.state === "awaiting_confirmation" ||
          voiceSnap.state === "error")),
  );

  const musicPlaybackStates = (activeTask?.steps ?? [])
    .map((s) =>
      s.verification_evidence && typeof s.verification_evidence === "object"
        ? String((s.verification_evidence as Record<string, unknown>).playback_state || "")
        : "",
    )
    .filter(Boolean);
  const musicAwaitingSelection = musicPlaybackStates.includes("awaiting_selection");
  const musicPlaybackVerified = musicPlaybackStates.includes("playback_verified");
  const musicDispatchedUnverified =
    (activeTask?.domain === "music" || activeTask?.domain === "media_playback") &&
    !musicPlaybackVerified &&
    (musicPlaybackStates.includes("playback_dispatched") ||
      musicPlaybackStates.includes("playing"));
  const musicCandidatesOnly =
    (activeTask?.domain === "music" || activeTask?.domain === "media_playback") &&
    !musicPlaybackVerified &&
    musicPlaybackStates.includes("candidates_ready");

  const verificationBadge: DerivedStreamView["verificationBadge"] =
    activeTask?.status === "cancelled" || activeTask?.status === "superseded"
      ? { label: "Cancelled", tone: "muted" }
      : activeTask?.status === "verified"
        ? musicDispatchedUnverified
          ? { label: "Unconfirmed", tone: "warn" }
          : { label: "Verified", tone: "ok" }
        : activeTask?.status === "partially_completed"
          ? { label: musicDispatchedUnverified ? "Unconfirmed" : "Partial", tone: "warn" }
          : activeTask?.status === "failed" || failedStep || voiceSnap.state === "error"
            ? { label: "Failed", tone: "err" }
            : musicAwaitingSelection
              ? { label: "Choose version", tone: "warn" }
              : awaitingApproval || voiceSnap.state === "awaiting_confirmation"
                ? { label: "Approval needed", tone: "warn" }
                : runningStep?.status === "awaiting_client"
                  ? { label: `Waiting for ${executionTarget}`, tone: "run" }
                  : executionActive
                    ? { label: "Executing", tone: "run" }
                    : musicDispatchedUnverified
                      ? { label: "Unconfirmed", tone: "warn" }
                      : musicCandidatesOnly
                        ? { label: "Matches found", tone: "muted" }
                        : !activeTask && voiceSnap.action?.verified
                          ? { label: "Verified", tone: "ok" }
                          : voiceSnap.state === "cancelled"
                            ? { label: "Cancelled", tone: "muted" }
                            : { label: "Ready", tone: "muted" };

  const executionDeviceLabel =
    activeTask?.target_device_name ||
    (typeof stExec?.meta?.target_device_name === "string" ? stExec.meta.target_device_name : "") ||
    (activeTask?.target_os === "linux" ? "Fedora Laptop" : "Windows Desktop");
  const isRemoteExec =
    activeTask?.execution_scope === "remote_device" ||
    stExec?.meta?.execution_scope === "remote_device";
  const executionScopeLabel = isRemoteExec ? "Remote execution" : "Local";
  const routingReasonLabel =
    activeTask?.routing_reason ||
    (activeTask?.explicit_device_override
      ? "Explicit override"
      : activeTask?.inherited_from_context
        ? "Inherited affinity"
        : "Originating-device affinity");

  return {
    audioStatus,
    audioActive: micHealthy && (isListening || isWake),
    audioHeadline,
    audioDetail,
    understandingStatus,
    understandingActive,
    understandingHeadline,
    understandingDetail,
    targetAppLabel,
    contextSourceLabel,
    planningStatus,
    planningActive,
    planningHeadline,
    executionStatus,
    executionActive,
    executionTarget,
    executionDeviceLabel,
    executionScopeLabel,
    routingReasonLabel,
    executionHeadline,
    executionDetail,
    dialogueStatus,
    dialogueActive,
    observerStatus,
    hasFocusedTask,
    verificationBadge,
    voiceAccentLabel: describeHonestVoiceAccent(voiceSnap),
  };
}

export const VoiceNotchStage: React.FC<VoiceNotchStageProps> = ({
  voiceSnap,
  mappedState,
  settings,
  onChangeMode,
  onToggleGlobalMute,
  onOpenChat,
  onEndSession,
  onEmergencyCancel,
  onStartListening,
  onStopListening,
  onRetryTts,
  onResumePrivacy,
  onLaunchCandidate,
  onApproveCoordinatorStep,
  onCancelTask,
  onClearTasks,
  onApproveConfirmation,
  onRejectConfirmation,
  onConfirmClarification,
  onSelectOption,
  onOpenSettings,
}) => {
  const [showDiagnostics, setShowDiagnostics] = React.useState(false);

  const view = React.useMemo(
    () => deriveMultiStreamView(voiceSnap, mappedState),
    [voiceSnap, mappedState],
  );

  const isWake = mappedState === "wake_detected";
  const isListening =
    voiceSnap.state === "listening" ||
    voiceSnap.state === "speech_detected" ||
    voiceSnap.state === "transcribing";
  const isSpeaking = voiceSnap.state === "speaking";

  // Never render fake listening waveforms when mic frames are missing or recovering
  const hasRealMicSignal =
    voiceSnap.framesArriving &&
    voiceSnap.recoveryState === "HEALTHY" &&
    voiceSnap.micLevel > 0.005;
  const showReactiveWave = isWake || (isListening && hasRealMicSignal) || isSpeaking;
  const activeLevel = isListening
    ? Math.max(0.08, Math.min(1, voiceSnap.micLevel))
    : isWake
      ? 0.52
      : isSpeaking
        ? 0.42
        : 0;

  const taskSteps = voiceSnap.activeTask?.steps ?? [];
  const legacySteps = taskSteps.length === 0 ? (voiceSnap.action?.steps ?? []) : [];
  const awaitingApprovalSteps = taskSteps.filter((s) => s.status === "awaiting_approval");
  const hasPosConfirmation =
    voiceSnap.state === "awaiting_confirmation" &&
    awaitingApprovalSteps.length === 0 &&
    Boolean(voiceSnap.action?.pendingConfirmation);
  const selectableOptions = (voiceSnap.pendingOptions ?? []).slice(0, 4);

  const timelineTasks: CoordinatorTaskPlan[] = React.useMemo(() => {
    const live: CoordinatorTaskPlan[] = [];
    const recent: CoordinatorTaskPlan[] = [];
    const seen = new Set<string>();
    for (const t of [...(voiceSnap.activeTasks ?? []), ...(voiceSnap.recentTasks ?? [])]) {
      if (t && t.task_id && !seen.has(t.task_id)) {
        seen.add(t.task_id);
        if (TERMINAL_TASK_STATUSES.has(t.status)) recent.push(t);
        else live.push(t);
      }
    }
    if (live.length === 0 && recent.length === 0 && voiceSnap.activeTask) {
      if (TERMINAL_TASK_STATUSES.has(voiceSnap.activeTask.status)) recent.push(voiceSnap.activeTask);
      else live.push(voiceSnap.activeTask);
    }
    // Keep live tasks front-and-center; cap muted historical/cancelled chips so they never crowd active work
    return [...live, ...recent.slice(0, live.length > 0 ? 1 : 2)].slice(0, 3);
  }, [voiceSnap.activeTasks, voiceSnap.recentTasks, voiceSnap.activeTask]);

  const activeTaskIsLive = Boolean(
    voiceSnap.activeTask && !TERMINAL_TASK_STATUSES.has(voiceSnap.activeTask.status),
  );

  // Suppress generic filler text and internal pipeline labels so the user sees crisp human signal
  const fridayDisplayText = voiceSnap.errorText
    ? voiceSnap.errorText
    : isWake
      ? voiceSnap.wakeAckText || voiceSnap.responseText || "I'm listening."
      : humanizePipelineText(voiceSnap.responseText) ||
        (view.hasFocusedTask ? humanizePipelineText(view.executionHeadline) : "Ready whenever you are.");

  return (
    <div className="fd-voice-stage fd-ms-workspace" data-voice-state={mappedState}>
      {/* 1. Top Control Bar: Status, Active Context, Mode & Session Controls */}
      <div className="fd-ms-header">
        <div className="fd-row-gap" style={{ gap: 6, minWidth: 0 }}>
          <span className={`fd-ms-status-pill state-${voiceSnap.state}`}>
            <span className="fd-ms-status-dot" aria-hidden="true" />
            {statusLabelFor(mappedState, voiceSnap)}
          </span>

          {showReactiveWave && (
            <div
              className={`fd-voice-wave${isSpeaking ? " speaking" : ""}${isWake ? " wake" : ""}`}
              aria-hidden="true"
            >
              {WAVE_WEIGHTS.map((w, idx) => {
                const h = Math.max(3, Math.round(3 + activeLevel * 11 * w));
                return <span key={idx} style={{ height: `${h}px` }} />;
              })}
            </div>
          )}

          {view.targetAppLabel && (
            <span
              className="fd-ms-context-pill"
              title={`Active app context: ${view.targetAppLabel}${view.contextSourceLabel ? ` (${view.contextSourceLabel})` : ""}`}
            >
              Context: <strong>{view.targetAppLabel}</strong>
            </span>
          )}

          {voiceSnap.fullDuplexActive && (
            <span className="fd-ms-meta-pill" title="Microphone remains hot while Friday responds">
              <span className="fd-ms-dot tone-ok" aria-hidden="true" />
              Mic live
            </span>
          )}

          {voiceSnap.activeTask?.no_modify_constraint && (
            <span className="fd-ms-meta-pill">Read-only</span>
          )}
        </div>

        <div className="fd-row-gap" style={{ gap: 4, flexShrink: 0 }}>
          <button
            type="button"
            className="fd-ms-detail-toggle"
            onClick={() =>
              void desktopBridge.openDesktopWorkspace({
                mode: "observe",
                targetKind: "monitor",
                targetId: "primary",
              })
            }
            title="Open live multi-monitor desktop preview (independent of Notch & mic)"
          >
            <Monitor size={10} />
            <span>Live</span>
          </button>

          <button
            type="button"
            className={`fd-ms-detail-toggle ${showDiagnostics ? "active" : ""}`}
            onClick={() => setShowDiagnostics((v) => !v)}
            title="Show or hide technical execution diagnostics"
          >
            <span>Details</span>
            {showDiagnostics ? <ChevronUp size={10} /> : <ChevronDown size={10} />}
          </button>

          <div
            className="fd-voice-mode-toggle"
            role="radiogroup"
            aria-label="Voice interaction mode"
            onClick={(e) => e.stopPropagation()}
          >
            <button
              type="button"
              role="radio"
              aria-checked={voiceSnap.voiceMode === "command"}
              className={`fd-voice-mode-btn ${voiceSnap.voiceMode === "command" ? "active" : ""}`}
              onClick={(e) => {
                e.stopPropagation();
                onChangeMode("command");
              }}
              title="Fast voice commands and desktop actions (preserves active session)"
            >
              Cmd
            </button>
            <button
              type="button"
              role="radio"
              aria-checked={voiceSnap.voiceMode === "conversation"}
              className={`fd-voice-mode-btn ${voiceSnap.voiceMode === "conversation" ? "active" : ""}`}
              onClick={(e) => {
                e.stopPropagation();
                onChangeMode("conversation");
              }}
              title="Natural continuous conversation (preserves active session)"
            >
              Chat
            </button>
          </div>

          <button
            type="button"
            className={`fd-icon-btn ${voiceSnap.globallyMuted ? "active" : ""}`}
            onClick={onToggleGlobalMute}
            title={voiceSnap.globallyMuted ? "Unmute microphone" : "Mute microphone"}
            aria-label={voiceSnap.globallyMuted ? "Unmute microphone" : "Mute microphone"}
          >
            {voiceSnap.globallyMuted ? <MicOff size={12} /> : <Mic size={12} />}
          </button>

          <button
            type="button"
            className="fd-icon-btn"
            onClick={onOpenChat}
            title="Open Chat (keeps running tasks alive)"
            aria-label="Open Chat"
          >
            <MessageSquare size={12} />
          </button>

          <button
            type="button"
            className="fd-icon-btn fd-ms-stop-btn"
            onClick={onEmergencyCancel}
            title="Stop active speech or task (Esc×2)"
            aria-label="Stop"
          >
            <Square size={10} fill="currentColor" />
          </button>

          {onEndSession && (
            <button
              type="button"
              className="fd-icon-btn"
              onClick={onEndSession}
              title="Close voice workspace"
              aria-label="End voice session"
            >
              <X size={12} />
            </button>
          )}
        </div>
      </div>

      {/* Privacy / Pause Banner when needed */}
      {voiceSnap.privacyPaused && (
        <div className="fd-ms-banner">
          <span>
            Wake listening paused during{" "}
            {voiceSnap.privacyPauseReason === "discord_voice" ? "Discord Voice" : "Game Mode"}.
          </span>
          <button type="button" className="fd-voice-option-pill" onClick={onResumePrivacy}>
            Resume anyway
          </button>
        </div>
      )}

      {/* 2. Compact Conversation Strip: Live Transcript (Left) + Friday Dialogue (Right) */}
      <div className="fd-ms-conv-strip">
        <section
          className={`fd-ms-card ${view.audioActive ? "is-active" : ""}`}
          aria-label="Live Transcript"
        >
          <div className="fd-ms-card-head">
            <span className="fd-ms-card-title">
              <span className="fd-ms-dot tone-audio" aria-hidden="true" />
              <Mic size={10} />
              <span>YOU</span>
            </span>
            <span className="fd-ms-card-state">{view.audioStatus}</span>
          </div>
          <p className="fd-ms-card-primary" title={view.audioHeadline}>
            {isListening && voiceSnap.partialTranscript ? (
              <>
                “{voiceSnap.stableTranscript}
                {voiceSnap.stableTranscript && voiceSnap.provisionalTranscript ? " " : ""}
                {voiceSnap.provisionalTranscript && (
                  <span className="fd-ms-provisional">{voiceSnap.provisionalTranscript}</span>
                )}
                ”
              </>
            ) : (
              view.audioHeadline
            )}
          </p>
          <div className="fd-ms-card-sub-row">
            {voiceSnap.correctionFeedback ? (
              <span className="fd-ms-corr-inline">
                {voiceSnap.correctionFeedback.raw} → {voiceSnap.correctionFeedback.resolved}
              </span>
            ) : (
              <span className="fd-ms-card-sub">{view.audioDetail}</span>
            )}
          </div>
        </section>

        <section
          className={`fd-ms-card ${view.dialogueActive ? "is-active" : ""}`}
          aria-label="Friday Response"
        >
          <div className="fd-ms-card-head">
            <span className="fd-ms-card-title">
              <span className="fd-ms-dot tone-dialogue" aria-hidden="true" />
              <MessageCircle size={10} />
              <span>FRIDAY</span>
            </span>
            <span className="fd-ms-card-state">{view.dialogueStatus}</span>
          </div>
          <p
            className={`fd-ms-card-primary ${voiceSnap.errorText ? "is-err" : ""}`}
            title={fridayDisplayText}
          >
            {fridayDisplayText}
          </p>
          <div className="fd-ms-inline-actions">
            {selectableOptions.map((opt) => (
              <button
                key={opt}
                type="button"
                className="fd-ms-mini-btn"
                onClick={() => onSelectOption(opt)}
              >
                {opt}
              </button>
            ))}
            {voiceSnap.action?.candidates &&
              voiceSnap.action.candidates.length > 0 &&
              voiceSnap.action.candidates.slice(0, 2).map((cand) => (
                <button
                  key={cand.id}
                  type="button"
                  className="fd-ms-mini-btn"
                  onClick={() => onLaunchCandidate(cand.displayName)}
                >
                  Open {cand.displayName}
                </button>
              ))}
            {voiceSnap.errorText &&
              (!voiceSnap.action?.candidates || voiceSnap.action.candidates.length === 0) && (
                <>
                  <button type="button" className="fd-ms-mini-btn" onClick={onStartListening}>
                    <RotateCcw size={9} /> Retry
                  </button>
                  {(mappedState === "mic_unavailable" || mappedState === "asr_unavailable") && (
                    <button type="button" className="fd-ms-mini-btn" onClick={onOpenSettings}>
                      <Settings size={9} /> Audio
                    </button>
                  )}
                </>
              )}
            {voiceSnap.state === "clarifying" &&
              voiceSnap.finalTranscript &&
              selectableOptions.length === 0 && (
                <button
                  type="button"
                  className="fd-ms-mini-btn approve"
                  onClick={onConfirmClarification}
                >
                  Confirm
                </button>
              )}
            {voiceSnap.ttsError && voiceSnap.canRetryTts && (
              <button type="button" className="fd-ms-mini-btn" onClick={onRetryTts}>
                Retry Voice
              </button>
            )}
          </div>
        </section>
      </div>

      {/* 3. Prominent Task-Focused Execution Area (Progressive: shows full plan only when active/completed) */}
      {view.hasFocusedTask ? (
        <section
          className={`fd-ms-focus-card ${view.executionActive || view.planningActive ? "is-active" : ""}`}
          aria-label="Task Execution"
        >
          <div className="fd-ms-focus-head">
            <div className="fd-row-gap" style={{ gap: 6, minWidth: 0 }}>
              {view.executionTarget.toLowerCase() !== view.executionDeviceLabel.toLowerCase() && (
                <span className="fd-ms-target-tag">{view.executionTarget}</span>
              )}
              <span
                className="fd-ms-device-tag"
                title={`Execution device: ${view.executionDeviceLabel} (${view.executionScopeLabel} · ${view.routingReasonLabel})`}
              >
                {view.executionDeviceLabel}
                {view.executionScopeLabel === "Remote execution" ? " · Remote" : ""}
              </span>
              <span className="fd-ms-focus-title" title={humanizePipelineText(view.planningHeadline)}>
                {humanizePipelineText(voiceSnap.activeTask?.goal || voiceSnap.action?.actionLabel || view.executionHeadline)}
              </span>
            </div>
            <div className="fd-row-gap" style={{ gap: 6, flexShrink: 0 }}>
              {activeTaskIsLive && onCancelTask && voiceSnap.activeTask && (
                <button
                  type="button"
                  className="fd-ms-mini-btn reject"
                  onClick={() => onCancelTask(voiceSnap.activeTask!.task_id)}
                >
                  Cancel
                </button>
              )}
              <span className={`fd-ms-verify-badge tone-${view.verificationBadge.tone}`}>
                {view.verificationBadge.tone === "ok" && <CheckCircle2 size={10} />}
                <span>{view.verificationBadge.label}</span>
              </span>
              {voiceSnap.activeTask?.created_at_ms && (
                <span className="fd-ms-task-time">
                  {formatElapsed(
                    voiceSnap.activeTask.created_at_ms,
                    voiceSnap.activeTask.completed_at_ms,
                    voiceSnap.activeTask.status,
                  )}
                </span>
              )}
            </div>
          </div>

          <div className="fd-ms-focus-grid">
            {/* Left: Plain-English Plan Steps */}
            <div className="fd-ms-focus-steps">
              <div className="fd-ms-focus-subhead">
                <ListChecks size={10} />
                <span>PLAN</span>
                {voiceSnap.activeTask && (
                  <span className="fd-ms-card-state">v{voiceSnap.activeTask.plan_version}</span>
                )}
              </div>
              {taskSteps.length > 0 ? (
                <div className="fd-ms-steps-list" role="list" aria-label="Plan steps">
                  {taskSteps.slice(0, 3).map((step, idx) => {
                    const icon =
                      step.status === "verified"
                        ? "✓"
                        : step.status === "running" ||
                            step.status === "started" ||
                            step.status === "awaiting_client"
                          ? "◉"
                          : step.status === "awaiting_approval"
                            ? "!"
                            : step.status === "failed" || step.status === "blocked"
                              ? "✕"
                              : step.status === "cancelled" || step.status === "superseded"
                                ? "–"
                                : `${idx + 1}.`;
                    return (
                      <div
                        key={step.step_id}
                        role="listitem"
                        className={`fd-ms-step-row st-${step.status}`}
                        title={step.summary || step.error || step.title}
                      >
                        <span className="fd-ms-step-glyph" aria-hidden="true">
                          {icon}
                        </span>
                        <span className="fd-ms-step-text">{humanizePipelineText(step.title)}</span>
                      </div>
                    );
                  })}
                </div>
              ) : legacySteps.length > 0 ? (
                <div className="fd-ms-steps-list" role="list">
                  {legacySteps.slice(0, 3).map((s, idx) => (
                    <div
                      key={`${s.label}-${idx}`}
                      role="listitem"
                      className={`fd-ms-step-row st-${s.status}`}
                    >
                      <span className="fd-ms-step-glyph">
                        {s.status === "done"
                          ? "✓"
                          : s.status === "running"
                            ? "◉"
                            : s.status === "failed"
                              ? "✕"
                              : `${idx + 1}.`}
                      </span>
                      <span className="fd-ms-step-text">{s.label}</span>
                    </div>
                  ))}
                </div>
              ) : (
                <span className="fd-ms-card-sub">{view.understandingDetail}</span>
              )}
            </div>

            {/* Right: Live Verification Outcome & Inline Controls */}
            <div className="fd-ms-focus-outcome">
              <div className="fd-ms-focus-subhead">
                <Activity size={10} />
                <span>OUTCOME</span>
                <span className="fd-ms-card-state">{view.observerStatus}</span>
              </div>
              <p
                className={`fd-ms-card-primary ${view.verificationBadge.tone === "err" ? "is-err" : ""}`}
                title={view.executionDetail || view.executionHeadline}
              >
                {humanizePipelineText(
                  view.executionDetail ||
                    (view.executionActive
                      ? String(
                          voiceSnap.activeTask?.steps?.find(
                            (s) => s.status === "running" || s.status === "awaiting_client",
                          )?.args?.progress_text ||
                            voiceSnap.activeTask?.steps?.find(
                              (s) => s.status === "running" || s.status === "awaiting_client",
                            )?.title ||
                            `Working in ${view.executionTarget}…`,
                        )
                      : view.executionHeadline),
                )}
              </p>

              <div className="fd-ms-inline-actions" style={{ marginTop: "auto" }}>
                {awaitingApprovalSteps.map((step) => (
                  <React.Fragment key={step.step_id}>
                    <button
                      type="button"
                      className="fd-ms-mini-btn approve"
                      onClick={() => onApproveCoordinatorStep(step.step_id, true)}
                    >
                      Approve
                    </button>
                    <button
                      type="button"
                      className="fd-ms-mini-btn reject"
                      onClick={() => onApproveCoordinatorStep(step.step_id, false)}
                    >
                      Skip
                    </button>
                  </React.Fragment>
                ))}
                {hasPosConfirmation && (
                  <>
                    <button
                      type="button"
                      className="fd-ms-mini-btn approve"
                      onClick={onApproveConfirmation}
                    >
                      Approve
                    </button>
                    <button
                      type="button"
                      className="fd-ms-mini-btn reject"
                      onClick={onRejectConfirmation}
                    >
                      Cancel
                    </button>
                  </>
                )}
              </div>
            </div>
          </div>
        </section>
      ) : (
        <section className="fd-ms-ready-card" aria-label="Voice Ready">
          <div className="fd-row-gap" style={{ gap: 8, minWidth: 0 }}>
            <span className="fd-ms-dot tone-audio" aria-hidden="true" />
            <span className="fd-ms-ready-title">
              {view.targetAppLabel
                ? `${view.targetAppLabel} is in context`
                : "Ready for voice commands"}
            </span>
          </div>
          <span className="fd-ms-card-sub">
            {view.targetAppLabel === "Spotify"
              ? "Try “Play Alkaleri”, “Pause”, or “Skip”"
              : view.targetAppLabel === "Microsoft Word"
                ? "Try “Write …” or “Save the document”"
                : view.targetAppLabel === "Google Chrome"
                  ? "Try “Search for React documentation” or “Summarize this page”"
                  : "Try “Open Spotify”, “Open Word and write …”, or “Check my PC”"}
          </span>
        </section>
      )}

      {/* 4. On-Demand Technical Diagnostics Drawer (off by default, never squeezes workspace) */}
      {showDiagnostics && (
        <div
          className="fd-ms-diag-bar"
          aria-label="Technical diagnostics"
          title={voiceSnap.activeTask?.trace_id ? `Trace: ${voiceSnap.activeTask.trace_id}` : undefined}
        >
          <span>
            Target:{" "}
            <strong>
              {view.executionDeviceLabel}
              {voiceSnap.activeTask?.origin_device_name &&
              voiceSnap.activeTask.origin_device_name !== view.executionDeviceLabel
                ? ` ← ${voiceSnap.activeTask.origin_device_name}`
                : ""}
            </strong>
          </span>
          <span>
            Adapter:{" "}
            <strong>
              {String(
                voiceSnap.activeTask?.selected_adapter ||
                  voiceSnap.streams?.execution?.meta?.adapter ||
                  voiceSnap.action?.capability ||
                  "local",
              )}
            </strong>
          </span>
          <span>
            Reason: <strong>{view.routingReasonLabel}</strong>
          </span>
          <span>
            Mic: <strong>{voiceSnap.recoveryState}</strong>
          </span>
        </div>
      )}

      {/* 5. Persistent Active & Recent Tasks Timeline */}
      {timelineTasks.length > 0 && (
        <section className="fd-ms-timeline" aria-label="Active Tasks Timeline">
          <div className="fd-ms-timeline-head">
            <span className="fd-ms-card-title">
              <span
                className={`fd-ms-dot ${
                  view.observerStatus === "Verified"
                    ? "tone-ok"
                    : view.observerStatus === "Failed"
                      ? "tone-err"
                      : "tone-plan"
                }`}
                aria-hidden="true"
              />
              <Activity size={10} />
              <span>TASKS</span>
            </span>
            <div className="fd-row-gap" style={{ gap: 6 }}>
              <span className="fd-ms-card-state">
                {voiceSnap.activeTasks.length > 0
                  ? `${voiceSnap.activeTasks.length} running`
                  : `${timelineTasks.length} recent`}
              </span>
              {onClearTasks && timelineTasks.length > 0 && (() => {
                const hasLiveTasks = timelineTasks.some((t) => !TERMINAL_TASK_STATUSES.has(t.status));
                const clearLabel = hasLiveTasks ? "Clear all" : "Clear";
                const clearTitle = hasLiveTasks ? "Cancel and clear all tasks" : "Clear finished tasks";
                return (
                  <button
                    type="button"
                    className="fd-ms-action-btn"
                    style={{ padding: "1px 6px", fontSize: 10 }}
                    onClick={onClearTasks}
                    title={clearTitle}
                    aria-label={clearTitle}
                  >
                    {clearLabel}
                  </button>
                );
              })()}
            </div>
          </div>

          <div className="fd-ms-task-strip" role="list">
            {timelineTasks.map((t) => {
              const isLive = !TERMINAL_TASK_STATUSES.has(t.status);
              const tone =
                t.status === "verified"
                  ? "ok"
                  : t.status === "failed"
                    ? "err"
                    : t.status === "cancelled" || t.status === "superseded"
                      ? "muted"
                      : "run";
              return (
                <div
                  key={t.task_id}
                  role="listitem"
                  className={`fd-ms-task-pill tone-${tone}`}
                  title={`${t.goal}${t.findings_summary ? ` — ${t.findings_summary}` : ""}`}
                >
                  <span
                    className={`fd-ms-dot tone-${
                      tone === "run" ? "plan" : tone === "muted" ? "dialogue" : tone
                    }`}
                  />
                  <span
                    className="fd-ms-task-goal"
                    style={
                      t.status === "cancelled" || t.status === "superseded"
                        ? { textDecoration: "line-through", opacity: 0.65 }
                        : undefined
                    }
                  >
                    {t.parent_task_id ? "↳ " : ""}
                    {humanizePipelineText(t.goal)}
                  </span>
                  {t.target_app && <span className="fd-ms-task-app">{t.target_app}</span>}
                  <span className="fd-ms-task-st">
                    {t.status === "verified"
                      ? "Done"
                      : t.status === "partially_completed"
                        ? "Partial"
                        : t.status === "awaiting_approval"
                          ? "Approve"
                          : t.status === "running" || t.status === "started"
                            ? "Running"
                            : t.status === "cancelled"
                              ? "Cancelled"
                              : t.status === "superseded"
                                ? "Replaced"
                                : t.status === "failed"
                                  ? "Failed"
                                  : t.status}
                  </span>
                  {t.created_at_ms && isLive && (
                    <span className="fd-ms-task-time">
                      {formatElapsed(t.created_at_ms, t.completed_at_ms, t.status)}
                    </span>
                  )}
                  {isLive && onCancelTask && (
                    <button
                      type="button"
                      className="fd-ms-task-cancel"
                      onClick={() => onCancelTask(t.task_id)}
                      title={`Cancel ${t.goal}`}
                      aria-label={`Cancel ${t.goal}`}
                    >
                      <X size={9} />
                    </button>
                  )}
                </div>
              );
            })}
          </div>
        </section>
      )}

      {/* 6. Footer Interaction Bar */}
      <div className="fd-ms-footer">
        <span className="fd-ms-foot-meta">
          {voiceSnap.wakeActive
            ? `Wake: “${settings.wakePhrase || "Hey Friday"}” · ${view.voiceAccentLabel}`
            : `${view.voiceAccentLabel}${voiceSnap.lastLatencyMs != null ? ` · ${voiceSnap.lastLatencyMs}ms` : ""}`}
        </span>
        <div className="fd-row-gap" style={{ gap: 6 }}>
          {isListening ? (
            <button
              type="button"
              className="fd-ms-action-btn primary"
              onClick={onStopListening}
              title="Finish current speech turn without stopping background tasks"
            >
              Finish speaking
            </button>
          ) : (
            <button
              type="button"
              className="fd-ms-action-btn primary"
              onClick={onStartListening}
            >
              <Mic size={10} /> Speak
            </button>
          )}
        </div>
      </div>
    </div>
  );
};
