/**
 * Single authoritative behavioral intelligence & personality controller for Friday Mk-II.
 *
 * Coordinates:
 * - Emotional state, layered temporary reactions, and smooth emotion decay
 * - Priority-based conflict resolution across chat, voice, articles, navigation, media, and idle
 * - Time-aware idle personality (IdleBehaviorEngine) resilient to tab suspension
 * - Media & YouTube volume/state reactions (MediaReactionEngine)
 * - Spatial movement intent (article approach, media glance/recoil, default rest)
 * - Voice lip-sync ownership with stale-event cancellation
 */

import {
  ANIMATION_SEQUENCES,
  mapExpressionToEmotionGroup,
  NEUTRAL_SEQUENCE_SAMPLE,
  selectSequenceVariation,
  type ActiveVfxCue,
  type AnimationSequenceDef,
} from "./animationSequences";
import {
  DEFAULT_BEHAVIOR_CONFIG,
  loadPersistedBehaviorConfig,
  mergeBehaviorConfig,
  savePersistedBehaviorConfig,
  type BehaviorConfig,
} from "./behaviorConfig";
import { ConversationAnimationEngine } from "./conversationEngine";
import {
  EXPRESSION_LIBRARY,
  type CharacterClipName,
  type ExpressionId,
} from "./expressions";
import { GazeResolver, type GazeTargetKind } from "./gazeResolver";
import {
  GraphAwarenessEngine,
  type GraphActivityEvent,
} from "./graphEngine";
import { IdleBehaviorEngine, type IdleStage } from "./idleEngine";
import {
  AutonomousLocomotionEngine,
  findAnchorById,
  type SafeAnchor,
} from "./locomotionEngine";
import {
  MediaReactionEngine,
  type MediaPlaybackSnapshot,
  type SpatialRect,
} from "./mediaEngine";
import {
  MODULE_PERSONALITY_PROFILES,
  resolveModuleActionReaction,
  SessionBehaviorMemory,
  type AoiModuleId,
  type BehaviorTraceEntry,
  type ModuleActionType,
} from "./moduleContext";
import { fridaySoundEngine, type FridaySoundEngine } from "./soundEngine";

export type {
  ActiveVfxCue,
  AoiModuleId,
  BehaviorConfig,
  BehaviorTraceEntry,
  GraphActivityEvent,
  IdleStage,
  MediaPlaybackSnapshot,
  ModuleActionType,
  SafeAnchor,
  SpatialRect,
};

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
  annoyed: 42,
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

export type CompanionPhase =
  | "idle"
  | "roaming"
  | "greeting"
  | "curious"
  | "thinking"
  | "focused"
  | "alert"
  | "celebrating"
  | "resting"
  | "interacting";

export interface MovementIntent {
  mode: "default" | "idle_wander" | "article" | "media_glance" | "media_recoil" | "context_perch";
  rect?: SpatialRect;
  anchor?: SafeAnchor;
}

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
  seqOffset: [number, number, number];
  seqScale: [number, number];
  blush: number;
  isSpeaking: boolean;
}

export interface HoveredArticleTarget {
  id: string;
  title: string;
  summary: string;
  source?: string;
  url?: string;
  rect: SpatialRect;
}

export type MascotAppEvent =
  | { type: "chat.typing" }
  | { type: "chat.message_sent"; text: string }
  | { type: "chat.response_started" }
  | { type: "chat.answer_chunk"; text: string }
  | { type: "chat.response_completed"; text?: string }
  | { type: "chat.response_interrupted" }
  | { type: "chat.slow_response" }
  | { type: "chat.error"; reason?: string }
  | { type: "chat.listening" }
  | { type: "article.hover_enter"; article: HoveredArticleTarget }
  | { type: "article.hover_leave"; articleId: string }
  | { type: "navigation.surface_changed"; surface: string }
  | {
      type: "module.event";
      sourceModule: AoiModuleId;
      action: ModuleActionType;
      label?: string;
      priority?: "low" | "normal" | "important";
      rect?: SpatialRect;
    }
  | { type: "graph.event"; graph: GraphActivityEvent }
  | { type: "media.state_changed"; media: MediaPlaybackSnapshot }
  | { type: "media.ended"; mediaId: string }
  | { type: "user.activity"; source?: string }
  | { type: "focus.started" }
  | { type: "focus.ended" }
  | { type: "reminder.due"; id: string; title?: string }
  | { type: "reminder.completed"; id?: string; title?: string }
  | { type: "reminder.acknowledged"; id?: string }
  | { type: "editorial.rendered"; category: string; title?: string }
  | { type: "system.offline" }
  | { type: "system.online" };

export interface CharacterControllerSnapshot {
  state: CharacterState;
  companionPhase: CompanionPhase;
  expression: ExpressionId;
  clip: CharacterClipName;
  activeSpeechId: string | null;
  reducedMotion: boolean;
  focusMode: boolean;
  interacting: boolean;
  lastReactionNote: string;
  hoveredArticle: HoveredArticleTarget | null;
  idleStage: IdleStage;
  movementIntent: MovementIntent;
  isMediaLoud: boolean;
  reactionsEnabled: boolean;
  activeVfx: ActiveVfxCue[];
  activeSequenceId: string | null;
  currentModule: AoiModuleId;
  activeGazeKind: GazeTargetKind;
  recentTrace: BehaviorTraceEntry[];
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

export interface FridayControllerOptions {
  config?: Partial<BehaviorConfig>;
  persistConfig?: boolean;
  rng?: () => number;
  now?: () => number;
  soundEngine?: FridaySoundEngine;
}

export class FridayCharacterController {
  private state: CharacterState = "idle";
  private expression: ExpressionId = "neutral";
  private clip: CharacterClipName = "Idle";
  private reducedMotion = false;
  private activeSpeechId: string | null = null;
  private speechAudioLevel = 0;
  private lastReactionNote = "Ready";

  private config: BehaviorConfig;
  private persistConfig: boolean;
  private rng: () => number;
  private nowFn: () => number;

