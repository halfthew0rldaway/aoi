/**
 * Synchronized, autoplay-safe sound effect engine for Friday Mk-II.
 *
 * Loads asset metadata from `/character/sfx/manifest.json`, enforces per-sound
 * cooldowns, respects browser autoplay policies and user mute/volume controls,
 * and stops/fades sounds cleanly when animations are interrupted.
 */

export interface SfxAssetEntry {
  id: string;
  emotion: string;
  behavior: string;
  description: string;
  ogg: string;
  mp3: string;
  durationSec: number;
}

interface SfxManifest {
  schemaVersion: string;
  assets: SfxAssetEntry[];
}

export class FridaySoundEngine {
  private manifestPromise: Promise<void> | null = null;
  private assets = new Map<string, SfxAssetEntry>();
  private cooldownUntil = new Map<string, number>();
  private activeAudio: HTMLAudioElement | null = null;
  private unlocked = false;
  private enabled = true;
  private masterVolume = 0.36;
  private supportsOgg = true;

  constructor() {
    if (typeof document !== "undefined" && typeof Audio !== "undefined") {
      try {
        const probe = document.createElement("audio");
        this.supportsOgg = Boolean(probe.canPlayType?.('audio/ogg; codecs="vorbis"'));
      } catch {
        this.supportsOgg = false;
      }
    }
  }

  public setEnabled(enabled: boolean): void {
    this.enabled = enabled;
    if (!enabled) {
      this.stopActive();
    }
  }

  public isEnabled(): boolean {
    return this.enabled;
  }

  public setVolume(volume: number): void {
    this.masterVolume = Math.max(0, Math.min(1, Number.isFinite(volume) ? volume : 0.36));
    if (this.activeAudio) {
      this.activeAudio.volume = this.masterVolume;
    }
  }

  public getVolume(): number {
    return this.masterVolume;
  }

  /** Called on first user gesture so browser autoplay policies are cleanly respected. */
  public unlock(): void {
    if (this.unlocked) return;
    this.unlocked = true;
    void this.ensureManifestLoaded();
  }

  public isUnlocked(): boolean {
    return this.unlocked;
  }

  public async ensureManifestLoaded(): Promise<void> {
    if (typeof window === "undefined" || typeof fetch === "undefined") return;
    if (typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent || "")) return;
    if (this.manifestPromise) return this.manifestPromise;

    this.manifestPromise = fetch("/character/sfx/manifest.json")
      .then((res) => (res.ok ? (res.json() as Promise<SfxManifest>) : null))
      .then((data) => {
        if (data?.assets) {
          for (const entry of data.assets) {
            this.assets.set(entry.id, entry);
          }
        }
      })
      .catch(() => {
        this.manifestPromise = null;
      });
    return this.manifestPromise;
  }

  public stopActive(): void {
    if (!this.activeAudio) return;
    try {
      this.activeAudio.pause();
      this.activeAudio.currentTime = 0;
    } catch {
      // ignore playback cleanup errors
    }
    this.activeAudio = null;
  }

  public play(
    soundId: string,
    options?: {
      volume?: number;
      cooldownMs?: number;
      nowMs?: number;
      interrupt?: boolean;
    },
  ): boolean {
    if (!this.enabled || !this.unlocked || this.masterVolume <= 0.01) return false;
    if (typeof Audio === "undefined") return false;
    if (typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent || "")) return false;

    const now = options?.nowMs ?? Date.now();
    const until = this.cooldownUntil.get(soundId) ?? 0;
    if (now < until) return false;

    const entry = this.assets.get(soundId);
    const url = entry
      ? this.supportsOgg
        ? entry.ogg
        : entry.mp3
      : `/character/sfx/${soundId}.${this.supportsOgg ? "ogg" : "mp3"}`;

    const cooldown = options?.cooldownMs ?? 3500;
    this.cooldownUntil.set(soundId, now + cooldown);

    if (options?.interrupt !== false) {
      this.stopActive();
    }

    try {
      const audio = new Audio(url);
      audio.volume = Math.max(0, Math.min(1, this.masterVolume * (options?.volume ?? 1)));
      audio.preload = "auto";
      this.activeAudio = audio;
      audio.onended = () => {
        if (this.activeAudio === audio) this.activeAudio = null;
      };
      const playPromise = audio.play();
      if (playPromise && typeof playPromise.catch === "function") {
        playPromise.catch(() => {
          // Gracefully swallow browser autoplay rejection without console noise
          if (this.activeAudio === audio) this.activeAudio = null;
        });
      }
      return true;
    } catch {
      return false;
    }
  }
}

export const fridaySoundEngine = new FridaySoundEngine();
