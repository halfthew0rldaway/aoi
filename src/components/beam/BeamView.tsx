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
  Radio,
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
  const [tab, setTab] = React.useState<"beam" | "radar">("beam");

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

  return (
    <div onPaste={handleUniversalPaste} className="flex h-full min-h-0 w-full flex-1 flex-col gap-3.5 p-4 sm:p-5 lg:overflow-hidden lg:px-7">
      {/* Header + Sub-Tab Switcher */}
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] px-4 py-3.5">
        <div className="flex items-center gap-3.5">
          <div className="flex size-11 items-center justify-center rounded-xl border border-sky-500/25 bg-sky-500/10 text-sky-400">
            <Radio className="size-5" />
          </div>
          <div>
            <h1 className="text-lg font-semibold text-[var(--text-primary)]">AOI Beam & Autopilot</h1>
            <p className="mt-0.5 text-[13px] text-[var(--text-muted)]">
              2-Way Resumable AirDrop (AOI ⇄ Telegram) · Signed Share Links · Multi-VPS Fleet & Renewal Radar
            </p>
          </div>
        </div>

        <div className="flex items-center gap-1.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-2)] p-1">
          <button
            type="button"
            onClick={() => setTab("beam")}
            className={`inline-flex h-9 items-center gap-2 rounded-lg px-4 text-[13px] font-medium transition-colors ${
              tab === "beam" ? "bg-sky-500/20 text-sky-200" : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
            }`}
          >
            <UploadCloud className="size-4" />
            <span>Beam Transfer</span>
          </button>
          <button
            type="button"
            onClick={() => setTab("radar")}
            className={`inline-flex h-9 items-center gap-2 rounded-lg px-4 text-[13px] font-medium transition-colors ${
              tab === "radar" ? "bg-emerald-500/20 text-emerald-200" : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
            }`}
          >
            <Server className="size-4" />
            <span>Fleet, Watchers & Renewals</span>
          </button>
        </div>
      </div>

      {error && (
        <div role="alert" className="flex items-center justify-between rounded-md border border-rose-500/35 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
          <div className="flex items-center gap-2">
            <AlertTriangle className="size-4 shrink-0" />
            <span>{error}</span>
          </div>
          <button type="button" onClick={() => setError(null)}><X className="size-3.5" /></button>
        </div>
      )}

      {notice && (
        <div className="flex items-center justify-between rounded-md border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-200">
          <span>{notice}</span>
          <button type="button" onClick={() => setNotice(null)}><X className="size-3.5" /></button>
        </div>
      )}

      {tab === "beam" ? (
        <>
          {/* Storage & Sync Bar */}
          {status && (
            <div className="grid shrink-0 grid-cols-2 gap-2.5 sm:grid-cols-5">
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] px-3.5 py-2.5">
                <div className="text-[10px] uppercase tracking-wider text-[var(--text-muted)]">Beam Storage</div>
                <div className="mt-0.5 font-mono text-sm font-semibold text-[var(--text-primary)]">
                  {status.used_human} / {status.quota_human}
                </div>
              </div>
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] px-3.5 py-2.5">
                <div className="text-[10px] uppercase tracking-wider text-[var(--text-muted)]">VPS Free Disk</div>
                <div className="mt-0.5 font-mono text-sm font-semibold text-emerald-400">{status.disk_free_human}</div>
              </div>
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] px-3.5 py-2.5">
                <div className="text-[10px] uppercase tracking-wider text-[var(--text-muted)]">AOI → Telegram</div>
                <div className="mt-0.5 font-mono text-lg font-semibold text-sky-300">{status.to_telegram_count}</div>
              </div>
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] px-3.5 py-2.5">
                <div className="text-[10px] uppercase tracking-wider text-[var(--text-muted)]">From Telegram</div>
                <div className="mt-0.5 font-mono text-lg font-semibold text-violet-300">{status.from_telegram_count}</div>
              </div>
              <div className="flex items-stretch">
                <button
                  type="button"
                  disabled={syncingTg}
                  onClick={() => void handleSyncTelegram()}
                  className="inline-flex w-full items-center justify-center gap-2 rounded-xl border border-violet-500/35 bg-violet-500/15 px-3.5 py-2 text-[13px] font-medium text-violet-200 hover:bg-violet-500/25 disabled:opacity-50"
                >
                  <RefreshCw className={`size-4 ${syncingTg ? "animate-spin" : ""}`} />
                  <span>{syncingTg ? "Syncing..." : "Pull from Telegram"}</span>
                </button>
              </div>
            </div>
          )}

          {/* Dual-Pane Workspace: Independent Scroll Composer (Left) + Independent Scroll & Paginated Feed (Right) */}
          <div className="grid min-h-0 flex-1 grid-cols-1 gap-4 lg:grid-cols-12 lg:overflow-hidden">
            {/* Left Composer Pane */}
            <div className="flex min-h-0 flex-col gap-3.5 overflow-y-auto pr-1 lg:col-span-5 xl:col-span-4">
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
              className={`flex shrink-0 flex-col justify-between gap-3 rounded-xl border-2 border-dashed p-4 transition-colors ${
                dragOver
                  ? "border-sky-400 bg-sky-500/10"
                  : "border-[var(--border-default)] bg-[var(--surface-1)] hover:border-[var(--border-strong)]"
              }`}
            >
              <div className="flex flex-col items-center gap-2 text-center">
                <UploadCloud className="size-8 text-sky-400" />
                <p className="text-sm font-medium text-[var(--text-primary)]">
                  Drag & drop ANY file or size here (4 MB resumable chunks)
                </p>
                <p className="text-xs text-[var(--text-muted)]">
                  ≤ 45 MB sends directly to Telegram · &gt; 45 MB stores on Oracle Batam & beams a signed download link to Telegram
                </p>
                <div className="mt-1 flex flex-wrap items-center justify-center gap-2">
                  <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-md border border-sky-500/40 bg-sky-500/15 px-4 py-1.5 text-xs font-medium text-sky-200 hover:bg-sky-500/25">
                    <Plus className="size-3.5" />
                    <span>Choose Files / Paste (Ctrl+V)</span>
                    <input type="file" multiple className="hidden" onChange={(e) => handleFiles(e.target.files)} />
                  </label>
                  <button
                    type="button"
                    onClick={() => void toggleRecording()}
                    className={`inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium ${
                      recording
                        ? "border-rose-500/50 bg-rose-500/20 text-rose-200"
                        : "border-[var(--border-default)] bg-[var(--surface-2)] text-[var(--text-primary)] hover:border-emerald-500/40"
                    }`}
                  >
                    {recording ? <Square className="size-3 fill-current" /> : <Mic className="size-3.5 text-emerald-400" />}
                    <span>{recording ? `Stop & Beam (${recordSeconds}s)` : "Record Audio"}</span>
                  </button>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2 border-t border-[var(--border-subtle)] pt-3 text-xs">
                <input
                  value={caption}
                  onChange={(e) => setCaption(e.target.value)}
                  placeholder="Optional caption / note..."
                  className="min-w-[160px] flex-1 rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2.5 py-1 text-[var(--text-primary)]"
                />
                <select
                  aria-label="Retention TTL"
                  value={ttlPreset}
                  onChange={(e) => setTtlPreset(e.target.value)}
                  className="rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2 py-1 text-[var(--text-primary)]"
                >
                  <option value="24h">Auto-expire 24h</option>
                  <option value="7d">Keep 7 days</option>
                  <option value="30d">Keep 30 days</option>
                  <option value="forever">Keep Forever</option>
                </select>
                <label className="inline-flex items-center gap-1.5 text-[var(--text-secondary)]">
                  <input
                    type="checkbox"
                    checked={sendToTelegram}
                    onChange={(e) => setSendToTelegram(e.target.checked)}
                  />
                  <span>Beam to Telegram</span>
                </label>
              </div>
            </div>

            {/* Universal Text / Code / Prompt / HTML / JSON Beam */}
            <form
              onSubmit={(e) => void handleSendSnippet(e)}
              className="flex min-h-[260px] flex-col justify-between gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-5 lg:col-span-6"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                <div className="flex items-center gap-1.5 font-medium text-[var(--text-primary)]">
                  <Sparkles className="size-3.5 text-emerald-400" />
                  <span>Universal Snippet Beam (Text · Code · HTML · Prompts)</span>
                </div>
                <select
                  aria-label="Snippet format"
                  value={snippetFormat}
                  onChange={(e) => setSnippetFormat(e.target.value)}
                  className="rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2 py-0.5 text-[11px] text-[var(--text-primary)]"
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
                className="rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2.5 py-1 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
              />
              <textarea
                rows={4}
                value={snippetText}
                onChange={(e) => setSnippetText(e.target.value)}
                placeholder="Paste prose, code, HTML, AI prompts, JSON, URLs, or screenshots (Ctrl+V)..."
                className="flex-1 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-2)] p-2.5 font-mono text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-emerald-500/40 focus:outline-none"
              />
              <div className="flex items-center justify-between text-[10px] font-mono text-[var(--text-muted)]">
                <span>
                  {snippetText.trim()
                    ? `${snippetText.trim().split(/\s+/).length} words · ~${Math.max(1, Math.round(snippetText.length / 4))} tokens`
                    : "Supports justified prose, sandboxed HTML preview, syntax & JSON"}
                </span>
                {snippetRichHtml && (
                  <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-emerald-300">Rich HTML captured ✓</span>
                )}
              </div>
              <button
                type="submit"
                disabled={sendingSnippet || (!snippetText.trim() && !snippetRichHtml.trim())}
                className="inline-flex items-center justify-center gap-1.5 rounded-md border border-emerald-500/40 bg-emerald-500/15 px-3 py-1.5 text-xs font-medium text-emerald-200 hover:bg-emerald-500/25 disabled:opacity-40"
              >
                <Send className="size-3.5" />
                <span>{sendingSnippet ? "Beaming..." : sendToTelegram ? "Beam to AOI & Telegram" : "Save Snippet"}</span>
              </button>
            </form>

            {/* Live Upload Progress Queue */}
            {uploads.length > 0 && (
              <div className="flex shrink-0 flex-col gap-2">
                {uploads.map((u) => {
                  const pct = Math.round((u.uploadedChunks / Math.max(1, u.totalChunks)) * 100);
                  return (
                    <div key={u.localId} className="rounded-md border border-sky-500/25 bg-[var(--surface-1)] p-3 text-xs">
                      <div className="flex items-center justify-between">
                        <span className="truncate font-mono text-[var(--text-primary)]">{u.filename}</span>
                        <span className="font-mono text-sky-300">
                          {u.status === "finalizing"
                            ? "Verifying SHA-256 & Beaming..."
                            : u.status === "done"
                              ? "Done ✓"
                              : u.status === "error"
                                ? u.error
                                : `${pct}% (${u.uploadedChunks}/${u.totalChunks} chunks)`}
                        </span>
                      </div>
                      <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-[var(--surface-3)]">
                        <div className="h-full bg-sky-400 transition-all" style={{ width: `${pct}%` }} />
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
            </div>

            {/* Right Beamed Feed Pane */}
            <div className="flex min-h-0 flex-col gap-3 overflow-hidden rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)]/70 p-3.5 lg:col-span-7 xl:col-span-8">
            {/* Filter Bar */}
            <div className="flex shrink-0 flex-wrap items-center gap-2">
            <div className="relative min-w-[200px] flex-1">
              <Search className="pointer-events-none absolute left-3 top-1/2 size-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search beamed files, captions, snippets..."
                className="w-full rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] py-1.5 pl-9 pr-3 text-xs text-[var(--text-primary)]"
              />
            </div>
            {(
              [
                ["all", "All"],
                ["aoi_to_telegram", "AOI → Telegram"],
                ["telegram_to_aoi", "From Telegram"],
                ["local_drop", "Local Drop"],
              ] as const
            ).map(([val, label]) => (
              <button
                key={val}
                type="button"
                onClick={() => {
                  setShowTrash(false);
                  setDirection(val);
                }}
                className={`rounded-md border px-2.5 py-1.5 text-xs ${
                  !showTrash && direction === val
                    ? "border-sky-500/40 bg-sky-500/15 text-sky-200"
                    : "border-[var(--border-subtle)] bg-[var(--surface-1)] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                }`}
              >
                {label}
              </button>
            ))}
            <button
              type="button"
              onClick={() => setShowTrash((t) => !t)}
              className={`inline-flex items-center gap-1 rounded-md border px-2.5 py-1.5 text-xs ${
                showTrash
                  ? "border-rose-500/40 bg-rose-500/15 text-rose-200"
                  : "border-[var(--border-subtle)] bg-[var(--surface-1)] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
              }`}
            >
              <Trash2 className="size-3" />
              <span>Trash ({status?.trash_count ?? 0})</span>
            </button>
          </div>

          {/* Items List (Independent Scroll + Pagination) */}
          <div className="grid min-h-0 flex-1 content-start grid-cols-1 gap-3 overflow-y-auto pr-1 md:grid-cols-2">
            {!loading && items.length === 0 ? (
              <div className="col-span-full flex min-h-[220px] flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-[var(--border-subtle)] bg-[var(--surface-1)] p-10 text-center text-sm text-[var(--text-muted)]">
                <UploadCloud className="size-9 text-[#3f3f46]" />
                <p>{showTrash ? "Beam Trash is empty." : "No beamed files or snippets yet. Drop a file, paste with Ctrl+V, or pull from Telegram!"}</p>
              </div>
            ) : (
              pagedBeamItems.map((item) => {
                const Icon = fileIcon(item.mime_type, item.kind);
                return (
                  <div
                    key={item.id}
                    className="flex flex-col justify-between gap-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3.5"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="flex min-w-0 items-start gap-2.5">
                        <div className="mt-0.5 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-2)] p-2 text-sky-400">
                          <Icon className="size-4" />
                        </div>
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5">
                            <span className="truncate text-xs font-medium text-[var(--text-primary)]">{item.filename}</span>
                            {item.pinned && <Pin className="size-3 shrink-0 text-amber-400" />}
                          </div>
                          <div className="mt-0.5 flex flex-wrap items-center gap-1.5 font-mono text-[10px] text-[var(--text-muted)]">
                            <span>{item.size_human}</span>
                            <span>·</span>
                            <span className="inline-flex items-center gap-0.5">
                              {item.direction === "telegram_to_aoi" ? (
                                <ArrowDownLeft className="size-3 text-violet-400" />
                              ) : (
                                <ArrowUpRight className="size-3 text-sky-400" />
                              )}
                              {item.direction.replace(/_/g, " ")}
                            </span>
                            {item.telegram_status !== "none" && (
                              <span className="rounded bg-[var(--surface-2)] px-1.5 py-0.5 text-emerald-300">
                                tg:{item.telegram_status}
                              </span>
                            )}
                          </div>
                          {item.caption && <p className="mt-1 text-xs text-[var(--text-secondary)]">{item.caption}</p>}
                          {item.kind === "file" && item.mime_type.startsWith("audio/") && (
                            <audio
                              controls
                              preload="none"
                              src={`/api/beam/items/${encodeURIComponent(item.id)}/download?inline=true`}
                              className="mt-2 h-8 w-full max-w-xs"
                            />
                          )}
                          {item.kind === "snippet" && (
                            <div className="mt-1.5">
                              <div className="mb-1 flex flex-wrap items-center gap-1 font-mono text-[10px]">
                                {item.content_format && (
                                  <span className="rounded border border-sky-500/30 bg-sky-500/10 px-1.5 py-0.5 uppercase text-sky-300">
                                    {item.content_format}
                                  </span>
                                )}
                                {item.language && item.language !== item.content_format && (
                                  <span className="rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-1.5 py-0.5 text-[var(--text-secondary)]">
                                    {item.language}
                                  </span>
                                )}
                                {(item.est_tokens ?? 0) > 0 && (
                                  <span className="text-[var(--text-muted)]">
                                    {item.word_count ?? 0}w · ~{item.est_tokens} tok
                                  </span>
                                )}
                              </div>
                              {item.content_format === "text" || item.content_format === "prompt" || item.content_format === "markdown" ? (
                                <p className="line-clamp-3 whitespace-pre-wrap text-justify text-xs leading-relaxed text-[#d4d4d8]">
                                  {item.snippet_text}
                                </p>
                              ) : (
                                <pre className="max-h-24 overflow-auto rounded bg-[var(--surface-2)] p-2 font-mono text-[11px] text-[var(--text-secondary)]">
                                  {item.snippet_text}
                                </pre>
                              )}
                            </div>
                          )}
                        </div>
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-1.5 border-t border-[var(--border-subtle)] pt-2">
                      <span className="font-mono text-[10px] text-[var(--text-muted)]">
                        {item.created_at.slice(0, 16).replace("T", " ")} · sha:{item.sha256.slice(0, 8)}
                      </span>
                      <div className="flex items-center gap-1">
                        {!showTrash ? (
                          <>
                            {item.kind === "snippet" ? (
                              <>
                                <button
                                  type="button"
                                  onClick={() => {
                                    setReaderItem(item);
                                    setReaderMode("rendered");
                                  }}
                                  className="inline-flex items-center gap-1 rounded border border-sky-500/30 bg-sky-500/10 px-2 py-1 text-[11px] text-sky-200 hover:bg-sky-500/20"
                                >
                                  <Eye className="size-3" />
                                  <span>Read</span>
                                </button>
                                <button
                                  type="button"
                                  onClick={() => void copyText(item.id, item.snippet_text)}
                                  className="inline-flex items-center gap-1 rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2 py-1 text-[11px] text-[var(--text-primary)]"
                                >
                                  {copiedId === item.id ? <Check className="size-3 text-emerald-400" /> : <Copy className="size-3" />}
                                  <span>Copy</span>
                                </button>
                                <button
                                  type="button"
                                  onClick={() => downloadSnippetAsFile(item)}
                                  className="rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] p-1 text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                                  title="Export as file"
                                >
                                  <Download className="size-3.5" />
                                </button>
                              </>
                            ) : (
                              <>
                                {item.previewable && (
                                  <button
                                    type="button"
                                    onClick={() => setPreviewItem(item)}
                                    className="rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] p-1 text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                                    title="Preview"
                                  >
                                    <Eye className="size-3.5" />
                                  </button>
                                )}
                                <a
                                  href={`/api/beam/items/${encodeURIComponent(item.id)}/download`}
                                  className="inline-flex items-center gap-1 rounded border border-sky-500/30 bg-sky-500/10 px-2 py-1 text-[11px] text-sky-200 hover:bg-sky-500/20"
                                >
                                  <Download className="size-3" />
                                  <span>Download</span>
                                </a>
                                <button
                                  type="button"
                                  onClick={() => {
                                    setShareModalItem(item);
                                    setCreatedShareUrl(null);
                                  }}
                                  className="rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] p-1 text-[var(--text-secondary)] hover:text-emerald-300"
                                  title="Create Signed Share Link"
                                >
                                  <Share2 className="size-3.5" />
                                </button>
                              </>
                            )}
                            <button
                              type="button"
                              onClick={() =>
                                void nexusApi.sendBeamToTelegram(item.id).then((r) => {
                                  setNotice(r.ok ? `Sent "${item.filename}" to Telegram (${r.status}).` : `Telegram failed: ${r.detail}`);
                                  void loadBeam();
                                })
                              }
                              className="rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] p-1 text-[var(--text-secondary)] hover:text-sky-300"
                              title="Send to Telegram"
                            >
                              <Send className="size-3.5" />
                            </button>
                            <button
                              type="button"
                              onClick={() => void nexusApi.patchBeamItem(item.id, { pinned: !item.pinned }).then(() => loadBeam())}
                              className="rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] p-1 text-[var(--text-muted)] hover:text-amber-300"
                              title="Pin"
                            >
                              <Pin className="size-3.5" />
                            </button>
                            <button
                              type="button"
                              onClick={() => void nexusApi.deleteBeamItem(item.id, false).then(() => loadBeam())}
                              className="rounded border border-rose-500/20 bg-rose-500/10 p-1 text-rose-300 hover:bg-rose-500/20"
                              title="Move to Trash"
                            >
                              <Trash2 className="size-3.5" />
                            </button>
                          </>
                        ) : (
                          <>
                            <button
                              type="button"
                              onClick={() => void nexusApi.restoreBeamItem(item.id).then(() => loadBeam())}
                              className="inline-flex items-center gap-1 rounded border border-emerald-500/35 bg-emerald-500/15 px-2 py-1 text-[11px] text-emerald-200"
                            >
                              <RotateCcw className="size-3" /> Restore
                            </button>
                            <button
                              type="button"
                              onClick={() => void nexusApi.deleteBeamItem(item.id, true).then(() => loadBeam())}
                              className="inline-flex items-center gap-1 rounded border border-rose-500/35 bg-rose-500/15 px-2 py-1 text-[11px] text-rose-200"
                            >
                              <Trash2 className="size-3" /> Purge
                            </button>
                          </>
                        )}
                      </div>
                    </div>
                  </div>
                );
              })
            )}
          </div>
          {items.length > BEAM_PAGE_SIZE && (
            <div className="flex shrink-0 items-center justify-between border-t border-[var(--border-subtle)] pt-2.5 font-mono text-[11px] text-[var(--text-muted)]">
              <span>
                {(safeBeamPage - 1) * BEAM_PAGE_SIZE + 1}–{Math.min(safeBeamPage * BEAM_PAGE_SIZE, items.length)} of {items.length} drops
              </span>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  disabled={safeBeamPage <= 1}
                  onClick={() => setBeamPage((p) => Math.max(1, p - 1))}
                  className="rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2.5 py-1 text-[var(--text-primary)] hover:border-[var(--border-strong)] disabled:cursor-not-allowed disabled:opacity-40"
                >
                  Prev
                </button>
                <span className="px-1 text-[var(--text-secondary)]">
                  {safeBeamPage}/{totalBeamPages}
                </span>
                <button
                  type="button"
                  disabled={safeBeamPage >= totalBeamPages}
                  onClick={() => setBeamPage((p) => Math.min(totalBeamPages, p + 1))}
                  className="rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2.5 py-1 text-[var(--text-primary)] hover:border-[var(--border-strong)] disabled:cursor-not-allowed disabled:opacity-40"
                >
                  Next
                </button>
              </div>
            </div>
          )}
            </div>
          </div>
        </>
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
