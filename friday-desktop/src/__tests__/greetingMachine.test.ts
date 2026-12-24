import { describe, expect, it } from "vitest";
import { getLocalDateKey, GreetingStateMachine } from "../lib/greetingMachine";

describe("GreetingStateMachine", () => {
  const day1 = "2026-12-24";
  const day2 = "2026-12-25";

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

  it("never greets when returning to Chrome, switching monitors, restoring, or switching tabs", () => {
    const m = new GreetingStateMachine(day1);
    m.transition({ type: "app_boot", nowMs: 1000, localDateKey: day1 });

    expect(m.transition({ type: "focus_change", appId: "chrome", category: "research", nowMs: 2000, localDateKey: day1 }).shouldGreet).toBe(false);
    expect(m.transition({ type: "focus_change", appId: "friday", isFridaySelf: true, nowMs: 3000, localDateKey: day1 }).shouldGreet).toBe(false);
    expect(m.transition({ type: "focus_change", appId: "chrome", category: "research", nowMs: 4000, localDateKey: day1 }).shouldGreet).toBe(false);
    expect(m.transition({ type: "focus_change", appId: "vscode", category: "development", nowMs: 5000, localDateKey: day1 }).shouldGreet).toBe(false);
    expect(m.transition({ type: "focus_change", appId: "chrome", category: "research", nowMs: 6000, localDateKey: day1 }).shouldGreet).toBe(false);
    expect(m.transition({ type: "window_move", appId: "chrome", nowMs: 7000, localDateKey: day1 }).shouldGreet).toBe(false);
    expect(m.transition({ type: "window_restore", appId: "chrome", nowMs: 8000, localDateKey: day1 }).shouldGreet).toBe(false);
    expect(m.transition({ type: "tab_switch", appId: "chrome", nowMs: 9000, localDateKey: day1 }).shouldGreet).toBe(false);
  });

  it("respects dismissal cooldown, hidden state, conversation lock, and explicit wave", () => {
    const m = new GreetingStateMachine(day1);
    m.transition({ type: "greeting_dismissed", nowMs: 10_000, localDateKey: day1 });
    expect(m.getState()).toBe("cooldown");
    expect(m.transition({ type: "app_boot", nowMs: 12_000, localDateKey: day2 }).shouldGreet).toBe(false);

    expect(m.transition({ type: "explicit_wave", nowMs: 13_000, localDateKey: day2 }).shouldGreet).toBe(true);
    expect(m.getState()).toBe("greeting_active");

    m.transition({ type: "conversation_start", nowMs: 14_000, localDateKey: day2 });
    expect(m.getState()).toBe("conversation_active");
    expect(m.transition({ type: "focus_change", appId: "vscode", category: "development", nowMs: 15_000, localDateKey: day2 }).shouldGreet).toBe(false);

    m.transition({ type: "hide", nowMs: 16_000, localDateKey: day2 });
    expect(m.getState()).toBe("temporarily_hidden");
    m.transition({ type: "show", nowMs: 17_000, localDateKey: day2 });
    expect(m.getState()).toBe("observing");
  });

  it("formats local YYYY-MM-DD key without UTC drift", () => {
    expect(getLocalDateKey(new Date(2026, 11, 24, 1, 5, 0))).toBe("2026-12-24");
  });
});
