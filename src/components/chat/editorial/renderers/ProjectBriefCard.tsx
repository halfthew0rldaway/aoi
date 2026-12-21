import { CheckCircle2, Circle, Clock, KanbanSquare, Rocket, ShieldAlert } from "lucide-react";

import {
  AnimatedBar,
  EditorialHero,
  FollowUpChips,
  MemphisSectionHeader,
  RichResponseShell,
  SourceAttributionBar,
  StatusBadge,
} from "@/components/chat/editorial/primitives";
import type { ProjectBriefBlock } from "@/components/chat/editorial/types";
import { cn } from "@/lib/utils";

export function ProjectBriefCard({
  block,
  onSendPrompt,
}: {
  block: ProjectBriefBlock;
  onSendPrompt?: (prompt: string) => void;
}) {
  const lang = block.language === "en" ? "en" : "id";
  const doneTasks = block.tasks.filter((t) => t.status === "completed");
  const activeTasks = block.tasks.filter((t) => t.status === "in_progress");
  const plannedTasks = block.tasks.filter((t) => t.status === "planned" || t.status === "blocked");

  const hasTasks = block.tasks.length > 0;
  const pct =
    block.completionPct != null
      ? Math.max(0, Math.min(100, Math.round(block.completionPct)))
      : hasTasks
        ? Math.round((doneTasks.length / block.tasks.length) * 100)
        : null;

  return (
    <RichResponseShell category="project" ariaLabel={block.title} testId="project-brief-card">
      <EditorialHero
        category="project"
        eyebrow={block.eyebrow || (lang === "id" ? "LAPORAN PROGRES" : "PROJECT BRIEF")}
        headline={block.title}
        summary={block.summary}
        meta={<StatusBadge label={block.status} tone="info" />}
        rightPlaque={
          <div className="w-full max-w-[160px] space-y-1.5 text-[#171717]">
            <div className="mx-auto inline-flex size-10 items-center justify-center rounded-xl border-2 border-[#171717] bg-[#FFFDF7] shadow-[2px_2px_0_#171717]">
              <KanbanSquare className="size-5" strokeWidth={2.2} />
            </div>
            <div className="font-mono-tabular text-[34px] font-bold leading-none">
              {pct != null ? `${pct}%` : "—"}
            </div>
            {pct != null && <AnimatedBar value={pct} max={100} color="#171717" heightClass="h-2.5" />}
            <div className="font-mono text-[10px] font-bold">
              {hasTasks
                ? `${doneTasks.length}/${block.tasks.length} ${lang === "id" ? "selesai" : "done"}`
                : block.milestones?.length
                  ? `${block.milestones.length} milestone`
                  : block.status}
            </div>
          </div>
        }
      />

      {/* Testing & Deployment Honesty Row */}
      {(block.testingStatus || block.deployStatus) && (
        <div className="grid grid-cols-1 gap-px border-b border-[var(--border-subtle)] bg-[var(--border-subtle)] sm:grid-cols-2">
          {block.testingStatus && (
            <div className="flex items-center gap-2 bg-[var(--surface-2)]/85 px-4 py-2.5 text-[12px]">
              <CheckCircle2 className="size-4 shrink-0 text-[var(--status-success)]" />
              <span className="font-mono text-[10px] uppercase tracking-wider text-[var(--text-muted)]">Tests</span>
              <span className="truncate font-medium text-[var(--text-primary)]">{block.testingStatus}</span>
            </div>
          )}
          {block.deployStatus && (
            <div className="flex items-center gap-2 bg-[var(--surface-2)]/85 px-4 py-2.5 text-[12px]">
              <Rocket className="size-4 shrink-0 text-[var(--accent-signal)]" />
              <span className="font-mono text-[10px] uppercase tracking-wider text-[var(--text-muted)]">Deploy</span>
              <span className="truncate font-medium text-[var(--text-primary)]">{block.deployStatus}</span>
            </div>
          )}
        </div>
      )}

      {/* Horizontal Milestone Track */}
      {block.milestones && block.milestones.length > 0 && (
        <section
          aria-label={lang === "id" ? "Tonggak proyek" : "Milestones"}
          className="border-b border-[var(--border-subtle)] p-4"
        >
          <MemphisSectionHeader title={lang === "id" ? "Linimasa Milestone" : "Milestone Track"} count={block.milestones.length} />
          {block.milestones.length <= 4 ? (
            <ol
              className={cn(
                "grid gap-2.5",
                block.milestones.length === 2
                  ? "grid-cols-1 sm:grid-cols-2"
                  : block.milestones.length === 3
                    ? "grid-cols-1 sm:grid-cols-3"
                    : "grid-cols-1 sm:grid-cols-2 lg:grid-cols-4",
              )}
            >
              {block.milestones.map((m, i) => {
                const icon =
                  m.status === "done" ? (
                    <CheckCircle2 className="size-4 text-[var(--status-success)]" />
                  ) : m.status === "in_progress" ? (
                    <Clock className="size-4 text-[var(--accent-signal)]" />
                  ) : m.status === "blocked" ? (
                    <ShieldAlert className="size-4 text-[var(--status-danger)]" />
                  ) : (
                    <Circle className="size-4 text-[var(--text-muted)]" />
                  );
                return (
                  <li
                    key={`${m.title}-${i}`}
                    className={cn(
                      "rounded-xl border p-3",
                      m.status === "done"
                        ? "border-[var(--status-success)]/60 bg-[var(--status-success-bg)]/45"
                        : m.status === "blocked"
                          ? "border-[var(--status-danger)]/60 bg-[var(--status-danger-bg)]/45"
                          : "border-[var(--border-default)] bg-[var(--bg-base)]/60",
                    )}
                  >
                    <div className="flex items-center justify-between gap-2">
                      {icon}
                      {m.date && <span className="font-mono text-[10px] text-[var(--text-muted)]">{m.date}</span>}
                    </div>
                    <div className="mt-1.5 font-display text-[12.5px] font-bold text-[var(--text-primary)]">
                      {m.title}
                    </div>
                    {m.detail && (
                      <p className="mt-0.5 font-sans text-[11.5px] text-[var(--text-secondary)]">{m.detail}</p>
                    )}
                  </li>
                );
              })}
            </ol>
          ) : (
          <div className="overflow-x-auto pb-1">
            <ol className="flex min-w-max items-stretch gap-2.5">
              {block.milestones.map((m, i) => {
                const icon =
                  m.status === "done" ? (
                    <CheckCircle2 className="size-4 text-[var(--status-success)]" />
                  ) : m.status === "in_progress" ? (
                    <Clock className="size-4 text-[var(--accent-signal)]" />
                  ) : m.status === "blocked" ? (
                    <ShieldAlert className="size-4 text-[var(--status-danger)]" />
                  ) : (
                    <Circle className="size-4 text-[var(--text-muted)]" />
                  );
                return (
                  <li
                    key={`${m.title}-${i}`}
                    className={cn(
                      "w-52 shrink-0 rounded-xl border p-3",
                      m.status === "done"
                        ? "border-[var(--status-success)]/60 bg-[var(--status-success-bg)]/45"
                        : m.status === "blocked"
                          ? "border-[var(--status-danger)]/60 bg-[var(--status-danger-bg)]/45"
                          : "border-[var(--border-default)] bg-[var(--bg-base)]/60",
                    )}
                  >
                    <div className="flex items-center justify-between gap-2">
                      {icon}
                      {m.date && <span className="font-mono text-[10px] text-[var(--text-muted)]">{m.date}</span>}
                    </div>
                    <div className="mt-1.5 font-display text-[12.5px] font-bold text-[var(--text-primary)]">
                      {m.title}
                    </div>
                    {m.detail && (
                      <p className="mt-0.5 font-sans text-[11.5px] text-[var(--text-secondary)]">{m.detail}</p>
                    )}
                  </li>
                );
              })}
            </ol>
          </div>
          )}
        </section>
      )}

      {/* 3-Lane Compact Kanban (omitted cleanly when no tasks exist yet) */}
      {hasTasks && (
      <div className="grid grid-cols-1 gap-3 p-4 sm:p-5 lg:grid-cols-3">
        {[
          { label: lang === "id" ? "Selesai (Aktual)" : "Completed", items: doneTasks, tone: "success" as const },
          { label: lang === "id" ? "Sedang Berjalan" : "In Progress", items: activeTasks, tone: "info" as const },
          { label: lang === "id" ? "Rencana / Terhambat" : "Planned / Blocked", items: plannedTasks, tone: "neutral" as const },
        ].map((lane) => (
          <div
            key={lane.label}
            className="flex flex-col gap-2 rounded-xl border border-[var(--border-default)] bg-[var(--surface-2)]/35 p-3"
          >
            <div className="flex items-center justify-between border-b border-[var(--border-subtle)] pb-1.5">
              <span className="font-display text-[11px] font-bold uppercase tracking-[0.08em] text-[var(--text-secondary)]">
                {lane.label}
              </span>
              <StatusBadge label={String(lane.items.length)} tone={lane.tone} />
            </div>
            {lane.items.length === 0 ? (
              <div className="py-2 font-mono text-[10.5px] text-[var(--text-muted)]">—</div>
            ) : (
              lane.items.map((t, ti) => (
                <div
                  key={`${t.title}-${ti}`}
                  className={cn(
                    "rounded-lg border bg-[var(--surface-1)] p-2.5 text-[12px]",
                    t.status === "blocked" ? "border-[var(--status-danger)]/60" : "border-[var(--border-subtle)]",
                  )}
                >
                  <div className="flex items-start justify-between gap-2">
                    <span className="font-medium text-[var(--text-primary)]">{t.title}</span>
                    {t.status === "blocked" ? (
                      <StatusBadge label="Blocked" tone="danger" />
                    ) : t.tag ? (
                      <span className="shrink-0 rounded bg-[var(--surface-2)] px-1.5 py-0.5 font-mono text-[9.5px] text-[var(--text-muted)]">
                        {t.tag}
                      </span>
                    ) : null}
                  </div>
                  {t.note && <p className="mt-1 text-[11px] text-[var(--text-secondary)]">{t.note}</p>}
                </div>
              ))
            )}
          </div>
        ))}
      </div>
      )}

      {block.nextActions && block.nextActions.length > 0 && (
        <div className="border-t border-[var(--border-subtle)] bg-[var(--surface-2)]/30 px-4 py-3">
          <div className="mb-1.5 font-mono text-[10px] font-bold uppercase tracking-[0.1em] text-[var(--text-muted)]">
            {lang === "id" ? "Langkah Berikutnya" : "Recommended Next Actions"}
          </div>
          <ul className="grid grid-cols-1 gap-1.5 text-[12.5px] text-[var(--text-primary)] sm:grid-cols-2">
            {block.nextActions.map((act, i) => (
              <li key={i} className="flex items-start gap-2">
                <span className="font-mono text-[11px] font-bold text-[var(--accent-soft)]">
                  {String(i + 1).padStart(2, "0")}
                </span>
                <span>{act}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      <SourceAttributionBar sources={block.sources} lang={lang} />
      <FollowUpChips prompts={block.follow_ups} onSendPrompt={onSendPrompt} />
    </RichResponseShell>
  );
}

export default ProjectBriefCard;
