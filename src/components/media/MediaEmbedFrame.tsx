import * as React from "react";
import { AlertTriangle, ExternalLink, RotateCcw } from "lucide-react";

import type { MediaEmbedItem } from "@/lib/media-embed";
import {
  getYouTubeErrorInfo,
  loadYouTubeIframeApi,
  parseYouTubePostMessageError,
  type YouTubeErrorInfo,
  type YTPlayerInstance,
} from "@/lib/youtube-player";
import { cn } from "@/lib/utils";

export interface MediaEmbedFrameProps {
  item: MediaEmbedItem;
  /** Compact sizing for DockedMediaPlayer; drawer sizing for ArtifactPreviewDrawer. */
  variant?: "card" | "docked" | "drawer";
  /** Auto-play direct HTML5 audio/video (used in docked player). */
  autoPlayDirect?: boolean;
}

function isYouTubeItem(item: MediaEmbedItem): boolean {
  return item.platform === "youtube" || item.platform === "youtube_shorts";
}

export function MediaEmbedFrame({
  item,
  variant = "card",
  autoPlayDirect = false,
}: MediaEmbedFrameProps) {
  const [ytError, setYtError] = React.useState<YouTubeErrorInfo | null>(null);
  const [genericFailed, setGenericFailed] = React.useState(false);
  const [retryNonce, setRetryNonce] = React.useState(0);
  const [iframeLoadedNonce, setIframeLoadedNonce] = React.useState(0);
  const iframeRef = React.useRef<HTMLIFrameElement | null>(null);
  const playerRef = React.useRef<YTPlayerInstance | null>(null);

  const isYouTube = isYouTubeItem(item);

  // Reset error state whenever the target media item changes
  React.useEffect(() => {
    setYtError(null);
    setGenericFailed(false);
    setRetryNonce(0);
    setIframeLoadedNonce(0);
  }, [item.id, item.embedUrl]);

  // Official YouTube IFrame Player API integration + strictly validated postMessage fallback
  React.useEffect(() => {
    if (!isYouTube || ytError !== null) return;

    let cancelled = false;
    let attachedPlayer: YTPlayerInstance | null = null;

    const handleErrorCode = (code: number) => {
      if (cancelled || !Number.isInteger(code) || code <= 0) return;
      setYtError(getYouTubeErrorInfo(code));
    };

    const handleYtErrorEvent = (event: { data: number }) => {
      handleErrorCode(event.data);
    };

    const onMessage = (evt: MessageEvent) => {
      const expectedWindow = iframeRef.current?.contentWindow;
      const code = parseYouTubePostMessageError(evt, expectedWindow);
      if (code !== null) {
        handleErrorCode(code);
      }
    };

    window.addEventListener("message", onMessage);

    // Attach official YT.Player API to our existing iframe (which already has
    // referrerPolicy="strict-origin-when-cross-origin" and runtime origin= param).
    void loadYouTubeIframeApi().then((YT) => {
      if (cancelled || !YT) return;
      const iframeEl = iframeRef.current;
      if (!iframeEl || !iframeEl.isConnected) return;

      try {
        attachedPlayer = new YT.Player(iframeEl, {
          events: {
            onError: handleYtErrorEvent,
          },
        });
        playerRef.current = attachedPlayer;
      } catch {
        // Fallback postMessage listener remains active if YT.Player fails to bind
      }
    });

    return () => {
      cancelled = true;
      window.removeEventListener("message", onMessage);
      const player = attachedPlayer ?? playerRef.current;
      playerRef.current = null;
      if (player) {
        try {
          player.removeEventListener?.("onError", handleYtErrorEvent);
          // Only call destroy() if the iframe is already detached from the DOM,
          // preventing YouTube's destroy() from replacing React's live iframe node
          // during StrictMode/remount cleanup.
          if (!iframeRef.current?.isConnected) {
            player.destroy?.();
          }
        } catch {
          // ignore cleanup errors from third-party iframe script
        }
      }
    };
  }, [isYouTube, item.embedUrl, retryNonce, iframeLoadedNonce, ytError]);

  const handleRetry = () => {
    setYtError(null);
    setGenericFailed(false);
    setRetryNonce((n) => n + 1);
  };

  if (ytError) {
    return (
      <div
        role="alert"
        data-youtube-error-code={ytError.code}
        className="flex flex-col gap-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-3 text-xs text-[var(--text-secondary)]"
      >
        <div className="flex items-start gap-2">
          <AlertTriangle
            className="mt-0.5 size-4 shrink-0 text-[#facc15]"
            strokeWidth={1.5}
          />
          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="font-medium text-[var(--text-primary)]">
                {ytError.title}
              </span>
              <span className="rounded bg-[var(--surface-2)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-muted)]">
                Error {ytError.code}
              </span>
            </div>
            <p className="leading-relaxed text-[var(--text-secondary)]">
              {ytError.description}
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center justify-end gap-2">
          <button
            type="button"
            onClick={handleRetry}
            className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2.5 text-[11px] font-medium text-[var(--text-secondary)] transition-colors hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
          >
            <RotateCcw className="size-3" strokeWidth={1.5} />
            <span>Retry</span>
          </button>
          <a
            href={item.originalUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--accent-signal)]/40 bg-[var(--accent-muted)] px-2.5 text-[11px] font-medium text-[var(--accent-soft)] transition-colors hover:border-[var(--accent-signal)] hover:text-white"
          >
            <ExternalLink className="size-3" strokeWidth={1.5} />
            <span>Watch on {item.label}</span>
          </a>
        </div>
      </div>
    );
  }

  if (genericFailed) {
    return (
      <div
        role="alert"
        className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-3 text-xs text-[var(--text-secondary)]"
      >
        <span>Embedded player was blocked by browser or source policy.</span>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={handleRetry}
            className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
          >
            <RotateCcw className="size-3" strokeWidth={1.5} />
            <span>Retry</span>
          </button>
          <a
            href={item.originalUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="font-medium text-[var(--accent-soft)] underline"
          >
            Watch directly on {item.label}
          </a>
        </div>
      </div>
    );
  }

  if (item.platform === "video_file") {
    return (
      <video
        key={`${item.id}-${retryNonce}`}
        controls
        autoPlay={autoPlayDirect}
        playsInline
        preload="metadata"
        src={item.embedUrl}
        onError={() => setGenericFailed(true)}
        className="aspect-video w-full rounded-lg bg-black"
      />
    );
  }

  if (item.platform === "audio_file") {
    return (
      <audio
        key={`${item.id}-${retryNonce}`}
        controls
        autoPlay={autoPlayDirect}
        preload="metadata"
        src={item.embedUrl}
        onError={() => setGenericFailed(true)}
        className="w-full"
      />
    );
  }

  const isPortrait = item.aspect === "portrait";
  const isSpotifyCompact = item.aspect === "spotify_compact";
  const isSpotifyTall = item.aspect === "spotify_tall";

  const frameClass =
    variant === "docked"
      ? cn(
          "w-full rounded-lg border-0 bg-black",
          isSpotifyCompact
            ? "h-[152px] bg-transparent"
            : isPortrait
              ? "h-[360px]"
              : "aspect-video",
        )
      : variant === "drawer"
        ? cn(
            "w-full rounded-lg border-0 bg-black",
            isSpotifyCompact
              ? "h-[152px] bg-transparent"
              : isSpotifyTall
                ? "h-[352px] bg-transparent"
                : isPortrait
                  ? "mx-auto block h-[520px] max-w-[340px]"
                  : "aspect-video",
          )
        : isPortrait
          ? "h-[520px] w-full rounded-lg border-0 bg-black"
          : isSpotifyCompact
            ? "h-[152px] w-full rounded-lg border-0 bg-transparent"
            : isSpotifyTall
              ? "h-[352px] w-full rounded-lg border-0 bg-transparent"
              : "aspect-video w-full rounded-lg border-0 bg-black";

  const iframeElement = (
    <iframe
      key={`${item.id}-${retryNonce}`}
      ref={isYouTube ? iframeRef : undefined}
      src={item.embedUrl}
      title={item.title}
      loading={variant === "card" ? "lazy" : undefined}
      referrerPolicy="strict-origin-when-cross-origin"
      allow={
        isYouTube
          ? "accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share; fullscreen"
          : "autoplay; clipboard-write; encrypted-media; fullscreen; picture-in-picture"
      }
      allowFullScreen={!isSpotifyCompact && !isSpotifyTall}
      onLoad={
        isYouTube
          ? () => {
              // Ensure YT.Player attaches after lazy-loaded iframes actually finish loading
              if (!playerRef.current) {
                setIframeLoadedNonce((n) => n + 1);
              }
            }
          : undefined
      }
      onError={() => setGenericFailed(true)}
      className={frameClass}
    />
  );

  if (variant === "card" && isPortrait) {
    return <div className="mx-auto w-full max-w-[340px]">{iframeElement}</div>;
  }

  return iframeElement;
}
