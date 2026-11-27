import {
  BaseThinkingOrb,
  clamp,
  drawDot,
  getOrbMetrics,
  projectPoint,
  registerOrbRenderer,
  rotateX,
  rotateY,
  type OrbFrameRenderer,
} from "@/components/ui/thinking-orb-utils/base-orb";
import type { ThinkingOrbProps } from "@/components/ui/thinking-orb-utils/types";

const LATITUDE_COUNT = 11;

const renderWave: OrbFrameRenderer = (ctx, size, t, scale, palette) => {
  const { cx, cy, radius, dotUnit } = getOrbMetrics(size, scale);

  const drawItems: Array<{
    x: number;
    y: number;
    z: number;
    r: number;
    rgb: string;
    alpha: number;
  }> = [];

  for (let row = 0; row < LATITUDE_COUNT; row++) {
    const v = (row / (LATITUDE_COUNT - 1)) * 2 - 1; // -1..1
    const lat = v * 1.18;
    const baseRingR = Math.cos(lat);
    const y = Math.sin(lat);

    // Two detuned sine waves breathing radially along latitude bands
    const waveA = Math.sin(t * 2.15 - lat * 3.2);
    const waveB = Math.sin(t * 1.43 + lat * 2.1);
    const mod = (waveA + waveB) * 0.5; // -1..1
    const ringRadius = baseRingR * (1 + mod * 0.16);
    const crest = clamp((mod + 1) * 0.5, 0, 1);

    const ptsInRing = Math.max(14, Math.round(34 * Math.max(0.35, baseRingR)));
    for (let col = 0; col < ptsInRing; col++) {
      const theta = (col / ptsInRing) * Math.PI * 2 + row * 0.18;
      const world = rotateX(
        rotateY(
          {
            x: Math.cos(theta) * ringRadius,
            y,
            z: Math.sin(theta) * ringRadius,
          },
          t * 0.22,
        ),
        0.46,
      );
      const proj = projectPoint(world, cx, cy, radius);
      drawItems.push({
        x: proj.x,
        y: proj.y,
        z: proj.z,
        r: (0.65 + proj.depth * 0.5 + crest * 0.65) * dotUnit,
        rgb: crest > 0.55 ? palette.primaryRgb : palette.secondaryRgb,
        alpha: (0.16 + crest * 0.34) + proj.depth * 0.45,
      });
    }
  }

  drawItems.sort((a, b) => a.z - b.z);
  for (const item of drawItems) {
    drawDot(ctx, item.x, item.y, item.r, item.rgb, item.alpha);
  }
};

registerOrbRenderer("wave", renderWave);

export function OrbListening(props: Omit<ThinkingOrbProps, "variant">) {
  return (
    <BaseThinkingOrb
      mode="wave"
      caption="Listening"
      summary="Latitude rings breathing in and out on two detuned sine waves."
      frame={[240, 240]}
      {...props}
    />
  );
}
