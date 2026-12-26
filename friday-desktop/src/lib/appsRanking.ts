/**
 * Adaptive Application Ranking & Workflow Intelligence Engine for Friday Notch Apps Launcher.
 *
 * Pure, deterministic, sub-millisecond scoring built strictly from recorded activity signals,
 * explicit user pins, running windows, and evidence-backed workflow co-occurrences.
 *
 * Design guarantees:
 * - Zero hardcoded preferred apps (no permanently boosted Spotify/Chrome/VS Code).
 * - Combines explicit pinning, exponential recency decay (72h half-life), capped log-dampened
 *   active duration (one marathon session never dominates permanently), multi-day consistency,
 *   debounced session blocks + launcher launches (not raw focus bounces), and subtle live context.
 * - Clean cold-start behavior when insufficient activity history exists.
 * - Zero `.exe` filenames shown to the user; auxiliary shortcuts (uninstallers, readmes, updaters)
 *   stay searchable without polluting frequent grids.
 * - Zero duplicate apps across Frequent and Recent sections.
 */

import type {
  AppRegistryEntry,
  LauncherAppSignal,
  LauncherIntelligenceSnapshot,
} from "../types";

export type LauncherCategory =
  | "development"
  | "communication"
  | "browsing"
  | "media"
  | "productivity"
  | "design"
  | "gaming"
  | "utilities"
  | "other";

export const LAUNCHER_CATEGORY_META: ReadonlyArray<{
  id: LauncherCategory;
  label: string;
}> = [
  { id: "development", label: "Dev" },
  { id: "browsing", label: "Web" },
  { id: "media", label: "Media" },
  { id: "communication", label: "Chat" },
  { id: "productivity", label: "Work" },
  { id: "design", label: "Design" },
  { id: "gaming", label: "Games" },
  { id: "utilities", label: "Tools" },
  { id: "other", label: "Other" },
];

export interface RunningWindowLite {
  hwnd?: number;
  exeName?: string;
  exePath?: string;
  title?: string;
}

export interface RankedLauncherApp {
  entry: AppRegistryEntry;
  /** Human-clean label (never exposes `.exe` / `.lnk` suffixes). */
  cleanName: string;
  /** Lowercased exe stem when available (for search/matching only, never shown directly). */
  exeStem: string;
  category: LauncherCategory;
  pinned: boolean;
  pinIndex: number;
  running: boolean;
  runningWindowCount: number;
  score: number;
  hasActivity: boolean;
  isAuxShortcut: boolean;
  activeMs: number;
  recentActiveMs7d: number;
  distinctDays: number;
  sessionBlocks: number;
  lastUsedMs: number;
  trackedAppId: string | null;
}

export interface ResolvedWorkflowShortcut {
  workflowId: string;
  name: string;
  occurrences: number;
  confirmed: boolean;
  apps: [RankedLauncherApp, RankedLauncherApp];
  shortLabel: string;
}

export interface LauncherViewModel {
  isPersonalized: boolean;
  frequent: RankedLauncherApp[];
  recent: RankedLauncherApp[];
  all: RankedLauncherApp[];
  workflows: ResolvedWorkflowShortcut[];
  categoryCounts: Record<LauncherCategory, number>;
  totalInstalled: number;
}

const RECENCY_HALF_LIFE_HOURS = 72;
const RECENT_STRIP_MAX_AGE_MS = 48 * 3600_000;
const GENERIC_WRAPPERS = new Set([
  "cmd",
  "powershell",
  "pwsh",
  "explorer",
  "javaw",
  "java",
  "python",
  "pythonw",
  "update",
  "updater",
  "setup",
  "launcher",
  "rundll32",
  "msiexec",
  "wscript",
  "cscript",
  "conhost",
]);

const AUX_SHORTCUT_RE =
  /^(?:uninstall|remove\s+|about\s+|readme|release\s+notes|license|manual|help\b|documentation|==\s*)|(?:\b(?:uninstaller|uninstall|update\s+checker|crash\s+reporter|bug\s+report|website|official\s+site|changelog|diagnostic\s+tool|setup\s+wizard)\b)/i;

