/**
 * Phase C — ActionStreamGuard: Incremental Execution Safety & Stream Consistency.
 *
 * Adapted from Freefall's `StreamGuard` for Friday Desktop's canonical action architecture:
 *   - Offset/attempt-tracked stream deduplication, out-of-order reassembly & divergence halt.
 *   - Strict schema validation at complete action boundaries (never executes partial JSON).
 *   - Stable action identity & idempotency keys (blocks duplicates, allows distinct targets).
 *   - Dependency graph validation (missing/failed/cancelled prerequisites block downstream).
 *   - Risk-tier & single-use confirmation-token enforcement (zero bypass).
 *   - Uncertain-persistence reconciliation before any retry (never blindly repeats mutations).
 *   - Generation & emergencyCancel() isolation (late chunks never revive cancelled turns).
 */

import type { VoiceTurnClock } from "./voiceClock";

export type ActionRiskTier = "low" | "moderate" | "high";

export type GuardedActionStatus =
  | "pending"
  | "validated"
  | "awaiting_confirmation"
  | "executing"
  | "committed"
  | "uncertain_persistence"
  | "rejected"
  | "failed"
  | "cancelled";

export interface IndexedStreamChunk {
  text: string;
  offset?: number;
  attempt?: number;
}

export interface StreamedActionSpec {
  turnId: string;
  stepIndex: number;
  actionId: string;
  capability: string;
  args: Record<string, unknown>;
  dependsOn?: string[];
  riskTier: ActionRiskTier;
  idempotencyKey: string;
  confirmationToken?: string;
}

export interface GuardedActionRecord extends StreamedActionSpec {
  status: GuardedActionStatus;
  error?: string;
  reconciled?: boolean;
}

export interface ActionExecutionOutcome {
  executed: boolean;
  persisted: boolean;
  error?: string;
}

export type ActionExecutorFn = (
  action: GuardedActionRecord,
  signal: AbortSignal,
) => Promise<ActionExecutionOutcome>;

export type ActionReconcilerFn = (
  action: GuardedActionRecord,
) => Promise<"committed" | "not_executed" | "unknown">;

const MAX_PENDING_CHUNKS = 256;

/**
 * Offset & attempt-tracked stream consistency guard (adapted from Freefall's StreamGuard).
 */
export class TextStreamGuard {
  public emittedText = "";
  public attempt = 0;
  public repeats = 0;
  public reordered = 0;
  public restarts = 0;
  public diverged: string | null = null;

  private got = "";
  private pending = new Map<number, string>();

  public get missingCount(): number {
    return this.pending.size;
  }

  public feed(chunk: string | IndexedStreamChunk): string {
    if (this.diverged !== null) return "";
    if (typeof chunk === "string") {
      this.got += chunk;
      return this.emitNew();
    }
    const text = String(chunk.text ?? "");
    if (chunk.offset === undefined) {
      this.got += text;
      return this.emitNew();
    }

    const att = chunk.attempt ?? this.attempt;
    if (att < this.attempt) {
      this.repeats += 1;
      return "";
    }
    if (att > this.attempt) {
      this.attempt = att;
      this.restarts += 1;
      this.got = "";
      this.pending.clear();
    }

    const offset = chunk.offset;
    if (offset < 0) return this.halt("negative_chunk_offset");
    const end = offset + text.length;
    const have = this.got.length;

    if (end <= have) {
      if (this.got.slice(offset, end) !== text) {
        return this.halt("conflicting_duplicate_chunk");
      }
      this.repeats += 1;
      return "";
    }

    if (offset > have) {
      const existing = this.pending.get(offset);
      if (existing !== undefined) {
        if (existing !== text) return this.halt("conflicting_pending_chunk");
        this.repeats += 1;
        return "";
      }
      if (this.pending.size >= MAX_PENDING_CHUNKS) {
        return this.halt("too_many_out_of_order_chunks");
      }
      this.pending.set(offset, text);
      this.reordered += 1;
      return "";
    }

    // Overlaps contiguous tail
    if (this.got.slice(offset) !== text.slice(0, have - offset)) {
      return this.halt("conflicting_overlapping_chunk");
    }
    this.got += text.slice(have - offset);
    this.drainPending();
    return this.emitNew();
  }

