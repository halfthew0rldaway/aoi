/**
 * Offline Kemenag RI solar-equation prayer calculator, full 24h sine-wave horizon geometry,
 * and real synodic moon phase helpers for the Friday Island Prayer widget.
 * Zero network dependency — supports Indonesian cities across WIB/WITA/WIT accurately.
 */

export type CelestialPhase = "dawn" | "morning" | "midday" | "afternoon" | "sunset" | "night";

export type PrayerPointStatus = "past" | "current" | "next" | "upcoming";

export interface PrayerScheduleItem {
  name: string;
  time: string;
  totalMin: number;
}

export interface PrayerCityCoords {
  name: string;
  lat: number;
  lon: number;
  tzHours: number;
  tzLabel: "WIB" | "WITA" | "WIT";
}

export interface ArcPoint {
  x: number;
  y: number;
}

export interface PrayerArcNode extends PrayerScheduleItem {
  t: number; // normalized 0..1 along the 24h sine wave
  x: number;
  y: number;
  status: PrayerPointStatus;
}

export interface MoonPhaseInfo {
  phase01: number; // 0 = new moon, 0.25 = first quarter, 0.5 = full, 0.75 = last quarter
  illuminationPct: number;
  name: string;
  isWaxing: boolean;
}

export interface CelestialState {
  phase: CelestialPhase;
  phaseLabel: string;
  isNight: boolean;
  cityLabel: string;
  tzLabel: "WIB" | "WITA" | "WIT";
  progress: number; // 0..1 normalized 24h solar position on sine wave
  body: ArcPoint;
  sunBelowHorizon: boolean;
  moon: MoonPhaseInfo;
  moonT: number; // 0..1 normalized moon position on the same horizon curve
  moonPoint: ArcPoint;
  moonBelowHorizon: boolean;
  nodes: PrayerArcNode[];
  currentName: string | null;
  next: PrayerScheduleItem & { countdown: string };
  accentHex: string;
  arcStrokeHex: string;
  sunFillHex: string;
  nightFillHex: string;
}

/** Legacy baseline kept exported for reference/fallback compatibility. */
export const PRAYER_SCHEDULE_WIB = [
  { name: "Subuh", time: "04:15" },
  { name: "Dzuhur", time: "11:51" },
  { name: "Ashar", time: "15:16" },
  { name: "Maghrib", time: "18:04" },
  { name: "Isya", time: "19:19" },
] as const;

export const PRAYER_CITIES: Record<string, PrayerCityCoords> = {
  bekasi: { name: "Bekasi", lat: -6.2383, lon: 106.9756, tzHours: 7, tzLabel: "WIB" },
  jakarta: { name: "Jakarta", lat: -6.2088, lon: 106.8456, tzHours: 7, tzLabel: "WIB" },
  bogor: { name: "Bogor", lat: -6.5971, lon: 106.806, tzHours: 7, tzLabel: "WIB" },
  depok: { name: "Depok", lat: -6.4025, lon: 106.7942, tzHours: 7, tzLabel: "WIB" },
  tangerang: { name: "Tangerang", lat: -6.1783, lon: 106.6319, tzHours: 7, tzLabel: "WIB" },
  cikarang: { name: "Cikarang", lat: -6.2833, lon: 107.1525, tzHours: 7, tzLabel: "WIB" },
  bandung: { name: "Bandung", lat: -6.9175, lon: 107.6191, tzHours: 7, tzLabel: "WIB" },
  semarang: { name: "Semarang", lat: -6.9667, lon: 110.4167, tzHours: 7, tzLabel: "WIB" },
  yogyakarta: { name: "Yogyakarta", lat: -7.7956, lon: 110.3695, tzHours: 7, tzLabel: "WIB" },
  surabaya: { name: "Surabaya", lat: -7.2575, lon: 112.7521, tzHours: 7, tzLabel: "WIB" },
  malang: { name: "Malang", lat: -7.9666, lon: 112.6326, tzHours: 7, tzLabel: "WIB" },
  medan: { name: "Medan", lat: 3.5952, lon: 98.6722, tzHours: 7, tzLabel: "WIB" },
  palembang: { name: "Palembang", lat: -2.9761, lon: 104.7754, tzHours: 7, tzLabel: "WIB" },
  padang: { name: "Padang", lat: -0.9471, lon: 100.4172, tzHours: 7, tzLabel: "WIB" },
  batam: { name: "Batam", lat: 1.0456, lon: 104.0305, tzHours: 7, tzLabel: "WIB" },
  pontianak: { name: "Pontianak", lat: -0.0263, lon: 109.3425, tzHours: 7, tzLabel: "WIB" },
  makassar: { name: "Makassar", lat: -5.1477, lon: 119.4327, tzHours: 8, tzLabel: "WITA" },
  balikpapan: { name: "Balikpapan", lat: -1.2379, lon: 116.8529, tzHours: 8, tzLabel: "WITA" },
  banjarmasin: { name: "Banjarmasin", lat: -3.3194, lon: 114.5908, tzHours: 8, tzLabel: "WITA" },
  denpasar: { name: "Denpasar", lat: -8.6705, lon: 115.2126, tzHours: 8, tzLabel: "WITA" },
  bali: { name: "Bali", lat: -8.6705, lon: 115.2126, tzHours: 8, tzLabel: "WITA" },
  manado: { name: "Manado", lat: 1.4748, lon: 124.8421, tzHours: 8, tzLabel: "WITA" },
  jayapura: { name: "Jayapura", lat: -2.5916, lon: 140.669, tzHours: 9, tzLabel: "WIT" },
};

