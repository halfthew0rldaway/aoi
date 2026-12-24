/**
 * Modular, reversible MiniSkydive integration adapter for Friday Desktop & Notch.
 *
 * - All flags default to FALSE so existing Friday voice/Notch behavior is untouched until enabled.
 * - Reuses existing Friday VoiceController states, capabilityRouter, and ActionStreamGuard concepts.
 * - Adds:
 *   1) Canonical 15-state Notch status mapper tied to real engine snapshots
 *   2) Speculative partial-command matcher (ID + EN, non-destructive/non-negated only)
 *   3) Mid-utterance interruption & correction detector ("Wait, not Chrome. Open VS Code.")
 *   4) Local-only wake-word phrase gate with anti-repeat cooldown & global mic disable
 */
import type { VoiceSnapshot, VoiceState } from "./voiceController";

export interface MiniSkydiveDesktopFlags {
  enabled: boolean;
  voiceEnabled: boolean;
  wakewordEnabled: boolean;
  computerUseEnabled: boolean;
  notchEnabled: boolean;
  nocaExecutionEnabled: boolean;
}

export const DEFAULT_MINISKYDIVE_FLAGS: MiniSkydiveDesktopFlags = {
  enabled: false,
  voiceEnabled: false,
  wakewordEnabled: false,
  computerUseEnabled: false,
  notchEnabled: false,
  nocaExecutionEnabled: false,
};

export type NotchInteractionState =
  | "idle"
  | "wake_detected"
  | "listening"
  | "partial_transcription"
  | "understanding_intent"
  | "thinking"
  | "executing_action"
  | "observing_verifying"
  | "speaking"
  | "interrupted"
  | "awaiting_confirmation"
  | "completed"
  | "failed"
  | "mic_unavailable"
  | "connection_unavailable";

export function mapVoiceSnapshotToNotchState(
  snap: Pick<VoiceSnapshot, "state" | "partialTranscript" | "errorText">,
  opts?: {
    micUnavailable?: boolean;
    connectionUnavailable?: boolean;
    observing?: boolean;
  },
): NotchInteractionState {
  if (opts?.micUnavailable) return "mic_unavailable";
  if (opts?.connectionUnavailable) return "connection_unavailable";
  if (opts?.observing && snap.state === "executing") return "observing_verifying";

  const st: VoiceState = snap.state;
  switch (st) {
    case "wake_detected":
      return "wake_detected";
    case "listening":
    case "speech_detected":
      return snap.partialTranscript.trim() ? "partial_transcription" : "listening";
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
    case "cancelled":
      return "interrupted";
    case "completed":
      return "completed";
    case "error":
      return /mic|audio|permission/i.test(snap.errorText || "")
        ? "mic_unavailable"
        : /network|offline|unreachable|connection|model/i.test(snap.errorText || "")
          ? "connection_unavailable"
          : "failed";
    case "idle":
    default:
      return "idle";
  }
}

export interface SpeculativeAction {
  verb: "open_app" | "open_url" | "volume_up" | "volume_down" | "set_mute";
  target: string;
  canonicalKey: string;
}

export interface CorrectionIntent {
  isCorrection: boolean;
  cancelledTarget: string;
  replacement: SpeculativeAction | null;
}

