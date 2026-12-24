import { describe, expect, it } from "vitest";
import { parseWeatherInspectResponse } from "../lib/weatherFormat";
import { classifyShelfTile, formatByteSize } from "../lib/shelfFormat";
import { computeNotchEdgeGlow } from "../lib/notchGlow";
import type { FridayNotificationEvent } from "../lib/notificationBus";

describe("parseWeatherInspectResponse", () => {
  it("extracts current metrics, up to 12 upcoming hours, and multi-day lows/highs from providers.open_meteo", () => {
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
    expect(parsed.hourly).toHaveLength(8);
    expect(parsed.hourly[0].timeLabel).toBe("Now");
    expect(parsed.hourly[0].isNow).toBe(true);
    expect(parsed.hourly[1].rainProb).toBe(20);
    expect(parsed.daily).toHaveLength(2);
    expect(parsed.daily[0]).toMatchObject({ label: "Today", low: 25, high: 29, rainProb: 40 });
    expect(parsed.daily[1]).toMatchObject({ low: 26, high: 32 });
    expect(parsed.insight).toBeTruthy();
  });

  it("parses real 7-day daily payload, compass wind, UV, and visibility", () => {
    const now = new Date("2026-12-25T10:00:00+07:00").getTime();
    const days = Array.from({ length: 7 }, (_, i) => ({
      date: `2026-12-${String(25 + i).padStart(2, "0")}`,
      condition: i % 2 === 0 ? "Partly cloudy" : "Light rain",
      temp_min_c: 23 + (i % 2),
      temp_max_c: 29 + (i % 3),
      precipitation_probability_max_pct: i % 2 === 0 ? 15 : 70,
      wind_speed_max_kmh: 18,
      sunrise: `2026-12-${String(25 + i).padStart(2, "0")}T05:38`,
      sunset: `2026-12-${String(25 + i).padStart(2, "0")}T18:05`,
    }));
    const parsed = parseWeatherInspectResponse(
      {
        location: { name: "Bekasi" },
        providers: {
          open_meteo: {
            current: {
              temperature_c: 29,
              apparent_temperature_c: 33,
              humidity_pct: 78,
              wind_speed_kmh: 14,
              wind_direction_deg: 315,
              uv_index: 6,
              visibility_m: 10000,
              condition: "Partly cloudy",
            },
            hourly: [],
            daily: days,
          },
        },
      },
      "Pekayon",
      now,
    );
    expect(parsed.daily).toHaveLength(7);
    expect(parsed.windCompass).toBe("NW");
    expect(parsed.uvIndex).toBe(6);
    expect(parsed.visibilityKm).toBe(10);
    expect(parsed.daily[0].sunrise).toBe("05:38");
  });
});

describe("shelfFormat", () => {
  it("classifies file types, folders, and formats byte sizes cleanly", () => {
    expect(classifyShelfTile({ kind: "files", nameOrPreview: "Projects", isFolder: true })).toMatchObject({
      badge: "DIR",
      subLabel: "Folder",
      group: "docs",
    });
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
    expect(classifyShelfTile({ kind: "files", nameOrPreview: "clip.mp4" })).toMatchObject({
      badge: "MP4",
      subLabel: "Video",
      group: "images",
      isVideo: true,
    });
    expect(classifyShelfTile({ kind: "files", nameOrPreview: "track.mp3" })).toMatchObject({
      badge: "MP3",
      subLabel: "Audio",
      group: "images",
      isAudio: true,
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
