import type {
  GraphEdge3D,
  GraphNode3D,
  GraphNodeKind,
} from "@/components/graph/graph-layout";

export type ObsidianNodeKind = GraphNodeKind | "hub";

export interface ObsidianSimNode {
  id: string;
  kind: ObsidianNodeKind;
  label: string;
  sublabel: string;
  x: number;
  y: number;
  vx: number;
  vy: number;
  degree: number;
  domainIndex?: number;
  driftPhase?: number;
  radius: number;
  highlighted: boolean;
  dim: boolean;
  sourceNode?: GraphNode3D | null;
  sourceNodeIndex?: number;
  connectedLabels: string[];
}

export interface ObsidianSimEdge {
  id: string;
  sourceId: string;
  targetId: string;
  relation: string;
  confidence: number;
  active: boolean;
  synthetic: boolean;
}

export interface ObsidianGraphConfig {
  showHubs: boolean;
  showCrossLinks: boolean;
  visibleGroups: Record<ObsidianNodeKind, boolean>;
}

export interface ForceParams {
  centerForce: number; // 0.01 .. 0.12
  repelForce: number; // 1200 .. 9000
  linkDistance: number; // 45 .. 160
}

export const DEFAULT_FORCE_PARAMS: ForceParams = {
  centerForce: 0.018,
  repelForce: 6800,
  linkDistance: 122,
};

const EXACT_REPULSION_NODE_LIMIT = 64;
const QUADTREE_BUCKET_SIZE = 4;
const QUADTREE_MAX_DEPTH = 20;
const BARNES_HUT_THETA = 0.72;
const MAX_CONNECTED_LABELS = 24;

export interface GraphStats {
  totalNodes: number;
  visibleNodes: number;
  totalConnections: number;
  visibleConnections: number;
  categoriesCount: number;
  isolatedNodes: number;
  selectedNodes: number;
  syntheticHubs: number;
}

export const OBSIDIAN_GROUP_META: readonly {
  kind: ObsidianNodeKind;
  label: string;
  color: string;
  glyph: "hub" | "dot" | "ring-dot" | "diamond" | "hollow";
}[] = [
  { kind: "hub", label: "Domain Hubs", color: "#60a5fa", glyph: "hub" },
  { kind: "rule", label: "Hermes Rules", color: "#e4e4e7", glyph: "dot" },
  { kind: "causal", label: "Causal Matrix", color: "#3b82f6", glyph: "ring-dot" },
  { kind: "skill", label: "Skills", color: "#2dd4bf", glyph: "diamond" },
  { kind: "dream", label: "Dreams", color: "#fbbf24", glyph: "hollow" },
  { kind: "note", label: "Notes / Kuliah", color: "#a78bfa", glyph: "dot" },
];

export const OBSIDIAN_GROUP_COLOR: Record<ObsidianNodeKind, string> = {
  hub: "#60a5fa",
  rule: "#e4e4e7",
  causal: "#3b82f6",
  skill: "#2dd4bf",
  dream: "#fbbf24",
  note: "#a78bfa",
};

interface DomainDef {
  id: string;
  label: string;
  keywords: string[];
}

