import { CalendarClock, Wallet } from "lucide-react";

import {
  AnimatedBar,
  EditorialHero,
  FollowUpChips,
  MemphisSectionHeader,
  MetricStrip,
  RichResponseShell,
  StatusBadge,
} from "@/components/chat/editorial/primitives";
import type { FinanceBriefBlock } from "@/components/chat/editorial/types";

function formatMoney(amount: number, currency: string, lang: "id" | "en" = "id"): string {
  const cur = currency.trim();
  const isIdr = cur === "Rp" || cur.toUpperCase() === "IDR";
  const locale = isIdr ? "id-ID" : lang === "id" ? "id-ID" : "en-US";
  const formatted = amount.toLocaleString(locale, {
    maximumFractionDigits: isIdr || cur.toUpperCase() === "JPY" || cur === "¥" ? 0 : 2,
  });
  if (isIdr) return `Rp${formatted}`;
  if (cur === "$" || cur === "€" || cur === "£" || cur === "¥") return `${cur}${formatted}`;
  return `${cur} ${formatted}`;
}

export function FinanceBriefCard({
  block,
  onSendPrompt,
}: {
  block: FinanceBriefBlock;
  onSendPrompt?: (prompt: string) => void;
}) {
  const lang = block.language === "en" ? "en" : "id";
  const hasCategories = block.categories.length > 0;
  const hasBills = Boolean(block.bills && block.bills.length > 0);
  const totalCat = hasCategories ? block.categories.reduce((acc, c) => acc + c.amount, 0) : 0;
  const totalBills = hasBills ? block.bills!.reduce((acc, b) => acc + b.amount, 0) : 0;
  const heroTotal = hasCategories ? totalCat : hasBills ? totalBills : null;
  const maxCat = Math.max(...block.categories.map((c) => c.amount), 1);

  return (
    <RichResponseShell category="finance" ariaLabel={block.title} testId="finance-brief-card">
      <EditorialHero
        category="finance"
        eyebrow={block.eyebrow || (lang === "id" ? "RINGKASAN KEUANGAN" : "FINANCE BRIEF")}
        headline={block.title}
        meta={
          <div className="flex flex-wrap items-center gap-1.5">
            {block.period && <span className="font-mono text-[10.5px] text-[var(--text-muted)]">{block.period}</span>}
            <StatusBadge
              label={
                block.dataOrigin === "connected"
                  ? lang === "id"
                    ? "Sumber Terhubung"
                    : "Connected Data"
                  : lang === "id"
                    ? "Input Pengguna"
                    : "User-Provided"
              }
              tone={block.dataOrigin === "connected" ? "success" : "info"}
            />
          </div>
        }
        rightPlaque={
          <div className="space-y-1 text-[#FFFDF7]">
            <div className="mx-auto inline-flex size-11 items-center justify-center rounded-xl border-2 border-[#171717] bg-[#FFFDF7] text-[#171717] shadow-[3px_3px_0_#171717]">
              <Wallet className="size-5" strokeWidth={2.2} />
            </div>
            <div className="font-mono-tabular text-[19px] font-bold leading-tight">
              {heroTotal != null ? formatMoney(heroTotal, block.currency, lang) : block.currency}
            </div>
            <div className="font-mono text-[10px] opacity-90">
              {hasCategories
                ? `${block.categories.length} ${lang === "id" ? "kategori" : "categories"}`
                : hasBills
                  ? `${block.bills!.length} ${lang === "id" ? "tagihan" : "bills"}`
                  : block.period || (lang === "id" ? "ringkasan" : "summary")}
            </div>
          </div>
        }
      />

      {block.summaryMetrics.length > 0 && <MetricStrip items={block.summaryMetrics} />}

      {(hasCategories || hasBills) && (
      <div className="grid grid-cols-1 gap-4 p-4 sm:p-5 lg:grid-cols-12">
        {/* Category Breakdown */}
        {hasCategories && (
        <section
          aria-label={lang === "id" ? "Rincian kategori" : "Category breakdown"}
          className={hasBills ? "space-y-2.5 lg:col-span-7" : "space-y-2.5 lg:col-span-12"}
        >
          <MemphisSectionHeader
            title={lang === "id" ? "Alokasi per Kategori" : "Spending by Category"}
            count={block.categories.length}
          />
          <div className="space-y-2.5">
            {block.categories.map((cat, idx) => {
              const pct = cat.pct != null ? Math.round(cat.pct) : Math.round((cat.amount / (totalCat || 1)) * 100);
              return (
                <div key={`${cat.label}-${idx}`} className="space-y-1">
                  <div className="flex items-baseline justify-between gap-2 text-[12.5px]">
                    <span className="truncate font-display font-semibold text-[var(--text-primary)]">
                      {cat.label}
                    </span>
                    <span className="shrink-0 font-mono-tabular text-[12px] text-[var(--text-secondary)]">
                      <strong className="text-[var(--text-primary)]">{formatMoney(cat.amount, block.currency, lang)}</strong>
                      <span className="ml-1.5 text-[10.5px] text-[var(--text-muted)]">({pct}%)</span>
                    </span>
                  </div>
                  <AnimatedBar
                    value={cat.amount}
                    max={maxCat}
                    color={idx === 0 ? "#16A995" : idx === 1 ? "#315BEA" : idx === 2 ? "#FFD400" : "#B59AE8"}
                    heightClass="h-2.5"
                  />
                  {cat.note && <div className="font-sans text-[11px] text-[var(--text-muted)]">{cat.note}</div>}
                </div>
              );
            })}
          </div>
        </section>
        )}

        {/* Recurring Bills Ledger */}
        {hasBills && (
          <section
            aria-label={lang === "id" ? "Tagihan mendatang" : "Upcoming bills"}
            className={hasCategories ? "space-y-2.5 lg:col-span-5" : "space-y-2.5 lg:col-span-12"}
          >
            <MemphisSectionHeader
              title={lang === "id" ? "Tagihan Rutin" : "Recurring Bills"}
              count={block.bills!.length}
            />
            <div className="divide-y divide-[var(--border-subtle)] overflow-hidden rounded-xl border border-[var(--border-default)] bg-[var(--bg-base)]/60">
              {block.bills!.map((bill, idx) => (
                <div key={`${bill.name}-${idx}`} className="flex items-center justify-between gap-2 p-3 text-[12px]">
                  <div className="min-w-0">
                    <div className="truncate font-display font-semibold text-[var(--text-primary)]">{bill.name}</div>
                    {bill.due && (
                      <div className="inline-flex items-center gap-1 font-mono text-[10px] text-[var(--text-muted)]">
                        <CalendarClock className="size-3" />
                        {bill.due}
                      </div>
                    )}
                  </div>
                  <div className="flex shrink-0 flex-col items-end gap-0.5">
                    <span className="font-mono-tabular font-bold text-[var(--text-primary)]">
                      {formatMoney(bill.amount, block.currency, lang)}
                    </span>
                    {bill.status && (
                      <StatusBadge
                        label={bill.status}
                        tone={bill.status === "paid" ? "success" : bill.status === "overdue" ? "danger" : "warning"}
                      />
                    )}
                  </div>
                </div>
              ))}
            </div>
          </section>
        )}
      </div>
      )}

      {/* Cash-flow Timeline Strip */}
      {block.cashflow && block.cashflow.length > 0 && (
        <section className="border-t border-[var(--border-subtle)] bg-[var(--surface-2)]/30 p-4">
          <MemphisSectionHeader title={lang === "id" ? "Arus Kas" : "Cash-flow Trend"} />
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 md:grid-cols-6">
            {block.cashflow.map((cf, i) => (
              <div key={`${cf.label}-${i}`} className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)] p-2.5">
                <div className="font-mono text-[10px] font-bold text-[var(--text-muted)]">{cf.label}</div>
                {cf.income != null && (
                  <div className="font-mono-tabular text-[11px] font-semibold text-[var(--status-success-text)]">
                    +{formatMoney(cf.income, block.currency, lang)}
                  </div>
                )}
                {cf.expense != null && (
                  <div className="font-mono-tabular text-[11px] font-semibold text-[var(--status-danger-text)]">
                    −{formatMoney(cf.expense, block.currency, lang)}
                  </div>
                )}
              </div>
            ))}
          </div>
        </section>
      )}

      {block.observations && block.observations.length > 0 && (
        <div className="border-t border-[var(--border-subtle)] px-4 py-3 text-[12px] text-[var(--text-secondary)]">
          <ul className="list-disc space-y-1 pl-5">
            {block.observations.map((obs, i) => (
              <li key={i}>{obs}</li>
            ))}
          </ul>
        </div>
      )}

      <FollowUpChips prompts={block.follow_ups} onSendPrompt={onSendPrompt} />
    </RichResponseShell>
  );
}

export default FinanceBriefCard;
