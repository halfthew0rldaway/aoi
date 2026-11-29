import type { MoodState, ProtocolMode } from "@/types/nexus";

/**
 * Strips Unicode emoji pictographs & variation selectors so zero emojis render
 * anywhere in UI surfaces even when upstream JSON data includes them, while
 * preserving standard typographic arrows (e.g. "↔", "→").
 */
export function stripEmojis(input: string): string {
  return input
    .replace(/[\p{Emoji_Presentation}\u{1F000}-\u{1FAFF}\u2600-\u27BF\uFE0F\u200D]/gu, "")
    .replace(/\s{2,}/g, " ")
    .trim();
}

/**
 * Strips Unicode emoji pictographs from multi-line Markdown/code without
 * collapsing newlines, paragraph breaks, or code indentation.
 */
export function stripEmojisPreserveMarkdown(input: string): string {
  return input
    .replace(/[\p{Emoji_Presentation}\u{1F000}-\u{1FAFF}\u2600-\u27BF\uFE0F\u200D]/gu, "")
    .replace(/\r\n/g, "\n");
}

/**
 * Ensures fenced code blocks (```lang ... ```) always sit on their own lines
 * so react-markdown renders them as separate ChatGPT/Claude-style code cards
 * even if an LLM emits ``` inline right after prose or forgets trailing newlines.
 */
export function normalizeMarkdownCodeFences(input: string): string {
  const tokenRe = /```([a-zA-Z0-9_+-]*)/g;
  let result = "";
  let lastIndex = 0;
  let inFence = false;

  let match: RegExpExecArray | null;
  while ((match = tokenRe.exec(input)) !== null) {
    const start = match.index;
    const end = start + match[0].length;
    const lang = match[1] ?? "";
    const before = input.slice(lastIndex, start);

    if (!inFence) {
      // Opening fence: ensure it starts on its own paragraph
      if (before.length > 0) {
        result += before.endsWith("\n\n")
          ? before
          : before.endsWith("\n")
            ? `${before}\n`
            : `${before.replace(/[ \t]+$/, "")}\n\n`;
      } else if (result.length > 0 && !result.endsWith("\n")) {
        result += "\n\n";
      }
      result += `\`\`\`${lang}`;
      // Ensure a newline immediately follows the opening fence
      const nextChar = input[end];
      if (nextChar !== undefined && nextChar !== "\n") {
        result += "\n";
      }
      inFence = true;
    } else {
      // Closing fence: ensure it sits on its own line and separates trailing prose
      result += before.replace(/[ \t]+$/, "");
      if (result.length > 0 && !result.endsWith("\n")) {
        result += "\n";
      }
      result += "```";
      const restAfter = input.slice(end);
      const trailingSpaceMatch = restAfter.match(/^([ \t]+)([^\n])/);
      if (trailingSpaceMatch) {
        result += "\n\n";
        lastIndex = end + trailingSpaceMatch[1].length;
        inFence = false;
        continue;
      }
      if (restAfter.length > 0 && restAfter[0] !== "\n") {
        result += "\n\n";
      }
      inFence = false;
    }

    lastIndex = end;
  }

  result += input.slice(lastIndex);
  return result;
}

export interface ParsedMoodDisplay {
  title: string;
  role: string | null;
  level: string;
  levelNumber: number | null;
  skillsCount: number | null;
  rulesCount: number | null;
  compactSummary: string;
  vibe: string;
}

export function parseMoodDisplay(mood: MoodState | null): ParsedMoodDisplay {
  if (!mood) {
    return {
      title: "Standby",
      role: null,
      level: "Lv.0",
      levelNumber: null,
      skillsCount: null,
      rulesCount: null,
      compactSummary: "Awaiting telemetry",
      vibe: "No mood state loaded.",
    };
  }

  const cleanName = stripEmojis(mood.mood_name || "Standby");
  const parenMatch = cleanName.match(/^(.+?)\s*\(([^)]+)\)\s*$/);
  const title = parenMatch ? parenMatch[1].trim() : cleanName;
  const role = parenMatch ? parenMatch[2].trim() : null;

  const cleanIndex = stripEmojis(mood.intelligence_index || "");
  const lvlMatch = cleanIndex.match(/Lv\.?\s*(\d+)/i);
  const skillsMatch = cleanIndex.match(/(\d+)\s+Procedural\s+Skills?/i);
  const rulesMatch = cleanIndex.match(/(\d+)\s+(?:FTS5\s+)?(?:Learned\s+)?Rules?/i);

  const levelNumber = lvlMatch ? Number.parseInt(lvlMatch[1], 10) : null;
  const level = levelNumber !== null ? `Lv.${levelNumber}` : cleanIndex || "—";
  const skillsCount = skillsMatch ? Number.parseInt(skillsMatch[1], 10) : null;
  const rulesCount = rulesMatch ? Number.parseInt(rulesMatch[1], 10) : null;

  const parts: string[] = [];
  if (skillsCount !== null) parts.push(`${skillsCount} skills`);
  if (rulesCount !== null) parts.push(`${rulesCount} rules`);
  const compactSummary =
    parts.length > 0 ? parts.join(", ") : role ?? "Active intelligence";

  return {
    title,
    role,
    level,
    levelNumber,
    skillsCount,
    rulesCount,
    compactSummary,
    vibe: stripEmojis(mood.vibe || ""),
  };
}

