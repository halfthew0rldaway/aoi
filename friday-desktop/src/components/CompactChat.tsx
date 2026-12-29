import * as React from "react";
import {
  ArrowUpRight,
  Check,
  Copy,
  File as FileIcon,
  History,
  Maximize2,
  Minimize2,
  Paperclip,
  Plus,
  RefreshCw,
  Search,
  Send,
  Sparkles,
  Square,
  SquarePen,
  Terminal,
  Trash2,
  Wifi,
  WifiOff,
  X,
} from "lucide-react";
import { desktopBridge } from "../lib/bridge";
import { classifyIntent } from "../lib/capabilityRouter";
import { ChatMarkdown } from "../lib/chatMarkdown";
import { playFridaySfx } from "../lib/sfx";
import type { AoiChatAttachment, AoiChatMessage, DesktopSettings, FridayExpression } from "../types";

async function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const res = String(reader.result || "");
      const idx = res.indexOf(",");
      resolve(idx >= 0 ? res.slice(idx + 1) : res);
    };
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

function isTextLikeFile(file: File): boolean {
  const m = (file.type || "").toLowerCase();
  if (m.startsWith("text/") || m.includes("json") || m.includes("xml") || m.includes("javascript")) {
    return true;
  }
  return /\.(txt|md|csv|json|ts|tsx|js|jsx|py|rs|html|css|yml|yaml|toml|log)$/i.test(file.name);
}

interface ChatAttachment {
  id: string;
  file: File;
  name: string;
  sizeKb: number;
  mime: string;
  previewUrl?: string;
}

interface DisplayMessage extends AoiChatMessage {
  attachments?: Array<{ name: string; previewUrl?: string; mime: string }>;
  createdAt?: number;
  sourceInterface?: string;
}

const QUICK_PROMPTS: Array<{ label: string; prompt: string }> = [
  { label: "What's playing?", prompt: "What song am I listening to right now?" },
  { label: "Tasks today", prompt: "What tasks do I have pending today?" },
  { label: "PC status", prompt: "Show CPU, RAM, and GPU status" },
  { label: "Water check", prompt: "How much water have I had today?" },
];

function formatMsgTime(ts?: number): string {
  if (!ts) return "";
  try {
    return new Date(ts).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
  } catch {
    return "";
  }
}

interface DevTraceItem {
  intent: string;
  tier: number;
  provider: string;
  capabilityId: string;
  status: string;
  totalMs: number;
}

export interface CompactChatProps {
  settings: DesktopSettings;
  expanded: boolean;
  onToggleExpand: () => void;
  onClose: () => void;
  onExpressionChange?: (expr: FridayExpression) => void;
  onResizeStart?: (e: React.PointerEvent) => void;
  surface?: "desktop_notch" | "desktop_mascot";
}

interface SharedThreadSummary {
  id: string;
  title: string;
  updatedAt: number;
  messages: Array<{ role: "user" | "assistant"; content: string; sourceInterface?: string }>;
}

const WELCOME_MSG: DisplayMessage = {
  role: "assistant",
  content: "Friday connected to AOI intelligence. Ask anything — memory, web research, weather, files, or tasks.",
};

