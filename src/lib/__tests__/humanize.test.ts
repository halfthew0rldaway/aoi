import { describe, expect, it } from "vitest";
import {
  extractHealthBaseline,
  formatShortTimestamp,
  humanizeJourneyType,
  humanizeSlug,
  parseMoodDisplay,
  stripEmojis,
} from "@/lib/humanize";

describe("humanize utilities", () => {
  it("strips emojis completely from mood and arbitrary strings while preserving arrows", () => {
    expect(stripEmojis("⚡ Tactical & Hyper-Sharp (Executive Engineer)")).toBe(
      "Tactical & Hyper-Sharp (Executive Engineer)",
    );
    expect(stripEmojis("🟢 Protocol Normal 🚀")).toBe("Protocol Normal");
    expect(stripEmojis("Pekayon ↔ Cikarang 06:30–17:30 ⚡")).toBe(
      "Pekayon ↔ Cikarang 06:30–17:30",
    );
  });

  it("parses mood display into clean title, role, level, and counts", () => {
    const parsed = parseMoodDisplay({
      updated_at: "2026-11-25 14:43:48 WIB",
      mood_key: "tactical_sharp",
      mood_name: "⚡ Tactical & Hyper-Sharp (Executive Engineer)",
      vibe: "Crisp and sharp.",
      intelligence_index: "Lv.206 (20 Procedural Skills, 3 FTS5 Learned Rules)",
    });

    expect(parsed.title).toBe("Tactical & Hyper-Sharp");
    expect(parsed.role).toBe("Executive Engineer");
    expect(parsed.level).toBe("Lv.206");
    expect(parsed.skillsCount).toBe(20);
    expect(parsed.rulesCount).toBe(3);
    expect(parsed.compactSummary).toBe("20 skills, 3 rules");
  });

  it("humanizes journey types, slugs, timestamps, and health baseline", () => {
    expect(humanizeJourneyType("skill_created")).toEqual({
      label: "Skill Created",
      tone: "info",
    });
    expect(humanizeJourneyType("rule_learned")).toEqual({
      label: "Rule Learned",
      tone: "success",
    });
    expect(humanizeSlug("weight_loss_and_health")).toBe("Weight Loss & Health");
    expect(formatShortTimestamp("2026-11-24 09:13:42 WIB")).toBe("Nov 24, 09:13");

    const health = extractHealthBaseline({
      height_cm: 166,
      weight_kg: 98,
      target: "weight_loss_and_health",
    });
    expect(health?.heightCm).toBe(166);
    expect(health?.weightKg).toBe(98);
    expect(health?.targetLabel).toBe("Weight Loss & Health");
    expect(health?.bmi).toBeCloseTo(35.6, 1);
  });
});