export function resolvePrayerCity(city?: string): PrayerCityCoords {
  const key = (city || "").trim().toLowerCase();
  if (key && PRAYER_CITIES[key]) return PRAYER_CITIES[key];
  for (const [k, coords] of Object.entries(PRAYER_CITIES)) {
    if (key && key.includes(k)) return coords;
  }
  return PRAYER_CITIES.bekasi;
}

const DEG = Math.PI / 180;
const RAD = 180 / Math.PI;

function fixAngle(a: number): number {
  return ((a % 360) + 360) % 360;
}

function fixHour(h: number): number {
  return ((h % 24) + 24) % 24;
}

function julianDate(year: number, month: number, day: number): number {
  let y = year;
  let m = month;
  if (m <= 2) {
    y -= 1;
    m += 12;
  }
  const A = Math.floor(y / 100);
  const B = 2 - A + Math.floor(A / 4);
  return Math.floor(365.25 * (y + 4716)) + Math.floor(30.6001 * (m + 1)) + day + B - 1524.5;
}

function sunPosition(jd: number): { declDeg: number; eqtHours: number } {
  const D = jd - 2451545.0;
  const g = fixAngle(357.529 + 0.98560028 * D);
  const q = fixAngle(280.459 + 0.98564736 * D);
  const L = fixAngle(q + 1.915 * Math.sin(g * DEG) + 0.02 * Math.sin(2 * g * DEG));
  const e = 23.439 - 0.00000036 * D;
  const RA = Math.atan2(Math.cos(e * DEG) * Math.sin(L * DEG), Math.cos(L * DEG)) * RAD / 15;
  const eqtHours = q / 15 - fixHour(RA);
  const declDeg = Math.asin(Math.sin(e * DEG) * Math.sin(L * DEG)) * RAD;
  return { declDeg, eqtHours };
}

function hourAngleHours(latDeg: number, declDeg: number, altDeg: number): number {
  const num = Math.sin(altDeg * DEG) - Math.sin(latDeg * DEG) * Math.sin(declDeg * DEG);
  const den = Math.cos(latDeg * DEG) * Math.cos(declDeg * DEG);
  const ratio = Math.max(-1, Math.min(1, num / den));
  return (Math.acos(ratio) * RAD) / 15;
}

function fmtMinutes(totalMinRaw: number): { time: string; totalMin: number } {
  const totalMin = ((Math.round(totalMinRaw) % 1440) + 1440) % 1440;
  const hh = String(Math.floor(totalMin / 60)).padStart(2, "0");
  const mm = String(totalMin % 60).padStart(2, "0");
  return { time: `${hh}:${mm}`, totalMin };
}

/**
 * Deterministic Kemenag RI solar-equation prayer calculation (zero external API).
 * Angles: Subuh -20°, Maghrib -0.833°, Isya -18°, Ashar Shafi'i shadow=1, +2m ihtiyat.
 */
