import * as React from "react";
import { motion } from "motion/react";
import {
  AlertTriangle,
  AudioLines,
  Brain,
  Check,
  CheckSquare,
  Copy,
  Eye,
  FileText,
  History,
  MessageSquarePlus,
  Mic,
  MicOff,
  Paperclip,
  RefreshCw,
  Scale,
  Send,
  Sliders,
  Sparkles,
  Square,
  Trash2,
  Volume2,
  WifiOff,
  X,
} from "lucide-react";

import { ArtifactPreviewDrawer } from "@/components/chat/ArtifactPreviewDrawer";
import {
  clearChatThreadsStorage,
  createNewThread,
  deriveThreadTitle,
  exportThreadAsMarkdown,
  extractArtifactsFromMarkdown,
  formatArtifactFileSize,
  loadChatThreads,
  loadProviderOverride,
  saveChatThreads,
  saveProviderOverride,
  toChatArtifactMeta,
  type ArtifactPreviewSelection,
  type StoredArtifactPreview,
} from "@/components/chat/chat-storage";
import { EngineSettingsDrawer } from "@/components/chat/EngineSettingsDrawer";
import { MessageContent } from "@/components/chat/MessageContent";
import { useFridayVoice } from "@/components/chat/useFridayVoice";
import { VoiceSessionOverlay } from "@/components/chat/VoiceSessionOverlay";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import { OrbComposing } from "@/components/ui/thinking-orb";
import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import { ApiAuthError, nexusApi, type ChatAttachmentPayload } from "@/lib/api";
import { parseMoodDisplay, stripEmojis } from "@/lib/humanize";
import { cn } from "@/lib/utils";
import type {
  ChatAttachmentMeta,
  ChatArtifactMeta,
  ArtifactRecord,
  ChatMessageRecord,
  ChatProviderOverride,
  ChatStatusResponse,
  ChatThread,
  PulseData,
} from "@/types/nexus";

export interface FridayChatViewProps {
  pulse: PulseData | null;
  onAuthRequired: () => void;
  onOpenCouncil?: () => void;
  onTasksPushed?: () => void;
  initialDraft?: { id: string; text: string } | null;
  onInitialDraftConsumed?: () => void;
}

const STARTER_PROMPTS = [
  {
    title: "Situation Brief",
    subtitle: "Live mood, health baseline & active protocol",
    prompt: "Brief my current situation, mood posture, and active watchlist.",
  },
  {
    title: "Build Live HTML Preview",
    subtitle: "Generate an interactive telemetry widget in Preview Canvas",
    prompt: "Build an interactive HTML status preview card for AOI.",
  },
  {
    title: "Causal Risk Check",
    subtitle: "Trace commute, sleep, and Dota domino chains",
    prompt: "Check my causal risks around commute rain, sleep, and Kulon.",
  },
  {
    title: "Audit Learned Skills",
    subtitle: "Inspect active rules and procedural skills in memory",
    prompt: "Summarize my learned FTS5 rules and key procedural skills.",
  },
] as const;

