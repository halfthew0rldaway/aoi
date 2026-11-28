import {
  ChevronDown,
  ChevronUp,
  ExternalLink,
  ListMusic,
  Play,
  SkipBack,
  SkipForward,
  X,
} from "lucide-react";

import { useMediaPlayer } from "@/contexts/MediaPlayerContext";
import { cn } from "@/lib/utils";

export function DockedMediaPlayer() {
  const player = useMediaPlayer();
  if (!player || player.queue.length === 0) {
    return null;
  }

  const {
    queue,
    activeId,
    minimized,
    selectMedia,
    removeMedia,
    clearQueue,
    toggleMinimized,
  } = player;

  const activeIdx = Math.max(
    0,
    queue.findIndex((item) => item.id === activeId),
  );
  const current = queue[activeIdx] ?? queue[0];
  if (!current) return null;

  const prevItem = queue[(activeIdx - 1 + queue.length) % queue.length];
  const nextItem = queue[(activeIdx + 1) % queue.length];

  const isAudioCompact =
    current.aspect === "spotify_compact" || current.aspect === "audio";
  const isPortrait = current.aspect === "portrait";

  return (
    <aside
      aria-label="Persistent media player"
      className={cn(
        "fixed right-4 bottom-4 z-50 flex flex-col overflow-hidden rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)]/95 shadow-2xl backdrop-blur-md transition-all",
        minimized
          ? "w-72 sm:w-80"
          : isPortrait
            ? "w-[310px]"
            : "w-[340px] sm:w-[390px]",
      )}
    >
      {/* Header Bar */}
      <div className="flex items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[var(--surface-2)]/80 px-3 py-2">
        <div className="flex min-w-0 items-center gap-2">
          <Play
            className="size-3.5 shrink-0 text-[var(--accent-soft)]"
            strokeWidth={1.5}
          />
          <span className="shrink-0 rounded bg-[var(--bg-base)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-secondary)]">
            {current.label}
          </span>
          <span className="truncate text-xs font-medium text-[var(--text-primary)]">
            {current.title}
          </span>
        </div>

        <div className="flex shrink-0 items-center gap-1">
          {queue.length > 1 && (
            <>
              <button
                type="button"
                onClick={() => selectMedia(prevItem.id)}
                aria-label="Previous queued media"
                className="inline-flex size-6 items-center justify-center rounded text-[var(--text-secondary)] hover:bg-[var(--bg-base)] hover:text-[var(--text-primary)]"
              >
                <SkipBack className="size-3.5" strokeWidth={1.5} />
              </button>
              <button
                type="button"
                onClick={() => selectMedia(nextItem.id)}
                aria-label="Next queued media"
                className="inline-flex size-6 items-center justify-center rounded text-[var(--text-secondary)] hover:bg-[var(--bg-base)] hover:text-[var(--text-primary)]"
              >
                <SkipForward className="size-3.5" strokeWidth={1.5} />
              </button>
            </>
          )}

          <a
            href={current.originalUrl}
            target="_blank"
            rel="noopener noreferrer"
            aria-label="Open media externally"
            className="inline-flex size-6 items-center justify-center rounded text-[var(--text-secondary)] hover:bg-[var(--bg-base)] hover:text-[var(--text-primary)]"
          >
            <ExternalLink className="size-3.5" strokeWidth={1.5} />
          </a>

          <button
            type="button"
            onClick={toggleMinimized}
            aria-label={minimized ? "Expand player" : "Minimize player"}
            className="inline-flex size-6 items-center justify-center rounded text-[var(--text-secondary)] hover:bg-[var(--bg-base)] hover:text-[var(--text-primary)]"
          >
            {minimized ? (
              <ChevronUp className="size-3.5" strokeWidth={1.5} />
            ) : (
              <ChevronDown className="size-3.5" strokeWidth={1.5} />
            )}
          </button>

          <button
            type="button"
            onClick={clearQueue}
            aria-label="Close persistent player"
            className="inline-flex size-6 items-center justify-center rounded text-[var(--text-secondary)] hover:bg-[var(--status-danger-bg)] hover:text-[#fca5a5]"
          >
            <X className="size-3.5" strokeWidth={1.5} />
          </button>
        </div>
      </div>

      {/* Embedded Player Frame (keeps playing in DOM even when minimized -> hidden visually) */}
      <div className={cn("p-2", minimized && "hidden")}>
        {current.platform === "video_file" ? (
          <video
            controls
            autoPlay
            playsInline
            src={current.embedUrl}
            className="aspect-video w-full rounded-lg bg-black"
          />
        ) : current.platform === "audio_file" ? (
          <audio controls autoPlay src={current.embedUrl} className="w-full" />
        ) : (
          <iframe
            key={current.id}
            src={current.embedUrl}
            title={current.title}
            allow="autoplay; encrypted-media; picture-in-picture; fullscreen; clipboard-write"
            allowFullScreen
            className={cn(
              "w-full rounded-lg border-0 bg-black",
              isAudioCompact
                ? "h-[152px]"
                : isPortrait
                  ? "h-[360px]"
                  : "aspect-video",
            )}
          />
        )}
      </div>

      {/* Queue Strip when 2+ items pinned */}
      {!minimized && queue.length > 1 && (
        <div className="border-t border-[var(--border-subtle)] bg-[var(--bg-base)]/70 px-2.5 py-1.5">
          <div className="mb-1 flex items-center gap-1 text-[10px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
            <ListMusic className="size-3" />
            <span>Pinned Queue ({queue.length})</span>
          </div>
          <ul className="max-h-24 space-y-1 overflow-y-auto">
            {queue.map((item) => {
              const active = item.id === current.id;
              return (
                <li
                  key={item.id}
                  className={cn(
                    "flex items-center justify-between gap-2 rounded px-1.5 py-1 text-[11px]",
                    active
                      ? "bg-[var(--accent-muted)] text-[var(--text-primary)]"
                      : "text-[var(--text-secondary)] hover:bg-[var(--surface-2)]",
                  )}
                >
                  <button
                    type="button"
                    onClick={() => selectMedia(item.id)}
                    className="min-w-0 flex-1 truncate text-left"
                  >
                    <span className="mr-1 font-mono text-[10px] text-[var(--text-muted)]">
                      [{item.label}]
                    </span>
                    {item.title}
                  </button>
                  <button
                    type="button"
                    onClick={() => removeMedia(item.id)}
                    aria-label={`Remove ${item.title}`}
                    className="text-[var(--text-muted)] hover:text-[#fca5a5]"
                  >
                    <X className="size-3" />
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </aside>
  );
}
