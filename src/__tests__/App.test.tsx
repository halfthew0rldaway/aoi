import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import App, { SurfaceErrorBoundary } from "@/App";
import * as apiModule from "@/lib/api";
import { ApiAuthError, nexusApi } from "@/lib/api";
import type {
  CanonicalIntelNode,
  HealthStatus,
  IntelStatusResponse,
  MemoryGraphData,
  NodesResponse,
  PocketDockTask,
  PulseData,
} from "@/types/nexus";

const SAMPLE_HEALTH: HealthStatus = {
  ok: true,
  mode: "live",
  workspace: "/opt/friday",
  db_ok: true,
  pocketdock_reachable: true,
  auth_required: true,
};

const SAMPLE_PULSE: PulseData = {
  mood: {
    updated_at: "2026-11-27T04:00:00Z",
    mood_key: "focused",
    mood_name: "Focused Sentinel",
    vibe: "Steady telemetry",
    loyalty_core: "prime",
    intelligence_index: "0.94",
  },
  protocol: {
    mode: "normal",
    title: "Normal Operations",
  },
  profile: {
    user: {
      name: "Bleu",
      metrics: { focus_hours: 6.5 },
      career: {
        schedule: "Pekayon ↔ Cikarang 06:30–17:30",
        workplace: "Cikarang",
      },
      automation_triggers: ["kulon_sync"],
    },
  },
  campus: null,
  gaming: null,
  github: null,
  journey: [
    {
      timestamp: "2026-11-27T01:00:00Z",
      type: "insight",
      title: "Tailscale ACL verified",
      details: "Only tailnet peers reach 18890.",
    },
  ],
};

const SAMPLE_NODES_RESPONSE: NodesResponse = {
  nodes: [
    {
      name: "vps",
      ip: "100.111.24.88",
      role: "OpenClaw Gateway",
      os: "linux",
      online: true,
      latency_ms: 14,
      last_seen: "2026-11-27T04:00:00Z",
      actions: ["doctor_heal"],
    },
    {
      name: "fedora",
      ip: "100.88.133.115",
      role: "Workstation",
      os: "linux",
      online: true,
      latency_ms: 2,
      last_seen: "2026-11-27T04:00:00Z",
      actions: ["kulon_sync"],
    },
  ],
  sentinel: {
    ssh_failed_count: 1,
    listening_ports: [18789, 18890],
    alerts: [],
    source: "live",
  },
};

const SAMPLE_GRAPH: MemoryGraphData = {
  rules: [
    {
      id: 1,
      timestamp: "2026-11-25T10:00:00Z",
      category: "infra",
      lesson: "Bind Friday bridge strictly to Tailscale IP 100.111.24.88",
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
  ],
  skills: [
    {
      slug: "windows-pc",
      name: "Windows PC Control",
      description: "Allowlisted process management",
    },
  ],
  dreams: [
    {
      title: "Nightly Graph Consolidation",
      date: "2026-11-26",
      summary: "Pruned stale commute rules.",
    },
  ],
  matched_rule_ids: [],
};

const SAMPLE_TASKS: PocketDockTask[] = [
  {
    id: "task-1",
    title: "Verify friday-doctor cron output",
    notes: "Check 8-point checks",
    statusName: "TODO",
    priorityWeight: 3,
    dueAt: null,
    serializedTags: '["ops"]',
    sourcePocketItemId: null,
    createdAt: 1700000000000,
    updatedAt: 1700000100000,
    completedAt: null,
  },
];

function mockInitialApis() {
  vi.spyOn(nexusApi, "fetchHealth").mockResolvedValue(SAMPLE_HEALTH);
  vi.spyOn(nexusApi, "fetchPulse").mockResolvedValue(SAMPLE_PULSE);
  vi.spyOn(nexusApi, "fetchNodes").mockResolvedValue(SAMPLE_NODES_RESPONSE);
  vi.spyOn(nexusApi, "fetchMemoryGraph").mockResolvedValue(SAMPLE_GRAPH);
  vi.spyOn(nexusApi, "fetchPocketDockTasks").mockResolvedValue({
    ok: true,
    reachable: true,
    tasks: SAMPLE_TASKS,
  });
  vi.spyOn(nexusApi, "fetchChatStatus").mockResolvedValue({
    ok: true,
    active_engine: "local_brain",
    engines: {
      remote_llm: {
        available: false,
        source: "none",
        base_url: "https://router.ariaseta.com/v1",
        models: ["deepseek-v4.1-flash:fast"],
      },
      ollama: { available: false, models: [] },
      local_brain: {
        available: true,
        loaded_files: ["soul"],
        rules_count: 1,
        edges_count: 1,
        skills_count: 1,
      },
    },
    persona: {
      name: "Friday",
      mood_name: "Focused Sentinel",
      vibe: "Steady telemetry",
      intelligence_index: "0.94",
      protocol_mode: "normal",
      loaded_files: ["soul"],
    },
  });
}

function findSurfaceHeading(name: string | RegExp) {
  return screen.findByRole("heading", { name }, { timeout: 15_000 });
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.localStorage.clear();
});

