import * as React from "react";
import {
  ArrowUpRight,
  Bot,
  Cpu,
  ExternalLink,
  RefreshCw,
  Search,
  Sparkles,
} from "lucide-react";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { nexusApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { AiLandscapeResponse, AiLeaderboardEntry } from "@/types/nexus";

export interface AiLandscapePanelProps {
  onAskFriday?: (prompt: string) => void;
}

function fmtPrice(p?: number | null): string {
  if (p == null) return "—";
  if (p === 0) return "$0";
  return `$${p < 1 ? p.toFixed(2) : p.toFixed(2)}`;
}

function fmtCtx(ctx?: number | null): string {
  if (!ctx) return "—";
  if (ctx >= 1_000_000) return `${(ctx / 1_000_000).toFixed(1)}M`;
  return `${Math.round(ctx / 1000)}k`;
}

export function AiLandscapePanel({ onAskFriday }: AiLandscapePanelProps) {
  const [entityType, setEntityType] = React.useState<"model" | "agent">("model");
  const [benchmarkId, setBenchmarkId] = React.useState<string>("livebench_global");
  const [viewMode, setViewMode] = React.useState<string>("");
  const [openWeightOnly, setOpenWeightOnly] = React.useState(false);
  const [independentOnly, setIndependentOnly] = React.useState(false);
  const [sortBy, setSortBy] = React.useState("rank");
  const [query, setQuery] = React.useState("");
  const [data, setData] = React.useState<AiLandscapeResponse | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [refreshing, setRefreshing] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [compareKeys, setCompareKeys] = React.useState<string[]>([]);

  const loadData = React.useCallback(async () => {
    setLoading(true);
    try {
      const res = await nexusApi.fetchAiLandscape({
        entity_type: entityType,
        benchmark_id: benchmarkId,
        view: viewMode || undefined,
        open_weight_only: openWeightOnly,
        independent_only: independentOnly,
        q: query.trim() || undefined,
        sort_by: sortBy,
        limit: 50,
      });
      setData(res);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load AI Landscape.");
    } finally {
      setLoading(false);
    }
  }, [entityType, benchmarkId, viewMode, openWeightOnly, independentOnly, query, sortBy]);

  React.useEffect(() => {
    void loadData();
  }, [loadData]);

  const handleRefresh = async () => {
    setRefreshing(true);
    try {
      await nexusApi.refreshAiLandscape();
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Benchmark refresh failed.");
    } finally {
      setRefreshing(false);
    }
  };

  const switchEntity = (next: "model" | "agent") => {
    setEntityType(next);
    setViewMode("");
    setSortBy("rank");
    setCompareKeys([]);
    setBenchmarkId(next === "model" ? "livebench_global" : "swebench_verified");
  };

  const toggleCompare = (key: string) => {
    setCompareKeys((prev) =>
      prev.includes(key)
        ? prev.filter((k) => k !== key)
        : prev.length >= 3
          ? [...prev.slice(1), key]
          : [...prev, key],
    );
  };

  const comparedItems: AiLeaderboardEntry[] = React.useMemo(() => {
    if (!data?.items?.length || compareKeys.length === 0) return [];
    return data.items.filter((i) => compareKeys.includes(i.entry_key));
  }, [data?.items, compareKeys]);

  return (
    <div className="space-y-4">
      {/* Header + Strict Model vs. Agent System Switch */}
      <section className="surface-card overflow-hidden">
        <div className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between">
          <div className="min-w-0 space-y-0.5">
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">
              AI Landscape &amp; Evidence-Based Benchmarks
            </h2>
            <p className="text-xs text-[var(--text-secondary)]">
              Standalone LLM benchmarks (LiveBench) and full Agent Systems (SWE-bench, Aider Polyglot) are ranked strictly separately with live OpenRouter pricing.
            </p>
          </div>
          <div className="flex shrink-0 flex-wrap items-center gap-2">
            <div
              role="tablist"
              aria-label="Entity class"
              className="inline-flex rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-0.5"
            >
              <button
                type="button"
                role="tab"
                aria-selected={entityType === "model"}
                onClick={() => switchEntity("model")}
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-md px-3 py-1 text-xs font-medium transition-colors",
                  entityType === "model"
                    ? "bg-[var(--surface-3)] text-[var(--text-primary)]"
                    : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                )}
              >
                <Cpu className="size-3.5" strokeWidth={1.5} />
                <span>Standalone Models</span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={entityType === "agent"}
                onClick={() => switchEntity("agent")}
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-md px-3 py-1 text-xs font-medium transition-colors",
                  entityType === "agent"
                    ? "bg-[var(--surface-3)] text-[var(--text-primary)]"
                    : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                )}
              >
                <Bot className="size-3.5" strokeWidth={1.5} />
                <span>Agent Systems</span>
              </button>
            </div>

            <Button
              variant="secondary"
              size="sm"
              disabled={refreshing}
              onClick={() => void handleRefresh()}
            >
              <RefreshCw
                className={cn("size-3.5", refreshing && "animate-spin")}
                strokeWidth={1.5}
              />
              <span>{refreshing ? "Syncing..." : "Refresh Benchmarks"}</span>
            </Button>
          </div>
        </div>

        {/* Benchmark & Curated Slice Bar */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-subtle)] bg-[var(--bg-base)]/40 px-4 py-2.5">
          <div className="flex flex-wrap items-center gap-1.5">
            {entityType === "model" ? (
              <>
                {[
                  { bench: "livebench_global", view: "", label: "General (LiveBench)" },
                  { bench: "livebench_reasoning", view: "", label: "Reasoning" },
                  { bench: "livebench_coding", view: "", label: "Coding" },
                  { bench: "livebench_global", view: "open_weight", label: "Open-Weight" },
                  { bench: "livebench_global", view: "budget", label: "Budget (<= $1.25/M)" },
                  { bench: "livebench_global", view: "best_value", label: "Best Value" },
                ].map((opt) => {
                  const active = benchmarkId === opt.bench && viewMode === opt.view;
                  return (
                    <button
                      key={opt.label}
                      type="button"
                      onClick={() => {
                        setBenchmarkId(opt.bench);
                        setViewMode(opt.view);
                        setSortBy(opt.view === "best_value" ? "value" : opt.view === "budget" ? "price" : "rank");
                      }}
                      className={cn(
                        "rounded-md border px-2.5 py-1 text-xs font-medium transition-colors",
                        active
                          ? "border-[var(--border-default)] bg-[var(--surface-2)] text-[var(--text-primary)]"
                          : "border-transparent text-[var(--text-secondary)] hover:border-[var(--border-subtle)] hover:text-[var(--text-primary)]",
                      )}
                    >
                      {opt.label}
                    </button>
                  );
                })}
              </>
            ) : (
              <>
                {[
                  { bench: "swebench_verified", label: "Coding Agents (SWE-bench Verified)" },
                  { bench: "aider_polyglot", label: "Coding Agents (Aider Polyglot)" },
                  { bench: "swebench_multimodal", label: "Multimodal Agents (SWE-bench)" },
                ].map((opt) => (
                  <button
                    key={opt.bench}
                    type="button"
                    onClick={() => {
                      setBenchmarkId(opt.bench);
                      setViewMode("");
                      setSortBy("rank");
                    }}
                    className={cn(
                      "rounded-md border px-2.5 py-1 text-xs font-medium transition-colors",
                      benchmarkId === opt.bench
                        ? "border-[var(--border-default)] bg-[var(--surface-2)] text-[var(--text-primary)]"
                        : "border-transparent text-[var(--text-secondary)] hover:border-[var(--border-subtle)] hover:text-[var(--text-primary)]",
                    )}
                  >
                    {opt.label}
                  </button>
                ))}
              </>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
              <input
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Filter model or provider..."
                className="h-7 w-44 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] pl-8 pr-2 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--border-default)] focus:outline-none"
              />
            </div>

            <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs text-[var(--text-secondary)]">
              <input
                type="checkbox"
                checked={openWeightOnly}
                onChange={(e) => setOpenWeightOnly(e.target.checked)}
                className="rounded border-[var(--border-default)]"
              />
              <span>Open-weight</span>
            </label>

            <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs text-[var(--text-secondary)]">
              <input
                type="checkbox"
                checked={independentOnly}
                onChange={(e) => setIndependentOnly(e.target.checked)}
                className="rounded border-[var(--border-default)]"
              />
              <span>Independent only</span>
            </label>

            <select
              aria-label="Sort rankings"
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value)}
              className="h-7 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 text-xs text-[var(--text-secondary)]"
            >
              <option value="rank">Sort: Rank</option>
              <option value="score">Sort: Score</option>
              <option value="value">Sort: Value Index</option>
              <option value="price">Sort: Lowest Price</option>
              <option value="context">Sort: Context Window</option>
            </select>
          </div>
        </div>
      </section>

      {/* Side-by-Side Comparison Strip (up to 3 selected rows) */}
      {comparedItems.length > 0 && (
        <section className="surface-card space-y-2.5 p-4">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-[var(--text-primary)]">
              Side-by-Side Comparison ({comparedItems.length}/3)
            </span>
            <div className="flex items-center gap-2">
              {onAskFriday && (
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() =>
                    onAskFriday(
                      `Compare these ${entityType}s using verified benchmark data: ${comparedItems.map((i) => i.name).join(", ")}.`,
                    )
                  }
                >
                  <Sparkles className="size-3" />
                  <span>Ask Friday to Analyze</span>
                </Button>
              )}
              <Button variant="ghost" size="sm" onClick={() => setCompareKeys([])}>
                Clear
              </Button>
            </div>
          </div>
          <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
            {comparedItems.map((item) => (
              <div
                key={item.entry_key}
                className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/70 p-3 text-xs"
              >
                <div className="font-mono font-semibold text-[var(--text-primary)]">
                  #{item.rank} {item.name}
                </div>
                <div className="mt-0.5 text-[11px] text-[var(--text-muted)]">
                  {item.provider} · {item.open_weight ? "Open-weight" : "Proprietary"} ·{" "}
                  {item.verification}
                </div>
                <dl className="mt-2 grid grid-cols-2 gap-1.5 font-mono-tabular text-[11px]">
                  <div>
                    <dt className="text-[var(--text-muted)]">Score</dt>
                    <dd className="font-semibold text-[var(--text-primary)]">
                      {item.score != null ? `${item.score.toFixed(2)}%` : "Unranked"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-[var(--text-muted)]">In / Out ($/1M)</dt>
                    <dd className="text-[var(--text-secondary)]">
                      {fmtPrice(item.input_price_per_1m)} / {fmtPrice(item.output_price_per_1m)}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-[var(--text-muted)]">Context</dt>
                    <dd className="text-[var(--text-secondary)]">{fmtCtx(item.context_window)}</dd>
                  </div>
                  <div>
                    <dt className="text-[var(--text-muted)]">Value Index</dt>
                    <dd className="text-[var(--text-secondary)]">
                      {item.value_index != null ? item.value_index.toFixed(1) : "—"}
                    </dd>
                  </div>
                </dl>
              </div>
            ))}
          </div>
        </section>
      )}

      {error && (
        <div
          role="alert"
          className="rounded-xl border border-amber-500/35 bg-amber-500/8 px-4 py-2.5 text-xs text-amber-200"
        >
          {error}
        </div>
      )}

      {/* Main Leaderboard Table */}
      <section className="surface-card overflow-hidden">
        {loading && !data ? (
          <div className="space-y-2 p-4">
            <Skeleton className="h-8 w-full" />
            <Skeleton className="h-8 w-full" />
            <Skeleton className="h-8 w-full" />
          </div>
        ) : !data || data.items.length === 0 ? (
          <div className="space-y-2 px-4 py-8 text-center text-xs text-[var(--text-muted)]">
            <p>
              No cached benchmark records match this view yet. Click{" "}
              <span className="text-[var(--text-primary)]">Refresh Benchmarks</span> to fetch live verified datasets.
            </p>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-xs">
              <thead>
                <tr className="border-b border-[var(--border-subtle)] text-[11px] uppercase tracking-wider text-[var(--text-muted)]">
                  <th className="px-3 py-2.5 font-medium">Cmp</th>
                  <th className="px-3 py-2.5 font-medium">Rank</th>
                  <th className="px-3 py-2.5 font-medium">
                    {entityType === "model" ? "Model & Config" : "Agent System & Harness"}
                  </th>
                  <th className="px-3 py-2.5 font-medium">Score</th>
                  <th className="px-3 py-2.5 font-medium">Pricing (In / Cached / Out)</th>
                  <th className="px-3 py-2.5 font-medium">Context</th>
                  <th className="px-3 py-2.5 font-medium">Value</th>
                  <th className="px-3 py-2.5 font-medium">Provenance</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)]">
                {data.items.map((item) => {
                  const selected = compareKeys.includes(item.entry_key);
                  return (
                    <tr
                      key={item.entry_key}
                      className={cn(
                        "transition-colors hover:bg-[var(--surface-2)]/40",
                        selected && "bg-[var(--surface-2)]/60",
                      )}
                    >
                      <td className="px-3 py-2.5">
                        <input
                          type="checkbox"
                          aria-label={`Compare ${item.name}`}
                          checked={selected}
                          onChange={() => toggleCompare(item.entry_key)}
                        />
                      </td>
                      <td className="px-3 py-2.5 font-mono-tabular font-semibold text-[var(--text-primary)]">
                        #{item.rank ?? "—"}
                      </td>
                      <td className="px-3 py-2.5">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-mono font-medium text-[var(--text-primary)]">
                            {item.name}
                          </span>
                          {item.open_weight && (
                            <span className="rounded border border-emerald-500/30 bg-emerald-500/10 px-1.5 py-0.5 text-[10px] text-emerald-300">
                              Open-weight
                            </span>
                          )}
                        </div>
                        <div className="mt-0.5 text-[11px] text-[var(--text-muted)]">
                          {item.provider}
                          {item.reasoning_config ? ` · ${item.reasoning_config}` : ""}
                          {item.agent_harness ? ` · Harness: ${item.agent_harness}` : ""}
                          {item.eval_date ? ` · Eval ${item.eval_date}` : ""}
                        </div>
                      </td>
                      <td className="px-3 py-2.5 font-mono-tabular font-semibold text-[var(--text-primary)]">
                        {item.score != null ? `${item.score.toFixed(2)}%` : "Unranked"}
                      </td>
                      <td className="px-3 py-2.5 font-mono-tabular text-[var(--text-secondary)]">
                        {item.input_price_per_1m != null ? (
                          <span>
                            {fmtPrice(item.input_price_per_1m)} /{" "}
                            {fmtPrice(item.cached_input_price_per_1m)} /{" "}
                            {fmtPrice(item.output_price_per_1m)}
                          </span>
                        ) : (
                          <span className="text-[var(--text-muted)]">Unavailable</span>
                        )}
                      </td>
                      <td className="px-3 py-2.5 font-mono-tabular text-[var(--text-secondary)]">
                        {fmtCtx(item.context_window)}
                      </td>
                      <td className="px-3 py-2.5 font-mono-tabular text-[var(--text-secondary)]">
                        {item.value_index != null ? item.value_index.toFixed(1) : "—"}
                      </td>
                      <td className="px-3 py-2.5">
                        <div className="flex items-center gap-2 text-[11px]">
                          <span
                            className={
                              item.verification === "independent"
                                ? "text-emerald-300"
                                : "text-amber-300"
                            }
                          >
                            {item.verification === "independent" ? "Independent" : "Vendor"}
                          </span>
                          <a
                            href={item.docs_url || item.source_url}
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex items-center gap-0.5 text-[var(--accent-soft)] hover:underline"
                          >
                            <span>Source</span>
                            <ExternalLink className="size-3" />
                          </a>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}

        {/* Transparent Methodology & Freshness Footer */}
        {data && (
          <div className="space-y-2 border-t border-[var(--border-subtle)] bg-[var(--bg-base)]/50 px-4 py-3 text-[11px] text-[var(--text-muted)]">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span>
                <strong className="text-[var(--text-secondary)]">{data.benchmark.name}:</strong>{" "}
                {data.benchmark.methodology}
              </span>
              <a
                href={data.benchmark.source_url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 text-[var(--accent-soft)] hover:underline"
              >
                <span>Benchmark Report</span>
                <ArrowUpRight className="size-3" />
              </a>
            </div>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
              <span>{data.methodology_notes.value_formula}</span>
              <span>{data.methodology_notes.missing_fields}</span>
            </div>
            {data.sources.length > 0 && (
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1 font-mono-tabular">
                {data.sources.map((s) => (
                  <span key={s.source_id}>
                    {s.source_name}: {s.status} ({s.benchmark_version || s.item_count}) ·{" "}
                    {s.fetched_at.slice(0, 16).replace("T", " ")} UTC
                  </span>
                ))}
              </div>
            )}
          </div>
        )}
      </section>
    </div>
  );
}
