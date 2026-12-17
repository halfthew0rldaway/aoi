import { cn } from "@/lib/utils";

export interface KeyValueItem {
  label: string;
  value: string | number;
  detail?: string;
  tone?: "default" | "accent" | "warm" | "success" | "warning" | "danger";
}

export interface KeyValueStripProps {
  items: readonly KeyValueItem[];
  columns?: 2 | 3 | 4 | 5;
  className?: string;
}

const TONE_CLASS: Record<NonNullable<KeyValueItem["tone"]>, string> = {
  default: "text-[var(--text-primary)]",
  accent: "text-[var(--accent-soft)]",
  warm: "text-[var(--editorial-warm)]",
  success: "text-[var(--status-success-text)]",
  warning: "text-[var(--status-warning-text)]",
  danger: "text-[var(--status-danger-text)]",
};

const COL_CLASS: Record<NonNullable<KeyValueStripProps["columns"]>, string> = {
  2: "sm:grid-cols-2",
  3: "sm:grid-cols-3",
  4: "sm:grid-cols-2 lg:grid-cols-4",
  5: "sm:grid-cols-2 lg:grid-cols-5",
};

/**
 * Hairline-divided borderless Swiss property strip.
 * Presents comparable metrics with equal columns and aligned baselines without boxed cards.
 */
export function KeyValueStrip({
  items,
  columns,
  className,
}: KeyValueStripProps) {
  const resolvedColumns: NonNullable<KeyValueStripProps["columns"]> =
    columns ?? (items.length === 5 ? 5 : items.length === 3 ? 3 : items.length === 2 ? 2 : 4);
  return (
    <dl
      className={cn(
        "grid grid-cols-2 gap-x-6 gap-y-4 border-y border-[var(--border-subtle)] py-4",
        COL_CLASS[resolvedColumns],
        className,
      )}
    >
      {items.map((item) => (
        <div key={item.label} className="min-w-0 space-y-1">
          <dt className="eyebrow-label truncate">{item.label}</dt>
          <dd
            className={cn(
              "font-display text-xl font-semibold leading-none tracking-tight font-mono-tabular",
              TONE_CLASS[item.tone ?? "default"],
            )}
          >
            {item.value}
          </dd>
          {item.detail && (
            <p className="truncate text-[11px] text-[var(--text-muted)]">
              {item.detail}
            </p>
          )}
        </div>
      ))}
    </dl>
  );
}
