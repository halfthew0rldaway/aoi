/**
 * Layered emotion-specific animation sequences & variation library for Friday Mk-II.
 *
 * Uses professional animation principles (anticipation, controlled overshoot,
 * follow-through, subtle robotic squash/stretch, holds, and smooth recovery)
 * plus timed VFX and SFX cue markers synchronized to exact visual impact frames.
 */

import type { ExpressionId } from "./expressions";

export type VfxKind =
  | "zzz"
  | "shock_burst"
  | "sparkles"
  | "irritation"
  | "thought_dots"
  | "question_mark"
  | "exclamation"
  | "amazement_stars"
  | "check_badge"
  | "pulse_ring"
  | "highlight_flash";

export interface ActiveVfxCue {
  instanceId: string;
  kind: VfxKind;
  layer: "behind" | "front";
  durationMs: number;
  intensity: number;
  createdAtMs: number;
}

export interface SequenceSfxCue {
  /** Trigger offset in seconds from sequence start. */
  atSec: number;
  soundId: string;
  volume?: number;
  cooldownMs?: number;
}

export interface SequenceVfxCue {
  /** Trigger offset in seconds from sequence start. */
  atSec: number;
  kind: VfxKind;
  layer: "behind" | "front";
  durationMs: number;
  intensity?: number;
}

export interface SequencePoseSample {
  offsetX: number;
  offsetY: number;
  offsetZ: number;
  pitch: number;
  yaw: number;
  roll: number;
  scaleX: number;
  scaleY: number;
  morphOverlay: Record<string, number>;
}

export const NEUTRAL_SEQUENCE_SAMPLE: SequencePoseSample = {
  offsetX: 0,
  offsetY: 0,
  offsetZ: 0,
  pitch: 0,
  yaw: 0,
  roll: 0,
  scaleX: 1,
  scaleY: 1,
  morphOverlay: {},
};

export interface AnimationSequenceDef {
  id: string;
  emotionGroup: string;
  weight: number;
  durationSec: number;
  cooldownMs: number;
  vfxCues: SequenceVfxCue[];
  sfxCues: SequenceSfxCue[];
  sample: (tSec: number, durationSec: number) => SequencePoseSample;
}

const clamp01 = (v: number) => Math.max(0, Math.min(1, v));
const easeOutCubic = (x: number) => 1 - Math.pow(1 - clamp01(x), 3);
const easeInOutSine = (x: number) => -(Math.cos(Math.PI * clamp01(x)) - 1) / 2;
const bell = (t: number, start: number, peak: number, end: number): number => {
  if (t <= start || t >= end) return 0;
  if (t <= peak) return easeOutCubic((t - start) / Math.max(0.001, peak - start));
  return 1 - easeInOutSine((t - peak) / Math.max(0.001, end - peak));
};

