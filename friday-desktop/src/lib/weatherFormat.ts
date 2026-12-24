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
  temp: number;
  rainProb: number;
  icon: WeatherIconKind;
  summary: string;
}

export interface WeatherDayPoint {
  label: string;
  low: number;
  high: number;
  rainProb: number;
  icon: WeatherIconKind;
}

export interface ParsedWeatherBrief {
  loc: string;
  temp?: number;
  feelsLike?: number;
  humidityPct?: number;
  windKmh?: number;
  rainProb?: number;
  summary: string;
  icon: WeatherIconKind;
  updatedLabel?: string;
  hourly: WeatherHourPoint[];
  daily: WeatherDayPoint[];
  offline?: boolean;
}

function asNum(v: unknown): number | undefined {
  if (typeof v === "number" && Number.isFinite(v)) return v;
  if (typeof v === "string" && v.trim() !== "") {
    const n = Number(v);
    if (Number.isFinite(n)) return n;
  }
  return undefined;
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

function parseHourFromIso(iso: string): Date | null {
  if (!iso) return null;
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? null : d;
}

function localDayKey(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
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
  const summary = String(cur.condition || cur.weather_label || cur.summary || "Clear");
  const nowDate = new Date(nowMs);
  const temp = asNum(cur.temperature_c ?? cur.temp_c ?? cur.temperature ?? res?.temperature_c ?? res?.temp_c);
  const feelsLike = asNum(cur.apparent_temperature_c ?? cur.feels_like_c ?? cur.feels_like);
  const humidityPct = asNum(cur.humidity_pct ?? cur.relative_humidity_pct);
  const windKmh = asNum(cur.wind_speed_kmh ?? cur.wind_kmh);
  const rainProb = asNum(cur.precipitation_probability_pct ?? cur.precipitation_probability);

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
    { date: Date; temps: number[]; maxRain: number; icons: WeatherIconKind[] }
  >();

  for (const row of rawHourly) {
    const t = asNum(row.temperature_c ?? row.temp_c);
    const validAt = String(row.valid_at || row.time || "");
    const dt = parseHourFromIso(validAt);
    if (!dt || t === undefined) continue;
    const rowSum = String(row.condition || row.summary || summary);
    const rowRain = Math.round(asNum(row.precipitation_probability_pct ?? row.precipitation_probability) ?? 0);
    const rowIcon = classifyWeatherIcon(rowSum, dt.getHours());

    if (dt.getTime() >= nowMs - 30 * 60_000 && upcoming.length < 6) {
      upcoming.push({
        timeLabel: `${String(dt.getHours()).padStart(2, "0")}h`,
        temp: Math.round(t),
        rainProb: rowRain,
        icon: rowIcon,
        summary: rowSum,
      });
    }

    const dk = localDayKey(dt);
    let bucket = dayBuckets.get(dk);
    if (!bucket) {
      bucket = { date: dt, temps: [], maxRain: 0, icons: [] };
      dayBuckets.set(dk, bucket);
    }
    bucket.temps.push(t);
    if (rowRain > bucket.maxRain) bucket.maxRain = rowRain;
    if (dt.getHours() >= 9 && dt.getHours() <= 17) {
      bucket.icons.push(rowIcon);
    } else if (bucket.icons.length === 0) {
      bucket.icons.push(rowIcon);
    }
  }

  const todayKey = localDayKey(nowDate);
  const daily: WeatherDayPoint[] = Array.from(dayBuckets.entries())
    .sort(([a], [b]) => a.localeCompare(b))
    .filter(([k]) => k >= todayKey)
    .slice(0, 4)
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
        label: dk === todayKey ? "Today" : b.date.toLocaleDateString("en-US", { weekday: "short" }),
        low: Math.round(Math.min(...b.temps)),
        high: Math.round(Math.max(...b.temps)),
        rainProb: b.maxRain,
        icon: topIcon,
      };
    });

  const updatedLabel = nowDate.toLocaleTimeString("en-US", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });

  return {
    loc,
    temp,
    feelsLike,
    humidityPct,
    windKmh,
    rainProb,
    summary,
    icon: classifyWeatherIcon(summary, nowDate.getHours()),
    updatedLabel,
    hourly: upcoming,
    daily,
  };
}
