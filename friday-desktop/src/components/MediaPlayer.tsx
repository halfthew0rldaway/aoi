import * as React from "react";
import {
  Disc3,
  MessageSquareQuote,
  Music2,
  Pause,
  Play,
  RefreshCw,
  SkipBack,
  SkipForward,
  Volume2,
  VolumeX,
} from "lucide-react";
import { desktopBridge } from "../lib/bridge";
import { findActiveLrcIndex, formatSeconds, parseLrc } from "../lib/lrc";
import type { DesktopSettings, FridayExpression, LyricsResult, NativeMediaState } from "../types";

export interface MediaPlayerProps {
  settings: DesktopSettings;
  onExpressionChange: (expr: FridayExpression) => void;
  onLyricsExpandedChange?: (open: boolean) => void;
}

function MediaAppIcon({ sourceApp, label }: { sourceApp: string; label: string }) {
  const key = `${sourceApp} ${label}`.toLowerCase();

  if (key.includes("spotify")) {
    return (
      <svg width="13" height="13" viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="12" cy="12" r="11" fill="#1DB954" />
        <path d="M6.8 9.6c3.4-1 7.4-.8 10.4.9" stroke="#0B1215" strokeWidth="2.1" strokeLinecap="round" fill="none" />
        <path d="M7.6 13c2.8-.8 6-.6 8.5.8" stroke="#0B1215" strokeWidth="1.8" strokeLinecap="round" fill="none" />
        <path d="M8.5 16.1c2.1-.5 4.5-.4 6.5.6" stroke="#0B1215" strokeWidth="1.6" strokeLinecap="round" fill="none" />
      </svg>
    );
  }
  if (key.includes("chrome") || key.includes("chromium")) {
    return (
      <svg width="13" height="13" viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="12" cy="12" r="10.5" fill="#FBBC05" />
        <path d="M12 1.5A10.5 10.5 0 0 1 21.1 6.8H12a5.2 5.2 0 0 0-4.5 2.6L3.1 6.4A10.5 10.5 0 0 1 12 1.5z" fill="#EA4335" />
        <path d="M3.1 6.4l4.4 3A5.2 5.2 0 0 0 12 17.2l-4.2 5A10.5 10.5 0 0 1 3.1 6.4z" fill="#34A853" />
        <circle cx="12" cy="12" r="4.6" fill="#FFFFFF" />
        <circle cx="12" cy="12" r="3.4" fill="#4285F4" />
      </svg>
    );
  }
  if (key.includes("youtube") || key.includes("ytmusic")) {
    return (
      <svg width="13" height="13" viewBox="0 0 24 24" aria-hidden="true">
        <rect x="1.5" y="4.5" width="21" height="15" rx="4" fill="#FF0000" />
        <polygon points="10,8.5 16.5,12 10,15.5" fill="#FFFFFF" />
      </svg>
    );
  }
  if (key.includes("msedge") || key.includes("edge")) {
    return (
      <svg width="13" height="13" viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="12" cy="12" r="10.5" fill="#0078D4" />
        <path d="M5 13c0-4 3.5-7 7.5-7 3.2 0 5.8 1.9 6.3 4.8-.9 2-3.4 2.7-5.8 2.2-1.8-.4-2.8-1.4-2.6-2.6-.9.6-1.4 1.6-1.4 2.8 0 2.5 2.2 4.3 5.2 4.3 1.4 0 2.7-.3 3.8-.9-1.5 2.3-4.1 3.7-7 3.7C7.6 20.3 5 17 5 13z" fill="#38BDF8" />
      </svg>
    );
  }
  if (key.includes("firefox") || key.includes("mozilla") || key.includes("zen")) {
    return (
      <svg width="13" height="13" viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="12" cy="12" r="10.5" fill="#FF7139" />
        <circle cx="13" cy="12.5" r="5" fill="#4C1D95" />
        <path d="M6.5 7.5c2-2 5.5-2.5 8.5-1-2.5 1.2-4 3.2-4 5.5 0 2.8 2.2 5 5 5 1.2 0 2.4-.4 3.3-1.2-1.2 3-4.2 5-7.6 5-4.6 0-8.2-3.7-8.2-8.2 0-2 .8-3.8 3-5.1z" fill="#FACC15" />
      </svg>
    );
  }
  if (key.includes("brave")) {
    return (
      <svg width="13" height="13" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M12 2L4 5.5l1.5 9.5L12 22l6.5-7L20 5.5 12 2z" fill="#FB542B" />
        <path d="M12 6.5L8.2 9.5l1.2 4.8L12 16.5l2.6-2.2 1.2-4.8L12 6.5z" fill="#FFFFFF" />
      </svg>
    );
  }
  if (key.includes("opera")) {
    return (
      <svg width="13" height="13" viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="12" cy="12" r="10.5" fill="#FF1B2D" />
        <ellipse cx="12" cy="12" rx="4.2" ry="6.8" fill="#0B1215" />
      </svg>
    );
  }
  if (key.includes("vlc")) {
    return (
      <svg width="13" height="13" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M12 2.5L6.2 19h11.6L12 2.5z" fill="#FF8800" />
        <path d="M9.6 10h4.8l.8 2.4H8.8L9.6 10zM7.8 15.2h8.4l.7 2H7.1l.7-2z" fill="#FFFFFF" />
        <rect x="4" y="19" width="16" height="2.4" rx="1" fill="#FF8800" />
      </svg>
    );
  }
  if (key.includes("apple") || key.includes("itunes")) {
    return (
      <svg width="13" height="13" viewBox="0 0 24 24" aria-hidden="true">
        <rect x="2" y="2" width="20" height="20" rx="5" fill="#FA243C" />
        <path d="M16 7v7.5a2.3 2.3 0 1 1-1.5-2.1V9.5l-5 1.2v5.3a2.3 2.3 0 1 1-1.5-2.1V8.6L16 7z" fill="#FFFFFF" />
      </svg>
    );
  }
  if (key.includes("discord")) {
    return (
      <svg width="13" height="13" viewBox="0 0 24 24" aria-hidden="true">
        <rect x="2" y="3" width="20" height="18" rx="5" fill="#5865F2" />
        <circle cx="9.2" cy="12.2" r="1.7" fill="#FFFFFF" />
        <circle cx="14.8" cy="12.2" r="1.7" fill="#FFFFFF" />
      </svg>
    );
  }
  return <Music2 size={11} />;
}

