import * as React from "react";
import { motion } from "motion/react";
import { AlertTriangle, RefreshCw, RotateCcw } from "lucide-react";

import { FridayChatView } from "@/components/chat/FridayChatView";
import { IncomingNotificationOverlay } from "@/components/reminders/IncomingNotificationOverlay";
import { ReminderUndoSnackbar, type UndoReminderPayload } from "@/components/reminders/ReminderUndoSnackbar";
import { livingApi } from "@/lib/livingApi";
import { CommandPalette } from "@/components/shell/CommandPalette";
import { DockedMediaPlayer } from "@/components/shell/DockedMediaPlayer";
import { LeftRail } from "@/components/shell/LeftRail";
import { MobileBottomNav } from "@/components/shell/MobileBottomNav";
import { TokenPromptModal } from "@/components/shell/TokenPromptModal";
import { TopBar } from "@/components/shell/TopBar";
import { fridayCharacterController } from "@/character/controller";
import { MediaPlayerProvider } from "@/contexts/MediaPlayerContext";
import { ThemeProvider } from "@/contexts/ThemeContext";
import { useIntelOperations } from "@/hooks/useIntelOperations";
import { useReminderSync } from "@/hooks/useReminderSync";
import { Skeleton } from "@/components/ui/skeleton";
import { SpiderCrawlerCursor } from "@/components/ui/SpiderCrawlerCursor";
import { TooltipProvider } from "@/components/ui/tooltip";
import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import { ApiAuthError, nexusApi, requiresCredentialPrompt, setAuthToken } from "@/lib/api";
import type {
  ActiveSurface,
  HealthStatus,
  KnowledgeFilter,
  MemoryGraphData,
  NodeInfo,
  PocketDockTask,
  ProtocolMode,
  ProtocolState,
  PulseData,
  SentinelReport,
} from "@/types/nexus";

const DEFAULT_PROTOCOL: ProtocolState = {
  mode: "normal",
  title: "Normal Operations",
};

/** Temporarily disabled so floating Friday Mk-II companion owns spatial interaction cleanly. */
const ENABLE_SPIDER_CURSOR = false;

const FridayCompanionDock = React.lazy(
  () => import("@/components/character/FridayCompanionDock"),
);

const SHARE_QUEUE_KEY = "aoi_share_capture_queue";
type QueuedShare = { id: string; content: string };
function readShareQueue(): QueuedShare[] {
  try {
    const parsed: unknown = JSON.parse(window.localStorage.getItem(SHARE_QUEUE_KEY) || "[]");
    return Array.isArray(parsed) ? parsed.filter((item): item is QueuedShare =>
      Boolean(item && typeof item.id === "string" && typeof item.content === "string")) : [];
  } catch {
    return [];
  }
}
function writeShareQueue(items: QueuedShare[]): void {
  try {
    if (items.length) window.localStorage.setItem(SHARE_QUEUE_KEY, JSON.stringify(items));
    else window.localStorage.removeItem(SHARE_QUEUE_KEY);
  } catch {
    // Local storage may be unavailable in private browsing.
  }
}

interface SurfaceErrorBoundaryProps {
  resetKey: string;
  onReset?: () => void;
  children: React.ReactNode;
}

interface SurfaceErrorBoundaryState {
  error: Error | null;
}

export const CHUNK_RELOAD_STORAGE_KEY = "aoi.chunkReloadAt.v1";

function isStaleChunkError(error: Error | null | undefined): boolean {
  const msg = error?.message ?? "";
  return /Failed to fetch dynamically imported module|Importing a module script failed|Loading chunk [\w-]+ failed|error loading dynamically imported module/i.test(
    msg,
  );
}

function reloadOnceForStaleChunk(): boolean {
  if (typeof window === "undefined") return false;
  try {
    const now = Date.now();
    const last = Number(window.sessionStorage.getItem(CHUNK_RELOAD_STORAGE_KEY) || "0");
    if (now - last < 15_000) return false;
    window.sessionStorage.setItem(CHUNK_RELOAD_STORAGE_KEY, String(now));
    window.location.reload();
    return true;
  } catch {
    return false;
  }
}

export class SurfaceErrorBoundary extends React.Component<
  SurfaceErrorBoundaryProps,
  SurfaceErrorBoundaryState
> {
  state: SurfaceErrorBoundaryState = { error: null };

  static getDerivedStateFromError(error: Error): SurfaceErrorBoundaryState {
    return { error };
  }

  componentDidCatch(error: Error): void {
    if (isStaleChunkError(error)) {
      reloadOnceForStaleChunk();
    }
  }

  componentDidUpdate(prevProps: SurfaceErrorBoundaryProps): void {
    if (prevProps.resetKey !== this.props.resetKey && this.state.error) {
      this.setState({ error: null });
    }
  }

  private handleReset = (): void => {
    if (isStaleChunkError(this.state.error) && typeof window !== "undefined") {
      window.location.reload();
      return;
    }
    this.setState({ error: null });
    this.props.onReset?.();
  };

  render(): React.ReactNode {
    if (this.state.error) {
      const staleChunk = isStaleChunkError(this.state.error);
      return (
        <div className="mx-auto flex w-full max-w-3xl flex-col gap-3 p-6">
          <div
            role="alert"
            className="rounded-md border border-[var(--status-danger)]/40 bg-[var(--surface-1)] p-4 text-xs text-[var(--text-primary)]"
          >
            <div className="flex items-center gap-2 font-medium text-[var(--status-danger-text)]">
              <AlertTriangle className="size-4 shrink-0" />
              <span>{staleChunk ? "App Updated — Refresh Required" : "Surface Render Error"}</span>
            </div>
            <p className="mt-2 font-mono text-[var(--text-secondary)]">
              {staleChunk
                ? "A newer version of AOI was just deployed. Reload to load the latest interface."
                : this.state.error.message || "Unexpected rendering failure."}
            </p>
            <button
              type="button"
              onClick={this.handleReset}
              className="mt-3 inline-flex items-center gap-1.5 rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-3 py-1.5 text-xs text-[var(--text-primary)] transition-colors duration-150 hover:border-[var(--border-strong)]"
            >
              <RotateCcw className="size-3.5" />
              <span>{staleChunk ? "Reload AOI" : "Recover Surface"}</span>
            </button>
          </div>
        </div>
      );
    }

    return this.props.children;
  }
}

