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
  classifyDomain,
  DEFAULT_FORCE_PARAMS,
  stepForceSimulation,
} from "@/components/graph/obsidian-graph";
import { NeuralConstellation } from "@/components/graph/NeuralConstellation";
import { MemoryInspector } from "@/components/graph/MemoryInspector";
import { NeuralLabView } from "@/components/graph/NeuralLabView";
import { ApiAuthError, nexusApi } from "@/lib/api";
import type { MemoryGraphData } from "@/types/nexus";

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
  it("loads subsequent rule and edge pages without losing earlier graph items", async () => {
    const firstPage: MemoryGraphData = {
      ...SAMPLE_GRAPH_DATA,
      rules: SAMPLE_GRAPH_DATA.rules.slice(0, 1),
      edges: SAMPLE_GRAPH_DATA.edges.slice(0, 1),
      rules_page: { total: 2, limit: 1, has_more: true, next_cursor: 1 },
      edges_page: { total: 2, limit: 1, has_more: true, next_cursor: 10 },
    };
    const nextPage: MemoryGraphData = {
      ...SAMPLE_GRAPH_DATA,
      rules: SAMPLE_GRAPH_DATA.rules.slice(1),
      edges: SAMPLE_GRAPH_DATA.edges.slice(1),
      rules_page: { total: 2, limit: 1, has_more: false, next_cursor: null },
      edges_page: { total: 2, limit: 1, has_more: false, next_cursor: null },
      intel_nodes: [],
      intel_nodes_page: { total: 0, limit: 100, has_more: false, next_cursor: null },
      notes: [],
      notes_page: { total: 0, limit: 100, has_more: false, next_cursor: null },
    };
    const fetchGraphSpy = vi
      .spyOn(nexusApi, "fetchMemoryGraph")
      .mockResolvedValue(nextPage);

    render(<NeuralLabView graphData={firstPage} />);

    fireEvent.click(screen.getByRole("button", { name: /Load more \(2\/4\)/i }));

    await waitFor(() => {
      expect(fetchGraphSpy).toHaveBeenCalledWith(
        undefined,
        expect.objectContaining({
          limit: 100,
          rules_after_id: 1,
          edges_after_id: 10,
        }),
      );
      expect(
        screen.getByRole("button", { name: /Sync UNDIRA kulon deadlines/i }),
      ).toBeInTheDocument();
      expect(screen.getByText(/2\/2 rules/)).toBeInTheDocument();
    });

    expect(screen.queryByRole("button", { name: /Load more/i })).not.toBeInTheDocument();
  });

  it("loads pages and slices displayed items using the graph load slider", async () => {
    const firstPage: MemoryGraphData = {
      ...SAMPLE_GRAPH_DATA,
      rules: SAMPLE_GRAPH_DATA.rules.slice(0, 1),
      edges: SAMPLE_GRAPH_DATA.edges.slice(0, 1),
      rules_page: { total: 2, limit: 1, has_more: true, next_cursor: 1 },
      edges_page: { total: 2, limit: 1, has_more: true, next_cursor: 10 },
    };
    const nextPage: MemoryGraphData = {
      ...SAMPLE_GRAPH_DATA,
      rules: SAMPLE_GRAPH_DATA.rules.slice(1),
      edges: SAMPLE_GRAPH_DATA.edges.slice(1),
      rules_page: { total: 2, limit: 1, has_more: false, next_cursor: null },
      edges_page: { total: 2, limit: 1, has_more: false, next_cursor: null },
      intel_nodes: [],
      intel_nodes_page: { total: 0, limit: 100, has_more: false, next_cursor: null },
      notes: [],
      notes_page: { total: 0, limit: 100, has_more: false, next_cursor: null },
    };
    const fetchGraphSpy = vi
      .spyOn(nexusApi, "fetchMemoryGraph")
      .mockResolvedValue(nextPage);

    render(<NeuralLabView graphData={firstPage} />);

    const slider = screen.getByRole("slider", { name: /Graph items to load/i });
    expect(slider).toHaveAttribute("max", "4");
    expect(slider).toHaveValue("2");

    fireEvent.change(slider, { target: { value: "4" } });
    fireEvent.pointerUp(slider);

    await waitFor(() => {
      expect(fetchGraphSpy).toHaveBeenCalledTimes(1);
      expect(
        screen.getByRole("button", { name: /Sync UNDIRA kulon deadlines/i }),
      ).toBeInTheDocument();
    });

    // Sliding down slices displayed items in memory without refetching
    fireEvent.change(slider, { target: { value: "1" } });
    await waitFor(() => {
      expect(screen.getByText("1/4")).toBeInTheDocument();
    });
    expect(fetchGraphSpy).toHaveBeenCalledTimes(1);
  });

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
      expect(fetchGraphSpy).toHaveBeenCalledWith(
        "Tailscale",
        expect.objectContaining({ limit: 100 }),
      );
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
    expect(inspector).toHaveTextContent(/infra/i);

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
        note: true,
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