function makeNewThreadId(): string {
  return `thr-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
}

export function CompactChat({
  settings,
  expanded,
  onToggleExpand,
  onClose,
  onExpressionChange,
  onResizeStart,
  surface = "desktop_notch",
}: CompactChatProps) {
  const [threads, setThreads] = React.useState<SharedThreadSummary[]>([]);
  const [activeThreadId, setActiveThreadId] = React.useState<string>(() => makeNewThreadId());
  const [activeThreadTitle, setActiveThreadTitle] = React.useState<string>("New Chat");
  const [showThreads, setShowThreads] = React.useState(false);
  const [threadSearch, setThreadSearch] = React.useState("");
  const [showQuickTools, setShowQuickTools] = React.useState(false);
  const [messages, setMessages] = React.useState<DisplayMessage[]>([WELCOME_MSG]);
  const [input, setInput] = React.useState("");
  const [attachments, setAttachments] = React.useState<ChatAttachment[]>([]);
  const [dragOver, setDragOver] = React.useState(false);
  const [copiedMsgIdx, setCopiedMsgIdx] = React.useState<number | null>(null);
  const [streaming, setStreaming] = React.useState(false);
  const [toolBadge, setToolBadge] = React.useState<string | null>(null);
  const [connectionState, setConnectionState] = React.useState<"ready" | "offline" | "reconnecting">("ready");
  const [disambiguate, setDisambiguate] = React.useState<Array<{ displayName: string; query: string }>>([]);
  const [showInspector, setShowInspector] = React.useState(false);
  const [devTraces, setDevTraces] = React.useState<DevTraceItem[]>([]);
  const activeRequestRef = React.useRef<string | null>(null);
  const listRef = React.useRef<HTMLDivElement>(null);
  const fileInputRef = React.useRef<HTMLInputElement>(null);
  const textareaRef = React.useRef<HTMLTextAreaElement>(null);
  const objectUrlsRef = React.useRef<Set<string>>(new Set());

  const revokeAllObjectUrls = React.useCallback(() => {
    for (const url of objectUrlsRef.current) {
      URL.revokeObjectURL(url);
    }
    objectUrlsRef.current.clear();
  }, []);

  React.useEffect(() => () => revokeAllObjectUrls(), [revokeAllObjectUrls]);

  const addFiles = React.useCallback((fileList: FileList | File[]) => {
    const incoming = Array.from(fileList).slice(0, 4);
    if (incoming.length === 0) return;
    const mapped: ChatAttachment[] = incoming.map((file, idx) => {
      const previewUrl = file.type.startsWith("image/") ? URL.createObjectURL(file) : undefined;
      if (previewUrl) objectUrlsRef.current.add(previewUrl);
      return {
        id: `att-${Date.now()}-${idx}`,
        file,
        name: file.name,
        sizeKb: Math.max(1, Math.round(file.size / 1024)),
        mime: file.type || "application/octet-stream",
        previewUrl,
      };
    });
    setAttachments((prev) => {
      const merged = [...prev, ...mapped];
      for (const dropped of merged.slice(4)) {
        if (dropped.previewUrl) {
          URL.revokeObjectURL(dropped.previewUrl);
          objectUrlsRef.current.delete(dropped.previewUrl);
        }
      }
      return merged.slice(0, 4);
    });
  }, []);

  const loadSharedThreads = React.useCallback(async (selectLatestIfEmpty = false) => {
    try {
      const res = await desktopBridge.aoiGet<{ ok?: boolean; threads?: SharedThreadSummary[] }>(
        "/api/chat/threads?limit=15",
      );
      const list = Array.isArray(res?.threads) ? res.threads : [];
      setThreads(list);
      setConnectionState("ready");
      if (selectLatestIfEmpty && list.length > 0) {
        const latest = list[0];
        setActiveThreadId(latest.id);
        setActiveThreadTitle(latest.title || "Friday");
        const mapped: DisplayMessage[] = (latest.messages || [])
          .filter((m) => (m.role === "user" || m.role === "assistant") && typeof m.content === "string")
          .slice(-40)
          .map((m) => ({
            role: m.role,
            content: m.content,
            sourceInterface: m.sourceInterface,
            createdAt: (m as { createdAt?: number }).createdAt,
          }));
        if (mapped.length > 0) setMessages(mapped);
      }
    } catch {
      setConnectionState("offline");
    }
  }, []);

  // Load canonical AOI conversations on mount (seamlessly continues latest Web/Desktop chat!)
  React.useEffect(() => {
    void loadSharedThreads(true);
  }, [settings.aoiBaseUrl, settings.aoiBearerToken, loadSharedThreads]);

  // Keep latest callbacks in a ref so the Tauri SSE listener mounts ONCE and never duplicates chunks!
  const callbacksRef = React.useRef({
    onExpressionChange,
    soundEnabled: settings.soundEnabled,
    soundVolume: settings.soundVolume,
  });
  callbacksRef.current = {
    onExpressionChange,
    soundEnabled: settings.soundEnabled,
    soundVolume: settings.soundVolume,
  };

  // Subscribe to streaming SSE events from Rust aoi_chat_stream (single subscription, StrictMode-safe)
  React.useEffect(() => {
    let disposed = false;
    let unlisten: (() => void) | null = null;
    desktopBridge
      .listenChatStream((chunk) => {
        if (disposed || chunk.requestId !== activeRequestRef.current) return;
        const cb = callbacksRef.current;
        if (chunk.event === "token" || chunk.event === "delta" || chunk.event === "message") {
          const piece =
            typeof chunk.data?.delta === "string"
              ? chunk.data.delta
              : typeof chunk.data?.text === "string"
                ? chunk.data.text
                : typeof chunk.data?.content === "string"
                  ? chunk.data.content
                  : "";
          if (!piece) return;
          cb.onExpressionChange?.("speaking");
          setMessages((prev) => {
            const copy = [...prev];
            const last = copy[copy.length - 1];
            if (last && last.role === "assistant") {
              copy[copy.length - 1] = { ...last, content: last.content + piece };
            } else {
              copy.push({ role: "assistant", content: piece });
            }
            return copy;
          });
        } else if (chunk.event === "tool_start" || chunk.event === "status") {
          const name = String(chunk.data?.tool || chunk.data?.status || "thinking");
          setToolBadge(name);
          cb.onExpressionChange?.("thinking");
        } else if (chunk.event === "error") {
          const err = String(chunk.data?.error || "Connection to AOI VPS failed");
          setConnectionState("offline");
          setStreaming(false);
          setToolBadge(null);
          cb.onExpressionChange?.("annoyed");
          playFridaySfx("error_gentle", cb.soundEnabled, cb.soundVolume);
          setMessages((prev) => [
            ...prev,
            { role: "assistant", content: `Unable to reach AOI VPS (${err}). Check URL & token in Settings.` },
          ]);
        } else if (chunk.event === "done") {
          setStreaming(false);
          setToolBadge(null);
          cb.onExpressionChange?.("happy");
          playFridaySfx("confirm_soft", cb.soundEnabled, cb.soundVolume);
          window.setTimeout(() => callbacksRef.current.onExpressionChange?.("neutral"), 1800);
          void loadSharedThreads(false);
        }
      })
      .then((fn) => {
        if (disposed) {
          fn();
        } else {
          unlisten = fn;
        }
      });
    return () => {
      disposed = true;
      unlisten?.();
    };
  }, []);

  React.useEffect(() => {
    listRef.current?.scrollTo({ top: listRef.current.scrollHeight, behavior: "smooth" });
  }, [messages, toolBadge]);

  const recordTrace = (trace: DevTraceItem) => {
    if (!import.meta.env.DEV) return;
    setDevTraces((prev) => [trace, ...prev].slice(0, 12));
  };

  const sendMessage = async (overrideText?: string) => {
    const trimmed = (overrideText ?? input).trim();
    const pendingAtts = overrideText ? [] : attachments;
    if ((!trimmed && pendingAtts.length === 0) || streaming) return;
    setDisambiguate([]);
    if (!overrideText) {
      setInput("");
      setAttachments([]);
      if (textareaRef.current) textareaRef.current.style.height = "auto";
    }

    // Encode chat attachments directly for AOI /api/chat/stream vision & document pipeline (NEVER touches Beam!)
    const chatAttachments: AoiChatAttachment[] = [];
    const uploadedMeta: Array<{ name: string; previewUrl?: string; mime: string }> = [];
    if (pendingAtts.length > 0) {
      setToolBadge(`Preparing ${pendingAtts.length} attachment${pendingAtts.length > 1 ? "s" : ""}…`);
      for (const att of pendingAtts) {
        uploadedMeta.push({ name: att.name, previewUrl: att.previewUrl, mime: att.mime });
        try {
          if (isTextLikeFile(att.file)) {
            const text = (await att.file.text()).slice(0, 120_000);
            chatAttachments.push({
              name: att.name,
              mime_type: att.mime || "text/plain",
              text_content: text,
            });
          } else {
            const b64 = await fileToBase64(att.file);
            chatAttachments.push({
              name: att.name,
              mime_type: att.mime || "application/octet-stream",
              data_base64: b64,
            });
          }
        } catch {
          // skip unreadable file
        }
      }
    }

    const effectivePrompt = trimmed;

    // 4-Tier Hybrid Capability Router: Tier 1 & Tier 2 execute natively in Rust (0ms LLM latency, works offline!)
    const routed = pendingAtts.length === 0 ? classifyIntent(trimmed) : { tier: 3 as const, provider: "aoi_vps" as const, capabilityId: "aoi.chat_media", reason: "Media attached" };
    const tStart = performance.now();

    if (
      routed.provider === "native_local" &&
      routed.capabilityId !== "local.device_diagnosis" &&
      routed.capabilityId !== "local.open_browser_tabs" &&
      routed.capabilityId !== "local.spotify_workflow" &&
      routed.capabilityId !== "local.close_app"
    ) {
      const userMsg: AoiChatMessage = { role: "user", content: trimmed };
      setMessages((prev) => [...prev, userMsg]);
      setToolBadge(`Native · ${routed.capabilityId}`);

      if (routed.capabilityId === "security.blocked_high_risk") {
        onExpressionChange?.("annoyed");
        setToolBadge(null);
        setMessages((prev) => [
          ...prev,
          { role: "assistant", content: `Permission required: ${routed.reason}` },
        ]);
        recordTrace({
          intent: trimmed,
          tier: routed.tier,
          provider: routed.provider,
          capabilityId: routed.capabilityId,
          status: "confirmation_required",
          totalMs: Math.round(performance.now() - tStart),
        });
        return;
      }

      if (routed.capabilityId === "local.device_metrics") {
        try {
          const m = await desktopBridge.getLocalDeviceMetrics();
          const elapsed = Math.round(performance.now() - tStart);
          setToolBadge(null);
          onExpressionChange?.("happy");
          setMessages((prev) => [
            ...prev,
            {
              role: "assistant",
              content: `${m.deviceName} (${m.osName}) · CPU ${m.cpuPercent.toFixed(0)}% · RAM ${m.ramUsedGb.toFixed(1)}/${m.ramTotalGb.toFixed(0)} GB (${m.ramPercent.toFixed(0)}%) · GPU ${m.gpu.available && m.gpu.utilizationPercent != null ? `${m.gpu.utilizationPercent.toFixed(0)}%` : "N/A"} (${elapsed}ms · Native Local)`,
            },
          ]);
          recordTrace({
            intent: trimmed,
            tier: 1,
            provider: "native_local",
            capabilityId: "local.device_metrics",
            status: "ok",
            totalMs: elapsed,
          });
        } catch (err) {
          setToolBadge(null);
          setMessages((prev) => [...prev, { role: "assistant", content: `Local monitor error: ${String(err)}` }]);
        }
        return;
      }

      if (routed.capabilityId === "local.media_control") {
        try {
          const ok = await desktopBridge.sendMediaCommand(routed.mediaAction);
          const elapsed = Math.round(performance.now() - tStart);
          setToolBadge(null);
          onExpressionChange?.(ok ? "happy" : "curious");
          setMessages((prev) => [
            ...prev,
            {
              role: "assistant",
              content: ok
                ? `Media ${routed.mediaAction.replace("_", "/")} executed (${elapsed}ms · Windows GSMTC).`
                : "No active Windows media session accepted that command.",
            },
          ]);
          recordTrace({
            intent: trimmed,
            tier: 1,
            provider: "native_local",
            capabilityId: "local.media_control",
            status: ok ? "ok" : "unavailable",
            totalMs: elapsed,
          });
        } catch (err) {
          setToolBadge(null);
          setMessages((prev) => [...prev, { role: "assistant", content: `Media error: ${String(err)}` }]);
        }
        return;
      }

      if (
        routed.capabilityId === "local.set_volume" ||
        routed.capabilityId === "local.set_mute" ||
        routed.capabilityId === "local.lock_pc" ||
        routed.capabilityId === "local.take_screenshot"
      ) {
        try {
          let msg = "";
          if (routed.capabilityId === "local.set_volume") {
            await desktopBridge.setSystemVolume(routed.level);
            msg = `Volume set to ${routed.level}%`;
          } else if (routed.capabilityId === "local.set_mute") {
            await desktopBridge.setSystemMute(routed.muted);
            msg = routed.muted ? "Audio muted" : "Audio unmuted";
          } else if (routed.capabilityId === "local.lock_pc") {
            await desktopBridge.localLockPc();
            msg = "Locking your computer";
          } else {
            const saved = await desktopBridge.localTakeScreenshot();
            msg = saved ? `Screenshot saved to ${saved}` : "Screenshot failed";
          }
          const elapsed = Math.round(performance.now() - tStart);
          setToolBadge(null);
          onExpressionChange?.("happy");
          playFridaySfx("confirm_soft", settings.soundEnabled, settings.soundVolume);
          setMessages((prev) => [...prev, { role: "assistant", content: `${msg} (${elapsed}ms · Native Local)` }]);
        } catch (err) {
          setToolBadge(null);
          setMessages((prev) => [...prev, { role: "assistant", content: `System control error: ${String(err)}` }]);
        }
        return;
      }

      try {
        if (routed.capabilityId === "local.quick_calc") {
          const elapsed = Math.round(performance.now() - tStart);
          setToolBadge(null);
          onExpressionChange?.("happy");
          setMessages((prev) => [
            ...prev,
            { role: "assistant", content: `${routed.result} (${elapsed}ms · Local)` },
          ]);
          return;
        }
        if (routed.capabilityId === "local.window_control") {
          const wRes = await desktopBridge.desktopManageWindow({
            action: routed.windowAction,
            query: routed.targetApp,
          });
          const elapsed = Math.round(performance.now() - tStart);
          setToolBadge(null);
          onExpressionChange?.(wRes.ok ? "happy" : "curious");
          setMessages((prev) => [
            ...prev,
            {
              role: "assistant",
              content: `${wRes.message || (wRes.ok ? "Done." : "Couldn't adjust that window.")} (${elapsed}ms · Native Local)`,
            },
          ]);
          return;
        }
        if (routed.capabilityId === "local.adjust_volume") {
          const [curVol] = await desktopBridge.getSystemVolume();
          const next = Math.max(0, Math.min(100, Math.round(curVol + routed.delta)));
          await desktopBridge.setSystemVolume(next);
          setToolBadge(null);
          onExpressionChange?.("happy");
          playFridaySfx("confirm_soft", settings.soundEnabled, settings.soundVolume);
          setMessages((prev) => [
            ...prev,
            { role: "assistant", content: `Volume ${routed.delta > 0 ? "increased" : "decreased"} to ${next}%.` },
          ]);
          return;
        }
        const res =
          routed.capabilityId === "local.launch_app"
            ? await desktopBridge.localLaunchApp(routed.query, routed.folderArg)
            : routed.capabilityId === "local.open_url"
              ? await desktopBridge.localOpenUrl(routed.url)
              : await desktopBridge.localOpenFolder(routed.folder);
        setToolBadge(null);
        if (res.ok) {
          onExpressionChange?.("happy");
          playFridaySfx("confirm_soft", settings.soundEnabled, settings.soundVolume);
        } else {
          onExpressionChange?.("curious");
          if (res.status === "ambiguous" && "candidates" in res && Array.isArray(res.candidates)) {
            setDisambiguate(
              res.candidates.map((c) => ({ displayName: c.displayName, query: `open ${c.displayName}` })),
            );
          }
        }
        setMessages((prev) => [
          ...prev,
          {
            role: "assistant",
            content: `${res.message} (${res.totalMs}ms · Native Local)`,
          },
        ]);
        recordTrace({
          intent: trimmed,
          tier: routed.tier,
          provider: "native_local",
          capabilityId: res.capabilityId,
          status: res.status,
          totalMs: res.totalMs,
        });
      } catch (err) {
        setToolBadge(null);
        onExpressionChange?.("annoyed");
        setMessages((prev) => [...prev, { role: "assistant", content: `Local action failed: ${String(err)}` }]);
      }
      return;
    }

    // Tier 3 (AOI VPS) & Tier 4 (AOI + paired OpenClaw node)
    const displayUserMsg: DisplayMessage = {
      role: "user",
      content: trimmed || `Sent ${uploadedMeta.length} attachment${uploadedMeta.length > 1 ? "s" : ""}`,
      attachments: uploadedMeta.length > 0 ? uploadedMeta : undefined,
      createdAt: Date.now(),
      sourceInterface: surface,
    };
    const apiHistory: AoiChatMessage[] = [
      ...messages.map(({ role, content }) => ({ role, content })),
      { role: "user", content: effectivePrompt },
    ];
    if (activeThreadTitle === "New Chat" && trimmed) {
      setActiveThreadTitle(trimmed.slice(0, 36));
    }
    setShowQuickTools(false);
    setMessages((prev) => [...prev, displayUserMsg, { role: "assistant", content: "", createdAt: Date.now() }]);
    setStreaming(true);
    setToolBadge(routed.tier === 4 ? "AOI · OpenClaw Node" : "AOI · Hybrid Intelligence");
    onExpressionChange?.("thinking");
    playFridaySfx("thinking_pulse", settings.soundEnabled, settings.soundVolume);

    const reqId = `desk-${Date.now()}`;
    activeRequestRef.current = reqId;
    try {
      await desktopBridge.aoiChatStream(reqId, apiHistory, activeThreadId, chatAttachments, surface);
      setConnectionState("ready");
      recordTrace({
        intent: trimmed,
        tier: routed.tier,
        provider: routed.provider,
        capabilityId: routed.capabilityId,
        status: "streamed",
        totalMs: Math.round(performance.now() - tStart),
      });
    } catch (err) {
      setConnectionState("offline");
      setStreaming(false);
      setToolBadge(null);
      onExpressionChange?.("annoyed");
      setMessages((prev) => {
        const copy = [...prev];
        copy[copy.length - 1] = {
          role: "assistant",
          content: `AOI VPS unreachable (${String(err)}). Local commands (e.g. "Open Calculator", "Show CPU") still work offline.`,
        };
        return copy;
      });
    }
  };

  const startNewChat = () => {
    revokeAllObjectUrls();
    activeRequestRef.current = null;
    setStreaming(false);
    setToolBadge(null);
    setActiveThreadId(makeNewThreadId());
    setActiveThreadTitle("New Chat");
    setMessages([WELCOME_MSG]);
    setAttachments([]);
    setShowThreads(false);
    textareaRef.current?.focus();
  };

  const stopStreaming = () => {
    activeRequestRef.current = null;
    setStreaming(false);
    setToolBadge(null);
    onExpressionChange?.("neutral");
  };

  const regenerateLast = () => {
    if (streaming) return;
    const lastUserIdx = [...messages].reverse().findIndex((m) => m.role === "user");
    if (lastUserIdx < 0) return;
    const realIdx = messages.length - 1 - lastUserIdx;
    const lastPrompt = messages[realIdx]?.content;
    if (!lastPrompt) return;
    setMessages((prev) => prev.slice(0, realIdx));
    window.setTimeout(() => void sendMessage(lastPrompt), 20);
  };

  const filteredThreads = threadSearch.trim()
    ? threads.filter((t) => (t.title || "").toLowerCase().includes(threadSearch.trim().toLowerCase()))
    : threads;

  return (
    <div
      className={`fd-chat-panel ${dragOver ? "drag-over" : ""}`}
      onDragOver={(e) => {
        e.preventDefault();
        setDragOver(true);
      }}
      onDragLeave={() => setDragOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDragOver(false);
        if (e.dataTransfer.files?.length) addFiles(e.dataTransfer.files);
      }}
    >
      <div className="fd-chat-header">
        <div className="fd-chat-title" style={{ minWidth: 0, flex: 1 }}>
          <span className={`fd-status-dot ${connectionState === "ready" ? "online" : "offline"}`} />
          <span className="fd-truncate">{activeThreadTitle || "Friday"}</span>
          {connectionState === "ready" ? (
            <Wifi size={11} className="fd-muted" style={{ flexShrink: 0 }} />
          ) : (
            <WifiOff size={11} className="fd-warn" style={{ flexShrink: 0 }} />
          )}
        </div>
        <div className="fd-chat-actions">
          <button
            type="button"
            onClick={startNewChat}
            className="fd-icon-btn"
            title="New Chat"
          >
            <SquarePen size={12} />
          </button>
          <button
            type="button"
            onClick={() => {
              const next = !showThreads;
              setShowThreads(next);
              if (next) void loadSharedThreads(false);
            }}
            className={`fd-icon-btn ${showThreads ? "active" : ""}`}
            title={`Shared AOI Conversations (${threads.length})`}
          >
            <History size={12} />
          </button>
          {import.meta.env.DEV && (
            <button
              type="button"
              onClick={() => setShowInspector((s) => !s)}
              className={`fd-icon-btn ${showInspector ? "active" : ""}`}
              title="Developer Execution Inspector"
            >
              <Terminal size={12} />
            </button>
          )}
          <a
            href={settings.aoiBaseUrl}
            target="_blank"
            rel="noreferrer"
            title="Open AOI Web"
            className="fd-icon-btn"
          >
            <ArrowUpRight size={13} />
          </a>
          <button type="button" onClick={onToggleExpand} className="fd-icon-btn" title={expanded ? "Compact" : "Expand"}>
            {expanded ? <Minimize2 size={13} /> : <Maximize2 size={13} />}
          </button>
          <button type="button" onClick={onClose} className="fd-icon-btn" title="Close chat">
            <X size={13} />
          </button>
        </div>
      </div>

      {showThreads && (
        <div className="fd-chat-threads-bar">
          <div className="fd-row-gap" style={{ gap: 5, marginBottom: 5 }}>
            <div className="fd-thread-search-wrap">
              <Search size={10} className="fd-muted" />
              <input
                value={threadSearch}
                onChange={(e) => setThreadSearch(e.target.value)}
                placeholder="Search conversations…"
                className="fd-thread-search"
              />
            </div>
            <button type="button" className="fd-pill-action" onClick={startNewChat}>
              <Plus size={10} /> New
            </button>
          </div>
          <div className="fd-chat-threads-list">
            {filteredThreads.length === 0 ? (
              <span className="fd-muted" style={{ fontSize: 10, padding: "2px 4px" }}>
                No matching conversations
              </span>
            ) : (
              filteredThreads.map((t) => (
                <div
                  key={t.id}
                  className={`fd-chat-thread-item ${t.id === activeThreadId ? "active" : ""}`}
                  onClick={() => {
                    setActiveThreadId(t.id);
                    setActiveThreadTitle(t.title || "Conversation");
                    const mapped: DisplayMessage[] = (t.messages || [])
                      .filter((m) => (m.role === "user" || m.role === "assistant") && typeof m.content === "string")
                      .slice(-40)
                      .map((m) => ({
                        role: m.role,
                        content: m.content,
                        sourceInterface: m.sourceInterface,
                        createdAt: (m as { createdAt?: number }).createdAt,
                      }));
                    setMessages(mapped.length > 0 ? mapped : [WELCOME_MSG]);
                    setShowThreads(false);
                  }}
                >
                  <span className="fd-truncate" style={{ flex: 1 }}>
                    {t.title || "Conversation"}
                  </span>
                  <span className="fd-muted" style={{ fontSize: 9, flexShrink: 0 }}>
                    {t.messages?.length || 0}
                  </span>
                  <button
                    type="button"
                    className="fd-icon-btn fd-thread-del"
                    title="Delete conversation"
                    onClick={(e) => {
                      e.stopPropagation();
                      setThreads((prev) => prev.filter((x) => x.id !== t.id));
                      if (t.id === activeThreadId) startNewChat();
                      void desktopBridge.aoiDelete(`/api/chat/threads/${encodeURIComponent(t.id)}`).catch(() => {});
                    }}
                  >
                    <Trash2 size={10} />
                  </button>
                </div>
              ))
            )}
          </div>
        </div>
      )}

      <div ref={listRef} className="fd-chat-messages fd-chat-scroll">
        {messages.map((m, idx) => {
          const isLastAssistant = m.role === "assistant" && idx === messages.length - 1;
          const timeStr = formatMsgTime(m.createdAt);
          return (
            <div key={idx} className={`fd-msg-row ${m.role}`}>
              <div className={`fd-msg ${m.role}`}>
                {m.attachments && m.attachments.length > 0 && (
                  <div className="fd-msg-atts">
                    {m.attachments.map((att, ai) =>
                      att.previewUrl ? (
                        <img key={ai} src={att.previewUrl} alt={att.name} className="fd-msg-thumb" />
                      ) : (
                        <span key={ai} className="fd-msg-file-chip">
                          <FileIcon size={10} /> {att.name}
                        </span>
                      ),
                    )}
                  </div>
                )}
                {m.role === "assistant" ? (
                  m.content ? (
                    <ChatMarkdown content={m.content} />
                  ) : streaming && isLastAssistant ? (
                    <div className="fd-typing-dots" aria-label="Friday is thinking">
                      <span />
                      <span />
                      <span />
                    </div>
                  ) : null
                ) : (
                  <div className="fd-msg-user-text">{m.content}</div>
                )}
              </div>

              {(timeStr || (m.role === "assistant" && m.content && !streaming && idx > 0)) && (
                <div className={`fd-msg-meta ${m.role}`}>
                  {timeStr && <span>{timeStr}</span>}
                  {m.role === "assistant" && m.content && !streaming && idx > 0 && (
                    <div className="fd-msg-actions">
                      <button
                        type="button"
                        className="fd-msg-act-btn"
                        onClick={() => {
                          void navigator.clipboard?.writeText(m.content);
                          setCopiedMsgIdx(idx);
                          window.setTimeout(() => setCopiedMsgIdx((cur) => (cur === idx ? null : cur)), 1200);
                        }}
                        title="Copy"
                      >
                        {copiedMsgIdx === idx ? <Check size={10} /> : <Copy size={10} />}
                      </button>
                      {isLastAssistant && (
                        <button
                          type="button"
                          className="fd-msg-act-btn"
                          onClick={regenerateLast}
                          title="Regenerate response"
                        >
                          <RefreshCw size={10} />
                        </button>
                      )}
                    </div>
                  )}
                </div>
              )}
            </div>
          );
        })}

        {(messages.length <= 1 || showQuickTools) && !streaming && (
          <div className="fd-quick-prompts">
            {QUICK_PROMPTS.map((q) => (
              <button
                key={q.label}
                type="button"
                className="fd-quick-chip"
                onClick={() => void sendMessage(q.prompt)}
              >
                {q.label}
              </button>
            ))}
          </div>
        )}

        {disambiguate.length > 0 && (
          <div className="fd-disk-row">
            {disambiguate.map((c) => (
              <button
                key={c.displayName}
                type="button"
                className="fd-chip active"
                onClick={() => void sendMessage(c.query)}
              >
                {c.displayName}
              </button>
            ))}
          </div>
        )}
        {toolBadge && <div className="fd-tool-pill">{toolBadge}</div>}
      </div>

      {import.meta.env.DEV && showInspector && (
        <div className="fd-dev-motion-bar" style={{ margin: "0 8px 6px", maxHeight: 72, overflowY: "auto" }}>
          {devTraces.length === 0
            ? "DEV INSPECTOR · No executions yet"
            : devTraces.map((t, i) => (
                <div key={i}>
                  T{t.tier} · {t.provider} · {t.capabilityId} · {t.status} · {t.totalMs}ms
                </div>
              ))}
        </div>
      )}

      {attachments.length > 0 && (
        <div className="fd-att-strip">
          {attachments.map((att) => (
            <div key={att.id} className="fd-att-pill">
              {att.previewUrl ? (
                <img src={att.previewUrl} alt={att.name} className="fd-att-mini-img" />
              ) : (
                <FileIcon size={11} className="fd-accent" />
              )}
              <span className="fd-truncate" style={{ maxWidth: 96 }}>
                {att.name}
              </span>
              <button
                type="button"
                className="fd-att-rm"
                onClick={() => {
                  if (att.previewUrl) {
                    URL.revokeObjectURL(att.previewUrl);
                    objectUrlsRef.current.delete(att.previewUrl);
                  }
                  setAttachments((prev) => prev.filter((x) => x.id !== att.id));
                }}
                aria-label="Remove attachment"
              >
                <X size={10} />
              </button>
            </div>
          ))}
        </div>
      )}

      <form
        className="fd-chat-form"
        onSubmit={(e) => {
          e.preventDefault();
          void sendMessage();
        }}
      >
        <input
          ref={fileInputRef}
          type="file"
          multiple
          style={{ display: "none" }}
          onChange={(e) => {
            if (e.target.files?.length) addFiles(e.target.files);
            e.target.value = "";
          }}
        />
        <button
          type="button"
          className="fd-icon-btn"
          onClick={() => fileInputRef.current?.click()}
          title="Attach image, document, or media"
          aria-label="Attach file"
        >
          <Paperclip size={13} />
        </button>
        <button
          type="button"
          className={`fd-icon-btn ${showQuickTools ? "active" : ""}`}
          onClick={() => setShowQuickTools((v) => !v)}
          title="Quick actions & prompts"
          aria-label="Quick prompts"
        >
          <Sparkles size={13} />
        </button>
        <textarea
          ref={textareaRef}
          rows={1}
          value={input}
          onChange={(e) => {
            setInput(e.target.value);
            e.target.style.height = "auto";
            e.target.style.height = `${Math.min(84, e.target.scrollHeight)}px`;
          }}
          onPaste={(e) => {
            if (e.clipboardData?.files?.length) {
              addFiles(e.clipboardData.files);
            }
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              void sendMessage();
            }
          }}
          placeholder={
            connectionState === "offline"
              ? "AOI VPS offline — local commands still work…"
              : "Ask Friday anything… (Shift+Enter for new line)"
          }
          className="fd-chat-input fd-chat-textarea"
          autoFocus
        />
        {streaming ? (
          <button
            type="button"
            onClick={stopStreaming}
            className="fd-send-btn stop"
            title="Stop generating"
            aria-label="Stop"
          >
            <Square size={11} fill="currentColor" />
          </button>
        ) : (
          <button
            type="submit"
            disabled={!input.trim() && attachments.length === 0}
            className="fd-send-btn"
            aria-label="Send"
          >
            <Send size={13} />
          </button>
        )}
      </form>

      {onResizeStart && (
        <div
          className="fd-chat-resize-grip"
          onPointerDown={onResizeStart}
          title="Drag to resize chat"
          aria-hidden="true"
        />
      )}
    </div>
  );
}
