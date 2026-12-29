import type { DesktopSettings } from "../types";

export type FridaySfxId =
  | "greeting_chime"
  | "confirm_soft"
  | "servo_gesture"
  | "happy_sparkle"
  | "thinking_pulse"
  | "surprise_pop"
  | "annoyed_grumble"
  | "bored_sigh"
  | "sleepy_yawn_soft"
  | "success_bloom"
  | "excited_celebration"
  | "error_gentle";

export type SoundCategory =
  | "ui"
  | "mascot"
  | "notifications"
  | "water"
  | "prayer"
  | "todo"
  | "focus"
  | "media";

export type SoundEventId =
  | "island.expand"
  | "island.collapse"
  | "island.tab_switch"
  | "island.pin"
  | "island.unpin"
  | "ui.click"
  | "water.intake"
  | "water.goal"
  | "water.reminder"
  | "prayer.upcoming"
  | "prayer.time"
  | "todo.add"
  | "todo.complete"
  | "todo.delete"
  | "focus.start"
  | "focus.complete"
  | "media.track_change"
  | "mascot.detach"
  | "mascot.dock"
  | "mascot.happy"
  | "mascot.thinking"
  | "mascot.error"
  | "voice.wake"
  | "voice.ack"
  | "voice.cancel"
  | "voice.error";

export interface SoundSpec {
  id: SoundEventId;
  category: SoundCategory;
  priority: "high" | "normal" | "low";
  gain: number;
  cooldownMs: number;
  /** Either a bundled Friday .ogg asset OR a subtle zero-latency WebAudio procedural synth */
  asset?: FridaySfxId;
  synth?:
    | "open"
    | "close"
    | "tick"
    | "pin"
    | "unpin"
    | "water_drop"
    | "prayer_chime"
    | "todo_done"
    | "focus_start"
    | "voice_wake"
    | "voice_ack"
    | "voice_cancel"
    | "voice_error";
}

export const SOUND_CATALOG: Record<SoundEventId, SoundSpec> = {
  "island.expand": { id: "island.expand", category: "ui", priority: "low", gain: 0.42, cooldownMs: 320, synth: "open" },
  "island.collapse": { id: "island.collapse", category: "ui", priority: "low", gain: 0.34, cooldownMs: 320, synth: "close" },
  "island.tab_switch": { id: "island.tab_switch", category: "ui", priority: "low", gain: 0.32, cooldownMs: 110, synth: "tick" },
  "island.pin": { id: "island.pin", category: "ui", priority: "normal", gain: 0.48, cooldownMs: 250, synth: "pin" },
  "island.unpin": { id: "island.unpin", category: "ui", priority: "normal", gain: 0.42, cooldownMs: 250, synth: "unpin" },
  "ui.click": { id: "ui.click", category: "ui", priority: "low", gain: 0.28, cooldownMs: 90, synth: "tick" },
  "water.intake": { id: "water.intake", category: "water", priority: "normal", gain: 0.6, cooldownMs: 220, synth: "water_drop" },
  "water.goal": { id: "water.goal", category: "water", priority: "high", gain: 0.85, cooldownMs: 3000, asset: "success_bloom" },
  "water.reminder": { id: "water.reminder", category: "water", priority: "normal", gain: 0.55, cooldownMs: 5000, synth: "water_drop" },
  "prayer.upcoming": { id: "prayer.upcoming", category: "prayer", priority: "normal", gain: 0.55, cooldownMs: 5000, synth: "prayer_chime" },
  "prayer.time": { id: "prayer.time", category: "prayer", priority: "high", gain: 0.72, cooldownMs: 5000, asset: "greeting_chime" },
  "todo.add": { id: "todo.add", category: "todo", priority: "normal", gain: 0.42, cooldownMs: 200, synth: "pin" },
  "todo.complete": { id: "todo.complete", category: "todo", priority: "normal", gain: 0.58, cooldownMs: 180, synth: "todo_done" },
  "todo.delete": { id: "todo.delete", category: "todo", priority: "low", gain: 0.32, cooldownMs: 180, synth: "unpin" },
  "focus.start": { id: "focus.start", category: "focus", priority: "normal", gain: 0.55, cooldownMs: 400, synth: "focus_start" },
  "focus.complete": { id: "focus.complete", category: "focus", priority: "high", gain: 0.85, cooldownMs: 3000, asset: "success_bloom" },
  "media.track_change": { id: "media.track_change", category: "media", priority: "low", gain: 0.28, cooldownMs: 1800, synth: "tick" },
  "mascot.detach": { id: "mascot.detach", category: "mascot", priority: "normal", gain: 0.7, cooldownMs: 700, asset: "servo_gesture" },
  "mascot.dock": { id: "mascot.dock", category: "mascot", priority: "normal", gain: 0.65, cooldownMs: 700, asset: "confirm_soft" },
  "mascot.happy": { id: "mascot.happy", category: "mascot", priority: "normal", gain: 0.65, cooldownMs: 1400, asset: "happy_sparkle" },
  "mascot.thinking": { id: "mascot.thinking", category: "mascot", priority: "low", gain: 0.5, cooldownMs: 1600, asset: "thinking_pulse" },
  "mascot.error": { id: "mascot.error", category: "notifications", priority: "high", gain: 0.7, cooldownMs: 1400, asset: "error_gentle" },
  "voice.wake": { id: "voice.wake", category: "ui", priority: "high", gain: 0.48, cooldownMs: 320, synth: "voice_wake" },
  "voice.ack": { id: "voice.ack", category: "ui", priority: "normal", gain: 0.34, cooldownMs: 280, synth: "voice_ack" },
  "voice.cancel": { id: "voice.cancel", category: "ui", priority: "high", gain: 0.40, cooldownMs: 260, synth: "voice_cancel" },
  "voice.error": { id: "voice.error", category: "notifications", priority: "normal", gain: 0.42, cooldownMs: 900, synth: "voice_error" },
};