function NexusLoadingSkeleton() {
  return (
    <div
      data-testid="aoi-loading-skeleton"
      aria-busy="true"
      aria-label="Loading AOI telemetry"
      className="mx-auto flex w-full max-w-[1440px] flex-col gap-4 p-4 sm:p-6"
    >
      <div className="flex items-center justify-between">
        <Skeleton className="h-6 w-40" />
        <Skeleton className="h-8 w-24" />
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {[0, 1, 2, 3].map((slot) => (
          <div
            key={slot}
            className="surface-card flex h-[112px] flex-col justify-between p-4"
          >
            <Skeleton className="h-3.5 w-24" />
            <Skeleton className="h-6 w-32" />
            <Skeleton className="h-3 w-28" />
          </div>
        ))}
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <div className="surface-card h-[360px] space-y-3 p-4 lg:col-span-4">
          <Skeleton className="h-4 w-32" />
          <Skeleton className="h-16 w-full" />
          <Skeleton className="h-24 w-full" />
        </div>
        <div className="surface-card h-[360px] space-y-3 p-4 lg:col-span-5">
          <Skeleton className="h-4 w-40" />
          <Skeleton className="h-12 w-full" />
          <Skeleton className="h-12 w-full" />
          <Skeleton className="h-12 w-full" />
        </div>
        <div className="surface-card h-[360px] space-y-3 p-4 lg:col-span-3">
          <Skeleton className="h-4 w-28" />
          <Skeleton className="h-9 w-full" />
          <Skeleton className="h-32 w-full" />
        </div>
      </div>
    </div>
  );
}

const SIDEBAR_STORAGE_KEY = "nexus_sidebar_collapsed";

function readInitialSidebarCollapsed(): boolean {
  try {
    const stored = window.localStorage.getItem(SIDEBAR_STORAGE_KEY);
    if (stored === "0") return false;
    if (stored === "1") return true;
    // Default to slim Icon-First Memphis Dock in real browsers; keep expanded in jsdom unit tests
    if (typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent)) {
      return false;
    }
    return true;
  } catch {
    return false;
  }
}

