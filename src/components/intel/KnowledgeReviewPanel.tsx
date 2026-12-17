import * as React from "react";
import { AnimatePresence, motion } from "motion/react";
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
import { Button } from "@/components/ui/button";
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

function recommendationLabel(rec: CurationRecommendation): string {
  switch (rec) {
    case "REMOVE_CANDIDATE":
      return "Remove Candidate";
    case "ARCHIVE":
      return "Archive";
    case "QUARANTINE":
      return "Quarantine";
    case "MERGE":
      return "Merge";
    case "CONSOLIDATE":
      return "Consolidate";
    case "REFRESH":
      return "Refresh";
    case "VERIFY":
      return "Verify";
    case "PROTECT":
      return "Protect";
    default:
      return "Retain";
  }
}

function recommendationTone(rec: CurationRecommendation): string {
  switch (rec) {
    case "REMOVE_CANDIDATE":
      return "border-red-500/40 bg-red-500/12 text-red-300";
    case "QUARANTINE":
      return "border-amber-500/35 bg-amber-500/12 text-amber-200";
    case "ARCHIVE":
      return "border-amber-500/30 bg-amber-500/8 text-amber-200/90";
    case "MERGE":
    case "CONSOLIDATE":
      return "border-[var(--accent-signal)]/35 bg-[var(--accent-muted)] text-[var(--accent-soft)]";
    case "PROTECT":
      return "border-emerald-500/35 bg-emerald-500/12 text-emerald-300";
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

  React.useEffect(() => {
    if (!confirmModal) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setConfirmModal(null);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [confirmModal]);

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
    const selectedItems = (queueData?.items ?? []).filter((i) => selectedIds.has(i.queue_id));
    if (selectedItems.length === 0) return;

    const includesPermanent =
      (decision === "approve" && selectedItems.some((i) => i.recommendation === "REMOVE_CANDIDATE")) ||
      (decision === "change_action" && overrideAction === "REMOVE_CANDIDATE");

    if (includesPermanent && !confirmPermanent) {
      setConfirmModal({ mode: "bulk", items: selectedItems, overrideAction });
      return;
    }

    setBulkBusy(true);
    setError(null);
    setStatusBanner(null);
    try {
      const res = await nexusApi.bulkDecideKnowledgeCuration({
        queue_ids: selectedItems.map((i) => i.queue_id),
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
  const selectedItems = items.filter((i) => selectedIds.has(i.queue_id));
  const selectedPermanentCount = selectedItems.filter((i) => i.is_irreversible).length;
  const selectedReversibleCount = selectedItems.length - selectedPermanentCount;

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
      {/* Header + Hairline Editorial Inventory Ribbon (Zero Nested Cards) */}
      <section className="surface-card overflow-hidden">
        <div className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between">
          <div className="min-w-0 space-y-0.5">
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">
              Knowledge Curation &amp; Human-Approved Removal
            </h2>
            <p className="text-xs text-[var(--text-secondary)]">
              Hybrid Stage A + Stage B verification prepares recommendations. Permanent removal always requires explicit confirmation.
            </p>
          </div>
          <div className="flex shrink-0 flex-wrap items-center gap-2">
            <Button
              variant="secondary"
              size="md"
              onClick={() => void handleRunCuration(true)}
              disabled={runningEval}
            >
              {runningEval ? (
                <LoaderCircle className="size-3.5 animate-spin" />
              ) : (
                <Sparkles className="size-3.5 text-[var(--accent-soft)]" />
              )}
              <span>Dry-Run Audit</span>
            </Button>
            <Button
              variant="accent"
              size="md"
              onClick={() => void handleRunCuration(false)}
              disabled={runningEval}
            >
              <RefreshCw className={cn("size-3.5", runningEval && "animate-spin")} />
              <span>Evaluate &amp; Queue</span>
            </Button>
          </div>
        </div>

        {inventory && (
          <div className="grid grid-cols-2 divide-y divide-[var(--border-subtle)] border-t border-[var(--border-subtle)] bg-[var(--bg-base)]/45 sm:grid-cols-3 lg:grid-cols-6 lg:divide-x lg:divide-y-0">
            <div className="px-3.5 py-2.5">
              <div className="text-[11px] text-[var(--text-muted)]">Canonical</div>
              <div className="mt-0.5 font-mono-tabular text-base font-semibold text-[var(--text-primary)]">
                {inventory.canonical_nodes.total}
              </div>
              <div className="text-[11px] text-[var(--text-secondary)]">
                {inventory.canonical_nodes.verified} verified · {inventory.canonical_nodes.archived} archived
              </div>
            </div>
            <div className="px-3.5 py-2.5">
              <div className="text-[11px] text-[var(--text-muted)]">Articles / Raw</div>
              <div className="mt-0.5 font-mono-tabular text-base font-semibold text-[var(--text-primary)]">
                {inventory.unique_articles}
              </div>
              <div className="text-[11px] text-[var(--text-secondary)]">
                {inventory.raw_feed_items_scanned} raw scanned
              </div>
            </div>
            <div className="px-3.5 py-2.5">
              <div className="text-[11px] text-[var(--text-muted)]">Vector Indexed</div>
              <div className="mt-0.5 font-mono-tabular text-base font-semibold text-[var(--text-primary)]">
                {inventory.indexing.vector_indexed}
                <span className="text-xs font-normal text-[var(--text-muted)]">
                  {" "}/ {inventory.indexing.vector_index_eligible}
                </span>
              </div>
              <div className="text-[11px] text-[var(--text-secondary)]">
                {inventory.indexing.vector_unindexed} unindexed
              </div>
            </div>
            <div className="px-3.5 py-2.5">
              <div className="text-[11px] text-[var(--text-muted)]">Protected / Dupes</div>
              <div className="mt-0.5 font-mono-tabular text-base font-semibold text-[var(--text-primary)]">
                {inventory.canonical_nodes.protected} / {inventory.canonical_nodes.duplicate_title_groups}
              </div>
              <div className="text-[11px] text-[var(--text-secondary)]">
                {inventory.canonical_nodes.expired} TTL expired
              </div>
            </div>
            <div className="px-3.5 py-2.5">
              <div className="text-[11px] text-[var(--text-muted)]">Pending Review</div>
              <div
                className={cn(
                  "mt-0.5 font-mono-tabular text-base font-semibold",
                  inventory.review_queue.pending_total > 0
                    ? "text-amber-300"
                    : "text-[var(--text-primary)]",
                )}
              >
                {inventory.review_queue.pending_total}
              </div>
              <div
                className={cn(
                  "text-[11px]",
                  inventory.review_queue.pending_removal_candidates > 0
                    ? "text-red-300"
                    : "text-[var(--text-secondary)]",
                )}
              >
                {inventory.review_queue.pending_removal_candidates} removal review
              </div>
            </div>
            <div className="px-3.5 py-2.5">
              <div className="text-[11px] text-[var(--text-muted)]">Tombstones</div>
              <div className="mt-0.5 font-mono-tabular text-base font-semibold text-[var(--text-primary)]">
                {inventory.tombstones.total}
              </div>
              <div className="text-[11px] text-[var(--text-secondary)]">
                {inventory.tombstones.partial_reconciliation > 0
                  ? `${inventory.tombstones.partial_reconciliation} need retry`
                  : "All reconciled"}
              </div>
            </div>
          </div>
        )}
      </section>

      {statusBanner && (
        <div
          role="status"
          className="flex items-center justify-between gap-2 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-3.5 py-2.5 text-xs text-emerald-200"
        >
          <span>{statusBanner}</span>
          <button
            type="button"
            onClick={() => setStatusBanner(null)}
            aria-label="Dismiss status"
            className="inline-flex size-7 items-center justify-center rounded-md hover:bg-white/10"
          >
            <X className="size-3.5" />
          </button>
        </div>
      )}

      {error && (
        <div
          role="alert"
          className="flex items-center justify-between gap-2 rounded-lg border border-red-500/35 bg-red-500/10 px-3.5 py-2.5 text-xs text-red-200"
        >
          <span>{error}</span>
          <button
            type="button"
            onClick={() => setError(null)}
            aria-label="Dismiss error"
            className="inline-flex size-7 items-center justify-center rounded-md hover:bg-white/10"
          >
            <X className="size-3.5" />
          </button>
        </div>
      )}

      {/* Filter & Sort Bar */}
      <div className="surface-card space-y-2.5 p-3">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative min-w-[200px] flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 size-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
            <input
              type="search"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search title, summary, or reason..."
              aria-label="Search review queue"
              className="h-9 w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] pl-8 pr-3 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-signal)] focus:outline-none"
            />
          </div>

          <select
            value={recFilter}
            onChange={(e) => setRecFilter(e.target.value)}
            aria-label="Filter by recommendation"
            className="h-9 rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-2.5 text-xs text-[var(--text-primary)]"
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
            className="h-9 rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-2.5 text-xs text-[var(--text-primary)]"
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
            className="h-9 rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-2.5 text-xs text-[var(--text-primary)]"
          >
            <option value="all">All Freshness</option>
            <option value="expired">Expired TTL</option>
            <option value="fresh">Fresh</option>
          </select>

          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            aria-label="Filter by status"
            className="h-9 rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-2.5 text-xs text-[var(--text-primary)]"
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
            className="h-9 rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-2.5 text-xs text-[var(--text-primary)]"
          >
            <option value="priority">Sort: Priority</option>
            <option value="oldest">Sort: Oldest</option>
            <option value="newest">Sort: Newest</option>
            <option value="category">Sort: Category</option>
          </select>
        </div>

        {items.length > 0 && (
          <div className="flex items-center justify-between border-t border-[var(--border-subtle)] pt-2">
            <label className="inline-flex h-8 cursor-pointer items-center gap-2 text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)]">
              <input
                type="checkbox"
                checked={items.length > 0 && items.every((i) => selectedIds.has(i.queue_id))}
                onChange={toggleSelectAllVisible}
                className="size-4 rounded border-[var(--border-default)] accent-[var(--accent-signal)]"
              />
              <span>
                {selectedIds.size > 0
                  ? `${selectedIds.size} of ${items.length} selected`
                  : `Select all visible (${items.length})`}
              </span>
            </label>
            <span className="font-mono-tabular text-[11px] text-[var(--text-muted)]">
              Showing {items.length} of {queueData?.total ?? items.length}
            </span>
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
        <div className="surface-card p-8">
          <EmptyState
            title="No review candidates match this filter"
            description="Run 'Evaluate & Queue' to scan active knowledge nodes and populate human-reviewed lifecycle recommendations."
            icon={<CheckCircle2 className="size-5 text-emerald-400" />}
          />
        </div>
      ) : (
        <div className="space-y-2.5">
          {items.map((item) => {
            const expanded = expandedIds.has(item.queue_id);
            const selected = selectedIds.has(item.queue_id);
            const busy = actionBusyId === item.queue_id;
            const stageBVerified = Boolean((item.stage_b as Record<string, unknown>)?.verified);
            const stageBDisagreed = Boolean((item.stage_b as Record<string, unknown>)?.disagreed);

            return (
              <article
                key={item.queue_id}
                className={cn(
                  "rounded-xl border bg-[var(--surface-1)] transition-colors duration-150",
                  selected
                    ? "border-[var(--accent-signal)]/60 bg-[var(--surface-2)]/70"
                    : item.is_irreversible
                      ? "border-red-500/30 hover:border-red-500/45"
                      : "border-[var(--border-subtle)] hover:border-[var(--border-default)]",
                )}
              >
                <div className="flex flex-col gap-3 p-4 lg:flex-row lg:items-start lg:justify-between">
                  <div className="flex min-w-0 flex-1 items-start gap-3">
                    <input
                      type="checkbox"
                      checked={selected}
                      onChange={() => toggleSelect(item.queue_id)}
                      aria-label={`Select node #${item.node_id}`}
                      className="mt-1 size-4 shrink-0 rounded border-[var(--border-default)] accent-[var(--accent-signal)]"
                    />

                    <div className="min-w-0 flex-1 space-y-1.5">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span
                          className={cn(
                            "inline-flex items-center gap-1 rounded-md border px-2 py-0.5 font-mono-tabular text-[11px] font-medium",
                            recommendationTone(item.recommendation),
                          )}
                        >
                          {item.is_irreversible ? (
                            <Trash2 className="size-3" />
                          ) : item.recommendation === "ARCHIVE" ? (
                            <Archive className="size-3" />
                          ) : null}
                          {recommendationLabel(item.recommendation)}
                        </span>

                        {item.is_irreversible ? (
                          <span className="text-[11px] font-medium text-red-300">
                            Irreversible
                          </span>
                        ) : item.recommendation === "ARCHIVE" ? (
                          <span className="text-[11px] text-[var(--text-muted)]">
                            Reversible
                          </span>
                        ) : null}

                        <span className="text-[var(--text-muted)]">·</span>
                        <span className="font-mono-tabular text-[11px] text-[var(--text-secondary)]">
                          #{item.node_id} · {item.category} · {item.age_days}d · {item.freshness}
                        </span>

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
                        aria-expanded={expanded}
                        className="group flex items-start gap-1.5 text-left text-sm font-medium leading-snug text-[var(--text-primary)] hover:text-[var(--accent-soft)]"
                      >
                        {expanded ? (
                          <ChevronDown className="mt-0.5 size-4 shrink-0 text-[var(--text-muted)]" />
                        ) : (
                          <ChevronRight className="mt-0.5 size-4 shrink-0 text-[var(--text-muted)] transition-transform group-hover:translate-x-0.5" />
                        )}
                        <span className="break-words">{item.title}</span>
                      </button>

                      <p className="text-xs leading-relaxed text-[var(--text-secondary)]">
                        {item.reason}
                      </p>

                      {item.superseding_node && (
                        <div className="text-xs text-[var(--accent-soft)]">
                          Superseding canonical record: #{item.superseding_node.id} — {item.superseding_node.title}
                        </div>
                      )}
                    </div>
                  </div>

                  {/* Clean 3-Tier Action Hierarchy (Primary Recommendation + Safe Alternative + Evidence Toggle) */}
                  <div className="flex shrink-0 flex-wrap items-center gap-2 pl-7 lg:pl-0">
                    <Button
                      variant={
                        item.is_irreversible
                          ? "danger"
                          : item.recommendation === "ARCHIVE"
                            ? "warning"
                            : "accent"
                      }
                      size="sm"
                      disabled={busy}
                      onClick={() => void executeSingleDecision(item, "approve")}
                    >
                      {item.is_irreversible ? (
                        <Trash2 className="size-3.5" />
                      ) : item.recommendation === "ARCHIVE" ? (
                        <Archive className="size-3.5" />
                      ) : (
                        <Check className="size-3.5" />
                      )}
                      <span>
                        {item.is_irreversible
                          ? "Approve Removal"
                          : item.recommendation === "ARCHIVE"
                            ? "Archive"
                            : "Approve"}
                      </span>
                    </Button>

                    <Button
                      variant="secondary"
                      size="sm"
                      disabled={busy}
                      onClick={() => void executeSingleDecision(item, "reject")}
                    >
                      <span>Retain</span>
                    </Button>

                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => toggleExpand(item.queue_id)}
                      aria-expanded={expanded}
                    >
                      <span>{expanded ? "Hide Evidence" : "Evidence & More"}</span>
                    </Button>
                  </div>
                </div>

                {/* Expandable Verification Evidence, Provenance & Secondary Actions */}
                <AnimatePresence initial={false}>
                  {expanded && (
                    <motion.div
                      initial={{ opacity: 0, height: 0 }}
                      animate={{ opacity: 1, height: "auto" }}
                      exit={{ opacity: 0, height: 0 }}
                      transition={{ duration: 0.18, ease: "easeOut" }}
                      className="overflow-hidden"
                    >
                      <div className="space-y-3.5 border-t border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-4 text-xs">
                        <div>
                          <div className="text-[11px] font-medium text-[var(--text-muted)]">
                            Content Preview
                          </div>
                          <p className="mt-1 leading-relaxed text-[var(--text-secondary)]">
                            {item.content_preview || "No summary stored."}
                          </p>
                        </div>

                        <div className="grid gap-4 md:grid-cols-2">
                          <div>
                            <div className="text-[11px] font-medium text-[var(--text-muted)]">
                              Supporting Verification Evidence (Stage A + Stage B)
                            </div>
                            <ul className="mt-1.5 list-disc space-y-1 pl-4 text-xs text-[var(--text-secondary)]">
                              {item.evidence.length > 0 ? (
                                item.evidence.map((ev, idx) => <li key={idx}>{ev}</li>)
                              ) : (
                                <li>No additional evidence lines recorded.</li>
                              )}
                            </ul>
                          </div>

                          <div className="space-y-2.5">
                            <div>
                              <div className="text-[11px] font-medium text-[var(--text-muted)]">
                                Estimated Impact &amp; Observed Usage
                              </div>
                              <p className="mt-1 text-xs text-[var(--text-secondary)]">
                                {item.estimated_impact}
                              </p>
                              <div className="mt-1 font-mono-tabular text-[11px] text-[var(--text-muted)]">
                                Usage:{" "}
                                {Object.keys(item.usage_history).length > 0
                                  ? Object.entries(item.usage_history)
                                      .map(([k, v]) => `${k}=${v}`)
                                      .join(" · ")
                                  : "No recorded retrieval/application events yet"}
                              </div>
                            </div>

                            {item.sources.length > 0 && (
                              <div>
                                <div className="text-[11px] font-medium text-[var(--text-muted)]">
                                  Source Provenance
                                </div>
                                <div className="mt-1.5 flex flex-wrap gap-1.5">
                                  {item.sources.map((src, idx) => (
                                    <a
                                      key={idx}
                                      href={src.url}
                                      target="_blank"
                                      rel="noreferrer"
                                      className="inline-flex items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2 py-1 text-[11px] text-[var(--accent-soft)] hover:border-[var(--border-default)] hover:underline"
                                    >
                                      <span>{src.domain || "source"}</span>
                                      <ExternalLink className="size-3" />
                                    </a>
                                  ))}
                                </div>
                              </div>
                            )}
                          </div>
                        </div>

                        {/* Secondary Item Actions Row */}
                        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-subtle)] pt-3">
                          <div className="flex flex-wrap items-center gap-2">
                            {item.recommendation !== "ARCHIVE" && (
                              <Button
                                variant="secondary"
                                size="sm"
                                disabled={busy}
                                onClick={() =>
                                  void executeSingleDecision(item, "change_action", "ARCHIVE")
                                }
                              >
                                <Archive className="size-3.5 text-amber-300" />
                                <span>Archive Instead (Reversible)</span>
                              </Button>
                            )}
                            <Button
                              variant="secondary"
                              size="sm"
                              disabled={busy}
                              onClick={() =>
                                void executeSingleDecision(item, "change_action", "PROTECT")
                              }
                            >
                              <Shield className="size-3.5 text-emerald-300" />
                              <span>Protect</span>
                            </Button>
                            <Button
                              variant="secondary"
                              size="sm"
                              disabled={busy}
                              onClick={() =>
                                void executeSingleDecision(item, "request_verification")
                              }
                            >
                              <ShieldAlert className="size-3.5 text-[var(--accent-soft)]" />
                              <span>Request Verification</span>
                            </Button>
                            <Button
                              variant="ghost"
                              size="sm"
                              disabled={busy}
                              onClick={() => void executeSingleDecision(item, "defer")}
                            >
                              <Clock className="size-3.5" />
                              <span>Defer</span>
                            </Button>
                          </div>

                          <div className="flex items-center gap-2">
                            <label className="text-[11px] text-[var(--text-muted)]">
                              Override:
                            </label>
                            <select
                              defaultValue=""
                              aria-label={`Change proposed action for node #${item.node_id}`}
                              onChange={(e) => {
                                const val = e.target.value as CurationRecommendation | "";
                                if (val) {
                                  void executeSingleDecision(item, "change_action", val);
                                  e.target.value = "";
                                }
                              }}
                              className="h-8 rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] px-2.5 text-xs text-[var(--text-primary)]"
                            >
                              <option value="">Choose action...</option>
                              {OVERRIDE_ACTIONS.map((act) => (
                                <option key={act} value={act}>
                                  {recommendationLabel(act)}
                                </option>
                              ))}
                            </select>
                          </div>
                        </div>
                      </div>
                    </motion.div>
                  )}
                </AnimatePresence>
              </article>
            );
          })}
        </div>
      )}

      {/* Sticky Contextual Selection Toolbar (Appears smoothly when items are selected) */}
      <AnimatePresence>
        {selectedIds.size > 0 && (
          <motion.div
            initial={{ opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: 12 }}
            transition={{ duration: 0.16, ease: "easeOut" }}
            className="sticky bottom-3 z-20 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--border-strong)] bg-[var(--surface-2)]/95 p-3 shadow-xl shadow-black/50 backdrop-blur-md"
          >
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="font-semibold text-[var(--text-primary)]">
                {selectedIds.size} selected
              </span>
              <span className="font-mono-tabular text-[11px] text-[var(--text-secondary)]">
                {selectedReversibleCount > 0 ? `${selectedReversibleCount} reversible` : ""}
                {selectedReversibleCount > 0 && selectedPermanentCount > 0 ? " · " : ""}
                {selectedPermanentCount > 0 ? (
                  <span className="text-red-300">{selectedPermanentCount} permanent removal</span>
                ) : null}
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <Button
                variant={selectedPermanentCount > 0 ? "danger" : "accent"}
                size="sm"
                disabled={bulkBusy}
                onClick={() => void executeBulkDecision("approve")}
              >
                <Check className="size-3.5" />
                <span>Approve Selected</span>
              </Button>
              <Button
                variant="secondary"
                size="sm"
                disabled={bulkBusy}
                onClick={() => void executeBulkDecision("change_action", "ARCHIVE")}
              >
                <Archive className="size-3.5 text-amber-300" />
                <span>Archive (Reversible)</span>
              </Button>
              <Button
                variant="secondary"
                size="sm"
                disabled={bulkBusy}
                onClick={() => void executeBulkDecision("change_action", "PROTECT")}
              >
                <Shield className="size-3.5 text-emerald-300" />
                <span>Protect</span>
              </Button>
              <Button
                variant="secondary"
                size="sm"
                disabled={bulkBusy}
                onClick={() => void executeBulkDecision("reject")}
              >
                <span>Retain</span>
              </Button>
              <Button
                variant="ghost"
                size="sm"
                disabled={bulkBusy}
                onClick={() => setSelectedIds(new Set())}
              >
                <X className="size-3.5" />
                <span>Clear</span>
              </Button>
            </div>
          </motion.div>
        )}
      </AnimatePresence>

      {/* Irreversible Permanent Removal Confirmation Dialog */}
      <AnimatePresence>
        {confirmModal && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.15 }}
            role="dialog"
            aria-modal="true"
            aria-labelledby="confirm-removal-title"
            aria-describedby="confirm-removal-desc"
            className="fixed inset-0 z-50 flex items-center justify-center bg-[var(--overlay-backdrop)] p-4 backdrop-blur-sm"
            onClick={(e) => {
              if (e.target === e.currentTarget) setConfirmModal(null);
            }}
          >
            <motion.div
              initial={{ opacity: 0, scale: 0.97, y: 6 }}
              animate={{ opacity: 1, scale: 1, y: 0 }}
              exit={{ opacity: 0, scale: 0.97, y: 6 }}
              transition={{ duration: 0.15, ease: "easeOut" }}
              className="w-full max-w-lg rounded-xl border border-red-500/45 bg-[var(--surface-1)] p-5 shadow-2xl"
            >
              <div className="flex items-start gap-3">
                <AlertTriangle className="mt-0.5 size-5 shrink-0 text-red-400" />
                <div className="space-y-1">
                  <h4 id="confirm-removal-title" className="text-sm font-semibold text-red-200">
                    Confirm Irreversible Permanent Removal ({confirmModal.items.length} node
                    {confirmModal.items.length === 1 ? "" : "s"})
                  </h4>
                  <p id="confirm-removal-desc" className="text-xs leading-relaxed text-[var(--text-secondary)]">
                    This permanently deletes the selected knowledge from active SQLite, FTS5, Qdrant vector memory, and derived references, and records a hash-only tombstone to prevent silent re-ingestion. Existing historical backups and logs are not rewritten.
                  </p>
                </div>
              </div>

              <div className="mt-3 max-h-48 space-y-1.5 overflow-y-auto rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-3 text-xs">
                {confirmModal.items.map((it) => (
                  <div key={it.queue_id} className="flex items-center justify-between gap-2">
                    <span className="truncate text-[var(--text-primary)]">
                      <span className="font-mono-tabular text-[var(--text-muted)]">#{it.node_id}</span>{" "}
                      {it.title}
                    </span>
                    <span className="shrink-0 font-mono-tabular text-[11px] text-[var(--text-muted)]">
                      {it.category}
                    </span>
                  </div>
                ))}
              </div>

              <div className="mt-4 flex items-center justify-end gap-2">
                <Button variant="secondary" size="md" onClick={() => setConfirmModal(null)}>
                  Cancel
                </Button>
                <Button
                  variant="danger"
                  size="md"
                  className="bg-red-600/85 text-white hover:bg-red-600 border-red-500/70"
                  onClick={() => void handleConfirmPermanent()}
                >
                  <Trash2 className="size-3.5" />
                  <span>Permanently Remove</span>
                </Button>
              </div>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
