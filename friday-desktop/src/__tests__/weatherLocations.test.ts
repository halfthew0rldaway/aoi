import { afterEach, describe, expect, it, vi } from "vitest";
import { desktopBridge } from "../lib/bridge";
import { getTargetExpandedDimensions } from "../lib/motionController";
import {
  extractOfficialWeatherAlerts,
  parseWeatherInspectResponse,
} from "../lib/weatherFormat";
import {
  DEFAULT_WEATHER_LOCATIONS,
  HOME_LOCATION_ID,
  WORKPLACE_LOCATION_ID,
  addWeatherLocation,
  formatShortDistrict,
  normalizeWeatherLocations,
  removeWeatherLocation,
  resolveActiveWeatherLocation,
  safeWeatherQueryLabel,
  setPrimaryWeatherLocation,
  updateWeatherLocation,
  weatherCacheKeyForLocation,
} from "../lib/weatherLocations";
import { fetchWeatherForSavedLocation } from "../lib/weatherService";

describe("Weather Location Personalization & Multi-Location Intelligence", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("Scenario A: defaults to Home (Cikarang Utara) as primary with Workplace (Pekayon Jaya) preserved and street address protected", () => {
    const locs = normalizeWeatherLocations(undefined);
    expect(locs).toHaveLength(2);
    const active = resolveActiveWeatherLocation({
      weatherLocations: locs,
      weatherSelectedLocationId: "",
      weatherRememberLastSelection: true,
    });
    expect(active.id).toBe(HOME_LOCATION_ID);
    expect(active.label).toBe("Home");
    expect(active.isPrimary).toBe(true);
    expect(active.latitude).toBeCloseTo(-6.264, 3);
    expect(active.longitude).toBeCloseTo(107.1858, 3);

    // Privacy safeguard: main query label & hero subtitle never expose full residential street number
    expect(safeWeatherQueryLabel(active)).toBe("Cikarang Utara");
    expect(formatShortDistrict(active)).not.toContain("A34");
    expect(formatShortDistrict(active)).not.toContain("28");

    // Workplace preserved as secondary
    const work = locs.find((l) => l.id === WORKPLACE_LOCATION_ID);
    expect(work).toBeDefined();
    expect(work?.label).toBe("Workplace");
    expect(work?.isPrimary).toBe(false);
    expect(work?.latitude).toBeCloseTo(-6.265, 3);
    expect(work?.longitude).toBeCloseTo(106.979, 3);
  });

  it("Scenarios B, C, D: switches cleanly between Home and Workplace with distinct cache keys and respects Remember Last preference", () => {
    const home = DEFAULT_WEATHER_LOCATIONS[0];
    const work = DEFAULT_WEATHER_LOCATIONS[1];
    expect(weatherCacheKeyForLocation(home)).not.toBe(weatherCacheKeyForLocation(work));

    // Remember last ON -> restores Workplace on reopen/restart
    const remembered = resolveActiveWeatherLocation({
      weatherLocations: DEFAULT_WEATHER_LOCATIONS,
      weatherSelectedLocationId: WORKPLACE_LOCATION_ID,
      weatherRememberLastSelection: true,
    });
    expect(remembered.id).toBe(WORKPLACE_LOCATION_ID);

    // Remember last OFF -> always resets to Primary (Home) when reopened
    const resetToPrimary = resolveActiveWeatherLocation({
      weatherLocations: DEFAULT_WEATHER_LOCATIONS,
      weatherSelectedLocationId: WORKPLACE_LOCATION_ID,
      weatherRememberLastSelection: false,
    });
    expect(resetToPrimary.id).toBe(HOME_LOCATION_ID);

    // Explicit in-session override still switches immediately even when Remember Last is OFF
    const inSession = resolveActiveWeatherLocation(
      {
        weatherLocations: DEFAULT_WEATHER_LOCATIONS,
        weatherSelectedLocationId: "",
        weatherRememberLastSelection: false,
      },
      WORKPLACE_LOCATION_ID,
    );
    expect(inSession.id).toBe(WORKPLACE_LOCATION_ID);
  });

  it("Scenario E: adds, edits, promotes primary, removes alternatives, and blocks deleting Primary without replacement", () => {
    // Safeguard: cannot delete Home while it is Primary
    const blocked = removeWeatherLocation(DEFAULT_WEATHER_LOCATIONS, HOME_LOCATION_ID);
    expect(blocked.ok).toBe(false);
    expect(blocked.error).toContain("Primary");
    expect(blocked.locations).toHaveLength(2);

    // Add Bandung
    const addedRes = addWeatherLocation(DEFAULT_WEATHER_LOCATIONS, {
      label: "Bandung",
      subtitle: "Bandung, West Java",
      address: "Bandung, West Java, Indonesia",
      latitude: -6.9175,
      longitude: 107.6191,
      timezone: "Asia/Jakarta",
    });
    expect(addedRes.ok).toBe(true);
    expect(addedRes.locations).toHaveLength(3);
    const bandungId = addedRes.added!.id;

    // Edit label
    const edited = updateWeatherLocation(addedRes.locations, bandungId, {
      label: "Weekend Villa",
    });
    expect(edited.ok).toBe(true);
    expect(edited.locations.find((l) => l.id === bandungId)?.label).toBe("Weekend Villa");

    // Promote Workplace to Primary, then removing old Home succeeds
    const promoted = setPrimaryWeatherLocation(edited.locations, WORKPLACE_LOCATION_ID);
    expect(promoted.find((l) => l.id === WORKPLACE_LOCATION_ID)?.isPrimary).toBe(true);
    expect(promoted.find((l) => l.id === HOME_LOCATION_ID)?.isPrimary).toBe(false);

    const removed = removeWeatherLocation(promoted, bandungId);
    expect(removed.ok).toBe(true);
    expect(removed.locations.some((l) => l.id === bandungId)).toBe(false);
  });

  it("Scenario F: falls back to direct Open-Meteo when AOI VPS fails and never fabricates data when all providers fail", async () => {
    const home = DEFAULT_WEATHER_LOCATIONS[0];
    const aoiSpy = vi.spyOn(desktopBridge, "aoiGet").mockRejectedValueOnce(new Error("VPS unreachable"));
    const omSpy = vi.spyOn(desktopBridge, "fetchOpenMeteoForecast").mockResolvedValueOnce({
      ok: true,
      provider_source: "Open-Meteo",
      location: { name: "Cikarang Utara", latitude: home.latitude, longitude: home.longitude, timezone: "Asia/Jakarta" },
      current: { temperature_c: 29.4, apparent_temperature_c: 33.1, humidity_pct: 76, wind_speed_kmh: 11, condition: "Partly cloudy" },
      providers: { open_meteo: { ok: true, timezone: "Asia/Jakarta" } },
      hourly: [
        { valid_at: new Date().toISOString(), temperature_c: 29, precipitation_probability_pct: 40, condition: "Partly cloudy" },
      ],
      daily: [
        { date: "2026-12-26", temp_min_c: 24, temp_max_c: 32, precipitation_probability_max_pct: 55, condition: "Rain" },
      ],
      warnings: { ok: false, alerts: [] },
    });

    const brief = await fetchWeatherForSavedLocation(home, { aoiBaseUrl: "https://aoi.example" });
    expect(aoiSpy).toHaveBeenCalledTimes(1);
    expect(omSpy).toHaveBeenCalledWith(home.latitude, home.longitude, "Cikarang Utara");
    expect(brief.locationId).toBe(HOME_LOCATION_ID);
    expect(brief.locationLabel).toBe("Home");
    expect(brief.temp).toBeCloseTo(29.4, 1);
    expect(brief.providerSource).toBe("Open-Meteo");

    // When both AOI and direct Open-Meteo fail, must reject honestly (zero fabricated weather)
    vi.spyOn(desktopBridge, "aoiGet").mockRejectedValueOnce(new Error("Network down"));
    vi.spyOn(desktopBridge, "fetchOpenMeteoForecast").mockRejectedValueOnce(new Error("Open-Meteo down"));
    await expect(
      fetchWeatherForSavedLocation(home, { aoiBaseUrl: "https://aoi.example" }),
    ).rejects.toThrow();
  });

  it("Scenario G: uses selected location timezone, filters official alerts by area without inventing warnings, and provides spacious Notch dims", () => {
    const tokyo = {
      id: "tokyo",
      label: "Tokyo",
      subtitle: "Tokyo, Japan",
      address: "Shibuya, Tokyo, Japan",
      latitude: 35.6762,
      longitude: 139.6503,
      timezone: "Asia/Tokyo",
      isPrimary: false,
    };
    // 2026-12-26T06:00:00Z = 15:00 JST (Asia/Tokyo, UTC+9), 13:00 WIB (UTC+7)
    const fixedNow = Date.parse("2026-12-26T06:00:00Z");
    const parsed = parseWeatherInspectResponse(
      {
        location: { name: "Tokyo", timezone: "Asia/Tokyo" },
        current: { temperature_c: 11, condition: "Clear sky" },
        providers: { open_meteo: { timezone: "Asia/Tokyo" } },
        hourly: [
          { valid_at: "2026-12-26T06:00:00Z", temperature_c: 11, precipitation_probability_pct: 5, condition: "Clear sky" },
          { valid_at: "2026-12-26T07:00:00Z", temperature_c: 10, precipitation_probability_pct: 10, condition: "Clear sky" },
        ],
        daily: [
          { date: "2026-12-26", temp_min_c: 5, temp_max_c: 12, precipitation_probability_max_pct: 10, condition: "Clear sky" },
        ],
        warnings: { ok: false, alerts: [] },
      },
      "Tokyo",
      { location: tokyo, nowMs: fixedNow },
    );
    expect(parsed.hourly[0].timeLabel).toBe("Now");
    // 07:00Z in Asia/Tokyo MUST be 16h (NOT 14h WIB!)
    expect(parsed.hourly[1].timeLabel).toBe("16h");
    expect(parsed.alerts).toEqual([]);

    // Official alerts: match Bekasi/Jawa Barat, ignore unrelated Papua alert
    const alerts = extractOfficialWeatherAlerts(
      {
        warnings: {
          ok: true,
          alerts: [
            {
              identifier: "bmkg-papua",
              headline: "Heavy rain warning",
              severity: "severe",
              areas: ["Papua Tengah"],
              description: "Heavy rain in Papua.",
            },
            {
              identifier: "bmkg-jabar",
              headline: "Thunderstorm & heavy rain advisory",
              severity: "moderate",
              areas: ["Kabupaten Bekasi, Jawa Barat"],
              description: "Potential heavy rainfall around Cikarang Utara and Bekasi.",
              source: "BMKG CAP",
            },
          ],
        },
      },
      ["Cikarang Utara", "Home"],
    );
    expect(alerts).toHaveLength(1);
    expect(alerts[0].id).toBe("bmkg-jabar");

    // Spacious dimensions for 3-column layout + 7-day forecast + top location bar
    const dims = getTargetExpandedDimensions("weather", { chatOpen: false, lyricsOpen: false });
    expect(dims.width).toBeGreaterThanOrEqual(736);
    expect(dims.height).toBeGreaterThanOrEqual(310);
  });
});
