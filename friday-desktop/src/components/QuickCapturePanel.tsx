import * as React from "react";
import { Check, CloudOff, Edit3, RefreshCw, Trash2, X } from "lucide-react";
import { desktopBridge } from "../lib/bridge";
import {
  buildAoiCaptureRequest,
  makeCaptureId,
  parseQuickCaptureInput,
  QUICK_CAPTURE_TYPES,
} from "../lib/quickCapture";
import type { QuickCaptureItem, QuickCaptureType } from "../types";

export interface QuickCapturePanelProps {
  onClose: () => void;
  onSyncStateChange?: (state: "idle" | "working" | "done" | "error") => void;
}

export function QuickCapturePanel({ onClose, onSyncStateChange }: QuickCapturePanelProps) {
  const [text, setText] = React.useState("");
  const [mode, setMode] = React.useState<"auto" | QuickCaptureType>("auto");
  const [project, setProject] = React.useState("");
  const [editingId, setEditingId] = React.useState<string | null>(null);
  const [pendingConfirm, setPendingConfirm] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [items, setItems] = React.useState<QuickCaptureItem[]>([]);
  const [feedback, setFeedback] = React.useState<string | null>(null);
  const inputRef = React.useRef<HTMLInputElement>(null);

  React.useEffect(() => {
    inputRef.current?.focus();
    let alive = true;
    void desktopBridge
      .listQuickCaptures()
      .then((list) => {
        if (alive) setItems(list);
      })
      .catch(() => {});
    let unlisten = () => {};
    void desktopBridge
      .listen<QuickCaptureItem[]>("quick-captures-updated", (list) => {
        if (alive) setItems(list);
      })
      .then((fn) => {
        unlisten = fn;
      });
    return () => {
      alive = false;
      unlisten();
    };
  }, []);

  const syncToAoi = React.useCallback(
    async (item: QuickCaptureItem) => {
      onSyncStateChange?.("working");
      const req = buildAoiCaptureRequest(item);
      try {
        const res = await desktopBridge.aoiPost<Record<string, unknown>>(req.endpoint, req.body);
        const remoteId =
          typeof res?.id === "string"
            ? res.id
            : typeof (res?.reminder as { id?: string } | undefined)?.id === "string"
              ? (res.reminder as { id: string }).id
              : typeof (res?.task as { id?: string } | undefined)?.id === "string"
                ? (res.task as { id: string }).id
                : null;
        const next = await desktopBridge.markQuickCaptureSync(item.id, true, remoteId, null);
        setItems(next);
        setFeedback(`Saved & synced (${item.captureType})`);
        onSyncStateChange?.("done");
      } catch (err) {
        const msg = err instanceof Error ? err.message : "AOI unreachable";
        const next = await desktopBridge.markQuickCaptureSync(item.id, false, null, msg);
        setItems(next);
        setFeedback("Saved locally — queued for retry");
        onSyncStateChange?.("error");
      }
    },
    [onSyncStateChange],
  );

  const handleSave = async (bypassConfirm = false) => {
    const raw = text.trim();
    if (!raw || busy) return;
    const parsed = parseQuickCaptureInput(raw, mode, project);
    if (parsed.ambiguousReason && !bypassConfirm) {
      setPendingConfirm(parsed.ambiguousReason);
      return;
    }
    setPendingConfirm(null);
    setBusy(true);
    try {
      const saved = editingId
        ? await desktopBridge.updateQuickCapture({
            id: editingId,
            captureType: parsed.captureType,
            text: parsed.cleanText,
            project: parsed.project,
            scheduledAt: parsed.scheduledAt,
          })
        : await desktopBridge.upsertQuickCapture({
            id: makeCaptureId(),
            captureType: parsed.captureType,
            text: parsed.cleanText,
            project: parsed.project,
            scheduledAt: parsed.scheduledAt,
          });
      setText("");
      setProject("");
      setEditingId(null);
      await syncToAoi(saved);
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "Save failed");
      onSyncStateChange?.("error");
    } finally {
      setBusy(false);
    }
  };

  const pendingItems = items.filter((i) => i.syncStatus !== "synced");

  return (
    <div
      className="fd-qc-panel fade-in"
      role="dialog"
      aria-label="Quick Capture"
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.stopPropagation();
          onClose();
        }
      }}
    >
      <div className="fd-qc-head">
        <span className="fd-metric-label">
          {editingId ? "EDIT CAPTURE" : "QUICK CAPTURE"}
          {pendingItems.length > 0 && (
            <span className="fd-qc-pending-pill">{pendingItems.length} queued</span>
          )}
        </span>
        <button type="button" className="fd-icon-btn" onClick={onClose} aria-label="Close Quick Capture">
          <X size={12} />
        </button>
      </div>

      <div className="fd-qc-types" role="tablist" aria-label="Capture type">
        <button
          type="button"
          className={`fd-qc-type-btn ${mode === "auto" ? "active" : ""}`}
          onClick={() => setMode("auto")}
        >
          Auto
        </button>
        {QUICK_CAPTURE_TYPES.map((t) => (
          <button
            key={t.id}
            type="button"
            className={`fd-qc-type-btn ${mode === t.id ? "active" : ""}`}
            onClick={() => setMode(t.id)}
          >
            {t.label}
          </button>
        ))}
      </div>

      <div className="fd-qc-form">
        <input
          ref={inputRef}
          className="fd-qc-input"
          value={text}
          onChange={(e) => {
            setText(e.target.value);
            if (pendingConfirm) setPendingConfirm(null);
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              void handleSave(false);
            }
          }}
          placeholder="Note, task, reminder, idea, or link… (Enter)"
          aria-label="Quick capture input"
        />
        <input
          className="fd-qc-proj"
          value={project}
          onChange={(e) => setProject(e.target.value)}
          placeholder="Project"
          aria-label="Optional project tag"
        />
        <button
          type="button"
          className="fd-pill-action active"
          disabled={busy || !text.trim()}
          onClick={() => void handleSave(false)}
        >
          {editingId ? "Update" : "Save"}
        </button>
      </div>

      {pendingConfirm && (
        <div className="fd-qc-confirm">
          <span className="fd-truncate">{pendingConfirm}</span>
          <div style={{ display: "inline-flex", gap: 4, flexShrink: 0 }}>
            <button type="button" className="fd-pill-action active" onClick={() => void handleSave(true)}>
              Save as draft
            </button>
            <button type="button" className="fd-pill-action" onClick={() => setPendingConfirm(null)}>
              Edit
            </button>
          </div>
        </div>
      )}

      {feedback && <div className="fd-qc-feedback">{feedback}</div>}

      <div className="fd-qc-list">
        {items.length === 0 ? (
          <p className="fd-hint" style={{ padding: "4px 0" }}>
            Captures sync to AOI (tasks, reminders, notes) and queue safely offline.
          </p>
        ) : (
          items.slice(0, 4).map((item) => (
            <div key={item.id} className="fd-qc-row">
              <span className={`fd-qc-status-dot ${item.syncStatus}`} title={item.lastError || item.syncStatus} />
              <span className="fd-qc-row-type">{item.captureType}</span>
              <span className="fd-truncate fd-qc-row-text" title={item.text}>
                {item.text}
                {item.project ? ` · ${item.project}` : ""}
              </span>
              {item.syncStatus === "synced" ? (
                <Check size={11} className="fd-ok" aria-label="Synced" />
              ) : (
                <button
                  type="button"
                  className="fd-icon-btn"
                  title={item.lastError ? `Retry (${item.lastError})` : "Retry sync"}
                  onClick={() => void syncToAoi(item)}
                >
                  {item.syncStatus === "failed" ? (
                    <RefreshCw size={10} style={{ color: "#d49b4f" }} />
                  ) : (
                    <CloudOff size={10} className="fd-muted" />
                  )}
                </button>
              )}
              <button
                type="button"
                className="fd-icon-btn"
                title="Edit"
                onClick={() => {
                  setEditingId(item.id);
                  setMode(item.captureType);
                  setText(item.text);
                  setProject(item.project);
                  inputRef.current?.focus();
                }}
              >
                <Edit3 size={10} />
              </button>
              <button
                type="button"
                className="fd-icon-btn"
                title="Delete"
                onClick={() => void desktopBridge.removeQuickCapture(item.id).then(setItems)}
              >
                <Trash2 size={10} />
              </button>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