const SOURCE_PRIORITY: Record<string, number> = {
  custom_entry: 5,
  start_menu: 4,
  packaged_uwp: 3,
  system_builtin: 2,
  custom_dir: 2,
  registry_app_paths: 1,
};

/** Remove `.exe` / `.lnk` / `.bat` suffixes and stray punctuation for clean UI labels. */
export function sanitizeAppLabel(raw: string): string {
  const cleaned = (raw || "")
    .trim()
    .replace(/\.(?:exe|lnk|appref-ms|bat|cmd|msc|url)$/i, "")
    .replace(/\s+/g, " ")
    .trim();
  return cleaned || "Application";
}

export function extractExeStem(pathOrName: string): string {
  const trimmed = (pathOrName || "").trim();
  if (!trimmed || trimmed.startsWith("shell:") || trimmed.startsWith("ms-settings:")) {
    return "";
  }
  const base = trimmed.split(/[\\/]/).pop() || trimmed;
  return base.replace(/\.(?:exe|lnk|bat|cmd|com)$/i, "").trim().toLowerCase();
}

function normKey(s: string): string {
  return sanitizeAppLabel(s)
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
}

export function isAuxiliaryShortcut(displayName: string, targetPath = ""): boolean {
  const clean = sanitizeAppLabel(displayName);
  if (AUX_SHORTCUT_RE.test(clean)) return true;
  if (/unins\d+\.exe$/i.test(targetPath)) return true;
  return false;
}

/**
 * Conservative category classification:
 * Uses verified activity-tracker category first; falls back to high-confidence app identity cues;
 * leaves uncertain applications in `"other"` rather than guessing inaccurately.
 */
export function classifyLauncherCategory(
  cleanName: string,
  exeStem: string,
  trackedCategory?: string | null,
): LauncherCategory {
  const hay = `${cleanName} ${exeStem}`.toLowerCase();

  // Explicit browsers map to "browsing" even when tracker labels them "research"
  if (
    /\b(?:chrome|firefox|edge|brave|opera|vivaldi|arc|zen\s*browser|tor\s*browser|waterfox|librewolf)\b/.test(
      hay,
    )
  ) {
    return "browsing";
  }

  const tc = (trackedCategory || "").trim().toLowerCase();
  if (tc === "development") return "development";
  if (tc === "communication") return "communication";
  if (tc === "media") return "media";
  if (tc === "gaming") return "gaming";
  if (tc === "creative") return "design";
  if (tc === "writing") return "productivity";

  if (
    /\b(?:visual studio|vs\s*code|code|intellij|pycharm|webstorm|goland|clion|rider|android studio|cursor|antigravity|windsurf|zed|sublime|neovim|vim|terminal|powershell|git\s*bash|docker|postman|insomnia|dbeaver|datagrip|github desktop|wsl|putty|winscp|filezilla|wireshark)\b/.test(
      hay,
    )
  ) {
    return "development";
  }
  if (
    /\b(?:discord|telegram|whatsapp|slack|teams|zoom|signal|messenger|skype|thunderbird|outlook|mail|line|viber)\b/.test(
      hay,
    )
  ) {
    return "communication";
  }
  if (
    /\b(?:spotify|vlc|itunes|apple music|foobar|audacity|obs\s*studio|mpv|potplayer|mpc-hc|tidal|deezer|soundcloud|plex|stremio|voicemeeter|equalizer|premiere|davinci|after effects|handbrake)\b/.test(
      hay,
    )
  ) {
    return "media";
  }
  if (
    /\b(?:figma|photoshop|illustrator|blender|gimp|inkscape|krita|canva|lightroom|affinity|aseprite|xd|cinema\s*4d|maya|zbrush)\b/.test(
      hay,
    )
  ) {
    return "design";
  }
  if (
    /\b(?:steam|epic games|riot|valorant|dota|league of legends|battle\.net|ubisoft|ea\s*app|gog\s*galaxy|xbox|minecraft|genshin|wuthering|honkai|overwolf|playnite|geforce|nvidia\s*app|razer|logitech\s*g\s*hub)\b/.test(
      hay,
    )
  ) {
    return "gaming";
  }
  if (
    /\b(?:notion|obsidian|onenote|word|excel|powerpoint|libreoffice|acrobat|pdf|todoist|trello|linear|calendar|notepad|evernote|typora|logseq|anki|wps)\b/.test(
      hay,
    )
  ) {
    return "productivity";
  }
  if (
    /\b(?:calculator|task manager|settings|control panel|7-zip|winrar|everything|powertoys|lightshot|sharex|snipp|cpu-z|hwinfo|msi\s*afterburner|rtss|process\s*lasso|crystaldisk|rufus|tailscale|wireguard|openvpn|1password|bitwarden|keepass|google drive|onedrive|dropbox|explorer)\b/.test(
      hay,
    )
  ) {
    return "utilities";
  }
  return "other";
}

