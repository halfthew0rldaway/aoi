import type {
  ActivityCategory,
  ActivityConfidence,
  AdaptiveMode,
  DesktopSettings,
  MiniAppId,
  NotchAccentPreset,
  OverlayPolicyState,
} from "../types";

export interface ModeTheme {
  id: AdaptiveMode;
  label: string;
  shortLabel: string;
  accent: string;
  tint: string;
  border: string;
  summary: string;
}

export const MODE_THEMES: Record<AdaptiveMode, ModeTheme> = {
  idle: {
    id: "idle",
    label: "Auto",
    shortLabel: "Auto",
    accent: "#d1d5db",
    tint: "#15171c",
    border: "rgba(255, 255, 255, 0.08)",
    summary: "Adaptive desktop mode",
  },
  gaming: {
    id: "gaming",
    label: "Game",
    shortLabel: "Game",
    accent: "#d98952",
    tint: "#191512",
    border: "rgba(217, 137, 82, 0.28)",
    summary: "Click-through safe · quiet alerts",
  },
  focus: {
    id: "focus",
    label: "Focus",
    shortLabel: "Focus",
    accent: "#4ca678",
    tint: "#121815",
    border: "rgba(76, 166, 120, 0.28)",
    summary: "Low-priority alerts silenced",
  },
  media: {
    id: "media",
    label: "Media",
    shortLabel: "Media",
    accent: "#8896c8",
    tint: "#14161b",
    border: "rgba(136, 150, 200, 0.26)",
    summary: "Playback & audio controls",
  },
};

const PRESET_ACCENTS: Record<Exclude<NotchAccentPreset, "adaptive">, string> = {
  blue: "#6b93c8",
  emerald: "#4ca678",
  amber: "#d49b4f",
  mono: "#d1d5db",
};

export function resolveAccentHex(
  mode: AdaptiveMode,
  preset: NotchAccentPreset = "adaptive",
): string {
  if (preset && preset !== "adaptive") {
    return PRESET_ACCENTS[preset] ?? MODE_THEMES[mode].accent;
  }
  return MODE_THEMES[mode].accent;
}

/**
 * Resolves the effective visual mode shown by the Notch, blending backend
 * exe-classification with live native media playback when otherwise idle.
 */
export function resolveEffectiveMode(
  policy: OverlayPolicyState,
  settings: DesktopSettings,
  mediaPlaying: boolean,
): AdaptiveMode {
  if (policy.gameModeActive || policy.activeMode === "gaming") return "gaming";
  if (settings.adaptiveModeEnabled === false) return "idle";
  if (policy.modeOverride && policy.modeOverride !== "auto") {
    return policy.modeOverride;
  }
  if (policy.activeMode === "focus") return "focus";
  if (policy.activeMode === "media" || mediaPlaying) return "media";
  return "idle";
}

export function formatCategoryLabel(category?: ActivityCategory): string {
  switch (category) {
    case "gaming":
      return "Gaming";
    case "development":
      return "Dev";
    case "writing":
      return "Writing";
    case "research":
      return "Research";
    case "creative":
      return "Creative";
    case "communication":
      return "Comms";
    case "media":
      return "Media";
    case "general":
      return "Desktop";
    default:
      return "Active";
  }
}

export function formatConfidenceLabel(confidence?: ActivityConfidence): string {
  if (confidence === "high") return "High";
  if (confidence === "medium") return "Med";
  return "Low";
}

export function formatOverrideCountdown(expiresSec: number | undefined, nowSec: number): string | null {
  if (!expiresSec || expiresSec <= nowSec) return null;
  const remMin = Math.max(1, Math.ceil((expiresSec - nowSec) / 60));
  if (remMin >= 60) {
    const hrs = Math.floor(remMin / 60);
    const mins = remMin % 60;
    return mins > 0 ? `${hrs}h ${mins}m` : `${hrs}h`;
  }
  return `${remMin}m`;
}

export interface ContextualQuickAction {
  id: string;
  label: string;
  kind: "tab" | "mute" | "chat" | "focus_start";
  tab?: MiniAppId;
}

export function getContextualQuickActions(mode: AdaptiveMode): ContextualQuickAction[] {
  if (mode === "gaming") {
    return [
      { id: "mute", label: "Mute", kind: "mute" },
      { id: "device", label: "Stats", kind: "tab", tab: "device" },
      { id: "controls", label: "Audio", kind: "tab", tab: "controls" },
      { id: "launcher", label: "Apps", kind: "tab", tab: "launcher" },
    ];
  }
  if (mode === "focus") {
    return [
      { id: "focus", label: "Timer", kind: "tab", tab: "focus" },
      { id: "todo", label: "Tasks", kind: "tab", tab: "todo" },
      { id: "chat", label: "Ask", kind: "chat" },
    ];
  }
  if (mode === "media") {
    return [
      { id: "media", label: "Player", kind: "tab", tab: "media" },
      { id: "controls", label: "Volume", kind: "tab", tab: "controls" },
      { id: "mute", label: "Mute", kind: "mute" },
    ];
  }
  return [
    { id: "launcher", label: "Launch", kind: "tab", tab: "launcher" },
    { id: "todo", label: "Tasks", kind: "tab", tab: "todo" },
    { id: "chat", label: "Ask", kind: "chat" },
  ];
}

export const DEFAULT_SUGGESTION_COOLDOWN_MS = 10 * 60 * 1000;

export class SuggestionThrottle {
  private dismissedUntil = new Map<string, number>();

  constructor(private readonly cooldownMs = DEFAULT_SUGGESTION_COOLDOWN_MS) {}

  shouldShow(key: string | null | undefined, nowMs = Date.now()): boolean {
    if (!key) return false;
    const until = this.dismissedUntil.get(key);
    if (until === undefined) return true;
    if (nowMs >= until) {
      this.dismissedUntil.delete(key);
      return true;
    }
    return false;
  }

  dismiss(key: string, nowMs = Date.now()): void {
    this.dismissedUntil.set(key, nowMs + this.cooldownMs);
  }

  clear(): void {
    this.dismissedUntil.clear();
  }
}

export interface FocusHistoryEntry {
  id: string;
  title: string;
  durationMin: number;
  completedAtMs: number;
  category: ActivityCategory;
}

const FOCUS_HISTORY_KEY = "friday.focusHistory.v1";
const MAX_FOCUS_HISTORY = 20;

export function loadFocusHistory(): FocusHistoryEntry[] {
  try {
    const raw = window.localStorage.getItem(FOCUS_HISTORY_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.slice(0, MAX_FOCUS_HISTORY) : [];
  } catch {
    return [];
  }
}

export function appendFocusHistory(
  entry: Omit<FocusHistoryEntry, "id">,
  existing?: FocusHistoryEntry[],
): FocusHistoryEntry[] {
  const base = existing ?? loadFocusHistory();
  const next: FocusHistoryEntry[] = [
    {
      ...entry,
      id: `fh-${entry.completedAtMs}-${Math.random().toString(36).slice(2, 6)}`,
    },
    ...base.filter((item) => item.completedAtMs !== entry.completedAtMs || item.title !== entry.title),
  ].slice(0, MAX_FOCUS_HISTORY);
  try {
    window.localStorage.setItem(FOCUS_HISTORY_KEY, JSON.stringify(next));
  } catch {
    // Non-fatal in private/test environments
  }
  return next;
}
