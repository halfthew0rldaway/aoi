import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CommandPalette } from "@/components/shell/CommandPalette";
import { LeftRail } from "@/components/shell/LeftRail";
import { TokenPromptModal } from "@/components/shell/TokenPromptModal";
import { TopBar } from "@/components/shell/TopBar";
import { TooltipProvider } from "@/components/ui/tooltip";
import type {
  HealthStatus,
  MemoryRule,
  MoodState,
  NodeInfo,
  ProtocolState,
} from "@/types/nexus";

const SAMPLE_NODES: NodeInfo[] = [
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
  {
    name: "DESKTOP-8M96RAT",
    ip: "100.109.154.23",
    role: "Windows Peer",
    os: "windows",
    online: false,
    latency_ms: null,
    last_seen: "2026-11-26T22:10:00Z",
    actions: ["pc_stats", "pc_lock"],
  },
];

const SAMPLE_RULES: MemoryRule[] = [
  {
    id: 1,
    timestamp: "2026-11-20T10:00:00Z",
    category: "infra",
    lesson: "Bind FastAPI bridge strictly to Tailscale IP 100.111.24.88",
  },
  {
    id: 2,
    timestamp: "2026-11-22T08:30:00Z",
    category: "campus",
    lesson: "Check UNDIRA kulon sync before morning commute",
  },
];

const BASE_PROTOCOL: ProtocolState = {
  mode: "normal",
  title: "Normal Operations",
};

const BASE_MOOD: MoodState = {
  updated_at: "2026-11-27T04:00:00Z",
  mood_key: "focused",
  mood_name: "Focused",
  vibe: "Steady telemetry",
  intelligence_index: "0.94",
};

describe("LeftRail", () => {
  afterEach(() => {
    cleanup();
  });

  it("renders Surfaces, Tailnet Nodes, and Brain & Skills with a single active state and triggers callbacks", () => {
    const onSelectSurface = vi.fn();
    const onSelectNode = vi.fn();
    const onSelectKnowledge = vi.fn();
    const onCloseMobile = vi.fn();

    render(
      <TooltipProvider>
        <LeftRail
          activeSurface="situation"
          activeNodeName="vps"
          knowledgeFilter="rules"
          nodes={SAMPLE_NODES}
          counts={{ rules: 18, edges: 12, skills: 20, dreams: 5 }}
          onSelectSurface={onSelectSurface}
          onSelectNode={onSelectNode}
          onSelectKnowledge={onSelectKnowledge}
          mobileOpen={false}
          onCloseMobile={onCloseMobile}
        />
      </TooltipProvider>,
    );

    expect(screen.getByText("Workspace")).toBeInTheDocument();
    expect(screen.getByText("Intelligence & Memory")).toBeInTheDocument();
    expect(screen.getByText("Operations & System")).toBeInTheDocument();
    expect(screen.getByText("Tailnet Nodes")).toBeInTheDocument();
    expect(screen.getByText("Brain & Skills")).toBeInTheDocument();

    // Strictly ONE active state: vps is active; Situation and Hermes Rules must NOT be active simultaneously
    const situationBtn = screen.getByRole("button", { name: "Situation" });
    expect(situationBtn).not.toHaveAttribute("aria-current", "page");

    const vpsBtn = screen.getByRole("button", { name: /vps/i });
    expect(vpsBtn).toHaveAttribute("aria-current", "page");
    expect(screen.getAllByText("Online")).toHaveLength(2);
    expect(screen.getByText("Offline")).toBeInTheDocument();

    const hermesBtn = screen.getByRole("button", { name: /Hermes Rules/i });
    expect(hermesBtn).not.toHaveAttribute("aria-current", "page");

    fireEvent.click(screen.getByRole("button", { name: "Council" }));
    expect(onSelectSurface).toHaveBeenCalledWith("council");

    fireEvent.click(screen.getByRole("button", { name: /Intel Feed/i }));
    expect(onSelectSurface).toHaveBeenCalledWith("intel");

    fireEvent.click(screen.getByRole("button", { name: /DESKTOP-8M96RAT/i }));
    expect(onSelectNode).toHaveBeenCalledWith("DESKTOP-8M96RAT");

    fireEvent.click(screen.getByRole("button", { name: /Causal Matrix/i }));
    expect(onSelectKnowledge).toHaveBeenCalledWith("edges");
  });

  it("supports mobile Sheet drawer open, protocol switch, and Escape close", () => {
    const onCloseMobile = vi.fn();
    const onSelectProtocol = vi.fn();

    render(
      <TooltipProvider>
        <LeftRail
          activeSurface="situation"
          activeNodeName={null}
          knowledgeFilter="all"
          nodes={SAMPLE_NODES}
          counts={{ rules: 18, edges: 12, skills: 20, dreams: 5 }}
          protocol={{ mode: "workshop", title: "Workshop Deep Focus" }}
          onSelectProtocol={onSelectProtocol}
          onSelectSurface={vi.fn()}
          onSelectNode={vi.fn()}
          onSelectKnowledge={vi.fn()}
          mobileOpen={true}
          onCloseMobile={onCloseMobile}
        />
      </TooltipProvider>,
    );

    const dialog = screen.getByRole("dialog");
    expect(dialog).toBeInTheDocument();

    const workshopBtn = screen.getByRole("button", { name: "Workshop" });
    expect(workshopBtn).toHaveAttribute("aria-pressed", "true");

    fireEvent.click(screen.getByRole("button", { name: "Barndoor" }));
    expect(onSelectProtocol).toHaveBeenCalledWith("barndoor");
    expect(onCloseMobile).toHaveBeenCalled();

    fireEvent.keyDown(dialog, { key: "Escape" });
    expect(onCloseMobile).toHaveBeenCalled();
  });
});