  private idleEngine: IdleBehaviorEngine;
  private mediaEngine: MediaReactionEngine;
  private soundEngine: FridaySoundEngine;
  private gazeResolver = new GazeResolver();
  private conversationEngine: ConversationAnimationEngine;
  private locomotionEngine: AutonomousLocomotionEngine;
  private graphEngine: GraphAwarenessEngine;
  private sessionMemory = new SessionBehaviorMemory();
  private currentModule: AoiModuleId = "chat";
  private movementIntent: MovementIntent = { mode: "default" };
  private activeMediaMood: ExpressionId | null = null;
  private tabVisible = true;
  private recentClickTimestamps: number[] = [];
  private focusMode = false;
  private interacting = false;
  private contextPerchAnchor: SafeAnchor | null = null;
  private seenReminderAlertIds = new Set<string>();
  private completedTaskCount = 0;

  // Layered animation sequence & VFX cue runtime
  private activeSequence: AnimationSequenceDef | null = null;
  private seqElapsedSec = 0;
  private seqFiredVfx = new Set<number>();
  private seqFiredSfx = new Set<number>();
  private lastSeqByGroup = new Map<string, string>();
  private seqCooldownUntil = new Map<string, number>();
  private activeVfx: ActiveVfxCue[] = [];
  private vfxNonce = 0;

  private stateExpiresAt = 0;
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

  // Natural idle blink timers
  private clockSeconds = 0;
  private nextBlinkAt = 2.8;
  private blinkProgress = -1;

  private listeners = new Set<Listener>();

  constructor(options?: FridayControllerOptions) {
    this.rng = options?.rng ?? Math.random;
    this.nowFn = options?.now ?? Date.now;
    this.persistConfig = options?.persistConfig ?? false;
    const baseCfg = this.persistConfig ? loadPersistedBehaviorConfig() : DEFAULT_BEHAVIOR_CONFIG;
    this.config = options?.config ? mergeBehaviorConfig(baseCfg, options.config) : baseCfg;
    this.idleEngine = new IdleBehaviorEngine(this.nowFn(), this.rng);
    this.mediaEngine = new MediaReactionEngine(this.rng);
    this.conversationEngine = new ConversationAnimationEngine(this.rng);
    this.locomotionEngine = new AutonomousLocomotionEngine(this.rng);
    this.graphEngine = new GraphAwarenessEngine(this.rng);
    this.soundEngine = options?.soundEngine ?? fridaySoundEngine;
    this.soundEngine.setEnabled(this.config.soundEnabled && this.config.reactionsEnabled);
    this.soundEngine.setVolume(this.config.soundVolume);
  }

  public getConfig(): BehaviorConfig {
    return {
      ...this.config,
      idleStagesSec: { ...this.config.idleStagesSec },
    };
  }

  public unlockAudio(): void {
    this.soundEngine.unlock();
  }

  public updateConfig(patch: Partial<BehaviorConfig>): BehaviorConfig {
    this.config = mergeBehaviorConfig(this.config, patch);
    if (this.persistConfig) {
      savePersistedBehaviorConfig(this.config);
    }
    this.soundEngine.setEnabled(this.config.soundEnabled && this.config.reactionsEnabled);
    this.soundEngine.setVolume(this.config.soundVolume);
    if (!this.config.vfxEnabled) {
      this.activeVfx = [];
    }
    if (!this.config.reactionsEnabled) {
      this.cancelActiveSequence();
      this.activeMediaMood = null;
      this.reconcileMovementIntent();
      if (this.state === "sleepy" || this.state === "annoyed" || this.state === "unimpressed") {
        this.state = "idle";
        this.expression = "neutral";
        this.clip = "Idle";
        this.stateExpiresAt = 0;
        this.lastReactionNote = "Quiet mode";
      }
    }
    this.emit();
    return this.getConfig();
  }

  private cancelActiveSequence(): void {
    this.activeSequence = null;
    this.seqElapsedSec = 0;
    this.seqFiredVfx.clear();
    this.seqFiredSfx.clear();
    this.soundEngine.stopActive();
  }

  private startSequenceForEmotion(expression: ExpressionId, state: CharacterState, ignoreCooldown = false): void {
    if (this.reducedMotion || (!this.config.reactionsEnabled && !ignoreCooldown)) return;
    const group = mapExpressionToEmotionGroup(expression, state);
    if (!group) return;
    const now = this.nowFn();
    const chosen = selectSequenceVariation(
      group,
      this.lastSeqByGroup,
      ignoreCooldown ? new Map() : this.seqCooldownUntil,
      now,
      this.rng,
    );
    if (!chosen) return;
    this.activeSequence = chosen;
    this.seqElapsedSec = 0;
    this.seqFiredVfx.clear();
    this.seqFiredSfx.clear();
    this.lastSeqByGroup.set(group, chosen.id);
    this.seqCooldownUntil.set(chosen.id, now + chosen.cooldownMs);
  }

  public triggerSequenceById(sequenceId: string): boolean {
    const seq = ANIMATION_SEQUENCES.find((s) => s.id === sequenceId);
    if (!seq) return false;
    this.activeSequence = seq;
    this.seqElapsedSec = 0;
    this.seqFiredVfx.clear();
    this.seqFiredSfx.clear();
    this.emit();
    return true;
  }

  public subscribe(listener: Listener): () => void {
    this.listeners.add(listener);
    listener(this.getSnapshot());
    return () => {
      this.listeners.delete(listener);
    };
  }

  private deriveCompanionPhase(): CompanionPhase {
    if (this.interacting) return "interacting";
    if (this.state === "greeting") return "greeting";
    if (this.state === "celebrating" || this.state === "excited") return "celebrating";
    if (this.state === "concerned" || this.state === "error" || this.lastReactionNote.startsWith("Reminder:")) return "alert";
    if (this.state === "thinking" || this.state === "speaking" || this.state === "listening") return "thinking";
    if (this.focusMode) return "focused";
    if (this.movementIntent.mode === "idle_wander") return "roaming";
    if (this.state === "sleepy" || this.state === "offline" || this.idleEngine.getStage() === "deep_rest") return "resting";
    if (this.state === "curious" || this.state === "wondering" || this.hoveredArticle) return "curious";
    return "idle";
  }

