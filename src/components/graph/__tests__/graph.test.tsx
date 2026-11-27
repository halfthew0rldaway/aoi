import * as React from "react";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { buildConstellationLayout } from "@/components/graph/graph-layout";
import {
  buildObsidianGraph,
  DEFAULT_FORCE_PARAMS,
  stepForceSimulation,
} from "@/components/graph/obsidian-graph";
import { NeuralConstellation } from "@/components/graph/NeuralConstellation";
import { NeuralLabView } from "@/components/graph/NeuralLabView";
import { SimBar } from "@/components/graph/SimBar";
import { ApiAuthError, nexusApi } from "@/lib/api";
import type { MemoryGraphData, SimStreamEvent } from "@/types/nexus";

const SAMPLE_GRAPH_DATA: MemoryGraphData = {
  rules: [
    {
      id: 1,
      timestamp: "2026-11-25T10:00:00Z",
      category: "infra",
      lesson: "Bind Friday bridge strictly to Tailscale IP 100.111.24.88",
    },
    {
      id: 2,
      timestamp: "2026-11-26T08:30:00Z",
      category: "campus",
      lesson: "Sync UNDIRA kulon deadlines before 06:00 commute",
    },
  ],
  edges: [
    {
      id: 10,
      cause: "vps_disk_full",
      relation: "breaks",
      effect: "pocketdock_sync",
      confidence: 0.92,
      evidence_count: 4,
      updated_at: "2026-11-26T12:00:00Z",
    },
    {
      id: 11,
      cause: "pocketdock_sync",
      relation: "delays",
      effect: "morning_briefing",
      confidence: 0.81,
      evidence_count: 2,
      updated_at: "2026-11-26T12:05:00Z",
    },
  ],
  skills: [
    {
      slug: "windows-pc",
      name: "Windows PC Control",
      description: "Allowlisted process management for DESKTOP-8M96RAT",
    },
  ],
  dreams: [
    {
      title: "Nightly Graph Consolidation",
      date: "2026-11-26",
      summary: "Pruned stale commute rules and reinforced Tailscale ACL edge.",
    },
  ],
  matched_rule_ids: [],
};

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("buildConstellationLayout", () => {
  it("deterministically maps rules, causal_edges, skills, and dreams to finite 3D coordinates and builds cause -> effect edges", () => {
    const first = buildConstellationLayout(SAMPLE_GRAPH_DATA);
    const second = buildConstellationLayout(SAMPLE_GRAPH_DATA);

    expect(first).toEqual(second);

    // 2 rules + 3 unique causal entities (vps_disk_full, pocketdock_sync, morning_briefing) + 1 skill + 1 dream
    expect(first.nodes).toHaveLength(7);
    expect(first.edges).toHaveLength(2);

    for (const node of first.nodes) {
      expect(node.position).toHaveLength(3);
      for (const coord of node.position) {
        expect(Number.isFinite(coord)).toBe(true);
        expect(Number.isNaN(coord)).toBe(false);
      }
    }

    const nodeById = new Map(first.nodes.map((n) => [n.id, n]));
    for (const edge of first.edges) {
      const fromNode = nodeById.get(edge.fromId);
      const toNode = nodeById.get(edge.toId);
      expect(fromNode).toBeDefined();
      expect(toNode).toBeDefined();
      expect(edge.from).toEqual(fromNode?.position);
      expect(edge.to).toEqual(toNode?.position);
      for (const coord of [...edge.from, ...edge.to]) {
        expect(Number.isFinite(coord)).toBe(true);
      }
    }

    expect(first.edges[0]?.relation).toBe("breaks");
    expect(first.edges[0]?.confidence).toBeCloseTo(0.92);
  });

  it("applies knowledge filter, FTS5 matchedRuleIds, search query highlighting, and cascade edge activation", () => {
    const rulesOnly = buildConstellationLayout(SAMPLE_GRAPH_DATA, {
      filter: "rules",
    });
    expect(rulesOnly.nodes).toHaveLength(2);
    expect(rulesOnly.nodes.every((n) => n.kind === "rule")).toBe(true);
    expect(rulesOnly.edges).toHaveLength(0);

    const highlighted = buildConstellationLayout(SAMPLE_GRAPH_DATA, {
      matchedRuleIds: [1],
      activeLabels: new Set(["vps_disk_full", "pocketdock_sync"]),
    });

    const rule1 = highlighted.nodes.find((n) => n.id === "rule:1");
    const rule2 = highlighted.nodes.find((n) => n.id === "rule:2");
    const diskNode = highlighted.nodes.find((n) => n.label === "vps_disk_full");
    const briefingNode = highlighted.nodes.find(
      (n) => n.label === "morning_briefing",
    );

    expect(rule1?.highlighted).toBe(true);
    expect(rule1?.dim).toBe(false);
    expect(rule2?.highlighted).toBe(false);
    expect(rule2?.dim).toBe(true);
    expect(diskNode?.highlighted).toBe(true);
    expect(briefingNode?.dim).toBe(true);

    const activeEdge = highlighted.edges.find(
      (e) => e.relation === "breaks",
    );
    const inactiveEdge = highlighted.edges.find(
      (e) => e.relation === "delays",
    );
    expect(activeEdge?.active).toBe(true);
    expect(inactiveEdge?.active).toBe(false);
  });

  it("handles empty data and dreams missing optional summary/date gracefully", () => {
    const emptyLayout = buildConstellationLayout({
      rules: [],
      edges: [],
      skills: [],
      dreams: [],
      matched_rule_ids: [],
    });
    expect(emptyLayout.nodes).toEqual([]);
    expect(emptyLayout.edges).toEqual([]);

    const legacyDreamsData = {
      ...SAMPLE_GRAPH_DATA,
      dreams: [
        {
          title: "Snapshot Dream",
          content: "Condensed content from DREAMS.md",
          items: ["Item A"],
        } as unknown as MemoryGraphData["dreams"][number],
      ],
    };
    const layout = buildConstellationLayout(legacyDreamsData, {
      searchQuery: "Condensed",
    });
    const dreamNode = layout.nodes.find((n) => n.kind === "dream");
    expect(dreamNode?.highlighted).toBe(true);
    expect(
      dreamNode?.position.every((c) => Number.isFinite(c) && !Number.isNaN(c)),
    ).toBe(true);
  });
});

