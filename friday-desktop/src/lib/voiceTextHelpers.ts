/**
 * Pure transcript normalization, wake-phrase stripping, action-label formatting,
 * and bounded reply-variation helpers extracted from `voiceController.ts`.
 */

import { classifyIntent } from "./capabilityRouter";
import { extractSpeakableSentences } from "./speechNormalizer";

/**
 * Longest-common-prefix streaming partial stabilizer (zero flicker, zero duplicated words).
 */
export function stabilizePartialTranscript(
  prevPartial: string,
  nextPartial: string,
): { stableText: string; provisionalText: string; isContinuing: boolean } {
  const prevWords = prevPartial.trim().split(/\s+/).filter(Boolean);
  const nextWords = nextPartial.trim().split(/\s+/).filter(Boolean);
  let common = 0;
  const limit = Math.min(prevWords.length, nextWords.length);
  while (
    common < limit &&
    prevWords[common].toLowerCase().replace(/[.,!?]+$/g, "") ===
      nextWords[common].toLowerCase().replace(/[.,!?]+$/g, "")
  ) {
    common += 1;
  }
  const stableText = nextWords.slice(0, common).join(" ");
  const provisionalText = nextWords.slice(common).join(" ");
  const lastWord = (nextWords[nextWords.length - 1] || "").toLowerCase().replace(/[.,!?]+$/g, "");
  const isContinuing =
    /^(terus|dan|yang|kalau|kalo|sama|buat|untuk|and|then|with|to|in|for|or)$/.test(lastWord);
  return { stableText, provisionalText, isContinuing };
}

export function previewSpeculativeIntent(text: string): string | null {
  const clean = text.trim();
  if (clean.length < 5) return null;
  const routed = classifyIntent(clean);
  if (routed.provider !== "native_local") return null;
  switch (routed.capabilityId) {
    case "local.launch_app":
      return `Ready: Open ${routed.query}`;
    case "local.set_volume":
      return `Ready: Volume ${routed.level}%`;
    case "local.adjust_volume":
      return routed.delta > 0 ? `Ready: Volume +${routed.delta}%` : `Ready: Volume ${routed.delta}%`;
    case "local.set_mute":
      return routed.muted ? "Ready: Mute audio" : "Ready: Unmute audio";
    case "local.device_metrics":
      return "Ready: Check PC metrics";
    case "local.take_screenshot":
      return "Ready: Take screenshot";
    case "local.media_control":
      return `Ready: Media ${routed.mediaAction}`;
    default:
      return null;
  }
}

export function formatActionLabel(routed: ReturnType<typeof classifyIntent>): string {
  switch (routed.capabilityId) {
    case "local.launch_app":
      return routed.folderArg ? `Open ${routed.folderArg} in ${routed.query}` : `Launch ${routed.query}`;
    case "local.close_app":
      return `Close ${routed.query}`;
    case "local.window_control":
      return `${routed.windowAction[0].toUpperCase()}${routed.windowAction.slice(1)}${routed.targetApp ? ` ${routed.targetApp}` : " window"}`;
    case "local.quick_calc":
      return `Calculate ${routed.expression}`;
    case "local.open_browser_tabs":
      return routed.browser
        ? `Open ${routed.tabs.length} tabs in ${routed.browser}`
        : `Open ${routed.tabs.length} browser tabs`;
    case "local.spotify_workflow":
      return routed.queueQuery
        ? `Spotify: play & queue`
        : `Spotify: play ${routed.playQuery || ""}`.trim();
    case "local.open_url":
      return `Open ${routed.url}`;
    case "local.open_folder":
      return `Open folder ${routed.folder}`;
    case "local.set_volume":
      return `Set volume to ${routed.level}%`;
    case "local.adjust_volume":
      return routed.delta > 0 ? `Increase volume (+${routed.delta}%)` : `Decrease volume (${routed.delta}%)`;
    case "local.set_mute":
      return routed.muted ? "Mute system audio" : "Unmute system audio";
    case "local.device_metrics":
      return "Inspect local PC metrics";
    case "local.device_diagnosis":
      return "Diagnose local PC metrics";
    case "local.take_screenshot":
      return "Capture screenshot";
    case "local.media_control":
      return `Media: ${routed.mediaAction.replace("_", "/")}`;
    case "local.lock_pc":
      return "Lock computer";
    case "aoi.web_search":
      return `Web search: ${routed.query.slice(0, 32)}`;
    default:
      return "AOI Assistant";
  }
}

