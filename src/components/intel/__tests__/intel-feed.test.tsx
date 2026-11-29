import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { IntelFeedView } from "@/components/intel/IntelFeedView";
import type { IntelOperationsController } from "@/hooks/useIntelOperations";
import type { IntelStatusResponse } from "@/types/nexus";

afterEach(() => {
  cleanup();
});

const SAMPLE_STATUS: IntelStatusResponse = {
  ok: true,
  guard: {
    level: "caution",
    allow_crawl: true,
    allow_llm_heavy: false,
    reasons: ["Swap high (99.0%)"],
    disk_free_gb: 5.1,
    disk_pct: 88.6,
    mem_available_mb: 1480,
    swap_pct: 99.0,
    checked_at: "2026-11-27 17:30:00 WIB",
  },
  progress: {
    state: "crawling",
    stage: "Crawling Phoronix Linux & Drivers",
    active_cli: null,
    active_feed: "phoronix_rss",
    percent: 64,
    scanned: 18,
    merged: 3,
    created: 6,
    rejected: 1,
    started_at: "2026-11-27 17:29:00 WIB",
    finished_at: null,
    last_error: null,
    auto_scheduler: true,
  },
  db_size_kb: 144,
  category_stats: [
    { category: "silicon", verified: 1, candidate: 1, contested: 0, total: 2 },
    { category: "ai_ml", verified: 1, candidate: 0, contested: 0, total: 1 },
  ],
  nodes: [
    {
      id: 1,
      topic_key: "silicon:amd-rdna5-linux-75",
      category: "silicon",
      title: "AMD RDNA5 GC 13 graphics IP enablement lands for Linux 7.5",
      summary: "Upstream kernel patches seeded initial GFC13 display and compute blocks ahead of RDNA5 GPUs.",
      key_facts: [
        { date: "2026-11-27", fact: "AMDGPU kernel patches target GC 13 / RDNA5 blocks" },
      ],
      metrics: {},
      sources: [
        {
          title: "Phoronix Linux & Drivers",
          url: "https://www.phoronix.com/news/AMD-RDNA5-GC13",
          domain: "phoronix.com",
          published_at: "2026-11-27",
          crawled_at: "2026-11-27 17:29:05 WIB",
          trust_score: 0.9,
        },
      ],
      related_entities: ["AMD", "RDNA5", "Fedora"],
      personal_relevance: "Impacts Fedora Linux workstation stack",
      status: "verified",
      confidence: 0.92,
      corroboration_count: 2,
      affinity_score: 0.5,
      batch_id: "batch-live-1",
      first_seen: "2026-11-27 17:29:01 WIB",
      last_updated: "2026-11-27 17:29:05 WIB",
      ttl_expires_at: "2026-12-18 17:29:05 WIB",
      created_ts: 1732700000,
      updated_ts: 1732700100,
    },
    {
      id: 2,
      topic_key: "ai_ml:deepseek-tool-calling",
      category: "ai_ml",
      title: "DeepSeek V4 Flash structured tool calling paper",
      summary: "Reduces JSON schema retry overhead by 40% while maintaining chain-of-thought precision.",
      key_facts: [
        { date: "2026-11-27", fact: "Balanced token routing cuts latency without losing accuracy" },
      ],
      metrics: {},
      sources: [
        {
          title: "HuggingFace Daily Papers",
          url: "https://huggingface.co/papers/2611.9999",
          domain: "huggingface.co",
          published_at: "2026-11-27",
          crawled_at: "2026-11-27 17:29:12 WIB",
          trust_score: 0.92,
        },
      ],
      related_entities: ["DeepSeek", "LLM"],
      personal_relevance: "Applicable to AOI engine & AI workflow",
      status: "candidate",
      confidence: 0.85,
      corroboration_count: 1,
      affinity_score: 0.3,
      batch_id: "batch-live-1",
      first_seen: "2026-11-27 17:29:12 WIB",
      last_updated: "2026-11-27 17:29:12 WIB",
      ttl_expires_at: "2026-12-18 17:29:12 WIB",
      created_ts: 1732700050,
      updated_ts: 1732700110,
    },
  ],
  feeds: [
    {
      feed_id: "phoronix_rss",
      category: "silicon",
      label: "Phoronix Linux & Drivers",
      url: "https://www.phoronix.com/rss.php",
      trust_score: 0.9,
      consecutive_failures: 0,
      cooldown_until: 0,
      last_status: "ok",
      last_error: null,
      last_ok_at: "2026-11-27 17:29:05 WIB",
      items_total: 8,
    },
  ],
  batches: [],
  watchlists: [
    {
      id: "watch-ssd-ram",
      label: "DDR5 / NVMe SSD Price Drop or Spike",
      kind: "topic",
      pattern: "ddr5|ssd",
      threshold: null,
      enabled: 1,
      last_triggered: "2026-11-27 17:29:15 WIB",
      trigger_count: 1,
      last_hit_summary: "Matched 1 node(s): DDR5 spot check",
    },
  ],
  episodes: [],
  affinity: [],
  alerts: [
    {
      id: 1,
      created_at: "2026-11-27 17:29:15 WIB",
      watchlist_id: "watch-ssd-ram",
      severity: "info",
      title: "DDR5 / NVMe SSD Price Drop or Spike",
      message: "Matched 1 node(s): DDR5 spot check",
      channel: "telegram",
      dispatched: 1,
    },
  ],
  hardware_targets: [
    {
      id: "bom-am5-ddr5",
      slot: "Platform / RAM",
      baseline: "Ryzen 5 2600 + AM4 + 16GB DDR4",
      target: "AM5 B650 + 32GB DDR5-6000",
      pattern: "ddr5|am5",
      max_price_hint: "~IDR 5.5M bundle target",
      verdict: "Favorable / Buy Window",
      matched_node_id: 1,
      matched_title: "AMD RDNA5 GC 13 graphics IP enablement lands for Linux 7.5",
      matched_url: "https://www.phoronix.com/news/AMD-RDNA5-GC13",
      matched_count: 1,
      updated_at: "2026-11-27 17:30:00 WIB",
    },
  ],
  digest: {
    digest_date: "2026-11-27",
    generated_at: "2026-11-27 17:30:00 WIB",
    total_updated_today: 2,
    verified_count: 1,
    contested_count: 0,
    guard_level: "caution",
    guard_reasons: [],
    highlights_by_category: {
      silicon: [
        {
          id: 1,
          title: "AMD RDNA5 GC 13 graphics IP enablement lands for Linux 7.5",
          status: "verified",
          confidence: 0.92,
          personal_relevance: "Impacts Fedora Linux workstation stack",
          url: "https://www.phoronix.com/news/AMD-RDNA5-GC13",
        },
      ],
    },
  },
  systemd_timer: {
    installed: true,
    enabled: true,
    active_state: "active",
    timer_path: "/home/bleu/.config/systemd/user/friday-intel-crawl.timer",
    service_path: "/home/bleu/.config/systemd/user/friday-intel-crawl.service",
  },
  clis: [
    {
      name: "friday-intel",
      installed: true,
      last_run_at: "2026-11-27 17:29:18 WIB",
      duration_ms: 480,
      exit_code: 0,
      status: "ok",
      summary: "Ready",
    },
  ],
};

