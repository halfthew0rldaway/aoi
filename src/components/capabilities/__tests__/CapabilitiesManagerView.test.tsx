import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import { CapabilitiesManagerView } from "../CapabilitiesManagerView";
import { nexusApi } from "@/lib/api";
import type { CapabilitiesRegistryResponse } from "@/types/nexus";

const MOCK_REGISTRY: CapabilitiesRegistryResponse = {
  ok: true,
  summary: {
    gateway_reachable: true,
    gateway_token_configured: true,
    discovery_transport: "gateway_ws_rpc",
    discovery_ms: 185,
    checked_ts: 1796180000,
    aoi_native_count: 1,
    openclaw_plugins_count: 2,
    openclaw_authorized_plugins_count: 1,
    openclaw_callable_authorized_tools: 1,
    openclaw_awaiting_approval_plugins: 1,
    openclaw_unconfigured_plugins: 1,
    openclaw_total_discovered_tools: 3,
    workspace_skills_count: 1,
    openclaw_dreaming_active: false,
  },
  aoi_capabilities: [
    {
      id: "aoi_weather_commute",
      name: "Indonesian Weather & Commute Intelligence",
      domain: "web",
      category: "callable_tools",
      provider: "aoi_native",
      ownership: "primary",
      description: "Open-Meteo + BMKG ADM4 forecasts.",
      primary: "AOI (web_intel/weather.py)",
      fallback: "Cached Open-Meteo metadata",
      dependencies: ["Open-Meteo API"],
      tools: ["check_commute_weather"],
      installed: true,
      enabled: true,
      configured: true,
      missing_config: [],
      authorization_status: "authorized",
      authorized: true,
      operational: true,
      tools_detail: [
        {
          name: "check_commute_weather",
          disabled_by_user: false,
          invocations: 12,
          last_latency_ms: 140,
          last_verified_at: "2026-12-02T01:00:00+00:00",
        },
      ],
      last_verified_at: "2026-12-02T01:00:00+00:00",
      stats: { invocations: 12, successes: 12, errors: 0, avg_latency_ms: 140 },
    },
  ],
  openclaw_plugins: [
    {
      id: "memory-wiki",
      name: "Memory Wiki",
      version: "2026.11.4",
      origin: "bundled",
      package_name: "@openclaw/memory-wiki",
      provider: "openclaw_gateway",
      classification: "callable_tools",
      description: "Isolated wiki vault.",
      installed: true,
      enabled: true,
      configured: true,
      missing_config: [],
      runtime_state: "active",
      authorization_status: "authorized",
      authorized: true,
      operational: true,
      can_authorize: true,
      can_toggle_enabled: true,
      primary_owner: "OpenClaw Gateway",
      fallback: "Bounded OpenClaw Agent Delegation",
      tools: [
        {
          capability_id: "openclaw__wiki_status",
          tool_id: "wiki_status",
          label: "Wiki Status",
          description: "Inspect wiki vault status",
          mutating: false,
          side_effect: "read_only",
          authorization_status: "authorized",
          authorized_direct: true,
          disabled_by_user: false,
          operational: true,
          policy_reason: "approved_explicit_plugin",
          stats: { invocations: 4, successes: 4, errors: 0, avg_latency_ms: 55 },
        },
      ],
      tool_count: 1,
      read_only_tool_count: 1,
      last_verified_at: "2026-12-02T01:10:00+00:00",
      stats: { invocations: 4, successes: 4, errors: 0, avg_latency_ms: 55 },
    },
    {
      id: "agntdata-youtube",
      name: "YouTube API",
      version: "1.0.15",
      origin: "global",
      package_name: "@agntdata/openclaw-youtube",
      provider: "openclaw_gateway",
      classification: "unconfigured_tool_plugin",
      description: "YouTube data tools.",
      installed: true,
      enabled: true,
      configured: false,
      missing_config: ["AGNTDATA API key"],
      runtime_state: "unloaded",
      authorization_status: "awaiting_approval",
      authorized: false,
      operational: false,
      can_authorize: true,
      can_toggle_enabled: true,
      primary_owner: "AOI (primary)",
      fallback: "AOI media_engine.py",
      tools: [],
      tool_count: 0,
      read_only_tool_count: 0,
      last_verified_at: null,
      stats: { invocations: 0, successes: 0, errors: 0, avg_latency_ms: 0 },
    },
  ],
  openclaw_core_tools: [],
  workspace_skills: [
    {
      slug: "youtube-summarizer",
      name: "YouTube Summarizer",
      description: "Summarize YouTube videos.",
      provider: "shared_workspace_skill",
      trust_level: "instruction_only",
    },
  ],
  ownership_matrix: [
    {
      domain: "Personal Tasks vs Workboard",
      primary: "AOI Personal OS",
      complement: "OpenClaw Workboard (agent execution only)",
      rationale: "Avoids duplicate personal task lists.",
    },
  ],
  continuity: {
    web_primary_store: "aoi_ops.db (chat_threads)",
    telegram_live_channel: "OpenClaw agent:main:main",
    inbound_mirror: "SHA-256 deduplicated",
    outbound_delivery: "AOI OpsEngine",
    aoi_telegram_configured: true,
    aoi_telegram_events_recent: 3,
    circular_sync_guard: "active",
    workboard_boundary: "Multi-agent execution board only",
    openclaw_cron_jobs: [],
  },
  resources: {
    available: true,
    cgroup_status: "available",
    memory_current_mb: 320,
    memory_peak_mb: 480,
    memory_max_mb: 960,
    host_available_mb: 1200,
    memory_events: { max: 0, oom_kill: 0 },
    pressure_some_avg10: 0,
    pressure_full_avg10: 0,
    active_workload: null,
    openclaw_dreaming_active: false,
    recent_denials: [],
  },
  policy: {
    version: 1,
    approved_plugins: ["memory-wiki"],
    approved_core_read_tools: ["agents_list"],
    disabled_tools: [],
    updated_at: "2026-12-02T01:00:00+00:00",
  },
};

