import type {
  DesktopSettings,
  FridayExpression,
  MascotPersonality,
  MascotPose,
  MascotVisibility,
} from "../types";

export type MascotPriority = "low" | "normal" | "high" | "urgent";

export type MascotMessageCategory =
  | "welcome"
  | "reaction"
  | "activity"
  | "reminder"
  | "milestone"
  | "system"
  | "preview";

export type MascotEventId =
  | "welcome.first_launch"
  | "welcome.morning"
  | "welcome.afternoon"
  | "welcome.evening"
  | "welcome.night"
  | "welcome.returning"
  | "app.game_launch"
  | "app.focus_launch"
  | "app.closed"
  | "activity.focus_start"
  | "activity.focus_complete"
  | "activity.task_complete"
  | "activity.water_goal"
  | "activity.return_from_idle"
  | "activity.break_gentle"
  | "activity.break_strong"
  | "friday.listening"
  | "friday.processing"
  | "friday.working"
  | "friday.waiting"
  | "friday.attention"
  | "friday.confused"
  | "friday.recovery"
  | "friday.interrupted"
  | "friday.idle"
  | "friday.done"
  | "friday.error"
  | "friday.offline"
  | "friday.reconnected"
  | "presence.away"
  | "presence.returning_context"
  | "system.resource_warn"
  | "system.battery_low"
  | "mascot.goodbye"
  | "mascot.peek";

export type MascotActionKind =
  | "open_chat"
  | "open_activity"
  | "open_focus"
  | "open_todo"
  | "open_device"
  | "open_settings_mascot"
  | "take_break"
  | "dismiss";

export interface MascotActionSpec {
  label: string;
  kind: MascotActionKind;
}

export interface MascotMessageItem {
  id: string;
  eventId: MascotEventId;
  category: MascotMessageCategory;
  priority: MascotPriority;
  text: string;
  pose: MascotPose;
  expression: FridayExpression;
  durationMs: number;
  instant: boolean;
  cooldownMs: number;
  expiresAtMs: number;
  action?: MascotActionSpec;
  snoozeMinutes?: number;
  expandable?: boolean;
  compactOnly?: boolean;
}

export interface ReactionContext {
  appName?: string;
  durationLabel?: string;
  detail?: string;
  batteryPct?: number;
}

interface CatalogEntry {
  category: MascotMessageCategory;
  priority: MascotPriority;
  pose: MascotPose;
  expression: FridayExpression;
  cooldownMs: number;
  instant?: boolean;
  action?: MascotActionSpec;
  variants: Record<MascotPersonality, string[]>;
}

const PRIORITY_RANK: Record<MascotPriority, number> = {
  low: 1,
  normal: 2,
  high: 3,
  urgent: 4,
};

