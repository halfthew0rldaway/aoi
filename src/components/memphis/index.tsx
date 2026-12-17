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
        "inline-flex h-6 min-w-7 items-center justify-center rounded-[4px] border-2 border-[var(--memphis-ink-border)] px-1.5 font-mono text-[11px] font-bold leading-none shadow-[var(--shadow-memphis-xs)]",
        tone === "mustard" && "bg-[var(--memphis-mustard)] text-[#171717]",
        tone === "teal" && "bg-[var(--memphis-teal)] text-[#171717]",
        tone === "coral" && "bg-[var(--memphis-coral)] text-white",
        tone === "cobalt" && "bg-[var(--memphis-cobalt)] text-white",
        tone === "lavender" && "bg-[var(--memphis-lavender)] text-[#171717]",
        tone === "default" && "bg-[var(--surface-2)] text-[var(--text-primary)]",
        className,
      )}
    >
      {index}
    </span>
  );
}

/**
 * Iconic Memphis Group 1981 Bacterio laminate + coral semicircle + cobalt wedge motif.
 * Strictly decorative — always keep body text on solid foreground plates.
 */
export function MemphisBacterioMotif({ className }: { className?: string }) {
  return (
    <div
      aria-hidden="true"
      className={cn(
        "memphis-bacterio relative overflow-hidden rounded-[6px] border-2 border-[var(--memphis-ink-border)] shadow-[4px_4px_0_var(--memphis-teal)]",
        className,
      )}
    >
      {/* Coral semicircle */}
      <span className="pointer-events-none absolute -right-4 -top-4 size-12 rounded-full border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)]" />
      {/* Coral squiggle */}
      <svg
        width="54"
        height="14"
        viewBox="0 0 54 14"
        fill="none"
        className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2"
      >
        <path
          d="M2 8C6 2 10 2 14 8C18 14 22 14 26 8C30 2 34 2 38 8C42 14 46 14 52 7"
          stroke="var(--memphis-coral)"
          strokeWidth="3"
          strokeLinecap="round"
        />
      </svg>
      {/* Cobalt bottom-left wedge */}
      <span
        className="pointer-events-none absolute bottom-0 left-0 size-7 bg-[var(--memphis-cobalt)]"
        style={{ clipPath: "polygon(0 0, 0 100%, 100% 100%)" }}
      />
    </div>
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

export interface TelemetryMetric {
  label: string;
  value: React.ReactNode;
  tone?: MemphisTone;
  hint?: string;
}

const TONE_DOT: Record<MemphisTone, string> = {
  default: "bg-[var(--text-muted)]",
  teal: "bg-[var(--memphis-teal)]",
  coral: "bg-[var(--memphis-coral)]",
  mustard: "bg-[var(--memphis-mustard)]",
  cobalt: "bg-[var(--memphis-cobalt)]",
  lavender: "bg-[var(--memphis-lavender)]",
};

const TONE_TEXT: Record<MemphisTone, string> = {
  default: "text-[var(--text-primary)]",
  teal: "text-[var(--status-success-text)]",
  coral: "text-[var(--status-danger-text)]",
  mustard: "text-[var(--status-warning-text)]",
  cobalt: "text-[var(--status-info-text)]",
  lavender: "text-[var(--memphis-lavender)]",
};

/**
 * Unboxed editorial telemetry ribbon — replaces generic 4–5 KPI card rows
 * with calm, high-contrast inline typography and geometric accent pips.
 */
export function MemphisTelemetryRibbon({
  metrics,
  className,
}: {
  metrics: TelemetryMetric[];
  className?: string;
}) {
  return (
    <div
      className={cn(
        "flex flex-wrap items-center gap-x-7 gap-y-2.5 border-y border-[var(--border-default)] py-3",
        className,
      )}
    >
      {metrics.map((m, idx) => (
        <div
          key={m.label}
          className={cn(
            "flex items-baseline gap-2.5",
            idx > 0 && "sm:border-l sm:border-[var(--border-subtle)] sm:pl-7",
          )}
        >
          <span
            aria-hidden="true"
            className={cn("inline-block size-2 shrink-0 rounded-full", TONE_DOT[m.tone ?? "default"])}
          />
          <div className="flex items-baseline gap-2">
            <span className={cn("font-editorial text-[26px] leading-none tabular-nums", TONE_TEXT[m.tone ?? "default"])}>
              {m.value}
            </span>
            <span className="font-mono text-[10px] font-semibold uppercase tracking-[0.14em] text-[var(--text-muted)]">
              {m.label}
            </span>
            {m.hint && (
              <span className="hidden font-mono text-[10px] text-[var(--text-muted)] xl:inline">
                · {m.hint}
              </span>
            )}
          </div>
        </div>
      ))}
    </div>
  );
}

/**
 * Art-directed asymmetric editorial masthead for AOI modules.
 * Preserves Instrument Serif display typography and uses a restrained geometric
 * accent signature rather than a heavy uniform box.
 */
export function MemphisEditorialMasthead({
  eyebrow,
  title,
  subtitle,
  tone = "teal",
  badge,
  actions,
  className,
}: {
  eyebrow: string;
  title: string;
  subtitle?: string;
  tone?: MemphisTone;
  badge?: React.ReactNode;
  actions?: React.ReactNode;
  className?: string;
}) {
  return (
    <header
      className={cn(
        "relative flex flex-col gap-4 pb-1 sm:flex-row sm:items-end sm:justify-between",
        className,
      )}
    >
      <div className="min-w-0 space-y-1.5">
        <div className="flex flex-wrap items-center gap-2">
          <span
            aria-hidden="true"
            className={cn(
              "inline-block h-2.5 w-6 rounded-full border border-[var(--memphis-ink-border)]",
              TONE_ACCENT_BAR[tone],
            )}
          />
          <span className="font-mono text-[10px] font-bold uppercase tracking-[0.18em] text-[var(--text-muted)]">
            {eyebrow}
          </span>
          {badge}
        </div>
        <h1 className="font-editorial text-[34px] leading-[1.02] tracking-[-0.015em] text-[var(--text-primary)] sm:text-[42px]">
          {title}
        </h1>
        {subtitle && (
          <p className="max-w-2xl text-[13px] leading-relaxed text-[var(--text-secondary)]">
            {subtitle}
          </p>
        )}
      </div>
      {actions && <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div>}
    </header>
  );
}
