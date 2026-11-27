import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CommandPalette } from "@/components/shell/CommandPalette";
import { LeftRail } from "@/components/shell/LeftRail";
import { TokenPromptModal } from "@/components/shell/TokenPromptModal";
import { TopBar } from "@/components/shell/TopBar";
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

  it("renders Surfaces, Tailnet Nodes, and Brain & Skills using TreeNav and triggers selection callbacks", () => {
    const onSelectSurface = vi.fn();
    const onSelectNode = vi.fn();
    const onSelectKnowledge = vi.fn();
    const onCloseMobile = vi.fn();

    render(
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
      />,
    );

    expect(screen.getByText("Surfaces")).toBeInTheDocument();
    expect(screen.getByText("Tailnet Nodes")).toBeInTheDocument();
    expect(screen.getByText("Brain & Skills")).toBeInTheDocument();

    const situationLink = screen.getByRole("link", { name: "Situation" });
    expect(situationLink).toHaveAttribute("aria-current", "page");

    const vpsLink = screen.getByRole("link", { name: /vps/i });
    expect(vpsLink).toHaveAttribute("aria-current", "page");
    expect(screen.getAllByText("ONLINE")).toHaveLength(2);
    expect(screen.getByText("OFFLINE")).toBeInTheDocument();

    const hermesLink = screen.getByRole("link", { name: /Hermes FTS5/i });
    expect(hermesLink).toHaveAttribute("aria-current", "page");

    fireEvent.click(screen.getByRole("link", { name: "Council" }));
    expect(onSelectSurface).toHaveBeenCalledWith("council");

    fireEvent.click(screen.getByRole("link", { name: /DESKTOP-8M96RAT/i }));
    expect(onSelectNode).toHaveBeenCalledWith("DESKTOP-8M96RAT");

    fireEvent.click(screen.getByRole("link", { name: /Causal Matrix/i }));
    expect(onSelectKnowledge).toHaveBeenCalledWith("edges");
  });

  it("supports mobile drawer open and close callback", () => {
    const onSelectSurface = vi.fn();
    const onCloseMobile = vi.fn();

    render(
      <LeftRail
        activeSurface="graph"
        activeNodeName={null}
        knowledgeFilter="all"
        nodes={SAMPLE_NODES}
        counts={{ rules: 18, edges: 12, skills: 20, dreams: 5 }}
        onSelectSurface={onSelectSurface}
        onSelectNode={vi.fn()}
        onSelectKnowledge={vi.fn()}
        mobileOpen={true}
        onCloseMobile={onCloseMobile}
      />,
    );

    const dialog = screen.getByRole("dialog", { name: /Navigation menu/i });
    expect(dialog).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Close navigation" }));
    expect(onCloseMobile).toHaveBeenCalledTimes(1);
  });

  it("closes mobile drawer on Escape and switches protocol mode inside mobile LeftRail", () => {
    const onCloseMobile = vi.fn();
    const onSelectProtocol = vi.fn();

    render(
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
      />,
    );

    const workshopBtn = screen.getByRole("button", { name: "workshop" });
    expect(workshopBtn).toHaveAttribute("aria-pressed", "true");

    fireEvent.click(screen.getByRole("button", { name: "barndoor" }));
    expect(onSelectProtocol).toHaveBeenCalledWith("barndoor");

    fireEvent.keyDown(window, { key: "Escape" });
    expect(onCloseMobile).toHaveBeenCalledTimes(1);
  });
});

describe("TopBar", () => {
  afterEach(() => {
    cleanup();
  });

  it("displays LOCAL SNAPSHOT vs LIVE VPS source status and switches protocol modes via onSelectProtocol", () => {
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
      <TopBar
        health={snapshotHealth}
        mood={BASE_MOOD}
        protocol={BASE_PROTOCOL}
        activeSurface="situation"
        onSelectSurface={onSelectSurface}
        onSelectProtocol={onSelectProtocol}
        onOpenCommandPalette={onOpenCommandPalette}
        onOpenMobileNav={onOpenMobileNav}
      />,
    );

    expect(screen.getByText(/FRIDAY \/\/ NEXUS/)).toBeInTheDocument();
    expect(screen.getByText("LOCAL SNAPSHOT")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /workshop/i }));
    expect(onSelectProtocol).toHaveBeenCalledWith("workshop");

    fireEvent.click(screen.getByRole("button", { name: /command palette/i }));
    expect(onOpenCommandPalette).toHaveBeenCalledTimes(1);

    const liveHealth: HealthStatus = {
      ...snapshotHealth,
      mode: "live",
      pocketdock_reachable: true,
    };

    rerender(
      <TopBar
        health={liveHealth}
        mood={BASE_MOOD}
        protocol={{ mode: "workshop", title: "Workshop" }}
        activeSurface="situation"
        onSelectSurface={onSelectSurface}
        onSelectProtocol={onSelectProtocol}
        onOpenCommandPalette={onOpenCommandPalette}
        onOpenMobileNav={onOpenMobileNav}
      />,
    );

    expect(screen.getByText("LIVE VPS")).toBeInTheDocument();
    expect(screen.queryByText("LOCAL SNAPSHOT")).toBeNull();
  });
});

describe("CommandPalette", () => {
  afterEach(() => {
    cleanup();
  });

  it("opens on Ctrl+K, filters matching nodes/rules, and calls onRunSim for arbitrary scenario queries", () => {
    const onClose = vi.fn();
    const onSelectSurface = vi.fn();
    const onSelectNode = vi.fn();
    const onRunSim = vi.fn();
    const onRunDoctorHeal = vi.fn();

    render(
      <CommandPalette
        open={false}
        onClose={onClose}
        nodes={SAMPLE_NODES}
        rules={SAMPLE_RULES}
        onSelectSurface={onSelectSurface}
        onSelectNode={onSelectNode}
        onRunSim={onRunSim}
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

    fireEvent.change(input, { target: { value: "UNDIRA kulon" } });
    expect(
      screen.getByText(/Check UNDIRA kulon sync before morning commute/i),
    ).toBeInTheDocument();

    const simQuery = "vps bridge goes offline during workshop";
    fireEvent.change(input, { target: { value: simQuery } });
    const runSimBtn = screen.getByRole("button", {
      name: new RegExp(`Run Sim: "${simQuery}"`, "i"),
    });
    fireEvent.click(runSimBtn);

    expect(onRunSim).toHaveBeenCalledWith(simQuery);
    expect(onClose).toHaveBeenCalled();
  });

  it("closes on Escape and invokes onRunDoctorHeal and onSelectNode", () => {
    const onClose = vi.fn();
    const onSelectSurface = vi.fn();
    const onSelectNode = vi.fn();
    const onRunSim = vi.fn();
    const onRunDoctorHeal = vi.fn();

    render(
      <CommandPalette
        open={true}
        onClose={onClose}
        nodes={SAMPLE_NODES}
        rules={SAMPLE_RULES}
        onSelectSurface={onSelectSurface}
        onSelectNode={onSelectNode}
        onRunSim={onRunSim}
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
