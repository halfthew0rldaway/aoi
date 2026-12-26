import type { SavedWeatherLocation } from "../types";

export type WeatherIconKind =
  | "sunny"
  | "partly"
  | "cloudy"
  | "rain"
  | "heavy-rain"
  | "thunder"
  | "snow"
  | "night"
  | "night-cloudy";

export interface WeatherHourPoint {
  timeLabel: string;
  isNow: boolean;
  temp: number;
  rainProb: number;
  precipMm?: number;
  icon: WeatherIconKind;
  summary: string;
}

export interface WeatherDayPoint {
  dateKey: string;
  label: string;
  shortDate: string;
  low: number;
  high: number;
  rainProb: number;
  precipMm?: number;
  windMaxKmh?: number;
  sunrise?: string;
  sunset?: string;
  summary: string;
  icon: WeatherIconKind;
}

export interface WeatherAlert {
  id: string;
  title: string;
  summary: string;
  severity: "extreme" | "severe" | "moderate" | "advisory";
  source: string;
  areas?: string;
  effective?: string;
  expires?: string;
}

export interface ParsedWeatherBrief {
  locationId?: string;
  locationLabel?: string;
  locationSubtitle?: string;
  latitude?: number;
  longitude?: number;
  loc: string;
  timezone?: string;
  localClockLabel?: string;
  temp?: number;
  feelsLike?: number;
  humidityPct?: number;
  windKmh?: number;
  windDirDeg?: number;
  windCompass?: string;
  rainProb?: number;
  precipMm?: number;
  uvIndex?: number;
  visibilityKm?: number;
  sunrise?: string;
  sunset?: string;
  summary: string;
  icon: WeatherIconKind;
  insight?: string;
  updatedLabel?: string;
  fetchedAtMs?: number;
  providerSource?: string;
  hourly: WeatherHourPoint[];
  daily: WeatherDayPoint[];
  alerts: WeatherAlert[];
  offline?: boolean;
  stale?: boolean;
  errorMessage?: string;
}

function asNum(v: unknown): number | undefined {
  if (typeof v === "number" && Number.isFinite(v)) return v;
  if (typeof v === "string" && v.trim() !== "") {
    const n = Number(v);
    if (Number.isFinite(n)) return n;
  }
  return undefined;
}

export function degToCompass(deg?: number): string | undefined {
  if (deg === undefined || !Number.isFinite(deg)) return undefined;
  const dirs = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];
  return dirs[Math.round(((deg % 360) + 360) % 360 / 45) % 8];
}

export function classifyWeatherIcon(summary: string, hourOfDay: number): WeatherIconKind {
  const cond = summary.toLowerCase();
  const isNight = hourOfDay >= 18 || hourOfDay < 6;
  if (cond.includes("thunder") || cond.includes("storm")) return "thunder";
  if (cond.includes("heavy rain") || cond.includes("downpour") || cond.includes("violent")) return "heavy-rain";
  if (cond.includes("rain") || cond.includes("drizzle") || cond.includes("shower")) return "rain";
  if (cond.includes("snow") || cond.includes("sleet")) return "snow";
  if (cond.includes("partly") || cond.includes("mainly clear")) return isNight ? "night-cloudy" : "partly";
  if (cond.includes("cloud") || cond.includes("overcast") || cond.includes("fog") || cond.includes("mist")) {
    return isNight ? "night-cloudy" : "cloudy";
  }
  return isNight ? "night" : "sunny";
}

function parseIsoDate(iso: string): Date | null {
  if (!iso) return null;
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? null : d;
}

interface ZonedDateParts {
  year: number;
  month: number;
  day: number;
  hour: number;
  minute: number;
  weekdayShort: string;
  dayKey: string;
}

export function getPartsInTimeZone(date: Date, timeZone?: string): ZonedDateParts {
  if (timeZone) {
    try {
      const fmt = new Intl.DateTimeFormat("en-US", {
        timeZone,
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        weekday: "short",
        hourCycle: "h23",
      });
      const parts = fmt.formatToParts(date);
      const get = (t: string) => parts.find((p) => p.type === t)?.value ?? "";
      const year = Number(get("year"));
      const month = Number(get("month"));
      const day = Number(get("day"));
      const hour = Number(get("hour")) % 24;
      const minute = Number(get("minute"));
      const weekdayShort = get("weekday") || date.toLocaleDateString("en-US", { weekday: "short" });
      if (Number.isFinite(year) && Number.isFinite(month) && Number.isFinite(day)) {
        return {
          year,
          month,
          day,
          hour: Number.isFinite(hour) ? hour : date.getHours(),
          minute: Number.isFinite(minute) ? minute : date.getMinutes(),
          weekdayShort,
          dayKey: `${year}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`,
        };
      }
    } catch {
      // Fall through to local calendar
    }
  }
  const year = date.getFullYear();
  const month = date.getMonth() + 1;
  const day = date.getDate();
  return {
    year,
    month,
    day,
    hour: date.getHours(),
    minute: date.getMinutes(),
    weekdayShort: date.toLocaleDateString("en-US", { weekday: "short" }),
    dayKey: `${year}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`,
  };
}

