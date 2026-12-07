import { stripEmojis } from "@/lib/humanize";
import type {
  BrainNoteItem,
  CausalEdge,
  DreamEntry,
  KnowledgeFilter,
  MemoryGraphData,
  MemoryRule,
  SkillSummary,
} from "@/types/nexus";

export type GraphNodeKind = "rule" | "causal" | "skill" | "dream" | "hub" | "note";

export type HubNodeRaw = {
  label: string;
  connected: string[];
  degree: number;
};

export type CausalNodeRaw = {
  label: string;
  incoming: CausalEdge[];
  outgoing: CausalEdge[];
};

export type DreamEntryCompat = DreamEntry & {
  content?: string;
  items?: string[];
};

export type GraphNode3D = {
  id: string;
  kind: GraphNodeKind;
  label: string;
  sublabel: string;
  position: [number, number, number];
  highlighted: boolean;
  dim: boolean;
  raw?: unknown;
  rawRef?: unknown;
};

export type GraphEdge3D = {
  id: string;
  fromId: string;
  toId: string;
  from: [number, number, number];
  to: [number, number, number];
  relation: string;
  confidence: number;
  active: boolean;
};

export interface ConstellationLayoutOptions {
  filter?: KnowledgeFilter;
  matchedRuleIds?: number[];
  activeLabels?: Set<string>;
  activeEdgeKeys?: Set<string>;
  searchQuery?: string;
}

const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));

