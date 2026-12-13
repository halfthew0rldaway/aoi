/**
 * Autonomous Locomotion & Safe-Positioning Engine for Friday Mk-II.
 *
 * Allows Friday to independently choose safe, unobstructed viewport anchors
 * during idle wandering, boredom drift, or curious exploration — with
 * eye-first anticipation (looks toward destination before moving) and
 * automatic yielding to higher-priority user interactions or open modals.
 */

export type LocomotionMode =
  | "rest"
  | "idle_wander"
  | "curious_approach"
  | "article"
  | "media_glance"
  | "media_recoil";

export interface SafeAnchor {
  id: string;
  /** Normalized X ratio inside safe viewport bounds (0..1). */
  rx: number;
  /** Normalized Y ratio inside safe viewport bounds (0..1). */
  ry: number;
}

export const SAFE_WANDER_ANCHORS: readonly SafeAnchor[] = [
  { id: "rest_bottom_right", rx: 0.96, ry: 0.94 },
  { id: "edge_mid_right", rx: 0.96, ry: 0.56 },
  { id: "edge_upper_right", rx: 0.95, ry: 0.22 },
  { id: "edge_lower_mid_right", rx: 0.74, ry: 0.94 },
  { id: "edge_upper_mid_right", rx: 0.78, ry: 0.16 },
];

export interface WanderStepDecision {
  anchor: SafeAnchor;
  /** Direction vector (-1..1) from current anchor toward destination so eyes/head lead the body. */
  lookDirection: [number, number];
  note: string;
}

export class AutonomousLocomotionEngine {
  private currentAnchor: SafeAnchor = SAFE_WANDER_ANCHORS[0];
  private lastAnchorId: string = SAFE_WANDER_ANCHORS[0].id;
  private nextWanderAtMs = 0;
  private rng: () => number;

  constructor(rng: () => number = Math.random) {
    this.rng = rng;
  }

  public getCurrentAnchor(): SafeAnchor {
    return this.currentAnchor;
  }

  public resetToRest(nowMs: number): boolean {
    const changed = this.currentAnchor.id !== SAFE_WANDER_ANCHORS[0].id;
    this.currentAnchor = SAFE_WANDER_ANCHORS[0];
    this.nextWanderAtMs = nowMs + 28_000;
    return changed;
  }

  /**
   * Selects a nearby, non-repeating safe anchor for subtle autonomous wandering
   * during idle/boredom periods.
   */
  public chooseNextWanderAnchor(nowMs: number, force = false): WanderStepDecision | null {
    if (!force && nowMs < this.nextWanderAtMs) return null;

    // Periodically return to the comfortable default resting corner
    const shouldReturnHome = this.currentAnchor.id !== SAFE_WANDER_ANCHORS[0].id && this.rng() < 0.35;
    let next: SafeAnchor;
    if (shouldReturnHome) {
      next = SAFE_WANDER_ANCHORS[0];
    } else {
      const candidates = SAFE_WANDER_ANCHORS.filter(
        (a) => a.id !== this.currentAnchor.id && a.id !== this.lastAnchorId,
      );
      const pool = candidates.length > 0 ? candidates : SAFE_WANDER_ANCHORS.filter((a) => a.id !== this.currentAnchor.id);
      next = pool[Math.floor(this.rng() * pool.length)] ?? SAFE_WANDER_ANCHORS[0];
    }

    const dx = next.rx - this.currentAnchor.rx;
    const dy = -(next.ry - this.currentAnchor.ry); // screen Y down -> gaze Y up
    const mag = Math.max(0.01, Math.hypot(dx, dy));
    const lookDirection: [number, number] = [
      Math.max(-0.85, Math.min(0.85, (dx / mag) * 0.72)),
      Math.max(-0.65, Math.min(0.65, (dy / mag) * 0.55)),
    ];

    this.lastAnchorId = this.currentAnchor.id;
    this.currentAnchor = next;
    this.nextWanderAtMs = nowMs + 24_000 + this.rng() * 18_000;

    return {
      anchor: next,
      lookDirection,
      note: next.id === SAFE_WANDER_ANCHORS[0].id ? "Returning to rest perch" : "Drifting to new perch",
    };
  }
}
