import type { ActivityLiveStatus, DesktopSettings } from "../types";
import { isQuietHours } from "./mascotEngine";

export interface BreakReminderDecision {
  id: string;
  tier: "gentle" | "strong";
  appId: string;
  appName: string;
  category: string;
  continuousMin: number;
  cumulativeMin: number;
  afterGame: boolean;
  compactOnly: boolean;
}

export function parseBreakAppRules(csv: string | undefined): Record<string, number> {
  const out: Record<string, number> = {};
  if (!csv) return out;
  for (const part of csv.split(/[,\n;]+/)) {
    const trimmed = part.trim();
    if (!trimmed) continue;
    const eq = trimmed.indexOf("=");
    if (eq <= 0) continue;
    const key = trimmed.slice(0, eq).trim().toLowerCase();
    const min = Number(trimmed.slice(eq + 1).trim());
    if (key && Number.isFinite(min) && min >= 5 && min <= 600) {
      out[key] = Math.round(min);
    }
  }
  return out;
}

export function resolveBreakThresholdMin(
  appId: string,
  category: string,
  settings: DesktopSettings,
): number {
  const rules = parseBreakAppRules(settings.mascotBreakAppRules);
  const lowId = appId.toLowerCase();
  const baseName = lowId.split(/[\\/]/).pop() || lowId;
  if (rules[lowId]) return rules[lowId];
  if (rules[baseName]) return rules[baseName];
  if (category === "gaming") {
    return Math.max(15, Math.min(480, settings.mascotBreakGamingMin ?? 120));
  }
  if (
    category === "development" ||
    category === "writing" ||
    category === "creative" ||
    category === "research"
  ) {
    return Math.max(15, Math.min(480, settings.mascotBreakFocusMin ?? 120));
  }
  return Math.max(15, Math.min(480, settings.mascotBreakGlobalMin ?? 90));
}

export function formatMinutesLabel(mins: number): string {
  const m = Math.max(1, Math.round(mins));
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  const rem = m % 60;
  return rem > 0 ? `${h}h ${rem}m` : `${h}h`;
}

/**
 * Tracks continuous foreground usage separately from cumulative daily usage,
 * resets after meaningful idle breaks (>= 5 min), honors snooze/cooldown/quiet hours,
 * and safely defers reminders during fullscreen gameplay.
 */
export class BreakReminderController {
  private continuousAppId = "";
  private continuousAppName = "";
  private continuousCategory = "general";
  private continuousSec = 0;
  private idleSinceMs: number | null = null;
  private lastSampleMs = 0;
  private lastRemindedMs = 0;
  private snoozeUntilMs = 0;
  private dismissedKeys = new Set<string>();
  private deferredAfterGame: { appId: string; appName: string; continuousMin: number; cumulativeMin: number } | null = null;
  private wasGaming = false;

