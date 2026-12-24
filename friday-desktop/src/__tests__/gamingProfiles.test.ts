import { describe, expect, it } from "vitest";
import {
  formatMhz,
  formatSessionDuration,
  getTempSeverity,
  matchGameProfile,
} from "../lib/gamingProfiles";
import { MascotEngine, MASCOT_POSE_LIST, poseToDefaultExpression } from "../lib/mascotEngine";
import { DEFAULT_SETTINGS } from "../lib/bridge";

describe("gamingProfiles", () => {
  it("matches executable patterns case-insensitively", () => {
    const hit = matchGameProfile("VALORANT-Win64-Shipping.exe", [
      {
        id: "gp-1",
        exePattern: "valorant",
        displayName: "VALORANT",
        hudVisible: true,
        compactPreferred: true,
        showCpu: true,
        showGpu: true,
        showRam: true,
        showVram: true,
        notifyMode: "quiet",
      },
    ]);
    expect(hit?.displayName).toBe("VALORANT");
    expect(matchGameProfile("notepad.exe", [hit!])).toBeNull();
  });

  it("formats frequencies, durations, and thermal severities honestly", () => {
    expect(formatMhz(null)).toBe("—");
    expect(formatMhz(4250)).toBe("4.25 GHz");
    expect(formatMhz(850)).toBe("850 MHz");
    expect(formatSessionDuration(45)).toBe("45s");
    expect(formatSessionDuration(3660)).toBe("1h 1m");
    expect(getTempSeverity(undefined)).toBe("unknown");
    expect(getTempSeverity(65)).toBe("normal");
    expect(getTempSeverity(78)).toBe("warm");
    expect(getTempSeverity(88)).toBe("hot");
  });
});

describe("mascotEngine evolution", () => {
  it("includes wave, working, and error poses and supports state inspection + interruption", () => {
    const ids = MASCOT_POSE_LIST.map((p) => p.id);
    expect(ids).toContain("wave");
    expect(ids).toContain("working");
    expect(ids).toContain("error");
    expect(poseToDefaultExpression("wave")).toBe("happy");
    expect(poseToDefaultExpression("working")).toBe("thinking");
    expect(poseToDefaultExpression("error")).toBe("annoyed");

    const eng = new MascotEngine();
    expect(eng.getState().pose).toBe("idle");
    const msg = eng.buildMessage("friday.processing", DEFAULT_SETTINGS, {});
    expect(msg).not.toBeNull();
    eng.enqueue(msg!);
    expect(eng.getState().pose).toBe("thinking");
    eng.forceInterrupt();
    expect(eng.getState().pose).toBe("idle");
    expect(eng.getQueueLength()).toBe(0);
  });
});