export const MASCOT_CATALOG: Record<MascotEventId, CatalogEntry> = {
  "welcome.first_launch": {
    category: "welcome",
    priority: "normal",
    pose: "welcome",
    expression: "happy",
    cooldownMs: 60_000,
    variants: {
      calm: ["Hello. Friday is ready when you need me."],
      friendly: ["Hi! I'm Friday. Everything is set up and ready to go."],
      playful: ["Hey there! Friday is online and ready to roll."],
    },
  },
  "welcome.morning": {
    category: "welcome",
    priority: "normal",
    pose: "welcome",
    expression: "happy",
    cooldownMs: 60_000,
    variants: {
      calm: [
        "Good morning. Everything is ready.",
        "Morning. Ready for today's work.",
        "Morning. Quietly standing by.",
      ],
      friendly: [
        "Morning! Ready for today?",
        "Hey, good morning. Everything is ready.",
        "Morning — what are we starting with?",
      ],
      playful: [
        "Morning! Let's get a good start today.",
        "Rise and shine — Friday is ready.",
        "Morning! Coffee first or straight into it?",
      ],
    },
  },
  "welcome.afternoon": {
    category: "welcome",
    priority: "normal",
    pose: "welcome",
    expression: "happy",
    cooldownMs: 60_000,
    variants: {
      calm: [
        "Good afternoon. Friday is ready.",
        "Welcome back. Systems are ready.",
        "Afternoon. Standing by when you need me.",
      ],
      friendly: [
        "Hey, welcome back!",
        "Good afternoon! Everything is ready.",
        "Hey — how's the afternoon going?",
      ],
      playful: [
        "Welcome back! Ready for round two?",
        "Hey! Let's get things moving.",
        "Afternoon! What's on deck?",
      ],
    },
  },
  "welcome.evening": {
    category: "welcome",
    priority: "normal",
    pose: "welcome",
    expression: "happy",
    cooldownMs: 60_000,
    variants: {
      calm: [
        "Good evening. Friday is up and running.",
        "Welcome back. Calm evening ahead.",
        "Evening. Ready whenever you need a hand.",
      ],
      friendly: [
        "Good evening!",
        "Hey, welcome back. Friday is up and running.",
        "Evening — winding down or jumping into something?",
      ],
      playful: [
        "Evening! Ready to wrap things up or dive in?",
        "Hey there! Evening shift activated.",
        "Good evening — what are we tackling tonight?",
      ],
    },
  },
  "welcome.night": {
    category: "welcome",
    priority: "normal",
    pose: "greeting",
    expression: "sleepy",
    cooldownMs: 60_000,
    variants: {
      calm: [
        "Working late. Friday is here when needed.",
        "Quiet hours ready. Welcome back.",
        "Still up? Keeping things quiet tonight.",
      ],
      friendly: [
        "Late session? I'm right here if you need help.",
        "You're back. Keeping things quiet tonight.",
        "Working late? Let me know if you need a hand.",
      ],
      playful: [
        "Night owl mode engaged. I've got the quiet notch ready.",
        "Burning the midnight oil? I'm on standby.",
        "Late night crew — keeping notifications hush for you.",
      ],
    },
  },
  "welcome.returning": {
    category: "welcome",
    priority: "normal",
    pose: "welcome",
    expression: "happy",
    cooldownMs: 60_000,
    variants: {
      calm: [
        "You're back. Everything is ready.",
        "Friday is up and running.",
        "Welcome back. Ready when you are.",
      ],
      friendly: [
        "Hey, welcome back!",
        "Hey! Let's get started.",
        "Good to see you back — ready when you are.",
      ],
      playful: [
        "You're back! Missed anything fun?",
        "Friday reporting in — ready to go!",
        "Back at the desk! What's first?",
      ],
    },
  },
  "app.game_launch": {
    category: "reaction",
    priority: "low",
    pose: "peek",
    expression: "happy",
    cooldownMs: 120_000,
    action: { label: "Stats", kind: "open_device" },
    variants: {
      calm: ["{app} detected. Quiet mode active.", "Switching to Game Mode for {app}."],
      friendly: ["{app}? Have fun!", "Enjoy {app}. I'll keep alerts quiet."],
      playful: ["{app} time! Good luck out there.", "Locking in for {app} — have a blast!"],
    },
  },
  "app.focus_launch": {
    category: "reaction",
    priority: "low",
    pose: "peek",
    expression: "curious",
    cooldownMs: 180_000,
    action: { label: "Focus", kind: "open_focus" },
    variants: {
      calm: ["Focus mode ready for {app}."],
      friendly: ["Opening {app}. Ready to focus?"],
      playful: ["Back in {app}! Let's build something solid."],
    },
  },
  "app.closed": {
    category: "reaction",
    priority: "low",
    pose: "peek",
    expression: "neutral",
    cooldownMs: 180_000,
    variants: {
      calm: ["{app} closed. Returning to idle mode."],
      friendly: ["Wrapped up {app}? Nice."],
      playful: ["GG on {app}. Back to the desktop!"],
    },
  },
  "activity.focus_start": {
    category: "activity",
    priority: "low",
    pose: "peek",
    expression: "listening",
    cooldownMs: 30_000,
    action: { label: "Timer", kind: "open_focus" },
    variants: {
      calm: ["Focus session started. Alerts minimized."],
      friendly: ["Focus started. I'll keep things quiet."],
      playful: ["Timer rolling — deep work mode on!"],
    },
  },
  "activity.focus_complete": {
    category: "milestone",
    priority: "normal",
    pose: "celebration",
    expression: "excited",
    cooldownMs: 10_000,
    action: { label: "Focus", kind: "open_focus" },
    variants: {
      calm: ["Focus session complete. Well done.", "Session finished. Consider a brief pause."],
      friendly: ["Nice work. You've finished another session.", "Session done! Good stretch break ahead."],
      playful: ["Boom! Another focus session in the books.", "Nailed that session! Time to unclench your shoulders."],
    },
  },
  "activity.task_complete": {
    category: "milestone",
    priority: "low",
    pose: "happy",
    expression: "happy",
    cooldownMs: 15_000,
    action: { label: "Tasks", kind: "open_todo" },
    variants: {
      calm: ["Task completed."],
      friendly: ["Nice — one more task checked off."],
      playful: ["Checked off! Keep that momentum going."],
    },
  },
  "activity.water_goal": {
    category: "milestone",
    priority: "normal",
    pose: "celebration",
    expression: "excited",
    cooldownMs: 60_000,
    variants: {
      calm: ["Daily water goal reached."],
      friendly: ["You hit your daily water goal. Nice!"],
      playful: ["Hydration goal unlocked! Nicely done."],
    },
  },
  "activity.return_from_idle": {
    category: "activity",
    priority: "low",
    pose: "peek",
    expression: "happy",
    cooldownMs: 300_000,
    action: { label: "Activity", kind: "open_activity" },
    variants: {
      calm: ["Welcome back from break.", "You're back. Ready when you are.", "Back at the desk."],
      friendly: ["Welcome back. Hope that break helped.", "There you are. Ready to pick back up?", "Good to see you back."],
      playful: ["Hey, welcome back! Ready to jump in?", "Recharged and back at it?", "Welcome back — missed you!"],
    },
  },
  "activity.break_gentle": {
    category: "reminder",
    priority: "normal",
    pose: "reminder",
    expression: "curious",
    cooldownMs: 600_000,
    action: { label: "Take a break", kind: "take_break" },
    variants: {
      calm: ["You've been in {app} for {duration}. A short pause might help."],
      friendly: ["You've been at {app} for {duration}. Maybe take a little break?"],
      playful: ["{duration} straight in {app}! Good time to stretch for a minute."],
    },
  },
  "activity.break_strong": {
    category: "reminder",
    priority: "high",
    pose: "reminder",
    expression: "surprised",
    cooldownMs: 600_000,
    action: { label: "Take a break", kind: "take_break" },
    variants: {
      calm: ["{duration} continuous in {app}. Consider stepping away briefly."],
      friendly: ["Long run in {app} ({duration}). Want to pause and reset for a bit?"],
      playful: ["Whoa, {duration} in {app}! Time to grab water and give your eyes a breather."],
    },
  },
  "friday.listening": {
    category: "reaction",
    priority: "low",
    pose: "idle",
    expression: "listening",
    cooldownMs: 3_000,
    variants: {
      calm: ["Listening.", "Go ahead.", "Ready."],
      friendly: ["Yeah? Go ahead.", "I'm listening.", "What's up?"],
      playful: ["All ears.", "Yeah? Lay it on me.", "Listening — go for it."],
    },
  },
  "friday.processing": {
    category: "reaction",
    priority: "low",
    pose: "thinking",
    expression: "thinking",
    cooldownMs: 4_000,
    variants: {
      calm: ["Working on it.", "Checking that now.", "One moment."],
      friendly: ["On it — give me a second.", "Working on that now.", "Let me check."],
      playful: ["On it — let me check.", "Taking a quick look.", "Give me just a sec."],
    },
  },
  "friday.working": {
    category: "activity",
    priority: "low",
    pose: "working",
    expression: "thinking",
    cooldownMs: 6_000,
    variants: {
      calm: ["Working on it.", "Checking {app}.", "Almost there."],
      friendly: ["Checking {app} now.", "Working on it — almost there.", "Still on {app}."],
      playful: ["Handling {app} now.", "Almost got it wrapped up.", "Working through {app}."],
    },
  },
  "friday.waiting": {
    category: "activity",
    priority: "low",
    pose: "thinking",
    expression: "curious",
    cooldownMs: 6_000,
    variants: {
      calm: ["Waiting for {app}.", "Still waiting on that.", "Standing by for the response."],
      friendly: ["Waiting for {app} to respond.", "Holding on {app} for a moment.", "Still waiting — hang tight."],
      playful: ["Waiting on {app} to catch up.", "Giving {app} a second.", "Still waiting on that one."],
    },
  },
  "friday.attention": {
    category: "reminder",
    priority: "high",
    pose: "reminder",
    expression: "curious",
    cooldownMs: 4_000,
    instant: true,
    variants: {
      calm: ["Can you confirm this?", "Need your input before continuing.", "Waiting for your go-ahead."],
      friendly: ["Need your help with this one.", "Which result did you mean?", "Can you confirm this?"],
      playful: ["Quick call needed — which one did you mean?", "Need a quick nod before I continue.", "Your call on this one."],
    },
  },
  "friday.confused": {
    category: "reaction",
    priority: "normal",
    pose: "peek",
    expression: "curious",
    cooldownMs: 4_000,
    variants: {
      calm: ["I didn't catch that clearly.", "Could you say that again?", "Not sure what you meant there."],
      friendly: ["Didn't quite catch that — want to try again?", "Say that one more time?", "I missed part of that."],
      playful: ["Wait, you lost me on that one — mind repeating?", "Didn't quite catch that — run it by me again?", "My ears missed that bit."],
    },
  },
  "friday.recovery": {
    category: "system",
    priority: "normal",
    pose: "thinking",
    expression: "curious",
    cooldownMs: 6_000,
    variants: {
      calm: ["That didn't go through. Trying another route.", "Lost the window. Recovering.", "Re-establishing connection."],
      friendly: ["I lost the window. Let me recover.", "That didn't go through. Trying another route.", "Hitting reset on that — one second."],
      playful: ["Hit a bump — switching to a safer route.", "Window moved on me. Re-checking.", "Quick recovery in progress."],
    },
  },
  "friday.interrupted": {
    category: "reaction",
    priority: "high",
    pose: "peek",
    expression: "listening",
    cooldownMs: 1_200,
    instant: true,
    variants: {
      calm: ["Stopping that.", "Letting go of the controls.", "Cancelled."],
      friendly: ["Stopping that.", "Got it. I'll let go of the controls.", "No problem, stopping."],
      playful: ["Hands off — all yours.", "Stopped right there.", "Backing off — go ahead."],
    },
  },
  "friday.idle": {
    category: "activity",
    priority: "low",
    pose: "peek",
    expression: "neutral",
    cooldownMs: 180_000,
    variants: {
      calm: ["I'm here when you need me.", "Standing by.", "Quietly ready."],
      friendly: ["Take your time.", "I'm here when you need me.", "Ready whenever you are."],
      playful: ["No rush — standing by.", "Ping me whenever you're ready.", "Chilling here if you need anything."],
    },
  },
  "presence.away": {
    category: "activity",
    priority: "low",
    pose: "sleepy",
    expression: "sleepy",
    cooldownMs: 300_000,
    variants: {
      calm: ["Going quiet while you're away.", "Stepping back to standby.", "Resting quietly."],
      friendly: ["Going quiet while you step away.", "Holding down the desk.", "Catching a breather while you're away."],
      playful: ["Entering standby mode while you're away.", "Holding the fort.", "Power-saving mode until you're back."],
    },
  },
  "presence.returning_context": {
    category: "welcome",
    priority: "normal",
    pose: "welcome",
    expression: "happy",
    cooldownMs: 180_000,
    variants: {
      calm: ["Welcome back. {detail}", "You're back. {detail}", "Back at the desk. {detail}"],
      friendly: ["Welcome back. {detail}", "Good to have you back. {detail}", "Hey, welcome back — {detail}"],
      playful: ["You're back. {detail}", "Welcome back — {detail}", "There you are. {detail}"],
    },
  },
  "friday.done": {
    category: "reaction",
    priority: "low",
    pose: "happy",
    expression: "happy",
    cooldownMs: 6_000,
    variants: {
      calm: ["Done.", "All set.", "Finished."],
      friendly: ["All done.", "That worked.", "You're set."],
      playful: ["All done — you're good to go.", "That worked cleanly.", "Sorted."],
    },
  },
  "friday.error": {
    category: "system",
    priority: "high",
    pose: "reminder",
    expression: "annoyed",
    cooldownMs: 8_000,
    instant: true,
    action: { label: "Open Chat", kind: "open_chat" },
    variants: {
      calm: ["Unable to complete the request. {detail}", "That didn't go through: {detail}", "Couldn't finish that: {detail}"],
      friendly: ["Ran into a hiccup: {detail}", "That didn't work — {detail}", "Couldn't get that through: {detail}"],
      playful: ["Oops, that hit a snag: {detail}", "Hit a small wall on that one: {detail}", "That tripped up: {detail}"],
    },
  },
  "friday.offline": {
    category: "system",
    priority: "high",
    pose: "sleepy",
    expression: "bored",
    cooldownMs: 60_000,
    instant: true,
    variants: {
      calm: ["AOI connection unavailable. Local controls remain active."],
      friendly: ["AOI looks offline right now. Local Notch features still work."],
      playful: ["Lost the signal to AOI — hanging tight locally until it's back."],
    },
  },
  "friday.reconnected": {
    category: "system",
    priority: "normal",
    pose: "happy",
    expression: "happy",
    cooldownMs: 60_000,
    variants: {
      calm: ["AOI connection restored."],
      friendly: ["We're back online with AOI."],
      playful: ["Back online! Missed me, AOI?"],
    },
  },
  "system.resource_warn": {
    category: "system",
    priority: "urgent",
    pose: "reminder",
    expression: "surprised",
    cooldownMs: 300_000,
    instant: true,
    action: { label: "This PC", kind: "open_device" },
    variants: {
      calm: ["High system load detected: {detail}."],
      friendly: ["Heads up — {detail}."],
      playful: ["Things are running warm: {detail}."],
    },
  },
  "system.battery_low": {
    category: "system",
    priority: "urgent",
    pose: "reminder",
    expression: "sleepy",
    cooldownMs: 600_000,
    instant: true,
    action: { label: "Controls", kind: "open_device" },
    variants: {
      calm: ["Battery low ({battery}%). Connect power soon."],
      friendly: ["Battery is down to {battery}%. Might want to plug in."],
      playful: ["Down to {battery}% battery — charger time!"],
    },
  },
  "mascot.goodbye": {
    category: "reaction",
    priority: "normal",
    pose: "goodbye",
    expression: "happy",
    cooldownMs: 5_000,
    variants: {
      calm: ["Standing by."],
      friendly: ["Catch you later!"],
      playful: ["See ya! Ping me anytime."],
    },
  },
  "mascot.peek": {
    category: "reaction",
    priority: "low",
    pose: "peek",
    expression: "curious",
    cooldownMs: 4_000,
    variants: {
      calm: ["Here whenever you need me.", "Standing by.", "Ready when you are."],
      friendly: ["Hey! Ready whenever you are.", "I'm here — what's up?", "Hey there. Need a hand?"],
      playful: ["Peek! Need something?", "Hey! What are we getting into?", "Right here — ready to roll."],
    },
  },
};

