/**
 * Unified Cursor & Contextual Gaze Resolver for Friday Mk-II.
 *
 * Keeps all high-frequency cursor & target tracking completely outside React state
 * so pointer movement causes ZERO React re-renders.
 *
 * Implements:
 * - Priority resolution: article > chat > media > ui_hover > cursor > ambient
 * - Viewport-wide normalized cursor tracking (whole mascot stays floating in place)
 * - Eye-lead, head-follow mechanics with deadzone for small cursor movements
 * - Proximity-aware attention (subtle far tracking, attentive + curious tilt near Friday)
 * - Smooth target stabilization and graceful return to ambient gaze on viewport leave
 */

export type GazeTargetKind =
  | "article"
  | "chat"
  | "media"
  | "ui_hover"
  | "cursor"
  | "ambient";

const GAZE_PRIORITY: Record<GazeTargetKind, number> = {
  article: 50,
  chat: 40,
  media: 30,
  ui_hover: 20,
  cursor: 10,
  ambient: 0,
};

export interface GazeVector {
  /** Normalized horizontal look direction (-1 left .. +1 right). */
  nx: number;
  /** Normalized vertical look direction (-1 down .. +1 up). */
  ny: number;
  /** 0..1 proximity/attention strength (higher when target is close to Friday). */
  proximity: number;
  /** Timestamp (ms) when this target was last updated. */
  updatedAtMs: number;
  /** Optional auto-expiry timestamp (ms). */
  expiresAtMs?: number;
}

export interface ResolvedGazeFrame {
  activeKind: GazeTargetKind;
  /** Fast-tracking eye look offset (radians-equivalent for optical eyes). */
  eyeGaze: [number, number];
  /** Slower, subtler head follow-through [pitch, yaw, roll] in radians. */
  headFollow: [number, number, number];
  /** 0..1 cursor/target proximity attention. */
  proximity: number;
}

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v));

export class GazeResolver {
  private targets = new Map<GazeTargetKind, GazeVector>();
  private currentEye: [number, number] = [0, 0];
  private currentHead: [number, number, number] = [0, 0, 0];
  private activeKind: GazeTargetKind = "ambient";
  private lastSwitchAtMs = 0;

  // Ambient idle micro-saccades
  private ambientEye: [number, number] = [0, 0];
  private nextSaccadeAtSec = 3.2;

  public setTarget(
    kind: Exclude<GazeTargetKind, "ambient">,
    nx: number,
    ny: number,
    options?: { proximity?: number; ttlMs?: number; nowMs?: number },
  ): void {
    const now = options?.nowMs ?? Date.now();
    this.targets.set(kind, {
      nx: clamp(nx, -1, 1),
      ny: clamp(ny, -1, 1),
      proximity: clamp(options?.proximity ?? 0.5, 0, 1),
      updatedAtMs: now,
      expiresAtMs: options?.ttlMs ? now + options.ttlMs : undefined,
    });
  }

  public clearTarget(kind: Exclude<GazeTargetKind, "ambient">): void {
    this.targets.delete(kind);
  }

  /**
   * Maps viewport cursor coordinates relative to Friday's live center into normalized
   * local gaze coordinates + proximity strength.
   * Works across the entire viewport so Friday casually observes far cursors and
   * focuses more attentively when the cursor approaches.
   */
  public setCursorFromViewport(
    clientX: number,
    clientY: number,
    mascotCx: number,
    mascotCy: number,
    viewportW: number,
    viewportH: number,
    nowMs: number = Date.now(),
  ): void {
    const dx = clientX - mascotCx;
    const dy = clientY - mascotCy;
    const maxSpanX = Math.max(260, viewportW * 0.55);
    const maxSpanY = Math.max(220, viewportH * 0.55);

    // Non-linear response curve: responsive near Friday, smooth saturation across full screen
    const rawX = dx / maxSpanX;
    const rawY = -dy / maxSpanY;
    const nx = Math.tanh(rawX * 1.55);
    const ny = Math.tanh(rawY * 1.45);

    const dist = Math.hypot(dx, dy);
    const proximity = clamp(1 - dist / Math.max(360, Math.min(viewportW, viewportH) * 0.55), 0.15, 1);

    this.setTarget("cursor", nx, ny, { proximity, nowMs });
  }

  public clearCursor(): void {
    this.targets.delete("cursor");
  }

  public getActiveKind(): GazeTargetKind {
    return this.activeKind;
  }