describe("TopBar", () => {
  afterEach(() => {
    cleanup();
  });

  it("displays Snapshot vs Live VPS badge, page breadcrumb, and switches protocol via dropdown", async () => {
    const user = userEvent.setup();
    const onSelectSurface = vi.fn();
    const onSelectProtocol = vi.fn();
    const onOpenCommandPalette = vi.fn();
    const onOpenMobileNav = vi.fn();

    const snapshotHealth: HealthStatus = {
      ok: true,
      mode: "snapshot",
      workspace: "/tmp/friday-suite",
      db_ok: true,
      pocketdock_reachable: false,
      auth_required: false,
    };

    const { rerender } = render(
      <TooltipProvider>
        <TopBar
          health={snapshotHealth}
          mood={BASE_MOOD}
          protocol={BASE_PROTOCOL}
          activeSurface="situation"
          onSelectSurface={onSelectSurface}
          onSelectProtocol={onSelectProtocol}
          onOpenCommandPalette={onOpenCommandPalette}
          onOpenMobileNav={onOpenMobileNav}
        />
      </TooltipProvider>,
    );

    expect(screen.getByText("Situation HUD")).toBeInTheDocument();
    expect(screen.getByText("Snapshot")).toBeInTheDocument();

    // Open Radix protocol dropdown and select Workshop
    await user.click(screen.getByRole("button", { name: /Protocol mode: Normal/i }));
    await waitFor(() => {
      expect(screen.getByText("Workshop")).toBeInTheDocument();
    });
    await user.click(screen.getByText("Workshop"));
    expect(onSelectProtocol).toHaveBeenCalledWith("workshop");

    await user.click(screen.getByRole("button", { name: /command palette/i }));
    expect(onOpenCommandPalette).toHaveBeenCalledTimes(1);

    const liveHealth: HealthStatus = {
      ...snapshotHealth,
      mode: "live",
      pocketdock_reachable: true,
    };

    rerender(
      <TooltipProvider>
        <TopBar
          health={liveHealth}
          mood={BASE_MOOD}
          protocol={{ mode: "workshop", title: "Workshop" }}
          activeSurface="situation"
          onSelectSurface={onSelectSurface}
          onSelectProtocol={onSelectProtocol}
          onOpenCommandPalette={onOpenCommandPalette}
          onOpenMobileNav={onOpenMobileNav}
        />
      </TooltipProvider>,
    );

    expect(screen.getByText("Live VPS")).toBeInTheDocument();
    expect(screen.queryByText("Snapshot")).toBeNull();

    // Global learning pill shows active percentage and navigates to Intel Feed
    rerender(
      <TooltipProvider>
        <TopBar
          health={liveHealth}
          mood={BASE_MOOD}
          protocol={{ mode: "workshop", title: "Workshop" }}
          activeSurface="situation"
          intelSummary={{
            learning: true,
            percent: 42,
            autoScheduler: true,
            nodeCount: 10,
            guardLevel: "nominal",
          }}
          onSelectSurface={onSelectSurface}
          onSelectProtocol={onSelectProtocol}
          onOpenCommandPalette={onOpenCommandPalette}
          onOpenMobileNav={onOpenMobileNav}
        />
      </TooltipProvider>,
    );

    const learningBtn = screen.getByRole("button", {
      name: /Open Intel Feed & Learning Status/i,
    });
    expect(learningBtn).toHaveTextContent("Learning · 42%");
    await user.click(learningBtn);
    expect(onSelectSurface).toHaveBeenCalledWith("intel");
  });
});

