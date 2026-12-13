/**
 * Semantic Answer-Delivery & Conversational Rhythm Engine for Friday Mk-II.
 *
 * Classifies streamed and completed assistant answers using fast, deterministic
 * local heuristics (zero LLM calls) and schedules restrained sentence-level
 * conversational gestures so Friday stays actively expressive while answering
 * without fabricating lip-sync or jittering per token.
 */

import type { ExpressionId } from "./expressions";

export type AnswerTone =
  | "explaining"
  | "direct_answer"
  | "asking_clarification"
  | "uncertain"
  | "good_news"
  | "error_warning"
  | "playful";

export interface AnswerToneResult {
  tone: AnswerTone;
  expression: ExpressionId;
  hasEmphasis: boolean;
}

export interface ConversationBeat {
  phase: "answer_open" | "answer_continue" | "answer_emphasis" | "answer_complete";
  tone: AnswerTone;
  expression: ExpressionId;
  sequenceId: string;
  note: string;
}

/**
 * Lightweight deterministic semantic classifier for assistant answers.
 * Never modifies the answer; runs in <0.1ms with zero external calls.
 */
export function classifyAnswerTone(text: string): AnswerToneResult {
  const sample = text.trim();
  const lower = sample.toLowerCase();
  const hasEmphasis =
    /(^|\n)#{1,3}\s|\*\*[^*]{4,}\*\*|!(\s|$)/m.test(sample);

  // 1. Warnings / errors / risks
  if (
    /\b(error|failed|failure|warning|caution|risk|broken|unable to|cannot|gagal|bahaya|hati-hati|peringatan)\b/.test(
      lower,
    )
  ) {
    return { tone: "error_warning", expression: "concerned", hasEmphasis };
  }

  // 2. Asking a clarifying question at the end
  if (/\?\s*$/.test(sample) && sample.length < 420) {
    return { tone: "asking_clarification", expression: "curious", hasEmphasis };
  }

  // 3. Good news / task completed / positive outcome
  if (
    /\b(done|fixed|deployed|passed|success|succeeded|completed|ready|berhasil|selesai|aman|live)\b/.test(
      lower,
    )
  ) {
    return { tone: "good_news", expression: "happy", hasEmphasis };
  }

  // 4. Playful / lighthearted remarks
  if (/\b(haha|hehe|wkwk|plot twist|fun fact|spoiler|pro tip|nice try)\b/.test(lower)) {
    return { tone: "playful", expression: "mischievous", hasEmphasis };
  }

  // 5. Uncertainty / trade-offs / depends
  if (/\b(might|maybe|unclear|depends|not sure|possibly|mungkin|tergantung|belum pasti)\b/.test(lower)) {
    return { tone: "uncertain", expression: "wondering", hasEmphasis };
  }

  // 6. Structured explanation (lists, code, headings, causal phrasing)
  if (
    sample.length > 140 ||
    /\b(because|here's how|steps|architecture|karena|caranya|langkah)\b/.test(lower) ||
    /(^|\n)\s*[-*1-9]\.?\s+/.test(sample)
  ) {
    return { tone: "explaining", expression: "interested", hasEmphasis };
  }

  return { tone: "direct_answer", expression: "subtle_smile", hasEmphasis };
}

const CONTINUE_GESTURES = [
  "convo_small_nod",
  "convo_explanatory_tilt",
  "convo_double_nod",
];

export class ConversationAnimationEngine {
  private delivering = false;
  private lastBeatAtMs = 0;
  private lastGestureId: string | null = null;
  private lastSentenceCount = 0;
  private currentTone: AnswerTone = "direct_answer";
  private rng: () => number;

  constructor(rng: () => number = Math.random) {
    this.rng = rng;
  }

  public isDelivering(): boolean {
    return this.delivering;
  }

  public reset(): void {
    this.delivering = false;
    this.lastBeatAtMs = 0;
    this.lastSentenceCount = 0;
    this.currentTone = "direct_answer";
  }

  private pickContinueGesture(tone: AnswerTone, hasEmphasis: boolean): string {
    if (hasEmphasis) return "convo_emphasis_lift";
    if (tone === "uncertain") return "convo_shrug_tilt";
    if (tone === "asking_clarification") return "curious_head_tilt";
    const pool = CONTINUE_GESTURES.filter((g) => g !== this.lastGestureId);
    const chosen = pool[Math.floor(this.rng() * pool.length)] ?? CONTINUE_GESTURES[0];
    this.lastGestureId = chosen;
    return chosen;
  }

  /**
   * Called on throttled streaming chunks (NOT every token).
   * Returns a ConversationBeat on first meaningful content or at spaced sentence boundaries.
   */
  public onStreamChunk(accumulatedText: string, nowMs: number): ConversationBeat | null {
    const trimmed = accumulatedText.trim();
    if (trimmed.length < 16) return null;

    const { tone, expression, hasEmphasis } = classifyAnswerTone(trimmed);
    this.currentTone = tone;

    // 1. First meaningful content -> transition cleanly from Thinking into Delivering Answer
    if (!this.delivering) {
      this.delivering = true;
      this.lastBeatAtMs = nowMs;
      this.lastSentenceCount = (trimmed.match(/[.!?\n]+/g) || []).length;
      const openSeq =
        tone === "error_warning"
          ? "concerned_gentle_dip"
          : tone === "asking_clarification"
            ? "curious_head_tilt"
            : "convo_welcoming_open";
      this.lastGestureId = openSeq;
      return {
        phase: "answer_open",
        tone,
        expression,
        sequenceId: openSeq,
        note: "Delivering answer",
      };
    }

    // 2. Conversational rhythm on sentence/paragraph boundaries (min 2.6s spacing, never per-token)
    const sentenceCount = (trimmed.match(/[.!?\n]+/g) || []).length;
    if (sentenceCount > this.lastSentenceCount && nowMs - this.lastBeatAtMs >= 2600) {
      this.lastSentenceCount = sentenceCount;
      this.lastBeatAtMs = nowMs;
      const seqId = this.pickContinueGesture(tone, hasEmphasis);
      return {
        phase: hasEmphasis ? "answer_emphasis" : "answer_continue",
        tone,
        expression,
        sequenceId: seqId,
        note: hasEmphasis ? "Emphasizing key point" : "Explaining",
      };
    }

    return null;
  }

  /**
   * Called when streaming completes so Friday performs an appropriate finishing gesture.
   */
  public onAnswerComplete(finalText?: string): ConversationBeat {
    const { tone, expression } = finalText
      ? classifyAnswerTone(finalText)
      : { tone: this.currentTone, expression: "proud" as ExpressionId };

    this.delivering = false;
    this.lastSentenceCount = 0;

    const finishExpr: ExpressionId =
      tone === "error_warning"
        ? "concerned"
        : tone === "asking_clarification"
          ? "curious"
          : tone === "playful"
            ? "smug"
            : tone === "good_news"
              ? "happy"
              : "proud";

    const finishSeq =
      tone === "error_warning"
        ? "concerned_gentle_dip"
        : tone === "good_news"
          ? "happy_warm_sparkle"
          : "convo_finish_nod";

    return {
      phase: "answer_complete",
      tone,
      expression: finishExpr || expression,
      sequenceId: finishSeq,
      note: "Answer complete",
    };
  }
}
