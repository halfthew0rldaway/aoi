import * as React from "react";

import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";

export const SPIDER_CURSOR_STORAGE_KEY = "aoi.spiderCursor.v1";
const SPIDER_CURSOR_EVENT = "aoi:spider-cursor-change";

const IS_JSDOM =
  typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent);

export function getSpiderCursorEnabled(): boolean {
  try {
    const raw = window.localStorage.getItem(SPIDER_CURSOR_STORAGE_KEY);
    // Default ON in Studio mode so the user experiences it immediately; 1-click toggleable
    return raw === null ? true : raw === "1";
  } catch {
    return true;
  }
}

export function setSpiderCursorEnabled(enabled: boolean): void {
  try {
    window.localStorage.setItem(SPIDER_CURSOR_STORAGE_KEY, enabled ? "1" : "0");
    window.dispatchEvent(new Event(SPIDER_CURSOR_EVENT));
  } catch {
    // ignore storage errors
  }
}

interface LegSpec {
  side: -1 | 1;
  index: number; // 0 (front) .. 3 (rear)
  gaitGroup: 0 | 1;
  hipOffsetX: number;
  hipOffsetY: number;
  restAngle: number; // relative to body heading (radians)
  restRadius: number;
  femur: number;
  tibia: number;
}

interface LegState {
  spec: LegSpec;
  footX: number;
  footY: number;
  startX: number;
  startY: number;
  targetX: number;
  targetY: number;
  stepping: boolean;
  stepProgress: number; // 0..1
  stepDuration: number; // seconds
}

interface FootPrint {
  x: number;
  y: number;
  age: number;
}

interface ClickPulse {
  x: number;
  y: number;
  age: number;
}

const LEG_SPECS: LegSpec[] = [
  // Front pair (longer, reaches forward)
  { side: -1, index: 0, gaitGroup: 0, hipOffsetX: 4.5, hipOffsetY: -3.2, restAngle: -0.62, restRadius: 27, femur: 15, tibia: 18 },
  { side: 1, index: 0, gaitGroup: 1, hipOffsetX: 4.5, hipOffsetY: 3.2, restAngle: 0.62, restRadius: 27, femur: 15, tibia: 18 },
  // Mid-front pair
  { side: -1, index: 1, gaitGroup: 1, hipOffsetX: 1.8, hipOffsetY: -3.8, restAngle: -1.24, restRadius: 24, femur: 13.5, tibia: 16.5 },
  { side: 1, index: 1, gaitGroup: 0, hipOffsetX: 1.8, hipOffsetY: 3.8, restAngle: 1.24, restRadius: 24, femur: 13.5, tibia: 16.5 },
  // Mid-rear pair
  { side: -1, index: 2, gaitGroup: 0, hipOffsetX: -1.4, hipOffsetY: -3.6, restAngle: -1.88, restRadius: 24.5, femur: 13.5, tibia: 16.5 },
  { side: 1, index: 2, gaitGroup: 1, hipOffsetX: -1.4, hipOffsetY: 3.6, restAngle: 1.88, restRadius: 24.5, femur: 13.5, tibia: 16.5 },
  // Rear pair (longer stabilizer)
  { side: -1, index: 3, gaitGroup: 1, hipOffsetX: -4.2, hipOffsetY: -2.8, restAngle: -2.46, restRadius: 28, femur: 15, tibia: 18.5 },
  { side: 1, index: 3, gaitGroup: 0, hipOffsetX: -4.2, hipOffsetY: 2.8, restAngle: 2.46, restRadius: 28, femur: 15, tibia: 18.5 },
];

function wrapAngle(a: number): number {
  let r = a;
  while (r > Math.PI) r -= Math.PI * 2;
  while (r < -Math.PI) r += Math.PI * 2;
  return r;
}

function easeInOutCubic(t: number): number {
  return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
}

/**
 * Analytical 2-bone Inverse Kinematics (Law of Cosines).
 * Returns the knee joint coordinates with natural outward arachnid bend + lift arch.
 */
