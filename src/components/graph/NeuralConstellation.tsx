import * as React from "react";
import { Html, Line, OrbitControls } from "@react-three/drei";
import { Canvas, useFrame } from "@react-three/fiber";
import type * as THREE from "three";

import type { GraphEdge3D, GraphNode3D } from "@/components/graph/graph-layout";
import {
  detectCanvas2DSupport,
  ObsidianForceGraph,
} from "@/components/graph/ObsidianForceGraph";
import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import { cn } from "@/lib/utils";

export interface NeuralConstellationProps {
  nodes: GraphNode3D[];
  edges: GraphEdge3D[];
  selectedNodeId: string | null;
  onSelectNode: (node: GraphNode3D) => void;
  className?: string;
}

export function detectWebGLSupport(): boolean {
  if (
    typeof window === "undefined" ||
    typeof document === "undefined" ||
    typeof window.WebGLRenderingContext === "undefined"
  ) {
    return false;
  }

  try {
    const canvas = document.createElement("canvas");
    const gl =
      canvas.getContext("webgl2", { failIfMajorPerformanceCaveat: false }) ??
      canvas.getContext("webgl", { failIfMajorPerformanceCaveat: false });
    if (!gl) {
      return false;
    }
    const loseContext =
      typeof gl.getExtension === "function"
        ? gl.getExtension("WEBGL_lose_context")
        : null;
    loseContext?.loseContext?.();
    return true;
  } catch {
    return false;
  }
}

interface CanvasErrorBoundaryProps {
  onError: () => void;
  children: React.ReactNode;
}

interface CanvasErrorBoundaryState {
  hasError: boolean;
}

class CanvasErrorBoundary extends React.Component<
  CanvasErrorBoundaryProps,
  CanvasErrorBoundaryState
> {
  constructor(props: CanvasErrorBoundaryProps) {
    super(props);
    this.state = { hasError: false };
  }

  static getDerivedStateFromError(): CanvasErrorBoundaryState {
    return { hasError: true };
  }

  componentDidCatch(): void {
    this.props.onError();
  }

  render(): React.ReactNode {
    if (this.state.hasError) {
      return null;
    }
    return this.props.children;
  }
}

function truncateLabel(text: string, maxLength = 26): string {
  if (text.length <= maxLength) {
    return text;
  }
  return `${text.slice(0, maxLength - 1)}…`;
}

function buildRingPoints(
  radius: number,
  segments = 72,
): Array<[number, number, number]> {
  const points: Array<[number, number, number]> = [];
  for (let i = 0; i <= segments; i += 1) {
    const angle = (i / segments) * Math.PI * 2;
    points.push([Math.cos(angle) * radius, 0, Math.sin(angle) * radius]);
  }
  return points;
}

const INNER_RING_POINTS = buildRingPoints(3.2);
const MID_RING_POINTS = buildRingPoints(5.2);
const OUTER_RING_POINTS = buildRingPoints(7.0);

function projectToSvg(position: [number, number, number]): {
  x: number;
  y: number;
} {
  const [px, py, pz] = position;
  const clampedZ = Math.max(-7, Math.min(7, pz));
  const perspective = 1 / (1 - clampedZ * 0.045);
  const rawX = 420 + px * 41 * perspective;
  const rawY = 260 - py * 34 * perspective;
  return {
    x: Math.max(54, Math.min(786, rawX)),
    y: Math.max(36, Math.min(484, rawY)),
  };
}

function NodeGlyph2D({
  node,
  cx,
  cy,
  isSelected,
}: {
  node: GraphNode3D;
  cx: number;
  cy: number;
  isSelected: boolean;
}) {
  const activeColor = node.highlighted || isSelected ? "#2b7fff" : "#ededec";
  const fill = node.dim ? "#52525b" : activeColor;
  const radius =
    node.kind === "causal" ? 6.5 : node.kind === "rule" ? 5 : 4.5;

  if (node.kind === "skill") {
    const size = isSelected || node.highlighted ? 9.5 : 8;
    return (
      <g transform={`translate(${cx}, ${cy}) rotate(45)`}>
        <rect
          x={-size / 2}
          y={-size / 2}
          width={size}
          height={size}
          fill={fill}
          stroke={isSelected ? "#ededec" : "rgba(255,255,255,0.28)"}
          strokeWidth={isSelected ? 1.5 : 1}
        />
      </g>
    );
  }

  if (node.kind === "dream") {
    return (
      <circle
        cx={cx}
        cy={cy}
        r={radius + (isSelected ? 1.5 : 0)}
        fill="#09090b"
        stroke={fill}
        strokeWidth={isSelected ? 2 : 1.5}
      />
    );
  }

  return (
    <>
      {node.kind === "causal" && (
        <circle
          cx={cx}
          cy={cy}
          r={radius + 4}
          fill="none"
          stroke={node.highlighted || isSelected ? "#2b7fff" : "rgba(255,255,255,0.2)"}
          strokeWidth={1}
        />
      )}
      <circle
        cx={cx}
        cy={cy}
        r={radius + (isSelected ? 1.5 : 0)}
        fill={fill}
        stroke={isSelected ? "#ededec" : "rgba(9,9,11,0.9)"}
        strokeWidth={1.25}
      />
    </>
  );
}

