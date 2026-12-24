/**
 * Configurable thresholds and user preferences for Friday Mk-II autonomous behavior.
 * Persists user-tunable controls in localStorage with safe fallbacks.
 */

export interface IdleStageThresholdsSec {
  /** Subtle curiosity / look-around begins after this many seconds of inactivity. */
  contemplative: number;
  /** Mild boredom / slow blinks / side-eye begins after this many seconds. */
  mildlyBored: number;
  /** Obvious sleepy / yawn-like aperture droop begins after this many seconds. */
  sleepy: number;
  /** Deep low-motion rest state begins after this many seconds. */
  deepRest: number;
}

export type FridaySkinId = "memphis" | "classic";

export interface FridaySkinSpec {
  id: FridaySkinId;
  label: string;
  subtitle: string;
  glbUrl: string;
  fallbackUrl: string;
  swatches: readonly [string, string, string, string];
}

export const FRIDAY_SKINS: Record<FridaySkinId, FridaySkinSpec> = {
  memphis: {
    id: "memphis",
    label: "Milan 1981",
    subtitle: "Warm Cream Bacterio & Memphis Color Fields",
    glbUrl: "/character/friday_memphis.glb?v=memphis-1",
    fallbackUrl: "/character/friday_memphis_fallback.png?v=memphis-1",
    swatches: ["#FFF7E8", "#F04432", "#FFD400", "#315BEA"],
  },
  classic: {
    id: "classic",
    label: "Classic Mk-II",
    subtitle: "Satin Ceramic Shell & Ice-Cobalt Optics",
    glbUrl: "/character/friday_v2.glb?v=mk2-optics-2",
    fallbackUrl: "/character/friday_fallback.png?v=mk2-optics-2",
    swatches: ["#DDE2EB", "#1C212E", "#2994FF", "#A6E6FF"],
  },
};

export const FRIDAY_SKIN_ORDER: readonly FridaySkinId[] = ["memphis", "classic"];

export function getFridaySkinSpec(skin?: FridaySkinId | null): FridaySkinSpec {
  return skin === "classic" ? FRIDAY_SKINS.classic : FRIDAY_SKINS.memphis;
}

export type MascotVisibilityMode = "always" | "contextual" | "hidden";
export type ReducedMotionMode = "system" | "on" | "off";

export interface BehaviorConfig {
  /** Active 3D mascot surface skin (Milan 1981 Memphis or Classic Mk-II). */
  skin: FridaySkinId;
  /** Master toggle for autonomous reactions (idle personality, media & nav reactions). */
  reactionsEnabled: boolean;
  /** Visibility mode: always floating, contextual only, or fully disabled/hidden. */
  visibilityMode: MascotVisibilityMode;
  /** 0..1 multiplier for idle personality expressiveness & amplitude. */
  idlePersonalityIntensity: number;
  /** 0..1 multiplier for how frequently idle personality beats occur. */
  idleFrequency: number;
  /** 0..1 multiplier for autonomous floating/drift movement intensity. */
  movementIntensity: number;
  /** Whether subtle Memphis decorative geometric props float/orbit near Friday. */
  ambientPropsEnabled: boolean;
  /** Reduced-motion override (defaults to following OS prefers-reduced-motion). */
  reducedMotionMode: ReducedMotionMode;
  /** Optional user-preferred resting perch anchor ID. */
  preferredPerchId: string | null;
  /** Whether Friday reacts to embedded YouTube / HTML5 media playback & volume. */
  mediaReactionsEnabled: boolean;
  /**
   * Embedded player volume percentage (0..100) considered loud enough to trigger
   * a startled/annoyed reaction while playback is active.
   * Note: Reflects the embedded player's volume setting, not OS master speaker loudness.
   */
  loudVolumeThreshold: number;
  /** Embedded player volume percentage (0..100) that triggers subtle curiosity/attention. */
  moderateVolumeThreshold: number;
  /** Minimum cooldown (ms) between repeated non-critical reactions of the same category. */
  reactionCooldownMs: number;
  /** Whether transparent contextual VFX (Zzz, shock burst, sparkles, irritation) are enabled. */
  vfxEnabled: boolean;
  /** 0..1 intensity multiplier for VFX opacity/density. */
  vfxIntensity: number;
  /** Whether synchronized mascot sound effects are enabled (OFF by default). */
  soundEnabled: boolean;
  /** 0..1 master volume for Friday sound effects (default 0.36 = subtle companion level). */
  soundVolume: number;
  /** Inactivity thresholds (in seconds) for progressive idle personality stages. */
  idleStagesSec: IdleStageThresholdsSec;
}

export const DEFAULT_BEHAVIOR_CONFIG: BehaviorConfig = {
  skin: "memphis",
  reactionsEnabled: true,
  visibilityMode: "always",
  idlePersonalityIntensity: 0.78,
  idleFrequency: 0.65,
  movementIntensity: 0.8,
  ambientPropsEnabled: true,
  reducedMotionMode: "system",
  preferredPerchId: null,
  mediaReactionsEnabled: true,
  loudVolumeThreshold: 82,
  moderateVolumeThreshold: 65,
  reactionCooldownMs: 6500,
  vfxEnabled: true,
  vfxIntensity: 0.85,
  soundEnabled: false,
  soundVolume: 0.36,
  idleStagesSec: {
    contemplative: 20,
    mildlyBored: 75,
    sleepy: 195,
    deepRest: 360,
  },
};