  private drainPending(): void {
    while (this.pending.size > 0) {
      const have = this.got.length;
      const readyOffsets = Array.from(this.pending.keys())
        .filter((o) => o <= have)
        .sort((a, b) => a - b);
      if (readyOffsets.length === 0) return;
      for (const o of readyOffsets) {
        const s = this.pending.get(o)!;
        this.pending.delete(o);
        const end = o + s.length;
        if (end <= this.got.length) {
          if (this.got.slice(o, end) !== s) {
            this.halt("conflicting_reordered_chunk");
            return;
          }
          continue;
        }
        if (this.got.slice(o) !== s.slice(0, this.got.length - o)) {
          this.halt("conflicting_reordered_overlap");
          return;
        }
        this.got += s.slice(this.got.length - o);
      }
    }
  }

  private emitNew(): string {
    if (this.diverged !== null) return "";
    const n = this.emittedText.length;
    if (this.got.length <= n) {
      if (this.emittedText.slice(0, this.got.length) !== this.got) {
        return this.halt("retry_diverged_from_emitted_prefix");
      }
      return "";
    }
    if (this.got.slice(0, n) !== this.emittedText) {
      return this.halt("retry_diverged_from_emitted_prefix");
    }
    const delta = this.got.slice(n);
    this.emittedText = this.got;
    return delta;
  }

  private halt(reason: string): string {
    this.diverged = reason;
    this.pending.clear();
    return "";
  }
}

export class ActionStreamGuard {
  public readonly turnId: string;
  public readonly generation: number;
  public readonly textGuard = new TextStreamGuard();
  public cancelled = false;

  private readonly actions = new Map<string, GuardedActionRecord>();
  private readonly seenIdempotencyKeys = new Map<string, string>();
  private readonly consumedTokens = new Set<string>();
  private readonly abortCtrl = new AbortController();
  private readonly clock?: VoiceTurnClock;
  private actionLineBuffer = "";

  constructor(
    turnId: string,
    generation: number,
    clock?: VoiceTurnClock,
  ) {
    this.turnId = turnId;
    this.generation = generation;
    this.clock = clock;
  }

  public get signal(): AbortSignal {
    return this.abortCtrl.signal;
  }

  public get isHalted(): boolean {
    return this.cancelled || this.textGuard.diverged !== null;
  }

  public get divergedReason(): string | null {
    return this.textGuard.diverged;
  }

  public getActions(): GuardedActionRecord[] {
    return Array.from(this.actions.values()).sort((a, b) => a.stepIndex - b.stepIndex);
  }

  public getAction(actionId: string): GuardedActionRecord | undefined {
    return this.actions.get(actionId);
  }

  /**
   * Feed a raw or indexed text chunk from the planner stream.
   * Returns only newly-validated non-duplicate text ("" if cancelled, duplicate, or diverged).
   */
  public feedTextChunk(chunk: string | IndexedStreamChunk, activeGeneration: number): string {
    if (this.cancelled || activeGeneration !== this.generation) return "";
    this.clock?.mark("firstPlannerChunk");
    const delta = this.textGuard.feed(chunk);
    if (this.textGuard.diverged !== null) {
      this.clock?.mark("streamDivergence");
      this.abortPending("stream_diverged");
      return "";
    }
    return delta;
  }

  /**
   * Parse complete newline-delimited JSON action frames (never executes partial/incomplete JSON!).
   */
  public feedActionFrameChunk(rawChunk: string, activeGeneration: number): GuardedActionRecord[] {
    if (this.isHalted || activeGeneration !== this.generation) return [];
    this.actionLineBuffer += rawChunk;
    const accepted: GuardedActionRecord[] = [];
    let nlIdx = this.actionLineBuffer.indexOf("\n");
    while (nlIdx !== -1) {
      const line = this.actionLineBuffer.slice(0, nlIdx).trim();
      this.actionLineBuffer = this.actionLineBuffer.slice(nlIdx + 1);
      if (line) {
        try {
          const parsed = JSON.parse(line);
          this.clock?.mark("firstActionParsed");
          const rec = this.submitAction(parsed, activeGeneration);
          if (rec) accepted.push(rec);
        } catch {
          this.clock?.mark("actionRejected");
          accepted.push({
            turnId: this.turnId,
            stepIndex: this.actions.size,
            actionId: `malformed-${this.actions.size}`,
            capability: "unknown",
            args: {},
            riskTier: "low",
            idempotencyKey: `malformed-${this.actions.size}`,
            status: "rejected",
            error: "malformed_action_json",
          });
        }
      }
      nlIdx = this.actionLineBuffer.indexOf("\n");
    }
    return accepted;
  }

