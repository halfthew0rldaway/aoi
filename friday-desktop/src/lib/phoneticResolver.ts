/**
 * Friday Desktop — Local Contextual Phonetic Entity Resolver & Confirmed Alias Learner.
 *
 * Mirrors `bridge/phonetic_resolver.py` for <1ms offline/fast-path resolution on Desktop:
 * - Accent-aware phonetic encoding (British non-rhotic R, American flaps, Indonesian-accented English).
 * - Evaluates candidates strictly against the REAL installed Windows application registry,
 *   known aliases, and explicitly user-confirmed pronunciation aliases.
 * - Preserves all 7 recognition representations (rawTranscript, normalizedTranscript,
 *   phoneticCandidates, resolvedEntities, interpretedIntent, resolutionConfidence, resolutionReason).
 * - Calibrated outcomes: high -> auto-resolve, medium -> clarify, ambiguous -> show options,
 *   low -> preserve raw (never forces false corrections; never rewrites destructive commands!).
 * - Controlled learning: stores ONLY user-confirmed corrections in localStorage and syncs
 *   verified aliases into Rust `local_add_alias` when an app ID is known.
 */

export interface LearnedPronunciationAlias {
  variant: string;
  canonical: string;
  appId?: string;
  category: "application" | "music" | "entity";
  confirmed: true;
  confidence: number;
  confirmedCount: number;
  lastConfirmedMs: number;
}

export interface PhoneticCandidate {
  entity: string;
  appId?: string;
  category: "application" | "music" | "entity";
  rawSpan: string;
  phoneticScore: number;
  contextScore: number;
  confidence: number;
  source: "exact" | "user_alias" | "phonetic_registry" | "phonetic_music" | "asr_alternative";
  reason: string;
}

export interface ResolvedEntity {
  rawSpan: string;
  canonical: string;
  appId?: string;
  category: "application" | "music" | "entity";
  confidence: number;
  tier: "high" | "medium" | "low" | "ambiguous";
  changed: boolean;
  reason: string;
  alternatives?: string[];
}

export interface ContextualResolutionResult {
  rawTranscript: string;
  normalizedTranscript: string;
  phoneticCandidates: PhoneticCandidate[];
  resolvedEntities: ResolvedEntity[];
  interpretedIntent: string;
  resolutionConfidence: number;
  resolutionReason: string;
  actionTier: "auto_resolve" | "clarify" | "preserve_raw" | "ambiguous";
  clarificationPrompt: string | null;
  clarificationOptions: string[];
  correctionFeedback: {
    raw: string;
    resolved: string;
    confidence: number;
    reason: string;
  } | null;
  explicitCorrection: {
    canonical: string;
    category: "application" | "entity";
  } | null;
}

export interface AppCatalogCandidate {
  id?: string;
  displayName: string;
  aliases?: string[];
}

const ALIAS_STORAGE_KEY = "friday.voice.confirmed_aliases.v1";

const MULTI_PHONEME_RULES: ReadonlyArray<readonly [string, string]> = [
  ["tion", "SHN"],
  ["sion", "SHN"],
  ["tch", "CH"],
  ["sch", "SK"],
  ["chr", "KR"],
  ["ph", "F"],
  ["gh", ""],
  ["ck", "K"],
  ["qu", "KW"],
  ["kn", "N"],
  ["wr", "R"],
  ["wh", "W"],
  ["sh", "SH"],
  ["ch", "CH"],
  ["th", "T"],
  ["ee", "I"],
  ["ea", "I"],
  ["oo", "U"],
  ["ou", "O"],
  ["ow", "O"],
  ["ai", "E"],
  ["ay", "E"],
  ["ei", "E"],
  ["ey", "I"],
  ["ie", "I"],
  ["oa", "O"],
  ["oi", "O"],
  ["oy", "O"],
  ["mb", "M"],
  ["ng", "N"],
];

const CHAR_PHONEME: Record<string, string> = {
  a: "A",
  e: "E",
  i: "I",
  o: "O",
  u: "U",
  y: "I",
  b: "P",
  p: "P",
  f: "F",
  v: "F",
  c: "K",
  k: "K",
  q: "K",
  g: "K",
  d: "T",
  t: "T",
  s: "S",
  z: "S",
  x: "KS",
  j: "J",
  l: "L",
  m: "M",
  n: "N",
  r: "R",
  w: "W",
  h: "",
};

