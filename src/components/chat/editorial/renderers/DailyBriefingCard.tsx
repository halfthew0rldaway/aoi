import { Bell, Calendar, CloudRain, Kanban, Sparkles, Timer } from "lucide-react";

import {
  EditorialHero,
  FollowUpChips,
  MemphisSectionHeader,
  RichResponseShell,
  StatusBadge,
} from "@/components/chat/editorial/primitives";
import type { DailyBriefingBlock } from "@/components/chat/editorial/types";

export function DailyBriefingCard({
  block,
  onSendPrompt,
}: {
  block: DailyBriefingBlock;
  onSendPrompt?: (prompt: string) => void;
}) {
  const lang = block.language === "en" ? "en" : "id";

  return (
    <RichResponseShell category="briefing" ariaLabel={block.headline} testId="daily-briefing-card">
      <EditorialHero
        category="briefing"
        eyebrow={block.eyebrow || (lang === "id" ? "EDISI HARI INI" : "TODAY EDITION")}
        headline={block.headline}
        meta={block.dateLabel ? <span className="font-mono text-[10.5px] text-[var(--text-muted)]">{block.dateLabel}</span> : undefined}
        rightPlaque={
          <div className="space-y-1 text-[#171717]">
            <div className="mx-auto inline-flex size-11 items-center justify-center rounded-xl border-2 border-[#171717] bg-[#FFFDF7] shadow-[3px_3px_0_#171717]">
              <Sparkles className="size-5" strokeWidth={2.2} />
            </div>
            <div className="font-mono-tabular text-[22px] font-bold leading-none">
              {block.agenda.length + block.reminders.length}
            </div>
            <div className="font-display text-[11px] font-semibold">
              {lang === "id" ? "prioritas hari ini" : "items today"}
            </div>
          </div>
        }
      />

      {/* Asymmetric Bento Composition */}
      <div className="grid grid-cols-1 gap-3 p-4 sm:p-5 lg:grid-cols-12">
        {/* Weather + Focus Column */}
        {(block.weatherSummary || block.focusSummary) && (
          <div className="flex flex-col gap-3 lg:col-span-4">
            {block.weatherSummary && (
              <div className="rounded-xl border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-cobalt-bg)] p-3.5">
                <div className="flex items-center gap-1.5 font-mono text-[10px] font-bold uppercase tracking-[0.1em] text-[var(--text-primary)]">
                  <CloudRain className="size-3.5 text-[#315BEA]" />
                  <span>{lang === "id" ? "Cuaca Hari Ini" : "Weather"}</span>
                </div>
                <p className="mt-1.5 font-sans text-[12.5px] font-medium leading-relaxed text-[var(--text-primary)]">
                  {block.weatherSummary}
                </p>
                {block.weatherNote && (
                  <p className="mt-1 font-sans text-[11px] text-[var(--text-secondary)]">{block.weatherNote}</p>
                )}
              </div>
            )}
            {block.focusSummary && (
              <div className="rounded-xl border border-[var(--border-default)] bg-[var(--memphis-teal-bg)] p-3.5">
                <div className="flex items-center gap-1.5 font-mono text-[10px] font-bold uppercase tracking-[0.1em] text-[var(--text-primary)]">
                  <Timer className="size-3.5 text-[var(--memphis-teal)]" />
                  <span>{lang === "id" ? "Fokus" : "Focus"}</span>
                </div>
                <p className="mt-1 font-sans text-[12.5px] text-[var(--text-primary)]">{block.focusSummary}</p>
              </div>
            )}
          </div>
        )}

        {/* Agenda Timeline */}
        <div
          className={
            block.weatherSummary || block.focusSummary ? "space-y-2 lg:col-span-5" : "space-y-2 lg:col-span-7"
          }
        >
          <MemphisSectionHeader
            title={lang === "id" ? "Agenda Prioritas" : "Priority Agenda"}
            count={block.agenda.length}
          />
          {block.agenda.length === 0 ? (
            <div className="rounded-xl border border-dashed border-[var(--border-default)] p-3 text-[12px] text-[var(--text-muted)]">
              {lang === "id" ? "Tidak ada agenda terjadwal." : "No scheduled agenda items."}
            </div>
          ) : (
            <ol className="space-y-2">
              {block.agenda.map((item, idx) => (
                <li
                  key={`${item.title}-${idx}`}
                  className="flex items-start justify-between gap-2 rounded-xl border border-[var(--border-default)] bg-[var(--bg-base)]/60 p-3 text-[12.5px]"
                >
                  <div className="flex items-start gap-2.5 min-w-0">
                    <Calendar className="mt-0.5 size-3.5 shrink-0 text-[var(--accent-signal)]" />
                    <div className="min-w-0">
                      <div className="font-display font-bold text-[var(--text-primary)]">{item.title}</div>
                      <div className="font-mono text-[10px] text-[var(--text-muted)]">
                        {[item.time, item.source].filter(Boolean).join(" · ") || "—"}
                      </div>
                    </div>
                  </div>
                  {item.priority === "high" && <StatusBadge label="High" tone="danger" />}
                </li>
              ))}
            </ol>
          )}
        </div>

        {/* Reminders & Deadlines */}
        <div
          className={
            block.weatherSummary || block.focusSummary ? "space-y-2 lg:col-span-3" : "space-y-2 lg:col-span-5"
          }
        >
          <MemphisSectionHeader
            title={lang === "id" ? "Reminder" : "Reminders"}
            count={block.reminders.length}
          />
          {block.reminders.length === 0 ? (
            <div className="rounded-xl border border-dashed border-[var(--border-default)] p-3 text-[12px] text-[var(--text-muted)]">
              {lang === "id" ? "Tidak ada pengingat mendesak." : "No urgent reminders."}
            </div>
          ) : (
            <ul className="space-y-2">
              {block.reminders.map((rem, idx) => (
                <li
                  key={`${rem.title}-${idx}`}
                  className="flex items-start gap-2 rounded-xl border border-[var(--border-default)] bg-[var(--surface-2)]/50 p-2.5 text-[12px]"
                >
                  <Bell className="mt-0.5 size-3.5 shrink-0 text-[#F04432]" />
                  <div className="min-w-0 flex-1">
                    <div className="font-medium text-[var(--text-primary)]">{rem.title}</div>
                    {rem.due && <div className="font-mono text-[10px] text-[var(--text-muted)]">{rem.due}</div>}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>

      {/* Active Projects & Next Actions */}
      {((block.projects && block.projects.length > 0) || (block.nextActions && block.nextActions.length > 0)) && (
        <div className="grid grid-cols-1 gap-3 border-t border-[var(--border-subtle)] bg-[var(--surface-2)]/30 p-4 md:grid-cols-2">
          {block.projects && block.projects.length > 0 && (
            <div className="space-y-1.5">
              <div className="inline-flex items-center gap-1.5 font-mono text-[10px] font-bold uppercase tracking-[0.1em] text-[var(--text-muted)]">
                <Kanban className="size-3.5" />
                {lang === "id" ? "Proyek Aktif" : "Active Projects"}
              </div>
              <div className="flex flex-wrap gap-1.5">
                {block.projects.map((p, i) => (
                  <span key={i} className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] px-2.5 py-1 text-[11.5px] text-[var(--text-primary)]">
                    <strong>{p.name}</strong> <span className="text-[var(--text-muted)]">· {p.status}</span>
                  </span>
                ))}
              </div>
            </div>
          )}
          {block.nextActions && block.nextActions.length > 0 && (
            <div className="space-y-1.5">
              <div className="font-mono text-[10px] font-bold uppercase tracking-[0.1em] text-[var(--text-muted)]">
                {lang === "id" ? "Langkah Berikutnya" : "Suggested Next Actions"}
              </div>
              <ul className="space-y-1 text-[12px] text-[var(--text-primary)]">
                {block.nextActions.map((act, i) => (
                  <li key={i}>• {act}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}

      <FollowUpChips prompts={block.follow_ups} onSendPrompt={onSendPrompt} />
    </RichResponseShell>
  );
}

export default DailyBriefingCard;
