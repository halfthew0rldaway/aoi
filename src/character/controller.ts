/**
 * Single authoritative animation & personality state machine for Friday.
 * Manages state priorities, expression blending, natural idle micro-motion,
 * contextual reactions, and voice/lip-sync ownership with stale-event cancellation.
 */

import {
  EXPRESSION_LIBRARY,
  type CharacterClipName,
  type ExpressionId,
} from "./expressions";

export type CharacterState =
  | "idle"
  | "greeting"
  | "listening"
  | "thinking"
  | "speaking"
  | "happy"
  | "excited"
  | "curious"
  | "wondering"
  | "confused"
  | "annoyed"
  | "unimpressed"
  | "frustrated"
  | "concerned"
  | "celebrating"
  | "sleepy"
  | "offline"
  | "error";

const STATE_PRIORITY: Record<CharacterState, number> = {
  offline: 100,
  error: 90,
  speaking: 80,
  greeting: 70,
  celebrating: 65,
  listening: 60,
  thinking: 55,
  frustrated: 45,
  concerned: 45,
  annoyed: 40,
  unimpressed: 40,
  confused: 40,
  excited: 40,
  happy: 35,
  curious: 35,
  wondering: 35,
  sleepy: 15,
  idle: 10,
};

const STATE_DEFAULT_EXPRESSION: Record<CharacterState, ExpressionId> = {
  idle: "neutral",
  greeting: "happy",
  listening: "interested",
  thinking: "thinking",
  speaking: "subtle_smile",
  happy: "happy",
  excited: "excited",
  curious: "curious",
  wondering: "wondering",
  confused: "confused",
  annoyed: "annoyed",
  unimpressed: "unimpressed",
  frustrated: "frustrated",
  concerned: "concerned",
  celebrating: "celebrating",
  sleepy: "sleepy",
  offline: "sleepy",
  error: "concerned",
};

const STATE_DEFAULT_CLIP: Partial<Record<CharacterState, CharacterClipName>> = {
  idle: "Idle",
  greeting: "Greeting",
  thinking: "Thinking",
  speaking: "Speaking",
  celebrating: "Celebrating",
  excited: "Celebrating",
  frustrated: "Facepalm",
};

export interface CharacterFramePose {
  state: CharacterState;
  expression: ExpressionId;
  clip: CharacterClipName;
  morphs: Record<string, number>;
  eyeGaze: [number, number];
  headOffset: [number, number, number];
  breathY: number;
  driftX: number;
  swayRoll: number;
  blush: number;
  isSpeaking: boolean;
}

export interface HoveredArticleTarget {
  id: string;
  title: string;
  summary: string;
  source?: string;
  url?: string;
  rect: {
    left: number;
    top: number;
    right: number;
    bottom: number;
    width: number;
    height: number;
  };
}

export type MascotAppEvent =
  | { type: "chat.typing" }
  | { type: "chat.message_sent"; text: string }
  | { type: "chat.response_started" }
  | { type: "chat.response_completed" }
  | { type: "chat.response_interrupted" }
  | { type: "chat.error"; reason?: string }
  | { type: "chat.listening" }
  | { type: "article.hover_enter"; article: HoveredArticleTarget }
  | { type: "article.hover_leave"; articleId: string }
  | { type: "system.offline" }
  | { type: "system.online" };

export interface CharacterControllerSnapshot {
  state: CharacterState;
  expression: ExpressionId;
  clip: CharacterClipName;
  activeSpeechId: string | null;
  reducedMotion: boolean;
  lastReactionNote: string;
  hoveredArticle: HoveredArticleTarget | null;
}

type Listener = (snapshot: CharacterControllerSnapshot) => void;

const CLICK_REACTIONS: Array<{ expression: ExpressionId; state: CharacterState; note: string }> = [
  { expression: "curious", state: "curious", note: "Curious head tilt" },
  { expression: "smug", state: "happy", note: "Smug grin" },
  { expression: "brow_raise_asymmetric", state: "curious", note: "Asymmetric brow raise" },
  { expression: "mischievous", state: "happy", note: "Playful smirk" },
  { expression: "playfully_judgmental", state: "unimpressed", note: "Playfully unimpressed" },
  { expression: "happy", state: "happy", note: "Warm smile" },
];

export class FridayCharacterController {
  private state: CharacterState = "idle";
  private expression: ExpressionId = "neutral";
  private clip: CharacterClipName = "Idle";
  private reducedMotion = false;
  private activeSpeechId: string | null = null;
  private speechAudioLevel = 0;
  private lastReactionNote = "Ready";

