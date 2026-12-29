import * as React from "react";
import { motion } from "motion/react";
import {
  AlertTriangle,
  Check,
  Code2,
  Copy,
  Download,
  ExternalLink,
  Eye,
  FileText,
  Globe,
  Monitor,
  Pin,
  RotateCcw,
  Smartphone,
  Tablet,
  X,
} from "lucide-react";

import {
  toChatArtifactMeta,
  type ArtifactPreviewSelection,
  type PreviewArtifact,
  type StoredArtifactPreview,
} from "@/components/chat/chat-storage";
import { appendPinboardCard } from "@/components/chat/PinboardView";
import { MediaEmbedFrame } from "@/components/media/MediaEmbedFrame";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import { ApiAuthError, nexusApi } from "@/lib/api";
import { parseMediaEmbedUrl } from "@/lib/media-embed";
import { cn } from "@/lib/utils";
import type { ArtifactFormat, ArtifactRecord } from "@/types/nexus";

export interface ArtifactPreviewDrawerProps {
  artifact: ArtifactPreviewSelection | null;
  onClose: () => void;
  onRequestRevision?: (artifact: StoredArtifactPreview) => void;
  onOpenConversation?: (threadId: string) => void;
  onArtifactCreated?: (artifact: ArtifactRecord, source: StoredArtifactPreview) => void;
}

type ViewportPreset = "desktop" | "tablet" | "mobile";

const VIEWPORT_WIDTH: Record<ViewportPreset, string> = {
  desktop: "100%",
  tablet: "768px",
  mobile: "390px",
};

function buildSvgSrcDoc(svgCode: string): string {
  return `<!doctype html><html><head><meta charset="utf-8"/><style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#09090b;color:#f4f4f5;padding:24px;box-sizing:border-box}svg{max-width:100%;height:auto}</style></head><body>${svgCode}</body></html>`;
}

function parseCsvRows(raw: string): string[][] {
  return raw
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => line.split(",").map((cell) => cell.trim().replace(/^"|"$/g, "")));
}

function isFrameBlockedRedirectUrl(url: string): boolean {
  return /^https?:\/\/news\.google\.com\/(?:rss\/)?articles\//i.test(url.trim());
}

function isBotBlockContent(title?: string, text?: string): boolean {
  const combined = `${title ?? ""}\n${text ?? ""}`.toLowerCase();
  return (
    combined.includes("automated queries") ||
    (combined.includes("we're sorry") && combined.includes("google")) ||
    combined.includes("protect our users, we can't process your request")
  );
}

