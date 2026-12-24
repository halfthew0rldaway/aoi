import * as React from "react";
import {
  Check,
  CheckCircle2,
  Clock,
  Compass,
  Copy,
  ExternalLink,
  GitCompare,
  LayoutGrid,
  List,
  ListChecks,
  Newspaper,
  Pin,
  Sparkles,
  Table2,
} from "lucide-react";

import { fridayCharacterController } from "@/character/controller";
import { EditorialBlockRegistry } from "@/components/chat/editorial/registry";
import type { NewEditorialBlock } from "@/components/chat/editorial/types";
import {
  NEW_EDITORIAL_BLOCK_TYPES,
  parseNewEditorialBlock,
} from "@/components/chat/editorial/validate";
import {
  EditorialWeatherCard,
  type EditorialWeatherBlock,
} from "@/components/chat/EditorialWeatherCard";
import { cn } from "@/lib/utils";

export interface PinnableCardPayload {
  title: string;
  subtitle?: string;
  note?: string;
  tag?: string;
  imageUrl?: string;
  sourceUrl?: string;
  lane?: string;
}

/**
 * Strictly allowlisted, schema-validated Generative UI response blocks.
 * Never executes arbitrary HTML, CSS, or JavaScript from model output.
 * All URLs are sanitized to https?:// only.
 */
export type AdaptiveBlock =
  | NewEditorialBlock
  | EditorialWeatherBlock
  | {
      type: "editorial_spread";
      status?: string;
      eyebrow?: string;
      meta?: Array<{ label: string; value: string }>;
      headline: string;
      body: string;
      imageUrl?: string;
      imageCaption?: string;
      highlights?: Array<{ label: string; detail?: string }>;
    }
  | {
      type: "news_digest";
      title: string;
      subtitle?: string;
      sources?: string[];
      items: Array<{
        source: string;
        date?: string;
        tag?: string;
        title: string;
        summary: string;
        url?: string;
        imageUrl?: string;
      }>;
    }
  | {
      type: "curated_cards";
      title?: string;
      items: Array<{
        title: string;
        description: string;
        category?: string;
        badge?: string;
        imageUrl?: string;
        url?: string;
        stats?: Array<{ label: string; value: string }>;
      }>;
    }
  | {
      type: "code_diff";
      filename: string;
      before: string;
      after: string;
      summaryTitle?: string;
      rootCause?: string;
      factors?: Array<{ title: string; tag?: string; detail?: string }>;
    }
  | {
      type: "key_takeaways";
      eyebrow?: string;
      title: string;
      sentiment?: "positive" | "warning" | "neutral";
      points: string[];
      metrics?: Array<{ value: string; label: string }>;
    }
  | {
      type: "editorial_summary";
      eyebrow?: string;
      headline: string;
      dek?: string;
      points: string[];
      sources?: string[];
    }
  | {
      type: "key_findings";
      title?: string;
      items: Array<{ label: string; detail: string; tag?: string }>;
    }
  | {
      type: "timeline";
      title?: string;
      steps: Array<{ when: string; title: string; detail?: string }>;
    }
  | {
      type: "comparison";
      title?: string;
      columns: string[];
      rows: string[][];
      highlightColumn?: number;
    }
  | {
      type: "checklist";
      title?: string;
      items: Array<{ label: string; done?: boolean; note?: string }>;
    }
  | {
      type: "scenario_calculator";
      title: string;
      subtitle?: string;
      unit?: string;
      budgetLimit?: number;
      assumptions?: string[];
      parameters: Array<{
        key: string;
        label: string;
        value: number;
        min: number;
        max: number;
        step?: number;
        multiplier?: number;
      }>;
    };

function isNonEmptyString(v: unknown): v is string {
  return typeof v === "string" && v.trim().length > 0;
}

