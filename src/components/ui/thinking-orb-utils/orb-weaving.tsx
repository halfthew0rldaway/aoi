import {
  BaseThinkingOrb,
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

const GHOST_CORE = fibonacciSphere(64);
const STRAND_COUNT = 3;
const POINTS_PER_STRAND = 44;

const renderBraid: OrbFrameRenderer = (ctx, size, t, scale, palette) => {
  const { cx, cy, radius, dotUnit } = getOrbMetrics(size, scale);

  for (const pt of GHOST_CORE) {
    const p = projectPoint(rotateY(pt, t * 0.16), cx, cy, radius * 0.72);
    drawDot(
      ctx,
      p.x,
      p.y,
      (0.5 + p.depth * 0.35) * dotUnit,
      palette.mutedRgb,
      0.08 + p.depth * 0.14,
    );
  }

  const strands: Array<Array<{ x: number; y: number; z: number; depth: number }>> =
    [];

  for (let s = 0; s < STRAND_COUNT; s++) {
    const strandPts: Array<{ x: number; y: number; z: number; depth: number }> = [];
    const phaseOffset = (s / STRAND_COUNT) * Math.PI * 2;
    for (let i = 0; i < POINTS_PER_STRAND; i++) {
      const u = (i / (POINTS_PER_STRAND - 1)) * 2 - 1; // -1..1 pole to pole
      const lat = u * 1.32;
      const ring = Math.cos(lat);
      const y = Math.sin(lat);
      const theta = u * Math.PI * 2.4 + phaseOffset + t * 0.85;
      const braidR = 0.94 + 0.09 * Math.sin(u * 5.2 + t * 1.7 + phaseOffset);

      const world = rotateX(
        rotateY(
          {
            x: Math.cos(theta) * ring * braidR,
            y,
            z: Math.sin(theta) * ring * braidR,
          },
          0.35,
        ),
        0.38,
      );
      const proj = projectPoint(world, cx, cy, radius);
      strandPts.push(proj);
    }
    strands.push(strandPts);
  }

  // Draw connecting braid threads softly behind/within the beaded dots
  for (const strand of strands) {
    for (let i = 1; i < strand.length; i++) {
      const a = strand[i - 1]!;
      const b = strand[i]!;
      const avgDepth = (a.depth + b.depth) * 0.5;
      drawSegment(
        ctx,
        a.x,
        a.y,
        b.x,
        b.y,
        palette.secondaryRgb,
        0.1 + avgDepth * 0.28,
        0.85 * dotUnit,
      );
    }
  }

  const allDots = strands
    .flatMap((strand, strandIdx) =>
      strand.map((pt) => ({ ...pt, primary: strandIdx === 0 })),
    )
    .sort((a, b) => a.z - b.z);

  for (const dot of allDots) {
    drawDot(
      ctx,
      dot.x,
      dot.y,
      (0.85 + dot.depth * 0.8) * dotUnit,
      dot.depth > 0.45 ? palette.primaryRgb : palette.secondaryRgb,
      0.18 + dot.depth * 0.72,
    );
  }
};

registerOrbRenderer("braid", renderBraid);

export function OrbWeaving(props: Omit<ThinkingOrbProps, "variant">) {
  return (
    <BaseThinkingOrb
      mode="braid"
      caption="Weaving"
      summary="Three helical strands braiding around a ghosted sphere."
      frame={[240, 240]}
      {...props}
    />
  );
}