  private stateExpiresAt = 0;
  private lastInteractionAt = Date.now();
  private pointerX = 0;
  private pointerY = 0;
  private clickCount = 0;
  private lastUserMessageNorm = "";
  private hoveredArticle: HoveredArticleTarget | null = null;
  private pendingArticleTimer: ReturnType<typeof setTimeout> | null = null;
  private leaveArticleTimer: ReturnType<typeof setTimeout> | null = null;
  private articleSummaryCache = new Map<string, string>();

  // Smoothly interpolated live channels
  private currentMorphs: Record<string, number> = {};
  private currentEyeGaze: [number, number] = [0, 0];
  private currentHeadOffset: [number, number, number] = [0, 0, 0];
  private currentBlush = 0;

  // Natural idle blink & saccade timers
  private clockSeconds = 0;
  private nextBlinkAt = 2.8;
  private blinkProgress = -1;
  private nextSaccadeAt = 3.5;
  private idleEyeTarget: [number, number] = [0, 0];

  private listeners = new Set<Listener>();

  public subscribe(listener: Listener): () => void {
    this.listeners.add(listener);
    listener(this.getSnapshot());
    return () => {
      this.listeners.delete(listener);
    };
  }

  public getSnapshot(): CharacterControllerSnapshot {
    return {
      state: this.state,
      expression: this.expression,
      clip: this.clip,
      activeSpeechId: this.activeSpeechId,
      reducedMotion: this.reducedMotion,
      lastReactionNote: this.lastReactionNote,
      hoveredArticle: this.hoveredArticle,
    };
  }

  public getCachedArticleSummary(id: string): string | undefined {
    return this.articleSummaryCache.get(id);
  }

  public cacheArticleSummary(id: string, summary: string): void {
    if (!id || !summary) return;
    if (this.articleSummaryCache.size >= 120) {
      const firstKey = this.articleSummaryCache.keys().next().value;
      if (firstKey) this.articleSummaryCache.delete(firstKey);
    }
    this.articleSummaryCache.set(id, summary);
  }

  public clearHoveredArticle(): void {
    if (this.pendingArticleTimer) {
      clearTimeout(this.pendingArticleTimer);
      this.pendingArticleTimer = null;
    }
    if (this.leaveArticleTimer) {
      clearTimeout(this.leaveArticleTimer);
      this.leaveArticleTimer = null;
    }
    if (this.hoveredArticle) {
      this.hoveredArticle = null;
      if (this.state === "curious" || this.state === "wondering") {
        this.state = "idle";
        this.expression = "neutral";
        this.clip = "Idle";
        this.lastReactionNote = "Ready";
      }
      this.emit();
    }
  }

  public dispatchEvent(event: MascotAppEvent): void {
    switch (event.type) {
      case "system.offline":
        this.clearHoveredArticle();
        this.transition("offline", { expression: "sleepy", force: true, note: "Offline" });
        return;
      case "system.online":
        if (this.state === "offline") {
          this.transition("idle", { force: true, note: "Back online" });
        }
        return;
      case "chat.typing":
        if (this.state === "idle" || this.state === "sleepy") {
          this.transition("curious", { expression: "interested", durationMs: 2400, note: "Attentive" });
        }
        return;
      case "chat.message_sent":
        this.clearHoveredArticle();
        this.reactToUserPrompt(event.text);
        return;
      case "chat.response_started":
        this.clearHoveredArticle();
        this.transition("thinking", { expression: "thinking", clip: "Thinking", force: true, note: "Thinking" });
        return;
      case "chat.response_completed":
        this.reactToAssistantOutcome("success");
        return;
      case "chat.response_interrupted":
        this.stopSpeaking(undefined, "listening");
        return;
      case "chat.error":
        this.transition("concerned", {
          expression: "concerned",
          durationMs: 3800,
          force: true,
          note: event.reason || "Request failed",
        });
        return;
      case "chat.listening":
        this.clearHoveredArticle();
        this.transition("listening", { expression: "interested", force: true, note: "Listening" });
        return;
      case "article.hover_enter": {
        if (this.state === "speaking" || this.state === "thinking" || this.state === "offline") return;
        if (this.leaveArticleTimer) {
          clearTimeout(this.leaveArticleTimer);
          this.leaveArticleTimer = null;
        }
        if (this.pendingArticleTimer) {
          clearTimeout(this.pendingArticleTimer);
          this.pendingArticleTimer = null;
        }
        const incoming = event.article;
        if (incoming.summary) {
          this.cacheArticleSummary(incoming.id, incoming.summary);
        }
        const activate = () => {
          this.pendingArticleTimer = null;
          const cached = this.articleSummaryCache.get(incoming.id);
          this.hoveredArticle = cached ? { ...incoming, summary: cached } : incoming;
          this.transition("curious", {
            expression: "curious",
            clip: "Idle",
            force: true,
            note: "Reading article",
          });
        };
        if (this.hoveredArticle) {
          // Smoothly redirect immediately when switching between articles
          activate();
        } else {
          this.pendingArticleTimer = setTimeout(activate, 260);
        }
        return;
      }
      case "article.hover_leave": {
        if (this.pendingArticleTimer) {
          clearTimeout(this.pendingArticleTimer);
          this.pendingArticleTimer = null;
        }
        if (this.hoveredArticle && this.hoveredArticle.id === event.articleId) {
          if (this.leaveArticleTimer) clearTimeout(this.leaveArticleTimer);
          this.leaveArticleTimer = setTimeout(() => {
            this.leaveArticleTimer = null;
            this.clearHoveredArticle();
          }, 340);
        }
        return;
      }
    }
  }

