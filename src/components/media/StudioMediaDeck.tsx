import * as React from "react";
import {
  ChevronLeft,
  ChevronRight,
  Disc3,
  ExternalLink,
  Link2,
  Pin,
  Plus,
  Trash2,
  Upload,
} from "lucide-react";

import { MediaEmbedFrame } from "@/components/media/MediaEmbedFrame";
import { AsciiDitherBackdrop } from "@/components/ui/AsciiDitherBackdrop";
import {
  DitherBackground,
  MusicPlayer,
  Squircle,
  useRafLoop,
  type MusicTrack,
} from "@/components/ui/dither-music-player";
import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import { useMediaPlayer } from "@/contexts/MediaPlayerContext";
import { parseMediaEmbedUrl, type MediaEmbedItem } from "@/lib/media-embed";
import { cn } from "@/lib/utils";

export interface StudioDeckSlot {
  id: string;
  kind: "audio" | "embed";
  title: string;
  subtitle: string;
  url: string;
  artwork?: string;
  embed?: MediaEmbedItem;
  persisted?: boolean;
}

const DECK_STORAGE_KEY = "aoi.mediaDeck.v1";

function loadPersistedSlots(): StudioDeckSlot[] {
  try {
    const raw = window.localStorage.getItem(DECK_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.slice(0, 40) as StudioDeckSlot[];
  } catch {
    return [];
  }
}

function savePersistedSlots(slots: StudioDeckSlot[]): void {
  try {
    // Only persist URL-backed entries (object URLs from local files don't survive reload)
    const persistable = slots.filter((s) => s.persisted !== false).slice(0, 40);
    window.localStorage.setItem(DECK_STORAGE_KEY, JSON.stringify(persistable));
  } catch {
    // ignore storage quota errors
  }
}

const AUDIO_EXT_RE = /\.(mp3|wav|m4a|ogg|flac|aac|opus)(\?|#|$)/i;

function parseDroppedUrl(raw: string): StudioDeckSlot | null {
  const cleaned = raw.trim();
  if (!/^https?:\/\//i.test(cleaned)) return null;

  // Direct audio stream/file -> play natively in the WebGL Dither MusicPlayer!
  if (AUDIO_EXT_RE.test(cleaned)) {
    let label = "Audio Track";
    try {
      const u = new URL(cleaned);
      const tail = u.pathname.split("/").filter(Boolean).pop();
      if (tail) label = decodeURIComponent(tail).replace(/\.[^.]+$/, "");
    } catch {
      // keep fallback
    }
    return {
      id: `deck-aud-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
      kind: "audio",
      title: label,
      subtitle: "Direct Audio",
      url: cleaned,
      persisted: true,
    };
  }

  const embed = parseMediaEmbedUrl(cleaned);
  if (!embed) return null;

  return {
    id: `deck-emb-${embed.id}-${Date.now()}`,
    kind: "embed",
    title: embed.title,
    subtitle: embed.label,
    url: embed.originalUrl,
    artwork: embed.thumbnailUrl,
    embed,
    persisted: true,
  };
}

export function StudioMediaDeck() {
  const reducedMotion = usePrefersReducedMotion();
  const mediaPlayer = useMediaPlayer();
  const [slots, setSlots] = React.useState<StudioDeckSlot[]>(() => loadPersistedSlots());
  const [activeId, setActiveId] = React.useState<string | null>(() => loadPersistedSlots()[0]?.id ?? null);
  const [urlInput, setUrlInput] = React.useState("");
  const [dragging, setDragging] = React.useState(false);
  const [statusMsg, setStatusMsg] = React.useState<string | null>(null);
  const [isHovered, setIsHovered] = React.useState(false);

  const shellRef = React.useRef<HTMLDivElement | null>(null);
  const fileInputRef = React.useRef<HTMLInputElement | null>(null);
  const blobUrlsRef = React.useRef<Set<string>>(new Set());
  const raf = useRafLoop(shellRef);

  React.useEffect(() => {
    const urls = blobUrlsRef.current;
    return () => {
      for (const u of urls) {
        URL.revokeObjectURL(u);
      }
      urls.clear();
    };
  }, []);

  const commitSlots = React.useCallback((updater: (prev: StudioDeckSlot[]) => StudioDeckSlot[]) => {
    setSlots((prev) => {
      const next = updater(prev).slice(0, 40);
      savePersistedSlots(next);
      return next;
    });
  }, []);

  const addFromUrl = React.useCallback(
    (raw: string) => {
      const parsed = parseDroppedUrl(raw);
      if (!parsed) {
        setStatusMsg("Paste a YouTube video/playlist, Spotify track/playlist, SoundCloud, Vimeo, or direct audio URL.");
        return;
      }
      setStatusMsg(null);
      commitSlots((prev) => [parsed, ...prev.filter((s) => s.url !== parsed.url)]);
      setActiveId(parsed.id);
      setUrlInput("");
    },
    [commitSlots],
  );

  const addAudioFiles = React.useCallback(
    (files: FileList | File[]) => {
      const incoming = Array.from(files).filter(
        (f) => f.type.startsWith("audio/") || AUDIO_EXT_RE.test(f.name),
      );
      if (incoming.length === 0) {
        setStatusMsg("Drop an audio file (.mp3, .wav, .m4a, .ogg, .flac) or paste a YouTube / Spotify URL.");
        return;
      }
      setStatusMsg(null);
      const created: StudioDeckSlot[] = incoming.slice(0, 12).map((f) => {
        const blobUrl = URL.createObjectURL(f);
        blobUrlsRef.current.add(blobUrl);
        return {
          id: `deck-file-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
          kind: "audio",
          title: f.name.replace(/\.[^.]+$/, ""),
          subtitle: `Local Audio · ${Math.max(1, Math.round(f.size / 1024))} KB`,
          url: blobUrl,
          persisted: false,
        };
      });
      commitSlots((prev) => [...created, ...prev]);
      setActiveId(created[0].id);
    },
    [commitSlots],
  );

  const handleDrop = (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDragging(false);
    if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
      addAudioFiles(e.dataTransfer.files);
      return;
    }
    const droppedUrl =
      e.dataTransfer.getData("text/uri-list") || e.dataTransfer.getData("text/plain");
    if (droppedUrl) {
      const firstLine = droppedUrl.split(/\r?\n/).find((l) => l.trim() && !l.startsWith("#"));
      if (firstLine) addFromUrl(firstLine);
    }
  };

  const handlePaste = (e: React.ClipboardEvent<HTMLDivElement>) => {
    const tag = (e.target as HTMLElement | null)?.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA") return;
    if (e.clipboardData.files && e.clipboardData.files.length > 0) {
      e.preventDefault();
      addAudioFiles(e.clipboardData.files);
      return;
    }
    const text = e.clipboardData.getData("text/plain");
    if (text && /^https?:\/\//i.test(text.trim())) {
      e.preventDefault();
      addFromUrl(text.trim());
    }
  };

  const activeIndex = slots.findIndex((s) => s.id === activeId);
  const activeSlot = activeIndex >= 0 ? slots[activeIndex] : slots[0] ?? null;
  const audioSlots = React.useMemo(() => slots.filter((s) => s.kind === "audio"), [slots]);
  const audioTracks: MusicTrack[] = React.useMemo(
    () =>
      audioSlots.map((s) => ({
        src: s.url,
        title: s.title,
        artist: s.subtitle,
        artwork: s.artwork || "",
      })),
    [audioSlots],
  );

  const activeAudioIdx = activeSlot?.kind === "audio"
    ? Math.max(0, audioSlots.findIndex((s) => s.id === activeSlot.id))
    : 0;

  const removeSlot = (id: string) => {
    commitSlots((prev) => {
      const removed = prev.find((s) => s.id === id);
      if (removed && blobUrlsRef.current.has(removed.url)) {
        URL.revokeObjectURL(removed.url);
        blobUrlsRef.current.delete(removed.url);
      }
      const next = prev.filter((s) => s.id !== id);
      if (activeId === id) {
        setActiveId(next[0]?.id ?? null);
      }
      return next;
    });
  };

  const goRelative = (delta: number) => {
    if (slots.length < 2) return;
    const base = activeIndex >= 0 ? activeIndex : 0;
    const nextIdx = (base + delta + slots.length) % slots.length;
    setActiveId(slots[nextIdx].id);
  };

  return (
    <div
      onDragOver={(e) => {
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={handleDrop}
      onPaste={handlePaste}
      className="bg-studio-grid relative flex min-h-0 flex-1 flex-col overflow-auto p-4 sm:p-6"
    >
      <AsciiDitherBackdrop imageUrl={activeSlot?.artwork} opacity={0.48} />
      <input
        ref={fileInputRef}
        type="file"
        multiple
        accept="audio/*,.mp3,.wav,.m4a,.ogg,.flac"
        className="hidden"
        onChange={(e) => {
          if (e.target.files?.length) addAudioFiles(e.target.files);
          e.target.value = "";
        }}
      />

      <div className="relative z-10 mx-auto flex w-full max-w-5xl flex-col gap-5">
        {/* Editorial Deck Masthead */}
        <div className="flex flex-wrap items-end justify-between gap-3 border-b border-[var(--border-subtle)] pb-3.5">
          <div className="space-y-0.5">
            <span className="font-hand text-[20px] leading-none text-[var(--accent-soft)]">
              drop · paste · listen
            </span>
            <h2 className="font-editorial text-[30px] leading-[1.08] text-[var(--text-primary)] sm:text-[34px]">
              Studio Media Deck
            </h2>
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (urlInput.trim()) addFromUrl(urlInput);
            }}
            className="flex w-full max-w-md items-center gap-1.5"
          >
            <div className="relative flex-1">
              <Link2 className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
              <input
                type="url"
                value={urlInput}
                onChange={(e) => setUrlInput(e.target.value)}
                placeholder="Paste YouTube video/playlist, Spotify, or audio URL..."
                aria-label="Paste media URL"
                className="h-9 w-full rounded-xl border border-[var(--border-default)] bg-[#0d0e13] pl-8 pr-3 text-xs text-white placeholder:text-[var(--text-muted)] focus:border-[var(--accent-signal)] focus:outline-none"
              />
            </div>
            <button
              type="submit"
              className="inline-flex h-9 items-center gap-1 rounded-xl border border-[var(--accent-signal)]/50 bg-[var(--accent-muted)] px-3 text-xs font-medium text-[var(--text-primary)] hover:border-[var(--accent-signal)]"
            >
              <Plus className="size-3.5" />
              <span>Add</span>
            </button>
            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              title="Upload local audio files (.mp3, .wav, .m4a)"
              aria-label="Upload local audio files"
              className="inline-flex size-9 shrink-0 items-center justify-center rounded-xl border border-[var(--border-default)] bg-[#0d0e13] text-[var(--text-secondary)] hover:border-white/25 hover:text-[var(--text-primary)]"
            >
              <Upload className="size-3.5" />
            </button>
          </form>
        </div>

        {statusMsg && (
          <div
            role="status"
            className="rounded-xl border border-[var(--accent-signal)]/30 bg-[var(--accent-muted)]/60 px-3.5 py-2 text-xs text-[#93c5fd]"
          >
            {statusMsg}
          </div>
        )}

        {/* Main Stage: Dither Squircle Player + Queue */}
        <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-12">
          <div className="flex justify-center lg:col-span-6">
            {activeSlot?.kind === "audio" && audioTracks.length > 0 ? (
              <MusicPlayer
                key={activeSlot.id}
                tracks={audioTracks}
                defaultTrackIndex={activeAudioIdx}
                color="#60a5fa"
                grain={2.5}
                onTrackChange={(idx) => {
                  const slot = audioSlots[idx];
                  if (slot) setActiveId(slot.id);
                }}
              />
            ) : (
              <div
                ref={shellRef}
                onPointerEnter={() => setIsHovered(true)}
                onPointerLeave={() => setIsHovered(false)}
                style={{ filter: "drop-shadow(0 30px 60px rgba(0, 0, 0, 0.8))" }}
                className="w-full max-w-[440px]"
              >
                <Squircle
                  radius={40}
                  strokeColor={
                    dragging ? "rgba(96, 165, 250, 0.75)" : "rgba(255, 255, 255, 0.1)"
                  }
                  topHighlightColor="rgba(255, 255, 255, 0.16)"
                  className="w-full overflow-hidden"
                  style={{
                    backgroundColor: "#0b0b0d",
                    padding: "22px",
                  }}
                >
                  <div className="pointer-events-none absolute inset-0" aria-hidden="true">
                    <DitherBackground
                      artworkSrc={activeSlot?.artwork || ""}
                      color="#60a5fa"
                      grain={2.5}
                      isPlaying={Boolean(activeSlot)}
                      isHovered={isHovered || dragging}
                      reducedMotion={reducedMotion}
                      shockwaveKey={activeSlot ? 1 : 0}
                      getBass={() => 0.15}
                      raf={raf}
                    />
                  </div>

                  {activeSlot?.embed ? (
                    <div className="relative z-10 flex flex-col gap-4">
                      <div className="flex items-center justify-between gap-2">
                        <div className="min-w-0">
                          <span className="font-mono text-[10px] uppercase tracking-[0.14em] text-[var(--accent-soft)]">
                            {activeSlot.subtitle}
                          </span>
                          <h3 className="font-editorial truncate text-[26px] leading-[1.1] text-white">
                            {activeSlot.title}
                          </h3>
                        </div>
                        <div className="flex shrink-0 items-center gap-1">
                          {mediaPlayer && (
                            <button
                              type="button"
                              onClick={() => mediaPlayer.pinMedia(activeSlot.embed!)}
                              title="Pin to persistent floating dock"
                              aria-label="Pin to persistent dock"
                              className="inline-flex size-8 items-center justify-center rounded-lg border border-white/15 bg-black/50 text-[var(--accent-soft)] hover:border-[var(--accent-signal)] hover:text-[var(--text-primary)]"
                            >
                              <Pin className="size-3.5" />
                            </button>
                          )}
                          <a
                            href={activeSlot.url}
                            target="_blank"
                            rel="noopener noreferrer"
                            aria-label="Open original media"
                            className="inline-flex size-8 items-center justify-center rounded-lg border border-white/15 bg-black/50 text-white/75 hover:text-[var(--text-primary)]"
                          >
                            <ExternalLink className="size-3.5" />
                          </a>
                        </div>
                      </div>

                      <div className="overflow-hidden rounded-2xl border border-white/10 bg-[var(--overlay-backdrop)]">
                        <MediaEmbedFrame item={activeSlot.embed} variant="card" sourceModule="deck" />
                      </div>

                      {slots.length > 1 && (
                        <div className="flex items-center justify-between border-t border-white/10 pt-3 text-xs text-white/70">
                          <button
                            type="button"
                            onClick={() => goRelative(-1)}
                            className="inline-flex items-center gap-1 rounded-lg border border-white/10 bg-[var(--surface-2)]/75 px-2.5 py-1 hover:text-[var(--text-primary)]"
                          >
                            <ChevronLeft className="size-3.5" />
                            <span>Prev</span>
                          </button>
                          <span className="font-mono text-[11px]">
                            {activeIndex + 1} / {slots.length}
                          </span>
                          <button
                            type="button"
                            onClick={() => goRelative(1)}
                            className="inline-flex items-center gap-1 rounded-lg border border-white/10 bg-[var(--surface-2)]/75 px-2.5 py-1 hover:text-[var(--text-primary)]"
                          >
                            <span>Next</span>
                            <ChevronRight className="size-3.5" />
                          </button>
                        </div>
                      )}
                    </div>
                  ) : (
                    /* Empty Drop & Paste Placeholder inside the Bayer-Dithered Squircle */
                    <div className="relative z-10 flex min-h-[300px] flex-col items-center justify-center gap-3 text-center">
                      <div
                        className={cn(
                          "flex size-16 items-center justify-center rounded-2xl border bg-[var(--surface-1)]/90 transition-transform",
                          dragging
                            ? "scale-110 border-[var(--accent-signal)] text-[var(--accent-soft)]"
                            : "border-white/15 text-white/70",
                        )}
                      >
                        <Disc3 className="size-7" strokeWidth={1.5} />
                      </div>
                      <div className="space-y-1">
                        <h3 className="font-editorial text-[28px] leading-tight text-white">
                          {dragging ? "Release to load deck" : "Empty Media Slot"}
                        </h3>
                        <p className="max-w-xs text-xs leading-relaxed text-white/60">
                          Drag &amp; drop a local audio file (`.mp3`, `.wav`, `.m4a`) or paste any{" "}
                          <strong>YouTube video/playlist</strong> or{" "}
                          <strong>Spotify track/playlist</strong> link.
                        </p>
                      </div>
                      <span className="font-hand text-[19px] text-[var(--accent-soft)]">
                        Ctrl+V anywhere or drop right here
                      </span>
                    </div>
                  )}
                </Squircle>
              </div>
            )}
          </div>

          {/* Right Column: Saved Deck Queue */}
          <div className="space-y-3 lg:col-span-6">
            <div className="flex items-center justify-between">
              <span className="font-mono text-[10.5px] uppercase tracking-[0.14em] text-[var(--text-muted)]">
                Deck Queue ({slots.length})
              </span>
              {slots.length > 0 && (
                <button
                  type="button"
                  onClick={() => {
                    commitSlots(() => []);
                    setActiveId(null);
                  }}
                  className="font-mono text-[10.5px] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                >
                  Clear deck
                </button>
              )}
            </div>

            {slots.length === 0 ? (
              <div className="rounded-2xl border border-dashed border-white/[0.11] bg-[#0d0e13]/70 p-5 text-xs leading-relaxed text-[var(--text-secondary)]">
                Your Media Deck queue is empty. Supported drops &amp; pastes:
                <ul className="mt-2 list-disc space-y-1 pl-4 text-[var(--text-muted)]">
                  <li>Spotify tracks, albums &amp; playlists (`open.spotify.com/...`)</li>
                  <li>YouTube videos, Shorts &amp; playlists (`youtube.com/playlist?list=...`)</li>
                  <li>Direct &amp; local audio files (`.mp3`, `.wav`, `.m4a`, `.flac`) with live Bayer dither + dot-matrix EQ</li>
                </ul>
              </div>
            ) : (
              <ul className="space-y-2">
                {slots.map((slot, idx) => {
                  const selected = activeSlot?.id === slot.id;
                  return (
                    <li
                      key={slot.id}
                      className={cn(
                        "group flex items-center justify-between gap-3 rounded-xl border px-3.5 py-2.5 transition-colors",
                        selected
                          ? "border-[var(--accent-signal)]/55 bg-[var(--accent-muted)]/60"
                          : "border-[var(--border-subtle)] bg-[#0e0f14] hover:border-white/20",
                      )}
                    >
                      <button
                        type="button"
                        onClick={() => setActiveId(slot.id)}
                        className="flex min-w-0 flex-1 items-center gap-3 text-left"
                      >
                        <span className="font-mono text-[10.5px] text-[var(--text-muted)]">
                          {String(idx + 1).padStart(2, "0")}
                        </span>
                        {slot.artwork ? (
                          <img
                            src={slot.artwork}
                            alt=""
                            className="size-10 shrink-0 rounded-lg border border-white/10 object-cover"
                          />
                        ) : (
                          <span className="flex size-10 shrink-0 items-center justify-center rounded-lg border border-white/10 bg-[#141620] text-[var(--accent-soft)]">
                            <Disc3 className="size-4" />
                          </span>
                        )}
                        <div className="min-w-0">
                          <div className="truncate text-[13px] font-medium text-[var(--text-primary)]">
                            {slot.title}
                          </div>
                          <div className="truncate font-mono text-[10.5px] text-[var(--text-muted)]">
                            {slot.subtitle}
                          </div>
                        </div>
                      </button>

                      <button
                        type="button"
                        onClick={() => removeSlot(slot.id)}
                        aria-label={`Remove ${slot.title}`}
                        className="inline-flex size-7 shrink-0 items-center justify-center rounded-md text-[var(--text-muted)] opacity-0 transition-opacity hover:text-red-400 group-hover:opacity-100 focus:opacity-100"
                      >
                        <Trash2 className="size-3.5" />
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
