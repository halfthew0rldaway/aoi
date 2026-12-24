import type { AdaptiveMode, CanonicalDesktopSnapshot, DesktopSettings } from "../types";

/**
 * Revision guard ensuring delayed or out-of-order Tauri events can never
 * overwrite newer canonical state on Notch, Settings, or Mascot windows.
 */
export function shouldAcceptCanonicalSnapshot(
  currentRevision: number,
  incoming: Pick<CanonicalDesktopSnapshot, "revision"> | null | undefined,
): boolean {
  if (!incoming || typeof incoming.revision !== "number") return false;
  return incoming.revision >= currentRevision;
}

export function deriveActiveOverride(settings: DesktopSettings): "auto" | AdaptiveMode {
  if (settings.gameModeManual) return "gaming";
  const ov = settings.adaptiveModeOverride;
  if (ov === "gaming" || ov === "focus" || ov === "media" || ov === "idle") {
    return ov;
  }
  return "auto";
}

export function applyConfirmedModeSnapshot(
  prev: CanonicalDesktopSnapshot | null,
  incoming: CanonicalDesktopSnapshot,
): CanonicalDesktopSnapshot {
  if (prev && !shouldAcceptCanonicalSnapshot(prev.revision, incoming)) {
    return prev;
  }
  return incoming;
}