function formatClockOnly(iso?: unknown): string | undefined {
  if (typeof iso !== "string" || !iso) return undefined;
  const m = iso.match(/T(\d{2}:\d{2})/);
  return m ? m[1] : undefined;
}

function formatLocalClockDiff(nowDate: Date, targetTz?: string): string | undefined {
  if (!targetTz) return undefined;
  try {
    const sysTz = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (sysTz && sysTz.toLowerCase() === targetTz.toLowerCase()) return undefined;
    const p = getPartsInTimeZone(nowDate, targetTz);
    const localP = getPartsInTimeZone(nowDate);
    if (p.hour === localP.hour && p.minute === localP.minute && p.dayKey === localP.dayKey) {
      return undefined;
    }
    const tzShort = new Intl.DateTimeFormat("en-US", {
      timeZone: targetTz,
      timeZoneName: "short",
    })
      .formatToParts(nowDate)
      .find((part) => part.type === "timeZoneName")?.value;
    const hhmm = `${String(p.hour).padStart(2, "0")}:${String(p.minute).padStart(2, "0")}`;
    return tzShort ? `${hhmm} ${tzShort}` : hhmm;
  } catch {
    return undefined;
  }
}

function normalizeAlertSeverity(raw: unknown): WeatherAlert["severity"] {
  const s = String(raw || "").toLowerCase();
  if (s.includes("extreme") || s.includes("red") || s.includes("critical")) return "extreme";
  if (s.includes("severe") || s.includes("warning") || s.includes("orange")) return "severe";
  if (s.includes("moderate") || s.includes("watch") || s.includes("yellow")) return "moderate";
  return "advisory";
}

/**
 * Extract ONLY genuine provider-supplied official alerts relevant to this location.
 * Never invents warnings from ordinary forecast metrics.
 */
export function extractOfficialWeatherAlerts(
  res: Record<string, unknown> | null | undefined,
  locationHints: string[],
): WeatherAlert[] {
  const warningsObj =
    res?.warnings && typeof res.warnings === "object"
      ? (res.warnings as Record<string, unknown>)
      : null;
  const rawList: Array<Record<string, unknown>> = [];
  if (warningsObj && Array.isArray(warningsObj.alerts)) {
    for (const item of warningsObj.alerts) {
      if (item && typeof item === "object") rawList.push(item as Record<string, unknown>);
    }
  }
  if (Array.isArray(res?.alerts)) {
    for (const item of res.alerts) {
      if (item && typeof item === "object") rawList.push(item as Record<string, unknown>);
    }
  }
  if (rawList.length === 0) return [];

  // Build lowercase geographic relevance tokens (e.g. cikarang, bekasi, jawa barat, west java)
  const tokens = new Set<string>();
  for (const h of locationHints) {
    const low = h.toLowerCase();
    for (const part of low.split(/[\s,/-]+/)) {
      if (part.length >= 4 && !["indonesia", "home", "workplace", "location", "saved"].includes(part)) {
        tokens.add(part);
      }
    }
    if (low.includes("cikarang") || low.includes("bekasi") || low.includes("pekayon") || low.includes("waluya")) {
      tokens.add("bekasi");
      tokens.add("jawa barat");
      tokens.add("west java");
      tokens.add("jabodetabek");
    }
  }

  const out: WeatherAlert[] = [];
  const seen = new Set<string>();
  for (let i = 0; i < rawList.length; i += 1) {
    const a = rawList[i];
    const title = String(a.headline || a.title || a.event || "").trim();
    if (!title) continue;
    const areasArr = Array.isArray(a.areas)
      ? a.areas.map((x) => String(x)).filter(Boolean)
      : typeof a.location === "string" && a.location
        ? [a.location]
        : [];
    const areasText = areasArr.join(", ");
    const desc = String(a.description || a.summary || "").trim();

    // If the alert carries regional area scopes (e.g. BMKG national CAP feed), filter to relevant areas
    if (areasArr.length > 0 && tokens.size > 0) {
      const hay = `${title} ${areasText} ${desc}`.toLowerCase();
      const relevant = Array.from(tokens).some((t) => hay.includes(t));
      if (!relevant) continue;
    }

    const id = String(a.identifier || a.alert_key || `alert-${i}-${title.slice(0, 24)}`);
    if (seen.has(id)) continue;
    seen.add(id);

    out.push({
      id,
      title: title.slice(0, 120),
      summary: desc.slice(0, 220),
      severity: normalizeAlertSeverity(a.severity || a.urgency),
      source: String(a.source || a.sender || "Official Weather Alert"),
      areas: areasText ? areasText.slice(0, 100) : undefined,
      effective: typeof a.effective === "string" ? a.effective : undefined,
      expires: typeof a.expires === "string" ? a.expires : undefined,
    });
    if (out.length >= 3) break;
  }
  return out;
}

