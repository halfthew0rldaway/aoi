/**
 * Friday Voice 2.0 & MiniSkydive — Deterministic Intent Lifecycle, Execution Ledger,
 * Partial Stability Gate, Mid-Speech Correction/Cancellation & 19-State Notch Mapper.
 *
 * Architectural guarantees:
 * - All advanced flags default to FALSE so existing behavior stays intact unless enabled.
 * - Partial transcripts are NEVER authorization for Class B (ambiguous) or Class C (consequential) actions.
 * - Class A (safe, reversible) actions require partial stability (2 consecutive matching partials OR
 *   explicit continuation clause like "open Chrome and search...") before early dispatch.
 * - ExecutionLedger prevents duplicate launches as ASR revises partials, and tracks supersession/cancellation.
 */
import type { VoiceSnapshot, VoiceState } from "./voiceController";

export interface MiniSkydiveDesktopFlags {
  enabled: boolean;
  voiceEnabled: boolean;
  wakewordEnabled: boolean;
  streamingEnabled?: boolean;
  earlyExecutionEnabled?: boolean;
  computerUseEnabled: boolean;
  notchEnabled: boolean;
  nocaExecutionEnabled: boolean;
}

export const DEFAULT_MINISKYDIVE_FLAGS: MiniSkydiveDesktopFlags = {
  enabled: false,
  voiceEnabled: false,
  wakewordEnabled: false,
  streamingEnabled: false,
  earlyExecutionEnabled: false,
  computerUseEnabled: false,
  notchEnabled: false,
  nocaExecutionEnabled: false,
};

export type NotchInteractionState =
  | "idle"
  | "initializing_mic"
  | "connecting_provider"
  | "wake_listening"
  | "wake_detected"
  | "listening"
  | "speech_detected"
  | "partial_transcription"
  | "understanding_intent"
  | "thinking"
  | "executing_action"
  | "observing_verifying"
  | "speaking"
  | "interrupted"
  | "cancelled"
  | "awaiting_confirmation"
  | "completed"
  | "failed"
  | "recovering_microphone"
  | "recovering_wake_detector"
  | "mic_unavailable"
  | "wake_detector_unavailable"
  | "asr_unavailable"
  | "provider_disconnected"
  | "connection_unavailable"
  | "game_mode_paused"
  | "globally_muted";

export type IntentExecutionClass =
  | "A_safe_reversible"
  | "B_ambiguous"
  | "C_consequential";

export type IntentLifecycleState =
  | "detected"
  | "candidate"
  | "stable"
  | "authorized"
  | "executing"
  | "verified"
  | "rejected"
  | "awaiting_clarification"
  | "awaiting_confirmation"
  | "cancelled"
  | "superseded"
  | "failed";

export interface ExecutionLedgerEntry {
  sessionId: string;
  intentId: string;
  transcriptRevision: number;
  actionId: string;
  executionClass: IntentExecutionClass;
  canonicalKey: string;
  verb: SpeculativeAction["verb"];
  target: string;
  authState: "pending" | "authorized" | "denied";
  lifecycleState: IntentLifecycleState;
  startedAtMs: number;
  completedAtMs: number | null;
  cancelReason: string | null;
  supersededBy: string | null;
}