/**
 * Precision 1-to-1 assignment from recorded `LauncherAppSignal` records to installed
 * `AppRegistryEntry` items so a single tracked app (e.g. Steam) can never accidentally
 * attach its usage history to an unrelated sub-launcher or companion shortcut.
 */
function assignSignalsToEntries(
  entries: AppRegistryEntry[],
  signals: LauncherAppSignal[],
): Map<string, LauncherAppSignal> {
  const assigned = new Map<string, LauncherAppSignal>();
  const usedEntryIds = new Set<string>();

  const meta = entries.map((entry) => {
    const cleanName = sanitizeAppLabel(entry.displayName);
    const normName = normKey(cleanName);
    const exeStem = extractExeStem(entry.targetPath);
    const aliasNorms = new Set(
      (entry.aliases || []).map((a) => normKey(a)).filter((a) => a.length >= 3),
    );
    return {
      entry,
      cleanName,
      normName,
      exeStem,
      aliasNorms,
      srcRank: SOURCE_PRIORITY[entry.source] ?? 0,
      isAux: isAuxiliaryShortcut(cleanName, entry.targetPath),
    };
  });

  // Signals are ordered strongest/most-recent first
  for (const sig of signals) {
    const sigStem = extractExeStem(sig.exeName || sig.exePath);
    const sigNorm = normKey(sig.displayName);
    let bestEntryId: string | null = null;
    let bestScore = 0;

    for (const m of meta) {
      if (usedEntryIds.has(m.entry.id) || m.isAux) continue;
      let matchTier = 0;
      if (sigStem && !GENERIC_WRAPPERS.has(sigStem) && m.exeStem && m.exeStem === sigStem) {
        matchTier = 300;
      } else if (sigNorm && m.normName === sigNorm) {
        matchTier = 260;
      } else if (sigNorm && m.aliasNorms.has(sigNorm)) {
        matchTier = 180;
      } else if (
        sigStem &&
        !GENERIC_WRAPPERS.has(sigStem) &&
        m.aliasNorms.has(sigStem) &&
        (m.normName.startsWith(sigStem) || sigNorm.startsWith(m.normName))
      ) {
        matchTier = 140;
      }
      if (matchTier === 0) continue;
      const total = matchTier + m.srcRank * 8 - Math.min(40, m.cleanName.length);
      if (total > bestScore) {
        bestScore = total;
        bestEntryId = m.entry.id;
      }
    }

    if (bestEntryId) {
      assigned.set(bestEntryId, sig);
      usedEntryIds.add(bestEntryId);
    }
  }
  return assigned;
}

