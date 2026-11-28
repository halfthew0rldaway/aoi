import type {
  ChatProviderOverride,
  ChatThread,
} from "@/types/nexus";

const THREADS_KEY = "nexus_friday_threads_v1";
const PROVIDER_KEY = "nexus_friday_provider_v1";
const MAX_THREADS = 25;

export type PreviewArtifactKind = "html" | "svg" | "json" | "csv" | "markdown" | "url";

export interface PreviewArtifact {
  id: string;
  kind: PreviewArtifactKind;
  title: string;
  content: string;
  language?: string;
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
    const trimmed = threads.slice(0, MAX_THREADS);
    window.localStorage.setItem(THREADS_KEY, JSON.stringify(trimmed));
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
