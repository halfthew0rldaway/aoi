import * as React from "react";
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import { AlertTriangle, ChevronDown, ChevronUp, ExternalLink, Pin } from "lucide-react";

import type {
  EditorialCategoryKey,
  EditorialMetricItem,
  EditorialSourceRef,
} from "@/components/chat/editorial/types";
import { cn } from "@/lib/utils";

export interface CategoryAccentTheme {
  strip: [string, string, string, string];
  fieldBg: string;
  fieldText: string;
  accent: string;
  chipBg: string;
  chipBorder: string;
}

export const CATEGORY_THEMES: Record<EditorialCategoryKey, CategoryAccentTheme> = {
  news: {
    strip: ["#F04432", "#171717", "#FFD400", "#16A995"],
    fieldBg: "#F04432",
    fieldText: "#FFFDF7",
    accent: "#F04432",
    chipBg: "var(--memphis-coral-bg)",
    chipBorder: "#F04432",
  },
  weather: {
    strip: ["#FFD400", "#F04432", "#315BEA", "#16A995"],
    fieldBg: "#315BEA",
    fieldText: "#FFFDF7",
    accent: "#315BEA",
    chipBg: "var(--memphis-cobalt-bg)",
    chipBorder: "#315BEA",
  },
  tech: {
    strip: ["#315BEA", "#FFD400", "#16A995", "#B59AE8"],
    fieldBg: "#315BEA",
    fieldText: "#FFFDF7",
    accent: "var(--accent-signal)",
    chipBg: "var(--memphis-cobalt-bg)",
    chipBorder: "var(--accent-signal)",
  },
  health: {
    strip: ["#16A995", "#FFD400", "#315BEA", "#F04432"],
    fieldBg: "#16A995",
    fieldText: "#171717",
    accent: "var(--status-success)",
    chipBg: "var(--memphis-teal-bg)",
    chipBorder: "var(--status-success)",
  },
  project: {
    strip: ["#16A995", "#315BEA", "#FFD400", "#B59AE8"],
    fieldBg: "#FFD400",
    fieldText: "#171717",
    accent: "var(--memphis-teal)",
    chipBg: "var(--memphis-mustard-bg)",
    chipBorder: "var(--memphis-ink-border)",
  },
  academic: {
    strip: ["#FFD400", "#B59AE8", "#16A995", "#F04432"],
    fieldBg: "#B59AE8",
    fieldText: "#171717",
    accent: "var(--memphis-lavender)",
    chipBg: "var(--memphis-lavender-bg)",
    chipBorder: "var(--memphis-lavender)",
  },
  finance: {
    strip: ["#16A995", "#FFD400", "#315BEA", "#F04432"],
    fieldBg: "#16A995",
    fieldText: "#FFFDF7",
    accent: "var(--memphis-teal)",
    chipBg: "var(--memphis-teal-bg)",
    chipBorder: "var(--memphis-teal)",
  },
  travel: {
    strip: ["#315BEA", "#16A995", "#FFD400", "#F04432"],
    fieldBg: "#16A995",
    fieldText: "#FFFDF7",
    accent: "var(--memphis-cobalt)",
    chipBg: "var(--memphis-teal-bg)",
    chipBorder: "var(--memphis-teal)",
  },
  diagnostic: {
    strip: ["#F04432", "#FFD400", "#315BEA", "#B59AE8"],
    fieldBg: "#F04432",
    fieldText: "#FFFDF7",
    accent: "var(--status-danger)",
    chipBg: "var(--memphis-coral-bg)",
    chipBorder: "var(--status-danger)",
  },
  briefing: {
    strip: ["#FFD400", "#F04432", "#315BEA", "#16A995"],
    fieldBg: "#FFD400",
    fieldText: "#171717",
    accent: "var(--memphis-mustard)",
    chipBg: "var(--memphis-mustard-bg)",
    chipBorder: "var(--memphis-ink-border)",
  },
};

