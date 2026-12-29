/**
 * Unified Capability Registry & 4-Tier Intent Router for Friday Desktop.
 *
 * Tier 1 — Deterministic local actions (native Rust, 0ms LLM latency, works offline!)
 * Tier 2 — Contextual local actions (configured project/folder resolution + app launch)
 * Tier 3 — Intelligence-dependent actions (AOI VPS Hybrid Intelligence)
 * Tier 4 — Complex computer-use workflows (AOI orchestration + paired OpenClaw node)
 */

export type CapabilityProvider = "native_local" | "aoi_vps" | "openclaw_node";
export type RiskLevel = "low" | "medium" | "high";

export interface CapabilityDescriptor {
  id: string;
  description: string;
  provider: CapabilityProvider;
  risk: RiskLevel;
  requiresConfirmation: boolean;
  permission: string;
  timeoutMs: number;
  supportsCancellation: boolean;
}

export const CAPABILITY_REGISTRY: readonly CapabilityDescriptor[] = [
  {
    id: "local.launch_app",
    description: "Launch an installed Windows application or alias via native Win32 ShellExecuteW",
    provider: "native_local",
    risk: "low",
    requiresConfirmation: false,
    permission: "local_launcher",
    timeoutMs: 3000,
    supportsCancellation: false,
  },
  {
    id: "local.open_url",
    description: "Open a validated http/https URL in the default browser",
    provider: "native_local",
    risk: "low",
    requiresConfirmation: false,
    permission: "local_launcher",
    timeoutMs: 3000,
    supportsCancellation: false,
  },
  {
    id: "local.open_folder",
    description: "Open a validated local folder or project alias in File Explorer",
    provider: "native_local",
    risk: "low",
    requiresConfirmation: false,
    permission: "local_launcher",
    timeoutMs: 3000,
    supportsCancellation: false,
  },
  {
    id: "local.device_metrics",
    description: "Read local Windows CPU, memory, GPU, disk, and battery metrics",
    provider: "native_local",
    risk: "low",
    requiresConfirmation: false,
    permission: "system_telemetry",
    timeoutMs: 2000,
    supportsCancellation: false,
  },
  {
    id: "local.media_control",
    description: "Control active Windows GSMTC media session (play/pause/next/previous)",
    provider: "native_local",
    risk: "low",
    requiresConfirmation: false,
    permission: "media_sessions",
    timeoutMs: 2000,
    supportsCancellation: false,
  },
  {
    id: "aoi.hybrid_intelligence",
    description: "AOI VPS hybrid reasoning, memory recall, web research, weather, and planning",
    provider: "aoi_vps",
    risk: "low",
    requiresConfirmation: false,
    permission: "aoi_network",
    timeoutMs: 45000,
    supportsCancellation: true,
  },
  {
    id: "openclaw.computer_use",
    description: "Advanced multi-step desktop workflow via paired OpenClaw Windows node (system.run / screen.snapshot / browser)",
    provider: "openclaw_node",
    risk: "medium",
    requiresConfirmation: true,
    permission: "openclaw_node",
    timeoutMs: 60000,
    supportsCancellation: true,
  },
];

