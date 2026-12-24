import { describe, expect, it } from "vitest";
import {
  normalizeGreetingCategory,
  selectContextualGreeting,
  type GreetingCategory,
} from "../lib/greetingVariations";

const ALL_CATEGORIES: GreetingCategory[] = [
  "development",
  "communication",
  "research",
  "media",
  "productivity",
  "gaming",
  "creative",
  "system",
  "general",
];

const EMOJI_RE = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u;

describe("greetingVariations", () => {
  it("normalizes aliases across all 9 categories", () => {
    expect(normalizeGreetingCategory("coding")).toBe("development");
    expect(normalizeGreetingCategory("chat")).toBe("communication");
    expect(normalizeGreetingCategory("browser")).toBe("research");
    expect(normalizeGreetingCategory("music")).toBe("media");
    expect(normalizeGreetingCategory("docs")).toBe("productivity");
    expect(normalizeGreetingCategory("game")).toBe("gaming");
    expect(normalizeGreetingCategory("design")).toBe("creative");
    expect(normalizeGreetingCategory("utility")).toBe("system");
    expect(normalizeGreetingCategory("something_else")).toBe("general");
  });

  it("produces natural emoji-free phrases offline for every category", () => {
    for (const cat of ALL_CATEGORIES) {
      const text = selectContextualGreeting({
        category: cat,
        appDisplayName: "App",
        reason: "process_launch",
        rng: () => 0.25,
      });
      expect(text.length).toBeGreaterThan(8);
      expect(EMOJI_RE.test(text)).toBe(false);
    }
  });

  it("avoids repeating recent phrases when alternatives exist", () => {
    const recent: string[] = [];
    for (let i = 0; i < 6; i++) {
      const text = selectContextualGreeting({
        category: "development",
        reason: "process_launch",
        recentTexts: recent,
        rng: () => 0, // always try index 0 — exclusion ring must rotate!
      });
      expect(recent).not.toContain(text);
      recent.push(text);
    }
    expect(new Set(recent).size).toBe(6);
  });

  it("applies calm personality filtering and supports long_absence_return and daily_welcome", () => {
    const calmPick = selectContextualGreeting({
      category: "general",
      personality: "calm",
      reason: "process_launch",
      recentTexts: ["Hey, welcome back.", "There you are."],
      rng: () => 0,
    });
    expect(calmPick).not.toBe("What's next?");

    const absence = selectContextualGreeting({
      category: "research",
      reason: "long_absence_return",
      rng: () => 0.4,
    });
    expect(absence.length).toBeGreaterThan(8);

    const morning = selectContextualGreeting({
      category: "general",
      reason: "daily_welcome",
      hourOfDay: 8,
      rng: () => 0,
    });
    expect(morning.startsWith("Morning.")).toBe(true);

    const night = selectContextualGreeting({
      category: "general",
      reason: "daily_welcome",
      hourOfDay: 23,
      rng: () => 0,
    });
    expect(night.startsWith("Working late?")).toBe(true);
  });
});
