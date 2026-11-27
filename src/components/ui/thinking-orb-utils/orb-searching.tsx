import {
  BaseThinkingOrb,
  clamp,
  drawDot,
  drawSegment,
  fibonacciSphere,
  getOrbMetrics,
  projectPoint,
  registerOrbRenderer,
  rotateX,
  rotateY,
  type OrbFrameRenderer,
} from "@/components/ui/thinking-orb-utils/base-orb";
import type { ThinkingOrbProps } from "@/components/ui/thinking-orb-utils/types";

const GLOBE_TILT = 0.34;
const GLOBE_POINTS = fibonacciSphere(196);

const renderGlobe: OrbFrameRenderer = (ctx, size, t, scale, palette) => {
  const { cx, cy, radius, dotUnit } = getOrbMetrics(size, scale);
  const scanAngle = t * 1.35;
  const scanNormal = rotateX(
    { x: Math.cos(scanAngle), y: 0, z: Math.sin(scanAngle) },
    GLOBE_TILT,
  );
  const poleAxis = rotateX({ x: 0, y: 1, z: 0 }, GLOBE_TILT);
  const tangentAxis = rotateX(
    { x: -Math.sin(scanAngle), y: 0, z: Math.cos(scanAngle) },
    GLOBE_TILT,
  );

  const drawItems: Array<{
    x: number;
    y: number;
    z: number;
    r: number;
    rgb: string;
    alpha: number;
  }> = [];

  for (const pt of GLOBE_POINTS) {
    const world = rotateX(rotateY(pt, t * 0.32), GLOBE_TILT);
    const proj = projectPoint(world, cx, cy, radius);

    // Great-circle signed distance to the rotating meridional scan plane
    const dist = Math.abs(
      world.x * scanNormal.x + world.y * scanNormal.y + world.z * scanNormal.z,
    );
    const bandWidth = 0.24;
    const hit = clamp(1 - dist / bandWidth, 0, 1);
    const pulse = hit * hit;

    const r = (0.72 + proj.depth * 0.48 + pulse * 0.78) * dotUnit;
    const alpha =
      (0.14 + proj.depth * 0.28) + pulse * (0.35 + proj.depth * 0.45);
    const rgb = pulse > 0.35 ? palette.primaryRgb : palette.secondaryRgb;

    drawItems.push({ x: proj.x, y: proj.y, z: proj.z, r, rgb, alpha });
  }

  drawItems.sort((a, b) => a.z - b.z);
  for (const item of drawItems) {
    drawDot(ctx, item.x, item.y, item.r, item.rgb, item.alpha);
  }

  // Crisp front-hemisphere scan meridian arc aligned with tilted globe axis
  const arcSteps = 32;
  let prev: { x: number; y: number; z: number } | null = null;
  for (let i = 0; i <= arcSteps; i++) {
    const phi = (i / arcSteps) * Math.PI * 2;
    const c = Math.cos(phi);
    const s = Math.sin(phi);
    const unit = {
      x: tangentAxis.x * c + poleAxis.x * s,
      y: tangentAxis.y * c + poleAxis.y * s,
      z: tangentAxis.z * c + poleAxis.z * s,
    };
    const proj = projectPoint(unit, cx, cy, radius * 1.01);
    if (prev && proj.z > -0.1 && prev.z > -0.1) {
      drawSegment(
        ctx,
        prev.x,
        prev.y,
        proj.x,
        proj.y,
        palette.primaryRgb,
        0.18 + Math.max(0, proj.z) * 0.26,
        0.8 * dotUnit,
      );
    }
    prev = proj;
  }
};

registerOrbRenderer("globe", renderGlobe);

export function OrbSearching(props: Omit<ThinkingOrbProps, "variant">) {
  return (
    <BaseThinkingOrb
      mode="globe"
      caption="Searching"
      summary="A dotted globe swept by a rotating scan band."
      frame={[240, 240]}
      {...props}
    />
  );
}