describe("Canonical Intel Graph & Inspector integration", () => {
  it("projects intel_nodes into buildConstellationLayout and renders full Canonical citations in MemoryInspector", async () => {
    const updateSpy = vi
      .spyOn(nexusApi, "updateIntelNodeStatus")
      .mockResolvedValue({ ok: true });
    const onRefreshGraph = vi.fn().mockResolvedValue(undefined);

    const enrichedGraph: MemoryGraphData = {
      ...SAMPLE_GRAPH_DATA,
      intel_nodes: [
        {
          id: 99,
          topic_key: "ai_ml:deepseek-v4-reasoning",
          category: "ai_ml",
          title: "DeepSeek V4 Open-Weight Tool Calling",
          summary: "Improved multi-step JSON tool reliability with balanced token cost.",
          key_facts: [
            { date: "2026-11-27", fact: "Structured tool call pass rate hit 94%" },
          ],
          metrics: {},
          sources: [
            {
              title: "HuggingFace Daily Papers",
              url: "https://huggingface.co/papers/2611.0001",
              domain: "huggingface.co",
              published_at: "2026-11-27",
              crawled_at: "2026-11-27 10:00:00 WIB",
              trust_score: 0.92,
            },
          ],
          related_entities: ["DeepSeek", "Agent"],
          personal_relevance: "Applicable to AOI engine & AI workflow",
          status: "verified",
          confidence: 0.91,
          corroboration_count: 2,
          affinity_score: 0.4,
          batch_id: "batch-ai-1",
          first_seen: "2026-11-27 09:00:00 WIB",
          last_updated: "2026-11-27 10:00:00 WIB",
          ttl_expires_at: "2026-12-18 10:00:00 WIB",
          created_ts: 1732670000,
          updated_ts: 1732673600,
        },
      ],
    };

    const layout = buildConstellationLayout(enrichedGraph);
    const intelLayoutNode = layout.nodes.find((n) => n.id === "intel:99");
    expect(intelLayoutNode).toBeDefined();
    expect(
      Boolean(
        intelLayoutNode?.raw &&
          typeof intelLayoutNode.raw === "object" &&
          "canonical" in intelLayoutNode.raw,
      ),
    ).toBe(true);

    render(
      <MemoryInspector
        open
        node={intelLayoutNode ?? null}
        allEdges={[]}
        onClose={vi.fn()}
        onRefreshGraph={onRefreshGraph}
        onAuthRequired={vi.fn()}
      />,
    );

    expect(
      screen.getByText(/DeepSeek V4 Open-Weight Tool Calling/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Structured tool call pass rate hit 94%/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/huggingface\.co — HuggingFace Daily Papers/i),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /^Verify$/i }));
    await waitFor(() => {
      expect(updateSpy).toHaveBeenCalledWith(99, "verified");
    });
    expect(onRefreshGraph).toHaveBeenCalledTimes(1);
  });
});

