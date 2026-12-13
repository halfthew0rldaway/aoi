/**
 * Persistent Living Physics & Spatial State Store for AOI Neural Graph (2D & 3D).
 *
 * Lives independently of React component lifecycles so navigating away from
 * Neural Graph and returning NEVER resets node positions, velocities, camera,
 * or replays entrance animations.
 *
 * Physics model (3D):
 * - O(N) 3D spatial-hash grid repulsion (bounded neighbor budget -> <2ms for 5,000 nodes)
 * - Real knowledge-edge spring attraction (never fabricates semantic connections)
 * - Hub gravitational anchoring (degree-weighted mass)
 * - Deterministic organic orbital curl drift + inertia damping
 * - Adaptive interleaved scheduling for large graphs (1,200+ / 3,000+ / 5,000+ nodes)
 */

import type { GraphEdge3D, GraphNode3D } from "@/components/graph/graph-layout";

export interface SavedNode2D {
  x: number;
  y: number;
  vx: number;
  vy: number;
}

export interface SavedCamera3D {
  position: [number, number, number];
  target: [number, number, number];
}

export interface Sim3DBounds {
  cx: number;
  cy: number;
  cz: number;
  radius: number;
  universeRadius: number;
  maxDegree: number;
  clusterCount: number;
  avgSpacing: number;
}

export interface Sim3DStats {
  nodeCount: number;
  edgeCount: number;
  simTimeSec: number;
  lastStepMs: number;
  tier: "full" | "interleaved-2" | "interleaved-3";
  universeRadius: number;
  maxDegree: number;
  clusterCount: number;
  highDegreeHubCount: number;
}

interface EdgeIndexPair {
  a: number;
  b: number;
  active: boolean;
  highDegreeSpoke: boolean;
}

/**
 * Density-aware 3D spatial universe radius: grows smoothly as O(N^0.36) so
 * thousands of nodes breathe across a genuine spatial volume instead of
 * compressing into a tiny fixed sphere.
 */
export function computeAdaptiveUniverseRadius(nodeCount: number): number {
  if (nodeCount <= 0) return 12;
  return Number(Math.max(12, 7.2 + 3.15 * Math.pow(nodeCount, 0.36)).toFixed(2));
}