describe("NeuralConstellation WebGL fallback", () => {
  it("renders interactive 2D SVG constellation fallback when WebGL is unavailable", () => {
    const layout = buildConstellationLayout(SAMPLE_GRAPH_DATA, {
      activeLabels: new Set(["vps_disk_full", "pocketdock_sync"]),
    });
    const onSelectNode = vi.fn();

    render(
      <NeuralConstellation
        nodes={layout.nodes}
        edges={layout.edges}
        selectedNodeId={null}
        onSelectNode={onSelectNode}
      />,
    );

    const svg = screen.getByTestId("constellation-svg-fallback");
    expect(svg.tagName.toLowerCase()).toBe("svg");
    expect(screen.getByText(/2D Fallback/i)).toBeInTheDocument();

    const diskBtn = screen.getByRole("button", { name: /vps_disk_full/i });
    fireEvent.click(diskBtn);
    expect(onSelectNode).toHaveBeenCalledTimes(1);
    expect(onSelectNode.mock.calls[0]?.[0].label).toBe("vps_disk_full");

    const activeEdges = svg.querySelectorAll('line[data-active="true"]');
    expect(activeEdges.length).toBe(1);
  });
});

describe("NeuralLabView & MemoryInspector", () => {
  it("filters nodes via search input, inspects rule, triggers Forget Rule and Link Edge", async () => {
    const forgetSpy = vi
      .spyOn(nexusApi, "forgetRule")
      .mockResolvedValue({ ok: true, removed: 1 });
    const linkSpy = vi.spyOn(nexusApi, "linkEdge").mockResolvedValue({
      ok: true,
      edge: {
        id: 12,
        cause: "vps_disk_full",
        relation: "triggers",
        effect: "friday_doctor_alert",
        confidence: 0.95,
        evidence_count: 1,
        updated_at: "2026-11-27T05:00:00Z",
      },
    });
    const fetchGraphSpy = vi
      .spyOn(nexusApi, "fetchMemoryGraph")
      .mockResolvedValue({
        ...SAMPLE_GRAPH_DATA,
        matched_rule_ids: [1],
      });
    const onRefreshGraph = vi.fn();
    const onAuthRequired = vi.fn();

    render(
      <NeuralLabView
        graphData={SAMPLE_GRAPH_DATA}
        knowledgeFilter="all"
        onRefreshGraph={onRefreshGraph}
        onAuthRequired={onAuthRequired}
      />,
    );

    expect(screen.getByTestId("constellation-svg-fallback")).toBeInTheDocument();

    const searchInput = screen.getByLabelText(/Search memory graph/i);
    fireEvent.change(searchInput, { target: { value: "Tailscale" } });

    await waitFor(() => {
      const rule1Node = screen.getByRole("button", {
        name: /Bind Friday bridge strictly to Tailscale IP/i,
      });
      const rule2Node = screen.getByRole("button", {
        name: /Sync UNDIRA kulon deadlines/i,
      });
      expect(rule1Node).toHaveAttribute("data-highlighted", "true");
      expect(rule2Node).toHaveAttribute("data-dim", "true");
    });

    await waitFor(() => {
      expect(fetchGraphSpy).toHaveBeenCalledWith("Tailscale");
    });

    // Select rule 1 to open MemoryInspector
    fireEvent.click(
      screen.getByRole("button", {
        name: /Bind Friday bridge strictly to Tailscale IP/i,
      }),
    );

    const inspector = screen.getByRole("complementary", {
      name: /^Memory inspector$/i,
    });
    expect(inspector).toBeInTheDocument();
    expect(inspector).toHaveTextContent("infra");

    fireEvent.click(screen.getByRole("button", { name: /Forget Rule/i }));
    await waitFor(() => {
      expect(forgetSpy).toHaveBeenCalledWith(
        "Bind Friday bridge strictly to Tailscale IP 100.111.24.88",
      );
      expect(onRefreshGraph).toHaveBeenCalledTimes(1);
    });

    // Clear search and select causal node to inspect edge metadata & reinforce/link edge
    fireEvent.change(searchInput, { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: /vps_disk_full/i }));

    expect(screen.getByText(/4× evidence/i)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/^Relation$/i), {
      target: { value: "triggers" },
    });
    fireEvent.change(screen.getByLabelText(/^Effect$/i), {
      target: { value: "friday_doctor_alert" },
    });
    fireEvent.change(screen.getByLabelText(/^Confidence$/i), {
      target: { value: "0.95" },
    });

    fireEvent.click(screen.getByRole("button", { name: /Link Edge/i }));

    await waitFor(() => {
      expect(linkSpy).toHaveBeenCalledWith(
        "vps_disk_full",
        "triggers",
        "friday_doctor_alert",
        0.95,
      );
      expect(onRefreshGraph).toHaveBeenCalledTimes(2);
    });
  });

  it("invokes onAuthRequired when forgetRule throws ApiAuthError", async () => {
    vi.spyOn(nexusApi, "forgetRule").mockRejectedValueOnce(new ApiAuthError());
    const onAuthRequired = vi.fn();

    render(
      <NeuralLabView
        graphData={SAMPLE_GRAPH_DATA}
        knowledgeFilter="all"
        onRefreshGraph={vi.fn()}
        onAuthRequired={onAuthRequired}
      />,
    );

    fireEvent.click(
      screen.getByRole("button", {
        name: /Bind Friday bridge strictly to Tailscale IP/i,
      }),
    );
    fireEvent.click(screen.getByRole("button", { name: /Forget Rule/i }));

    await waitFor(() => {
      expect(onAuthRequired).toHaveBeenCalledTimes(1);
    });
  });

  it("filters by Skills / Dreams tabs and inspects Skill and Dream metadata", () => {
    render(
      <NeuralLabView
        graphData={SAMPLE_GRAPH_DATA}
        knowledgeFilter="all"
        onRefreshGraph={vi.fn()}
        onAuthRequired={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: /^Skills$/i }));
    expect(
      screen.getByRole("button", { name: /skill: Windows PC Control/i }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /rule:/i }),
    ).not.toBeInTheDocument();

    fireEvent.click(
      screen.getByRole("button", { name: /skill: Windows PC Control/i }),
    );
    expect(screen.getByText(/windows-pc/i)).toBeInTheDocument();
    expect(
      screen.getByText(/Allowlisted process management for DESKTOP-8M96RAT/i),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /^Dreams$/i }));
    fireEvent.click(
      screen.getByRole("button", { name: /dream: Nightly Graph Consolidation/i }),
    );
    expect(
      screen.getByText(/Pruned stale commute rules and reinforced Tailscale ACL edge\./i),
    ).toBeInTheDocument();
  });

  it("keeps Forget Rule confirmation visible when onRefreshGraph removes the node and clears it on next non-null node", async () => {
    vi.spyOn(nexusApi, "forgetRule").mockResolvedValue({ ok: true, removed: 1 });

    function StatefulGraphHarness() {
      const [data, setData] = React.useState<MemoryGraphData>(SAMPLE_GRAPH_DATA);
      return (
        <NeuralLabView
          graphData={data}
          knowledgeFilter="all"
          onRefreshGraph={() => {
            setData((prev) => ({
              ...prev,
              rules: prev.rules.filter((r) => r.id !== 1),
            }));
          }}
          onAuthRequired={vi.fn()}
        />
      );
    }

    render(<StatefulGraphHarness />);

    fireEvent.click(
      screen.getByRole("button", {
        name: /Bind Friday bridge strictly to Tailscale IP/i,
      }),
    );
    fireEvent.click(screen.getByRole("button", { name: /Forget Rule/i }));

    await waitFor(() => {
      expect(screen.getByRole("status")).toHaveTextContent("Removed 1 rule");
    });

    // Selecting a different non-null node clears the previous feedback
    fireEvent.click(
      screen.getByRole("button", {
        name: /Sync UNDIRA kulon deadlines/i,
      }),
    );
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });
});

