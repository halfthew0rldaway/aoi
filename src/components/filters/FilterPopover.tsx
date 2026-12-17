import * as React from "react";
import { SlidersHorizontal, X } from "lucide-react";

import { cn } from "@/lib/utils";

export interface FilterPopoverProps {
  label: string;
  activeCount?: number;
  icon?: React.ReactNode;
  align?: "left" | "right";
  widthClassName?: string;
  children: (close: () => void) => React.ReactNode;
  className?: string;
}

/**
 * Progressive-disclosure Memphis floating filter panel.
 * Supports click-outside dismissal, Escape key closing, and active count badge.
 */
export function FilterPopover({
  label,
  activeCount = 0,
  icon,
  align = "left",
  widthClassName = "w-[min(92vw,540px)]",
  children,
  className,
}: FilterPopoverProps) {
  const [open, setOpen] = React.useState(false);
  const rootRef = React.useRef<HTMLDivElement>(null);

  React.useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  return (
    <div ref={rootRef} className={cn("relative inline-block", className)}>
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-expanded={open}
        aria-haspopup="dialog"
        className={cn(
          "inline-flex h-9 items-center gap-1.5 rounded-lg border px-3 font-mono text-xs font-semibold transition-all",
          open || activeCount > 0
            ? "border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] text-[var(--text-primary)] shadow-[2px_2px_0_var(--memphis-shadow)]"
            : "border-[var(--border-default)] bg-[var(--surface-1)] text-[var(--text-secondary)] hover:border-[var(--memphis-ink-border)] hover:text-[var(--text-primary)]",
        )}
      >
        {icon ?? <SlidersHorizontal className="size-3.5" />}
        <span>{label}</span>
        {activeCount > 0 && (
          <span className="inline-flex min-w-[18px] items-center justify-center rounded-full border border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-1 font-mono text-[10px] font-bold text-[#171717]">
            {activeCount}
          </span>
        )}
      </button>

      {open && (
        <div
          role="dialog"
          aria-label={label}
          className={cn(
            "surface-memphis absolute top-full z-40 mt-2 max-h-[75vh] overflow-y-auto p-4",
            widthClassName,
            align === "right" ? "right-0" : "left-0",
          )}
        >
          <div className="mb-3 flex items-center justify-between gap-2 border-b border-[var(--border-subtle)] pb-2">
            <span className="font-mono text-[10.5px] font-bold uppercase tracking-[0.16em] text-[var(--text-primary)]">
              {label}
            </span>
            <button
              type="button"
              onClick={() => setOpen(false)}
              aria-label={`Close ${label}`}
              className="rounded p-1 text-[var(--text-muted)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
            >
              <X className="size-3.5" />
            </button>
          </div>
          {children(() => setOpen(false))}
        </div>
      )}
    </div>
  );
}
