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

export interface ParsedWeatherBrief {
  loc: string;
  timezone?: string;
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
  summary: string;
  icon: WeatherIconKind;
  insight?: string;
  updatedLabel?: string;
  hourly: WeatherHourPoint[];
  daily: WeatherDayPoint[];
  offline?: boolean;
  stale?: boolean;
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
  if (cond.includes("heavy rain") || cond.includes("downpour")) return "heavy-rain";
  if (cond.includes("rain") || cond.includes("drizzle") || cond.includes("shower")) return "rain";
  if (cond.includes("snow") || cond.includes("sleet")) return "snow";
  if (cond.includes("partly")) return isNight ? "night-cloudy" : "partly";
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

function localDayKey(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function formatClockOnly(iso?: unknown): string | undefined {
  if (typeof iso !== "string" || !iso) return undefined;
  const m = iso.match(/T(\d{2}:\d{2})/);
  return m ? m[1] : undefined;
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

export function parseWeatherInspectResponse(
  res: Record<string, unknown> | null | undefined,
  fallbackLocation: string,
  nowMs = Date.now(),
): ParsedWeatherBrief {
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
  const loc = String(locObj.name || locObj.display || fallbackLocation);
  const timezone = typeof openMeteo.timezone === "string"
    ? openMeteo.timezone
    : typeof locObj.timezone === "string"
      ? locObj.timezone
      : undefined;
  const summary = String(cur.condition || cur.weather_label || cur.summary || "Clear");
  const nowDate = new Date(nowMs);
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
    { date: Date; temps: number[]; maxRain: number; precipSum: number; maxWind?: number; icons: WeatherIconKind[]; summaries: string[] }
  >();

  for (const row of rawHourly) {
    const t = asNum(row.temperature_c ?? row.temp_c);
    const validAt = String(row.valid_at || row.time || "");
    const dt = parseIsoDate(validAt);
    if (!dt || t === undefined) continue;
    const rowSum = String(row.condition || row.summary || summary);
    const rowRain = Math.round(asNum(row.precipitation_probability_pct ?? row.precipitation_probability) ?? 0);
    const rowPrecip = asNum(row.precipitation_mm ?? row.rain_mm);
    const rowWind = asNum(row.wind_speed_kmh);
    const rowIcon = classifyWeatherIcon(rowSum, dt.getHours());

    if (dt.getTime() >= nowMs - 45 * 60_000 && upcoming.length < 12) {
      const isNow = upcoming.length === 0;
      upcoming.push({
        timeLabel: isNow ? "Now" : `${String(dt.getHours()).padStart(2, "0")}h`,
        isNow,
        temp: Math.round(t),
        rainProb: rowRain,
        precipMm: rowPrecip !== undefined && rowPrecip > 0 ? Math.round(rowPrecip * 10) / 10 : undefined,
        icon: rowIcon,
        summary: rowSum,
      });
    }

    const dk = localDayKey(dt);
    let bucket = dayBuckets.get(dk);
    if (!bucket) {
      bucket = { date: dt, temps: [], maxRain: 0, precipSum: 0, icons: [], summaries: [] };
      dayBuckets.set(dk, bucket);
    }
    bucket.temps.push(t);
    if (rowRain > bucket.maxRain) bucket.maxRain = rowRain;
    if (rowPrecip && rowPrecip > 0) bucket.precipSum += rowPrecip;
    if (rowWind !== undefined) {
      bucket.maxWind = bucket.maxWind === undefined ? rowWind : Math.max(bucket.maxWind, rowWind);
    }
    if (dt.getHours() >= 9 && dt.getHours() <= 17) {
      bucket.icons.push(rowIcon);
      bucket.summaries.push(rowSum);
    } else if (bucket.icons.length === 0) {
      bucket.icons.push(rowIcon);
      bucket.summaries.push(rowSum);
    }
  }

  const todayKey = localDayKey(nowDate);
  const rainProb =
    asNum(cur.precipitation_probability_pct ?? cur.precipitation_probability) ??
    upcoming[0]?.rainProb;

  // Prefer provider's real normalized 7-day `daily` array when present; otherwise aggregate real `hourly`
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
        const dt = parseIsoDate(`${dk}T12:00:00`) ?? nowDate;
        const dSum = String(d.condition || summary);
        const low = asNum(d.temp_min_c);
        const high = asNum(d.temp_max_c);
        if (low === undefined || high === undefined) return null;
        return {
          dateKey: dk,
          label: dk === todayKey ? "Today" : dt.toLocaleDateString("en-US", { weekday: "short" }),
          shortDate: String(dt.getDate()),
          low: Math.round(low),
          high: Math.round(high),
          rainProb: Math.round(asNum(d.precipitation_probability_max_pct) ?? 0),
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
          label: dk === todayKey ? "Today" : b.date.toLocaleDateString("en-US", { weekday: "short" }),
          shortDate: String(b.date.getDate()),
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

  return {
    loc,
    timezone,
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
    summary,
    icon: classifyWeatherIcon(summary, nowDate.getHours()),
    insight,
    updatedLabel,
    hourly: upcoming,
    daily,
    stale: freshFlag === "stale" || freshFlag === "stale_cache",
  };
}
