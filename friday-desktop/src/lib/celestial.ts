/**
 * Pure solar/lunar horizon sine-wave geometry & real synodic moon phase helpers
 * for the Friday Island Prayer widget.
 * Preserves the existing WIB prayer schedule verbatim — never invents prayer times.
 */

export type CelestialPhase = "dawn" | "morning" | "midday" | "afternoon" | "sunset" | "night";

export type PrayerPointStatus = "past" | "current" | "next" | "upcoming";

export interface PrayerScheduleItem {
  name: string;
  time: string;
  totalMin: number;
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

/** Existing canonical WIB prayer schedule source (kept intact verbatim). */
export const PRAYER_SCHEDULE_WIB = [
  { name: "Subuh", time: "04:15" },
  { name: "Dzuhur", time: "11:51" },
  { name: "Ashar", time: "15:16" },
  { name: "Maghrib", time: "18:04" },
  { name: "Isya", time: "19:19" },
] as const;

/** Fixed geometric bounds for the full 24h sine-wave horizon diagram. */
export const CELESTIAL_VIEWBOX = {
  width: 420,
  height: 82,
  x0: 14,
  x1: 400,
  horizonY: 42,
  amp: 29,
} as const;

/**
 * Prayer anchors mapped onto the canonical cosine horizon curve:
 * - t=0.00 (00:00): bottom night trough (below horizon)
 * - t=0.25 (Subuh): rising horizon crossing
 * - t=0.50 (Dzuhur): upper solar noon crest
 * - t=0.64 (Ashar): afternoon descent
 * - t=0.75 (Maghrib): setting horizon crossing
 * - t=0.87 (Isya): post-dusk night descent
 * - t=1.00 (24:00): bottom night trough
 */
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

/**
 * Generates an SVG path for the illuminated portion of a moon disc centered at (0, 0) with radius r.
 */
export function buildMoonPhasePath(phase01: number, r = 5.2): string {
  const p = ((phase01 % 1) + 1) % 1;
  if (p < 0.02 || p > 0.98) return ""; // New moon
  if (p > 0.48 && p < 0.52) {
    return `M 0 ${-r} A ${r} ${r} 0 1 1 0 ${r} A ${r} ${r} 0 1 1 0 ${-r} Z`; // Full moon
  }
  const waxing = p < 0.5;
  // Terminator horizontal ellipse radius scales with |cos(2πp)|
  const rx = Math.max(0.05, Math.abs(Math.cos(2 * Math.PI * p)) * r);
  const outerSweep = waxing ? 1 : 0;
  // When crescent (<0.25 or >0.75), inner arc bows toward lit side; when gibbous, bows away
  const isCrescent = p < 0.25 || p > 0.75;
  const innerSweep = waxing ? (isCrescent ? 0 : 1) : isCrescent ? 1 : 0;
  return [
    `M 0 ${(-r).toFixed(2)}`,
    `A ${r.toFixed(2)} ${r.toFixed(2)} 0 0 ${outerSweep} 0 ${r.toFixed(2)}`,
    `A ${rx.toFixed(2)} ${r.toFixed(2)} 0 0 ${innerSweep} 0 ${(-r).toFixed(2)}`,
    "Z",
  ].join(" ");
}

export function shiftPrayerSchedule(shiftMin = 0): PrayerScheduleItem[] {
  return PRAYER_SCHEDULE_WIB.map((p) => {
    const [hh, mm] = p.time.split(":").map(Number);
    const shifted = (((hh * 60 + mm + shiftMin) % 1440) + 1440) % 1440;
    const sh = String(Math.floor(shifted / 60)).padStart(2, "0");
    const sm = String(shifted % 60).padStart(2, "0");
    return { name: p.name, time: `${sh}:${sm}`, totalMin: shifted };
  });
}

export function computeNextPrayerCountdown(
  now: Date,
  shiftMin = 0,
): PrayerScheduleItem & { countdown: string } {
  const schedule = shiftPrayerSchedule(shiftMin);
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

/**
 * Full 24-hour cosine horizon curve:
 * t=0 trough -> t=0.25 rising crossing -> t=0.50 peak -> t=0.75 setting crossing -> t=1 trough.
 */
export function evalHorizonArc(t: number): ArcPoint {
  const clamped = Math.max(0, Math.min(1, t));
  const { x0, x1, horizonY, amp } = CELESTIAL_VIEWBOX;
  return {
    x: x0 + (x1 - x0) * clamped,
    y: horizonY + amp * Math.cos(2 * Math.PI * clamped),
  };
}

/** Returns SVG stroke path for the full sine wave or a prefix from 0..endT. */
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

/**
 * Builds closed polygon SVG paths for the shaded nocturnal area between the horizon line
 * and the sine wave wherever the curve sits below the horizon (elapsed up to `endT`).
 */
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

/** Maps current local minute (0..1440) smoothly onto the 24h prayer-anchored sine curve. */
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

export function computeCelestialState(now: Date, shiftMin = 0): CelestialState {
  const schedule = shiftPrayerSchedule(shiftMin);
  const next = computeNextPrayerCountdown(now, shiftMin);
  const curMin = now.getHours() * 60 + now.getMinutes() + now.getSeconds() / 60;
  const phase = resolveCelestialPhase(curMin, schedule);
  const meta = PHASE_PALETTE[phase];
  const progress = interpolateCurveT(curMin, schedule);
  const body = evalHorizonArc(progress);
  const sunBelowHorizon = progress < 0.25 || progress > 0.75;

  // Real synodic lunar phase + physically grounded angular offset from the Sun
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
