import * as React from "react";
import { cn } from "@/lib/utils";

export interface EditorialPageHeaderProps {
  eyebrow?: string;
  title: string;
  subtitle?: string;
  serifTitle?: boolean;
  meta?: React.ReactNode;
  actions?: React.ReactNode;
  className?: string;
}

/**
 * Memphis Group 1981 split-field editorial masthead:
 * - Left: Locked editorial typography (Instrument Serif + Space Grotesk + IBM Plex Mono) on solid warm ivory/charcoal plate
 * - Right: Expressive Memphis yellow/aubergine color field with Bacterio squiggle accent & coral semicircle framing actions
 */
export function EditorialPageHeader({
  eyebrow,
  title,
  subtitle,
  serifTitle = true,
  meta,
  actions,
  className,
}: EditorialPageHeaderProps) {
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
