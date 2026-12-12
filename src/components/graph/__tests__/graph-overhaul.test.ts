import { describe, expect, it } from "vitest";
import {
  buildObsidianGraph,
  computeGraphStats,
  DEFAULT_FORCE_PARAMS,
  stepForceSimulation,
  type ObsidianNodeKind,
} from "@/components/graph/obsidian-graph";
import type { GraphEdge3D, GraphNode3D } from "@/components/graph/graph-layout";

const ALL_VISIBLE: Record<ObsidianNodeKind, boolean> = {
  hub: true,
  rule: true,
  causal: true,
  skill: true,
  dream: true,
  note: true,
};

function makeSampleGraph(nodeCount: number, edgeCount: number): {
  nodes: GraphNode3D[];
  edges: GraphEdge3D[];
} {
  const kinds: GraphNode3D["kind"][] = ["rule", "causal", "skill", "dream", "note"];
  const nodes: GraphNode3D[] = Array.from({ length: nodeCount }, (_, i) => ({
    id: `n:${i}`,
    kind: kinds[i % kinds.length],
    label: `Node ${i} ${i % 2 === 0 ? "kulon campus" : "python fastapi"}`,
    sublabel: `sub-${i}`,
    position: [0, 0, 0],
    highlighted: false,
    dim: false,
    raw: {},
  }));
  const edges: GraphEdge3D[] = Array.from({ length: edgeCount }, (_, i) => ({
    id: `e:${i}`,
    fromId: `n:${i % nodeCount}`,
    toId: `n:${(i * 3 + 1) % nodeCount}`,
    from: [0, 0, 0],
    to: [0, 0, 0],
    relation: "causes",
    confidence: 0.85,
    active: i === 0,
  }));
  return { nodes, edges };
}

describe("Knowledge Graph Overhaul — Statistics, Simulation & Scale", () => {
  it("computes authoritative node/edge stats excluding synthetic hubs and duplicate edges", () => {
    const { nodes, edges } = makeSampleGraph(6, 0);
    // Add 3 real edges + 1 duplicate reverse edge + 1 broken edge + 1 self-loop (leaving n:4, n:5 isolated)
    edges.push(
      { id: "e1", fromId: "n:0", toId: "n:1", from: [0, 0, 0], to: [0, 0, 0], relation: "causes", confidence: 0.9, active: false },
      { id: "e1_dup", fromId: "n:1", toId: "n:0", from: [0, 0, 0], to: [0, 0, 0], relation: "causes", confidence: 0.9, active: false },
      { id: "e2", fromId: "n:1", toId: "n:2", from: [0, 0, 0], to: [0, 0, 0], relation: "causes", confidence: 0.8, active: false },
      { id: "e3", fromId: "n:2", toId: "n:3", from: [0, 0, 0], to: [0, 0, 0], relation: "causes", confidence: 0.7, active: false },
      { id: "e_broken", fromId: "n:0", toId: "missing", from: [0, 0, 0], to: [0, 0, 0], relation: "causes", confidence: 0.5, active: false },
      { id: "e_self", fromId: "n:0", toId: "n:0", from: [0, 0, 0], to: [0, 0, 0], relation: "causes", confidence: 0.5, active: false },
    );

    const built = buildObsidianGraph(nodes, edges, {
      showHubs: true,
      showCrossLinks: true,
      visibleGroups: ALL_VISIBLE,
    });
    // Synthetic hubs were added to built.nodes, but computeGraphStats must NOT count them as knowledge nodes
    expect(built.nodes.length).toBeGreaterThan(6);

    const stats = computeGraphStats(nodes, edges, built.nodes, built.edges, "n:0");
    expect(stats.totalNodes).toBe(6);
    expect(stats.visibleNodes).toBe(6);
    expect(stats.totalConnections).toBe(3);
    expect(stats.visibleConnections).toBe(3);
    expect(stats.isolatedNodes).toBe(2);
    expect(stats.selectedNodes).toBe(1);
    expect(stats.syntheticHubs).toBeGreaterThanOrEqual(2);
  });

  it("respects group filtering and neighborhood isolation in visible stats", () => {
    const { nodes, edges } = makeSampleGraph(5, 3);
    const builtFiltered = buildObsidianGraph(nodes, edges, {
      showHubs: true,
      showCrossLinks: false,
      visibleGroups: { ...ALL_VISIBLE, dream: false },
    });
    const statsFiltered = computeGraphStats(nodes, edges, builtFiltered.nodes, builtFiltered.edges, null);
    expect(statsFiltered.totalNodes).toBe(5);
    expect(statsFiltered.visibleNodes).toBe(4);

    const isolatedSet = new Set(["n:0", "n:1"]);
    const statsIsolated = computeGraphStats(nodes, edges, builtFiltered.nodes, builtFiltered.edges, "n:0", isolatedSet);
    expect(statsIsolated.visibleNodes).toBe(2);
  });

  it("maintains attraction, repulsion, stability, and continuous organic breathing", () => {
    const { nodes, edges } = makeSampleGraph(24, 28);
    const built = buildObsidianGraph(nodes, edges, {
      showHubs: false,
      showCrossLinks: false,
      visibleGroups: ALL_VISIBLE,
    });

    for (let i = 0; i < 30; i += 1) {
      stepForceSimulation(built.nodes, built.edges, DEFAULT_FORCE_PARAMS, 0.55, null, i * 0.016);
    }
    for (const n of built.nodes) {
      expect(Number.isFinite(n.x)).toBe(true);
      expect(Number.isFinite(n.y)).toBe(true);
      expect(Math.hypot(n.x, n.y)).toBeLessThan(2500);
    }

    // Continuous subtle organic breathing at low alpha must still produce gentle motion
    const snapBefore = built.nodes.map((n) => ({ x: n.x, y: n.y }));
    stepForceSimulation(built.nodes, built.edges, DEFAULT_FORCE_PARAMS, 0.055, null, 1.5);
    const maxDelta = Math.max(
      ...built.nodes.map((n, idx) => Math.hypot(n.x - snapBefore[idx].x, n.y - snapBefore[idx].y)),
    );
    expect(maxDelta).toBeGreaterThan(0.001);
    expect(maxDelta).toBeLessThan(15);
  });

  it("benchmarks build and Barnes-Hut step latency at 100, 500, and 1000 nodes", () => {
    for (const count of [100, 500, 1000]) {
      const { nodes, edges } = makeSampleGraph(count, count * 2);
      const t0 = performance.now();
      const built = buildObsidianGraph(nodes, edges, {
        showHubs: true,
        showCrossLinks: true,
        visibleGroups: ALL_VISIBLE,
      });
      const buildMs = performance.now() - t0;

      const t1 = performance.now();
      stepForceSimulation(built.nodes, built.edges, DEFAULT_FORCE_PARAMS, 0.5, null, 0.1);
      const stepMs = performance.now() - t1;

      expect(buildMs).toBeLessThan(1500);
      expect(stepMs).toBeLessThan(250);
    }
  });
});
