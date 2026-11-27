import {
  BaseThinkingOrb,
  clamp,
  drawDot,
  drawSegment,
  fibonacciSphere,
  getOrbMetrics,
  lerp,
  projectPoint,
  registerOrbRenderer,
  rotateX,
  rotateY,
  type OrbFrameRenderer,
} from "@/components/ui/thinking-orb-utils/base-orb";
import type { ThinkingOrbProps } from "@/components/ui/thinking-orb-utils/types";

const NODE_SEEDS = fibonacciSphere(22).map((pt, i) => ({
  base: pt,
  freqA: 0.55 + (i % 5) * 0.17,
  freqB: 0.48 + (i % 7) * 0.13,
  phase: i * 1.13,
  amp: 0.14 + (i % 3) * 0.04,
}));

const renderWeb: OrbFrameRenderer = (ctx, size, t, scale, palette) => {
  const { cx, cy, radius, dotUnit } = getOrbMetrics(size, scale);
  const linkThreshold = 0.88;

  const nodes = NODE_SEEDS.map((seed) => {
    const drifted = {
      x: seed.base.x * 0.84 + Math.sin(t * seed.freqA + seed.phase) * seed.amp,
      y: seed.base.y * 0.84 + Math.cos(t * seed.freqB + seed.phase * 1.3) * seed.amp,
      z: seed.base.z * 0.84 + Math.sin(t * seed.freqA * 0.8 - seed.phase) * seed.amp,
    };
    const world = rotateX(rotateY(drifted, t * 0.2), 0.25);
    const proj = projectPoint(world, cx, cy, radius);
    return { world, proj };
  });

  const activeEdges: Array<{ a: number; b: number; dist: number }> = [];
  for (let i = 0; i < nodes.length; i++) {
    for (let j = i + 1; j < nodes.length; j++) {
      const a = nodes[i]!.world;
      const b = nodes[j]!.world;
      const dx = a.x - b.x;
      const dy = a.y - b.y;
      const dz = a.z - b.z;
      const dist = Math.sqrt(dx * dx + dy * dy + dz * dz);
      if (dist < linkThreshold) {
        activeEdges.push({ a: i, b: j, dist });
      }
    }
  }

  for (const edge of activeEdges) {
    const na = nodes[edge.a]!.proj;
    const nb = nodes[edge.b]!.proj;
    const proximity = clamp(1 - edge.dist / linkThreshold, 0, 1);
    const avgDepth = (na.depth + nb.depth) * 0.5;
    drawSegment(
      ctx,
      na.x,
      na.y,
      nb.x,
      nb.y,
      palette.secondaryRgb,
      proximity * (0.14 + avgDepth * 0.24),
      0.72 * dotUnit,
    );
  }

  // Travelling signal pulses along deterministic subset of live links
  for (const edge of activeEdges) {
    if ((edge.a * 13 + edge.b * 7) % 4 !== 0) continue;
    const fade = clamp((linkThreshold - edge.dist) / 0.18, 0, 1);
    if (fade <= 0.05) continue;
    const na = nodes[edge.a]!.proj;
    const nb = nodes[edge.b]!.proj;
    const phaseOffset = ((edge.a * 0.19 + edge.b * 0.37) % 1 + 1) % 1;
    const u = ((t * 0.85 + phaseOffset) % 1 + 1) % 1;
    const sx = lerp(na.x, nb.x, u);
    const sy = lerp(na.y, nb.y, u);
    drawDot(ctx, sx, sy, 1.85 * dotUnit, palette.primaryRgb, 0.94 * fade);
  }

  const sortedNodes = [...nodes].sort((a, b) => a.proj.z - b.proj.z);
  for (const node of sortedNodes) {
    const { x, y, depth } = node.proj;
    drawDot(
      ctx,
      x,
      y,
      (1.25 + depth * 0.85) * dotUnit,
      palette.primaryRgb,
      0.32 + depth * 0.62,
    );
  }
};

registerOrbRenderer("web", renderWeb);

export function OrbConnecting(props: Omit<ThinkingOrbProps, "variant">) {
  return (
    <BaseThinkingOrb
      mode="web"
      caption="Connecting"
      summary="A drifting node graph with proximity links and travelling signals."
      frame={[240, 240]}
      {...props}
    />
  );
}
