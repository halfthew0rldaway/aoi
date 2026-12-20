/**
 * Phase 4 & Phase 5 — Contextual Vocabulary & Two-Layer Transcription Interpretation.
 *
 * Principles:
 * 1. Always preserve `rawTranscript` verbatim — NEVER silently overwrite what the ASR heard.
 * 2. Build compact, dynamic contextual vocabulary from installed apps, active window, and user custom vocab.
 * 3. Apply conservative deterministic phonetic normalization (e.g. "anti gravity" -> "Antigravity")
 *    without inventing words or overriding natural Indonesian-English code-switching.
 * 4. Flag low-confidence actionable utterances for user clarification instead of blind execution.
 */

import { classifyIntent } from "./capabilityRouter";

const CORE_DOMAIN_VOCAB = [
  "Friday",
  "AOI",
  "Antigravity",
  "OpenClaw",
  "PocketDock",
  "Spotify",
  "Chrome",
  "Discord",
  "Blender",
  "VS Code",
  "Tailscale",
  "FastAPI",
  "Qdrant",
  "Vite",
  "Laravel",
  "DeepSeek",
  "Gemini",
  "GitHub",
  "VPS",
  "CPU usage",
  "RAM",
  "GPU",
];

/**
 * Build bounded contextual vocabulary for STT biasing (< 35 terms, never stuffs entire KB).
 */
export function buildContextualVocabulary(
  indexedAppNames: string[],
  customVocabCsv = "",
  activeWindowTitle = "",
): { hotwords: string; prompt: string } {
  const seen = new Set<string>();
  const terms: string[] = [];

  const add = (raw: string) => {
    const clean = raw.trim().replace(/\s+/g, " ");
    if (!clean || clean.length < 2 || clean.length > 28) return;
    const key = clean.toLowerCase();
    if (seen.has(key)) return;
    seen.add(key);
    terms.push(clean);
  };

  // 1. User-approved custom vocabulary has highest priority
  for (const piece of customVocabCsv.split(/[,;\n]+/)) {
    add(piece);
  }

  // 2. Active foreground window app name (if short/meaningful)
  if (activeWindowTitle) {
    const tail = activeWindowTitle.split(/\s[-–—|]\s/).pop() || "";
    add(tail);
  }

  // 3. Core Friday / AOI / developer vocabulary
  for (const w of CORE_DOMAIN_VOCAB) {
    add(w);
  }

  // 4. Top installed Windows apps (capped so prompt stays tight & fast)
  for (const app of indexedAppNames) {
    if (terms.length >= 35) break;
    add(app);
  }

  const hotwords = terms.slice(0, 35).join(", ");
  const prompt = `Friday, AOI, ${terms.slice(0, 22).join(", ")}.`;
  return { hotwords, prompt };
}

interface NormalizationRule {
  pattern: RegExp;
  replacement: string;
}

const CONSERVATIVE_PHONETIC_RULES: readonly NormalizationRule[] = [
  { pattern: /\banti[\s-]?(?:gravity|graffiti)\b/gi, replacement: "Antigravity" },
  { pattern: /\bspot[\s-]?if[\s-]?i\b|\bsportify\b|\bspotifi\b/gi, replacement: "Spotify" },
  { pattern: /\bopen(Spotify|Blender|Chrome|Discord|Antigravity)\b/g, replacement: "open $1" },
  { pattern: /\bOpen(Spotify|Blender|Chrome|Discord|Antigravity)\b/g, replacement: "Open $1" },
  { pattern: /\bCPU\s+Usagi\b/gi, replacement: "CPU usage" },
  { pattern: /\bpocket[\s-]?(?:doc|dog|dock)\b/gi, replacement: "PocketDock" },
  { pattern: /\bopen[\s-]?(?:claw|clow|cloud)\b/gi, replacement: "OpenClaw" },
  { pattern: /\ba[\s.-]?o[\s.-]?i\b/gi, replacement: "AOI" },
  { pattern: /\bv[\s.-]?p[\s.-]?s\b/gi, replacement: "VPS" },
  { pattern: /\bc[\s.-]?p[\s.-]?u\b/gi, replacement: "CPU" },
  { pattern: /\bg[\s.-]?p[\s.-]?u\b/gi, replacement: "GPU" },
  { pattern: /\bv[\s.-]?s[\s.-]?code\b/gi, replacement: "VS Code" },
  { pattern: /\bfast[\s-]?a[\s-]?p[\s-]?i\b/gi, replacement: "FastAPI" },
  { pattern: /\bweb[\s-]?socket\b/gi, replacement: "WebSocket" },
  { pattern: /\btail[\s-]?scale\b/gi, replacement: "Tailscale" },
  { pattern: /\bdeep[\s-]?seek\b/gi, replacement: "DeepSeek" },
  { pattern: /\bgit[\s-]?hub\b/gi, replacement: "GitHub" },
  { pattern: /\bdis[\s-]?cord\b/gi, replacement: "Discord" },
  { pattern: /\bscreen[\s-]?shot\b/gi, replacement: "screenshot" },
  { pattern: /\bfrai[\s-]?day\b|\bfridey\b/gi, replacement: "Friday" },
];

export interface InterpretedUtterance {
  rawTranscript: string;
  interpretedTranscript: string;
  changed: boolean;
  confidence: number;
  needsClarification: boolean;
  clarificationReason: string | null;
}

/**
 * Conservatively normalize an ASR transcript while keeping rawTranscript untouched.
 * Never invents words; only fixes well-known phonetic splits and flags low-confidence commands.
 */
export function interpretTranscript(
  rawTranscript: string,
  confidence: number,
  customVocabCsv = "",
): InterpretedUtterance {
  const raw = rawTranscript.trim();
  let interpreted = raw;

  for (const rule of CONSERVATIVE_PHONETIC_RULES) {
    interpreted = interpreted.replace(rule.pattern, rule.replacement);
  }

  // Exact case-insensitive casing alignment for user custom vocabulary terms
  const customTerms = customVocabCsv
    .split(/[,;\n]+/)
    .map((s) => s.trim())
    .filter((s) => s.length >= 3);
  for (const term of customTerms) {
    const escaped = term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    interpreted = interpreted.replace(new RegExp(`\\b${escaped}\\b`, "gi"), term);
  }

  interpreted = interpreted.replace(/\s+/g, " ").trim();

  // Safety gate: never blindly execute a local system/app command if ASR confidence is very low
  const routed = classifyIntent(interpreted);
  const isLocalAction = routed.provider === "native_local";
  const needsClarification =
    Boolean(interpreted) &&
    ((isLocalAction && confidence > 0 && confidence < 0.52) ||
      (!isLocalAction && confidence > 0 && confidence < 0.36));

  const clarificationReason = needsClarification
    ? isLocalAction
      ? `Low confidence (${Math.round(confidence * 100)}%) on system action — please confirm.`
      : `Low speech confidence (${Math.round(confidence * 100)}%) — did I hear you right?`
    : null;

  return {
    rawTranscript: raw,
    interpretedTranscript: interpreted,
    changed: interpreted !== raw,
    confidence,
    needsClarification,
    clarificationReason,
  };
}