export function mapVoiceSnapshotToNotchState(
  snap: Pick<VoiceSnapshot, "state" | "partialTranscript" | "errorText"> &
    Partial<
      Pick<
        VoiceSnapshot,
        | "wakeActive"
        | "wakeOperational"
        | "framesArriving"
        | "wakeInferenceActive"
        | "recoveryState"
        | "recoveryTargetSubsystem"
        | "privacyPaused"
        | "globallyMuted"
      >
    >,
  opts?: {
    micUnavailable?: boolean;
    asrUnavailable?: boolean;
    connectionUnavailable?: boolean;
    observing?: boolean;
  },
): NotchInteractionState {
  if (snap.globallyMuted) return "globally_muted";
  if (opts?.micUnavailable) return "mic_unavailable";
  if (opts?.asrUnavailable) return "asr_unavailable";
  if (opts?.connectionUnavailable) return "connection_unavailable";
  if (snap.privacyPaused && snap.state === "idle") return "game_mode_paused";
  if (opts?.observing && snap.state === "executing") return "observing_verifying";

  // Phase 9 & Section 9: Honest recovery & unavailability diagnostic states ALWAYS take priority
  // over fake Listening / Hearing / Initializing labels whenever capture or detector is stalled/unavailable!
  const rec = snap.recoveryState;
  const sub = snap.recoveryTargetSubsystem;
  const isMicDependentState =
    snap.state === "idle" ||
    snap.state === "error" ||
    snap.state === "initializing_mic" ||
    snap.state === "connecting_provider" ||
    snap.state === "wake_detected" ||
    snap.state === "listening" ||
    snap.state === "speech_detected";
  if (isMicDependentState) {
    if (
      rec === "REINITIALIZE_CAPTURE" ||
      (rec === "VERIFY_FRAME_FLOW" && sub !== "detector") ||
      (rec === "STALLED_DETECTED" && sub === "capture")
    ) {
      return "recovering_microphone";
    }
    if (
      rec === "RESTART_DETECTOR" ||
      (rec === "VERIFY_FRAME_FLOW" && sub === "detector") ||
      (rec === "STALLED_DETECTED" && sub === "detector")
    ) {
      return "recovering_wake_detector";
    }
    if (rec === "RECOVERY_FAILED" || rec === "BACKOFF_RETRY") {
      return sub === "detector" ? "wake_detector_unavailable" : "mic_unavailable";
    }
  }

  const st: VoiceState = snap.state;
  switch (st) {
    case "initializing_mic":
      return "initializing_mic";
    case "connecting_provider":
      return "connecting_provider";
    case "provider_disconnected":
      return "provider_disconnected";
    case "wake_detected":
      return "wake_detected";
    case "listening":
      return snap.partialTranscript.trim() ? "partial_transcription" : "listening";
    case "speech_detected":
      return snap.partialTranscript.trim() ? "partial_transcription" : "speech_detected";
    case "transcribing":
      return "partial_transcription";
    case "understanding":
    case "clarifying":
      return "understanding_intent";
    case "awaiting_confirmation":
      return "awaiting_confirmation";
    case "thinking":
      return "thinking";
    case "executing":
      return "executing_action";
    case "speaking":
      return "speaking";
    case "interrupted":
      return "interrupted";
    case "cancelled":
      return "cancelled";
    case "completed":
      return "completed";
    case "error":
      return /wake detector|kws|detector/i.test(snap.errorText || "")
        ? "wake_detector_unavailable"
        : /mic|audio|permission|no audio|input level/i.test(snap.errorText || "")
          ? "mic_unavailable"
          : /provider unavailable|asr|stt|transcription/i.test(snap.errorText || "")
            ? "asr_unavailable"
            : /network|offline|unreachable|connection|model/i.test(snap.errorText || "")
              ? "connection_unavailable"
              : "failed";
    case "idle":
    default:
      if (snap.privacyPaused) return "game_mode_paused";
      if (
        snap.wakeActive &&
        snap.wakeOperational !== false &&
        snap.framesArriving !== false &&
        snap.wakeInferenceActive !== false &&
        (!rec || rec === "HEALTHY")
      ) {
        return "wake_listening";
      }
      return "idle";
  }
}

export interface SpeculativeAction {
  verb:
    | "open_app"
    | "open_url"
    | "volume_up"
    | "volume_down"
    | "set_mute"
    | "check_weather"
    | "media_play_pause";
  target: string;
  canonicalKey: string;
}

export interface CorrectionIntent {
  isCorrection: boolean;
  cancelledTarget: string;
  replacement: SpeculativeAction | null;
}

