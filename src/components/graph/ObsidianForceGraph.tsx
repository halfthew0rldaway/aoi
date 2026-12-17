import * as React from "react";
import {
  Compass,
  Crosshair,
  Maximize2,
  Pause,
  Play,
  RotateCcw,
  SlidersHorizontal,
  X,
  ZoomIn,
  ZoomOut,
} from "lucide-react";

import type { GraphEdge3D, GraphNode3D } from "@/components/graph/graph-layout";
import { graphSimulationStore } from "@/components/graph/graphSimulationStore";
import {
  buildObsidianGraph,
  computeGraphStats,
  DEFAULT_FORCE_PARAMS,
  OBSIDIAN_GROUP_COLOR,
  OBSIDIAN_GROUP_META,
  stepForceSimulation,
  type ForceParams,
  type GraphStats,
  type ObsidianNodeKind,
  type ObsidianSimEdge,
  type ObsidianSimNode,
} from "@/components/graph/obsidian-graph";
import type { ObsidianGraphBuildReply } from "@/components/graph/obsidian-graph-worker-types";
import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import { cn } from "@/lib/utils";

export interface ObsidianForceGraphProps {
  nodes: GraphNode3D[];
  edges: GraphEdge3D[];
  selectedNodeId: string | null;
  onSelectNode: (node: GraphNode3D) => void;
  onSwitchTo3D?: () => void;
  canSwitchTo3D?: boolean;
  datasetTotalNodes?: number;
  activeFilterLabel?: string;
  className?: string;
}

interface CameraState {
  x: number;
  y: number;
  zoom: number;
}

function truncateLabel(text: string, max = 28): string {
  return text.length <= max ? text : `${text.slice(0, max - 1)}…`;
}

const SEEN_NODES_STORAGE_KEY = "aoi.graph.seenNodeIds.v1";
const POSITIONS_STORAGE_KEY = "aoi.graph.positions.v1";
const CAMERA_STORAGE_KEY = "aoi.graph.camera.v1";
const GRAPH_WORKER_THRESHOLD = 500;
const STATIC_GRAPH_THRESHOLD = 1200;
const SPATIAL_CELL_SIZE = 128;

interface HoveredTooltipState {
  id: string;
  label: string;
  kind: string;
  sublabel: string;
  degree: number;
  x: number;
  y: number;
}

function readPersistedPositions(): Map<string, Point> {
  const out = new Map<string, Point>();
  if (typeof window === "undefined") return out;
  try {
    const raw = window.localStorage.getItem(POSITIONS_STORAGE_KEY);
    if (!raw) return out;
    const parsed = JSON.parse(raw) as Record<string, [number, number]>;
    if (parsed && typeof parsed === "object") {
      for (const [id, pt] of Object.entries(parsed)) {
        if (Array.isArray(pt) && pt.length === 2 && Number.isFinite(pt[0]) && Number.isFinite(pt[1])) {
          out.set(id, { x: pt[0], y: pt[1] });
        }
      }
    }
  } catch { /* Optional cache */ }
  return out;
}

function writePersistedPositions(nodes: readonly ObsidianSimNode[]): void {
  if (typeof window === "undefined" || nodes.length === 0 || nodes.length > 1500) return;
  try {
    const payload: Record<string, [number, number]> = {};
    for (const n of nodes) {
      if (Number.isFinite(n.x) && Number.isFinite(n.y)) {
        payload[n.id] = [Math.round(n.x * 10) / 10, Math.round(n.y * 10) / 10];
      }
    }
    window.localStorage.setItem(POSITIONS_STORAGE_KEY, JSON.stringify(payload));
  } catch { /* Optional cache */ }
}

function readPersistedCamera(): CameraState | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(CAMERA_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<CameraState>;
    if (
      typeof parsed.x === "number" && Number.isFinite(parsed.x) &&
      typeof parsed.y === "number" && Number.isFinite(parsed.y) &&
      typeof parsed.zoom === "number" && Number.isFinite(parsed.zoom)
    ) {
      return { x: parsed.x, y: parsed.y, zoom: Math.max(0.35, Math.min(3.6, parsed.zoom)) };
    }
  } catch { /* Optional cache */ }
  return null;
}

function writePersistedCamera(cam: CameraState): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(
      CAMERA_STORAGE_KEY,
      JSON.stringify({ x: Math.round(cam.x), y: Math.round(cam.y), zoom: Math.round(cam.zoom * 100) / 100 }),
    );
  } catch { /* Optional cache */ }
}
type MotionPreference = "adaptive" | "full" | "static";
type Point = { x: number; y: number };
interface LocalSpringNode {
  id: string;
  node: ObsidianSimNode;
  hop: 0 | 1 | 2;
  ox: number;
  oy: number;
  vx: number;
  vy: number;
}
interface LocalSpringEdge {
  a: LocalSpringNode;
  b: LocalSpringNode;
  restLen: number;
}
const GROUP_PHASE = Object.fromEntries(OBSIDIAN_GROUP_META.map(({ kind }, i) => [kind, i * 1.05]));

const EMPTY_GRAPH_COUNTS: Record<ObsidianNodeKind, number> = {
  hub: 0,
  rule: 0,
  causal: 0,
  skill: 0,
  dream: 0,
  note: 0,
};

function markGraphTiming(name: string): void {
  if (
    (import.meta.env.DEV || (typeof window !== "undefined" && window.__aoiGraphPerf)) &&
    typeof performance !== "undefined"
  ) {
    performance.clearMarks("aoi-graph:" + name);
    performance.mark(`aoi-graph:${name}`);
  }
}

function spatialCellKey(x: number, y: number): string {
  return `${Math.floor(x / SPATIAL_CELL_SIZE)}:${Math.floor(y / SPATIAL_CELL_SIZE)}`;
}

function countGraphNodes(nodes: readonly ObsidianSimNode[]): Record<ObsidianNodeKind, number> {
  const counts: Record<ObsidianNodeKind, number> = {
    hub: 0,
    rule: 0,
    causal: 0,
    skill: 0,
    dream: 0,
    note: 0,
  };
  for (const node of nodes) counts[node.kind] += 1;
  return counts;
}

function moveSpatialIndexNode(
  index: Map<string, ObsidianSimNode[]>,
  node: ObsidianSimNode,
  oldX: number,
  oldY: number,
): void {
  const oldKey = spatialCellKey(oldX, oldY);
  const nextKey = spatialCellKey(node.x, node.y);
  if (oldKey === nextKey) return;
  const oldCell = index.get(oldKey);
  if (oldCell) {
    const nodeIndex = oldCell.indexOf(node);
    if (nodeIndex >= 0) oldCell.splice(nodeIndex, 1);
    if (oldCell.length === 0) index.delete(oldKey);
  }
  const nextCell = index.get(nextKey) ?? [];
  nextCell.push(node);
  index.set(nextKey, nextCell);
}
const NEW_NODE_ACCENT = "#facc15";
const NEW_NODE_HALO = "#fde047";
const NEW_NODE_INDICATOR_MS = 1900;

const colorRgbCache = new Map<string, readonly [number, number, number]>();

function parseHexRgb(hex: string): readonly [number, number, number] {
  let rgb = colorRgbCache.get(hex);
  if (!rgb) {
    const packed = Number.parseInt(hex.slice(1), 16);
    rgb = [(packed >> 16) & 255, (packed >> 8) & 255, packed & 255];
    colorRgbCache.set(hex, rgb);
  }
  return rgb;
}

function hexToRgba(hex: string, alpha: number): string {
  const [r, g, b] = parseHexRgb(hex);
  return `rgba(${r},${g},${b},${alpha})`;
}

function mixHexToRgba(fromHex: string, toHex: string, t: number, alpha: number): string {
  if (t <= 0.01) return hexToRgba(fromHex, alpha);
  if (t >= 0.99) return hexToRgba(toHex, alpha);
  const [r1, g1, b1] = parseHexRgb(fromHex);
  const [r2, g2, b2] = parseHexRgb(toHex);
  const r = Math.round(r1 + (r2 - r1) * t);
  const g = Math.round(g1 + (g2 - g1) * t);
  const b = Math.round(b1 + (b2 - b1) * t);
  return `rgba(${r},${g},${b},${alpha})`;
}