function countRunningWindows(
  entry: AppRegistryEntry,
  cleanName: string,
  exeStem: string,
  sig: LauncherAppSignal | null,
  windows: RunningWindowLite[],
): number {
  const sigStem = sig ? extractExeStem(sig.exeName || sig.exePath) : "";
  const cleanLow = cleanName.toLowerCase();
  const aliasSet = new Set(
    (entry.aliases || [])
      .map((a) => a.trim().toLowerCase())
      .filter((a) => a.length >= 3 && !GENERIC_WRAPPERS.has(a)),
  );
  let count = 0;
  for (const w of windows) {
    const wExe = extractExeStem(w.exeName || w.exePath || "");
    const wTitle = (w.title || "").toLowerCase();
    if (sigStem && wExe && wExe === sigStem) {
      count += 1;
      continue;
    }
    if (exeStem && !GENERIC_WRAPPERS.has(exeStem) && wExe && wExe === exeStem) {
      count += 1;
      continue;
    }
    if (wExe && aliasSet.has(wExe)) {
      count += 1;
      continue;
    }
    if (cleanLow.length >= 4 && wTitle && (wTitle === cleanLow || wTitle.endsWith(` - ${cleanLow}`))) {
      count += 1;
    }
  }
  return count;
}

function deduplicateEntries(entries: AppRegistryEntry[]): AppRegistryEntry[] {
  // Collapse exact-same normalized displayName duplicates (e.g. Start Menu + Registry stub)
  // keeping the highest-priority launch source and merging aliases/launch counts.
  const byKey = new Map<string, AppRegistryEntry>();
  for (const raw of entries) {
    if (!raw || raw.valid === false) continue;
    const key = normKey(raw.displayName);
    if (!key) continue;
    const prev = byKey.get(key);
    if (!prev) {
      byKey.set(key, raw);
      continue;
    }
    const prevRank = SOURCE_PRIORITY[prev.source] ?? 0;
    const nextRank = SOURCE_PRIORITY[raw.source] ?? 0;
    const winner =
      nextRank > prevRank ||
      (nextRank === prevRank && (raw.launchCount ?? 0) > (prev.launchCount ?? 0))
        ? raw
        : prev;
    const loser = winner === raw ? prev : raw;
    const mergedAliases = Array.from(
      new Set([...(winner.aliases || []), ...(loser.aliases || [])]),
    );
    byKey.set(key, {
      ...winner,
      aliases: mergedAliases,
      launchCount: Math.max(winner.launchCount ?? 0, loser.launchCount ?? 0),
      lastLaunchedSec: Math.max(winner.lastLaunchedSec ?? 0, loser.lastLaunchedSec ?? 0),
    });
  }
  return Array.from(byKey.values());
}

/**
 * Build the complete adaptive launcher view model from real registry entries,
 * recorded activity intelligence, explicit user pins, and active windows.
 */