export function interpolateMessage(template: string, ctx: ReactionContext): string {
  return template
    .replace(/\{app\}/g, ctx.appName || "this app")
    .replace(/\{duration\}/g, ctx.durationLabel || "a while")
    .replace(/\{detail\}/g, ctx.detail || "Check details")
    .replace(/\{battery\}/g, String(ctx.batteryPct ?? 15))
    .replace(/\s+/g, " ")
    .trim();
}

export function buildVerifiedPresenceDetail(facts: {
  spotifyPlayingVerified?: boolean;
  documentSavedVerified?: boolean;
  documentName?: string;
  taskFinishedVerified?: boolean;
  taskLabel?: string;
  resumableTaskLabel?: string;
  approachingReminderTitle?: string;
}): string | null {
  if (facts.spotifyPlayingVerified) return "Spotify is still playing.";
  if (facts.documentSavedVerified) {
    return facts.documentName ? `${facts.documentName} is saved.` : "The document is saved.";
  }
  if (facts.taskFinishedVerified && facts.taskLabel) {
    return `${facts.taskLabel} finished while you were away.`;
  }
  if (facts.resumableTaskLabel) {
    return `You can pick up ${facts.resumableTaskLabel} whenever you're ready.`;
  }
  if (facts.approachingReminderTitle) {
    return `Heads up — ${facts.approachingReminderTitle} is coming up.`;
  }
  return null;
}