export const DOMAIN_DEFS: readonly DomainDef[] = [
  {
    id: "hub:campus",
    label: "Campus & Kulon",
    keywords: [
      "campus",
      "kulon",
      "undira",
      "kuliah",
      "gmeet",
      "dosen",
      "handrie",
      "forum",
      "kuis",
      "tugas",
      "semester",
      "sks",
      "matkul",
      "uas",
      "uts",
      "jadwal",
      "akademik",
    ],
  },
  {
    id: "hub:health",
    label: "Health & Commute",
    keywords: [
      "weather_commute",
      "tidur",
      "sleep",
      "makan",
      "sirkadian",
      "berat",
      "health",
      "habit",
      "hujan",
      "pekayon",
      "cikarang",
      "commute",
      "riding",
      "motor",
      "lelah",
      "cuaca",
      "macet",
      "bmkg",
      "bekasi",
    ],
  },
  {
    id: "hub:gaming",
    label: "Gaming & Radar",
    keywords: [
      "gaming",
      "dota",
      "turbo",
      "gameradar",
      "steam",
      "epic",
      "wishlist",
      "deadlock",
      "esports",
      "valve",
      "fps",
    ],
  },
  {
    id: "hub:engineering",
    label: "Engineering & Dev",
    keywords: [
      "dev_tools",
      "engineering",
      "github",
      "ghradar",
      "pocketdock",
      "windows",
      "glass",
      "desktop",
      "router",
      "typescript",
      "react",
      "python",
      "fastapi",
      "vite",
      "docker",
      "git",
      "compiler",
      "refactor",
      "debug",
      "frontend",
      "backend",
      "cli",
      "code",
      "sdk",
    ],
  },
  {
    id: "hub:ops",
    label: "Ops & Protocol",
    keywords: [
      "infra_security",
      "protocol",
      "ghost",
      "afterhours",
      "sentinel",
      "beszel",
      "ariaseta",
      "guard",
      "vetter",
      "security",
      "tailscale",
      "vps",
      "pulse",
      "situation",
      "stark",
      "systemd",
      "caddy",
      "ufw",
      "fail2ban",
      "ssh",
      "tunnel",
      "cloudflared",
      "firewall",
      "cve",
    ],
  },
  {
    id: "hub:cognition",
    label: "Cognition & Memory",
    keywords: [
      "council",
      "tier4",
      "knowledge",
      "dream",
      "memory",
      "hermes",
      "graph",
      "learn",
      "self-learning",
      "preference",
      "reflection",
      "second_brain",
      "obsidian",
      "brain_notes",
    ],
  },
  {
    id: "hub:silicon",
    label: "Silicon & Hardware",
    keywords: [
      "silicon",
      "nvidia",
      "amd",
      "radeon",
      "intel",
      "ryzen",
      "rdna",
      "ddr5",
      "ddr4",
      "dram",
      "hbm",
      "nand",
      "ssd",
      "nvme",
      "rtx",
      "tsmc",
      "am4",
      "am5",
      "gpu",
      "cpu",
      "vram",
      "cuda",
      "rocm",
      "semiconductor",
    ],
  },
  {
    id: "hub:ai",
    label: "AI & Research",
    keywords: [
      "ai_ml",
      "deepseek",
      "arxiv",
      "huggingface",
      "paper",
      "qwen",
      "llama",
      "benchmark",
      "weights",
      "rag",
      "agent",
      "llm",
      "transformer",
      "embedding",
      "onnx",
      "ocr",
      "gemini",
      "openai",
      "anthropic",
      "claude",
      "gpt",
      "vlm",
      "lora",
    ],
  },
  {
    id: "hub:politics",
    label: "Politics & Policy",
    keywords: [
      "indonesia_politics",
      "politics",
      "politik",
      "geopolitics",
      "dpr",
      "pemilu",
      "pilkada",
      "kpk",
      "kabinet",
      "menteri",
      "presiden",
      "prabowo",
      "kebijakan",
      "regulasi",
      "undang",
      "ruu",
      "mahkamah",
      "parlemen",
      "diplomacy",
      "election",
      "policy",
      "government",
      "pemerintah",
      "ikn",
      "apbn",
      "pajak",
    ],
  },
  {
    id: "hub:markets",
    label: "Crypto & Markets",
    keywords: [
      "crypto",
      "gold_markets",
      "bitcoin",
      "btc",
      "eth",
      "ethereum",
      "solana",
      "defi",
      "blockchain",
      "altcoin",
      "emas",
      "antam",
      "gold",
      "xau",
      "ihsg",
      "saham",
      "forex",
      "rupiah",
      "bi_rate",
      "inflation",
      "inflasi",
      "fed",
      "macro",
      "ekonomi",
      "economy",
      "market",
      "trading",
    ],
  },
  {
    id: "hub:indo_tech",
    label: "Indonesia Tech",
    keywords: [
      "indonesia_tech",
      "komdigi",
      "kominfo",
      "goto",
      "tokopedia",
      "telkom",
      "telkomsel",
      "indosat",
      "xl",
      "ojk",
      "qris",
      "fintech",
      "startup",
      "nusantara",
    ],
  },
  {
    id: "hub:general",
    label: "General & Context",
    keywords: [],
  },
];

const CATEGORY_TO_DOMAIN_ID: Record<string, string> = {
  campus: "hub:campus",
  undira: "hub:campus",
  kuliah: "hub:campus",
  kulon: "hub:campus",
  weather_commute: "hub:health",
  health: "hub:health",
  commute: "hub:health",
  gaming: "hub:gaming",
  dev_tools: "hub:engineering",
  engineering: "hub:engineering",
  coding: "hub:engineering",
  dev: "hub:engineering",
  infra_security: "hub:ops",
  infra: "hub:ops",
  ops: "hub:ops",
  security: "hub:ops",
  cognition: "hub:cognition",
  memory: "hub:cognition",
  "self-learning": "hub:cognition",
  preference: "hub:cognition",
  dream: "hub:cognition",
  goal: "hub:cognition",
  deadline: "hub:cognition",
  silicon: "hub:silicon",
  hardware: "hub:silicon",
  ai_ml: "hub:ai",
  ai: "hub:ai",
  research: "hub:ai",
  indonesia_politics: "hub:politics",
  politics: "hub:politics",
  politik: "hub:politics",
  geopolitics: "hub:politics",
  policy: "hub:politics",
  crypto: "hub:markets",
  gold_markets: "hub:markets",
  finance: "hub:markets",
  markets: "hub:markets",
  indonesia_tech: "hub:indo_tech",
};

const DOMAIN_BY_ID = new Map<string, DomainDef>(
  DOMAIN_DEFS.map((domain) => [domain.id, domain]),
);

