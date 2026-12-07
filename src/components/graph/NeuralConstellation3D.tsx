import * as React from "react";
import { Html, Line, OrbitControls } from "@react-three/drei";
import { Canvas, useFrame } from "@react-three/fiber";
import type * as THREE from "three";

import type { GraphEdge3D, GraphNode3D } from "@/components/graph/graph-layout";

interface NeuralConstellation3DProps {
  nodes: GraphNode3D[];
  edges: GraphEdge3D[];
  selectedNodeId: string | null;
  onSelectNode: (node: GraphNode3D) => void;
  reducedMotion: boolean;
  onError: () => void;
}

interface CanvasErrorBoundaryState {
  hasError: boolean;
}

class CanvasErrorBoundary extends React.Component<
  { onError: () => void; children: React.ReactNode },
  CanvasErrorBoundaryState
> {
  constructor(props: { onError: () => void; children: React.ReactNode }) {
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
    return this.state.hasError ? null : this.props.children;
  }
}

function truncateLabel(text: string, maxLength = 26): string {
  return text.length <= maxLength ? text : `${text.slice(0, maxLength - 1)}…`;
}

function EdgePulse3D({ edge, index }: { edge: GraphEdge3D; index: number }) {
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
}: Omit<NeuralConstellation3DProps, "onError">) {
  const [hoveredId, setHoveredId] = React.useState<string | null>(null);
  const groupRef = React.useRef<THREE.Group>(null);
  const hasDimming = nodes.some((node) => node.dim);
  const highlightedCount = nodes.filter((node) => node.highlighted).length;

  useFrame(({ clock }, delta) => {
    const group = groupRef.current;
    if (!group || reducedMotion) return;
    if (!hoveredId) group.rotation.y += Math.min(delta, 0.05) * 0.08;
    group.position.y = Math.sin(clock.getElapsedTime() * 0.55) * 0.14;
  });

  return (
    <>
      <color attach="background" args={["#09090b"]} />
      <ambientLight intensity={0.8} />
      <group ref={groupRef}>
        {edges.map((edge, index) => (
          <React.Fragment key={edge.id}>
            <Line
              points={[edge.from, edge.to]}
              color={edge.active ? "#3b82f6" : "#ffffff"}
              lineWidth={edge.active ? 2 : 1}
              transparent
              opacity={edge.active ? 0.92 : hasDimming ? 0.06 : 0.2}
            />
            {!reducedMotion && <EdgePulse3D edge={edge} index={index} />}
          </React.Fragment>
        ))}

        {nodes.map((node) => {
          const isSelected = selectedNodeId === node.id;
          const isHovered = hoveredId === node.id;
          const baseRadius = node.kind === "causal" ? 0.17 : node.kind === "rule" ? 0.14 : 0.12;
          const radius = isSelected || isHovered || node.highlighted ? baseRadius * 1.32 : baseRadius;
          const color =
            isSelected || node.highlighted
              ? "#3b82f6"
              : node.dim
                ? "#52525b"
                : node.kind === "note"
                  ? "#a78bfa"
                  : "#f4f4f5";
          const showLabel =
            isSelected || isHovered || (node.highlighted && highlightedCount <= 10);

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
                  setHoveredId((previous) => (previous === node.id ? null : previous));
                }}
              >
                <sphereGeometry args={[radius, 16, 16]} />
                <meshBasicMaterial color={color} transparent opacity={node.dim ? 0.28 : 0.96} />
              </mesh>
              {showLabel && (
                <Html distanceFactor={12} center style={{ pointerEvents: "none" }}>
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

export function NeuralConstellation3D(props: NeuralConstellation3DProps) {
  const { onError, ...sceneProps } = props;
  return (
    <CanvasErrorBoundary onError={onError}>
      <Canvas
        dpr={[1, 2]}
        camera={{ position: [0, 3.2, 11.5], fov: 46 }}
        gl={{ antialias: true, powerPreference: "high-performance" }}
      >
        <ConstellationScene3D {...sceneProps} />
      </Canvas>
    </CanvasErrorBoundary>
  );
}

export default NeuralConstellation3D;
