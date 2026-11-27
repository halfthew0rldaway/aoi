import {
  BaseThinkingOrb,
  drawDot,
  fibonacciSphere,
  getOrbMetrics,
  projectPoint,
  registerOrbRenderer,
  rotateX,
  rotateY,
  rotateZ,
  type OrbFrameRenderer,
  type Vec3,
} from "@/components/ui/thinking-orb-utils/base-orb";
import type { ThinkingOrbProps } from "@/components/ui/thinking-orb-utils/types";

const CORE_SPHERE = fibonacciSphere(84);

const ORBIT_RINGS = [
  { tiltX: 0.95, tiltZ: 0.38, speed: 1.15, phase: 0.2, rx: 1.06, ry: 0.96 },
  { tiltX: -0.78, tiltZ: 1.05, speed: -0.92, phase: 1.7, rx: 1.0, ry: 1.05 },
  { tiltX: 0.32, tiltZ: -0.88, speed: 1.38, phase: 3.1, rx: 1.08, ry: 0.92 },
  { tiltX: -1.18, tiltZ: -0.34, speed: -1.1, phase: 4.4, rx: 0.95, ry: 1.04 },
] as const;

const TRACK_STEPS = 44;
const PARTICLES_PER_ORBIT = 11;

const renderOrbits: OrbFrameRenderer = (ctx, size, t, scale, palette) => {
  const { cx, cy, radius, dotUnit } = getOrbMetrics(size, scale);
  const coreRadius = radius * 0.66;
  const orbitRadius = radius * 0.98;

  const drawItems: Array<{
    x: number;
    y: number;
    z: number;
    r: number;
    rgb: string;
    alpha: number;
  }> = [];

  for (const pt of CORE_SPHERE) {
    const p = rotateX(rotateY(pt, t * 0.24), 0.3);
    const proj = projectPoint(p, cx, cy, coreRadius);
    drawItems.push({
      x: proj.x,
      y: proj.y,
      z: proj.z * 0.66,
      r: (0.55 + proj.depth * 0.45) * dotUnit,
      rgb: palette.mutedRgb,
      alpha: 0.1 + proj.depth * 0.18,
    });
  }

  for (const ring of ORBIT_RINGS) {
    for (let s = 0; s < TRACK_STEPS; s++) {
      const theta = (s / TRACK_STEPS) * Math.PI * 2;
      const raw: Vec3 = {
        x: Math.cos(theta) * ring.rx,
        y: Math.sin(theta) * ring.ry,
        z: 0,
      };
      const tilted = rotateZ(rotateX(raw, ring.tiltX), ring.tiltZ);
      const proj = projectPoint(tilted, cx, cy, orbitRadius);
      drawItems.push({
        x: proj.x,
        y: proj.y,
        z: proj.z,
        r: 0.5 * dotUnit,
        rgb: palette.secondaryRgb,
        alpha: 0.08 + proj.depth * 0.12,
      });
    }

    for (let i = 0; i < PARTICLES_PER_ORBIT; i++) {
      const headWeight = 1 - i / PARTICLES_PER_ORBIT;
      const theta = ring.phase + t * ring.speed - i * 0.21;
      const raw: Vec3 = {
        x: Math.cos(theta) * ring.rx,
        y: Math.sin(theta) * ring.ry,
        z: 0,
      };
      const tilted = rotateZ(rotateX(raw, ring.tiltX), ring.tiltZ);
      const proj = projectPoint(tilted, cx, cy, orbitRadius);
      drawItems.push({
        x: proj.x,
        y: proj.y,
        z: proj.z + 0.01,
        r: (0.75 + headWeight * 1.15) * (0.65 + proj.depth * 0.45) * dotUnit,
        rgb: headWeight > 0.65 ? palette.primaryRgb : palette.secondaryRgb,
        alpha: (0.18 + headWeight * 0.72) * (0.45 + proj.depth * 0.55),
      });
    }
  }

  drawItems.sort((a, b) => a.z - b.z);
  for (const item of drawItems) {
    drawDot(ctx, item.x, item.y, item.r, item.rgb, item.alpha);
  }
};

registerOrbRenderer("orbits", renderOrbits);

export function OrbWorking(props: Omit<ThinkingOrbProps, "variant">) {
  return (
    <BaseThinkingOrb
      mode="orbits"
      caption="Working"
      summary="Particles tracing tilted orbital rings around a ghosted sphere."
      frame={[240, 240]}
      {...props}
    />
  );
}
