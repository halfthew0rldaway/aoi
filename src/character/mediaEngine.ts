/**
 * Comprehensive Media & YouTube Reaction Engine for Friday Mk-II.
 *
 * Observes structured playback, volume, mute, pause/resume, seek, playback speed,
 * fullscreen, error, and completion events from official player APIs
 * (YouTube IFrame API + native HTML5 video/audio elements) across Chat, Deck,
 * DockedMediaPlayer, and ArtifactPreviewDrawer.
 *
 * Important: `volume` is strictly the embedded player's volume percentage (0..100),
 * NOT operating-system master speaker loudness.
 */

import type { BehaviorConfig } from "./behaviorConfig";
import type { ExpressionId } from "./expressions";

export interface SpatialRect {
  left: number;
  top: number;
  right: number;
  bottom: number;
  width: number;
  height: number;
}

export type MediaPlaybackState =
  | "opened"
  | "loading"
  | "buffering"
  | "playing"
  | "paused"
  | "resumed"
  | "seeking"
  | "seeked"
  | "ended"
  | "stopped"
  | "error";

export type MediaContentCategory =
  | "music"
  | "educational"
  | "news"
  | "presentation"
  | "entertainment";

export interface MediaPlaybackSnapshot {
  mediaId: string;
  platform: string;
  sourceModule?: string;
  title?: string;
  state: MediaPlaybackState;
  /** Embedded player volume percentage (0..100). Not system speaker volume. */
  volume: number;
  previousVolume?: number;
  muted: boolean;
  playbackRate?: number;
  currentTime?: number;
  duration?: number;
  fullscreen?: boolean;
  rect?: SpatialRect;
}

export type MediaSpatialMode = "none" | "glance" | "recoil";

export interface MediaReactionDecision {
  /** Expression to apply (or null if clearing media overlay). */
  expression: ExpressionId | null;
  /** Optional composable sequence ID to pair with this reaction. */
  sequenceId?: string;
  /** Duration in ms for a temporary reaction burst, or 0 for sustained media mood. */
  durationMs: number;
  note: string;
  spatialMode: MediaSpatialMode;
  targetRect?: SpatialRect;
  /** True when the loud-volume condition is actively sustained. */
  isLoud: boolean;
  category: MediaContentCategory;
}

type LoudnessTier = "silent" | "normal" | "moderate" | "loud";

/**
 * Lightweight, zero-LLM content category classification using only existing
 * player metadata (platform + title). Never claims to understand video contents.
 */
export function classifyMediaCategory(title?: string, platform?: string): MediaContentCategory {
  if (platform === "spotify" || platform === "audio_file") return "music";
  const lower = (title || "").toLowerCase();
  if (/\b(official video|lyric|music|lofi|lo-fi|beats|album|song|ost|live at|concert|remix|podcast)\b/.test(lower)) {
    return "music";
  }
  if (/\b(tutorial|course|explained|how to|lecture|guide|architecture|deep dive|learn|lesson)\b/.test(lower)) {
    return "educational";
  }
  if (/\b(news|breaking|report|berita|briefing|headlines|update)\b/.test(lower)) {
    return "news";
  }
  if (/\b(keynote|presentation|demo|walkthrough|conference|talk|slides)\b/.test(lower)) {
    return "presentation";
  }
  return "entertainment";
}

export class MediaReactionEngine {
  private activeMedia: MediaPlaybackSnapshot | null = null;
  private lastLoudnessTier: LoudnessTier = "silent";
  private lastMediaId: string | null = null;
  private lastMutedState = false;
  private lastPlaybackRate = 1;
  private lastFullscreen = false;
  private lastLoudReactionAtMs = 0;
  private lastSeekReactionAtMs = 0;
  private lastStartVariationIdx = -1;
  private playingSinceMs = 0;
  private rng: () => number;

  constructor(rng: () => number = Math.random) {
    this.rng = rng;
  }

  public getActiveMedia(): MediaPlaybackSnapshot | null {
    return this.activeMedia;
  }

  public isLoudConditionActive(): boolean {
    return (
      this.lastLoudnessTier === "loud" &&
      (this.activeMedia?.state === "playing" || this.activeMedia?.state === "resumed") &&
      !this.activeMedia.muted
    );
  }