export type RoutedAction =
  | {
      tier: 1 | 2;
      provider: "native_local";
      capabilityId: "local.launch_app";
      query: string;
      folderArg?: string;
      risk: RiskLevel;
      requiresConfirmation: false;
    }
  | {
      tier: 1;
      provider: "native_local";
      capabilityId: "local.open_url";
      url: string;
      risk: "low";
      requiresConfirmation: false;
    }
  | {
      tier: 1 | 2;
      provider: "native_local";
      capabilityId: "local.open_folder";
      folder: string;
      risk: "low";
      requiresConfirmation: false;
    }
  | {
      tier: 1;
      provider: "native_local";
      capabilityId: "local.device_metrics";
      risk: "low";
      requiresConfirmation: false;
    }
  | {
      tier: 1;
      provider: "native_local";
      capabilityId: "local.media_control";
      mediaAction: "play_pause" | "next" | "previous";
      risk: "low";
      requiresConfirmation: false;
    }
  | {
      tier: 1;
      provider: "native_local";
      capabilityId: "local.set_volume";
      level: number;
      risk: "low";
      requiresConfirmation: false;
    }
  | {
      tier: 1;
      provider: "native_local";
      capabilityId: "local.adjust_volume";
      delta: number;
      risk: "low";
      requiresConfirmation: false;
    }
  | {
      tier: 1;
      provider: "native_local";
      capabilityId: "local.set_mute";
      muted: boolean;
      risk: "low";
      requiresConfirmation: false;
    }
  | {
      tier: 1;
      provider: "native_local";
      capabilityId: "local.lock_pc";
      risk: "medium";
      requiresConfirmation: false;
    }
  | {
      tier: 1;
      provider: "native_local";
      capabilityId: "local.take_screenshot";
      risk: "low";
      requiresConfirmation: false;
    }
  | {
      tier: 1;
      provider: "native_local";
      capabilityId: "security.blocked_high_risk";
      reason: string;
      risk: "high";
      requiresConfirmation: true;
    }
  | {
      tier: 1;
      provider: "native_local";
      capabilityId: "local.window_control";
      windowAction: "minimize" | "maximize" | "restore" | "shrink" | "enlarge" | "close";
      targetApp?: string;
      risk: "low" | "medium";
      requiresConfirmation: false;
    }
  | {
      tier: 1;
      provider: "native_local";
      capabilityId: "local.quick_calc";
      expression: string;
      result: string;
      risk: "low";
      requiresConfirmation: false;
    }
  | {
      tier: 1;
      provider: "native_local";
      capabilityId: "local.close_app";
      query: string;
      risk: "medium";
      requiresConfirmation: false;
    }
  | {
      tier: 2;
      provider: "native_local";
      capabilityId: "local.open_browser_tabs";
      browser: string | null;
      tabs: Array<{ label: string; url: string }>;
      risk: "low";
      requiresConfirmation: false;
    }
  | {
      tier: 2;
      provider: "native_local";
      capabilityId: "local.spotify_workflow";
      playQuery: string | null;
      queueQuery: string | null;
      risk: "low";
      requiresConfirmation: false;
    }
  | {
      tier: 1;
      provider: "native_local";
      capabilityId: "local.device_diagnosis";
      query: string;
      risk: "low";
      requiresConfirmation: false;
    }
  | {
      tier: 3;
      provider: "aoi_vps";
      capabilityId: "aoi.web_search";
      query: string;
      risk: "low";
      requiresConfirmation: false;
    }
  | {
      tier: 3;
      provider: "aoi_vps";
      capabilityId: "aoi.hybrid_intelligence";
      risk: "low";
      requiresConfirmation: false;
    }
  | {
      tier: 4;
      provider: "openclaw_node";
      capabilityId: "openclaw.computer_use";
      risk: "medium";
      requiresConfirmation: true;
    };

const HIGH_RISK_RE =
  /\b(rm\s+-rf|del\s+\/|format\s+[a-z]:|delete\s+all\s+files|uninstall\s+|shutdown\s+|regedit|powershell\s+-enc|run\s+shell\s+command|install\s+software|hapus\s+semua\s+file)\b/i;

const MULTI_STEP_COMPUTER_USE_RE =
  /\b(and\s+configure|and\s+import|screen\.snapshot|inspect\s+my\s+screen|click\s+the\s+button|automate\s+across|navigate\s+several|openclaw\s+node)\b/i;

const RESEARCH_OR_QUESTION_RE =
  /\b(best|better|compare|comparison|alternative|recommend|what\s+is|how\s+to|why\s+|find\s+a\s+good|research|cari\s+aplikasi|rekomendasi|bandingkan)\b/i;

const KNOWN_FOLDERS = new Set([
  "downloads",
  "download",
  "documents",
  "docs",
  "desktop",
  "aoi",
  "aoi project",
  "my aoi project",
  "current aoi project",
  "friday",
  "friday project",
  "my friday project",
  "friday desktop",
  "friday-desktop",
]);

