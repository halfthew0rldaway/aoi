import * as React from "react";
import { ExternalLink, Newspaper, Pin, Radio } from "lucide-react";

import { fridayCharacterController } from "@/character/controller";
import type { PinnableCardPayload } from "@/components/chat/AdaptiveResponseBlocks";
import {
  FollowUpChips,
  MemphisSectionHeader,
  RichResponseShell,
  SourceAttributionBar,
  StatusBadge,
} from "@/components/chat/editorial/primitives";
import type { NewsEditorialBlock, NewsEvidenceKind } from "@/components/chat/editorial/types";
import { cn } from "@/lib/utils";

function evidenceBadge(kind?: NewsEvidenceKind, lang: "id" | "en" = "id") {
  switch (kind) {
    case "confirmed":
      return { label: lang === "id" ? "Terkonfirmasi" : "Confirmed", tone: "success" as const };
    case "analysis":
      return { label: lang === "id" ? "Analisis" : "Analysis", tone: "info" as const };
    case "allegation":
      return { label: lang === "id" ? "Klaim / Dugaan" : "Allegation", tone: "warning" as const };
    case "speculation":
      return { label: lang === "id" ? "Spekulasi" : "Speculation", tone: "danger" as const };
    default:
      return null;
  }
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
  const lang = block.language === "en" ? "en" : "id";
  const hero = block.heroStory;
  const heroBadge = evidenceBadge(hero.evidenceKind, lang);
  const allCount = 1 + (block.stories?.length ?? 0);
  const [heroImgFailed, setHeroImgFailed] = React.useState(false);

  React.useEffect(() => {
    setHeroImgFailed(false);
  }, [hero.imageUrl]);

  return (
    <RichResponseShell category="news" ariaLabel={block.headline} testId="news-editorial-card">
      {/* Newsroom Masthead Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)]/75 px-4 py-2 font-mono text-[10px] font-bold uppercase tracking-[0.14em] text-[var(--text-secondary)]">
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1.5 rounded bg-[#F04432] px-2 py-0.5 text-[#FFFDF7]">
            <Radio className="size-3" strokeWidth={2.2} />
            <span>{block.eyebrow || (lang === "id" ? "EDISI BERITA" : "NEWSROOM BRIEF")}</span>
          </span>
          <span>
            {allCount} {lang === "id" ? "berita" : allCount === 1 ? "story" : "stories"}
          </span>
        </div>
        <span className="inline-flex items-center gap-1 text-[var(--text-muted)]">
          <Newspaper className="size-3" />
          <span>{hero.source}</span>
          {hero.date && <span>· {hero.date}</span>}
        </span>
      </div>

      {/* Asymmetric Digital Newsroom Grid (Lead Story 7 cols + Supporting Wire 5 cols) */}
      <div
        className={cn(
          "grid grid-cols-1",
          block.stories.length > 0 && "lg:grid-cols-12 lg:divide-x-2 lg:divide-[var(--memphis-ink-border)]",
        )}
      >
        {/* Lead Hero Story */}
        <div className={cn("flex flex-col justify-between gap-4 p-4 sm:p-5 xl:p-6", block.stories.length > 0 && "lg:col-span-7")}>
          <div className="space-y-3">
            {hero.imageUrl && !heroImgFailed && (
              <div className="overflow-hidden rounded-xl border-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)] shadow-[3px_3px_0_var(--memphis-shadow)]">
                <img
                  src={hero.imageUrl}
                  alt={hero.title}
                  loading="lazy"
                  onError={() => setHeroImgFailed(true)}
                  className="aspect-[16/8] w-full object-cover"
                />
              </div>
            )}

            <div className="flex flex-wrap items-center gap-2">
              {hero.tag && (
                <span className="rounded-md border border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-2 py-0.5 font-display text-[10px] font-bold uppercase tracking-[0.08em] text-[#171717]">
                  {hero.tag}
                </span>
              )}
              {heroBadge && <StatusBadge label={heroBadge.label} tone={heroBadge.tone} />}
              <span className="font-mono text-[10.5px] text-[var(--text-muted)]">
                {hero.source}
                {hero.date ? ` · ${hero.date}` : ""}
              </span>
            </div>

            <h2 className="font-editorial text-[30px] leading-[1.06] tracking-[-0.015em] text-[var(--text-primary)] sm:text-[36px]">
              {hero.url ? (
                <a
                  href={hero.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="hover:underline decoration-[#F04432] decoration-2 underline-offset-4"
                >
                  {hero.title}
                </a>
              ) : (
                hero.title
              )}
            </h2>

            {(hero.summary || block.summary) && (
              <p className="max-w-[78ch] font-sans text-[14px] leading-[1.64] text-[var(--text-secondary)]">
                {hero.summary || block.summary}
              </p>
            )}

            {hero.whyItMatters && (
              <div className="rounded-xl border-l-4 border-[#F04432] bg-[var(--memphis-coral-bg)] px-3.5 py-2.5">
                <div className="font-mono text-[10px] font-bold uppercase tracking-[0.1em] text-[var(--text-primary)]">
                  {lang === "id" ? "Kenapa ini penting" : "Why it matters"}
                </div>
                <p className="mt-0.5 font-sans text-[12.5px] leading-relaxed text-[var(--text-primary)]">
                  {hero.whyItMatters}
                </p>
              </div>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2 pt-1">
            {hero.url && (
              <a
                href={hero.url}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1.5 rounded-lg border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-3 py-1.5 font-display text-[11.5px] font-bold text-[var(--text-primary)] shadow-[2px_2px_0_var(--memphis-shadow)] transition-transform hover:-translate-y-0.5"
              >
                <span>{lang === "id" ? "Baca sumber asli" : "Read source"}</span>
                <ExternalLink className="size-3" strokeWidth={2.2} />
              </a>
            )}
            {onPinCard && (
              <button
                type="button"
                onClick={() =>
                  onPinCard({
                    title: hero.title,
                    subtitle: hero.summary || block.summary,
                    tag: hero.tag || hero.source,
                    imageUrl: hero.imageUrl,
                    sourceUrl: hero.url,
                  })
                }
                className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] px-2.5 py-1.5 font-mono text-[10.5px] text-[var(--text-secondary)] hover:border-[var(--memphis-ink-border)] hover:text-[var(--text-primary)]"
              >
                <Pin className="size-3" />
                <span>Pin</span>
              </button>
            )}
          </div>
        </div>

        {/* Numbered Supporting Wire Column */}
        {block.stories.length > 0 && (
          <div className="divide-y divide-[var(--border-subtle)] border-t-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)]/45 lg:col-span-5 lg:border-t-0">
            <div className="px-4 py-2.5 font-display text-[11px] font-bold uppercase tracking-[0.1em] text-[var(--text-secondary)]">
              {lang === "id" ? "Kabar Pendukung" : "Also Developing"}
            </div>
            {block.stories.map((story, idx) => {
              const badge = evidenceBadge(story.evidenceKind, lang);
              const articleId = `news-ed:${block.headline}:${idx}:${story.url || story.title}`;
              return (
                <article
                  key={`${story.title}-${idx}`}
                  onMouseEnter={(e) => {
                    const r = e.currentTarget.getBoundingClientRect();
                    fridayCharacterController.dispatchEvent({
                      type: "article.hover_enter",
                      article: {
                        id: articleId,
                        title: story.title,
                        summary: story.summary || block.summary || "",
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
                  }}
                  onMouseLeave={() => {
                    fridayCharacterController.dispatchEvent({
                      type: "article.hover_leave",
                      articleId,
                    });
                  }}
                  className="flex items-start gap-3 p-3.5 transition-colors hover:bg-[var(--surface-2)]/55"
                >
                  <span className="font-editorial text-[24px] leading-none text-[#F04432]">
                    {String(idx + 2).padStart(2, "0")}
                  </span>
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-1.5 font-mono text-[10px] text-[var(--text-muted)]">
                      <span className="font-semibold text-[var(--text-secondary)]">{story.source}</span>
                      {story.date && <span>· {story.date}</span>}
                      {badge && <StatusBadge label={badge.label} tone={badge.tone} />}
                    </div>
                    <h3 className="font-display text-[13.5px] font-bold leading-snug text-[var(--text-primary)]">
                      {story.url ? (
                        <a
                          href={story.url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="hover:underline decoration-[var(--accent-signal)] underline-offset-2"
                        >
                          {story.title}
                        </a>
                      ) : (
                        story.title
                      )}
                    </h3>
                    {story.summary && (
                      <p className="line-clamp-2 font-sans text-[12px] leading-relaxed text-[var(--text-secondary)]">
                        {story.summary}
                      </p>
                    )}
                  </div>
                  {onPinCard && (
                    <button
                      type="button"
                      onClick={() =>
                        onPinCard({
                          title: story.title,
                          subtitle: story.summary,
                          tag: story.tag || story.source,
                          sourceUrl: story.url,
                        })
                      }
                      aria-label={`Pin ${story.title}`}
                      className="shrink-0 rounded border border-[var(--border-subtle)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-muted)] hover:border-[var(--memphis-ink-border)] hover:text-[var(--text-primary)]"
                    >
                      Pin
                    </button>
                  )}
                </article>
              );
            })}
          </div>
        )}
      </div>

      {/* Horizontal Developing-Story Timeline */}
      {block.timeline && block.timeline.length > 0 && (
        <section
          aria-label={lang === "id" ? "Linimasa perkembangan" : "Developing timeline"}
          className="border-t-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)]/30 p-4"
        >
          <MemphisSectionHeader
            title={lang === "id" ? "Linimasa Perkembangan" : "Developing Story Timeline"}
            count={block.timeline.length}
          />
          {block.timeline.length <= 4 ? (
            <ol
              className={cn(
                "grid gap-3",
                block.timeline.length === 2
                  ? "grid-cols-1 sm:grid-cols-2"
                  : block.timeline.length === 3
                    ? "grid-cols-1 sm:grid-cols-3"
                    : "grid-cols-1 sm:grid-cols-2 lg:grid-cols-4",
              )}
            >
              {block.timeline.map((step, idx) => (
                <li
                  key={`${step.when}-${idx}`}
                  className="rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] p-3"
                >
                  <div className="flex items-center gap-1.5 font-mono text-[10.5px] font-bold text-[#F04432]">
                    <span className="size-2 rounded-full bg-[#F04432]" aria-hidden="true" />
                    <span>{step.when}</span>
                  </div>
                  <div className="mt-1 font-display text-[12.5px] font-bold text-[var(--text-primary)]">
                    {step.title}
                  </div>
                  {step.detail && (
                    <p className="mt-0.5 font-sans text-[11.5px] leading-snug text-[var(--text-secondary)]">
                      {step.detail}
                    </p>
                  )}
                </li>
              ))}
            </ol>
          ) : (
          <div className="overflow-x-auto pb-1">
            <ol className="flex min-w-max items-stretch gap-3">
              {block.timeline.map((step, idx) => (
                <li
                  key={`${step.when}-${idx}`}
                  className="w-56 shrink-0 rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] p-3"
                >
                  <div className="flex items-center gap-1.5 font-mono text-[10.5px] font-bold text-[#F04432]">
                    <span className="size-2 rounded-full bg-[#F04432]" aria-hidden="true" />
                    <span>{step.when}</span>
                  </div>
                  <div className="mt-1 font-display text-[12.5px] font-bold text-[var(--text-primary)]">
                    {step.title}
                  </div>
                  {step.detail && (
                    <p className="mt-0.5 font-sans text-[11.5px] leading-snug text-[var(--text-secondary)]">
                      {step.detail}
                    </p>
                  )}
                </li>
              ))}
            </ol>
          </div>
          )}
        </section>
      )}

      <SourceAttributionBar
        sources={block.sources}
        lang={lang}
        note={
          (block.sources?.length ?? 0) <= 1
            ? lang === "id"
              ? "1 sumber terverifikasi — bukan konsensus banyak media."
              : "Single verified source — not multi-source consensus."
            : lang === "id"
              ? "Fakta & analisis dipisahkan eksplisit."
              : "Facts & analysis labeled explicitly."
        }
      />
      <FollowUpChips prompts={block.follow_ups} onSendPrompt={onSendPrompt} />
    </RichResponseShell>
  );
}

export default NewsEditorialCard;
