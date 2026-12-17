import * as React from "react";
import { AnimatePresence, motion } from "motion/react";
import {
  Archive,
  Activity,
  BellRing,
  Bookmark,
  Check,
  CheckCircle2,
  ChevronDown,
  Database,
  ExternalLink,
  Layers,
  LoaderCircle,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldAlert,
  ShieldCheck,
  Terminal,
  Trash2,
} from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { Badge } from "@/components/ui/badge";
import { EmptyState } from "@/components/ui/empty-state";
import { PaginationControls } from "@/components/ui/pagination-controls";
import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import { cn } from "@/lib/utils";
import type {
  CanonicalIntelNode,
  IntelAcquiredArticlesPage,
  IntelMaintenanceReport,
  IntelNodesPage,
  IntelStatusResponse,
} from "@/types/nexus";

export interface IntelOperationsPanelProps {
  intel: IntelStatusResponse | null;
  embedded?: boolean;
  crawling: boolean;
  onTriggerCrawl: (categories?: string[]) => void;
  onUpdateNodeStatus: (
    nodeId: number,
    status: "candidate" | "verified" | "contested" | "archived",
  ) => void;
  onRollbackBatch: (batchId?: string) => void;
  onMaintainDb: () => Promise<IntelMaintenanceReport | null> | void;
  acquiredArticlesPage?: IntelAcquiredArticlesPage | null;
  acquiredArticlesLoading?: boolean;
  acquiredArticlesError?: string | null;
  onLoadAcquiredArticles?: (params?: {
    after_url_hash?: string | null;
    status?: string;
    query?: string;
  }) => void;
  archivedNodesPage?: IntelNodesPage | null;
  archivedNodesLoading?: boolean;
  archivedNodesError?: string | null;
  onLoadArchivedNodes?: (params?: { after_id?: number | null }) => void;
  onRestoreNode?: (nodeId: number) => void;
  onUpdateNodePin?: (nodeId: number, pinned: boolean) => void;
  onUpdateNodeProtection?: (nodeId: number, protectedState: boolean) => void;
  onUpdateCategoryProtection?: (category: string, protectedState: boolean) => void;
  onUpdateCategoryLifecycle?: (category: string, lifecycleClass: string) => void;
  onToggleScheduler: (enabled: boolean) => void;
  onCreateWatchlist: (payload: {
    label: string;
    kind: string;
    pattern: string;
    threshold?: number;
  }) => void;
  onToggleWatchlist: (wlId: string, enabled: boolean) => void;
  onRunCli: (cliName: string) => void;
  runningCli: string | null;
  cliOutput: { cli: string; output: string; ok: boolean } | null;
}

type IntelTab = "nodes" | "acquired" | "archived" | "clis" | "guardrails";

const LIFECYCLE_OPTIONS = [
  "unclassified",
  "temporary_intel",
  "durable_technical",
  "historical",
  "personal",
  "reflective",
  "uncertain",
] as const;

const CATEGORY_LABELS: Record<string, string> = {
  all: "All",
  silicon: "Silicon & RAM/SSD",
  ai_ml: "AI & Models",
  personal_audio: "Personal Audio",
  monitors_displays: "Monitors & Displays",
  smartphones_apple: "Smartphones & Apple",
  laptops_computing: "Laptops & Computing",
  dev_tools: "Dev Tools & OSS",
  campus: "Campus UNDIRA",
  gaming: "Gaming",
  weather_commute: "Weather & Commute",
  infra_security: "Infra & Security",
  indonesia_tech: "Indonesia Tech",
  indonesia_politics: "Indonesia Politics",
  crypto: "Crypto",
  gold_markets: "Gold & Emas",
};

const RUNNABLE_CLIS = new Set([
  "friday-doctor",
  "friday-sentinel",
  "friday-verify",
  "gameradar",
  "ghradar",
  "kulon",
]);

function statusBadgeVariant(
  status: CanonicalIntelNode["status"],
): "success" | "accent" | "warning" | "neutral" {
  if (status === "verified") return "success";
  if (status === "contested") return "warning";
  if (status === "candidate") return "accent";
  return "neutral";
}

function InventoryMetric({
  label,
  value,
  detail,
}: {
  label: string;
  value: string;
  detail: string;
}) {
  return (
    <div className="min-w-0 border-l border-[var(--border-subtle)] pl-2.5 first:border-0 first:pl-0">
      <dt className="truncate text-[10px] uppercase tracking-wide text-[var(--text-muted)]">
        {label}
      </dt>
      <dd className="mt-0.5 font-mono-tabular text-sm text-[var(--text-primary)]">
        {value}
      </dd>
      <dd className="mt-0.5 line-clamp-2 text-[10px] leading-snug text-[var(--text-muted)]">
        {detail}
      </dd>
    </div>
  );
}