  /**
   * Validate and enqueue a complete structured action into this turn's guard.
   */
  public submitAction(raw: Partial<StreamedActionSpec>, activeGeneration: number): GuardedActionRecord | null {
    if (this.cancelled || activeGeneration !== this.generation) {
      return null;
    }
    if (this.textGuard.diverged !== null) {
      this.clock?.mark("actionRejected");
      return null;
    }

    // 1. Schema validation (reject incomplete/malformed payloads)
    const actionId = typeof raw.actionId === "string" ? raw.actionId.trim() : "";
    const capability = typeof raw.capability === "string" ? raw.capability.trim() : "";
    const idempotencyKey = typeof raw.idempotencyKey === "string" ? raw.idempotencyKey.trim() : "";
    const riskTier = raw.riskTier;
    const argsValid = Boolean(raw.args && typeof raw.args === "object" && !Array.isArray(raw.args));
    if (
      !actionId ||
      !capability ||
      !idempotencyKey ||
      !argsValid ||
      (riskTier !== "low" && riskTier !== "moderate" && riskTier !== "high")
    ) {
      this.clock?.mark("actionRejected");
      return {
        turnId: this.turnId,
        stepIndex: typeof raw.stepIndex === "number" ? raw.stepIndex : this.actions.size,
        actionId: actionId || `invalid-${this.actions.size}`,
        capability: capability || "unknown",
        args: {},
        riskTier: "low",
        idempotencyKey: idempotencyKey || `invalid-${this.actions.size}`,
        status: "rejected",
        error: "invalid_action_schema",
      };
    }

    if (raw.turnId && raw.turnId !== this.turnId) {
      this.clock?.mark("actionRejected");
      return {
        turnId: raw.turnId,
        stepIndex: raw.stepIndex ?? 0,
        actionId,
        capability,
        args: raw.args!,
        riskTier,
        idempotencyKey,
        status: "rejected",
        error: "turn_id_mismatch",
      };
    }

    // 2. Duplicate prevention (actionId or idempotencyKey)
    if (this.actions.has(actionId)) {
      return this.actions.get(actionId)!;
    }
    const existingByKey = this.seenIdempotencyKeys.get(idempotencyKey);
    if (existingByKey) {
      return this.actions.get(existingByKey)!;
    }

    // 3. Risk & Confirmation-Token check (never bypass!)
    let status: GuardedActionStatus = "validated";
    let error: string | undefined;
    if (riskTier === "moderate" || riskTier === "high") {
      const tok = (raw.confirmationToken || "").trim();
      if (!tok) {
        status = "awaiting_confirmation";
        error = "confirmation_token_required";
      } else if (this.consumedTokens.has(tok)) {
        status = "rejected";
        error = "confirmation_token_reused";
        this.clock?.mark("actionRejected");
      } else {
        this.consumedTokens.add(tok);
      }
    }

    const record: GuardedActionRecord = {
      turnId: this.turnId,
      stepIndex: typeof raw.stepIndex === "number" ? raw.stepIndex : this.actions.size,
      actionId,
      capability,
      args: raw.args!,
      dependsOn: Array.isArray(raw.dependsOn) ? [...raw.dependsOn] : [],
      riskTier,
      idempotencyKey,
      confirmationToken: raw.confirmationToken,
      status,
      error,
    };

    this.actions.set(actionId, record);
    this.seenIdempotencyKeys.set(idempotencyKey, actionId);
    if (status === "validated") {
      this.clock?.mark("firstValidatedAction");
    }
    return record;
  }

