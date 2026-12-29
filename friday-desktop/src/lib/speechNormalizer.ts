/**
 * Phase E — Speech Text Normalization & Streaming Sentence/Phrase Chunker
 *
 * Prepares LLM prose for natural Indonesian, English, and mixed-language TTS:
 * - Strips markdown formatting, code fences, table pipes, and bullet markers
 * - Converts markdown links `[Label](https://...)` -> `Label`
 * - Replaces bare URLs with a brief domain mention instead of spelling out `https://...`
 * - Preserves English technical terms (API, CPU, GPU, VRAM, VPS, AOI, PocketDock)
 * - Prevents splitting inside decimals (`3.14`), versions (`v1.2.0`), abbreviations (`Dr.`, `No.`), or URLs
 * - Emits short, natural first sentences quickly to minimize time-to-first-audio (TTFA)
 *   while avoiding awkward tiny fragments.
 */

export interface SentenceChunkOptions {
  /** Minimum chars for the very first chunk so Friday starts speaking quickly. */
  firstChunkMinChars?: number;
  /** Minimum chars for subsequent chunks to avoid robotic micro-fragments. */
  subsequentChunkMinChars?: number;
  /** Soft max chars before splitting at a clause boundary (comma/semicolon/colon). */
  maxClauseChars?: number;
  /** Hard max chars before splitting at whitespace. */
  hardMaxChars?: number;
}

const DEFAULT_CHUNK_OPTS: Required<SentenceChunkOptions> = {
  firstChunkMinChars: 8,
  subsequentChunkMinChars: 22,
  maxClauseChars: 140,
  hardMaxChars: 220,
};

const ABBREVIATIONS = new Set([
  "dr",
  "mr",
  "mrs",
  "ms",
  "prof",
  "st",
  "no",
  "vs",
  "etc",
  "e.g",
  "i.e",
  "dll",
  "dsb",
  "dst",
  "dkk",
  "hlm",
  "tgl",
  "jl",
  "pt",
  "cv",
  "tbk",
  "v",
]);

/**
 * Normalize raw markdown / assistant text into clean speakable prose
 * while preserving Indonesian, English, and mixed technical vocabulary.
 */
