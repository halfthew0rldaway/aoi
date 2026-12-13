import * as React from "react";
import { Html, OrbitControls } from "@react-three/drei";
import { Canvas, useFrame, useThree, type ThreeEvent } from "@react-three/fiber";
import * as THREE from "three";
import type { OrbitControls as OrbitControlsImpl } from "three-stdlib";

import type { GraphEdge3D, GraphNode3D } from "@/components/graph/graph-layout";
import { graphSimulationStore } from "@/components/graph/graphSimulationStore";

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

function truncateLabel(text: string, maxLength = 28): string {
  return text.length <= maxLength ? text : `${text.slice(0, maxLength - 1)}…`;
}

// Refined editorial neural palette (cohesive cobalt, ice, violet, warm silver — zero neon overload)
const COLOR_SELECTED = new THREE.Color("#60a5fa");
const COLOR_NEIGHBOR = new THREE.Color("#93c5fd");
const COLOR_CAUSAL = new THREE.Color("#7dd3fc");
const COLOR_RULE = new THREE.Color("#e2e8f0");
const COLOR_SKILL = new THREE.Color("#38bdf8");
const COLOR_NOTE = new THREE.Color("#a78bfa");
const COLOR_DREAM = new THREE.Color("#c4b5fd");
const COLOR_DIM = new THREE.Color("#27272f");

const EDGE_COLOR_ACTIVE = new THREE.Color("#60a5fa");
const EDGE_COLOR_BASE = new THREE.Color("#334155");
const EDGE_COLOR_DIM = new THREE.Color("#141824");

const MAX_PULSES = 42;

/** Subtle atmospheric depth particles for spatial parallax without visual noise. */
function AtmosphericStarfield() {
  const geo = React.useMemo(() => {
    const count = 240;
    const arr = new Float32Array(count * 3);
    for (let i = 0; i < count; i += 1) {
      // Deterministic golden-angle spherical shell around the knowledge universe
      const y = 1 - (i / (count - 1)) * 2;
      const r = Math.sqrt(Math.max(0, 1 - y * y));
      const theta = i * 2.399963229728653;
      const dist = 16 + ((i * 37) % 14);
      arr[i * 3] = Math.cos(theta) * r * dist;
      arr[i * 3 + 1] = y * dist * 0.78;
      arr[i * 3 + 2] = Math.sin(theta) * r * dist;
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(arr, 3));
    return g;
  }, []);

  React.useEffect(() => () => geo.dispose(), [geo]);

  return (
    <points geometry={geo}>
      <pointsMaterial
        color="#94a3b8"
        size={0.07}
        transparent
        opacity={0.28}
        sizeAttenuation
        depthWrite={false}
      />
    </points>
  );
}