export function computeDailyPrayerSchedule(
  date: Date,
  city?: string,
  shiftMin = 0,
): { city: PrayerCityCoords; items: PrayerScheduleItem[] } {
  const coords = resolvePrayerCity(city);
  const jd = julianDate(date.getFullYear(), date.getMonth() + 1, date.getDate()) - coords.lon / (15 * 24);
  const { declDeg, eqtHours } = sunPosition(jd);

  // Solar noon in local clock hours
  const transitHours = 12 + coords.tzHours - coords.lon / 15 - eqtHours;
  const fajrDelta = hourAngleHours(coords.lat, declDeg, -20.0);
  const maghribDelta = hourAngleHours(coords.lat, declDeg, -0.833);
  const ishaDelta = hourAngleHours(coords.lat, declDeg, -18.0);
  const asrAltDeg = Math.atan(1 / (1 + Math.tan(Math.abs(coords.lat - declDeg) * DEG))) * RAD;
  const asrDelta = hourAngleHours(coords.lat, declDeg, asrAltDeg);

  const ihtiyatMin = 2;
  const raw: Array<[string, number]> = [
    ["Subuh", (transitHours - fajrDelta) * 60 + ihtiyatMin + shiftMin],
    ["Dzuhur", transitHours * 60 + ihtiyatMin + shiftMin],
    ["Ashar", (transitHours + asrDelta) * 60 + ihtiyatMin + shiftMin],
    ["Maghrib", (transitHours + maghribDelta) * 60 + ihtiyatMin + shiftMin],
    ["Isya", (transitHours + ishaDelta) * 60 + ihtiyatMin + shiftMin],
  ];
  return {
    city: coords,
    items: raw.map(([name, m]) => ({ name, ...fmtMinutes(m) })),
  };
}

/** Fixed geometric bounds for the full 24h sine-wave horizon diagram. */
export const CELESTIAL_VIEWBOX = {
  width: 420,
  height: 82,
  x0: 14,
  x1: 400,
  horizonY: 42,
  amp: 29,
} as const;

const ANCHOR_T = [0.25, 0.5, 0.64, 0.75, 0.87] as const;

const PHASE_PALETTE: Record<
  CelestialPhase,
  { label: string; accent: string; stroke: string; sun: string; isNight: boolean }
> = {
  dawn: { label: "Sunrise", accent: "#d89b6e", stroke: "#c98b61", sun: "#d6a06c", isNight: false },
  morning: { label: "Morning", accent: "#d8b46d", stroke: "#c6a462", sun: "#dfbe75", isNight: false },
  midday: { label: "Midday", accent: "#e0c77e", stroke: "#c7ad69", sun: "#e5cb82", isNight: false },
  afternoon: { label: "Afternoon", accent: "#d3a16a", stroke: "#bd8f5e", sun: "#d9a96f", isNight: false },
  sunset: { label: "Sunset", accent: "#cb826b", stroke: "#b8745f", sun: "#ce876d", isNight: false },
  night: { label: "Night", accent: "#8fa2cf", stroke: "#6c7ea8", sun: "#b98761", isNight: true },
};

const SYNODIC_MONTH_DAYS = 29.530588853;
const KNOWN_NEW_MOON_MS = Date.UTC(2000, 0, 6, 18, 14, 0);

export function computeMoonPhase(date: Date): MoonPhaseInfo {
  const days = (date.getTime() - KNOWN_NEW_MOON_MS) / 86_400_000;
  const phase01 = (((days % SYNODIC_MONTH_DAYS) + SYNODIC_MONTH_DAYS) % SYNODIC_MONTH_DAYS) / SYNODIC_MONTH_DAYS;
  const illuminationPct = Math.round(((1 - Math.cos(2 * Math.PI * phase01)) / 2) * 100);
  const isWaxing = phase01 < 0.5;
  let name = "New moon";
  if (phase01 < 0.04 || phase01 >= 0.96) name = "New moon";
  else if (phase01 < 0.22) name = "Waxing crescent";
  else if (phase01 < 0.28) name = "First quarter";
  else if (phase01 < 0.46) name = "Waxing gibbous";
  else if (phase01 < 0.54) name = "Full moon";
  else if (phase01 < 0.72) name = "Waning gibbous";
  else if (phase01 < 0.78) name = "Last quarter";
  else name = "Waning crescent";
  return { phase01, illuminationPct, name, isWaxing };
}

