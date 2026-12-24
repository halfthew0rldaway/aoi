/**
 * Local-date-aware Water Hydration Ledger.
 * Ensures daily reset follows local calendar YYYY-MM-DD (never UTC drift or stale yesterday totals),
 * supports add/remove/undo/reset and custom drink entries, and migrates legacy array storage cleanly.
 */
import { getLocalDateKey } from "./greetingMachine";

export interface WaterLogEntry {
  id: string;
  ml: number;
  time: string;
}

export interface WaterLedgerState {
  date: string; // local YYYY-MM-DD
  entries: WaterLogEntry[];
  updatedAt?: number; // epoch ms for deterministic LWW sync
}

export const WATER_LEDGER_STORAGE_KEY = "friday.desktop.waterlogs.v2";
export const MAX_WATER_ENTRIES = 24;
export const MIN_DRINK_ML = 25;
export const MAX_DRINK_ML = 2000;

export function getTotalWaterMl(ledger: WaterLedgerState): number {
  return ledger.entries.reduce((sum, entry) => sum + Math.max(0, Number(entry.ml) || 0), 0);
}

export function clampDrinkMl(raw: number): number | null {
  if (!Number.isFinite(raw)) return null;
  const rounded = Math.round(raw);
  if (rounded < MIN_DRINK_ML || rounded > MAX_DRINK_ML) return null;
  return rounded;
}

export function normalizeWaterLedger(raw: unknown, todayKey = getLocalDateKey()): WaterLedgerState {
  if (!raw) return { date: todayKey, entries: [] };

  // Migrate legacy plain array format (assumed same-day only if non-empty on first migration)
  if (Array.isArray(raw)) {
    const entries = raw
      .filter((x): x is WaterLogEntry => Boolean(x && typeof x === "object" && Number((x as WaterLogEntry).ml) > 0))
      .slice(0, MAX_WATER_ENTRIES)
      .map((x) => ({
        id: String(x.id || `${Date.now()}-${Math.random().toString(36).slice(2, 6)}`),
        ml: Math.round(Number(x.ml)),
        time: String(x.time || ""),
      }));
    return { date: todayKey, entries };
  }

  if (typeof raw === "object") {
    const obj = raw as { date?: unknown; entries?: unknown; updatedAt?: unknown };
    const storedDate = typeof obj.date === "string" ? obj.date : "";
    // Automatic local-day reset when calendar rolls past midnight!
    if (storedDate !== todayKey) {
      return { date: todayKey, entries: [], updatedAt: 0 };
    }
    const arr = Array.isArray(obj.entries) ? obj.entries : [];
    const entries = arr
      .filter((x): x is WaterLogEntry => Boolean(x && typeof x === "object" && Number((x as WaterLogEntry).ml) > 0))
      .slice(0, MAX_WATER_ENTRIES)
      .map((x) => ({
        id: String(x.id || `${Date.now()}-${Math.random().toString(36).slice(2, 6)}`),
        ml: Math.round(Number(x.ml)),
        time: String(x.time || ""),
      }));
    const updatedAt = typeof obj.updatedAt === "number" && Number.isFinite(obj.updatedAt) ? obj.updatedAt : 0;
    return { date: todayKey, entries, updatedAt };
  }

  return { date: todayKey, entries: [] };
}

export function loadWaterLedger(todayKey = getLocalDateKey()): WaterLedgerState {
  try {
    const raw = localStorage.getItem(WATER_LEDGER_STORAGE_KEY);
    if (!raw) return { date: todayKey, entries: [] };
    return normalizeWaterLedger(JSON.parse(raw), todayKey);
  } catch {
    return { date: todayKey, entries: [] };
  }
}

export function saveWaterLedger(ledger: WaterLedgerState): void {
  try {
    localStorage.setItem(WATER_LEDGER_STORAGE_KEY, JSON.stringify(ledger));
  } catch {
    // Ignore storage quota errors in restricted sandboxes
  }
}

export function addWaterEntry(
  ledger: WaterLedgerState,
  ml: number,
  now = new Date(),
): WaterLedgerState {
  const todayKey = getLocalDateKey(now);
  const clamped = clampDrinkMl(ml);
  if (clamped === null) return ledger.date === todayKey ? ledger : { date: todayKey, entries: [] };
  const baseEntries = ledger.date === todayKey ? ledger.entries : [];
  const nextEntry: WaterLogEntry = {
    id: `${now.getTime()}-${Math.random().toString(36).slice(2, 6)}`,
    ml: clamped,
    time: now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
  };
  return {
    date: todayKey,
    entries: [nextEntry, ...baseEntries].slice(0, MAX_WATER_ENTRIES),
    updatedAt: now.getTime(),
  };
}

export function removeWaterEntry(
  ledger: WaterLedgerState,
  id: string,
  todayKey = getLocalDateKey(),
): WaterLedgerState {
  if (ledger.date !== todayKey) return { date: todayKey, entries: [], updatedAt: Date.now() };
  return {
    date: todayKey,
    entries: ledger.entries.filter((e) => e.id !== id),
    updatedAt: Date.now(),
  };
}

export function undoLastWaterEntry(
  ledger: WaterLedgerState,
  todayKey = getLocalDateKey(),
): { next: WaterLedgerState; removed: WaterLogEntry | null } {
  if (ledger.date !== todayKey || ledger.entries.length === 0) {
    return { next: { date: todayKey, entries: [], updatedAt: Date.now() }, removed: null };
  }
  const [removed, ...rest] = ledger.entries;
  return {
    next: { date: todayKey, entries: rest, updatedAt: Date.now() },
    removed,
  };
}

export function resetWaterLedger(todayKey = getLocalDateKey()): WaterLedgerState {
  return { date: todayKey, entries: [], updatedAt: Date.now() };
}

export function getHydrationMilestones(totalMl: number, goalMl: number): Array<{ pct: number; reached: boolean }> {
  const safeGoal = Math.max(250, goalMl);
  return [25, 50, 75, 100].map((pct) => ({
    pct,
    reached: totalMl >= Math.round((safeGoal * pct) / 100),
  }));
}
