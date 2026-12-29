import * as React from "react";
import { motion } from "motion/react";
import {
  Activity,
  AudioLines,
  Disc3,
  Eye,
  History,
  LayoutGrid,
  MessageSquarePlus,
  Sliders,
  Trash2,
  WifiOff,
  X,
} from "lucide-react";

import type { PinnableCardPayload } from "@/components/chat/AdaptiveResponseBlocks";
import { ArtifactPreviewDrawer } from "@/components/chat/ArtifactPreviewDrawer";
import { ChatComposer, type DraftAttachment } from "@/components/chat/ChatComposer";
import { ChatReferenceDialog } from "@/components/chat/ChatReferenceDialog";
import { ChatMessageRow } from "@/components/chat/ChatMessageRow";
import {
  loadPinboardCards,
  PinboardView,
  savePinboardCards,
  type PinboardCard,
} from "@/components/chat/PinboardView";
export type { DraftAttachment };
import {
  clearChatThreadsStorage,
  createBranchThread,
  createNewThread,
  deriveThreadTitle,
  exportThreadAsMarkdown,
  extractArtifactsFromMarkdown,
  loadChatExecutionLimits,
  loadChatThreads,
  loadProviderOverride,
  saveChatThreads,
  saveChatExecutionLimits,
  saveProviderOverride,
  toChatArtifactMeta,
  type ArtifactPreviewSelection,
  type StoredArtifactPreview,
} from "@/components/chat/chat-storage";
import { EngineSettingsDrawer } from "@/components/chat/EngineSettingsDrawer";
import {
  AsciiDitherBackdrop,
  getBackdropIntensity,
  getCustomBackdropImage,
  setBackdropIntensity,
  setCustomBackdropImage,
} from "@/components/ui/AsciiDitherBackdrop";
import {
  getSpiderCursorEnabled,
  setSpiderCursorEnabled,
} from "@/components/ui/SpiderCrawlerCursor";
import { useFridayVoice } from "@/components/chat/useFridayVoice";
import { useConversationSync } from "@/components/chat/useConversationSync";
import { VoiceSessionOverlay } from "@/components/chat/VoiceSessionOverlay";
import {
  AdvancedMediaLightbox,
  type CroppedInspectPayload,
  type LightboxMediaItem,
} from "@/components/media/AdvancedMediaLightbox";
import { StudioMediaDeck } from "@/components/media/StudioMediaDeck";
import { ScrollArea } from "@/components/ui/scroll-area";
import { useTheme } from "@/contexts/ThemeContext";
import { fridayCharacterController } from "@/character/controller";
import { OrbComposing } from "@/components/ui/thinking-orb";
import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import { nexusApi, requiresCredentialPrompt, type ChatAttachmentPayload } from "@/lib/api";
import { parseMoodDisplay, stripEmojis } from "@/lib/humanize";
import { cn } from "@/lib/utils";
import type {
  ChatAttachmentMeta,
  ChatArtifactMeta,
  ArtifactRecord,
  ChatExecutionLimits,
  ChatMessageRecord,
  ChatProviderOverride,
  ChatReference,
  ChatReferenceDetails,
  DriveFolderTarget,
  CalendarReferenceTarget,
  ChatStatusResponse,
  ChatThread,
  ChatUsageSummaryResponse,
  PulseData,
} from "@/types/nexus";

const DrivePreview = React.lazy(() => import("@/components/google/GoogleDrivePreviewModal"));

