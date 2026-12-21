import * as React from "react";
import {
  Compass,
  Newspaper,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Send,
  Sliders,
  Trash2,
} from "lucide-react";

import { ApiAuthError, nexusApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import type {
  CommuteProfile,
  ReminderBriefingPayload,
  ReminderBriefingPreferences,
  ReminderPersonalizationProfile,
} from "@/types/nexus";

export interface ReminderBriefingsPanelProps {
  onAuthRequired: () => void;
}

export function ReminderBriefingsPanel({ onAuthRequired }: ReminderBriefingsPanelProps) {
  const [mode, setMode] = React.useState<"daily" | "weekly">("daily");
  const [briefing, setBriefing] = React.useState<ReminderBriefingPayload | null>(null);
  const [prefs, setPrefs] = React.useState<ReminderBriefingPreferences | null>(null);
  const [profiles, setProfiles] = React.useState<CommuteProfile[]>([]);
  const [pers, setPers] = React.useState<ReminderPersonalizationProfile | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [saving, setSaving] = React.useState(false);
  const [notice, setNotice] = React.useState<string | null>(null);
  const [confirmReset, setConfirmReset] = React.useState(false);

  // New commute route quick form
  const [routeLabel, setRouteLabel] = React.useState("");
  const [destKey, setDestKey] = React.useState("");
  const [baseMin, setBaseMin] = React.useState(35);
  const [rainMin, setRainMin] = React.useState(15);
  const prepMin = 15;

  const loadAll = React.useCallback(async () => {
    setLoading(true);
    try {
      const [brRes, prRes, cpRes, peRes] = await Promise.all([
        mode === "daily" ? nexusApi.fetchDailyBriefing() : nexusApi.fetchWeeklyBriefing(),
        nexusApi.fetchBriefingPreferences(),
        nexusApi.fetchCommuteProfiles(),
        nexusApi.fetchReminderPersonalization(),
      ]);
      setBriefing(brRes);
      setPrefs(prRes.preferences);
      setProfiles(cpRes.profiles || []);
      setPers(peRes.personalization);
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setNotice(err instanceof Error ? err.message : "Failed to load briefings & personalization.");
    } finally {
      setLoading(false);
    }
  }, [mode, onAuthRequired]);

  React.useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleSaveBriefingPrefs = async () => {
    if (!prefs) return;
    setSaving(true);
    setNotice(null);
    try {
      const res = await nexusApi.patchBriefingPreferences(prefs);
      setPrefs(res.preferences);
      setNotice("Briefing schedule & category preferences saved.");
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setNotice(err instanceof Error ? err.message : "Save failed.");
    } finally {
      setSaving(false);
    }
  };

  const handleDeliverNow = async () => {
    setSaving(true);
    setNotice(null);
    try {
      const res = await nexusApi.deliverBriefingNow({ briefing_type: mode, force: true });
      setNotice(
        res.delivered
          ? `${mode === "daily" ? "Daily" : "Weekly"} briefing delivered.`
          : `Briefing skipped: ${res.skipped_reason || "deduplicated"}`,
      );
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setNotice(err instanceof Error ? err.message : "Delivery failed.");
    } finally {
      setSaving(false);
    }
  };

  const handleAddRoute = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!routeLabel.trim() || !destKey.trim()) return;
    try {
      await nexusApi.upsertCommuteProfile({
        label: routeLabel.trim(),
        destination_key: destKey.trim().toLowerCase(),
        destination_label: routeLabel.trim(),
        baseline_minutes: baseMin,
        prep_buffer_minutes: prepMin,
        rain_buffer_minutes: rainMin,
      });
      setRouteLabel("");
      setDestKey("");
      setNotice("Commute route baseline saved.");
      await loadAll();
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setNotice(err instanceof Error ? err.message : "Failed to save route.");
    }
  };

  const handleDeleteRoute = async (id: string) => {
    try {
      await nexusApi.deleteCommuteProfile(id);
      await loadAll();
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
    }
  };

  const handleSavePersonalization = async () => {
    if (!pers) return;
    setSaving(true);
    setNotice(null);
    try {
      const res = await nexusApi.patchReminderPersonalization({
        adaptive_suggestions_enabled: pers.adaptive_suggestions_enabled,
        learning_enabled: pers.learning_enabled,
        preferred_snooze_minutes: pers.preferred_snooze_minutes,
        lead_time_by_category: pers.lead_time_by_category,
      });
      setPers(res.personalization);
      setNotice("Personalization profile updated.");
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setNotice(err instanceof Error ? err.message : "Update failed.");
    } finally {
      setSaving(false);
    }
  };

  const handleResetPersonalization = async () => {
    setSaving(true);
    try {
      const res = await nexusApi.resetReminderPersonalization();
      setPers(res.personalization);
      setConfirmReset(false);
      setNotice("Personalization reset to defaults.");
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3 p-4 lg:overflow-hidden">
      {notice && (
        <div className="shrink-0 rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-teal)]/15 px-3 py-2 text-xs text-[var(--text-primary)]">
          {notice}
        </div>
      )}

      <div className="grid min-h-0 flex-1 grid-cols-1 gap-4 lg:grid-cols-12 lg:overflow-hidden">
        {/* Left 6 cols: Daily/Weekly Briefings */}
        <section className="flex min-h-0 flex-col rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] shadow-[var(--shadow-memphis-sm)] lg:col-span-6 lg:overflow-hidden">
          <header className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-3.5 py-2.5">
            <div className="flex items-center gap-2">
              <Newspaper className="size-4 text-[var(--memphis-cobalt)]" />
              <h3 className="font-display text-sm font-bold text-[var(--text-primary)]">Intelligent Briefings</h3>
            </div>
            <div className="flex items-center gap-1.5">
              {(["daily", "weekly"] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => setMode(m)}
                  className={cn(
                    "h-7 rounded-[6px] border-2 border-[var(--memphis-ink-border)] px-2.5 font-display text-xs font-bold capitalize",
                    mode === m ? "bg-[var(--memphis-mustard)] text-[#171717]" : "bg-[var(--surface-1)] text-[var(--text-secondary)]",
                  )}
                >
                  {m}
                </button>
              ))}
              <button
                type="button"
                onClick={() => void handleDeliverNow()}
                disabled={saving}
                className="inline-flex h-7 items-center gap-1 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-teal)] px-2.5 font-display text-xs font-bold text-[#171717]"
              >
                <Send className="size-3" />
                <span>Send Now</span>
              </button>
            </div>
          </header>

          <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3.5">
            {loading && !briefing ? (
              <div className="flex items-center justify-center py-8 text-xs text-[var(--text-secondary)]">
                <RefreshCw className="mr-2 size-4 animate-spin" />
                Composing briefing…
              </div>
            ) : briefing ? (
              <div className="space-y-2 rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] p-3">
                <div className="flex items-center justify-between">
                  <span className="font-mono text-[11px] font-bold uppercase text-[var(--text-secondary)]">
                    {briefing.window_key}
                  </span>
                  <span className="font-mono text-[10px] text-[var(--text-secondary)]">
                    cap {briefing.max_items_per_section}/section
                  </span>
                </div>
                <pre className="whitespace-pre-wrap font-sans text-xs leading-relaxed text-[var(--text-primary)]">
                  {briefing.summary_text}
                </pre>
              </div>
            ) : null}

            {prefs && (
              <div className="space-y-2.5 rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] p-3">
                <h4 className="font-display text-xs font-bold uppercase text-[var(--text-primary)]">
                  Delivery Schedule & Caps
                </h4>
                <div className="grid grid-cols-2 gap-2 text-xs">
                  <label className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={prefs.daily_enabled}
                      onChange={(e) => setPrefs({ ...prefs, daily_enabled: e.target.checked })}
                    />
                    <span>Daily at</span>
                    <input
                      type="time"
                      value={prefs.daily_time}
                      onChange={(e) => setPrefs({ ...prefs, daily_time: e.target.value })}
                      className="h-7 rounded border border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-1.5 font-mono text-xs"
                    />
                  </label>
                  <label className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={prefs.weekly_enabled}
                      onChange={(e) => setPrefs({ ...prefs, weekly_enabled: e.target.checked })}
                    />
                    <span>Weekly</span>
                    <input
                      type="time"
                      value={prefs.weekly_time}
                      onChange={(e) => setPrefs({ ...prefs, weekly_time: e.target.value })}
                      className="h-7 rounded border border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-1.5 font-mono text-xs"
                    />
                  </label>
                </div>
                <div className="flex items-center justify-between gap-2 pt-1">
                  <label className="flex items-center gap-2 text-xs text-[var(--text-secondary)]">
                    <span>Max items/section</span>
                    <input
                      type="number"
                      min={1}
                      max={8}
                      value={prefs.max_items_per_section}
                      onChange={(e) => setPrefs({ ...prefs, max_items_per_section: Number(e.target.value) || 4 })}
                      className="h-7 w-16 rounded border border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-2 font-mono text-xs text-[var(--text-primary)]"
                    />
                  </label>
                  <button
                    type="button"
                    disabled={saving}
                    onClick={() => void handleSaveBriefingPrefs()}
                    className="inline-flex h-7 items-center gap-1 rounded-[5px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-cobalt)] px-2.5 font-display text-xs font-bold text-white"
                  >
                    <Save className="size-3" />
                    <span>Save Briefing Prefs</span>
                  </button>
                </div>
              </div>
            )}
          </div>
        </section>

        {/* Right 6 cols: Commute Profiles & Inspectable Personalization */}
        <aside className="flex min-h-0 flex-col gap-3 lg:col-span-6 lg:overflow-y-auto lg:pr-1">
          {/* Personalization Card */}
          {pers && (
            <section className="space-y-2.5 rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-3.5 shadow-[var(--shadow-memphis-sm)]">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <Sliders className="size-4 text-[var(--memphis-lavender)]" />
                  <h4 className="font-display text-sm font-bold text-[var(--text-primary)]">
                    Inspectable Personalization
                  </h4>
                </div>
                {confirmReset ? (
                  <div className="flex items-center gap-1">
                    <button
                      type="button"
                      onClick={() => void handleResetPersonalization()}
                      className="h-6 rounded border border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)] px-2 font-display text-[11px] font-bold text-white"
                    >
                      Confirm Reset
                    </button>
                    <button
                      type="button"
                      onClick={() => setConfirmReset(false)}
                      className="h-6 rounded border border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2 text-[11px]"
                    >
                      Cancel
                    </button>
                  </div>
                ) : (
                  <button
                    type="button"
                    onClick={() => setConfirmReset(true)}
                    className="inline-flex h-7 items-center gap-1 rounded-[5px] border border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2 font-display text-[11px] font-bold text-[var(--text-secondary)]"
                  >
                    <RotateCcw className="size-3" />
                    <span>Reset</span>
                  </button>
                )}
              </div>

              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 text-xs">
                <label className="flex items-center justify-between rounded-[6px] border border-[var(--memphis-ink-border)]/40 bg-[var(--surface-2)] px-2.5 py-2">
                  <span className="font-medium text-[var(--text-primary)]">Adaptive Suggestions</span>
                  <input
                    type="checkbox"
                    checked={pers.adaptive_suggestions_enabled}
                    onChange={(e) => setPers({ ...pers, adaptive_suggestions_enabled: e.target.checked })}
                  />
                </label>
                <label className="flex items-center justify-between rounded-[6px] border border-[var(--memphis-ink-border)]/40 bg-[var(--surface-2)] px-2.5 py-2">
                  <span className="font-medium text-[var(--text-primary)]">Gradual Habit Learning</span>
                  <input
                    type="checkbox"
                    checked={pers.learning_enabled}
                    onChange={(e) => setPers({ ...pers, learning_enabled: e.target.checked })}
                  />
                </label>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                <label className="flex items-center gap-2 text-[var(--text-secondary)]">
                  <span>Preferred Snooze (min)</span>
                  <input
                    type="number"
                    min={1}
                    max={240}
                    value={pers.preferred_snooze_minutes ?? ""}
                    placeholder="Auto"
                    onChange={(e) =>
                      setPers({
                        ...pers,
                        preferred_snooze_minutes: e.target.value ? Number(e.target.value) : null,
                      })
                    }
                    className="h-7 w-20 rounded border border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2 font-mono text-xs text-[var(--text-primary)]"
                  />
                </label>
                <span className="font-mono text-[11px] text-[var(--text-secondary)]">
                  Observed samples: {pers.observed_stats?.sample_count_completed ?? 0} done ·{" "}
                  {pers.observed_stats?.sample_count_snoozed ?? 0} snoozes
                </span>
              </div>

              <button
                type="button"
                disabled={saving}
                onClick={() => void handleSavePersonalization()}
                className="inline-flex h-8 items-center gap-1.5 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-3 font-display text-xs font-bold text-[#171717]"
              >
                <Save className="size-3.5" />
                <span>Save Personalization</span>
              </button>
            </section>
          )}

          {/* Commute Corridor Profiles */}
          <section className="space-y-2.5 rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-3.5 shadow-[var(--shadow-memphis-sm)]">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Compass className="size-4 text-[var(--memphis-teal)]" />
                <h4 className="font-display text-sm font-bold text-[var(--text-primary)]">
                  Commute Baselines
                </h4>
              </div>
              <span className="font-mono text-[10px] text-[var(--text-secondary)]">
                configured_baseline + weather rain buffer
              </span>
            </div>

            <div className="space-y-1.5">
              {profiles.map((p) => (
                <div
                  key={p.id}
                  className="flex items-center justify-between gap-2 rounded-[6px] border border-[var(--memphis-ink-border)]/50 bg-[var(--surface-2)] px-2.5 py-2 text-xs"
                >
                  <div className="min-w-0">
                    <p className="truncate font-display font-bold text-[var(--text-primary)]">{p.label}</p>
                    <p className="font-mono text-[10px] text-[var(--text-secondary)]">
                      {p.travel_mode} · {p.baseline_minutes}m route + {p.prep_buffer_minutes}m prep + {p.rain_buffer_minutes}m rain
                    </p>
                  </div>
                  <button
                    type="button"
                    aria-label={`Delete ${p.label}`}
                    onClick={() => void handleDeleteRoute(p.id)}
                    className="inline-flex size-7 shrink-0 items-center justify-center rounded border border-[var(--memphis-ink-border)] bg-[var(--surface-1)] text-[var(--text-secondary)] hover:text-[var(--memphis-coral)]"
                  >
                    <Trash2 className="size-3" />
                  </button>
                </div>
              ))}
            </div>

            <form onSubmit={(e) => void handleAddRoute(e)} className="grid grid-cols-2 gap-2 pt-1 sm:grid-cols-6">
              <input
                type="text"
                value={routeLabel}
                onChange={(e) => setRouteLabel(e.target.value)}
                placeholder="Route label"
                className="col-span-2 h-8 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2 text-xs"
              />
              <input
                type="text"
                value={destKey}
                onChange={(e) => setDestKey(e.target.value)}
                placeholder="Key (e.g. gym)"
                className="h-8 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2 text-xs"
              />
              <input
                type="number"
                min={5}
                max={360}
                value={baseMin}
                onChange={(e) => setBaseMin(Number(e.target.value) || 30)}
                title="Baseline travel minutes"
                className="h-8 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2 font-mono text-xs"
              />
              <input
                type="number"
                min={0}
                max={120}
                value={rainMin}
                onChange={(e) => setRainMin(Number(e.target.value) || 15)}
                title="Rain buffer minutes"
                className="h-8 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2 font-mono text-xs"
              />
              <button
                type="submit"
                disabled={!routeLabel.trim() || !destKey.trim()}
                className="inline-flex h-8 items-center justify-center gap-1 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-teal)] font-display text-xs font-bold text-[#171717] disabled:opacity-50"
              >
                <Plus className="size-3.5" />
                <span>Add</span>
              </button>
            </form>
          </section>
        </aside>
      </div>
    </div>
  );
}