export function matchWakePhrase(
  rawTranscript: string,
  wakePhrase = "hey friday",
): { matched: boolean; remainder: string } {
  const cleanPhrase = wakePhrase.trim().toLowerCase() || "hey friday";
  const normalized = rawTranscript
    .toLowerCase()
    .replace(/[.,!?]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();

  const variants = new Set<string>([cleanPhrase]);
  if (cleanPhrase === "hey friday") {
    variants.add("hei friday");
    variants.add("hi friday");
    variants.add("hai friday");
    variants.add("ok friday");
    variants.add("okay friday");
  }

  for (const v of variants) {
    const idx = normalized.indexOf(v);
    if (idx >= 0) {
      const remainder = normalized.slice(idx + v.length).trim();
      return { matched: true, remainder };
    }
  }
  return { matched: false, remainder: "" };
}

export function extractReadySentences(buffer: string): { sentences: string[]; remainder: string } {
  return extractSpeakableSentences(buffer, 0, { firstChunkMinChars: 18, subsequentChunkMinChars: 22 });
}

export const CHROME_SEARCH_REPLIES: ReadonlyArray<(q: string) => string> = [
  (q) => `Searching Google for ${q}.`,
  (q) => `Pulled up ${q} in Chrome.`,
  (q) => `On it — searching ${q}.`,
  (q) => `Here's ${q} in Chrome.`,
];

export function extractFastChromeSearchQuery(raw: string, activeApp = ""): string | null {
  const clean = (raw || "").trim().replace(/\s+/g, " ");
  if (!clean) return null;
  if (/\b(?:spotify|youtube|yt|vlc|soundcloud|apple\s+music|word|excel|discord)\b/i.test(clean)) {
    return null;
  }
  const explicitBrowser =
    /\b(?:in|on)\s+(?:google\s+)?(?:chrome|edge|firefox)\b/i.test(clean) ||
    /^(?:(?:and|then|also|so|now|okay|ok|well|please|can\s+you|could\s+you)[,.\s]+)*google\s+/i.test(clean);
  const appLower = (activeApp || "").toLowerCase();
  const browserActive =
    appLower.includes("chrome") || appLower.includes("edge") || appLower.includes("firefox");
  if (!explicitBrowser && !browserActive) return null;
  if (!explicitBrowser && /\b(?:song|track|album|playlist|lyrics|music|podcast)\b/i.test(clean)) {
    return null;
  }
  const m = clean.match(
    /^(?:(?:and|then|also|so|now|okay|ok|well|please|can\s+you|could\s+you|(?:in|on)\s+(?:google\s+)?(?:chrome|edge|firefox))[,.\s]+)*(?:search(?:\s+for)?|look\s+up|google)\s+(.+)$/i,
  );
  if (!m) return null;
  const query = m[1]
    .replace(/\s+(?:on|in)\s+(?:google\s+)?(?:chrome|edge|firefox|google|the\s+browser)\b/gi, "")
    .replace(/\s+(?:please|for\s+me)\s*[.!?]*$/i, "")
    .replace(/[.!?]+$/g, "")
    .trim();
  if (!query || query.length > 140) return null;
  if (/^(?:it|that|this|them|her|him|one)$/i.test(query)) return null;
  return query;
}

const SUBTLE_WAKE_ACKS: ReadonlyArray<string> = [
  "Yeah?",
  "I'm here.",
  "Go ahead.",
  "Listening.",
  "What's up?",
  "Ready.",
];
let subtleWakeAckIdx = 0;

export function pickSubtleWakeAck(): string {
  const phrase = SUBTLE_WAKE_ACKS[subtleWakeAckIdx % SUBTLE_WAKE_ACKS.length];
  subtleWakeAckIdx += 1;
  return phrase;
}

const MAX_NATURAL_REPLY_KEYS = 128;
const naturalReplyIdx = new Map<string, number>();

export function pickNaturalReply(key: string, options: readonly string[]): string {
  if (options.length <= 1) return options[0] ?? "";
  const prev = naturalReplyIdx.get(key);
  const next = prev === undefined ? 0 : (prev + 1) % options.length;
  if (naturalReplyIdx.size >= MAX_NATURAL_REPLY_KEYS && !naturalReplyIdx.has(key)) {
    const oldest = naturalReplyIdx.keys().next().value;
    if (oldest !== undefined) naturalReplyIdx.delete(oldest);
  }
  naturalReplyIdx.set(key, next);
  return options[next];
}

/**
 * Strip one or more leading wake phrases ("Hey Friday, Friday, open Spotify." -> "open Spotify.")
 * without destroying genuine commands; returns `{ hadWake, remainder }`.
 */
export function stripRepeatedWakePhrases(
  rawText: string,
  wakePhrase = "hey friday",
): { hadWake: boolean; remainder: string } {
  let text = (rawText || "").trim().replace(/\s+/g, " ");
  if (!text) return { hadWake: false, remainder: "" };
  const esc = wakePhrase
    .trim()
    .toLowerCase()
    .replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const wakePrefixRe = new RegExp(
    `^(?:(?:${esc}|hey\\s+friday|hei\\s+friday|hay\\s+friday|hi\\s+friday|ok(?:ay)?\\s+friday|friday)[,.:;!?\\s—–-]+)+`,
    "i",
  );
  const exactWakeRe = new RegExp(
    `^(?:${esc}|hey\\s+friday|hei\\s+friday|hay\\s+friday|hi\\s+friday|ok(?:ay)?\\s+friday|friday)[,.:;!?\\s—–-]*$`,
    "i",
  );
  if (exactWakeRe.test(text)) {
    return { hadWake: true, remainder: "" };
  }
  const next = text.replace(wakePrefixRe, "").trim();
  if (next !== text) {
    return { hadWake: true, remainder: next };
  }
  return { hadWake: false, remainder: text };
}
