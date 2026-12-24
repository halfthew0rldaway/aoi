/**
 * Deterministic greeting & interaction state machine for Friday Island.
 *
 * Prevents repeated greetings when:
 * - Chrome (or any browser/app) loses and regains focus
 * - A window moves between monitors
 * - Tabs switch or a window is restored from minimize
 * - The user briefly clicks Friday itself
 * - Friday Desktop restarts on the same local calendar day
 */

export type GreetingMachineState =
  | "idle"
  | "observing"
  | "first_interaction"
  | "greeting_pending"
  | "greeting_active"
  | "conversation_active"
  | "temporarily_hidden"
  | "cooldown";

export interface GreetingSignal {
  type:
    | "app_boot"
    | "focus_change"
    | "window_move"
    | "window_restore"
    | "tab_switch"
    | "greeting_shown"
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

export function getLocalDateKey(date = new Date()): string {
  const y = date.getFullYear();
  const m = String(date.getMonth() + 1).padStart(2, "0");
  const d = String(date.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

export const GREETING_COOLDOWN_MS = 10 * 60 * 1000; // 10 min after dismiss
export const FOCUS_REENTRY_SUPPRESS_MS = 30 * 60 * 1000; // never re-greet same app within 30 min

export class GreetingStateMachine {
  private state: GreetingMachineState = "idle";
  private lastGreetedDate = "";
  private cooldownUntilMs = 0;
  private lastActiveAppId = "";
  private greetedAppsAtMs = new Map<string, number>();

  constructor(initialLastWelcomeDate = "") {
    this.lastGreetedDate = initialLastWelcomeDate;
  }

  getState(): GreetingMachineState {
    return this.state;
  }

  getLastWelcomeDate(): string {
    return this.lastGreetedDate;
  }

  /**
   * Process an interaction signal and return whether a greeting SHOULD fire now.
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

    if (sig.type === "greeting_dismissed") {
      this.state = "cooldown";
      this.cooldownUntilMs = sig.nowMs + GREETING_COOLDOWN_MS;
      return { shouldGreet: false, nextState: this.state, reason: "user_dismissed" };
    }

    if (sig.type === "greeting_shown") {
      this.state = "greeting_active";
      this.lastGreetedDate = sig.localDateKey;
      if (sig.appId) {
        this.greetedAppsAtMs.set(sig.appId, sig.nowMs);
      }
      return { shouldGreet: false, nextState: this.state, reason: "greeting_active" };
    }

    // Never greet on window moves, tab switches, or window restores!
    if (sig.type === "window_move" || sig.type === "window_restore" || sig.type === "tab_switch") {
      if (this.state === "idle") this.state = "observing";
      return { shouldGreet: false, nextState: this.state, reason: `suppressed_${sig.type}` };
    }

    // Daily session-aware boot welcome (persisted local date prevents restart spam!)
    if (sig.type === "app_boot") {
      const seenDate = sig.lastWelcomeDate || this.lastGreetedDate;
      if (seenDate === sig.localDateKey) {
        this.state = "observing";
        return { shouldGreet: false, nextState: this.state, reason: "already_greeted_today" };
      }
      if (sig.nowMs < this.cooldownUntilMs) {
        this.state = "cooldown";
        return { shouldGreet: false, nextState: this.state, reason: "cooldown_active" };
      }
      this.state = "greeting_pending";
      this.lastGreetedDate = sig.localDateKey;
      return { shouldGreet: true, nextState: this.state, reason: "new_daily_session" };
    }

    // Focus change: NEVER automatically greet when returning to Chrome, browsers, Friday self,
    // or any app already seen in this session!
    if (sig.type === "focus_change") {
      if (sig.isFridaySelf || !sig.appId) {
        return { shouldGreet: false, nextState: this.state, reason: "self_or_empty" };
      }
      if (sig.nowMs < this.cooldownUntilMs) {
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
      const lastGreet = this.greetedAppsAtMs.get(sig.appId);
      if (lastGreet !== undefined && sig.nowMs - lastGreet < FOCUS_REENTRY_SUPPRESS_MS) {
        this.state = "observing";
        return { shouldGreet: false, nextState: this.state, reason: "app_recently_greeted" };
      }
      // Focus changes alone enter observing — never pop unsolicited greetings on ordinary Alt+Tab!
      this.state = this.state === "idle" ? "first_interaction" : "observing";
      return { shouldGreet: false, nextState: this.state, reason: "focus_change_silent" };
    }

    return { shouldGreet: false, nextState: this.state, reason: "noop" };
  }
}
