import * as React from "react";
import { motion, useReducedMotion } from "motion/react";
import { AlertTriangle, Award, Check, Cpu, Minus } from "lucide-react";

import {
  AnimatedBar,
  EditorialHero,
  FollowUpChips,
  MemphisSectionHeader,
  RichResponseShell,
  SourceAttributionBar,
  StatusBadge,
  TactileCard,
} from "@/components/chat/editorial/primitives";
import type { TechComparisonBlock } from "@/components/chat/editorial/types";
import { cn } from "@/lib/utils";

const BAR_COLORS = ["#315BEA", "#16A995", "#F04432", "#B59AE8"];

export function TechComparisonCard({
  block,
  onSendPrompt,
}: {
  block: TechComparisonBlock;
  onSendPrompt?: (prompt: string) => void;
}) {
  const reduced = useReducedMotion();
  const lang = block.language === "en" ? "en" : "id";
  const isSingleProduct = block.products.length === 1;
  const hasBenchmarks = Boolean(block.benchmarks && block.benchmarks.length > 0);
  const hasSpecs = !isSingleProduct && Boolean(block.specRows && block.specRows.length > 0);

  const tabs: Array<{ id: "overview" | "benchmarks" | "specs"; label: string }> = [
    { id: "overview", label: lang === "id" ? "Ringkasan" : "Overview" },
    ...(hasBenchmarks ? [{ id: "benchmarks" as const, label: "Benchmarks" }] : []),
    ...(hasSpecs ? [{ id: "specs" as const, label: lang === "id" ? "Spesifikasi" : "Specs" }] : []),
  ];
  const [tab, setTab] = React.useState<"overview" | "benchmarks" | "specs">("overview");
  const tabIdPrefix = React.useId();

  return (
    <RichResponseShell category="tech" ariaLabel={block.title} testId="tech-comparison-card">
      <EditorialHero
        category="tech"
        eyebrow={
          block.eyebrow ||
          (isSingleProduct
            ? lang === "id" ? "ULAS PRODUK" : "PRODUCT SPOTLIGHT"
            : lang === "id" ? "ULAS & BANDINGKAN" : "TECH REVIEW")
        }
        headline={block.title}
        summary={block.summary}
        rightPlaque={
          <div className="space-y-1 text-[#FFFDF7]">
            <div className="mx-auto inline-flex size-12 items-center justify-center rounded-xl border-2 border-[#171717] bg-[#FFD400] text-[#171717] shadow-[3px_3px_0_#171717]">
              <Cpu className="size-6" strokeWidth={2.2} />
            </div>
            <div className="font-mono-tabular text-[26px] font-bold leading-none">
              {isSingleProduct
                ? lang === "id" ? "Ulasan" : "Review"
                : `${block.products.length} ${lang === "id" ? "Opsi" : "Picks"}`}
            </div>
            <div className="font-display text-[11px] font-semibold opacity-90">
              {hasBenchmarks
                ? lang === "id" ? "Data spesifikasi & uji" : "Specs & benchmarks"
                : isSingleProduct
                  ? lang === "id" ? "Ringkasan terstruktur" : "Structured profile"
                  : lang === "id" ? "Perbandingan terstruktur" : "Structured compare"}
            </div>
          </div>
        }
      />

      {/* Interactive View Switcher (layoutId spring indicator) */}
      {tabs.length > 1 && (
        <div className="flex flex-wrap items-center gap-1 border-b border-[var(--border-subtle)] bg-[var(--surface-2)]/55 px-4 py-2">
          <div role="tablist" aria-label={lang === "id" ? "Mode tampilan perbandingan" : "Comparison view"} className="inline-flex rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] p-0.5">
            {tabs.map((t) => {
              const active = tab === t.id;
              return (
                <button
                  key={t.id}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => setTab(t.id)}
                  className={cn(
                    "relative rounded-md px-3 py-1 font-display text-[11.5px] font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)]",
                    active ? "text-[#171717]" : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                  )}
                >
                  {active && (
                    <motion.span
                      layoutId={`${tabIdPrefix}-tab-plate`}
                      transition={reduced ? { duration: 0 } : { type: "spring", stiffness: 420, damping: 32 }}
                      className="absolute inset-0 rounded-md border border-[var(--memphis-ink-border)] bg-[#FFD400]"
                    />
                  )}
                  <span className="relative z-10">{t.label}</span>
                </button>
              );
            })}
          </div>
        </div>
      )}

      {/* Side-by-Side Product Review Panels */}
      {tab === "overview" && (
        <div className="space-y-4 p-4 sm:p-5">
          <div
            className={cn(
              "grid gap-3",
              block.products.length === 1
                ? "grid-cols-1"
                : block.products.length === 2
                  ? "grid-cols-1 md:grid-cols-2"
                  : block.products.length === 3
                    ? "grid-cols-1 md:grid-cols-3"
                    : "grid-cols-1 sm:grid-cols-2 2xl:grid-cols-4",
            )}
          >
            {block.products.map((product, idx) => (
              <TactileCard key={`${product.name}-${idx}`} className="flex h-full flex-col justify-between gap-3 bg-[var(--surface-1)]">
                <div className="space-y-2.5">
                  <div className="flex items-start justify-between gap-2 border-b border-[var(--border-subtle)] pb-2.5">
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5">
                        <span
                          aria-hidden="true"
                          className="size-2.5 shrink-0 rounded-full"
                          style={{ backgroundColor: BAR_COLORS[idx % BAR_COLORS.length] }}
                        />
                        <h3 className="truncate font-display text-[15px] font-bold text-[var(--text-primary)]">
                          {product.name}
                        </h3>
                      </div>
                      {product.tagline && (
                        <p className="mt-0.5 font-sans text-[12px] text-[var(--text-secondary)]">
                          {product.tagline}
                        </p>
                      )}
                    </div>
                    {product.badge && (
                      <StatusBadge label={product.badge} tone="warning" />
                    )}
                  </div>

                  {product.price && (
                    <div className="font-mono-tabular text-[18px] font-bold text-[var(--text-primary)]">
                      {product.price}
                    </div>
                  )}

                  {product.specs && product.specs.length > 0 && (
                    <dl className="space-y-1 text-[11.5px]">
                      {product.specs.slice(0, 5).map((s, si) => (
                        <div key={si} className="flex justify-between gap-2 border-b border-dashed border-[var(--border-subtle)] pb-1">
                          <dt className="text-[var(--text-muted)]">{s.label}</dt>
                          <dd className="text-right font-mono-tabular font-medium text-[var(--text-primary)]">
                            {s.value}
                          </dd>
                        </div>
                      ))}
                    </dl>
                  )}

                  {((product.pros && product.pros.length > 0) || (product.cons && product.cons.length > 0)) && (
                    <div className="space-y-1.5 pt-1 text-[12px]">
                      {(product.pros ?? []).map((pro, pi) => (
                        <div key={`p-${pi}`} className="flex items-start gap-1.5 text-[var(--text-secondary)]">
                          <Check className="mt-0.5 size-3.5 shrink-0 text-[var(--status-success)]" strokeWidth={2.5} />
                          <span>{pro}</span>
                        </div>
                      ))}
                      {(product.cons ?? []).map((con, ci) => (
                        <div key={`c-${ci}`} className="flex items-start gap-1.5 text-[var(--text-secondary)]">
                          <Minus className="mt-0.5 size-3.5 shrink-0 text-[var(--status-danger)]" strokeWidth={2.5} />
                          <span>{con}</span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                {product.bestFor && (
                  <div className="rounded-lg bg-[var(--surface-2)] px-2.5 py-1.5 font-sans text-[11.5px] text-[var(--text-primary)]">
                    <span className="font-mono text-[9.5px] font-bold uppercase tracking-wider text-[var(--text-muted)]">
                      {lang === "id" ? "Cocok untuk: " : "Best for: "}
                    </span>
                    {product.bestFor}
                  </div>
                )}
              </TactileCard>
            ))}
          </div>

          {block.compatibilityWarnings && block.compatibilityWarnings.length > 0 && (
            <div className="rounded-xl border border-[var(--status-warning)]/60 bg-[var(--status-warning-bg)] p-3 text-[12px] text-[var(--text-primary)]">
              <div className="mb-1 flex items-center gap-1.5 font-display text-[11.5px] font-bold uppercase tracking-wide">
                <AlertTriangle className="size-3.5" />
                <span>{lang === "id" ? "Catatan Kompatibilitas" : "Compatibility Warnings"}</span>
              </div>
              <ul className="space-y-0.5 pl-5 list-disc">
                {block.compatibilityWarnings.map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            </div>
          )}

          {block.verdict && (
            <div className="flex items-start gap-2.5 rounded-xl border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard-bg)] p-3.5">
              <Award className="mt-0.5 size-4 shrink-0 text-[var(--text-primary)]" strokeWidth={2.2} />
              <div className="space-y-0.5">
                <div className="font-mono text-[10px] font-bold uppercase tracking-[0.1em] text-[var(--text-primary)]">
                  {lang === "id" ? "Kesimpulan Praktis" : "Bottom-Line Verdict"}
                </div>
                <p className="font-sans text-[13px] leading-relaxed text-[var(--text-primary)]">
                  {block.verdict}
                </p>
              </div>
            </div>
          )}
        </div>
      )}

      {/* Zero-Rooted Benchmark Charts */}
      {tab === "benchmarks" && hasBenchmarks && (
        <div className="space-y-4 p-4 sm:p-5">
          <MemphisSectionHeader
            title={lang === "id" ? "Grafik Performa (Skala mulai dari 0)" : "Performance Bars (Zero-rooted scale)"}
            right={
              <span className="font-mono text-[10px] text-[var(--text-muted)]">
                {lang === "id" ? "Label asal data wajib terlihat" : "Source kind labeled per metric"}
              </span>
            }
          />
          <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
            {block.benchmarks!.map((bm, bi) => {
              const entries = Object.entries(bm.values);
              const numericVals = entries.map(([, v]) => v);
              const maxVal = Math.max(...numericVals.map((v) => Math.max(0, v)), 1);
              const higherIsBetter = bm.higherIsBetter !== false;
              const bestVal =
                numericVals.length > 1
                  ? higherIsBetter
                    ? Math.max(...numericVals)
                    : Math.min(...numericVals)
                  : null;
              const allEqual = bestVal != null && numericVals.every((v) => v === bestVal);
              const kindTone =
                bm.sourceKind === "benchmark"
                  ? "success"
                  : bm.sourceKind === "spec"
                    ? "info"
                    : "warning";
              const kindLabel =
                bm.sourceKind === "benchmark"
                  ? lang === "id"
                    ? "Uji Independen"
                    : "Benchmark"
                  : bm.sourceKind === "spec"
                    ? lang === "id"
                      ? "Spek Pabrikan"
                      : "Mfr Spec"
                    : lang === "id"
                      ? "Estimasi"
                      : "Estimate";
              return (
                <div key={`${bm.metric}-${bi}`} className="rounded-xl border border-[var(--border-default)] bg-[var(--bg-base)]/55 p-3.5 space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-display text-[13px] font-bold text-[var(--text-primary)]">
                      {bm.metric}
                      {bm.unit ? <span className="ml-1 font-mono text-[11px] font-normal text-[var(--text-muted)]">({bm.unit})</span> : null}
                    </span>
                    <div className="flex items-center gap-1.5">
                      {entries.length > 1 && (
                        <span className="font-mono text-[9.5px] uppercase tracking-wider text-[var(--text-muted)]">
                          {higherIsBetter ? "↑ higher" : "↓ lower"}
                        </span>
                      )}
                      <StatusBadge label={kindLabel} tone={kindTone} />
                    </div>
                  </div>
                  <div className="space-y-2">
                    {entries.map(([name, val], vi) => {
                      const isLeader = bestVal != null && !allEqual && val === bestVal;
                      return (
                        <div key={name} className="space-y-1">
                          <div className="flex items-center justify-between gap-2 text-[11.5px]">
                            <span className="flex min-w-0 items-center gap-1.5">
                              <span className={cn("truncate", isLeader ? "font-semibold text-[var(--text-primary)]" : "text-[var(--text-secondary)]")}>
                                {name}
                              </span>
                              {isLeader && (
                                <span className="shrink-0 rounded border border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-1 py-0.2 font-mono text-[9px] font-bold uppercase text-[#171717]">
                                  {lang === "id" ? "Unggul" : "Lead"}
                                </span>
                              )}
                            </span>
                            <span className="shrink-0 font-mono-tabular font-bold text-[var(--text-primary)]">
                              {val.toLocaleString()} {bm.unit || ""}
                            </span>
                          </div>
                          <AnimatedBar
                            value={Math.max(0, val)}
                            max={maxVal}
                            color={BAR_COLORS[vi % BAR_COLORS.length]}
                          />
                        </div>
                      );
                    })}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Horizontal Specification Table */}
      {tab === "specs" && hasSpecs && (
        <div className="overflow-x-auto p-4 sm:p-5">
          <div className="overflow-hidden rounded-xl border-2 border-[var(--memphis-ink-border)]">
            <table className="w-full border-collapse text-left text-[12.5px]">
              <thead>
                <tr className="border-b-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)]">
                  <th className="px-3.5 py-2.5 font-mono text-[10.5px] font-bold uppercase tracking-wider text-[var(--text-secondary)]">
                    {lang === "id" ? "Parameter" : "Spec"}
                  </th>
                  {block.products.map((p) => (
                    <th key={p.name} className="px-3.5 py-2.5 font-display text-[12.5px] font-bold text-[var(--text-primary)]">
                      {p.name}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)] bg-[var(--surface-1)]">
                {block.specRows!.map((row, ri) => (
                  <tr key={`${row.label}-${ri}`}>
                    <td className="px-3.5 py-2.5 font-medium text-[var(--text-secondary)]">{row.label}</td>
                    {block.products.map((p, ci) => (
                      <td key={`${p.name}-${ci}`} className="px-3.5 py-2.5 font-mono-tabular text-[var(--text-primary)]">
                        {row.values[ci] ?? "—"}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <SourceAttributionBar sources={block.sources} lang={lang} />
      <FollowUpChips prompts={block.follow_ups} onSendPrompt={onSendPrompt} />
    </RichResponseShell>
  );
}

export default TechComparisonCard;
