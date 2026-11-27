import {
  BaseThinkingOrb,
  drawDot,
  drawSegment,
  getOrbMetrics,
  projectPoint,
  registerOrbRenderer,
  rotateX,
  rotateY,
  type OrbFrameRenderer,
} from "@/components/ui/thinking-orb-utils/base-orb";
import type { ThinkingOrbProps } from "@/components/ui/thinking-orb-utils/types";

const LANES = [-2, -1, 0, 1, 2];
const SAMPLES = 52;

const renderRibbon: OrbFrameRenderer = (ctx, size, t, scale, palette) => {
  const { cx, cy, radius, dotUnit } = getOrbMetrics(size, scale);

  const lanePoints: Array<
    Array<{ x: number; y: number; z: number; depth: number; isCenter: boolean }>
  > = [];

  for (const lane of LANES) {
    const pts: Array<{
      x: number;
      y: number;
      z: number;
      depth: number;
      isCenter: boolean;
    }> = [];
    for (let i = 0; i < SAMPLES; i++) {
      const u = (i / SAMPLES) * Math.PI * 2;
      const ripple =
        0.58 * Math.sin(2 * u + t * 1.05) +
        0.14 * Math.cos(3 * u - t * 1.65) +
        lane * 0.11;
      const lat = Math.max(-1.25, Math.min(1.25, ripple));
      const ring = Math.cos(lat);
      const y = Math.sin(lat);
      const rMod = 0.96 + 0.05 * Math.sin(4 * u + t * 1.9 + lane * 0.5);

      const world = rotateX(
        rotateY(
          {
            x: Math.cos(u) * ring * rMod,
            y: y * rMod,
            z: Math.sin(u) * ring * rMod,
          },
          t * 0.25,
        ),
        0.48,
      );
      const proj = projectPoint(world, cx, cy, radius);
      pts.push({ ...proj, isCenter: lane === 0 });
    }
    lanePoints.push(pts);
  }

  for (const lane of lanePoints) {
    for (let i = 0; i < lane.length; i++) {
      const a = lane[i]!;
      const b = lane[(i + 1) % lane.length]!;
      const avgDepth = (a.depth + b.depth) * 0.5;
      drawSegment(
        ctx,
        a.x,
        a.y,
        b.x,
        b.y,
        a.isCenter ? palette.primaryRgb : palette.secondaryRgb,
        (a.isCenter ? 0.16 : 0.08) + avgDepth * (a.isCenter ? 0.34 : 0.18),
        (a.isCenter ? 0.85 : 0.6) * dotUnit,
      );
    }
  }

  const allPts = lanePoints.flat().sort((a, b) => a.z - b.z);
  for (const pt of allPts) {
    drawDot(
      ctx,
      pt.x,
      pt.y,
      ((pt.isCenter ? 1.0 : 0.72) + pt.depth * 0.65) * dotUnit,
      pt.isCenter || pt.depth > 0.55 ? palette.primaryRgb : palette.secondaryRgb,
      (pt.isCenter ? 0.26 : 0.15) + pt.depth * 0.64,
    );
  }
};

registerOrbRenderer("ribbon", renderRibbon);

export function OrbComposing(props: Omit<ThinkingOrbProps, "variant">) {
  return (
    <BaseThinkingOrb
      mode="ribbon"
      caption="Composing"
      summary="A rippling multi-lane ribbon wrapped over a sphere."
      frame={[240, 240]}
      {...props}
    />
  );
}
