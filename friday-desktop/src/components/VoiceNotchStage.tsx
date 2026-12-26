/**
 * Friday — Multi-Stream Voice Activity Workspace (`VoiceNotchStage.tsx`).
 *
 * Exposes Friday's real concurrent execution streams under one authoritative coordinator:
 * - Stream A: Audio Perception (honest mic/wake/VAD status + live partial/final transcript)
 * - Stream B: Understanding (intent, resolved entities, target app, context source — zero CoT)
 * - Stream E: Dialogue (natural response, speaking/clarifying state, grounded option pills)
 * - Stream C: Planning (active plan steps, version, approval controls)
 * - Stream D: Execution (active app target, adapter, truthful status — zero fake % bars)
 * - Stream F: Active Tasks & Observer Timeline (concurrent tasks, elapsed time, per-task cancel,
 *             and on-demand expandable technical diagnostics)
 *
 * Strict flat solid-color visual grammar: zero neon glows, zero gradients, reduced-motion safe.
 */

import * as React from "react";
import {
  Activity,
  Brain,
  ChevronDown,
  ChevronUp,
  ListChecks,
  MessageCircle,
  MessageSquare,
  Mic,
  MicOff,
  Play,
  RotateCcw,
  Settings,
  Square,
  X,
} from "lucide-react";
import type { DesktopSettings } from "../types";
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
  onEmergencyCancel: () => void;
  onStartListening: () => void;
  onStopListening: () => void;
  onRetryTts: () => void;
  onResumePrivacy: () => void;
  onLaunchCandidate: (name: string) => void;
  onApproveCoordinatorStep: (stepId: string, approved: boolean) => void;
  onCancelTask?: (taskId: string) => void;
  onApproveConfirmation: () => void;
  onRejectConfirmation: () => void;
  onConfirmClarification: () => void;
  onSelectOption: (optionText: string) => void;
  onOpenSettings: () => void;
}

const WAVE_WEIGHTS = [0.42, 0.78, 1.0, 0.84, 0.94, 0.66, 0.44];
const TERMINAL_TASK_STATUSES = new Set(["verified", "failed", "cancelled", "superseded"]);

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
    case "interrupted":
      return "Listening";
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

function formatElapsed(createdAtMs?: number, completedAtMs?: number | null): string {
  if (!createdAtMs) return "";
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
  executionHeadline: string;
  executionDetail: string;
  dialogueStatus: string;
  dialogueActive: boolean;
  observerStatus: string;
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

  // Stream A — Audio Perception (never shows Listening unless mic capture is genuinely healthy)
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
              : "Standby";
  const audioHeadline = !micHealthy
    ? voiceSnap.lastFailureReason || statusLabelFor(mappedState, voiceSnap)
    : isListening && voiceSnap.partialTranscript
      ? `“${voiceSnap.partialTranscript}”`
      : voiceSnap.finalTranscript
        ? `“${voiceSnap.finalTranscript}”`
        : isListening
          ? "Listening for speech…"
          : voiceSnap.wakeOperational
            ? "Waiting for wake phrase"
            : "Ready for Push-to-Talk";
  const audioDetail = !micHealthy
    ? voiceSnap.deviceUsed || "Check microphone settings"
    : isListening
      ? voiceSnap.preparedIntentLabel ||
        (voiceSnap.micLevel > 0.02 ? "Voice activity detected" : "Microphone active")
      : voiceSnap.confidence != null
        ? `${Math.round(voiceSnap.confidence * 100)}% confidence${voiceSnap.deviceUsed ? ` · ${voiceSnap.deviceUsed.slice(0, 22)}` : ""}`
        : voiceSnap.deviceUsed || "Local wake-word ready";

  // Stream B — Understanding (concise interpretation & target provenance — never CoT)
  const stUnd = streams?.understanding;
  const undMeta = (stUnd?.meta || {}) as Record<string, unknown>;
  const targetObj = (undMeta.target || {}) as Record<string, unknown>;
  const targetAppLabel =
    (typeof targetObj.target_app === "string" && targetObj.target_app) ||
    voiceSnap.activeTask?.target_app ||
    voiceSnap.appContext?.last_launched_app ||
    voiceSnap.appContext?.task_bound_app ||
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
      : voiceSnap.action?.actionLabel || (voiceSnap.entityContext?.last_media_query ? `Media · ${voiceSnap.entityContext.last_media_query}` : "Awaiting command");
  const understandingDetail =
    stUnd && stUnd.detail && stUnd.status !== "idle"
      ? stUnd.detail
      : targetAppLabel
        ? `Target: ${targetAppLabel}${contextSourceLabel ? ` (${contextSourceLabel})` : ""}`
        : "Context ready";

  // Stream C — Planning
  const stPlan = streams?.planning;
  const activeTask = voiceSnap.activeTask;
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

  // Stream D — Execution
  const stExec = streams?.execution;
  const runningStep = activeTask?.steps.find(
    (s) => s.status === "running" || s.status === "started" || s.status === "awaiting_client",
  );
  const failedStep = activeTask?.steps.find((s) => s.status === "failed" || s.status === "blocked");
  const executionActive = Boolean(runningStep || voiceSnap.state === "executing");
  const executionStatus = failedStep || voiceSnap.state === "error"
    ? "Failed"
    : runningStep?.status === "awaiting_client"
      ? `Waiting for ${activeTask?.target_app || "app"}`
      : executionActive
        ? "Running"
        : activeTask?.status === "verified" || voiceSnap.action?.verified
          ? "Completed"
          : activeTask?.status === "cancelled" || voiceSnap.state === "cancelled"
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
    (stExec && stExec.status !== "idle" ? stExec.headline : voiceSnap.action?.actionLabel || "Ready to execute");
  const executionDetail =
    failedStep?.error ||
    runningStep?.summary ||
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
    executionHeadline,
    executionDetail,
    dialogueStatus,
    dialogueActive,
    observerStatus,
  };
}

