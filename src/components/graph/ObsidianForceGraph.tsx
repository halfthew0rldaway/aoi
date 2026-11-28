import * as React from "react";
import { Compass, RotateCcw, SlidersHorizontal, X } from "lucide-react";

import type { GraphEdge3D, GraphNode3D } from "@/components/graph/graph-layout";
import {
  buildObsidianGraph,
  DEFAULT_FORCE_PARAMS,
  OBSIDIAN_GROUP_COLOR,
  OBSIDIAN_GROUP_META,
  stepForceSimulation,
  type ForceParams,
  type ObsidianNodeKind,
  type ObsidianSimEdge,
  type ObsidianSimNode,
} from "@/components/graph/obsidian-graph";
import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import { cn } from "@/lib/utils";

export interface ObsidianForceGraphProps {
  nodes: GraphNode3D[];
  edges: GraphEdge3D[];
  selectedNodeId: string | null;
  onSelectNode: (node: GraphNode3D) => void;
  onSwitchTo3D?: () => void;
  canSwitchTo3D?: boolean;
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
const NEW_NODE_FLASH_HEX = "#facc15"; // Electric gold flash before morphing into native node color
const NEW_NODE_RING_HEX = "#38bdf8"; // Electric cyan synaptic shockwave ring
const NEW_NODE_FLASH_MS = 3800;

function hexToRgba(hex: string, alpha: number): string {
  const clean = hex.replace("#", "");
  const r = parseInt(clean.slice(0, 2), 16);
  const g = parseInt(clean.slice(2, 4), 16);
  const b = parseInt(clean.slice(4, 6), 16);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

function lerpHexColor(hexA: string, hexB: string, t: number): string {
  const clamped = Math.max(0, Math.min(1, t));
  const a = hexA.replace("#", "");
  const b = hexB.replace("#", "");
  const r1 = parseInt(a.slice(0, 2), 16);
  const g1 = parseInt(a.slice(2, 4), 16);
  const b1 = parseInt(a.slice(4, 6), 16);
  const r2 = parseInt(b.slice(0, 2), 16);
  const g2 = parseInt(b.slice(2, 4), 16);
  const b2 = parseInt(b.slice(4, 6), 16);
  const r = Math.round(r1 + (r2 - r1) * clamped);
  const g = Math.round(g1 + (g2 - g1) * clamped);
  const bl = Math.round(b1 + (b2 - b1) * clamped);
  return `#${r.toString(16).padStart(2, "0")}${g.toString(16).padStart(2, "0")}${bl.toString(16).padStart(2, "0")}`;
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
    const arr = Array.from(new Set(ids)).slice(-4000);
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
  className,
}: ObsidianForceGraphProps) {
  const reducedMotion = usePrefersReducedMotion();
  const containerRef = React.useRef<HTMLDivElement>(null);
  const canvasRef = React.useRef<HTMLCanvasElement>(null);

  const [controlsOpen, setControlsOpen] = React.useState(true);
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
  const [recentNewCount, setRecentNewCount] = React.useState<number>(0);

  // Build Obsidian topology while preserving existing node coordinates across minor updates
  const prevPositionsRef = React.useRef<Map<string, { x: number; y: number }>>(
    new Map(),
  );
  const spawnTimesRef = React.useRef<Map<string, number>>(new Map());
  const birthFlashRef = React.useRef<Map<string, number>>(new Map());
  const simNodesRef = React.useRef<ObsidianSimNode[]>([]);
  const simEdgesRef = React.useRef<ObsidianSimEdge[]>([]);
  const alphaRef = React.useRef(1);
  const forcesRef = React.useRef(forces);
  const cameraRef = React.useRef<CameraState>({ x: 0, y: 0, zoom: 1 });
  const targetCameraRef = React.useRef<CameraState>({ x: 0, y: 0, zoom: 1 });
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
    selectedIdRef.current = selectedNodeId;
  }, [selectedNodeId]);

  React.useLayoutEffect(() => {
    showArrowsRef.current = showArrows;
    showAllLabelsRef.current = showAllLabels;
    onSelectNodeRef.current = onSelectNode;
  }, [showArrows, showAllLabels, onSelectNode]);

  const built = React.useMemo(
    () =>
      buildObsidianGraph(nodes, edges, {
        showHubs,
        showCrossLinks,
        visibleGroups,
      }),
    [nodes, edges, showHubs, showCrossLinks, visibleGroups],
  );

  // Counts per group for the Obsidian legend drawer
  const groupCounts = React.useMemo(() => {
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
  }, [built.nodes]);

  // Seed simulation nodes, detect genuinely new nodes vs last-seen snapshot, and trigger staggered flash-in
  React.useEffect(() => {
    const prev = prevPositionsRef.current;
    const nowPerf = typeof performance !== "undefined" ? performance.now() : Date.now();

    const realNodeIds = built.nodes
      .filter((n) => n.kind !== "hub")
      .map((n) => n.id);
    if (realNodeIds.length > 0) {
      const persistedSeen = readSeenNodeIds();
      if (persistedSeen === null) {
        // First-ever visit: baseline existing nodes silently so only future additions flash
        writeSeenNodeIds(realNodeIds);
      } else {
        const newlyArrived = realNodeIds.filter((id) => !persistedSeen.has(id));
        if (newlyArrived.length > 0) {
          newlyArrived.forEach((id, idx) => {
            const staggerMs = Math.min(idx, 16) * 95;
            birthFlashRef.current.set(id, nowPerf + staggerMs);
          });
          for (const id of newlyArrived) {
            persistedSeen.add(id);
          }
          writeSeenNodeIds(persistedSeen);
          setRecentNewCount(newlyArrived.length);
        }
      }
    }

    const nextNodes = built.nodes.map((node) => {
      if (!spawnTimesRef.current.has(node.id)) {
        spawnTimesRef.current.set(node.id, nowPerf);
      }
      const existing = prev.get(node.id);
      return existing ? { ...node, x: existing.x, y: existing.y } : { ...node };
    });
    const nextEdges = built.edges.map((edge) => ({ ...edge }));

    // Light pre-settle so user sees nodes organically bloom and settle smoothly into place
    const warmTicks = prev.size === 0 ? 22 : 10;
    for (let i = 0; i < warmTicks; i += 1) {
      stepForceSimulation(nextNodes, nextEdges, forcesRef.current, 0.52, null);
    }

    simNodesRef.current = nextNodes;
    simEdgesRef.current = nextEdges;
    alphaRef.current = reducedMotion ? 0 : 0.88;
  }, [built, reducedMotion]);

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
    alphaRef.current = Math.max(alphaRef.current, 0.45);
  }, [reducedMotion]);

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
    let width = container.clientWidth || 840;
    let height = container.clientHeight || 520;
    let dpr = Math.min(window.devicePixelRatio || 1, 2);

    const resize = () => {
      width = container.clientWidth || 840;
      height = container.clientHeight || 520;
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.max(1, Math.floor(width * dpr));
      canvas.height = Math.max(1, Math.floor(height * dpr));
      canvas.style.width = `${width}px`;
      canvas.style.height = `${height}px`;
    };
    resize();

    const observer = new ResizeObserver(resize);
    observer.observe(container);

    const draw = (timeMs: number) => {
      const timeSec = timeMs * 0.001;
      const simNodes = simNodesRef.current;
      const simEdges = simEdgesRef.current;
      const cam = cameraRef.current;
      const targetCam = targetCameraRef.current;

      // Silky camera spring-lerp toward target zoom/pan
      if (!reducedMotion && dragStateRef.current.mode !== "pan") {
        const lerp = 0.14;
        cam.x += (targetCam.x - cam.x) * lerp;
        cam.y += (targetCam.y - cam.y) * lerp;
        cam.zoom += (targetCam.zoom - cam.zoom) * lerp;
      }

      const hoveredId = hoveredIdRef.current;
      const activeSelectedId = selectedIdRef.current;
      const pinnedId =
        dragStateRef.current.mode === "node"
          ? dragStateRef.current.nodeId
          : null;

      // Continuous living physics: settles rapidly then maintains calm harmonic buoyancy
      if (!reducedMotion) {
        const liveAlpha = Math.max(
          pinnedId !== null ? 0.38 : 0.045,
          alphaRef.current,
        );
        stepForceSimulation(
          simNodes,
          simEdges,
          forcesRef.current,
          liveAlpha,
          pinnedId,
          timeSec,
        );
        alphaRef.current = Math.max(0.045, alphaRef.current * 0.978);
      }

      // Persist coordinates for smooth topology updates
      const posMap = prevPositionsRef.current;
      for (const n of simNodes) {
        posMap.set(n.id, { x: n.x, y: n.y });
      }

      // Build 1-hop hover/selection neighborhood for Obsidian spotlight
      const focusId = hoveredId ?? activeSelectedId;
      const neighborIds = new Set<string>();
      const nodeById = new Map<string, ObsidianSimNode>();
      for (const n of simNodes) {
        nodeById.set(n.id, n);
      }
      if (focusId && nodeById.has(focusId)) {
        neighborIds.add(focusId);
        for (const e of simEdges) {
          if (e.sourceId === focusId) neighborIds.add(e.targetId);
          else if (e.targetId === focusId) neighborIds.add(e.sourceId);
        }
      }

      ctx.save();
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

      // Matte obsidian canvas ground
      ctx.fillStyle = "#09090b";
      ctx.fillRect(0, 0, width, height);

      // Subtle architectural radial vignette (no neon)
      const grad = ctx.createRadialGradient(
        width * 0.5,
        height * 0.5,
        20,
        width * 0.5,
        height * 0.5,
        Math.max(width, height) * 0.65,
      );
      grad.addColorStop(0, "rgba(255, 255, 255, 0.018)");
      grad.addColorStop(1, "rgba(0, 0, 0, 0.25)");
      ctx.fillStyle = grad;
      ctx.fillRect(0, 0, width, height);

      // Camera transform — open obsidian space (no enclosing circle cage)
      ctx.translate(width / 2 + cam.x, height / 2 + cam.y);
      ctx.scale(cam.zoom, cam.zoom);

      // 1. Draw edges (pure monochrome ThinkingOrb hairlines with ambient causal pulses)
      for (let eIdx = 0; eIdx < simEdges.length; eIdx += 1) {
        const edge = simEdges[eIdx];
        const src = nodeById.get(edge.sourceId);
        const tgt = nodeById.get(edge.targetId);
        if (!src || !tgt) continue;

        const isNeighborEdge =
          focusId !== null &&
          (edge.sourceId === focusId || edge.targetId === focusId);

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
          strokeColor = "rgba(244, 244, 245, 0.035)";
          lineWidth = 0.7 / cam.zoom;
        } else {
          strokeColor = edge.synthetic
            ? "rgba(244, 244, 245, 0.095)"
            : "rgba(244, 244, 245, 0.26)";
          lineWidth = (edge.synthetic ? 0.75 : 1.0) / cam.zoom;
        }

        ctx.beginPath();
        ctx.moveTo(src.x, src.y);
        ctx.lineTo(tgt.x, tgt.y);
        ctx.strokeStyle = strokeColor;
        ctx.lineWidth = lineWidth;
        ctx.stroke();

        // Directional micro-arrowhead for real causal edges
        if (showArrowsRef.current && !edge.synthetic) {
          const dx = tgt.x - src.x;
          const dy = tgt.y - src.y;
          const dist = Math.sqrt(dx * dx + dy * dy);
          if (dist > tgt.radius + 8) {
            const ux = dx / dist;
            const uy = dy / dist;
            const tipX = tgt.x - ux * (tgt.radius + 2.5);
            const tipY = tgt.y - uy * (tgt.radius + 2.5);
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
        if (!reducedMotion && (edge.active || (!edge.synthetic && (focusId === null || isNeighborEdge)))) {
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

      // 2. Draw nodes with smooth per-node focus blend (zero jarring 1-frame snap)
      const blendMap = focusBlendRef.current;
      for (const node of simNodes) {
        const isFocused = node.id === focusId;
        const isNeighbor = neighborIds.has(node.id);
        const isCascade = node.highlighted;

        const targetBlend = isFocused ? 1 : 0;
        const prevBlend = blendMap.get(node.id) ?? 0;
        const focusBlend = reducedMotion
          ? targetBlend
          : prevBlend + (targetBlend - prevBlend) * 0.18;
        blendMap.set(node.id, focusBlend);

        let alpha = node.kind === "hub" ? 0.96 : 0.88;
        if (focusId !== null && !isNeighbor && !isCascade) {
          alpha = 0.14;
        } else if (node.dim && !isFocused && !isNeighbor) {
          alpha = 0.18;
        }

        const baseHex = isCascade
          ? "#3b82f6"
          : OBSIDIAN_GROUP_COLOR[node.kind];

        // Newly discovered node: staggered elastic pop-in + twin synaptic shockwaves + color flash -> native color
        const birthTs = birthFlashRef.current.get(node.id);
        let drawHex = baseHex;
        let birthScale = 1;
        let flashIntensity = 0;

        if (birthTs !== undefined) {
          const birthElapsed = timeMs - birthTs;
          if (birthElapsed < 0) {
            // Waiting for stagger ignition slot
            birthScale = 0.18;
            drawHex = NEW_NODE_FLASH_HEX;
            flashIntensity = 0.4;
          } else if (birthElapsed >= NEW_NODE_FLASH_MS) {
            birthFlashRef.current.delete(node.id);
          } else {
            // 0..650ms elastic pop-in overshoot (0.15 -> 1.72 -> 1.0)
            if (!reducedMotion && birthElapsed < 650) {
              const p = birthElapsed / 650;
              const overshoot = 1 + Math.sin(p * Math.PI) * 0.72 * (1 - p * 0.35);
              birthScale = Math.max(0.15, (0.15 + 0.85 * Math.min(1, p * 2.2)) * overshoot);
            }
            // Hold vivid flash color for 900ms, then smoothstep-morph into native node color over remaining 2900ms
            const holdMs = reducedMotion ? 1100 : 900;
            const morphT =
              birthElapsed <= holdMs
                ? 0
                : Math.min(1, (birthElapsed - holdMs) / (NEW_NODE_FLASH_MS - holdMs));
            const smoothT = morphT * morphT * (3 - 2 * morphT);
            drawHex = lerpHexColor(NEW_NODE_FLASH_HEX, baseHex, smoothT);
            flashIntensity = 1 - smoothT;

            // Twin expanding synaptic shockwave rings during first 1.2s
            if (!reducedMotion && birthElapsed < 1200) {
              const ringP = birthElapsed / 1200;
              const easeRing = 1 - Math.pow(1 - ringP, 3);
              ctx.beginPath();
              ctx.arc(node.x, node.y, node.radius * birthScale + easeRing * 30, 0, Math.PI * 2);
              ctx.strokeStyle = hexToRgba(NEW_NODE_RING_HEX, (1 - ringP) * 0.82);
              ctx.lineWidth = (1.9 - ringP * 1.1) / cam.zoom;
              ctx.stroke();

              if (birthElapsed < 850) {
                const innerP = birthElapsed / 850;
                ctx.beginPath();
                ctx.arc(node.x, node.y, node.radius * birthScale + innerP * 16, 0, Math.PI * 2);
                ctx.strokeStyle = hexToRgba(NEW_NODE_FLASH_HEX, (1 - innerP) * 0.78);
                ctx.lineWidth = 1.4 / cam.zoom;
                ctx.stroke();
              }
            }
          }
        }

        // Smooth organic spawn scale + expanding halo when a new node enters the constellation
        const spawnTs = spawnTimesRef.current.get(node.id) ?? 0;
        const spawnElapsed = Math.max(0, timeMs - spawnTs);
        const spawnProgress =
          reducedMotion || spawnElapsed >= 950
            ? 1
            : Math.min(1, spawnElapsed / 950);
        const easeOut = 1 - Math.pow(1 - spawnProgress, 3);
        const drawR =
          node.radius *
          (1 + focusBlend * 0.22) *
          (birthTs !== undefined ? birthScale : 0.3 + 0.7 * easeOut);

        if (!reducedMotion && birthTs === undefined && spawnProgress < 1) {
          ctx.beginPath();
          ctx.arc(node.x, node.y, drawR + spawnProgress * 18, 0, Math.PI * 2);
          ctx.strokeStyle = hexToRgba("#3b82f6", (1 - spawnProgress) * 0.72);
          ctx.lineWidth = 1.5 / cam.zoom;
          ctx.stroke();
        }

        // Soft glowing aura while a newly arrived node is flashing before settling to native color
        if (flashIntensity > 0.04) {
          ctx.beginPath();
          ctx.arc(node.x, node.y, drawR + 4 + flashIntensity * 5, 0, Math.PI * 2);
          ctx.fillStyle = hexToRgba(NEW_NODE_FLASH_HEX, flashIntensity * 0.28);
          ctx.fill();
        }

        // Crisp outer hairline ring on hubs, focused, or cascade nodes
        if (
          focusBlend > 0.04 ||
          isCascade ||
          node.kind === "hub"
        ) {
          const ringPad = (node.id === "hub:core" ? 4.8 : 3.2) + focusBlend * 2;
          ctx.beginPath();
          ctx.arc(node.x, node.y, drawR + ringPad, 0, Math.PI * 2);
          ctx.strokeStyle = hexToRgba(
            focusBlend > 0.4 ? "#f4f4f5" : drawHex,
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
          ctx.moveTo(node.x, node.y - d);
          ctx.lineTo(node.x + d, node.y);
          ctx.lineTo(node.x, node.y + d);
          ctx.lineTo(node.x - d, node.y);
          ctx.closePath();
          ctx.fillStyle = hexToRgba(drawHex, alpha);
          ctx.fill();
          ctx.strokeStyle = "rgba(9, 9, 11, 0.9)";
          ctx.lineWidth = 1 / cam.zoom;
          ctx.stroke();
        } else if (node.kind === "dream") {
          // Hollow monochrome ring dot
          ctx.beginPath();
          ctx.arc(node.x, node.y, drawR, 0, Math.PI * 2);
          ctx.fillStyle = "#09090b";
          ctx.fill();
          ctx.strokeStyle = hexToRgba(drawHex, alpha);
          ctx.lineWidth = 1.45 / cam.zoom;
          ctx.stroke();
        } else {
          // Crisp point-cloud circle (Hub / Rule / Causal)
          ctx.beginPath();
          ctx.arc(node.x, node.y, drawR, 0, Math.PI * 2);
          ctx.fillStyle = hexToRgba(drawHex, alpha);
          ctx.fill();
          ctx.strokeStyle = "rgba(9, 9, 11, 0.88)";
          ctx.lineWidth = 1 / cam.zoom;
          ctx.stroke();
        }
      }

      // 3. Draw zoom-adaptive & hover-focused labels (Obsidian typography rhythm)
      const fontSize = Math.max(9, Math.min(12.5, 11 / Math.sqrt(cam.zoom)));
      ctx.font = `400 ${fontSize}px "IBM Plex Mono", ui-monospace, monospace`;
      ctx.textAlign = "center";
      ctx.textBaseline = "top";

      for (const node of simNodes) {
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
        const yOffset = node.y + node.radius + 5 / Math.sqrt(cam.zoom);

        if (isFocused) {
          const metrics = ctx.measureText(text);
          const padX = 5 / Math.sqrt(cam.zoom);
          const padY = 2.5 / Math.sqrt(cam.zoom);
          ctx.fillStyle = "rgba(14, 14, 18, 0.92)";
          ctx.fillRect(
            node.x - metrics.width / 2 - padX,
            yOffset - padY,
            metrics.width + padX * 2,
            fontSize + padY * 2,
          );
          ctx.strokeStyle = "rgba(255, 255, 255, 0.14)";
          ctx.lineWidth = 0.8 / cam.zoom;
          ctx.strokeRect(
            node.x - metrics.width / 2 - padX,
            yOffset - padY,
            metrics.width + padX * 2,
            fontSize + padY * 2,
          );
        }

        ctx.fillStyle = `rgba(237, 237, 236, ${labelAlpha})`;
        ctx.fillText(text, node.x, yOffset);
      }

      ctx.restore();

      if (!reducedMotion) {
        rafId = window.requestAnimationFrame(draw);
      }
    };

    if (reducedMotion) {
      draw(0);
    } else {
      rafId = window.requestAnimationFrame(draw);
    }

    return () => {
      observer.disconnect();
      if (rafId !== null) {
        window.cancelAnimationFrame(rafId);
      }
    };
  }, [reducedMotion, built]);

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
      for (const node of simNodes) {
        const dx = worldX - node.x;
        const dy = worldY - node.y;
        const dSq = dx * dx + dy * dy;
        const r = node.radius + hitPadding;
        if (dSq <= r * r && dSq < bestDistSq) {
          best = node;
          bestDistSq = dSq;
        }
      }
      return best;
    },
    [],
  );

  const handlePointerDown = (event: React.PointerEvent<HTMLCanvasElement>) => {
    const { x, y } = screenToWorld(event.clientX, event.clientY);
    const hit = hitTestNode(x, y);
    event.currentTarget.setPointerCapture(event.pointerId);

    if (hit) {
      dragStateRef.current = {
        mode: "node",
        nodeId: hit.id,
        startScreenX: event.clientX,
        startScreenY: event.clientY,
        startCamX: cameraRef.current.x,
        startCamY: cameraRef.current.y,
        moved: false,
      };
      alphaRef.current = Math.max(alphaRef.current, 0.45);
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
      const target = simNodesRef.current.find((n) => n.id === drag.nodeId);
      if (target) {
        target.x = x;
        target.y = y;
        target.vx = 0;
        target.vy = 0;
        alphaRef.current = Math.max(alphaRef.current, 0.35);
      }
      return;
    }

    if (drag.mode === "pan") {
      cameraRef.current.x = drag.startCamX + dxScreen;
      cameraRef.current.y = drag.startCamY + dyScreen;
      targetCameraRef.current.x = cameraRef.current.x;
      targetCameraRef.current.y = cameraRef.current.y;
      return;
    }

    const { x, y } = screenToWorld(event.clientX, event.clientY);
    const hit = hitTestNode(x, y);
    const nextHover = hit?.id ?? null;
    if (hoveredIdRef.current !== nextHover) {
      hoveredIdRef.current = nextHover;
      setHoveredLabel(hit ? `${hit.kind} · ${hit.label}` : null);
    }
  };

  const handlePointerUp = (event: React.PointerEvent<HTMLCanvasElement>) => {
    const drag = dragStateRef.current;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }

    if (drag.mode === "node" && drag.nodeId && !drag.moved) {
      const clicked = simNodesRef.current.find((n) => n.id === drag.nodeId);
      if (clicked) {
        if (clicked.sourceNode) {
          onSelectNodeRef.current(clicked.sourceNode);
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

    dragStateRef.current = {
      mode: "none",
      nodeId: null,
      startScreenX: 0,
      startScreenY: 0,
      startCamX: cameraRef.current.x,
      startCamY: cameraRef.current.y,
      moved: false,
    };
  };

  const handleWheel = (event: React.WheelEvent<HTMLCanvasElement>) => {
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
  };

  return (
    <div
      ref={containerRef}
      data-testid="obsidian-force-graph"
      className={cn(
        "relative h-full w-full overflow-hidden bg-[#09090b] select-none",
        className,
      )}
    >
      <canvas
        ref={canvasRef}
        aria-label="Obsidian Force-Directed Knowledge Graph"
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerLeave={() => {
          if (dragStateRef.current.mode === "none") {
            hoveredIdRef.current = null;
            setHoveredLabel(null);
          }
        }}
        onWheel={handleWheel}
        onDoubleClick={handleRecenter}
        className={cn(
          "block h-full w-full",
          hoveredLabel ? "cursor-pointer" : "cursor-grab active:cursor-grabbing",
        )}
      />

      {/* Top-left subtle instrument status & mode toggle */}
      <div className="pointer-events-none absolute left-3 top-3 z-10 flex items-center gap-2">
        <span className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)]/92 px-2.5 py-1 font-mono-tabular text-xs text-[var(--text-secondary)]">
          Force Graph · {built.nodes.length} nodes · {built.edges.length} links
        </span>
        {hoveredLabel && (
          <span className="hidden max-w-[300px] truncate rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)]/95 px-2.5 py-1 font-mono text-xs text-[var(--text-primary)] sm:inline-block">
            {hoveredLabel}
          </span>
        )}
      </div>

      {/* Top-right Obsidian-style floating control drawer */}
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
            onClick={handleRecenter}
            aria-label="Re-center graph"
            title="Re-center graph"
            className="inline-flex size-8 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)]/92 text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
          >
            <RotateCcw className="size-3.5" strokeWidth={1.5} />
          </button>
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
            className="w-[236px] rounded border border-white/[0.1] bg-[#0e0e12]/95 p-3 text-xs text-[#ededec]"
          >
            {/* Filters */}
            <div className="space-y-1.5 border-b border-white/[0.08] pb-2.5">
              <div className="text-[11px] font-medium text-[#8e8e93]">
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
                  className="flex cursor-pointer items-center justify-between py-0.5 text-[11px] text-[#ededec]"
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

            {/* Groups (Obsidian color-key pills) */}
            <div className="space-y-1 border-b border-white/[0.08] py-2.5">
              <div className="mb-1 text-[11px] font-medium text-[#8e8e93]">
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
                        ? "bg-white/[0.04] text-[#ededec] hover:bg-white/[0.07]"
                        : "text-[#52525b] hover:bg-white/[0.03] hover:text-[#8e8e93]",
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
                    <span className="font-mono-tabular text-[10px] text-[#8e8e93]">
                      {groupCounts[group.kind]}
                    </span>
                  </button>
                );
              })}
            </div>

            {/* Forces (Obsidian physics sliders) */}
            <div className="space-y-2 pt-2.5">
              <div className="text-[11px] font-medium text-[#8e8e93]">
                Forces
              </div>
              <label className="block space-y-1">
                <div className="flex justify-between font-mono-tabular text-[10px] text-[#8e8e93]">
                  <span>Center force</span>
                  <span>{forces.centerForce.toFixed(3)}</span>
                </div>
                <input
                  type="range"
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
                  className="h-1 w-full cursor-pointer accent-[#ededec]"
                />
              </label>
              <label className="block space-y-1">
                <div className="flex justify-between font-mono-tabular text-[10px] text-[#8e8e93]">
                  <span>Repel force</span>
                  <span>{Math.round(forces.repelForce)}</span>
                </div>
                <input
                  type="range"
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
                  className="h-1 w-full cursor-pointer accent-[#ededec]"
                />
              </label>
              <label className="block space-y-1">
                <div className="flex justify-between font-mono-tabular text-[10px] text-[#8e8e93]">
                  <span>Link distance</span>
                  <span>{Math.round(forces.linkDistance)}</span>
                </div>
                <input
                  type="range"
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
                  className="h-1 w-full cursor-pointer accent-[#ededec]"
                />
              </label>
            </div>
          </aside>
        )}
      </div>

      {/* Transient new-nodes arrival badge */}
      {recentNewCount > 0 && (
        <div className="pointer-events-none absolute top-3 left-1/2 z-20 -translate-x-1/2">
          <span className="inline-flex items-center gap-1.5 rounded-full border border-[#facc15]/40 bg-[#0e0e12]/92 px-3 py-1 font-mono text-[11px] font-medium text-[#fde047] shadow-lg">
            <span className="size-1.5 rounded-full bg-[#38bdf8] motion-safe:animate-ping" />
            +{recentNewCount} new {recentNewCount === 1 ? "node" : "nodes"} added since last visit
          </span>
        </div>
      )}

      {/* Bottom subtle interaction hint */}
      <div className="pointer-events-none absolute bottom-3 left-3 z-10 hidden sm:block">
        <span className="rounded border border-white/[0.08] bg-[#0e0e12]/88 px-2 py-0.5 font-mono text-[10px] text-[#52525b]">
          Drag nodes · Scroll zoom · Click to inspect
        </span>
      </div>
    </div>
  );
}

export default ObsidianForceGraph;
