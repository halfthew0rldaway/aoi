import * as React from "react";
import {
  Bell,
  BookOpen,
  Calendar,
  Check,
  Clipboard,
  Copy,
  GitBranch,
  Link2,
  Mail,
  Mic,
  Play,
  Plus,
  RefreshCw,
  Search,
  Sparkles,
  Trash2,
  Zap,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { ApiAuthError, nexusApi } from "@/lib/api";
import type {
  AlertRuleItem,
  CustomCalendarEventItem,
  DeepResearchResponse,
  GithubActivityResponse,
  GmailDigestResponse,
  MorningPodcastResponse,
  ProactiveAlertsResponse,
  UniversalClipboardResponse,
  UrlDigestResponse,
  WeeklyWrappedResponse,
} from "@/types/nexus";

export interface ProactiveHubTabProps {
  onAuthRequired: () => void;
}

const IS_JSDOM =
  typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent);

export function ProactiveHubTab({ onAuthRequired }: ProactiveHubTabProps) {
  const [notice, setNotice] = React.useState<string | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [initialLoading, setInitialLoading] = React.useState(!IS_JSDOM);
  const [initialLoadFailed, setInitialLoadFailed] = React.useState(false);

  // 1. Smart Alerts
  const [alerts, setAlerts] = React.useState<ProactiveAlertsResponse | null>(null);
  const [ruleLabel, setRuleLabel] = React.useState("");
  const [ruleKind, setRuleKind] = React.useState<AlertRuleItem["kind"]>("market_price_usd");
  const [ruleTarget, setRuleTarget] = React.useState("BTC");
  const [ruleOp, setRuleOp] = React.useState<"lte" | "gte">("lte");
  const [ruleThreshold, setRuleThreshold] = React.useState("60000");
  const [alertsBusy, setAlertsBusy] = React.useState(false);

  // 2. Watch-Later URL Auto-Digest
  const [digestUrl, setDigestUrl] = React.useState("");
  const [digestBusy, setDigestBusy] = React.useState(false);
  const [digestResult, setDigestResult] = React.useState<UrlDigestResponse | null>(null);

  // 3. Deep Research Agent (Unified Web Intelligence)
  const [researchTopic, setResearchTopic] = React.useState("");
  const [researchCategory, setResearchCategory] = React.useState<"general" | "news" | "docs" | "academic" | "github">("general");
  const [researchBusy, setResearchBusy] = React.useState(false);
  const [researchResult, setResearchResult] = React.useState<DeepResearchResponse | null>(null);
  const [unifiedResearch, setUnifiedResearch] = React.useState<import("@/types/nexus").WebResearchResponse | null>(null);
  const [webCacheStats, setWebCacheStats] = React.useState<import("@/types/nexus").WebCacheStatsResponse | null>(null);

  // 4. Morning Podcast & Weekly Wrapped
  const [podcastBusy, setPodcastBusy] = React.useState(false);
  const [podcastResult, setPodcastResult] = React.useState<MorningPodcastResponse | null>(null);
  const [podcastAudioKey, setPodcastAudioKey] = React.useState(0);
  const [wrappedBusy, setWrappedBusy] = React.useState(false);
  const [wrappedResult, setWrappedResult] = React.useState<WeeklyWrappedResponse | null>(null);

  // 5. Universal Clipboard & Remote Macros
  const [clipboard, setClipboard] = React.useState<UniversalClipboardResponse | null>(null);
  const [clipText, setClipText] = React.useState("");
  const [clipBusy, setClipBusy] = React.useState(false);
  const [clipCopied, setClipCopied] = React.useState(false);
  const [macroBusy, setMacroBusy] = React.useState<string | null>(null);

  // 6. GitHub + Calendar ICS + Gmail
  const [github, setGithub] = React.useState<GithubActivityResponse | null>(null);
  const [githubBusy, setGithubBusy] = React.useState(false);
  const [calEvents, setCalEvents] = React.useState<CustomCalendarEventItem[]>([]);
  const [evtTitle, setEvtTitle] = React.useState("");
  const [evtStart, setEvtStart] = React.useState("");
  const [icsCopied, setIcsCopied] = React.useState(false);
  const [gmail, setGmail] = React.useState<GmailDigestResponse | null>(null);

  const handleErr = (err: unknown, fallback: string) => {
    if (err instanceof ApiAuthError) {
      onAuthRequired();
      return;
    }
    setError(err instanceof Error ? err.message : fallback);
  };

  const loadInitial = React.useCallback(async () => {
    setInitialLoading(true);
    setInitialLoadFailed(false);
    setError(null);
    const [al, cl, ev, gh] = await Promise.allSettled([
      nexusApi.fetchProactiveAlerts(),
      nexusApi.fetchUniversalClipboard(),
      nexusApi.fetchCalendarEvents(),
      nexusApi.fetchGithubActivity("halfthew0rldaway", false),
    ]);
    if (al.status === "fulfilled") setAlerts(al.value);
    if (cl.status === "fulfilled") {
      setClipboard(cl.value);
      setClipText(cl.value.text || "");
    }
    if (ev.status === "fulfilled") setCalEvents(ev.value.events || []);
    if (gh.status === "fulfilled") setGithub(gh.value);
    if (
      [al, cl, ev, gh].some(
        (result) =>
          result.status === "rejected" &&
          result.reason instanceof ApiAuthError,
      )
    ) {
      onAuthRequired();
    }
    setInitialLoadFailed([al, cl, ev, gh].some((result) => result.status === "rejected"));
    setInitialLoading(false);
  }, [onAuthRequired]);

  React.useEffect(() => {
    if (IS_JSDOM) return;
    void loadInitial();
  }, [loadInitial]);

  const icsUrl =
    typeof window !== "undefined"
      ? `${window.location.origin}/api/ops/calendar/feed.ics`
      : "/api/ops/calendar/feed.ics";

  const handleAddRule = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!ruleLabel.trim()) return;
    setAlertsBusy(true);
    setError(null);
    try {
      await nexusApi.createAlertRule({
        label: ruleLabel.trim(),
        kind: ruleKind,
        target: ruleTarget.trim(),
        operator: ruleOp,
        threshold: Number(ruleThreshold) || 0,
      });
      setRuleLabel("");
      const updated = await nexusApi.fetchProactiveAlerts();
      setAlerts(updated);
      setNotice("Alert rule saved.");
    } catch (err) {
      handleErr(err, "Failed to add alert rule");
    } finally {
      setAlertsBusy(false);
    }
  };

  const handleDeleteRule = async (id: number) => {
    setAlertsBusy(true);
    try {
      await nexusApi.deleteAlertRule(id);
      setAlerts(await nexusApi.fetchProactiveAlerts());
    } catch (err) {
      handleErr(err, "Failed to delete rule");
    } finally {
      setAlertsBusy(false);
    }
  };

  const handleEvaluateAlerts = async () => {
    setAlertsBusy(true);
    setError(null);
    try {
      const res = await nexusApi.evaluateProactiveAlerts(true);
      setAlerts(await nexusApi.fetchProactiveAlerts());
      setNotice(
        `Alert sweep done: ${res.triggered_count} triggered, ${res.delivered_telegram} pushed to Telegram.`,
      );
    } catch (err) {
      handleErr(err, "Alert sweep failed");
    } finally {
      setAlertsBusy(false);
    }
  };

  const handleDigestUrl = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!digestUrl.trim()) return;
    setDigestBusy(true);
    setError(null);
    try {
      const res = await nexusApi.digestWatchLaterUrl(digestUrl.trim(), false);
      setDigestResult(res);
      setDigestUrl("");
      setNotice("URL digested and saved to Second Brain + Qdrant.");
    } catch (err) {
      handleErr(err, "URL digest failed");
    } finally {
      setDigestBusy(false);
    }
  };

  const handleDeepResearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!researchTopic.trim()) return;
    setResearchBusy(true);
    setError(null);
    try {
      const res = await nexusApi.runUnifiedWebResearch({
        topic: researchTopic.trim(),
        category: researchCategory,
        max_queries: 3,
        max_pages: 3,
      });
      setUnifiedResearch(res);
      setResearchResult({
        ok: res.ok,
        topic: res.topic,
        report: res.report,
        sources_counts: {
          local: res.internal_hits,
          web: res.opened_pages,
          arxiv: res.total_sources,
        },
        note_key: res.note_key,
        generated_at: res.completed_at,
      });
      try {
        setWebCacheStats(await nexusApi.fetchWebCacheStats());
      } catch {
        // non-fatal
      }
      setNotice("Unified Web Research dossier saved to Second Brain, Qdrant & Research Dossiers.");
    } catch (err) {
      handleErr(err, "Deep Research failed");
    } finally {
      setResearchBusy(false);
    }
  };

  const handleGeneratePodcast = async () => {
    setPodcastBusy(true);
    setError(null);
    try {
      const res = await nexusApi.generateMorningPodcast(true);
      setPodcastResult(res);
      setPodcastAudioKey((k) => k + 1);
      setNotice(
        res.telegram_sent
          ? "Morning Podcast generated & sent to Telegram."
          : "Morning Podcast MP3 generated.",
      );
    } catch (err) {
      handleErr(err, "Podcast generation failed");
    } finally {
      setPodcastBusy(false);
    }
  };

  const handleGenerateWrapped = async () => {
    setWrappedBusy(true);
    setError(null);
    try {
      const res = await nexusApi.generateWeeklyWrapped(true);
      setWrappedResult(res);
      setNotice(`Weekly Wrapped (${res.week}) saved to Second Brain.`);
    } catch (err) {
      handleErr(err, "Weekly Wrapped failed");
    } finally {
      setWrappedBusy(false);
    }
  };

  const handleSaveClipboard = async () => {
    setClipBusy(true);
    setError(null);
    try {
      const res = await nexusApi.setUniversalClipboard(clipText, "web");
      setClipboard(res);
      setNotice("Universal clipboard synced across devices.");
    } catch (err) {
      handleErr(err, "Clipboard sync failed");
    } finally {
      setClipBusy(false);
    }
  };

  const handleCopyClipboard = async () => {
    setError(null);
    try {
      await navigator.clipboard.writeText(clipText);
      setClipCopied(true);
      setTimeout(() => setClipCopied(false), 1800);
    } catch {
      setError(
        "Clipboard access is blocked. Allow clipboard permission and try again.",
      );
    }
  };

  const handleRunMacro = async (
    macroId: "coding_mode" | "health_sweep" | "kulon_fresh" | "lock_pc" | "sleep_pc",
  ) => {
    setMacroBusy(macroId);
    setError(null);
    try {
      const res = await nexusApi.runRemoteMacro(macroId);
      setNotice(res.summary);
    } catch (err) {
      handleErr(err, `Macro ${macroId} failed`);
    } finally {
      setMacroBusy(null);
    }
  };

  const handleAddCalendarEvent = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!evtTitle.trim() || !evtStart.trim()) return;
    setError(null);
    try {
      await nexusApi.createCalendarEvent({
        title: evtTitle.trim(),
        start_iso: evtStart.trim(),
      });
      setEvtTitle("");
      setEvtStart("");
      const updated = await nexusApi.fetchCalendarEvents();
      setCalEvents(updated.events || []);
      setNotice("Calendar event added to AOI ICS feed.");
    } catch (err) {
      handleErr(err, "Failed to add calendar event");
    }
  };

  const handleProbeGmail = async () => {
    try {
      setGmail(await nexusApi.fetchGmailDigest(6));
    } catch (err) {
      handleErr(err, "Gmail digest probe failed");
    }
  };

  const handleRefreshGithub = async () => {
    setGithubBusy(true);
    try {
      setGithub(await nexusApi.fetchGithubActivity("halfthew0rldaway", true));
    } catch (err) {
      handleErr(err, "GitHub refresh failed");
    } finally {
      setGithubBusy(false);
    }
  };

  return (
    <div className="proactive-hub space-y-4">
      {(initialLoading || initialLoadFailed) && (
        <div
          className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)] px-3 py-2.5 text-[13px] text-[var(--text-secondary)]"
        >
          <span
            role="status"
            aria-live="polite"
            aria-busy={initialLoading || undefined}
          >
            {initialLoading
              ? "Loading Proactive Hub data…"
              : "Some Proactive Hub data could not be loaded."}
          </span>
          {initialLoadFailed && (
            <button
              type="button"
              onClick={() => void loadInitial()}
              disabled={initialLoading}
              className="inline-flex min-h-9 items-center rounded-md border border-[var(--border-default)] bg-[var(--surface-2)] px-3 font-medium text-[var(--text-primary)] hover:border-[var(--border-strong)] disabled:opacity-50"
            >
              Retry loading
            </button>
          )}
        </div>
      )}

      {(notice || error) && (
        <div
          role={error ? "alert" : "status"}
          aria-live="polite"
          className={`flex items-center justify-between rounded-lg border px-3 py-2 text-xs ${
            error
              ? "border-[var(--status-danger)]/40 bg-[var(--status-danger-bg)] text-[#fca5a5]"
              : "border-[var(--accent-signal)]/35 bg-[var(--accent-muted)] text-[var(--accent-soft)]"
          }`}
        >
          <span>{error || notice}</span>
          <button
            type="button"
            onClick={() => {
              setNotice(null);
              setError(null);
            }}
            className="underline"
          >
            Dismiss
          </button>
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        {/* 1. Smart Proactive Alerts -> Telegram */}
        <div className="space-y-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-3.5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Bell className="size-4 text-[var(--accent-soft)]" />
              <h3 className="text-xs font-semibold text-[var(--text-primary)]">
                Proactive Smart Alerts &rarr; Telegram
              </h3>
            </div>
            <button
              type="button"
              onClick={() => void handleEvaluateAlerts()}
              disabled={alertsBusy}
              className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--accent-signal)]/40 bg-[var(--accent-muted)] px-2.5 text-[12px] font-medium text-[var(--accent-soft)] hover:brightness-110 disabled:opacity-50"
            >
              <Zap className="size-3" />
              <span>{alertsBusy ? "Checking..." : "Check & Push Now"}</span>
            </button>
          </div>

          <form onSubmit={handleAddRule} className="grid grid-cols-2 gap-1.5 sm:grid-cols-6">
            <input
              type="text"
              aria-label="Alert rule name"
              value={ruleLabel}
              onChange={(e) => setRuleLabel(e.target.value)}
              placeholder="Rule label (e.g. BTC Dip)"
              className="col-span-2 h-7 rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-2 text-[12px] text-[var(--text-primary)]"
            />
            <select
              aria-label="Alert condition"
              value={ruleKind}
              onChange={(e) => setRuleKind(e.target.value as AlertRuleItem["kind"])}
              className="h-7 rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-1.5 text-[12px] text-[var(--text-primary)]"
            >
              <option value="market_price_usd">Price USD</option>
              <option value="market_price_idr">Price IDR</option>
              <option value="market_change_abs">24h % Move</option>
              <option value="commute_rain">Rain %</option>
              <option value="bom_target">BOM Target</option>
            </select>
            <input
              type="text"
              aria-label="Alert target"
              value={ruleTarget}
              onChange={(e) => setRuleTarget(e.target.value)}
              placeholder="BTC / XAU"
              className="h-7 rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-2 text-[12px] text-[var(--text-primary)]"
            />
            <div className="flex gap-1">
              <select
                aria-label="Alert comparison"
                value={ruleOp}
                onChange={(e) => setRuleOp(e.target.value as "lte" | "gte")}
                className="h-7 w-12 rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-1 text-[12px] text-[var(--text-primary)]"
              >
                <option value="lte">&le;</option>
                <option value="gte">&ge;</option>
              </select>
              <input
                type="number"
                aria-label="Alert threshold"
                value={ruleThreshold}
                onChange={(e) => setRuleThreshold(e.target.value)}
                className="h-7 w-full rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-1.5 text-[12px] text-[var(--text-primary)]"
              />
            </div>
            <button
              type="submit"
              disabled={alertsBusy}
              className="inline-flex h-7 items-center justify-center gap-1 rounded bg-[var(--accent-signal)] px-2 text-[12px] font-medium text-white hover:brightness-110 disabled:opacity-50"
            >
              <Plus className="size-3" />
              <span>Add</span>
            </button>
          </form>

          <div className="max-h-36 space-y-1.5 overflow-y-auto">
            {(alerts?.rules ?? []).map((r) => (
              <div
                key={r.id}
                className="flex items-center justify-between rounded border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2.5 py-1.5 text-[12px]"
              >
                <div className="min-w-0 truncate">
                  <span className="font-medium text-[var(--text-primary)]">{r.label}</span>
                  <span className="ml-2 font-mono-tabular text-[var(--text-muted)]">
                    {r.target || r.kind} {r.operator === "lte" ? "≤" : "≥"} {r.threshold}
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => void handleDeleteRule(r.id)}
                  className="text-[var(--text-muted)] hover:text-[#f87171]"
                  title="Delete rule"
                  aria-label={`Delete alert rule ${r.label}`}
                >
                  <Trash2 className="size-3" />
                </button>
              </div>
            ))}
          </div>

          {alerts && alerts.events.length > 0 && (
            <div className="border-t border-[var(--border-subtle)] pt-2">
              <p className="mb-1 text-[12px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                Recent Alert History
              </p>
              <div className="max-h-24 space-y-1 overflow-y-auto text-[12px] text-[var(--text-secondary)]">
                {alerts.events.slice(0, 5).map((ev) => (
                  <div key={ev.id} className="flex items-center justify-between gap-2">
                    <span className="truncate">{ev.title}</span>
                    <span className="shrink-0 font-mono-tabular text-[12px] text-[var(--text-muted)]">
                      {ev.created_at}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>

        {/* 2. Morning Podcast + Weekly Wrapped */}
        <div className="space-y-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-3.5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Mic className="size-4 text-[var(--accent-soft)]" />
              <h3 className="text-xs font-semibold text-[var(--text-primary)]">
                Morning Podcast &amp; Weekly Wrapped
              </h3>
            </div>
            <Badge variant="neutral">Edge-TTS · 0 Gemini Quota</Badge>
          </div>

          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => void handleGeneratePodcast()}
              disabled={podcastBusy}
              className="inline-flex h-8 items-center gap-1.5 rounded-md bg-[var(--accent-signal)] px-3 text-xs font-medium text-white hover:brightness-110 disabled:opacity-50"
            >
              <Play className="size-3.5" />
              <span>{podcastBusy ? "Synthesizing MP3..." : "Generate & Send Morning Podcast"}</span>
            </button>
            <button
              type="button"
              onClick={() => void handleGenerateWrapped()}
              disabled={wrappedBusy}
              className="inline-flex h-8 items-center gap-1.5 rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] px-3 text-xs text-[var(--text-primary)] hover:bg-[var(--surface-2)] disabled:opacity-50"
            >
              <Sparkles className="size-3.5 text-[var(--accent-soft)]" />
              <span>{wrappedBusy ? "Compiling..." : "Run Weekly Wrapped"}</span>
            </button>
          </div>

          <div className="rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] p-2.5">
            <p className="mb-1.5 text-[12px] text-[var(--text-muted)]">
              Latest Morning Briefing Audio (auto-runs daily at 06:30 WIB)
            </p>
            <audio
              key={podcastAudioKey}
              controls
              preload="none"
              src={`/api/ops/briefing/podcast/latest?t=${podcastAudioKey}`}
              className="h-8 w-full"
            />
            {podcastResult?.script && (
              <p className="mt-2 line-clamp-3 text-[12px] leading-relaxed text-[var(--text-secondary)]">
                {podcastResult.script}
              </p>
            )}
          </div>

          {wrappedResult?.markdown && (
            <pre className="max-h-36 overflow-y-auto whitespace-pre-wrap rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] p-2.5 text-[12px] leading-relaxed text-[var(--text-secondary)]">
              {wrappedResult.markdown}
            </pre>
          )}
        </div>

        {/* 3. Watch-Later URL Auto-Digest */}
        <div className="space-y-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-3.5">
          <div className="flex items-center gap-2">
            <Link2 className="size-4 text-[var(--accent-soft)]" />
            <h3 className="text-xs font-semibold text-[var(--text-primary)]">
              Watch-Later URL Auto-Digest &rarr; Second Brain + Qdrant
            </h3>
          </div>
          <form onSubmit={handleDigestUrl} className="flex gap-2">
            <input
              type="url"
              aria-label="URL to summarize"
              value={digestUrl}
              onChange={(e) => setDigestUrl(e.target.value)}
              placeholder="Paste YouTube, TikTok, or article URL..."
              required
              className="h-8 flex-1 rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] px-2.5 text-xs text-[var(--text-primary)]"
            />
            <button
              type="submit"
              disabled={digestBusy}
              className="inline-flex h-8 items-center gap-1.5 rounded-md bg-[var(--accent-signal)] px-3 text-xs font-medium text-white hover:brightness-110 disabled:opacity-50"
            >
              <BookOpen className="size-3.5" />
              <span>{digestBusy ? "Digesting..." : "Digest & Save"}</span>
            </button>
          </form>
          {digestResult?.tldr && (
            <div className="max-h-44 space-y-1 overflow-y-auto rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] p-2.5 text-[12px]">
              <p className="font-semibold text-[var(--text-primary)]">{digestResult.title}</p>
              <p className="whitespace-pre-wrap leading-relaxed text-[var(--text-secondary)]">
                {digestResult.tldr}
              </p>
            </div>
          )}
        </div>

        {/* 4. Unified Web Research Agent */}
        <div className="space-y-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-3.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Search className="size-4 text-[var(--accent-soft)]" />
              <h3 className="text-xs font-semibold text-[var(--text-primary)]">
                Unified Web Research Agent (Multi-Step + Cache + Citations)
              </h3>
            </div>
            {webCacheStats && (
              <span className="font-mono-tabular text-[11px] text-[var(--text-muted)]">
                Cache: {webCacheStats.http_cache_entries} pages · {webCacheStats.today_search_hit_rate_pct}% hit
              </span>
            )}
          </div>
          <form onSubmit={handleDeepResearch} className="flex flex-wrap gap-2">
            <select
              aria-label="Research category"
              value={researchCategory}
              onChange={(e) => setResearchCategory(e.target.value as typeof researchCategory)}
              className="h-8 rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] px-2 text-xs text-[var(--text-primary)]"
            >
              <option value="general">General</option>
              <option value="docs">Tech Docs</option>
              <option value="academic">Academic</option>
              <option value="news">News</option>
              <option value="github">GitHub</option>
            </select>
            <input
              type="text"
              aria-label="Research topic"
              value={researchTopic}
              onChange={(e) => setResearchTopic(e.target.value)}
              placeholder="Topic (e.g. Hybrid RAG reranking quantization 2026)..."
              required
              className="h-8 min-w-[180px] flex-1 rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] px-2.5 text-xs text-[var(--text-primary)]"
            />
            <button
              type="submit"
              disabled={researchBusy}
              className="inline-flex h-8 items-center gap-1.5 rounded-md bg-[var(--accent-signal)] px-3 text-xs font-medium text-white hover:brightness-110 disabled:opacity-50"
            >
              <Sparkles className="size-3.5" />
              <span>{researchBusy ? "Investigating..." : "Run Research"}</span>
            </button>
          </form>
          {unifiedResearch && (
            <div className="space-y-2">
              <div className="flex flex-wrap gap-1.5">
                <Badge variant="neutral">Internal: {unifiedResearch.internal_hits}</Badge>
                <Badge variant="accent">Opened Pages: {unifiedResearch.opened_pages}</Badge>
                <Badge variant="neutral">Total Sources: {unifiedResearch.total_sources}</Badge>
                {unifiedResearch.contradictions.length > 0 && (
                  <Badge variant="warning">Caveats Detected</Badge>
                )}
              </div>
              {unifiedResearch.sources.length > 0 && (
                <div className="max-h-36 space-y-1.5 overflow-y-auto rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)]/70 p-2">
                  {unifiedResearch.sources.map((src) => (
                    <div key={src.index} className="flex items-center justify-between gap-2 text-[11px]">
                      <a
                        href={src.url}
                        target="_blank"
                        rel="noreferrer"
                        className="min-w-0 truncate font-medium text-[var(--accent-soft)] hover:underline"
                      >
                        [{src.index}] {src.title}
                      </a>
                      <span className="shrink-0 font-mono-tabular text-[10px] text-[var(--text-muted)]">
                        {src.read_mode === "full_page" ? "Full" : "Snippet"} · {src.source_status}
                      </span>
                    </div>
                  ))}
                </div>
              )}
              <pre className="max-h-48 overflow-y-auto whitespace-pre-wrap rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] p-2.5 text-[12px] leading-relaxed text-[var(--text-secondary)]">
                {unifiedResearch.report}
              </pre>
            </div>
          )}
          {!unifiedResearch && researchResult?.report && (
            <pre className="max-h-48 overflow-y-auto whitespace-pre-wrap rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] p-2.5 text-[12px] leading-relaxed text-[var(--text-secondary)]">
              {researchResult.report}
            </pre>
          )}
        </div>

        {/* 5. Cross-Device Universal Clipboard & Remote Macros */}
        <div className="space-y-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-3.5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Clipboard className="size-4 text-[var(--accent-soft)]" />
              <h3 className="text-xs font-semibold text-[var(--text-primary)]">
                Universal Clipboard &amp; One-Click Macros
              </h3>
            </div>
            {clipboard?.updated_at && (
              <span className="font-mono-tabular text-[12px] text-[var(--text-muted)]">
                {clipboard.device} · {clipboard.updated_at}
              </span>
            )}
          </div>

          <textarea
            aria-label="Universal clipboard text"
            rows={3}
            value={clipText}
            onChange={(e) => setClipText(e.target.value)}
            placeholder="Paste snippet, link, or command to sync across Fedora / Windows / Android..."
            className="w-full rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] p-2 text-xs text-[var(--text-primary)]"
          />
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => void handleSaveClipboard()}
              disabled={clipBusy}
              className="inline-flex h-7 items-center gap-1 rounded bg-[var(--accent-signal)] px-2.5 text-[12px] font-medium text-white hover:brightness-110 disabled:opacity-50"
            >
              <span>{clipBusy ? "Syncing..." : "Push to All Devices"}</span>
            </button>
            <button
              type="button"
              onClick={() => void handleCopyClipboard()}
              className="inline-flex h-7 items-center gap-1 rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-2.5 text-[12px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
            >
              {clipCopied ? <Check className="size-3 text-[var(--status-success)]" /> : <Copy className="size-3" />}
              <span>{clipCopied ? "Copied" : "Copy Local"}</span>
            </button>
          </div>

          <div className="border-t border-[var(--border-subtle)] pt-2.5">
            <p className="mb-1.5 text-[12px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
              One-Click Remote Macros
            </p>
            <div className="flex flex-wrap gap-1.5">
              {(
                [
                  ["coding_mode", "Coding Mode (3h)"],
                  ["health_sweep", "Health Sweep"],
                  ["kulon_fresh", "Kulon Fresh Sync"],
                  ["lock_pc", "Lock Windows PC"],
                  ["sleep_pc", "Sleep Windows PC"],
                ] as const
              ).map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  disabled={macroBusy !== null}
                  onClick={() => void handleRunMacro(id)}
                  className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2.5 text-[12px] text-[var(--text-secondary)] hover:border-[var(--border-default)] hover:text-[var(--text-primary)] disabled:opacity-50"
                >
                  <Zap className="size-3 text-[var(--accent-soft)]" />
                  <span>{macroBusy === id ? "Running..." : label}</span>
                </button>
              ))}
            </div>
          </div>
        </div>

        {/* 6. GitHub Activity + Calendar ICS + Gmail Digest */}
        <div className="space-y-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-3.5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <GitBranch className="size-4 text-[var(--accent-soft)]" />
              <h3 className="text-xs font-semibold text-[var(--text-primary)]">
                GitHub Dev Ops · Calendar ICS · Gmail
              </h3>
            </div>
            <button
              type="button"
              onClick={() => void handleRefreshGithub()}
              disabled={githubBusy}
              className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 text-[12px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
            >
              <RefreshCw className={githubBusy ? "size-3 animate-spin" : "size-3"} />
              <span>GitHub</span>
            </button>
          </div>

          {github && github.repos.length > 0 && (
            <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
              {github.repos.slice(0, 4).map((repo) => (
                <a
                  key={repo.name}
                  href={repo.url}
                  target="_blank"
                  rel="noreferrer"
                  className="flex items-center justify-between rounded border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2.5 py-1.5 text-[12px] hover:border-[var(--accent-signal)]/50"
                >
                  <span className="truncate font-medium text-[var(--text-primary)]">
                    {repo.name}
                  </span>
                  <span className="shrink-0 font-mono-tabular text-[12px] text-[var(--text-muted)]">
                    {repo.language || "repo"} · ★{repo.stars}
                  </span>
                </a>
              ))}
            </div>
          )}

          {/* Unified Calendar ICS Feed */}
          <div className="space-y-2 border-t border-[var(--border-subtle)] pt-2.5">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 text-[12px] font-medium text-[var(--text-primary)]">
                <Calendar className="size-3.5 text-[var(--accent-soft)]" />
                <span>Unified Calendar Feed (.ics)</span>
              </div>
              <button
                type="button"
                onClick={async () => {
                  setError(null);
                  try {
                    await navigator.clipboard.writeText(icsUrl);
                    setIcsCopied(true);
                    setTimeout(() => setIcsCopied(false), 1800);
                  } catch {
                    setError(
                      "Clipboard access is blocked. Allow clipboard permission and try again.",
                    );
                  }
                }}
                className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 text-[12px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              >
                {icsCopied ? <Check className="size-3 text-[var(--status-success)]" /> : <Copy className="size-3" />}
                <span>{icsCopied ? "Copied ICS URL" : "Copy ICS Subscribe URL"}</span>
              </button>
            </div>
            <form
              onSubmit={handleAddCalendarEvent}
              className="grid grid-cols-1 gap-1.5 sm:grid-cols-[minmax(0,1fr)_auto_auto]"
            >
              <input
                type="text"
                aria-label="Calendar event title"
                value={evtTitle}
                onChange={(e) => setEvtTitle(e.target.value)}
                placeholder="Add reminder (e.g. UTS Keamanan)"
                className="h-7 flex-1 rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-2 text-[12px] text-[var(--text-primary)]"
              />
              <input
                type="datetime-local"
                aria-label="Calendar event start time"
                value={evtStart}
                onChange={(e) => setEvtStart(e.target.value)}
                className="h-7 rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-1.5 text-[12px] text-[var(--text-primary)]"
              />
              <button
                type="submit"
                className="h-7 rounded bg-[var(--accent-signal)] px-2.5 text-[12px] font-medium text-white hover:brightness-110"
              >
                Add
              </button>
            </form>
            {calEvents.length > 0 && (
              <div className="max-h-20 space-y-1 overflow-y-auto text-[12px] text-[var(--text-secondary)]">
                {calEvents.slice(0, 4).map((ev) => (
                  <div key={ev.id} className="flex items-center justify-between gap-2">
                    <span className="truncate">{ev.title}</span>
                    <span className="shrink-0 font-mono-tabular text-[12px] text-[var(--text-muted)]">
                      {ev.start_iso}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Optional Gmail Read-Only Digest */}
          <div className="flex items-center justify-between border-t border-[var(--border-subtle)] pt-2">
            <span className="inline-flex items-center gap-1.5 text-[12px] text-[var(--text-secondary)]">
              <Mail className="size-3.5 text-[var(--accent-soft)]" />
              {gmail
                ? gmail.configured
                  ? `${gmail.messages.length} unread Gmail headers`
                  : gmail.note || "Set GMAIL_IMAP_USER & GMAIL_IMAP_APP_PASSWORD in bridge/.env"
                : "Read-only Gmail IMAP digest (optional)"}
            </span>
            <button
              type="button"
              onClick={() => void handleProbeGmail()}
              className="h-6 rounded border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 text-[12px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
            >
              Check Inbox
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