const PRIORITY_VAL = { high: 3, normal: 2, low: 1 } as const;

export function isCategoryEnabled(category: SoundCategory, settings: Partial<DesktopSettings>): boolean {
  if (settings.soundEnabled === false) return false;
  switch (category) {
    case "ui":
      return settings.soundUi !== false;
    case "mascot":
      return settings.soundMascot !== false;
    case "notifications":
      return settings.soundNotifications !== false;
    case "water":
      return settings.soundWater !== false;
    case "prayer":
      return settings.soundPrayer !== false;
    case "todo":
      return settings.soundTodo !== false;
    case "focus":
      return settings.soundFocus !== false;
    case "media":
      return settings.soundMedia === true;
    default:
      return true;
  }
}

export class SoundManager {
  private lastPlayed = new Map<string, number>();
  private lastGlobalPlayMs = 0;
  private lastGlobalPriority: "high" | "normal" | "low" = "low";
  private audioCache = new Map<FridaySfxId, HTMLAudioElement>();
  private ctx: AudioContext | null = null;
  private variationStep = 0;

  /** Determine if an event should play under cooldown, category, and burst-suppression policies. */
  shouldPlay(
    eventId: SoundEventId,
    settings: Partial<DesktopSettings>,
    nowMs = typeof performance !== "undefined" ? performance.now() : Date.now(),
    ignoreCategory = false,
  ): boolean {
    const spec = SOUND_CATALOG[eventId];
    if (!spec) return false;
    if (!ignoreCategory && !isCategoryEnabled(spec.category, settings)) return false;

    const prev = this.lastPlayed.get(eventId) ?? -Infinity;
    if (nowMs - prev < spec.cooldownMs) return false;

    // Burst suppression: within 85ms, block lower/equal priority events so rapid bursts stay clean
    if (nowMs - this.lastGlobalPlayMs < 85 && PRIORITY_VAL[spec.priority] <= PRIORITY_VAL[this.lastGlobalPriority]) {
      return false;
    }

    this.lastPlayed.set(eventId, nowMs);
    this.lastGlobalPlayMs = nowMs;
    this.lastGlobalPriority = spec.priority;
    return true;
  }

  playEvent(eventId: SoundEventId, settings: Partial<DesktopSettings>, preview = false): boolean {
    if (typeof window === "undefined") return false;
    if (!preview && !this.shouldPlay(eventId, settings)) return false;

    const spec = SOUND_CATALOG[eventId];
    if (!spec) return false;
    const masterVol = Math.max(0, Math.min(1, settings.soundVolume ?? 0.36));
    const gain = Math.max(0.02, Math.min(1, masterVol * spec.gain));

    if (spec.asset) {
      this.playAsset(spec.asset, gain);
      return true;
    }
    if (spec.synth) {
      this.playSynth(spec.synth, gain);
      return true;
    }
    return false;
  }

  private playAsset(id: FridaySfxId, volume: number): void {
    try {
      let audio = this.audioCache.get(id);
      if (!audio) {
        audio = new Audio(`/sfx/${id}.ogg`);
        audio.preload = "auto";
        this.audioCache.set(id, audio);
      }
      audio.currentTime = 0;
      audio.volume = volume;
      void audio.play().catch(() => {});
    } catch {
      // Ignore audio device or autoplay errors
    }
  }

  private getAudioContext(): AudioContext | null {
    try {
      if (!this.ctx) {
        const Ctor = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
        if (!Ctor) return null;
        this.ctx = new Ctor();
      }
      if (this.ctx.state === "suspended") {
        void this.ctx.resume().catch(() => {});
      }
      return this.ctx;
    } catch {
      return null;
    }
  }