function makeMessageId(): string {
  return typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
    ? crypto.randomUUID()
    : `msg-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

interface ChatMessageRowProps {
  msg: ChatMessageRecord;
  isLast: boolean;
  isCopied: boolean;
  isPushed: boolean;
  reducedMotion: boolean;
  ttsSupported: boolean;
  isSpeaking: boolean;
  onCopy: (msg: ChatMessageRecord) => void;
  onSpeak: (content: string) => void;
  onStopSpeaking: () => void;
  onRegenerate: () => void;
  onPushToPocketDock: (msg: ChatMessageRecord) => void;
  onOpenArtifact: (artifact: ArtifactPreviewSelection, messageId?: string) => void;
  onOpenLightbox?: (media: { url: string; name: string; sizeBytes?: number }) => void;
  onOpenCouncil?: () => void;
}

const ChatMessageRow = React.memo(function ChatMessageRow({
  msg,
  isLast,
  isCopied,
  isPushed,
  reducedMotion,
  ttsSupported,
  isSpeaking,
  onCopy,
  onSpeak,
  onStopSpeaking,
  onRegenerate,
  onPushToPocketDock,
  onOpenArtifact,
  onOpenLightbox,
  onOpenCouncil,
}: ChatMessageRowProps) {
  const isUser = msg.role === "user";
  const isStreamingMsg = msg.status === "streaming";

  return (
    <motion.article
      initial={reducedMotion ? false : { opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.16, ease: "easeOut" }}
      className={cn(
        "flex flex-col gap-2",
        isUser ? "items-end" : "items-start",
      )}
    >
      {isUser ? (
        <div className="flex max-w-[85%] flex-col items-end gap-2">
          {msg.attachments && msg.attachments.length > 0 && (
            <div className="flex flex-wrap justify-end gap-2">
              {msg.attachments.map((att) =>
                att.previewUrl && att.mimeType.startsWith("video/") ? (
                  <video
                    key={att.id}
                    src={att.previewUrl}
                    controls
                    playsInline
                    className="max-h-60 max-w-[340px] rounded-xl border border-[var(--border-default)] bg-black"
                  />
                ) : att.previewUrl && att.mimeType.startsWith("audio/") ? (
                  <div
                    key={att.id}
                    className="flex flex-col gap-1 rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] p-2.5"
                  >
                    <span className="max-w-[240px] truncate font-mono text-[11px] text-[var(--text-secondary)]">
                      {att.name}
                    </span>
                    <audio src={att.previewUrl} controls className="h-8 max-w-[260px]" />
                  </div>
                ) : att.previewUrl ? (
                  <button
                    key={att.id}
                    type="button"
                    onClick={() =>
                      onOpenLightbox?.({
                        url: att.previewUrl!,
                        name: att.name,
                        sizeBytes: att.sizeBytes,
                      })
                    }
                    title={`Click to view ${att.name} full size`}
                    className="group relative overflow-hidden rounded-xl border border-[var(--border-default)] bg-[#09090b] transition-all hover:border-[var(--accent-signal)]/70 focus:outline-none"
                  >
                    <img
                      src={att.previewUrl}
                      alt={att.name}
                      className="max-h-64 max-w-[340px] object-contain transition-transform duration-200 group-hover:scale-[1.02]"
                    />
                    <span className="pointer-events-none absolute inset-x-0 bottom-0 flex items-center justify-between gap-2 bg-gradient-to-t from-black/80 via-black/45 to-transparent px-2.5 py-1.5 font-mono text-[10px] text-white/90 opacity-0 transition-opacity group-hover:opacity-100">
                      <span className="truncate">{att.name}</span>
                      <span className="shrink-0 text-white/70">
                        {Math.max(1, Math.round(att.sizeBytes / 1024))} KB
                      </span>
                    </span>
                  </button>
                ) : (
                  <span
                    key={att.id}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] px-2.5 py-1.5 font-mono text-[11px] text-[var(--text-secondary)]"
                  >
                    <FileText className="size-3.5 text-[var(--accent-soft)]" />
                    <span className="max-w-[180px] truncate">{att.name}</span>
                    <span className="text-[10px] text-[var(--text-muted)]">
                      {Math.max(1, Math.round(att.sizeBytes / 1024))} KB
                    </span>
                  </span>
                ),
              )}
            </div>
          )}
          {msg.content && (
            <div className="rounded-2xl border border-[var(--border-default)] bg-[var(--surface-2)] px-4 py-2.5 text-[14px] leading-relaxed text-[var(--text-primary)]">
              {msg.content}
            </div>
          )}
        </div>
      ) : (
        <div className="w-full space-y-2.5">
          {/* Friday message metadata bar */}
          <div className="flex flex-wrap items-center gap-2 text-xs text-[var(--text-muted)]">
            <span className="inline-flex items-center gap-1.5 font-medium text-[var(--text-primary)]">
              {isStreamingMsg ? (
                <span
                  aria-hidden="true"
                  className="inline-block size-2 rounded-full bg-[var(--accent-signal)] motion-safe:animate-pulse"
                />
              ) : (
                <Sparkles
                  className="size-3.5 text-[var(--accent-soft)]"
                  strokeWidth={1.5}
                />
              )}
              <span>Friday</span>
            </span>

            {msg.model && (
              <span className="font-mono-tabular text-[11px]">
                {msg.model}
              </span>
            )}

            {msg.fallback && <Badge variant="warning">Fallback</Badge>}

            {typeof msg.recallCount === "number" && msg.recallCount > 0 && (
              <Badge variant="info">
                <Brain className="size-3" strokeWidth={1.5} />
                <span>{msg.recallCount} recalled</span>
              </Badge>
            )}

            {msg.status === "interrupted" && (
              <Badge variant="warning">Interrupted</Badge>
            )}

            {msg.status === "error" && <Badge variant="danger">Error</Badge>}
          </div>

          {/* Rich Markdown + Live Artifacts + Clickable Links */}
          <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--surface-1)]/80 px-4 py-3.5">
            {msg.content ? (
              <MessageContent
                content={msg.content}
                isStreaming={isStreamingMsg}
                onOpenArtifact={onOpenArtifact}
              />
            ) : (
              <div
                aria-live="polite"
                className="inline-flex items-center gap-2 font-mono text-xs text-[var(--text-secondary)]"
              >
                <span className="inline-flex items-center gap-1" aria-hidden="true">
                  <span className="size-1.5 rounded-full bg-[var(--accent-signal)] motion-safe:animate-pulse" />
                  <span className="size-1.5 rounded-full bg-[var(--accent-signal)] [animation-delay:150ms] motion-safe:animate-pulse" />
                  <span className="size-1.5 rounded-full bg-[var(--accent-signal)] [animation-delay:300ms] motion-safe:animate-pulse" />
                </span>
                <span>Thinking...</span>
              </div>
            )}
          </div>

          {msg.artifacts && msg.artifacts.length > 0 && (
            <section aria-label="Generated files" className="space-y-2">
              {msg.artifacts.map((artifact) => (
                <div
                  key={artifact.id}
                  className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-2)]/70 px-3 py-2.5"
                >
                  <FileText className="size-4 shrink-0 text-[var(--accent-soft)]" strokeWidth={1.6} />
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-[13px] font-medium text-[var(--text-primary)]">
                      {artifact.filename}
                    </div>
                    <div className="mt-0.5 flex flex-wrap items-center gap-x-2 text-[11px] text-[var(--text-secondary)]">
                      <span className="uppercase">{artifact.format}</span>
                      <span aria-hidden="true">·</span>
                      <span>{formatArtifactFileSize(artifact.size_bytes)}</span>
                      {artifact.version > 1 && (
                        <>
                          <span aria-hidden="true">·</span>
                          <span>Version {artifact.version}</span>
                        </>
                      )}
                    </div>
                  </div>
                  {artifact.status === "failed" && <Badge variant="danger">Validation failed</Badge>}
                  <button
                    type="button"
                    aria-label={`Preview ${artifact.filename}`}
                    onClick={() =>
                      onOpenArtifact(
                        { ...artifact, source: "stored" },
                        msg.id,
                      )
                    }
                    className="inline-flex h-8 items-center gap-1.5 rounded-md border border-[var(--accent-signal)]/40 bg-[var(--bg-base)] px-2.5 text-xs font-medium text-[var(--accent-soft)] transition-colors hover:border-[var(--accent-signal)] hover:text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)]"
                  >
                    <Eye className="size-3.5" strokeWidth={1.6} />
                    <span>Preview</span>
                  </button>
                </div>
              ))}
            </section>
          )}

          {/* Message Actions */}
          {!isStreamingMsg && msg.content && (
            <div className="flex flex-wrap items-center gap-1.5 pl-1">
              <button
                type="button"
                onClick={() => onCopy(msg)}
                className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
              >
                {isCopied ? (
                  <Check className="size-3 text-[#4ade80]" strokeWidth={1.5} />
                ) : (
                  <Copy className="size-3" strokeWidth={1.5} />
                )}
                <span>{isCopied ? "Copied" : "Copy"}</span>
              </button>

              {ttsSupported && (
                <button
                  type="button"
                  onClick={() =>
                    isSpeaking ? onStopSpeaking() : onSpeak(msg.content)
                  }
                  className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                >
                  <Volume2 className="size-3" strokeWidth={1.5} />
                  <span>{isSpeaking ? "Stop" : "Speak"}</span>
                </button>
              )}

              {isLast && (
                <button
                  type="button"
                  onClick={onRegenerate}
                  className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                >
                  <RefreshCw className="size-3" strokeWidth={1.5} />
                  <span>Regenerate</span>
                </button>
              )}

              <button
                type="button"
                onClick={() => onPushToPocketDock(msg)}
                className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
              >
                <CheckSquare className="size-3" strokeWidth={1.5} />
                <span>{isPushed ? "Saved to PocketDock" : "Save Task"}</span>
              </button>

              {onOpenCouncil && isLast && (
                <button
                  type="button"
                  onClick={onOpenCouncil}
                  className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                >
                  <Scale className="size-3" strokeWidth={1.5} />
                  <span>Debate in Council</span>
                </button>
              )}
            </div>
          )}
        </div>
      )}
    </motion.article>
  );
});

export interface DraftAttachment {
  id: string;
  name: string;
  mimeType: string;
  sizeBytes: number;
  previewUrl?: string;
  dataBase64?: string;
  textContent?: string;
}

const MAX_ATTACHMENT_BYTES = 6 * 1024 * 1024;
const TEXT_MIME_PREFIXES = ["text/", "application/json", "application/javascript", "application/xml"];
const TEXT_EXT_RE = /\.(md|markdown|txt|csv|json|py|ts|tsx|js|jsx|sql|yaml|yml|log|sh|toml)$/i;

async function createCompressedImagePreview(
  dataUrl: string,
  maxDim = 960,
): Promise<string> {
  if (typeof window === "undefined" || typeof document === "undefined") {
    return dataUrl;
  }
  return new Promise((resolve) => {
    const img = new Image();
    img.onload = () => {
      try {
        const w = img.naturalWidth || img.width;
        const h = img.naturalHeight || img.height;
        if (!w || !h) {
          resolve(dataUrl);
          return;
        }
        const scale = Math.min(1, maxDim / Math.max(w, h));
        const tw = Math.max(1, Math.round(w * scale));
        const th = Math.max(1, Math.round(h * scale));
        const canvas = document.createElement("canvas");
        canvas.width = tw;
        canvas.height = th;
        const ctx = canvas.getContext("2d");
        if (!ctx) {
          resolve(dataUrl);
          return;
        }
        ctx.drawImage(img, 0, 0, tw, th);
        const webp = canvas.toDataURL("image/webp", 0.82);
        const compact =
          webp && webp.startsWith("data:image/webp")
            ? webp
            : canvas.toDataURL("image/jpeg", 0.82);
        resolve(compact && compact.length < dataUrl.length ? compact : dataUrl);
      } catch {
        resolve(dataUrl);
      }
    };
    img.onerror = () => resolve(dataUrl);
    img.src = dataUrl;
  });
}

async function fileToDraftAttachment(file: File): Promise<DraftAttachment | null> {
  if (file.size <= 0 || file.size > MAX_ATTACHMENT_BYTES) {
    return null;
  }
  const mime = file.type || "application/octet-stream";
  const isText =
    TEXT_MIME_PREFIXES.some((p) => mime.startsWith(p)) || TEXT_EXT_RE.test(file.name);

  if (isText && !mime.startsWith("image/") && !mime.startsWith("video/") && !mime.startsWith("audio/") && mime !== "application/pdf") {
    const textContent = await file.text();
    return {
      id: makeMessageId(),
      name: file.name || "pasted-note.txt",
      mimeType: mime === "application/octet-stream" ? "text/plain" : mime,
      sizeBytes: file.size,
      textContent: textContent.slice(0, 80000),
    };
  }

  const dataUrl = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(typeof reader.result === "string" ? reader.result : "");
    reader.onerror = () => reject(new Error("Failed to read file"));
    reader.readAsDataURL(file);
  });

  let previewUrl: string | undefined;
  if (mime.startsWith("image/")) {
    previewUrl = await createCompressedImagePreview(dataUrl, 960);
  } else if (mime.startsWith("video/") || mime.startsWith("audio/")) {
    previewUrl = dataUrl;
  }

  return {
    id: makeMessageId(),
    name:
      file.name ||
      (mime.startsWith("image/")
        ? "screenshot.png"
        : mime.startsWith("video/")
          ? "clip.mp4"
          : mime.startsWith("audio/")
            ? "audio.mp3"
            : "document.pdf"),
    mimeType: mime,
    sizeBytes: file.size,
    previewUrl,
    dataBase64: dataUrl,
  };
}

interface ChatComposerProps {
  textareaRef: React.RefObject<HTMLTextAreaElement | null>;
  initialDraft: { id: string; text: string } | null;
  onInitialDraftConsumed?: () => void;
  isStreaming: boolean;
  streamError: string | null;
  isListening: boolean;
  includeMemory: boolean;
  includePulse: boolean;
  includeGraph: boolean;
  includeTasks: boolean;
  onToggleMemory: () => void;
  onTogglePulse: () => void;
  onToggleGraph: () => void;
  onToggleTasks: () => void;
  onSendMessage: (text: string, attachments?: DraftAttachment[]) => void;
  onStopGeneration: () => void;
  onRegenerate: () => void;
  onOpenEngineDrawer: () => void;
  onOpenLightbox?: (media: { url: string; name: string; sizeBytes?: number }) => void;
  onToggleDictation: (appendText: (transcript: string) => void) => void;
}

const ChatComposer = React.memo(function ChatComposer({
  textareaRef,
  initialDraft,
  onInitialDraftConsumed,
  isStreaming,
  streamError,
  isListening,
  includeMemory,
  includePulse,
  includeGraph,
  includeTasks,
  onToggleMemory,
  onTogglePulse,
  onToggleGraph,
  onToggleTasks,
  onSendMessage,
  onStopGeneration,
  onRegenerate,
  onOpenEngineDrawer,
  onOpenLightbox,
  onToggleDictation,
}: ChatComposerProps) {
  const [draft, setDraft] = React.useState("");
  const [attachments, setAttachments] = React.useState<DraftAttachment[]>([]);
  const [draggingOver, setDraggingOver] = React.useState(false);
  const consumedDraftIdRef = React.useRef<string | null>(null);
  const fileInputRef = React.useRef<HTMLInputElement>(null);

  const syncHeight = React.useCallback((el: HTMLTextAreaElement | null) => {
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 144)}px`;
  }, []);

  React.useEffect(() => {
    if (!initialDraft || consumedDraftIdRef.current === initialDraft.id) {
      return;
    }
    consumedDraftIdRef.current = initialDraft.id;
    setDraft(initialDraft.text);
    onInitialDraftConsumed?.();
    const el = textareaRef.current;
    el?.focus();
    window.requestAnimationFrame(() => syncHeight(el));
  }, [initialDraft, onInitialDraftConsumed, syncHeight, textareaRef]);

  const appendFiles = React.useCallback(async (fileList: FileList | File[]) => {
    const incoming = Array.from(fileList).slice(0, 5);
    const parsed = await Promise.all(incoming.map((f) => fileToDraftAttachment(f)));
    const valid = parsed.filter((x): x is DraftAttachment => x !== null);
    if (valid.length > 0) {
      setAttachments((prev) => [...prev, ...valid].slice(0, 5));
    }
  }, []);

  const prevStreamingRef = React.useRef(isStreaming);

  // Keep composer focused on desktop mount and after replies finish (unless user is typing elsewhere)
  React.useEffect(() => {
    const isDesktop =
      typeof window !== "undefined" &&
      typeof window.matchMedia === "function" &&
      window.matchMedia("(pointer: fine)").matches;
    if (isDesktop) {
      textareaRef.current?.focus({ preventScroll: true });
    }
  }, [textareaRef]);

  React.useEffect(() => {
    const wasStreaming = prevStreamingRef.current;
    prevStreamingRef.current = isStreaming;
    if (wasStreaming && !isStreaming) {
      const active = document.activeElement;
      const inOtherField =
        active instanceof HTMLInputElement ||
        active instanceof HTMLSelectElement ||
        (active instanceof HTMLTextAreaElement && active !== textareaRef.current);
      if (!inOtherField) {
        window.requestAnimationFrame(() => {
          textareaRef.current?.focus({ preventScroll: true });
        });
      }
    }
  }, [isStreaming, textareaRef]);

  const submitDraft = React.useCallback(() => {
    const trimmed = draft.trim();
    if ((!trimmed && attachments.length === 0) || isStreaming) return;
    const outgoingAtts = attachments;
    setDraft("");
    setAttachments([]);
    if (textareaRef.current) {
      textareaRef.current.style.height = "auto";
    }
    onSendMessage(trimmed, outgoingAtts);
    window.requestAnimationFrame(() => {
      textareaRef.current?.focus({ preventScroll: true });
    });
  }, [attachments, draft, isStreaming, onSendMessage, textareaRef]);

  const handleKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      submitDraft();
    }
  };

  const handlePaste = (event: React.ClipboardEvent<HTMLTextAreaElement>) => {
    const items = event.clipboardData?.items;
    if (!items) return;
    const files: File[] = [];
    for (let i = 0; i < items.length; i += 1) {
      const it = items[i];
      if (it.kind === "file") {
        const f = it.getAsFile();
        if (f) files.push(f);
      }
    }
    if (files.length > 0) {
      event.preventDefault();
      void appendFiles(files);
    }
  };

  const handleDictateClick = () => {
    onToggleDictation((transcript) => {
      setDraft((prev) =>
        prev.trim() ? `${prev.trim()} ${transcript}` : transcript,
      );
      const el = textareaRef.current;
      el?.focus();
      window.requestAnimationFrame(() => syncHeight(el));
    });
  };

  return (
    <div className="shrink-0 border-t border-[var(--border-subtle)] bg-[var(--surface-1)]/80 px-4 py-3 sm:px-6">
      <div className="mx-auto flex w-full max-w-5xl flex-col gap-2.5">
        {streamError && (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--status-danger)]/40 bg-[var(--status-danger-bg)] px-3 py-2 text-xs text-[#fca5a5]"
          >
            <span className="flex items-center gap-2">
              <AlertTriangle className="size-3.5 shrink-0" strokeWidth={1.5} />
              <span>{streamError}</span>
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={onRegenerate}
                className="font-medium underline underline-offset-2 hover:text-white"
              >
                Retry
              </button>
              <button
                type="button"
                onClick={onOpenEngineDrawer}
                className="font-medium underline underline-offset-2 hover:text-white"
              >
                Engine Settings
              </button>
            </div>
          </div>
        )}

        {/* Context Injection Pills */}
        <div
          role="group"
          aria-label="Friday context sources"
          className="flex flex-wrap items-center gap-1.5"
        >
          {(
            [
              {
                id: "memory",
                label: "Memory FTS5",
                active: includeMemory,
                toggle: onToggleMemory,
              },
              {
                id: "pulse",
                label: "Live Pulse",
                active: includePulse,
                toggle: onTogglePulse,
              },
              {
                id: "graph",
                label: "Causal Graph",
                active: includeGraph,
                toggle: onToggleGraph,
              },
              {
                id: "tasks",
                label: "PocketDock",
                active: includeTasks,
                toggle: onToggleTasks,
              },
            ] as const
          ).map((pill) => (
            <button
              key={pill.id}
              type="button"
              aria-pressed={pill.active}
              onClick={pill.toggle}
              className={cn(
                "rounded-md border px-2 py-0.5 text-xs font-medium transition-colors duration-150",
                pill.active
                  ? "border-[var(--accent-signal)]/45 bg-[var(--accent-muted)] text-[var(--text-primary)]"
                  : "border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-muted)] hover:text-[var(--text-secondary)]",
              )}
            >
              {pill.label}
            </button>
          ))}
        </div>

        {attachments.length > 0 && (
          <div className="flex flex-wrap items-end gap-2">
            {attachments.map((att) =>
              att.previewUrl && att.mimeType.startsWith("image/") ? (
                <div
                  key={att.id}
                  className="group relative overflow-hidden rounded-xl border border-[var(--border-default)] bg-[#09090b] shadow-sm"
                >
                  <button
                    type="button"
                    onClick={() =>
                      onOpenLightbox?.({
                        url: att.dataBase64 || att.previewUrl!,
                        name: att.name,
                        sizeBytes: att.sizeBytes,
                      })
                    }
                    title={`Preview ${att.name}`}
                    className="block focus:outline-none"
                  >
                    <img
                      src={att.previewUrl}
                      alt={att.name}
                      className="h-20 w-28 object-cover transition-transform duration-150 group-hover:scale-[1.03]"
                    />
                  </button>
                  <span className="pointer-events-none absolute inset-x-0 bottom-0 truncate bg-gradient-to-t from-black/85 to-transparent px-1.5 py-0.5 font-mono text-[9px] text-white/90">
                    {att.name}
                  </span>
                  <button
                    type="button"
                    onClick={() =>
                      setAttachments((prev) => prev.filter((p) => p.id !== att.id))
                    }
                    aria-label={`Remove ${att.name}`}
                    className="absolute top-1 right-1 inline-flex size-5 items-center justify-center rounded-full bg-black/75 text-white/90 transition-colors hover:bg-[var(--status-danger)] hover:text-white"
                  >
                    <X className="size-3" />
                  </button>
                </div>
              ) : att.previewUrl && att.mimeType.startsWith("video/") ? (
                <div
                  key={att.id}
                  className="relative overflow-hidden rounded-xl border border-[var(--border-default)] bg-black"
                >
                  <video
                    src={att.previewUrl}
                    muted
                    playsInline
                    className="h-20 w-28 object-cover"
                  />
                  <button
                    type="button"
                    onClick={() =>
                      setAttachments((prev) => prev.filter((p) => p.id !== att.id))
                    }
                    aria-label={`Remove ${att.name}`}
                    className="absolute top-1 right-1 inline-flex size-5 items-center justify-center rounded-full bg-black/75 text-white/90 hover:bg-[var(--status-danger)]"
                  >
                    <X className="size-3" />
                  </button>
                </div>
              ) : (
                <div
                  key={att.id}
                  className="flex items-center gap-1.5 rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-2.5 py-1.5 text-xs text-[var(--text-primary)]"
                >
                  <FileText className="size-3.5 text-[var(--accent-soft)]" />
                  <span className="max-w-[150px] truncate">{att.name}</span>
                  <span className="font-mono text-[10px] text-[var(--text-muted)]">
                    {Math.max(1, Math.round(att.sizeBytes / 1024))} KB
                  </span>
                  <button
                    type="button"
                    onClick={() =>
                      setAttachments((prev) => prev.filter((p) => p.id !== att.id))
                    }
                    aria-label={`Remove ${att.name}`}
                    className="text-[var(--text-muted)] hover:text-[#fca5a5]"
                  >
                    <X className="size-3" />
                  </button>
                </div>
              ),
            )}
          </div>
        )}

        <form
          onSubmit={(e) => {
            e.preventDefault();
            submitDraft();
          }}
          onDragOver={(e) => {
            e.preventDefault();
            setDraggingOver(true);
          }}
          onDragLeave={() => setDraggingOver(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDraggingOver(false);
            if (e.dataTransfer?.files?.length) {
              void appendFiles(e.dataTransfer.files);
            }
          }}
          className={cn(
            "flex items-end gap-2 rounded-xl border bg-[var(--bg-base)] p-2 transition-colors focus-within:border-[var(--accent-signal)]",
            draggingOver
              ? "border-[var(--accent-signal)] bg-[var(--accent-muted)]/30"
              : "border-[var(--border-default)]",
          )}
        >
          <input
            ref={fileInputRef}
            type="file"
            multiple
            accept="image/*,video/*,audio/*,.pdf,.md,.txt,.csv,.json,.py,.ts,.tsx,.js,.sql,.yaml,.yml,.log"
            className="hidden"
            onChange={(e) => {
              if (e.target.files?.length) {
                void appendFiles(e.target.files);
              }
              e.target.value = "";
            }}
          />

          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            disabled={isStreaming}
            aria-label="Attach screenshot or file"
            title="Attach image, PDF, or Markdown/code file (or Ctrl+V paste / drop)"
            className="inline-flex size-10 shrink-0 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)] text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)] disabled:opacity-45"
          >
            <Paperclip className="size-4" strokeWidth={1.5} />
          </button>

          <textarea
            ref={textareaRef}
            rows={1}
            value={draft}
            onChange={(e) => {
              setDraft(e.target.value);
              syncHeight(e.currentTarget);
            }}
            onKeyDown={handleKeyDown}
            onPaste={handlePaste}
            placeholder={
              isStreaming
                ? "Friday is replying — keep typing your next message..."
                : "Ask Friday, Ctrl+V a screenshot, drop PDF/code, or tap Voice..."
            }
            aria-label="Message Friday"
            className="max-h-36 min-h-[38px] min-w-0 flex-1 resize-none bg-transparent px-2 py-2 text-[14px] leading-snug text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none"
          />

          <button
            type="button"
            onClick={handleDictateClick}
            disabled={isStreaming}
            aria-label={isListening ? "Stop voice dictation" : "Dictate with microphone"}
            title={isListening ? "Stop dictation" : "Dictate into message"}
            className={cn(
              "inline-flex size-10 shrink-0 items-center justify-center rounded-lg border transition-colors duration-150 disabled:opacity-45",
              isListening
                ? "border-[var(--status-danger)]/60 bg-[var(--status-danger-bg)] text-[#fca5a5]"
                : "border-[var(--border-subtle)] bg-[var(--surface-1)] text-[var(--text-secondary)] hover:border-[var(--border-default)] hover:text-[var(--text-primary)]",
            )}
          >
            {isListening ? (
              <MicOff className="size-4 animate-pulse" strokeWidth={1.5} />
            ) : (
              <Mic className="size-4" strokeWidth={1.5} />
            )}
          </button>

          {isStreaming ? (
            <button
              type="button"
              onClick={onStopGeneration}
              aria-label="Stop generating"
              className="inline-flex h-10 shrink-0 items-center gap-1.5 rounded-lg border border-[var(--status-danger)]/50 bg-[var(--status-danger-bg)] px-3.5 text-[13px] font-medium text-[#fca5a5] transition-colors duration-150 hover:border-[var(--status-danger)]"
            >
              <Square className="size-3.5" strokeWidth={1.5} />
              <span>Stop</span>
            </button>
          ) : (
            <button
              type="submit"
              disabled={draft.trim().length === 0 && attachments.length === 0}
              aria-label="Send message to Friday"
              className="inline-flex h-10 shrink-0 items-center gap-1.5 rounded-lg bg-[var(--text-primary)] px-3.5 text-[13px] font-medium text-[var(--bg-base)] transition-colors duration-150 hover:bg-white disabled:cursor-not-allowed disabled:opacity-40"
            >
              <Send className="size-3.5" strokeWidth={1.5} />
              <span className="hidden sm:inline">Send</span>
            </button>
          )}
        </form>
      </div>
    </div>
  );
});

