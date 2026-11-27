import * as React from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Check, Copy, ExternalLink, Eye } from "lucide-react";

import {
  normalizePreviewKind,
  type PreviewArtifact,
} from "@/components/chat/chat-storage";
import { stripEmojis } from "@/lib/humanize";

export interface MessageContentProps {
  content: string;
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

export const MessageContent = React.memo(function MessageContent({
  content,
  onOpenArtifact,
}: MessageContentProps) {
  const cleanContent = React.useMemo(() => stripEmojis(content), [content]);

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
    </div>
  );
});

export default MessageContent;