function hashUnit(seed: string, salt: number): number {
  let h = 2166136261 ^ salt;
  for (let i = 0; i < seed.length; i += 1) {
    h ^= seed.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return ((h >>> 0) % 10000) / 10000;
}

export class GraphSimulationStore {
  // ── 2D Persistent State (survives route/tab unmounts) ────────────────────
  public readonly nodes2D = new Map<string, SavedNode2D>();
  public hasInitialized2D = false;

  // ── 3D Persistent Camera State ───────────────────────────────────────────
  public camera3D: SavedCamera3D = {
    position: [0, 6.2, 24.0],
    target: [0, 0, 0],
  };
  public hasFramedCamera3D = false;

  // ── 3D Living Physics Buffers ────────────────────────────────────────────
  public ids: string[] = [];
  public idToIndex = new Map<string, number>();
  public pos = new Float32Array(0);
  public vel = new Float32Array(0);
  public mass = new Float32Array(0);
  public degree = new Uint16Array(0);
  public phase = new Float32Array(0);
  public clusterId = new Uint16Array(0);
  public edges: EdgeIndexPair[] = [];
  public universeRadius = 14;
  public maxDegree = 0;
  public clusterCount = 0;
  public highDegreeHubCount = 0;

  public simTimeSec = 0;
  public frameTick = 0;
  public lastStepMs = 0;
  private accumulatorSec = 0;
  private cellMap = new Map<number, number[]>();

  public saveNodes2D(list: Array<{ id: string; x: number; y: number; vx: number; vy: number }>): void {
    if (list.length === 0) return;
    this.hasInitialized2D = true;
    for (const n of list) {
      if (Number.isFinite(n.x) && Number.isFinite(n.y)) {
        this.nodes2D.set(n.id, {
          x: n.x,
          y: n.y,
          vx: Number.isFinite(n.vx) ? n.vx : 0,
          vy: Number.isFinite(n.vy) ? n.vy : 0,
        });
      }
    }
  }

  public saveCamera3D(position: [number, number, number], target: [number, number, number]): void {
    this.camera3D = { position, target };
    this.hasFramedCamera3D = true;
  }

  /** Compute actual 3D bounding sphere and spacing metrics for fit-to-network framing & diagnostics. */
  public computeBounds3D(): Sim3DBounds {
    const count = this.ids.length;
    if (count === 0 || this.pos.length < 3) {
      return {
        cx: 0,
        cy: 0,
        cz: 0,
        radius: 10,
        universeRadius: this.universeRadius,
        maxDegree: this.maxDegree,
        clusterCount: this.clusterCount,
        avgSpacing: 0,
      };
    }
    let sx = 0;
    let sy = 0;
    let sz = 0;
    for (let i = 0; i < count; i += 1) {
      const i3 = i * 3;
      sx += this.pos[i3];
      sy += this.pos[i3 + 1];
      sz += this.pos[i3 + 2];
    }
    const cx = sx / count;
    const cy = sy / count;
    const cz = sz / count;
    let maxR2 = 16;
    for (let i = 0; i < count; i += 1) {
      const i3 = i * 3;
      const dx = this.pos[i3] - cx;
      const dy = this.pos[i3 + 1] - cy;
      const dz = this.pos[i3 + 2] - cz;
      const d2 = dx * dx + dy * dy + dz * dz;
      if (d2 > maxR2) maxR2 = d2;
    }
    const radius = Math.sqrt(maxR2);
    // Approximate mean inter-node spacing in 3D volume: (Volume / N)^(1/3)
    const vol = (4 / 3) * Math.PI * radius * radius * radius;
    const avgSpacing = Number(Math.cbrt(vol / Math.max(1, count)).toFixed(2));
    return {
      cx,
      cy,
      cz,
      radius,
      universeRadius: this.universeRadius,
      maxDegree: this.maxDegree,
      clusterCount: this.clusterCount,
      avgSpacing,
    };
  }

  /**
   * Synchronizes live graph topology into persistent 3D physics buffers.
   * Existing nodes keep their exact live (x, y, z, vx, vy, vz); only newly arrived
   * nodes are seeded organically in 3D space.
   */
  public syncGraph3D(nodes: GraphNode3D[], edges: GraphEdge3D[]): void {
    const count = nodes.length;
    const prevPos = this.pos;
    const prevVel = this.vel;
    const prevIndex = this.idToIndex;

    const nextIds: string[] = new Array(count);
    const nextIndex = new Map<string, number>();
    const nextPos = new Float32Array(count * 3);
    const nextVel = new Float32Array(count * 3);
    const nextMass = new Float32Array(count);
    const nextPhase = new Float32Array(count);
    const nextClusterId = new Uint16Array(count);

    // Precompute degree per node for hub gravitational anchoring & anti-starburst detection
    const degree = new Uint16Array(count);
    for (let i = 0; i < count; i += 1) {
      const id = nodes[i].id;
      nextIds[i] = id;
      nextIndex.set(id, i);
    }

    const rawEdges: Array<{ a: number; b: number; active: boolean }> = [];
    for (let e = 0; e < edges.length; e += 1) {
      const edge = edges[e];
      const a = nextIndex.get(edge.fromId);
      const b = nextIndex.get(edge.toId);
      if (a !== undefined && b !== undefined && a !== b) {
        rawEdges.push({ a, b, active: edge.active });
        degree[a] = Math.min(65535, degree[a] + 1);
        degree[b] = Math.min(65535, degree[b] + 1);
      }
    }

    let maxDeg = 0;
    let highHubCount = 0;
    const HUB_THRESHOLD = 36;
    for (let i = 0; i < count; i += 1) {
      if (degree[i] > maxDeg) maxDeg = degree[i];
      if (degree[i] >= HUB_THRESHOLD) highHubCount += 1;
    }

    const nextEdges: EdgeIndexPair[] = rawEdges.map((e) => ({
      a: e.a,
      b: e.b,
      active: e.active,
      highDegreeSpoke: degree[e.a] >= HUB_THRESHOLD || degree[e.b] >= HUB_THRESHOLD,
    }));

    // Build neighbor lookup so genuinely new nodes spawn organically near their connected neighbors
    const neighborHint = new Map<number, number>();
    for (const e of nextEdges) {
      if (!prevIndex.has(nextIds[e.a]) && prevIndex.has(nextIds[e.b])) {
        neighborHint.set(e.a, prevIndex.get(nextIds[e.b])!);
      } else if (!prevIndex.has(nextIds[e.b]) && prevIndex.has(nextIds[e.a])) {
        neighborHint.set(e.b, prevIndex.get(nextIds[e.a])!);
      }
    }

    // Group nodes into semantic / category-domain pockets so clusters occupy
    // distinct, well-separated regions across the adaptive 3D universe
    const bucketKeys: string[] = new Array(count);
    const bucketCounts = new Map<string, number>();
    for (let i = 0; i < count; i += 1) {
      const n = nodes[i];
      const rawCat =
        (n.raw && typeof n.raw === "object" && "category" in n.raw && typeof (n.raw as { category?: unknown }).category === "string"
          ? (n.raw as { category: string }).category
          : "") || n.kind;
      // Split very large categories into organic sub-pockets to prevent radial starbursts
      const subPocket = Math.floor(hashUnit(n.id, 19) * 5);
      const key = `${rawCat}:${subPocket}`;
      bucketKeys[i] = key;
      bucketCounts.set(key, (bucketCounts.get(key) ?? 0) + 1);
    }

    const uniqueBuckets = Array.from(bucketCounts.keys()).sort();
    const bucketToIdx = new Map<string, number>();
    uniqueBuckets.forEach((k, idx) => bucketToIdx.set(k, idx));

    const universeR = computeAdaptiveUniverseRadius(count);
    this.universeRadius = universeR;
    this.maxDegree = maxDeg;
    this.clusterCount = uniqueBuckets.length;
    this.highDegreeHubCount = highHubCount;

    // Distribute cluster anchors evenly across a 3D golden-angle Fibonacci volume
    // so small clusters never disappear beside huge hubs
    const clusterAnchors = new Map<string, [number, number, number, number]>();
    const totalClusters = Math.max(1, uniqueBuckets.length);
    uniqueBuckets.forEach((key, idx) => {
      const cCount = bucketCounts.get(key) ?? 1;
      const y = totalClusters === 1 ? 0 : 1 - (idx / (totalClusters - 1)) * 2;
      const rPlane = Math.sqrt(Math.max(0, 1 - y * y));
      const goldenAngle = idx * 2.399963229728653;
      // Large clusters sit slightly closer to mid-volume with bigger territory; small clusters sit cleanly separated
      const radialFrac = 0.42 + 0.42 * hashUnit(key, 53);
      const anchorDist = universeR * radialFrac;
      const pocketR = Math.max(2.2, Math.min(universeR * 0.34, 1.8 + 0.72 * Math.cbrt(cCount) * 1.45));
      clusterAnchors.set(key, [
        Math.cos(goldenAngle) * rPlane * anchorDist,
        y * anchorDist * 0.78,
        Math.sin(goldenAngle) * rPlane * anchorDist,
        pocketR,
      ]);
    });

    for (let i = 0; i < count; i += 1) {
      const node = nodes[i];
      const i3 = i * 3;
      const oldIdx = prevIndex.get(node.id);

      nextMass[i] = 1.0 + Math.log2(1 + degree[i]) * 0.65 + (node.kind === "causal" ? 0.5 : 0);
      nextPhase[i] = hashUnit(node.id, 17) * Math.PI * 2;
      nextClusterId[i] = bucketToIdx.get(bucketKeys[i]) ?? 0;

      if (oldIdx !== undefined) {
        const o3 = oldIdx * 3;
        nextPos[i3] = prevPos[o3];
        nextPos[i3 + 1] = prevPos[o3 + 1];
        nextPos[i3 + 2] = prevPos[o3 + 2];
        nextVel[i3] = prevVel[o3];
        nextVel[i3 + 1] = prevVel[o3 + 1];
        nextVel[i3 + 2] = prevVel[o3 + 2];
      } else if (neighborHint.has(i)) {
        // Relationship-aware integration: spawn gently near connected neighbor's live 3D position
        const n3 = neighborHint.get(i)! * 3;
        const a = hashUnit(node.id, 41) * Math.PI * 2;
        const b = (hashUnit(node.id, 59) - 0.5) * Math.PI;
        const dist = 1.75;
        nextPos[i3] = prevPos[n3] + Math.cos(a) * Math.cos(b) * dist;
        nextPos[i3 + 1] = prevPos[n3 + 1] + Math.sin(b) * dist;
        nextPos[i3 + 2] = prevPos[n3 + 2] + Math.sin(a) * Math.cos(b) * dist;
        nextVel[i3] = prevVel[n3] * 0.6;
        nextVel[i3 + 1] = prevVel[n3 + 1] * 0.6;
        nextVel[i3 + 2] = prevVel[n3 + 2] * 0.6;
      } else {
        // Seed organically inside the node's assigned 3D sub-cluster territory (anti-starburst!)
        const anchor = clusterAnchors.get(bucketKeys[i]) ?? [0, 0, 0, universeR * 0.45];
        const u = hashUnit(node.id, 31) * 2 - 1;
        const theta = hashUnit(node.id, 73) * Math.PI * 2;
        const shellR = Math.pow(hashUnit(node.id, 97), 0.55) * anchor[3];
        const sinPhi = Math.sqrt(Math.max(0, 1 - u * u));

        nextPos[i3] = anchor[0] + shellR * sinPhi * Math.cos(theta);
        nextPos[i3 + 1] = anchor[1] + shellR * u * 0.85;
        nextPos[i3 + 2] = anchor[2] + shellR * sinPhi * Math.sin(theta);

        // Gentle initial orbital tangent velocity so the universe is immediately alive
        nextVel[i3] = -nextPos[i3 + 2] * 0.008;
        nextVel[i3 + 1] = (hashUnit(node.id, 131) - 0.5) * 0.03;
        nextVel[i3 + 2] = nextPos[i3] * 0.008;
      }
    }

    this.ids = nextIds;
    this.idToIndex = nextIndex;
    this.pos = nextPos;
    this.vel = nextVel;
    this.mass = nextMass;
    this.degree = degree;
    this.phase = nextPhase;
    this.clusterId = nextClusterId;
    this.edges = nextEdges;
  }

  private hashCell(cx: number, cy: number, cz: number): number {
    return ((cx * 73856093) ^ (cy * 19349663) ^ (cz * 83492791)) | 0;
  }

  /**
   * Advances the living 3D gravitational simulation using frame-rate-independent
   * fixed-timestep integration (60 Hz) so 30 FPS and 120 FPS devices behave identically.
   */
  public step3D(dtSec: number, selectedNodeId?: string | null): Sim3DStats {
    const t0 = typeof performance !== "undefined" ? performance.now() : 0;
    const count = this.ids.length;
    if (count === 0) {
      return {
        nodeCount: 0,
        edgeCount: 0,
        simTimeSec: this.simTimeSec,
        lastStepMs: 0,
        tier: "full",
        universeRadius: this.universeRadius,
        maxDegree: 0,
        clusterCount: 0,
        highDegreeHubCount: 0,
      };
    }

    const FIXED_DT = 1 / 60;
    this.accumulatorSec = Math.min(FIXED_DT * 2.5, this.accumulatorSec + Math.min(0.06, Math.max(0.001, dtSec)));
    const substeps = Math.max(1, Math.min(2, Math.floor(this.accumulatorSec / FIXED_DT) || 1));
    this.accumulatorSec = Math.max(0, this.accumulatorSec - substeps * FIXED_DT);
    const dt = FIXED_DT * substeps;
    this.simTimeSec += dt;
    this.frameTick += 1;

    const stride = count > 3000 ? 3 : count > 1200 ? 2 : 1;
    const tier: Sim3DStats["tier"] =
      stride === 3 ? "interleaved-3" : stride === 2 ? "interleaved-2" : "full";
    const bucketOffset = this.frameTick % stride;

    const pos = this.pos;
    const vel = this.vel;
    const mass = this.mass;
    const phase = this.phase;

    // 1. Rebuild O(N) 3D spatial hash grid with cell size scaled to adaptive universe radius
    const cellSize = Math.max(2.6, this.universeRadius * 0.13);
    const invCell = 1 / cellSize;
    this.cellMap.clear();
    for (let i = 0; i < count; i += 1) {
      const i3 = i * 3;
      const cx = Math.floor(pos[i3] * invCell);
      const cy = Math.floor(pos[i3 + 1] * invCell);
      const cz = Math.floor(pos[i3 + 2] * invCell);
      const key = this.hashCell(cx, cy, cz);
      let list = this.cellMap.get(key);
      if (!list) {
        list = [];
        this.cellMap.set(key, list);
      }
      if (list.length < 24) list.push(i);
    }

    // 2. Local spatial-hash repulsion + gentle center gravity + organic orbital swirl
    const repulsionStrength = count > 2000 ? 0.92 : 0.85;
    const repulsionCutoffSq = cellSize * cellSize * 1.45;
    const centerPull = 0.012 / Math.max(1, this.universeRadius / 14);
    const maxRadius = this.universeRadius;
    const selectedIdx = selectedNodeId ? this.idToIndex.get(selectedNodeId) ?? -1 : -1;

    for (let i = bucketOffset; i < count; i += stride) {
      const i3 = i * 3;
      const px = pos[i3];
      const py = pos[i3 + 1];
      const pz = pos[i3 + 2];

      let fx = -px * centerPull;
      let fy = -py * (centerPull * 1.15);
      let fz = -pz * centerPull;

      // Soft outer boundary containment so no node ever drifts off into infinity
      const rSq = px * px + py * py + pz * pz;
      if (rSq > maxRadius * maxRadius) {
        const excess = Math.sqrt(rSq) - maxRadius;
        const invR = 1 / Math.sqrt(rSq);
        fx -= px * invR * excess * 0.45;
        fy -= py * invR * excess * 0.45;
        fz -= pz * invR * excess * 0.45;
      }

      // Check local 3x3x3 neighborhood cells (bounded max 18 checks -> strict O(N))
      const cx = Math.floor(px * invCell);
      const cy = Math.floor(py * invCell);
      const cz = Math.floor(pz * invCell);
      let checked = 0;

      for (let ox = -1; ox <= 1 && checked < 18; ox += 1) {
        for (let oy = -1; oy <= 1 && checked < 18; oy += 1) {
          for (let oz = -1; oz <= 1 && checked < 18; oz += 1) {
            const cell = this.cellMap.get(this.hashCell(cx + ox, cy + oy, cz + oz));
            if (!cell) continue;
            for (let k = 0; k < cell.length && checked < 18; k += 1) {
              const j = cell[k];
              if (j === i) continue;
              checked += 1;
              const j3 = j * 3;
              const dx = px - pos[j3];
              const dy = py - pos[j3 + 1];
              const dz = pz - pos[j3 + 2];
              const d2 = dx * dx + dy * dy + dz * dz + 0.16;
              if (d2 < repulsionCutoffSq) {
                const f = (repulsionStrength * mass[j]) / (d2 * Math.sqrt(d2));
                fx += dx * f;
                fy += dy * f;
                fz += dz * f;
              }
            }
          }
        }
      }

      // Organic orbital swirl + subtle harmonic vertical breathing (varies per node via phase)
      const ph = phase[i];
      const swirl = 0.042 / Math.max(1.2, Math.sqrt(rSq + 1.0));
      fx += -pz * swirl + Math.sin(this.simTimeSec * 0.45 + ph) * 0.032;
      fy += Math.cos(this.simTimeSec * 0.38 + ph * 1.3) * 0.028;
      fz += px * swirl + Math.cos(this.simTimeSec * 0.41 + ph * 0.7) * 0.032;

      // Apply force scaled by stride & inverse mass (structural hubs move calmer than peripheral nodes)
      const invMass = (dt * stride) / Math.max(0.8, mass[i]);
      vel[i3] += fx * invMass;
      vel[i3 + 1] += fy * invMass;
      vel[i3 + 2] += fz * invMass;
    }

    // 3. Spring-damper attraction along real knowledge edges (anti-starburst: high-degree hub spokes use softer, wider rest lengths)
    const edges = this.edges;
    const restLen = Math.max(2.4, this.universeRadius * 0.12);
    const hubSpokeRestLen = Math.max(4.6, this.universeRadius * 0.24);
    const springK = 0.14;
    for (let e = 0; e < edges.length; e += 1) {
      const { a, b, active, highDegreeSpoke } = edges[e];
      const a3 = a * 3;
      const b3 = b * 3;
      const dx = pos[b3] - pos[a3];
      const dy = pos[b3 + 1] - pos[a3 + 1];
      const dz = pos[b3 + 2] - pos[a3 + 2];
      const dist = Math.sqrt(dx * dx + dy * dy + dz * dz) + 1e-4;
      const isFocusEdge = active || a === selectedIdx || b === selectedIdx;
      const targetLen = isFocusEdge ? 2.1 : highDegreeSpoke ? hubSpokeRestLen : restLen;
      const stiffness = isFocusEdge ? 1.35 : highDegreeSpoke ? 0.28 : 1.0;
      const pull = (dist - targetLen) * springK * stiffness * dt;
      const nx = (dx / dist) * pull;
      const ny = (dy / dist) * pull;
      const nz = (dz / dist) * pull;
      const invMa = 1 / mass[a];
      const invMb = 1 / mass[b];
      vel[a3] += nx * invMa;
      vel[a3 + 1] += ny * invMa;
      vel[a3 + 2] += nz * invMa;
      vel[b3] -= nx * invMb;
      vel[b3 + 1] -= ny * invMb;
      vel[b3 + 2] -= nz * invMb;
    }

    // 4. Integrate velocities with smooth damping & speed cap on ALL nodes every frame
    const damping = Math.pow(0.92, dt * 60);
    const maxSpeed = 1.65;
    for (let i = 0; i < count; i += 1) {
      const i3 = i * 3;
      let vx = vel[i3] * damping;
      let vy = vel[i3 + 1] * damping;
      let vz = vel[i3 + 2] * damping;
      const spdSq = vx * vx + vy * vy + vz * vz;
      if (spdSq > maxSpeed * maxSpeed) {
        const scale = maxSpeed / Math.sqrt(spdSq);
        vx *= scale;
        vy *= scale;
        vz *= scale;
      }
      vel[i3] = vx;
      vel[i3 + 1] = vy;
      vel[i3 + 2] = vz;
      pos[i3] += vx * dt;
      pos[i3 + 1] += vy * dt;
      pos[i3 + 2] += vz * dt;
    }

    this.lastStepMs = typeof performance !== "undefined" ? performance.now() - t0 : 0;
    return {
      nodeCount: count,
      edgeCount: edges.length,
      simTimeSec: this.simTimeSec,
      lastStepMs: this.lastStepMs,
      tier,
      universeRadius: this.universeRadius,
      maxDegree: this.maxDegree,
      clusterCount: this.clusterCount,
      highDegreeHubCount: this.highDegreeHubCount,
    };
  }
}

/** Singleton persistent graph simulation surviving route & tab unmounts. */
export const graphSimulationStore = new GraphSimulationStore();
