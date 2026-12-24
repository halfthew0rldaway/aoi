import { describe, expect, it } from "vitest";
import {
  ANIM_PRIORITY,
  animStateToExpression,
  animStateToPose,
  MascotAnimFsm,
  type MascotAnimState,
} from "../lib/mascotAnimFsm";

const ALL_STATES: MascotAnimState[] = [
  "idle",
  "curious",
  "greeting",
  "speaking",
  "listening",
  "thinking",
  "happy",
  "focused",
  "sleeping",
  "notification",
  "dismissed",
];

describe("MascotAnimFsm", () => {
  it("maps all 11 states to valid poses, expressions, and priorities", () => {
    for (const s of ALL_STATES) {
      expect(typeof ANIM_PRIORITY[s]).toBe("number");
      expect(animStateToPose(s).length).toBeGreaterThan(0);
      expect(animStateToExpression(s).length).toBeGreaterThan(0);
    }
    expect(ANIM_PRIORITY.dismissed).toBeGreaterThan(ANIM_PRIORITY.notification);
    expect(ANIM_PRIORITY.notification).toBeGreaterThan(ANIM_PRIORITY.listening);
    expect(ANIM_PRIORITY.listening).toBeGreaterThan(ANIM_PRIORITY.speaking);
    expect(ANIM_PRIORITY.speaking).toBeGreaterThan(ANIM_PRIORITY.greeting);
    expect(ANIM_PRIORITY.greeting).toBeGreaterThan(ANIM_PRIORITY.thinking);
    expect(ANIM_PRIORITY.thinking).toBeGreaterThan(ANIM_PRIORITY.idle);
  });

  it("blocks lower-priority transitions while higher-priority states are active", () => {
    const fsm = new MascotAnimFsm();
    const listening = fsm.request("listening", { nowMs: 1000 });
    expect(listening.accepted).toBe(true);

    const lowerGreet = fsm.request("greeting", { nowMs: 1200 });
    expect(lowerGreet.accepted).toBe(false);
    expect(fsm.getSnapshot().state).toBe("listening");

    const lowerIdle = fsm.request("idle", { nowMs: 1300 });
    expect(lowerIdle.accepted).toBe(false);
    expect(fsm.getSnapshot().state).toBe("listening");

    const higherNotif = fsm.request("notification", { nowMs: 1400 });
    expect(higherNotif.accepted).toBe(true);
    expect(fsm.getSnapshot().state).toBe("notification");
  });

  it("ignores stale expire(oldGen) timers after interruption", () => {
    const fsm = new MascotAnimFsm();
    const greet = fsm.request("greeting", { nowMs: 1000, durationMs: 4000 });
    const oldGen = greet.snapshot.generation;

    const speaking = fsm.request("speaking", { nowMs: 1500 });
    expect(speaking.accepted).toBe(true);
    expect(speaking.snapshot.generation).toBeGreaterThan(oldGen);

    // Late timer from the cancelled greeting must NOT reset speaking!
    expect(fsm.expire(oldGen, 5000)).toBe(false);
    expect(fsm.getSnapshot().state).toBe("speaking");

    // Current generation expire works cleanly
    expect(fsm.expire(speaking.snapshot.generation, 5200)).toBe(true);
    expect(fsm.getSnapshot().state).toBe("idle");
  });

  it("interrupts cleanly on dismissal and leaves zero backlog under rapid switches", () => {
    const fsm = new MascotAnimFsm();
    fsm.request("greeting", { nowMs: 1000, durationMs: 4000 });
    const dismiss = fsm.request("dismissed", { nowMs: 1100, durationMs: 300 });
    expect(dismiss.accepted).toBe(true);
    expect(dismiss.reason).toBe("interrupted_by_dismiss");

    // Auto-expires on next request once elapsed
    const after = fsm.request("curious", { nowMs: 1500, durationMs: 2000 });
    expect(after.accepted).toBe(true);

    // Rapid burst of requests leaves only the single current state
    for (let i = 0; i < 40; i++) {
      fsm.request(i % 2 === 0 ? "greeting" : "happy", { nowMs: 1600 + i * 10 });
    }
    expect(fsm.getSnapshot().state).toBe("greeting");
    fsm.reset(3000);
    expect(fsm.getSnapshot().state).toBe("idle");
  });
});