const DESTRUCTIVE_OR_NEGATED_RE =
  /\b(delete|remove|erase|format|wipe|kill|close|quit|exit|shutdown|restart|uninstall|send|pay|buy|don'?t|do\s+not|never\s*mind|cancel|stop|batal|hapus|buang|tutup|jangan|gak\s+usah|ga\s+usah|nggak\s+usah|tidak\s+perlu|kirim|bayar)\b/i;

const OPEN_VERB_RE =
  /\b(open|launch|start|switch\s+to|focus|buka|nyalain|pindah\s+ke|ganti\s+ke)\b/i;

const CORRECTION_RE =
  /^\s*(?:wait|no|sorry|actually|hold\s+on|tunggu|eh|maaf|bukan|nggak|gak|ga)[,.\s]+(?:not\s+|bukan\s+)?([^.,]+?)[,.\s]+(?:open|launch|switch\s+to|buka|pindah\s+ke|ganti\s+ke)\s+(.+?)\s*[.!?]*$/i;

const CORRECTION_INSTEAD_RE =
  /^\s*(?:wait|no|sorry|actually|hold\s+on|instead|tunggu|eh|maaf)[,.\s]+(?:open|launch|use|switch\s+to|buka|pindah\s+ke|ganti\s+ke)\s+(.+?)(?:\s+instead)?\s*[.!?]*$/i;

const VOLUME_RULES: ReadonlyArray<[RegExp, SpeculativeAction["verb"], string]> = [
  [/\b(?:increase|raise|turn\s+up|bump\s+up)\s+(?:the\s+)?volume\b|\bvolume\s+up\b|\blouder\b/i, "volume_up", "+10"],
  [/\b(?:decrease|lower|turn\s+down)\s+(?:the\s+)?volume\b|\bvolume\s+down\b|\bquieter\b|\bsofter\b/i, "volume_down", "-10"],
  [/\bunmute(?:\s+(?:the\s+)?(?:audio|volume|sound))?\b/i, "set_mute", "false"],
  [/\bmute(?:\s+(?:the\s+)?(?:audio|volume|sound))?\b/i, "set_mute", "true"],
];

const APP_RULES: ReadonlyArray<[RegExp, string]> = [
  [/\b(?:vs\s*code|visual\s*studio\s*code)\b/i, "Visual Studio Code"],
  [/\b(?:google\s+)?chrome\b/i, "Google Chrome"],
  [/\bspotify\b/i, "Spotify"],
  [/\b(?:microsoft\s+)?edge\b/i, "Microsoft Edge"],
  [/\bfirefox\b/i, "Mozilla Firefox"],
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

export function matchSpeculativeFastPath(partialText: string): SpeculativeAction | null {
  const clean = (partialText || "").trim();
  if (clean.length < 4) return null;
  if (DESTRUCTIVE_OR_NEGATED_RE.test(clean)) return null;
  for (const [pat, verb, target] of VOLUME_RULES) {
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
  const m = clean.match(CORRECTION_RE);
  if (m) {
    const cancelledTarget = m[1].trim();
    const replacement = matchSpeculativeFastPath(`open ${m[2].trim()}`);
    return { isCorrection: true, cancelledTarget, replacement };
  }
  const m2 = clean.match(CORRECTION_INSTEAD_RE);
  if (m2) {
    const replacement = matchSpeculativeFastPath(`open ${m2[1].trim()}`);
    return { isCorrection: true, cancelledTarget: "previous", replacement };
  }
  return { isCorrection: false, cancelledTarget: "", replacement: null };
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
    const phrases = (this.opts.phrases ?? ["hey friday", "hei friday", "hi friday", "ok friday", "friday"])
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
 * Coordinates speculative partial-command execution + interruption/supersede cleanly.
 * Example:
 *  - partial "Friday, open Chrome." -> dispatches `open_app:google chrome` on gen 1
 *  - correction "Wait, not Chrome. Open VS Code." -> cancels gen 1, dispatches `open_app:visual studio code` on gen 2
 */
export class SpeculativeTurnCoordinator {
  private generation = 0;
  private executedKeys = new Set<string>();
  private activeTarget: string | null = null;

  handleUtterance(
    text: string,
    opts: { flags: MiniSkydiveDesktopFlags; isPartial: boolean },
  ): {
    action: "execute" | "supersede" | "ignore";
    generation: number;
    notchState: NotchInteractionState;
    command: SpeculativeAction | null;
    cancelledTarget?: string;
    reason: string;
  } {
    if (!opts.flags.enabled || !opts.flags.voiceEnabled) {
      return { action: "ignore", generation: this.generation, notchState: "idle", command: null, reason: "feature_flag_disabled" };
    }

    const corr = detectMidTurnCorrection(text);
    if (corr.isCorrection && corr.replacement) {
      this.generation += 1;
      this.executedKeys.clear();
      this.executedKeys.add(corr.replacement.canonicalKey);
      this.activeTarget = corr.replacement.target;
      return {
        action: "supersede",
        generation: this.generation,
        notchState: "executing_action",
        command: corr.replacement,
        cancelledTarget: corr.cancelledTarget,
        reason: "mid_turn_correction_supersede",
      };
    }

    const spec = matchSpeculativeFastPath(text);
    if (!spec) {
      return {
        action: "ignore",
        generation: this.generation,
        notchState: opts.isPartial ? "partial_transcription" : "understanding_intent",
        command: null,
        reason: "no_safe_fast_path_match",
      };
    }

    if (this.executedKeys.has(spec.canonicalKey)) {
      return {
        action: "ignore",
        generation: this.generation,
        notchState: "executing_action",
        command: null,
        reason: "duplicate_speculative_suppressed",
      };
    }

    this.generation += 1;
    this.executedKeys.add(spec.canonicalKey);
    this.activeTarget = spec.target;
    return {
      action: "execute",
      generation: this.generation,
      notchState: "executing_action",
      command: spec,
      reason: opts.isPartial ? "speculative_partial_fast_path" : "final_fast_path",
    };
  }

  interrupt(): { generation: number; cancelledTarget: string | null } {
    const prev = this.activeTarget;
    this.generation += 1;
    this.activeTarget = null;
    this.executedKeys.clear();
    return { generation: this.generation, cancelledTarget: prev };
  }

  resetTurn(): void {
    this.activeTarget = null;
    this.executedKeys.clear();
  }
}
