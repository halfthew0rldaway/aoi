import { describe, expect, it } from "vitest";

import type { GraphEdge3D, GraphNode3D } from "@/components/graph/graph-layout";
import { computeAdaptiveUniverseRadius, GraphSimulationStore } from "@/components/graph/graphSimulationStore";
import { buildObsidianGraph } from "@/components/graph/obsidian-graph";

function makeSyntheticGraph(nodeCount: number): { nodes: GraphNode3D[]; edges: GraphEdge3D[] } {
  const kinds: GraphNode3D["kind"][] = ["rule", "causal", "skill", "note", "dream"];
  const nodes: GraphNode3D[] = [];
  for (let i = 0; i < nodeCount; i += 1) {
    nodes.push({
      id: `n-${i}`,
      kind: kinds[i % kinds.length],
      label: `Node ${i}`,
      sublabel: "synthetic",
      position: [(i % 30) - 15, ((i * 7) % 20) - 10, ((i * 13) % 20) - 10],
      highlighted: false,
      dim: false,
      raw: {},
    });
  }
  const edges: GraphEdge3D[] = [];
  for (let i = 1; i < nodeCount; i += 2) {
    const target = Math.max(0, i - (i % 7) - 1);
    edges.push({
      id: `e-${i}`,
      fromId: nodes[i].id,
      toId: nodes[target].id,
      from: nodes[i].position,
      to: nodes[target].position,
      relation: "related",
      confidence: 0.8,
      active: i % 19 === 0,
    });
  }
  return { nodes, edges };
}