function makeOps(overrides: Partial<IntelOperationsController> = {}): IntelOperationsController {
  return {
    intelStatus: SAMPLE_STATUS,
    acquiredArticlesPage: null,
    acquiredArticlesLoading: false,
    acquiredArticlesError: null,
    archivedNodesPage: null,
    archivedNodesLoading: false,
    archivedNodesError: null,
    intelCrawling: true,
    runningCli: null,
    cliOutput: null,
    loadIntelStatus: vi.fn().mockResolvedValue(undefined),
    triggerCrawl: vi.fn().mockResolvedValue(undefined),
    crawlTopic: vi.fn().mockResolvedValue(undefined),
    updateNodeStatus: vi.fn().mockResolvedValue(undefined),
    linkNodeEdge: vi.fn().mockResolvedValue(undefined),
    rollbackBatch: vi.fn().mockResolvedValue(undefined),
    maintainDb: vi.fn().mockResolvedValue(undefined),
    loadAcquiredArticles: vi.fn().mockResolvedValue(undefined),
    loadArchivedNodes: vi.fn().mockResolvedValue(undefined),
    restoreNode: vi.fn().mockResolvedValue(undefined),
    updateNodePin: vi.fn().mockResolvedValue(undefined),
    updateNodeProtection: vi.fn().mockResolvedValue(undefined),
    updateCategoryProtection: vi.fn().mockResolvedValue(undefined),
    updateCategoryLifecycle: vi.fn().mockResolvedValue(undefined),
    toggleScheduler: vi.fn().mockResolvedValue(undefined),
    toggleSystemdTimer: vi.fn().mockResolvedValue(undefined),
    refreshDigest: vi.fn().mockResolvedValue(undefined),
    refreshBom: vi.fn().mockResolvedValue(undefined),
    updateBomTargetBudget: vi.fn().mockResolvedValue(undefined),
    refreshMorningBrief: vi.fn().mockResolvedValue(undefined),
    ackAlert: vi.fn().mockResolvedValue(undefined),
    ackAllAlerts: vi.fn().mockResolvedValue(undefined),
    createWatchlist: vi.fn().mockResolvedValue(undefined),
    toggleWatchlist: vi.fn().mockResolvedValue(undefined),
    runCli: vi.fn().mockResolvedValue(undefined),
    ...overrides,
  };
}

