import * as React from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Check, ChevronDown, ChevronUp, Copy, ExternalLink, Eye, Pin, Play } from "lucide-react";

import {
  normalizePreviewKind,
  type PreviewArtifact,
} from "@/components/chat/chat-storage";
import { useMediaPlayer } from "@/contexts/MediaPlayerContext";
import { stripEmojis } from "@/lib/humanize";
import {
  extractMediaEmbeds,
  type MediaEmbedItem,
} from "@/lib/media-embed";

export interface MessageContentProps {
  content: string;
  isStreaming?: boolean;
  onOpenArtifact?: (artifact: PreviewArtifact) => void;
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
  const previewKind = normalizePreviewKind(language);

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
    <div className="my-3 overflow-hidden rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-base)]">
      <div className="flex items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[var(--surface-2)]/70 px-3 py-1.5">
        <span className="font-mono text-xs text-[var(--text-secondary)]">
          {language || "code"}
        </span>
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
            onClick={() => void handleCopy()}
            className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 text-xs text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
          >
            {copied ? (
              <Check className="size-3.5 text-[#4ade80]" strokeWidth={1.5} />
            ) : (
              <Copy className="size-3.5" strokeWidth={1.5} />
            )}
            <span>{copied ? "Copied" : "Copy"}</span>
          </button>
        </div>
      </div>
      <pre className="max-h-[340px] overflow-auto p-3.5 font-mono text-xs leading-relaxed text-[var(--text-primary)]">
        <code>{code}</code>
      </pre>
    </div>
  );
}

function MediaEmbedCard({ item }: { item: MediaEmbedItem }) {
  const [collapsed, setCollapsed] = React.useState(false);
  const [failed, setFailed] = React.useState(false);
  const iframeRef = React.useRef<HTMLIFrameElement>(null);
  const player = useMediaPlayer();

  // YouTube iframes communicate errors (incl. Error 153 / embed-disabled) via
  // postMessage using the YT IFrame API wire format — NOT via the DOM onerror
  // event. We listen globally and match against our specific iframe's
  // contentWindow so we don't react to unrelated messages.
  React.useEffect(() => {
    if (item.platform !== "youtube" && item.platform !== "youtube_shorts") return;

    function onMessage(evt: MessageEvent) {
      // Only handle messages from our iframe
      if (iframeRef.current && evt.source !== iframeRef.current.contentWindow) return;

      // YouTube postMessage payloads are JSON strings
      let data: Record<string, unknown>;
      try {
        data = typeof evt.data === "string" ? (JSON.parse(evt.data) as Record<string, unknown>) : (evt.data as Record<string, unknown>);
      } catch {
        return;
      }

      // YouTube IFrame API: { event: "onError", info: <errorCode> }
      // Error codes: 2=bad param, 5=HTML5 error, 100=not found/private,
      //              101/150=embed disabled (same as Error 153 in player UI).
      if (data?.event === "onError") {
        const code = data.info as number;
        if ([2, 5, 100, 101, 150].includes(code)) {
          setFailed(true);
        }
      }

      // Some YouTube iframe builds send { info: { error: 153 } } or flat { error: 153 }
      if (
        (typeof (data?.info as Record<string, unknown>)?.error === "number" &&
          [100, 101, 150, 153].includes((data.info as Record<string, unknown>).error as number)) ||
        (typeof data?.error === "number" && [100, 101, 150, 153].includes(data.error as number))
      ) {
        setFailed(true);
      }
    }

    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [item.platform]);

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
          {failed ? (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-3 text-xs text-[var(--text-secondary)]">
              <span>
                {item.platform === "youtube" || item.platform === "youtube_shorts"
                  ? "This video has embedding disabled by the uploader."
                  : "Embedded player was blocked by browser/source policy."}
              </span>
              <a
                href={item.originalUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="font-medium text-[var(--accent-soft)] underline"
              >
                Watch on {item.label}
              </a>
            </div>
          ) : item.platform === "video_file" ? (
            <video
              controls
              playsInline
              preload="metadata"
              src={item.embedUrl}
              onError={() => setFailed(true)}
              className="aspect-video w-full rounded-lg bg-black"
            />
          ) : item.platform === "audio_file" ? (
            <audio
              controls
              preload="metadata"
              src={item.embedUrl}
              onError={() => setFailed(true)}
              className="w-full"
            />
            ) : item.aspect === "portrait" ? (
            <div className="mx-auto w-full max-w-[340px]">
              <iframe
                ref={item.platform === "youtube_shorts" ? iframeRef : undefined}
                src={item.embedUrl}
                title={item.title}
                loading="lazy"
                referrerPolicy="strict-origin-when-cross-origin"
                allow="autoplay; encrypted-media; picture-in-picture; fullscreen; clipboard-write"
                allowFullScreen
                onError={() => setFailed(true)}
                className="h-[520px] w-full rounded-lg border-0 bg-black"
              />
            </div>
          ) : item.aspect === "spotify_compact" ? (
            <iframe
              src={item.embedUrl}
              title={item.title}
              loading="lazy"
              referrerPolicy="strict-origin-when-cross-origin"
              allow="autoplay; clipboard-write; encrypted-media; fullscreen; picture-in-picture"
              onError={() => setFailed(true)}
              className="h-[152px] w-full rounded-lg border-0 bg-transparent"
            />
          ) : item.aspect === "spotify_tall" ? (
            <iframe
              src={item.embedUrl}
              title={item.title}
              loading="lazy"
              referrerPolicy="strict-origin-when-cross-origin"
              allow="autoplay; clipboard-write; encrypted-media; fullscreen; picture-in-picture"
              onError={() => setFailed(true)}
              className="h-[352px] w-full rounded-lg border-0 bg-transparent"
            />
          ) : (
            <iframe
              ref={item.platform === "youtube" ? iframeRef : undefined}
              src={item.embedUrl}
              title={item.title}
              loading="lazy"
              referrerPolicy="strict-origin-when-cross-origin"
              allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share; fullscreen"
              allowFullScreen
              onError={() => setFailed(true)}
              className="aspect-video w-full rounded-lg border-0 bg-black"
            />
          )}
        </div>
      )}
    </div>
  );
}

