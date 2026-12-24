import * as React from "react";
import { Droplets, Monitor, Moon, RefreshCw, SlidersHorizontal, Sun } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { nexusApi } from "@/lib/api";

type SyncBundle = Awaited<ReturnType<typeof nexusApi.fetchDesktopSyncBundle>>;

export function DesktopCompanionCard({ onAuthRequired }: { onAuthRequired?: () => void }) {
  const [bundle, setBundle] = React.useState<SyncBundle | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [prefsOpen, setPrefsOpen] = React.useState(false);
  const [goalDraft, setGoalDraft] = React.useState("2400");
  const [cityDraft, setCityDraft] = React.useState("Bekasi");
  const [shiftDraft, setShiftDraft] = React.useState("0");

  const load = React.useCallback(async (syncDrafts = false) => {
    try {
      const data = await nexusApi.fetchDesktopSyncBundle();
      setBundle(data);
      setError(null);
      if (syncDrafts && data.preferences) {
        setGoalDraft(String(data.preferences.waterGoalMl ?? 2400));
        setCityDraft(data.preferences.prayerCity || "Bekasi");
        setShiftDraft(String(data.preferences.prayerShiftMin ?? 0));
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Sync unavailable";
      if (/401|auth/i.test(msg)) {
        onAuthRequired?.();
      }
      setError("Offline or awaiting auth");
    }
  }, [onAuthRequired]);

  React.useEffect(() => {
    void load(true);
    const id = window.setInterval(() => void load(false), 20_000);
    return () => window.clearInterval(id);
  }, [load]);

  const handleAddWater = async (ml: number) => {
    setBusy(true);
    try {
      await nexusApi.updateDesktopWater({ addMl: ml, updatedAt: Date.now(), source: "web" });
      await load(false);
    } finally {
      setBusy(false);
    }
  };

  const handleSavePrefs = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      await nexusApi.updateDesktopPreferences({
        waterGoalMl: Math.max(500, Math.min(8000, Number(goalDraft) || 2400)),
        prayerCity: cityDraft.trim() || "Bekasi",
        prayerShiftMin: Math.max(-120, Math.min(120, Number(shiftDraft) || 0)),
        updatedAt: Date.now(),
      });
      setPrefsOpen(false);
      await load(true);
    } finally {
      setBusy(false);
    }
  };

  const status = bundle?.desktop?.syncStatus ?? "offline";
  const badgeVariant = status === "live" ? "accent" : status === "stale" ? "neutral" : "neutral";
  const act = bundle?.desktop?.modules?.activity;
  const prayer = bundle?.desktop?.modules?.prayer;
  const water = bundle?.water;
  const waterGoal = Math.max(250, water?.goalMl || bundle?.preferences?.waterGoalMl || 2400);
  const waterMl = Math.max(0, water?.intakeMl || 0);
  const waterPct = Math.min(100, Math.round((waterMl / waterGoal) * 100));
  const lastSyncLabel = bundle?.desktop?.lastSyncAtMs
    ? new Date(bundle.desktop.lastSyncAtMs).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
    : "—";

  return (
    <section aria-label="Friday Desktop Sync" className="space-y-3">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-xs text-[var(--text-secondary)]">
          <Monitor className="size-3.5 text-[var(--text-muted)]" strokeWidth={1.6} />
          <span className="font-medium text-[var(--text-primary)]">
            {bundle?.desktop?.deviceId || "Friday Desktop"}
          </span>
          <Badge variant={badgeVariant} className="uppercase tracking-wider text-[10px]">
            {status}
          </Badge>
        </div>
        <div className="flex items-center gap-1.5">
          <span className="font-mono text-[10px] text-[var(--text-muted)]">
            {status === "live" ? `Synced ${lastSyncLabel}` : status === "stale" ? `Stale · ${lastSyncLabel}` : error || "Offline"}
          </span>
          <button
            type="button"
            onClick={() => void load(false)}
            className="p-1 text-[var(--text-muted)] hover:text-[var(--text-primary)]"
            aria-label="Refresh desktop sync"
          >
            <RefreshCw className="size-3" />
          </button>
          <button
            type="button"
            onClick={() => setPrefsOpen((o) => !o)}
            className="p-1 text-[var(--text-muted)] hover:text-[var(--text-primary)]"
            aria-label="Shared preferences"
          >
            <SlidersHorizontal className="size-3" />
          </button>
        </div>
      </div>

      {/* Live Desktop Activity (only shown when live — never fakes stale state as live) */}
      <div className="grid grid-cols-2 gap-3 border-t border-[var(--border-subtle)] pt-3 text-xs">
        <div className="space-y-0.5">
          <div className="font-mono text-[10px] uppercase tracking-wide text-[var(--text-muted)]">Activity</div>
          <div className="truncate font-medium text-[var(--text-primary)]">
            {status === "live" ? act?.currentApp || "Idle" : "Desktop offline"}
          </div>
          {status === "live" && act?.visibleOtherMonitors && act.visibleOtherMonitors.length > 0 && (
            <div className="truncate text-[10px] text-[var(--text-muted)]">
              {act.visibleOtherMonitors.map((m) => `${m.monitorLabel}: ${m.displayName}`).join(" · ")}
            </div>
          )}
          {typeof bundle?.activitySummary?.totalActiveMs === "number" && bundle.activitySummary.totalActiveMs > 0 && (
            <div className="truncate font-mono text-[10px] text-[var(--text-muted)]">
              Today: {Math.floor(bundle.activitySummary.totalActiveMs / 3_600_000)}h{" "}
              {Math.floor((bundle.activitySummary.totalActiveMs % 3_600_000) / 60_000)}m
            </div>
          )}
        </div>

        <div className="space-y-0.5">
          <div className="flex items-center gap-1 font-mono text-[10px] uppercase tracking-wide text-[var(--text-muted)]">
            {prayer?.isNight ? <Moon className="size-3" /> : <Sun className="size-3" />}
            <span>Prayer</span>
          </div>
          <div className="truncate font-medium text-[var(--text-primary)]">
            {prayer?.nextPrayer ? `${prayer.nextPrayer} ${prayer.nextTime || ""}` : bundle?.preferences?.prayerCity || "Bekasi"}
          </div>
          {prayer?.countdown && (
            <div className="text-[10px] text-[var(--text-muted)]">
              {prayer.phaseLabel || ""} · in {prayer.countdown}
            </div>
          )}
        </div>
      </div>

      {/* Canonical Water Hydration (always available even when Desktop is offline) */}
      <div className="space-y-2 border-t border-[var(--border-subtle)] pt-3">
        <div className="flex items-center justify-between gap-2 text-xs">
          <span className="inline-flex items-center gap-1.5 font-medium text-[var(--text-primary)]">
            <Droplets className="size-3.5 text-sky-400" strokeWidth={1.6} />
            {(waterMl / 1000).toFixed(2)} / {(waterGoal / 1000).toFixed(1)} L
          </span>
          <button
            type="button"
            disabled={busy}
            onClick={() => void handleAddWater(bundle?.preferences?.waterBottleMl || 250)}
            className="aoi-btn-secondary h-7 px-2.5 text-[11px] disabled:opacity-50"
          >
            +{bundle?.preferences?.waterBottleMl || 250} ml
          </button>
        </div>
        <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--surface-sunken)]">
          <div
            className="h-full rounded-full bg-sky-400 transition-all duration-300"
            style={{ width: `${waterPct}%` }}
          />
        </div>
      </div>

      {prefsOpen && (
        <form onSubmit={handleSavePrefs} className="grid grid-cols-3 gap-2 border-t border-[var(--border-subtle)] pt-3 text-[11px]">
          <label className="space-y-1">
            <span className="text-[var(--text-muted)]">Goal (ml)</span>
            <input
              type="number"
              min={500}
              max={8000}
              step={100}
              value={goalDraft}
              onChange={(e) => setGoalDraft(e.target.value)}
              className="w-full rounded border border-[var(--border-subtle)] bg-transparent px-2 py-1 text-xs"
            />
          </label>
          <label className="space-y-1">
            <span className="text-[var(--text-muted)]">Prayer City</span>
            <input
              value={cityDraft}
              onChange={(e) => setCityDraft(e.target.value)}
              className="w-full rounded border border-[var(--border-subtle)] bg-transparent px-2 py-1 text-xs"
            />
          </label>
          <label className="space-y-1">
            <span className="text-[var(--text-muted)]">Shift (min)</span>
            <input
              type="number"
              min={-120}
              max={120}
              value={shiftDraft}
              onChange={(e) => setShiftDraft(e.target.value)}
              className="w-full rounded border border-[var(--border-subtle)] bg-transparent px-2 py-1 text-xs"
            />
          </label>
          <div className="col-span-3 flex justify-end gap-2">
            <button type="button" onClick={() => setPrefsOpen(false)} className="aoi-btn-secondary h-7 px-2.5 text-[11px]">
              Cancel
            </button>
            <button type="submit" disabled={busy} className="aoi-btn-primary h-7 px-2.5 text-[11px]">
              Save &amp; Sync
            </button>
          </div>
        </form>
      )}
    </section>
  );
}