export function normalizeForSpeech(raw: string): string {
  if (!raw) return "";
  let txt = raw;

  // Strip leaked internal status prefixes so spoken TTS sounds like natural speech
  txt = txt.replace(
    /^\s*(?:status\s*:\s*(?:verified|completed|running|executing|ok|failed)\s*[.:\-—–]*\s*|step\s+\d+\s+of\s+\d+\s*[:.\-—–]\s*|plan\s+v\d+\s*[:.\-—–]\s*|task\s+execution\s+completed\s+successfully\.?\s*)/i,
    "",
  );
  // Replace fenced code blocks with a concise spoken notice
  txt = txt.replace(/```[\s\S]*?```/g, " code snippet shown on screen. ");
  // Unwrap inline code backticks without translating technical identifiers
  txt = txt.replace(/`([^`]+)`/g, "$1");
  // Convert markdown links [Label](url) -> Label
  txt = txt.replace(/\[([^\]]+)\]\((?:https?:\/\/|file:\/\/)[^)]+\)/gi, "$1");
  // Simplify bare URLs to readable hostnames (avoid spelling out query params)
  txt = txt.replace(/https?:\/\/(?:www\.)?([a-z0-9.-]+)(?:\/\S*)?/gi, "$1");
  // Remove markdown headings and list bullets at line starts
  txt = txt.replace(/^\s{0,3}#{1,6}\s+/gm, "");
  txt = txt.replace(/^\s*[-*•+]\s+/gm, "");
  txt = txt.replace(/^\s*\d+[.)]\s+/gm, "");
  // Normalize dashes and markdown table pipes into natural pauses
  txt = txt.replace(/\s*[—–]\s*/g, ", ");
  txt = txt.replace(/\|/g, ", ");
  // Strip remaining markdown emphasis/quote symbols
  txt = txt.replace(/[*_~>#]+/g, " ");
  // Naturalize Windows app filenames, shortcuts, and common spoken tech terms
  txt = txt
    .replace(/\bspotify\.exe\b/gi, "Spotify")
    .replace(/\bchrome\.exe\b/gi, "Chrome")
    .replace(/\bmsedge\.exe\b/gi, "Microsoft Edge")
    .replace(/\bfirefox\.exe\b/gi, "Firefox")
    .replace(/\bwinword\.exe\b/gi, "Microsoft Word")
    .replace(/\bcode\.exe\b/gi, "VS Code")
    .replace(/\bexplorer\.exe\b/gi, "File Explorer")
    .replace(/\bpowershell\.exe\b/gi, "PowerShell")
    .replace(/\bdiscord\.exe\b/gi, "Discord")
    .replace(/\b([a-z0-9_-]+)\.exe\b/gi, "$1")
    .replace(/\bCtrl\s*\+\s*([A-Za-z0-9]+)\b/gi, "Control $1")
    .replace(/\bAlt\s*\+\s*([A-Za-z0-9]+)\b/gi, "Alt $1")
    .replace(/\bShift\s*\+\s*([A-Za-z0-9]+)\b/gi, "Shift $1")
    .replace(/\bwifi\b/gi, "Wi-Fi")
    .replace(/\bvscode\b/gi, "VS Code")
    .replace(/\bkubectl\b/gi, "kube control");
  // Expand common spoken symbols cleanly
  txt = txt.replace(/\bWIB\b/g, "W.I.B.");
  txt = txt.replace(/\bWITA\b/g, "W.I.T.A.");
  txt = txt.replace(/\bWIT\b/g, "W.I.T.");
  // Collapse newlines into sentence pauses only when preceding char isn't already terminal punctuation
  txt = txt.replace(/([.!?…])\s*\n+/g, "$1 ");
  txt = txt.replace(/\n+/g, ". ");
  // Clean repeated punctuation and excess whitespace
  txt = txt.replace(/\.{4,}/g, "...");
  txt = txt.replace(/\s+([.,!?;:])/g, "$1");
  txt = txt.replace(/\s+/g, " ").trim();

  // If the entire string is only punctuation/symbols, return empty
  if (!/[a-zA-Z0-9\u00C0-\u024F]/.test(txt)) return "";
  return txt.slice(0, 2400);
}

/**
 * Returns true if the period at `dotIndex` in `text` is a real sentence boundary
 * rather than a decimal (`3.14`), version (`v1.2`), domain (`api.openai.com`),
 * or abbreviation (`Dr.`, `No.`, `dll.`).
 */
function isRealPeriodBoundary(text: string, dotIndex: number): boolean {
  const prev = dotIndex > 0 ? text[dotIndex - 1] : "";
  const next = dotIndex + 1 < text.length ? text[dotIndex + 1] : "";

  // Ellipsis `...` — wait until the last dot of the run
  if (next === ".") return false;

  // Decimal or version number like `3.14`, `1.0`, `18.30`
  if (/\d/.test(prev) && /\d/.test(next)) return false;

  // Domain / filename / identifier like `localhost.local`, `voiceController.ts`, `v1.2`
  if (/[a-zA-Z0-9]/.test(prev) && /[a-zA-Z0-9]/.test(next)) return false;

  // Must be followed by whitespace, closing quote/paren, or end-of-string
  if (next && !/[\s"')\]\n]/.test(next)) return false;

  // Check preceding word against known abbreviations (e.g., `Dr.`, `No.`, `dll.`)
  const before = text.slice(0, dotIndex);
  const wordMatch = before.match(/(?:^|[\s(["'])([a-zA-Z.]+)$/);
  if (wordMatch) {
    const token = wordMatch[1].toLowerCase();
    if (ABBREVIATIONS.has(token)) return false;
  }

  return true;
}

/**
 * Find the earliest safe split index in `buf` given minimum/maximum chunk sizes.
 * Returns the exclusive end index to slice from `buf`, or -1 if we should keep buffering.
 */
function findSplitIndex(
  buf: string,
  minChars: number,
  maxClauseChars: number,
  hardMaxChars: number,
): number {
  // 1. Prefer real sentence boundary (. ! ? …) or paragraph break (\n\n) within maxClauseChars
  const sentenceScanLimit = Math.min(buf.length, maxClauseChars);
  for (let i = minChars; i < sentenceScanLimit; i += 1) {
    const ch = buf[i];
    if (ch === "!" || ch === "?" || ch === "…") {
      // Consume trailing repeated punctuation and closing quotes/spaces
      let end = i + 1;
      while (end < buf.length && /[!?.…"')\]\s]/.test(buf[end])) {
        if (buf[end] === "\n") break;
        end += 1;
      }
      return end;
    }
    if (ch === ".") {
      if (isRealPeriodBoundary(buf, i)) {
        let end = i + 1;
        while (end < buf.length && /["')\]\s]/.test(buf[end])) {
          if (buf[end] === "\n") break;
          end += 1;
        }
        return end;
      }
    }
    if (ch === "\n" && i >= Math.max(minChars, 18)) {
      let end = i + 1;
      while (end < buf.length && buf[end] === "\n") end += 1;
      return end;
    }
  }

  // 2. If buffer grew long without terminal punctuation, split at a natural clause boundary
  if (buf.length >= maxClauseChars) {
    for (let i = Math.min(buf.length - 1, hardMaxChars); i >= Math.floor(maxClauseChars * 0.55); i -= 1) {
      const ch = buf[i];
      if ((ch === "," || ch === ";" || ch === ":") && i + 1 < buf.length && /\s/.test(buf[i + 1])) {
        return i + 2;
      }
    }
  }

  // 3. Hard ceiling fallback: split on whitespace so TTS never stalls on giant run-on text
  if (buf.length >= hardMaxChars) {
    const ws = buf.lastIndexOf(" ", hardMaxChars);
    if (ws >= minChars) return ws + 1;
    return hardMaxChars;
  }

  return -1;
}

/**
 * Stateful incremental chunker for LLM text streams.
 * Produces normalized, speakable sentences in strict order as tokens arrive.
 */
export class SpeechSentenceChunker {
  private buffer = "";
  private emittedCount = 0;
  private readonly opts: Required<SentenceChunkOptions>;

  constructor(options?: SentenceChunkOptions) {
    this.opts = { ...DEFAULT_CHUNK_OPTS, ...options };
  }

  public push(delta: string): string[] {
    if (!delta) return [];
    this.buffer += delta;
    const out: string[] = [];

    // Do not split inside an unclosed fenced code block
    const fenceCount = (this.buffer.match(/```/g) || []).length;
    if (fenceCount % 2 === 1) {
      return out;
    }

    while (true) {
      const minChars =
        this.emittedCount === 0
          ? this.opts.firstChunkMinChars
          : this.opts.subsequentChunkMinChars;
      const splitIdx = findSplitIndex(
        this.buffer,
        minChars,
        this.opts.maxClauseChars,
        this.opts.hardMaxChars,
      );
      if (splitIdx <= 0) break;
      const rawChunk = this.buffer.slice(0, splitIdx);
      this.buffer = this.buffer.slice(splitIdx);
      const normalized = normalizeForSpeech(rawChunk);
      if (normalized) {
        out.push(normalized);
        this.emittedCount += 1;
      }
    }
    return out;
  }

  public flush(): string[] {
    const rem = this.buffer;
    this.buffer = "";
    const normalized = normalizeForSpeech(rem);
    if (!normalized) return [];
    this.emittedCount += 1;
    return [normalized];
  }

  public reset(): void {
    this.buffer = "";
    this.emittedCount = 0;
  }
}

/**
 * Stateless helper for backward compatibility with `extractReadySentences`.
 */
export function extractSpeakableSentences(
  buffer: string,
  emittedSoFar = 0,
  options?: SentenceChunkOptions,
): { sentences: string[]; remainder: string } {
  const opts = { ...DEFAULT_CHUNK_OPTS, ...options };
  let rest = buffer;
  const sentences: string[] = [];
  let count = emittedSoFar;

  const fenceCount = (rest.match(/```/g) || []).length;
  if (fenceCount % 2 === 1) {
    return { sentences, remainder: rest };
  }

  while (true) {
    const minChars = count === 0 ? opts.firstChunkMinChars : opts.subsequentChunkMinChars;
    const splitIdx = findSplitIndex(rest, minChars, opts.maxClauseChars, opts.hardMaxChars);
    if (splitIdx <= 0) break;
    const rawChunk = rest.slice(0, splitIdx);
    rest = rest.slice(splitIdx);
    const normalized = normalizeForSpeech(rawChunk);
    if (normalized) {
      sentences.push(normalized);
      count += 1;
    }
  }

  return { sentences, remainder: rest };
}
