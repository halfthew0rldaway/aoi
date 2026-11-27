import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TooltipProvider } from "@/components/ui/tooltip";
import { ApiAuthError, nexusApi } from "@/lib/api";
import { CampusCommutePanel } from "@/components/situation/CampusCommutePanel";
import { NodeInspectorDrawer } from "@/components/situation/NodeInspectorDrawer";
import { PocketDockPanel } from "@/components/situation/PocketDockPanel";
import { SituationView } from "@/components/situation/SituationView";
import { TelemetryStrip } from "@/components/situation/TelemetryStrip";
import type {
  NodeInfo,
  PocketDockTask,
  PulseData,
  SentinelReport,
} from "@/types/nexus";

const SAMPLE_PULSE_NULL_CACHES: PulseData = {
  mood: {
    updated_at: "2026-11-27T04:00:00Z",
    mood_key: "focused",
    mood_name: "Focused Sentinel",
    vibe: "steady telemetry",
    loyalty_core: "prime",
    intelligence_index: "94",
  },
  protocol: {
    mode: "workshop",
    title: "Workshop Deep Focus",
  },
  profile: {
    user: {
      name: "Bleu",
      metrics: { focus_hours: 6.5 },
      career: {
        schedule: "Pekayon ↔ Cikarang 06:30–17:30",
        workplace: "Cikarang",
      },
      automation_triggers: ["kulon_sync", "undira_reminder"],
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

const SAMPLE_NODES: NodeInfo[] = [
  {
    name: "vps",
    ip: "100.111.24.88",
    role: "gateway",
    os: "linux",
    online: true,
    latency_ms: 14,
    last_seen: "2026-11-27T04:00:00Z",
    actions: ["doctor_heal"],
  },
  {
    name: "fedora",
    ip: "100.88.133.115",
    role: "workstation",
    os: "linux",
    online: true,
    latency_ms: 2,
    last_seen: "2026-11-27T04:00:00Z",
    actions: ["kulon_sync"],
  },
  {
    name: "DESKTOP-8M96RAT",
    ip: "100.109.154.23",
    role: "desktop",
    os: "windows",
    online: true,
    latency_ms: 21,
    last_seen: "2026-11-27T04:00:00Z",
    actions: ["pc_stats", "pc_launch", "pc_kill", "pc_lock", "pc_sleep"],
  },
  {
    name: "infinix-hot-60-pro",
    ip: "mobile",
    role: "mobile",
    os: "android",
    online: false,
    latency_ms: null,
    last_seen: "2026-11-26T22:10:00Z",
    actions: [],
  },
];

const SAMPLE_SENTINEL: SentinelReport = {
  ssh_failed_count: 3,
  listening_ports: [18789, 18880, 18890],
  alerts: ["2 failed SSH probes blocked"],
  source: "live",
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
  {
    id: "task-2",
    title: "Sync UNDIRA assignment list",
    notes: null,
    statusName: "DONE",
    priorityWeight: 1,
    dueAt: null,
    serializedTags: '["campus"]',
    sourcePocketItemId: null,
    createdAt: 1700000000000,
    updatedAt: 1700000050000,
    completedAt: 1700000050000,
  },
];

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("TelemetryStrip", () => {
  it("renders all 4 KPI telemetry visuals alongside stripped mood title, node online count, alerts, and protocol mode", () => {
    render(
      <TooltipProvider>
        <TelemetryStrip
          pulse={{
            ...SAMPLE_PULSE_NULL_CACHES,
            mood: {
              ...SAMPLE_PULSE_NULL_CACHES.mood!,
              mood_name: "⚡ Focused Sentinel (Executive Engineer)",
              intelligence_index: "Lv.206 (20 Procedural Skills, 3 FTS5 Learned Rules)",
            },
          }}
          nodes={SAMPLE_NODES}
          sentinel={SAMPLE_SENTINEL}
        />
      </TooltipProvider>,
    );

    expect(screen.getAllByRole("img")).toHaveLength(4);
    expect(screen.getByText("Focused Sentinel")).toBeInTheDocument();
    expect(screen.queryByText(/⚡/)).not.toBeInTheDocument();
    expect(screen.getByText("Lv.206")).toBeInTheDocument();
    expect(screen.getByText(/3 \/ 4/)).toBeInTheDocument();
    expect(screen.getByText(/1 alert/i)).toBeInTheDocument();
    expect(screen.getByText(/Awaiting VPS sync/i)).toBeInTheDocument();
    expect(screen.getAllByText(/Workshop/i).length).toBeGreaterThan(0);
  });
});

describe("CampusCommutePanel", () => {
  it("renders cleanly with designed empty states when campus, gaming, and github are null", () => {
    render(<CampusCommutePanel pulse={SAMPLE_PULSE_NULL_CACHES} />);

    expect(
      screen.getByText(/Campus schedule not synced/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/Pekayon ↔ Cikarang 06:30–17:30/i)).toBeInTheDocument();
    expect(screen.getByText(/^Cikarang$/i)).toBeInTheDocument();
    expect(screen.getByText(/Tailscale ACL verified/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /Deals/i }));
    expect(screen.getByText(/No gaming deals cached/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /GitHub/i }));
    expect(screen.getByText(/No GitHub trending repos cached/i)).toBeInTheDocument();
  });

  it("renders cached campus, gaming, and github items when populated", () => {
    const populatedPulse: PulseData = {
      ...SAMPLE_PULSE_NULL_CACHES,
      campus: {
        schedule: [{ course: "Distributed Systems", time: "18:30", room: "R-302" }],
        tasks: [{ title: "Lab Report 4", due: "2026-11-28" }],
      },
      gaming: {
        deals: [{ title: "Dota Plus Bundle", price_idr: "Rp 62.000", discount: "-30%" }],
      },
      github: {
        repos: [{ name: "openclaw/friday", stars: "1.4k", summary: "Personal AI stack" }],
      },
    };

    render(<CampusCommutePanel pulse={populatedPulse} />);

    expect(screen.getByText(/Distributed Systems/i)).toBeInTheDocument();
    expect(screen.getByText(/Lab Report 4/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /Deals/i }));
    expect(screen.getByText(/Dota Plus Bundle/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /GitHub/i }));
    expect(screen.getByText(/openclaw\/friday/i)).toBeInTheDocument();
  });

  it("parses nested real profile.json objects (workplace, schedule, automation_triggers) cleanly without fallback slop", () => {
    const nestedPulse: PulseData = {
      ...SAMPLE_PULSE_NULL_CACHES,
      profile: {
        user: {
          name: "Bleu",
          metrics: {
            height_cm: 166,
            weight_kg: 98,
            target: "weight_loss_and_health",
          },
          career: {
            workplace: { city: "Bekasi", province: "Jawa Barat" },
            schedule: {
              work_hours: { start: "09:00", end: "18:00" },
              departure_window: { typical: "07:30", latest: "08:00" },
            },
          },
          automation_triggers: {
            traffic_notification: {
              enabled: true,
              time: "18:00",
              route: "Pekayon Jaya, Bekasi -> Cikarang Utara",
            },
            night_eating_reminder: { enabled: true },
          },
        },
      },
    };

    render(<CampusCommutePanel pulse={nestedPulse} />);

    expect(
      screen.getByText(/Pekayon Jaya, Bekasi ↔ Cikarang Utara/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/09:00–18:00/i)).toBeInTheDocument();
    expect(screen.getByText(/Bekasi, Jawa Barat/i)).toBeInTheDocument();
    expect(screen.getByText(/Weight Loss & Health/i)).toBeInTheDocument();
    expect(screen.getByText(/Traffic Notification · 18:00/i)).toBeInTheDocument();
  });
});

