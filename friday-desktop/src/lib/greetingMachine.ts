/**
 * Deterministic Greeting Policy Engine & Continuity State Machine for Friday Island.
 *
 * Fundamentally separates DETECTION (what happened) from POLICY (should Friday say anything):
 * - ONLY `process_started` (genuinely new process instance, first window, post-startup baseline)
 *   or verified `long_absence_return` is eligible for a greeting!
 * - `window_created`, `window_activated`, `window_deactivated`, `foreground_changed`,
 *   `monitor_changed`, `window_moved`, `window_minimized`, `window_restored`,
 *   `window_destroyed`, and `process_exited` NEVER trigger a greeting by themselves!
 * - Persists greeting history, per-app/per-category cooldowns, global cooldown, hourly caps,
 *   dismissal cooldown, and recent phrases across Friday restarts.
 */
import type { MascotPersonality } from "../types";
import { selectContextualGreeting } from "./greetingVariations";

export type GreetingMachineState =
  | "idle"
  | "observing"
  | "first_interaction"
  | "greeting_pending"
  | "greeting_active"
  | "conversation_active"
  | "temporarily_hidden"
  | "cooldown";

export type LifecycleEventKind =
  | "process_started"
  | "process_exited"
  | "window_created"
  | "window_destroyed"
  | "window_activated"
  | "window_deactivated"
  | "foreground_changed"
  | "monitor_changed"
  | "window_moved"
  | "window_minimized"
  | "window_restored"
  | "display_topology_changed";

export interface GreetingSignal {
  type:
    | "app_boot"
    | "focus_change"
    | "window_move"
    | "window_restore"
    | "tab_switch"
    | "greeting_shown"
    | "greeting_ended"
    | "greeting_dismissed"
    | "conversation_start"
    | "conversation_end"
    | "explicit_wave"
    | "hide"
    | "show";
  appId?: string;
  category?: string;
  isFridaySelf?: boolean;
  nowMs: number;
  localDateKey: string;
  lastWelcomeDate?: string;
}

export interface PolicyLifecycleInput {
  eventType: LifecycleEventKind;
  appId: string;
  displayName: string;
  category?: string;
  processInstanceId?: string;
  appSessionId?: string;
  processLifetimeMs?: number;
  activeDurationMs?: number;
  isInitialSnapshot?: boolean;
  isFridaySelf?: boolean;
  isFullscreenOrGame?: boolean;
  personality?: MascotPersonality;
  absenceDurationMs?: number;
  nowMs: number;
  localDateKey: string;
  hourOfDay?: number;
  rng?: () => number;
}

export interface GreetingDecision {
  shouldGreet: boolean;
  reason: string;
  nextState: GreetingMachineState;
  text?: string;
  eventId?: string;
}

export interface PersistedGreetingHistory {
  lastGreetedDate: string;
  globalLastGreetedAtMs: number;
  cooldownUntilMs: number;
  perAppLastGreetedAtMs: Record<string, number>;
  perCategoryLastGreetedAtMs: Record<string, number>;
  greetedProcessInstances: string[];
  greetedSessionIds: string[];
  recentGreetingTimestamps: number[];
  recentTexts: string[];
}

export const GREETING_POLICY_STORAGE_KEY = "friday.desktop.greeting_policy.v1";
export const GREETING_COOLDOWN_MS = 10 * 60 * 1000; // 10 min after dismiss
export const GLOBAL_GREETING_COOLDOWN_MS = 2 * 60 * 1000; // 2 min global minimum spacing
export const PER_APP_COOLDOWN_MS = 45 * 60 * 1000; // never re-greet same app within 45 min
export const PER_CATEGORY_COOLDOWN_MS = 15 * 60 * 1000; // avoid back-to-back same-category spam
export const LONG_ABSENCE_THRESHOLD_MS = 45 * 60 * 1000; // 45 min genuine inactivity before return greet
export const MAX_GREETINGS_PER_HOUR = 4;
export const FOCUS_REENTRY_SUPPRESS_MS = 30 * 60 * 1000;

