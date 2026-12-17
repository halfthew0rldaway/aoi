import { cn } from "@/lib/utils";

export interface MetricReadoutItem {
  label: string;
  value: string | number;
  hint?: string;
  tone?: "default" | "accent" | "warm" | "success" | "warning" | "danger";
}

export interface MetricReadoutProps {
  items: readonly MetricReadoutItem[];
  className?: string;
}

const TONE_CLASSES: Record<NonNullable<MetricReadoutItem["tone"]>, string> = {
  default: "text-[var(--text-primary)]",
  accent: "text-[var(--accent-soft)]",
  warm: "text-[var(--editorial-warm)]",
  success: "text-[var(--status-success-text)]",
  warning: "text-[var(--status-warning-text)]",
  danger: "text-[var(--status-danger-text)]",
};

/**
 * Hairline-divided tabular telemetry readout strip.
 * Replaces repetitive boxed SaaS KPI cards with crisp instrument typography.
 */
export function MetricReadout({ items, className }: MetricReadoutProps) {
  return (
    <div
      className={cn(
        "grid grid-cols-2 divide-y divide-[var(--border-subtle)] rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] sm:grid-cols-4 sm:divide-x sm:divide-y-0",
        className,
      )}
    >
      {items.map((item) => (
        <div key={item.label} className="flex min-w-0 flex-col gap-1 px-4 py-3">
          <span className="eyebrow-label truncate">{item.label}</span>
          <span
            className={cn(
              "font-mono-tabular text-lg font-semibold leading-tight tracking-tight",
              TONE_CLASSES[item.tone ?? "default"],
            )}
          >
            {item.value}
          </span>
          {item.hint && (
            <span className="truncate text-[11px] text-[var(--text-muted)]">
              {item.hint}
            </span>
          )}
        </div>
      ))}
    </div>
  );
}