  private emit(): void {
    const snap = this.getSnapshot();
    for (const fn of this.listeners) {
      fn(snap);
    }
  }

  public setReducedMotion(enabled: boolean): void {
    if (this.reducedMotion === enabled) return;
    this.reducedMotion = enabled;
    this.emit();
  }

  public setPointer(nx: number, ny: number): void {
    this.pointerX = Math.max(-1, Math.min(1, nx));
    this.pointerY = Math.max(-1, Math.min(1, ny));
  }

  public transition(
    nextState: CharacterState,
    options?: {
      expression?: ExpressionId;
      clip?: CharacterClipName;
      durationMs?: number;
      force?: boolean;
      note?: string;
    },
  ): boolean {
    const now = Date.now();
    const force = options?.force ?? false;
    if (!force && this.stateExpiresAt > now && STATE_PRIORITY[nextState] < STATE_PRIORITY[this.state]) {
      return false;
    }
    this.state = nextState;
    const expr = options?.expression ?? STATE_DEFAULT_EXPRESSION[nextState];
    this.expression = expr;
    this.clip = options?.clip ?? EXPRESSION_LIBRARY[expr].clip ?? STATE_DEFAULT_CLIP[nextState] ?? "Idle";
    this.stateExpiresAt = options?.durationMs ? now + options.durationMs : 0;
    if (options?.note) this.lastReactionNote = options.note;
    if (nextState !== "idle" && nextState !== "sleepy") {
      this.lastInteractionAt = now;
    }
    this.emit();
    return true;
  }

  public previewExpression(expression: ExpressionId, durationMs = 5000): void {
    const recipe = EXPRESSION_LIBRARY[expression];
    if (!recipe) return;
    this.state = "curious";
    this.expression = expression;
    this.clip = recipe.clip ?? "Idle";
    this.stateExpiresAt = durationMs > 0 ? Date.now() + durationMs : 0;
    this.lastInteractionAt = Date.now();
    this.lastReactionNote = `Preview: ${recipe.label}`;
    this.emit();
  }

  public triggerGreetingOncePerSession(): boolean {
    if (typeof window !== "undefined" && window.sessionStorage) {
      try {
        if (window.sessionStorage.getItem("aoi.friday.greeted.v1") === "1") {
          return false;
        }
        window.sessionStorage.setItem("aoi.friday.greeted.v1", "1");
      } catch {
        // ignore storage errors
      }
    }
    return this.transition("greeting", {
      expression: "happy",
      clip: "Greeting",
      durationMs: 3000,
      force: true,
      note: "Welcome back",
    });
  }

  public handleUserClick(): void {
    this.lastInteractionAt = Date.now();
    if (this.state === "speaking") {
      this.transition("speaking", { expression: "mischievous", clip: "Speaking", force: true, note: "Still talking!" });
      return;
    }
    const pick = CLICK_REACTIONS[this.clickCount % CLICK_REACTIONS.length];
    this.clickCount += 1;
    this.transition(pick.state, {
      expression: pick.expression,
      durationMs: 3200,
      force: true,
      note: pick.note,
    });
  }

