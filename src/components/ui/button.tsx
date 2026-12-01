import * as React from "react";
import { cn } from "@/lib/utils";

export type ButtonVariant =
  | "primary"
  | "accent"
  | "secondary"
  | "ghost"
  | "danger"
  | "warning";

export type ButtonSize = "xs" | "sm" | "md" | "icon";

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
}

const VARIANT_CLASSES: Record<ButtonVariant, string> = {
  primary:
    "border-transparent bg-[var(--text-primary)] text-[var(--bg-base)] font-medium hover:bg-white/90 disabled:bg-[var(--surface-2)] disabled:text-[var(--text-muted)] disabled:border-[var(--border-subtle)]",
  accent:
    "border-[var(--accent-signal)]/50 bg-[var(--accent-signal)]/15 text-[var(--text-primary)] font-medium hover:bg-[var(--accent-signal)]/25 hover:border-[var(--accent-signal)]/75 disabled:opacity-45",
  secondary:
    "border-[var(--border-default)] bg-[var(--surface-2)] text-[var(--text-primary)] font-medium hover:border-[var(--border-strong)] hover:bg-[var(--surface-3)] disabled:opacity-45",
  ghost:
    "border-transparent bg-transparent text-[var(--text-secondary)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)] disabled:opacity-40",
  danger:
    "border-red-500/40 bg-red-500/12 text-red-300 font-medium hover:bg-red-500/22 hover:border-red-500/60 disabled:opacity-45",
  warning:
    "border-amber-500/35 bg-amber-500/12 text-amber-200 font-medium hover:bg-amber-500/20 hover:border-amber-500/55 disabled:opacity-45",
};

const SIZE_CLASSES: Record<ButtonSize, string> = {
  xs: "h-7 px-2.5 text-[11px] gap-1.5 rounded-md",
  sm: "h-8 px-3 text-xs gap-1.5 rounded-lg",
  md: "h-9 px-3.5 text-xs gap-2 rounded-lg",
  icon: "size-9 p-0 rounded-lg",
};

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant = "secondary", size = "sm", type = "button", ...props }, ref) => (
    <button
      ref={ref}
      type={type}
      className={cn(
        "inline-flex shrink-0 items-center justify-center border transition-all duration-150 select-none active:scale-[0.98] disabled:pointer-events-none disabled:active:scale-100",
        VARIANT_CLASSES[variant],
        SIZE_CLASSES[size],
        className,
      )}
      {...props}
    />
  ),
);

Button.displayName = "Button";
