import type { DesktopSettings, GeocodedLocationCandidate, SavedWeatherLocation } from "../types";

export const HOME_LOCATION_ID = "home";
export const WORKPLACE_LOCATION_ID = "workplace";

/**
 * Validated default saved locations:
 * - Home (Primary Default): Perum BCL, Pandawa 7, Waluya, Cikarang Utara, Kabupaten Bekasi, Indonesia
 *   Coordinates cross-validated against OSM Nominatim (Jalan Pandawa 9 / Bumi Citra Lestari / Kantor Desa Waluya).
 * - Workplace (Secondary): Pekayon Jaya, Bekasi Selatan, Kota Bekasi, Indonesia
 *   Coordinates cross-validated against OSM Nominatim & BMKG ADM4 32.75.04.1001.
 *
 * Privacy: `address` is kept strictly inside Location Management and NEVER logged,
 * rendered on the main Weather hero card, or forwarded to external weather APIs.
 */
export const DEFAULT_WEATHER_LOCATIONS: SavedWeatherLocation[] = [
  {
    id: HOME_LOCATION_ID,
    label: "Home",
    subtitle: "Cikarang Utara",
    address: "Perum BCL Blok A34 No. 28, Pandawa 7, Cikarang Utara, Indonesia",
    latitude: -6.264,
    longitude: 107.1858,
    timezone: "Asia/Jakarta",
    isPrimary: true,
    isSensitive: true,
  },
  {
    id: WORKPLACE_LOCATION_ID,
    label: "Workplace",
    subtitle: "Pekayon Jaya, Bekasi Selatan",
    address: "Pekayon Jaya, Bekasi Selatan, Indonesia",
    latitude: -6.265,
    longitude: 106.979,
    timezone: "Asia/Jakarta",
    isPrimary: false,
    isSensitive: false,
  },
];

export function isValidCoords(lat: unknown, lon: unknown): boolean {
  return (
    typeof lat === "number" &&
    typeof lon === "number" &&
    Number.isFinite(lat) &&
    Number.isFinite(lon) &&
    Math.abs(lat) <= 90 &&
    Math.abs(lon) <= 180
  );
}

/**
 * Normalize saved locations so there is always at least one valid location
 * and strictly one primary default location.
 */
export function normalizeWeatherLocations(
  raw?: SavedWeatherLocation[] | null,
): SavedWeatherLocation[] {
  const cleaned: SavedWeatherLocation[] = [];
  const seenIds = new Set<string>();
  if (Array.isArray(raw)) {
    for (const item of raw) {
      if (!item || typeof item !== "object") continue;
      if (!isValidCoords(item.latitude, item.longitude)) continue;
      const id = String(item.id || "").trim() || `loc_${cleaned.length + 1}`;
      if (seenIds.has(id)) continue;
      seenIds.add(id);
      const label = String(item.label || "").trim() || "Saved Location";
      const subtitle = String(item.subtitle || "").trim() || label;
      cleaned.push({
        id,
        label: label.slice(0, 48),
        subtitle: subtitle.slice(0, 80),
        address: String(item.address || subtitle).trim().slice(0, 180),
        latitude: Math.round(item.latitude * 10000) / 10000,
        longitude: Math.round(item.longitude * 10000) / 10000,
        timezone: typeof item.timezone === "string" && item.timezone.trim() ? item.timezone.trim() : undefined,
        isPrimary: Boolean(item.isPrimary),
        isSensitive: Boolean(item.isSensitive),
      });
    }
  }
  if (cleaned.length === 0) {
    return DEFAULT_WEATHER_LOCATIONS.map((x) => ({ ...x }));
  }
  const primaryIdx = cleaned.findIndex((x) => x.isPrimary);
  const effectivePrimary = primaryIdx >= 0 ? primaryIdx : 0;
  return cleaned.map((loc, idx) => ({ ...loc, isPrimary: idx === effectivePrimary }));
}

export function getPrimaryWeatherLocation(
  locations: SavedWeatherLocation[],
): SavedWeatherLocation {
  const norm = normalizeWeatherLocations(locations);
  return norm.find((l) => l.isPrimary) ?? norm[0];
}

/**
 * Single source of truth for which location the Weather panel displays.
 * Precedence:
 * 1. Explicit in-session manual selection (when user clicked another saved location)
 * 2. Persisted last manual selection (only if `weatherRememberLastSelection !== false`)
 * 3. Primary default location (Home by default)
 */
export function resolveActiveWeatherLocation(
  settings: Pick<
    DesktopSettings,
    "weatherLocations" | "weatherSelectedLocationId" | "weatherRememberLastSelection"
  >,
  sessionSelectedId?: string | null,
): SavedWeatherLocation {
  const locations = normalizeWeatherLocations(settings.weatherLocations);
  if (sessionSelectedId) {
    const match = locations.find((l) => l.id === sessionSelectedId);
    if (match) return match;
  }
  const remember = settings.weatherRememberLastSelection !== false;
  if (remember && settings.weatherSelectedLocationId) {
    const saved = locations.find((l) => l.id === settings.weatherSelectedLocationId);
    if (saved) return saved;
  }
  return getPrimaryWeatherLocation(locations);
}

/**
 * Coordinate-scoped cache key so switching locations or updating coordinates
 * can never reuse or mix weather data from a different place.
 */
export function weatherCacheKeyForLocation(loc: SavedWeatherLocation): string {
  return `weather:v2:${loc.id}:${loc.latitude.toFixed(4)},${loc.longitude.toFixed(4)}`;
}

/**
 * Non-sensitive label safe to pass as an optional display tag to AOI / weather providers.
 * Never transmits residential street address details.
 */
