import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TooltipProvider } from "@/components/ui/tooltip";
import { ApiAuthError, nexusApi } from "@/lib/api";
import { CampusCommutePanel } from "@/components/situation/CampusCommutePanel";
import { IntelOperationsPanel } from "@/components/situation/IntelOperationsPanel";
import { NodeInspectorDrawer } from "@/components/situation/NodeInspectorDrawer";
import { PocketDockPanel } from "@/components/situation/PocketDockPanel";
import { SituationView } from "@/components/situation/SituationView";
import { TelemetryStrip } from "@/components/situation/TelemetryStrip";
import type {
  IntelStatusResponse,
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

  it("paginates when more than 6 tasks exist", () => {
    const eightTasks: PocketDockTask[] = Array.from({ length: 8 }, (_, idx) => ({
      id: `task-p-${idx}`,
      title: `Priority task #${idx + 1}`,
      notes: null,
      statusName: "TODO",
      priorityWeight: 2,
      dueAt: null,
      serializedTags: '["nexus"]',
      sourcePocketItemId: null,
      createdAt: 1732679900000 - idx * 1000,
      updatedAt: 1732679900000 - idx * 1000,
      completedAt: null,
    }));

    render(
      <PocketDockPanel tasks={eightTasks} onAuthRequired={vi.fn()} />,
    );

    expect(screen.getByText(/Showing 1–6 of 8 tasks/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Next tasks page/i }));
    expect(screen.getByText(/Showing 7–8 of 8 tasks/i)).toBeInTheDocument();
  });

  it("renders PocketDock contract v2 newline-joined serializedTags cleanly", () => {
    render(
      <PocketDockPanel
        tasks={[
          {
            id: "t-v2-tags",
            title: "Distributed Systems Lab",
            notes: null,
            statusName: "TODO",
            priorityWeight: 3,
            dueAt: null,
            serializedTags: "campus\ndistributed_systems",
            sourcePocketItemId: "pkt-1",
            createdAt: 1700000000000,
            updatedAt: 1700000100000,
            completedAt: null,
          },
        ]}
        onAuthRequired={vi.fn()}
      />,
    );

    expect(screen.getByText("Campus")).toBeInTheDocument();
    expect(screen.getByText("Distributed Systems")).toBeInTheDocument();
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

    expect(screen.getByRole("table", { name: /Tailnet fleet nodes/i })).toBeInTheDocument();
    expect(screen.getAllByText(/100\.111\.24\.88/).length).toBeGreaterThanOrEqual(1);
    expect(
      screen.getByRole("button", { name: /Run friday-doctor --heal/i }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("img", { name: /Hermes neural store distribution chart/i }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Auto-Heal/i }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Autonomous Intel Engine/i),
    ).toBeInTheDocument();
  });

  it("supports interactive weight planner controls and PocketDock priority/filter selection", async () => {
    const pushSpy = vi
      .spyOn(nexusApi, "pushPocketDockTasks")
      .mockResolvedValue({
        ok: true,
        reachable: true,
        applied: 1,
        tasks: SAMPLE_TASKS,
      });

    const healthPulse: PulseData = {
      ...SAMPLE_PULSE_NULL_CACHES,
      profile: {
        user: {
          name: "Bleu",
          age: 22,
          metrics: {
            height_cm: 166,
            weight_kg: 98,
            target: "weight_loss_and_health",
          },
          career: { schedule: "09:00-18:00", workplace: "Bekasi" },
        },
      },
      gaming: {
        deals: [
          {
            title: "Detroit: Become Human",
            platform: "Steam IDR",
            discount_pct: 90,
            final_idr: "Rp 39.900",
            url: "https://store.steampowered.com/app/1222140",
          },
        ],
      },
      github: {
        repos: [
          {
            repo: "obra/superpowers",
            language: "Shell",
            stars_gained: "854 stars today",
            stars_today_num: 854,
            description: "Agent skills framework",
            quick_try: "git clone https://github.com/obra/superpowers.git",
            url: "https://github.com/obra/superpowers",
          },
        ],
      },
    };

    render(
      <TooltipProvider>
        <SituationView
          pulse={healthPulse}
          nodes={SAMPLE_NODES}
          sentinel={SAMPLE_SENTINEL}
          tasks={SAMPLE_TASKS}
          selectedNodeName={null}
          onSelectNode={vi.fn()}
          onCloseNode={vi.fn()}
          onRefreshAll={vi.fn()}
          onAuthRequired={vi.fn()}
        />
      </TooltipProvider>,
    );

    fireEvent.click(screen.getByRole("tab", { name: /Ops, Mesh & Campus/i }));

    expect(
      screen.getByRole("img", { name: /Projected weight curve to 69kg/i }),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "65kg" }));
    fireEvent.click(screen.getByRole("button", { name: "-750" }));
    expect(
      screen.getByRole("img", { name: /Projected weight curve to 65kg/i }),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /Deals/i }));
    const dealLink = screen.getByRole("link", { name: /Detroit: Become Human/i });
    expect(dealLink).toHaveAttribute(
      "href",
      "https://store.steampowered.com/app/1222140",
    );

    fireEvent.click(screen.getByRole("tab", { name: /GitHub/i }));
    expect(screen.getByRole("link", { name: /obra\/superpowers/i })).toHaveAttribute(
      "href",
      "https://github.com/obra/superpowers",
    );
    expect(
      screen.getByText(/git clone https:\/\/github\.com\/obra\/superpowers\.git/),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /Telemetry & Pulse/i }));

    fireEvent.click(screen.getByRole("button", { name: "P3" }));
    const input = screen.getByPlaceholderText(/Quick add PocketDock task/i);
    fireEvent.change(input, { target: { value: "Urgent P3 check" } });
    fireEvent.submit(input.closest("form")!);

    await waitFor(() => {
      expect(pushSpy).toHaveBeenCalledTimes(1);
    });
    expect(pushSpy.mock.calls[0][0][0].priorityWeight).toBe(3);

    fireEvent.click(screen.getByRole("button", { name: "done" }));
    expect(screen.getByText(/Sync UNDIRA assignment list/i)).toBeInTheDocument();
    expect(
      screen.queryByText(/Verify friday-doctor cron output/i),
    ).not.toBeInTheDocument();
  });
});

