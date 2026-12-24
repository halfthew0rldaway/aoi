import * as React from "react";
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import {
  ArrowLeft,
  ArrowRight,
  ArrowUpRight,
  ChevronDown,
  ChevronUp,
  ExternalLink,
  MessageSquare,
  Pin,
} from "lucide-react";

import { fridayCharacterController } from "@/character/controller";
import type { PinnableCardPayload } from "@/components/chat/AdaptiveResponseBlocks";
import { RichResponseShell } from "@/components/chat/editorial/primitives";
import type {
  EditorialSourceRef,
  NewsEditorialBlock,
  NewsEvidenceKind,
  NewsStoryItem,
} from "@/components/chat/editorial/types";
import { cn } from "@/lib/utils";

const ACCENT_PALETTE = [
  { hex: "#315BEA", ink: "text-[#315BEA] dark:text-[#7FA0FF]", wash: "var(--memphis-cobalt-bg)" },
  { hex: "#16A995", ink: "text-[#0F7F70] dark:text-[#5CDAC6]", wash: "var(--memphis-teal-bg)" },
  { hex: "#F04432", ink: "text-[#C72F1F] dark:text-[#FF7F70]", wash: "var(--memphis-coral-bg)" },
  { hex: "#D4A800", ink: "text-[#8A6D00] dark:text-[#FFD400]", wash: "var(--memphis-mustard-bg)" },
] as const;

type SlideVariant = "image-lead" | "data-split" | "pull-quote" | "numbered-feature" | "editorial-note";

/** Extract ONE authentic quantitative headline metric (never fabricated; skips date ranges like 2026/2027). */
function extractHeadlineStat(story: NewsStoryItem): { value: string; context: string } | null {
  const text = story.title;
  const patterns: Array<[RegExp, string]> = [
    [/(\$[\d.,]+\s*(?:miliar|billion|triliun|trillion|juta|million|[BMTK])?)/i, "Nilai / Investasi"],
    [/([+-]?\d+(?:[.,]\d+)?%)/, "Pergerakan"],
    [/(\b\d+(?:[.,]\d+)?x\b)/i, "Perbandingan"],
    [/^(\d{2,4})\s+[A-Za-z]+/, "Skala Laporan"],
    [/\b(?:sampai|hingga|through|until)\s+(20[2-3]\d)\b(?![/-]\d)/i, "Target Tahun"],
  ];
  for (const [re, fallback] of patterns) {
    const m = text.match(re);
    if (m && m[1]) {
      const value = m[1].replace(/\s+miliar/i, "M").replace(/\s+billion/i, "B").trim();
      if (value.length <= 10) {
        return { value, context: fallback };
      }
    }
  }
  return null;
}

function chooseSlideVariant(
  story: NewsStoryItem,
  idx: number,
  hasLiveImage: boolean,
  prevVariant: SlideVariant | null,
): SlideVariant {
  if (hasLiveImage) return "image-lead";
  const hasStat = Boolean(extractHeadlineStat(story));
  const pool: SlideVariant[] = [
    ...(hasStat ? (["data-split"] as SlideVariant[]) : []),
    ...(story.whyItMatters ? (["pull-quote"] as SlideVariant[]) : []),
    "numbered-feature",
    "editorial-note",
  ];
  const preferredOrder: SlideVariant[] =
    idx % 4 === 0
      ? ["data-split", "pull-quote", "numbered-feature", "editorial-note"]
      : idx % 4 === 1
        ? ["numbered-feature", "pull-quote", "editorial-note", "data-split"]
        : idx % 4 === 2
          ? ["pull-quote", "data-split", "editorial-note", "numbered-feature"]
          : ["data-split", "editorial-note", "numbered-feature", "pull-quote"];
  const picked = preferredOrder.find((v) => pool.includes(v) && v !== prevVariant);
  return picked ?? preferredOrder.find((v) => pool.includes(v)) ?? "editorial-note";
}

function statusMeta(
  kind: NewsEvidenceKind | undefined,
  lang: "id" | "en",
): { dot: string; label: string } {
  switch (kind) {
    case "confirmed":
      return { dot: "#16A995", label: lang === "id" ? "Terkonfirmasi" : "Confirmed" };
    case "analysis":
      return { dot: "#315BEA", label: lang === "id" ? "Berkembang" : "Developing" };
    case "allegation":
      return { dot: "#D4A800", label: lang === "id" ? "Klaim" : "Allegation" };
    case "speculation":
      return { dot: "#F04432", label: lang === "id" ? "Spekulasi" : "Speculation" };
    default:
      return { dot: "#16A995", label: lang === "id" ? "Dilaporkan" : "Reported" };
  }
}

