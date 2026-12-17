import * as React from "react";
import { X } from "lucide-react";

export interface FilterDrawerProps {
  open: boolean;
  onClose: () => void;
  title: string;
  subtitle?: string;
  onClearAll?: () => void;
  children: React.ReactNode;
}

/**
 * Responsive slide-over (desktop) / bottom-sheet (mobile) filter drawer
 * for complex multi-facet workflows.
 */
export function FilterDrawer({
  open,
  onClose,
  title,
  subtitle,
  onClearAll,
  children,
}: FilterDrawerProps) {
  React.useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-end bg-black/45 backdrop-blur-[2px] sm:items-stretch"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className="flex max-h-[88dvh] w-full flex-col overflow-hidden rounded-t-2xl border-t-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] shadow-2xl sm:max-h-none sm:max-w-md sm:rounded-none sm:border-l-2 sm:border-t-0"
      >
        <div className="flex items-start justify-between gap-3 border-b border-[var(--border-default)] px-5 py-4">
          <div>
            <h2 className="font-editorial text-2xl leading-tight text-[var(--text-primary)]">
              {title}
            </h2>
            {subtitle && (
              <p className="mt-0.5 text-xs text-[var(--text-secondary)]">{subtitle}</p>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label={`Close ${title}`}
            className="rounded-lg border border-[var(--border-default)] p-1.5 text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
          >
            <X className="size-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-5">{children}</div>

        <div className="flex items-center justify-between gap-2 border-t border-[var(--border-default)] bg-[var(--surface-2)]/50 px-5 py-3">
          {onClearAll ? (
            <button
              type="button"
              onClick={onClearAll}
              className="font-mono text-xs font-semibold text-[var(--status-danger-text)] hover:underline"
            >
              Reset all
            </button>
          ) : (
            <span />
          )}
          <button
            type="button"
            onClick={onClose}
            className="aoi-btn-primary h-9 px-4 text-xs"
          >
            Done
          </button>
        </div>
      </div>
    </div>
  );
}
