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
  Monitor,
  RotateCcw,
  Smartphone,
  Tablet,
  X,
} from "lucide-react";

import type { PreviewArtifact } from "@/components/chat/chat-storage";
import { MediaEmbedFrame } from "@/components/media/MediaEmbedFrame";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import { parseMediaEmbedUrl } from "@/lib/media-embed";
import { cn } from "@/lib/utils";

export interface ArtifactPreviewDrawerProps {
  artifact: PreviewArtifact | null;
  onClose: () => void;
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

export function ArtifactPreviewDrawer({
  artifact,
  onClose,
}: ArtifactPreviewDrawerProps) {
  const reducedMotion = usePrefersReducedMotion();
  const [tab, setTab] = React.useState<"preview" | "source">("preview");
  const [viewport, setViewport] = React.useState<ViewportPreset>("desktop");
  const [copied, setCopied] = React.useState(false);
  const [frameKey, setFrameKey] = React.useState(0);

  React.useEffect(() => {
    setTab("preview");
    setFrameKey((k) => k + 1);
  }, [artifact?.id, artifact?.content]);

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

  const handleOpenExternal = () => {
    if (artifact.kind === "url") {
      window.open(artifact.content, "_blank", "noopener,noreferrer");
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
            className="h-full min-h-[380px] max-w-full rounded-lg border border-[var(--border-subtle)] bg-[#09090b] transition-[width] duration-200"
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
            className="h-full min-h-[340px] w-full rounded-lg border border-[var(--border-subtle)] bg-[#09090b]"
          />
        </div>
      );
    }

    if (artifact.kind === "url") {
      const mediaItem = parseMediaEmbedUrl(artifact.content, artifact.title);
      return (
        <div className="flex h-full flex-col bg-[var(--bg-base)]">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[var(--surface-2)]/60 px-3.5 py-2 text-xs text-[var(--text-secondary)]">
            <span className="min-w-0 truncate font-mono">{artifact.content}</span>
            <button
              type="button"
              onClick={handleOpenExternal}
              className="inline-flex shrink-0 items-center gap-1 rounded-md border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1 text-xs font-medium text-[var(--text-primary)] hover:border-[var(--accent-signal)]"
            >
              <ExternalLink className="size-3.5" strokeWidth={1.5} />
              <span>Open in new tab</span>
            </button>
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
          ) : (
            <>
              <div className="flex items-center gap-2 border-b border-[var(--border-subtle)] bg-[var(--surface-1)] px-3.5 py-2 text-xs text-[var(--text-muted)]">
                <AlertTriangle className="size-3.5 shrink-0 text-[#facc15]" strokeWidth={1.5} />
                <span>
                  Some external sites block embedded previews via X-Frame-Options. If blank, use Open in new tab.
                </span>
              </div>
              <iframe
                key={frameKey}
                title={artifact.title}
                sandbox="allow-scripts allow-forms allow-popups allow-same-origin"
                referrerPolicy="strict-origin-when-cross-origin"
                src={artifact.content}
                className="min-h-[360px] w-full flex-1 bg-[#09090b]"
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
      className="fixed inset-0 z-40 flex flex-col border-l border-[var(--border-subtle)] bg-[var(--surface-1)] lg:static lg:z-auto lg:h-full lg:w-[48%] lg:min-w-[400px] lg:max-w-[680px] lg:shrink-0"
    >
      {/* Header */}
      <header className="flex h-12 shrink-0 items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-4">
        <div className="flex min-w-0 items-center gap-2">
          <Badge variant="accent" className="uppercase">
            {artifact.kind}
          </Badge>
          <h2 className="truncate text-[13px] font-medium text-[var(--text-primary)]">
            {artifact.title}
          </h2>
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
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

export default ArtifactPreviewDrawer;