describe("CommandPalette", () => {
  afterEach(() => {
    cleanup();
  });

  it("opens on Ctrl+K, filters matching nodes/rules, and calls onSelectNode for nodes", () => {
    const onClose = vi.fn();
    const onSelectSurface = vi.fn();
    const onSelectNode = vi.fn();
    const onRunDoctorHeal = vi.fn();

    render(
      <CommandPalette
        open={false}
        onClose={onClose}
        nodes={SAMPLE_NODES}
        rules={SAMPLE_RULES}
        onSelectSurface={onSelectSurface}
        onSelectNode={onSelectNode}
        onRunDoctorHeal={onRunDoctorHeal}
      />,
    );

    expect(screen.queryByRole("dialog")).toBeNull();

    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    expect(screen.getByRole("dialog")).toBeInTheDocument();

    const input = screen.getByRole("textbox");
    fireEvent.change(input, { target: { value: "fedora" } });
    expect(screen.getByText("fedora")).toBeInTheDocument();
    expect(screen.queryByText("DESKTOP-8M96RAT")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /fedora/i }));
    expect(onSelectNode).toHaveBeenCalledWith("fedora");
    expect(onClose).toHaveBeenCalled();
  });

  it("closes on Escape and invokes onRunDoctorHeal", () => {
    const onClose = vi.fn();
    const onSelectSurface = vi.fn();
    const onSelectNode = vi.fn();
    const onRunDoctorHeal = vi.fn();

    render(
      <CommandPalette
        open={true}
        onClose={onClose}
        nodes={SAMPLE_NODES}
        rules={SAMPLE_RULES}
        onSelectSurface={onSelectSurface}
        onSelectNode={onSelectNode}
        onRunDoctorHeal={onRunDoctorHeal}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: /Run Doctor Heal/i }));
    expect(onRunDoctorHeal).toHaveBeenCalledTimes(1);

    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalled();
  });
});

describe("TokenPromptModal", () => {
  afterEach(() => {
    cleanup();
  });

  it("renders accessible dialog only when open and submits non-empty token", () => {
    const onSubmit = vi.fn();
    const onClose = vi.fn();

    const { rerender } = render(
      <TokenPromptModal open={false} onSubmit={onSubmit} onClose={onClose} />,
    );
    expect(screen.queryByRole("dialog")).toBeNull();

    rerender(
      <TokenPromptModal open={true} onSubmit={onSubmit} onClose={onClose} />,
    );
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveAttribute("aria-modal", "true");

    const input = screen.getByLabelText(/Bridge API token/i);
    fireEvent.change(input, { target: { value: "  secret-tailscale-token  " } });
    fireEvent.click(screen.getByRole("button", { name: /Save Token/i }));

    expect(onSubmit).toHaveBeenCalledWith("secret-tailscale-token");
  });
});
