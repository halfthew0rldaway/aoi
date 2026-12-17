import * as React from "react";
import { Search, X } from "lucide-react";

import {
  ActiveFilterSummary,
  type ActiveFilterToken,
} from "@/components/filters/ActiveFilterSummary";
import { cn } from "@/lib/utils";

export interface SmartFilterBarProps {
  searchValue: string;
  onSearchChange: (value: string) => void;
  searchPlaceholder?: string;
  searchAriaLabel?: string;
  controls?: React.ReactNode;
  activeTokens?: ActiveFilterToken[];
  onClearAll?: () => void;
  resultCount?: number;
  resultLabel?: string;
  className?: string;
}

/**
 * Compact, adaptive Memphis contextual filter bar.
 * Combines search with instant clear, contextual facet popovers/controls,
 * and an automatically appearing ActiveFilterSummary when narrowed.
 */
export function SmartFilterBar({
  searchValue,
  onSearchChange,
  searchPlaceholder = "Search...",
  searchAriaLabel = "Search",
  controls,
  activeTokens = [],
  onClearAll,
  resultCount,
  resultLabel,
  className,
}: SmartFilterBarProps) {
  return (
    <div className={cn("flex flex-col gap-2.5", className)}>
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative min-w-[220px] flex-1">
          <Search
            className="pointer-events-none absolute left-3 top-1/2 size-3.5 -translate-y-1/2 text-[var(--text-muted)]"
            strokeWidth={1.8}
          />
          <input
            type="search"
            value={searchValue}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder={searchPlaceholder}
            aria-label={searchAriaLabel}
            className="h-9 w-full rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] pl-8 pr-8 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] transition-colors focus:border-[var(--memphis-ink-border)] focus:outline-none"
          />
          {searchValue && (
            <button
              type="button"
              onClick={() => onSearchChange("")}
              aria-label="Clear search"
              className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded-full p-0.5 text-[var(--text-muted)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
            >
              <X className="size-3.5" />
            </button>
          )}
        </div>

        {controls && <div className="flex flex-wrap items-center gap-2">{controls}</div>}
      </div>

      <ActiveFilterSummary
        tokens={activeTokens}
        onClearAll={onClearAll}
        resultCount={resultCount}
        resultLabel={resultLabel}
      />
    </div>
  );
}