function solveTwoBoneIK(
  hx: number,
  hy: number,
  fx: number,
  fy: number,
  l1: number,
  l2: number,
  bendDir: number,
  liftArch: number,
): [number, number] {
  const dx = fx - hx;
  const dy = fy - hy;
  const rawDist = Math.hypot(dx, dy);
  const minDist = Math.abs(l1 - l2) + 0.5;
  const maxDist = l1 + l2 - 0.35;
  const d = Math.max(minDist, Math.min(maxDist, rawDist));

  const baseAngle = Math.atan2(dy, dx);
  const cosAlpha = Math.max(-1, Math.min(1, (l1 * l1 + d * d - l2 * l2) / (2 * l1 * d)));
  const alpha = Math.acos(cosAlpha);

  const kneeAngle = baseAngle + bendDir * alpha;
  // Subtle upward arch when stepping to convey physical leg lift
  const kx = hx + Math.cos(kneeAngle) * l1;
  const ky = hy + Math.sin(kneeAngle) * l1 - liftArch * 4.5;
  return [kx, ky];
}

function isEditableTarget(el: EventTarget | null): boolean {
  if (!(el instanceof HTMLElement)) return false;
  const tag = el.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || el.isContentEditable;
}

/**
 * Editorial-grade procedural 2-bone IK Spider Crawler Cursor.
 * Pure Canvas2D, zero external dependencies, high-DPI crisp, sleeps at 0% CPU when idle.
 */
