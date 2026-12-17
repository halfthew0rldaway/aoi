import * as React from "react";
import { cn } from "@/lib/utils";

export interface EditorialSectionProps {
  index?: string;
  title: string;
  subtitle?: string;
  actions?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
  noTopBorder?: boolean;
}

/**
 * Unboxed Swiss/editorial section band with aligned index, display heading,
 * optional controls, and clean content canvas — avoids repetitive card-in-card nesting.
 */
export function EditorialSection({
  index,
  title,
  subtitle,
  actions,
  children,
  className,
  noTopBorder = false,
}: EditorialSectionProps) {
  return (
    <section
      aria-label={title}
      className={cn(
        "flex flex-col gap-4",
        !noTopBorder && "border-t border-[var(--border-subtle)] pt-5",
        className,
      )}
    >
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <div className="flex items-center gap-2">
            {index && (
              <span className="font-mono text-[10.5px] font-semibold tracking-[0.14em] text-[var(--editorial-warm)]">
                {index}
              </span>
            )}
            <h2 className="font-display text-base font-semibold tracking-tight text-[var(--text-primary)]">
              {title}
            </h2>
          </div>
          {subtitle && (
            <p className="text-xs leading-relaxed text-[var(--text-secondary)]">
              {subtitle}
            </p>
          )}
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </div>

      <div className="min-w-0">{children}</div>
    </section>
  );
}
