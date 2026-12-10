import * as React from "react";

import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import { cn } from "@/lib/utils";

/**
 * Exact default recipe parameters from the "minato obito" ASCII/dither preset.
 */
export interface AsciiDitherConfig {
  cellSize: number;
  renderMode: "dither" | "characters";
  charSet: string;
  contrast: number;
  brightness: number;
  saturation: number;
  edgeEmphasis: number;
  coverage: number;
  invert: boolean;
  tint: string;
  tintOpacity: number;
  bgOpacity: number;
  animated: boolean;
  animStyle: "ripple" | "wave" | "pulse";
  animSpeed: number;
  animIntensity: number;
}

export const MINATO_OBITO_RECIPE: AsciiDitherConfig = {
  cellSize: 6,
  renderMode: "dither",
  charSet: "01",
  contrast: 115,
  brightness: -3,
  saturation: 0,
  edgeEmphasis: 40,
  coverage: 100,
  invert: false,
  tint: "#4f4f4f",
  tintOpacity: 26,
  bgOpacity: 80,
  animated: true,
  animStyle: "ripple",
  animSpeed: 108,
  animIntensity: 3,
};

// Standard 8x8 Bayer ordered dithering matrix normalized to [0, 1)
const BAYER_8X8 = [
  0, 32, 8, 40, 2, 34, 10, 42,
  48, 16, 56, 24, 50, 18, 58, 26,
  12, 44, 4, 36, 14, 46, 6, 38,
  60, 28, 52, 20, 62, 30, 54, 22,
  3, 35, 11, 43, 1, 33, 9, 41,
  51, 19, 59, 27, 49, 17, 57, 25,
  15, 47, 7, 39, 13, 45, 5, 37,
  63, 31, 55, 23, 61, 29, 53, 21,
].map((v) => (v + 0.5) / 64);

const IS_JSDOM =
  typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent);

export const DEFAULT_BACKDROP_IMAGE = "/backdrops/minato-obito.webp";
export const CUSTOM_BACKDROP_STORAGE_KEY = "aoi.backdropImage.v1";
export const BACKDROP_INTENSITY_STORAGE_KEY = "aoi.backdropIntensity.v1";
const BACKDROP_EVENT = "aoi:backdrop-change";

