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
  smoothstep,
  type OrbFrameRenderer,
  type Vec3,
} from "@/components/ui/thinking-orb-utils/base-orb";
import type { ThinkingOrbProps } from "@/components/ui/thinking-orb-utils/types";

const SOLVING_POINTS = fibonacciSphere(162);

type Axis = "x" | "y" | "z";

interface SliceMove {
  axis: Axis;
  slice: -1 | 0 | 1;
  dir: 1 | -1;
}

// 6 quarter-turn moves followed by their exact inverses in reverse order so the
// permutation loops cleanly without cumulative drift.
const BASE_MOVES: SliceMove[] = [
  { axis: "y", slice: 1, dir: 1 },
  { axis: "x", slice: -1, dir: 1 },
  { axis: "z", slice: 1, dir: -1 },
  { axis: "y", slice: -1, dir: -1 },
  { axis: "x", slice: 1, dir: 1 },
  { axis: "z", slice: 0, dir: 1 },
];

const MOVE_CYCLE: SliceMove[] = [
  ...BASE_MOVES,
  ...[...BASE_MOVES]
    .reverse()
    .map((m) => ({ axis: m.axis, slice: m.slice, dir: (m.dir * -1) as 1 | -1 })),
];

function classifySlice(val: number): -1 | 0 | 1 {
  if (val < -0.28) return -1;
  if (val > 0.28) return 1;
  return 0;
}

function applyAxisRotation(p: Vec3, axis: Axis, angle: number): Vec3 {
  if (axis === "x") return rotateX(p, angle);
  if (axis === "y") return rotateY(p, angle);
  return rotateZ(p, angle);
}

const STEP_DURATION = 1.1;

const renderRubik: OrbFrameRenderer = (ctx, size, t, scale, palette) => {
  const { cx, cy, radius, dotUnit } = getOrbMetrics(size, scale);
  const totalSteps = MOVE_CYCLE.length;
  const cyclePos = ((t / STEP_DURATION) % totalSteps + totalSteps) % totalSteps;
  const completedSteps = Math.floor(cyclePos) % totalSteps;
  const stepProgress = smoothstep(Math.min(1, (cyclePos - Math.floor(cyclePos)) * 1.18));
  const activeMove = MOVE_CYCLE[completedSteps]!;

  const drawItems: Array<{
    x: number;
    y: number;
    z: number;
    r: number;
    rgb: string;
    alpha: number;
  }> = [];

  for (const origin of SOLVING_POINTS) {
    let p = { ...origin };

    for (let s = 0; s < completedSteps; s++) {
      const move = MOVE_CYCLE[s]!;
      if (classifySlice(p[move.axis]) === move.slice) {
        p = applyAxisRotation(p, move.axis, move.dir * (Math.PI * 0.5));
      }
    }

    const inActiveSlice = classifySlice(p[activeMove.axis]) === activeMove.slice;
    if (inActiveSlice) {
      p = applyAxisRotation(
        p,
        activeMove.axis,
        activeMove.dir * (Math.PI * 0.5) * stepProgress,
      );
      const lift = Math.sin(stepProgress * Math.PI) * 0.08 * (activeMove.slice || 1);
      p = {
        ...p,
        [activeMove.axis]: p[activeMove.axis] + lift,
      };
    }

    const world = rotateX(rotateY(p, t * 0.26 + 0.5), 0.44);
    const proj = projectPoint(world, cx, cy, radius);

    drawItems.push({
      x: proj.x,
      y: proj.y,
      z: proj.z,
      r: (inActiveSlice ? 1.05 + proj.depth * 0.72 : 0.72 + proj.depth * 0.5) * dotUnit,
      rgb: inActiveSlice ? palette.primaryRgb : palette.secondaryRgb,
      alpha: (inActiveSlice ? 0.34 : 0.16) + proj.depth * (inActiveSlice ? 0.6 : 0.42),
    });
  }

  drawItems.sort((a, b) => a.z - b.z);
  for (const item of drawItems) {
    drawDot(ctx, item.x, item.y, item.r, item.rgb, item.alpha);
  }
};

registerOrbRenderer("rubik", renderRubik);

export function OrbSolving(props: Omit<ThinkingOrbProps, "variant">) {
  return (
    <BaseThinkingOrb
      mode="rubik"
      caption="Solving"
      summary="A point-cloud sphere permuted by successive quarter-turn slice rotations."
      frame={[240, 240]}
      {...props}
    />
  );
}
