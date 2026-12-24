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
 * Balanced Apple Dynamic Island proportions for Floating Mode when idle:
 * spacious enough for identity/mode dot + clock/media bars, centered cleanly below top edge.
 */
export const FLOATING_COMPACT_DIMS: IslandDimensions = {
  width: 158,
  height: 30,
  radiusBottom: 15,
};

export const FLOATING_DEFAULT_TOP_OFFSET_PX = 10;
export const FLOATING_EXPANDED_RADIUS = 18;

/**
 * Balanced, compact Dynamic Island proportions (396 × 150 for standard modules ->
 * zero dead space, every module fits cleanly with zero clipping or HWND resize!).
 */
export function getTargetExpandedDimensions(
  activeTab: MiniAppId,
  options: { chatOpen: boolean; lyricsOpen: boolean; contextStripRows?: number; mascotBubbleOpen?: boolean },
): IslandDimensions {
  if (options.chatOpen) {
    return { width: 396, height: 274, radiusBottom: 18 };
  }
  const extraH =
    (options.contextStripRows === 2 ? 48 : options.contextStripRows === 1 ? 24 : 0) +
    (options.mascotBubbleOpen ? 44 : 0);
  // Editorial side-by-side Lyrics stage
  if (activeTab === "media" && options.lyricsOpen) {
    return { width: 608, height: 168 + extraH, radiusBottom: 18 };
  }
  // Side-by-side Smart Clipboard & AOI Beam dropzone
  if (activeTab === "shelf") {
    return { width: 528, height: 228 + extraH, radiusBottom: 18 };
  }
  // Curved sine-wave celestial arc (Prayer) & living liquid vessel (Water)
  if (activeTab === "prayer") {
    return { width: 444, height: 210 + extraH, radiusBottom: 18 };
  }
  if (activeTab === "water") {
    return { width: 432, height: 188 + extraH, radiusBottom: 18 };
  }
  return { width: 416, height: 168 + extraH, radiusBottom: 18 };
}

export const MOTION_TIMING = {
  hoverEnterDelayMs: 25,
  hoverExitGraceMs: 260,
  expandDurationMs: 260,
  contentExitMs: 80,
  collapseDurationMs: 200,
  windowShrinkAfterMs: 225,
} as const;