export function getCustomBackdropImage(): string | null {
  try {
    return window.localStorage.getItem(CUSTOM_BACKDROP_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setCustomBackdropImage(url: string | null): void {
  try {
    if (url) {
      window.localStorage.setItem(CUSTOM_BACKDROP_STORAGE_KEY, url);
    } else {
      window.localStorage.removeItem(CUSTOM_BACKDROP_STORAGE_KEY);
    }
    window.dispatchEvent(new Event(BACKDROP_EVENT));
  } catch {
    // ignore storage quota errors
  }
}

export function getBackdropIntensity(): number {
  try {
    const raw = window.localStorage.getItem(BACKDROP_INTENSITY_STORAGE_KEY);
    if (raw === null) return 1;
    const parsed = Number(raw);
    return Number.isFinite(parsed) ? Math.max(0, Math.min(1.4, parsed)) : 1;
  } catch {
    return 1;
  }
}

export function setBackdropIntensity(val: number): void {
  try {
    const clamped = Math.max(0, Math.min(1.4, val));
    window.localStorage.setItem(BACKDROP_INTENSITY_STORAGE_KEY, String(clamped));
    window.dispatchEvent(new Event(BACKDROP_EVENT));
  } catch {
    // ignore storage errors
  }
}

export interface AsciiDitherBackdropProps {
  /** Optional subject image URL; falls back to sculptural chiaroscuro light field. */
  imageUrl?: string;
  /** Subtle overall visual weight so foreground text stays WCAG AA crisp. */
  opacity?: number;
  /** Optional recipe overrides. */
  config?: Partial<AsciiDitherConfig>;
  className?: string;
}

/**
 * Generates a sculptural high-contrast chiaroscuro luminance field on an offscreen
 * grid (with edge-emphasized contours) when no source photo is supplied, or samples
 * a provided subject image.
 */
function buildLuminanceField(
  cols: number,
  rows: number,
  cfg: AsciiDitherConfig,
  sourceImage: HTMLImageElement | null,
): Float32Array {
  const base = new Float32Array(cols * rows);
  const contrastFactor = cfg.contrast / 100;
  const brightOffset = cfg.brightness / 100;

  if (sourceImage && sourceImage.naturalWidth > 0 && sourceImage.naturalHeight > 0) {
    const sample = document.createElement("canvas");
    sample.width = cols;
    sample.height = rows;
    const sctx = sample.getContext("2d", { willReadFrequently: true });
    if (sctx) {
      sctx.fillStyle = "#000000";
      sctx.fillRect(0, 0, cols, rows);
      const iw = sourceImage.naturalWidth;
      const ih = sourceImage.naturalHeight;
      // Fit the full subject cleanly inside the viewport (pure black fills outer edges seamlessly)
      const scale = Math.min(cols / iw, rows / ih) * 1.04;
      const dw = iw * scale;
      const dh = ih * scale;
      sctx.drawImage(sourceImage, (cols - dw) / 2, (rows - dh) / 2, dw, dh);
      try {
        const data = sctx.getImageData(0, 0, cols, rows).data;
        for (let i = 0; i < cols * rows; i += 1) {
          const p = i * 4;
          let lum = (0.2126 * data[p] + 0.7152 * data[p + 1] + 0.0722 * data[p + 2]) / 255;
          lum = (lum - 0.5) * contrastFactor + 0.5 + brightOffset;
          // Suppress deep black background noise so pure negative space stays clean
          base[i] = lum < 0.06 ? 0 : Math.max(0, Math.min(1, cfg.invert ? 1 - lum : lum));
        }
      } catch {
        sourceImage = null;
      }
    }
  }

  if (!sourceImage) {
    // Dramatic chiaroscuro subject silhouette: sweeping rim-lit crescent & twin focal arcs
    for (let y = 0; y < rows; y += 1) {
      const ny = y / Math.max(1, rows - 1);
      for (let x = 0; x < cols; x += 1) {
        const nx = x / Math.max(1, cols - 1);
        const dx1 = (nx - 0.72) * 1.15;
        const dy1 = (ny - 0.36) * 1.05;
        const r1 = Math.hypot(dx1, dy1);
        const crescent = Math.exp(-Math.pow((r1 - 0.28) * 6.5, 2)) * 0.72;
        const coreGlow = Math.exp(-r1 * r1 * 5.2) * 0.42;

        const dx2 = (nx - 0.24) * 1.1;
        const dy2 = (ny - 0.68) * 1.1;
        const r2 = Math.hypot(dx2, dy2);
        const counterArc = Math.exp(-Math.pow((r2 - 0.34) * 5.2, 2)) * 0.44;

        const diagonalSweep =
          Math.exp(-Math.pow((nx * 0.65 + ny * 0.85 - 0.74) * 4.5, 2)) * 0.22;

        let lum = 0.06 + crescent + coreGlow + counterArc + diagonalSweep;
        lum = (lum - 0.5) * contrastFactor + 0.5 + brightOffset;
        base[y * cols + x] = Math.max(0, Math.min(1, cfg.invert ? 1 - lum : lum));
      }
    }
  }

  // Apply edgeEmphasis (Sobel-like local gradient boost)
  const edgeWeight = Math.max(0, Math.min(1, cfg.edgeEmphasis / 100));
  if (edgeWeight <= 0.01) return base;

  const out = new Float32Array(cols * rows);
  for (let y = 0; y < rows; y += 1) {
    const yPrev = Math.max(0, y - 1);
    const yNext = Math.min(rows - 1, y + 1);
    for (let x = 0; x < cols; x += 1) {
      const xPrev = Math.max(0, x - 1);
      const xNext = Math.min(cols - 1, x + 1);
      const gx = base[y * cols + xNext] - base[y * cols + xPrev];
      const gy = base[yNext * cols + x] - base[yPrev * cols + x];
      const grad = Math.min(1, Math.hypot(gx, gy) * 2.2);
      const idx = y * cols + x;
      out[idx] = Math.max(0, Math.min(1, base[idx] + grad * edgeWeight * 0.55));
    }
  }
  return out;
}

export const AsciiDitherBackdrop = React.memo(function AsciiDitherBackdrop({
  imageUrl,
  opacity = 0.45,
  config,
  className,
}: AsciiDitherBackdropProps) {
  const reducedMotion = usePrefersReducedMotion();
  const canvasRef = React.useRef<HTMLCanvasElement | null>(null);
  const [customUrl, setCustomUrl] = React.useState<string | null>(() =>
    typeof window !== "undefined" ? getCustomBackdropImage() : null,
  );
  const [intensity, setIntensity] = React.useState<number>(() =>
    typeof window !== "undefined" ? getBackdropIntensity() : 1,
  );

  React.useEffect(() => {
    const sync = () => {
      setCustomUrl(getCustomBackdropImage());
      setIntensity(getBackdropIntensity());
    };
    window.addEventListener(BACKDROP_EVENT, sync);
    window.addEventListener("storage", sync);
    return () => {
      window.removeEventListener(BACKDROP_EVENT, sync);
      window.removeEventListener("storage", sync);
    };
  }, []);

  const effectiveOpacity = Math.max(0, Math.min(0.95, opacity * intensity));

  const effectiveImageUrl = imageUrl || customUrl || DEFAULT_BACKDROP_IMAGE;
  const cfg = React.useMemo(
    () => ({ ...MINATO_OBITO_RECIPE, ...config }),
    [config],
  );

  React.useEffect(() => {
    if (IS_JSDOM) return;
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    let disposed = false;
    let onscreen = true;
    let rafId: number | null = null;
    let lastDrawMs = 0;
    let cols = 0;
    let rows = 0;
    let width = 0;
    let height = 0;
    let field: Float32Array = new Float32Array(0);
    let loadedImg: HTMLImageElement | null = null;

    const rebuildGrid = () => {
      const rect = canvas.getBoundingClientRect();
      width = Math.max(1, Math.floor(rect.width));
      height = Math.max(1, Math.floor(rect.height));
      if (canvas.width !== width || canvas.height !== height) {
        canvas.width = width;
        canvas.height = height;
      }
      const cell = Math.max(4, cfg.cellSize);
      cols = Math.max(1, Math.ceil(width / cell));
      rows = Math.max(1, Math.ceil(height / cell));
      field = buildLuminanceField(cols, rows, cfg, loadedImg);
    };

    const drawFrame = (nowMs: number) => {
      rafId = null;
      if (disposed || document.hidden || !onscreen) return;

      // Throttle to ~24fps (42ms) for whisper-quiet idle CPU
      if (nowMs - lastDrawMs < 42 && lastDrawMs > 0) {
        if (cfg.animated && !reducedMotion) {
          rafId = window.requestAnimationFrame(drawFrame);
        }
        return;
      }
      lastDrawMs = nowMs;

      if (cols === 0 || rows === 0) rebuildGrid();
      const cell = Math.max(4, cfg.cellSize);
      const tSec = nowMs * 0.001 * (cfg.animSpeed / 100);
      const rippleAmp = (cfg.animIntensity / 100) * 1.85;
      // Anchor ripple on the central Rasengan energy vortex
      const cx = cols * 0.49;
      const cy = rows * 0.5;
      const coverageRatio = Math.max(0, Math.min(1, cfg.coverage / 100));

      ctx.clearRect(0, 0, width, height);

      // Solid dark base controlled by bgOpacity
      ctx.fillStyle = `rgba(9, 9, 11, ${(cfg.bgOpacity / 100).toFixed(2)})`;
      ctx.fillRect(0, 0, width, height);

      // 3-bucket batched Bayer ordered dither cells (crisp monochrome silver-white + AOI ice-blue highlights)
      const buckets: Array<{ fill: string; rects: number[] }> = [
        { fill: "rgba(148, 163, 184, 0.42)", rects: [] },
        { fill: "rgba(226, 232, 240, 0.78)", rects: [] },
        { fill: "rgba(147, 197, 253, 0.96)", rects: [] },
      ];

      const dotSize = Math.max(2, cell - 1.5);
      for (let y = 0; y < rows; y += 1) {
        const bRow = (y & 7) << 3;
        const py = y * cell + 0.75;
        for (let x = 0; x < cols; x += 1) {
          const idx = y * cols + x;
          let lum = field[idx];
          if (lum <= 0.01) continue;

          if (cfg.animated && !reducedMotion) {
            const dist = Math.hypot(x - cx, y - cy);
            const ripple = Math.sin(dist * 0.24 - tSec * 2.15) * rippleAmp;
            lum = Math.max(0, Math.min(1, lum + ripple));
          }

          const threshold = BAYER_8X8[bRow | (x & 7)];
          if (lum <= threshold * (2 - coverageRatio)) continue;

          const tier = lum > 0.74 ? 2 : lum > 0.40 ? 1 : 0;
          buckets[tier].rects.push(x * cell + 0.75, py);
        }
      }

      for (let b = 0; b < buckets.length; b += 1) {
        const { fill, rects } = buckets[b];
        if (rects.length === 0) continue;
        ctx.fillStyle = fill;
        for (let i = 0; i < rects.length; i += 2) {
          ctx.fillRect(rects[i], rects[i + 1], dotSize, dotSize);
        }
      }

      // Recipe tint (#4f4f4f at 26% overlay)
      if (cfg.tintOpacity > 0) {
        ctx.save();
        ctx.globalCompositeOperation = "overlay";
        ctx.globalAlpha = cfg.tintOpacity / 100;
        ctx.fillStyle = cfg.tint;
        ctx.fillRect(0, 0, width, height);
        ctx.restore();
      }

      if (cfg.animated && !reducedMotion) {
        rafId = window.requestAnimationFrame(drawFrame);
      }
    };

    const schedule = () => {
      if (disposed || document.hidden || !onscreen || rafId !== null) return;
      rafId = window.requestAnimationFrame(drawFrame);
    };

    rebuildGrid();
    schedule();

    if (effectiveImageUrl) {
      const img = new Image();
      img.crossOrigin = "anonymous";
      img.onload = () => {
        if (disposed) return;
        loadedImg = img;
        rebuildGrid();
        lastDrawMs = 0;
        schedule();
      };
      img.src = effectiveImageUrl;
    }

    const ro = typeof ResizeObserver !== "undefined"
      ? new ResizeObserver(() => {
          rebuildGrid();
          lastDrawMs = 0;
          schedule();
        })
      : null;
    ro?.observe(canvas);

    const io = typeof IntersectionObserver !== "undefined"
      ? new IntersectionObserver(([entry]) => {
          onscreen = Boolean(entry?.isIntersecting);
          if (onscreen) schedule();
        })
      : null;
    io?.observe(canvas);

    const onVis = () => {
      if (!document.hidden) schedule();
    };
    document.addEventListener("visibilitychange", onVis);

    return () => {
      disposed = true;
      ro?.disconnect();
      io?.disconnect();
      document.removeEventListener("visibilitychange", onVis);
      if (rafId !== null) window.cancelAnimationFrame(rafId);
    };
  }, [cfg, effectiveImageUrl, reducedMotion]);

  return (
    <div
      aria-hidden="true"
      style={{ opacity: effectiveOpacity }}
      className={cn(
        "ascii-dither-backdrop pointer-events-none absolute inset-0 overflow-hidden",
        className,
      )}
    >
      <canvas ref={canvasRef} className="block h-full w-full" />
      <div
        className="absolute inset-0"
        style={{
          background:
            "radial-gradient(ellipse at 50% 50%, transparent 52%, rgba(9, 9, 11, 0.72) 100%)",
        }}
      />
    </div>
  );
});
