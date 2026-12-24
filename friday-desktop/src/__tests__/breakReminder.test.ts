import { describe, expect, it } from "vitest";
import { DEFAULT_SETTINGS } from "../lib/bridge";
import { BreakReminderController, parseBreakAppRules, resolveBreakThresholdMin } from "../lib/breakReminder";
import type { ActivityLiveStatus } from "../types";

function makeStatus(overrides: Partial<ActivityLiveStatus>): ActivityLiveStatus {
  return {
    trackingEnabled: true,
    paused: false,
    privateMode: false,
    isIdle: false,
    currentAppId: "code.exe",
    currentDisplayName: "Visual Studio Code",
    currentCategory: "development",
    currentRole: "editor",
    currentMode: "focus",
    currentSessionSec: 0,
    todayActiveMs: 0,
    topApps: [],
    syncState: {
      lastSyncedTsMs: 0,
      lastSyncAttemptMs: 0,
      lastSyncOk: true,
      lastSyncError: null,
      pendingEvents: 0,
      pendingSessions: 0,
    },
    ...overrides,
  };
}

describe("BreakReminderController", () => {
  it("parses per-app rules and prioritizes app overrides over category thresholds", () => {
    expect(parseBreakAppRules("code.exe=150, VALORANT-Win64-Shipping.exe=90; bad=1")).toEqual({
      "code.exe": 150,
      "valorant-win64-shipping.exe": 90,
    });
    const s = { ...DEFAULT_SETTINGS, mascotBreakAppRules: "code.exe=150", mascotBreakFocusMin: 120, mascotBreakGamingMin: 120 };
    expect(resolveBreakThresholdMin("code.exe", "development", s)).toBe(150);
    expect(resolveBreakThresholdMin("dota2.exe", "gaming", s)).toBe(120);
  });

  it("distinguishes continuous session duration from cumulative daily usage", () => {
    const ctrl = new BreakReminderController();
    const now = new Date("2026-12-24T14:00:00");
    // 5h cumulative today, but only 20m continuous right now -> NO reminder
    const d1 = ctrl.evaluate({
      status: makeStatus({ currentSessionSec: 20 * 60, todayActiveMs: 5 * 60 * 60 * 1000 }),
      settings: DEFAULT_SETTINGS,
      isFullscreenOrGame: false,
      now,
    });
    expect(d1).toBeNull();

    // 125m continuous in VS Code (threshold 120m) -> gentle reminder
    const d2 = ctrl.evaluate({
      status: makeStatus({ currentSessionSec: 125 * 60, todayActiveMs: 5 * 60 * 60 * 1000 }),
      settings: DEFAULT_SETTINGS,
      isFullscreenOrGame: false,
      now: new Date(now.getTime() + 10_000),
    });
    expect(d2?.tier).toBe("gentle");
    expect(d2?.continuousMin).toBe(125);
    expect(d2?.compactOnly).toBe(false);
  });

  it("enforces cooldown, dismissal, snooze, and idle break reset", () => {
    const ctrl = new BreakReminderController();
    const t0 = new Date("2026-12-24T14:00:00");
    const first = ctrl.evaluate({
      status: makeStatus({ currentSessionSec: 125 * 60 }),
      settings: DEFAULT_SETTINGS,
      isFullscreenOrGame: false,
      now: t0,
    });
    expect(first?.tier).toBe("gentle");
    // Immediately repeated -> blocked by cooldown
    expect(
      ctrl.evaluate({
        status: makeStatus({ currentSessionSec: 126 * 60 }),
        settings: DEFAULT_SETTINGS,
        isFullscreenOrGame: false,
        now: new Date(t0.getTime() + 60_000),
      }),
    ).toBeNull();

    // Dismiss gentle tier -> even after cooldown, gentle stays dismissed
    ctrl.dismiss("code.exe", "gentle");
    expect(
      ctrl.evaluate({
        status: makeStatus({ currentSessionSec: 130 * 60 }),
        settings: DEFAULT_SETTINGS,
        isFullscreenOrGame: false,
        now: new Date(t0.getTime() + 40 * 60_000),
      }),
    ).toBeNull();

    // Idle >= 5m resets continuous timer & dismissed tiers
    ctrl.evaluate({
      status: makeStatus({ isIdle: true }),
      settings: DEFAULT_SETTINGS,
      isFullscreenOrGame: false,
      now: new Date(t0.getTime() + 41 * 60_000),
    });
    ctrl.evaluate({
      status: makeStatus({ isIdle: true }),
      settings: DEFAULT_SETTINGS,
      isFullscreenOrGame: false,
      now: new Date(t0.getTime() + 47 * 60_000),
    });

    const afterReset = ctrl.evaluate({
      status: makeStatus({ currentSessionSec: 125 * 60 }),
      settings: DEFAULT_SETTINGS,
      isFullscreenOrGame: false,
      now: new Date(t0.getTime() + 48 * 60_000),
    });
    expect(afterReset?.tier).toBe("gentle");
  });

  it("defers fullscreen game reminders until exiting gameplay", () => {
    const ctrl = new BreakReminderController();
    const t0 = new Date("2026-12-24T15:00:00");
    // In fullscreen VALORANT for 2h -> deferred
    const duringGame = ctrl.evaluate({
      status: makeStatus({
        currentAppId: "valorant-win64-shipping.exe",
        currentDisplayName: "VALORANT",
        currentCategory: "gaming",
        currentSessionSec: 125 * 60,
      }),
      settings: { ...DEFAULT_SETTINGS, mascotBreakGamingMode: "defer" },
      isFullscreenOrGame: true,
      now: t0,
    });
    expect(duringGame).toBeNull();

    // Exits game back to desktop -> gently shows post-game reminder
    const afterGame = ctrl.evaluate({
      status: makeStatus({
        currentAppId: "explorer.exe",
        currentDisplayName: "Desktop",
        currentCategory: "general",
        currentSessionSec: 10,
      }),
      settings: { ...DEFAULT_SETTINGS, mascotBreakGamingMode: "defer" },
      isFullscreenOrGame: false,
      now: new Date(t0.getTime() + 5000),
    });
    expect(afterGame?.afterGame).toBe(true);
    expect(afterGame?.appName).toBe("VALORANT");
  });

  it("supports compact gaming alerts and ignores self-app and quiet hours", () => {
    const ctrl = new BreakReminderController();
    const t0 = new Date("2026-12-24T15:00:00");
    const compact = ctrl.evaluate({
      status: makeStatus({
        currentAppId: "valorant-win64-shipping.exe",
        currentDisplayName: "VALORANT",
        currentCategory: "gaming",
        currentSessionSec: 130 * 60,
      }),
      settings: { ...DEFAULT_SETTINGS, mascotBreakGamingMode: "compact" },
      isFullscreenOrGame: true,
      now: t0,
    });
    expect(compact?.compactOnly).toBe(true);

    // Self-app ignored
    const ctrl2 = new BreakReminderController();
    expect(
      ctrl2.evaluate({
        status: makeStatus({ currentAppId: "friday-desktop.exe", currentDisplayName: "Friday", currentSessionSec: 500 * 60 }),
        settings: DEFAULT_SETTINGS,
        isFullscreenOrGame: false,
        now: t0,
      }),
    ).toBeNull();

    // Quiet hours suppressed
    expect(
      ctrl2.evaluate({
        status: makeStatus({ currentSessionSec: 200 * 60 }),
        settings: { ...DEFAULT_SETTINGS, mascotQuietHoursEnabled: true, mascotQuietStartHour: 23, mascotQuietEndHour: 7 },
        isFullscreenOrGame: false,
        now: new Date("2026-12-24T23:30:00"),
      }),
    ).toBeNull();
  });
});