  public step(
    dtSec: number,
    clockSec: number,
    nowMs: number,
    options: {
      reducedMotion: boolean;
      allowAmbientSaccades: boolean;
      eyeSensitivity?: number;
      headSensitivity?: number;
      rng: () => number;
    },
  ): ResolvedGazeFrame {
    // Expire any TTL-bounded gaze targets (e.g. brief UI hover or chat glance)
    for (const [kind, vec] of this.targets.entries()) {
      if (vec.expiresAtMs !== undefined && nowMs >= vec.expiresAtMs) {
        this.targets.delete(kind);
      }
    }

    // Resolve highest-priority active target
    let bestKind: GazeTargetKind = "ambient";
    let bestPriority = -1;
    let bestVec: GazeVector | null = null;

    for (const [kind, vec] of this.targets.entries()) {
      const prio = GAZE_PRIORITY[kind];
      if (prio > bestPriority) {
        bestPriority = prio;
        bestKind = kind;
        bestVec = vec;
      }
    }

    // Hysteresis: avoid jittery switching when dropping down to a lower-priority target within 160ms
    if (
      bestKind !== this.activeKind &&
      GAZE_PRIORITY[bestKind] < GAZE_PRIORITY[this.activeKind] &&
      nowMs - this.lastSwitchAtMs < 160
    ) {
      const prevVec = this.targets.get(this.activeKind);
      if (prevVec) {
        bestKind = this.activeKind;
        bestVec = prevVec;
      }
    }
    if (bestKind !== this.activeKind) {
      this.activeKind = bestKind;
      this.lastSwitchAtMs = nowMs;
    }

    // Ambient micro-saccades when resting
    if (!options.reducedMotion && options.allowAmbientSaccades && clockSec >= this.nextSaccadeAtSec) {
      this.nextSaccadeAtSec = clockSec + 2.2 + options.rng() * 3.0;
      this.ambientEye = [(options.rng() - 0.5) * 0.14, (options.rng() - 0.5) * 0.08];
    }

    const eyeSens = options.reducedMotion ? 0 : (options.eyeSensitivity ?? 1.0);
    const headSens = options.reducedMotion ? 0 : (options.headSensitivity ?? 1.0);

    let tgtEyeX = 0;
    let tgtEyeY = 0;
    let tgtPitch = 0;
    let tgtYaw = 0;
    let tgtRoll = 0;
    let proximity = 0;

    if (bestVec && !options.reducedMotion) {
      proximity = bestVec.proximity;
      // Attention gain: subtle when cursor is far (0.72), fuller & direct when near (1.0)
      const attentionGain = bestKind === "cursor" ? 0.72 + 0.28 * proximity : 0.92;

      // Eyes lead with crisp, unmistakable optical travel
      tgtEyeX = clamp(bestVec.nx * 0.42 * attentionGain * eyeSens, -0.44, 0.44);
      tgtEyeY = clamp(bestVec.ny * 0.34 * attentionGain * eyeSens, -0.34, 0.34);

      // Head follows with small deadzone (tiny cursor moves stay purely in the eyes!)
      const applyDeadzone = (v: number, dz: number) =>
        Math.abs(v) <= dz ? 0 : Math.sign(v) * ((Math.abs(v) - dz) / (1 - dz));
      const headX = applyDeadzone(bestVec.nx, 0.14);
      const headY = applyDeadzone(bestVec.ny, 0.14);

      // Head movement is gentler when cursor is far, more attentive when close
      const headGain = bestKind === "cursor" ? 0.52 + 0.48 * proximity : 0.85;
      tgtYaw = clamp(headX * 0.26 * headGain * headSens, -0.28, 0.28);
      tgtPitch = clamp(-headY * 0.17 * headGain * headSens, -0.18, 0.18);
      // Subtle curious head-tilt when cursor approaches close to Friday
      tgtRoll =
        bestKind === "cursor" && proximity > 0.62
          ? clamp(-headX * 0.075 * ((proximity - 0.62) / 0.38) * headSens, -0.09, 0.09)
          : 0;
    } else if (options.allowAmbientSaccades && !options.reducedMotion) {
      tgtEyeX = this.ambientEye[0];
      tgtEyeY = this.ambientEye[1];
    }

    // Eye-lead, head-follow interpolation speeds:
    // Eyes track briskly (13.5/s), head follows smoothly and deliberately (4.6/s)
    const eyeLerp = options.reducedMotion ? 1 : Math.min(1, dtSec * 13.5);
    const headLerp = options.reducedMotion ? 1 : Math.min(1, dtSec * 4.6);

    this.currentEye = [
      this.currentEye[0] + (tgtEyeX - this.currentEye[0]) * eyeLerp,
      this.currentEye[1] + (tgtEyeY - this.currentEye[1]) * eyeLerp,
    ];
    this.currentHead = [
      this.currentHead[0] + (tgtPitch - this.currentHead[0]) * headLerp,
      this.currentHead[1] + (tgtYaw - this.currentHead[1]) * headLerp,
      this.currentHead[2] + (tgtRoll - this.currentHead[2]) * headLerp,
    ];

    return {
      activeKind: this.activeKind,
      eyeGaze: [...this.currentEye] as [number, number],
      headFollow: [...this.currentHead] as [number, number, number],
      proximity,
    };
  }
}
