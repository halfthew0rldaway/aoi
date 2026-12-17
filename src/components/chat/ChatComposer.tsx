import * as React from "react";
import {
  AlertTriangle,
  Brain,
  FileText,
  Mic,
  MicOff,
  Paperclip,
  Send,
  Sparkles,
  Square,
  X,
  Zap,
} from "lucide-react";

import { cn } from "@/lib/utils";
import type { ChatContextSelection, ChatDraft } from "@/types/nexus";

function makeMessageId(): string {
  return typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
    ? crypto.randomUUID()
    : `msg-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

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

export interface ChatComposerProps {
  textareaRef: React.RefObject<HTMLTextAreaElement | null>;
  initialDraft: ChatDraft | null;
  onInitialDraftConsumed?: () => void;
  isStreaming: boolean;
  streamError: string | null;
  isListening: boolean;
  responseMode?: "simple" | "auto" | "thinking";
  onChangeResponseMode?: (mode: "simple" | "auto" | "thinking") => void;
  includeMemory: boolean;
  includePulse: boolean;
  includeGraph: boolean;
  includeTasks: boolean;
  onToggleMemory: () => void;
  onTogglePulse: () => void;
  onToggleGraph: () => void;
  onToggleTasks: () => void;
  onSendMessage: (text: string, attachments?: DraftAttachment[], context?: ChatContextSelection) => void;
  onStopGeneration: () => void;
  onRegenerate: () => void;
  onOpenEngineDrawer: () => void;
  onOpenLightbox?: (media: { url: string; name: string; sizeBytes?: number }) => void;
  onToggleDictation: (appendText: (transcript: string) => void) => void;
}

export const ChatComposer = React.memo(function ChatComposer({
  textareaRef,
  initialDraft,
  onInitialDraftConsumed,
  isStreaming,
  streamError,
  isListening,
  responseMode = "auto",
  onChangeResponseMode,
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
  const [context, setContext] = React.useState<ChatContextSelection>();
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
    setContext(initialDraft.context);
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
    onSendMessage(trimmed, outgoingAtts, context);
    setContext(undefined);
    window.requestAnimationFrame(() => {
      textareaRef.current?.focus({ preventScroll: true });
    });
  }, [attachments, context, draft, isStreaming, onSendMessage, textareaRef]);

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
                className="font-medium underline underline-offset-2 hover:text-[var(--text-primary)]"
              >
                Retry
              </button>
              <button
                type="button"
                onClick={onOpenEngineDrawer}
                className="font-medium underline underline-offset-2 hover:text-[var(--text-primary)]"
              >
                Engine Settings
              </button>
            </div>
          </div>
        )}

        {context && (
          <div className="flex w-fit max-w-full items-center gap-2 rounded-md border border-[var(--border-default)] px-2 py-1 text-xs">
            <span className="truncate">{context.label}</span>
            <button type="button" aria-label="Remove selected context" onClick={() => setContext(undefined)}>
              <X className="size-3.5" />
            </button>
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
                "inline-flex h-7 items-center gap-1.5 rounded-md border px-2.5 text-[11px] font-medium transition-colors duration-150",
                pill.active
                  ? "border-[var(--border-default)] bg-[var(--surface-2)] text-[var(--text-primary)] hover:border-[var(--border-strong)]"
                  : "border-transparent bg-transparent text-[var(--text-muted)] hover:border-[var(--border-subtle)] hover:bg-[var(--surface-1)] hover:text-[var(--text-secondary)]",
              )}
            >
              <span
                aria-hidden="true"
                className={cn(
                  "size-1.5 rounded-full transition-colors",
                  pill.active ? "bg-[var(--accent-signal)]" : "bg-[var(--text-muted)]/40",
                )}
              />
              <span>{pill.label}</span>
            </button>
          ))}
        </div>

        {attachments.length > 0 && (
          <div className="flex flex-wrap items-end gap-2">
            {attachments.map((att) =>
              att.previewUrl && att.mimeType.startsWith("image/") ? (
                <div
                  key={att.id}
                  className="group relative overflow-hidden rounded-xl border border-[var(--border-default)] bg-[var(--bg-base)] shadow-sm"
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
                    className="absolute top-1 right-1 inline-flex size-5 items-center justify-center rounded-full bg-[var(--overlay-backdrop)] text-white/90 transition-colors hover:bg-[var(--status-danger)] hover:text-[var(--text-primary)]"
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
                    className="absolute top-1 right-1 inline-flex size-5 items-center justify-center rounded-full bg-[var(--overlay-backdrop)] text-white/90 hover:bg-[var(--status-danger)]"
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

        <div className="relative">
          {/* Top Composer Strip: Simple/Auto/Thinking Mode Pill (Left) + Fanned Quick-Action Tabs (Right) */}
          <div className="pointer-events-none flex items-end justify-between gap-2 px-1 sm:px-3">
            {onChangeResponseMode ? (
              <div
                role="group"
                aria-label="Friday response depth mode"
                className="pointer-events-auto -mb-1 inline-flex items-center gap-0.5 rounded-t-lg border border-b-0 border-[var(--border-subtle)] bg-[var(--surface-1)] p-0.5 font-mono text-[10px]"
              >
                {(
                  [
                    {
                      id: "simple" as const,
                      label: "Simple",
                      icon: Zap,
                      title: "Simple / Fast — jawaban singkat, cepat, langsung ke inti",
                      activeCls: "bg-[var(--accent-muted)] text-[var(--accent-soft)] border-[var(--accent-signal)]/40",
                    },
                    {
                      id: "auto" as const,
                      label: "Auto",
                      icon: Sparkles,
                      title: "Auto — menyesuaikan kedalaman jawaban dengan pertanyaan",
                      activeCls: "bg-[var(--surface-3)] text-[var(--text-primary)] border-[var(--border-default)]",
                    },
                    {
                      id: "thinking" as const,
                      label: "Thinking",
                      icon: Brain,
                      title: "Complex / Thinking — analisis mendalam multi-paragraf + cross-check sumber",
                      activeCls: "bg-[var(--editorial-warm-soft)] text-[var(--editorial-warm)] border-[var(--editorial-warm)]/45",
                    },
                  ]
                ).map((opt) => {
                  const Icon = opt.icon;
                  const active = responseMode === opt.id;
                  return (
                    <button
                      key={opt.id}
                      type="button"
                      disabled={isStreaming}
                      title={opt.title}
                      onClick={() => onChangeResponseMode(opt.id)}
                      className={cn(
                        "inline-flex items-center gap-1 rounded-md border px-2 py-1 transition-colors disabled:opacity-45",
                        active
                          ? opt.activeCls
                          : "border-transparent text-[var(--text-muted)] hover:text-[var(--text-primary)]",
                      )}
                    >
                      <Icon className="size-3" />
                      <span>{opt.label}</span>
                    </button>
                  );
                })}
              </div>
            ) : (
              <div />
            )}
            <div className="pointer-events-auto -mb-1.5 hidden items-end gap-1 sm:flex">
              <button
                type="button"
                disabled={isStreaming}
                onClick={() => {
                  if (fileInputRef.current) {
                    fileInputRef.current.accept = "image/*";
                    fileInputRef.current.click();
                  }
                }}
                style={{ transform: "rotate(-4deg)" }}
                className="fanned-tab rounded-t-lg border border-b-0 border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 pb-1.5 pt-1 font-mono text-[10px] text-[var(--text-secondary)] hover:border-[var(--accent-signal)]/50 hover:text-[var(--text-primary)] disabled:opacity-40"
              >
                Foto
              </button>
              <button
                type="button"
                disabled={isStreaming}
                onClick={() => {
                  setDraft((prev) => (prev ? `${prev}\n` : "Catat poin penting ini: "));
                  textareaRef.current?.focus();
                }}
                style={{ transform: "rotate(-1deg)" }}
                className="fanned-tab rounded-t-lg border border-b-0 border-[var(--accent-signal)]/30 bg-[#111726] px-2.5 pb-1.5 pt-1 font-mono text-[10px] text-[#93c5fd] hover:border-[var(--accent-soft)] hover:text-[var(--text-primary)] disabled:opacity-40"
              >
                Catatan
              </button>
              <button
                type="button"
                disabled={isStreaming}
                onClick={() => {
                  setDraft("Cek jadwal & deadline terdekat gw hari ini.");
                  textareaRef.current?.focus();
                }}
                style={{ transform: "rotate(2deg)" }}
                className="fanned-tab rounded-t-lg border border-b-0 border-sky-400/25 bg-[#101826] px-2.5 pb-1.5 pt-1 font-mono text-[10px] text-sky-300/90 hover:border-sky-300/60 hover:text-[var(--text-primary)] disabled:opacity-40"
              >
                Jadwal
              </button>
              <button
                type="button"
                disabled={isStreaming}
                onClick={() => {
                  if (fileInputRef.current) {
                    fileInputRef.current.accept =
                      "image/*,video/*,audio/*,.pdf,.md,.txt,.csv,.json,.py,.ts,.tsx,.js,.sql,.yaml,.yml,.log";
                    fileInputRef.current.click();
                  }
                }}
                style={{ transform: "rotate(5deg)" }}
                className="fanned-tab rounded-t-lg border border-b-0 border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 pb-1.5 pt-1 font-mono text-[10px] text-[var(--text-secondary)] hover:border-[var(--accent-signal)]/50 hover:text-[var(--text-primary)] disabled:opacity-40"
              >
                Berkas
              </button>
            </div>
          </div>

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
              "sculpted-composer relative z-10 flex items-end gap-2 p-2.5 transition-opacity",
              draggingOver && "border-[var(--accent-signal)] bg-[var(--accent-muted)]/30",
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
                ? "Friday is replying — type your next message..."
                : "Ask Friday, paste media, or tap Voice..."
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
              className="inline-flex h-10 shrink-0 items-center gap-1.5 rounded-lg border border-transparent bg-[var(--text-primary)] px-3.5 text-[13px] font-medium text-[var(--bg-base)] transition-all duration-150 hover:bg-white active:scale-[0.98] disabled:cursor-not-allowed disabled:border-[var(--border-subtle)] disabled:bg-[var(--surface-2)] disabled:text-[var(--text-muted)] disabled:active:scale-100"
            >
              <Send className="size-3.5" strokeWidth={1.5} />
              <span className="hidden sm:inline">Send</span>
            </button>
          )}
        </form>
        </div>
      </div>
    </div>
  );
});