function ConstellationSvgFallback({
  nodes,
  edges,
  selectedNodeId,
  onSelectNode,
}: {
  nodes: GraphNode3D[];
  edges: GraphEdge3D[];
  selectedNodeId: string | null;
  onSelectNode: (node: GraphNode3D) => void;
}) {
  const projectedById = React.useMemo(() => {
    const map = new Map<string, { x: number; y: number }>();
    for (const node of nodes) {
      map.set(node.id, projectToSvg(node.position));
    }
    return map;
  }, [nodes]);

  const hasDimming = nodes.some((n) => n.dim);

  return (
    <svg
      data-testid="constellation-svg-fallback"
      role="img"
      aria-label="2D Neural Memory Constellation"
      viewBox="0 0 840 520"
      className="h-full w-full select-none"
    >
      <circle
        cx={420}
        cy={260}
        r={110}
        fill="none"
        stroke="rgba(255,255,255,0.06)"
        strokeDasharray="3 4"
      />
      <circle
        cx={420}
        cy={260}
        r={210}
        fill="none"
        stroke="rgba(255,255,255,0.05)"
        strokeDasharray="3 5"
      />

      <g aria-label="Causal edges">
        {edges.map((edge) => {
          const fromPt =
            projectedById.get(edge.fromId) ?? projectToSvg(edge.from);
          const toPt = projectedById.get(edge.toId) ?? projectToSvg(edge.to);
          return (
            <line
              key={edge.id}
              x1={fromPt.x}
              y1={fromPt.y}
              x2={toPt.x}
              y2={toPt.y}
              data-active={String(edge.active)}
              stroke={edge.active ? "#2b7fff" : "rgba(255,255,255,0.16)"}
              strokeWidth={edge.active ? 2 : 1}
              strokeOpacity={edge.active ? 0.95 : hasDimming ? 0.35 : 1}
            />
          );
        })}
      </g>

      <g aria-label="Memory nodes">
        {nodes.map((node) => {
          const pt = projectedById.get(node.id) ?? projectToSvg(node.position);
          const isSelected = selectedNodeId === node.id;
          const opacity = node.dim ? 0.3 : 1;

          return (
            <g
              key={node.id}
              role="button"
              tabIndex={0}
              aria-label={`${node.kind}: ${node.label}`}
              data-node-id={node.id}
              data-node-kind={node.kind}
              data-highlighted={String(node.highlighted)}
              data-dim={String(node.dim)}
              onClick={() => onSelectNode(node)}
              onKeyDown={(event) => {
                if (event.key === "Enter" || event.key === " ") {
                  event.preventDefault();
                  onSelectNode(node);
                }
              }}
              style={{ cursor: "pointer", opacity }}
            >
              <title>{`${node.kind.toUpperCase()} · ${node.label}`}</title>
              <NodeGlyph2D
                node={node}
                cx={pt.x}
                cy={pt.y}
                isSelected={isSelected}
              />
              <text
                x={pt.x + 11}
                y={pt.y + 3.5}
                fill={
                  isSelected || node.highlighted
                    ? "#ededec"
                    : node.dim
                      ? "#52525b"
                      : "#a1a1aa"
                }
                fontSize={10.5}
                fontFamily="IBM Plex Mono, ui-monospace, monospace"
              >
                {truncateLabel(node.label, 24)}
              </text>
            </g>
          );
        })}
      </g>
    </svg>
  );
}