export const SpiderCrawlerCursor = React.memo(function SpiderCrawlerCursor() {
  const reducedMotion = usePrefersReducedMotion();
  const canvasRef = React.useRef<HTMLCanvasElement | null>(null);
  const [enabled, setEnabled] = React.useState<boolean>(() =>
    typeof window !== "undefined" ? getSpiderCursorEnabled() : false,
  );

  React.useEffect(() => {
    const sync = () => setEnabled(getSpiderCursorEnabled());
    window.addEventListener(SPIDER_CURSOR_EVENT, sync);
    window.addEventListener("storage", sync);
    return () => {
      window.removeEventListener(SPIDER_CURSOR_EVENT, sync);
      window.removeEventListener("storage", sync);
    };
  }, []);

  React.useEffect(() => {
    if (!enabled || reducedMotion || IS_JSDOM) return;
    // Skip on coarse/touch-only pointers
    if (typeof window.matchMedia === "function" && window.matchMedia("(pointer: coarse)").matches) {
      return;
    }

    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    let disposed = false;
    let rafId: number | null = null;
    let lastTime = 0;
    let width = window.innerWidth;
    let height = window.innerHeight;
    let dpr = Math.min(2, window.devicePixelRatio || 1);

    const resize = () => {
      width = window.innerWidth;
      height = window.innerHeight;
      dpr = Math.min(2, window.devicePixelRatio || 1);
      canvas.width = Math.max(1, Math.floor(width * dpr));
      canvas.height = Math.max(1, Math.floor(height * dpr));
      canvas.style.width = `${width}px`;
      canvas.style.height = `${height}px`;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };
    resize();

    // Pointer & body kinematics
    let hasPointer = false;
    let pointerX = width * 0.65;
    let pointerY = height * 0.55;
    let bodyX = pointerX - 28;
    let bodyY = pointerY + 18;
    let vx = 0;
    let vy = 0;
    let heading = -0.5;
    let overInput = false;
    let opacityCurrent = 0;
    let palpFlare = 0;
    let silkAnchorX = bodyX;
    let silkAnchorY = bodyY;
    let silkAlpha = 0;

    const footprints: FootPrint[] = [];
    const pulses: ClickPulse[] = [];

    const idealFoothold = (spec: LegSpec, bx: number, by: number, ang: number, leadX: number, leadY: number): [number, number] => {
      const worldAngle = ang + spec.restAngle;
      return [
        bx + Math.cos(worldAngle) * spec.restRadius + leadX,
        by + Math.sin(worldAngle) * spec.restRadius + leadY,
      ];
    };

    const legs: LegState[] = LEG_SPECS.map((spec) => {
      const [fx, fy] = idealFoothold(spec, bodyX, bodyY, heading, 0, 0);
      return {
        spec,
        footX: fx,
        footY: fy,
        startX: fx,
        startY: fy,
        targetX: fx,
        targetY: fy,
        stepping: false,
        stepProgress: 1,
        stepDuration: 0.11,
      };
    });

    const resetAtPointer = (px: number, py: number) => {
      bodyX = px - 26;
      bodyY = py + 12;
      vx = 0;
      vy = 0;
      heading = Math.atan2(py - bodyY, px - bodyX);
      silkAnchorX = bodyX;
      silkAnchorY = bodyY;
      for (const leg of legs) {
        const [fx, fy] = idealFoothold(leg.spec, bodyX, bodyY, heading, 0, 0);
        leg.footX = fx;
        leg.footY = fy;
        leg.startX = fx;
        leg.startY = fy;
        leg.targetX = fx;
        leg.targetY = fy;
        leg.stepping = false;
        leg.stepProgress = 1;
      }
    };

    const wake = () => {
      if (disposed || document.hidden || rafId !== null) return;
      lastTime = performance.now();
      rafId = window.requestAnimationFrame(tick);
    };

    const onPointerMove = (e: PointerEvent) => {
      if (e.pointerType === "touch") return;
      pointerX = e.clientX;
      pointerY = e.clientY;
      overInput = isEditableTarget(e.target);
      if (!hasPointer) {
        hasPointer = true;
        resetAtPointer(pointerX, pointerY);
      }
      wake();
    };

    const onPointerDown = (e: PointerEvent) => {
      if (e.pointerType === "touch") return;
      pointerX = e.clientX;
      pointerY = e.clientY;
      palpFlare = 1;
      pulses.push({ x: pointerX, y: pointerY, age: 0 });
      if (pulses.length > 4) pulses.shift();
      wake();
    };

    const onPointerLeave = () => {
      hasPointer = false;
      wake();
    };

    const tick = (now: number) => {
      rafId = null;
      if (disposed || document.hidden) return;

      const dt = Math.min(0.04, Math.max(0.004, (now - lastTime) / 1000));
      lastTime = now;

      // Smooth fade in/out + subtle dimming over text inputs
      const targetOpacity = !hasPointer ? 0 : overInput ? 0.34 : 0.92;
      opacityCurrent += (targetOpacity - opacityCurrent) * Math.min(1, dt * 10);

      // Polite standoff ~26px behind cursor tip so it never covers clickable UI or text
      const dxToPtr = pointerX - bodyX;
      const dyToPtr = pointerY - bodyY;
      const distToPtr = Math.hypot(dxToPtr, dyToPtr);
      const standoff = 26;

      if (distToPtr > standoff) {
        const excess = distToPtr - standoff;
        const dirX = dxToPtr / distToPtr;
        const dirY = dyToPtr / distToPtr;
        // Brisk, agile critically-damped steering
        const pull = Math.min(2150, excess * 24.5);
        vx += (dirX * pull - vx * 8.2) * dt;
        vy += (dirY * pull - vy * 8.2) * dt;

        // Subtle silk dragline when sprinting across the viewport
        if (distToPtr > 120) {
          silkAlpha = Math.min(0.24, silkAlpha + dt * 1.4);
        } else {
          silkAlpha = Math.max(0, silkAlpha - dt * 1.6);
          if (silkAlpha <= 0.01) {
            silkAnchorX = bodyX;
            silkAnchorY = bodyY;
          }
        }
      } else {
        vx *= Math.exp(-15 * dt);
        vy *= Math.exp(-15 * dt);
        silkAlpha = Math.max(0, silkAlpha - dt * 2.0);
      }

      bodyX += vx * dt;
      bodyY += vy * dt;

      const speed = Math.hypot(vx, vy);
      if (distToPtr > 8) {
        const desiredHeading = Math.atan2(dyToPtr, dxToPtr);
        const diff = wrapAngle(desiredHeading - heading);
        heading = wrapAngle(heading + diff * Math.min(1, dt * (speed > 20 ? 16 : 8)));
      }

      palpFlare = Math.max(0, palpFlare - dt * 4.5);

      // Update alternating tetrapod gait (snappy scurry cadence)
      const strideLeadX = Math.max(-18, Math.min(18, vx * 0.08));
      const strideLeadY = Math.max(-18, Math.min(18, vy * 0.08));
      const groupStepping = [false, false];
      for (const leg of legs) {
        if (leg.stepping) groupStepping[leg.spec.gaitGroup] = true;
      }

      let anyStepping = false;
      for (const leg of legs) {
        const [ix, iy] = idealFoothold(leg.spec, bodyX, bodyY, heading, strideLeadX, strideLeadY);
        if (leg.stepping) {
          leg.stepProgress = Math.min(1, leg.stepProgress + dt / leg.stepDuration);
          const e = easeInOutCubic(leg.stepProgress);
          leg.footX = leg.startX + (leg.targetX - leg.startX) * e;
          leg.footY = leg.startY + (leg.targetY - leg.startY) * e;
          if (leg.stepProgress >= 1) {
            leg.stepping = false;
            leg.footX = leg.targetX;
            leg.footY = leg.targetY;
            if (speed > 18) {
              footprints.push({ x: leg.footX, y: leg.footY, age: 0 });
              if (footprints.length > 14) footprints.shift();
            }
          } else {
            anyStepping = true;
          }
        } else {
          const drift = Math.hypot(ix - leg.footX, iy - leg.footY);
          const threshold = 11.5 + (leg.spec.index === 0 || leg.spec.index === 3 ? 2 : 0);
          const oppositeGroup = leg.spec.gaitGroup === 0 ? 1 : 0;
          const emergency = drift > threshold * 1.6;
          if ((drift > threshold && !groupStepping[oppositeGroup]) || emergency) {
            leg.stepping = true;
            leg.stepProgress = 0;
            leg.stepDuration = Math.max(0.04, Math.min(0.086, 0.084 - speed * 0.00009));
            leg.startX = leg.footX;
            leg.startY = leg.footY;
            leg.targetX = ix;
            leg.targetY = iy;
            groupStepping[leg.spec.gaitGroup] = true;
            anyStepping = true;
          }
        }
      }

      // Advance ephemeral footprints & click pulses
      for (let i = footprints.length - 1; i >= 0; i -= 1) {
        footprints[i].age += dt;
        if (footprints[i].age > 0.28) footprints.splice(i, 1);
      }
      for (let i = pulses.length - 1; i >= 0; i -= 1) {
        pulses[i].age += dt;
        if (pulses[i].age > 0.34) pulses.splice(i, 1);
      }

      // --- Render ---
      ctx.clearRect(0, 0, width, height);

      if (opacityCurrent > 0.01) {
        ctx.save();
        ctx.globalAlpha = opacityCurrent;
        ctx.lineCap = "round";
        ctx.lineJoin = "round";

        // 1. Faint silk dragline during fast leaps
        if (silkAlpha > 0.01) {
          const cosH = Math.cos(heading);
          const sinH = Math.sin(heading);
          const tailX = bodyX - cosH * 11;
          const tailY = bodyY - sinH * 11;
          ctx.beginPath();
          ctx.moveTo(silkAnchorX, silkAnchorY);
          ctx.lineTo(tailX, tailY);
          ctx.strokeStyle = `rgba(147, 197, 253, ${silkAlpha.toFixed(3)})`;
          ctx.lineWidth = 0.65;
          ctx.stroke();
        }

        // 2. Micro contact footprints
        for (const fp of footprints) {
          const a = (1 - fp.age / 0.28) * 0.34;
          ctx.fillStyle = `rgba(147, 197, 253, ${a.toFixed(3)})`;
          ctx.beginPath();
          ctx.arc(fp.x, fp.y, 1.05, 0, Math.PI * 2);
          ctx.fill();
        }

        // 3. Minimalist click pulse ring (hairline, no blurry glow)
        for (const p of pulses) {
          const t = p.age / 0.34;
          const r = 4 + easeInOutCubic(t) * 16;
          const a = (1 - t) * 0.42;
          ctx.beginPath();
          ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
          ctx.strokeStyle = `rgba(96, 165, 250, ${a.toFixed(3)})`;
          ctx.lineWidth = 0.9;
          ctx.stroke();
        }

        // 4. 8 Articulated 2-Bone IK Legs
        const cosH = Math.cos(heading);
        const sinH = Math.sin(heading);

        for (const leg of legs) {
          const hx = bodyX + leg.spec.hipOffsetX * cosH - leg.spec.hipOffsetY * sinH;
          const hy = bodyY + leg.spec.hipOffsetX * sinH + leg.spec.hipOffsetY * cosH;
          const lift = leg.stepping ? Math.sin(leg.stepProgress * Math.PI) : 0;

          // Bend knees outward/forward naturally (front legs bend forward, rear legs bend back)
          const bendDir = leg.spec.index < 2 ? leg.spec.side : -leg.spec.side;
          const [kx, ky] = solveTwoBoneIK(
            hx,
            hy,
            leg.footX,
            leg.footY,
            leg.spec.femur,
            leg.spec.tibia,
            bendDir,
            lift,
          );

          // Femur (body -> knee)
          ctx.beginPath();
          ctx.moveTo(hx, hy);
          ctx.lineTo(kx, ky);
          ctx.strokeStyle = leg.stepping
            ? "rgba(226, 232, 240, 0.88)"
            : "rgba(203, 213, 225, 0.68)";
          ctx.lineWidth = 1.25;
          ctx.stroke();

          // Tibia + tarsus (knee -> foot)
          ctx.beginPath();
          ctx.moveTo(kx, ky);
          ctx.lineTo(leg.footX, leg.footY);
          ctx.strokeStyle = leg.stepping
            ? "rgba(147, 197, 253, 0.85)"
            : "rgba(148, 163, 184, 0.56)";
          ctx.lineWidth = 0.9;
          ctx.stroke();

          // Precision mechanical knee pin
          ctx.fillStyle = leg.stepping
            ? "rgba(96, 165, 250, 0.95)"
            : "rgba(226, 232, 240, 0.72)";
          ctx.beginPath();
          ctx.arc(kx, ky, 1.2, 0, Math.PI * 2);
          ctx.fill();

          // Foot tip contact dot
          ctx.fillStyle = "rgba(226, 232, 240, 0.62)";
          ctx.beginPath();
          ctx.arc(leg.footX, leg.footY, 0.85, 0, Math.PI * 2);
          ctx.fill();
        }

        // 5. Architectural Obsidian-Silver Body (Cephalothorax + Faceted Abdomen + Pedipalps)
        ctx.save();
        ctx.translate(bodyX, bodyY);
        ctx.rotate(heading);

        // Twin delicate front pedipalps
        const flare = palpFlare * 0.28;
        for (const s of [-1, 1] as const) {
          ctx.beginPath();
          ctx.moveTo(5.5, s * 1.9);
          ctx.lineTo(9.2, s * (3.1 + flare * 5));
          ctx.lineTo(11.6, s * (1.8 + flare * 2));
          ctx.strokeStyle = "rgba(147, 197, 253, 0.72)";
          ctx.lineWidth = 0.85;
          ctx.stroke();
        }

        // Tapered faceted abdomen (rear)
        ctx.beginPath();
        ctx.moveTo(-2.5, 0);
        ctx.lineTo(-6.2, -4.1);
        ctx.lineTo(-11.4, -2.0);
        ctx.lineTo(-13.2, 0);
        ctx.lineTo(-11.4, 2.0);
        ctx.lineTo(-6.2, 4.1);
        ctx.closePath();
        ctx.fillStyle = "#0b0d12";
        ctx.fill();
        ctx.strokeStyle = "rgba(226, 232, 240, 0.76)";
        ctx.lineWidth = 1.0;
        ctx.stroke();

        // Dorsal hairline spine mark on abdomen
        ctx.beginPath();
        ctx.moveTo(-4.8, 0);
        ctx.lineTo(-10.4, 0);
        ctx.strokeStyle = "rgba(96, 165, 250, 0.55)";
        ctx.lineWidth = 0.8;
        ctx.stroke();

        // Angular cephalothorax (front)
        ctx.beginPath();
        ctx.moveTo(6.6, 0);
        ctx.lineTo(3.2, -3.5);
        ctx.lineTo(-2.4, -2.7);
        ctx.lineTo(-3.2, 0);
        ctx.lineTo(-2.4, 2.7);
        ctx.lineTo(3.2, 3.5);
        ctx.closePath();
        ctx.fillStyle = "#0e1118";
        ctx.fill();
        ctx.strokeStyle = "rgba(241, 245, 249, 0.86)";
        ctx.lineWidth = 1.05;
        ctx.stroke();

        // Single precision AOI cobalt-ice optical glint (restrained, not cartoon eyes)
        ctx.fillStyle = "#60a5fa";
        ctx.beginPath();
        ctx.arc(3.6, 0, 1.35, 0, Math.PI * 2);
        ctx.fill();

        ctx.restore();
        ctx.restore();
      }

      // Auto-sleep RAF when completely settled (0% idle CPU)
      const opacitySettled = Math.abs(targetOpacity - opacityCurrent) < 0.01;
      const moving = speed > 0.35 || distToPtr > standoff + 1.5;
      if (moving || anyStepping || footprints.length > 0 || pulses.length > 0 || palpFlare > 0.01 || !opacitySettled) {
        rafId = window.requestAnimationFrame(tick);
      }
    };

    window.addEventListener("pointermove", onPointerMove, { passive: true });
    window.addEventListener("pointerdown", onPointerDown, { passive: true });
    window.addEventListener("resize", resize, { passive: true });
    document.addEventListener("mouseleave", onPointerLeave);

    return () => {
      disposed = true;
      if (rafId !== null) window.cancelAnimationFrame(rafId);
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerdown", onPointerDown);
      window.removeEventListener("resize", resize);
      document.removeEventListener("mouseleave", onPointerLeave);
    };
  }, [enabled, reducedMotion]);

  if (!enabled || reducedMotion || IS_JSDOM) return null;

  return (
    <canvas
      ref={canvasRef}
      aria-hidden="true"
      className="spider-crawler-cursor pointer-events-none fixed inset-0 z-40"
    />
  );
});
