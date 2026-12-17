import * as React from "react";
import { motion } from "motion/react";
import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import { cn } from "@/lib/utils";

export interface AnimatedTabItem<T extends string = string> {
  id: T;
  label: string;
  icon?: React.ComponentType<{ className?: string; strokeWidth?: number }>;
  badge?: string | number;
}

export interface AnimatedTabsProps<T extends string = string> {
  items: readonly AnimatedTabItem<T>[];
  value: T;
  onChange: (value: T) => void;
  ariaLabel: string;
  layoutId: string;
  variant?: "segmented" | "underline";
  className?: string;
}

/**
 * 21st.dev / Motion-Primitives inspired spring tab bar adapted to AOI tokens.
 * Respects `prefers-reduced-motion` and provides full ARIA tablist semantics.
 */
export function AnimatedTabs<T extends string = string>({
  items,
  value,
  onChange,
  ariaLabel,
  layoutId,
  variant = "segmented",
  className,
}: AnimatedTabsProps<T>) {
  const reducedMotion = usePrefersReducedMotion();

  if (variant === "underline") {
    return (
      <div
        role="tablist"
        aria-label={ariaLabel}
        className={cn(
          "flex flex-wrap items-center gap-1 border-b border-[var(--border-subtle)]",
          className,
        )}
      >
        {items.map((item) => {
          const active = item.id === value;
          const Icon = item.icon;
          return (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => onChange(item.id)}
              className={cn(
                "relative inline-flex min-h-10 items-center gap-2 px-3 py-2 text-[13px] transition-colors duration-150 sm:min-h-9",
                active
                  ? "font-medium text-[var(--text-primary)]"
                  : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
              )}
            >
              {Icon && (
                <Icon
                  className={cn(
                    "size-3.5 shrink-0",
                    active ? "text-[var(--accent-soft)]" : "text-[var(--text-muted)]",
                  )}
                  strokeWidth={1.6}
                />
              )}
              <span>{item.label}</span>
              {item.badge !== undefined && (
                <span className="rounded bg-[var(--surface-2)] px-1.5 py-0.5 font-mono-tabular text-[10.5px] text-[var(--text-secondary)]">
                  {item.badge}
                </span>
              )}
              {active && (
                <motion.span
                  layoutId={layoutId}
                  transition={
                    reducedMotion
                      ? { duration: 0 }
                      : { type: "spring", stiffness: 460, damping: 36 }
                  }
                  aria-hidden="true"
                  className="absolute inset-x-1.5 bottom-0 h-[2px] rounded-full bg-[var(--editorial-warm)]"
                />
              )}
            </button>
          );
        })}
      </div>
    );
  }

  return (
    <div
      role="tablist"
      aria-label={ariaLabel}
      className={cn(
        "inline-flex flex-wrap items-center gap-0.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-inset)] p-1",
        className,
      )}
    >
      {items.map((item) => {
        const active = item.id === value;
        const Icon = item.icon;
        return (
          <button
            key={item.id}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => onChange(item.id)}
            className={cn(
              "relative inline-flex min-h-8 items-center gap-1.5 rounded-md px-3 text-xs transition-colors duration-150",
              active
                ? "font-medium text-[var(--text-primary)]"
                : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
            )}
          >
            {active && (
              <motion.span
                layoutId={layoutId}
                transition={
                  reducedMotion
                    ? { duration: 0 }
                    : { type: "spring", stiffness: 480, damping: 38 }
                }
                aria-hidden="true"
                className="absolute inset-0 rounded-md border border-[var(--border-default)] bg-[var(--surface-2)] shadow-[0_1px_0_rgba(255,255,255,0.05)_inset]"
              />
            )}
            <span className="relative z-10 inline-flex items-center gap-1.5">
              {Icon && (
                <Icon
                  className={cn(
                    "size-3.5 shrink-0",
                    active ? "text-[var(--accent-soft)]" : "text-[var(--text-muted)]",
                  )}
                  strokeWidth={1.6}
                />
              )}
              <span>{item.label}</span>
              {item.badge !== undefined && (
                <span className="rounded bg-[var(--surface-3)] px-1.5 py-0.5 font-mono-tabular text-[10px] text-[var(--text-secondary)]">
                  {item.badge}
                </span>
              )}
            </span>
          </button>
        );
      })}
    </div>
  );
}
