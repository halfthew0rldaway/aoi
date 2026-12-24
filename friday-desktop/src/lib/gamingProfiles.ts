import type { GameProfile } from "../types";

export function matchGameProfile(
  exeName: string | undefined | null,
  profiles: GameProfile[] | undefined,
): GameProfile | null {
  if (!exeName || !profiles || profiles.length === 0) return null;
  const clean = exeName.trim().toLowerCase();
  if (!clean) return null;
  return (
    profiles.find((p) => {
      const pat = p.exePattern.trim().toLowerCase();
      return pat.length > 0 && (clean === pat || clean.includes(pat));
    }) ?? null
  );
}

export function formatMhz(mhz: number | null | undefined): string {
  if (mhz == null || !Number.isFinite(mhz) || mhz <= 0) return "—";
  if (mhz >= 1000) return `${(mhz / 1000).toFixed(2)} GHz`;
  return `${Math.round(mhz)} MHz`;
}

export function formatSessionDuration(sec: number): string {
  const safe = Math.max(0, Math.round(sec));
  if (safe < 60) return `${safe}s`;
  const m = Math.floor(safe / 60);
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  const rem = m % 60;
  return rem > 0 ? `${h}h ${rem}m` : `${h}h`;
}

export function getTempSeverity(tempC: number | null | undefined): "normal" | "warm" | "hot" | "unknown" {
  if (tempC == null || !Number.isFinite(tempC)) return "unknown";
  if (tempC >= 85) return "hot";
  if (tempC >= 75) return "warm";
  return "normal";
}

export function createEmptyGameProfile(): GameProfile {
  return {
    id: `gp-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
    exePattern: "",
    displayName: "",
    hudVisible: true,
    compactPreferred: true,
    showCpu: true,
    showGpu: true,
    showRam: true,
    showVram: true,
    notifyMode: "inherit",
  };
}