function readSeenNodeIds(): Set<string> | null {
  try {
    const raw = window.localStorage.getItem(SEEN_NODES_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return null;
    return new Set(parsed.filter((x): x is string => typeof x === "string"));
  } catch {
    return null;
  }
}

function writeSeenNodeIds(ids: Iterable<string>): void {
  try {
    const arr = Array.from(new Set(ids)).slice(-12000);
    window.localStorage.setItem(SEEN_NODES_STORAGE_KEY, JSON.stringify(arr));
  } catch {
    // ignore quota/private-mode storage errors
  }
}

export function detectCanvas2DSupport(): boolean {
  if (typeof window === "undefined" || typeof document === "undefined") {
    return false;
  }
  try {
    const canvas = document.createElement("canvas");
    const ctx = canvas.getContext("2d");
    return Boolean(ctx);
  } catch {
    return false;
  }
}

export function ObsidianForceGraph({
  nodes,
  edges,
  selectedNodeId,
  onSelectNode,
  onSwitchTo3D,
  canSwitchTo3D = false,
  datasetTotalNodes,
  activeFilterLabel,
  className,
}: ObsidianForceGraphProps) {
  const prefersReducedMotion = usePrefersReducedMotion();
  const [motion, setMotion] = React.useState<MotionPreference>(() => {
    try {
      const saved = localStorage.getItem("aoi.graph.motion");
      if (saved === "full" || saved === "static") return saved;
    } catch { /* Storage is optional. */ }
    return "adaptive";
  });
  const [isPaused, setIsPaused] = React.useState(false);
  const [isolatedDepth, setIsolatedDepth] = React.useState<0 | 1 | 2>(0);
  const reducedMotion = prefersReducedMotion || motion === "static";
  const containerRef = React.useRef<HTMLDivElement>(null);
  const canvasRef = React.useRef<HTMLCanvasElement>(null);

  const [controlsOpen, setControlsOpen] = React.useState(() => window.innerWidth >= 640);
  const [showHubs, setShowHubs] = React.useState(true);
  const [showCrossLinks, setShowCrossLinks] = React.useState(true);
  const [showArrows, setShowArrows] = React.useState(true);
  const [showAllLabels, setShowAllLabels] = React.useState(false);
  const [visibleGroups, setVisibleGroups] = React.useState<
    Record<ObsidianNodeKind, boolean>
  >({
    hub: true,
    rule: true,
    causal: true,
    skill: true,
    dream: true,
    note: true,
  });
  const [forces, setForces] = React.useState<ForceParams>(DEFAULT_FORCE_PARAMS);
  const [hoveredLabel, setHoveredLabel] = React.useState<string | null>(null);
  const [hoveredTooltip, setHoveredTooltip] = React.useState<HoveredTooltipState | null>(null);
  const [recentNewCount, setRecentNewCount] = React.useState<number>(0);
  const [built, setBuilt] = React.useState<{
    nodes: ObsidianSimNode[];
    edges: ObsidianSimEdge[];
  }>({ nodes: [], edges: [] });
  const [builtCounts, setBuiltCounts] = React.useState<Record<ObsidianNodeKind, number> | null>(null);
  const [isBuildingGraph, setIsBuildingGraph] = React.useState(true);

  // Build Obsidian topology while preserving existing node coordinates across minor updates
  const renderedPositionsRef = React.useRef(new Map<string, Point>());
  const renderedNodeIdsRef = React.useRef<Set<string> | null>(null);
  const localPhysicsRef = React.useRef(new Map<string, LocalSpringNode>());
  const localEdgesRef = React.useRef<LocalSpringEdge[]>([]);
  const dragTargetRef = React.useRef<Point | null>(null);
  const spawnTimesRef = React.useRef<Map<string, number>>(new Map());
  const entranceStartedAtRef = React.useRef<number>(0);
  const activeFlashUntilRef = React.useRef<number>(0);
  const birthFlashRef = React.useRef<Map<string, number>>(new Map());
  const simNodesRef = React.useRef<ObsidianSimNode[]>([]);
  const simEdgesRef = React.useRef<ObsidianSimEdge[]>([]);
  const simNodeByIdRef = React.useRef<Map<string, ObsidianSimNode>>(new Map());
  const adjacencyRef = React.useRef<Map<string, string[]>>(new Map());
  const edgeAdjacencyRef = React.useRef<Map<string, ObsidianSimEdge[]>>(new Map());
  const hubEdgesRef = React.useRef<ObsidianSimEdge[]>([]);
  const domainHubsRef = React.useRef(new Map<number, ObsidianSimNode>());
  const spatialIndexRef = React.useRef<Map<string, ObsidianSimNode[]>>(new Map());
  const renderGraphRef = React.useRef<(() => void) | null>(null);
  const graphBuildRequestRef = React.useRef(0);
  const sourceNodesRef = React.useRef(nodes);
  const alphaRef = React.useRef(1);
  const forcesRef = React.useRef(forces);
  const initialCamera = React.useMemo(() => readPersistedCamera() ?? { x: 0, y: 0, zoom: 1 }, []);
  const cameraRef = React.useRef<CameraState>({ ...initialCamera });
  const targetCameraRef = React.useRef<CameraState>({ ...initialCamera });
  const isPausedRef = React.useRef(isPaused);
  const isolatedHighlightIdsRef = React.useRef<Set<string> | null>(null);
  const focusBlendRef = React.useRef<Map<string, number>>(new Map());
  const hoveredIdRef = React.useRef<string | null>(null);
  const selectedIdRef = React.useRef<string | null>(selectedNodeId);
  const showArrowsRef = React.useRef(showArrows);
  const showAllLabelsRef = React.useRef(showAllLabels);
  const onSelectNodeRef = React.useRef(onSelectNode);

  // Pointer interaction refs
  const dragStateRef = React.useRef<{
    mode: "none" | "node" | "pan";
    nodeId: string | null;
    startScreenX: number;
    startScreenY: number;
    startCamX: number;
    startCamY: number;
    moved: boolean;
  }>({
    mode: "none",
    nodeId: null,
    startScreenX: 0,
    startScreenY: 0,
    startCamX: 0,
    startCamY: 0,
    moved: false,
  });

  React.useLayoutEffect(() => {
    forcesRef.current = forces;
    alphaRef.current = Math.max(alphaRef.current, 0.55);
  }, [forces]);

  React.useLayoutEffect(() => {
    sourceNodesRef.current = nodes;
    selectedIdRef.current = selectedNodeId;
  }, [nodes, selectedNodeId]);

  React.useLayoutEffect(() => {
    showArrowsRef.current = showArrows;
    showAllLabelsRef.current = showAllLabels;
    onSelectNodeRef.current = onSelectNode;
  }, [showArrows, showAllLabels, onSelectNode]);

  // Persist live 2D node positions & velocities on unmount so navigation never resets the graph
  React.useEffect(() => {
    return () => {
      if (simNodesRef.current.length > 0) {
        graphSimulationStore.saveNodes2D(simNodesRef.current);
      }
    };
  }, []);

  React.useEffect(() => {
    const requestId = ++graphBuildRequestRef.current;
    const config = { showHubs, showCrossLinks, visibleGroups };
    markGraphTiming("topology:start");
    setIsBuildingGraph(true);
    const buildOnMainThread = () => {
      const graph = buildObsidianGraph(nodes, edges, config);
      if (graphBuildRequestRef.current !== requestId) return;
      setBuilt(graph);
      setBuiltCounts(countGraphNodes(graph.nodes));
      markGraphTiming("topology:ready");
      if (graph.nodes.length === 0) setIsBuildingGraph(false);
    };

    if (nodes.length <= GRAPH_WORKER_THRESHOLD || typeof Worker === "undefined") {
      buildOnMainThread();
      return;
    }

    const worker = new Worker(
      new URL("./obsidian-graph.worker.ts", import.meta.url),
      { type: "module" },
    );
    const workerNodes: ObsidianSimNode[] = [];
    const workerEdges: ObsidianSimEdge[] = [];
    const collections = [
      { type: "nodes" as const, items: nodes },
      { type: "edges" as const, items: edges },
    ];
    let collectionIndex = 0;
    let offset = 0;
    let inputTimer: number | null = null;
    let cancelled = false;
    worker.onmessage = (event: MessageEvent<ObsidianGraphBuildReply>) => {
      if (cancelled || graphBuildRequestRef.current !== requestId) return;
      const reply = event.data;
      if (reply.error || !reply.nodes || !reply.edges) {
        if (reply.error) {
          cancelled = true;
          if (inputTimer !== null) window.clearTimeout(inputTimer);
          worker.terminate();
          buildOnMainThread();
          return;
        }
      }
      if (reply.nodes) workerNodes.push(...(reply.nodes as unknown as ObsidianSimNode[]));
      if (reply.edges) workerEdges.push(...reply.edges);
      if (reply.done) {
        markGraphTiming("topology:worker-result");
        setBuilt({ nodes: workerNodes, edges: workerEdges });
        setBuiltCounts(reply.counts ?? countGraphNodes(workerNodes));
        markGraphTiming("topology:ready");
        if (workerNodes.length === 0) setIsBuildingGraph(false);
        worker.terminate();
      }
    };
    worker.onerror = () => {
      cancelled = true;
      if (inputTimer !== null) window.clearTimeout(inputTimer);
      worker.terminate();
      buildOnMainThread();
    };
    worker.postMessage({ type: "start", requestId, config });
    const sendNextChunk = () => {
      if (cancelled || graphBuildRequestRef.current !== requestId) return;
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
        type: collection.type,
        requestId,
        items: collection.items.slice(offset, end),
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
  }, [nodes, edges, showHubs, showCrossLinks, visibleGroups]);

  // Counts per group for the Obsidian legend drawer
  const groupCounts = React.useMemo(() => {
    if (builtCounts) return builtCounts;
    if (built.nodes.length > STATIC_GRAPH_THRESHOLD) return EMPTY_GRAPH_COUNTS;
    const counts: Record<ObsidianNodeKind, number> = {
      hub: 0,
      rule: 0,
      causal: 0,
      skill: 0,
      dream: 0,
      note: 0,
    };
    for (const n of built.nodes) {
      counts[n.kind] += 1;
    }
    return counts;
  }, [built.nodes, builtCounts]);
  const adaptiveLayout = built.nodes.length > (motion === "full" ? 1800 : STATIC_GRAPH_THRESHOLD);

  const isolatedHighlightIds = React.useMemo(() => {
    if (!selectedNodeId || isolatedDepth === 0) return null;
    const adj = new Map<string, string[]>();
    for (const e of built.edges) {
      if (!adj.has(e.sourceId)) adj.set(e.sourceId, []);
      if (!adj.has(e.targetId)) adj.set(e.targetId, []);
      adj.get(e.sourceId)!.push(e.targetId);
      adj.get(e.targetId)!.push(e.sourceId);
    }
    const visited = new Set<string>([selectedNodeId]);
    let frontier = [selectedNodeId];
    for (let hop = 0; hop < isolatedDepth; hop += 1) {
      const nextFrontier: string[] = [];
      for (const id of frontier) {
        for (const nbr of adj.get(id) ?? []) {
          if (!visited.has(nbr)) {
            visited.add(nbr);
            nextFrontier.push(nbr);
          }
        }
      }
      frontier = nextFrontier;
    }
    return visited;
  }, [built.edges, selectedNodeId, isolatedDepth]);

  React.useEffect(() => {
    isolatedHighlightIdsRef.current = isolatedHighlightIds;
    renderGraphRef.current?.();
  }, [isolatedHighlightIds]);

  React.useEffect(() => {
    isPausedRef.current = isPaused;
    if (!isPaused) renderGraphRef.current?.();
  }, [isPaused]);

  const graphStats: GraphStats = React.useMemo(
    () =>
      computeGraphStats(
        nodes,
        edges,
        built.nodes,
        built.edges,
        selectedNodeId,
        isolatedHighlightIds,
      ),
    [nodes, edges, built.nodes, built.edges, selectedNodeId, isolatedHighlightIds],
  );

  // Seed simulation nodes, detect genuinely new nodes vs last-seen snapshot, and trigger staggered flash-in
  React.useEffect(() => {
    if (!builtCounts) return;
    const prev = simNodeByIdRef.current;
    const nextNodes = built.nodes;
    const nextEdges = built.edges;
    const largeGraph = nextNodes.length > STATIC_GRAPH_THRESHOLD;
    const warmLayout = !adaptiveLayout && !reducedMotion;
    let cancelled = false;
    let timer: number | null = null;
    let nodeIndex = 0;
    let edgeIndex = 0;
    const realNodeIds: string[] = [];
    const enteringNodeIds: string[] = [];
    const newlyArrivedFlashIds: string[] = [];
    const nodeById = new Map<string, ObsidianSimNode>();
    const adjacency = new Map<string, string[]>();
    const edgeAdjacency = new Map<string, ObsidianSimEdge[]>();
    const hubEdges: ObsidianSimEdge[] = [];
    const domainHubs = new Map<number, ObsidianSimNode>();
    const spatialIndex = new Map<string, ObsidianSimNode[]>();

    const finalize = () => {
      // Restore persisted 2D node positions & velocities when returning to Neural Graph (zero reset!)
      let restoredCount = 0;
      if (prev.size === 0 && graphSimulationStore.hasInitialized2D && graphSimulationStore.nodes2D.size > 0) {
        for (const n of nextNodes) {
          const saved = graphSimulationStore.nodes2D.get(n.id);
          if (saved) {
            n.x = saved.x;
            n.y = saved.y;
            n.vx = saved.vx;
            n.vy = saved.vy;
            restoredCount += 1;
          }
        }
      }
      simNodesRef.current = nextNodes;
      renderedPositionsRef.current.clear();
      renderedNodeIdsRef.current = null;
      focusBlendRef.current.clear();
      localPhysicsRef.current.clear();
      localEdgesRef.current = [];
      dragTargetRef.current = null;
      const arrivedAt = performance.now();
      if (prev.size === 0 && restoredCount === 0) {
        // First visit in session: gentle gravitational pull-in; returning visits resume seamlessly!
        entranceStartedAtRef.current = arrivedAt;
        activeFlashUntilRef.current = Math.max(
          activeFlashUntilRef.current,
          arrivedAt + (adaptiveLayout ? 1850 : 950),
        );
      } else if (enteringNodeIds.length > 0) {
        for (const id of enteringNodeIds) spawnTimesRef.current.set(id, arrivedAt);
        activeFlashUntilRef.current = Math.max(activeFlashUntilRef.current, arrivedAt + 850);
      }
      if (!reducedMotion && newlyArrivedFlashIds.length > 0) {
        newlyArrivedFlashIds.forEach((id, index) => {
          const staggerMs = Math.min(index, 14) * 28;
          birthFlashRef.current.set(id, arrivedAt + staggerMs);
        });
        activeFlashUntilRef.current = Math.max(
          activeFlashUntilRef.current,
          arrivedAt + NEW_NODE_INDICATOR_MS + 420,
        );
      }
      for (const id of spawnTimesRef.current.keys()) {
        if (!nodeById.has(id)) spawnTimesRef.current.delete(id);
      }
      simEdgesRef.current = nextEdges;
      simNodeByIdRef.current = nodeById;
      adjacencyRef.current = adjacency;
      edgeAdjacencyRef.current = edgeAdjacency;
      hubEdgesRef.current = hubEdges;
      domainHubsRef.current = domainHubs;
      spatialIndexRef.current = spatialIndex;
      alphaRef.current = warmLayout ? (restoredCount > 0 ? 0.25 : 0.88) : 0;
      graphSimulationStore.saveNodes2D(nextNodes);
      setIsBuildingGraph(false);
      markGraphTiming("index:ready");
      renderGraphRef.current?.();
    };

    const prepareSeenNodeIds = (onComplete: () => void) => {
      if (realNodeIds.length === 0) {
        onComplete();
        return;
      }
      const persistedSeen = readSeenNodeIds();
      if (persistedSeen === null) {
        writeSeenNodeIds(largeGraph ? realNodeIds.slice(-12000) : realNodeIds);
        onComplete();
        return;
      }
      let newlyArrivedCount = 0;
      let seenIndex = 0;
      const processSeenBatch = () => {
        if (cancelled) return;
        const end = largeGraph
          ? Math.min(seenIndex + 2000, realNodeIds.length)
          : realNodeIds.length;
        for (; seenIndex < end; seenIndex += 1) {
          const id = realNodeIds[seenIndex];
          if (persistedSeen.has(id) || prev.has(id)) continue;
          newlyArrivedCount += 1;
          if (newlyArrivedFlashIds.length < 300) newlyArrivedFlashIds.push(id);
        }
        if (seenIndex < realNodeIds.length) {
          timer = window.setTimeout(processSeenBatch, 0);
          return;
        }
        if (newlyArrivedCount > 0) {
          if (!largeGraph) {
            for (const id of newlyArrivedFlashIds) persistedSeen.add(id);
            writeSeenNodeIds(persistedSeen);
          } else {
            writeSeenNodeIds(realNodeIds.slice(-12000));
          }
          setRecentNewCount(newlyArrivedCount);
        }
        onComplete();
      };
      processSeenBatch();
    };

    const processEdges = () => {
      if (cancelled) return;
      const end = largeGraph ? Math.min(edgeIndex + 800, nextEdges.length) : nextEdges.length;
      for (; edgeIndex < end; edgeIndex += 1) {
        const edge = nextEdges[edgeIndex];
        const sourceNode = nodeById.get(edge.sourceId);
        const targetNode = nodeById.get(edge.targetId);
        if (sourceNode?.kind === "hub" && targetNode?.kind === "hub") {
          hubEdges.push(edge);
        }
        const from = adjacency.get(edge.sourceId) ?? [];
        from.push(edge.targetId);
        adjacency.set(edge.sourceId, from);
        const to = adjacency.get(edge.targetId) ?? [];
        to.push(edge.sourceId);
        adjacency.set(edge.targetId, to);
        const fromEdges = edgeAdjacency.get(edge.sourceId) ?? [];
        fromEdges.push(edge);
        edgeAdjacency.set(edge.sourceId, fromEdges);
        const toEdges = edgeAdjacency.get(edge.targetId) ?? [];
        toEdges.push(edge);
        edgeAdjacency.set(edge.targetId, toEdges);
      }
      if (edgeIndex < nextEdges.length) {
        timer = window.setTimeout(processEdges, 0);
      } else {
        finalize();
      }
    };

    const persistedPos = prev.size === 0 ? readPersistedPositions() : new Map<string, Point>();
    let restoredCount = 0;
    const processNodes = () => {
      if (cancelled) return;
      const end = largeGraph ? Math.min(nodeIndex + 1000, nextNodes.length) : nextNodes.length;
      for (; nodeIndex < end; nodeIndex += 1) {
        const node = nextNodes[nodeIndex];
        if (node.kind !== "hub") realNodeIds.push(node.id);
        if (!spawnTimesRef.current.has(node.id)) {
          if (!largeGraph || (prev.size > 0 && !prev.has(node.id) && enteringNodeIds.length < 1000)) {
            enteringNodeIds.push(node.id);
          }
        }
        const existing = prev.get(node.id);
        if (existing) {
          node.x = existing.x;
          node.y = existing.y;
          restoredCount += 1;
        } else {
          const saved = persistedPos.get(node.id);
          if (saved) {
            node.x = saved.x;
            node.y = saved.y;
            restoredCount += 1;
          }
        }
        if (adaptiveLayout) {
          const key = spatialCellKey(node.x, node.y);
          const cell = spatialIndex.get(key) ?? [];
          cell.push(node);
          spatialIndex.set(key, cell);
        }
        nodeById.set(node.id, node);
        if (node.kind === "hub" && node.domainIndex !== undefined) domainHubs.set(node.domainIndex, node);

      }
      if (nodeIndex < nextNodes.length) {
        timer = window.setTimeout(processNodes, 0);
        return;
      }

      prepareSeenNodeIds(() => {
        markGraphTiming("index:nodes-and-seen-ready");
        if (!warmLayout) {
          if (reducedMotion) birthFlashRef.current.clear();
          edgeIndex = 0;
          processEdges();
          return;
        }

        const warmTicks = restoredCount > nextNodes.length * 0.6 ? 4 : prev.size === 0 ? 28 : 8;
        for (let i = 0; i < warmTicks; i += 1) {
          stepForceSimulation(nextNodes, nextEdges, forcesRef.current, 0.56, null, 0);
        }

        for (const node of nextNodes) {
          const key = spatialCellKey(node.x, node.y);
          const cell = spatialIndex.get(key) ?? [];
          cell.push(node);
          spatialIndex.set(key, cell);
        }
        processEdges();
      });
    };

    if (largeGraph) setIsBuildingGraph(true);
    processNodes();
    return () => {
      cancelled = true;
      if (timer !== null) window.clearTimeout(timer);
    };
  }, [built, builtCounts, reducedMotion, adaptiveLayout]);

  React.useEffect(() => {
    if (recentNewCount <= 0) return;
    const timer = window.setTimeout(() => setRecentNewCount(0), 6500);
    return () => window.clearTimeout(timer);
  }, [recentNewCount]);

  const handleRecenter = React.useCallback(() => {
    targetCameraRef.current = { x: 0, y: 0, zoom: 1 };
    if (reducedMotion) {
      cameraRef.current = { x: 0, y: 0, zoom: 1 };
    }
    writePersistedCamera({ x: 0, y: 0, zoom: 1 });
    alphaRef.current = Math.max(alphaRef.current, 0.45);
    renderGraphRef.current?.();
  }, [reducedMotion]);

  const handleFitToScreen = React.useCallback(() => {
    const canvas = canvasRef.current;
    const simNodes = simNodesRef.current;
    if (!canvas || simNodes.length === 0) {
      handleRecenter();
      return;
    }
    let minX = Infinity;
    let maxX = -Infinity;
    let minY = Infinity;
    let maxY = -Infinity;
    for (const n of simNodes) {
      minX = Math.min(minX, n.x - n.radius);
      maxX = Math.max(maxX, n.x + n.radius);
      minY = Math.min(minY, n.y - n.radius);
      maxY = Math.max(maxY, n.y + n.radius);
    }
    const spanX = Math.max(80, maxX - minX);
    const spanY = Math.max(80, maxY - minY);
    const rect = canvas.getBoundingClientRect();
    const fitZoom = Math.max(
      0.35,
      Math.min(2.4, Math.min((rect.width - 96) / spanX, (rect.height - 96) / spanY)),
    );
    const cx = (minX + maxX) / 2;
    const cy = (minY + maxY) / 2;
    const nextCam = { x: -cx * fitZoom, y: -cy * fitZoom, zoom: fitZoom };
    targetCameraRef.current = nextCam;
    if (reducedMotion) cameraRef.current = { ...nextCam };
    writePersistedCamera(nextCam);
    renderGraphRef.current?.();
  }, [handleRecenter, reducedMotion]);

  const handleZoomStep = React.useCallback(
    (factor: number) => {
      const target = targetCameraRef.current;
      const nextZoom = Math.max(0.35, Math.min(3.6, target.zoom * factor));
      const ratio = nextZoom / target.zoom;
      const nextCam = { x: target.x * ratio, y: target.y * ratio, zoom: nextZoom };
      targetCameraRef.current = nextCam;
      if (reducedMotion) cameraRef.current = { ...nextCam };
      writePersistedCamera(nextCam);
      renderGraphRef.current?.();
    },
    [reducedMotion],
  );

  const handleResetLayout = React.useCallback(() => {
    try {
      window.localStorage.removeItem(POSITIONS_STORAGE_KEY);
      window.localStorage.removeItem(CAMERA_STORAGE_KEY);
    } catch { /* Optional */ }
    const rebuilt = buildObsidianGraph(nodes, edges, {
      showHubs,
      showCrossLinks,
      visibleGroups,
    });
    for (let i = 0; i < 28; i += 1) {
      stepForceSimulation(rebuilt.nodes, rebuilt.edges, forcesRef.current, 0.65, null, 0);
    }
    setBuilt(rebuilt);
    setIsolatedDepth(0);
    targetCameraRef.current = { x: 0, y: 0, zoom: 1 };
    alphaRef.current = 0.95;
    renderGraphRef.current?.();
  }, [nodes, edges, showHubs, showCrossLinks, visibleGroups]);

  const toggleGroup = React.useCallback((kind: ObsidianNodeKind) => {
    setVisibleGroups((prev) => ({ ...prev, [kind]: !prev[kind] }));
  }, []);

  // Main render + physics animation loop
  React.useEffect(() => {
    const canvas = canvasRef.current;
    const container = containerRef.current;
    if (!canvas || !container) return;

    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    let rafId: number | null = null;
    let disposed = false;
    let width = container.clientWidth || 840;
    let height = container.clientHeight || 520;
    let dpr = Math.min(window.devicePixelRatio || 1, width < 640 ? 1.5 : 2);
    const staticGraph = adaptiveLayout;
    let idleTimer: number | null = null;
    let onscreen = true;
    let gradient: CanvasGradient | undefined;
    let gradientTheme: boolean | null = null;
    let frameCost = 0;
    let clusterSpread = 0;
    let previousFocus: string | null = null;
    const neighborIds = new Set<string>();
    const lastPositions = renderedPositionsRef.current;

    const scheduleDraw = () => {
      if (disposed || document.hidden || !onscreen || rafId !== null) return;
      if (idleTimer !== null) {
        window.clearTimeout(idleTimer);
        idleTimer = null;
      }
      rafId = window.requestAnimationFrame(draw);
    };

    const resize = () => {
      gradient = undefined;
      width = container.clientWidth || 840;
      height = container.clientHeight || 520;
      dpr = Math.min(window.devicePixelRatio || 1, width < 640 ? 1.5 : 2);
      canvas.width = Math.max(1, Math.floor(width * dpr));
      canvas.height = Math.max(1, Math.floor(height * dpr));
      canvas.style.width = `${width}px`;
      canvas.style.height = `${height}px`;
    };
    resize();

    const observer = new ResizeObserver(() => {
      resize();
      scheduleDraw();
    });
    observer.observe(container);
    const visibilityObserver = typeof IntersectionObserver === "undefined" ? null : new IntersectionObserver(([entry]) => {
      onscreen = entry.isIntersecting;
      if (onscreen) scheduleDraw();
    });
    visibilityObserver?.observe(container);
    const onVisibilityChange = () => {
      if (!document.hidden) scheduleDraw();
    };
    document.addEventListener("visibilitychange", onVisibilityChange);
    renderGraphRef.current = scheduleDraw;

    const draw = (timeMs: number) => {
      const drawStartedAt = performance.now();
      markGraphTiming("draw:start");
      rafId = null;
      if (document.hidden || !onscreen) return;
      const timeSec = timeMs * 0.001;
      const simNodes = simNodesRef.current;
      const simEdges = simEdgesRef.current;
      const cam = cameraRef.current;
      const targetCam = targetCameraRef.current;

      // Silky camera spring-lerp toward target zoom/pan
      if (reducedMotion) {
        Object.assign(cam, targetCam);
      } else if (dragStateRef.current.mode !== "pan") {
        const lerp = 0.18;
        cam.x += (targetCam.x - cam.x) * lerp;
        cam.y += (targetCam.y - cam.y) * lerp;
        cam.zoom += (targetCam.zoom - cam.zoom) * lerp;
      }
      const cameraSettling =
        Math.abs(targetCam.x - cam.x) > 0.2 ||
        Math.abs(targetCam.y - cam.y) > 0.2 ||
        Math.abs(targetCam.zoom - cam.zoom) > 0.001;

      const hoveredId = hoveredIdRef.current;
      const activeSelectedId = selectedIdRef.current;
      const pinnedId =
        dragStateRef.current.mode === "node"
          ? dragStateRef.current.nodeId
          : null;

      // Small graphs keep their live force simulation; smooth pointer follow makes
      // dragging feel elastic and interconnected rather than rigid.
      if (!reducedMotion && !staticGraph && !isPausedRef.current) {
        if (pinnedId && dragTargetRef.current) {
          const draggedNode = simNodeByIdRef.current.get(pinnedId);
          if (draggedNode) {
            draggedNode.x += (dragTargetRef.current.x - draggedNode.x) * 0.46;
            draggedNode.y += (dragTargetRef.current.y - draggedNode.y) * 0.46;
            draggedNode.vx = 0;
            draggedNode.vy = 0;
          }
        }
        const liveAlpha = Math.max(
          pinnedId !== null ? 0.68 : 0.055,
          alphaRef.current,
        );
        stepForceSimulation(
          simNodes,
          simEdges,
          forcesRef.current,
          liveAlpha,
          pinnedId,
          timeMs * 0.001,
        );
        alphaRef.current = Math.max(0.055, alphaRef.current * 0.985);
      }

      // Build 1-hop hover/selection neighborhood for Obsidian spotlight
      const focusId = pinnedId ?? hoveredId ?? activeSelectedId;
      const nodeById = simNodeByIdRef.current;
      if (focusId !== previousFocus) {
        previousFocus = focusId;
        neighborIds.clear();
        if (focusId && nodeById.has(focusId)) {
          neighborIds.add(focusId);
          const neighbors = adjacencyRef.current.get(focusId) ?? [];
          for (let index = 0; index < Math.min(neighbors.length, 320); index += 1) {
            neighborIds.add(neighbors[index]);
          }
        }
      }

      const viewMargin = 40 + 24 / cam.zoom;
      const viewLeft = (-width / 2 - cam.x) / cam.zoom - viewMargin;
      const viewRight = (width / 2 - cam.x) / cam.zoom + viewMargin;
      const viewTop = (-height / 2 - cam.y) / cam.zoom - viewMargin;
      const viewBottom = (height / 2 - cam.y) / cam.zoom + viewMargin;
      const isInView = (node: ObsidianSimNode) =>
        node.x + node.radius >= viewLeft &&
        node.x - node.radius <= viewRight &&
        node.y + node.radius >= viewTop &&
        node.y - node.radius <= viewBottom;
      const compact = width < 640;
      const nodeBudget = compact ? (frameCost > 21 ? 160 : 255) : frameCost > 17 ? 800 : 1300;
      const edgeBudget = compact ? (frameCost > 21 ? 72 : 120) : frameCost > 17 ? 420 : 820;
      let visibleNodes = simNodes;
      let visibleEdges = simEdges;
      if (staticGraph) {
        const visibleNodeSet: ObsidianSimNode[] = [];
        const spatialIndex = spatialIndexRef.current;
        const minCellX = Math.floor(viewLeft / SPATIAL_CELL_SIZE);
        const maxCellX = Math.floor(viewRight / SPATIAL_CELL_SIZE);
        const minCellY = Math.floor(viewTop / SPATIAL_CELL_SIZE);
        const maxCellY = Math.floor(viewBottom / SPATIAL_CELL_SIZE);
        for (let cellX = minCellX; cellX <= maxCellX; cellX += 1) {
          for (let cellY = minCellY; cellY <= maxCellY; cellY += 1) {
            const cell = spatialIndex.get(`${cellX}:${cellY}`);
            if (!cell) continue;
            for (const node of cell) {
              if (isInView(node)) visibleNodeSet.push(node);
            }
          }
        }
        // At dense zoom levels retain one representative per screen cell.
        // Focus, causal highlights and hubs stay visible at every zoom.
        const dense = visibleNodeSet.length > nodeBudget || cam.zoom < 0.6;
        if (dense) {
          const occupied = new Set<number>();
          const cellWidth = Math.max(9, Math.sqrt(width * height / nodeBudget)) / cam.zoom;
          for (let index = visibleNodeSet.length - 1; index >= 0; index -= 1) {
            const node = visibleNodeSet[index];
            const cell = Math.floor((node.x - viewLeft) / cellWidth) + 4096 * Math.floor((node.y - viewTop) / cellWidth);
            if (occupied.has(cell) && node.kind !== "hub" && !node.highlighted && !neighborIds.has(node.id)) {
              visibleNodeSet[index] = visibleNodeSet[visibleNodeSet.length - 1];
              visibleNodeSet.pop();
            } else {
              occupied.add(cell);
            }
          }
        }
        visibleNodes = visibleNodeSet;
        const edgeSet = new Set<ObsidianSimEdge>();
        const edgeAdjacency = edgeAdjacencyRef.current;
        for (const node of visibleNodeSet) {
          // Hubs can have tens of thousands of spokes. A visible non-hub node
          // discovers its own spokes, so walking a hub's full adjacency here
          // would make every large-graph redraw proportional to the whole data set.
          if (node.kind === "hub") continue;
          for (const edge of edgeAdjacency.get(node.id) ?? []) edgeSet.add(edge);
        }
        const visibleNodeIds = new Set(visibleNodeSet.map((node) => node.id));
        renderedNodeIdsRef.current = dense ? visibleNodeIds : null;
        for (const edge of hubEdgesRef.current) {
          if (visibleNodeIds.has(edge.sourceId) && visibleNodeIds.has(edge.targetId)) {
            edgeSet.add(edge);
          }
        }
        visibleEdges = Array.from(edgeSet);
      }
      lastPositions.clear();
      const localNodes = localPhysicsRef.current;
      const localEdges = localEdgesRef.current;
      let reactionSettling = false;
      if (staticGraph && localNodes.size > 0 && !reducedMotion) {
        const dragTarget = dragTargetRef.current;
        const centerPull = Math.max(0.012, Math.min(0.055, forcesRef.current.centerForce * 1.15));
        const repelScale = Math.sqrt(forcesRef.current.repelForce / DEFAULT_FORCE_PARAMS.repelForce);

        if (pinnedId && dragTarget) {
          const head = localNodes.get(pinnedId);
          if (head) {
            const targetOx = dragTarget.x - head.node.x;
            const targetOy = dragTarget.y - head.node.y;
            head.vx = (targetOx - head.ox) * 0.44;
            head.vy = (targetOy - head.oy) * 0.44;
            head.ox += head.vx;
            head.oy += head.vy;
          }
        }

        // Elastic 2-hop spring chain along actual graph edges
        for (let i = 0; i < localEdges.length; i += 1) {
          const edge = localEdges[i];
          const a = edge.a;
          const b = edge.b;
          const ax = a.node.x + a.ox;
          const ay = a.node.y + a.oy;
          const bx = b.node.x + b.ox;
          const by = b.node.y + b.oy;
          const dx = bx - ax;
          const dy = by - ay;
          const dist = Math.hypot(dx, dy) || 0.001;
          const stretch = dist - edge.restLen;
          const springK = a.hop === 0 || b.hop === 0 ? 0.115 : 0.072;
          const fx = (dx / dist) * stretch * springK;
          const fy = (dy / dist) * stretch * springK;
          if (a.id !== pinnedId) {
            a.vx += fx;
            a.vy += fy;
          }
          if (b.id !== pinnedId) {
            b.vx -= fx;
            b.vy -= fy;
          }
        }

        // Soft local repulsion among pulled neighbors so they glide around each other
        const activeList: LocalSpringNode[] = [];
        for (const entry of localNodes.values()) {
          if (entry.id !== pinnedId && activeList.length < 56) activeList.push(entry);
        }
        const minGap = 32 * Math.max(0.75, Math.min(1.4, repelScale));
        for (let i = 0; i < activeList.length; i += 1) {
          const a = activeList[i];
          const ax = a.node.x + a.ox;
          const ay = a.node.y + a.oy;
          for (let j = i + 1; j < activeList.length; j += 1) {
            const b = activeList[j];
            const dx = b.node.x + b.ox - ax;
            const dy = b.node.y + b.oy - ay;
            const dSq = dx * dx + dy * dy;
            if (dSq > 0.01 && dSq < minGap * minGap) {
              const d = Math.sqrt(dSq);
              const push = (minGap - d) * 0.016;
              const px = (dx / d) * push;
              const py = (dy / d) * push;
              a.vx -= px;
              a.vy -= py;
              b.vx += px;
              b.vy += py;
            }
          }
        }

        let localEnergy = 0;
        const restore = pinnedId !== null ? centerPull * 0.42 : centerPull * 1.12;
        for (const entry of localNodes.values()) {
          if (entry.id !== pinnedId) {
            entry.vx = (entry.vx - entry.ox * restore) * 0.86;
            entry.vy = (entry.vy - entry.oy * restore) * 0.86;
            entry.ox += entry.vx;
            entry.oy += entry.vy;
          }
          localEnergy +=
            Math.abs(entry.vx) + Math.abs(entry.vy) + Math.abs(entry.ox) + Math.abs(entry.oy);
        }

        reactionSettling = pinnedId !== null || localEnergy > 0.35;
        if (!reactionSettling) {
          localNodes.clear();
          localEdgesRef.current = [];
        }
      }
      let forceSettling = false;
      if (!reducedMotion) {
        // Gravitational pull-in toward each hub head on open + living orbital drift around each head.
        const distance = forcesRef.current.linkDistance / DEFAULT_FORCE_PARAMS.linkDistance;
        const tension = 1 / (1 + forcesRef.current.centerForce * 15);
        const spread = Math.sqrt(forcesRef.current.repelForce / DEFAULT_FORCE_PARAMS.repelForce);
        const desiredSpread = staticGraph
          ? Math.max(-16, Math.min(16, 18 * (spread - 1) + 20 * (distance - 1)
            - 230 * (forcesRef.current.centerForce - DEFAULT_FORCE_PARAMS.centerForce)))
          : 0;
        clusterSpread += (desiredSpread - clusterSpread) * 0.22;
        forceSettling = Math.abs(desiredSpread - clusterSpread) > 0.15;
        const entranceStart = entranceStartedAtRef.current;
        for (const node of visibleNodes) {
          if (!staticGraph && node.id === pinnedId) continue;
          const starSeed = node.driftPhase ?? 0;
          const localSpring = staticGraph ? localNodes.get(node.id) : undefined;
          const domainHub = node.domainIndex !== undefined ? domainHubsRef.current.get(node.domainIndex) : null;
          const hubPhase = (node.domainIndex ?? GROUP_PHASE[node.kind]) * 1.15;
          const hubDriftX = staticGraph ? Math.sin(timeSec * 0.24 + hubPhase) * 4.2 * tension : 0;
          const hubDriftY = staticGraph ? Math.cos(timeSec * 0.20 + hubPhase) * 3.4 * tension : 0;

          if (node.kind === "hub") {
            lastPositions.set(node.id, {
              x: node.x + hubDriftX + (localSpring?.ox ?? 0),
              y: node.y + hubDriftY + (localSpring?.oy ?? 0),
            });
            continue;
          }

          const hx = domainHub?.x ?? 0;
          const hy = domainHub?.y ?? 0;
          const dx = node.x - hx;
          const dy = node.y - hy;
          const distToHub = Math.hypot(dx, dy) + 0.001;

          // Critically-damped gravitational pull inward along each node's spoke toward its hub head
          let gravX = 0;
          let gravY = 0;
          if (staticGraph && entranceStart > 0) {
            const stagger = (starSeed / (Math.PI * 2)) * 260;
            const gProgress = Math.max(0, Math.min(1, (timeMs - entranceStart - stagger) / 1450));
            if (gProgress < 1) {
              const pullFactor = Math.pow(1 - gProgress, 2.6);
              gravX = (dx * 0.72 - dy * 0.22) * pullFactor;
              gravY = (dy * 0.72 + dx * 0.22) * pullFactor;
            }
          }

          const radialShift = Math.abs(clusterSpread) > 0.01 ? clusterSpread / (distToHub + 90) : 0;
          const radialBreath = (staticGraph ? Math.sin(timeSec * 0.52 + starSeed) * 2.1 : Math.sin(timeSec * 0.58 + starSeed) * 1.1) * tension * distance;
          const orbitAngle = (staticGraph ? Math.sin(timeSec * 0.30 + starSeed * 1.3) * 0.022 : Math.sin(timeSec * 0.34 + starSeed) * 0.014) * tension;
          const cosO = Math.cos(orbitAngle);
          const sinO = Math.sin(orbitAngle);
          const rx = dx * cosO - dy * sinO;
          const ry = dx * sinO + dy * cosO;
          const radialScale = 1 + radialShift + radialBreath / (distToHub + 32);

          lastPositions.set(node.id, {
            x: hx + hubDriftX + rx * radialScale + gravX + (localSpring?.ox ?? 0),
            y: hy + hubDriftY + ry * radialScale + gravY + (localSpring?.oy ?? 0),
          });
        }
      }

      ctx.save();
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

      // Theme-aware canvas ground (obsidian dark vs warm editorial porcelain)
      const isLightCanvas =
        typeof document !== "undefined" &&
        document.documentElement.classList.contains("light");
      const canvasBg = isLightCanvas ? "#f5f2eb" : "#0c0d10";
      ctx.fillStyle = canvasBg;
      ctx.fillRect(0, 0, width, height);

      // Subtle architectural radial vignette (no neon)
      if (!gradient || gradientTheme !== isLightCanvas) {
        gradientTheme = isLightCanvas;
        gradient = ctx.createRadialGradient(
          width * 0.5, height * 0.5, 20, width * 0.5, height * 0.5, Math.max(width, height) * 0.65,
        );
        if (isLightCanvas) {
          gradient.addColorStop(0, "rgba(255, 255, 255, 0.25)");
          gradient.addColorStop(1, "rgba(24, 24, 27, 0.06)");
        } else {
          gradient.addColorStop(0, "rgba(255, 255, 255, 0.018)");
          gradient.addColorStop(1, "rgba(0, 0, 0, 0.25)");
        }
      }
      ctx.fillStyle = gradient;
      ctx.fillRect(0, 0, width, height);

      // Camera transform — open obsidian space (no enclosing circle cage)
      ctx.translate(width / 2 + cam.x, height / 2 + cam.y);
      ctx.scale(cam.zoom, cam.zoom);

      // Batch ordinary edges on static/large canvases to reduce raster calls across desktop & mobile.
      const edgePaths = staticGraph ? new Map<string, { path: Path2D; width: number; color: string }>() : null;
      // 1. Draw edges (pure monochrome ThinkingOrb hairlines with ambient causal pulses)
      for (let eIdx = 0; eIdx < visibleEdges.length; eIdx += 1) {
        const edge = visibleEdges[eIdx];
        const sourceNode = nodeById.get(edge.sourceId);
        const src = lastPositions.get(edge.sourceId) ?? sourceNode;
        const targetNode = nodeById.get(edge.targetId);
        const tgt = lastPositions.get(edge.targetId) ?? targetNode;
        if (!src || !tgt || !sourceNode || !targetNode) continue;
        if (
          staticGraph &&
          (Math.max(src.x, tgt.x) < viewLeft ||
            Math.min(src.x, tgt.x) > viewRight ||
            Math.max(src.y, tgt.y) < viewTop ||
            Math.min(src.y, tgt.y) > viewBottom)
        ) {
          continue;
        }

        const isNeighborEdge =
          focusId !== null &&
          (edge.sourceId === focusId || edge.targetId === focusId);

        const distant = staticGraph && (
          Math.abs(src.x - tgt.x) * cam.zoom > width * 0.34
          || Math.abs(src.y - tgt.y) * cam.zoom > height * 0.34
        );
        const structural = edge.relation === "domain";
        const isMassiveHubSpoke =
          edge.synthetic &&
          edge.relation === "contains" &&
          (sourceNode.degree > 60 || targetNode.degree > 60);

        if (staticGraph && !structural && !edge.active && !isNeighborEdge) {
          const stride = Math.max(
            isMassiveHubSpoke && cam.zoom < 0.85 ? 10 : distant ? 6 : 1,
            Math.ceil(visibleEdges.length / (edge.synthetic ? edgeBudget * 0.65 : edgeBudget)),
            cam.zoom < 0.6 && edge.synthetic ? 4 : 1,
          );
          if (stride > 1 && eIdx % stride !== 0) continue;
        } else if (isMassiveHubSpoke && !isNeighborEdge && cam.zoom < 0.72 && eIdx % 6 !== 0) {
          // Visual anti-starburst bundling at overview zoom: show representative hub bridges
          // while revealing individual spokes smoothly at closer zoom or inspection
          continue;
        }
        let strokeColor: string;
        let lineWidth: number;

        if (edge.active) {
          strokeColor = "rgba(59, 130, 246, 0.9)";
          lineWidth = 1.75 / cam.zoom;
        } else if (isNeighborEdge) {
          strokeColor = edge.synthetic
            ? "rgba(244, 244, 245, 0.44)"
            : "rgba(244, 244, 245, 0.78)";
          lineWidth = (edge.synthetic ? 1.05 : 1.35) / cam.zoom;
        } else if (focusId !== null) {
          strokeColor = "rgba(244, 244, 245, 0.045)";
          lineWidth = 0.7 / cam.zoom;
        } else {
          strokeColor = structural ? "rgba(148, 163, 184, 0.34)"
            : isMassiveHubSpoke ? "rgba(148, 163, 184, 0.09)"
              : distant ? "rgba(203, 213, 225, 0.12)"
                : edge.synthetic ? "rgba(203, 213, 225, 0.14)" : "rgba(226, 232, 240, 0.28)";
          lineWidth = (edge.synthetic ? 0.78 : 1.05) / cam.zoom;
        }

        if (edgePaths && !edge.active && !isNeighborEdge) {
          const key = strokeColor + "/" + lineWidth;
          let batch = edgePaths.get(key);
          if (!batch) {
            batch = { path: new Path2D(), color: strokeColor, width: lineWidth };
            edgePaths.set(key, batch);
          }
          batch.path.moveTo(src.x, src.y);
          batch.path.lineTo(tgt.x, tgt.y);
        } else {
          ctx.beginPath();
          ctx.moveTo(src.x, src.y);
          ctx.lineTo(tgt.x, tgt.y);
          ctx.strokeStyle = strokeColor;
          ctx.lineWidth = lineWidth;
          ctx.stroke();
        }

        // Directional micro-arrowhead for real causal edges
        if (showArrowsRef.current && !edge.synthetic && ((cam.zoom >= (compact ? 1.3 : 0.85) && !distant) || isNeighborEdge || edge.active)) {
          const dx = tgt.x - src.x;
          const dy = tgt.y - src.y;
          const dist = Math.sqrt(dx * dx + dy * dy);
          if (dist > targetNode.radius + 8) {
            const ux = dx / dist;
            const uy = dy / dist;
            const tipX = tgt.x - ux * (targetNode.radius + 2.5);
            const tipY = tgt.y - uy * (targetNode.radius + 2.5);
            const headLen = 5.2 / Math.sqrt(cam.zoom);
            const angle = Math.atan2(uy, ux);
            ctx.beginPath();
            ctx.moveTo(tipX, tipY);
            ctx.lineTo(
              tipX - headLen * Math.cos(angle - Math.PI / 6),
              tipY - headLen * Math.sin(angle - Math.PI / 6),
            );
            ctx.lineTo(
              tipX - headLen * Math.cos(angle + Math.PI / 6),
              tipY - headLen * Math.sin(angle + Math.PI / 6),
            );
            ctx.closePath();
            ctx.fillStyle = strokeColor;
            ctx.fill();
          }
        }

        // Animated traveling signal particle along active cascade edges AND subtle ambient causal flow
        if (!reducedMotion && (edge.active || (!edge.synthetic && (isNeighborEdge || (!staticGraph && focusId === null))))) {
          const speed = edge.active ? 0.55 : 0.22;
          const phase = ((timeSec * speed + eIdx * 0.27) % 1 + 1) % 1;
          const px = src.x + (tgt.x - src.x) * phase;
          const py = src.y + (tgt.y - src.y) * phase;
          const dotR = (edge.active ? 2.8 : 1.7) / Math.sqrt(cam.zoom);
          ctx.beginPath();
          ctx.arc(px, py, dotR, 0, Math.PI * 2);
          ctx.fillStyle = edge.active
            ? "#60a5fa"
            : isNeighborEdge
              ? "rgba(244, 244, 245, 0.72)"
              : "rgba(244, 244, 245, 0.34)";
          ctx.fill();
        }
      }
      if (edgePaths) {
        for (const batch of edgePaths.values()) {
          ctx.strokeStyle = batch.color;
          ctx.lineWidth = batch.width;
          ctx.stroke(batch.path);
        }
      }
      markGraphTiming("draw:edges-ready");

      // 2. Draw nodes with smooth per-node focus blend (zero jarring 1-frame snap)
      const blendMap = focusBlendRef.current;
      let focusBlendSettling = false;
      for (const node of visibleNodes) {
        const position = lastPositions.get(node.id) ?? node;
        const isFocused = node.id === focusId;
        const isNeighbor = neighborIds.has(node.id);
        const isCascade = node.highlighted;

        const targetBlend = isFocused ? 1 : 0;
        const prevBlend = blendMap.get(node.id) ?? 0;
        const focusBlend = reducedMotion
          ? targetBlend
          : prevBlend + (targetBlend - prevBlend) * 0.18;
        if (focusBlend >= 0.01) blendMap.set(node.id, focusBlend);
        else blendMap.delete(node.id);
        if (Math.abs(targetBlend - focusBlend) > 0.01) {
          focusBlendSettling = true;
        }

        const isolatedSet = isolatedHighlightIdsRef.current;
        let alpha = node.kind === "hub" ? 0.96 : 0.88;
        if (isolatedSet && !isolatedSet.has(node.id)) {
          alpha = 0.08;
        } else if (focusId !== null && !isNeighbor && !isCascade) {
          alpha = 0.14;
        } else if (node.dim && !isFocused && !isNeighbor) {
          alpha = 0.18;
        }

        const baseHex = isCascade
          ? "#3b82f6"
          : OBSIDIAN_GROUP_COLOR[node.kind];

        const birthTs = birthFlashRef.current.get(node.id);
        const birthElapsed = birthTs === undefined ? NEW_NODE_INDICATOR_MS : Math.max(0, timeMs - birthTs);
        if (birthTs !== undefined && birthElapsed >= NEW_NODE_INDICATOR_MS) {
          birthFlashRef.current.delete(node.id);
        }
        const flashWeight = !reducedMotion && birthTs !== undefined && birthElapsed < NEW_NODE_INDICATOR_MS
          ? Math.pow(1 - birthElapsed / NEW_NODE_INDICATOR_MS, 1.35)
          : 0;

        let spawnProgress = 1;
        if (!reducedMotion) {
          const nodeSpawnTs = spawnTimesRef.current.get(node.id);
          if (nodeSpawnTs !== undefined) {
            spawnProgress = Math.max(0, Math.min(1, (timeMs - nodeSpawnTs) / 650));
          } else if (entranceStartedAtRef.current > 0) {
            const stagger = ((node.driftPhase ?? 0) / (Math.PI * 2)) * 220;
            spawnProgress = Math.max(0, Math.min(1, (timeMs - entranceStartedAtRef.current - stagger) / 620));
          }
        }
        const invSpawn = 1 - spawnProgress;
        const popScale = spawnProgress >= 1 ? 1 : 1 - invSpawn * invSpawn * (2.2 * invSpawn - 1.2) * 0.85;
        const fadeAlpha = spawnProgress >= 1 ? 1 : 1 - invSpawn * invSpawn * invSpawn;
        if (!reducedMotion && spawnProgress >= 1 && focusId === null && !node.dim) {
          alpha *= 0.88 + 0.12 * Math.sin(timeSec * 1.15 + (node.driftPhase ?? 0) * 2.0);
        }
        alpha *= fadeAlpha;
        if (flashWeight > 0) {
          alpha = Math.max(alpha, (0.94 * flashWeight + alpha * (1 - flashWeight)) * fadeAlpha);
        }
        if (alpha <= 0.01) continue;

        // Ensure unselected nodes stay clearly legible across zoomed-out overviews
        // (never invisible until selected)
        const minLegibleWorldR = Math.min(8.5, 2.25 / Math.max(0.25, cam.zoom));
        const radius = staticGraph && !isFocused && !isCascade && node.kind !== "hub"
          ? Math.max(minLegibleWorldR, Math.min(node.radius, 4.8 / Math.sqrt(cam.zoom)))
          : Math.max(minLegibleWorldR, node.radius);
        const drawR = radius * (1 + focusBlend * 0.22 + flashWeight * 0.35) * popScale;
        const nodeFillRgba = mixHexToRgba(baseHex, NEW_NODE_ACCENT, flashWeight, alpha);

        if (flashWeight > 0) {
          const progress = birthElapsed / NEW_NODE_INDICATOR_MS;
          ctx.beginPath();
          ctx.arc(position.x, position.y, drawR + 3.5 + progress * 11, 0, Math.PI * 2);
          ctx.strokeStyle = hexToRgba(NEW_NODE_HALO, (1 - progress) * 0.52);
          ctx.lineWidth = (1.1 + flashWeight * 0.5) / cam.zoom;
          ctx.stroke();
        }

        // Crisp outer hairline ring on hubs, focused, or cascade nodes
        if (
          focusBlend > 0.04 ||
          isCascade ||
          node.kind === "hub"
        ) {
          const ringPad = (node.id === "hub:core" ? 4.8 : 3.2) + focusBlend * 2;
          ctx.beginPath();
          ctx.arc(position.x, position.y, drawR + ringPad, 0, Math.PI * 2);
          ctx.strokeStyle = hexToRgba(
            focusBlend > 0.4 ? "#f4f4f5" : baseHex,
            Math.max(
              focusBlend * 0.68,
              node.kind === "hub" ? alpha * 0.28 : alpha * 0.22,
            ),
          );
          ctx.lineWidth = (0.85 + focusBlend * 0.35) / cam.zoom;
          ctx.stroke();
        }

        if (node.kind === "skill") {
          // Rotated diamond matching TreeNav's diamond marker
          const d = drawR * 1.12;
          ctx.beginPath();
          ctx.moveTo(position.x, position.y - d);
          ctx.lineTo(position.x + d, position.y);
          ctx.lineTo(position.x, position.y + d);
          ctx.lineTo(position.x - d, position.y);
          ctx.closePath();
          ctx.fillStyle = nodeFillRgba;
          ctx.fill();
          ctx.strokeStyle = "rgba(9, 9, 11, 0.9)";
          ctx.lineWidth = 1 / cam.zoom;
          ctx.stroke();
        } else if (node.kind === "dream") {
          // Hollow monochrome ring dot
          ctx.beginPath();
          ctx.arc(position.x, position.y, drawR, 0, Math.PI * 2);
          ctx.fillStyle = flashWeight > 0.15 ? mixHexToRgba(canvasBg, NEW_NODE_ACCENT, flashWeight * 0.45, alpha) : canvasBg;
          ctx.fill();
          ctx.strokeStyle = nodeFillRgba;
          ctx.lineWidth = 1.45 / cam.zoom;
          ctx.stroke();
        } else {
          // Crisp point-cloud circle (Hub / Rule / Causal)
          ctx.beginPath();
          ctx.arc(position.x, position.y, drawR, 0, Math.PI * 2);
          ctx.fillStyle = nodeFillRgba;
          ctx.fill();
          ctx.strokeStyle = "rgba(9, 9, 11, 0.88)";
          ctx.lineWidth = 1 / cam.zoom;
          ctx.stroke();
        }
      }
      markGraphTiming("draw:nodes-ready");

      // 3. Draw zoom-adaptive & hover-focused labels (Obsidian typography rhythm)
      const fontSize = Math.max(9, Math.min(12.5, 11 / Math.sqrt(cam.zoom)));
      ctx.font = `400 ${fontSize}px "IBM Plex Mono", ui-monospace, monospace`;
      ctx.textAlign = "center";
      ctx.textBaseline = "top";

      for (const node of visibleNodes) {
        const position = lastPositions.get(node.id) ?? node;
        const isFocused = node.id === focusId;
        const isNeighbor = neighborIds.has(node.id);
        const shouldDrawLabel =
          isFocused ||
          node.highlighted ||
          (focusId !== null && isNeighbor && neighborIds.size <= 12) ||
          (focusId === null && node.kind === "hub") ||
          showAllLabelsRef.current ||
          (focusId === null && cam.zoom >= 1.35);

        if (!shouldDrawLabel) continue;

        const labelAlpha = isFocused
          ? 0.98
          : node.highlighted
            ? 0.94
            : isNeighbor
              ? 0.85
              : node.kind === "hub"
                ? 0.72
                : Math.min(0.75, Math.max(0.25, (cam.zoom - 1.1) * 1.1));

        if (focusId !== null && !isNeighbor && !node.highlighted) continue;

        const text = truncateLabel(node.label, isFocused ? 40 : 24);
        const yOffset = position.y + node.radius + 5 / Math.sqrt(cam.zoom);

        if (isFocused) {
          const metrics = ctx.measureText(text);
          const padX = 5 / Math.sqrt(cam.zoom);
          const padY = 2.5 / Math.sqrt(cam.zoom);
          ctx.fillStyle = isLightCanvas ? "rgba(251, 250, 246, 0.94)" : "rgba(18, 19, 24, 0.92)";
          ctx.fillRect(
            position.x - metrics.width / 2 - padX,
            yOffset - padY,
            metrics.width + padX * 2,
            fontSize + padY * 2,
          );
          ctx.strokeStyle = isLightCanvas ? "rgba(24, 24, 27, 0.16)" : "rgba(255, 255, 255, 0.14)";
          ctx.lineWidth = 0.8 / cam.zoom;
          ctx.strokeRect(
            position.x - metrics.width / 2 - padX,
            yOffset - padY,
            metrics.width + padX * 2,
            fontSize + padY * 2,
          );
        }

        ctx.fillStyle = isLightCanvas
          ? `rgba(24, 24, 27, ${labelAlpha})`
          : `rgba(242, 241, 237, ${labelAlpha})`;
        ctx.fillText(text, position.x, yOffset);
      }

      markGraphTiming("draw:labels-ready");
      ctx.restore();
      markGraphTiming("draw:end");
      frameCost = frameCost * 0.8 + (performance.now() - drawStartedAt) * 0.2;

      const animatingEntrance = !reducedMotion && timeMs < activeFlashUntilRef.current;
      if (cameraSettling || focusBlendSettling || reactionSettling || forceSettling || animatingEntrance
        || (!reducedMotion && !staticGraph && simNodes.length > 0)) {
        scheduleDraw();
      } else if (!reducedMotion && visibleNodes.length > 0) {
        if (frameCost <= 12) {
          scheduleDraw();
        } else {
          const interval = Math.max(16, Math.min(60, Math.ceil(frameCost * 2.2)));
          idleTimer = window.setTimeout(scheduleDraw, interval);
        }
      }
    };

    scheduleDraw();

    return () => {
      disposed = true;
      if (renderGraphRef.current === scheduleDraw) {
        renderGraphRef.current = null;
      }
      observer.disconnect();
      visibilityObserver?.disconnect();
      if (idleTimer !== null) window.clearTimeout(idleTimer);
      document.removeEventListener("visibilitychange", onVisibilityChange);
      if (rafId !== null) {
        window.cancelAnimationFrame(rafId);
      }
    };
  }, [reducedMotion, adaptiveLayout, built]);
  React.useEffect(() => {
    renderGraphRef.current?.();
  }, [selectedNodeId, showArrows, showAllLabels, forces, hoveredLabel]);

  // Helper: convert client coordinates to world coordinates
  const screenToWorld = React.useCallback((clientX: number, clientY: number) => {
    const canvas = canvasRef.current;
    if (!canvas) return { x: 0, y: 0 };
    const rect = canvas.getBoundingClientRect();
    const sx = clientX - rect.left;
    const sy = clientY - rect.top;
    const cam = cameraRef.current;
    return {
      x: (sx - rect.width / 2 - cam.x) / cam.zoom,
      y: (sy - rect.height / 2 - cam.y) / cam.zoom,
    };
  }, []);

  const hitTestNode = React.useCallback(
    (worldX: number, worldY: number): ObsidianSimNode | null => {
      const simNodes = simNodesRef.current;
      const cam = cameraRef.current;
      const hitPadding = 7 / cam.zoom;
      let best: ObsidianSimNode | null = null;
      let bestDistSq = Infinity;
      let candidates: Iterable<ObsidianSimNode> = simNodes;
      const spatialIndex = spatialIndexRef.current;
      if (adaptiveLayout && spatialIndex.size > 0) {
        const centerX = Math.floor(worldX / SPATIAL_CELL_SIZE);
        const centerY = Math.floor(worldY / SPATIAL_CELL_SIZE);
        const cells: ObsidianSimNode[] = [];
        for (let x = centerX - 1; x <= centerX + 1; x += 1) {
          for (let y = centerY - 1; y <= centerY + 1; y += 1) {
            cells.push(...(spatialIndex.get(`${x}:${y}`) ?? []));
          }
        }
        candidates = cells;
      }
      for (const node of candidates) {
        if (adaptiveLayout && renderedNodeIdsRef.current && !renderedNodeIdsRef.current.has(node.id)) continue;
        const position = renderedPositionsRef.current.get(node.id) ?? node;
        const dx = worldX - position.x;
        const dy = worldY - position.y;
        const dSq = dx * dx + dy * dy;
        const r = node.radius + hitPadding;
        if (dSq <= r * r && dSq < bestDistSq) {
          best = node;
          bestDistSq = dSq;
        }
      }
      return best;
    },
    [adaptiveLayout],
  );

  const handlePointerDown = (event: React.PointerEvent<HTMLCanvasElement>) => {
    const { x, y } = screenToWorld(event.clientX, event.clientY);
    const hit = hitTestNode(x, y);
    event.currentTarget.setPointerCapture(event.pointerId);

    if (hit) {
      dragTargetRef.current = { x, y };
      if (adaptiveLayout && !reducedMotion) {
        const prevLocal = localPhysicsRef.current;
        const nextLocal = new Map<string, LocalSpringNode>();
        const nodeById = simNodeByIdRef.current;
        const adjacency = adjacencyRef.current;
        const addLocal = (node: ObsidianSimNode, hop: 0 | 1 | 2): LocalSpringNode => {
          const existing = nextLocal.get(node.id);
          if (existing) {
            if (hop < existing.hop) existing.hop = hop;
            return existing;
          }
          const prior = prevLocal.get(node.id);
          const created: LocalSpringNode = prior
            ? { ...prior, node, hop }
            : { id: node.id, node, hop, ox: 0, oy: 0, vx: 0, vy: 0 };
          nextLocal.set(node.id, created);
          return created;
        };

        const headEntry = addLocal(hit, 0);
        const hop1List: LocalSpringNode[] = [];
        const directNeighbors = adjacency.get(hit.id) ?? [];
        for (let i = 0; i < Math.min(directNeighbors.length, 96); i += 1) {
          const n = nodeById.get(directNeighbors[i]);
          if (n && nextLocal.size < 180) {
            hop1List.push(addLocal(n, 1));
          }
        }
        // When grabbing a hub head, also pull its visible dandelion cluster spokes smoothly
        if (hit.kind === "hub" && hit.domainIndex !== undefined && nextLocal.size < 160) {
          for (const candidateId of renderedPositionsRef.current.keys()) {
            if (nextLocal.size >= 160) break;
            const n = nodeById.get(candidateId);
            if (n && n.id !== hit.id && n.domainIndex === hit.domainIndex && !nextLocal.has(n.id)) {
              hop1List.push(addLocal(n, 1));
            }
          }
        }
        for (let i = 0; i < hop1List.length && nextLocal.size < 180; i += 1) {
          const secondHop = adjacency.get(hop1List[i].id) ?? [];
          for (let j = 0; j < Math.min(secondHop.length, 24) && nextLocal.size < 180; j += 1) {
            const n = nodeById.get(secondHop[j]);
            if (n && !nextLocal.has(n.id)) addLocal(n, 2);
          }
        }

        const edgePairs = new Set<string>();
        const springs: LocalSpringEdge[] = [];
        const addSpring = (a: LocalSpringNode, b: LocalSpringNode) => {
          if (a.id === b.id) return;
          const key = a.id < b.id ? `${a.id}|${b.id}` : `${b.id}|${a.id}`;
          if (edgePairs.has(key)) return;
          edgePairs.add(key);
          springs.push({
            a,
            b,
            restLen: Math.hypot(a.node.x - b.node.x, a.node.y - b.node.y),
          });
        };
        const edgeAdj = edgeAdjacencyRef.current;
        for (const entry of nextLocal.values()) {
          if (entry.node.kind === "hub") continue;
          const incident = edgeAdj.get(entry.id) ?? [];
          for (let i = 0; i < incident.length; i += 1) {
            const e = incident[i];
            const otherId = e.sourceId === entry.id ? e.targetId : e.sourceId;
            const other = nextLocal.get(otherId);
            if (other) addSpring(entry, other);
          }
        }
        // Guarantee direct elastic tethers between dragged node and its 1-hop neighbors/cluster spokes
        for (let i = 0; i < hop1List.length; i += 1) {
          addSpring(headEntry, hop1List[i]);
        }

        localPhysicsRef.current = nextLocal;
        localEdgesRef.current = springs;
      }
      dragStateRef.current = {
        mode: "node",
        nodeId: hit.id,
        startScreenX: event.clientX,
        startScreenY: event.clientY,
        startCamX: cameraRef.current.x,
        startCamY: cameraRef.current.y,
        moved: false,
      };
      alphaRef.current = Math.max(alphaRef.current, 0.58);
    } else {
      dragStateRef.current = {
        mode: "pan",
        nodeId: null,
        startScreenX: event.clientX,
        startScreenY: event.clientY,
        startCamX: cameraRef.current.x,
        startCamY: cameraRef.current.y,
        moved: false,
      };
    }
    renderGraphRef.current?.();
  };

  const handlePointerMove = (event: React.PointerEvent<HTMLCanvasElement>) => {
    const drag = dragStateRef.current;
    const dxScreen = event.clientX - drag.startScreenX;
    const dyScreen = event.clientY - drag.startScreenY;
    if (Math.abs(dxScreen) > 4 || Math.abs(dyScreen) > 4) {
      drag.moved = true;
    }

    if (drag.mode === "node" && drag.nodeId) {
      const { x, y } = screenToWorld(event.clientX, event.clientY);
      dragTargetRef.current = { x, y };
      const target = simNodeByIdRef.current.get(drag.nodeId);
      if (target) {
        if (reducedMotion) {
          const oldX = target.x;
          const oldY = target.y;
          target.x = x;
          target.y = y;
          if (adaptiveLayout) {
            moveSpatialIndexNode(spatialIndexRef.current, target, oldX, oldY);
          }
          target.vx = 0;
          target.vy = 0;
        } else if (!adaptiveLayout) {
          alphaRef.current = Math.max(alphaRef.current, 0.58);
        }
      }
      renderGraphRef.current?.();
      return;
    }

    if (drag.mode === "pan") {
      cameraRef.current.x = drag.startCamX + dxScreen;
      cameraRef.current.y = drag.startCamY + dyScreen;
      targetCameraRef.current.x = cameraRef.current.x;
      targetCameraRef.current.y = cameraRef.current.y;
      renderGraphRef.current?.();
      return;
    }

    const { x, y } = screenToWorld(event.clientX, event.clientY);
    const hit = hitTestNode(x, y);
    const nextHover = hit?.id ?? null;
    if (hoveredIdRef.current !== nextHover) {
      hoveredIdRef.current = nextHover;
      setHoveredLabel(hit ? `${hit.kind} · ${hit.label}` : null);
      if (hit && canvasRef.current) {
        const rect = canvasRef.current.getBoundingClientRect();
        const sx = hit.x * cameraRef.current.zoom + cameraRef.current.x + rect.width / 2;
        const sy = hit.y * cameraRef.current.zoom + cameraRef.current.y + rect.height / 2;
        setHoveredTooltip({
          id: hit.id,
          label: hit.label,
          kind: hit.kind,
          sublabel: hit.sublabel,
          degree: hit.degree,
          x: Math.max(12, Math.min(rect.width - 230, sx + 14)),
          y: Math.max(52, Math.min(rect.height - 84, sy - 14)),
        });
      } else {
        setHoveredTooltip(null);
      }
      renderGraphRef.current?.();
    }
  };

  const handlePointerUp = (event: React.PointerEvent<HTMLCanvasElement>) => {
    const drag = dragStateRef.current;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }

    if (drag.mode === "node" && drag.nodeId && !drag.moved) {
      const clicked = simNodeByIdRef.current.get(drag.nodeId);
      if (clicked) {
        const sourceNode =
          clicked.sourceNode ??
          (clicked.sourceNodeIndex !== undefined
            ? sourceNodesRef.current[clicked.sourceNodeIndex] ?? null
            : null);
        if (sourceNode) {
          onSelectNodeRef.current(sourceNode);
        } else {
          // Synthetic hub clicked — create inspectable hub GraphNode3D
          onSelectNodeRef.current({
            id: clicked.id,
            kind: "hub",
            label: clicked.label,
            sublabel: `${clicked.degree} connected nodes`,
            position: [clicked.x, clicked.y, 0],
            highlighted: clicked.highlighted,
            dim: clicked.dim,
            raw: {
              label: clicked.label,
              connected: clicked.connectedLabels,
              degree: clicked.degree,
            },
          });
        }
      }
    }

    dragTargetRef.current = null;
    if (drag.mode === "node" && !adaptiveLayout && !reducedMotion) {
      alphaRef.current = Math.max(alphaRef.current, 0.45);
      writePersistedPositions(simNodesRef.current);
    }
    if (drag.mode === "pan") {
      writePersistedCamera(cameraRef.current);
    }
    dragStateRef.current = {
      mode: "none",
      nodeId: null,
      startScreenX: 0,
      startScreenY: 0,
      startCamX: cameraRef.current.x,
      startCamY: cameraRef.current.y,
      moved: false,
    };
    renderGraphRef.current?.();
  };

  const handleWheel = React.useCallback((event: WheelEvent) => {
    event.preventDefault();
    const canvas = canvasRef.current;
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    const mx = event.clientX - rect.left - rect.width / 2;
    const my = event.clientY - rect.top - rect.height / 2;

    const target = targetCameraRef.current;
    const factor = event.deltaY < 0 ? 1.14 : 0.87;
    const nextZoom = Math.max(0.35, Math.min(3.6, target.zoom * factor));
    const ratio = nextZoom / target.zoom;

    target.x = mx - (mx - target.x) * ratio;
    target.y = my - (my - target.y) * ratio;
    target.zoom = nextZoom;

    if (reducedMotion) {
      cameraRef.current = { ...target };
    }
    renderGraphRef.current?.();
  }, [reducedMotion]);

  React.useEffect(() => {
    const canvas = canvasRef.current;
    canvas?.addEventListener("wheel", handleWheel, { passive: false });
    return () => canvas?.removeEventListener("wheel", handleWheel);
  }, [handleWheel]);

  const handleDoubleClick = (event: React.MouseEvent<HTMLCanvasElement>) => {
    const { x, y } = screenToWorld(event.clientX, event.clientY);
    const hit = hitTestNode(x, y);
    if (hit) {
      const sourceNode =
        hit.sourceNode ??
        (hit.sourceNodeIndex !== undefined
          ? sourceNodesRef.current[hit.sourceNodeIndex] ?? null
          : null);
      if (sourceNode) {
        onSelectNodeRef.current(sourceNode);
      }
      setIsolatedDepth((prev) => (prev === 0 ? 1 : prev === 1 ? 2 : 0));
      return;
    }
    handleFitToScreen();
  };

  return (
    <div
      ref={containerRef}
      data-testid="obsidian-force-graph"
      data-graph-ready={String(!isBuildingGraph)}
      className={cn(
        "relative h-full w-full overflow-hidden bg-[var(--bg-base)] select-none",
        className,
      )}
    >
      <canvas
        ref={canvasRef}
        aria-label="Obsidian Force-Directed Knowledge Graph"
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerCancel={(event) => {
          dragStateRef.current.moved = true;
          handlePointerUp(event);
        }}
        onPointerLeave={() => {
          if (dragStateRef.current.mode === "none") {
            hoveredIdRef.current = null;
            setHoveredLabel(null);
            setHoveredTooltip(null);
            renderGraphRef.current?.();
          }
        }}
        onDoubleClick={handleDoubleClick}
        className={cn(
          "block h-full w-full",
          hoveredLabel ? "cursor-pointer" : "cursor-grab active:cursor-grabbing",
        )}
      />

      {/* Top-left authoritative graph statistics pill */}
      <div className="pointer-events-none absolute left-3 top-3 z-10 flex flex-wrap items-center gap-2">
        <span
          data-testid="graph-stats-counter"
          className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)]/92 px-2.5 py-1 font-mono-tabular text-xs text-[var(--text-secondary)]"
          title={`Total knowledge nodes: ${graphStats.totalNodes} | Visible: ${graphStats.visibleNodes} | Connections: ${graphStats.visibleConnections}/${graphStats.totalConnections} | Domains: ${graphStats.categoriesCount} | Isolated: ${graphStats.isolatedNodes}${datasetTotalNodes && datasetTotalNodes > graphStats.totalNodes ? ` | DB Total: ${datasetTotalNodes}` : ""}`}
        >
          {graphStats.visibleNodes === graphStats.totalNodes
            ? `${graphStats.totalNodes} nodes`
            : `${graphStats.visibleNodes}/${graphStats.totalNodes} nodes`}
          {" · "}
          {graphStats.visibleConnections === graphStats.totalConnections
            ? `${graphStats.totalConnections} links`
            : `${graphStats.visibleConnections}/${graphStats.totalConnections} links`}
          {" · "}
          {graphStats.categoriesCount} domains
          {graphStats.isolatedNodes > 0 ? ` · ${graphStats.isolatedNodes} isolated` : ""}
          {datasetTotalNodes && datasetTotalNodes > graphStats.totalNodes
            ? ` · ${datasetTotalNodes} in DB`
            : ""}
          {graphStats.selectedNodes > 0 ? ` · ${graphStats.selectedNodes} selected` : ""}
          {activeFilterLabel && activeFilterLabel !== "all" ? ` · ${activeFilterLabel}` : ""}
        </span>
        {isolatedDepth > 0 && selectedNodeId && (
          <button
            type="button"
            onClick={() => setIsolatedDepth(0)}
            className="pointer-events-auto inline-flex items-center gap-1 rounded-lg border border-[var(--accent-signal)]/45 bg-[var(--accent-muted)] px-2 py-1 font-mono text-[11px] text-[var(--text-primary)]"
          >
            <span>{isolatedDepth}-hop isolated</span>
            <X className="size-3" />
          </button>
        )}
        {isBuildingGraph && (
          <span className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)]/92 px-2.5 py-1 font-mono text-xs text-[var(--text-secondary)]">
            Indexing graph…
          </span>
        )}
      </div>

      {/* Contextual floating node tooltip */}
      {hoveredTooltip && (
        <div
          role="tooltip"
          style={{ left: hoveredTooltip.x, top: hoveredTooltip.y }}
          className="pointer-events-none absolute z-30 w-[216px] rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)]/95 px-2.5 py-2 shadow-lg backdrop-blur-sm"
        >
          <div className="flex items-center justify-between gap-2 text-[10px] uppercase tracking-wider text-[#60a5fa]">
            <span>{hoveredTooltip.kind}</span>
            <span className="font-mono-tabular text-[var(--text-secondary)]">{hoveredTooltip.degree} links</span>
          </div>
          <div className="mt-0.5 truncate text-xs font-medium text-[var(--text-primary)]">
            {hoveredTooltip.label}
          </div>
          {hoveredTooltip.sublabel && (
            <div className="mt-0.5 truncate text-[11px] text-[var(--text-muted)]">
              {hoveredTooltip.sublabel}
            </div>
          )}
        </div>
      )}

      {/* Top-right Obsidian-style floating control bar & drawer */}
      <div className="absolute right-3 top-3 z-20 flex flex-col items-end gap-2">
        <div className="flex items-center gap-1.5">
          {canSwitchTo3D && onSwitchTo3D && (
            <button
              type="button"
              onClick={onSwitchTo3D}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)]/92 px-2.5 text-xs font-medium text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
            >
              <Compass className="size-3.5" strokeWidth={1.5} />
              <span>3D Orbit</span>
            </button>
          )}
          <button
            type="button"
            onClick={() => setIsPaused((p) => !p)}
            aria-label={isPaused ? "Resume simulation" : "Pause simulation"}
            title={isPaused ? "Resume simulation" : "Pause simulation"}
            className="inline-flex size-8 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)]/92 text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
          >
            {isPaused ? <Play className="size-3.5" strokeWidth={1.5} /> : <Pause className="size-3.5" strokeWidth={1.5} />}
          </button>
          <button
            type="button"
            onClick={() => handleZoomStep(1.22)}
            aria-label="Zoom in"
            title="Zoom in"
            className="hidden size-8 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)]/92 text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)] sm:inline-flex"
          >
            <ZoomIn className="size-3.5" strokeWidth={1.5} />
          </button>
          <button
            type="button"
            onClick={() => handleZoomStep(0.82)}
            aria-label="Zoom out"
            title="Zoom out"
            className="hidden size-8 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)]/92 text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)] sm:inline-flex"
          >
            <ZoomOut className="size-3.5" strokeWidth={1.5} />
          </button>
          <button
            type="button"
            onClick={handleFitToScreen}
            aria-label="Fit graph to screen"
            title="Fit graph to screen"
            className="inline-flex size-8 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)]/92 text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
          >
            <Maximize2 className="size-3.5" strokeWidth={1.5} />
          </button>
          <button
            type="button"
            onClick={handleResetLayout}
            aria-label="Reset layout"
            title="Reset organic layout"
            className="inline-flex size-8 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)]/92 text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
          >
            <RotateCcw className="size-3.5" strokeWidth={1.5} />
          </button>
          {selectedNodeId && (
            <button
              type="button"
              onClick={() => setIsolatedDepth((prev) => (prev === 0 ? 1 : prev === 1 ? 2 : 0))}
              aria-label="Isolate neighborhood"
              title="Toggle 1-hop / 2-hop neighborhood isolation"
              className={cn(
                "inline-flex size-8 items-center justify-center rounded-lg border transition-colors duration-150",
                isolatedDepth > 0
                  ? "border-[var(--accent-signal)] bg-[var(--accent-muted)] text-[var(--text-primary)]"
                  : "border-[var(--border-subtle)] bg-[var(--surface-1)]/92 text-[var(--text-secondary)] hover:border-[var(--border-default)] hover:text-[var(--text-primary)]",
              )}
            >
              <Crosshair className="size-3.5" strokeWidth={1.5} />
            </button>
          )}
          <button
            type="button"
            onClick={() => setControlsOpen((prev) => !prev)}
            aria-label="Toggle graph controls"
            aria-expanded={controlsOpen}
            className={cn(
              "inline-flex h-8 items-center gap-1.5 rounded-lg border px-2.5 text-xs font-medium transition-colors duration-150",
              controlsOpen
                ? "border-[var(--border-default)] bg-[var(--surface-2)] text-[var(--text-primary)]"
                : "border-[var(--border-subtle)] bg-[var(--surface-1)]/92 text-[var(--text-secondary)] hover:border-[var(--border-default)] hover:text-[var(--text-primary)]",
            )}
          >
            {controlsOpen ? (
              <X className="size-3.5" strokeWidth={1.5} />
            ) : (
              <SlidersHorizontal className="size-3.5" strokeWidth={1.5} />
            )}
            <span>Controls</span>
          </button>
        </div>

        {controlsOpen && (
          <aside
            aria-label="Graph display and force settings"
            className="w-[236px] rounded border border-[var(--border-subtle)] bg-[var(--surface-1)]/95 p-3 text-xs text-[var(--text-primary)]"
          >
            {/* Filters */}
            <div className="space-y-1.5 border-b border-[var(--border-subtle)] pb-2.5">
              <div className="text-[11px] font-medium text-[var(--text-muted)]">
                Filters
              </div>
              {[
                {
                  label: "Domain hubs",
                  checked: showHubs,
                  onChange: setShowHubs,
                },
                {
                  label: "Semantic bridges",
                  checked: showCrossLinks,
                  onChange: setShowCrossLinks,
                },
                {
                  label: "Causal arrows",
                  checked: showArrows,
                  onChange: setShowArrows,
                },
                {
                  label: "Always show labels",
                  checked: showAllLabels,
                  onChange: setShowAllLabels,
                },
              ].map((toggle) => (
                <label
                  key={toggle.label}
                  className="flex cursor-pointer items-center justify-between py-0.5 text-[11px] text-[var(--text-primary)]"
                >
                  <span>{toggle.label}</span>
                  <input
                    type="checkbox"
                    checked={toggle.checked}
                    onChange={(e) => toggle.onChange(e.target.checked)}
                    className="size-3.5 accent-[#2b7fff]"
                  />
                </label>
              ))}
            </div>

            <label className="flex items-center justify-between border-b border-[var(--border-subtle)] py-2 text-[11px] text-[var(--text-primary)]">
              <span>Motion</span>
              <select
                className="rounded bg-[#18181b] px-1.5 py-1"
                value={motion}
                onChange={(event) => {
                  const value = event.target.value as MotionPreference;
                  setMotion(value);
                  try { localStorage.setItem("aoi.graph.motion", value); } catch { /* Optional preference. */ }
                }}
              >
                <option value="adaptive">Adaptive</option>
                <option value="full">Full motion</option>
                <option value="static">Static</option>
              </select>
            </label>
            {(adaptiveLayout || reducedMotion) && (
              <p className="py-2 text-[10px] leading-relaxed text-[var(--text-muted)]">
                {reducedMotion ? "Motion and force adjustments are paused." : "Large graphs use local motion. Forces adjust cluster spacing and settling."}
              </p>
            )}

            {/* Groups (Obsidian color-key pills) */}
            <div className="space-y-1 border-b border-[var(--border-subtle)] py-2.5">
              <div className="mb-1 text-[11px] font-medium text-[var(--text-muted)]">
                Groups
              </div>
              {OBSIDIAN_GROUP_META.map((group) => {
                const active = visibleGroups[group.kind];
                return (
                  <button
                    key={group.kind}
                    type="button"
                    onClick={() => toggleGroup(group.kind)}
                    aria-pressed={active}
                    className={cn(
                      "flex w-full items-center justify-between rounded px-2 py-1 text-left text-[11px] transition-colors duration-150",
                      active
                        ? "bg-[var(--surface-2)]/75 text-[var(--text-primary)] hover:bg-white/[0.07]"
                        : "text-[#52525b] hover:bg-[var(--surface-2)]/60 hover:text-[var(--text-muted)]",
                    )}
                  >
                    <span className="flex items-center gap-2">
                      <span
                        aria-hidden
                        className="inline-flex size-3 items-center justify-center"
                        style={{ opacity: active ? 1 : 0.3 }}
                      >
                        {group.glyph === "diamond" ? (
                          <span
                            className="inline-block size-1.5 rotate-45"
                            style={{ backgroundColor: group.color }}
                          />
                        ) : group.glyph === "hollow" ? (
                          <span
                            className="inline-block size-2 rounded-full border"
                            style={{ borderColor: group.color }}
                          />
                        ) : group.glyph === "hub" ? (
                          <span className="inline-flex size-2.5 items-center justify-center rounded-full border border-white/40">
                            <span
                              className="inline-block size-1.5 rounded-full"
                              style={{ backgroundColor: group.color }}
                            />
                          </span>
                        ) : group.glyph === "ring-dot" ? (
                          <span className="inline-flex size-2.5 items-center justify-center rounded-full border border-white/25">
                            <span
                              className="inline-block size-1 rounded-full"
                              style={{ backgroundColor: group.color }}
                            />
                          </span>
                        ) : (
                          <span
                            className="inline-block size-1.5 rounded-full"
                            style={{ backgroundColor: group.color }}
                          />
                        )}
                      </span>
                      <span>{group.label}</span>
                    </span>
                    <span className="font-mono-tabular text-[10px] text-[var(--text-muted)]">
                      {groupCounts[group.kind]}
                    </span>
                  </button>
                );
              })}
            </div>

            {/* Physics sliders gated strictly to DEV diagnostics — production uses automatic adaptive physics */}
            {import.meta.env.DEV && (
            <div className="space-y-2 pt-2.5">
              <div className="text-[11px] font-medium text-[var(--text-muted)]">
                Dev Forces
              </div>
              <label className="block space-y-1">
                <div className="flex justify-between font-mono-tabular text-[10px] text-[var(--text-muted)]">
                  <span>Center force</span>
                  <span>{forces.centerForce.toFixed(3)}</span>
                </div>
                <input
                  type="range"
                  disabled={reducedMotion}
                  min={0.005}
                  max={0.08}
                  step={0.005}
                  value={forces.centerForce}
                  onChange={(e) =>
                    setForces((prev) => ({
                      ...prev,
                      centerForce: parseFloat(e.target.value),
                    }))
                  }
                  className="h-1 w-full cursor-pointer accent-[#ededec] disabled:cursor-not-allowed disabled:opacity-40"
                />
              </label>
              <label className="block space-y-1">
                <div className="flex justify-between font-mono-tabular text-[10px] text-[var(--text-muted)]">
                  <span>Repel force</span>
                  <span>{Math.round(forces.repelForce)}</span>
                </div>
                <input
                  type="range"
                  disabled={reducedMotion}
                  min={1200}
                  max={12000}
                  step={400}
                  value={forces.repelForce}
                  onChange={(e) =>
                    setForces((prev) => ({
                      ...prev,
                      repelForce: parseFloat(e.target.value),
                    }))
                  }
                  className="h-1 w-full cursor-pointer accent-[#ededec] disabled:cursor-not-allowed disabled:opacity-40"
                />
              </label>
              <label className="block space-y-1">
                <div className="flex justify-between font-mono-tabular text-[10px] text-[var(--text-muted)]">
                  <span>Link distance</span>
                  <span>{Math.round(forces.linkDistance)}</span>
                </div>
                <input
                  type="range"
                  disabled={reducedMotion}
                  min={48}
                  max={150}
                  step={4}
                  value={forces.linkDistance}
                  onChange={(e) =>
                    setForces((prev) => ({
                      ...prev,
                      linkDistance: parseFloat(e.target.value),
                    }))
                  }
                  className="h-1 w-full cursor-pointer accent-[#ededec] disabled:cursor-not-allowed disabled:opacity-40"
                />
              </label>
            </div>
            )}
          </aside>
        )}
      </div>

      {/* Transient new-nodes arrival badge */}
      {recentNewCount > 0 && (
        <div className="pointer-events-none absolute top-3 left-1/2 z-20 -translate-x-1/2">
          <span className="inline-flex items-center gap-1.5 rounded-full border border-[#facc15]/40 bg-[var(--surface-1)]/92 px-3 py-1 font-mono text-[11px] font-medium text-[#fde047] shadow-lg">
            <span className="size-1.5 rounded-full bg-[#d9bf76]" />
            +{recentNewCount} new {recentNewCount === 1 ? "node" : "nodes"} added since last visit
          </span>
        </div>
      )}

      {/* Bottom subtle interaction hint */}
      <div className="pointer-events-none absolute bottom-3 left-3 z-10 hidden sm:block">
        <span className="rounded border border-[var(--border-subtle)] bg-[var(--surface-1)]/88 px-2 py-0.5 font-mono text-[10px] text-[#52525b]">
          Drag nodes · Scroll zoom · Click to inspect
        </span>
      </div>
    </div>
  );
}

export default ObsidianForceGraph;
