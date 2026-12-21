import * as React from "react";
import { Check, Copy, Wrench } from "lucide-react";

import {
  AnimatedBar,
  EditorialHero,
  ExpandableDetails,
  FollowUpChips,
  MemphisSectionHeader,
  RichResponseShell,
  StatusBadge,
} from "@/components/chat/editorial/primitives";
import type { DiagnosticReportBlock } from "@/components/chat/editorial/types";
import { cn } from "@/lib/utils";

export function DiagnosticReportCard({
  block,
  onSendPrompt,
}: {
  block: DiagnosticReportBlock;
  onSendPrompt?: (prompt: string) => void;
}) {
  const lang = block.language === "en" ? "en" : "id";
  const [checked, setChecked] = React.useState<Record<number, boolean>>(() =>
    Object.fromEntries((block.checklist ?? []).map((c, i) => [i, Boolean(c.done)])),
  );
  const [copiedStepIdx, setCopiedStepIdx] = React.useState<number | null>(null);
  const checklistTotal = block.checklist?.length ?? 0;
  const checklistDone = (block.checklist ?? []).reduce((acc, _, i) => acc + (checked[i] ? 1 : 0), 0);

  const handleCopyCommand = async (idx: number, cmd: string) => {
    try {
      await navigator.clipboard.writeText(cmd);
      setCopiedStepIdx(idx);
      window.setTimeout(() => setCopiedStepIdx((cur) => (cur === idx ? null : cur)), 1600);
    } catch {
      // Clipboard may be unavailable in restricted contexts
    }
  };

  const sevColor =
    block.severity === "critical" || block.severity === "high"
      ? "#F04432"
      : block.severity === "medium"
        ? "#FFD400"
        : "#16A995";
  const sevInk = block.severity === "medium" ? "#171717" : "#FFFDF7";

  return (
    <RichResponseShell category="diagnostic" ariaLabel={block.title} testId="diagnostic-report-card">
      <EditorialHero
        category="diagnostic"
        eyebrow={block.eyebrow || (lang === "id" ? "LAPORAN DIAGNOSTIK" : "DIAGNOSTIC REPORT")}
        headline={block.title}
        summary={block.symptom}
        rightBgOverride={sevColor}
        rightTextOverride={sevInk}
        rightPlaque={
          <div className="space-y-1">
            <div className="mx-auto inline-flex size-12 items-center justify-center rounded-xl border-2 border-[#171717] bg-[#FFFDF7] text-[#171717] shadow-[3px_3px_0_#171717]">
              <Wrench className="size-6" strokeWidth={2.2} />
            </div>
            <div className="font-display text-[18px] font-bold uppercase tracking-wide">
              {block.severity}
            </div>
            <div className="font-mono text-[10.5px] opacity-90">
              {block.causes.length > 0
                ? `${block.causes.length} ${lang === "id" ? "kandidat" : block.causes.length === 1 ? "cause" : "causes"}`
                : lang === "id" ? "belum pasti" : "preliminary"}
            </div>
          </div>
        }
      />

      {/* Observed Evidence Strip */}
      {block.evidence.length > 0 && (
        <div className="border-b border-[var(--border-subtle)] bg-[var(--surface-2)]/45 p-4">
          <MemphisSectionHeader title={lang === "id" ? "Bukti yang Teramati" : "Observed Evidence"} count={block.evidence.length} />
          <ul className="grid grid-cols-1 gap-1.5 text-[12px] text-[var(--text-primary)] sm:grid-cols-2">
            {block.evidence.map((ev, i) => (
              <li key={i} className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)] px-3 py-2 font-mono text-[11px]">
                {ev}
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Ranked Causes (strictly separates confirmed vs likely vs hypothesis) */}
      {(block.causes.length > 0 || block.steps.length > 0) && (
      <div className="grid grid-cols-1 gap-4 p-4 sm:p-5 lg:grid-cols-12">
        {block.causes.length > 0 && (
        <section className={cn("space-y-2.5", block.steps.length > 0 ? "lg:col-span-6" : "lg:col-span-12")}>
          <MemphisSectionHeader title={lang === "id" ? "Kemungkinan Penyebab" : "Candidate Causes"} count={block.causes.length} />
          <div className="space-y-2">
            {block.causes.map((cause, idx) => (
              <div
                key={`${cause.title}-${idx}`}
                className={cn(
                  "rounded-xl border p-3",
                  cause.confidence === "confirmed"
                    ? "border-[var(--status-danger)]/65 bg-[var(--status-danger-bg)]/45"
                    : "border-[var(--border-default)] bg-[var(--bg-base)]/60",
                )}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-display text-[13.5px] font-bold text-[var(--text-primary)]">
                    {idx + 1}. {cause.title}
                  </span>
                  <StatusBadge
                    label={
                      cause.confidence === "confirmed"
                        ? lang === "id"
                          ? "Terkonfirmasi"
                          : "Confirmed"
                        : cause.confidence === "likely"
                          ? lang === "id"
                            ? "Mungkin Besar"
                            : "Likely"
                          : lang === "id"
                            ? "Hipotesis"
                            : "Hypothesis"
                    }
                    tone={cause.confidence === "confirmed" ? "danger" : cause.confidence === "likely" ? "warning" : "neutral"}
                  />
                </div>
                <div className="mt-1 font-sans text-[12px] text-[var(--text-secondary)]">
                  <strong className="text-[var(--text-primary)]">{lang === "id" ? "Dasar: " : "Basis: "}</strong>
                  {cause.basis}
                </div>
                {cause.detail && <p className="mt-1 text-[12px] text-[var(--text-muted)]">{cause.detail}</p>}
              </div>
            ))}
            </div>
          </section>
        )}
        {/* Step-by-step Diagnostic / Repair Flow */}
        {block.steps.length > 0 && (
          <section className={cn("space-y-2.5", block.causes.length > 0 ? "lg:col-span-6" : "lg:col-span-12")}>
            <MemphisSectionHeader title={lang === "id" ? "Langkah Perbaikan" : "Diagnostic & Repair Steps"} count={block.steps.length} />
            <ol className="space-y-2">
              {block.steps.map((step, idx) => (
                <li key={`${step.title}-${idx}`} className="rounded-xl border border-[var(--border-default)] bg-[var(--bg-base)]/60 p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-display text-[13px] font-bold text-[var(--text-primary)]">
                      {String(idx + 1).padStart(2, "0")} · {step.title}
                    </span>
                    <StatusBadge
                      label={lang === "id" ? `Risiko ${step.risk}` : `${step.risk} risk`}
                      tone={step.risk === "high" ? "danger" : step.risk === "medium" ? "warning" : "success"}
                    />
                  </div>
                  <p className="mt-1 font-sans text-[12px] leading-relaxed text-[var(--text-secondary)]">{step.detail}</p>
                  {step.command && (
                    <div className="mt-2 flex items-start gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--code-bg)] p-1.5 pl-2.5">
                      <pre className="min-w-0 flex-1 overflow-x-auto py-0.5 font-mono text-[11px] text-[var(--text-primary)]">
                        <code>{step.command}</code>
                      </pre>
                      <button
                        type="button"
                        onClick={() => void handleCopyCommand(idx, step.command!)}
                        aria-label={lang === "id" ? `Salin perintah langkah ${idx + 1}` : `Copy command for step ${idx + 1}`}
                        className="inline-flex shrink-0 items-center gap-1 rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-secondary)] hover:border-[var(--memphis-ink-border)] hover:text-[var(--text-primary)]"
                      >
                        {copiedStepIdx === idx ? (
                          <Check className="size-3 text-[var(--status-success)]" />
                        ) : (
                          <Copy className="size-3" />
                        )}
                        <span>{copiedStepIdx === idx ? "Copied" : "Copy"}</span>
                      </button>
                    </div>
                  )}
                </li>
              ))}
            </ol>
          </section>
        )}
      </div>
      )}

      {/* Interactive Verification Checklist */}
      {block.checklist && block.checklist.length > 0 && (
        <ExpandableDetails
          label={
            lang === "id"
              ? `Checklist Verifikasi (${checklistDone}/${checklistTotal} selesai)`
              : `Verification Checklist (${checklistDone}/${checklistTotal} done)`
          }
          defaultOpen
        >
          <div className="mb-3">
            <AnimatedBar value={checklistDone} max={checklistTotal} color="#16A995" heightClass="h-2" />
          </div>
          <ul className="space-y-1.5">
            {block.checklist.map((item, idx) => {
              const done = Boolean(checked[idx]);
              return (
                <li key={idx}>
                  <button
                    type="button"
                    onClick={() => setChecked((p) => ({ ...p, [idx]: !p[idx] }))}
                    aria-pressed={done}
                    className="flex w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-left text-[12.5px] transition-colors hover:bg-[var(--surface-2)]/65"
                  >
                    <span
                      aria-hidden="true"
                      className={cn(
                        "inline-flex size-4 shrink-0 items-center justify-center rounded border-2",
                        done
                          ? "border-[var(--memphis-ink-border)] bg-[#16A995] text-[#FFFDF7]"
                          : "border-[var(--border-strong)] bg-transparent",
                      )}
                    >
                      {done && <Check className="size-3" strokeWidth={3} />}
                    </span>
                    <span className={done ? "text-[var(--text-muted)] line-through" : "text-[var(--text-primary)]"}>
                      {item.label}
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        </ExpandableDetails>
      )}

      <FollowUpChips prompts={block.follow_ups} onSendPrompt={onSendPrompt} />
    </RichResponseShell>
  );
}

export default DiagnosticReportCard;