export function deriveWeatherInsight(opts: {
  temp?: number;
  feelsLike?: number;
  humidityPct?: number;
  windKmh?: number;
  windCompass?: string;
  hourly: WeatherHourPoint[];
}): string | undefined {
  const nextRainIdx = opts.hourly.findIndex((h) => h.rainProb >= 45);
  if (nextRainIdx === 0) {
    return `Rain likely now (${opts.hourly[0].rainProb}%)`;
  }
  if (nextRainIdx > 0 && nextRainIdx <= 5) {
    return `Rain likely in ~${nextRainIdx}h (${opts.hourly[nextRainIdx].rainProb}%)`;
  }
  if (opts.windKmh !== undefined && opts.windKmh >= 24) {
    return `Breezy ${opts.windCompass ? `from ${opts.windCompass} · ` : ""}${Math.round(opts.windKmh)} km/h`;
  }
  if (opts.temp !== undefined && opts.feelsLike !== undefined && opts.feelsLike - opts.temp >= 3) {
    return `Humid · feels ${Math.round(opts.feelsLike)}°`;
  }
  if (opts.humidityPct !== undefined && opts.humidityPct >= 82) {
    return `High humidity (${Math.round(opts.humidityPct)}%)`;
  }
  if (opts.hourly.length >= 6) {
    const startT = opts.hourly[0].temp;
    const minNext = Math.min(...opts.hourly.slice(0, 6).map((h) => h.temp));
    const maxNext = Math.max(...opts.hourly.slice(0, 6).map((h) => h.temp));
    if (startT - minNext >= 4) return `Cooling to ${minNext}° later`;
    if (maxNext - startT >= 4) return `Warming to ${maxNext}° ahead`;
  }
  if (opts.temp !== undefined && opts.temp >= 21 && opts.temp <= 29) {
    return "Comfortable outdoors";
  }
  return undefined;
}

export interface ParseWeatherOptions {
  location?: SavedWeatherLocation;
  nowMs?: number;
  providerSource?: string;
}

