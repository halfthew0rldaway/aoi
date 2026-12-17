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

const STRIPE_COLORS = [
  "bg-[var(--memphis-cobalt)]",
  "bg-[var(--memphis-teal)]",
  "bg-[var(--memphis-mustard)]",
  "bg-[var(--memphis-coral)]",
  "bg-[var(--memphis-lavender)]",
] as const;

/**
 * Memphis geometric metric strip — unified framed plaque with crisp dividers
 * and subtle top color tabs (never noisy separate boxes).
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
        "grid grid-cols-2 divide-x divide-y divide-[var(--border-default)] overflow-hidden rounded-[var(--radius-md)] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] shadow-[var(--shadow-memphis-sm)] lg:divide-y-0",
        COL_CLASS[resolvedColumns],
        className,
      )}
    >
      {items.map((item, idx) => (
        <div key={item.label} className="relative min-w-0 space-y-1.5 px-4 py-3.5">
          <span
            aria-hidden="true"
            className={cn("absolute inset-x-0 top-0 h-1.5 border-b border-[var(--memphis-ink-border)]/40", STRIPE_COLORS[idx % STRIPE_COLORS.length])}
          />
          <dt className="eyebrow-label truncate pt-1">{item.label}</dt>
          <dd
            className={cn(
              "font-display text-xl font-bold leading-none tracking-tight font-mono-tabular",
              TONE_CLASS[item.tone ?? "default"],
            )}
          >
            {item.value}
          </dd>
          {item.detail && (
            <p className="truncate text-[11px] text-[var(--text-secondary)]">
              {item.detail}
            </p>
          )}
        </div>
      ))}
    </dl>
  );
}
