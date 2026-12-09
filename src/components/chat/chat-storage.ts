import type {
  ArtifactRecord,
  ChatArtifactMeta,
  ChatExecutionLimits,
  ChatProviderOverride,
  ChatThread,
} from "@/types/nexus";

const THREADS_KEY = "nexus_friday_threads_v1";
const PROVIDER_KEY = "nexus_friday_provider_v1";
const EXECUTION_LIMITS_KEY = "nexus_friday_execution_limits_v1";
export const DEFAULT_CHAT_EXECUTION_LIMITS: ChatExecutionLimits = {
  max_model_calls: 5,
  max_output_tokens: 8192,
  max_seconds: 180,
};

export type PreviewArtifactKind = "html" | "svg" | "json" | "csv" | "markdown" | "url";

export interface PreviewArtifact {
  id: string;
  kind: PreviewArtifactKind;
  title: string;
  content: string;
  language?: string;
}

export type StoredArtifactPreview = ChatArtifactMeta & {
  source: "stored";
  messageId?: string;
  threadId?: string;
};

export type ArtifactPreviewSelection = PreviewArtifact | StoredArtifactPreview;

export function toChatArtifactMeta(record: ArtifactRecord): ChatArtifactMeta {
  return {
    id: record.id,
    filename: record.filename,
    format: record.format,
    mime_type: record.mime_type,
    size_bytes: record.size_bytes,
    sha256: record.sha256,
    turn_id: record.turn_id,
    parent_id: record.parent_id,
    version: record.version,
    status: record.status,
  };
}

export function formatArtifactFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return "Unknown size";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function loadChatThreads(): ChatThread[] {
  if (typeof window === "undefined" || !window.localStorage) {
    return [];
  }
  try {
    const raw = window.localStorage.getItem(THREADS_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      (item): item is ChatThread =>
        Boolean(item) &&
        typeof item === "object" &&
        typeof (item as ChatThread).id === "string" &&
        Array.isArray((item as ChatThread).messages),
    );
  } catch {
    return [];
  }
}

export function saveChatThreads(threads: ChatThread[]): boolean {
  if (typeof window === "undefined" || !window.localStorage) {
    return false;
  }
  try {
    window.localStorage.setItem(THREADS_KEY, JSON.stringify(threads));
    return true;
  } catch {
    // Handle storage quota gracefully by keeping only the latest 5 threads
    try {
      window.localStorage.setItem(THREADS_KEY, JSON.stringify(threads.slice(0, 5)));
      return true;
    } catch {
      return false;
    }
  }
}

export function clearChatThreadsStorage(): void {
  try {
    window.localStorage.removeItem(THREADS_KEY);
  } catch {
    // ignore
  }
}

export function loadProviderOverride(): ChatProviderOverride {
  const empty: ChatProviderOverride = { baseUrl: "", apiKey: "", model: "" };
  if (typeof window === "undefined" || !window.localStorage) {
    return empty;
  }
  try {
    const raw = window.localStorage.getItem(PROVIDER_KEY);
    if (!raw) return empty;
    const parsed = JSON.parse(raw) as Partial<ChatProviderOverride>;
    return {
      baseUrl: typeof parsed.baseUrl === "string" ? parsed.baseUrl : "",
      apiKey: typeof parsed.apiKey === "string" ? parsed.apiKey : "",
      model: typeof parsed.model === "string" ? parsed.model : "",
    };
  } catch {
    return empty;
  }
}

export function saveProviderOverride(override: ChatProviderOverride): void {
  if (typeof window === "undefined" || !window.localStorage) {
    return;
  }
  try {
    const hasAny =
      override.baseUrl.trim() || override.apiKey.trim() || override.model.trim();
    if (!hasAny) {
      window.localStorage.removeItem(PROVIDER_KEY);
    } else {
      window.localStorage.setItem(PROVIDER_KEY, JSON.stringify(override));
    }
  } catch {
    // ignore storage errors
  }
}

export function loadChatExecutionLimits(): ChatExecutionLimits {
  if (typeof window === "undefined" || !window.localStorage) {
    return { ...DEFAULT_CHAT_EXECUTION_LIMITS };
  }
  try {
    const raw = window.localStorage.getItem(EXECUTION_LIMITS_KEY);
    if (!raw) return { ...DEFAULT_CHAT_EXECUTION_LIMITS };
    const parsed = JSON.parse(raw) as Partial<ChatExecutionLimits>;
    const validInteger = (
      value: unknown,
      min: number,
      max: number,
      fallback: number,
    ) =>
      typeof value === "number" &&
      Number.isInteger(value) &&
      value >= min &&
      value <= max
        ? value
        : fallback;
    return {
      max_model_calls: validInteger(
        parsed.max_model_calls,
        1,
        5,
        DEFAULT_CHAT_EXECUTION_LIMITS.max_model_calls,
      ),
      max_output_tokens: validInteger(
        parsed.max_output_tokens,
        256,
        8192,
        DEFAULT_CHAT_EXECUTION_LIMITS.max_output_tokens,
      ),
      max_seconds: validInteger(
        parsed.max_seconds,
        15,
        180,
        DEFAULT_CHAT_EXECUTION_LIMITS.max_seconds,
      ),
    };
  } catch {
    return { ...DEFAULT_CHAT_EXECUTION_LIMITS };
  }
}

