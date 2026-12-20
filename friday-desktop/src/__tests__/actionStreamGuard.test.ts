import { describe, expect, it, vi } from "vitest";
import {
  ActionStreamGuard,
  TextStreamGuard,
  type GuardedActionRecord,
} from "../lib/actionStreamGuard";
import { VoiceTurnClock } from "../lib/voiceClock";

describe("Phase C: Stream Consistency (TextStreamGuard)", () => {
  it("deduplicates repeated chunks and reassembles out-of-order chunks cleanly", () => {
    const g = new TextStreamGuard();
    expect(g.feed({ text: "hello ", offset: 0, attempt: 0 })).toBe("hello ");
    // Duplicate chunk -> dropped
    expect(g.feed({ text: "hello ", offset: 0, attempt: 0 })).toBe("");
    expect(g.repeats).toBe(1);
    // Out-of-order chunk -> buffered until gap arrives
    expect(g.feed({ text: "!", offset: 11, attempt: 0 })).toBe("");
    expect(g.reordered).toBe(1);
    expect(g.missingCount).toBe(1);
    // Gap fills -> drains both cleanly in order!
    expect(g.feed({ text: "world", offset: 6, attempt: 0 })).toBe("world!");
    expect(g.emittedText).toBe("hello world!");
    expect(g.diverged).toBeNull();
  });

  it("handles identical retry without re-emitting, and halts immediately on divergent retry", () => {
    const g1 = new TextStreamGuard();
    expect(g1.feed({ text: "step1\n", offset: 0, attempt: 0 })).toBe("step1\n");
    // Identical retry -> emits ONLY new suffix beyond already-emitted text
    expect(g1.feed({ text: "step1\nstep2\n", offset: 0, attempt: 1 })).toBe("step2\n");
    expect(g1.restarts).toBe(1);
    expect(g1.diverged).toBeNull();

    // Divergent retry -> halts turn immediately!
    const g2 = new TextStreamGuard();
    expect(g2.feed({ text: "step1\n", offset: 0, attempt: 0 })).toBe("step1\n");
    expect(g2.feed({ text: "DIFFERENT\n", offset: 0, attempt: 1 })).toBe("");
    expect(g2.diverged).toBe("retry_diverged_from_emitted_prefix");
    expect(g2.feed({ text: "more", offset: 10, attempt: 1 })).toBe("");
  });
});

describe("Phase C: ActionStreamGuard Validation, Dependencies & Confirmation", () => {
  it("rejects malformed/incomplete JSON frames and never executes partial payloads", () => {
    const guard = new ActionStreamGuard("turn-1", 1);
    // Partial JSON without newline -> buffered, 0 actions emitted
    expect(guard.feedActionFrameChunk('{"actionId":"a1"', 1)).toEqual([]);
    // Malformed JSON line -> rejected
    const bad = guard.feedActionFrameChunk("not-json\n", 1);
    expect(bad[0]?.status).toBe("rejected");
    expect(bad[0]?.error).toBe("malformed_action_json");
    // Incomplete schema -> rejected
    const inc = guard.submitAction({ actionId: "a2", capability: "" }, 1);
    expect(inc?.status).toBe("rejected");
    expect(inc?.error).toBe("invalid_action_schema");
  });

  it("prevents duplicate action identity while allowing distinct actions with similar args", async () => {
    const guard = new ActionStreamGuard("turn-2", 1);
    const a1 = guard.submitAction(
      { turnId: "turn-2", stepIndex: 0, actionId: "a1", capability: "local.open_folder", args: { folder: "d:/dev" }, riskTier: "low", idempotencyKey: "k1" },
      1,
    );
    const dup = guard.submitAction(
      { turnId: "turn-2", stepIndex: 0, actionId: "a1", capability: "local.open_folder", args: { folder: "d:/dev" }, riskTier: "low", idempotencyKey: "k1" },
      1,
    );
    const distinct = guard.submitAction(
      { turnId: "turn-2", stepIndex: 1, actionId: "a2", capability: "local.open_folder", args: { folder: "d:/dev" }, riskTier: "low", idempotencyKey: "k2" },
      1,
    );
    expect(a1?.actionId).toBe("a1");
    expect(dup).toBe(a1);
    expect(distinct?.actionId).toBe("a2");

    const exec = vi.fn(async () => ({ executed: true, persisted: true }));
    await guard.executeReady(exec, () => 1);
    expect(exec).toHaveBeenCalledTimes(2);
  });

  it("enforces dependency order, rejects missing or failed prerequisites, and enforces single-use confirmation tokens", async () => {
    const guard = new ActionStreamGuard("turn-3", 1);
    guard.submitAction({ turnId: "turn-3", stepIndex: 0, actionId: "ok1", capability: "read", args: {}, riskTier: "low", idempotencyKey: "i1" }, 1);
    guard.submitAction({ turnId: "turn-3", stepIndex: 1, actionId: "dep_ok", capability: "read", args: {}, dependsOn: ["ok1"], riskTier: "low", idempotencyKey: "i2" }, 1);
    guard.submitAction({ turnId: "turn-3", stepIndex: 2, actionId: "dep_missing", capability: "read", args: {}, dependsOn: ["nonexistent"], riskTier: "low", idempotencyKey: "i3" }, 1);
    guard.submitAction({ turnId: "turn-3", stepIndex: 3, actionId: "will_fail", capability: "fail_me", args: {}, riskTier: "low", idempotencyKey: "i4" }, 1);
    guard.submitAction({ turnId: "turn-3", stepIndex: 4, actionId: "after_fail", capability: "read", args: {}, dependsOn: ["will_fail"], riskTier: "low", idempotencyKey: "i5" }, 1);
    // Risky without token -> awaiting_confirmation
    guard.submitAction({ turnId: "turn-3", stepIndex: 5, actionId: "risky_no_tok", capability: "delete", args: {}, riskTier: "high", idempotencyKey: "i6" }, 1);
    // Risky with valid token -> executes once
    guard.submitAction({ turnId: "turn-3", stepIndex: 6, actionId: "risky_ok", capability: "delete", args: {}, riskTier: "high", idempotencyKey: "i7", confirmationToken: "cfm-abc" }, 1);
    // Reused token -> rejected!
    guard.submitAction({ turnId: "turn-3", stepIndex: 7, actionId: "risky_reuse", capability: "delete", args: {}, riskTier: "high", idempotencyKey: "i8", confirmationToken: "cfm-abc" }, 1);

    const ran: string[] = [];
    await guard.executeReady(
      async (act: GuardedActionRecord) => {
        ran.push(act.actionId);
        if (act.capability === "fail_me") return { executed: false, persisted: false, error: "boom" };
        return { executed: true, persisted: true };
      },
      () => 1,
    );

    expect(guard.getAction("ok1")?.status).toBe("committed");
    expect(guard.getAction("dep_ok")?.status).toBe("committed");
    expect(guard.getAction("dep_missing")?.status).toBe("rejected");
    expect(guard.getAction("will_fail")?.status).toBe("failed");
    expect(guard.getAction("after_fail")?.status).toBe("rejected");
    expect(guard.getAction("risky_no_tok")?.status).toBe("awaiting_confirmation");
    expect(guard.getAction("risky_ok")?.status).toBe("committed");
    expect(guard.getAction("risky_reuse")?.status).toBe("rejected");
    expect(ran).not.toContain("after_fail");
    expect(ran).not.toContain("risky_no_tok");
    expect(ran).not.toContain("risky_reuse");
  });
});

