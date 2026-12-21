import * as React from "react";
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import {
  ChevronDown,
  ChevronUp,
  ExternalLink,
  FileSearch,
  Info,
  Newspaper,
  Pin,
  Radio,
  Sparkles,
  TrendingUp,
} from "lucide-react";

import { fridayCharacterController } from "@/character/controller";
import type { PinnableCardPayload } from "@/components/chat/AdaptiveResponseBlocks";
import {
  FollowUpChips,
  MemphisSectionHeader,
  RichResponseShell,
  StatusBadge,
} from "@/components/chat/editorial/primitives";
import type {
  EditorialSourceRef,
  NewsEditorialBlock,
  NewsEvidenceKind,
  NewsStoryItem,
} from "@/components/chat/editorial/types";
import { cn } from "@/lib/utils";

const STORY_ACCENTS = [
  { rule: "#315BEA", numColor: "text-[#315BEA]", softBg: "var(--memphis-cobalt-bg)" },
  { rule: "#16A995", numColor: "text-[#16A995]", softBg: "var(--memphis-teal-bg)" },
  { rule: "#FFD400", numColor: "text-[#B58900] dark:text-[#FFD400]", softBg: "var(--memphis-mustard-bg)" },
  { rule: "#F04432", numColor: "text-[#F04432]", softBg: "var(--memphis-coral-bg)" },
] as const;

function NewsVerificationBadge({
  kind,
  statusText,
  lang = "id",
}: {
  kind?: NewsEvidenceKind;
  statusText?: string;
  lang?: "id" | "en";
}) {
  if (kind === "confirmed") {
    return (
      <StatusBadge
        label={statusText && statusText.length <= 26 ? statusText : lang === "id" ? "Terkonfirmasi" : "Confirmed"}
        tone="success"
      />
    );
  }
  if (kind === "analysis") {
    return (
      <StatusBadge
        label={statusText && statusText.length <= 26 ? statusText : lang === "id" ? "Berkembang / Analisis" : "Developing"}
        tone="info"
      />
    );
  }
  if (kind === "allegation") {
    return (
      <StatusBadge
        label={statusText && statusText.length <= 26 ? statusText : lang === "id" ? "Klaim / Dugaan" : "Allegation"}
        tone="warning"
      />
    );
  }
  if (kind === "speculation") {
    return (
      <StatusBadge
        label={statusText && statusText.length <= 26 ? statusText : lang === "id" ? "Spekulasi" : "Speculation"}
        tone="danger"
      />
    );
  }
  return null;
}