const SAMPLE_INTEL_STATUS: IntelStatusResponse = {
  ok: true,
  guard: {
    level: "nominal",
    allow_crawl: true,
    allow_llm_heavy: true,
    reasons: [],
    disk_free_gb: 8.4,
    disk_pct: 72,
    mem_available_mb: 3400,
    swap_pct: 25,
    checked_at: "2026-11-27 09:00:00 WIB",
  },
  progress: {
    state: "idle",
    stage: "Merge-first canonical nodes ready",
    active_cli: null,
    active_feed: null,
    percent: 0,
    scanned: 14,
    merged: 4,
    created: 2,
    rejected: 1,
    started_at: "2026-11-27 09:00:00 WIB",
    finished_at: "2026-11-27 09:00:18 WIB",
    last_error: null,
    auto_scheduler: false,
  },
  db_size_kb: 128,
  category_stats: [
    {
      category: "silicon",
      verified: 1,
      candidate: 0,
      contested: 0,
      total: 1,
    },
  ],
  nodes: [
    {
      id: 42,
      topic_key: "silicon:nvidia-rtx-5060-vram",
      category: "silicon",
      title: "NVIDIA RTX 5060 GDDR7 Memory Spec & Linux Driver Watch",
      summary: "Multiple board partners confirmed 128-bit GDDR7 spec ahead of Linux 570 driver branch.",
      key_facts: [
        { date: "2026-11-27", fact: "128-bit GDDR7 memory bus confirmed across AIC partners" },
      ],
      metrics: { vram_gb: 8 },
      sources: [
        {
          title: "Tom's Hardware Silicon Brief",
          url: "https://www.tomshardware.com/gpu/rtx-5060",
          domain: "tomshardware.com",
          published_at: "2026-11-27",
          crawled_at: "2026-11-27 09:00:05 WIB",
          trust_score: 0.85,
        },
      ],
      related_entities: ["NVIDIA", "RTX 2060", "GDDR7"],
      personal_relevance: "Relevant to Bleu's RTX 2060 desktop GPU setup",
      status: "candidate",
      confidence: 0.82,
      corroboration_count: 1,
      affinity_score: 0.25,
      batch_id: "batch-20261127-1",
      first_seen: "2026-11-27 08:00:00 WIB",
      last_updated: "2026-11-27 09:00:05 WIB",
      ttl_expires_at: "2026-12-18 09:00:05 WIB",
      created_ts: 1732670000,
      updated_ts: 1732670400,
    },
  ],
  feeds: [
    {
      feed_id: "tomshardware_rss",
      category: "silicon",
      label: "Tom's Hardware Silicon",
      url: "https://www.tomshardware.com/feeds/all",
      trust_score: 0.85,
      consecutive_failures: 0,
      cooldown_until: 0,
      last_status: "ok",
      last_error: null,
      last_ok_at: "2026-11-27 09:00:05 WIB",
      items_total: 12,
    },
  ],
  batches: [
    {
      batch_id: "batch-20261127-1",
      started_at: "2026-11-27 09:00:00 WIB",
      finished_at: "2026-11-27 09:00:18 WIB",
      categories_json: '["silicon"]',
      scanned_count: 14,
      merged_count: 4,
      created_count: 2,
      rejected_count: 1,
      status: "completed",
      snapshot_path: "/tmp/snap.db",
      note: "Autonomous cycle completed",
    },
  ],
  watchlists: [
    {
      id: "watch-ssd-ram",
      label: "DDR5 / NVMe SSD Price Drop or Spike",
      kind: "topic",
      pattern: "ddr5|nvme",
      threshold: null,
      enabled: 1,
      last_triggered: null,
      trigger_count: 0,
      last_hit_summary: null,
    },
  ],
  clis: [
    {
      name: "friday-doctor",
      installed: true,
      last_run_at: "2026-11-27 09:00:18 WIB",
      duration_ms: 420,
      exit_code: 0,
      status: "ok",
      summary: "System health diagnostics and self-healing verifier",
    },
  ],
  episodes: [],
  affinity: [
    {
      category: "silicon",
      score: 0.35,
      opens: 2,
      verifies: 1,
      dismisses: 0,
    },
  ],
};

