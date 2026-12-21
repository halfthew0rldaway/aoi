import * as React from "react";
import { motion } from "motion/react";
import {
  Activity,
  BookmarkPlus,
  Brain,
  Check,
  CheckSquare,
  ChevronDown,
  ChevronRight,
  Copy,
  Eye,
  Folder,
  GitBranch,
  Mail,
  Maximize2,
  PenLine,
  Pin,
  FileText,
  RefreshCw,
  Scale,
  Sparkles,
  Volume2,
} from "lucide-react";

import type { PinnableCardPayload } from "@/components/chat/AdaptiveResponseBlocks";
import {
  formatArtifactFileSize,
  type ArtifactPreviewSelection,
} from "@/components/chat/chat-storage";
import { MessageContent } from "@/components/chat/MessageContent";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import type { ChatMessageRecord, ChatReference } from "@/types/nexus";

export interface ChatMessageRowProps {
  msg: ChatMessageRecord;
  isLast: boolean;
  isCopied: boolean;
  isPushed: boolean;
  isSavedToBrain?: boolean;
  reducedMotion: boolean;
  ttsSupported: boolean;
  isSpeaking: boolean;
  onCopy: (msg: ChatMessageRecord) => void;
  onSpeak: (content: string) => void;
  onStopSpeaking: () => void;
  onRegenerate: () => void;
  onPushToPocketDock: (msg: ChatMessageRecord) => void;
  onSaveToBrain?: (msg: ChatMessageRecord) => void;
  onUpdateNote?: (msgId: string, note: string) => void;
  onPinCard?: (card: PinnableCardPayload) => void;
  onSendPrompt?: (prompt: string) => void;
  onOpenReference?: (reference: ChatReference) => void;
  onOpenArtifact: (artifact: ArtifactPreviewSelection, messageId?: string) => void;
  onOpenLightbox?: (media: { url: string; name: string; mimeType?: string; sizeBytes?: number }) => void;
  onOpenCouncil?: () => void;
  onBranchFromMessage?: (msgId: string) => void;
}

function formatCompactTokens(n?: number | null): string {
  if (n == null || Number.isNaN(n)) return "—";
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`;
  if (n >= 10_000) return `${(n / 1_000).toFixed(1)}k`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(2)}k`;
  return String(n);
}

