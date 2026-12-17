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
        "flex flex-col gap-3 border-b border-[var(--border-subtle)] pb-4",
        className,
      )}
    >
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="min-w-0 space-y-1">
          {eyebrow && (
            <div className="flex items-center gap-2">
              <span
                aria-hidden="true"
                className="inline-block size-1.5 rounded-full bg-[var(--editorial-warm)]"
              />
              <span className="eyebrow-label">{eyebrow}</span>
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
          <div className="flex flex-wrap items-center gap-2">{actions}</div>
        )}
      </div>

      {meta && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs text-[var(--text-muted)]">
          {meta}
        </div>
      )}
    </header>
  );
}
