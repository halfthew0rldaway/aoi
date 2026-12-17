import * as React from "react";
import { cn } from "@/lib/utils";

export type BadgeVariant =
  | "neutral"
  | "accent"
  | "success"
  | "warning"
  | "danger"
  | "info";

export interface BadgeProps extends React.HTMLAttributes<HTMLSpanElement> {
  variant?: BadgeVariant;
}

const VARIANT_CLASSES: Record<BadgeVariant, string> = {
  neutral:
    "border-[var(--memphis-ink-border)] bg-[var(--surface-2)] text-[var(--text-primary)]",
  accent:
    "border-[var(--memphis-ink-border)] bg-[var(--memphis-cobalt-bg)] text-[var(--status-info-text)]",
  success:
    "border-[var(--memphis-ink-border)] bg-[var(--memphis-teal-bg)] text-[var(--status-success-text)]",
  warning:
    "border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard-bg)] text-[var(--status-warning-text)]",
  danger:
    "border-[var(--memphis-ink-border)] bg-[var(--memphis-coral-bg)] text-[var(--status-danger-text)]",
  info: "border-[var(--memphis-ink-border)] bg-[var(--memphis-lavender-bg)] text-[var(--memphis-lavender)]",
};

export function Badge({
  variant = "neutral",
  className,
  ...props
}: BadgeProps) {
  return (
    <span
      className={cn(
        "inline-flex shrink-0 items-center gap-1.5 rounded-[4px] border-[1.5px] px-2 py-0.5 font-mono text-[11px] font-semibold leading-4",
        VARIANT_CLASSES[variant],
        className,
      )}
      {...props}
    />
  );
}
