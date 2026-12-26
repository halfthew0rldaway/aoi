/**
 * Friday — Dedicated Voice Notch Presentation Stream (`VoiceNotchStage.tsx`).
 *
 * Pure state-driven visual renderer for Friday's voice & conversational lifecycle:
 * - A. Wake-word acknowledgement pulse & compact waveform
 * - B. Real-amplitude reactive listening waveform + stabilized partial transcript
 * - C. Concise understanding & resolved entity/slot chips (zero internal CoT)
 * - D. Structured task planning & parallel execution step tracker
 * - E. Visually prominent follow-up questions with real grounded option buttons
 * - F. Verified completion outcomes (never claims unverified playback)
 * - G. Actionable error states with recovery controls
 *
 * Strictly preserves Friday Desktop's calm dark neutral aesthetic (no neon gradients,
 * no glassmorphism, reduced-motion aware, zero layout jumping).
 */

import * as React from "react";
import { MessageSquare, Mic, MicOff, RotateCcw, Settings, Square } from "lucide-react";
import type { DesktopSettings } from "../types";
import type { NotchInteractionState } from "../lib/miniskydiveAdapter";
import type { VoiceSnapshot } from "../lib/voiceController";
import type { VoiceCaptureMode } from "../lib/audioPipeline";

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
  onApproveConfirmation: () => void;
  onRejectConfirmation: () => void;
  onConfirmClarification: () => void;
  onSelectOption: (optionText: string) => void;
  onOpenSettings: () => void;
}

const WAVE_WEIGHTS = [0.42, 0.74, 1.0, 0.86, 0.96, 0.68, 0.46];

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
      return "Listening";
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
      return snap.activeTask ? `Working · v${snap.activeTask.plan_version}` : "Executing";
    case "observing_verifying":
      return "Verifying";
    case "speaking":
      return "Speaking";
    case "interrupted":
      return "Listening";
    case "completed":
      return "Verified";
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

