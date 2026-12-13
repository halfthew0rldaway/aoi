/**
 * Neural Graph Environmental Awareness & Significance Coalescer for Friday Mk-II.
 *
 * Classifies real Neural Graph events (node creation, relationship discovery,
 * cluster expansion, node selection/inspection, graph errors), coalesces rapid
 * bursts so routine sync updates never cause reaction spam, and produces
 * expressive curiosity / surprise / amazement decisions.
 */

import type { ExpressionId } from "./expressions";
import type { SpatialRect } from "./mediaEngine";

export type GraphActionType =
  | "node_created"
  | "relationship_created"
  | "cluster_discovered"
  | "graph_expanded"
  | "node_selected"
  | "node_inspected"
  | "graph_loaded"
  | "graph_error";

export interface GraphActivityEvent {
  action: GraphActionType;
  count?: number;
  label?: string;
  significance?: "routine" | "notable" | "major";
  rect?: SpatialRect;
}

export interface GraphReactionDecision {
  expression: ExpressionId;
  state: "curious" | "excited" | "happy" | "concerned";
  sequenceId: string;
  durationMs: number;
  note: string;
  /** Whether Friday should subtly approach/orient toward the graph region. */
  approachGraph: boolean;
  targetRect?: SpatialRect;
}

export class GraphAwarenessEngine {
  private lastReactionAtMs = 0;
  private burstWindowStartMs = 0;
  private burstNodeCount = 0;
  private rng: () => number;

  constructor(rng: () => number = Math.random) {
    this.rng = rng;
  }

  public evaluate(event: GraphActivityEvent, nowMs: number): GraphReactionDecision | null {
    // 1. Routine metadata updates produce zero visual spam
    if (event.significance === "routine") return null;

    // 2. Graph error -> restrained concern
    if (event.action === "graph_error") {
      return {
        expression: "concerned",
        state: "concerned",
        sequenceId: "concerned_gentle_dip",
        durationMs: 3200,
        note: "Graph sync issue",
        approachGraph: false,
      };
    }

    // 3. Coalesce rapid node/edge creation bursts into a single amazement reaction
    if (event.action === "node_created" || event.action === "relationship_created") {
      if (nowMs - this.burstWindowStartMs > 2200) {
        this.burstWindowStartMs = nowMs;
        this.burstNodeCount = event.count ?? 1;
      } else {
        this.burstNodeCount += event.count ?? 1;
      }
      if (this.burstNodeCount >= 3 && nowMs - this.lastReactionAtMs >= 3500) {
        this.lastReactionAtMs = nowMs;
        return {
          expression: "excited",
          state: "excited",
          sequenceId: "amazed_discovery_burst",
          durationMs: 3600,
          note: `New cluster (+${this.burstNodeCount})`,
          approachGraph: true,
          targetRect: event.rect,
        };
      }
    }

    // 4. Per-category cooldown prevents reaction spam on dense graph activity
    const minCooldown = event.action === "cluster_discovered" ? 3000 : 4200;
    if (nowMs - this.lastReactionAtMs < minCooldown) return null;

    switch (event.action) {
      case "cluster_discovered":
      case "graph_expanded":
        this.lastReactionAtMs = nowMs;
        return {
          expression: "excited",
          state: "excited",
          sequenceId: "amazed_discovery_burst",
          durationMs: 3600,
          note: event.label ? `Cluster: ${event.label.slice(0, 22)}` : "Graph cluster discovered",
          approachGraph: true,
          targetRect: event.rect,
        };
      case "relationship_created":
        this.lastReactionAtMs = nowMs;
        return {
          expression: this.rng() < 0.5 ? "surprised" : "curious",
          state: "curious",
          sequenceId: "surprise_mild_pop",
          durationMs: 2800,
          note: event.label ? `Linked: ${event.label.slice(0, 22)}` : "New graph connection",
          approachGraph: true,
          targetRect: event.rect,
        };
      case "node_created":
        this.lastReactionAtMs = nowMs;
        return {
          expression: "curious",
          state: "curious",
          sequenceId: "curious_head_tilt",
          durationMs: 2600,
          note: event.label ? `New node: ${event.label.slice(0, 22)}` : "New knowledge node",
          approachGraph: true,
          targetRect: event.rect,
        };
      case "node_selected":
      case "node_inspected":
        this.lastReactionAtMs = nowMs;
        return {
          expression: event.action === "node_inspected" ? "interested" : "curious",
          state: "curious",
          sequenceId: "curious_head_tilt",
          durationMs: 2200,
          note: event.label ? `Inspecting: ${event.label.slice(0, 22)}` : "Inspecting node",
          approachGraph: false,
          targetRect: event.rect,
        };
      case "graph_loaded":
        this.lastReactionAtMs = nowMs;
        return {
          expression: "interested",
          state: "curious",
          sequenceId: "convo_small_nod",
          durationMs: 2000,
          note: "Neural Graph ready",
          approachGraph: false,
        };
    }
  }
}
