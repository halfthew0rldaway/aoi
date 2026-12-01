import * as React from "react";
import {
  AlertTriangle,
  Archive,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  ExternalLink,
  LoaderCircle,
  RefreshCw,
  Search,
  Shield,
  ShieldAlert,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { EmptyState } from "@/components/ui/empty-state";
import { nexusApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import type {
  CurationRecommendation,
  KnowledgeCurationInventory,
  KnowledgeCurationQueueItem,
  KnowledgeCurationQueueResponse,
} from "@/types/nexus";

const RECOMMENDATION_OPTIONS: Array<{ id: string; label: string }> = [
  { id: "all", label: "All Recommendations" },
  { id: "REMOVE_CANDIDATE", label: "Permanent Removal Review" },
  { id: "QUARANTINE", label: "Quarantine" },
  { id: "MERGE", label: "Merge" },
  { id: "CONSOLIDATE", label: "Consolidate" },
  { id: "ARCHIVE", label: "Archive (Reversible)" },
  { id: "REFRESH", label: "Refresh" },
  { id: "VERIFY", label: "Verify" },
  { id: "PROTECT", label: "Protect" },
];

const OVERRIDE_ACTIONS: CurationRecommendation[] = [
  "RETAIN",
  "PROTECT",
  "ARCHIVE",
  "QUARANTINE",
  "VERIFY",
  "REFRESH",
  "MERGE",
  "REMOVE_CANDIDATE",
];

function recommendationTone(rec: CurationRecommendation): string {
  switch (rec) {
    case "REMOVE_CANDIDATE":
      return "border-red-500/40 bg-red-500/15 text-red-300";
    case "QUARANTINE":
      return "border-amber-500/40 bg-amber-500/15 text-amber-300";
    case "ARCHIVE":
      return "border-orange-500/35 bg-orange-500/10 text-orange-300";
    case "MERGE":
    case "CONSOLIDATE":
      return "border-sky-500/35 bg-sky-500/10 text-sky-300";
    case "PROTECT":
      return "border-emerald-500/40 bg-emerald-500/15 text-emerald-300";
    case "REFRESH":
    case "VERIFY":
      return "border-violet-500/35 bg-violet-500/10 text-violet-300";
    default:
      return "border-[var(--border-default)] bg-[var(--surface-2)] text-[var(--text-secondary)]";
  }
}

export interface KnowledgeReviewPanelProps {
  onPendingCountChange?: (count: number) => void;
}

export function KnowledgeReviewPanel({ onPendingCountChange }: KnowledgeReviewPanelProps) {
  const [inventory, setInventory] = React.useState<KnowledgeCurationInventory | null>(null);
  const [queueData, setQueueData] = React.useState<KnowledgeCurationQueueResponse | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [runningEval, setRunningEval] = React.useState(false);
  const [actionBusyId, setActionBusyId] = React.useState<number | null>(null);
  const [bulkBusy, setBulkBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [statusBanner, setStatusBanner] = React.useState<string | null>(null);

  // Filters
  const [categoryFilter, setCategoryFilter] = React.useState("all");
  const [recFilter, setRecFilter] = React.useState("all");
  const [freshnessFilter, setFreshnessFilter] = React.useState("all");
  const [statusFilter, setStatusFilter] = React.useState("pending");
  const [sortBy, setSortBy] = React.useState("priority");
  const [searchQuery, setSearchQuery] = React.useState("");

  // Selection & expansion
  const [selectedIds, setSelectedIds] = React.useState<Set<number>>(new Set());
  const [expandedIds, setExpandedIds] = React.useState<Set<number>>(new Set());

  // Irreversible permanent removal confirmation dialog state
  const [confirmModal, setConfirmModal] = React.useState<{
    mode: "single" | "bulk";
    items: KnowledgeCurationQueueItem[];
    overrideAction?: CurationRecommendation;
  } | null>(null);

  const loadData = React.useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [inv, q] = await Promise.all([
        nexusApi.getKnowledgeCurationInventory(),
        nexusApi.getKnowledgeCurationQueue({
          category: categoryFilter,
          recommendation: recFilter,
          decision_status: statusFilter,
          freshness: freshnessFilter,
          q: searchQuery.trim() || undefined,
          sort: sortBy,
          limit: 50,
        }),
      ]);
      setInventory(inv);
      setQueueData(q);
      onPendingCountChange?.(q.pending_total);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load knowledge review queue");
    } finally {
      setLoading(false);
    }
  }, [categoryFilter, recFilter, statusFilter, freshnessFilter, searchQuery, sortBy, onPendingCountChange]);

  React.useEffect(() => {
    void loadData();
  }, [loadData]);

  const handleRunCuration = async (dryRun: boolean) => {
    setRunningEval(true);
    setError(null);
    setStatusBanner(null);
    try {
      const res = await nexusApi.runKnowledgeCuration({
        mode: "on_demand",
        dry_run: dryRun,
        use_stage_b: true,
        use_llm: false,
        force_reevaluate: dryRun,
      });
      setStatusBanner(res.summary);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Curation evaluation failed");
    } finally {
      setRunningEval(false);
    }
  };

  const executeSingleDecision = async (
    item: KnowledgeCurationQueueItem,
    decision: "approve" | "reject" | "defer" | "change_action" | "request_verification",
    overrideAction?: CurationRecommendation,
    confirmPermanent = false,
  ) => {
    const isPermanent =
      (decision === "approve" && item.recommendation === "REMOVE_CANDIDATE") ||
      (decision === "change_action" && overrideAction === "REMOVE_CANDIDATE");

    if (isPermanent && !confirmPermanent) {
      setConfirmModal({ mode: "single", items: [item], overrideAction });
      return;
    }

    setActionBusyId(item.queue_id);
    setError(null);
    setStatusBanner(null);
    try {
      await nexusApi.decideKnowledgeCurationItem(item.queue_id, {
        decision,
        override_action: overrideAction,
        confirm_permanent_removal: confirmPermanent,
      });
      setSelectedIds((prev) => {
        const next = new Set(prev);
        next.delete(item.queue_id);
        return next;
      });
      setStatusBanner(
        isPermanent
          ? `Permanently removed node #${item.node_id} across active stores (tombstone recorded).`
          : `Updated review item #${item.queue_id} (${decision}${overrideAction ? ` → ${overrideAction}` : ""}).`,
      );
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to apply review decision");
    } finally {
      setActionBusyId(null);
    }
  };

  const executeBulkDecision = async (
    decision: "approve" | "reject" | "defer" | "change_action",
    overrideAction?: CurationRecommendation,
    confirmPermanent = false,
  ) => {
    const items = (queueData?.items ?? []).filter((i) => selectedIds.has(i.queue_id));
    if (items.length === 0) return;

    const includesPermanent =
      (decision === "approve" && items.some((i) => i.recommendation === "REMOVE_CANDIDATE")) ||
      (decision === "change_action" && overrideAction === "REMOVE_CANDIDATE");

    if (includesPermanent && !confirmPermanent) {
      setConfirmModal({ mode: "bulk", items, overrideAction });
      return;
    }

    setBulkBusy(true);
    setError(null);
    setStatusBanner(null);
    try {
      const res = await nexusApi.bulkDecideKnowledgeCuration({
        queue_ids: items.map((i) => i.queue_id),
        decision,
        override_action: overrideAction,
        confirm_permanent_removal: confirmPermanent,
      });
      setSelectedIds(new Set());
      setStatusBanner(
        `Bulk action complete: ${res.succeeded}/${res.processed} succeeded${res.failed > 0 ? `, ${res.failed} failed` : ""}.`,
      );
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Bulk decision failed");
    } finally {
      setBulkBusy(false);
    }
  };

  const handleConfirmPermanent = async () => {
    if (!confirmModal) return;
    const modal = confirmModal;
    setConfirmModal(null);
    if (modal.mode === "single" && modal.items[0]) {
      await executeSingleDecision(
        modal.items[0],
        modal.overrideAction ? "change_action" : "approve",
        modal.overrideAction,
        true,
      );
    } else {
      await executeBulkDecision(
        modal.overrideAction ? "change_action" : "approve",
        modal.overrideAction,
        true,
      );
    }
  };

  const items = queueData?.items ?? [];
  const categories = Object.keys(inventory?.canonical_nodes.by_category ?? {}).sort();

  const toggleSelect = (qid: number) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(qid)) next.delete(qid);
      else next.add(qid);
      return next;
    });
  };

  const toggleExpand = (qid: number) => {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(qid)) next.delete(qid);
      else next.add(qid);
      return next;
    });
  };

  const toggleSelectAllVisible = () => {
    if (items.length > 0 && items.every((i) => selectedIds.has(i.queue_id))) {
      setSelectedIds(new Set());
    } else {
      setSelectedIds(new Set(items.map((i) => i.queue_id)));
    }
  };

  return (
    <div className="space-y-4">
      {/* Accurate Inventory Summary Strip */}
      <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)]/70 p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 className="text-sm font-semibold text-[var(--text-primary)]">
              Knowledge Curation &amp; Human-Approved Removal
            </h3>
            <p className="text-xs text-[var(--text-muted)]">
              Automated Stage A + Stage B verification prepares recommendations. Permanent removal always requires explicit approval.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => void handleRunCuration(true)}
              disabled={runningEval}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--border-default)] bg-[var(--surface-2)] px-3 text-xs font-medium text-[var(--text-primary)] hover:border-[var(--accent-signal)] disabled:opacity-50"
            >
              {runningEval ? <LoaderCircle className="size-3.5 animate-spin" /> : <Sparkles className="size-3.5 text-[var(--accent-soft)]" />}
              <span>Dry-Run Audit</span>
            </button>
            <button
              type="button"
              onClick={() => void handleRunCuration(false)}
              disabled={runningEval}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--accent-signal)]/50 bg-[var(--accent-signal)]/15 px-3 text-xs font-medium text-[var(--text-primary)] hover:bg-[var(--accent-signal)]/25 disabled:opacity-50"
            >
              <RefreshCw className={cn("size-3.5", runningEval && "animate-spin")} />
              <span>Evaluate &amp; Queue</span>
            </button>
          </div>
        </div>

        {inventory && (
          <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-6">
            <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-2.5">
              <div className="text-[10px] uppercase tracking-wider text-[var(--text-muted)]">Canonical Nodes</div>
              <div className="mt-0.5 font-mono-tabular text-base font-semibold text-[var(--text-primary)]">
                {inventory.canonical_nodes.total}
              </div>
              <div className="text-[10px] text-[var(--text-muted)]">
                {inventory.canonical_nodes.verified} verified · {inventory.canonical_nodes.archived} archived
              </div>
            </div>
            <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-2.5">
              <div className="text-[10px] uppercase tracking-wider text-[var(--text-muted)]">Articles / Raw</div>
              <div className="mt-0.5 font-mono-tabular text-base font-semibold text-[var(--text-primary)]">
                {inventory.unique_articles}
              </div>
              <div className="text-[10px] text-[var(--text-muted)]">
                {inventory.raw_feed_items_scanned} raw scanned
              </div>
            </div>
            <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-2.5">
              <div className="text-[10px] uppercase tracking-wider text-[var(--text-muted)]">Vector Indexed</div>
              <div className="mt-0.5 font-mono-tabular text-base font-semibold text-[var(--text-primary)]">
                {inventory.indexing.vector_indexed} / {inventory.indexing.vector_index_eligible}
              </div>
              <div className="text-[10px] text-[var(--text-muted)]">
                eligible ({inventory.indexing.vector_unindexed} unindexed)
              </div>
            </div>
            <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-2.5">
              <div className="text-[10px] uppercase tracking-wider text-[var(--text-muted)]">Protected / Dupes</div>
              <div className="mt-0.5 font-mono-tabular text-base font-semibold text-[var(--text-primary)]">
                {inventory.canonical_nodes.protected} / {inventory.canonical_nodes.duplicate_title_groups}
              </div>
              <div className="text-[10px] text-[var(--text-muted)]">
                {inventory.canonical_nodes.expired} TTL expired
              </div>
            </div>
            <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-2.5">
              <div className="text-[10px] uppercase tracking-wider text-[var(--text-muted)]">Pending Review</div>
              <div className="mt-0.5 font-mono-tabular text-base font-semibold text-amber-300">
                {inventory.review_queue.pending_total}
              </div>
              <div className="text-[10px] text-red-300/90">
                {inventory.review_queue.pending_removal_candidates} removal candidates
              </div>
            </div>
            <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-2.5">
              <div className="text-[10px] uppercase tracking-wider text-[var(--text-muted)]">Tombstones</div>
              <div className="mt-0.5 font-mono-tabular text-base font-semibold text-[var(--text-primary)]">
                {inventory.tombstones.total}
              </div>
              <div className="text-[10px] text-[var(--text-muted)]">
                {inventory.tombstones.partial_reconciliation > 0
                  ? `${inventory.tombstones.partial_reconciliation} need retry`
                  : "All reconciled"}
              </div>
            </div>
          </div>
        )}
      </div>

      {statusBanner && (
        <div className="flex items-center justify-between gap-2 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-200">
          <span>{statusBanner}</span>
          <button type="button" onClick={() => setStatusBanner(null)} aria-label="Dismiss status">
            <X className="size-3.5" />
          </button>
        </div>
      )}

      {error && (
        <div className="flex items-center justify-between gap-2 rounded-lg border border-red-500/35 bg-red-500/10 px-3 py-2 text-xs text-red-200">
          <span>{error}</span>
          <button type="button" onClick={() => setError(null)} aria-label="Dismiss error">
            <X className="size-3.5" />
          </button>
        </div>
      )}

      {/* Filter & Bulk Toolbar */}
      <div className="space-y-2.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)]/60 p-3">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative min-w-[180px] flex-1">
            <Search className="pointer-events-none absolute left-2.5 top-2.5 size-3.5 text-[var(--text-muted)]" />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search title, summary, or reason..."
              aria-label="Search review queue"
              className="h-8 w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] pl-8 pr-3 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-signal)] focus:outline-none"
            />
          </div>

          <select
            value={recFilter}
            onChange={(e) => setRecFilter(e.target.value)}
            aria-label="Filter by recommendation"
            className="h-8 rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-2 text-xs text-[var(--text-primary)]"
          >
            {RECOMMENDATION_OPTIONS.map((opt) => (
              <option key={opt.id} value={opt.id}>
                {opt.label}
              </option>
            ))}
          </select>

          <select
            value={categoryFilter}
            onChange={(e) => setCategoryFilter(e.target.value)}
            aria-label="Filter by category"
            className="h-8 rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-2 text-xs text-[var(--text-primary)]"
          >
            <option value="all">All Categories</option>
            {categories.map((cat) => (
              <option key={cat} value={cat}>
                {cat}
              </option>
            ))}
          </select>

          <select
            value={freshnessFilter}
            onChange={(e) => setFreshnessFilter(e.target.value)}
            aria-label="Filter by freshness"
            className="h-8 rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-2 text-xs text-[var(--text-primary)]"
          >
            <option value="all">All Freshness</option>
            <option value="expired">Expired TTL</option>
            <option value="fresh">Fresh</option>
          </select>

          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            aria-label="Filter by status"
            className="h-8 rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-2 text-xs text-[var(--text-primary)]"
          >
            <option value="pending">Pending</option>
            <option value="deferred">Deferred</option>
            <option value="executed">Executed</option>
            <option value="rejected">Rejected</option>
            <option value="stale">Stale</option>
            <option value="all">All Statuses</option>
          </select>

          <select
            value={sortBy}
            onChange={(e) => setSortBy(e.target.value)}
            aria-label="Sort review queue"
            className="h-8 rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-2 text-xs text-[var(--text-primary)]"
          >
            <option value="priority">Sort: Priority</option>
            <option value="oldest">Sort: Oldest</option>
            <option value="newest">Sort: Newest</option>
            <option value="category">Sort: Category</option>
          </select>
        </div>

        {/* Bulk selection bar */}
        {items.length > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-subtle)] pt-2">
            <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-[var(--text-secondary)]">
              <input
                type="checkbox"
                checked={items.length > 0 && items.every((i) => selectedIds.has(i.queue_id))}
                onChange={toggleSelectAllVisible}
                className="rounded border-[var(--border-default)]"
              />
              <span>
                {selectedIds.size > 0 ? `${selectedIds.size} selected` : `Select all visible (${items.length})`}
              </span>
            </label>

            {selectedIds.size > 0 && (
              <div className="flex flex-wrap items-center gap-1.5">
                <button
                  type="button"
                  disabled={bulkBusy}
                  onClick={() => void executeBulkDecision("approve")}
                  className="inline-flex h-7 items-center gap-1 rounded-md border border-emerald-500/40 bg-emerald-500/15 px-2.5 text-[11px] font-medium text-emerald-200 hover:bg-emerald-500/25 disabled:opacity-50"
                >
                  <Check className="size-3" />
                  <span>Approve Selected</span>
                </button>
                <button
                  type="button"
                  disabled={bulkBusy}
                  onClick={() => void executeBulkDecision("change_action", "ARCHIVE")}
                  className="inline-flex h-7 items-center gap-1 rounded-md border border-orange-500/35 bg-orange-500/10 px-2.5 text-[11px] font-medium text-orange-200 hover:bg-orange-500/20 disabled:opacity-50"
                >
                  <Archive className="size-3" />
                  <span>Archive Selected (Reversible)</span>
                </button>
                <button
                  type="button"
                  disabled={bulkBusy}
                  onClick={() => void executeBulkDecision("change_action", "PROTECT")}
                  className="inline-flex h-7 items-center gap-1 rounded-md border border-sky-500/35 bg-sky-500/10 px-2.5 text-[11px] font-medium text-sky-200 hover:bg-sky-500/20 disabled:opacity-50"
                >
                  <Shield className="size-3" />
                  <span>Protect</span>
                </button>
                <button
                  type="button"
                  disabled={bulkBusy}
                  onClick={() => void executeBulkDecision("reject")}
                  className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 text-[11px] font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] disabled:opacity-50"
                >
                  <X className="size-3" />
                  <span>Reject / Retain</span>
                </button>
              </div>
            )}
          </div>
        )}
      </div>

      {/* Candidate List */}
      {loading ? (
        <div className="flex items-center justify-center gap-2 py-12 text-xs text-[var(--text-muted)]">
          <LoaderCircle className="size-4 animate-spin" />
          <span>Loading knowledge review queue...</span>
        </div>
      ) : items.length === 0 ? (
        <EmptyState
          title="No review candidates match this filter"
          description="Run 'Evaluate & Queue' to scan active knowledge nodes and populate human-reviewed lifecycle recommendations."
          icon={<CheckCircle2 className="size-5 text-emerald-400" />}
        />
      ) : (
        <div className="space-y-2">
          {items.map((item) => {
            const expanded = expandedIds.has(item.queue_id);
            const busy = actionBusyId === item.queue_id;
            const stageBVerified = Boolean((item.stage_b as Record<string, unknown>)?.verified);
            const stageBDisagreed = Boolean((item.stage_b as Record<string, unknown>)?.disagreed);

            return (
              <div
                key={item.queue_id}
                className={cn(
                  "rounded-xl border bg-[var(--surface-1)]/75 transition-colors",
                  item.is_irreversible
                    ? "border-red-500/35"
                    : "border-[var(--border-subtle)]",
                )}
              >
                <div className="flex flex-wrap items-start gap-3 p-3.5">
                  <input
                    type="checkbox"
                    checked={selectedIds.has(item.queue_id)}
                    onChange={() => toggleSelect(item.queue_id)}
                    aria-label={`Select node #${item.node_id}`}
                    className="mt-1 rounded border-[var(--border-default)]"
                  />

                  <div className="min-w-0 flex-1 space-y-1.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span
                        className={cn(
                          "inline-flex items-center gap-1 rounded border px-1.5 py-0.5 font-mono-tabular text-[10px] font-semibold",
                          recommendationTone(item.recommendation),
                        )}
                      >
                        {item.is_irreversible ? <Trash2 className="size-2.5" /> : null}
                        {item.recommendation}
                      </span>
                      {item.is_irreversible ? (
                        <Badge variant="danger" className="text-[10px]">
                          Irreversible
                        </Badge>
                      ) : item.recommendation === "ARCHIVE" ? (
                        <Badge variant="warning" className="text-[10px]">
                          Reversible
                        </Badge>
                      ) : null}
                      <Badge variant="neutral" className="text-[10px]">
                        #{item.node_id} · {item.category}
                      </Badge>
                      <Badge variant="neutral" className="text-[10px]">
                        {item.age_days}d old · {item.freshness}
                      </Badge>
                      {stageBVerified && (
                        <Badge
                          variant={stageBDisagreed ? "warning" : "success"}
                          className="text-[10px]"
                        >
                          {stageBDisagreed ? "Stage A/B Disagreed" : "Hybrid Verified"}
                        </Badge>
                      )}
                    </div>

                    <button
                      type="button"
                      onClick={() => toggleExpand(item.queue_id)}
                      className="flex items-start gap-1.5 text-left text-xs font-medium text-[var(--text-primary)] hover:text-[var(--accent-soft)]"
                    >
                      {expanded ? (
                        <ChevronDown className="mt-0.5 size-3.5 shrink-0 text-[var(--text-muted)]" />
                      ) : (
                        <ChevronRight className="mt-0.5 size-3.5 shrink-0 text-[var(--text-muted)]" />
                      )}
                      <span className="line-clamp-2">{item.title}</span>
                    </button>

                    <p className="text-[11px] text-[var(--text-secondary)]">{item.reason}</p>

                    {item.superseding_node && (
                      <div className="text-[11px] text-sky-300/90">
                        Superseding canonical record: #{item.superseding_node.id} — {item.superseding_node.title}
                      </div>
                    )}
                  </div>

                  {/* Per-item action buttons */}
                  <div className="flex flex-wrap items-center gap-1.5">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void executeSingleDecision(item, "approve")}
                      className={cn(
                        "inline-flex h-7 items-center gap-1 rounded-md border px-2.5 text-[11px] font-medium disabled:opacity-50",
                        item.is_irreversible
                          ? "border-red-500/45 bg-red-500/15 text-red-200 hover:bg-red-500/25"
                          : "border-emerald-500/40 bg-emerald-500/15 text-emerald-200 hover:bg-emerald-500/25",
                      )}
                    >
                      {item.is_irreversible ? <Trash2 className="size-3" /> : <Check className="size-3" />}
                      <span>{item.is_irreversible ? "Approve Removal" : "Approve"}</span>
                    </button>

                    {item.recommendation !== "ARCHIVE" && (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void executeSingleDecision(item, "change_action", "ARCHIVE")}
                        className="inline-flex h-7 items-center gap-1 rounded-md border border-orange-500/35 bg-orange-500/10 px-2 text-[11px] text-orange-200 hover:bg-orange-500/20 disabled:opacity-50"
                        title="Archive instead (reversible)"
                      >
                        <Archive className="size-3" />
                        <span>Archive</span>
                      </button>
                    )}

                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void executeSingleDecision(item, "change_action", "PROTECT")}
                      className="inline-flex h-7 items-center gap-1 rounded-md border border-sky-500/35 bg-sky-500/10 px-2 text-[11px] text-sky-200 hover:bg-sky-500/20 disabled:opacity-50"
                    >
                      <Shield className="size-3" />
                      <span>Protect</span>
                    </button>

                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void executeSingleDecision(item, "reject")}
                      className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--border-default)] bg-[var(--surface-2)] px-2 text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] disabled:opacity-50"
                    >
                      <span>Retain</span>
                    </button>

                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void executeSingleDecision(item, "request_verification")}
                      className="inline-flex h-7 items-center gap-1 rounded-md border border-violet-500/35 bg-violet-500/10 px-2 text-[11px] text-violet-200 hover:bg-violet-500/20 disabled:opacity-50"
                      title="Run Stage B semantic + LLM verification"
                    >
                      <ShieldAlert className="size-3" />
                      <span>Re-Verify</span>
                    </button>

                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void executeSingleDecision(item, "defer")}
                      className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--border-subtle)] px-2 text-[11px] text-[var(--text-muted)] hover:text-[var(--text-primary)] disabled:opacity-50"
                    >
                      <Clock className="size-3" />
                      <span>Defer</span>
                    </button>
                  </div>
                </div>

                {/* Expandable Evidence & Provenance Details */}
                {expanded && (
                  <div className="space-y-3 border-t border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-3.5 text-xs">
                    <div>
                      <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                        Content Preview
                      </div>
                      <p className="mt-1 text-[var(--text-secondary)]">{item.content_preview || "No summary stored."}</p>
                    </div>

                    <div className="grid gap-3 md:grid-cols-2">
                      <div>
                        <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                          Supporting Evidence (Stage A + Stage B)
                        </div>
                        <ul className="mt-1 list-disc space-y-1 pl-4 text-[11px] text-[var(--text-secondary)]">
                          {item.evidence.length > 0 ? (
                            item.evidence.map((ev, idx) => <li key={idx}>{ev}</li>)
                          ) : (
                            <li>No additional evidence lines recorded.</li>
                          )}
                        </ul>
                      </div>

                      <div className="space-y-2">
                        <div>
                          <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                            Impact &amp; Usage Telemetry
                          </div>
                          <p className="mt-1 text-[11px] text-[var(--text-secondary)]">{item.estimated_impact}</p>
                          <div className="mt-1 font-mono-tabular text-[11px] text-[var(--text-muted)]">
                            Usage: {Object.keys(item.usage_history).length > 0
                              ? Object.entries(item.usage_history)
                                  .map(([k, v]) => `${k}=${v}`)
                                  .join(" · ")
                              : "No recorded retrieval/application events yet"}
                          </div>
                        </div>

                        {item.sources.length > 0 && (
                          <div>
                            <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                              Source Provenance
                            </div>
                            <div className="mt-1 flex flex-wrap gap-1.5">
                              {item.sources.map((src, idx) => (
                                <a
                                  key={idx}
                                  href={src.url}
                                  target="_blank"
                                  rel="noreferrer"
                                  className="inline-flex items-center gap-1 rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2 py-0.5 text-[10px] text-[var(--accent-soft)] hover:underline"
                                >
                                  <span>{src.domain || "source"}</span>
                                  <ExternalLink className="size-2.5" />
                                </a>
                              ))}
                            </div>
                          </div>
                        )}

                        <div className="flex items-center gap-2 pt-1">
                          <span className="text-[10px] uppercase tracking-wider text-[var(--text-muted)]">
                            Change Action:
                          </span>
                          <select
                            defaultValue=""
                            onChange={(e) => {
                              const val = e.target.value as CurationRecommendation | "";
                              if (val) {
                                void executeSingleDecision(item, "change_action", val);
                                e.target.value = "";
                              }
                            }}
                            className="h-7 rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-2 text-[11px] text-[var(--text-primary)]"
                          >
                            <option value="">Override action...</option>
                            {OVERRIDE_ACTIONS.map((act) => (
                              <option key={act} value={act}>
                                {act}
                              </option>
                            ))}
                          </select>
                        </div>
                      </div>
                    </div>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* Irreversible Permanent Removal Confirmation Dialog */}
      {confirmModal && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Confirm permanent knowledge removal"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm"
        >
          <div className="w-full max-w-lg rounded-xl border border-red-500/45 bg-[var(--surface-1)] p-5 shadow-2xl">
            <div className="flex items-start gap-3">
              <AlertTriangle className="mt-0.5 size-5 shrink-0 text-red-400" />
              <div className="space-y-1">
                <h4 className="text-sm font-semibold text-red-200">
                  Confirm Irreversible Permanent Removal ({confirmModal.items.length} node
                  {confirmModal.items.length === 1 ? "" : "s"})
                </h4>
                <p className="text-xs text-[var(--text-secondary)]">
                  This permanently removes the selected knowledge from active SQLite, FTS5, Qdrant vector memory, and derived references, and records a hash-only tombstone to prevent silent re-ingestion. Existing historical backups/logs are not rewritten.
                </p>
              </div>
            </div>

            <div className="mt-3 max-h-48 space-y-1.5 overflow-y-auto rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-2.5 text-xs">
              {confirmModal.items.map((it) => (
                <div key={it.queue_id} className="flex items-center justify-between gap-2">
                  <span className="truncate text-[var(--text-primary)]">
                    #{it.node_id} — {it.title}
                  </span>
                  <span className="shrink-0 font-mono-tabular text-[10px] text-[var(--text-muted)]">
                    {it.category}
                  </span>
                </div>
              ))}
            </div>

            <div className="mt-4 flex items-center justify-end gap-2">
              <button
                type="button"
                onClick={() => setConfirmModal(null)}
                className="h-8 rounded-lg border border-[var(--border-default)] bg-[var(--surface-2)] px-3 text-xs font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => void handleConfirmPermanent()}
                className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-red-500/60 bg-red-600/80 px-3 text-xs font-semibold text-white hover:bg-red-600"
              >
                <Trash2 className="size-3.5" />
                <span>Permanently Remove</span>
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