describe("SimBar & Domino Simulation", () => {
  it("streams telemetry -> cascade -> response and renders domino chain and Friday response", async () => {
    const streamSpy = vi
      .spyOn(nexusApi, "streamSim")
      .mockImplementation(
        async (
          scenario: string,
          onEvent: (event: SimStreamEvent) => void,
        ) => {
          onEvent({
            type: "telemetry",
            data: {
              scenario,
              matched_count: 2,
              model: "local-bfs-preview",
            },
          });
          onEvent({
            type: "cascade",
            data: {
              chains: [
                {
                  trigger: "vps_disk_full",
                  chain: [
                    {
                      order: "1",
                      from: "vps_disk_full",
                      relation: "breaks",
                      to: "pocketdock_sync",
                      confidence: "0.92",
                      evidence_count: 4,
                    },
                    {
                      order: "2",
                      from: "pocketdock_sync",
                      relation: "delays",
                      to: "morning_briefing",
                      confidence: "0.81",
                      evidence_count: 2,
                    },
                  ],
                },
              ],
            },
          });
          onEvent({
            type: "response",
            data: {
              scenario,
              model: "local-bfs-preview",
              friday_response:
                "[LOCAL PREVIEW] Domino trace: vps_disk_full breaks pocketdock_sync and delays morning_briefing.",
              preview: true,
            },
          });
        },
      );

    const onCascadeUpdate = vi.fn();

    render(
      <SimBar
        onCascadeUpdate={onCascadeUpdate}
        onAuthRequired={vi.fn()}
      />,
    );

    // OrbShaping size=44 canvas renders cleanly
    const orbCanvas = screen.getByRole("img");
    expect(orbCanvas.tagName.toLowerCase()).toBe("canvas");

    const promptInput = screen.getByLabelText(/What-if simulation scenario/i);
    fireEvent.change(promptInput, {
      target: { value: "vps disk hits 100%" },
    });
    fireEvent.submit(promptInput.closest("form")!);

    await waitFor(() => {
      expect(streamSpy).toHaveBeenCalledWith(
        "vps disk hits 100%",
        expect.any(Function),
      );
    });

    expect(screen.getByText(/2 links matched/i)).toBeInTheDocument();
    expect(screen.getByText(/--\[breaks\]-->/i)).toBeInTheDocument();
    expect(screen.getByText(/--\[delays\]-->/i)).toBeInTheDocument();
    expect(
      screen.getByText(
        /Domino trace: vps_disk_full breaks pocketdock_sync and delays morning_briefing/i,
      ),
    ).toBeInTheDocument();
    expect(screen.getByText(/^LOCAL PREVIEW$/i)).toBeInTheDocument();
    expect(onCascadeUpdate).toHaveBeenCalled();

    // Collapsible Domino Analysis panel toggles cleanly
    const toggleBtn = screen.getByRole("button", { name: /Domino Analysis/i });
    expect(toggleBtn).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(toggleBtn);
    expect(toggleBtn).toHaveAttribute("aria-expanded", "false");
    expect(
      screen.queryByText(
        /Domino trace: vps_disk_full breaks pocketdock_sync and delays morning_briefing/i,
      ),
    ).not.toBeInTheDocument();
  });

  it("calls onAuthRequired when streamSim throws ApiAuthError", async () => {
    vi.spyOn(nexusApi, "streamSim").mockRejectedValueOnce(new ApiAuthError());
    const onAuthRequired = vi.fn();

    render(
      <SimBar
        onCascadeUpdate={vi.fn()}
        onAuthRequired={onAuthRequired}
      />,
    );

    const promptInput = screen.getByLabelText(/What-if simulation scenario/i);
    fireEvent.change(promptInput, { target: { value: "vps offline" } });
    fireEvent.submit(promptInput.closest("form")!);

    await waitFor(() => {
      expect(onAuthRequired).toHaveBeenCalledTimes(1);
    });
  });

  it("integrates SimBar cascade inside NeuralLabView and highlights active constellation edges", async () => {
    vi.spyOn(nexusApi, "streamSim").mockImplementation(
      async (scenario, onEvent) => {
        onEvent({
          type: "telemetry",
          data: { scenario, matched_count: 1, model: "friday-sim-live" },
        });
        onEvent({
          type: "cascade",
          data: {
            chains: [
              {
                trigger: "vps_disk_full",
                chain: [
                  {
                    order: "1",
                    from: "vps_disk_full",
                    relation: "breaks",
                    to: "pocketdock_sync",
                    confidence: "0.92",
                    evidence_count: 4,
                  },
                ],
              },
            ],
          },
        });
        onEvent({
          type: "response",
          data: {
            scenario,
            model: "friday-sim-live",
            friday_response: "Run friday-doctor --heal to clear VPS logs.",
            preview: false,
          },
        });
      },
    );

    render(
      <NeuralLabView
        graphData={SAMPLE_GRAPH_DATA}
        knowledgeFilter="all"
        initialSimQuery="vps disk full"
        onRefreshGraph={vi.fn()}
        onAuthRequired={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(
        screen.getByText(/Run friday-doctor --heal to clear VPS logs\./i),
      ).toBeInTheDocument();
    });

    const svg = screen.getByTestId("constellation-svg-fallback");
    await waitFor(() => {
      expect(svg.querySelectorAll('line[data-active="true"]').length).toBe(1);
    });
  });

  it("resets lastInitialQueryRef when initialQuery becomes null so the same scenario can re-run, and guards in-flight duplicate submissions", async () => {
    let resolveFirst!: () => void;
    const streamSpy = vi
      .spyOn(nexusApi, "streamSim")
      .mockImplementationOnce(
        () =>
          new Promise<void>((resolve) => {
            resolveFirst = resolve;
          }),
      )
      .mockResolvedValueOnce();

    const onInitialQueryConsumed = vi.fn();

    const { rerender } = render(
      <SimBar
        initialQuery="vps disk full"
        onInitialQueryConsumed={onInitialQueryConsumed}
        onCascadeUpdate={vi.fn()}
        onAuthRequired={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(streamSpy).toHaveBeenCalledTimes(1);
      expect(onInitialQueryConsumed).toHaveBeenCalledTimes(1);
    });

    // Duplicate submit while first stream is still in-flight should be ignored
    const form = screen
      .getByLabelText(/What-if simulation scenario/i)
      .closest("form")!;
    fireEvent.submit(form);
    expect(streamSpy).toHaveBeenCalledTimes(1);

    resolveFirst();
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /Run Sim/i })).not.toBeDisabled();
    });

    // Clearing initialQuery to null then passing the same scenario again re-runs it
    rerender(
      <SimBar
        initialQuery={null}
        onInitialQueryConsumed={onInitialQueryConsumed}
        onCascadeUpdate={vi.fn()}
        onAuthRequired={vi.fn()}
      />,
    );

    rerender(
      <SimBar
        initialQuery="vps disk full"
        onInitialQueryConsumed={onInitialQueryConsumed}
        onCascadeUpdate={vi.fn()}
        onAuthRequired={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(streamSpy).toHaveBeenCalledTimes(2);
      expect(onInitialQueryConsumed).toHaveBeenCalledTimes(2);
    });
  });
});