function EdgePulse3D({
  edge,
  index,
}: {
  edge: GraphEdge3D;
  index: number;
}) {
  const meshRef = React.useRef<THREE.Mesh>(null);
  useFrame(({ clock }) => {
    const mesh = meshRef.current;
    if (!mesh) return;
    const speed = edge.active ? 0.55 : 0.24;
    const t = ((clock.getElapsedTime() * speed + index * 0.29) % 1 + 1) % 1;
    mesh.position.set(
      edge.from[0] + (edge.to[0] - edge.from[0]) * t,
      edge.from[1] + (edge.to[1] - edge.from[1]) * t,
      edge.from[2] + (edge.to[2] - edge.from[2]) * t,
    );
  });

  return (
    <mesh ref={meshRef}>
      <sphereGeometry args={[edge.active ? 0.075 : 0.045, 10, 10]} />
      <meshBasicMaterial
        color={edge.active ? "#60a5fa" : "#e4e4e7"}
        transparent
        opacity={edge.active ? 0.95 : 0.55}
      />
    </mesh>
  );
}

function ConstellationScene3D({
  nodes,
  edges,
  selectedNodeId,
  onSelectNode,
  reducedMotion,
}: {
  nodes: GraphNode3D[];
  edges: GraphEdge3D[];
  selectedNodeId: string | null;
  onSelectNode: (node: GraphNode3D) => void;
  reducedMotion: boolean;
}) {
  const [hoveredId, setHoveredId] = React.useState<string | null>(null);
  const groupRef = React.useRef<THREE.Group>(null);
  const hasDimming = nodes.some((n) => n.dim);
  const highlightedCount = nodes.filter((n) => n.highlighted).length;

  useFrame(({ clock }, delta) => {
    const group = groupRef.current;
    if (!group || reducedMotion) return;
    if (!hoveredId) {
      group.rotation.y += Math.min(delta, 0.05) * 0.08;
    }
    group.position.y = Math.sin(clock.getElapsedTime() * 0.55) * 0.14;
  });

  return (
    <>
      <color attach="background" args={["#09090b"]} />
      <ambientLight intensity={0.8} />

      <group ref={groupRef}>
        <Line
          points={INNER_RING_POINTS}
          color="#ffffff"
          transparent
          opacity={0.07}
          lineWidth={0.75}
        />
        <Line
          points={MID_RING_POINTS}
          color="#ffffff"
          transparent
          opacity={0.06}
          lineWidth={0.75}
        />
        <Line
          points={OUTER_RING_POINTS}
          color="#ffffff"
          transparent
          opacity={0.05}
          lineWidth={0.75}
        />

        {edges.map((edge, idx) => (
          <React.Fragment key={edge.id}>
            <Line
              points={[edge.from, edge.to]}
              color={edge.active ? "#3b82f6" : "#ffffff"}
              lineWidth={edge.active ? 2 : 1}
              transparent
              opacity={edge.active ? 0.92 : hasDimming ? 0.06 : 0.2}
            />
            {!reducedMotion && <EdgePulse3D edge={edge} index={idx} />}
          </React.Fragment>
        ))}

        {nodes.map((node) => {
          const isSelected = selectedNodeId === node.id;
          const isHovered = hoveredId === node.id;
          const baseRadius =
            node.kind === "causal"
              ? 0.17
              : node.kind === "rule"
                ? 0.14
                : 0.12;
          const radius =
            isSelected || isHovered || node.highlighted
              ? baseRadius * 1.32
              : baseRadius;

          const color =
            isSelected || node.highlighted
              ? "#3b82f6"
              : node.dim
                ? "#52525b"
                : "#f4f4f5";

          const showLabel =
            isSelected ||
            isHovered ||
            (node.highlighted && highlightedCount <= 10);

          return (
            <group key={node.id} position={node.position}>
              <mesh
                onClick={(event) => {
                  event.stopPropagation();
                  onSelectNode(node);
                }}
                onPointerOver={(event) => {
                  event.stopPropagation();
                  setHoveredId(node.id);
                }}
                onPointerOut={() => {
                  setHoveredId((prev) => (prev === node.id ? null : prev));
                }}
              >
                <sphereGeometry args={[radius, 16, 16]} />
                <meshBasicMaterial
                  color={color}
                  transparent
                  opacity={node.dim ? 0.28 : 0.96}
                />
              </mesh>
              {showLabel && (
                <Html
                  distanceFactor={12}
                  center
                  style={{ pointerEvents: "none" }}
                >
                  <div className="whitespace-nowrap rounded-lg border border-white/[0.16] bg-[#0e0e12]/95 px-2.5 py-1 font-mono text-xs text-[#f4f4f5]">
                    {truncateLabel(node.label, 30)}
                  </div>
                </Html>
              )}
            </group>
          );
        })}
      </group>

      <OrbitControls
        makeDefault
        autoRotate={!reducedMotion && !hoveredId}
        autoRotateSpeed={0.35}
        enableDamping={!reducedMotion}
        dampingFactor={0.07}
        minDistance={4}
        maxDistance={24}
      />
    </>
  );
}