export function isQuietHours(
  now: Date,
  enabled: boolean | undefined,
  startHour = 23,
  endHour = 7,
): boolean {
  if (!enabled) return false;
  const h = now.getHours();
  const start = ((Math.floor(startHour) % 24) + 24) % 24;
  const end = ((Math.floor(endHour) % 24) + 24) % 24;
  if (start === end) return false;
  if (start < end) {
    return h >= start && h < end;
  }
  return h >= start || h < end;
}

export function resolveTimeOfDayWelcomeEvent(now: Date, isFirstLaunch: boolean): MascotEventId {
  if (isFirstLaunch) return "welcome.first_launch";
  const h = now.getHours();
  if (h >= 5 && h < 12) return "welcome.morning";
  if (h >= 12 && h < 17) return "welcome.afternoon";
  if (h >= 17 && h < 22) return "welcome.evening";
  return "welcome.night";
}

export function shouldTriggerWelcome(params: {
  settings: DesktopSettings;
  alreadyShown: boolean;
  isFullscreenOrGame: boolean;
  isLocked: boolean;
  now: Date;
}): boolean {
  const { settings, alreadyShown, isFullscreenOrGame, isLocked, now } = params;
  if (alreadyShown) return false;
  if (settings.mascotVisibility === "hidden") return false;
  if (settings.mascotWelcomeEnabled === false) return false;
  if (isLocked) return false;
  if (isFullscreenOrGame) return false;
  if (
    isQuietHours(
      now,
      settings.mascotQuietHoursEnabled,
      settings.mascotQuietStartHour,
      settings.mascotQuietEndHour,
    )
  ) {
    return false;
  }
  return true;
}

