import * as React from "react";
import {
  Check,
  ChevronLeft,
  ChevronRight,
  Copy,
  Crop,
  Download,
  ExternalLink,
  FlipHorizontal2,
  Maximize2,
  Minimize2,
  RotateCcw,
  RotateCw,
  Sparkles,
  X,
  ZoomIn,
  ZoomOut,
} from "lucide-react";

import { cn } from "@/lib/utils";

export interface LightboxMediaItem {
  id?: string;
  url: string;
  name: string;
  mimeType?: string;
  sizeBytes?: number;
}

export interface CroppedInspectPayload {
  name: string;
  mimeType: string;
  dataBase64: string;
  previewUrl: string;
  sizeBytes: number;
  width: number;
  height: number;
}

export interface AdvancedMediaLightboxProps {
  media: LightboxMediaItem;
  gallery?: LightboxMediaItem[];
  onSelectMedia?: (media: LightboxMediaItem) => void;
  onClose: () => void;
  onInspectCrop?: (crop: CroppedInspectPayload) => void;
}

interface CropRect {
  x: number;
  y: number;
  w: number;
  h: number;
}

function fmtSize(sizeBytes?: number): string | null {
  if (typeof sizeBytes !== "number" || Number.isNaN(sizeBytes) || sizeBytes <= 0) return null;
  if (sizeBytes >= 1024 * 1024) return `${(sizeBytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(sizeBytes / 1024))} KB`;
}

