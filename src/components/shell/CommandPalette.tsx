import * as React from "react";
import {
  Activity,
  Brain,
  Compass,
  Play,
  Search,
  Server,
  Stethoscope,
} from "lucide-react";

import { stripEmojis } from "@/lib/humanize";
import { cn } from "@/lib/utils";
import type { ActiveSurface, MemoryRule, NodeInfo } from "@/types/nexus";

export interface CommandPaletteProps {
  open: boolean;
  onClose: () => void;
  nodes: NodeInfo[];
  rules: MemoryRule[];
  onSelectSurface: (s: ActiveSurface) => void;
  onSelectNode: (name: string) => void;
  onRunSim: (scenario: string) => void;
  onRunDoctorHeal: () => void;
}

interface PaletteItem {
  id: string;
  group: "Surfaces" | "Actions" | "Tailnet Nodes" | "Memory Rules" | "Simulation";
  label: string;
  meta?: string;
  icon: React.ComponentType<{ className?: string }>;
  onSelect: () => void;
}

const SURFACES: readonly { id: ActiveSurface; label: string; meta: string }[] = [
  { id: "chat", label: "Friday Main Room", meta: "Direct Chat, Voice & Live Preview" },
  { id: "situation", label: "Situation", meta: "Telemetry & Tailnet HUD" },
  { id: "graph", label: "Neural Graph", meta: "Obsidian & 3D Memory Constellation" },
  { id: "sim", label: "What-If Sim", meta: "Domino Cascade Simulator" },
  { id: "council", label: "Council", meta: "Multi-Brain War Room" },
];

