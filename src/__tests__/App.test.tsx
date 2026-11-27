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
  HealthStatus,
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
        base_url: "https://clariohub.id/v1",
        models: ["gemini-3.5-flash"],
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

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.localStorage.clear();
});

describe("App", () => {
  it("renders SituationView by default from mocked APIs, switches to NeuralLabView and CouncilView, and opens CommandPalette on Ctrl+K", async () => {
    mockInitialApis();
    const streamSimSpy = vi
      .spyOn(nexusApi, "streamSim")
      .mockImplementation(async (scenario, onEvent) => {
        onEvent({
          type: "telemetry",
          data: { scenario, matched_count: 1, model: "local-bfs-preview" },
        });
        onEvent({
          type: "response",
          data: {
            scenario,
            model: "local-bfs-preview",
            friday_response: "Cascade trace ready for disk full.",
            preview: true,
          },
        });
      });

    render(<App />);

    // Default surface: Friday Main Room, then switch to Situation HUD
    expect(
      await screen.findByRole("heading", { name: /Friday is listening, Bleu/i }),
    ).toBeInTheDocument();
    expect(screen.getByText(/Live VPS/i)).toBeInTheDocument();

    const rail = screen.getByRole("complementary", {
      name: "Primary navigation",
    });
    fireEvent.click(within(rail).getByRole("button", { name: /Situation/i }));
    expect(
      await screen.findByRole("heading", { name: "Situation HUD" }),
    ).toBeInTheDocument();
    expect(screen.getAllByText("Focused Sentinel").length).toBeGreaterThan(0);
    expect(
      screen.getByText("Verify friday-doctor cron output"),
    ).toBeInTheDocument();

    // Switch to Neural Graph via LeftRail
    fireEvent.click(within(rail).getByRole("button", { name: /Neural Graph/i }));

    expect(
      await screen.findByRole("heading", { name: "Neural Memory Constellation" }),
    ).toBeInTheDocument();
    expect(
      screen.getByTestId("constellation-svg-fallback"),
    ).toBeInTheDocument();

    // Switch to Council via LeftRail
    fireEvent.click(within(rail).getByRole("button", { name: /Council/i }));
    expect(
      await screen.findByRole("heading", { name: "Council War Room" }),
    ).toBeInTheDocument();

    // Open CommandPalette with Ctrl+K and run a simulation scenario -> switches to sim surface
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    const paletteDialog = screen.getByRole("dialog", {
      name: "Command palette",
    });
    expect(paletteDialog).toBeInTheDocument();

    const searchInput = within(paletteDialog).getByRole("textbox");
    fireEvent.change(searchInput, { target: { value: "vps disk hits 100%" } });
    fireEvent.click(
      within(paletteDialog).getByRole("button", {
        name: /Run Sim: "vps disk hits 100%"/i,
      }),
    );

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "Neural Memory Constellation" }),
      ).toBeInTheDocument();
      expect(streamSimSpy).toHaveBeenCalledWith(
        "vps disk hits 100%",
        expect.any(Function),
      );
      expect(
        screen.getByText(/Cascade trace ready for disk full\./i),
      ).toBeInTheDocument();
    });

    // Navigating away from "sim" and back to "sim" does not re-run the old query
    fireEvent.click(within(rail).getByRole("button", { name: /Situation/i }));
    expect(
      await screen.findByRole("heading", { name: "Situation HUD" }),
    ).toBeInTheDocument();

    fireEvent.click(within(rail).getByRole("button", { name: /What-If Sim/i }));
    expect(
      await screen.findByRole("heading", { name: "Neural Memory Constellation" }),
    ).toBeInTheDocument();
    expect(streamSimSpy).toHaveBeenCalledTimes(1);

    // Re-triggering the same scenario from CommandPalette runs it again
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    const paletteAgain = screen.getByRole("dialog", {
      name: "Command palette",
    });
    fireEvent.change(within(paletteAgain).getByRole("textbox"), {
      target: { value: "vps disk hits 100%" },
    });
    fireEvent.click(
      within(paletteAgain).getByRole("button", {
        name: /Run Sim: "vps disk hits 100%"/i,
      }),
    );

    await waitFor(() => {
      expect(streamSimSpy).toHaveBeenCalledTimes(2);
    });
  });

  it("recovers from HTTP 401 ApiAuthError by opening TokenPromptModal, saving token via setAuthToken, and retrying", async () => {
    mockInitialApis();
    const setTokenSpy = vi.spyOn(apiModule, "setAuthToken");
    const setProtocolSpy = vi
      .spyOn(nexusApi, "setProtocol")
      .mockRejectedValueOnce(new ApiAuthError())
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

    expect(screen.getByTestId("nexus-loading-skeleton")).toBeInTheDocument();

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
    await screen.findByRole("heading", { name: /Friday is listening, Bleu/i });

    const rail = screen.getByRole("complementary", {
      name: "Primary navigation",
    });
    fireEvent.click(within(rail).getByRole("button", { name: /Council/i }));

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
