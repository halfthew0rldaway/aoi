import * as React from "react";
import {
  Activity,
  CloudRain,
  Pause,
  Play,
  Plus,
  RefreshCw,
  Trash2,
  Zap,
} from "lucide-react";

import { PaginationControls } from "@/components/ui/pagination-controls";
import { ApiAuthError, nexusApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { ReminderConditionEvaluation, ReminderConditionRule } from "@/types/nexus";

export interface ReminderConditionsPanelProps {
  onAuthRequired: () => void;
  onRuleTriggered?: () => Promise<void>;
}

const TRIGGER_OPTIONS: readonly { value: ReminderConditionRule["trigger_type"]; label: string; hint: string }[] = [
  { value: "weather_rain_before_departure", label: "Weather Rain Before Departure", hint: "Uses cached BMKG / Open-Meteo rain probability" },
  { value: "calendar_event_changed", label: "Calendar Event Changed", hint: "Detects rescheduled or removed calendar events" },
  { value: "task_incomplete_near_deadline", label: "Task Incomplete Near Deadline", hint: "Marks satisfied automatically once PocketDock task is DONE" },
  { value: "price_threshold_crossed", label: "Price / Watchlist Threshold", hint: "Reads IntelEngine watchlist snapshots (zero extra scraping)" },
  { value: "gmail_response_received", label: "Gmail Response Received", hint: "Opt-in via connected Google Workspace monitor" },
  { value: "custom_condition", label: "Custom Structured Metric", hint: "Evaluates world_state metric or explicit predicate" },
];

export function ReminderConditionsPanel({ onAuthRequired, onRuleTriggered }: ReminderConditionsPanelProps) {
  const [rules, setRules] = React.useState<ReminderConditionRule[]>([]);
  const [selectedRule, setSelectedRule] = React.useState<ReminderConditionRule | null>(null);
  const [evals, setEvals] = React.useState<ReminderConditionEvaluation[]>([]);
  const [loading, setLoading] = React.useState(true);
  const [evaluating, setEvaluating] = React.useState(false);
  const [notice, setNotice] = React.useState<string | null>(null);
  const [page, setPage] = React.useState(1);
  const [confirmDeleteId, setConfirmDeleteId] = React.useState<string | null>(null);

  // Builder form state
  const [title, setTitle] = React.useState("");
  const [triggerType, setTriggerType] = React.useState<ReminderConditionRule["trigger_type"]>("weather_rain_before_departure");
  const [targetRef, setTargetRef] = React.useState("pekayon");
  const [thresholdVal, setThresholdVal] = React.useState("50");
  const [intervalMin, setIntervalMin] = React.useState(15);
  const [maxFires, setMaxFires] = React.useState(1);
  const [submitting, setSubmitting] = React.useState(false);

  const loadRules = React.useCallback(async () => {
    setLoading(true);
    try {
      const res = await nexusApi.fetchReminderConditions("all");
      setRules(res.rules || []);
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setNotice(err instanceof Error ? err.message : "Failed to load conditional rules.");
    } finally {
      setLoading(false);
    }
  }, [onAuthRequired]);

  const loadEvals = React.useCallback(
    async (ruleId: string) => {
      try {
        const res = await nexusApi.fetchConditionEvaluations(ruleId);
        setEvals(res.evaluations || []);
      } catch (err) {
        if (err instanceof ApiAuthError) onAuthRequired();
      }
    },
    [onAuthRequired],
  );

  React.useEffect(() => {
    void loadRules();
  }, [loadRules]);

  React.useEffect(() => {
    if (selectedRule) void loadEvals(selectedRule.id);
    else setEvals([]);
  }, [selectedRule, loadEvals]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title.trim()) return;
    setSubmitting(true);
    setNotice(null);
    const cfg: Record<string, unknown> = {};
    if (triggerType === "weather_rain_before_departure") {
      cfg.location_key = targetRef.trim() || "pekayon";
      cfg.threshold_prob_pct = Number(thresholdVal) || 50;
    } else if (triggerType === "calendar_event_changed") {
      cfg.event_id = targetRef.trim();
    } else if (triggerType === "price_threshold_crossed") {
      cfg.symbol = targetRef.trim();
      cfg.operator = "lte";
      cfg.threshold = Number(thresholdVal) || 0;
    } else if (triggerType === "gmail_response_received") {
      cfg.sender_contains = targetRef.trim();
      cfg.account_key = "college_workspace";
    } else if (triggerType === "custom_condition") {
      cfg.metric_key = targetRef.trim();
      cfg.operator = "eq";
      cfg.threshold = thresholdVal.trim();
    }
    try {
      const res = await nexusApi.createReminderCondition({
        title: title.trim(),
        trigger_type: triggerType,
        condition_config: cfg,
        task_id: triggerType === "task_incomplete_near_deadline" ? targetRef.trim() || null : null,
        eval_interval_sec: Math.max(300, intervalMin * 60),
        max_fires: maxFires,
      });
      setTitle("");
      setSelectedRule(res.rule);
      setNotice(`Created conditional rule '${res.rule.title}'.`);
      await loadRules();
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setNotice(err instanceof Error ? err.message : "Failed to create condition.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleTogglePause = async (rule: ReminderConditionRule) => {
    const next = rule.status === "paused" ? "active" : "paused";
    try {
      await nexusApi.patchReminderCondition(rule.id, { status: next });
      await loadRules();
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
    }
  };

  const handleDelete = async (ruleId: string) => {
    try {
      await nexusApi.deleteReminderCondition(ruleId);
      setConfirmDeleteId(null);
      if (selectedRule?.id === ruleId) setSelectedRule(null);
      await loadRules();
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
    }
  };

  const handleEvaluateNow = async () => {
    setEvaluating(true);
    setNotice(null);
    try {
      const res = await nexusApi.evaluateReminderConditionsNow();
      setNotice(
        `Evaluated ${res.evaluated} rule(s) — ${res.triggered} triggered, ${res.degraded_fallbacks} fallback notice(s).`,
      );
      await loadRules();
      if (selectedRule) await loadEvals(selectedRule.id);
      if (res.triggered > 0 && onRuleTriggered) await onRuleTriggered();
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setNotice(err instanceof Error ? err.message : "Condition evaluation failed.");
    } finally {
      setEvaluating(false);
    }
  };

  const PAGE_SIZE = 6;
  const totalPages = Math.max(1, Math.ceil(rules.length / PAGE_SIZE));
  const safePage = Math.min(page, totalPages);
  const pageRules = rules.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE);

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3 p-4 lg:overflow-hidden">
      {notice && (
        <div className="shrink-0 rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-teal)]/15 px-3 py-2 text-xs text-[var(--text-primary)]">
          {notice}
        </div>
      )}

      <div className="grid min-h-0 flex-1 grid-cols-1 gap-4 lg:grid-cols-12 lg:overflow-hidden">
        {/* Left 7 cols: Active & Past Rules */}
        <section className="flex min-h-0 flex-col rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] shadow-[var(--shadow-memphis-sm)] lg:col-span-7 lg:overflow-hidden">
          <header className="flex shrink-0 items-center justify-between border-b-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-3.5 py-2.5">
            <div className="flex items-center gap-2">
              <CloudRain className="size-4 text-[var(--memphis-teal)]" />
              <h3 className="font-display text-sm font-bold text-[var(--text-primary)]">Event-Driven Conditions</h3>
              <span className="rounded-[4px] border border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-1.5 py-0.5 font-mono text-[11px] font-mono-tabular">
                {rules.length}
              </span>
            </div>
            <button
              type="button"
              onClick={() => void handleEvaluateNow()}
              disabled={evaluating}
              className="inline-flex h-7 items-center gap-1.5 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-2.5 font-display text-xs font-bold text-[#171717] disabled:opacity-50"
            >
              <Zap className={cn("size-3.5", evaluating && "animate-pulse")} />
              <span>Evaluate Due Now</span>
            </button>
          </header>

          <div className="min-h-0 flex-1 space-y-2 overflow-y-auto p-3.5">
            {loading && rules.length === 0 ? (
              <div className="flex items-center justify-center py-10 text-xs text-[var(--text-secondary)]">
                <RefreshCw className="mr-2 size-4 animate-spin" />
                Loading condition rules…
              </div>
            ) : pageRules.length === 0 ? (
              <div className="rounded-[8px] border-2 border-dashed border-[var(--memphis-ink-border)]/50 p-6 text-center text-xs text-[var(--text-secondary)]">
                No event-driven conditions configured yet. Create a rain-before-departure, calendar change, watchlist price, or task-deadline trigger on the right.
              </div>
            ) : (
              pageRules.map((rule) => (
                <div
                  key={rule.id}
                  onClick={() => setSelectedRule(rule)}
                  className={cn(
                    "cursor-pointer rounded-[8px] border-2 border-[var(--memphis-ink-border)] p-3 transition-colors",
                    selectedRule?.id === rule.id ? "bg-[var(--memphis-mustard)]/20" : "bg-[var(--surface-2)] hover:bg-[var(--surface-2)]/80",
                  )}
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <p className="truncate font-display text-sm font-bold text-[var(--text-primary)]">{rule.title}</p>
                      <div className="mt-1 flex flex-wrap items-center gap-1.5 font-mono text-[10px] text-[var(--text-secondary)]">
                        <span className="rounded-[4px] border border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-1.5 py-0.5 uppercase">
                          {rule.trigger_type.replace(/_/g, " ")}
                        </span>
                        <span>
                          fires {rule.fired_count}/{rule.max_fires}
                        </span>
                        <span>· every {Math.round(rule.eval_interval_sec / 60)}m</span>
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-1" onClick={(e) => e.stopPropagation()}>
                      <span
                        className={cn(
                          "rounded-[4px] border border-[var(--memphis-ink-border)] px-1.5 py-0.5 font-mono text-[10px] font-bold uppercase",
                          rule.status === "active"
                            ? "bg-[var(--memphis-mint)] text-[#171717]"
                            : rule.status === "satisfied"
                              ? "bg-[var(--memphis-teal)] text-[#171717]"
                              : "bg-[var(--surface-1)] text-[var(--text-secondary)]",
                        )}
                      >
                        {rule.status}
                      </span>
                      {(rule.status === "active" || rule.status === "paused") && (
                        <button
                          type="button"
                          aria-label={rule.status === "paused" ? "Resume rule" : "Pause rule"}
                          onClick={() => void handleTogglePause(rule)}
                          className="inline-flex size-7 items-center justify-center rounded-[5px] border border-[var(--memphis-ink-border)] bg-[var(--surface-1)]"
                        >
                          {rule.status === "paused" ? <Play className="size-3" /> : <Pause className="size-3" />}
                        </button>
                      )}
                      {confirmDeleteId === rule.id ? (
                        <button
                          type="button"
                          onClick={() => void handleDelete(rule.id)}
                          className="h-7 rounded-[5px] border border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)] px-2 font-display text-[11px] font-bold text-white"
                        >
                          Confirm
                        </button>
                      ) : (
                        <button
                          type="button"
                          aria-label="Delete rule"
                          onClick={() => setConfirmDeleteId(rule.id)}
                          className="inline-flex size-7 items-center justify-center rounded-[5px] border border-[var(--memphis-ink-border)] bg-[var(--surface-1)] text-[var(--text-secondary)] hover:text-[var(--memphis-coral)]"
                        >
                          <Trash2 className="size-3" />
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              ))
            )}
          </div>
          {totalPages > 1 && (
            <div className="shrink-0 border-t border-[var(--memphis-ink-border)]/30 p-2">
              <PaginationControls
                page={safePage}
                pageSize={PAGE_SIZE}
                totalItems={rules.length}
                onPageChange={setPage}
                itemLabel="rules"
              />
            </div>
          )}
        </section>

        {/* Right 5 cols: Condition Builder + Evaluation History */}
        <aside className="flex min-h-0 flex-col gap-3 lg:col-span-5 lg:overflow-hidden">
          <form
            onSubmit={(e) => void handleCreate(e)}
            className="shrink-0 space-y-2.5 rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-3.5 shadow-[var(--shadow-memphis-sm)]"
          >
            <div className="flex items-center gap-1.5">
              <Plus className="size-4 text-[var(--memphis-cobalt)]" />
              <h4 className="font-display text-xs font-bold uppercase tracking-wide text-[var(--text-primary)]">
                New Condition Trigger
              </h4>
            </div>
            <input
              type="text"
              required
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="e.g. Bawa payung kalau hujan sebelum ke kampus"
              className="h-8 w-full rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2.5 text-xs text-[var(--text-primary)]"
            />
            <select
              value={triggerType}
              onChange={(e) => setTriggerType(e.target.value as ReminderConditionRule["trigger_type"])}
              className="h-8 w-full rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2 text-xs text-[var(--text-primary)]"
            >
              {TRIGGER_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
            <p className="text-[11px] text-[var(--text-secondary)]">
              {TRIGGER_OPTIONS.find((o) => o.value === triggerType)?.hint}
            </p>
            <div className="grid grid-cols-2 gap-2">
              <input
                type="text"
                value={targetRef}
                onChange={(e) => setTargetRef(e.target.value)}
                placeholder={
                  triggerType === "weather_rain_before_departure"
                    ? "Location (pekayon / undira)"
                    : triggerType === "gmail_response_received"
                      ? "Sender keyword"
                      : "Target ID / symbol"
                }
                className="h-8 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2 text-xs text-[var(--text-primary)]"
              />
              <input
                type="text"
                value={thresholdVal}
                onChange={(e) => setThresholdVal(e.target.value)}
                placeholder="Threshold (e.g. 50)"
                className="h-8 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2 text-xs text-[var(--text-primary)]"
              />
            </div>
            <div className="grid grid-cols-2 gap-2">
              <label className="text-[11px] text-[var(--text-secondary)]">
                Check interval (min)
                <input
                  type="number"
                  min={5}
                  max={1440}
                  value={intervalMin}
                  onChange={(e) => setIntervalMin(Number(e.target.value) || 15)}
                  className="mt-0.5 h-8 w-full rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2 font-mono text-xs text-[var(--text-primary)]"
                />
              </label>
              <label className="text-[11px] text-[var(--text-secondary)]">
                Max fires
                <input
                  type="number"
                  min={1}
                  max={10}
                  value={maxFires}
                  onChange={(e) => setMaxFires(Number(e.target.value) || 1)}
                  className="mt-0.5 h-8 w-full rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2 font-mono text-xs text-[var(--text-primary)]"
                />
              </label>
            </div>
            <button
              type="submit"
              disabled={submitting || !title.trim()}
              className="inline-flex h-8 w-full items-center justify-center gap-1.5 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-cobalt)] font-display text-xs font-bold text-white disabled:opacity-50"
            >
              <Plus className="size-3.5" />
              <span>Save Conditional Rule</span>
            </button>
          </form>

          <section className="flex min-h-0 flex-1 flex-col rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] shadow-[var(--shadow-memphis-sm)] lg:overflow-hidden">
            <header className="flex shrink-0 items-center justify-between border-b-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-3 py-2">
              <span className="inline-flex items-center gap-1.5 font-display text-xs font-bold uppercase text-[var(--text-primary)]">
                <Activity className="size-3.5 text-[var(--memphis-teal)]" />
                Evaluation History
              </span>
              {selectedRule && (
                <span className="truncate font-mono text-[10px] text-[var(--text-secondary)]">{selectedRule.id}</span>
              )}
            </header>
            <div className="min-h-0 flex-1 space-y-1.5 overflow-y-auto p-3">
              {!selectedRule ? (
                <p className="py-6 text-center text-xs text-[var(--text-secondary)]">
                  Select a condition rule on the left to inspect its evaluation & freshness log.
                </p>
              ) : evals.length === 0 ? (
                <p className="py-6 text-center text-xs text-[var(--text-secondary)]">No evaluations logged yet for this rule.</p>
              ) : (
                evals.map((ev) => (
                  <div
                    key={ev.id}
                    className="rounded-[6px] border border-[var(--memphis-ink-border)]/40 bg-[var(--surface-2)] px-2.5 py-1.5 text-[11px]"
                  >
                    <div className="flex items-center justify-between font-mono">
                      <span className="font-bold uppercase text-[var(--text-primary)]">{ev.outcome}</span>
                      <span className="text-[10px] text-[var(--text-secondary)]">
                        {new Date(ev.evaluated_at_ms).toLocaleTimeString()}
                      </span>
                    </div>
                    {ev.error && <p className="mt-0.5 text-[11px] text-[var(--memphis-coral)]">{ev.error}</p>}
                  </div>
                ))
              )}
            </div>
          </section>
        </aside>
      </div>
    </div>
  );
}
