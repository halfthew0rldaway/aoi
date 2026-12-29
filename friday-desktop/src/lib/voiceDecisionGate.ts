/**
 * Phase B — Centralized Voice Decision Gate & Double-Esc Emergency Cancellation.
 *
 * Sits between finalized transcript stabilization and execution to decide the
 * fastest, safest route BEFORE invoking any LLM:
 *   1. Hard guard against partial transcripts, negations, hypotheticals, quoted speech,
 *      and low-confidence mutations.
 *   2. Bound pending confirmation follow-up ("ya lanjutkan" / "batal").
 *   3. Deterministic local commands -> existing `capabilityRouter.ts` / `LocalActionEngine`.
 *   4. Deterministic Personal OS commands -> existing `/api/os/nl` / `UnifiedPersonalOS`.
 *   5. Configured conversational/API LLM reasoning path -> `/api/chat/stream`.
 */

import { classifyIntent, splitCompoundLocalCommand } from "./capabilityRouter";

export type RoutedIntent = ReturnType<typeof classifyIntent>;

export type VoiceDecisionRoute =
  | "native_local"
  | "native_local_multi"
  | "cross_capability_multi"
  | "local_diagnose_then_llm"
  | "deterministic_pos"
  | "confirm_pending"
  | "cancel_pending"
  | "llm_planner"
  | "clarify"
  | "no_op";

export interface VoiceDecisionInput {
  text: string;
  voiceMode?: "command" | "conversation";
  isPartial?: boolean;
  confidence?: number | null;
  hasPendingConfirmation?: boolean;
  hasPendingClarification?: boolean;
  lastActionText?: string | null;
}

export interface VoiceDecision {
  route: VoiceDecisionRoute;
  intent: string;
  confidence: number;
  requiresLlm: boolean;
  requiresConfirmation: boolean;
  allowExecution: boolean;
  reason: string;
  localRoute?: RoutedIntent;
  compoundLocalSteps?: RoutedIntent[];
  crossSteps?: Array<{ text: string; decision: VoiceDecision }>;
}

const CONFIRM_RE =
  /^(?:ya|iya|yes|ok|oke|lanjut|lanjutkan|confirm|konfirmasi|gas|setuju|please|aja|dong)(?:[\s,]+(?:ya|iya|yes|ok|oke|lanjut|lanjutkan|confirm|konfirmasi|gas|setuju|please|aja|dong))*[.!?\s]*$/i;

const CANCEL_RE =
  /^(?:batal|cancel|jangan|gak\s+jadi|ga\s+jadi|nggak\s+jadi|no|tidak)[.!?\s]*$/i;

