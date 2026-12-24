import { describe, expect, it } from "vitest";
import { DEFAULT_SETTINGS } from "../lib/bridge";
import {
  buildTypingSteps,
  isQuietHours,
  MascotEngine,
  resolveTimeOfDayWelcomeEvent,
  shouldTriggerWelcome,
} from "../lib/mascotEngine";

describe("MascotEngine & Welcome Intelligence", () => {
  it("resolves time-of-day and first-launch welcome events", () => {
    expect(resolveTimeOfDayWelcomeEvent(new Date("2026-12-24T08:00:00"), true)).toBe("welcome.first_launch");
    expect(resolveTimeOfDayWelcomeEvent(new Date("2026-12-24T08:00:00"), false)).toBe("welcome.morning");
    expect(resolveTimeOfDayWelcomeEvent(new Date("2026-12-24T14:00:00"), false)).toBe("welcome.afternoon");
    expect(resolveTimeOfDayWelcomeEvent(new Date("2026-12-24T19:00:00"), false)).toBe("welcome.evening");
    expect(resolveTimeOfDayWelcomeEvent(new Date("2026-12-24T23:30:00"), false)).toBe("welcome.night");
  });

  it("handles overnight and same-day quiet hours accurately", () => {
    expect(isQuietHours(new Date("2026-12-24T23:15:00"), true, 23, 7)).toBe(true);
    expect(isQuietHours(new Date("2026-12-24T06:59:00"), true, 23, 7)).toBe(true);
    expect(isQuietHours(new Date("2026-12-24T07:00:00"), true, 23, 7)).toBe(false);
    expect(isQuietHours(new Date("2026-12-24T14:00:00"), true, 13, 15)).toBe(true);
    expect(isQuietHours(new Date("2026-12-24T23:15:00"), false, 23, 7)).toBe(false);
  });

  it("gates startup welcome on duplicate, disabled, hidden, locked, fullscreen, and quiet hours", () => {
    const day = new Date("2026-12-24T10:00:00");
    expect(
      shouldTriggerWelcome({ settings: DEFAULT_SETTINGS, alreadyShown: false, isFullscreenOrGame: false, isLocked: false, now: day }),
    ).toBe(true);
    expect(
      shouldTriggerWelcome({ settings: DEFAULT_SETTINGS, alreadyShown: true, isFullscreenOrGame: false, isLocked: false, now: day }),
    ).toBe(false);
    expect(
      shouldTriggerWelcome({ settings: { ...DEFAULT_SETTINGS, mascotWelcomeEnabled: false }, alreadyShown: false, isFullscreenOrGame: false, isLocked: false, now: day }),
    ).toBe(false);
    expect(
      shouldTriggerWelcome({ settings: { ...DEFAULT_SETTINGS, mascotVisibility: "hidden" }, alreadyShown: false, isFullscreenOrGame: false, isLocked: false, now: day }),
    ).toBe(false);
    expect(
      shouldTriggerWelcome({ settings: DEFAULT_SETTINGS, alreadyShown: false, isFullscreenOrGame: true, isLocked: false, now: day }),
    ).toBe(false);
    expect(
      shouldTriggerWelcome({ settings: DEFAULT_SETTINGS, alreadyShown: false, isFullscreenOrGame: false, isLocked: true, now: day }),
    ).toBe(false);
    expect(
      shouldTriggerWelcome({
        settings: { ...DEFAULT_SETTINGS, mascotQuietHoursEnabled: true, mascotQuietStartHour: 23, mascotQuietEndHour: 7 },
        alreadyShown: false,
        isFullscreenOrGame: false,
        isLocked: false,
        now: new Date("2026-12-24T01:00:00"),
      }),
    ).toBe(false);
  });

  it("varies message tone by personality without immediate repeats and honors custom greetings", () => {
    const engine = new MascotEngine();
    const calm1 = engine.pickVariant("welcome.morning", "calm", false);
    const calm2 = engine.pickVariant("welcome.morning", "calm", false);
    expect(calm1).not.toBe(calm2);

    const playful = engine.buildMessage("app.game_launch", { ...DEFAULT_SETTINGS, mascotPersonality: "playful" }, { appName: "VALORANT" }, {}, 1000);
    expect(playful?.text).toContain("VALORANT");

    const custom = engine.buildMessage(
      "welcome.morning",
      { ...DEFAULT_SETTINGS, mascotWelcomeCustomGreeting: "Ready to ship?" },
      {},
      {},
      5000,
    );
    expect(custom?.text).toBe("Ready to ship?");
  });

  it("builds punctuation-aware typing steps and bypasses animation when instant or reduced motion", () => {
    const instant = buildTypingSteps("Hey, welcome back!", "instant", "normal", false);
    expect(instant).toEqual([{ text: "Hey, welcome back!", delayMs: 0 }]);

    const reduced = buildTypingSteps("Hey, welcome back!", "animated", "normal", true);
    expect(reduced).toEqual([{ text: "Hey, welcome back!", delayMs: 0 }]);

    const animated = buildTypingSteps("Hey, welcome back. Ready?", "animated", "normal", false);
    expect(animated.length).toBeGreaterThan(3);
    expect(animated[animated.length - 1].text).toBe("Hey, welcome back. Ready?");
    expect(animated[animated.length - 1].delayMs).toBe(0);

    const longText = "One sentence here that keeps going for quite a bit. ".repeat(4).trim();
    const chunked = buildTypingSteps(longText, "animated", "normal", false);
    expect(chunked.length).toBeLessThanOrEqual(6);
    expect(chunked[chunked.length - 1].text).toBe(longText);
  });

  it("deduplicates identical events, preempts lower priority, and drops expired queue entries", () => {
    const engine = new MascotEngine();
    const now = 100_000;
    const low = engine.buildMessage("app.focus_launch", DEFAULT_SETTINGS, { appName: "VS Code" }, {}, now)!;
    const urgent = engine.buildMessage("system.resource_warn", DEFAULT_SETTINGS, { detail: "GPU 90°C" }, {}, now + 10)!;
    const r1 = engine.enqueue(low, now);
    expect(r1.active?.id).toBe(low.id);

    const r2 = engine.enqueue(urgent, now + 10);
    expect(r2.preempted).toBe(true);
    expect(r2.active?.id).toBe(urgent.id);

    // Urgent alert is always instant
    expect(urgent.instant).toBe(true);

    // Same event is deduplicated
    const dup = engine.buildMessage("system.resource_warn", DEFAULT_SETTINGS, { detail: "GPU 91°C" }, { text: "GPU 91°C" }, now + 20)!;
    expect(engine.enqueue(dup, now + 20).active?.id).toBe(urgent.id);

    expect(engine.dismissActive(now + 100)).toBeNull();
  });
});