describe("classifyDomain (neural graph categorization)", () => {
  it("routes indonesia_politics, crypto, gold_markets, and indonesia_tech to dedicated hubs instead of Engineering & Dev", () => {
    const politicsLayout = buildConstellationLayout({
      rules: [],
      edges: [],
      skills: [],
      dreams: [],
      matched_rule_ids: [],
      intel_nodes: [
        {
          id: 1,
          topic_key: "indonesia_politics:dpr-ruu",
          category: "indonesia_politics",
          title: "DPR Revises Regional Election Bill",
          summary: "Parliamentary coalition debates new pilkada threshold.",
          key_facts: [],
          metrics: {},
          sources: [],
          related_entities: ["DPR"],
          personal_relevance: "Domestic policy update",
          status: "verified",
          confidence: 0.85,
          corroboration_count: 2,
          affinity_score: 0.3,
          batch_id: "b1",
          first_seen: "2026-11-28",
          last_updated: "2026-11-28",
          ttl_expires_at: "2026-12-18",
          created_ts: 1,
          updated_ts: 1,
        },
        {
          id: 2,
          topic_key: "crypto:btc-etf",
          category: "crypto",
          title: "Bitcoin Institutional Inflows",
          summary: "Spot ETF inflows hit weekly high.",
          key_facts: [],
          metrics: {},
          sources: [],
          related_entities: ["BTC"],
          personal_relevance: "Market tracking",
          status: "verified",
          confidence: 0.82,
          corroboration_count: 1,
          affinity_score: 0.2,
          batch_id: "b2",
          first_seen: "2026-11-28",
          last_updated: "2026-11-28",
          ttl_expires_at: "2026-12-18",
          created_ts: 1,
          updated_ts: 1,
        },
        {
          id: 3,
          topic_key: "indonesia_tech:komdigi",
          category: "indonesia_tech",
          title: "Komdigi AI Regulation Draft",
          summary: "Domestic telecom and fintech compliance roadmap.",
          key_facts: [],
          metrics: {},
          sources: [],
          related_entities: ["Komdigi"],
          personal_relevance: "Local tech policy",
          status: "verified",
          confidence: 0.8,
          corroboration_count: 1,
          affinity_score: 0.2,
          batch_id: "b3",
          first_seen: "2026-11-28",
          last_updated: "2026-11-28",
          ttl_expires_at: "2026-12-18",
          created_ts: 1,
          updated_ts: 1,
        },
      ],
    });

    const politicsNode = politicsLayout.nodes.find((n) => n.id === "intel:1");
    const cryptoNode = politicsLayout.nodes.find((n) => n.id === "intel:2");
    const indoTechNode = politicsLayout.nodes.find((n) => n.id === "intel:3");

    expect(politicsNode).toBeDefined();
    expect(cryptoNode).toBeDefined();
    expect(indoTechNode).toBeDefined();

    expect(classifyDomain(politicsNode!).id).toBe("hub:politics");
    expect(classifyDomain(cryptoNode!).id).toBe("hub:markets");
    expect(classifyDomain(indoTechNode!).id).toBe("hub:indo_tech");
  });

  it("prevents substring false positives (e.g. intelligence -> intel/Silicon) and falls back to General & Context instead of Engineering & Dev", () => {
    const intelReportNode = {
      id: "rule:77",
      kind: "rule" as const,
      label: "Diplomatic intelligence briefing on border talks",
      sublabel: "briefing",
      position: [0, 0, 0] as [number, number, number],
      highlighted: false,
      dim: false,
      raw: {
        id: 77,
        timestamp: "2026-11-28T00:00:00Z",
        category: "briefing",
        lesson: "Diplomatic intelligence briefing on border talks",
      },
    };
    expect(classifyDomain(intelReportNode).id).toBe("hub:general");

    const unmatchedNode = {
      id: "rule:88",
      kind: "rule" as const,
      label: "Buy groceries before weekend",
      sublabel: "context",
      position: [0, 0, 0] as [number, number, number],
      highlighted: false,
      dim: false,
      raw: {
        id: 88,
        timestamp: "2026-11-28T00:00:00Z",
        category: "context",
        lesson: "Buy groceries before weekend",
      },
    };
    expect(classifyDomain(unmatchedNode).id).toBe("hub:general");
  });

  it("exposes graph motion preference (adaptive default) and disables force sliders when switched to static", async () => {
    const { ObsidianForceGraph } = await import("@/components/graph/ObsidianForceGraph");
    const layout = buildConstellationLayout(SAMPLE_GRAPH_DATA);
    render(
      <ObsidianForceGraph
        nodes={layout.nodes}
        edges={layout.edges}
        selectedNodeId={null}
        onSelectNode={vi.fn()}
      />,
    );

    const motionSelect = screen.getByLabelText(/Motion/i) as HTMLSelectElement;
    expect(motionSelect.value).toBe("adaptive");

    const centerSlider = screen.getByLabelText(/Center force/i) as HTMLInputElement;
    expect(centerSlider.disabled).toBe(false);

    fireEvent.change(motionSelect, { target: { value: "static" } });
    expect(centerSlider.disabled).toBe(true);
    expect(screen.getByText(/Motion and force adjustments are paused\./i)).toBeInTheDocument();
  });

  it("assigns deterministic per-node star driftPhase and highlights newly arrived nodes since last visit", async () => {
    const layout = buildConstellationLayout(SAMPLE_GRAPH_DATA);
    const { buildObsidianGraph } = await import("@/components/graph/obsidian-graph");
    const built = buildObsidianGraph(layout.nodes, layout.edges, {
      showHubs: true,
      showCrossLinks: true,
      visibleGroups: { hub: true, rule: true, causal: true, skill: true, dream: true, note: true },
    });
    const realNodes = built.nodes.filter((n) => n.kind !== "hub");
    expect(realNodes.length).toBeGreaterThan(1);
    expect(realNodes.every((n) => typeof n.driftPhase === "number")).toBe(true);
    expect(new Set(realNodes.map((n) => n.driftPhase)).size).toBeGreaterThan(1);

    window.localStorage.setItem("aoi.graph.seenNodeIds.v1", JSON.stringify([realNodes[0].id]));
    const { ObsidianForceGraph } = await import("@/components/graph/ObsidianForceGraph");
    render(
      <ObsidianForceGraph
        nodes={layout.nodes}
        edges={layout.edges}
        selectedNodeId={null}
        onSelectNode={vi.fn()}
      />,
    );
    expect(
      await screen.findByText(new RegExp(`\\+${realNodes.length - 1} new`, "i")),
    ).toBeInTheDocument();
    window.localStorage.removeItem("aoi.graph.seenNodeIds.v1");
  });
});