const DESTRUCTIVE_OR_NEGATED_RE =
  /\b(delete|remove|erase|format|wipe|kill|close|quit|exit|shutdown|restart|uninstall|send|pay|buy|purchase|submit|transfer|archive|don'?t|do\s+not|never\s*mind|cancel|stop|batal|hapus|buang|tutup|jangan|gak\s+usah|ga\s+usah|nggak\s+usah|tidak\s+perlu|kirim|bayar)\b/i;

const CONSEQUENTIAL_RE =
  /\b(delete|remove|erase|format|wipe|kill|close|quit|exit|shutdown|restart|uninstall|send|pay|buy|purchase|submit|transfer|archive)\b/i;

const AMBIGUOUS_RE =
  /^\s*(?:open|close|send|delete|search\s+for|find|show)\s+(?:that|this|it|them|the\s+other\s+one|the)\s*[.!?…]*$/i;

export type SpeechInterruptionKind = "speech_pause" | "task_cancel" | "redirect" | "none";

const SPEECH_PAUSE_RE =
  /^\s*(?:(?:hey\s+friday|okay|ok|uh|um)[,.\s]+)*(?:wait(?:\s*[,.\s]+\s*wait)*|hold\s+on(?:\s+a\s+(?:sec|second|minute))?|hang\s+on(?:\s+a\s+(?:sec|second|minute))?|one\s+(?:sec|second|moment)|give\s+me\s+a\s+(?:sec|second)|stop\s+(?:talking|speaking|for\s+a\s+(?:sec|second|moment))|be\s+quiet|quiet\s+for\s+a\s+(?:sec|second)|shh+|actually|let\s+me\s+explain|no\s*[,.\s]+that'?s\s+not\s+what\s+i\s+meant)\s*[.!?…]*$/i;

const EXPLICIT_CANCEL_RE =
  /^\s*(?:(?:actually|wait|hey\s+friday|okay|ok)[,.\s]+)*(?:stop\s+(?:what\s+you'?re\s+doing|the\s+task|that|it|everything|now)|cancel(?:\s+(?:that|it|the\s+task|everything))?|don'?t\s+do\s+that|never\s*mind(?:\s*[,.\s]*cancel(?:\s+that)?)?|forget\s+it|abort|drop\s+(?:that|the\s+task))\s*[.!?]*$/i;

const INTERRUPTION_PREAMBLE_RE =
  /^\s*(?:(?:wait(?:\s*[,.\s]+\s*wait)*|hold\s+on(?:\s+a\s+(?:sec|second))?|hang\s+on(?:\s+a\s+(?:sec|second))?|stop\s+talking|actually|no\s*[,.\s]+wait|okay\s*[,.\s]+now|ok\s*[,.\s]+now)[,.\s—–-]+)+/i;

const OPEN_VERB_RE =
  /\b(open|launch|start|switch\s+to|focus|show|buka|nyalain|pindah\s+ke|ganti\s+ke)\b/i;

const CONTINUATION_CLAUSE_RE =
  /\b(?:and|then|to\s+search|to\s+look|to\s+find|for)\s+\w+/i;

const CORRECTION_PREAMBLE =
  "(?:(?:wait|no|sorry|actually|hold\\s+on|instead|tunggu|eh|maaf|bukan|nggak|gak|ga)[,.\\s]+)+";

const CORRECTION_RE = new RegExp(
  `^\\s*${CORRECTION_PREAMBLE}(?:not\\s+|bukan\\s+)?([^.,]+?)[,.\\s]+(?:open|launch|use|switch\\s+to|buka|pindah\\s+ke|ganti\\s+ke)\\s+(.+?)(?:\\s+instead)?\\s*[.!?]*$`,
  "i",
);

const CORRECTION_INSTEAD_RE = new RegExp(
  `^\\s*${CORRECTION_PREAMBLE}(?:open|launch|use|switch\\s+to|buka|pindah\\s+ke|ganti\\s+ke)\\s+(.+?)(?:\\s+instead)?\\s*[.!?]*$`,
  "i",
);

const VOLUME_RULES: ReadonlyArray<[RegExp, SpeculativeAction["verb"], string]> = [
  [/\b(?:increase|raise|turn\s+up|bump\s+up)\s+(?:the\s+)?volume\b|\bvolume\s+up\b|\blouder\b/i, "volume_up", "+10"],
  [/\b(?:decrease|lower|turn\s+down)\s+(?:the\s+)?volume\b|\bvolume\s+down\b|\bquieter\b|\bsofter\b/i, "volume_down", "-10"],
  [/\bunmute(?:\s+(?:the\s+)?(?:audio|volume|sound))?\b/i, "set_mute", "false"],
  [/\bmute(?:\s+(?:the\s+)?(?:audio|volume|sound))?\b/i, "set_mute", "true"],
];

const MEDIA_WEATHER_RULES: ReadonlyArray<[RegExp, SpeculativeAction["verb"], string]> = [
  [/\b(?:pause|resume|play)\s+(?:the\s+)?(?:music|media|spotify|playback)\b/i, "media_play_pause", "toggle"],
  [/\b(?:check|show|what'?s)\s+(?:the\s+)?weather\b/i, "check_weather", "current"],
];

const APP_RULES: ReadonlyArray<[RegExp, string]> = [
  [/\b(?:vs\s*code|visual\s*studio\s*code)\b/i, "Visual Studio Code"],
  [/\b(?:google\s+)?chrome\b/i, "Google Chrome"],
  [/\bspotify\b/i, "Spotify"],
  [/\b(?:microsoft\s+)?edge\b/i, "Microsoft Edge"],
  [/\b(?:mozilla\s+)?firefox\b/i, "Mozilla Firefox"],
  [/\bdiscord\b/i, "Discord"],
  [/\b(?:windows\s+)?terminal\b/i, "Terminal"],
  [/\bnotepad\b/i, "Notepad"],
  [/\bcalculator\b|\bcalc\b/i, "Calculator"],
  [/\bexplorer\b/i, "Explorer"],
  [/\bsettings\b/i, "Settings"],
];

const SITE_RULES: ReadonlyArray<[RegExp, string]> = [
  [/\byoutube\b/i, "https://www.youtube.com"],
  [/\bgmail\b/i, "https://mail.google.com"],
  [/\bgithub\b/i, "https://github.com"],
];

export function classifySpeechInterruption(utterance: string): SpeechInterruptionKind {
  const clean = (utterance || "").trim();
  if (!clean) return "none";
  if (SPEECH_PAUSE_RE.test(clean)) return "speech_pause";
  if (EXPLICIT_CANCEL_RE.test(clean)) return "task_cancel";
  if (INTERRUPTION_PREAMBLE_RE.test(clean)) {
    const stripped = clean.replace(INTERRUPTION_PREAMBLE_RE, "").trim();
    if (stripped.length >= 3) return "redirect";
  }
  return "none";
}

export function stripInterruptionPreamble(utterance: string): string {
  const clean = (utterance || "").trim();
  if (!clean) return "";
  const stripped = clean.replace(INTERRUPTION_PREAMBLE_RE, "").trim();
  return stripped || clean;
}

export function detectExplicitCancellation(utterance: string): boolean {
  return classifySpeechInterruption(utterance) === "task_cancel";
}

export function classifyIntentExecutionClass(text: string): IntentExecutionClass {
  const clean = (text || "").trim();
  if (!clean) return "B_ambiguous";
  if (CONSEQUENTIAL_RE.test(clean)) return "C_consequential";
  if (AMBIGUOUS_RE.test(clean)) return "B_ambiguous";
  if (matchSpeculativeFastPath(clean)) return "A_safe_reversible";
  return "B_ambiguous";
}

export function matchSpeculativeFastPath(partialText: string): SpeculativeAction | null {
  const clean = (partialText || "").trim();
  if (clean.length < 4) return null;
  if (DESTRUCTIVE_OR_NEGATED_RE.test(clean)) return null;
  for (const [pat, verb, target] of VOLUME_RULES) {
    if (pat.test(clean)) {
      return { verb, target, canonicalKey: `${verb}:${target}` };
    }
  }
  for (const [pat, verb, target] of MEDIA_WEATHER_RULES) {
    if (pat.test(clean)) {
      return { verb, target, canonicalKey: `${verb}:${target}` };
    }
  }
  if (!OPEN_VERB_RE.test(clean)) return null;
  for (const [pat, target] of APP_RULES) {
    if (pat.test(clean)) {
      return { verb: "open_app", target, canonicalKey: `open_app:${target.toLowerCase()}` };
    }
  }
  for (const [pat, url] of SITE_RULES) {
    if (pat.test(clean)) {
      return { verb: "open_url", target: url, canonicalKey: `open_url:${url.toLowerCase()}` };
    }
  }
  return null;
}

export function detectMidTurnCorrection(utterance: string): CorrectionIntent {
  const clean = (utterance || "").trim();
  // Match direct multi-preamble corrections first ("Actually, wait. Use Firefox instead.")
  const m2 = clean.match(CORRECTION_INSTEAD_RE);
  if (m2) {
    const replacement = matchSpeculativeFastPath(`open ${m2[1].trim()}`);
    if (replacement) {
      return { isCorrection: true, cancelledTarget: "previous", replacement };
    }
  }
  const m = clean.match(CORRECTION_RE);
  if (m) {
    const cancelledTarget = m[1].trim();
    const replacement = matchSpeculativeFastPath(`open ${m[2].trim()}`);
    return { isCorrection: true, cancelledTarget, replacement };
  }
  return { isCorrection: false, cancelledTarget: "", replacement: null };
}

/**
 * After a Class-A prefix (e.g. "open Chrome") has already launched mid-speech,
 * extract the remaining follow-up clause from a compound utterance like:
 *   "Open Chrome and search for the latest Ryzen processor benchmarks."
 * -> "search for the latest Ryzen processor benchmarks"
 */
export function extractRemainingClauseAfterEarlyAction(
  fullUtterance: string,
  executedKey: string,
): string | null {
  const clean = (fullUtterance || "").trim().replace(/[.!?]+$/, "");
  if (!clean) return null;
  if (executedKey.startsWith("open_app:") || executedKey.startsWith("open_url:")) {
    const m = clean.match(
      /^(?:(?:hey\s+)?friday[,.\s]+)?(?:open|launch|start|switch\s+to|focus|show)\s+[^,]+?\s+(?:and|then)\s+(.+)$/i,
    );
    if (m && m[1].trim().length >= 4) {
      return m[1].trim();
    }
  }
  return null;
}

export class LocalWakeWordGate {
  private lastHitMs = 0;

  constructor(
    private readonly opts: {
      enabled?: boolean;
      micEnabled?: boolean;
      phrases?: string[];
      cooldownMs?: number;
      sensitivity?: number;
    } = {},
  ) {}

  reset(): void {
    this.lastHitMs = 0;
  }

  evaluate(
    transcript: string,
    nowMs = Date.now(),
    confidence = 0.9,
  ): { matched: boolean; phrase: string; remainder: string; reason: string } {
    if (!this.opts.enabled) {
      return { matched: false, phrase: "", remainder: "", reason: "wakeword_disabled" };
    }
    if (this.opts.micEnabled === false) {
      return { matched: false, phrase: "", remainder: "", reason: "mic_disabled" };
    }
    const minConf = this.opts.sensitivity ?? 0.65;
    if (confidence < minConf) {
      return { matched: false, phrase: "", remainder: "", reason: "below_sensitivity" };
    }
    const cooldownMs = Math.max(500, this.opts.cooldownMs ?? 2500);
    if (this.lastHitMs > 0 && nowMs - this.lastHitMs < cooldownMs) {
      return { matched: false, phrase: "", remainder: "", reason: "cooldown_active" };
    }
    const norm = (transcript || "")
      .toLowerCase()
      .replace(/[.,!?]+/g, " ")
      .replace(/\s+/g, " ")
      .trim();
    const phrases = (this.opts.phrases ?? ["hey friday"])
      .map((p) => p.trim().toLowerCase())
      .filter(Boolean)
      .sort((a, b) => b.length - a.length);
    for (const phrase of phrases) {
      const escaped = phrase.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      const m = norm.match(new RegExp(`(?:^|\\b)${escaped}(?:\\b|$)`));
      if (m && m.index !== undefined) {
        const remainder = norm.slice(m.index + phrase.length).trim();
        this.lastHitMs = nowMs;
        return { matched: true, phrase, remainder, reason: "matched" };
      }
    }
    return { matched: false, phrase: "", remainder: "", reason: "no_match" };
  }
}

/**
 * Authoritative lightweight Execution Ledger & Skydive-style Speculative Turn Coordinator.
 *
 * Lifecycle:
 *   Detected -> Candidate -> Stable -> Authorized -> Executing -> Verified
 *   (plus Rejected / AwaitingClarification / AwaitingConfirmation / Cancelled / Superseded / Failed)
 */
export class SpeculativeTurnCoordinator {
  private generation = 0;
  private transcriptRevision = 0;
  private executedKeys = new Set<string>();
  private activeTarget: string | null = null;
  private activeIntentId: string | null = null;
  private sessionId = "sess-0";
  private pendingPartialKey: string | null = null;
  private pendingPartialHits = 0;
  private ledger: ExecutionLedgerEntry[] = [];

  public startSession(sessionId: string): void {
    this.sessionId = sessionId;
    this.transcriptRevision = 0;
    this.executedKeys.clear();
    this.activeTarget = null;
    this.activeIntentId = null;
    this.pendingPartialKey = null;
    this.pendingPartialHits = 0;
  }

  public getLedger(): ReadonlyArray<ExecutionLedgerEntry> {
    return this.ledger;
  }

  public hasExecutedKey(canonicalKey: string): boolean {
    return this.executedKeys.has(canonicalKey);
  }

  public getExecutedKeys(): string[] {
    return Array.from(this.executedKeys);
  }

  public markVerified(intentId: string, ok: boolean): void {
    const entry = this.ledger.find((e) => e.intentId === intentId);
    if (!entry) return;
    entry.lifecycleState = ok ? "verified" : "failed";
    entry.completedAtMs = Date.now();
  }

  handleUtterance(
    text: string,
    opts: { flags: MiniSkydiveDesktopFlags; isPartial: boolean; sessionId?: string },
  ): {
    action: "execute" | "supersede" | "cancel" | "ignore";
    generation: number;
    intentId?: string;
    executionClass: IntentExecutionClass;
    lifecycleState: IntentLifecycleState;
    notchState: NotchInteractionState;
    command: SpeculativeAction | null;
    cancelledTarget?: string;
    reason: string;
  } {
    if (opts.sessionId && opts.sessionId !== this.sessionId) {
      this.startSession(opts.sessionId);
    }
    this.transcriptRevision += 1;
    const execClass = classifyIntentExecutionClass(text);

    if (!opts.flags.enabled || !opts.flags.voiceEnabled) {
      return {
        action: "ignore",
        generation: this.generation,
        executionClass: execClass,
        lifecycleState: "rejected",
        notchState: "idle",
        command: null,
        reason: "feature_flag_disabled",
      };
    }

    // Explicit cancellation ("Stop.", "Cancel that.", "Wait.", "Don't do that.", "Never mind.")
    if (detectExplicitCancellation(text)) {
      const prev = this.interrupt("user_explicit_cancel");
      return {
        action: "cancel",
        generation: prev.generation,
        executionClass: execClass,
        lifecycleState: "cancelled",
        notchState: "interrupted",
        command: null,
        cancelledTarget: prev.cancelledTarget ?? undefined,
        reason: "explicit_cancellation",
      };
    }

    // Mid-turn or follow-up correction ("Actually, wait. Use Firefox instead.")
    const corr = detectMidTurnCorrection(text);
    if (corr.isCorrection && corr.replacement) {
      // Never execute corrections on unstable 1-frame partial; require final or 2 consecutive matches
      if (opts.isPartial) {
        if (this.pendingPartialKey !== corr.replacement.canonicalKey) {
          this.pendingPartialKey = corr.replacement.canonicalKey;
          this.pendingPartialHits = 1;
          return {
            action: "ignore",
            generation: this.generation,
            executionClass: "A_safe_reversible",
            lifecycleState: "candidate",
            notchState: "partial_transcription",
            command: corr.replacement,
            reason: "correction_awaiting_stability",
          };
        }
        this.pendingPartialHits += 1;
        if (this.pendingPartialHits < 2) {
          return {
            action: "ignore",
            generation: this.generation,
            executionClass: "A_safe_reversible",
            lifecycleState: "candidate",
            notchState: "partial_transcription",
            command: corr.replacement,
            reason: "correction_awaiting_stability",
          };
        }
      }
      this.generation += 1;
      const newIntentId = `${this.sessionId}:int-${this.generation}`;
      if (this.activeIntentId) {
        const prevEntry = this.ledger.find((e) => e.intentId === this.activeIntentId);
        if (prevEntry && prevEntry.lifecycleState !== "cancelled") {
          prevEntry.lifecycleState = "superseded";
          prevEntry.supersededBy = newIntentId;
          if (!prevEntry.completedAtMs) prevEntry.completedAtMs = Date.now();
        }
      }
      this.executedKeys.clear();
      this.executedKeys.add(corr.replacement.canonicalKey);
      this.activeTarget = corr.replacement.target;
      this.activeIntentId = newIntentId;
      this.pendingPartialKey = null;
      this.pendingPartialHits = 0;
      this.pushLedgerEntry(newIntentId, "A_safe_reversible", corr.replacement);
      return {
        action: "supersede",
        generation: this.generation,
        intentId: newIntentId,
        executionClass: "A_safe_reversible",
        lifecycleState: "authorized",
        notchState: "executing_action",
        command: corr.replacement,
        cancelledTarget: corr.cancelledTarget,
        reason: "mid_turn_correction_supersede",
      };
    }

    // Class C (consequential) NEVER executes on partials
    if (execClass === "C_consequential") {
      return {
        action: "ignore",
        generation: this.generation,
        executionClass: "C_consequential",
        lifecycleState: "awaiting_confirmation",
        notchState: opts.isPartial ? "partial_transcription" : "awaiting_confirmation",
        command: null,
        reason: "consequential_requires_final_confirmation",
      };
    }

    const spec = matchSpeculativeFastPath(text);
    if (!spec) {
      this.pendingPartialKey = null;
      this.pendingPartialHits = 0;
      return {
        action: "ignore",
        generation: this.generation,
        executionClass: execClass,
        lifecycleState: AMBIGUOUS_RE.test(text) ? "awaiting_clarification" : "detected",
        notchState: opts.isPartial ? "partial_transcription" : "understanding_intent",
        command: null,
        reason: AMBIGUOUS_RE.test(text) ? "ambiguous_target_needs_clarification" : "no_safe_fast_path_match",
      };
    }

    if (this.executedKeys.has(spec.canonicalKey)) {
      return {
        action: "ignore",
        generation: this.generation,
        executionClass: "A_safe_reversible",
        lifecycleState: "verified",
        notchState: "executing_action",
        command: null,
        reason: "duplicate_speculative_suppressed",
      };
    }

    // Partial stability gate: if early execution is explicitly gated off, wait for final.
    // Otherwise require either 2 consecutive matching partials OR explicit continuation clause ("and search...").
    if (opts.isPartial) {
      if (opts.flags.earlyExecutionEnabled === false) {
        return {
          action: "ignore",
          generation: this.generation,
          executionClass: "A_safe_reversible",
          lifecycleState: "candidate",
          notchState: "partial_transcription",
          command: spec,
          reason: "early_execution_disabled",
        };
      }
      const endsIncomplete =
        /\b(?:and|or|then|but|so|with|for|to|in|on|at|of|from|into|the|a|an|my|open|launch|start|play|search|find)\s*(?:\.\.\.|…)?\s*$/i.test(
          text.replace(/[,.!?;:]+$/, "").trim(),
        );
      if (endsIncomplete) {
        return {
          action: "ignore",
          generation: this.generation,
          executionClass: "A_safe_reversible",
          lifecycleState: "candidate",
          notchState: "partial_transcription",
          command: spec,
          reason: "incomplete_trailing_clause",
        };
      }
      const hasContinuation = CONTINUATION_CLAUSE_RE.test(text);
      if (this.pendingPartialKey === spec.canonicalKey) {
        this.pendingPartialHits += 1;
      } else {
        this.pendingPartialKey = spec.canonicalKey;
        this.pendingPartialHits = 1;
      }
      if (!hasContinuation && this.pendingPartialHits < 2) {
        return {
          action: "ignore",
          generation: this.generation,
          executionClass: "A_safe_reversible",
          lifecycleState: "candidate",
          notchState: "partial_transcription",
          command: spec,
          reason: "awaiting_partial_stability",
        };
      }
    }

    this.generation += 1;
    const intentId = `${this.sessionId}:int-${this.generation}`;
    this.executedKeys.add(spec.canonicalKey);
    this.activeTarget = spec.target;
    this.activeIntentId = intentId;
    this.pendingPartialKey = null;
    this.pendingPartialHits = 0;
    this.pushLedgerEntry(intentId, "A_safe_reversible", spec);
    return {
      action: "execute",
      generation: this.generation,
      intentId,
      executionClass: "A_safe_reversible",
      lifecycleState: "authorized",
      notchState: "executing_action",
      command: spec,
      reason: opts.isPartial ? "speculative_partial_fast_path" : "final_fast_path",
    };
  }

  private pushLedgerEntry(
    intentId: string,
    executionClass: IntentExecutionClass,
    spec: SpeculativeAction,
  ): void {
    this.ledger.push({
      sessionId: this.sessionId,
      intentId,
      transcriptRevision: this.transcriptRevision,
      actionId: `act-${this.generation}-${spec.verb}`,
      executionClass,
      canonicalKey: spec.canonicalKey,
      verb: spec.verb,
      target: spec.target,
      authState: "authorized",
      lifecycleState: "executing",
      startedAtMs: Date.now(),
      completedAtMs: null,
      cancelReason: null,
      supersededBy: null,
    });
    if (this.ledger.length > 50) {
      this.ledger.splice(0, this.ledger.length - 50);
    }
  }

  interrupt(reason = "interrupted"): { generation: number; cancelledTarget: string | null } {
    const prev = this.activeTarget;
    if (this.activeIntentId) {
      const entry = this.ledger.find((e) => e.intentId === this.activeIntentId);
      if (entry && entry.lifecycleState !== "verified") {
        entry.lifecycleState = "cancelled";
        entry.cancelReason = reason;
        entry.completedAtMs = Date.now();
      }
    }
    this.generation += 1;
    this.activeTarget = null;
    this.activeIntentId = null;
    this.pendingPartialKey = null;
    this.pendingPartialHits = 0;
    this.executedKeys.clear();
    return { generation: this.generation, cancelledTarget: prev };
  }

  resetTurn(): void {
    this.activeTarget = null;
    this.activeIntentId = null;
    this.pendingPartialKey = null;
    this.pendingPartialHits = 0;
    this.executedKeys.clear();
  }
}
