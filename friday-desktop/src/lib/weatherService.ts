import type { GeocodedLocationCandidate, SavedWeatherLocation } from "../types";
import { desktopBridge } from "./bridge";
import { parseWeatherInspectResponse, type ParsedWeatherBrief } from "./weatherFormat";
import { safeWeatherQueryLabel } from "./weatherLocations";

/**
 * Fetch complete, coordinate-accurate weather for a single saved location.
 *
 * Strategy:
 * 1. Primary: AOI `/api/weather/inspect?lat=&lon=&label=` (Open-Meteo + official BMKG alerts in ID),
 *    passing ONLY coordinates and non-sensitive district label (never street address).
 * 2. Enrich `daily` via direct Open-Meteo 7-day call if backend returned < 5 days.
 * 3. Fallback: direct Rust Open-Meteo forecast (`fetchOpenMeteoForecast`) if AOI VPS is
 *    unconfigured, unreachable, or returns invalid data.
 * 4. Honest failure: throws if all real providers fail (never fabricates weather values).
 */
export async function fetchWeatherForSavedLocation(
  loc: SavedWeatherLocation,
  opts?: { aoiBaseUrl?: string; force?: boolean },
): Promise<ParsedWeatherBrief> {
  const safeLabel = safeWeatherQueryLabel(loc);
  const errors: string[] = [];

  if (opts?.aoiBaseUrl) {
    try {
      const qs = new URLSearchParams({
        lat: loc.latitude.toFixed(4),
        lon: loc.longitude.toFixed(4),
        label: safeLabel,
      });
      if (opts.force) qs.set("refresh", "true");
      const res = await desktopBridge.aoiGet<Record<string, unknown>>(
        `/api/weather/inspect?${qs.toString()}`,
      );
      if (res && res.ok !== false) {
        let parsed = parseWeatherInspectResponse(res, safeLabel, {
          location: loc,
          providerSource: "AOI · Open-Meteo",
        });
        if (parsed.daily.length < 5) {
          try {
            const enriched = await desktopBridge.fetchOpenMeteoDaily(loc.latitude, loc.longitude);
            if (enriched.ok && Array.isArray(enriched.daily) && enriched.daily.length >= 3) {
              parsed = parseWeatherInspectResponse(
                {
                  ...res,
                  daily: enriched.daily,
                  ...(enriched.timezone
                    ? { location: { ...(res.location as Record<string, unknown>), timezone: enriched.timezone } }
                    : {}),
                },
                safeLabel,
                { location: loc, providerSource: "AOI · Open-Meteo" },
              );
            }
          } catch {
            // Keep AOI response even if enrichment failed
          }
        }
        if (parsed.temp !== undefined || parsed.hourly.length > 0 || parsed.daily.length > 0) {
          return parsed;
        }
      }
      errors.push("AOI weather returned empty forecast");
    } catch (err) {
      errors.push(err instanceof Error ? err.message : String(err));
    }
  }

  // Fallback: direct coordinate-accurate Open-Meteo via Rust reqwest
  try {
    const direct = await desktopBridge.fetchOpenMeteoForecast(
      loc.latitude,
      loc.longitude,
      safeLabel,
    );
    if (direct && direct.ok !== false) {
      const parsed = parseWeatherInspectResponse(direct, safeLabel, {
        location: loc,
        providerSource: "Open-Meteo",
      });
      if (parsed.temp !== undefined || parsed.hourly.length > 0 || parsed.daily.length > 0) {
        return parsed;
      }
    }
    errors.push("Open-Meteo returned empty forecast");
  } catch (err) {
    errors.push(err instanceof Error ? err.message : String(err));
  }

  throw new Error(errors[0] || "Weather providers unavailable");
}

/**
 * Search and geocode cities, districts, addresses, or coordinates.
 * Merges AOI `/api/weather/search` (when reachable) with Rust Open-Meteo + OSM Nominatim geocoder.
 */
export async function searchWeatherLocations(
  query: string,
  aoiBaseUrl?: string,
): Promise<GeocodedLocationCandidate[]> {
  const clean = query.trim();
  if (!clean) return [];

  const merged: GeocodedLocationCandidate[] = [];
  const seen = new Set<string>();
  const push = (cand: GeocodedLocationCandidate) => {
    if (!Number.isFinite(cand.latitude) || !Number.isFinite(cand.longitude)) return;
    if (Math.abs(cand.latitude) > 90 || Math.abs(cand.longitude) > 180) return;
    const key = `${Math.round(cand.latitude * 50)},${Math.round(cand.longitude * 50)}`;
    if (seen.has(key)) return;
    seen.add(key);
    merged.push({
      ...cand,
      latitude: Math.round(cand.latitude * 10000) / 10000,
      longitude: Math.round(cand.longitude * 10000) / 10000,
    });
  };

  const tasks: Array<Promise<void>> = [];

  tasks.push(
    desktopBridge
      .geocodeWeatherLocation(clean)
      .then((list) => {
        if (!Array.isArray(list)) return;
        for (const item of list) {
          push({
            name: String(item.name || clean),
            subtitle: String(item.subtitle || item.name || clean),
            display: String(item.display || item.subtitle || item.name || clean),
            country: item.country,
            admin1: item.admin1,
            latitude: Number(item.latitude),
            longitude: Number(item.longitude),
            timezone: item.timezone,
            source: String(item.source || "geocode"),
          });
        }
      })
      .catch(() => {}),
  );

  if (aoiBaseUrl) {
    tasks.push(
      desktopBridge
        .aoiGet<{ ok?: boolean; results?: Array<Record<string, unknown>> }>(
          `/api/weather/search?q=${encodeURIComponent(clean)}&limit=6`,
        )
        .then((res) => {
          const items = Array.isArray(res?.results) ? res.results : [];
          for (const it of items) {
            const name = String(it.name || clean);
            const display = String(it.display || name);
            const subParts = [name, String(it.admin1 || ""), String(it.country || "")]
              .filter((s, idx, arr) => s && s !== "Saved AOI Location" && arr.indexOf(s) === idx);
            push({
              name,
              subtitle: subParts.slice(0, 2).join(", ") || name,
              display,
              country: typeof it.country === "string" ? it.country : undefined,
              admin1: typeof it.admin1 === "string" ? it.admin1 : undefined,
              latitude: Number(it.latitude),
              longitude: Number(it.longitude),
              timezone: typeof it.timezone === "string" ? it.timezone : undefined,
              source: String(it.source || "aoi"),
            });
          }
        })
        .catch(() => {}),
    );
  }

  await Promise.all(tasks);
  return merged.slice(0, 8);
}
