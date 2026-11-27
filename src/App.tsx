import * as React from "react";
import { AlertTriangle, RefreshCw, RotateCcw } from "lucide-react";

import { CouncilView } from "@/components/council/CouncilView";
import { NeuralLabView } from "@/components/graph/NeuralLabView";
import { CommandPalette } from "@/components/shell/CommandPalette";
import { LeftRail } from "@/components/shell/LeftRail";
import { TokenPromptModal } from "@/components/shell/TokenPromptModal";
import { TopBar } from "@/components/shell/TopBar";
import { SituationView } from "@/components/situation/SituationView";
import { ApiAuthError, nexusApi, setAuthToken } from "@/lib/api";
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

interface SurfaceErrorBoundaryProps {
  resetKey: string;
  onReset?: () => void;
  children: React.ReactNode;
}

interface SurfaceErrorBoundaryState {
  error: Error | null;
}

export class SurfaceErrorBoundary extends React.Component<
  SurfaceErrorBoundaryProps,
  SurfaceErrorBoundaryState
> {
  state: SurfaceErrorBoundaryState = { error: null };

  static getDerivedStateFromError(error: Error): SurfaceErrorBoundaryState {
    return { error };
  }

  componentDidUpdate(prevProps: SurfaceErrorBoundaryProps): void {
    if (prevProps.resetKey !== this.props.resetKey && this.state.error) {
      this.setState({ error: null });
    }
  }

  private handleReset = (): void => {
    this.setState({ error: null });
    this.props.onReset?.();
  };

  render(): React.ReactNode {
    if (this.state.error) {
      return (
        <div className="mx-auto flex w-full max-w-3xl flex-col gap-3 p-6">
          <div
            role="alert"
            className="rounded-md border border-[#dc2626]/40 bg-[#0e0e12] p-4 text-xs text-[#ededec]"
          >
            <div className="flex items-center gap-2 font-medium text-[#dc2626]">
              <AlertTriangle className="size-4 shrink-0" />
              <span>Surface Render Error</span>
            </div>
            <p className="mt-2 font-mono text-[#8e8e93]">
              {this.state.error.message || "Unexpected rendering failure."}
            </p>
            <button
              type="button"
              onClick={this.handleReset}
              className="mt-3 inline-flex items-center gap-1.5 rounded border border-white/[0.16] bg-[#141419] px-3 py-1.5 text-xs text-[#ededec] transition-colors duration-150 hover:border-white/[0.32]"
            >
              <RotateCcw className="size-3.5" />
              <span>Recover Surface</span>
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
      data-testid="nexus-loading-skeleton"
      aria-busy="true"
      aria-label="Loading Friday Nexus telemetry"
      className="mx-auto flex w-full max-w-7xl flex-col gap-4 p-4 sm:p-5"
    >
      <div className="flex items-center justify-between">
        <div className="h-5 w-36 animate-pulse rounded bg-[#141419]" />
        <div className="h-7 w-20 animate-pulse rounded border border-white/[0.08] bg-[#0e0e12]" />
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {[0, 1, 2, 3].map((slot) => (
          <div
            key={slot}
            className="h-24 animate-pulse rounded-md border border-white/[0.08] bg-[#0e0e12]"
          />
        ))}
      </div>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <div className="h-64 animate-pulse rounded-md border border-white/[0.08] bg-[#0e0e12] xl:col-span-8" />
        <div className="h-64 animate-pulse rounded-md border border-white/[0.08] bg-[#0e0e12] xl:col-span-4" />
      </div>
    </div>
  );
}

export function App() {
  const [activeSurface, setActiveSurface] =
    React.useState<ActiveSurface>("situation");
  const [selectedNodeName, setSelectedNodeName] = React.useState<string | null>(
    null,
  );
  const [knowledgeFilter, setKnowledgeFilter] =
    React.useState<KnowledgeFilter>("all");
  const [simQuery, setSimQuery] = React.useState<string | null>(null);

  const [mobileNavOpen, setMobileNavOpen] = React.useState(false);
  const [commandPaletteOpen, setCommandPaletteOpen] = React.useState(false);
  const [tokenModalOpen, setTokenModalOpen] = React.useState(false);

  const [health, setHealth] = React.useState<HealthStatus | null>(null);
  const [pulse, setPulse] = React.useState<PulseData | null>(null);
  const [nodes, setNodes] = React.useState<NodeInfo[]>([]);
  const [sentinel, setSentinel] = React.useState<SentinelReport | null>(null);
  const [graphData, setGraphData] = React.useState<MemoryGraphData | null>(null);
  const [tasks, setTasks] = React.useState<PocketDockTask[]>([]);

  const [initialLoading, setInitialLoading] = React.useState(true);
  const [loadError, setLoadError] = React.useState<string | null>(null);
  const [actionError, setActionError] = React.useState<string | null>(null);

  const mountedRef = React.useRef(true);
  const loadTokenRef = React.useRef(0);
  const pendingRetryRef = React.useRef<(() => Promise<void>) | null>(null);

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
    setTokenModalOpen(true);
  }, []);

  const loadAll = React.useCallback(async () => {
    const requestToken = ++loadTokenRef.current;

    const results = await Promise.allSettled([
      nexusApi.fetchHealth(),
      nexusApi.fetchPulse(),
      nexusApi.fetchNodes(),
      nexusApi.fetchMemoryGraph(),
      nexusApi.fetchPocketDockTasks(),
    ]);

    if (!mountedRef.current || loadTokenRef.current !== requestToken) {
      return;
    }

    const [healthRes, pulseRes, nodesRes, graphRes, tasksRes] = results;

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
    if (graphRes.status === "fulfilled") {
      setGraphData(graphRes.value);
    }
    if (tasksRes.status === "fulfilled") {
      setTasks(tasksRes.value.tasks);
    }

    const rejected = results.filter(
      (res): res is PromiseRejectedResult => res.status === "rejected",
    );

    if (rejected.some((res) => res.reason instanceof ApiAuthError)) {
      promptForAuth(() => loadAll());
    }

    const nonAuthError = rejected.find(
      (res) => !(res.reason instanceof ApiAuthError),
    );
    if (nonAuthError) {
      const msg =
        nonAuthError.reason instanceof Error
          ? nonAuthError.reason.message
          : "Unable to reach Friday Nexus bridge.";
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
    try {
      const nextGraph = await nexusApi.fetchMemoryGraph();
      if (mountedRef.current) {
        setGraphData(nextGraph);
      }
    } catch (error) {
      if (!mountedRef.current) return;
      if (error instanceof ApiAuthError) {
        promptForAuth(refreshMemoryGraph);
      } else {
        setActionError(
          error instanceof Error
            ? error.message
            : "Failed to refresh memory graph.",
        );
      }
    }
  }, [promptForAuth]);

  const refreshPocketDockTasks = React.useCallback(async () => {
    try {
      const nextTasks = await nexusApi.fetchPocketDockTasks();
      if (mountedRef.current) {
        setTasks(nextTasks.tasks);
      }
    } catch (error) {
      if (!mountedRef.current) return;
      if (error instanceof ApiAuthError) {
        promptForAuth(refreshPocketDockTasks);
      } else {
        setActionError(
          error instanceof Error
            ? error.message
            : "Failed to refresh PocketDock tasks.",
        );
      }
    }
  }, [promptForAuth]);

  const handleSelectSurface = React.useCallback((surface: ActiveSurface) => {
    if (surface !== "sim") {
      setSimQuery(null);
    }
    setActiveSurface(surface);
    setMobileNavOpen(false);
  }, []);

  const handleSelectNode = React.useCallback((name: string) => {
    setSimQuery(null);
    setSelectedNodeName(name);
    setActiveSurface("situation");
    setMobileNavOpen(false);
  }, []);

  const handleSelectKnowledge = React.useCallback((filter: KnowledgeFilter) => {
    setKnowledgeFilter(filter);
    setActiveSurface((prev) => (prev === "sim" ? "sim" : "graph"));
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
        if (error instanceof ApiAuthError) {
          promptForAuth(() => handleSelectProtocol(mode));
        } else {
          setActionError(
            error instanceof Error
              ? error.message
              : "Failed to switch protocol mode.",
          );
        }
      }
    },
    [promptForAuth],
  );

  const handleRunSim = React.useCallback((scenario: string) => {
    setSimQuery(scenario);
    setActiveSurface("sim");
    setMobileNavOpen(false);
  }, []);

  const handleSimQueryConsumed = React.useCallback(() => {
    setSimQuery(null);
  }, []);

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
      if (error instanceof ApiAuthError) {
        promptForAuth(handleRunDoctorHeal);
      } else {
        setActionError(
          error instanceof Error
            ? error.message
            : "Failed to run friday-doctor --heal.",
        );
      }
    }
  }, [loadAll, promptForAuth]);

  const handleAuthRequired = React.useCallback(() => {
    promptForAuth();
  }, [promptForAuth]);

  const handleTokenSubmit = React.useCallback(
    (token: string) => {
      setAuthToken(token);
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
    setTokenModalOpen(false);
    pendingRetryRef.current = null;
  }, []);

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

  const renderSurface = () => {
    if (initialLoading) {
      return <NexusLoadingSkeleton />;
    }

    if (activeSurface === "situation") {
      return (
        <SituationView
          pulse={pulse}
          nodes={nodes}
          sentinel={sentinel}
          tasks={tasks}
          selectedNodeName={selectedNodeName}
          onSelectNode={handleSelectNode}
          onCloseNode={() => setSelectedNodeName(null)}
          onRefreshAll={() => void loadAll()}
          onAuthRequired={handleAuthRequired}
        />
      );
    }

    if (activeSurface === "graph" || activeSurface === "sim") {
      return (
        <NeuralLabView
          graphData={graphData}
          knowledgeFilter={knowledgeFilter}
          initialSimQuery={activeSurface === "sim" ? simQuery : null}
          onSimQueryConsumed={handleSimQueryConsumed}
          onRefreshGraph={refreshMemoryGraph}
          onAuthRequired={handleAuthRequired}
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

  return (
    <div className="flex min-h-screen flex-col bg-[#09090b] text-[#ededec]">
      <TopBar
        health={health}
        mood={pulse?.mood ?? null}
        protocol={activeProtocol}
        activeSurface={activeSurface}
        onSelectSurface={handleSelectSurface}
        onSelectProtocol={(mode) => void handleSelectProtocol(mode)}
        onOpenCommandPalette={() => setCommandPaletteOpen(true)}
        onOpenMobileNav={() => setMobileNavOpen(true)}
      />

      <div className="flex min-h-0 flex-1">
        <LeftRail
          activeSurface={activeSurface}
          activeNodeName={selectedNodeName}
          knowledgeFilter={knowledgeFilter}
          nodes={nodes}
          counts={counts}
          protocol={activeProtocol}
          onSelectProtocol={(mode) => void handleSelectProtocol(mode)}
          onSelectSurface={handleSelectSurface}
          onSelectNode={handleSelectNode}
          onSelectKnowledge={handleSelectKnowledge}
          mobileOpen={mobileNavOpen}
          onCloseMobile={() => setMobileNavOpen(false)}
        />

        <main className="flex min-w-0 flex-1 flex-col bg-[#09090b]">
          {(loadError || actionError) && (
            <div className="px-4 pt-4 sm:px-5">
              <div
                role="alert"
                className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 rounded-md border border-[#dc2626]/40 bg-[#0e0e12] px-4 py-2.5 text-xs text-[#ededec]"
              >
                <div className="flex items-center gap-2">
                  <AlertTriangle className="size-4 shrink-0 text-[#dc2626]" />
                  <span>{loadError ?? actionError}</span>
                </div>
                <div className="flex items-center gap-2">
                  {loadError && (
                    <button
                      type="button"
                      onClick={() => void loadAll()}
                      className="inline-flex items-center gap-1.5 rounded border border-white/[0.16] bg-[#141419] px-2.5 py-1 text-xs text-[#ededec] transition-colors duration-150 hover:border-white/[0.32]"
                    >
                      <RefreshCw className="size-3" />
                      <span>Retry</span>
                    </button>
                  )}
                  {actionError && !loadError && (
                    <button
                      type="button"
                      onClick={() => setActionError(null)}
                      className="rounded border border-white/[0.08] px-2 py-1 text-xs text-[#8e8e93] hover:text-[#ededec]"
                    >
                      Dismiss
                    </button>
                  )}
                </div>
              </div>
            </div>
          )}

          <SurfaceErrorBoundary
            resetKey={activeSurface}
            onReset={() => void loadAll()}
          >
            {renderSurface()}
          </SurfaceErrorBoundary>
        </main>
      </div>

      <CommandPalette
        open={commandPaletteOpen}
        onClose={() => setCommandPaletteOpen(false)}
        nodes={nodes}
        rules={graphData?.rules ?? []}
        onSelectSurface={handleSelectSurface}
        onSelectNode={handleSelectNode}
        onRunSim={handleRunSim}
        onRunDoctorHeal={() => void handleRunDoctorHeal()}
      />

      <TokenPromptModal
        open={tokenModalOpen}
        onSubmit={handleTokenSubmit}
        onClose={handleTokenClose}
      />
    </div>
  );
}

export default App;