describe("App", () => {
  it("renders FridayChatView by default, switches to SituationView, IntelFeedView, NeuralLabView, and CouncilView, and opens CommandPalette on Ctrl+K", async () => {
    mockInitialApis();

    render(<App />);

    // Default surface: Friday Main Room, then switch to Situation HUD
    expect(
      await screen.findByRole("heading", { name: /Friday is listening, Bleu/i }),
    ).toBeInTheDocument();
    expect(screen.getByText(/Live VPS/i)).toBeInTheDocument();

    const rail = screen.getByRole("complementary", {
      name: "Primary navigation",
    });
    expect(within(rail).queryByRole("button", { name: /What-If Sim/i })).toBeNull();

    fireEvent.click(within(rail).getByRole("button", { name: /Situation/i }));
    expect(
      await findSurfaceHeading("Situation HUD"),
    ).toBeInTheDocument();
    expect(screen.getAllByText("Focused Sentinel").length).toBeGreaterThan(0);
    expect(
      screen.getByText("Verify friday-doctor cron output"),
    ).toBeInTheDocument();

    // Switch to Intel Feed via LeftRail
    fireEvent.click(within(rail).getByRole("button", { name: /Intel Feed/i }));
    expect(
      await findSurfaceHeading(/Intel Feed & Autonomous Learning/i),
    ).toBeInTheDocument();

    // Switch to Neural Graph via LeftRail
    fireEvent.click(within(rail).getByRole("button", { name: /Neural Graph/i }));

    expect(
      await findSurfaceHeading("Neural Memory Constellation"),
    ).toBeInTheDocument();
    expect(
      await screen.findByTestId("constellation-svg-fallback"),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Run Sim/i })).toBeNull();

    // Switch to Council via LeftRail
    fireEvent.click(within(rail).getByRole("button", { name: /Council/i }));
    expect(
      await findSurfaceHeading("Council War Room"),
    ).toBeInTheDocument();

    // Open CommandPalette with Ctrl+K and switch back to Situation
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    const paletteDialog = screen.getByRole("dialog", {
      name: "Command palette",
    });
    expect(paletteDialog).toBeInTheDocument();
    const searchInput = within(paletteDialog).getByRole("textbox");
    fireEvent.change(searchInput, { target: { value: "Situation" } });
    fireEvent.click(
      within(paletteDialog).getByRole("button", { name: /Situation/i }),
    );
    expect(
      await findSurfaceHeading("Situation HUD"),
    ).toBeInTheDocument();
  }, 20_000);

  it("shows the true intel node total in the sidebar when the status payload caps its node list at 500", async () => {
    mockInitialApis();

    const baseNode: CanonicalIntelNode = {
      id: 1,
      topic_key: "silicon:capped-node",
      category: "silicon",
      title: "Capped intel node",
      summary: "A canonical node returned in the bounded status snapshot.",
      key_facts: [],
      metrics: {},
      sources: [],
      related_entities: [],
      personal_relevance: "",
      status: "verified",
      confidence: 0.9,
      corroboration_count: 1,
      affinity_score: 0.5,
      batch_id: "batch-capped",
      first_seen: "2026-11-30 08:00 WIB",
      last_updated: "2026-11-30 08:00 WIB",
      ttl_expires_at: null,
      created_ts: 1764480000,
      updated_ts: 1764480000,
    };

    const cappedStatus: IntelStatusResponse = {
      ok: true,
      guard: {
        level: "nominal",
        allow_crawl: true,
        allow_llm_heavy: true,
        reasons: [],
        disk_free_gb: 40,
        disk_pct: 30,
        mem_available_mb: 2048,
        swap_pct: 1,
        checked_at: "2026-11-30 08:00 WIB",
      },
      progress: {
        state: "idle",
        stage: "Standby",
        active_cli: null,
        active_feed: null,
        percent: 0,
        scanned: 0,
        merged: 0,
        created: 0,
        rejected: 0,
        started_at: null,
        finished_at: null,
        last_error: null,
        auto_scheduler: true,
      },
      db_size_kb: 1024,
      nodes_total: 612,
      nodes_limit: 500,
      nodes_complete: false,
      category_stats: [],
      nodes: Array.from({ length: 500 }, (_, index) => ({
        ...baseNode,
        id: index + 1,
        topic_key: `silicon:capped-node-${index + 1}`,
      })),
      feeds: [],
      batches: [],
      watchlists: [],
      episodes: [],
      affinity: [],
      clis: [],
      alerts: [],
      unacked_alerts_count: 0,
      hardware_targets: [],
    };

    vi.spyOn(nexusApi, "fetchIntelStatus").mockResolvedValue(cappedStatus);

    render(<App />);

    const rail = screen.getByRole("complementary", {
      name: "Primary navigation",
    });
    fireEvent.click(within(rail).getByRole("button", { name: /Intel Feed/i }));
    expect(
      await findSurfaceHeading(/Intel Feed & Autonomous Learning/i),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Sync/i }));

    await waitFor(() => {
      expect(within(rail).getByText("612")).toBeInTheDocument();
    });
    expect(within(rail).queryByText("500")).toBeNull();
  });

  it("recovers from HTTP 401 ApiAuthError by opening TokenPromptModal, saving token via setAuthToken, and retrying", async () => {
    mockInitialApis();
    const setTokenSpy = vi.spyOn(apiModule, "setAuthToken");
    const setProtocolSpy = vi
      .spyOn(nexusApi, "setProtocol")
      .mockRejectedValueOnce(new ApiAuthError("Unauthorized", true))
      .mockResolvedValueOnce({
        ok: true,
        protocol: {
          mode: "workshop",
          title: "Workshop Mode",
        },
      });

    const user = userEvent.setup();
    render(<App />);

    expect(
      await screen.findByRole("heading", { name: /Friday is listening, Bleu/i }),
    ).toBeInTheDocument();

    // Trigger a protected mutation from TopBar protocol dropdown
    const protocolTrigger = screen.getByRole("button", {
      name: /Protocol mode:/i,
    });
    await user.click(protocolTrigger);
    await user.click(await screen.findByRole("menuitem", { name: /Workshop/i }));

    const modal = await screen.findByRole("dialog", {
      name: /Bridge Authorization Required/i,
    });
    expect(modal).toBeInTheDocument();

    const tokenInput = within(modal).getByLabelText(/Bridge API token/i);
    fireEvent.change(tokenInput, { target: { value: "tailnet-secret-42" } });
    fireEvent.click(within(modal).getByRole("button", { name: /Save Token/i }));

    await waitFor(() => {
      expect(setTokenSpy).toHaveBeenCalledWith("tailnet-secret-42");
      expect(setProtocolSpy).toHaveBeenCalledTimes(2);
    });

    await waitFor(() => {
      expect(
        screen.queryByRole("dialog", { name: /Bridge Authorization Required/i }),
      ).not.toBeInTheDocument();
      expect(
        screen.getByRole("button", { name: /Protocol mode: Workshop/i }),
      ).toBeInTheDocument();
    });
  });

  it("does not raise the token modal when a 401 is not a credential rejection", async () => {
    mockInitialApis();
    // A provider-side auth error surfacing through a tool must not be read as "the
    // user needs to paste the bridge token". Previously every ApiAuthError prompted.
    vi.spyOn(nexusApi, "setProtocol").mockRejectedValueOnce(
      new ApiAuthError("Unauthorized", false),
    );

    const user = userEvent.setup();
    render(<App />);

    expect(
      await screen.findByRole("heading", { name: /Friday is listening, Bleu/i }),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Protocol mode:/i }));
    await user.click(await screen.findByRole("menuitem", { name: /Workshop/i }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
  });

  it("shows loading skeletons while initial telemetry loads and displays inline error recovery banner on bridge failure", async () => {
    vi.spyOn(nexusApi, "fetchHealth").mockRejectedValueOnce(
      new Error("Bridge unreachable"),
    );
    vi.spyOn(nexusApi, "fetchPulse").mockRejectedValueOnce(
      new Error("Bridge unreachable"),
    );
    vi.spyOn(nexusApi, "fetchNodes").mockRejectedValueOnce(
      new Error("Bridge unreachable"),
    );
    vi.spyOn(nexusApi, "fetchMemoryGraph").mockRejectedValueOnce(
      new Error("Bridge unreachable"),
    );
    vi.spyOn(nexusApi, "fetchPocketDockTasks").mockRejectedValueOnce(
      new Error("Bridge unreachable"),
    );

    render(<App />);

    expect(screen.getByTestId("aoi-loading-skeleton")).toBeInTheDocument();

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/Bridge unreachable/i);

    // Retry succeeds
    mockInitialApis();
    fireEvent.click(within(alert).getByRole("button", { name: /Retry/i }));

    expect(
      await screen.findByRole("heading", { name: /Friday is listening, Bleu/i }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("refreshes PocketDock tasks when CouncilView reports pushed tasks", async () => {
    mockInitialApis();
    const fetchTasksSpy = vi
      .spyOn(nexusApi, "fetchPocketDockTasks")
      .mockResolvedValueOnce({
        ok: true,
        reachable: true,
        tasks: SAMPLE_TASKS,
      })
      .mockResolvedValueOnce({
        ok: true,
        reachable: true,
        tasks: [
          ...SAMPLE_TASKS,
          {
            id: "task-council-1",
            title: "Run bridge dry-run",
            notes: null,
            statusName: "TODO",
            priorityWeight: 2,
            dueAt: null,
            serializedTags: '["council"]',
            sourcePocketItemId: null,
            createdAt: 1700000200000,
            updatedAt: 1700000200000,
            completedAt: null,
          },
        ],
      });

    vi.spyOn(nexusApi, "streamCouncil").mockImplementation(
      async (_payload, onEvent) => {
        onEvent({
          type: "verdict",
          data: {
            model: "friday-prime-judge",
            latency_ms: 120,
            response: "- Run bridge dry-run",
            preview: false,
          },
        });
      },
    );

    vi.spyOn(nexusApi, "pushPocketDockTasks").mockResolvedValue({
      ok: true,
      reachable: true,
      applied: 1,
      tasks: [],
    });

    render(<App />);
    await findSurfaceHeading(/Friday is listening, Bleu/i);

    const rail = screen.getByRole("complementary", {
      name: "Primary navigation",
    });
    fireEvent.click(within(rail).getByRole("button", { name: /Council/i }));

    await screen.findByLabelText(/Council topic/i, {}, { timeout: 15_000 });
    fireEvent.change(screen.getByLabelText(/Council topic/i), {
      target: { value: "Verify bridge rollout" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Convene Council/i }));

    const pushBtn = await screen.findByRole("button", {
      name: /Push Verdict → PocketDock/i,
    });
    fireEvent.click(pushBtn);

    const dialog = screen.getByRole("dialog", {
      name: /Push Verdict to PocketDock/i,
    });
    fireEvent.click(within(dialog).getByRole("button", { name: /Confirm Push/i }));

    await waitFor(() => {
      expect(fetchTasksSpy).toHaveBeenCalledTimes(2);
    });

    fireEvent.click(within(rail).getByRole("button", { name: /Situation/i }));
    await findSurfaceHeading("Situation HUD");
    expect(await screen.findByText("Run bridge dry-run")).toBeInTheDocument();
  });

  it("contains surface render errors inside SurfaceErrorBoundary and recovers on reset", () => {
    const consoleErrorSpy = vi
      .spyOn(console, "error")
      .mockImplementation(() => {});
    let shouldThrow = true;

    function BombSurface() {
      if (shouldThrow) {
        throw new Error("WebGL context lost");
      }
      return <div>Surface Recovered</div>;
    }

    const onReset = vi.fn(() => {
      shouldThrow = false;
    });

    render(
      <SurfaceErrorBoundary resetKey="graph" onReset={onReset}>
        <BombSurface />
      </SurfaceErrorBoundary>,
    );

    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent(/Surface Render Error/i);
    expect(alert).toHaveTextContent(/WebGL context lost/i);

    fireEvent.click(within(alert).getByRole("button", { name: /Recover Surface/i }));
    expect(onReset).toHaveBeenCalledTimes(1);
    expect(screen.getByText("Surface Recovered")).toBeInTheDocument();

    consoleErrorSpy.mockRestore();
  });

});