export function App() {
  const reducedMotion = usePrefersReducedMotion();
  const [activeSurface, setActiveSurface] =
    React.useState<ActiveSurface>("chat");
  const [selectedNodeName, setSelectedNodeName] = React.useState<string | null>(
    null,
  );
  const [surfaceLoadAttempt, setSurfaceLoadAttempt] = React.useState(0);
  const secondarySurfaces = React.useMemo(
    () => ({
      SituationView: React.lazy(
        () => import("@/components/situation/SituationView"),
      ),
      ReminderCenterView: React.lazy(
        () => import("@/components/reminders/ReminderCenterView"),
      ),
      IntelFeedView: React.lazy(
        () => import("@/components/intel/IntelFeedView"),
      ),
      WeatherCenterView: React.lazy(
        () => import("@/components/weather/WeatherCenterView"),
      ),
      NeuralLabView: React.lazy(
        () => import("@/components/graph/NeuralLabView"),
      ),
      CouncilView: React.lazy(
        () => import("@/components/council/CouncilView"),
      ),
      CapabilitiesManagerView: React.lazy(
        () => import("@/components/capabilities/CapabilitiesManagerView"),
      ),
      GoogleDriveView: React.lazy(
        () => import("@/components/google/GoogleDriveView"),
      ),
      VaultView: React.lazy(
        () => import("@/components/vault/VaultView"),
      ),
      BeamView: React.lazy(
        () => import("@/components/beam/BeamView"),
      ),
      ControlCenterView: React.lazy(
        () => import("@/components/control/ControlCenterView"),
      ),
      SystemAwarenessView: React.lazy(
        () => import("@/components/awareness/SystemAwarenessView"),
      ),
      BugBountyView: React.lazy(
        () => import("@/components/bugbounty/BugBountyView"),
      ),
    }),
    [surfaceLoadAttempt],
  );
  const {
    SituationView,
    ReminderCenterView,
    IntelFeedView,
    WeatherCenterView,
    NeuralLabView,
    CouncilView,
    CapabilitiesManagerView,
    GoogleDriveView,
    VaultView,
    BeamView,
    ControlCenterView,
    SystemAwarenessView,
    BugBountyView,
  } = secondarySurfaces;
  const [knowledgeFilter, setKnowledgeFilter] =
    React.useState<KnowledgeFilter>("all");

  const [sidebarCollapsed, setSidebarCollapsed] = React.useState<boolean>(() =>
    readInitialSidebarCollapsed(),
  );
  const [folderTarget, setFolderTarget] = React.useState<import("@/types/nexus").DriveFolderTarget>();
  const [calendarTarget, setCalendarTarget] = React.useState<import("@/types/nexus").CalendarReferenceTarget>();
  const [chatSeed, setChatSeed] = React.useState<import("@/types/nexus").ChatDraft | null>(null);
  const [mobileNavOpen, setMobileNavOpen] = React.useState(false);
  const [commandPaletteOpen, setCommandPaletteOpen] = React.useState(false);
  const [tokenModalOpen, setTokenModalOpen] = React.useState(false);
  const [shareDraft, setShareDraft] = React.useState<string | null>(null);
  const [undoItem, setUndoItem] = React.useState<UndoReminderPayload | null>(null);
  const [shareStatus, setShareStatus] = React.useState<string | null>(null);

  const [health, setHealth] = React.useState<HealthStatus | null>(null);
  const [pulse, setPulse] = React.useState<PulseData | null>(null);
  const [nodes, setNodes] = React.useState<NodeInfo[]>([]);
  const [sentinel, setSentinel] = React.useState<SentinelReport | null>(null);
  const [graphData, setGraphData] = React.useState<MemoryGraphData | null>(null);
  const [graphLoading, setGraphLoading] = React.useState(false);
  const [tasks, setTasks] = React.useState<PocketDockTask[]>([]);

  const [initialLoading, setInitialLoading] = React.useState(true);
  const [loadError, setLoadError] = React.useState<string | null>(null);
  const [actionError, setActionError] = React.useState<string | null>(null);

  const mountedRef = React.useRef(true);
  const shareQueueSyncingRef = React.useRef(false);
  const loadTokenRef = React.useRef(0);
  const graphRequestRef = React.useRef<AbortController | null>(null);
  const pendingRetryRef = React.useRef<(() => Promise<void>) | null>(null);
  const tokenModalOpenRef = React.useRef(false);

  React.useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const promptForAuth = React.useCallback((retryFn?: () => Promise<void>) => {
    if (retryFn) {
      pendingRetryRef.current = retryFn;
    }
    // Already open means a prompt is on screen and will retry on submit; pushing again
    // would reset the input the user is typing into.
    if (tokenModalOpenRef.current) {
      return;
    }
    tokenModalOpenRef.current = true;
    setTokenModalOpen(true);
  }, []);

  /**
   * Route an error to the token prompt only when re-entering a credential can help.
   * Everything else becomes an inline message so a broken page never demands a secret.
   */
  const handleApiError = React.useCallback(
    (error: unknown, retryFn: () => Promise<void>, fallback: string) => {
      if (requiresCredentialPrompt(error)) {
        promptForAuth(retryFn);
        return;
      }
      if (error instanceof ApiAuthError) {
        setActionError("This action is not available in the current session.");
        return;
      }
      setActionError(error instanceof Error ? error.message : fallback);
    },
    [promptForAuth],
  );

  const loadAll = React.useCallback(async () => {
    const requestToken = ++loadTokenRef.current;

    const results = await Promise.allSettled([
      nexusApi.fetchHealth(),
      nexusApi.fetchPulse(),
      nexusApi.fetchNodes(),
      nexusApi.fetchPocketDockTasks(),
    ]);

    if (!mountedRef.current || loadTokenRef.current !== requestToken) {
      return;
    }

    const [healthRes, pulseRes, nodesRes, tasksRes] = results;

    if (healthRes.status === "fulfilled") {
      setHealth(healthRes.value);
    }
    if (pulseRes.status === "fulfilled") {
      setPulse(pulseRes.value);
    }
    if (nodesRes.status === "fulfilled") {
      setNodes(nodesRes.value.nodes);
      setSentinel(nodesRes.value.sentinel);
    }
    if (tasksRes.status === "fulfilled") {
      setTasks(tasksRes.value.tasks);
    }

    const rejected = results.filter(
      (res): res is PromiseRejectedResult => res.status === "rejected",
    );

    if (rejected.some((res) => requiresCredentialPrompt(res.reason))) {
      promptForAuth(() => loadAll());
    }

    const nonAuthError = rejected.find(
      (res) => !(res.reason instanceof ApiAuthError),
    );
    if (nonAuthError) {
      const msg =
        nonAuthError.reason instanceof Error
          ? nonAuthError.reason.message
          : "Unable to reach AOI bridge.";
      setLoadError(msg);
    } else if (rejected.length === 0) {
      setLoadError(null);
    }

    setInitialLoading(false);
  }, [promptForAuth]);

  React.useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const refreshMemoryGraph = React.useCallback(async () => {
    graphRequestRef.current?.abort();
    const controller = new AbortController();
    graphRequestRef.current = controller;
    setGraphLoading(true);
    try {
      const nextGraph = await nexusApi.fetchMemoryGraph(undefined, {
        limit: 100,
        signal: controller.signal,
      });
      if (mountedRef.current && !controller.signal.aborted) {
        setGraphData(nextGraph);
      }
    } catch (error) {
      if (!mountedRef.current || controller.signal.aborted) return;
      handleApiError(error, refreshMemoryGraph, "Failed to refresh memory graph.");
    } finally {
      if (mountedRef.current && graphRequestRef.current === controller) {
        graphRequestRef.current = null;
        setGraphLoading(false);
      }
    }
  }, [handleApiError]);

  // Auto-refresh Neural Graph whenever the user switches to it so newly learned nodes appear and flash in
  React.useEffect(() => {
    if (!initialLoading && activeSurface === "graph") {
      void refreshMemoryGraph();
      return () => graphRequestRef.current?.abort();
    }
  }, [activeSurface, initialLoading, refreshMemoryGraph]);

  const refreshPocketDockTasks = React.useCallback(async () => {
    try {
      const nextTasks = await nexusApi.fetchPocketDockTasks();
      if (mountedRef.current) {
        setTasks(nextTasks.tasks);
      }
    } catch (error) {
      if (!mountedRef.current) return;
      handleApiError(error, refreshPocketDockTasks, "Failed to refresh PocketDock tasks.");
    }
  }, [handleApiError]);

  const handleToggleSidebar = React.useCallback(() => {
    setSidebarCollapsed((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem(SIDEBAR_STORAGE_KEY, next ? "1" : "0");
      } catch {
        // Ignore storage errors in restricted contexts
      }
      return next;
    });
  }, []);

  React.useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "b") {
        event.preventDefault();
        handleToggleSidebar();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [handleToggleSidebar]);

  const handleSelectSurface = React.useCallback((surface: ActiveSurface) => {
    if (surface !== "graph") {
      setKnowledgeFilter("all");
    }
    setFolderTarget(undefined);
    setCalendarTarget(undefined);
    setSelectedNodeName(null);
    setActiveSurface(surface);
    setMobileNavOpen(false);
    fridayCharacterController.dispatchEvent({ type: "navigation.surface_changed", surface });
  }, []);

  const handleSelectSearchHit = React.useCallback((hit: import("@/types/nexus").PersonalOSSearchHit) => {
    if (hit.url) {
      try {
        const target = new URL(hit.url);
        if (target.protocol === "https:" || target.protocol === "http:") {
          window.open(target.href, "_blank", "noopener,noreferrer");
          return;
        }
      } catch {
        // Invalid or unsupported result links fall back to the owning AOI surface.
      }
    }
    if (hit.source_type === "conversation") handleSelectSurface("chat");
    else if (hit.source_type === "external_intel") handleSelectSurface("intel");
    else if (hit.source_type === "note" || hit.source_type === "personal_memory" || hit.source_type.startsWith("vector:")) handleSelectSurface("graph");
    else if (hit.source_type === "google_drive" || hit.source_type === "google_gmail") handleSelectSurface("drive");
    else handleSelectSurface("situation");
  }, [handleSelectSurface]);

  const handleSelectNode = React.useCallback((name: string) => {
    setKnowledgeFilter("all");
    setSelectedNodeName(name);
    setActiveSurface("situation");
    setMobileNavOpen(false);
  }, []);

  const handleSelectKnowledge = React.useCallback((filter: KnowledgeFilter) => {
    setSelectedNodeName(null);
    setKnowledgeFilter(filter);
    setActiveSurface("graph");
    setMobileNavOpen(false);
  }, []);

  const handleSelectProtocol = React.useCallback(
    async (mode: ProtocolMode) => {
      setActionError(null);
      try {
        const res = await nexusApi.setProtocol(mode);
        if (!mountedRef.current) return;
        setPulse((prev) =>
          prev
            ? { ...prev, protocol: res.protocol }
            : {
                mood: null,
                protocol: res.protocol,
                profile: null,
                campus: null,
                gaming: null,
                github: null,
                journey: [],
              },
        );
      } catch (error) {
        if (!mountedRef.current) return;
        handleApiError(error, () => handleSelectProtocol(mode), "Failed to switch protocol mode.");
      }
    },
    [handleApiError],
  );

  const handleRunDoctorHeal = React.useCallback(async () => {
    setActionError(null);
    try {
      await nexusApi.runNodeAction("vps", "doctor_heal");
      if (!mountedRef.current) return;
      setSelectedNodeName("vps");
      setActiveSurface("situation");
      await loadAll();
    } catch (error) {
      if (!mountedRef.current) return;
      handleApiError(error, handleRunDoctorHeal, "Failed to run friday-doctor --heal.");
    }
  }, [loadAll, handleApiError]);

  const handleAuthRequired = React.useCallback(() => {
    promptForAuth();
  }, [promptForAuth]);

  React.useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const keys = ["title", "text", "url"];
    if (!keys.some((key) => params.has(key))) return;
    const content = Array.from(new Set(keys.map((key) => params.get(key)?.trim() ?? "").filter(Boolean))).join("\n").slice(0, 12000);
    if (content) {
      setShareDraft(content);
      setShareStatus(null);
      setActiveSurface("situation");
    }
    keys.forEach((key) => params.delete(key));
    const query = params.toString();
    window.history.replaceState({}, "", window.location.pathname + (query ? "?" + query : "") + window.location.hash);
  }, []);

  const syncShareQueue = React.useCallback(async () => {
    if (shareQueueSyncingRef.current || navigator.onLine === false) return;
    const pending = readShareQueue();
    if (!pending.length) return;
    shareQueueSyncingRef.current = true;
    try {
      for (const item of pending) {
        try {
          await nexusApi.captureContentItem(item.content, "pwa-offline");
          writeShareQueue(readShareQueue().filter((queued) => queued.id !== item.id));
        } catch (error) {
          if (error instanceof ApiAuthError) handleAuthRequired();
          break;
        }
      }
    } finally {
      shareQueueSyncingRef.current = false;
    }
  }, [handleAuthRequired]);

  React.useEffect(() => {
    const onOnline = () => void syncShareQueue();
    window.addEventListener("online", onOnline);
    void syncShareQueue();
    return () => window.removeEventListener("online", onOnline);
  }, [syncShareQueue]);

  const handleShareSubmit = React.useCallback(async (askFriday = false) => {
    const content = shareDraft?.trim() ?? "";
    if (!content) return;
    try {
      const saved = await nexusApi.captureContentItem(content, "pwa-share");
      if (!askFriday) {
        setShareStatus(saved.duplicate ? "This item is already saved." : "Saved in your content inbox for review.");
        return;
      }
      let resolution = saved.item.metadata.resolution;
      if (saved.item.metadata.original_source_url) {
        try {
          resolution = (await nexusApi.resolveContentItem(saved.item.id)).resolution;
        } catch {
          // Friday can still explain what evidence is available from the capture itself.
        }
      }
      const title = resolution?.title || content.split("\n")[0] || "Shared item";
      const evidence = resolution?.text_excerpt || resolution?.caption_or_description ||
        (saved.item.metadata.platform === "user_supplied_text" ? content : "");
      const prompt = evidence
        ? ["Explain this shared item using only the accessible evidence below.",
           "Do not claim to have viewed or heard unavailable media. Separate source statements from verified facts.",
           "", "Title: " + title, "Platform: " + (resolution?.platform || saved.item.metadata.platform || "shared item"),
           "Evidence: " + evidence].join("\n")
        : "I shared a " + String(saved.item.metadata.platform || "web") + " item titled \"" + title +
          "\". AOI found no readable transcript or text, so do not infer its contents. " +
          "Tell me what transcript, screenshot, or excerpt I should provide.";
      setShareDraft(null);
      setShareStatus(null);
      setChatSeed({ id: "share-" + Date.now(), text: prompt });
      handleSelectSurface("chat");
    } catch (error) {
      if (error instanceof ApiAuthError) {
        handleAuthRequired();
      } else if (navigator.onLine === false || error instanceof TypeError) {
        const queue = readShareQueue();
        if (!queue.some((item) => item.content === content)) {
          queue.push({ id: "share-" + Date.now(), content });
          writeShareQueue(queue);
        }
        setShareStatus("Saved on this device. AOI will sync it when the connection returns.");
      } else {
        setShareStatus(error instanceof Error ? error.message : "Could not save this shared item.");
      }
    }
  }, [shareDraft, handleAuthRequired, handleSelectSurface]);

  const handleTokenSubmit = React.useCallback(
    (token: string) => {
      setAuthToken(token);
      tokenModalOpenRef.current = false;
      setTokenModalOpen(false);
      const retry = pendingRetryRef.current;
      pendingRetryRef.current = null;
      if (retry) {
        void retry();
      } else {
        void loadAll();
      }
    },
    [loadAll],
  );

  const handleTokenClose = React.useCallback(() => {
    tokenModalOpenRef.current = false;
    setTokenModalOpen(false);
    pendingRetryRef.current = null;
  }, []);

  const [intelDeferredReady, setIntelDeferredReady] = React.useState(false);
  React.useEffect(() => {
    const id = window.setTimeout(() => setIntelDeferredReady(true), 1800);
    return () => window.clearTimeout(id);
  }, []);

  const intelOps = useIntelOperations({
    enabled: activeSurface === "intel" || activeSurface === "situation" || intelDeferredReady,
    onRefreshAll: () => void loadAll(),
    onAuthRequired: handleAuthRequired,
  });

  const reminderSync = useReminderSync({
    enabled: true,
    onExternalChange: () => {
      void loadAll();
    },
    onAuthRequired: handleAuthRequired,
  });

  // Fire native OS notification (only when user granted permission) for new unacked alerts
  const seenAlertIdRef = React.useRef<number | null>(null);
  React.useEffect(() => {
    const alertsList = intelOps.intelStatus?.alerts ?? [];
    if (alertsList.length === 0) return;
    const latest = alertsList[0];
    if (seenAlertIdRef.current === null) {
      seenAlertIdRef.current = latest.id;
      return;
    }
    if (latest.id > seenAlertIdRef.current && !latest.acknowledged) {
      seenAlertIdRef.current = latest.id;
      if (
        typeof window !== "undefined" &&
        "Notification" in window &&
        Notification.permission === "granted"
      ) {
        try {
          new Notification(latest.title, { body: latest.message });
        } catch {
          // ignore browser notification failures
        }
      }
    }
  }, [intelOps.intelStatus?.alerts]);

  const intelSummary = React.useMemo(
    () => ({
      learning: intelOps.intelCrawling,
      percent: intelOps.intelStatus?.progress.percent ?? 0,
      autoScheduler: intelOps.intelStatus?.progress.auto_scheduler ?? false,
      // The status payload caps `nodes` at `nodes_limit` (500), so prefer the
      // authoritative `nodes_total` and fall back to the row count only when
      // the backend does not report a total.
      nodeCount:
        intelOps.intelStatus?.nodes_total ??
        intelOps.intelStatus?.nodes.length ??
        graphData?.intel_nodes?.length ??
        0,
      guardLevel: intelOps.intelStatus?.guard.level,
    }),
    [
      graphData?.intel_nodes?.length,
      intelOps.intelCrawling,
      intelOps.intelStatus,
    ],
  );

  const counts = React.useMemo(
    () => ({
      rules: graphData?.rules.length ?? 0,
      edges: graphData?.edges.length ?? 0,
      skills: graphData?.skills.length ?? 0,
      dreams: graphData?.dreams.length ?? 0,
    }),
    [graphData],
  );

  const activeProtocol = pulse?.protocol ?? DEFAULT_PROTOCOL;
  const activeSurfaceLabel = {
    situation: "Situation",
    reminders: "Reminder Center",
    intel: "Intel Feed",
    weather: "Weather",
    graph: "Neural Graph",
    council: "Council",
    drive: "Google Drive",
    vault: "Vault",
    beam: "Beam",
    control: "Token & Ops",
    bugbounty: "Bug Bounty",
    awareness: "Self-Model",
    capabilities: "Capabilities",
  }[activeSurface === "chat" ? "situation" : activeSurface];

  const renderSecondarySurface = () => {
    if (activeSurface === "situation") {
      return (
        <SituationView
          calendarTarget={calendarTarget}
          pulse={pulse}
          nodes={nodes}
          sentinel={sentinel}
          tasks={tasks}
          graphData={graphData}
          intelOps={intelOps}
          selectedNodeName={selectedNodeName}
          onSelectNode={handleSelectNode}
          onCloseNode={() => setSelectedNodeName(null)}
          onRefreshAll={() => void loadAll()}
          onAuthRequired={handleAuthRequired}
          onOpenIntel={() => handleSelectSurface("intel")}
          onAskFriday={(prompt, context) => {
            setChatSeed({ id: `ops-${Date.now()}`, text: prompt, context });
            handleSelectSurface("chat");
          }}
        />
      );
    }

    if (activeSurface === "reminders") {
      return (
        <ReminderCenterView
          reminderSync={reminderSync}
          onAuthRequired={handleAuthRequired}
          onTasksChanged={() => void refreshPocketDockTasks()}
        />
      );
    }

    if (activeSurface === "intel") {
      return (
        <IntelFeedView
          intelOps={intelOps}
          onOpenGraph={() => handleSelectSurface("graph")}
          onAskFriday={(prompt) => {
            setChatSeed({ id: `ask-${Date.now()}`, text: prompt });
            handleSelectSurface("chat");
          }}
        />
      );
    }

    if (activeSurface === "weather") {
      return (
        <WeatherCenterView
          onAuthRequired={handleAuthRequired}
          onAskFriday={(prompt) => {
            setChatSeed({ id: `weather-${Date.now()}`, text: prompt });
            handleSelectSurface("chat");
          }}
        />
      );
    }

    if (activeSurface === "graph") {
      return (
        <NeuralLabView
          graphData={graphData}
          graphLoading={graphLoading}
          knowledgeFilter={knowledgeFilter}
          onRefreshGraph={refreshMemoryGraph}
          onAuthRequired={handleAuthRequired}
          onAskFriday={(prompt, context) => {
            setChatSeed({ id: `note-${Date.now()}`, text: prompt, context });
            handleSelectSurface("chat");
          }}
        />
      );
    }

    if (activeSurface === "drive") {
      return (
        <GoogleDriveView
          folderTarget={folderTarget}
          onAuthRequired={handleAuthRequired}
          onAskFriday={(prompt, context) => {
            setChatSeed({ id: `drive-${Date.now()}`, text: prompt, context });
            handleSelectSurface("chat");
          }}
        />
      );
    }

    if (activeSurface === "vault") {
      return <VaultView onAuthRequired={handleAuthRequired} />;
    }

    if (activeSurface === "beam") {
      return <BeamView onAuthRequired={handleAuthRequired} />;
    }

    if (activeSurface === "control") {
      return <ControlCenterView onAuthRequired={handleAuthRequired} />;
    }

    if (activeSurface === "awareness") {
      return <SystemAwarenessView onAuthRequired={handleAuthRequired} />;
    }

    if (activeSurface === "bugbounty") {
      return (
        <BugBountyView
          onAuthRequired={handleAuthRequired}
          onAskFriday={(prompt) => {
            setChatSeed({ id: `bb-${Date.now()}`, text: prompt });
            handleSelectSurface("chat");
          }}
        />
      );
    }

    if (activeSurface === "capabilities") {
      return (
        <CapabilitiesManagerView
          onAuthRequired={handleAuthRequired}
          onAskFriday={(prompt) => {
            setChatSeed({ id: `cap-${Date.now()}`, text: prompt });
            handleSelectSurface("chat");
          }}
        />
      );
    }

    return (
      <CouncilView
        onTasksPushed={() => void refreshPocketDockTasks()}
        onAuthRequired={handleAuthRequired}
      />
    );
  };

  const seenIncomingIdsRef = React.useRef<Set<string>>(new Set());
  React.useEffect(() => {
    for (const alert of reminderSync.incomingAlerts) {
      if (!seenIncomingIdsRef.current.has(alert.notificationId)) {
        seenIncomingIdsRef.current.add(alert.notificationId);
        fridayCharacterController.dispatchEvent({
          type: "reminder.due",
          id: alert.notificationId,
          title: alert.reminder.title,
        });
      }
    }
  }, [reminderSync.incomingAlerts]);

  return (
    <ThemeProvider>
    <MediaPlayerProvider>
      <TooltipProvider delayDuration={200}>
        <div className="flex h-[100dvh] w-full overflow-hidden bg-[var(--bg-base)] text-[var(--text-primary)]">
        <LeftRail
          activeSurface={activeSurface}
          activeNodeName={selectedNodeName}
          knowledgeFilter={knowledgeFilter}
          nodes={nodes}
          counts={counts}
          protocol={activeProtocol}
          collapsed={sidebarCollapsed}
          intelBadge={{
            learning: intelSummary.learning,
            count: intelSummary.nodeCount,
          }}
          reminderDueCount={
            reminderSync.counts.attention ??
            ((reminderSync.counts.due ?? 0) + (reminderSync.counts.overdue ?? 0))
          }
          onSelectProtocol={(mode) => void handleSelectProtocol(mode)}
          onSelectSurface={handleSelectSurface}
          onSelectNode={handleSelectNode}
          onSelectKnowledge={handleSelectKnowledge}
          onOpenCommandPalette={() => setCommandPaletteOpen(true)}
          mobileOpen={mobileNavOpen}
          onCloseMobile={() => setMobileNavOpen(false)}
        />

        <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
          <TopBar
            health={health}
            mood={pulse?.mood ?? null}
            protocol={activeProtocol}
            activeSurface={activeSurface}
            knowledgeFilter={knowledgeFilter}
            intelSummary={intelSummary}
            alerts={intelOps.intelStatus?.alerts}
            unackedAlertsCount={intelOps.intelStatus?.unacked_alerts_count ?? 0}
            morningBrief={intelOps.intelStatus?.morning_brief}
            reminderSync={reminderSync}
            onAckAlerts={() => void intelOps.ackAllAlerts()}
            onRefreshMorningBrief={() => void intelOps.refreshMorningBrief()}
            sidebarCollapsed={sidebarCollapsed}
            onToggleSidebar={handleToggleSidebar}
            onSelectSurface={handleSelectSurface}
            onSelectProtocol={(mode) => void handleSelectProtocol(mode)}
            onOpenCommandPalette={() => setCommandPaletteOpen(true)}
            onOpenMobileNav={() => setMobileNavOpen(true)}
          />

          <main
            className={`safe-area-inset memphis-dots flex min-h-0 min-w-0 flex-1 flex-col overflow-x-hidden bg-[var(--bg-base)] ${
              activeSurface === "reminders" || activeSurface === "vault" || activeSurface === "beam" || activeSurface === "control" || activeSurface === "awareness" || activeSurface === "weather" || activeSurface === "bugbounty"
                ? "overflow-y-auto lg:overflow-hidden"
                : "overflow-y-auto"
            }`}
          >
            {(loadError || actionError) && (
              <div className="w-full px-4 pt-4 sm:px-6">
                <div
                  role="alert"
                  className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--status-danger)]/40 bg-[var(--surface-1)] px-4 py-2.5 text-[13px] text-[var(--text-primary)]"
                >
                  <div className="flex items-center gap-2">
                    <AlertTriangle
                      className="size-4 shrink-0 text-[var(--status-danger)]"
                      strokeWidth={1.5}
                    />
                    <span>{loadError ?? actionError}</span>
                  </div>
                  <div className="flex items-center gap-2">
                    {loadError && (
                      <button
                        type="button"
                        onClick={() => void loadAll()}
                        className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--border-default)] bg-[var(--surface-2)] px-3 text-xs font-medium text-[var(--text-primary)] transition-colors duration-150 hover:border-[var(--border-strong)]"
                      >
                        <RefreshCw className="size-3.5" strokeWidth={1.5} />
                        <span>Retry</span>
                      </button>
                    )}
                    {actionError && !loadError && (
                      <button
                        type="button"
                        onClick={() => setActionError(null)}
                        className="h-8 rounded-lg border border-[var(--border-subtle)] px-2.5 text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                      >
                        Dismiss
                      </button>
                    )}
                  </div>
                </div>
              </div>
            )}

            <SurfaceErrorBoundary
              resetKey={`${activeSurface}:${surfaceLoadAttempt}`}
              onReset={() => {
                setSurfaceLoadAttempt((attempt) => attempt + 1);
                void loadAll();
              }}
            >
              {initialLoading ? (
                <div className="flex min-h-0 flex-1 flex-col bg-[var(--bg-base)]">
                  <NexusLoadingSkeleton />
                </div>
              ) : (
                <>
                  {/* Keep FridayChatView mounted so active streams, drafts & replies keep running in the background across tabs */}
                  <div
                    className={
                      activeSurface === "chat"
                        ? "flex min-h-0 flex-1 flex-col bg-[var(--bg-base)]"
                        : "hidden"
                    }
                    aria-hidden={activeSurface !== "chat"}
                  >
                    <FridayChatView
                      pulse={pulse}
                      onAuthRequired={handleAuthRequired}
                      onOpenCouncil={() => handleSelectSurface("council")}
                      onOpenFolder={(target) => {
                        setFolderTarget(target);
                        setSelectedNodeName(null);
                        setActiveSurface("drive");
                        setMobileNavOpen(false);
                      }}
                      onOpenCalendarEvent={(target) => {
                        setCalendarTarget(target);
                        setSelectedNodeName(null);
                        setActiveSurface("situation");
                        setMobileNavOpen(false);
                      }}
                      onTasksPushed={() => void loadAll()}
                      initialDraft={chatSeed}
                      onInitialDraftConsumed={() => setChatSeed(null)}
                    />
                  </div>
                  {activeSurface !== "chat" && (
                    <motion.div
                      key={activeSurface}
                      initial={reducedMotion ? false : { opacity: 0, y: 6 }}
                      animate={{ opacity: 1, y: 0 }}
                      transition={{ duration: 0.18, ease: "easeOut" }}
                      className="flex min-h-0 flex-1 flex-col bg-[var(--bg-base)]"
                    >
                      <React.Suspense
                        fallback={
                          <div
                            role="status"
                            aria-live="polite"
                            aria-busy="true"
                            className="mx-auto flex w-full max-w-[1440px] flex-1 flex-col gap-4 p-4 sm:p-6"
                          >
                            <span className="text-[13px] text-[var(--text-secondary)]">
                              Loading {activeSurfaceLabel}…
                            </span>
                            <div
                              aria-hidden="true"
                              className="surface-card h-32 animate-pulse"
                            />
                          </div>
                        }
                      >
                        {renderSecondarySurface()}
                      </React.Suspense>
                    </motion.div>
                  )}
                </>
              )}
            </SurfaceErrorBoundary>
          </main>

          <MobileBottomNav
            activeSurface={activeSurface}
            onSelectSurface={handleSelectSurface}
            onOpenDrawer={() => setMobileNavOpen(true)}
          />
        </div>

        {shareDraft !== null && (
          <div role="dialog" aria-modal="true" aria-label="Save shared content" className="fixed inset-0 z-[70] flex items-center justify-center bg-[var(--overlay-backdrop)] p-4">
            <div className="w-full max-w-lg rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] p-4 shadow-2xl">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <h2 className="text-sm font-semibold text-[var(--text-primary)]">Save shared content</h2>
                  <p className="mt-1 text-xs text-[var(--text-muted)]">Friday will keep the source and wait for your decision.</p>
                </div>
                <button type="button" onClick={() => { setShareDraft(null); setShareStatus(null); }} aria-label="Close share dialog" className="rounded-md px-2 py-1 text-xs text-[var(--text-muted)] hover:text-[var(--text-primary)]">Close</button>
              </div>
              <textarea value={shareDraft} onChange={(event) => setShareDraft(event.target.value)} rows={5} aria-label="Shared link or text" className="mt-3 w-full resize-y rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-3 text-sm text-[var(--text-primary)]" />
              {shareStatus && <p role="status" className="mt-2 text-xs text-[var(--accent-soft)]">{shareStatus}</p>}
              <div className="mt-3 flex flex-wrap justify-end gap-2">
                <button type="button" onClick={() => { setShareDraft(null); setShareStatus(null); }} className="h-9 rounded-md border border-[var(--border-subtle)] px-3 text-xs text-[var(--text-secondary)]">Done</button>
                <button type="button" onClick={() => void handleShareSubmit(false)} className="h-9 rounded-md border border-[var(--accent-signal)]/40 bg-[var(--accent-signal)]/15 px-3 text-xs font-medium text-[var(--accent-soft)]">Save for later</button>
                <button type="button" onClick={() => void handleShareSubmit(true)} className="h-9 rounded-md bg-[var(--accent-signal)] px-3 text-xs font-medium text-black">Ask Friday</button>
              </div>
            </div>
          </div>
        )}

        <CommandPalette
          open={commandPaletteOpen}
          onClose={() => setCommandPaletteOpen(false)}
          nodes={nodes}
          rules={graphData?.rules ?? []}
          onSelectSurface={handleSelectSurface}
          onSelectNode={handleSelectNode}
          onRunDoctorHeal={() => void handleRunDoctorHeal()}
          onSelectSearchHit={handleSelectSearchHit}
          onAuthRequired={handleAuthRequired}
        />

        <TokenPromptModal
          open={tokenModalOpen}
          onSubmit={handleTokenSubmit}
          onClose={handleTokenClose}
        />
        <IncomingNotificationOverlay
          alerts={reminderSync.incomingAlerts}
          onDone={async (id) => {
            const target = reminderSync.reminders.find((r) => r.id === id);
            await reminderSync.completeReminder(id, true);
            fridayCharacterController.dispatchEvent({
              type: "reminder.completed",
              id,
              title: target?.title,
            });
            if (target) {
              setUndoItem({
                reminderId: id,
                title: target.title,
                action: "done",
                previousState: target.lifecycle_state,
                revision: target.revision + 1,
                expiresAtMs: Date.now() + 5000,
              });
            }
          }}
          onAck={async (id) => {
            await reminderSync.ackReminder(id);
            fridayCharacterController.dispatchEvent({ type: "reminder.acknowledged", id });
          }}
          onSnooze={(id, mins) => reminderSync.snoozeReminder(id, mins)}
          onDismiss={async (id) => {
            const target = reminderSync.reminders.find((r) => r.id === id);
            await reminderSync.dismissReminder(id);
            if (target) {
              setUndoItem({
                reminderId: id,
                title: target.title,
                action: "dismiss",
                previousState: target.lifecycle_state,
                revision: target.revision + 1,
                expiresAtMs: Date.now() + 5000,
              });
            }
          }}
          onDismissLocal={reminderSync.dismissAlertLocally}
          onOpenDetails={() => handleSelectSurface("reminders")}
        />
        <ReminderUndoSnackbar
          item={undoItem}
          onUndo={async (it) => {
            await livingApi.undoReminder(it.reminderId, {
              previous_state: it.previousState,
              expected_revision: it.revision,
              via: "web",
            });
            await reminderSync.refresh();
          }}
          onExpire={() => setUndoItem(null)}
        />
        <DockedMediaPlayer
          onOpenDeck={() => {
            handleSelectSurface("chat");
            window.setTimeout(() => {
              window.dispatchEvent(
                new CustomEvent("aoi:chat-surface-mode", { detail: "deck" }),
              );
            }, 0);
          }}
        />
        {ENABLE_SPIDER_CURSOR && <SpiderCrawlerCursor />}
        {typeof navigator !== "undefined" && !/jsdom/i.test(navigator.userAgent || "") && (
          <React.Suspense fallback={null}>
            <FridayCompanionDock
              onNavigateSurface={(surface) => handleSelectSurface(surface)}
              onFocusChat={() => {
                handleSelectSurface("chat");
                window.setTimeout(() => {
                  const input = document.querySelector<HTMLTextAreaElement>(
                    'textarea[placeholder*="Friday"], [data-chat-composer] textarea',
                  );
                  input?.focus();
                }, 80);
              }}
              onAskAboutArticle={(title, url) => {
                setChatSeed({
                  id: `article-${Date.now()}`,
                  text: `Ringkas dan analisa poin penting dari artikel ini: "${title}"${url ? ` (${url})` : ""}`,
                });
                handleSelectSurface("chat");
              }}
            />
          </React.Suspense>
        )}
      </div>
    </TooltipProvider>
    </MediaPlayerProvider>
    </ThemeProvider>
  );
}

export default App;
