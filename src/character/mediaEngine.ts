/**
 * Media & YouTube reaction engine for Friday Mk-II.
 *
 * Observes structured playback & volume metadata from official player APIs
 * (YouTube IFrame API + native HTML5 video/audio elements) and decides nuanced,
 * cooldown-bounded emotional & spatial reactions.
 *
 * Important: `volume` is the embedded player's volume percentage (0..100),
 * NOT the user's operating-system master speaker loudness.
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

export type MediaPlaybackState = "playing" | "paused" | "buffering" | "ended" | "stopped";

export interface MediaPlaybackSnapshot {
  mediaId: string;
  platform: string;
  title?: string;
  state: MediaPlaybackState;
  /** Embedded player volume percentage (0..100). Not system speaker volume. */
  volume: number;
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
  /** Duration in ms for a temporary reaction burst, or 0 for sustained media mood. */
  durationMs: number;
  note: string;
  spatialMode: MediaSpatialMode;
  targetRect?: SpatialRect;
  /** True when the loud-volume condition is actively sustained. */
  isLoud: boolean;
}

type LoudnessTier = "silent" | "normal" | "moderate" | "loud";

export class MediaReactionEngine {
  private activeMedia: MediaPlaybackSnapshot | null = null;
  private lastLoudnessTier: LoudnessTier = "silent";
  private lastMediaId: string | null = null;
  private lastLoudReactionAtMs = 0;
  private playingSinceMs = 0;
  private rng: () => number;

  constructor(rng: () => number = Math.random) {
    this.rng = rng;
  }

  public getActiveMedia(): MediaPlaybackSnapshot | null {
    return this.activeMedia;
  }

  public isLoudConditionActive(): boolean {
    return this.lastLoudnessTier === "loud" && this.activeMedia?.state === "playing" && !this.activeMedia.muted;
  }

  public reset(): void {
    this.activeMedia = null;
    this.lastLoudnessTier = "silent";
    this.playingSinceMs = 0;
  }

  private classifyVolume(snapshot: MediaPlaybackSnapshot, config: BehaviorConfig): LoudnessTier {
    if (snapshot.state !== "playing" || snapshot.muted || snapshot.volume <= 1) {
      return "silent";
    }
    // Hysteresis prevents flickering right at the threshold boundary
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
    const isNewMedia = snapshot.mediaId !== this.lastMediaId;

    if (snapshot.state === "ended" || snapshot.state === "stopped") {
      this.activeMedia = null;
      this.lastLoudnessTier = "silent";
      this.playingSinceMs = 0;
      if (!config.reactionsEnabled || !config.mediaReactionsEnabled) return null;
      if (prevTier === "loud") {
        return {
          expression: "relieved",
          durationMs: 2200,
          note: "Peace and quiet",
          spatialMode: "none",
          isLoud: false,
        };
      }
      return {
        expression: null,
        durationMs: 0,
        note: "Media ended",
        spatialMode: "none",
        isLoud: false,
      };
    }

    this.activeMedia = snapshot;
    if (snapshot.state === "playing") {
      if (!prev || prev.state !== "playing" || isNewMedia) {
        this.playingSinceMs = nowMs;
      }
      this.lastMediaId = snapshot.mediaId;
    }

    const nextTier = this.classifyVolume(snapshot, config);
    this.lastLoudnessTier = nextTier;

    if (!config.reactionsEnabled || !config.mediaReactionsEnabled) {
      return null;
    }

    // 1. Paused or muted: gracefully relax if previously loud, otherwise clear media reaction
    if (snapshot.state === "paused" || snapshot.muted) {
      if (prevTier === "loud") {
        return {
          expression: "relieved",
          durationMs: 2000,
          note: snapshot.muted ? "Muted — much better" : "Paused loud media",
          spatialMode: "none",
          isLoud: false,
        };
      }
      if (prev?.state === "playing") {
        return {
          expression: null,
          durationMs: 0,
          note: "Media paused",
          spatialMode: "none",
          isLoud: false,
        };
      }
      return null;
    }

    if (snapshot.state !== "playing") {
      return null;
    }

    // 2. Loud player volume condition (>= loudVolumeThreshold, unmuted, playing)
    if (nextTier === "loud") {
      const enteringLoud = prevTier !== "loud";
      const cooldownElapsed = nowMs - this.lastLoudReactionAtMs >= Math.max(config.reactionCooldownMs, 9000);
      if (enteringLoud || cooldownElapsed) {
        this.lastLoudReactionAtMs = nowMs;
        const loudExpressions: ExpressionId[] = enteringLoud
          ? ["annoyed", "irritated", "surprised"]
          : ["unimpressed", "annoyed", "side_eye"];
        const pick = loudExpressions[Math.floor(this.rng() * loudExpressions.length)];
        return {
          expression: pick,
          durationMs: enteringLoud ? 4800 : 4200,
          note: `Player volume high (${Math.round(snapshot.volume)}%)`,
          spatialMode: "recoil",
          targetRect: snapshot.rect,
          isLoud: true,
        };
      }
      // Keep sustained mild annoyance without spamming fresh triggers every second
      return null;
    }

    // 3. Volume lowered from loud back to comfortable range -> relaxed/relieved decay
    if (prevTier === "loud" && (nextTier === "normal" || nextTier === "moderate")) {
      return {
        expression: "relieved",
        durationMs: 2400,
        note: "Volume comfortable",
        spatialMode: "glance",
        targetRect: snapshot.rect,
        isLoud: false,
      };
    }

    // 4. Rapid video channel-surfing (3+ switches in 18s) -> playful unimpressed
    if (isNewMedia && recentSwitchCount >= 3) {
      return {
        expression: this.rng() < 0.5 ? "unimpressed" : "side_eye",
        durationMs: 3400,
        note: "Channel surfing",
        spatialMode: "glance",
        targetRect: snapshot.rect,
        isLoud: false,
      };
    }

    // 5. Video just started playing -> glance toward media with subtle curiosity
    if (!prev || prev.state !== "playing" || isNewMedia) {
      return {
        expression: nextTier === "moderate" ? "interested" : "curious",
        durationMs: 3600,
        note: snapshot.title ? `Watching: ${snapshot.title.slice(0, 28)}` : "Watching media",
        spatialMode: "glance",
        targetRect: snapshot.rect,
        isLoud: false,
      };
    }

    // 6. Long continuous playback while user is inactive (> 4 min) -> cozy sleepy glance
    if (this.playingSinceMs > 0 && nowMs - this.playingSinceMs > 240_000) {
      return {
        expression: "relaxed",
        durationMs: 5000,
        note: "Chilling with media",
        spatialMode: "glance",
        targetRect: snapshot.rect,
        isLoud: false,
      };
    }

    return null;
  }
}