describe("IntelOperationsPanel", () => {
  it("renders canonical nodes, expands sources/facts, triggers CLI runner, adds watchlists, and rolls back batches", () => {
    const onTriggerCrawl = vi.fn();
    const onUpdateNodeStatus = vi.fn();
    const onRollbackBatch = vi.fn();
    const onMaintainDb = vi.fn();
    const onToggleScheduler = vi.fn();
    const onCreateWatchlist = vi.fn();
    const onToggleWatchlist = vi.fn();
    const onRunCli = vi.fn();

    render(
      <IntelOperationsPanel
        intel={SAMPLE_INTEL_STATUS}
        crawling={false}
        onTriggerCrawl={onTriggerCrawl}
        onUpdateNodeStatus={onUpdateNodeStatus}
        onRollbackBatch={onRollbackBatch}
      onMaintainDb={onMaintainDb}
        onToggleScheduler={onToggleScheduler}
        onCreateWatchlist={onCreateWatchlist}
        onToggleWatchlist={onToggleWatchlist}
        onRunCli={onRunCli}
        runningCli={null}
        cliOutput={{ cli: "friday-doctor", output: '{"ok":true}', ok: true }}
      />,
    );

    expect(
      screen.getByText(/Autonomous Intel & Self-Learning Engine/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/NVIDIA RTX 5060 GDDR7 Memory Spec/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Personal Impact: Relevant to Bleu's RTX 2060/i),
    ).toBeInTheDocument();

    // Expand node to view Key Facts Timeline + Sources
    fireEvent.click(
      screen.getByRole("button", { name: /NVIDIA RTX 5060 GDDR7 Memory Spec/i }),
    );
    expect(
      screen.getByText(/128-bit GDDR7 memory bus confirmed/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/tomshardware\.com/i)).toBeInTheDocument();

    // Verify button callback
    fireEvent.click(screen.getByRole("button", { name: /Verify/i }));
    expect(onUpdateNodeStatus).toHaveBeenCalledWith(42, "verified");

    // Top control buttons
    fireEvent.click(screen.getByRole("button", { name: /Crawl Now/i }));
    expect(onTriggerCrawl).toHaveBeenCalledTimes(1);

    // Switch to CLIs & Feed Breakers tab
    fireEvent.click(
      screen.getByRole("tab", { name: /CLIs & Feed Breakers/i }),
    );
    expect(screen.getByText("friday-doctor")).toBeInTheDocument();
    expect(screen.getByText(/Tom's Hardware Silicon/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^Run$/i }));
    expect(onRunCli).toHaveBeenCalledWith("friday-doctor");

    // Switch to Watchlists & Guardrails tab
    fireEvent.click(
      screen.getByRole("tab", { name: /Watchlists & Guardrails/i }),
    );
    const labelInput = screen.getByPlaceholderText(/Watch label/i);
    const patternInput = screen.getByPlaceholderText(/Regex \/ keywords/i);
    fireEvent.change(labelInput, { target: { value: "RX 8800 Linux" } });
    fireEvent.change(patternInput, { target: { value: "rx 8800|rdna4" } });
    fireEvent.submit(labelInput.closest("form")!);
    expect(onCreateWatchlist).toHaveBeenCalledWith({
      label: "RX 8800 Linux",
      kind: "topic",
      pattern: "rx 8800|rdna4",
    });

    fireEvent.click(screen.getByRole("button", { name: /Undo/i }));
    expect(onRollbackBatch).toHaveBeenCalledWith("batch-20261127-1");
  });

  it("shows authoritative inventory and exposes protection and retention dry-run controls", async () => {
    const onMaintainDb = vi.fn().mockResolvedValue({
      ok: true,
      dry_run: true,
      integrity: "ok",
      archived_stale: 0,
      retention_candidates: {
        count: 1,
        items: [{
          id: 42,
          title: "Expired temporary silicon item",
          category: "silicon",
          status: "candidate",
          lifecycle_class: "temporary_intel",
          ttl_expires_at: "2026-11-01",
          is_pinned: false,
          is_protected: false,
          category_protected: false,
          archive_recommended: true,
          requires_review: true,
          permanent_deletion_eligible: false,
          reason: "Temporary intelligence has expired; archive is a reversible review option.",
        }],
        limit: 100,
        has_more: false,
        checked_at: "2026-11-29T00:00:00Z",
        dry_run: true,
      },
      db_size_kb: 128,
      snapshot: null,
      checked_at: "2026-11-29T00:00:00Z",
    });
    const onUpdateNodeStatus = vi.fn();
    const onUpdateNodePin = vi.fn();
    const onUpdateNodeProtection = vi.fn();
    const onUpdateCategoryProtection = vi.fn();
    const onUpdateCategoryLifecycle = vi.fn();
    const inventoryStatus: IntelStatusResponse = {
      ...SAMPLE_INTEL_STATUS,
      knowledge_statistics: {
        checked_at: "2026-11-29 07:00 WIB",
        feeds: {
          configured_count: 32,
          active_count: null,
          active_count_reason: "Feed config has no enabled field",
          last_ok_count: 31,
          last_ready_count: 0,
          last_cooldown_count: 1,
          last_status_counts: { ok: 31, cooldown: 1 },
        },
        articles: {
          total_url_records: 606,
          unique_url_records: 606,
          duplicate_url_records: 0,
          payload_available: 7,
          hashable_payloads: 7,
          exact_duplicate_content_surplus_records: 0,
          processing_status: { legacy_unknown: 599, processed: 7 },
          pending: 0,
          processing: 0,
          processed: 7,
          failed: 0,
          rejected: 0,
          legacy_unknown: 599,
          linked_records: 7,
          queue_remaining: 0,
          item_level_coverage_available: false,
        },
        canonical: {
          total: 370,
          active: 370,
          stale: 0,
          archived: 0,
          quarantined: 0,
          pinned: 0,
          protected: 0,
          by_status: { candidate: 314, verified: 56 },
          by_category: {},
          stored_source_references: 424,
          key_fact_entries: 689,
          related_entity_mentions: 0,
          relationship_count: null,
          deleted_record_count: null,
          deletion_tracking_available: false,
        },
        fts_index: { indexed_nodes: 370, pending_nodes: 0, coverage_percent: 100 },
        vector_index: {
          sync_ledger_known: false,
          sync_ledger_document_count: null,
          sync_ledger_by_kind: {},
          qdrant_reachable: null,
          qdrant_points_count: null,
          coverage_percent: null,
          reason: "Vector index coverage has not been measured",
        },
        usage: { observed_event_count: 0, event_meaning: "retrieval observations only" },
        retention: {
          expired_review_candidate_count: 0,
          automatic_archive_enabled: false,
          permanent_deletion_eligible_count: 0,
          protected_categories: [],
        },
        historical_batch_counters: {
          batch_count: 49,
          scanned: 618,
          created: 359,
          merged: 72,
          rejected: 15,
          reconcilable_to_article_rows: false,
        },
        storage: {
          database_bytes: 1_523_712,
          wal_bytes: 0,
          shm_bytes: 0,
          snapshot_bytes: 0,
        },
      },
      retention_policies: [
        { category: "silicon", protected: false, lifecycle_class: "durable_technical", updated_at: null },
      ],
    };

    render(
      <IntelOperationsPanel
        intel={inventoryStatus}
        crawling={false}
        onTriggerCrawl={vi.fn()}
        onUpdateNodeStatus={onUpdateNodeStatus}
        onRollbackBatch={vi.fn()}
        onMaintainDb={onMaintainDb}
        onToggleScheduler={vi.fn()}
        onCreateWatchlist={vi.fn()}
        onToggleWatchlist={vi.fn()}
        onRunCli={vi.fn()}
        runningCli={null}
        cliOutput={null}
        onUpdateNodePin={onUpdateNodePin}
        onUpdateNodeProtection={onUpdateNodeProtection}
        onUpdateCategoryProtection={onUpdateCategoryProtection}
        onUpdateCategoryLifecycle={onUpdateCategoryLifecycle}
      />,
    );

    expect(screen.getByText("Raw URL records").parentElement).toHaveTextContent("606");
    expect(screen.getByText(/370 active · 0 archived/i)).toBeInTheDocument();
    expect(screen.getByText(/Vector index coverage has not been measured/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Pin" }));
    fireEvent.click(screen.getByRole("button", { name: "Protect" }));
    expect(onUpdateNodePin).toHaveBeenCalledWith(42, true);
    expect(onUpdateNodeProtection).toHaveBeenCalledWith(42, true);

    fireEvent.change(screen.getByRole("combobox", { name: "Category lifecycle class" }), {
      target: { value: "durable_technical" },
    });
    expect(onUpdateCategoryLifecycle).toHaveBeenCalledWith("silicon", "durable_technical");
    fireEvent.click(screen.getByRole("button", { name: "Protect category" }));
    expect(onUpdateCategoryProtection).toHaveBeenCalledWith("silicon", true);

    fireEvent.click(screen.getByRole("button", { name: "Review TTL" }));
    expect(await screen.findByText(/Dry run · integrity ok · 1 expired record for review/)).toBeInTheDocument();
    const candidateReview = screen.getByText(/Inspect 1 candidate details/).closest("details")!;
    fireEvent.click(screen.getByText(/Inspect 1 candidate details/));
    fireEvent.click(within(candidateReview).getByRole("button", { name: "Archive" }));
    expect(onUpdateNodeStatus).toHaveBeenCalledWith(42, "archived");
    expect(onMaintainDb).toHaveBeenCalledTimes(1);
  });

  it("browses acquired items and archived nodes with bounded cursors and restoration", () => {
    const onLoadAcquiredArticles = vi.fn();
    const onLoadArchivedNodes = vi.fn();
    const onRestoreNode = vi.fn();
    const article = {
      url_hash: "a".repeat(64),
      url: "https://example.test/story",
      feed_id: "example-rss",
      title: "Example article",
      published_at: "2026-11-28",
      crawled_at: "2026-11-29 07:00 WIB",
      category: "ai_ml",
      trust_score: 0.8,
      processing_status: "legacy_unknown",
      processing_error: "",
      attempt_count: 0,
      processed_at: null,
      canonical_node_ids: [],
      canonical_operation: null,
      has_payload: false,
      raw_summary_length: 0,
      raw_summary: "",
    };
    const archivedNode = {
      ...SAMPLE_INTEL_STATUS.nodes[0],
      id: 43,
      status: "archived" as const,
    };

    render(
      <IntelOperationsPanel
        intel={SAMPLE_INTEL_STATUS}
        crawling={false}
        onTriggerCrawl={vi.fn()}
        onUpdateNodeStatus={vi.fn()}
        onRollbackBatch={vi.fn()}
        onMaintainDb={vi.fn()}
        onToggleScheduler={vi.fn()}
        onCreateWatchlist={vi.fn()}
        onToggleWatchlist={vi.fn()}
        onRunCli={vi.fn()}
        runningCli={null}
        cliOutput={null}
        acquiredArticlesPage={{ items: [article], limit: 1, has_more: true, next_cursor: "b".repeat(64) }}
        onLoadAcquiredArticles={onLoadAcquiredArticles}
        archivedNodesPage={{ items: [archivedNode], limit: 1, has_more: true, next_cursor: 43 }}
        onLoadArchivedNodes={onLoadArchivedNodes}
        onRestoreNode={onRestoreNode}
      />,
    );

    fireEvent.click(screen.getByRole("tab", { name: /Acquired Items/i }));
    expect(screen.getByText("Example article")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Processing status"), { target: { value: "legacy_unknown" } });
    fireEvent.change(screen.getByLabelText("Search acquired items"), { target: { value: "example" } });
    fireEvent.click(screen.getByRole("button", { name: /Apply filters/i }));
    expect(onLoadAcquiredArticles).toHaveBeenCalledWith({ status: "legacy_unknown", query: "example" });
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(onLoadAcquiredArticles).toHaveBeenLastCalledWith({
      after_url_hash: "b".repeat(64),
      status: "legacy_unknown",
      query: "example",
    });
    fireEvent.click(screen.getByRole("tab", { name: "Archived" }));
    expect(screen.getByText(/Archived knowledge/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Restore" }));
    expect(onRestoreNode).toHaveBeenCalledWith(43);
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(onLoadArchivedNodes).toHaveBeenCalledWith({ after_id: 43 });
  });
});