describe("Phase C: Cancellation, Race Conditions & Uncertain-Persistence Recovery", () => {
  it("prevents late chunks/actions after cancellation and isolates new turns", async () => {
    const clock = new VoiceTurnClock("turn-4");
    const guard = new ActionStreamGuard("turn-4", 7, clock);
    guard.submitAction({ turnId: "turn-4", stepIndex: 0, actionId: "a1", capability: "read", args: {}, riskTier: "low", idempotencyKey: "c1" }, 7);
    guard.cancel("double_esc");
    guard.cancel("double_esc"); // idempotent

    expect(guard.getAction("a1")?.status).toBe("cancelled");
    expect(guard.feedTextChunk("late chunk", 7)).toBe("");
    expect(guard.submitAction({ turnId: "turn-4", stepIndex: 1, actionId: "late", capability: "read", args: {}, riskTier: "low", idempotencyKey: "c2" }, 7)).toBeNull();

    // New turn with generation 8 starts completely clean
    const nextGuard = new ActionStreamGuard("turn-5", 8);
    expect(nextGuard.getActions()).toEqual([]);
  });

  it("reconciles uncertain_persistence against canonical truth before retrying (zero blind duplicates!)", async () => {
    const guard = new ActionStreamGuard("turn-6", 1);
    guard.submitAction({ turnId: "turn-6", stepIndex: 0, actionId: "m1", capability: "pos.create", args: {}, riskTier: "low", idempotencyKey: "u1" }, 1);
    guard.submitAction({ turnId: "turn-6", stepIndex: 1, actionId: "m2", capability: "pos.followup", args: {}, dependsOn: ["m1"], riskTier: "low", idempotencyKey: "u2" }, 1);

    let m1Calls = 0;
    const executor = vi.fn(async (act: GuardedActionRecord) => {
      if (act.actionId === "m1") {
        m1Calls += 1;
        // Executed on server, but persistence ack was lost!
        return { executed: true, persisted: false, error: "ack_timeout" };
      }
      return { executed: true, persisted: true };
    });

    await guard.executeReady(executor, () => 1);
    expect(guard.getAction("m1")?.status).toBe("uncertain_persistence");
    expect(guard.getAction("m2")?.status).toBe("validated"); // did NOT run while m1 uncertain!

    // Retry with reconciler reporting "unknown" -> MUST NOT re-execute m1!
    await guard.executeReady(executor, () => 1, async () => "unknown");
    expect(m1Calls).toBe(1);
    expect(guard.getAction("m1")?.status).toBe("uncertain_persistence");

    // Retry with reconciler confirming canonical store HAS m1 -> marks committed WITHOUT re-running m1, and unblocks m2!
    await guard.executeReady(executor, () => 1, async () => "committed");
    expect(m1Calls).toBe(1);
    expect(guard.getAction("m1")?.status).toBe("committed");
    expect(guard.getAction("m1")?.reconciled).toBe(true);
    expect(guard.getAction("m2")?.status).toBe("committed");
  });
});
