import { X } from "lucide-react";

import { cn } from "@/lib/utils";

export interface ActiveFilterToken {
  id: string;
  label: string;
  value: string;
  tone?: "default" | "teal" | "coral" | "mustard" | "cobalt" | "lavender";
  onRemove: () => void;
}

const TOKEN_DOT: Record<NonNullable<ActiveFilterToken["tone"]>, string> = {
  default: "bg-[var(--text-muted)]",
  teal: "bg-[var(--memphis-teal)]",
  coral: "bg-[var(--memphis-coral)]",
  mustard: "bg-[var(--memphis-mustard)]",
  cobalt: "bg-[var(--memphis-cobalt)]",
  lavender: "bg-[var(--memphis-lavender)]",
};

export interface ActiveFilterSummaryProps {
  tokens: ActiveFilterToken[];
  onClearAll?: () => void;
  resultCount?: number;
  resultLabel?: string;
  className?: string;
}

/**
 * Compact, human-readable active filter bar.
 * Renders only when at least one filter token is active, keeping idle UI calm.
 */
export function ActiveFilterSummary({
  tokens,
  onClearAll,
  resultCount,
  resultLabel = "results",
  className,
}: ActiveFilterSummaryProps) {
  if (tokens.length === 0) return null;

  return (
    <div
      role="region"
      aria-label="Active filters"
      className={cn(
        "flex flex-wrap items-center gap-2 border-t border-[var(--border-subtle)] pt-2.5 text-xs",
        className,
      )}
    >
      <span className="font-mono text-[10px] font-bold uppercase tracking-[0.14em] text-[var(--text-muted)]">
        Active ({tokens.length})
      </span>

      <div className="flex flex-wrap items-center gap-1.5">
        {tokens.map((token) => (
          <span
            key={token.id}
            className="inline-flex max-w-[260px] items-center gap-1.5 rounded-full border border-[var(--memphis-ink-border)] bg-[var(--surface-1)] py-0.5 pl-2.5 pr-1.5 font-mono text-[11px] text-[var(--text-primary)] shadow-[2px_2px_0_var(--memphis-shadow)]"
          >
            <span
              aria-hidden="true"
              className={cn("size-1.5 shrink-0 rounded-full", TOKEN_DOT[token.tone ?? "default"])}
            />
            <span className="text-[var(--text-muted)]">{token.label}:</span>
            <span className="truncate font-semibold">{token.value}</span>
            <button
              type="button"
              onClick={token.onRemove}
              aria-label={`Remove ${token.label} filter ${token.value}`}
              className="ml-0.5 inline-flex size-4 shrink-0 items-center justify-center rounded-full text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
            >
              <X className="size-3" />
            </button>
          </span>
        ))}
      </div>

      <div className="ml-auto flex items-center gap-3">
        {typeof resultCount === "number" && (
          <span className="font-mono-tabular text-[11px] text-[var(--text-muted)]">
            {resultCount.toLocaleString()} {resultLabel}
          </span>
        )}
        {onClearAll && (
          <button
            type="button"
            onClick={onClearAll}
            className="font-mono text-[11px] font-semibold text-[var(--status-danger-text)] underline-offset-2 hover:underline"
          >
            Clear all
          </button>
        )}
      </div>
    </div>
  );
}