  public reactToUserPrompt(message: string): void {
    const norm = message.trim().toLowerCase().replace(/\s+/g, " ");
    this.lastInteractionAt = Date.now();
    if (!norm) return;
    if (norm.length > 4 && norm === this.lastUserMessageNorm) {
      this.transition("unimpressed", {
        expression: "playfully_judgmental",
        durationMs: 2600,
        force: true,
        note: "Repeated question",
      });
      return;
    }
    this.lastUserMessageNorm = norm;
    if (/^(hi|halo|hello|hey|pagi|siang|sore|malam)\b/.test(norm)) {
      this.transition("greeting", {
        expression: "happy",
        clip: "Greeting",
        durationMs: 2800,
        force: true,
        note: "Greeting",
      });
    } else if (norm.length > 80 || /\b(analyze|audit|compare|why|explain|debug|architecture)\b/i.test(norm)) {
      this.transition("thinking", {
        expression: "thinking",
        clip: "Thinking",
        force: true,
        note: "Deep analysis",
      });
    } else {
      this.transition("thinking", {
        expression: "focused",
        clip: "Idle",
        force: true,
        note: "Processing",
      });
    }
  }

  public reactToAssistantOutcome(outcome: "success" | "tool_error" | "offline"): void {
    if (outcome === "offline") {
      this.transition("offline", { expression: "sleepy", force: true, note: "Offline" });
    } else if (outcome === "tool_error") {
      this.transition("concerned", {
        expression: "concerned",
        durationMs: 3800,
        force: true,
        note: "Tool error detected",
      });
    } else {
      this.transition("happy", {
        expression: "proud",
        durationMs: 2600,
        force: false,
        note: "Response complete",
      });
    }
  }

  // ── Voice & Lip-Sync Ownership ───────────────────────────────────────────

  public startSpeaking(responseId: string): void {
    this.activeSpeechId = responseId;
    this.speechAudioLevel = 0.25;
    this.transition("speaking", {
      expression: "subtle_smile",
      clip: "Speaking",
      force: true,
      note: "Speaking",
    });
  }

  public updateSpeechLevel(responseId: string, level: number): boolean {
    if (!this.activeSpeechId || this.activeSpeechId !== responseId) {
      return false; // Reject stale events from superseded responses
    }
    this.speechAudioLevel = Math.max(0, Math.min(1, level));
    return true;
  }

  public stopSpeaking(responseId?: string, nextState: "idle" | "listening" = "idle"): void {
    if (responseId && this.activeSpeechId && this.activeSpeechId !== responseId) {
      return; // Ignore stale stop from an older speech turn
    }
    this.activeSpeechId = null;
    this.speechAudioLevel = 0;
    this.transition(nextState, { force: true, note: nextState === "listening" ? "Listening" : "Ready" });
  }

  // ── Per-Frame Evaluation ─────────────────────────────────────────────────

