import * as React from "react";
import { Check, ExternalLink, Eye, Music, Pin, Play, Search, Star, Trash2, Upload, X } from "lucide-react";
import { desktopBridge } from "../lib/bridge";
import { notchDataCache, NOTCH_CACHE_POLICIES, runAfterSettle, shelfPreviewCache, type CachedMediaPreview, type CachedThumbPreview } from "../lib/notchDataCache";
import { classifyShelfTile, formatByteSize } from "../lib/shelfFormat";
import type { ClipboardEntry, DesktopSettings } from "../types";

export interface SentBeamItem {
  id: string;
  name: string;
  sizeKb: number;
  addedAt: string;
}

export interface GlanceShelfViewProps {
  settings: DesktopSettings;
  clipboardItems: ClipboardEntry[];
  setClipboardItems: (items: ClipboardEntry[]) => void;
  copiedId: string | null;
  beamingClipId: string | null;
  onCopyHistory: (id: string) => void;
  onBeamClipboardFile: (entry: ClipboardEntry) => void;
  sentBeam: SentBeamItem[];
  beamSendState: "idle" | "uploading" | "sent" | "error";
  beamDragOver: boolean;
  setBeamDragOver: (v: boolean) => void;
  onDropFiles: (e: React.DragEvent) => void;
  onPickBeamFiles: (files: FileList | null) => void;
  onClearBeam: () => void;
}

type ShelfFilter = "all" | "images" | "docs" | "code" | "urls" | "pinned";