export interface FridayChatViewProps {
  pulse: PulseData | null;
  onAuthRequired: () => void;
  onOpenCouncil?: () => void;
  onOpenFolder?: (target: DriveFolderTarget) => void;
  onOpenCalendarEvent?: (target: CalendarReferenceTarget) => void;
  onTasksPushed?: () => void;
  initialDraft?: import("@/types/nexus").ChatDraft | null;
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


function getTimeAwareGreeting(): { headline: string; note: string } {
  const hour = new Date().getHours();
  if (hour >= 5 && hour < 12) {
    return { headline: "Good morning, Bleu.", note: "Fresh morning canvas" };
  }
  if (hour >= 12 && hour < 17) {
    return { headline: "Good afternoon, Bleu.", note: "Midday studio check-in" };
  }
  if (hour >= 17 && hour < 22) {
    return { headline: "Good evening, Bleu.", note: "Evening wind-down & synthesis" };
  }
  return { headline: "Late night clarity, Bleu.", note: "Quiet deep-focus hours" };
}

const VISUAL_STYLE_KEY = "aoi.visualStyle.v1";
const COMPANION_HIDDEN_KEY = "aoi.companionHidden.v1";

export function FridayChatView({
  pulse,
  onAuthRequired,
  onOpenCouncil,
  onOpenFolder,
  onOpenCalendarEvent,
  onTasksPushed,
  initialDraft = null,
  onInitialDraftConsumed,
}: FridayChatViewProps) {
  const reducedMotion = usePrefersReducedMotion();
  const { resolvedTheme } = useTheme();

  const [threads, setThreads] = React.useState<ChatThread[]>(() => {
    const existing = loadChatThreads();
    return existing.length > 0 ? existing : [createNewThread()];
  });
  const [activeThreadId, setActiveThreadId] = React.useState<string>(
    () => threads[0]?.id ?? "",
  );
  const [providerOverride, setProviderOverride] =
    React.useState<ChatProviderOverride>(() => loadProviderOverride());
  const [executionLimits, setExecutionLimits] =
    React.useState<ChatExecutionLimits>(() => loadChatExecutionLimits());
  const [chatStatus, setChatStatus] = React.useState<ChatStatusResponse | null>(
    null,
  );
  const [lightboxMedia, setLightboxMedia] = React.useState<LightboxMediaItem | null>(null);
  const [visualStyle, setVisualStyle] = React.useState<"editorial" | "classic">(() => {
    try {
      return window.localStorage.getItem(VISUAL_STYLE_KEY) === "classic" ? "classic" : "editorial";
    } catch {
      return "editorial";
    }
  });
  const [companionHidden, setCompanionHidden] = React.useState<boolean>(() => {
    try {
      return window.localStorage.getItem(COMPANION_HIDDEN_KEY) === "1";
    } catch {
      return false;
    }
  });
  const [spiderEnabled, setSpiderEnabled] = React.useState<boolean>(() =>
    typeof window !== "undefined" ? getSpiderCursorEnabled() : true,
  );
  const [atelierOpen, setAtelierOpen] = React.useState(false);
  const [backdropIntensity, setBackdropIntensityState] = React.useState<number>(() =>
    typeof window !== "undefined" ? getBackdropIntensity() : 1,
  );
  const [hasCustomBackdrop, setHasCustomBackdrop] = React.useState<boolean>(() =>
    typeof window !== "undefined" ? Boolean(getCustomBackdropImage()) : false,
  );
  const atelierRef = React.useRef<HTMLDivElement | null>(null);
  const atelierFileRef = React.useRef<HTMLInputElement | null>(null);

  // Sync cross-surface events (Ctrl+K Studio toggles, Open in Deck, Pinboard external pins)
  React.useEffect(() => {
    const onSurfaceMode = (e: Event) => {
      const mode = (e as CustomEvent<"chat" | "pinboard" | "deck">).detail;
      if (mode === "chat" || mode === "pinboard" || mode === "deck") {
        setSurfaceMode(mode);
      }
    };
    const onVisualStyleToggle = () => {
      setVisualStyle((prev) => (prev === "editorial" ? "classic" : "editorial"));
    };
    const onSpiderChange = () => setSpiderEnabled(getSpiderCursorEnabled());
    const onBackdropChange = () => {
      setBackdropIntensityState(getBackdropIntensity());
      setHasCustomBackdrop(Boolean(getCustomBackdropImage()));
    };
    const onPinboardSync = () => setPinboardCards(loadPinboardCards());
    window.addEventListener("aoi:chat-surface-mode", onSurfaceMode);
    window.addEventListener("aoi:toggle-visual-style", onVisualStyleToggle);
    window.addEventListener("aoi:spider-cursor-change", onSpiderChange);
    window.addEventListener("aoi:backdrop-change", onBackdropChange);
    window.addEventListener("aoi:pinboard-change", onPinboardSync);
    return () => {
      window.removeEventListener("aoi:chat-surface-mode", onSurfaceMode);
      window.removeEventListener("aoi:toggle-visual-style", onVisualStyleToggle);
      window.removeEventListener("aoi:spider-cursor-change", onSpiderChange);
      window.removeEventListener("aoi:backdrop-change", onBackdropChange);
      window.removeEventListener("aoi:pinboard-change", onPinboardSync);
    };
  }, []);

  React.useEffect(() => {
    if (!atelierOpen) return;
    const onDown = (e: MouseEvent) => {
      if (atelierRef.current && !atelierRef.current.contains(e.target as Node)) {
        setAtelierOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setAtelierOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [atelierOpen]);
  const [savedBrainMsgId, setSavedBrainMsgId] = React.useState<string | null>(null);
  const [surfaceMode, setSurfaceMode] = React.useState<"chat" | "pinboard" | "deck">("chat");
  const [pinboardCards, setPinboardCards] = React.useState<PinboardCard[]>(() =>
    loadPinboardCards(),
  );
  const [pinToast, setPinToast] = React.useState<string | null>(null);
  const [responseMode, setResponseMode] = React.useState<"simple" | "auto" | "thinking">(() => {
    try {
      const saved = window.localStorage.getItem("aoi_chat_response_mode");
      if (saved === "simple" || saved === "auto" || saved === "thinking") return saved;
    } catch {
      // ignore storage errors
    }
    return "auto";
  });

  const handleChangeResponseMode = React.useCallback((next: "simple" | "auto" | "thinking") => {
    setResponseMode(next);
    try {
      window.localStorage.setItem("aoi_chat_response_mode", next);
    } catch {
      // ignore storage errors
    }
  }, []);

  const handleUpdatePinboard = React.useCallback((next: PinboardCard[]) => {
    setPinboardCards(next);
    savePinboardCards(next);
  }, []);

  const handleBranchFromMessage = React.useCallback(
    (msgId: string) => {
      const current = threads.find((t) => t.id === activeThreadId);
      if (!current) return;
      const branched = createBranchThread(current, msgId, true);
      setThreads((prev) => [branched, ...prev]);
      setActiveThreadId(branched.id);
      setPinToast("Created hypothetical branch (original thread preserved)");
      window.setTimeout(() => setPinToast(null), 2400);
    },
    [activeThreadId, threads],
  );

  const handleOpenParentThread = React.useCallback(() => {
    const current = threads.find((t) => t.id === activeThreadId);
    if (!current?.parentThreadId) return;
    const exists = threads.some((t) => t.id === current.parentThreadId);
    if (exists) {
      setActiveThreadId(current.parentThreadId);
    }
  }, [activeThreadId, threads]);

  const handlePinCard = React.useCallback((payload: PinnableCardPayload) => {
    setPinboardCards((prev) => {
      const nextCard: PinboardCard = {
        ...payload,
        id: `pin-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
        lane: payload.lane || "Explore",
        priority: false,
        done: false,
        createdAt: Date.now(),
      };
      const next = [nextCard, ...prev].slice(0, 120);
      savePinboardCards(next);
      return next;
    });
    setPinToast(`Pinned "${payload.title.slice(0, 36)}"`);
    window.setTimeout(() => setPinToast(null), 2200);
  }, []);

  React.useEffect(() => {
    if (typeof document === "undefined") return;
    document.documentElement.dataset.visualStyle = visualStyle;
    try {
      window.localStorage.setItem(VISUAL_STYLE_KEY, visualStyle);
    } catch {
      // ignore storage errors
    }
  }, [visualStyle]);

  React.useEffect(() => {
    try {
      window.localStorage.setItem(COMPANION_HIDDEN_KEY, companionHidden ? "1" : "0");
    } catch {
      // ignore storage errors
    }
  }, [companionHidden]);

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
  const voiceOpenRef = React.useRef(voiceOpen);
  const handsFreeRef = React.useRef(handsFree);
  React.useEffect(() => {
    voiceOpenRef.current = voiceOpen;
  }, [voiceOpen]);
  React.useEffect(() => {
    handsFreeRef.current = handsFree;
  }, [handsFree]);
  const [activeArtifact, setActiveArtifact] =
    React.useState<ArtifactPreviewSelection | null>(null);
  const [artifactDraft, setArtifactDraft] = React.useState<import("@/types/nexus").ChatDraft | null>(null);
  const [copiedMsgId, setCopiedMsgId] = React.useState<string | null>(null);
  const [pushedMsgId, setPushedMsgId] = React.useState<string | null>(null);
  const [cloudSyncState, setCloudSyncState] = React.useState<"synced" | "local">("local");
  const cloudHydratedRef = React.useRef(false);
  const lastSyncedThreadSigRef = React.useRef<Map<string, string>>(new Map());
  const isJsdomEnv =
    typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent);

  const threadSignature = React.useCallback((t: ChatThread): string => {
    const last = t.messages[t.messages.length - 1];
    return `${t.id}|${t.title}|${t.updatedAt}|${t.messages.length}|${last?.id ?? ""}|${last?.status ?? ""}|${last?.content?.length ?? 0}|${last?.personalNote ?? ""}`;
  }, []);

  const abortRef = React.useRef<AbortController | null>(null);
  const bottomRef = React.useRef<HTMLDivElement>(null);
  const textareaRef = React.useRef<HTMLTextAreaElement>(null);
  const sendMessageRef = React.useRef<
    ((text: string, opts?: { fromVoice?: boolean }) => Promise<void>) | null
  >(null);

  const voice = useFridayVoice({
    onFinalTranscript: (spokenText) => {
      if (convSyncRef.current?.shouldRouteUtterance(spokenText)) {
        void convSyncRef.current.submitUtterance(spokenText).then((res) => {
          if (!res.ok) void sendMessageRef.current?.(spokenText, { fromVoice: true });
        });
        return;
      }
      void sendMessageRef.current?.(spokenText, { fromVoice: true });
    },
  });

  const convSync = useConversationSync({
    enabled: !isJsdomEnv,
    conversationId: activeThreadId || undefined,
    onSpokenDialogue: (dlg) => {
      if (voice.autoSpeak && dlg.spoken_text) {
        if (dlg.preempt_progress) {
          voice.stopSpeaking("preempted");
        }
        voice.speak(dlg.spoken_text, undefined, { responseId: dlg.response_id });
      }
    },
    onInterrupted: () => {
      // Cross-surface barge-in sync: interrupting on Desktop Notch immediately stops Web TTS!
      voice.stopSpeaking("remote_barge_in");
    },
    onTurnRecorded: (turn) => {
      // Mirror Notch/desktop-originated turns into the active Web thread with strict turn_id deduplication
      if (turn.source === "aoi_web") return;
      const msgId = `coord-turn-${turn.turn_id}`;
      setThreads((prev) =>
        prev.map((t) => {
          if (t.id !== activeThreadId) return t;
          if (t.messages.some((m) => m.id === msgId)) return t;
          return {
            ...t,
            updatedAt: Math.max(t.updatedAt, turn.timestamp_ms || Date.now()),
            messages: [
              ...t.messages,
              {
                id: msgId,
                role: turn.role,
                content: turn.content,
                createdAt: turn.timestamp_ms || Date.now(),
                status: "done" as const,
              },
            ],
          };
        }),
      );
    },
  });
  const convSyncRef = React.useRef(convSync);
  convSyncRef.current = convSync;

  // Isolate voice playback sessions across conversation switches
  const prevVoiceThreadRef = React.useRef(activeThreadId);
  React.useEffect(() => {
    if (prevVoiceThreadRef.current !== activeThreadId) {
      prevVoiceThreadRef.current = activeThreadId;
      voice.resetVoiceSession(activeThreadId);
    }
  }, [activeThreadId, voice.resetVoiceSession]);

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
          for (const rt of res.threads) {
            lastSyncedThreadSigRef.current.set(rt.id, threadSignature(rt));
          }
          setThreads((prev) => {
            const byId = new Map<string, ChatThread>();
            for (const t of prev) byId.set(t.id, t);
            let changed = false;
            for (const remote of res.threads) {
              const ex = byId.get(remote.id);
              if (
                !ex ||
                (remote.messages.length > ex.messages.length) ||
                (remote.updatedAt > ex.updatedAt && threadSignature(remote) !== threadSignature(ex))
              ) {
                byId.set(remote.id, remote);
                changed = true;
              }
            }
            if (!changed) return prev;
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
  }, [isJsdomEnv, threadSignature]);

  // Cross-interface live merge: when returning to AOI Web from Friday Desktop / Notch, pull latest canonical turns
  React.useEffect(() => {
    if (isJsdomEnv) return;
    let lastPull = 0;
    let pullTimer: number | null = null;
    const pullLatest = async () => {
      if (document.visibilityState === "hidden") return;
      const now = Date.now();
      if (now - lastPull < 4000) return;
      lastPull = now;
      try {
        const res = await nexusApi.fetchChatThreads();
        if (!res.threads || res.threads.length === 0) return;
        for (const rt of res.threads) {
          lastSyncedThreadSigRef.current.set(rt.id, threadSignature(rt));
        }
        setThreads((prev) => {
          const byId = new Map<string, ChatThread>();
          for (const t of prev) byId.set(t.id, t);
          let changed = false;
          for (const remote of res.threads) {
            const local = byId.get(remote.id);
            const remoteSig = threadSignature(remote);
            const localSig = local ? threadSignature(local) : "";
            if (
              !local ||
              (remoteSig !== localSig &&
                (remote.updatedAt > local.updatedAt || remote.messages.length > local.messages.length))
            ) {
              byId.set(remote.id, remote);
              changed = true;
            }
          }
          if (!changed) return prev;
          return Array.from(byId.values()).sort((a, b) => b.updatedAt - a.updatedAt);
        });
      } catch {
        // Stay silent when offline
      }
    };
    const schedulePull = () => {
      if (pullTimer !== null) return;
      pullTimer = window.setTimeout(() => {
        pullTimer = null;
        lastPull = 0;
        void pullLatest();
      }, 300);
    };
    const onVis = () => {
      if (document.visibilityState === "visible") void pullLatest();
    };
    const onFocus = () => void pullLatest();
    document.addEventListener("visibilitychange", onVis);
    window.addEventListener("focus", onFocus);

    // Real-time cross-surface thread SSE stream (Android / Desktop -> Web live updates)
    const sseController = new AbortController();
    let sseStopped = false;
    let lastSeq: number | undefined = undefined;
    const runThreadSse = async () => {
      let backoffMs = 2000;
      while (!sseStopped && !sseController.signal.aborted) {
        try {
          await nexusApi.streamChatThreadEvents({
            sinceSeq: lastSeq,
            signal: sseController.signal,
            onEvent: (eventName, data) => {
              const seqVal = Number(data?.seq ?? data?.latest_seq ?? 0);
              if (Number.isFinite(seqVal) && seqVal > (lastSeq ?? 0)) {
                lastSeq = seqVal;
              }
              if (eventName === "thread_updated" || eventName === "thread_deleted") {
                schedulePull();
              }
              backoffMs = 2000;
            },
          });
        } catch {
          if (sseStopped || sseController.signal.aborted) break;
        }
        await new Promise((resolve) => window.setTimeout(resolve, backoffMs));
        backoffMs = Math.min(30000, backoffMs * 2);
      }
    };
    void runThreadSse();

    return () => {
      sseStopped = true;
      sseController.abort();
      if (pullTimer !== null) window.clearTimeout(pullTimer);
      document.removeEventListener("visibilitychange", onVis);
      window.removeEventListener("focus", onFocus);
    };
  }, [isJsdomEnv, threadSignature]);

  const [usageSummary, setUsageSummary] =
    React.useState<ChatUsageSummaryResponse | null>(null);
  const [usagePanelOpen, setUsagePanelOpen] = React.useState(false);

  const refreshUsageSummary = React.useCallback(
    async (tid?: string) => {
      if (isJsdomEnv) return;
      try {
        const res = await nexusApi.fetchChatUsage(tid || activeThreadId);
        if (res.ok) setUsageSummary(res);
      } catch {
        // Ignore offline usage fetch errors
      }
    },
    [activeThreadId, isJsdomEnv],
  );

  React.useEffect(() => {
    void refreshUsageSummary(activeThreadId);
  }, [activeThreadId, refreshUsageSummary]);

  // Persist threads safely after streaming completes (localStorage + debounced VPS SQLite sync, skipping unchanged/server-echo threads)
  React.useEffect(() => {
    if (isStreaming) return;
    saveChatThreads(threads);
    if (isJsdomEnv || !cloudHydratedRef.current) return;
    const target = threads.find((t) => t.id === activeThreadId) ?? threads[0];
    if (!target || target.messages.length === 0) return;
    const sig = threadSignature(target);
    if (lastSyncedThreadSigRef.current.get(target.id) === sig) return;
    const timer = window.setTimeout(() => {
      lastSyncedThreadSigRef.current.set(target.id, sig);
      void nexusApi
        .upsertChatThread(target)
        .then(() => setCloudSyncState("synced"))
        .catch(() => {
          lastSyncedThreadSigRef.current.delete(target.id);
          setCloudSyncState("local");
        });
    }, 600);
    return () => window.clearTimeout(timer);
  }, [threads, activeThreadId, isStreaming, isJsdomEnv, threadSignature]);

  // Sync live chat & voice lifecycle into the authoritative Friday mascot controller
  const activeMascotSpeechIdRef = React.useRef<string | null>(null);
  React.useEffect(() => {
    if (!isOnline) {
      fridayCharacterController.dispatchEvent({ type: "system.offline" });
      return;
    }
    fridayCharacterController.dispatchEvent({ type: "system.online" });
    if (voice.isSpeaking) {
      if (!activeMascotSpeechIdRef.current) {
        activeMascotSpeechIdRef.current = `voice-${Date.now()}`;
        fridayCharacterController.startSpeaking(activeMascotSpeechIdRef.current);
      }
      return;
    }
    if (activeMascotSpeechIdRef.current) {
      fridayCharacterController.stopSpeaking(
        activeMascotSpeechIdRef.current,
        voice.isListening ? "listening" : "idle",
      );
      activeMascotSpeechIdRef.current = null;
    }
    if (voice.isListening) {
      fridayCharacterController.dispatchEvent({ type: "chat.listening" });
    } else if (isStreaming) {
      fridayCharacterController.dispatchEvent({ type: "chat.response_started" });
    } else if (streamError) {
      fridayCharacterController.dispatchEvent({ type: "chat.error", reason: "Stream error" });
    } else {
      const st = fridayCharacterController.getSnapshot().state;
      if (st === "thinking" || st === "listening") {
        fridayCharacterController.dispatchEvent({ type: "chat.response_completed" });
      }
    }
  }, [isOnline, voice.isSpeaking, voice.isListening, isStreaming, streamError]);

  React.useEffect(() => {
    if (voice.isSpeaking && activeMascotSpeechIdRef.current) {
      fridayCharacterController.updateSpeechLevel(activeMascotSpeechIdRef.current, voice.audioLevel);
    }
  }, [voice.isSpeaking, voice.audioLevel]);

  // Notice long-running responses (>8s) and throttled user typing activity
  React.useEffect(() => {
    if (!isStreaming) return;
    const slowTimer = window.setTimeout(() => {
      fridayCharacterController.dispatchEvent({ type: "chat.slow_response" });
    }, 8000);
    return () => window.clearTimeout(slowTimer);
  }, [isStreaming]);

  // Throttled user typing awareness via DOM input event on composer textarea (zero React re-renders)
  React.useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    let lastBeat = 0;
    const onInput = () => {
      if (!el.value.trim()) return;
      const now = Date.now();
      if (now - lastBeat >= 1500) {
        lastBeat = now;
        fridayCharacterController.dispatchEvent({ type: "chat.typing" });
      }
    };
    el.addEventListener("input", onInput, { passive: true });
    return () => el.removeEventListener("input", onInput);
  }, []);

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

  const [activeReference, setActiveReference] = React.useState<{
    reference: ChatReference;
    details?: ChatReferenceDetails;
    error?: string;
  } | null>(null);
  const referenceRequest = React.useRef<AbortController | null>(null);
  React.useEffect(() => () => referenceRequest.current?.abort(), []);

  const closeReference = React.useCallback(() => {
    referenceRequest.current?.abort();
    setActiveReference(null);
  }, []);

  const handleOpenReference = React.useCallback(async (reference: ChatReference) => {
    referenceRequest.current?.abort();
    const controller = new AbortController();
    referenceRequest.current = controller;
    setActiveReference({ reference });
    try {
      const details = await nexusApi.resolveChatReference(reference, controller.signal);
      if (controller.signal.aborted) return;
      if (details.file?.is_folder && onOpenFolder) {
        closeReference();
        onOpenFolder({
          accountKey: reference.account_key,
          breadcrumbs: [
            ...(details.breadcrumbs ?? []),
            { id: details.file.id, name: details.file.name },
          ],
        });
      } else if (details.artifact) {
        closeReference();
        handleOpenArtifact({
          ...toChatArtifactMeta(details.artifact), source: "stored",
          threadId: details.artifact.conversation_id,
        });
      } else {
        setActiveReference({ reference, details });
      }
    } catch (err) {
      if (controller.signal.aborted) return;
      if (requiresCredentialPrompt(err)) onAuthRequired();
      setActiveReference({ reference, error: err instanceof Error ? err.message : "Source unavailable." });
    }
  }, [closeReference, handleOpenArtifact, onAuthRequired, onOpenFolder]);

  const askAboutReference: import("@/types/nexus").AskFriday = (text, context) => {
    closeReference();
    setArtifactDraft({ id: makeMessageId(), text, context });
  };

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
    voice.stopSpeaking("user_stopped");
    fridayCharacterController.dispatchEvent({ type: "chat.response_interrupted" });
    abortRef.current = null;
    setIsStreaming(false);
  }, [voice.stopSpeaking]);

  const handleSendMessage = React.useCallback(
    async (
      rawText: string,
      opts?: {
        fromVoice?: boolean;
        replaceLastAssistant?: boolean;
        attachments?: DraftAttachment[];
        selectedContext?: import("@/types/nexus").ChatContextLocator;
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
            selectedContext: opts?.selectedContext,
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
          id: m.id,
          created_at_ms: m.createdAt,
        }));

      const controller = new AbortController();
      abortRef.current = controller;
      setIsStreaming(true);
      if (trimmed) {
        fridayCharacterController.dispatchEvent({ type: "chat.message_sent", text: trimmed });
      }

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
        if (voiceOpenRef.current && handsFreeRef.current && voice.sttSupported) {
          void voice.startListening();
        }
      };

      let currentTurnId: string | undefined;
      try {
        await nexusApi.streamChat(
          {
            messages: apiMessages,
            attachments: apiAttachments,
            selected_context: opts?.selectedContext,
            include_memory: includeMemory,
            include_pulse: includePulse,
            include_graph: includeGraph,
            include_tasks: includeTasks,
            voice_mode: voiceOpen || Boolean(opts?.fromVoice),
            response_mode: responseMode,
            max_model_calls: responseMode === "thinking" ? 7 : responseMode === "simple" ? 3 : executionLimits.max_model_calls,
            max_output_tokens: responseMode === "thinking" ? 10240 : responseMode === "simple" ? 1600 : executionLimits.max_output_tokens,
            max_seconds: responseMode === "thinking" ? 220 : executionLimits.max_seconds,
            session_id: `aoi-${threadId.slice(0, 24)}`,
            thread_id: threadId,
            is_regenerate: Boolean(opts?.replaceLastAssistant),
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
            } else if (event.type === "reference") {
              const { turn_id: turnId, ...reference } = event.data;
              if (!currentTurnId || turnId !== currentTurnId || reference.conversation_id !== threadId) return;
              updateThreadMessages(threadId, (prev) =>
                prev.map((message) => {
                  if (message.id !== assistantId) return message;
                  const current = message.references ?? [];
                  return current.some((item) => item.id === reference.id)
                    ? message
                    : { ...message, references: [...current, reference] };
                }),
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
              // Notify Friday mascot on first meaningful chunk and at sentence/paragraph boundaries (never per-token)
              if (
                accumulated.length >= 18 &&
                (accumulated.length <= 42 || /[.!?\n]\s*$/.test(event.data.text))
              ) {
                fridayCharacterController.dispatchEvent({
                  type: "chat.answer_chunk",
                  text: accumulated,
                });
              }
            } else if (event.type === "done") {
              cancelPendingFlush();
              const finalContent = event.data.full_text || accumulated;
              accumulated = finalContent;
              fridayCharacterController.dispatchEvent({
                type: "chat.response_completed",
                text: finalContent,
              });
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
                        usage: event.data.usage,
                        status: "done",
                      }
                    : m,
                ),
              );
              void refreshUsageSummary(threadId);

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

              // Single consistent voice synthesis per reply with responseId deduplication & session isolation
              if (shouldAutoSpeak && (voiceOpenRef.current || Boolean(opts?.fromVoice))) {
                voice.speak(finalContent, finishVoiceCallback, {
                  responseId: assistantId,
                  sessionId: threadId,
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
        } else if (requiresCredentialPrompt(error)) {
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
      executionLimits,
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
    void handleSendMessage(lastUser.content, { replaceLastAssistant: true, selectedContext: lastUser.selectedContext });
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
        if (requiresCredentialPrompt(err)) {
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

  const handleSaveExecutionLimits = (next: ChatExecutionLimits) => {
    setExecutionLimits(next);
    saveChatExecutionLimits(next);
  };

  const handleSaveMessageToBrain = React.useCallback(
    async (msg: ChatMessageRecord) => {
      const clean = stripEmojis(msg.content).trim();
      if (!clean) return;
      try {
        const firstLine = clean
          .split("\n")[0]
          .replace(/^[#*\-\s]+/, "")
          .replace(/[^a-zA-Z0-9\s_-]/g, "")
          .trim()
          .slice(0, 48);
        const filename = `${(firstLine || "friday-note").toLowerCase().replace(/\s+/g, "-")}.md`;
        const b64 = btoa(unescape(encodeURIComponent(clean)));
        await nexusApi.uploadBrainNote({
          filename,
          data_base64: `data:text/markdown;base64,${b64}`,
          folder_label: "Friday Saves",
        });
        setSavedBrainMsgId(msg.id);
        window.setTimeout(
          () => setSavedBrainMsgId((prev) => (prev === msg.id ? null : prev)),
          2400,
        );
      } catch (err) {
        if (requiresCredentialPrompt(err)) {
          onAuthRequired();
        }
      }
    },
    [onAuthRequired],
  );

  const handleUpdateMessageNote = React.useCallback(
    (msgId: string, note: string) => {
      if (!activeThread) return;
      setThreads((prev) =>
        prev.map((th) =>
          th.id !== activeThread.id
            ? th
            : {
                ...th,
                messages: th.messages.map((m) =>
                  m.id === msgId ? { ...m, personalNote: note || undefined } : m,
                ),
              },
        ),
      );
    },
    [activeThread],
  );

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
    (text: string, attachments?: DraftAttachment[], context?: import("@/types/nexus").ChatContextSelection) => {
      const selectedContext = context && { kind: context.kind, source_id: context.source_id, account_key: context.account_key };
      void handleSendMessage(text, { attachments, selectedContext });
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
        {/* Floating Sculpted Studio Top Dock */}
        <header className="flex shrink-0 items-center justify-between gap-2 px-3 py-2 sm:px-5">
          <div className="floating-studio-dock flex min-w-0 flex-1 flex-wrap items-center justify-between gap-2 rounded-2xl px-2.5 py-1.5 lg:flex-nowrap">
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
              {!companionHidden && (
                <OrbComposing
                  size={26}
                  surface="dark"
                  showCaption={false}
                  speed={voice.isListening || isStreaming ? 1.55 : 0.75}
                  caption="Friday"
                />
              )}
              <span className="truncate text-[13px] font-medium text-[var(--text-primary)]">
                Friday
              </span>
              <span className="truncate text-xs text-[var(--text-secondary)]">
                · {mood.title}
              </span>
              <span
                title={`Active AI: ${activeModelTitle} (${engineLabel}) · Active Voice: ${voice.activeVoiceLabel} [${voice.ttsBackend.toUpperCase()}]${voice.openclawSynced ? " · Synced with OpenClaw" : ""}`}
                className="inline-flex max-w-[380px] items-center gap-1.5 truncate rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2.5 py-0.5 text-[11px] text-[var(--text-secondary)] xl:max-w-[480px]"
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

          <div className="flex flex-wrap items-center gap-1.5 lg:shrink-0 lg:flex-nowrap lg:gap-2">
            <div className="inline-flex h-8 items-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-0.5 text-[11px]">
              <button
                type="button"
                onClick={() => setSurfaceMode("chat")}
                aria-pressed={surfaceMode === "chat"}
                className={cn(
                  "rounded-md px-2.5 py-1 transition-colors",
                  surfaceMode === "chat"
                    ? "bg-[var(--surface-2)] font-medium text-[var(--text-primary)]"
                    : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                )}
              >
                Chat
              </button>
              <button
                type="button"
                onClick={() => setSurfaceMode("pinboard")}
                aria-pressed={surfaceMode === "pinboard"}
                className={cn(
                  "inline-flex items-center gap-1 rounded-md px-2.5 py-1 transition-colors",
                  surfaceMode === "pinboard"
                    ? "bg-[var(--editorial-warm-soft)] font-medium text-[var(--editorial-warm)]"
                    : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                )}
              >
                <LayoutGrid className="size-3" />
                <span>Pinboard</span>
                {pinboardCards.length > 0 && (
                  <span className="font-mono text-[10px] opacity-80">
                    {pinboardCards.length}
                  </span>
                )}
              </button>
              <button
                type="button"
                onClick={() => setSurfaceMode("deck")}
                aria-pressed={surfaceMode === "deck"}
                className={cn(
                  "inline-flex items-center gap-1 rounded-md px-2.5 py-1 transition-colors",
                  surfaceMode === "deck"
                    ? "bg-[var(--accent-muted)] font-medium text-[var(--accent-soft)]"
                    : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                )}
              >
                <Disc3 className="size-3" />
                <span>Deck</span>
              </button>
            </div>

            {pinToast && (
              <span
                role="status"
                className="hidden rounded-md border border-[var(--editorial-warm)]/40 bg-[var(--editorial-warm-soft)] px-2 py-1 font-mono text-[10.5px] text-[var(--editorial-warm)] xl:inline-flex"
              >
                {pinToast}
              </span>
            )}

            <div ref={atelierRef} className="relative">
              <button
                type="button"
                onClick={() => setAtelierOpen((o) => !o)}
                aria-expanded={atelierOpen}
                aria-label="Open Studio Atelier controls"
                title="Studio style, Friday Core, Spider Crawler & Backdrop controls"
                className={cn(
                  "inline-flex h-8 items-center gap-1.5 rounded-lg border px-2.5 font-mono text-[10.5px] transition-colors",
                  atelierOpen
                    ? "border-[var(--accent-signal)]/55 bg-[var(--accent-muted)] text-[var(--accent-soft)]"
                    : "border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-secondary)] hover:border-[var(--border-default)] hover:text-[var(--text-primary)]",
                )}
              >
                <span>{visualStyle === "editorial" ? "Studio" : "Classic"}</span>
                <span className="text-[9px] opacity-70">▾</span>
              </button>

              {atelierOpen && (
                <div
                  role="dialog"
                  aria-label="Studio Atelier controls"
                  className="absolute right-0 top-10 z-50 w-64 rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)]/98 p-3 shadow-2xl backdrop-blur-md"
                >
                  <input
                    ref={atelierFileRef}
                    type="file"
                    accept="image/*"
                    className="hidden"
                    onChange={(e) => {
                      const file = e.target.files?.[0];
                      if (file && file.type.startsWith("image/")) {
                        const reader = new FileReader();
                        reader.onload = () => {
                          if (typeof reader.result === "string") {
                            setCustomBackdropImage(reader.result);
                            setHasCustomBackdrop(true);
                          }
                        };
                        reader.readAsDataURL(file);
                      }
                      e.target.value = "";
                    }}
                  />
                  <div className="mb-2.5 flex items-center justify-between border-b border-[var(--border-subtle)] pb-2">
                    <span className="font-hand text-[18px] leading-none text-[var(--accent-soft)]">
                      studio atelier
                    </span>
                    <span className="font-mono text-[9.5px] uppercase tracking-[0.14em] text-[var(--text-muted)]">
                      Ctrl+K
                    </span>
                  </div>

                  <div className="space-y-2 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[var(--text-secondary)]">Visual Style</span>
                      <button
                        type="button"
                        onClick={() =>
                          setVisualStyle((prev) =>
                            prev === "editorial" ? "classic" : "editorial",
                          )
                        }
                        className="rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2 py-0.5 font-mono text-[10.5px] text-[var(--text-primary)] hover:border-[var(--accent-signal)]/50"
                      >
                        {visualStyle === "editorial" ? "Editorial" : "Classic"}
                      </button>
                    </div>

                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[var(--text-secondary)]">Friday Core</span>
                      <button
                        type="button"
                        onClick={() => setCompanionHidden((prev) => !prev)}
                        aria-pressed={!companionHidden}
                        className={cn(
                          "rounded-md border px-2 py-0.5 font-mono text-[10.5px]",
                          !companionHidden
                            ? "border-[var(--accent-signal)]/45 bg-[var(--accent-muted)] text-[var(--accent-soft)]"
                            : "border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-muted)]",
                        )}
                      >
                        {companionHidden ? "Off" : "On"}
                      </button>
                    </div>

                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[var(--text-secondary)]">Spider Crawler</span>
                      <button
                        type="button"
                        onClick={() => {
                          const next = !spiderEnabled;
                          setSpiderEnabled(next);
                          setSpiderCursorEnabled(next);
                        }}
                        aria-pressed={spiderEnabled}
                        className={cn(
                          "rounded-md border px-2 py-0.5 font-mono text-[10.5px]",
                          spiderEnabled
                            ? "border-[var(--accent-signal)]/45 bg-[var(--accent-muted)] text-[var(--accent-soft)]"
                            : "border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-muted)]",
                        )}
                      >
                        {spiderEnabled ? "On" : "Off"}
                      </button>
                    </div>

                    <div className="border-t border-[var(--border-subtle)] pt-2">
                      <div className="mb-1 flex items-center justify-between">
                        <span className="text-[var(--text-secondary)]">Backdrop Intensity</span>
                        <span className="font-mono-tabular text-[10.5px] text-[var(--text-muted)]">
                          {Math.round(backdropIntensity * 100)}%
                        </span>
                      </div>
                      <input
                        type="range"
                        min={0}
                        max={140}
                        step={5}
                        aria-label="Backdrop intensity"
                        value={Math.round(backdropIntensity * 100)}
                        onChange={(e) => {
                          const next = Number(e.target.value) / 100;
                          setBackdropIntensityState(next);
                          setBackdropIntensity(next);
                        }}
                        className="h-1.5 w-full cursor-pointer accent-[#3b82f6]"
                      />
                    </div>

                    <div className="flex items-center gap-1.5 pt-1">
                      <button
                        type="button"
                        onClick={() => atelierFileRef.current?.click()}
                        className="flex-1 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2 py-1 font-mono text-[10.5px] text-[var(--text-secondary)] hover:border-white/25 hover:text-[var(--text-primary)]"
                      >
                        Swap Photo
                      </button>
                      {hasCustomBackdrop && (
                        <button
                          type="button"
                          onClick={() => {
                            setCustomBackdropImage(null);
                            setHasCustomBackdrop(false);
                          }}
                          className="rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2 py-1 font-mono text-[10.5px] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                        >
                          Reset
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              )}
            </div>
            {latestThreadArtifact && !activeArtifact && (
              <button
                type="button"
                onClick={() => handleOpenArtifact(latestThreadArtifact)}
                className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--accent-signal)]/40 bg-[var(--accent-muted)] px-2.5 text-xs font-medium text-[var(--accent-soft)] transition-colors duration-150 hover:border-[var(--accent-signal)] hover:text-[var(--text-primary)]"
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
              className="hidden h-8 max-w-[168px] rounded-lg border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-2 font-mono text-[11px] font-semibold text-[var(--text-primary)] shadow-[2px_2px_0_var(--memphis-shadow)] focus:border-[var(--memphis-cobalt)] focus:outline-none sm:block"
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
              onClick={() => {
                setUsagePanelOpen((prev) => !prev);
                void refreshUsageSummary(activeThreadId);
              }}
              aria-expanded={usagePanelOpen}
              aria-label="Toggle token usage summary"
              title="Conversation, daily, and monthly token usage"
              className={cn(
                "inline-flex h-8 items-center gap-1.5 rounded-lg border-2 border-[var(--memphis-ink-border)] px-2.5 font-mono-tabular text-[11px] font-bold shadow-[2px_2px_0_var(--memphis-shadow)] transition-all duration-150 hover:-translate-x-[1px] hover:-translate-y-[1px] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none",
                usagePanelOpen
                  ? "bg-[var(--memphis-mustard)] text-[#171717]"
                  : "bg-[var(--surface-1)] text-[var(--text-primary)] hover:bg-[var(--surface-2)]",
              )}
            >
              <Activity className="size-3.5 text-[var(--text-muted)]" strokeWidth={1.5} />
              <span className="hidden sm:inline">
                {usageSummary?.today?.total_tokens
                  ? `${usageSummary.today.total_tokens >= 1000 ? `${(usageSummary.today.total_tokens / 1000).toFixed(1)}k` : usageSummary.today.total_tokens} today`
                  : "Usage"}
              </span>
            </button>

            <button
              type="button"
              onClick={() => setEngineDrawerOpen(true)}
              aria-label="Open Friday engine and fallback settings"
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-2.5 font-mono text-[11px] font-bold text-[var(--text-primary)] shadow-[2px_2px_0_var(--memphis-shadow)] transition-all duration-150 hover:-translate-x-[1px] hover:-translate-y-[1px] hover:bg-[var(--surface-2)] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none"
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
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-cobalt)] px-3 font-mono text-[11px] font-bold uppercase tracking-wider text-white shadow-[2px_2px_0_var(--memphis-shadow)] transition-all duration-150 hover:-translate-x-[1px] hover:-translate-y-[1px] hover:shadow-[3px_3px_0_var(--memphis-shadow)] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none"
            >
              <AudioLines className="size-3.5 text-white" strokeWidth={2.2} />
              <span>Voice</span>
            </button>
          </div>
          </div>
        </header>

        {/* Collapsible Persistent Token Usage Strip */}
        {usagePanelOpen && usageSummary && (
          <div className="shrink-0 border-b border-[var(--border-subtle)] bg-[var(--surface-1)]/90 px-2.5 py-3 text-xs sm:px-4 lg:px-5">
            <div className="flex w-full flex-col gap-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-medium text-[var(--text-primary)]">
                  Token Usage Ledger (WIB · {usageSummary.date_wib})
                </span>
                <div className="flex items-center gap-3 text-[11px] text-[var(--text-muted)]">
                  <span>Cached tokens are tracked separately and never double-counted</span>
                  <button
                    type="button"
                    onClick={() => setUsagePanelOpen(false)}
                    className="text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                  >
                    Close
                  </button>
                </div>
              </div>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                {[
                  { label: "This Conversation", b: usageSummary.conversation },
                  { label: "Today (WIB)", b: usageSummary.today },
                  { label: `Month (${usageSummary.month_wib})`, b: usageSummary.month },
                ].map(({ label, b }) => (
                  <div
                    key={label}
                    className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/70 px-3 py-2 font-mono-tabular"
                  >
                    <div className="font-sans text-[11px] text-[var(--text-muted)]">{label}</div>
                    <div className="mt-0.5 text-sm font-semibold text-[var(--text-primary)]">
                      {(b?.total_tokens ?? 0).toLocaleString()} tok
                    </div>
                    <div className="mt-0.5 text-[10px] text-[var(--text-secondary)]">
                      In {(b?.prompt_tokens ?? 0).toLocaleString()} (cached{" "}
                      {(b?.cached_tokens ?? 0).toLocaleString()}) · Out{" "}
                      {(b?.completion_tokens ?? 0).toLocaleString()}
                    </div>
                    <div className="mt-0.5 text-[10px] text-[var(--text-muted)]">
                      {b?.turns ?? 0} turns · {b?.model_calls ?? 0} calls ·{" "}
                      {b?.cost_status === "known" && b.cost_usd != null
                        ? `$${b.cost_usd.toFixed(4)}`
                        : "Cost N/A"}
                    </div>
                  </div>
                ))}
              </div>
              {usageSummary.by_source_month.length > 0 && (
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1 font-mono-tabular text-[11px] text-[var(--text-muted)]">
                  <span className="font-sans text-[var(--text-secondary)]">Month by source:</span>
                  {usageSummary.by_source_month.map((s) => (
                    <span key={s.source}>
                      {s.source}: {s.total_tokens.toLocaleString()} ({s.turns})
                    </span>
                  ))}
                </div>
              )}
            </div>
          </div>
        )}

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

        {/* Active Branch Banner (Memory-safe hypothetical exploration indicator) */}
        {activeThread?.parentThreadId && surfaceMode === "chat" && (
          <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-[var(--accent-signal)]/25 bg-[var(--accent-muted)]/40 px-4 py-1.5 text-xs">
            <span className="flex items-center gap-2 text-[var(--accent-soft)]">
              <span className="font-mono text-[10px] uppercase tracking-[0.14em]">Branch</span>
              <span className="text-[var(--text-secondary)]">
                {activeThread.isHypothetical
                  ? "Hypothetical exploration — original thread preserved"
                  : "Branched thread — original preserved"}
              </span>
            </span>
            <button
              type="button"
              onClick={handleOpenParentThread}
              className="rounded-md border border-[var(--border-default)] bg-[var(--bg-base)]/80 px-2.5 py-0.5 font-mono text-[10.5px] text-[var(--text-primary)] hover:border-[var(--accent-signal)]/60"
            >
              ← Back to Parent
            </button>
          </div>
        )}

        {surfaceMode === "pinboard" ? (
          <PinboardView
            cards={pinboardCards}
            onChangeCards={handleUpdatePinboard}
            onAskFriday={(prompt) => void handleSendMessage(prompt)}
            onBackToChat={() => setSurfaceMode("chat")}
          />
        ) : surfaceMode === "deck" ? (
          <StudioMediaDeck />
        ) : (
        <>
        {/* Messages Viewport — editorial studio canvas */}
        <div className="relative flex min-h-0 flex-1 flex-col overflow-hidden">
        <AsciiDitherBackdrop opacity={messages.length === 0 ? 0.50 : 0.22} />
        <ScrollArea className={cn("relative z-10 min-h-0 flex-1", messages.length === 0 && "bg-studio-grid")}>
          <div className="flex w-full flex-col gap-6 px-2.5 py-5 sm:px-4 lg:px-5">
            {messages.length === 0 ? (() => {
              const greeting = getTimeAwareGreeting();
              const latestJourney = pulse?.journey?.[0];
              const starterArt = [
                // 01: Compass / research orbit
                <svg key="a0" viewBox="0 0 160 54" className="h-12 w-full" fill="none" aria-hidden="true">
                  <path d="M18 36 Q80 14 142 36" stroke="rgba(96,165,250,0.35)" strokeWidth="1" strokeDasharray="3 4" />
                  <circle cx="80" cy="26" r="13" stroke="rgba(96,165,250,0.45)" strokeWidth="1" strokeDasharray="2 3" />
                  <path d="M80 17 L83 24 L90 26 L83 28 L80 35 L77 28 L70 26 L77 24 Z" stroke="#60a5fa" strokeWidth="1.2" />
                </svg>,
                // 02: Rhythm / plan bars
                <svg key="a1" viewBox="0 0 160 54" className="h-12 w-full" fill="none" aria-hidden="true">
                  <path d="M36 27 L46 17 L56 27 L46 37 Z" stroke="#60a5fa" strokeWidth="1.2" />
                  <line x1="62" y1="27" x2="78" y2="27" stroke="rgba(255,255,255,0.22)" strokeDasharray="2 3" />
                  {[14, 24, 32, 20, 28, 16].map((h, i) => (
                    <line
                      key={i}
                      x1={84 + i * 9}
                      y1={27 - h / 2}
                      x2={84 + i * 9}
                      y2={27 + h / 2}
                      stroke={i === 2 ? "#60a5fa" : "rgba(255,255,255,0.35)"}
                      strokeWidth="2"
                      strokeLinecap="round"
                    />
                  ))}
                </svg>,
                // 03: Route / exploration curve
                <svg key="a2" viewBox="0 0 160 54" className="h-12 w-full" fill="none" aria-hidden="true">
                  <path d="M24 34 C54 34, 68 18, 98 24 C116 27, 126 20, 136 18" stroke="#60a5fa" strokeWidth="1.3" strokeDasharray="4 3" />
                  <circle cx="24" cy="34" r="3.5" stroke="#60a5fa" strokeWidth="1.3" fill="#09090b" />
                  <circle cx="82" cy="24" r="2.2" fill="rgba(255,255,255,0.45)" />
                  <circle cx="136" cy="18" r="4.5" stroke="#60a5fa" strokeWidth="1.3" fill="rgba(59,130,246,0.28)" />
                </svg>,
                // 04: Signal / causal constellation
                <svg key="a3" viewBox="0 0 160 54" className="h-12 w-full" fill="none" aria-hidden="true">
                  <polyline points="26,34 56,20 88,32 118,22 134,30" stroke="rgba(255,255,255,0.32)" strokeWidth="1.1" />
                  <circle cx="26" cy="34" r="2.2" fill="rgba(255,255,255,0.5)" />
                  <circle cx="56" cy="20" r="2.6" fill="#60a5fa" />
                  <circle cx="88" cy="32" r="2.4" fill="#93c5fd" />
                  <circle cx="118" cy="22" r="8" stroke="rgba(96,165,250,0.45)" strokeWidth="1" strokeDasharray="2 3" />
                  <circle cx="118" cy="22" r="3" fill="#60a5fa" />
                </svg>,
              ];
              const starterTags = ["RISET", "RENCANA", "EKSPLORASI", "ANALISIS"];
              const editionStamp = new Intl.DateTimeFormat("en-GB", {
                day: "2-digit",
                month: "short",
                timeZone: "Asia/Jakarta",
              })
                .format(new Date())
                .toUpperCase();
              const starterThemes = [
                {
                  bandBg: "bg-[var(--memphis-coral)] text-white",
                  suit: "●",
                  badgeBg: "bg-[var(--memphis-mustard)] text-[#171717]",
                  accentRule: "bg-[var(--memphis-coral)]",
                },
                {
                  bandBg: "bg-[var(--memphis-mustard)] text-[#171717]",
                  suit: "▲",
                  badgeBg: "bg-[var(--memphis-teal)] text-[#171717]",
                  accentRule: "bg-[var(--memphis-mustard)]",
                },
                {
                  bandBg: "bg-[var(--memphis-teal)] text-[#171717]",
                  suit: "■",
                  badgeBg: "bg-[var(--memphis-cobalt)] text-white",
                  accentRule: "bg-[var(--memphis-teal)]",
                },
                {
                  bandBg: "bg-[var(--memphis-cobalt)] text-white",
                  suit: "◆",
                  badgeBg: "bg-[var(--memphis-coral)] text-white",
                  accentRule: "bg-[var(--memphis-cobalt)]",
                },
              ] as const;
              return (
                <motion.div
                  initial={reducedMotion ? false : { opacity: 0, y: 10 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ duration: 0.28, ease: "easeOut" }}
                  className="relative flex w-full flex-col justify-between gap-8 py-4 sm:py-7 lg:min-h-[500px]"
                >
                  {/* Zone 1: Milan 1981 Studio Dateline */}
                  <div className="flex flex-wrap items-center justify-between gap-3 border-b-2 border-[var(--memphis-ink-border)] pb-2.5 font-mono text-[10px] font-bold uppercase tracking-[0.16em] text-[var(--text-secondary)]">
                    <span className="inline-flex items-center gap-2">
                      <span
                        aria-hidden="true"
                        className="inline-block size-2.5 rounded-full border border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)]"
                      />
                      <span>AOI STUDIO · EDITION {editionStamp}</span>
                    </span>
                    <span className="inline-flex items-center gap-1.5 rounded-full border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-3 py-0.5 text-[#171717] shadow-[2px_2px_0_var(--memphis-shadow)]">
                      <span>WIB · PERSONAL INTELLIGENCE</span>
                    </span>
                  </div>

                  {/* Zone 2: Milan 1981 Split Studio Plaque — Editorial Left + Yellow/Bacterio Orb Stage Right */}
                  <div className="relative overflow-hidden rounded-2xl border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] shadow-[6px_6px_0_var(--memphis-shadow)]">
                    {/* Checkered Milan 1981 top crown */}
                    <div
                      aria-hidden="true"
                      className="memphis-grid-strip h-3.5 w-full border-b-2 border-[var(--memphis-ink-border)]"
                    />
                    <div className="grid grid-cols-1 lg:grid-cols-12">
                      {/* Left Editorial Plate (Locked Typography) */}
                      <div className="relative flex flex-col justify-center space-y-3.5 p-6 text-left sm:p-8 lg:col-span-8">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="inline-flex items-center gap-1.5 rounded-full border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-teal)] px-2.5 py-0.5 font-mono text-[10px] font-bold uppercase tracking-wider text-[#171717]">
                            ● LIVE STUDIO
                          </span>
                          <span className="font-hand text-[22px] leading-none text-[var(--editorial-warm)]">
                            {greeting.headline} — {greeting.note}
                          </span>
                        </div>
                        <h1 className="font-editorial text-[38px] leading-[1.03] tracking-[-0.015em] text-[var(--text-primary)] sm:text-[52px]">
                          Friday is listening, Bleu.
                        </h1>
                        <p className="max-w-2xl text-[13.5px] leading-[1.68] text-[var(--text-secondary)]">
                          {latestJourney?.title
                            ? `Continuing from "${latestJourney.title}". Your memory, Drive, causal graph, and live canvas are ready.`
                            : "Ask anything — Friday composes structured visual briefs, caches them for zero-token reuse, and lets you pin any card to your Pinboard."}
                        </p>
                        {/* Geometric Memphis color bar */}
                        <div aria-hidden="true" className="flex items-center gap-1.5 pt-1">
                          <span className="h-2 w-10 rounded-full border border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)]" />
                          <span className="h-2 w-6 rounded-full border border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)]" />
                          <span className="h-2 w-4 rounded-full border border-[var(--memphis-ink-border)] bg-[var(--memphis-cobalt)]" />
                          <span className="h-2 w-2.5 rounded-full border border-[var(--memphis-ink-border)] bg-[var(--memphis-teal)]" />
                        </div>
                      </div>

                      {/* Right Color-Field Orb Stage */}
                      {!companionHidden && (
                        <div className="relative flex flex-col items-center justify-center gap-3 overflow-hidden border-t-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] p-6 dark:bg-[#302832] lg:col-span-4 lg:border-l-2 lg:border-t-0">
                          {/* Bacterio laminate overlay strip */}
                          <div
                            aria-hidden="true"
                            className="memphis-bacterio pointer-events-none absolute inset-y-0 left-0 w-10 border-r-2 border-[var(--memphis-ink-border)] opacity-85"
                          />
                          {/* Coral semicircle ornament */}
                          <div
                            aria-hidden="true"
                            className="pointer-events-none absolute -right-6 -top-6 size-20 rounded-full border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)]"
                          />
                          {/* Teal square accent */}
                          <div
                            aria-hidden="true"
                            className="pointer-events-none absolute -bottom-3 right-6 size-8 rotate-12 border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-teal)]"
                          />
                          <div className="relative z-10 flex flex-col items-center gap-2.5">
                            <div className="rounded-full border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-2 shadow-[4px_4px_0_var(--memphis-shadow)]">
                              <OrbComposing
                                size={96}
                                surface={resolvedTheme}
                                showCaption={false}
                                speed={voice.isListening || isStreaming ? 1.45 : 0.75}
                                caption="Friday"
                              />
                            </div>
                            {pulse?.mood?.mood_name && (
                              <span className="rounded-full border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-3 py-1 font-mono text-[10px] font-bold uppercase tracking-wider text-[var(--text-primary)] shadow-[2px_2px_0_var(--memphis-shadow)]">
                                {pulse.mood.mood_name}
                              </span>
                            )}
                          </div>
                        </div>
                      )}
                    </div>
                  </div>

                  {/* Zone 3: Tactile Memphis Starter Index Cards */}
                  <div className="space-y-3.5 pt-1">
                    <div className="flex items-center justify-between gap-3">
                      <div className="h-[2px] flex-1 bg-[var(--memphis-ink-border)]/25" />
                      <span className="shrink-0 rounded-full border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-3 py-0.5 font-mono text-[9.5px] font-bold uppercase tracking-[0.18em] text-[var(--text-primary)] shadow-[2px_2px_0_var(--memphis-shadow)]">
                        Quick Explorations
                      </span>
                      <div className="h-[2px] flex-1 bg-[var(--memphis-ink-border)]/25" />
                    </div>

                    <div className="grid w-full grid-cols-1 gap-4 text-left sm:grid-cols-2 lg:grid-cols-4">
                      {STARTER_PROMPTS.map((item, idx) => {
                        const cardTheme = starterThemes[idx % starterThemes.length];
                        return (
                          <motion.button
                            key={item.title}
                            type="button"
                            onClick={() => void handleSendMessage(item.prompt)}
                            whileHover={reducedMotion ? undefined : { y: -4, x: -2 }}
                            whileTap={reducedMotion ? undefined : { y: 1, x: 1 }}
                            transition={{ type: "spring", stiffness: 420, damping: 24 }}
                            className="group flex flex-col justify-between overflow-hidden rounded-xl border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] text-left shadow-[4px_4px_0_var(--memphis-shadow)] transition-shadow hover:shadow-[6px_6px_0_var(--memphis-shadow)]"
                          >
                            {/* Top Milan 1981 Color-Field Card Header */}
                            <div
                              className={cn(
                                "flex items-center justify-between gap-2 border-b-2 border-[var(--memphis-ink-border)] px-3.5 py-2 font-mono text-[10px] font-bold uppercase tracking-[0.14em]",
                                cardTheme.bandBg,
                              )}
                            >
                              <span className="inline-flex items-center gap-1.5">
                                <span aria-hidden="true">{cardTheme.suit}</span>
                                <span>{starterTags[idx] || "STUDIO"}</span>
                              </span>
                              <span className="rounded border border-current/40 px-1.5 py-0.5 text-[9px]">
                                0{idx + 1}
                              </span>
                            </div>

                            {/* Card Body */}
                            <div className="flex flex-1 flex-col justify-between gap-3 p-4">
                              <div className="font-display text-[13.5px] font-semibold leading-snug text-[var(--text-primary)]">
                                {item.title}
                              </div>

                              <div className="my-0.5 opacity-85 transition-opacity group-hover:opacity-100">
                                {starterArt[idx % starterArt.length]}
                              </div>

                              <div className="flex items-center justify-between border-t-2 border-dashed border-[var(--memphis-ink-border)]/35 pt-2.5">
                                <span className="font-hand text-[18px] leading-none text-[var(--editorial-warm)]">
                                  mulai
                                </span>
                                <span
                                  aria-hidden="true"
                                  className={cn(
                                    "inline-flex size-6 items-center justify-center rounded-md border-2 border-[var(--memphis-ink-border)] text-xs font-bold shadow-[2px_2px_0_var(--memphis-shadow)] transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5",
                                    cardTheme.badgeBg,
                                  )}
                                >
                                  ↗
                                </span>
                              </div>
                            </div>
                          </motion.button>
                        );
                      })}
                    </div>
                  </div>
                </motion.div>
              );
            })() : (
              messages.map((msg, idx) => (
                <ChatMessageRow
                  key={msg.id}
                  msg={msg}
                  isLast={idx === messages.length - 1}
                  isCopied={copiedMsgId === msg.id}
                  isPushed={pushedMsgId === msg.id}
                  isSavedToBrain={savedBrainMsgId === msg.id}
                  reducedMotion={reducedMotion}
                  ttsSupported={voice.ttsSupported}
                  isSpeaking={voice.isSpeaking}
                  onCopy={handleCopyMessage}
                  onSpeak={voice.speak}
                  onStopSpeaking={voice.stopSpeaking}
                  onRegenerate={handleRegenerate}
                  onPushToPocketDock={handlePushMessageToPocketDock}
                  onSaveToBrain={(m) => void handleSaveMessageToBrain(m)}
                  onUpdateNote={handleUpdateMessageNote}
                  onPinCard={handlePinCard}
                  onSendPrompt={(prompt) => void handleSendMessage(prompt)}
                  onOpenArtifact={handleOpenArtifact}
                  onOpenReference={handleOpenReference}
                  onOpenLightbox={setLightboxMedia}
                  onOpenCouncil={onOpenCouncil}
                  onBranchFromMessage={handleBranchFromMessage}
                />
              ))
            )}
            <div ref={bottomRef} />
          </div>
        </ScrollArea>
        </div>

        {/* Live Friday 3.0 Synchronized Task Strip (mirrors Desktop Notch active task state) */}
        {convSync.activeTask &&
          (["planned", "started", "running", "awaiting_approval"].includes(convSync.activeTask.status) ||
            Date.now() - convSync.activeTask.updated_at_ms < 180_000) && (
            <div className="mx-auto mb-2 w-full max-w-4xl px-3 sm:px-5">
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)]/95 px-3 py-2 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="truncate font-medium text-[var(--text-primary)]">
                    Friday 3.0 · {convSync.activeTask.goal}
                  </span>
                  <div className="flex items-center gap-1.5">
                    <span className="rounded bg-[var(--surface-2)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-secondary)]">
                      v{convSync.activeTask.plan_version} · {convSync.activeTask.status}
                    </span>
                    {convSync.activeTask.no_modify_constraint && (
                      <span className="rounded bg-[var(--accent-muted)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--accent-soft)]">
                        Read-only
                      </span>
                    )}
                    {!convSync.playbackOwnedByWeb && (
                      <button
                        type="button"
                        onClick={() => void convSync.claimWebPlayback()}
                        className="rounded border border-[var(--border-default)] px-1.5 py-0.5 text-[10px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                      >
                        Speak on Web
                      </button>
                    )}
                  </div>
                </div>
                <div className="mt-1.5 flex flex-wrap gap-1.5">
                  {convSync.activeTask.steps.map((step) => (
                    <span
                      key={step.step_id}
                      title={step.summary || step.error || step.title}
                      className="rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-1.5 py-0.5 text-[11px] text-[var(--text-secondary)]"
                    >
                      {step.status === "verified" ? "✓ " : step.status === "running" || step.status === "awaiting_client" ? "… " : step.status === "awaiting_approval" ? "! " : step.status === "failed" ? "✕ " : "· "}
                      {step.title}
                    </span>
                  ))}
                </div>
                {convSync.activeTask.findings_summary && (
                  <p className="mt-1.5 text-[11px] text-[var(--text-secondary)]">
                    {convSync.activeTask.findings_summary}
                  </p>
                )}
                {convSync.activeTask.steps.some((s) => s.status === "awaiting_approval") && (
                  <div className="mt-1.5 flex flex-wrap gap-1.5">
                    {convSync.activeTask.steps
                      .filter((s) => s.status === "awaiting_approval")
                      .map((step) => (
                        <React.Fragment key={step.step_id}>
                          <button
                            type="button"
                            onClick={() => void convSync.approveStep(step.step_id, true)}
                            className="rounded border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 text-[11px] text-emerald-200 hover:bg-emerald-500/25"
                          >
                            Approve: {step.title}
                          </button>
                          <button
                            type="button"
                            onClick={() => void convSync.approveStep(step.step_id, false)}
                            className="rounded border border-rose-500/40 bg-rose-500/15 px-2 py-0.5 text-[11px] text-rose-200 hover:bg-rose-500/25"
                          >
                            Skip
                          </button>
                        </React.Fragment>
                      ))}
                  </div>
                )}
              </div>
            </div>
          )}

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
          responseMode={responseMode}
          onChangeResponseMode={handleChangeResponseMode}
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
        </>
        )}
      </div>

      {/* Live Split-Screen Artifact Preview Canvas */}
      {activeReference && (() => {
        const { reference, details, error } = activeReference;
        const file = details?.file;
        if (file && !file.is_folder) {
          return (
            <React.Suspense fallback={<ChatReferenceDialog reference={reference} onClose={closeReference} onAsk={() => {}} />}>
              <DrivePreview
                accountKey={reference.account_key}
                accountLabel={details.account_label ?? reference.account_key}
                file={file}
                files={[file]}
                onSelectFile={() => {}}
                onClose={closeReference}
                onAskFriday={askAboutReference}
                onAuthRequired={onAuthRequired}
                onToggleIndex={async (entry) => {
                  try {
                    await nexusApi.setGoogleIndexSelection({
                      account_key: reference.account_key, target_id: entry.id, target_kind: "file",
                      name: entry.name, enabled: !entry.selected_for_index,
                    });
                    setActiveReference((current) => current?.reference.id === reference.id && current.details
                      ? { ...current, details: { ...current.details, file: { ...entry, selected_for_index: !entry.selected_for_index } } }
                      : current);
                  } catch (err) {
                    if (requiresCredentialPrompt(err)) onAuthRequired();
                    setActiveReference({ reference, error: err instanceof Error ? err.message : "Could not update indexing." });
                  }
                }}
              />
            </React.Suspense>
          );
        }
        const calendarDate = details?.start_iso;
        return (
          <ChatReferenceDialog key={reference.id} reference={reference} details={details} error={error}
            onClose={closeReference}
            onAsk={() => {
              if (reference.kind === "kulon_activity" || reference.kind === "note" || reference.kind === "knowledge") {
                askAboutReference("Summarize this source and help me use it.", {
                  kind: reference.kind, source_id: reference.source_id, label: reference.title,
                });
                return;
              }
              askAboutReference(
                reference.kind === "gmail_message"
                  ? "Read this Gmail message and explain it: " + reference.title
                    + " (source account " + reference.account_key + ", message ID " + reference.source_id + ")."
                  : `Summarize and help me use this ${reference.kind.replaceAll("_", " ")}: ${reference.title}.`,
              );
            }}
            onCalendar={calendarDate && onOpenCalendarEvent ? () => {
              closeReference();
              onOpenCalendarEvent({
                id: reference.kind === "google_calendar_event"
                  ? ["google", reference.account_key, reference.calendar_id, reference.source_id].join(":")
                  : reference.source_id,
                date: calendarDate,
              });
            } : undefined}
          />
        );
      })()}

      <ArtifactPreviewDrawer
        artifact={activeArtifact}
        onClose={() => setActiveArtifact(null)}
        onRequestRevision={handleRequestArtifactRevision}
        onOpenConversation={(threadId) => {
          if (threads.some((thread) => thread.id === threadId)) {
            setActiveThreadId(threadId);
            setActiveArtifact(null);
          }
        }}
        onArtifactCreated={handleConvertedArtifact}
      />

      {/* Full-Screen GPT-Style Voice Session Overlay (reuses single shared convSync SSE!) */}
      <VoiceSessionOverlay
        open={voiceOpen}
        voice={voice}
        convSync={convSync}
        isStreaming={isStreaming}
        handsFree={handsFree}
        onToggleHandsFree={() => setHandsFree((p) => !p)}
        lastUserText={lastUserMsg}
        lastAssistantText={lastAssistantMsg}
        moodTitle={mood.title}
        engineLabel={engineLabel}
        onSendMessage={(text) => void handleSendMessage(text, { fromVoice: true })}
        onStopGeneration={handleStopGeneration}
        onClose={() => {
          voice.stopListening();
          voice.stopSpeaking("voice_overlay_closed");
          setVoiceOpen(false);
        }}
      />

      {/* Engine, Failover & Backup Drawer */}
      <EngineSettingsDrawer
        open={engineDrawerOpen}
        status={chatStatus}
        executionLimits={executionLimits}
        providerOverride={providerOverride}
        sttSupported={voice.sttSupported}
        ttsSupported={voice.ttsSupported}
        voice={voice}
        onSaveProvider={handleSaveProvider}
        onSaveExecutionLimits={handleSaveExecutionLimits}
        onExportActiveThread={handleExportActiveThread}
        onResetAllThreads={handleResetAllThreads}
        onRefreshStatus={() => void refreshChatStatus()}
        onClose={() => setEngineDrawerOpen(false)}
      />
      {/* Advanced Media Lightbox (Zoom, Pan, Rotate, Gallery & Crop-to-Inspect) */}
      {lightboxMedia && (
        <AdvancedMediaLightbox
          media={lightboxMedia}
          gallery={(activeThread?.messages ?? []).flatMap((m) =>
            (m.attachments ?? [])
              .filter((att) => Boolean(att.previewUrl))
              .map((att) => ({
                id: att.id,
                url: att.previewUrl!,
                name: att.name,
                mimeType: att.mimeType,
                sizeBytes: att.sizeBytes,
              })),
          )}
          onSelectMedia={setLightboxMedia}
          onClose={() => setLightboxMedia(null)}
          onInspectCrop={(crop: CroppedInspectPayload) => {
            const draft: DraftAttachment = {
              id: `crop-${Date.now()}`,
              name: crop.name,
              mimeType: crop.mimeType,
              sizeBytes: crop.sizeBytes,
              dataBase64: crop.dataBase64,
              previewUrl: crop.previewUrl,
            };
            void handleSendMessage(
              `Inspect this zoomed crop from ${lightboxMedia.name} in detail — identify every icon, item, label, and number clearly.`,
              { attachments: [draft] },
            );
          }}
        />
      )}
    </div>
  );
}

export default FridayChatView;