  private playSynth(kind: NonNullable<SoundSpec["synth"]>, gainLevel: number): void {
    const ctx = this.getAudioContext();
    if (!ctx) return;

    const now = ctx.currentTime;
    // Controlled subtle pitch variation (±2%) for repeated interactions
    this.variationStep = (this.variationStep + 1) % 3;
    const pitchMod = 1 + (this.variationStep - 1) * 0.018;

    const tone = (
      freqStart: number,
      freqEnd: number,
      dur: number,
      type: OscillatorType = "sine",
      delay = 0,
      volMul = 1,
    ) => {
      const osc = ctx.createOscillator();
      const g = ctx.createGain();
      osc.type = type;
      osc.frequency.setValueAtTime(freqStart * pitchMod, now + delay);
      if (freqEnd !== freqStart) {
        osc.frequency.exponentialRampToValueAtTime(Math.max(40, freqEnd * pitchMod), now + delay + dur);
      }
      g.gain.setValueAtTime(0.0001, now + delay);
      g.gain.linearRampToValueAtTime(gainLevel * volMul * 0.35, now + delay + 0.012);
      g.gain.exponentialRampToValueAtTime(0.0001, now + delay + dur);
      osc.connect(g);
      g.connect(ctx.destination);
      osc.start(now + delay);
      osc.stop(now + delay + dur + 0.02);
    };

    switch (kind) {
      case "open":
        tone(340, 520, 0.11, "sine", 0, 0.7);
        tone(680, 780, 0.09, "triangle", 0.03, 0.35);
        break;
      case "close":
        tone(460, 290, 0.1, "sine", 0, 0.65);
        break;
      case "tick":
        tone(820, 620, 0.045, "triangle", 0, 0.55);
        break;
      case "pin":
        tone(520, 760, 0.08, "sine", 0, 0.7);
        break;
      case "unpin":
        tone(640, 440, 0.08, "sine", 0, 0.65);
        break;
      case "water_drop":
        // Clean resonant liquid droplet blip
        tone(420, 980, 0.095, "sine", 0, 0.85);
        tone(760, 1180, 0.06, "sine", 0.055, 0.4);
        break;
      case "prayer_chime":
        // Calm warm fifth interval chime
        tone(440, 440, 0.32, "sine", 0, 0.65);
        tone(659.25, 659.25, 0.38, "sine", 0.11, 0.5);
        break;
      case "todo_done":
        tone(523.25, 523.25, 0.08, "sine", 0, 0.7);
        tone(783.99, 783.99, 0.14, "sine", 0.065, 0.75);
        break;
      case "focus_start":
        tone(392, 587.33, 0.16, "sine", 0, 0.7);
        break;
      case "voice_wake":
        // Crisp warm rising earcon (< 120ms) — faster than remote TTS "On it."
        tone(523.25, 587.33, 0.065, "sine", 0, 0.7);
        tone(783.99, 880, 0.095, "sine", 0.048, 0.55);
        break;
      case "voice_ack":
        tone(659.25, 783.99, 0.05, "triangle", 0, 0.45);
        break;
      case "voice_cancel":
        tone(460, 260, 0.09, "sine", 0, 0.65);
        break;
      case "voice_error":
        tone(290, 230, 0.075, "triangle", 0, 0.55);
        tone(230, 190, 0.09, "triangle", 0.075, 0.45);
        break;
    }
  }
}

export const soundManager = new SoundManager();

/** Backwards-compatible wrapper for existing Friday .ogg SFX calls. */
export function playFridaySfx(
  id: FridaySfxId,
  enabled: boolean,
  volume: number,
  cooldownMs = 1400,
): void {
  if (!enabled || typeof window === "undefined") return;
  const eventMap: Partial<Record<FridaySfxId, SoundEventId>> = {
    servo_gesture: "mascot.detach",
    confirm_soft: "mascot.dock",
    happy_sparkle: "mascot.happy",
    thinking_pulse: "mascot.thinking",
    success_bloom: "water.goal",
    error_gentle: "mascot.error",
    greeting_chime: "prayer.time",
  };
  const mapped = eventMap[id];
  if (mapped) {
    soundManager.playEvent(mapped, { soundEnabled: enabled, soundVolume: volume });
    return;
  }
  const now = performance.now();
  const key = `legacy:${id}`;
  const prev = legacyCooldowns.get(key) ?? 0;
  if (now - prev < cooldownMs) return;
  legacyCooldowns.set(key, now);
  try {
    const audio = new Audio(`/sfx/${id}.ogg`);
    audio.volume = Math.max(0, Math.min(1, volume));
    void audio.play().catch(() => {});
  } catch {}
}

const legacyCooldowns = new Map<string, number>();