export function parseWeatherInspectResponse(
  res: Record<string, unknown> | null | undefined,
  fallbackLocation: string,
  nowMsOrOpts: number | ParseWeatherOptions = Date.now(),
): ParsedWeatherBrief {
  const opts: ParseWeatherOptions =
    typeof nowMsOrOpts === "number" ? { nowMs: nowMsOrOpts } : nowMsOrOpts;
  const nowMs = opts.nowMs ?? Date.now();
  const savedLoc = opts.location;

  const providers = (res?.providers && typeof res.providers === "object"
    ? res.providers
    : {}) as Record<string, unknown>;
  const openMeteo = (providers.open_meteo && typeof providers.open_meteo === "object"
    ? providers.open_meteo
    : {}) as Record<string, unknown>;
  const metNorway = (providers.met_norway && typeof providers.met_norway === "object"
    ? providers.met_norway
    : {}) as Record<string, unknown>;

  const cur = (
    res?.current && typeof res.current === "object"
      ? res.current
      : openMeteo.current && typeof openMeteo.current === "object"
        ? openMeteo.current
        : metNorway.current && typeof metNorway.current === "object"
          ? metNorway.current
          : {}
  ) as Record<string, unknown>;

  const locObj = (res?.location && typeof res.location === "object" ? res.location : {}) as Record<string, unknown>;
  const loc = savedLoc
    ? savedLoc.label
    : String(locObj.name || locObj.display || fallbackLocation);
  const timezone =
    (typeof openMeteo.timezone === "string" && openMeteo.timezone) ||
    (typeof locObj.timezone === "string" && locObj.timezone) ||
    savedLoc?.timezone ||
    undefined;

  const summary = String(cur.condition || cur.weather_label || cur.summary || "Clear");
  const nowDate = new Date(nowMs);
  const nowParts = getPartsInTimeZone(nowDate, timezone);
  const temp = asNum(cur.temperature_c ?? cur.temp_c ?? cur.temperature ?? res?.temperature_c ?? res?.temp_c);
  const feelsLike = asNum(cur.apparent_temperature_c ?? cur.feels_like_c ?? cur.feels_like);
  const humidityPct = asNum(cur.humidity_pct ?? cur.relative_humidity_pct);
  const windKmh = asNum(cur.wind_speed_kmh ?? cur.wind_kmh);
  const windDirDeg = asNum(cur.wind_direction_deg ?? cur.wind_direction);
  const windCompass = degToCompass(windDirDeg);
  const precipMm = asNum(cur.precipitation_mm ?? cur.rain_mm);
  const uvIndex = asNum(cur.uv_index);
  const visM = asNum(cur.visibility_m);
  const visibilityKm = visM !== undefined ? Math.round((visM / 1000) * 10) / 10 : undefined;

  const rawHourly = (
    Array.isArray(res?.hourly)
      ? res.hourly
      : Array.isArray(openMeteo.hourly)
        ? openMeteo.hourly
        : Array.isArray(metNorway.hourly)
          ? metNorway.hourly
          : []
  ) as Array<Record<string, unknown>>;

  const upcoming: WeatherHourPoint[] = [];
  const dayBuckets = new Map<
    string,
    {
      weekdayShort: string;
      dayNum: number;
      temps: number[];
      maxRain: number;
      precipSum: number;
      maxWind?: number;
      icons: WeatherIconKind[];
      summaries: string[];
    }
  >();

  for (const row of rawHourly) {
    const t = asNum(row.temperature_c ?? row.temp_c);
    const validAt = String(row.valid_at || row.time || "");
    const dt = parseIsoDate(validAt);
    if (!dt || t === undefined) continue;
    const rowParts = getPartsInTimeZone(dt, timezone);
    const rowSum = String(row.condition || row.summary || summary);
    const rowRain = Math.round(asNum(row.precipitation_probability_pct ?? row.precipitation_probability) ?? 0);
    const rowPrecip = asNum(row.precipitation_mm ?? row.rain_mm);
    const rowWind = asNum(row.wind_speed_kmh);
    const rowIcon = classifyWeatherIcon(rowSum, rowParts.hour);

    if (dt.getTime() >= nowMs - 45 * 60_000 && upcoming.length < 12) {
      const isNow = upcoming.length === 0;
      upcoming.push({
        timeLabel: isNow ? "Now" : `${String(rowParts.hour).padStart(2, "0")}h`,
        isNow,
        temp: Math.round(t),
        rainProb: Math.max(0, Math.min(100, rowRain)),
        precipMm: rowPrecip !== undefined && rowPrecip > 0 ? Math.round(rowPrecip * 10) / 10 : undefined,
        icon: rowIcon,
        summary: rowSum,
      });
    }

    const dk = rowParts.dayKey;
    let bucket = dayBuckets.get(dk);
    if (!bucket) {
      bucket = {
        weekdayShort: rowParts.weekdayShort,
        dayNum: rowParts.day,
        temps: [],
        maxRain: 0,
        precipSum: 0,
        icons: [],
        summaries: [],
      };
      dayBuckets.set(dk, bucket);
    }
    bucket.temps.push(t);
    if (rowRain > bucket.maxRain) bucket.maxRain = Math.max(0, Math.min(100, rowRain));
    if (rowPrecip && rowPrecip > 0) bucket.precipSum += rowPrecip;
    if (rowWind !== undefined) {
      bucket.maxWind = bucket.maxWind === undefined ? rowWind : Math.max(bucket.maxWind, rowWind);
    }
    if (rowParts.hour >= 9 && rowParts.hour <= 17) {
      bucket.icons.push(rowIcon);
      bucket.summaries.push(rowSum);
    } else if (bucket.icons.length === 0) {
      bucket.icons.push(rowIcon);
      bucket.summaries.push(rowSum);
    }
  }

  const todayKey = nowParts.dayKey;
  const rainProb =
    asNum(cur.precipitation_probability_pct ?? cur.precipitation_probability) ??
    upcoming[0]?.rainProb;

  const rawDaily = (
    Array.isArray(res?.daily)
      ? res.daily
      : Array.isArray(openMeteo.daily)
        ? openMeteo.daily
        : []
  ) as Array<Record<string, unknown>>;

  let daily: WeatherDayPoint[] = [];
  if (rawDaily.length > 0) {
    daily = rawDaily
      .filter((d) => typeof d.date === "string" && d.date >= todayKey)
      .slice(0, 7)
      .map((d) => {
        const dk = String(d.date);
        // Use UTC noon to derive exact calendar weekday/day regardless of host TZ
        const noonUtc = parseIsoDate(`${dk}T12:00:00Z`);
        const dp = noonUtc ? getPartsInTimeZone(noonUtc, "UTC") : nowParts;
        const dSum = String(d.condition || summary);
        const low = asNum(d.temp_min_c);
        const high = asNum(d.temp_max_c);
        if (low === undefined || high === undefined) return null;
        return {
          dateKey: dk,
          label: dk === todayKey ? "Today" : dp.weekdayShort,
          shortDate: String(dp.day),
          low: Math.round(low),
          high: Math.round(high),
          rainProb: Math.max(0, Math.min(100, Math.round(asNum(d.precipitation_probability_max_pct) ?? 0))),
          precipMm: asNum(d.precipitation_sum_mm),
          windMaxKmh: asNum(d.wind_speed_max_kmh),
          sunrise: formatClockOnly(d.sunrise),
          sunset: formatClockOnly(d.sunset),
          summary: dSum,
          icon: classifyWeatherIcon(dSum, 12),
        } as WeatherDayPoint;
      })
      .filter((x): x is WeatherDayPoint => x !== null);
  } else {
    daily = Array.from(dayBuckets.entries())
      .sort(([a], [b]) => a.localeCompare(b))
      .filter(([k]) => k >= todayKey)
      .slice(0, 7)
      .map(([dk, b]) => {
        const counts = new Map<WeatherIconKind, number>();
        for (const ic of b.icons) counts.set(ic, (counts.get(ic) ?? 0) + 1);
        let topIcon: WeatherIconKind = b.icons[0] ?? classifyWeatherIcon(summary, 12);
        let topCount = -1;
        for (const [ic, c] of counts) {
          if (c > topCount) {
            topIcon = ic;
            topCount = c;
          }
        }
        return {
          dateKey: dk,
          label: dk === todayKey ? "Today" : b.weekdayShort,
          shortDate: String(b.dayNum),
          low: Math.round(Math.min(...b.temps)),
          high: Math.round(Math.max(...b.temps)),
          rainProb: b.maxRain,
          precipMm: b.precipSum > 0 ? Math.round(b.precipSum * 10) / 10 : undefined,
          windMaxKmh: b.maxWind !== undefined ? Math.round(b.maxWind) : undefined,
          summary: b.summaries[0] || summary,
          icon: topIcon,
        };
      });
  }

  const updatedLabel = nowDate.toLocaleTimeString("en-US", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });

  const insight = deriveWeatherInsight({
    temp,
    feelsLike,
    humidityPct,
    windKmh,
    windCompass,
    hourly: upcoming,
  });

  const freshFlag = String(openMeteo.freshness || res?.freshness || "").toLowerCase();
  const alerts = extractOfficialWeatherAlerts(res, [
    savedLoc?.subtitle ?? "",
    savedLoc?.label ?? "",
    String(locObj.display || locObj.name || fallbackLocation),
  ]);

  const todayRow = daily.find((d) => d.dateKey === todayKey) ?? daily[0];

  return {
    locationId: savedLoc?.id,
    locationLabel: savedLoc?.label,
    locationSubtitle: savedLoc?.subtitle,
    latitude: savedLoc?.latitude ?? asNum(locObj.latitude),
    longitude: savedLoc?.longitude ?? asNum(locObj.longitude),
    loc,
    timezone,
    localClockLabel: formatLocalClockDiff(nowDate, timezone),
    temp,
    feelsLike,
    humidityPct,
    windKmh,
    windDirDeg,
    windCompass,
    rainProb,
    precipMm,
    uvIndex,
    visibilityKm,
    sunrise: todayRow?.sunrise,
    sunset: todayRow?.sunset,
    summary,
    icon: classifyWeatherIcon(summary, nowParts.hour),
    insight,
    updatedLabel,
    fetchedAtMs: nowMs,
    providerSource:
      opts.providerSource ||
      (typeof res?.provider_source === "string" ? res.provider_source : "AOI · Open-Meteo"),
    hourly: upcoming,
    daily,
    alerts,
    stale: freshFlag === "stale" || freshFlag === "stale_cache",
  };
}
