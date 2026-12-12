/**
 * Composable 39-expression facial & gesture library for Friday.
 * Framework-independent so it can be shared between AOI Web and a future desktop companion.
 */

export type ExpressionCategory = "everyday" | "attitude" | "reaction" | "detail";

export type CharacterClipName =
  | "Idle"
  | "Greeting"
  | "Thinking"
  | "Speaking"
  | "Celebrating"
  | "Facepalm";

export type ExpressionId =
  // Everyday (9)
  | "neutral"
  | "happy"
  | "content"
  | "curious"
  | "wondering"
  | "thinking"
  | "focused"
  | "interested"
  | "sleepy"
  | "relaxed"
  // Attitude & Personality (10)
  | "annoyed"
  | "irritated"
  | "unimpressed"
  | "smug"
  | "sarcastic"
  | "suspicious"
  | "mischievous"
  | "playfully_judgmental"
  | "bored"
  | "frustrated"
  // Strong Reactions (10)
  | "surprised"
  | "shocked"
  | "excited"
  | "embarrassed"
  | "concerned"
  | "confused"
  | "relieved"
  | "disappointed"
  | "proud"
  | "celebrating"
  // Additional Expressive Details (10)
  | "side_eye"
  | "slow_blink"
  | "eye_roll"
  | "brow_raise_asymmetric"
  | "squint"
  | "head_tilt"
  | "subtle_smile"
  | "small_frown"
  | "pout"
  | "looking_away";

export interface ExpressionRecipe {
  id: ExpressionId;
  label: string;
  category: ExpressionCategory;
  /** Morph target weights keyed by `${MeshName}:${ShapeKeyName}` */
  morphs: Record<string, number>;
  /** [yaw, pitch] eye look offset in radians */
  eyeGaze?: [number, number];
  /** [pitch, yaw, roll] head pose offset in radians */
  headOffset?: [number, number, number];
  /** Optional gesture animation clip */
  clip?: CharacterClipName;
  /** Whether cheeks should show warm blush (0..1) */
  blush?: number;
}