export function buildLauncherViewModel(params: {
  entries: AppRegistryEntry[];
  intelligence: LauncherIntelligenceSnapshot | null;
  pinnedIds: string[];
  runningWindows: RunningWindowLite[];
  nowMs?: number;
  maxFrequent?: number;
  maxRecent?: number;
}): LauncherViewModel {
  const nowMs = params.nowMs ?? Date.now();
  const maxFrequent = params.maxFrequent ?? 8;
  const maxRecent = params.maxRecent ?? 4;
  const intel = params.intelligence;
  const isPersonalized = Boolean(intel?.hasSufficientHistory);
  const pinnedIndexMap = new Map<string, number>();
  (params.pinnedIds || []).forEach((id, i) => {
    if (id && !pinnedIndexMap.has(id)) pinnedIndexMap.set(id, i);
  });

  const cleanEntries = deduplicateEntries(params.entries || []);
  const assignedSignals = assignSignalsToEntries(cleanEntries, intel?.apps || []);

  // Build set of companion appIds that co-occur with the currently active app in evidenced workflows
  const companionAppIds = new Set<string>();
  const currentAppId = intel?.currentAppId || null;
  if (currentAppId && intel?.workflows) {
    for (const wf of intel.workflows) {
      if (wf.status === "rejected") continue;
      if (wf.appIds.includes(currentAppId)) {
        for (const id of wf.appIds) {
          if (id !== currentAppId) companionAppIds.add(id);
        }
      }
    }
  }

  const activeMode = (intel?.activeMode || "idle").toLowerCase();
  const currentCat = (intel?.currentCategory || "unknown").toLowerCase();

  const ranked: RankedLauncherApp[] = cleanEntries.map((entry) => {
    const cleanName = sanitizeAppLabel(entry.displayName);
    const exeStem = extractExeStem(entry.targetPath);
    const sig = assignedSignals.get(entry.id) ?? null;
    const category = classifyLauncherCategory(cleanName, exeStem, sig?.category);
    const pinIndex = pinnedIndexMap.has(entry.id) ? (pinnedIndexMap.get(entry.id) as number) : -1;
    const pinned = pinIndex >= 0;
    const isAuxShortcut = isAuxiliaryShortcut(cleanName, entry.targetPath);
    const runningWindowCount = countRunningWindows(
      entry,
      cleanName,
      exeStem,
      sig,
      params.runningWindows || [],
    );
    const running = runningWindowCount > 0;

    const entryLaunchMs = (entry.lastLaunchedSec ?? 0) * 1000;
    const lastUsedMs = Math.max(sig?.lastActiveMs ?? 0, entryLaunchMs);
    const activeMs = sig?.activeMs ?? 0;
    const recentActiveMs7d = sig?.recentActiveMs7d ?? 0;
    const distinctDays = sig?.distinctDays ?? 0;
    const sessionBlocks = sig?.sessionBlocks ?? 0;
    const explicitLaunches = entry.launchCount ?? 0;
    const hasActivity = activeMs > 0 || explicitLaunches > 0;

    let score = 0;
    if (isPersonalized && hasActivity) {
      // 1) Recency decay (72h half-life)
      const ageHours = lastUsedMs > 0 ? Math.max(0, (nowMs - lastUsedMs) / 3600_000) : 9999;
      const recencyScore = lastUsedMs > 0 ? Math.exp((-ageHours * Math.LN2) / RECENCY_HALF_LIFE_HOURS) : 0;

      // 2) Accumulated active duration with marathon-session cap + log compression
      const cappedActiveMs = Math.min(
        activeMs,
        Math.max(recentActiveMs7d * 1.5, 4 * 3600_000),
      );
      const durationScore = Math.min(1, Math.log1p(cappedActiveMs / 60_000) / Math.log1p(480));

      // 3) Recurring usage consistency across distinct days
      const recurrenceScore = Math.min(1, distinctDays / 7);

      // 4) Meaningful usage frequency (debounced session blocks + explicit launcher invocations)
      const freqSignal = sessionBlocks + explicitLaunches * 1.5;
      const frequencyScore = Math.min(1, Math.log1p(freqSignal) / Math.log1p(35));

      // 5) Subtle live contextual relevance (running, active mode/category, or evidenced companion)
      let contextBoost = 0;
      if (running) contextBoost += 0.025;
      if (activeMode === "gaming" && category === "gaming") contextBoost += 0.08;
      else if (activeMode === "focus" && (category === "development" || category === "productivity")) {
        contextBoost += 0.08;
      } else if (currentCat && currentCat !== "unknown" && sig?.category === currentCat) {
        contextBoost += 0.04;
      }
      if (sig && companionAppIds.has(sig.appId)) contextBoost += 0.1;

      score =
        0.3 * recencyScore +
        0.28 * durationScore +
        0.22 * recurrenceScore +
        0.2 * frequencyScore +
        contextBoost;

      if (isAuxShortcut) score *= 0.35;
    } else if (!isPersonalized) {
      // Honest cold-start scoring: explicit launcher launches + clean source priority only
      const srcBase = (SOURCE_PRIORITY[entry.source] ?? 0) * 0.02;
      const launchBonus = explicitLaunches > 0 ? Math.min(0.4, Math.log1p(explicitLaunches) * 0.15) : 0;
      const runBonus = running ? 0.05 : 0;
      score = (isAuxShortcut ? 0 : srcBase) + launchBonus + runBonus;
    } else if (running && !isAuxShortcut) {
      score = 0.04;
    }

    return {
      entry,
      cleanName,
      exeStem,
      category,
      pinned,
      pinIndex,
      running,
      runningWindowCount,
      score: Math.round(score * 10000) / 10000,
      hasActivity,
      isAuxShortcut,
      activeMs,
      recentActiveMs7d,
      distinctDays,
      sessionBlocks,
      lastUsedMs,
      trackedAppId: sig?.appId ?? null,
    };
  });

  // Sort canonical "all" list: pinned first, then score desc, then clean alphabetical
  const sortedAll = [...ranked].sort((a, b) => {
    if (a.pinned !== b.pinned) return a.pinned ? -1 : 1;
    if (a.pinned && b.pinned) return a.pinIndex - b.pinIndex;
    if (Math.abs(b.score - a.score) > 0.0005) return b.score - a.score;
    return a.cleanName.localeCompare(b.cleanName);
  });

  // Frequent / Pinned section (up to maxFrequent): pinned first, then highest non-aux ranked apps
  const frequent: RankedLauncherApp[] = [];
  const frequentIds = new Set<string>();
  for (const app of sortedAll) {
    if (frequent.length >= maxFrequent) break;
    if (app.pinned) {
      frequent.push(app);
      frequentIds.add(app.entry.id);
    }
  }
  for (const app of sortedAll) {
    if (frequent.length >= maxFrequent) break;
    if (frequentIds.has(app.entry.id) || app.isAuxShortcut) continue;
    if (isPersonalized && !app.hasActivity && !app.running && frequent.length >= 4) {
      // Avoid stuffing unranked apps into Frequent when we already have real frequent apps
      break;
    }
    frequent.push(app);
    frequentIds.add(app.entry.id);
  }
  // On cold start or tiny history, backfill up to maxFrequent with clean non-aux installed apps
  if (frequent.length < Math.min(maxFrequent, sortedAll.length)) {
    for (const app of sortedAll) {
      if (frequent.length >= maxFrequent) break;
      if (frequentIds.has(app.entry.id) || app.isAuxShortcut) continue;
      frequent.push(app);
      frequentIds.add(app.entry.id);
    }
  }

  // Recent strip: recently active apps (within 48h) NOT already duplicated in Frequent!
  const recent: RankedLauncherApp[] = ranked
    .filter(
      (a) =>
        !frequentIds.has(a.entry.id) &&
        !a.isAuxShortcut &&
        a.lastUsedMs > 0 &&
        nowMs - a.lastUsedMs <= RECENT_STRIP_MAX_AGE_MS,
    )
    .sort((a, b) => b.lastUsedMs - a.lastUsedMs)
    .slice(0, maxRecent);

  // Resolve evidence-backed, non-dismissed workflows to actual installed apps
  const byTrackedId = new Map<string, RankedLauncherApp>();
  const byCleanNorm = new Map<string, RankedLauncherApp>();
  for (const app of sortedAll) {
    if (app.trackedAppId && !byTrackedId.has(app.trackedAppId)) {
      byTrackedId.set(app.trackedAppId, app);
    }
    const nk = normKey(app.cleanName);
    if (nk && !byCleanNorm.has(nk)) {
      byCleanNorm.set(nk, app);
    }
  }

  const workflows: ResolvedWorkflowShortcut[] = [];
  for (const wf of intel?.workflows || []) {
    if (wf.status === "rejected") continue;
    if (wf.status !== "confirmed" && wf.occurrences < 4) continue;
    if (!Array.isArray(wf.appIds) || !Array.isArray(wf.appNames) || wf.appIds.length < 2 || wf.appNames.length < 2) continue;

    const appA =
      byTrackedId.get(wf.appIds[0]) || byCleanNorm.get(normKey(wf.appNames[0]));
    const appB =
      byTrackedId.get(wf.appIds[1]) || byCleanNorm.get(normKey(wf.appNames[1]));
    if (!appA || !appB || appA.entry.id === appB.entry.id) continue;

    workflows.push({
      workflowId: wf.workflowId,
      name: wf.name,
      occurrences: wf.occurrences,
      confirmed: wf.status === "confirmed",
      apps: [appA, appB],
      shortLabel: `${appA.cleanName} + ${appB.cleanName}`,
    });
    if (workflows.length >= 3) break;
  }

  // Category counts across all installed apps
  const categoryCounts: Record<LauncherCategory, number> = {
    development: 0,
    communication: 0,
    browsing: 0,
    media: 0,
    productivity: 0,
    design: 0,
    gaming: 0,
    utilities: 0,
    other: 0,
  };
  for (const app of sortedAll) {
    categoryCounts[app.category] += 1;
  }

  return {
    isPersonalized,
    frequent,
    recent,
    all: sortedAll,
    workflows,
    categoryCounts,
    totalInstalled: sortedAll.length,
  };
}

