import * as React from "react";
import { Check, Pin, Search, Star, Trash2, Upload, X } from "lucide-react";
import { desktopBridge } from "../lib/bridge";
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

export function GlanceShelfView({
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
  const [previews, setPreviews] = React.useState<Record<string, { sizeBytes: number; dataUrl: string | null }>>({});
  const requestedPathsRef = React.useRef<Set<string>>(new Set());
  const beamInputRef = React.useRef<HTMLInputElement | null>(null);

  // Lazy-fetch real local image thumbnails & file sizes strictly for copied files
  React.useEffect(() => {
    let alive = true;
    for (const item of clipboardItems.slice(0, 12)) {
      if (item.kind !== "files" || !item.filePaths?.[0]) continue;
      const p = item.filePaths[0];
      if (requestedPathsRef.current.has(p)) continue;
      requestedPathsRef.current.add(p);
      void desktopBridge.getLocalFilePreview(p).then((res) => {
        if (!alive || !res) return;
        setPreviews((prev) => ({ ...prev, [p]: res }));
      });
    }
    return () => {
      alive = false;
    };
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
      });
      return { item: c, fp, name: nameOrPreview, meta };
    });
  }, [clipboardItems]);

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
        setBeamDragOver(false);
        onDropFiles(e);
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
              ? "Release to Beam"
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
                  className={`fd-gs-tile ${item.pinned ? "pinned" : ""}`}
                  onClick={() => onCopyHistory(item.id)}
                  title={item.kind === "files" ? item.filePaths.join("\n") : item.text}
                >
                  <div
                    className="fd-gs-tile-art"
                    style={imgUrl ? undefined : { background: meta.bg, color: meta.fg }}
                  >
                    {imgUrl ? (
                      <img src={imgUrl} alt={name} className="fd-gs-tile-img" />
                    ) : (
                      <span className="fd-gs-tile-badge">{meta.badge}</span>
                    )}
                    <div className="fd-gs-tile-actions" onClick={(e) => e.stopPropagation()}>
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
                        onClick={() => void desktopBridge.removeClipboardItem(item.id).then(setClipboardItems)}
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
                      {meta.subLabel}
                      {sizeStr ? ` · ${sizeStr}` : ""}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
