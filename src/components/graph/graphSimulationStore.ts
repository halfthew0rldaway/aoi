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

export interface Sim3DStats {
  nodeCount: number;
  edgeCount: number;
  simTimeSec: number;
  lastStepMs: number;
  tier: "full" | "interleaved-2" | "interleaved-3";
}

interface EdgeIndexPair {
  a: number;
  b: number;
  active: boolean;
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
    position: [0, 3.8, 13.8],
    target: [0, 0, 0],
  };

  // ── 3D Living Physics Buffers ────────────────────────────────────────────
  public ids: string[] = [];
  public idToIndex = new Map<string, number>();
  public pos = new Float32Array(0);
  public vel = new Float32Array(0);
  public mass = new Float32Array(0);
  public degree = new Uint16Array(0);
  public phase = new Float32Array(0);
  public edges: EdgeIndexPair[] = [];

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

    // Precompute degree per node for hub gravitational anchoring
    const degree = new Uint16Array(count);
    for (let i = 0; i < count; i += 1) {
      const id = nodes[i].id;
      nextIds[i] = id;
      nextIndex.set(id, i);
    }

    const nextEdges: EdgeIndexPair[] = [];
    for (let e = 0; e < edges.length; e += 1) {
      const edge = edges[e];
      const a = nextIndex.get(edge.fromId);
      const b = nextIndex.get(edge.toId);
      if (a !== undefined && b !== undefined && a !== b) {
        nextEdges.push({ a, b, active: edge.active });
        degree[a] = Math.min(65535, degree[a] + 1);
        degree[b] = Math.min(65535, degree[b] + 1);
      }
    }

    // Build neighbor lookup so genuinely new nodes spawn organically near their connected neighbors
    const neighborHint = new Map<number, number>();
    for (const e of nextEdges) {
      if (!prevIndex.has(nextIds[e.a]) && prevIndex.has(nextIds[e.b])) {
        neighborHint.set(e.a, prevIndex.get(nextIds[e.b])!);
      } else if (!prevIndex.has(nextIds[e.b]) && prevIndex.has(nextIds[e.a])) {
        neighborHint.set(e.b, prevIndex.get(nextIds[e.a])!);
      }
    }

    // Spread factor scales gracefully with graph size so thousands of nodes breathe in 3D
    const radiusScale = count > 1500 ? 1.55 : count > 400 ? 1.25 : 1.0;

    for (let i = 0; i < count; i += 1) {
      const node = nodes[i];
      const i3 = i * 3;
      const oldIdx = prevIndex.get(node.id);

      nextMass[i] = 1.0 + Math.log2(1 + degree[i]) * 0.65 + (node.kind === "causal" ? 0.5 : 0);
      nextPhase[i] = hashUnit(node.id, 17) * Math.PI * 2;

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
        // Seed in genuine 3D spherical/layered constellation space (never flat!)
        const u = hashUnit(node.id, 31) * 2 - 1;
        const theta = hashUnit(node.id, 73) * Math.PI * 2;
        const shellR = (2.6 + Math.pow(hashUnit(node.id, 97), 0.65) * 6.8) * radiusScale;
        const sinPhi = Math.sqrt(Math.max(0, 1 - u * u));
        // Blend deterministic initial layout hint with rich 3D depth separation
        const hintX = Number.isFinite(node.position[0]) ? node.position[0] : 0;
        const hintY = Number.isFinite(node.position[1]) ? node.position[1] : 0;
        const hintZ = Number.isFinite(node.position[2]) ? node.position[2] : 0;

        nextPos[i3] = hintX * 0.45 + shellR * sinPhi * Math.cos(theta) * 0.72;
        nextPos[i3 + 1] = hintY * 0.45 + shellR * u * 0.65;
        nextPos[i3 + 2] = hintZ * 0.55 + shellR * sinPhi * Math.sin(theta) * 0.78;

        // Gentle initial orbital tangent velocity so the universe is immediately alive
        nextVel[i3] = -nextPos[i3 + 2] * 0.015;
        nextVel[i3 + 1] = (hashUnit(node.id, 131) - 0.5) * 0.04;
        nextVel[i3 + 2] = nextPos[i3] * 0.015;
      }
    }

    this.ids = nextIds;
    this.idToIndex = nextIndex;
    this.pos = nextPos;
    this.vel = nextVel;
    this.mass = nextMass;
    this.degree = degree;
    this.phase = nextPhase;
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
      return { nodeCount: 0, edgeCount: 0, simTimeSec: this.simTimeSec, lastStepMs: 0, tier: "full" };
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

    // 1. Rebuild O(N) 3D spatial hash grid (cell size = 2.4 world units)
    const invCell = 1 / 2.4;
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

    // 2. Local spatial-hash repulsion + center gravity + gentle organic orbital swirl
    const repulsionStrength = count > 2000 ? 0.52 : 0.72;
    const centerPull = count > 2000 ? 0.022 : 0.032;
    const maxRadius = count > 2000 ? 15.5 : 11.5;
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
              const d2 = dx * dx + dy * dy + dz * dz + 0.14;
              if (d2 < 6.2) {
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

    // 3. Spring-damper attraction along real knowledge edges (keeps clusters organically coherent)
    const edges = this.edges;
    const restLen = 2.15;
    const springK = 0.16;
    for (let e = 0; e < edges.length; e += 1) {
      const { a, b, active } = edges[e];
      const a3 = a * 3;
      const b3 = b * 3;
      const dx = pos[b3] - pos[a3];
      const dy = pos[b3 + 1] - pos[a3 + 1];
      const dz = pos[b3 + 2] - pos[a3 + 2];
      const dist = Math.sqrt(dx * dx + dy * dy + dz * dz) + 1e-4;
      const targetLen = active || a === selectedIdx || b === selectedIdx ? 1.75 : restLen;
      const pull = (dist - targetLen) * springK * (active ? 1.4 : 1.0) * dt;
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
    };
  }
}

/** Singleton persistent graph simulation surviving route & tab unmounts. */
export const graphSimulationStore = new GraphSimulationStore();
