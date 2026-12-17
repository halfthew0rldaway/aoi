import * as React from "react";
import {
  AlertTriangle,
  AlignJustify,
  AlignLeft,
  ArrowDownLeft,
  ArrowUpRight,
  CalendarClock,
  Check,
  Code2,
  Copy,
  Download,
  Eye,
  File,
  FileCode2,
  FileText,
  Film,
  Globe,
  GraduationCap,
  Image as ImageIcon,
  Link2,
  Mic,
  Music,
  Pin,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  Send,
  Server,
  Share2,
  Sparkles,
  Square,
  Trash2,
  UploadCloud,
  X,
} from "lucide-react";

import { DataTable, type DataTableColumn } from "@/components/ui/data-table";
import { ApiAuthError, nexusApi } from "@/lib/api";
import type {
  BeamItem,
  BeamStatusResponse,
  HubOverviewResponse,
} from "@/types/nexus";

export interface BeamViewProps {
  onAuthRequired?: () => void;
}

interface UploadTask {
  localId: string;
  filename: string;
  size: number;
  uploadedChunks: number;
  totalChunks: number;
  status: "uploading" | "finalizing" | "done" | "error";
  error?: string;
}

function fileIcon(mime: string, kind: string) {
  if (kind === "snippet") return FileCode2;
  if (mime.startsWith("image/")) return ImageIcon;
  if (mime.startsWith("video/")) return Film;
  if (mime.startsWith("audio/")) return Music;
  if (mime === "application/pdf" || mime.startsWith("text/")) return FileText;
  return File;
}

