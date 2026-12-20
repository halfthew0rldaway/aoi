import type { MiniAppId } from "../types";

export interface IslandDimensions {
  width: number;
  height: number;
  radiusBottom: number;
}

/**
 * Ultra-subtle MacBook-style top-bezel notch sliver when idle:
 * 86 × 10 with 6px bottom radius -> 4px straight vertical side matching the 4×4 concave ears (zero corner spike!).
 */
export const COLLAPSED_DIMS: IslandDimensions = {
  width: 86,
  height: 10,
  radiusBottom: 6,
};

/**
 * Balanced, compact Dynamic Island proportions (396 × 150 for standard modules ->
 * zero dead space, every module fits cleanly with zero clipping or HWND resize!).
 */
export function getTargetExpandedDimensions(
  activeTab: MiniAppId,
  options: { chatOpen: boolean; lyricsOpen: boolean },
): IslandDimensions {
  if (options.chatOpen) {
    return { width: 396, height: 274, radiusBottom: 18 };
  }
  // Editorial side-by-side Lyrics stage at the exact same compact 150px height
  if (activeTab === "media" && options.lyricsOpen) {
    return { width: 608, height: 150, radiusBottom: 18 };
  }
  // Side-by-side Clipboard History & AOI Beam dropzone at the exact same compact 150px height
  if (activeTab === "shelf") {
    return { width: 468, height: 150, radiusBottom: 18 };
  }
  return { width: 396, height: 150, radiusBottom: 18 };
}

export const MOTION_TIMING = {
  hoverEnterDelayMs: 25,
  hoverExitGraceMs: 260,
  expandDurationMs: 260,
  contentExitMs: 80,
  collapseDurationMs: 200,
  windowShrinkAfterMs: 225,
} as const;