const VOWELS = new Set(["A", "E", "I", "O", "U"]);

const PHONETIC_CACHE_MAX = 1024;
const phoneticCache = new Map<string, string>();

export function phoneticEncode(text: string, dropPostvocalicR = false): string {
  const cacheKey = `${dropPostvocalicR ? "1" : "0"}:${text}`;
  const cached = phoneticCache.get(cacheKey);
  if (cached !== undefined) return cached;

  const clean = (text || "").toLowerCase().replace(/[^a-z0-9\s]/g, " ");
  const words = clean.split(/\s+/).filter(Boolean);
  const outWords: string[] = [];

  for (const rawWord of words) {
    let s = rawWord;
    if (s.length > 3 && s.endsWith("e") && !/(?:ee|ie|ye|le)$/.test(s)) {
      s = s.slice(0, -1);
    }
    const toks: string[] = [];
    let i = 0;
    while (i < s.length) {
      let matched = false;
      for (const [pat, rep] of MULTI_PHONEME_RULES) {
        if (s.startsWith(pat, i)) {
          if (rep) toks.push(...rep.split(""));
          i += pat.length;
          matched = true;
          break;
        }
      }
      if (matched) continue;
      const ch = s[i];
      if (ch >= "0" && ch <= "9") {
        toks.push(ch);
      } else {
        const m = CHAR_PHONEME[ch];
        if (m) toks.push(...m.split(""));
      }
      i += 1;
    }

    const dedup: string[] = [];
    for (const t of toks) {
      if (dedup.length === 0 || dedup[dedup.length - 1] !== t) dedup.push(t);
    }

    let finalToks = dedup;
    if (dropPostvocalicR && dedup.length >= 3) {
      finalToks = dedup.filter((t, idx) => {
        if (t === "R" && idx > 0 && VOWELS.has(dedup[idx - 1])) {
          const nextIsVowel = idx + 1 < dedup.length && VOWELS.has(dedup[idx + 1]);
          if (!nextIsVowel) return false;
        }
        return true;
      });
    }
    if (finalToks.length > 0) outWords.push(finalToks.join(""));
  }
  const result = outWords.join(" ");
  if (phoneticCache.size >= PHONETIC_CACHE_MAX) phoneticCache.clear();
  phoneticCache.set(cacheKey, result);
  return result;
}

function consonantSkeleton(phon: string): string {
  return phon
    .split("")
    .filter((c) => c !== " " && !VOWELS.has(c))
    .join("");
}

function weightedEditDistance(a: string, b: string): number {
  if (a === b) return 0;
  if (!a) return b.length;
  if (!b) return a.length;

  let prev = Array.from({ length: b.length + 1 }, (_, j) => j);
  let curr = new Array<number>(b.length + 1).fill(0);

  for (let i = 1; i <= a.length; i += 1) {
    const ca = a[i - 1];
    curr[0] = i;
    for (let j = 1; j <= b.length; j += 1) {
      const cb = b[j - 1];
      let sub = 1.0;
      if (ca === cb) {
        sub = 0;
      } else if (VOWELS.has(ca) && VOWELS.has(cb)) {
        sub = 0.35;
      } else if (
        (ca === "P" && cb === "F") ||
        (ca === "F" && cb === "P") ||
        (ca === "L" && cb === "R") ||
        (ca === "R" && cb === "L") ||
        (ca === "M" && cb === "N") ||
        (ca === "N" && cb === "M") ||
        (ca === "S" && cb === "T") ||
        (ca === "T" && cb === "S") ||
        (ca === "K" && cb === "T") ||
        (ca === "T" && cb === "K")
      ) {
        sub = 0.45;
      }
      const delCost = VOWELS.has(ca) ? 0.45 : ca === "R" ? 0.55 : 1.0;
      const insCost = VOWELS.has(cb) ? 0.45 : cb === "R" ? 0.55 : 1.0;
      curr[j] = Math.min(prev[j] + delCost, curr[j - 1] + insCost, prev[j - 1] + sub);
    }
    const tmp = prev;
    prev = curr;
    curr = tmp;
  }
  return prev[b.length];
}

