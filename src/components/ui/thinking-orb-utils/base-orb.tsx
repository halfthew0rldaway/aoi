"use client";

import * as React from "react";
import { cn } from "@/lib/utils";
import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import type {
  BaseThinkingOrbProps,
  ThinkingOrbMode,
  ThinkingOrbSurface,
} from "@/components/ui/thinking-orb-utils/types";

export interface Vec3 {
  x: number;
  y: number;
  z: number;
}

export interface ProjectedPoint {
  x: number;
  y: number;
  z: number;
  depth: number;
  persp: number;
}

export interface OrbPalette {
  primaryRgb: string;
  secondaryRgb: string;
  mutedRgb: string;
  isDark: boolean;
}

export type OrbFrameRenderer = (
  ctx: CanvasRenderingContext2D,
  size: number,
  t: number,
  scale: number,
  palette: OrbPalette,
) => void;

const ORB_RENDERERS = new Map<ThinkingOrbMode, OrbFrameRenderer>();

/** Registers a pure canvas frame renderer for a specific orb mode. */
export function registerOrbRenderer(
  mode: ThinkingOrbMode,
  renderer: OrbFrameRenderer,
): void {
  ORB_RENDERERS.set(mode, renderer);
}

export function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, value));
}

export function lerp(a: number, b: number, t: number): number {
  return a + (b - a) * t;
}

export function smoothstep(t: number): number {
  const c = clamp(t, 0, 1);
  return c * c * (3 - 2 * c);
}

export function rotateX(p: Vec3, angle: number): Vec3 {
  const cos = Math.cos(angle);
  const sin = Math.sin(angle);
  return {
    x: p.x,
    y: p.y * cos - p.z * sin,
    z: p.y * sin + p.z * cos,
  };
}

export function rotateY(p: Vec3, angle: number): Vec3 {
  const cos = Math.cos(angle);
  const sin = Math.sin(angle);
  return {
    x: p.x * cos + p.z * sin,
    y: p.y,
    z: -p.x * sin + p.z * cos,
  };
}

export function rotateZ(p: Vec3, angle: number): Vec3 {
  const cos = Math.cos(angle);
  const sin = Math.sin(angle);
  return {
    x: p.x * cos - p.y * sin,
    y: p.x * sin + p.y * cos,
    z: p.z,
  };
}

export function projectPoint(
  p: Vec3,
  cx: number,
  cy: number,
  radius: number,
  fov = 3.4,
): ProjectedPoint {
  const denom = Math.max(0.6, fov - p.z);
  const persp = fov / denom;
  return {
    x: cx + p.x * radius * persp,
    y: cy + p.y * radius * persp,
    z: p.z,
    depth: clamp((p.z + 1) * 0.5, 0, 1),
    persp,
  };
}

export function fibonacciSphere(count: number): Vec3[] {
  const pts: Vec3[] = [];
  if (count <= 0) return pts;
  const goldenAngle = Math.PI * (3 - Math.sqrt(5));
  for (let i = 0; i < count; i++) {
    const y = count === 1 ? 0 : 1 - (i / (count - 1)) * 2;
    const r = Math.sqrt(Math.max(0, 1 - y * y));
    const theta = goldenAngle * i;
    pts.push({
      x: Math.cos(theta) * r,
      y,
      z: Math.sin(theta) * r,
    });
  }
  return pts;
}

export function drawDot(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  radius: number,
  rgb: string,
  alpha: number,
): void {
  if (alpha <= 0.01 || radius <= 0.05) return;
  ctx.beginPath();
  ctx.arc(x, y, radius, 0, Math.PI * 2);
  ctx.fillStyle = `rgba(${rgb}, ${clamp(alpha, 0, 1).toFixed(3)})`;
  ctx.fill();
}

export function drawSegment(
  ctx: CanvasRenderingContext2D,
  x1: number,
  y1: number,
  x2: number,
  y2: number,
  rgb: string,
  alpha: number,
  lineWidth = 0.75,
): void {
  if (alpha <= 0.01) return;
  ctx.beginPath();
  ctx.moveTo(x1, y1);
  ctx.lineTo(x2, y2);
  ctx.strokeStyle = `rgba(${rgb}, ${clamp(alpha, 0, 1).toFixed(3)})`;
  ctx.lineWidth = lineWidth;
  ctx.stroke();
}

/**
 * Computes crisp unit radius and dot scale factor relative to canvas size so
 * orbs read well at both compact (44px) and hero (240px) dimensions.
 */
export function getOrbMetrics(size: number, scale: number) {
  const safeScale = clamp(scale, 0.25, 2.5);
  const cx = size * 0.5;
  const cy = size * 0.5;
  const radius = size * 0.37 * safeScale;
  const dotUnit = clamp(size / 96, 0.7, 1.85);
  return { cx, cy, radius, dotUnit };
}

function resolveSurfaceTheme(surface: ThinkingOrbSurface): "dark" | "light" {
  if (surface === "dark" || surface === "light") {
    return surface;
  }
  if (typeof document !== "undefined") {
    const root = document.documentElement;
    if (root.classList.contains("dark") || root.dataset.theme === "dark") {
      return "dark";
    }
    if (root.classList.contains("light") || root.dataset.theme === "light") {
      return "light";
    }
  }
  if (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-color-scheme: light)")?.matches
  ) {
    return "light";
  }
  return "dark";
}