export function getMascotVisibility(settings: DesktopSettings): MascotVisibility {
  if (settings.mascotVisibility === "hidden" || settings.mascotVisibility === "contextual") {
    return settings.mascotVisibility;
  }
  if (!settings.showMascotInNotch) return "hidden";
  return "always";
}

export interface TypingStep {
  text: string;
  delayMs: number;
}

/**
 * Natural punctuation-aware reveal cadence (never painfully slow; short messages finish quickly).
 */
export function buildTypingSteps(
  fullText: string,
  mode: "animated" | "instant" = "animated",
  speed: "slow" | "normal" | "fast" = "normal",
  reducedMotion = false,
): TypingStep[] {
  const clean = fullText.trim();
  if (!clean || mode === "instant" || reducedMotion) {
    return [{ text: clean, delayMs: 0 }];
  }
  const baseCharMs = speed === "fast" ? 14 : speed === "slow" ? 36 : 23;
  const maxTotalChars = 140;
  // Long multi-sentence messages reveal smoothly in small chunks/phrases
  if (clean.length > maxTotalChars) {
    const parts = clean.match(/[^.!?]+[.!?]*\s*/g) || [clean];
    const steps: TypingStep[] = [];
    let acc = "";
    for (const p of parts) {
      acc += p;
      steps.push({ text: acc.trimEnd(), delayMs: Math.min(480, 180 + p.length * 6) });
    }
    return steps;
  }

  const steps: TypingStep[] = [];
  let i = 0;
  const stride = speed === "fast" ? 3 : speed === "slow" ? 1 : 2;
  while (i < clean.length) {
    i = Math.min(clean.length, i + stride);
    const ch = clean[i - 1];
    let delay = baseCharMs * stride;
    if (ch === "," || ch === ";" || ch === ":") delay += 95;
    else if (ch === "." || ch === "!" || ch === "?" || ch === "…") delay += 170;
    steps.push({ text: clean.slice(0, i), delayMs: i === clean.length ? 0 : delay });
  }
  return steps;
}