export function buildMoonPhasePath(phase01: number, r = 5.2): string {
  const p = ((phase01 % 1) + 1) % 1;
  if (p < 0.02 || p > 0.98) return "";
  if (p > 0.48 && p < 0.52) {
    return `M 0 ${-r} A ${r} ${r} 0 1 1 0 ${r} A ${r} ${r} 0 1 1 0 ${-r} Z`;
  }
  const waxing = p < 0.5;
  const rx = Math.max(0.05, Math.abs(Math.cos(2 * Math.PI * p)) * r);
  const outerSweep = waxing ? 1 : 0;
  const isCrescent = p < 0.25 || p > 0.75;
  const innerSweep = waxing ? (isCrescent ? 0 : 1) : isCrescent ? 1 : 0;
  return [
    `M 0 ${(-r).toFixed(2)}`,
    `A ${r.toFixed(2)} ${r.toFixed(2)} 0 0 ${outerSweep} 0 ${r.toFixed(2)}`,
    `A ${rx.toFixed(2)} ${r.toFixed(2)} 0 0 ${innerSweep} 0 ${(-r).toFixed(2)}`,
    "Z",
  ].join(" ");
}

export function shiftPrayerSchedule(shiftMin = 0, city?: string, date?: Date): PrayerScheduleItem[] {
  if (city || date) {
    return computeDailyPrayerSchedule(date || new Date(), city, shiftMin).items;
  }
  return PRAYER_SCHEDULE_WIB.map((p) => {
    const [hh, mm] = p.time.split(":").map(Number);
    return { name: p.name, ...fmtMinutes(hh * 60 + mm + shiftMin) };
  });
}

export function computeNextPrayerCountdown(
  now: Date,
  shiftMin = 0,
  city?: string,
): PrayerScheduleItem & { countdown: string } {
  const { items: schedule } = computeDailyPrayerSchedule(now, city, shiftMin);
  const curSec = now.getHours() * 3600 + now.getMinutes() * 60 + now.getSeconds();
  for (const p of schedule) {
    const targetSec = p.totalMin * 60;
    if (targetSec > curSec) {
      const diff = targetSec - curSec;
      return {
        ...p,
        countdown: `${Math.floor(diff / 3600)}h ${Math.floor((diff % 3600) / 60)}m`,
      };
    }
  }
  const first = schedule[0];
  const diff = 24 * 3600 - curSec + first.totalMin * 60;
  return {
    ...first,
    countdown: `${Math.floor(diff / 3600)}h ${Math.floor((diff % 3600) / 60)}m`,
  };
}

export function evalHorizonArc(t: number): ArcPoint {
  const clamped = Math.max(0, Math.min(1, t));
  const { x0, x1, horizonY, amp } = CELESTIAL_VIEWBOX;
  return {
    x: x0 + (x1 - x0) * clamped,
    y: horizonY + amp * Math.cos(2 * Math.PI * clamped),
  };
}

export function buildArcPath(endT = 1, steps = 64): string {
  const clamped = Math.max(0, Math.min(1, endT));
  if (clamped <= 0) return "";
  const count = Math.max(2, Math.round(steps * clamped));
  const parts: string[] = [];
  for (let i = 0; i <= count; i++) {
    const pt = evalHorizonArc((i / count) * clamped);
    parts.push(`${i === 0 ? "M" : "L"} ${pt.x.toFixed(1)} ${pt.y.toFixed(1)}`);
  }
  return parts.join(" ");
}

export function buildBelowHorizonFillPaths(endT: number, steps = 64): string[] {
  const clamped = Math.max(0, Math.min(1, endT));
  if (clamped <= 0) return [];
  const { horizonY } = CELESTIAL_VIEWBOX;
  const ranges: Array<[number, number]> = [
    [0, Math.min(clamped, 0.25)],
    [0.75, Math.min(clamped, 1.0)],
  ];
  const paths: string[] = [];
  for (const [start, end] of ranges) {
    if (end <= start + 0.004) continue;
    const count = Math.max(4, Math.round(steps * (end - start)));
    const p0 = evalHorizonArc(start);
    const pEnd = evalHorizonArc(end);
    const seg: string[] = [`M ${p0.x.toFixed(1)} ${horizonY.toFixed(1)}`];
    for (let i = 0; i <= count; i++) {
      const pt = evalHorizonArc(start + ((end - start) * i) / count);
      seg.push(`L ${pt.x.toFixed(1)} ${pt.y.toFixed(1)}`);
    }
    seg.push(`L ${pEnd.x.toFixed(1)} ${horizonY.toFixed(1)}`, "Z");
    paths.push(seg.join(" "));
  }
  return paths;
}