const MAX_REMEMBERED_IDS = 128;
const MAX_RECENT_TEXTS = 10;

export function getLocalDateKey(date = new Date()): string {
  const y = date.getFullYear();
  const m = String(date.getMonth() + 1).padStart(2, "0");
  const d = String(date.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

function emptyHistory(lastWelcomeDate = ""): PersistedGreetingHistory {
  return {
    lastGreetedDate: lastWelcomeDate,
    globalLastGreetedAtMs: 0,
    cooldownUntilMs: 0,
    perAppLastGreetedAtMs: {},
    perCategoryLastGreetedAtMs: {},
    greetedProcessInstances: [],
    greetedSessionIds: [],
    recentGreetingTimestamps: [],
    recentTexts: [],
  };
}

export function loadPersistedGreetingHistory(fallbackDate = ""): PersistedGreetingHistory {
  try {
    const raw = localStorage.getItem(GREETING_POLICY_STORAGE_KEY);
    if (!raw) return emptyHistory(fallbackDate);
    const parsed = JSON.parse(raw) as Partial<PersistedGreetingHistory>;
    return {
      lastGreetedDate: typeof parsed.lastGreetedDate === "string" ? parsed.lastGreetedDate : fallbackDate,
      globalLastGreetedAtMs: Number(parsed.globalLastGreetedAtMs) || 0,
      cooldownUntilMs: Number(parsed.cooldownUntilMs) || 0,
      perAppLastGreetedAtMs:
        parsed.perAppLastGreetedAtMs && typeof parsed.perAppLastGreetedAtMs === "object"
          ? parsed.perAppLastGreetedAtMs
          : {},
      perCategoryLastGreetedAtMs:
        parsed.perCategoryLastGreetedAtMs && typeof parsed.perCategoryLastGreetedAtMs === "object"
          ? parsed.perCategoryLastGreetedAtMs
          : {},
      greetedProcessInstances: Array.isArray(parsed.greetedProcessInstances)
        ? parsed.greetedProcessInstances.slice(-MAX_REMEMBERED_IDS).map(String)
        : [],
      greetedSessionIds: Array.isArray(parsed.greetedSessionIds)
        ? parsed.greetedSessionIds.slice(-MAX_REMEMBERED_IDS).map(String)
        : [],
      recentGreetingTimestamps: Array.isArray(parsed.recentGreetingTimestamps)
        ? parsed.recentGreetingTimestamps.map(Number).filter((n) => Number.isFinite(n))
        : [],
      recentTexts: Array.isArray(parsed.recentTexts)
        ? parsed.recentTexts.slice(-MAX_RECENT_TEXTS).map(String)
        : [],
    };
  } catch {
    return emptyHistory(fallbackDate);
  }
}

export function savePersistedGreetingHistory(history: PersistedGreetingHistory): void {
  try {
    localStorage.setItem(GREETING_POLICY_STORAGE_KEY, JSON.stringify(history));
  } catch {
    // Ignore restricted storage environments
  }
}

function pushBounded(list: string[], value: string, maxLen: number): string[] {
  if (!value) return list;
  const filtered = list.filter((item) => item !== value);
  filtered.push(value);
  return filtered.length > maxLen ? filtered.slice(-maxLen) : filtered;
}

export class GreetingStateMachine {
  private state: GreetingMachineState = "idle";
  private history: PersistedGreetingHistory;
  private persistEnabled: boolean;
  private lastActiveAppId = "";
  private seenStartupApps = new Set<string>();

  constructor(initialLastWelcomeDate = "", opts?: { persist?: boolean; history?: PersistedGreetingHistory }) {
    this.persistEnabled = Boolean(opts?.persist);
    this.history = opts?.history
      ? { ...opts.history }
      : this.persistEnabled
        ? loadPersistedGreetingHistory(initialLastWelcomeDate)
        : emptyHistory(initialLastWelcomeDate);
    if (initialLastWelcomeDate && !this.history.lastGreetedDate) {
      this.history.lastGreetedDate = initialLastWelcomeDate;
    }
  }

  getState(): GreetingMachineState {
    return this.state;
  }

  getLastWelcomeDate(): string {
    return this.history.lastGreetedDate;
  }

  getHistory(): PersistedGreetingHistory {
    return {
      ...this.history,
      perAppLastGreetedAtMs: { ...this.history.perAppLastGreetedAtMs },
      perCategoryLastGreetedAtMs: { ...this.history.perCategoryLastGreetedAtMs },
      greetedProcessInstances: [...this.history.greetedProcessInstances],
      greetedSessionIds: [...this.history.greetedSessionIds],
      recentGreetingTimestamps: [...this.history.recentGreetingTimestamps],
      recentTexts: [...this.history.recentTexts],
    };
  }

  private persist(): void {
    if (this.persistEnabled) savePersistedGreetingHistory(this.history);
  }

  private hourlyCount(nowMs: number): number {
    const cutoff = nowMs - 60 * 60 * 1000;
    this.history.recentGreetingTimestamps = this.history.recentGreetingTimestamps.filter((t) => t > cutoff);
    return this.history.recentGreetingTimestamps.length;
  }

  private recordGreeting(
    nowMs: number,
    localDateKey: string,
    opts?: { appId?: string; category?: string; processInstanceId?: string; appSessionId?: string; text?: string },
  ): void {
    this.history.lastGreetedDate = localDateKey;
    this.history.globalLastGreetedAtMs = nowMs;
    this.history.recentGreetingTimestamps.push(nowMs);
    this.hourlyCount(nowMs);
    if (opts?.appId) {
      this.history.perAppLastGreetedAtMs[opts.appId] = nowMs;
    }
    if (opts?.category) {
      this.history.perCategoryLastGreetedAtMs[opts.category] = nowMs;
    }
    if (opts?.processInstanceId) {
      this.history.greetedProcessInstances = pushBounded(
        this.history.greetedProcessInstances,
        opts.processInstanceId,
        MAX_REMEMBERED_IDS,
      );
    }
    if (opts?.appSessionId) {
      this.history.greetedSessionIds = pushBounded(
        this.history.greetedSessionIds,
        opts.appSessionId,
        MAX_REMEMBERED_IDS,
      );
    }
    if (opts?.text) {
      this.history.recentTexts = pushBounded(this.history.recentTexts, opts.text, MAX_RECENT_TEXTS);
    }
    this.persist();
  }

  /**
   * Authoritative policy evaluator for typed native lifecycle events.
   * ONLY genuinely new `process_started` events (post-baseline) may greet!
   */
  evaluateLifecycleEvent(input: PolicyLifecycleInput): GreetingDecision {
    const { eventType, appId, category = "general", nowMs, localDateKey } = input;

    // 1. Seed initial baseline snapshot silently — NEVER greet already-open apps on Friday boot!
    if (input.isInitialSnapshot) {
      if (appId) this.seenStartupApps.add(appId);
      if (input.processInstanceId) {
        this.history.greetedProcessInstances = pushBounded(
          this.history.greetedProcessInstances,
          input.processInstanceId,
          MAX_REMEMBERED_IDS,
        );
      }
      this.state = "observing";
      return { shouldGreet: false, reason: "startup_baseline_seeded", nextState: this.state };
    }

    // 2. Non-launch lifecycle events MUST NEVER trigger a greeting by themselves!
    if (eventType !== "process_started") {
      if (eventType === "window_activated" || eventType === "foreground_changed") {
        this.lastActiveAppId = appId || this.lastActiveAppId;
      }
      return {
        shouldGreet: false,
        reason: `event_not_eligible:${eventType}`,
        nextState: this.state,
      };
    }

    // 3. Respect hidden, self, conversation, active greeting, and game suppression
    if (this.state === "temporarily_hidden") {
      return { shouldGreet: false, reason: "suppressed_hidden", nextState: this.state };
    }
    if (input.isFridaySelf || !appId || appId === "system") {
      return { shouldGreet: false, reason: "self_or_system", nextState: this.state };
    }
    if (this.state === "conversation_active" || this.state === "greeting_active") {
      return { shouldGreet: false, reason: "already_interacting", nextState: this.state };
    }
    if (nowMs < this.history.cooldownUntilMs) {
      this.state = "cooldown";
      return { shouldGreet: false, reason: "dismiss_cooldown_active", nextState: this.state };
    }

    // 4. Never greet duplicate process instances or already-greeted sessions!
    if (
      input.processInstanceId &&
      this.history.greetedProcessInstances.includes(input.processInstanceId)
    ) {
      return { shouldGreet: false, reason: "process_already_greeted", nextState: this.state };
    }
    if (input.appSessionId && this.history.greetedSessionIds.includes(input.appSessionId)) {
      return { shouldGreet: false, reason: "session_already_greeted", nextState: this.state };
    }

    // 5. Never greet apps with long existing active duration (process wasn't newly started for user)
    if (typeof input.activeDurationMs === "number" && input.activeDurationMs > 5 * 60_000) {
      return { shouldGreet: false, reason: "existing_active_duration", nextState: this.state };
    }

    // 6. System utility noise & frequency caps
    if (category === "system") {
      return { shouldGreet: false, reason: "system_app_silent", nextState: this.state };
    }
    if (
      this.history.globalLastGreetedAtMs > 0 &&
      nowMs - this.history.globalLastGreetedAtMs < GLOBAL_GREETING_COOLDOWN_MS
    ) {
      return { shouldGreet: false, reason: "global_cooldown_active", nextState: this.state };
    }
    if (this.hourlyCount(nowMs) >= MAX_GREETINGS_PER_HOUR) {
      return { shouldGreet: false, reason: "hourly_frequency_cap", nextState: this.state };
    }
    const lastApp = this.history.perAppLastGreetedAtMs[appId];
    if (lastApp !== undefined && nowMs - lastApp < PER_APP_COOLDOWN_MS) {
      return { shouldGreet: false, reason: "per_app_cooldown_active", nextState: this.state };
    }
    const lastCat = this.history.perCategoryLastGreetedAtMs[category];
    if (lastCat !== undefined && nowMs - lastCat < PER_CATEGORY_COOLDOWN_MS) {
      return { shouldGreet: false, reason: "per_category_cooldown_active", nextState: this.state };
    }

    const isLongReturn =
      typeof input.absenceDurationMs === "number" &&
      input.absenceDurationMs >= LONG_ABSENCE_THRESHOLD_MS;
    const text = selectContextualGreeting({
      category,
      appDisplayName: input.displayName,
      personality: input.personality,
      reason: isLongReturn ? "long_absence_return" : "process_launch",
      hourOfDay: input.hourOfDay,
      recentTexts: this.history.recentTexts,
      rng: input.rng,
    });
    this.recordGreeting(nowMs, localDateKey, {
      appId,
      category,
      processInstanceId: input.processInstanceId,
      appSessionId: input.appSessionId,
      text,
    });
    this.state = "greeting_active";
    this.lastActiveAppId = appId;
    return {
      shouldGreet: true,
      reason: isLongReturn ? "long_absence_launch" : "new_process_started",
      nextState: this.state,
      text,
      eventId: category === "gaming" ? "app.game_launch" : "app.focus_launch",
    };
  }

  /**
   * Backward-compatible transition handler for UI/session signals.
   */
  transition(sig: GreetingSignal): { shouldGreet: boolean; nextState: GreetingMachineState; reason: string } {
    if (sig.type === "hide") {
      this.state = "temporarily_hidden";
      return { shouldGreet: false, nextState: this.state, reason: "hidden" };
    }
    if (sig.type === "show" && this.state === "temporarily_hidden") {
      this.state = "observing";
      return { shouldGreet: false, nextState: this.state, reason: "shown" };
    }
    if (this.state === "temporarily_hidden") {
      return { shouldGreet: false, nextState: this.state, reason: "suppressed_hidden" };
    }

    if (sig.type === "conversation_start") {
      this.state = "conversation_active";
      return { shouldGreet: false, nextState: this.state, reason: "conversation_active" };
    }
    if (sig.type === "conversation_end" && this.state === "conversation_active") {
      this.state = "observing";
      return { shouldGreet: false, nextState: this.state, reason: "conversation_ended" };
    }

    if (sig.type === "explicit_wave") {
      this.state = "greeting_active";
      return { shouldGreet: true, nextState: this.state, reason: "explicit_user_request" };
    }

    if (sig.type === "greeting_ended") {
      if (this.state === "greeting_active" || this.state === "greeting_pending") {
        this.state = "observing";
      }
      return { shouldGreet: false, nextState: this.state, reason: "greeting_ended" };
    }

    if (sig.type === "greeting_dismissed") {
      this.state = "cooldown";
      this.history.cooldownUntilMs = sig.nowMs + GREETING_COOLDOWN_MS;
      this.persist();
      return { shouldGreet: false, nextState: this.state, reason: "user_dismissed" };
    }

    if (sig.type === "greeting_shown") {
      this.state = "greeting_active";
      this.recordGreeting(sig.nowMs, sig.localDateKey, { appId: sig.appId, category: sig.category });
      return { shouldGreet: false, nextState: this.state, reason: "greeting_active" };
    }

    if (sig.type === "window_move" || sig.type === "window_restore" || sig.type === "tab_switch") {
      if (this.state === "idle") this.state = "observing";
      return { shouldGreet: false, nextState: this.state, reason: `suppressed_${sig.type}` };
    }

    if (sig.type === "app_boot") {
      const seenDate = sig.lastWelcomeDate || this.history.lastGreetedDate;
      if (seenDate === sig.localDateKey) {
        this.state = "observing";
        return { shouldGreet: false, nextState: this.state, reason: "already_greeted_today" };
      }
      if (sig.nowMs < this.history.cooldownUntilMs) {
        this.state = "cooldown";
        return { shouldGreet: false, nextState: this.state, reason: "cooldown_active" };
      }
      this.state = "greeting_pending";
      this.history.lastGreetedDate = sig.localDateKey;
      this.persist();
      return { shouldGreet: true, nextState: this.state, reason: "new_daily_session" };
    }

    if (sig.type === "focus_change") {
      if (sig.isFridaySelf || !sig.appId) {
        return { shouldGreet: false, nextState: this.state, reason: "self_or_empty" };
      }
      if (sig.nowMs < this.history.cooldownUntilMs) {
        this.state = "cooldown";
        return { shouldGreet: false, nextState: this.state, reason: "cooldown_active" };
      }
      if (this.state === "conversation_active" || this.state === "greeting_active") {
        return { shouldGreet: false, nextState: this.state, reason: "already_interacting" };
      }
      const prevApp = this.lastActiveAppId;
      this.lastActiveAppId = sig.appId;
      if (sig.appId === prevApp) {
        return { shouldGreet: false, nextState: this.state, reason: "same_app_refocus" };
      }
      if (sig.category === "research" || sig.category === "general" || sig.category === "unknown") {
        this.state = "observing";
        return { shouldGreet: false, nextState: this.state, reason: "browser_or_general_silent" };
      }
      const lastGreet = this.history.perAppLastGreetedAtMs[sig.appId];
      if (lastGreet !== undefined && sig.nowMs - lastGreet < FOCUS_REENTRY_SUPPRESS_MS) {
        this.state = "observing";
        return { shouldGreet: false, nextState: this.state, reason: "app_recently_greeted" };
      }
      this.state = this.state === "idle" ? "first_interaction" : "observing";
      return { shouldGreet: false, nextState: this.state, reason: "focus_change_silent" };
    }

    return { shouldGreet: false, nextState: this.state, reason: "noop" };
  }
}