  public reset(): void {
    this.activeMedia = null;
    this.lastLoudnessTier = "silent";
    this.lastMutedState = false;
    this.playingSinceMs = 0;
  }

  private classifyVolume(snapshot: MediaPlaybackSnapshot, config: BehaviorConfig): LoudnessTier {
    const isActivePlay = snapshot.state === "playing" || snapshot.state === "resumed";
    if (!isActivePlay || snapshot.muted || snapshot.volume <= 1) {
      return "silent";
    }
    const loudEnter = config.loudVolumeThreshold;
    const loudExit = Math.max(10, loudEnter - 6);
    if (this.lastLoudnessTier === "loud" ? snapshot.volume >= loudExit : snapshot.volume >= loudEnter) {
      return "loud";
    }
    const modEnter = Math.min(config.moderateVolumeThreshold, loudEnter - 8);
    if (snapshot.volume >= modEnter) {
      return "moderate";
    }
    return "normal";
  }

  public evaluate(
    snapshot: MediaPlaybackSnapshot,
    nowMs: number,
    config: BehaviorConfig,
    recentSwitchCount: number,
  ): MediaReactionDecision | null {
    const prev = this.activeMedia;
    const prevTier = this.lastLoudnessTier;
    const prevMuted = this.lastMutedState;
    const prevRate = this.lastPlaybackRate;
    const prevFs = this.lastFullscreen;
    const isNewMedia = snapshot.mediaId !== this.lastMediaId;
    const category = classifyMediaCategory(snapshot.title, snapshot.platform);

    // 1. Playback error
    if (snapshot.state === "error") {
      this.activeMedia = null;
      this.lastLoudnessTier = "silent";
      if (!config.reactionsEnabled || !config.mediaReactionsEnabled) return null;
      return {
        expression: "concerned",
        sequenceId: "concerned_gentle_dip",
        durationMs: 3200,
        note: "Playback error",
        spatialMode: "none",
        isLoud: false,
        category,
      };
    }

    // 2. Ended or stopped
    if (snapshot.state === "ended" || snapshot.state === "stopped") {
      this.activeMedia = null;
      this.lastLoudnessTier = "silent";
      this.playingSinceMs = 0;
      if (!config.reactionsEnabled || !config.mediaReactionsEnabled) return null;
      if (prevTier === "loud") {
        return {
          expression: "relieved",
          sequenceId: "convo_small_nod",
          durationMs: 2400,
          note: "Peace and quiet",
          spatialMode: "none",
          isLoud: false,
          category,
        };
      }
      if (snapshot.state === "ended") {
        return {
          expression: category === "educational" ? "proud" : "content",
          sequenceId: "convo_small_nod",
          durationMs: 2400,
          note: "Finished watching",
          spatialMode: "none",
          isLoud: false,
          category,
        };
      }
      return {
        expression: null,
        durationMs: 0,
        note: "Media stopped",
        spatialMode: "none",
        isLoud: false,
        category,
      };
    }

    this.activeMedia = snapshot;
    this.lastMutedState = snapshot.muted;
    if (typeof snapshot.playbackRate === "number") this.lastPlaybackRate = snapshot.playbackRate;
    if (typeof snapshot.fullscreen === "boolean") this.lastFullscreen = snapshot.fullscreen;

    const isActivelyPlaying = snapshot.state === "playing" || snapshot.state === "resumed";
    if (isActivelyPlaying) {
      if (!prev || (prev.state !== "playing" && prev.state !== "resumed") || isNewMedia) {
        this.playingSinceMs = nowMs;
      }
      this.lastMediaId = snapshot.mediaId;
    }

    const nextTier = this.classifyVolume(snapshot, config);
    this.lastLoudnessTier = nextTier;

    if (!config.reactionsEnabled || !config.mediaReactionsEnabled) {
      return null;
    }

    // 3. Seeking through timeline (debounced so dragging scrubber doesn't spam)
    if (snapshot.state === "seeking" || snapshot.state === "seeked") {
      if (nowMs - this.lastSeekReactionAtMs < 3500) return null;
      this.lastSeekReactionAtMs = nowMs;
      return {
        expression: "curious",
        sequenceId: "curious_head_tilt",
        durationMs: 1800,
        note: "Seeking timeline",
        spatialMode: "glance",
        targetRect: snapshot.rect,
        isLoud: false,
        category,
      };
    }

    // 4. Fullscreen transition
    if (typeof snapshot.fullscreen === "boolean" && snapshot.fullscreen !== prevFs) {
      return {
        expression: snapshot.fullscreen ? "interested" : "relaxed",
        durationMs: 1800,
        note: snapshot.fullscreen ? "Fullscreen viewing" : "Exited fullscreen",
        spatialMode: "glance",
        targetRect: snapshot.rect,
        isLoud: this.isLoudConditionActive(),
        category,
      };
    }

    // 5. Distinct Mute transition (do not repeat while staying muted)
    if (snapshot.muted && !prevMuted) {
      if (prevTier === "loud") {
        return {
          expression: "relieved",
          sequenceId: "convo_small_nod",
          durationMs: 2400,
          note: "Muted — much better",
          spatialMode: "none",
          isLoud: false,
          category,
        };
      }
      return {
        expression: "curious",
        sequenceId: "curious_head_tilt",
        durationMs: 2200,
        note: "Audio muted",
        spatialMode: "glance",
        targetRect: snapshot.rect,
        isLoud: false,
        category,
      };
    }

    // 6. Distinct Unmute transition (different from fresh video start)
    if (!snapshot.muted && prevMuted && isActivelyPlaying) {
      if (nextTier === "loud") {
        this.lastLoudReactionAtMs = nowMs;
        return {
          expression: "surprised",
          sequenceId: "surprise_mild_pop",
          durationMs: 3200,
          note: `Unmuted loud (${Math.round(snapshot.volume)}%)`,
          spatialMode: "recoil",
          targetRect: snapshot.rect,
          isLoud: true,
          category,
        };
      }
      return {
        expression: "interested",
        sequenceId: "convo_small_nod",
        durationMs: 2000,
        note: "Audio restored",
        spatialMode: "glance",
        targetRect: snapshot.rect,
        isLoud: false,
        category,
      };
    }

    // 7. Distinct Pause transition
    if (snapshot.state === "paused") {
      if (prevTier === "loud") {
        return {
          expression: "relieved",
          sequenceId: "convo_small_nod",
          durationMs: 2200,
          note: "Paused loud media",
          spatialMode: "none",
          isLoud: false,
          category,
        };
      }
      if (prev && (prev.state === "playing" || prev.state === "resumed")) {
        const pauseExprs: ExpressionId[] = ["curious", "head_tilt", "relaxed"];
        const pick = pauseExprs[Math.floor(this.rng() * pauseExprs.length)];
        return {
          expression: pick,
          sequenceId: "curious_head_tilt",
          durationMs: 2400,
          note: "Media paused",
          spatialMode: "glance",
          targetRect: snapshot.rect,
          isLoud: false,
          category,
        };
      }
      return null;
    }

    if (!isActivelyPlaying) {
      return null;
    }

    // 8. Sudden large volume jump or sustained high player volume (>= loudVolumeThreshold)
    const volDelta =
      typeof snapshot.previousVolume === "number"
        ? snapshot.volume - snapshot.previousVolume
        : prev && prev.mediaId === snapshot.mediaId
          ? snapshot.volume - prev.volume
          : 0;
    const suddenJump = volDelta >= 25 && snapshot.volume >= Math.max(60, config.loudVolumeThreshold - 10);

    if (nextTier === "loud" || suddenJump) {
      const enteringLoud = prevTier !== "loud" || suddenJump;
      const cooldownElapsed = nowMs - this.lastLoudReactionAtMs >= Math.max(config.reactionCooldownMs, 9000);
      if (enteringLoud || cooldownElapsed) {
        this.lastLoudReactionAtMs = nowMs;
        const pool: ExpressionId[] = suddenJump
          ? ["surprised", "annoyed", "irritated"]
          : enteringLoud
            ? ["annoyed", "irritated", "side_eye"]
            : ["unimpressed", "annoyed", "side_eye"];
        const pick = pool[Math.floor(this.rng() * pool.length)];
        return {
          expression: pick,
          sequenceId: suddenJump ? "surprise_mild_pop" : "annoyed_sharp_side_eye",
          durationMs: enteringLoud ? 4600 : 4000,
          note: `Player volume high (${Math.round(snapshot.volume)}%)`,
          spatialMode: "recoil",
          targetRect: snapshot.rect,
          isLoud: true,
          category,
        };
      }
      return null;
    }

    // 9. Volume lowered from loud back to comfortable range -> smooth relief
    if (prevTier === "loud" && (nextTier === "normal" || nextTier === "moderate")) {
      const reliefPool: ExpressionId[] = ["relieved", "relaxed", "content"];
      const pick = reliefPool[Math.floor(this.rng() * reliefPool.length)];
      return {
        expression: pick,
        sequenceId: "convo_small_nod",
        durationMs: 2500,
        note: "Volume comfortable",
        spatialMode: "glance",
        targetRect: snapshot.rect,
        isLoud: false,
        category,
      };
    }

    // 10. Playback speed changed noticeably
    if (typeof snapshot.playbackRate === "number" && Math.abs(snapshot.playbackRate - prevRate) >= 0.25) {
      return {
        expression: snapshot.playbackRate >= 1.5 ? "interested" : "relaxed",
        durationMs: 2000,
        note: `Playback ${snapshot.playbackRate}x`,
        spatialMode: "glance",
        targetRect: snapshot.rect,
        isLoud: false,
        category,
      };
    }

    // 11. Rapid video channel-surfing (3+ switches in 18s)
    if (isNewMedia && recentSwitchCount >= 3) {
      return {
        expression: this.rng() < 0.5 ? "unimpressed" : "side_eye",
        sequenceId: "unimpressed_long_blink",
        durationMs: 3400,
        note: "Channel surfing",
        spatialMode: "glance",
        targetRect: snapshot.rect,
        isLoud: false,
        category,
      };
    }

    // 12. Distinct Resume from Pause (does not replay full media-start animation)
    if (prev && prev.mediaId === snapshot.mediaId && prev.state === "paused") {
      return {
        expression: "interested",
        sequenceId: "convo_small_nod",
        durationMs: 2000,
        note: "Resumed watching",
        spatialMode: "glance",
        targetRect: snapshot.rect,
        isLoud: false,
        category,
      };
    }

    // 13. Fresh media start with content-aware non-repeating variation
    if (!prev || (prev.state !== "playing" && prev.state !== "resumed") || isNewMedia) {
      const startOptions: Array<{ expr: ExpressionId; seq: string }> =
        category === "educational" || category === "presentation"
          ? [
              { expr: "interested", seq: "curious_head_tilt" },
              { expr: "focused", seq: "convo_small_nod" },
            ]
          : category === "music"
            ? [
                { expr: "happy", seq: "happy_warm_sparkle" },
                { expr: "relaxed", seq: "convo_small_nod" },
              ]
            : [
                { expr: "curious", seq: "curious_head_tilt" },
                { expr: "interested", seq: "convo_explanatory_tilt" },
                { expr: "subtle_smile", seq: "convo_small_nod" },
              ];
      const nextIdx = (this.lastStartVariationIdx + 1) % startOptions.length;
      this.lastStartVariationIdx = nextIdx;
      const chosen = startOptions[nextIdx];
      const catLabel =
        category === "music"
          ? "Listening"
          : category === "educational"
            ? "Learning"
            : category === "news"
              ? "Watching news"
              : "Watching";
      return {
        expression: chosen.expr,
        sequenceId: chosen.seq,
        durationMs: 3200,
        note: snapshot.title ? `${catLabel}: ${snapshot.title.slice(0, 24)}` : `${catLabel} media`,
        spatialMode: "glance",
        targetRect: snapshot.rect,
        isLoud: false,
        category,
      };
    }

    // 14. Long continuous playback (> 4 min) -> calm relaxed viewing
    if (this.playingSinceMs > 0 && nowMs - this.playingSinceMs > 240_000) {
      return {
        expression: "relaxed",
        durationMs: 4800,
        note: "Chilling with media",
        spatialMode: "glance",
        targetRect: snapshot.rect,
        isLoud: false,
        category,
      };
    }

    return null;
  }
}