export function humanizeSlug(raw: string): string {
  const cleaned = stripEmojis(raw).replace(/[_-]+/g, " ").trim();
  if (!cleaned) return "";
  return cleaned
    .split(/\s+/)
    .map((word) => {
      const lower = word.toLowerCase();
      if (lower === "and") return "&";
      if (lower === "ai" || lower === "ui" || lower === "ux" || lower === "vps" || lower === "api" || lower === "fts5" || lower === "pc" || lower === "idr" || lower === "dna") {
        return lower.toUpperCase();
      }
      return word.charAt(0).toUpperCase() + word.slice(1);
    })
    .join(" ");
}

export interface HumanizedJourneyType {
  label: string;
  tone: "info" | "success" | "warning" | "neutral";
}

const JOURNEY_TYPE_MAP: Record<string, HumanizedJourneyType> = {
  skill_created: { label: "Skill Created", tone: "info" },
  rule_learned: { label: "Rule Learned", tone: "success" },
  protocol_changed: { label: "Protocol", tone: "warning" },
  dream_logged: { label: "Reflection", tone: "neutral" },
  edge_reinforced: { label: "Causal Link", tone: "info" },
};

export function humanizeJourneyType(rawType: string): HumanizedJourneyType {
  const key = rawType.trim().toLowerCase();
  if (JOURNEY_TYPE_MAP[key]) {
    return JOURNEY_TYPE_MAP[key];
  }
  return { label: humanizeSlug(rawType) || "Event", tone: "neutral" };
}

export interface ProtocolMeta {
  mode: ProtocolMode;
  label: string;
  shortLabel: string;
  description: string;
}

export const PROTOCOL_META: Record<ProtocolMode, ProtocolMeta> = {
  normal: {
    mode: "normal",
    label: "Normal",
    shortLabel: "Normal",
    description: "Balanced work, campus, commute, and radar alerts.",
  },
  workshop: {
    mode: "workshop",
    label: "Workshop",
    shortLabel: "Workshop",
    description: "Deep engineering focus. Suppresses gaming & deal pings.",
  },
  afterhours: {
    mode: "afterhours",
    label: "Afterhours",
    shortLabel: "Afterhours",
    description: "Evening wind-down and gaming. Holds distant deadlines.",
  },
  barndoor: {
    mode: "barndoor",
    label: "Barndoor",
    shortLabel: "Barndoor",
    description: "Strict perimeter lockdown and security monitoring.",
  },
  ghost: {
    mode: "ghost",
    label: "Ghost",
    shortLabel: "Ghost",
    description: "Silent mode. Allows only critical Tier-0 alerts.",
  },
};

export function formatShortTimestamp(raw: string): string {
  const cleaned = stripEmojis(raw);
  if (!cleaned) return "";
  // e.g. "2026-11-24 09:13:42 WIB" -> "Nov 24, 09:13"
  const match = cleaned.match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}:\d{2})/);
  if (!match) return cleaned;
  const [, , monthStr, dayStr, timeStr] = match;
  const months = [
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
  ];
  const monthIdx = Number.parseInt(monthStr, 10) - 1;
  const month = months[monthIdx] ?? monthStr;
  return `${month} ${Number.parseInt(dayStr, 10)}, ${timeStr}`;
}

export interface HealthBaseline {
  heightCm: number | null;
  weightKg: number | null;
  targetLabel: string | null;
  bmi: number | null;
  healthyCeilingKg: number | null;
  progressPct: number | null;
}

export function extractHealthBaseline(
  metrics: Record<string, unknown> | null,
): HealthBaseline | null {
  if (!metrics) return null;
  const heightCm =
    typeof metrics.height_cm === "number" && Number.isFinite(metrics.height_cm)
      ? metrics.height_cm
      : null;
  const weightKg =
    typeof metrics.weight_kg === "number" && Number.isFinite(metrics.weight_kg)
      ? metrics.weight_kg
      : null;
  const targetLabel =
    typeof metrics.target === "string" && metrics.target.trim()
      ? humanizeSlug(metrics.target)
      : null;

  if (heightCm === null && weightKg === null && targetLabel === null) {
    return null;
  }

  let bmi: number | null = null;
  let healthyCeilingKg: number | null = null;
  let progressPct: number | null = null;

  if (heightCm && heightCm > 0 && weightKg && weightKg > 0) {
    const heightM = heightCm / 100;
    bmi = Math.round((weightKg / (heightM * heightM)) * 10) / 10;
    healthyCeilingKg = Math.round(24.9 * heightM * heightM);
    // Reference scale: how close current BMI is to healthy upper ceiling (24.9) from 40
    const clamped = Math.max(0, Math.min(100, ((40 - bmi) / (40 - 24.9)) * 100));
    progressPct = Math.round(clamped);
  }

  return {
    heightCm,
    weightKg,
    targetLabel,
    bmi,
    healthyCeilingKg,
    progressPct,
  };
}