describe("NodeInspectorDrawer", () => {
  it("renders DESKTOP-8M96RAT allowlisted actions and vps doctor_heal action", async () => {
    const desktopNode = SAMPLE_NODES.find((n) => n.name === "DESKTOP-8M96RAT")!;
    const vpsNode = SAMPLE_NODES.find((n) => n.name === "vps")!;
    const onActionResult = vi.fn();
    const onAuthRequired = vi.fn();
    const runActionSpy = vi
      .spyOn(nexusApi, "runNodeAction")
      .mockResolvedValue({
        ok: true,
        node: "vps",
        action: "doctor_heal",
        output: {
          checks: [
            { name: "gateway_ws", status: "PASS", detail: "18789 reachable" },
            { name: "sqlite_fts5", status: "PASS", detail: "integrity ok" },
          ],
        },
      });

    const { rerender } = render(
      <NodeInspectorDrawer
        node={desktopNode}
        sentinel={SAMPLE_SENTINEL}
        onClose={vi.fn()}
        onActionResult={onActionResult}
        onAuthRequired={onAuthRequired}
      />,
    );

    expect(screen.getByRole("button", { name: /Inspect Processes/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^steam$/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^discord$/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^spotify$/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^code$/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Lock PC/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Sleep PC/i })).toBeInTheDocument();
    expect(screen.getByLabelText(/Allowlisted process to terminate/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Lock PC/i }));
    await waitFor(() => {
      expect(runActionSpy).toHaveBeenCalledWith("DESKTOP-8M96RAT", "pc_lock");
    });

    rerender(
      <NodeInspectorDrawer
        node={vpsNode}
        sentinel={SAMPLE_SENTINEL}
        onClose={vi.fn()}
        onActionResult={onActionResult}
        onAuthRequired={onAuthRequired}
      />,
    );

    expect(screen.getByText(/18789, 18880, 18890/)).toBeInTheDocument();
    expect(screen.getByText(/3 failed/i)).toBeInTheDocument();

    const doctorBtn = screen.getByRole("button", {
      name: /Run friday-doctor --heal/i,
    });
    fireEvent.click(doctorBtn);

    await waitFor(() => {
      expect(runActionSpy).toHaveBeenCalledWith("vps", "doctor_heal");
      expect(onActionResult).toHaveBeenCalled();
    });
    expect(screen.getByText(/gateway_ws/i)).toBeInTheDocument();
    expect(screen.getByText(/sqlite_fts5/i)).toBeInTheDocument();
  });

  it("calls onAuthRequired when a node action throws ApiAuthError", async () => {
    const fedoraNode = SAMPLE_NODES.find((n) => n.name === "fedora")!;
    const onAuthRequired = vi.fn();
    vi.spyOn(nexusApi, "runNodeAction").mockRejectedValueOnce(new ApiAuthError());

    render(
      <NodeInspectorDrawer
        node={fedoraNode}
        sentinel={SAMPLE_SENTINEL}
        onClose={vi.fn()}
        onActionResult={vi.fn()}
        onAuthRequired={onAuthRequired}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: /Sync UNDIRA Kulon/i }));
    await waitFor(() => {
      expect(onAuthRequired).toHaveBeenCalledTimes(1);
    });
  });

  it("ignores stale runNodeAction results and errors when switching nodes or closing while in flight", async () => {
    const fedoraNode = SAMPLE_NODES.find((n) => n.name === "fedora")!;
    const vpsNode = SAMPLE_NODES.find((n) => n.name === "vps")!;
    const onActionResult = vi.fn();
    const onAuthRequired = vi.fn();

    let rejectFirst!: (err: Error) => void;
    let resolveSecond!: (val: { ok: boolean; node: string; action: string; output: unknown }) => void;

    vi.spyOn(nexusApi, "runNodeAction")
      .mockImplementationOnce(
        () =>
          new Promise((_, reject) => {
            rejectFirst = reject;
          }),
      )
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveSecond = resolve;
          }),
      );

    const { rerender } = render(
      <NodeInspectorDrawer
        node={fedoraNode}
        sentinel={SAMPLE_SENTINEL}
        onClose={vi.fn()}
        onActionResult={onActionResult}
        onAuthRequired={onAuthRequired}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: /Sync UNDIRA Kulon/i }));

    // Switch to vps before fedora action finishes
    rerender(
      <NodeInspectorDrawer
        node={vpsNode}
        sentinel={SAMPLE_SENTINEL}
        onClose={vi.fn()}
        onActionResult={onActionResult}
        onAuthRequired={onAuthRequired}
      />,
    );

    // Reject the stale fedora request with an auth error + generic error
    rejectFirst(new ApiAuthError());
    await waitFor(() => {
      expect(onAuthRequired).not.toHaveBeenCalled();
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });

    // Start vps action then close drawer (node=null) before it resolves
    fireEvent.click(
      screen.getByRole("button", { name: /Run friday-doctor --heal/i }),
    );
    rerender(
      <NodeInspectorDrawer
        node={null}
        sentinel={SAMPLE_SENTINEL}
        onClose={vi.fn()}
        onActionResult={onActionResult}
        onAuthRequired={onAuthRequired}
      />,
    );

    resolveSecond({
      ok: true,
      node: "vps",
      action: "doctor_heal",
      output: { checks: [] },
    });
    await waitFor(() => {
      expect(onActionResult).not.toHaveBeenCalled();
    });
  });
});

