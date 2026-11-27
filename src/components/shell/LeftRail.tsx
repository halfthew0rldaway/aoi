import * as React from "react";
import { X } from "lucide-react";

import { TreeNav, type TreeNavItem } from "@/components/ui/tree-nav";
import type {
  ActiveSurface,
  KnowledgeFilter,
  NodeInfo,
} from "@/types/nexus";

export interface LeftRailProps {
  activeSurface: ActiveSurface;
  activeNodeName: string | null;
  knowledgeFilter: KnowledgeFilter;
  nodes: NodeInfo[];
  counts: { rules: number; edges: number; skills: number; dreams: number };
  onSelectSurface: (s: ActiveSurface) => void;
  onSelectNode: (name: string) => void;
  onSelectKnowledge: (k: KnowledgeFilter) => void;
  mobileOpen: boolean;
  onCloseMobile: () => void;
}

const SURFACE_ITEMS: TreeNavItem[] = [
  { label: "Situation", href: "#situation" },
  { label: "Neural Graph", href: "#graph" },
  { label: "What-If Sim", href: "#sim" },
  { label: "Council", href: "#council" },
];

const SURFACE_IDS = new Set<ActiveSurface>([
  "situation",
  "graph",
  "sim",
  "council",
]);

const KNOWLEDGE_FILTERS = new Set<KnowledgeFilter>([
  "all",
  "rules",
  "edges",
  "skills",
  "dreams",
]);

function RailSections({
  activeSurface,
  activeNodeName,
  knowledgeFilter,
  nodes,
  counts,
  onSelectSurface,
  onSelectNode,
  onSelectKnowledge,
  closeIfMobile,
}: Omit<LeftRailProps, "mobileOpen" | "onCloseMobile"> & {
  closeIfMobile?: () => void;
}) {
  const nodeItems: TreeNavItem[] = React.useMemo(
    () =>
      nodes.map((node) => ({
        label: node.name,
        href: `#node-${node.name}`,
        badge: node.online ? "ONLINE" : "OFFLINE",
      })),
    [nodes],
  );

  const knowledgeItems: TreeNavItem[] = React.useMemo(
    () => [
      {
        label: "Hermes FTS5",
        href: "#knowledge-rules",
        badge: String(counts.rules),
      },
      {
        label: "Causal Matrix",
        href: "#knowledge-edges",
        badge: String(counts.edges),
      },
      {
        label: "Skills",
        href: "#knowledge-skills",
        badge: String(counts.skills),
      },
      {
        label: "DREAMS.md",
        href: "#knowledge-dreams",
        badge: String(counts.dreams),
      },
    ],
    [counts.dreams, counts.edges, counts.rules, counts.skills],
  );

  const handleSurfaceSelect = (
    item: TreeNavItem,
    event: React.MouseEvent<HTMLAnchorElement>,
  ) => {
    event.preventDefault();
    const candidate = item.href.slice(1) as ActiveSurface;
    if (SURFACE_IDS.has(candidate)) {
      onSelectSurface(candidate);
      closeIfMobile?.();
    }
  };

  const handleNodeSelect = (
    item: TreeNavItem,
    event: React.MouseEvent<HTMLAnchorElement>,
  ) => {
    event.preventDefault();
    const name = item.href.replace(/^#node-/, "");
    onSelectNode(name);
    closeIfMobile?.();
  };

  const handleKnowledgeSelect = (
    item: TreeNavItem,
    event: React.MouseEvent<HTMLAnchorElement>,
  ) => {
    event.preventDefault();
    const filter = item.href.replace(/^#knowledge-/, "") as KnowledgeFilter;
    if (KNOWLEDGE_FILTERS.has(filter)) {
      onSelectKnowledge(filter);
      closeIfMobile?.();
    }
  };

  return (
    <div className="flex flex-1 flex-col gap-5 overflow-y-auto px-3 py-4">
      <section aria-label="Surfaces">
        <h2 className="mb-1.5 px-2 text-[11px] font-medium text-neutral-500">
          Surfaces
        </h2>
        <TreeNav
          items={SURFACE_ITEMS}
          activeHref={`#${activeSurface}`}
          onSelect={handleSurfaceSelect}
        />
      </section>

      <section
        aria-label="Tailnet Nodes"
        className="border-t border-white/[0.08] pt-4"
      >
        <h2 className="mb-1.5 px-2 text-[11px] font-medium text-neutral-500">
          Tailnet Nodes
        </h2>
        {nodeItems.length > 0 ? (
          <TreeNav
            items={nodeItems}
            activeHref={activeNodeName ? `#node-${activeNodeName}` : undefined}
            onSelect={handleNodeSelect}
          />
        ) : (
          <p className="px-3 py-2 text-xs text-[#52525b]">No nodes detected</p>
        )}
      </section>

      <section
        aria-label="Brain & Skills"
        className="border-t border-white/[0.08] pt-4"
      >
        <h2 className="mb-1.5 px-2 text-[11px] font-medium text-neutral-500">
          Brain &amp; Skills
        </h2>
        <TreeNav
          items={knowledgeItems}
          activeHref={
            knowledgeFilter !== "all"
              ? `#knowledge-${knowledgeFilter}`
              : undefined
          }
          onSelect={handleKnowledgeSelect}
        />
      </section>
    </div>
  );
}

export function LeftRail({
  activeSurface,
  activeNodeName,
  knowledgeFilter,
  nodes,
  counts,
  onSelectSurface,
  onSelectNode,
  onSelectKnowledge,
  mobileOpen,
  onCloseMobile,
}: LeftRailProps) {
  return (
    <>
      <aside
        aria-label="Primary navigation"
        className="hidden w-[248px] shrink-0 flex-col border-r border-white/[0.08] bg-[#0e0e12] lg:flex"
      >
        <RailSections
          activeSurface={activeSurface}
          activeNodeName={activeNodeName}
          knowledgeFilter={knowledgeFilter}
          nodes={nodes}
          counts={counts}
          onSelectSurface={onSelectSurface}
          onSelectNode={onSelectNode}
          onSelectKnowledge={onSelectKnowledge}
        />
      </aside>

      {mobileOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Navigation menu"
          className="fixed inset-0 z-50 flex lg:hidden"
        >
          <button
            type="button"
            aria-label="Close navigation backdrop"
            onClick={onCloseMobile}
            className="fixed inset-0 bg-black/70"
          />
          <aside className="relative z-10 flex w-[248px] max-w-[85vw] flex-col border-r border-white/[0.08] bg-[#0e0e12]">
            <div className="flex h-12 shrink-0 items-center justify-between border-b border-white/[0.08] px-4">
              <span className="font-mono text-xs font-medium tracking-wider text-[#ededec]">
                FRIDAY // NEXUS
              </span>
              <button
                type="button"
                onClick={onCloseMobile}
                aria-label="Close navigation"
                className="inline-flex size-7 items-center justify-center rounded border border-white/[0.08] text-[#8e8e93] transition-colors duration-150 hover:border-white/[0.16] hover:text-[#ededec]"
              >
                <X className="size-4" />
              </button>
            </div>
            <RailSections
              activeSurface={activeSurface}
              activeNodeName={activeNodeName}
              knowledgeFilter={knowledgeFilter}
              nodes={nodes}
              counts={counts}
              onSelectSurface={onSelectSurface}
              onSelectNode={onSelectNode}
              onSelectKnowledge={onSelectKnowledge}
              closeIfMobile={onCloseMobile}
            />
          </aside>
        </div>
      )}
    </>
  );
}

export default LeftRail;