function paletteForTheme(theme: "dark" | "light"): OrbPalette {
  if (theme === "light") {
    return {
      primaryRgb: "24, 24, 27",
      secondaryRgb: "113, 113, 122",
      mutedRgb: "161, 161, 170",
      isDark: false,
    };
  }
  return {
    primaryRgb: "237, 237, 236",
    secondaryRgb: "142, 142, 147",
    mutedRgb: "82, 82, 91",
    isDark: true,
  };
}

function fallbackRenderer(
  ctx: CanvasRenderingContext2D,
  size: number,
  t: number,
  scale: number,
  palette: OrbPalette,
): void {
  const { cx, cy, radius, dotUnit } = getOrbMetrics(size, scale);
  const pts = fibonacciSphere(72);
  for (const pt of pts) {
    const rotated = rotateY(pt, t * 0.45);
    const p = projectPoint(rotated, cx, cy, radius);
    drawDot(
      ctx,
      p.x,
      p.y,
      (0.8 + p.depth * 0.7) * dotUnit,
      palette.primaryRgb,
      0.16 + p.depth * 0.58,
    );
  }
}

const STATIC_POSE_TIME = 1.55;

export function BaseThinkingOrb({
  mode,
  surface = "auto",
  size = 96,
  speed = 1,
  scale = 1,
  playback = "play",
  className,
  showCaption = false,
  caption,
  summary,
}: BaseThinkingOrbProps) {
  const canvasRef = React.useRef<HTMLCanvasElement | null>(null);
  const reducedMotion = usePrefersReducedMotion();
  const [resolvedTheme, setResolvedTheme] = React.useState<"dark" | "light">(
    () => resolveSurfaceTheme(surface),
  );

  const speedRef = React.useRef(speed);
  const scaleRef = React.useRef(scale);
  speedRef.current = speed;
  scaleRef.current = scale;

  React.useEffect(() => {
    setResolvedTheme(resolveSurfaceTheme(surface));
    if (surface !== "auto") return;

    const update = () => setResolvedTheme(resolveSurfaceTheme("auto"));
    let observer: MutationObserver | undefined;
    if (
      typeof document !== "undefined" &&
      typeof MutationObserver !== "undefined"
    ) {
      observer = new MutationObserver(update);
      observer.observe(document.documentElement, {
        attributes: true,
        attributeFilter: ["class", "data-theme"],
      });
    }

    let mediaQuery: MediaQueryList | undefined;
    if (
      typeof window !== "undefined" &&
      typeof window.matchMedia === "function"
    ) {
      mediaQuery = window.matchMedia("(prefers-color-scheme: light)");
      mediaQuery.addEventListener?.("change", update);
    }

    return () => {
      observer?.disconnect();
      mediaQuery?.removeEventListener?.("change", update);
    };
  }, [surface]);

  const resolvedSize = Math.max(16, size);
  const shouldPause = playback === "pause" || reducedMotion;

  React.useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;

    const dpr = Math.min(
      typeof window !== "undefined" ? window.devicePixelRatio || 1 : 1,
      2,
    );
    canvas.width = Math.round(resolvedSize * dpr);
    canvas.height = Math.round(resolvedSize * dpr);

    const ctx = canvas.getContext("2d");
    const palette = paletteForTheme(resolvedTheme);
    const renderer = ORB_RENDERERS.get(mode) ?? fallbackRenderer;

    const drawFrame = (t: number) => {
      if (!ctx) return;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.shadowBlur = 0;
      ctx.shadowColor = "transparent";
      ctx.clearRect(0, 0, resolvedSize, resolvedSize);
      renderer(ctx, resolvedSize, t, scaleRef.current, palette);
    };

    if (shouldPause) {
      drawFrame(STATIC_POSE_TIME);
      return;
    }

    let disposed = false;
    let rafId: number | null = null;
    let elapsed = STATIC_POSE_TIME;
    let lastTimestamp: number | null = null;

    drawFrame(elapsed);

    const tick = (now: number) => {
      if (disposed) return;
      if (lastTimestamp !== null) {
        const dt = Math.min(0.05, Math.max(0, (now - lastTimestamp) / 1000));
        elapsed += dt * speedRef.current;
      }
      lastTimestamp = now;
      drawFrame(elapsed);
      rafId = requestAnimationFrame(tick);
    };

    rafId = requestAnimationFrame(tick);

    return () => {
      disposed = true;
      if (rafId !== null) {
        cancelAnimationFrame(rafId);
        rafId = null;
      }
    };
  }, [mode, resolvedSize, resolvedTheme, shouldPause, scale]);

  const ariaLabel = caption ?? summary ?? mode;

  return (
    <div
      className={cn(
        "inline-flex select-none flex-col items-center justify-center gap-1.5",
        className,
      )}
    >
      <canvas
        ref={canvasRef}
        role="img"
        aria-label={ariaLabel}
        style={{ width: resolvedSize, height: resolvedSize }}
        className="block shrink-0"
      />
      {showCaption && caption ? (
        <span
          className={cn(
            "text-[11px] font-medium leading-none tracking-tight",
            resolvedTheme === "light" ? "text-zinc-600" : "text-neutral-400",
          )}
        >
          {caption}
        </span>
      ) : null}
    </div>
  );
}