function ConstellationScene3D({
  nodes,
  edges,
  selectedNodeId,
  onSelectNode,
  reducedMotion,
}: Omit<NeuralConstellation3DProps, "onError">) {
  const { camera } = useThree();
  const controlsRef = React.useRef<OrbitControlsImpl | null>(null);
  const instancedRef = React.useRef<THREE.InstancedMesh>(null);
  const haloRef = React.useRef<THREE.Mesh>(null);
  const pulsesRef = React.useRef<THREE.InstancedMesh>(null);
  const [hoveredIdx, setHoveredIdx] = React.useState<number | null>(null);
  const [labelPos, setLabelPos] = React.useState<[number, number, number] | null>(null);

  const dummy = React.useMemo(() => new THREE.Object3D(), []);
  const pulseDummy = React.useMemo(() => new THREE.Object3D(), []);

  // Sync live nodes & edges into the persistent singleton physics store (preserves existing positions & velocities!)
  React.useEffect(() => {
    graphSimulationStore.syncGraph3D(nodes, edges);
  }, [nodes, edges]);

  // Restore persisted 3D camera position & target on mount so returning to Neural Graph never resets camera
  React.useEffect(() => {
    const saved = graphSimulationStore.camera3D;
    camera.position.set(saved.position[0], saved.position[1], saved.position[2]);
    if (controlsRef.current) {
      controlsRef.current.target.set(saved.target[0], saved.target[1], saved.target[2]);
      controlsRef.current.update();
    }
    return () => {
      const t = controlsRef.current?.target;
      graphSimulationStore.saveCamera3D(
        [camera.position.x, camera.position.y, camera.position.z],
        t ? [t.x, t.y, t.z] : [0, 0, 0],
      );
    };
  }, [camera]);

  // Precompute neighbor set for selected/hovered node emphasis (preserves actual semantic edges)
  const focusNeighbors = React.useMemo(() => {
    const focusId = selectedNodeId ?? (hoveredIdx !== null ? nodes[hoveredIdx]?.id : null);
    if (!focusId) return null;
    const set = new Set<string>([focusId]);
    for (const e of edges) {
      if (e.fromId === focusId) set.add(e.toId);
      else if (e.toId === focusId) set.add(e.fromId);
    }
    return set;
  }, [selectedNodeId, hoveredIdx, nodes, edges]);

  // Pre-allocate single GPU LineSegments geometry for all moving edges
  const edgeGeometry = React.useMemo(() => {
    const count = Math.max(1, edges.length);
    const positions = new Float32Array(count * 6);
    const colors = new Float32Array(count * 6);
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    geo.setAttribute("color", new THREE.BufferAttribute(colors, 3));
    return geo;
  }, [edges.length]);

  React.useEffect(() => () => edgeGeometry.dispose(), [edgeGeometry]);

  const hasDimming = React.useMemo(() => nodes.some((n) => n.dim), [nodes]);
  const selectedIdx = React.useMemo(
    () => (selectedNodeId ? nodes.findIndex((n) => n.id === selectedNodeId) : -1),
    [selectedNodeId, nodes],
  );

  // Per-frame living gravitational physics + zero-allocation InstancedMesh & LineSegments sync
  useFrame((_, delta) => {
    const count = nodes.length;
    if (count === 0) return;

    if (!reducedMotion) {
      graphSimulationStore.step3D(delta, selectedNodeId);
    }

    const pos = graphSimulationStore.pos;
    const simEdges = graphSimulationStore.edges;
    const mesh = instancedRef.current;

    // 1. Update all node transforms & semantic colors in 1 GPU InstancedMesh
    if (mesh && pos.length >= count * 3) {
      for (let i = 0; i < count; i += 1) {
        const node = nodes[i];
        const i3 = i * 3;
        const isSel = i === selectedIdx;
        const isHov = i === hoveredIdx;
        const isNeighbor = focusNeighbors ? focusNeighbors.has(node.id) : false;

        const baseR =
          node.kind === "causal"
            ? 0.21
            : node.kind === "rule"
              ? 0.15
              : node.kind === "skill"
                ? 0.145
                : 0.125;
        const scale = isSel
          ? baseR * 1.65
          : isHov || node.highlighted
            ? baseR * 1.4
            : isNeighbor
              ? baseR * 1.2
              : focusNeighbors
                ? baseR * 0.78
                : baseR;

        dummy.position.set(pos[i3], pos[i3 + 1], pos[i3 + 2]);
        dummy.scale.setScalar(scale);
        dummy.updateMatrix();
        mesh.setMatrixAt(i, dummy.matrix);

        const col = isSel || node.highlighted
          ? COLOR_SELECTED
          : isHov || isNeighbor
            ? COLOR_NEIGHBOR
            : node.dim || (focusNeighbors && !isNeighbor)
              ? COLOR_DIM
              : node.kind === "causal"
                ? COLOR_CAUSAL
                : node.kind === "note"
                  ? COLOR_NOTE
                  : node.kind === "skill"
                    ? COLOR_SKILL
                    : node.kind === "dream"
                      ? COLOR_DREAM
                      : COLOR_RULE;
        mesh.setColorAt(i, col);
      }
      mesh.instanceMatrix.needsUpdate = true;
      if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
    }

    // 2. Update selected node subtle halo ring
    if (haloRef.current) {
      const targetIdx = selectedIdx >= 0 ? selectedIdx : hoveredIdx ?? -1;
      if (targetIdx >= 0 && pos.length > targetIdx * 3 + 2) {
        const t3 = targetIdx * 3;
        haloRef.current.visible = true;
        haloRef.current.position.set(pos[t3], pos[t3 + 1], pos[t3 + 2]);
        haloRef.current.lookAt(camera.position);
        const pulse = 1 + Math.sin(graphSimulationStore.simTimeSec * 2.8) * 0.08;
        haloRef.current.scale.setScalar(pulse);
      } else {
        haloRef.current.visible = false;
      }
    }

    // 3. Update live moving edge LineSegments in-place (1 GPU draw call)
    const posAttr = edgeGeometry.getAttribute("position") as THREE.BufferAttribute;
    const colAttr = edgeGeometry.getAttribute("color") as THREE.BufferAttribute;
    if (posAttr && colAttr && simEdges.length > 0) {
      const pArr = posAttr.array as Float32Array;
      const cArr = colAttr.array as Float32Array;
      const maxE = Math.min(simEdges.length, Math.floor(pArr.length / 6));
      for (let e = 0; e < maxE; e += 1) {
        const edge = simEdges[e];
        const a3 = edge.a * 3;
        const b3 = edge.b * 3;
        const o = e * 6;
        pArr[o] = pos[a3];
        pArr[o + 1] = pos[a3 + 1];
        pArr[o + 2] = pos[a3 + 2];
        pArr[o + 3] = pos[b3];
        pArr[o + 4] = pos[b3 + 1];
        pArr[o + 5] = pos[b3 + 2];

        const connectedToFocus =
          edge.active ||
          edge.a === selectedIdx ||
          edge.b === selectedIdx ||
          edge.a === hoveredIdx ||
          edge.b === hoveredIdx;
        const col = connectedToFocus
          ? EDGE_COLOR_ACTIVE
          : hasDimming || focusNeighbors
            ? EDGE_COLOR_DIM
            : EDGE_COLOR_BASE;
        cArr[o] = col.r;
        cArr[o + 1] = col.g;
        cArr[o + 2] = col.b;
        cArr[o + 3] = col.r;
        cArr[o + 4] = col.g;
        cArr[o + 5] = col.b;
      }
      posAttr.needsUpdate = true;
      colAttr.needsUpdate = true;
      edgeGeometry.setDrawRange(0, maxE * 2);
    }

    // 4. Synaptic energy pulses gliding along live moving edges (capped to MAX_PULSES)
    const pMesh = pulsesRef.current;
    if (pMesh && !reducedMotion && simEdges.length > 0) {
      const pulseCount = Math.min(MAX_PULSES, simEdges.length);
      const stride = Math.max(1, Math.floor(simEdges.length / pulseCount));
      for (let p = 0; p < pulseCount; p += 1) {
        const edge = simEdges[(p * stride) % simEdges.length];
        const a3 = edge.a * 3;
        const b3 = edge.b * 3;
        const speed = edge.active ? 0.45 : 0.22;
        const frac = ((graphSimulationStore.simTimeSec * speed + p * 0.23) % 1 + 1) % 1;
        pulseDummy.position.set(
          pos[a3] + (pos[b3] - pos[a3]) * frac,
          pos[a3 + 1] + (pos[b3 + 1] - pos[a3 + 1]) * frac,
          pos[a3 + 2] + (pos[b3 + 2] - pos[a3 + 2]) * frac,
        );
        pulseDummy.scale.setScalar(edge.active ? 0.068 : 0.042);
        pulseDummy.updateMatrix();
        pMesh.setMatrixAt(p, pulseDummy.matrix);
      }
      pMesh.count = pulseCount;
      pMesh.instanceMatrix.needsUpdate = true;
    }

    // 5. Update floating label coordinate for hovered/selected node (throttled via ref comparison)
    const activeLabelIdx = hoveredIdx !== null ? hoveredIdx : selectedIdx >= 0 ? selectedIdx : -1;
    if (activeLabelIdx >= 0 && pos.length > activeLabelIdx * 3 + 2) {
      const l3 = activeLabelIdx * 3;
      if (
        !labelPos ||
        Math.abs(labelPos[0] - pos[l3]) > 0.08 ||
        Math.abs(labelPos[1] - pos[l3 + 1]) > 0.08 ||
        Math.abs(labelPos[2] - pos[l3 + 2]) > 0.08
      ) {
        setLabelPos([pos[l3], pos[l3 + 1] + 0.42, pos[l3 + 2]]);
      }
    } else if (labelPos !== null) {
      setLabelPos(null);
    }
  });

  const handleClick = (event: ThreeEvent<MouseEvent>) => {
    event.stopPropagation();
    const idx = event.instanceId;
    if (idx !== undefined && nodes[idx]) {
      onSelectNode(nodes[idx]);
    }
  };

  const handlePointerMove = (event: ThreeEvent<PointerEvent>) => {
    event.stopPropagation();
    const idx = event.instanceId;
    if (idx !== undefined && idx !== hoveredIdx) {
      setHoveredIdx(idx);
    }
  };

  const activeLabelNode =
    hoveredIdx !== null ? nodes[hoveredIdx] : selectedIdx >= 0 ? nodes[selectedIdx] : null;

  return (
    <>
      <color attach="background" args={["#07080d"]} />
      <fogExp2 attach="fog" args={["#07080d", 0.028]} />

      {/* Sculpted atmospheric 3-point lighting for dimensional depth */}
      <ambientLight intensity={0.48} color="#cbd5e1" />
      <directionalLight position={[10, 14, 10]} intensity={1.35} color="#f8fafc" />
      <directionalLight position={[-12, -8, -10]} intensity={0.72} color="#60a5fa" />
      <pointLight position={[0, 4, 8]} intensity={0.65} color="#93c5fd" distance={26} />

      <AtmosphericStarfield />

      {/* All live moving knowledge edges in 1 GPU draw call */}
      {edges.length > 0 && (
        <lineSegments geometry={edgeGeometry}>
          <lineBasicMaterial vertexColors transparent opacity={0.44} depthWrite={false} />
        </lineSegments>
      )}

      {/* Synaptic energy pulses gliding along live edges */}
      {!reducedMotion && edges.length > 0 && (
        <instancedMesh ref={pulsesRef} args={[undefined, undefined, MAX_PULSES]}>
          <sphereGeometry args={[1, 8, 8]} />
          <meshBasicMaterial color="#93c5fd" transparent opacity={0.78} depthWrite={false} />
        </instancedMesh>
      )}

      {/* All knowledge nodes (up to 5,000+) in 1 GPU InstancedMesh draw call */}
      <instancedMesh
        ref={instancedRef}
        args={[undefined, undefined, Math.max(1, nodes.length)]}
        onClick={handleClick}
        onPointerMove={handlePointerMove}
        onPointerOut={() => setHoveredIdx(null)}
      >
        <sphereGeometry args={[1, 16, 16]} />
        <meshStandardMaterial
          roughness={0.28}
          metalness={0.22}
          emissive="#1e3a8a"
          emissiveIntensity={0.28}
        />
      </instancedMesh>

      {/* Restrained orbital halo ring around selected / hovered node */}
      <mesh ref={haloRef} visible={false}>
        <ringGeometry args={[0.36, 0.43, 32]} />
        <meshBasicMaterial color="#93c5fd" transparent opacity={0.78} side={THREE.DoubleSide} depthWrite={false} />
      </mesh>

      {activeLabelNode && labelPos && (
        <Html position={labelPos} distanceFactor={13} center style={{ pointerEvents: "none" }}>
          <div className="whitespace-nowrap rounded-lg border border-white/[0.16] bg-[#0b0d14]/94 px-2.5 py-1 font-mono text-[11px] text-[#f4f4f5] shadow-xl backdrop-blur-md">
            <span className="mr-1.5 text-[9.5px] uppercase tracking-wider text-[#93c5fd]">
              {activeLabelNode.kind}
            </span>
            {truncateLabel(activeLabelNode.label, 30)}
          </div>
        </Html>
      )}

      <OrbitControls
        ref={controlsRef}
        makeDefault
        autoRotate={!reducedMotion && hoveredIdx === null && selectedIdx < 0}
        autoRotateSpeed={0.24}
        enableDamping={!reducedMotion}
        dampingFactor={0.065}
        minDistance={3.5}
        maxDistance={32}
        onEnd={() => {
          const t = controlsRef.current?.target;
          graphSimulationStore.saveCamera3D(
            [camera.position.x, camera.position.y, camera.position.z],
            t ? [t.x, t.y, t.z] : [0, 0, 0],
          );
        }}
      />
    </>
  );
}

export function NeuralConstellation3D(props: NeuralConstellation3DProps) {
  const { onError, ...sceneProps } = props;
  const savedCam = graphSimulationStore.camera3D.position;
  return (
    <CanvasErrorBoundary onError={onError}>
      <Canvas
        dpr={[1, 2]}
        camera={{ position: savedCam, fov: 45, near: 0.1, far: 120 }}
        gl={{ antialias: true, powerPreference: "high-performance" }}
      >
        <ConstellationScene3D {...sceneProps} />
      </Canvas>
    </CanvasErrorBoundary>
  );
}

export default NeuralConstellation3D;
