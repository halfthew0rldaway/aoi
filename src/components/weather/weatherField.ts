/**
 * Pure meteorological coordinate, interpolation, zoom-constraint, and color-mapping
 * utilities for the AOI Global Weather Intelligence Center.
 *
 * Ensures unified geographic coordinate integrity (EPSG:4326 <-> Web Mercator bounds),
 * adaptive IDW interpolation that stays geographically sharp at all zoom levels,
 * honest missing-data handling (null never rendered as 0), and strict adherence to
 * provider tile zoom limits (RainViewer radar max z7, satellite IR max z6).
 */

import type { WeatherGridPoint, WeatherLayerId } from "@/types/nexus";

export const RAINVIEWER_RADAR_MAX_ZOOM = 7;
export const RAINVIEWER_SATELLITE_MAX_ZOOM = 6;

export function normalizeLongitude(lon: number): number {
  if (!Number.isFinite(lon)) return 0;
  return ((((lon + 180) % 360) + 360) % 360) - 180;
}

export function clampLatitude(lat: number): number {
  if (!Number.isFinite(lat)) return 0;
  return Math.max(-85, Math.min(85, lat));
}

export function getRainViewerMaxZoom(layer: WeatherLayerId): number {
  return layer === "clouds" ? RAINVIEWER_SATELLITE_MAX_ZOOM : RAINVIEWER_RADAR_MAX_ZOOM;
}

export function isLayerOverzoomed(layer: WeatherLayerId, zoom: number): boolean {
  if (layer !== "radar" && layer !== "clouds") return false;
  return zoom > getRainViewerMaxZoom(layer) + 0.5;
}

/**
 * Estimates characteristic squared angular spacing between adjacent grid samples
 * so IDW smoothing adapts cleanly from global view (40° span) to city view (0.3° span).
 */
export function computeGridSpacingSq(points: WeatherGridPoint[]): number {
  if (points.length < 2) return 0.04;
  let minLat = Infinity;
  let maxLat = -Infinity;
  let minLon = Infinity;
  let maxLon = -Infinity;
  for (const pt of points) {
    if (pt.lat < minLat) minLat = pt.lat;
    if (pt.lat > maxLat) maxLat = pt.lat;
    if (pt.lon < minLon) minLon = pt.lon;
    if (pt.lon > maxLon) maxLon = pt.lon;
  }
  const side = Math.max(2, Math.round(Math.sqrt(points.length)));
  const dLat = (maxLat - minLat) / Math.max(1, side - 1);
  const dLon = (maxLon - minLon) / Math.max(1, side - 1);
  const span = Math.max(0.02, Math.hypot(dLat, dLon));
  return span * span;
}

export interface InterpolatedWeatherSample {
  windU: number;
  windV: number;
  windSpeed: number;
  temp: number | null;
  precip: number | null;
  cloud: number | null;
  pressure: number | null;
  humidity: number | null;
  uv: number | null;
}

/**
 * Adaptive-bandwidth inverse-distance weighting (IDW, p=3) across real Open-Meteo
 * grid samples with antimeridian-safe longitude wrapping.
 * Never treats missing (null) fields as zero.
 */
