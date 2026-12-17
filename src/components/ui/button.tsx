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
    "border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] text-[#17161f] font-bold shadow-[var(--shadow-memphis-sm)] hover:-translate-x-px hover:-translate-y-px hover:shadow-[var(--shadow-memphis-md)] active:translate-x-[2px] active:translate-y-[2px] active:shadow-none disabled:bg-[var(--surface-2)] disabled:text-[var(--text-muted)] disabled:shadow-none",
  accent:
    "border-[var(--memphis-ink-border)] bg-[var(--memphis-cobalt)] text-white font-semibold shadow-[var(--shadow-memphis-sm)] hover:-translate-x-px hover:-translate-y-px hover:shadow-[var(--shadow-memphis-md)] active:translate-x-[2px] active:translate-y-[2px] active:shadow-none disabled:opacity-45",
  secondary:
    "border-[var(--memphis-ink-border)] bg-[var(--surface-1)] text-[var(--text-primary)] font-semibold shadow-[var(--shadow-memphis-xs)] hover:-translate-x-px hover:-translate-y-px hover:bg-[var(--surface-2)] hover:shadow-[var(--shadow-memphis-sm)] active:translate-x-[2px] active:translate-y-[2px] active:shadow-none disabled:opacity-45",
  ghost:
    "border-transparent bg-transparent text-[var(--text-secondary)] hover:border-[var(--border-default)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)] disabled:opacity-40",
  danger:
    "border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)] text-white font-semibold shadow-[var(--shadow-memphis-xs)] hover:-translate-x-px hover:-translate-y-px hover:shadow-[var(--shadow-memphis-sm)] active:translate-x-[2px] active:translate-y-[2px] active:shadow-none disabled:opacity-45",
  warning:
    "border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard-bg)] text-[var(--status-warning-text)] font-semibold shadow-[var(--shadow-memphis-xs)] hover:-translate-x-px hover:-translate-y-px active:translate-x-[2px] active:translate-y-[2px] active:shadow-none disabled:opacity-45",
};

const SIZE_CLASSES: Record<ButtonSize, string> = {
  xs: "h-7 px-2.5 text-[11px] gap-1.5 rounded-[5px]",
  sm: "h-8 px-3 text-xs gap-1.5 rounded-[6px]",
  md: "h-9 px-3.5 text-xs gap-2 rounded-[6px]",
  icon: "size-9 p-0 rounded-[6px]",
};

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant = "secondary", size = "sm", type = "button", ...props }, ref) => (
    <button
      ref={ref}
      type={type}
      className={cn(
        "inline-flex shrink-0 items-center justify-center border-2 font-display transition-all duration-100 select-none disabled:pointer-events-none",
        VARIANT_CLASSES[variant],
        SIZE_CLASSES[size],
        className,
      )}
      {...props}
    />
  ),
);

Button.displayName = "Button";