describe("GraphSimulationStore — Persistent Living 3D/2D Physics & Scaling Benchmarks", () => {
  it("preserves exact 3D positions, velocities, and camera across resyncs (no navigation reset)", () => {
    const store = new GraphSimulationStore();
    const { nodes, edges } = makeSyntheticGraph(120);
    store.syncGraph3D(nodes, edges);

    // Step simulation so nodes move organically with momentum
    for (let i = 0; i < 15; i += 1) {
      store.step3D(0.016);
    }
    const snapX = store.pos[0];
    const snapY = store.pos[1];
    const snapZ = store.pos[2];
    const snapVx = store.vel[0];

    // Save custom camera viewpoint
    store.saveCamera3D([4.5, 6.2, 9.8], [1, -0.5, 0.2]);

    // Simulate navigating away & returning + 1 new node arriving
    const { nodes: nextNodes, edges: nextEdges } = makeSyntheticGraph(121);
    store.syncGraph3D(nextNodes, nextEdges);

    expect(store.pos[0]).toBeCloseTo(snapX, 5);
    expect(store.pos[1]).toBeCloseTo(snapY, 5);
    expect(store.pos[2]).toBeCloseTo(snapZ, 5);
    expect(store.vel[0]).toBeCloseTo(snapVx, 5);
    expect(store.camera3D.position).toEqual([4.5, 6.2, 9.8]);
    expect(store.ids.length).toBe(121);
  });

  it("maintains continuous finite organic motion and scales smoothly from 500 to 5,000 nodes", () => {
    for (const size of [500, 1000, 3000, 5000]) {
      const store = new GraphSimulationStore();
      const { nodes, edges } = makeSyntheticGraph(size);
      store.syncGraph3D(nodes, edges);

      const initialX = store.pos[0];
      let totalMs = 0;
      let lastStats = store.step3D(0.016);
      for (let i = 0; i < 6; i += 1) {
        lastStats = store.step3D(0.016);
        totalMs += lastStats.lastStepMs;
      }

      const avgMs = totalMs / 6;
      expect(store.pos[0]).not.toBe(initialX);
      expect(Number.isFinite(store.pos[0])).toBe(true);
      expect(Number.isFinite(store.pos[(size - 1) * 3])).toBe(true);
      // Even 5,000 nodes with O(N) spatial-hash + interleaved scheduling must stay well under 25ms/tick
      expect(avgMs).toBeLessThan(25);
      console.log(
        `[BENCHMARK] ${size} nodes (${lastStats.edgeCount} edges, tier=${lastStats.tier}): avg ${avgMs.toFixed(2)} ms/tick`,
      );
    }
  });

  it("persists 2D positions & velocities across remounts", () => {
    const store = new GraphSimulationStore();
    store.saveNodes2D([{ id: "n-1", x: 142.5, y: -88.2, vx: 0.4, vy: -0.2 }]);
    expect(store.hasInitialized2D).toBe(true);
    expect(store.nodes2D.get("n-1")).toEqual({ x: 142.5, y: -88.2, vx: 0.4, vy: -0.2 });
  });

  it("integrates newly added connected nodes near their live neighbor coordinates", () => {
    const store = new GraphSimulationStore();
    const { nodes, edges } = makeSyntheticGraph(20);
    store.syncGraph3D(nodes, edges);
    for (let i = 0; i < 10; i += 1) store.step3D(0.016);

    const anchorX = store.pos[0];
    const anchorY = store.pos[1];
    const anchorZ = store.pos[2];

    const newNode: GraphNode3D = {
      id: "n-new-connected",
      kind: "causal",
      label: "New Connected Insight",
      sublabel: "synthetic",
      position: [50, 50, 50], // Far arbitrary raw coordinate should be overridden by neighbor-aware spawn
      highlighted: false,
      dim: false,
      raw: {},
    };
    const newEdge: GraphEdge3D = {
      id: "e-new",
      fromId: "n-new-connected",
      toId: "n-0",
      from: [50, 50, 50],
      to: [anchorX, anchorY, anchorZ],
      relation: "causal",
      confidence: 0.9,
      active: true,
    };

    store.syncGraph3D([...nodes, newNode], [...edges, newEdge]);
    const newIdx = store.idToIndex.get("n-new-connected")!;
    const dist = Math.hypot(
      store.pos[newIdx * 3] - anchorX,
      store.pos[newIdx * 3 + 1] - anchorY,
      store.pos[newIdx * 3 + 2] - anchorZ,
    );
    expect(dist).toBeLessThan(2.5);
    expect(store.degree[0]).toBeGreaterThan(0);
  });

  it("expands adaptive spatial universe with graph size and prevents 2,351-link hub starburst collapse", () => {
    expect(computeAdaptiveUniverseRadius(50)).toBeLessThan(computeAdaptiveUniverseRadius(500));
    expect(computeAdaptiveUniverseRadius(500)).toBeLessThan(computeAdaptiveUniverseRadius(2500));
    expect(computeAdaptiveUniverseRadius(2500)).toBeLessThan(computeAdaptiveUniverseRadius(5000));

    // Build a realistic 2,351-link Engineering & Dev hub + small isolated cluster
    const nodes: GraphNode3D[] = [];
    const edges: GraphEdge3D[] = [];
    nodes.push({
      id: "hub-eng",
      kind: "causal",
      label: "Engineering & Dev",
      sublabel: "hub",
      position: [0, 0, 0],
      highlighted: false,
      dim: false,
      raw: { category: "dev_tools" },
    });
    for (let i = 0; i < 2351; i += 1) {
      nodes.push({
        id: `eng-${i}`,
        kind: i % 3 === 0 ? "skill" : "note",
        label: `TypeScript Python Module ${i}`,
        sublabel: "dev_tools",
        position: [0, 0, 0],
        highlighted: false,
        dim: false,
        raw: { category: "dev_tools" },
      });
      edges.push({
        id: `e-eng-${i}`,
        fromId: "hub-eng",
        toId: `eng-${i}`,
        from: [0, 0, 0],
        to: [0, 0, 0],
        relation: "contains",
        confidence: 0.7,
        active: false,
      });
    }
    // Small separate cluster + isolated node
    for (let i = 0; i < 12; i += 1) {
      nodes.push({
        id: `campus-${i}`,
        kind: "rule",
        label: `Kulon UNDIRA ${i}`,
        sublabel: "campus",
        position: [0, 0, 0],
        highlighted: false,
        dim: false,
        raw: { category: "campus" },
      });
    }

    const store = new GraphSimulationStore();
    store.syncGraph3D(nodes, edges);
    const stats = store.step3D(0.016);
    const bounds = store.computeBounds3D();

    expect(stats.highDegreeHubCount).toBeGreaterThanOrEqual(1);
    expect(stats.maxDegree).toBe(2351);
    expect(bounds.radius).toBeGreaterThan(25);
    expect(bounds.avgSpacing).toBeGreaterThan(1.5);
    expect(store.edges.every((e) => e.highDegreeSpoke)).toBe(true);

    // 2D non-overlapping circle-packing separates the 2,351-node Engineering cluster from the 12-node Campus cluster
    const built2D = buildObsidianGraph(nodes, edges, {
      showHubs: true,
      showCrossLinks: false,
      visibleGroups: { hub: true, rule: true, causal: true, skill: true, dream: true, note: true },
    });
    const engHub = built2D.nodes.find((n) => n.id === "hub:engineering");
    const campusHub = built2D.nodes.find((n) => n.id === "hub:campus");
    expect(engHub).toBeDefined();
    expect(campusHub).toBeDefined();
    if (engHub && campusHub) {
      const sep = Math.hypot(engHub.x - campusHub.x, engHub.y - campusHub.y);
      // Must be well separated (> 600px apart) so the small cluster is never swallowed by the huge hub
      expect(sep).toBeGreaterThan(600);
    }
  });
});
