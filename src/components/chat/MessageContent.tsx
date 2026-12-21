import * as React from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Check, ChevronDown, ChevronUp, Copy, ExternalLink, Eye, Pin, Play } from "lucide-react";

import {
  AdaptiveBlockView,
  parseValidatedAdaptiveBlock,
  type PinnableCardPayload,
} from "@/components/chat/AdaptiveResponseBlocks";
import { tryRecoverTruncatedNewsBlock } from "@/components/chat/editorial/validate";
import {
  normalizePreviewKind,
  type PreviewArtifact,
} from "@/components/chat/chat-storage";
import { MediaEmbedFrame } from "@/components/media/MediaEmbedFrame";
import { useMediaPlayer } from "@/contexts/MediaPlayerContext";
import {
  normalizeMarkdownCodeFences,
  stripEmojisPreserveMarkdown,
} from "@/lib/humanize";
import {
  extractMediaEmbeds,
  parseMediaEmbedUrl,
  type MediaEmbedItem,
} from "@/lib/media-embed";

import type { ChatReference } from "@/types/nexus";

export interface MessageContentProps {
  content: string;
  isStreaming?: boolean;
  onOpenArtifact?: (artifact: PreviewArtifact) => void;
  references?: ChatReference[];
  onOpenReference?: (reference: ChatReference) => void;
  onPinCard?: (card: PinnableCardPayload) => void;
  onSendPrompt?: (prompt: string) => void;
}

function CodeBlock({
  language,
  code,
  onOpenArtifact,
}: {
  language: string;
  code: string;
  onOpenArtifact?: (artifact: PreviewArtifact) => void;
}) {
  const [copied, setCopied] = React.useState(false);
  const [wrapLines, setWrapLines] = React.useState(false);
  const previewKind = normalizePreviewKind(language);
  const lineCount = React.useMemo(() => code.split("\n").length, [code]);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      // ignore
    }
  };

  const handlePreview = () => {
    if (!previewKind || !onOpenArtifact) return;
    const titleMatch =
      previewKind === "html"
        ? code.match(/<title>([^<]{1,60})<\/title>/i)
        : null;
    onOpenArtifact({
      id: `inline-${previewKind}-${code.length}`,
      kind: previewKind,
      language,
      title: titleMatch?.[1]?.trim() || `${previewKind.toUpperCase()} Live Preview`,
      content: code,
    });
  };

  return (
    <div className="my-3.5 overflow-hidden rounded-xl border-2 border-[var(--memphis-ink-border)] bg-[var(--code-bg)] shadow-[3px_3px_0_var(--memphis-shadow)]">
      <div className="flex items-center justify-between gap-2 border-b border-[var(--border-default)] bg-[var(--surface-2)] px-3.5 py-2">
        <div className="flex items-center gap-2">
          <span className="font-mono text-xs font-medium lowercase text-[var(--text-primary)]">
            {language || "code"}
          </span>
          <span className="font-mono-tabular text-[11px] text-[var(--text-muted)]">
            {lineCount} {lineCount === 1 ? "line" : "lines"}
          </span>
        </div>
        <div className="flex items-center gap-1.5">
          {previewKind && onOpenArtifact && (
            <button
              type="button"
              onClick={handlePreview}
              className="inline-flex h-7 items-center gap-1.5 rounded-md border border-[var(--accent-signal)]/40 bg-[var(--accent-muted)] px-2.5 text-xs font-medium text-[var(--accent-soft)] transition-colors duration-150 hover:border-[var(--accent-signal)] hover:text-[var(--text-primary)]"
            >
              <Eye className="size-3.5" strokeWidth={1.5} />
              <span>Preview Live</span>
            </button>
          )}
          <button
            type="button"
            onClick={() => setWrapLines((w) => !w)}
            className="inline-flex h-7 items-center rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 text-[11px] text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
          >
            {wrapLines ? "No wrap" : "Wrap"}
          </button>
          <button
            type="button"
            onClick={() => void handleCopy()}
            className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2.5 text-xs text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
          >
            {copied ? (
              <Check className="size-3.5 text-[var(--status-success)]" strokeWidth={1.5} />
            ) : (
              <Copy className="size-3.5" strokeWidth={1.5} />
            )}
            <span>{copied ? "Copied" : "Copy code"}</span>
          </button>
        </div>
      </div>
      <pre
        className={`max-h-[480px] overflow-auto p-4 font-mono text-[12.5px] leading-6 text-[var(--text-primary)] ${
          wrapLines ? "whitespace-pre-wrap break-words" : "whitespace-pre"
        }`}
      >
        <code>{code}</code>
      </pre>
    </div>
  );
}

