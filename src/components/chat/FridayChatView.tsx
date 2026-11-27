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
  GitBranch,
  History,
  MessageSquarePlus,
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
  loadChatThreads,
  loadProviderOverride,
  saveChatThreads,
  saveProviderOverride,
  type PreviewArtifact,
} from "@/components/chat/chat-storage";
import { EngineSettingsDrawer } from "@/components/chat/EngineSettingsDrawer";
import { MessageContent } from "@/components/chat/MessageContent";
import { useFridayVoice } from "@/components/chat/useFridayVoice";
import { VoiceSessionOverlay } from "@/components/chat/VoiceSessionOverlay";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import { OrbComposing, OrbWorking } from "@/components/ui/thinking-orb";
import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import { ApiAuthError, nexusApi } from "@/lib/api";
import { parseMoodDisplay, stripEmojis } from "@/lib/humanize";
import { cn } from "@/lib/utils";
import type {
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
  onRunSim?: (scenario: string) => void;
  onTasksPushed?: () => void;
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
    prompt: "Build an interactive HTML status preview card for Friday Nexus.",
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

export function FridayChatView({
  pulse,
  onAuthRequired,
  onOpenCouncil,
  onRunSim,
  onTasksPushed,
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

  const [draft, setDraft] = React.useState("");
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
    React.useState<PreviewArtifact | null>(null);
  const [copiedMsgId, setCopiedMsgId] = React.useState<string | null>(null);
  const [pushedMsgId, setPushedMsgId] = React.useState<string | null>(null);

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

  // Persist threads safely
  React.useEffect(() => {
    saveChatThreads(threads);
  }, [threads]);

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
  const latestThreadArtifact = React.useMemo<PreviewArtifact | null>(() => {
    for (let i = messages.length - 1; i >= 0; i -= 1) {
      const m = messages[i];
      if (m.role !== "assistant") continue;
      const found = extractArtifactsFromMarkdown(m.content);
      if (found.length > 0) return found[found.length - 1];
    }
    return null;
  }, [messages]);

  // Smooth auto-scroll on new message content (guarded for minimal/test DOM environments)
  React.useEffect(() => {
    const el = bottomRef.current;
    if (el && typeof el.scrollIntoView === "function") {
      el.scrollIntoView({
        behavior: reducedMotion ? "auto" : "smooth",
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

  const handleStopGeneration = React.useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    setIsStreaming(false);
  }, []);

  const handleSendMessage = React.useCallback(
    async (
      rawText: string,
      opts?: { fromVoice?: boolean; replaceLastAssistant?: boolean },
    ) => {
      const trimmed = rawText.trim();
      if (!trimmed || isStreaming || !activeThread) return;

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

      const userMsg: ChatMessageRecord | null = opts?.replaceLastAssistant
        ? null
        : {
            id: makeMessageId(),
            role: "user",
            content: trimmed,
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
          ? deriveThreadTitle(trimmed)
          : undefined;

      updateThreadMessages(
        threadId,
        () =>
          userMsg
            ? [...baseHistory, userMsg, assistantPlaceholder]
            : [...baseHistory, assistantPlaceholder],
        nextTitle,
      );

      if (!opts?.fromVoice && !opts?.replaceLastAssistant) {
        setDraft("");
      }

      const apiMessages = (userMsg ? [...baseHistory, userMsg] : baseHistory)
        .filter((m) => m.content.trim().length > 0)
        .map((m) => ({ role: m.role, content: m.content }));

      const controller = new AbortController();
      abortRef.current = controller;
      setIsStreaming(true);

      let accumulated = "";

      try {
        await nexusApi.streamChat(
          {
            messages: apiMessages,
            include_memory: includeMemory,
            include_pulse: includePulse,
            include_graph: includeGraph,
            include_tasks: includeTasks,
            voice_mode: voiceOpen || Boolean(opts?.fromVoice),
            session_id: `friday-nexus-${threadId.slice(0, 24)}`,
            model: providerOverride.model.trim() || undefined,
          },
          (event) => {
            if (event.type === "meta") {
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
            } else if (event.type === "delta") {
              accumulated += event.data.text;
              const snapshot = accumulated;
              updateThreadMessages(threadId, (prev) =>
                prev.map((m) =>
                  m.id === assistantId ? { ...m, content: snapshot } : m,
                ),
              );
            } else if (event.type === "done") {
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

              // Auto-open live preview if response includes an interactive HTML/SVG artifact
              const artifacts = extractArtifactsFromMarkdown(finalContent);
              const htmlOrSvg = artifacts.find(
                (a) => a.kind === "html" || a.kind === "svg",
              );
              if (htmlOrSvg && !voiceOpen) {
                setActiveArtifact(htmlOrSvg);
              }

              // Speak aloud in Voice Mode when autoSpeak is enabled
              if ((voiceOpen || opts?.fromVoice) && voice.autoSpeak) {
                voice.speak(finalContent, () => {
                  if (voiceOpen && handsFree && voice.sttSupported) {
                    void voice.startListening();
                  }
                });
              }
            }
          },
          {
            signal: controller.signal,
            providerOverride,
          },
        );
      } catch (error) {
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

  const handleRegenerate = () => {
    const lastUser = [...messages].reverse().find((m) => m.role === "user");
    if (!lastUser) return;
    void handleSendMessage(lastUser.content, { replaceLastAssistant: true });
  };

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

  const handlePushMessageToPocketDock = async (msg: ChatMessageRecord) => {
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
  };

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

  const handleKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void handleSendMessage(draft);
    }
  };

  const mood = parseMoodDisplay(pulse?.mood ?? null);
  const engineLabel =
    chatStatus?.active_engine === "remote_llm"
      ? "Live LLM"
      : chatStatus?.active_engine === "openclaw_gateway"
        ? "Friday Live"
        : chatStatus?.active_engine === "ollama"
          ? "Ollama"
          : "Local Brain";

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
            <span className="text-xs font-medium text-[var(--text-secondary)]">
              Conversations ({threads.length})
            </span>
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
            </div>
          </div>

          <div className="flex shrink-0 items-center gap-2">
            {latestThreadArtifact && !activeArtifact && (
              <button
                type="button"
                onClick={() => setActiveArtifact(latestThreadArtifact)}
                className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--accent-signal)]/40 bg-[var(--accent-muted)] px-2.5 text-xs font-medium text-[var(--accent-soft)] transition-colors duration-150 hover:border-[var(--accent-signal)] hover:text-white"
              >
                <Eye className="size-3.5" strokeWidth={1.5} />
                <span className="hidden sm:inline">Preview Canvas</span>
              </button>
            )}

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

        {/* Messages Viewport */}
        <ScrollArea className="min-h-0 flex-1">
          <div className="mx-auto flex w-full max-w-3xl flex-col gap-6 px-4 py-6 sm:px-6">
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

                <div className="mt-6 grid w-full grid-cols-1 gap-3 text-left sm:grid-cols-2">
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
              messages.map((msg, idx) => {
                const isUser = msg.role === "user";
                const isLast = idx === messages.length - 1;
                return (
                  <motion.article
                    key={msg.id}
                    initial={reducedMotion ? false : { opacity: 0, y: 6 }}
                    animate={{ opacity: 1, y: 0 }}
                    transition={{ duration: 0.18, ease: "easeOut" }}
                    className={cn(
                      "flex flex-col gap-2",
                      isUser ? "items-end" : "items-start",
                    )}
                  >
                    {isUser ? (
                      <div className="max-w-[85%] rounded-2xl border border-[var(--border-default)] bg-[var(--surface-2)] px-4 py-2.5 text-[14px] leading-relaxed text-[var(--text-primary)]">
                        {msg.content}
                      </div>
                    ) : (
                      <div className="w-full space-y-2.5">
                        {/* Friday message metadata bar */}
                        <div className="flex flex-wrap items-center gap-2 text-xs text-[var(--text-muted)]">
                          <span className="inline-flex items-center gap-1.5 font-medium text-[var(--text-primary)]">
                            {msg.status === "streaming" ? (
                              <OrbWorking
                                size={18}
                                surface="dark"
                                showCaption={false}
                                speed={1.5}
                                caption="Thinking"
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

                          {msg.fallback && (
                            <Badge variant="warning">Fallback</Badge>
                          )}

                          {typeof msg.recallCount === "number" &&
                            msg.recallCount > 0 && (
                              <Badge variant="info">
                                <Brain className="size-3" strokeWidth={1.5} />
                                <span>{msg.recallCount} recalled</span>
                              </Badge>
                            )}

                          {msg.status === "interrupted" && (
                            <Badge variant="warning">Interrupted</Badge>
                          )}

                          {msg.status === "error" && (
                            <Badge variant="danger">Error</Badge>
                          )}
                        </div>

                        {/* Rich Markdown + Live Artifacts + Clickable Links */}
                        <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--surface-1)]/80 px-4 py-3.5">
                          {msg.content ? (
                            <MessageContent
                              content={msg.content}
                              onOpenArtifact={(art) => setActiveArtifact(art)}
                            />
                          ) : (
                            <span className="font-mono text-xs text-[var(--text-secondary)]">
                              Synthesizing response...
                            </span>
                          )}
                        </div>

                        {/* Message Actions */}
                        {msg.status !== "streaming" && msg.content && (
                          <div className="flex flex-wrap items-center gap-1.5 pl-1">
                            <button
                              type="button"
                              onClick={async () => {
                                try {
                                  await navigator.clipboard.writeText(msg.content);
                                  setCopiedMsgId(msg.id);
                                  window.setTimeout(
                                    () => setCopiedMsgId(null),
                                    1600,
                                  );
                                } catch {
                                  // ignore
                                }
                              }}
                              className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                            >
                              {copiedMsgId === msg.id ? (
                                <Check
                                  className="size-3 text-[#4ade80]"
                                  strokeWidth={1.5}
                                />
                              ) : (
                                <Copy className="size-3" strokeWidth={1.5} />
                              )}
                              <span>
                                {copiedMsgId === msg.id ? "Copied" : "Copy"}
                              </span>
                            </button>

                            {voice.ttsSupported && (
                              <button
                                type="button"
                                onClick={() =>
                                  voice.isSpeaking
                                    ? voice.stopSpeaking()
                                    : voice.speak(msg.content)
                                }
                                className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                              >
                                <Volume2 className="size-3" strokeWidth={1.5} />
                                <span>
                                  {voice.isSpeaking ? "Stop" : "Speak"}
                                </span>
                              </button>
                            )}

                            {isLast && (
                              <button
                                type="button"
                                onClick={handleRegenerate}
                                className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                              >
                                <RefreshCw className="size-3" strokeWidth={1.5} />
                                <span>Regenerate</span>
                              </button>
                            )}

                            <button
                              type="button"
                              onClick={() =>
                                void handlePushMessageToPocketDock(msg)
                              }
                              className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                            >
                              <CheckSquare className="size-3" strokeWidth={1.5} />
                              <span>
                                {pushedMsgId === msg.id
                                  ? "Saved to PocketDock"
                                  : "Save Task"}
                              </span>
                            </button>

                            {onRunSim && lastUserMsg && isLast && (
                              <button
                                type="button"
                                onClick={() => onRunSim(lastUserMsg)}
                                className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                              >
                                <GitBranch className="size-3" strokeWidth={1.5} />
                                <span>Trace Domino</span>
                              </button>
                            )}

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
              })
            )}
            <div ref={bottomRef} />
          </div>
        </ScrollArea>

        {/* Composer */}
        <div className="shrink-0 border-t border-[var(--border-subtle)] bg-[var(--surface-1)]/80 px-4 py-3 sm:px-6">
          <div className="mx-auto flex w-full max-w-3xl flex-col gap-2.5">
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
                    onClick={handleRegenerate}
                    className="font-medium underline underline-offset-2 hover:text-white"
                  >
                    Retry
                  </button>
                  <button
                    type="button"
                    onClick={() => setEngineDrawerOpen(true)}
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
                    toggle: () => setIncludeMemory((p) => !p),
                  },
                  {
                    id: "pulse",
                    label: "Live Pulse",
                    active: includePulse,
                    toggle: () => setIncludePulse((p) => !p),
                  },
                  {
                    id: "graph",
                    label: "Causal Graph",
                    active: includeGraph,
                    toggle: () => setIncludeGraph((p) => !p),
                  },
                  {
                    id: "tasks",
                    label: "PocketDock",
                    active: includeTasks,
                    toggle: () => setIncludeTasks((p) => !p),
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

            <form
              onSubmit={(e) => {
                e.preventDefault();
                void handleSendMessage(draft);
              }}
              className="flex items-end gap-2 rounded-xl border border-[var(--border-default)] bg-[var(--bg-base)] p-2 focus-within:border-[var(--accent-signal)]"
            >
              <textarea
                ref={textareaRef}
                rows={1}
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={handleKeyDown}
                placeholder="Ask Friday anything, request an HTML preview, or tap Voice..."
                aria-label="Message Friday"
                disabled={isStreaming}
                className="max-h-36 min-h-[38px] min-w-0 flex-1 resize-none bg-transparent px-2 py-2 text-[14px] leading-snug text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none disabled:opacity-60"
              />

              <button
                type="button"
                onClick={() => setVoiceOpen(true)}
                aria-label="Open voice mode"
                title="Talk to Friday"
                className="inline-flex size-10 shrink-0 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)] text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
              >
                <AudioLines className="size-4" strokeWidth={1.5} />
              </button>

              {isStreaming ? (
                <button
                  type="button"
                  onClick={handleStopGeneration}
                  aria-label="Stop generating"
                  className="inline-flex h-10 shrink-0 items-center gap-1.5 rounded-lg border border-[var(--status-danger)]/50 bg-[var(--status-danger-bg)] px-3.5 text-[13px] font-medium text-[#fca5a5] transition-colors duration-150 hover:border-[var(--status-danger)]"
                >
                  <Square className="size-3.5" strokeWidth={1.5} />
                  <span>Stop</span>
                </button>
              ) : (
                <button
                  type="submit"
                  disabled={draft.trim().length === 0}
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
      </div>

      {/* Live Split-Screen Artifact Preview Canvas */}
      <ArtifactPreviewDrawer
        artifact={activeArtifact}
        onClose={() => setActiveArtifact(null)}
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
        onSaveProvider={handleSaveProvider}
        onExportActiveThread={handleExportActiveThread}
        onResetAllThreads={handleResetAllThreads}
        onRefreshStatus={() => void refreshChatStatus()}
        onClose={() => setEngineDrawerOpen(false)}
      />
    </div>
  );
}

export default FridayChatView;