describe("Obsidian force graph topology & physics", () => {
  it("builds FRIDAY CORE and domain hubs with degree-scaled radii and settles finite coordinates", () => {
    const base = buildConstellationLayout(SAMPLE_GRAPH_DATA);
    const graph = buildObsidianGraph(base.nodes, base.edges, {
      showHubs: true,
      showCrossLinks: true,
      visibleGroups: {
        hub: true,
        rule: true,
        causal: true,
        skill: true,
        dream: true,
      },
    });

    const core = graph.nodes.find((n) => n.id === "hub:core");
    expect(core).toBeDefined();
    expect(core!.degree).toBeGreaterThan(0);
    expect(core!.radius).toBeGreaterThan(7);

    // Every edge connects valid node ids
    const idSet = new Set(graph.nodes.map((n) => n.id));
    for (const edge of graph.edges) {
      expect(idSet.has(edge.sourceId)).toBe(true);
      expect(idSet.has(edge.targetId)).toBe(true);
    }

    // Run 30 physics steps and confirm all coordinates stay finite
    for (let i = 0; i < 30; i += 1) {
      stepForceSimulation(
        graph.nodes,
        graph.edges,
        DEFAULT_FORCE_PARAMS,
        0.5,
        null,
      );
    }
    for (const node of graph.nodes) {
      expect(Number.isFinite(node.x)).toBe(true);
      expect(Number.isFinite(node.y)).toBe(true);
    }
  });
});
