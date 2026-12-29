/**
 * Contextual, non-repeating, offline-first greeting variation manager for Friday Island.
 *
 * - Category-aware natural tone across 9 application categories
 * - Weighted selection with recent-history exclusion (no immediate repeats)
 * - Zero LLM dependency for focus/launch events; zero window titles; zero emojis
 * - Pure deterministic helper with pluggable RNG for reproducible unit tests
 */
import type { MascotPersonality } from "../types";

export type GreetingCategory =
  | "development"
  | "communication"
  | "research"
  | "media"
  | "productivity"
  | "gaming"
  | "creative"
  | "system"
  | "general";

export type GreetingReasonKind = "process_launch" | "long_absence_return" | "daily_welcome";

export interface GreetingVariationInput {
  category: string;
  appDisplayName?: string;
  personality?: MascotPersonality;
  reason: GreetingReasonKind;
  hourOfDay?: number;
  recentTexts?: string[];
  rng?: () => number;
}

const PHRASE_POOLS: Record<GreetingCategory, string[]> = {
  development: [
    "Back to building something?",
    "IDE's up. What are we working on?",
    "Looks like it's coding time again.",
    "Editor's open — ready when you need a hand.",
    "Quietly keeping things out of your way while you build.",
    "Fresh workspace. Good luck with this session.",
  ],
  communication: [
    "Checking in on messages?",
    "Catching up with everyone?",
    "Comms open — I'll keep alerts light.",
    "Looks like it's catch-up time.",
    "Messages are up. Let me know if you need a summary.",
  ],
  research: [
    "Doing a little research?",
    "Back to exploring the web?",
    "What's on the agenda this time?",
    "Browser's ready whenever you need me.",
    "Diving into something interesting?",
    "Let me know if you want anything checked or saved.",
  ],
  media: [
    "Setting the mood?",
    "A little music break?",
    "Got something playing?",
    "Queue's open — enjoy the listen.",
    "Taking a breather with some audio?",
  ],
  productivity: [
    "Getting things organized?",
    "Time to get things done?",
    "Back to the paperwork?",
    "Docs are open. One step at a time.",
    "Need reminders or notes lined up for this?",
  ],
  gaming: [
    "Good luck out there.",
    "Quiet mode ready while you play.",
    "Have a solid session.",
    "Keeping non-urgent alerts out of your way.",
    "Game's up — enjoy the break.",
  ],
  creative: [
    "Time to make something new?",
    "Canvas is open. I'll stay out of your sightlines.",
    "Creative mode on — keeping notifications calm.",
    "Looks like a design session.",
    "Good luck dialing in the details.",
  ],
  system: [
    "Checking under the hood?",
    "Tweaking a few settings?",
    "System view open. Everything looks steady.",
    "Keeping an eye on things if you need metrics.",
  ],
  general: [
    "Hey, welcome back.",
    "There you are.",
    "What's next?",
    "Ready when you are.",
    "Up and running whenever you need a hand.",
    "Standing by quietly.",
  ],
};

const ABSENCE_RETURN_POOL: string[] = [
  "Hey, welcome back.",
  "Been a while — ready to pick things back up?",
  "There you are. Ready when you are.",
  "Back at the desk. What's next?",
  "Good to see you back. Ready when you are.",
  "Welcome back. Want to jump back in?",
  "You're back. Everything's steady here.",
];

const DAILY_WELCOME_POOLS: Record<"morning" | "afternoon" | "evening" | "night", string[]> = {
  morning: [
    "Morning. Everything is ready.",
    "Morning. Ready when you are.",
    "Good morning. What are we tackling first?",
    "Morning — quiet and ready whenever you need a hand.",
    "Hey, good morning. Everything is set up.",
  ],
  afternoon: [
    "Good afternoon. Everything is ready.",
    "Good afternoon. Ready when you are.",
    "Hey — how's the afternoon going?",
    "Afternoon. Quietly standing by.",
    "Good afternoon. Need a hand with anything?",
  ],
  evening: [
    "Good evening. Everything is ready.",
    "Good evening. Ready when you are.",
    "Evening. What's on the agenda tonight?",
    "Good evening. Keeping things calm and ready.",
    "Hey — winding down or diving into something?",
  ],
  night: [
    "Working late? Everything is ready.",
    "Working late? Ready when you are.",
    "Late session? I'll keep things quiet.",
    "Still up? I'm right here if you need a hand.",
    "Quiet hours mode is ready whenever you need me.",
  ],
};

const CALM_SUFFIX_EXCLUDES = new Set(["What's next?", "Got something playing?"]);

export function normalizeGreetingCategory(raw?: string): GreetingCategory {
  const c = (raw || "").trim().toLowerCase();
  if (c === "development" || c === "coding" || c === "dev") return "development";
  if (c === "communication" || c === "chat" || c === "social") return "communication";
  if (c === "research" || c === "browsing" || c === "browser") return "research";
  if (c === "media" || c === "music" || c === "video") return "media";
  if (c === "productivity" || c === "writing" || c === "docs" || c === "office") return "productivity";
  if (c === "gaming" || c === "game") return "gaming";
  if (c === "creative" || c === "design") return "creative";
  if (c === "system" || c === "utility") return "system";
  return "general";
}

function resolveTimeBucket(hour: number): "morning" | "afternoon" | "evening" | "night" {
  if (hour >= 5 && hour < 12) return "morning";
  if (hour >= 12 && hour < 17) return "afternoon";
  if (hour >= 17 && hour < 21) return "evening";
  return "night";
}

/**
 * Selects a natural, non-repeating greeting without calling any remote LLM.
 * Never mentions raw window titles or claims knowledge it does not have.
 */
export function selectContextualGreeting(input: GreetingVariationInput): string {
  const cat = normalizeGreetingCategory(input.category);
  const recent = new Set((input.recentTexts || []).slice(-6).map((t) => t.toLowerCase()));
  const rng = input.rng ?? Math.random;

  let pool: string[];
  if (input.reason === "long_absence_return") {
    pool = ABSENCE_RETURN_POOL;
  } else if (input.reason === "daily_welcome") {
    const hr = input.hourOfDay ?? new Date().getHours();
    pool = DAILY_WELCOME_POOLS[resolveTimeBucket(hr)];
  } else {
    pool = PHRASE_POOLS[cat];
  }

  // Personality-aware light filtering (keep Friday restrained and authentic)
  if (input.personality === "calm") {
    const calmFiltered = pool.filter((p) => !CALM_SUFFIX_EXCLUDES.has(p));
    if (calmFiltered.length > 0) pool = calmFiltered;
  }

  // Exclude recently used phrases whenever alternatives exist
  const fresh = pool.filter((p) => !recent.has(p.toLowerCase()));
  const candidates = fresh.length > 0 ? fresh : pool;
  const idx = Math.max(0, Math.min(candidates.length - 1, Math.floor(rng() * candidates.length)));
  return candidates[idx];
}
