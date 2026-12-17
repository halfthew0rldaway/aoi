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
          "flex flex-wrap items-center gap-2 border-b-2 border-[var(--border-default)] pb-2.5",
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
                "relative inline-flex min-h-9 items-center gap-2 rounded-[6px] border-2 px-3 py-1.5 font-display text-[13px] transition-all duration-100",
                active
                  ? "border-[var(--memphis-ink-border)] bg-[var(--memphis-teal)] font-bold text-[#17161f] shadow-[var(--shadow-memphis-xs)]"
                  : "border-transparent bg-transparent font-medium text-[var(--text-secondary)] hover:border-[var(--border-default)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]",
              )}
            >
              {Icon && (
                <Icon
                  className={cn(
                    "size-3.5 shrink-0",
                    active ? "text-[#17161f]" : "text-[var(--text-muted)]",
                  )}
                  strokeWidth={2}
                />
              )}
              <span>{item.label}</span>
              {item.badge !== undefined && (
                <span
                  className={cn(
                    "rounded-[4px] border px-1.5 py-0.5 font-mono-tabular text-[10px] font-bold",
                    active
                      ? "border-[#17161f]/40 bg-white/80 text-[#17161f]"
                      : "border-[var(--border-default)] bg-[var(--surface-2)] text-[var(--text-secondary)]",
                  )}
                >
                  {item.badge}
                </span>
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
        "inline-flex flex-wrap items-center gap-1 rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-inset)] p-1 shadow-[var(--shadow-memphis-xs)]",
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
              "relative inline-flex min-h-8 items-center gap-1.5 rounded-[5px] px-3 font-display text-xs transition-colors duration-150",
              active
                ? "font-bold text-[#17161f]"
                : "font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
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
                className="absolute inset-0 rounded-[5px] border-[1.5px] border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] shadow-[2px_2px_0_var(--memphis-shadow)]"
              />
            )}
            <span className="relative z-10 inline-flex items-center gap-1.5">
              {Icon && (
                <Icon
                  className={cn(
                    "size-3.5 shrink-0",
                    active ? "text-[#17161f]" : "text-[var(--text-muted)]",
                  )}
                  strokeWidth={2}
                />
              )}
              <span>{item.label}</span>
              {item.badge !== undefined && (
                <span
                  className={cn(
                    "rounded px-1.5 py-0.5 font-mono-tabular text-[10px] font-bold",
                    active
                      ? "bg-[#17161f]/15 text-[#17161f]"
                      : "bg-[var(--surface-3)] text-[var(--text-secondary)]",
                  )}
                >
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