export class MascotEngine {
  private lastIndexByEvent = new Map<string, number>();
  private recentTextsByEvent = new Map<string, string[]>();
  private lastShownMsByEvent = new Map<string, number>();
  private queue: MascotMessageItem[] = [];
  private active: MascotMessageItem | null = null;
  private seq = 1;

  pickVariant(eventId: MascotEventId, personality: MascotPersonality, randomPick = false): string {
    const entry = MASCOT_CATALOG[eventId];
    const list = entry.variants[personality] || entry.variants.friendly;
    if (list.length <= 1) return list[0] || "";
    const recent = this.recentTextsByEvent.get(eventId) ?? [];
    const prevIdx = this.lastIndexByEvent.get(eventId) ?? -1;
    let nextIdx: number;
    if (randomPick) {
      const freshIndices = list
        .map((txt, idx) => ({ txt, idx }))
        .filter(({ txt }) => !recent.includes(txt));
      if (freshIndices.length > 0) {
        nextIdx = freshIndices[Math.floor(Math.random() * freshIndices.length)].idx;
      } else {
        nextIdx = Math.floor(Math.random() * list.length);
        if (nextIdx === prevIdx) nextIdx = (nextIdx + 1) % list.length;
      }
    } else {
      nextIdx = (prevIdx + 1) % list.length;
    }
    const chosen = list[nextIdx];
    this.lastIndexByEvent.set(eventId, nextIdx);
    const maxHistory = Math.min(3, Math.max(1, list.length - 1));
    this.recentTextsByEvent.set(eventId, [...recent, chosen].slice(-maxHistory));
    return chosen;
  }