export function IntelOperationsPanel({
  intel,
  embedded = false,
  crawling,
  onTriggerCrawl,
  onUpdateNodeStatus,
  onRollbackBatch,
  onMaintainDb,
  acquiredArticlesPage,
  acquiredArticlesLoading = false,
  acquiredArticlesError = null,
  onLoadAcquiredArticles,
  archivedNodesPage,
  archivedNodesLoading = false,
  archivedNodesError = null,
  onLoadArchivedNodes,
  onRestoreNode,
  onUpdateNodePin,
  onUpdateNodeProtection,
  onUpdateCategoryProtection,
  onUpdateCategoryLifecycle,
  onToggleScheduler,
  onCreateWatchlist,
  onToggleWatchlist,
  onRunCli,
  runningCli,
  cliOutput,
}: IntelOperationsPanelProps) {
  const reducedMotion = usePrefersReducedMotion();
  const [activeTab, setActiveTab] = React.useState<IntelTab>("nodes");
  const [selectedCategory, setSelectedCategory] = React.useState<string>("all");
  const [expandedNodeId, setExpandedNodeId] = React.useState<number | null>(null);
  const [nodePage, setNodePage] = React.useState(1);
  const [feedPage, setFeedPage] = React.useState(1);
  const [batchPage, setBatchPage] = React.useState(1);
  const [watchLabel, setWatchLabel] = React.useState("");
  const [watchPattern, setWatchPattern] = React.useState("");
  const [policyCategory, setPolicyCategory] = React.useState("silicon");
  const [articleStatus, setArticleStatus] = React.useState("all");
  const [articleQuery, setArticleQuery] = React.useState("");
  const [articleCursors, setArticleCursors] = React.useState<Array<string | null>>([null]);
  const [archivedCursors, setArchivedCursors] = React.useState<Array<number | null>>([null]);
  const [retentionReport, setRetentionReport] =
    React.useState<IntelMaintenanceReport | null>(null);
  const [retentionLoading, setRetentionLoading] = React.useState(false);
  const [retentionError, setRetentionError] = React.useState<string | null>(null);

  const progress = intel?.progress;
  const guard = intel?.guard;
  const knowledge = intel?.knowledge_statistics;
  const retentionPolicy = intel?.retention_policies?.find(
    (policy) => policy.category === policyCategory,
  );
  const isWorking =
    crawling ||
    progress?.state === "preflight" ||
    progress?.state === "crawling" ||
    progress?.state === "synthesizing" ||
    progress?.state === "consolidating";

  const nodes = intel?.nodes ?? [];
  const filteredNodes = React.useMemo(() => {
    if (selectedCategory === "all") return nodes;
    return nodes.filter((n) => n.category === selectedCategory);
  }, [nodes, selectedCategory]);

  React.useEffect(() => {
    setNodePage(1);
  }, [selectedCategory]);

  React.useEffect(() => {
    if (
      activeTab === "acquired" &&
      !acquiredArticlesPage &&
      !acquiredArticlesLoading &&
      !acquiredArticlesError
    ) {
      onLoadAcquiredArticles?.();
    }
  }, [
    activeTab,
    acquiredArticlesError,
    acquiredArticlesLoading,
    acquiredArticlesPage,
    onLoadAcquiredArticles,
  ]);

  React.useEffect(() => {
    if (
      activeTab === "archived" &&
      !archivedNodesPage &&
      !archivedNodesLoading &&
      !archivedNodesError
    ) {
      onLoadArchivedNodes?.();
    }
  }, [
    activeTab,
    archivedNodesError,
    archivedNodesLoading,
    archivedNodesPage,
    onLoadArchivedNodes,
  ]);

  const runRetentionReview = async () => {
    setRetentionLoading(true);
    setRetentionError(null);
    try {
      const report = await onMaintainDb();
      if (report) setRetentionReport(report);
      else setRetentionError("Retention review did not return a report.");
    } catch {
      setRetentionError("Retention review failed. No maintenance changes were applied.");
    } finally {
      setRetentionLoading(false);
    }
  };

  const loadNextArticles = () => {
    if (!acquiredArticlesPage?.next_cursor) return;
    setArticleCursors((current) => [...current, acquiredArticlesPage.next_cursor]);
    onLoadAcquiredArticles?.({
      after_url_hash: acquiredArticlesPage.next_cursor,
      status: articleStatus === "all" ? undefined : articleStatus,
      query: articleQuery.trim() || undefined,
    });
  };

  const loadPreviousArticles = () => {
    if (articleCursors.length < 2) return;
    const nextCursors = articleCursors.slice(0, -1);
    const cursor = nextCursors[nextCursors.length - 1];
    setArticleCursors(nextCursors);
    onLoadAcquiredArticles?.({
      after_url_hash: cursor,
      status: articleStatus === "all" ? undefined : articleStatus,
      query: articleQuery.trim() || undefined,
    });
  };

  const loadNextArchivedNodes = () => {
    if (archivedNodesPage?.next_cursor == null) return;
    setArchivedCursors((current) => [...current, archivedNodesPage.next_cursor]);
    onLoadArchivedNodes?.({ after_id: archivedNodesPage.next_cursor });
  };

  const loadPreviousArchivedNodes = () => {
    if (archivedCursors.length < 2) return;
    const nextCursors = archivedCursors.slice(0, -1);
    const cursor = nextCursors[nextCursors.length - 1];
    setArchivedCursors(nextCursors);
    onLoadArchivedNodes?.({ after_id: cursor });
  };

  const NODE_PAGE_SIZE = 5;
  const FEED_PAGE_SIZE = 6;
  const BATCH_PAGE_SIZE = 4;

  const pagedNodes = React.useMemo(() => {
    const start = (nodePage - 1) * NODE_PAGE_SIZE;
    return filteredNodes.slice(start, start + NODE_PAGE_SIZE);
  }, [filteredNodes, nodePage]);

  const feeds = intel?.feeds ?? [];
  const pagedFeeds = React.useMemo(() => {
    const start = (feedPage - 1) * FEED_PAGE_SIZE;
    return feeds.slice(start, start + FEED_PAGE_SIZE);
  }, [feeds, feedPage]);

  const batches = intel?.batches ?? [];
  const pagedBatches = React.useMemo(() => {
    const start = (batchPage - 1) * BATCH_PAGE_SIZE;
    return batches.slice(start, start + BATCH_PAGE_SIZE);
  }, [batches, batchPage]);

  const categoryChartData = React.useMemo(() => {
    const shortNames: Record<string, string> = {
      silicon: "Silicon",
      ai_ml: "AI/ML",
      personal_audio: "Audio",
      monitors_displays: "Displays",
      smartphones_apple: "Mobile",
      laptops_computing: "Laptops",
      infra_security: "Infra",
      dev_tools: "DevTools",
      campus: "Campus",
      gaming: "Gaming",
      weather_commute: "Weather",
      indonesia_tech: "ID Tech",
      indonesia_politics: "Politik",
      crypto: "Crypto",
      gold_markets: "Gold",
    };
    return (intel?.category_stats ?? []).map((item) => ({
      name: shortNames[item.category] ?? item.category,
      Verified: item.verified,
      Candidate: item.candidate,
      Contested: item.contested,
    }));
  }, [intel?.category_stats]);

  const handleAddWatchlist = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!watchLabel.trim() || !watchPattern.trim()) return;
    onCreateWatchlist({
      label: watchLabel.trim(),
      kind: "topic",
      pattern: watchPattern.trim(),
    });
    setWatchLabel("");
    setWatchPattern("");
  };

  return (
    <motion.section
      initial={reducedMotion ? false : { opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.24, delay: 0.2, ease: "easeOut" }}
      aria-label="Autonomous Intel, Self-Learning, and CLI Operations"
      className="surface-card flex flex-col overflow-hidden"
    >
      {/* Top Bar + Controls */}
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-subtle)] px-4 py-3">
        <div className="flex min-w-0 items-center gap-2.5">
          <Layers
            className="size-4 shrink-0 text-[var(--accent-soft)]"
            strokeWidth={1.5}
          />
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <h2 className="truncate text-sm font-medium text-[var(--text-primary)]">
                Autonomous Intel &amp; Self-Learning Engine
              </h2>
              <Badge
                variant={
                  isWorking
                    ? "accent"
                    : guard?.level === "critical"
                      ? "warning"
                      : "success"
                }
              >
                <span
                  aria-hidden="true"
                  className={cn(
                    "mr-1.5 inline-block size-1.5 rounded-full",
                    isWorking
                      ? "animate-ping bg-[var(--accent-signal)]"
                      : guard?.level === "critical"
                        ? "bg-[var(--status-danger)]"
                        : "bg-[var(--status-success)]",
                  )}
                />
                {isWorking
                  ? progress?.state || "crawling"
                  : guard?.level === "critical"
                    ? "Paused (Resource)"
                    : guard?.level === "caution"
                      ? "Caution Guard"
                      : "Nominal"}
              </Badge>
            </div>
            <p className="truncate font-mono-tabular text-[11px] text-[var(--text-muted)]">
              {progress?.stage || "Merge-first canonical nodes · Pre-batch rollback ready"}
              {progress?.active_cli ? ` · CLI: ${progress.active_cli}` : ""}
              {progress?.active_feed ? ` · Feed: ${progress.active_feed}` : ""}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {!embedded && (
            <>
              <button
                type="button"
                onClick={() =>
                  onToggleScheduler(!(progress?.auto_scheduler ?? false))
                }
                className={cn(
                  "inline-flex h-8 items-center gap-1.5 rounded-lg border px-2.5 text-xs font-medium transition-colors",
                  progress?.auto_scheduler
                    ? "border-[var(--accent-signal)] bg-[var(--accent-signal)]/15 text-[var(--text-primary)]"
                    : "border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-secondary)] hover:border-[var(--border-default)] hover:text-[var(--text-primary)]",
                )}
              >
                <Activity className="size-3.5" strokeWidth={1.5} />
                <span>{progress?.auto_scheduler ? "Auto 30m: On" : "Auto 30m: Off"}</span>
              </button>

              <button
                type="button"
                onClick={() =>
                  onTriggerCrawl(
                    selectedCategory === "all" ? undefined : [selectedCategory],
                  )
                }
                disabled={isWorking || guard?.allow_crawl === false}
                className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--border-default)] bg-[var(--surface-2)] px-3 text-xs font-medium text-[var(--text-primary)] transition-colors hover:border-[var(--border-strong)] hover:bg-[var(--surface-3)] disabled:opacity-45"
              >
                <RefreshCw
                  className={isWorking ? "size-3.5 animate-spin" : "size-3.5"}
                  strokeWidth={1.5}
                />
                <span>{isWorking ? "Crawling..." : "Crawl Now"}</span>
              </button>
            </>
          )}

          <button
            type="button"
            onClick={() => void runRetentionReview()}
            disabled={retentionLoading}
            title="Preview retention candidates without changing stored knowledge"
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2.5 text-xs text-[var(--text-secondary)] transition-colors hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
          >
            {retentionLoading ? (
              <LoaderCircle className="size-3.5 animate-spin" strokeWidth={1.5} />
            ) : (
              <Database className="size-3.5" strokeWidth={1.5} />
            )}
            <span>{retentionLoading ? "Reviewing…" : "Review TTL"}</span>
          </button>

          <button
            type="button"
            onClick={() => onRollbackBatch()}
            title="Undo latest autonomous learning batch"
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2.5 text-xs text-[var(--text-secondary)] transition-colors hover:border-[var(--status-warning)] hover:text-[#fcd34d]"
          >
            <RotateCcw className="size-3.5" strokeWidth={1.5} />
            <span>Rollback Batch</span>
          </button>
        </div>
      </header>

      {/* Live Progress Bar when crawling or caution/paused alert */}
      {(isWorking || (guard && guard.reasons.length > 0)) && (
        <div className="space-y-1.5 border-b border-[var(--border-subtle)] bg-[var(--bg-base)]/50 px-4 py-2.5 text-xs">
          {isWorking && (
            <div className="space-y-1">
              <div className="flex items-center justify-between font-mono-tabular text-[11px] text-[var(--text-secondary)]">
                <span>{progress?.stage}</span>
                <span>
                  {progress?.percent ?? 0}% · scanned {progress?.scanned ?? 0} · merged{" "}
                  {progress?.merged ?? 0} · created {progress?.created ?? 0}
                </span>
              </div>
              <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--surface-3)]">
                <motion.div
                  initial={false}
                  animate={{ width: `${Math.max(6, progress?.percent ?? 0)}%` }}
                  transition={{ duration: 0.35, ease: "easeOut" }}
                  className="h-full rounded-full bg-[var(--accent-signal)]"
                />
              </div>
            </div>
          )}

          {guard && guard.reasons.length > 0 && (
            <div className="flex items-center gap-2 text-[11px] text-[#fcd34d]">
              <ShieldAlert className="size-3.5 shrink-0" strokeWidth={1.5} />
              <span>
                Resource Guard ({guard.level}): {guard.reasons.join(" · ")}
              </span>
            </div>
          )}
        </div>
      )}

      <section
        aria-label="Knowledge inventory"
        className="border-b border-[var(--border-subtle)] bg-[var(--bg-base)]/35 px-4 py-3"
      >
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-xs font-medium text-[var(--text-secondary)]">
            Knowledge inventory
          </h3>
          <span className="font-mono-tabular text-[10px] text-[var(--text-muted)]">
            {knowledge?.checked_at
              ? `Checked ${knowledge.checked_at}`
              : "Exact inventory unavailable in this response"}
          </span>
        </div>
        {knowledge ? (
          <dl className="grid grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-4 xl:grid-cols-5">
            <InventoryMetric
              label="Raw URL records"
              value={knowledge.articles.total_url_records.toLocaleString()}
              detail={`${knowledge.articles.unique_url_records.toLocaleString()} unique · ${knowledge.articles.duplicate_url_records.toLocaleString()} duplicate URLs`}
            />
            <InventoryMetric
              label="Processed"
              value={knowledge.articles.processed.toLocaleString()}
              detail={`${knowledge.articles.failed.toLocaleString()} failed · ${knowledge.articles.rejected.toLocaleString()} rejected`}
            />
            <InventoryMetric
              label="Queue"
              value={knowledge.articles.queue_remaining.toLocaleString()}
              detail={`${knowledge.articles.pending.toLocaleString()} pending · ${knowledge.articles.processing.toLocaleString()} leased`}
            />
            <InventoryMetric
              label="Legacy unknown"
              value={knowledge.articles.legacy_unknown.toLocaleString()}
              detail="Older rows have no processing outcome"
            />
            <InventoryMetric
              label="Canonical nodes"
              value={knowledge.canonical.total.toLocaleString()}
              detail={`${knowledge.canonical.active.toLocaleString()} active · ${knowledge.canonical.archived.toLocaleString()} archived`}
            />
            <InventoryMetric
              label="FTS coverage"
              value={knowledge.fts_index.coverage_percent == null
                ? "Unknown"
                : `${knowledge.fts_index.coverage_percent.toFixed(1)}%`}
              detail={`${knowledge.fts_index.indexed_nodes.toLocaleString()} indexed · ${knowledge.fts_index.pending_nodes.toLocaleString()} pending`}
            />
            <InventoryMetric
              label="Vector coverage"
              value={knowledge.vector_index.coverage_percent == null
                ? "Unknown"
                : `${knowledge.vector_index.coverage_percent.toFixed(1)}%`}
              detail={knowledge.vector_index.reason || "Not measured"}
            />
            <InventoryMetric
              label="Feed sources"
              value={`${knowledge.feeds.configured_count.toLocaleString()} configured`}
              detail={knowledge.feeds.active_count == null
                ? "Active count unknown"
                : `${knowledge.feeds.active_count.toLocaleString()} active`}
            />
            <InventoryMetric
              label="Observed use"
              value={knowledge.usage.observed_event_count.toLocaleString()}
              detail={knowledge.usage.event_meaning}
            />
            <InventoryMetric
              label="SQLite storage"
              value={`${(knowledge.storage.database_bytes / 1024).toFixed(0)} KB`}
              detail={`WAL ${(knowledge.storage.wal_bytes / 1024).toFixed(0)} KB · SHM ${(knowledge.storage.shm_bytes / 1024).toFixed(0)} KB · snapshots ${(knowledge.storage.snapshot_bytes / 1024).toFixed(0)} KB`}
            />
            <InventoryMetric
              label="Deletion eligible"
              value={knowledge.retention.permanent_deletion_eligible_count.toLocaleString()}
              detail="Automatic permanent deletion is disabled"
            />
          </dl>
        ) : (
          <p className="text-xs text-[var(--text-muted)]">
            Inventory metrics will appear when the Intel status response includes authoritative counts.
          </p>
        )}
        {(retentionError || retentionReport) && (
          <div
            role={retentionError ? "alert" : "status"}
            className="mt-3 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-3 py-2 text-xs"
          >
            {retentionError ? (
              <p className="text-[var(--status-warning)]">{retentionError}</p>
            ) : retentionReport ? (
              <>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-[var(--text-primary)]">
                    Dry run · integrity {retentionReport.integrity} · {retentionReport.retention_candidates.count} expired record{retentionReport.retention_candidates.count === 1 ? "" : "s"} for review
                    {retentionReport.retention_candidates.has_more ? " (candidate list is partial)" : ""}
                  </span>
                  <span className="font-mono-tabular text-[11px] text-[var(--text-muted)]">
                    {retentionReport.db_size_kb.toLocaleString()} KB · no changes applied
                  </span>
                </div>
                <details className="mt-2 rounded border border-[var(--border-subtle)] px-2.5 py-2">
                  <summary className="cursor-pointer text-[11px] text-[var(--text-secondary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)]">
                    Inspect {retentionReport.retention_candidates.items.length} candidate details
                  </summary>
                  {retentionReport.retention_candidates.items.length > 0 ? (
                    <ul className="mt-2 space-y-2">
                      {retentionReport.retention_candidates.items.map((candidate) => (
                        <li key={candidate.id} className="flex flex-wrap items-start justify-between gap-2 border-t border-[var(--border-subtle)] pt-2">
                          <div className="min-w-0 flex-1">
                            <p className="break-words text-xs text-[var(--text-primary)]">{candidate.title}</p>
                            <p className="mt-0.5 text-[10px] text-[var(--text-muted)]">
                              {CATEGORY_LABELS[candidate.category] || candidate.category} · {candidate.lifecycle_class} · {candidate.reason}
                            </p>
                          </div>
                          {candidate.archive_recommended ? (
                            <button
                              type="button"
                              onClick={() => onUpdateNodeStatus(candidate.id, "archived")}
                              className="inline-flex min-h-7 shrink-0 items-center gap-1 rounded border border-[var(--border-subtle)] px-2 text-[11px] text-[var(--text-secondary)] hover:border-[var(--accent-signal)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)]"
                            >
                              <Archive className="size-3" /> Archive
                            </button>
                          ) : (
                            <Badge variant="neutral">Review only</Badge>
                          )}
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="mt-2 text-[11px] text-[var(--text-muted)]">No expired candidates were found.</p>
                  )}
                  <p className="mt-2 text-[10px] text-[var(--text-muted)]">
                    Archive is reversible. Permanent deletion is not enabled here.
                  </p>
                </details>
              </>
            ) : null}
          </div>
        )}
      </section>

      {/* Sub-navigation Tabs */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-4 py-2">
        <div
          role="tablist"
          aria-label="Intel operation sections"
          className="flex items-center gap-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-0.5"
        >
          {(
            [
              { id: "nodes", label: "Canonical Nodes", count: intel?.nodes_total ?? nodes.length },
              {
                id: "acquired",
                label: "Acquired Items",
                count: knowledge?.articles.unique_url_records ?? 0,
              },
              {
                id: "archived",
                label: "Archived",
                count: knowledge?.canonical.archived ?? 0,
              },
              {
                id: "clis",
                label: "CLIs & Feed Breakers",
                count: intel?.clis.length ?? 0,
              },
              {
                id: "guardrails",
                label: "Watchlists & Guardrails",
                count: intel?.watchlists.length ?? 0,
              },
            ] as const
          ).map((tab) => {
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setActiveTab(tab.id)}
                className={cn(
                  "relative inline-flex items-center gap-1.5 rounded-md px-3 py-1 text-xs font-medium transition-colors",
                  active
                    ? "text-[var(--text-primary)]"
                    : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                )}
              >
                {active && (
                  <motion.span
                    layoutId="intel-ops-tab-pill"
                    transition={
                      reducedMotion
                        ? { duration: 0 }
                        : { type: "spring", visualDuration: 0.22, bounce: 0 }
                    }
                    className="absolute inset-0 rounded-md bg-[var(--surface-2)]"
                  />
                )}
                <span className="relative z-10">{tab.label}</span>
                {tab.count > 0 && (
                  <span className="relative z-10 font-mono-tabular text-[11px] text-[var(--text-muted)]">
                    {tab.count}
                  </span>
                )}
              </button>
            );
          })}
        </div>

        <span className="font-mono-tabular text-[11px] text-[var(--text-muted)]">
          SQLite DB {intel?.db_size_kb ?? 0} KB ·{" "}
          {guard ? `${guard.disk_free_gb} GB free on /` : "Ready"}
        </span>
      </div>

      {/* Tab Content */}
      <div className="p-4">
        {activeTab === "nodes" && (
          <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
            {/* Left Chart + Category Filter */}
            <div className="space-y-3 xl:col-span-4">
              <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-3">
                <div className="mb-2 flex items-center justify-between text-xs text-[var(--text-secondary)]">
                  <span className="font-medium">Knowledge Taxonomy &amp; Trust</span>
                  <span className="font-mono-tabular text-[11px] text-[var(--text-muted)]">
                    {nodes.length} nodes
                  </span>
                </div>
                <div
                  role="img"
                  aria-label="Canonical intel nodes by category chart"
                  className="h-[190px] w-full min-w-0"
                >
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart
                      data={categoryChartData}
                      margin={{ top: 6, right: 6, left: -24, bottom: 0 }}
                    >
                      <CartesianGrid
                        stroke="rgba(255,255,255,0.06)"
                        strokeDasharray="3 3"
                        vertical={false}
                      />
                      <XAxis
                        dataKey="name"
                        tick={{ fill: "#a1a1aa", fontSize: 10 }}
                        axisLine={false}
                        tickLine={false}
                      />
                      <YAxis
                        tick={{ fill: "#71717a", fontSize: 10 }}
                        axisLine={false}
                        tickLine={false}
                        allowDecimals={false}
                      />
                      <Tooltip
                        cursor={{ fill: "rgba(255,255,255,0.06)" }}
                        contentStyle={{
                          backgroundColor: "#0e0e12",
                          border: "1px solid rgba(255,255,255,0.12)",
                          borderRadius: "8px",
                          fontSize: "11px",
                          color: "#f4f4f5",
                        }}
                      />
                      <Legend wrapperStyle={{ fontSize: "10px" }} />
                      <Bar dataKey="Verified" stackId="a" fill="#22c55e" />
                      <Bar dataKey="Candidate" stackId="a" fill="#3b82f6" />
                      <Bar
                        dataKey="Contested"
                        stackId="a"
                        fill="#eab308"
                        radius={[4, 4, 0, 0]}
                      />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </div>

              {/* Category Filter Chips */}
              <div className="flex flex-wrap gap-1.5">
                {Object.entries(CATEGORY_LABELS).map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => setSelectedCategory(key)}
                    className={cn(
                      "rounded-md border px-2 py-1 text-[11px] transition-colors",
                      selectedCategory === key
                        ? "border-[var(--accent-signal)] bg-[var(--accent-signal)]/20 text-[var(--text-primary)]"
                        : "border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                    )}
                  >
                    {label}
                  </button>
                ))}
              </div>

              <section className="space-y-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-3" aria-label="Category retention policy">
                <div>
                  <h3 className="text-xs font-medium text-[var(--text-secondary)]">Category retention policy</h3>
                  <p className="mt-0.5 text-[10px] leading-relaxed text-[var(--text-muted)]">
                    Classification guides review. Protection excludes a category from automatic archive recommendations.
                  </p>
                </div>
                <label className="flex items-center justify-between gap-3 text-xs">
                  <span className="text-[var(--text-muted)]">Category</span>
                  <select
                    aria-label="Retention policy category"
                    value={policyCategory}
                    onChange={(event) => setPolicyCategory(event.target.value)}
                    className="h-8 min-w-0 rounded-md border border-[var(--border-default)] bg-[var(--bg-base)] px-2 text-xs text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)]"
                  >
                    {Object.entries(CATEGORY_LABELS)
                      .filter(([key]) => key !== "all")
                      .map(([key, label]) => <option key={key} value={key}>{label}</option>)}
                  </select>
                </label>
                <label className="flex items-center justify-between gap-3 text-xs">
                  <span className="text-[var(--text-muted)]">Lifecycle class</span>
                  <select
                    aria-label="Category lifecycle class"
                    value={retentionPolicy?.lifecycle_class ?? "unclassified"}
                    onChange={(event) => onUpdateCategoryLifecycle?.(policyCategory, event.target.value)}
                    disabled={!onUpdateCategoryLifecycle}
                    className="h-8 min-w-0 rounded-md border border-[var(--border-default)] bg-[var(--bg-base)] px-2 text-xs text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)] disabled:opacity-50"
                  >
                    {LIFECYCLE_OPTIONS.map((lifecycle) => (
                      <option key={lifecycle} value={lifecycle}>{lifecycle.replaceAll("_", " ")}</option>
                    ))}
                  </select>
                </label>
                <button
                  type="button"
                  aria-pressed={retentionPolicy?.protected ?? false}
                  onClick={() => onUpdateCategoryProtection?.(policyCategory, !(retentionPolicy?.protected ?? false))}
                  disabled={!onUpdateCategoryProtection}
                  className="inline-flex min-h-8 w-full items-center justify-center gap-1.5 rounded-md border border-[var(--border-subtle)] px-2 text-xs text-[var(--text-secondary)] transition-colors hover:border-[var(--accent-signal)] hover:text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)] disabled:opacity-50"
                >
                  <ShieldCheck className="size-3.5" />
                  {retentionPolicy?.protected ? "Category protected" : "Protect category"}
                </button>
              </section>
            </div>

            {/* Right Rich Canonical Node List */}
            <div className="xl:col-span-8">
              {filteredNodes.length === 0 ? (
                <EmptyState
                  icon={<Layers className="size-4" strokeWidth={1.5} />}
                  title="No canonical intel nodes yet"
                  description="Click Crawl Now to fetch live silicon, AI, UNDIRA research, gaming, and weather intelligence into merge-first verified nodes."
                  action={{
                    label: isWorking ? "Crawling..." : "Run First Crawl",
                    onClick: () => onTriggerCrawl(),
                  }}
                />
              ) : (
                <div className="space-y-3">
                  <ul className="space-y-2.5">
                    <AnimatePresence initial={false}>
                      {pagedNodes.map((node, idx) => {
                        const isExpanded = expandedNodeId === node.id;
                        return (
                          <motion.li
                            key={node.topic_key}
                            layout
                            initial={
                              reducedMotion
                                ? false
                                : { opacity: 0, y: 8, scale: 0.985 }
                            }
                            animate={{ opacity: 1, y: 0, scale: 1 }}
                            exit={{ opacity: 0, scale: 0.98 }}
                            transition={{
                              duration: 0.22,
                              delay: Math.min(idx * 0.03, 0.2),
                            }}
                            className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-3.5 transition-colors hover:border-[var(--border-default)]"
                          >
                            <div className="flex flex-wrap items-start justify-between gap-2">
                              <div className="min-w-0 flex-1 space-y-1">
                                <div className="flex flex-wrap items-center gap-1.5">
                                  <Badge variant={statusBadgeVariant(node.status)}>
                                    {node.status}
                                  </Badge>
                                  <Badge variant="neutral">
                                    {CATEGORY_LABELS[node.category] || node.category}
                                  </Badge>
                                  <span className="font-mono-tabular text-[11px] text-[var(--text-muted)]">
                                    conf {Math.round(node.confidence * 100)}% ·{" "}
                                    {node.corroboration_count} source
                                    {node.corroboration_count === 1 ? "" : "s"}
                                  </span>
                                </div>

                                <button
                                  type="button"
                                  onClick={() =>
                                    setExpandedNodeId((prev) =>
                                      prev === node.id ? null : node.id,
                                    )
                                  }
                                  className="flex w-full items-center justify-between gap-2 text-left"
                                >
                                  <h3 className="min-w-0 break-words text-[13px] font-medium text-[var(--text-primary)]">
                                    {node.title}
                                  </h3>
                                  <ChevronDown
                                    className={cn(
                                      "size-4 shrink-0 text-[var(--text-muted)] transition-transform",
                                      isExpanded && "rotate-180",
                                    )}
                                  />
                                </button>
                              </div>
                            </div>

                            <p className="mt-1.5 break-words text-xs leading-relaxed text-[var(--text-secondary)]">
                              {node.summary}
                            </p>

                            {node.personal_relevance && (
                              <p className="mt-1.5 break-words rounded border border-[var(--accent-signal)]/25 bg-[var(--accent-signal)]/10 px-2.5 py-1 text-[11px] text-[var(--accent-soft)]">
                                Personal Impact: {node.personal_relevance}
                              </p>
                            )}

                            <div className="mt-2 flex flex-wrap items-center justify-between gap-2 font-mono-tabular text-[11px] text-[var(--text-muted)]">
                              <span>
                                First seen {node.first_seen} · Updated{" "}
                                {node.last_updated}
                              </span>
                              <div className="flex items-center gap-1.5">
                                <button
                                  type="button"
                                  aria-pressed={node.is_pinned ?? false}
                                  disabled={!onUpdateNodePin}
                                  onClick={() => onUpdateNodePin?.(node.id, !(node.is_pinned ?? false))}
                                  className="inline-flex items-center gap-1 rounded border border-[var(--border-subtle)] px-2 py-0.5 text-[11px] text-[var(--text-secondary)] hover:border-[var(--accent-signal)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)] disabled:opacity-50"
                                >
                                  <Bookmark className="size-3" />
                                  <span>{node.is_pinned ? "Unpin" : "Pin"}</span>
                                </button>
                                <button
                                  type="button"
                                  aria-pressed={node.is_protected ?? false}
                                  disabled={!onUpdateNodeProtection}
                                  onClick={() => onUpdateNodeProtection?.(node.id, !(node.is_protected ?? false))}
                                  className="inline-flex items-center gap-1 rounded border border-[var(--border-subtle)] px-2 py-0.5 text-[11px] text-[var(--text-secondary)] hover:border-[var(--accent-signal)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)] disabled:opacity-50"
                                >
                                  <ShieldCheck className="size-3" />
                                  <span>{node.is_protected ? "Unprotect" : "Protect"}</span>
                                </button>
                                <button
                                  type="button"
                                  onClick={() =>
                                    onUpdateNodeStatus(node.id, "verified")
                                  }
                                  className="inline-flex items-center gap-1 rounded border border-[var(--border-subtle)] px-2 py-0.5 text-[11px] text-[var(--status-success)] hover:border-[var(--status-success)]"
                                >
                                  <Check className="size-3" />
                                  <span>Verify</span>
                                </button>
                                <button
                                  type="button"
                                  onClick={() =>
                                    onUpdateNodeStatus(node.id, "contested")
                                  }
                                  className="inline-flex items-center gap-1 rounded border border-[var(--border-subtle)] px-2 py-0.5 text-[11px] text-[var(--status-warning)] hover:border-[var(--status-warning)]"
                                >
                                  <ShieldAlert className="size-3" />
                                  <span>Contest</span>
                                </button>
                                <button
                                  type="button"
                                  onClick={() =>
                                    onUpdateNodeStatus(node.id, "archived")
                                  }
                                  className="inline-flex items-center gap-1 rounded border border-[var(--border-subtle)] px-2 py-0.5 text-[11px] text-[var(--text-muted)] hover:border-[var(--status-danger)] hover:text-[#fca5a5]"
                                >
                                  <Trash2 className="size-3" />
                                  <span>Archive</span>
                                </button>
                              </div>
                            </div>

                            {isExpanded && (
                              <div className="mt-3 space-y-2.5 border-t border-[var(--border-subtle)] pt-3 text-xs">
                                {node.key_facts.length > 0 && (
                                  <div>
                                    <h4 className="mb-1 text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                                      Verified Facts &amp; Dates
                                    </h4>
                                    <ul className="space-y-1">
                                      {node.key_facts.map((kf, kIdx) => (
                                        <li
                                          key={kIdx}
                                          className="flex gap-2 text-xs text-[var(--text-secondary)]"
                                        >
                                          <span className="shrink-0 font-mono-tabular text-[11px] text-[var(--text-muted)]">
                                            [{kf.date || "—"}]
                                          </span>
                                          <span>{kf.fact}</span>
                                        </li>
                                      ))}
                                    </ul>
                                  </div>
                                )}

                                {node.sources.length > 0 && (
                                  <div>
                                    <h4 className="mb-1 text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                                      Sources &amp; Crawl Timestamps
                                    </h4>
                                    <ul className="space-y-1">
                                      {node.sources.map((src, sIdx) => (
                                        <li
                                          key={`${src.url}-${sIdx}`}
                                          className="flex flex-wrap items-center justify-between gap-2 rounded border border-[var(--border-subtle)] bg-[var(--surface-1)]/60 px-2.5 py-1.5"
                                        >
                                          <a
                                            href={src.url}
                                            target="_blank"
                                            rel="noreferrer"
                                            className="inline-flex min-w-0 items-center gap-1 font-medium text-[var(--accent-soft)] hover:underline"
                                          >
                                            <span className="truncate">
                                              {src.domain} — {src.title}
                                            </span>
                                            <ExternalLink className="size-3 shrink-0" />
                                          </a>
                                          <span className="font-mono-tabular text-[10px] text-[var(--text-muted)]">
                                            pub {src.published_at} · crawled{" "}
                                            {src.crawled_at}
                                          </span>
                                        </li>
                                      ))}
                                    </ul>
                                  </div>
                                )}
                              </div>
                            )}
                          </motion.li>
                        );
                      })}
                    </AnimatePresence>
                  </ul>
                  <PaginationControls
                    page={nodePage}
                    pageSize={NODE_PAGE_SIZE}
                    totalItems={filteredNodes.length}
                    onPageChange={setNodePage}
                    itemLabel="nodes"
                  />
                </div>
              )}
            </div>
          </div>
        )}

        {activeTab === "acquired" && (
          <section aria-label="Acquired feed items" className="space-y-3">
            <div className="flex flex-wrap items-end justify-between gap-3">
              <div>
                <h3 className="text-sm font-medium text-[var(--text-primary)]">Acquired feed items</h3>
                <p className="mt-0.5 text-xs text-[var(--text-muted)]">
                  Browse stored URL records and processing outcomes. Payload text stays collapsed unless explicitly requested by a tool.
                </p>
              </div>
              {acquiredArticlesPage && (
                <span className="font-mono-tabular text-[11px] text-[var(--text-muted)]">
                  {acquiredArticlesPage.items.length} loaded · bounded page of {acquiredArticlesPage.limit}
                </span>
              )}
            </div>
            <form
              className="flex flex-wrap items-center gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/50 p-2"
              onSubmit={(event) => {
                event.preventDefault();
                setArticleCursors([null]);
                onLoadAcquiredArticles?.({
                  status: articleStatus === "all" ? undefined : articleStatus,
                  query: articleQuery.trim() || undefined,
                });
              }}
            >
              <label className="sr-only" htmlFor="acquired-status-filter">Processing status</label>
              <select
                id="acquired-status-filter"
                value={articleStatus}
                onChange={(event) => setArticleStatus(event.target.value)}
                className="h-8 rounded-md border border-[var(--border-default)] bg-[var(--bg-base)] px-2 text-xs text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)]"
              >
                <option value="all">All processing states</option>
                {["pending", "processing", "processed", "failed", "rejected", "legacy_unknown"].map((status) => (
                  <option key={status} value={status}>{status.replaceAll("_", " ")}</option>
                ))}
              </select>
              <label className="sr-only" htmlFor="acquired-query-filter">Search acquired items</label>
              <div className="flex h-8 min-w-[180px] flex-1 items-center gap-2 rounded-md border border-[var(--border-default)] bg-[var(--bg-base)] px-2">
                <Search className="size-3.5 shrink-0 text-[var(--text-muted)]" />
                <input
                  id="acquired-query-filter"
                  value={articleQuery}
                  onChange={(event) => setArticleQuery(event.target.value)}
                  placeholder="Search title, URL, or feed"
                  className="min-w-0 flex-1 bg-transparent text-xs text-[var(--text-primary)] outline-none placeholder:text-[var(--text-muted)]"
                />
              </div>
              <button
                type="submit"
                disabled={acquiredArticlesLoading || !onLoadAcquiredArticles}
                className="inline-flex h-8 items-center gap-1.5 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-2)] px-3 text-xs text-[var(--text-primary)] hover:border-[var(--border-default)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)] disabled:opacity-50"
              >
                {acquiredArticlesLoading && <LoaderCircle className="size-3.5 animate-spin" />}
                Apply filters
              </button>
            </form>
            {acquiredArticlesError ? (
              <div role="alert" className="rounded-lg border border-[var(--status-warning)]/40 bg-[var(--status-warning)]/5 p-4 text-xs text-[var(--text-secondary)]">
                <p>{acquiredArticlesError}</p>
                <button type="button" onClick={() => onLoadAcquiredArticles?.()} className="mt-2 rounded border border-[var(--border-subtle)] px-2.5 py-1 text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)]">Retry</button>
              </div>
            ) : acquiredArticlesLoading ? (
              <div role="status" className="space-y-2">
                {[0, 1, 2].map((item) => <div key={item} className="h-16 animate-pulse rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60" />)}
                <span className="sr-only">Loading acquired items</span>
              </div>
            ) : !acquiredArticlesPage || acquiredArticlesPage.items.length === 0 ? (
              <EmptyState compact icon={<Database className="size-4" />} title="No acquired records in this view" description="Try another processing state or search term." />
            ) : (
              <>
                <ul className="space-y-2">
                  {acquiredArticlesPage.items.map((article) => (
                    <li key={article.url_hash} className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/50 p-3">
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div className="min-w-0 flex-1">
                          <a href={article.url} target="_blank" rel="noreferrer" className="inline-flex max-w-full items-center gap-1 text-xs font-medium text-[var(--accent-soft)] hover:underline">
                            <span className="truncate">{article.title || article.url}</span>
                            <ExternalLink className="size-3 shrink-0" />
                          </a>
                          <p className="mt-1 truncate font-mono text-[10px] text-[var(--text-muted)]">{article.feed_id} · {article.category || "uncategorized"} · acquired {article.crawled_at}</p>
                        </div>
                        <Badge variant={article.processing_status === "processed" ? "success" : article.processing_status === "failed" ? "warning" : "neutral"}>
                          {article.processing_status.replaceAll("_", " ")}
                        </Badge>
                      </div>
                      <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[10px] text-[var(--text-muted)]">
                        <span>{article.has_payload ? `${article.raw_summary_length.toLocaleString()} payload characters` : "No stored payload"}</span>
                        <span>{article.attempt_count} processing attempts</span>
                        {article.canonical_node_ids.length > 0 && <span>Canonical nodes: {article.canonical_node_ids.join(", ")}</span>}
                      </div>
                      {article.processing_error && <p className="mt-2 break-words text-[11px] text-[var(--status-warning)]">{article.processing_error}</p>}
                    </li>
                  ))}
                </ul>
                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-subtle)] pt-3">
                  <span className="font-mono-tabular text-[11px] text-[var(--text-muted)]">Cursor page {articleCursors.length}</span>
                  <div className="flex gap-2">
                    <button type="button" onClick={loadPreviousArticles} disabled={articleCursors.length < 2 || acquiredArticlesLoading} className="rounded border border-[var(--border-subtle)] px-2.5 py-1 text-xs text-[var(--text-secondary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)] disabled:opacity-40">Previous</button>
                    <button type="button" onClick={loadNextArticles} disabled={!acquiredArticlesPage.has_more || acquiredArticlesLoading} className="rounded border border-[var(--border-subtle)] px-2.5 py-1 text-xs text-[var(--text-secondary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)] disabled:opacity-40">Next</button>
                  </div>
                </div>
              </>
            )}
          </section>
        )}

        {activeTab === "archived" && (
          <section aria-label="Archived knowledge" className="space-y-3">
            <div className="flex flex-wrap items-end justify-between gap-2">
              <div>
                <h3 className="text-sm font-medium text-[var(--text-primary)]">Archived knowledge</h3>
                <p className="mt-0.5 text-xs text-[var(--text-muted)]">Archive is reversible. Restored nodes re-enter active browsing and can be reconciled into the search index.</p>
              </div>
              <button type="button" onClick={() => { setArchivedCursors([null]); onLoadArchivedNodes?.(); }} disabled={archivedNodesLoading || !onLoadArchivedNodes} className="inline-flex h-8 items-center gap-1.5 rounded-md border border-[var(--border-subtle)] px-2.5 text-xs text-[var(--text-secondary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)] disabled:opacity-50">
                <RefreshCw className={cn("size-3.5", archivedNodesLoading && "animate-spin")} /> Refresh
              </button>
            </div>
            {archivedNodesError ? (
              <div role="alert" className="rounded-lg border border-[var(--status-warning)]/40 p-4 text-xs text-[var(--text-secondary)]">
                <p>{archivedNodesError}</p>
                <button type="button" onClick={() => onLoadArchivedNodes?.()} className="mt-2 rounded border border-[var(--border-subtle)] px-2.5 py-1 text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)]">Retry</button>
              </div>
            ) : archivedNodesLoading ? (
              <div role="status" className="space-y-2">
                {[0, 1].map((item) => <div key={item} className="h-20 animate-pulse rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60" />)}
                <span className="sr-only">Loading archived knowledge</span>
              </div>
            ) : !archivedNodesPage || archivedNodesPage.items.length === 0 ? (
              <EmptyState compact icon={<Archive className="size-4" />} title="No archived knowledge in this view" description="Archived records will remain available here for review and restoration." />
            ) : (
              <>
                <ul className="space-y-2">
                  {archivedNodesPage.items.map((node) => (
                    <li key={node.id} className="flex flex-wrap items-start justify-between gap-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/50 p-3">
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Badge variant="neutral">{node.lifecycle_class || "unclassified"}</Badge>
                          <Badge variant="neutral">{CATEGORY_LABELS[node.category] || node.category}</Badge>
                          {node.is_protected && <Badge variant="success">protected</Badge>}
                          {node.is_pinned && <Badge variant="accent">pinned</Badge>}
                        </div>
                        <h4 className="mt-1.5 break-words text-xs font-medium text-[var(--text-primary)]">{node.title}</h4>
                        <p className="mt-1 line-clamp-2 text-xs text-[var(--text-secondary)]">{node.summary}</p>
                        <p className="mt-1 font-mono-tabular text-[10px] text-[var(--text-muted)]">Confidence {Math.round(node.confidence * 100)}% · {node.sources.length} source references · updated {node.last_updated}</p>
                      </div>
                      <button type="button" disabled={!onRestoreNode} onClick={() => { setArchivedCursors([null]); onRestoreNode?.(node.id); }} className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 text-xs text-[var(--text-primary)] hover:border-[var(--accent-signal)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)] disabled:opacity-50">
                        <RotateCcw className="size-3.5" /> Restore
                      </button>
                    </li>
                  ))}
                </ul>
                <div className="flex items-center justify-between border-t border-[var(--border-subtle)] pt-3">
                  <span className="font-mono-tabular text-[11px] text-[var(--text-muted)]">Cursor page {archivedCursors.length}</span>
                  <div className="flex gap-2">
                    <button type="button" onClick={loadPreviousArchivedNodes} disabled={archivedCursors.length < 2 || archivedNodesLoading} className="rounded border border-[var(--border-subtle)] px-2.5 py-1 text-xs text-[var(--text-secondary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)] disabled:opacity-40">Previous</button>
                    <button type="button" onClick={loadNextArchivedNodes} disabled={!archivedNodesPage.has_more || archivedNodesLoading} className="rounded border border-[var(--border-subtle)] px-2.5 py-1 text-xs text-[var(--text-secondary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)] disabled:opacity-40">Next</button>
                  </div>
                </div>
              </>
            )}
          </section>
        )}

        {activeTab === "clis" && (
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
            {/* CLI Registry & Quick Runner */}
            <div className="space-y-3 lg:col-span-6">
              <div className="flex items-center justify-between">
                <h3 className="flex items-center gap-1.5 text-xs font-medium text-[var(--text-secondary)]">
                  <Terminal className="size-3.5" strokeWidth={1.5} />
                  <span>Friday Suite CLIs &amp; Live Status</span>
                </h3>
                <span className="font-mono-tabular text-[11px] text-[var(--text-muted)]">
                  {(intel?.clis ?? []).filter((c) => c.installed).length}/
                  {(intel?.clis ?? []).length} ready
                </span>
              </div>

              <div className="overflow-x-auto rounded-lg border border-[var(--border-subtle)]">
                <table className="w-full min-w-[420px] text-left text-xs">
                  <thead className="border-b border-[var(--border-subtle)] bg-[var(--bg-base)] text-[11px] text-[var(--text-muted)]">
                    <tr>
                      <th className="px-3 py-2 font-medium">CLI</th>
                      <th className="px-3 py-2 font-medium">Status</th>
                      <th className="px-3 py-2 font-medium">Last Run</th>
                      <th className="px-3 py-2 text-right font-medium">Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border-subtle)]">
                    {(intel?.clis ?? []).map((cli) => {
                      const canRun = RUNNABLE_CLIS.has(cli.name) && cli.installed;
                      const isRunning = runningCli === cli.name;
                      return (
                        <tr
                          key={cli.name}
                          className="bg-[var(--bg-base)]/40 hover:bg-[var(--surface-2)]/40"
                        >
                          <td className="px-3 py-2">
                            <span className="font-mono font-medium text-[var(--text-primary)]">
                              {cli.name}
                            </span>
                            <p className="truncate text-[10px] text-[var(--text-muted)] max-w-[180px]">
                              {cli.summary}
                            </p>
                          </td>
                          <td className="px-3 py-2">
                            <Badge
                              variant={
                                cli.status === "error"
                                  ? "warning"
                                  : cli.installed
                                    ? "success"
                                    : "neutral"
                              }
                            >
                              {cli.installed ? cli.status : "missing"}
                            </Badge>
                          </td>
                          <td className="px-3 py-2 font-mono-tabular text-[11px] text-[var(--text-secondary)]">
                            {cli.last_run_at
                              ? `${cli.duration_ms ?? 0}ms`
                              : "Standby"}
                          </td>
                          <td className="px-3 py-2 text-right">
                            {canRun ? (
                              <button
                                type="button"
                                onClick={() => onRunCli(cli.name)}
                                disabled={runningCli !== null}
                                className="inline-flex items-center gap-1 rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2 py-1 text-[11px] text-[var(--text-primary)] hover:border-[var(--border-default)] disabled:opacity-45"
                              >
                                <Play className="size-3" />
                                <span>{isRunning ? "..." : "Run"}</span>
                              </button>
                            ) : (
                              <span className="text-[11px] text-[var(--text-muted)]">
                                Agent/Tool
                              </span>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              {cliOutput && (
                <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-3 text-xs">
                  <div className="mb-1 flex items-center justify-between font-mono text-[11px]">
                    <span className="text-[var(--text-primary)]">
                      $ {cliOutput.cli}
                    </span>
                    <Badge variant={cliOutput.ok ? "success" : "warning"}>
                      {cliOutput.ok ? "OK" : "Error"}
                    </Badge>
                  </div>
                  <pre className="max-h-32 overflow-auto whitespace-pre-wrap font-mono text-[11px] text-[var(--text-secondary)]">
                    {cliOutput.output}
                  </pre>
                </div>
              )}
            </div>

            {/* Feed Sources & Circuit Breakers */}
            <div className="space-y-3 lg:col-span-6">
              <div className="flex items-center justify-between">
                <h3 className="flex items-center gap-1.5 text-xs font-medium text-[var(--text-secondary)]">
                  <ShieldCheck className="size-3.5" strokeWidth={1.5} />
                  <span>Feed Sources &amp; Circuit Breakers</span>
                </h3>
                <span className="font-mono-tabular text-[11px] text-[var(--text-muted)]">
                  Auto-cooldown after 3 fails
                </span>
              </div>

              <div className="overflow-x-auto rounded-lg border border-[var(--border-subtle)]">
                <table className="w-full min-w-[420px] text-left text-xs">
                  <thead className="border-b border-[var(--border-subtle)] bg-[var(--bg-base)] text-[11px] text-[var(--text-muted)]">
                    <tr>
                      <th className="px-3 py-2 font-medium">Feed</th>
                      <th className="px-3 py-2 font-medium">Trust</th>
                      <th className="px-3 py-2 font-medium">State</th>
                      <th className="px-3 py-2 text-right font-medium">Items</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border-subtle)]">
                    {pagedFeeds.map((feed) => (
                      <tr
                        key={feed.feed_id}
                        className="bg-[var(--bg-base)]/40 hover:bg-[var(--surface-2)]/40"
                      >
                        <td className="px-3 py-2">
                          <div className="font-medium text-[var(--text-primary)]">
                            {feed.label}
                          </div>
                          <div className="truncate font-mono text-[10px] text-[var(--text-muted)]">
                            {feed.category}
                            {feed.last_error ? ` · ${feed.last_error}` : ""}
                          </div>
                        </td>
                        <td className="px-3 py-2 font-mono-tabular text-[var(--text-secondary)]">
                          {Math.round(feed.trust_score * 100)}%
                        </td>
                        <td className="px-3 py-2">
                          <Badge
                            variant={
                              feed.last_status === "ok"
                                ? "success"
                                : feed.last_status === "cooldown" ||
                                    feed.last_status === "error"
                                  ? "warning"
                                  : "neutral"
                            }
                          >
                            {feed.last_status}
                          </Badge>
                        </td>
                        <td className="px-3 py-2 text-right font-mono-tabular text-[var(--text-secondary)]">
                          {feed.items_total}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <PaginationControls
                page={feedPage}
                pageSize={FEED_PAGE_SIZE}
                totalItems={feeds.length}
                onPageChange={setFeedPage}
                itemLabel="feeds"
              />
            </div>
          </div>
        )}

        {activeTab === "guardrails" && (
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
            {/* Watchlists */}
            <div className="space-y-3 lg:col-span-7">
              <div className="flex items-center justify-between">
                <h3 className="flex items-center gap-1.5 text-xs font-medium text-[var(--text-secondary)]">
                  <BellRing className="size-3.5" strokeWidth={1.5} />
                  <span>Personal Watchlists &amp; Alert Triggers</span>
                </h3>
              </div>

              <form
                onSubmit={handleAddWatchlist}
                className="flex flex-wrap items-center gap-2"
              >
                <input
                  type="text"
                  value={watchLabel}
                  onChange={(e) => setWatchLabel(e.target.value)}
                  placeholder="Watch label (e.g. RTX 5070 IDR Drop)"
                  className="h-8 w-full min-w-0 rounded-md border border-[var(--border-default)] bg-[var(--bg-base)] px-2.5 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-signal)] focus:outline-none sm:min-w-[160px] sm:flex-1"
                />
                <input
                  type="text"
                  value={watchPattern}
                  onChange={(e) => setWatchPattern(e.target.value)}
                  placeholder="Regex / keywords (rtx|5070|discount)"
                  className="h-8 w-full min-w-0 rounded-md border border-[var(--border-default)] bg-[var(--bg-base)] px-2.5 font-mono text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-signal)] focus:outline-none sm:min-w-[160px] sm:flex-1"
                />
                <button
                  type="submit"
                  disabled={!watchLabel.trim() || !watchPattern.trim()}
                  className="inline-flex h-8 items-center gap-1 rounded-md border border-[var(--border-default)] bg-[var(--surface-2)] px-3 text-xs font-medium text-[var(--text-primary)] disabled:opacity-45"
                >
                  <Plus className="size-3.5" />
                  <span>Add Watch</span>
                </button>
              </form>

              <ul className="divide-y divide-[var(--border-subtle)] rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/50">
                {(intel?.watchlists ?? []).map((wl) => {
                  const enabled = wl.enabled === 1;
                  return (
                    <li
                      key={wl.id}
                      className="flex items-start justify-between gap-3 px-3.5 py-2.5 text-xs"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-2">
                          <span className="font-medium text-[var(--text-primary)]">
                            {wl.label}
                          </span>
                          <Badge variant="neutral">{wl.kind}</Badge>
                          {wl.trigger_count > 0 && (
                            <Badge variant="warning">
                              {wl.trigger_count}× hit
                            </Badge>
                          )}
                        </div>
                        <p className="mt-0.5 truncate font-mono text-[11px] text-[var(--text-muted)]">
                          {wl.pattern}
                          {wl.threshold !== null ? ` (threshold: ${wl.threshold})` : ""}
                        </p>
                        {wl.last_hit_summary && (
                          <p className="mt-1 text-[11px] text-[#fcd34d]">
                            {wl.last_triggered}: {wl.last_hit_summary}
                          </p>
                        )}
                      </div>
                      <button
                        type="button"
                        onClick={() => onToggleWatchlist(wl.id, !enabled)}
                        className={cn(
                          "shrink-0 rounded border px-2.5 py-1 text-[11px] font-medium transition-colors",
                          enabled
                            ? "border-[var(--status-success)]/50 bg-[var(--status-success)]/15 text-[#86efac]"
                            : "border-[var(--border-subtle)] text-[var(--text-muted)]",
                        )}
                      >
                        {enabled ? "Active" : "Muted"}
                      </button>
                    </li>
                  );
                })}
              </ul>
            </div>

            {/* Batch History & Rollback */}
            <div className="space-y-3 lg:col-span-5">
              <div className="flex items-center justify-between">
                <h3 className="flex items-center gap-1.5 text-xs font-medium text-[var(--text-secondary)]">
                  <CheckCircle2 className="size-3.5" strokeWidth={1.5} />
                  <span>Crawl Batches &amp; Snapshot Rollback</span>
                </h3>
              </div>

              {(intel?.batches ?? []).length === 0 ? (
                <EmptyState
                  compact
                  icon={<RotateCcw className="size-4" strokeWidth={1.5} />}
                  title="No crawl batches yet"
                  description="Each crawl creates a backup snapshot and tagged batch ID so any bad update can be undone in one click."
                />
              ) : (
                <div className="space-y-3">
                  <ul className="divide-y divide-[var(--border-subtle)] rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/50">
                    {pagedBatches.map((b) => (
                    <li
                      key={b.batch_id}
                      className="flex items-center justify-between gap-2 px-3 py-2.5 text-xs"
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5">
                          <span className="truncate font-mono text-[11px] text-[var(--text-primary)]">
                            {b.batch_id}
                          </span>
                          <Badge
                            variant={
                              b.status === "completed"
                                ? "success"
                                : b.status === "rolled_back"
                                  ? "neutral"
                                  : "warning"
                            }
                          >
                            {b.status}
                          </Badge>
                        </div>
                        <p className="mt-0.5 font-mono-tabular text-[11px] text-[var(--text-muted)]">
                          {b.started_at} · scan {b.scanned_count} · merge{" "}
                          {b.merged_count} · new {b.created_count}
                        </p>
                      </div>
                      {b.status === "completed" && (
                        <button
                          type="button"
                          onClick={() => onRollbackBatch(b.batch_id)}
                          className="shrink-0 rounded border border-[var(--border-subtle)] px-2 py-1 text-[11px] text-[var(--text-secondary)] hover:border-[var(--status-warning)] hover:text-[#fcd34d]"
                        >
                          Undo
                        </button>
                      )}
                    </li>
                    ))}
                  </ul>
                  <PaginationControls
                    page={batchPage}
                    pageSize={BATCH_PAGE_SIZE}
                    totalItems={batches.length}
                    onPageChange={setBatchPage}
                    itemLabel="batches"
                  />
                </div>
              )}
            </div>
          </div>
        )}
      </div>
    </motion.section>
  );
}

export default IntelOperationsPanel;