export const MessageContent = React.memo(function MessageContent({
  content,
  isStreaming = false,
  onOpenArtifact,
}: MessageContentProps) {
  const cleanContent = React.useMemo(() => stripEmojis(content), [content]);
  const mediaEmbeds = React.useMemo(
    () => (isStreaming ? [] : extractMediaEmbeds(cleanContent)),
    [cleanContent, isStreaming],
  );

  return (
    <div className="min-w-0 space-y-2.5 text-[14px] leading-relaxed text-[var(--text-primary)]">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          h1: ({ children }) => (
            <h1 className="pt-1 text-base font-semibold tracking-tight text-[var(--text-primary)]">
              {children}
            </h1>
          ),
          h2: ({ children }) => (
            <h2 className="pt-1 text-[15px] font-semibold tracking-tight text-[var(--text-primary)]">
              {children}
            </h2>
          ),
          h3: ({ children }) => (
            <h3 className="pt-1 text-sm font-semibold text-[var(--text-primary)]">
              {children}
            </h3>
          ),
          p: ({ children }) => (
            <p className="text-[14px] leading-relaxed text-[var(--text-primary)]">
              {children}
            </p>
          ),
          ul: ({ children }) => (
            <ul className="list-disc space-y-1 pl-5 text-[14px] text-[var(--text-primary)]">
              {children}
            </ul>
          ),
          ol: ({ children }) => (
            <ol className="list-decimal space-y-1 pl-5 text-[14px] text-[var(--text-primary)]">
              {children}
            </ol>
          ),
          li: ({ children }) => <li className="leading-relaxed">{children}</li>,
          blockquote: ({ children }) => (
            <blockquote className="rounded-r-lg border-l-2 border-[var(--accent-signal)]/60 bg-[var(--surface-2)]/50 px-3.5 py-2 text-[13px] text-[var(--text-secondary)]">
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
            const rawText = String(children).replace(/\n$/, "");
            const isBlock = Boolean(match) || rawText.includes("\n");
            if (!isBlock) {
              return (
                <code className="rounded bg-[var(--surface-2)] px-1.5 py-0.5 font-mono text-[12.5px] text-[var(--text-primary)]">
                  {children}
                </code>
              );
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