  evaluate(params: {
    status: ActivityLiveStatus;
    settings: DesktopSettings;
    isFullscreenOrGame: boolean;
    now?: Date;
  }): BreakReminderDecision | null {
    const { status, settings, isFullscreenOrGame } = params;
    const now = params.now ?? new Date();
    const nowMs = now.getTime();

    if (settings.mascotBreakRemindersEnabled === false || settings.activityPaused || settings.activityPrivateMode) {
      this.lastSampleMs = nowMs;
      return null;
    }

    const rawApp = (status.currentAppId || status.currentDisplayName || "").trim();
    const lowName = (status.currentDisplayName || "").trim().toLowerCase();
    const isSelf = lowName === "friday" || lowName === "friday desktop";

    // Meaningful idle break (>= 5 min) resets continuous usage counter
    if (status.isIdle) {
      if (this.idleSinceMs === null) this.idleSinceMs = nowMs;
      if (nowMs - this.idleSinceMs >= 5 * 60_000) {
        this.continuousSec = 0;
        this.dismissedKeys.clear();
        this.deferredAfterGame = null;
      }
      this.lastSampleMs = nowMs;
      return null;
    } else {
      this.idleSinceMs = null;
    }

    const deltaSec =
      this.lastSampleMs > 0 ? Math.min(30, Math.max(0, (nowMs - this.lastSampleMs) / 1000)) : 0;
    this.lastSampleMs = nowMs;

    if (!isSelf && rawApp) {
      if (rawApp !== this.continuousAppId) {
        // Carry continuous timer smoothly across non-idle desktop switching only if same category?
        // Reset per-app continuous tracking while honoring Rust's active session sec when higher.
        this.continuousAppId = rawApp;
        this.continuousAppName = status.currentDisplayName || rawApp;
        this.continuousCategory = status.currentCategory || "general";
        this.continuousSec = Math.max(0, status.currentSessionSec || 0);
      } else {
        this.continuousSec = Math.max(this.continuousSec + deltaSec, status.currentSessionSec || 0);
        this.continuousAppName = status.currentDisplayName || this.continuousAppName;
      }
    }

    // If user just left a game session that had a deferred break reminder, gently surface it now!
    const isGamingNow = isFullscreenOrGame || this.continuousCategory === "gaming";
    if (this.wasGaming && !isGamingNow && this.deferredAfterGame) {
      const def = this.deferredAfterGame;
      this.deferredAfterGame = null;
      this.wasGaming = false;
      if (
        !isQuietHours(now, settings.mascotQuietHoursEnabled, settings.mascotQuietStartHour, settings.mascotQuietEndHour) &&
        nowMs >= this.snoozeUntilMs
      ) {
        this.lastRemindedMs = nowMs;
        return {
          id: `break-postgame-${def.appId}-${Math.floor(nowMs / 60000)}`,
          tier: def.continuousMin >= 180 ? "strong" : "gentle",
          appId: def.appId,
          appName: def.appName,
          category: "gaming",
          continuousMin: def.continuousMin,
          cumulativeMin: def.cumulativeMin,
          afterGame: true,
          compactOnly: false,
        };
      }
    }
    this.wasGaming = isGamingNow;

    if (
      isQuietHours(
        now,
        settings.mascotQuietHoursEnabled,
        settings.mascotQuietStartHour,
        settings.mascotQuietEndHour,
      )
    ) {
      return null;
    }

    if (!rawApp || isSelf) return null;
    if (nowMs < this.snoozeUntilMs) return null;

    const cooldownMs = Math.max(5, Math.min(180, settings.mascotBreakCooldownMin ?? 30)) * 60_000;
    if (this.lastRemindedMs > 0 && nowMs - this.lastRemindedMs < cooldownMs) return null;

    const continuousMin = Math.floor(this.continuousSec / 60);
    const cumulativeMin = Math.floor((status.todayActiveMs || 0) / 60_000);
    const threshold = resolveBreakThresholdMin(this.continuousAppId, this.continuousCategory, settings);
    if (continuousMin < threshold) return null;

    const strongThreshold = threshold + Math.max(45, Math.round(threshold * 0.5));
    const tier: "gentle" | "strong" = continuousMin >= strongThreshold ? "strong" : "gentle";
    const key = `${this.continuousAppId}:${tier}`;
    if (this.dismissedKeys.has(key)) return null;

    // Fullscreen gaming safety: never interrupt competitive gameplay intrusively
    if (isFullscreenOrGame) {
      const gamingMode = settings.mascotBreakGamingMode || "defer";
      if (gamingMode === "defer") {
        this.deferredAfterGame = {
          appId: this.continuousAppId,
          appName: this.continuousAppName,
          continuousMin,
          cumulativeMin,
        };
        return null;
      }
      this.lastRemindedMs = nowMs;
      return {
        id: `break-${key}-${Math.floor(nowMs / 60000)}`,
        tier,
        appId: this.continuousAppId,
        appName: this.continuousAppName,
        category: this.continuousCategory,
        continuousMin,
        cumulativeMin,
        afterGame: false,
        compactOnly: gamingMode === "compact",
      };
    }

    this.lastRemindedMs = nowMs;
    return {
      id: `break-${key}-${Math.floor(nowMs / 60000)}`,
      tier,
      appId: this.continuousAppId,
      appName: this.continuousAppName,
      category: this.continuousCategory,
      continuousMin,
      cumulativeMin,
      afterGame: false,
      compactOnly: false,
    };
  }

  dismiss(appId: string, tier: "gentle" | "strong"): void {
    this.dismissedKeys.add(`${appId}:${tier}`);
  }

  snooze(minutes: number, nowMs = Date.now()): void {
    this.snoozeUntilMs = nowMs + Math.max(5, minutes) * 60_000;
  }

  resetBreak(nowMs = Date.now()): void {
    this.continuousSec = 0;
    this.lastRemindedMs = nowMs;
    this.snoozeUntilMs = 0;
    this.dismissedKeys.clear();
    this.deferredAfterGame = null;
  }
}
