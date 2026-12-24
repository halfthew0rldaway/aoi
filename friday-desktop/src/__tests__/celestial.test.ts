import { describe, expect, it } from "vitest";
import {
  buildArcPath,
  buildBelowHorizonFillPaths,
  buildMoonPhasePath,
  CELESTIAL_VIEWBOX,
  computeCelestialState,
  computeMoonPhase,
  evalHorizonArc,
  PRAYER_SCHEDULE_WIB,
  shiftPrayerSchedule,
} from "../lib/celestial";

function at(h: number, m: number): Date {
  return new Date(2026, 11, 24, h, m, 0);
}

describe("celestial prayer sine-wave & lunar helpers", () => {
  it("preserves existing WIB schedule source and wraps shiftMin safely", () => {
    const base = shiftPrayerSchedule(0);
    expect(base.map((p) => `${p.name}:${p.time}`)).toEqual(
      PRAYER_SCHEDULE_WIB.map((p) => `${p.name}:${p.time}`),
    );
    const shifted = shiftPrayerSchedule(-10);
    expect(shifted[0].time).toBe("04:05");
    expect(shifted[4].time).toBe("19:09");
  });

  it("evaluates full 24h cosine horizon curve across troughs, crossings, and solar noon peak", () => {
    const { horizonY, amp } = CELESTIAL_VIEWBOX;
    expect(evalHorizonArc(0).y).toBeCloseTo(horizonY + amp, 1);
    expect(evalHorizonArc(0.25).y).toBeCloseTo(horizonY, 1);
    expect(evalHorizonArc(0.5).y).toBeCloseTo(horizonY - amp, 1);
    expect(evalHorizonArc(0.75).y).toBeCloseTo(horizonY, 1);
    expect(evalHorizonArc(1).y).toBeCloseTo(horizonY + amp, 1);
    expect(buildArcPath(0.6).startsWith("M ")).toBe(true);
    expect(buildArcPath(0)).toBe("");
  });

  it("generates below-horizon night trough fill paths and valid synodic moon phases", () => {
    expect(buildBelowHorizonFillPaths(0.18)).toHaveLength(1);
    expect(buildBelowHorizonFillPaths(0.5)).toHaveLength(1);
    expect(buildBelowHorizonFillPaths(0.9)).toHaveLength(2);

    const moon = computeMoonPhase(new Date(Date.UTC(2026, 11, 24, 14, 0, 0)));
    expect(moon.illuminationPct).toBeGreaterThanOrEqual(0);
    expect(moon.illuminationPct).toBeLessThanOrEqual(100);
    expect(buildMoonPhasePath(0.25).startsWith("M ")).toBe(true);
    expect(buildMoonPhasePath(0)).toBe("");
  });

  it("transitions phases accurately across dawn, midday, sunset, and night", () => {
    const dawn = computeCelestialState(at(5, 0), 0);
    expect(dawn.phase).toBe("dawn");
    expect(dawn.sunBelowHorizon).toBe(false);
    expect(dawn.next.name).toBe("Dzuhur");
    expect(dawn.currentName).toBe("Subuh");

    const midday = computeCelestialState(at(12, 15), 0);
    expect(midday.phase).toBe("midday");
    expect(midday.next.name).toBe("Ashar");

    const sunset = computeCelestialState(at(17, 45), 0);
    expect(sunset.phase).toBe("sunset");
    expect(sunset.next.name).toBe("Maghrib");

    const night = computeCelestialState(at(21, 30), 0);
    expect(night.phase).toBe("night");
    expect(night.isNight).toBe(true);
    expect(night.sunBelowHorizon).toBe(true);
    expect(night.next.name).toBe("Subuh");
    expect(night.currentName).toBe("Isya");
  });

  it("marks past, current, next, and upcoming prayer nodes cleanly", () => {
    const st = computeCelestialState(at(15, 30), 0);
    const byName = Object.fromEntries(st.nodes.map((n) => [n.name, n.status]));
    expect(byName.Subuh).toBe("past");
    expect(byName.Dzuhur).toBe("past");
    expect(byName.Ashar).toBe("current");
    expect(byName.Maghrib).toBe("next");
    expect(byName.Isya).toBe("upcoming");
  });
});
