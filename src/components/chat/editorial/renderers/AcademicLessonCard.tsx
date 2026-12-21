import * as React from "react";
import { motion, useReducedMotion } from "motion/react";
import { BookOpen, CheckCircle2, HelpCircle, Layers, RotateCw, XCircle } from "lucide-react";

import {
  EditorialHero,
  FollowUpChips,
  RichResponseShell,
  SourceAttributionBar,
  StatusBadge,
} from "@/components/chat/editorial/primitives";
import type { AcademicLessonBlock } from "@/components/chat/editorial/types";
import { cn } from "@/lib/utils";

export function AcademicLessonCard({
  block,
  onSendPrompt,
}: {
  block: AcademicLessonBlock;
  onSendPrompt?: (prompt: string) => void;
}) {
  const reduced = useReducedMotion();
  const lang = block.language === "en" ? "en" : "id";
  const hasCards = Boolean(block.flashcards && block.flashcards.length > 0);
  const hasQuiz = Boolean(block.quiz && block.quiz.length > 0);

  const tabs: Array<{ id: "lesson" | "flashcards" | "quiz"; label: string }> = [
    { id: "lesson", label: lang === "id" ? "Materi" : "Lesson" },
    ...(hasCards ? [{ id: "flashcards" as const, label: `Flashcards (${block.flashcards!.length})` }] : []),
    ...(hasQuiz ? [{ id: "quiz" as const, label: lang === "id" ? `Kuis (${block.quiz!.length})` : `Quiz (${block.quiz!.length})` }] : []),
  ];
  const [tab, setTab] = React.useState<"lesson" | "flashcards" | "quiz">("lesson");
  const [cardIdx, setCardIdx] = React.useState(0);
  const [flipped, setFlipped] = React.useState(false);
  const [answers, setAnswers] = React.useState<Record<number, number>>({});
  const tabIdPrefix = React.useId();

  const currentCard = block.flashcards?.[cardIdx];
  const quizTotal = block.quiz?.length ?? 0;
  const quizAnsweredCount = Object.keys(answers).length;
  const quizCorrectCount = (block.quiz ?? []).reduce(
    (sum, q, qi) => sum + (answers[qi] === q.answerIndex ? 1 : 0),
    0,
  );

  const handleFlashcardKeyDown = (e: React.KeyboardEvent) => {
    if (!block.flashcards?.length) return;
    if (e.key === "ArrowLeft" && cardIdx > 0) {
      e.preventDefault();
      setCardIdx((i) => Math.max(0, i - 1));
      setFlipped(false);
    } else if (e.key === "ArrowRight" && cardIdx < block.flashcards.length - 1) {
      e.preventDefault();
      setCardIdx((i) => Math.min(block.flashcards!.length - 1, i + 1));
      setFlipped(false);
    }
  };

  return (
    <RichResponseShell category="academic" ariaLabel={block.title} testId="academic-lesson-card">
      <EditorialHero
        category="academic"
        eyebrow={block.eyebrow || block.subject || (lang === "id" ? "MODUL BELAJAR" : "STUDY BRIEF")}
        headline={block.title}
        summary={block.summary}
        meta={<StatusBadge label={block.concept} tone="info" />}
        rightPlaque={
          <div className="space-y-1 text-[#171717]">
            <div className="mx-auto inline-flex size-12 items-center justify-center rounded-xl border-2 border-[#171717] bg-[#FFFDF7] shadow-[3px_3px_0_#171717]">
              <BookOpen className="size-6" strokeWidth={2.2} />
            </div>
            <div className="font-mono-tabular text-[22px] font-bold leading-none">
              {block.sections.length} {lang === "id" ? "Bagian" : "Steps"}
            </div>
            {(hasCards || hasQuiz) && (
              <div className="font-display text-[11px] font-semibold">
                {[
                  hasCards ? `${block.flashcards!.length} cards` : null,
                  hasQuiz ? `${block.quiz!.length} quiz` : null,
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </div>
            )}
          </div>
        }
      />

      {tabs.length > 1 && (
        <div className="border-b border-[var(--border-subtle)] bg-[var(--surface-2)]/50 px-4 py-2">
          <div role="tablist" aria-label="Study mode" className="inline-flex rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] p-0.5">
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
                      layoutId={`${tabIdPrefix}-study-tab`}
                      transition={reduced ? { duration: 0 } : { type: "spring", stiffness: 420, damping: 32 }}
                      className="absolute inset-0 rounded-md border border-[var(--memphis-ink-border)] bg-[#B59AE8]"
                    />
                  )}
                  <span className="relative z-10">{t.label}</span>
                </button>
              );
            })}
          </div>
        </div>
      )}

      {/* Magazine-style Step-by-Step Lesson */}
      {tab === "lesson" && (
        <div className="grid grid-cols-1 gap-3 p-4 sm:p-5 lg:grid-cols-2">
          {block.sections.map((sec, idx) => (
            <section
              key={`${sec.heading}-${idx}`}
              className={cn(
                "rounded-xl border border-[var(--border-default)] bg-[var(--bg-base)]/60 p-4",
                block.sections.length % 2 === 1 && idx === block.sections.length - 1 && "lg:col-span-2",
              )}
            >
              <div className="flex items-baseline gap-2.5">
                <span className="font-editorial text-[24px] leading-none text-[var(--memphis-lavender)]">
                  {String(idx + 1).padStart(2, "0")}
                </span>
                <h3 className="font-display text-[14.5px] font-bold text-[var(--text-primary)]">
                  {sec.heading}
                </h3>
              </div>
              <p className="mt-2 font-sans text-[13px] leading-[1.62] text-[var(--text-secondary)]">
                {sec.body}
              </p>
              {sec.example && (
                <div className="mt-2.5 rounded-lg border-l-4 border-[var(--memphis-mustard)] bg-[var(--memphis-mustard-bg)] px-3 py-2 font-sans text-[12px] text-[var(--text-primary)]">
                  <span className="font-mono text-[9.5px] font-bold uppercase tracking-wider">
                    {lang === "id" ? "Contoh: " : "Example: "}
                  </span>
                  {sec.example}
                </div>
              )}
            </section>
          ))}
        </div>
      )}

      {/* Interactive Flashcards */}
      {tab === "flashcards" && currentCard && (
        <div className="space-y-3 p-4 sm:p-5" onKeyDown={handleFlashcardKeyDown}>
          <div className="flex items-center justify-between font-mono text-[11px] text-[var(--text-muted)]">
            <span className="inline-flex items-center gap-1.5">
              <Layers className="size-3.5" />
              {cardIdx + 1} / {block.flashcards!.length}
            </span>
            <span>{flipped ? (lang === "id" ? "Jawaban" : "Answer") : (lang === "id" ? "Pertanyaan" : "Prompt")}</span>
          </div>
          <motion.button
            key={`${cardIdx}-${flipped ? "back" : "front"}`}
            type="button"
            onClick={() => setFlipped((f) => !f)}
            aria-pressed={flipped}
            initial={reduced ? false : { opacity: 0.7, scale: 0.985 }}
            animate={{ opacity: 1, scale: 1 }}
            transition={{ duration: 0.16, ease: "easeOut" }}
            whileTap={reduced ? undefined : { scale: 0.98 }}
            className="flex min-h-[150px] w-full flex-col items-center justify-center gap-2 rounded-2xl border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] p-6 text-center shadow-[4px_4px_0_var(--memphis-shadow)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)]"
          >
            <span className="font-editorial text-[24px] leading-snug text-[var(--text-primary)]">
              {flipped ? currentCard.back : currentCard.front}
            </span>
            <span className="inline-flex items-center gap-1 font-mono text-[10px] uppercase tracking-wider text-[var(--text-muted)]">
              <RotateCw className="size-3" />
              {lang === "id" ? "Klik untuk balik kartu" : "Click to flip card"}
            </span>
          </motion.button>
          <div className="flex items-center justify-between gap-2">
            <button
              type="button"
              disabled={cardIdx === 0}
              onClick={() => {
                setCardIdx((i) => Math.max(0, i - 1));
                setFlipped(false);
              }}
              className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] px-3 py-1.5 font-display text-[12px] font-semibold disabled:opacity-40"
            >
              {lang === "id" ? "Sebelumnya" : "Prev"}
            </button>
            <button
              type="button"
              disabled={cardIdx >= block.flashcards!.length - 1}
              onClick={() => {
                setCardIdx((i) => Math.min(block.flashcards!.length - 1, i + 1));
                setFlipped(false);
              }}
              className="rounded-lg border-2 border-[var(--memphis-ink-border)] bg-[#FFD400] px-3 py-1.5 font-display text-[12px] font-bold text-[#171717] disabled:opacity-40"
            >
              {lang === "id" ? "Berikutnya" : "Next"}
            </button>
          </div>
        </div>
      )}

      {/* Self-Check Practice Quiz */}
      {tab === "quiz" && hasQuiz && (
        <div className="space-y-3 p-4 sm:p-5">
          {quizAnsweredCount > 0 && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--border-default)] bg-[var(--surface-2)]/65 px-3.5 py-2 text-[12px]">
              <span className="font-mono-tabular font-semibold text-[var(--text-primary)]">
                {lang === "id"
                  ? `Skor: ${quizCorrectCount}/${quizTotal} benar (${quizAnsweredCount}/${quizTotal} dijawab)`
                  : `Score: ${quizCorrectCount}/${quizTotal} correct (${quizAnsweredCount}/${quizTotal} answered)`}
              </span>
              <button
                type="button"
                onClick={() => setAnswers({})}
                className="inline-flex items-center gap-1 rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] px-2.5 py-1 font-mono text-[10.5px] font-semibold text-[var(--text-secondary)] hover:border-[var(--memphis-ink-border)] hover:text-[var(--text-primary)]"
              >
                <RotateCw className="size-3" />
                <span>{lang === "id" ? "Ulang Kuis" : "Reset Quiz"}</span>
              </button>
            </div>
          )}
          {block.quiz!.map((q, qi) => {
            const chosen = answers[qi];
            const answered = chosen != null;
            return (
              <div key={`${q.question}-${qi}`} className="rounded-xl border border-[var(--border-default)] bg-[var(--bg-base)]/60 p-4 space-y-2.5">
                <div className="flex items-start gap-2 font-display text-[13.5px] font-bold text-[var(--text-primary)]">
                  <HelpCircle className="mt-0.5 size-4 shrink-0 text-[var(--memphis-lavender)]" />
                  <span>
                    {qi + 1}. {q.question}
                  </span>
                </div>
                <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                  {q.options.map((opt, oi) => {
                    const isPicked = chosen === oi;
                    const isRight = oi === q.answerIndex;
                    return (
                      <button
                        key={oi}
                        type="button"
                        onClick={() => setAnswers((prev) => ({ ...prev, [qi]: oi }))}
                        className={cn(
                          "flex items-center justify-between gap-2 rounded-lg border px-3 py-2 text-left text-[12.5px] transition-colors",
                          !answered && "border-[var(--border-default)] bg-[var(--surface-1)] hover:border-[var(--memphis-ink-border)]",
                          answered && isRight && "border-[var(--status-success)] bg-[var(--status-success-bg)] text-[var(--text-primary)]",
                          answered && isPicked && !isRight && "border-[var(--status-danger)] bg-[var(--status-danger-bg)] text-[var(--text-primary)]",
                          answered && !isPicked && !isRight && "border-[var(--border-subtle)] bg-[var(--surface-1)] opacity-60",
                        )}
                      >
                        <span>{opt}</span>
                        {answered && isRight && <CheckCircle2 className="size-4 shrink-0 text-[var(--status-success)]" />}
                        {answered && isPicked && !isRight && <XCircle className="size-4 shrink-0 text-[var(--status-danger)]" />}
                      </button>
                    );
                  })}
                </div>
                {answered && q.explanation && (
                  <p className="rounded-lg bg-[var(--surface-2)]/80 px-3 py-2 font-sans text-[12px] text-[var(--text-secondary)]">
                    {q.explanation}
                  </p>
                )}
              </div>
            );
          })}
        </div>
      )}

      <SourceAttributionBar sources={block.references} lang={lang} />
      <FollowUpChips prompts={block.follow_ups} onSendPrompt={onSendPrompt} />
    </RichResponseShell>
  );
}

export default AcademicLessonCard;
