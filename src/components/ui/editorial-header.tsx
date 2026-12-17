import * as React from "react";
import { cn } from "@/lib/utils";

export interface EditorialPageHeaderProps {
  eyebrow?: string;
  title: string;
  subtitle?: string;
  serifTitle?: boolean;
  meta?: React.ReactNode;
  actions?: React.ReactNode;
  tone?: "teal" | "coral" | "mustard" | "cobalt" | "lavender";
  variant?: "editorial" | "studio";
  className?: string;
}

const TONE_PILL: Record<NonNullable<EditorialPageHeaderProps["tone"]>, string> = {
  teal: "bg-[var(--memphis-teal)]",
  coral: "bg-[var(--memphis-coral)]",
  mustard: "bg-[var(--memphis-mustard)]",
  cobalt: "bg-[var(--memphis-cobalt)]",
  lavender: "bg-[var(--memphis-lavender)]",
};

/**
 * AOI Experimental Memphis Editorial Masthead:
 * - "editorial" (default): calm, open asymmetric composition with Instrument Serif display title,
 *   signature Memphis geometric pip, hairline bottom rule, and generous negative space.
 * - "studio": split Milan 1981 color-field plaque for hero feature studios.
 */
export function EditorialPageHeader({
  eyebrow,
  title,
  subtitle,
  serifTitle = true,
  meta,
  actions,
  tone = "mustard",
  variant = "editorial",
  className,
}: EditorialPageHeaderProps) {
  if (variant === "editorial") {
    return (
      <header
        className={cn(
          "relative flex flex-col gap-4 border-b border-[var(--border-default)] pb-5",
          className,
        )}
      >
        <div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
          <div className="min-w-0 space-y-2">
            {eyebrow && (
              <div className="flex items-center gap-2">
                <span
                  aria-hidden="true"
                  className={cn(
                    "inline-block h-2.5 w-6 rounded-full border border-[var(--memphis-ink-border)]",
                    TONE_PILL[tone],
                  )}
                />
                <span className="font-mono text-[10px] font-bold uppercase tracking-[0.18em] text-[var(--text-muted)]">
                  {eyebrow}
                </span>
              </div>
            )}
            <h1
              className={cn(
                serifTitle
                  ? "font-editorial text-[34px] leading-[1.03] tracking-[-0.015em] sm:text-[42px]"
                  : "font-display text-2xl font-semibold tracking-tight",
                "text-[var(--text-primary)]",
              )}
            >
              {title}
            </h1>
            {subtitle && (
              <p className="max-w-2xl text-[13.5px] leading-relaxed text-[var(--text-secondary)]">
                {subtitle}
              </p>
            )}
          </div>

          {actions && (
            <div className="flex shrink-0 flex-wrap items-center gap-2">
              {actions}
            </div>
          )}
        </div>

        {meta && (
          <div className="flex flex-wrap items-center gap-x-5 gap-y-1.5 pt-1 text-xs text-[var(--text-secondary)]">
            {meta}
          </div>
        )}
      </header>
    );
  }

  return (
    <header
      className={cn(
        "relative grid grid-cols-1 overflow-hidden rounded-[var(--radius-md)] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] shadow-[var(--shadow-memphis-md)] lg:grid-cols-12",
        className,
      )}
    >
      {/* Left Solid Editorial Typography Plate */}
      <div className="relative flex flex-col justify-between gap-3 p-5 sm:px-6 sm:py-5 lg:col-span-8">
        <div className="min-w-0 space-y-2">
          {eyebrow && (
            <div className="inline-flex items-center gap-2 rounded-full border-[1.5px] border-[var(--memphis-ink-border)] bg-[var(--memphis-coral-bg)] px-2.5 py-0.5">
              <span
                aria-hidden="true"
                className="inline-block size-2 rounded-full border border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)]"
              />
              <span className="font-mono text-[10px] font-semibold uppercase tracking-[0.14em] text-[var(--text-primary)]">
                {eyebrow}
              </span>
            </div>
          )}
          <h1
            className={cn(
              serifTitle ? "heading-page" : "font-display text-2xl font-semibold tracking-tight",
              "text-[var(--text-primary)]",
            )}
          >
            {title}
          </h1>
          {subtitle && (
            <p className="max-w-2xl text-[13.5px] leading-relaxed text-[var(--text-secondary)]">
              {subtitle}
            </p>
          )}
        </div>

        {meta && (
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 border-t border-[var(--border-subtle)] pt-2.5 text-xs text-[var(--text-secondary)]">
            {meta}
          </div>
        )}
      </div>

      {/* Right Memphis 1981 Color-Field + Bacterio Action Zone */}
      <div className="relative flex flex-col justify-between gap-3 border-t-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)]/90 p-4 dark:bg-[var(--surface-2)] lg:col-span-4 lg:border-l-2 lg:border-t-0 sm:px-5">
        {/* Checkered Milan 1981 top grid strip */}
        <div
          aria-hidden="true"
          className="memphis-grid-strip pointer-events-none absolute inset-x-0 top-0 h-3 border-b-[1.5px] border-[var(--memphis-ink-border)] opacity-85"
        />

        {/* Controlled Bacterio squiggle & coral semicircle plate */}
        <div
          aria-hidden="true"
          className="memphis-bacterio pointer-events-none absolute bottom-2.5 right-3 hidden h-14 w-24 rounded-[4px] border-[1.5px] border-[var(--memphis-ink-border)] opacity-80 shadow-[3px_3px_0_var(--memphis-teal)] sm:block"
        >
          <span className="absolute -right-2.5 -top-2.5 size-7 rounded-full border-[1.5px] border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)]" />
          <span
            className="absolute bottom-0 left-0 size-4 bg-[var(--memphis-cobalt)]"
            style={{ clipPath: "polygon(0 0, 0 100%, 100% 100%)" }}
          />
        </div>

        <div className="relative z-10 mt-3 flex flex-wrap items-center gap-2 lg:my-auto lg:justify-end">
          {actions ? (
            actions
          ) : (
            <span className="rounded-[4px] border-[1.5px] border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-2.5 py-1 font-mono text-[10.5px] font-semibold uppercase tracking-[0.12em] text-[var(--text-primary)] shadow-[var(--shadow-memphis-xs)]">
              AOI · MILAN 81
            </span>
          )}
        </div>
      </div>
    </header>
  );
}