export function FridayChatView({
  pulse,
  onAuthRequired,
  onOpenCouncil,
  onTasksPushed,
  initialDraft = null,
  onInitialDraftConsumed,
}: FridayChatViewProps) {
  const reducedMotion = usePrefersReducedMotion();

  const [threads, setThreads] = React.useState<ChatThread[]>(() => {
    const existing = loadChatThreads();
    return existing.length > 0 ? existing : [createNewThread()];
  });
  const [activeThreadId, setActiveThreadId] = React.useState<string>(
    () => threads[0]?.id ?? "",
  );
  const [providerOverride, setProviderOverride] =
    React.useState<ChatProviderOverride>(() => loadProviderOverride());
  const [chatStatus, setChatStatus] = React.useState<ChatStatusResponse | null>(
    null,
  );
  const [lightboxMedia, setLightboxMedia] = React.useState<{
    url: string;
    name: string;
    sizeBytes?: number;
  } | null>(null);

  React.useEffect(() => {
    if (!lightboxMedia) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setLightboxMedia(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [lightboxMedia]);

  const [isStreaming, setIsStreaming] = React.useState(false);
  const [streamError, setStreamError] = React.useState<string | null>(null);
  const [isOnline, setIsOnline] = React.useState<boolean>(() =>
    typeof navigator !== "undefined" ? navigator.onLine : true,
  );

  // Context injection toggles
  const [includeMemory, setIncludeMemory] = React.useState(true);
  const [includePulse, setIncludePulse] = React.useState(true);
  const [includeGraph, setIncludeGraph] = React.useState(true);
  const [includeTasks, setIncludeTasks] = React.useState(true);

  // Panels & overlays
  const [historyOpen, setHistoryOpen] = React.useState(false);
  const [engineDrawerOpen, setEngineDrawerOpen] = React.useState(false);
  const [voiceOpen, setVoiceOpen] = React.useState(false);
  const [handsFree, setHandsFree] = React.useState(true);
  const [activeArtifact, setActiveArtifact] =
    React.useState<ArtifactPreviewSelection | null>(null);
  const [artifactDraft, setArtifactDraft] = React.useState<{ id: string; text: string } | null>(null);
  const [copiedMsgId, setCopiedMsgId] = React.useState<string | null>(null);
  const [pushedMsgId, setPushedMsgId] = React.useState<string | null>(null);
  const [cloudSyncState, setCloudSyncState] = React.useState<"synced" | "local">("local");
  const cloudHydratedRef = React.useRef(false);
  const isJsdomEnv =
    typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent);

  const abortRef = React.useRef<AbortController | null>(null);
  const bottomRef = React.useRef<HTMLDivElement>(null);
  const textareaRef = React.useRef<HTMLTextAreaElement>(null);
  const sendMessageRef = React.useRef<
    ((text: string, opts?: { fromVoice?: boolean }) => Promise<void>) | null
  >(null);

  const voice = useFridayVoice({
    onFinalTranscript: (spokenText) => {
      void sendMessageRef.current?.(spokenText, { fromVoice: true });
    },
  });

  // Track browser online/offline status for immediate fallback UX
  React.useEffect(() => {
    const onOnline = () => setIsOnline(true);
    const onOffline = () => setIsOnline(false);
    window.addEventListener("online", onOnline);
    window.addEventListener("offline", onOffline);
    return () => {
      window.removeEventListener("online", onOnline);
      window.removeEventListener("offline", onOffline);
    };
  }, []);

  // Initial VPS SQLite cloud thread merge (falls back cleanly to localStorage if offline)
  React.useEffect(() => {
    if (isJsdomEnv) return;
    let cancelled = false;
    void (async () => {
      try {
        const local = loadChatThreads().filter((t) => t.messages.length > 0);
        const res = await nexusApi.syncChatThreads(local);
        if (cancelled) return;
        if (res.threads && res.threads.length > 0) {
          setThreads((prev) => {
            const byId = new Map<string, ChatThread>();
            for (const t of res.threads) byId.set(t.id, t);
            for (const t of prev) {
              const ex = byId.get(t.id);
              if (!ex || (t.messages.length > ex.messages.length && t.updatedAt >= ex.updatedAt)) {
                byId.set(t.id, t);
              }
            }
            const merged = Array.from(byId.values()).sort((a, b) => b.updatedAt - a.updatedAt);
            return merged.length > 0 ? merged : prev;
          });
        }
        setCloudSyncState("synced");
        cloudHydratedRef.current = true;
      } catch {
        if (!cancelled) {
          setCloudSyncState("local");
          cloudHydratedRef.current = true;
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [isJsdomEnv]);

  // Persist threads safely after streaming completes (localStorage + debounced VPS SQLite sync)
  React.useEffect(() => {
    if (isStreaming) return;
    saveChatThreads(threads);
    if (isJsdomEnv || !cloudHydratedRef.current) return;
    const target = threads.find((t) => t.id === activeThreadId) ?? threads[0];
    if (!target || target.messages.length === 0) return;
    const timer = window.setTimeout(() => {
      void nexusApi
        .upsertChatThread(target)
        .then(() => setCloudSyncState("synced"))
        .catch(() => setCloudSyncState("local"));
    }, 600);
    return () => window.clearTimeout(timer);
  }, [threads, activeThreadId, isStreaming, isJsdomEnv]);

  // Fetch Friday chat engine status
  const refreshChatStatus = React.useCallback(
    async (override: ChatProviderOverride = providerOverride) => {
      try {
        const res = await nexusApi.fetchChatStatus(override);
        setChatStatus(res);
      } catch {
        // Keep UI fully usable even if status probe fails transiently
      }
    },
    [providerOverride],
  );

  React.useEffect(() => {
    void refreshChatStatus();
  }, [refreshChatStatus]);

  const activeThread = React.useMemo(
    () => threads.find((t) => t.id === activeThreadId) ?? threads[0],
    [threads, activeThreadId],
  );

  const messages = activeThread?.messages ?? [];

  // Latest previewable artifact in current thread for quick reopen button
  const latestThreadArtifact = React.useMemo<ArtifactPreviewSelection | null>(() => {
    for (let i = messages.length - 1; i >= 0; i -= 1) {
      const m = messages[i];
      if (m.role !== "assistant") continue;
      const stored = m.artifacts?.[m.artifacts.length - 1];
      if (stored) {
        return {
          ...stored,
          source: "stored",
          messageId: m.id,
          threadId: activeThread?.id,
        };
      }
      const found = extractArtifactsFromMarkdown(m.content);
      if (found.length > 0) return found[found.length - 1];
    }
    return null;
  }, [activeThread?.id, messages]);

  const handleOpenArtifact = React.useCallback(
    (artifact: ArtifactPreviewSelection, messageId?: string) => {
      if ("source" in artifact && artifact.source === "stored") {
        setActiveArtifact({
          ...artifact,
          messageId: messageId ?? artifact.messageId,
          threadId: artifact.threadId ?? activeThreadId,
        });
        return;
      }
      setActiveArtifact(artifact);
    },
    [activeThreadId],
  );

  const handleRequestArtifactRevision = React.useCallback((artifact: StoredArtifactPreview) => {
    setArtifactDraft({
      id: makeMessageId(),
      text: `Please revise "${artifact.filename}" (artifact ID: ${artifact.id}). Preserve its current purpose and content unless I ask to change them. Changes requested: `,
    });
    setActiveArtifact(null);
  }, []);

  // Instant scroll during active streaming; smooth scroll when new complete message mounts
  React.useEffect(() => {
    const el = bottomRef.current;
    if (el && typeof el.scrollIntoView === "function") {
      el.scrollIntoView({
        behavior: reducedMotion || isStreaming ? "auto" : "smooth",
        block: "end",
      });
    }
  }, [messages.length, isStreaming, reducedMotion]);

  const updateThreadMessages = React.useCallback(
    (
      threadId: string,
      updater: (prev: ChatMessageRecord[]) => ChatMessageRecord[],
      nextTitle?: string,
    ) => {
      setThreads((prev) =>
        prev.map((thread) =>
          thread.id === threadId
            ? {
                ...thread,
                title: nextTitle ?? thread.title,
                updatedAt: Date.now(),
                messages: updater(thread.messages),
              }
            : thread,
        ),
      );
    },
    [],
  );

  const handleArtifactCreated = React.useCallback(
    (artifact: ChatArtifactMeta, source: StoredArtifactPreview) => {
      const targetThreadId = source.threadId ?? activeThreadId;
      if (!source.messageId || !targetThreadId) return;
      updateThreadMessages(targetThreadId, (prev) =>
        prev.map((message) => {
          if (message.id !== source.messageId) return message;
          const current = message.artifacts ?? [];
          return current.some((item) => item.id === artifact.id)
            ? message
            : { ...message, artifacts: [...current, artifact] };
        }),
      );
    },
    [activeThreadId, updateThreadMessages],
  );

  const handleConvertedArtifact = React.useCallback(
    (record: ArtifactRecord, source: StoredArtifactPreview) => {
      const artifact = toChatArtifactMeta(record);
      handleArtifactCreated(artifact, source);
      setActiveArtifact({
        ...artifact,
        source: "stored",
        messageId: source.messageId,
        threadId: source.threadId ?? activeThreadId,
      });
    },
    [activeThreadId, handleArtifactCreated],
  );

  const handleStopGeneration = React.useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    setIsStreaming(false);
  }, []);

  const handleSendMessage = React.useCallback(
    async (
      rawText: string,
      opts?: {
        fromVoice?: boolean;
        replaceLastAssistant?: boolean;
        attachments?: DraftAttachment[];
      },
    ) => {
      const trimmed = rawText.trim();
      const outgoingAtts = opts?.attachments ?? [];
      if ((!trimmed && outgoingAtts.length === 0) || isStreaming || !activeThread) return;

      const threadId = activeThread.id;
      setStreamError(null);
      voice.stopSpeaking();

      const baseHistory = opts?.replaceLastAssistant
        ? activeThread.messages.slice(
            0,
            activeThread.messages[activeThread.messages.length - 1]?.role ===
              "assistant"
              ? -1
              : undefined,
          )
        : activeThread.messages;

      const attMetas: ChatAttachmentMeta[] | undefined =
        outgoingAtts.length > 0
          ? outgoingAtts.map((a) => ({
              id: a.id,
              name: a.name,
              mimeType: a.mimeType,
              sizeBytes: a.sizeBytes,
              previewUrl:
                a.previewUrl && a.previewUrl.length <= 450_000
                  ? a.previewUrl
                  : undefined,
            }))
          : undefined;

      const apiAttachments: ChatAttachmentPayload[] | undefined =
        outgoingAtts.length > 0
          ? outgoingAtts.map((a) => ({
              name: a.name,
              mime_type: a.mimeType,
              data_base64: a.dataBase64,
              text_content: a.textContent,
            }))
          : undefined;

      const displayPrompt =
        trimmed || `Inspect attached ${outgoingAtts.map((a) => a.name).join(", ")}`;

      const userMsg: ChatMessageRecord | null = opts?.replaceLastAssistant
        ? null
        : {
            id: makeMessageId(),
            role: "user",
            content: displayPrompt,
            attachments: attMetas,
            createdAt: Date.now(),
            status: "done",
          };

      const assistantId = makeMessageId();
      const assistantPlaceholder: ChatMessageRecord = {
        id: assistantId,
        role: "assistant",
        content: "",
        createdAt: Date.now(),
        status: "streaming",
      };

      const nextTitle =
        activeThread.messages.length === 0
          ? deriveThreadTitle(displayPrompt)
          : undefined;

      updateThreadMessages(
        threadId,
        () =>
          userMsg
            ? [...baseHistory, userMsg, assistantPlaceholder]
            : [...baseHistory, assistantPlaceholder],
        nextTitle,
      );

      const apiMessages = (userMsg ? [...baseHistory, userMsg] : baseHistory)
        .filter((m) => m.content.trim().length > 0)
        .slice(-24)
        .map((m) => ({
          role: m.role,
          content: m.content.slice(0, 24000),
        }));

      const controller = new AbortController();
      abortRef.current = controller;
      setIsStreaming(true);

      const shouldAutoSpeak = (voiceOpen || Boolean(opts?.fromVoice)) && voice.autoSpeak;
      if (shouldAutoSpeak) {
        voice.stopSpeaking();
      }

      let accumulated = "";
      let rafId: number | null = null;
      const cancelPendingFlush = () => {
        if (rafId !== null && typeof window !== "undefined") {
          window.cancelAnimationFrame(rafId);
          rafId = null;
        }
      };
      const scheduleDeltaFlush = () => {
        if (
          typeof window === "undefined" ||
          typeof window.requestAnimationFrame !== "function"
        ) {
          const snapshot = accumulated;
          updateThreadMessages(threadId, (prev) =>
            prev.map((m) =>
              m.id === assistantId ? { ...m, content: snapshot } : m,
            ),
          );
          return;
        }
        if (rafId !== null) return;
        rafId = window.requestAnimationFrame(() => {
          rafId = null;
          const snapshot = accumulated;
          updateThreadMessages(threadId, (prev) =>
            prev.map((m) =>
              m.id === assistantId ? { ...m, content: snapshot } : m,
            ),
          );
        });
      };

      const finishVoiceCallback = () => {
        if (voiceOpen && handsFree && voice.sttSupported) {
          void voice.startListening();
        }
      };

      let currentTurnId: string | undefined;
      try {
        await nexusApi.streamChat(
          {
            messages: apiMessages,
            attachments: apiAttachments,
            include_memory: includeMemory,
            include_pulse: includePulse,
            include_graph: includeGraph,
            include_tasks: includeTasks,
            voice_mode: voiceOpen || Boolean(opts?.fromVoice),
            session_id: `aoi-${threadId.slice(0, 24)}`,
            model: providerOverride.model.trim() || undefined,
          },
          (event) => {
            if (event.type === "meta") {
              currentTurnId = event.data.turn_id;
              updateThreadMessages(threadId, (prev) =>
                prev.map((m) =>
                  m.id === assistantId
                    ? {
                        ...m,
                        engine: event.data.engine,
                        model: event.data.model,
                        fallback: event.data.fallback,
                        providerError: event.data.provider_error ?? null,
                        recallCount: event.data.recall_count,
                        latencyMs: event.data.latency_ms,
                      }
                    : m,
                ),
              );
            } else if (event.type === "artifact") {
              const record = event.data.artifact;
              if (
                !currentTurnId ||
                event.data.turn_id !== currentTurnId ||
                record.turn_id !== currentTurnId
              ) {
                return;
              }
              const artifact = toChatArtifactMeta(record);
              updateThreadMessages(threadId, (prev) =>
                prev.map((message) => {
                  if (message.id !== assistantId) return message;
                  const current = message.artifacts ?? [];
                  return current.some((item) => item.id === artifact.id)
                    ? message
                    : { ...message, artifacts: [...current, artifact] };
                }),
              );
            } else if (event.type === "delta") {
              accumulated += event.data.text;
              scheduleDeltaFlush();
            } else if (event.type === "done") {
              cancelPendingFlush();
              const finalContent = event.data.full_text || accumulated;
              accumulated = finalContent;
              updateThreadMessages(threadId, (prev) =>
                prev.map((m) =>
                  m.id === assistantId
                    ? {
                        ...m,
                        content: finalContent,
                        engine: event.data.engine,
                        model: event.data.model,
                        fallback: event.data.fallback,
                        latencyMs: event.data.latency_ms,
                        status: "done",
                      }
                    : m,
                ),
              );

              if (event.data.mutated) {
                onTasksPushed?.();
              }

              // Auto-open live preview if response includes an interactive HTML/SVG artifact
              const artifacts = extractArtifactsFromMarkdown(finalContent);
              const htmlOrSvg = artifacts.find(
                (a) => a.kind === "html" || a.kind === "svg",
              );
              if (htmlOrSvg && !voiceOpen) {
                setActiveArtifact(htmlOrSvg);
              }

              // Single consistent voice synthesis per reply to keep voice identity & tone steady
              if (shouldAutoSpeak) {
                voice.speak(finalContent, finishVoiceCallback);
              }
            }
          },
          {
            signal: controller.signal,
            providerOverride,
          },
        );
      } catch (error) {
        cancelPendingFlush();
        const isAbort =
          error instanceof DOMException && error.name === "AbortError";
        if (isAbort) {
          updateThreadMessages(threadId, (prev) =>
            prev.map((m) =>
              m.id === assistantId
                ? {
                    ...m,
                    content:
                      accumulated ||
                      "Response stopped before completion. Click Regenerate to retry.",
                    status: "interrupted",
                  }
                : m,
            ),
          );
        } else if (error instanceof ApiAuthError) {
          updateThreadMessages(threadId, (prev) =>
            prev.filter((m) => m.id !== assistantId),
          );
          onAuthRequired();
        } else {
          const msg =
            error instanceof Error
              ? error.message
              : "Connection to Friday bridge was interrupted.";
          setStreamError(msg);
          updateThreadMessages(threadId, (prev) =>
            prev.map((m) =>
              m.id === assistantId
                ? {
                    ...m,
                    content:
                      accumulated ||
                      `Unable to complete response (${msg}). Your message is preserved — click Retry below or open Engine Settings.`,
                    status: "error",
                  }
                : m,
            ),
          );
        }
      } finally {
        cancelPendingFlush();
        abortRef.current = null;
        setIsStreaming(false);
      }
    },
    [
      activeThread,
      handsFree,
      includeGraph,
      includeMemory,
      includePulse,
      includeTasks,
      isStreaming,
      onAuthRequired,
      providerOverride,
      updateThreadMessages,
      voice,
      voiceOpen,
    ],
  );

  React.useEffect(() => {
    sendMessageRef.current = handleSendMessage;
  }, [handleSendMessage]);

  const handleRegenerate = React.useCallback(() => {
    const lastUser = [...messages].reverse().find((m) => m.role === "user");
    if (!lastUser) return;
    void handleSendMessage(lastUser.content, { replaceLastAssistant: true });
  }, [handleSendMessage, messages]);

  const handleCreateThread = () => {
    handleStopGeneration();
    const fresh = createNewThread();
    setThreads((prev) => [fresh, ...prev]);
    setActiveThreadId(fresh.id);
    setActiveArtifact(null);
    setHistoryOpen(false);
    textareaRef.current?.focus();
  };

  const handleDeleteThread = (threadId: string) => {
    if (!isJsdomEnv) {
      void nexusApi.deleteChatThread(threadId).catch(() => {});
    }
    setThreads((prev) => {
      const remaining = prev.filter((t) => t.id !== threadId);
      if (remaining.length === 0) {
        const fresh = createNewThread();
        setActiveThreadId(fresh.id);
        return [fresh];
      }
      if (activeThreadId === threadId) {
        setActiveThreadId(remaining[0].id);
      }
      return remaining;
    });
  };

  const handleCopyMessage = React.useCallback(async (msg: ChatMessageRecord) => {
    try {
      await navigator.clipboard.writeText(msg.content);
      setCopiedMsgId(msg.id);
      window.setTimeout(() => setCopiedMsgId(null), 1600);
    } catch {
      // ignore clipboard errors
    }
  }, []);

  const handlePushMessageToPocketDock = React.useCallback(
    async (msg: ChatMessageRecord) => {
      const firstLine = stripEmojis(msg.content)
        .split("\n")
        .map((l) => l.replace(/^[-*#\d.\s]+/, "").trim())
        .find((l) => l.length > 4);
      const title = (firstLine || "Follow up with Friday").slice(0, 110);
      const now = Date.now();
      try {
        await nexusApi.pushPocketDockTasks([
          {
            id: makeMessageId(),
            title,
            notes: stripEmojis(msg.content).slice(0, 280),
            statusName: "TODO",
            priorityWeight: 2,
            dueAt: null,
            serializedTags: '["friday"]',
            sourcePocketItemId: null,
            createdAt: now,
            updatedAt: now,
            completedAt: null,
          },
        ]);
        setPushedMsgId(msg.id);
        onTasksPushed?.();
        window.setTimeout(() => setPushedMsgId(null), 1800);
      } catch (err) {
        if (err instanceof ApiAuthError) {
          onAuthRequired();
        } else {
          setStreamError(
            err instanceof Error ? err.message : "Failed to push to PocketDock",
          );
        }
      }
    },
    [onAuthRequired, onTasksPushed],
  );

  const handleExportActiveThread = () => {
    if (!activeThread) return;
    const md = exportThreadAsMarkdown(activeThread);
    const blob = new Blob([md], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `friday-chat-${activeThread.id.slice(0, 8)}.md`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  };

  const handleResetAllThreads = () => {
    handleStopGeneration();
    if (!isJsdomEnv) {
      for (const th of threads) {
        void nexusApi.deleteChatThread(th.id).catch(() => {});
      }
    }
    clearChatThreadsStorage();
    const fresh = createNewThread();
    setThreads([fresh]);
    setActiveThreadId(fresh.id);
    setActiveArtifact(null);
  };

  const handleSaveProvider = async (next: ChatProviderOverride) => {
    setProviderOverride(next);
    saveProviderOverride(next);
    await refreshChatStatus(next);
  };

  const handleToggleMemory = React.useCallback(
    () => setIncludeMemory((p) => !p),
    [],
  );
  const handleTogglePulse = React.useCallback(
    () => setIncludePulse((p) => !p),
    [],
  );
  const handleToggleGraph = React.useCallback(
    () => setIncludeGraph((p) => !p),
    [],
  );
  const handleToggleTasks = React.useCallback(
    () => setIncludeTasks((p) => !p),
    [],
  );
  const handleOpenEngineDrawer = React.useCallback(
    () => setEngineDrawerOpen(true),
    [],
  );
  const handleComposerSend = React.useCallback(
    (text: string, attachments?: DraftAttachment[]) => {
      void handleSendMessage(text, { attachments });
    },
    [handleSendMessage],
  );
  const handleToggleDictation = React.useCallback(
    (appendText: (transcript: string) => void) => {
      if (voice.isListening) {
        voice.stopListening();
      } else {
        void voice.startListening(appendText);
      }
    },
    [voice],
  );

  const mood = parseMoodDisplay(pulse?.mood ?? null);
  const engineLabel =
    chatStatus?.active_engine === "remote_llm"
      ? "Live LLM"
      : chatStatus?.active_engine === "openclaw_gateway"
        ? "Friday Live"
        : chatStatus?.active_engine === "ollama"
          ? "Ollama"
          : "Local Brain";

  const activeModelTitle =
    providerOverride.model.trim() ||
    chatStatus?.engines.remote_llm?.models?.[0] ||
    chatStatus?.engines.ollama?.models?.[0] ||
    (chatStatus?.active_engine === "openclaw_gateway"
      ? "openclaw-friday"
      : "deepseek-v4.1-flash:fast");

  const lastUserMsg =
    [...messages].reverse().find((m) => m.role === "user")?.content ?? "";
  const lastAssistantMsg =
    [...messages].reverse().find((m) => m.role === "assistant")?.content ?? "";

  return (
    <div className="relative flex h-full min-h-0 w-full flex-1 overflow-hidden bg-[var(--bg-base)] text-[var(--text-primary)]">
      {/* Collapsible Thread History Sidebar */}
      {historyOpen && (
        <motion.aside
          initial={reducedMotion ? false : { x: -16, opacity: 0 }}
          animate={{ x: 0, opacity: 1 }}
          transition={{ duration: 0.16, ease: "easeOut" }}
          aria-label="Conversation history"
          className="fixed inset-y-0 left-0 z-40 flex w-64 flex-col border-r border-[var(--border-subtle)] bg-[var(--surface-1)] md:static md:z-auto"
        >
          <div className="flex h-12 shrink-0 items-center justify-between border-b border-[var(--border-subtle)] px-3">
            <div className="flex items-center gap-1.5">
              <span className="text-xs font-medium text-[var(--text-secondary)]">
                Conversations ({threads.length})
              </span>
              <span
                title={
                  cloudSyncState === "synced"
                    ? "Synced to VPS SQLite (cross-device)"
                    : "Using browser localStorage offline fallback"
                }
                className={cn(
                  "rounded px-1.5 py-0.5 font-mono text-[9.5px]",
                  cloudSyncState === "synced"
                    ? "bg-[var(--status-success-bg)] text-[#86efac]"
                    : "bg-[var(--surface-2)] text-[var(--text-muted)]",
                )}
              >
                {cloudSyncState === "synced" ? "Cloud" : "Local"}
              </span>
            </div>
            <div className="flex items-center gap-1">
              <button
                type="button"
                onClick={handleCreateThread}
                aria-label="New conversation"
                className="inline-flex size-7 items-center justify-center rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              >
                <MessageSquarePlus className="size-3.5" strokeWidth={1.5} />
              </button>
              <button
                type="button"
                onClick={() => setHistoryOpen(false)}
                aria-label="Close history"
                className="inline-flex size-7 items-center justify-center rounded-md text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              >
                <X className="size-3.5" strokeWidth={1.5} />
              </button>
            </div>
          </div>

          <ScrollArea className="min-h-0 flex-1">
            <ul className="space-y-1 p-2">
              {threads.map((thread) => {
                const isCurrent = thread.id === activeThread?.id;
                return (
                  <li
                    key={thread.id}
                    className={cn(
                      "group flex items-center gap-1 rounded-lg px-2.5 py-2 text-[13px] transition-colors duration-150",
                      isCurrent
                        ? "bg-[var(--surface-3)] text-[var(--text-primary)]"
                        : "text-[var(--text-secondary)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]",
                    )}
                  >
                    <button
                      type="button"
                      onClick={() => {
                        setActiveThreadId(thread.id);
                        setHistoryOpen(false);
                      }}
                      className="min-w-0 flex-1 truncate text-left"
                    >
                      {thread.title}
                    </button>
                    <button
                      type="button"
                      onClick={() => handleDeleteThread(thread.id)}
                      aria-label={`Delete ${thread.title}`}
                      className="inline-flex size-6 shrink-0 items-center justify-center rounded text-[var(--text-muted)] opacity-0 transition-opacity group-hover:opacity-100 hover:text-[#f87171]"
                    >
                      <Trash2 className="size-3.5" strokeWidth={1.5} />
                    </button>
                  </li>
                );
              })}
            </ul>
          </ScrollArea>
        </motion.aside>
      )}

      {/* Main Chat Column */}
      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        {/* Main Room Sub-Header */}
        <header className="flex h-12 shrink-0 items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[var(--surface-1)]/60 px-3 sm:px-5">
          <div className="flex min-w-0 items-center gap-2">
            <button
              type="button"
              onClick={() => setHistoryOpen((prev) => !prev)}
              aria-label="Toggle conversation history"
              aria-expanded={historyOpen}
              className="inline-flex size-8 shrink-0 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
            >
              <History className="size-4" strokeWidth={1.5} />
            </button>

            <button
              type="button"
              onClick={handleCreateThread}
              className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2.5 text-xs font-medium text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
            >
              <MessageSquarePlus className="size-3.5" strokeWidth={1.5} />
              <span className="hidden sm:inline">New Chat</span>
            </button>

            <span className="hidden h-4 w-px bg-[var(--border-subtle)] md:block" />

            <div className="hidden min-w-0 items-center gap-2 md:flex">
              <span className="truncate text-[13px] font-medium text-[var(--text-primary)]">
                Friday
              </span>
              <span className="truncate text-xs text-[var(--text-secondary)]">
                · {mood.title}
              </span>
              <span
                title={`Active AI: ${activeModelTitle} (${engineLabel}) · Active Voice: ${voice.activeVoiceLabel} [${voice.ttsBackend.toUpperCase()}]${voice.openclawSynced ? " · Synced with OpenClaw" : ""}`}
                className="inline-flex max-w-[260px] items-center gap-1.5 truncate rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2 py-0.5 text-[11px] text-[var(--text-secondary)]"
              >
                <span className="font-mono text-[10px] text-[var(--accent-soft)]">
                  ACTIVE
                </span>
                <span className="truncate font-mono text-[var(--text-primary)]">
                  {activeModelTitle}
                </span>
                <span className="text-[var(--text-muted)]">·</span>
                <span className="truncate text-[var(--text-secondary)]">
                  {voice.activeVoiceLabel}
                </span>
              </span>
            </div>
          </div>

          <div className="flex shrink-0 items-center gap-2">
            {latestThreadArtifact && !activeArtifact && (
              <button
                type="button"
                onClick={() => handleOpenArtifact(latestThreadArtifact)}
                className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--accent-signal)]/40 bg-[var(--accent-muted)] px-2.5 text-xs font-medium text-[var(--accent-soft)] transition-colors duration-150 hover:border-[var(--accent-signal)] hover:text-white"
              >
                <Eye className="size-3.5" strokeWidth={1.5} />
                <span className="hidden sm:inline">Preview Canvas</span>
              </button>
            )}

            <select
              aria-label="Select AI model"
              value={providerOverride.model}
              onChange={(e) => {
                const next: ChatProviderOverride = {
                  ...providerOverride,
                  model: e.target.value,
                };
                void handleSaveProvider(next);
                void nexusApi.savePreferences({ ai_model: next.model }).catch(() => {});
              }}
              className="hidden h-8 max-w-[168px] rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2 text-xs text-[var(--text-secondary)] focus:border-[var(--accent-signal)] focus:outline-none sm:block"
            >
              <option value="">Auto (Ariaseta Fast)</option>
              <option value="deepseek-v4.1-flash:fast">DeepSeek V4.1 Flash Fast</option>
              <option value="deepseek-v4.1-flash-1017">DeepSeek V4.1 Flash 1017</option>
              <option value="deepseek-v4-flash">DeepSeek V4 Flash</option>
              <option value="deepseek-flash">DeepSeek Flash</option>
              {providerOverride.model &&
                ![
                  "deepseek-v4.1-flash:fast",
                  "deepseek-v4.1-flash-1017",
                  "deepseek-v4-flash",
                  "deepseek-flash",
                ].includes(providerOverride.model) && (
                  <option value={providerOverride.model}>
                    {providerOverride.model}
                  </option>
                )}
            </select>

            <button
              type="button"
              onClick={() => setEngineDrawerOpen(true)}
              aria-label="Open Friday engine and fallback settings"
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2.5 text-xs font-medium text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
            >
              <span
                aria-hidden="true"
                className={cn(
                  "size-1.5 rounded-full",
                  chatStatus?.active_engine === "remote_llm" ||
                    chatStatus?.active_engine === "openclaw_gateway"
                    ? "bg-[var(--status-success)] motion-safe:animate-pulse"
                    : chatStatus?.active_engine === "ollama"
                      ? "bg-[var(--accent-signal)]"
                      : "bg-[var(--status-warning)]",
                )}
              />
              <span>{engineLabel}</span>
              <Sliders className="size-3 text-[var(--text-muted)]" strokeWidth={1.5} />
            </button>

            <button
              type="button"
              onClick={() => setVoiceOpen(true)}
              aria-label="Start Friday live voice mode"
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--accent-signal)]/50 bg-[var(--accent-muted)] px-3 text-xs font-medium text-[var(--text-primary)] transition-colors duration-150 hover:border-[var(--accent-signal)]"
            >
              <AudioLines className="size-3.5 text-[var(--accent-soft)]" strokeWidth={1.5} />
              <span>Voice</span>
            </button>
          </div>
        </header>

        {/* Offline Banner */}
        {!isOnline && (
          <div
            role="status"
            className="flex shrink-0 items-center justify-between gap-2 border-b border-[var(--status-warning)]/30 bg-[var(--status-warning-bg)] px-4 py-2 text-xs text-[#fde047]"
          >
            <span className="flex items-center gap-2">
              <WifiOff className="size-3.5 shrink-0" strokeWidth={1.5} />
              Browser appears offline. Local Friday Brain fallback remains ready on localhost.
            </span>
          </div>
        )}

        {/* Messages Viewport — comfortable balanced width */}
        <ScrollArea className="min-h-0 flex-1">
          <div className="mx-auto flex w-full max-w-5xl flex-col gap-6 px-4 py-6 sm:px-6">
            {messages.length === 0 ? (
              <motion.div
                initial={reducedMotion ? false : { opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.28, ease: "easeOut" }}
                className="flex flex-col items-center py-6 text-center sm:py-10"
              >
                <div className="mb-4">
                  <OrbComposing
                    size={112}
                    surface="dark"
                    showCaption={false}
                    speed={0.75}
                    caption="Friday"
                  />
                </div>

                <h1 className="heading-page text-[var(--text-primary)]">
                  Friday is listening, Bleu.
                </h1>
                <p className="mt-2 max-w-lg text-[13.5px] leading-relaxed text-[var(--text-secondary)]">
                  Direct neural channel loaded with your SOUL, FTS5 memory,
                  causal graph, and live preview canvas. Speak hands-free or
                  type a command below.
                </p>

                <div className="mt-6 grid w-full grid-cols-1 gap-3 text-left sm:grid-cols-2 lg:grid-cols-4">
                  {STARTER_PROMPTS.map((item) => (
                    <button
                      key={item.title}
                      type="button"
                      onClick={() => void handleSendMessage(item.prompt)}
                      className="surface-card group flex flex-col gap-1 p-3.5 text-left transition-[border-color,transform] duration-200 hover:-translate-y-0.5 hover:border-[var(--border-default)]"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[13px] font-medium text-[var(--text-primary)]">
                          {item.title}
                        </span>
                        <Sparkles
                          className="size-3.5 text-[var(--text-muted)] transition-colors group-hover:text-[var(--accent-soft)]"
                          strokeWidth={1.5}
                        />
                      </div>
                      <span className="text-xs text-[var(--text-secondary)]">
                        {item.subtitle}
                      </span>
                    </button>
                  ))}
                </div>
              </motion.div>
            ) : (
              messages.map((msg, idx) => (
                <ChatMessageRow
                  key={msg.id}
                  msg={msg}
                  isLast={idx === messages.length - 1}
                  isCopied={copiedMsgId === msg.id}
                  isPushed={pushedMsgId === msg.id}
                  reducedMotion={reducedMotion}
                  ttsSupported={voice.ttsSupported}
                  isSpeaking={voice.isSpeaking}
                  onCopy={handleCopyMessage}
                  onSpeak={voice.speak}
                  onStopSpeaking={voice.stopSpeaking}
                  onRegenerate={handleRegenerate}
                  onPushToPocketDock={handlePushMessageToPocketDock}
                  onOpenArtifact={handleOpenArtifact}
                  onOpenLightbox={setLightboxMedia}
                  onOpenCouncil={onOpenCouncil}
                />
              ))
            )}
            <div ref={bottomRef} />
          </div>
        </ScrollArea>

        {/* Composer — isolated draft state prevents typing lag across chat history */}
        <ChatComposer
          textareaRef={textareaRef}
          initialDraft={artifactDraft ?? initialDraft}
          onInitialDraftConsumed={() => {
            if (artifactDraft) {
              setArtifactDraft(null);
            } else {
              onInitialDraftConsumed?.();
            }
          }}
          isStreaming={isStreaming}
          streamError={streamError}
          isListening={voice.isListening}
          includeMemory={includeMemory}
          includePulse={includePulse}
          includeGraph={includeGraph}
          includeTasks={includeTasks}
          onToggleMemory={handleToggleMemory}
          onTogglePulse={handleTogglePulse}
          onToggleGraph={handleToggleGraph}
          onToggleTasks={handleToggleTasks}
          onSendMessage={handleComposerSend}
          onStopGeneration={handleStopGeneration}
          onRegenerate={handleRegenerate}
          onOpenEngineDrawer={handleOpenEngineDrawer}
          onOpenLightbox={setLightboxMedia}
          onToggleDictation={handleToggleDictation}
        />
      </div>

      {/* Live Split-Screen Artifact Preview Canvas */}
      <ArtifactPreviewDrawer
        artifact={activeArtifact}
        onClose={() => setActiveArtifact(null)}
        onRequestRevision={handleRequestArtifactRevision}
        onArtifactCreated={handleConvertedArtifact}
      />

      {/* Full-Screen GPT-Style Voice Session Overlay */}
      <VoiceSessionOverlay
        open={voiceOpen}
        voice={voice}
        isStreaming={isStreaming}
        handsFree={handsFree}
        onToggleHandsFree={() => setHandsFree((p) => !p)}
        lastUserText={lastUserMsg}
        lastAssistantText={lastAssistantMsg}
        moodTitle={mood.title}
        engineLabel={engineLabel}
        onSendMessage={(text) => void handleSendMessage(text, { fromVoice: true })}
        onStopGeneration={handleStopGeneration}
        onClose={() => setVoiceOpen(false)}
      />

      {/* Engine, Failover & Backup Drawer */}
      <EngineSettingsDrawer
        open={engineDrawerOpen}
        status={chatStatus}
        providerOverride={providerOverride}
        sttSupported={voice.sttSupported}
        ttsSupported={voice.ttsSupported}
        voice={voice}
        onSaveProvider={handleSaveProvider}
        onExportActiveThread={handleExportActiveThread}
        onResetAllThreads={handleResetAllThreads}
        onRefreshStatus={() => void refreshChatStatus()}
        onClose={() => setEngineDrawerOpen(false)}
      />
      {/* Full-Screen Media Lightbox */}
      {lightboxMedia && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label={`Preview ${lightboxMedia.name}`}
          onClick={() => setLightboxMedia(null)}
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/85 p-4 backdrop-blur-sm"
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="relative flex max-h-[90vh] max-w-[92vw] flex-col overflow-hidden rounded-2xl border border-white/15 bg-[#0e0e12] shadow-2xl"
          >
            <div className="flex items-center justify-between gap-3 border-b border-white/10 px-4 py-2.5 text-xs">
              <div className="min-w-0">
                <span className="truncate font-mono text-[var(--text-primary)]">
                  {lightboxMedia.name}
                </span>
                {typeof lightboxMedia.sizeBytes === "number" && (
                  <span className="ml-2 font-mono text-[10px] text-[var(--text-muted)]">
                    {Math.max(1, Math.round(lightboxMedia.sizeBytes / 1024))} KB
                  </span>
                )}
              </div>
              <div className="flex items-center gap-2">
                <a
                  href={lightboxMedia.url}
                  download={lightboxMedia.name}
                  className="rounded-md border border-white/15 bg-white/5 px-2.5 py-1 text-[11px] font-medium text-[var(--text-primary)] hover:bg-white/10"
                >
                  Download
                </a>
                <button
                  type="button"
                  onClick={() => setLightboxMedia(null)}
                  aria-label="Close media preview"
                  className="inline-flex size-7 items-center justify-center rounded-md border border-white/15 bg-white/5 text-[var(--text-secondary)] hover:text-white"
                >
                  <X className="size-3.5" />
                </button>
              </div>
            </div>
            <div className="flex min-h-0 flex-1 items-center justify-center overflow-auto bg-[#09090b] p-3">
              <img
                src={lightboxMedia.url}
                alt={lightboxMedia.name}
                className="max-h-[78vh] max-w-[86vw] rounded-lg object-contain"
              />
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default FridayChatView;
