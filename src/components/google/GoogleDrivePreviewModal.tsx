import * as React from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  Archive,
  Check,
  ChevronLeft,
  ChevronRight,
  Copy,
  Database,
  Download,
  ExternalLink,
  FileCode2,
  FileSpreadsheet,
  FileText,
  Film,
  Image as ImageIcon,
  Info,
  Maximize2,
  Minimize2,
  Music,
  Presentation,
  RotateCw,
  Search,
  Sparkles,
  X,
  ZoomIn,
  ZoomOut,
} from "lucide-react";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { nexusApi, requiresCredentialPrompt } from "@/lib/api";
import { cn } from "@/lib/utils";
import { getAuthToken } from "@/lib/api/http";
import type { GoogleDriveFileItem, GoogleRichPreviewResponse } from "@/types/nexus";

export interface GoogleDrivePreviewModalProps {
  accountKey: string;
  accountLabel: string;
  file: GoogleDriveFileItem;
  files: GoogleDriveFileItem[];
  onSelectFile: (file: GoogleDriveFileItem) => void;
  onClose: () => void;
  onToggleIndex: (file: GoogleDriveFileItem) => void;
  onAskFriday?: import("@/types/nexus").AskFriday;
  onAuthRequired: () => void;
}

function fmtBytes(bytes?: number | null): string {
  if (bytes == null || bytes < 0) return "—";
  if (bytes >= 1024 ** 4) return `${(bytes / 1024 ** 4).toFixed(2)} TB`;
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${bytes} B`;
}

function fmtDate(iso?: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("en-GB", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}

export function GoogleDrivePreviewModal({
  accountKey,
  accountLabel,
  file,
  files,
  onSelectFile,
  onClose,
  onToggleIndex,
  onAskFriday,
  onAuthRequired,
}: GoogleDrivePreviewModalProps) {
  const [data, setData] = React.useState<GoogleRichPreviewResponse | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [error, setError] = React.useState<string | null>(null);
  const [downloadError, setDownloadError] = React.useState<string | null>(null);
  const [fullscreen, setFullscreen] = React.useState(false);
  const [showInfo, setShowInfo] = React.useState(false);

  // Format-specific controls
  const [zoom, setZoom] = React.useState(100);
  const [rotation, setRotation] = React.useState(0);
  const [sheetIdx, setSheetIdx] = React.useState(0);
  const [sheetSearch, setSheetSearch] = React.useState("");
  const [slideIdx, setSlideIdx] = React.useState(0);
  const [mdMode, setMdMode] = React.useState<"rendered" | "raw" | "pdf">("rendered");
  const [codeSearch, setCodeSearch] = React.useState("");
  const [copied, setCopied] = React.useState(false);

  const previewableFiles = React.useMemo(() => files.filter((f) => !f.is_folder), [files]);
  const currentIdx = previewableFiles.findIndex((f) => f.id === file.id);
  const prevFile = currentIdx > 0 ? previewableFiles[currentIdx - 1] : null;
  const nextFile = currentIdx >= 0 && currentIdx < previewableFiles.length - 1 ? previewableFiles[currentIdx + 1] : null;

  React.useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    setZoom(100);
    setRotation(0);
    setSheetIdx(0);
    setSheetSearch("");
    setSlideIdx(0);
    setMdMode("rendered");
    setCodeSearch("");
    setCopied(false);

    void (async () => {
      try {
        const res = await nexusApi.previewGoogleDriveFileRich(accountKey, file.id);
        if (cancelled) return;
        if (res.ok) setData(res);
        else setError(res.error || "Preview failed.");
      } catch (err) {
        if (cancelled) return;
        if (requiresCredentialPrompt(err)) onAuthRequired();
        setError(err instanceof Error ? err.message : "Failed to load preview.");
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [accountKey, file.id, onAuthRequired]);

  React.useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
      } else if (e.key === "ArrowLeft" && prevFile && (e.target as HTMLElement)?.tagName !== "INPUT") {
        e.preventDefault();
        onSelectFile(prevFile);
      } else if (e.key === "ArrowRight" && nextFile && (e.target as HTMLElement)?.tagName !== "INPUT") {
        e.preventDefault();
        onSelectFile(nextFile);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose, onSelectFile, prevFile, nextFile]);

  const handleCopyCode = async () => {
    if (!data?.content) return;
    try {
      await navigator.clipboard.writeText(data.content);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // ignore clipboard errors
    }
  };

  const askAboutFile = (instruction: string) => {
    if (!onAskFriday) return;
    onClose();
    onAskFriday(`${instruction} this Drive file.`, {
      kind: "drive_file", source_id: file.id, account_key: accountKey, label: file.name,
    });
  };

  const kindIcon = () => {
    switch (data?.kind) {
      case "image": return <ImageIcon className="size-4 text-emerald-300" />;
      case "video": return <Film className="size-4 text-sky-300" />;
      case "audio": return <Music className="size-4 text-violet-300" />;
      case "spreadsheet": return <FileSpreadsheet className="size-4 text-emerald-300" />;
      case "presentation": return <Presentation className="size-4 text-amber-300" />;
      case "code": return <FileCode2 className="size-4 text-sky-300" />;
      case "archive": return <Archive className="size-4 text-amber-300" />;
      default: return <FileText className="size-4 text-[var(--accent-soft)]" />;
    }
  };

  const downloadWithBearer = async (event: React.MouseEvent<HTMLAnchorElement>, office = false) => {
    // An owner session streams directly to the browser. Token-only panels need the
    // authenticated fetch transport because an anchor cannot attach an Authorization header.
    if (!getAuthToken()) return;
    event.preventDefault();
    setDownloadError(null);
    try {
      const bytes = await nexusApi.downloadGoogleDriveFile(accountKey, file.id, office);
      const nativeType = file.mime_type.replace("application/vnd.google-apps.", "");
      const suffix = nativeType === "document" ? (office ? ".docx" : ".pdf")
        : nativeType === "spreadsheet" ? (office ? ".xlsx" : ".csv")
          : nativeType === "presentation" ? (office ? ".pptx" : ".pdf") : "";
      const url = URL.createObjectURL(bytes);
      const link = document.createElement("a");
      link.href = url;
      link.download = file.name + suffix;
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 30_000);
    } catch (err) {
      if (requiresCredentialPrompt(err)) onAuthRequired();
      setDownloadError(err instanceof Error ? err.message : "Download unavailable.");
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={`Preview ${file.name}`}
      className="fixed inset-0 z-50 flex items-center justify-center bg-[var(--overlay-backdrop)] p-0 sm:p-4"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        className={cn(
          "flex flex-col overflow-hidden border border-[var(--border-default)] bg-[var(--surface-1)] shadow-2xl transition-all",
          fullscreen
            ? "h-full w-full rounded-none"
            : "h-full w-full rounded-none sm:h-[88vh] sm:max-w-[1220px] sm:rounded-xl",
        )}
      >
        {/* Top Floating Preview Header */}
        <header className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[var(--bg-base)] px-3 py-2.5 sm:px-4">
          <div className="flex min-w-0 items-center gap-2.5">
            {kindIcon()}
            <div className="min-w-0">
              <h2 className="truncate text-sm font-semibold text-[var(--text-primary)]" title={file.name}>
                {file.name}
              </h2>
              <div className="flex flex-wrap items-center gap-2 font-mono-tabular text-[11px] text-[var(--text-muted)]">
                <span>{accountLabel}</span>
                {file.size_bytes != null && <span>· {fmtBytes(file.size_bytes)}</span>}
                {file.modified_time && <span>· {fmtDate(file.modified_time)}</span>}
              </div>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <div className="inline-flex items-center rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)]">
              <button
                type="button"
                disabled={!prevFile}
                onClick={() => prevFile && onSelectFile(prevFile)}
                aria-label="Previous file"
                className="inline-flex h-7 w-7 items-center justify-center text-[var(--text-secondary)] hover:text-[var(--text-primary)] disabled:opacity-35"
              >
                <ChevronLeft className="size-4" />
              </button>
              <button
                type="button"
                disabled={!nextFile}
                onClick={() => nextFile && onSelectFile(nextFile)}
                aria-label="Next file"
                className="inline-flex h-7 w-7 items-center justify-center border-l border-[var(--border-subtle)] text-[var(--text-secondary)] hover:text-[var(--text-primary)] disabled:opacity-35"
              >
                <ChevronRight className="size-4" />
              </button>
            </div>

            {onAskFriday && (
              <Button variant="secondary" size="sm" onClick={() => askAboutFile("Summarize and explain")}>
                <Sparkles className="size-3.5 text-[var(--accent-soft)]" />
                <span className="hidden sm:inline">Ask Friday</span>
              </Button>
            )}

            {file.indexable && (
              <Button
                variant={file.selected_for_index ? "primary" : "ghost"}
                size="sm"
                onClick={() => onToggleIndex(file)}
              >
                <Database className="size-3.5" />
                <span className="hidden md:inline">{file.selected_for_index ? "Indexed" : "Add to Knowledge"}</span>
              </Button>
            )}

            <a
              href={`/api/google/drive/${encodeURIComponent(accountKey)}/files/${encodeURIComponent(file.id)}/download`}
              onClick={(event) => void downloadWithBearer(event)}
              className="inline-flex h-8 items-center gap-1.5 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2.5 text-xs font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
            >
              <Download className="size-3.5" />
              <span className="hidden sm:inline">Download</span>
            </a>

            {file.can_download !== false && ["document", "spreadsheet", "presentation"].some((kind) => file.mime_type === "application/vnd.google-apps." + kind) && (
              <a href={"/api/google/drive/" + encodeURIComponent(accountKey) + "/files/" + encodeURIComponent(file.id) + "/download?export=office"}
                onClick={(event) => void downloadWithBearer(event, true)}
                className="inline-flex h-8 items-center gap-1.5 rounded-md border border-[var(--border-subtle)] px-2.5 text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)]">
                <Download className="size-3.5" /> Export Office
              </a>
            )}

            {file.web_view_link && (
              <a
                href={file.web_view_link}
                target="_blank"
                rel="noreferrer"
                className="inline-flex h-8 items-center gap-1.5 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2.5 text-xs font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              >
                <ExternalLink className="size-3.5" />
                <span className="hidden md:inline">{file.mime_type === "application/vnd.google-apps.document" ? "Open in Google Docs" : "Open in Drive"}</span>
              </a>
            )}

            <button
              type="button"
              onClick={() => setShowInfo((v) => !v)}
              aria-label="Toggle file info"
              aria-pressed={showInfo}
              className={cn(
                "inline-flex h-8 w-8 items-center justify-center rounded-md border border-[var(--border-subtle)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                showInfo && "bg-[var(--surface-3)] text-[var(--text-primary)]",
              )}
            >
              <Info className="size-4" />
            </button>

            <button
              type="button"
              onClick={() => setFullscreen((v) => !v)}
              aria-label={fullscreen ? "Exit fullscreen" : "Expand fullscreen"}
              className="hidden h-8 w-8 items-center justify-center rounded-md border border-[var(--border-subtle)] text-[var(--text-secondary)] hover:text-[var(--text-primary)] sm:inline-flex"
            >
              {fullscreen ? <Minimize2 className="size-4" /> : <Maximize2 className="size-4" />}
            </button>

            <button
              type="button"
              onClick={onClose}
              aria-label="Close preview"
              className="inline-flex h-8 w-8 items-center justify-center rounded-md border border-[var(--border-subtle)] text-[var(--text-secondary)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
            >
              <X className="size-4" />
            </button>
          </div>
        </header>

        {downloadError && <p role="alert" className="border-b border-[var(--border-subtle)] px-3 py-2 text-xs text-rose-200">{downloadError}</p>}
        {/* Body + Optional Info Sidebar */}
        <div className="flex min-h-0 flex-1 overflow-hidden">
          <div className="flex min-w-0 flex-1 flex-col overflow-hidden bg-[var(--bg-base)]">
            {loading ? (
              <div className="flex flex-1 flex-col gap-3 p-6">
                <Skeleton className="h-8 w-1/3" />
                <Skeleton className="h-full w-full" />
              </div>
            ) : error ? (
              <div className="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center text-xs">
                <p className="text-amber-300">{error}</p>
                {file.web_view_link && (
                  <a
                    href={file.web_view_link}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex h-8 items-center gap-1.5 rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] px-3 text-xs text-[var(--text-primary)]"
                  >
                    <ExternalLink className="size-3.5" />
                    <span>Open in Google Drive</span>
                  </a>
                )}
              </div>
            ) : data?.kind === "image" && data.stream_url ? (
              <div className="flex flex-1 flex-col overflow-hidden">
                <div className="flex items-center justify-center gap-2 border-b border-[var(--border-subtle)] bg-[var(--surface-1)] px-3 py-1.5 text-xs">
                  <button type="button" onClick={() => setZoom((z) => Math.max(25, z - 25))} className="rounded p-1 hover:bg-[var(--surface-2)]" aria-label="Zoom out">
                    <ZoomOut className="size-3.5" />
                  </button>
                  <span className="min-w-12 text-center font-mono-tabular text-[11px]">{zoom}%</span>
                  <button type="button" onClick={() => setZoom((z) => Math.min(300, z + 25))} className="rounded p-1 hover:bg-[var(--surface-2)]" aria-label="Zoom in">
                    <ZoomIn className="size-3.5" />
                  </button>
                  <button type="button" onClick={() => setRotation((r) => (r + 90) % 360)} className="rounded p-1 hover:bg-[var(--surface-2)]" aria-label="Rotate 90 degrees">
                    <RotateCw className="size-3.5" />
                  </button>
                  <button type="button" onClick={() => { setZoom(100); setRotation(0); }} className="rounded px-2 py-0.5 text-[11px] text-[var(--text-muted)] hover:text-[var(--text-primary)]">
                    Reset
                  </button>
                </div>
                <div className="flex flex-1 items-center justify-center overflow-auto p-6">
                  <img
                    src={data.stream_url}
                    alt={file.name}
                    style={{ transform: `scale(${zoom / 100}) rotate(${rotation}deg)` }}
                    className="max-h-full max-w-full rounded object-contain shadow-lg transition-transform duration-150"
                  />
                </div>
              </div>
            ) : data?.kind === "pdf" && data.stream_url ? (
              <iframe
                src={data.stream_url}
                title={file.name}
                className="h-full w-full flex-1 border-0 bg-neutral-900"
              />
            ) : data?.kind === "video" && data.stream_url ? (
              <div className="flex flex-1 items-center justify-center bg-black p-4">
                <video
                  src={data.stream_url}
                  controls
                  playsInline
                  preload="metadata"
                  className="max-h-full max-w-full rounded-lg"
                />
              </div>
            ) : data?.kind === "audio" && data.stream_url ? (
              <div className="flex flex-1 flex-col items-center justify-center gap-4 p-8">
                <div className="flex size-16 items-center justify-center rounded-2xl border border-[var(--border-subtle)] bg-[var(--surface-1)] text-violet-300">
                  <Music className="size-8" />
                </div>
                <p className="text-sm font-medium text-[var(--text-primary)]">{file.name}</p>
                <audio src={data.stream_url} controls preload="metadata" className="w-full max-w-md" />
              </div>
            ) : data?.kind === "spreadsheet" && data.sheets ? (
              <div className="flex flex-1 flex-col overflow-hidden">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[var(--surface-1)] px-3 py-2 text-xs">
                  <div className="flex flex-wrap items-center gap-1">
                    {data.sheets.map((s, idx) => (
                      <button
                        key={s.name}
                        type="button"
                        onClick={() => setSheetIdx(idx)}
                        className={cn(
                          "rounded-md px-2.5 py-1 text-xs font-medium",
                          sheetIdx === idx
                            ? "bg-[var(--surface-3)] text-[var(--text-primary)]"
                            : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                        )}
                      >
                        {s.name} ({s.total_rows})
                      </button>
                    ))}
                  </div>
                  <div className="relative">
                    <Search className="pointer-events-none absolute left-2 top-1/2 size-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
                    <input
                      type="search"
                      value={sheetSearch}
                      onChange={(e) => setSheetSearch(e.target.value)}
                      placeholder="Filter rows..."
                      className="h-7 w-44 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] pl-7 pr-2 text-xs text-[var(--text-primary)]"
                    />
                  </div>
                </div>
                {(() => {
                  const activeSheet = data.sheets[sheetIdx] ?? data.sheets[0];
                  if (!activeSheet) return null;
                  const q = sheetSearch.trim().toLowerCase();
                  const visibleRows = q
                    ? activeSheet.rows.filter((r) => r.some((cell) => cell.toLowerCase().includes(q)))
                    : activeSheet.rows;
                  return (
                    <div className="flex-1 overflow-auto">
                      <table className="w-full border-collapse text-left text-xs">
                        <thead className="sticky top-0 z-10 bg-[var(--surface-2)] text-[var(--text-primary)]">
                          <tr>
                            <th className="border-b border-r border-[var(--border-subtle)] px-2.5 py-2 font-mono-tabular text-[11px] text-[var(--text-muted)]">#</th>
                            {activeSheet.headers.map((h, i) => (
                              <th key={i} className="whitespace-nowrap border-b border-r border-[var(--border-subtle)] px-3 py-2 font-semibold">
                                {h || `Col ${i + 1}`}
                              </th>
                            ))}
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-[var(--border-subtle)]">
                          {visibleRows.map((row, rIdx) => (
                            <tr key={rIdx} className="hover:bg-[var(--surface-1)]/60">
                              <td className="border-r border-[var(--border-subtle)] px-2.5 py-1.5 font-mono-tabular text-[11px] text-[var(--text-muted)]">
                                {rIdx + 1}
                              </td>
                              {row.map((cell, cIdx) => (
                                <td key={cIdx} className="max-w-[260px] truncate border-r border-[var(--border-subtle)] px-3 py-1.5 text-[var(--text-secondary)]" title={cell}>
                                  {cell}
                                </td>
                              ))}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                      {activeSheet.truncated && (
                        <div className="border-t border-[var(--border-subtle)] px-4 py-2 text-[11px] text-[var(--text-muted)]">
                          Showing first 250 of {activeSheet.total_rows} rows. Download or Open in Google Drive for full sheet.
                        </div>
                      )}
                    </div>
                  );
                })()}
              </div>
            ) : data?.kind === "presentation" && data.slides ? (
              <div className="flex flex-1 overflow-hidden">
                <aside className="hidden w-48 shrink-0 overflow-y-auto border-r border-[var(--border-subtle)] bg-[var(--surface-1)] p-2 sm:block">
                  <div className="space-y-1.5">
                    {data.slides.map((sl, i) => (
                      <button
                        key={sl.index}
                        type="button"
                        onClick={() => setSlideIdx(i)}
                        className={cn(
                          "w-full rounded-md border p-2 text-left text-xs transition-colors",
                          slideIdx === i
                            ? "border-[var(--accent-soft)] bg-[var(--surface-2)] text-[var(--text-primary)]"
                            : "border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                        )}
                      >
                        <div className="font-mono-tabular text-[10px] text-[var(--text-muted)]">Slide {sl.index}</div>
                        <div className="mt-0.5 truncate font-medium">{sl.title}</div>
                      </button>
                    ))}
                  </div>
                </aside>
                {(() => {
                  const slide = data.slides[slideIdx] ?? data.slides[0];
                  if (!slide) return null;
                  return (
                    <div className="flex flex-1 flex-col justify-between overflow-auto p-5 sm:p-8">
                      <div className="mx-auto w-full max-w-2xl rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] p-6 shadow-md">
                        <div className="font-mono-tabular text-[11px] text-[var(--text-muted)]">
                          Slide {slide.index} / {data.total_slides ?? data.slides.length}
                        </div>
                        <h3 className="mt-2 text-lg font-semibold text-[var(--text-primary)]">{slide.title}</h3>
                        {slide.bullets.length > 0 && (
                          <ul className="mt-4 list-disc space-y-2 pl-5 text-sm text-[var(--text-secondary)]">
                            {slide.bullets.map((b, bi) => (
                              <li key={bi}>{b}</li>
                            ))}
                          </ul>
                        )}
                        {slide.notes && (
                          <div className="mt-6 border-t border-[var(--border-subtle)] pt-3 text-xs text-[var(--text-muted)]">
                            <strong className="text-[var(--text-secondary)]">Speaker notes:</strong> {slide.notes}
                          </div>
                        )}
                      </div>
                      <div className="mt-4 flex items-center justify-center gap-3 text-xs">
                        <Button variant="secondary" size="sm" disabled={slideIdx <= 0} onClick={() => setSlideIdx((i) => Math.max(0, i - 1))}>
                          <ChevronLeft className="size-3.5" /> Prev Slide
                        </Button>
                        <span className="font-mono-tabular text-[var(--text-muted)]">
                          {slideIdx + 1} / {data.slides.length}
                        </span>
                        <Button variant="secondary" size="sm" disabled={slideIdx >= data.slides.length - 1} onClick={() => setSlideIdx((i) => Math.min(data.slides!.length - 1, i + 1))}>
                          Next Slide <ChevronRight className="size-3.5" />
                        </Button>
                      </div>
                    </div>
                  );
                })()}
              </div>
            ) : data?.kind === "markdown" ? (
              <div className="flex flex-1 flex-col overflow-hidden">
                <div className="flex items-center justify-between border-b border-[var(--border-subtle)] bg-[var(--surface-1)] px-4 py-1.5 text-xs">
                  <div className="inline-flex rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] p-0.5">
                    <button
                      type="button"
                      onClick={() => setMdMode("rendered")}
                      className={cn("rounded px-2.5 py-0.5 text-xs", mdMode === "rendered" ? "bg-[var(--surface-3)] text-[var(--text-primary)]" : "text-[var(--text-secondary)]")}
                    >
                      Rendered
                    </button>
                    <button
                      type="button"
                      onClick={() => setMdMode("raw")}
                      className={cn("rounded px-2.5 py-0.5 text-xs", mdMode === "raw" ? "bg-[var(--surface-3)] text-[var(--text-primary)]" : "text-[var(--text-secondary)]")}
                    >
                      Raw
                    </button>
                    {data.pdf_stream_url && (
                      <button
                        type="button"
                        onClick={() => setMdMode("pdf")}
                        className={cn("rounded px-2.5 py-0.5 text-xs", mdMode === "pdf" ? "bg-[var(--surface-3)] text-[var(--text-primary)]" : "text-[var(--text-secondary)]")}
                      >
                        PDF Layout
                      </button>
                    )}
                  </div>
                  <button type="button" onClick={() => void handleCopyCode()} className="inline-flex items-center gap-1 text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]">
                    {copied ? <Check className="size-3 text-emerald-300" /> : <Copy className="size-3" />}
                    <span>{copied ? "Copied" : "Copy text"}</span>
                  </button>
                </div>
                {mdMode === "pdf" && data.pdf_stream_url ? (
                  <iframe src={data.pdf_stream_url} title={file.name} className="h-full w-full flex-1 border-0 bg-neutral-900" />
                ) : mdMode === "raw" ? (
                  <pre className="flex-1 overflow-auto whitespace-pre-wrap p-5 font-mono text-xs leading-relaxed text-[var(--text-secondary)]">
                    {data.content || ""}
                  </pre>
                ) : (
                  <div className="prose prose-invert prose-sm max-w-none flex-1 overflow-auto p-6">
                    <ReactMarkdown remarkPlugins={[remarkGfm]}>{data.content || ""}</ReactMarkdown>
                  </div>
                )}
              </div>
            ) : data?.kind === "code" ? (
              <div className="flex flex-1 flex-col overflow-hidden">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[var(--surface-1)] px-4 py-1.5 text-xs">
                  <span className="font-mono text-[11px] uppercase text-[var(--text-muted)]">
                    {data.language || "text"} · {data.line_count ?? 0} lines
                  </span>
                  <div className="flex items-center gap-2">
                    <input
                      type="search"
                      value={codeSearch}
                      onChange={(e) => setCodeSearch(e.target.value)}
                      placeholder="Find in file..."
                      className="h-7 w-40 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2 text-xs text-[var(--text-primary)]"
                    />
                    <button type="button" onClick={() => void handleCopyCode()} className="inline-flex items-center gap-1 rounded border border-[var(--border-subtle)] px-2 py-1 text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]">
                      {copied ? <Check className="size-3 text-emerald-300" /> : <Copy className="size-3" />}
                      <span>{copied ? "Copied" : "Copy"}</span>
                    </button>
                  </div>
                </div>
                <div className="flex-1 overflow-auto bg-[#0d1016] p-4 font-mono text-xs leading-6">
                  {(data.content || "").split("\n").map((line, i) => {
                    const hit = codeSearch.trim() && line.toLowerCase().includes(codeSearch.trim().toLowerCase());
                    return (
                      <div key={i} className={cn("flex gap-4 px-2", hit && "rounded bg-amber-500/20")}>
                        <span className="w-10 shrink-0 select-none text-right font-mono-tabular text-[11px] text-[var(--text-muted)]/60">
                          {i + 1}
                        </span>
                        <span className="whitespace-pre text-[var(--text-secondary)]">{line}</span>
                      </div>
                    );
                  })}
                </div>
              </div>
            ) : data?.kind === "archive" && data.entries ? (
              <div className="flex flex-1 flex-col overflow-hidden">
                <div className="border-b border-[var(--border-subtle)] bg-[var(--surface-1)] px-4 py-2 text-xs text-[var(--text-secondary)]">
                  Read-only ZIP contents ({data.total_entries ?? data.entries.length} entries) — never auto-extracted
                </div>
                <div className="flex-1 overflow-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="sticky top-0 bg-[var(--surface-2)] text-[var(--text-muted)]">
                      <tr>
                        <th className="px-4 py-2 font-medium">Path</th>
                        <th className="px-4 py-2 text-right font-medium">Size</th>
                        <th className="px-4 py-2 text-right font-medium">Compressed</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--border-subtle)]">
                      {data.entries.map((entry, idx) => (
                        <tr key={idx} className="hover:bg-[var(--surface-1)]/60">
                          <td className="px-4 py-1.5 font-mono text-[11px] text-[var(--text-primary)]">{entry.name}</td>
                          <td className="px-4 py-1.5 text-right font-mono-tabular text-[11px] text-[var(--text-secondary)]">
                            {entry.is_dir ? "Folder" : fmtBytes(entry.size_bytes)}
                          </td>
                          <td className="px-4 py-1.5 text-right font-mono-tabular text-[11px] text-[var(--text-muted)]">
                            {entry.is_dir ? "—" : fmtBytes(entry.compressed_bytes)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            ) : data?.kind === "text" ? (
              <pre className="flex-1 overflow-auto whitespace-pre-wrap p-6 font-sans text-xs leading-6 text-[var(--text-secondary)]">
                {data.content || "(Empty file)"}
              </pre>
            ) : (
              <div className="flex flex-1 flex-col items-center justify-center gap-3 p-8 text-center text-xs">
                <FileText className="size-10 text-[var(--text-muted)]" />
                <p className="text-sm font-medium text-[var(--text-primary)]">{file.name}</p>
                <p className="max-w-md text-[var(--text-secondary)]">
                  {data?.reason || "Inline preview is not available for this binary format."}
                </p>
                <div className="mt-2 flex flex-wrap justify-center gap-2">
                  <a
                    href={`/api/google/drive/${encodeURIComponent(accountKey)}/files/${encodeURIComponent(file.id)}/download`}
              onClick={(event) => void downloadWithBearer(event)}
                    className="inline-flex h-8 items-center gap-1.5 rounded-md border border-[var(--border-default)] bg-[var(--surface-2)] px-3 text-xs font-medium text-[var(--text-primary)]"
                  >
                    <Download className="size-3.5" />
                    <span>Download File</span>
                  </a>
                  {file.web_view_link && (
                    <a
                      href={file.web_view_link}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex h-8 items-center gap-1.5 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-3 text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                    >
                      <ExternalLink className="size-3.5" />
                      <span>Open in Google Drive</span>
                    </a>
                  )}
                </div>
              </div>
            )}
          </div>

          {/* Optional Slide-In Info & Friday Actions Sidebar */}
          {showInfo && (
            <aside className="w-72 shrink-0 overflow-y-auto border-l border-[var(--border-subtle)] bg-[var(--surface-1)] p-4 text-xs">
              <h3 className="font-semibold text-[var(--text-primary)]">File Details</h3>
              <dl className="mt-3 space-y-2.5 text-[11px]">
                <div>
                  <dt className="text-[var(--text-muted)]">Type</dt>
                  <dd className="mt-0.5 break-all text-[var(--text-secondary)]">{file.mime_type}</dd>
                </div>
                <div>
                  <dt className="text-[var(--text-muted)]">Size</dt>
                  <dd className="mt-0.5 font-mono-tabular text-[var(--text-secondary)]">
                    {file.size_bytes != null ? fmtBytes(file.size_bytes) : "Native Google Workspace doc"}
                  </dd>
                </div>
                <div>
                  <dt className="text-[var(--text-muted)]">Owner</dt>
                  <dd className="mt-0.5 text-[var(--text-secondary)]">{data?.owner_name || file.owner_name || "—"}</dd>
                </div>
                <div>
                  <dt className="text-[var(--text-muted)]">Created</dt>
                  <dd className="mt-0.5 font-mono-tabular text-[var(--text-secondary)]">{fmtDate(data?.created_time || file.created_time)}</dd>
                </div>
                <div>
                  <dt className="text-[var(--text-muted)]">Modified</dt>
                  <dd className="mt-0.5 font-mono-tabular text-[var(--text-secondary)]">{fmtDate(data?.modified_time || file.modified_time)}</dd>
                </div>
                <div>
                  <dt className="text-[var(--text-muted)]">Sharing</dt>
                  <dd className="mt-0.5 text-[var(--text-secondary)]">{file.shared ? "Shared" : "Private"}</dd>
                </div>
                <div>
                  <dt className="text-[var(--text-muted)]">Friday Knowledge</dt>
                  <dd className="mt-0.5 text-[var(--text-secondary)]">
                    {file.indexed ? "Indexed (searchable)" : file.selected_for_index ? "Queued for sync" : "Not indexed"}
                  </dd>
                </div>
              </dl>

              {onAskFriday && (
                <div className="mt-5 space-y-1.5 border-t border-[var(--border-subtle)] pt-4">
                  <div className="font-semibold text-[var(--text-primary)]">Ask Friday</div>
                  <button
                    type="button"
                    onClick={() => askAboutFile("Summarize the key points of")}
                    className="w-full rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2.5 py-1.5 text-left text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                  >
                    Summarize key points
                  </button>
                  <button
                    type="button"
                    onClick={() => askAboutFile("Extract any deadlines, action items, or dates from")}
                    className="w-full rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2.5 py-1.5 text-left text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                  >
                    Extract deadlines &amp; tasks
                  </button>
                  <button
                    type="button"
                    onClick={() => askAboutFile("Explain the technical concepts in")}
                    className="w-full rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2.5 py-1.5 text-left text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                  >
                    Explain this document
                  </button>
                </div>
              )}
            </aside>
          )}
        </div>
      </div>
    </div>
  );
}

export default GoogleDrivePreviewModal;