function isSubsequence(needle: string, haystack: string): boolean {
  let j = 0;
  for (let i = 0; i < haystack.length && j < needle.length; i += 1) {
    if (haystack[i] === needle[j]) j += 1;
  }
  return j === needle.length;
}

/**
 * Ultra-fast (<1ms for 500+ apps) deterministic local search matching clean display name,
 * aliases, executable stem, and category label, with adaptive score tie-breaking.
 */
export function searchLauncherApps(
  allApps: RankedLauncherApp[],
  rawQuery: string,
  limit = 24,
): RankedLauncherApp[] {
  const q = rawQuery.trim().toLowerCase();
  if (!q) return allApps.slice(0, limit);

  const scored: Array<{ rank: number; app: RankedLauncherApp }> = [];
  for (const app of allApps) {
    const nameLow = app.cleanName.toLowerCase();
    const aliases = app.entry.aliases || [];
    const exeLow = app.exeStem;
    let matchScore = 0;

    if (nameLow === q || aliases.some((a) => a === q) || (exeLow && exeLow === q)) {
      matchScore = 1000;
    } else if (nameLow.startsWith(q) || aliases.some((a) => a.startsWith(q)) || (exeLow && exeLow.startsWith(q))) {
      matchScore = 760;
    } else if (
      nameLow.split(/[\s\-_]+/).some((w) => w.startsWith(q)) ||
      aliases.some((a) => a.split(/[\s\-_]+/).some((w) => w.startsWith(q)))
    ) {
      matchScore = 620;
    } else if (nameLow.includes(q) || aliases.some((a) => a.includes(q)) || (exeLow && exeLow.includes(q))) {
      matchScore = 480;
    } else if (q.length >= 2 && isSubsequence(q, nameLow)) {
      matchScore = 260;
    } else if (app.category.startsWith(q)) {
      matchScore = 200;
    }

    if (matchScore > 0) {
      // Combine match quality with subtle adaptive usage + pin preference (never overriding exact match)
      const usageTieBreaker =
        (app.pinned ? 80 : 0) +
        Math.round(app.score * 65) +
        (app.running ? 15 : 0) -
        (app.isAuxShortcut ? 90 : 0);
      scored.push({ rank: matchScore + usageTieBreaker, app });
    }
  }

  scored.sort((a, b) => b.rank - a.rank || a.app.cleanName.localeCompare(b.app.cleanName));
  return scored.slice(0, limit).map((s) => s.app);
}

/** Format compact human duration hint for accessibility/tooltip (never noisy metadata). */
export function formatCompactUsage(activeMs: number): string {
  const mins = Math.round(activeMs / 60_000);
  if (mins < 1) return "";
  if (mins < 60) return `${mins}m`;
  const hrs = Math.floor(mins / 60);
  const rem = mins % 60;
  return rem > 0 ? `${hrs}h ${rem}m` : `${hrs}h`;
}
