import * as React from "react";
import {
  Brain,
  Check,
  Compass,
  Moon,
  Plus,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  Sparkles,
  Target,
  Trash2,
  Wand2,
  X,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { ApiAuthError, nexusApi } from "@/lib/api";
import type { EpisodeItem, LearningStatusResponse, PersonalFactItem, VectorStatusResponse } from "@/types/nexus";

export interface SelfLearningPanelProps {
  onAuthRequired: () => void;
  onRefreshAll?: () => void;
}

const IS_JSDOM =
  typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent);

function readFactHistory(raw?: string): Array<Record<string, unknown>> {
  try {
    const parsed: unknown = JSON.parse(raw ?? "[]");
    return Array.isArray(parsed) ? parsed.filter((item): item is Record<string, unknown> => !!item && typeof item === "object") : [];
  } catch {
    return [];
  }
}

export function SelfLearningPanel({
  onAuthRequired,
  onRefreshAll,
}: SelfLearningPanelProps) {
  const [status, setStatus] = React.useState<LearningStatusResponse | null>(null);
  const [vectorStatus, setVectorStatus] = React.useState<VectorStatusResponse | null>(null);
  const [archivedFacts, setArchivedFacts] = React.useState<PersonalFactItem[]>([]);
  const [episodes, setEpisodes] = React.useState<EpisodeItem[]>([]);
  const [showArchivedFacts, setShowArchivedFacts] = React.useState(false);
  const [cognitive, setCognitive] = React.useState<Awaited<
    ReturnType<typeof nexusApi.fetchCognitiveState>
  > | null>(null);
  const [busy, setBusy] = React.useState<string | null>(null);
  const [notice, setNotice] = React.useState<string | null>(null);

  // Quick-add forms
  const [predClaim, setPredClaim] = React.useState("");
  const [predProb, setPredProb] = React.useState(70);
  const [predDomain, setPredDomain] = React.useState("bom");
  const [reflexRule, setReflexRule] = React.useState("");
  const [reflexSymptom, setReflexSymptom] = React.useState("");
  const [skillTopic, setSkillTopic] = React.useState("");
  const [factText, setFactText] = React.useState("");
  const [factCategory, setFactCategory] = React.useState("context");

  const loadStatus = React.useCallback(async () => {
    try {
      const [res, vec, cog, archived, episodeResponse] = await Promise.all([
        nexusApi.fetchLearningStatus(),
        nexusApi.fetchVectorStatus().catch(() => null),
        nexusApi.fetchCognitiveState().catch(() => null),
        nexusApi.fetchArchivedPersonalFacts().catch(() => null),
        nexusApi.fetchLearningEpisodes(30).catch(() => null),
      ]);
      setStatus(res);
      if (vec) setVectorStatus(vec);
      if (cog) setCognitive(cog);
      if (archived) setArchivedFacts(archived.facts ?? []);
      if (episodeResponse) setEpisodes(episodeResponse.episodes ?? []);
    } catch {
      // ignore offline
    }
  }, []);

  React.useEffect(() => {
    if (IS_JSDOM) return;
    void loadStatus();
  }, [loadStatus]);

  const runAction = async (key: string, fn: () => Promise<string | void>) => {
    setBusy(key);
    setNotice(null);
    try {
      const msg = await fn();
      if (msg) setNotice(msg);
      await loadStatus();
      onRefreshAll?.();
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setNotice(err instanceof Error ? err.message : "Action failed");
    } finally {
      setBusy(null);
    }
  };

  const pendingCandidates = (status?.candidates ?? []).filter(
    (c) => c.status === "candidate",
  );
  const openGaps = (status?.gaps ?? []).filter((g) => g.status === "open");
  const openPredictions = (status?.predictions ?? []).filter(
    (p) => p.status === "open",
  );
  const pendingSkills = (status?.skill_drafts ?? []).filter(
    (s) => s.status === "pending",
  );
  const personalFacts = status?.personal_facts ?? [];
  const visibleFacts = showArchivedFacts ? archivedFacts : personalFacts;
  const interestSignals = status?.interest_signals ?? [];
  const webLearnings = status?.web_learnings ?? [];
  const dailyGrowth = status?.daily_growth;

  return (
    <div className="space-y-4">
      {/* KPI & Top Action Strip */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-3">
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <Badge variant="accent">
            Skills: {status?.installed_learning_skills.length ?? 0}/5 active
          </Badge>
          <Badge variant={status?.calibration.scored ? "success" : "neutral"}>
            Calibration:{" "}
            {status?.calibration.scored
              ? `${status.calibration.accuracy_pct}%`
              : "N/A (0 scored)"}
            {status?.calibration.mean_brier !== null &&
            status?.calibration.mean_brier !== undefined
              ? ` · Brier ${status.calibration.mean_brier}`
              : ""}
          </Badge>
          <Badge variant="neutral">
            Reflexions: {status?.reflexions.length ?? 0}
          </Badge>
          <Badge variant={openGaps.length > 0 ? "warning" : "neutral"}>
            Open Gaps: {openGaps.length}
          </Badge>
          <Badge variant={status?.pending_approvals ? "warning" : "neutral"}>
            Approvals: {status?.pending_approvals ?? 0}
          </Badge>
          <Badge variant={vectorStatus?.qdrant_reachable ? "success" : "neutral"}>
            {vectorStatus?.qdrant_reachable
              ? `Qdrant: ${vectorStatus.points_count} vecs · Rerank ON`
              : "Qdrant: Standby (FTS5)"}
          </Badge>
          {((vectorStatus?.pending_upserts ?? 0) + (vectorStatus?.pending_deletions ?? 0)) > 0 && (
            <Badge variant="warning">
              Index retry: {(vectorStatus?.pending_upserts ?? 0) + (vectorStatus?.pending_deletions ?? 0)}
            </Badge>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            disabled={busy !== null}
            onClick={() =>
              void runAction("vec-sync", async () => {
                const res = await nexusApi.syncVectorMemory(false);
                if (!res.ok) return res.error ?? "Qdrant offline — using FTS5 fallback.";
                return `Vector sync: ${res.upserted ?? 0} indexed, ${res.skipped ?? 0} unchanged, ${res.pruned ?? 0} pruned (${res.duration_ms ?? 0}ms).`;
              })
            }
            className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2.5 text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)] disabled:opacity-45"
          >
            <Sparkles className="size-3" />
            <span>{busy === "vec-sync" ? "Syncing..." : "Sync Vectors"}</span>
          </button>
          <button
            type="button"
            disabled={busy !== null}
            onClick={() =>
              void runAction("dream", async () => {
                const res = await nexusApi.runDreamConsolidation();
                return res.summary;
              })
            }
            className="inline-flex h-7 items-center gap-1.5 rounded-md border border-[var(--accent-signal)]/40 bg-[var(--accent-muted)] px-2.5 text-xs font-medium text-[var(--accent-soft)] hover:bg-[var(--accent-signal)]/25 disabled:opacity-45"
          >
            <Moon className="size-3" />
            <span>{busy === "dream" ? "Consolidating..." : "Run Dream Now"}</span>
          </button>

          <button
            type="button"
            disabled={busy !== null}
            onClick={() =>
              void runAction("gaps", async () => {
                const res = await nexusApi.scanKnowledgeGaps();
                return `Gap scan complete: ${res.new_gaps} new blind spot(s) found.`;
              })
            }
            className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2.5 text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)] disabled:opacity-45"
          >
            <Compass className="size-3" />
            <span>Scan Gaps</span>
          </button>

          <button
            type="button"
            disabled={busy !== null}
            onClick={() => void loadStatus()}
            className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
          >
            <RefreshCw className={busy ? "size-3 animate-spin" : "size-3"} />
          </button>
        </div>
      </div>

      {notice && (
        <div className="rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-3 py-2 text-xs text-[var(--text-secondary)]">
          {notice}
        </div>
      )}

      {/* Daily Growth + Personal Memory (Learned About You) + Live Web Knowledge */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className="space-y-2.5 rounded-lg border border-[var(--accent-signal)]/30 bg-[var(--bg-base)]/50 p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="flex items-center gap-1.5 text-xs font-medium text-[var(--text-primary)]">
              <Sparkles className="size-3.5 text-[var(--accent-soft)]" />
              <span>{showArchivedFacts ? "Archived Memories" : `Learned About You (${personalFacts.length})`}</span>
            </span>
            <div className="flex flex-wrap items-center gap-1.5 text-[10px]">
              <button
                type="button"
                onClick={() => setShowArchivedFacts((value) => !value)}
                className="rounded border border-[var(--border-subtle)] px-2 py-1 text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              >
                {showArchivedFacts ? "Show active" : `Archived (${archivedFacts.length})`}
              </button>
              <Badge variant="accent">
                +{dailyGrowth?.facts_today ?? 0} today
              </Badge>
              <Badge variant="neutral">
                +{dailyGrowth?.web_today ?? 0} web saved today
              </Badge>
              <Badge variant="neutral">
                +{dailyGrowth?.gaps_researched_today ?? 0} gaps studied
              </Badge>
            </div>
          </div>

          <form
            hidden={showArchivedFacts}
            className="flex flex-wrap gap-1.5"
            onSubmit={(e) => {
              e.preventDefault();
              if (factText.trim().length < 6) return;
              void runAction("add-fact", async () => {
                await nexusApi.addPersonalFact({
                  fact: factText.trim(),
                  category: factCategory,
                });
                setFactText("");
                return "Saved personal memory fact — AOI will remember this across all chats.";
              });
            }}
          >
            <select
              value={factCategory}
              onChange={(e) => setFactCategory(e.target.value)}
              aria-label="Personal fact category"
              className="h-7 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 text-xs text-[var(--text-primary)] focus:outline-none"
            >
              <option value="deadline">Deadline</option>
              <option value="goal">Goal</option>
              <option value="project">Project</option>
              <option value="preference">Preference</option>
              <option value="habit">Habit</option>
              <option value="context">Context</option>
            </select>
            <input
              type="text"
              value={factText}
              onChange={(e) => setFactText(e.target.value)}
              placeholder="Teach AOI something about you (auto-extracted from chat too)..."
              className="h-7 min-w-[160px] flex-1 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none"
            />
            <button
              type="submit"
              disabled={busy !== null || factText.trim().length < 6}
              className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--accent-signal)]/40 bg-[var(--accent-muted)] px-2.5 text-xs font-medium text-[var(--accent-soft)] disabled:opacity-45"
            >
              <Plus className="size-3" />
              <span>Remember</span>
            </button>
          </form>

          {visibleFacts.length === 0 ? (
            <p className="py-2 text-xs text-[var(--text-muted)]">
              {showArchivedFacts
                ? "No archived personal memories."
                : "AOI automatically captures supported deadlines, goals, projects, habits, and preferences from your chats."}
            </p>
          ) : (
            <ul className="max-h-48 space-y-1.5 overflow-y-auto pr-1">
              {visibleFacts.map((f) => {
                const history = readFactHistory(f.history_json).slice(-5);
                return (
                <li
                  key={f.id}
                  className="flex items-start justify-between gap-2 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] p-2 text-xs"
                >
                  <div className="min-w-0 space-y-0.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Badge variant="neutral">{f.category}</Badge>
                      <Badge variant={f.tier === 1 ? "warning" : "neutral"}>
                        {f.tier === 1 ? "Protected" : "Tier 2"}
                      </Badge>
                      <span className="font-mono-tabular text-[10px] text-[var(--text-muted)]">
                        recalled {f.times_recalled}x
                      </span>
                    </div>
                    <p className="text-[var(--text-primary)]">{f.fact}</p>
                    <p className="text-[10px] text-[var(--text-muted)]">
                      First mentioned: {f.first_mentioned_at ? f.first_mentioned_at.replace("T", " ") : "original time unknown"}
                      {f.source_platform ? ` · ${f.source_platform}` : ""}
                    </p>
                    <details className="pt-0.5 text-[10px] text-[var(--text-muted)]">
                      <summary className="cursor-pointer select-none">Memory details</summary>
                      <div className="space-y-0.5 pt-1">
                        <p>Recorded/updated: {f.updated_at || "unknown"}</p>
                        <p>
                          Event time: {f.event_time_start
                            ? `${f.event_time_start}${f.event_time_end && f.event_time_end !== f.event_time_start ? `–${f.event_time_end}` : ""} (${f.event_time_precision || "unknown precision"})`
                            : "not established"}
                        </p>
                        <p>Validity: {f.valid_from || "unknown"}{f.valid_to ? ` → ${f.valid_to}` : " → current or unspecified"}</p>
                        <p>Last discussed: {f.last_discussed_at || "unknown"} · Last confirmed: {f.last_confirmed_at || "unknown"}</p>
                        <p>Source: {f.source_platform || "unknown"}{f.conversation_id ? ` · conversation ${f.conversation_id}` : ""}</p>
                        {f.temporal_expression && <p>Original time phrase: “{f.temporal_expression}”</p>}
                        {history.map((revision, index) => (
                          <p key={`${f.id}-revision-${index}`}>
                            {String(revision.action ?? "revised")}
                            {revision.replaced_at ? ` · ${String(revision.replaced_at)}` : revision.at ? ` · ${String(revision.at)}` : ""}
                            {revision.fact ? ` · ${String(revision.fact)}` : ""}
                            {revision.reason ? ` · ${String(revision.reason)}` : ""}
                          </p>
                        ))}
                      </div>
                    </details>
                  </div>
                  <button
                    type="button"
                    aria-label={showArchivedFacts ? `Restore fact ${f.id}` : `Archive fact ${f.id}`}
                    onClick={() =>
                      void runAction(`${showArchivedFacts ? "restore" : "archive"}-fact-${f.id}`, async () => {
                        if (showArchivedFacts) {
                          await nexusApi.restorePersonalFact(f.id);
                          return "Restored personal fact to active memory.";
                        }
                        await nexusApi.deletePersonalFact(f.id);
                        return "Archived personal fact. It can be restored from Archived Memories.";
                      })
                    }
                    className="shrink-0 rounded p-1 text-[var(--text-muted)] hover:bg-[var(--status-danger-bg)] hover:text-[#fca5a5]"
                  >
                    {showArchivedFacts ? <RotateCcw className="size-3" /> : <Trash2 className="size-3" />}
                  </button>
                </li>
                );
              })}
            </ul>
          )}
          {!showArchivedFacts && (
            <details className="rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] p-2 text-xs">
              <summary className="cursor-pointer select-none text-[var(--text-secondary)]">
                Cross-conversation episodes ({episodes.length})
              </summary>
              {episodes.length === 0 ? (
                <p className="pt-2 text-[10px] text-[var(--text-muted)]">No meaningful episodes have been captured yet.</p>
              ) : (
                <ul className="mt-2 max-h-48 space-y-1.5 overflow-y-auto pr-1">
                  {episodes.map((episode) => (
                    <li key={episode.episode_id} className="rounded border border-[var(--border-subtle)] p-2">
                      <p className="text-[var(--text-primary)]">{episode.summary}</p>
                      <p className="mt-1 text-[10px] text-[var(--text-muted)]">
                        {episode.discussed_when} · {episode.source_platform || "source unknown"}
                        {episode.event_date
                          ? ` · mentioned date ${episode.event_date_end && episode.event_date_end !== episode.event_date ? `${episode.event_date}–${episode.event_date_end}` : episode.event_date} (${episode.event_date_precision})`
                          : " · event date unknown"}
                        {episode.related_episode_ids.length ? ` · ${episode.related_episode_ids.length} related` : ""}
                      </p>
                      <details className="mt-1 text-[10px] text-[var(--text-muted)]">
                        <summary className="cursor-pointer select-none">Episode source and details</summary>
                        <p>Conversation: {episode.conversation_id || "unknown"}</p>
                        <p>Message: {episode.message_id || "unknown"}</p>
                        <p>Source time: {episode.source_timestamp ?? "unknown"}</p>
                        <p>Topic: {episode.topic || "unspecified"} · Confidence {episode.confidence}</p>
                        {episode.temporal_expression && <p>Original relative phrase: “{episode.temporal_expression}”</p>}
                        {episode.decisions.length > 0 && <p>Decision: {episode.decisions.join("; ")}</p>}
                        {episode.tasks.length > 0 && <p>Related task: {episode.tasks.join("; ")}</p>}
                        {episode.unresolved.length > 0 && <p>Unresolved: {episode.unresolved.join("; ")}</p>}
                      </details>
                    </li>
                  ))}
                </ul>
              )}
            </details>
          )}
        </div>

        <div className="space-y-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/50 p-3">
          <div className="flex items-center justify-between gap-2">
            <span className="flex items-center gap-1.5 text-xs font-medium text-[var(--text-primary)]">
              <Compass className="size-3.5 text-[var(--accent-soft)]" />
              <span>Saved Live Web Knowledge ({webLearnings.length}) &amp; Crawler Focus</span>
            </span>
            <span className="text-[10px] text-[var(--text-muted)]">
              Auto-indexed into Second Brain
            </span>
          </div>

          {interestSignals.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[10px] text-[var(--text-muted)]">
                Auto-steering topics:
              </span>
              {interestSignals.slice(0, 8).map((sig) => (
                <Badge key={sig.topic} variant="neutral">
                  {sig.topic} ({sig.count}x)
                </Badge>
              ))}
            </div>
          )}

          {webLearnings.length === 0 ? (
            <p className="py-2 text-xs text-[var(--text-muted)]">
              Whenever AOI searches the live web to answer a question, the distilled answer and sources are permanently saved here and into Second Brain FTS5.
            </p>
          ) : (
            <ul className="max-h-48 space-y-1.5 overflow-y-auto pr-1">
              {webLearnings.slice(0, 12).map((w) => (
                <li
                  key={w.id}
                  className="rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] p-2 text-xs"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate font-medium text-[var(--text-primary)]">
                      {w.query}
                    </span>
                    <span className="shrink-0 font-mono-tabular text-[10px] text-[var(--text-muted)]">
                      {w.created_at.slice(0, 10)}
                    </span>
                  </div>
                  <p className="mt-0.5 line-clamp-2 text-[11px] text-[var(--text-secondary)]">
                    {w.summary}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>

      {/* Grid: 2 Columns for the 5 Self-Learning Loops */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        {/* 1. Candidate Rules & Causal Edges Approval Queue (Dream Consolidator) */}
        <div className="space-y-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/40 p-3">
          <div className="flex items-center justify-between">
            <span className="flex items-center gap-1.5 text-xs font-medium text-[var(--text-primary)]">
              <Brain className="size-3.5 text-[var(--accent-soft)]" />
              <span>Memory Approval Queue ({pendingCandidates.length})</span>
            </span>
            <span className="text-[10px] text-[var(--text-muted)]">
              Promotes into Hermes SQLite
            </span>
          </div>

          {pendingCandidates.length === 0 ? (
            <p className="py-3 text-xs text-[var(--text-muted)]">
              No pending candidate rules or causal edges. Click <strong>Run Dream Now</strong> to consolidate recent chats &amp; Intel.
            </p>
          ) : (
            <ul className="max-h-52 space-y-1.5 overflow-y-auto pr-1">
              {pendingCandidates.map((c) => (
                <li
                  key={c.id}
                  className="rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] p-2.5 text-xs"
                >
                  <div className="flex items-center justify-between gap-2">
                    <Badge variant="neutral">
                      {c.kind === "causal_edge" ? "Causal Edge" : c.category} ·{" "}
                      {Math.round(c.confidence * 100)}%
                    </Badge>
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        onClick={() =>
                          void runAction(`cand-${c.id}`, async () => {
                            await nexusApi.decideLearningCandidate(c.id, "approve");
                            return "Promoted candidate into Hermes memory.";
                          })
                        }
                        className="inline-flex h-6 items-center gap-1 rounded bg-[var(--status-success-bg)] px-2 text-[11px] font-medium text-[#86efac] hover:brightness-110"
                      >
                        <Check className="size-3" />
                        <span>Approve</span>
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          void runAction(`cand-r-${c.id}`, async () => {
                            await nexusApi.decideLearningCandidate(c.id, "reject");
                            return "Rejected candidate.";
                          })
                        }
                        className="inline-flex size-6 items-center justify-center rounded text-[var(--text-muted)] hover:bg-[var(--status-danger-bg)] hover:text-[#fca5a5]"
                        aria-label="Reject candidate"
                      >
                        <X className="size-3" />
                      </button>
                    </div>
                  </div>
                  <p className="mt-1.5 text-[var(--text-primary)]">
                    {c.kind === "causal_edge"
                      ? `${c.lesson_or_cause} —[${c.relation || "leads_to"}]→ ${c.effect}`
                      : c.lesson_or_cause}
                  </p>
                </li>
              ))}
            </ul>
          )}

          {/* Recent Approved with 1-Click Rollback */}
          {(status?.candidates ?? []).some((c) => c.status === "approved") && (
            <div className="border-t border-[var(--border-subtle)] pt-2">
              <div className="mb-1 text-[10px] uppercase tracking-wider text-[var(--text-muted)]">
                Recently Promoted (1-Click Rollback)
              </div>
              <div className="flex flex-wrap gap-1.5">
                {(status?.candidates ?? [])
                  .filter((c) => c.status === "approved")
                  .slice(0, 3)
                  .map((c) => (
                    <button
                      key={c.id}
                      type="button"
                      onClick={() =>
                        void runAction(`rb-${c.id}`, async () => {
                          await nexusApi.decideLearningCandidate(c.id, "rollback");
                          return "Rolled back rule from Hermes memory.";
                        })
                      }
                      className="inline-flex items-center gap-1 rounded border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2 py-0.5 text-[11px] text-[var(--text-secondary)] hover:border-[var(--status-warning)] hover:text-[#fcd34d]"
                    >
                      <RotateCcw className="size-2.5" />
                      <span className="max-w-[180px] truncate">{c.lesson_or_cause}</span>
                    </button>
                  ))}
              </div>
            </div>
          )}
        </div>

        {/* 2. Mistake Reflexion Guardrails */}
        <div className="space-y-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/40 p-3">
          <div className="flex items-center justify-between">
            <span className="flex items-center gap-1.5 text-xs font-medium text-[var(--text-primary)]">
              <ShieldAlert className="size-3.5 text-[#facc15]" />
              <span>Mistake Reflexion Guardrails</span>
            </span>
            <span className="text-[10px] text-[var(--text-muted)]">
              Auto-recalled before Friday replies
            </span>
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (!reflexRule.trim()) return;
              void runAction("add-reflex", async () => {
                await nexusApi.addReflexionLesson({
                  symptom: reflexSymptom.trim() || "Manual guardrail",
                  preventive_rule: reflexRule.trim(),
                });
                setReflexRule("");
                setReflexSymptom("");
                return "Saved Reflexion guardrail.";
              });
            }}
            className="flex flex-wrap gap-1.5"
          >
            <input
              type="text"
              value={reflexSymptom}
              onChange={(e) => setReflexSymptom(e.target.value)}
              placeholder="Mistake / trigger..."
              className="h-7 w-full rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-2 text-xs text-[var(--text-primary)] sm:w-36"
            />
            <input
              type="text"
              value={reflexRule}
              onChange={(e) => setReflexRule(e.target.value)}
              placeholder="Preventive rule Friday must always obey..."
              className="h-7 min-w-0 flex-1 rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-2 text-xs text-[var(--text-primary)]"
            />
            <button
              type="submit"
              disabled={!reflexRule.trim() || busy !== null}
              className="inline-flex h-7 items-center gap-1 rounded bg-[var(--surface-2)] px-2.5 text-xs text-[var(--text-primary)] hover:bg-[var(--surface-3)] disabled:opacity-40"
            >
              <Plus className="size-3" />
              <span>Add</span>
            </button>
          </form>

          {(status?.reflexions ?? []).length === 0 ? (
            <p className="py-2 text-xs text-[var(--text-muted)]">
              Whenever you correct Friday in chat (e.g. &ldquo;salah&rdquo;, &ldquo;jangan gitu&rdquo;), a guardrail is auto-logged here.
            </p>
          ) : (
            <ul className="max-h-44 space-y-1.5 overflow-y-auto pr-1">
              {(status?.reflexions ?? []).slice(0, 8).map((r) => (
                <li
                  key={r.id}
                  className="flex items-start justify-between gap-2 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] p-2 text-xs"
                >
                  <div className="min-w-0">
                    <p className="text-[var(--text-primary)]">{r.preventive_rule}</p>
                    <p className="mt-0.5 font-mono text-[10px] text-[var(--text-muted)]">
                      Triggers: {r.trigger_keywords} · recalled {r.times_recalled}×
                    </p>
                  </div>
                  <button
                    type="button"
                    aria-label="Delete reflexion"
                    onClick={() =>
                      void runAction(`del-ref-${r.id}`, async () => {
                        await nexusApi.deleteReflexionLesson(r.id);
                      })
                    }
                    className="inline-flex size-6 shrink-0 items-center justify-center rounded text-[var(--text-muted)] hover:bg-[var(--status-danger-bg)] hover:text-[#fca5a5]"
                  >
                    <Trash2 className="size-3" />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>

        {/* 3. Prediction Calibration & Brier Score */}
        <div className="space-y-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/40 p-3">
          <div className="flex items-center justify-between">
            <span className="flex items-center gap-1.5 text-xs font-medium text-[var(--text-primary)]">
              <Target className="size-3.5 text-[var(--status-success)]" />
              <span>Prediction Calibration ({openPredictions.length} open)</span>
            </span>
            <span className="font-mono text-[10px] text-[var(--text-muted)]">
              Adjusts causal confidence
            </span>
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (!predClaim.trim()) return;
              void runAction("add-pred", async () => {
                await nexusApi.addPrediction({
                  claim: predClaim.trim(),
                  domain: predDomain,
                  probability: predProb / 100,
                });
                setPredClaim("");
                return "Logged falsifiable prediction.";
              });
            }}
            className="flex flex-wrap gap-1.5"
          >
            <select
              value={predDomain}
              onChange={(e) => setPredDomain(e.target.value)}
              className="h-7 rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-1.5 text-xs text-[var(--text-primary)]"
            >
              <option value="bom">BOM</option>
              <option value="commute">Commute</option>
              <option value="campus">Campus</option>
              <option value="tech">Tech</option>
              <option value="council">Council</option>
            </select>
            <input
              type="text"
              value={predClaim}
              onChange={(e) => setPredClaim(e.target.value)}
              placeholder="Falsifiable claim (e.g. RTX 5060 drops < Rp 8.5M)..."
              className="h-7 min-w-0 flex-1 rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-2 text-xs text-[var(--text-primary)]"
            />
            <input
              type="number"
              min={5}
              max={95}
              value={predProb}
              onChange={(e) => setPredProb(Number(e.target.value))}
              className="h-7 w-14 rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-1.5 font-mono text-xs text-[var(--text-primary)]"
              aria-label="Probability percent"
            />
            <button
              type="submit"
              disabled={!predClaim.trim() || busy !== null}
              className="inline-flex h-7 items-center gap-1 rounded bg-[var(--surface-2)] px-2.5 text-xs text-[var(--text-primary)] disabled:opacity-40"
            >
              <Plus className="size-3" />
              <span>Log</span>
            </button>
          </form>

          {(status?.predictions ?? []).length === 0 ? (
            <p className="py-2 text-xs text-[var(--text-muted)]">
              Log predictions to measure Friday&apos;s real Brier calibration score.
            </p>
          ) : (
            <ul className="max-h-44 space-y-1.5 overflow-y-auto pr-1">
              {(status?.predictions ?? []).slice(0, 8).map((p) => (
                <li
                  key={p.id}
                  className="flex items-center justify-between gap-2 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] p-2 text-xs"
                >
                  <div className="min-w-0">
                    <p className="truncate text-[var(--text-primary)]">{p.claim}</p>
                    <p className="font-mono text-[10px] text-[var(--text-muted)]">
                      {p.domain} · {Math.round(p.probability * 100)}% · due {p.due_date}
                      {p.brier_score !== null ? ` · Brier ${p.brier_score}` : ""}
                    </p>
                  </div>
                  {p.status === "open" ? (
                    <div className="flex shrink-0 items-center gap-1">
                      <button
                        type="button"
                        onClick={() =>
                          void runAction(`pr-ok-${p.id}`, async () => {
                            const r = await nexusApi.resolvePrediction(p.id, "correct");
                            return `Marked correct (Brier ${r.brier_score}).`;
                          })
                        }
                        className="rounded bg-[var(--status-success-bg)] px-2 py-0.5 text-[11px] text-[#86efac]"
                      >
                        Right
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          void runAction(`pr-no-${p.id}`, async () => {
                            const r = await nexusApi.resolvePrediction(p.id, "incorrect");
                            return `Marked wrong (Brier ${r.brier_score}).`;
                          })
                        }
                        className="rounded bg-[var(--status-danger-bg)] px-2 py-0.5 text-[11px] text-[#fca5a5]"
                      >
                        Wrong
                      </button>
                    </div>
                  ) : (
                    <Badge variant={p.status === "correct" ? "success" : "danger"}>
                      {p.status}
                    </Badge>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>

        {/* 4 & 5. Knowledge Gap Hunter + Skill Crystallizer */}
        <div className="space-y-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/40 p-3">
          {/* Knowledge Gaps */}
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <span className="flex items-center gap-1.5 text-xs font-medium text-[var(--text-primary)]">
                <Compass className="size-3.5 text-[var(--accent-soft)]" />
                <span>Knowledge Gap Hunter ({openGaps.length})</span>
              </span>
              <span className="text-[10px] text-[var(--text-muted)]">
                Fills Second Brain proactively
              </span>
            </div>

            {openGaps.length === 0 ? (
              <p className="text-xs text-[var(--text-muted)]">
                No open blind spots. Click <strong>Scan Gaps</strong> to inspect Kulon drafts, contested Intel &amp; zero-recall chats.
              </p>
            ) : (
              <ul className="max-h-32 space-y-1.5 overflow-y-auto pr-1">
                {openGaps.slice(0, 6).map((g) => (
                  <li
                    key={g.id}
                    className="flex items-center justify-between gap-2 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] p-2 text-xs"
                  >
                    <div className="min-w-0">
                      <p className="truncate text-[var(--text-primary)]">{g.topic}</p>
                      <span className="font-mono text-[10px] text-[var(--text-muted)]">
                        {g.reason} · {g.source_ref}
                      </span>
                    </div>
                    <div className="flex shrink-0 items-center gap-1">
                      <button
                        type="button"
                        disabled={busy !== null}
                        onClick={() =>
                          void runAction(`res-gap-${g.id}`, async () => {
                            await nexusApi.researchKnowledgeGap(g.id);
                            return `Researched "${g.topic.slice(0, 40)}" into Second Brain.`;
                          })
                        }
                        className="inline-flex h-6 items-center gap-1 rounded bg-[var(--accent-muted)] px-2 text-[11px] font-medium text-[var(--accent-soft)]"
                      >
                        <Sparkles className="size-3" />
                        <span>Research</span>
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          void runAction(`dis-gap-${g.id}`, async () => {
                            await nexusApi.dismissKnowledgeGap(g.id);
                          })
                        }
                        className="inline-flex size-6 items-center justify-center rounded text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                        aria-label="Dismiss gap"
                      >
                        <X className="size-3" />
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>

          {/* Skill Crystallizer */}
          <div className="space-y-2 border-t border-[var(--border-subtle)] pt-2.5">
            <div className="flex items-center justify-between">
              <span className="flex items-center gap-1.5 text-xs font-medium text-[var(--text-primary)]">
                <Wand2 className="size-3.5 text-[#c084fc]" />
                <span>Skill Crystallizer ({pendingSkills.length} pending)</span>
              </span>
              <span className="text-[10px] text-[var(--text-muted)]">
                Vetted → OpenClaw skills/
              </span>
            </div>

            <form
              onSubmit={(e) => {
                e.preventDefault();
                void runAction("cryst", async () => {
                  await nexusApi.crystallizeSkill(skillTopic.trim() || undefined);
                  setSkillTopic("");
                  return "Crystallized and vetted new SKILL.md draft.";
                });
              }}
              className="flex gap-1.5"
            >
              <input
                type="text"
                value={skillTopic}
                onChange={(e) => setSkillTopic(e.target.value)}
                placeholder="Workflow topic (or leave blank to auto-detect)..."
                className="h-7 min-w-0 flex-1 rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-2 text-xs text-[var(--text-primary)]"
              />
              <button
                type="submit"
                disabled={busy !== null}
                className="inline-flex h-7 items-center gap-1 rounded bg-[var(--surface-2)] px-2.5 text-xs text-[var(--text-primary)] hover:bg-[var(--surface-3)] disabled:opacity-45"
              >
                <Wand2 className="size-3 text-[#c084fc]" />
                <span>Draft Skill</span>
              </button>
            </form>

            {pendingSkills.length > 0 && (
              <ul className="space-y-1.5">
                {pendingSkills.map((s) => (
                  <li
                    key={s.id}
                    className="flex items-center justify-between gap-2 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] p-2 text-xs"
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5">
                        <span className="font-mono font-medium text-[var(--text-primary)]">
                          {s.slug}
                        </span>
                        <Badge variant={s.vetter_passed ? "success" : "danger"}>
                          {s.vetter_passed ? "Vetted OK" : "Blocked"}
                        </Badge>
                      </div>
                      <p className="truncate text-[11px] text-[var(--text-muted)]">
                        {s.description}
                      </p>
                    </div>
                    <div className="flex shrink-0 items-center gap-1">
                      <button
                        type="button"
                        disabled={!s.vetter_passed || busy !== null}
                        onClick={() =>
                          void runAction(`inst-${s.id}`, async () => {
                            const r = await nexusApi.installSkillDraft(s.id);
                            return `Installed skill '${r.slug}' into OpenClaw workspace!`;
                          })
                        }
                        className="inline-flex h-6 items-center gap-1 rounded bg-[var(--status-success-bg)] px-2 text-[11px] font-medium text-[#86efac] disabled:opacity-40"
                      >
                        <Check className="size-3" />
                        <span>Install</span>
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          void runAction(`rej-sk-${s.id}`, async () => {
                            await nexusApi.rejectSkillDraft(s.id);
                          })
                        }
                        className="inline-flex size-6 items-center justify-center rounded text-[var(--text-muted)] hover:text-[#fca5a5]"
                        aria-label="Reject skill draft"
                      >
                        <X className="size-3" />
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>

        {cognitive && (
          <div className="mt-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-3 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span className="font-medium text-[var(--text-primary)]">
                  Identity: {cognitive.identity.name} (v{cognitive.identity.version})
                </span>
                <span className="font-mono text-[10px] text-[var(--text-muted)]">
                  Owner: {cognitive.identity.owner} · Notes: {cognitive.audit.notes_indexed} · Fresh Intel: {cognitive.audit.fresh_intel_nodes} (Stale: {cognitive.audit.stale_intel_nodes})
                </span>
              </div>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  disabled={busy !== null}
                  onClick={() =>
                    void runAction("cog-cycle", async () => {
                      const res = await nexusApi.runCognitiveCycle();
                      return res.skipped
                        ? `Cognitive cycle skipped (${res.reason})`
                        : `Cycle done: ${res.nodes_assimilated ?? 0} assimilated, ${res.personality_applied ?? 0} trait updates`;
                    })
                  }
                  className="inline-flex h-6 items-center gap-1 rounded border border-[var(--accent-signal)]/40 bg-[var(--accent-muted)] px-2 text-[11px] text-[var(--accent-soft)]"
                >
                  <span>Run Cycle</span>
                </button>
                <button
                  type="button"
                  disabled={busy !== null}
                  onClick={() =>
                    void runAction("pause-learn", async () => {
                      const next = !cognitive.learningPaused;
                      await nexusApi.setLearningPaused(next);
                      return next ? "Autonomous learning paused." : "Autonomous learning resumed.";
                    })
                  }
                  className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-2 text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                >
                  <span>{cognitive.learningPaused ? "Resume Learning" : "Pause Learning"}</span>
                </button>
                <button
                  type="button"
                  disabled={busy !== null}
                  onClick={() =>
                    void runAction("freeze-pers", async () => {
                      const next = !cognitive.personality.frozen;
                      await nexusApi.setPersonalityFrozen(next);
                      return next
                        ? "Personality evolution frozen."
                        : "Personality evolution resumed.";
                    })
                  }
                  className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-2 text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                >
                  <span>
                    {cognitive.personality.frozen ? "Unfreeze Personality" : "Freeze Personality"}
                  </span>
                </button>
              </div>
            </div>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {cognitive.personality.traits.map((t) => (
                <span
                  key={t.trait}
                  title={t.last_reason}
                  className="rounded border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 py-0.5 font-mono text-[10px] text-[var(--text-secondary)]"
                >
                  {t.trait}: {Math.round(t.value * 100)}%
                </span>
              ))}
            </div>
            {cognitive.personality.history.filter((h) => h.status === "applied").length > 0 && (
              <div className="mt-2 flex flex-wrap items-center gap-2 border-t border-[var(--border-subtle)] pt-2">
                <span className="text-[10px] text-[var(--text-muted)]">Recent Evolution:</span>
                {cognitive.personality.history
                  .filter((h) => h.status === "applied")
                  .slice(0, 2)
                  .map((h) => (
                    <button
                      key={h.id}
                      type="button"
                      disabled={busy !== null}
                      onClick={() =>
                        void runAction(`rev-pers-${h.id}`, async () => {
                          await nexusApi.revertPersonalityChange(h.id);
                          return `Reverted ${h.trait} to ${Math.round(h.old_value * 100)}%`;
                        })
                      }
                      className="inline-flex items-center gap-1 rounded bg-[var(--surface-1)] px-1.5 py-0.5 text-[10px] text-[var(--accent-soft)] hover:underline"
                    >
                      <RotateCcw className="size-2.5" />
                      <span>
                        Undo {h.trait} ({Math.round(h.old_value * 100)}%→{Math.round(h.new_value * 100)}%)
                      </span>
                    </button>
                  ))}
              </div>
            )}
            {cognitive.journal.length > 0 && (
              <div className="mt-2 space-y-1 border-t border-[var(--border-subtle)] pt-2">
                <span className="text-[10px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                  Cognitive Improvement Journal
                </span>
                {cognitive.journal.slice(0, 3).map((j) => (
                  <div
                    key={j.id}
                    className="flex items-center justify-between gap-2 text-[11px] text-[var(--text-secondary)]"
                  >
                    <span className="truncate">
                      [{j.stage}] {j.summary}
                    </span>
                    <span className="shrink-0 font-mono text-[9.5px] text-[var(--text-muted)]">
                      {j.status}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

export default SelfLearningPanel;