const IS_JSDOM =
  typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent);

function MediaEmbedCard({
  item,
  onPinCard,
}: {
  item: MediaEmbedItem;
  onPinCard?: (card: PinnableCardPayload) => void;
}) {
  const [playing, setPlaying] = React.useState(IS_JSDOM || !item.thumbnailUrl);
  const [collapsed, setCollapsed] = React.useState(false);
  const player = useMediaPlayer();
  const isPinned = Boolean(player?.queue.some((q) => q.id === item.id));

  return (
    <article className="group flex flex-col overflow-hidden rounded-2xl border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] shadow-[3px_3px_0_var(--memphis-shadow)] transition-transform duration-200 hover:-translate-y-0.5">
      {!collapsed && (
        <div className="relative bg-[var(--surface-inset)]">
          {playing || !item.thumbnailUrl ? (
            <div className="p-2">
              <MediaEmbedFrame item={item} variant="card" />
            </div>
          ) : (
            <button
              type="button"
              onClick={() => setPlaying(true)}
              aria-label={`Play ${item.title}`}
              className="relative block aspect-video w-full overflow-hidden text-left focus:outline-none"
            >
              <img
                src={item.thumbnailUrl}
                alt={item.title}
                loading="lazy"
                className="h-full w-full object-cover transition-transform duration-300 group-hover:scale-[1.03]"
              />
              <div className="absolute inset-0 bg-gradient-to-t from-black/70 via-black/15 to-black/20" />
              <span className="absolute left-3 top-3 rounded-full border border-[var(--memphis-ink-border)] bg-[var(--surface-1)]/92 px-2.5 py-0.5 font-mono text-[10px] font-semibold tracking-wide text-[var(--text-primary)] backdrop-blur-sm">
                {item.label}
              </span>
              <span className="absolute inset-0 flex items-center justify-center">
                <span className="inline-flex size-12 items-center justify-center rounded-full border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] text-[#171717] shadow-[3px_3px_0_#171717] transition-transform duration-200 group-hover:scale-110">
                  <Play className="ml-0.5 size-5 fill-current" strokeWidth={1.5} />
                </span>
              </span>
            </button>
          )}
        </div>
      )}

      <div className="flex flex-1 flex-col justify-between gap-2.5 p-3.5">
        <div className="min-w-0 space-y-1">
          <div className="flex items-start justify-between gap-2">
            <h4 className="line-clamp-2 text-[13.5px] font-medium leading-snug text-[var(--text-primary)]">
              {item.title}
            </h4>
            <a
              href={item.originalUrl}
              target="_blank"
              rel="noopener noreferrer"
              aria-label={`Open ${item.title}`}
              title="Open original"
              className="mt-0.5 inline-flex size-6 shrink-0 items-center justify-center rounded-md border border-[var(--border-subtle)] bg-[var(--surface-2)]/60 text-[var(--text-muted)] transition-colors hover:border-[var(--accent-signal)]/50 hover:text-[var(--text-primary)]"
            >
              <ExternalLink className="size-3" strokeWidth={1.5} />
            </a>
          </div>
          {!item.thumbnailUrl && (
            <span className="inline-block font-mono text-[10px] text-[var(--accent-soft)]">
              {item.label}
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center justify-between gap-1.5 border-t border-[var(--border-subtle)] pt-2">
          <div className="flex items-center gap-1.5">
            {player && (
              <button
                type="button"
                onClick={() => player.pinMedia(item)}
                aria-label={`Pin ${item.title} to persistent player`}
                className={
                  isPinned
                    ? "inline-flex h-6 items-center gap-1 rounded-md border border-[var(--accent-signal)]/60 bg-[var(--accent-muted)] px-2 text-[10.5px] font-medium text-[var(--accent-soft)]"
                    : "inline-flex h-6 items-center gap-1 rounded-md border border-[var(--border-default)] bg-[var(--surface-2)] px-2 text-[10.5px] text-[var(--text-secondary)] hover:border-[var(--memphis-ink-border)] hover:text-[var(--text-primary)]"
                }
              >
                <Pin className="size-2.5" strokeWidth={1.5} />
                <span>{isPinned ? "In Player" : "Play in Dock"}</span>
              </button>
            )}
            {onPinCard && (
              <button
                type="button"
                onClick={() =>
                  onPinCard({
                    title: item.title,
                    subtitle: item.label,
                    tag: item.label,
                    imageUrl: item.thumbnailUrl,
                    sourceUrl: item.originalUrl,
                    lane: "Explore",
                  })
                }
                aria-label={`Pin ${item.title} to Pinboard`}
                className="inline-flex h-6 items-center gap-1 rounded-md border border-[var(--border-default)] bg-[var(--surface-2)] px-2 text-[10.5px] text-[var(--text-secondary)] hover:border-[var(--memphis-ink-border)] hover:text-[var(--text-primary)]"
              >
                <span>Board</span>
              </button>
            )}
          </div>

          <button
            type="button"
            onClick={() => setCollapsed((p) => !p)}
            aria-label={collapsed ? `Show ${item.title}` : `Minimize ${item.title}`}
            className="inline-flex h-6 items-center gap-1 rounded-md px-1.5 font-mono text-[10px] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
          >
            {collapsed ? (
              <ChevronDown className="size-3" strokeWidth={1.5} />
            ) : (
              <ChevronUp className="size-3" strokeWidth={1.5} />
            )}
            <span>{collapsed ? "Show" : "Hide"}</span>
          </button>
        </div>
      </div>
    </article>
  );
}

export const MessageContent = React.memo(function MessageContent({
  content,
  isStreaming = false,
  onOpenArtifact,
  references,
  onOpenReference,
  onPinCard,
  onSendPrompt,
}: MessageContentProps) {
  const cleanContent = React.useMemo(() => {
    let text = normalizeMarkdownCodeFences(stripEmojisPreserveMarkdown(content));
    // Hide partial `aoi-block` JSON fences while streaming so raw JSON never flashes
    if (isStreaming) {
      text = text.replace(/```aoi-block[\s\S]*$/i, "").trimEnd();
    } else if (text.includes('"editorial_weather"')) {
      // When a standalone `editorial_weather` card is rendered, keep any unrelated prefix
      // (e.g. multi-tool answer before "### Ringkasan cuaca") and avoid repeating the lead prose.
      const match = text.match(/([\s\S]*?)```aoi-block[ \t]*\n([\s\S]*?)\n```/i);
      if (match && match[2].includes('"editorial_weather"')) {
        const before = match[1].trim();
        const blockFence = text.slice(match.index! + match[1].length);
        const multiToolIdx = before.search(/###\s*(?:Ringkasan cuaca|Verified weather evidence)/i);
        if (multiToolIdx > 0) {
          text = before.slice(0, multiToolIdx).trimEnd() + "\n\n" + blockFence;
        } else if (before.length <= 720) {
          text = blockFence;
        }
      }
    } else if (text.includes('"news_editorial"')) {
      // When a `news_editorial` magazine spread is attached, drop any duplicate numbered
      // prose briefing preceding it while preserving unrelated multi-tool prefixes.
      const match = text.match(/([\s\S]*?)```aoi-block[ \t]*\n([\s\S]*?)\n```/i);
      if (match && match[2].includes('"news_editorial"')) {
        const before = match[1].trim();
        const blockFence = text.slice(match.index! + match[1].length);
        const multiToolIdx = before.search(/###\s*(?:Rangkuman berita|Berita|News)/i);
        if (multiToolIdx > 0) {
          text = before.slice(0, multiToolIdx).trimEnd() + "\n\n" + blockFence;
        } else if (
          !before ||
          /(?:^|\n)\s*(?:\*\*)?1[.)]\s+\S/.test(before) ||
          /\b(?:snippet|cuplikan|rangkuman berita|news briefing)\b/i.test(before) ||
          before.length <= 420
        ) {
          text = blockFence;
        }
      }
    }
    return text;
  }, [content, isStreaming]);
  const mediaEmbeds = React.useMemo(
    () => (isStreaming ? [] : extractMediaEmbeds(cleanContent)),
    [cleanContent, isStreaming],
  );

  const isLongForm = !isStreaming && cleanContent.length >= 160;

  return (
    <div
      className={
        isLongForm
          ? "editorial-longform min-w-0 space-y-3 text-[14px] leading-relaxed text-[var(--text-primary)]"
          : "min-w-0 space-y-2.5 text-[14px] leading-relaxed text-[var(--text-primary)]"
      }
    >
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        // Model and tool output is untrusted: never let it contribute raw HTML nodes.
        // There is no rehype-raw in the pipeline, and this keeps that invariant explicit
        // so a future plugin change cannot quietly turn prompt injection into markup.
        skipHtml
        components={{
          h1: ({ children }) => (
            <h1 className="font-editorial pt-1.5 text-[26px] leading-[1.18] text-[var(--text-primary)]">
              {children}
            </h1>
          ),
          h2: ({ children }) => (
            <h2 className="font-editorial pt-1.5 text-[21px] leading-[1.22] text-[var(--text-primary)]">
              {children}
            </h2>
          ),
          h3: ({ children }) => (
            <h3 className="pt-1 text-sm font-semibold tracking-tight text-[var(--text-primary)]">
              {children}
            </h3>
          ),
          p: ({ children }) => (
            <p className="max-w-[96ch] text-[14.5px] leading-[1.7] text-[var(--text-primary)]">
              {children}
            </p>
          ),
          ul: ({ children }) => (
            <ul className="max-w-[96ch] list-disc space-y-1.5 pl-5 text-[14px] text-[var(--text-primary)] marker:text-[var(--accent-soft)]/70">
              {children}
            </ul>
          ),
          ol: ({ children }) => (
            <ol className="max-w-[96ch] list-decimal space-y-1.5 pl-5 text-[14px] text-[var(--text-primary)] marker:text-[var(--accent-soft)]/80">
              {children}
            </ol>
          ),
          li: ({ children }) => <li className="leading-[1.65]">{children}</li>,
          blockquote: ({ children }) => (
            <blockquote className="max-w-[92ch] rounded-r-lg border-l-2 border-[var(--accent-soft)]/70 bg-[var(--surface-2)]/55 px-4 py-2.5 text-[13.5px] italic leading-relaxed text-[var(--text-secondary)]">
              {children}
            </blockquote>
          ),
          table: ({ children }) => (
            <div className="my-2.5 overflow-x-auto rounded-lg border border-[var(--border-subtle)]">
              <table className="w-full border-collapse text-left text-[13px]">
                {children}
              </table>
            </div>
          ),
          thead: ({ children }) => (
            <thead className="border-b border-[var(--border-subtle)] bg-[var(--surface-2)] text-xs text-[var(--text-secondary)]">
              {children}
            </thead>
          ),
          tbody: ({ children }) => (
            <tbody className="divide-y divide-[var(--border-subtle)] bg-[var(--bg-base)]/60">
              {children}
            </tbody>
          ),
          th: ({ children }) => (
            <th className="px-3 py-2 font-medium">{children}</th>
          ),
          td: ({ children }) => (
            <td className="px-3 py-2 text-[var(--text-primary)]">{children}</td>
          ),
          a: ({ href, children }) => {
            if (href?.startsWith("#aoi-ref-")) {
              const reference = references?.find((item) => item.id === href.slice(9));
              return reference && onOpenReference ? (
                <button type="button" onClick={() => onOpenReference(reference)}
                  className="break-words text-left font-medium text-[var(--accent-soft)] underline underline-offset-2 hover:text-[var(--text-primary)]">
                  {reference.title}
                </button>
              ) : <span>{children}</span>;
            }
            const safeHref =
              href && /^https?:\/\//i.test(href) ? href : undefined;
            if (!safeHref) {
              return (
                <span className="text-[var(--accent-soft)] underline">
                  {children}
                </span>
              );
            }
            const isMediaLink = Boolean(parseMediaEmbedUrl(safeHref));
            return (
              <span className="inline-flex flex-wrap items-center gap-1 align-baseline">
                <a
                  href={safeHref}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 font-medium text-[var(--accent-soft)] underline decoration-[var(--accent-signal)]/45 underline-offset-2 transition-colors duration-150 hover:text-[var(--text-primary)]"
                >
                  <span>{children}</span>
                  <ExternalLink className="size-3 shrink-0" strokeWidth={1.5} />
                </a>
                {onOpenArtifact && !isMediaLink && (
                  <button
                    type="button"
                    onClick={() =>
                      onOpenArtifact({
                        id: `url-${safeHref}`,
                        kind: "url",
                        title: safeHref.replace(/^https?:\/\//i, "").slice(0, 48),
                        content: safeHref,
                      })
                    }
                    className="inline-flex items-center gap-1 rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-1.5 py-0.5 text-[11px] font-medium text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
                  >
                    <Eye className="size-2.5" strokeWidth={1.5} />
                    <span>Preview</span>
                  </button>
                )}
              </span>
            );
          },
          pre: ({ children }) => <>{children}</>,
          code: ({ className, children }) => {
            const match = /language-([a-zA-Z0-9_-]+)/.exec(className || "");
            const lang = (match?.[1] || "").toLowerCase();
            const rawText = String(children).replace(/\n$/, "");
            const isBlock = Boolean(match) || rawText.includes("\n");
            if (!isBlock) {
              return (
                <code className="rounded bg-[var(--surface-2)] px-1.5 py-0.5 font-mono text-[12.5px] text-[var(--text-primary)]">
                  {children}
                </code>
              );
            }
            if (lang === "aoi-block" && !isStreaming) {
              const validated =
                parseValidatedAdaptiveBlock(rawText) ??
                tryRecoverTruncatedNewsBlock(rawText);
              if (validated) {
                return (
                  <AdaptiveBlockView
                    block={validated}
                    onPinCard={onPinCard}
                    onSendPrompt={onSendPrompt}
                  />
                );
              }
            }
            return (
              <CodeBlock
                language={match?.[1] || ""}
                code={rawText}
                onOpenArtifact={onOpenArtifact}
              />
            );
          },
        }}
      >
        {cleanContent}
      </ReactMarkdown>

      {isStreaming && (
        <span
          aria-hidden="true"
          className="ml-1 inline-block h-3.5 w-1.5 animate-pulse rounded-xs bg-[var(--accent-signal)] align-middle"
        />
      )}

      {mediaEmbeds.length > 0 && (
        <section
          aria-label="Embedded media players"
          className="mt-4 space-y-3 border-t border-[var(--border-subtle)] pt-4"
        >
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <div>
              <span className="font-hand text-[19px] leading-none text-[var(--accent-soft)]">
                curated media
              </span>
              <h3 className="font-editorial text-[22px] leading-tight text-[var(--text-primary)]">
                {mediaEmbeds.length} {mediaEmbeds.length === 1 ? "Media Pick" : "Media Picks"}
              </h3>
            </div>
            <span className="font-mono text-[10.5px] text-[var(--text-muted)]">
              Click thumbnail to play inline
            </span>
          </div>
          <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4">
            {mediaEmbeds.map((item) => (
              <MediaEmbedCard key={item.id} item={item} onPinCard={onPinCard} />
            ))}
          </div>
        </section>
      )}
    </div>
  );
});

export default MessageContent;
