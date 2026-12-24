import { describe, expect, it } from "vitest";
import { parseWeatherInspectResponse } from "../lib/weatherFormat";
import { classifyShelfTile, formatByteSize } from "../lib/shelfFormat";
import { computeNotchEdgeGlow } from "../lib/notchGlow";
import type { FridayNotificationEvent } from "../lib/notificationBus";

describe("parseWeatherInspectResponse", () => {
  it("extracts current metrics, next 6 hours, and multi-day lows/highs from providers.open_meteo", () => {
    const now = new Date("2026-12-24T15:10:00+07:00").getTime();
    const res = {
      ok: true,
      location: { name: "Bekasi" },
      providers: {
        open_meteo: {
          current: {
            temperature_c: 29.4,
            apparent_temperature_c: 33.1,
            humidity_pct: 74,
            wind_speed_kmh: 14.2,
            condition: "Partly cloudy",
          },
          hourly: [
            { valid_at: "2026-12-24T15:00:00+07:00", temperature_c: 29, precipitation_probability_pct: 10, condition: "Partly cloudy" },
            { valid_at: "2026-12-24T16:00:00+07:00", temperature_c: 28, precipitation_probability_pct: 20, condition: "Light rain" },
            { valid_at: "2026-12-24T17:00:00+07:00", temperature_c: 27, precipitation_probability_pct: 40, condition: "Rain" },
            { valid_at: "2026-12-24T18:00:00+07:00", temperature_c: 26, precipitation_probability_pct: 15, condition: "Cloudy" },
            { valid_at: "2026-12-24T19:00:00+07:00", temperature_c: 25, precipitation_probability_pct: 5, condition: "Clear" },
            { valid_at: "2026-12-24T20:00:00+07:00", temperature_c: 25, precipitation_probability_pct: 0, condition: "Clear" },
            { valid_at: "2026-12-25T10:00:00+07:00", temperature_c: 26, precipitation_probability_pct: 30, condition: "Cloudy" },
            { valid_at: "2026-12-25T14:00:00+07:00", temperature_c: 32, precipitation_probability_pct: 20, condition: "Sunny" },
          ],
        },
      },
    };
    const parsed = parseWeatherInspectResponse(res, "Pekayon", now);
    expect(parsed.loc).toBe("Bekasi");
    expect(parsed.temp).toBe(29.4);
    expect(parsed.feelsLike).toBe(33.1);
    expect(parsed.humidityPct).toBe(74);
    expect(parsed.windKmh).toBe(14.2);
    expect(parsed.hourly).toHaveLength(6);
    expect(parsed.hourly[0].timeLabel).toBe("15h");
    expect(parsed.hourly[1].rainProb).toBe(20);
    expect(parsed.daily).toHaveLength(2);
    expect(parsed.daily[0]).toMatchObject({ label: "Today", low: 25, high: 29, rainProb: 40 });
    expect(parsed.daily[1]).toMatchObject({ low: 26, high: 32 });
  });
});

describe("shelfFormat", () => {
  it("classifies file types and formats byte sizes cleanly", () => {
    expect(classifyShelfTile({ kind: "files", nameOrPreview: "brief.pdf" })).toMatchObject({
      badge: "PDF",
      group: "docs",
      isImage: false,
    });
    expect(classifyShelfTile({ kind: "files", nameOrPreview: "hero.jpg" })).toMatchObject({
      badge: "JPG",
      group: "images",
      isImage: true,
    });
    expect(classifyShelfTile({ kind: "text", category: "url", nameOrPreview: "https://aoihq.com" })).toMatchObject({
      badge: "URL",
      group: "urls",
    });
    expect(formatByteSize(184 * 1024)).toBe("184 KB");
    expect(formatByteSize(2.4 * 1024 * 1024)).toBe("2.4 MB");
  });
});

describe("computeNotchEdgeGlow", () => {
  const baseNotif = (patch: Partial<FridayNotificationEvent>): FridayNotificationEvent => ({
    id: "n1",
    source: "todo",
    category: "todo_deadline",
    title: "Standup",
    priority: "high",
    dedupKey: "k1",
    timestampMs: 1,
    durationMs: 3000,
    ...patch,
  });

  it("stays flat none when idle or expanded", () => {
    expect(
      computeNotchEdgeGlow({
        expanded: false,
        locked: false,
        voiceBusy: false,
        activeNotif: null,
        queuedNotifCount: 0,
        hudToast: null,
      }),
    ).toEqual({ tone: "none" });
    expect(
      computeNotchEdgeGlow({
        expanded: true,
        locked: false,
        voiceBusy: true,
        activeNotif: baseNotif({}),
        queuedNotifCount: 2,
        hudToast: null,
      }),
    ).toEqual({ tone: "none" });
  });

  it("glows amber for reminders, cyan for voice, and green for completions", () => {
    expect(
      computeNotchEdgeGlow({
        expanded: false,
        locked: false,
        voiceBusy: false,
        activeNotif: baseNotif({}),
        queuedNotifCount: 1,
        hudToast: null,
      }),
    ).toEqual({ tone: "attention", badge: "2 NEEDS YOU" });

    expect(
      computeNotchEdgeGlow({
        expanded: false,
        locked: false,
        voiceBusy: true,
        activeNotif: null,
        queuedNotifCount: 0,
        hudToast: null,
      }),
    ).toEqual({ tone: "working" });

    expect(
      computeNotchEdgeGlow({
        expanded: false,
        locked: false,
        voiceBusy: false,
        activeNotif: baseNotif({ category: "water_goal", priority: "normal" }),
        queuedNotifCount: 0,
        hudToast: null,
      }),
    ).toEqual({ tone: "success" });

    // Routine media track changes keep the resting flat surface
    expect(
      computeNotchEdgeGlow({
        expanded: false,
        locked: false,
        voiceBusy: false,
        activeNotif: baseNotif({ source: "media", category: "media_track", priority: "normal" }),
        queuedNotifCount: 0,
        hudToast: null,
      }),
    ).toEqual({ tone: "none" });
  });
});
