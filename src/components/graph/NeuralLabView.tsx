import * as React from "react";
import { motion } from "motion/react";
import { BookOpen, FolderPlus, GitBranchPlus, HeartPulse, RefreshCw, Search, Upload, X } from "lucide-react";

import { fridayCharacterController } from "@/character/controller";
import {
  buildConstellationLayout,
  type CausalNodeRaw,
  type GraphEdge3D,
  type GraphNode3D,
} from "@/components/graph/graph-layout";
import type {
  GraphLayoutWorkerBatch,
  GraphLayoutWorkerCollection,
  GraphLayoutRawRef,
  GraphLayoutWorkerReply,
} from "@/components/graph/graph-layout-worker-types";
import { MemoryHealthDrawer } from "@/components/graph/MemoryHealthDrawer";
import { MemoryInspector } from "@/components/graph/MemoryInspector";
import { NeuralConstellation } from "@/components/graph/NeuralConstellation";
import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import { ApiAuthError, nexusApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { BrainFolderItem, KnowledgeFilter, MemoryGraphData } from "@/types/nexus";

export interface NeuralLabViewProps {
  graphData: MemoryGraphData | null;
  graphLoading?: boolean;
  knowledgeFilter?: KnowledgeFilter;
  onRefreshGraph?: () => void | Promise<void>;
  onAuthRequired?: () => void;
  onAskFriday?: import("@/types/nexus").AskFriday;
}

const EMPTY_GRAPH_DATA: MemoryGraphData = {
  rules: [],
  edges: [],
  skills: [],
  dreams: [],
  matched_rule_ids: [],
};

const FILTER_OPTIONS: readonly { id: KnowledgeFilter; label: string }[] = [
  { id: "all", label: "All" },
  { id: "rules", label: "Rules" },
  { id: "edges", label: "Causal" },
  { id: "skills", label: "Skills" },
  { id: "dreams", label: "Dreams" },
  { id: "notes", label: "Notes" },
];

function markLayoutTiming(name: string): void {
  if (
    (import.meta.env.DEV || (typeof window !== "undefined" && window.__aoiGraphPerf)) &&
    typeof performance !== "undefined"
  ) {
    performance.mark(`aoi-graph:layout:${name}`);
  }
}

function appendGraphPage(current: MemoryGraphData, next: MemoryGraphData): MemoryGraphData {
  return {
    ...next,
    rules: [...current.rules, ...next.rules],
    edges: [...current.edges, ...next.edges],
    intel_nodes: [...(current.intel_nodes ?? []), ...(next.intel_nodes ?? [])],
    notes: [...(current.notes ?? []), ...(next.notes ?? [])],
    matched_rule_ids: [...new Set([...current.matched_rule_ids, ...next.matched_rule_ids])],
  };
}

function resolveGraphNodeRaw(node: GraphNode3D, data: MemoryGraphData): unknown {
  const rawRef = node.rawRef as GraphLayoutRawRef | undefined;
  if (!rawRef) return node.raw;
  switch (rawRef.kind) {
    case "rule":
      return data.rules[rawRef.index] ?? null;
    case "intel": {
      const intel = data.intel_nodes?.[rawRef.index];
      return intel
        ? {
            id: -intel.id,
            timestamp: intel.last_updated,
            category: intel.category,
            lesson: intel.summary,
            canonical: intel,
          }
        : null;
    }
    case "note":
      return data.notes?.[rawRef.index] ?? null;
    case "skill":
      return data.skills[rawRef.index] ?? null;
    case "dream":
      return data.dreams[rawRef.index] ?? null;
    case "causal":
      return { label: rawRef.label, incoming: [], outgoing: [] } satisfies CausalNodeRaw;
    case "empty":
      return null;
  }
}

function countGraphItems(graph: MemoryGraphData): number {
  return (
    graph.rules.length +
    graph.edges.length +
    (graph.intel_nodes?.length ?? 0) +
    (graph.notes?.length ?? 0)
  );
}

function graphHasMorePages(graph: MemoryGraphData): boolean {
  return Boolean(
    graph.rules_page?.has_more ||
      graph.edges_page?.has_more ||
      graph.intel_nodes_page?.has_more ||
      graph.notes_page?.has_more,
  );
}

function sliceGraphToLimit(graph: MemoryGraphData, targetCount: number): MemoryGraphData {
  const totalLoaded = countGraphItems(graph);
  if (targetCount >= totalLoaded) return graph;
  const safeTarget = Math.max(1, Math.floor(targetCount));
  const lengths = [
    graph.rules.length,
    graph.edges.length,
    graph.intel_nodes?.length ?? 0,
    graph.notes?.length ?? 0,
  ];
  const ratio = safeTarget / Math.max(1, totalLoaded);
  const quotas = lengths.map((len) => Math.min(len, Math.floor(len * ratio)));
  let assigned = quotas.reduce((sum, q) => sum + q, 0);
  while (assigned < safeTarget) {
    let progressed = false;
    for (let i = 0; i < quotas.length && assigned < safeTarget; i += 1) {
      if (quotas[i] < lengths[i]) {
        quotas[i] += 1;
        assigned += 1;
        progressed = true;
      }
    }
    if (!progressed) break;
  }
  return {
    ...graph,
    rules: graph.rules.slice(0, quotas[0]),
    edges: graph.edges.slice(0, quotas[1]),
    intel_nodes: graph.intel_nodes ? graph.intel_nodes.slice(0, quotas[2]) : graph.intel_nodes,
    notes: graph.notes ? graph.notes.slice(0, quotas[3]) : graph.notes,
  };
}

export function NeuralLabView({
  graphData,
  graphLoading = false,
  knowledgeFilter = "all",
  onRefreshGraph,
  onAuthRequired,
  onAskFriday,
}: NeuralLabViewProps) {
  const reducedMotion = usePrefersReducedMotion();
  const baseGraph = graphData ?? EMPTY_GRAPH_DATA;

  const [activeFilter, setActiveFilter] =
    React.useState<KnowledgeFilter>(knowledgeFilter);
  const [searchQuery, setSearchQuery] = React.useState("");
  const [remoteGraph, setRemoteGraph] = React.useState<MemoryGraphData | null>(
    null,
  );
  const [selectedNodeId, setSelectedNodeId] = React.useState<string | null>(
    null,
  );
  const [selectedSyntheticNode, setSelectedSyntheticNode] =
    React.useState<GraphNode3D | null>(null);
  const [selectedNodeOverride, setSelectedNodeOverride] =
    React.useState<GraphNode3D | null>(null);
  const [inspectorOpen, setInspectorOpen] = React.useState(false);
  const [notesPanelOpen, setNotesPanelOpen] = React.useState(false);
  const [healthPanelOpen, setHealthPanelOpen] = React.useState(false);
  const [folders, setFolders] = React.useState<BrainFolderItem[]>([]);
  const [folderInput, setFolderInput] = React.useState("");
  const [folderLabelInput, setFolderLabelInput] = React.useState("");
  const [noteBusy, setNoteBusy] = React.useState(false);
  const [noteStatusMsg, setNoteStatusMsg] = React.useState<string | null>(null);
  const [graphPageLoading, setGraphPageLoading] = React.useState(false);
  const [graphPageError, setGraphPageError] = React.useState<string | null>(null);
  const [graphDisplayLimit, setGraphDisplayLimit] = React.useState<number | null>(null);
  const [sliderDraftCount, setSliderDraftCount] = React.useState<number | null>(null);
  const noteUploadRef = React.useRef<HTMLInputElement>(null);
  const graphPageAbortRef = React.useRef<AbortController | null>(null);
  const sliderFetchTimerRef = React.useRef<number | null>(null);

  const searchTokenRef = React.useRef(0);
  const onAuthRequiredRef = React.useRef(onAuthRequired);

  React.useEffect(() => {
    onAuthRequiredRef.current = onAuthRequired;
  }, [onAuthRequired]);

  React.useEffect(() => {
    setActiveFilter(knowledgeFilter);
  }, [knowledgeFilter]);

  // Report meaningful Neural Graph changes (new nodes, relationships, cluster expansions) to Friday mascot
  const prevGraphCountsRef = React.useRef<{ nodes: number; edges: number } | null>(null);
  React.useEffect(() => {
    if (!graphData) return;
    const nodeCount =
      graphData.rules.length +
      graphData.skills.length +
      graphData.dreams.length +
      (graphData.notes?.length ?? 0) +
      (graphData.intel_nodes?.length ?? 0);
    const edgeCount = graphData.edges.length;
    const prev = prevGraphCountsRef.current;
    prevGraphCountsRef.current = { nodes: nodeCount, edges: edgeCount };
    if (!prev) {
      if (nodeCount > 0) {
        fridayCharacterController.dispatchEvent({
          type: "graph.event",
          graph: { action: "graph_loaded", count: nodeCount, significance: "notable" },
        });
      }
      return;
    }
    const addedNodes = nodeCount - prev.nodes;
    const addedEdges = edgeCount - prev.edges;
    if (addedNodes >= 3) {
      fridayCharacterController.dispatchEvent({
        type: "graph.event",
        graph: {
          action: "cluster_discovered",
          count: addedNodes,
          label: `+${addedNodes} nodes`,
          significance: "major",
        },
      });
    } else if (addedNodes > 0) {
      fridayCharacterController.dispatchEvent({
        type: "graph.event",
        graph: { action: "node_created", count: addedNodes, significance: "notable" },
      });
    } else if (addedEdges > 0) {
      fridayCharacterController.dispatchEvent({
        type: "graph.event",
        graph: { action: "relationship_created", count: addedEdges, significance: "notable" },
      });
    }
  }, [graphData]);

  React.useEffect(() => {
    if (!selectedNodeId) return;
    fridayCharacterController.dispatchEvent({
      type: "graph.event",
      graph: { action: "node_selected", label: selectedNodeId.slice(0, 24), significance: "notable" },
    });
  }, [selectedNodeId]);

  // Debounced live FTS5 query against /api/memory/graph?q=... while preserving instant local highlights.
  React.useEffect(() => {
    const trimmed = searchQuery.trim();
    const requestToken = ++searchTokenRef.current;
    graphPageAbortRef.current?.abort();
    if (sliderFetchTimerRef.current !== null) {
      window.clearTimeout(sliderFetchTimerRef.current);
      sliderFetchTimerRef.current = null;
    }
    setGraphPageLoading(false);
    setGraphPageError(null);
    setGraphDisplayLimit(null);
    setSliderDraftCount(null);

    if (!trimmed) {
      setRemoteGraph(null);
      return;
    }

    const timer = window.setTimeout(() => {
      const controller = new AbortController();
      graphPageAbortRef.current = controller;
      void nexusApi
        .fetchMemoryGraph(trimmed, { limit: 100, signal: controller.signal })
        .then((result) => {
          if (searchTokenRef.current === requestToken) {
            setRemoteGraph(result);
          }
        })
        .catch((error: unknown) => {
          if (searchTokenRef.current !== requestToken) {
            return;
          }
          if (error instanceof ApiAuthError) {
            onAuthRequiredRef.current?.();
          }
        });
    }, 150);

    return () => {
      window.clearTimeout(timer);
      graphPageAbortRef.current?.abort();
    };
  }, [searchQuery]);

  React.useEffect(
    () => () => {
      graphPageAbortRef.current?.abort();
      if (sliderFetchTimerRef.current !== null) {
        window.clearTimeout(sliderFetchTimerRef.current);
      }
    },
    [],
  );

  const effectiveGraph = remoteGraph ?? baseGraph;
  const loadedGraphCount = countGraphItems(effectiveGraph);
  const displayedGraph = React.useMemo(
    () =>
      graphDisplayLimit === null || graphDisplayLimit >= loadedGraphCount
        ? effectiveGraph
        : sliceGraphToLimit(effectiveGraph, graphDisplayLimit),
    [effectiveGraph, graphDisplayLimit, loadedGraphCount],
  );
  const [layout, setLayout] = React.useState<{
    nodes: GraphNode3D[];
    edges: GraphEdge3D[];
  }>({ nodes: [], edges: [] });
  const [layoutLoading, setLayoutLoading] = React.useState(false);
  const layoutRequestRef = React.useRef(0);
  const deferredSearchQuery = React.useDeferredValue(searchQuery);

  React.useEffect(() => {
    const requestId = ++layoutRequestRef.current;
    const options = {
      filter: activeFilter,
      matchedRuleIds: remoteGraph ? remoteGraph.matched_rule_ids : undefined,
      searchQuery: deferredSearchQuery,
    };
    const buildOnMainThread = () => {
      if (layoutRequestRef.current !== requestId) return;
      markLayoutTiming("sync-start");
      setLayout(buildConstellationLayout(displayedGraph, options));
      markLayoutTiming("sync-ready");
      setLayoutLoading(false);
    };
    const itemCount =
      displayedGraph.rules.length +
      displayedGraph.edges.length +
      displayedGraph.skills.length +
      displayedGraph.dreams.length +
      (displayedGraph.intel_nodes?.length ?? 0) +
      (displayedGraph.notes?.length ?? 0);

    if (itemCount < 800 || typeof Worker === "undefined") {
      buildOnMainThread();
      return;
    }

    setLayoutLoading(true);
    const worker = new Worker(
      new URL("./graph-layout.worker.ts", import.meta.url),
      { type: "module" },
    );
    markLayoutTiming("worker-start");
    const workerNodes: GraphNode3D[] = [];
    const workerEdges: GraphEdge3D[] = [];
    const collections: Array<{ collection: GraphLayoutWorkerCollection; items: unknown[] }> = [
      { collection: "rules", items: displayedGraph.rules },
      { collection: "edges", items: displayedGraph.edges },
      { collection: "intel_nodes", items: displayedGraph.intel_nodes ?? [] },
      { collection: "notes", items: displayedGraph.notes ?? [] },
    ];
    let collectionIndex = 0;
    let offset = 0;
    let inputTimer: number | null = null;
    let cancelled = false;
    worker.onmessage = (event: MessageEvent<GraphLayoutWorkerReply>) => {
      if (cancelled || layoutRequestRef.current !== requestId) return;
      const reply = event.data;
      if (reply.error) {
        cancelled = true;
        if (inputTimer !== null) window.clearTimeout(inputTimer);
        worker.terminate();
        buildOnMainThread();
        return;
      }
      if (reply.nodes) workerNodes.push(...(reply.nodes as unknown as GraphNode3D[]));
      if (reply.edges) workerEdges.push(...reply.edges);
      if (reply.done) {
        markLayoutTiming("worker-result");
        setLayout({ nodes: workerNodes, edges: workerEdges });
        markLayoutTiming("worker-ready");
        setLayoutLoading(false);
        worker.terminate();
      }
    };
    worker.onerror = () => {
      cancelled = true;
      if (inputTimer !== null) window.clearTimeout(inputTimer);
      worker.terminate();
      buildOnMainThread();
    };
    worker.postMessage({
      type: "start",
      requestId,
      options,
      metadata: {
        skills: effectiveGraph.skills,
        dreams: effectiveGraph.dreams,
        matched_rule_ids: effectiveGraph.matched_rule_ids,
      },
    });
    const sendNextChunk = () => {
      if (cancelled || layoutRequestRef.current !== requestId) return;
      while (
        collectionIndex < collections.length &&
        offset >= collections[collectionIndex].items.length
      ) {
        collectionIndex += 1;
        offset = 0;
      }
      if (collectionIndex >= collections.length) {
        worker.postMessage({ type: "finish", requestId });
        return;
      }
      const collection = collections[collectionIndex];
      const end = Math.min(offset + 1000, collection.items.length);
      worker.postMessage({
        type: "batch",
        requestId,
        collection: collection.collection,
        items: collection.items.slice(offset, end) as GraphLayoutWorkerBatch[GraphLayoutWorkerCollection],
      });
      offset = end;
      inputTimer = window.setTimeout(sendNextChunk, 0);
    };
    inputTimer = window.setTimeout(sendNextChunk, 0);
    return () => {
      cancelled = true;
      if (inputTimer !== null) window.clearTimeout(inputTimer);
      worker.terminate();
    };
  }, [activeFilter, deferredSearchQuery, displayedGraph, remoteGraph]);

  const selectedNode = React.useMemo(() => {
    if (!selectedNodeId) return null;
    if (selectedNodeOverride?.id === selectedNodeId) return selectedNodeOverride;
    const fromLayout = layout.nodes.find((n) => n.id === selectedNodeId);
    if (fromLayout) return fromLayout;
    if (selectedSyntheticNode && selectedSyntheticNode.id === selectedNodeId) {
      return selectedSyntheticNode;
    }
    return null;
  }, [layout.nodes, selectedNodeId, selectedNodeOverride, selectedSyntheticNode]);

  const handleSelectNode = React.useCallback((node: GraphNode3D) => {
    const resolvedRaw = resolveGraphNodeRaw(node, effectiveGraph);
    let selected: GraphNode3D = { ...node, raw: resolvedRaw };
    if (node.kind === "causal") {
      const raw = resolvedRaw as CausalNodeRaw | undefined;
      const label = raw?.label ?? node.label;
      const incoming = [];
      const outgoing = [];
      for (const edge of effectiveGraph.edges) {
        if (edge.effect === label) incoming.push(edge);
        if (edge.cause === label) outgoing.push(edge);
      }
      selected = { ...node, raw: { label, incoming, outgoing } satisfies CausalNodeRaw };
    }
    setSelectedNodeId(node.id);
    setSelectedSyntheticNode(node.kind === "hub" ? node : null);
    setSelectedNodeOverride(selected);
    setInspectorOpen(true);
  }, [effectiveGraph]);

  const handleRefresh = React.useCallback(async () => {
    if (searchQuery.trim()) {
      try {
        const refreshed = await nexusApi.fetchMemoryGraph(searchQuery.trim(), { limit: 100 });
        setRemoteGraph(refreshed);
      } catch (error) {
        if (error instanceof ApiAuthError) {
          onAuthRequired?.();
        }
      }
    }
    await onRefreshGraph?.();
  }, [searchQuery, onRefreshGraph, onAuthRequired]);

  const graphHasMore = graphHasMorePages(effectiveGraph);
  const totalGraphCount =
    (effectiveGraph.rules_page?.total ?? effectiveGraph.rules.length) +
    (effectiveGraph.edges_page?.total ?? effectiveGraph.edges.length) +
    (effectiveGraph.intel_nodes_page?.total ?? effectiveGraph.intel_nodes?.length ?? 0) +
    (effectiveGraph.notes_page?.total ?? effectiveGraph.notes?.length ?? 0);
  const minGraphSliderCount =
    totalGraphCount <= 1 ? 1 : totalGraphCount <= 40 ? 1 : Math.min(25, totalGraphCount - 1);
  const visibleGraphCount =
    graphDisplayLimit !== null ? Math.min(graphDisplayLimit, loadedGraphCount) : loadedGraphCount;
  const sliderDisplayValue = Math.max(
    minGraphSliderCount,
    Math.min(totalGraphCount, sliderDraftCount ?? visibleGraphCount),
  );
  const sliderStep =
    totalGraphCount > 2000 ? 100 : totalGraphCount > 400 ? 25 : totalGraphCount > 80 ? 10 : 1;
  const showLoadSlider =
    totalGraphCount > minGraphSliderCount &&
    (graphHasMore || graphDisplayLimit !== null || loadedGraphCount > minGraphSliderCount);

  const handleLoadToTargetCount = React.useCallback(
    async (rawTarget: number) => {
      const targetCount = Math.max(
        minGraphSliderCount,
        Math.min(totalGraphCount, Math.round(rawTarget)),
      );
      if (sliderFetchTimerRef.current !== null) {
        window.clearTimeout(sliderFetchTimerRef.current);
        sliderFetchTimerRef.current = null;
      }
      if (targetCount <= loadedGraphCount) {
        graphPageAbortRef.current?.abort();
        setGraphPageLoading(false);
        setGraphDisplayLimit(targetCount >= loadedGraphCount ? null : targetCount);
        setSliderDraftCount(null);
        return;
      }
      if (!graphHasMore) {
        setGraphDisplayLimit(null);
        setSliderDraftCount(null);
        return;
      }

      graphPageAbortRef.current?.abort();
      const controller = new AbortController();
      graphPageAbortRef.current = controller;
      setGraphPageLoading(true);
      setGraphPageError(null);
      setGraphDisplayLimit(null);

      let current = effectiveGraph;
      let pagesFetched = 0;
      const maxPagesPerDrag = 25;
      try {
        while (
          !controller.signal.aborted &&
          countGraphItems(current) < targetCount &&
          graphHasMorePages(current) &&
          pagesFetched < maxPagesPerDrag
        ) {
          const prevCount = countGraphItems(current);
          const next = await nexusApi.fetchMemoryGraph(
            searchQuery.trim() || undefined,
            {
              limit: 100,
              rules_after_id:
                current.rules_page?.next_cursor ?? current.rules.at(-1)?.id ?? null,
              edges_after_id:
                current.edges_page?.next_cursor ?? current.edges.at(-1)?.id ?? null,
              intel_after_id:
                current.intel_nodes_page?.next_cursor ?? current.intel_nodes?.at(-1)?.id ?? null,
              notes_after_id:
                current.notes_page?.next_cursor ?? current.notes?.at(-1)?.id ?? 0,
              signal: controller.signal,
            },
          );
          if (controller.signal.aborted) return;
          current = appendGraphPage(current, next);
          pagesFetched += 1;
          setRemoteGraph(current);
          if (countGraphItems(current) <= prevCount) break;
        }
        if (!controller.signal.aborted) {
          const finalLoaded = countGraphItems(current);
          setGraphDisplayLimit(targetCount < finalLoaded ? targetCount : null);
          setSliderDraftCount(null);
        }
      } catch (error) {
        if (controller.signal.aborted) return;
        if (error instanceof ApiAuthError) onAuthRequired?.();
        setGraphPageError(
          error instanceof Error ? error.message : "Could not load more graph items.",
        );
        setSliderDraftCount(null);
      } finally {
        if (!controller.signal.aborted) setGraphPageLoading(false);
      }
    },
    [
      effectiveGraph,
      graphHasMore,
      loadedGraphCount,
      minGraphSliderCount,
      onAuthRequired,
      searchQuery,
      totalGraphCount,
    ],
  );

  const handleLoadMoreGraph = React.useCallback(async () => {
    if (graphPageLoading || !graphHasMore) return;
    await handleLoadToTargetCount(Math.min(totalGraphCount, loadedGraphCount + 100));
  }, [graphHasMore, graphPageLoading, handleLoadToTargetCount, loadedGraphCount, totalGraphCount]);

  const handleLoadSliderChange = React.useCallback(
    (nextValue: number) => {
      const clamped = Math.max(minGraphSliderCount, Math.min(totalGraphCount, nextValue));
      setSliderDraftCount(clamped);
      if (sliderFetchTimerRef.current !== null) {
        window.clearTimeout(sliderFetchTimerRef.current);
        sliderFetchTimerRef.current = null;
      }
      if (clamped <= loadedGraphCount) {
        setGraphDisplayLimit(clamped >= loadedGraphCount ? null : clamped);
        return;
      }
      sliderFetchTimerRef.current = window.setTimeout(() => {
        sliderFetchTimerRef.current = null;
        void handleLoadToTargetCount(clamped);
      }, 160);
    },
    [handleLoadToTargetCount, loadedGraphCount, minGraphSliderCount, totalGraphCount],
  );

  const loadBrainFolders = React.useCallback(async () => {
    try {
      const res = await nexusApi.fetchBrainNotes();
      setFolders(res.folders ?? []);
    } catch {
      // ignore if offline
    }
  }, []);

  React.useEffect(() => {
    if (notesPanelOpen) {
      void loadBrainFolders();
    }
  }, [notesPanelOpen, loadBrainFolders]);

  const handleUploadNotes = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    setNoteBusy(true);
    setNoteStatusMsg(null);
    try {
      let okCount = 0;
      for (const f of Array.from(files).slice(0, 8)) {
        const dataUrl = await new Promise<string>((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(typeof reader.result === "string" ? reader.result : "");
          reader.onerror = () => reject(new Error("Read error"));
          reader.readAsDataURL(f);
        });
        await nexusApi.uploadBrainNote({
          filename: f.name,
          data_base64: dataUrl,
          folder_label: "Kuliah & Notes",
        });
        okCount += 1;
      }
      setNoteStatusMsg(`Indexed ${okCount} file(s) into FTS5 + Neural Graph.`);
      await handleRefresh();
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired?.();
      else setNoteStatusMsg(err instanceof Error ? err.message : "Upload failed");
    } finally {
      setNoteBusy(false);
    }
  };

  const handleAddFolderSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!folderInput.trim()) return;
    setNoteBusy(true);
    setNoteStatusMsg(null);
    try {
      const res = await nexusApi.addBrainFolder(
        folderInput.trim(),
        folderLabelInput.trim() || undefined,
      );
      setFolders(res.folders ?? []);
      setFolderInput("");
      setFolderLabelInput("");
      setNoteStatusMsg(`Synced folder (${res.notes?.length ?? 0} total notes).`);
      await handleRefresh();
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired?.();
      else setNoteStatusMsg(err instanceof Error ? err.message : "Folder link failed");
    } finally {
      setNoteBusy(false);
    }
  };

  const handleSyncFolders = async () => {
    setNoteBusy(true);
    setNoteStatusMsg(null);
    try {
      const res = await nexusApi.syncBrainNotes();
      setFolders(res.folders ?? []);
      setNoteStatusMsg(`Scanned ${res.scanned} files · indexed ${res.indexed} notes.`);
      await handleRefresh();
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired?.();
      else setNoteStatusMsg(err instanceof Error ? err.message : "Sync failed");
    } finally {
      setNoteBusy(false);
    }
  };

  const matchedCount = React.useMemo(() => {
    if (!searchQuery.trim()) {
      return null;
    }
    return layout.nodes.filter((n) => n.highlighted).length;
  }, [layout.nodes, searchQuery]);

  return (
    <div
      data-layout-ready={String(!layoutLoading)}
      className="flex h-full min-h-0 w-full flex-1 flex-col bg-[var(--bg-base)] text-[var(--text-primary)]"
    >
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-subtle)] bg-[var(--surface-1)] px-4 py-3">
        <div className="flex min-w-0 items-center gap-3">
          <div className="min-w-0">
            <span className="eyebrow-label block text-[var(--editorial-warm)]/85">
              SPATIAL KNOWLEDGE INSTRUMENT
            </span>
            <h1 className="truncate font-display text-sm font-semibold text-[var(--text-primary)]">
              Neural Memory Constellation
            </h1>
          </div>
          <span className="shrink-0 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-inset)] px-2 py-0.5 font-mono-tabular text-[11px] text-[var(--text-secondary)]">
            {effectiveGraph.rules_page
              ? `${effectiveGraph.rules.length}/${effectiveGraph.rules_page.total} rules`
              : `${effectiveGraph.rules.length} rules`} · {effectiveGraph.edges_page
              ? `${effectiveGraph.edges.length}/${effectiveGraph.edges_page.total} edges`
              : `${effectiveGraph.edges.length} edges`}
            {effectiveGraph.intel_nodes_page
              ? ` · ${effectiveGraph.intel_nodes?.length ?? 0}/${effectiveGraph.intel_nodes_page.total} intel`
              : (effectiveGraph.intel_nodes?.length ?? 0) > 0
                ? ` · ${effectiveGraph.intel_nodes?.length} intel`
                : ""}
            {effectiveGraph.notes_page
              ? ` · ${effectiveGraph.notes?.length ?? 0}/${effectiveGraph.notes_page.total} notes`
              : (effectiveGraph.notes?.length ?? 0) > 0
                ? ` · ${effectiveGraph.notes?.length} notes`
                : ""}
          </span>
        </div>

        <div className="flex min-w-0 w-full flex-wrap items-center gap-2 sm:w-auto">
          <div className="relative flex min-w-0 w-full items-center sm:w-56 md:w-64">
            <Search
              className="pointer-events-none absolute left-2.5 size-4 text-[var(--text-secondary)]"
              strokeWidth={1.5}
            />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search FTS5 rules, nodes, skills..."
              aria-label="Search memory graph"
              className="h-9 min-w-0 w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] pl-9 pr-8 text-[13px] text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-signal)] focus:outline-none"
            />
            {searchQuery.length > 0 && (
              <button
                type="button"
                aria-label="Clear search"
                onClick={() => setSearchQuery("")}
                className="absolute right-1.5 inline-flex size-6 items-center justify-center rounded text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              >
                <X className="size-3.5" strokeWidth={1.5} />
              </button>
            )}
          </div>

          {matchedCount !== null && (
            <span className="font-mono-tabular text-xs text-[var(--accent-soft)]">
              {matchedCount} {matchedCount === 1 ? "match" : "matches"}
            </span>
          )}

          <div
            role="group"
            aria-label="Knowledge layer filter"
            className="flex flex-wrap items-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-0.5"
          >
            {FILTER_OPTIONS.map((opt) => {
              const selected = activeFilter === opt.id;
              return (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => setActiveFilter(opt.id)}
                  className={cn(
                    "relative rounded-md px-2.5 py-1 text-xs font-medium transition-colors duration-150",
                    selected
                      ? "text-[var(--text-primary)]"
                      : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                  )}
                >
                  {selected && (
                    <motion.span
                      layoutId="graph-filter-pill"
                      transition={
                        reducedMotion
                          ? { duration: 0 }
                          : { type: "spring", visualDuration: 0.22, bounce: 0 }
                      }
                      className="absolute inset-0 rounded-md bg-[var(--surface-2)]"
                    />
                  )}
                  <span className="relative z-10">{opt.label}</span>
                </button>
              );
            })}
          </div>

          <button
            type="button"
            onClick={() => setHealthPanelOpen((p) => !p)}
            aria-pressed={healthPanelOpen}
            className={cn(
              "inline-flex h-9 items-center gap-1.5 rounded-lg border px-3 text-[13px] transition-colors duration-150",
              healthPanelOpen
                ? "border-[var(--accent-signal)] bg-[var(--accent-muted)] text-[var(--text-primary)]"
                : "border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-secondary)] hover:border-[var(--border-default)] hover:text-[var(--text-primary)]",
            )}
          >
            <HeartPulse className="size-4 text-[#60a5fa]" strokeWidth={1.5} />
            <span>Memory Health</span>
          </button>

          <button
            type="button"
            onClick={() => setNotesPanelOpen((p) => !p)}
            aria-pressed={notesPanelOpen}
            className={cn(
              "inline-flex h-9 items-center gap-1.5 rounded-lg border px-3 text-[13px] transition-colors duration-150",
              notesPanelOpen
                ? "border-[var(--accent-signal)] bg-[var(--accent-muted)] text-[var(--text-primary)]"
                : "border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-secondary)] hover:border-[var(--border-default)] hover:text-[var(--text-primary)]",
            )}
          >
            <BookOpen className="size-4 text-[#a78bfa]" strokeWidth={1.5} />
            <span>Notes / PDF</span>
          </button>

          <button
            type="button"
            onClick={() => {
              setSelectedNodeId(null);
              setInspectorOpen(true);
            }}
            className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] px-3 text-[13px] text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
          >
            <GitBranchPlus className="size-4" strokeWidth={1.5} />
            <span>New Edge</span>
          </button>

          <button
            type="button"
            onClick={() => void handleRefresh()}
            aria-label="Refresh memory graph"
            className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] px-3 text-[13px] text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
          >
            <RefreshCw className="size-4" strokeWidth={1.5} />
            <span>Refresh</span>
          </button>

          {showLoadSlider && (
            <div className="inline-flex h-9 items-center gap-2 rounded-lg border border-[var(--accent-signal)]/35 bg-[var(--accent-muted)] px-2.5 text-[12px] text-[var(--text-primary)]">
              <span className="font-mono text-[11px] text-[var(--text-secondary)]">
                {graphPageLoading ? "Loading…" : `${sliderDisplayValue}/${totalGraphCount}`}
              </span>
              <input
                type="range"
                aria-label="Graph items to load"
                min={minGraphSliderCount}
                max={totalGraphCount}
                step={sliderStep}
                value={sliderDisplayValue}
                onChange={(e) => handleLoadSliderChange(Number(e.target.value))}
                onPointerUp={() => {
                  if (sliderDraftCount !== null && sliderDraftCount > loadedGraphCount) {
                    void handleLoadToTargetCount(sliderDraftCount);
                  }
                }}
                onKeyUp={() => {
                  if (sliderDraftCount !== null && sliderDraftCount > loadedGraphCount) {
                    void handleLoadToTargetCount(sliderDraftCount);
                  }
                }}
                className="h-1.5 w-24 cursor-pointer accent-[var(--accent-signal)] sm:w-28"
              />
              {graphHasMore && (
                <button
                  type="button"
                  onClick={() => void handleLoadMoreGraph()}
                  disabled={graphPageLoading}
                  aria-label={`Load more (${loadedGraphCount}/${totalGraphCount})`}
                  title={`Load next page (${loadedGraphCount}/${totalGraphCount})`}
                  className="rounded border border-[var(--border-subtle)] bg-[var(--bg-base)]/80 px-1.5 py-0.5 font-mono text-[11px] text-[var(--text-primary)] transition-colors hover:border-[var(--accent-signal)] disabled:cursor-wait disabled:opacity-60"
                >
                  +
                </button>
              )}
            </div>
          )}
        </div>
      </header>

      {graphPageError && (
        <div
          role="status"
          className="border-b border-[var(--border-subtle)] bg-[var(--surface-1)] px-4 py-1.5 font-mono text-[11px] text-[#fca5a5]"
        >
          {graphPageError} — use Load more to retry.
        </div>
      )}

      {healthPanelOpen && <MemoryHealthDrawer onMutated={handleRefresh} />}

      {notesPanelOpen && (
        <section
          aria-label="Second Brain & Kuliah Notes Indexer"
          className="border-b border-[var(--border-subtle)] bg-[var(--surface-1)]/95 px-4 py-3 text-xs"
        >
          <div className="mx-auto flex w-full max-w-[1760px] lg:px-8 flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2">
              <input
                ref={noteUploadRef}
                type="file"
                multiple
                accept=".md,.markdown,.txt,.pdf,.csv,.json"
                className="hidden"
                onChange={(e) => {
                  void handleUploadNotes(e.target.files);
                  e.target.value = "";
                }}
              />
              <button
                type="button"
                onClick={() => noteUploadRef.current?.click()}
                disabled={noteBusy}
                className="inline-flex h-8 items-center gap-1.5 rounded-md border border-[var(--accent-signal)]/50 bg-[var(--accent-muted)] px-3 font-medium text-[var(--text-primary)] hover:border-[var(--accent-signal)] disabled:opacity-50"
              >
                <Upload className="size-3.5" strokeWidth={1.5} />
                <span>Upload .md / .pdf / .txt</span>
              </button>

              <button
                type="button"
                onClick={() => void handleSyncFolders()}
                disabled={noteBusy}
                className="inline-flex h-8 items-center gap-1.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2.5 text-[var(--text-secondary)] hover:text-[var(--text-primary)] disabled:opacity-50"
              >
                <RefreshCw className={cn("size-3.5", noteBusy && "animate-spin")} />
                <span>Sync Folders ({folders.length})</span>
              </button>
            </div>

            <form
              onSubmit={(e) => void handleAddFolderSubmit(e)}
              className="flex min-w-0 flex-1 flex-wrap items-center gap-2 sm:max-w-xl"
            >
              <input
                type="text"
                value={folderInput}
                onChange={(e) => setFolderInput(e.target.value)}
                placeholder="Link local Obsidian / Kuliah path (e.g. /home/bleu/Documents/Kuliah)"
                className="h-8 min-w-[200px] flex-1 rounded-md border border-[var(--border-default)] bg-[var(--bg-base)] px-2.5 font-mono text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-signal)] focus:outline-none"
              />
              <input
                type="text"
                value={folderLabelInput}
                onChange={(e) => setFolderLabelInput(e.target.value)}
                placeholder="Label"
                className="h-8 w-28 rounded-md border border-[var(--border-default)] bg-[var(--bg-base)] px-2.5 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-signal)] focus:outline-none"
              />
              <button
                type="submit"
                disabled={noteBusy || !folderInput.trim()}
                className="inline-flex h-8 items-center gap-1 rounded-md border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 font-medium text-[var(--text-primary)] disabled:opacity-45"
              >
                <FolderPlus className="size-3.5" />
                <span>Link Folder</span>
              </button>
            </form>
          </div>
          {noteStatusMsg && (
            <p className="mt-2 font-mono text-[11px] text-[#a78bfa]">
              {noteStatusMsg}
            </p>
          )}
        </section>
      )}

      <div className="relative flex min-h-0 flex-1 overflow-hidden">
        <div className="min-w-0 flex-1">
          <NeuralConstellation
            nodes={layout.nodes}
            edges={layout.edges}
            selectedNodeId={selectedNodeId}
            onSelectNode={handleSelectNode}
            datasetTotalNodes={totalGraphCount > loadedGraphCount ? totalGraphCount : undefined}
            activeFilterLabel={activeFilter}
          />
          {(graphLoading || layoutLoading) && (
            <div
              role="status"
              className="pointer-events-none absolute left-3 top-3 z-10 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)]/92 px-2.5 py-1 font-mono text-xs text-[var(--text-secondary)]"
            >
              {graphLoading ? "Loading memory graph…" : "Preparing graph layout…"}
            </div>
          )}
        </div>

        <MemoryInspector
          open={inspectorOpen}
          node={selectedNode}
          allEdges={effectiveGraph.edges}
          onClose={() => {
            setInspectorOpen(false);
            setSelectedNodeId(null);
            setSelectedNodeOverride(null);
          }}
          onRefreshGraph={handleRefresh}
          onAuthRequired={() => onAuthRequired?.()}
          onAskFriday={onAskFriday}
        />
      </div>
    </div>
  );
}

export default NeuralLabView;
