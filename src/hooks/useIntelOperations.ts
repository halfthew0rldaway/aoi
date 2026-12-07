import * as React from "react";

import { nexusApi, requiresCredentialPrompt } from "@/lib/api";
import type {
  IntelAcquiredArticlesPage,
  IntelMaintenanceReport,
  IntelNodesPage,
  IntelStatusResponse,
} from "@/types/nexus";

const IS_JSDOM =
  typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent);

export interface IntelCliOutput {
  cli: string;
  output: string;
  ok: boolean;
}

export interface UseIntelOperationsOptions {
  enabled?: boolean;
  onRefreshAll?: () => void;
  onAuthRequired: () => void;
}

export interface IntelOperationsController {
  intelStatus: IntelStatusResponse | null;
  acquiredArticlesPage: IntelAcquiredArticlesPage | null;
  acquiredArticlesLoading: boolean;
  acquiredArticlesError: string | null;
  archivedNodesPage: IntelNodesPage | null;
  archivedNodesLoading: boolean;
  archivedNodesError: string | null;
  intelCrawling: boolean;
  runningCli: string | null;
  cliOutput: IntelCliOutput | null;
  loadIntelStatus: () => Promise<void>;
  triggerCrawl: (categories?: string[]) => Promise<void>;
  crawlTopic: (topic: string, category?: string) => Promise<void>;
  updateNodeStatus: (
    nodeId: number,
    status: "candidate" | "verified" | "contested" | "archived",
  ) => Promise<void>;
  linkNodeEdge: (nodeId: number) => Promise<void>;
  rollbackBatch: (batchId?: string) => Promise<void>;
  maintainDb: () => Promise<IntelMaintenanceReport | null>;
  loadAcquiredArticles: (params?: { after_url_hash?: string | null; status?: string; query?: string }) => Promise<void>;
  loadArchivedNodes: (params?: { after_id?: number | null }) => Promise<void>;
  restoreNode: (nodeId: number) => Promise<void>;
  updateNodePin: (nodeId: number, pinned: boolean) => Promise<void>;
  updateNodeProtection: (nodeId: number, protectedState: boolean) => Promise<void>;
  updateCategoryProtection: (category: string, protectedState: boolean) => Promise<void>;
  updateCategoryLifecycle: (category: string, lifecycleClass: string) => Promise<void>;
  toggleScheduler: (enabled: boolean) => Promise<void>;
  toggleSystemdTimer: (enabled: boolean) => Promise<void>;
  refreshDigest: () => Promise<void>;
  refreshBom: () => Promise<void>;
  updateBomTargetBudget: (bomId: string, targetPriceIdr: number) => Promise<void>;
  refreshMorningBrief: () => Promise<void>;
  ackAlert: (alertId: number) => Promise<void>;
  ackAllAlerts: () => Promise<void>;
  createWatchlist: (payload: {
    label: string;
    kind: string;
    pattern: string;
    threshold?: number;
  }) => Promise<void>;
  toggleWatchlist: (wlId: string, enabled: boolean) => Promise<void>;
  runCli: (cliName: string) => Promise<void>;
}

const ACTIVE_CRAWL_STATES = new Set([
  "preflight",
  "crawling",
  "synthesizing",
  "consolidating",
]);

