import * as React from "react";
import { motion } from "motion/react";
import {
  Activity,
  Archive,
  BellRing,
  Check,
  ChevronDown,
  Clock,
  Cpu,
  ExternalLink,
  GitCommitHorizontal,
  MessageSquare,
  Network,
  Newspaper,
  Pin,
  RefreshCw,
  ShieldAlert,
  Sparkles,
} from "lucide-react";

import { KnowledgeReviewPanel } from "@/components/intel/KnowledgeReviewPanel";
import { AiLandscapePanel } from "@/components/intel/AiLandscapePanel";
import { appendPinboardCard } from "@/components/chat/PinboardView";
import { IntelOperationsPanel } from "@/components/situation/IntelOperationsPanel";
import { Badge } from "@/components/ui/badge";
import { EditorialPageHeader } from "@/components/ui/editorial-header";
import {
  CategoryExplorer,
  FilterPopover,
  SavedViewsControl,
  SmartFilterBar,
  useSavedViews,
  type ActiveFilterToken,
  type CategoryGroup,
} from "@/components/filters";
import { EmptyState } from "@/components/ui/empty-state";
import { KeyValueStrip } from "@/components/ui/key-value-strip";
import { PaginationControls } from "@/components/ui/pagination-controls";
import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import type { IntelOperationsController } from "@/hooks/useIntelOperations";
import { nexusApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { CanonicalIntelNode, LiveMarketsResponse } from "@/types/nexus";

export interface IntelFeedViewProps {
  intelOps: IntelOperationsController;
  onOpenGraph: () => void;
  onAskFriday?: (prompt: string) => void;
}

type FeedTab = "briefings" | "ai_landscape" | "bom" | "review" | "ops";

const CATEGORY_OPTIONS: readonly { key: string; label: string }[] = [
  { key: "all", label: "All Topics" },
  { key: "indonesia_politics", label: "Indonesia Politics" },
  { key: "crypto", label: "Crypto" },
  { key: "gold_markets", label: "Gold & Emas" },
  { key: "silicon", label: "Silicon & RAM/SSD" },
  { key: "ai_ml", label: "AI & Models" },
  { key: "personal_audio", label: "Personal Audio & IEMs" },
  { key: "monitors_displays", label: "Monitors & Displays" },
  { key: "smartphones_apple", label: "Smartphones & Apple" },
  { key: "laptops_computing", label: "Laptops & Computing" },
  { key: "infra_security", label: "Infra & CVEs" },
  { key: "dev_tools", label: "Dev Tools & OSS" },
  { key: "campus", label: "Campus UNDIRA" },
  { key: "gaming", label: "Gaming" },
  { key: "weather_commute", label: "Weather & Commute" },
  { key: "indonesia_tech", label: "Indonesia Tech & IDR" },
];

const INTEL_TOPIC_FAMILIES: readonly {
  id: string;
  label: string;
  tone: "cobalt" | "teal" | "mustard" | "coral";
  keys: readonly string[];
}[] = [
  {
    id: "ai_dev",
    label: "AI & Software",
    tone: "cobalt",
    keys: ["ai_ml", "dev_tools", "infra_security"],
  },
  {
    id: "hardware",
    label: "Hardware & Devices",
    tone: "teal",
    keys: ["silicon", "laptops_computing", "monitors_displays", "smartphones_apple", "personal_audio", "gaming"],
  },
  {
    id: "markets",
    label: "Macro & Markets",
    tone: "mustard",
    keys: ["gold_markets", "crypto", "indonesia_tech", "indonesia_politics"],
  },
  {
    id: "life",
    label: "Campus & Life",
    tone: "coral",
    keys: ["campus", "weather_commute"],
  },
];

const IS_JSDOM =
  typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent);

const STATUS_OPTIONS: readonly {
  key: "all" | "verified" | "candidate" | "contested";
  label: string;
}[] = [
  { key: "all", label: "All Status" },
  { key: "verified", label: "Verified" },
  { key: "candidate", label: "Candidate" },
  { key: "contested", label: "Contested" },
];

const PAGE_SIZE = 6;

function badgeForStatus(
  status: CanonicalIntelNode["status"],
): "success" | "accent" | "warning" | "neutral" {
  if (status === "verified") return "success";
  if (status === "contested") return "warning";
  if (status === "candidate") return "accent";
  return "neutral";
}

function badgeForVerdict(verdict: string): "success" | "warning" | "accent" | "neutral" {
  const lower = verdict.toLowerCase();
  if (lower.includes("buy") || lower.includes("favorable")) return "success";
  if (lower.includes("hold") || lower.includes("supply")) return "warning";
  if (lower.includes("active")) return "accent";
  return "neutral";
}

