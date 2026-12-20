import { describe, expect, it } from "vitest";
import { isCategoryEnabled, SoundManager } from "../lib/sfx";

describe("Centralized SoundManager", () => {
  it("respects master soundEnabled and per-category toggles", () => {
    expect(isCategoryEnabled("ui", { soundEnabled: false, soundUi: true })).toBe(false);
    expect(isCategoryEnabled("ui", { soundEnabled: true, soundUi: false })).toBe(false);
    expect(isCategoryEnabled("water", { soundEnabled: true, soundWater: true })).toBe(true);
    // Media track sound is opt-in (off by default)
    expect(isCategoryEnabled("media", { soundEnabled: true })).toBe(false);
    expect(isCategoryEnabled("media", { soundEnabled: true, soundMedia: true })).toBe(true);
  });

  it("enforces per-event cooldowns and burst suppression with priority override", () => {
    const sm = new SoundManager();
    const cfg = { soundEnabled: true, soundUi: true, soundWater: true };

    expect(sm.shouldPlay("island.expand", cfg, 1000)).toBe(true);
    // Same event within 320ms cooldown -> suppressed
    expect(sm.shouldPlay("island.expand", cfg, 1150)).toBe(false);
    // Lower/equal priority burst within 85ms -> suppressed
    expect(sm.shouldPlay("island.tab_switch", cfg, 1040)).toBe(false);
    // Higher priority event within 85ms -> allowed!
    expect(sm.shouldPlay("water.goal", cfg, 1045)).toBe(true);
    // After cooldown expires -> allowed again
    expect(sm.shouldPlay("island.expand", cfg, 1500)).toBe(true);
  });
});