export function saveChatExecutionLimits(limits: ChatExecutionLimits): void {
  if (typeof window === "undefined" || !window.localStorage) return;
  const valid =
    Number.isInteger(limits.max_model_calls) &&
    limits.max_model_calls >= 1 &&
    limits.max_model_calls <= 5 &&
    Number.isInteger(limits.max_output_tokens) &&
    limits.max_output_tokens >= 256 &&
    limits.max_output_tokens <= 8192 &&
    Number.isInteger(limits.max_seconds) &&
    limits.max_seconds >= 15 &&
    limits.max_seconds <= 180;
  if (!valid) return;
  try {
    window.localStorage.setItem(EXECUTION_LIMITS_KEY, JSON.stringify(limits));
  } catch {
    // Ignore browser storage errors; server-side limits remain enforced.
  }
}

export function createNewThread(): ChatThread {
  return {
    id:
      typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
        ? crypto.randomUUID()
        : `thread-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    title: "New conversation",
    updatedAt: Date.now(),
    messages: [],
  };
}

export function createBranchThread(
  parent: ChatThread,
  fromMessageId: string,
  isHypothetical = true,
): ChatThread {
  const cutIdx = parent.messages.findIndex((m) => m.id === fromMessageId);
  const sliced = cutIdx >= 0 ? parent.messages.slice(0, cutIdx + 1) : [...parent.messages];
  const baseTitle = parent.title.replace(/^Branch · /, "").slice(0, 36);
  return {
    id: `branch-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
    title: `Branch · ${baseTitle || "Session"}`,
    updatedAt: Date.now(),
    messages: sliced.map((m) => ({ ...m })),
    parentThreadId: parent.id,
    branchFromMessageId: fromMessageId,
    isHypothetical,
  };
}

export function deriveThreadTitle(firstUserMessage: string): string {
  const clean = firstUserMessage.replace(/\s+/g, " ").trim();
  if (!clean) return "New conversation";
  return clean.length <= 44 ? clean : `${clean.slice(0, 43)}…`;
}

export function exportThreadAsMarkdown(thread: ChatThread): string {
  const lines: string[] = [
    `# AOI — ${thread.title}`,
    "",
    `_Exported ${new Date().toISOString()}_`,
    "",
  ];
  for (const msg of thread.messages) {
    lines.push(`## ${msg.role === "user" ? "Bleu" : "Friday"}`);
    lines.push("");
    lines.push(msg.content);
    lines.push("");
  }
  return lines.join("\n");
}

export function normalizePreviewKind(language: string): PreviewArtifactKind | null {
  const lang = language.trim().toLowerCase();
  if (lang === "html" || lang === "htm") return "html";
  if (lang === "svg") return "svg";
  if (lang === "json") return "json";
  if (lang === "csv") return "csv";
  if (lang === "md" || lang === "markdown") return "markdown";
  return null;
}

export function extractArtifactsFromMarkdown(markdown: string): PreviewArtifact[] {
  const artifacts: PreviewArtifact[] = [];
  const fenceRegex = /```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g;
  let match: RegExpExecArray | null = fenceRegex.exec(markdown);
  let idx = 0;
  while (match !== null) {
    const lang = (match[1] || "").trim().toLowerCase();
    const body = (match[2] || "").trim();
    const kind = normalizePreviewKind(lang);
    if (kind && body.length > 0) {
      idx += 1;
      const titleMatch =
        kind === "html" ? body.match(/<title>([^<]{1,60})<\/title>/i) : null;
      artifacts.push({
        id: `artifact-${idx}-${kind}`,
        kind,
        language: lang,
        title: titleMatch?.[1]?.trim() || `${kind.toUpperCase()} Preview #${idx}`,
        content: body,
      });
    }
    match = fenceRegex.exec(markdown);
  }
  return artifacts;
}

export function stripMarkdownForSpeech(raw: string): string {
  return raw
    .replace(/```[\s\S]*?```/g, " Code snippet displayed on screen. ")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)]+)\)/g, "$1")
    .replace(/https?:\/\/\S+/g, "")
    .replace(/^\s*[-*•]\s+/gm, "")
    .replace(/^#{1,6}\s+/gm, "")
    .replace(/\s*[—–]\s*/g, ", ")
    .replace(/\|/g, ", ")
    .replace(/[*_~>]+/g, " ")
    .replace(/\n+/g, ". ")
    .replace(/\s{2,}/g, " ")
    .trim();
}