function StatusInline({
  kind,
  accessLevel,
  lang,
}: {
  kind?: NewsEvidenceKind;
  accessLevel?: "snippet" | "full_article";
  lang: "id" | "en";
}) {
  const st = statusMeta(kind, lang);
  return (
    <span className="inline-flex items-center gap-2 font-mono text-[10px] font-semibold uppercase tracking-[0.12em] text-[var(--text-secondary)]">
      <span className="inline-flex items-center gap-1.5">
        <span className="size-1.5 rounded-full" style={{ backgroundColor: st.dot }} aria-hidden="true" />
        <span>{st.label}</span>
      </span>
      {accessLevel && (
        <>
          <span aria-hidden="true" className="text-[var(--border-strong)]">
            /
          </span>
          <span className="text-[var(--text-muted)]">
            {accessLevel === "full_article"
              ? lang === "id"
                ? "Artikel Penuh"
                : "Full Article"
              : "Snippet"}
          </span>
        </>
      )}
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

/* ------------------------------------------------------------------ */
/* A. Compact Publication Masthead (NOT a dashboard toolbar)          */
/* ------------------------------------------------------------------ */
function EditorialMasthead({
  block,
  totalStories,
  lang,
  activeTopic,
  topics,
  onSelectTopic,
}: {
  block: NewsEditorialBlock;
  totalStories: number;
  lang: "id" | "en";
  activeTopic: string;
  topics: string[];
  onSelectTopic: (topic: string) => void;
}) {
  const edition =
    block.editionLabel ||
    block.eyebrow ||
    (lang === "id" ? "NEWS / TECHNOLOGY EDITION" : "NEWS / TECHNOLOGY EDITION");

  return (
    <header className="relative border-b-2 border-[var(--memphis-ink-border)] px-5 py-3.5 sm:px-8 sm:py-4">
      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
        <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
          {/* Subtle geometric Memphis emblem */}
          <span aria-hidden="true" className="inline-flex items-center gap-1">
            <span className="size-2.5 rounded-full bg-[#F04432]" />
            <span className="size-2.5 rotate-45 bg-[#FFD400]" />
            <span className="h-2.5 w-1.5 rounded-sm bg-[#315BEA]" />
          </span>
          <span className="font-mono text-[10.5px] font-bold uppercase tracking-[0.18em] text-[var(--text-primary)]">
            {edition}
          </span>
          {block.generatedAt && (
            <>
              <span aria-hidden="true" className="text-[var(--border-strong)]">
                ·
              </span>
              <span className="font-mono-tabular text-[10.5px] text-[var(--text-muted)]">
                {block.generatedAt}
              </span>
            </>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
          <span className="font-editorial italic text-[17px] leading-none text-[var(--text-secondary)]">
            {totalStories}{" "}
            {lang === "id" ? "Berita" : totalStories === 1 ? "Story" : "Stories"}
          </span>
        </div>
      </div>

      {/* Topic underlined navigation for multi-story briefings (acts as filter on 6+ stories) */}
      {topics.length > 0 && (
        <nav
          aria-label={lang === "id" ? "Kategori edisi" : "Edition topics"}
          className="mt-2.5 flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-[var(--border-subtle)] pt-2"
        >
          {totalStories >= 6 ? (
            <>
              {[lang === "id" ? "Semua" : "All", ...topics].map((topic) => {
                const isAll = topic === (lang === "id" ? "Semua" : "All");
                const selected = isAll ? activeTopic === "__all__" : activeTopic === topic;
                return (
                  <button
                    key={topic}
                    type="button"
                    onClick={() => onSelectTopic(isAll ? "__all__" : topic)}
                    aria-pressed={selected}
                    className={cn(
                      "border-b-2 pb-0.5 font-mono text-[10px] font-semibold uppercase tracking-[0.13em] transition-colors",
                      selected
                        ? "border-[#F04432] text-[var(--text-primary)]"
                        : "border-transparent text-[var(--text-muted)] hover:text-[var(--text-primary)]",
                    )}
                  >
                    {topic}
                  </button>
                );
              })}
            </>
          ) : (
            topics.map((topic) => (
              <span
                key={topic}
                className="font-mono text-[10px] uppercase tracking-[0.14em] text-[var(--text-muted)]"
              >
                #{topic}
              </span>
            ))
          )}
        </nav>
      )}
    </header>
  );
}

/* ------------------------------------------------------------------ */
/* B. Magazine Cover Lead Feature (ZERO giant empty color boxes)      */
/* ------------------------------------------------------------------ */
function CoverLeadFeature({
  block,
  story,
  lang,
  reduced,
  compactSplit = false,
  onPinCard,
  onSendPrompt,
}: {
  block: NewsEditorialBlock;
  story: NewsStoryItem;
  lang: "id" | "en";
  reduced: boolean | null;
  compactSplit?: boolean;
  onPinCard?: (card: PinnableCardPayload) => void;
  onSendPrompt?: (prompt: string) => void;
}) {
  const [imgFailed, setImgFailed] = React.useState(false);
  React.useEffect(() => setImgFailed(false), [story.imageUrl]);

  const hasImage = Boolean(story.imageUrl && !imgFailed);
  const dek =
    story.summary && story.summary !== story.whyItMatters
      ? story.summary
      : block.summary && block.summary !== story.whyItMatters
        ? block.summary
        : undefined;
  const coverStat = !hasImage ? extractHeadlineStat(story) : null;

  return (
    <motion.section
      aria-label={lang === "id" ? "Berita utama" : "Lead story"}
      initial={reduced ? false : { opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.32, ease: [0.22, 1, 0.36, 1] }}
      className={cn(
        "relative grid grid-cols-1 border-b border-[var(--border-default)]",
        compactSplit ? "border-b-0" : "lg:grid-cols-12",
      )}
    >
      {/* Left Cover Typography Column */}
      <div
        className={cn(
          "relative flex flex-col justify-between gap-5 overflow-hidden px-5 py-6 sm:px-8 sm:py-8",
          !compactSplit && (hasImage ? "lg:col-span-7" : "lg:col-span-8"),
        )}
      >
        {/* Subtle oversized editorial issue numeral as background typographic texture */}
        <span
          aria-hidden="true"
          className="pointer-events-none absolute right-6 top-3 select-none font-editorial text-[120px] leading-[0.8] tracking-[-0.05em] text-[var(--text-primary)] opacity-[0.04] sm:text-[168px]"
        >
          01
        </span>

        <div className="relative z-10 space-y-4">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
            {story.tag && (
              <span className="border-b-2 border-[#FFD400] pb-0.5 font-mono text-[10px] font-bold uppercase tracking-[0.14em] text-[var(--text-primary)]">
                {story.tag}
              </span>
            )}
            <span className="font-mono text-[11px] font-semibold text-[var(--text-primary)]">
              {story.source}
            </span>
            {story.date && (
              <span className="font-mono-tabular text-[11px] text-[var(--text-muted)]">
                {story.date}
              </span>
            )}
            <StatusInline kind={story.evidenceKind} accessLevel={story.accessLevel} lang={lang} />
          </div>

          <h2
            className={cn(
              "font-editorial tracking-[-0.024em] text-[var(--text-primary)]",
              compactSplit
                ? "text-[30px] leading-[1.03] sm:text-[38px]"
                : "text-[34px] leading-[1.0] sm:text-[48px] xl:text-[54px]",
            )}
          >
            {story.url ? (
              <a
                href={story.url}
                target="_blank"
                rel="noopener noreferrer"
                className="decoration-[#F04432] decoration-[2.5px] underline-offset-[6px] hover:underline"
              >
                {story.title}
              </a>
            ) : (
              story.title
            )}
          </h2>

          {dek && (
            <p className="max-w-[64ch] font-sans text-[15px] leading-[1.68] text-[var(--text-secondary)] sm:text-[15.5px]">
              {dek}
            </p>
          )}

          {compactSplit && (story.whyItMatters || story.impact || story.statusText) && (
            <div className="space-y-2.5 border-t border-[var(--border-subtle)] pt-3">
              {story.whyItMatters && (
                <div>
                  <span className="font-mono text-[9.5px] font-bold uppercase tracking-[0.16em] text-[#C72F1F] dark:text-[#FF8577]">
                    {lang === "id" ? "Kenapa Penting" : "Why It Matters"}
                  </span>
                  <blockquote className="mt-0.5 border-l-2 border-[#F04432] pl-3 font-editorial italic text-[19px] leading-snug text-[var(--text-primary)]">
                    “{story.whyItMatters}”
                  </blockquote>
                </div>
              )}
              {story.impact && (
                <p className="font-sans text-[13px] leading-relaxed text-[var(--text-secondary)]">
                  {story.impact}
                </p>
              )}
              {story.statusText && (
                <p className="font-mono text-[11px] text-[var(--text-muted)]">{story.statusText}</p>
              )}
            </div>
          )}
        </div>

        {/* Clean editorial action row — zero pill clutter */}
        <div className="relative z-10 flex flex-wrap items-center gap-x-5 gap-y-2 border-t border-[var(--border-subtle)] pt-3.5 text-[12px]">
          {story.url && (
            <a
              href={story.url}
              target="_blank"
              rel="noopener noreferrer"
              className="group inline-flex items-center gap-1.5 font-display font-bold text-[var(--text-primary)] decoration-[#F04432] decoration-2 underline-offset-4 hover:underline"
            >
              <span>{lang === "id" ? "Baca sumber asli" : "Read original source"}</span>
              <ArrowUpRight className="size-3.5 text-[#F04432] transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5" />
            </a>
          )}
          {onSendPrompt && (
            <button
              type="button"
              onClick={() =>
                onSendPrompt(
                  lang === "id"
                    ? `Bahas lebih dalam soal berita ini: "${story.title}"`
                    : `Dive deeper into this story: "${story.title}"`,
                )
              }
              className="inline-flex items-center gap-1 font-mono text-[11px] font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
            >
              <MessageSquare className="size-3" />
              <span>{lang === "id" ? "Bedah lebih lanjut" : "Ask follow-up"}</span>
            </button>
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
              className="inline-flex items-center gap-1 font-mono text-[11px] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
            >
              <Pin className="size-3" />
              <span>Pin</span>
            </button>
          )}
          {(story.extraSources ?? []).map((src, i) =>
            src.url ? (
              <a
                key={`${src.label}-${i}`}
                href={src.url}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 font-mono text-[10.5px] text-[var(--text-muted)] underline-offset-4 hover:text-[var(--text-primary)] hover:underline"
              >
                <span>+ {src.label}</span>
                {src.date && <span>({src.date})</span>}
              </a>
            ) : null,
          )}
        </div>
      </div>

      {/* Right Column: Authentic Photo OR Editorial Pull-Quote Commentary Column (zero dead blocks!) */}
      {!compactSplit && (
        <aside
          className={cn(
            "relative flex flex-col justify-between border-t border-[var(--border-default)] lg:border-l lg:border-t-0",
            hasImage
              ? "lg:col-span-5"
              : "bg-[var(--memphis-coral-bg)]/45 px-5 py-6 sm:px-7 sm:py-8 lg:col-span-4",
          )}
        >
          {hasImage ? (
            <div className="group relative flex h-full min-h-[260px] flex-col overflow-hidden">
              <div className="relative flex-1 overflow-hidden">
                <img
                  src={story.imageUrl}
                  alt={story.title}
                  loading="lazy"
                  onError={() => setImgFailed(true)}
                  className="h-full w-full object-cover transition-transform duration-700 ease-out group-hover:scale-[1.03]"
                />
              </div>
              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-subtle)] bg-[var(--surface-2)]/70 px-4 py-2 font-mono text-[10px] text-[var(--text-secondary)]">
                <span className="font-semibold">{story.source}</span>
                {story.whyItMatters && (
                  <span className="line-clamp-1 max-w-[38ch] text-[var(--text-muted)]">
                    {story.whyItMatters}
                  </span>
                )}
              </div>
            </div>
          ) : (
            <div className="flex h-full flex-col justify-between gap-6">
              {/* Top: Real Pull-Quote Editorial Annotation */}
              <div className="space-y-2.5">
                <div className="flex items-center justify-between">
                  <span className="font-mono text-[9.5px] font-bold uppercase tracking-[0.18em] text-[#C72F1F] dark:text-[#FF8577]">
                    {lang === "id" ? "Catatan Redaksi · Kenapa Penting" : "Editorial Note · Why It Matters"}
                  </span>
                  {coverStat && (
                    <span className="font-editorial text-[22px] leading-none text-[#F04432]">
                      {coverStat.value}
                    </span>
                  )}
                </div>

                {story.whyItMatters ? (
                  <blockquote className="relative pl-4">
                    <span
                      aria-hidden="true"
                      className="absolute -left-1 -top-2 font-editorial text-[42px] leading-none text-[#F04432]"
                    >
                      “
                    </span>
                    <p className="font-editorial italic text-[20px] leading-[1.32] text-[var(--text-primary)] sm:text-[22px]">
                      {story.whyItMatters}
                    </p>
                  </blockquote>
                ) : (
                  <p className="font-sans text-[13px] leading-relaxed text-[var(--text-secondary)]">
                    {lang === "id"
                      ? "Analisis lanjutan belum tersedia dari snippet yang diambil."
                      : "Further commentary is not available from the retrieved snippet."}
                  </p>
                )}
              </div>

              {/* Bottom: Hairline-divided Impact & Status Footnote (not boxes!) */}
              <div className="space-y-3 border-t border-[var(--memphis-ink-border)]/25 pt-4">
                {story.impact && (
                  <div>
                    <div className="font-mono text-[9.5px] font-bold uppercase tracking-[0.16em] text-[#315BEA] dark:text-[#86A6FF]">
                      {lang === "id" ? "Dampak Praktis" : "Practical Impact"}
                    </div>
                    <p className="mt-1 font-sans text-[13px] leading-[1.58] text-[var(--text-primary)]">
                      {story.impact}
                    </p>
                  </div>
                )}
                {story.statusText && (
                  <p className="border-l-2 border-[#FFD400] pl-2.5 font-mono text-[11px] leading-snug text-[var(--text-secondary)]">
                    {story.statusText}
                  </p>
                )}
              </div>
            </div>
          )}
        </aside>
      )}
    </motion.section>
  );
}

/* ------------------------------------------------------------------ */
/* Inline Analysis Strip for Image-Led Hero (only when hero has photo)*/
/* ------------------------------------------------------------------ */
function HeroPhotoAnalysisBand({ story, lang }: { story: NewsStoryItem; lang: "id" | "en" }) {
  if (!story.whyItMatters && !story.impact && !story.statusText) return null;
  return (
    <div className="grid grid-cols-1 gap-4 border-b border-[var(--border-default)] bg-[var(--surface-2)]/35 px-5 py-4 sm:px-8 md:grid-cols-12">
      {story.whyItMatters && (
        <div className="md:col-span-5">
          <div className="font-mono text-[9.5px] font-bold uppercase tracking-[0.16em] text-[#C72F1F] dark:text-[#FF8577]">
            {lang === "id" ? "Kenapa Penting" : "Why It Matters"}
          </div>
          <p className="mt-1 font-editorial italic text-[19px] leading-[1.35] text-[var(--text-primary)]">
            “{story.whyItMatters}”
          </p>
        </div>
      )}
      {story.impact && (
        <div className={cn("md:border-l md:border-[var(--border-subtle)] md:pl-5", story.whyItMatters ? "md:col-span-4" : "md:col-span-8")}>
          <div className="font-mono text-[9.5px] font-bold uppercase tracking-[0.16em] text-[#315BEA] dark:text-[#86A6FF]">
            {lang === "id" ? "Dampak" : "Impact"}
          </div>
          <p className="mt-1 font-sans text-[13px] leading-relaxed text-[var(--text-primary)]">
            {story.impact}
          </p>
        </div>
      )}
      {story.statusText && (
        <div className="md:col-span-3 md:border-l md:border-[var(--border-subtle)] md:pl-5">
          <div className="font-mono text-[9.5px] font-bold uppercase tracking-[0.16em] text-[var(--text-muted)]">
            Status
          </div>
          <p className="mt-1 font-mono text-[11.5px] leading-snug text-[var(--text-secondary)]">
            {story.statusText}
          </p>
        </div>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* C. Individual Editorial Slide (5 Distinct Art-Directed Variants)   */
/* ------------------------------------------------------------------ */
function StorySlide({
  story,
  issueNum,
  index,
  variant,
  headline,
  fallbackSummary,
  lang,
  reduced,
  onPinCard,
  onSendPrompt,
  isExpanded,
  onToggleExpand,
  isActive,
}: {
  story: NewsStoryItem;
  issueNum: number;
  index: number;
  variant: SlideVariant;
  headline: string;
  fallbackSummary?: string;
  lang: "id" | "en";
  reduced: boolean | null;
  onPinCard?: (card: PinnableCardPayload) => void;
  onSendPrompt?: (prompt: string) => void;
  isExpanded: boolean;
  onToggleExpand: () => void;
  isActive: boolean;
}) {
  const [imgFailed, setImgFailed] = React.useState(false);
  React.useEffect(() => setImgFailed(false), [story.imageUrl]);

  const accent = ACCENT_PALETTE[index % ACCENT_PALETTE.length];
  const hasLiveImage = Boolean(story.imageUrl && !imgFailed);
  const resolvedVariant: SlideVariant = variant === "image-lead" && !hasLiveImage ? "numbered-feature" : variant;
  const stat = resolvedVariant === "data-split" ? extractHeadlineStat(story) : null;
  const numStr = String(issueNum).padStart(2, "0");
  const hasMore = Boolean(story.whyItMatters || story.impact || story.statusText || (story.extraSources?.length ?? 0) > 0);
  const articleId = `news-mag:${headline}:${issueNum}:${story.url || story.title}`;

  return (
    <article
      data-testid={`news-slide-${issueNum}`}
      data-variant={resolvedVariant}
      onMouseEnter={(e) => dispatchArticleHover(e, articleId, story, fallbackSummary || "")}
      onMouseLeave={() => fridayCharacterController.dispatchEvent({ type: "article.hover_leave", articleId })}
      className={cn(
        "group relative flex h-full shrink-0 snap-start flex-col justify-between overflow-hidden border-r border-[var(--border-default)] transition-opacity duration-300",
        resolvedVariant === "pull-quote" ? "bg-[var(--surface-2)]/55" : "bg-transparent",
        isActive ? "opacity-100" : "opacity-80 hover:opacity-100",
        "w-[88%] sm:w-[74%] lg:w-[66%]",
      )}
    >
      {/* Top editorial color hairline */}
      <div className="h-1 w-full shrink-0" style={{ backgroundColor: accent.hex }} aria-hidden="true" />

      <div className="flex flex-1 flex-col justify-between gap-4 p-5 sm:p-7">
        {/* Slide Header Meta */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
            <span className={cn("font-editorial text-[24px] leading-none", accent.ink)}>
              {numStr}
            </span>
            {story.tag && (
              <span className="font-mono text-[10px] font-bold uppercase tracking-[0.14em] text-[var(--text-secondary)]">
                {story.tag}
              </span>
            )}
            <span className="font-mono text-[10.5px] font-semibold text-[var(--text-primary)]">
              {story.source}
            </span>
            {story.date && (
              <span className="font-mono-tabular text-[10.5px] text-[var(--text-muted)]">
                · {story.date}
              </span>
            )}
          </div>
          <StatusInline kind={story.evidenceKind} accessLevel={story.accessLevel} lang={lang} />
        </div>

        {/* Distinct Composition per Slide Variant */}
        {resolvedVariant === "image-lead" && hasLiveImage && (
          <div className="grid grid-cols-1 gap-4 md:grid-cols-12 md:items-center">
            <div className="aspect-[16/10] overflow-hidden rounded-lg md:col-span-5">
              <img
                src={story.imageUrl}
                alt={story.title}
                loading="lazy"
                onError={() => setImgFailed(true)}
                className="h-full w-full object-cover transition-transform duration-500 group-hover:scale-[1.04]"
              />
            </div>
            <div className="space-y-2 md:col-span-7">
              <h3 className="font-editorial text-[26px] leading-[1.08] text-[var(--text-primary)] sm:text-[30px]">
                {story.url ? (
                  <a href={story.url} target="_blank" rel="noopener noreferrer" className="underline-offset-4 hover:underline">
                    {story.title}
                  </a>
                ) : (
                  story.title
                )}
              </h3>
              {story.summary && (
                <p className="font-sans text-[13px] leading-relaxed text-[var(--text-secondary)]">
                  {story.summary}
                </p>
              )}
            </div>
          </div>
        )}

        {resolvedVariant === "data-split" && stat && (
          <div className="grid grid-cols-1 gap-5 sm:grid-cols-12 sm:items-end">
            <div className="sm:col-span-8 space-y-2.5">
              <h3 className="font-editorial text-[26px] leading-[1.08] text-[var(--text-primary)] sm:text-[32px]">
                {story.url ? (
                  <a href={story.url} target="_blank" rel="noopener noreferrer" className="underline-offset-4 hover:underline">
                    {story.title}
                  </a>
                ) : (
                  story.title
                )}
              </h3>
              {story.summary && story.summary !== story.whyItMatters && (
                <p className="max-w-[54ch] font-sans text-[13px] leading-relaxed text-[var(--text-secondary)]">
                  {story.summary}
                </p>
              )}
            </div>
            <div className="flex flex-col sm:col-span-4 sm:items-end sm:border-l sm:border-[var(--border-subtle)] sm:pl-4 sm:text-right">
              <span className="font-mono text-[9.5px] font-bold uppercase tracking-[0.16em] text-[var(--text-muted)]">
                {stat.context}
              </span>
              <span
                className="font-editorial text-[48px] leading-[0.9] tracking-[-0.03em] sm:text-[56px]"
                style={{ color: accent.hex }}
              >
                {stat.value}
              </span>
            </div>
          </div>
        )}

        {resolvedVariant === "pull-quote" && (
          <div className="grid grid-cols-1 gap-5 md:grid-cols-12">
            <div className="space-y-2 md:col-span-6">
              <h3 className="font-editorial text-[26px] leading-[1.08] text-[var(--text-primary)] sm:text-[30px]">
                {story.url ? (
                  <a href={story.url} target="_blank" rel="noopener noreferrer" className="underline-offset-4 hover:underline">
                    {story.title}
                  </a>
                ) : (
                  story.title
                )}
              </h3>
              {story.statusText && (
                <p className="border-l-2 pl-2.5 font-mono text-[11px] text-[var(--text-secondary)]" style={{ borderColor: accent.hex }}>
                  {story.statusText}
                </p>
              )}
            </div>
            <div className="md:col-span-6 md:border-l md:border-[var(--border-subtle)] md:pl-5">
              <blockquote className="font-editorial italic text-[20px] leading-[1.32] text-[var(--text-primary)]">
                “{story.whyItMatters || story.summary}”
              </blockquote>
              {story.impact && (
                <p className="mt-2 font-sans text-[12.5px] leading-relaxed text-[var(--text-secondary)]">
                  <strong className="font-mono text-[10px] uppercase tracking-wider text-[var(--text-primary)]">
                    {lang === "id" ? "Dampak: " : "Impact: "}
                  </strong>
                  {story.impact}
                </p>
              )}
            </div>
          </div>
        )}

        {resolvedVariant === "numbered-feature" && (
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-12">
            <div className="space-y-2 sm:col-span-7">
              <h3 className="font-editorial text-[26px] leading-[1.08] text-[var(--text-primary)] sm:text-[31px]">
                {story.url ? (
                  <a href={story.url} target="_blank" rel="noopener noreferrer" className="underline-offset-4 hover:underline">
                    {story.title}
                  </a>
                ) : (
                  story.title
                )}
              </h3>
              {story.summary && story.summary !== story.whyItMatters && (
                <p className="font-sans text-[13px] leading-relaxed text-[var(--text-secondary)]">
                  {story.summary}
                </p>
              )}
            </div>
            <ol className="space-y-2 text-[12.5px] sm:col-span-5 sm:border-l sm:border-[var(--border-subtle)] sm:pl-4">
              {story.whyItMatters && (
                <li className="flex gap-2">
                  <span className="font-mono text-[10px] font-bold text-[#F04432]">01</span>
                  <span className="leading-snug text-[var(--text-primary)]">{story.whyItMatters}</span>
                </li>
              )}
              {story.impact && (
                <li className="flex gap-2">
                  <span className="font-mono text-[10px] font-bold text-[#315BEA]">02</span>
                  <span className="leading-snug text-[var(--text-secondary)]">{story.impact}</span>
                </li>
              )}
            </ol>
          </div>
        )}

        {resolvedVariant === "editorial-note" && (
          <div className="space-y-2.5">
            <h3 className="max-w-[34ch] font-editorial text-[27px] leading-[1.08] text-[var(--text-primary)] sm:text-[32px]">
              {story.url ? (
                <a href={story.url} target="_blank" rel="noopener noreferrer" className="underline-offset-4 hover:underline">
                  {story.title}
                </a>
              ) : (
                story.title
              )}
            </h3>
            {(story.whyItMatters || story.summary) && (
              <p className="max-w-[60ch] font-sans text-[13.5px] leading-relaxed text-[var(--text-secondary)]">
                {story.whyItMatters || story.summary}
              </p>
            )}
          </div>
        )}

        {/* Expandable Deep Analysis Annotation (open hairline, never boxed card!) */}
        <AnimatePresence initial={false}>
          {isExpanded && hasMore && (
            <motion.div
              initial={reduced ? false : { opacity: 0, height: 0 }}
              animate={{ opacity: 1, height: "auto" }}
              exit={reduced ? undefined : { opacity: 0, height: 0 }}
              transition={{ duration: 0.2 }}
              className="overflow-hidden border-t border-[var(--border-subtle)] pt-3"
            >
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                {story.whyItMatters && (
                  <div>
                    <div className="font-mono text-[9.5px] font-bold uppercase tracking-[0.14em] text-[#C72F1F] dark:text-[#FF8577]">
                      {lang === "id" ? "Kenapa Penting" : "Why It Matters"}
                    </div>
                    <p className="mt-1 font-editorial italic text-[17px] leading-snug text-[var(--text-primary)]">
                      “{story.whyItMatters}”
                    </p>
                  </div>
                )}
                {story.impact && (
                  <div>
                    <div className="font-mono text-[9.5px] font-bold uppercase tracking-[0.14em] text-[#315BEA] dark:text-[#86A6FF]">
                      {lang === "id" ? "Dampak" : "Impact"}
                    </div>
                    <p className="mt-1 font-sans text-[12.5px] leading-relaxed text-[var(--text-primary)]">
                      {story.impact}
                    </p>
                  </div>
                )}
              </div>
              {story.statusText && (
                <p className="mt-2.5 border-l-2 border-[#FFD400] pl-2.5 font-mono text-[11px] text-[var(--text-secondary)]">
                  {story.statusText}
                </p>
              )}
              {(story.extraSources ?? []).length > 0 && (
                <div className="mt-2.5 flex flex-wrap gap-3 font-mono text-[10.5px]">
                  {story.extraSources!.map((s, si) =>
                    s.url ? (
                      <a
                        key={si}
                        href={s.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 text-[var(--text-secondary)] underline-offset-4 hover:text-[var(--text-primary)] hover:underline"
                      >
                        <span>+ {s.label}</span>
                        {s.date && <span>({s.date})</span>}
                        <ExternalLink className="size-2.5" />
                      </a>
                    ) : null,
                  )}
                </div>
              )}
            </motion.div>
          )}
        </AnimatePresence>

        {/* Slide Footer Controls */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[var(--border-subtle)] pt-3">
          <div className="flex flex-wrap items-center gap-4">
            {hasMore && (
              <button
                type="button"
                onClick={onToggleExpand}
                aria-expanded={isExpanded}
                className="inline-flex items-center gap-1 font-mono text-[10.5px] font-bold uppercase tracking-[0.1em] text-[var(--text-primary)] hover:text-[#F04432]"
              >
                <span>
                  {isExpanded
                    ? lang === "id"
                      ? "Ringkas"
                      : "Collapse"
                    : lang === "id"
                      ? "Analisis & Dampak"
                      : "Analysis & Impact"}
                </span>
                {isExpanded ? <ChevronUp className="size-3.5" /> : <ChevronDown className="size-3.5" />}
              </button>
            )}
            {story.url && (
              <a
                href={story.url}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 font-mono text-[10.5px] text-[var(--text-secondary)] underline-offset-4 hover:text-[var(--text-primary)] hover:underline"
              >
                <span>{lang === "id" ? "Sumber" : "Source"}</span>
                <ArrowUpRight className="size-3" />
              </a>
            )}
          </div>

          <div className="flex items-center gap-3">
            {onSendPrompt && (
              <button
                type="button"
                onClick={() =>
                  onSendPrompt(
                    lang === "id"
                      ? `Jelaskan detail lebih lanjut berita #${issueNum}: "${story.title}"`
                      : `Tell me more about story #${issueNum}: "${story.title}"`,
                  )
                }
                aria-label={`${lang === "id" ? "Tanya detail" : "Ask about"} ${story.title}`}
                className="font-mono text-[10px] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
              >
                {lang === "id" ? "Tanya" : "Ask"}
              </button>
            )}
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
                className="font-mono text-[10px] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
              >
                Pin
              </button>
            )}
          </div>
        </div>
      </div>
    </article>
  );
}

/* ------------------------------------------------------------------ */
/* D. Swipeable Horizontal Story Deck (drag, touch, snap, keyboard)   */
/* ------------------------------------------------------------------ */
function SwipeableStoryDeck({
  stories,
  totalStories,
  isFiltered = false,
  headline,
  fallbackSummary,
  lang,
  reduced,
  onPinCard,
  onSendPrompt,
}: {
  stories: NewsStoryItem[];
  totalStories: number;
  isFiltered?: boolean;
  headline: string;
  fallbackSummary?: string;
  lang: "id" | "en";
  reduced: boolean | null;
  onPinCard?: (card: PinnableCardPayload) => void;
  onSendPrompt?: (prompt: string) => void;
}) {
  const scrollerRef = React.useRef<HTMLDivElement | null>(null);
  const dragRef = React.useRef<{ active: boolean; startX: number; scrollLeft: number; moved: boolean }>({
    active: false,
    startX: 0,
    scrollLeft: 0,
    moved: false,
  });
  const [activeIdx, setActiveIdx] = React.useState(0);
  const [expandedMap, setExpandedMap] = React.useState<Record<number, boolean>>({});

  React.useEffect(() => {
    setActiveIdx(0);
    const el = scrollerRef.current;
    if (!el) return;
    if (typeof el.scrollTo === "function") {
      el.scrollTo({ left: 0 });
    } else {
      el.scrollLeft = 0;
    }
  }, [stories.length]);

  const goToIndex = React.useCallback(
    (next: number) => {
      const clamped = Math.max(0, Math.min(stories.length - 1, next));
      setActiveIdx(clamped);
      const container = scrollerRef.current;
      const slide = container?.children[clamped] as HTMLElement | undefined;
      if (container && slide) {
        if (typeof container.scrollTo === "function") {
          container.scrollTo({
            left: slide.offsetLeft,
            behavior: reduced ? "auto" : "smooth",
          });
        } else {
          container.scrollLeft = slide.offsetLeft;
        }
      }
    },
    [stories.length, reduced],
  );

  const handleScroll = React.useCallback(() => {
    const container = scrollerRef.current;
    if (!container || stories.length === 0) return;
    let closestIdx = 0;
    let minDiff = Infinity;
    Array.from(container.children).forEach((child, i) => {
      const el = child as HTMLElement;
      const diff = Math.abs(el.offsetLeft - container.scrollLeft);
      if (diff < minDiff) {
        minDiff = diff;
        closestIdx = i;
      }
    });
    if (closestIdx !== activeIdx) setActiveIdx(closestIdx);
  }, [activeIdx, stories.length]);

  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.pointerType === "touch" || e.button !== 0) return;
    const target = e.target as HTMLElement;
    if (target.closest("a, button")) return;
    const el = scrollerRef.current;
    if (!el) return;
    dragRef.current = { active: true, startX: e.clientX, scrollLeft: el.scrollLeft, moved: false };
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const d = dragRef.current;
    const el = scrollerRef.current;
    if (!d.active || !el) return;
    const dx = e.clientX - d.startX;
    if (Math.abs(dx) > 6) d.moved = true;
    el.scrollLeft = d.scrollLeft - dx;
  };

  const handlePointerUp = () => {
    dragRef.current.active = false;
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLElement>) => {
    if (e.key === "ArrowRight") {
      e.preventDefault();
      goToIndex(activeIdx + 1);
    } else if (e.key === "ArrowLeft") {
      e.preventDefault();
      goToIndex(activeIdx - 1);
    }
  };

  const displayNum = isFiltered ? String(activeIdx + 1).padStart(2, "0") : String(activeIdx + 2).padStart(2, "0");
  const displayTotal = isFiltered ? String(stories.length).padStart(2, "0") : String(totalStories).padStart(2, "0");

  return (
    <section
      aria-label={lang === "id" ? "Berita pendukung" : "Supporting stories"}
      tabIndex={0}
      onKeyDown={handleKeyDown}
      className="border-b border-[var(--border-default)] focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#315BEA]"
    >
      {/* Compact Deck Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-subtle)] bg-[var(--surface-2)]/40 px-5 py-2.5 sm:px-8">
        <div className="flex items-center gap-3">
          <span className="font-mono text-[10px] font-bold uppercase tracking-[0.16em] text-[var(--text-secondary)]">
            {lang === "id" ? "Dek Berita Pendukung" : "Supporting Story Deck"}
          </span>
          <span
            data-testid="news-deck-counter"
            className="font-mono-tabular text-[11px] font-bold text-[var(--text-primary)]"
          >
            {displayNum} / {displayTotal}
          </span>
        </div>

        <div className="flex items-center gap-3">
          {/* Interactive progress ticks */}
          <div className="hidden items-center gap-1.5 sm:flex" role="tablist" aria-label="Story slides">
            {stories.map((st, i) => (
              <button
                key={`${st.title}-${i}`}
                type="button"
                role="tab"
                aria-selected={i === activeIdx}
                aria-label={`${lang === "id" ? "Berita" : "Story"} ${i + 2}: ${st.title}`}
                onClick={() => goToIndex(i)}
                className={cn(
                  "h-1.5 rounded-full transition-all",
                  i === activeIdx ? "w-6 bg-[#F04432]" : "w-2 bg-[var(--border-strong)] hover:bg-[var(--text-muted)]",
                )}
              />
            ))}
          </div>

          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={() => goToIndex(activeIdx - 1)}
              disabled={activeIdx <= 0}
              aria-label={lang === "id" ? "Berita sebelumnya" : "Previous story"}
              className="inline-flex size-7 items-center justify-center rounded-full border border-[var(--border-default)] text-[var(--text-primary)] transition-colors hover:border-[var(--memphis-ink-border)] disabled:opacity-30"
            >
              <ArrowLeft className="size-3.5" />
            </button>
            <button
              type="button"
              onClick={() => goToIndex(activeIdx + 1)}
              disabled={activeIdx >= stories.length - 1}
              aria-label={lang === "id" ? "Berita berikutnya" : "Next story"}
              className="inline-flex size-7 items-center justify-center rounded-full border border-[var(--border-default)] text-[var(--text-primary)] transition-colors hover:border-[var(--memphis-ink-border)] disabled:opacity-30"
            >
              <ArrowRight className="size-3.5" />
            </button>
          </div>
        </div>
      </div>

      {/* Horizontal Scroll-Snap Track with partial next-slide peek */}
      <div
        ref={scrollerRef}
        onScroll={handleScroll}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerLeave={handlePointerUp}
        className="flex cursor-grab snap-x snap-mandatory overflow-x-auto touch-pan-y active:cursor-grabbing [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
      >
        {(() => {
          let prev: SlideVariant | null = null;
          return stories.map((story, idx) => {
            const v = chooseSlideVariant(story, idx, Boolean(story.imageUrl), prev);
            prev = v;
            return (
              <StorySlide
                key={`${story.title}-${idx}`}
                story={story}
                issueNum={idx + 2}
                index={idx}
                variant={v}
                headline={headline}
                fallbackSummary={fallbackSummary}
                lang={lang}
                reduced={reduced}
                onPinCard={onPinCard}
                onSendPrompt={onSendPrompt}
                isActive={idx === activeIdx}
                isExpanded={Boolean(expandedMap[idx])}
                onToggleExpand={() =>
                  setExpandedMap((prevMap) => ({ ...prevMap, [idx]: !prevMap[idx] }))
                }
              />
            );
          });
        })()}
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ */
/* E. Chronological Development Timeline (Rail + Dots — NO card grid) */
/* ------------------------------------------------------------------ */
function EditorialTimeline({
  timeline,
  lang,
}: {
  timeline: NonNullable<NewsEditorialBlock["timeline"]>;
  lang: "id" | "en";
}) {
  const [selectedIdx, setSelectedIdx] = React.useState(timeline.length - 1);
  const active = timeline[selectedIdx] ?? timeline[0];

  return (
    <section
      aria-label={lang === "id" ? "Linimasa perkembangan" : "Developing timeline"}
      className="border-b border-[var(--border-default)] px-5 py-5 sm:px-8 sm:py-6"
    >
      <div className="mb-4 flex items-center justify-between gap-2">
        <span className="font-mono text-[10px] font-bold uppercase tracking-[0.18em] text-[var(--text-secondary)]">
          {lang === "id" ? "Linimasa Perkembangan" : "Developing Timeline"}
        </span>
        <span className="font-mono-tabular text-[10.5px] text-[var(--text-muted)]">
          {timeline.length} {lang === "id" ? "titik" : "milestones"}
        </span>
      </div>

      {/* Desktop horizontal connected axis (pixel-centered line bisecting every dot) */}
      <div className="hidden md:block">
        <div
          className="relative grid gap-3"
          style={{
            gridTemplateColumns: `repeat(${Math.min(timeline.length, 6)}, minmax(0, 1fr))`,
          }}
        >
          {timeline.slice(0, 6).map((step, idx) => {
            const selected = idx === selectedIdx;
            const dotColor = ACCENT_PALETTE[idx % ACCENT_PALETTE.length].hex;
            const isLast = idx === Math.min(timeline.length, 6) - 1;
            return (
              <button
                key={`${step.when}-${idx}`}
                type="button"
                onClick={() => setSelectedIdx(idx)}
                aria-pressed={selected}
                className="group relative flex flex-col items-start text-left focus:outline-none"
              >
                <span
                  className={cn(
                    "font-mono-tabular text-[10.5px] font-semibold transition-colors",
                    selected ? "text-[var(--text-primary)]" : "text-[var(--text-muted)] group-hover:text-[var(--text-primary)]",
                  )}
                >
                  {step.when}
                </span>
                <div className="relative my-2 flex h-4 w-full items-center">
                  {!isLast && (
                    <span
                      aria-hidden="true"
                      className="absolute left-2 -right-3 top-1/2 h-[2px] -translate-y-1/2 bg-[var(--memphis-ink-border)]/35"
                    />
                  )}
                  <span
                    aria-hidden="true"
                    className={cn(
                      "relative z-10 shrink-0 rounded-full border-2 border-[var(--memphis-ink-border)] transition-transform",
                      selected ? "size-3.5 scale-110" : "size-2.5 bg-[var(--surface-1)] group-hover:scale-110",
                    )}
                    style={{ backgroundColor: selected ? dotColor : undefined }}
                  />
                </div>
                <span
                  className={cn(
                    "font-display text-[12.5px] leading-snug transition-colors",
                    selected ? "font-bold text-[var(--text-primary)]" : "font-medium text-[var(--text-secondary)]",
                  )}
                >
                  {step.title}
                </span>
              </button>
            );
          })}
        </div>
      </div>

      {/* Mobile vertical left-rail timeline */}
      <ol className="relative space-y-3 border-l-2 border-[var(--memphis-ink-border)]/35 pl-4 md:hidden">
        {timeline.map((step, idx) => {
          const selected = idx === selectedIdx;
          const dotColor = ACCENT_PALETTE[idx % ACCENT_PALETTE.length].hex;
          return (
            <li key={`${step.when}-${idx}`} className="relative">
              <span
                aria-hidden="true"
                className="absolute -left-[22px] top-1 size-2.5 rounded-full border-2 border-[var(--memphis-ink-border)]"
                style={{ backgroundColor: selected ? dotColor : "var(--surface-1)" }}
              />
              <button
                type="button"
                onClick={() => setSelectedIdx(idx)}
                aria-pressed={selected}
                className="w-full text-left"
              >
                <span className="font-mono-tabular text-[10px] font-semibold text-[var(--text-muted)]">
                  {step.when}
                </span>
                <div className="font-display text-[13px] font-bold text-[var(--text-primary)]">
                  {step.title}
                </div>
                {selected && step.detail && (
                  <p className="mt-0.5 font-sans text-[12px] text-[var(--text-secondary)]">
                    {step.detail}
                  </p>
                )}
              </button>
            </li>
          );
        })}
      </ol>

      {/* Shared detail annotation strip on desktop */}
      {active && (active.detail || active.source) && (
        <div className="mt-4 hidden flex-wrap items-baseline justify-between gap-3 border-t border-[var(--border-subtle)] pt-3 text-[12.5px] md:flex">
          <p className="max-w-[78ch] text-[var(--text-secondary)]">
            <strong className="mr-2 font-mono-tabular text-[11px] font-bold text-[var(--text-primary)]">
              {active.when}
            </strong>
            {active.detail || active.title}
          </p>
          {active.url ? (
            <a
              href={active.url}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 font-mono text-[10.5px] font-semibold text-[var(--text-primary)] underline-offset-4 hover:underline"
            >
              <span>{active.source || "Source"}</span>
              <ArrowUpRight className="size-3 text-[#F04432]" />
            </a>
          ) : active.source ? (
            <span className="font-mono text-[10.5px] text-[var(--text-muted)]">{active.source}</span>
          ) : null}
        </div>
      )}
    </section>
  );
}

/* ------------------------------------------------------------------ */
/* F. Compact Publication Source Shelf (NOT a dashboard grid)         */
/* ------------------------------------------------------------------ */
function PublicationSourceShelf({
  sources,
  lang,
}: {
  sources: EditorialSourceRef[];
  lang: "id" | "en";
}) {
  const [expanded, setExpanded] = React.useState(false);
  if (sources.length === 0) return null;

  return (
    <section
      aria-label={lang === "id" ? "Daftar sumber & verifikasi" : "Sources & verification"}
      className="bg-[var(--surface-2)]/35 px-5 py-3.5 sm:px-8"
    >
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-3 gap-y-1.5">
          <span className="shrink-0 font-mono text-[9.5px] font-bold uppercase tracking-[0.16em] text-[var(--text-muted)]">
            {sources.length === 1
              ? lang === "id"
                ? "Satu sumber terverifikasi"
                : "Single verified source"
              : `${lang === "id" ? "Sumber" : "Sources"} (${sources.length})`}
          </span>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            {sources.map((src, idx) => (
              <div key={`${src.label}-${idx}`} className="flex shrink-0 items-center gap-1.5">
                {idx > 0 && (
                  <span aria-hidden="true" className="mr-1.5 text-[var(--border-strong)]">
                    ·
                  </span>
                )}
                <span
                  aria-hidden="true"
                  className="size-1.5 rounded-full"
                  style={{
                    backgroundColor: src.accessLevel === "full_article" ? "#16A995" : "#D4A800",
                  }}
                />
                {src.url ? (
                  <a
                    href={src.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    title={src.articleTitle || src.label}
                    className="inline-flex items-center gap-1 font-display text-[11.5px] font-bold text-[var(--text-primary)] underline-offset-4 hover:underline"
                  >
                    <span>{src.label}</span>
                    {src.date && (
                      <span className="font-mono-tabular text-[10px] font-normal text-[var(--text-muted)]">
                        {src.date.split(",")[0]}
                      </span>
                    )}
                    <ArrowUpRight className="size-2.5 text-[var(--text-muted)]" />
                  </a>
                ) : (
                  <span className="font-display text-[11.5px] font-bold text-[var(--text-primary)]">
                    {src.label}
                  </span>
                )}
              </div>
            ))}
          </div>
        </div>

        <button
          type="button"
          onClick={() => setExpanded((p) => !p)}
          aria-expanded={expanded}
          className="shrink-0 font-mono text-[10px] font-semibold text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
        >
          {expanded
            ? lang === "id"
              ? "Tutup indeks"
              : "Hide index"
            : lang === "id"
              ? "Indeks artikel"
              : "Article index"}
        </button>
      </div>

      <AnimatePresence initial={false}>
        {expanded && (
          <motion.ol
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: "auto" }}
            exit={{ opacity: 0, height: 0 }}
            transition={{ duration: 0.18 }}
            className="mt-3 divide-y divide-[var(--border-subtle)] overflow-hidden border-t border-[var(--border-default)] pt-1"
          >
            {sources.map((src, idx) => (
              <li key={`idx-${src.label}-${idx}`} className="flex flex-wrap items-baseline justify-between gap-2 py-2 text-[12px]">
                <div className="min-w-0 flex-1">
                  <span className="mr-2 font-display font-bold text-[var(--text-primary)]">{src.label}</span>
                  {src.articleTitle && (
                    <span className="text-[var(--text-secondary)]">{src.articleTitle}</span>
                  )}
                </div>
                <div className="flex shrink-0 items-center gap-3 font-mono text-[10px] text-[var(--text-muted)]">
                  <span>{src.accessLevel === "full_article" ? (lang === "id" ? "Artikel penuh" : "Full article") : "Snippet"}</span>
                  {src.date && <span>{src.date}</span>}
                  {src.url && (
                    <a
                      href={src.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      aria-label={`Open ${src.label}`}
                      className="text-[var(--text-primary)] underline-offset-4 hover:underline"
                    >
                      {lang === "id" ? "Buka" : "Open"} ↗
                    </a>
                  )}
                </div>
              </li>
            ))}
          </motion.ol>
        )}
      </AnimatePresence>
    </section>
  );
}

/* ------------------------------------------------------------------ */
/* Main Adaptive News Editorial Publication                           */
/* ------------------------------------------------------------------ */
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
  const allStories = React.useMemo(
    () => [block.heroStory, ...(block.stories ?? [])],
    [block.heroStory, block.stories],
  );
  const totalStories = allStories.length;

  const derivedTopics = React.useMemo(() => {
    const raw = [
      ...(block.topics ?? []),
      ...allStories.map((s) => s.tag || "").filter(Boolean),
    ];
    return Array.from(new Set(raw)).slice(0, 6);
  }, [block.topics, allStories]);

  const [activeTopic, setActiveTopic] = React.useState<string>("__all__");
  const filteredSupporting = React.useMemo(() => {
    const base = block.stories ?? [];
    if (activeTopic === "__all__" || totalStories < 6) return base;
    return base.filter((s) => (s.tag || "").toLowerCase() === activeTopic.toLowerCase());
  }, [block.stories, activeTopic, totalStories]);

  const allSources: EditorialSourceRef[] = React.useMemo(() => {
    if (block.sources && block.sources.length > 0) return block.sources;
    const seen = new Set<string>();
    const out: EditorialSourceRef[] = [];
    for (const s of allStories) {
      const entries: EditorialSourceRef[] = [
        {
          label: s.source,
          url: s.url,
          date: s.date,
          articleTitle: s.articleTitle || s.title,
          accessLevel: s.accessLevel,
        },
        ...(s.extraSources ?? []),
      ];
      for (const e of entries) {
        const key = `${e.label}|${e.url || ""}`.toLowerCase();
        if (seen.has(key)) continue;
        seen.add(key);
        out.push(e);
      }
    }
    return out;
  }, [block.sources, allStories]);

  const showSnippetNote = Boolean(
    block.accessNote || allStories.some((s) => s.accessLevel === "snippet"),
  );
  const snippetNoteText =
    block.accessNote ||
    (lang === "id"
      ? "Berdasarkan snippet judul & tanggal hasil pencarian — isi artikel penuh belum dibuka."
      : "Based on search snippets and headlines only — full article bodies were not fetched.");

  const heroHasImage = Boolean(block.heroStory.imageUrl);

  return (
    <RichResponseShell category="news" ariaLabel={block.headline} testId="news-editorial-card">
      <EditorialMasthead
        block={block}
        totalStories={totalStories}
        lang={lang}
        activeTopic={activeTopic}
        topics={derivedTopics}
        onSelectTopic={setActiveTopic}
      />

      {/* Quiet editorial transparency note (NO heavy yellow alert banner box) */}
      {showSnippetNote && (
        <div
          role="note"
          className="border-b border-[var(--border-subtle)] bg-[var(--memphis-mustard-bg)]/55 px-5 py-2 font-sans text-[12px] text-[var(--text-secondary)] sm:px-8"
        >
          <span className="mr-2 font-mono text-[9.5px] font-bold uppercase tracking-[0.14em] text-[var(--text-primary)]">
            {lang === "id" ? "Catatan sumber:" : "Source note:"}
          </span>
          {snippetNoteText}
        </div>
      )}

      {/* Adaptive Layout Engine based on story count */}
      {totalStories === 2 ? (
        /* 2 Stories: Asymmetric Split Editorial Spread (60 / 40) */
        <div className="grid grid-cols-1 border-b border-[var(--border-default)] lg:grid-cols-12">
          <div className="lg:col-span-7">
            <CoverLeadFeature
              block={block}
              story={block.heroStory}
              lang={lang}
              reduced={reduced}
              compactSplit
              onPinCard={onPinCard}
              onSendPrompt={onSendPrompt}
            />
          </div>
          <div className="border-t border-[var(--border-default)] bg-[var(--surface-2)]/40 p-5 sm:p-7 lg:col-span-5 lg:border-l lg:border-t-0">
            <div className="space-y-3">
              <div className="flex flex-wrap items-center gap-2.5">
                <span className="font-editorial text-[24px] leading-none text-[#315BEA]">02</span>
                <span className="font-mono text-[10.5px] font-semibold text-[var(--text-primary)]">
                  {block.stories[0].source}
                </span>
                {block.stories[0].date && (
                  <span className="font-mono-tabular text-[10.5px] text-[var(--text-muted)]">
                    · {block.stories[0].date}
                  </span>
                )}
              </div>
              <h3 className="font-editorial text-[26px] leading-[1.08] text-[var(--text-primary)] sm:text-[30px]">
                {block.stories[0].url ? (
                  <a href={block.stories[0].url} target="_blank" rel="noopener noreferrer" className="underline-offset-4 hover:underline">
                    {block.stories[0].title}
                  </a>
                ) : (
                  block.stories[0].title
                )}
              </h3>
              {block.stories[0].whyItMatters && (
                <blockquote className="border-l-2 border-[#315BEA] pl-3 font-editorial italic text-[19px] leading-snug text-[var(--text-primary)]">
                  “{block.stories[0].whyItMatters}”
                </blockquote>
              )}
              {block.stories[0].impact && (
                <p className="font-sans text-[13px] leading-relaxed text-[var(--text-secondary)]">
                  {block.stories[0].impact}
                </p>
              )}
            </div>
          </div>
        </div>
      ) : (
        /* 1 Story = Standalone cover; 3+ Stories = Magazine Cover + Swipeable Story Deck */
        <>
          <CoverLeadFeature
            block={block}
            story={block.heroStory}
            lang={lang}
            reduced={reduced}
            onPinCard={onPinCard}
            onSendPrompt={onSendPrompt}
          />
          {heroHasImage && <HeroPhotoAnalysisBand story={block.heroStory} lang={lang} />}
          {filteredSupporting.length > 0 && (
            <SwipeableStoryDeck
              stories={filteredSupporting}
              totalStories={totalStories}
              isFiltered={activeTopic !== "__all__"}
              headline={block.headline}
              fallbackSummary={block.summary}
              lang={lang}
              reduced={reduced}
              onPinCard={onPinCard}
              onSendPrompt={onSendPrompt}
            />
          )}
        </>
      )}

      {block.timeline && block.timeline.length > 0 && (
        <EditorialTimeline timeline={block.timeline} lang={lang} />
      )}

      <PublicationSourceShelf sources={allSources} lang={lang} />

      {/* Quiet underlined follow-up strip (NOT pill soup) */}
      {block.follow_ups && block.follow_ups.length > 0 && onSendPrompt && (
        <div className="flex flex-wrap items-center gap-x-5 gap-y-2 border-t border-[var(--border-subtle)] px-5 py-3 text-[11.5px] sm:px-8">
          <span className="font-mono text-[9.5px] font-bold uppercase tracking-[0.16em] text-[var(--text-muted)]">
            {lang === "id" ? "Lanjut:" : "Next:"}
          </span>
          {block.follow_ups.map((prompt) => (
            <button
              key={prompt}
              type="button"
              onClick={() => onSendPrompt(prompt)}
              className="font-sans font-medium text-[var(--text-secondary)] decoration-[#FFD400] decoration-2 underline-offset-4 hover:text-[var(--text-primary)] hover:underline"
            >
              {prompt}
            </button>
          ))}
        </div>
      )}
    </RichResponseShell>
  );
}

export default NewsEditorialCard;
