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
  options: { chatOpen: boolean; lyricsOpen: boolean; contextStripRows?: number; mascotBubbleOpen?: boolean; voiceBusy?: boolean },
): IslandDimensions {
  if (options.chatOpen) {
    return { width: 396, height: 274, radiusBottom: 18 };
  }
  // Multi-Stream Voice Activity Workspace (Streams A–F + Active Tasks timeline + optional diagnostics bar)
  if (options.voiceBusy) {
    return { width: 736, height: 366, radiusBottom: 20 };
  }
  const extraH =
    (options.contextStripRows === 2 ? 64 : options.contextStripRows === 1 ? 34 : 0) +
    (options.mascotBubbleOpen ? 44 : 0);
  // Editorial side-by-side Lyrics stage
  if (activeTab === "media" && options.lyricsOpen) {
    return { width: 624, height: 172 + extraH, radiusBottom: 18 };
  }
  // Personalized Multi-Location 3-Column Weather Dashboard (Header + 12h curve/rain bars + full 7-day outlook)
  if (activeTab === "weather") {
    return { width: 748, height: 316 + extraH, radiusBottom: 20 };
  }
  // Glance-inspired visual Shelf grid + AOI Beam dropzone (fits full 3x2 tiles cleanly)
  if (activeTab === "shelf") {
    return { width: 688, height: 282 + extraH, radiusBottom: 20 };
  }
  // Glance-inspired Alerts summary + timeline + structured notification feed
  if (activeTab === "notifications") {
    return { width: 688, height: 274 + extraH, radiusBottom: 20 };
  }
  // Glance-inspired 2-column Tasks & Calendar workspaces
  if (activeTab === "todo" || activeTab === "calendar") {
    return { width: 668, height: 258 + extraH, radiusBottom: 20 };
  }
  // Adaptive Application Launcher (refined search, aligned 5x2 tiles, recent & category browser)
  if (activeTab === "launcher") {
    return { width: 668, height: 302 + extraH, radiusBottom: 20 };
  }
  // Interactive System Control Center (tactile sliders, connectivity, power profiles & quick actions)
  if (activeTab === "controls" || activeTab === "aoi") {
    return { width: 572, height: 266 + extraH, radiusBottom: 19 };
  }
  // Real-time Hardware Monitoring Dashboard (CPU/RAM/GPU cards with live sparklines & health strip)
  if (activeTab === "device") {
    return { width: 624, height: 262 + extraH, radiusBottom: 19 };
  }
  // Curved sine-wave celestial arc (Prayer) & living liquid vessel (Water)
  if (activeTab === "prayer") {
    return { width: 484, height: 214 + extraH, radiusBottom: 18 };
  }
  if (activeTab === "water") {
    return { width: 460, height: 196 + extraH, radiusBottom: 18 };
  }
  return { width: 440, height: 172 + extraH, radiusBottom: 18 };
}

export const MOTION_TIMING = {
  hoverEnterDelayMs: 25,
  hoverExitGraceMs: 260,
  expandDurationMs: 260,
  contentExitMs: 80,
  collapseDurationMs: 200,
  windowShrinkAfterMs: 225,
} as const;