const DEVICE_DIAGNOSIS_RE =
  /\b(overheat(?:ing)?|kepanasan|panas\s+banget|throttl(?:e|ing)|fan\s+(?:loud|keras|berisik)|battery\s+drain(?:ing)?|baterai\s+(?:boros|cepat\s+habis)|lagging|lemot|high\s+(?:cpu|ram|gpu|memory))\b/i;

const WEB_SEARCH_RE =
  /^(?:search(?:\s+(?:the\s+web|online|google))?(?:\s+for)?|google|look\s+up|find\s+me|cari(?:\s+di\s+(?:web|google|internet))?|carikan|cariin)\s+(.+)$/i;

const KNOWN_WEB_SITES: Record<string, { label: string; url: string }> = {
  youtube: { label: "YouTube", url: "https://www.youtube.com" },
  yt: { label: "YouTube", url: "https://www.youtube.com" },
  spotify: { label: "Spotify", url: "https://open.spotify.com" },
  google: { label: "Google", url: "https://www.google.com" },
  gmail: { label: "Gmail", url: "https://mail.google.com" },
  drive: { label: "Google Drive", url: "https://drive.google.com" },
  "google drive": { label: "Google Drive", url: "https://drive.google.com" },
  github: { label: "GitHub", url: "https://github.com" },
  chatgpt: { label: "ChatGPT", url: "https://chatgpt.com" },
  claude: { label: "Claude", url: "https://claude.ai" },
  whatsapp: { label: "WhatsApp", url: "https://web.whatsapp.com" },
  notion: { label: "Notion", url: "https://www.notion.so" },
  figma: { label: "Figma", url: "https://www.figma.com" },
  calendar: { label: "Google Calendar", url: "https://calendar.google.com" },
  "google calendar": { label: "Google Calendar", url: "https://calendar.google.com" },
  docs: { label: "Google Docs", url: "https://docs.google.com" },
  sheets: { label: "Google Sheets", url: "https://sheets.google.com" },
  maps: { label: "Google Maps", url: "https://maps.google.com" },
  translate: { label: "Google Translate", url: "https://translate.google.com" },
};

function resolveWebSiteToken(raw: string): { label: string; url: string } | null {
  const clean = raw
    .trim()
    .replace(/^(?:and|dan|serta|for|untuk|tab|tabs?)\s+/i, "")
    .replace(/[.!?]+$/g, "")
    .trim();
  if (!clean) return null;
  const low = clean.toLowerCase();
  if (KNOWN_WEB_SITES[low]) return KNOWN_WEB_SITES[low];
  if (/^https?:\/\//i.test(clean)) {
    return { label: clean.replace(/^https?:\/\/(?:www\.)?/i, "").split("/")[0], url: clean };
  }
  if (/^[a-z0-9-]+(\.[a-z0-9-]+)+(\/\S*)?$/i.test(clean) && !low.endsWith(".exe")) {
    return { label: clean, url: `https://${clean}` };
  }
  return null;
}

/**
 * Parses multi-tab browser commands like:
 * - "Open Chrome and create five tabs for YouTube, Spotify, Google, Gmail, and Drive"
 * - "Open YouTube, Spotify, Google, Gmail, and Drive"
 * - "Buka YouTube, Gmail, dan Google Drive di Chrome"
 */
