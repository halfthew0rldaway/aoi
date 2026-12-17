import * as React from "react";
import { Html, OrbitControls } from "@react-three/drei";
import { Canvas, useFrame, useThree, type ThreeEvent } from "@react-three/fiber";
import { Pause, Play, RotateCcw } from "lucide-react";
import * as THREE from "three";
import type { OrbitControls as OrbitControlsImpl } from "three-stdlib";

import type { GraphEdge3D, GraphNode3D } from "@/components/graph/graph-layout";
import { graphSimulationStore, type Sim3DStats } from "@/components/graph/graphSimulationStore";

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

type CategoryBucket = "rule" | "causal" | "skill" | "note" | "dream";

// Refined editorial neural palette (cohesive cobalt, ice-cyan, lavender, satin silver)
const COLOR_SELECTED = new THREE.Color("#60a5fa");
const COLOR_NEIGHBOR = new THREE.Color("#93c5fd");
const COLOR_CAUSAL = new THREE.Color("#7dd3fc");
const COLOR_RULE = new THREE.Color("#e2e8f0");
const COLOR_SKILL = new THREE.Color("#38bdf8");
const COLOR_NOTE = new THREE.Color("#a78bfa");
const COLOR_DREAM = new THREE.Color("#c4b5fd");
const COLOR_DIM = new THREE.Color("#334155");

const EDGE_COLOR_ACTIVE = new THREE.Color("#60a5fa");
const EDGE_COLOR_BASE = new THREE.Color("#475569");
const EDGE_COLOR_SPOKE = new THREE.Color("#2b364a");
const EDGE_COLOR_DIM = new THREE.Color("#1a2234");

const MAX_PULSES = 42;