/* ------------------------------------------------------------------ */
/* Framed Memphis + Editorial Outer Container                         */
/* ------------------------------------------------------------------ */
export function RichResponseShell({
  category,
  ariaLabel,
  testId,
  children,
  className,
}: {
  category: EditorialCategoryKey;
  ariaLabel: string;
  testId?: string;
  children: React.ReactNode;
  className?: string;
}) {
  const reduced = useReducedMotion();
  const theme = CATEGORY_THEMES[category];
  return (
    <motion.article
      aria-label={ariaLabel}
      data-testid={testId}
      initial={reduced ? false : { opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.24, ease: [0.22, 1, 0.36, 1] }}
      className={cn(
        "my-2.5 w-full overflow-hidden rounded-2xl border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] shadow-[4px_4px_0_var(--memphis-shadow)]",
        className,
      )}
    >
      <div className="flex h-1.5 w-full" aria-hidden="true">
        {theme.strip.map((color, idx) => (
          <div key={idx} className="flex-1" style={{ backgroundColor: color }} />
        ))}
      </div>
      {children}
    </motion.article>
  );
}

/* ------------------------------------------------------------------ */
/* Asymmetric Split Editorial Masthead                                */
/* ------------------------------------------------------------------ */
export function EditorialHero({
  category,
  eyebrow,
  headline,
  summary,
  meta,
  rightPlaque,
  rightBgOverride,
  rightTextOverride,
  onPin,
  pinLabel,
  footer,
}: {
  category: EditorialCategoryKey;
  eyebrow?: string;
  headline: string;
  summary?: string;
  meta?: React.ReactNode;
  rightPlaque?: React.ReactNode;
  rightBgOverride?: string;
  rightTextOverride?: string;
  onPin?: () => void;
  pinLabel?: string;
  footer?: React.ReactNode;
}) {
  const theme = CATEGORY_THEMES[category];
  const hasRight = Boolean(rightPlaque);

  return (
    <div
      className={cn(
        "grid grid-cols-1 border-b-2 border-[var(--memphis-ink-border)]",
        hasRight && "md:grid-cols-12",
      )}
    >
      <div
        className={cn(
          "flex flex-col justify-between gap-3 bg-[var(--surface-1)] p-4 sm:p-5 xl:p-6",
          hasRight && "md:col-span-8 xl:col-span-9",
        )}
      >
        <div className="space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              {eyebrow && (
                <span
                  className="inline-flex items-center gap-1.5 rounded-md border border-[var(--memphis-ink-border)] px-2 py-0.5 font-display text-[10px] font-bold uppercase tracking-[0.11em] text-[var(--text-primary)]"
                  style={{ backgroundColor: theme.chipBg }}
                >
                  {eyebrow}
                </span>
              )}
              {meta}
            </div>
            {onPin && (
              <button
                type="button"
                onClick={onPin}
                aria-label={pinLabel || `Pin ${headline}`}
                className="inline-flex h-6 items-center gap-1 rounded-md border border-[var(--border-default)] bg-[var(--surface-2)] px-2 font-mono text-[10px] font-medium text-[var(--text-secondary)] transition-colors hover:border-[var(--memphis-ink-border)] hover:text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)]"
              >
                <Pin className="size-2.5" strokeWidth={2} />
                <span>Pin</span>
              </button>
            )}
          </div>
          <h2 className="font-editorial text-[28px] leading-[1.07] tracking-[-0.015em] text-[var(--text-primary)] sm:text-[34px]">
            {headline}
          </h2>
          {summary && (
            <p className="max-w-[96ch] font-sans text-[13.5px] leading-[1.6] text-[var(--text-secondary)]">
              {summary}
            </p>
          )}
        </div>
        {footer && <div className="flex flex-wrap items-center gap-2 pt-1">{footer}</div>}
      </div>

      {hasRight && (
        <div
          className="relative flex items-center justify-between gap-4 overflow-hidden border-t-2 border-[var(--memphis-ink-border)] p-4 md:col-span-4 md:flex-col md:items-center md:justify-center md:border-l-2 md:border-t-0 md:p-5 xl:col-span-3"
          style={{
            backgroundColor: rightBgOverride || theme.fieldBg,
            color: rightTextOverride || theme.fieldText,
            backgroundImage:
              "radial-gradient(rgba(23,23,23,0.14) 1.25px, transparent 1.25px)",
            backgroundSize: "12px 12px",
          }}
        >
          <span
            aria-hidden="true"
            className="pointer-events-none absolute -bottom-6 -left-6 size-16 rounded-full border-2 border-[#171717]/20 bg-[#FFF7E8]/20"
          />
          <span
            aria-hidden="true"
            className="pointer-events-none absolute -right-4 -top-4 size-12 rounded-full border-2 border-current/25"
          />
          <div className="relative z-10 flex w-full flex-col items-center justify-center gap-1.5 text-center">
            {rightPlaque}
          </div>
        </div>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Section Header, Metric Strip, Status Badge, Tactile Card           */
/* ------------------------------------------------------------------ */
export function MemphisSectionHeader({
  title,
  count,
  right,
  className,
}: {
  title: string;
  count?: string | number;
  right?: React.ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("mb-2.5 flex flex-wrap items-center justify-between gap-2", className)}>
      <div className="flex items-center gap-2">
        <h3 className="font-display text-[11.5px] font-bold uppercase tracking-[0.09em] text-[var(--text-secondary)]">
          {title}
        </h3>
        {count != null && (
          <span className="rounded bg-[var(--surface-2)] px-1.5 py-0.5 font-mono-tabular text-[10px] font-medium text-[var(--text-muted)]">
            {count}
          </span>
        )}
      </div>
      {right}
    </div>
  );
}

export function MetricStrip({
  items,
  className,
}: {
  items: EditorialMetricItem[];
  className?: string;
}) {
  if (!items.length) return null;
  const cols =
    items.length <= 2
      ? "grid-cols-2"
      : items.length === 3
        ? "grid-cols-2 sm:grid-cols-3"
        : "grid-cols-2 sm:grid-cols-4";
  return (
    <div
      className={cn(
        "grid gap-px border-b border-[var(--border-subtle)] bg-[var(--border-subtle)]",
        cols,
        className,
      )}
    >
      {items.slice(0, 4).map((m, idx) => {
        const valueColor =
          m.status === "offline" || m.status === "warning"
            ? "text-[var(--status-danger-text)]"
            : m.status === "degraded"
              ? "text-[var(--status-warning-text)]"
              : m.status === "healthy" || m.status === "positive"
                ? "text-[var(--status-success-text)]"
                : "text-[var(--text-primary)]";
        return (
          <div
            key={`${m.label}-${idx}`}
            className={cn(
              "flex flex-col gap-0.5 bg-[var(--surface-2)]/90 px-4 py-3",
              items.length === 3 && idx === 2 && "col-span-2 sm:col-span-1",
            )}
          >
            <span className="font-mono text-[10px] uppercase tracking-[0.08em] text-[var(--text-muted)]">
              {m.label}
            </span>
            <span className={cn("font-mono-tabular text-[17px] font-bold leading-tight", valueColor)}>
              {m.value}
            </span>
            {m.detail && (
              <span className="truncate font-sans text-[11px] text-[var(--text-muted)]" title={m.detail}>
                {m.detail}
              </span>
            )}
          </div>
        );
      })}
    </div>
  );
}

export function StatusBadge({
  label,
  tone = "neutral",
}: {
  label: string;
  tone?: "success" | "warning" | "danger" | "info" | "neutral";
}) {
  const styles: Record<string, string> = {
    success: "border-[var(--status-success)]/60 bg-[var(--status-success-bg)] text-[var(--status-success-text)]",
    warning: "border-[var(--status-warning)]/60 bg-[var(--status-warning-bg)] text-[var(--text-primary)]",
    danger: "border-[var(--status-danger)]/60 bg-[var(--status-danger-bg)] text-[var(--status-danger-text)]",
    info: "border-[var(--status-info)]/60 bg-[var(--status-info-bg)] text-[var(--status-info-text)]",
    neutral: "border-[var(--border-default)] bg-[var(--surface-2)] text-[var(--text-secondary)]",
  };
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-md border px-1.5 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-[0.05em]",
        styles[tone],
      )}
    >
      {label}
    </span>
  );
}

