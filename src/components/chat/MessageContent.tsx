import * as React from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Check, ChevronDown, ChevronUp, Copy, ExternalLink, Eye, Pin, Play } from "lucide-react";

import {
  AdaptiveBlockView,
  parseValidatedAdaptiveBlock,
  type PinnableCardPayload,
} from "@/components/chat/AdaptiveResponseBlocks";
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
    <div className="my-3.5 overflow-hidden rounded-xl border border-[var(--border-default)]/80 bg-[#090b10] shadow-md">
      <div className="flex items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[var(--surface-2)]/90 px-3.5 py-2">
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
              className="inline-flex h-7 items-center gap-1.5 rounded-md border border-[var(--accent-signal)]/40 bg-[var(--accent-muted)] px-2.5 text-xs font-medium text-[var(--accent-soft)] transition-colors duration-150 hover:border-[var(--accent-signal)] hover:text-white"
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
              <Check className="size-3.5 text-[#4ade80]" strokeWidth={1.5} />
            ) : (
              <Copy className="size-3.5" strokeWidth={1.5} />
            )}
            <span>{copied ? "Copied" : "Copy code"}</span>
          </button>
        </div>
      </div>
      <pre
        className={`max-h-[480px] overflow-auto p-4 font-mono text-[12.5px] leading-6 text-[#e4e4e7] ${
          wrapLines ? "whitespace-pre-wrap break-words" : "whitespace-pre"
        }`}
      >
        <code>{code}</code>
      </pre>
    </div>
  );
}

function MediaEmbedCard({ item }: { item: MediaEmbedItem }) {
  const [collapsed, setCollapsed] = React.useState(false);
  const player = useMediaPlayer();
  const isPinned = Boolean(player?.queue.some((q) => q.id === item.id));

  return (
    <div className="overflow-hidden rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)]/80">
      <div className="flex items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[var(--surface-2)]/60 px-3 py-2">
        <div className="flex min-w-0 items-center gap-2">
          <Play className="size-3.5 shrink-0 text-[var(--accent-soft)]" strokeWidth={1.5} />
          <span className="shrink-0 rounded bg-[var(--bg-base)] px-1.5 py-0.5 font-mono text-[10.5px] text-[var(--text-secondary)]">
            {item.label}
          </span>
          <span className="truncate text-xs font-medium text-[var(--text-primary)]">
            {item.title}
          </span>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          {player && (
            <button
              type="button"
              onClick={() => player.pinMedia(item)}
              aria-label={`Pin ${item.title} to persistent player`}
              className={
                isPinned
                  ? "inline-flex h-7 items-center gap-1 rounded-md border border-[var(--accent-signal)]/60 bg-[var(--accent-muted)] px-2 text-[11px] font-medium text-[var(--accent-soft)]"
                  : "inline-flex h-7 items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2 text-[11px] text-[var(--text-secondary)] hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
              }
            >
              <Pin className="size-3" strokeWidth={1.5} />
              <span className="hidden sm:inline">{isPinned ? "Pinned" : "Pin"}</span>
            </button>
          )}
          <button
            type="button"
            onClick={() => setCollapsed((p) => !p)}
            aria-label={collapsed ? `Show ${item.title}` : `Minimize ${item.title}`}
            className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2 text-[11px] text-[var(--text-secondary)] hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
          >
            {collapsed ? (
              <ChevronDown className="size-3.5" strokeWidth={1.5} />
            ) : (
              <ChevronUp className="size-3.5" strokeWidth={1.5} />
            )}
            <span className="hidden sm:inline">{collapsed ? "Show" : "Hide"}</span>
          </button>
          <a
            href={item.originalUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2 text-[11px] text-[var(--text-secondary)] hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
          >
            <ExternalLink className="size-3" strokeWidth={1.5} />
            <span>Open</span>
          </a>
        </div>
      </div>

      {!collapsed && (
        <div className="p-2.5">
          <MediaEmbedFrame item={item} variant="card" />
        </div>
      )}
    </div>
  );
}

export const MessageContent = React.memo(function MessageContent({
  content,
  isStreaming = false,
  onOpenArtifact,
  references,
  onOpenReference,
  onPinCard,
}: MessageContentProps) {
  const cleanContent = React.useMemo(
    () => normalizeMarkdownCodeFences(stripEmojisPreserveMarkdown(content)),
    [content],
  );
  const mediaEmbeds = React.useMemo(
    () => (isStreaming ? [] : extractMediaEmbeds(cleanContent)),
    [cleanContent, isStreaming],
  );

  return (
    <div className="min-w-0 space-y-2.5 text-[14px] leading-relaxed text-[var(--text-primary)]">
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
            <p className="text-[14.5px] leading-[1.7] text-[var(--text-primary)]">
              {children}
            </p>
          ),
          ul: ({ children }) => (
            <ul className="list-disc space-y-1.5 pl-5 text-[14px] text-[var(--text-primary)]">
              {children}
            </ul>
          ),
          ol: ({ children }) => (
            <ol className="list-decimal space-y-1.5 pl-5 text-[14px] text-[var(--text-primary)]">
              {children}
            </ol>
          ),
          li: ({ children }) => <li className="leading-[1.65]">{children}</li>,
          blockquote: ({ children }) => (
            <blockquote className="rounded-r-lg border-l-2 border-[var(--accent-soft)]/70 bg-white/[0.025] px-4 py-2.5 text-[13.5px] italic leading-relaxed text-[var(--text-secondary)]">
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
                  className="break-words text-left font-medium text-[var(--accent-soft)] underline underline-offset-2 hover:text-white">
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
            return (
              <span className="inline-flex flex-wrap items-center gap-1 align-baseline">
                <a
                  href={safeHref}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 font-medium text-[var(--accent-soft)] underline decoration-[var(--accent-signal)]/50 underline-offset-2 transition-colors duration-150 hover:text-white"
                >
                  <span>{children}</span>
                  <ExternalLink className="size-3 shrink-0" strokeWidth={1.5} />
                </a>
                {onOpenArtifact && (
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
              const validated = parseValidatedAdaptiveBlock(rawText);
              if (validated) {
                return <AdaptiveBlockView block={validated} onPinCard={onPinCard} />;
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
        <div
          aria-label="Embedded media players"
          className="grid grid-cols-1 gap-3 pt-2 lg:grid-cols-2"
        >
          {mediaEmbeds.map((item) => (
            <MediaEmbedCard key={item.id} item={item} />
          ))}
        </div>
      )}
    </div>
  );
});

export default MessageContent;