export const ANIMATION_SEQUENCES: AnimationSequenceDef[] = [
  // ── Sleepy Variations ────────────────────────────────────────────────────
  {
    id: "sleepy_nod_off",
    emotionGroup: "sleepy",
    weight: 3.5,
    durationSec: 3.4,
    cooldownMs: 7000,
    vfxCues: [{ atSec: 0.45, kind: "zzz", layer: "front", durationMs: 2600, intensity: 0.9 }],
    sfxCues: [{ atSec: 0.25, soundId: "sleepy_yawn_soft", volume: 0.72, cooldownMs: 14000 }],
    sample: (t) => {
      // Gradual nod down -> micro catch-up -> gentle sink
      const nod1 = bell(t, 0.2, 1.35, 2.05);
      const catchUp = bell(t, 1.85, 2.15, 2.55);
      const nod2 = bell(t, 2.35, 2.95, 3.4);
      const droop = Math.max(nod1, nod2 * 0.85);
      return {
        offsetX: 0,
        offsetY: -0.065 * droop + 0.028 * catchUp,
        offsetZ: 0,
        pitch: 0.22 * droop - 0.09 * catchUp,
        yaw: 0,
        roll: 0.07 * nod1,
        scaleX: 1 + 0.02 * droop,
        scaleY: 1 - 0.025 * droop,
        morphOverlay: {
          "Eye_L:blink": clamp01(droop * 0.85),
          "Eye_R:blink": clamp01(droop * 0.85),
        },
      };
    },
  },
  {
    id: "sleepy_heavy_doze",
    emotionGroup: "sleepy",
    weight: 3.0,
    durationSec: 3.8,
    cooldownMs: 9000,
    vfxCues: [{ atSec: 0.6, kind: "zzz", layer: "front", durationMs: 2900, intensity: 1.0 }],
    sfxCues: [{ atSec: 0.55, soundId: "sleepy_zzz_drift", volume: 0.65, cooldownMs: 16000 }],
    sample: (t) => {
      const sink = bell(t, 0.15, 1.6, 3.7);
      return {
        offsetX: Math.sin(t * 0.9) * 0.015,
        offsetY: -0.078 * sink,
        offsetZ: 0,
        pitch: 0.18 * sink,
        yaw: -0.05 * sink,
        roll: 0.1 * sink,
        scaleX: 1 + 0.018 * sink,
        scaleY: 1 - 0.022 * sink,
        morphOverlay: {
          "Eye_L:blink": clamp01(sink * 0.92),
          "Eye_R:blink": clamp01(sink * 0.92),
          "Mouth:viseme_oo": clamp01(bell(t, 0.4, 1.1, 1.8) * 0.55),
        },
      };
    },
  },
  {
    id: "sleepy_mild_droop",
    emotionGroup: "sleepy",
    weight: 2.2,
    durationSec: 2.4,
    cooldownMs: 6500,
    vfxCues: [{ atSec: 0.5, kind: "zzz", layer: "front", durationMs: 1900, intensity: 0.65 }],
    sfxCues: [],
    sample: (t) => {
      const dip = bell(t, 0.1, 1.1, 2.35);
      return {
        offsetX: 0,
        offsetY: -0.042 * dip,
        offsetZ: 0,
        pitch: 0.11 * dip,
        yaw: 0,
        roll: -0.05 * dip,
        scaleX: 1,
        scaleY: 1,
        morphOverlay: {
          "Eye_L:half_lid": clamp01(dip * 0.9),
          "Eye_R:half_lid": clamp01(dip * 0.9),
        },
      };
    },
  },

  // ── Bored Variations ─────────────────────────────────────────────────────
  {
    id: "bored_sigh_drop",
    emotionGroup: "bored",
    weight: 3.2,
    durationSec: 2.6,
    cooldownMs: 8000,
    vfxCues: [{ atSec: 0.45, kind: "thought_dots", layer: "front", durationMs: 1900, intensity: 0.75 }],
    sfxCues: [{ atSec: 0.3, soundId: "bored_sigh", volume: 0.68, cooldownMs: 16000 }],
    sample: (t) => {
      const inhale = bell(t, 0.0, 0.28, 0.55);
      const exhale = bell(t, 0.35, 1.15, 2.5);
      return {
        offsetX: 0,
        offsetY: 0.032 * inhale - 0.058 * exhale,
        offsetZ: 0,
        pitch: -0.04 * inhale + 0.12 * exhale,
        yaw: 0.08 * exhale,
        roll: 0.09 * exhale,
        scaleX: 1 - 0.015 * inhale + 0.02 * exhale,
        scaleY: 1 + 0.02 * inhale - 0.025 * exhale,
        morphOverlay: {},
      };
    },
  },
  {
    id: "bored_lazy_side_eye",
    emotionGroup: "bored",
    weight: 3.0,
    durationSec: 2.5,
    cooldownMs: 7000,
    vfxCues: [],
    sfxCues: [],
    sample: (t) => {
      const drift = bell(t, 0.15, 1.25, 2.45);
      return {
        offsetX: 0.042 * drift,
        offsetY: -0.022 * drift,
        offsetZ: 0,
        pitch: 0.05 * drift,
        yaw: -0.16 * drift,
        roll: 0.12 * drift,
        scaleX: 1,
        scaleY: 1,
        morphOverlay: {},
      };
    },
  },

  // ── Shocked / Surprised Variations ───────────────────────────────────────
  {
    id: "shock_radial_recoil",
    emotionGroup: "shocked",
    weight: 4.0,
    durationSec: 1.75,
    cooldownMs: 4500,
    vfxCues: [
      { atSec: 0.07, kind: "shock_burst", layer: "behind", durationMs: 950, intensity: 1.0 },
      { atSec: 0.07, kind: "highlight_flash", layer: "behind", durationMs: 420, intensity: 0.9 },
    ],
    sfxCues: [{ atSec: 0.07, soundId: "shock_impact_soft", volume: 0.85, cooldownMs: 4500 }],
    sample: (t) => {
      // 70ms anticipation compress -> snappy upward/backward recoil -> hold -> calm recovery
      const ant = bell(t, 0.0, 0.055, 0.095);
      const pop = bell(t, 0.065, 0.20, 1.65);
      const shiver = t > 0.14 && t < 0.55 ? Math.sin(t * 46) * 0.014 * (1 - (t - 0.14) / 0.41) : 0;
      return {
        offsetX: shiver,
        offsetY: -0.032 * ant + 0.115 * pop,
        offsetZ: -0.14 * pop,
        pitch: 0.05 * ant - 0.16 * pop,
        yaw: 0,
        roll: shiver * 1.8,
        scaleX: 1 + 0.04 * ant - 0.045 * pop,
        scaleY: 1 - 0.045 * ant + 0.065 * pop,
        morphOverlay: {
          "Eye_L:wide": clamp01(pop * 1.0),
          "Eye_R:wide": clamp01(pop * 1.0),
        },
      };
    },
  },
  {
    id: "surprise_mild_pop",
    emotionGroup: "surprised",
    weight: 3.5,
    durationSec: 1.35,
    cooldownMs: 3500,
    vfxCues: [
      { atSec: 0.06, kind: "pulse_ring", layer: "behind", durationMs: 760, intensity: 0.85 },
      { atSec: 0.06, kind: "exclamation", layer: "front", durationMs: 950, intensity: 0.9 },
    ],
    sfxCues: [{ atSec: 0.06, soundId: "surprise_pop", volume: 0.78, cooldownMs: 3500 }],
    sample: (t) => {
      const pop = bell(t, 0.04, 0.18, 1.25);
      return {
        offsetX: 0,
        offsetY: 0.075 * pop,
        offsetZ: -0.07 * pop,
        pitch: -0.1 * pop,
        yaw: 0,
        roll: -0.04 * pop,
        scaleX: 1 - 0.025 * pop,
        scaleY: 1 + 0.045 * pop,
        morphOverlay: {
          "Eye_L:wide": clamp01(pop * 0.85),
          "Eye_R:wide": clamp01(pop * 0.85),
        },
      };
    },
  },

  // ── Annoyed / Irritated Variations ───────────────────────────────────────
  {
    id: "annoyed_sharp_side_eye",
    emotionGroup: "annoyed",
    weight: 3.6,
    durationSec: 1.9,
    cooldownMs: 6500,
    vfxCues: [{ atSec: 0.16, kind: "irritation", layer: "front", durationMs: 1150, intensity: 0.9 }],
    sfxCues: [{ atSec: 0.14, soundId: "annoyed_grumble", volume: 0.76, cooldownMs: 8000 }],
    sample: (t) => {
      const snap = bell(t, 0.08, 0.28, 1.85);
      const jitter = t > 0.15 && t < 0.45 ? Math.sin(t * 38) * 0.012 : 0;
      return {
        offsetX: -0.035 * snap + jitter,
        offsetY: -0.022 * snap,
        offsetZ: -0.04 * snap,
        pitch: 0.08 * snap,
        yaw: -0.15 * snap,
        roll: -0.09 * snap,
        scaleX: 1 + 0.025 * snap,
        scaleY: 1 - 0.025 * snap,
        morphOverlay: {},
      };
    },
  },
  {
    id: "annoyed_judging_tilt",
    emotionGroup: "annoyed",
    weight: 2.8,
    durationSec: 2.1,
    cooldownMs: 6500,
    vfxCues: [{ atSec: 0.22, kind: "irritation", layer: "front", durationMs: 1000, intensity: 0.7 }],
    sfxCues: [],
    sample: (t) => {
      const hold = bell(t, 0.12, 0.45, 2.05);
      return {
        offsetX: 0.028 * hold,
        offsetY: -0.015 * hold,
        offsetZ: -0.05 * hold,
        pitch: 0.06 * hold,
        yaw: 0.14 * hold,
        roll: 0.11 * hold,
        scaleX: 1,
        scaleY: 1,
        morphOverlay: {},
      };
    },
  },

  // ── Unimpressed / Sarcastic ──────────────────────────────────────────────
  {
    id: "unimpressed_long_blink",
    emotionGroup: "unimpressed",
    weight: 3.5,
    durationSec: 2.2,
    cooldownMs: 6500,
    vfxCues: [],
    sfxCues: [],
    sample: (t) => {
      // Delayed deadpan slow blink + slight backward float
      const blink = bell(t, 0.35, 0.85, 1.35);
      const lean = bell(t, 0.15, 0.9, 2.15);
      return {
        offsetX: 0,
        offsetY: -0.018 * lean,
        offsetZ: -0.055 * lean,
        pitch: 0.04 * lean,
        yaw: -0.1 * lean,
        roll: 0.06 * lean,
        scaleX: 1,
        scaleY: 1,
        morphOverlay: {
          "Eye_L:blink": clamp01(blink * 0.9),
          "Eye_R:blink": clamp01(blink * 0.9),
        },
      };
    },
  },

  // ── Excited / Happy / Celebrating ────────────────────────────────────────
  {
    id: "excited_energetic_bounce",
    emotionGroup: "excited",
    weight: 3.8,
    durationSec: 1.6,
    cooldownMs: 4500,
    vfxCues: [
      { atSec: 0.08, kind: "sparkles", layer: "front", durationMs: 1350, intensity: 1.0 },
      { atSec: 0.08, kind: "pulse_ring", layer: "behind", durationMs: 800, intensity: 0.7 },
    ],
    sfxCues: [{ atSec: 0.08, soundId: "excited_celebration", volume: 0.78, cooldownMs: 5500 }],
    sample: (t) => {
      const b1 = bell(t, 0.05, 0.24, 0.56);
      const b2 = bell(t, 0.48, 0.68, 1.05);
      const bounce = Math.max(b1, b2 * 0.75);
      return {
        offsetX: Math.sin(t * 9.5) * 0.025 * bounce,
        offsetY: 0.105 * bounce,
        offsetZ: 0.03 * bounce,
        pitch: -0.08 * bounce,
        yaw: Math.sin(t * 8.5) * 0.1 * bounce,
        roll: Math.sin(t * 9.5) * 0.09 * bounce,
        scaleX: 1 - 0.035 * bounce,
        scaleY: 1 + 0.05 * bounce,
        morphOverlay: {},
      };
    },
  },
  {
    id: "happy_warm_sparkle",
    emotionGroup: "happy",
    weight: 3.2,
    durationSec: 1.45,
    cooldownMs: 5000,
    vfxCues: [{ atSec: 0.1, kind: "sparkles", layer: "front", durationMs: 1200, intensity: 0.75 }],
    sfxCues: [{ atSec: 0.1, soundId: "happy_sparkle", volume: 0.65, cooldownMs: 7000 }],
    sample: (t) => {
      const lift = bell(t, 0.06, 0.36, 1.35);
      return {
        offsetX: 0,
        offsetY: 0.055 * lift,
        offsetZ: 0,
        pitch: -0.05 * lift,
        yaw: 0,
        roll: Math.sin(t * 5.2) * 0.06 * lift,
        scaleX: 1,
        scaleY: 1 + 0.025 * lift,
        morphOverlay: {},
      };
    },
  },

  // ── Curious / Thinking / Confused ────────────────────────────────────────
  {
    id: "curious_head_tilt",
    emotionGroup: "curious",
    weight: 3.2,
    durationSec: 1.6,
    cooldownMs: 5500,
    vfxCues: [{ atSec: 0.14, kind: "pulse_ring", layer: "behind", durationMs: 720, intensity: 0.5 }],
    sfxCues: [{ atSec: 0.12, soundId: "confused_tilt", volume: 0.58, cooldownMs: 9000 }],
    sample: (t) => {
      const tilt = bell(t, 0.05, 0.36, 1.55);
      return {
        offsetX: 0.024 * tilt,
        offsetY: 0.025 * tilt,
        offsetZ: 0.04 * tilt,
        pitch: -0.04 * tilt,
        yaw: 0.08 * tilt,
        roll: -0.15 * tilt,
        scaleX: 1,
        scaleY: 1,
        morphOverlay: {},
      };
    },
  },
  {
    id: "thinking_contemplative_pulse",
    emotionGroup: "thinking",
    weight: 3.0,
    durationSec: 2.2,
    cooldownMs: 8500,
    vfxCues: [{ atSec: 0.25, kind: "thought_dots", layer: "front", durationMs: 1700, intensity: 0.8 }],
    sfxCues: [{ atSec: 0.12, soundId: "thinking_pulse", volume: 0.55, cooldownMs: 12000 }],
    sample: (t) => {
      const sway = bell(t, 0.1, 0.8, 2.1);
      return {
        offsetX: 0,
        offsetY: 0.022 * sway,
        offsetZ: 0,
        pitch: -0.05 * sway,
        yaw: 0.12 * sway,
        roll: -0.08 * sway,
        scaleX: 1,
        scaleY: 1,
        morphOverlay: {},
      };
    },
  },
  {
    id: "confused_asymmetric_tilt",
    emotionGroup: "confused",
    weight: 3.2,
    durationSec: 1.7,
    cooldownMs: 6000,
    vfxCues: [{ atSec: 0.14, kind: "question_mark", layer: "front", durationMs: 1350, intensity: 0.9 }],
    sfxCues: [{ atSec: 0.12, soundId: "confused_tilt", volume: 0.68, cooldownMs: 7000 }],
    sample: (t) => {
      const tilt = bell(t, 0.06, 0.38, 1.65);
      return {
        offsetX: -0.02 * tilt,
        offsetY: 0.015 * tilt,
        offsetZ: 0,
        pitch: 0.03 * tilt,
        yaw: -0.07 * tilt,
        roll: 0.18 * tilt,
        scaleX: 1,
        scaleY: 1,
        morphOverlay: {},
      };
    },
  },

  // ── Concerned / Frustrated ───────────────────────────────────────────────
  {
    id: "concerned_gentle_dip",
    emotionGroup: "concerned",
    weight: 3.2,
    durationSec: 1.8,
    cooldownMs: 6000,
    vfxCues: [],
    sfxCues: [{ atSec: 0.12, soundId: "error_gentle", volume: 0.68, cooldownMs: 8000 }],
    sample: (t) => {
      const dip = bell(t, 0.08, 0.45, 1.75);
      return {
        offsetX: 0,
        offsetY: -0.048 * dip,
        offsetZ: -0.035 * dip,
        pitch: 0.1 * dip,
        yaw: 0,
        roll: 0.06 * dip,
        scaleX: 1,
        scaleY: 1 - 0.02 * dip,
        morphOverlay: {},
      };
    },
  },

  // ── Greeting ─────────────────────────────────────────────────────────────
  {
    id: "greeting_warm_nod",
    emotionGroup: "greeting",
    weight: 3.5,
    durationSec: 1.5,
    cooldownMs: 10000,
    vfxCues: [
      { atSec: 0.12, kind: "sparkles", layer: "front", durationMs: 1100, intensity: 0.7 },
      { atSec: 0.1, kind: "pulse_ring", layer: "behind", durationMs: 700, intensity: 0.6 },
    ],
    sfxCues: [{ atSec: 0.1, soundId: "greeting_chime", volume: 0.72, cooldownMs: 12000 }],
    sample: (t) => {
      const lift = bell(t, 0.04, 0.28, 1.35);
      const nod = bell(t, 0.25, 0.52, 0.85);
      return {
        offsetX: 0,
        offsetY: 0.065 * lift,
        offsetZ: 0.03 * lift,
        pitch: 0.11 * nod - 0.05 * lift,
        yaw: 0,
        roll: -0.08 * lift,
        scaleX: 1,
        scaleY: 1 + 0.03 * lift,
        morphOverlay: {},
      };
    },
  },

  // ── Composable Conversational Answer-Delivery Gestures ───────────────────
  {
    id: "convo_welcoming_open",
    emotionGroup: "speaking",
    weight: 3.5,
    durationSec: 1.35,
    cooldownMs: 3000,
    vfxCues: [{ atSec: 0.08, kind: "pulse_ring", layer: "behind", durationMs: 680, intensity: 0.55 }],
    sfxCues: [{ atSec: 0.08, soundId: "confirm_soft", volume: 0.52, cooldownMs: 7000 }],
    sample: (t) => {
      const open = bell(t, 0.04, 0.28, 1.25);
      const nod = bell(t, 0.2, 0.48, 0.82);
      return {
        offsetX: 0,
        offsetY: 0.048 * open,
        offsetZ: 0.045 * open,
        pitch: 0.09 * nod - 0.04 * open,
        yaw: 0,
        roll: -0.06 * open,
        scaleX: 1,
        scaleY: 1 + 0.022 * open,
        morphOverlay: {},
      };
    },
  },
  {
    id: "convo_small_nod",
    emotionGroup: "speaking",
    weight: 3.5,
    durationSec: 1.05,
    cooldownMs: 2200,
    vfxCues: [],
    sfxCues: [],
    sample: (t) => {
      const nod = bell(t, 0.06, 0.34, 0.96);
      return {
        offsetX: 0,
        offsetY: -0.022 * nod,
        offsetZ: 0.02 * nod,
        pitch: 0.13 * nod,
        yaw: 0,
        roll: -0.03 * nod,
        scaleX: 1,
        scaleY: 1,
        morphOverlay: {},
      };
    },
  },
  {
    id: "convo_double_nod",
    emotionGroup: "speaking",
    weight: 3.0,
    durationSec: 1.45,
    cooldownMs: 3200,
    vfxCues: [],
    sfxCues: [],
    sample: (t) => {
      const n1 = bell(t, 0.05, 0.28, 0.62);
      const n2 = bell(t, 0.58, 0.84, 1.32);
      const nod = Math.max(n1, n2 * 0.85);
      return {
        offsetX: 0,
        offsetY: -0.024 * nod,
        offsetZ: 0.025 * nod,
        pitch: 0.125 * nod,
        yaw: 0.03 * n2,
        roll: 0.04 * n1 - 0.04 * n2,
        scaleX: 1,
        scaleY: 1,
        morphOverlay: {},
      };
    },
  },
  {
    id: "convo_explanatory_tilt",
    emotionGroup: "speaking",
    weight: 3.2,
    durationSec: 1.65,
    cooldownMs: 3200,
    vfxCues: [],
    sfxCues: [],
    sample: (t) => {
      const lean = bell(t, 0.08, 0.45, 1.58);
      return {
        offsetX: 0.028 * lean,
        offsetY: 0.024 * lean,
        offsetZ: 0.04 * lean,
        pitch: -0.04 * lean,
        yaw: 0.09 * lean,
        roll: -0.12 * lean,
        scaleX: 1,
        scaleY: 1,
        morphOverlay: {},
      };
    },
  },
  {
    id: "convo_emphasis_lift",
    emotionGroup: "speaking",
    weight: 2.8,
    durationSec: 1.3,
    cooldownMs: 4200,
    vfxCues: [{ atSec: 0.1, kind: "pulse_ring", layer: "behind", durationMs: 650, intensity: 0.6 }],
    sfxCues: [],
    sample: (t) => {
      const lift = bell(t, 0.05, 0.26, 1.2);
      return {
        offsetX: 0,
        offsetY: 0.058 * lift,
        offsetZ: 0.05 * lift,
        pitch: -0.09 * lift,
        yaw: 0,
        roll: 0.05 * lift,
        scaleX: 1 - 0.015 * lift,
        scaleY: 1 + 0.03 * lift,
        morphOverlay: {
          "Eye_L:wide": clamp01(lift * 0.42),
          "Eye_R:wide": clamp01(lift * 0.42),
        },
      };
    },
  },
  {
    id: "convo_shrug_tilt",
    emotionGroup: "speaking",
    weight: 2.4,
    durationSec: 1.5,
    cooldownMs: 3800,
    vfxCues: [],
    sfxCues: [],
    sample: (t) => {
      const shrug = bell(t, 0.08, 0.42, 1.42);
      return {
        offsetX: -0.02 * shrug,
        offsetY: 0.038 * shrug,
        offsetZ: -0.02 * shrug,
        pitch: -0.03 * shrug,
        yaw: -0.08 * shrug,
        roll: 0.16 * shrug,
        scaleX: 1 + 0.02 * shrug,
        scaleY: 1 - 0.018 * shrug,
        morphOverlay: {},
      };
    },
  },
  {
    id: "convo_finish_nod",
    emotionGroup: "speaking",
    weight: 3.5,
    durationSec: 1.4,
    cooldownMs: 3500,
    vfxCues: [{ atSec: 0.12, kind: "check_badge", layer: "front", durationMs: 1050, intensity: 0.75 }],
    sfxCues: [{ atSec: 0.12, soundId: "success_bloom", volume: 0.56, cooldownMs: 8000 }],
    sample: (t) => {
      const nod = bell(t, 0.06, 0.34, 0.86);
      const settle = bell(t, 0.5, 0.9, 1.35);
      return {
        offsetX: 0,
        offsetY: 0.03 * settle - 0.02 * nod,
        offsetZ: 0.03 * nod,
        pitch: 0.11 * nod - 0.03 * settle,
        yaw: 0,
        roll: -0.05 * settle,
        scaleX: 1,
        scaleY: 1,
        morphOverlay: {},
      };
    },
  },

  // ── Amazement & Waking-Up Sequences ──────────────────────────────────────
  {
    id: "amazed_discovery_burst",
    emotionGroup: "excited",
    weight: 3.6,
    durationSec: 1.85,
    cooldownMs: 4200,
    vfxCues: [
      { atSec: 0.08, kind: "amazement_stars", layer: "front", durationMs: 1450, intensity: 1.0 },
      { atSec: 0.08, kind: "pulse_ring", layer: "behind", durationMs: 900, intensity: 0.8 },
    ],
    sfxCues: [{ atSec: 0.08, soundId: "excited_celebration", volume: 0.72, cooldownMs: 5500 }],
    sample: (t) => {
      const lift = bell(t, 0.05, 0.32, 1.72);
      const shimmer = Math.sin(t * 7.5) * 0.05 * lift;
      return {
        offsetX: 0,
        offsetY: 0.095 * lift,
        offsetZ: 0.05 * lift,
        pitch: -0.1 * lift,
        yaw: shimmer,
        roll: shimmer * 1.2,
        scaleX: 1 - 0.025 * lift,
        scaleY: 1 + 0.045 * lift,
        morphOverlay: {
          "Eye_L:wide": clamp01(lift * 0.85),
          "Eye_R:wide": clamp01(lift * 0.85),
        },
      };
    },
  },
  {
    id: "sleepy_gentle_wake",
    emotionGroup: "greeting",
    weight: 2.5,
    durationSec: 1.2,
    cooldownMs: 4000,
    vfxCues: [{ atSec: 0.1, kind: "pulse_ring", layer: "behind", durationMs: 620, intensity: 0.55 }],
    sfxCues: [{ atSec: 0.1, soundId: "confirm_soft", volume: 0.52, cooldownMs: 6000 }],
    sample: (t) => {
      const rise = bell(t, 0.04, 0.35, 1.15);
      const blink = bell(t, 0.1, 0.25, 0.42);
      return {
        offsetX: 0,
        offsetY: 0.055 * rise,
        offsetZ: 0.02 * rise,
        pitch: -0.09 * rise,
        yaw: 0,
        roll: -0.06 * rise,
        scaleX: 1,
        scaleY: 1 + 0.025 * rise,
        morphOverlay: {
          "Eye_L:blink": clamp01(blink * 0.8),
          "Eye_R:blink": clamp01(blink * 0.8),
        },
      };
    },
  },
  {
    id: "sleepy_startled_awake",
    emotionGroup: "surprised",
    weight: 2.4,
    durationSec: 1.25,
    cooldownMs: 4000,
    vfxCues: [{ atSec: 0.05, kind: "exclamation", layer: "front", durationMs: 850, intensity: 0.85 }],
    sfxCues: [{ atSec: 0.05, soundId: "surprise_pop", volume: 0.68, cooldownMs: 4500 }],
    sample: (t) => {
      const jump = bell(t, 0.03, 0.18, 1.15);
      return {
        offsetX: 0,
        offsetY: 0.085 * jump,
        offsetZ: -0.05 * jump,
        pitch: -0.12 * jump,
        yaw: 0,
        roll: 0.07 * jump,
        scaleX: 1 - 0.025 * jump,
        scaleY: 1 + 0.045 * jump,
        morphOverlay: {
          "Eye_L:wide": clamp01(jump * 0.9),
          "Eye_R:wide": clamp01(jump * 0.9),
        },
      };
    },
  },
];