const CONFIG_STORAGE_KEY = "aoi.friday.behaviorConfig.v1";

export function loadPersistedBehaviorConfig(): BehaviorConfig {
  if (typeof window === "undefined") return { ...DEFAULT_BEHAVIOR_CONFIG, idleStagesSec: { ...DEFAULT_BEHAVIOR_CONFIG.idleStagesSec } };
  try {
    const raw = window.localStorage.getItem(CONFIG_STORAGE_KEY);
    if (!raw) return { ...DEFAULT_BEHAVIOR_CONFIG, idleStagesSec: { ...DEFAULT_BEHAVIOR_CONFIG.idleStagesSec } };
    const parsed = JSON.parse(raw) as Partial<BehaviorConfig>;
    return mergeBehaviorConfig(DEFAULT_BEHAVIOR_CONFIG, parsed);
  } catch {
    return { ...DEFAULT_BEHAVIOR_CONFIG, idleStagesSec: { ...DEFAULT_BEHAVIOR_CONFIG.idleStagesSec } };
  }
}

export function savePersistedBehaviorConfig(config: BehaviorConfig): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(CONFIG_STORAGE_KEY, JSON.stringify(config));
  } catch {
    // ignore storage quota / privacy errors
  }
}

export function mergeBehaviorConfig(
  base: BehaviorConfig,
  patch: Partial<BehaviorConfig>,
): BehaviorConfig {
  const clamp01 = (v: number | undefined, fallback: number) =>
    typeof v === "number" && Number.isFinite(v) ? Math.max(0, Math.min(1, v)) : fallback;
  const clampPct = (v: number | undefined, fallback: number) =>
    typeof v === "number" && Number.isFinite(v) ? Math.max(10, Math.min(100, Math.round(v))) : fallback;

  return {
    skin: patch.skin === "classic" || patch.skin === "memphis" ? patch.skin : base.skin,
    reactionsEnabled: typeof patch.reactionsEnabled === "boolean" ? patch.reactionsEnabled : base.reactionsEnabled,
    visibilityMode:
      patch.visibilityMode === "always" || patch.visibilityMode === "contextual" || patch.visibilityMode === "hidden"
        ? patch.visibilityMode
        : base.visibilityMode,
    idlePersonalityIntensity: clamp01(patch.idlePersonalityIntensity, base.idlePersonalityIntensity),
    idleFrequency: clamp01(patch.idleFrequency, base.idleFrequency),
    movementIntensity: clamp01(patch.movementIntensity, base.movementIntensity),
    ambientPropsEnabled:
      typeof patch.ambientPropsEnabled === "boolean" ? patch.ambientPropsEnabled : base.ambientPropsEnabled,
    reducedMotionMode:
      patch.reducedMotionMode === "system" || patch.reducedMotionMode === "on" || patch.reducedMotionMode === "off"
        ? patch.reducedMotionMode
        : base.reducedMotionMode,
    preferredPerchId:
      patch.preferredPerchId === null
        ? null
        : typeof patch.preferredPerchId === "string" && patch.preferredPerchId.trim()
          ? patch.preferredPerchId.trim().slice(0, 48)
          : base.preferredPerchId,
    mediaReactionsEnabled:
      typeof patch.mediaReactionsEnabled === "boolean" ? patch.mediaReactionsEnabled : base.mediaReactionsEnabled,
    loudVolumeThreshold: clampPct(patch.loudVolumeThreshold, base.loudVolumeThreshold),
    moderateVolumeThreshold: clampPct(patch.moderateVolumeThreshold, base.moderateVolumeThreshold),
    reactionCooldownMs:
      typeof patch.reactionCooldownMs === "number" && patch.reactionCooldownMs >= 500
        ? patch.reactionCooldownMs
        : base.reactionCooldownMs,
    vfxEnabled: typeof patch.vfxEnabled === "boolean" ? patch.vfxEnabled : base.vfxEnabled,
    vfxIntensity: clamp01(patch.vfxIntensity, base.vfxIntensity),
    soundEnabled: typeof patch.soundEnabled === "boolean" ? patch.soundEnabled : base.soundEnabled,
    soundVolume: clamp01(patch.soundVolume, base.soundVolume),
    idleStagesSec: {
      contemplative:
        patch.idleStagesSec?.contemplative && patch.idleStagesSec.contemplative > 2
          ? patch.idleStagesSec.contemplative
          : base.idleStagesSec.contemplative,
      mildlyBored:
        patch.idleStagesSec?.mildlyBored && patch.idleStagesSec.mildlyBored > 5
          ? patch.idleStagesSec.mildlyBored
          : base.idleStagesSec.mildlyBored,
      sleepy:
        patch.idleStagesSec?.sleepy && patch.idleStagesSec.sleepy > 10
          ? patch.idleStagesSec.sleepy
          : base.idleStagesSec.sleepy,
      deepRest:
        patch.idleStagesSec?.deepRest && patch.idleStagesSec.deepRest > 20
          ? patch.idleStagesSec.deepRest
          : base.idleStagesSec.deepRest,
    },
  };
}