  buildMessage(
    eventId: MascotEventId,
    settings: DesktopSettings,
    ctx: ReactionContext = {},
    overrides: Partial<Pick<MascotMessageItem, "text" | "instant" | "durationMs" | "snoozeMinutes" | "compactOnly" | "action">> = {},
    nowMs = Date.now(),
  ): MascotMessageItem | null {
    const entry = MASCOT_CATALOG[eventId];
    const personality: MascotPersonality =
      settings.mascotPersonality === "calm" || settings.mascotPersonality === "playful"
        ? settings.mascotPersonality
        : "friendly";

    const isWelcome = entry.category === "welcome";
    const lastMs = this.lastShownMsByEvent.get(eventId);
    if (overrides.text === undefined && lastMs !== undefined && entry.cooldownMs > 0 && nowMs - lastMs < entry.cooldownMs) {
      return null;
    }

    let text = overrides.text;
    if (!text) {
      if (isWelcome && settings.mascotWelcomeCustomGreeting?.trim()) {
        text = settings.mascotWelcomeCustomGreeting.trim();
      } else {
        const raw = this.pickVariant(eventId, personality, isWelcome ? settings.mascotWelcomeRandom !== false : false);
        text = interpolateMessage(raw, ctx);
      }
    }

    const baseDurationSec = Math.max(3, Math.min(20, settings.mascotBubbleDurationSec ?? 6));
    const durationMs =
      overrides.durationMs ??
      (entry.priority === "urgent" ? Math.max(7000, baseDurationSec * 1000) : baseDurationSec * 1000);

    return {
      id: `mc-${this.seq++}`,
      eventId,
      category: entry.category,
      priority: entry.priority,
      text,
      pose: entry.pose,
      expression: entry.expression,
      durationMs,
      instant: Boolean(
        overrides.instant ||
          entry.instant ||
          entry.priority === "urgent" ||
          settings.mascotTypingMode === "instant" ||
          settings.reducedMotion,
      ),
      cooldownMs: entry.cooldownMs,
      expiresAtMs: nowMs + 30_000,
      action: "action" in overrides ? overrides.action : entry.action,
      snoozeMinutes: overrides.snoozeMinutes,
      expandable: text.length > 72,
      compactOnly: overrides.compactOnly,
    };
  }