export function TactileCard({
  children,
  className,
  interactive = false,
  onClick,
  ariaPressed,
}: {
  children: React.ReactNode;
  className?: string;
  interactive?: boolean;
  onClick?: () => void;
  ariaPressed?: boolean;
}) {
  const reduced = useReducedMotion();
  const baseClass = cn(
    "rounded-xl border border-[var(--border-default)] bg-[var(--bg-base)]/65 p-3.5 transition-shadow",
    interactive &&
      "cursor-pointer text-left hover:border-[var(--memphis-ink-border)] hover:shadow-[2px_2px_0_var(--memphis-shadow)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)]",
    ariaPressed &&
      "border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] shadow-[3px_3px_0_var(--memphis-shadow)]",
    className,
  );
  if (onClick) {
    return (
      <motion.button
        type="button"
        onClick={onClick}
        aria-pressed={ariaPressed}
        whileHover={reduced ? undefined : { y: -2 }}
        whileTap={reduced ? undefined : { y: 0 }}
        transition={{ duration: 0.14 }}
        className={baseClass}
      >
        {children}
      </motion.button>
    );
  }
  return <div className={baseClass}>{children}</div>;
}

/* ------------------------------------------------------------------ */
/* Zero-Rooted Animated Magnitude Bar                                 */
/* ------------------------------------------------------------------ */
export function AnimatedBar({
  value,
  max,
  color = "var(--accent-signal)",
  heightClass = "h-2.5",
}: {
  value: number;
  max: number;
  color?: string;
  heightClass?: string;
}) {
  const reduced = useReducedMotion();
  const pct = max > 0 ? Math.max(0, Math.min(100, (value / max) * 100)) : 0;
  return (
    <div className={cn("w-full overflow-hidden rounded-full bg-[var(--surface-3)]/70", heightClass)}>
      <motion.div
        initial={reduced ? false : { width: 0 }}
        animate={{ width: `${pct}%` }}
        transition={{ duration: 0.45, ease: [0.22, 1, 0.36, 1] }}
        className="h-full rounded-full"
        style={{ backgroundColor: color }}
      />
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Source Attribution, Expandable Details, Follow-Up Chips            */
/* ------------------------------------------------------------------ */
export function SourceAttributionBar({
  sources,
  note,
  lang = "id",
}: {
  sources?: EditorialSourceRef[];
  note?: string;
  lang?: "id" | "en";
}) {
  if ((!sources || sources.length === 0) && !note) return null;
  return (
    <div className="flex flex-wrap items-center gap-1.5 border-t border-[var(--border-subtle)] bg-[var(--surface-2)]/35 px-4 py-2.5">
      <span className="font-mono text-[10px] uppercase tracking-[0.08em] text-[var(--text-muted)]">
        {lang === "id" ? "Sumber:" : "Sources:"}
      </span>
      {(sources ?? []).map((src, idx) =>
        src.url ? (
          <a
            key={`${src.label}-${idx}`}
            href={src.url}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] px-2 py-0.5 font-mono text-[10.5px] text-[var(--text-secondary)] transition-colors hover:border-[var(--memphis-ink-border)] hover:text-[var(--text-primary)]"
          >
            <span>{src.label}</span>
            {src.date && <span className="text-[var(--text-muted)]">· {src.date}</span>}
            <ExternalLink className="size-2.5 shrink-0" strokeWidth={2} />
          </a>
        ) : (
          <span
            key={`${src.label}-${idx}`}
            className="inline-flex items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 py-0.5 font-mono text-[10.5px] text-[var(--text-secondary)]"
          >
            <span>{src.label}</span>
            {src.date && <span className="text-[var(--text-muted)]">· {src.date}</span>}
          </span>
        ),
      )}
      {note && <span className="ml-auto font-sans text-[11px] text-[var(--text-muted)]">{note}</span>}
    </div>
  );
}

export function ExpandableDetails({
  label,
  defaultOpen = false,
  children,
}: {
  label: string;
  defaultOpen?: boolean;
  children: React.ReactNode;
}) {
  const reduced = useReducedMotion();
  const [open, setOpen] = React.useState(defaultOpen);
  return (
    <div className="border-t border-[var(--border-subtle)]">
      <button
        type="button"
        onClick={() => setOpen((p) => !p)}
        aria-expanded={open}
        className="flex w-full items-center justify-between gap-2 bg-[var(--surface-2)]/40 px-4 py-2.5 text-left font-display text-[11.5px] font-semibold text-[var(--text-secondary)] transition-colors hover:bg-[var(--surface-2)]/75 hover:text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)]"
      >
        <span>{label}</span>
        {open ? <ChevronUp className="size-3.5 shrink-0" /> : <ChevronDown className="size-3.5 shrink-0" />}
      </button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div
            initial={reduced ? false : { opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: "auto" }}
            exit={reduced ? undefined : { opacity: 0, height: 0 }}
            transition={{ duration: 0.2 }}
            className="overflow-hidden border-t border-[var(--border-subtle)] bg-[var(--bg-base)]/65 p-4"
          >
            {children}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

export function FollowUpChips({
  prompts,
  onSendPrompt,
  rightSlot,
}: {
  prompts?: string[];
  onSendPrompt?: (prompt: string) => void;
  rightSlot?: React.ReactNode;
}) {
  if ((!prompts || prompts.length === 0) && !rightSlot) return null;
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-subtle)] bg-[var(--surface-2)]/35 px-4 py-2.5">
      <div className="flex flex-wrap items-center gap-1.5">
        {(prompts ?? []).slice(0, 4).map((prompt) =>
          onSendPrompt ? (
            <button
              key={prompt}
              type="button"
              onClick={() => onSendPrompt(prompt)}
              className="inline-flex items-center rounded-full border border-[var(--border-default)] bg-[var(--surface-1)] px-2.5 py-1 font-display text-[11px] font-medium text-[var(--text-secondary)] transition-colors hover:border-[var(--memphis-ink-border)] hover:text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)]"
            >
              {prompt}
            </button>
          ) : (
            <span
              key={prompt}
              className="inline-flex items-center rounded-full border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2.5 py-1 font-display text-[11px] text-[var(--text-muted)]"
            >
              {prompt}
            </span>
          ),
        )}
      </div>
      {rightSlot}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Safe Error Boundary + Graceful Readable Fallback                   */
/* ------------------------------------------------------------------ */
export class RichResponseFallback extends React.Component<
  { title?: string; fallbackText?: string; children: React.ReactNode },
  { hasError: boolean }
> {
  state = { hasError: false };

  static getDerivedStateFromError(): { hasError: boolean } {
    return { hasError: true };
  }

  render() {
    if (this.state.hasError) {
      return (
        <div
          role="status"
          className="my-2.5 flex items-start gap-2.5 rounded-xl border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-4 text-[13px] text-[var(--text-secondary)] shadow-[3px_3px_0_var(--memphis-shadow)]"
        >
          <AlertTriangle className="mt-0.5 size-4 shrink-0 text-[var(--status-warning)]" />
          <div className="space-y-1">
            <div className="font-display text-[13px] font-bold text-[var(--text-primary)]">
              {this.props.title || "Visual card unavailable"}
            </div>
            <p className="leading-relaxed">
              {this.props.fallbackText || "Showing simplified summary because this visual module failed to render."}
            </p>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}
