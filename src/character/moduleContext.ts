/**
 * Cross-Module Contextual Awareness, Personality Profiles & Bounded Session Memory
 * for Friday Mk-II across all 12 real AOI surfaces.
 */

import type { ExpressionId } from "./expressions";

export type AoiModuleId =
  | "chat"
  | "situation"
  | "intel"
  | "weather"
  | "graph"
  | "council"
  | "drive"
  | "vault"
  | "beam"
  | "control"
  | "awareness"
  | "capabilities"
  | "deck";

export type ModuleActionType =
  | "document_opened"
  | "document_loaded"
  | "document_error"
  | "article_opened"
  | "article_finished"
  | "research_started"
  | "research_found"
  | "research_failed"
  | "task_started"
  | "task_completed"
  | "task_failed"
  | "task_waiting_approval"
  | "knowledge_search_empty"
  | "knowledge_indexing"
  | "knowledge_updated"
  | "notification_received"
  | "error_occurred"
  | "error_recovered";

export interface ModulePersonalityProfile {
  id: AoiModuleId;
  label: string;
  tendency: string;
  firstVisitExpression: ExpressionId;
  defaultNote: string;
}

export const MODULE_PERSONALITY_PROFILES: Record<AoiModuleId, ModulePersonalityProfile> = {
  chat: {
    id: "chat",
    label: "Friday Chat",
    tendency: "conversational, expressive, attentive",
    firstVisitExpression: "subtle_smile",
    defaultNote: "Ready to talk",
  },
  situation: {
    id: "situation",
    label: "Situation HUD",
    tendency: "observational, analytical, supportive",
    firstVisitExpression: "interested",
    defaultNote: "Reviewing Situation HUD",
  },
  intel: {
    id: "intel",
    label: "Intel Feed",
    tendency: "curious, investigative, thoughtful",
    firstVisitExpression: "curious",
    defaultNote: "Scanning Intel Feed",
  },
  weather: {
    id: "weather",
    label: "Global Weather",
    tendency: "observational, atmospheric, curious",
    firstVisitExpression: "curious",
    defaultNote: "Observing weather map",
  },
  graph: {
    id: "graph",
    label: "Neural Graph",
    tendency: "exploratory, curious, thoughtful",
    firstVisitExpression: "wondering",
    defaultNote: "Exploring Knowledge Graph",
  },
  council: {
    id: "council",
    label: "Council Debate",
    tendency: "analytical, attentive, focused",
    firstVisitExpression: "focused",
    defaultNote: "Observing Council",
  },
  drive: {
    id: "drive",
    label: "Google Drive",
    tendency: "patient, focused, attentive",
    firstVisitExpression: "interested",
    defaultNote: "Browsing documents",
  },
  vault: {
    id: "vault",
    label: "Vault",
    tendency: "calm, discreet, focused",
    firstVisitExpression: "focused",
    defaultNote: "Vault active",
  },
  beam: {
    id: "beam",
    label: "Beam Mesh",
    tendency: "technical, attentive, responsive",
    firstVisitExpression: "interested",
    defaultNote: "Monitoring Beam",
  },
  control: {
    id: "control",
    label: "Token & Ops",
    tendency: "analytical, observational",
    firstVisitExpression: "focused",
    defaultNote: "Inspecting Ops",
  },
  awareness: {
    id: "awareness",
    label: "Self-Model",
    tendency: "reflective, curious",
    firstVisitExpression: "wondering",
    defaultNote: "Self-reflection",
  },
  capabilities: {
    id: "capabilities",
    label: "Capabilities",
    tendency: "curious, exploratory",
    firstVisitExpression: "curious",
    defaultNote: "Checking capabilities",
  },
  deck: {
    id: "deck",
    label: "Studio Media Deck",
    tendency: "responsive, attentive, playful",
    firstVisitExpression: "interested",
    defaultNote: "Media Deck ready",
  },
};

export interface BehaviorTraceEntry {
  atMs: number;
  eventType: string;
  sourceModule: string;
  decision: string;
  expression: ExpressionId;
  sequenceId: string | null;
}

export interface ModuleReactionSpec {
  expression: ExpressionId;
  state: "curious" | "thinking" | "happy" | "concerned" | "confused" | "idle";
  durationMs: number;
  sequenceId?: string;
  cooldownMs: number;
  note: string;
}