function hashUnit(seed: string): number {
  let hash = 2166136261;
  for (let i = 0; i < seed.length; i += 1) {
    hash ^= seed.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  return (hash >>> 0) / 4294967296;
}

function round3(value: number): number {
  if (!Number.isFinite(value)) {
    return 0;
  }
  return Math.round(value * 1000) / 1000;
}

function shellPosition(
  index: number,
  total: number,
  minRadius: number,
  maxRadius: number,
  seed: string,
  yRange: [number, number] = [-0.84, 0.84],
): [number, number, number] {
  const safeTotal = Math.max(1, total);
  const t = safeTotal === 1 ? 0.5 : index / (safeTotal - 1);
  const ny = Math.max(
    -0.96,
    Math.min(0.96, yRange[1] - (yRange[1] - yRange[0]) * t),
  );
  const radialXZ = Math.sqrt(Math.max(0.04, 1 - ny * ny));
  const theta = index * GOLDEN_ANGLE + hashUnit(seed) * Math.PI * 0.45;
  const radius = minRadius + (maxRadius - minRadius) * hashUnit(`${seed}:r`);

  return [
    round3(Math.cos(theta) * radialXZ * radius),
    round3(ny * radius),
    round3(Math.sin(theta) * radialXZ * radius),
  ];
}

export function extractDreamMeta(dream: DreamEntryCompat): {
  date: string;
  summary: string;
} {
  const date = typeof dream.date === "string" ? dream.date : "";
  if (typeof dream.summary === "string" && dream.summary.trim().length > 0) {
    return { date, summary: dream.summary.trim() };
  }
  if (typeof dream.content === "string" && dream.content.trim().length > 0) {
    return { date, summary: dream.content.trim() };
  }
  if (Array.isArray(dream.items) && dream.items.length > 0) {
    return { date, summary: dream.items.join(" · ") };
  }
  return { date, summary: "" };
}

function kindAllowed(kind: GraphNodeKind, filter: KnowledgeFilter): boolean {
  if (filter === "all") return true;
  if (filter === "rules") return kind === "rule";
  if (filter === "edges") return kind === "causal";
  if (filter === "skills") return kind === "skill";
  if (filter === "dreams") return kind === "dream";
  if (filter === "notes") return kind === "note";
  return true;
}

function safeConfidence(value: number): number {
  if (!Number.isFinite(value)) {
    return 0.8;
  }
  return Math.max(0, Math.min(1, value));
}

function ruleMatchesQuery(rule: MemoryRule, query: string): boolean {
  return (
    rule.category.toLowerCase().includes(query) ||
    rule.lesson.toLowerCase().includes(query) ||
    String(rule.id) === query
  );
}

function causalMatchesQuery(raw: CausalNodeRaw, query: string): boolean {
  if (raw.label.toLowerCase().includes(query)) {
    return true;
  }
  return [...raw.incoming, ...raw.outgoing].some(
    (edge) =>
      edge.cause.toLowerCase().includes(query) ||
      edge.relation.toLowerCase().includes(query) ||
      edge.effect.toLowerCase().includes(query),
  );
}

function skillMatchesQuery(skill: SkillSummary, query: string): boolean {
  return (
    skill.slug.toLowerCase().includes(query) ||
    skill.name.toLowerCase().includes(query) ||
    skill.description.toLowerCase().includes(query)
  );
}

function dreamMatchesQuery(dream: DreamEntryCompat, query: string): boolean {
  const { date, summary } = extractDreamMeta(dream);
  return (
    dream.title.toLowerCase().includes(query) ||
    date.toLowerCase().includes(query) ||
    summary.toLowerCase().includes(query)
  );
}

export function buildConstellationLayout(
  data: MemoryGraphData,
  options: ConstellationLayoutOptions = {},
): { nodes: GraphNode3D[]; edges: GraphEdge3D[] } {
  const filter: KnowledgeFilter = options.filter ?? "all";
  const matchedRuleSet = new Set<number>(
    options.matchedRuleIds ?? data.matched_rule_ids ?? [],
  );
  const activeLabels = options.activeLabels;
  const activeEdgeKeys = options.activeEdgeKeys;
  const query = options.searchQuery?.trim().toLowerCase() ?? "";

  const hasSearch = query.length > 0;
  const hasMatchedIds = matchedRuleSet.size > 0;
  const hasCascade =
    Boolean(activeLabels && activeLabels.size > 0) ||
    Boolean(activeEdgeKeys && activeEdgeKeys.size > 0);
  const hasAnyHighlight = hasSearch || hasMatchedIds || hasCascade;

  const allNodes: GraphNode3D[] = [];

  // 1. Causal entities (inner core)
  const causalMap = new Map<string, CausalNodeRaw>();
  for (const edge of data.edges) {
    const causeLabel = String(edge.cause);
    const effectLabel = String(edge.effect);
    if (!causalMap.has(causeLabel)) {
      causalMap.set(causeLabel, { label: causeLabel, incoming: [], outgoing: [] });
    }
    if (!causalMap.has(effectLabel)) {
      causalMap.set(effectLabel, {
        label: effectLabel,
        incoming: [],
        outgoing: [],
      });
    }
    causalMap.get(causeLabel)!.outgoing.push(edge);
    causalMap.get(effectLabel)!.incoming.push(edge);
  }

  const causalEntries = Array.from(causalMap.values());
  causalEntries.forEach((entry, index) => {
    const id = `causal:${entry.label}`;
    const totalLinks = entry.incoming.length + entry.outgoing.length;
    const position = shellPosition(
      index,
      causalEntries.length,
      2.1,
      3.3,
      id,
      [-0.75, 0.75],
    );
    const matchesSearch = hasSearch && causalMatchesQuery(entry, query);
    const matchesCascade = Boolean(
      activeLabels && (activeLabels.has(entry.label) || activeLabels.has(id)),
    );
    const highlighted = matchesSearch || matchesCascade;

    allNodes.push({
      id,
      kind: "causal",
      label: stripEmojis(entry.label),
      sublabel: `${totalLinks} ${totalLinks === 1 ? "link" : "links"}`,
      position,
      highlighted,
      dim: hasAnyHighlight ? !highlighted : false,
      raw: entry,
    });
  });

  // 1b. Canonical Intel Nodes (rich auto-learned topic nodes projected when present)
  const intelNodes = data.intel_nodes ?? [];
  intelNodes.forEach((inode, index) => {
    const id = `intel:${inode.id}`;
    const position = shellPosition(
      index,
      Math.max(1, intelNodes.length),
      3.1,
      4.5,
      id,
      [-0.7, 0.7],
    );
    const haystack = `${inode.title} ${inode.summary} ${inode.personal_relevance} ${inode.category}`.toLowerCase();
    const matchesSearch = hasSearch && haystack.includes(query);
    const matchesCascade = Boolean(activeLabels && activeLabels.has(inode.title));
    const highlighted = matchesSearch || matchesCascade;

    allNodes.push({
      id,
      kind: "rule",
      label: stripEmojis(inode.title),
      sublabel: `${inode.category} · ${inode.status} · ${Math.round(inode.confidence * 100)}%`,
      position,
      highlighted,
      dim: hasAnyHighlight ? !highlighted : false,
      raw: {
        id: -inode.id,
        timestamp: inode.last_updated,
        category: inode.category,
        lesson: inode.summary,
        canonical: inode,
      },
    });
  });

  // 2. Rules (mid-shell)
  data.rules.forEach((rule, index) => {
    const id = `rule:${rule.id}`;
    const position = shellPosition(
      index,
      data.rules.length,
      4.2,
      5.5,
      `${id}:${rule.category}`,
      [-0.85, 0.85],
    );
    const matchesSearch = hasSearch && ruleMatchesQuery(rule, query);
    const matchesRuleId = matchedRuleSet.has(rule.id);
    const matchesCascade = Boolean(
      activeLabels && (activeLabels.has(rule.lesson) || activeLabels.has(id)),
    );
    const highlighted = matchesSearch || matchesRuleId || matchesCascade;

    allNodes.push({
      id,
      kind: "rule",
      label: stripEmojis(rule.lesson || `Rule #${rule.id}`),
      sublabel: stripEmojis(rule.category || "rule"),
      position,
      highlighted,
      dim: hasAnyHighlight ? !highlighted : false,
      raw: rule,
    });
  });

  // 3. Skills (outer equatorial belt)
  data.skills.forEach((skill, index) => {
    const id = `skill:${skill.slug || index}`;
    const position = shellPosition(
      index,
      data.skills.length,
      6.1,
      7.2,
      id,
      [-0.36, 0.36],
    );
    const matchesSearch = hasSearch && skillMatchesQuery(skill, query);
    const matchesCascade = Boolean(
      activeLabels &&
        (activeLabels.has(skill.name) ||
          activeLabels.has(skill.slug) ||
          activeLabels.has(id)),
    );
    const highlighted = matchesSearch || matchesCascade;

    allNodes.push({
      id,
      kind: "skill",
      label: stripEmojis(skill.name || skill.slug),
      sublabel: stripEmojis(skill.slug),
      position,
      highlighted,
      dim: hasAnyHighlight ? !highlighted : false,
      raw: skill,
    });
  });

  // 4. Dreams (upper halo)
  data.dreams.forEach((dream, index) => {
    const compat = dream as DreamEntryCompat;
    const id = `dream:${index}:${dream.title}`;
    const { date } = extractDreamMeta(compat);
    const position = shellPosition(
      index,
      data.dreams.length,
      5.2,
      6.4,
      id,
      [0.32, 0.88],
    );
    const matchesSearch = hasSearch && dreamMatchesQuery(compat, query);
    const matchesCascade = Boolean(
      activeLabels && (activeLabels.has(dream.title) || activeLabels.has(id)),
    );
    const highlighted = matchesSearch || matchesCascade;

    allNodes.push({
      id,
      kind: "dream",
      label: stripEmojis(dream.title),
      sublabel: stripEmojis(date || "dream"),
      position,
      highlighted,
      dim: hasAnyHighlight ? !highlighted : false,
      raw: dream,
    });
  });

  // 5. Second Brain & Kuliah Notes (markdown/pdf ring)
  (data.notes ?? []).forEach((note: BrainNoteItem, index: number) => {
    const id = `note:${note.id}`;
    const total = Math.max(1, (data.notes ?? []).length);
    const position = shellPosition(
      index,
      total,
      6.4,
      7.6,
      id,
      [-0.65, 0.65],
    );
    const noteHay = `${note.title} ${note.folder_label} ${note.tags.join(" ")} ${note.excerpt}`.toLowerCase();
    const matchesSearch = hasSearch && noteHay.includes(query);
    const matchesCascade = Boolean(
      activeLabels && (activeLabels.has(note.title) || activeLabels.has(id)),
    );
    const highlighted = matchesSearch || matchesCascade;

    allNodes.push({
      id,
      kind: "note",
      label: stripEmojis(note.title),
      sublabel: `${note.folder_label} · ${note.word_count}w`,
      position,
      highlighted,
      dim: hasAnyHighlight ? !highlighted : false,
      raw: note,
    });
  });

  const visibleNodes = allNodes.filter((node) => kindAllowed(node.kind, filter));
  const visibleNodeMap = new Map(visibleNodes.map((node) => [node.id, node]));

  const edges: GraphEdge3D[] = [];
  data.edges.forEach((edge, index) => {
    const fromId = `causal:${edge.cause}`;
    const toId = `causal:${edge.effect}`;
    const fromNode = visibleNodeMap.get(fromId);
    const toNode = visibleNodeMap.get(toId);
    if (!fromNode || !toNode) {
      return;
    }

    const edgeKey = `${edge.cause}->${edge.effect}`;
    const active =
      activeEdgeKeys && activeEdgeKeys.size > 0
        ? activeEdgeKeys.has(edgeKey)
        : Boolean(
            activeLabels &&
              activeLabels.has(edge.cause) &&
              activeLabels.has(edge.effect),
          );

    edges.push({
      id: `edge:${edge.id ?? index}:${fromId}->${toId}`,
      fromId,
      toId,
      from: fromNode.position,
      to: toNode.position,
      relation: edge.relation,
      confidence: safeConfidence(edge.confidence),
      active,
    });
  });

  return { nodes: visibleNodes, edges };
}
