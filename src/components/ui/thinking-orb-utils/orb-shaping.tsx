import {
  BaseThinkingOrb,
  drawDot,
  getOrbMetrics,
  lerp,
  registerOrbRenderer,
  smoothstep,
  type OrbFrameRenderer,
} from "@/components/ui/thinking-orb-utils/base-orb";
import type { ThinkingOrbProps } from "@/components/ui/thinking-orb-utils/types";

interface Vec2 {
  x: number;
  y: number;
}

const OUTLINE_COUNT = 84;

function samplePolygon(sides: number, radius: number, rotOffset: number): Vec2[] {
  const vertices: Vec2[] = [];
  for (let k = 0; k < sides; k++) {
    const a = rotOffset + (k / sides) * Math.PI * 2;
    vertices.push({ x: Math.cos(a) * radius, y: Math.sin(a) * radius });
  }

  const pts: Vec2[] = [];
  for (let i = 0; i < OUTLINE_COUNT; i++) {
    const u = (i / OUTLINE_COUNT) * sides;
    const edge = Math.floor(u) % sides;
    const frac = u - Math.floor(u);
    const v0 = vertices[edge]!;
    const v1 = vertices[(edge + 1) % sides]!;
    pts.push({
      x: lerp(v0.x, v1.x, frac),
      y: lerp(v0.y, v1.y, frac),
    });
  }
  return pts;
}

function sampleCircle(radius: number): Vec2[] {
  const pts: Vec2[] = [];
  for (let i = 0; i < OUTLINE_COUNT; i++) {
    const a = -Math.PI / 2 + (i / OUTLINE_COUNT) * Math.PI * 2;
    pts.push({ x: Math.cos(a) * radius, y: Math.sin(a) * radius });
  }
  return pts;
}

const SHAPE_CIRCLE = sampleCircle(0.86);
const SHAPE_TRIANGLE = samplePolygon(3, 1.02, -Math.PI / 2);
const SHAPE_SQUARE = samplePolygon(4, 0.94, -Math.PI / 4);
const SHAPES = [SHAPE_CIRCLE, SHAPE_TRIANGLE, SHAPE_SQUARE] as const;

const renderMorph: OrbFrameRenderer = (ctx, size, t, scale, palette) => {
  const { cx, cy, radius, dotUnit } = getOrbMetrics(size, scale);
  const phaseTime = ((t * 0.58) % SHAPES.length + SHAPES.length) % SHAPES.length;
  const rawIndex = Math.floor(phaseTime);
  const fromIdx = rawIndex % SHAPES.length;
  const toIdx = (fromIdx + 1) % SHAPES.length;
  const rawFrac = phaseTime - rawIndex;
  // Brief hold on each canonical silhouette, smooth transition in the second half
  const blend = smoothstep(Math.max(0, (rawFrac - 0.25) / 0.75));

  const fromShape = SHAPES[fromIdx]!;
  const toShape = SHAPES[toIdx]!;
  const spin = Math.sin(t * 0.4) * 0.08;
  const cosS = Math.cos(spin);
  const sinS = Math.sin(spin);

  for (let i = 0; i < OUTLINE_COUNT; i++) {
    const a = fromShape[i]!;
    const b = toShape[i]!;
    const lx = lerp(a.x, b.x, blend);
    const ly = lerp(a.y, b.y, blend);
    const rx = lx * cosS - ly * sinS;
    const ry = lx * sinS + ly * cosS;

    const shimmer = 0.5 + 0.5 * Math.sin((i / OUTLINE_COUNT) * Math.PI * 4 - t * 2.2);
    // Crisp primary contour + subtle concentric inner echo
    drawDot(
      ctx,
      cx + rx * radius,
      cy + ry * radius,
      (1.0 + shimmer * 0.42) * dotUnit,
      palette.primaryRgb,
      0.56 + shimmer * 0.36,
    );
    if (i % 2 === 0) {
      drawDot(
        ctx,
        cx + rx * radius * 0.66,
        cy + ry * radius * 0.66,
        0.65 * dotUnit,
        palette.mutedRgb,
        0.22 + shimmer * 0.14,
      );
    }
  }
};

registerOrbRenderer("morph", renderMorph);

export function OrbShaping(props: Omit<ThinkingOrbProps, "variant">) {
  return (
    <BaseThinkingOrb
      mode="morph"
      caption="Shaping"
      summary="A dotted outline morphing between circle, triangle and square."
      frame={[240, 240]}
      {...props}
    />
  );
}
