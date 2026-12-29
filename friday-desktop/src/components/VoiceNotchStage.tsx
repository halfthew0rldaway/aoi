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
import { TERMINAL_TASK_STATUSES, type CoordinatorTaskPlan } from "../lib/conversationClient";
import {
  WAVE_WEIGHTS,
  deriveMultiStreamView,
  formatElapsed,
  humanizePipelineText,
  statusLabelFor,
} from "../lib/voiceStageViewModel";

export {
  deriveMultiStreamView,
  humanizePipelineText,
  inferAppFromGoal,
  type DerivedStreamView,
} from "../lib/voiceStageViewModel";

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
    voiceSnap.state === "initializing_mic" ||
    voiceSnap.state === "connecting_provider";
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
        ? (voiceSnap.micLevel > 0.01 ? Math.max(0.14, Math.min(1, voiceSnap.micLevel)) : 0.42)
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
                {(() => {
                  const liveCount = voiceSnap.activeTasks.filter((t) => !TERMINAL_TASK_STATUSES.has(t.status)).length;
                  return liveCount > 0 ? `${liveCount} running` : `${timelineTasks.length} recent`;
                })()}
              </span>
              {onClearTasks && timelineTasks.length > 0 && (() => {
                const hasFinishedTasks = timelineTasks.some((t) => TERMINAL_TASK_STATUSES.has(t.status));
                if (!hasFinishedTasks && !voiceSnap.errorText) return null;
                const clearLabel = "Clear";
                const clearTitle = "Clear finished tasks and errors (keeps active tasks & wake listening intact)";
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
