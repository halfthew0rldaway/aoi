import * as React from "react";
import { motion } from "motion/react";
import {
  Activity,
  AlertTriangle,
  Brain,
  CalendarDays,
  Camera,
  CheckSquare,
  Database,
  FileText,
  FolderOpen,
  Mic,
  MicOff,
  Network,
  Paperclip,
  Send,
  Sparkles,
  Square,
  StickyNote,
  X,
  Zap,
} from "lucide-react";

import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import { livingApi, type ContextTokenSummaryResponse, type PromptShortcut } from "@/lib/livingApi";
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
  const prefersReducedMotion = usePrefersReducedMotion();
  const [liveCtx, setLiveCtx] = React.useState<ContextTokenSummaryResponse["tokens"] | null>(null);
  const [promptsOpen, setPromptsOpen] = React.useState(false);
  const [promptChips, setPromptChips] = React.useState<PromptShortcut[]>([]);

  React.useEffect(() => {
    if (typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent)) return;
    let alive = true;
    const loadMeta = () => {
      void livingApi
        .getContextSummary()
        .then((res) => {
          if (alive && res.ok) setLiveCtx(res.tokens);
        })
        .catch(() => {});
      void livingApi
        .getPrompts()
        .then((res) => {
          if (alive && res.ok) setPromptChips(res.prompts);
        })
        .catch(() => {});
    };
    loadMeta();
    const timer = window.setInterval(loadMeta, 60_000);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, []);

  React.useEffect(() => {
    const onSeed = (ev: Event) => {
      const text = (ev as CustomEvent<string>).detail;
      if (typeof text === "string" && text.trim()) {
        setDraft(text.trim());
        window.requestAnimationFrame(() => textareaRef.current?.focus());
      }
    };
    window.addEventListener("aoi:seed-chat-prompt", onSeed);
    return () => window.removeEventListener("aoi:seed-chat-prompt", onSeed);
  }, [setDraft, textareaRef]);

  React.useEffect(() => {
    const onKey = (ev: KeyboardEvent) => {
      if (!ev.altKey || ev.ctrlKey || ev.metaKey || ev.shiftKey) return;
      const t = ev.target as HTMLElement | null;
      const isTyping =
        t instanceof HTMLInputElement ||
        t instanceof HTMLTextAreaElement ||
        t instanceof HTMLSelectElement ||
        Boolean(t?.isContentEditable);
      if (isTyping) return;
      if (ev.key === "1") {
        ev.preventDefault();
        onToggleMemory();
      } else if (ev.key === "2") {
        ev.preventDefault();
        onTogglePulse();
      } else if (ev.key === "3") {
        ev.preventDefault();
        onToggleGraph();
      } else if (ev.key === "4") {
        ev.preventDefault();
        onToggleTasks();
      } else if (ev.key.toLowerCase() === "m" && onChangeResponseMode && !isStreaming) {
        ev.preventDefault();
        const order: ReadonlyArray<"simple" | "auto" | "thinking"> = ["simple", "auto", "thinking"];
        const idx = order.indexOf(responseMode ?? "auto");
        onChangeResponseMode(order[(idx + 1) % order.length]);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [isStreaming, onChangeResponseMode, onToggleGraph, onToggleMemory, onTogglePulse, onToggleTasks, responseMode]);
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
    <div className="shrink-0 border-t border-[var(--border-subtle)] bg-[var(--surface-1)]/80 px-2.5 py-2 sm:px-4 lg:px-5">
      <div className="flex w-full flex-col gap-1.5">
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
          {/* Top Composer Strip: Mode Deck (Left) + Context Tokens (Center on xl / Top row < xl) + Fanned Quick-Action Cards (Right) */}
          <div className="pointer-events-none flex flex-wrap items-end justify-between gap-x-3 gap-y-1.5 px-1 sm:px-2 min-[1400px]:flex-nowrap">
            {onChangeResponseMode ? (
              <TooltipProvider delayDuration={260}>
                <div
                  role="group"
                  aria-label="Friday response depth mode"
                  className="aoi-mode-deck pointer-events-auto relative z-10 order-2 -mb-[2px] inline-flex shrink-0 items-center gap-1 rounded-t-[15px] border-2 border-b-0 border-[var(--memphis-ink-border)] px-1.5 pb-[7px] pt-[6px] min-[1400px]:order-1"
                >
                  {/* Decorative Milan 1981 Straight-Edge Accent Strips (kept clear of rounded corners) */}
                  <span
                    aria-hidden="true"
                    className="pointer-events-none absolute left-5 top-0 h-[3px] w-10 rounded-b-[3px] bg-[var(--memphis-coral)]"
                  />
                  <span
                    aria-hidden="true"
                    className="pointer-events-none absolute right-5 top-0 h-[3px] w-6 rounded-b-[3px] bg-[var(--memphis-mustard)]"
                  />

                  {(
                    [
                      {
                        id: "simple" as const,
                        label: "Simple",
                        suit: "◆",
                        icon: Zap,
                        title: "Simple / Fast — jawaban singkat, cepat, langsung ke inti",
                        badge: "FAST",
                        plateClass: "bg-[var(--memphis-teal)] text-[#171717]",
                        activeText: "text-[#171717]",
                        hoverAccent: "hover:border-[var(--memphis-teal)]/75",
                        spring: { type: "spring" as const, stiffness: 520, damping: 28, mass: 0.65 },
                        shapeClass: "rounded-[6px] rounded-tl-[11px]",
                        accentColor: "var(--memphis-teal)",
                      },
                      {
                        id: "auto" as const,
                        label: "Auto",
                        suit: "●",
                        icon: Sparkles,
                        title: "Auto — menyesuaikan kedalaman jawaban dengan pertanyaan",
                        badge: "SMART",
                        plateClass: "bg-[var(--memphis-mustard)] text-[#171717]",
                        activeText: "text-[#171717]",
                        hoverAccent: "hover:border-[var(--memphis-mustard)]/80",
                        spring: { type: "spring" as const, stiffness: 420, damping: 26, mass: 0.72 },
                        shapeClass: "rounded-full",
                        accentColor: "var(--memphis-mustard)",
                      },
                      {
                        id: "thinking" as const,
                        label: "Thinking",
                        suit: "▲",
                        icon: Brain,
                        title: "Complex / Thinking — analisis mendalam multi-paragraf + cross-check sumber",
                        badge: "DEEP",
                        plateClass: "bg-[var(--memphis-coral)] text-white",
                        activeText: "text-white",
                        hoverAccent: "hover:border-[var(--memphis-coral)]/75",
                        spring: { type: "spring" as const, stiffness: 350, damping: 24, mass: 0.8 },
                        shapeClass: "rounded-[6px] rounded-tr-[11px]",
                        accentColor: "var(--memphis-coral)",
                      },
                    ]
                  ).map((opt) => {
                    const Icon = opt.icon;
                    const active = responseMode === opt.id;
                    return (
                      <Tooltip key={opt.id}>
                        <TooltipTrigger asChild>
                          <motion.button
                            type="button"
                            aria-pressed={active}
                            disabled={isStreaming}
                            onClick={() => onChangeResponseMode(opt.id)}
                            initial={false}
                            whileHover={
                              isStreaming || active || prefersReducedMotion
                                ? undefined
                                : { y: -2, scale: 1.03 }
                            }
                            whileTap={
                              isStreaming || prefersReducedMotion
                                ? undefined
                                : { y: 1.5, scale: 0.96 }
                            }
                            transition={opt.spring}
                            className={cn(
                              "group relative inline-flex h-[28px] cursor-pointer items-center gap-1.5 border-2 px-2.5 font-mono text-[10.5px] font-bold uppercase tracking-[0.07em] transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--memphis-mustard)] focus-visible:ring-offset-1 focus-visible:ring-offset-[var(--surface-1)] disabled:cursor-not-allowed disabled:opacity-45 sm:px-3",
                              opt.shapeClass,
                              active
                                ? cn(
                                    "translate-y-[1px] border-transparent",
                                    opt.activeText,
                                  )
                                : cn(
                                    "border-[var(--memphis-ink-border)]/35 bg-[var(--surface-2)]/85 text-[var(--text-secondary)] shadow-[1.5px_1.5px_0_var(--memphis-shadow)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)] hover:shadow-[2.5px_2.5px_0_var(--memphis-shadow)]",
                                    opt.hoverAccent,
                                  ),
                            )}
                          >
                            {/* Shared-element physically pressed Memphis color plate */}
                            {active && (
                              <motion.span
                                layoutId="composer-mode-active-plate"
                                aria-hidden="true"
                                transition={
                                  prefersReducedMotion
                                    ? { duration: 0 }
                                    : opt.spring
                                }
                                className={cn(
                                  "pointer-events-none absolute -inset-[2px] border-2 border-[var(--memphis-ink-border)] shadow-[inset_0_2px_0_rgba(255,255,255,0.28),inset_0_-2px_0_rgba(0,0,0,0.18)]",
                                  opt.shapeClass,
                                  opt.plateClass,
                                )}
                              />
                            )}
                            <Icon
                              className={cn(
                                "relative z-10 size-3.5 shrink-0 transition-transform duration-200",
                                active && opt.id === "auto" && !prefersReducedMotion && "aoi-spark-shimmer",
                                !active && !prefersReducedMotion && "group-hover:scale-110 group-hover:-rotate-6",
                              )}
                              strokeWidth={2.35}
                            />
                            <span className="relative z-10 whitespace-nowrap">{opt.label}</span>
                            <span
                              aria-hidden="true"
                              className={cn(
                                "relative z-10 hidden text-[8px] leading-none transition-all duration-150 sm:inline",
                                active ? "scale-100 opacity-90" : "scale-75 opacity-35 group-hover:opacity-80",
                              )}
                            >
                              {opt.suit}
                            </span>
                          </motion.button>
                        </TooltipTrigger>
                        <TooltipContent
                          side="top"
                          className="max-w-[235px] rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-3 py-2 text-[var(--text-primary)] shadow-[var(--shadow-memphis-sm)]"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-mono text-[10.5px] font-bold uppercase tracking-wider">
                              {opt.label}
                            </span>
                            <span
                              className={cn(
                                "rounded-[4px] border border-[var(--memphis-ink-border)] px-1.5 py-0.5 font-mono text-[9px] font-bold",
                                opt.plateClass,
                              )}
                            >
                              {opt.badge}
                            </span>
                          </div>
                          <p className="mt-1 text-[11px] leading-snug text-[var(--text-secondary)]">
                            {opt.title}
                          </p>
                          <p className="mt-1 font-mono text-[9.5px] text-[var(--text-muted)]">
                            Cycle: <kbd className="rounded border border-[var(--border-default)] px-1">Alt+M</kbd>
                          </p>
                        </TooltipContent>
                      </Tooltip>
                    );
                  })}
                </div>
              </TooltipProvider>
            ) : (
              <div />
            )}
            {/* Expressive Memphis Context Source Tokens */}
            <TooltipProvider delayDuration={240}>
              <div
                role="group"
                aria-label="Friday context sources"
                className="pointer-events-auto order-1 flex w-full flex-wrap items-center gap-1.5 pb-1 min-[1400px]:order-2 min-[1400px]:w-auto min-[1400px]:flex-1 min-[1400px]:justify-center min-[1400px]:pb-2 min-[1440px]:gap-2"
              >
                {(
                  [
                    {
                      id: "memory",
                      shortcut: "Alt+1",
                      liveLabel: liveCtx?.memory?.label,
                      liveState: liveCtx?.memory?.state,
                      label: "Memory FTS5",
                      subtitle: "SQLite full-text recall of learned rules, notes & memories",
                      tag: "DB",
                      icon: Database,
                      active: includeMemory,
                      toggle: onToggleMemory,
                      capClass: "bg-[var(--memphis-lavender)] text-[#171717]",
                      dotClass: "bg-[var(--memphis-lavender)]",
                      accentColor: "var(--memphis-lavender)",
                      glyphColor: "text-[#7c5cc4] dark:text-[var(--memphis-lavender)]",
                      hoverRotate: -1.4,
                      shapeClass: "rounded-[6px] rounded-tr-[13px]",
                      accentBarClass: "bottom-0 left-[29px] h-[3px] w-6 rounded-tr-[3px]",
                      glyph: (
                        <svg aria-hidden="true" viewBox="0 0 16 6" className="h-1.5 w-3.5 shrink-0 opacity-85">
                          <path
                            d="M0 3h4l2-2 2 4 2-2h6"
                            fill="none"
                            stroke="currentColor"
                            strokeWidth="1.6"
                            strokeLinecap="round"
                            strokeLinejoin="round"
                          />
                        </svg>
                      ),
                    },
                    {
                      id: "pulse",
                      shortcut: "Alt+2",
                      liveLabel: liveCtx?.pulse?.label,
                      liveState: liveCtx?.pulse?.state,
                      label: "Live Pulse",
                      subtitle: "Real-time VPS metrics, host telemetry & service health",
                      tag: "LIVE",
                      icon: Activity,
                      active: includePulse,
                      toggle: onTogglePulse,
                      capClass: "bg-[var(--memphis-teal)] text-[#171717]",
                      dotClass: "bg-[var(--memphis-teal)]",
                      accentColor: "var(--memphis-teal)",
                      glyphColor: "text-[#0f7d6e] dark:text-[var(--memphis-teal)]",
                      hoverRotate: 1.3,
                      shapeClass: "rounded-full",
                      accentBarClass: "bottom-0 left-[38%] h-[3px] w-7 rounded-t-[3px]",
                      beacon: true,
                      glyph: (
                        <svg aria-hidden="true" viewBox="0 0 16 8" className="h-2 w-3.5 shrink-0 opacity-90">
                          <path
                            d="M0 4h3.5l1.5-3 2.5 6L9.5 4H16"
                            fill="none"
                            stroke="currentColor"
                            strokeWidth="1.6"
                            strokeLinecap="round"
                            strokeLinejoin="round"
                          />
                        </svg>
                      ),
                    },
                    {
                      id: "graph",
                      shortcut: "Alt+3",
                      liveLabel: liveCtx?.graph?.label,
                      liveState: liveCtx?.graph?.state,
                      label: "Causal Graph",
                      subtitle: "Multi-hop causal edges & linked concept graph context",
                      tag: "MAP",
                      icon: Network,
                      active: includeGraph,
                      toggle: onToggleGraph,
                      capClass: "bg-[var(--memphis-cobalt)] text-white",
                      dotClass: "bg-[var(--memphis-cobalt)]",
                      accentColor: "var(--memphis-cobalt)",
                      glyphColor: "text-[#2748b8] dark:text-[#8ea5ff]",
                      hoverRotate: -1.1,
                      shapeClass: "rounded-[4px] rounded-bl-[12px] rounded-tr-[12px]",
                      accentBarClass: "top-0 left-[30px] h-[3px] w-6 rounded-b-[3px]",
                      glyph: (
                        <svg aria-hidden="true" viewBox="0 0 14 8" className="h-2 w-3 shrink-0 opacity-90">
                          <path d="M2 6L7 2L12 6" fill="none" stroke="currentColor" strokeWidth="1.4" />
                          <circle cx="2" cy="6" r="1.4" fill="currentColor" />
                          <circle cx="7" cy="2" r="1.4" fill="currentColor" />
                          <circle cx="12" cy="6" r="1.4" fill="currentColor" />
                        </svg>
                      ),
                    },
                    {
                      id: "tasks",
                      shortcut: "Alt+4",
                      liveLabel: liveCtx?.tasks?.label,
                      liveState: liveCtx?.tasks?.state,
                      label: "PocketDock",
                      subtitle: "Active tasks, deadlines & schedules synced from PocketDock",
                      tag: "OPS",
                      icon: CheckSquare,
                      active: includeTasks,
                      toggle: onToggleTasks,
                      capClass: "bg-[var(--memphis-mustard)] text-[#171717]",
                      dotClass: "bg-[var(--memphis-mustard)]",
                      accentColor: "var(--memphis-mustard)",
                      glyphColor: "text-[#9c7a00] dark:text-[var(--memphis-mustard)]",
                      hoverRotate: 1.5,
                      shapeClass: "rounded-[8px] rounded-tl-[3px] rounded-br-[3px]",
                      accentBarClass: "top-0 left-[30px] h-[3px] w-7 rounded-b-[3px]",
                      glyph: (
                        <span
                          aria-hidden="true"
                          className="inline-flex items-center gap-[2.5px] opacity-90"
                        >
                          <span className="size-1 rotate-45 bg-current" />
                          <span className="size-1 rounded-full bg-current" />
                        </span>
                      ),
                    },
                  ] as const
                ).map((pill) => {
                  const Icon = pill.icon;
                  return (
                    <Tooltip key={pill.id}>
                      <TooltipTrigger asChild>
                        <motion.button
                          type="button"
                          aria-pressed={pill.active}
                          data-active={pill.active ? "true" : "false"}
                          onClick={pill.toggle}
                          initial={false}
                          whileHover={
                            prefersReducedMotion
                              ? undefined
                              : { y: -3, rotate: pill.hoverRotate, scale: 1.03 }
                          }
                          whileTap={
                            prefersReducedMotion ? undefined : { y: 1, scale: 0.97, rotate: 0 }
                          }
                          transition={{ type: "spring", stiffness: 440, damping: 24, mass: 0.65 }}
                          className={cn(
                            "aoi-context-token group relative inline-flex h-[31px] cursor-pointer items-stretch overflow-hidden border-2 p-0 font-display text-[11px] font-bold tracking-[0.01em] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--memphis-mustard)] focus-visible:ring-offset-1 focus-visible:ring-offset-[var(--bg-base)]",
                            pill.shapeClass,
                            pill.active
                              ? "border-[var(--memphis-ink-border)] bg-[var(--surface-1)] text-[var(--text-primary)]"
                              : "border-dashed border-[var(--border-strong)]/65 bg-[var(--surface-2)]/45 text-[var(--text-muted)] hover:border-solid hover:border-[var(--memphis-ink-border)] hover:bg-[var(--surface-1)] hover:text-[var(--text-primary)]",
                          )}
                        >
                          {/* Colored Memphis Icon Stamp Cap */}
                          <span
                            className={cn(
                              "aoi-context-cap relative flex w-[27px] shrink-0 items-center justify-center border-r-2 transition-all duration-150",
                              pill.active
                                ? cn("border-[var(--memphis-ink-border)]", pill.capClass)
                                : cn(
                                    "border-dashed border-[var(--border-strong)]/60 bg-[var(--surface-2)] text-[var(--text-muted)] group-hover:border-solid group-hover:border-[var(--memphis-ink-border)]",
                                    pill.id === "graph" ? "group-hover:text-white" : "group-hover:text-[#171717]",
                                  ),
                            )}
                            style={
                              !pill.active
                                ? ({ "--hover-cap": pill.accentColor } as React.CSSProperties)
                                : undefined
                            }
                          >
                            <Icon
                              className={cn(
                                "size-3.5 transition-transform duration-200",
                                !prefersReducedMotion && "group-hover:scale-110 group-hover:-rotate-6",
                              )}
                              strokeWidth={2.25}
                            />
                            {pill.active && "beacon" in pill && pill.beacon && (
                              <span
                                aria-hidden="true"
                                className="aoi-beacon-ring pointer-events-none absolute right-[3px] top-[3px] size-1.5 rounded-full bg-white"
                              />
                            )}
                          </span>

                          {/* Solid Label Plate + Geometric Micro-Ornament */}
                          <span className="flex items-center gap-1.5 px-2 leading-none min-[1440px]:px-2.5">
                            <span
                              aria-hidden="true"
                              className={cn(
                                "relative inline-flex size-[7px] shrink-0 items-center justify-center rounded-full border border-[var(--memphis-ink-border)]/70 transition-colors",
                                pill.active
                                  ? pill.dotClass
                                  : "bg-transparent group-hover:bg-[var(--text-muted)]/35",
                              )}
                            />
                            <span className="whitespace-nowrap">{pill.label}</span>
                            {pill.liveLabel && (
                              <span
                                className={cn(
                                  "rounded px-1 py-0.5 font-mono text-[9px] font-bold leading-none",
                                  pill.liveState === "degraded" || pill.liveState === "unavailable"
                                    ? "bg-[var(--memphis-coral)] text-white"
                                    : pill.active
                                      ? "bg-[var(--surface-2)] text-[var(--text-secondary)]"
                                      : "text-[var(--text-muted)] opacity-60",
                                )}
                              >
                                {pill.liveLabel}
                              </span>
                            )}
                            <span
                              className={cn(
                                "hidden items-center transition-opacity min-[1440px]:inline-flex",
                                pill.active ? pill.glyphColor : "text-[var(--text-muted)] opacity-45 group-hover:opacity-80",
                              )}
                            >
                              {pill.glyph}
                            </span>
                          </span>

                          {/* Decorative Memphis Accent Edge Strip (positioned on straight edges to avoid corner clipping) */}
                          {pill.active && (
                            <span
                              aria-hidden="true"
                              className={cn("pointer-events-none absolute", pill.accentBarClass)}
                              style={{ backgroundColor: pill.accentColor }}
                            />
                          )}
                        </motion.button>
                      </TooltipTrigger>
                      <TooltipContent
                        side="top"
                        className="max-w-[240px] rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-3 py-2 text-[var(--text-primary)] shadow-[var(--shadow-memphis-sm)]"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-display text-[11.5px] font-bold">
                            {pill.label}
                          </span>
                          <span
                            className={cn(
                              "rounded-[4px] border border-[var(--memphis-ink-border)] px-1.5 py-0.5 font-mono text-[9px] font-bold uppercase tracking-wider",
                              pill.active
                                ? pill.capClass
                                : "bg-[var(--surface-2)] text-[var(--text-muted)]",
                            )}
                          >
                            {pill.active ? "ON" : "OFF"}
                          </span>
                        </div>
                        <p className="mt-1 text-[11px] leading-snug text-[var(--text-secondary)]">
                          {pill.subtitle}
                        </p>
                        <p className="mt-1 font-mono text-[9.5px] text-[var(--text-muted)]">
                          Shortcut: <kbd className="rounded border border-[var(--border-default)] px-1">{pill.shortcut}</kbd>
                          {pill.liveState ? ` · ${pill.liveState}` : ""}
                        </p>
                      </TooltipContent>
                    </Tooltip>
                  );
                })}
              </div>
            </TooltipProvider>
            <div
              className="pointer-events-auto relative z-0 order-3 -mb-6 hidden shrink-0 items-end -space-x-2.5 pr-1 sm:flex"
              role="group"
              aria-label="Quick action cards"
            >
              {(
                [
                  {
                    id: "foto",
                    num: "01",
                    label: "Foto",
                    sub: "IMG",
                    suit: "●",
                    icon: Camera,
                    bandBg: "bg-[var(--memphis-coral)] text-white",
                    rotate: -8,
                    restY: 8,
                    onClick: () => {
                      if (fileInputRef.current) {
                        fileInputRef.current.accept = "image/*";
                        fileInputRef.current.click();
                      }
                    },
                  },
                  {
                    id: "catatan",
                    num: "02",
                    label: "Catatan",
                    sub: "NOTE",
                    suit: "▲",
                    icon: StickyNote,
                    bandBg: "bg-[var(--memphis-mustard)] text-[#171717]",
                    rotate: -2.5,
                    restY: 1,
                    onClick: () => {
                      setDraft((prev) => (prev ? `${prev}\n` : "Catat poin penting ini: "));
                      textareaRef.current?.focus();
                    },
                  },
                  {
                    id: "jadwal",
                    num: "03",
                    label: "Jadwal",
                    sub: "PLAN",
                    suit: "■",
                    icon: CalendarDays,
                    bandBg: "bg-[var(--memphis-teal)] text-[#171717]",
                    rotate: 2.5,
                    restY: 1,
                    onClick: () => {
                      setDraft("Cek jadwal & deadline terdekat gw hari ini.");
                      textareaRef.current?.focus();
                    },
                  },
                  {
                    id: "berkas",
                    num: "04",
                    label: "Berkas",
                    sub: "FILE",
                    suit: "◆",
                    icon: FolderOpen,
                    bandBg: "bg-[var(--memphis-cobalt)] text-white",
                    rotate: 8,
                    restY: 8,
                    onClick: () => {
                      if (fileInputRef.current) {
                        fileInputRef.current.accept =
                          "image/*,video/*,audio/*,.pdf,.md,.txt,.csv,.json,.py,.ts,.tsx,.js,.sql,.yaml,.yml,.log";
                        fileInputRef.current.click();
                      }
                    },
                  },
                ] as const
              ).map((card, idx) => {
                const CardIcon = card.icon;
                return (
                  <motion.button
                    key={card.id}
                    type="button"
                    disabled={isStreaming}
                    onClick={card.onClick}
                    initial={false}
                    animate={{ rotate: card.rotate, y: card.restY, scale: 1 }}
                    whileHover={
                      isStreaming
                        ? undefined
                        : { y: -22, rotate: 0, scale: 1.08, zIndex: 30 }
                    }
                    whileFocus={
                      isStreaming
                        ? undefined
                        : { y: -20, rotate: 0, scale: 1.06, zIndex: 30 }
                    }
                    whileTap={isStreaming ? undefined : { y: -10, scale: 0.97 }}
                    transition={{ type: "spring", stiffness: 440, damping: 24, mass: 0.7 }}
                    style={{ zIndex: idx + 1, transformOrigin: "bottom center" }}
                    className="group relative flex h-[76px] w-[88px] cursor-pointer flex-col overflow-hidden rounded-t-xl rounded-b-md border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] text-left shadow-[3px_3px_0_var(--memphis-shadow)] focus:outline-none disabled:cursor-not-allowed disabled:opacity-45 sm:h-[82px] sm:w-[96px]"
                  >
                    {/* Card top color-field band */}
                    <div
                      className={cn(
                        "flex h-[22px] w-full shrink-0 items-center justify-between border-b-2 border-[var(--memphis-ink-border)] px-2 font-mono text-[9px] font-bold tracking-wider",
                        card.bandBg,
                      )}
                    >
                      <span>{card.num}</span>
                      <span aria-hidden="true" className="text-[9px] leading-none">
                        {card.suit}
                      </span>
                    </div>
                    {/* Card face body */}
                    <div className="memphis-dots flex flex-1 flex-col justify-between px-2 pb-4 pt-1.5">
                      <div className="flex items-center gap-1.5">
                        <span className="inline-flex size-5 shrink-0 items-center justify-center rounded border border-[var(--memphis-ink-border)] bg-[var(--surface-2)] text-[var(--text-primary)]">
                          <CardIcon className="size-3" strokeWidth={2.2} />
                        </span>
                        <span className="truncate font-display text-[11px] font-bold leading-none text-[var(--text-primary)]">
                          {card.label}
                        </span>
                      </div>
                      <span className="font-mono text-[8.5px] font-semibold uppercase tracking-[0.14em] text-[var(--text-muted)]">
                        {card.sub}
                      </span>
                    </div>
                  </motion.button>
                );
              })}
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
            onClick={() => setPromptsOpen((v) => !v)}
            disabled={isStreaming}
            aria-label="Saved prompt shortcuts"
            title="Recurring Prompt Chips (Morning Brief, Skripsi Critique, VPS Check)"
            className="hidden size-10 shrink-0 items-center justify-center rounded-lg border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] text-[var(--text-primary)] shadow-[2px_2px_0_var(--memphis-shadow)] transition-all duration-150 hover:-translate-x-[1px] hover:-translate-y-[1px] hover:bg-[var(--memphis-lavender)] hover:text-[#171717] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none disabled:opacity-45 sm:inline-flex"
          >
            <StickyNote className="size-4" strokeWidth={2} />
          </button>

          {promptsOpen && (
            <div
              role="menu"
              aria-label="Recurring prompt shortcuts"
              className="absolute bottom-full left-0 z-40 mb-2 w-72 rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-2 shadow-[var(--shadow-memphis-md)]"
            >
              <div className="mb-1.5 flex items-center justify-between px-1">
                <span className="font-mono text-[10px] font-bold uppercase tracking-wider text-[var(--text-secondary)]">
                  Prompt Chips
                </span>
                <button type="button" onClick={() => setPromptsOpen(false)} className="text-[10px] text-[var(--text-muted)] hover:text-[var(--text-primary)]">
                  Close
                </button>
              </div>
              <div className="space-y-1">
                {(promptChips.length
                  ? promptChips
                  : [
                      { id: "d1", label: "Morning Brief", prompt: "Give me a crisp Morning Brief: today's overdue & upcoming reminders, active deadlines, weather/commute notes, and my highest-leverage next step.", description: "Schedule, deadlines & priority" },
                      { id: "d2", label: "Skripsi Critique", prompt: "Review my latest skripsi progress or notes I paste next. Identify logical gaps, weak claims, missing citations, and concrete revision steps.", description: "Thesis argument critique" },
                      { id: "d3", label: "VPS Check", prompt: "Check live AOI service health, Live Pulse telemetry, recent worker/scheduler errors, and memory status.", description: "Live server health & telemetry" },
                    ]
                ).map((pc) => (
                  <button
                    key={pc.id}
                    type="button"
                    onClick={() => {
                      setDraft(pc.prompt);
                      setPromptsOpen(false);
                      window.requestAnimationFrame(() => textareaRef.current?.focus());
                    }}
                    className="w-full rounded-[6px] border border-[var(--border-default)] bg-[var(--bg-base)] px-2.5 py-1.5 text-left transition-colors hover:border-[var(--memphis-ink-border)] hover:bg-[var(--surface-2)]"
                  >
                    <div className="font-display text-xs font-bold text-[var(--text-primary)]">{pc.label}</div>
                    <div className="truncate text-[10.5px] text-[var(--text-secondary)]">{pc.description}</div>
                  </button>
                ))}
              </div>
            </div>
          )}

          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            disabled={isStreaming}
            aria-label="Attach screenshot or file"
            title="Attach image, PDF, or Markdown/code file (or Ctrl+V paste / drop)"
            className="inline-flex size-10 shrink-0 items-center justify-center rounded-lg border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] text-[var(--text-primary)] shadow-[2px_2px_0_var(--memphis-shadow)] transition-all duration-150 hover:-translate-x-[1px] hover:-translate-y-[1px] hover:bg-[var(--memphis-mustard)] hover:text-[#171717] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none disabled:opacity-45"
          >
            <Paperclip className="size-4" strokeWidth={2} />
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
              "inline-flex size-10 shrink-0 items-center justify-center rounded-lg border-2 border-[var(--memphis-ink-border)] shadow-[2px_2px_0_var(--memphis-shadow)] transition-all duration-150 hover:-translate-x-[1px] hover:-translate-y-[1px] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none disabled:opacity-45",
              isListening
                ? "bg-[var(--memphis-coral)] text-white"
                : "bg-[var(--surface-2)] text-[var(--text-primary)] hover:bg-[var(--memphis-teal)] hover:text-[#171717]",
            )}
          >
            {isListening ? (
              <MicOff className="size-4 animate-pulse" strokeWidth={2} />
            ) : (
              <Mic className="size-4" strokeWidth={2} />
            )}
          </button>

          {isStreaming ? (
            <button
              type="button"
              onClick={onStopGeneration}
              aria-label="Stop generating"
              className="inline-flex h-10 shrink-0 items-center gap-1.5 rounded-lg border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)] px-3.5 font-mono text-[12px] font-bold uppercase tracking-wider text-white shadow-[3px_3px_0_var(--memphis-shadow)] transition-all duration-150 hover:-translate-x-[1px] hover:-translate-y-[1px] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none"
            >
              <Square className="size-3.5" strokeWidth={2.2} />
              <span>Stop</span>
            </button>
          ) : (
            <button
              type="submit"
              disabled={draft.trim().length === 0 && attachments.length === 0}
              aria-label="Send message to Friday"
              className="inline-flex h-10 shrink-0 items-center gap-1.5 rounded-lg border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-4 font-mono text-[12px] font-bold uppercase tracking-wider text-[#171717] shadow-[3px_3px_0_var(--memphis-shadow)] transition-all duration-150 hover:-translate-x-[1px] hover:-translate-y-[1px] hover:shadow-[4px_4px_0_var(--memphis-shadow)] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none disabled:cursor-not-allowed disabled:bg-[var(--surface-2)] disabled:text-[var(--text-muted)] disabled:shadow-[2px_2px_0_var(--memphis-shadow)] disabled:hover:translate-x-0 disabled:hover:translate-y-0"
            >
              <Send className="size-3.5" strokeWidth={2.2} />
              <span className="hidden sm:inline">Send</span>
            </button>
          )}
        </form>
        </div>
      </div>
    </div>
  );
});
