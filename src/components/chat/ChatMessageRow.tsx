import * as React from "react";
import { motion } from "motion/react";
import {
  Brain,
  Check,
  CheckSquare,
  Copy,
  Eye,
  FileText,
  RefreshCw,
  Scale,
  Sparkles,
  Volume2,
} from "lucide-react";

import {
  formatArtifactFileSize,
  type ArtifactPreviewSelection,
} from "@/components/chat/chat-storage";
import { MessageContent } from "@/components/chat/MessageContent";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import type { ChatMessageRecord } from "@/types/nexus";

export interface ChatMessageRowProps {
  msg: ChatMessageRecord;
  isLast: boolean;
  isCopied: boolean;
  isPushed: boolean;
  reducedMotion: boolean;
  ttsSupported: boolean;
  isSpeaking: boolean;
  onCopy: (msg: ChatMessageRecord) => void;
  onSpeak: (content: string) => void;
  onStopSpeaking: () => void;
  onRegenerate: () => void;
  onPushToPocketDock: (msg: ChatMessageRecord) => void;
  onOpenArtifact: (artifact: ArtifactPreviewSelection, messageId?: string) => void;
  onOpenLightbox?: (media: { url: string; name: string; sizeBytes?: number }) => void;
  onOpenCouncil?: () => void;
}