  public setInteracting(active: boolean): void {
    if (this.interacting === active) return;
    this.interacting = active;
    if (active) {
      this.idleEngine.recordMeaningfulActivity(this.nowFn());
      if (this.state === "sleepy") this.wakeFromSleepIfNeeded(false);
    }
    this.emit();
  }

  public setFocusMode(active: boolean): void {
    if (this.focusMode === active) return;
    this.focusMode = active;
    const now = this.nowFn();
    if (active) {
      const step = this.locomotionEngine.chooseContextualAnchor("focus", now);
      this.movementIntent = { mode: "context_perch", anchor: step.anchor };
      this.transition("idle", { expression: "focused", clip: "Idle", force: this.state !== "speaking", note: "Focus mode active" });
    } else {
      this.locomotionEngine.resetToRest(now);
      this.reconcileMovementIntent();
      this.transition("happy", { expression: "proud", clip: "Celebrating", durationMs: 2600, note: "Focus session complete!" });
    }
    this.recordBehaviorTrace(active ? "focus.started" : "focus.ended", this.currentModule, active ? "Quiet focus perch" : "Focus finished");
  }

  public getSnapshot(): CharacterControllerSnapshot {
    return {
      state: this.state,
      companionPhase: this.deriveCompanionPhase(),
      expression: this.expression,
      clip: this.clip,
      activeSpeechId: this.activeSpeechId,
      reducedMotion: this.reducedMotion,
      focusMode: this.focusMode,
      interacting: this.interacting,
      lastReactionNote: this.lastReactionNote,
      hoveredArticle: this.hoveredArticle,
      idleStage: this.idleEngine.getStage(),
      movementIntent: { ...this.movementIntent },
      isMediaLoud: this.mediaEngine.isLoudConditionActive(),
      reactionsEnabled: this.config.reactionsEnabled,
      activeVfx: [...this.activeVfx],
      activeSequenceId: this.activeSequence?.id ?? null,
      currentModule: this.currentModule,
      activeGazeKind: this.gazeResolver.getActiveKind(),
      recentTrace: this.sessionMemory.getTrace(),
    };
  }

  private recordBehaviorTrace(eventType: string, sourceModule: string, decision: string): void {
    this.sessionMemory.recordTrace({
      atMs: this.nowFn(),
      eventType,
      sourceModule,
      decision,
      expression: this.expression,
      sequenceId: this.activeSequence?.id ?? null,
    });
  }

  public handleVisibilityChange(visible: boolean): void {
    this.tabVisible = visible;
    if (visible) {
      // Reconcile expired transient states immediately without stale burst animations
      const now = this.nowFn();
      if (this.stateExpiresAt > 0 && now >= this.stateExpiresAt && this.state !== "speaking") {
        this.stateExpiresAt = 0;
        this.returnToUnderlyingState();
      }
      this.blinkProgress = -1;
      this.nextBlinkAt = this.clockSeconds + 1.8 + this.rng() * 2.2;
    }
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
      this.reconcileMovementIntent();
      if (this.state === "curious" || this.state === "wondering") {
        this.returnToUnderlyingState(false);
      }
      this.emit();
    }
  }

  public triggerAutonomousWander(): boolean {
    const now = this.nowFn();
    if (this.reducedMotion || !this.config.reactionsEnabled) return false;
    const step = this.locomotionEngine.chooseNextWanderAnchor(now, true);
    if (!step) return false;
    // Eyes & head lead the body toward the destination before gliding
    this.gazeResolver.setTarget("ui_hover", step.lookDirection[0], step.lookDirection[1], {
      proximity: 0.6,
      ttlMs: 1800,
      nowMs: now,
    });
    this.movementIntent = { mode: "idle_wander", anchor: step.anchor };
    this.lastReactionNote = step.note;
    this.recordBehaviorTrace("locomotion.wander", this.currentModule, `-> ${step.anchor.id}`);
    this.emit();
    return true;
  }

  private wakeFromSleepIfNeeded(startled = false): void {
    if (this.state !== "sleepy") return;
    this.activeVfx = this.activeVfx.filter((v) => v.kind !== "zzz");
    this.locomotionEngine.resetToRest(this.nowFn());
    this.state = startled ? "curious" : "idle";
    this.expression = startled ? "surprised" : "subtle_smile";
    this.stateExpiresAt = this.nowFn() + 1800;
    this.lastReactionNote = startled ? "Woke up!" : "Awake and ready";
    this.triggerSequenceById(startled ? "sleepy_startled_awake" : "sleepy_gentle_wake");
  }

  private reconcileMovementIntent(): void {
    // Priority: Article hover > Loud media recoil > Playing media glance > Active idle wander > Default rest
    if (this.hoveredArticle) {
      this.movementIntent = { mode: "article", rect: this.hoveredArticle.rect };
      return;
    }
    const activeMedia = this.mediaEngine.getActiveMedia();
    if (
      this.config.reactionsEnabled &&
      this.config.mediaReactionsEnabled &&
      activeMedia &&
      (activeMedia.state === "playing" || activeMedia.state === "resumed") &&
      this.state !== "speaking" &&
      this.state !== "thinking" &&
      this.state !== "listening"
    ) {
      if (this.mediaEngine.isLoudConditionActive()) {
        this.movementIntent = { mode: "media_recoil", rect: activeMedia.rect };
        return;
      }
      if (activeMedia.rect) {
        this.movementIntent = { mode: "media_glance", rect: activeMedia.rect };
        return;
      }
    }
    if (this.focusMode) {
      const focusAnchor = findAnchorById("peek_right");
      if (focusAnchor) {
        this.movementIntent = { mode: "context_perch", anchor: focusAnchor };
        return;
      }
    }
    if (this.contextPerchAnchor && this.config.reactionsEnabled) {
      this.movementIntent = { mode: "context_perch", anchor: this.contextPerchAnchor };
      return;
    }
    const preferred = findAnchorById(this.config.preferredPerchId);
    if (preferred && preferred.id !== "rest_bottom_right") {
      this.movementIntent = { mode: "context_perch", anchor: preferred };
      return;
    }
    const anchor = this.locomotionEngine.getCurrentAnchor();
    if (
      this.config.reactionsEnabled &&
      (this.state === "idle" || this.state === "sleepy") &&
      anchor.id !== "rest_bottom_right"
    ) {
      this.movementIntent = { mode: "idle_wander", anchor };
      return;
    }
    this.movementIntent = { mode: "default" };
  }