export function NeuralConstellation({
  nodes,
  edges,
  selectedNodeId,
  onSelectNode,
  className,
}: NeuralConstellationProps) {
  const reducedMotion = usePrefersReducedMotion();
  const [canvas2DAvailable] = React.useState<boolean>(() =>
    detectCanvas2DSupport(),
  );
  const [webglAvailable] = React.useState<boolean>(() => detectWebGLSupport());
  const [webglFailed, setWebglFailed] = React.useState(false);
  const [viewMode, setViewMode] = React.useState<"obsidian" | "3d">("obsidian");

  const canRender3D = webglAvailable && !webglFailed;
  const showObsidian = viewMode === "obsidian" && canvas2DAvailable;
  const show3D = viewMode === "3d" && canRender3D;

  if (nodes.length === 0) {
    return (
      <div
        className={cn(
          "relative flex h-full w-full items-center justify-center overflow-hidden bg-[#09090b] p-6 text-center",
          className,
        )}
      >
        <p className="font-mono text-xs text-[#8e8e93]">
          No memory nodes match the current filter.
        </p>
      </div>
    );
  }

  if (showObsidian) {
    return (
      <ObsidianForceGraph
        nodes={nodes}
        edges={edges}
        selectedNodeId={selectedNodeId}
        onSelectNode={onSelectNode}
        canSwitchTo3D={canRender3D}
        onSwitchTo3D={() => setViewMode("3d")}
        className={className}
      />
    );
  }

  return (
    <div
      className={cn(
        "relative h-full w-full overflow-hidden bg-[#09090b]",
        className,
      )}
    >
      <div className="pointer-events-none absolute left-3 top-3 z-10 flex items-center gap-2">
        <span className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)]/92 px-2.5 py-1 font-mono-tabular text-xs text-[var(--text-secondary)]">
          {show3D ? "3D WebGL Constellation" : "2D Fallback · SVG"}
        </span>
      </div>

      {canvas2DAvailable && (
        <div className="absolute right-3 top-3 z-10">
          <button
            type="button"
            onClick={() => setViewMode("obsidian")}
            className="h-8 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)]/92 px-3 text-xs font-medium text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
          >
            Obsidian Graph
          </button>
        </div>
      )}

      {show3D ? (
        <CanvasErrorBoundary onError={() => setWebglFailed(true)}>
          <Canvas
            dpr={[1, 2]}
            camera={{ position: [0, 3.2, 11.5], fov: 46 }}
            gl={{ antialias: true, powerPreference: "high-performance" }}
          >
            <ConstellationScene3D
              nodes={nodes}
              edges={edges}
              selectedNodeId={selectedNodeId}
              onSelectNode={onSelectNode}
              reducedMotion={reducedMotion}
            />
          </Canvas>
        </CanvasErrorBoundary>
      ) : (
        <ConstellationSvgFallback
          nodes={nodes}
          edges={edges}
          selectedNodeId={selectedNodeId}
          onSelectNode={onSelectNode}
        />
      )}

      <div className="pointer-events-none absolute inset-x-3 bottom-3 z-10 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-3 rounded border border-white/[0.08] bg-[#0e0e12]/90 px-2.5 py-1 font-mono text-[10px] text-[#8e8e93]">
          <span>● Rule</span>
          <span>◎ Causal</span>
          <span>◆ Skill</span>
          <span>○ Dream</span>
          <span className="text-[#2b7fff]">— Cascade</span>
        </div>
        <div className="rounded border border-white/[0.08] bg-[#0e0e12]/90 px-2.5 py-1 font-mono-tabular text-[10px] text-[#8e8e93]">
          {nodes.length} nodes · {edges.length} edges
        </div>
      </div>
    </div>
  );
}

export default NeuralConstellation;
