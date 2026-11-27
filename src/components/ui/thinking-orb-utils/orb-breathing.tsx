import {
  BaseThinkingOrb,
  clamp,
  drawDot,
  getOrbMetrics,
  registerOrbRenderer,
  type OrbFrameRenderer,
} from "@/components/ui/thinking-orb-utils/base-orb";
import type { ThinkingOrbProps } from "@/components/ui/thinking-orb-utils/types";

const RING_BANDS = [
  { baseR: 0.64, count: 28 },
  { baseR: 0.73, count: 34 },
  { baseR: 0.82, count: 40 },
  { baseR: 0.91, count: 44 },
  { baseR: 1.0, count: 48 },
] as const;

const renderRing: OrbFrameRenderer = (ctx, size, t, scale, palette) => {
  const { cx, cy, radius, dotUnit } = getOrbMetrics(size, scale);
  const globalBreath = 1 + 0.065 * Math.sin(t * 1.25);

  for (let b = 0; b < RING_BANDS.length; b++) {
    const band = RING_BANDS[b]!;
    const bandNorm = b / (RING_BANDS.length - 1);
    const ripple = Math.sin(t * 2.35 - b * 1.05);
    const radialPulse = band.baseR * globalBreath + ripple * 0.042;
    const crest = clamp((ripple + 1) * 0.5, 0, 1);

    for (let i = 0; i < band.count; i++) {
      const theta =
        (i / band.count) * Math.PI * 2 +
        (b % 2 === 0 ? t * 0.14 : -t * 0.1) +
        b * 0.2;
      const harmonic = 0.018 * Math.sin(theta * 3 + t * 1.6);
      const r = (radialPulse + harmonic) * radius;
      const x = cx + Math.cos(theta) * r;
      const y = cy + Math.sin(theta) * r;

      const dotR = (0.78 + crest * 0.62 + (1 - Math.abs(bandNorm - 0.5)) * 0.28) * dotUnit;
      const alpha = 0.24 + crest * 0.58;
      const rgb = crest > 0.5 ? palette.primaryRgb : palette.secondaryRgb;
      drawDot(ctx, x, y, dotR, rgb, alpha);
    }
  }
};

registerOrbRenderer("ring", renderRing);

export function OrbBreathing(props: Omit<ThinkingOrbProps, "variant">) {
  return (
    <BaseThinkingOrb
      mode="ring"
      caption="Thinking"
      summary="A face-on ring pulsing with a slow radial ripple."
      frame={[240, 240]}
      {...props}
    />
  );
}
