import * as React from "react";
import { cn } from "@/lib/utils";

export type MemphisTone = "default" | "teal" | "coral" | "mustard" | "cobalt" | "lavender";

const TONE_ACCENT_BAR: Record<MemphisTone, string> = {
  default: "bg-[var(--memphis-ink-border)]",
  teal: "bg-[var(--memphis-teal)]",
  coral: "bg-[var(--memphis-coral)]",
  mustard: "bg-[var(--memphis-mustard)]",
  cobalt: "bg-[var(--memphis-cobalt)]",
  lavender: "bg-[var(--memphis-lavender)]",
};

const TONE_BADGE_BG: Record<MemphisTone, string> = {
  default: "bg-[var(--surface-2)] text-[var(--text-primary)]",
  teal: "bg-[var(--memphis-teal-bg)] text-[var(--status-success-text)]",
  coral: "bg-[var(--memphis-coral-bg)] text-[var(--status-danger-text)]",
  mustard: "bg-[var(--memphis-mustard-bg)] text-[var(--status-warning-text)]",
  cobalt: "bg-[var(--memphis-cobalt-bg)] text-[var(--status-info-text)]",
  lavender: "bg-[var(--memphis-lavender-bg)] text-[var(--memphis-lavender)]",
};

export interface MemphisPanelProps extends React.HTMLAttributes<HTMLDivElement> {
  tone?: MemphisTone;
  pattern?: "none" | "dots" | "grid" | "stripes";
  elevated?: boolean;
  inset?: boolean;
}

/**
 * Primary AOI Memphis geometric surface panel with crisp 2px outline and hard offset shadow.
 */
export function MemphisPanel({
  tone = "default",
  pattern = "none",
  elevated = false,
  inset = false,
  className,
  children,
  ...props
}: MemphisPanelProps) {
  return (
    <div
      className={cn(
        "relative overflow-hidden rounded-[var(--radius-md)]",
        inset
          ? "border-[1.5px] border-[var(--border-default)] bg-[var(--surface-inset)]"
          : "border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)]",
        !inset && (elevated ? "shadow-[var(--shadow-memphis-lg)]" : "shadow-[var(--shadow-memphis-md)]"),
        pattern === "dots" && "memphis-dots",
        pattern === "grid" && "memphis-grid",
        pattern === "stripes" && "memphis-stripes",
        className,
      )}
      {...props}
    >
      {tone !== "default" && !inset && (
        <div
          aria-hidden="true"
          className={cn("h-1.5 w-full border-b border-[var(--memphis-ink-border)]", TONE_ACCENT_BAR[tone])}
        />
      )}
      {children}
    </div>
  );
}

/**
 * Numbered Memphis geometric section plaque (01, 02, 03...).
 */
export function MemphisSectionMarker({
  index,
  tone = "mustard",
  className,
}: {
  index: string;
  tone?: MemphisTone;
  className?: string;
}) {
  return (
    <span
      className={cn(
        "inline-flex h-6 min-w-7 items-center justify-center rounded-[4px] border-2 border-[var(--memphis-ink-border)] px-1.5 font-pixel text-[10px] font-bold leading-none shadow-[var(--shadow-memphis-xs)]",
        tone === "mustard" && "bg-[var(--memphis-mustard)] text-[#17161f]",
        tone === "teal" && "bg-[var(--memphis-teal)] text-[#17161f]",
        tone === "coral" && "bg-[var(--memphis-coral)] text-white",
        tone === "cobalt" && "bg-[var(--memphis-cobalt)] text-white",
        tone === "lavender" && "bg-[var(--memphis-lavender)] text-[#17161f]",
        tone === "default" && "bg-[var(--surface-2)] text-[var(--text-primary)]",
        className,
      )}
    >
      {index}
    </span>
  );
}

/**
 * Lightweight inline SVG Memphis zigzag / geometric divider.
 */
export function MemphisDivider({
  variant = "zigzag",
  className,
}: {
  variant?: "zigzag" | "blocks";
  className?: string;
}) {
  if (variant === "blocks") {
    return (
      <div aria-hidden="true" className={cn("flex items-center gap-1.5 py-1", className)}>
        <span className="h-2 w-6 rounded-[2px] border border-[var(--memphis-ink-border)] bg-[var(--memphis-teal)]" />
        <span className="size-2 rounded-full border border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)]" />
        <span className="h-2 w-3 rounded-[2px] border border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)]" />
        <span className="h-[2px] flex-1 bg-[var(--border-default)]" />
      </div>
    );
  }
  return (
    <div aria-hidden="true" className={cn("flex items-center gap-3 py-0.5", className)}>
      <svg width="56" height="10" viewBox="0 0 56 10" fill="none" className="shrink-0 text-[var(--memphis-teal)]">
        <path
          d="M1 8L7 2L13 8L19 2L25 8L31 2L37 8L43 2L49 8L55 2"
          stroke="currentColor"
          strokeWidth="2.2"
          strokeLinecap="square"
          strokeLinejoin="miter"
        />
      </svg>
      <span className="h-[2px] flex-1 bg-[var(--border-subtle)]" />
    </div>
  );
}

/**
 * Tactile Memphis geometric status stamp / chip.
 */
export function MemphisChip({
  tone = "default",
  children,
  className,
}: {
  tone?: MemphisTone;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-[4px] border-[1.5px] border-[var(--memphis-ink-border)] px-2 py-0.5 font-mono text-[11px] font-semibold leading-tight",
        TONE_BADGE_BG[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}