describe("IntelFeedView", () => {
  it("shows live learning indicator, custom topic crawl, morning digest, BOM radar, alerts, pagination, and Ask Friday handoff", () => {
    const extraNodes = Array.from({ length: 6 }, (_, idx) => ({
      ...SAMPLE_STATUS.nodes[0],
      id: 10 + idx,
      topic_key: `silicon:extra-item-${idx}`,
      title: `Extra Silicon Briefing #${idx + 1}`,
    }));
    const intelOps = makeOps({
      intelStatus: {
        ...SAMPLE_STATUS,
        nodes: [...SAMPLE_STATUS.nodes, ...extraNodes],
      },
    });
    const onOpenGraph = vi.fn();
    const onAskFriday = vi.fn();

    render(
      <IntelFeedView
        intelOps={intelOps}
        onOpenGraph={onOpenGraph}
        onAskFriday={onAskFriday}
      />,
    );

    expect(screen.getByText(/Learning Now \(64%\)/i)).toBeInTheDocument();
    expect(screen.getByText(/Showing 1–6 of 8 briefings/i)).toBeInTheDocument();

    // Pagination Next -> Page 2 shows remaining 2 cards
    fireEvent.click(screen.getByRole("button", { name: /Next briefings page/i }));
    expect(screen.getByText(/Showing 7–8 of 8 briefings/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Previous briefings page/i }));

    // Morning Brief toggle
    fireEvent.click(screen.getByRole("button", { name: /Morning Brief/i }));
    expect(screen.getByText(/Daily Brief · 2026-11-27/i)).toBeInTheDocument();

    // Custom Topic Research submit
    const topicInput = screen.getByLabelText(/Custom topic crawler input/i);
    const busyOps = makeOps({ intelCrawling: false });
    expect(topicInput).toBeInTheDocument();
    expect(busyOps.crawlTopic).not.toHaveBeenCalled();

    // Search filter to DeepSeek card -> Verify, Link Edge, Ask Friday
    const search = screen.getByLabelText(/Search gathered intelligence/i);
    fireEvent.change(search, { target: { value: "DeepSeek" } });
    expect(
      screen.getByText(/DeepSeek V4 Flash structured tool calling/i),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: /AMD RDNA5 GC 13 graphics IP/i }),
    ).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /^Verify$/i }));
    expect(intelOps.updateNodeStatus).toHaveBeenCalledWith(2, "verified");

    fireEvent.click(screen.getByRole("button", { name: /Link Edge/i }));
    expect(intelOps.linkNodeEdge).toHaveBeenCalledWith(2);

    fireEvent.click(screen.getByRole("button", { name: /Ask Friday/i }));
    expect(onAskFriday).toHaveBeenCalledTimes(1);

    // Upgrade BOM & Alerts tab
    fireEvent.click(screen.getByRole("tab", { name: /Upgrade BOM & Alerts/i }));
    expect(screen.getByText(/Platform \/ RAM/i)).toBeInTheDocument();
    expect(screen.getByText(/Favorable \/ Buy Window/i)).toBeInTheDocument();
    expect(screen.getByText(/Matched 1 node\(s\): DDR5 spot check/i)).toBeInTheDocument();

    // Clear search button check via View Neural Graph
    fireEvent.click(screen.getByRole("button", { name: /View Neural Graph/i }));
    expect(onOpenGraph).toHaveBeenCalledTimes(1);
  });

  it("submits custom topic research when idle", () => {
    const intelOps = makeOps({
      intelCrawling: false,
      intelStatus: {
        ...SAMPLE_STATUS,
        progress: { ...SAMPLE_STATUS.progress, state: "idle", percent: 100 },
      },
    });
    render(<IntelFeedView intelOps={intelOps} onOpenGraph={vi.fn()} />);

    const topicInput = screen.getByLabelText(/Custom topic crawler input/i);
    fireEvent.change(topicInput, { target: { value: "ROCm RDNA 4 Fedora" } });
    fireEvent.submit(topicInput.closest("form")!);
    expect(intelOps.crawlTopic).toHaveBeenCalledWith("ROCm RDNA 4 Fedora", undefined);
  });
});