/** Subtle atmospheric depth particles for spatial parallax without visual noise. */
function AtmosphericStarfield() {
  const geo = React.useMemo(() => {
    const count = 220;
    const arr = new Float32Array(count * 3);
    for (let i = 0; i < count; i += 1) {
      const y = 1 - (i / (count - 1)) * 2;
      const r = Math.sqrt(Math.max(0, 1 - y * y));
      const theta = i * 2.399963229728653;
      const dist = 17 + ((i * 37) % 14);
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
        size={0.065}
        transparent
        opacity={0.24}
        sizeAttenuation
        depthWrite={false}
      />
    </points>
  );
}

interface DevDiagnostics3D extends Sim3DStats {
  fps: number;
  camDist: number;
  renderedNodes: number;
  renderedEdges: number;
  bundledSpokes: number;
  boundsRadius: number;
  avgSpacing: number;
}

interface SceneProps extends Omit<NeuralConstellation3DProps, "onError"> {
  paused: boolean;
  resetSignal: number;
  onDevStats?: (stats: DevDiagnostics3D) => void;
}

function ConstellationScene3D({
  nodes,
  edges,
  selectedNodeId,
  onSelectNode,
  reducedMotion,
  paused,
  resetSignal,
  onDevStats,
}: SceneProps) {
  const { camera } = useThree();
  const controlsRef = React.useRef<OrbitControlsImpl | null>(null);
  const haloRef = React.useRef<THREE.Mesh>(null);
  const pulsesRef = React.useRef<THREE.InstancedMesh>(null);

  const ruleMeshRef = React.useRef<THREE.InstancedMesh>(null);
  const causalMeshRef = React.useRef<THREE.InstancedMesh>(null);
  const skillMeshRef = React.useRef<THREE.InstancedMesh>(null);
  const noteMeshRef = React.useRef<THREE.InstancedMesh>(null);
  const dreamMeshRef = React.useRef<THREE.InstancedMesh>(null);

  const [hoveredIdx, setHoveredIdx] = React.useState<number | null>(null);
  const [labelPos, setLabelPos] = React.useState<[number, number, number] | null>(null);

  const dummy = React.useMemo(() => new THREE.Object3D(), []);
  const pulseDummy = React.useMemo(() => new THREE.Object3D(), []);
  const smoothTarget = React.useMemo(() => new THREE.Vector3(), []);
  const lastDiagEmitRef = React.useRef<number>(0);

  // Partition nodes by semantic category so each category gets its own distinct 3D geometry
  const buckets = React.useMemo(() => {
    const map: Record<CategoryBucket, number[]> = {
      rule: [],
      causal: [],
      skill: [],
      note: [],
      dream: [],
    };
    for (let i = 0; i < nodes.length; i += 1) {
      const k = nodes[i].kind;
      if (k === "causal") map.causal.push(i);
      else if (k === "skill") map.skill.push(i);
      else if (k === "note") map.note.push(i);
      else if (k === "dream") map.dream.push(i);
      else map.rule.push(i);
    }
    return map;
  }, [nodes]);

  // Sync live nodes & edges into the persistent singleton physics store and auto-frame on first load
  React.useEffect(() => {
    graphSimulationStore.syncGraph3D(nodes, edges);
    if (!graphSimulationStore.hasFramedCamera3D && nodes.length > 0) {
      const b = graphSimulationStore.computeBounds3D();
      const fitDist = Math.max(16, (b.radius / Math.sin((22.5 * Math.PI) / 180)) * 1.06);
      const pos3: [number, number, number] = [b.cx, b.cy + fitDist * 0.24, b.cz + fitDist];
      const tgt3: [number, number, number] = [b.cx, b.cy, b.cz];
      camera.position.set(pos3[0], pos3[1], pos3[2]);
      if (controlsRef.current) {
        controlsRef.current.target.set(tgt3[0], tgt3[1], tgt3[2]);
        controlsRef.current.update();
      }
      graphSimulationStore.saveCamera3D(pos3, tgt3);
    }
  }, [nodes, edges, camera]);

  // Restore persisted 3D camera position & target on mount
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

  // Fit-to-network overview camera when Reset is requested
  React.useEffect(() => {
    if (resetSignal === 0) return;
    const b = graphSimulationStore.computeBounds3D();
    const fitDist = Math.max(16, (b.radius / Math.sin((22.5 * Math.PI) / 180)) * 1.06);
    const pos3: [number, number, number] = [b.cx, b.cy + fitDist * 0.24, b.cz + fitDist];
    const tgt3: [number, number, number] = [b.cx, b.cy, b.cz];
    camera.position.set(pos3[0], pos3[1], pos3[2]);
    if (controlsRef.current) {
      controlsRef.current.target.set(tgt3[0], tgt3[1], tgt3[2]);
      controlsRef.current.update();
    }
    graphSimulationStore.saveCamera3D(pos3, tgt3);
  }, [resetSignal, camera]);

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

  // Per-frame fixed-timestep living physics + 5 category-distinct GPU InstancedMeshes
  useFrame((_, delta) => {
    const count = nodes.length;
    if (count === 0) return;

    let stats: Sim3DStats | null = null;
    if (!reducedMotion && !paused) {
      stats = graphSimulationStore.step3D(delta, selectedNodeId);
    }

    const pos = graphSimulationStore.pos;
    const deg = graphSimulationStore.degree;
    const simEdges = graphSimulationStore.edges;
    const simT = graphSimulationStore.simTimeSec;
    const targetVec = controlsRef.current?.target ?? smoothTarget.set(0, 0, 0);
    const camDist = camera.position.distanceTo(targetVec);
    // Distance-aware minimum legible scale so zoomed-out clusters & isolated nodes stay clearly visible without selection
    const camScaleBoost = Math.max(1.0, Math.min(2.35, camDist / 22));

    // 1. Update each category's GPU InstancedMesh with degree-weighted visual hierarchy
    const updateBucket = (
      mesh: THREE.InstancedMesh | null,
      indices: number[],
      baseColor: THREE.Color,
      baseR: number,
      spinRate: number,
    ) => {
      if (!mesh || indices.length === 0 || pos.length < count * 3) return;
      for (let local = 0; local < indices.length; local += 1) {
        const i = indices[local];
        const node = nodes[i];
        const i3 = i * 3;
        const isSel = i === selectedIdx;
        const isHov = i === hoveredIdx;
        const isNeighbor = focusNeighbors ? focusNeighbors.has(node.id) : false;

        // Meaningful visual hierarchy driven by actual connection degree + category
        const degBoost = 1 + Math.min(0.85, Math.log2(1 + (deg[i] || 0)) * 0.25);
        const scale =
          baseR *
          degBoost *
          camScaleBoost *
          (isSel ? 1.55 : isHov || node.highlighted ? 1.35 : isNeighbor ? 1.18 : focusNeighbors ? 0.82 : 1.0);

        dummy.position.set(pos[i3], pos[i3 + 1], pos[i3 + 2]);
        if (spinRate > 0) {
          dummy.rotation.set(simT * spinRate + i * 0.2, simT * spinRate * 0.8 + i * 0.3, 0);
        } else {
          dummy.rotation.set(0, 0, 0);
        }
        dummy.scale.setScalar(scale);
        dummy.updateMatrix();
        mesh.setMatrixAt(local, dummy.matrix);

        const col = isSel || node.highlighted
          ? COLOR_SELECTED
          : isHov || isNeighbor
            ? COLOR_NEIGHBOR
            : node.dim || (focusNeighbors && !isNeighbor)
              ? COLOR_DIM
              : baseColor;
        mesh.setColorAt(local, col);
      }
      mesh.count = indices.length;
      mesh.instanceMatrix.needsUpdate = true;
      if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
    };

    updateBucket(ruleMeshRef.current, buckets.rule, COLOR_RULE, 0.145, 0);
    updateBucket(causalMeshRef.current, buckets.causal, COLOR_CAUSAL, 0.22, 0.22);
    updateBucket(skillMeshRef.current, buckets.skill, COLOR_SKILL, 0.175, 0.3);
    updateBucket(noteMeshRef.current, buckets.note, COLOR_NOTE, 0.165, 0.14);
    updateBucket(dreamMeshRef.current, buckets.dream, COLOR_DREAM, 0.17, 0.25);

    // 2. Smoothly focus OrbitControls target toward selected node (never interrupts physics!)
    if (selectedIdx >= 0 && controlsRef.current && pos.length > selectedIdx * 3 + 2) {
      const s3 = selectedIdx * 3;
      smoothTarget.set(pos[s3], pos[s3 + 1], pos[s3 + 2]);
      controlsRef.current.target.lerp(smoothTarget, Math.min(1, delta * 3.5));
      controlsRef.current.update();
    }

    // 3. Restrained orbital halo ring around selected / hovered node
    if (haloRef.current) {
      const targetIdx = selectedIdx >= 0 ? selectedIdx : hoveredIdx ?? -1;
      if (targetIdx >= 0 && pos.length > targetIdx * 3 + 2) {
        const t3 = targetIdx * 3;
        haloRef.current.visible = true;
        haloRef.current.position.set(pos[t3], pos[t3 + 1], pos[t3 + 2]);
        haloRef.current.lookAt(camera.position);
        const pulse = 1 + Math.sin(simT * 2.6) * 0.08;
        haloRef.current.scale.setScalar(pulse);
      } else {
        haloRef.current.visible = false;
      }
    }

    // 4. Update live moving edge LineSegments with anti-starburst multiscale LOD (1 GPU draw call)
    const posAttr = edgeGeometry.getAttribute("position") as THREE.BufferAttribute;
    const colAttr = edgeGeometry.getAttribute("color") as THREE.BufferAttribute;
    let renderedEdges = 0;
    let bundledSpokes = 0;
    if (posAttr && colAttr && simEdges.length > 0) {
      const pArr = posAttr.array as Float32Array;
      const cArr = colAttr.array as Float32Array;
      const maxSlots = Math.floor(pArr.length / 6);
      const overviewFar = camDist > graphSimulationStore.universeRadius * 1.15;
      const overviewMid = camDist > graphSimulationStore.universeRadius * 0.65;
      const spokeStride = overviewFar ? 8 : overviewMid ? 3 : 1;

      for (let e = 0; e < simEdges.length && renderedEdges < maxSlots; e += 1) {
        const edge = simEdges[e];
        const connectedToFocus =
          edge.active ||
          edge.a === selectedIdx ||
          edge.b === selectedIdx ||
          edge.a === hoveredIdx ||
          edge.b === hoveredIdx;

        // Visual anti-starburst LOD: aggregate high-degree hub spokes at far/mid overview
        // while revealing full individual edges smoothly when zooming close or inspecting
        if (edge.highDegreeSpoke && !connectedToFocus && spokeStride > 1 && e % spokeStride !== 0) {
          bundledSpokes += 1;
          continue;
        }

        const a3 = edge.a * 3;
        const b3 = edge.b * 3;
        const o = renderedEdges * 6;
        pArr[o] = pos[a3];
        pArr[o + 1] = pos[a3 + 1];
        pArr[o + 2] = pos[a3 + 2];
        pArr[o + 3] = pos[b3];
        pArr[o + 4] = pos[b3 + 1];
        pArr[o + 5] = pos[b3 + 2];

        const col = connectedToFocus
          ? EDGE_COLOR_ACTIVE
          : hasDimming || focusNeighbors
            ? EDGE_COLOR_DIM
            : edge.highDegreeSpoke
              ? EDGE_COLOR_SPOKE
              : EDGE_COLOR_BASE;
        cArr[o] = col.r;
        cArr[o + 1] = col.g;
        cArr[o + 2] = col.b;
        cArr[o + 3] = col.r;
        cArr[o + 4] = col.g;
        cArr[o + 5] = col.b;
        renderedEdges += 1;
      }
      posAttr.needsUpdate = true;
      colAttr.needsUpdate = true;
      edgeGeometry.setDrawRange(0, renderedEdges * 2);
    }

    // 5. Synaptic energy pulses gliding along live active/important edges
    const pMesh = pulsesRef.current;
    if (pMesh && !reducedMotion && !paused && simEdges.length > 0) {
      const pulseCount = Math.min(MAX_PULSES, simEdges.length);
      const stride = Math.max(1, Math.floor(simEdges.length / pulseCount));
      for (let p = 0; p < pulseCount; p += 1) {
        const edge = simEdges[(p * stride) % simEdges.length];
        const a3 = edge.a * 3;
        const b3 = edge.b * 3;
        const speed = edge.active ? 0.44 : 0.2;
        const frac = ((simT * speed + p * 0.23) % 1 + 1) % 1;
        pulseDummy.position.set(
          pos[a3] + (pos[b3] - pos[a3]) * frac,
          pos[a3 + 1] + (pos[b3 + 1] - pos[a3 + 1]) * frac,
          pos[a3 + 2] + (pos[b3 + 2] - pos[a3 + 2]) * frac,
        );
        pulseDummy.scale.setScalar(edge.active ? 0.064 : 0.038);
        pulseDummy.updateMatrix();
        pMesh.setMatrixAt(p, pulseDummy.matrix);
      }
      pMesh.count = pulseCount;
      pMesh.instanceMatrix.needsUpdate = true;
    }

    // 6. Floating label coordinate for hovered/selected node
    const activeLabelIdx = hoveredIdx !== null ? hoveredIdx : selectedIdx >= 0 ? selectedIdx : -1;
    if (activeLabelIdx >= 0 && pos.length > activeLabelIdx * 3 + 2) {
      const l3 = activeLabelIdx * 3;
      if (
        !labelPos ||
        Math.abs(labelPos[0] - pos[l3]) > 0.08 ||
        Math.abs(labelPos[1] - pos[l3 + 1]) > 0.08 ||
        Math.abs(labelPos[2] - pos[l3 + 2]) > 0.08
      ) {
        setLabelPos([pos[l3], pos[l3 + 1] + 0.45, pos[l3 + 2]]);
      }
    } else if (labelPos !== null) {
      setLabelPos(null);
    }

    // 7. Throttled Dev-only diagnostics telemetry (2 Hz)
    if (import.meta.env.DEV && onDevStats && stats) {
      const now = performance.now();
      if (now - lastDiagEmitRef.current > 500) {
        lastDiagEmitRef.current = now;
        const b = graphSimulationStore.computeBounds3D();
        onDevStats({
          ...stats,
          fps: Math.round(1 / Math.max(0.001, delta)),
          camDist: Number(camDist.toFixed(1)),
          renderedNodes: count,
          renderedEdges,
          bundledSpokes,
          boundsRadius: Number(b.radius.toFixed(1)),
          avgSpacing: b.avgSpacing,
        });
      }
    }
  });

  const makeHandlers = (indices: number[]) => ({
    onClick: (event: ThreeEvent<MouseEvent>) => {
      event.stopPropagation();
      const local = event.instanceId;
      if (local !== undefined && indices[local] !== undefined) {
        const node = nodes[indices[local]];
        if (node) onSelectNode(node);
      }
    },
    onPointerMove: (event: ThreeEvent<PointerEvent>) => {
      event.stopPropagation();
      const local = event.instanceId;
      if (local !== undefined && indices[local] !== undefined && indices[local] !== hoveredIdx) {
        setHoveredIdx(indices[local]);
      }
    },
    onPointerOut: () => setHoveredIdx(null),
  });

  const activeLabelNode =
    hoveredIdx !== null ? nodes[hoveredIdx] : selectedIdx >= 0 ? nodes[selectedIdx] : null;

  return (
    <>
      <color attach="background" args={["#07080d"]} />
      <fogExp2 attach="fog" args={["#07080d", 0.0042]} />

      {/* Sculpted atmospheric 3-point lighting for dimensional depth */}
      <ambientLight intensity={0.62} color="#cbd5e1" />
      <directionalLight position={[24, 32, 24]} intensity={1.45} color="#f8fafc" />
      <directionalLight position={[-28, -18, -24]} intensity={0.85} color="#60a5fa" />
      <pointLight position={[0, 12, 20]} intensity={0.72} color="#93c5fd" distance={110} />

      <AtmosphericStarfield />

      {edges.length > 0 && (
        <lineSegments geometry={edgeGeometry}>
          <lineBasicMaterial vertexColors transparent opacity={0.46} depthWrite={false} />
        </lineSegments>
      )}

      {!reducedMotion && edges.length > 0 && (
        <instancedMesh ref={pulsesRef} args={[undefined, undefined, MAX_PULSES]}>
          <sphereGeometry args={[1, 8, 8]} />
          <meshBasicMaterial color="#93c5fd" transparent opacity={0.75} depthWrite={false} />
        </instancedMesh>
      )}

      {/* 5 Category-Distinct GPU-Instanced Node Geometries */}
      {buckets.rule.length > 0 && (
        <instancedMesh
          ref={ruleMeshRef}
          args={[undefined, undefined, buckets.rule.length]}
          {...makeHandlers(buckets.rule)}
        >
          <sphereGeometry args={[1, 16, 16]} />
          <meshStandardMaterial roughness={0.28} metalness={0.24} emissive="#1e3a8a" emissiveIntensity={0.22} />
        </instancedMesh>
      )}

      {buckets.causal.length > 0 && (
        <instancedMesh
          ref={causalMeshRef}
          args={[undefined, undefined, buckets.causal.length]}
          {...makeHandlers(buckets.causal)}
        >
          <icosahedronGeometry args={[1, 0]} />
          <meshStandardMaterial roughness={0.2} metalness={0.35} emissive="#0284c7" emissiveIntensity={0.38} />
        </instancedMesh>
      )}

      {buckets.skill.length > 0 && (
        <instancedMesh
          ref={skillMeshRef}
          args={[undefined, undefined, buckets.skill.length]}
          {...makeHandlers(buckets.skill)}
        >
          <octahedronGeometry args={[1, 0]} />
          <meshStandardMaterial roughness={0.22} metalness={0.32} emissive="#0369a1" emissiveIntensity={0.32} />
        </instancedMesh>
      )}

      {buckets.note.length > 0 && (
        <instancedMesh
          ref={noteMeshRef}
          args={[undefined, undefined, buckets.note.length]}
          {...makeHandlers(buckets.note)}
        >
          <dodecahedronGeometry args={[1, 0]} />
          <meshStandardMaterial roughness={0.3} metalness={0.2} emissive="#5b21b6" emissiveIntensity={0.3} />
        </instancedMesh>
      )}

      {buckets.dream.length > 0 && (
        <instancedMesh
          ref={dreamMeshRef}
          args={[undefined, undefined, buckets.dream.length]}
          {...makeHandlers(buckets.dream)}
        >
          <torusGeometry args={[0.82, 0.28, 10, 20]} />
          <meshStandardMaterial roughness={0.26} metalness={0.25} emissive="#6d28d9" emissiveIntensity={0.35} />
        </instancedMesh>
      )}

      {/* Restrained orbital halo ring around selected / hovered node */}
      <mesh ref={haloRef} visible={false}>
        <ringGeometry args={[0.4, 0.47, 32]} />
        <meshBasicMaterial color="#93c5fd" transparent opacity={0.8} side={THREE.DoubleSide} depthWrite={false} />
      </mesh>

      {activeLabelNode && labelPos && (
        <Html position={labelPos} distanceFactor={13} center style={{ pointerEvents: "none" }}>
          <div className="whitespace-nowrap rounded-lg border border-[var(--border-default)] bg-[#0b0d14]/94 px-2.5 py-1 font-mono text-[11px] text-[var(--text-primary)] shadow-xl backdrop-blur-md">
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
        autoRotate={!reducedMotion && !paused && hoveredIdx === null && selectedIdx < 0}
        autoRotateSpeed={0.22}
        enableDamping={!reducedMotion}
        dampingFactor={0.065}
        minDistance={3.2}
        maxDistance={Math.max(75, graphSimulationStore.universeRadius * 3.8)}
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
  const [paused, setPaused] = React.useState(false);
  const [resetSignal, setResetSignal] = React.useState(0);
  const [devStats, setDevStats] = React.useState<DevDiagnostics3D | null>(null);
  const savedCam = graphSimulationStore.camera3D.position;

  return (
    <div className="relative h-full w-full">
      <CanvasErrorBoundary onError={onError}>
        <Canvas
          dpr={[1, 2]}
          camera={{ position: savedCam, fov: 45, near: 0.1, far: 360 }}
          gl={{ antialias: true, powerPreference: "high-performance" }}
        >
          <ConstellationScene3D
            {...sceneProps}
            paused={paused}
            resetSignal={resetSignal}
            onDevStats={import.meta.env.DEV ? setDevStats : undefined}
          />
        </Canvas>
      </CanvasErrorBoundary>

      {/* Clean minimal Pause/Resume + Reset Overview controls (zero physics sliders!) */}
      <div className="absolute right-3 bottom-12 z-10 flex items-center gap-1.5">
        <button
          type="button"
          onClick={() => setPaused((p) => !p)}
          title={paused ? "Resume living simulation" : "Pause simulation"}
          aria-label={paused ? "Resume simulation" : "Pause simulation"}
          className="inline-flex size-8 items-center justify-center rounded-lg border border-[var(--border-default)] bg-[#0b0d14]/88 text-[#cbd5e1] backdrop-blur-md transition-colors hover:border-[var(--accent-signal)]/50 hover:text-[var(--text-primary)]"
        >
          {paused ? <Play className="size-3.5" /> : <Pause className="size-3.5" />}
        </button>
        <button
          type="button"
          onClick={() => setResetSignal((n) => n + 1)}
          title="Return to overview camera"
          aria-label="Reset overview camera"
          className="inline-flex size-8 items-center justify-center rounded-lg border border-[var(--border-default)] bg-[#0b0d14]/88 text-[#cbd5e1] backdrop-blur-md transition-colors hover:border-[var(--accent-signal)]/50 hover:text-[var(--text-primary)]"
        >
          <RotateCcw className="size-3.5" />
        </button>
      </div>

      {/* Developer-Only Diagnostics HUD (stripped from production builds) */}
      {import.meta.env.DEV && devStats && (
        <div className="pointer-events-none absolute top-14 left-3 z-10 rounded-lg border border-amber-400/25 bg-[#0b0d14]/88 px-2.5 py-1.5 font-mono text-[10px] text-amber-200/90 backdrop-blur-md">
          DEV · {devStats.fps} FPS · nodes {devStats.renderedNodes}/{devStats.nodeCount} · edges{" "}
          {devStats.renderedEdges}/{devStats.edgeCount} (bundled {devStats.bundledSpokes}) · clusters{" "}
          {devStats.clusterCount} · maxDeg {devStats.maxDegree} · R={devStats.boundsRadius}u · spacing{" "}
          {devStats.avgSpacing}u · {devStats.tier} · {devStats.lastStepMs.toFixed(2)}ms · z={devStats.camDist}
        </div>
      )}
    </div>
  );
}

export default NeuralConstellation3D;