export function interpolateCurveT(curMin: number, schedule: PrayerScheduleItem[]): number {
  const m = ((curMin % 1440) + 1440) % 1440;
  if (schedule.length < 5) return m / 1440;
  const knots: Array<[number, number]> = [
    [0, 0],
    [schedule[0].totalMin, ANCHOR_T[0]],
    [schedule[1].totalMin, ANCHOR_T[1]],
    [schedule[2].totalMin, ANCHOR_T[2]],
    [schedule[3].totalMin, ANCHOR_T[3]],
    [schedule[4].totalMin, ANCHOR_T[4]],
    [1440, 1],
  ];
  for (let i = 0; i < knots.length - 1; i++) {
    const [m0, t0] = knots[i];
    const [m1, t1] = knots[i + 1];
    if (m >= m0 && m <= m1) {
      const frac = (m - m0) / Math.max(1, m1 - m0);
      return t0 + (t1 - t0) * frac;
    }
  }
  return 0;
}

export function resolveCelestialPhase(curMin: number, schedule: PrayerScheduleItem[]): CelestialPhase {
  const subuh = schedule[0]?.totalMin ?? 255;
  const dzuhur = schedule[1]?.totalMin ?? 711;
  const ashar = schedule[2]?.totalMin ?? 916;
  const maghrib = schedule[3]?.totalMin ?? 1084;
  const isya = schedule[4]?.totalMin ?? 1159;

  if (curMin < subuh || curMin >= isya) return "night";
  if (curMin < subuh + 105) return "dawn";
  if (curMin < dzuhur - 45) return "morning";
  if (curMin < ashar - 15) return "midday";
  if (curMin < maghrib - 35) return "afternoon";
  return "sunset";
}

export function computeCelestialState(now: Date, shiftMin = 0, city?: string): CelestialState {
  const { city: coords, items: schedule } = computeDailyPrayerSchedule(now, city, shiftMin);
  const next = computeNextPrayerCountdown(now, shiftMin, city);
  const curMin = now.getHours() * 60 + now.getMinutes() + now.getSeconds() / 60;
  const phase = resolveCelestialPhase(curMin, schedule);
  const meta = PHASE_PALETTE[phase];
  const progress = interpolateCurveT(curMin, schedule);
  const body = evalHorizonArc(progress);
  const sunBelowHorizon = progress < 0.25 || progress > 0.75;

  const moon = computeMoonPhase(now);
  const moonT = (((progress - moon.phase01) % 1) + 1) % 1;
  const moonPoint = evalHorizonArc(moonT);
  const moonBelowHorizon = moonT < 0.25 || moonT > 0.75;

  let currentName: string | null = null;
  for (let i = schedule.length - 1; i >= 0; i--) {
    if (curMin >= schedule[i].totalMin) {
      currentName = schedule[i].name;
      break;
    }
  }
  if (!currentName && curMin < (schedule[0]?.totalMin ?? 0)) {
    currentName = schedule[schedule.length - 1]?.name ?? null;
  }

  const nodes: PrayerArcNode[] = schedule.map((item, idx) => {
    const t = ANCHOR_T[idx] ?? idx / Math.max(1, schedule.length - 1);
    const pt = evalHorizonArc(t);
    let status: PrayerPointStatus = "upcoming";
    if (item.name === next.name) status = "next";
    else if (item.name === currentName) status = "current";
    else if (curMin >= item.totalMin) status = "past";
    return { ...item, t, x: pt.x, y: pt.y, status };
  });

  return {
    phase,
    phaseLabel: meta.label,
    isNight: meta.isNight,
    cityLabel: coords.name,
    tzLabel: coords.tzLabel,
    progress,
    body,
    sunBelowHorizon,
    moon,
    moonT,
    moonPoint,
    moonBelowHorizon,
    nodes,
    currentName,
    next,
    accentHex: meta.accent,
    arcStrokeHex: meta.stroke,
    sunFillHex: meta.sun,
    nightFillHex: "#444c8c",
  };
}