const NEGATION_RE =
  /\b(jangan\s+(?:hapus|delete|buang|bikin|buat|catet|catat|simpan|ubah|pindahin|reschedule|archive|gabungin|merge|buka|open|tutup|lock|mute)|gak\s+usah|ga\s+usah|nggak\s+usah|tidak\s+perlu|tak\s+perlu|don'?t\s+(?:delete|remove|create|add|save|change|reschedule|archive|merge|open|lock|mute)|never\s*mind|gak\s+jadi|ga\s+jadi|nggak\s+jadi)\b/i;

const HYPOTHETICAL_RE =
  /\b(kalau\s+misal(?:nya)?|misal(?:nya)?\s+(?:besok|nanti|gw|gue|aku|kita)|seandainya|what\s+if|suppose\s+i|hypothetically|just\s+in\s+case)\b/i;

const QUOTED_SPEECH_RE =
  /\b(?:dia\s+bilang|katanya|she\s+said|he\s+said|they\s+said|quoted|kutipan|tadi\s+orangnya\s+bilang)\b.*["'“”‘’]/i;

const DETERMINISTIC_POS_RE =
  /\b(ingetin|ingatkan|remind|reminder|catetin|catet|catat|make\s+a\s+note|take\s+a\s+note|save\s+a\s+note|create\s+a\s+note|jot\s+down|note\s+that|find\s+(?:my\s+|the\s+)?notes?\s+(?:about|on|for)|remember\s+that|todo|to-do|tasks?|deadline|overdue|kelewat|pindahin|geser|tunda|tandain\s+done|mark\s+.+\s+(?:done|complete|completed)|udah\s+(?:selesai|kelar)|sudah\s+(?:selesai|kelar)|besok\s+gw\s+(?:ada|harus)|apa\s+aja.*besok|harus\s+gw\s+kerjain|daily\s+briefing|briefing\s+hari\s+ini|agenda\s+hari\s+ini|my\s+schedule|schedule\s+(?:today|tomorrow|this\s+week)|jadwal.*(?:hari\s+ini|besok|padat)|bentrok|archive\s+completed|arsipin|gabungin|merge|breakdown|mau\s+fokus|mulai\s+fokus|simpan\s+di\s+inbox|inget\s+juga\s+kalau)\b/i;

const RISKY_POS_RE =
  /\b(hapus|delete|remove|buang|gabungin|merge|archive|arsipin|beresin|bersihin|breakdown)\b/i;

const READ_ONLY_POS_RE =
  /\b(daily\s+briefing|briefing\s+hari\s+ini|agenda\s+hari\s+ini|my\s+schedule|schedule\s+(?:today|tomorrow|this\s+week)|jadwal\s+(?:hari\s+ini|besok)|apa\s+aja|overdue|kelewat|jadwal.*padat|bentrok|show\s+my\s+tasks?|list\s+(?:my\s+)?tasks?|find\s+(?:my\s+|the\s+)?notes?\s+(?:about|on|for))\b/i;

const REPEAT_FOLLOWUP_RE =
  /^(?:repeat\s+(?:that|it)|do\s+(?:it|that)\s+again|again|one\s+more\s+time|ulangi|ulangin|sekali\s+lagi)[.!?]*$/i;

const EMOTIONAL_OR_EVERYDAY_CHAT_RE =
  /\b(i'?m\s+(?:so\s+|really\s+|pretty\s+)?(?:tired|exhausted|stressed|burned\s+out|bored|overwhelmed|excited|happy|frustrated)|had\s+a\s+(?:long|rough|tough|crazy|weird|good|great)\s+day|you\s+know\s+what\s+happened|guess\s+what|let'?s\s+(?:talk|chat)(?:\s+about)?|just\s+wanted\s+to\s+(?:talk|chat|vent))\b/i;

const CONVERSATIONAL_INTENT_RE =
  /\b(what\s+do\s+you\s+think|do\s+you\s+think|how\s+do\s+you\s+feel\s+about|your\s+(?:take|opinion|thoughts?)\s+on|i\s+was\s+wondering|i'?m\s+thinking\s+about|let'?s\s+(?:talk|chat|discuss)|can\s+we\s+discuss|menurut\s+(?:lu|lo|kamu)|gimana\s+menurut|ceritain|jelasin|explain\s+why|brainstorm)\b/i;

const EXPLICIT_IMPERATIVE_CMD_RE =
  /^\s*(?:please\s+|can\s+you\s+|could\s+you\s+)?(?:open|launch|start|close|quit|play|pause|resume|skip|stop|mute|unmute|set\s+volume|turn\s+(?:up|down)|remind\s+me|ingetin|catetin|catat|delete|hapus|remove|lock|take\s+a\s+screenshot)\b/i;

const MIN_MUTATION_CONFIDENCE = 0.55;

/**
 * Pure, <1ms decision gate for finalized voice transcripts.
 * Never mutates external state and never includes raw transcript in `reason`.
 */
export function evaluateVoiceDecision(input: VoiceDecisionInput): VoiceDecision {
  const clean = (input.text || "").trim();
  const conf = typeof input.confidence === "number" && Number.isFinite(input.confidence)
    ? Math.max(0, Math.min(1, input.confidence))
    : 0.9;

  // 1. Never execute unstable partial transcripts
  if (input.isPartial) {
    return {
      route: "no_op",
      intent: "partial_ignored",
      confidence: conf,
      requiresLlm: false,
      requiresConfirmation: false,
      allowExecution: false,
      reason: "partial_transcript_never_executes",
    };
  }

  if (!clean) {
    return {
      route: "no_op",
      intent: "empty_utterance",
      confidence: 0,
      requiresLlm: false,
      requiresConfirmation: false,
      allowExecution: false,
      reason: "empty_transcript",
    };
  }

  // 2. Pending bound confirmation token follow-up
  if (input.hasPendingConfirmation) {
    if (CANCEL_RE.test(clean)) {
      return {
        route: "cancel_pending",
        intent: "cancel_confirmation",
        confidence: conf,
        requiresLlm: false,
        requiresConfirmation: false,
        allowExecution: true,
        reason: "pending_confirmation_cancelled_by_user",
      };
    }
    if (CONFIRM_RE.test(clean)) {
      return {
        route: "confirm_pending",
        intent: "confirm_token",
        confidence: conf,
        requiresLlm: false,
        requiresConfirmation: false,
        allowExecution: true,
        reason: "pending_confirmation_accepted_by_user",
      };
    }
  }

  // 2b. Active Personal OS clarification slot-filling follow-up (e.g., "Sore aja", "Jam 4", "Batal")
  if (input.hasPendingClarification) {
    return {
      route: "deterministic_pos",
      intent: "personal_os_clarification_followup",
      confidence: conf,
      requiresLlm: false,
      requiresConfirmation: false,
      allowExecution: true,
      reason: "pending_pos_clarification_followup",
    };
  }

  // 3. Quoted speech -> never fire deterministic commands, route to reasoning
  if (QUOTED_SPEECH_RE.test(clean)) {
    return {
      route: "llm_planner",
      intent: "quoted_statement",
      confidence: conf,
      requiresLlm: true,
      requiresConfirmation: false,
      allowExecution: true,
      reason: "quoted_speech_routed_to_reasoning",
    };
  }

  // 4. Explicit negations -> hard no-op (never mutate!)
  if (NEGATION_RE.test(clean)) {
    return {
      route: "no_op",
      intent: "negated_instruction",
      confidence: conf,
      requiresLlm: false,
      requiresConfirmation: false,
      allowExecution: false,
      reason: "negative_instruction_blocked",
    };
  }

  // 5. Hypothetical statements -> never mutate, pass to conversational LLM
  if (HYPOTHETICAL_RE.test(clean)) {
    return {
      route: "llm_planner",
      intent: "hypothetical_discussion",
      confidence: conf,
      requiresLlm: true,
      requiresConfirmation: false,
      allowExecution: true,
      reason: "hypothetical_routed_to_reasoning",
    };
  }

  // 5a. Emotional/everyday chat always routes to conversational reasoning; opinion/reflective queries
  // route to conversational reasoning unless Command Mode sees an explicit command or POS schedule lookup.
  const voiceMode = input.voiceMode ?? "command";
  if (
    (EMOTIONAL_OR_EVERYDAY_CHAT_RE.test(clean) && !EXPLICIT_IMPERATIVE_CMD_RE.test(clean)) ||
    (CONVERSATIONAL_INTENT_RE.test(clean) &&
      (voiceMode === "conversation" ||
        (!EXPLICIT_IMPERATIVE_CMD_RE.test(clean) && !READ_ONLY_POS_RE.test(clean))))
  ) {
    return {
      route: "llm_planner",
      intent: "conversational_reasoning",
      confidence: conf,
      requiresLlm: true,
      requiresConfirmation: false,
      allowExecution: true,
      reason: "conversation_mode_prioritized",
    };
  }

  // 5b. Context-aware repeat follow-up ("repeat that" / "ulangi")
  if (REPEAT_FOLLOWUP_RE.test(clean) && input.lastActionText) {
    const repeated = evaluateVoiceDecision({
      ...input,
      text: input.lastActionText,
      lastActionText: null,
    });
    if (repeated.route === "native_local" || repeated.route === "native_local_multi") {
      return {
        ...repeated,
        reason: "contextual_followup_repeat",
      };
    }
  }

  // 6a. Check single cohesive local workflows FIRST (browser multi-tab, Spotify workflow) before splitting clauses
  const directLocal = classifyIntent(clean);
  if (
    directLocal.provider === "native_local" &&
    (directLocal.capabilityId === "local.open_browser_tabs" ||
      directLocal.capabilityId === "local.spotify_workflow")
  ) {
    if (conf < MIN_MUTATION_CONFIDENCE) {
      return {
        route: "clarify",
        intent: directLocal.capabilityId,
        confidence: conf,
        requiresLlm: false,
        requiresConfirmation: false,
        allowExecution: false,
        reason: "low_confidence_local_workflow",
        localRoute: directLocal,
      };
    }
    return {
      route: "native_local",
      intent: directLocal.capabilityId,
      confidence: conf,
      requiresLlm: false,
      requiresConfirmation: false,
      allowExecution: true,
      reason: "deterministic_local_workflow",
      localRoute: directLocal,
    };
  }

  // 6b. Multi-step deterministic local commands ("open Chrome and mute the volume")
  const compoundSteps = splitCompoundLocalCommand(clean);
  if (compoundSteps && compoundSteps.length >= 2) {
    if (conf < MIN_MUTATION_CONFIDENCE) {
      return {
        route: "clarify",
        intent: "local.multi_step",
        confidence: conf,
        requiresLlm: false,
        requiresConfirmation: false,
        allowExecution: false,
        reason: "low_confidence_local_multi_step",
        compoundLocalSteps: compoundSteps,
      };
    }
    return {
      route: "native_local_multi",
      intent: "local.multi_step",
      confidence: conf,
      requiresLlm: false,
      requiresConfirmation: false,
      allowExecution: true,
      reason: "deterministic_local_multi_step",
      compoundLocalSteps: compoundSteps,
    };
  }

  // 6c. Cross-capability multi-step commands (e.g. "Open Chrome and create a reminder tomorrow at 8")
  if (/\s+(?:and\s+then|and|then|lalu|terus|kemudian)\s+/i.test(clean)) {
    const rawClauses = clean
      .replace(/^(?:(?:hey|hei|hi|hai|ok|okay)\s+)?friday[,:\s]+/i, "")
      .split(/\s+(?:and\s+then|and|then|lalu|terus|kemudian)\s+/i)
      .map((s) => s.trim())
      .filter(Boolean);
    if (rawClauses.length >= 2 && rawClauses.length <= 4) {
      const subDecisions = rawClauses.map((clause) => ({
        text: clause,
        decision: evaluateVoiceDecision({ text: clause, confidence: conf, isPartial: false }),
      }));
      const allDeterministic = subDecisions.every(
        (s) =>
          s.decision.allowExecution &&
          (s.decision.route === "native_local" || s.decision.route === "deterministic_pos"),
      );
      const hasLocal = subDecisions.some((s) => s.decision.route === "native_local");
      const hasPos = subDecisions.some((s) => s.decision.route === "deterministic_pos");
      if (allDeterministic && hasLocal && hasPos) {
        return {
          route: "cross_capability_multi",
          intent: "cross_capability.multi_step",
          confidence: conf,
          requiresLlm: false,
          requiresConfirmation: subDecisions.some((s) => s.decision.requiresConfirmation),
          allowExecution: true,
          reason: "cross_capability_local_and_pos",
          crossSteps: subDecisions,
        };
      }
    }
  }

  // 6d. Tier 1/2 Deterministic Local Commands (capabilityRouter.ts / LocalActionEngine)
  const localRoute = directLocal;
  if (localRoute.provider === "native_local") {
    if (localRoute.capabilityId === "security.blocked_high_risk") {
      return {
        route: "no_op",
        intent: localRoute.capabilityId,
        confidence: conf,
        requiresLlm: false,
        requiresConfirmation: true,
        allowExecution: false,
        reason: "high_risk_local_action_blocked",
        localRoute,
      };
    }
    if (localRoute.capabilityId === "local.device_diagnosis") {
      return {
        route: "local_diagnose_then_llm",
        intent: "local.device_diagnosis",
        confidence: conf,
        requiresLlm: true,
        requiresConfirmation: false,
        allowExecution: true,
        reason: "gather_local_metrics_for_diagnosis",
        localRoute,
      };
    }
    const isReadOnlyLocal =
      localRoute.capabilityId === "local.device_metrics" ||
      localRoute.capabilityId === "local.quick_calc";
    if (!isReadOnlyLocal && conf < MIN_MUTATION_CONFIDENCE) {
      return {
        route: "clarify",
        intent: localRoute.capabilityId,
        confidence: conf,
        requiresLlm: false,
        requiresConfirmation: false,
        allowExecution: false,
        reason: "low_confidence_local_mutation",
        localRoute,
      };
    }
    return {
      route: "native_local",
      intent: localRoute.capabilityId,
      confidence: conf,
      requiresLlm: false,
      requiresConfirmation: localRoute.capabilityId === "local.lock_pc",
      allowExecution: true,
      reason: "deterministic_local_capability",
      localRoute,
    };
  }

  // 6c. Explicit Web Search -> AOI web_search capability
  if (localRoute.provider === "aoi_vps" && localRoute.capabilityId === "aoi.web_search") {
    return {
      route: "llm_planner",
      intent: "aoi.web_search",
      confidence: conf,
      requiresLlm: true,
      requiresConfirmation: false,
      allowExecution: true,
      reason: "web_search_capability_requested",
      localRoute,
    };
  }

  // 7. Deterministic Personal OS Commands (/api/os/nl / UnifiedPersonalOS)
  if (DETERMINISTIC_POS_RE.test(clean)) {
    const isReadOnly = READ_ONLY_POS_RE.test(clean) && !RISKY_POS_RE.test(clean);
    const isRisky = RISKY_POS_RE.test(clean);
    if (!isReadOnly && conf < MIN_MUTATION_CONFIDENCE) {
      return {
        route: "clarify",
        intent: "personal_os_mutation",
        confidence: conf,
        requiresLlm: false,
        requiresConfirmation: isRisky,
        allowExecution: false,
        reason: "low_confidence_pos_mutation",
      };
    }
    return {
      route: "deterministic_pos",
      intent: isReadOnly ? "personal_os_read" : isRisky ? "personal_os_risky_mutation" : "personal_os_write",
      confidence: conf,
      requiresLlm: false,
      requiresConfirmation: isRisky,
      allowExecution: true,
      reason: isReadOnly ? "deterministic_pos_readonly" : "deterministic_pos_command",
    };
  }

  // 8. Conversational / Complex Reasoning -> Configured API LLM
  return {
    route: "llm_planner",
    intent: "conversational_reasoning",
    confidence: conf,
    requiresLlm: true,
    requiresConfirmation: false,
    allowExecution: true,
    reason: "requires_llm_reasoning",
  };
}

/**
 * Configurable Double-Esc detector for emergency voice/action cancellation.
 * - Single Esc returns false so normal single-Esc UI behavior is untouched.
 * - Two Esc presses within `windowMs` (default 450ms) return true and reset cleanly.
 */
export class DoubleEscDetector {
  private lastEscAt: number | null = null;

  constructor(private readonly windowMs = 450) {}

  public press(nowMs = performance.now()): boolean {
    if (this.lastEscAt !== null && nowMs - this.lastEscAt <= this.windowMs) {
      this.lastEscAt = null;
      return true;
    }
    this.lastEscAt = nowMs;
    return false;
  }

  public reset(): void {
    this.lastEscAt = null;
  }
}