export function useIntelOperations({
  enabled = true,
  onRefreshAll,
  onAuthRequired,
}: UseIntelOperationsOptions): IntelOperationsController {
  const [intelStatus, setIntelStatus] =
    React.useState<IntelStatusResponse | null>(null);
  const [acquiredArticlesPage, setAcquiredArticlesPage] =
    React.useState<IntelAcquiredArticlesPage | null>(null);
  const [acquiredArticlesLoading, setAcquiredArticlesLoading] = React.useState(false);
  const [acquiredArticlesError, setAcquiredArticlesError] = React.useState<string | null>(null);
  const [archivedNodesPage, setArchivedNodesPage] = React.useState<IntelNodesPage | null>(null);
  const [archivedNodesLoading, setArchivedNodesLoading] = React.useState(false);
  const [archivedNodesError, setArchivedNodesError] = React.useState<string | null>(null);
  const [intelCrawling, setIntelCrawling] = React.useState(false);
  const [runningCli, setRunningCli] = React.useState<string | null>(null);
  const [cliOutput, setCliOutput] = React.useState<IntelCliOutput | null>(null);

  const loadIntelStatus = React.useCallback(async () => {
    try {
      const status = await nexusApi.fetchIntelStatus();
      setIntelStatus(status);
      setIntelCrawling(ACTIVE_CRAWL_STATES.has(status.progress.state));
    } catch {
      // Offline / snapshot fallback
    }
  }, []);

  const triggerCrawl = React.useCallback(
    async (categories?: string[]) => {
      setIntelCrawling(true);
      try {
        await nexusApi.triggerIntelCrawl({ categories, force: false });
        void loadIntelStatus();
      } catch (error) {
        setIntelCrawling(false);
        if (requiresCredentialPrompt(error)) {
          onAuthRequired();
        }
      }
    },
    [loadIntelStatus, onAuthRequired],
  );

  const updateNodeStatus = React.useCallback(
    async (
      nodeId: number,
      status: "candidate" | "verified" | "contested" | "archived",
    ) => {
      try {
        await nexusApi.updateIntelNodeStatus(nodeId, status);
        await loadIntelStatus();
        onRefreshAll?.();
      } catch (error) {
        if (requiresCredentialPrompt(error)) {
          onAuthRequired();
        }
      }
    },
    [loadIntelStatus, onAuthRequired, onRefreshAll],
  );

  const rollbackBatch = React.useCallback(
    async (batchId?: string) => {
      try {
        await nexusApi.rollbackIntelBatch(batchId);
        await loadIntelStatus();
        onRefreshAll?.();
      } catch (error) {
        if (requiresCredentialPrompt(error)) {
          onAuthRequired();
        }
      }
    },
    [loadIntelStatus, onAuthRequired, onRefreshAll],
  );

  const maintainDb = React.useCallback(async (): Promise<IntelMaintenanceReport | null> => {
    try {
      const report = await nexusApi.maintainIntelDb();
      await loadIntelStatus();
      return report;
    } catch (error) {
      if (requiresCredentialPrompt(error)) {
        onAuthRequired();
      }
      return null;
    }
  }, [loadIntelStatus, onAuthRequired]);

  const loadAcquiredArticles = React.useCallback(
    async (params: { after_url_hash?: string | null; status?: string; query?: string } = {}) => {
      setAcquiredArticlesLoading(true);
      setAcquiredArticlesError(null);
      try {
        const page = await nexusApi.fetchAcquiredIntelArticles({ limit: 20, ...params });
        setAcquiredArticlesPage(page);
      } catch (error) {
        setAcquiredArticlesError("Could not load acquired feed records. Check the connection and try again.");
        if (requiresCredentialPrompt(error)) onAuthRequired();
      } finally {
        setAcquiredArticlesLoading(false);
      }
    },
    [onAuthRequired],
  );

  const loadArchivedNodes = React.useCallback(
    async (params: { after_id?: number | null } = {}) => {
      setArchivedNodesLoading(true);
      setArchivedNodesError(null);
      try {
        const page = await nexusApi.fetchIntelNodes({
          limit: 20,
          after_id: params.after_id,
          status: "archived",
          include_archived: true,
          include_expired: true,
        });
        setArchivedNodesPage(page);
      } catch (error) {
        setArchivedNodesError("Could not load archived knowledge. Check the connection and try again.");
        if (requiresCredentialPrompt(error)) onAuthRequired();
      } finally {
        setArchivedNodesLoading(false);
      }
    },
    [onAuthRequired],
  );

  const restoreNode = React.useCallback(
    async (nodeId: number) => {
      try {
        await nexusApi.restoreIntelNode(nodeId);
        await Promise.all([loadIntelStatus(), loadArchivedNodes()]);
      } catch (error) {
        if (requiresCredentialPrompt(error)) onAuthRequired();
      }
    },
    [loadArchivedNodes, loadIntelStatus, onAuthRequired],
  );

  const updateNodePin = React.useCallback(
    async (nodeId: number, pinned: boolean) => {
      try {
        await nexusApi.setIntelNodePin(nodeId, pinned);
        await loadIntelStatus();
      } catch (error) {
        if (requiresCredentialPrompt(error)) onAuthRequired();
      }
    },
    [loadIntelStatus, onAuthRequired],
  );

  const updateNodeProtection = React.useCallback(
    async (nodeId: number, protectedState: boolean) => {
      try {
        await nexusApi.setIntelNodeProtection(nodeId, protectedState);
        await loadIntelStatus();
      } catch (error) {
        if (requiresCredentialPrompt(error)) onAuthRequired();
      }
    },
    [loadIntelStatus, onAuthRequired],
  );

  const updateCategoryProtection = React.useCallback(
    async (category: string, protectedState: boolean) => {
      try {
        await nexusApi.setIntelCategoryProtection(category, protectedState);
        await loadIntelStatus();
      } catch (error) {
        if (requiresCredentialPrompt(error)) onAuthRequired();
      }
    },
    [loadIntelStatus, onAuthRequired],
  );

  const updateCategoryLifecycle = React.useCallback(
    async (category: string, lifecycleClass: string) => {
      try {
        await nexusApi.setIntelCategoryLifecycle(category, lifecycleClass);
        await loadIntelStatus();
      } catch (error) {
        if (requiresCredentialPrompt(error)) onAuthRequired();
      }
    },
    [loadIntelStatus, onAuthRequired],
  );

  const toggleScheduler = React.useCallback(
    async (enabled: boolean) => {
      try {
        await nexusApi.toggleIntelScheduler(enabled);
        await loadIntelStatus();
      } catch (error) {
        if (requiresCredentialPrompt(error)) {
          onAuthRequired();
        }
      }
    },
    [loadIntelStatus, onAuthRequired],
  );

  const createWatchlist = React.useCallback(
    async (payload: {
      label: string;
      kind: string;
      pattern: string;
      threshold?: number;
    }) => {
      try {
        await nexusApi.createWatchlist(payload);
        await loadIntelStatus();
      } catch (error) {
        if (requiresCredentialPrompt(error)) {
          onAuthRequired();
        }
      }
    },
    [loadIntelStatus, onAuthRequired],
  );

  const toggleWatchlist = React.useCallback(
    async (wlId: string, enabled: boolean) => {
      try {
        await nexusApi.toggleWatchlist(wlId, enabled);
        await loadIntelStatus();
      } catch (error) {
        if (requiresCredentialPrompt(error)) {
          onAuthRequired();
        }
      }
    },
    [loadIntelStatus, onAuthRequired],
  );

  const runCli = React.useCallback(
    async (cliName: string) => {
      setRunningCli(cliName);
      try {
        const res = await nexusApi.runIntelCli(cliName);
        setCliOutput({
          cli: cliName,
          output: res.output || res.error || `Exited with code ${res.exit_code}`,
          ok: res.ok,
        });
        await loadIntelStatus();
      } catch (error) {
        if (requiresCredentialPrompt(error)) {
          onAuthRequired();
        }
      } finally {
        setRunningCli(null);
      }
    },
    [loadIntelStatus, onAuthRequired],
  );

  const crawlTopic = React.useCallback(
    async (topic: string, category?: string) => {
      setIntelCrawling(true);
      try {
        await nexusApi.crawlCustomTopic(topic, category);
        await loadIntelStatus();
        onRefreshAll?.();
      } catch (error) {
        if (requiresCredentialPrompt(error)) {
          onAuthRequired();
        }
      } finally {
        setIntelCrawling(false);
      }
    },
    [loadIntelStatus, onAuthRequired, onRefreshAll],
  );

  const linkNodeEdge = React.useCallback(
    async (nodeId: number) => {
      try {
        await nexusApi.linkIntelNodeEdge(nodeId);
        onRefreshAll?.();
      } catch (error) {
        if (requiresCredentialPrompt(error)) {
          onAuthRequired();
        }
      }
    },
    [onAuthRequired, onRefreshAll],
  );

  const toggleSystemdTimer = React.useCallback(
    async (nextEnabled: boolean) => {
      try {
        await nexusApi.toggleSystemdTimer(nextEnabled);
        await loadIntelStatus();
      } catch (error) {
        if (requiresCredentialPrompt(error)) {
          onAuthRequired();
        }
      }
    },
    [loadIntelStatus, onAuthRequired],
  );

  const refreshDigest = React.useCallback(async () => {
    try {
      await nexusApi.refreshDigest();
      await loadIntelStatus();
    } catch (error) {
      if (requiresCredentialPrompt(error)) {
        onAuthRequired();
      }
    }
  }, [loadIntelStatus, onAuthRequired]);

  const refreshBom = React.useCallback(async () => {
    try {
      await nexusApi.refreshBom();
      await loadIntelStatus();
    } catch (error) {
      if (requiresCredentialPrompt(error)) {
        onAuthRequired();
      }
    }
  }, [loadIntelStatus, onAuthRequired]);

  const updateBomTargetBudget = React.useCallback(
    async (bomId: string, targetPriceIdr: number) => {
      try {
        await nexusApi.updateBomTargetBudget(bomId, targetPriceIdr);
        await loadIntelStatus();
      } catch (error) {
        if (requiresCredentialPrompt(error)) {
          onAuthRequired();
        }
      }
    },
    [loadIntelStatus, onAuthRequired],
  );

  const refreshMorningBrief = React.useCallback(async () => {
    try {
      await nexusApi.generateMorningBrief();
      await loadIntelStatus();
    } catch (error) {
      if (requiresCredentialPrompt(error)) {
        onAuthRequired();
      }
    }
  }, [loadIntelStatus, onAuthRequired]);

  const ackAlert = React.useCallback(
    async (alertId: number) => {
      try {
        await nexusApi.ackAlert(alertId);
        await loadIntelStatus();
      } catch (error) {
        if (requiresCredentialPrompt(error)) {
          onAuthRequired();
        }
      }
    },
    [loadIntelStatus, onAuthRequired],
  );

  const ackAllAlerts = React.useCallback(async () => {
    try {
      await nexusApi.ackAllAlerts();
      await loadIntelStatus();
    } catch (error) {
      if (requiresCredentialPrompt(error)) {
        onAuthRequired();
      }
    }
  }, [loadIntelStatus, onAuthRequired]);

  // Initial load & periodic background sync
  React.useEffect(() => {
    if (IS_JSDOM || !enabled) {
      return;
    }
    const refreshWhenVisible = () => {
      if (document.visibilityState !== "hidden") void loadIntelStatus();
    };
    refreshWhenVisible();
    const id = window.setInterval(() => {
      refreshWhenVisible();
    }, 15000);
    document.addEventListener("visibilitychange", refreshWhenVisible);
    return () => {
      window.clearInterval(id);
      document.removeEventListener("visibilitychange", refreshWhenVisible);
    };
  }, [enabled, loadIntelStatus]);

  // Fast 1.2s progress polling while learning / crawling is active
  React.useEffect(() => {
    if (IS_JSDOM || !enabled || !intelCrawling) {
      return;
    }
    const id = window.setInterval(() => {
      if (document.visibilityState === "hidden") return;
      void nexusApi
        .fetchIntelProgress()
        .then((prog) => {
          setIntelStatus((prev) =>
            prev
              ? {
                  ...prev,
                  guard: prog.guard,
                  progress: {
                    state: prog.state,
                    stage: prog.stage,
                    active_cli: prog.active_cli,
                    active_feed: prog.active_feed,
                    percent: prog.percent,
                    scanned: prog.scanned,
                    merged: prog.merged,
                    created: prog.created,
                    rejected: prog.rejected,
                    started_at: prog.started_at,
                    finished_at: prog.finished_at,
                    last_error: prog.last_error,
                    auto_scheduler: prog.auto_scheduler,
                  },
                }
              : prev,
          );
          if (!ACTIVE_CRAWL_STATES.has(prog.state)) {
            setIntelCrawling(false);
            void loadIntelStatus();
            onRefreshAll?.();
          }
        })
        .catch(() => {
          setIntelCrawling(false);
        });
    }, 1200);
    return () => window.clearInterval(id);
  }, [intelCrawling, loadIntelStatus, onRefreshAll]);

  return {
    intelStatus,
    acquiredArticlesPage,
    acquiredArticlesLoading,
    acquiredArticlesError,
    archivedNodesPage,
    archivedNodesLoading,
    archivedNodesError,
    intelCrawling,
    runningCli,
    cliOutput,
    loadIntelStatus,
    triggerCrawl,
    crawlTopic,
    updateNodeStatus,
    linkNodeEdge,
    rollbackBatch,
    maintainDb,
    loadAcquiredArticles,
    loadArchivedNodes,
    restoreNode,
    updateNodePin,
    updateNodeProtection,
    updateCategoryProtection,
    updateCategoryLifecycle,
    toggleScheduler,
    toggleSystemdTimer,
    refreshDigest,
    refreshBom,
    updateBomTargetBudget,
    refreshMorningBrief,
    ackAlert,
    ackAllAlerts,
    createWatchlist,
    toggleWatchlist,
    runCli,
  };
}