  enqueue(item: MascotMessageItem, nowMs = Date.now()): { active: MascotMessageItem | null; preempted: boolean } {
    // Drop expired active/queued entries so shadowed stale messages never linger
    this.pruneExpired(nowMs);

    if (!this.active) {
      this.active = item;
      this.lastShownMsByEvent.set(item.eventId, nowMs);
      return { active: this.active, preempted: false };
    }

    // Deduplicate identical event already active: update text/expiry in-place without churning ID
    if (this.active.eventId === item.eventId && item.category !== "preview") {
      if (item.text && item.text !== this.active.text) {
        this.active = {
          ...this.active,
          text: item.text,
          expiresAtMs: item.expiresAtMs,
          expandable: item.expandable,
        };
      }
      return { active: this.active, preempted: false };
    }

    const incomingRank = PRIORITY_RANK[item.priority];
    const activeRank = PRIORITY_RANK[this.active.priority];
    if (incomingRank > activeRank || item.category === "preview") {
      // Preempt lower-priority active message safely (respect queue cap & expiry)
      if (
        activeRank >= PRIORITY_RANK.normal &&
        this.active.category !== "preview" &&
        this.active.expiresAtMs > nowMs
      ) {
        this.queue.unshift(this.active);
        if (this.queue.length > 4) this.queue.length = 4;
      }
      this.active = item;
      this.lastShownMsByEvent.set(item.eventId, nowMs);
      return { active: this.active, preempted: true };
    }

    if (!this.queue.some((q) => q.eventId === item.eventId)) {
      if (this.queue.length < 4) {
        this.queue.push(item);
        this.queue.sort((a, b) => PRIORITY_RANK[b.priority] - PRIORITY_RANK[a.priority]);
        this.lastShownMsByEvent.set(item.eventId, nowMs);
      } else if (incomingRank > PRIORITY_RANK[this.queue[this.queue.length - 1].priority]) {
        this.queue[this.queue.length - 1] = item;
        this.queue.sort((a, b) => PRIORITY_RANK[b.priority] - PRIORITY_RANK[a.priority]);
        this.lastShownMsByEvent.set(item.eventId, nowMs);
      }
    }
    return { active: this.active, preempted: false };
  }

  /** Expire stale active or queued bubbles so shadowed messages never resurrect later. */
  pruneExpired(nowMs = Date.now()): boolean {
    let changed = false;
    const prevQueueLen = this.queue.length;
    this.queue = this.queue.filter((q) => q.expiresAtMs > nowMs);
    if (this.queue.length !== prevQueueLen) changed = true;
    if (this.active && this.active.expiresAtMs <= nowMs) {
      this.active = this.queue.shift() ?? null;
      changed = true;
    }
    return changed;
  }

  dismissActive(nowMs = Date.now()): MascotMessageItem | null {
    this.queue = this.queue.filter((q) => q.expiresAtMs > nowMs);
    this.active = this.queue.shift() ?? null;
    return this.active;
  }

  getActive(): MascotMessageItem | null {
    return this.active;
  }

  getQueueLength(): number {
    return this.queue.length;
  }

  /** Current derived mascot state (reusable state machine view without extra timers). */
  getState(): { pose: MascotPose; expression: FridayExpression; priority: MascotPriority | "none"; activeEvent: MascotEventId | null } {
    if (!this.active) {
      return { pose: "idle", expression: "neutral", priority: "none", activeEvent: null };
    }
    return {
      pose: this.active.pose,
      expression: this.active.expression,
      priority: this.active.priority,
      activeEvent: this.active.eventId,
    };
  }

  /** Immediately interrupt active & queued animations (e.g. Escape, user dismiss, hide). */
  forceInterrupt(): void {
    this.clear();
  }

  clear(): void {
    this.queue = [];
    this.active = null;
  }
}

export const MASCOT_POSE_LIST: Array<{ id: MascotPose; label: string }> = [
  { id: "idle", label: "Idle" },
  { id: "welcome", label: "Welcome" },
  { id: "greeting", label: "Greeting" },
  { id: "wave", label: "Wave" },
  { id: "thinking", label: "Thinking" },
  { id: "working", label: "Working" },
  { id: "talking", label: "Talking" },
  { id: "happy", label: "Happy" },
  { id: "celebration", label: "Celebrate" },
  { id: "sleepy", label: "Sleepy" },
  { id: "reminder", label: "Reminder" },
  { id: "peek", label: "Peek" },
  { id: "error", label: "Error" },
  { id: "goodbye", label: "Goodbye" },
];

export function poseToDefaultExpression(pose: MascotPose): FridayExpression {
  switch (pose) {
    case "welcome":
    case "greeting":
    case "wave":
    case "happy":
    case "goodbye":
      return "happy";
    case "celebration":
      return "excited";
    case "thinking":
    case "working":
      return "thinking";
    case "talking":
      return "speaking";
    case "sleepy":
      return "sleepy";
    case "error":
      return "annoyed";
    case "reminder":
    case "peek":
      return "curious";
    default:
      return "neutral";
  }
}