export function interpolateGridPoint(
  points: WeatherGridPoint[],
  lat: number,
  lon: number,
  spacingSq?: number,
): InterpolatedWeatherSample {
  if (points.length === 0) {
    return {
      windU: 0,
      windV: 0,
      windSpeed: 0,
      temp: null,
      precip: null,
      cloud: null,
      pressure: null,
      humidity: null,
      uv: null,
    };
  }

  const normLon = normalizeLongitude(lon);
  const gridSpanSq = spacingSq ?? computeGridSpacingSq(points);
  // Match deg^3 units of distSq^1.5 so local station values stay geographically sharp at every zoom
  const eps = Math.max(1e-7, Math.pow(gridSpanSq, 1.5) * 0.04);
  // Reject samples too far outside the grid hull so distant ocean/edge gaps stay transparent
  const maxDistSq = Math.max(1.2, gridSpanSq * 9.5);

  let wSum = 0;
  let uSum = 0;
  let vSum = 0;
  let spdSum = 0;
  let tempSum = 0;
  let tempW = 0;
  let precSum = 0;
  let precW = 0;
  let cloudSum = 0;
  let cloudW = 0;
  let presSum = 0;
  let presW = 0;
  let humSum = 0;
  let humW = 0;
  let uvSum = 0;
  let uvW = 0;
  let nearestDistSq = Infinity;

  for (const pt of points) {
    const dLat = pt.lat - lat;
    let dLon = pt.lon - normLon;
    if (dLon > 180) dLon -= 360;
    else if (dLon < -180) dLon += 360;
    const distSq = dLat * dLat + dLon * dLon;
    if (distSq < nearestDistSq) nearestDistSq = distSq;
    if (distSq > maxDistSq) continue;

    // Sharp adaptive IDW kernel preserves local geographic thermal & pressure gradients
    const w = 1 / (Math.pow(distSq, 1.5) + eps);
    wSum += w;
    if (pt.wind_speed_kmh !== null && pt.wind_direction_deg !== null) {
      // Meteorological wind direction is "blowing from"; flow vector points +180 deg
      const rad = ((pt.wind_direction_deg + 180) * Math.PI) / 180;
      uSum += Math.sin(rad) * pt.wind_speed_kmh * w;
      vSum += Math.cos(rad) * pt.wind_speed_kmh * w;
      spdSum += pt.wind_speed_kmh * w;
    }
    if (pt.temperature_c !== null) {
      tempSum += pt.temperature_c * w;
      tempW += w;
    }
    if (pt.precipitation_mm !== null) {
      precSum += pt.precipitation_mm * w;
      precW += w;
    }
    if (pt.cloud_cover_pct !== null) {
      cloudSum += pt.cloud_cover_pct * w;
      cloudW += w;
    }
    if (pt.pressure_msl_hpa !== null) {
      presSum += pt.pressure_msl_hpa * w;
      presW += w;
    }
    if (pt.humidity_pct !== null) {
      humSum += pt.humidity_pct * w;
      humW += w;
    }
    if (pt.uv_index !== null) {
      uvSum += pt.uv_index * w;
      uvW += w;
    }
  }

  return {
    windU: wSum ? uSum / wSum : 0,
    windV: wSum ? vSum / wSum : 0,
    windSpeed: wSum ? spdSum / wSum : 0,
    temp: tempW ? tempSum / tempW : null,
    precip: precW ? precSum / precW : null,
    cloud: cloudW ? cloudSum / cloudW : null,
    pressure: presW ? presSum / presW : null,
    humidity: humW ? humSum / humW : null,
    uv: uvW ? uvSum / uvW : null,
  };
}

export function lerpRamp(
  t: number,
  stops: ReadonlyArray<[number, number, number, number]>,
): [number, number, number, number] {
  const clamped = Math.max(0, Math.min(1, t));
  const scaled = clamped * (stops.length - 1);
  const idx = Math.min(stops.length - 2, Math.floor(scaled));
  const f = scaled - idx;
  const a = stops[idx];
  const b = stops[idx + 1];
  return [
    Math.round(a[0] + (b[0] - a[0]) * f),
    Math.round(a[1] + (b[1] - a[1]) * f),
    Math.round(a[2] + (b[2] - a[2]) * f),
    Math.round(a[3] + (b[3] - a[3]) * f),
  ];
}

/**
 * Calibrated meteorological color ramps with restrained, map-readable alpha.
 * Matches legend scales 1:1 and avoids flat opaque blankets over geography.
 */
export function colorForLayer(layer: WeatherLayerId, val: number): [number, number, number, number] {
  if (!Number.isFinite(val)) return [0, 0, 0, 0];

  if (layer === "temperature") {
    // 10°C (deep blue) -> 18°C (cyan) -> 24°C (soft teal) -> 28°C (warm amber) -> 33°C (coral) -> 38°C+ (crimson)
    return lerpRamp((val - 10) / 28, [
      [37, 99, 235, 92],
      [14, 165, 233, 84],
      [20, 184, 166, 74],
      [245, 158, 11, 86],
      [249, 115, 22, 98],
      [239, 68, 68, 112],
    ]);
  }
  if (layer === "precipitation") {
    // Transparent below trace rainfall (0.1 mm/h) so dry areas stay crystal clear
    if (val < 0.1) return [0, 0, 0, 0];
    return lerpRamp((val - 0.1) / 14.9, [
      [56, 189, 248, 62],
      [37, 99, 235, 108],
      [124, 58, 237, 138],
      [236, 72, 153, 158],
    ]);
  }
  if (layer === "clouds") {
    if (val < 8) return [0, 0, 0, 0];
    return lerpRamp((val - 8) / 92, [
      [148, 163, 184, 12],
      [186, 198, 214, 52],
      [226, 232, 240, 96],
    ]);
  }
  if (layer === "pressure") {
    return lerpRamp((val - 996) / 28, [
      [99, 102, 241, 88],
      [56, 189, 248, 62],
      [148, 163, 184, 38],
      [245, 158, 11, 78],
    ]);
  }
  if (layer === "humidity") {
    return lerpRamp((val - 30) / 70, [
      [245, 158, 11, 56],
      [34, 197, 94, 62],
      [6, 182, 212, 76],
      [37, 99, 235, 96],
    ]);
  }
  if (layer === "uv") {
    if (val < 0.5) return [0, 0, 0, 0];
    return lerpRamp((val - 0.5) / 10.5, [
      [34, 197, 94, 64],
      [234, 179, 8, 86],
      [249, 115, 22, 102],
      [168, 85, 247, 118],
    ]);
  }
  return [56, 189, 248, 56];
}