export function AdvancedMediaLightbox({
  media,
  gallery = [],
  onSelectMedia,
  onClose,
  onInspectCrop,
}: AdvancedMediaLightboxProps) {
  const isVideo = Boolean(media.mimeType?.startsWith("video/"));
  const isAudio = Boolean(media.mimeType?.startsWith("audio/"));
  const isImage = !isVideo && !isAudio;

  const [zoom, setZoom] = React.useState(1);
  const [pan, setPan] = React.useState({ x: 0, y: 0 });
  const [rotation, setRotation] = React.useState(0);
  const [flippedX, setFlippedX] = React.useState(false);
  const [fullscreen, setFullscreen] = React.useState(false);
  const [naturalSize, setNaturalSize] = React.useState<{ w: number; h: number } | null>(null);
  const [copied, setCopied] = React.useState(false);
  const [playbackRate, setPlaybackRate] = React.useState(1);

  // Region crop-to-inspect state
  const [cropMode, setCropMode] = React.useState(false);
  const [cropRect, setCropRect] = React.useState<CropRect | null>(null);
  const [cropBusy, setCropBusy] = React.useState(false);
  const [cropError, setCropError] = React.useState<string | null>(null);

  const stageRef = React.useRef<HTMLDivElement>(null);
  const imgRef = React.useRef<HTMLImageElement>(null);
  const videoRef = React.useRef<HTMLVideoElement>(null);
  const panDragRef = React.useRef<{ startX: number; startY: number; panX: number; panY: number } | null>(null);
  const cropDragRef = React.useRef<{ startX: number; startY: number } | null>(null);

  const items = React.useMemo(() => {
    if (gallery.length === 0) return [media];
    const hasCurrent = gallery.some((item) => item.url === media.url && item.name === media.name);
    return hasCurrent ? gallery : [media, ...gallery];
  }, [gallery, media]);

  const currentIdx = items.findIndex((item) => item.url === media.url && item.name === media.name);
  const prevItem = currentIdx > 0 ? items[currentIdx - 1] : null;
  const nextItem = currentIdx >= 0 && currentIdx < items.length - 1 ? items[currentIdx + 1] : null;

  // Reset view transforms whenever active media changes
  React.useEffect(() => {
    setZoom(1);
    setPan({ x: 0, y: 0 });
    setRotation(0);
    setFlippedX(false);
    setNaturalSize(null);
    setCropMode(false);
    setCropRect(null);
    setCropError(null);
    setPlaybackRate(1);
  }, [media.url, media.name]);

  React.useEffect(() => {
    if (videoRef.current) {
      videoRef.current.playbackRate = playbackRate;
    }
  }, [playbackRate]);

  const resetTransform = React.useCallback(() => {
    setZoom(1);
    setPan({ x: 0, y: 0 });
    setRotation(0);
    setFlippedX(false);
  }, []);

  const stepZoom = React.useCallback((delta: number) => {
    setZoom((prev) => {
      const next = Math.max(0.25, Math.min(5, Number((prev + delta).toFixed(2))));
      if (next <= 1) setPan({ x: 0, y: 0 });
      return next;
    });
  }, []);

  // Keyboard shortcuts
  React.useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const targetTag = (e.target as HTMLElement | null)?.tagName;
      if (targetTag === "INPUT" || targetTag === "TEXTAREA") return;
      if (e.key === "Escape") {
        e.preventDefault();
        if (cropMode) {
          setCropMode(false);
          setCropRect(null);
        } else {
          onClose();
        }
      } else if (e.key === "ArrowLeft" && prevItem && onSelectMedia) {
        e.preventDefault();
        onSelectMedia(prevItem);
      } else if (e.key === "ArrowRight" && nextItem && onSelectMedia) {
        e.preventDefault();
        onSelectMedia(nextItem);
      } else if (isImage && (e.key === "+" || e.key === "=")) {
        e.preventDefault();
        stepZoom(0.25);
      } else if (isImage && (e.key === "-" || e.key === "_")) {
        e.preventDefault();
        stepZoom(-0.25);
      } else if (isImage && e.key === "0") {
        e.preventDefault();
        resetTransform();
      } else if (isImage && (e.key === "r" || e.key === "R")) {
        e.preventDefault();
        setRotation((r) => (r + 90) % 360);
      } else if (e.key === "f" || e.key === "F") {
        e.preventDefault();
        setFullscreen((f) => !f);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [cropMode, isImage, nextItem, onClose, onSelectMedia, prevItem, resetTransform, stepZoom]);

  const handleWheel = (e: React.WheelEvent<HTMLDivElement>) => {
    if (!isImage || cropMode) return;
    e.preventDefault();
    const direction = e.deltaY < 0 ? 0.2 : -0.2;
    stepZoom(direction);
  };

  const handleStagePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!isImage) return;
    if (cropMode) {
      const img = imgRef.current;
      if (!img) return;
      const rect = img.getBoundingClientRect();
      const x = Math.max(0, Math.min(rect.width, e.clientX - rect.left));
      const y = Math.max(0, Math.min(rect.height, e.clientY - rect.top));
      cropDragRef.current = { startX: x, startY: y };
      setCropRect({ x, y, w: 0, h: 0 });
      setCropError(null);
      e.currentTarget.setPointerCapture(e.pointerId);
      return;
    }
    if (zoom <= 1) return;
    panDragRef.current = {
      startX: e.clientX,
      startY: e.clientY,
      panX: pan.x,
      panY: pan.y,
    };
    e.currentTarget.setPointerCapture(e.pointerId);
  };

  const handleStagePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (cropMode && cropDragRef.current && imgRef.current) {
      const rect = imgRef.current.getBoundingClientRect();
      const curX = Math.max(0, Math.min(rect.width, e.clientX - rect.left));
      const curY = Math.max(0, Math.min(rect.height, e.clientY - rect.top));
      const { startX, startY } = cropDragRef.current;
      setCropRect({
        x: Math.min(startX, curX),
        y: Math.min(startY, curY),
        w: Math.abs(curX - startX),
        h: Math.abs(curY - startY),
      });
      return;
    }
    if (panDragRef.current) {
      const dx = e.clientX - panDragRef.current.startX;
      const dy = e.clientY - panDragRef.current.startY;
      setPan({ x: panDragRef.current.panX + dx, y: panDragRef.current.panY + dy });
    }
  };

  const handleStagePointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId);
    }
    panDragRef.current = null;
    cropDragRef.current = null;
  };

  const handleCopyImage = async () => {
    try {
      if (isImage && "ClipboardItem" in window && navigator.clipboard?.write) {
        const res = await fetch(media.url);
        const blob = await res.blob();
        const mime = blob.type || "image/png";
        await navigator.clipboard.write([new ClipboardItem({ [mime]: blob })]);
      } else if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(media.url);
      }
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      try {
        await navigator.clipboard.writeText(media.url);
        setCopied(true);
        window.setTimeout(() => setCopied(false), 1600);
      } catch {
        // ignore clipboard restrictions
      }
    }
  };

  const handleSendCropToFriday = async () => {
    if (!onInspectCrop || !imgRef.current || !cropRect || cropRect.w < 12 || cropRect.h < 12) {
      setCropError("Drag a region on the image first.");
      return;
    }
    const img = imgRef.current;
    const displayRect = img.getBoundingClientRect();
    if (!img.naturalWidth || !img.naturalHeight || displayRect.width <= 0 || displayRect.height <= 0) {
      setCropError("Image dimensions are not ready yet.");
      return;
    }
    setCropBusy(true);
    setCropError(null);
    try {
      const scaleX = img.naturalWidth / displayRect.width;
      const scaleY = img.naturalHeight / displayRect.height;
      const sx = Math.max(0, Math.round(cropRect.x * scaleX));
      const sy = Math.max(0, Math.round(cropRect.y * scaleY));
      const sw = Math.max(1, Math.min(img.naturalWidth - sx, Math.round(cropRect.w * scaleX)));
      const sh = Math.max(1, Math.min(img.naturalHeight - sy, Math.round(cropRect.h * scaleY)));

      // Upscale small icon/HUD crops cleanly so vision models see sharp detail
      const upscale = Math.min(2.5, Math.max(1, 520 / Math.max(sw, sh)));
      const outW = Math.max(1, Math.round(sw * upscale));
      const outH = Math.max(1, Math.round(sh * upscale));

      const canvas = document.createElement("canvas");
      canvas.width = outW;
      canvas.height = outH;
      const ctx = canvas.getContext("2d");
      if (!ctx) throw new Error("Canvas unavailable.");
      ctx.imageSmoothingEnabled = true;
      ctx.imageSmoothingQuality = "high";
      ctx.drawImage(img, sx, sy, sw, sh, 0, 0, outW, outH);

      const dataUrl = canvas.toDataURL("image/png");
      const base64 = dataUrl.includes(",") ? dataUrl.split(",", 1 + 1)[1] : dataUrl;
      const stem = media.name.replace(/\.[^.]+$/, "");
      onInspectCrop({
        name: `${stem}-crop.png`,
        mimeType: "image/png",
        dataBase64: base64,
        previewUrl: dataUrl,
        sizeBytes: Math.round((base64.length * 3) / 4),
        width: outW,
        height: outH,
      });
      onClose();
    } catch (err) {
      setCropError(err instanceof Error ? err.message : "Could not crop image.");
    } finally {
      setCropBusy(false);
    }
  };

  const sizeLabel = fmtSize(media.sizeBytes);

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={`Preview ${media.name}`}
      onClick={onClose}
      className={cn(
        "fixed inset-0 z-50 flex items-center justify-center bg-black/88 backdrop-blur-md",
        fullscreen ? "p-0" : "p-2 sm:p-5",
      )}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className={cn(
          "relative flex flex-col overflow-hidden border border-white/15 bg-[#0b0b0f] shadow-2xl transition-all",
          fullscreen
            ? "h-full w-full rounded-none"
            : "h-[92vh] w-[95vw] max-w-[1380px] rounded-2xl",
        )}
      >
        {/* Top Toolbar */}
        <header className="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 bg-[#0e0e13] px-3 py-2 text-xs sm:px-4">
          <div className="flex min-w-0 items-center gap-2">
            <span className="truncate font-mono text-[12px] font-medium text-[var(--text-primary)]" title={media.name}>
              {media.name}
            </span>
            {naturalSize && (
              <span className="hidden rounded border border-white/10 bg-white/5 px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-secondary)] sm:inline">
                {naturalSize.w}×{naturalSize.h}
              </span>
            )}
            {sizeLabel && (
              <span className="font-mono text-[10px] text-[var(--text-muted)]">
                {sizeLabel}
              </span>
            )}
            {items.length > 1 && (
              <span className="font-mono text-[10px] text-[var(--text-muted)]">
                · {currentIdx + 1}/{items.length}
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {isImage && (
              <>
                <div className="inline-flex items-center rounded-md border border-white/12 bg-white/[0.03]">
                  <button
                    type="button"
                    onClick={() => stepZoom(-0.25)}
                    aria-label="Zoom out"
                    title="Zoom out (-)"
                    className="inline-flex size-7 items-center justify-center text-[var(--text-secondary)] hover:text-white"
                  >
                    <ZoomOut className="size-3.5" />
                  </button>
                  <button
                    type="button"
                    onClick={resetTransform}
                    aria-label="Reset zoom"
                    title="Fit to screen (0)"
                    className="min-w-[46px] px-1 font-mono text-[11px] text-[var(--text-primary)] hover:text-white"
                  >
                    {Math.round(zoom * 100)}%
                  </button>
                  <button
                    type="button"
                    onClick={() => stepZoom(0.25)}
                    aria-label="Zoom in"
                    title="Zoom in (+)"
                    className="inline-flex size-7 items-center justify-center text-[var(--text-secondary)] hover:text-white"
                  >
                    <ZoomIn className="size-3.5" />
                  </button>
                </div>

                <button
                  type="button"
                  onClick={() => setRotation((r) => (r + 90) % 360)}
                  aria-label="Rotate image"
                  title="Rotate 90° (R)"
                  className="inline-flex size-7 items-center justify-center rounded-md border border-white/12 bg-white/[0.03] text-[var(--text-secondary)] hover:text-white"
                >
                  <RotateCw className="size-3.5" />
                </button>
                <button
                  type="button"
                  onClick={() => setFlippedX((f) => !f)}
                  aria-label="Flip horizontal"
                  title="Flip horizontal"
                  className={cn(
                    "inline-flex size-7 items-center justify-center rounded-md border bg-white/[0.03] hover:text-white",
                    flippedX
                      ? "border-[var(--accent-signal)] text-[var(--accent-soft)]"
                      : "border-white/12 text-[var(--text-secondary)]",
                  )}
                >
                  <FlipHorizontal2 className="size-3.5" />
                </button>

                {onInspectCrop && (
                  <button
                    type="button"
                    onClick={() => {
                      setCropMode((prev) => {
                        const next = !prev;
                        if (next) {
                          setZoom(1);
                          setPan({ x: 0, y: 0 });
                          setRotation(0);
                          setFlippedX(false);
                        } else {
                          setCropRect(null);
                        }
                        return next;
                      });
                    }}
                    aria-pressed={cropMode}
                    aria-label="Crop region for Friday"
                    title="Select a region to zoom-inspect with Friday"
                    className={cn(
                      "inline-flex h-7 items-center gap-1 rounded-md border px-2 text-[11px] font-medium transition-colors",
                      cropMode
                        ? "border-[var(--accent-signal)] bg-[var(--accent-muted)] text-[var(--text-primary)]"
                        : "border-white/12 bg-white/[0.03] text-[var(--text-secondary)] hover:text-white",
                    )}
                  >
                    <Crop className="size-3.5" />
                    <span className="hidden sm:inline">Crop & Inspect</span>
                  </button>
                )}
              </>
            )}

            {isVideo && (
              <div className="inline-flex items-center rounded-md border border-white/12 bg-white/[0.03] px-1">
                {[0.5, 1, 1.5, 2].map((rate) => (
                  <button
                    key={rate}
                    type="button"
                    onClick={() => setPlaybackRate(rate)}
                    className={cn(
                      "rounded px-1.5 py-0.5 font-mono text-[10px]",
                      playbackRate === rate
                        ? "bg-[var(--accent-muted)] text-[var(--text-primary)]"
                        : "text-[var(--text-secondary)] hover:text-white",
                    )}
                  >
                    {rate}x
                  </button>
                ))}
              </div>
            )}

            <button
              type="button"
              onClick={() => void handleCopyImage()}
              aria-label="Copy media"
              title="Copy to clipboard"
              className="inline-flex h-7 items-center gap-1 rounded-md border border-white/12 bg-white/[0.03] px-2 text-[11px] text-[var(--text-secondary)] hover:text-white"
            >
              {copied ? <Check className="size-3.5 text-emerald-400" /> : <Copy className="size-3.5" />}
              <span className="hidden md:inline">{copied ? "Copied" : "Copy"}</span>
            </button>

            <a
              href={media.url}
              download={media.name}
              className="inline-flex h-7 items-center gap-1 rounded-md border border-white/12 bg-white/[0.03] px-2 text-[11px] font-medium text-[var(--text-primary)] hover:bg-white/10"
            >
              <Download className="size-3.5" />
              <span className="hidden md:inline">Download</span>
            </a>

            <a
              href={media.url}
              target="_blank"
              rel="noopener noreferrer"
              aria-label="Open in new tab"
              title="Open in new tab"
              className="inline-flex size-7 items-center justify-center rounded-md border border-white/12 bg-white/[0.03] text-[var(--text-secondary)] hover:text-white"
            >
              <ExternalLink className="size-3.5" />
            </a>

            <button
              type="button"
              onClick={() => setFullscreen((f) => !f)}
              aria-label={fullscreen ? "Exit fullscreen" : "Fullscreen"}
              title="Toggle fullscreen (F)"
              className="inline-flex size-7 items-center justify-center rounded-md border border-white/12 bg-white/[0.03] text-[var(--text-secondary)] hover:text-white"
            >
              {fullscreen ? <Minimize2 className="size-3.5" /> : <Maximize2 className="size-3.5" />}
            </button>

            <button
              type="button"
              onClick={onClose}
              aria-label="Close media preview"
              className="inline-flex size-7 items-center justify-center rounded-md border border-white/15 bg-white/5 text-[var(--text-secondary)] hover:text-white"
            >
              <X className="size-3.5" />
            </button>
          </div>
        </header>

        {/* Crop Instruction Bar */}
        {cropMode && (
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--accent-signal)]/30 bg-[var(--accent-muted)]/60 px-4 py-2 text-xs">
            <span className="text-[var(--text-primary)]">
              Drag a box over any icon, item, or detail to send a zoomed high-res crop directly to Friday.
              {cropError && <span className="ml-2 text-[#fca5a5]">{cropError}</span>}
            </span>
            <div className="flex items-center gap-2">
              {cropRect && cropRect.w >= 12 && cropRect.h >= 12 && (
                <button
                  type="button"
                  onClick={() => void handleSendCropToFriday()}
                  disabled={cropBusy}
                  className="inline-flex h-7 items-center gap-1.5 rounded-md border border-[var(--accent-signal)] bg-[var(--accent-signal)] px-2.5 text-[11px] font-semibold text-black hover:opacity-90 disabled:opacity-50"
                >
                  <Sparkles className="size-3.5" />
                  <span>{cropBusy ? "Cropping…" : "Inspect Crop with Friday"}</span>
                </button>
              )}
              <button
                type="button"
                onClick={() => {
                  setCropMode(false);
                  setCropRect(null);
                  setCropError(null);
                }}
                className="rounded-md border border-white/15 bg-white/5 px-2 py-1 text-[11px] text-[var(--text-secondary)] hover:text-white"
              >
                Cancel
              </button>
            </div>
          </div>
        )}

        {/* Main Interactive Media Stage */}
        <div
          ref={stageRef}
          onWheel={handleWheel}
          onPointerDown={handleStagePointerDown}
          onPointerMove={handleStagePointerMove}
          onPointerUp={handleStagePointerUp}
          onDoubleClick={() => {
            if (!isImage || cropMode) return;
            if (zoom > 1.05) {
              resetTransform();
            } else {
              setZoom(2);
            }
          }}
          className={cn(
            "relative flex min-h-0 flex-1 select-none items-center justify-center overflow-hidden bg-[#07070a] p-4",
            cropMode
              ? "cursor-crosshair"
              : isImage && zoom > 1
                ? "cursor-grab active:cursor-grabbing"
                : "cursor-default",
          )}
        >
          {/* Prev / Next Gallery Arrows */}
          {prevItem && onSelectMedia && (
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onSelectMedia(prevItem);
              }}
              aria-label="Previous media"
              className="absolute left-3 top-1/2 z-20 inline-flex size-10 -translate-y-1/2 items-center justify-center rounded-full border border-white/15 bg-black/70 text-white/85 backdrop-blur-sm transition hover:border-white/35 hover:bg-black"
            >
              <ChevronLeft className="size-5" />
            </button>
          )}
          {nextItem && onSelectMedia && (
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onSelectMedia(nextItem);
              }}
              aria-label="Next media"
              className="absolute right-3 top-1/2 z-20 inline-flex size-10 -translate-y-1/2 items-center justify-center rounded-full border border-white/15 bg-black/70 text-white/85 backdrop-blur-sm transition hover:border-white/35 hover:bg-black"
            >
              <ChevronRight className="size-5" />
            </button>
          )}

          {isVideo ? (
            <video
              ref={videoRef}
              src={media.url}
              controls
              autoPlay
              playsInline
              className="max-h-full max-w-full rounded-lg bg-black shadow-2xl"
            />
          ) : isAudio ? (
            <div className="flex w-full max-w-md flex-col items-center gap-4 rounded-2xl border border-white/10 bg-[#111116] p-6">
              <span className="truncate font-mono text-sm text-[var(--text-primary)]">{media.name}</span>
              <audio src={media.url} controls autoPlay className="w-full" />
            </div>
          ) : (
            <div className="relative inline-flex max-h-full max-w-full items-center justify-center">
              <img
                ref={imgRef}
                src={media.url}
                alt={media.name}
                draggable={false}
                onLoad={(e) => {
                  const target = e.currentTarget;
                  if (target.naturalWidth && target.naturalHeight) {
                    setNaturalSize({ w: target.naturalWidth, h: target.naturalHeight });
                  }
                }}
                style={{
                  transform: cropMode
                    ? undefined
                    : `translate3d(${pan.x}px, ${pan.y}px, 0) scale(${zoom}) rotate(${rotation}deg) scaleX(${flippedX ? -1 : 1})`,
                  transition: panDragRef.current ? "none" : "transform 140ms ease-out",
                }}
                className="max-h-[76vh] max-w-[88vw] rounded-lg object-contain shadow-2xl"
              />
              {cropMode && cropRect && cropRect.w > 2 && cropRect.h > 2 && (
                <div
                  aria-label="Selected crop region"
                  style={{
                    left: `${cropRect.x}px`,
                    top: `${cropRect.y}px`,
                    width: `${cropRect.w}px`,
                    height: `${cropRect.h}px`,
                  }}
                  className="pointer-events-none absolute border-2 border-[var(--accent-signal)] bg-[var(--accent-signal)]/15 shadow-[0_0_0_9999px_rgba(0,0,0,0.45)]"
                />
              )}
            </div>
          )}

          {/* Subtle Reset Pill when transformed */}
          {isImage && !cropMode && (zoom !== 1 || rotation !== 0 || flippedX) && (
            <button
              type="button"
              onClick={resetTransform}
              className="absolute bottom-3 right-3 z-20 inline-flex items-center gap-1.5 rounded-full border border-white/15 bg-black/75 px-3 py-1 font-mono text-[11px] text-white/85 backdrop-blur-sm hover:border-white/35"
            >
              <RotateCcw className="size-3" />
              <span>Reset view</span>
            </button>
          )}
        </div>

        {/* Bottom Thumbnail Filmstrip (when conversation has multiple media items) */}
        {items.length > 1 && onSelectMedia && (
          <footer className="flex items-center gap-2 overflow-x-auto border-t border-white/10 bg-[#0e0e13] px-3 py-2">
            {items.map((item, idx) => {
              const active = idx === currentIdx;
              const thumbVideo = Boolean(item.mimeType?.startsWith("video/"));
              return (
                <button
                  key={`${item.url}-${idx}`}
                  type="button"
                  onClick={() => onSelectMedia(item)}
                  title={item.name}
                  className={cn(
                    "relative h-12 w-16 shrink-0 overflow-hidden rounded-md border bg-[#07070a] transition",
                    active
                      ? "border-[var(--accent-signal)] ring-1 ring-[var(--accent-signal)]"
                      : "border-white/10 opacity-65 hover:opacity-100",
                  )}
                >
                  {thumbVideo ? (
                    <span className="flex h-full w-full items-center justify-center font-mono text-[10px] text-sky-300">
                      VIDEO
                    </span>
                  ) : (
                    <img src={item.url} alt={item.name} className="h-full w-full object-cover" />
                  )}
                </button>
              );
            })}
          </footer>
        )}
      </div>
    </div>
  );
}