// Module-level caches so collapsing/re-expanding the Island preserves track & lyrics instantly
let cachedMediaState: NativeMediaState | null = null;
const cachedLyricsMap = new Map<string, LyricsResult>();

export function MediaPlayer({
  settings,
  onExpressionChange,
  onLyricsExpandedChange,
}: MediaPlayerProps) {
  const [media, setMedia] = React.useState<NativeMediaState | null>(() => cachedMediaState);
  const [selectedSource, setSelectedSource] = React.useState<string>(() => settings.defaultMediaSource || "");
  React.useEffect(() => {
    if (!selectedSource && settings.defaultMediaSource) {
      setSelectedSource(settings.defaultMediaSource);
    }
  }, [settings.defaultMediaSource, selectedSource]);
  const [displayPos, setDisplayPos] = React.useState<number>(() => cachedMediaState?.positionSec || 0);
  const [showLyrics, setShowLyrics] = React.useState(false);
  const [lyrics, setLyrics] = React.useState<LyricsResult | null>(() => {
    if (!cachedMediaState?.title) return null;
    return cachedLyricsMap.get(`${cachedMediaState.title}::${cachedMediaState.artist}`) ?? null;
  });
  const [lyricsLoading, setLyricsLoading] = React.useState(false);
  const [lyricsError, setLyricsError] = React.useState<string | null>(null);
  const [manualScrollPaused, setManualScrollPaused] = React.useState(false);
  const [localNudgeMs, setLocalNudgeMs] = React.useState(0);
  const [sysVol, setSysVol] = React.useState(50);
  const [sysMuted, setSysMuted] = React.useState(false);

  React.useEffect(() => {
    void desktopBridge.getSystemVolume().then(([lvl, muted]) => {
      setSysVol(lvl);
      setSysMuted(muted);
    });
    let unlisten = () => {};
    void desktopBridge
      .listen<{ level: number; muted: boolean }>("hud-volume", (v) => {
        setSysVol(v.level);
        setSysMuted(v.muted);
      })
      .then((fn) => {
        unlisten = fn;
      });
    return () => unlisten();
  }, []);

  const lastTrackKeyRef = React.useRef<string>(
    cachedMediaState?.title ? `${cachedMediaState.title}::${cachedMediaState.artist}` : "",
  );
  const anchorPosRef = React.useRef<number>(cachedMediaState?.positionSec || 0);
  const anchorWallRef = React.useRef<number>(performance.now());
  const activeLineRef = React.useRef<HTMLDivElement>(null);
  const scrollResetRef = React.useRef<number | null>(null);

  React.useEffect(() => {
    onLyricsExpandedChange?.(showLyrics);
    return () => onLyricsExpandedChange?.(false);
  }, [showLyrics, onLyricsExpandedChange]);

  React.useEffect(() => {
    if (!settings.permissions.mediaSessions) return;
    let alive = true;
    const poll = async () => {
      try {
        const m = await desktopBridge.getNativeMedia(selectedSource || undefined);
        if (!alive) return;
        const trackKey = `${m.title}::${m.artist}`;
        const rawPos = m.positionSec || 0;
        const nowWall = performance.now();
        cachedMediaState = m;
        setMedia(m);

        const estimatedNow = m.playing
          ? anchorPosRef.current + (nowWall - anchorWallRef.current) / 1000
          : anchorPosRef.current;

        // Re-anchor on track change, pause, or real drift > 0.45s (win_native now extrapolates GSMTC LastUpdatedTime)
        if (
          trackKey !== lastTrackKeyRef.current ||
          !m.playing ||
          Math.abs(rawPos - estimatedNow) > 0.45
        ) {
          anchorPosRef.current = rawPos;
          anchorWallRef.current = nowWall;
          setDisplayPos(rawPos);
        }
      } catch {
        // Recover gracefully without crashing
      }
    };
    void poll();
    const id = window.setInterval(poll, 1000);
    return () => {
      alive = false;
      window.clearInterval(id);
    };
  }, [settings.permissions.mediaSessions, selectedSource]);

  // Exact wall-clock 10Hz interpolation (zero setInterval drift!)
  React.useEffect(() => {
    if (!media?.playing) return;
    anchorWallRef.current = performance.now();
    const id = window.setInterval(() => {
      const elapsed = (performance.now() - anchorWallRef.current) / 1000;
      const cap = media.durationSec > 0 ? media.durationSec : anchorPosRef.current + elapsed + 10;
      setDisplayPos(Math.min(cap, Math.max(0, anchorPosRef.current + elapsed)));
    }, 100);
    return () => window.clearInterval(id);
  }, [media?.playing, media?.durationSec]);

  const loadLyricsForTrack = React.useCallback(
    async (title: string, artist: string, album: string, durationSec: number) => {
      if (!settings.lyricsEnabled || !title.trim()) return;
      setLyricsLoading(true);
      setLyricsError(null);
      try {
        const res = await desktopBridge.getLyrics(title, artist, album, durationSec);
        cachedLyricsMap.set(`${title}::${artist}`, res);
        setLyrics(res);
      } catch (err) {
        setLyricsError(String(err));
      } finally {
        setLyricsLoading(false);
      }
    },
    [settings.lyricsEnabled],
  );

  React.useEffect(() => {
    if (!media?.available || !media.title) return;
    const key = `${media.title}::${media.artist}`;
    if (key === lastTrackKeyRef.current && lyrics) return;
    lastTrackKeyRef.current = key;
    setLocalNudgeMs(0);
    const hit = cachedLyricsMap.get(key);
    if (hit) {
      setLyrics(hit);
      return;
    }
    setLyrics(null);
    if (settings.lyricsEnabled && (settings.lyricsAutoLookup || showLyrics)) {
      void loadLyricsForTrack(media.title, media.artist, media.album, media.durationSec);
    }
  }, [
    media?.available,
    media?.title,
    media?.artist,
    media?.album,
    media?.durationSec,
    lyrics,
    settings.lyricsEnabled,
    settings.lyricsAutoLookup,
    showLyrics,
    loadLyricsForTrack,
  ]);

  const parsedLrc = React.useMemo(() => {
    if (!settings.lyricsPreferSynced || !lyrics?.syncedLyrics) return [];
    return parseLrc(lyrics.syncedLyrics);
  }, [lyrics?.syncedLyrics, settings.lyricsPreferSynced]);

  const plainLines = React.useMemo(() => {
    if (parsedLrc.length > 0 || !lyrics?.plainLyrics) return [];
    return lyrics.plainLyrics
      .split(/\r?\n/)
      .map((l) => l.trim())
      .filter((l) => l.length > 0);
  }, [parsedLrc.length, lyrics?.plainLyrics]);

  const totalOffsetSec = ((settings.lyricsOffsetMs || 0) + localNudgeMs) / 1000;

  const activeLrcIdx = React.useMemo(() => {
    if (parsedLrc.length > 0) {
      return findActiveLrcIndex(parsedLrc, displayPos + totalOffsetSec);
    }
    if (plainLines.length > 0 && (media?.durationSec || 0) > 0) {
      const ratio = Math.max(0, Math.min(0.999, displayPos / (media?.durationSec || 1)));
      return Math.floor(ratio * plainLines.length);
    }
    return -1;
  }, [parsedLrc, plainLines.length, displayPos, totalOffsetSec, media?.durationSec]);

  React.useEffect(() => {
    if (!showLyrics || !settings.lyricsAutoScroll || manualScrollPaused) return;
    if (activeLrcIdx >= 0 && activeLineRef.current) {
      activeLineRef.current.scrollIntoView({
        behavior: settings.reducedMotion ? "auto" : "smooth",
        block: "center",
      });
    }
  }, [activeLrcIdx, showLyrics, settings.lyricsAutoScroll, manualScrollPaused, settings.reducedMotion]);

  if (!settings.permissions.mediaSessions) {
    return (
      <div className="fd-empty-box">
        <p className="fd-hint">Windows Media (GSMTC) permission is disabled in Settings.</p>
      </div>
    );
  }

  const hasTrack = Boolean(media?.available);
  const dur = Math.max(0, media?.durationSec || 0);
  const remaining = dur > 0 ? Math.max(0, dur - displayPos) : 0;
  const progressPct = dur > 0 ? Math.min(100, (displayPos / dur) * 100) : 0;

  return (
    <div className={`fd-media-split ${showLyrics ? "with-lyrics" : ""}`}>
      <div className="fd-nusa-media">
        {/* Top Row: Crisp 38x38 Artwork + Track Title/Artist + Inline Session Switcher (Zero Extra Row!) */}
        <div className="fd-nusa-media-top">
          <div className="fd-nusa-art">
            {media?.artworkDataUrl ? (
              <img src={media.artworkDataUrl} alt={media.album || media.title} />
            ) : (
              <Disc3 size={20} className={media?.playing && !settings.reducedMotion ? "fd-spin" : "fd-muted"} />
            )}
          </div>
          <div className="fd-nusa-meta">
            <div className="fd-row-between" style={{ gap: 6 }}>
              <div className="fd-nusa-title">{hasTrack ? media?.title || "Untitled" : "Not Playing"}</div>
              {media && media.sessions.length > 1 ? (
                <div className="fd-session-inline">
                  {media.sessions.slice(0, 5).map((s) => (
                    <button
                      key={s.sourceApp}
                      type="button"
                      className={`fd-session-icon-btn ${media.sourceApp === s.sourceApp ? "active" : ""}`}
                      onClick={() => setSelectedSource(s.sourceApp)}
                      title={`${s.label}${s.playing ? " · Playing" : " · Paused"}`}
                      aria-label={`Switch to ${s.label}`}
                    >
                      <MediaAppIcon sourceApp={s.sourceApp} label={s.label} />
                      {s.playing && <span className="fd-session-play-dot" aria-hidden="true" />}
                    </button>
                  ))}
                </div>
              ) : hasTrack && media?.sourceApp ? (
                <span className="fd-media-source-chip" title={`Active source: ${media.sourceApp}`}>
                  <MediaAppIcon sourceApp={media.sourceApp} label={media.sourceApp} />
                  <span>{media.sourceApp}</span>
                </span>
              ) : null}
            </div>
            <div className="fd-nusa-sub">
              {hasTrack
                ? `${media?.artist || "Unknown Artist"}${media?.album ? ` · ${media.album}` : ""}`
                : "Play music in Spotify, Chrome, or Edge"}
            </div>
          </div>
        </div>

        {/* Clean Flat Interactive Progress Scrubber */}
        <div className="fd-seek-row">
          <span className="fd-time">{formatSeconds(displayPos)}</span>
          <div className="fd-fancy-scrubber">
            <div className="fd-fancy-track">
              <div className="fd-fancy-fill" style={{ width: `${progressPct}%` }} />
            </div>
            <div className="fd-fancy-thumb" style={{ left: `${progressPct}%` }} />
            <input
              type="range"
              min={0}
              max={dur || 100}
              step={1}
              value={dur > 0 ? Math.min(dur, Math.round(displayPos)) : 0}
              disabled={!media?.canSeek || dur <= 0}
              onChange={(e) => {
                const next = Number(e.target.value);
                anchorPosRef.current = next;
                anchorWallRef.current = performance.now();
                setDisplayPos(next);
                void desktopBridge.seekMedia(next, selectedSource || undefined);
              }}
              className="fd-scrubber-input"
              aria-label="Seek track position"
            />
          </div>
          <span className="fd-time fd-time-right">{dur > 0 ? `-${formatSeconds(remaining)}` : "-0:00"}</span>
        </div>

        {/* Bottom Transport Row: Lyrics Left · Transport Center · Flat Volume Slider Right */}
        <div className="fd-nusa-controls">
          <button
            type="button"
            className={`fd-icon-btn fd-lyrics-toggle ${showLyrics ? "active" : ""}`}
            disabled={!settings.lyricsEnabled || !hasTrack}
            onClick={() => {
              const next = !showLyrics;
              setShowLyrics(next);
              if (next && !lyrics && !lyricsLoading && media?.title) {
                void loadLyricsForTrack(media.title, media.artist, media.album, media.durationSec);
              }
            }}
            title="Synchronized Lyrics (Side-by-side)"
            aria-label="Toggle Lyrics"
          >
            <MessageSquareQuote size={14} />
          </button>

          <div className="fd-transport-center">
            <button
              type="button"
              className="fd-transport-btn"
              disabled={!media?.canPrevious}
              onClick={() => void desktopBridge.sendMediaCommand("previous", selectedSource || undefined)}
              aria-label="Previous"
            >
              <SkipBack size={14} fill="currentColor" />
            </button>
            <button
              type="button"
              className="fd-transport-btn main"
              disabled={!media?.canPlayPause}
              onClick={() => {
                void desktopBridge.sendMediaCommand("play_pause", selectedSource || undefined);
                onExpressionChange(media?.playing ? "neutral" : "happy");
              }}
              aria-label={media?.playing ? "Pause" : "Play"}
            >
              {media?.playing ? <Pause size={13} fill="currentColor" /> : <Play size={13} fill="currentColor" style={{ marginLeft: 1 }} />}
            </button>
            <button
              type="button"
              className="fd-transport-btn"
              disabled={!media?.canNext}
              onClick={() => void desktopBridge.sendMediaCommand("next", selectedSource || undefined)}
              aria-label="Next"
            >
              <SkipForward size={14} fill="currentColor" />
            </button>
          </div>

          <div className="fd-flat-vol" title={`System volume: ${sysMuted ? "Muted" : `${sysVol}%`}`}>
            {sysMuted || sysVol === 0 ? (
              <VolumeX size={12} className="fd-muted" />
            ) : (
              <Volume2 size={12} className="fd-muted" />
            )}
            <div className="fd-flat-vol-track">
              <div className="fd-flat-vol-fill" style={{ width: `${sysMuted ? 0 : sysVol}%` }} />
              <input
                type="range"
                min={0}
                max={100}
                value={sysMuted ? 0 : sysVol}
                onChange={(e) => {
                  const lvl = Number(e.target.value);
                  setSysVol(lvl);
                  setSysMuted(lvl === 0);
                  void desktopBridge.setSystemVolume(lvl);
                }}
                className="fd-flat-vol-input"
                aria-label="Master volume"
              />
            </div>
          </div>
        </div>
      </div>

      {/* Editorial Apple-Music Style Synchronized Lyrics Stage (No Boxy Chrome) */}
      {showLyrics && (
        <div className="fd-lyrics-stage slide-from-right">
          <div className="fd-lyrics-float-tools">
            {parsedLrc.length > 0 && (
              <div className="fd-lyrics-nudge" title="Fine-tune lyrics timing (-250ms / +250ms)">
                <button
                  type="button"
                  className="fd-lyrics-sync-pill"
                  onClick={() => setLocalNudgeMs((v) => v - 250)}
                  aria-label="Delay lyrics 250ms"
                >
                  −
                </button>
                {localNudgeMs !== 0 && (
                  <button
                    type="button"
                    className="fd-lyrics-sync-pill"
                    onClick={() => setLocalNudgeMs(0)}
                    title="Reset timing nudge"
                  >
                    {localNudgeMs > 0 ? `+${(localNudgeMs / 1000).toFixed(2)}s` : `${(localNudgeMs / 1000).toFixed(2)}s`}
                  </button>
                )}
                <button
                  type="button"
                  className="fd-lyrics-sync-pill"
                  onClick={() => setLocalNudgeMs((v) => v + 250)}
                  aria-label="Advance lyrics 250ms"
                >
                  +
                </button>
              </div>
            )}
            {manualScrollPaused && parsedLrc.length > 0 && (
              <button
                type="button"
                className="fd-lyrics-sync-pill"
                onClick={() => setManualScrollPaused(false)}
              >
                Re-sync
              </button>
            )}
            <button
              type="button"
              className="fd-icon-btn fd-lyrics-reload"
              onClick={() =>
                media?.title && void loadLyricsForTrack(media.title, media.artist, media.album, media.durationSec)
              }
              title="Reload lyrics"
              aria-label="Reload lyrics"
            >
              <RefreshCw size={12} />
            </button>
          </div>

          <div
            className="fd-lyrics-scroll"
            onWheel={() => {
              if (parsedLrc.length === 0) return;
              setManualScrollPaused(true);
              if (scrollResetRef.current !== null) window.clearTimeout(scrollResetRef.current);
              scrollResetRef.current = window.setTimeout(() => setManualScrollPaused(false), 6000);
            }}
          >
            {lyricsLoading ? (
              <div className="fd-lyrics-state">
                <div className="fd-lyrics-dots" aria-hidden="true">
                  <span />
                  <span />
                  <span />
                </div>
                <span className="fd-muted">Finding lyrics…</span>
              </div>
            ) : lyricsError ? (
              <div className="fd-lyrics-state">
                <span className="fd-muted">Lyrics unavailable</span>
              </div>
            ) : lyrics?.instrumental ? (
              <div className="fd-lyrics-state">
                <div className="fd-lyrics-dots" aria-hidden="true">
                  <span />
                  <span />
                  <span />
                </div>
                <span className="fd-muted">Instrumental</span>
              </div>
            ) : parsedLrc.length > 0 ? (
              <div className="fd-lyrics-track">
                {parsedLrc.map((line, i) => {
                  const dist = Math.abs(i - activeLrcIdx);
                  const stateClass =
                    i === activeLrcIdx
                      ? "active"
                      : dist === 1
                        ? "near"
                        : i < activeLrcIdx
                          ? "past"
                          : "far";
                  return (
                    <div
                      key={`${line.timeSec}-${i}`}
                      ref={i === activeLrcIdx ? activeLineRef : undefined}
                      className={`fd-lyric-line ${stateClass}`}
                      onClick={() => {
                        if (media?.canSeek) {
                          anchorPosRef.current = line.timeSec;
                          anchorWallRef.current = performance.now();
                          setDisplayPos(line.timeSec);
                          void desktopBridge.seekMedia(line.timeSec, selectedSource || undefined);
                        }
                      }}
                    >
                      {line.text}
                    </div>
                  );
                })}
              </div>
            ) : plainLines.length > 0 ? (
              <div className="fd-lyrics-track">
                {plainLines.map((text, i) => {
                  const dist = Math.abs(i - activeLrcIdx);
                  const stateClass =
                    i === activeLrcIdx
                      ? "active"
                      : dist === 1
                        ? "near"
                        : i < activeLrcIdx
                          ? "past"
                          : "far";
                  return (
                    <div
                      key={`plain-${i}`}
                      ref={i === activeLrcIdx ? activeLineRef : undefined}
                      className={`fd-lyric-line ${stateClass}`}
                    >
                      {text}
                    </div>
                  );
                })}
              </div>
            ) : (
              <div className="fd-lyrics-state">
                <span className="fd-muted">No lyrics found for this track</span>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
