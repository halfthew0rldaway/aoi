import * as React from "react";
import { motion } from "motion/react";
import { BookOpen, FolderPlus, GitBranchPlus, RefreshCw, Search, Upload, X } from "lucide-react";

import {
  buildConstellationLayout,
  type GraphNode3D,
} from "@/components/graph/graph-layout";
import { MemoryInspector } from "@/components/graph/MemoryInspector";
import { NeuralConstellation } from "@/components/graph/NeuralConstellation";
import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import { ApiAuthError, nexusApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { BrainFolderItem, KnowledgeFilter, MemoryGraphData } from "@/types/nexus";

export interface NeuralLabViewProps {
  graphData: MemoryGraphData | null;
  knowledgeFilter?: KnowledgeFilter;
  onRefreshGraph?: () => void | Promise<void>;
  onAuthRequired?: () => void;
  onAskFriday?: (prompt: string) => void;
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

export function NeuralLabView({
  graphData,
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
  const [inspectorOpen, setInspectorOpen] = React.useState(false);
  const [notesPanelOpen, setNotesPanelOpen] = React.useState(false);
  const [folders, setFolders] = React.useState<BrainFolderItem[]>([]);
  const [folderInput, setFolderInput] = React.useState("");
  const [folderLabelInput, setFolderLabelInput] = React.useState("");
  const [noteBusy, setNoteBusy] = React.useState(false);
  const [noteStatusMsg, setNoteStatusMsg] = React.useState<string | null>(null);
  const noteUploadRef = React.useRef<HTMLInputElement>(null);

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

  const effectiveGraph = remoteGraph ?? baseGraph;

  const layout = React.useMemo(
    () =>
      buildConstellationLayout(effectiveGraph, {
        filter: activeFilter,
        matchedRuleIds: remoteGraph ? remoteGraph.matched_rule_ids : undefined,
        searchQuery,
      }),
    [effectiveGraph, activeFilter, remoteGraph, searchQuery],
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
    <div className="flex h-full min-h-0 w-full flex-1 flex-col bg-[var(--bg-base)] text-[var(--text-primary)]">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-subtle)] bg-[var(--surface-1)] px-4 py-3">
        <div className="flex min-w-0 items-center gap-3">
          <h1 className="truncate text-sm font-medium text-[var(--text-primary)]">
            Neural Memory Constellation
          </h1>
          <span className="shrink-0 font-mono-tabular text-xs text-[var(--text-secondary)]">
            {baseGraph.rules.length} rules · {baseGraph.edges.length} edges
            {(effectiveGraph.notes?.length ?? 0) > 0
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
        </div>
      </header>

      {notesPanelOpen && (
        <section
          aria-label="Second Brain & Kuliah Notes Indexer"
          className="border-b border-[var(--border-subtle)] bg-[var(--surface-1)]/95 px-4 py-3 text-xs"
        >
          <div className="mx-auto flex w-full max-w-[1440px] flex-wrap items-center justify-between gap-3">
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
          onAskFriday={onAskFriday}
        />
      </div>
    </div>
  );
}

export default NeuralLabView;