export function CommandPalette({
  open,
  onClose,
  nodes,
  rules,
  onSelectSurface,
  onSelectNode,
  onRunSim,
  onRunDoctorHeal,
}: CommandPaletteProps) {
  const [shortcutOpen, setShortcutOpen] = React.useState(false);
  const [query, setQuery] = React.useState("");
  const [activeIndex, setActiveIndex] = React.useState(0);
  const inputRef = React.useRef<HTMLInputElement>(null);
  const prevOpenRef = React.useRef(open);

  const isOpen = open || shortcutOpen;

  React.useEffect(() => {
    if (prevOpenRef.current && !open) {
      setShortcutOpen(false);
    }
    prevOpenRef.current = open;
  }, [open]);

  const closePalette = React.useCallback(() => {
    setShortcutOpen(false);
    setQuery("");
    setActiveIndex(0);
    onClose();
  }, [onClose]);

  React.useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        if (isOpen) {
          closePalette();
        } else {
          setShortcutOpen(true);
        }
        return;
      }

      if (event.key === "Escape" && isOpen) {
        event.preventDefault();
        closePalette();
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [isOpen, closePalette]);

  React.useEffect(() => {
    if (isOpen) {
      setActiveIndex(0);
      inputRef.current?.focus();
    }
  }, [isOpen]);

  const trimmedQuery = query.trim();
  const normalizedQuery = trimmedQuery.toLowerCase();

  const items = React.useMemo<PaletteItem[]>(() => {
    const result: PaletteItem[] = [];

    for (const surface of SURFACES) {
      if (
        !normalizedQuery ||
        surface.label.toLowerCase().includes(normalizedQuery) ||
        surface.id.includes(normalizedQuery) ||
        surface.meta.toLowerCase().includes(normalizedQuery)
      ) {
        result.push({
          id: `surface-${surface.id}`,
          group: "Surfaces",
          label: surface.label,
          meta: surface.meta,
          icon: Compass,
          onSelect: () => {
            onSelectSurface(surface.id);
            closePalette();
          },
        });
      }
    }

    const doctorSearchable = "run doctor heal friday-doctor vps diagnostics";
    if (!normalizedQuery || doctorSearchable.includes(normalizedQuery)) {
      result.push({
        id: "action-doctor-heal",
        group: "Actions",
        label: "Run Doctor Heal",
        meta: "friday-doctor --heal --json",
        icon: Stethoscope,
        onSelect: () => {
          onRunDoctorHeal();
          closePalette();
        },
      });
    }

    for (const node of nodes) {
      const searchable =
        `${node.name} ${node.ip} ${node.role} ${node.os}`.toLowerCase();
      if (!normalizedQuery || searchable.includes(normalizedQuery)) {
        result.push({
          id: `node-${node.name}`,
          group: "Tailnet Nodes",
          label: node.name,
          meta: `${node.ip} · ${node.online ? "ONLINE" : "OFFLINE"}`,
          icon: Server,
          onSelect: () => {
            onSelectNode(node.name);
            closePalette();
          },
        });
      }
    }

    const matchedRules = rules
      .filter((rule) => {
        if (!normalizedQuery) return true;
        return (
          rule.lesson.toLowerCase().includes(normalizedQuery) ||
          rule.category.toLowerCase().includes(normalizedQuery)
        );
      })
      .slice(0, normalizedQuery ? 8 : 4);

    for (const rule of matchedRules) {
      result.push({
        id: `rule-${rule.id}`,
        group: "Memory Rules",
        label: stripEmojis(rule.lesson),
        meta: stripEmojis(rule.category),
        icon: Brain,
        onSelect: () => {
          onSelectSurface("graph");
          closePalette();
        },
      });
    }

    if (trimmedQuery.length > 0) {
      result.push({
        id: "sim-arbitrary",
        group: "Simulation",
        label: `Run Sim: "${trimmedQuery}"`,
        meta: "friday-sim cascade",
        icon: Play,
        onSelect: () => {
          onRunSim(trimmedQuery);
          closePalette();
        },
      });
    }

    return result;
  }, [
    closePalette,
    nodes,
    normalizedQuery,
    onRunDoctorHeal,
    onRunSim,
    onSelectNode,
    onSelectSurface,
    rules,
    trimmedQuery,
  ]);

  React.useEffect(() => {
    setActiveIndex(0);
  }, [query]);

  if (!isOpen) {
    return null;
  }

  const clampedIndex =
    items.length > 0 ? Math.min(activeIndex, items.length - 1) : 0;

  const handleInputKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "ArrowDown" && items.length > 0) {
      event.preventDefault();
      setActiveIndex((prev) => (prev + 1) % items.length);
    } else if (event.key === "ArrowUp" && items.length > 0) {
      event.preventDefault();
      setActiveIndex((prev) => (prev - 1 + items.length) % items.length);
    } else if (event.key === "Enter" && items.length > 0) {
      event.preventDefault();
      items[clampedIndex]?.onSelect();
    }
  };

  let lastGroup: PaletteItem["group"] | null = null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Command palette"
      className="fixed inset-0 z-50 flex items-start justify-center px-4 pt-[14vh]"
    >
      <div
        aria-hidden="true"
        onClick={closePalette}
        className="fixed inset-0 bg-black/70"
      />
      <div className="relative z-10 w-full max-w-xl overflow-hidden rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] text-[var(--text-primary)] shadow-2xl">
        <div className="flex items-center gap-2.5 border-b border-[var(--border-subtle)] px-4 py-3">
          <Search
            className="size-4 shrink-0 text-[var(--text-secondary)]"
            strokeWidth={1.5}
          />
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={handleInputKeyDown}
            placeholder="Jump to surface, node, rule, or run a simulation..."
            aria-label="Command palette search"
            className="w-full bg-transparent text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none"
          />
          <kbd className="shrink-0 rounded border border-[var(--border-subtle)] bg-[var(--bg-base)] px-1.5 py-0.5 font-mono-tabular text-xs text-[var(--text-secondary)]">
            ESC
          </kbd>
        </div>

        <div className="max-h-[360px] overflow-y-auto p-2">
          {items.length === 0 ? (
            <div className="flex items-center gap-2 px-3 py-6 text-[13px] text-[var(--text-secondary)]">
              <Activity className="size-4 text-[var(--text-muted)]" strokeWidth={1.5} />
              <span>No matching commands. Type a scenario to run friday-sim.</span>
            </div>
          ) : (
            items.map((item, index) => {
              const showGroup = item.group !== lastGroup;
              lastGroup = item.group;
              const Icon = item.icon;
              const isSelected = index === clampedIndex;

              return (
                <React.Fragment key={item.id}>
                  {showGroup && (
                    <div className="px-2.5 pb-1 pt-2.5 text-xs font-medium text-[var(--text-muted)] first:pt-1">
                      {item.group}
                    </div>
                  )}
                  <button
                    type="button"
                    onClick={item.onSelect}
                    onMouseEnter={() => setActiveIndex(index)}
                    className={cn(
                      "flex min-h-[38px] w-full items-center justify-between gap-3 rounded-lg px-3 py-2 text-left text-[13px] transition-colors duration-100",
                      isSelected
                        ? "bg-[var(--surface-2)] text-[var(--text-primary)]"
                        : "text-[var(--text-secondary)] hover:bg-[var(--surface-2)]/60 hover:text-[var(--text-primary)]",
                    )}
                  >
                    <span className="flex min-w-0 items-center gap-2.5">
                      <Icon className="size-4 shrink-0 text-[var(--text-secondary)]" />
                      <span className="truncate">{item.label}</span>
                    </span>
                    {item.meta && (
                      <span className="shrink-0 font-mono-tabular text-xs text-[var(--text-muted)]">
                        {item.meta}
                      </span>
                    )}
                  </button>
                </React.Fragment>
              );
            })
          )}
        </div>

        <div className="flex items-center justify-between border-t border-[var(--border-subtle)] px-4 py-2.5 font-mono-tabular text-xs text-[var(--text-muted)]">
          <span>↑↓ Navigate · ↵ Execute</span>
          <span>ESC Close</span>
        </div>
      </div>
    </div>
  );
}

export default CommandPalette;