function AccessBadge({ level, lang }: { level?: "snippet" | "full_article"; lang: "id" | "en" }) {
  if (!level) return null;
  if (level === "full_article") {
    return (
      <span className="inline-flex items-center gap-1 rounded border border-[var(--status-success)]/50 bg-[var(--status-success-bg)] px-1.5 py-0.5 font-mono text-[9.5px] font-bold uppercase tracking-wider text-[var(--status-success-text)]">
        {lang === "id" ? "Artikel Penuh" : "Full Article"}
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-1.5 py-0.5 font-mono text-[9.5px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
      {lang === "id" ? "Snippet" : "Snippet"}
    </span>
  );
}

function dispatchArticleHover(
  e: React.MouseEvent<HTMLElement>,
  articleId: string,
  story: NewsStoryItem,
  fallbackSummary: string,
) {
  const r = e.currentTarget.getBoundingClientRect();
  fridayCharacterController.dispatchEvent({
    type: "article.hover_enter",
    article: {
      id: articleId,
      title: story.title,
      summary: story.summary || fallbackSummary,
      source: story.source,
      url: story.url,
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
}

function NewsImpactPanel({
  whyItMatters,
  impact,
  statusText,
  lang,
  compact = false,
}: {
  whyItMatters?: string;
  impact?: string;
  statusText?: string;
  lang: "id" | "en";
  compact?: boolean;
}) {
  if (!whyItMatters && !impact && !statusText) return null;
  return (
    <div
      className={cn(
        "grid gap-2.5",
        !compact && whyItMatters && impact ? "sm:grid-cols-2" : "grid-cols-1",
      )}
    >
      {whyItMatters && (
        <div className="rounded-xl border-l-4 border-[#F04432] bg-[var(--memphis-coral-bg)] px-3.5 py-2.5">
          <div className="flex items-center gap-1.5 font-mono text-[9.5px] font-bold uppercase tracking-[0.12em] text-[var(--status-danger-text)]">
            <Sparkles className="size-3" strokeWidth={2.2} />
            <span>{lang === "id" ? "Kenapa Penting" : "Why It Matters"}</span>
          </div>
          <p className="mt-1 font-sans text-[12.5px] leading-relaxed text-[var(--text-primary)]">
            {whyItMatters}
          </p>
        </div>
      )}
      {impact && (
        <div className="rounded-xl border-l-4 border-[#315BEA] bg-[var(--memphis-cobalt-bg)] px-3.5 py-2.5">
          <div className="flex items-center gap-1.5 font-mono text-[9.5px] font-bold uppercase tracking-[0.12em] text-[var(--status-info-text)]">
            <TrendingUp className="size-3" strokeWidth={2.2} />
            <span>{lang === "id" ? "Dampak" : "Impact"}</span>
          </div>
          <p className="mt-1 font-sans text-[12.5px] leading-relaxed text-[var(--text-primary)]">
            {impact}
          </p>
        </div>
      )}
      {statusText && (
        <div className={cn("flex items-start gap-2 rounded-lg border border-[var(--border-default)] bg-[var(--surface-2)]/70 px-3 py-2 text-[12px] text-[var(--text-secondary)]", !compact && whyItMatters && impact && "sm:col-span-2")}>
          <Info className="mt-0.5 size-3.5 shrink-0 text-[var(--text-muted)]" />
          <div>
            <span className="mr-1.5 font-mono text-[9.5px] font-bold uppercase tracking-wider text-[var(--text-primary)]">
              {lang === "id" ? "Status:" : "Status:"}
            </span>
            <span>{statusText}</span>
          </div>
        </div>
      )}
    </div>
  );
}

function NewsMasthead({
  block,
  totalStories,
  lang,
}: {
  block: NewsEditorialBlock;
  totalStories: number;
  lang: "id" | "en";
}) {
  const edition =
    block.editionLabel ||
    block.eyebrow ||
    (lang === "id" ? "EDISI BERITA / TEKNOLOGI" : "NEWS / TECHNOLOGY EDITION");

  return (
    <header className="relative overflow-hidden border-b-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)]/55 px-4 py-4 sm:px-6 sm:py-5">
      {/* Subtle geometric Memphis masthead ornament — kept clear of topic chips */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -right-6 -top-6 size-20 rounded-full border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] opacity-85"
      />
      <div
        aria-hidden="true"
        className="pointer-events-none absolute right-20 top-3 hidden h-2 w-10 rounded-full bg-[#F04432] sm:block"
      />

      <div className="relative z-10 flex flex-col gap-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1.5 rounded-md border border-[var(--memphis-ink-border)] bg-[#F04432] px-2.5 py-0.5 font-mono text-[10px] font-bold uppercase tracking-[0.14em] text-[#FFFDF7] shadow-[2px_2px_0_var(--memphis-shadow)]">
              <Radio className="size-3" strokeWidth={2.2} />
              <span>{edition}</span>
            </span>
            <span className="inline-flex items-center gap-1 rounded-md border border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-2 py-0.5 font-mono-tabular text-[10px] font-bold uppercase tracking-wider text-[#171717]">
              {totalStories} {lang === "id" ? "Berita" : totalStories === 1 ? "Story" : "Stories"}
            </span>
            {block.generatedAt && (
              <span className="font-mono-tabular text-[10.5px] font-medium text-[var(--text-secondary)]">
                {block.generatedAt}
              </span>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-end justify-between gap-3">
          <div className="min-w-0 max-w-4xl">
            <div className="font-editorial text-[26px] leading-[1.06] tracking-[-0.015em] text-[var(--text-primary)] sm:text-[32px]">
              {block.headline}
            </div>
            {block.summary && block.summary !== block.heroStory.summary && (
              <p className="mt-1 max-w-[78ch] font-sans text-[13px] leading-relaxed text-[var(--text-secondary)]">
                {block.summary}
              </p>
            )}
          </div>

          {block.topics && block.topics.length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {block.topics.map((topic) => (
                <span
                  key={topic}
                  className="rounded-full border border-[var(--border-default)] bg-[var(--surface-1)] px-2.5 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-wider text-[var(--text-secondary)]"
                >
                  {topic}
                </span>
              ))}
            </div>
          )}
        </div>
      </div>
    </header>
  );
}

function NewsAccessBanner({ note, lang }: { note: string; lang: "id" | "en" }) {
  return (
    <div
      role="note"
      className="flex items-start gap-2.5 border-b border-[var(--border-default)] bg-[var(--memphis-mustard-bg)] px-4 py-2.5 text-[12px] text-[var(--text-primary)] sm:px-6"
    >
      <FileSearch className="mt-0.5 size-4 shrink-0 text-[var(--status-warning-text)]" />
      <p className="leading-relaxed">
        <strong className="mr-1.5 font-mono text-[10px] font-bold uppercase tracking-wider">
          {lang === "id" ? "Catatan Akses Sumber:" : "Source Access Note:"}
        </strong>
        {note}
      </p>
    </div>
  );
}

function NewsHeroStory({
  story,
  fallbackSummary,
  lang,
  reduced,
  onPinCard,
}: {
  story: NewsStoryItem;
  fallbackSummary?: string;
  lang: "id" | "en";
  reduced: boolean | null;
  onPinCard?: (card: PinnableCardPayload) => void;
}) {
  const [imgFailed, setImgFailed] = React.useState(false);
  React.useEffect(() => {
    setImgFailed(false);
  }, [story.imageUrl]);

  const hasImage = Boolean(story.imageUrl && !imgFailed);
  const displaySummary =
    story.summary && story.summary !== story.whyItMatters ? story.summary : fallbackSummary && fallbackSummary !== story.whyItMatters ? fallbackSummary : undefined;

  return (
    <motion.section
      aria-label={lang === "id" ? "Berita utama" : "Lead story"}
      initial={reduced ? false : { opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.28, ease: [0.22, 1, 0.36, 1] }}
      className="grid grid-cols-1 border-b-2 border-[var(--memphis-ink-border)] lg:grid-cols-12"
    >
      {/* Left Lead Story Zone */}
      <div className="flex flex-col justify-between gap-4 p-4 sm:p-6 lg:col-span-8">
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-editorial text-[20px] leading-none text-[#F04432]">01</span>
            {story.tag && (
              <span className="rounded-md border border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-2 py-0.5 font-display text-[10px] font-bold uppercase tracking-[0.08em] text-[#171717]">
                {story.tag}
              </span>
            )}
            <NewsVerificationBadge kind={story.evidenceKind} statusText={story.statusText} lang={lang} />
            <AccessBadge level={story.accessLevel} lang={lang} />
            <span className="font-mono text-[11px] font-medium text-[var(--text-secondary)]">
              {story.source}
              {story.date ? ` · ${story.date}` : ""}
            </span>
          </div>

          <h2 className="font-editorial text-[32px] leading-[1.04] tracking-[-0.02em] text-[var(--text-primary)] sm:text-[42px]">
            {story.url ? (
              <a
                href={story.url}
                target="_blank"
                rel="noopener noreferrer"
                className="decoration-[#F04432] decoration-2 underline-offset-4 hover:underline"
              >
                {story.title}
              </a>
            ) : (
              story.title
            )}
          </h2>

          {displaySummary && (
            <p className="max-w-[74ch] font-sans text-[14.5px] leading-[1.65] text-[var(--text-secondary)]">
              {displaySummary}
            </p>
          )}

          <NewsImpactPanel
            whyItMatters={story.whyItMatters}
            impact={story.impact}
            statusText={story.statusText}
            lang={lang}
          />
        </div>

        <div className="flex flex-wrap items-center gap-2 pt-1">
          {story.url && (
            <a
              href={story.url}
              target="_blank"
              rel="noopener noreferrer"
              className="aoi-btn-primary h-9 px-3.5 text-xs"
            >
              <span>{lang === "id" ? "Baca sumber asli" : "Read original source"}</span>
              <ExternalLink className="size-3.5" strokeWidth={2.2} />
            </a>
          )}
          {(story.extraSources ?? []).map((src, i) =>
            src.url ? (
              <a
                key={`${src.label}-${i}`}
                href={src.url}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex h-9 items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 font-mono text-[10.5px] text-[var(--text-secondary)] hover:border-[var(--memphis-ink-border)] hover:text-[var(--text-primary)]"
              >
                <span>{src.label}</span>
                {src.date && <span className="opacity-70">· {src.date}</span>}
                <ExternalLink className="size-3" />
              </a>
            ) : null,
          )}
          {onPinCard && (
            <button
              type="button"
              onClick={() =>
                onPinCard({
                  title: story.title,
                  subtitle: story.whyItMatters || story.summary,
                  tag: story.tag || story.source,
                  imageUrl: hasImage ? story.imageUrl : undefined,
                  sourceUrl: story.url,
                })
              }
              className="aoi-btn-secondary h-9 px-3 text-xs"
            >
              <Pin className="size-3" />
              <span>Pin</span>
            </button>
          )}
        </div>
      </div>

      {/* Right Visual Zone: Authentic Image OR Intentional Typography-Led Editorial Poster */}
      <div className="relative flex flex-col justify-center overflow-hidden border-t-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] lg:col-span-4 lg:border-l-2 lg:border-t-0">
        {hasImage ? (
          <div className="group relative h-full min-h-[220px] w-full overflow-hidden">
            <img
              src={story.imageUrl}
              alt={story.title}
              loading="lazy"
              onError={() => setImgFailed(true)}
              className="h-full w-full object-cover transition-transform duration-500 group-hover:scale-[1.04]"
            />
            <span className="absolute bottom-3 left-3 rounded-md border border-[var(--memphis-ink-border)] bg-[var(--surface-1)]/92 px-2 py-0.5 font-mono text-[10px] font-bold uppercase tracking-wider text-[var(--text-primary)]">
              {story.source}
            </span>
          </div>
        ) : (
          <div
            className="relative flex h-full min-h-[190px] flex-col justify-between p-6 text-[#FFFDF7]"
            style={{
              backgroundColor: "#F04432",
              backgroundImage: "radial-gradient(rgba(23,23,23,0.16) 1.3px, transparent 1.3px)",
              backgroundSize: "14px 14px",
            }}
          >
            <div
              aria-hidden="true"
              className="pointer-events-none absolute -bottom-10 -right-10 size-36 rounded-full border-2 border-[#171717]/25 bg-[#FFD400]/85"
            />
            <div
              aria-hidden="true"
              className="pointer-events-none absolute right-6 top-16 hidden h-3 w-16 rotate-[-12deg] rounded-full border border-[#171717]/40 bg-[#16A995] lg:block"
            />
            <div className="relative z-10 flex items-center justify-between font-mono text-[10px] font-bold uppercase tracking-[0.16em]">
              <span className="rounded border border-[#171717] bg-[#FFFDF7] px-2 py-0.5 text-[#171717]">
                {lang === "id" ? "SOROTAN UTAMA" : "LEAD DISPATCH"}
              </span>
              <span className="opacity-90">{story.date ? story.date.split(",")[0] : "01"}</span>
            </div>
            <div className="relative z-10 my-3 flex flex-col gap-1">
              <div className="font-editorial text-[84px] leading-[0.86] tracking-[-0.04em] text-[#FFFDF7] drop-shadow-[4px_4px_0_#171717] sm:text-[108px]">
                01
              </div>
              {story.tag && (
                <div className="w-fit rounded bg-[#171717] px-2 py-0.5 font-mono text-[10px] font-bold uppercase tracking-[0.14em] text-[#FFD400]">
                  {story.tag}
                </div>
              )}
            </div>
            <div className="relative z-10 flex items-center gap-1.5 font-mono text-[11px] font-semibold">
              <Newspaper className="size-3.5 shrink-0" />
              <span className="truncate">{story.source}</span>
            </div>
          </div>
        )}
      </div>
    </motion.section>
  );
}

function SupportingStoryCard({
  story,
  number,
  accentIdx,
  featuredWide = false,
  headline,
  fallbackSummary,
  reduced,
  lang,
  onPinCard,
}: {
  story: NewsStoryItem;
  number: number;
  accentIdx: number;
  featuredWide?: boolean;
  headline: string;
  fallbackSummary?: string;
  reduced: boolean | null;
  lang: "id" | "en";
  onPinCard?: (card: PinnableCardPayload) => void;
}) {
  const accent = STORY_ACCENTS[accentIdx % STORY_ACCENTS.length];
  const [expanded, setExpanded] = React.useState(featuredWide);
  const hasDetails = Boolean(story.whyItMatters || story.impact || story.statusText || (story.extraSources && story.extraSources.length > 0));
  const articleId = `news-ed:${headline}:${number}:${story.url || story.title}`;
  const numStr = String(number).padStart(2, "0");

  return (
    <motion.article
      initial={reduced ? false : { opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.24, delay: reduced ? 0 : Math.min(0.28, (number - 2) * 0.05) }}
      onMouseEnter={(e) => dispatchArticleHover(e, articleId, story, fallbackSummary || "")}
      onMouseLeave={() => fridayCharacterController.dispatchEvent({ type: "article.hover_leave", articleId })}
      className={cn(
        "group flex flex-col overflow-hidden rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] transition-all duration-150 hover:-translate-y-0.5 hover:border-[var(--memphis-ink-border)] hover:shadow-[3px_3px_0_var(--memphis-shadow)]",
        featuredWide && "md:col-span-full",
      )}
    >
      <div className="h-1.5 w-full shrink-0" style={{ backgroundColor: accent.rule }} aria-hidden="true" />
      <div className={cn("flex flex-1 flex-col gap-3 p-4", featuredWide && "md:flex-row md:items-start md:gap-5 md:p-5")}>
        {/* Editorial Number & Metadata Spine */}
        <div className={cn("flex flex-col gap-2", featuredWide ? "md:w-[44%]" : "flex-1")}>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className={cn("font-editorial text-[26px] leading-none", accent.numColor)}>{numStr}</span>
              <NewsVerificationBadge kind={story.evidenceKind} statusText={story.statusText} lang={lang} />
              <AccessBadge level={story.accessLevel} lang={lang} />
            </div>
            {onPinCard && (
              <button
                type="button"
                onClick={() =>
                  onPinCard({
                    title: story.title,
                    subtitle: story.whyItMatters || story.summary,
                    tag: story.tag || story.source,
                    sourceUrl: story.url,
                  })
                }
                aria-label={`Pin ${story.title}`}
                className="rounded border border-[var(--border-subtle)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-muted)] hover:border-[var(--memphis-ink-border)] hover:text-[var(--text-primary)]"
              >
                Pin
              </button>
            )}
          </div>

          <h3 className={cn("font-editorial leading-[1.12] text-[var(--text-primary)]", featuredWide ? "text-[26px]" : "text-[21px]")}>
            {story.url ? (
              <a
                href={story.url}
                target="_blank"
                rel="noopener noreferrer"
                className="underline-offset-4 hover:underline"
              >
                {story.title}
              </a>
            ) : (
              story.title
            )}
          </h3>

          <div className="flex flex-wrap items-center gap-x-2 gap-y-1 font-mono text-[10.5px] text-[var(--text-muted)]">
            <span className="font-semibold text-[var(--text-secondary)]">{story.source}</span>
            {story.date && <span>· {story.date}</span>}
            {story.tag && (
              <span className="rounded bg-[var(--surface-2)] px-1.5 py-0.5 text-[9.5px] uppercase tracking-wider text-[var(--text-secondary)]">
                {story.tag}
              </span>
            )}
          </div>

          {story.summary && story.summary !== story.whyItMatters && (
            <p className="font-sans text-[12.5px] leading-relaxed text-[var(--text-secondary)]">
              {story.summary}
            </p>
          )}

          {!featuredWide && hasDetails && (
            <button
              type="button"
              onClick={() => setExpanded((p) => !p)}
              aria-expanded={expanded}
              className="mt-auto inline-flex w-fit items-center gap-1 pt-1 font-mono text-[10.5px] font-semibold text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
            >
              <span>{expanded ? (lang === "id" ? "Sembunyikan analisis" : "Hide analysis") : (lang === "id" ? "Lihat dampak & status" : "Show impact & status")}</span>
              {expanded ? <ChevronUp className="size-3.5" /> : <ChevronDown className="size-3.5" />}
            </button>
          )}
        </div>

        {/* Distinct Analysis & Impact Column (Always shown on featuredWide, animated expand on compact cards) */}
        {featuredWide && hasDetails && (
          <div className="flex-1 space-y-2.5 md:border-l md:border-[var(--border-subtle)] md:pl-5">
            <NewsImpactPanel
              whyItMatters={story.whyItMatters}
              impact={story.impact}
              statusText={story.statusText}
              lang={lang}
              compact
            />
            {(story.extraSources ?? []).length > 0 && (
              <div className="flex flex-wrap gap-1.5 pt-1">
                {story.extraSources!.map((s, si) =>
                  s.url ? (
                    <a
                      key={si}
                      href={s.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1 rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2 py-0.5 font-mono text-[10px] text-[var(--text-secondary)] hover:border-[var(--memphis-ink-border)] hover:text-[var(--text-primary)]"
                    >
                      <span>{s.label}</span>
                      {s.date && <span className="opacity-70">· {s.date}</span>}
                      <ExternalLink className="size-2.5" />
                    </a>
                  ) : null,
                )}
              </div>
            )}
          </div>
        )}
      </div>

      {!featuredWide && (
        <AnimatePresence initial={false}>
          {expanded && hasDetails && (
            <motion.div
              initial={reduced ? false : { opacity: 0, height: 0 }}
              animate={{ opacity: 1, height: "auto" }}
              exit={reduced ? undefined : { opacity: 0, height: 0 }}
              transition={{ duration: 0.18 }}
              className="overflow-hidden border-t border-[var(--border-subtle)] bg-[var(--surface-2)]/35 p-3.5"
            >
              <NewsImpactPanel
                whyItMatters={story.whyItMatters}
                impact={story.impact}
                statusText={story.statusText}
                lang={lang}
                compact
              />
            </motion.div>
          )}
        </AnimatePresence>
      )}
    </motion.article>
  );
}

function NewsSupportingStories({
  stories,
  headline,
  fallbackSummary,
  lang,
  reduced,
  onPinCard,
}: {
  stories: NewsStoryItem[];
  headline: string;
  fallbackSummary?: string;
  lang: "id" | "en";
  reduced: boolean | null;
  onPinCard?: (card: PinnableCardPayload) => void;
}) {
  if (stories.length === 0) return null;

  // Varied editorial layouts instead of repeating N identical boxes:
  // - 1–2 stories: asymmetric 2-col split
  // - 3–4 stories (4–5 total briefing!): Story #2 wide horizontal spread + #3–#5 3-col magazine strip
  // - 5+ stories (6–12 total briefing!): #2–#3 featured pair + #4–#6 3-col strip + #7+ compact wire ledger
  const showWideSecond = stories.length >= 3 && stories.length <= 4;
  const featuredPair = stories.length >= 5 ? stories.slice(0, 2) : [];
  const gridStories = showWideSecond ? stories.slice(1) : stories.length >= 5 ? stories.slice(2, 5) : stories;
  const wireStories = stories.length >= 5 ? stories.slice(5) : [];

  return (
    <section
      aria-label={lang === "id" ? "Berita pendukung" : "Supporting stories"}
      className="space-y-4 bg-[var(--surface-inset)]/45 p-4 sm:p-6"
    >
      <MemphisSectionHeader
        title={lang === "id" ? "Edisi Pendukung & Analisis Dampak" : "More Stories & Impact Briefs"}
        count={stories.length}
      />

      {showWideSecond && (
        <SupportingStoryCard
          story={stories[0]}
          number={2}
          accentIdx={0}
          featuredWide
          headline={headline}
          fallbackSummary={fallbackSummary}
          reduced={reduced}
          lang={lang}
          onPinCard={onPinCard}
        />
      )}

      {featuredPair.length > 0 && (
        <div className="grid grid-cols-1 items-start gap-3.5 md:grid-cols-2">
          {featuredPair.map((story, idx) => (
            <SupportingStoryCard
              key={`${story.title}-${idx}`}
              story={story}
              number={idx + 2}
              accentIdx={idx}
              featuredWide={false}
              headline={headline}
              fallbackSummary={fallbackSummary}
              reduced={reduced}
              lang={lang}
              onPinCard={onPinCard}
            />
          ))}
        </div>
      )}

      {gridStories.length > 0 && (
        <div
          className={cn(
            "grid grid-cols-1 items-start gap-3.5",
            gridStories.length === 1
              ? "md:grid-cols-1"
              : gridStories.length === 2
                ? "md:grid-cols-2"
                : "md:grid-cols-2 xl:grid-cols-3",
          )}
        >
          {gridStories.map((story, idx) => {
            const num = showWideSecond ? idx + 3 : stories.length >= 5 ? idx + 4 : idx + 2;
            return (
              <SupportingStoryCard
                key={`${story.title}-${num}`}
                story={story}
                number={num}
                accentIdx={num - 2}
                headline={headline}
                fallbackSummary={fallbackSummary}
                reduced={reduced}
                lang={lang}
                onPinCard={onPinCard}
              />
            );
          })}
        </div>
      )}

      {wireStories.length > 0 && (
        <div className="overflow-hidden rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)]">
          <div className="border-b border-[var(--border-subtle)] bg-[var(--surface-2)]/60 px-4 py-2 font-mono text-[10px] font-bold uppercase tracking-[0.14em] text-[var(--text-secondary)]">
            {lang === "id" ? "Arsip Kilat Tambahan" : "Additional Wire Dispatches"} ({wireStories.length})
          </div>
          <ol className="divide-y divide-[var(--border-subtle)]">
            {wireStories.map((story, idx) => {
              const num = idx + 7;
              return (
                <li key={`${story.title}-${num}`} className="flex flex-wrap items-baseline justify-between gap-2 px-4 py-2.5 text-[12.5px]">
                  <div className="flex min-w-0 flex-1 items-baseline gap-2.5">
                    <span className="font-mono-tabular text-[11px] font-bold text-[var(--text-muted)]">
                      {String(num).padStart(2, "0")}
                    </span>
                    {story.url ? (
                      <a href={story.url} target="_blank" rel="noopener noreferrer" className="truncate font-semibold text-[var(--text-primary)] hover:underline">
                        {story.title}
                      </a>
                    ) : (
                      <span className="truncate font-semibold text-[var(--text-primary)]">{story.title}</span>
                    )}
                  </div>
                  <span className="shrink-0 font-mono text-[10.5px] text-[var(--text-muted)]">
                    {story.source}
                    {story.date ? ` · ${story.date}` : ""}
                  </span>
                </li>
              );
            })}
          </ol>
        </div>
      )}
    </section>
  );
}

function NewsTimeline({
  timeline,
  lang,
}: {
  timeline: NonNullable<NewsEditorialBlock["timeline"]>;
  lang: "id" | "en";
}) {
  const [selectedIdx, setSelectedIdx] = React.useState(0);
  const active = timeline[selectedIdx] ?? timeline[0];

  return (
    <section
      aria-label={lang === "id" ? "Linimasa perkembangan" : "Developing timeline"}
      className="border-t-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)]/30 p-4 sm:px-6"
    >
      <MemphisSectionHeader
        title={lang === "id" ? "Linimasa Perkembangan" : "Developing Story Timeline"}
        count={timeline.length}
      />
      <div
        className={cn(
          "grid gap-2.5",
          timeline.length <= 4
            ? "grid-cols-1 sm:grid-cols-2 lg:grid-cols-4"
            : timeline.length === 5
              ? "grid-cols-1 sm:grid-cols-2 lg:grid-cols-5"
              : "flex overflow-x-auto pb-1",
        )}
      >
        {timeline.map((step, idx) => {
          const isSelected = idx === selectedIdx;
          return (
            <button
              key={`${step.when}-${idx}`}
              type="button"
              onClick={() => setSelectedIdx(idx)}
              aria-pressed={isSelected}
              className={cn(
                "rounded-xl border p-3 text-left transition-all",
                timeline.length > 5 && "w-56 shrink-0",
                isSelected
                  ? "border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] shadow-[3px_3px_0_var(--memphis-shadow)]"
                  : "border-[var(--border-default)] bg-[var(--surface-1)]/70 hover:border-[var(--memphis-ink-border)]",
              )}
            >
              <div className="flex items-center gap-1.5 font-mono text-[10.5px] font-bold text-[#F04432]">
                <span className={cn("size-2 rounded-full", isSelected ? "bg-[#F04432]" : "bg-[var(--border-strong)]")} aria-hidden="true" />
                <span>{step.when}</span>
              </div>
              <div className="mt-1 font-display text-[12.5px] font-bold text-[var(--text-primary)]">
                {step.title}
              </div>
              {step.detail && (
                <p className="mt-0.5 line-clamp-2 font-sans text-[11.5px] leading-snug text-[var(--text-secondary)]">
                  {step.detail}
                </p>
              )}
            </button>
          );
        })}
      </div>
      {active && (active.detail || active.source) && (
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] px-3.5 py-2 text-[12px]">
          <span className="text-[var(--text-primary)]">
            <strong className="mr-1.5 font-mono text-[10.5px] text-[#F04432]">{active.when}:</strong>
            {active.detail || active.title}
          </span>
          {active.url ? (
            <a href={active.url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 font-mono text-[10.5px] font-semibold text-[var(--status-info-text)] hover:underline">
              <span>{active.source || "Source"}</span>
              <ExternalLink className="size-3" />
            </a>
          ) : active.source ? (
            <span className="font-mono text-[10.5px] text-[var(--text-muted)]">{active.source}</span>
          ) : null}
        </div>
      )}
    </section>
  );
}

function NewsSourceList({
  sources,
  lang,
}: {
  sources: EditorialSourceRef[];
  lang: "id" | "en";
}) {
  if (sources.length === 0) return null;
  return (
    <section
      aria-label={lang === "id" ? "Daftar sumber & verifikasi" : "Sources & verification"}
      className="border-t-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)]/40 p-4 sm:px-6"
    >
      <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
        <span className="font-mono text-[10.5px] font-bold uppercase tracking-[0.14em] text-[var(--text-secondary)]">
          {lang === "id" ? "Sumber Asli & Status Akses" : "Original Sources & Access"} ({sources.length})
        </span>
        <span className="font-sans text-[11px] text-[var(--text-muted)]">
          {sources.length <= 1
            ? lang === "id"
              ? "1 sumber terverifikasi — bukan konsensus banyak media."
              : "Single verified source — not multi-source consensus."
            : lang === "id"
              ? "Fakta sumber dipisahkan dari analisis dampak."
              : "Source facts separated from impact analysis."}
        </span>
      </div>
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
        {sources.map((src, idx) => (
          <div
            key={`${src.label}-${idx}`}
            className="flex items-start justify-between gap-2 rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] px-3 py-2 text-[11.5px]"
          >
            <div className="min-w-0 flex-1 space-y-0.5">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="font-display font-bold text-[var(--text-primary)]">{src.label}</span>
                {src.accessLevel && <AccessBadge level={src.accessLevel} lang={lang} />}
              </div>
              {src.articleTitle && (
                <div className="truncate text-[11px] text-[var(--text-secondary)]" title={src.articleTitle}>
                  {src.articleTitle}
                </div>
              )}
              {src.date && (
                <div className="font-mono-tabular text-[10px] text-[var(--text-muted)]">{src.date}</div>
              )}
            </div>
            {src.url && (
              <a
                href={src.url}
                target="_blank"
                rel="noopener noreferrer"
                aria-label={`Open ${src.label}`}
                className="shrink-0 rounded-md border border-[var(--border-default)] bg-[var(--surface-2)] p-1.5 text-[var(--text-secondary)] hover:border-[var(--memphis-ink-border)] hover:text-[var(--text-primary)]"
              >
                <ExternalLink className="size-3.5" />
              </a>
            )}
          </div>
        ))}
      </div>
    </section>
  );
}

export function NewsEditorialCard({
  block,
  onPinCard,
  onSendPrompt,
}: {
  block: NewsEditorialBlock;
  onPinCard?: (card: PinnableCardPayload) => void;
  onSendPrompt?: (prompt: string) => void;
}) {
  const reduced = useReducedMotion();
  const lang = block.language === "en" ? "en" : "id";
  const totalStories = 1 + (block.stories?.length ?? 0);
  const allSources: EditorialSourceRef[] = React.useMemo(() => {
    if (block.sources && block.sources.length > 0) return block.sources;
    const derived: EditorialSourceRef[] = [];
    for (const s of [block.heroStory, ...(block.stories ?? [])]) {
      derived.push({
        label: s.source,
        url: s.url,
        date: s.date,
        articleTitle: s.articleTitle || s.title,
        accessLevel: s.accessLevel,
      });
    }
    return derived;
  }, [block.sources, block.heroStory, block.stories]);

  const showSnippetBanner = Boolean(
    block.accessNote ||
      [block.heroStory, ...(block.stories ?? [])].some((s) => s.accessLevel === "snippet"),
  );
  const bannerNote =
    block.accessNote ||
    (lang === "id"
      ? "Sebagian berita berasal dari snippet judul & tanggal hasil pencarian — isi artikel penuh belum diakses."
      : "Some items come from search headlines and snippets only — full article bodies were not fetched.");

  return (
    <RichResponseShell category="news" ariaLabel={block.headline} testId="news-editorial-card">
      <NewsMasthead block={block} totalStories={totalStories} lang={lang} />
      {showSnippetBanner && <NewsAccessBanner note={bannerNote} lang={lang} />}
      <NewsHeroStory
        story={block.heroStory}
        fallbackSummary={block.summary}
        lang={lang}
        reduced={reduced}
        onPinCard={onPinCard}
      />
      <NewsSupportingStories
        stories={block.stories ?? []}
        headline={block.headline}
        fallbackSummary={block.summary}
        lang={lang}
        reduced={reduced}
        onPinCard={onPinCard}
      />
      {block.timeline && block.timeline.length > 0 && (
        <NewsTimeline timeline={block.timeline} lang={lang} />
      )}
      <NewsSourceList sources={allSources} lang={lang} />
      <FollowUpChips prompts={block.follow_ups} onSendPrompt={onSendPrompt} />
    </RichResponseShell>
  );
}

export default NewsEditorialCard;