export const EXPRESSION_LIBRARY: Record<ExpressionId, ExpressionRecipe> = {
  // ── Everyday ─────────────────────────────────────────────────────────────
  neutral: {
    id: "neutral",
    label: "Neutral",
    category: "everyday",
    morphs: { "Mouth:smile": 0.16 },
    headOffset: [0, 0, 0],
    clip: "Idle",
  },
  happy: {
    id: "happy",
    label: "Happy",
    category: "everyday",
    morphs: {
      "Eye_L:happy_arc": 0.85,
      "Eye_R:happy_arc": 0.85,
      "Mouth:smile": 0.92,
      "Brow_L:raise": 0.35,
      "Brow_R:raise": 0.35,
    },
    headOffset: [-0.04, -0.06, 0.05],
    blush: 0.65,
    clip: "Idle",
  },
  content: {
    id: "content",
    label: "Content",
    category: "everyday",
    morphs: {
      "Eye_L:happy_arc": 0.45,
      "Eye_R:happy_arc": 0.45,
      "Eye_L:half_lid": 0.2,
      "Eye_R:half_lid": 0.2,
      "Mouth:smile": 0.58,
    },
    headOffset: [0.02, 0.04, 0.04],
    blush: 0.3,
  },
  curious: {
    id: "curious",
    label: "Curious",
    category: "everyday",
    morphs: {
      "Brow_L:raise": 0.25,
      "Brow_R:raise": 0.72,
      "Brow_R:arch": 0.5,
      "Eye_L:wide": 0.3,
      "Eye_R:wide": 0.48,
      "Mouth:smile": 0.22,
    },
    eyeGaze: [0.06, 0.04],
    headOffset: [-0.04, 0.08, -0.14],
  },
  wondering: {
    id: "wondering",
    label: "Wondering",
    category: "everyday",
    morphs: {
      "Brow_L:raise": 0.52,
      "Brow_R:arch": 0.62,
      "Eye_L:wide": 0.25,
      "Mouth:pout": 0.28,
    },
    eyeGaze: [-0.14, 0.16],
    headOffset: [-0.05, -0.08, 0.14],
    clip: "Thinking",
  },
  thinking: {
    id: "thinking",
    label: "Thinking",
    category: "everyday",
    morphs: {
      "Brow_L:lower": 0.3,
      "Brow_R:raise": 0.55,
      "Eye_L:half_lid": 0.38,
      "Eye_R:squint_narrow": 0.22,
      "Mouth:pout": 0.42,
    },
    eyeGaze: [0.18, 0.14],
    headOffset: [0.06, 0.12, -0.1],
    clip: "Thinking",
  },
  focused: {
    id: "focused",
    label: "Focused",
    category: "everyday",
    morphs: {
      "Brow_L:lower": 0.42,
      "Brow_R:lower": 0.42,
      "Eye_L:squint_narrow": 0.38,
      "Eye_R:squint_narrow": 0.38,
      "Mouth:viseme_mbp": 0.25,
    },
    headOffset: [0.04, 0, 0],
  },
  interested: {
    id: "interested",
    label: "Interested",
    category: "everyday",
    morphs: {
      "Brow_L:raise": 0.45,
      "Brow_R:raise": 0.52,
      "Eye_L:wide": 0.42,
      "Eye_R:wide": 0.42,
      "Mouth:smile": 0.42,
    },
    headOffset: [-0.05, -0.05, 0.08],
  },
  sleepy: {
    id: "sleepy",
    label: "Sleepy",
    category: "everyday",
    morphs: {
      "Eye_L:half_lid": 0.85,
      "Eye_R:half_lid": 0.85,
      "Brow_L:sad": 0.35,
      "Brow_R:sad": 0.35,
      "Mouth:viseme_oo": 0.22,
    },
    headOffset: [0.14, 0, 0.08],
  },
  relaxed: {
    id: "relaxed",
    label: "Relaxed",
    category: "everyday",
    morphs: {
      "Eye_L:half_lid": 0.34,
      "Eye_R:half_lid": 0.34,
      "Eye_L:happy_arc": 0.2,
      "Eye_R:happy_arc": 0.2,
      "Mouth:smile": 0.38,
    },
    headOffset: [0.02, -0.03, 0.03],
  },

  // ── Attitude & Personality ───────────────────────────────────────────────
  annoyed: {
    id: "annoyed",
    label: "Annoyed",
    category: "attitude",
    morphs: {
      "Brow_L:furrow": 0.78,
      "Brow_R:furrow": 0.78,
      "Eye_L:angry_slant": 0.78,
      "Eye_R:angry_slant": 0.62,
      "Eye_L:squint_narrow": 0.25,
      "Eye_R:squint_narrow": 0.25,
      "Mouth:grit_annoyed": 0.68,
    },
    headOffset: [0.06, -0.06, -0.04],
  },
  irritated: {
    id: "irritated",
    label: "Irritated",
    category: "attitude",
    morphs: {
      "Brow_L:furrow": 0.92,
      "Brow_R:furrow": 0.85,
      "Eye_L:angry_slant": 0.9,
      "Eye_R:angry_slant": 0.82,
      "Mouth:frown": 0.72,
      "Mouth:grit_annoyed": 0.45,
    },
    eyeGaze: [-0.08, 0],
    headOffset: [0.08, 0.06, -0.05],
  },
  unimpressed: {
    id: "unimpressed",
    label: "Unimpressed",
    category: "attitude",
    morphs: {
      "Eye_L:half_lid": 0.74,
      "Eye_R:half_lid": 0.74,
      "Brow_L:lower": 0.42,
      "Brow_R:lower": 0.35,
      "Mouth:frown": 0.28,
    },
    eyeGaze: [0.12, -0.06],
    headOffset: [0.03, -0.08, 0.04],
  },
  smug: {
    id: "smug",
    label: "Smug",
    category: "attitude",
    morphs: {
      "Mouth:smirk_R": 0.95,
      "Eye_L:half_lid": 0.65,
      "Eye_R:half_lid": 0.25,
      "Brow_L:lower": 0.35,
      "Brow_R:raise": 0.72,
      "Brow_R:arch": 0.65,
    },
    eyeGaze: [-0.06, 0.02],
    headOffset: [-0.04, 0.12, -0.11],
  },
  sarcastic: {
    id: "sarcastic",
    label: "Sarcastic",
    category: "attitude",
    morphs: {
      "Mouth:smirk_L": 0.85,
      "Eye_L:half_lid": 0.32,
      "Eye_R:half_lid": 0.68,
      "Brow_L:raise": 0.68,
      "Brow_R:lower": 0.38,
    },
    eyeGaze: [0.2, 0.03],
    headOffset: [0.02, -0.12, 0.1],
  },
  suspicious: {
    id: "suspicious",
    label: "Suspicious",
    category: "attitude",
    morphs: {
      "Eye_L:squint_narrow": 0.72,
      "Eye_R:squint_narrow": 0.72,
      "Eye_L:half_lid": 0.42,
      "Eye_R:half_lid": 0.42,
      "Brow_L:furrow": 0.55,
      "Brow_R:lower": 0.48,
      "Mouth:smirk_L": 0.28,
    },
    eyeGaze: [0.24, 0],
    headOffset: [0.05, -0.14, -0.04],
  },
  mischievous: {
    id: "mischievous",
    label: "Mischievous",
    category: "attitude",
    morphs: {
      "Mouth:smile": 0.62,
      "Mouth:smirk_R": 0.55,
      "Brow_L:furrow": 0.35,
      "Brow_R:arch": 0.72,
      "Eye_L:happy_arc": 0.48,
      "Eye_R:happy_arc": 0.35,
      "Eye_L:half_lid": 0.25,
    },
    eyeGaze: [-0.14, 0.04],
    headOffset: [0.06, 0.1, -0.08],
    blush: 0.25,
  },
  playfully_judgmental: {
    id: "playfully_judgmental",
    label: "Playfully Judgmental",
    category: "attitude",
    morphs: {
      "Eye_L:half_lid": 0.72,
      "Eye_R:half_lid": 0.45,
      "Brow_L:lower": 0.32,
      "Brow_R:raise": 0.62,
      "Mouth:smirk_R": 0.52,
    },
    eyeGaze: [-0.2, 0.02],
    headOffset: [0.02, 0.14, -0.09],
  },
  bored: {
    id: "bored",
    label: "Bored",
    category: "attitude",
    morphs: {
      "Eye_L:half_lid": 0.8,
      "Eye_R:half_lid": 0.8,
      "Brow_L:lower": 0.22,
      "Brow_R:lower": 0.22,
      "Mouth:pout": 0.32,
    },
    eyeGaze: [0.1, -0.12],
    headOffset: [0.08, 0.08, 0.12],
  },
  frustrated: {
    id: "frustrated",
    label: "Frustrated",
    category: "attitude",
    morphs: {
      "Brow_L:furrow": 0.85,
      "Brow_R:furrow": 0.85,
      "Eye_L:angry_slant": 0.58,
      "Eye_R:angry_slant": 0.58,
      "Eye_L:squint_narrow": 0.65,
      "Eye_R:squint_narrow": 0.65,
      "Mouth:frown": 0.65,
      "Mouth:grit_annoyed": 0.5,
    },
    headOffset: [0.12, -0.05, 0],
    clip: "Facepalm",
  },

  // ── Strong Reactions ─────────────────────────────────────────────────────
  surprised: {
    id: "surprised",
    label: "Surprised",
    category: "reaction",
    morphs: {
      "Eye_L:wide": 0.85,
      "Eye_R:wide": 0.85,
      "Brow_L:raise": 0.92,
      "Brow_R:raise": 0.92,
      "Mouth:open_surprised": 0.78,
    },
    headOffset: [-0.08, 0, 0],
  },
  shocked: {
    id: "shocked",
    label: "Shocked",
    category: "reaction",
    morphs: {
      "Brow_L:raise": 1.0,
      "Brow_R:raise": 1.0,
      "Brow_L:arch": 0.75,
      "Brow_R:arch": 0.75,
      "Eye_L:wide": 1.0,
      "Eye_R:wide": 1.0,
      "Mouth:open_surprised": 1.0,
    },
    headOffset: [-0.12, 0.04, -0.04],
  },
  excited: {
    id: "excited",
    label: "Excited",
    category: "reaction",
    morphs: {
      "Mouth:smile": 0.95,
      "Mouth:viseme_aa": 0.35,
      "Brow_L:raise": 0.72,
      "Brow_R:raise": 0.72,
      "Eye_L:wide": 0.62,
      "Eye_R:wide": 0.62,
      "Eye_L:happy_arc": 0.32,
      "Eye_R:happy_arc": 0.32,
    },
    headOffset: [-0.08, 0, 0.05],
    blush: 0.75,
    clip: "Celebrating",
  },
  embarrassed: {
    id: "embarrassed",
    label: "Embarrassed",
    category: "reaction",
    morphs: {
      "Brow_L:sad": 0.65,
      "Brow_R:sad": 0.65,
      "Eye_L:concerned_tilt": 0.52,
      "Eye_R:concerned_tilt": 0.52,
      "Eye_L:half_lid": 0.32,
      "Eye_R:half_lid": 0.32,
      "Mouth:pout": 0.58,
    },
    eyeGaze: [-0.22, -0.1],
    headOffset: [0.1, 0.14, 0.08],
    blush: 1.0,
  },
  concerned: {
    id: "concerned",
    label: "Concerned",
    category: "reaction",
    morphs: {
      "Brow_L:sad": 0.78,
      "Brow_R:sad": 0.78,
      "Eye_L:concerned_tilt": 0.8,
      "Eye_R:concerned_tilt": 0.8,
      "Mouth:frown": 0.62,
    },
    headOffset: [0.05, -0.06, 0.08],
  },
  confused: {
    id: "confused",
    label: "Confused",
    category: "reaction",
    morphs: {
      "Brow_L:furrow": 0.58,
      "Brow_R:raise": 0.68,
      "Brow_R:sad": 0.35,
      "Eye_L:squint_narrow": 0.35,
      "Eye_R:wide": 0.45,
      "Eye_R:concerned_tilt": 0.35,
      "Mouth:pout": 0.38,
      "Mouth:frown": 0.32,
    },
    eyeGaze: [0.1, 0.08],
    headOffset: [0.02, 0.06, -0.18],
  },
  relieved: {
    id: "relieved",
    label: "Relieved",
    category: "reaction",
    morphs: {
      "Eye_L:happy_arc": 0.75,
      "Eye_R:happy_arc": 0.75,
      "Eye_L:half_lid": 0.45,
      "Eye_R:half_lid": 0.45,
      "Brow_L:sad": 0.35,
      "Brow_R:sad": 0.35,
      "Mouth:smile": 0.55,
    },
    headOffset: [0.06, 0, 0.04],
    blush: 0.25,
  },
  disappointed: {
    id: "disappointed",
    label: "Disappointed",
    category: "reaction",
    morphs: {
      "Brow_L:sad": 0.82,
      "Brow_R:sad": 0.82,
      "Eye_L:concerned_tilt": 0.62,
      "Eye_R:concerned_tilt": 0.62,
      "Eye_L:half_lid": 0.52,
      "Eye_R:half_lid": 0.52,
      "Mouth:frown": 0.82,
    },
    eyeGaze: [0, -0.14],
    headOffset: [0.14, 0, -0.04],
  },
  proud: {
    id: "proud",
    label: "Proud",
    category: "reaction",
    morphs: {
      "Mouth:smile": 0.82,
      "Mouth:smirk_R": 0.28,
      "Eye_L:happy_arc": 0.58,
      "Eye_R:happy_arc": 0.58,
      "Eye_L:half_lid": 0.25,
      "Eye_R:half_lid": 0.25,
      "Brow_L:raise": 0.42,
      "Brow_R:raise": 0.42,
    },
    headOffset: [-0.08, 0.06, -0.05],
    blush: 0.45,
  },
  celebrating: {
    id: "celebrating",
    label: "Celebrating",
    category: "reaction",
    morphs: {
      "Eye_L:happy_arc": 0.95,
      "Eye_R:happy_arc": 0.95,
      "Mouth:smile": 1.0,
      "Mouth:viseme_aa": 0.4,
      "Brow_L:raise": 0.68,
      "Brow_R:raise": 0.68,
    },
    headOffset: [-0.06, 0, 0.06],
    blush: 0.8,
    clip: "Celebrating",
  },

  // ── Additional Expressive Details ────────────────────────────────────────
  side_eye: {
    id: "side_eye",
    label: "Side-Eye",
    category: "detail",
    morphs: {
      "Eye_L:half_lid": 0.48,
      "Eye_R:half_lid": 0.48,
      "Brow_L:lower": 0.25,
      "Mouth:smirk_R": 0.25,
    },
    eyeGaze: [0.32, 0.0],
    headOffset: [0, -0.1, 0],
  },
  slow_blink: {
    id: "slow_blink",
    label: "Slow Blink",
    category: "detail",
    morphs: {
      "Eye_L:blink": 0.96,
      "Eye_R:blink": 0.96,
      "Mouth:smile": 0.2,
    },
    headOffset: [0.03, 0, 0],
  },
  eye_roll: {
    id: "eye_roll",
    label: "Eye Roll",
    category: "detail",
    morphs: {
      "Eye_L:half_lid": 0.45,
      "Eye_R:half_lid": 0.45,
      "Brow_L:raise": 0.35,
      "Brow_R:raise": 0.35,
      "Mouth:frown": 0.25,
    },
    eyeGaze: [0.14, 0.32],
    headOffset: [-0.06, 0.08, -0.06],
  },
  brow_raise_asymmetric: {
    id: "brow_raise_asymmetric",
    label: "Asymmetric Brow",
    category: "detail",
    morphs: {
      "Brow_L:lower": 0.32,
      "Brow_R:raise": 0.9,
      "Brow_R:arch": 0.72,
      "Eye_L:half_lid": 0.25,
      "Eye_R:wide": 0.35,
      "Mouth:smirk_R": 0.32,
    },
    headOffset: [-0.02, 0.06, -0.08],
  },
  squint: {
    id: "squint",
    label: "Squint",
    category: "detail",
    morphs: {
      "Eye_L:squint_narrow": 0.85,
      "Eye_R:squint_narrow": 0.85,
      "Brow_L:lower": 0.38,
      "Brow_R:lower": 0.38,
    },
    headOffset: [0.04, 0, 0],
  },
  head_tilt: {
    id: "head_tilt",
    label: "Head Tilt",
    category: "detail",
    morphs: {
      "Brow_R:raise": 0.32,
      "Mouth:smile": 0.28,
    },
    headOffset: [0, 0.04, -0.22],
  },
  subtle_smile: {
    id: "subtle_smile",
    label: "Subtle Smile",
    category: "detail",
    morphs: {
      "Eye_L:happy_arc": 0.26,
      "Eye_R:happy_arc": 0.26,
      "Mouth:smile": 0.42,
    },
  },
  small_frown: {
    id: "small_frown",
    label: "Small Frown",
    category: "detail",
    morphs: {
      "Eye_L:concerned_tilt": 0.28,
      "Eye_R:concerned_tilt": 0.28,
      "Mouth:frown": 0.45,
      "Brow_L:sad": 0.28,
      "Brow_R:sad": 0.28,
    },
  },
  pout: {
    id: "pout",
    label: "Pout",
    category: "detail",
    morphs: {
      "Eye_L:half_lid": 0.22,
      "Eye_R:half_lid": 0.22,
      "Mouth:pout": 0.95,
      "Brow_L:furrow": 0.32,
      "Brow_R:furrow": 0.32,
    },
    blush: 0.4,
    headOffset: [0.04, -0.1, 0.08],
  },
  looking_away: {
    id: "looking_away",
    label: "Looking Away",
    category: "detail",
    morphs: {
      "Eye_L:half_lid": 0.25,
      "Eye_R:half_lid": 0.25,
    },
    eyeGaze: [-0.32, 0.08],
    headOffset: [0.02, -0.22, 0.05],
  },
};

export const ALL_EXPRESSION_IDS = Object.keys(EXPRESSION_LIBRARY) as ExpressionId[];