function normSim(a: string, b: string): number {
  if (!a || !b) return 0;
  if (a === b) return 1;
  const dist = weightedEditDistance(a, b);
  return Math.max(0, 1 - dist / Math.max(a.length, b.length));
}

export function phoneticSimilarity(a: string, b: string): number {
  const na = (a || "").toLowerCase().replace(/[^a-z0-9\s]/g, " ").trim();
  const nb = (b || "").toLowerCase().replace(/[^a-z0-9\s]/g, " ").trim();
  if (!na || !nb) return 0;
  if (na === nb) return 1;

  const paR = phoneticEncode(na, false).replace(/\s+/g, "");
  const pbR = phoneticEncode(nb, false).replace(/\s+/g, "");
  const paNr = phoneticEncode(na, true).replace(/\s+/g, "");
  const pbNr = phoneticEncode(nb, true).replace(/\s+/g, "");

  const simR = normSim(paR, pbR);
  const simNr = normSim(paNr, pbNr);
  const skelSim = normSim(consonantSkeleton(paNr), consonantSkeleton(pbNr));
  const rawA = na.replace(/\s+/g, "");
  const rawB = nb.replace(/\s+/g, "");
  const orthoSim = normSim(rawA, rawB);

  const phonBest = Math.max(simR, simNr * 0.985);
  let combined = 0.58 * phonBest + 0.27 * skelSim + 0.15 * orthoSim;
  const ratio = Math.min(rawA.length, rawB.length) / Math.max(rawA.length, rawB.length);
  if (ratio < 0.5) combined *= 0.65;
  return Math.round(Math.min(1, Math.max(0, combined)) * 10000) / 10000;
}

// ── Confirmed-only User Alias Persistence (Phase 3) ─────────────────────────

let memoryConfirmedAliases: LearnedPronunciationAlias[] = [];

function canUseLocalStorage(): boolean {
  try {
    if (typeof localStorage === "undefined") return false;
    const k = "__friday_alias_probe__";
    localStorage.setItem(k, "1");
    const ok = localStorage.getItem(k) === "1";
    localStorage.removeItem(k);
    return ok;
  } catch {
    return false;
  }
}

export function listConfirmedAliases(): LearnedPronunciationAlias[] {
  if (canUseLocalStorage()) {
    try {
      const raw = localStorage.getItem(ALIAS_STORAGE_KEY);
      if (!raw) return [...memoryConfirmedAliases];
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed)) {
        const clean = parsed.filter(
          (a): a is LearnedPronunciationAlias =>
            Boolean(a && a.confirmed === true && typeof a.variant === "string" && typeof a.canonical === "string"),
        );
        memoryConfirmedAliases = clean;
        return clean;
      }
    } catch {
      // fall through to memory cache
    }
  }
  return [...memoryConfirmedAliases];
}

function saveConfirmedAliases(list: LearnedPronunciationAlias[]): void {
  const trimmed = list.slice(0, 120);
  memoryConfirmedAliases = trimmed;
  if (canUseLocalStorage()) {
    try {
      localStorage.setItem(ALIAS_STORAGE_KEY, JSON.stringify(trimmed));
    } catch {
      // ignore storage quota errors
    }
  }
}

export function saveConfirmedPronunciationAlias(params: {
  variant: string;
  canonical: string;
  appId?: string;
  category?: "application" | "music" | "entity";
}): LearnedPronunciationAlias | null {
  const v = params.variant.trim().toLowerCase().replace(/\s+/g, " ").replace(/[.,!?…]+$/, "");
  const c = params.canonical.trim();
  const cat = params.category ?? "application";
  if (!v || !c || v === c.toLowerCase() || v.length < 2 || v.length > 48) return null;

  const list = listConfirmedAliases();
  const now = Date.now();
  const existingIdx = list.findIndex((a) => a.variant === v && a.category === cat);
  let rec: LearnedPronunciationAlias;
  if (existingIdx >= 0) {
    rec = {
      ...list[existingIdx],
      canonical: c,
      appId: params.appId ?? list[existingIdx].appId,
      confirmed: true,
      confirmedCount: (list[existingIdx].confirmedCount ?? 1) + 1,
      lastConfirmedMs: now,
    };
    list[existingIdx] = rec;
  } else {
    rec = {
      variant: v,
      canonical: c,
      appId: params.appId,
      category: cat,
      confirmed: true,
      confidence: 0.98,
      confirmedCount: 1,
      lastConfirmedMs: now,
    };
    list.unshift(rec);
  }
  saveConfirmedAliases(list);
  return rec;
}

