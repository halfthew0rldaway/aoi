import { describe, expect, it } from "vitest";
import {
  appendFocusHistory,
  formatOverrideCountdown,
  getContextualQuickActions,
  MODE_THEMES,
  resolveAccentHex,
  resolveEffectiveMode,
  SuggestionThrottle,
} from "../lib/adaptiveContext";
import { DEFAULT_SETTINGS } from "../lib/bridge";
import { shouldShowNotificationInFocusMode } from "../lib/notificationBus";
import type { OverlayPolicyState } from "../types";

const BASE_POLICY: OverlayPolicyState = {
  mode: "desktop",
  gameModeActive: false,
  gameModeManual: false,
  gameModeReason: null,
  foregroundKind: "maximized_app",
  foregroundExe: "code.exe",
  allowHoverExpand: true,
  clickThroughLocked: false,
  islandVisible: true,
  presence: "normal",
  explicitlySummoned: false,
  activeMode: "focus",
  activityCategory: "development",
  activityConfidence: "high",
  appDisplayName: "VS Code",
  modeOverride: "auto",
  overrideExpiresSec: 0,
  suggestedMode: null,
  suggestedReason: null,
};

describe("Adaptive Context & Mode Intelligence", () => {
  it("resolves theme accents for adaptive and explicit presets", () => {
    expect(resolveAccentHex("gaming", "adaptive")).toBe(MODE_THEMES.gaming.accent);
    expect(resolveAccentHex("focus", "adaptive")).toBe(MODE_THEMES.focus.accent);
    expect(resolveAccentHex("gaming", "emerald")).toBe("#4ca678");
    expect(resolveAccentHex("media", "mono")).toBe("#d1d5db");
  });

  it("resolves effective mode respecting overrides, disabled toggle, and live media", () => {
    expect(resolveEffectiveMode(BASE_POLICY, DEFAULT_SETTINGS, false)).toBe("focus");
    expect(
      resolveEffectiveMode(
        { ...BASE_POLICY, activeMode: "idle", modeOverride: "auto" },
        DEFAULT_SETTINGS,
        true,
      ),
    ).toBe("media");
    expect(
      resolveEffectiveMode(
        { ...BASE_POLICY, activeMode: "focus", modeOverride: "idle" },
        DEFAULT_SETTINGS,
        true,
      ),
    ).toBe("idle");
    expect(
      resolveEffectiveMode(BASE_POLICY, { ...DEFAULT_SETTINGS, adaptiveModeEnabled: false }, true),
    ).toBe("idle");
    expect(
      resolveEffectiveMode(
        { ...BASE_POLICY, gameModeActive: true, activeMode: "gaming" },
        { ...DEFAULT_SETTINGS, adaptiveModeEnabled: false },
        false,
      ),
    ).toBe("gaming");
  });

  it("throttles dismissed smart suggestions until cooldown expires", () => {
    const throttle = new SuggestionThrottle(600_000);
    expect(throttle.shouldShow("gaming:slides.exe", 1000)).toBe(true);
    throttle.dismiss("gaming:slides.exe", 1000);
    expect(throttle.shouldShow("gaming:slides.exe", 300_000)).toBe(false);
    expect(throttle.shouldShow("focus:code.exe", 300_000)).toBe(true);
    expect(throttle.shouldShow("gaming:slides.exe", 601_000)).toBe(true);
  });

  it("formats override countdown and provides real mode quick actions", () => {
    expect(formatOverrideCountdown(0, 100)).toBeNull();
    expect(formatOverrideCountdown(90, 100)).toBeNull();
    expect(formatOverrideCountdown(100 + 45 * 60, 100)).toBe("45m");
    expect(formatOverrideCountdown(100 + 90 * 60, 100)).toBe("1h 30m");

    expect(getContextualQuickActions("gaming").some((a) => a.kind === "mute")).toBe(true);
    expect(getContextualQuickActions("focus").some((a) => a.tab === "focus")).toBe(true);
    expect(getContextualQuickActions("media").some((a) => a.tab === "media")).toBe(true);
  });

  it("suppresses low-priority chatter in Focus Mode without hiding critical alerts", () => {
    const cfg = { ...DEFAULT_SETTINGS, focusModeSuppressLowNotifications: true };
    expect(
      shouldShowNotificationInFocusMode(
        { category: "media_track", priority: "low", source: "media" },
        cfg,
      ),
    ).toBe(false);
    expect(
      shouldShowNotificationInFocusMode(
        { category: "water_reminder", priority: "normal", source: "water" },
        cfg,
      ),
    ).toBe(false);
    expect(
      shouldShowNotificationInFocusMode(
        { category: "prayer_time", priority: "high", source: "prayer" },
        cfg,
      ),
    ).toBe(true);
    expect(
      shouldShowNotificationInFocusMode(
        { category: "todo_deadline", priority: "normal", source: "todo", isOverdue: true },
        cfg,
      ),
    ).toBe(true);
    expect(
      shouldShowNotificationInFocusMode(
        { category: "media_track", priority: "low", source: "media" },
        { ...cfg, focusModeSuppressLowNotifications: false },
      ),
    ).toBe(true);
  });

  it("records focus history capped cleanly and deduplicated by timestamp+title", () => {
    const first = appendFocusHistory(
      { title: "Deep work", durationMin: 25, completedAtMs: 1000, category: "development" },
      [],
    );
    expect(first).toHaveLength(1);
    const second = appendFocusHistory(
      { title: "Deep work", durationMin: 25, completedAtMs: 1000, category: "development" },
      first,
    );
    expect(second).toHaveLength(1);
    const third = appendFocusHistory(
      { title: "Drafting", durationMin: 50, completedAtMs: 2000, category: "writing" },
      second,
    );
    expect(third[0].title).toBe("Drafting");
    expect(third).toHaveLength(2);
  });
});