function safeHttpUrl(v: unknown): string | undefined {
  if (!isNonEmptyString(v)) return undefined;
  const trimmed = v.trim();
  return /^https?:\/\/[^\s"'<>]+$/i.test(trimmed) ? trimmed : undefined;
}

export function parseValidatedAdaptiveBlock(rawJson: string): AdaptiveBlock | null {
  try {
    const parsed = JSON.parse(rawJson) as Record<string, unknown>;
    if (!parsed || typeof parsed !== "object") return null;

    if (isNonEmptyString(parsed.type) && NEW_EDITORIAL_BLOCK_TYPES.has(parsed.type)) {
      return parseNewEditorialBlock(parsed);
    }

    switch (parsed.type) {
      case "editorial_weather": {
        if (!isNonEmptyString(parsed.headline)) return null;
        const locations = Array.isArray(parsed.locations)
          ? parsed.locations
              .filter((loc): loc is Record<string, unknown> => Boolean(loc && typeof loc === "object"))
              .slice(0, 12)
          : [];
        const recommendations = Array.isArray(parsed.recommendations)
          ? parsed.recommendations
              .filter((rec): rec is Record<string, unknown> => Boolean(rec && typeof rec === "object"))
              .slice(0, 8)
          : [];
        return {
          ...(parsed as unknown as EditorialWeatherBlock),
          type: "editorial_weather",
          headline: parsed.headline.trim().slice(0, 180),
          locations: locations as unknown as EditorialWeatherBlock["locations"],
          recommendations: recommendations as unknown as EditorialWeatherBlock["recommendations"],
        };
      }

      case "editorial_spread": {
        if (!isNonEmptyString(parsed.headline) || !isNonEmptyString(parsed.body)) return null;
        const meta = Array.isArray(parsed.meta)
          ? parsed.meta
              .filter((m): m is Record<string, unknown> => Boolean(m && typeof m === "object"))
              .map((m) => ({
                label: isNonEmptyString(m.label) ? m.label.trim().slice(0, 40) : "",
                value: isNonEmptyString(m.value) ? m.value.trim().slice(0, 80) : "",
              }))
              .filter((m) => m.label && m.value)
              .slice(0, 4)
          : undefined;
        const highlights = Array.isArray(parsed.highlights)
          ? parsed.highlights
              .filter((h): h is Record<string, unknown> => Boolean(h && typeof h === "object"))
              .map((h) => ({
                label: isNonEmptyString(h.label) ? h.label.trim().slice(0, 80) : "",
                detail: isNonEmptyString(h.detail) ? h.detail.trim().slice(0, 140) : undefined,
              }))
              .filter((h) => h.label)
              .slice(0, 4)
          : undefined;
        return {
          type: "editorial_spread",
          status: isNonEmptyString(parsed.status) ? parsed.status.trim().slice(0, 48) : undefined,
          eyebrow: isNonEmptyString(parsed.eyebrow) ? parsed.eyebrow.trim().slice(0, 80) : undefined,
          meta,
          headline: parsed.headline.trim().slice(0, 160),
          body: parsed.body.trim().slice(0, 1200),
          imageUrl: safeHttpUrl(parsed.imageUrl),
          imageCaption: isNonEmptyString(parsed.imageCaption) ? parsed.imageCaption.trim().slice(0, 140) : undefined,
          highlights,
        };
      }

      case "news_digest": {
        if (!isNonEmptyString(parsed.title) || !Array.isArray(parsed.items)) return null;
        const items = parsed.items
          .filter((it): it is Record<string, unknown> => Boolean(it && typeof it === "object"))
          .map((it) => ({
            source: isNonEmptyString(it.source) ? it.source.trim().slice(0, 48) : "Source",
            date: isNonEmptyString(it.date) ? it.date.trim().slice(0, 32) : undefined,
            tag: isNonEmptyString(it.tag) ? it.tag.trim().slice(0, 32) : undefined,
            title: isNonEmptyString(it.title) ? it.title.trim().slice(0, 160) : "",
            summary: isNonEmptyString(it.summary) ? it.summary.trim().slice(0, 320) : "",
            url: safeHttpUrl(it.url),
            imageUrl: safeHttpUrl(it.imageUrl),
          }))
          .filter((it) => it.title)
          .slice(0, 8);
        if (items.length === 0) return null;
        const sources = Array.isArray(parsed.sources)
          ? parsed.sources.filter(isNonEmptyString).map((s) => s.trim().slice(0, 48)).slice(0, 10)
          : Array.from(new Set(items.map((i) => i.source))).slice(0, 8);
        return {
          type: "news_digest",
          title: parsed.title.trim().slice(0, 120),
          subtitle: isNonEmptyString(parsed.subtitle) ? parsed.subtitle.trim().slice(0, 180) : undefined,
          sources,
          items,
        };
      }

      case "curated_cards": {
        if (!Array.isArray(parsed.items)) return null;
        const items = parsed.items
          .filter((it): it is Record<string, unknown> => Boolean(it && typeof it === "object"))
          .map((it) => ({
            title: isNonEmptyString(it.title) ? it.title.trim().slice(0, 110) : "",
            description: isNonEmptyString(it.description) ? it.description.trim().slice(0, 320) : "",
            category: isNonEmptyString(it.category) ? it.category.trim().slice(0, 32) : undefined,
            badge: isNonEmptyString(it.badge) ? it.badge.trim().slice(0, 32) : undefined,
            imageUrl: safeHttpUrl(it.imageUrl),
            url: safeHttpUrl(it.url),
            stats: Array.isArray(it.stats)
              ? it.stats
                  .filter((s): s is Record<string, unknown> => Boolean(s && typeof s === "object"))
                  .map((s) => ({
                    label: isNonEmptyString(s.label) ? s.label.trim().slice(0, 28) : "",
                    value: isNonEmptyString(s.value) ? s.value.trim().slice(0, 48) : "",
                  }))
                  .filter((s) => s.label && s.value)
                  .slice(0, 2)
              : undefined,
          }))
          .filter((it) => it.title && it.description)
          .slice(0, 9);
        if (items.length === 0) return null;
        return {
          type: "curated_cards",
          title: isNonEmptyString(parsed.title) ? parsed.title.trim().slice(0, 100) : undefined,
          items,
        };
      }

      case "code_diff": {
        if (!isNonEmptyString(parsed.filename) || typeof parsed.before !== "string" || typeof parsed.after !== "string") {
          return null;
        }
        const factors = Array.isArray(parsed.factors)
          ? parsed.factors
              .filter((f): f is Record<string, unknown> => Boolean(f && typeof f === "object"))
              .map((f) => ({
                title: isNonEmptyString(f.title) ? f.title.trim().slice(0, 80) : "",
                tag: isNonEmptyString(f.tag) ? f.tag.trim().slice(0, 24) : undefined,
                detail: isNonEmptyString(f.detail) ? f.detail.trim().slice(0, 180) : undefined,
              }))
              .filter((f) => f.title)
              .slice(0, 6)
          : undefined;
        return {
          type: "code_diff",
          filename: parsed.filename.trim().slice(0, 100),
          before: parsed.before.slice(0, 6000),
          after: parsed.after.slice(0, 6000),
          summaryTitle: isNonEmptyString(parsed.summaryTitle) ? parsed.summaryTitle.trim().slice(0, 120) : undefined,
          rootCause: isNonEmptyString(parsed.rootCause) ? parsed.rootCause.trim().slice(0, 200) : undefined,
          factors,
        };
      }

      case "key_takeaways": {
        if (!isNonEmptyString(parsed.title) || !Array.isArray(parsed.points)) return null;
        const points = parsed.points.filter(isNonEmptyString).slice(0, 8);
        if (points.length === 0) return null;
        const metrics = Array.isArray(parsed.metrics)
          ? parsed.metrics
              .filter((m): m is Record<string, unknown> => Boolean(m && typeof m === "object"))
              .map((m) => ({
                value: isNonEmptyString(m.value) ? m.value.trim().slice(0, 48) : "",
                label: isNonEmptyString(m.label) ? m.label.trim().slice(0, 48) : "",
              }))
              .filter((m) => m.value && m.label)
              .slice(0, 4)
          : undefined;
        const sentiment =
          parsed.sentiment === "positive" || parsed.sentiment === "warning" || parsed.sentiment === "neutral"
            ? parsed.sentiment
            : undefined;
        return {
          type: "key_takeaways",
          eyebrow: isNonEmptyString(parsed.eyebrow) ? parsed.eyebrow.trim().slice(0, 48) : "key takeaways",
          title: parsed.title.trim().slice(0, 160),
          sentiment,
          points,
          metrics,
        };
      }

      case "editorial_summary": {
        if (!isNonEmptyString(parsed.headline) || !Array.isArray(parsed.points)) return null;
        const points = parsed.points.filter(isNonEmptyString).slice(0, 8);
        if (points.length === 0) return null;
        const sources = Array.isArray(parsed.sources)
          ? parsed.sources.filter(isNonEmptyString).slice(0, 6)
          : undefined;
        return {
          type: "editorial_summary",
          eyebrow: isNonEmptyString(parsed.eyebrow) ? parsed.eyebrow.trim().slice(0, 48) : undefined,
          headline: parsed.headline.trim().slice(0, 180),
          dek: isNonEmptyString(parsed.dek) ? parsed.dek.trim().slice(0, 320) : undefined,
          points,
          sources,
        };
      }

      case "key_findings": {
        if (!Array.isArray(parsed.items)) return null;
        const items = parsed.items
          .filter((item): item is Record<string, unknown> => Boolean(item && typeof item === "object"))
          .map((item) => ({
            label: isNonEmptyString(item.label) ? item.label.trim().slice(0, 100) : "",
            detail: isNonEmptyString(item.detail) ? item.detail.trim().slice(0, 360) : "",
            tag: isNonEmptyString(item.tag) ? item.tag.trim().slice(0, 32) : undefined,
          }))
          .filter((item) => item.label && item.detail)
          .slice(0, 8);
        if (items.length === 0) return null;
        return {
          type: "key_findings",
          title: isNonEmptyString(parsed.title) ? parsed.title.trim().slice(0, 100) : undefined,
          items,
        };
      }

      case "timeline": {
        if (!Array.isArray(parsed.steps)) return null;
        const steps = parsed.steps
          .filter((step): step is Record<string, unknown> => Boolean(step && typeof step === "object"))
          .map((step) => ({
            when: isNonEmptyString(step.when) ? step.when.trim().slice(0, 48) : "",
            title: isNonEmptyString(step.title) ? step.title.trim().slice(0, 120) : "",
            detail: isNonEmptyString(step.detail) ? step.detail.trim().slice(0, 320) : undefined,
          }))
          .filter((step) => step.when && step.title)
          .slice(0, 12);
        if (steps.length === 0) return null;
        return {
          type: "timeline",
          title: isNonEmptyString(parsed.title) ? parsed.title.trim().slice(0, 100) : undefined,
          steps,
        };
      }

      case "comparison": {
        if (!Array.isArray(parsed.columns) || !Array.isArray(parsed.rows)) return null;
        const columns = parsed.columns.filter(isNonEmptyString).slice(0, 6);
        if (columns.length < 2) return null;
        const rows = parsed.rows
          .filter((r): r is unknown[] => Array.isArray(r))
          .map((r) => columns.map((_, idx) => (r[idx] != null ? String(r[idx]).trim().slice(0, 160) : "—")))
          .slice(0, 16);
        if (rows.length === 0) return null;
        const highlightColumn =
          typeof parsed.highlightColumn === "number" &&
          parsed.highlightColumn >= 0 &&
          parsed.highlightColumn < columns.length
            ? parsed.highlightColumn
            : undefined;
        return {
          type: "comparison",
          title: isNonEmptyString(parsed.title) ? parsed.title.trim().slice(0, 100) : undefined,
          columns,
          rows,
          highlightColumn,
        };
      }

      case "checklist": {
        if (!Array.isArray(parsed.items)) return null;
        const items = parsed.items
          .filter((item): item is Record<string, unknown> => Boolean(item && typeof item === "object"))
          .map((item) => ({
            label: isNonEmptyString(item.label) ? item.label.trim().slice(0, 180) : "",
            done: Boolean(item.done),
            note: isNonEmptyString(item.note) ? item.note.trim().slice(0, 180) : undefined,
          }))
          .filter((item) => item.label)
          .slice(0, 12);
        if (items.length === 0) return null;
        return {
          type: "checklist",
          title: isNonEmptyString(parsed.title) ? parsed.title.trim().slice(0, 100) : undefined,
          items,
        };
      }

      case "scenario_calculator": {
        if (!isNonEmptyString(parsed.title) || !Array.isArray(parsed.parameters)) return null;
        const parameters = parsed.parameters
          .filter((p): p is Record<string, unknown> => Boolean(p && typeof p === "object"))
          .map((p, idx) => {
            const val = Number(p.value);
            const min = Number(p.min ?? 0);
            const max = Number(p.max ?? Math.max(val * 2, 100));
            const step = Number(p.step ?? 1);
            const multiplier = p.multiplier != null ? Number(p.multiplier) : 1;
            return {
              key: isNonEmptyString(p.key) ? p.key.trim().slice(0, 40) : `p${idx}`,
              label: isNonEmptyString(p.label) ? p.label.trim().slice(0, 80) : "",
              value: Number.isFinite(val) ? val : 0,
              min: Number.isFinite(min) ? min : 0,
              max: Number.isFinite(max) && max > min ? max : min + 100,
              step: Number.isFinite(step) && step > 0 ? step : 1,
              multiplier: Number.isFinite(multiplier) ? multiplier : 1,
            };
          })
          .filter((p) => p.label)
          .slice(0, 8);
        if (parameters.length === 0) return null;
        const budgetLimit =
          typeof parsed.budgetLimit === "number" && Number.isFinite(parsed.budgetLimit)
            ? parsed.budgetLimit
            : undefined;
        const assumptions = Array.isArray(parsed.assumptions)
          ? parsed.assumptions.filter(isNonEmptyString).map((a) => a.trim().slice(0, 160)).slice(0, 5)
          : undefined;
        return {
          type: "scenario_calculator",
          title: parsed.title.trim().slice(0, 110),
          subtitle: isNonEmptyString(parsed.subtitle) ? parsed.subtitle.trim().slice(0, 200) : undefined,
          unit: isNonEmptyString(parsed.unit) ? parsed.unit.trim().slice(0, 16) : "",
          budgetLimit,
          assumptions,
          parameters,
        };
      }

      default:
        return null;
    }
  } catch {
    return null;
  }
}

export function AdaptiveBlockView({
  block,
  onPinCard,
  onSendPrompt,
}: {
  block: AdaptiveBlock;
  onPinCard?: (card: PinnableCardPayload) => void;
  onSendPrompt?: (prompt: string) => void;
}) {
  const [checkedMap, setCheckedMap] = React.useState<Record<number, boolean>>(() => {
    if (block.type !== "checklist") return {};
    return Object.fromEntries(block.items.map((item, idx) => [idx, Boolean(item.done)]));
  });
  const [activeCategory, setActiveCategory] = React.useState<string>("All");
  const [cardsLayout, setCardsLayout] = React.useState<"grid" | "list">("grid");
  const [diffMode, setDiffMode] = React.useState<"both" | "before" | "after">("both");
  const [diffCopied, setDiffCopied] = React.useState(false);

  React.useEffect(() => {
    const category =
      block.type === "news_editorial"
        ? "news"
        : block.type === "editorial_weather"
          ? "weather"
          : block.type;
    fridayCharacterController.dispatchEvent({
      type: "editorial.rendered",
      category,
    });
  }, [block.type]);

  if (block.type === "editorial_weather") {
    return <EditorialWeatherCard block={block} onSendPrompt={onSendPrompt} />;
  }

  if (
    block.type === "news_editorial" ||
    block.type === "tech_comparison" ||
    block.type === "system_health_brief" ||
    block.type === "project_brief" ||
    block.type === "academic_lesson" ||
    block.type === "finance_brief" ||
    block.type === "travel_itinerary" ||
    block.type === "diagnostic_report" ||
    block.type === "daily_briefing"
  ) {
    return (
      <EditorialBlockRegistry
        block={block}
        onPinCard={onPinCard}
        onSendPrompt={onSendPrompt}
      />
    );
  }

  if (block.type === "editorial_spread") {
    return (
      <section
        aria-label={block.headline}
        className="my-4 overflow-hidden rounded-2xl border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] shadow-[4px_4px_0_var(--memphis-shadow)]"
      >
        {(block.status || block.eyebrow) && (
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[var(--surface-2)]/65 px-4 py-2 font-mono text-[10.5px]">
            <div className="flex items-center gap-2">
              {block.status && (
                <span className="inline-flex items-center gap-1.5 uppercase tracking-wider text-[var(--editorial-warm)]">
                  <span className="size-1.5 rounded-full bg-[var(--editorial-warm)]" />
                  {block.status}
                </span>
              )}
              {block.eyebrow && <span className="text-[var(--text-secondary)]">{block.eyebrow}</span>}
            </div>
            {onPinCard && (
              <button
                type="button"
                onClick={() =>
                  onPinCard({
                    title: block.headline,
                    subtitle: block.body.slice(0, 180),
                    tag: block.status || "Editorial",
                    imageUrl: block.imageUrl,
                  })
                }
                aria-label={`Pin ${block.headline} to Pinboard`}
                className="inline-flex items-center gap-1 rounded border border-[var(--border-subtle)] px-2 py-0.5 text-[10px] text-[var(--text-secondary)] hover:border-white/25 hover:text-[var(--text-primary)]"
              >
                <Pin className="size-2.5" />
                <span>Pin</span>
              </button>
            )}
          </div>
        )}

        {block.meta && block.meta.length > 0 && (
          <div
            className="grid divide-y divide-[var(--border-subtle)] border-b border-[var(--border-subtle)] sm:divide-x sm:divide-y-0"
            style={{ gridTemplateColumns: `repeat(${Math.min(block.meta.length, 3)}, minmax(0, 1fr))` }}
          >
            {block.meta.map((m, idx) => (
              <div key={idx} className="px-4 py-2.5">
                <div className="font-mono text-[9.5px] uppercase tracking-[0.12em] text-[var(--text-muted)]">
                  {m.label}
                </div>
                <div className="mt-0.5 text-[12.5px] font-medium text-[var(--text-primary)]">
                  {m.value}
                </div>
              </div>
            ))}
          </div>
        )}

        <div className={cn("grid gap-5 p-5", block.imageUrl ? "md:grid-cols-12 md:items-center" : "")}>
          <div className={block.imageUrl ? "md:col-span-7" : ""}>
            <h3 className="font-editorial text-[28px] leading-[1.12] text-[var(--text-primary)] sm:text-[34px]">
              {block.headline}
            </h3>
            <p className="mt-3 text-[13.5px] leading-[1.7] text-[var(--text-secondary)]">
              {block.body}
            </p>
          </div>
          {block.imageUrl && (
            <figure className="md:col-span-5">
              <img
                src={block.imageUrl}
                alt={block.imageCaption || block.headline}
                loading="lazy"
                className="aspect-[16/10] w-full rounded-xl border border-[var(--border-subtle)] object-cover"
              />
              {block.imageCaption && (
                <figcaption className="mt-1.5 font-mono text-[10.5px] text-[var(--text-muted)]">
                  {block.imageCaption}
                </figcaption>
              )}
            </figure>
          )}
        </div>

        {block.highlights && block.highlights.length > 0 && (
          <div className="grid grid-cols-1 divide-y divide-[var(--border-subtle)] border-t border-[var(--border-subtle)] sm:grid-cols-2 sm:divide-x sm:divide-y-0">
            {block.highlights.map((hl, idx) => (
              <div key={idx} className="flex items-start gap-2.5 px-4 py-3 text-xs">
                <Sparkles className="mt-0.5 size-3.5 shrink-0 text-[var(--editorial-warm)]" strokeWidth={1.5} />
                <div>
                  <div className="font-medium text-[var(--text-primary)]">{hl.label}</div>
                  {hl.detail && <div className="mt-0.5 text-[var(--text-muted)]">{hl.detail}</div>}
                </div>
              </div>
            ))}
          </div>
        )}
      </section>
    );
  }

  if (block.type === "news_digest") {
    return (
      <section
        aria-label={block.title}
        className="my-4 grid grid-cols-1 gap-4 rounded-2xl border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-inset)] p-4 shadow-[4px_4px_0_var(--memphis-shadow)] sm:p-5 lg:grid-cols-12"
      >
        <div className="space-y-3 lg:col-span-4">
          <div className="flex items-center gap-2">
            <Newspaper className="size-4 text-[var(--editorial-warm)]" strokeWidth={1.5} />
            <span className="font-mono text-[10px] uppercase tracking-[0.14em] text-[var(--text-muted)]">
              Briefing · {block.items.length} stories
            </span>
          </div>
          <h3 className="font-editorial text-[26px] leading-[1.12] text-[var(--text-primary)]">
            {block.title}
          </h3>
          {block.subtitle && (
            <p className="text-xs leading-relaxed text-[var(--text-secondary)]">{block.subtitle}</p>
          )}
          {block.sources && block.sources.length > 0 && (
            <div className="pt-1">
              <div className="mb-1.5 font-mono text-[10px] uppercase tracking-wider text-[var(--text-muted)]">
                Sources ({block.sources.length})
              </div>
              <div className="flex flex-wrap gap-1.5">
                {block.sources.map((src, idx) => (
                  <span
                    key={idx}
                    className="rounded-md border border-[var(--border-subtle)] bg-[var(--surface-2)]/60 px-2 py-0.5 font-mono text-[10.5px] text-[var(--text-secondary)]"
                  >
                    {src}
                  </span>
                ))}
              </div>
            </div>
          )}
        </div>

        <div className="divide-y divide-[var(--border-subtle)] rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] lg:col-span-8">
          {block.items.map((item, idx) => {
            const articleId = `news:${block.title}:${idx}:${item.url || item.title}`;
            return (
            <article
              key={idx}
              onMouseEnter={(e) => {
                const r = e.currentTarget.getBoundingClientRect();
                fridayCharacterController.dispatchEvent({
                  type: "article.hover_enter",
                  article: {
                    id: articleId,
                    title: item.title,
                    summary: item.summary || block.subtitle || "",
                    source: item.source,
                    url: item.url,
                    rect: {
                      left: r.left,
                      top: r.top,
                      right: r.right,
                      bottom: r.bottom,
                      width: r.width,
                      height: r.height,
                    },
                  },
                });
              }}
              onMouseLeave={() => {
                fridayCharacterController.dispatchEvent({
                  type: "article.hover_leave",
                  articleId,
                });
              }}
              className="flex items-start justify-between gap-3 p-3.5 transition-colors hover:bg-[var(--surface-2)]/60"
            >
              <div className="min-w-0 flex-1 space-y-1">
                <div className="flex flex-wrap items-center gap-1.5 font-mono text-[10.5px] text-[var(--text-muted)]">
                  <span className="font-medium text-[var(--text-secondary)]">{item.source}</span>
                  {item.date && <span>· {item.date}</span>}
                  {item.tag && (
                    <span className="rounded bg-[var(--surface-2)] px-1.5 py-0.5 text-[10px] text-[var(--editorial-warm)]">
                      {item.tag}
                    </span>
                  )}
                </div>
                <div className="flex items-center gap-1.5">
                  {item.url ? (
                    <a
                      href={item.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="text-[13.5px] font-semibold leading-snug text-[var(--text-primary)] hover:text-[var(--accent-soft)]"
                    >
                      {item.title}
                    </a>
                  ) : (
                    <h4 className="text-[13.5px] font-semibold leading-snug text-[var(--text-primary)]">
                      {item.title}
                    </h4>
                  )}
                  {item.url && <ExternalLink className="size-3 shrink-0 text-[var(--text-muted)]" />}
                </div>
                {item.summary && (
                  <p className="text-xs leading-relaxed text-[var(--text-secondary)]">{item.summary}</p>
                )}
              </div>
              <div className="flex shrink-0 flex-col items-end gap-2">
                {item.imageUrl && (
                  <img
                    src={item.imageUrl}
                    alt={item.title}
                    loading="lazy"
                    className="h-14 w-20 rounded-lg border border-[var(--border-subtle)] object-cover"
                  />
                )}
                {onPinCard && (
                  <button
                    type="button"
                    onClick={() =>
                      onPinCard({
                        title: item.title,
                        subtitle: item.summary,
                        tag: item.tag || item.source,
                        imageUrl: item.imageUrl,
                        sourceUrl: item.url,
                      })
                    }
                    aria-label={`Pin ${item.title}`}
                    className="rounded border border-[var(--border-default)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-muted)] hover:border-[var(--memphis-ink-border)] hover:text-[var(--text-primary)]"
                  >
                    Pin
                  </button>
                )}
              </div>
            </article>
            );
          })}
        </div>
      </section>
    );
  }

  if (block.type === "curated_cards") {
    const categories = Array.from(
      new Set(block.items.map((i) => i.category).filter((c): c is string => Boolean(c))),
    );
    const filtered =
      activeCategory === "All"
        ? block.items
        : block.items.filter((item) => item.category === activeCategory);

    return (
      <section aria-label={block.title || "Curated cards"} className="my-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            {block.title && (
              <h3 className="font-editorial text-[24px] leading-tight text-[var(--text-primary)]">
                {block.title}
              </h3>
            )}
            {categories.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5">
                {["All", ...categories].map((cat) => (
                  <button
                    key={cat}
                    type="button"
                    onClick={() => setActiveCategory(cat)}
                    aria-pressed={activeCategory === cat}
                    className={cn(
                      "rounded-full border px-2.5 py-0.5 text-[11px] transition-colors",
                      activeCategory === cat
                        ? "border-[var(--editorial-warm)]/60 bg-[var(--editorial-warm-soft)] text-[var(--editorial-warm)]"
                        : "border-[var(--border-default)] bg-[var(--surface-1)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                    )}
                  >
                    {cat === "All" ? `All (${block.items.length})` : cat}
                  </button>
                ))}
              </div>
            )}
          </div>
          <div className="inline-flex items-center rounded-md border border-[var(--border-default)] bg-[var(--surface-2)] p-0.5">
            <button
              type="button"
              onClick={() => setCardsLayout("grid")}
              aria-label="Grid layout"
              className={cn(
                "inline-flex size-6 items-center justify-center rounded",
                cardsLayout === "grid" ? "bg-[var(--surface-1)] text-[var(--text-primary)]" : "text-[var(--text-muted)]",
              )}
            >
              <LayoutGrid className="size-3.5" />
            </button>
            <button
              type="button"
              onClick={() => setCardsLayout("list")}
              aria-label="List layout"
              className={cn(
                "inline-flex size-6 items-center justify-center rounded",
                cardsLayout === "list" ? "bg-[var(--surface-1)] text-[var(--text-primary)]" : "text-[var(--text-muted)]",
              )}
            >
              <List className="size-3.5" />
            </button>
          </div>
        </div>

        <div
          className={cn(
            "grid gap-3",
            cardsLayout === "grid" ? "grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4" : "grid-cols-1",
          )}
        >
          {filtered.map((item, idx) => (
            <article
              key={idx}
              className="group flex flex-col justify-between overflow-hidden rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] transition-all hover:border-[var(--memphis-ink-border)] hover:shadow-[3px_3px_0_var(--memphis-shadow)]"
            >
              <div>
                {item.imageUrl && (
                  <div className="relative aspect-[16/10] w-full overflow-hidden bg-[var(--bg-base)]">
                    <img
                      src={item.imageUrl}
                      alt={item.title}
                      loading="lazy"
                      className="h-full w-full object-cover transition-transform duration-300 group-hover:scale-[1.03]"
                    />
                    {item.badge && (
                      <span className="absolute left-2.5 top-2.5 rounded-md bg-[var(--overlay-backdrop)] px-2 py-0.5 font-mono text-[10px] uppercase tracking-wider text-[var(--editorial-warm)] backdrop-blur-sm">
                        {item.badge}
                      </span>
                    )}
                  </div>
                )}
                <div className="p-3.5">
                  {!item.imageUrl && item.badge && (
                    <span className="mb-1.5 inline-block rounded bg-[var(--editorial-warm-soft)] px-2 py-0.5 font-mono text-[10px] uppercase tracking-wider text-[var(--editorial-warm)]">
                      {item.badge}
                    </span>
                  )}
                  {item.stats && item.stats.length > 0 && (
                    <div className="mb-2.5 grid grid-cols-2 gap-2 border-b border-[var(--border-subtle)] pb-2">
                      {item.stats.map((st, sIdx) => (
                        <div key={sIdx}>
                          <div className="font-mono text-[9px] uppercase tracking-wider text-[var(--text-muted)]">
                            {st.label}
                          </div>
                          <div className="truncate text-[11.5px] font-medium text-[var(--accent-soft)]">
                            {st.value}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                  <h4 className="text-[14px] font-semibold text-[var(--text-primary)]">{item.title}</h4>
                  <p className="mt-1 text-xs leading-relaxed text-[var(--text-secondary)]">
                    {item.description}
                  </p>
                </div>
              </div>
              {(onPinCard || item.url) && (
                <div className="flex items-center justify-between border-t border-[var(--border-subtle)] px-3.5 py-2 text-[11px]">
                  {item.url ? (
                    <a
                      href={item.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1 text-[var(--accent-soft)] hover:text-[var(--text-primary)]"
                    >
                      <span>Open</span>
                      <ExternalLink className="size-3" />
                    </a>
                  ) : (
                    <span className="font-mono text-[10px] text-[var(--text-muted)]">
                      {item.category || "Curated"}
                    </span>
                  )}
                  {onPinCard && (
                    <button
                      type="button"
                      onClick={() =>
                        onPinCard({
                          title: item.title,
                          subtitle: item.description,
                          tag: item.badge || item.category || "Card",
                          imageUrl: item.imageUrl,
                          sourceUrl: item.url,
                        })
                      }
                      aria-label={`Pin ${item.title}`}
                      className="inline-flex items-center gap-1 rounded border border-[var(--border-subtle)] px-2 py-0.5 text-[10.5px] text-[var(--text-secondary)] hover:border-white/25 hover:text-[var(--text-primary)]"
                    >
                      <Pin className="size-2.5" />
                      <span>Pin</span>
                    </button>
                  )}
                </div>
              )}
            </article>
          ))}
        </div>
      </section>
    );
  }

  if (block.type === "code_diff") {
    const beforeLines = block.before.split("\n");
    const afterLines = block.after.split("\n");

    const handleCopyAfter = async () => {
      try {
        await navigator.clipboard.writeText(block.after);
        setDiffCopied(true);
        window.setTimeout(() => setDiffCopied(false), 1600);
      } catch {
        // ignore
      }
    };

    return (
      <section aria-label={`Code diff ${block.filename}`} className="my-4 space-y-3">
        <div className="overflow-hidden rounded-xl border-2 border-[var(--memphis-ink-border)] bg-[var(--code-bg)] shadow-[3px_3px_0_var(--memphis-shadow)]">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-default)] bg-[var(--surface-2)] px-3.5 py-2">
            <div className="flex items-center gap-2 font-mono text-xs">
              <GitCompare className="size-3.5 text-[var(--text-secondary)]" />
              <span className="font-medium text-[var(--text-primary)]">{block.filename}</span>
              <span className="rounded bg-[var(--status-danger-bg)] px-1.5 py-0.5 text-[10.5px] font-semibold text-[var(--status-danger-text)]">
                -{beforeLines.length}
              </span>
              <span className="rounded bg-[var(--status-success-bg)] px-1.5 py-0.5 text-[10.5px] font-semibold text-[var(--status-success-text)]">
                +{afterLines.length}
              </span>
            </div>
            <div className="flex items-center gap-1.5">
              <div className="inline-flex rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] p-0.5 text-[11px]">
                {(["both", "before", "after"] as const).map((mode) => (
                  <button
                    key={mode}
                    type="button"
                    onClick={() => setDiffMode(mode)}
                    aria-pressed={diffMode === mode}
                    className={cn(
                      "rounded px-2 py-0.5 capitalize transition-colors",
                      diffMode === mode
                        ? "bg-[var(--memphis-mustard)] font-semibold text-[#171717]"
                        : "text-[var(--text-muted)] hover:text-[var(--text-primary)]",
                    )}
                  >
                    {mode}
                  </button>
                ))}
              </div>
              <button
                type="button"
                onClick={() => void handleCopyAfter()}
                aria-label="Copy updated code"
                className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] px-2 text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              >
                {diffCopied ? <Check className="size-3 text-[var(--status-success)]" /> : <Copy className="size-3" />}
                <span>{diffCopied ? "Copied" : "Copy"}</span>
              </button>
            </div>
          </div>

          <div className="max-h-[420px] overflow-auto font-mono text-[12px] leading-6">
            {(diffMode === "both" || diffMode === "before") &&
              beforeLines.map((line, i) => (
                <div key={`b-${i}`} className="flex bg-[var(--status-danger-bg)] px-3 text-[var(--status-danger-text)]">
                  <span className="w-6 shrink-0 select-none opacity-80">-</span>
                  <span className="w-7 shrink-0 select-none pr-2 text-right opacity-55">{i + 1}</span>
                  <span className="whitespace-pre">{line}</span>
                </div>
              ))}
            {(diffMode === "both" || diffMode === "after") &&
              afterLines.map((line, i) => (
                <div key={`a-${i}`} className="flex bg-[var(--status-success-bg)] px-3 text-[var(--status-success-text)]">
                  <span className="w-6 shrink-0 select-none opacity-80">+</span>
                  <span className="w-7 shrink-0 select-none pr-2 text-right opacity-55">{i + 1}</span>
                  <span className="whitespace-pre">{line}</span>
                </div>
              ))}
          </div>
        </div>

        {(block.rootCause || (block.factors && block.factors.length > 0)) && (
          <div className="grid grid-cols-1 gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-inset)] p-4 md:grid-cols-12">
            {block.summaryTitle && (
              <div className="md:col-span-4">
                <h4 className="font-editorial text-[22px] leading-tight text-[var(--text-primary)]">
                  {block.summaryTitle}
                </h4>
              </div>
            )}
            <div className={cn("space-y-2.5", block.summaryTitle ? "md:col-span-8" : "md:col-span-12")}>
              {block.rootCause && (
                <div className="rounded-lg border-l-2 border-[var(--editorial-warm)] bg-[var(--surface-2)]/55 px-3 py-2">
                  <div className="font-mono text-[9.5px] uppercase tracking-wider text-[var(--text-muted)]">
                    Root Cause
                  </div>
                  <div className="mt-0.5 text-[13px] font-medium text-[var(--text-primary)]">
                    {block.rootCause}
                  </div>
                </div>
              )}
              {block.factors && block.factors.length > 0 && (
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                  {block.factors.map((f, idx) => (
                    <div key={idx} className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] px-3 py-2">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-medium text-[var(--text-primary)]">
                          {idx + 1}. {f.title}
                        </span>
                        {f.tag && (
                          <span className="rounded bg-[var(--surface-2)] px-1.5 py-0.5 font-mono text-[9.5px] text-[var(--text-secondary)]">
                            {f.tag}
                          </span>
                        )}
                      </div>
                      {f.detail && (
                        <p className="mt-1 text-[11.5px] text-[var(--text-muted)]">{f.detail}</p>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        )}
      </section>
    );
  }

  if (block.type === "key_takeaways") {
    return (
      <section aria-label={block.title} className="my-4 space-y-3 border-b border-[var(--border-subtle)] pb-4">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <span className="font-hand text-[20px] leading-none text-[var(--editorial-warm)]">
              {block.eyebrow || "key takeaways"}
            </span>
            <h3 className="mt-1 font-editorial text-[26px] leading-[1.14] text-[var(--text-primary)] sm:text-[30px]">
              {block.title}
            </h3>
          </div>
          {block.sentiment && (
            <span
              className={cn(
                "rounded-full border px-2.5 py-0.5 font-mono text-[10px] uppercase tracking-wider",
                block.sentiment === "positive"
                  ? "border-[var(--editorial-warm)]/40 bg-[var(--editorial-warm-soft)] text-[var(--editorial-warm)]"
                  : block.sentiment === "warning"
                    ? "border-amber-400/40 bg-amber-500/10 text-amber-300"
                    : "border-white/15 bg-white/5 text-[var(--text-secondary)]",
              )}
            >
              {block.sentiment}
            </span>
          )}
        </div>

        <ul className="space-y-1.5 text-[13.5px] leading-relaxed text-[var(--text-secondary)]">
          {block.points.map((pt, idx) => (
            <li key={idx} className="flex items-start gap-2">
              <span className="mt-2 size-1 shrink-0 rounded-full bg-[var(--editorial-warm)]" />
              <span>{pt}</span>
            </li>
          ))}
        </ul>

        {block.metrics && block.metrics.length > 0 && (
          <div className="flex flex-wrap items-baseline gap-x-7 gap-y-2 pt-2">
            {block.metrics.map((m, idx) => (
              <div key={idx}>
                <div className="text-lg font-semibold tracking-tight text-[var(--text-primary)]">
                  {m.value}
                </div>
                <div className="font-mono text-[9.5px] uppercase tracking-wider text-[var(--text-muted)]">
                  {m.label}
                </div>
              </div>
            ))}
          </div>
        )}
      </section>
    );
  }

  if (block.type === "editorial_summary") {
    return (
      <section
        aria-label={block.headline}
        className="my-3.5 overflow-hidden rounded-xl border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-inset)] p-4 sm:p-5 shadow-[3px_3px_0_var(--memphis-shadow)]"
      >
        <div className="flex items-center justify-between gap-2">
          {block.eyebrow ? (
            <div className="mb-1.5 flex items-center gap-1.5 font-hand text-[19px] leading-none text-[var(--editorial-warm)]">
              <Compass className="size-3.5" strokeWidth={1.5} />
              <span>{block.eyebrow}</span>
            </div>
          ) : (
            <span />
          )}
          {onPinCard && (
            <button
              type="button"
              onClick={() =>
                onPinCard({
                  title: block.headline,
                  subtitle: block.dek || block.points[0],
                  tag: block.eyebrow || "Summary",
                })
              }
              className="inline-flex items-center gap-1 rounded border border-[var(--border-subtle)] px-2 py-0.5 font-mono text-[10px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
            >
              <Pin className="size-2.5" />
              <span>Pin</span>
            </button>
          )}
        </div>
        <h3 className="font-editorial text-[24px] leading-[1.15] text-[var(--text-primary)] sm:text-[28px]">
          {block.headline}
        </h3>
        {block.dek && (
          <p className="mt-2 text-[13.5px] leading-relaxed text-[var(--text-secondary)]">
            {block.dek}
          </p>
        )}
        <div className="editorial-rule my-3.5" />
        <ul className="space-y-2">
          {block.points.map((point, idx) => (
            <li key={idx} className="flex items-start gap-2.5 text-[13.5px] leading-relaxed text-[var(--text-primary)]">
              <span className="mt-1 font-mono text-[11px] text-[var(--editorial-warm)]">
                {String(idx + 1).padStart(2, "0")}
              </span>
              <span>{point}</span>
            </li>
          ))}
        </ul>
        {block.sources && block.sources.length > 0 && (
          <div className="mt-3.5 flex flex-wrap items-center gap-1.5 border-t border-[var(--border-subtle)] pt-3">
            <span className="font-mono text-[10px] uppercase tracking-wider text-[var(--text-muted)]">
              Sources
            </span>
            {block.sources.map((src, i) => (
              <span
                key={i}
                className="rounded border border-[var(--border-subtle)] bg-[var(--surface-2)]/60 px-2 py-0.5 font-mono text-[10.5px] text-[var(--text-secondary)]"
              >
                {src}
              </span>
            ))}
          </div>
        )}
      </section>
    );
  }

  if (block.type === "key_findings") {
    return (
      <section
        aria-label={block.title || "Key findings"}
        className="my-3.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-inset)] p-4"
      >
        <div className="mb-3 flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 font-mono text-[11px] uppercase tracking-[0.12em] text-[var(--text-secondary)]">
            <CheckCircle2 className="size-3.5 text-[var(--editorial-warm)]" strokeWidth={1.5} />
            <span>{block.title || "Key Findings"}</span>
          </div>
          <span className="font-mono text-[10.5px] text-[var(--text-muted)]">
            {block.items.length} notes
          </span>
        </div>
        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 xl:grid-cols-3">
          {block.items.map((item, idx) => (
            <div
              key={idx}
              className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)]/90 p-3"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-[12.5px] font-semibold text-[var(--text-primary)]">
                  {item.label}
                </span>
                {item.tag && (
                  <span className="rounded bg-[var(--editorial-warm-soft)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--editorial-warm)]">
                    {item.tag}
                  </span>
                )}
              </div>
              <p className="mt-1 text-[12.5px] leading-relaxed text-[var(--text-secondary)]">
                {item.detail}
              </p>
            </div>
          ))}
        </div>
      </section>
    );
  }

  if (block.type === "timeline") {
    return (
      <section
        aria-label={block.title || "Timeline"}
        className="my-3.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-inset)] p-4"
      >
        <div className="mb-3 flex items-center gap-1.5 font-mono text-[11px] uppercase tracking-[0.12em] text-[var(--text-secondary)]">
          <Clock className="size-3.5 text-[var(--editorial-warm)]" strokeWidth={1.5} />
          <span>{block.title || "Timeline"}</span>
        </div>
        <ol className="relative space-y-3 border-l border-[var(--border-default)] pl-4">
          {block.steps.map((step, idx) => (
            <li key={idx} className="relative">
              <span
                aria-hidden="true"
                className="absolute -left-[21px] top-1.5 size-2 rounded-full border border-[var(--editorial-warm)] bg-[var(--bg-base)]"
              />
              <div className="flex flex-wrap items-baseline gap-x-2">
                <span className="font-mono text-[11px] text-[var(--editorial-warm)]">{step.when}</span>
                <span className="text-[13px] font-medium text-[var(--text-primary)]">
                  {step.title}
                </span>
              </div>
              {step.detail && (
                <p className="mt-0.5 text-[12.5px] leading-relaxed text-[var(--text-secondary)]">
                  {step.detail}
                </p>
              )}
            </li>
          ))}
        </ol>
      </section>
    );
  }

  if (block.type === "comparison") {
    return (
      <section
        aria-label={block.title || "Comparison"}
        className="my-3.5 overflow-hidden rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-inset)]"
      >
        {block.title && (
          <div className="flex items-center gap-1.5 border-b border-[var(--border-subtle)] bg-[var(--surface-2)]/60 px-3.5 py-2 font-mono text-[11px] uppercase tracking-[0.12em] text-[var(--text-secondary)]">
            <Table2 className="size-3.5 text-[var(--editorial-warm)]" strokeWidth={1.5} />
            <span>{block.title}</span>
          </div>
        )}
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-xs">
            <thead>
              <tr className="border-b border-[var(--border-subtle)] bg-[var(--surface-1)]">
                {block.columns.map((col, idx) => (
                  <th
                    key={idx}
                    className={cn(
                      "px-3.5 py-2.5 font-mono text-[11px] font-medium",
                      idx === block.highlightColumn
                        ? "bg-[var(--editorial-warm-soft)] text-[var(--editorial-warm)]"
                        : "text-[var(--text-secondary)]",
                    )}
                  >
                    {col}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-subtle)]">
              {block.rows.map((row, rIdx) => (
                <tr key={rIdx} className="hover:bg-[var(--surface-2)]/50">
                  {row.map((cell, cIdx) => (
                    <td
                      key={cIdx}
                      className={cn(
                        "px-3.5 py-2.5 text-[12.5px]",
                        cIdx === 0
                          ? "font-medium text-[var(--text-primary)]"
                          : cIdx === block.highlightColumn
                            ? "bg-[var(--editorial-warm-soft)]/30 text-[var(--text-primary)]"
                            : "text-[var(--text-secondary)]",
                      )}
                    >
                      {cell}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    );
  }

  if (block.type === "scenario_calculator") {
    return <ScenarioCalculatorBlock block={block} onPinCard={onPinCard} />;
  }

  // checklist
  return (
    <section
      aria-label={block.title || "Checklist"}
      className="my-3.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-inset)] p-4"
    >
      <div className="mb-2.5 flex items-center gap-1.5 font-mono text-[11px] uppercase tracking-[0.12em] text-[var(--text-secondary)]">
        <ListChecks className="size-3.5 text-[var(--editorial-warm)]" strokeWidth={1.5} />
        <span>{block.title || "Action Steps"}</span>
      </div>
      <ul className="space-y-1.5">
        {block.items.map((item, idx) => {
          const isDone = Boolean(checkedMap[idx]);
          return (
            <li key={idx}>
              <button
                type="button"
                onClick={() => setCheckedMap((prev) => ({ ...prev, [idx]: !prev[idx] }))}
                aria-pressed={isDone}
                className="flex w-full items-start gap-2.5 rounded-lg px-2 py-1.5 text-left transition-colors hover:bg-[var(--surface-2)]/60"
              >
                <span
                  aria-hidden="true"
                  className={cn(
                    "mt-0.5 inline-flex size-4 shrink-0 items-center justify-center rounded border",
                    isDone
                      ? "border-[var(--editorial-warm)] bg-[var(--editorial-warm)] text-black"
                      : "border-white/25 bg-transparent",
                  )}
                >
                  {isDone && <Check className="size-3" strokeWidth={2.5} />}
                </span>
                <span className="min-w-0">
                  <span
                    className={cn(
                      "block text-[13px]",
                      isDone ? "text-[var(--text-muted)] line-through" : "text-[var(--text-primary)]",
                    )}
                  >
                    {item.label}
                  </span>
                  {item.note && (
                    <span className="block text-[11.5px] text-[var(--text-muted)]">{item.note}</span>
                  )}
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function ScenarioCalculatorBlock({
  block,
  onPinCard,
}: {
  block: Extract<AdaptiveBlock, { type: "scenario_calculator" }>;
  onPinCard?: (card: PinnableCardPayload) => void;
}) {
  const [values, setValues] = React.useState<Record<string, number>>(() => {
    const initial: Record<string, number> = {};
    for (const p of block.parameters) initial[p.key] = p.value;
    return initial;
  });

  const total = block.parameters.reduce(
    (acc, p) => acc + (values[p.key] ?? p.value) * (p.multiplier ?? 1),
    0,
  );
  const remaining = block.budgetLimit != null ? block.budgetLimit - total : null;
  const unit = block.unit || "";
  const fmt = (n: number) =>
    `${unit}${n.toLocaleString(undefined, { maximumFractionDigits: 2 })}`;

  return (
    <section
      aria-label={block.title}
      className="my-4 rounded-2xl border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-4 shadow-[4px_4px_0_var(--memphis-shadow)] sm:p-5"
    >
      <div className="mb-3 flex flex-wrap items-start justify-between gap-2 border-b border-[var(--border-subtle)] pb-3">
        <div>
          <span className="font-mono text-[10px] uppercase tracking-[0.14em] text-[var(--accent-soft)]">
            Interactive Counterfactual · Local Math (0 Tokens)
          </span>
          <h3 className="font-editorial mt-0.5 text-[23px] leading-tight text-[var(--text-primary)]">
            {block.title}
          </h3>
          {block.subtitle && (
            <p className="mt-0.5 text-xs text-[var(--text-secondary)]">{block.subtitle}</p>
          )}
        </div>
        {onPinCard && (
          <button
            type="button"
            onClick={() =>
              onPinCard({
                title: block.title,
                subtitle: `Scenario total: ${fmt(total)}${remaining != null ? ` (remaining: ${fmt(remaining)})` : ""}`,
                tag: "SCENARIO",
                lane: "Rencana",
              })
            }
            className="inline-flex h-7 items-center gap-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2.5 text-[11px] text-[var(--text-secondary)] hover:border-[var(--accent-signal)]/50 hover:text-[var(--accent-soft)]"
          >
            <Pin className="size-3" />
            <span>Pin Scenario</span>
          </button>
        )}
      </div>

      <div className="space-y-3">
        {block.parameters.map((param) => {
          const val = values[param.key] ?? param.value;
          return (
            <label key={param.key} className="block space-y-1">
              <div className="flex items-center justify-between text-xs">
                <span className="text-[var(--text-secondary)]">{param.label}</span>
                <span className="font-mono-tabular font-medium text-[var(--text-primary)]">
                  {fmt(val)}
                </span>
              </div>
              <input
                type="range"
                min={param.min}
                max={param.max}
                step={param.step ?? 1}
                value={val}
                aria-label={param.label}
                onChange={(e) =>
                  setValues((prev) => ({ ...prev, [param.key]: Number(e.target.value) }))
                }
                className="h-1.5 w-full cursor-pointer accent-[#3b82f6]"
              />
            </label>
          );
        })}
      </div>

      <div className="mt-4 grid grid-cols-1 gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-base)]/80 p-3 sm:grid-cols-2">
        <div>
          <div className="font-mono text-[10px] uppercase tracking-wider text-[var(--text-muted)]">
            Calculated Total
          </div>
          <div className="font-mono-tabular mt-0.5 text-lg font-semibold text-[var(--text-primary)]">
            {fmt(total)}
          </div>
        </div>
        {remaining != null && (
          <div>
            <div className="font-mono text-[10px] uppercase tracking-wider text-[var(--text-muted)]">
              {remaining >= 0 ? "Remaining Within Limit" : "Over Limit By"}
            </div>
            <div
              className={cn(
                "font-mono-tabular mt-0.5 text-lg font-semibold",
                remaining >= 0 ? "text-[#86efac]" : "text-[#fca5a5]",
              )}
            >
              {fmt(Math.abs(remaining))}
            </div>
          </div>
        )}
      </div>

      {block.assumptions && block.assumptions.length > 0 && (
        <ul className="mt-3 space-y-0.5 border-t border-[var(--border-subtle)] pt-2.5 text-[11px] text-[var(--text-muted)]">
          {block.assumptions.map((a, idx) => (
            <li key={idx}>• {a}</li>
          ))}
        </ul>
      )}
    </section>
  );
}
