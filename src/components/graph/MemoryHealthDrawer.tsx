import * as React from "react";
import { Archive, Check, Pause, Play, RefreshCw, RotateCcw, Shield, Trash2 } from "lucide-react";

import { nexusApi } from "@/lib/api";

interface MemoryHealthDrawerProps {
  onMutated?: () => void | Promise<void>;
}

export function MemoryHealthDrawer({ onMutated }: MemoryHealthDrawerProps) {
  const [data, setData] = React.useState<Awaited<ReturnType<typeof nexusApi.fetchLifecycleOverview>> | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [busy, setBusy] = React.useState(false);
  const [statusMsg, setStatusMsg] = React.useState("");

  const load = React.useCallback(async () => {
    setLoading(true);
    try {
      const res = await nexusApi.fetchLifecycleOverview();
      setData(res);
    } catch {
      setStatusMsg("Unable to load memory health overview.");
    } finally {
      setLoading(false);
    }
  }, []);

  React.useEffect(() => {
    void load();
  }, [load]);

  const handleRunAudit = async () => {
    setBusy(true);
    setStatusMsg("");
    try {
      const res = await nexusApi.runLifecycleAudit(40);
      setStatusMsg(
        `Audited ${res.assessed} · Review +${res.queued_for_review} · Quarantined +${res.quarantined} · Purged ${res.purged}`,
      );
      await load();
      await onMutated?.();
    } catch {
      setStatusMsg("Lifecycle audit failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleAction = async (
    itemType: string,
    itemId: string,
    action: "protect" | "mark_historical" | "approve_delete" | "reject_keep" | "restore",
  ) => {
    setBusy(true);
    try {
      await nexusApi.applyLifecycleAction(itemType, itemId, action);
      await load();
      await onMutated?.();
    } finally {
      setBusy(false);
    }
  };

  const handleTogglePause = async () => {
    if (!data) return;
    setBusy(true);
    try {
      await nexusApi.updateLifecycleConfig({
        auto_purge_paused: !data.config.auto_purge_paused,
      });
      await load();
    } finally {
      setBusy(false);
    }
  };

  return (
    <section
      aria-label="Knowledge Lifecycle and Memory Health"
      className="border-b border-[var(--border-subtle)] bg-[var(--surface-1)]/95 px-4 py-3 text-xs"
    >
      <div className="mx-auto flex w-full max-w-[1760px] flex-col gap-3 lg:px-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2 font-mono text-[11px] text-[var(--text-secondary)]">
            {loading && !data ? (
              <span>Loading memory lifecycle…</span>
            ) : data ? (
              <>
                <span className="rounded border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2 py-0.5 text-[var(--text-primary)]">
                  Active: {data.counts.active_knowledge}
                </span>
                <span className="rounded border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2 py-0.5">
                  Archived: {data.counts.archived_knowledge}
                </span>
                <span className="rounded border border-[#fbbf24]/30 bg-[#fbbf24]/10 px-2 py-0.5 text-[#fbbf24]">
                  Review: {data.counts.pending_review}
                </span>
                <span className="rounded border border-[#fb7185]/30 bg-[#fb7185]/10 px-2 py-0.5 text-[#fb7185]">
                  Quarantined: {data.counts.quarantined}
                </span>
                <span className="rounded border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2 py-0.5">
                  Cleaned: {data.counts.automatically_cleaned} ({Math.round(data.counts.estimated_bytes_reclaimed / 1024)} KB)
                </span>
              </>
            ) : null}
          </div>

          <div className="flex items-center gap-2">
            {data && (
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleTogglePause()}
                className="inline-flex h-7 items-center gap-1 rounded border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2 text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] disabled:opacity-50"
              >
                {data.config.auto_purge_paused ? <Play className="size-3" /> : <Pause className="size-3" />}
                <span>{data.config.auto_purge_paused ? "Resume Auto-Clean" : "Pause Auto-Clean"}</span>
              </button>
            )}
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleRunAudit()}
              className="inline-flex h-7 items-center gap-1 rounded border border-[var(--accent-signal)]/45 bg-[var(--accent-muted)] px-2.5 text-[11px] font-medium text-[var(--text-primary)] disabled:opacity-50"
            >
              <RefreshCw className="size-3" />
              <span>Run Lifecycle Audit</span>
            </button>
          </div>
        </div>

        {statusMsg && <p className="font-mono text-[11px] text-[#60a5fa]">{statusMsg}</p>}

        {data && (data.pending_reviews.length > 0 || data.quarantined_items.length > 0) && (
          <div className="grid gap-2 md:grid-cols-2">
            {data.pending_reviews.slice(0, 4).map((item) => (
              <div
                key={item.item_key}
                className="flex items-center justify-between gap-2 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2.5 py-2"
              >
                <div className="min-w-0">
                  <div className="truncate font-medium text-[var(--text-primary)]">{item.title_preview}</div>
                  <div className="truncate font-mono text-[10px] text-[var(--text-muted)]">
                    L{item.level} · score {item.retention_score} · {item.reason}
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-1">
                  <button
                    type="button"
                    disabled={busy}
                    title="Protect permanently"
                    onClick={() => void handleAction(item.item_type, item.item_id, "protect")}
                    className="rounded border border-[var(--border-subtle)] p-1 text-[#60a5fa] hover:bg-[var(--surface-2)]"
                  >
                    <Shield className="size-3.5" />
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    title="Mark historical"
                    onClick={() => void handleAction(item.item_type, item.item_id, "mark_historical")}
                    className="rounded border border-[var(--border-subtle)] p-1 text-[#fbbf24] hover:bg-[var(--surface-2)]"
                  >
                    <Archive className="size-3.5" />
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    title="Keep active"
                    onClick={() => void handleAction(item.item_type, item.item_id, "reject_keep")}
                    className="rounded border border-[var(--border-subtle)] p-1 text-[#2dd4bf] hover:bg-[var(--surface-2)]"
                  >
                    <Check className="size-3.5" />
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    title="Approve quarantine"
                    onClick={() => void handleAction(item.item_type, item.item_id, "approve_delete")}
                    className="rounded border border-[var(--border-subtle)] p-1 text-[#fb7185] hover:bg-[var(--surface-2)]"
                  >
                    <Trash2 className="size-3.5" />
                  </button>
                </div>
              </div>
            ))}

            {data.quarantined_items.slice(0, 4).map((q) => (
              <div
                key={q.item_key}
                className="flex items-center justify-between gap-2 rounded-md border border-[#fb7185]/25 bg-[var(--bg-base)] px-2.5 py-2"
              >
                <div className="min-w-0">
                  <div className="truncate font-medium text-[var(--text-primary)]">{q.title_preview}</div>
                  <div className="truncate font-mono text-[10px] text-[#fb7185]">
                    Quarantined · {q.reason}
                  </div>
                </div>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleAction(q.item_type, q.item_id, "restore")}
                  className="inline-flex shrink-0 items-center gap-1 rounded border border-[var(--border-default)] px-2 py-1 text-[11px] text-[var(--text-primary)] hover:bg-[var(--surface-2)]"
                >
                  <RotateCcw className="size-3" />
                  <span>Restore</span>
                </button>
              </div>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}
