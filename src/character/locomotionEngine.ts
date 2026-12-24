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
  | "media_recoil"
  | "context_perch";

export interface ObstacleRect {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

export interface SafeAnchor {
  id: string;
  label?: string;
  kind?: "rest" | "perch" | "peek";
  /** Normalized X ratio inside safe viewport bounds (0..1). */
  rx: number;
  /** Normalized Y ratio inside safe viewport bounds (0..1). */
  ry: number;
}

export const SAFE_WANDER_ANCHORS: readonly SafeAnchor[] = [
  { id: "rest_bottom_right", label: "Bottom Right", kind: "rest", rx: 0.96, ry: 0.94 },
  { id: "edge_mid_right", label: "Right Edge", kind: "perch", rx: 0.97, ry: 0.56 },
  { id: "edge_upper_right", label: "Top Right", kind: "perch", rx: 0.96, ry: 0.22 },
  { id: "edge_lower_mid_right", label: "Lower Shelf", kind: "perch", rx: 0.76, ry: 0.94 },
  { id: "edge_upper_mid_right", label: "Upper Margin", kind: "perch", rx: 0.80, ry: 0.14 },
  { id: "rest_bottom_left", label: "Bottom Left", kind: "perch", rx: 0.05, ry: 0.92 },
  { id: "peek_right", label: "Right Peek", kind: "peek", rx: 1.0, ry: 0.44 },
  { id: "peek_left", label: "Left Peek", kind: "peek", rx: 0.0, ry: 0.46 },
];

export const CONTEXT_PERCH_MAP = {
  reminders: SAFE_WANDER_ANCHORS[2], // upper-right near notification/reminders area
  notification: SAFE_WANDER_ANCHORS[2],
  chat: SAFE_WANDER_ANCHORS[0], // calm bottom-right perch clear of composer
  focus: SAFE_WANDER_ANCHORS[6], // subtle right peekaboo edge during deep focus
  rest: SAFE_WANDER_ANCHORS[0],
} as const;

export function findAnchorById(id: string | null | undefined): SafeAnchor | null {
  if (!id) return null;
  return SAFE_WANDER_ANCHORS.find((a) => a.id === id) ?? null;
}

export function findNearestSafeAnchor(rx: number, ry: number): SafeAnchor {
  let best = SAFE_WANDER_ANCHORS[0];
  let bestDist = Infinity;
  for (const anchor of SAFE_WANDER_ANCHORS) {
    if (anchor.kind === "peek") continue;
    const dist = Math.hypot(anchor.rx - rx, anchor.ry - ry);
    if (dist < bestDist) {
      bestDist = dist;
      best = anchor;
    }
  }
  return best;
}

/**
 * Resolves a mascot top-left coordinate clear of real UI obstacles (composer, modals,
 * nav bars) while staying strictly inside the safe viewport envelope.
 */
export function resolveObstacleFreePosition(
  target: { x: number; y: number },
  size: number,
  bounds: { minX: number; maxX: number; minY: number; maxY: number },
  obstacles: readonly ObstacleRect[],
): { x: number; y: number } {
  const clamp = (x: number, y: number) => ({
    x: Math.max(bounds.minX, Math.min(bounds.maxX, x)),
    y: Math.max(bounds.minY, Math.min(bounds.maxY, y)),
  });
  let pos = clamp(target.x, target.y);
  for (let pass = 0; pass < 2; pass += 1) {
    for (const obs of obstacles) {
      const mx = pos.x + size;
      const my = pos.y + size;
      const overlaps = pos.x < obs.right && mx > obs.left && pos.y < obs.bottom && my > obs.top;
      if (!overlaps) continue;
      // Prefer nudging upward above a bottom composer, or sideways if tall sidebar
      const obsH = obs.bottom - obs.top;
      const obsW = obs.right - obs.left;
      if (obs.top > bounds.minY + size && obsW > obsH * 1.4) {
        pos = clamp(pos.x, obs.top - size - 10);
      } else if (obs.left > bounds.minX + size * 0.5) {
        pos = clamp(obs.left - size - 10, pos.y);
      } else {
        pos = clamp(obs.right + 10, pos.y);
      }
    }
  }
  return pos;
}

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

  public setAnchor(anchor: SafeAnchor, nowMs: number, pauseWanderMs = 30_000): boolean {
    const changed = this.currentAnchor.id !== anchor.id;
    this.lastAnchorId = this.currentAnchor.id;
    this.currentAnchor = anchor;
    this.nextWanderAtMs = nowMs + pauseWanderMs;
    return changed;
  }

  public resetToRest(nowMs: number): boolean {
    const changed = this.currentAnchor.id !== SAFE_WANDER_ANCHORS[0].id;
    this.currentAnchor = SAFE_WANDER_ANCHORS[0];
    this.nextWanderAtMs = nowMs + 28_000;
    return changed;
  }

  public chooseContextualAnchor(
    context: keyof typeof CONTEXT_PERCH_MAP,
    nowMs: number,
  ): WanderStepDecision {
    const target = CONTEXT_PERCH_MAP[context];
    const dx = target.rx - this.currentAnchor.rx;
    const dy = -(target.ry - this.currentAnchor.ry);
    const mag = Math.max(0.01, Math.hypot(dx, dy));
    this.lastAnchorId = this.currentAnchor.id;
    this.currentAnchor = target;
    this.nextWanderAtMs = nowMs + 34_000;
    return {
      anchor: target,
      lookDirection: [
        Math.max(-0.85, Math.min(0.85, (dx / mag) * 0.72)),
        Math.max(-0.65, Math.min(0.65, (dy / mag) * 0.55)),
      ],
      note: target.kind === "peek" ? "Peeking quietly from edge" : `Perching near ${target.label ?? context}`,
    };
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
      note:
        next.kind === "peek"
          ? "Peeking from the edge"
          : next.id === SAFE_WANDER_ANCHORS[0].id
            ? "Returning to rest perch"
            : "Drifting to new perch",
    };
  }
}
