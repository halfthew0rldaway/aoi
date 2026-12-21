import * as React from "react";
import {
  Check,
  Clock,
  Inbox,
  Lightbulb,
  RefreshCw,
  Sparkles,
  X,
} from "lucide-react";

import { PaginationControls } from "@/components/ui/pagination-controls";
import { ApiAuthError, nexusApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { CommitmentInboxItem, ReminderAdaptiveSuggestion } from "@/types/nexus";

export interface ReminderInboxPanelProps {
  onAuthRequired: () => void;
  onPromoted: () => Promise<void>;
}

const CLASS_BADGE: Record<string, string> = {
  conditional_commitment: "bg-[var(--memphis-lavender)] text-[#171717]",
  tentative_intention: "bg-[var(--memphis-mustard)] text-[#171717]",
  task: "bg-[var(--memphis-cobalt)] text-white",
  idea: "bg-[var(--memphis-mint)] text-[#171717]",
};

export function ReminderInboxPanel({ onAuthRequired, onPromoted }: ReminderInboxPanelProps) {
  const [commitments, setCommitments] = React.useState<CommitmentInboxItem[]>([]);
  const [suggestions, setSuggestions] = React.useState<ReminderAdaptiveSuggestion[]>([]);
  const [adaptiveEnabled, setAdaptiveEnabled] = React.useState(true);
  const [loading, setLoading] = React.useState(true);
  const [analyzing, setAnalyzing] = React.useState(false);
  const [busyId, setBusyId] = React.useState<string | null>(null);
  const [notice, setNotice] = React.useState<string | null>(null);
  const [cPage, setCPage] = React.useState(1);

  const load = React.useCallback(async () => {
    setLoading(true);
    try {
      const [cRes, sRes] = await Promise.all([
        nexusApi.fetchCommitmentInbox("pending"),
        nexusApi.fetchReminderSuggestions("pending"),
      ]);
      setCommitments(cRes.items || []);
      setSuggestions(sRes.suggestions || []);
      setAdaptiveEnabled(sRes.enabled);
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setNotice(err instanceof Error ? err.message : "Failed to load Reminder Inbox.");
    } finally {
      setLoading(false);
    }
  }, [onAuthRequired]);

  React.useEffect(() => {
    void load();
  }, [load]);

  const handlePromote = async (item: CommitmentInboxItem, target: "reminder" | "intention") => {
    setBusyId(item.id);
    setNotice(null);
    try {
      await nexusApi.promoteCommitmentItem(item.id, {
        target,
        scheduled_at_ms: item.suggested_at_ms ?? Date.now() + 3_600_000,
      });
      setNotice(
        target === "reminder"
          ? `Promoted '${item.title}' into a canonical reminder.`
          : `Saved '${item.title}' to Personal OS intentions.`,
      );
      await Promise.all([load(), onPromoted()]);
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setNotice(err instanceof Error ? err.message : "Promotion failed.");
    } finally {
      setBusyId(null);
    }
  };

  const handleDismissCommitment = async (item: CommitmentInboxItem) => {
    setBusyId(item.id);
    try {
      await nexusApi.dismissCommitmentItem(item.id);
      setNotice(`Dismissed '${item.title}'.`);
      await load();
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
    } finally {
      setBusyId(null);
    }
  };

  const handleAnalyze = async () => {
    setAnalyzing(true);
    setNotice(null);
    try {
      const res = await nexusApi.analyzeReminderSuggestions();
      setSuggestions(res.suggestions || []);
      setAdaptiveEnabled(res.enabled);
      setNotice(
        res.enabled
          ? `Adaptive scan complete — ${res.generated} new suggestion${res.generated === 1 ? "" : "s"} found.`
          : "Adaptive suggestions are currently disabled in Briefings & Personalization.",
      );
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setNotice(err instanceof Error ? err.message : "Adaptive analysis failed.");
    } finally {
      setAnalyzing(false);
    }
  };

  const handleSuggestionAction = async (sugg: ReminderAdaptiveSuggestion, action: "accept" | "dismiss" | "snooze") => {
    setBusyId(sugg.id);
    setNotice(null);
    try {
      await nexusApi.respondReminderSuggestion(sugg.id, action);
      setNotice(
        action === "accept"
          ? `Applied suggestion: ${sugg.title}`
          : action === "snooze"
            ? `Snoozed suggestion for 24h.`
            : `Dismissed suggestion.`,
      );
      await Promise.all([load(), onPromoted()]);
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setNotice(err instanceof Error ? err.message : "Suggestion update failed.");
    } finally {
      setBusyId(null);
    }
  };

  const PAGE_SIZE = 5;
  const totalCPages = Math.max(1, Math.ceil(commitments.length / PAGE_SIZE));
  const safeCPage = Math.min(cPage, totalCPages);
  const commitmentSlice = commitments.slice((safeCPage - 1) * PAGE_SIZE, safeCPage * PAGE_SIZE);

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3 p-4 lg:overflow-hidden">
      {notice && (
        <div className="shrink-0 rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-teal)]/15 px-3 py-2 text-xs text-[var(--text-primary)]">
          {notice}
        </div>
      )}

      <div className="grid min-h-0 flex-1 grid-cols-1 gap-4 lg:grid-cols-12 lg:overflow-hidden">
        {/* Left 6 cols: Staged Conversational Commitments */}
        <section className="flex min-h-0 flex-col rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] shadow-[var(--shadow-memphis-sm)] lg:col-span-6 lg:overflow-hidden">
          <header className="flex shrink-0 items-center justify-between border-b-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-3.5 py-2.5">
            <div className="flex items-center gap-2">
              <Inbox className="size-4 text-[var(--memphis-cobalt)]" />
              <h3 className="font-display text-sm font-bold text-[var(--text-primary)]">Conversational Commitment Inbox</h3>
              <span className="rounded-[4px] border border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-1.5 py-0.5 font-mono text-[11px] font-mono-tabular">
                {commitments.length}
              </span>
            </div>
            <button
              type="button"
              onClick={() => void load()}
              disabled={loading}
              className="inline-flex size-7 items-center justify-center rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)]"
            >
              <RefreshCw className={cn("size-3.5", loading && "animate-spin")} />
            </button>
          </header>

          <div className="min-h-0 flex-1 space-y-2.5 overflow-y-auto p-3.5">
            {commitmentSlice.length === 0 ? (
              <div className="rounded-[8px] border-2 border-dashed border-[var(--memphis-ink-border)]/50 p-6 text-center text-xs text-[var(--text-secondary)]">
                No pending conversational commitments. Tentative plans and milestone reminders detected in Friday Chat appear here for confirmation — never auto-scheduled silently.
              </div>
            ) : (
              commitmentSlice.map((item) => (
                <article
                  key={item.id}
                  className="space-y-2 rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] p-3"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-display text-sm font-bold text-[var(--text-primary)]">{item.title}</span>
                    <div className="flex items-center gap-1.5">
                      <span
                        className={cn(
                          "rounded-[4px] border border-[var(--memphis-ink-border)] px-1.5 py-0.5 font-mono text-[10px] font-bold uppercase",
                          CLASS_BADGE[item.classification] || "bg-[var(--surface-1)] text-[var(--text-primary)]",
                        )}
                      >
                        {item.classification.replace(/_/g, " ")}
                      </span>
                      <span className="font-mono text-[10px] font-mono-tabular text-[var(--text-secondary)]">
                        {Math.round(item.confidence * 100)}%
                      </span>
                    </div>
                  </div>
                  <p className="text-xs italic text-[var(--text-secondary)]">“{item.raw_excerpt}”</p>
                  {item.trigger_condition && (
                    <p className="font-mono text-[11px] text-[var(--text-primary)]">Trigger: {item.trigger_condition}</p>
                  )}
                  <div className="flex flex-wrap items-center gap-1.5 pt-1">
                    <button
                      type="button"
                      disabled={busyId === item.id}
                      onClick={() => void handlePromote(item, "reminder")}
                      className="inline-flex h-7 items-center gap-1 rounded-[5px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-2.5 font-display text-xs font-bold text-[#171717]"
                    >
                      <Check className="size-3" />
                      <span>Approve & Schedule</span>
                    </button>
                    <button
                      type="button"
                      disabled={busyId === item.id}
                      onClick={() => void handlePromote(item, "intention")}
                      className="inline-flex h-7 items-center gap-1 rounded-[5px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-2.5 font-display text-xs font-bold text-[var(--text-primary)]"
                    >
                      <Lightbulb className="size-3" />
                      <span>Save Intention</span>
                    </button>
                    <button
                      type="button"
                      disabled={busyId === item.id}
                      onClick={() => void handleDismissCommitment(item)}
                      className="inline-flex h-7 items-center gap-1 rounded-[5px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-2 font-display text-xs text-[var(--text-secondary)] hover:text-[var(--memphis-coral)]"
                    >
                      <X className="size-3" />
                      <span>Dismiss</span>
                    </button>
                  </div>
                </article>
              ))
            )}
          </div>
          {totalCPages > 1 && (
            <div className="shrink-0 border-t border-[var(--memphis-ink-border)]/30 p-2">
              <PaginationControls
                page={safeCPage}
                pageSize={PAGE_SIZE}
                totalItems={commitments.length}
                onPageChange={setCPage}
                itemLabel="commitments"
              />
            </div>
          )}
        </section>

        {/* Right 6 cols: Adaptive Schedule Suggestions */}
        <section className="flex min-h-0 flex-col rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] shadow-[var(--shadow-memphis-sm)] lg:col-span-6 lg:overflow-hidden">
          <header className="flex shrink-0 items-center justify-between border-b-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-3.5 py-2.5">
            <div className="flex items-center gap-2">
              <Sparkles className="size-4 text-[var(--memphis-coral)]" />
              <h3 className="font-display text-sm font-bold text-[var(--text-primary)]">Adaptive Suggestions</h3>
              <span className="rounded-[4px] border border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-1.5 py-0.5 font-mono text-[11px] font-mono-tabular">
                {suggestions.length}
              </span>
            </div>
            <button
              type="button"
              onClick={() => void handleAnalyze()}
              disabled={analyzing || !adaptiveEnabled}
              className="inline-flex h-7 items-center gap-1.5 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-teal)] px-2.5 font-display text-xs font-bold text-[#171717] disabled:opacity-50"
            >
              <RefreshCw className={cn("size-3.5", analyzing && "animate-spin")} />
              <span>Analyze Patterns</span>
            </button>
          </header>

          <div className="min-h-0 flex-1 space-y-2.5 overflow-y-auto p-3.5">
            {!adaptiveEnabled ? (
              <div className="rounded-[8px] border-2 border-dashed border-[var(--memphis-ink-border)]/50 p-6 text-center text-xs text-[var(--text-secondary)]">
                Adaptive suggestions are turned OFF. You can re-enable them anytime in the Briefings & Personalization tab.
              </div>
            ) : suggestions.length === 0 ? (
              <div className="rounded-[8px] border-2 border-dashed border-[var(--memphis-ink-border)]/50 p-6 text-center text-xs text-[var(--text-secondary)]">
                No evidence-backed schedule suggestions yet. Friday waits for real patterns (3+ snoozes, 3+ missed items, or schedule collisions) before suggesting changes.
              </div>
            ) : (
              suggestions.map((s) => (
                <article
                  key={s.id}
                  className="space-y-2 rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] p-3"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-display text-sm font-bold text-[var(--text-primary)]">{s.title}</span>
                    <span className="rounded-[4px] border border-[var(--memphis-ink-border)] bg-[var(--memphis-lavender)]/40 px-1.5 py-0.5 font-mono text-[10px] font-mono-tabular text-[var(--text-primary)]">
                      {s.evidence_count} evidence · {Math.round(s.confidence * 100)}%
                    </span>
                  </div>
                  <p className="text-xs text-[var(--text-primary)]">{s.message}</p>
                  <div className="flex flex-wrap items-center gap-1.5 pt-1">
                    <button
                      type="button"
                      disabled={busyId === s.id}
                      onClick={() => void handleSuggestionAction(s, "accept")}
                      className="inline-flex h-7 items-center gap-1 rounded-[5px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mint)] px-2.5 font-display text-xs font-bold text-[#171717]"
                    >
                      <Check className="size-3" />
                      <span>Accept</span>
                    </button>
                    <button
                      type="button"
                      disabled={busyId === s.id}
                      onClick={() => void handleSuggestionAction(s, "snooze")}
                      className="inline-flex h-7 items-center gap-1 rounded-[5px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-2.5 font-display text-xs font-bold text-[var(--text-primary)]"
                    >
                      <Clock className="size-3" />
                      <span>Later</span>
                    </button>
                    <button
                      type="button"
                      disabled={busyId === s.id}
                      onClick={() => void handleSuggestionAction(s, "dismiss")}
                      className="inline-flex h-7 items-center gap-1 rounded-[5px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-2 font-display text-xs text-[var(--text-secondary)] hover:text-[var(--memphis-coral)]"
                    >
                      <X className="size-3" />
                      <span>Dismiss</span>
                    </button>
                  </div>
                </article>
              ))
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
