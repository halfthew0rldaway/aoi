import { describe, expect, it } from "vitest";
import { CAPABILITY_REGISTRY, classifyIntent } from "../lib/capabilityRouter";

describe("Unified Capability Registry & 4-Tier Intent Router", () => {
  it("routes deterministic app launches to Tier 1 native_local with zero LLM round trip", () => {
    for (const phrase of ["Open Calculator", "Open Chrome", "Open Antigravity", "Buka Spotify"]) {
      const r = classifyIntent(phrase);
      expect(r.tier).toBe(1);
      expect(r.provider).toBe("native_local");
      expect(r.capabilityId).toBe("local.launch_app");
    }
  });

  it("routes URLs, folders, local device metrics, and media controls to Tier 1 native_local", () => {
    const url = classifyIntent("Open https://github.com");
    expect(url.tier).toBe(1);
    expect(url.capabilityId).toBe("local.open_url");

    const folder = classifyIntent("Open Downloads");
    expect(folder.provider).toBe("native_local");
    expect(folder.capabilityId).toBe("local.open_folder");

    const cpu = classifyIntent("Show local CPU usage");
    expect(cpu.tier).toBe(1);
    expect(cpu.capabilityId).toBe("local.device_metrics");

    const media = classifyIntent("Pause");
    expect(media.tier).toBe(1);
    expect(media.capabilityId).toBe("local.media_control");
  });

  it("routes contextual project launches to Tier 2 native_local with folder argument", () => {
    const r = classifyIntent("Open my AOI project in Antigravity");
    expect(r.tier).toBe(2);
    expect(r.provider).toBe("native_local");
    expect(r.capabilityId).toBe("local.launch_app");
    if (r.capabilityId === "local.launch_app") {
      expect(r.query.toLowerCase()).toBe("antigravity");
      expect(r.folderArg?.toLowerCase()).toBe("aoi project");
    }
  });

  it("blocks high-risk destructive or arbitrary shell commands and requires confirmation", () => {
    for (const bad of ["rm -rf /", "delete all files on C:", "run shell command whoami"]) {
      const r = classifyIntent(bad);
      expect(r.capabilityId).toBe("security.blocked_high_risk");
      expect(r.requiresConfirmation).toBe(true);
      expect(r.risk).toBe("high");
    }
  });

  it("routes research/comparisons to Tier 3 AOI VPS and multi-step computer-use to Tier 4 OpenClaw node", () => {
    const research = classifyIntent("Find a good application for editing this video");
    expect(research.tier).toBe(3);
    expect(research.provider).toBe("aoi_vps");

    const computerUse = classifyIntent("Open the application you found and import my video");
    expect(computerUse.tier).toBe(4);
    expect(computerUse.provider).toBe("openclaw_node");
    expect(computerUse.requiresConfirmation).toBe(true);
  });

  it("exposes a complete unified capability registry across native_local, aoi_vps, and openclaw_node", () => {
    const providers = new Set(CAPABILITY_REGISTRY.map((c) => c.provider));
    expect(providers.has("native_local")).toBe(true);
    expect(providers.has("aoi_vps")).toBe(true);
    expect(providers.has("openclaw_node")).toBe(true);
  });
});
