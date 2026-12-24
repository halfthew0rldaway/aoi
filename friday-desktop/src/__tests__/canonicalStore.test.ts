import { describe, expect, it } from "vitest";
import { DEFAULT_SETTINGS } from "../lib/bridge";
import {
  applyConfirmedModeSnapshot,
  deriveActiveOverride,
  shouldAcceptCanonicalSnapshot,
} from "../lib/canonicalStore";
import type { CanonicalDesktopSnapshot } from "../types";

const makeSnap = (revision: number, mode: "idle" | "gaming" | "focus" = "idle", locked = false): CanonicalDesktopSnapshot => ({
  revision,
  settings: {
    ...DEFAULT_SETTINGS,
    notchLocked: locked,
    gameModeManual: mode === "gaming",
    adaptiveModeOverride: mode === "idle" ? "auto" : mode,
  },
  overlay: {
    mode: mode === "gaming" ? "game_mode" : "desktop",
    gameModeActive: mode === "gaming",
    gameModeManual: mode === "gaming",
    foregroundKind: "desktop",
    foregroundExe: "",
    allowHoverExpand: mode !== "gaming" && !locked,
    clickThroughLocked: mode === "gaming" || locked,
    islandVisible: true,
    presence: locked ? "compact" : "normal",
    explicitlySummoned: false,
    activeMode: mode,
    modeOverride: mode === "idle" ? "auto" : mode,
  },
  userHidden: false,
  pinnedOpen: false,
});

describe("Canonical Desktop State Synchronization", () => {
  it("accepts newer or equal revisions and drops stale out-of-order events", () => {
    expect(shouldAcceptCanonicalSnapshot(5, makeSnap(6))).toBe(true);
    expect(shouldAcceptCanonicalSnapshot(5, makeSnap(5))).toBe(true);
    expect(shouldAcceptCanonicalSnapshot(5, makeSnap(4))).toBe(false);
    expect(shouldAcceptCanonicalSnapshot(5, null)).toBe(false);
  });

  it("prevents stale events from overwriting newer Game or Lock state", () => {
    const newer = makeSnap(10, "gaming", true);
    const stale = makeSnap(8, "focus", false);
    const result = applyConfirmedModeSnapshot(newer, stale);
    expect(result.revision).toBe(10);
    expect(result.settings.gameModeManual).toBe(true);
    expect(result.settings.notchLocked).toBe(true);

    const newest = makeSnap(11, "idle", false);
    expect(applyConfirmedModeSnapshot(newer, newest).settings.adaptiveModeOverride).toBe("auto");
  });

  it("derives single authoritative mode override prioritizing gameModeManual", () => {
    expect(deriveActiveOverride({ ...DEFAULT_SETTINGS, gameModeManual: true, adaptiveModeOverride: "focus" })).toBe("gaming");
    expect(deriveActiveOverride({ ...DEFAULT_SETTINGS, gameModeManual: false, adaptiveModeOverride: "focus" })).toBe("focus");
    expect(deriveActiveOverride({ ...DEFAULT_SETTINGS, gameModeManual: false, adaptiveModeOverride: "auto" })).toBe("auto");
  });
});