function parseBrowserTabsCommand(text: string): { browser: string | null; tabs: Array<{ label: string; url: string }> } | null {
  let browser: string | null = null;
  let sitesSegment = "";

  // Pattern 1: "Open Chrome and create/open N tabs (for) <sites>"
  const m1 = text.match(
    /^(?:open|launch|buka)\s+(chrome|google\s+chrome|edge|firefox|brave)\s+(?:and|dan|lalu|terus)\s+(?:create|open|bikin|buat|buka)\s+(?:\d+|two|three|four|five|six|seven|eight|dua|tiga|empat|lima|enam|several|multiple)?\s*tabs?(?:\s+(?:for|with|untuk|ke|isikan|isi))?\s*(.*)$/i,
  );
  if (m1) {
    browser = m1[1].trim();
    sitesSegment = (m1[2] || "").trim();
    // Handle "Open Chrome and create five tabs" with no specific sites -> open 5 new-tab Google pages
    if (!sitesSegment) {
      const countWord = text.match(/\b(\d+|two|three|four|five|six|dua|tiga|empat|lima|enam)\s+tabs?\b/i)?.[1]?.toLowerCase();
      const wordMap: Record<string, number> = { two: 2, dua: 2, three: 3, tiga: 3, four: 4, empat: 4, five: 5, lima: 5, six: 6, enam: 6 };
      const count = Math.max(2, Math.min(8, wordMap[countWord || ""] || Number(countWord) || 2));
      return {
        browser,
        tabs: Array.from({ length: count }, (_, idx) => ({
          label: `Tab ${idx + 1}`,
          url: "https://www.google.com",
        })),
      };
    }
  }

  // Pattern 2: "Open/Buka <site1>, <site2>, and <site3> (in/di Chrome)"
  if (!sitesSegment) {
    const m2 = text.match(
      /^(?:open|buka|bukain)\s+(.+?)(?:\s+(?:in|on|di|pakai)\s+(chrome|google\s+chrome|edge|firefox|brave))?[.!?]*$/i,
    );
    if (!m2) return null;
    sitesSegment = m2[1].trim();
    browser = m2[2]?.trim() || null;
  }

  // Must contain a list separator (comma, "and", "dan") so single URLs stay on local.open_url
  if (!/,|\band\b|\bdan\b/i.test(sitesSegment)) return null;

  const rawTokens = sitesSegment
    .split(/\s*,\s*(?:and\s+|dan\s+)?|\s+(?:and|dan)\s+/i)
    .map((s) => s.trim())
    .filter(Boolean);
  if (rawTokens.length < 2) return null;

  const tabs: Array<{ label: string; url: string }> = [];
  for (const tok of rawTokens) {
    const resolved = resolveWebSiteToken(tok);
    if (!resolved) return null; // Every token must be a recognized site/URL to avoid hijacking app combos
    tabs.push(resolved);
  }
  return tabs.length >= 2 ? { browser, tabs } : null;
}

/**
 * Parses Spotify play / queue workflows:
 * - "Open Spotify, play <song A>, then add <song B> to the queue"
 * - "Play <song A> on Spotify"
 */
function parseSpotifyWorkflow(text: string): { playQuery: string | null; queueQuery: string | null } | null {
  if (!/\bspotify\b/i.test(text)) return null;
  const playMatch = text.match(
    /\b(?:play|putar|putarin|setel|search(?:\s+for)?|find(?:\s+an?|\s+the)?)\s+(?:song\s+|track\s+|lagu\s+)?(.+?)(?:\s*(?:,|then|and\s+then|lalu|terus|\bon\s+spotify|\bin\s+spotify|\bdi\s+spotify|$))/i,
  );
  const queueMatch = text.match(
    /\b(?:add|queue|antriin|masukin)\s+(?:song\s+|track\s+|lagu\s+)?(.+?)(?:\s+(?:to\s+(?:the\s+)?queue|ke\s+(?:antrian|queue))|[.!?]*$)/i,
  );
  const playQuery = playMatch?.[1]?.trim() || null;
  const queueQuery = queueMatch?.[1]?.trim() || null;
  if (!playQuery && !queueQuery) return null;
  return { playQuery, queueQuery };
}

/**
 * Splits a safe multi-step local command (e.g. "open Chrome and mute the volume",
 * "buka Spotify lalu volume 40%") into ordered deterministic local actions.
 * Returns null if fewer than 2 clauses or if any clause is not a low-risk local action.
 */