export function resolveModuleActionReaction(
  action: ModuleActionType,
  priority: "low" | "normal" | "important" = "normal",
  label?: string,
): ModuleReactionSpec | null {
  switch (action) {
    case "document_opened":
      return {
        expression: "curious",
        state: "curious",
        durationMs: 2600,
        sequenceId: "curious_head_tilt",
        cooldownMs: 4500,
        note: label ? `Viewing ${label.slice(0, 24)}` : "Viewing document",
      };
    case "document_loaded":
      return {
        expression: "subtle_smile",
        state: "happy",
        durationMs: 2000,
        sequenceId: "convo_small_nod",
        cooldownMs: 5000,
        note: "Document ready",
      };
    case "document_error":
    case "research_failed":
    case "task_failed":
    case "error_occurred":
      return {
        expression: "concerned",
        state: "concerned",
        durationMs: 3600,
        sequenceId: "concerned_gentle_dip",
        cooldownMs: 5500,
        note: label ? `Issue: ${label.slice(0, 24)}` : "Issue detected",
      };
    case "error_recovered":
      return {
        expression: "relieved",
        state: "happy",
        durationMs: 2400,
        sequenceId: "convo_small_nod",
        cooldownMs: 5000,
        note: "Recovered cleanly",
      };
    case "article_opened":
      return {
        expression: "interested",
        state: "curious",
        durationMs: 2800,
        sequenceId: "curious_head_tilt",
        cooldownMs: 4000,
        note: label ? `Reading: ${label.slice(0, 24)}` : "Reading article",
      };
    case "article_finished":
      return {
        expression: "content",
        state: "happy",
        durationMs: 2200,
        sequenceId: "convo_small_nod",
        cooldownMs: 5000,
        note: "Finished reading",
      };
    case "research_started":
    case "knowledge_indexing":
    case "task_started":
      return {
        expression: "focused",
        state: "thinking",
        durationMs: 3200,
        sequenceId: "thinking_contemplative_pulse",
        cooldownMs: 6000,
        note: label ? `Working: ${label.slice(0, 24)}` : "Processing",
      };
    case "research_found":
      return {
        expression: priority === "important" ? "excited" : "curious",
        state: "curious",
        durationMs: 3000,
        sequenceId: priority === "important" ? "happy_warm_sparkle" : "curious_head_tilt",
        cooldownMs: 5000,
        note: label ? `Found: ${label.slice(0, 24)}` : "Discovery found",
      };
    case "task_completed":
    case "knowledge_updated":
      return {
        expression: "proud",
        state: "happy",
        durationMs: 2800,
        sequenceId: "convo_finish_nod",
        cooldownMs: 5500,
        note: label ? `Done: ${label.slice(0, 24)}` : "Task complete",
      };
    case "task_waiting_approval":
      return {
        expression: "wondering",
        state: "curious",
        durationMs: 3200,
        sequenceId: "convo_explanatory_tilt",
        cooldownMs: 7000,
        note: "Waiting for approval",
      };
    case "knowledge_search_empty":
      return {
        expression: "confused",
        state: "confused",
        durationMs: 2800,
        sequenceId: "confused_asymmetric_tilt",
        cooldownMs: 5500,
        note: "No matches found",
      };
    case "notification_received":
      if (priority === "low") return null;
      return {
        expression: priority === "important" ? "surprised" : "curious",
        state: "curious",
        durationMs: priority === "important" ? 2800 : 2000,
        sequenceId: priority === "important" ? "surprise_mild_pop" : "curious_head_tilt",
        cooldownMs: 6500,
        note: label ? label.slice(0, 28) : "New notification",
      };
  }
}

/**
 * Bounded session-level behavioral memory (in-memory only, never persisted as user surveillance).
 * Prevents repetitive reactions, tracks rapid navigation, and exposes a compact dev trace.
 */
export class SessionBehaviorMemory {
  private cooldownUntil = new Map<string, number>();
  private navTimestamps: number[] = [];
  private trace: BehaviorTraceEntry[] = [];
  private maxTrace = 24;

  public isCoolingDown(key: string, nowMs: number): boolean {
    return (this.cooldownUntil.get(key) ?? 0) > nowMs;
  }

  public markCooldown(key: string, cooldownMs: number, nowMs: number): void {
    this.cooldownUntil.set(key, nowMs + cooldownMs);
    if (this.cooldownUntil.size > 80) {
      for (const [k, until] of this.cooldownUntil.entries()) {
        if (until <= nowMs) this.cooldownUntil.delete(k);
      }
    }
  }

  /** Returns number of surface transitions within the last 10 seconds. */
  public recordNavigation(nowMs: number): number {
    this.navTimestamps = this.navTimestamps.filter((t) => nowMs - t <= 10_000);
    this.navTimestamps.push(nowMs);
    return this.navTimestamps.length;
  }

  public recordTrace(entry: BehaviorTraceEntry): void {
    this.trace = [...this.trace.slice(-(this.maxTrace - 1)), entry];
  }

  public getTrace(): BehaviorTraceEntry[] {
    return [...this.trace];
  }
}