export function BeamView({ onAuthRequired }: BeamViewProps) {
  const [tab, setTab] = React.useState<"beam" | "snippets" | "radar">("beam");
  const [selectedBeamId, setSelectedBeamId] = React.useState<string | null>(null);

  // Beam state
  const [status, setStatus] = React.useState<BeamStatusResponse | null>(null);
  const [items, setItems] = React.useState<BeamItem[]>([]);
  const [loading, setLoading] = React.useState(true);
  const [error, setError] = React.useState<string | null>(null);
  const [notice, setNotice] = React.useState<string | null>(null);

  const [query, setQuery] = React.useState("");
  const [direction, setDirection] = React.useState("all");
  const [showTrash, setShowTrash] = React.useState(false);

  const [dragOver, setDragOver] = React.useState(false);
  const [sendToTelegram, setSendToTelegram] = React.useState(true);
  const [ttlPreset, setTtlPreset] = React.useState("30d");
  const [caption, setCaption] = React.useState("");
  const [uploads, setUploads] = React.useState<UploadTask[]>([]);

  const [snippetTitle, setSnippetTitle] = React.useState("");
  const [snippetText, setSnippetText] = React.useState("");
  const [snippetRichHtml, setSnippetRichHtml] = React.useState("");
  const [snippetFormat, setSnippetFormat] = React.useState("auto");
  const [sendingSnippet, setSendingSnippet] = React.useState(false);
  const [syncingTg, setSyncingTg] = React.useState(false);

  // Voice / Audio Recorder state
  const [recording, setRecording] = React.useState(false);
  const [recordSeconds, setRecordSeconds] = React.useState(0);
  const mediaRecorderRef = React.useRef<MediaRecorder | null>(null);
  const audioChunksRef = React.useRef<Blob[]>([]);

  // Rich Snippet Reader Modal state
  const [readerItem, setReaderItem] = React.useState<BeamItem | null>(null);
  const [readerMode, setReaderMode] = React.useState<"rendered" | "raw">("rendered");
  const [justifyProse, setJustifyProse] = React.useState(true);
  const [wrapCode, setWrapCode] = React.useState(true);

  const [previewItem, setPreviewItem] = React.useState<BeamItem | null>(null);
  const [shareModalItem, setShareModalItem] = React.useState<BeamItem | null>(null);
  const [shareHours, setShareHours] = React.useState(24);
  const [shareMaxDownloads, setShareMaxDownloads] = React.useState(0);
  const [createdShareUrl, setCreatedShareUrl] = React.useState<string | null>(null);
  const [copiedId, setCopiedId] = React.useState<string | null>(null);

  // Automation Hub / Radar state
  const [hub, setHub] = React.useState<HubOverviewResponse | null>(null);
  const [hubLoading, setHubLoading] = React.useState(false);
  const [watcherLabel, setWatcherLabel] = React.useState("");
  const [watcherUrl, setWatcherUrl] = React.useState("");
  const [watcherKeyword, setWatcherKeyword] = React.useState("");
  const [checkingWatcherId, setCheckingWatcherId] = React.useState<string | null>(null);
  const [beamPage, setBeamPage] = React.useState(1);
  const BEAM_PAGE_SIZE = 6;

  React.useEffect(() => {
    setBeamPage(1);
  }, [query, direction, showTrash]);

  const totalBeamPages = Math.max(1, Math.ceil(items.length / BEAM_PAGE_SIZE));
  const safeBeamPage = Math.min(beamPage, totalBeamPages);
  const pagedBeamItems = React.useMemo(
    () => items.slice((safeBeamPage - 1) * BEAM_PAGE_SIZE, safeBeamPage * BEAM_PAGE_SIZE),
    [items, safeBeamPage],
  );

  const loadBeam = React.useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [st, list] = await Promise.all([
        nexusApi.fetchBeamStatus(),
        nexusApi.fetchBeamItems({
          q: query.trim() || undefined,
          direction,
          trash: showTrash,
        }),
      ]);
      setStatus(st);
      setItems(list.items);
    } catch (err) {
      if (err instanceof ApiAuthError) {
        onAuthRequired?.();
        return;
      }
      setError(err instanceof Error ? err.message : "Failed to load Beam.");
    } finally {
      setLoading(false);
    }
  }, [query, direction, showTrash, onAuthRequired]);

  const loadHub = React.useCallback(
    async (probeKulon = false) => {
      setHubLoading(true);
      try {
        const res = await nexusApi.fetchHubOverview(probeKulon);
        setHub(res);
      } catch (err) {
        if (err instanceof ApiAuthError) {
          onAuthRequired?.();
          return;
        }
        setError(err instanceof Error ? err.message : "Failed to load Autopilot Radar.");
      } finally {
        setHubLoading(false);
      }
    },
    [onAuthRequired],
  );

  React.useEffect(() => {
    const t = window.setTimeout(() => void loadBeam(), 100);
    return () => window.clearTimeout(t);
  }, [loadBeam]);

  React.useEffect(() => {
    if (tab === "radar" && !hub) {
      void loadHub(false);
    }
  }, [tab, hub, loadHub]);

  const uploadSingleFile = async (file: File) => {
    const localId = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    const chunkSize = status?.chunk_size_bytes ?? 4 * 1024 * 1024;
    const estChunks = Math.max(1, Math.ceil(file.size / chunkSize));

    setUploads((prev) => [
      { localId, filename: file.name, size: file.size, uploadedChunks: 0, totalChunks: estChunks, status: "uploading" },
      ...prev,
    ]);

    try {
      const init = await nexusApi.initBeamUpload({
        filename: file.name,
        total_size: file.size,
        mime_type: file.type || undefined,
        caption: caption.trim() || undefined,
        ttl_preset: ttlPreset,
        send_to_telegram: sendToTelegram,
        chunk_size: chunkSize,
      });

      for (let i = 0; i < init.total_chunks; i++) {
        const start = i * init.chunk_size;
        const end = Math.min(file.size, start + init.chunk_size);
        const slice = file.slice(start, end);
        await nexusApi.uploadBeamChunk(init.upload_id, i, slice);
        setUploads((prev) =>
          prev.map((u) =>
            u.localId === localId
              ? { ...u, uploadedChunks: i + 1, totalChunks: init.total_chunks }
              : u,
          ),
        );
      }

      setUploads((prev) =>
        prev.map((u) => (u.localId === localId ? { ...u, status: "finalizing" } : u)),
      );
      const done = await nexusApi.completeBeamUpload(init.upload_id);
      setUploads((prev) =>
        prev.map((u) => (u.localId === localId ? { ...u, status: "done" } : u)),
      );
      if (sendToTelegram) {
        const tgSt = String(done.telegram?.status ?? "");
        setNotice(
          tgSt === "sent_link"
            ? `Beamed "${file.name}" — large file (>45MB), sent signed download link to Telegram.`
            : `Beamed "${file.name}" to AOI & Telegram!`,
        );
      } else {
        setNotice(`Uploaded "${file.name}" to AOI Beam.`);
      }
      setCaption("");
      await loadBeam();
      window.setTimeout(() => {
        setUploads((prev) => prev.filter((u) => u.localId !== localId));
      }, 3500);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Upload failed";
      setUploads((prev) =>
        prev.map((u) => (u.localId === localId ? { ...u, status: "error", error: msg } : u)),
      );
      setError(msg);
    }
  };

  const handleFiles = (files: FileList | null) => {
    if (!files || files.length === 0) return;
    Array.from(files).forEach((f) => void uploadSingleFile(f));
  };

  const handleSendSnippet = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!snippetText.trim() && !snippetRichHtml.trim()) return;
    setSendingSnippet(true);
    setError(null);
    try {
      const res = await nexusApi.createBeamSnippet({
        title: snippetTitle.trim() || undefined,
        text: snippetText.trim(),
        rich_html: snippetRichHtml || undefined,
        content_format: snippetFormat,
        send_to_telegram: sendToTelegram,
        ttl_preset: ttlPreset,
      });
      setSnippetTitle("");
      setSnippetText("");
      setSnippetRichHtml("");
      setSnippetFormat("auto");
      setNotice(
        sendToTelegram
          ? `Beamed ${res.item.content_format ?? "snippet"} (${res.item.filename}) to AOI & Telegram.`
          : `Saved ${res.item.content_format ?? "snippet"} (${res.item.filename}) to AOI Beam.`,
      );
      await loadBeam();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to beam snippet.");
    } finally {
      setSendingSnippet(false);
    }
  };

  // Global Ctrl+V paste support (screenshots, files, rich HTML from Docs/Web)
  const handleUniversalPaste = (e: React.ClipboardEvent) => {
    const dt = e.clipboardData;
    if (!dt) return;
    if (dt.files && dt.files.length > 0) {
      e.preventDefault();
      handleFiles(dt.files);
      setNotice(`Pasted ${dt.files.length} file(s)/image(s) — uploading to Beam...`);
      return;
    }
    const html = dt.getData("text/html");
    if (html && html.trim().length > 0 && document.activeElement?.tagName === "TEXTAREA") {
      setSnippetRichHtml(html);
    }
  };

  // Browser Audio / Voice Recorder -> directly beams audio file
  React.useEffect(() => {
    if (!recording) return;
    const id = window.setInterval(() => setRecordSeconds((s) => s + 1), 1000);
    return () => window.clearInterval(id);
  }, [recording]);

  const toggleRecording = async () => {
    if (recording) {
      mediaRecorderRef.current?.stop();
      setRecording(false);
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      setError("Audio recording requires HTTPS + microphone permission in this browser.");
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mimeType = MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
        ? "audio/webm;codecs=opus"
        : "audio/webm";
      const rec = new MediaRecorder(stream, { mimeType });
      audioChunksRef.current = [];
      rec.ondataavailable = (ev) => {
        if (ev.data.size > 0) audioChunksRef.current.push(ev.data);
      };
      rec.onstop = () => {
        stream.getTracks().forEach((t) => t.stop());
        const blob = new Blob(audioChunksRef.current, { type: "audio/webm" });
        const stamp = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19);
        const file = new window.File([blob], `voice-note-${stamp}.webm`, { type: "audio/webm" });
        setRecordSeconds(0);
        void uploadSingleFile(file);
      };
      mediaRecorderRef.current = rec;
      setRecordSeconds(0);
      rec.start();
      setRecording(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Microphone access denied.");
    }
  };

  const downloadSnippetAsFile = (item: BeamItem) => {
    const content = item.snippet_text || item.rich_html || "";
    const blob = new Blob([content], { type: item.mime_type || "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = item.filename || "snippet.txt";
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleSyncTelegram = async () => {
    setSyncingTg(true);
    setError(null);
    try {
      const res = await nexusApi.syncBeamFromTelegram();
      setNotice(
        res.ingested > 0
          ? `Pulled ${res.ingested} new file(s) from Telegram into Beam!`
          : "No new files waiting from Telegram.",
      );
      await loadBeam();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Telegram sync failed.");
    } finally {
      setSyncingTg(false);
    }
  };

  const handleCreateShare = async () => {
    if (!shareModalItem) return;
    try {
      const res = await nexusApi.createBeamShare(shareModalItem.id, {
        hours: shareHours,
        max_downloads: shareMaxDownloads,
      });
      setCreatedShareUrl(res.url);
      await loadBeam();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create share link.");
    }
  };

  const copyText = async (id: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedId(id);
      window.setTimeout(() => setCopiedId((c) => (c === id ? null : c)), 2000);
    } catch {
      setError("Clipboard blocked by browser.");
    }
  };

  const handleAddWatcher = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!watcherLabel.trim() || !watcherUrl.trim()) return;
    setError(null);
    try {
      await nexusApi.createHubWatcher({
        label: watcherLabel.trim(),
        url: watcherUrl.trim(),
        selector_keyword: watcherKeyword.trim(),
      });
      setWatcherLabel("");
      setWatcherUrl("");
      setWatcherKeyword("");
      await loadHub(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to add watcher.");
    }
  };

  const handleCheckWatcher = async (id: string) => {
    setCheckingWatcherId(id);
    try {
      const res = await nexusApi.checkHubWatcher(id);
      setNotice(
        res.changed
          ? "Change detected on watched page! Telegram alerted."
          : res.ok
            ? "Checked — no change since last snapshot."
            : `Check failed: ${res.error ?? "error"}`,
      );
      await loadHub(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Watcher check failed.");
    } finally {
      setCheckingWatcherId(null);
    }
  };

  const selectedBeamItem = React.useMemo(
    () => items.find((i) => i.id === selectedBeamId) ?? pagedBeamItems[0] ?? null,
    [items, pagedBeamItems, selectedBeamId],
  );

  const beamColumns: DataTableColumn<BeamItem>[] = React.useMemo(
    () => [
      {
        key: "filename",
        header: "Transfer",
        sortValue: (item) => item.filename,
        render: (item) => {
          const Icon = fileIcon(item.mime_type, item.kind);
          const isSelected = selectedBeamItem?.id === item.id;
          return (
            <div className="flex min-w-0 max-w-[280px] items-center gap-2.5">
              <span
                className={`flex size-8 shrink-0 items-center justify-center rounded-[5px] border-[1.5px] border-[var(--memphis-ink-border)] ${
                  isSelected
                    ? "bg-[var(--memphis-mustard)] text-[#171717]"
                    : item.kind === "snippet"
                      ? "bg-[var(--memphis-teal-bg)] text-[var(--status-success-text)]"
                      : "bg-[var(--memphis-cobalt-bg)] text-[var(--status-info-text)]"
                }`}
              >
                <Icon className="size-4" />
              </span>
              <div className="min-w-0">
                <div className="flex items-center gap-1.5">
                  <span className="truncate font-medium text-[var(--text-primary)]">{item.filename}</span>
                  {item.pinned && <Pin className="size-3 shrink-0 text-[var(--memphis-coral)]" />}
                </div>
                {item.caption && (
                  <p className="truncate text-[11px] text-[var(--text-muted)]">{item.caption}</p>
                )}
              </div>
            </div>
          );
        },
      },
      {
        key: "direction",
        header: "Route",
        sortValue: (item) => item.direction,
        render: (item) => (
          <span className="inline-flex items-center gap-1 whitespace-nowrap rounded-[4px] border border-[var(--border-default)] bg-[var(--surface-2)] px-2 py-0.5 font-mono text-[10.5px] text-[var(--text-secondary)]">
            {item.direction === "telegram_to_aoi" ? (
              <ArrowDownLeft className="size-3 text-[var(--memphis-lavender)]" />
            ) : (
              <ArrowUpRight className="size-3 text-[var(--memphis-teal)]" />
            )}
            {item.direction === "telegram_to_aoi"
              ? "TG → AOI"
              : item.direction === "aoi_to_telegram"
                ? "AOI → TG"
                : "Local"}
          </span>
        ),
      },
      {
        key: "size",
        header: "Size",
        align: "right",
        numeric: true,
        sortValue: (item) => item.size_bytes ?? 0,
        render: (item) => (
          <span className="whitespace-nowrap font-mono text-xs tabular-nums text-[var(--text-primary)]">
            {item.size_human}
          </span>
        ),
      },
      {
        key: "created_at",
        header: "Timestamp",
        align: "right",
        numeric: true,
        sortValue: (item) => item.created_at,
        render: (item) => (
          <span className="whitespace-nowrap font-mono text-[11px] tabular-nums text-[var(--text-muted)]">
            {item.created_at.slice(5, 16).replace("T", " ")}
          </span>
        ),
      },
    ],
    [selectedBeamItem?.id],
  );

  return (
    <div onPaste={handleUniversalPaste} className="flex h-full min-h-0 w-full flex-1 flex-col gap-4 p-4 sm:p-5 lg:overflow-hidden lg:px-7">
      {/* Unboxed Studio Command Ribbon (Replaces Old Header Card + 5 KPI Cards!) */}
      <div className="flex shrink-0 flex-wrap items-end justify-between gap-3 border-b-2 border-[var(--memphis-ink-border)] pb-3">
        <div className="flex flex-wrap items-baseline gap-3">
          <h1 className="heading-page text-[var(--text-primary)]">AOI Beam</h1>
          <div className="inline-flex items-center gap-1 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-inset)] p-0.5 shadow-[var(--shadow-memphis-xs)]">
            {(
              [
                ["beam", "Transfer Studio", UploadCloud],
                ["snippets", "Snippet Desk", Sparkles],
                ["radar", "Fleet & Radar", Server],
              ] as const
            ).map(([id, label, TabIcon]) => (
              <button
                key={id}
                type="button"
                onClick={() => setTab(id)}
                className={`inline-flex h-8 items-center gap-1.5 rounded-[4px] px-3 font-display text-xs transition-all ${
                  tab === id
                    ? "border border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] font-bold text-[#171717] shadow-[2px_2px_0_var(--memphis-shadow)]"
                    : "font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                }`}
              >
                <TabIcon className="size-3.5" />
                <span>{label}</span>
              </button>
            ))}
          </div>
        </div>

        {/* Inline Telemetry & Telegram Pull (No Separate KPI Card Row!) */}
        <div className="flex flex-wrap items-center gap-2.5 text-xs">
          {status && (
            <div className="hidden items-center gap-3 rounded-[6px] border-[1.5px] border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-3 py-1.5 font-mono text-[11px] xl:flex">
              <span>
                <strong className="text-[var(--text-primary)]">{status.used_human}</strong>
                <span className="text-[var(--text-muted)]"> / {status.quota_human}</span>
              </span>
              <span className="text-[var(--border-default)]">|</span>
              <span className="text-[var(--status-success-text)]">{status.disk_free_human} free</span>
              <span className="text-[var(--border-default)]">|</span>
              <span>↑ {status.to_telegram_count} · ↓ {status.from_telegram_count}</span>
            </div>
          )}
          <button
            type="button"
            disabled={syncingTg}
            onClick={() => void handleSyncTelegram()}
            className="aoi-btn-secondary h-8 px-3 text-xs disabled:opacity-50"
          >
            <RefreshCw className={`size-3.5 ${syncingTg ? "animate-spin" : ""}`} />
            <span>{syncingTg ? "Syncing..." : "Pull from Telegram"}</span>
          </button>
        </div>
      </div>

      {error && (
        <div role="alert" className="flex shrink-0 items-center justify-between rounded-[6px] border-2 border-[var(--memphis-coral)] bg-[var(--memphis-coral-bg)] px-3 py-2 text-xs text-[var(--status-danger-text)]">
          <div className="flex items-center gap-2">
            <AlertTriangle className="size-4 shrink-0" />
            <span>{error}</span>
          </div>
          <button type="button" onClick={() => setError(null)}><X className="size-3.5" /></button>
        </div>
      )}

      {notice && (
        <div className="flex shrink-0 items-center justify-between rounded-[6px] border-2 border-[var(--memphis-teal)] bg-[var(--memphis-teal-bg)] px-3 py-2 text-xs text-[var(--status-success-text)]">
          <span>{notice}</span>
          <button type="button" onClick={() => setNotice(null)}><X className="size-3.5" /></button>
        </div>
      )}

      {tab === "beam" ? (
        <div className="flex min-h-0 flex-1 flex-col gap-4 lg:overflow-hidden">
          {/* Full-Width Horizontal Memphis Drop & Voice Canvas */}
          <div
            onDragOver={(e) => {
              e.preventDefault();
              setDragOver(true);
            }}
            onDragLeave={() => setDragOver(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragOver(false);
              handleFiles(e.dataTransfer.files);
            }}
            className={`relative grid shrink-0 grid-cols-1 overflow-hidden rounded-[var(--radius-md)] border-2 border-[var(--memphis-ink-border)] shadow-[var(--shadow-memphis-md)] transition-colors lg:grid-cols-12 ${
              dragOver ? "bg-[var(--memphis-teal-bg)]" : "bg-[var(--surface-1)]"
            }`}
          >
            {/* Left Memphis Color-Field Drop Trigger */}
            <div className="relative flex flex-wrap items-center justify-between gap-3 bg-[var(--memphis-mustard)]/90 px-4 py-3 dark:bg-[var(--surface-2)] lg:col-span-6 lg:border-r-2 lg:border-[var(--memphis-ink-border)]">
              <div className="flex min-w-0 items-center gap-3">
                <span className="flex size-10 shrink-0 items-center justify-center rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] text-[var(--memphis-cobalt)] shadow-[var(--shadow-memphis-xs)]">
                  <UploadCloud className="size-5" />
                </span>
                <div className="min-w-0">
                  <p className="font-display text-sm font-bold text-[#171717] dark:text-[var(--text-primary)]">
                    Drop any file, paste Ctrl+V, or record audio
                  </p>
                  <p className="truncate font-mono text-[10.5px] text-[#3f3b38] dark:text-[var(--text-secondary)]">
                    4 MB resumable chunks · ≤45 MB direct Telegram · &gt;45 MB signed link
                  </p>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <label className="aoi-btn-secondary h-8 cursor-pointer px-3 text-xs">
                  <Plus className="size-3.5" />
                  <span>Choose Files</span>
                  <input type="file" multiple className="hidden" onChange={(e) => handleFiles(e.target.files)} />
                </label>
                <button
                  type="button"
                  onClick={() => void toggleRecording()}
                  className={`inline-flex h-8 items-center gap-1.5 rounded-[6px] border-2 border-[var(--memphis-ink-border)] px-3 font-display text-xs font-semibold shadow-[var(--shadow-memphis-xs)] ${
                    recording
                      ? "bg-[var(--memphis-coral)] text-white"
                      : "bg-[var(--surface-1)] text-[var(--text-primary)] hover:bg-[var(--surface-2)]"
                  }`}
                >
                  {recording ? <Square className="size-3 fill-current" /> : <Mic className="size-3.5 text-[var(--memphis-coral)]" />}
                  <span>{recording ? `Stop (${recordSeconds}s)` : "Voice Note"}</span>
                </button>
              </div>
            </div>

            {/* Right Inline Transfer Options */}
            <div className="flex flex-wrap items-center gap-2.5 px-4 py-2.5 text-xs lg:col-span-6">
              <input
                value={caption}
                onChange={(e) => setCaption(e.target.value)}
                placeholder="Optional caption or note for next drop..."
                className="h-8 min-w-[160px] flex-1 rounded-[5px] border-[1.5px] border-[var(--border-default)] bg-[var(--surface-inset)] px-2.5 text-xs text-[var(--text-primary)] focus:border-[var(--memphis-cobalt)] focus:outline-none"
              />
              <select
                aria-label="Retention TTL"
                value={ttlPreset}
                onChange={(e) => setTtlPreset(e.target.value)}
                className="h-8 rounded-[5px] border-[1.5px] border-[var(--border-default)] bg-[var(--surface-inset)] px-2 text-xs text-[var(--text-primary)]"
              >
                <option value="24h">24h</option>
                <option value="7d">7 days</option>
                <option value="30d">30 days</option>
                <option value="forever">Forever</option>
              </select>
              <label className="inline-flex items-center gap-1.5 font-medium text-[var(--text-secondary)]">
                <input
                  type="checkbox"
                  checked={sendToTelegram}
                  onChange={(e) => setSendToTelegram(e.target.checked)}
                />
                <span>Beam to TG</span>
              </label>
            </div>
          </div>

          {/* Live Upload Progress Bar (only visible while uploading) */}
          {uploads.length > 0 && (
            <div className="flex shrink-0 flex-wrap gap-2">
              {uploads.map((u) => {
                const pct = Math.round((u.uploadedChunks / Math.max(1, u.totalChunks)) * 100);
                return (
                  <div key={u.localId} className="flex min-w-[260px] flex-1 flex-col gap-1 rounded-[6px] border-2 border-[var(--memphis-cobalt)] bg-[var(--surface-1)] px-3 py-2 text-xs shadow-[var(--shadow-memphis-xs)]">
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-mono font-semibold text-[var(--text-primary)]">{u.filename}</span>
                      <span className="font-mono text-[11px] text-[var(--status-info-text)]">
                        {u.status === "finalizing" ? "Verifying..." : u.status === "done" ? "Done ✓" : u.status === "error" ? u.error : `${pct}%`}
                      </span>
                    </div>
                    <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--surface-3)]">
                      <div className="h-full bg-[var(--memphis-cobalt)] transition-all" style={{ width: `${pct}%` }} />
                    </div>
                  </div>
                );
              })}
            </div>
          )}

          {/* Master-Detail Transfer Activity Workspace (8 Cols Table | 4 Cols Inspector) */}
          <div className="grid min-h-0 flex-1 grid-cols-1 gap-5 lg:grid-cols-12 lg:overflow-hidden">
            {/* Left 8 Cols: Search + Structured Transfer Activity Table */}
            <div className="flex min-h-0 flex-col gap-3 overflow-hidden lg:col-span-8">
              <div className="flex shrink-0 flex-wrap items-center gap-2">
                <div className="relative min-w-[180px] flex-1">
                  <Search className="pointer-events-none absolute left-3 top-1/2 size-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
                  <input
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    placeholder="Search beamed files, captions, snippets..."
                    className="h-8 w-full rounded-[6px] border-[1.5px] border-[var(--memphis-ink-border)] bg-[var(--surface-1)] pl-9 pr-3 text-xs text-[var(--text-primary)]"
                  />
                </div>
                {(
                  [
                    ["all", "All"],
                    ["aoi_to_telegram", "AOI → TG"],
                    ["telegram_to_aoi", "From TG"],
                    ["local_drop", "Local"],
                  ] as const
                ).map(([val, label]) => (
                  <button
                    key={val}
                    type="button"
                    onClick={() => {
                      setShowTrash(false);
                      setDirection(val);
                    }}
                    className={`h-8 rounded-[5px] border-[1.5px] px-2.5 font-display text-xs font-semibold transition-all ${
                      !showTrash && direction === val
                        ? "border-[var(--memphis-ink-border)] bg-[var(--memphis-teal)] text-[#171717] shadow-[2px_2px_0_var(--memphis-shadow)]"
                        : "border-[var(--border-default)] bg-[var(--surface-1)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                    }`}
                  >
                    {label}
                  </button>
                ))}
                <button
                  type="button"
                  onClick={() => setShowTrash((t) => !t)}
                  className={`inline-flex h-8 items-center gap-1 rounded-[5px] border-[1.5px] px-2.5 font-display text-xs font-semibold ${
                    showTrash
                      ? "border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)] text-white shadow-[2px_2px_0_var(--memphis-shadow)]"
                      : "border-[var(--border-default)] bg-[var(--surface-1)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  <Trash2 className="size-3" />
                  <span>Trash ({status?.trash_count ?? 0})</span>
                </button>
              </div>

              <div className="min-h-0 flex-1 overflow-y-auto pr-1">
                <DataTable
                  compact
                  columns={beamColumns}
                  rows={pagedBeamItems}
                  rowKey={(item) => item.id}
                  ariaLabel="Beamed transfers stream"
                  onRowClick={(item) => setSelectedBeamId(item.id)}
                  emptyMessage={
                    loading
                      ? "Loading transfer stream..."
                      : showTrash
                        ? "Beam Trash is empty."
                        : "No beamed files or snippets yet. Drop a file above, paste with Ctrl+V, or pull from Telegram."
                  }
                  footer={
                    items.length > BEAM_PAGE_SIZE ? (
                      <div className="flex w-full items-center justify-between font-mono text-[11px]">
                        <span>
                          {(safeBeamPage - 1) * BEAM_PAGE_SIZE + 1}–{Math.min(safeBeamPage * BEAM_PAGE_SIZE, items.length)} of {items.length} drops
                        </span>
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            disabled={safeBeamPage <= 1}
                            onClick={() => setBeamPage((p) => Math.max(1, p - 1))}
                            className="rounded border border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-2.5 py-1 text-[var(--text-primary)] disabled:opacity-40"
                          >
                            Prev
                          </button>
                          <span className="px-1">{safeBeamPage}/{totalBeamPages}</span>
                          <button
                            type="button"
                            disabled={safeBeamPage >= totalBeamPages}
                            onClick={() => setBeamPage((p) => Math.min(totalBeamPages, p + 1))}
                            className="rounded border border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-2.5 py-1 text-[var(--text-primary)] disabled:opacity-40"
                          >
                            Next
                          </button>
                        </div>
                      </div>
                    ) : undefined
                  }
                />
              </div>
            </div>

            {/* Right 4 Cols: Contextual Transfer Inspector */}
            <aside className="flex min-h-0 flex-col overflow-y-auto rounded-[var(--radius-md)] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] shadow-[var(--shadow-memphis-md)] lg:col-span-4">
              <div className="flex items-center justify-between border-b-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-4 py-2.5">
                <span className="font-mono text-[10.5px] font-bold uppercase tracking-[0.14em] text-[var(--text-primary)]">
                  Transfer Inspector
                </span>
                {selectedBeamItem && (
                  <span className="rounded-[4px] border border-[var(--memphis-ink-border)] bg-[var(--memphis-teal-bg)] px-1.5 py-0.5 font-mono text-[10px] font-semibold text-[var(--status-success-text)]">
                    {selectedBeamItem.kind.toUpperCase()}
                  </span>
                )}
              </div>

              {!selectedBeamItem ? (
                <div className="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center">
                  <div className="memphis-bacterio h-16 w-28 rounded-[6px] border-2 border-[var(--memphis-ink-border)] shadow-[4px_4px_0_var(--memphis-mustard)]" />
                  <p className="font-editorial text-xl text-[var(--text-primary)]">Select a transfer</p>
                  <p className="max-w-xs text-xs text-[var(--text-secondary)]">
                    Click any row in the activity stream to inspect metadata, preview audio or snippets, generate signed links, or beam to Telegram.
                  </p>
                </div>
              ) : (
                <div className="flex flex-1 flex-col justify-between gap-4 p-4">
                  <div className="space-y-3">
                    <div>
                      <h2 className="break-words font-display text-base font-bold text-[var(--text-primary)]">
                        {selectedBeamItem.filename}
                      </h2>
                      <p className="mt-1 font-mono text-[11px] text-[var(--text-muted)]">
                        {selectedBeamItem.size_human} · {selectedBeamItem.created_at.slice(0, 16).replace("T", " ")} · sha:{selectedBeamItem.sha256.slice(0, 8)}
                      </p>
                    </div>

                    {selectedBeamItem.caption && (
                      <p className="rounded-[5px] border border-[var(--border-default)] bg-[var(--surface-inset)] p-2.5 text-xs text-[var(--text-secondary)]">
                        {selectedBeamItem.caption}
                      </p>
                    )}

                    {selectedBeamItem.kind === "file" && selectedBeamItem.mime_type.startsWith("audio/") && (
                      <audio
                        controls
                        preload="none"
                        src={`/api/beam/items/${encodeURIComponent(selectedBeamItem.id)}/download?inline=true`}
                        className="h-9 w-full"
                      />
                    )}

                    {selectedBeamItem.kind === "snippet" && (
                      <pre className="max-h-56 overflow-auto rounded-[6px] border border-[var(--border-default)] bg-[var(--surface-inset)] p-3 font-mono text-xs leading-relaxed text-[var(--text-primary)]">
                        {selectedBeamItem.snippet_text}
                      </pre>
                    )}
                  </div>

                  {/* Inspector Action Controls */}
                  <div className="flex flex-wrap items-center gap-2 border-t-2 border-[var(--border-default)] pt-3">
                    {!showTrash ? (
                      <>
                        {selectedBeamItem.kind === "snippet" ? (
                          <>
                            <button
                              type="button"
                              onClick={() => {
                                setReaderItem(selectedBeamItem);
                                setReaderMode("rendered");
                              }}
                              className="aoi-btn-primary h-8 px-3 text-xs"
                            >
                              <Eye className="size-3.5" />
                              <span>Read</span>
                            </button>
                            <button
                              type="button"
                              onClick={() => void copyText(selectedBeamItem.id, selectedBeamItem.snippet_text)}
                              className="aoi-btn-secondary h-8 px-3 text-xs"
                            >
                              {copiedId === selectedBeamItem.id ? <Check className="size-3.5 text-[var(--memphis-teal)]" /> : <Copy className="size-3.5" />}
                              <span>Copy</span>
                            </button>
                            <button
                              type="button"
                              onClick={() => downloadSnippetAsFile(selectedBeamItem)}
                              className="aoi-btn-secondary h-8 px-2.5 text-xs"
                              title="Export as file"
                            >
                              <Download className="size-3.5" />
                            </button>
                          </>
                        ) : (
                          <>
                            <a
                              href={`/api/beam/items/${encodeURIComponent(selectedBeamItem.id)}/download`}
                              className="aoi-btn-primary h-8 px-3 text-xs"
                            >
                              <Download className="size-3.5" />
                              <span>Download</span>
                            </a>
                            {selectedBeamItem.previewable && (
                              <button
                                type="button"
                                onClick={() => setPreviewItem(selectedBeamItem)}
                                className="aoi-btn-secondary h-8 px-2.5 text-xs"
                                title="Preview"
                              >
                                <Eye className="size-3.5" />
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={() => {
                                setShareModalItem(selectedBeamItem);
                                setCreatedShareUrl(null);
                              }}
                              className="aoi-btn-secondary h-8 px-2.5 text-xs"
                              title="Create Signed Share Link"
                            >
                              <Share2 className="size-3.5" />
                            </button>
                          </>
                        )}
                        <button
                          type="button"
                          onClick={() =>
                            void nexusApi.sendBeamToTelegram(selectedBeamItem.id).then((r) => {
                              setNotice(r.ok ? `Sent "${selectedBeamItem.filename}" to Telegram (${r.status}).` : `Telegram failed: ${r.detail}`);
                              void loadBeam();
                            })
                          }
                          className="aoi-btn-secondary h-8 px-2.5 text-xs"
                          title="Send to Telegram"
                        >
                          <Send className="size-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => void nexusApi.patchBeamItem(selectedBeamItem.id, { pinned: !selectedBeamItem.pinned }).then(() => loadBeam())}
                          className="aoi-btn-secondary h-8 px-2.5 text-xs"
                          title="Pin"
                        >
                          <Pin className="size-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => void nexusApi.deleteBeamItem(selectedBeamItem.id, false).then(() => loadBeam())}
                          className="inline-flex h-8 items-center rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)] px-2.5 text-xs text-white shadow-[var(--shadow-memphis-xs)]"
                          title="Move to Trash"
                        >
                          <Trash2 className="size-3.5" />
                        </button>
                      </>
                    ) : (
                      <>
                        <button
                          type="button"
                          onClick={() => void nexusApi.restoreBeamItem(selectedBeamItem.id).then(() => loadBeam())}
                          className="aoi-btn-primary h-8 px-3 text-xs"
                        >
                          <RotateCcw className="size-3.5" /> Restore
                        </button>
                        <button
                          type="button"
                          onClick={() => void nexusApi.deleteBeamItem(selectedBeamItem.id, true).then(() => loadBeam())}
                          className="inline-flex h-8 items-center gap-1 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)] px-3 text-xs font-semibold text-white shadow-[var(--shadow-memphis-xs)]"
                        >
                          <Trash2 className="size-3.5" /> Purge
                        </button>
                      </>
                    )}
                  </div>
                </div>
              )}
            </aside>
          </div>
        </div>
      ) : tab === "snippets" ? (
        <div className="grid min-h-0 flex-1 grid-cols-1 gap-5 lg:grid-cols-12 lg:overflow-hidden">
          <form
            onSubmit={(e) => void handleSendSnippet(e)}
            className="flex min-h-0 flex-col gap-3 rounded-[var(--radius-md)] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-5 shadow-[var(--shadow-memphis-md)] lg:col-span-7"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Sparkles className="size-4 text-[var(--memphis-teal)]" />
                <h2 className="font-editorial text-2xl text-[var(--text-primary)]">Universal Snippet Desk</h2>
              </div>
              <select
                aria-label="Snippet format"
                value={snippetFormat}
                onChange={(e) => setSnippetFormat(e.target.value)}
                className="h-8 rounded-[5px] border-[1.5px] border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2.5 text-xs font-medium text-[var(--text-primary)]"
              >
                <option value="auto">Auto-Detect</option>
                <option value="text">Prose / Paragraphs</option>
                <option value="code">Code</option>
                <option value="prompt">AI Prompt</option>
                <option value="html">HTML / Rich</option>
                <option value="markdown">Markdown</option>
                <option value="json">JSON</option>
                <option value="url">URL / Links</option>
              </select>
            </div>
            <input
              value={snippetTitle}
              onChange={(e) => setSnippetTitle(e.target.value)}
              placeholder="Optional title (auto-named & extension-detected if blank)..."
              className="h-9 rounded-[5px] border-[1.5px] border-[var(--border-default)] bg-[var(--surface-inset)] px-3 text-xs text-[var(--text-primary)]"
            />
            <textarea
              rows={10}
              value={snippetText}
              onChange={(e) => setSnippetText(e.target.value)}
              placeholder="Paste prose, code, HTML, AI prompts, JSON, URLs, or screenshots (Ctrl+V)..."
              className="min-h-[200px] flex-1 rounded-[6px] border-[1.5px] border-[var(--border-default)] bg-[var(--surface-inset)] p-3 font-mono text-xs text-[var(--text-primary)] focus:border-[var(--memphis-cobalt)] focus:outline-none"
            />
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-mono text-[11px] text-[var(--text-muted)]">
                {snippetText.trim()
                  ? `${snippetText.trim().split(/\s+/).length} words · ~${Math.max(1, Math.round(snippetText.length / 4))} tokens`
                  : "Supports justified prose, sandboxed HTML preview, syntax & JSON"}
              </span>
              <button
                type="submit"
                disabled={sendingSnippet || (!snippetText.trim() && !snippetRichHtml.trim())}
                className="aoi-btn-primary h-9 px-4 text-xs disabled:opacity-40"
              >
                <Send className="size-3.5" />
                <span>{sendingSnippet ? "Beaming..." : sendToTelegram ? "Beam to AOI & Telegram" : "Save Snippet"}</span>
              </button>
            </div>
          </form>

          <aside className="flex min-h-0 flex-col gap-3 overflow-y-auto rounded-[var(--radius-md)] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-5 shadow-[var(--shadow-memphis-md)] lg:col-span-5">
            <h3 className="font-editorial text-xl text-[var(--text-primary)]">Recent Snippets</h3>
            <div className="divide-y divide-[var(--border-subtle)] border-t border-[var(--border-subtle)]">
              {items.filter((i) => i.kind === "snippet").slice(0, 8).map((s) => (
                <div key={s.id} className="flex items-center justify-between gap-2 py-2.5">
                  <div className="min-w-0">
                    <div className="truncate text-xs font-semibold text-[var(--text-primary)]">{s.filename}</div>
                    <p className="line-clamp-1 font-mono text-[11px] text-[var(--text-muted)]">{s.snippet_text}</p>
                  </div>
                  <button
                    type="button"
                    onClick={() => void copyText(s.id, s.snippet_text)}
                    className="aoi-btn-secondary h-7 px-2 text-[11px]"
                  >
                    {copiedId === s.id ? "Copied" : "Copy"}
                  </button>
                </div>
              ))}
              {items.filter((i) => i.kind === "snippet").length === 0 && (
                <p className="py-4 text-xs text-[var(--text-muted)]">No snippets saved yet.</p>
              )}
            </div>
          </aside>
        </div>
      ) : (
        /* ── Autopilot & Fleet Radar Tab (Features #1-#5) ── */
        <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto pr-1">
          <div className="flex items-center justify-between">
            <span className="text-xs text-[var(--text-muted)]">
              Live Multi-VPS Fleet (Beszel), Vault Renewal Radar, Kulon 24/7 Batam & Polite Web Watchers
            </span>
            <button
              type="button"
              onClick={() => void loadHub(true)}
              className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-2)] px-3 py-1.5 text-xs text-[var(--text-primary)] hover:border-[var(--border-strong)]"
            >
              <RefreshCw className={`size-3.5 ${hubLoading ? "animate-spin" : ""}`} />
              <span>Refresh + Live Probe Kulon</span>
            </button>
          </div>

          {/* #2 Multi-VPS Fleet Radar */}
          <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)] p-4">
            <div className="mb-3 flex items-center justify-between">
              <div className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
                <Server className="size-4 text-emerald-400" />
                <span>Multi-VPS Fleet Radar (Beszel)</span>
              </div>
              {hub?.fleet.beszel_url && (
                <a
                  href={hub.fleet.beszel_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="font-mono text-[11px] text-sky-400 hover:underline"
                >
                  Open Beszel ↗
                </a>
              )}
            </div>

            {hub?.fleet.alerts && hub.fleet.alerts.length > 0 && (
              <div className="mb-3 flex flex-col gap-1.5">
                {hub.fleet.alerts.map((a, idx) => (
                  <div
                    key={idx}
                    className="flex items-center gap-2 rounded border border-amber-500/35 bg-amber-500/10 px-3 py-1.5 text-xs text-amber-200"
                  >
                    <AlertTriangle className="size-3.5 shrink-0" />
                    <span>{a.message}</span>
                  </div>
                ))}
              </div>
            )}

            {hub?.fleet.systems && hub.fleet.systems.length > 0 ? (
              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
                {hub.fleet.systems.map((sys) => (
                  <div key={sys.id} className="rounded-md border border-[var(--border-subtle)] bg-[var(--surface-2)] p-3 text-xs">
                    <div className="flex items-center justify-between">
                      <span className="font-semibold text-[var(--text-primary)]">{sys.name}</span>
                      <span
                        className={`rounded-full px-2 py-0.5 font-mono text-[10px] ${
                          sys.status === "up"
                            ? "bg-emerald-500/15 text-emerald-300"
                            : "bg-rose-500/15 text-rose-300"
                        }`}
                      >
                        {sys.status}
                      </span>
                    </div>
                    <div className="mt-2 grid grid-cols-3 gap-1 font-mono text-[11px]">
                      <div>
                        <div className="text-[10px] text-[var(--text-muted)]">CPU</div>
                        <div className="text-[var(--text-primary)]">{sys.cpu_pct}%</div>
                      </div>
                      <div>
                        <div className="text-[10px] text-[var(--text-muted)]">RAM</div>
                        <div className={sys.mem_pct >= 85 ? "text-amber-400" : "text-[var(--text-primary)]"}>{sys.mem_pct}%</div>
                      </div>
                      <div>
                        <div className="text-[10px] text-[var(--text-muted)]">Disk</div>
                        <div className={sys.disk_pct >= 80 ? "text-amber-400" : "text-emerald-300"}>{sys.disk_pct}%</div>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-xs text-[var(--text-muted)]">
                {hub?.fleet.error || "Loading Beszel fleet telemetry..."}
              </p>
            )}
          </div>

          {/* #1 Kulon 24/7 + #4 Renewal Radar */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)] p-4">
              <div className="mb-2 flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
                <GraduationCap className="size-4 text-sky-400" />
                <span>Kulon 24/7 Batam Autopilot</span>
              </div>
              <div className="flex flex-col gap-1.5 text-xs text-[var(--text-secondary)]">
                <div>Region: <span className="font-mono text-emerald-300">{hub?.kulon.region ?? "ap-batam-1"}</span></div>
                <div>
                  Cached Courses: <span className="font-mono">{hub?.kulon.cache.courses ?? 0}</span> · Pending Actions:{" "}
                  <span className="font-mono text-amber-300">{hub?.kulon.cache.pending_items ?? 0}</span>
                </div>
                {hub?.kulon.live_probe.checked && (
                  <div className="font-mono text-[11px]">
                    Direct Probe:{" "}
                    {hub.kulon.live_probe.reachable ? (
                      <span className="text-emerald-300">HTTP {hub.kulon.live_probe.http_status} OK (No Cloudflare Block)</span>
                    ) : (
                      <span className="text-rose-300">{hub.kulon.live_probe.error || "Blocked/Unreachable"}</span>
                    )}
                  </div>
                )}
              </div>
            </div>

            <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)] p-4">
              <div className="mb-2 flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
                <CalendarClock className="size-4 text-amber-400" />
                <span>Vault Renewal & Expiry Radar</span>
              </div>
              {hub && hub.renewals.urgent_count + hub.renewals.upcoming_count + hub.renewals.rotation_due_count === 0 ? (
                <p className="text-xs text-emerald-300">All Vault credentials, VPS & domains are healthy — nothing expiring soon.</p>
              ) : (
                <div className="flex flex-col gap-1.5 text-xs">
                  {(hub?.renewals.urgent ?? []).map((r) => (
                    <div key={r.id} className="flex items-center justify-between rounded border border-rose-500/30 bg-rose-500/10 px-2.5 py-1 text-rose-200">
                      <span>{r.title}</span>
                      <span className="font-mono text-[11px]">
                        {r.days_until_expiry !== null && r.days_until_expiry < 0 ? "EXPIRED" : `${r.days_until_expiry}d left`}
                      </span>
                    </div>
                  ))}
                  {(hub?.renewals.upcoming ?? []).map((r) => (
                    <div key={r.id} className="flex items-center justify-between rounded border border-amber-500/25 bg-amber-500/10 px-2.5 py-1 text-amber-200">
                      <span>{r.title}</span>
                      <span className="font-mono text-[11px]">{r.days_until_expiry}d left</span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>

          {/* #3 Polite Web & Price Watchers */}
          <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)] p-4">
            <div className="mb-3 flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
              <Globe className="size-4 text-violet-400" />
              <span>Polite Web & Price Watchers (ETag + Content Diff → Telegram)</span>
            </div>
            <form onSubmit={(e) => void handleAddWatcher(e)} className="mb-3 flex flex-wrap gap-2 text-xs">
              <input
                required
                value={watcherLabel}
                onChange={(e) => setWatcherLabel(e.target.value)}
                placeholder="Label (e.g. Promo VPS / Pengumuman KRS)"
                className="w-52 rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2.5 py-1.5 text-[var(--text-primary)]"
              />
              <input
                required
                value={watcherUrl}
                onChange={(e) => setWatcherUrl(e.target.value)}
                placeholder="https://..."
                className="min-w-[200px] flex-1 rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2.5 py-1.5 font-mono text-[var(--text-primary)]"
              />
              <input
                value={watcherKeyword}
                onChange={(e) => setWatcherKeyword(e.target.value)}
                placeholder="Focus keyword (optional)"
                className="w-44 rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2.5 py-1.5 text-[var(--text-primary)]"
              />
              <button
                type="submit"
                className="inline-flex items-center gap-1 rounded border border-violet-500/40 bg-violet-500/15 px-3 py-1.5 font-medium text-violet-200 hover:bg-violet-500/25"
              >
                <Plus className="size-3.5" /> Add Watcher
              </button>
            </form>

            <div className="flex flex-col gap-2">
              {(hub?.watchers.watchers ?? []).length === 0 ? (
                <p className="text-xs text-[var(--text-muted)]">No web watchers yet. Add any public URL above to monitor changes.</p>
              ) : (
                (hub?.watchers.watchers ?? []).map((w) => (
                  <div key={w.id} className="flex flex-wrap items-center justify-between gap-2 rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-3 py-2 text-xs">
                    <div className="min-w-0">
                      <div className="font-medium text-[var(--text-primary)]">{w.label}</div>
                      <div className="truncate font-mono text-[10px] text-[var(--text-muted)]">
                        {w.url} · changes: {w.change_count} {w.last_checked_at ? `· checked ${w.last_checked_at.slice(0, 16).replace("T", " ")}` : ""}
                      </div>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        disabled={checkingWatcherId === w.id}
                        onClick={() => void handleCheckWatcher(w.id)}
                        className="rounded border border-[var(--border-default)] px-2.5 py-1 text-[11px] text-[var(--text-primary)] hover:border-violet-400"
                      >
                        {checkingWatcherId === w.id ? "Checking..." : "Check Now"}
                      </button>
                      <button
                        type="button"
                        onClick={() => void nexusApi.deleteHubWatcher(w.id).then(() => loadHub(false))}
                        className="rounded border border-rose-500/25 bg-rose-500/10 p-1 text-rose-300"
                      >
                        <Trash2 className="size-3.5" />
                      </button>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}

      {/* Universal Rich Reader / Code / HTML / Prompt Modal */}
      {readerItem && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-[var(--overlay-backdrop)] p-4 backdrop-blur-xs">
          <div className="flex max-h-[88vh] w-full max-w-4xl flex-col overflow-hidden rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)]">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-4 py-3">
              <div className="flex min-w-0 items-center gap-2">
                <Code2 className="size-4 shrink-0 text-sky-400" />
                <span className="truncate text-sm font-semibold text-[var(--text-primary)]">{readerItem.filename}</span>
                {readerItem.content_format && (
                  <span className="rounded border border-sky-500/30 bg-sky-500/10 px-1.5 py-0.5 font-mono text-[10px] uppercase text-sky-300">
                    {readerItem.content_format}
                  </span>
                )}
                {readerItem.language && readerItem.language !== readerItem.content_format && (
                  <span className="rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-secondary)]">
                    {readerItem.language}
                  </span>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-1.5 text-xs">
                <button
                  type="button"
                  onClick={() => setReaderMode((m) => (m === "rendered" ? "raw" : "rendered"))}
                  className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1 text-[11px] text-[var(--text-primary)]"
                >
                  {readerMode === "rendered" ? "Raw Source" : "Rendered View"}
                </button>
                {(readerItem.content_format === "text" || readerItem.content_format === "prompt" || readerItem.content_format === "markdown") && (
                  <button
                    type="button"
                    onClick={() => setJustifyProse((j) => !j)}
                    className="inline-flex items-center gap-1 rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2 py-1 text-[11px] text-[var(--text-primary)]"
                    title="Toggle Justify / Left Align"
                  >
                    {justifyProse ? <AlignJustify className="size-3.5" /> : <AlignLeft className="size-3.5" />}
                    <span>{justifyProse ? "Justify" : "Left"}</span>
                  </button>
                )}
                {readerItem.content_format === "code" && (
                  <button
                    type="button"
                    onClick={() => setWrapCode((w) => !w)}
                    className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2 py-1 text-[11px] text-[var(--text-primary)]"
                  >
                    {wrapCode ? "No Wrap" : "Wrap"}
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => void copyText("reader-copy", readerItem.snippet_text)}
                  className="inline-flex items-center gap-1 rounded border border-emerald-500/35 bg-emerald-500/15 px-2.5 py-1 text-[11px] text-emerald-200"
                >
                  {copiedId === "reader-copy" ? <Check className="size-3" /> : <Copy className="size-3" />}
                  <span>{copiedId === "reader-copy" ? "Copied" : "Copy All"}</span>
                </button>
                <button
                  type="button"
                  onClick={() => downloadSnippetAsFile(readerItem)}
                  className="inline-flex items-center gap-1 rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1 text-[11px] text-[var(--text-primary)]"
                >
                  <Download className="size-3" />
                  <span>Export</span>
                </button>
                <button type="button" onClick={() => setReaderItem(null)} className="p-1 text-[var(--text-muted)] hover:text-[var(--text-primary)]">
                  <X className="size-4" />
                </button>
              </div>
            </div>

            <div className="flex-1 overflow-auto bg-[var(--bg-base)] p-5">
              {readerMode === "raw" ? (
                <pre className="whitespace-pre-wrap break-all font-mono text-xs leading-relaxed text-[#d4d4d8]">
                  {readerItem.snippet_text || readerItem.rich_html}
                </pre>
              ) : readerItem.content_format === "html" ? (
                <iframe
                  title={readerItem.filename}
                  sandbox=""
                  srcDoc={`<!doctype html><html><head><style>body{font-family:system-ui,-apple-system,sans-serif;background:#0e0e12;color:#ededec;padding:20px;line-height:1.7;text-align:justify;max-width:74ch;margin:0 auto;}a{color:#38bdf8;}pre,code{background:#18181b;padding:2px 6px;border-radius:4px;font-family:monospace;}img{max-width:100%;height:auto;}</style></head><body>${readerItem.rich_html || readerItem.snippet_text}</body></html>`}
                  className="h-[65vh] w-full rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)]"
                />
              ) : readerItem.content_format === "json" ? (
                <pre className="whitespace-pre-wrap font-mono text-xs leading-relaxed text-emerald-200">
                  {(() => {
                    try {
                      return JSON.stringify(JSON.parse(readerItem.snippet_text), null, 2);
                    } catch {
                      return readerItem.snippet_text;
                    }
                  })()}
                </pre>
              ) : readerItem.content_format === "code" ? (
                <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3 font-mono text-xs">
                  {readerItem.snippet_text.split("\n").map((line, i) => (
                    <div key={i} className="flex gap-3 leading-6">
                      <span className="w-8 shrink-0 select-none text-right text-[#52525b]">{i + 1}</span>
                      <span className={`flex-1 text-[#e4e4e7] ${wrapCode ? "whitespace-pre-wrap break-all" : "whitespace-pre"}`}>
                        {line || " "}
                      </span>
                    </div>
                  ))}
                </div>
              ) : (
                <article
                  className={`mx-auto max-w-[72ch] space-y-3 text-sm leading-7 text-[#e4e4e7] ${
                    justifyProse ? "text-justify" : "text-left"
                  }`}
                >
                  {readerItem.snippet_text.split(/\n{2,}/).map((para, idx) => (
                    <p key={idx} className="whitespace-pre-wrap">
                      {para}
                    </p>
                  ))}
                </article>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Preview Modal */}
      {previewItem && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-[var(--overlay-backdrop)] p-4 backdrop-blur-xs">
          <div className="flex max-h-[88vh] w-full max-w-3xl flex-col overflow-hidden rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)]">
            <div className="flex items-center justify-between border-b border-[var(--border-subtle)] px-4 py-3">
              <span className="truncate text-sm font-medium text-[var(--text-primary)]">{previewItem.filename}</span>
              <button type="button" onClick={() => setPreviewItem(null)} className="text-[var(--text-muted)] hover:text-[var(--text-primary)]">
                <X className="size-4" />
              </button>
            </div>
            <div className="flex flex-1 items-center justify-center overflow-auto bg-[var(--bg-base)] p-4">
              {previewItem.mime_type.startsWith("image/") ? (
                <img
                  src={`/api/beam/items/${encodeURIComponent(previewItem.id)}/download?inline=true`}
                  alt={previewItem.filename}
                  className="max-h-[70vh] rounded object-contain"
                />
              ) : previewItem.mime_type.startsWith("video/") ? (
                <video
                  controls
                  src={`/api/beam/items/${encodeURIComponent(previewItem.id)}/download?inline=true`}
                  className="max-h-[70vh] w-full rounded"
                />
              ) : previewItem.mime_type.startsWith("audio/") ? (
                <audio controls src={`/api/beam/items/${encodeURIComponent(previewItem.id)}/download?inline=true`} className="w-full" />
              ) : (
                <iframe
                  title={previewItem.filename}
                  src={`/api/beam/items/${encodeURIComponent(previewItem.id)}/download?inline=true`}
                  className="h-[70vh] w-full rounded bg-white"
                />
              )}
            </div>
          </div>
        </div>
      )}

      {/* Signed Share Link Modal */}
      {shareModalItem && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-[var(--overlay-backdrop)] p-4 backdrop-blur-xs">
          <div className="flex w-full max-w-md flex-col gap-3 rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] p-4 text-xs">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
                <Link2 className="size-4 text-emerald-400" />
                <span>Create Signed Share Link</span>
              </div>
              <button type="button" onClick={() => setShareModalItem(null)}><X className="size-4 text-[var(--text-muted)]" /></button>
            </div>
            <p className="text-[var(--text-muted)]">
              Generate a temporary HMAC-signed link for <strong className="text-[var(--text-primary)]">{shareModalItem.filename}</strong> (no AOI login required).
            </p>
            <div className="grid grid-cols-2 gap-2">
              <label className="flex flex-col gap-1">
                <span className="text-[var(--text-muted)]">Expires in (hours)</span>
                <select
                  value={shareHours}
                  onChange={(e) => setShareHours(Number(e.target.value))}
                  className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2 py-1.5 text-[var(--text-primary)]"
                >
                  <option value={1}>1 hour</option>
                  <option value={24}>24 hours</option>
                  <option value={168}>7 days</option>
                </select>
              </label>
              <label className="flex flex-col gap-1">
                <span className="text-[var(--text-muted)]">Max Downloads (0 = unlimited)</span>
                <input
                  type="number"
                  min={0}
                  max={1000}
                  value={shareMaxDownloads}
                  onChange={(e) => setShareMaxDownloads(Number(e.target.value))}
                  className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-2 py-1.5 text-[var(--text-primary)]"
                />
              </label>
            </div>
            {createdShareUrl && (
              <div className="flex items-center gap-2 rounded border border-emerald-500/30 bg-emerald-500/10 p-2 font-mono text-[11px] text-emerald-200">
                <span className="truncate flex-1">{createdShareUrl}</span>
                <button
                  type="button"
                  onClick={() => void copyText("share-url", createdShareUrl)}
                  className="shrink-0 rounded bg-emerald-500/20 px-2 py-1"
                >
                  {copiedId === "share-url" ? "Copied" : "Copy"}
                </button>
              </div>
            )}
            <button
              type="button"
              onClick={() => void handleCreateShare()}
              className="rounded border border-emerald-500/40 bg-emerald-500/20 py-2 font-medium text-emerald-200 hover:bg-emerald-500/30"
            >
              Generate Signed Link
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

export default BeamView;
