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
    "border-[var(--border-subtle)] bg-[var(--surface-2)] text-[var(--text-secondary)]",
  accent:
    "border-[var(--accent-signal)]/30 bg-[var(--accent-muted)] text-[var(--accent-soft)]",
  success:
    "border-[var(--status-success)]/30 bg-[var(--status-success-bg)] text-[var(--status-success-text)]",
  warning:
    "border-[var(--status-warning)]/30 bg-[var(--status-warning-bg)] text-[var(--status-warning-text)]",
  danger:
    "border-[var(--status-danger)]/30 bg-[var(--status-danger-bg)] text-[var(--status-danger-text)]",
  info: "border-[var(--status-info)]/30 bg-[var(--status-info-bg)] text-[var(--status-info-text)]",
};

export function Badge({
  variant = "neutral",
  className,
  ...props
}: BadgeProps) {
  return (
    <span
      className={cn(
        "inline-flex shrink-0 items-center gap-1.5 rounded-md border px-2 py-0.5 text-xs font-medium leading-4",
        VARIANT_CLASSES[variant],
        className,
      )}
      {...props}
    />
  );
}
