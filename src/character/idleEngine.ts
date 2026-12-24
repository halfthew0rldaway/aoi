/**
 * Time-aware idle personality engine & short-lived interaction memory for Friday Mk-II.
 *
 * Uses wall-clock elapsed inactivity (resilient to suspended browser tabs) and
 * weighted non-repetitive variation so Friday naturally transitions from attentive
 * neutral -> contemplative -> mildly bored -> sleepy -> deep low-motion rest.
 */

import type { BehaviorConfig } from "./behaviorConfig";
import type { ExpressionId } from "./expressions";

export type IdleStage = "active" | "contemplative" | "mildly_bored" | "sleepy" | "deep_rest";

export interface IdleBeatDecision {
  stage: IdleStage;
  expression: ExpressionId;
  durationMs: number;
  note: string;
  /** Motion scale multiplier (1 = normal levitation, lower in deep rest). */
  motionScale: number;
}

interface WeightedBeat {
  expression: ExpressionId;
  weight: number;
  durationMs: number;
  note: string;
}

const STAGE_BEATS: Record<Exclude<IdleStage, "active">, WeightedBeat[]> = {
  contemplative: [
    { expression: "curious", weight: 3, durationMs: 4200, note: "Looking around" },
    { expression: "wondering", weight: 3, durationMs: 4600, note: "Contemplating" },
    { expression: "head_tilt", weight: 2.5, durationMs: 3600, note: "Curious tilt" },
    { expression: "looking_away", weight: 2, durationMs: 3800, note: "Scanning workspace" },
    { expression: "relaxed", weight: 2, durationMs: 4400, note: "Calmly hovering" },
  ],
  mildly_bored: [
    { expression: "bored", weight: 3.5, durationMs: 6200, note: "Mildly bored" },
    { expression: "slow_blink", weight: 2.5, durationMs: 2600, note: "Slow blink" },
    { expression: "side_eye", weight: 2.5, durationMs: 4000, note: "Glancing sideways" },
    { expression: "unimpressed", weight: 2, durationMs: 4600, note: "Waiting around" },
    { expression: "looking_away", weight: 2, durationMs: 4400, note: "Daydreaming" },
  ],
  sleepy: [
    { expression: "sleepy", weight: 4, durationMs: 7500, note: "Getting sleepy" },
    { expression: "slow_blink", weight: 2.5, durationMs: 3000, note: "Heavy eyelids" },
    { expression: "bored", weight: 2, durationMs: 5200, note: "Drowsy" },
    { expression: "relaxed", weight: 1.5, durationMs: 4800, note: "Resting optics" },
  ],
  deep_rest: [
    { expression: "sleepy", weight: 5, durationMs: 12000, note: "Low-power rest" },
    { expression: "slow_blink", weight: 1.5, durationMs: 3200, note: "Resting" },
  ],
};

export function pickWeightedNonRepeating<T extends { weight: number }>(
  items: T[],
  lastPicked: T | null,
  rng: () => number,
): T {
  const candidates = items.length > 1 && lastPicked ? items.filter((item) => item !== lastPicked) : items;
  const total = candidates.reduce((acc, item) => acc + Math.max(0.01, item.weight), 0);
  let r = rng() * total;
  for (const item of candidates) {
    r -= Math.max(0.01, item.weight);
    if (r <= 0) return item;
  }
  return candidates[candidates.length - 1];
}

export class IdleBehaviorEngine {
  private lastActivityAtMs: number;
  private currentStage: IdleStage = "active";
  private nextBeatAtMs = 0;
  private lastBeat: WeightedBeat | null = null;
  private rng: () => number;

  // Short-lived interaction memory
  private visitedSurfaces = new Set<string>();
  private recentMediaStartTimes: number[] = [];

  constructor(nowMs: number, rng: () => number = Math.random) {
    this.lastActivityAtMs = nowMs;
    this.rng = rng;
  }

  public getStage(): IdleStage {
    return this.currentStage;
  }

  public getInactiveSeconds(nowMs: number): number {
    return Math.max(0, (nowMs - this.lastActivityAtMs) / 1000);
  }

  /**
   * Resets inactivity timer on meaningful intentional interaction
   * (typing, clicking, sending a message, navigation, media changes).
   * Raw pointer movement alone does NOT call this.
   */
  public recordMeaningfulActivity(nowMs: number): void {
    this.lastActivityAtMs = nowMs;
    this.currentStage = "active";
    this.nextBeatAtMs = 0;
  }

  /** Tracks visited AOI surfaces so Friday only shows first-visit curiosity once per session. */
  public recordSurfaceVisit(surfaceId: string): { isFirstVisit: boolean } {
    if (!surfaceId) return { isFirstVisit: false };
    const isFirstVisit = !this.visitedSurfaces.has(surfaceId);
    this.visitedSurfaces.add(surfaceId);
    return { isFirstVisit };
  }

  /** Tracks rapid video switches (returns count within last 18s). */
  public recordMediaSwitch(nowMs: number): number {
    const cutoff = nowMs - 18_000;
    this.recentMediaStartTimes = this.recentMediaStartTimes.filter((t) => t >= cutoff);
    this.recentMediaStartTimes.push(nowMs);
    return this.recentMediaStartTimes.length;
  }

  public computeStage(nowMs: number, config: BehaviorConfig): IdleStage {
    const sec = this.getInactiveSeconds(nowMs);
    const s = config.idleStagesSec;
    if (sec >= s.deepRest) return "deep_rest";
    if (sec >= s.sleepy) return "sleepy";
    if (sec >= s.mildlyBored) return "mildly_bored";
    if (sec >= s.contemplative) return "contemplative";
    return "active";
  }

  public getMotionScale(stage: IdleStage): number {
    switch (stage) {
      case "deep_rest":
        return 0.35;
      case "sleepy":
        return 0.62;
      case "mildly_bored":
        return 0.82;
      default:
        return 1.0;
    }
  }

  /**
   * Evaluates whether a new idle stage transition or personality beat should fire.
   * Returns null when no change is needed so React state stays quiet.
   */
  public evaluate(nowMs: number, config: BehaviorConfig): IdleBeatDecision | null {
    const nextStage = this.computeStage(nowMs, config);
    const stageChanged = nextStage !== this.currentStage;
    this.currentStage = nextStage;

    if (!config.reactionsEnabled || config.idlePersonalityIntensity <= 0.05) {
      return null;
    }

    if (nextStage === "active") {
      return null;
    }

    // Fire immediately when entering a new deeper idle stage, or when beat cooldown elapses
    if (!stageChanged && nowMs < this.nextBeatAtMs) {
      return null;
    }

    const pool = STAGE_BEATS[nextStage];
    const beat = pickWeightedNonRepeating(pool, this.lastBeat, this.rng);
    this.lastBeat = beat;

    // Schedule next beat with bounded cooldown scaled by idleFrequency & intensity
    const baseCooldownMs =
      nextStage === "deep_rest"
        ? 28_000
        : nextStage === "sleepy"
          ? 18_000
          : nextStage === "mildly_bored"
            ? 15_000
            : 13_000;
    const freqFactor = 1.65 - (config.idleFrequency ?? config.idlePersonalityIntensity) * 0.85;
    const jitter = 0.8 + this.rng() * 0.45;
    this.nextBeatAtMs = nowMs + beat.durationMs + baseCooldownMs * freqFactor * jitter;

    return {
      stage: nextStage,
      expression: beat.expression,
      durationMs: beat.durationMs,
      note: beat.note,
      motionScale: this.getMotionScale(nextStage) * (0.55 + config.idlePersonalityIntensity * 0.45),
    };
  }
}
