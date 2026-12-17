import * as React from "react";
import { Check, ChevronDown, ChevronRight, Search, X } from "lucide-react";

import { cn } from "@/lib/utils";

export type CategoryTone = "teal" | "coral" | "mustard" | "cobalt" | "lavender" | "default";

export interface CategoryItem {
  key: string;
  label: string;
  count?: number;
  group?: string;
  tone?: CategoryTone;
}

export interface CategoryGroup {
  id: string;
  label: string;
  tone?: CategoryTone;
  items: CategoryItem[];
}

const GROUP_DOT: Record<CategoryTone, string> = {
  teal: "bg-[var(--memphis-teal)]",
  coral: "bg-[var(--memphis-coral)]",
  mustard: "bg-[var(--memphis-mustard)]",
  cobalt: "bg-[var(--memphis-cobalt)]",
  lavender: "bg-[var(--memphis-lavender)]",
  default: "bg-[var(--text-muted)]",
};

export interface CategoryExplorerProps {
  groups: CategoryGroup[];
  selectedKeys: string[];
  onSelect: (key: string) => void;
  allOption?: { key: string; label: string; count?: number };
  multiSelect?: boolean;
  searchPlaceholder?: string;
  recentKeys?: string[];
  className?: string;
}

/**
 * Searchable, hierarchical Editorial Topic Index / Category Explorer.
 * Scales effortlessly from 5 categories to 100+ without creating a crowded chip wall.
 */
