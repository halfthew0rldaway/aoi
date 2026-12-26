import { describe, expect, it } from "vitest";
import {
  computeContainedImageRect,
  mapPreviewPointToDesktop,
} from "../surfaces/DesktopWorkspaceSurface";

describe("DesktopWorkspaceSurface coordinate mapping", () => {
  it("computes exact contained rect for landscape and portrait displays", () => {
    // 1920x1080 inside 800x600 container -> letterboxed top/bottom
    const land = computeContainedImageRect(800, 600, 1920, 1080);
    expect(land.width).toBeCloseTo(800, 1);
    expect(land.height).toBeCloseTo(450, 1);
    expect(land.left).toBeCloseTo(0, 1);
    expect(land.top).toBeCloseTo(75, 1);

    // Portrait 1080x1920 inside 800x600 container -> pillarboxed left/right
    const port = computeContainedImageRect(800, 600, 1080, 1920);
    expect(port.height).toBeCloseTo(600, 1);
    expect(port.width).toBeCloseTo(337.5, 1);
    expect(port.left).toBeCloseTo(231.25, 1);
    expect(port.top).toBeCloseTo(0, 1);
  });

  it("maps normalized preview coords accurately onto negative-Y portrait monitor", () => {
    // DISPLAY2: 1080x1920 at (1920, -150)
    expect(mapPreviewPointToDesktop(0, 0, 1920, -150, 1080, 1920)).toEqual({ x: 1920, y: -150 });
    expect(mapPreviewPointToDesktop(1, 1, 1920, -150, 1080, 1920)).toEqual({ x: 2999, y: 1769 });
    expect(mapPreviewPointToDesktop(0.5, 0.5, 1920, -150, 1080, 1920)).toEqual({ x: 2460, y: 810 });
  });

  it("clamps out-of-range pointer coordinates safely", () => {
    expect(mapPreviewPointToDesktop(-0.2, 1.4, 0, 0, 1920, 1080)).toEqual({ x: 0, y: 1079 });
  });
});
