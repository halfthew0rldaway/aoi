import * as React from "react";
import { GitBranchPlus, RefreshCw, Search, X } from "lucide-react";

import {
  buildConstellationLayout,
  type GraphNode3D,
} from "@/components/graph/graph-layout";
import { MemoryInspector } from "@/components/graph/MemoryInspector";
import { NeuralConstellation } from "@/components/graph/NeuralConstellation";
import { SimBar, type SimTelemetry } from "@/components/graph/SimBar";
import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import { ApiAuthError, nexusApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import type {
  CascadeChain,
  CascadeStep,
  KnowledgeFilter,
  MemoryGraphData,
} from "@/types/nexus";

export interface NeuralLabViewProps {
  graphData: MemoryGraphData | null;
  knowledgeFilter?: KnowledgeFilter;
  initialSimQuery?: string | null;
  onSimQueryConsumed?: () => void;
  onRefreshGraph?: () => void | Promise<void>;
  onAuthRequired?: () => void;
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
];

export function NeuralLabView({
  graphData,
  knowledgeFilter = "all",
  initialSimQuery,
  onSimQueryConsumed,
  onRefreshGraph,
  onAuthRequired,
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
  const [inspectorOpen, setInspectorOpen] = React.useState(false);

  const [cascadeSteps, setCascadeSteps] = React.useState<CascadeStep[]>([]);
  const [revealedSteps, setRevealedSteps] = React.useState(0);

  const searchTokenRef = React.useRef(0);
  const onAuthRequiredRef = React.useRef(onAuthRequired);

  React.useEffect(() => {
    onAuthRequiredRef.current = onAuthRequired;
  }, [onAuthRequired]);

  React.useEffect(() => {
    setActiveFilter(knowledgeFilter);
  }, [knowledgeFilter]);

  // Debounced live FTS5 query against /api/memory/graph?q=... while preserving instant local highlights.
  React.useEffect(() => {
    const trimmed = searchQuery.trim();
    const requestToken = ++searchTokenRef.current;

    if (!trimmed) {
      setRemoteGraph(null);
      return;
    }

    const timer = window.setTimeout(() => {
      void nexusApi
        .fetchMemoryGraph(trimmed)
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
    };
  }, [searchQuery]);

  // Progressive step animation across matched causal edges during friday-sim cascade.
  React.useEffect(() => {
    if (cascadeSteps.length === 0) {
      setRevealedSteps(0);
      return;
    }
    if (reducedMotion || cascadeSteps.length === 1) {
      setRevealedSteps(cascadeSteps.length);
      return;
    }

    setRevealedSteps(1);
    const interval = window.setInterval(() => {
      setRevealedSteps((prev) => {
        if (prev >= cascadeSteps.length) {
          window.clearInterval(interval);
          return prev;
        }
        return prev + 1;
      });
    }, 240);

    return () => {
      window.clearInterval(interval);
    };
  }, [cascadeSteps, reducedMotion]);

  const effectiveGraph = remoteGraph ?? baseGraph;

  const { activeLabels, activeEdgeKeys } = React.useMemo(() => {
    const labels = new Set<string>();
    const edgeKeys = new Set<string>();
    const count = Math.min(revealedSteps, cascadeSteps.length);
    for (let i = 0; i < count; i += 1) {
      const step = cascadeSteps[i];
      if (!step) continue;
      labels.add(step.from);
      labels.add(step.to);
      edgeKeys.add(`${step.from}->${step.to}`);
    }
    return { activeLabels: labels, activeEdgeKeys: edgeKeys };
  }, [cascadeSteps, revealedSteps]);

  const layout = React.useMemo(
    () =>
      buildConstellationLayout(effectiveGraph, {
        filter: activeFilter,
        matchedRuleIds: remoteGraph ? remoteGraph.matched_rule_ids : undefined,
        activeLabels: activeLabels.size > 0 ? activeLabels : undefined,
        activeEdgeKeys: activeEdgeKeys.size > 0 ? activeEdgeKeys : undefined,
        searchQuery,
      }),
    [
      effectiveGraph,
      activeFilter,
      remoteGraph,
      activeLabels,
      activeEdgeKeys,
      searchQuery,
    ],
  );

  const selectedNode = React.useMemo(() => {
    if (!selectedNodeId) return null;
    const fromLayout = layout.nodes.find((n) => n.id === selectedNodeId);
    if (fromLayout) return fromLayout;
    if (selectedSyntheticNode && selectedSyntheticNode.id === selectedNodeId) {
      return selectedSyntheticNode;
    }
    return null;
  }, [layout.nodes, selectedNodeId, selectedSyntheticNode]);

  const handleSelectNode = React.useCallback((node: GraphNode3D) => {
    setSelectedNodeId(node.id);
    setSelectedSyntheticNode(node.kind === "hub" ? node : null);
    setInspectorOpen(true);
  }, []);

  const handleCascadeUpdate = React.useCallback(
    (chains: CascadeChain[], _telemetry: SimTelemetry | null) => {
      const flatSteps = chains.flatMap((chain) => chain.chain);
      setCascadeSteps(flatSteps);
      if (flatSteps.length > 0) {
        setActiveFilter((prev) =>
          prev === "all" || prev === "edges" ? prev : "all",
        );
      }
    },
    [],
  );

  const handleClearCascade = React.useCallback(() => {
    setCascadeSteps([]);
    setRevealedSteps(0);
  }, []);

  const handleRefresh = React.useCallback(async () => {
    if (searchQuery.trim()) {
      try {
        const refreshed = await nexusApi.fetchMemoryGraph(searchQuery.trim());
        setRemoteGraph(refreshed);
      } catch (error) {
        if (error instanceof ApiAuthError) {
          onAuthRequired?.();
        }
      }
    }
    await onRefreshGraph?.();
  }, [searchQuery, onRefreshGraph, onAuthRequired]);

  const matchedCount = React.useMemo(() => {
    if (!searchQuery.trim()) {
      return null;
    }
    return layout.nodes.filter((n) => n.highlighted).length;
  }, [layout.nodes, searchQuery]);

  return (
    <div className="flex h-full min-h-0 w-full flex-1 flex-col bg-[var(--bg-base)] text-[var(--text-primary)]">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.08] bg-[#0e0e12] px-4 py-2.5">
        <div className="flex items-center gap-3">
          <h1 className="text-sm font-medium text-[#ededec]">
            Neural Memory Constellation
          </h1>
          <span className="font-mono-tabular text-[11px] text-[#8e8e93]">
            {baseGraph.rules.length} rules · {baseGraph.edges.length} edges
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="relative flex items-center">
            <Search className="pointer-events-none absolute left-2.5 size-3.5 text-[#8e8e93]" />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search FTS5 rules, nodes, skills..."
              aria-label="Search memory graph"
              className="h-7 w-56 rounded border border-white/[0.16] bg-[#09090b] pl-8 pr-7 text-xs text-[#ededec] placeholder:text-[#52525b] focus:border-[#2b7fff] focus:outline-none sm:w-64"
            />
            {searchQuery.length > 0 && (
              <button
                type="button"
                aria-label="Clear search"
                onClick={() => setSearchQuery("")}
                className="absolute right-1.5 inline-flex size-5 items-center justify-center text-[#8e8e93] hover:text-[#ededec]"
              >
                <X className="size-3" />
              </button>
            )}
          </div>

          {matchedCount !== null && (
            <span className="font-mono-tabular text-[11px] text-[#60a5fa]">
              {matchedCount} {matchedCount === 1 ? "match" : "matches"}
            </span>
          )}

          <div
            role="group"
            aria-label="Knowledge layer filter"
            className="flex items-center rounded border border-white/[0.08] bg-[#09090b] p-0.5"
          >
            {FILTER_OPTIONS.map((opt) => (
              <button
                key={opt.id}
                type="button"
                onClick={() => setActiveFilter(opt.id)}
                className={cn(
                  "rounded px-2 py-0.5 text-[11px] transition-colors duration-150",
                  activeFilter === opt.id
                    ? "bg-[#141419] text-[#ededec]"
                    : "text-[#8e8e93] hover:text-[#ededec]",
                )}
              >
                {opt.label}
              </button>
            ))}
          </div>

          <button
            type="button"
            onClick={() => {
              setSelectedNodeId(null);
              setInspectorOpen(true);
            }}
            className="inline-flex h-7 items-center gap-1.5 rounded border border-white/[0.08] bg-[#09090b] px-2.5 text-xs text-[#8e8e93] transition-colors duration-150 hover:border-white/[0.16] hover:text-[#ededec]"
          >
            <GitBranchPlus className="size-3.5" />
            <span>New Edge</span>
          </button>

          <button
            type="button"
            onClick={() => void handleRefresh()}
            aria-label="Refresh memory graph"
            className="inline-flex h-7 items-center gap-1.5 rounded border border-white/[0.08] bg-[#09090b] px-2.5 text-xs text-[#8e8e93] transition-colors duration-150 hover:border-white/[0.16] hover:text-[#ededec]"
          >
            <RefreshCw className="size-3.5" />
            <span>Refresh</span>
          </button>
        </div>
      </header>

      <div className="relative flex min-h-0 flex-1 overflow-hidden">
        <div className="min-w-0 flex-1">
          <NeuralConstellation
            nodes={layout.nodes}
            edges={layout.edges}
            selectedNodeId={selectedNodeId}
            onSelectNode={handleSelectNode}
          />
        </div>

        <MemoryInspector
          open={inspectorOpen}
          node={selectedNode}
          allEdges={effectiveGraph.edges}
          onClose={() => {
            setInspectorOpen(false);
            setSelectedNodeId(null);
          }}
          onRefreshGraph={handleRefresh}
          onAuthRequired={() => onAuthRequired?.()}
        />
      </div>

      <SimBar
        initialQuery={initialSimQuery}
        onInitialQueryConsumed={onSimQueryConsumed}
        onCascadeUpdate={handleCascadeUpdate}
        onClearCascade={handleClearCascade}
        onAuthRequired={() => onAuthRequired?.()}
      />
    </div>
  );
}

export default NeuralLabView;