export const ChatMessageRow = React.memo(function ChatMessageRow({
  msg,
  isLast,
  isCopied,
  isPushed,
  isSavedToBrain = false,
  reducedMotion,
  ttsSupported,
  isSpeaking,
  onCopy,
  onSpeak,
  onStopSpeaking,
  onRegenerate,
  onPushToPocketDock,
  onSaveToBrain,
  onUpdateNote,
  onPinCard,
  onSendPrompt,
  onOpenArtifact,
  onOpenReference,
  onOpenLightbox,
  onOpenCouncil,
  onBranchFromMessage,
}: ChatMessageRowProps) {
  const isUser = msg.role === "user";
  const isStreamingMsg = msg.status === "streaming";
  const [usageExpanded, setUsageExpanded] = React.useState(false);
  const [editingNote, setEditingNote] = React.useState(false);
  const [noteDraft, setNoteDraft] = React.useState(msg.personalNote ?? "");
  React.useEffect(() => {
    setNoteDraft(msg.personalNote ?? "");
  }, [msg.personalNote]);
  const sourceReferences = msg.references?.filter((reference) => !msg.content.includes("#aoi-ref-" + reference.id)) ?? [];
  const featuredFile = !isStreamingMsg ? sourceReferences.find((reference) => (
    (reference.kind === "drive_file" || reference.kind === "google_doc") && reference.mime_type
  )) : undefined;
  const usage = msg.usage;
  const hasUsage =
    !isUser &&
    !isStreamingMsg &&
    Boolean(
      usage &&
        (usage.total_tokens != null ||
          usage.prompt_tokens != null ||
          usage.completion_tokens != null ||
          usage.model_calls > 0),
    );

  return (
    <motion.article
      initial={reducedMotion ? false : { opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.16, ease: "easeOut" }}
      className={cn(
        "flex flex-col gap-2",
        isUser ? "items-start pt-3" : "items-start",
      )}
    >
      {isUser ? (
        <div className="flex w-full flex-col items-start gap-2.5">
          {msg.attachments && msg.attachments.length > 0 && (
            <div className="flex flex-wrap justify-start gap-2">
              {msg.attachments.map((att) =>
                att.previewUrl && att.mimeType.startsWith("video/") ? (
                  <div
                    key={att.id}
                    className="group relative overflow-hidden rounded-xl border border-[var(--border-default)] bg-black"
                  >
                    <video
                      src={att.previewUrl}
                      controls
                      playsInline
                      className="max-h-60 max-w-[340px]"
                    />
                    {onOpenLightbox && (
                      <button
                        type="button"
                        onClick={() =>
                          onOpenLightbox({
                            url: att.previewUrl!,
                            name: att.name,
                            mimeType: att.mimeType,
                            sizeBytes: att.sizeBytes,
                          })
                        }
                        aria-label={`Expand ${att.name}`}
                        title="Open in media viewer"
                        className="absolute right-2 top-2 inline-flex size-7 items-center justify-center rounded-md border border-white/15 bg-[var(--overlay-backdrop)] text-white/85 opacity-0 backdrop-blur-sm transition-opacity hover:bg-black group-hover:opacity-100"
                      >
                        <Maximize2 className="size-3.5" />
                      </button>
                    )}
                  </div>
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
                        mimeType: att.mimeType,
                        sizeBytes: att.sizeBytes,
                      })
                    }
                    title={`Click to zoom & inspect ${att.name}`}
                    className="group relative overflow-hidden rounded-xl border border-[var(--border-default)] bg-[var(--bg-base)] transition-all hover:border-[var(--accent-signal)]/70 focus:outline-none"
                  >
                    <img
                      src={att.previewUrl}
                      alt={att.name}
                      className="max-h-72 max-w-[440px] object-contain transition-transform duration-200 group-hover:scale-[1.015]"
                    />
                    <span className="pointer-events-none absolute right-2 top-2 inline-flex size-6 items-center justify-center rounded-md border border-white/15 bg-[var(--overlay-backdrop)] text-white/90 opacity-0 backdrop-blur-sm transition-opacity group-hover:opacity-100">
                      <Maximize2 className="size-3" />
                    </span>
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
            <div className="handwritten-prompt w-full whitespace-pre-wrap break-words py-1">
              {msg.content}
            </div>
          )}
        </div>
      ) : (
        <div className="w-full space-y-2.5">
          {/* Friday editorial metadata bar */}
          <div className="flex flex-wrap items-center gap-2 border-t border-[var(--border-subtle)] pt-3 text-xs text-[var(--text-muted)]">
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

          {/* Bubble-less Editorial Canvas Response */}
          <div className="w-full py-1">
            {msg.content ? (
              <MessageContent
                content={msg.content}
                isStreaming={isStreamingMsg}
                onOpenArtifact={onOpenArtifact}
                references={msg.references}
                onOpenReference={onOpenReference}
                onPinCard={onPinCard}
                onSendPrompt={onSendPrompt}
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

          {onOpenReference && featuredFile && (
            <button type="button" onClick={() => onOpenReference(featuredFile)} aria-label={"Preview " + featuredFile.title}
              className="flex max-w-full items-center gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-2)]/70 px-2.5 py-2 text-left hover:border-[var(--border-default)]">
              <FileText className="size-4 shrink-0 text-[var(--accent-soft)]" aria-hidden="true" />
              <span className="min-w-0">
                <span className="block truncate text-xs font-medium">{featuredFile.title}</span>
                <span className="block truncate text-[11px] text-[var(--text-muted)]">
                  {[featuredFile.account_label,
                    featuredFile.kind === "google_doc" ? "Google Docs" : featuredFile.mime_type,
                    featuredFile.size_bytes == null ? undefined : formatArtifactFileSize(featuredFile.size_bytes),
                    featuredFile.modified_time?.slice(0, 10)].filter(Boolean).join(" · ")}
                </span>
              </span>
            </button>
          )}
          {onOpenReference && msg.references && msg.references.length > 0 && (
            <div
              aria-label="Source references"
              className="flex min-w-0 flex-wrap items-center gap-1.5 rounded-xl border border-[var(--border-default)] bg-[var(--surface-2)]/75 px-3 py-2"
            >
              <span className="mr-1 font-mono text-[9.5px] uppercase tracking-[0.14em] text-[var(--text-muted)]">
                Sources ({msg.references.length})
              </span>
              {(isStreamingMsg ? msg.references : sourceReferences.filter((ref) => ref.id !== featuredFile?.id))
                .slice(0, 6).map((reference) => (
                <button key={reference.id} type="button" onClick={() => onOpenReference(reference)}
                  title={reference.title}
                  className="inline-flex max-w-full items-center gap-1.5 rounded-md border border-[var(--border-subtle)] bg-white/[0.025] px-2 py-1 text-xs text-[var(--accent-soft)] transition-colors hover:border-[var(--accent-signal)]/50 hover:text-[var(--text-primary)]">
                  {reference.kind === "drive_folder" ? <Folder className="size-3 shrink-0" aria-hidden="true" />
                    : reference.kind === "gmail_message" ? <Mail className="size-3 shrink-0" aria-hidden="true" />
                      : <FileText className="size-3 shrink-0" aria-hidden="true" />}
                  <span className="truncate">{reference.title}</span>
                </button>
              ))}
            </div>
          )}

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

          {/* Inline Personal Handwritten Margin Note */}
          {!isStreamingMsg && (editingNote || msg.personalNote) && (
            <div className="border-l-2 border-[var(--accent-signal)]/45 pl-3">
              {editingNote ? (
                <input
                  type="text"
                  autoFocus
                  value={noteDraft}
                  onChange={(e) => setNoteDraft(e.target.value)}
                  placeholder="Jot a margin note (Enter to save)..."
                  aria-label="Personal margin note"
                  onBlur={() => {
                    onUpdateNote?.(msg.id, noteDraft.trim());
                    setEditingNote(false);
                  }}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      onUpdateNote?.(msg.id, noteDraft.trim());
                      setEditingNote(false);
                    } else if (e.key === "Escape") {
                      setNoteDraft(msg.personalNote ?? "");
                      setEditingNote(false);
                    }
                  }}
                  className="w-full max-w-3xl rounded-md border border-[var(--accent-signal)]/40 bg-[#0c0e15] px-2.5 py-1 text-xs text-[var(--accent-soft)] placeholder:text-[var(--text-muted)] focus:outline-none"
                />
              ) : (
                <button
                  type="button"
                  onClick={() => setEditingNote(true)}
                  title="Click to edit margin note"
                  className="text-left font-hand text-[19px] leading-snug text-[var(--accent-soft)] hover:text-[#93c5fd]"
                >
                  ↳ {msg.personalNote}
                </button>
              )}
            </div>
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

              {onSaveToBrain && (
                <button
                  type="button"
                  onClick={() => onSaveToBrain(msg)}
                  className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                >
                  {isSavedToBrain ? (
                    <Check className="size-3 text-[#4ade80]" strokeWidth={1.5} />
                  ) : (
                    <BookmarkPlus className="size-3" strokeWidth={1.5} />
                  )}
                  <span>{isSavedToBrain ? "Saved to Brain" : "Save to Brain"}</span>
                </button>
              )}

              {onUpdateNote && (
                <button
                  type="button"
                  onClick={() => setEditingNote(true)}
                  className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                >
                  <PenLine className="size-3" strokeWidth={1.5} />
                  <span>{msg.personalNote ? "Edit Note" : "Add Note"}</span>
                </button>
              )}

              {onPinCard && (
                <button
                  type="button"
                  onClick={() => {
                    const firstLine = msg.content
                      .split("\n")
                      .find((line) => line.trim() && !line.trim().startsWith("```"))
                      ?.replace(/^[#*\-\s]+/, "")
                      .trim()
                      .slice(0, 90);
                    onPinCard({
                      title: firstLine || "Friday Insight",
                      subtitle: msg.content.replace(/```[\s\S]*?```/g, "").trim().slice(0, 220),
                      note: msg.personalNote,
                      tag: "Chat",
                    });
                  }}
                  className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                >
                  <Pin className="size-3" strokeWidth={1.5} />
                  <span>Pin to Board</span>
                </button>
              )}

              {onBranchFromMessage && (
                <button
                  type="button"
                  onClick={() => onBranchFromMessage(msg.id)}
                  title="Explore an alternative direction from this message without altering the original thread"
                  className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
                >
                  <GitBranch className="size-3" strokeWidth={1.5} />
                  <span>Branch</span>
                </button>
              )}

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

              {hasUsage && usage && (
                <button
                  type="button"
                  onClick={() => setUsageExpanded((prev) => !prev)}
                  aria-expanded={usageExpanded}
                  aria-label="Toggle token usage details"
                  className="ml-auto inline-flex h-7 items-center gap-1.5 rounded-md border border-[var(--border-subtle)]/70 bg-[var(--surface-1)]/70 px-2 font-mono-tabular text-[11px] text-[var(--text-muted)] transition-colors hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
                >
                  <Activity className="size-3 text-[var(--text-muted)]" strokeWidth={1.5} />
                  <span>
                    {usage.total_tokens != null
                      ? `${formatCompactTokens(usage.total_tokens)} tok`
                      : `${usage.model_calls} call${usage.model_calls === 1 ? "" : "s"}`}
                  </span>
                  {typeof usage.cached_tokens === "number" && usage.cached_tokens > 0 && (
                    <span className="hidden text-[var(--text-muted)]/85 sm:inline">
                      · {formatCompactTokens(usage.cached_tokens)} cached
                    </span>
                  )}
                  {(usage.latency_ms ?? msg.latencyMs) != null && (
                    <span className="hidden text-[var(--text-muted)]/85 sm:inline">
                      · {((usage.latency_ms ?? msg.latencyMs ?? 0) / 1000).toFixed(1)}s
                    </span>
                  )}
                  {usageExpanded ? (
                    <ChevronDown className="size-3" />
                  ) : (
                    <ChevronRight className="size-3" />
                  )}
                </button>
              )}
            </div>
          )}

          {/* Expandable Turn Token & Execution Breakdown */}
          {hasUsage && usage && usageExpanded && (
            <div className="ml-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)]/90 px-3 py-2.5 text-[11px] text-[var(--text-secondary)]">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] pb-1.5">
                <span className="font-mono text-[var(--text-primary)]">
                  {usage.model || msg.model || "unknown"}{" "}
                  <span className="text-[var(--text-muted)]">
                    ({usage.provider || msg.engine || "provider"})
                  </span>
                </span>
                <span className="text-[10px] uppercase tracking-wider text-[var(--text-muted)]">
                  {usage.usage_source === "provider_reported"
                    ? "Provider-reported"
                    : usage.usage_source === "estimated"
                      ? "Estimated"
                      : "Usage unavailable"}
                </span>
              </div>
              <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1.5 font-mono-tabular sm:grid-cols-4">
                <div>
                  <dt className="text-[10px] text-[var(--text-muted)]">Total Input</dt>
                  <dd className="text-[var(--text-primary)]">
                    {usage.prompt_tokens != null ? usage.prompt_tokens.toLocaleString() : "—"}
                  </dd>
                </div>
                <div>
                  <dt className="text-[10px] text-[var(--text-muted)]">Cached Input</dt>
                  <dd className="text-[var(--text-primary)]">
                    {usage.cached_tokens != null ? usage.cached_tokens.toLocaleString() : "—"}
                  </dd>
                </div>
                <div>
                  <dt className="text-[10px] text-[var(--text-muted)]">Uncached Input</dt>
                  <dd className="text-[var(--text-primary)]">
                    {usage.uncached_prompt_tokens != null
                      ? usage.uncached_prompt_tokens.toLocaleString()
                      : "—"}
                  </dd>
                </div>
                <div>
                  <dt className="text-[10px] text-[var(--text-muted)]">Output</dt>
                  <dd className="text-[var(--text-primary)]">
                    {usage.completion_tokens != null
                      ? usage.completion_tokens.toLocaleString()
                      : "—"}
                  </dd>
                </div>
                {typeof usage.reasoning_tokens === "number" && usage.reasoning_tokens > 0 && (
                  <div>
                    <dt className="text-[10px] text-[var(--text-muted)]">
                      Reasoning (incl. in output)
                    </dt>
                    <dd className="text-[var(--text-primary)]">
                      {usage.reasoning_tokens.toLocaleString()}
                    </dd>
                  </div>
                )}
                <div>
                  <dt className="text-[10px] text-[var(--text-muted)]">Total Tokens</dt>
                  <dd className="font-semibold text-[var(--text-primary)]">
                    {usage.total_tokens != null ? usage.total_tokens.toLocaleString() : "—"}
                  </dd>
                </div>
                <div>
                  <dt className="text-[10px] text-[var(--text-muted)]">
                    Calls / Tools / Rounds
                  </dt>
                  <dd className="text-[var(--text-primary)]">
                    {usage.model_calls ?? 0} / {usage.tool_calls ?? 0} / {usage.tool_rounds ?? 0}
                  </dd>
                </div>
                <div>
                  <dt className="text-[10px] text-[var(--text-muted)]">Latency</dt>
                  <dd className="text-[var(--text-primary)]">
                    {(usage.latency_ms ?? msg.latencyMs) != null
                      ? `${((usage.latency_ms ?? msg.latencyMs ?? 0) / 1000).toFixed(2)}s`
                      : "—"}
                  </dd>
                </div>
                <div>
                  <dt className="text-[10px] text-[var(--text-muted)]">Est. Cost</dt>
                  <dd className="text-[var(--text-secondary)]">
                    {usage.cost_status === "known" && usage.cost_usd != null
                      ? `$${usage.cost_usd.toFixed(5)}`
                      : "Unavailable"}
                  </dd>
                </div>
              </dl>
            </div>
          )}
        </div>
      )}
    </motion.article>
  );
});
