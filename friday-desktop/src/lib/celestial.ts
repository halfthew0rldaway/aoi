/**
 * Pure solar/lunar horizon geometry & day-phase helpers for the Prayer widget.
 * Uses the existing WIB prayer schedule verbatim — never invents or replaces times.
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
  t: number; // normalized 0..1 along the horizon curve
  x: number;
  y: number;
  status: PrayerPointStatus;
}

export interface CelestialState {
  phase: CelestialPhase;
  phaseLabel: string;
  isNight: boolean;
  progress: number; // 0..1 along solar arc (day) or lunar arc (night)
  body: ArcPoint;
  nodes: PrayerArcNode[];
  currentName: string | null;
  next: PrayerScheduleItem & { countdown: string };
  accentHex: string;
  arcStrokeHex: string;
}

/** Existing canonical WIB prayer schedule source (kept intact verbatim). */
export const PRAYER_SCHEDULE_WIB = [
  { name: "Subuh", time: "04:15" },
  { name: "Dzuhur", time: "11:51" },
  { name: "Ashar", time: "15:16" },
  { name: "Maghrib", time: "18:04" },
  { name: "Isya", time: "19:19" },
] as const;

/** Fixed geometric bounds for the SVG celestial horizon curve. */
export const CELESTIAL_VIEWBOX = {
  width: 396,
  height: 76,
  x0: 26,
  x1: 370,
  horizonY: 54,
  apexY: 12,
} as const;

const PHASE_PALETTE: Record<CelestialPhase, { label: string; accent: string; stroke: string; isNight: boolean }> = {
  dawn: { label: "Sunrise", accent: "#d89b6e", stroke: "#c98b61", isNight: false },
  morning: { label: "Morning", accent: "#d8b46d", stroke: "#c6a462", isNight: false },
  midday: { label: "Midday", accent: "#dec47a", stroke: "#c7ad69", isNight: false },
  afternoon: { label: "Afternoon", accent: "#d3a16a", stroke: "#bd8f5e", isNight: false },
  sunset: { label: "Sunset", accent: "#cb826b", stroke: "#b8745f", isNight: false },
  night: { label: "Night", accent: "#8fa2cf", stroke: "#6f82ad", isNight: true },
};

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

/** Smooth quadratic Bézier point along the horizon arc (t = 0..1). */
export function evalHorizonArc(t: number): ArcPoint {
  const clamped = Math.max(0, Math.min(1, t));
  const { x0, x1, horizonY, apexY } = CELESTIAL_VIEWBOX;
  const cx = (x0 + x1) / 2;
  // Control point y so that curve apex at t=0.5 lands exactly at apexY
  const cy = 2 * apexY - horizonY;
  const inv = 1 - clamped;
  return {
    x: inv * inv * x0 + 2 * inv * clamped * cx + clamped * clamped * x1,
    y: inv * inv * horizonY + 2 * inv * clamped * cy + clamped * clamped * horizonY,
  };
}

/** Returns SVG path data for the full arc or a clipped prefix from 0..t. */
export function buildArcPath(endT = 1, steps = 36): string {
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
 * Evenly spaced prayer anchors along the curve keep labels crisp and legible
 * regardless of uneven daytime gaps (e.g., Maghrib → Isya is only 75 min).
 */
const ANCHOR_T = [0.04, 0.34, 0.56, 0.78, 0.96] as const;

export function interpolateCurveT(curMin: number, schedule: PrayerScheduleItem[]): number {
  if (schedule.length < 2) return 0;
  const first = schedule[0].totalMin;
  const last = schedule[schedule.length - 1].totalMin;
  if (curMin >= last || curMin < first) {
    // Night cycle: traverse smoothly back across the horizon between Isya and Subuh
    const nightSpan = 1440 - last + first;
    const elapsedNight = curMin >= last ? curMin - last : 1440 - last + curMin;
    const nt = Math.max(0, Math.min(1, elapsedNight / Math.max(1, nightSpan)));
    return nt;
  }
  for (let i = 0; i < schedule.length - 1; i++) {
    const a = schedule[i];
    const b = schedule[i + 1];
    if (curMin >= a.totalMin && curMin <= b.totalMin) {
      const local = (curMin - a.totalMin) / Math.max(1, b.totalMin - a.totalMin);
      return ANCHOR_T[i] + (ANCHOR_T[i + 1] - ANCHOR_T[i]) * local;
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

  // Determine currently active prayer window (the most recent passed prayer within the day)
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
    if (item.name === next.name) {
      status = "next";
    } else if (item.name === currentName) {
      status = "current";
    } else if (curMin >= item.totalMin) {
      status = "past";
    }
    return {
      ...item,
      t,
      x: pt.x,
      y: pt.y,
      status,
    };
  });

  return {
    phase,
    phaseLabel: meta.label,
    isNight: meta.isNight,
    progress,
    body,
    nodes,
    currentName,
    next,
    accentHex: meta.accent,
    arcStrokeHex: meta.stroke,
  };
}
