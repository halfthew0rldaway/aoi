import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  GLOBAL_GREETING_COOLDOWN_MS,
  GREETING_COOLDOWN_MS,
  GREETING_POLICY_STORAGE_KEY,
  getLocalDateKey,
  GreetingStateMachine,
  MAX_GREETINGS_PER_HOUR,
  PER_APP_COOLDOWN_MS,
  PER_CATEGORY_COOLDOWN_MS,
  type LifecycleEventKind,
} from "../lib/greetingMachine";

function createMemoryStorage() {
  const store = new Map<string, string>();
  return {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => {
      store.set(k, String(v));
    },
    removeItem: (k: string) => {
      store.delete(k);
    },
    clear: () => {
      store.clear();
    },
  };
}

describe("GreetingStateMachine", () => {
  const day1 = "2026-12-24";
  const day2 = "2026-12-25";

  beforeEach(() => {
    const mem = createMemoryStorage();
    vi.stubGlobal("localStorage", mem);
    localStorage.removeItem(GREETING_POLICY_STORAGE_KEY);
  });

  it("greets once per local day and suppresses restart replays", () => {
    const m = new GreetingStateMachine("");
    const first = m.transition({ type: "app_boot", nowMs: 1000, localDateKey: day1 });
    expect(first.shouldGreet).toBe(true);
    expect(first.nextState).toBe("greeting_pending");

    const restartSameDay = new GreetingStateMachine(day1);
    const second = restartSameDay.transition({ type: "app_boot", nowMs: 5000, localDateKey: day1 });
    expect(second.shouldGreet).toBe(false);
    expect(second.nextState).toBe("observing");

    const nextDay = restartSameDay.transition({ type: "app_boot", nowMs: 90_000_000, localDateKey: day2 });
    expect(nextDay.shouldGreet).toBe(true);
  });

  it("seeds already-open apps silently on startup baseline (Scenario 11)", () => {
    const m = new GreetingStateMachine(day1);
    const baseChrome = m.evaluateLifecycleEvent({
      eventType: "process_started",
      appId: "chrome",
      displayName: "Google Chrome",
      category: "research",
      processInstanceId: "chrome:101:1000",
      isInitialSnapshot: true,
      nowMs: 10_000,
      localDateKey: day1,
    });
    expect(baseChrome.shouldGreet).toBe(false);
    expect(baseChrome.reason).toBe("startup_baseline_seeded");

    // Replaying same baseline processInstanceId post-boot must STILL stay silent
    const replay = m.evaluateLifecycleEvent({
      eventType: "process_started",
      appId: "chrome",
      displayName: "Google Chrome",
      category: "research",
      processInstanceId: "chrome:101:1000",
      isInitialSnapshot: false,
      nowMs: 20_000,
      localDateKey: day1,
    });
    expect(replay.shouldGreet).toBe(false);
    expect(replay.reason).toBe("process_already_greeted");
  });

  it("handles Chrome launch -> VS Code -> Chrome -> 2nd Chrome window -> Spotify -> switches cleanly", () => {
    const m = new GreetingStateMachine(day1);
    const base = 1_000_000;

    // 1. Fresh Chrome launch -> allowed once
    const chromeLaunch = m.evaluateLifecycleEvent({
      eventType: "process_started",
      appId: "chrome",
      displayName: "Google Chrome",
      category: "research",
      processInstanceId: "chrome:100:999000",
      appSessionId: "sess_chrome_1",
      nowMs: base,
      localDateKey: day1,
      rng: () => 0,
    });
    expect(chromeLaunch.shouldGreet).toBe(true);
    expect(chromeLaunch.text).toBeTruthy();

    // Greeting finishes cleanly
    m.transition({ type: "greeting_dismissed", nowMs: base + 1000, localDateKey: day1 });
    // Advance past dismiss cooldown (10 min)
    const afterCooldown = base + GREETING_COOLDOWN_MS + 5_000;

    // 2. Non-launch lifecycle events (Scenarios 2-6, 9-10) must NEVER greet!
    const nonLaunchTypes: LifecycleEventKind[] = [
      "window_created",
      "window_activated",
      "window_deactivated",
      "foreground_changed",
      "monitor_changed",
      "window_moved",
      "window_minimized",
      "window_restored",
      "window_destroyed",
      "process_exited",
      "display_topology_changed",
    ];
    for (const eventType of nonLaunchTypes) {
      const dec = m.evaluateLifecycleEvent({
        eventType,
        appId: "chrome",
        displayName: "Google Chrome",
        category: "research",
        processInstanceId: "chrome:100:999000",
        nowMs: afterCooldown + 1000,
        localDateKey: day1,
      });
      expect(dec.shouldGreet).toBe(false);
    }

    // 3. Switch to already-running VS Code on Monitor 2 and back to Chrome -> silent!
    expect(
      m.evaluateLifecycleEvent({
        eventType: "foreground_changed",
        appId: "vscode",
        displayName: "Visual Studio Code",
        category: "development",
        processInstanceId: "vscode:200:500000",
        nowMs: afterCooldown + 2000,
        localDateKey: day1,
      }).shouldGreet,
    ).toBe(false);
    expect(
      m.evaluateLifecycleEvent({
        eventType: "window_activated",
        appId: "chrome",
        displayName: "Google Chrome",
        category: "research",
        processInstanceId: "chrome:100:999000",
        nowMs: afterCooldown + 3000,
        localDateKey: day1,
      }).shouldGreet,
    ).toBe(false);

    // 4. Launch Spotify (new category, after dismiss & global cooldown) -> allowed once
    const spotify = m.evaluateLifecycleEvent({
      eventType: "process_started",
      appId: "spotify",
      displayName: "Spotify",
      category: "media",
      processInstanceId: "spotify:300:1600000",
      appSessionId: "sess_spotify_1",
      nowMs: afterCooldown + GLOBAL_GREETING_COOLDOWN_MS + 10_000,
      localDateKey: day1,
      rng: () => 0.3,
    });
    expect(spotify.shouldGreet).toBe(true);
    expect(spotify.text).not.toBe(chromeLaunch.text);
  });

  it("enforces global cooldown, per-category cooldown, per-app cooldown, PID reuse, and hourly cap", () => {
    const m = new GreetingStateMachine(day1);
    let t = 10_000_000;

    // App 1 (development) greets
    const d1 = m.evaluateLifecycleEvent({
      eventType: "process_started",
      appId: "vscode",
      displayName: "Visual Studio Code",
      category: "development",
      processInstanceId: "vscode:1:100",
      nowMs: t,
      localDateKey: day1,
    });
    expect(d1.shouldGreet).toBe(true);
    // Simulate bubble ending naturally (no dismiss cooldown)
    m.transition({ type: "greeting_ended", nowMs: t + 4000, localDateKey: day1 });

    // Global cooldown blocks immediate second app launch
    const dGlobal = m.evaluateLifecycleEvent({
      eventType: "process_started",
      appId: "spotify",
      displayName: "Spotify",
      category: "media",
      processInstanceId: "spotify:2:200",
      nowMs: t + 10_000,
      localDateKey: day1,
    });
    expect(dGlobal.shouldGreet).toBe(false);
    expect(dGlobal.reason).toBe("global_cooldown_active");

    // Category cooldown blocks another development app before 15m
    const dCat = m.evaluateLifecycleEvent({
      eventType: "process_started",
      appId: "idea",
      displayName: "IntelliJ IDEA",
      category: "development",
      processInstanceId: "idea:3:300",
      nowMs: t + GLOBAL_GREETING_COOLDOWN_MS + 5_000,
      localDateKey: day1,
    });
    expect(dCat.shouldGreet).toBe(false);
    expect(dCat.reason).toBe("per_category_cooldown_active");

    // Fill hourly cap across distinct categories
    const cats = [
      { id: "spotify", cat: "media" },
      { id: "figma", cat: "creative" },
      { id: "slack", cat: "communication" },
      { id: "notion", cat: "productivity" },
    ];
    for (let i = 0; i < MAX_GREETINGS_PER_HOUR; i++) {
      t += GLOBAL_GREETING_COOLDOWN_MS + 10_000;
      const c = cats[i];
      const dec = m.evaluateLifecycleEvent({
        eventType: "process_started",
        appId: c.id,
        displayName: c.id,
        category: c.cat,
        processInstanceId: `${c.id}:${10 + i}:${t}`,
        nowMs: t,
        localDateKey: day1,
      });
      m.transition({ type: "greeting_ended", nowMs: t + 4000, localDateKey: day1 });
      if (i < MAX_GREETINGS_PER_HOUR - 1) {
        expect(dec.shouldGreet).toBe(true);
      } else {
        expect(dec.shouldGreet).toBe(false);
        expect(dec.reason).toBe("hourly_frequency_cap");
      }
    }

    // PID-reused VS Code restart > 45m later with new creation time IS eligible again
    const later = t + PER_APP_COOLDOWN_MS + PER_CATEGORY_COOLDOWN_MS + 10 * 60_000;
    const restarted = m.evaluateLifecycleEvent({
      eventType: "process_started",
      appId: "vscode",
      displayName: "Visual Studio Code",
      category: "development",
      processInstanceId: "vscode:1:99999999",
      nowMs: later,
      localDateKey: day1,
    });
    expect(restarted.shouldGreet).toBe(true);
    m.transition({ type: "greeting_ended", nowMs: later + 4000, localDateKey: day1 });

    // Long-running active duration (> 5m) & system category & Friday self must stay silent
    expect(
      m.evaluateLifecycleEvent({
        eventType: "process_started",
        appId: "slack",
        displayName: "Slack",
        category: "communication",
        processInstanceId: "slack:77:10",
        activeDurationMs: 10 * 60_000,
        nowMs: later + PER_APP_COOLDOWN_MS,
        localDateKey: day1,
      }).shouldGreet,
    ).toBe(false);
    expect(
      m.evaluateLifecycleEvent({
        eventType: "process_started",
        appId: "taskmgr",
        displayName: "Task Manager",
        category: "system",
        processInstanceId: "taskmgr:88:10",
        nowMs: later + PER_APP_COOLDOWN_MS,
        localDateKey: day1,
      }).shouldGreet,
    ).toBe(false);
    expect(
      m.evaluateLifecycleEvent({
        eventType: "process_started",
        appId: "friday",
        displayName: "Friday Desktop",
        category: "productivity",
        processInstanceId: "friday:99:10",
        isFridaySelf: true,
        nowMs: later + PER_APP_COOLDOWN_MS,
        localDateKey: day1,
      }).shouldGreet,
    ).toBe(false);
  });

  it("persists cooldowns and greeted process instances across restarts (Scenario 12)", () => {
    const m1 = new GreetingStateMachine(day1, { persist: true });
    const now = 50_000_000;
    const first = m1.evaluateLifecycleEvent({
      eventType: "process_started",
      appId: "chrome",
      displayName: "Google Chrome",
      category: "research",
      processInstanceId: "chrome:555:49999000",
      appSessionId: "sess_persist_1",
      nowMs: now,
      localDateKey: day1,
    });
    expect(first.shouldGreet).toBe(true);

    // Reload fresh GreetingStateMachine from persisted localStorage
    const m2 = new GreetingStateMachine("", { persist: true });
    const afterRestartSameProc = m2.evaluateLifecycleEvent({
      eventType: "process_started",
      appId: "chrome",
      displayName: "Google Chrome",
      category: "research",
      processInstanceId: "chrome:555:49999000",
      appSessionId: "sess_persist_1",
      nowMs: now + PER_APP_COOLDOWN_MS + 60_000,
      localDateKey: day1,
    });
    expect(afterRestartSameProc.shouldGreet).toBe(false);
    expect(afterRestartSameProc.reason).toBe("process_already_greeted");
  });

  it("formats local YYYY-MM-DD key without UTC drift", () => {
    expect(getLocalDateKey(new Date(2026, 11, 24, 1, 5, 0))).toBe("2026-12-24");
  });
});