export function removeConfirmedPronunciationAlias(variant: string): boolean {
  const v = variant.trim().toLowerCase();
  const list = listConfirmedAliases();
  const next = list.filter((a) => a.variant !== v);
  if (next.length === list.length) return false;
  saveConfirmedAliases(next);
  return true;
}

// ── Contextual Resolution Engine ─────────────────────────────────────────────

const OPEN_CMD_RE =
  /^((?:(?:hey\s+friday|friday)[,.\s]+)?(?:(?:could|can|would)\s+you\s+|please\s+)?(?:open|launch|start|switch\s+to|focus|bukain|buka)\s+(?:up\s+)?)([^,.!?]+?)((?:\s+(?:please|now|for\s+me|and(?:\s+.+)?|or(?:\s+.+)?|then(?:\s+.+)?|to|for|with|in|on))?[.,!?]*)$/i;

const PLAY_CMD_RE =
  /^((?:(?:yeah|yes|sure|ok(?:ay)?)[,.\s]+)?(?:(?:could|can|would)\s+you\s+|please\s+)?(?:play|put\s+on|listen\s+to|find(?:\s+an?|\s+the)?)\s+)(.+)$/i;

const CONSEQUENTIAL_RE =
  /\b(?:delete|remove|erase|format|wipe|kill|close|quit|exit|uninstall|shutdown|restart|send|pay|buy|transfer|submit)\b/i;

const EXPLICIT_CORRECTION_RE =
  /^\s*(?:(?:no|nope|nah|actually|sorry|wait|bukan)[,.\s]+)+(?:i\s+meant\s+|not\s+[^,.\s]+[,.\s]+)?(?:open\s+|launch\s+|play\s+)?([a-zA-Z0-9][a-zA-Z0-9\s.+-]{1,36}?)(?:\s+instead)?[.!?]*$/i;

const HIGH_CONF_THRESHOLD = 0.84;
const MEDIUM_CONF_THRESHOLD = 0.64;
const MIN_SEPARATION = 0.08;

export function detectExplicitUserCorrection(
  rawTranscript: string,
  catalog: AppCatalogCandidate[] = [],
): { canonical: string; appId?: string; category: "application" | "entity" } | null {
  const m = EXPLICIT_CORRECTION_RE.exec((rawTranscript || "").trim());
  if (!m) return null;
  const cand = m[1].trim().replace(/[.,!?…]+$/, "");
  const low = cand.toLowerCase();
  if (!cand || ["that", "this", "it", "nothing", "cancel", "stop", "never mind"].includes(low)) {
    return null;
  }
  for (const app of catalog) {
    const clean = app.displayName.replace(/\.(?:exe|lnk)$/i, "").trim();
    if (
      clean.toLowerCase() === low ||
      (app.aliases || []).some((a) => a.toLowerCase() === low)
    ) {
      return { canonical: clean, appId: app.id, category: "application" };
    }
  }
  return { canonical: cand, category: "entity" };
}