describe("CapabilitiesManagerView", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("renders unified capabilities, distinguishes missing config, and wires Authorize & Verify controls", async () => {
    vi.spyOn(nexusApi, "fetchCapabilitiesRegistry").mockResolvedValue(MOCK_REGISTRY);
    const authSpy = vi
      .spyOn(nexusApi, "setOpenClawPluginAuthorization")
      .mockResolvedValue({ ok: true, plugin_id: "agntdata-youtube", authorized: true });
    const verifySpy = vi
      .spyOn(nexusApi, "verifyCapability")
      .mockResolvedValue({ ok: true, latency_ms: 48 });

    render(<CapabilitiesManagerView onAuthRequired={vi.fn()} />);

    await waitFor(() => {
      expect(screen.getByText("Indonesian Weather & Commute Intelligence")).toBeInTheDocument();
    });
    expect(screen.getByText("Memory Wiki")).toBeInTheDocument();
    expect(screen.getByText("YouTube API")).toBeInTheDocument();
    expect(screen.getByText(/Missing configuration: AGNTDATA API key/i)).toBeInTheDocument();
    expect(screen.getByText(/gateway_ws_rpc/i)).toBeInTheDocument();

    // Trigger Authorize on unapproved plugin
    fireEvent.click(screen.getByRole("button", { name: /^Authorize$/i }));
    await waitFor(() => {
      expect(authSpy).toHaveBeenCalledWith("agntdata-youtube", true);
    });

    // Trigger Verify on AOI native capability
    const verifyButtons = screen.getAllByRole("button", { name: /^Verify$/i });
    fireEvent.click(verifyButtons[0]);
    await waitFor(() => {
      expect(verifySpy).toHaveBeenCalledWith("aoi_weather_commute");
    });

    // Switch to Ownership & Continuity tab
    fireEvent.click(screen.getByRole("tab", { name: /Ownership & Continuity/i }));
    expect(screen.getByText("Authoritative Capability Ownership Matrix")).toBeInTheDocument();
    expect(screen.getByText("Personal Tasks vs Workboard")).toBeInTheDocument();
  });
});