  /**
   * Execute all ready validated actions respecting dependencies, cancellation,
   * and uncertain-persistence reconciliation.
   */
  public async executeReady(
    executor: ActionExecutorFn,
    getCurrentGeneration: () => number,
    reconciler?: ActionReconcilerFn,
  ): Promise<GuardedActionRecord[]> {
    const executed: GuardedActionRecord[] = [];
    if (this.isHalted || getCurrentGeneration() !== this.generation) {
      return executed;
    }

    // Reconcile any uncertain_persistence actions FIRST before retrying or advancing dependents!
    for (const act of this.getActions()) {
      if (act.status !== "uncertain_persistence") continue;
      if (!reconciler) {
        act.error = "uncertain_persistence_no_reconciler";
        continue;
      }
      const verdict = await reconciler(act);
      if (verdict === "committed") {
        act.status = "committed";
        act.reconciled = true;
        act.error = undefined;
        this.clock?.mark("persistenceConfirm");
      } else if (verdict === "not_executed") {
        // Safe to re-validate and retry ONLY when canonical store proves it never ran
        act.status = "validated";
        act.error = undefined;
      } else {
        // Still uncertain -> NEVER blindly repeat mutation!
        act.error = "reconciliation_uncertain_halted";
      }
    }

    // Evaluate dependency graph and run ready independent actions concurrently!
    let madeProgress = true;
    while (madeProgress && !this.isHalted && getCurrentGeneration() === this.generation) {
      madeProgress = false;
      const readyBatch: GuardedActionRecord[] = [];

      for (const act of this.getActions()) {
        if (act.status !== "validated") continue;

        const deps = act.dependsOn || [];
        let blocked = false;
        let failedReason: string | null = null;
        for (const depId of deps) {
          const dep = this.actions.get(depId);
          if (!dep) {
            failedReason = `missing_dependency:${depId}`;
            break;
          }
          if (dep.status === "failed" || dep.status === "rejected" || dep.status === "cancelled") {
            failedReason = `prerequisite_${dep.status}:${depId}`;
            break;
          }
          if (dep.status === "uncertain_persistence" || dep.status === "awaiting_confirmation") {
            blocked = true;
            break;
          }
          if (dep.status !== "committed") {
            blocked = true;
            break;
          }
        }

        if (failedReason) {
          act.status = "rejected";
          act.error = failedReason;
          this.clock?.mark("actionRejected");
          madeProgress = true;
          continue;
        }
        if (!blocked) {
          readyBatch.push(act);
        }
      }

      if (readyBatch.length === 0) break;

      await Promise.all(
        readyBatch.map(async (act) => {
          if (this.isHalted || getCurrentGeneration() !== this.generation) {
            act.status = "cancelled";
            return;
          }
          act.status = "executing";
          this.clock?.mark("firstExecutedAction");
          try {
            const outcome = await executor(act, this.abortCtrl.signal);
            if (this.cancelled || getCurrentGeneration() !== this.generation) {
              // Honest accounting: if it already committed, NEVER falsely claim rollback!
              if (outcome.executed && outcome.persisted) {
                act.status = "committed";
              } else if (outcome.executed && !outcome.persisted) {
                act.status = "uncertain_persistence";
                act.error = "cancelled_with_unconfirmed_persistence";
              } else {
                act.status = "cancelled";
              }
              return;
            }
            if (outcome.executed && outcome.persisted) {
              act.status = "committed";
              this.clock?.mark("persistenceConfirm");
            } else if (outcome.executed && !outcome.persisted) {
              act.status = "uncertain_persistence";
              act.error = outcome.error || "persistence_ack_lost";
            } else {
              act.status = "failed";
              act.error = outcome.error || "execution_failed";
            }
          } catch (err) {
            if (this.cancelled || this.abortCtrl.signal.aborted) {
              act.status = "cancelled";
            } else {
              act.status = "failed";
              act.error = String(err);
            }
          }
          executed.push(act);
          madeProgress = true;
        }),
      );
    }

    if (!this.isHalted) {
      this.clock?.mark("actionQueueComplete");
    }
    return executed;
  }

  /**
   * Idempotent cancellation: stops pending/executing actions without rewriting committed history.
   */
  public cancel(reason = "cancelled"): void {
    if (this.cancelled) return;
    this.cancelled = true;
    try {
      this.abortCtrl.abort(reason);
    } catch {}
    this.abortPending(reason);
  }

  private abortPending(reason: string): void {
    for (const act of this.actions.values()) {
      if (
        act.status === "pending" ||
        act.status === "validated" ||
        act.status === "awaiting_confirmation" ||
        act.status === "executing"
      ) {
        act.status = "cancelled";
        act.error = reason;
      }
    }
  }
}
