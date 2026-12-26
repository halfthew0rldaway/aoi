import { describe, expect, it } from "vitest";
import {
  COLLAPSED_DIMS,
  getTargetExpandedDimensions,
  MOTION_TIMING,
} from "../lib/motionController";

describe("Unified Island Motion Controller", () => {
  it("keeps native window shrink strictly after CSS collapse finishes to prevent clipping", () => {
    expect(MOTION_TIMING.windowShrinkAfterMs).toBeGreaterThan(MOTION_TIMING.collapseDurationMs);
    expect(MOTION_TIMING.contentExitMs).toBeLessThan(MOTION_TIMING.collapseDurationMs);
  });

  it("expands smoothly from compact collapsed notch into module-specific proportions", () => {
    const media = getTargetExpandedDimensions("media", { chatOpen: false, lyricsOpen: false });
    const mediaLyrics = getTargetExpandedDimensions("media", { chatOpen: false, lyricsOpen: true });
    const chat = getTargetExpandedDimensions("device", { chatOpen: true, lyricsOpen: false });

    expect(media.width).toBeGreaterThan(COLLAPSED_DIMS.width);
    expect(media.height).toBeGreaterThan(COLLAPSED_DIMS.height);
    // Lyrics opens side-by-side horizontally without growing taller!
    expect(mediaLyrics.width).toBeGreaterThan(media.width);
    expect(mediaLyrics.height).toBe(media.height);
    expect(chat.height).toBeGreaterThan(media.height);

    const voice = getTargetExpandedDimensions("media", {
      chatOpen: false,
      lyricsOpen: false,
      voiceBusy: true,
    });
    // Keeps footer controls unclipped while fitting within the 420px canvas (even with 10px floating offset)
    expect(voice.height).toBeGreaterThanOrEqual(376);
    expect(voice.height).toBeLessThanOrEqual(410);
  });
});