export const GlanceShelfView = React.memo(function GlanceShelfView({
  settings,
  clipboardItems,
  setClipboardItems,
  copiedId,
  beamingClipId,
  onCopyHistory,
  onBeamClipboardFile,
  sentBeam,
  beamSendState,
  beamDragOver,
  setBeamDragOver,
  onDropFiles,
  onPickBeamFiles,
  onClearBeam,
}: GlanceShelfViewProps) {
  const [filter, setFilter] = React.useState<ShelfFilter>("all");
  const [query, setQuery] = React.useState("");
  const [shelfFeedback, setShelfFeedback] = React.useState<{ message: string; kind: "ok" | "err" | "info" } | null>(null);
  const [previews, setPreviews] = React.useState<Record<string, CachedThumbPreview>>(
    () => shelfPreviewCache.getAllThumbsSnapshot(),
  );
  const [activePreviewId, setActivePreviewId] = React.useState<string | null>(null);
  const [mediaPreview, setMediaPreview] = React.useState<(CachedMediaPreview & { loading: boolean }) | null>(null);
  const mountedRef = React.useRef(true);
  const beamInputRef = React.useRef<HTMLInputElement | null>(null);

  React.useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  // Check file/folder availability (read-only) after pull-out settles so expand animation never stutters.
  React.useEffect(() => {
    return runAfterSettle(() => {
      void desktopBridge.checkShelfAvailability().then((updated) => {
        if (!Array.isArray(updated)) return;
        notchDataCache.set("shelf:entries", updated, NOTCH_CACHE_POLICIES.shelfMeta);
        for (const u of updated) {
          if (u.available === false && u.filePaths?.[0]) {
            shelfPreviewCache.evict(u.filePaths[0]);
          }
        }
        if (mountedRef.current) {
          setClipboardItems(updated);
        }
      });
    }, 340);
  }, [setClipboardItems]);

  // Listen for brief, non-persistent drop collection / rejection feedback
  React.useEffect(() => {
    let timer: number | undefined;
    const onFeedback = (ev: Event) => {
      const detail = (ev as CustomEvent<{ message?: string; kind?: "ok" | "err" | "info" }>).detail;
      if (!detail?.message) return;
      setShelfFeedback({ message: detail.message, kind: detail.kind ?? "info" });
      if (timer !== undefined) window.clearTimeout(timer);
      timer = window.setTimeout(() => setShelfFeedback(null), 2600);
    };
    window.addEventListener("friday-shelf-feedback", onFeedback);
    return () => {
      window.removeEventListener("friday-shelf-feedback", onFeedback);
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, []);

  // Persistent bounded-LRU thumbnail loader: NEVER drops in-flight IPC results on array ref changes!
  React.useEffect(() => {
    for (const item of clipboardItems.slice(0, 12)) {
      if (item.kind !== "files" || item.available === false || !item.filePaths?.[0]) continue;
      const p = item.filePaths[0];
      const extMeta = classifyShelfTile({
        kind: item.kind,
        category: item.category,
        nameOrPreview: p.split(/[/\\]/).pop() || item.preview,
        filePath: p,
        isFolder: item.isFolder,
      });
      if (!extMeta.isImage) continue;
      const cached = shelfPreviewCache.getThumb(p);
      if (cached !== undefined) {
        setPreviews((prev) => (prev[p] === cached ? prev : { ...prev, [p]: cached }));
        continue;
      }
      void shelfPreviewCache
        .loadThumb(p, () => desktopBridge.getLocalFilePreview(p))
        .then((res) => {
          if (!res || !mountedRef.current) return;
          setPreviews((prev) => (prev[p] === res ? prev : { ...prev, [p]: res }));
        });
    }
  }, [clipboardItems]);

  const enriched = React.useMemo(() => {
    return clipboardItems.map((c) => {
      const fp = c.filePaths?.[0];
      const nameOrPreview = fp ? fp.split(/[/\\]/).pop() || c.preview : c.preview;
      const meta = classifyShelfTile({
        kind: c.kind,
        category: c.category,
        nameOrPreview,
        filePath: fp,
        isFolder: c.isFolder,
      });
      return { item: c, fp, name: nameOrPreview, meta };
    });
  }, [clipboardItems]);

  const activePreviewEntry = React.useMemo(
    () => (activePreviewId ? enriched.find((e) => e.item.id === activePreviewId) ?? null : null),
    [activePreviewId, enriched],
  );

  const openPreview = React.useCallback((entry: ClipboardEntry) => {
    setActivePreviewId(entry.id);
    if (entry.kind === "text") {
      setMediaPreview({
        loading: false,
        ok: true,
        kind: "text",
        mimeType: entry.category === "url" ? "text/uri-list" : "text/plain",
        sizeBytes: entry.byteLen ?? entry.text.length,
        dataUrl: null,
        textSnippet: entry.text,
        tooLarge: false,
        error: null,
      });
      return;
    }
    const fp = entry.filePaths?.[0];
    if (!fp) {
      setMediaPreview({
        loading: false,
        ok: false,
        kind: "other",
        mimeType: "",
        sizeBytes: 0,
        dataUrl: null,
        textSnippet: null,
        tooLarge: false,
        error: "No file path available",
      });
      return;
    }
    const cached = shelfPreviewCache.getMedia(fp);
    if (cached) {
      setMediaPreview({ loading: false, ...cached });
      return;
    }
    setMediaPreview({
      loading: true,
      ok: false,
      kind: "other",
      mimeType: "",
      sizeBytes: 0,
      dataUrl: null,
      textSnippet: null,
      tooLarge: false,
      error: null,
    });
    void shelfPreviewCache
      .loadMedia(fp, () => desktopBridge.getShelfMediaPreview(fp))
      .then((res) => {
        if (!mountedRef.current) return;
        setMediaPreview({ loading: false, ...res });
      });
  }, []);

  const closePreview = React.useCallback(() => {
    setActivePreviewId(null);
    setMediaPreview(null);
  }, []);

  React.useEffect(() => {
    if (!activePreviewId) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        closePreview();
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [activePreviewId, closePreview]);

  const counts = React.useMemo(() => {
    let images = 0;
    let docs = 0;
    let code = 0;
    let urls = 0;
    let pinned = 0;
    for (const e of enriched) {
      if (e.meta.group === "images") images += 1;
      else if (e.meta.group === "docs") docs += 1;
      else if (e.meta.group === "code") code += 1;
      else if (e.meta.group === "urls") urls += 1;
      if (e.item.pinned) pinned += 1;
    }
    return { all: enriched.length, images, docs, code, urls, pinned };
  }, [enriched]);

  const filtered = React.useMemo(() => {
    const q = query.trim().toLowerCase();
    return enriched.filter(({ item, name, meta }) => {
      if (filter === "pinned" && !item.pinned) return false;
      if (filter !== "all" && filter !== "pinned" && meta.group !== filter) return false;
      if (!q) return true;
      return name.toLowerCase().includes(q) || item.text.toLowerCase().includes(q);
    });
  }, [enriched, filter, query]);

  const breakdownParts: string[] = [];
  if (counts.images > 0) breakdownParts.push(`${counts.images} image${counts.images === 1 ? "" : "s"}`);
  if (counts.docs > 0) breakdownParts.push(`${counts.docs} doc${counts.docs === 1 ? "" : "s"}`);
  if (counts.code > 0) breakdownParts.push(`${counts.code} code`);
  if (counts.urls > 0) breakdownParts.push(`${counts.urls} link${counts.urls === 1 ? "" : "s"}`);

  return (
    <div
      className={`fd-gs-layout ${beamDragOver ? "drag-over" : ""}`}
      onDragOver={(e) => {
        e.preventDefault();
        setBeamDragOver(true);
      }}
      onDragLeave={() => setBeamDragOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setBeamDragOver(false);
        if (settings.shelfNativeDndEnabled === false) return;
        // Handle browser/app URL or text drops into Shelf ONLY (never auto-uploads to Beam!).
        const uri = e.dataTransfer.getData("text/uri-list")?.split(/\r?\n/).find((l) => l && !l.startsWith("#"));
        const plain = e.dataTransfer.getData("text/plain")?.trim();
        const droppedText = uri || plain;
        if (droppedText && (!e.dataTransfer.files || e.dataTransfer.files.length === 0)) {
          void desktopBridge.shelfCollectText(droppedText).then((res) => {
            if (res.addedCount > 0) setClipboardItems(res.entries);
            window.dispatchEvent(
              new CustomEvent("friday-shelf-feedback", {
                detail: {
                  message:
                    res.addedCount > 0
                      ? "Collected to Shelf"
                      : res.duplicateCount > 0
                        ? "Already on shelf"
                        : `Skipped: ${res.rejectedReasons[0] || "unsupported"}`,
                  kind: res.addedCount > 0 ? "ok" : res.rejectedCount > 0 ? "err" : "info",
                },
              }),
            );
          });
          return;
        }
        // Note: OS file drops are ingested by Tauri's native window drop handler (shelf_collect_paths),
        // keeping Shelf collection strictly separate from explicit Send to Beam.
        if (e.dataTransfer.files && e.dataTransfer.files.length > 0 && !("__TAURI_INTERNALS__" in window)) {
          onDropFiles(e);
        }
      }}
    >
      <input
        ref={beamInputRef}
        type="file"
        multiple
        style={{ display: "none" }}
        onChange={(e) => {
          onPickBeamFiles(e.target.files);
          e.target.value = "";
        }}
      />

      {/* Left summary + AOI Beam drop */}
      <div className="fd-gs-summary">
        <div className="fd-row-between">
          <span className="fd-ga-kicker">On the shelf</span>
          {clipboardItems.length > 0 && (
            <button
              type="button"
              className="fd-ga-clear-btn"
              onClick={() => void desktopBridge.clearClipboardHistory(true).then(setClipboardItems)}
              title="Clear unpinned clipboard history"
              aria-label="Clear unpinned clipboard history"
            >
              <X size={11} />
            </button>
          )}
        </div>
        <div className="fd-ga-big-num">{clipboardItems.length}</div>
        <div className="fd-ga-num-sub">items within reach</div>

        <div className="fd-gs-breakdown">
          {breakdownParts.length > 0 ? breakdownParts.join("\n") : "Copy files, images,\ncode, or links."}
        </div>

        {/* Compact send-only AOI Beam drop target */}
        <button
          type="button"
          className={`fd-gs-beam-btn ${beamDragOver ? "active" : ""}`}
          onClick={() => beamInputRef.current?.click()}
          title="Drop files anywhere or click to send to AOI Beam"
        >
          {beamSendState === "sent" ? (
            <Check size={12} className="fd-ok" />
          ) : (
            <Upload size={12} className={beamSendState === "uploading" ? "fd-accent" : ""} />
          )}
          <span className="fd-truncate">
            {beamDragOver
              ? "Drop to collect"
              : beamSendState === "uploading"
                ? "Sending…"
                : beamSendState === "sent"
                  ? `Sent (${sentBeam.length})`
                  : beamSendState === "error"
                    ? "Beam failed"
                    : "Send to Beam"}
          </span>
          {sentBeam.length > 0 && beamSendState === "idle" && (
            <span
              className="fd-gs-beam-clear"
              onClick={(e) => {
                e.stopPropagation();
                onClearBeam();
              }}
              title="Clear sent log"
            >
              ×
            </span>
          )}
        </button>
      </div>

      {/* Right: filters + search + 3x2 visual tile grid */}
      <div className="fd-gs-right">
        <div className="fd-gs-toolbar">
          <div className="fd-ga-filters">
            {(
              [
                ["all", `All · ${counts.all}`],
                ["images", `Images · ${counts.images}`],
                ["docs", `Docs · ${counts.docs}`],
                ["code", "Code"],
                ["urls", "URLs"],
                ["pinned", "Pin"],
              ] as Array<[ShelfFilter, string]>
            )
              .filter(([k]) => k === "all" || k === "images" || k === "docs" || counts[k] > 0 || filter === k)
              .map(([k, label]) => (
                <button
                  key={k}
                  type="button"
                  className={`fd-ga-pill ${filter === k ? "active" : ""}`}
                  onClick={() => setFilter(k)}
                >
                  {label}
                </button>
              ))}
          </div>
          <div className="fd-clip-search-wrap fd-gs-search">
            <Search size={10} className="fd-muted" />
            <input
              className="fd-clip-search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search…"
              aria-label="Search clipboard history"
            />
          </div>
        </div>

        {shelfFeedback && (
          <div className={`fd-gs-feedback ${shelfFeedback.kind}`} role="status">
            {shelfFeedback.message}
          </div>
        )}

        {!settings.clipboardHistoryEnabled ? (
          <div className="fd-nc-empty fd-ga-empty">Clipboard history is turned off in Settings.</div>
        ) : filtered.length === 0 ? (
          <div className="fd-nc-empty fd-ga-empty">
            {settings.clipboardPrivateMode
              ? "Private mode paused new captures."
              : clipboardItems.length === 0
                ? "Copy images, docs, code, or links (Ctrl+C), or drop files here to send to AOI Beam."
                : "No matching items."}
          </div>
        ) : (
          <div className="fd-gs-grid fd-chat-scroll">
            {filtered.slice(0, 9).map(({ item, fp, name, meta }) => {
              const preview = fp ? previews[fp] : undefined;
              const imgUrl = meta.isImage ? preview?.dataUrl : null;
              const sizeStr = formatByteSize(preview?.sizeBytes ?? item.byteLen);
              return (
                <div
                  key={item.id}
                  className={`fd-gs-tile ${item.pinned ? "pinned" : ""} ${item.available === false ? "missing" : ""}`}
                  onClick={() => onCopyHistory(item.id)}
                  onDoubleClick={(e) => {
                    e.stopPropagation();
                    openPreview(item);
                  }}
                  title={
                    item.available === false
                      ? `Original missing: ${item.filePaths.join("\n")}`
                      : item.kind === "files"
                        ? `${item.filePaths.join("\n")}\nDouble-click or press eye to preview`
                        : `${item.text}\nDouble-click or press eye to preview`
                  }
                >
                  <div
                    className="fd-gs-tile-art"
                    style={imgUrl ? undefined : { background: meta.bg, color: meta.fg }}
                  >
                    {imgUrl ? (
                      <img src={imgUrl} alt={name} className="fd-gs-tile-img" decoding="async" />
                    ) : (
                      <span className="fd-gs-tile-badge">{meta.badge}</span>
                    )}
                    {(meta.isVideo || meta.isAudio) && (
                      <span className="fd-gs-media-badge" aria-hidden="true">
                        {meta.isVideo ? <Play size={8} fill="currentColor" /> : <Music size={8} />}
                      </span>
                    )}
                    <div className="fd-gs-tile-actions" onClick={(e) => e.stopPropagation()}>
                      <button
                        type="button"
                        className="fd-gs-act"
                        onClick={() => openPreview(item)}
                        aria-label="Preview item"
                        title="Preview media"
                      >
                        <Eye size={9} />
                      </button>
                      <button
                        type="button"
                        className={`fd-gs-act ${item.pinned ? "active" : ""}`}
                        onClick={() => void desktopBridge.toggleClipboardPin(item.id).then(setClipboardItems)}
                        aria-label={item.pinned ? "Unpin item" : "Pin item"}
                      >
                        <Pin size={9} />
                      </button>
                      <button
                        type="button"
                        className={`fd-gs-act ${item.favorite ? "active" : ""}`}
                        onClick={() => void desktopBridge.toggleClipboardFavorite(item.id).then(setClipboardItems)}
                        aria-label={item.favorite ? "Remove favorite" : "Favorite"}
                      >
                        <Star size={9} fill={item.favorite ? "currentColor" : "none"} />
                      </button>
                      {item.kind === "files" && item.filePaths.length > 0 && (
                        <button
                          type="button"
                          className="fd-gs-act"
                          onClick={() => onBeamClipboardFile(item)}
                          title="Send to AOI Beam"
                        >
                          <Upload size={9} className={beamingClipId === item.id ? "fd-accent" : ""} />
                        </button>
                      )}
                      <button
                        type="button"
                        className="fd-gs-act"
                        onClick={() => {
                          if (fp) shelfPreviewCache.evict(fp);
                          void desktopBridge.removeClipboardItem(item.id).then((next) => {
                            notchDataCache.set("shelf:entries", next, NOTCH_CACHE_POLICIES.shelfMeta);
                            setClipboardItems(next);
                          });
                        }}
                        title="Remove"
                      >
                        <Trash2 size={9} />
                      </button>
                    </div>
                  </div>
                  <div className="fd-gs-tile-meta">
                    <div className="fd-gs-tile-name fd-truncate">
                      {copiedId === item.id ? "Copied!" : name}
                    </div>
                    <div className="fd-gs-tile-sub fd-truncate">
                      {item.available === false ? "Missing" : meta.subLabel}
                      {item.available !== false && sizeStr ? ` · ${sizeStr}` : ""}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}

        {activePreviewId && (
          <div
            className="fd-gs-preview-overlay"
            role="dialog"
            aria-label="Shelf media preview"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="fd-gs-preview-head">
              <strong className="fd-truncate" style={{ fontSize: 11 }}>
                {activePreviewEntry?.name ?? "Preview"}
              </strong>
              <span className="fd-muted" style={{ fontSize: 9.5, flexShrink: 0 }}>
                {formatByteSize(mediaPreview?.sizeBytes ?? activePreviewEntry?.item.byteLen)}
              </span>
              <button
                type="button"
                className="fd-ga-clear-btn"
                onClick={closePreview}
                aria-label="Close preview"
              >
                <X size={11} />
              </button>
            </div>
            <div className="fd-gs-preview-stage">
              {mediaPreview?.loading ? (
                <span className="fd-muted" style={{ fontSize: 10.5 }}>Loading preview…</span>
              ) : mediaPreview?.error ? (
                <span className="fd-muted" style={{ fontSize: 10.5 }}>{mediaPreview.error}</span>
              ) : mediaPreview?.kind === "image" && mediaPreview.dataUrl ? (
                <img
                  src={mediaPreview.dataUrl}
                  alt={activePreviewEntry?.name ?? "preview"}
                  className="fd-gs-preview-media"
                />
              ) : mediaPreview?.kind === "video" && mediaPreview.dataUrl ? (
                <video
                  src={mediaPreview.dataUrl}
                  controls
                  autoPlay
                  playsInline
                  className="fd-gs-preview-media"
                />
              ) : mediaPreview?.kind === "audio" && mediaPreview.dataUrl ? (
                <div className="fd-gs-preview-audio">
                  <Music size={22} className="fd-accent" />
                  <audio src={mediaPreview.dataUrl} controls autoPlay style={{ width: "100%", height: 32 }} />
                </div>
              ) : mediaPreview?.kind === "text" && mediaPreview.textSnippet ? (
                <pre className="fd-gs-preview-code">{mediaPreview.textSnippet}</pre>
              ) : mediaPreview?.tooLarge ? (
                <span className="fd-muted" style={{ fontSize: 10.5, textAlign: "center" }}>
                  File is larger than the 20 MB inline limit.
                  <br />
                  Click Open to play in your system viewer.
                </span>
              ) : (
                <span className="fd-muted" style={{ fontSize: 10.5 }}>
                  Inline preview unavailable for this item type.
                </span>
              )}
            </div>
            {activePreviewEntry && (
              <div className="fd-gs-preview-foot">
                <button
                  type="button"
                  className="fd-ga-pill"
                  onClick={() => onCopyHistory(activePreviewEntry.item.id)}
                >
                  Copy
                </button>
                {activePreviewEntry.item.kind === "files" && activePreviewEntry.fp && (
                  <button
                    type="button"
                    className="fd-ga-pill"
                    onClick={() => void desktopBridge.openShelfPath(activePreviewEntry.fp!)}
                  >
                    <ExternalLink size={9} style={{ marginRight: 3 }} />
                    Open
                  </button>
                )}
                {activePreviewEntry.item.kind === "text" && activePreviewEntry.item.category === "url" && (
                  <button
                    type="button"
                    className="fd-ga-pill"
                    onClick={() => void desktopBridge.localOpenUrl(activePreviewEntry.item.text)}
                  >
                    <ExternalLink size={9} style={{ marginRight: 3 }} />
                    Open URL
                  </button>
                )}
                {activePreviewEntry.item.kind === "files" && activePreviewEntry.item.filePaths.length > 0 && (
                  <button
                    type="button"
                    className="fd-ga-pill active"
                    onClick={() => onBeamClipboardFile(activePreviewEntry.item)}
                  >
                    Send to Beam
                  </button>
                )}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
});