function getDomainById(id: string): DomainDef {
  return DOMAIN_BY_ID.get(id) ?? DOMAIN_DEFS[DOMAIN_DEFS.length - 1];
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

const COMPILED_DOMAIN_MATCHERS: readonly {
  domain: DomainDef;
  matchers: RegExp[];
}[] = DOMAIN_DEFS.map((domain) => ({
  domain,
  matchers: domain.keywords.map((kw) => {
    const escaped = escapeRegExp(kw);
    return new RegExp(`(?:^|[^a-z0-9])${escaped}(?:$|[^a-z0-9])`, "i");
  }),
}));

const CROSS_LINK_TOKENS = [
  "kulon",
  "undira",
  "dota",
  "gameradar",
  "ghradar",
  "pocketdock",
  "commute",
  "health",
  "research",
  "council",
  "verify",
  "protocol",
  "windows",
  "glass",
  "github",
  "sleep",
  "tidur",
  "hujan",
  "nvidia",
  "amd",
  "intel",
  "ddr5",
  "ssd",
  "deepseek",
  "fedora",
  "politics",
  "crypto",
  "gold",
];

function hashAngle(seed: string): number {
  let hash = 2166136261;
  for (let i = 0; i < seed.length; i += 1) {
    hash ^= seed.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  return ((hash >>> 0) / 4294967296) * Math.PI * 2;
}

function extractRawMetadata(raw: unknown): {
  category: string;
  extraText: string;
} {
  if (!raw || typeof raw !== "object") {
    return { category: "", extraText: "" };
  }
  const obj = raw as Record<string, unknown>;
  const parts: string[] = [];

  for (const key of [
    "description",
    "lesson",
    "summary",
    "excerpt",
    "folder_label",
    "category",
  ]) {
    const val = obj[key];
    if (typeof val === "string" && val.trim().length > 0) {
      parts.push(val);
    }
  }

  if (Array.isArray(obj.tags)) {
    for (const tag of obj.tags) {
      if (typeof tag === "string" && tag.trim().length > 0) {
        parts.push(tag);
      }
    }
  }

  let category =
    typeof obj.category === "string" ? obj.category.trim().toLowerCase() : "";

  if (obj.canonical && typeof obj.canonical === "object") {
    const canon = obj.canonical as Record<string, unknown>;
    if (!category && typeof canon.category === "string") {
      category = canon.category.trim().toLowerCase();
    }
    if (typeof canon.personal_relevance === "string") {
      parts.push(canon.personal_relevance);
    }
  }

  return { category, extraText: parts.join(" ") };
}

function nodeSearchText(node: GraphNode3D): string {
  const { extraText } = extractRawMetadata(node.raw);
  return `${node.label} ${node.sublabel} ${extraText}`.toLowerCase();
}

export function classifyDomain(node: GraphNode3D): DomainDef {
  if (node.kind === "dream") {
    return getDomainById("hub:cognition");
  }

  const { category } = extractRawMetadata(node.raw);
  if (category && CATEGORY_TO_DOMAIN_ID[category]) {
    return getDomainById(CATEGORY_TO_DOMAIN_ID[category]);
  }

  const text = nodeSearchText(node);
  let best = getDomainById("hub:general");
  let bestScore = 0;

  for (const { domain, matchers } of COMPILED_DOMAIN_MATCHERS) {
    if (domain.id === "hub:general") continue;
    let score = 0;
    for (const matcher of matchers) {
      if (matcher.test(text)) {
        score += 1;
      }
    }
    if (score > bestScore) {
      bestScore = score;
      best = domain;
    }
  }
  return best;
}

export function buildObsidianGraph(
  sourceNodes: GraphNode3D[],
  sourceEdges: GraphEdge3D[],
  config: ObsidianGraphConfig,
): { nodes: ObsidianSimNode[]; edges: ObsidianSimEdge[] } {
  const simNodes: ObsidianSimNode[] = [];
  const simEdges: ObsidianSimEdge[] = [];
  const nodeMap = new Map<string, ObsidianSimNode>();
  const edgeKeys = new Set<string>();
  const nodeDomains = new Map<string, DomainDef>();
  const domainCounts = new Map<string, number>();
  for (const node of sourceNodes) {
    if (!config.visibleGroups[node.kind]) continue;
    const domain = classifyDomain(node);
    nodeDomains.set(node.id, domain);
    domainCounts.set(domain.id, (domainCounts.get(domain.id) ?? 0) + 1);
  }
  const orderedDomains = DOMAIN_DEFS.filter((domain) => (domainCounts.get(domain.id) ?? 0) > 0);
  // Adaptive non-overlapping domain circle-packing:
  // Large domains (e.g. 2,351 nodes) receive proportional spatial territory
  // while small clusters remain cleanly separated and discoverable.
  const clusterCenters = new Map<string, { x: number; y: number; index: number; radius: number; count: number }>();
  const sortedBySize = [...orderedDomains].sort(
    (a, b) => (domainCounts.get(b.id) ?? 0) - (domainCounts.get(a.id) ?? 0),
  );
  const placed: Array<{ id: string; x: number; y: number; radius: number; index: number; count: number }> = [];
  sortedBySize.forEach((domain, rank) => {
    const count = domainCounts.get(domain.id) ?? 1;
    // Density-aware radius with NO cramped 240px ceiling
    const clusterR = Math.max(62, 46 + 20.5 * Math.sqrt(count));
    const domainIdx = orderedDomains.findIndex((d) => d.id === domain.id);
    if (rank === 0) {
      placed.push({ id: domain.id, x: 0, y: 0, radius: clusterR, index: domainIdx, count });
    } else {
      // Spiral outward from origin until this cluster has clean margin from every placed cluster
      const baseAngle = hashAngle(domain.id + ":pack");
      let bestX = 0;
      let bestY = 0;
      let found = false;
      for (let step = 1; step <= 180; step += 1) {
        const angle = baseAngle + step * 0.52;
        const dist = 70 + step * 26;
        const cx = Math.cos(angle) * dist;
        const cy = Math.sin(angle) * dist;
        const overlaps = placed.some((p) => {
          const minSep = p.radius + clusterR + 95;
          const dx = cx - p.x;
          const dy = cy - p.y;
          return dx * dx + dy * dy < minSep * minSep;
        });
        if (!overlaps) {
          bestX = cx;
          bestY = cy;
          found = true;
          break;
        }
      }
      if (!found) {
        const fallbackDist = (placed[0]?.radius ?? 220) + clusterR + 180 + rank * 85;
        bestX = Math.cos(baseAngle) * fallbackDist;
        bestY = Math.sin(baseAngle) * fallbackDist;
      }
      placed.push({ id: domain.id, x: bestX, y: bestY, radius: clusterR, index: domainIdx, count });
    }
  });
  // Recenter packed clusters around (0, 0) for balanced global overview framing
  if (placed.length > 1) {
    let avgX = 0;
    let avgY = 0;
    for (const p of placed) {
      avgX += p.x;
      avgY += p.y;
    }
    avgX /= placed.length;
    avgY /= placed.length;
    for (const p of placed) {
      p.x -= avgX;
      p.y -= avgY;
    }
  }
  for (const p of placed) {
    clusterCenters.set(p.id, { x: p.x, y: p.y, index: p.index, radius: p.radius, count: p.count });
  }

  const hasAnyDim = sourceNodes.some((n) => n.dim);

  const addEdge = (edge: ObsidianSimEdge) => {
    const key =
      edge.sourceId < edge.targetId
        ? `${edge.sourceId}::${edge.targetId}`
        : `${edge.targetId}::${edge.sourceId}`;
    if (edge.sourceId === edge.targetId) return;
    if (edgeKeys.has(key) && edge.synthetic) return;
    edgeKeys.add(key);
    simEdges.push(edge);
  };

  // 1. Add visible real nodes seeded into anti-starburst sub-pockets inside each domain territory
  for (const node of sourceNodes) {
    if (!config.visibleGroups[node.kind]) continue;
    const angle = hashAngle(node.id);
    const domain = nodeDomains.get(node.id);
    const center = domain && clusterCenters.get(domain.id);
    let sx = 0;
    let sy = 0;
    if (center) {
      if (center.count > 90) {
        // Partition huge domains (e.g. 2,351 nodes) into 7 organic satellite sub-pockets
        // so nodes form readable subclusters instead of a single radial starburst
        const pocketCount = Math.min(9, Math.max(5, Math.round(Math.sqrt(center.count) / 6)));
        const pocketIdx = Math.floor((hashAngle(node.id + ":sub:" + node.kind) / (Math.PI * 2)) * pocketCount);
        const pocketAngle = (pocketIdx / pocketCount) * Math.PI * 2 + hashAngle(domain.id + ":rot") * 0.35;
        const pocketDist = center.radius * (0.34 + 0.36 * ((pocketIdx % 2) * 0.55 + 0.35));
        const px = center.x + Math.cos(pocketAngle) * pocketDist;
        const py = center.y + Math.sin(pocketAngle) * pocketDist;
        const localR = (center.radius * 0.34) * Math.sqrt((hashAngle(node.id + ":rad") / (Math.PI * 2)) || 0.12);
        sx = px + Math.cos(angle) * localR;
        sy = py + Math.sin(angle) * localR;
      } else {
        const radialUnit = Math.sqrt((hashAngle(node.id + ":rad") / (Math.PI * 2)) || 0.15);
        const spreadRadius = Math.max(22, center.radius * 0.88 * radialUnit);
        sx = center.x + Math.cos(angle) * spreadRadius;
        sy = center.y + Math.sin(angle) * spreadRadius;
      }
    } else {
      const spreadRadius = 110 + (hashAngle(node.id + ":d") / (Math.PI * 2)) * 180;
      sx = Math.cos(angle) * spreadRadius;
      sy = Math.sin(angle) * spreadRadius;
    }

    const simNode: ObsidianSimNode = {
      id: node.id,
      kind: node.kind,
      label: node.label,
      sublabel: node.sublabel,
      x: sx,
      y: sy,
      domainIndex: center?.index,
      driftPhase: angle,
      vx: 0,
      vy: 0,
      degree: 0,
      radius: 4.5,
      highlighted: node.highlighted,
      dim: node.dim,
      sourceNode: node,
      connectedLabels: [],
    };
    simNodes.push(simNode);
    nodeMap.set(simNode.id, simNode);
  }

  // 2. Add real causal edges first
  for (const edge of sourceEdges) {
    if (!nodeMap.has(edge.fromId) || !nodeMap.has(edge.toId)) continue;
    addEdge({
      id: edge.id,
      sourceId: edge.fromId,
      targetId: edge.toId,
      relation: edge.relation,
      confidence: edge.confidence,
      active: edge.active,
      synthetic: false,
    });
  }

  // 3. Domain Hubs & FRIDAY CORE (Obsidian hub-and-spoke topology)
  if (config.showHubs && config.visibleGroups.hub && simNodes.length > 0) {
    const coreHub: ObsidianSimNode = {
      id: "hub:core",
      kind: "hub",
      label: "FRIDAY CORE",
      sublabel: "Central index",
      x: 0,
      y: 0,
      driftPhase: 0,
      vx: 0,
      vy: 0,
      degree: 0,
      radius: 10,
      highlighted: false,
      dim: hasAnyDim,
      sourceNode: null,
      connectedLabels: [],
    };
    simNodes.push(coreHub);
    nodeMap.set(coreHub.id, coreHub);

    const activeDomainHubs = new Map<string, ObsidianSimNode>();
    const hasVisibleIncomingEdge = new Set<string>();
    for (const edge of sourceEdges) {
      if (nodeMap.has(edge.fromId) && nodeMap.has(edge.toId)) {
        hasVisibleIncomingEdge.add(edge.toId);
      }
    }

    for (const node of sourceNodes) {
      if (!nodeMap.has(node.id)) continue;
      const domain = nodeDomains.get(node.id) ?? classifyDomain(node);
      const center = clusterCenters.get(domain.id);
      let hub = activeDomainHubs.get(domain.id);
      if (!hub) {
        const domainIndex = DOMAIN_DEFS.findIndex((d) => d.id === domain.id);
        const angle = (domainIndex / DOMAIN_DEFS.length) * Math.PI * 2 - Math.PI / 2;
        hub = {
          id: domain.id,
          kind: "hub",
          label: domain.label,
          sublabel: "Domain cluster",
          x: center ? center.x : Math.cos(angle) * 145,
          y: center ? center.y : Math.sin(angle) * 115,
          domainIndex: center?.index,
          driftPhase: angle,
          vx: 0,
          vy: 0,
          degree: 0,
          radius: 7.5,
          highlighted: false,
          dim: hasAnyDim,
          sourceNode: null,
          connectedLabels: [],
        };
        activeDomainHubs.set(domain.id, hub);
        simNodes.push(hub);
        nodeMap.set(hub.id, hub);

        addEdge({
          id: `syn:core->${hub.id}`,
          sourceId: coreHub.id,
          targetId: hub.id,
          relation: "domain",
          confidence: 1,
          active: false,
          synthetic: true,
        });
      }

      // Link every rule, skill, dream, and causal root (no incoming causal edges) to its domain hub
      const isCausalNonRoot =
        node.kind === "causal" &&
        hasVisibleIncomingEdge.has(node.id);

      if (!isCausalNonRoot) {
        addEdge({
          id: `syn:${hub.id}->${node.id}`,
          sourceId: hub.id,
          targetId: node.id,
          relation: "contains",
          confidence: 0.7,
          active: false,
          synthetic: true,
        });
      }
    }
  }

  // 4. Semantic cross-links between nodes sharing domain tokens (creates authentic Obsidian web bridges)
  if (config.showCrossLinks && simNodes.length > 1) {
    const tokenIndex = new Map<string, string[]>();
    for (const node of sourceNodes) {
      if (!nodeMap.has(node.id)) continue;
      const text = nodeSearchText(node);
      for (const token of CROSS_LINK_TOKENS) {
        if (text.includes(token)) {
          const list = tokenIndex.get(token) ?? [];
          list.push(node.id);
          tokenIndex.set(token, list);
        }
      }
    }

    for (const [token, ids] of tokenIndex.entries()) {
      if (ids.length < 2) continue;
      // Chain or star conservatively (max 4 cross-links per token to avoid hairball)
      const anchor = ids[0];
      for (let i = 1; i < Math.min(ids.length, 5); i += 1) {
        addEdge({
          id: `syn:token:${token}:${anchor}->${ids[i]}`,
          sourceId: anchor,
          targetId: ids[i],
          relation: token,
          confidence: 0.45,
          active: false,
          synthetic: true,
        });
      }
    }
  }

  // 5. Compute degrees, neighbor labels, and Obsidian-style degree-scaled radii
  for (const edge of simEdges) {
    const src = nodeMap.get(edge.sourceId);
    const tgt = nodeMap.get(edge.targetId);
    if (!src || !tgt) continue;
    src.degree += 1;
    tgt.degree += 1;
    if (src.connectedLabels.length < MAX_CONNECTED_LABELS) {
      src.connectedLabels.push(tgt.label);
    }
    if (tgt.connectedLabels.length < MAX_CONNECTED_LABELS) {
      tgt.connectedLabels.push(src.label);
    }
  }

  for (const node of simNodes) {
    if (node.id === "hub:core") {
      node.radius = Math.min(14, 9.5 + Math.sqrt(node.degree) * 1.1);
    } else if (node.kind === "hub") {
      node.radius = Math.min(11, 6 + Math.sqrt(node.degree) * 1.2);
    } else {
      node.radius = Math.min(8.5, 3.4 + Math.sqrt(node.degree) * 1.35);
    }
  }

  return { nodes: simNodes, edges: simEdges };
}

export function computeGraphStats(
  sourceNodes: readonly GraphNode3D[],
  sourceEdges: readonly GraphEdge3D[],
  simNodes: readonly ObsidianSimNode[],
  simEdges: readonly ObsidianSimEdge[],
  selectedNodeId: string | null,
  isolatedHighlightIds?: ReadonlySet<string> | null,
): GraphStats {
  const uniqueRealIds = new Set<string>();
  const categories = new Set<string>();
  for (const node of sourceNodes) {
    if (node.kind === "hub") continue;
    if (!uniqueRealIds.has(node.id)) {
      uniqueRealIds.add(node.id);
      const dom = classifyDomain(node);
      categories.add(dom.id);
    }
  }

  const realEdgeKeys = new Set<string>();
  const connectedRealIds = new Set<string>();
  for (const edge of sourceEdges) {
    if (edge.fromId === edge.toId) continue;
    if (!uniqueRealIds.has(edge.fromId) || !uniqueRealIds.has(edge.toId)) continue;
    const key = edge.fromId < edge.toId ? `${edge.fromId}::${edge.toId}` : `${edge.toId}::${edge.fromId}`;
    if (!realEdgeKeys.has(key)) {
      realEdgeKeys.add(key);
      connectedRealIds.add(edge.fromId);
      connectedRealIds.add(edge.toId);
    }
  }

  let isolatedNodes = 0;
  for (const id of uniqueRealIds) {
    if (!connectedRealIds.has(id)) isolatedNodes += 1;
  }

  const visibleRealIds = new Set<string>();
  let syntheticHubs = 0;
  for (const sNode of simNodes) {
    if (sNode.kind === "hub") {
      syntheticHubs += 1;
    } else if (!isolatedHighlightIds || isolatedHighlightIds.has(sNode.id)) {
      visibleRealIds.add(sNode.id);
    }
  }

  const visibleEdgeKeys = new Set<string>();
  for (const sEdge of simEdges) {
    if (sEdge.synthetic) continue;
    if (!visibleRealIds.has(sEdge.sourceId) || !visibleRealIds.has(sEdge.targetId)) continue;
    const key = sEdge.sourceId < sEdge.targetId ? `${sEdge.sourceId}::${sEdge.targetId}` : `${sEdge.targetId}::${sEdge.sourceId}`;
    visibleEdgeKeys.add(key);
  }

  const selectedNodes = selectedNodeId && uniqueRealIds.has(selectedNodeId) ? 1 : 0;

  return {
    totalNodes: uniqueRealIds.size,
    visibleNodes: visibleRealIds.size,
    totalConnections: realEdgeKeys.size,
    visibleConnections: visibleEdgeKeys.size,
    categoriesCount: categories.size,
    isolatedNodes,
    selectedNodes,
    syntheticHubs,
  };
}

export function stepForceSimulation(
  nodes: ObsidianSimNode[],
  edges: ObsidianSimEdge[],
  params: ForceParams,
  alpha: number,
  pinnedNodeId: string | null,
  timeSec = 0,
): void {
  const count = nodes.length;
  if (count === 0) return;

  const nodeById = new Map<string, ObsidianSimNode>();
  for (const node of nodes) {
    nodeById.set(node.id, node);
  }

  // 1. Many-body repulsion (exact for small graphs, Barnes-Hut O(N log N) for larger graphs)
  if (count <= EXACT_REPULSION_NODE_LIMIT) {
    applyExactRepulsion(nodes, params, alpha, pinnedNodeId);
  } else {
    const tree = buildQuadTree(nodes);
    for (let i = 0; i < count; i += 1) {
      if (nodes[i].id !== pinnedNodeId) {
        applyBarnesHutRepulsion(tree, nodes, i, params, alpha);
      }
    }
  }

  // 2. Spring attraction along edges
  for (const edge of edges) {
    const a = nodeById.get(edge.sourceId);
    const b = nodeById.get(edge.targetId);
    if (!a || !b) continue;

    const dx = b.x - a.x;
    const dy = b.y - a.y;
    const dist = Math.sqrt(dx * dx + dy * dy) || 0.001;
    const ideal =
      a.id === "hub:core" || b.id === "hub:core"
        ? params.linkDistance * 1.15
        : edge.synthetic
          ? params.linkDistance * 0.92
          : params.linkDistance * 0.85;
    const stiffness = edge.synthetic ? 0.042 : 0.082;
    const displacement = dist - ideal;
    const force = displacement * stiffness * alpha;
    const fx = (dx / dist) * force;
    const fy = (dy / dist) * force;

    if (a.id !== pinnedNodeId) {
      a.vx += fx;
      a.vy += fy;
    }
    if (b.id !== pinnedNodeId) {
      b.vx -= fx;
      b.vy -= fy;
    }
  }

  // 3. Soft collision avoidance on immediate neighbors/nearby nodes + dynamic domain cohesion
  const domainSums = new Map<number, { sx: number; sy: number; n: number }>();
  for (let i = 0; i < count; i += 1) {
    const n = nodes[i];
    if (n.domainIndex !== undefined && n.kind !== "hub") {
      const cur = domainSums.get(n.domainIndex) ?? { sx: 0, sy: 0, n: 0 };
      cur.sx += n.x;
      cur.sy += n.y;
      cur.n += 1;
      domainSums.set(n.domainIndex, cur);
    }
  }

  // 4. Center gravity + soft cluster cohesion + subtle continuous organic breathing + velocity damping
  const damping = 0.84;
  for (let i = 0; i < count; i += 1) {
    const node = nodes[i];
    if (node.id === pinnedNodeId) {
      node.vx = 0;
      node.vy = 0;
      continue;
    }
    const gravity =
      node.id === "hub:core"
        ? params.centerForce * 1.65
        : node.kind === "hub"
          ? params.centerForce * 0.72
          : params.centerForce * 0.44;
    node.vx += -node.x * gravity * alpha;
    node.vy += -node.y * gravity * alpha;

    // Gentle pull toward emergent domain centroid (not a hardcoded circle)
    if (node.domainIndex !== undefined && node.kind !== "hub") {
      const centroid = domainSums.get(node.domainIndex);
      if (centroid && centroid.n > 1) {
        const cx = centroid.sx / centroid.n;
        const cy = centroid.sy / centroid.n;
        node.vx += (cx - node.x) * 0.0055 * alpha;
        node.vy += (cy - node.y) * 0.0055 * alpha;
      }
    }

    // Subtle continuous organic drift so the knowledge universe breathes rather than freezing dead
    if (timeSec > 0) {
      const phase = node.driftPhase ?? (i * 0.618);
      const driftAmp = node.kind === "hub" ? 0.032 : 0.058;
      node.vx += Math.cos(timeSec * 0.72 + phase) * driftAmp;
      node.vy += Math.sin(timeSec * 0.61 + phase * 1.37) * driftAmp;
    }

    node.vx *= damping;
    node.vy *= damping;

    const speed = Math.sqrt(node.vx * node.vx + node.vy * node.vy);
    if (speed > 26) {
      node.vx = (node.vx / speed) * 26;
      node.vy = (node.vy / speed) * 26;
    }

    node.x += node.vx;
    node.y += node.vy;
  }
}

interface QuadCell {
  minX: number;
  minY: number;
  halfSize: number;
  mass: number;
  maxRadius: number;
  centerX: number;
  centerY: number;
  points: number[] | null;
  children: [QuadCell | null, QuadCell | null, QuadCell | null, QuadCell | null] | null;
}

function createQuadCell(minX: number, minY: number, halfSize: number): QuadCell {
  return {
    minX,
    minY,
    halfSize,
    mass: 0,
    maxRadius: 0,
    centerX: 0,
    centerY: 0,
    points: [],
    children: null,
  };
}

function childIndex(cell: QuadCell, x: number, y: number): number {
  const midX = cell.minX + cell.halfSize;
  const midY = cell.minY + cell.halfSize;
  return (x >= midX ? 1 : 0) + (y >= midY ? 2 : 0);
}

function getOrCreateChild(cell: QuadCell, index: number): QuadCell {
  const children = cell.children!;
  const existing = children[index];
  if (existing) return existing;
  const half = cell.halfSize / 2;
  const minX = cell.minX + (index & 1 ? half : 0);
  const minY = cell.minY + (index & 2 ? half : 0);
  const child = createQuadCell(minX, minY, half);
  children[index] = child;
  return child;
}

function insertQuadPoint(
  cell: QuadCell,
  nodes: ObsidianSimNode[],
  index: number,
  depth: number,
): void {
  const point = nodes[index];
  const oldMass = cell.mass;
  const nextMass = oldMass + 1;
  cell.centerX = (cell.centerX * oldMass + point.x) / nextMass;
  cell.centerY = (cell.centerY * oldMass + point.y) / nextMass;
  cell.mass = nextMass;
  cell.maxRadius = Math.max(cell.maxRadius, point.radius);

  if (!cell.children) {
    const points = cell.points!;
    if (
      points.length < QUADTREE_BUCKET_SIZE ||
      depth >= QUADTREE_MAX_DEPTH ||
      cell.halfSize < 0.001
    ) {
      points.push(index);
      return;
    }

    cell.children = [null, null, null, null];
    cell.points = null;
    for (const previousIndex of points) {
      const previous = nodes[previousIndex];
      insertQuadPoint(
        getOrCreateChild(cell, childIndex(cell, previous.x, previous.y)),
        nodes,
        previousIndex,
        depth + 1,
      );
    }
  }

  insertQuadPoint(
    getOrCreateChild(cell, childIndex(cell, point.x, point.y)),
    nodes,
    index,
    depth + 1,
  );
}

function buildQuadTree(nodes: ObsidianSimNode[]): QuadCell {
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const node of nodes) {
    minX = Math.min(minX, node.x);
    minY = Math.min(minY, node.y);
    maxX = Math.max(maxX, node.x);
    maxY = Math.max(maxY, node.y);
  }

  const size = Math.max(1, maxX - minX, maxY - minY);
  const halfSize = size / 2 + 0.001;
  const root = createQuadCell((minX + maxX) / 2 - halfSize, (minY + maxY) / 2 - halfSize, halfSize);
  for (let i = 0; i < nodes.length; i += 1) {
    insertQuadPoint(root, nodes, i, 0);
  }
  return root;
}

function applyExactRepulsion(
  nodes: ObsidianSimNode[],
  params: ForceParams,
  alpha: number,
  pinnedNodeId: string | null,
): void {
  for (let i = 0; i < nodes.length; i += 1) {
    const a = nodes[i];
    for (let j = i + 1; j < nodes.length; j += 1) {
      const b = nodes[j];
      let dx = b.x - a.x;
      let dy = b.y - a.y;
      let distSq = dx * dx + dy * dy;
      if (distSq < 1) {
        dx = ((i % 7) - 3) * 0.5 || 0.35;
        dy = ((j % 7) - 3) * 0.5 || -0.35;
        distSq = dx * dx + dy * dy;
      }
      const dist = Math.sqrt(distSq);
      const minSep = (a.radius + b.radius) * 2.2;
      const force = (params.repelForce / Math.max(distSq, minSep * minSep)) * alpha;
      const fx = (dx / dist) * force;
      const fy = (dy / dist) * force;
      if (a.id !== pinnedNodeId) {
        a.vx -= fx;
        a.vy -= fy;
      }
      if (b.id !== pinnedNodeId) {
        b.vx += fx;
        b.vy += fy;
      }
    }
  }
}

function applyBarnesHutRepulsion(
  root: QuadCell,
  nodes: ObsidianSimNode[],
  targetIndex: number,
  params: ForceParams,
  alpha: number,
): void {
  const target = nodes[targetIndex];
  const stack: QuadCell[] = [root];
  const thetaSq = BARNES_HUT_THETA * BARNES_HUT_THETA;

  while (stack.length > 0) {
    const cell = stack.pop()!;
    if (cell.mass === 0) continue;

    if (cell.children) {
      const width = cell.halfSize * 2;
      const dx = cell.centerX - target.x;
      const dy = cell.centerY - target.y;
      const distSq = dx * dx + dy * dy;
      const containsTarget =
        target.x >= cell.minX &&
        target.x <= cell.minX + width &&
        target.y >= cell.minY &&
        target.y <= cell.minY + width;

      if (!containsTarget && distSq > 0 && (width * width) / distSq < thetaSq) {
        const minSep = (target.radius + cell.maxRadius) * 2.2;
        const dist = Math.sqrt(distSq);
        const force = (params.repelForce * cell.mass / Math.max(distSq, minSep * minSep)) * alpha;
        target.vx -= (dx / dist) * force;
        target.vy -= (dy / dist) * force;
        continue;
      }

      for (const child of cell.children) {
        if (child) stack.push(child);
      }
      continue;
    }

    for (const otherIndex of cell.points ?? []) {
      if (otherIndex === targetIndex) continue;
      const other = nodes[otherIndex];
      let dx = other.x - target.x;
      let dy = other.y - target.y;
      let distSq = dx * dx + dy * dy;
      if (distSq < 1) {
        dx = ((targetIndex % 7) - 3) * 0.5 || 0.35;
        dy = ((otherIndex % 7) - 3) * 0.5 || -0.35;
        distSq = dx * dx + dy * dy;
      }
      const dist = Math.sqrt(distSq);
      const minSep = (target.radius + other.radius) * 2.2;
      const force = (params.repelForce / Math.max(distSq, minSep * minSep)) * alpha;
      target.vx -= (dx / dist) * force;
      target.vy -= (dy / dist) * force;
    }
  }
}