export function CategoryExplorer({
  groups,
  selectedKeys,
  onSelect,
  allOption,
  multiSelect = false,
  searchPlaceholder = "Filter categories...",
  recentKeys = [],
  className,
}: CategoryExplorerProps) {
  const [query, setQuery] = React.useState("");
  const [collapsedGroups, setCollapsedGroups] = React.useState<Record<string, boolean>>({});

  const normalizedQuery = query.trim().toLowerCase();
  const selectedSet = React.useMemo(() => new Set(selectedKeys), [selectedKeys]);

  const allItemsMap = React.useMemo(() => {
    const map = new Map<string, CategoryItem>();
    for (const g of groups) {
      for (const item of g.items) {
        map.set(item.key, item);
      }
    }
    return map;
  }, [groups]);

  const recentItems = React.useMemo(
    () =>
      recentKeys
        .map((k) => allItemsMap.get(k))
        .filter((item): item is CategoryItem => Boolean(item))
        .slice(0, 4),
    [recentKeys, allItemsMap],
  );

  const filteredGroups = React.useMemo(() => {
    if (!normalizedQuery) return groups;
    return groups
      .map((g) => ({
        ...g,
        items: g.items.filter(
          (item) =>
            item.label.toLowerCase().includes(normalizedQuery) ||
            item.key.toLowerCase().includes(normalizedQuery) ||
            g.label.toLowerCase().includes(normalizedQuery),
        ),
      }))
      .filter((g) => g.items.length > 0);
  }, [groups, normalizedQuery]);

  const toggleGroup = (id: string) => {
    setCollapsedGroups((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  return (
    <div className={cn("flex flex-col gap-3", className)}>
      {/* Search inside categories */}
      <div className="relative">
        <Search className="pointer-events-none absolute left-3 top-1/2 size-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
        <input
          type="text"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={searchPlaceholder}
          aria-label={searchPlaceholder}
          className="h-9 w-full rounded-lg border border-[var(--border-default)] bg-[var(--surface-inset)] pl-8 pr-8 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--memphis-ink-border)] focus:outline-none"
        />
        {query && (
          <button
            type="button"
            onClick={() => setQuery("")}
            aria-label="Clear category search"
            className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--text-muted)] hover:text-[var(--text-primary)]"
          >
            <X className="size-3.5" />
          </button>
        )}
      </div>

      {/* All option + Recent quick picks */}
      {!normalizedQuery && (allOption || recentItems.length > 0) && (
        <div className="flex flex-wrap items-center gap-1.5 border-b border-[var(--border-subtle)] pb-2.5">
          {allOption && (
            <button
              type="button"
              onClick={() => onSelect(allOption.key)}
              className={cn(
                "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 font-mono text-[11px] font-semibold transition-all",
                selectedSet.has(allOption.key)
                  ? "border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] text-[#171717] shadow-[2px_2px_0_var(--memphis-shadow)]"
                  : "border-[var(--border-default)] bg-[var(--surface-1)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
              )}
            >
              <span>{allOption.label}</span>
              {typeof allOption.count === "number" && (
                <span className="opacity-70">{allOption.count}</span>
              )}
            </button>
          )}
          {recentItems.length > 0 && (
            <>
              <span className="ml-1 font-mono text-[9.5px] uppercase tracking-wider text-[var(--text-muted)]">
                Recent:
              </span>
              {recentItems.map((item) => {
                const active = selectedSet.has(item.key);
                return (
                  <button
                    key={item.key}
                    type="button"
                    onClick={() => onSelect(item.key)}
                    className={cn(
                      "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 font-mono text-[10.5px] transition-colors",
                      active
                        ? "border-[var(--memphis-ink-border)] bg-[var(--surface-2)] font-semibold text-[var(--text-primary)]"
                        : "border-[var(--border-subtle)] text-[var(--text-secondary)] hover:border-[var(--border-default)]",
                    )}
                  >
                    <span>{item.label}</span>
                  </button>
                );
              })}
            </>
          )}
        </div>
      )}

      {/* Hierarchical Topic Families */}
      {filteredGroups.length === 0 ? (
        <div className="py-6 text-center text-xs text-[var(--text-muted)]">
          No categories match &ldquo;{query}&rdquo;.
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          {filteredGroups.map((group) => {
            const collapsed = Boolean(collapsedGroups[group.id]) && !normalizedQuery;
            const groupTone = group.tone ?? "default";
            const groupTotal = group.items.reduce((sum, i) => sum + (i.count ?? 0), 0);
            return (
              <div
                key={group.id}
                className="flex flex-col rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)]/60 p-2.5"
              >
                <button
                  type="button"
                  onClick={() => toggleGroup(group.id)}
                  aria-expanded={!collapsed}
                  className="flex items-center justify-between gap-2 pb-1.5 text-left"
                >
                  <span className="flex items-center gap-2">
                    <span
                      aria-hidden="true"
                      className={cn("size-2 rounded-full", GROUP_DOT[groupTone])}
                    />
                    <span className="font-mono text-[10.5px] font-bold uppercase tracking-[0.14em] text-[var(--text-primary)]">
                      {group.label}
                    </span>
                  </span>
                  <span className="flex items-center gap-1.5 font-mono-tabular text-[10.5px] text-[var(--text-muted)]">
                    <span>{groupTotal}</span>
                    {collapsed ? <ChevronRight className="size-3.5" /> : <ChevronDown className="size-3.5" />}
                  </span>
                </button>

                {!collapsed && (
                  <div className="mt-1 flex flex-col gap-0.5 border-t border-[var(--border-subtle)] pt-1.5">
                    {group.items.map((item) => {
                      const active = selectedSet.has(item.key);
                      return (
                        <button
                          key={item.key}
                          type="button"
                          onClick={() => onSelect(item.key)}
                          aria-pressed={active}
                          className={cn(
                            "flex items-center justify-between gap-2 rounded-md px-2 py-1.5 text-left text-xs transition-all",
                            active
                              ? "border border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] font-semibold text-[#171717] shadow-[2px_2px_0_var(--memphis-shadow)]"
                              : "border border-transparent text-[var(--text-secondary)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]",
                          )}
                        >
                          <span className="flex min-w-0 items-center gap-2">
                            {multiSelect && (
                              <span
                                aria-hidden="true"
                                className={cn(
                                  "inline-flex size-3.5 shrink-0 items-center justify-center rounded border",
                                  active
                                    ? "border-[#171717] bg-[#171717] text-white"
                                    : "border-[var(--border-strong)]",
                                )}
                              >
                                {active && <Check className="size-2.5" strokeWidth={3} />}
                              </span>
                            )}
                            <span className="truncate">{item.label}</span>
                          </span>
                          {typeof item.count === "number" && (
                            <span
                              className={cn(
                                "shrink-0 font-mono-tabular text-[11px]",
                                active ? "text-[#171717]/80" : "text-[var(--text-muted)]",
                              )}
                            >
                              {item.count}
                            </span>
                          )}
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
