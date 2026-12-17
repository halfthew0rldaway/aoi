import * as React from "react";
import {
  Activity,
  Brain,
  CalendarDays,
  Check,
  Clipboard,
  CloudRain,
  Copy,
  ExternalLink,
  FileText,
  GraduationCap,
  Paperclip,
  Play,
  Plus,
  RefreshCw,
  Save,
  Send,
  Sparkles,
  Terminal,
  Trash2,
  Video,
  Zap,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { EmptyState } from "@/components/ui/empty-state";
import { ProactiveHubTab } from "@/components/situation/ProactiveHubTab";
import { SelfLearningPanel } from "@/components/situation/SelfLearningPanel";
import { WorkerActivityPanel } from "@/components/situation/WorkerActivityPanel";
import { ApiAuthError, nexusApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import type {
  AutomationsOverviewResponse,
  CommuteRadarResponse,
  KulonDraftItem,
  KulonStudioResponse,
  QuickDropItem,
  ServiceLogsResponse,
  TelegramStatusResponse,
} from "@/types/nexus";

const AdvancedCalendarView = React.lazy(() => import("@/components/situation/AdvancedCalendarView"));

export interface OpsStudioPanelProps {
  onAuthRequired: () => void;
  onRefreshAll?: () => void;
  onAskFriday?: (prompt: string) => void;
}

type OpsTab = "commute" | "calendar" | "kulon" | "proactive" | "drops" | "telegram" | "learning" | "automations";

const DROPS_CACHE_KEY = "aoi_quick_drops_cache_v1";
const IS_JSDOM =
  typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent);

function loadCachedDrops(): QuickDropItem[] {
  try {
    const raw = window.localStorage.getItem(DROPS_CACHE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as unknown;
    return Array.isArray(parsed) ? (parsed as QuickDropItem[]) : [];
  } catch {
    return [];
  }
}

function saveCachedDrops(drops: QuickDropItem[]): void {
  try {
    window.localStorage.setItem(DROPS_CACHE_KEY, JSON.stringify(drops.slice(0, 25)));
  } catch {
    // ignore storage errors
  }
}

function formatCountdown(minutes: number): string {
  if (minutes <= 0 && minutes >= -120) return "LIVE NOW";
  if (minutes < 60) return `in ${minutes}m`;
  const hours = Math.floor(minutes / 60);
  const mins = minutes % 60;
  if (hours < 24) return `in ${hours}h ${mins}m`;
  const days = Math.floor(hours / 24);
  const remH = hours % 24;
  return `in ${days}d ${remH}h`;
}

export function OpsStudioPanel({
  onAuthRequired,
  onRefreshAll,
  onAskFriday,
}: OpsStudioPanelProps) {
  const [activeTab, setActiveTab] = React.useState<OpsTab>("commute");

  // Commute Radar state
  const [commute, setCommute] = React.useState<CommuteRadarResponse | null>(null);
  const [commuteLoading, setCommuteLoading] = React.useState(false);

  // Kulon Studio state
  const [kulon, setKulon] = React.useState<KulonStudioResponse | null>(null);
  const [kulonLoading, setKulonLoading] = React.useState(false);
  const [selectedDraft, setSelectedDraft] = React.useState<KulonDraftItem | null>(null);
  const [draftEditorOpen, setDraftEditorOpen] = React.useState(false);
  const [draftTitle, setDraftTitle] = React.useState("");
  const [draftCourse, setDraftCourse] = React.useState("UNDIRA");
  const [draftMessage, setDraftMessage] = React.useState("");
  const [draftSaving, setDraftSaving] = React.useState(false);
  const [draftAutoBusy, setDraftAutoBusy] = React.useState(false);

  // Quick Drop state
  const [drops, setDrops] = React.useState<QuickDropItem[]>(() => loadCachedDrops());
  const [dropsOffline, setDropsOffline] = React.useState(false);
  const [dropText, setDropText] = React.useState("");
  const [dropTitle, setDropTitle] = React.useState("");
  const [dropPinToBrain, setDropPinToBrain] = React.useState(false);
  const [dropBusy, setDropBusy] = React.useState(false);
  const [copiedId, setCopiedId] = React.useState<string | null>(null);
  const dropFileRef = React.useRef<HTMLInputElement>(null);

  // Telegram Two-Way Sync state
  const [tgStatus, setTgStatus] = React.useState<TelegramStatusResponse | null>(null);
  const [tgCustomText, setTgCustomText] = React.useState("");
  const [tgBusy, setTgBusy] = React.useState<string | null>(null);
  const [tgNotice, setTgNotice] = React.useState<string | null>(null);

  // Automations & Live Logs state
  const [automations, setAutomations] =
    React.useState<AutomationsOverviewResponse | null>(null);
  const [automationView, setAutomationView] = React.useState<"activity" | "schedules">("activity");
  const [runningJobId, setRunningJobId] = React.useState<string | null>(null);
  const [backupNotice, setBackupNotice] = React.useState<string | null>(null);
  const [selectedLogService, setSelectedLogService] = React.useState<string>("aoi");
  const [logData, setLogData] = React.useState<ServiceLogsResponse | null>(null);
  const [logLoading, setLogLoading] = React.useState(false);
  const [logFilter, setLogFilter] = React.useState("");

  const [bannerError, setBannerError] = React.useState<string | null>(null);

  const loadCommute = React.useCallback(async (force = false) => {
    setCommuteLoading(true);
    try {
      const res = await nexusApi.fetchCommuteRadar(force);
      setCommute(res);
    } catch {
      // keep existing state cleanly
    } finally {
      setCommuteLoading(false);
    }
  }, []);

  const loadKulon = React.useCallback(async () => {
    setKulonLoading(true);
    try {
      const res = await nexusApi.fetchKulonStudio();
      setKulon(res);
    } catch {
      // ignore in offline mode
    } finally {
      setKulonLoading(false);
    }
  }, []);

  const loadDrops = React.useCallback(async () => {
    try {
      const res = await nexusApi.fetchDrops();
      setDrops(res.drops);
      saveCachedDrops(res.drops);
      setDropsOffline(false);
    } catch {
      setDropsOffline(true);
    }
  }, []);

  const loadTelegram = React.useCallback(async () => {
    try {
      const res = await nexusApi.fetchTelegramStatus();
      setTgStatus(res);
    } catch {
      // ignore
    }
  }, []);

  const loadAutomations = React.useCallback(async () => {
    try {
      const res = await nexusApi.fetchAutomations();
      setAutomations(res);
    } catch {
      // ignore
    }
  }, []);

  const loadLogs = React.useCallback(async (service: string) => {
    setLogLoading(true);
    try {
      const res = await nexusApi.fetchServiceLogs(service, 80);
      setLogData(res);
    } catch {
      // ignore
    } finally {
      setLogLoading(false);
    }
  }, []);

  // Load initial data lazily by active tab (skipped in JSDOM to keep tests deterministic)
  React.useEffect(() => {
    if (IS_JSDOM) return;
    if (activeTab === "commute" && !commute) void loadCommute(false);
    if (activeTab === "kulon" && !kulon) void loadKulon();
    if (activeTab === "drops") void loadDrops();
    if (activeTab === "telegram" && !tgStatus) void loadTelegram();
    if (activeTab === "automations") {
      void loadAutomations();
      if (automationView === "schedules") void loadLogs(selectedLogService);
    }
  }, [
    activeTab,
    automationView,
    commute,
    kulon,
    loadAutomations,
    loadCommute,
    loadDrops,
    loadKulon,
    loadLogs,
    loadTelegram,
    selectedLogService,
    tgStatus,
  ]);

  const handleCopy = async (id: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedId(id);
      window.setTimeout(() => {
        setCopiedId((prev) => (prev === id ? null : prev));
      }, 1600);
    } catch {
      // ignore clipboard errors
    }
  };

  const handleCreateDrop = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!dropText.trim()) return;
    setDropBusy(true);
    setBannerError(null);
    try {
      const device =
        /Android|iPhone|iPad/i.test(navigator.userAgent) ? "mobile" : "desktop";
      const res = await nexusApi.createDrop({
        content: dropText.trim(),
        title: dropTitle.trim(),
        source_device: device,
        pin_to_brain: dropPinToBrain,
      });
      setDrops((prev) => {
        const next = [res.drop, ...prev];
        saveCachedDrops(next);
        return next;
      });
      setDropText("");
      setDropTitle("");
      if (dropPinToBrain) onRefreshAll?.();
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setBannerError(err instanceof Error ? err.message : "Failed to save drop");
    } finally {
      setDropBusy(false);
    }
  };

  const handleDropFileUpload = async (file: File | undefined) => {
    if (!file) return;
    setDropBusy(true);
    setBannerError(null);
    try {
      const dataUrl = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result || ""));
        reader.onerror = () => reject(new Error("Failed to read file"));
        reader.readAsDataURL(file);
      });
      const device =
        /Android|iPhone|iPad/i.test(navigator.userAgent) ? "mobile" : "desktop";
      const res = await nexusApi.createDrop({
        kind: "file",
        title: file.name,
        file_name: file.name,
        mime_type: file.type || "application/octet-stream",
        data_base64: dataUrl,
        source_device: device,
        pin_to_brain: dropPinToBrain,
      });
      setDrops((prev) => {
        const next = [res.drop, ...prev];
        saveCachedDrops(next);
        return next;
      });
      if (dropPinToBrain) onRefreshAll?.();
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setBannerError(err instanceof Error ? err.message : "File drop failed");
    } finally {
      setDropBusy(false);
      if (dropFileRef.current) dropFileRef.current.value = "";
    }
  };

  const handlePinDrop = async (dropId: string) => {
    try {
      await nexusApi.pinDropToBrain(dropId);
      setDrops((prev) =>
        prev.map((d) => (d.id === dropId ? { ...d, pinned_to_brain: true } : d)),
      );
      onRefreshAll?.();
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
    }
  };

  const handleDeleteDrop = async (dropId: string) => {
    try {
      await nexusApi.deleteDrop(dropId);
      setDrops((prev) => {
        const next = prev.filter((d) => d.id !== dropId);
        saveCachedDrops(next);
        return next;
      });
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
    }
  };

  const handleOpenDraftEditor = (draft?: KulonDraftItem) => {
    if (draft) {
      setSelectedDraft(draft);
      setDraftTitle(draft.title);
      setDraftCourse(draft.course);
      setDraftMessage(draft.message);
    } else {
      setSelectedDraft(null);
      setDraftTitle("");
      setDraftCourse("UNDIRA");
      setDraftMessage("");
    }
    setDraftEditorOpen(true);
  };

  const handleSaveKulonDraft = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!draftTitle.trim() || !draftMessage.trim()) return;
    setDraftSaving(true);
    setBannerError(null);
    try {
      await nexusApi.saveKulonDraft({
        filename: selectedDraft?.filename ?? null,
        course: draftCourse.trim() || "UNDIRA",
        title: draftTitle.trim(),
        message: draftMessage,
        lecturer: selectedDraft?.lecturer || "",
        prompt: selectedDraft?.prompt || "",
        subject: selectedDraft?.subject || draftTitle.trim(),
        url: selectedDraft?.url || "",
      });
      setDraftEditorOpen(false);
      await loadKulon();
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setBannerError(err instanceof Error ? err.message : "Failed to save draft");
    } finally {
      setDraftSaving(false);
    }
  };

  const handleDeleteKulonDraft = async (filename: string) => {
    try {
      await nexusApi.deleteKulonDraft(filename);
      if (selectedDraft?.filename === filename) {
        setSelectedDraft(null);
        setDraftEditorOpen(false);
      }
      await loadKulon();
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
    }
  };

  const handleSendTelegram = async (
    kind: "custom" | "morning_brief" | "bom" | "kulon",
  ) => {
    setTgBusy(kind);
    setTgNotice(null);
    try {
      const res = await nexusApi.sendTelegram(
        kind === "custom" ? { kind, text: tgCustomText.trim() } : { kind },
      );
      if (res.delivered) {
        setTgNotice(`Sent (${kind}) to Telegram.`);
        if (kind === "custom") setTgCustomText("");
      } else {
        setTgNotice(res.detail || "Telegram unavailable — saved to AOI Alerts fallback.");
      }
      await loadTelegram();
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setTgNotice(err instanceof Error ? err.message : "Telegram send failed");
    } finally {
      setTgBusy(null);
    }
  };

  const handleSyncTelegramInbound = async () => {
    setTgBusy("inbound");
    setTgNotice(null);
    try {
      const res = await nexusApi.syncTelegramInbound();
      setTgNotice(
        res.ingested_count > 0
          ? `Synced ${res.ingested_count} new Telegram item(s) into Second Brain.`
          : "Telegram inbox is already up to date.",
      );
      await loadTelegram();
      if (res.ingested_count > 0) onRefreshAll?.();
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setTgNotice(err instanceof Error ? err.message : "Inbound sync failed");
    } finally {
      setTgBusy(null);
    }
  };

  const handleRunAutomation = async (jobId: string) => {
    setRunningJobId(jobId);
    setBannerError(null);
    try {
      const res = await nexusApi.runAutomation(jobId);
      setBackupNotice(`${res.job_id}: ${res.summary} (${res.duration_ms}ms)`);
      await loadAutomations();
      onRefreshAll?.();
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setBannerError(err instanceof Error ? err.message : "Automation failed");
    } finally {
      setRunningJobId(null);
    }
  };

  const filteredLogs = React.useMemo(() => {
    const lines = logData?.lines ?? [];
    const q = logFilter.trim().toLowerCase();
    if (!q) return lines;
    return lines.filter((ln) => ln.toLowerCase().includes(q));
  }, [logData?.lines, logFilter]);

  const tabs: Array<{ id: OpsTab; label: string; icon: React.ReactNode }> = [
    { id: "commute", label: "Commute Radar", icon: <CloudRain className="size-3.5" /> },
    { id: "calendar", label: "Calendar", icon: <CalendarDays className="size-3.5" /> },
    { id: "kulon", label: "Kulon Studio", icon: <GraduationCap className="size-3.5" /> },
    { id: "proactive", label: "Proactive Hub", icon: <Zap className="size-3.5" /> },
    { id: "drops", label: "Quick Drop", icon: <Clipboard className="size-3.5" /> },
    { id: "telegram", label: "Telegram Sync", icon: <Send className="size-3.5" /> },
    { id: "learning", label: "Self-Learning", icon: <Brain className="size-3.5" /> },
    { id: "automations", label: "Automations & Logs", icon: <Terminal className="size-3.5" /> },
  ];

  const handleAutoDraftKulon = async () => {
    if (!draftTitle.trim()) {
      setBannerError("Enter a forum or assignment title first to run Auto-Draft AI.");
      return;
    }
    setDraftAutoBusy(true);
    setBannerError(null);
    try {
      const res = await nexusApi.autoDraftKulonResponse({
        course: draftCourse.trim() || "UNDIRA",
        title: draftTitle.trim(),
        prompt: draftMessage.trim() || selectedDraft?.prompt || draftTitle.trim(),
        lecturer: selectedDraft?.lecturer || "",
        filename: selectedDraft?.filename || "",
      });
      if (res.draft?.message) {
        setDraftMessage(res.draft.message);
      }
      await loadKulon();
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setBannerError(err instanceof Error ? err.message : "Auto-Draft AI failed");
    } finally {
      setDraftAutoBusy(false);
    }
  };

  return (
    <section
      aria-label="AOI Operations Studio"
      className="surface-card flex flex-col overflow-hidden"
    >
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-4 py-2.5">
        <div className="flex items-center gap-2">
          <Activity className="size-4 text-[var(--accent-soft)]" strokeWidth={1.5} />
          <div>
            <h2 className="text-sm font-medium text-[var(--text-primary)]">
              Daily Ops &amp; Autonomous Hub
            </h2>
            <p className="text-[11px] text-[var(--text-muted)]">
              Commute weather, Kulon drafts, cross-device drop, Telegram sync, cron &amp; live logs
            </p>
          </div>
        </div>

        <div
          role="tablist"
          aria-label="Operations Studio tabs"
          className="flex flex-wrap gap-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-0.5"
        >
          {tabs.map((tab) => {
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setActiveTab(tab.id)}
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition-colors",
                  active
                    ? "bg-[var(--surface-2)] text-[var(--text-primary)]"
                    : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                )}
              >
                {tab.icon}
                <span>{tab.label}</span>
              </button>
            );
          })}
        </div>
      </header>

      {bannerError && (
        <div
          role="alert"
          className="flex items-center justify-between border-b border-[var(--status-danger)]/30 bg-[var(--status-danger-bg)] px-4 py-2 text-xs text-[#fca5a5]"
        >
          <span>{bannerError}</span>
          <button
            type="button"
            onClick={() => setBannerError(null)}
            className="underline hover:text-[var(--text-primary)]"
          >
            Dismiss
          </button>
        </div>
      )}

      <div className="p-4">
        {/* ── TAB 1: LIVE COMMUTE RADAR ────────────────────────────────── */}
        {activeTab === "commute" && (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 px-3.5 py-2.5">
              <div className="flex flex-wrap items-center gap-2">
                <Badge
                  variant={
                    commute?.overall_risk === "high"
                      ? "danger"
                      : commute?.overall_risk === "moderate"
                        ? "warning"
                        : commute?.overall_risk === "low"
                          ? "success"
                          : "neutral"
                  }
                >
                  {commute?.overall_risk === "high"
                    ? "High Rain Risk"
                    : commute?.overall_risk === "moderate"
                      ? "Bring Raincoat"
                      : commute?.overall_risk === "low"
                        ? "Lower Rain Signal"
                        : "Weather Unknown"}
                </Badge>
                <span className="text-xs text-[var(--text-primary)]">
                  {commute?.advisory ||
                    "Click Refresh to check weather across Pekayon ↔ Cikarang Utara."}
                </span>
                {commute?.providers && commute.providers.length > 0 && (
                  <span className="text-[10px] text-[var(--text-muted)]">
                    Sources: {commute.providers.join(" + ")}
                    {commute.provider_retrieved_at ? ` · data retrieved ${commute.provider_retrieved_at}` : ""}
                  </span>
                )}
                {commute?.risk_source && (
                  <span className="text-[10px] text-[var(--text-muted)]">
                    Risk uses {commute.risk_source}
                  </span>
                )}
                {commute?.stale && (
                  <Badge variant="neutral">Cached Fallback</Badge>
                )}
              </div>
              <button
                type="button"
                onClick={() => void loadCommute(true)}
                disabled={commuteLoading}
                className="inline-flex h-7 items-center gap-1.5 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2.5 text-xs text-[var(--text-secondary)] hover:border-[var(--border-default)] hover:text-[var(--text-primary)] disabled:opacity-50"
              >
                <RefreshCw className={commuteLoading ? "size-3 animate-spin" : "size-3"} />
                <span>{commuteLoading ? "Probing..." : "Refresh Radar"}</span>
              </button>
            </div>

            {commute?.stops && commute.stops.length > 0 ? (
              <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
                {commute.stops.map((stop) => (
                  <div
                    key={stop.id}
                    className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/50 p-3"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-medium text-[var(--text-primary)]">
                        {stop.label}
                      </span>
                      <Badge
                        variant={
                          stop.risk === "high"
                            ? "danger"
                            : stop.risk === "moderate"
                              ? "warning"
                              : stop.risk === "low"
                                ? "success"
                                : "neutral"
                        }
                      >
                        {stop.max_rain_prob_6h === null
                          ? "Rain chance unknown"
                          : `${stop.max_rain_prob_6h}% max`}
                      </Badge>
                    </div>
                    <div className="mt-1.5 flex items-baseline gap-3 font-mono-tabular text-xs text-[var(--text-secondary)]">
                      <span className="text-base font-semibold text-[var(--text-primary)]">
                        {stop.current_temp_c === null ? "—" : stop.current_temp_c.toFixed(1)}°C
                      </span>
                      <span>Rain {stop.current_rain_mm === null ? "—" : `${stop.current_rain_mm} mm`}</span>
                      <span>Wind {stop.wind_kmh === null ? "—" : `${stop.wind_kmh} km/h`}</span>
                    </div>
                    {stop.current_valid_at && (
                      <div className="mt-1 text-[10px] text-[var(--text-muted)]">
                        Model current valid {stop.current_valid_at}
                        {stop.current_rain_validity ? ` · rain covers ${stop.current_rain_validity.replaceAll("_", " ")}` : ""}
                      </div>
                    )}
                    {stop.providers && (
                      <div className="mt-1 text-[10px] leading-relaxed text-[var(--text-muted)]">
                        {Object.values(stop.providers).map((provider) => (
                          <div key={`${provider.source}-${provider.retrieved_at}`}>
                            {provider.source_url ? (
                              <a
                                href={provider.source_url}
                                target="_blank"
                                rel="noreferrer"
                                className="underline decoration-[var(--border-default)] underline-offset-2"
                              >
                                {provider.source}
                              </a>
                            ) : provider.source}
                            : {provider.freshness || provider.source_status || "status unknown"}
                            {provider.retrieved_at ? ` · retrieved ${provider.retrieved_at}` : ""}
                            {provider.cache_age_seconds !== null && provider.cache_age_seconds !== undefined
                              ? ` · cache ${provider.cache_age_seconds}s`
                              : ""}
                            {provider.current?.valid_at ? ` · model current valid ${provider.current.valid_at}` : ""}
                            {provider.forecast?.[0]
                              ? ` · BMKG ${provider.forecast[0].condition || "forecast"} at ${provider.forecast[0].valid_at_local || "unknown time"}`
                              : ""}
                          </div>
                        ))}
                      </div>
                    )}
                    {stop.hourly.length > 0 && (
                      <div className="mt-3 grid grid-cols-6 gap-1 text-center">
                        {stop.hourly.map((slot) => (
                          <div
                            key={slot.hour}
                            className="rounded border border-[var(--border-subtle)] bg-[var(--surface-1)] px-1 py-1"
                          >
                            <div className="font-mono-tabular text-[10px] text-[var(--text-muted)]">
                              {slot.hour}
                            </div>
                            <div
                              className={cn(
                                "mt-0.5 font-mono-tabular text-[11px] font-medium",
                                slot.rain_prob === null
                                  ? "text-[var(--text-muted)]"
                                  : slot.rain_prob >= 70
                                  ? "text-[#f87171]"
                                  : slot.rain_prob >= 40
                                    ? "text-[#facc15]"
                                    : "text-[var(--accent-soft)]",
                              )}
                            >
                              {slot.rain_prob === null ? "—" : `${slot.rain_prob}%`}
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            ) : (
              <EmptyState
                compact
                icon={<CloudRain className="size-4" />}
                title="Commute weather standby"
                description="Uses cached Open-Meteo model data and BMKG forecasts across Pekayon, Simpangan, and Waluya."
                action={{ label: "Probe Corridor Now", onClick: () => void loadCommute(true) }}
              />
            )}
            {commute?.campus_weather && (
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/50 px-3 py-2 text-[10px] text-[var(--text-muted)]">
                <span className="font-medium text-[var(--text-secondary)]">UNDIRA campus weather · separate from corridor risk</span>
                <span>
                  {commute.campus_weather.temperature_c === null
                    ? "—"
                    : `${commute.campus_weather.temperature_c.toFixed(1)}°C`}
                  {commute.campus_weather.rain_mm === null ? " · rain —" : ` · rain ${commute.campus_weather.rain_mm} mm`}
                </span>
                <span>
                  {commute.campus_weather.provider || "Provider unavailable"}
                  {commute.campus_weather.freshness ? ` · ${commute.campus_weather.freshness}` : ""}
                  {commute.campus_weather.retrieved_at ? ` · retrieved ${commute.campus_weather.retrieved_at}` : ""}
                </span>
              </div>
            )}
          </div>
        )}

        {activeTab === "calendar" && (
          <React.Suspense fallback={<div className="flex min-h-64 items-center justify-center text-xs text-[var(--text-muted)]">Loading calendar tools…</div>}>
            <AdvancedCalendarView onAuthRequired={onAuthRequired} />
          </React.Suspense>
        )}

        {/* ── TAB 2: KULON DRAFTS & UNDIRA STUDIO ──────────────────────── */}
        {activeTab === "kulon" && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-xs text-[var(--text-secondary)]">
                <span>
                  {kulon?.upcoming_classes.length ?? 0} scheduled classes ·{" "}
                  {kulon?.drafts.length ?? 0} Kulon drafts
                </span>
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => handleOpenDraftEditor()}
                  className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--accent-signal)]/40 bg-[var(--accent-muted)] px-2.5 text-xs font-medium text-[var(--accent-soft)] hover:bg-[var(--accent-signal)]/25"
                >
                  <Plus className="size-3" />
                  <span>New Draft</span>
                </button>
                <button
                  type="button"
                  onClick={() => void loadKulon()}
                  disabled={kulonLoading}
                  className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2.5 text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                >
                  <RefreshCw className={kulonLoading ? "size-3 animate-spin" : "size-3"} />
                  <span>Refresh</span>
                </button>
              </div>
            </div>

            {/* Upcoming Class Countdown Cards */}
            {kulon && kulon.upcoming_classes.length > 0 && (
              <div className="grid grid-cols-1 gap-2.5 md:grid-cols-3">
                {kulon.upcoming_classes.slice(0, 3).map((cls) => (
                  <div
                    key={cls.id}
                    className="flex flex-col justify-between gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/50 p-3"
                  >
                    <div>
                      <div className="flex items-center justify-between gap-2">
                        <Badge variant={cls.is_live_now ? "success" : "accent"}>
                          {formatCountdown(cls.minutes_until)}
                        </Badge>
                        <span className="font-mono-tabular text-[11px] text-[var(--text-muted)]">
                          {cls.day} · {cls.time_window}
                        </span>
                      </div>
                      <p className="mt-1.5 text-xs font-medium text-[var(--text-primary)]">
                        {cls.course}
                      </p>
                      {cls.lecturer && (
                        <p className="mt-0.5 truncate text-[11px] text-[var(--text-muted)]">
                          {cls.lecturer}
                        </p>
                      )}
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5 pt-1">
                      {cls.meet_url && (
                        <a
                          href={cls.meet_url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex min-h-7 items-center gap-1 rounded border border-[var(--status-success)]/35 bg-[var(--status-success-bg)] px-2 text-[11px] font-medium text-[#86efac] hover:brightness-110"
                        >
                          <Video className="size-3" />
                          <span>Meet</span>
                        </a>
                      )}
                      {cls.portal_url && (
                        <a
                          href={cls.portal_url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex min-h-7 items-center gap-1 rounded border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                        >
                          <ExternalLink className="size-3" />
                          <span>Kulon</span>
                        </a>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}

            {/* Draft Editor Modal-less Inline Panel */}
            {draftEditorOpen && (
              <form
                onSubmit={handleSaveKulonDraft}
                className="space-y-2.5 rounded-lg border border-[var(--accent-signal)]/40 bg-[var(--bg-base)] p-3.5"
              >
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium text-[var(--text-primary)]">
                    {selectedDraft
                      ? `Editing ${selectedDraft.filename}`
                      : "Create New Kulon Draft"}
                  </span>
                  <button
                    type="button"
                    onClick={() => setDraftEditorOpen(false)}
                    className="text-xs text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                  >
                    Cancel
                  </button>
                </div>
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                  <input
                    type="text"
                    value={draftCourse}
                    onChange={(e) => setDraftCourse(e.target.value)}
                    placeholder="Course name (e.g. Keamanan Sistem Informasi)"
                    className="h-8 rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] px-2.5 text-xs text-[var(--text-primary)]"
                  />
                  <input
                    type="text"
                    value={draftTitle}
                    onChange={(e) => setDraftTitle(e.target.value)}
                    placeholder="Forum / assignment title"
                    required
                    className="h-8 rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] px-2.5 text-xs text-[var(--text-primary)]"
                  />
                </div>
                <textarea
                  rows={6}
                  value={draftMessage}
                  onChange={(e) => setDraftMessage(e.target.value)}
                  placeholder="Write or refine your Kulon forum response / assignment draft..."
                  required
                  className="w-full rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] p-2.5 text-xs leading-relaxed text-[var(--text-primary)]"
                />
                <div className="flex flex-wrap justify-end gap-2">
                  <button
                    type="button"
                    onClick={() => void handleAutoDraftKulon()}
                    disabled={draftAutoBusy || draftSaving}
                    className="inline-flex h-8 items-center gap-1.5 rounded-md border border-[var(--accent-signal)]/40 bg-[var(--accent-muted)] px-3 text-xs font-medium text-[var(--accent-soft)] hover:brightness-110 disabled:opacity-50"
                  >
                    <Sparkles className="size-3.5" />
                    <span>{draftAutoBusy ? "Drafting with Second Brain..." : "Auto-Draft AI"}</span>
                  </button>
                  <button
                    type="submit"
                    disabled={draftSaving}
                    className="inline-flex h-8 items-center gap-1.5 rounded-md bg-[var(--accent-signal)] px-3 text-xs font-medium text-white hover:brightness-110 disabled:opacity-50"
                  >
                    <Save className="size-3.5" />
                    <span>{draftSaving ? "Saving..." : "Save to kulon_drafts/"}</span>
                  </button>
                </div>
              </form>
            )}

            {/* Kulon Drafts List */}
            {kulon && kulon.drafts.length > 0 ? (
              <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2">
                {kulon.drafts.map((draft) => (
                  <div
                    key={draft.filename}
                    className="flex flex-col justify-between gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/50 p-3"
                  >
                    <div className="space-y-1">
                      <div className="flex items-center justify-between gap-2">
                        <Badge variant="neutral">{draft.course}</Badge>
                        <span className="font-mono-tabular text-[10px] text-[var(--text-muted)]">
                          {draft.updated_at}
                        </span>
                      </div>
                      <p className="text-xs font-medium text-[var(--text-primary)]">
                        {draft.title}
                      </p>
                      {draft.prompt && (
                        <p className="line-clamp-2 text-[11px] text-[var(--accent-soft)]">
                          {draft.prompt}
                        </p>
                      )}
                      <p className="line-clamp-3 whitespace-pre-line text-[11px] text-[var(--text-secondary)]">
                        {draft.message}
                      </p>
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-1.5 border-t border-[var(--border-subtle)] pt-2">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => void handleCopy(draft.filename, draft.message)}
                          className="inline-flex min-h-7 items-center gap-1 rounded border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                        >
                          {copiedId === draft.filename ? (
                            <Check className="size-3 text-[var(--status-success)]" />
                          ) : (
                            <Copy className="size-3" />
                          )}
                          <span>{copiedId === draft.filename ? "Copied" : "Copy"}</span>
                        </button>
                        <button
                          type="button"
                          onClick={() => handleOpenDraftEditor(draft)}
                          className="inline-flex min-h-7 items-center gap-1 rounded border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                        >
                          <FileText className="size-3" />
                          <span>Edit</span>
                        </button>
                        {onAskFriday && (
                          <button
                            type="button"
                            onClick={() =>
                              onAskFriday(
                                `Bantu perbaiki dan tajamkan draft Kulon UNDIRA ini menggunakan catatan Second Brain-ku bila relevan.\n\nMata Kuliah: ${draft.course}\nDosen: ${draft.lecturer || "-"}\nTopik/Prompt: ${draft.prompt || draft.title}\n\nDraft saat ini:\n${draft.message.slice(0, 1500)}`,
                              )
                            }
                            className="inline-flex min-h-7 items-center gap-1 rounded border border-[var(--accent-signal)]/40 bg-[var(--accent-muted)] px-2 text-[11px] font-medium text-[var(--accent-soft)] hover:bg-[var(--accent-signal)]/25"
                          >
                            <Sparkles className="size-3" />
                            <span>Draft with Friday</span>
                          </button>
                        )}
                      </div>
                      <button
                        type="button"
                        aria-label={`Delete draft ${draft.filename}`}
                        onClick={() => void handleDeleteKulonDraft(draft.filename)}
                        className="inline-flex size-6 items-center justify-center rounded text-[var(--text-muted)] hover:bg-[var(--status-danger-bg)] hover:text-[#fca5a5]"
                      >
                        <Trash2 className="size-3" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <EmptyState
                compact
                icon={<GraduationCap className="size-4" />}
                title="No Kulon drafts found"
                description="Your UNDIRA kulon_drafts/ files and undira_schedule.ics classes appear here."
                action={{ label: "Create First Draft", onClick: () => handleOpenDraftEditor() }}
              />
            )}
          </div>
        )}

        {/* ── TAB 3: CROSS-DEVICE QUICK DROP & CLIPBOARD ───────────────── */}
        {activeTab === "drops" && (
          <div className="space-y-3">
            <form onSubmit={handleCreateDrop} className="space-y-2">
              <div className="flex flex-wrap gap-2">
                <input
                  type="text"
                  value={dropTitle}
                  onChange={(e) => setDropTitle(e.target.value)}
                  placeholder="Optional title..."
                  className="h-8 w-full rounded-md border border-[var(--border-default)] bg-[var(--bg-base)] px-2.5 text-xs text-[var(--text-primary)] sm:w-48"
                />
                <input
                  type="text"
                  value={dropText}
                  onChange={(e) => setDropText(e.target.value)}
                  placeholder="Drop a link, snippet, or quick note across phone ↔ laptop..."
                  className="h-8 min-w-0 flex-1 rounded-md border border-[var(--border-default)] bg-[var(--bg-base)] px-2.5 text-xs text-[var(--text-primary)]"
                />
                <input
                  ref={dropFileRef}
                  type="file"
                  className="hidden"
                  onChange={(e) => void handleDropFileUpload(e.target.files?.[0])}
                />
                <button
                  type="button"
                  onClick={() => dropFileRef.current?.click()}
                  disabled={dropBusy}
                  className="inline-flex h-8 items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2.5 text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                >
                  <Paperclip className="size-3.5" />
                  <span>File</span>
                </button>
                <button
                  type="submit"
                  disabled={dropBusy || !dropText.trim()}
                  className="inline-flex h-8 items-center gap-1 rounded-md bg-[var(--accent-signal)] px-3 text-xs font-medium text-white hover:brightness-110 disabled:opacity-40"
                >
                  <Plus className="size-3.5" />
                  <span>Drop</span>
                </button>
              </div>
              <div className="flex items-center justify-between text-[11px] text-[var(--text-muted)]">
                <label className="inline-flex cursor-pointer items-center gap-1.5">
                  <input
                    type="checkbox"
                    checked={dropPinToBrain}
                    onChange={(e) => setDropPinToBrain(e.target.checked)}
                    className="rounded border-[var(--border-default)]"
                  />
                  <span>Also index into Second Brain FTS5</span>
                </label>
                {dropsOffline && <Badge variant="warning">Offline Local Cache</Badge>}
              </div>
            </form>

            {drops.length === 0 ? (
              <EmptyState
                compact
                icon={<Clipboard className="size-4" />}
                title="Quick Drop is empty"
                description="Paste any URL, command, or upload an image/PDF from your phone to grab it instantly on Fedora or PC."
              />
            ) : (
              <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2">
                {drops.map((drop) => (
                  <div
                    key={drop.id}
                    className="flex flex-col justify-between gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/50 p-3"
                  >
                    <div className="space-y-1">
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5">
                          <Badge variant="neutral">{drop.kind}</Badge>
                          <span className="text-[10px] text-[var(--text-muted)]">
                            via {drop.source_device}
                          </span>
                        </div>
                        <span className="font-mono-tabular text-[10px] text-[var(--text-muted)]">
                          {drop.created_at}
                        </span>
                      </div>
                      <p className="truncate text-xs font-medium text-[var(--text-primary)]">
                        {drop.title}
                      </p>
                      {drop.preview_data_url && (
                        <img
                          src={drop.preview_data_url}
                          alt={drop.title}
                          className="max-h-28 rounded border border-[var(--border-subtle)] object-cover"
                        />
                      )}
                      <p className="line-clamp-3 break-all font-mono text-[11px] text-[var(--text-secondary)]">
                        {drop.content}
                      </p>
                    </div>
                    <div className="flex flex-wrap items-center justify-between gap-1.5 border-t border-[var(--border-subtle)] pt-2">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => void handleCopy(drop.id, drop.content)}
                          className="inline-flex min-h-7 items-center gap-1 rounded border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                        >
                          {copiedId === drop.id ? (
                            <Check className="size-3 text-[var(--status-success)]" />
                          ) : (
                            <Copy className="size-3" />
                          )}
                          <span>{copiedId === drop.id ? "Copied" : "Copy"}</span>
                        </button>
                        {drop.kind === "link" && /^https?:\/\//i.test(drop.content) && (
                          <a
                            href={drop.content}
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex min-h-7 items-center gap-1 rounded border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 text-[11px] text-[var(--accent-soft)] hover:underline"
                          >
                            <ExternalLink className="size-3" />
                            <span>Open</span>
                          </a>
                        )}
                        {!drop.pinned_to_brain ? (
                          <button
                            type="button"
                            onClick={() => void handlePinDrop(drop.id)}
                            className="inline-flex min-h-7 items-center gap-1 rounded border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                          >
                            <Brain className="size-3" />
                            <span>To Brain</span>
                          </button>
                        ) : (
                          <Badge variant="success">In Brain</Badge>
                        )}
                        {onAskFriday && (
                          <button
                            type="button"
                            onClick={() =>
                              onAskFriday(
                                `Analyze this item from my Quick Drop (${drop.title}):\n\n${drop.content}`,
                              )
                            }
                            className="inline-flex min-h-7 items-center gap-1 rounded border border-[var(--accent-signal)]/40 bg-[var(--accent-muted)] px-2 text-[11px] text-[var(--accent-soft)]"
                          >
                            <Sparkles className="size-3" />
                            <span>Ask Friday</span>
                          </button>
                        )}
                      </div>
                      <button
                        type="button"
                        aria-label={`Delete drop ${drop.title}`}
                        onClick={() => void handleDeleteDrop(drop.id)}
                        className="inline-flex size-6 items-center justify-center rounded text-[var(--text-muted)] hover:bg-[var(--status-danger-bg)] hover:text-[#fca5a5]"
                      >
                        <Trash2 className="size-3" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {/* ── TAB 4: TELEGRAM TWO-WAY SYNC ─────────────────────────────── */}
        {activeTab === "telegram" && (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 px-3.5 py-2.5">
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <Badge variant={tgStatus?.outbound_ready ? "success" : "warning"}>
                  {tgStatus?.outbound_ready
                    ? `Outbound Ready (${tgStatus.chat_id_masked})`
                    : "Outbound Standby (Alerts Fallback)"}
                </Badge>
                <Badge variant="neutral">
                  Inbound: {tgStatus?.inbound_mode || "openclaw_mirror"}
                </Badge>
                <span className="font-mono-tabular text-[11px] text-[var(--text-muted)]">
                  {tgStatus?.synced_inbound_count ?? 0} synced to Second Brain
                </span>
              </div>
              <button
                type="button"
                onClick={() => void handleSyncTelegramInbound()}
                disabled={tgBusy === "inbound"}
                className="inline-flex h-7 items-center gap-1.5 rounded-md border border-[var(--accent-signal)]/40 bg-[var(--accent-muted)] px-2.5 text-xs font-medium text-[var(--accent-soft)] hover:bg-[var(--accent-signal)]/25 disabled:opacity-50"
              >
                <RefreshCw className={tgBusy === "inbound" ? "size-3 animate-spin" : "size-3"} />
                <span>Sync Inbox → Brain</span>
              </button>
            </div>

            <div className="flex flex-wrap gap-2">
              {(
                [
                  { id: "morning_brief", label: "Push Morning Brief" },
                  { id: "bom", label: "Push BOM Prices" },
                  { id: "kulon", label: "Push Kulon Deadlines" },
                ] as const
              ).map((btn) => (
                <button
                  key={btn.id}
                  type="button"
                  onClick={() => void handleSendTelegram(btn.id)}
                  disabled={tgBusy !== null}
                  className="inline-flex h-8 items-center gap-1.5 rounded-md border border-[var(--border-default)] bg-[var(--surface-2)] px-3 text-xs font-medium text-[var(--text-primary)] hover:border-[var(--border-strong)] disabled:opacity-45"
                >
                  <Send className="size-3 text-[var(--accent-soft)]" />
                  <span>{tgBusy === btn.id ? "Sending..." : btn.label}</span>
                </button>
              ))}
            </div>

            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (tgCustomText.trim()) void handleSendTelegram("custom");
              }}
              className="flex gap-2"
            >
              <input
                type="text"
                value={tgCustomText}
                onChange={(e) => setTgCustomText(e.target.value)}
                placeholder="Send a quick note or reminder to your Telegram chat..."
                className="h-8 min-w-0 flex-1 rounded-md border border-[var(--border-default)] bg-[var(--bg-base)] px-2.5 text-xs text-[var(--text-primary)]"
              />
              <button
                type="submit"
                disabled={tgBusy !== null || !tgCustomText.trim()}
                className="inline-flex h-8 items-center gap-1 rounded-md bg-[var(--accent-signal)] px-3 text-xs font-medium text-white disabled:opacity-40"
              >
                <Send className="size-3" />
                <span>Send</span>
              </button>
            </form>

            {tgNotice && (
              <div className="rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-3 py-2 text-xs text-[var(--text-secondary)]">
                {tgNotice}
              </div>
            )}

            {tgStatus && tgStatus.events.length > 0 && (
              <ul className="max-h-44 divide-y divide-[var(--border-subtle)] overflow-y-auto rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/40 text-xs">
                {tgStatus.events.map((ev) => (
                  <li
                    key={ev.id}
                    className="flex items-center justify-between gap-2 px-3 py-2"
                  >
                    <div className="flex min-w-0 items-center gap-2">
                      <Badge variant={ev.ok ? "success" : "warning"}>
                        {ev.direction} · {ev.kind}
                      </Badge>
                      <span className="truncate text-[var(--text-secondary)]">
                        {ev.summary}
                      </span>
                    </div>
                    <span className="shrink-0 font-mono-tabular text-[10px] text-[var(--text-muted)]">
                      {ev.created_at}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}

        {/* ── TAB 5: SELF-LEARNING LAB (5 METACOGNITIVE LOOPS) ─────────── */}
        {activeTab === "learning" && (
          <SelfLearningPanel
            onAuthRequired={onAuthRequired}
            onRefreshAll={onRefreshAll}
          />
        )}

        {/* ── TAB 6: AUTOMATIONS STUDIO & LIVE SERVICE LOGS ────────────── */}
        {activeTab === "automations" && (
          <div className="space-y-4">
            <div className="inline-flex rounded-md border border-[var(--border-subtle)] bg-[var(--surface-1)] p-0.5" role="group" aria-label="Automation workspace">
              <button
                type="button"
                aria-pressed={automationView === "activity"}
                onClick={() => setAutomationView("activity")}
                className={cn(
                  "min-h-9 rounded px-3 text-xs transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent-soft)]",
                  automationView === "activity"
                    ? "bg-[var(--surface-3)] text-[var(--text-primary)]"
                    : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                )}
              >
                Live activity
              </button>
              <button
                type="button"
                aria-pressed={automationView === "schedules"}
                onClick={() => setAutomationView("schedules")}
                className={cn(
                  "min-h-9 rounded px-3 text-xs transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent-soft)]",
                  automationView === "schedules"
                    ? "bg-[var(--surface-3)] text-[var(--text-primary)]"
                    : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                )}
              >
                Schedules &amp; logs
              </button>
            </div>

            {automationView === "activity" ? (
              <WorkerActivityPanel
                onAuthRequired={onAuthRequired}
                onRunAutomation={(jobId) => void handleRunAutomation(jobId)}
                runningJobId={runningJobId}
              />
            ) : (
            <div className="space-y-4">
            {/* Service Health Strip */}
            <div className="flex flex-wrap items-center gap-1.5">
              {(automations?.services ?? []).map((svc) => (
                <Badge
                  key={svc.id}
                  variant={svc.state === "active" ? "success" : "neutral"}
                >
                  {svc.label}: {svc.state}
                </Badge>
              ))}
            </div>

            {backupNotice && (
              <div className="rounded-md border border-[var(--status-success)]/30 bg-[var(--status-success-bg)] px-3 py-1.5 font-mono text-[11px] text-[#86efac]">
                {backupNotice}
              </div>
            )}

            {/* Scheduled Jobs Grid */}
            <div className="grid grid-cols-1 gap-2 md:grid-cols-2 lg:grid-cols-3">
              {(automations?.jobs ?? []).map((job) => (
                <div
                  key={job.id}
                  className="flex flex-col justify-between gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/50 p-3"
                >
                  <div>
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-medium text-[var(--text-primary)]">
                        {job.label}
                      </span>
                      <Badge variant={job.enabled ? "success" : "neutral"}>
                        {job.enabled ? "On" : "Standby"}
                      </Badge>
                    </div>
                    <p className="mt-0.5 font-mono text-[10px] text-[var(--text-muted)]">
                      {job.schedule}
                    </p>
                    {job.last_run && (
                      <p className="mt-1 truncate text-[11px] text-[var(--text-secondary)]">
                        Last: {job.last_run.summary} ({job.last_run.ran_at})
                      </p>
                    )}
                  </div>
                  {job.run_available === false ? (
                    <span className="w-fit text-[11px] text-[var(--text-muted)]">Managed by the AOI background cycle</span>
                  ) : (
                    <button
                      type="button"
                      onClick={() => void handleRunAutomation(job.id)}
                      disabled={runningJobId !== null}
                      className="inline-flex h-7 w-fit items-center gap-1 rounded border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2.5 text-[11px] font-medium text-[var(--text-secondary)] hover:border-[var(--border-default)] hover:text-[var(--text-primary)] disabled:opacity-45"
                    >
                      <Play className="size-3 text-[var(--accent-soft)]" />
                      <span>{runningJobId === job.id ? "Running..." : "Run Now"}</span>
                    </button>
                  )}
                </div>
              ))}
            </div>

            {/* Allowlisted Read-Only Live Service Log Viewer */}
            <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-3">
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  <Terminal className="size-3.5 text-[var(--accent-soft)]" />
                  <span className="text-xs font-medium text-[var(--text-primary)]">
                    Live Service Logs
                  </span>
                  {(["aoi", "openclaw", "caddy", "aoi-tunnel", "undira-reminder"] as const).map(
                    (svc) => (
                      <button
                        key={svc}
                        type="button"
                        onClick={() => {
                          setSelectedLogService(svc);
                          void loadLogs(svc);
                        }}
                        className={cn(
                          "rounded px-2 py-0.5 font-mono text-[11px] transition-colors",
                          selectedLogService === svc
                            ? "bg-[var(--surface-2)] text-[var(--text-primary)]"
                            : "text-[var(--text-muted)] hover:text-[var(--text-secondary)]",
                        )}
                      >
                        {svc}
                      </button>
                    ),
                  )}
                </div>
                <div className="flex items-center gap-1.5">
                  <input
                    type="text"
                    value={logFilter}
                    onChange={(e) => setLogFilter(e.target.value)}
                    placeholder="Filter logs..."
                    className="h-7 w-32 rounded border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 text-[11px] text-[var(--text-primary)]"
                  />
                  <button
                    type="button"
                    onClick={() => void loadLogs(selectedLogService)}
                    disabled={logLoading}
                    className="inline-flex h-7 items-center gap-1 rounded border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                  >
                    <RefreshCw className={logLoading ? "size-3 animate-spin" : "size-3"} />
                    <span>Tail</span>
                  </button>
                </div>
              </div>
              <pre className="max-h-56 overflow-auto rounded border border-[var(--border-subtle)] bg-[#060608] p-2.5 font-mono text-[11px] leading-relaxed text-[var(--text-secondary)]">
                {filteredLogs.length > 0
                  ? filteredLogs.join("\n")
                  : "No matching log lines."}
              </pre>
            </div>
            </div>
            )}
          </div>
        )}

        {/* ── TAB: PROACTIVE HUB ───────────────────────────────────────── */}
        {activeTab === "proactive" && (
          <ProactiveHubTab onAuthRequired={onAuthRequired} onOpenCalendar={() => setActiveTab("calendar")} />
        )}
      </div>
    </section>
  );
}

export default OpsStudioPanel;