export const ChatMessageRow = React.memo(function ChatMessageRow({
  msg,
  isLast,
  isCopied,
  isPushed,
  reducedMotion,
  ttsSupported,
  isSpeaking,
  onCopy,
  onSpeak,
  onStopSpeaking,
  onRegenerate,
  onPushToPocketDock,
  onOpenArtifact,
  onOpenLightbox,
  onOpenCouncil,
}: ChatMessageRowProps) {
  const isUser = msg.role === "user";
  const isStreamingMsg = msg.status === "streaming";

  return (
    <motion.article
      initial={reducedMotion ? false : { opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.16, ease: "easeOut" }}
      className={cn(
        "flex flex-col gap-2",
        isUser ? "items-end" : "items-start",
      )}
    >
      {isUser ? (
        <div className="flex max-w-[85%] flex-col items-end gap-2">
          {msg.attachments && msg.attachments.length > 0 && (
            <div className="flex flex-wrap justify-end gap-2">
              {msg.attachments.map((att) =>
                att.previewUrl && att.mimeType.startsWith("video/") ? (
                  <video
                    key={att.id}
                    src={att.previewUrl}
                    controls
                    playsInline
                    className="max-h-60 max-w-[340px] rounded-xl border border-[var(--border-default)] bg-black"
                  />
                ) : att.previewUrl && att.mimeType.startsWith("audio/") ? (
                  <div
                    key={att.id}
                    className="flex flex-col gap-1 rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] p-2.5"
                  >
                    <span className="max-w-[240px] truncate font-mono text-[11px] text-[var(--text-secondary)]">
                      {att.name}
                    </span>
                    <audio src={att.previewUrl} controls className="h-8 max-w-[260px]" />
                  </div>
                ) : att.previewUrl ? (
                  <button
                    key={att.id}
                    type="button"
                    onClick={() =>
                      onOpenLightbox?.({
                        url: att.previewUrl!,
                        name: att.name,
                        sizeBytes: att.sizeBytes,
                      })
                    }
                    title={`Click to view ${att.name} full size`}
                    className="group relative overflow-hidden rounded-xl border border-[var(--border-default)] bg-[#09090b] transition-all hover:border-[var(--accent-signal)]/70 focus:outline-none"
                  >
                    <img
                      src={att.previewUrl}
                      alt={att.name}
                      className="max-h-64 max-w-[340px] object-contain transition-transform duration-200 group-hover:scale-[1.02]"
                    />
                    <span className="pointer-events-none absolute inset-x-0 bottom-0 flex items-center justify-between gap-2 bg-gradient-to-t from-black/80 via-black/45 to-transparent px-2.5 py-1.5 font-mono text-[10px] text-white/90 opacity-0 transition-opacity group-hover:opacity-100">
                      <span className="truncate">{att.name}</span>
                      <span className="shrink-0 text-white/70">
                        {Math.max(1, Math.round(att.sizeBytes / 1024))} KB
                      </span>
                    </span>
                  </button>
                ) : (
                  <span
                    key={att.id}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] px-2.5 py-1.5 font-mono text-[11px] text-[var(--text-secondary)]"
                  >
                    <FileText className="size-3.5 text-[var(--accent-soft)]" />
                    <span className="max-w-[180px] truncate">{att.name}</span>
                    <span className="text-[10px] text-[var(--text-muted)]">
                      {Math.max(1, Math.round(att.sizeBytes / 1024))} KB
                    </span>
                  </span>
                ),
              )}
            </div>
          )}
          {msg.content && (
            <div className="rounded-2xl border border-[var(--border-default)] bg-[var(--surface-2)] px-4 py-2.5 text-[14px] leading-relaxed text-[var(--text-primary)]">
              {msg.content}
            </div>
          )}
        </div>
      ) : (
        <div className="w-full space-y-2.5">
          {/* Friday message metadata bar */}
          <div className="flex flex-wrap items-center gap-2 text-xs text-[var(--text-muted)]">
            <span className="inline-flex items-center gap-1.5 font-medium text-[var(--text-primary)]">
              {isStreamingMsg ? (
                <span
                  aria-hidden="true"
                  className="inline-block size-2 rounded-full bg-[var(--accent-signal)] motion-safe:animate-pulse"
                />
              ) : (
                <Sparkles
                  className="size-3.5 text-[var(--accent-soft)]"
                  strokeWidth={1.5}
                />
              )}
              <span>Friday</span>
            </span>

            {msg.model && (
              <span className="font-mono-tabular text-[11px]">
                {msg.model}
              </span>
            )}

            {msg.fallback && <Badge variant="warning">Fallback</Badge>}

            {typeof msg.recallCount === "number" && msg.recallCount > 0 && (
              <Badge variant="info">
                <Brain className="size-3" strokeWidth={1.5} />
                <span>{msg.recallCount} recalled</span>
              </Badge>
            )}

            {msg.status === "interrupted" && (
              <Badge variant="warning">Interrupted</Badge>
            )}

            {msg.status === "error" && <Badge variant="danger">Error</Badge>}
          </div>

          {/* Rich Markdown + Live Artifacts + Clickable Links */}
          <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--surface-1)]/80 px-4 py-3.5">
            {msg.content ? (
              <MessageContent
                content={msg.content}
                isStreaming={isStreamingMsg}
                onOpenArtifact={onOpenArtifact}
              />
            ) : (
              <div
                aria-live="polite"
                className="inline-flex items-center gap-2 font-mono text-xs text-[var(--text-secondary)]"
              >
                <span className="inline-flex items-center gap-1" aria-hidden="true">
                  <span className="size-1.5 rounded-full bg-[var(--accent-signal)] motion-safe:animate-pulse" />
                  <span className="size-1.5 rounded-full bg-[var(--accent-signal)] [animation-delay:150ms] motion-safe:animate-pulse" />
                  <span className="size-1.5 rounded-full bg-[var(--accent-signal)] [animation-delay:300ms] motion-safe:animate-pulse" />
                </span>
                <span>Thinking...</span>
              </div>
            )}
          </div>

          {msg.artifacts && msg.artifacts.length > 0 && (
            <section aria-label="Generated files" className="space-y-2">
              {msg.artifacts.map((artifact) => (
                <div
                  key={artifact.id}
                  className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-2)]/70 px-3 py-2.5"
                >
                  <FileText className="size-4 shrink-0 text-[var(--accent-soft)]" strokeWidth={1.6} />
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-[13px] font-medium text-[var(--text-primary)]">
                      {artifact.filename}
                    </div>
                    <div className="mt-0.5 flex flex-wrap items-center gap-x-2 text-[11px] text-[var(--text-secondary)]">
                      <span className="uppercase">{artifact.format}</span>
                      <span aria-hidden="true">·</span>
                      <span>{formatArtifactFileSize(artifact.size_bytes)}</span>
                      {artifact.version > 1 && (
                        <>
                          <span aria-hidden="true">·</span>
                          <span>Version {artifact.version}</span>
                        </>
                      )}
                    </div>
                  </div>
                  {artifact.status === "failed" && <Badge variant="danger">Validation failed</Badge>}
                  <button
                    type="button"
                    aria-label={`Preview ${artifact.filename}`}
                    onClick={() =>
                      onOpenArtifact(
                        { ...artifact, source: "stored" },
                        msg.id,
                      )
                    }
                    className="inline-flex h-8 items-center gap-1.5 rounded-md border border-[var(--accent-signal)]/40 bg-[var(--bg-base)] px-2.5 text-xs font-medium text-[var(--accent-soft)] transition-colors hover:border-[var(--accent-signal)] hover:text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)]"
                  >
                    <Eye className="size-3.5" strokeWidth={1.6} />
                    <span>Preview</span>
                  </button>
                </div>
              ))}
            </section>
          )}

          {/* Message Actions */}
          {!isStreamingMsg && msg.content && (
            <div className="flex flex-wrap items-center gap-1.5 pl-1">
              <button
                type="button"
                onClick={() => onCopy(msg)}
                className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
              >
                {isCopied ? (
                  <Check className="size-3 text-[#4ade80]" strokeWidth={1.5} />
                ) : (
                  <Copy className="size-3" strokeWidth={1.5} />
                )}
                <span>{isCopied ? "Copied" : "Copy"}</span>
              </button>

              {ttsSupported && (
                <button
                  type="button"
                  onClick={() =>
                    isSpeaking ? onStopSpeaking() : onSpeak(msg.content)
                  }
                  className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                >
                  <Volume2 className="size-3" strokeWidth={1.5} />
                  <span>{isSpeaking ? "Stop" : "Speak"}</span>
                </button>
              )}

              {isLast && (
                <button
                  type="button"
                  onClick={onRegenerate}
                  className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                >
                  <RefreshCw className="size-3" strokeWidth={1.5} />
                  <span>Regenerate</span>
                </button>
              )}

              <button
                type="button"
                onClick={() => onPushToPocketDock(msg)}
                className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
              >
                <CheckSquare className="size-3" strokeWidth={1.5} />
                <span>{isPushed ? "Saved to PocketDock" : "Save Task"}</span>
              </button>

              {onOpenCouncil && isLast && (
                <button
                  type="button"
                  onClick={onOpenCouncil}
                  className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                >
                  <Scale className="size-3" strokeWidth={1.5} />
                  <span>Debate in Council</span>
                </button>
              )}
            </div>
          )}
        </div>
      )}
    </motion.article>
  );
});