function downloadArtifactFile(artifact: PreviewArtifact): void {
  const extMap: Record<PreviewArtifact["kind"], string> = {
    html: "html",
    svg: "svg",
    json: "json",
    csv: "csv",
    markdown: "md",
    url: "txt",
  };
  const blob = new Blob([artifact.content], {
    type: "text/plain;charset=utf-8",
  });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `friday-artifact.${extMap[artifact.kind]}`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

function InlineArtifactPreviewDrawer({
  artifact,
  onClose,
}: {
  artifact: PreviewArtifact | null;
  onClose: () => void;
}) {
  const reducedMotion = usePrefersReducedMotion();
  const [tab, setTab] = React.useState<"preview" | "source">("preview");
  const [viewport, setViewport] = React.useState<ViewportPreset>("desktop");
  const [copied, setCopied] = React.useState(false);
  const [pinned, setPinned] = React.useState(false);
  const [frameKey, setFrameKey] = React.useState(0);
  const isUrlArtifact = artifact?.kind === "url";
  const initialUrlMode =
    artifact?.kind === "url" && isFrameBlockedRedirectUrl(artifact.content)
      ? "reader"
      : "iframe";
  const [urlMode, setUrlMode] = React.useState<"reader" | "snapshot" | "iframe">(initialUrlMode);
  const [snapshotState, setSnapshotState] = React.useState<{
    loading: boolean;
    dataUrl?: string;
    finalUrl?: string;
    title?: string;
    error?: string;
  }>({ loading: false });
  const [readerState, setReaderState] = React.useState<{
    loading: boolean;
    finalUrl?: string;
    title?: string;
    domain?: string;
    author?: string;
    publishedAt?: string;
    content?: string;
    blockedReason?: string;
    error?: string;
  }>({ loading: false });

  React.useEffect(() => {
    setTab("preview");
    setPinned(false);
    setFrameKey((k) => k + 1);
    setUrlMode(
      artifact?.kind === "url" && isFrameBlockedRedirectUrl(artifact.content)
        ? "reader"
        : "iframe",
    );
    setReaderState({ loading: false });
    setSnapshotState({ loading: false });
  }, [artifact?.id, artifact?.content, artifact?.kind]);

  React.useEffect(() => {
    if (!isUrlArtifact || !artifact || urlMode !== "reader") return;
    if (parseMediaEmbedUrl(artifact.content, artifact.title)) return;
    const controller = new AbortController();
    setReaderState({ loading: true });
    nexusApi
      .webFetch(artifact.content, {
        allowBrowserEscalation: true,
        forceRefresh: frameKey > 0,
        signal: controller.signal,
      })
      .then((res) => {
        if (controller.signal.aborted) return;
        const body = (res.markdown || res.text || "").trim();
        if (!res.ok || res.blocked) {
          setReaderState({
            loading: false,
            finalUrl: res.final_url || undefined,
            error: res.error || "Unable to fetch article preview.",
          });
          return;
        }
        if (isBotBlockContent(res.title, body)) {
          setReaderState({
            loading: false,
            finalUrl: res.final_url || undefined,
            blockedReason:
              "Google News redirect links block embedded & automated previews. Open the original article in a new tab to read it directly.",
          });
          return;
        }
        setReaderState({
          loading: false,
          finalUrl: res.final_url || undefined,
          title: res.title || undefined,
          domain: res.domain || undefined,
          author: res.author || undefined,
          publishedAt: res.published_at || undefined,
          content: body || "No readable article body extracted.",
        });
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setReaderState({
          loading: false,
          error: err instanceof Error ? err.message : "Failed to load reader preview.",
        });
      });
    return () => controller.abort();
  }, [artifact, isUrlArtifact, urlMode, frameKey]);

  React.useEffect(() => {
    if (!artifact) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [artifact, onClose]);

  React.useEffect(() => {
    if (!isUrlArtifact || !artifact || urlMode !== "snapshot") return;
    if (parseMediaEmbedUrl(artifact.content, artifact.title)) return;
    const controller = new AbortController();
    setSnapshotState({ loading: true });
    nexusApi
      .webSnapshot(artifact.content, { fullPage: false, signal: controller.signal })
      .then((res) => {
        if (controller.signal.aborted) return;
        if (!res.ok || !res.screenshot_data_url) {
          setSnapshotState({
            loading: false,
            finalUrl: res.final_url || undefined,
            error: res.error || "Unable to capture visual snapshot.",
          });
          return;
        }
        setSnapshotState({
          loading: false,
          dataUrl: res.screenshot_data_url,
          finalUrl: res.final_url || undefined,
          title: res.title || undefined,
        });
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setSnapshotState({
          loading: false,
          error: err instanceof Error ? err.message : "Failed to capture snapshot.",
        });
      });
    return () => controller.abort();
  }, [artifact, isUrlArtifact, urlMode, frameKey]);

  if (!artifact) {
    return null;
  }

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(artifact.content);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      // ignore clipboard restrictions
    }
  };

  const resolvedExternalUrl =
    artifact.kind === "url"
      ? snapshotState.finalUrl || readerState.finalUrl || artifact.content
      : artifact.content;

  const handleOpenExternal = () => {
    if (artifact.kind === "url") {
      window.open(resolvedExternalUrl, "_blank", "noopener,noreferrer");
      return;
    }
    const mime =
      artifact.kind === "html"
        ? "text/html"
        : artifact.kind === "svg"
          ? "image/svg+xml"
          : "text/plain";
    const blob = new Blob([artifact.content], { type: `${mime};charset=utf-8` });
    const blobUrl = URL.createObjectURL(blob);
    window.open(blobUrl, "_blank", "noopener,noreferrer");
    window.setTimeout(() => URL.revokeObjectURL(blobUrl), 60_000);
  };

  const renderPreview = () => {
    if (artifact.kind === "html") {
      return (
        <div className="flex h-full w-full items-start justify-center overflow-auto bg-[var(--bg-base)] p-3">
          <iframe
            key={frameKey}
            title={artifact.title}
            sandbox="allow-scripts allow-forms allow-popups"
            srcDoc={artifact.content}
            style={{ width: VIEWPORT_WIDTH[viewport] }}
            className="h-full min-h-[380px] max-w-full rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] transition-[width] duration-200"
          />
        </div>
      );
    }

    if (artifact.kind === "svg") {
      return (
        <div className="flex h-full w-full items-center justify-center overflow-auto bg-[var(--bg-base)] p-3">
          <iframe
            key={frameKey}
            title={artifact.title}
            sandbox="allow-scripts"
            srcDoc={buildSvgSrcDoc(artifact.content)}
            className="h-full min-h-[340px] w-full rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]"
          />
        </div>
      );
    }

    if (artifact.kind === "url") {
      const mediaItem = parseMediaEmbedUrl(artifact.content, artifact.title);
      return (
        <div className="flex h-full flex-col bg-[var(--bg-base)]">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[var(--surface-2)]/60 px-3.5 py-2 text-xs text-[var(--text-secondary)]">
            <span className="min-w-0 flex-1 truncate font-mono">{resolvedExternalUrl}</span>
            <div className="flex shrink-0 items-center gap-1.5">
              {!mediaItem && (
                <div className="inline-flex items-center rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] p-0.5 text-[11px]">
                  <button
                    type="button"
                    onClick={() => setUrlMode("reader")}
                    className={cn(
                      "rounded px-2 py-0.5 transition-colors",
                      urlMode === "reader"
                        ? "bg-[var(--accent-muted)] font-medium text-[var(--accent-soft)]"
                        : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                    )}
                  >
                    Reader
                  </button>
                  <button
                    type="button"
                    onClick={() => setUrlMode("snapshot")}
                    className={cn(
                      "rounded px-2 py-0.5 transition-colors",
                      urlMode === "snapshot"
                        ? "bg-[var(--accent-muted)] font-medium text-[var(--accent-soft)]"
                        : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                    )}
                  >
                    Snapshot
                  </button>
                  <button
                    type="button"
                    onClick={() => setUrlMode("iframe")}
                    className={cn(
                      "rounded px-2 py-0.5 transition-colors",
                      urlMode === "iframe"
                        ? "bg-[var(--accent-muted)] font-medium text-[var(--accent-soft)]"
                        : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                    )}
                  >
                    Live Frame
                  </button>
                </div>
              )}
              <button
                type="button"
                onClick={handleOpenExternal}
                className="inline-flex shrink-0 items-center gap-1 rounded-md border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1 text-xs font-medium text-[var(--text-primary)] hover:border-[var(--accent-signal)]"
              >
                <ExternalLink className="size-3.5" strokeWidth={1.5} />
                <span>Open in new tab</span>
              </button>
            </div>
          </div>
          {mediaItem ? (
            <div className="flex flex-1 flex-col justify-center overflow-auto p-4">
              <div className="mx-auto w-full max-w-3xl">
                <MediaEmbedFrame
                  key={`${mediaItem.id}-${frameKey}`}
                  item={mediaItem}
                  variant="drawer"
                />
              </div>
            </div>
          ) : urlMode === "reader" ? (
            <ScrollArea className="h-full flex-1">
              <div className="mx-auto max-w-2xl space-y-4 p-5">
                {readerState.loading ? (
                  <div className="space-y-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-5">
                    <div className="flex items-center gap-2 text-xs text-[var(--text-secondary)]">
                      <Globe className="size-3.5 animate-pulse text-[var(--accent-soft)]" strokeWidth={1.5} />
                      <span>Resolving source & extracting readable article...</span>
                    </div>
                    <div className="h-4 w-2/3 animate-pulse rounded bg-[var(--surface-2)]" />
                    <div className="h-3 w-full animate-pulse rounded bg-[var(--surface-2)]/75" />
                    <div className="h-3 w-5/6 animate-pulse rounded bg-[var(--surface-2)]/75" />
                  </div>
                ) : readerState.blockedReason || readerState.error ? (
                  <div className="space-y-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-5">
                    <div className="flex items-start gap-2.5">
                      <AlertTriangle className="mt-0.5 size-4 shrink-0 text-[#facc15]" strokeWidth={1.5} />
                      <div className="space-y-1.5">
                        <h3 className="font-editorial text-lg leading-snug text-[var(--text-primary)]">
                          {artifact.title || "External Source"}
                        </h3>
                        <p className="text-xs leading-relaxed text-[var(--text-secondary)]">
                          {readerState.blockedReason || readerState.error}
                        </p>
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center gap-2 pt-1">
                      <button
                        type="button"
                        onClick={handleOpenExternal}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--accent-signal)]/50 bg-[var(--accent-muted)] px-3 py-1.5 text-xs font-medium text-[var(--accent-soft)] hover:bg-[var(--accent-signal)]/20"
                      >
                        <ExternalLink className="size-3.5" strokeWidth={1.5} />
                        <span>Open original article in new tab</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => setUrlMode("iframe")}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] px-3 py-1.5 text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                      >
                        <span>Try Live Frame anyway</span>
                      </button>
                    </div>
                  </div>
                ) : (
                  <article className="space-y-3">
                    {(readerState.domain || readerState.publishedAt || readerState.author) && (
                      <div className="flex flex-wrap items-center gap-2 font-mono text-[11px] text-[var(--text-muted)]">
                        {readerState.domain && <span>{readerState.domain}</span>}
                        {readerState.author && <span>· {readerState.author}</span>}
                        {readerState.publishedAt && <span>· {readerState.publishedAt}</span>}
                      </div>
                    )}
                    <h3 className="font-editorial text-2xl leading-snug text-[var(--text-primary)]">
                      {readerState.title || artifact.title}
                    </h3>
                    <div className="whitespace-pre-wrap text-[13px] leading-relaxed text-[var(--text-secondary)]">
                      {readerState.content}
                    </div>
                  </article>
                )}
              </div>
            </ScrollArea>
          ) : urlMode === "snapshot" ? (
            <ScrollArea className="h-full flex-1">
              <div className="p-4">
                {snapshotState.loading ? (
                  <div className="space-y-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-5">
                    <div className="flex items-center gap-2 text-xs text-[var(--text-secondary)]">
                      <Globe className="size-3.5 animate-pulse text-[var(--accent-soft)]" strokeWidth={1.5} />
                      <span>Rendering headless Playwright snapshot...</span>
                    </div>
                    <div className="h-56 w-full animate-pulse rounded-lg bg-[var(--surface-2)]/75" />
                  </div>
                ) : snapshotState.error || !snapshotState.dataUrl ? (
                  <div className="space-y-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-5">
                    <div className="flex items-start gap-2.5">
                      <AlertTriangle className="mt-0.5 size-4 shrink-0 text-[#facc15]" strokeWidth={1.5} />
                      <div className="space-y-1">
                        <h3 className="font-editorial text-lg text-[var(--text-primary)]">
                          {artifact.title || "Snapshot Unavailable"}
                        </h3>
                        <p className="text-xs text-[var(--text-secondary)]">
                          {snapshotState.error || "Could not capture visual snapshot."}
                        </p>
                      </div>
                    </div>
                    <div className="flex flex-wrap gap-2">
                      <button
                        type="button"
                        onClick={() => setUrlMode("reader")}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--accent-signal)]/50 bg-[var(--accent-muted)] px-3 py-1.5 text-xs font-medium text-[var(--accent-soft)]"
                      >
                        Switch to Reader
                      </button>
                      <button
                        type="button"
                        onClick={handleOpenExternal}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] px-3 py-1.5 text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                      >
                        <ExternalLink className="size-3.5" strokeWidth={1.5} />
                        <span>Open in new tab</span>
                      </button>
                    </div>
                  </div>
                ) : (
                  <div className="overflow-hidden rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-base)]">
                    <img
                      src={snapshotState.dataUrl}
                      alt={snapshotState.title || artifact.title}
                      className="h-auto w-full object-contain"
                    />
                  </div>
                )}
              </div>
            </ScrollArea>
          ) : (
            <>
              <div className="flex items-center gap-2 border-b border-[var(--border-subtle)] bg-[var(--surface-1)] px-3.5 py-2 text-xs text-[var(--text-muted)]">
                <AlertTriangle className="size-3.5 shrink-0 text-[#facc15]" strokeWidth={1.5} />
                <span>
                  Some external sites block embedded previews via X-Frame-Options. Try Reader mode or Open in new tab.
                </span>
              </div>
              <iframe
                key={frameKey}
                title={artifact.title}
                sandbox="allow-scripts allow-forms allow-popups allow-same-origin"
                referrerPolicy="strict-origin-when-cross-origin"
                src={resolvedExternalUrl}
                className="min-h-[360px] w-full flex-1 bg-[var(--bg-base)]"
              />
            </>
          )}
        </div>
      );
    }

    if (artifact.kind === "json") {
      try {
        const parsed = JSON.parse(artifact.content) as unknown;
        return (
          <ScrollArea className="h-full">
            <pre className="p-4 font-mono text-xs leading-relaxed text-[var(--text-primary)]">
              {JSON.stringify(parsed, null, 2)}
            </pre>
          </ScrollArea>
        );
      } catch (err) {
        return (
          <div className="space-y-3 p-4">
            <div className="flex items-center gap-2 rounded-lg border border-[var(--status-warning)]/40 bg-[var(--status-warning-bg)] px-3 py-2 text-xs text-[#fde047]">
              <AlertTriangle className="size-4 shrink-0" strokeWidth={1.5} />
              <span>
                Malformed JSON fallback ({err instanceof Error ? err.message : "parse error"}). Showing raw source.
              </span>
            </div>
            <pre className="overflow-auto rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-3 font-mono text-xs text-[var(--text-primary)]">
              {artifact.content}
            </pre>
          </div>
        );
      }
    }

    if (artifact.kind === "csv") {
      const rows = parseCsvRows(artifact.content);
      const [header, ...bodyRows] = rows;
      return (
        <ScrollArea className="h-full">
          <div className="p-4">
            {header && header.length > 0 ? (
              <div className="overflow-x-auto rounded-lg border border-[var(--border-subtle)]">
                <table className="w-full border-collapse text-left text-xs">
                  <thead>
                    <tr className="border-b border-[var(--border-subtle)] bg-[var(--surface-2)] text-[var(--text-secondary)]">
                      {header.map((col, idx) => (
                        <th key={`${col}-${idx}`} className="px-3 py-2 font-medium">
                          {col}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border-subtle)] font-mono-tabular">
                    {bodyRows.map((row, rIdx) => (
                      <tr key={rIdx} className="bg-[var(--bg-base)]">
                        {row.map((cell, cIdx) => (
                          <td key={cIdx} className="px-3 py-2 text-[var(--text-primary)]">
                            {cell}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <pre className="font-mono text-xs text-[var(--text-secondary)]">
                {artifact.content}
              </pre>
            )}
          </div>
        </ScrollArea>
      );
    }

    return (
      <ScrollArea className="h-full">
        <pre className="whitespace-pre-wrap p-4 text-[13px] leading-relaxed text-[var(--text-primary)]">
          {artifact.content}
        </pre>
      </ScrollArea>
    );
  };

  return (
    <motion.aside
      key="artifact-preview-drawer"
      initial={reducedMotion ? false : { x: 24, opacity: 0 }}
      animate={{ x: 0, opacity: 1 }}
      transition={{ duration: 0.2, ease: [0.22, 1, 0.36, 1] }}
      aria-label="Live artifact preview"
      className="fixed inset-0 z-40 flex flex-col border-l border-[var(--border-subtle)] bg-[#0c0d12] lg:static lg:z-auto lg:h-full lg:w-[48%] lg:min-w-[400px] lg:max-w-[680px] lg:shrink-0"
    >
      {/* Header */}
      <header className="flex h-13 shrink-0 items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[#0f1016]/95 px-4">
        <div className="flex min-w-0 items-center gap-2.5">
          <Badge variant="accent" className="uppercase">
            {artifact.kind}
          </Badge>
          <h2 className="font-editorial truncate text-[20px] leading-none text-[var(--text-primary)]">
            {artifact.title}
          </h2>
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          <button
            type="button"
            onClick={() => {
              appendPinboardCard({
                title: artifact.title,
                subtitle:
                  artifact.kind === "url"
                    ? artifact.content
                    : artifact.content.slice(0, 180).replace(/\s+/g, " "),
                tag: `ARTIFACT · ${artifact.kind.toUpperCase()}`,
                lane: "Explore",
                sourceUrl: artifact.kind === "url" ? artifact.content : undefined,
              });
              setPinned(true);
            }}
            aria-label="Pin artifact to Pinboard"
            title="Pin to Pinboard"
            className={cn(
              "inline-flex h-8 items-center gap-1 rounded-lg border px-2.5 text-xs transition-colors duration-150",
              pinned
                ? "border-[var(--accent-signal)]/55 bg-[var(--accent-muted)] text-[var(--accent-soft)]"
                : "border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-secondary)] hover:border-[var(--accent-signal)]/50 hover:text-[var(--accent-soft)]",
            )}
          >
            <Pin className="size-3.5" strokeWidth={1.5} />
            <span className="hidden sm:inline">{pinned ? "Pinned" : "Pin"}</span>
          </button>
          <button
            type="button"
            onClick={() => setFrameKey((k) => k + 1)}
            aria-label="Reset preview"
            title="Reload preview"
            className="inline-flex size-8 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
          >
            <RotateCcw className="size-3.5" strokeWidth={1.5} />
          </button>
          <button
            type="button"
            onClick={() => void handleCopy()}
            aria-label="Copy artifact source"
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2.5 text-xs text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
          >
            {copied ? (
              <Check className="size-3.5 text-[#4ade80]" strokeWidth={1.5} />
            ) : (
              <Copy className="size-3.5" strokeWidth={1.5} />
            )}
            <span className="hidden sm:inline">{copied ? "Copied" : "Copy"}</span>
          </button>
          <button
            type="button"
            onClick={() => downloadArtifactFile(artifact)}
            aria-label="Download artifact"
            title="Download file"
            className="inline-flex size-8 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
          >
            <Download className="size-3.5" strokeWidth={1.5} />
          </button>
          <button
            type="button"
            onClick={handleOpenExternal}
            aria-label="Open artifact in new tab"
            title="Open in new tab"
            className="inline-flex size-8 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
          >
            <ExternalLink className="size-3.5" strokeWidth={1.5} />
          </button>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close preview"
            className="inline-flex size-8 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
          >
            <X className="size-4" strokeWidth={1.5} />
          </button>
        </div>
      </header>

      {/* Toolbar: Preview/Source + Responsive Viewport Switcher */}
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-4 py-2">
        <div
          role="tablist"
          aria-label="Artifact view mode"
          className="inline-flex items-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-0.5"
        >
          {(
            [
              { id: "preview", label: "Preview", Icon: Eye },
              { id: "source", label: "Source", Icon: Code2 },
            ] as const
          ).map(({ id, label, Icon }) => {
            const active = tab === id;
            return (
              <button
                key={id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setTab(id)}
                className={cn(
                  "relative inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition-colors duration-150",
                  active
                    ? "text-[var(--text-primary)]"
                    : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                )}
              >
                {active && (
                  <motion.span
                    layoutId="artifact-tab-pill"
                    transition={
                      reducedMotion
                        ? { duration: 0 }
                        : { type: "spring", visualDuration: 0.2, bounce: 0 }
                    }
                    className="absolute inset-0 rounded-md bg-[var(--surface-2)]"
                  />
                )}
                <Icon className="relative z-10 size-3.5" strokeWidth={1.5} />
                <span className="relative z-10">{label}</span>
              </button>
            );
          })}
        </div>

        {tab === "preview" && artifact.kind === "html" && (
          <div
            role="group"
            aria-label="Preview viewport width"
            className="inline-flex items-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-0.5"
          >
            {(
              [
                { id: "desktop", label: "Desktop", Icon: Monitor },
                { id: "tablet", label: "Tablet", Icon: Tablet },
                { id: "mobile", label: "Mobile", Icon: Smartphone },
              ] as const
            ).map(({ id, label, Icon }) => (
              <button
                key={id}
                type="button"
                aria-label={label}
                aria-pressed={viewport === id}
                onClick={() => setViewport(id)}
                className={cn(
                  "inline-flex size-7 items-center justify-center rounded-md transition-colors duration-150",
                  viewport === id
                    ? "bg-[var(--surface-2)] text-[var(--text-primary)]"
                    : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                )}
              >
                <Icon className="size-3.5" strokeWidth={1.5} />
              </button>
            ))}
          </div>
        )}
      </div>

      {/* Body */}
      <div className="min-h-0 flex-1 overflow-hidden">
        {tab === "preview" ? (
          renderPreview()
        ) : (
          <ScrollArea className="h-full bg-[var(--bg-base)]">
            <pre className="p-4 font-mono text-xs leading-relaxed text-[var(--text-primary)]">
              {artifact.content}
            </pre>
          </ScrollArea>
        )}
      </div>
    </motion.aside>
  );
}

const PREVIEWABLE_FORMATS = new Set([
  "pdf",
  "png",
  "svg",
  "html",
  "txt",
  "md",
  "csv",
  "json",
  "yaml",
]);

function makeArtifactOperationId(): string {
  return typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
    ? crypto.randomUUID()
    : `artifact-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

type StoredPreviewContent =
  | { kind: "url"; url: string }
  | { kind: "text"; content: string }
  | null;

function StoredArtifactPreviewDrawer({
  artifact,
  onClose,
  onRequestRevision,
  onOpenConversation,
  onArtifactCreated,
}: {
  artifact: StoredArtifactPreview;
  onClose: () => void;
  onRequestRevision?: (artifact: StoredArtifactPreview) => void;
  onOpenConversation?: (threadId: string) => void;
  onArtifactCreated?: (artifact: ArtifactRecord, source: StoredArtifactPreview) => void;
}) {
  const reducedMotion = usePrefersReducedMotion();
  const [metadata, setMetadata] = React.useState<ArtifactRecord | null>(null);
  const [metadataState, setMetadataState] = React.useState<"loading" | "ready" | "missing">("loading");
  const [previewState, setPreviewState] = React.useState<"loading" | "ready" | "unsupported" | "error">("loading");
  const [previewContent, setPreviewContent] = React.useState<StoredPreviewContent>(null);
  const [capabilities, setCapabilities] = React.useState<Awaited<ReturnType<typeof nexusApi.fetchArtifactCapabilities>> | null>(null);
  const [targetFormat, setTargetFormat] = React.useState("");
  const [isDownloading, setIsDownloading] = React.useState(false);
  const [isConverting, setIsConverting] = React.useState(false);
  const [actionError, setActionError] = React.useState<string | null>(null);
  const [previewRevision, setPreviewRevision] = React.useState(0);
  const [driveAccounts, setDriveAccounts] = React.useState<Array<{ account_key: string; label: string }> | null>(null);
  const [driveTarget, setDriveTarget] = React.useState("");
  const [savingDrive, setSavingDrive] = React.useState(false);
  const [driveNotice, setDriveNotice] = React.useState("");

  async function chooseDrive() {
    setActionError(null);
    setDriveNotice("");
    try {
      const response = await nexusApi.fetchGoogleAccounts();
      const accounts = response.accounts.filter((account) => account.connected && account.has_write_scope);
      setDriveAccounts(accounts);
      setDriveTarget(accounts.length === 1 ? accounts[0].account_key : "");
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Could not load Drive accounts.");
    }
  }

  async function saveToDrive() {
    setSavingDrive(true);
    setActionError(null);
    try {
      const result = await nexusApi.uploadArtifactToDrive(driveTarget, artifact.id);
      if (!result.ok) throw new Error(result.detail ?? result.error ?? "Could not save to Drive.");
      setDriveNotice("Saved to My Drive.");
      setDriveAccounts(null);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Could not save to Drive.");
    } finally {
      setSavingDrive(false);
    }
  }


  React.useEffect(() => {
    const controller = new AbortController();
    let active = true;
    setMetadata(null);
    setMetadataState("loading");
    setPreviewContent(null);
    setPreviewState("loading");
    setCapabilities(null);
    setActionError(null);

    if (artifact.status === "failed") {
      setMetadataState("ready");
      setPreviewState("error");
      return () => controller.abort();
    }

    void nexusApi.fetchArtifactMetadata(artifact.id, controller.signal).then((record) => {
      if (!active) return;
      setMetadata(record);
      setMetadataState("ready");
    }).catch(() => {
      if (!active) return;
      setMetadataState("missing");
    });

    return () => {
      active = false;
      controller.abort();
    };
  }, [artifact.id, artifact.status]);

  React.useEffect(() => {
    if (metadata?.status !== "complete") return;
    const controller = new AbortController();
    let active = true;
    void nexusApi.fetchArtifactCapabilities(controller.signal).then((result) => {
      if (active) setCapabilities(result);
    }).catch(() => {
      if (active) setCapabilities(null);
    });
    return () => {
      active = false;
      controller.abort();
    };
  }, [metadata?.id, metadata?.status]);

  React.useEffect(() => {
    if (metadata?.status !== "complete") return;
    const format = metadata.format.toLowerCase();
    if (!PREVIEWABLE_FORMATS.has(format)) {
      setPreviewState("unsupported");
      setPreviewContent(null);
      return;
    }

    const controller = new AbortController();
    let active = true;
    let objectUrl: string | null = null;
    setPreviewState("loading");
    setPreviewContent(null);
    void nexusApi.previewArtifact(artifact.id, controller.signal).then(async (blob) => {
      if (format === "txt" || format === "md" || format === "csv" || format === "json" || format === "yaml") {
        const content = await blob.text();
        if (active) {
          setPreviewContent({ kind: "text", content });
          setPreviewState("ready");
        }
        return;
      }
      objectUrl = URL.createObjectURL(blob);
      if (active) {
        setPreviewContent({ kind: "url", url: objectUrl });
        setPreviewState("ready");
      }
    }).catch(() => {
      if (active) setPreviewState("error");
    });

    return () => {
      active = false;
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [artifact.id, metadata?.format, metadata?.status, previewRevision]);

  React.useEffect(() => {
    if (!metadata) return;
    const formats = Object.entries(capabilities?.formats ?? {})
      .filter(([format, status]) => status === "available" && format !== metadata.format)
      .map(([format]) => format as ArtifactFormat);
    if (!formats.includes(targetFormat as ArtifactFormat)) {
      setTargetFormat(formats[0] ?? "");
    }
  }, [capabilities, metadata, targetFormat]);

  React.useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const canUseActions = metadata?.status === "complete";
  const availableFormats = Object.entries(capabilities?.formats ?? {})
    .filter(([format, status]) => status === "available" && format !== metadata?.format)
    .map(([format]) => format as ArtifactFormat);
  const canConvert = capabilities?.operations.convert === "available" && availableFormats.length > 0;

  const handleDownload = async () => {
    if (!metadata || !canUseActions) return;
    setActionError(null);
    setIsDownloading(true);
    try {
      const blob = await nexusApi.downloadArtifact(artifact.id);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = metadata.filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
      if (error instanceof ApiAuthError) {
        // Without a verified operator session the private route is closed by design.
        // Explain it instead of asking for a backend credential the panel user has no
        // reason to know; the file itself already exists and is simply not being
        // exposed to an unverified caller.
        setActionError("This file is private and isn't downloadable from this session.");
      } else {
        setActionError(error instanceof Error ? error.message : "Download failed");
      }
    } finally {
      setIsDownloading(false);
    }
  };

  const handleConvert = async () => {
    if (!metadata || !targetFormat || !canConvert) return;
    setActionError(null);
    setIsConverting(true);
    try {
      const record = await nexusApi.convertArtifact(
        artifact.id,
        targetFormat as ArtifactFormat,
        makeArtifactOperationId(),
      );
      onArtifactCreated?.(record, artifact);
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "Conversion failed");
    } finally {
      setIsConverting(false);
    }
  };

  const renderStoredPreview = () => {
    if (metadataState === "loading") {
      return <p role="status" className="p-5 text-sm text-[var(--text-secondary)]">Loading artifact…</p>;
    }
    if (artifact.status === "failed" || metadata?.status === "failed") {
      return <p role="alert" className="m-5 rounded-lg border border-[var(--status-danger)]/40 bg-[var(--status-danger-bg)] p-4 text-sm text-[#fca5a5]">Validation failed. Friday can revise the artifact and try again.</p>;
    }
    if (metadataState === "missing") {
      return <p role="alert" className="m-5 rounded-lg border border-[var(--border-default)] bg-[var(--surface-2)] p-4 text-sm text-[var(--text-secondary)]">This artifact is no longer available. It may have been removed from storage.</p>;
    }
    if (previewState === "unsupported") {
      return <p className="m-5 rounded-lg border border-[var(--border-default)] bg-[var(--surface-2)] p-4 text-sm text-[var(--text-secondary)]">Preview unavailable for {metadata?.format.toUpperCase()}. Download the file to open it.</p>;
    }
    if (previewState === "error") {
      return <p role="alert" className="m-5 rounded-lg border border-[var(--status-warning)]/40 bg-[var(--status-warning-bg)] p-4 text-sm text-[var(--text-secondary)]">The preview could not be loaded. You can still download the file.</p>;
    }
    if (previewState === "loading" || !previewContent) {
      return <p role="status" className="p-5 text-sm text-[var(--text-secondary)]">Loading preview…</p>;
    }
    if (previewContent.kind === "text") {
      return <ScrollArea className="h-full"><pre className="whitespace-pre-wrap p-4 font-mono text-xs leading-relaxed text-[var(--text-primary)]">{previewContent.content}</pre></ScrollArea>;
    }
    if (metadata?.format.toLowerCase() === "png" || metadata?.format.toLowerCase() === "svg") {
      return <div className="flex h-full items-center justify-center overflow-auto bg-[var(--bg-base)] p-4"><img src={previewContent.url} alt={metadata.filename} className="max-h-full max-w-full object-contain" /></div>;
    }
    return <iframe title={`${metadata?.format.toUpperCase()} preview: ${metadata?.filename}`} src={previewContent.url} sandbox="" className="h-full min-h-[360px] w-full bg-[var(--bg-base)]" />;
  };

  return (
    <motion.aside
      key="stored-artifact-preview-drawer"
      initial={reducedMotion ? false : { x: 24, opacity: 0 }}
      animate={{ x: 0, opacity: 1 }}
      transition={{ duration: 0.2, ease: [0.22, 1, 0.36, 1] }}
      aria-label="Stored artifact preview"
      className="fixed inset-0 z-40 flex flex-col border-l border-[var(--border-subtle)] bg-[#0c0d12] lg:static lg:z-auto lg:h-full lg:w-[48%] lg:min-w-[400px] lg:max-w-[680px] lg:shrink-0"
    >
      <header className="flex h-13 shrink-0 items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[#0f1016]/95 px-4">
        <div className="flex min-w-0 items-center gap-2.5">
          <Badge variant="accent" className="uppercase">{metadata?.format ?? artifact.format}</Badge>
          <h2 className="font-editorial truncate text-[20px] leading-none text-[var(--text-primary)]">{metadata?.filename ?? artifact.filename}</h2>
          {metadata && <span className="hidden shrink-0 font-mono text-[10.5px] text-[var(--text-muted)] sm:inline">{metadata.version > 1 ? `v${metadata.version}` : ""}</span>}
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          <button
            type="button"
            onClick={() => {
              appendPinboardCard({
                title: metadata?.filename ?? artifact.filename,
                subtitle: `Stored ${(metadata?.format ?? artifact.format).toUpperCase()} artifact`,
                tag: `ARTIFACT · ${(metadata?.format ?? artifact.format).toUpperCase()}`,
                lane: "Explore",
              });
            }}
            aria-label="Pin stored artifact to Pinboard"
            title="Pin to Pinboard"
            className="inline-flex size-8 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-secondary)] transition-colors hover:border-[var(--accent-signal)]/50 hover:text-[var(--accent-soft)]"
          >
            <Pin className="size-3.5" strokeWidth={1.5} />
          </button>
          {canUseActions && (
            <>
              {onRequestRevision && <button type="button" onClick={() => onRequestRevision({ ...toChatArtifactMeta(metadata!), source: "stored", messageId: artifact.messageId, threadId: artifact.threadId })} className="hidden h-8 items-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2.5 text-xs text-[var(--text-secondary)] hover:border-[var(--accent-signal)] hover:text-[var(--text-primary)] sm:inline-flex">Ask Friday to revise</button>}
              <button type="button" onClick={() => setPreviewRevision((value) => value + 1)} aria-label="Reload preview" title="Reload preview" className="inline-flex size-8 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"><RotateCcw className="size-3.5" strokeWidth={1.5} /></button>
              <button type="button" onClick={() => void handleDownload()} disabled={isDownloading} aria-label="Download artifact" title="Download file" className="inline-flex size-8 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-secondary)] hover:text-[var(--text-primary)] disabled:opacity-50"><Download className="size-3.5" strokeWidth={1.5} /></button>
            </>
          )}
          <button type="button" onClick={onClose} aria-label="Close preview" className="inline-flex size-8 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"><X className="size-4" strokeWidth={1.5} /></button>
        </div>
      </header>

      {canUseActions && (
        <div className="flex shrink-0 flex-col gap-2 border-b border-[var(--border-subtle)] px-4 py-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs text-[var(--text-muted)]">{metadata?.size_bytes.toLocaleString()} bytes</span>
            {canConvert && (
              <div className="flex items-center gap-2">
                <label htmlFor="artifact-convert-format" className="text-xs text-[var(--text-secondary)]">Convert to</label>
                <select id="artifact-convert-format" aria-label="Convert artifact to" value={targetFormat} onChange={(event) => setTargetFormat(event.target.value)} className="h-8 rounded-md border border-[var(--border-default)] bg-[var(--bg-base)] px-2 text-xs text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)]">
                  {availableFormats.map((format) => <option key={format} value={format}>{format.toUpperCase()}</option>)}
                </select>
                <button type="button" onClick={() => void handleConvert()} disabled={isConverting || !targetFormat} className="inline-flex h-8 items-center gap-1.5 rounded-md bg-[var(--accent-signal)] px-2.5 text-xs font-medium text-[var(--bg-base)] hover:brightness-110 disabled:opacity-50">
                  {isConverting ? <span>Converting…</span> : <><FileText className="size-3.5" /><span>Convert</span></>}
                </button>
              </div>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2 text-xs text-[var(--accent-soft)]">
            <button type="button" className="min-h-8 hover:text-[var(--text-primary)]" onClick={() => void chooseDrive()}>Save to Drive</button>
            {(metadata?.conversation_id ?? artifact.threadId) && onOpenConversation && (
              <button type="button" className="min-h-8 hover:text-[var(--text-primary)]"
                onClick={() => onOpenConversation(metadata?.conversation_id ?? artifact.threadId ?? "")}>View original conversation</button>
            )}
            {driveNotice && <span role="status" className="text-[var(--text-secondary)]">{driveNotice}</span>}
          </div>
          {driveAccounts && (driveAccounts.length === 0
            ? <p className="text-xs text-[var(--text-secondary)]">Enable Drive write access for an account to save this file.</p>
            : <div className="flex flex-wrap items-center gap-2">
              <select aria-label="Destination Drive account" value={driveTarget} onChange={(event) => setDriveTarget(event.target.value)}
                className="rounded border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2 py-1 text-xs">
                <option value="">Choose an account</option>
                {driveAccounts.map((account) => <option key={account.account_key} value={account.account_key}>{account.label}</option>)}
              </select>
              <button type="button" className="min-h-8 text-xs text-[var(--accent-soft)] disabled:opacity-50"
                disabled={!driveTarget || savingDrive} onClick={() => void saveToDrive()}>{savingDrive ? "Saving?" : "Save to My Drive"}</button>
            </div>
          )}
          {canConvert && <p role="note" className="text-[11px] leading-relaxed text-[var(--text-muted)]">Conversion extracts text; charts, images, layout, styling, and calculated formula results may be lost. Review the new file before sharing.</p>}
        </div>
      )}

      {actionError && <p role="alert" className="border-b border-[var(--status-danger)]/30 bg-[var(--status-danger-bg)] px-4 py-2 text-xs text-[#fca5a5]">{actionError}</p>}
      <div className="min-h-0 flex-1 overflow-hidden">{renderStoredPreview()}</div>
    </motion.aside>
  );
}

export function ArtifactPreviewDrawer({
  artifact,
  onClose,
  onRequestRevision,
  onOpenConversation,
  onArtifactCreated,
}: ArtifactPreviewDrawerProps) {
  if (!artifact) return null;
  if (isStoredArtifact(artifact)) {
    return (
      <StoredArtifactPreviewDrawer
        artifact={artifact}
        onClose={onClose}
        onRequestRevision={onRequestRevision}
        onOpenConversation={onOpenConversation}
        onArtifactCreated={onArtifactCreated}
      />
    );
  }
  return <InlineArtifactPreviewDrawer artifact={artifact} onClose={onClose} />;
}

function isStoredArtifact(artifact: ArtifactPreviewSelection): artifact is StoredArtifactPreview {
  return "source" in artifact && artifact.source === "stored";
}

export default ArtifactPreviewDrawer;
