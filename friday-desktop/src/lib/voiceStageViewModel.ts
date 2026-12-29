/**
 * Pure multi-stream view-model derivation and label formatting for `VoiceNotchStage`.
 *
 * Extracted from `VoiceNotchStage.tsx` so state-to-view transformations remain
 * pure, easily testable, and separated from JSX rendering.
 */

import { TERMINAL_TASK_STATUSES } from "./conversationClient";
import type { NotchInteractionState } from "./miniskydiveAdapter";
import type { VoiceSnapshot } from "./voiceSnapshot";

export const WAVE_WEIGHTS = [0.42, 0.78, 1.0, 0.84, 0.94, 0.66, 0.44];

export function statusLabelFor(mapped: NotchInteractionState, snap: VoiceSnapshot): string {
  switch (mapped) {
    case "initializing_mic":
      return "Initializing mic…";
    case "connecting_provider":
      return snap.voiceProvider === "deepgram" ? "Connecting to Deepgram…" : "Connecting voice…";
    case "wake_listening":
      return snap.recoveryState === "DEGRADED" ? "Degraded" : "Ready";
    case "wake_detected":
      return "Hey Friday";
    case "listening":
    case "speech_detected":
      return "Listening";
    case "partial_transcription":
      return "Hearing…";
    case "understanding_intent":
      return snap.state === "clarifying" ? "Awaiting Reply" : "Processing";
    case "awaiting_confirmation":
      return "Approval Needed";
    case "thinking":
      return "Processing";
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
      return "Stopped";
    case "interrupted":
      return snap.voicePhase === "STOPPING" ? "Stopping…" : "Interrupted";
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

export function formatElapsed(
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

export function formatContextSource(src: string | undefined): string {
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

export function describeHonestVoiceAccent(snap: VoiceSnapshot): string {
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
    voiceSnap.state === "initializing_mic" ||
    voiceSnap.state === "connecting_provider";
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

  // Stream D — Execution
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