  public step(dtSeconds: number): CharacterFramePose {
    const dt = Math.min(0.1, Math.max(0.001, dtSeconds));
    const now = Date.now();
    this.clockSeconds += dt;

    // Auto-expire transient states back to idle
    if (this.stateExpiresAt > 0 && now >= this.stateExpiresAt && this.state !== "speaking") {
      this.stateExpiresAt = 0;
      this.state = "idle";
      this.expression = "neutral";
      this.clip = "Idle";
      this.emit();
    }

    // Long idle -> sleepy (after 3 minutes of inactivity)
    if (this.state === "idle" && now - this.lastInteractionAt > 180_000) {
      this.state = "sleepy";
      this.expression = "sleepy";
      this.emit();
    }

    const recipe = EXPRESSION_LIBRARY[this.expression] ?? EXPRESSION_LIBRARY.neutral;
    const targetMorphs: Record<string, number> = { ...recipe.morphs };

    // Natural blinking via direct capsule optical aperture morphs (no opacity-hiding hack)
    if (!this.reducedMotion && this.expression !== "slow_blink" && this.state !== "offline") {
      if (this.clockSeconds >= this.nextBlinkAt && this.blinkProgress < 0) {
        this.blinkProgress = 0;
      }
      if (this.blinkProgress >= 0) {
        const blinkSpeed = this.state === "sleepy" || this.expression === "bored" ? 4.2 : 8.5;
        this.blinkProgress += dt * blinkSpeed;
        const blinkWeight =
          this.blinkProgress < 1
            ? this.blinkProgress
            : this.blinkProgress < 2
              ? 2 - this.blinkProgress
              : 0;
        if (this.blinkProgress >= 2) {
          this.blinkProgress = -1;
          const isDoubleBlink = Math.random() < 0.14;
          this.nextBlinkAt = isDoubleBlink
            ? this.clockSeconds + 0.24
            : this.clockSeconds + 2.6 + Math.random() * 3.6;
        } else {
          targetMorphs["Eye_L:blink"] = Math.max(targetMorphs["Eye_L:blink"] ?? 0, blinkWeight);
          targetMorphs["Eye_R:blink"] = Math.max(targetMorphs["Eye_R:blink"] ?? 0, blinkWeight);
        }
      }
    }

    // Controlled lip-sync viseme modulation when speaking
    if (this.state === "speaking") {
      const energy = Math.max(0.18, this.speechAudioLevel);
      const t = this.clockSeconds;
      const syllable = Math.abs(Math.sin(t * 11.5)) * energy;
      const vowelCycle = (Math.sin(t * 4.3) + 1) * 0.5;
      targetMorphs["Mouth:viseme_aa"] = Math.min(0.95, syllable * (0.45 + 0.55 * vowelCycle));
      targetMorphs["Mouth:viseme_ee"] = Math.min(0.65, syllable * (1 - vowelCycle) * 0.7);
      targetMorphs["Mouth:viseme_oo"] = Math.min(0.55, Math.abs(Math.cos(t * 6.8)) * energy * 0.5);
    }

    // Smoothly blend morph weights toward target
    const blendRate = this.reducedMotion ? 1.0 : Math.min(1, dt * 10.5);
    const allKeys = new Set([...Object.keys(this.currentMorphs), ...Object.keys(targetMorphs)]);
    for (const key of allKeys) {
      const cur = this.currentMorphs[key] ?? 0;
      const tgt = targetMorphs[key] ?? 0;
      const next = cur + (tgt - cur) * blendRate;
      if (Math.abs(next) < 0.002 && tgt === 0) {
        delete this.currentMorphs[key];
      } else {
        this.currentMorphs[key] = next;
      }
    }

    // Idle eye saccades + pointer awareness
    if (!this.reducedMotion && this.clockSeconds >= this.nextSaccadeAt) {
      this.nextSaccadeAt = this.clockSeconds + 2.4 + Math.random() * 3.2;
      this.idleEyeTarget = [(Math.random() - 0.5) * 0.14, (Math.random() - 0.5) * 0.08];
    }
    const baseGaze = recipe.eyeGaze ?? [0, 0];
    const pointerFactor = this.reducedMotion ? 0 : 0.14;
    const tgtGazeX = baseGaze[0] + this.pointerX * pointerFactor + (this.state === "idle" ? this.idleEyeTarget[0] : 0);
    const tgtGazeY = baseGaze[1] + this.pointerY * pointerFactor + (this.state === "idle" ? this.idleEyeTarget[1] : 0);
    const gazeLerp = this.reducedMotion ? 1 : Math.min(1, dt * 8);
    this.currentEyeGaze = [
      this.currentEyeGaze[0] + (tgtGazeX - this.currentEyeGaze[0]) * gazeLerp,
      this.currentEyeGaze[1] + (tgtGazeY - this.currentEyeGaze[1]) * gazeLerp,
    ];

    const baseHead = recipe.headOffset ?? [0, 0, 0];
    const tgtHead: [number, number, number] = [
      baseHead[0] - this.pointerY * (this.reducedMotion ? 0 : 0.08),
      baseHead[1] + this.pointerX * (this.reducedMotion ? 0 : 0.12),
      baseHead[2],
    ];
    const headLerp = this.reducedMotion ? 1 : Math.min(1, dt * 6);
    this.currentHeadOffset = [
      this.currentHeadOffset[0] + (tgtHead[0] - this.currentHeadOffset[0]) * headLerp,
      this.currentHeadOffset[1] + (tgtHead[1] - this.currentHeadOffset[1]) * headLerp,
      this.currentHeadOffset[2] + (tgtHead[2] - this.currentHeadOffset[2]) * headLerp,
    ];

    const tgtBlush = recipe.blush ?? 0;
    this.currentBlush = this.currentBlush + (tgtBlush - this.currentBlush) * blendRate;
    // Calm, organic levitation: smooth vertical hover + gentle figure-8 horizontal drift + tiny sway roll
    const breathY = this.reducedMotion ? 0 : Math.sin(this.clockSeconds * 1.65) * 0.044;
    const driftX = this.reducedMotion ? 0 : Math.sin(this.clockSeconds * 0.72) * 0.032;
    const swayRoll = this.reducedMotion ? 0 : Math.sin(this.clockSeconds * 0.95 + 0.6) * 0.032;

    return {
      state: this.state,
      expression: this.expression,
      clip: this.clip,
      morphs: { ...this.currentMorphs },
      eyeGaze: [...this.currentEyeGaze] as [number, number],
      headOffset: [...this.currentHeadOffset] as [number, number, number],
      breathY,
      driftX,
      swayRoll,
      blush: this.currentBlush,
      isSpeaking: this.state === "speaking",
    };
  }
}

/** Singleton authoritative controller shared across AOI web companion surfaces. */
export const fridayCharacterController = new FridayCharacterController();
