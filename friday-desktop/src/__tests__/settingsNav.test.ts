import { describe, expect, it } from "vitest";
import {
  resolveSettingsTarget,
  searchSettings,
  SETTINGS_CATEGORIES,
  SETTINGS_SEARCH_INDEX,
} from "../lib/settingsNav";

describe("Settings Information Architecture & Search", () => {
  it("defines 9 calm primary categories with unique ids", () => {
    const ids = SETTINGS_CATEGORIES.map((c) => c.id);
    expect(ids.length).toBe(9);
    expect(new Set(ids).size).toBe(ids.length);
  });

  it("maps legacy deep-link section ids to canonical category and sub-tab", () => {
    expect(resolveSettingsTarget("gamemode")).toEqual({ category: "modes" });
    expect(resolveSettingsTarget("display")).toEqual({ category: "general", subTab: "display" });
    expect(resolveSettingsTarget("music")).toEqual({ category: "appearance", subTab: "hud" });
    expect(resolveSettingsTarget("sound")).toEqual({ category: "system", subTab: "aoi" });
    expect(resolveSettingsTarget("voice")).toEqual({ category: "system", subTab: "voice" });
    expect(resolveSettingsTarget("activity")).toEqual({ category: "activity", subTab: "overview" });
    expect(resolveSettingsTarget("mascot")).toEqual({ category: "mascot", subTab: "style" });
    expect(resolveSettingsTarget("todo")).toEqual({ category: "notifications", subTab: "todo" });
    expect(resolveSettingsTarget("privacy")).toEqual({ category: "privacy" });
    expect(resolveSettingsTarget("unknown-id")).toBeNull();
  });

  it("searches settings across labels, descriptions, and keywords", () => {
    expect(searchSettings("")).toEqual([]);
    const lockHits = searchSettings("click through");
    expect(lockHits.some((h) => h.id === "modes-lock")).toBe(true);

    const breakHits = searchSettings("quiet hours");
    expect(breakHits.some((h) => h.category === "mascot" && h.subTab === "reminders")).toBe(true);

    const mapHits = searchSettings("mapping");
    expect(mapHits.some((h) => h.category === "activity" && h.subTab === "mappings")).toBe(true);

    // Every indexed entry points to a real category and valid sub-tab when present
    for (const entry of SETTINGS_SEARCH_INDEX) {
      const cat = SETTINGS_CATEGORIES.find((c) => c.id === entry.category);
      expect(cat).toBeDefined();
      if (entry.subTab) {
        expect(cat!.subTabs.some((s) => s.id === entry.subTab)).toBe(true);
      }
    }
  });
});