describe("PocketDockPanel", () => {
  it("toggles a task (TODO -> DONE) and quick-adds a new task via nexusApi.pushPocketDockTasks", async () => {
    const pushSpy = vi
      .spyOn(nexusApi, "pushPocketDockTasks")
      .mockResolvedValue({
        ok: true,
        reachable: true,
        applied: 1,
        tasks: SAMPLE_TASKS,
      });

    const onTasksUpdated = vi.fn();
    const onAuthRequired = vi.fn();

    render(
      <PocketDockPanel
        tasks={SAMPLE_TASKS}
        onTasksUpdated={onTasksUpdated}
        onAuthRequired={onAuthRequired}
      />,
    );

    const toggleBtn = screen.getByRole("button", {
      name: /Mark Verify friday-doctor cron output as DONE/i,
    });
    fireEvent.click(toggleBtn);

    await waitFor(() => {
      expect(pushSpy).toHaveBeenCalledTimes(1);
    });
    const [toggledArg] = pushSpy.mock.calls[0];
    expect(toggledArg).toHaveLength(1);
    expect(toggledArg[0].id).toBe("task-1");
    expect(toggledArg[0].statusName).toBe("DONE");
    expect(typeof toggledArg[0].updatedAt).toBe("number");
    expect(typeof toggledArg[0].completedAt).toBe("number");

    const input = screen.getByPlaceholderText(/Quick add PocketDock task/i);
    fireEvent.change(input, { target: { value: "Review council verdict" } });
    fireEvent.submit(input.closest("form")!);

    await waitFor(() => {
      expect(pushSpy).toHaveBeenCalledTimes(2);
    });
    const [addedArg] = pushSpy.mock.calls[1];
    expect(addedArg).toHaveLength(1);
    expect(addedArg[0].title).toBe("Review council verdict");
    expect(addedArg[0].statusName).toBe("TODO");
    expect(addedArg[0].priorityWeight).toBe(2);
    expect(addedArg[0].serializedTags).toBe('["nexus"]');
    expect(typeof addedArg[0].id).toBe("string");
    expect(addedArg[0].id.length).toBeGreaterThan(0);
    expect(onTasksUpdated).toHaveBeenCalled();
  });
});

describe("SituationView", () => {
  it("renders telemetry, panels, and opens NodeInspectorDrawer when selectedNodeName is provided", () => {
    render(
      <TooltipProvider>
        <SituationView
          pulse={SAMPLE_PULSE_NULL_CACHES}
          nodes={SAMPLE_NODES}
          sentinel={SAMPLE_SENTINEL}
          tasks={SAMPLE_TASKS}
          selectedNodeName="vps"
          onSelectNode={vi.fn()}
          onCloseNode={vi.fn()}
          onRefreshAll={vi.fn()}
          onAuthRequired={vi.fn()}
        />
      </TooltipProvider>,
    );

    expect(screen.getAllByRole("img")).toHaveLength(4);
    expect(screen.getByText(/100\.111\.24\.88/)).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Run friday-doctor --heal/i }),
    ).toBeInTheDocument();
  });
});
