import { describe, expect, it } from "vitest";

import {
  clampLatitude,
  colorForLayer,
  computeGridSpacingSq,
  getRainViewerMaxZoom,
  interpolateGridPoint,
  isLayerOverzoomed,
  normalizeLongitude,
} from "@/components/weather/weatherField";
import type { WeatherGridPoint } from "@/types/nexus";

describe("weatherField — Geographic Integrity, Zoom Limits & Layer Color Calibration", () => {
  it("enforces RainViewer maxzoom limits (z7 radar, z6 satellite IR) and detects overzoom honestly", () => {
    expect(getRainViewerMaxZoom("radar")).toBe(7);
    expect(getRainViewerMaxZoom("clouds")).toBe(6);
    expect(isLayerOverzoomed("radar", 7)).toBe(false);
    expect(isLayerOverzoomed("radar", 9.5)).toBe(true);
    expect(isLayerOverzoomed("clouds", 6.8)).toBe(true);
    expect(isLayerOverzoomed("temperature", 12)).toBe(false);
  });

  it("normalizes antimeridian longitudes and clamps Mercator latitudes safely", () => {
    expect(normalizeLongitude(185)).toBe(-175);
    expect(normalizeLongitude(-185)).toBe(175);
    expect(clampLatitude(95)).toBe(85);
    expect(clampLatitude(-92)).toBe(-85);
  });

  it("preserves local city-scale thermal gradients, meteorological wind vectors, and null missing-data honesty", () => {
    const bekasiGrid: WeatherGridPoint[] = [
      {
        lat: -6.2,
        lon: 106.8,
        temperature_c: 29.5,
        apparent_temperature_c: 32.0,
        precipitation_mm: null,
        precipitation_probability_pct: null,
        cloud_cover_pct: 40,
        pressure_msl_hpa: 1010,
        humidity_pct: 72,
        uv_index: 6,
        wind_speed_kmh: 18,
        wind_gusts_kmh: 24,
        wind_direction_deg: 270, // West wind blowing east (+U)
        visibility_m: 10000,
      },
      {
        lat: -6.4,
        lon: 107.0,
        temperature_c: 24.0,
        apparent_temperature_c: 26.0,
        precipitation_mm: null,
        precipitation_probability_pct: null,
        cloud_cover_pct: 80,
        pressure_msl_hpa: 1012,
        humidity_pct: 88,
        uv_index: 2,
        wind_speed_kmh: 14,
        wind_gusts_kmh: 20,
        wind_direction_deg: 270,
        visibility_m: 8000,
      },
    ];
    const spacingSq = computeGridSpacingSq(bekasiGrid);
    const northSample = interpolateGridPoint(bekasiGrid, -6.2, 106.8, spacingSq);
    const southSample = interpolateGridPoint(bekasiGrid, -6.4, 107.0, spacingSq);

    // Sharp local gradient preserved (not smeared into a flat average!)
    expect(northSample.temp).toBeGreaterThan(28.5);
    expect(southSample.temp).toBeLessThan(25.0);
    // Missing precipitation stays null (NEVER fabricated as 0 mm/h)
    expect(northSample.precip).toBeNull();
    // 270° wind blows eastward (positive U, ~0 V)
    expect(northSample.windU).toBeGreaterThan(10);
    expect(Math.abs(northSample.windV)).toBeLessThan(1);
  });

  it("calibrates layer colors cleanly without flat green tropical temperature washes or opaque dry rain blocks", () => {
    // Trace rainfall (<0.1 mm/h) and nighttime UV (<0.5) are fully transparent
    expect(colorForLayer("precipitation", 0.02)[3]).toBe(0);
    expect(colorForLayer("uv", 0.1)[3]).toBe(0);
    expect(colorForLayer("clouds", 3)[3]).toBe(0);

    // Tropical 29°C temperature should be warm amber/orange (R > G > B), NOT green!
    const [r, g, b, a] = colorForLayer("temperature", 29);
    expect(r).toBeGreaterThan(g);
    expect(r).toBeGreaterThan(b);
    expect(a).toBeGreaterThan(60);
    expect(a).toBeLessThan(120);
  });
});
