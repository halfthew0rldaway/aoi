/**
 * Coherent, priority-driven, interruptible Mascot Animation State Machine.
 *
 * Guarantees:
 * - Only ONE valid animation state controls the mascot at a time
 * - Lower-priority events NEVER override an active higher-priority state
 * - Higher-priority interruptions cancel stale timers cleanly (no delayed resume!)
 * - Zero unbounded queues or animation backlogs during rapid app switching
 */
import type { FridayExpression, MascotPose } from "../types";

export type MascotAnimState =
  | "idle"
  | "curious"
  | "greeting"
  | "speaking"
  | "listening"
  | "thinking"
  | "working"
  | "waiting"
  | "success"
  | "confused"
  | "needs_input"
  | "interrupted"
  | "recovering"
  | "away"
  | "returning"
  | "happy"
  | "focused"
  | "sleeping"
  | "notification"
  | "dismissed";

export const ANIM_PRIORITY: Record<MascotAnimState, number> = {
  dismissed: 120,
  notification: 100,
  interrupted: 96,
  needs_input: 92,
  listening: 85,
  speaking: 80,
  recovering: 70,
  working: 65,
  waiting: 62,
  greeting: 60,
  returning: 60,
  thinking: 55,
  confused: 52,
  success: 50,
  happy: 45,
  curious: 40,
  focused: 30,
  sleeping: 20,
  away: 18,
  idle: 10,
};

export const ANIM_DEFAULT_DURATION_MS: Record<MascotAnimState, number> = {
  idle: 0,
  curious: 3200,
  greeting: 4200,
  returning: 3600,
  speaking: 0, // held until speaking finishes or interrupted
  listening: 0, // held until listening finishes or interrupted
  thinking: 0, // held until thinking finishes or interrupted
  working: 0, // held until desktop task finishes or interrupted
  waiting: 0, // held until pending step/response resolves
  needs_input: 0, // held until user responds or cancels
  recovering: 0, // held until subsystem recovery finishes
  interrupted: 1100,
  success: 2200,
  confused: 2600,
  happy: 2200,
  focused: 0,
  sleeping: 0,
  away: 0,
  notification: 4500,
  dismissed: 650,
};

export interface MascotAnimSnapshot {
  state: MascotAnimState;
  pose: MascotPose;
  expression: FridayExpression;
  priority: number;
  generation: number;
  enteredAtMs: number;
  expiresAtMs: number | null;
}

export function animStateToPose(state: MascotAnimState): MascotPose {
  switch (state) {
    case "greeting":
      return "greeting";
    case "returning":
      return "welcome";
    case "speaking":
      return "talking";
    case "thinking":
    case "waiting":
    case "recovering":
      return "thinking";
    case "working":
    case "focused":
      return "working";
    case "success":
    case "happy":
      return "happy";
    case "sleeping":
    case "away":
      return "sleepy";
    case "notification":
    case "needs_input":
      return "reminder";
    case "curious":
    case "confused":
    case "interrupted":
      return "peek";
    case "dismissed":
      return "goodbye";
    case "listening":
    case "idle":
    default:
      return "idle";
  }
}

export function animStateToExpression(state: MascotAnimState): FridayExpression {
  switch (state) {
    case "greeting":
    case "returning":
    case "success":
    case "happy":
      return "happy";
    case "curious":
    case "waiting":
    case "confused":
    case "needs_input":
    case "recovering":
    case "notification":
      return "curious";
    case "interrupted":
      return "surprised";
    case "speaking":
      return "speaking";
    case "listening":
      return "listening";
    case "thinking":
    case "working":
      return "thinking";
    case "sleeping":
    case "away":
      return "sleepy";
    case "focused":
    case "dismissed":
    case "idle":
    default:
      return "neutral";
  }
}

export interface AnimTransitionResult {
  accepted: boolean;
  reason: string;
  snapshot: MascotAnimSnapshot;
}

/**
 * Pure controller (no DOM/timers required inside unit tests).
 * Callers wire a single timer matching `snapshot.expiresAtMs` and check `snapshot.generation`
 * before executing `expire(gen)`.
 */
export class MascotAnimFsm {
  private current: MascotAnimSnapshot = {
    state: "idle",
    pose: "idle",
    expression: "neutral",
    priority: ANIM_PRIORITY.idle,
    generation: 1,
    enteredAtMs: 0,
    expiresAtMs: null,
  };

  getSnapshot(): MascotAnimSnapshot {
    return { ...this.current };
  }

  request(
    nextState: MascotAnimState,
    opts?: {
      nowMs?: number;
      durationMs?: number;
      pose?: MascotPose;
      expression?: FridayExpression;
      force?: boolean;
    },
  ): AnimTransitionResult {
    const nowMs = opts?.nowMs ?? Date.now();

    // Auto-expire finished transient states before comparing priorities
    if (this.current.expiresAtMs !== null && nowMs >= this.current.expiresAtMs) {
      this.current = {
        state: "idle",
        pose: "idle",
        expression: "neutral",
        priority: ANIM_PRIORITY.idle,
        generation: this.current.generation + 1,
        enteredAtMs: nowMs,
        expiresAtMs: null,
      };
    }

    const nextPrio = ANIM_PRIORITY[nextState];
    const canPreempt = Boolean(opts?.force) || nextPrio >= this.current.priority;

    if (!canPreempt) {
      return {
        accepted: false,
        reason: `blocked_by_higher_priority:${this.current.state}`,
        snapshot: this.getSnapshot(),
      };
    }

    const dur = opts?.durationMs !== undefined ? opts.durationMs : ANIM_DEFAULT_DURATION_MS[nextState];
    const expiresAtMs = dur > 0 ? nowMs + dur : null;
    this.current = {
      state: nextState,
      pose: opts?.pose ?? animStateToPose(nextState),
      expression: opts?.expression ?? animStateToExpression(nextState),
      priority: nextPrio,
      generation: this.current.generation + 1,
      enteredAtMs: nowMs,
      expiresAtMs,
    };
    return {
      accepted: true,
      reason: nextState === "dismissed" ? "interrupted_by_dismiss" : "transitioned",
      snapshot: this.getSnapshot(),
    };
  }

  /** Safely clears transient state ONLY if the monotonic generation still matches! */
  expire(generation: number, nowMs = Date.now()): boolean {
    if (this.current.generation !== generation) {
      return false;
    }
    this.current = {
      state: "idle",
      pose: "idle",
      expression: "neutral",
      priority: ANIM_PRIORITY.idle,
      generation: this.current.generation + 1,
      enteredAtMs: nowMs,
      expiresAtMs: null,
    };
    return true;
  }

  /** Explicit interruption (e.g. voice barge-in or user closing bubble). */
  reset(nowMs = Date.now()): MascotAnimSnapshot {
    this.current = {
      state: "idle",
      pose: "idle",
      expression: "neutral",
      priority: ANIM_PRIORITY.idle,
      generation: this.current.generation + 1,
      enteredAtMs: nowMs,
      expiresAtMs: null,
    };
    return this.getSnapshot();
  }
}