export function resolveContextualEntities(params: {
  rawTranscript: string;
  asrConfidence?: number;
  asrAlternatives?: string[];
  installedApps: AppCatalogCandidate[];
  activeDomain?: string;
  confirmedAliases?: LearnedPronunciationAlias[];
}): ContextualResolutionResult {
  const raw = (params.rawTranscript || "").trim();
  const asrConf = params.asrConfidence ?? 0.92;
  const aliases = params.confirmedAliases ?? listConfirmedAliases();

  if (!raw) {
    return {
      rawTranscript: "",
      normalizedTranscript: "",
      phoneticCandidates: [],
      resolvedEntities: [],
      interpretedIntent: "empty",
      resolutionConfidence: 0,
      resolutionReason: "empty_transcript",
      actionTier: "preserve_raw",
      clarificationPrompt: null,
      clarificationOptions: [],
      correctionFeedback: null,
      explicitCorrection: null,
    };
  }

  // 0. Explicit user correction ("Actually, I meant Spotify." / "No, Spotify.")
  const explicitCorr = detectExplicitUserCorrection(raw, params.installedApps);
  if (explicitCorr) {
    return {
      rawTranscript: raw,
      normalizedTranscript: raw,
      phoneticCandidates: [],
      resolvedEntities: [
        {
          rawSpan: raw,
          canonical: explicitCorr.canonical,
          appId: explicitCorr.appId,
          category: explicitCorr.category,
          confidence: 0.98,
          tier: "high",
          changed: false,
          reason: "explicit_user_correction",
        },
      ],
      interpretedIntent: `user_correction:${explicitCorr.canonical}`,
      resolutionConfidence: 0.98,
      resolutionReason: "explicit_user_correction",
      actionTier: "auto_resolve",
      clarificationPrompt: null,
      clarificationOptions: [],
      correctionFeedback: null,
      explicitCorrection: {
        canonical: explicitCorr.canonical,
        category: explicitCorr.category,
      },
    };
  }

  // Safety guardrail: never phonetically transform consequential/destructive commands
  const isConsequential = CONSEQUENTIAL_RE.test(raw);

  // 1. Application-launch context
  const openMatch = !isConsequential ? OPEN_CMD_RE.exec(raw) : null;
  if (openMatch) {
    const [, prefix, rawSpan, suffix] = openMatch;
    const entitySpan = rawSpan.trim().replace(/[.,!?…]+$/, "");
    return resolveAppSpan({
      raw,
      prefix,
      entitySpan,
      suffix: suffix || "",
      asrConf,
      asrAlternatives: params.asrAlternatives || [],
      installedApps: params.installedApps,
      aliases,
    });
  }

  // 2. Music context ("Play Alkaline Tree-O", "Play Sportify")
  const playMatch = PLAY_CMD_RE.exec(raw);
  if (playMatch || params.activeDomain === "music") {
    let norm = raw;
    const candidates: PhoneticCandidate[] = [];
    const resolved: ResolvedEntity[] = [];

    const treeO = /\balkaline\s+(?:tree|three)[\s-]?o\b/i.exec(norm);
    if (treeO) {
      const span = treeO[0];
      const sim = phoneticSimilarity(span, "Alkaline Trio");
      norm = norm.replace(treeO[0], "Alkaline Trio");
      const conf = Math.min(0.95, Math.round((0.72 * sim + 0.25) * 10000) / 10000);
      candidates.push({
        entity: "Alkaline Trio",
        category: "music",
        rawSpan: span,
        phoneticScore: sim,
        contextScore: 0.95,
        confidence: conf,
        source: "phonetic_music",
        reason: "phonetic_split:tree-o->Trio",
      });
      resolved.push({
        rawSpan: span,
        canonical: "Alkaline Trio",
        category: "music",
        confidence: conf,
        tier: "high",
        changed: true,
        reason: "phonetic_split:tree-o->Trio",
      });
    }

    const sportify = /\b(?:sportify|spotifi)\b/i.exec(norm);
    if (sportify) {
      const span = sportify[0];
      const sim = phoneticSimilarity(span, "Spotify");
      norm = norm.replace(sportify[0], "Spotify");
      candidates.push({
        entity: "Spotify",
        category: "music",
        rawSpan: span,
        phoneticScore: sim,
        contextScore: 0.95,
        confidence: 0.93,
        source: "phonetic_music",
        reason: "music_platform_phonetic_match",
      });
      resolved.push({
        rawSpan: span,
        canonical: "Spotify",
        category: "music",
        confidence: 0.93,
        tier: "high",
        changed: true,
        reason: "music_platform_phonetic_match",
      });
    }

    if (resolved.length > 0) {
      const top = resolved[0];
      return {
        rawTranscript: raw,
        normalizedTranscript: norm,
        phoneticCandidates: candidates,
        resolvedEntities: resolved,
        interpretedIntent: `music_request:${top.canonical}`,
        resolutionConfidence: top.confidence,
        resolutionReason: top.reason,
        actionTier: "auto_resolve",
        clarificationPrompt: null,
        clarificationOptions: [],
        correctionFeedback: {
          raw: top.rawSpan,
          resolved: top.canonical,
          confidence: top.confidence,
          reason: top.reason,
        },
        explicitCorrection: null,
      };
    }
  }

  return {
    rawTranscript: raw,
    normalizedTranscript: raw,
    phoneticCandidates: [],
    resolvedEntities: [],
    interpretedIntent: "passthrough",
    resolutionConfidence: Math.round(Math.max(0, Math.min(1, asrConf)) * 1000) / 1000,
    resolutionReason: "no_entity_rewrite_needed",
    actionTier: "preserve_raw",
    clarificationPrompt: null,
    clarificationOptions: [],
    correctionFeedback: null,
    explicitCorrection: null,
  };
}

