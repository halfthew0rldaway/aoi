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

function hexToRgba(hex: string, alpha: number): string {
  const clean = hex.replace("#", "");
  const r = parseInt(clean.slice(0, 2), 16);
  const g = parseInt(clean.slice(2, 4), 16);
  const b = parseInt(clean.slice(4, 6), 16);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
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
  });
  const [forces, setForces] = React.useState<ForceParams>(DEFAULT_FORCE_PARAMS);
  const [hoveredLabel, setHoveredLabel] = React.useState<string | null>(null);

  // Build Obsidian topology while preserving existing node coordinates across minor updates
  const prevPositionsRef = React.useRef<Map<string, { x: number; y: number }>>(
    new Map(),
  );
  const simNodesRef = React.useRef<ObsidianSimNode[]>([]);
  const simEdgesRef = React.useRef<ObsidianSimEdge[]>([]);
  const alphaRef = React.useRef(1);
  const forcesRef = React.useRef(forces);
  const cameraRef = React.useRef<CameraState>({ x: 0, y: 0, zoom: 1 });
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
    };
    for (const n of built.nodes) {
      counts[n.kind] += 1;
    }
    return counts;
  }, [built.nodes]);

  // Seed simulation nodes, preserving coordinates for surviving nodes and pre-settling smoothly
  React.useEffect(() => {
    const prev = prevPositionsRef.current;
    const nextNodes = built.nodes.map((node) => {
      const existing = prev.get(node.id);
      return existing ? { ...node, x: existing.x, y: existing.y } : { ...node };
    });
    const nextEdges = built.edges.map((edge) => ({ ...edge }));

    // Warm-start settle ticks so graph opens already looking cohesive (like Obsidian)
    const warmTicks = prev.size === 0 ? 90 : 25;
    for (let i = 0; i < warmTicks; i += 1) {
      stepForceSimulation(nextNodes, nextEdges, forcesRef.current, 0.55, null);
    }

    simNodesRef.current = nextNodes;
    simEdgesRef.current = nextEdges;
    alphaRef.current = reducedMotion ? 0 : 0.45;
  }, [built, reducedMotion]);

  const handleRecenter = React.useCallback(() => {
    cameraRef.current = { x: 0, y: 0, zoom: 1 };
    alphaRef.current = Math.max(alphaRef.current, 0.35);
  }, []);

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
      const simNodes = simNodesRef.current;
      const simEdges = simEdgesRef.current;
      const cam = cameraRef.current;
      const hoveredId = hoveredIdRef.current;
      const activeSelectedId = selectedIdRef.current;
      const pinnedId =
        dragStateRef.current.mode === "node"
          ? dragStateRef.current.nodeId
          : null;

      if (!reducedMotion && (alphaRef.current > 0.008 || pinnedId !== null)) {
        stepForceSimulation(
          simNodes,
          simEdges,
          forcesRef.current,
          Math.max(alphaRef.current, pinnedId ? 0.35 : 0.008),
          pinnedId,
        );
        alphaRef.current = Math.max(0.006, alphaRef.current * 0.985);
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

      // Camera transform
      ctx.translate(width / 2 + cam.x, height / 2 + cam.y);
      ctx.scale(cam.zoom, cam.zoom);

      // Subtle ThinkingOrb-inspired monochrome orbital whisper ring around origin
      ctx.save();
      const orbitRadius = 158;
      ctx.beginPath();
      ctx.arc(0, 0, orbitRadius, 0, Math.PI * 2);
      ctx.strokeStyle = "rgba(237, 237, 236, 0.045)";
      ctx.lineWidth = 0.85 / cam.zoom;
      ctx.stroke();

      if (!reducedMotion) {
        const sweepStart = (timeMs * 0.00022) % (Math.PI * 2);
        ctx.beginPath();
        ctx.arc(0, 0, orbitRadius, sweepStart, sweepStart + Math.PI * 0.42);
        ctx.strokeStyle = "rgba(237, 237, 236, 0.14)";
        ctx.lineWidth = 1 / cam.zoom;
        ctx.stroke();
      }
      ctx.restore();

      // 1. Draw edges (pure monochrome ThinkingOrb hairlines)
      const pulsePhase = (timeMs * 0.00055) % 1;
      for (const edge of simEdges) {
        const src = nodeById.get(edge.sourceId);
        const tgt = nodeById.get(edge.targetId);
        if (!src || !tgt) continue;

        const isNeighborEdge =
          focusId !== null &&
          (edge.sourceId === focusId || edge.targetId === focusId);

        let strokeColor: string;
        let lineWidth: number;

        if (edge.active) {
          strokeColor = "rgba(43, 127, 255, 0.88)";
          lineWidth = 1.65 / cam.zoom;
        } else if (isNeighborEdge) {
          strokeColor = edge.synthetic
            ? "rgba(237, 237, 236, 0.44)"
            : "rgba(237, 237, 236, 0.72)";
          lineWidth = (edge.synthetic ? 1.05 : 1.35) / cam.zoom;
        } else if (focusId !== null) {
          strokeColor = "rgba(237, 237, 236, 0.035)";
          lineWidth = 0.7 / cam.zoom;
        } else {
          strokeColor = edge.synthetic
            ? "rgba(237, 237, 236, 0.095)"
            : "rgba(237, 237, 236, 0.24)";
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

        // Animated traveling signal particle along active domino edges (or subtle core spokes)
        if (edge.active && !reducedMotion) {
          const px = src.x + (tgt.x - src.x) * pulsePhase;
          const py = src.y + (tgt.y - src.y) * pulsePhase;
          ctx.beginPath();
          ctx.arc(px, py, 2.6 / Math.sqrt(cam.zoom), 0, Math.PI * 2);
          ctx.fillStyle = "#ededec";
          ctx.fill();
        }
      }

      // 2. Draw nodes (pure monochrome geometry matching ThinkingOrb & TreeNav)
      for (const node of simNodes) {
        const isFocused = node.id === focusId;
        const isNeighbor = neighborIds.has(node.id);
        const isCascade = node.highlighted;

        let alpha = node.kind === "hub" ? 0.96 : 0.88;
        if (focusId !== null && !isNeighbor && !isCascade) {
          alpha = 0.13;
        } else if (node.dim && !isFocused && !isNeighbor) {
          alpha = 0.18;
        }

        const baseHex = isCascade
          ? "#2b7fff"
          : OBSIDIAN_GROUP_COLOR[node.kind];
        const drawR = isFocused ? node.radius * 1.18 : node.radius;

        // Crisp outer hairline ring on hubs, causal nodes, focused, or cascade nodes (zero blur/glow)
        if (
          isFocused ||
          isCascade ||
          node.kind === "hub" ||
          node.kind === "causal"
        ) {
          const ringPad = node.id === "hub:core" ? 4.5 : 3;
          ctx.beginPath();
          ctx.arc(node.x, node.y, drawR + ringPad, 0, Math.PI * 2);
          ctx.strokeStyle = hexToRgba(
            isFocused ? "#ededec" : baseHex,
            isFocused ? 0.65 : node.kind === "hub" ? alpha * 0.34 : alpha * 0.24,
          );
          ctx.lineWidth = (isFocused ? 1.1 : 0.85) / cam.zoom;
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
          ctx.fillStyle = hexToRgba(baseHex, alpha);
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
          ctx.strokeStyle = hexToRgba(baseHex, alpha);
          ctx.lineWidth = 1.45 / cam.zoom;
          ctx.stroke();
        } else {
          // Crisp point-cloud circle (Hub / Rule / Causal)
          ctx.beginPath();
          ctx.arc(node.x, node.y, drawR, 0, Math.PI * 2);
          ctx.fillStyle = hexToRgba(baseHex, alpha);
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

    const cam = cameraRef.current;
    const factor = event.deltaY < 0 ? 1.12 : 0.89;
    const nextZoom = Math.max(0.35, Math.min(3.6, cam.zoom * factor));
    const ratio = nextZoom / cam.zoom;

    cam.x = mx - (mx - cam.x) * ratio;
    cam.y = my - (my - cam.y) * ratio;
    cam.zoom = nextZoom;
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
        <span className="rounded border border-white/[0.08] bg-[#0e0e12]/90 px-2 py-0.5 font-mono-tabular text-[10px] text-[#8e8e93]">
          Force Graph · {built.nodes.length} nodes · {built.edges.length} links
        </span>
        {hoveredLabel && (
          <span className="hidden max-w-[300px] truncate rounded border border-white/[0.12] bg-[#0e0e12]/95 px-2 py-0.5 font-mono text-[10px] text-[#ededec] sm:inline-block">
            {hoveredLabel}
          </span>
        )}
      </div>

      {/* Top-right Obsidian-style floating control drawer */}
      <div className="absolute right-3 top-3 z-20 flex flex-col items-end gap-1.5">
        <div className="flex items-center gap-1.5">
          {canSwitchTo3D && onSwitchTo3D && (
            <button
              type="button"
              onClick={onSwitchTo3D}
              className="inline-flex h-7 items-center gap-1.5 rounded border border-white/[0.08] bg-[#0e0e12]/92 px-2.5 font-mono text-[10px] text-[#8e8e93] transition-colors duration-150 hover:border-white/[0.16] hover:text-[#ededec]"
            >
              <Compass className="size-3" />
              3D Orbit
            </button>
          )}
          <button
            type="button"
            onClick={handleRecenter}
            aria-label="Re-center graph"
            title="Re-center graph"
            className="inline-flex size-7 items-center justify-center rounded border border-white/[0.08] bg-[#0e0e12]/92 text-[#8e8e93] transition-colors duration-150 hover:border-white/[0.16] hover:text-[#ededec]"
          >
            <RotateCcw className="size-3.5" />
          </button>
          <button
            type="button"
            onClick={() => setControlsOpen((prev) => !prev)}
            aria-label="Toggle graph controls"
            aria-expanded={controlsOpen}
            className={cn(
              "inline-flex h-7 items-center gap-1.5 rounded border px-2.5 font-mono text-[10px] transition-colors duration-150",
              controlsOpen
                ? "border-white/[0.2] bg-[#141419] text-[#ededec]"
                : "border-white/[0.08] bg-[#0e0e12]/92 text-[#8e8e93] hover:border-white/[0.16] hover:text-[#ededec]",
            )}
          >
            {controlsOpen ? (
              <X className="size-3" />
            ) : (
              <SlidersHorizontal className="size-3" />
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
                  min={0.01}
                  max={0.11}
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
                  max={8500}
                  step={200}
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