  private returnToUnderlyingState(emitUpdate = true): void {
    this.contextPerchAnchor = null;
    this.reconcileMovementIntent();
    if (this.activeMediaMood && this.config.reactionsEnabled && this.config.mediaReactionsEnabled) {
      this.state = this.mediaEngine.isLoudConditionActive() ? "unimpressed" : "idle";
      this.expression = this.activeMediaMood;
      this.clip = "Idle";
      this.lastReactionNote = this.mediaEngine.isLoudConditionActive()
        ? "Still loud"
        : "Watching media";
    } else {
      this.state = "idle";
      this.expression = "neutral";
      this.clip = "Idle";
      this.lastReactionNote = "Ready";
    }
    if (emitUpdate) this.emit();
  }

  public dispatchEvent(event: MascotAppEvent): void {
    const now = this.nowFn();
    switch (event.type) {
      case "user.activity":
        this.idleEngine.recordMeaningfulActivity(now);
        if (this.state === "sleepy") {
          this.wakeFromSleepIfNeeded(false);
        } else {
          this.locomotionEngine.resetToRest(now);
          this.reconcileMovementIntent();
          this.emit();
        }
        return;
      case "system.offline":
        this.clearHoveredArticle();
        this.transition("offline", { expression: "sleepy", force: true, note: "Offline" });
        return;
      case "system.online":
        if (this.state === "offline") {
          this.idleEngine.recordMeaningfulActivity(now);
          this.transition("idle", { force: true, note: "Back online" });
        }
        return;
      case "focus.started":
        this.setFocusMode(true);
        return;
      case "focus.ended":
        this.setFocusMode(false);
        return;
      case "reminder.due": {
        if (!this.config.reactionsEnabled || this.seenReminderAlertIds.has(event.id)) return;
        this.seenReminderAlertIds.add(event.id);
        if (this.seenReminderAlertIds.size > 60) {
          const oldest = this.seenReminderAlertIds.values().next().value;
          if (oldest) this.seenReminderAlertIds.delete(oldest);
        }
        const perch = this.locomotionEngine.chooseContextualAnchor("notification", now);
        this.contextPerchAnchor = perch.anchor;
        this.gazeResolver.setTarget("ui_hover", 0.55, 0.45, { proximity: 0.85, ttlMs: 4200, nowMs: now });
        const label = event.title ? `Reminder: ${event.title.slice(0, 26)}` : "Reminder: Due now";
        const applied = this.transition("curious", {
          expression: "surprised",
          durationMs: 3600,
          force: this.state !== "offline" && this.state !== "speaking",
          note: label,
        });
        if (applied) this.triggerSequenceById("surprise_mild_pop");
        this.recordBehaviorTrace("reminder.due", "reminders", label);
        return;
      }
      case "reminder.completed": {
        this.idleEngine.recordMeaningfulActivity(now);
        this.contextPerchAnchor = null;
        this.completedTaskCount += 1;
        if (!this.config.reactionsEnabled) return;
        const streakNote =
          this.completedTaskCount >= 3
            ? `${this.completedTaskCount} done — nice streak!`
            : event.title
              ? `Done: ${event.title.slice(0, 24)}`
              : "Reminder done!";
        const applied = this.transition("celebrating", {
          expression: this.completedTaskCount >= 3 ? "excited" : "celebrating",
          clip: "Celebrating",
          durationMs: 2800,
          force: this.state !== "offline" && this.state !== "speaking",
          note: streakNote,
        });
        if (applied) this.triggerSequenceById("happy_warm_sparkle");
        this.recordBehaviorTrace("reminder.completed", "reminders", streakNote);
        return;
      }
      case "reminder.acknowledged": {
        this.idleEngine.recordMeaningfulActivity(now);
        this.contextPerchAnchor = null;
        if (!this.config.reactionsEnabled) return;
        this.locomotionEngine.resetToRest(now);
        this.reconcileMovementIntent();
        this.transition("happy", {
          expression: "subtle_smile",
          durationMs: 2000,
          note: "Reminder acknowledged",
        });
        this.recordBehaviorTrace("reminder.acknowledged", "reminders", "Acknowledged");
        return;
      }
      case "editorial.rendered": {
        if (!this.config.reactionsEnabled || this.focusMode) return;
        const key = `ed:${event.category}`;
        if (this.sessionMemory.isCoolingDown(key, now)) return;
        this.sessionMemory.markCooldown(key, 12_000, now);
        const note =
          event.category === "news"
            ? "News edition ready"
            : event.category === "weather"
              ? "Weather brief ready"
              : `${event.category} brief ready`;
        const applied = this.transition("curious", {
          expression: event.category === "system_health" ? "focused" : "interested",
          durationMs: 2200,
          note,
        });
        this.recordBehaviorTrace("editorial.rendered", "chat", applied ? note : "Deferred");
        return;
      }
      case "chat.typing":
        this.idleEngine.recordMeaningfulActivity(now);
        if (this.state === "idle" || this.state === "sleepy" || this.state === "unimpressed") {
          this.transition("curious", { expression: "interested", durationMs: 2600, note: "Attentive" });
        }
        return;
      case "chat.message_sent":
        this.idleEngine.recordMeaningfulActivity(now);
        this.clearHoveredArticle();
        this.reactToUserPrompt(event.text);
        return;
      case "chat.response_started":
        this.idleEngine.recordMeaningfulActivity(now);
        this.clearHoveredArticle();
        this.conversationEngine.reset();
        this.reconcileMovementIntent();
        this.transition("thinking", { expression: "thinking", clip: "Thinking", force: true, note: "Thinking" });
        return;
      case "chat.answer_chunk": {
        if (this.state === "offline") return;
        this.idleEngine.recordMeaningfulActivity(now);
        const beat = this.conversationEngine.onStreamChunk(event.text, now);
        if (!beat) return;
        // Look subtly toward chat area on the left while delivering answer
        this.gazeResolver.setTarget("chat", -0.45, 0.05, { proximity: 0.78, ttlMs: 4500, nowMs: now });
        this.state = "speaking";
        this.expression = beat.expression;
        this.clip = this.activeSpeechId ? "Speaking" : "Idle";
        this.stateExpiresAt = 0;
        this.lastReactionNote = beat.note;
        this.triggerSequenceById(beat.sequenceId);
        return;
      }
      case "chat.slow_response":
        if (this.state === "thinking") {
          this.transition("thinking", {
            expression: "wondering",
            clip: "Thinking",
            force: true,
            note: "Working through it",
          });
        }
        return;
      case "chat.response_completed": {
        this.idleEngine.recordMeaningfulActivity(now);
        this.gazeResolver.clearTarget("chat");
        const finishBeat = this.conversationEngine.onAnswerComplete(event.text);
        if (this.activeSpeechId) {
          // Real TTS voice is still playing; keep speaking state until voice finishes
          this.expression = finishBeat.expression;
          this.emit();
          return;
        }
        const finishState: CharacterState =
          finishBeat.tone === "error_warning"
            ? "concerned"
            : finishBeat.tone === "asking_clarification"
              ? "curious"
              : "happy";
        this.state = finishState;
        this.expression = finishBeat.expression;
        this.clip = "Idle";
        this.stateExpiresAt = now + 2800;
        this.lastReactionNote = finishBeat.note;
        this.triggerSequenceById(finishBeat.sequenceId);
        return;
      }
      case "chat.response_interrupted":
        this.idleEngine.recordMeaningfulActivity(now);
        this.conversationEngine.reset();
        this.cancelActiveSequence();
        this.gazeResolver.clearTarget("chat");
        this.stopSpeaking(undefined, "listening");
        return;
      case "chat.error":
        this.idleEngine.recordMeaningfulActivity(now);
        this.transition("concerned", {
          expression: "concerned",
          durationMs: 3800,
          force: true,
          note: event.reason || "Request failed",
        });
        return;
      case "chat.listening":
        this.idleEngine.recordMeaningfulActivity(now);
        this.clearHoveredArticle();
        this.transition("listening", { expression: "interested", force: true, note: "Listening" });
        return;
      case "navigation.surface_changed": {
        this.idleEngine.recordMeaningfulActivity(now);
        this.clearHoveredArticle();
        const mod = (
          event.surface in MODULE_PERSONALITY_PROFILES ? event.surface : "chat"
        ) as AoiModuleId;
        const changed = mod !== this.currentModule;
        this.currentModule = mod;
        const { isFirstVisit } = this.idleEngine.recordSurfaceVisit(event.surface);
        const rapidNavCount = changed ? this.sessionMemory.recordNavigation(now) : 0;

        if (!this.config.reactionsEnabled) {
          this.recordBehaviorTrace("navigation.surface_changed", mod, "Quiet mode (suppressed)");
          this.emit();
          return;
        }

        // Playful dizzy/confused reaction if user rapidly bounces across 4+ modules within 10s
        if (rapidNavCount >= 4 && !this.sessionMemory.isCoolingDown("rapid_nav", now)) {
          this.sessionMemory.markCooldown("rapid_nav", 12_000, now);
          this.transition("confused", {
            expression: "confused",
            durationMs: 2400,
            note: "Lots of tab hopping!",
          });
          this.recordBehaviorTrace("navigation.surface_changed", mod, "Rapid navigation reaction");
          return;
        }

        if (isFirstVisit && (this.state === "idle" || this.state === "sleepy")) {
          const profile = MODULE_PERSONALITY_PROFILES[mod];
          this.transition("curious", {
            expression: profile.firstVisitExpression,
            durationMs: 2200,
            note: profile.defaultNote,
          });
          this.recordBehaviorTrace("navigation.surface_changed", mod, `First visit: ${profile.label}`);
          return;
        }

        this.recordBehaviorTrace("navigation.surface_changed", mod, "Context updated (silent)");
        this.emit();
        return;
      }
      case "module.event": {
        this.idleEngine.recordMeaningfulActivity(now);
        if (!this.config.reactionsEnabled) {
          this.recordBehaviorTrace(`module.${event.action}`, event.sourceModule, "Quiet mode");
          return;
        }
        const cooldownKey = `mod:${event.sourceModule}:${event.action}`;
        if (this.sessionMemory.isCoolingDown(cooldownKey, now)) {
          this.recordBehaviorTrace(`module.${event.action}`, event.sourceModule, "Deduplicated (cooldown)");
          return;
        }
        const spec = resolveModuleActionReaction(event.action, event.priority, event.label);
        if (!spec) {
          this.recordBehaviorTrace(`module.${event.action}`, event.sourceModule, "Low priority (ignored)");
          return;
        }
        this.sessionMemory.markCooldown(cooldownKey, spec.cooldownMs, now);
        const applied = this.transition(spec.state, {
          expression: spec.expression,
          durationMs: spec.durationMs,
          force: event.priority === "important" && this.state !== "offline" && this.state !== "speaking",
          note: spec.note,
        });
        if (applied && spec.sequenceId) {
          this.triggerSequenceById(spec.sequenceId);
        }
        this.recordBehaviorTrace(
          `module.${event.action}`,
          event.sourceModule,
          applied ? spec.note : "Deferred to higher-priority state",
        );
        return;
      }
      case "graph.event": {
        this.idleEngine.recordMeaningfulActivity(now);
        if (!this.config.reactionsEnabled) {
          this.recordBehaviorTrace(`graph.${event.graph.action}`, "graph", "Quiet mode");
          return;
        }
        const decision = this.graphEngine.evaluate(event.graph, now);
        if (!decision) {
          this.recordBehaviorTrace(`graph.${event.graph.action}`, "graph", "Coalesced/routine");
          return;
        }
        if (decision.approachGraph) {
          // Glance toward the Neural Graph canvas region on the left/center
          this.gazeResolver.setTarget("ui_hover", -0.5, 0.1, {
            proximity: 0.85,
            ttlMs: decision.durationMs,
            nowMs: now,
          });
        }
        const applied = this.transition(decision.state, {
          expression: decision.expression,
          durationMs: decision.durationMs,
          force: decision.state === "excited" && this.state !== "offline" && this.state !== "speaking",
          note: decision.note,
        });
        if (applied) {
          this.triggerSequenceById(decision.sequenceId);
        }
        this.recordBehaviorTrace(
          `graph.${event.graph.action}`,
          "graph",
          applied ? decision.note : "Deferred to higher-priority state",
        );
        return;
      }
      case "media.ended": {
        const active = this.mediaEngine.getActiveMedia();
        if (active && active.mediaId === event.mediaId) {
          this.dispatchEvent({
            type: "media.state_changed",
            media: { ...active, state: "ended" },
          });
        }
        return;
      }
      case "media.state_changed": {
        const media = event.media;
        const prevMedia = this.mediaEngine.getActiveMedia();
        const switched =
          media.state === "playing" && (!prevMedia || prevMedia.mediaId !== media.mediaId);
        const switchCount = switched ? this.idleEngine.recordMediaSwitch(now) : 0;
        if (switched || media.state === "paused") {
          this.idleEngine.recordMeaningfulActivity(now);
        }

        const decision = this.mediaEngine.evaluate(media, now, this.config, switchCount);
        this.activeMediaMood = this.mediaEngine.isLoudConditionActive() ? "unimpressed" : null;
        this.reconcileMovementIntent();

        if (!decision) {
          this.emit();
          return;
        }

        if (decision.expression === null) {
          if (this.state === "annoyed" || this.state === "unimpressed" || this.state === "curious") {
            this.returnToUnderlyingState();
          } else {
            this.emit();
          }
          return;
        }

        // Priority conflict resolution:
        // Loud media can show an annoyed facial expression even during lower-priority states,
        // without overriding critical offline/error/speaking/listening/thinking states.
        const targetState: CharacterState = decision.isLoud
          ? "annoyed"
          : decision.expression === "relieved"
            ? "happy"
            : decision.expression === "unimpressed" || decision.expression === "side_eye"
              ? "unimpressed"
              : "curious";

        // Allow relief when calming down from loud media annoyance to replace annoyed/unimpressed cleanly
        const forceReplaceLoud =
          decision.expression === "relieved" &&
          (this.state === "annoyed" || this.state === "unimpressed");

        const applied = this.transition(targetState, {
          expression: decision.expression,
          clip: "Idle",
          durationMs: decision.durationMs,
          force: forceReplaceLoud,
          note: decision.note,
        });
        if (applied && decision.sequenceId) {
          this.triggerSequenceById(decision.sequenceId);
        }
        this.recordBehaviorTrace(
          `media.${media.state}`,
          media.sourceModule || this.currentModule,
          applied ? decision.note : "Media reaction deferred",
        );
        if (!applied) {
          // Even if a higher-priority chat state owns the expression, emit updated spatial/loud flags
          this.emit();
        }
        return;
      }
      case "article.hover_enter": {
        if (this.state === "speaking" || this.state === "thinking" || this.state === "offline") return;
        this.idleEngine.recordMeaningfulActivity(now);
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
          this.reconcileMovementIntent();
          this.transition("curious", {
            expression: "curious",
            clip: "Idle",
            force: true,
            note: "Reading article",
          });
        };
        if (this.hoveredArticle) {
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
    if (Math.abs(this.pointerX) < 0.001 && Math.abs(this.pointerY) < 0.001) {
      this.gazeResolver.clearTarget("cursor");
    } else {
      this.gazeResolver.setTarget("cursor", this.pointerX, this.pointerY, {
        proximity: 0.7,
        nowMs: this.nowFn(),
      });
    }
  }

  public setCursorPosition(
    clientX: number,
    clientY: number,
    mascotCx: number,
    mascotCy: number,
    viewportW: number,
    viewportH: number,
  ): void {
    this.gazeResolver.setCursorFromViewport(
      clientX,
      clientY,
      mascotCx,
      mascotCy,
      viewportW,
      viewportH,
      this.nowFn(),
    );
  }

  public clearCursorPosition(): void {
    this.pointerX = 0;
    this.pointerY = 0;
    this.gazeResolver.clearCursor();
  }

  public setGazeTarget(
    kind: Exclude<GazeTargetKind, "ambient">,
    nx: number,
    ny: number,
    options?: { proximity?: number; ttlMs?: number },
  ): void {
    this.gazeResolver.setTarget(kind, nx, ny, { ...options, nowMs: this.nowFn() });
  }

  public clearGazeTarget(kind: Exclude<GazeTargetKind, "ambient">): void {
    this.gazeResolver.clearTarget(kind);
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
    const now = this.nowFn();
    const force = options?.force ?? false;
    if (!force && this.stateExpiresAt > now && STATE_PRIORITY[nextState] < STATE_PRIORITY[this.state]) {
      return false;
    }
    if (
      !force &&
      (this.state === "speaking" || this.state === "listening" || this.state === "thinking" || this.state === "offline") &&
      STATE_PRIORITY[nextState] < STATE_PRIORITY[this.state]
    ) {
      return false;
    }
    this.state = nextState;
    const expr = options?.expression ?? STATE_DEFAULT_EXPRESSION[nextState];
    this.expression = expr;
    this.clip = options?.clip ?? EXPRESSION_LIBRARY[expr].clip ?? STATE_DEFAULT_CLIP[nextState] ?? "Idle";
    this.stateExpiresAt = options?.durationMs ? now + options.durationMs : 0;
    if (options?.note) this.lastReactionNote = options.note;
    if (nextState === "offline") {
      this.cancelActiveSequence();
    } else {
      this.startSequenceForEmotion(expr, nextState, false);
    }
    this.reconcileMovementIntent();
    this.emit();
    return true;
  }

  public previewExpression(expression: ExpressionId, durationMs = 5000): void {
    const recipe = EXPRESSION_LIBRARY[expression];
    if (!recipe) return;
    this.idleEngine.recordMeaningfulActivity(this.nowFn());
    this.state = "curious";
    this.expression = expression;
    this.clip = recipe.clip ?? "Idle";
    this.stateExpiresAt = durationMs > 0 ? this.nowFn() + durationMs : 0;
    this.lastReactionNote = `Preview: ${recipe.label}`;
    this.startSequenceForEmotion(expression, this.state, true);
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
    this.idleEngine.recordMeaningfulActivity(this.nowFn());
    return this.transition("greeting", {
      expression: "happy",
      clip: "Greeting",
      durationMs: 3000,
      force: true,
      note: "Welcome back",
    });
  }

  public handleUserClick(): void {
    const now = this.nowFn();
    this.idleEngine.recordMeaningfulActivity(now);
    this.recentClickTimestamps = this.recentClickTimestamps.filter((t) => now - t < 4200);
    this.recentClickTimestamps.push(now);

    if (this.state === "speaking") {
      this.transition("speaking", { expression: "mischievous", clip: "Speaking", force: true, note: "Still talking!" });
      return;
    }
    if (this.recentClickTimestamps.length >= 4) {
      this.recentClickTimestamps = [];
      this.transition("annoyed", {
        expression: "annoyed",
        durationMs: 3000,
        force: true,
        note: "Easy there!",
      });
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
    this.idleEngine.recordMeaningfulActivity(this.nowFn());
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
    if (this.state === "thinking") {
      this.transition("thinking", {
        expression: "focused",
        clip: "Thinking",
        force: true,
        note: "Queueing next thought",
      });
      return;
    }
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
    this.idleEngine.recordMeaningfulActivity(this.nowFn());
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
    const now = this.nowFn();
    this.clockSeconds += dt;

    // 1. Auto-expire transient reactions back to underlying contextual state (smooth emotion decay happens via morph lerp)
    if (this.stateExpiresAt > 0 && now >= this.stateExpiresAt && this.state !== "speaking") {
      this.stateExpiresAt = 0;
      this.returnToUnderlyingState();
    }

    // 2. Time-aware idle personality & autonomous wandering
    // Passive-engagement guard: do NOT get bored or wander away while media is actively playing!
    const activeMedia = this.mediaEngine.getActiveMedia();
    const isPassivelyWatchingMedia = Boolean(
      activeMedia && (activeMedia.state === "playing" || activeMedia.state === "resumed"),
    );
    if (
      this.tabVisible &&
      !isPassivelyWatchingMedia &&
      (this.state === "idle" || this.state === "sleepy") &&
      !this.hoveredArticle &&
      !this.activeMediaMood &&
      this.stateExpiresAt === 0
    ) {
      const idleBeat = this.idleEngine.evaluate(now, this.config);
      if (idleBeat) {
        const idleState: CharacterState =
          idleBeat.stage === "sleepy" || idleBeat.stage === "deep_rest" ? "sleepy" : "idle";
        this.state = idleState;
        this.expression = idleBeat.expression;
        this.clip = "Idle";
        this.stateExpiresAt = now + idleBeat.durationMs;
        this.lastReactionNote = idleBeat.note;
        this.startSequenceForEmotion(idleBeat.expression, idleState, false);

        // During contemplative / mildly_bored inactivity, occasionally drift to a safe perch
        if (
          !this.reducedMotion &&
          (idleBeat.stage === "contemplative" || idleBeat.stage === "mildly_bored")
        ) {
          const wander = this.locomotionEngine.chooseNextWanderAnchor(now, false);
          if (wander) {
            this.gazeResolver.setTarget("ui_hover", wander.lookDirection[0], wander.lookDirection[1], {
              proximity: 0.55,
              ttlMs: 1600,
              nowMs: now,
            });
            this.movementIntent = { mode: "idle_wander", anchor: wander.anchor };
          }
        }
        this.emit();
      }
    }

    // 2b. Evaluate active layered animation sequence & synchronized VFX/SFX cue markers
    let vfxDirty = false;
    if (this.activeVfx.length > 0) {
      const before = this.activeVfx.length;
      this.activeVfx = this.activeVfx.filter((c) => now < c.createdAtMs + c.durationMs);
      if (this.activeVfx.length !== before) vfxDirty = true;
    }

    let seqSample = NEUTRAL_SEQUENCE_SAMPLE;
    if (this.activeSequence && !this.reducedMotion) {
      this.seqElapsedSec += dt;
      const seq = this.activeSequence;

      if (this.config.vfxEnabled && this.config.vfxIntensity > 0.05) {
        seq.vfxCues.forEach((cue, idx) => {
          if (!this.seqFiredVfx.has(idx) && this.seqElapsedSec >= cue.atSec) {
            this.seqFiredVfx.add(idx);
            this.vfxNonce += 1;
            this.activeVfx = [
              ...this.activeVfx.slice(-5),
              {
                instanceId: `vfx-${this.vfxNonce}`,
                kind: cue.kind,
                layer: cue.layer,
                durationMs: cue.durationMs,
                intensity: (cue.intensity ?? 1) * this.config.vfxIntensity,
                createdAtMs: now,
              },
            ];
            vfxDirty = true;
          }
        });
      }

      if (this.config.soundEnabled && this.config.soundVolume > 0.01) {
        seq.sfxCues.forEach((cue, idx) => {
          if (!this.seqFiredSfx.has(idx) && this.seqElapsedSec >= cue.atSec) {
            this.seqFiredSfx.add(idx);
            this.soundEngine.play(cue.soundId, {
              volume: cue.volume,
              cooldownMs: cue.cooldownMs,
              nowMs: now,
            });
          }
        });
      }

      if (this.seqElapsedSec >= seq.durationSec) {
        this.activeSequence = null;
        this.seqElapsedSec = 0;
        this.seqFiredVfx.clear();
        this.seqFiredSfx.clear();
        vfxDirty = true;
      } else {
        seqSample = seq.sample(this.seqElapsedSec, seq.durationSec);
      }
    }
    if (vfxDirty) {
      this.emit();
    }

    const recipe = EXPRESSION_LIBRARY[this.expression] ?? EXPRESSION_LIBRARY.neutral;
    const targetMorphs: Record<string, number> = { ...recipe.morphs };
    for (const [k, v] of Object.entries(seqSample.morphOverlay)) {
      targetMorphs[k] = Math.max(targetMorphs[k] ?? 0, v);
    }

    // 3. Natural blinking via direct capsule optical aperture morphs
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
          const isDoubleBlink = this.rng() < 0.14;
          this.nextBlinkAt = isDoubleBlink
            ? this.clockSeconds + 0.24
            : this.clockSeconds + 2.6 + this.rng() * 3.6;
        } else {
          targetMorphs["Eye_L:blink"] = Math.max(targetMorphs["Eye_L:blink"] ?? 0, blinkWeight);
          targetMorphs["Eye_R:blink"] = Math.max(targetMorphs["Eye_R:blink"] ?? 0, blinkWeight);
        }
      }
    }

    // 4. Controlled lip-sync viseme modulation ONLY when actual TTS voice audio is speaking
    // (Never fabricate mouth lip-sync during text-only streamed answers)
    if (this.state === "speaking" && this.activeSpeechId !== null) {
      const energy = Math.max(0.18, this.speechAudioLevel);
      const t = this.clockSeconds;
      const syllable = Math.abs(Math.sin(t * 11.5)) * energy;
      const vowelCycle = (Math.sin(t * 4.3) + 1) * 0.5;
      targetMorphs["Mouth:viseme_aa"] = Math.min(0.95, syllable * (0.45 + 0.55 * vowelCycle));
      targetMorphs["Mouth:viseme_ee"] = Math.min(0.65, syllable * (1 - vowelCycle) * 0.7);
      targetMorphs["Mouth:viseme_oo"] = Math.min(0.55, Math.abs(Math.cos(t * 6.8)) * energy * 0.5);
    }

    // 5. Smooth emotion persistence & decay via adaptive morph blending
    // Faster onset for snappy reactions, gentler decay when relaxing back to neutral
    const isRelaxing = this.expression === "neutral" || this.expression === "relaxed" || this.expression === "sleepy";
    const morphRate = isRelaxing ? 6.2 : 10.5;
    const blendRate = this.reducedMotion ? 1.0 : Math.min(1, dt * morphRate);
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

    // 6. Unified eye-lead / head-follow gaze tracking (cursor, chat, article, media, ambient)
    const resolvedGaze = this.gazeResolver.step(dt, this.clockSeconds, now, {
      reducedMotion: this.reducedMotion,
      allowAmbientSaccades: this.state === "idle",
      rng: this.rng,
    });
    const baseGaze = recipe.eyeGaze ?? [0, 0];
    const tgtGazeX = baseGaze[0] + resolvedGaze.eyeGaze[0];
    const tgtGazeY = baseGaze[1] + resolvedGaze.eyeGaze[1];
    const gazeLerp = this.reducedMotion ? 1 : Math.min(1, dt * 14);
    this.currentEyeGaze = [
      this.currentEyeGaze[0] + (tgtGazeX - this.currentEyeGaze[0]) * gazeLerp,
      this.currentEyeGaze[1] + (tgtGazeY - this.currentEyeGaze[1]) * gazeLerp,
    ];

    const baseHead = recipe.headOffset ?? [0, 0, 0];
    const tgtHead: [number, number, number] = [
      baseHead[0] + seqSample.pitch + resolvedGaze.headFollow[0],
      baseHead[1] + seqSample.yaw + resolvedGaze.headFollow[1],
      baseHead[2] + seqSample.roll + resolvedGaze.headFollow[2],
    ];
    const headLerp = this.reducedMotion ? 1 : Math.min(1, dt * 6.5);
    this.currentHeadOffset = [
      this.currentHeadOffset[0] + (tgtHead[0] - this.currentHeadOffset[0]) * headLerp,
      this.currentHeadOffset[1] + (tgtHead[1] - this.currentHeadOffset[1]) * headLerp,
      this.currentHeadOffset[2] + (tgtHead[2] - this.currentHeadOffset[2]) * headLerp,
    ];

    const tgtBlush = recipe.blush ?? 0;
    this.currentBlush = this.currentBlush + (tgtBlush - this.currentBlush) * blendRate;

    // 7. Layered, non-periodic organic levitation (never a robotic elevator loop)
    const motionScale = this.reducedMotion
      ? 0
      : this.idleEngine.getMotionScale(this.idleEngine.getStage()) * this.config.movementIntensity;
    const t = this.clockSeconds;
    const breathY = (Math.sin(t * 1.55) * 0.036 + Math.sin(t * 0.67 + 1.1) * 0.014) * motionScale;
    const driftX = (Math.sin(t * 0.72) * 0.026 + Math.cos(t * 0.43 + 0.5) * 0.012) * motionScale;
    const swayRoll = (Math.sin(t * 0.92 + 0.6) * 0.026 + Math.sin(t * 0.39) * 0.01) * motionScale;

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
      seqOffset: [seqSample.offsetX, seqSample.offsetY, seqSample.offsetZ],
      seqScale: [seqSample.scaleX, seqSample.scaleY],
      blush: this.currentBlush,
      isSpeaking: this.state === "speaking",
    };
  }
}

/** Singleton authoritative controller shared across AOI web companion surfaces. */
export const fridayCharacterController = new FridayCharacterController({ persistConfig: true });