export function safeWeatherQueryLabel(loc: SavedWeatherLocation): string {
  const cleanSub = loc.subtitle.trim();
  if (cleanSub) return cleanSub;
  return loc.label.trim() || "Location";
}

export function formatShortDistrict(loc: SavedWeatherLocation): string {
  if (loc.isSensitive) {
    return loc.subtitle || loc.label;
  }
  return loc.subtitle || loc.address || loc.label;
}

export function addWeatherLocation(
  existing: SavedWeatherLocation[],
  input: {
    label: string;
    subtitle: string;
    address?: string;
    latitude: number;
    longitude: number;
    timezone?: string;
    setPrimary?: boolean;
    isSensitive?: boolean;
  },
): { ok: boolean; locations: SavedWeatherLocation[]; added?: SavedWeatherLocation; error?: string } {
  const norm = normalizeWeatherLocations(existing);
  const label = input.label.trim();
  if (!label) {
    return { ok: false, locations: norm, error: "Enter a location label." };
  }
  if (!isValidCoords(input.latitude, input.longitude)) {
    return { ok: false, locations: norm, error: "Valid geographic coordinates are required." };
  }
  const id = `loc_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`;
  const added: SavedWeatherLocation = {
    id,
    label: label.slice(0, 48),
    subtitle: (input.subtitle || label).trim().slice(0, 80),
    address: (input.address || input.subtitle || label).trim().slice(0, 180),
    latitude: Math.round(input.latitude * 10000) / 10000,
    longitude: Math.round(input.longitude * 10000) / 10000,
    timezone: input.timezone?.trim() || undefined,
    isPrimary: Boolean(input.setPrimary),
    isSensitive: Boolean(input.isSensitive),
  };
  const next = input.setPrimary
    ? [...norm.map((l) => ({ ...l, isPrimary: false })), added]
    : [...norm, added];
  return { ok: true, locations: normalizeWeatherLocations(next), added };
}

export function updateWeatherLocation(
  existing: SavedWeatherLocation[],
  id: string,
  patch: Partial<Omit<SavedWeatherLocation, "id">>,
): { ok: boolean; locations: SavedWeatherLocation[]; error?: string } {
  const norm = normalizeWeatherLocations(existing);
  const idx = norm.findIndex((l) => l.id === id);
  if (idx < 0) {
    return { ok: false, locations: norm, error: "Location not found." };
  }
  const cur = norm[idx];
  const nextLabel = patch.label !== undefined ? patch.label.trim() : cur.label;
  if (!nextLabel) {
    return { ok: false, locations: norm, error: "Label cannot be empty." };
  }
  const nextLat = patch.latitude !== undefined ? patch.latitude : cur.latitude;
  const nextLon = patch.longitude !== undefined ? patch.longitude : cur.longitude;
  if (!isValidCoords(nextLat, nextLon)) {
    return { ok: false, locations: norm, error: "Coordinates are out of range." };
  }
  const updated: SavedWeatherLocation = {
    ...cur,
    ...patch,
    id: cur.id,
    label: nextLabel.slice(0, 48),
    subtitle: (patch.subtitle !== undefined ? patch.subtitle : cur.subtitle).trim().slice(0, 80) || nextLabel.slice(0, 48),
    address: (patch.address !== undefined ? patch.address : cur.address).trim().slice(0, 180),
    latitude: Math.round(nextLat * 10000) / 10000,
    longitude: Math.round(nextLon * 10000) / 10000,
  };
  let next = norm.map((l, i) => (i === idx ? updated : l));
  if (patch.isPrimary === true) {
    next = next.map((l) => ({ ...l, isPrimary: l.id === id }));
  } else if (patch.isPrimary === false && cur.isPrimary) {
    // Safeguard: cannot leave zero primary locations
    return {
      ok: false,
      locations: norm,
      error: "Select another primary location first.",
    };
  }
  return { ok: true, locations: normalizeWeatherLocations(next) };
}

export function setPrimaryWeatherLocation(
  existing: SavedWeatherLocation[],
  id: string,
): SavedWeatherLocation[] {
  const norm = normalizeWeatherLocations(existing);
  if (!norm.some((l) => l.id === id)) return norm;
  return norm.map((l) => ({ ...l, isPrimary: l.id === id }));
}

/**
 * Safely remove a saved location.
 * Safeguard: prevents deleting the primary location without selecting a replacement first.
 */
export function removeWeatherLocation(
  existing: SavedWeatherLocation[],
  id: string,
): { ok: boolean; locations: SavedWeatherLocation[]; error?: string } {
  const norm = normalizeWeatherLocations(existing);
  const target = norm.find((l) => l.id === id);
  if (!target) {
    return { ok: false, locations: norm, error: "Location not found." };
  }
  if (target.isPrimary) {
    return {
      ok: false,
      locations: norm,
      error: "Set another location as Primary before removing this one.",
    };
  }
  if (norm.length <= 1) {
    return {
      ok: false,
      locations: norm,
      error: "At least one weather location is required.",
    };
  }
  return {
    ok: true,
    locations: normalizeWeatherLocations(norm.filter((l) => l.id !== id)),
  };
}

/**
 * Convert a geocoded search candidate into a clean SavedWeatherLocation input.
 */
export function candidateToLocationInput(
  cand: GeocodedLocationCandidate,
  customLabel?: string,
  setPrimary = false,
) {
  const label = (customLabel || cand.name || cand.subtitle || "Location").trim();
  const subtitle = (cand.subtitle || cand.name || label).trim();
  return {
    label,
    subtitle,
    address: cand.display || subtitle,
    latitude: cand.latitude,
    longitude: cand.longitude,
    timezone: cand.timezone,
    setPrimary,
    isSensitive: false,
  };
}