function buildSlotChips(snap: VoiceSnapshot): string[] {
  const chips: string[] = [];
  const ss = snap.slotState;
  if (!ss) return chips;
  if (ss.active_domain) {
    const label =
      ss.active_domain === "music"
        ? "Music"
        : ss.active_domain === "app_launch"
          ? "Open App"
          : ss.active_domain === "browser_search"
            ? "Browser"
            : ss.active_domain;
    chips.push(label);
  }
  const s = ss.slots || {};
  if (typeof s.platform === "string" && s.platform) chips.push(s.platform);
  if (typeof s.artist === "string" && s.artist) chips.push(s.artist);
  if (typeof s.track === "string" && s.track) chips.push(s.track);
  if (typeof s.target === "string" && s.target) chips.push(s.target);
  if (typeof s.duration_min_sec === "number" && s.duration_min_sec > 0) {
    chips.push(`> ${Math.round(s.duration_min_sec / 60)}m`);
  }
  if (typeof s.playback_preference === "string" && s.playback_preference) {
    chips.push(s.playback_preference === "playlist" ? "Playlist" : "Track");
  }
  if (ss.awaiting_continuation && ss.missing_slots.length > 0) {
    const miss = ss.missing_slots[0].replace(/_/g, " ");
    chips.push(`Waiting: ${miss}`);
  }
  return chips.slice(0, 5);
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
  onApproveConfirmation,
  onRejectConfirmation,
  onConfirmClarification,
  onSelectOption,
  onOpenSettings,
}) => {
  const isWake = mappedState === "wake_detected";
  const isListening =
    voiceSnap.state === "listening" ||
    voiceSnap.state === "speech_detected" ||
    voiceSnap.state === "transcribing";
  const isSpeaking = voiceSnap.state === "speaking";
  // Never display fake listening waveforms if mic is not delivering live audio frames or is recovering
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

  const slotChips = buildSlotChips(voiceSnap);
  const taskSteps = voiceSnap.activeTask?.steps ?? [];
  const legacySteps = taskSteps.length === 0 ? (voiceSnap.action?.steps ?? []) : [];
  const awaitingApprovalSteps = taskSteps.filter((s) => s.status === "awaiting_approval");
  const hasPosConfirmation =
    voiceSnap.state === "awaiting_confirmation" &&
    awaitingApprovalSteps.length === 0 &&
    Boolean(voiceSnap.action?.pendingConfirmation);
  const selectableOptions = (voiceSnap.pendingOptions ?? []).slice(0, 4);
  const isQuestionProminent =
    Boolean(voiceSnap.responseText) &&
    (voiceSnap.state === "clarifying" ||
      voiceSnap.responseText.trim().endsWith("?") ||
      selectableOptions.length > 0);

  return (
    <div className="fd-voice-stage fade-in" data-voice-state={mappedState}>
      {/* Compact Header Strip */}
      <div className="fd-voice-top">
        <div className="fd-row-gap" style={{ gap: 6, minWidth: 0 }}>
          <span
            className={`fd-voice-badge ${voiceSnap.state}${isWake ? " fd-voice-wake-pulse" : ""}`}
          >
            {statusLabelFor(mappedState, voiceSnap)}
          </span>

          {showReactiveWave && (
            <div
              className={`fd-voice-wave${isSpeaking ? " speaking" : ""}${isWake ? " wake" : ""}`}
              aria-hidden="true"
            >
              {WAVE_WEIGHTS.map((w, idx) => {
                const h = Math.max(3, Math.round(3 + activeLevel * 12 * w));
                return <span key={idx} style={{ height: `${h}px` }} />;
              })}
            </div>
          )}

          {voiceSnap.fullDuplexActive && (
            <span
              className="fd-voice-duplex-pill"
              title="Full-duplex active — microphone stays hot while Friday acknowledges"
            >
              <span className="fd-voice-duplex-dot" aria-hidden="true" />
              Mic live
            </span>
          )}

          {isSpeaking && !voiceSnap.fullDuplexActive && voiceSnap.fullDuplexMode === "degraded_half_duplex" && (
            <span
              className="fd-voice-meta-pill"
              title="Half-duplex mode — listening resumes right after playback"
            >
              Half-duplex
            </span>
          )}

          {voiceSnap.activeTask?.no_modify_constraint && (
            <span className="fd-voice-meta-pill">Read-only</span>
          )}

          <span
            className="fd-voice-meta-pill"
            title={`Provider: ${voiceSnap.voiceProvider} · STT: ${voiceSnap.sttProvider} · TTS: ${voiceSnap.ttsProvider} · Gemini: ${voiceSnap.geminiVoiceStatus}`}
          >
            {voiceSnap.voiceProvider === "deepgram"
              ? `DG · ${voiceSnap.voiceName || "Jess"}`
              : `Gemini · ${voiceSnap.voiceName || "Aoede"}`}
          </span>

          {voiceSnap.lastLatencyMs != null && !isListening && !isWake && (
            <span className="fd-muted" style={{ fontSize: 9.5 }}>
              {voiceSnap.lastLatencyMs}ms
            </span>
          )}
        </div>

        <div className="fd-row-gap" style={{ gap: 4 }}>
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

          <button
            type="button"
            className="fd-icon-btn"
            onClick={onOpenChat}
            title="Open Chat"
          >
            <MessageSquare size={12} />
          </button>

          <button
            type="button"
            className="fd-icon-btn fd-voice-stop-btn"
            onClick={onEmergencyCancel}
            title="Stop (Esc×2)"
          >
            <Square size={10} fill="currentColor" />
          </button>
        </div>
      </div>

      {/* Main Coherent State Body */}
      <div className="fd-voice-body fd-voice-body-col">
        {/* C. Operational Understanding / Resolved Entity Chips + Subtle Phonetic Correction Feedback */}
        {(slotChips.length > 0 || voiceSnap.correctionFeedback) && (
          <div className="fd-voice-entity-chips">
            {voiceSnap.correctionFeedback && (
              <span
                className="fd-voice-correction-chip"
                title={`Contextual resolution (${Math.round(voiceSnap.correctionFeedback.confidence * 100)}%): ${voiceSnap.correctionFeedback.reason}`}
              >
                <span className="fd-voice-corr-raw">{voiceSnap.correctionFeedback.raw}</span>
                <span className="fd-voice-corr-arrow" aria-hidden="true">→</span>
                <span className="fd-voice-corr-resolved">{voiceSnap.correctionFeedback.resolved}</span>
              </span>
            )}
            {slotChips.map((chip, idx) => (
              <span key={`${chip}-${idx}`} className="fd-voice-entity-chip">
                {chip}
              </span>
            ))}
          </div>
        )}

        {/* D. Structured Plan & Execution Tracker */}
        {taskSteps.length > 0 ? (
          <div className="fd-voice-plan-list" role="list" aria-label="Task progress">
            {taskSteps.slice(0, 5).map((step) => {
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
                          : "○";
              const cls =
                step.status === "verified"
                  ? "verified"
                  : step.status === "running" || step.status === "started" || step.status === "awaiting_client"
                    ? "running"
                    : step.status === "awaiting_approval"
                      ? "approval"
                      : step.status === "failed" || step.status === "blocked"
                        ? "failed"
                        : "pending";
              return (
                <div
                  key={step.step_id}
                  role="listitem"
                  className={`fd-voice-plan-row ${cls}`}
                  title={step.summary || step.error || step.title}
                >
                  <span className="fd-voice-plan-icon" aria-hidden="true">
                    {icon}
                  </span>
                  <span className="fd-voice-plan-title">{step.title}</span>
                  {step.status === "verified" && step.summary && (
                    <span className="fd-voice-plan-detail">{step.summary}</span>
                  )}
                </div>
              );
            })}
          </div>
        ) : legacySteps.length > 0 ? (
          <div className="fd-action-steps">
            {legacySteps.map((st, idx) => (
              <span
                key={`${st.label}-${idx}`}
                className={`fd-action-step-chip ${st.status}`}
                title={st.detail || st.label}
              >
                {st.status === "done"
                  ? "✓ "
                  : st.status === "running"
                    ? "◉ "
                    : st.status === "failed"
                      ? "✕ "
                      : "○ "}
                {st.label}
              </span>
            ))}
          </div>
        ) : voiceSnap.action ? (
          <div
            className={`fd-action-bar ${
              voiceSnap.action.verified
                ? "verified"
                : voiceSnap.action.pendingConfirmation
                  ? "pending"
                  : ""
            }`}
          >
            <span>
              {voiceSnap.action.verified ? "✓" : voiceSnap.action.pendingConfirmation ? "!" : "◉"}
            </span>
            <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
              {voiceSnap.action.actionLabel}
            </span>
          </div>
        ) : null}

        {/* Primary Transcript / Dialogue / Error Copy */}
        {voiceSnap.errorText ? (
          <div className="fd-voice-error-box">
            <p className="fd-voice-err">{voiceSnap.errorText}</p>
            <div className="fd-action-steps" style={{ marginTop: 5, marginBottom: 0 }}>
              {voiceSnap.action?.candidates && voiceSnap.action.candidates.length > 0 ? (
                voiceSnap.action.candidates.map((cand) => (
                  <button
                    key={cand.id}
                    type="button"
                    className="fd-voice-option-pill"
                    onClick={() => onLaunchCandidate(cand.displayName)}
                  >
                    Open {cand.displayName}
                  </button>
                ))
              ) : (
                <>
                  <button
                    type="button"
                    className="fd-voice-option-pill"
                    onClick={onStartListening}
                  >
                    <RotateCcw size={10} /> Try again
                  </button>
                  {(mappedState === "mic_unavailable" || mappedState === "asr_unavailable") && (
                    <button
                      type="button"
                      className="fd-voice-option-pill"
                      onClick={onOpenSettings}
                    >
                      <Settings size={10} /> Audio Settings
                    </button>
                  )}
                </>
              )}
            </div>
          </div>
        ) : voiceSnap.privacyPaused ? (
          <div className="fd-row-gap" style={{ justifyContent: "space-between", gap: 8 }}>
            <p className="fd-muted" style={{ fontSize: 11, margin: 0 }}>
              Wake listening paused during{" "}
              {voiceSnap.privacyPauseReason === "discord_voice" ? "Discord Voice" : "Game Mode"}.
              Push-to-Talk stays ready.
            </p>
            <button type="button" className="fd-voice-option-pill" onClick={onResumePrivacy}>
              Resume anyway
            </button>
          </div>
        ) : isWake ? (
          <p className="fd-voice-question">
            {voiceSnap.wakeAckText || voiceSnap.responseText || "I'm listening."}
          </p>
        ) : isListening && voiceSnap.partialTranscript ? (
          <div>
            <p className="fd-voice-transcript">
              “{voiceSnap.stableTranscript}
              {voiceSnap.stableTranscript && voiceSnap.provisionalTranscript ? " " : ""}
              {voiceSnap.provisionalTranscript && (
                <span style={{ opacity: 0.56 }}>{voiceSnap.provisionalTranscript}</span>
              )}
              ”
            </p>
            {voiceSnap.preparedIntentLabel && (
              <p className="fd-muted" style={{ fontSize: 9.5, color: "#93c5fd", margin: "2px 0 0" }}>
                {voiceSnap.preparedIntentLabel}
              </p>
            )}
          </div>
        ) : isQuestionProminent ? (
          <div>
            <p className="fd-voice-question">{voiceSnap.responseText}</p>
            {selectableOptions.length > 0 && (
              <div className="fd-action-steps" style={{ marginTop: 5, marginBottom: 0 }}>
                {selectableOptions.map((opt) => (
                  <button
                    key={opt}
                    type="button"
                    className="fd-voice-option-pill"
                    onClick={() => onSelectOption(opt)}
                  >
                    {opt}
                  </button>
                ))}
              </div>
            )}
          </div>
        ) : voiceSnap.responseText ? (
          <p className="fd-voice-reply">{voiceSnap.responseText}</p>
        ) : isListening ? (
          <p className="fd-voice-reply" style={{ opacity: 0.78 }}>
            I'm listening — go ahead…
          </p>
        ) : (
          <p className="fd-muted" style={{ fontSize: 11, margin: 0 }}>
            Say “Hey Friday” or ask to open an app, play music, or check your PC.
          </p>
        )}

        {/* Approval Controls (Coordinator or Personal OS) */}
        {awaitingApprovalSteps.length > 0 && (
          <div className="fd-action-steps" style={{ marginTop: 4, marginBottom: 0 }}>
            {awaitingApprovalSteps.map((step) => (
              <React.Fragment key={step.step_id}>
                <button
                  type="button"
                  className="fd-voice-option-pill approve"
                  onClick={() => onApproveCoordinatorStep(step.step_id, true)}
                >
                  Approve: {step.title}
                </button>
                <button
                  type="button"
                  className="fd-voice-option-pill reject"
                  onClick={() => onApproveCoordinatorStep(step.step_id, false)}
                >
                  Skip
                </button>
              </React.Fragment>
            ))}
          </div>
        )}

        {hasPosConfirmation && (
          <div className="fd-action-steps" style={{ marginTop: 4, marginBottom: 0 }}>
            <button
              type="button"
              className="fd-voice-option-pill approve"
              onClick={onApproveConfirmation}
            >
              Approve
            </button>
            <button
              type="button"
              className="fd-voice-option-pill reject"
              onClick={onRejectConfirmation}
            >
              Cancel
            </button>
          </div>
        )}

        {voiceSnap.state === "clarifying" && voiceSnap.finalTranscript && selectableOptions.length === 0 && (
          <div className="fd-action-steps" style={{ marginTop: 4, marginBottom: 0 }}>
            <button
              type="button"
              className="fd-voice-option-pill approve"
              onClick={onConfirmClarification}
            >
              Confirm “{voiceSnap.finalTranscript.slice(0, 32)}”
            </button>
          </div>
        )}

        {/* Honest Gemini Aoede TTS Failure Notice (never silent fallback) */}
        {voiceSnap.ttsError && (
          <div className="fd-row-gap" style={{ justifyContent: "space-between", marginTop: 4 }}>
            <span className="fd-muted" style={{ fontSize: 9.5, color: "#fcd34d" }}>
              Voice output unavailable: {voiceSnap.ttsError}
            </span>
            {voiceSnap.canRetryTts && (
              <button type="button" className="fd-voice-option-pill" onClick={onRetryTts}>
                Retry Voice
              </button>
            )}
          </div>
        )}
      </div>

      {/* Footer Action Bar */}
      <div className="fd-voice-foot">
        <span className="fd-muted" style={{ fontSize: 9.5 }}>
          {voiceSnap.wakeActive
            ? `Wake: "${settings.wakePhrase || "Hey Friday"}" · Aoede`
            : "Gemini Aoede · UK"}
        </span>
        <div className="fd-row-gap" style={{ gap: 6 }}>
          {isListening ? (
            <button type="button" className="fd-voice-option-pill" onClick={onStopListening}>
              Finish speaking
            </button>
          ) : (
            <button type="button" className="fd-voice-option-pill" onClick={onStartListening}>
              <Mic size={10} /> Speak
            </button>
          )}
        </div>
      </div>
    </div>
  );
};
