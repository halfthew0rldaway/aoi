import * as React from "react";
import { Check, CheckCircle2, Clock, Compass, ListChecks, Table2 } from "lucide-react";

import { cn } from "@/lib/utils";

/**
 * Strictly allowlisted, schema-validated adaptive response blocks.
 * Never executes arbitrary HTML, CSS, or JavaScript from model output.
 */
export type AdaptiveBlock =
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
    };

function isNonEmptyString(v: unknown): v is string {
  return typeof v === "string" && v.trim().length > 0;
}

export function parseValidatedAdaptiveBlock(rawJson: string): AdaptiveBlock | null {
  try {
    const parsed = JSON.parse(rawJson) as Record<string, unknown>;
    if (!parsed || typeof parsed !== "object") return null;

    switch (parsed.type) {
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

      default:
        return null;
    }
  } catch {
    return null;
  }
}

export function AdaptiveBlockView({ block }: { block: AdaptiveBlock }) {
  const [checkedMap, setCheckedMap] = React.useState<Record<number, boolean>>(() => {
    if (block.type !== "checklist") return {};
    return Object.fromEntries(block.items.map((item, idx) => [idx, Boolean(item.done)]));
  });

  if (block.type === "editorial_summary") {
    return (
      <section
        aria-label={block.headline}
        className="my-3.5 overflow-hidden rounded-xl border border-white/[0.11] bg-[#0c0c10] p-4 sm:p-5"
      >
        {block.eyebrow && (
          <div className="mb-1.5 flex items-center gap-1.5 font-mono text-[10.5px] uppercase tracking-[0.14em] text-[var(--accent-soft)]">
            <Compass className="size-3" strokeWidth={1.5} />
            <span>{block.eyebrow}</span>
          </div>
        )}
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
              <span className="mt-1 font-mono text-[11px] text-[var(--accent-soft)]">
                {String(idx + 1).padStart(2, "0")}
              </span>
              <span>{point}</span>
            </li>
          ))}
        </ul>
        {block.sources && block.sources.length > 0 && (
          <div className="mt-3.5 flex flex-wrap items-center gap-1.5 border-t border-white/[0.07] pt-3">
            <span className="font-mono text-[10px] uppercase tracking-wider text-[var(--text-muted)]">
              Sources
            </span>
            {block.sources.map((src, i) => (
              <span
                key={i}
                className="rounded border border-white/[0.08] bg-white/[0.03] px-2 py-0.5 font-mono text-[10.5px] text-[var(--text-secondary)]"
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
        className="my-3.5 rounded-xl border border-white/[0.1] bg-[#0c0c10] p-4"
      >
        <div className="mb-3 flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 font-mono text-[11px] uppercase tracking-[0.12em] text-[var(--text-secondary)]">
            <CheckCircle2 className="size-3.5 text-[var(--accent-soft)]" strokeWidth={1.5} />
            <span>{block.title || "Key Findings"}</span>
          </div>
          <span className="font-mono text-[10.5px] text-[var(--text-muted)]">
            {block.items.length} notes
          </span>
        </div>
        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
          {block.items.map((item, idx) => (
            <div
              key={idx}
              className="rounded-lg border border-white/[0.07] bg-[var(--surface-1)]/90 p-3"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-[12.5px] font-semibold text-[var(--text-primary)]">
                  {item.label}
                </span>
                {item.tag && (
                  <span className="rounded bg-[var(--accent-muted)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--accent-soft)]">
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
        className="my-3.5 rounded-xl border border-white/[0.1] bg-[#0c0c10] p-4"
      >
        <div className="mb-3 flex items-center gap-1.5 font-mono text-[11px] uppercase tracking-[0.12em] text-[var(--text-secondary)]">
          <Clock className="size-3.5 text-[var(--accent-soft)]" strokeWidth={1.5} />
          <span>{block.title || "Timeline"}</span>
        </div>
        <ol className="relative space-y-3 border-l border-white/[0.12] pl-4">
          {block.steps.map((step, idx) => (
            <li key={idx} className="relative">
              <span
                aria-hidden="true"
                className="absolute -left-[21px] top-1.5 size-2 rounded-full border border-[var(--accent-soft)] bg-[#09090b]"
              />
              <div className="flex flex-wrap items-baseline gap-x-2">
                <span className="font-mono text-[11px] text-[var(--accent-soft)]">{step.when}</span>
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
        className="my-3.5 overflow-hidden rounded-xl border border-white/[0.1] bg-[#0c0c10]"
      >
        {block.title && (
          <div className="flex items-center gap-1.5 border-b border-white/[0.08] bg-[var(--surface-2)]/60 px-3.5 py-2 font-mono text-[11px] uppercase tracking-[0.12em] text-[var(--text-secondary)]">
            <Table2 className="size-3.5 text-[var(--accent-soft)]" strokeWidth={1.5} />
            <span>{block.title}</span>
          </div>
        )}
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-xs">
            <thead>
              <tr className="border-b border-white/[0.08] bg-[var(--surface-1)]">
                {block.columns.map((col, idx) => (
                  <th
                    key={idx}
                    className={cn(
                      "px-3.5 py-2.5 font-mono text-[11px] font-medium",
                      idx === block.highlightColumn
                        ? "bg-[var(--accent-muted)]/60 text-[var(--accent-soft)]"
                        : "text-[var(--text-secondary)]",
                    )}
                  >
                    {col}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-white/[0.06]">
              {block.rows.map((row, rIdx) => (
                <tr key={rIdx} className="hover:bg-white/[0.02]">
                  {row.map((cell, cIdx) => (
                    <td
                      key={cIdx}
                      className={cn(
                        "px-3.5 py-2.5 text-[12.5px]",
                        cIdx === 0
                          ? "font-medium text-[var(--text-primary)]"
                          : cIdx === block.highlightColumn
                            ? "bg-[var(--accent-muted)]/20 text-[var(--text-primary)]"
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

  // checklist
  return (
    <section
      aria-label={block.title || "Checklist"}
      className="my-3.5 rounded-xl border border-white/[0.1] bg-[#0c0c10] p-4"
    >
      <div className="mb-2.5 flex items-center gap-1.5 font-mono text-[11px] uppercase tracking-[0.12em] text-[var(--text-secondary)]">
        <ListChecks className="size-3.5 text-[var(--accent-soft)]" strokeWidth={1.5} />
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
                className="flex w-full items-start gap-2.5 rounded-lg px-2 py-1.5 text-left transition-colors hover:bg-white/[0.03]"
              >
                <span
                  aria-hidden="true"
                  className={cn(
                    "mt-0.5 inline-flex size-4 shrink-0 items-center justify-center rounded border",
                    isDone
                      ? "border-[var(--accent-signal)] bg-[var(--accent-signal)] text-black"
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