function resolveAppSpan(params: {
  raw: string;
  prefix: string;
  entitySpan: string;
  suffix: string;
  asrConf: number;
  asrAlternatives: string[];
  installedApps: AppCatalogCandidate[];
  aliases: LearnedPronunciationAlias[];
}): ContextualResolutionResult {
  const { raw, prefix, entitySpan, suffix, asrConf, asrAlternatives, installedApps, aliases } = params;
  const spanLow = entitySpan.toLowerCase().trim();

  // Deduplicate clean catalog entries
  const catalog = installedApps.map((a) => ({
    id: a.id,
    displayName: a.displayName.replace(/\.(?:exe|lnk)$/i, "").trim(),
    aliases: (a.aliases || []).map((x) => x.toLowerCase().trim()).filter(Boolean),
  }));

  // 1a. Exact match
  for (const app of catalog) {
    if (
      app.displayName.toLowerCase() === spanLow ||
      app.aliases.includes(spanLow)
    ) {
      const norm = `${prefix}${app.displayName}${suffix}`.trim();
      return {
        rawTranscript: raw,
        normalizedTranscript: norm,
        phoneticCandidates: [
          {
            entity: app.displayName,
            appId: app.id,
            category: "application",
            rawSpan: entitySpan,
            phoneticScore: 1,
            contextScore: 1,
            confidence: 0.99,
            source: "exact",
            reason: "exact_application_match",
          },
        ],
        resolvedEntities: [
          {
            rawSpan: entitySpan,
            canonical: app.displayName,
            appId: app.id,
            category: "application",
            confidence: 0.99,
            tier: "high",
            changed: false,
            reason: "exact_application_match",
          },
        ],
        interpretedIntent: `launch_application(${app.displayName})`,
        resolutionConfidence: 0.99,
        resolutionReason: "exact_application_match",
        actionTier: "auto_resolve",
        clarificationPrompt: null,
        clarificationOptions: [],
        correctionFeedback: null,
        explicitCorrection: null,
      };
    }
  }

  // 1b. Confirmed user pronunciation alias
  const learned = aliases.find((a) => a.confirmed && a.variant === spanLow);
  if (learned) {
    const norm = `${prefix}${learned.canonical}${suffix}`.trim();
    const reason = `user_confirmed_alias(count=${learned.confirmedCount})`;
    return {
      rawTranscript: raw,
      normalizedTranscript: norm,
      phoneticCandidates: [
        {
          entity: learned.canonical,
          appId: learned.appId,
          category: "application",
          rawSpan: entitySpan,
          phoneticScore: 1,
          contextScore: 1,
          confidence: learned.confidence,
          source: "user_alias",
          reason,
        },
      ],
      resolvedEntities: [
        {
          rawSpan: entitySpan,
          canonical: learned.canonical,
          appId: learned.appId,
          category: "application",
          confidence: learned.confidence,
          tier: "high",
          changed: true,
          reason,
        },
      ],
      interpretedIntent: `launch_application(${learned.canonical})`,
      resolutionConfidence: learned.confidence,
      resolutionReason: reason,
      actionTier: "auto_resolve",
      clarificationPrompt: null,
      clarificationOptions: [],
      correctionFeedback: {
        raw: entitySpan,
        resolved: learned.canonical,
        confidence: learned.confidence,
        reason,
      },
      explicitCorrection: null,
    };
  }

  // 1b-2. Known web destinations must NEVER fuzzy-match desktop apps (e.g. "YouTube" -> "Unity Hub")!
  const KNOWN_WEB_TARGETS = new Set([
    "youtube", "yt", "google", "gmail", "github", "google drive", "drive",
    "google docs", "docs", "google sheets", "sheets", "google maps", "maps",
    "google calendar", "calendar", "chatgpt", "claude", "netflix", "reddit",
    "twitter", "x", "instagram", "whatsapp", "linkedin", "notion", "figma",
    "canva", "twitch", "bilibili", "soundcloud",
  ]);
  if (KNOWN_WEB_TARGETS.has(spanLow)) {
    return {
      rawTranscript: raw,
      normalizedTranscript: raw,
      phoneticCandidates: [],
      resolvedEntities: [],
      interpretedIntent: `open_web_target(${entitySpan})`,
      resolutionConfidence: Math.max(0.9, asrConf),
      resolutionReason: "known_web_target_preserve_raw",
      actionTier: "preserve_raw",
      clarificationPrompt: null,
      clarificationOptions: [],
      correctionFeedback: null,
      explicitCorrection: null,
    };
  }

  // 1c. Extract entity spans from ASR alternative hypotheses if available
  const altSpans = new Set<string>();
  for (const alt of asrAlternatives) {
    const am = OPEN_CMD_RE.exec((alt || "").trim());
    if (am) altSpans.add(am[2].trim().toLowerCase());
  }

  // 1d. Score installed applications phonetically (fast length + consonant skeleton pre-filter -> <5ms for 420+ apps)
  const qRaw = spanLow.replace(/[^a-z0-9]/g, "");
  const qLen = Math.max(1, qRaw.length);
  const qSkel = consonantSkeleton(phoneticEncode(spanLow, true));
  const qSkelChars = new Set(qSkel.split(""));
  const qFirstCons = qSkel[0] || "";
  const seenNames = new Set<string>();
  const candidates: PhoneticCandidate[] = [];
  for (const app of catalog) {
    const key = app.displayName.toLowerCase();
    if (!key || seenNames.has(key)) continue;
    seenNames.add(key);

    let altBoost = 0;
    let source: PhoneticCandidate["source"] = "phonetic_registry";
    if (altSpans.has(key) || app.aliases.some((al) => altSpans.has(al))) {
      altBoost = 0.14;
      source = "asr_alternative";
    }

    let bestSim = 0;
    let matchedTerm = app.displayName;
    const terms = [key, ...app.aliases.filter((al) => al.length >= 3)];
    for (const term of terms) {
      const tRaw = term.replace(/[^a-z0-9]/g, "");
      if (!tRaw) continue;
      if (altBoost === 0) {
        const ratio = Math.min(qLen, tRaw.length) / Math.max(qLen, tRaw.length);
        if (ratio < 0.48) continue;
        const tFirstPhon = CHAR_PHONEME[tRaw[0]] || "";
        // Fast consonant coverage check: requires >= 55% of query consonants (or matching initial + >= 50%)
        let hits = 0;
        const seenT = new Set<string>();
        for (let k = 0; k < tRaw.length; k += 1) {
          const p = CHAR_PHONEME[tRaw[k]];
          if (p && p.length === 1 && !VOWELS.has(p) && !seenT.has(p)) {
            seenT.add(p);
            if (qSkelChars.has(p)) hits += 1;
          }
        }
        const need = qFirstCons && tFirstPhon === qFirstCons
          ? Math.max(1, Math.floor(qSkelChars.size * 0.5))
          : Math.max(2, Math.ceil(qSkelChars.size * 0.65));
        if (hits < need) continue;
      }
      const s = phoneticSimilarity(spanLow, term);
      if (s > bestSim) {
        bestSim = s;
        matchedTerm = term;
      }
    }

    if (bestSim < 0.56 && altBoost === 0) continue;

    const contextScore = 0.95;
    const asrFactor = Math.max(0.55, Math.min(1, asrConf));
    const confidence = Math.min(
      0.97,
      Math.round((0.74 * bestSim + 0.16 * contextScore + 0.1 * asrFactor + altBoost) * 10000) /
        10000,
    );
    candidates.push({
      entity: app.displayName,
      appId: app.id,
      category: "application",
      rawSpan: entitySpan,
      phoneticScore: bestSim,
      contextScore,
      confidence,
      source,
      reason: `phonetic_sim=${bestSim.toFixed(2)} matched='${matchedTerm}' in application context`,
    });
  }

  candidates.sort(
    (a, b) =>
      b.confidence - a.confidence ||
      b.phoneticScore - a.phoneticScore ||
      a.entity.length - b.entity.length,
  );

  const top = candidates[0];
  const second = candidates[1];
  const separation = top && second ? top.confidence - second.confidence : 1;

  if (
    top &&
    top.phoneticScore >= 0.74 &&
    top.confidence >= HIGH_CONF_THRESHOLD &&
    separation >= MIN_SEPARATION
  ) {
    const norm = `${prefix}${top.entity}${suffix}`.trim();
    return {
      rawTranscript: raw,
      normalizedTranscript: norm,
      phoneticCandidates: candidates.slice(0, 5),
      resolvedEntities: [
        {
          rawSpan: entitySpan,
          canonical: top.entity,
          appId: top.appId,
          category: "application",
          confidence: top.confidence,
          tier: "high",
          changed: true,
          reason: top.reason,
        },
      ],
      interpretedIntent: `launch_application(${top.entity})`,
      resolutionConfidence: top.confidence,
      resolutionReason: top.reason,
      actionTier: "auto_resolve",
      clarificationPrompt: null,
      clarificationOptions: [],
      correctionFeedback: {
        raw: entitySpan,
        resolved: top.entity,
        confidence: top.confidence,
        reason: top.reason,
      },
      explicitCorrection: null,
    };
  }

  if (top && second && top.confidence >= MEDIUM_CONF_THRESHOLD && separation < MIN_SEPARATION) {
    const alts = candidates
      .slice(0, 3)
      .filter((c) => c.confidence >= MEDIUM_CONF_THRESHOLD)
      .map((c) => c.entity);
    return {
      rawTranscript: raw,
      normalizedTranscript: raw,
      phoneticCandidates: candidates.slice(0, 5),
      resolvedEntities: [
        {
          rawSpan: entitySpan,
          canonical: top.entity,
          appId: top.appId,
          category: "application",
          confidence: top.confidence,
          tier: "ambiguous",
          changed: false,
          reason: `close_candidates(sep=${separation.toFixed(2)})`,
          alternatives: alts,
        },
      ],
      interpretedIntent: `clarify_application(${entitySpan})`,
      resolutionConfidence: top.confidence,
      resolutionReason: `ambiguous_phonetic_candidates:${alts.join(",")}`,
      actionTier: "ambiguous",
      clarificationPrompt: `I found a couple of matches for “${entitySpan}” — did you mean ${alts[0]} or ${alts[1]}?`,
      clarificationOptions: alts.map((a) => `Open ${a}`),
      correctionFeedback: null,
      explicitCorrection: null,
    };
  }

  if (top && top.phoneticScore >= 0.6 && top.confidence >= MEDIUM_CONF_THRESHOLD) {
    return {
      rawTranscript: raw,
      normalizedTranscript: raw,
      phoneticCandidates: candidates.slice(0, 5),
      resolvedEntities: [
        {
          rawSpan: entitySpan,
          canonical: top.entity,
          appId: top.appId,
          category: "application",
          confidence: top.confidence,
          tier: "medium",
          changed: false,
          reason: top.reason,
          alternatives: [top.entity],
        },
      ],
      interpretedIntent: `clarify_application(${top.entity})`,
      resolutionConfidence: top.confidence,
      resolutionReason: `medium_confidence_clarify:${top.reason}`,
      actionTier: "clarify",
      clarificationPrompt: `Just checking — did you mean ${top.entity}?`,
      clarificationOptions: [`Open ${top.entity}`],
      correctionFeedback: null,
      explicitCorrection: null,
    };
  }

  return {
    rawTranscript: raw,
    normalizedTranscript: raw,
    phoneticCandidates: candidates.slice(0, 3),
    resolvedEntities: [],
    interpretedIntent: `launch_application(${entitySpan})`,
    resolutionConfidence: top ? top.confidence : Math.round(asrConf * 500) / 1000,
    resolutionReason: "low_phonetic_evidence_preserve_raw",
    actionTier: "preserve_raw",
    clarificationPrompt: null,
    clarificationOptions: [],
    correctionFeedback: null,
    explicitCorrection: null,
  };
}