export const VoiceNotchStage: React.FC<VoiceNotchStageProps> = ({
  voiceSnap,
  mappedState,
  settings,
  onChangeMode,
  onToggleGlobalMute,
  onOpenChat,
  onEmergencyCancel,
  onStartListening,
  onStopListening,
  onRetryTts,
  onResumePrivacy,
  onLaunchCandidate,
  onApproveCoordinatorStep,
  onCancelTask,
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
    const merged: CoordinatorTaskPlan[] = [];
    const seen = new Set<string>();
    for (const t of [...(voiceSnap.activeTasks ?? []), ...(voiceSnap.recentTasks ?? [])]) {
      if (t && t.task_id && !seen.has(t.task_id)) {
        seen.add(t.task_id);
        merged.push(t);
      }
    }
    if (merged.length === 0 && voiceSnap.activeTask) {
      merged.push(voiceSnap.activeTask);
    }
    return merged.slice(0, 3);
  }, [voiceSnap.activeTasks, voiceSnap.recentTasks, voiceSnap.activeTask]);

  const providerLabel =
    voiceSnap.voiceProvider === "deepgram"
      ? `Deepgram · ${voiceSnap.voiceName || "Jess"}`
      : `Gemini · ${voiceSnap.voiceName || "Aoede"}`;

  return (
    <div className="fd-voice-stage fd-ms-workspace fade-in" data-voice-state={mappedState}>
      {/* Top Bar: Overall Conversation Status, Active App Context Pill & Controls */}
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
              title="Fast voice commands and desktop actions"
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
              title="Natural continuous conversation"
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

          <button type="button" className="fd-icon-btn" onClick={onOpenChat} title="Open Chat">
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
        </div>
      </div>

      {/* Privacy / Error Banner when needed */}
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

      {/* Row 1: Audio Perception · Understanding · Dialogue */}
      <div className="fd-ms-row-top">
        {/* Stream A — Audio Perception */}
        <section className={`fd-ms-card ${view.audioActive ? "is-active" : ""}`} aria-label="Audio Perception">
          <div className="fd-ms-card-head">
            <span className="fd-ms-card-title">
              <span className="fd-ms-dot tone-audio" aria-hidden="true" />
              <Mic size={10} />
              <span>AUDIO</span>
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
          <span className="fd-ms-card-sub">{view.audioDetail}</span>
        </section>

        {/* Stream B — Understanding */}
        <section className={`fd-ms-card ${view.understandingActive ? "is-active" : ""}`} aria-label="Understanding">
          <div className="fd-ms-card-head">
            <span className="fd-ms-card-title">
              <span className="fd-ms-dot tone-understand" aria-hidden="true" />
              <Brain size={10} />
              <span>UNDERSTANDING</span>
            </span>
            <span className="fd-ms-card-state">{view.understandingStatus}</span>
          </div>
          <p className="fd-ms-card-primary" title={view.understandingHeadline}>
            {view.understandingHeadline}
          </p>
          <div className="fd-ms-card-sub-row">
            {voiceSnap.correctionFeedback ? (
              <span className="fd-ms-corr-inline">
                {voiceSnap.correctionFeedback.raw} → {voiceSnap.correctionFeedback.resolved}
              </span>
            ) : (
              <span className="fd-ms-card-sub">{view.understandingDetail}</span>
            )}
          </div>
        </section>

        {/* Stream E — Dialogue & Response */}
        <section className={`fd-ms-card ${view.dialogueActive ? "is-active" : ""}`} aria-label="Dialogue">
          <div className="fd-ms-card-head">
            <span className="fd-ms-card-title">
              <span className="fd-ms-dot tone-dialogue" aria-hidden="true" />
              <MessageCircle size={10} />
              <span>FRIDAY</span>
            </span>
            <span className="fd-ms-card-state">{view.dialogueStatus}</span>
          </div>
          {voiceSnap.errorText ? (
            <p className="fd-ms-card-primary is-err" title={voiceSnap.errorText}>
              {voiceSnap.errorText}
            </p>
          ) : (
            <p className="fd-ms-card-primary" title={voiceSnap.responseText || voiceSnap.wakeAckText || ""}>
              {isWake
                ? voiceSnap.wakeAckText || voiceSnap.responseText || "I'm listening."
                : voiceSnap.responseText || "Ready whenever you are."}
            </p>
          )}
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
            {voiceSnap.action?.candidates && voiceSnap.action.candidates.length > 0 &&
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
            {voiceSnap.errorText && (!voiceSnap.action?.candidates || voiceSnap.action.candidates.length === 0) && (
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
            {voiceSnap.state === "clarifying" && voiceSnap.finalTranscript && selectableOptions.length === 0 && (
              <button type="button" className="fd-ms-mini-btn approve" onClick={onConfirmClarification}>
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

      {/* Row 2: Planning · Execution */}
      <div className="fd-ms-row-mid">
        {/* Stream C — Planning */}
        <section className={`fd-ms-card ${view.planningActive ? "is-active" : ""}`} aria-label="Planning">
          <div className="fd-ms-card-head">
            <span className="fd-ms-card-title">
              <span className="fd-ms-dot tone-plan" aria-hidden="true" />
              <ListChecks size={10} />
              <span>PLANNING</span>
            </span>
            <span className="fd-ms-card-state">{view.planningStatus}</span>
          </div>

          {taskSteps.length > 0 ? (
            <div className="fd-ms-steps-list" role="list" aria-label="Plan steps">
              {taskSteps.slice(0, 3).map((step, idx) => {
                const icon =
                  step.status === "verified"
                    ? "✓"
                    : step.status === "running" || step.status === "started" || step.status === "awaiting_client"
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
                    <span className="fd-ms-step-glyph" aria-hidden="true">{icon}</span>
                    <span className="fd-ms-step-text">{step.title}</span>
                  </div>
                );
              })}
            </div>
          ) : legacySteps.length > 0 ? (
            <div className="fd-ms-steps-list" role="list">
              {legacySteps.slice(0, 3).map((s, idx) => (
                <div key={`${s.label}-${idx}`} role="listitem" className={`fd-ms-step-row st-${s.status}`}>
                  <span className="fd-ms-step-glyph">
                    {s.status === "done" ? "✓" : s.status === "running" ? "◉" : s.status === "failed" ? "✕" : `${idx + 1}.`}
                  </span>
                  <span className="fd-ms-step-text">{s.label}</span>
                </div>
              ))}
            </div>
          ) : (
            <p className="fd-ms-card-sub">{view.planningHeadline}</p>
          )}

          {(awaitingApprovalSteps.length > 0 || hasPosConfirmation) && (
            <div className="fd-ms-inline-actions" style={{ marginTop: 4 }}>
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
                  <button type="button" className="fd-ms-mini-btn approve" onClick={onApproveConfirmation}>
                    Approve
                  </button>
                  <button type="button" className="fd-ms-mini-btn reject" onClick={onRejectConfirmation}>
                    Cancel
                  </button>
                </>
              )}
            </div>
          )}
        </section>

        {/* Stream D — Execution */}
        <section className={`fd-ms-card ${view.executionActive ? "is-active" : ""}`} aria-label="Execution">
          <div className="fd-ms-card-head">
            <span className="fd-ms-card-title">
              <span className="fd-ms-dot tone-exec" aria-hidden="true" />
              <Play size={10} />
              <span>EXECUTION</span>
            </span>
            <span className="fd-ms-card-state">{view.executionStatus}</span>
          </div>
          <p className="fd-ms-card-primary" title={view.executionHeadline}>
            <span className="fd-ms-target-tag">{view.executionTarget}</span>{" "}
            {view.executionHeadline}
          </p>
          <span className="fd-ms-card-sub" title={view.executionDetail}>
            {view.executionDetail ||
              (view.executionActive ? `Waiting for ${view.executionTarget}…` : "No operation running")}
          </span>
        </section>
      </div>

      {/* Optional Expandable Technical Diagnostics Bar (off by default, never squeezes cards) */}
      {showDiagnostics && (
        <div className="fd-ms-diag-bar" aria-label="Technical diagnostics">
          <span>
            Adapter: <strong>{String(voiceSnap.streams?.execution?.meta?.adapter || voiceSnap.action?.capability || "local")}</strong>
          </span>
          <span>
            Target: <strong>{view.executionTarget}</strong>
            {view.contextSourceLabel ? ` (${view.contextSourceLabel})` : ""}
          </span>
          <span>
            Mic: <strong>{voiceSnap.recoveryState}</strong> · {voiceSnap.framesArriving ? "frames ok" : "no frames"}
          </span>
          {voiceSnap.lastLatencyMs != null && <span>Turn: <strong>{voiceSnap.lastLatencyMs}ms</strong></span>}
        </div>
      )}

      {/* Row 3: Stream F — Active Tasks & Observation Timeline */}
      <section className="fd-ms-timeline" aria-label="Active Tasks and Observer">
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
            <span>ACTIVE TASKS & OBSERVER</span>
          </span>
          <span className="fd-ms-card-state">
            {voiceSnap.activeTasks.length > 0
              ? `${voiceSnap.activeTasks.length} running`
              : timelineTasks.length > 0
                ? `${timelineTasks.length} recent`
                : "Idle"}
          </span>
        </div>

        {timelineTasks.length > 0 ? (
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
                  <span className={`fd-ms-dot tone-${tone === "run" ? "plan" : tone === "muted" ? "dialogue" : tone}`} />
                  <span className="fd-ms-task-goal">
                    {t.parent_task_id ? "↳ " : ""}
                    {t.goal}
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
                            : t.status}
                  </span>
                  {t.created_at_ms && (
                    <span className="fd-ms-task-time">{formatElapsed(t.created_at_ms, t.completed_at_ms)}</span>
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
        ) : (
          <span className="fd-ms-card-sub">No active or recent tasks in this session.</span>
        )}
      </section>

      {/* Footer Interaction Bar */}
      <div className="fd-ms-footer">
        <span className="fd-ms-foot-meta">
          {voiceSnap.wakeActive
            ? `Wake: “${settings.wakePhrase || "Hey Friday"}” · ${providerLabel}`
            : `${providerLabel}${voiceSnap.lastLatencyMs != null ? ` · ${voiceSnap.lastLatencyMs}ms` : ""}`}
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