export function splitCompoundLocalCommand(rawInput: string): RoutedAction[] | null {
  const cleaned = (rawInput || "")
    .trim()
    .replace(/^(?:(?:hey|hei|hi|hai|ok|okay)\s+)?friday[,:\s]+/i, "")
    .trim();
  const parts = cleaned
    .split(/\s+(?:and\s+then|and|then|lalu|terus|kemudian)\s+/i)
    .map((p) => p.trim())
    .filter(Boolean);
  if (parts.length < 2 || parts.length > 4) return null;

  const actions: RoutedAction[] = [];
  for (const part of parts) {
    const routed = classifyIntent(part);
    if (
      routed.provider !== "native_local" ||
      routed.capabilityId === "security.blocked_high_risk" ||
      routed.capabilityId === "local.device_diagnosis" ||
      routed.risk === "high"
    ) {
      return null;
    }
    actions.push(routed);
  }
  return actions;
}

import { evaluateQuickCalcLocal } from "./quickCalc";
export { evaluateQuickCalcLocal } from "./quickCalc";

/**
 * Deterministic 4-Tier Intent Router.
 * Simple local actions execute natively in < 15ms without touching the LLM or VPS.
 */
export function classifyIntent(rawInput: string): RoutedAction {
  const rawTrimmed = (rawInput || "").trim();
  // Strip optional leading wake/politeness prefixes so "Friday, bukain Antigravity" & "Tolong focus window Chrome" work naturally
  const text = rawTrimmed
    .replace(/^(?:(?:hey|hei|hi|hai|ok|okay)\s+)?friday[,:\s]+/i, "")
    .replace(/^(?:tolong|coba|please|bisa(?:\s+tolong)?)\s+/i, "")
    .trim();
  const low = text.toLowerCase();

  // 0. Guard high-risk destructive / arbitrary shell commands immediately
  if (HIGH_RISK_RE.test(text)) {
    return {
      tier: 1,
      provider: "native_local",
      capabilityId: "security.blocked_high_risk",
      reason: "High-risk system/shell operation requires explicit user confirmation and cannot auto-execute from chat.",
      risk: "high",
      requiresConfirmation: true,
    };
  }

  // 1. Tier 4: Complex multi-step computer-use workflows -> AOI + OpenClaw node
  if (MULTI_STEP_COMPUTER_USE_RE.test(text)) {
    return {
      tier: 4,
      provider: "openclaw_node",
      capabilityId: "openclaw.computer_use",
      risk: "medium",
      requiresConfirmation: true,
    };
  }

  // 2a-0. Tier 1 offline quick calculations & unit conversions (< 1ms, zero LLM!)
  const quickCalc = evaluateQuickCalcLocal(text);
  if (quickCalc) {
    return {
      tier: 1,
      provider: "native_local",
      capabilityId: "local.quick_calc",
      expression: quickCalc.expression,
      result: quickCalc.result,
      risk: "low",
      requiresConfirmation: false,
    };
  }

  // 2a. Local hardware diagnostic questions ("Why is my laptop overheating?") -> gather real local metrics first, then diagnose via AOI
  if (
    !/\b(vps|server|remote|cloud|container|docker)\b/i.test(text) &&
    DEVICE_DIAGNOSIS_RE.test(text)
  ) {
    return {
      tier: 1,
      provider: "native_local",
      capabilityId: "local.device_diagnosis",
      query: text,
      risk: "low",
      requiresConfirmation: false,
    };
  }

  // 2b. Spotify-targeted search/find/play ALWAYS stays native inside Spotify (never hits WEB_SEARCH_RE)
  if (/\bspotify\b/i.test(text) && /\b(?:search|find|play|queue|putar|setel)\b/i.test(text)) {
    const spPre = parseSpotifyWorkflow(text);
    if (spPre) {
      return {
        tier: 2,
        provider: "native_local",
        capabilityId: "local.spotify_workflow",
        playQuery: spPre.playQuery,
        queueQuery: spPre.queueQuery,
        risk: "low",
        requiresConfirmation: false,
      };
    }
  }

  // 2c. Explicit web search requests -> AOI web_search capability
  const searchMatch = text.match(WEB_SEARCH_RE);
  if (searchMatch && searchMatch[1].trim().length >= 2) {
    return {
      tier: 3,
      provider: "aoi_vps",
      capabilityId: "aoi.web_search",
      query: searchMatch[1].trim(),
      risk: "low",
      requiresConfirmation: false,
    };
  }

  // 2c. Tier 3: Research, comparison, or general intelligence questions -> AOI VPS
  if (RESEARCH_OR_QUESTION_RE.test(text)) {
    return {
      tier: 3,
      provider: "aoi_vps",
      capabilityId: "aoi.hybrid_intelligence",
      risk: "low",
      requiresConfirmation: false,
    };
  }

  // 3. Tier 1: Local device CPU / RAM / GPU queries (never hijack VPS/server queries!)
  if (
    !/\b(vps|server|remote|cloud|container|docker)\b/i.test(text) &&
    (/\b(show|check|cek|lihat)\b.*\b(cpu|ram|memory|memori|gpu|disk|battery|baterai|pc\s+status|device\s+status)\b/i.test(
      text,
    ) ||
      /^(cpu|ram|memory|gpu|pc status|device status)\??$/i.test(low))
  ) {
    return {
      tier: 1,
      provider: "native_local",
      capabilityId: "local.device_metrics",
      risk: "low",
      requiresConfirmation: false,
    };
  }

  // 4. Tier 1: Local Windows GSMTC Media commands
  if (/^(play|pause|resume|play\/pause|stop music|lanjut musik|jeda musik)$/i.test(low)) {
    return {
      tier: 1,
      provider: "native_local",
      capabilityId: "local.media_control",
      mediaAction: "play_pause",
      risk: "low",
      requiresConfirmation: false,
    };
  }
  if (/^(next|next track|next song|skip|lagu selanjutnya)$/i.test(low)) {
    return {
      tier: 1,
      provider: "native_local",
      capabilityId: "local.media_control",
      mediaAction: "next",
      risk: "low",
      requiresConfirmation: false,
    };
  }
  if (/^(prev|previous|previous track|previous song|lagu sebelumnya)$/i.test(low)) {
    return {
      tier: 1,
      provider: "native_local",
      capabilityId: "local.media_control",
      mediaAction: "previous",
      risk: "low",
      requiresConfirmation: false,
    };
  }

  // 4b. Tier 1: Native Windows Volume, Mute, Lock PC, and Screenshot voice commands
  const volMatch = text.match(
    /(?:(?:set|turn|change)\s+(?:the\s+)?volume(?:\s+(?:up|down))?\s*(?:to|ke)?|volume(?:\s+(?:to|ke))?|atur\s+volume(?:\s+ke)?)\s+(\d{1,3})\s*(?:%|percent|persen)?/i,
  );
  if (volMatch) {
    const level = Math.max(0, Math.min(100, Number(volMatch[1])));
    return {
      tier: 1,
      provider: "native_local",
      capabilityId: "local.set_volume",
      level,
      risk: "low",
      requiresConfirmation: false,
    };
  }
  if (/^(?:(?:please|can\s+you)\s+)?(?:(?:increase|raise|turn\s+up|bump\s+up)\s+(?:the\s+)?volume|volume\s+up|louder|naik(?:in|kan)?\s+volume)[.!?]*$/i.test(low)) {
    return {
      tier: 1,
      provider: "native_local",
      capabilityId: "local.adjust_volume",
      delta: 10,
      risk: "low",
      requiresConfirmation: false,
    };
  }
  if (/^(?:(?:please|can\s+you)\s+)?(?:(?:decrease|lower|turn\s+down)\s+(?:the\s+)?volume|volume\s+down|quieter|softer|turun(?:in|kan)?\s+volume)[.!?]*$/i.test(low)) {
    return {
      tier: 1,
      provider: "native_local",
      capabilityId: "local.adjust_volume",
      delta: -10,
      risk: "low",
      requiresConfirmation: false,
    };
  }
  if (/^(?:mute(?:\s+(?:the\s+)?(?:audio|volume|sound|pc|computer|it))?|bisukan(?:\s+suara)?|matikan\s+suara)[.!?]*$/i.test(low)) {
    return {
      tier: 1,
      provider: "native_local",
      capabilityId: "local.set_mute",
      muted: true,
      risk: "low",
      requiresConfirmation: false,
    };
  }
  if (/^(?:unmute(?:\s+(?:the\s+)?(?:audio|volume|sound|pc|computer|it))?|nyalakan\s+suara)[.!?]*$/i.test(low)) {
    return {
      tier: 1,
      provider: "native_local",
      capabilityId: "local.set_mute",
      muted: false,
      risk: "low",
      requiresConfirmation: false,
    };
  }
  if (/^(lock\s+(?:my\s+)?(?:computer|pc|screen|windows)|kunci\s+(?:layar|komputer|pc))[.!?]*$/i.test(low)) {
    return {
      tier: 1,
      provider: "native_local",
      capabilityId: "local.lock_pc",
      risk: "medium",
      requiresConfirmation: false,
    };
  }
  if (/^(?:take\s+a?\s*screenshot|screenshot|capture\s+screen|ambil\s+screenshot)[.!?]*$/i.test(low)) {
    return {
      tier: 1,
      provider: "native_local",
      capabilityId: "local.take_screenshot",
      risk: "low",
      requiresConfirmation: false,
    };
  }

  // 4c-0. Tier 1: Native active/named window control (minimize, maximize, restore, shrink, enlarge, close it/this window)
  if (/^(?:make\s+(?:it|that|this(?:\s+window)?)\s+smaller|shrink\s+(?:it|that|this(?:\s+window)?))[.!?]*$/i.test(low)) {
    return {
      tier: 1,
      provider: "native_local",
      capabilityId: "local.window_control",
      windowAction: "shrink",
      risk: "low",
      requiresConfirmation: false,
    };
  }
  if (/^(?:make\s+(?:it|that|this(?:\s+window)?)\s+(?:bigger|larger)|enlarge\s+(?:it|that|this(?:\s+window)?))[.!?]*$/i.test(low)) {
    return {
      tier: 1,
      provider: "native_local",
      capabilityId: "local.window_control",
      windowAction: "enlarge",
      risk: "low",
      requiresConfirmation: false,
    };
  }
  if (/^(?:put\s+(?:it|that|this(?:\s+window)?)\s+back|undo\s+(?:window\s+)?(?:move|resize))[.!?]*$/i.test(low)) {
    return {
      tier: 1,
      provider: "native_local",
      capabilityId: "local.window_control",
      windowAction: "restore",
      risk: "low",
      requiresConfirmation: false,
    };
  }
  const winActMatch = text.match(/^(minimize|maximize|restore)\s+(it|that|this(?:\s+window)?|[a-z0-9 ._-]{2,28})[.!?]*$/i);
  if (winActMatch && !/\b(tab|tabs|backup)\b/i.test(winActMatch[2])) {
    const rawTgt = winActMatch[2].trim();
    const isPronoun = /^(?:it|that|this(?:\s+window)?)$/i.test(rawTgt);
    return {
      tier: 1,
      provider: "native_local",
      capabilityId: "local.window_control",
      windowAction: winActMatch[1].toLowerCase() as "minimize" | "maximize" | "restore",
      targetApp: isPronoun ? undefined : rawTgt,
      risk: "low",
      requiresConfirmation: false,
    };
  }
  if (/^(?:close|quit|exit)\s+(?:it|that|this(?:\s+(?:window|app))?)[.!?]*$/i.test(low)) {
    return {
      tier: 1,
      provider: "native_local",
      capabilityId: "local.window_control",
      windowAction: "close",
      risk: "medium",
      requiresConfirmation: false,
    };
  }

  // 4c. Tier 1: Close running application ("Close Chrome", "Tutup Notepad")
  const closeMatch = text.match(/^(?:close|quit|exit|tutup|keluar(?:\s+dari)?)\s+([a-z0-9 ._-]+?)(?:\s+(?:window|app|dong|ya))?[.!?]*$/i);
  if (closeMatch && !/\b(tab|tabs|island|notch)\b/i.test(closeMatch[1])) {
    return {
      tier: 1,
      provider: "native_local",
      capabilityId: "local.close_app",
      query: closeMatch[1].trim(),
      risk: "medium",
      requiresConfirmation: false,
    };
  }

  // 4d. Tier 2: Browser Multi-Tab Workflow ("Open Chrome and create five tabs for YouTube, Spotify, Google, Gmail, and Drive")
  const browserTabs = parseBrowserTabsCommand(text);
  if (browserTabs) {
    return {
      tier: 2,
      provider: "native_local",
      capabilityId: "local.open_browser_tabs",
      browser: browserTabs.browser,
      tabs: browserTabs.tabs,
      risk: "low",
      requiresConfirmation: false,
    };
  }

  // 4e. Tier 2: Spotify Play / Queue Workflow ("Open Spotify, play song A, then queue song B")
  const spotifyFlow = parseSpotifyWorkflow(text);
  if (spotifyFlow) {
    return {
      tier: 2,
      provider: "native_local",
      capabilityId: "local.spotify_workflow",
      playQuery: spotifyFlow.playQuery,
      queueQuery: spotifyFlow.queueQuery,
      risk: "low",
      requiresConfirmation: false,
    };
  }

  // 5. Tier 2: Contextual "Open <project/folder> in <app>"
  const openInMatch = text.match(
    /^(?:open|launch|buka)\s+(?:the\s+|my\s+)?(.+?)\s+(?:in|with|di|pakai)\s+([a-z0-9 ._-]+?)[.!?]*$/i,
  );
  if (openInMatch) {
    const folder = openInMatch[1].trim();
    const app = openInMatch[2].trim();
    return {
      tier: 2,
      provider: "native_local",
      capabilityId: "local.launch_app",
      query: app,
      folderArg: folder,
      risk: "medium",
      requiresConfirmation: false,
    };
  }

  // 6. Tier 1 / Tier 2: "Open / Launch / Switch to / Focus / Bukain <url | folder | app>"
  // Skip multi-clause compound instructions ("open Spotify terus play playlist gue") so AOI can orchestrate both steps.
  const openMatch =
    !/\b(terus|lalu|kemudian|and\s+then|and\s+play)\b/i.test(text)
      ? text.match(
          /^(?:open|launch|start|run|buka|bukain|bukakan|jalanin|switch\s+to|pindah\s+ke|focus(?:\s+window)?|fokus(?:in)?(?:\s+window)?|bring\s+(?:up\s+)?)\s+(.+?)(?:\s+(?:forward|yang\s+tadi|dong|ya|sekarang))?[.!?]*$/i,
        )
      : null;
  if (openMatch) {
    const target = openMatch[1].trim();
    const targetLow = target.toLowerCase();

    // Direct URL or domain
    if (
      /^https?:\/\//i.test(target) ||
      (/^[a-z0-9-]+(\.[a-z0-9-]+)+(\/\S*)?$/i.test(target) && !targetLow.endsWith(".exe"))
    ) {
      return {
        tier: 1,
        provider: "native_local",
        capabilityId: "local.open_url",
        url: target,
        risk: "low",
        requiresConfirmation: false,
      };
    }

    // Explicit Windows drive path or known folder alias
    if (/^[a-z]:\\/i.test(target) || KNOWN_FOLDERS.has(targetLow) || targetLow.endsWith(" folder")) {
      const cleanFolder = target.replace(/\s+folder$/i, "").trim();
      return {
        tier: KNOWN_FOLDERS.has(cleanFolder.toLowerCase()) ? 2 : 1,
        provider: "native_local",
        capabilityId: "local.open_folder",
        folder: cleanFolder,
        risk: "low",
        requiresConfirmation: false,
      };
    }

    // Standard installed application / alias
    return {
      tier: 1,
      provider: "native_local",
      capabilityId: "local.launch_app",
      query: target,
      risk: "low",
      requiresConfirmation: false,
    };
  }

  // Default: AOI Hybrid Intelligence
  return {
    tier: 3,
    provider: "aoi_vps",
    capabilityId: "aoi.hybrid_intelligence",
    risk: "low",
    requiresConfirmation: false,
  };
}
