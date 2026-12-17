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
 * Swiss/editorial page masthead combining archival typography with crisp
 * operational instrument controls.
 */
export function EditorialPageHeader({
  eyebrow,
  title,
  subtitle,
  serifTitle = false,
  meta,
  actions,
  className,
}: EditorialPageHeaderProps) {
  return (
    <header
      className={cn(
        "relative overflow-hidden rounded-[var(--radius-md)] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-4 shadow-[var(--shadow-memphis-md)] sm:px-6 sm:py-5",
        className,
      )}
    >
      {/* Top Memphis geometric accent bar */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-x-0 top-0 flex h-1.5 border-b border-[var(--memphis-ink-border)]"
      >
        <span className="w-1/3 bg-[var(--memphis-teal)]" />
        <span className="w-1/4 bg-[var(--memphis-mustard)]" />
        <span className="w-1/5 bg-[var(--memphis-coral)]" />
        <span className="flex-1 bg-[var(--memphis-cobalt)]" />
      </div>

      {/* Subtle Memphis geometric corner motif */}
      <svg
        aria-hidden="true"
        width="68"
        height="24"
        viewBox="0 0 68 24"
        fill="none"
        className="pointer-events-none absolute right-4 top-3 hidden opacity-35 sm:block"
      >
        <path
          d="M2 16L10 6L18 16L26 6L34 16L42 6"
          stroke="var(--memphis-teal)"
          strokeWidth="2.4"
          strokeLinecap="square"
        />
        <circle cx="58" cy="11" r="5" fill="var(--memphis-mustard)" stroke="var(--memphis-ink-border)" strokeWidth="1.5" />
      </svg>

      <div className="mt-1 flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0 space-y-1.5">
          {eyebrow && (
            <div className="inline-flex items-center gap-2 rounded-[4px] border border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard-bg)] px-2 py-0.5">
              <span
                aria-hidden="true"
                className="inline-block size-2 rounded-full border border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)]"
              />
              <span className="font-mono text-[10px] font-bold uppercase tracking-[0.14em] text-[var(--text-primary)]">
                {eyebrow}
              </span>
            </div>
          )}
          <h1
            className={cn(
              serifTitle ? "heading-masthead" : "heading-page",
              "text-[var(--text-primary)]",
            )}
          >
            {title}
          </h1>
          {subtitle && (
            <p className="max-w-2xl text-[13px] leading-relaxed text-[var(--text-secondary)]">
              {subtitle}
            </p>
          )}
        </div>

        {actions && (
          <div className="flex flex-wrap items-center gap-2.5">{actions}</div>
        )}
      </div>

      {meta && (
        <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1.5 border-t border-[var(--border-subtle)] pt-2.5 text-xs text-[var(--text-secondary)]">
          {meta}
        </div>
      )}
    </header>
  );
}