function getTodayWibPrefix(): string {
  try {
    return new Intl.DateTimeFormat("en-CA", {
      timeZone: "Asia/Jakarta",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).format(new Date());
  } catch {
    return new Date().toISOString().slice(0, 10);
  }
}

export function IntelFeedView({
  intelOps,
  onOpenGraph,
  onAskFriday,
}: IntelFeedViewProps) {
  const reducedMotion = usePrefersReducedMotion();
  const [activeTab, setActiveTab] = React.useState<FeedTab>("briefings");
  const [searchQuery, setSearchQuery] = React.useState("");
  const [categoryFilter, setCategoryFilter] = React.useState("all");
  const [statusFilter, setStatusFilter] = React.useState<
    "all" | "verified" | "candidate" | "contested"
  >("all");
  const [todayOnly, setTodayOnly] = React.useState(false);
  const [recentTopics, setRecentTopics] = React.useState<string[]>([]);
  const {
    views: savedIntelViews,
    saveView: saveIntelView,
    deleteView: deleteIntelView,
  } = useSavedViews<{
    searchQuery: string;
    categoryFilter: string;
    statusFilter: "all" | "verified" | "candidate" | "contested";
    todayOnly: boolean;
  }>("intel-feed");

  const handleSelectTopic = React.useCallback((key: string) => {
    setCategoryFilter(key);
    if (key !== "all") {
      setRecentTopics((prev) => [key, ...prev.filter((k) => k !== key)].slice(0, 4));
    }
  }, []);
  const [showDigest, setShowDigest] = React.useState(false);
  const [showPipeline, setShowPipeline] = React.useState(false);
  const [customTopic, setCustomTopic] = React.useState("");
  const [page, setPage] = React.useState(1);
  const [linkedIds, setLinkedIds] = React.useState<Record<number, boolean>>({});
  const [pinnedIds, setPinnedIds] = React.useState<Record<number, boolean>>({});
  const [markets, setMarkets] = React.useState<LiveMarketsResponse | null>(null);
  const [marketsLoading, setMarketsLoading] = React.useState(false);
  const [pendingReviewCount, setPendingReviewCount] = React.useState(0);

  React.useEffect(() => {
    let active = true;
    nexusApi
      .getKnowledgeCurationInventory()
      .then((inv) => {
        if (active) setPendingReviewCount(inv.review_queue.pending_total);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, []);

  const loadMarkets = React.useCallback(async (force = false) => {
    setMarketsLoading(true);
    try {
      const res = await nexusApi.fetchLiveMarkets(force);
      setMarkets(res);
    } catch {
      // keep existing markets cleanly
    } finally {
      setMarketsLoading(false);
    }
  }, []);

  React.useEffect(() => {
    if (IS_JSDOM) return;
    void loadMarkets(false);
  }, [loadMarkets]);

  const {
    intelStatus,
    acquiredArticlesPage,
    acquiredArticlesLoading,
    acquiredArticlesError,
    archivedNodesPage,
    archivedNodesLoading,
    archivedNodesError,
    intelCrawling,
    runningCli,
    cliOutput,
    loadIntelStatus,
    triggerCrawl,
    crawlTopic,
    updateNodeStatus,
    linkNodeEdge,
    rollbackBatch,
    maintainDb,
    loadAcquiredArticles,
    loadArchivedNodes,
    restoreNode,
    updateNodePin,
    updateNodeProtection,
    updateCategoryProtection,
    updateCategoryLifecycle,
    toggleScheduler,
    refreshDigest,
    refreshBom,
    updateBomTargetBudget,
    createWatchlist,
    toggleWatchlist,
    runCli,
  } = intelOps;

  const [editingBomId, setEditingBomId] = React.useState<string | null>(null);
  const [editingBudget, setEditingBudget] = React.useState("");

  const formatIdr = (val?: number | null) => {
    if (!val || val <= 0) return "—";
    return `Rp ${val.toLocaleString("id-ID")}`;
  };

  const progress = intelStatus?.progress;
  const guard = intelStatus?.guard;
  const nodes = intelStatus?.nodes ?? [];
  const feeds = intelStatus?.feeds ?? [];
  const batches = intelStatus?.batches ?? [];
  const watchlists = intelStatus?.watchlists ?? [];
  const alerts = intelStatus?.alerts ?? [];
  const bomTargets = intelStatus?.hardware_targets ?? [];
  const digest = intelStatus?.digest;

  const isLearning =
    intelCrawling ||
    progress?.state === "preflight" ||
    progress?.state === "crawling" ||
    progress?.state === "synthesizing" ||
    progress?.state === "consolidating";

  const latestBatch = batches[0] ?? null;
  const todayPrefix = React.useMemo(() => getTodayWibPrefix(), []);

  const categoryCounts = React.useMemo(() => {
    const map: Record<string, number> = { all: nodes.length };
    for (const node of nodes) {
      map[node.category] = (map[node.category] ?? 0) + 1;
    }
    return map;
  }, [nodes]);

  const filteredNodes = React.useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return nodes.filter((n) => {
      if (categoryFilter !== "all" && n.category !== categoryFilter) {
        return false;
      }
      if (statusFilter !== "all" && n.status !== statusFilter) {
        return false;
      }
      if (
        todayOnly &&
        !String(n.last_updated || "").startsWith(todayPrefix) &&
        !String(n.first_seen || "").startsWith(todayPrefix)
      ) {
        return false;
      }
      if (!q) return true;
      const haystack = [
        n.title,
        n.summary,
        n.personal_relevance,
        n.topic_key,
        ...n.related_entities,
        ...n.key_facts.map((kf) => kf.fact),
        ...n.sources.map((s) => `${s.domain} ${s.title}`),
      ]
        .join(" ")
        .toLowerCase();
      return haystack.includes(q);
    });
  }, [categoryFilter, nodes, searchQuery, statusFilter, todayOnly, todayPrefix]);

  React.useEffect(() => {
    setPage(1);
  }, [searchQuery, categoryFilter, statusFilter, todayOnly]);

  const totalPages = Math.max(1, Math.ceil(filteredNodes.length / PAGE_SIZE));
  const safePage = Math.min(page, totalPages);
  const pagedNodes = React.useMemo(() => {
    const start = (safePage - 1) * PAGE_SIZE;
    return filteredNodes.slice(start, start + PAGE_SIZE);
  }, [filteredNodes, safePage]);

  const healthyFeedCount = React.useMemo(
    () =>
      feeds.filter((f) => f.last_status === "ok" || f.last_status === "ready")
        .length,
    [feeds],
  );

  const handleCustomTopicSubmit = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const q = customTopic.trim();
    if (!q || isLearning) return;
    setCustomTopic("");
    void crawlTopic(q, categoryFilter === "all" ? undefined : categoryFilter);
  };

  return (
    <div className="aoi-page-shell">
      {/* Unboxed Editorial Masthead */}
      <EditorialPageHeader
        tone="coral"
        eyebrow="INTELLIGENCE · AUTONOMOUS RESEARCH & BRIEFINGS"
        title="Intel Feed & Autonomous Learning"
        subtitle="Grounded briefings, hardware radar, knowledge curation, and crawler operations with citations and rollback."
        meta={
          <>
            <Badge
              variant={
                isLearning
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
                  isLearning
                    ? "animate-ping bg-[var(--accent-signal)]"
                    : guard?.level === "critical"
                      ? "bg-[var(--status-danger)]"
                      : "bg-[var(--status-success)]",
                )}
              />
              {isLearning
                ? `Learning Now (${progress?.percent ?? 0}%)`
                : progress?.auto_scheduler
                  ? "Auto 30m: Active"
                  : "Standby · Ready"}
            </Badge>
            <span className="font-mono-tabular">
              {progress?.stage || "Standby"}
              {progress?.active_feed ? ` · ${progress.active_feed}` : ""}
            </span>
          </>
        }
        actions={
          <>
            <button
              type="button"
              onClick={() =>
                void toggleScheduler(!(progress?.auto_scheduler ?? false))
              }
              className={cn(
                "inline-flex h-9 items-center gap-1.5 rounded-lg border px-3 text-xs font-medium transition-all duration-150 active:scale-[0.98]",
                progress?.auto_scheduler
                  ? "border-[var(--accent-signal)]/60 bg-[var(--accent-signal)]/15 text-[var(--text-primary)]"
                  : "border-[var(--border-subtle)] bg-[var(--surface-1)] text-[var(--text-secondary)] hover:border-[var(--border-default)] hover:text-[var(--text-primary)]",
              )}
            >
              <Activity className="size-3.5" strokeWidth={1.5} />
              <span>
                {progress?.auto_scheduler ? "Auto 30m: On" : "Auto 30m: Off"}
              </span>
            </button>

            <button
              type="button"
              onClick={() =>
                void triggerCrawl(
                  categoryFilter === "all" ? undefined : [categoryFilter],
                )
              }
              disabled={isLearning || guard?.allow_crawl === false}
              className="aoi-btn-primary disabled:opacity-45"
            >
              <RefreshCw
                className={isLearning ? "size-3.5 animate-spin" : "size-3.5"}
                strokeWidth={1.5}
              />
              <span>{isLearning ? "Learning..." : "Learn / Crawl Now"}</span>
            </button>

            <button
              type="button"
              onClick={onOpenGraph}
              className="aoi-btn-secondary"
            >
              <Network className="size-3.5" strokeWidth={1.5} />
              <span>View Neural Graph</span>
            </button>
          </>
        }
      />

      {/* Unboxed Borderless Telemetry Strip + Expandable Pipeline */}
      <section aria-label="Live Learning Status" className="space-y-3">
        <KeyValueStrip
          items={[
            {
              label: "Knowledge Nodes",
              value: nodes.length,
              detail: `${nodes.filter((n) => n.status === "verified").length} verified`,
              tone: "success",
            },
            {
              label: "Crawler Feeds",
              value: `${healthyFeedCount}/${feeds.length}`,
              detail: latestBatch ? `${latestBatch.created_count + latestBatch.merged_count} last batch` : "Standby",
            },
            {
              label: "Resource Guard",
              value: guard?.level ?? "nominal",
              detail: guard ? `${guard.disk_free_gb} GB free · RAM ${guard.mem_available_mb ?? "?"} MB` : "—",
              tone: guard?.level === "critical" ? "danger" : guard?.level === "caution" ? "warning" : "success",
            },
            {
              label: "Morning Brief",
              value: `${digest?.total_updated_today ?? 0} today`,
              detail: progress?.next_run_at && !isLearning ? `Next ${progress.next_run_at}` : "06:30 & 18:30 WIB",
              tone: "accent",
            },
          ]}
        />

        <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
          <div className="flex flex-wrap items-center gap-2 text-[var(--text-secondary)]">
            {guard && guard.reasons.length > 0 && (
              <span className="font-mono text-amber-600 dark:text-amber-300">· {guard.reasons[0]}</span>
            )}
            <button
              type="button"
              onClick={() => setShowDigest((prev) => !prev)}
              aria-expanded={showDigest}
              className="inline-flex h-7 items-center gap-1.5 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2.5 text-[11px] font-medium text-[var(--accent-soft)] hover:border-[var(--border-default)]"
            >
              <Sparkles className="size-3" />
              <span>{showDigest ? "Hide Morning Brief" : "Open Morning Brief"}</span>
            </button>
          </div>
          <button
            type="button"
            onClick={() => setShowPipeline((prev) => !prev)}
            aria-expanded={isLearning || showPipeline}
            className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 text-[11px] text-[var(--text-secondary)] hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
          >
            <span>{isLearning || showPipeline ? "Hide Pipeline" : "Pipeline"}</span>
            <ChevronDown className={cn("size-3 transition-transform", (isLearning || showPipeline) && "rotate-180")} />
          </button>
        </div>

        {(isLearning || showPipeline) && (
          <div className="space-y-2.5 border-t border-[var(--border-subtle)] pt-3">
            <div className="flex flex-wrap items-center justify-between gap-2 font-mono-tabular text-[11px] text-[var(--text-muted)]">
              <span>
                {progress?.last_summary
                  ? `Last cycle (${progress.finished_at ?? "completed"}): ${progress.last_summary}`
                  : "Click 'Learn / Crawl Now' or enable Auto 30m to start autonomous learning."}
              </span>
              <span>
                {isLearning ? `${progress?.percent ?? 0}% · ` : ""}
                scanned {progress?.scanned ?? 0} · new {progress?.created ?? 0} · merged{" "}
                {progress?.merged ?? 0} · rejected {progress?.rejected ?? 0}
              </span>
            </div>
            <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-4">
              {(
                [
                  { id: "preflight", label: "1. Guard & Preflight" },
                  { id: "crawling", label: "2. Crawl Feeds & Web" },
                  { id: "synthesizing", label: "3. LLM Synthesize" },
                  { id: "consolidating", label: "4. Merge & Verify" },
                ] as const
              ).map((step) => {
                const active = progress?.state === step.id;
                return (
                  <div
                    key={step.id}
                    className={cn(
                      "rounded-md border px-2.5 py-1.5 text-[11px] font-medium transition-colors",
                      active
                        ? "border-[var(--accent-signal)] bg-[var(--accent-signal)]/15 text-[var(--text-primary)]"
                        : "border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-muted)]",
                    )}
                  >
                    {step.label}
                  </div>
                );
              })}
            </div>
            <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--surface-3)]">
              <motion.div
                initial={false}
                animate={{
                  width: isLearning
                    ? `${Math.max(8, progress?.percent ?? 0)}%`
                    : progress?.state === "idle" && progress?.finished_at
                      ? "100%"
                      : "0%",
                }}
                transition={{ duration: 0.3, ease: "easeOut" }}
                className={cn(
                  "h-full rounded-full",
                  isLearning
                    ? "bg-[var(--accent-signal)]"
                    : "bg-[var(--status-success)]/70",
                )}
              />
            </div>
          </div>
        )}
      </section>

      {/* Collapsible 06:00 WIB Morning Brief Panel */}
      {showDigest && digest && (
        <section
          aria-label="Daily Intelligence Digest"
          className="surface-editorial space-y-3 p-4"
        >
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] pb-2.5">
            <div>
              <h2 className="text-sm font-medium text-[var(--text-primary)]">
                Daily Brief · {digest.digest_date}
              </h2>
              <p className="font-mono-tabular text-[11px] text-[var(--text-muted)]">
                Generated {digest.generated_at} · {digest.verified_count} verified ·{" "}
                {digest.contested_count} contested
              </p>
            </div>
            <button
              type="button"
              onClick={() => void refreshDigest()}
              className="inline-flex h-8 items-center gap-1.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2.5 text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
            >
              <RefreshCw className="size-3" />
              <span>Regenerate Brief</span>
            </button>
          </div>

          <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
            {Object.entries(digest.highlights_by_category).map(([cat, items]) => (
              <div
                key={cat}
                className="space-y-1.5 rounded-lg bg-[var(--bg-base)]/50 p-3"
              >
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium capitalize text-[var(--text-primary)]">
                    {cat.replace("_", " / ")}
                  </span>
                  <span className="font-mono-tabular text-[11px] text-[var(--text-muted)]">
                    {items.length}
                  </span>
                </div>
                <ul className="space-y-1 text-xs text-[var(--text-secondary)]">
                  {items.slice(0, 3).map((item) => (
                    <li key={item.id} className="truncate">
                      · {item.title}
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        </section>
      )}

      {/* Sub-Navigation Tabs + On-Demand Topic Research */}
      <div className="surface-editorial flex flex-col gap-3 p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div
            role="tablist"
            aria-label="Intel views"
            className="flex flex-wrap items-center gap-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-inset)] p-1"
          >
            {(
              [
                { id: "briefings", label: "Briefings & News", count: filteredNodes.length },
                { id: "ai_landscape", label: "AI Landscape", count: null },
                { id: "bom", label: "Upgrade BOM & Alerts", count: bomTargets.length },
                { id: "review", label: "Knowledge Review", count: pendingReviewCount },
                { id: "ops", label: "Operations & CLIs", count: feeds.length },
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
                    "inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 font-display text-xs font-semibold transition-all",
                    active
                      ? "border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] text-[#171717] shadow-[2px_2px_0_var(--memphis-shadow)]"
                      : "border-transparent text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                  )}
                >
                  <span>{tab.label}</span>
                  {tab.count != null && (
                    <span
                      className={cn(
                        "rounded px-1.5 py-0.5 font-mono-tabular text-[11px]",
                        active
                          ? "bg-[#171717]/10 text-[#171717]"
                          : tab.id === "review" && tab.count > 0
                            ? "bg-[var(--memphis-mustard-bg)] text-[var(--status-warning-text)]"
                            : "text-[var(--text-muted)]",
                      )}
                    >
                      {tab.count}
                    </span>
                  )}
                </button>
              );
            })}
          </div>

          <form
            onSubmit={handleCustomTopicSubmit}
            className="flex w-full min-w-0 flex-wrap items-center gap-2 sm:w-auto sm:flex-1 sm:max-w-md"
          >
            <input
              type="text"
              value={customTopic}
              onChange={(e) => setCustomTopic(e.target.value)}
              placeholder="Crawl any custom topic (e.g. DDR5 6000 price, ROCm Fedora)..."
              aria-label="Custom topic crawler input"
              className="h-9 min-w-0 flex-1 rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] px-3 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--memphis-ink-border)] focus:outline-none"
            />
            <button
              type="submit"
              disabled={!customTopic.trim() || isLearning || guard?.allow_crawl === false}
              className="aoi-btn-secondary h-9 shrink-0 px-3 text-xs disabled:opacity-45"
            >
              <Sparkles className="size-3.5 text-[var(--status-info-text)]" />
              <span>Research Topic</span>
            </button>
          </form>
        </div>

        {activeTab === "briefings" && (() => {
          const catMap = new Map(CATEGORY_OPTIONS.map((c) => [c.key, c.label]));
          const topicGroups: CategoryGroup[] = INTEL_TOPIC_FAMILIES.map((fam) => ({
            id: fam.id,
            label: fam.label,
            tone: fam.tone,
            items: fam.keys.map((k) => ({
              key: k,
              label: catMap.get(k) ?? k,
              count: categoryCounts[k] ?? 0,
              tone: fam.tone,
            })),
          }));

          const activeTokens: ActiveFilterToken[] = [];
          if (categoryFilter !== "all") {
            activeTokens.push({
              id: "topic",
              label: "Topic",
              value: catMap.get(categoryFilter) ?? categoryFilter,
              tone: "coral",
              onRemove: () => setCategoryFilter("all"),
            });
          }
          if (statusFilter !== "all") {
            activeTokens.push({
              id: "status",
              label: "Status",
              value: STATUS_OPTIONS.find((s) => s.key === statusFilter)?.label ?? statusFilter,
              tone: "teal",
              onRemove: () => setStatusFilter("all"),
            });
          }
          if (todayOnly) {
            activeTokens.push({
              id: "today",
              label: "Window",
              value: "Updated Today",
              tone: "mustard",
              onRemove: () => setTodayOnly(false),
            });
          }
          if (searchQuery.trim()) {
            activeTokens.push({
              id: "query",
              label: "Search",
              value: searchQuery.trim(),
              tone: "cobalt",
              onRemove: () => setSearchQuery(""),
            });
          }

          const clearAllBriefingFilters = () => {
            setCategoryFilter("all");
            setStatusFilter("all");
            setTodayOnly(false);
            setSearchQuery("");
          };

          const selectedTopicLabel =
            categoryFilter === "all" ? "Topics" : (catMap.get(categoryFilter) ?? categoryFilter);

          return (
            <div className="border-t border-[var(--border-subtle)] pt-3">
              <SmartFilterBar
                searchValue={searchQuery}
                onSearchChange={setSearchQuery}
                searchPlaceholder="Search news, RTX, DDR5, DeepSeek, UNDIRA, domains..."
                searchAriaLabel="Search gathered intelligence"
                activeTokens={activeTokens}
                onClearAll={clearAllBriefingFilters}
                resultCount={filteredNodes.length}
                resultLabel="briefings"
                controls={
                  <>
                    {/* Searchable Hierarchical Topic Explorer (replaces 16-chip wall) */}
                    <FilterPopover
                      label={selectedTopicLabel}
                      activeCount={categoryFilter === "all" ? 0 : 1}
                      widthClassName="w-[min(92vw,600px)]"
                    >
                      {(close) => (
                        <CategoryExplorer
                          groups={topicGroups}
                          selectedKeys={[categoryFilter]}
                          recentKeys={recentTopics}
                          allOption={{
                            key: "all",
                            label: "All Topics",
                            count: categoryCounts.all ?? nodes.length,
                          }}
                          searchPlaceholder="Search 15+ intelligence topics..."
                          onSelect={(key) => {
                            handleSelectTopic(key);
                            close();
                          }}
                        />
                      )}
                    </FilterPopover>

                    {/* Compact Segmented Status Control (4 mutually exclusive states) */}
                    <div
                      role="group"
                      aria-label="Verification status filter"
                      className="flex items-center gap-0.5 rounded-lg border border-[var(--border-default)] bg-[var(--surface-inset)] p-0.5"
                    >
                      {STATUS_OPTIONS.map((opt) => (
                        <button
                          key={opt.key}
                          type="button"
                          onClick={() => setStatusFilter(opt.key)}
                          className={cn(
                            "rounded-md px-2.5 py-1 font-mono text-[11px] font-semibold transition-all",
                            statusFilter === opt.key
                              ? "border border-[var(--memphis-ink-border)] bg-[var(--surface-1)] text-[var(--text-primary)] shadow-[1px_1px_0_var(--memphis-shadow)]"
                              : "border border-transparent text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                          )}
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>

                    {/* Quick Preset: Updated Today */}
                    <button
                      type="button"
                      onClick={() => setTodayOnly((prev) => !prev)}
                      aria-pressed={todayOnly}
                      className={cn(
                        "inline-flex h-9 items-center gap-1.5 rounded-lg border px-3 font-mono text-xs font-semibold transition-all",
                        todayOnly
                          ? "border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-teal)] text-[#171717] shadow-[2px_2px_0_var(--memphis-shadow)]"
                          : "border-[var(--border-default)] bg-[var(--surface-1)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                      )}
                    >
                      <Clock className="size-3.5" strokeWidth={1.8} />
                      <span>Updated Today</span>
                    </button>

                    {/* Saved Views */}
                    <SavedViewsControl
                      views={savedIntelViews}
                      currentState={{ searchQuery, categoryFilter, statusFilter, todayOnly }}
                      onApply={(s) => {
                        setSearchQuery(s.searchQuery);
                        setCategoryFilter(s.categoryFilter);
                        setStatusFilter(s.statusFilter);
                        setTodayOnly(s.todayOnly);
                      }}
                      onSave={saveIntelView}
                      onDelete={deleteIntelView}
                      onRestoreDefault={clearAllBriefingFilters}
                    />

                    <button
                      type="button"
                      onClick={() => void loadIntelStatus()}
                      className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] px-3 font-mono text-xs font-semibold text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                    >
                      <RefreshCw className="size-3.5" strokeWidth={1.8} />
                      <span>Sync</span>
                    </button>
                  </>
                }
              />
            </div>
          );
        })()}
      </div>

      {/* Tab 1: Live Markets + Paginated Balanced 2-Column News & Knowledge Cards */}
      {activeTab === "briefings" && (
        <div className="space-y-4">
          {markets && markets.assets.length > 0 && (
            <section
              aria-label="Live Crypto and Gold Markets"
              className="surface-editorial flex flex-col gap-2.5 p-3.5"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium text-[var(--text-primary)]">
                    Live Crypto &amp; Gold Markets
                  </span>
                  <Badge variant="neutral">
                    USD/IDR Rp {Math.round(markets.usd_idr).toLocaleString("id-ID")}
                  </Badge>
                  {markets.stale && <Badge variant="warning">Cached</Badge>}
                </div>
                <div className="flex items-center gap-2">
                  <span className="hidden font-mono-tabular text-[11px] text-[var(--text-muted)] sm:inline">
                    {markets.source} · {markets.checked_at}
                  </span>
                  <button
                    type="button"
                    onClick={() => void loadMarkets(true)}
                    disabled={marketsLoading}
                    className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2.5 text-[11px] text-[var(--text-secondary)] hover:border-[var(--border-default)] hover:text-[var(--text-primary)] disabled:opacity-45"
                  >
                    <RefreshCw className={marketsLoading ? "size-3 animate-spin" : "size-3"} />
                    <span>Refresh</span>
                  </button>
                </div>
              </div>

              <div className="grid grid-cols-2 gap-2.5 lg:grid-cols-4">
                {markets.assets.map((asset) => {
                  const up = asset.change_24h >= 0;
                  return (
                    <button
                      key={asset.symbol}
                      type="button"
                      onClick={() =>
                        setCategoryFilter(asset.kind === "gold" ? "gold_markets" : "crypto")
                      }
                      className="flex flex-col gap-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-2.5 text-left transition-colors hover:border-[var(--border-default)]"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono text-xs font-semibold text-[var(--text-primary)]">
                          {asset.symbol}{" "}
                          <span className="font-sans font-normal text-[var(--text-muted)]">
                            {asset.name}
                          </span>
                        </span>
                        <span
                          className={cn(
                            "rounded px-1.5 py-0.5 font-mono-tabular text-[10px] font-medium",
                            up
                              ? "bg-[var(--status-success-bg)] text-emerald-700 dark:text-emerald-300"
                              : "bg-[var(--status-danger-bg)] text-rose-700 dark:text-rose-300",
                          )}
                        >
                          {up ? "+" : ""}
                          {asset.change_24h.toFixed(2)}%
                        </span>
                      </div>
                      <div className="font-mono-tabular text-sm font-semibold text-[var(--text-primary)]">
                        ${asset.price_usd.toLocaleString("en-US", { maximumFractionDigits: 2 })}
                        {asset.kind === "gold" ? (
                          <span className="ml-1 text-[10px] font-normal text-[var(--text-muted)]">
                            /oz
                          </span>
                        ) : null}
                      </div>
                      <div className="font-mono-tabular text-[11px] text-[var(--text-secondary)]">
                        Rp {asset.price_idr.toLocaleString("id-ID")}
                        {asset.unit_idr || ""}
                      </div>
                    </button>
                  );
                })}
              </div>
            </section>
          )}
          {pagedNodes.length === 0 ? (
            <div className="surface-editorial p-8">
              <EmptyState
                icon={<Newspaper className="size-4" strokeWidth={1.5} />}
                title={
                  nodes.length === 0
                    ? "No news or briefings crawled yet"
                    : "No intelligence matches your current filter"
                }
                description={
                  nodes.length === 0
                    ? "Click Learn / Crawl Now or enter any custom topic above so Friday gathers verified updates."
                    : "Clear your search query, toggle off Updated Today, or switch to All Topics."
                }
                action={{
                  label: isLearning ? "Learning..." : "Learn / Crawl Now",
                  onClick: () => void triggerCrawl(),
                }}
              />
            </div>
          ) : (
            <>
              <ul className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                {(() => {
                  const hasLead = safePage === 1 && pagedNodes.length >= 3;
                  const remainingAfterLead = hasLead
                    ? pagedNodes.length - 1
                    : pagedNodes.length;
                  const hasClosingFeature = remainingAfterLead % 2 === 1;
                  const pageOffset = (safePage - 1) * PAGE_SIZE;

                  return pagedNodes.map((node, idx) => {
                    const conflictNote =
                      typeof node.metrics?.conflict_note === "string"
                        ? node.metrics.conflict_note
                        : null;
                    const isLinked = Boolean(linkedIds[node.id]);

                    const isLeadStory = hasLead && idx === 0;
                    const isClosingFeature =
                      hasClosingFeature && idx === pagedNodes.length - 1 && !isLeadStory;
                    const isWideSpread = isLeadStory || isClosingFeature;
                    const issueNum = String(pageOffset + idx + 1).padStart(2, "0");

                    return (
                      <motion.li
                        key={node.topic_key}
                        initial={
                          reducedMotion
                            ? false
                            : { opacity: 0, y: 8, scale: 0.99 }
                        }
                        animate={{ opacity: 1, y: 0, scale: 1 }}
                        transition={{
                          duration: 0.2,
                          delay: Math.min(idx * 0.03, 0.15),
                        }}
                        className={cn(
                          "group relative flex flex-col justify-between gap-4 overflow-hidden rounded-[var(--radius-md)] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-4 shadow-[var(--shadow-memphis-md)] transition-all duration-100 hover:-translate-x-px hover:-translate-y-px sm:p-5",
                          isWideSpread
                            ? "lg:col-span-2"
                            : "",
                        )}
                      >
                        {/* Memphis top accent stripe on featured dispatches */}
                        {isWideSpread && (
                          <div
                            aria-hidden="true"
                            className="pointer-events-none absolute inset-x-0 top-0 flex h-1.5 border-b border-[var(--memphis-ink-border)]"
                          >
                            <span className="w-1/3 bg-[var(--memphis-coral)]" />
                            <span className="w-1/3 bg-[var(--memphis-mustard)]" />
                            <span className="flex-1 bg-[var(--memphis-teal)]" />
                          </div>
                        )}

                        <div className="space-y-3">
                          {/* Editorial Dateline & Issue Number */}
                          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] pb-2.5">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="font-mono text-[10px] tracking-[0.16em] text-[var(--accent-soft)]/80">
                                NO. {issueNum}
                              </span>
                              {isLeadStory && (
                                <span className="font-hand text-[17px] leading-none text-[var(--accent-soft)]">
                                  lead dispatch
                                </span>
                              )}
                              {isClosingFeature && (
                                <span className="font-hand text-[17px] leading-none text-[var(--accent-soft)]">
                                  featured brief
                                </span>
                              )}
                              <Badge variant={badgeForStatus(node.status)}>
                                {node.status}
                              </Badge>
                              <Badge variant="neutral">{node.category}</Badge>
                              <span className="font-mono-tabular text-[11px] text-[var(--text-muted)]">
                                {Math.round(node.confidence * 100)}% conf ·{" "}
                                {node.corroboration_count}× src
                              </span>
                            </div>
                            <span className="font-mono-tabular text-[10.5px] tracking-wide text-[var(--text-muted)]">
                              {node.last_updated}
                            </span>
                          </div>

                          {/* Wide magazine spread vs balanced paired column */}
                          <div
                            className={cn(
                              isWideSpread
                                ? "grid grid-cols-1 gap-5 lg:grid-cols-[1.35fr_1fr] lg:items-start"
                                : "space-y-3",
                            )}
                          >
                            <div className="space-y-2.5">
                              <h2
                                className={cn(
                                  "font-editorial break-words font-normal text-[var(--text-primary)] transition-colors group-hover:text-[var(--text-primary)]",
                                  isLeadStory
                                    ? "text-[25px] leading-[1.12] tracking-[-0.015em] sm:text-[29px]"
                                    : isClosingFeature
                                      ? "text-[22px] leading-[1.16] tracking-[-0.012em] sm:text-[25px]"
                                      : "text-[21px] leading-[1.18] tracking-[-0.01em]",
                                )}
                              >
                                {node.title}
                              </h2>

                              <p
                                className={cn(
                                  "break-words text-[var(--text-secondary)]",
                                  isLeadStory
                                    ? "text-[14px] leading-[1.68]"
                                    : "text-[13px] leading-[1.62]",
                                )}
                              >
                                {node.summary}
                              </p>

                              {conflictNote && (
                                <div className="rounded-md border border-[var(--status-warning)]/25 bg-[var(--status-warning-bg)] px-2.5 py-1.5 text-xs text-[#fcd34d]">
                                  Contested Spec Diff: {conflictNote}
                                </div>
                              )}

                              {node.personal_relevance && (
                                <div className="border-l-2 border-[var(--accent-signal)]/55 bg-white/[0.02] py-1.5 pl-3 pr-2.5 text-xs leading-relaxed text-[var(--text-secondary)]">
                                  <span className="font-mono text-[10px] uppercase tracking-[0.12em] text-[var(--accent-soft)]">
                                    Personal impact
                                  </span>
                                  <p className="mt-0.5 text-[var(--text-primary)]/90">
                                    {node.personal_relevance}
                                  </p>
                                </div>
                              )}
                            </div>

                            {(node.key_facts.length > 0 || node.sources.length > 0) && (
                              <div
                                className={cn(
                                  "space-y-2.5",
                                  isWideSpread
                                    ? "lg:border-l lg:border-[var(--border-subtle)] lg:pl-5"
                                    : "border-t border-[var(--border-subtle)] pt-2.5",
                                )}
                              >
                                {node.key_facts.length > 0 && (
                                  <div className="space-y-1.5">
                                    <span className="font-mono text-[10px] uppercase tracking-[0.14em] text-[var(--text-muted)]">
                                      Key Signals
                                    </span>
                                    <ul className="space-y-1.5 text-xs text-[var(--text-secondary)]">
                                      {node.key_facts.slice(0, 3).map((kf, fi) => (
                                        <li key={fi} className="flex items-start gap-2 leading-snug">
                                          <span className="mt-1.5 size-1 shrink-0 rounded-full bg-[var(--accent-signal)]/75" />
                                          <span className="min-w-0 break-words">
                                            <span className="mr-1.5 font-mono-tabular text-[10.5px] text-[var(--text-muted)]">
                                              [{kf.date || "—"}]
                                            </span>
                                            {kf.fact}
                                          </span>
                                        </li>
                                      ))}
                                    </ul>
                                  </div>
                                )}

                                {node.sources.length > 0 && (
                                  <ul className="space-y-1 border-t border-[var(--border-subtle)] pt-2 text-xs">
                                    {node.sources.slice(0, 2).map((src, si) => (
                                      <li key={`${src.url}-${si}`} className="min-w-0">
                                        <a
                                          href={src.url}
                                          target="_blank"
                                          rel="noreferrer"
                                          className="inline-flex max-w-full items-center gap-1.5 font-medium text-[var(--accent-soft)] hover:text-[var(--text-primary)] hover:underline"
                                        >
                                          <ExternalLink className="size-3 shrink-0 opacity-75" />
                                          <span className="truncate">
                                            {src.domain} — {src.title}
                                          </span>
                                        </a>
                                      </li>
                                    ))}
                                  </ul>
                                )}
                              </div>
                            )}
                          </div>
                        </div>

                        {/* Balanced Action Footer */}
                        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-subtle)] pt-3">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <button
                              type="button"
                              onClick={() => void updateNodeStatus(node.id, "verified")}
                              className="inline-flex h-8 items-center gap-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/80 px-2.5 text-[11px] font-medium text-[#86efac] transition-colors hover:border-[var(--status-success)]/60"
                            >
                              <Check className="size-3" />
                              <span>Verify</span>
                            </button>
                            <button
                              type="button"
                              onClick={() => void updateNodeStatus(node.id, "contested")}
                              className="inline-flex h-8 items-center gap-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/80 px-2.5 text-[11px] font-medium text-[#fcd34d] transition-colors hover:border-[var(--status-warning)]/60"
                            >
                              <ShieldAlert className="size-3" />
                              <span>Contest</span>
                            </button>
                            <button
                              type="button"
                              onClick={() => {
                                setLinkedIds((prev) => ({ ...prev, [node.id]: true }));
                                void linkNodeEdge(node.id);
                              }}
                              className="inline-flex h-8 items-center gap-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/80 px-2.5 text-[11px] text-[var(--text-secondary)] transition-colors hover:border-[var(--accent-signal)] hover:text-[var(--text-primary)]"
                            >
                              <GitCommitHorizontal className="size-3" />
                              <span>{isLinked ? "Linked" : "Link Edge"}</span>
                            </button>
                          </div>

                          <div className="flex items-center gap-1.5">
                            <button
                              type="button"
                              onClick={() => {
                                appendPinboardCard({
                                  title: node.title,
                                  subtitle: node.summary,
                                  tag: node.category,
                                  lane: "Riset",
                                  note: node.personal_relevance || undefined,
                                  sourceUrl: node.sources[0]?.url,
                                });
                                setPinnedIds((prev) => ({ ...prev, [node.id]: true }));
                              }}
                              className={cn(
                                "inline-flex h-8 items-center gap-1 rounded-lg border px-2.5 text-[11px] font-medium transition-colors",
                                pinnedIds[node.id]
                                  ? "border-[var(--accent-signal)]/55 bg-[var(--accent-muted)] text-[var(--accent-soft)]"
                                  : "border-[var(--border-subtle)] bg-[var(--bg-base)]/80 text-[var(--text-secondary)] hover:border-[var(--accent-signal)]/50 hover:text-[var(--accent-soft)]",
                              )}
                            >
                              <Pin className="size-3" />
                              <span>{pinnedIds[node.id] ? "Pinned" : "Pin → Board"}</span>
                            </button>
                            {onAskFriday && (
                              <button
                                type="button"
                                onClick={() =>
                                  onAskFriday(
                                    `Analyze this crawled briefing and what it means for my setup:\nTitle: ${node.title}\nSummary: ${node.summary}\nPersonal impact: ${node.personal_relevance}`,
                                  )
                                }
                                className="inline-flex h-8 items-center gap-1 rounded-lg border border-[var(--accent-signal)]/40 bg-[var(--accent-signal)]/12 px-2.5 text-[11px] font-medium text-[var(--accent-soft)] transition-colors hover:bg-[var(--accent-signal)]/22"
                              >
                                <MessageSquare className="size-3" />
                                <span>Ask Friday</span>
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={() => void updateNodeStatus(node.id, "archived")}
                              title="Archive (reversible)"
                              aria-label={`Archive ${node.title}`}
                              className="inline-flex size-8 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/80 text-[var(--text-muted)] transition-colors hover:border-white/25 hover:text-[var(--text-primary)]"
                            >
                              <Archive className="size-3.5" />
                            </button>
                          </div>
                        </div>
                      </motion.li>
                    );
                  });
                })()}
              </ul>

              <PaginationControls
                page={safePage}
                pageSize={PAGE_SIZE}
                totalItems={filteredNodes.length}
                onPageChange={setPage}
                itemLabel="briefings"
                className="px-1"
              />
            </>
          )}
        </div>
      )}

      {/* Tab 2: Hardware Upgrade Radar Table & Alert Dispatch Log */}
      {activeTab === "bom" && (
        <div className="space-y-5">
          <section className="surface-editorial space-y-3 p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Cpu className="size-4 text-[var(--accent-soft)]" strokeWidth={1.5} />
                <h2 className="text-sm font-medium text-[var(--text-primary)]">
                  Personal Hardware Upgrade Radar (Rig vs Target BOM)
                </h2>
              </div>
              <button
                type="button"
                onClick={() => void refreshBom()}
                className="inline-flex h-8 items-center gap-1.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2.5 text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              >
                <RefreshCw className="size-3" />
                <span>Sync BOM Verdicts</span>
              </button>
            </div>

            <div className="overflow-x-auto rounded-lg border border-[var(--border-subtle)]">
              <table className="w-full min-w-[640px] text-left text-xs">
                <thead className="border-b border-[var(--border-subtle)] bg-[var(--bg-base)] text-[11px] text-[var(--text-muted)]">
                  <tr>
                    <th className="px-3 py-2.5 font-medium">Component Slot</th>
                    <th className="px-3 py-2.5 font-medium">Current Rig</th>
                    <th className="px-3 py-2.5 font-medium">Target Spec</th>
                    <th className="px-3 py-2.5 font-medium">Latest Crawled Signal</th>
                    <th className="px-3 py-2.5 text-right font-medium">Verdict</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-subtle)]">
                  {bomTargets.length === 0 ? (
                    <tr>
                      <td colSpan={5} className="px-3 py-6 text-center text-[var(--text-muted)]">
                        Click Sync BOM Verdicts after crawling to score hardware upgrade timing.
                      </td>
                    </tr>
                  ) : (
                    bomTargets.map((bom) => (
                      <tr key={bom.id} className="bg-[var(--bg-base)]/40">
                        <td className="px-3 py-2.5 font-medium text-[var(--text-primary)]">
                          <div>{bom.slot}</div>
                          {editingBomId === bom.id ? (
                            <form
                              onSubmit={(e) => {
                                e.preventDefault();
                                const parsed = parseInt(editingBudget.replace(/[^0-9]/g, ""), 10);
                                if (Number.isFinite(parsed) && parsed >= 0) {
                                  void updateBomTargetBudget(bom.id, parsed);
                                }
                                setEditingBomId(null);
                              }}
                              className="mt-1 flex items-center gap-1"
                            >
                              <input
                                type="text"
                                value={editingBudget}
                                onChange={(e) => setEditingBudget(e.target.value)}
                                placeholder="5500000"
                                className="h-6 w-24 rounded border border-[var(--accent-signal)] bg-[var(--bg-base)] px-1.5 font-mono text-[10px] text-[var(--text-primary)]"
                              />
                              <button
                                type="submit"
                                className="h-6 rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-1.5 text-[10px] text-white"
                              >
                                Save
                              </button>
                            </form>
                          ) : (
                            <button
                              type="button"
                              onClick={() => {
                                setEditingBomId(bom.id);
                                setEditingBudget(String(bom.target_price_idr ?? ""));
                              }}
                              title="Click to edit IDR target budget"
                              className="font-mono-tabular text-[10px] text-[var(--text-muted)] hover:text-[var(--accent-soft)] hover:underline"
                            >
                              {bom.target_price_idr && bom.target_price_idr > 0
                                ? `Target ${formatIdr(bom.target_price_idr)}`
                                : bom.max_price_hint}
                            </button>
                          )}
                        </td>
                        <td className="px-3 py-2.5 text-[var(--text-secondary)]">
                          {bom.baseline}
                        </td>
                        <td className="px-3 py-2.5 text-[var(--text-primary)]">
                          <div>{bom.target}</div>
                          {bom.last_price_idr ? (
                            <div className="mt-0.5 font-mono-tabular text-[11px] text-[#86efac]">
                              Live: {formatIdr(bom.last_price_idr)}
                              {bom.seller_source ? ` (${bom.seller_source})` : ""}
                              {bom.lowest_price_idr ? ` · Low: ${formatIdr(bom.lowest_price_idr)}` : ""}
                            </div>
                          ) : null}
                        </td>
                        <td className="max-w-[260px] px-3 py-2.5">
                          {bom.matched_title ? (
                            bom.matched_url ? (
                              <a
                                href={bom.matched_url}
                                target="_blank"
                                rel="noreferrer"
                                className="block truncate text-[var(--accent-soft)] hover:underline"
                              >
                                {bom.matched_title}
                              </a>
                            ) : (
                              <span className="block truncate text-[var(--text-secondary)]">
                                {bom.matched_title}
                              </span>
                            )
                          ) : (
                            <span className="text-[var(--text-muted)]">
                              No signal yet
                            </span>
                          )}
                          <span className="font-mono-tabular text-[10px] text-[var(--text-muted)]">
                            {bom.matched_count} matching node(s)
                          </span>
                        </td>
                        <td className="px-3 py-2.5 text-right">
                          <Badge variant={badgeForVerdict(bom.verdict)}>
                            {bom.verdict}
                          </Badge>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </section>

          <section className="surface-editorial space-y-3 p-4">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <BellRing className="size-4 text-[var(--accent-soft)]" strokeWidth={1.5} />
                <h2 className="text-sm font-medium text-[var(--text-primary)]">
                  Watchlist &amp; Telegram Alert Dispatch Log
                </h2>
              </div>
              <span className="font-mono-tabular text-[11px] text-[var(--text-muted)]">
                {watchlists.filter((w) => w.enabled === 1).length} active rules
              </span>
            </div>

            {alerts.length === 0 ? (
              <p className="text-xs text-[var(--text-muted)]">
                No watchlist alert triggers dispatched yet. Alerts fire with a 4h dedup cooldown to Telegram &amp; HUD when critical thresholds or hardware/model patterns match.
              </p>
            ) : (
              <div className="overflow-x-auto rounded-lg border border-[var(--border-subtle)]">
                <table className="w-full min-w-[540px] text-left text-xs">
                  <thead className="border-b border-[var(--border-subtle)] bg-[var(--bg-base)] text-[11px] text-[var(--text-muted)]">
                    <tr>
                      <th className="px-3 py-2 font-medium">Time (WIB)</th>
                      <th className="px-3 py-2 font-medium">Alert</th>
                      <th className="px-3 py-2 font-medium">Summary</th>
                      <th className="px-3 py-2 text-right font-medium">Channel</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border-subtle)]">
                    {alerts.map((al) => (
                      <tr key={al.id} className="bg-[var(--bg-base)]/40">
                        <td className="whitespace-nowrap px-3 py-2 font-mono-tabular text-[11px] text-[var(--text-muted)]">
                          {al.created_at}
                        </td>
                        <td className="px-3 py-2 font-medium text-[var(--text-primary)]">
                          {al.title}
                        </td>
                        <td className="px-3 py-2 text-[var(--text-secondary)]">
                          {al.message}
                        </td>
                        <td className="px-3 py-2 text-right">
                          <Badge variant={al.dispatched ? "success" : "neutral"}>
                            {al.channel}
                          </Badge>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>
      )}

      {/* Tab: AI Landscape & Verified Benchmarks */}
      {activeTab === "ai_landscape" && (
        <AiLandscapePanel onAskFriday={onAskFriday} />
      )}

      {/* Tab 3: Knowledge Curation & Human-Approved Review Queue */}
      {activeTab === "review" && (
        <KnowledgeReviewPanel onPendingCountChange={setPendingReviewCount} />
      )}

      {/* Tab 4: Full Operations, CLI Runners, Breakers, Watchlists & Batch Rollback */}
      {activeTab === "ops" && (
        <IntelOperationsPanel
          embedded
          intel={intelStatus}
            crawling={intelCrawling}
            onTriggerCrawl={(cats) => void triggerCrawl(cats)}
            onUpdateNodeStatus={(id, st) => void updateNodeStatus(id, st)}
            onRollbackBatch={(bid) => void rollbackBatch(bid)}
            onMaintainDb={maintainDb}
            acquiredArticlesPage={acquiredArticlesPage}
            acquiredArticlesLoading={acquiredArticlesLoading}
            acquiredArticlesError={acquiredArticlesError}
            onLoadAcquiredArticles={loadAcquiredArticles}
            archivedNodesPage={archivedNodesPage}
            archivedNodesLoading={archivedNodesLoading}
            archivedNodesError={archivedNodesError}
            onLoadArchivedNodes={loadArchivedNodes}
            onRestoreNode={restoreNode}
            onUpdateNodePin={updateNodePin}
            onUpdateNodeProtection={updateNodeProtection}
            onUpdateCategoryProtection={updateCategoryProtection}
            onUpdateCategoryLifecycle={updateCategoryLifecycle}
            onToggleScheduler={(en) => void toggleScheduler(en)}
            onCreateWatchlist={(payload) => void createWatchlist(payload)}
            onToggleWatchlist={(wid, en) => void toggleWatchlist(wid, en)}
            onRunCli={(name) => void runCli(name)}
            runningCli={runningCli}
            cliOutput={cliOutput}
          />
      )}
    </div>
  );
}

export default IntelFeedView;