export function mapExpressionToEmotionGroup(expression: ExpressionId, state: string): string | null {
  if (state === "greeting") return "greeting";
  if (state === "celebrating" || expression === "celebrating" || expression === "excited") return "excited";
  if (expression === "shocked") return "shocked";
  if (expression === "surprised") return "surprised";
  if (expression === "sleepy" || expression === "slow_blink") return "sleepy";
  if (expression === "bored") return "bored";
  if (expression === "annoyed" || expression === "irritated" || expression === "frustrated") return "annoyed";
  if (expression === "unimpressed" || expression === "sarcastic" || expression === "playfully_judgmental") {
    return "unimpressed";
  }
  if (expression === "happy" || expression === "proud") return "happy";
  if (expression === "confused") return "confused";
  if (expression === "thinking" || expression === "wondering") return "thinking";
  if (expression === "curious" || expression === "head_tilt") return "curious";
  if (expression === "concerned" || expression === "disappointed") return "concerned";
  return null;
}

export function selectSequenceVariation(
  emotionGroup: string,
  lastByGroup: Map<string, string>,
  cooldownUntil: Map<string, number>,
  nowMs: number,
  rng: () => number,
): AnimationSequenceDef | null {
  const matching = ANIMATION_SEQUENCES.filter(
    (s) => s.emotionGroup === emotionGroup && (cooldownUntil.get(s.id) ?? 0) <= nowMs,
  );
  if (matching.length === 0) return null;
  const lastId = lastByGroup.get(emotionGroup);
  const pool = matching.length > 1 && lastId ? matching.filter((s) => s.id !== lastId) : matching;
  const total = pool.reduce((sum, s) => sum + s.weight, 0);
  let r = rng() * total;
  for (const seq of pool) {
    r -= seq.weight;
    if (r <= 0) return seq;
  }
  return pool[pool.length - 1];
}
