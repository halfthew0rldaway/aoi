import * as React from "react";
import {
  Activity,
  ArrowDown,
  ArrowUp,
  Bell,
  Bot,
  Check,
  Cpu,
  Info,
  Palette,
  Plus,
  RefreshCw,
  Search,
  Settings,
  Shield,
  SlidersHorizontal,
  Trash2,
  X,
} from "lucide-react";
import { ActivitySettingsPane, type ActivitySubTab } from "../components/ActivitySettingsPane";
import { MascotSettingsPane, type MascotSubTab } from "../components/MascotSettingsPane";
import { SettingsHeader, SubTabs } from "../components/settings/SettingsUI";
import {
  getCategoryLabel,
  getSubTabLabel,
  resolveSettingsTarget,
  searchSettings,
  SETTINGS_CATEGORIES,
  type PrimaryCategoryId,
  type SettingSearchEntry,
} from "../lib/settingsNav";
import { listAudioInputDevices, type MicDeviceInfo } from "../lib/audioPipeline";
import { voiceClockStore, type SixClockAggregateStats } from "../lib/voiceClock";
import {
  formatCategoryLabel,
  formatConfidenceLabel,
  formatOverrideCountdown,
  loadFocusHistory,
  MODE_THEMES,
} from "../lib/adaptiveContext";
import { desktopBridge } from "../lib/bridge";
import { normalizeWeatherLocations, safeWeatherQueryLabel, setPrimaryWeatherLocation } from "../lib/weatherLocations";
import { soundManager, type SoundEventId } from "../lib/sfx";
import type {
  AdaptiveMode,
  AnimationIntensity,
  AppRegistryEntry,
  DesktopSettings,
  GpuResourceStatus,
  MiniAppId,
  MonitorInfo,
  NotchAccentPreset,
  OverlayPolicyState,
  RegistryStatus,
  SttHealthStatus,
  VpsHealthPing,
} from "../types";

export interface SettingsSurfaceProps {
  settings: DesktopSettings;
  onUpdateSettings: (next: DesktopSettings) => void;
  canonicalOverlay?: OverlayPolicyState | null;
}

type SettingsSectionId =
  | "general"
  | "display"
  | "pages"
  | "appearance"
  | "mascot"
  | "sound"
  | "voice"
  | "gamemode"
  | "activity"
  | "resources"
  | "music"
  | "notifications"
  | "widgets"
  | "aoi"
  | "todo"
  | "pomodoro"
  | "water"
  | "prayer"
  | "shelf"
  | "apps"
  | "hud"
  | "about";

const CATEGORY_ICONS: Record<PrimaryCategoryId, React.ComponentType<{ size?: number }>> = {
  general: Settings,
  appearance: Palette,
  modes: SlidersHorizontal,
  activity: Activity,
  mascot: Bot,
  notifications: Bell,
  system: Cpu,
  privacy: Shield,
  about: Info,
};

const ALL_NOTCH_PAGES: Array<{ id: MiniAppId; label: string; desc: string }> = [
  { id: "media", label: "Music", desc: "Now playing & LRCLIB synced lyrics" },
  { id: "controls", label: "Quick Controls", desc: "Native Volume, Brightness, Wi-Fi, Bluetooth & Power" },
  { id: "launcher", label: "Quick Launcher", desc: "Instant Windows app search, icons & launch-or-focus" },
  { id: "activity", label: "Activity", desc: "Resolved active app, live timer & daily usage summary" },
  { id: "weather", label: "Widgets", desc: "This week, AOI Calendar & Weather" },
  { id: "todo", label: "To-do", desc: "Tasks synced with AOI PocketDock" },
  { id: "notifications", label: "Notifications", desc: "Unified Friday, Todo, Water, Prayer & Media alerts" },
  { id: "device", label: "This PC", desc: "CPU, RAM, GPU, all disks & live net speed" },
  { id: "focus", label: "Pomodoro", desc: "Focus timer & break cycles" },
  { id: "water", label: "Water", desc: "Daily hydration tracker" },
  { id: "prayer", label: "Prayer", desc: "Indonesian prayer schedule & countdown" },
  { id: "shelf", label: "Shelf", desc: "Clipboard history & AOI Beam dropzone" },
];

const WIDGET_CHOICES = [
  { id: "week", label: "This week", sub: "Calendar & AOI events" },
  { id: "weather", label: "Weather", sub: "Live AOI forecast" },
  { id: "prayer", label: "Next prayer", sub: "Countdown in WIB" },
  { id: "water", label: "Water", sub: "Daily intake progress" },
  { id: "focus", label: "Focus today", sub: "Pomodoro sessions" },
  { id: "battery", label: "Battery", sub: "AC & power state" },
];

const PRAYER_CITIES = [
  "Bekasi",
  "Jakarta",
  "Bandung",
  "Surabaya",
  "Yogyakarta",
  "Semarang",
  "Batam",
  "Medan",
  "Makassar",
  "Denpasar",
];

function Toggle({
  checked,
  onChange,
  ariaLabel,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  ariaLabel: string;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={ariaLabel}
      className={`fd-sw-toggle ${checked ? "on" : ""}`}
      onClick={() => onChange(!checked)}
    >
      <span className="fd-sw-knob" />
    </button>
  );
}

function Segmented<T extends string | number>({
  options,
  value,
  onChange,
}: {
  options: Array<{ value: T; label: string }>;
  value: T;
  onChange: (next: T) => void;
}) {
  return (
    <div className="fd-sw-seg">
      {options.map((opt) => (
        <button
          key={String(opt.value)}
          type="button"
          className={`fd-sw-seg-btn ${value === opt.value ? "active" : ""}`}
          onClick={() => onChange(opt.value)}
        >
          {opt.label}
        </button>
      ))}
    </div>
  );
}

function Stepper({
  value,
  label,
  min,
  max,
  step,
  onChange,
}: {
  value: number;
  label: string;
  min: number;
  max: number;
  step: number;
  onChange: (next: number) => void;
}) {
  return (
    <div className="fd-sw-stepper">
      <button
        type="button"
        className="fd-sw-step-btn"
        disabled={value <= min}
        onClick={() => onChange(Math.max(min, value - step))}
      >
        −
      </button>
      <span className="fd-sw-step-val">{label}</span>
      <button
        type="button"
        className="fd-sw-step-btn"
        disabled={value >= max}
        onClick={() => onChange(Math.min(max, value + step))}
      >
        +
      </button>
    </div>
  );
}

export function SettingsSurface({ settings, onUpdateSettings, canonicalOverlay }: SettingsSurfaceProps) {
  const [category, setCategory] = React.useState<PrimaryCategoryId>("general");
  const [subTabByCat, setSubTabByCat] = React.useState<Record<PrimaryCategoryId, string>>({
    general: "startup",
    appearance: "notch",
    modes: "modes",
    activity: "overview",
    mascot: "style",
    notifications: "alerts",
    system: "voice",
    privacy: "privacy",
    about: "about",
  });
  const [searchQuery, setSearchQuery] = React.useState("");
  const [highlightId, setHighlightId] = React.useState<string | null>(null);

  const activeSubTab = subTabByCat[category];
  const section: SettingsSectionId =
    category === "general"
      ? (activeSubTab === "display" ? "display" : activeSubTab === "pages" ? "pages" : "general")
      : category === "appearance"
        ? (activeSubTab === "widgets" ? "widgets" : activeSubTab === "hud" ? "hud" : "appearance")
        : category === "modes"
          ? "gamemode"
          : category === "activity"
            ? "activity"
            : category === "mascot"
              ? "mascot"
              : category === "notifications"
                ? (activeSubTab === "todo"
                    ? "todo"
                    : activeSubTab === "pomodoro"
                      ? "pomodoro"
                      : activeSubTab === "water"
                        ? "water"
                        : activeSubTab === "prayer"
                          ? "prayer"
                          : "notifications")
                : category === "system"
                  ? (activeSubTab === "aoi"
                      ? "aoi"
                      : activeSubTab === "resources"
                        ? "resources"
                        : activeSubTab === "apps"
                          ? "apps"
                          : activeSubTab === "shelf"
                            ? "shelf"
                            : "voice")
                  : category === "privacy"
                    ? "activity"
                    : "about";

  const navigateTo = React.useCallback((nextCat: PrimaryCategoryId, nextSub?: string, highlight?: string) => {
    setCategory(nextCat);
    if (nextSub) {
      setSubTabByCat((prev) => ({ ...prev, [nextCat]: nextSub }));
    }
    if (highlight) {
      setHighlightId(highlight);
      window.setTimeout(() => setHighlightId((cur) => (cur === highlight ? null : cur)), 1600);
    }
  }, []);

  const searchMatches = React.useMemo(() => searchSettings(searchQuery), [searchQuery]);
  const handleSelectSearch = (entry: SettingSearchEntry) => {
    navigateTo(entry.category, entry.subTab, entry.id);
    setSearchQuery("");
  };

  const activeCategoryMeta = SETTINGS_CATEGORIES.find((c) => c.id === category) ?? SETTINGS_CATEGORIES[0];
  const [monitors, setMonitors] = React.useState<MonitorInfo[]>([]);
  const [vpsPing, setVpsPing] = React.useState<VpsHealthPing | null>(null);
  const [appCount, setAppCount] = React.useState<number | null>(null);
  const [widgetSlot, setWidgetSlot] = React.useState<"left" | "right">("left");
  const [savedFlash, setSavedFlash] = React.useState(false);
  const [regStatus, setRegStatus] = React.useState<RegistryStatus | null>(null);
  const [indexedApps, setIndexedApps] = React.useState<AppRegistryEntry[]>([]);
  const [appSearch, setAppSearch] = React.useState("");
  const [customAppName, setCustomAppName] = React.useState("");
  const [customAppPath, setCustomAppPath] = React.useState("");
  const [customAppAliases, setCustomAppAliases] = React.useState("");
  const [customDirInput, setCustomDirInput] = React.useState("");
  const [appMsg, setAppMsg] = React.useState<string | null>(null);
  const [micDevices, setMicDevices] = React.useState<MicDeviceInfo[]>([]);
  const [sttHealth, setSttHealth] = React.useState<SttHealthStatus | null>(null);
  const [daemonHealth, setDaemonHealth] = React.useState<{
    reachable: boolean;
    daemonVersion?: string;
    voiceProvider?: string;
    sttProvider?: string;
    ttsProvider?: string;
    geminiVoiceStatus?: string;
    deepgramConnected?: boolean;
    state: string;
    runtimeInitialized?: boolean;
    micConnected?: boolean;
    audioFramesArriving?: boolean;
    wakeModelInitialized?: boolean;
    wakeInferenceActive?: boolean;
    wakeDetectionOperational?: boolean;
    recoveryState?: string;
    targetSubsystem?: string | null;
    failureDiagnosis?: string;
    recoveryAttempts?: number;
    nextRetryInMs?: number | null;
    audioCondition?: string;
    captureThreadState?: string;
    inferenceThreadState?: string;
    deviceState?: string;
    frameSeq?: number;
    processedSeq?: number;
    inferenceSeq?: number;
    lastFrameAgeMs?: number | null;
    lastProcessedAgeMs?: number | null;
    lastInferenceAgeMs?: number | null;
    bufferOccupancy?: number;
    droppedFrames?: number;
    bufferOverruns?: number;
    processingLatencyMs?: number;
    preferredDeviceMissing?: boolean;
    policyReason?: string;
    micOpen: boolean;
    kwsReady: boolean;
    asrReady: boolean;
    ttsPrimary: string;
    wakeEnabled: boolean;
    micEnabled: boolean;
    deviceName?: string;
    sampleRate?: number;
    captureChannels?: number;
    activeChannels?: number[];
    rmsDb?: number;
    peakDb?: number;
    clippingCount?: number;
    fullDuplexMode?: string;
    lastFailureReason?: string | null;
  } | null>(null);
  const [daemonStatus, setDaemonStatus] = React.useState<{
    last_wake_event?: { phrase?: string; confidence?: number; detect_ms?: number; ts_ms?: number } | null;
    recovery_events?: Array<{ id: string; ts_ms: number; trigger: string; outcome: string; detail: string; recovery_ms?: number | null }>;
    noise_floor_db?: number;
    frames_received?: number;
    metrics?: { kws_frames_decoded?: number; kws_frames_skipped?: number; mic_reconnects?: number; wake_hits?: number };
  } | null>(null);
  const [wakeTestBusy, setWakeTestBusy] = React.useState(false);
  const [wakeTestResult, setWakeTestResult] = React.useState<{
    verdict: string;
    guidance: string;
    frames_observed: number;
    avg_rms_db: number;
    peak_db: number;
    wake_detected_during_test: boolean;
    duration_s: number;
  } | null>(null);
  const [clockStats, setClockStats] = React.useState<SixClockAggregateStats>(() => voiceClockStore.getStats());
  const [voiceDiag, setVoiceDiag] = React.useState<{
    voice_provider?: string;
    stt_provider?: string;
    tts_provider?: string;
    gemini_voice_status?: string;
    deepgram_voice?: string;
    deepgram_tts_model?: string;
    deepgram_stt_model?: string;
    deepgram_endpointing_ms?: number;
    deepgram_project_id?: string;
    active_resource_id?: string;
    active_resource_health?: string;
    last_success_at?: string | null;
    selection_policy?: string;
    requests_today_measured?: number;
    quota_errors_today_measured?: number;
    tokens_today_measured?: number;
    error_rate_pct?: number;
    active_synthesis_sessions?: number;
    max_concurrent_synthesis?: number;
    voice?: { model?: string; voice_id?: string; voice?: string; language?: string; provider?: string };
    resources?: Array<{
      resource_id: string;
      slot: string;
      project_id: string;
      key_fingerprint: string;
      health: string;
      enabled: boolean;
      requests_today_measured: number;
    }>;
    cache?: {
      hit_rate_pct?: number;
      hits_static?: number;
      hits_exact_turn?: number;
      hits_dynamic_audio?: number;
      hits_inflight_dedup?: number;
      disk_kb?: number;
      disk_cap_mb?: number;
      dynamic_text_cache?: { entries?: number; hits?: number; hit_rate_pct?: number };
    };
    metrics?: { last_ttfa_ms?: number | null; last_error?: string | null };
    recent_failures?: Array<{ failure_kind: string; status_code: number; model: string; timestamp: string }>;
    usage_ledger?: {
      date_wib?: string;
      daily?: {
        requests_total?: number;
        api_requests?: number;
        cache_hits?: number;
        cache_hit_rate_pct?: number;
        cancelled_requests?: number;
        input_tokens?: number;
        input_text_tokens?: number;
        output_audio_tokens?: number;
        billable_characters?: number;
        generated_audio_ms?: number;
        played_audio_ms?: number;
        discarded_audio_ms?: number;
        avg_spoken_duration_ms?: number | null;
        avg_generation_duration_ms?: number | null;
        avg_ttfa_ms?: number | null;
        estimated_cost_usd?: number | null;
        confirmed_cost_usd?: number | null;
        cost_note?: string;
      };
      daily_stt?: {
        sessions_total?: number;
        cancelled_sessions?: number;
        error_sessions?: number;
        connection_duration_ms?: number;
        audio_duration_ms?: number;
        avg_first_partial_ms?: number | null;
        avg_latency_ms?: number | null;
        estimated_cost_usd?: number | null;
        confirmed_cost_usd?: number | null;
        cost_note?: string;
      };
      by_model?: Array<{
        model_id: string;
        requests: number;
        api_requests: number;
        cache_hits: number;
        cancelled: number;
        input_tokens: number;
        output_audio_tokens: number;
      }>;
      by_project?: Array<{
        project_id: string;
        requests: number;
        api_requests: number;
        cache_hits: number;
        input_tokens: number;
        output_audio_tokens: number;
      }>;
      recent_requests?: Array<{
        id: number;
        request_id: string;
        model_id: string;
        voice_id: string;
        project_id?: string | null;
        input_token_count?: number | null;
        output_audio_token_count?: number | null;
        generated_audio_duration_ms: number;
        played_audio_duration_ms: number;
        discarded_audio_duration_ms: number;
        request_status: string;
        usage_source: string;
        cache_hit: boolean;
        cache_layer: string;
        cancel_reason?: string | null;
      }>;
    };
  } | null>(null);
  const [voiceDiagBusy, setVoiceDiagBusy] = React.useState(false);
  const [overlayState, setOverlayState] = React.useState<OverlayPolicyState | null>(null);
  const [gpuStatus, setGpuStatus] = React.useState<GpuResourceStatus | null>(null);

  React.useEffect(() => {
    if (canonicalOverlay) {
      setOverlayState(canonicalOverlay);
    }
  }, [canonicalOverlay]);

  const loadVoiceMeta = React.useCallback(() => {
    void listAudioInputDevices().then(setMicDevices).catch(() => {});
    void desktopBridge.voiceSttHealth().then(setSttHealth).catch(() => {});
    void desktopBridge.voiceDaemonHealth().then(setDaemonHealth).catch(() => {});
    void desktopBridge
      .voiceDaemonStatus()
      .then((s) => {
        if (s && s.ok) setDaemonStatus(s as typeof daemonStatus);
      })
      .catch(() => {});
    void desktopBridge
      .aoiGet<Record<string, unknown>>("/api/voice/diagnostics")
      .then((d) => {
        if (d && d.ok) setVoiceDiag(d as typeof voiceDiag);
      })
      .catch(() => {});
    setClockStats(voiceClockStore.getStats());
  }, []);

  const loadGpuStatus = React.useCallback(() => {
    void desktopBridge.getGpuResourceStatus().then(setGpuStatus).catch(() => {});
    void desktopBridge.voiceSttHealth().then(setSttHealth).catch(() => {});
  }, []);

  React.useEffect(() => {
    let unlisten = () => {};
    void desktopBridge
      .listen<string>("settings-navigate", (target) => {
        const resolved = resolveSettingsTarget(target);
        if (resolved) {
          navigateTo(resolved.category, resolved.subTab);
        }
      })
      .then((fn) => {
        unlisten = fn;
      });
    return () => unlisten();
  }, [navigateTo]);

  React.useEffect(() => {
    if (section === "voice") {
      loadVoiceMeta();
    } else if (section === "gamemode") {
      void desktopBridge.getOverlayState().then(setOverlayState).catch(() => {});
    } else if (section === "resources") {
      loadGpuStatus();
    }
  }, [section, loadVoiceMeta, loadGpuStatus]);

  const loadAppsRegistry = React.useCallback((query?: string) => {
    void desktopBridge.localGetRegistryStatus().then(setRegStatus).catch(() => {});
    void desktopBridge.localListApps(query).then(setIndexedApps).catch(() => {});
  }, []);

  React.useEffect(() => {
    if (section === "apps") {
      loadAppsRegistry(appSearch);
    }
  }, [section, appSearch, loadAppsRegistry]);
  const savedTimerRef = React.useRef<number | null>(null);

  const patch = React.useCallback(
    (partial: Partial<DesktopSettings>) => {
      onUpdateSettings({ ...settings, ...partial });
      setSavedFlash(true);
      if (savedTimerRef.current !== null) window.clearTimeout(savedTimerRef.current);
      savedTimerRef.current = window.setTimeout(() => setSavedFlash(false), 1200);
    },
    [settings, onUpdateSettings],
  );

  React.useEffect(() => {
    void desktopBridge.getMonitors().then(setMonitors);
    void desktopBridge.aoiPingVps().then(setVpsPing).catch(() => {});
  }, []);

  React.useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (searchQuery) {
          setSearchQuery("");
          return;
        }
        void desktopBridge.closeSettingsWindow();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [searchQuery]);

  const enabledPages: MiniAppId[] =
    settings.enabledPages && settings.enabledPages.length > 0
      ? settings.enabledPages
      : ALL_NOTCH_PAGES.map((p) => p.id);

  const togglePage = (id: MiniAppId) => {
    const exists = enabledPages.includes(id);
    if (exists && enabledPages.length <= 1) return; // keep at least 1 page
    const next = exists ? enabledPages.filter((p) => p !== id) : [...enabledPages, id];
    patch({ enabledPages: next });
  };

  const movePage = (id: MiniAppId, dir: -1 | 1) => {
    const idx = enabledPages.indexOf(id);
    if (idx < 0) return;
    const target = idx + dir;
    if (target < 0 || target >= enabledPages.length) return;
    const next = [...enabledPages];
    const [item] = next.splice(idx, 1);
    next.splice(target, 0, item);
    patch({ enabledPages: next });
  };

  const hiddenPages = ALL_NOTCH_PAGES.filter((p) => !enabledPages.includes(p.id));

  return (
    <div className="fd-sw-shell">
      {/* Compact responsive header (shown < 720px) */}
      <header className="fd-sw-mobile-bar">
        <select
          className="fd-sw-input"
          aria-label="Settings category"
          value={category}
          onChange={(e) => navigateTo(e.target.value as PrimaryCategoryId)}
        >
          {SETTINGS_CATEGORIES.map((cat) => (
            <option key={cat.id} value={cat.id}>{cat.label}</option>
          ))}
        </select>
        <div className="fd-sw-search-wrap" style={{ flex: 1 }}>
          <Search size={12} className="fd-sw-search-icon" />
          <input
            className="fd-sw-input fd-sw-search-input"
            placeholder="Search settings…"
            aria-label="Search settings"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
          />
          {searchQuery && (
            <button type="button" className="fd-sw-search-clear" aria-label="Clear search" onClick={() => setSearchQuery("")}>
              <X size={11} />
            </button>
          )}
          {searchQuery.trim() && (
            <div className="fd-sw-search-results" role="listbox" aria-label="Search results" style={{ left: 0, right: 0 }}>
              {searchMatches.length === 0 ? (
                <div className="fd-sw-search-empty">No matching settings</div>
              ) : (
                searchMatches.map((entry) => {
                  const sub = getSubTabLabel(entry.category, entry.subTab);
                  return (
                    <button
                      key={`mob-${entry.id}`}
                      type="button"
                      role="option"
                      className="fd-sw-search-hit"
                      onClick={() => handleSelectSearch(entry)}
                    >
                      <span className="fd-sw-search-hit-label">{entry.label}</span>
                      <span className="fd-sw-search-hit-meta">
                        {getCategoryLabel(entry.category)}
                        {sub ? ` · ${sub}` : ""}
                      </span>
                    </button>
                  );
                })
              )}
            </div>
          )}
        </div>
      </header>

      {/* Left Sidebar (calm monochrome icons aligned with redesigned Notch) */}
      <aside className="fd-sw-sidebar">
        <div
          className="fd-sw-dragbar"
          onPointerDown={() => void desktopBridge.startWindowDragging()}
        >
          <button
            type="button"
            className="fd-sw-close-dot"
            onPointerDown={(e) => e.stopPropagation()}
            onClick={() => void desktopBridge.closeSettingsWindow()}
            title="Close Settings"
            aria-label="Close Settings"
          />
          <span className="fd-sw-brand">Friday Settings</span>
        </div>

        <div className="fd-sw-sidebar-search">
          <div className="fd-sw-search-wrap">
            <Search size={12} className="fd-sw-search-icon" />
            <input
              className="fd-sw-input fd-sw-search-input"
              placeholder="Search settings…"
              aria-label="Search settings"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
            />
            {searchQuery && (
              <button type="button" className="fd-sw-search-clear" aria-label="Clear search" onClick={() => setSearchQuery("")}>
                <X size={11} />
              </button>
            )}
          </div>
          {searchQuery.trim() && (
            <div className="fd-sw-search-results" role="listbox" aria-label="Search results">
              {searchMatches.length === 0 ? (
                <div className="fd-sw-search-empty">No matching settings</div>
              ) : (
                searchMatches.map((entry) => {
                  const sub = getSubTabLabel(entry.category, entry.subTab);
                  return (
                    <button
                      key={entry.id}
                      type="button"
                      role="option"
                      className="fd-sw-search-hit"
                      onClick={() => handleSelectSearch(entry)}
                    >
                      <span className="fd-sw-search-hit-label">{entry.label}</span>
                      <span className="fd-sw-search-hit-meta">
                        {getCategoryLabel(entry.category)}
                        {sub ? ` · ${sub}` : ""}
                      </span>
                    </button>
                  );
                })
              )}
            </div>
          )}
        </div>

        <nav className="fd-sw-nav" aria-label="Settings categories">
          {SETTINGS_CATEGORIES.map((item) => {
            const Icon = CATEGORY_ICONS[item.id];
            const active = category === item.id;
            return (
              <React.Fragment key={item.id}>
                {item.dividerBefore && <div className="fd-sw-divider" />}
                <button
                  type="button"
                  aria-current={active ? "page" : undefined}
                  className={`fd-sw-nav-item ${active ? "active" : ""}`}
                  onClick={() => navigateTo(item.id)}
                >
                  <span className="fd-sw-nav-icon">
                    <Icon size={14} />
                  </span>
                  <span className="fd-sw-nav-label">{item.label}</span>
                </button>
              </React.Fragment>
            );
          })}
        </nav>
      </aside>

      {/* Right Content Pane */}
      <main className="fd-sw-content">
        <div
          className="fd-sw-content-drag"
          onPointerDown={() => void desktopBridge.startWindowDragging()}
        >
          <span className="fd-sw-breadcrumb">
            {activeCategoryMeta.label}
            {activeCategoryMeta.subTabs.length > 0 && (
              <> · {activeCategoryMeta.subTabs.find((s) => s.id === activeSubTab)?.label}</>
            )}
          </span>
          {savedFlash && <span className="fd-sw-saved-pill">Saved</span>}
        </div>

        {activeCategoryMeta.subTabs.length > 0 &&
          category !== "activity" &&
          category !== "mascot" && (
            <div style={{ maxWidth: 640, marginBottom: 12 }}>
              <SettingsHeader
                title={activeCategoryMeta.label}
                description={activeCategoryMeta.description}
              />
              <SubTabs
                ariaLabel={`${activeCategoryMeta.label} sections`}
                active={activeSubTab}
                onChange={(next) => navigateTo(category, next)}
                tabs={activeCategoryMeta.subTabs}
              />
            </div>
          )}

        <div
          key={`${category}:${activeSubTab}`}
          className={`fd-sw-pane-animate ${highlightId ? "fd-sw-highlight" : ""} ${
            activeCategoryMeta.subTabs.length > 0 && category !== "activity" && category !== "mascot"
              ? `fd-sw-pane-subtabbed ${
                  (category === "appearance" && activeSubTab === "hud") ||
                  (category === "system" && activeSubTab === "aoi")
                    ? "fd-sw-combined"
                    : ""
                }`
              : ""
          }`}
        >

        {section === "general" && (
          <div className="fd-sw-pane">
            <h1 className="fd-sw-title">General</h1>

            <div className="fd-sw-section-label">Startup</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Start with Windows</div>
                  <div className="fd-sw-row-sub">Launch Friday Desktop quietly in the top notch on sign-in</div>
                </div>
                <Toggle
                  checked={settings.startWithWindows}
                  onChange={(v) => patch({ startWithWindows: v })}
                  ariaLabel="Start with Windows"
                />
              </div>
            </div>

            <div className="fd-sw-section-label">Notch</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row fd-sw-row-col">
                <div>
                  <div className="fd-sw-row-title">Size</div>
                  <div className="fd-sw-row-sub">Scale the expanded notch comfortably for your monitor DPI</div>
                </div>
                <Segmented
                  value={settings.notchScale}
                  onChange={(v) => patch({ notchScale: v })}
                  options={[
                    { value: "auto", label: "Auto" },
                    { value: "100", label: "100%" },
                    { value: "115", label: "115%" },
                    { value: "130", label: "130%" },
                    { value: "150", label: "150%" },
                  ]}
                />
              </div>

              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Minimal notch</div>
                  <div className="fd-sw-row-sub">Quiet MacBook-style top lip when idle</div>
                </div>
                <Toggle
                  checked={settings.minimalNotch}
                  onChange={(v) => patch({ minimalNotch: v })}
                  ariaLabel="Minimal notch"
                />
              </div>

              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Smart live activity pill</div>
                  <div className="fd-sw-row-sub">Show a compact idle pill only when Pomodoro or Beam is active</div>
                </div>
                <Toggle
                  checked={settings.liveActivityPill}
                  onChange={(v) => patch({ liveActivityPill: v })}
                  ariaLabel="Smart live activity pill"
                />
              </div>

              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Global quick launcher (Alt + Space)</div>
                  <div className="fd-sw-row-sub">Open Ask Friday &amp; instant app launcher from anywhere on Windows</div>
                </div>
                <Toggle
                  checked={settings.globalHotkeyEnabled}
                  onChange={(v) => patch({ globalHotkeyEnabled: v })}
                  ariaLabel="Global quick launcher hotkey"
                />
              </div>

              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Quick Capture hotkey (Alt + Shift + C)</div>
                  <div className="fd-sw-row-sub">Open universal note/task/reminder capture from anywhere</div>
                </div>
                <Toggle
                  checked={settings.quickCaptureHotkeyEnabled !== false}
                  onChange={(v) => patch({ quickCaptureHotkeyEnabled: v })}
                  ariaLabel="Quick Capture hotkey"
                />
              </div>

              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Friday mascot</div>
                  <div className="fd-sw-row-sub">A little companion living in the notch (drag out to float)</div>
                </div>
                <Toggle
                  checked={settings.showMascotInNotch}
                  onChange={(v) => patch({ showMascotInNotch: v })}
                  ariaLabel="Friday mascot"
                />
              </div>

              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Date &amp; time</div>
                  <div className="fd-sw-row-sub">Clock and date beside the status ring in the expanded header</div>
                </div>
                <Toggle
                  checked={settings.showDateTime}
                  onChange={(v) => patch({ showDateTime: v })}
                  ariaLabel="Date and time"
                />
              </div>
            </div>

            <div className="fd-sw-section-label">Location</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Primary weather location</div>
                  <div className="fd-sw-row-sub">Default location used in the Weather panel (manage addresses inside Weather)</div>
                </div>
                <select
                  className="fd-sw-input"
                  style={{ width: 185 }}
                  value={normalizeWeatherLocations(settings.weatherLocations).find((l) => l.isPrimary)?.id ?? "home"}
                  onChange={(e) => {
                    const next = setPrimaryWeatherLocation(
                      normalizeWeatherLocations(settings.weatherLocations),
                      e.target.value,
                    );
                    const prim = next.find((l) => l.isPrimary) ?? next[0];
                    patch({
                      weatherLocations: next,
                      weatherLocation: safeWeatherQueryLabel(prim),
                    });
                  }}
                >
                  {normalizeWeatherLocations(settings.weatherLocations).map((loc) => (
                    <option key={loc.id} value={loc.id}>
                      {loc.label} · {loc.subtitle}
                    </option>
                  ))}
                </select>
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Remember last selected location</div>
                  <div className="fd-sw-row-sub">When off, reopening Weather always resets to your Primary location</div>
                </div>
                <input
                  type="checkbox"
                  checked={settings.weatherRememberLastSelection !== false}
                  onChange={(e) =>
                    patch({
                      weatherRememberLastSelection: e.target.checked,
                      weatherSelectedLocationId: e.target.checked ? settings.weatherSelectedLocationId ?? "" : "",
                    })
                  }
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Prayer city</div>
                  <div className="fd-sw-row-sub">Indonesian city used for daily prayer schedule</div>
                </div>
                <select
                  className="fd-sw-input"
                  style={{ width: 170 }}
                  value={settings.prayerCity}
                  onChange={(e) => patch({ prayerCity: e.target.value })}
                >
                  {PRAYER_CITIES.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="fd-sw-section-label">Sounds</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Reminder &amp; Friday SFX</div>
                  <div className="fd-sw-row-sub">Subtle robotic chimes for Pomodoro, To-do, Water &amp; mascot</div>
                </div>
                <Toggle
                  checked={settings.soundEnabled}
                  onChange={(v) => patch({ soundEnabled: v })}
                  ariaLabel="Reminder sounds"
                />
              </div>
            </div>

            <div className="fd-sw-section-label">Full screen</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Hide in full screen</div>
                  <div className="fd-sw-row-sub">Automatically step aside for games, videos and presentations</div>
                </div>
                <Toggle
                  checked={settings.hideInFullscreen}
                  onChange={(v) => patch({ hideInFullscreen: v })}
                  ariaLabel="Hide in full screen"
                />
              </div>
            </div>
          </div>
        )}

        {section === "display" && (
          <div className="fd-sw-pane">
            <h1 className="fd-sw-title">Display</h1>

            <div className="fd-sw-section-label">Ring next to the clock</div>
            <div className="fd-sw-card">
              <div className="fd-sw-choice-grid cols-4">
                {(
                  [
                    { id: "auto", label: "Auto", sub: "Battery / system" },
                    { id: "water", label: "Water", sub: "Today's water" },
                    { id: "todo", label: "To-do", sub: "Tasks done today" },
                    { id: "off", label: "Off", sub: "No ring" },
                  ] as const
                ).map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    className={`fd-sw-choice-card ${settings.ringMode === opt.id ? "selected" : ""}`}
                    onClick={() => patch({ ringMode: opt.id })}
                  >
                    <div className="fd-sw-mini-pill">
                      {opt.id !== "off" && (
                        <span
                          className={`fd-sw-mini-ring ${opt.id === "water" ? "blue" : "green"}`}
                        />
                      )}
                      <span>10:08</span>
                    </div>
                    <div className="fd-sw-choice-head">
                      <strong>{opt.label}</strong>
                      {settings.ringMode === opt.id && (
                        <span className="fd-sw-check-circle">
                          <Check size={10} />
                        </span>
                      )}
                    </div>
                    <span className="fd-sw-row-sub">{opt.sub}</span>
                  </button>
                ))}
              </div>
            </div>

            <div className="fd-sw-section-label">Notch screen</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row-title">Display</div>
              <div className="fd-sw-row-sub" style={{ marginBottom: 14 }}>
                Click a screen to move Friday Island there immediately
              </div>
              <div className="fd-sw-monitors">
                {(monitors.length > 0
                  ? monitors
                  : [{ index: 0, name: "Main Display", width: 1920, height: 1080, scaleFactor: 1, x: 0, y: 0 }]
                ).map((m) => {
                  const portrait = m.height > m.width;
                  const active = settings.monitorIndex === m.index;
                  return (
                    <button
                      key={m.index}
                      type="button"
                      className={`fd-sw-monitor-card ${portrait ? "portrait" : "landscape"} ${
                        active ? "active" : ""
                      }`}
                      onClick={() => patch({ monitorIndex: m.index })}
                    >
                      {active && <span className="fd-sw-monitor-notch" />}
                      <strong>{m.index + 1}</strong>
                      <span>
                        {m.width}×{m.height}
                        {m.index === 0 ? " · Main" : ""}
                      </span>
                    </button>
                  );
                })}
              </div>
            </div>
          </div>
        )}

        {section === "pages" && (
          <div className="fd-sw-pane">
            <h1 className="fd-sw-title">Pages</h1>
            <div className="fd-sw-row-sub" style={{ marginBottom: 12 }}>
              Your notch shows these pages in order. Use arrows to rearrange or toggle visibility.
            </div>

            <div className="fd-sw-section-label">IN YOUR NOTCH</div>
            <div className="fd-sw-card">
              {enabledPages.map((id, idx) => {
                const meta = ALL_NOTCH_PAGES.find((p) => p.id === id);
                if (!meta) return null;
                return (
                  <div key={id} className="fd-sw-row">
                    <div className="fd-sw-page-left">
                      <span className="fd-sw-page-num">{idx + 1}</span>
                      <div>
                        <div className="fd-sw-row-title">{meta.label}</div>
                        <div className="fd-sw-row-sub">{meta.desc}</div>
                      </div>
                    </div>
                    <div className="fd-sw-page-actions">
                      <button
                        type="button"
                        className="fd-sw-order-btn"
                        disabled={idx === 0}
                        onClick={() => movePage(id, -1)}
                        title="Move up"
                      >
                        <ArrowUp size={12} />
                      </button>
                      <button
                        type="button"
                        className="fd-sw-order-btn"
                        disabled={idx === enabledPages.length - 1}
                        onClick={() => movePage(id, 1)}
                        title="Move down"
                      >
                        <ArrowDown size={12} />
                      </button>
                      <Toggle
                        checked={true}
                        onChange={() => togglePage(id)}
                        ariaLabel={`Toggle ${meta.label}`}
                      />
                    </div>
                  </div>
                );
              })}
            </div>

            {hiddenPages.length > 0 && (
              <>
                <div className="fd-sw-section-label">HIDDEN</div>
                <div className="fd-sw-card">
                  {hiddenPages.map((meta) => (
                    <div key={meta.id} className="fd-sw-row">
                      <div>
                        <div className="fd-sw-row-title">{meta.label}</div>
                        <div className="fd-sw-row-sub">{meta.desc}</div>
                      </div>
                      <Toggle
                        checked={false}
                        onChange={() => togglePage(meta.id)}
                        ariaLabel={`Enable ${meta.label}`}
                      />
                    </div>
                  ))}
                </div>
              </>
            )}
          </div>
        )}

        {section === "appearance" && (
          <div className="fd-sw-pane">
            <h1 className="fd-sw-title">Appearance</h1>

            <div className="fd-sw-section-label">Notch style</div>
            <div className="fd-sw-card">
              <div className="fd-sw-choice-grid cols-2">
                {(
                  [
                    { id: "classic", label: "Classic", sub: "Joined flush to the top edge" },
                    { id: "floating", label: "Floating", sub: "Detached pill below the top edge" },
                  ] as const
                ).map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    className={`fd-sw-choice-card ${settings.notchStyle === opt.id ? "selected" : ""}`}
                    onClick={() => patch({ notchStyle: opt.id })}
                  >
                    <div className="fd-sw-choice-head">
                      <strong>{opt.label}</strong>
                      {settings.notchStyle === opt.id && (
                        <span className="fd-sw-check-circle">
                          <Check size={10} />
                        </span>
                      )}
                    </div>
                    <span className="fd-sw-row-sub">{opt.sub}</span>
                  </button>
                ))}
              </div>
              {settings.notchStyle === "floating" && (
                <div className="fd-sw-row" style={{ marginTop: 10 }}>
                  <div>
                    <div className="fd-sw-row-title">Floating top offset</div>
                    <div className="fd-sw-row-sub">Gap below the top screen edge (4–32 px)</div>
                  </div>
                  <div style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                    <input
                      type="number"
                      min={4}
                      max={32}
                      step={1}
                      aria-label="Floating top offset in pixels"
                      className="fd-sw-input"
                      style={{ width: 64, textAlign: "right", fontVariantNumeric: "tabular-nums" }}
                      value={settings.floatingTopOffsetPx ?? 10}
                      onChange={(e) => {
                        const raw = Number(e.target.value);
                        if (!Number.isFinite(raw)) return;
                        patch({ floatingTopOffsetPx: Math.max(4, Math.min(32, Math.round(raw))) });
                      }}
                    />
                    <span className="fd-sw-row-sub">px</span>
                  </div>
                </div>
              )}
            </div>

            <div className="fd-sw-section-label">Interaction &amp; Motion</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Open the notch</div>
                  <div className="fd-sw-row-sub">Expand on cursor hover or explicit click</div>
                </div>
                <Segmented
                  value={settings.openTrigger}
                  onChange={(v) => patch({ openTrigger: v })}
                  options={[
                    { value: "hover", label: "Hover" },
                    { value: "click", label: "Click" },
                  ]}
                />
              </div>

              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Animation speed</div>
                  <div className="fd-sw-row-sub">Spring morph speed when opening and switching tabs</div>
                </div>
                <Segmented
                  value={settings.animationSpeed}
                  onChange={(v) => patch({ animationSpeed: v })}
                  options={[
                    { value: "normal", label: "Normal" },
                    { value: "fast", label: "Fast" },
                  ]}
                />
              </div>

              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Reduced motion</div>
                  <div className="fd-sw-row-sub">Disable spring morph and slide transitions</div>
                </div>
                <Toggle
                  checked={settings.reducedMotion}
                  onChange={(v) => patch({ reducedMotion: v })}
                  ariaLabel="Reduced motion"
                />
              </div>

              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Accent theme</div>
                  <div className="fd-sw-row-sub">Adaptive follows active mode (Blue, Orange, Emerald, Violet)</div>
                </div>
                <Segmented
                  value={settings.notchAccentPreset || "adaptive"}
                  onChange={(v) => patch({ notchAccentPreset: v as NotchAccentPreset })}
                  options={[
                    { value: "adaptive", label: "Auto" },
                    { value: "blue", label: "Blue" },
                    { value: "emerald", label: "Green" },
                    { value: "amber", label: "Amber" },
                    { value: "mono", label: "Mono" },
                  ]}
                />
              </div>

              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Animation intensity</div>
                  <div className="fd-sw-row-sub">Balance transition subtlety across mode changes</div>
                </div>
                <Segmented
                  value={settings.notchAnimationIntensity || "balanced"}
                  onChange={(v) => patch({ notchAnimationIntensity: v as AnimationIntensity })}
                  options={[
                    { value: "minimal", label: "Minimal" },
                    { value: "balanced", label: "Balanced" },
                    { value: "expressive", label: "Expressive" },
                  ]}
                />
              </div>
            </div>
          </div>
        )}

        {category === "system" && activeSubTab === "aoi" && (
          <div className="fd-sw-pane">
            <h1 className="fd-sw-title">Sound &amp; Effects</h1>

            <div className="fd-sw-section-label">Master Audio</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Enable sound effects</div>
                  <div className="fd-sw-row-sub">Master toggle for all Friday Desktop SFX</div>
                </div>
                <Toggle
                  checked={settings.soundEnabled}
                  onChange={(v) => patch({ soundEnabled: v })}
                  ariaLabel="Enable sound effects"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Master SFX volume</div>
                  <div className="fd-sw-row-sub">{Math.round((settings.soundVolume ?? 0.36) * 100)}%</div>
                </div>
                <input
                  type="range"
                  min={5}
                  max={100}
                  value={Math.round((settings.soundVolume ?? 0.36) * 100)}
                  onChange={(e) => patch({ soundVolume: Number(e.target.value) / 100 })}
                  style={{ width: 160, accentColor: "var(--accent)" }}
                  aria-label="Master SFX volume"
                />
              </div>
            </div>

            <div className="fd-sw-section-label">Categories</div>
            <div className="fd-sw-card">
              {(
                [
                  { key: "soundUi", title: "Island & UI", sub: "Expand, collapse, tab switching, pin/unpin" },
                  { key: "soundMascot", title: "Friday Mascot", sub: "Detach, dock, happy & thinking reactions" },
                  { key: "soundWater", title: "Water", sub: "Droplet intake & daily goal celebration" },
                  { key: "soundPrayer", title: "Prayer", sub: "Calm upcoming & prayer-time chimes" },
                  { key: "soundTodo", title: "To-do", sub: "Task add, completion & delete" },
                  { key: "soundFocus", title: "Focus / Pomodoro", sub: "Session start & completion" },
                  { key: "soundNotifications", title: "Notifications & Errors", sub: "General AOI alerts" },
                  { key: "soundMedia", title: "Media track changes", sub: "Off by default so music is never interrupted" },
                ] as const
              ).map((item) => (
                <div key={item.key} className="fd-sw-row">
                  <div>
                    <div className="fd-sw-row-title">{item.title}</div>
                    <div className="fd-sw-row-sub">{item.sub}</div>
                  </div>
                  <Toggle
                    checked={settings[item.key]}
                    onChange={(v) => patch({ [item.key]: v })}
                    ariaLabel={item.title}
                  />
                </div>
              ))}
            </div>

            <div className="fd-sw-section-label">Preview Palette</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row" style={{ flexWrap: "wrap", gap: 6 }}>
                {(
                  [
                    { id: "island.expand", label: "Island Open" },
                    { id: "water.intake", label: "Water Drop" },
                    { id: "water.goal", label: "Water Goal" },
                    { id: "prayer.upcoming", label: "Prayer Chime" },
                    { id: "todo.complete", label: "Todo Done" },
                    { id: "focus.start", label: "Focus Start" },
                    { id: "mascot.detach", label: "Friday Detach" },
                  ] as Array<{ id: SoundEventId; label: string }>
                ).map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    className="fd-sw-btn"
                    onClick={() => soundManager.playEvent(p.id, settings, true)}
                  >
                    ▶ {p.label}
                  </button>
                ))}
              </div>
            </div>
          </div>
        )}

        {section === "voice" && (
          <div className="fd-sw-pane">
            <h1 className="fd-sw-title">Voice Companion</h1>

            <div className="fd-sw-section-label">Privacy &amp; Activation</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Microphone access</div>
                  <div className="fd-sw-row-sub">
                    Required for Push-to-Talk and local wake-word listening. Audio is never streamed while idle.
                  </div>
                </div>
                <Toggle
                  checked={settings.permissions.microphone}
                  onChange={(v) => patch({ permissions: { ...settings.permissions, microphone: v } })}
                  ariaLabel="Microphone access"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Local wake word</div>
                  <div className="fd-sw-row-sub">Listen locally for your wake phrase without sending idle audio to VPS</div>
                </div>
                <Toggle
                  checked={Boolean(settings.wakeWordEnabled)}
                  onChange={(v) => patch({ wakeWordEnabled: v })}
                  ariaLabel="Local wake word"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Global microphone mute</div>
                  <div className="fd-sw-row-sub">Immediately closes and releases physical microphone capture</div>
                </div>
                <Toggle
                  checked={Boolean(settings.voiceGlobalMute)}
                  onChange={(v) => patch({ voiceGlobalMute: v })}
                  ariaLabel="Global microphone mute"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Wake phrase</div>
                  <div className="fd-sw-row-sub">Say this English phrase to wake Friday hands-free</div>
                </div>
                <input
                  className="fd-input"
                  style={{ width: 140 }}
                  value={settings.wakePhrase ?? "Hey Friday"}
                  onChange={(e) => patch({ wakePhrase: e.target.value })}
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Voice 2.0 streaming engine (Sherpa-ONNX)</div>
                  <div className="fd-sw-row-sub">
                    Local acoustic wake word + streaming English ASR · single mic owner · 0 MB GPU VRAM
                    {daemonHealth?.reachable
                      ? ` · Online (${daemonHealth.state}, KWS ${daemonHealth.kwsReady ? "ready" : "missing"}, ASR ${daemonHealth.asrReady ? "ready" : "missing"}, Mic ${daemonHealth.micOpen ? "active" : "released"})`
                      : " · Standby (starts automatically when enabled)"}
                  </div>
                </div>
                <Toggle
                  checked={Boolean(settings.voiceMiniskydiveEnabled || settings.voiceStreamingEnabled)}
                  onChange={(v) => patch({ voiceMiniskydiveEnabled: v, voiceStreamingEnabled: v })}
                  ariaLabel="Voice 2.0 streaming engine"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Early safe mid-speech execution</div>
                  <div className="fd-sw-row-sub">Start safe reversible actions (open app, volume, mute) while you keep speaking; risky actions always wait</div>
                </div>
                <Toggle
                  checked={Boolean(settings.voiceEarlyExecutionEnabled)}
                  onChange={(v) => patch({ voiceEarlyExecutionEnabled: v })}
                  ariaLabel="Early safe mid-speech execution"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Conversational silence timeout</div>
                  <div className="fd-sw-row-sub">
                    End session and resume wake standby after {(settings.voiceSilenceTimeoutSec ?? 6.5).toFixed(1)}s of silence
                  </div>
                </div>
                <input
                  type="range"
                  min={5.0}
                  max={8.0}
                  step={0.5}
                  style={{ width: 130 }}
                  value={settings.voiceSilenceTimeoutSec ?? 6.5}
                  onChange={(e) => patch({ voiceSilenceTimeoutSec: Number(e.target.value) })}
                  aria-label="Conversational silence timeout"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Auto-pause in Gaming &amp; Discord Voice</div>
                  <div className="fd-sw-row-sub">Releases mic during fullscreen games or active Discord calls (ignores idle Discord); Push-to-Talk stays ready</div>
                </div>
                <Toggle
                  checked={settings.voiceGameModeAutoPause !== false}
                  onChange={(v) => patch({ voiceGameModeAutoPause: v, voiceGameModeManualOverride: false })}
                  ariaLabel="Auto-pause in Gaming and Discord Voice"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Wake sensitivity</div>
                  <div className="fd-sw-row-sub">Higher values trigger easier (0.20–0.95) · current {(settings.wakeSensitivity ?? 0.65).toFixed(2)}</div>
                </div>
                <input
                  type="range"
                  min={0.2}
                  max={0.95}
                  step={0.05}
                  style={{ width: 130 }}
                  value={settings.wakeSensitivity ?? 0.65}
                  onChange={(e) => patch({ wakeSensitivity: Number(e.target.value) })}
                  aria-label="Wake sensitivity"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Clap-to-wake</div>
                  <div className="fd-sw-row-sub">Activate Friday with a sharp hand clap (spectral filter rejects desk thumps &amp; chimes)</div>
                </div>
                <Toggle
                  checked={settings.clapEnabled !== false}
                  onChange={(v) => patch({ clapEnabled: v })}
                  ariaLabel="Clap-to-wake"
                />
              </div>
              {settings.clapEnabled !== false && (
                <>
                  <div className="fd-sw-row">
                    <div>
                      <div className="fd-sw-row-title">Clap gesture mode</div>
                      <div className="fd-sw-row-sub">Double clap is safest against stray clicks; single or either triggers faster</div>
                    </div>
                    <select
                      className="fd-sw-input"
                      style={{ width: 130 }}
                      value={settings.clapMode ?? "double"}
                      onChange={(e) => patch({ clapMode: e.target.value as "double" | "single" | "either" })}
                      aria-label="Clap gesture mode"
                    >
                      <option value="double">Double clap</option>
                      <option value="single">Single clap</option>
                      <option value="either">Either</option>
                    </select>
                  </div>
                  <div className="fd-sw-row">
                    <div>
                      <div className="fd-sw-row-title">Clap sensitivity</div>
                      <div className="fd-sw-row-sub">Higher triggers on quieter/distant claps (0.20–0.95) · current {(settings.clapSensitivity ?? 0.65).toFixed(2)}</div>
                    </div>
                    <input
                      type="range"
                      min={0.2}
                      max={0.95}
                      step={0.05}
                      style={{ width: 130 }}
                      value={settings.clapSensitivity ?? 0.65}
                      onChange={(e) => patch({ clapSensitivity: Number(e.target.value) })}
                      aria-label="Clap sensitivity"
                    />
                  </div>
                </>
              )}
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Full-duplex barge-in</div>
                  <div className="fd-sw-row-sub">Interrupt Friday immediately by speaking while TTS plays</div>
                </div>
                <Toggle
                  checked={settings.voiceBargeInEnabled !== false}
                  onChange={(v) => patch({ voiceBargeInEnabled: v })}
                  ariaLabel="Full-duplex barge-in"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">MiniSkydive computer-use</div>
                  <div className="fd-sw-row-sub">Allow AOI-authorized GUI tasks via local sidecar (default off)</div>
                </div>
                <Toggle
                  checked={Boolean(settings.voiceMiniskydiveComputerUse)}
                  onChange={(v) => patch({ voiceMiniskydiveComputerUse: v })}
                  ariaLabel="MiniSkydive computer-use"
                />
              </div>
            </div>

            <div className="fd-sw-section-label">Wake-Word Runtime Diagnostics (Local · RAM-Only)</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row" style={{ flexDirection: "column", alignItems: "stretch", gap: 8 }}>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                  <div>
                    <div className="fd-sw-row-title">
                      {daemonHealth?.wakeDetectionOperational
                        ? "Wake Runtime Operational"
                        : daemonHealth?.reachable
                          ? `Wake Runtime Standby (${daemonHealth.policyReason || daemonHealth.state})`
                          : "Wake Runtime Offline"}
                    </div>
                    <div className="fd-sw-row-sub">
                      {daemonHealth?.reachable
                        ? `Daemon v${daemonHealth.daemonVersion || "legacy"} · ${daemonHealth.deviceName || "Default mic"} · ${daemonHealth.sampleRate || 16000} Hz · ${daemonHealth.captureChannels || 1}ch (active: ${(daemonHealth.activeChannels || []).join(",") || "none"})`
                        : "Local Sherpa-ONNX wake supervisor is not currently running."}
                    </div>
                  </div>
                  <div style={{ display: "flex", gap: 6, flexShrink: 0 }}>
                    <button
                      type="button"
                      className="fd-pill-action"
                      onClick={loadVoiceMeta}
                    >
                      <RefreshCw size={11} />
                      Refresh
                    </button>
                    <button
                      type="button"
                      className="fd-pill-action active"
                      disabled={wakeTestBusy || !daemonHealth?.reachable}
                      onClick={() => {
                        setWakeTestBusy(true);
                        setWakeTestResult(null);
                        void desktopBridge
                          .voiceDaemonDiagnosticTest(2.5)
                          .then((res) => {
                            if (res) setWakeTestResult(res);
                          })
                          .finally(() => {
                            setWakeTestBusy(false);
                            loadVoiceMeta();
                          });
                      }}
                    >
                      {wakeTestBusy ? "Listening (2.5s)…" : `Test "${settings.wakePhrase || "Hey Friday"}"`}
                    </button>
                  </div>
                </div>

                {/* 6 distinct health stages */}
                <div
                  style={{
                    display: "grid",
                    gridTemplateColumns: "repeat(3, minmax(0, 1fr))",
                    gap: 6,
                    fontSize: 10.5,
                    fontFamily: "var(--font-mono)",
                  }}
                >
                  {[
                    { label: "1. Runtime Init", ok: Boolean(daemonHealth?.runtimeInitialized) },
                    { label: "2. Mic Connected", ok: Boolean(daemonHealth?.micConnected) },
                    { label: "3. Frames Arriving", ok: Boolean(daemonHealth?.audioFramesArriving) },
                    { label: "4. Wake Model", ok: Boolean(daemonHealth?.wakeModelInitialized) },
                    { label: "5. Wake Operational", ok: Boolean(daemonHealth?.wakeDetectionOperational) },
                    {
                      label: daemonStatus?.last_wake_event?.detect_ms != null
                        ? `6. Last Wake (${daemonStatus.last_wake_event.detect_ms}ms)`
                        : "6. Last Wake (none)",
                      ok: Boolean(daemonStatus?.last_wake_event),
                    },
                  ].map((st) => (
                    <div
                      key={st.label}
                      style={{
                        display: "flex",
                        alignItems: "center",
                        gap: 6,
                        padding: "4px 7px",
                        borderRadius: 6,
                        background: "rgba(255,255,255,0.03)",
                        border: "1px solid rgba(255,255,255,0.06)",
                      }}
                    >
                      <span
                        style={{
                          width: 6,
                          height: 6,
                          borderRadius: "50%",
                          background: st.ok ? "#22c55e" : daemonHealth?.reachable ? "#f59e0b" : "#ef4444",
                          flexShrink: 0,
                        }}
                      />
                      <span className="fd-truncate">{st.label}</span>
                    </div>
                  ))}
                </div>

                {/* Live acoustic telemetry */}
                {daemonHealth?.reachable && (
                  <div
                    style={{
                      display: "grid",
                      gridTemplateColumns: "repeat(4, minmax(0, 1fr))",
                      gap: 6,
                      fontSize: 10,
                      fontFamily: "var(--font-mono)",
                      opacity: 0.8,
                    }}
                  >
                    <span>RMS: {daemonHealth.rmsDb?.toFixed(1) ?? "—"} dB</span>
                    <span>Peak: {daemonHealth.peakDb?.toFixed(1) ?? "—"} dB</span>
                    <span>Floor: {daemonStatus?.noise_floor_db?.toFixed(1) ?? "—"} dB</span>
                    <span>Clips: {daemonHealth.clippingCount ?? 0}</span>
                    <span>Recovery: {daemonHealth.recoveryState || "HEALTHY"}</span>
                    <span>Cond: {daemonHealth.audioCondition || "—"}</span>
                    <span>Frame Age: {daemonHealth.lastFrameAgeMs != null ? `${Math.round(daemonHealth.lastFrameAgeMs)}ms` : "—"}</span>
                    <span>Proc: {daemonHealth.processingLatencyMs != null ? `${daemonHealth.processingLatencyMs.toFixed(1)}ms` : "—"}</span>
                    <span>Seq: {daemonHealth.frameSeq ?? daemonStatus?.frames_received ?? 0}/{daemonHealth.processedSeq ?? 0}/{daemonHealth.inferenceSeq ?? 0}</span>
                    <span>Threads: {daemonHealth.captureThreadState || "—"}/{daemonHealth.inferenceThreadState || "—"}</span>
                    <span>Buf/Drop: {daemonHealth.bufferOccupancy ?? 0}/{daemonHealth.droppedFrames ?? 0}</span>
                    <span>Wakes/Rec: {daemonStatus?.metrics?.wake_hits ?? 0}/{daemonStatus?.metrics?.mic_reconnects ?? 0}</span>
                  </div>
                )}

                {daemonHealth?.lastFailureReason && (
                  <div style={{ fontSize: 10.5, fontFamily: "var(--font-mono)", color: "#fbbf24" }}>
                    Last issue: {daemonHealth.lastFailureReason}
                  </div>
                )}

                {wakeTestResult && (
                  <div
                    style={{
                      padding: "6px 8px",
                      borderRadius: 6,
                      fontSize: 11,
                      background: wakeTestResult.wake_detected_during_test
                        ? "rgba(34, 197, 94, 0.12)"
                        : "rgba(255, 255, 255, 0.04)",
                      border: `1px solid ${
                        wakeTestResult.wake_detected_during_test
                          ? "rgba(34, 197, 94, 0.35)"
                          : "rgba(255, 255, 255, 0.08)"
                      }`,
                    }}
                  >
                    <div style={{ fontWeight: 600 }}>
                      Test ({wakeTestResult.duration_s}s · RAM-only): {wakeTestResult.verdict}
                    </div>
                    <div style={{ opacity: 0.82, marginTop: 2 }}>{wakeTestResult.guidance}</div>
                    <div style={{ opacity: 0.7, fontSize: 10, fontFamily: "var(--font-mono)", marginTop: 2 }}>
                      Frames: {wakeTestResult.frames_observed} · Avg {wakeTestResult.avg_rms_db} dB · Peak {wakeTestResult.peak_db} dB
                    </div>
                  </div>
                )}

                {Array.isArray(daemonStatus?.recovery_events) && daemonStatus.recovery_events.length > 0 && (
                  <div style={{ fontSize: 10, fontFamily: "var(--font-mono)", opacity: 0.72 }}>
                    Recent recovery:{" "}
                    {daemonStatus.recovery_events
                      .slice(-3)
                      .reverse()
                      .map(
                        (r) =>
                          `${r.trigger} (${r.outcome}${r.recovery_ms != null ? ` ${r.recovery_ms}ms` : ""})`,
                      )
                      .join(" · ")}
                  </div>
                )}
              </div>
            </div>

            <div className="fd-sw-section-label">Speech &amp; TTS</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Auto-speak responses</div>
                  <div className="fd-sw-row-sub">Stream spoken replies sentence-by-sentence with instant barge-in</div>
                </div>
                <Toggle
                  checked={settings.voiceAutoSpeak !== false}
                  onChange={(v) => patch({ voiceAutoSpeak: v })}
                  ariaLabel="Auto-speak responses"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Active Voice &amp; Accent</div>
                  <div className="fd-sw-row-sub">
                    {(() => {
                      const activeProv = daemonHealth?.voiceProvider || voiceDiag?.voice_provider || "deepgram";
                      const activeTts = (daemonHealth?.ttsProvider || voiceDiag?.tts_provider || "deepgram_jess").toLowerCase();
                      if (activeProv !== "deepgram") {
                        return "Google Gemini TTS · Aoede (British English · en-GB)";
                      }
                      if (activeTts.includes("pandora")) {
                        return "Deepgram Aura-2 · Pandora (British English · en-GB, female) · Gemini voice: paused";
                      }
                      if (activeTts.includes("draco")) {
                        return "Deepgram Aura-2 · Draco (British English · en-GB, male) · Gemini voice: paused";
                      }
                      if (activeTts.includes("sienna")) {
                        return "Deepgram Flux · Sienna (American English · en-US) — pick Pandora for British English";
                      }
                      return "Deepgram Flux · Jess (American English · en-US) — pick Pandora for British English";
                    })()}
                  </div>
                </div>
                <Segmented
                  value={(() => {
                    const activeTts = (daemonHealth?.ttsProvider || voiceDiag?.tts_provider || "deepgram_jess").toLowerCase();
                    if (activeTts.includes("pandora")) return "pandora";
                    if (activeTts.includes("draco")) return "draco";
                    if (activeTts.includes("sienna")) return "sienna";
                    return "jess";
                  })()}
                  options={[
                    { value: "jess", label: "Jess (US)" },
                    { value: "sienna", label: "Sienna (US)" },
                    { value: "pandora", label: "Pandora (UK)" },
                    { value: "draco", label: "Draco (UK)" },
                  ]}
                  onChange={(v) => {
                    setVoiceDiagBusy(true);
                    void Promise.allSettled([
                      desktopBridge.voiceDaemonCommand("/config", { deepgram_voice: v, voice_provider: "deepgram" }),
                      desktopBridge.aoiPost("/api/voice/provider", { deepgram_voice: v, voice_provider: "deepgram" }),
                    ]).finally(() => {
                      setVoiceDiagBusy(false);
                      loadVoiceMeta();
                    });
                  }}
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Response language</div>
                  <div className="fd-sw-row-sub">
                    English default — stays English even with Indonesian location or quoted text unless you ask to switch
                  </div>
                </div>
                <span className="fd-ms-meta-pill">English (default)</span>
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Input recognition locale</div>
                  <div className="fd-sw-row-sub">Speech recognition locale (independent from Friday&apos;s English response language)</div>
                </div>
                <Segmented
                  value={settings.voiceLang || "en-GB"}
                  options={[
                    { value: "en-GB", label: "UK" },
                    { value: "en-US", label: "EN" },
                    { value: "auto", label: "Auto" },
                    { value: "id-ID", label: "ID" },
                  ]}
                  onChange={(v) => patch({ voiceLang: v })}
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Speaking speed</div>
                  <div className="fd-sw-row-sub">Cadence for spoken responses</div>
                </div>
                <Stepper
                  value={Math.round((settings.voiceRate ?? 1.04) * 100)}
                  label={`${(settings.voiceRate ?? 1.04).toFixed(2)}×`}
                  min={80}
                  max={140}
                  step={5}
                  onChange={(v) => patch({ voiceRate: Number((v / 100).toFixed(2)) })}
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Voice volume</div>
                  <div className="fd-sw-row-sub">Playback volume for Friday TTS</div>
                </div>
                <Stepper
                  value={Math.round((settings.voiceVolume ?? 0.92) * 100)}
                  label={`${Math.round((settings.voiceVolume ?? 0.92) * 100)}%`}
                  min={20}
                  max={100}
                  step={10}
                  onChange={(v) => patch({ voiceVolume: Number((v / 100).toFixed(2)) })}
                />
              </div>
              {voiceDiag && (
                <div className="fd-sw-row" style={{ flexDirection: "column", alignItems: "stretch", gap: 6 }}>
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                    <div>
                      <div className="fd-sw-row-title">Voice Resource Manager</div>
                      <div className="fd-sw-row-sub">
                        {voiceDiag.active_resource_id} ({voiceDiag.active_resource_health}) · {voiceDiag.voice?.model || "gemini-3.8-flash-lite-tts"} · Policy: {voiceDiag.selection_policy || "primary_only"}
                      </div>
                    </div>
                    <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                      <button
                        type="button"
                        className="fd-pill-action"
                        disabled={voiceDiagBusy}
                        onClick={() => {
                          setVoiceDiagBusy(true);
                          void desktopBridge
                            .aoiPost("/api/voice/resources/validate", {})
                            .catch(() => {})
                            .finally(() => {
                              setVoiceDiagBusy(false);
                              loadVoiceMeta();
                            });
                        }}
                      >
                        Validate
                      </button>
                      <button
                        type="button"
                        className="fd-pill-action"
                        disabled={voiceDiagBusy}
                        onClick={() => {
                          setVoiceDiagBusy(true);
                          void desktopBridge
                            .aoiPost("/api/voice/cache/warm-static", { max_phrases: 8 })
                            .catch(() => {})
                            .finally(() => {
                              setVoiceDiagBusy(false);
                              loadVoiceMeta();
                            });
                        }}
                      >
                        Warm Cache
                      </button>
                      <button
                        type="button"
                        className="fd-pill-action"
                        disabled={voiceDiagBusy}
                        onClick={() => {
                          setVoiceDiagBusy(true);
                          void desktopBridge
                            .aoiPost("/api/voice/cache/clear", { namespace: "all" })
                            .catch(() => {})
                            .finally(() => {
                              setVoiceDiagBusy(false);
                              loadVoiceMeta();
                            });
                        }}
                      >
                        Clear Cache
                      </button>
                    </div>
                  </div>
                  {(() => {
                    const d = voiceDiag.usage_ledger?.daily;
                    const s = voiceDiag.usage_ledger?.daily_stt;
                    const genSec = ((d?.generated_audio_ms ?? 0) / 1000).toFixed(1);
                    const playSec = ((d?.played_audio_ms ?? 0) / 1000).toFixed(1);
                    const discSec = ((d?.discarded_audio_ms ?? 0) / 1000).toFixed(1);
                    const sttConnSec = ((s?.connection_duration_ms ?? 0) / 1000).toFixed(1);
                    const sttAudSec = ((s?.audio_duration_ms ?? 0) / 1000).toFixed(1);
                    const estStr =
                      d?.estimated_cost_usd != null ? `$${d.estimated_cost_usd.toFixed(4)}` : "Unpriced";
                    const sttEstStr =
                      s?.estimated_cost_usd != null ? `$${s.estimated_cost_usd.toFixed(4)}` : "Unpriced";
                    const confStr =
                      d?.confirmed_cost_usd != null ? `$${d.confirmed_cost_usd.toFixed(4)}` : "Unknown";
                    return (
                      <>
                        <div style={{ fontSize: 10, fontFamily: "var(--font-mono)", opacity: 0.72 }}>
                          Provider: {voiceDiag.voice_provider || "deepgram"} · STT: {voiceDiag.stt_provider || "deepgram_nova3"} · TTS: {voiceDiag.tts_provider || "deepgram_jess"} · Gemini: {voiceDiag.gemini_voice_status || "disabled_temporarily"}
                        </div>
                        <div
                          style={{
                            display: "grid",
                            gridTemplateColumns: "repeat(4, minmax(0, 1fr))",
                            gap: 6,
                            fontSize: 10.5,
                            fontFamily: "var(--font-mono)",
                            opacity: 0.85,
                          }}
                        >
                          <span>TTS Req: {d?.requests_total ?? voiceDiag.requests_today_measured ?? 0}</span>
                          <span>Chars: {d?.billable_characters ?? 0}</span>
                          <span>Cache: {d?.cache_hit_rate_pct ?? voiceDiag.cache?.hit_rate_pct ?? 0}%</span>
                          <span>Cancelled: {d?.cancelled_requests ?? 0}</span>
                          <span>Gen: {genSec}s</span>
                          <span>Played: {playSec}s</span>
                          <span>Discarded: {discSec}s</span>
                          <span>
                            TTFA: {d?.avg_ttfa_ms != null ? `${Math.round(d.avg_ttfa_ms)}ms` : voiceDiag.metrics?.last_ttfa_ms != null ? `${voiceDiag.metrics.last_ttfa_ms}ms` : "—"}
                          </span>
                          <span>STT Sess: {s?.sessions_total ?? 0}</span>
                          <span>STT Conn: {sttConnSec}s</span>
                          <span>STT Audio: {sttAudSec}s</span>
                          <span>STT Est: {sttEstStr}</span>
                          <span>TTS Est: {estStr}</span>
                          <span>Conf: {confStr}</span>
                          <span>In Tok: {d?.input_tokens ?? 0}</span>
                          <span>Aud Tok: {d?.output_audio_tokens ?? 0}</span>
                        </div>
                        {d?.cost_note && (
                          <div style={{ fontSize: 10, opacity: 0.68 }}>{d.cost_note}</div>
                        )}
                      </>
                    );
                  })()}
                  {Array.isArray(voiceDiag.usage_ledger?.by_model) && voiceDiag.usage_ledger.by_model.length > 0 && (
                    <div style={{ display: "flex", flexWrap: "wrap", gap: 6, fontSize: 10, fontFamily: "var(--font-mono)", opacity: 0.78 }}>
                      {voiceDiag.usage_ledger.by_model.map((m) => (
                        <span key={m.model_id}>
                          {m.model_id}: {m.api_requests} api / {m.cache_hits} cache · {m.output_audio_tokens} aud tok
                        </span>
                      ))}
                    </div>
                  )}
                  {Array.isArray(voiceDiag.recent_failures) && voiceDiag.recent_failures.length > 0 && (
                    <div style={{ fontSize: 10, fontFamily: "var(--font-mono)", color: "#fbbf24" }}>
                      Last failure: {voiceDiag.recent_failures[0].failure_kind} ({voiceDiag.recent_failures[0].status_code}) · {voiceDiag.recent_failures[0].model}
                    </div>
                  )}
                  {Array.isArray(voiceDiag.resources) && voiceDiag.resources.length > 0 && (
                    <div style={{ display: "flex", flexWrap: "wrap", gap: 6, fontSize: 10, fontFamily: "var(--font-mono)", opacity: 0.78 }}>
                      {voiceDiag.resources.map((r) => (
                        <span key={r.resource_id}>
                          [{r.slot}] {r.project_id} #{r.key_fingerprint} ({r.health})
                        </span>
                      ))}
                    </div>
                  )}
                  {Array.isArray(voiceDiag.usage_ledger?.recent_requests) && voiceDiag.usage_ledger.recent_requests.length > 0 && (
                    <div
                      style={{
                        display: "flex",
                        flexDirection: "column",
                        gap: 4,
                        marginTop: 4,
                        paddingTop: 6,
                        borderTop: "1px solid rgba(255,255,255,0.06)",
                      }}
                    >
                      <div style={{ fontSize: 10, fontWeight: 600, opacity: 0.75 }}>Recent Voice Requests</div>
                      {voiceDiag.usage_ledger.recent_requests.slice(0, 5).map((req) => (
                        <div
                          key={req.request_id}
                          style={{
                            display: "flex",
                            flexDirection: "column",
                            gap: 1,
                            padding: "4px 6px",
                            borderRadius: 5,
                            background: "rgba(255,255,255,0.03)",
                            fontSize: 10,
                            fontFamily: "var(--font-mono)",
                          }}
                        >
                          <div style={{ display: "flex", justifyContent: "space-between", gap: 6 }}>
                            <span>
                              #{req.id} · {req.model_id} · {req.voice_id}
                            </span>
                            <span style={{ opacity: 0.85 }}>
                              {req.cache_hit ? `cached (${req.cache_layer})` : req.request_status}
                            </span>
                          </div>
                          <div style={{ opacity: 0.72 }}>
                            In {req.input_token_count ?? "—"} · Aud {req.output_audio_token_count ?? "—"} · Gen {(req.generated_audio_duration_ms / 1000).toFixed(1)}s · Played {(req.played_audio_duration_ms / 1000).toFixed(1)}s · Disc {(req.discarded_audio_duration_ms / 1000).toFixed(1)}s · {req.usage_source}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>

            <div className="fd-sw-section-label">Speech Recognition Engine (STT)</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Local Whisper engine</div>
                  <div className="fd-sw-row-sub">
                    {sttHealth?.ready
                      ? `Ready · ${sttHealth.device === "cuda" ? "NVIDIA GPU (CUDA)" : "CPU INT8"} · ${sttHealth.model}`
                      : sttHealth?.loading
                        ? "Warming up local Whisper model…"
                        : sttHealth?.error || "Checking local STT status…"}
                  </div>
                </div>
                <button
                  type="button"
                  className="fd-pill-action"
                  onClick={loadVoiceMeta}
                >
                  <RefreshCw size={11} />
                  Refresh
                </button>
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Recognition provider</div>
                  <div className="fd-sw-row-sub">Auto runs local GPU Whisper first and falls back to AOI Cloud only if uncertain</div>
                </div>
                <Segmented
                  value={settings.voiceSttProvider || "auto"}
                  options={[
                    { value: "auto", label: "Auto" },
                    { value: "local", label: "Local" },
                    { value: "remote", label: "Cloud" },
                  ]}
                  onChange={(v) => patch({ voiceSttProvider: v as "auto" | "local" | "remote" })}
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Quality profile</div>
                  <div className="fd-sw-row-sub">Fast (small), Balanced (large-v3-turbo), or Accurate (beam 5)</div>
                </div>
                <Segmented
                  value={settings.voiceSttProfile || "balanced"}
                  options={[
                    { value: "fast", label: "Fast" },
                    { value: "balanced", label: "Balanced" },
                    { value: "accurate", label: "Accurate" },
                  ]}
                  onChange={(v) => {
                    patch({ voiceSttProfile: v as "fast" | "balanced" | "accurate" });
                    void desktopBridge.voiceSttSetProfile(v);
                  }}
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Microphone device</div>
                  <div className="fd-sw-row-sub">Auto uses your Windows Default Microphone (Voicemeeter, USB mic, or headset)</div>
                </div>
                <select
                  className="fd-input"
                  style={{ width: 210 }}
                  value={settings.voiceMicDeviceId || ""}
                  onChange={(e) => patch({ voiceMicDeviceId: e.target.value })}
                >
                  <option value="">Auto (Windows Default Mic)</option>
                  {micDevices.map((d) => (
                    <option key={d.deviceId} value={d.deviceId}>
                      {d.label}
                      {d.isBluetoothHandsFree ? " [HFP 8kHz]" : d.isVirtual ? " [Virtual]" : ""}
                    </option>
                  ))}
                </select>
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Noise suppression</div>
                  <div className="fd-sw-row-sub">85Hz high-pass + adaptive noise-floor VAD (preserves quiet speech)</div>
                </div>
                <Toggle
                  checked={settings.voiceNoiseSuppression !== false}
                  onChange={(v) => patch({ voiceNoiseSuppression: v })}
                  ariaLabel="Noise suppression"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Contextual vocabulary</div>
                  <div className="fd-sw-row-sub">Comma-separated project names, frameworks, or aliases to bias recognition</div>
                </div>
                <input
                  className="fd-input"
                  style={{ width: 210 }}
                  placeholder="Antigravity, Qdrant, FastAPI…"
                  value={settings.voiceCustomVocab || ""}
                  onChange={(e) => patch({ voiceCustomVocab: e.target.value })}
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Audio diagnostics HUD</div>
                  <div className="fd-sw-row-sub">Display mic dB, SNR, and confidence in the Notch Voice HUD</div>
                </div>
                <Toggle
                  checked={Boolean(settings.voiceDiagnostics)}
                  onChange={(v) => patch({ voiceDiagnostics: v })}
                  ariaLabel="Audio diagnostics HUD"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">
                    Six-Clock Latency ({clockStats.sampleCount} turns)
                  </div>
                  <div className="fd-sw-row-sub">
                    {clockStats.sampleCount > 0
                      ? `Inference p50/p95/max: ${clockStats.inference.p50 ?? "-"} / ${clockStats.inference.p95 ?? "-"} / ${clockStats.inference.max ?? "-"} ms · End-to-End p50/p95: ${clockStats.endToEnd.p50 ?? "-"} / ${clockStats.endToEnd.p95 ?? "-"} ms`
                      : "No voice turns recorded yet — press Alt+V to collect live Six-Clock timings"}
                  </div>
                </div>
                <button
                  type="button"
                  className="fd-sw-btn"
                  onClick={() => {
                    voiceClockStore.clear();
                    setClockStats(voiceClockStore.getStats());
                  }}
                >
                  Reset
                </button>
              </div>
            </div>
          </div>
        )}

        {section === "gamemode" && (
          <div className="fd-sw-pane">
            <h1 className="fd-sw-title">Adaptive Modes &amp; Game Mode</h1>
            <div className="fd-sw-section-label">Live Context &amp; Manual Override</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">
                    {MODE_THEMES[(overlayState?.activeMode || (overlayState?.gameModeActive ? "gaming" : "idle")) as AdaptiveMode].label}
                    {overlayState?.appDisplayName ? ` · ${overlayState.appDisplayName}` : ""}
                  </div>
                  <div className="fd-sw-row-sub">
                    {overlayState?.gameModeActive
                      ? `${overlayState.gameModeReason || "Game Mode active"}`
                      : `${formatCategoryLabel(overlayState?.activityCategory)} · ${formatConfidenceLabel(overlayState?.activityConfidence)} conf · Exe name only (no titles/screenshots)`}
                    {formatOverrideCountdown(overlayState?.overrideExpiresSec, Math.floor(Date.now() / 1000))
                      ? ` · Override ${formatOverrideCountdown(overlayState?.overrideExpiresSec, Math.floor(Date.now() / 1000))} left`
                      : ""}
                  </div>
                </div>
                <button
                  type="button"
                  className="fd-pill-action"
                  onClick={() => void desktopBridge.getOverlayState().then(setOverlayState).catch(() => {})}
                >
                  <RefreshCw size={11} />
                  Refresh
                </button>
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Mode override</div>
                  <div className="fd-sw-row-sub">Temporarily force a mode for 60m or stay on Auto detection</div>
                </div>
                <Segmented
                  value={settings.adaptiveModeOverride || (settings.gameModeManual ? "gaming" : "auto")}
                  onChange={(v) => {
                    const nextMode = v as "auto" | AdaptiveMode;
                    const durMin = nextMode === "auto" || nextMode === "gaming" ? 0 : 60;
                    void desktopBridge.setAdaptiveModeOverride(nextMode, durMin).then(setOverlayState).catch(() => {});
                  }}
                  options={[
                    { value: "auto", label: "Auto" },
                    { value: "idle", label: "Idle" },
                    { value: "focus", label: "Focus" },
                    { value: "gaming", label: "Game" },
                    { value: "media", label: "Media" },
                  ]}
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Lock Interaction (Click-Through)</div>
                  <div className="fd-sw-row-sub">
                    Keeps Notch visible and click-through without hover popups. Distinct from Window Pin (keeps open) and Windows Lock Screen (auto-hides).
                  </div>
                </div>
                <Toggle
                  checked={Boolean(settings.notchLocked)}
                  onChange={(v) => {
                    void desktopBridge.setNotchLocked(v).then((snap) => setOverlayState(snap.overlay)).catch(() => {});
                  }}
                  ariaLabel="Lock Notch Interaction"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Automatic adaptive modes</div>
                  <div className="fd-sw-row-sub">Classify active app locally using executable name only</div>
                </div>
                <Toggle
                  checked={settings.adaptiveModeEnabled !== false}
                  onChange={(v) => patch({ adaptiveModeEnabled: v })}
                  ariaLabel="Automatic adaptive modes"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Auto-detect Focus apps</div>
                  <div className="fd-sw-row-sub">Switch to Focus for IDEs, terminals, writing, research, and creative tools</div>
                </div>
                <Toggle
                  checked={settings.focusModeAutoDetect !== false}
                  onChange={(v) => patch({ focusModeAutoDetect: v })}
                  ariaLabel="Auto-detect Focus apps"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Silence low-priority alerts in Focus</div>
                  <div className="fd-sw-row-sub">Inside Friday Notch only — never alters Windows DND / Focus Assist</div>
                </div>
                <Toggle
                  checked={settings.focusModeSuppressLowNotifications !== false}
                  onChange={(v) => patch({ focusModeSuppressLowNotifications: v })}
                  ariaLabel="Silence low-priority alerts in Focus"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Smart contextual suggestions</div>
                  <div className="fd-sw-row-sub">Dismissible tips (max once per 10 min per app after dismissing)</div>
                </div>
                <Toggle
                  checked={settings.smartSuggestionsEnabled !== false}
                  onChange={(v) => patch({ smartSuggestionsEnabled: v })}
                  ariaLabel="Smart contextual suggestions"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Gaming metrics strip</div>
                  <div className="fd-sw-row-sub">Shows real CPU, GPU, temp, RAM, and ping (FPS hook not supported)</div>
                </div>
                <Toggle
                  checked={settings.gamingShowMetricsHud !== false}
                  onChange={(v) => patch({ gamingShowMetricsHud: v })}
                  ariaLabel="Gaming metrics strip"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Gaming telemetry interval</div>
                  <div className="fd-sw-row-sub">Low-overhead sampling cadence while playing (seconds)</div>
                </div>
                <Stepper
                  value={settings.gamingSampleIntervalSec ?? 15}
                  label={`${settings.gamingSampleIntervalSec ?? 15}s`}
                  min={5}
                  max={60}
                  step={5}
                  onChange={(v) => patch({ gamingSampleIntervalSec: v })}
                />
              </div>
              <div className="fd-sw-row fd-sw-row-col">
                <div className="fd-row-between" style={{ width: "100%" }}>
                  <div>
                    <div className="fd-sw-row-title">Per-game profiles</div>
                    <div className="fd-sw-row-sub">Custom display names and HUD toggles per executable</div>
                  </div>
                  <button
                    type="button"
                    className="fd-sw-btn"
                    onClick={() => {
                      const next = [
                        ...(settings.gameProfiles ?? []),
                        {
                          id: `gp-${Date.now()}`,
                          exePattern: "",
                          displayName: "",
                          hudVisible: true,
                          compactPreferred: true,
                          showCpu: true,
                          showGpu: true,
                          showRam: true,
                          showVram: true,
                          notifyMode: "inherit" as const,
                        },
                      ];
                      patch({ gameProfiles: next });
                    }}
                  >
                    <Plus size={12} /> Add profile
                  </button>
                </div>
                {(settings.gameProfiles ?? []).map((gp) => (
                  <div key={gp.id} style={{ display: "flex", gap: 6, width: "100%", alignItems: "center", marginTop: 6 }}>
                    <input
                      className="fd-sw-input"
                      style={{ flex: 1 }}
                      placeholder="exe pattern (e.g. valorant)"
                      value={gp.exePattern}
                      onChange={(e) =>
                        patch({
                          gameProfiles: (settings.gameProfiles ?? []).map((p) =>
                            p.id === gp.id ? { ...p, exePattern: e.target.value } : p,
                          ),
                        })
                      }
                    />
                    <input
                      className="fd-sw-input"
                      style={{ flex: 1 }}
                      placeholder="Display name"
                      value={gp.displayName}
                      onChange={(e) =>
                        patch({
                          gameProfiles: (settings.gameProfiles ?? []).map((p) =>
                            p.id === gp.id ? { ...p, displayName: e.target.value } : p,
                          ),
                        })
                      }
                    />
                    <Toggle
                      checked={gp.hudVisible}
                      onChange={(v) =>
                        patch({
                          gameProfiles: (settings.gameProfiles ?? []).map((p) =>
                            p.id === gp.id ? { ...p, hudVisible: v } : p,
                          ),
                        })
                      }
                      ariaLabel={`HUD visible for ${gp.displayName || gp.exePattern || "game"}`}
                    />
                    <button
                      type="button"
                      className="fd-sw-btn danger"
                      onClick={() =>
                        patch({
                          gameProfiles: (settings.gameProfiles ?? []).filter((p) => p.id !== gp.id),
                        })
                      }
                    >
                      Remove
                    </button>
                  </div>
                ))}
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Focus timer indicator</div>
                  <div className="fd-sw-row-sub">Display active Focus session timer in the collapsed Notch</div>
                </div>
                <Toggle
                  checked={settings.focusShowTimerIndicator !== false}
                  onChange={(v) => patch({ focusShowTimerIndicator: v })}
                  ariaLabel="Focus timer indicator"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Custom app rules (exe=mode)</div>
                  <div className="fd-sw-row-sub">e.g. godot.exe=creative, notion.exe=writing, deadcells.exe=gaming</div>
                </div>
                <input
                  className="fd-input"
                  style={{ width: 230 }}
                  placeholder="godot.exe=creative, deadcells=gaming"
                  value={settings.activityCustomRules ?? ""}
                  onChange={(e) => patch({ activityCustomRules: e.target.value })}
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Manual Game Mode</div>
                  <div className="fd-sw-row-sub">Lock click-through &amp; disable hover expansion immediately (Shortcut: Ctrl+Alt+G)</div>
                </div>
                <Toggle
                  checked={Boolean(settings.gameModeManual)}
                  onChange={(v) => {
                    void desktopBridge.setGameModeManual(v).then(setOverlayState).catch(() => {});
                  }}
                  ariaLabel="Manual Game Mode"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Automatic game detection</div>
                  <div className="fd-sw-row-sub">Detect known &amp; configured games without misclassifying Chrome, Antigravity, or Blender</div>
                </div>
                <Toggle
                  checked={settings.gameModeAutoDetect !== false}
                  onChange={(v) => patch({ gameModeAutoDetect: v })}
                  ariaLabel="Automatic game detection"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Suggest on borderless fullscreen</div>
                  <div className="fd-sw-row-sub">Offer Game Mode for unlisted borderless fullscreen apps instead of assuming they are games</div>
                </div>
                <Toggle
                  checked={settings.gameModeBorderlessTrigger !== false}
                  onChange={(v) => patch({ gameModeBorderlessTrigger: v })}
                  ariaLabel="Detect borderless fullscreen"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Presence while gaming</div>
                  <div className="fd-sw-row-sub">Quiet hides the Notch at rest; Compact keeps a tiny non-interactive indicator</div>
                </div>
                <Segmented
                  value={settings.gameModePresence || "quiet"}
                  options={[
                    { value: "quiet", label: "Quiet" },
                    { value: "compact", label: "Compact" },
                  ]}
                  onChange={(v) => patch({ gameModePresence: v as "quiet" | "compact" })}
                />
              </div>
            </div>

            {(() => {
              const history = loadFocusHistory();
              if (history.length === 0) return null;
              return (
                <>
                  <div className="fd-sw-section-label">Recent Focus Sessions</div>
                  <div className="fd-sw-card">
                    {history.slice(0, 5).map((item) => (
                      <div key={item.id} className="fd-sw-row">
                        <div>
                          <div className="fd-sw-row-title">{item.title}</div>
                          <div className="fd-sw-row-sub">
                            {formatCategoryLabel(item.category)} · {item.durationMin}m
                          </div>
                        </div>
                        <span className="fd-sw-row-sub">
                          {new Date(item.completedAtMs).toLocaleDateString("en-GB", { day: "numeric", month: "short" })}
                        </span>
                      </div>
                    ))}
                  </div>
                </>
              );
            })()}

            <div className="fd-sw-section-label">Notifications &amp; Voice While Gaming</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Important alerts &amp; AOI messages</div>
                  <div className="fd-sw-row-sub">Show brief non-activating toasts without stealing focus</div>
                </div>
                <Toggle
                  checked={settings.gameModeNotifyMessages !== false}
                  onChange={(v) => patch({ gameModeNotifyMessages: v })}
                  ariaLabel="Game Mode messages"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Reminders (Water, Prayer, Deadlines)</div>
                  <div className="fd-sw-row-sub">Allow scheduled reminders during gameplay</div>
                </div>
                <Toggle
                  checked={settings.gameModeNotifyReminders !== false}
                  onChange={(v) => patch({ gameModeNotifyReminders: v })}
                  ariaLabel="Game Mode reminders"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Media track changes</div>
                  <div className="fd-sw-row-sub">Show track-change popups while gaming (off by default)</div>
                </div>
                <Toggle
                  checked={Boolean(settings.gameModeNotifyMedia)}
                  onChange={(v) => patch({ gameModeNotifyMedia: v })}
                  ariaLabel="Game Mode media notifications"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Notification duration</div>
                  <div className="fd-sw-row-sub">Auto-dismiss time for Game Mode toasts</div>
                </div>
                <Stepper
                  value={Math.round((settings.gameModeNotifyDurationMs ?? 3200) / 1000)}
                  label={`${Math.round((settings.gameModeNotifyDurationMs ?? 3200) / 1000)}s`}
                  min={2}
                  max={8}
                  step={1}
                  onChange={(v) => patch({ gameModeNotifyDurationMs: v * 1000 })}
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Voice Push-to-Talk in games (Alt+V)</div>
                  <div className="fd-sw-row-sub">Talk to Friday mid-match with a subtle pill — never expands full Notch</div>
                </div>
                <Toggle
                  checked={settings.gameModeVoiceEnabled !== false}
                  onChange={(v) => patch({ gameModeVoiceEnabled: v })}
                  ariaLabel="Game Mode voice"
                />
              </div>
            </div>

            <div className="fd-sw-section-label">Game Profiles &amp; Exclusions</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Configured games (.exe)</div>
                  <div className="fd-sw-row-sub">Auto-trigger Game Mode when focused (e.g. dota2.exe, cs2.exe)</div>
                </div>
                <input
                  className="fd-input"
                  style={{ width: 220 }}
                  value={settings.gameModeApps ?? "dota2.exe, cs2.exe, valorant-win64-shipping.exe, genshinimpact.exe"}
                  onChange={(e) => patch({ gameModeApps: e.target.value })}
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Desktop exclusions (.exe)</div>
                  <div className="fd-sw-row-sub">Always stay in normal floating mode (never trigger Game Mode)</div>
                </div>
                <input
                  className="fd-input"
                  style={{ width: 220 }}
                  value={settings.gameModeExclusions ?? "antigravity.exe, chrome.exe, blender.exe, code.exe"}
                  onChange={(e) => patch({ gameModeExclusions: e.target.value })}
                />
              </div>
            </div>
          </div>
        )}

        {category === "mascot" && (
          <MascotSettingsPane
            activeSubTab={activeSubTab as MascotSubTab}
            onSubTabChange={(next) => navigateTo("mascot", next)}
            settings={settings}
            patch={patch}
            ToggleControl={Toggle}
          />
        )}

        {(category === "activity" || category === "privacy") && (
          <ActivitySettingsPane
            mode={category === "privacy" ? "privacy" : "activity"}
            activeSubTab={activeSubTab as ActivitySubTab}
            onSubTabChange={(next) => navigateTo("activity", next)}
            settings={settings}
            patch={patch}
            ToggleControl={Toggle}
          />
        )}

        {section === "resources" && (
          <div className="fd-sw-pane">
            <h1 className="fd-sw-title">GPU &amp; Thermal Protection</h1>
            <div className="fd-sw-section-label">Live Hardware Telemetry (NVIDIA NVML / nvidia-smi)</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">{gpuStatus?.gpuName || "Checking GPU…"}</div>
                  <div className="fd-sw-row-sub">{gpuStatus?.reason || "Querying live thermal & VRAM sensors…"}</div>
                </div>
                <button type="button" className="fd-pill-action" onClick={loadGpuStatus}>
                  <RefreshCw size={11} />
                  Refresh
                </button>
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Temperature &amp; Fan</div>
                  <div className="fd-sw-row-sub">
                    Thermal thresholds: 70°C pause partials · 75°C conservative · 80°C shift off GPU (5°C hysteresis)
                  </div>
                </div>
                <span className="fd-sw-step-val">
                  {gpuStatus?.gpuTempC != null ? `${Math.round(gpuStatus.gpuTempC)}°C` : "N/A"}
                  {gpuStatus?.fanSpeedPct != null ? ` · Fan ${gpuStatus.fanSpeedPct}%` : ""}
                </span>
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">VRAM &amp; GPU Utilization</div>
                  <div className="fd-sw-row-sub">Reserves ≥1,350 MiB free VRAM for foreground apps &amp; games</div>
                </div>
                <span className="fd-sw-step-val">
                  {gpuStatus?.vramUsedMb != null && gpuStatus?.vramTotalMb != null
                    ? `${gpuStatus.vramUsedMb}/${gpuStatus.vramTotalMb} MiB`
                    : "N/A"}
                  {gpuStatus?.gpuUtilPct != null ? ` · ${Math.round(gpuStatus.gpuUtilPct)}%` : ""}
                </span>
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Power Draw &amp; Active Profile</div>
                  <div className="fd-sw-row-sub">
                    Profile: {gpuStatus?.profile || "normal_desktop"} · STT Device:{" "}
                    {sttHealth?.device || gpuStatus?.recommendedSttDevice || "cuda"}
                  </div>
                </div>
                <span className="fd-sw-step-val">
                  {gpuStatus?.powerDrawW != null
                    ? `${gpuStatus.powerDrawW.toFixed(0)}W${gpuStatus.powerLimitW ? ` / ${gpuStatus.powerLimitW.toFixed(0)}W` : ""}`
                    : "N/A"}
                </span>
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Resident Whisper VRAM</div>
                  <div className="fd-sw-row-sub">Release CUDA model memory immediately when you need full 6GB VRAM</div>
                </div>
                <button
                  type="button"
                  className="fd-pill-action"
                  onClick={() => {
                    void desktopBridge.unloadSttGpuVram("user_settings").then(loadGpuStatus);
                  }}
                >
                  Release VRAM Now
                </button>
              </div>
            </div>

            <div className="fd-sw-section-label">Adaptive Resource Policy</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Resource management mode</div>
                  <div className="fd-sw-row-sub">Auto protects thermals, yields GPU to games/Blender, and balances CPU/GPU</div>
                </div>
                <Segmented
                  value={settings.gpuResourcePolicy || "auto"}
                  options={[
                    { value: "auto", label: "Auto" },
                    { value: "performance", label: "Perf" },
                    { value: "balanced", label: "Balanced" },
                    { value: "conservative", label: "Safe" },
                  ]}
                  onChange={(v) => {
                    patch({ gpuResourcePolicy: v as "auto" | "performance" | "balanced" | "conservative" });
                    setTimeout(loadGpuStatus, 150);
                  }}
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Gaming &amp; Renderer GPU Yield</div>
                  <div className="fd-sw-row-sub">Unload GPU Whisper &amp; switch voice to CPU/Cloud during Dota 2 or Blender rendering</div>
                </div>
                <Toggle
                  checked={settings.gpuGamingAware !== false}
                  onChange={(v) => patch({ gpuGamingAware: v })}
                  ariaLabel="Gaming and renderer GPU yield"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Idle GPU VRAM auto-unload</div>
                  <div className="fd-sw-row-sub">Free ~950 MiB CUDA VRAM automatically after voice inactivity</div>
                </div>
                <Segmented
                  value={String(settings.gpuIdleUnloadSec ?? 600)}
                  options={[
                    { value: "0", label: "Off" },
                    { value: "180", label: "3m" },
                    { value: "600", label: "10m" },
                    { value: "1200", label: "20m" },
                  ]}
                  onChange={(v) => patch({ gpuIdleUnloadSec: Number(v) })}
                />
              </div>
            </div>
          </div>
        )}

        {category === "appearance" && activeSubTab === "hud" && (
          <div className="fd-sw-pane">
            <h1 className="fd-sw-title">Music and lyrics</h1>
            <div className="fd-sw-section-label">Lyrics</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Default media source</div>
                  <div className="fd-sw-row-sub">Prefer a player when multiple sessions exist (e.g. Spotify, Chrome)</div>
                </div>
                <input
                  className="fd-sw-input"
                  style={{ width: 150 }}
                  placeholder="Auto"
                  value={settings.defaultMediaSource ?? ""}
                  onChange={(e) => patch({ defaultMediaSource: e.target.value })}
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Show lyrics</div>
                  <div className="fd-sw-row-sub">From LRCLIB, a community-contributed synchronized lyrics database</div>
                </div>
                <Toggle
                  checked={settings.lyricsEnabled}
                  onChange={(v) => patch({ lyricsEnabled: v })}
                  ariaLabel="Show lyrics"
                />
              </div>
              <div className="fd-sw-row fd-sw-row-col">
                <div>
                  <div className="fd-sw-row-title">Show lyrics earlier</div>
                  <div className="fd-sw-row-sub">Helps when synchronized lyrics feel slightly behind playback</div>
                </div>
                <Segmented
                  value={settings.lyricsOffsetMs}
                  onChange={(v) => patch({ lyricsOffsetMs: v })}
                  options={[
                    { value: 0, label: "Off" },
                    { value: 300, label: "0.3 s" },
                    { value: 600, label: "0.6 s" },
                    { value: 1000, label: "1 s" },
                  ]}
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Auto-scroll active line</div>
                  <div className="fd-sw-row-sub">Keep the current singing line centered inside the lyrics panel</div>
                </div>
                <Toggle
                  checked={settings.lyricsAutoScroll}
                  onChange={(v) => patch({ lyricsAutoScroll: v })}
                  ariaLabel="Auto-scroll lyrics"
                />
              </div>
            </div>
          </div>
        )}

        {section === "notifications" && (
          <div className="fd-sw-pane">
            <h1 className="fd-sw-title">Notifications</h1>
            <div className="fd-sw-section-label">In the notch</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Show notifications</div>
                  <div className="fd-sw-row-sub">A compact pill alert when Friday or AOI sends an update</div>
                </div>
                <Toggle
                  checked={settings.showNotifications}
                  onChange={(v) => patch({ showNotifications: v })}
                  ariaLabel="Show notifications"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Show message preview</div>
                  <div className="fd-sw-row-sub">Turn off to keep notification contents private on screen</div>
                </div>
                <Toggle
                  checked={settings.showMessagePreview}
                  onChange={(v) => patch({ showMessagePreview: v })}
                  ariaLabel="Show message preview"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Test notch notification</div>
                  <div className="fd-sw-row-sub">Preview how alerts appear in the top notch right now</div>
                </div>
                <button
                  type="button"
                  className="fd-sw-btn"
                  onClick={() => void desktopBridge.emitNotification("Friday", "Notifications are active")}
                >
                  Test Alert
                </button>
              </div>
            </div>
          </div>
        )}

        {section === "widgets" && (
          <div className="fd-sw-pane">
            <h1 className="fd-sw-title">Widgets</h1>
            <div className="fd-sw-section-label">Choose widgets</div>
            <div className="fd-sw-card">
              <div style={{ marginBottom: 12 }}>
                <Segmented
                  value={widgetSlot}
                  onChange={setWidgetSlot}
                  options={[
                    { value: "left", label: "Left" },
                    { value: "right", label: "Right" },
                  ]}
                />
              </div>
              <div className="fd-sw-choice-grid cols-3">
                {WIDGET_CHOICES.map((w) => {
                  const isLeft = settings.widgetLeft === w.id;
                  const isRight = settings.widgetRight === w.id;
                  const active = widgetSlot === "left" ? isLeft : isRight;
                  return (
                    <button
                      key={w.id}
                      type="button"
                      className={`fd-sw-choice-card ${active ? "selected" : ""}`}
                      onClick={() =>
                        patch(widgetSlot === "left" ? { widgetLeft: w.id } : { widgetRight: w.id })
                      }
                    >
                      <div className="fd-sw-choice-head">
                        <strong>{w.label}</strong>
                        <span className="fd-sw-slot-tags">
                          {isLeft && <span className="fd-sw-slot-tag">L</span>}
                          {isRight && <span className="fd-sw-slot-tag">R</span>}
                        </span>
                      </div>
                      <span className="fd-sw-row-sub">{w.sub}</span>
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="fd-sw-section-label">Weather Locations</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Primary default</div>
                  <div className="fd-sw-row-sub">
                    {normalizeWeatherLocations(settings.weatherLocations).length} saved locations · add or edit inside the Weather Notch panel
                  </div>
                </div>
                <select
                  className="fd-sw-input"
                  style={{ width: 190 }}
                  value={normalizeWeatherLocations(settings.weatherLocations).find((l) => l.isPrimary)?.id ?? "home"}
                  onChange={(e) => {
                    const next = setPrimaryWeatherLocation(
                      normalizeWeatherLocations(settings.weatherLocations),
                      e.target.value,
                    );
                    const prim = next.find((l) => l.isPrimary) ?? next[0];
                    patch({
                      weatherLocations: next,
                      weatherLocation: safeWeatherQueryLabel(prim),
                    });
                  }}
                >
                  {normalizeWeatherLocations(settings.weatherLocations).map((loc) => (
                    <option key={loc.id} value={loc.id}>
                      {loc.label} · {loc.subtitle}
                    </option>
                  ))}
                </select>
              </div>
            </div>
          </div>
        )}

        {section === "aoi" && (
          <div className="fd-sw-pane">
            <h1 className="fd-sw-title">Ask Friday &amp; AOI</h1>
            <div className="fd-sw-section-label">AOI VPS Connection</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row fd-sw-row-col">
                <div className="fd-sw-row-title">AOI VPS URL</div>
                <input
                  className="fd-sw-input"
                  value={settings.aoiBaseUrl}
                  onChange={(e) => patch({ aoiBaseUrl: e.target.value })}
                />
              </div>
              <div className="fd-sw-row fd-sw-row-col">
                <div className="fd-sw-row-title">AOI Bearer Token</div>
                <input
                  type="password"
                  className="fd-sw-input"
                  placeholder="Optional if Tailscale auth is active"
                  value={settings.aoiBearerToken}
                  onChange={(e) => patch({ aoiBearerToken: e.target.value })}
                />
              </div>
              <div className="fd-sw-row">
                <div className="fd-sw-status-line">
                  <span className={`fd-status-dot ${vpsPing?.online ? "online" : "offline"}`} />
                  <span>
                    {vpsPing
                      ? vpsPing.online
                        ? `Connected (${vpsPing.latencyMs} ms)`
                        : `Offline (${vpsPing.error || "unreachable"})`
                      : "Checking..."}
                  </span>
                </div>
                <button
                  type="button"
                  className="fd-sw-btn"
                  onClick={() => void desktopBridge.aoiPingVps().then(setVpsPing)}
                >
                  <RefreshCw size={12} /> Test Connection
                </button>
              </div>
            </div>

            <div className="fd-sw-section-label">Native Local Action Engine</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Installed Windows Apps Registry</div>
                  <div className="fd-sw-row-sub">
                    {appCount !== null
                      ? `${appCount} apps indexed for instant <15ms local launching`
                      : "Rescan Start Menu shortcuts & local app aliases"}
                  </div>
                </div>
                <button
                  type="button"
                  className="fd-sw-btn"
                  onClick={() =>
                    void desktopBridge.localRefreshApps().then((list) => setAppCount(list.length))
                  }
                >
                  <RefreshCw size={12} /> Rescan Apps
                </button>
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Active app awareness</div>
                  <div className="fd-sw-row-sub">Opt-in: lets Friday react subtly to your foreground window (VS Code, Spotify, Blender)</div>
                </div>
                <Toggle
                  checked={settings.permissions.activeWindowMetadata}
                  onChange={(v) =>
                    patch({ permissions: { ...settings.permissions, activeWindowMetadata: v } })
                  }
                  ariaLabel="Active app awareness"
                />
              </div>
              {settings.mascotDetached && (
                <div className="fd-sw-row">
                  <div>
                    <div className="fd-sw-row-title">Detached Friday Companion</div>
                    <div className="fd-sw-row-sub">Currently floating on your desktop</div>
                  </div>
                  <button
                    type="button"
                    className="fd-sw-btn"
                    onClick={() => void desktopBridge.returnMascotToNotch()}
                  >
                    Return to Notch
                  </button>
                </div>
              )}
            </div>
          </div>
        )}

        {section === "todo" && (
          <div className="fd-sw-pane">
            <h1 className="fd-sw-title">To-do</h1>
            <div className="fd-sw-section-label">Reminders</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">When task starts</div>
                  <div className="fd-sw-row-sub">Notify in the notch at scheduled start time</div>
                </div>
                <Toggle
                  checked={settings.todoRemindStart}
                  onChange={(v) => patch({ todoRemindStart: v })}
                  ariaLabel="Remind when task starts"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">When time is up</div>
                  <div className="fd-sw-row-sub">Alert when a task deadline passes</div>
                </div>
                <Toggle
                  checked={settings.todoRemindEnd}
                  onChange={(v) => patch({ todoRemindEnd: v })}
                  ariaLabel="Remind when time is up"
                />
              </div>
              <div className="fd-sw-row">
                <div className="fd-sw-row-title">Snooze duration</div>
                <Segmented
                  value={settings.todoSnoozeMin}
                  onChange={(v) => patch({ todoSnoozeMin: v })}
                  options={[
                    { value: 5, label: "5m" },
                    { value: 10, label: "10m" },
                    { value: 15, label: "15m" },
                  ]}
                />
              </div>
            </div>

            <div className="fd-sw-section-label">Calendar &amp; Sync</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div className="fd-sw-row-title">Week starts on</div>
                <Segmented
                  value={settings.weekStartsOn}
                  onChange={(v) => patch({ weekStartsOn: v })}
                  options={[
                    { value: "sunday", label: "Sunday" },
                    { value: "monday", label: "Monday" },
                  ]}
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">AOI PocketDock &amp; Calendar Sync</div>
                  <div className="fd-sw-row-sub">Automatically synced two-way with AOI Web</div>
                </div>
                <span className="fd-sw-pill-ok">Active</span>
              </div>
            </div>
          </div>
        )}

        {section === "pomodoro" && (
          <div className="fd-sw-pane">
            <h1 className="fd-sw-title">Pomodoro</h1>
            <div className="fd-sw-section-label">Durations</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div className="fd-sw-row-title">Focus</div>
                <Stepper
                  value={settings.pomodoroFocusMin}
                  label={`${settings.pomodoroFocusMin} min`}
                  min={5}
                  max={90}
                  step={5}
                  onChange={(v) => patch({ pomodoroFocusMin: v })}
                />
              </div>
              <div className="fd-sw-row">
                <div className="fd-sw-row-title">Short break</div>
                <Stepper
                  value={settings.pomodoroShortBreakMin}
                  label={`${settings.pomodoroShortBreakMin} min`}
                  min={1}
                  max={20}
                  step={1}
                  onChange={(v) => patch({ pomodoroShortBreakMin: v })}
                />
              </div>
              <div className="fd-sw-row">
                <div className="fd-sw-row-title">Long break</div>
                <Stepper
                  value={settings.pomodoroLongBreakMin}
                  label={`${settings.pomodoroLongBreakMin} min`}
                  min={5}
                  max={45}
                  step={5}
                  onChange={(v) => patch({ pomodoroLongBreakMin: v })}
                />
              </div>
            </div>
          </div>
        )}

        {section === "water" && (
          <div className="fd-sw-pane">
            <h1 className="fd-sw-title">Water</h1>
            <div className="fd-sw-section-label">Hydration Goal</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Hydration reminders</div>
                  <div className="fd-sw-row-sub">Gentle nudges during active hours</div>
                </div>
                <Toggle
                  checked={settings.waterReminders}
                  onChange={(v) => patch({ waterReminders: v })}
                  ariaLabel="Hydration reminders"
                />
              </div>
              <div className="fd-sw-row fd-sw-row-col">
                <div className="fd-sw-row-title">Daily goal</div>
                <Segmented
                  value={settings.waterGoalMl}
                  onChange={(v) => patch({ waterGoalMl: v })}
                  options={[
                    { value: 1500, label: "1.5 L" },
                    { value: 2000, label: "2.0 L" },
                    { value: 2400, label: "2.4 L" },
                    { value: 3000, label: "3.0 L" },
                  ]}
                />
              </div>
              <div className="fd-sw-row">
                <div className="fd-sw-row-title">Quick-add bottle size</div>
                <Stepper
                  value={settings.waterBottleMl}
                  label={`${settings.waterBottleMl} ml`}
                  min={100}
                  max={1000}
                  step={50}
                  onChange={(v) => patch({ waterBottleMl: v })}
                />
              </div>
            </div>
          </div>
        )}

        {section === "prayer" && (
          <div className="fd-sw-pane">
            <h1 className="fd-sw-title">Prayer</h1>
            <div className="fd-sw-section-label">Prayer times</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div className="fd-sw-row-title">Show Prayer page</div>
                <Toggle
                  checked={enabledPages.includes("prayer")}
                  onChange={() => togglePage("prayer")}
                  ariaLabel="Show Prayer page"
                />
              </div>
              <div className="fd-sw-row">
                <div className="fd-sw-row-title">City</div>
                <select
                  className="fd-sw-input"
                  style={{ width: 170 }}
                  value={settings.prayerCity}
                  onChange={(e) => patch({ prayerCity: e.target.value })}
                >
                  {PRAYER_CITIES.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              </div>
              <div className="fd-sw-row">
                <div className="fd-sw-row-title">Method</div>
                <span className="fd-sw-row-sub">Auto · Kemenag RI</span>
              </div>
            </div>

            <div className="fd-sw-section-label">Reminders</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div className="fd-sw-row-title">At prayer time</div>
                <Toggle
                  checked={settings.prayerReminderAtTime}
                  onChange={(v) => patch({ prayerReminderAtTime: v })}
                  ariaLabel="At prayer time"
                />
              </div>
              <div className="fd-sw-row">
                <div className="fd-sw-row-title">10 minutes before</div>
                <Toggle
                  checked={settings.prayerReminderBefore10m}
                  onChange={(v) => patch({ prayerReminderBefore10m: v })}
                  ariaLabel="10 minutes before"
                />
              </div>
              <div className="fd-sw-row">
                <div className="fd-sw-row-title">Sound</div>
                <Toggle
                  checked={settings.prayerSound}
                  onChange={(v) => patch({ prayerSound: v })}
                  ariaLabel="Prayer sound"
                />
              </div>
              <div className="fd-sw-row">
                <div className="fd-sw-row-title">Pause media at prayer time</div>
                <Toggle
                  checked={settings.prayerPauseMedia}
                  onChange={(v) => patch({ prayerPauseMedia: v })}
                  ariaLabel="Pause media at prayer time"
                />
              </div>
            </div>

            <div className="fd-sw-section-label">Fine-tune</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div className="fd-sw-row-title">Time shift</div>
                <Stepper
                  value={settings.prayerShiftMin}
                  label={`${settings.prayerShiftMin} min`}
                  min={-15}
                  max={15}
                  step={1}
                  onChange={(v) => patch({ prayerShiftMin: v })}
                />
              </div>
            </div>
          </div>
        )}

        {section === "shelf" && (
          <div className="fd-sw-pane">
            <h1 className="fd-sw-title">Shelf &amp; Clipboard</h1>
            <div className="fd-sw-section-label">AOI Beam Shelf</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Start with an empty local shelf</div>
                  <div className="fd-sw-row-sub">AOI Beam items remain synced on your VPS</div>
                </div>
                <Toggle
                  checked={settings.shelfStartEmpty}
                  onChange={(v) => patch({ shelfStartEmpty: v })}
                  ariaLabel="Start with an empty shelf"
                />
              </div>
              <div className="fd-sw-row">
                <div className="fd-sw-row-info">
                  <div className="fd-sw-row-label">Native drag-and-drop to Shelf</div>
                  <div className="fd-sw-row-desc">
                    Collect dragged files, folders, URLs, and text into Shelf without auto-sending to Beam
                  </div>
                </div>
                <Toggle
                  checked={settings.shelfNativeDndEnabled !== false}
                  onChange={(v) => patch({ shelfNativeDndEnabled: v })}
                  ariaLabel="Enable native drag-and-drop collection into Shelf"
                />
              </div>
            </div>

            <div className="fd-sw-section-label">Clipboard history</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Capture copied text</div>
                  <div className="fd-sw-row-sub">Shown side-by-side with AOI Beam inside the Shelf page</div>
                </div>
                <Toggle
                  checked={settings.clipboardHistoryEnabled}
                  onChange={(v) => patch({ clipboardHistoryEnabled: v })}
                  ariaLabel="Clipboard history"
                />
              </div>
              <div className="fd-sw-row">
                <div className="fd-sw-row-title">Keep up to</div>
                <Stepper
                  value={settings.clipboardMaxItems}
                  label={`${settings.clipboardMaxItems} items`}
                  min={5}
                  max={50}
                  step={5}
                  onChange={(v) => patch({ clipboardMaxItems: v })}
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Remember after restart</div>
                  <div className="fd-sw-row-sub">Store clipboard history locally in AppData (never synced to AOI)</div>
                </div>
                <Toggle
                  checked={settings.clipboardRememberRestart}
                  onChange={(v) => patch({ clipboardRememberRestart: v })}
                  ariaLabel="Remember clipboard after restart"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Private clipboard mode</div>
                  <div className="fd-sw-row-sub">Pause capturing new entries while keeping existing pinned items</div>
                </div>
                <Toggle
                  checked={Boolean(settings.clipboardPrivateMode)}
                  onChange={(v) => patch({ clipboardPrivateMode: v })}
                  ariaLabel="Private clipboard mode"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Skip sensitive secrets</div>
                  <div className="fd-sw-row-sub">Conservative local filter for API keys, bearer tokens, and private keys</div>
                </div>
                <Toggle
                  checked={settings.clipboardSkipSensitive !== false}
                  onChange={(v) => patch({ clipboardSkipSensitive: v })}
                  ariaLabel="Skip sensitive clipboard secrets"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Retention days</div>
                  <div className="fd-sw-row-sub">Automatically prune unpinned entries older than this window</div>
                </div>
                <Stepper
                  value={settings.clipboardRetentionDays ?? 30}
                  label={`${settings.clipboardRetentionDays ?? 30}d`}
                  min={1}
                  max={90}
                  step={7}
                  onChange={(v) => patch({ clipboardRetentionDays: v })}
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Excluded apps</div>
                  <div className="fd-sw-row-sub">Password managers are always excluded; add extra exe names here</div>
                </div>
                <input
                  className="fd-sw-input"
                  style={{ width: 180 }}
                  placeholder="slack.exe, myvault.exe"
                  value={settings.clipboardExcludedApps ?? ""}
                  onChange={(e) => patch({ clipboardExcludedApps: e.target.value })}
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Clear unpinned history</div>
                  <div className="fd-sw-row-sub">Remove non-pinned entries immediately (or use Wipe All)</div>
                </div>
                <div style={{ display: "inline-flex", gap: 6 }}>
                  <button
                    type="button"
                    className="fd-sw-btn"
                    onClick={() => void desktopBridge.clearClipboardHistory(true)}
                  >
                    Clear Unpinned
                  </button>
                  <button
                    type="button"
                    className="fd-sw-btn danger"
                    onClick={() => void desktopBridge.clearClipboardHistory(false)}
                  >
                    Wipe All
                  </button>
                </div>
              </div>
            </div>
          </div>
        )}

        {section === "apps" && (
          <div className="fd-sw-pane">
            <h1 className="fd-sw-title">Windows App Registry</h1>
            <div className="fd-sw-section-label">Discovery status</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">
                    {regStatus ? `${regStatus.totalApps} indexed applications` : "Loading registry…"}
                  </div>
                  <div className="fd-sw-row-sub">
                    {regStatus
                      ? `Start Menu: ${regStatus.bySource.start_menu || 0} · Registry: ${regStatus.bySource.registry_app_paths || 0} · Store/UWP: ${regStatus.bySource.packaged_uwp || 0} · Built-in: ${regStatus.bySource.system_builtin || 0}${regStatus.indexing ? " · Indexing…" : ""}`
                      : "Native Win32 + Start Menu + Registry + UWP/MSIX"}
                  </div>
                </div>
                <button
                  type="button"
                  className="fd-sw-btn"
                  onClick={() => {
                    setAppMsg("Refreshing Windows app index…");
                    void desktopBridge.localRefreshApps().then(() => {
                      loadAppsRegistry(appSearch);
                      setAppMsg("Registry refreshed.");
                    });
                  }}
                >
                  <RefreshCw size={12} /> Refresh
                </button>
              </div>
              {appMsg && (
                <div className="fd-sw-row">
                  <div className="fd-sw-row-sub">{appMsg}</div>
                </div>
              )}
            </div>

            <div className="fd-sw-section-label">Add custom application</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row" style={{ gap: 8, flexWrap: "wrap" }}>
                <input
                  className="fd-input"
                  style={{ flex: "1 1 120px" }}
                  placeholder="Name (e.g. Blender)"
                  value={customAppName}
                  onChange={(e) => setCustomAppName(e.target.value)}
                />
                <input
                  className="fd-input"
                  style={{ flex: "2 1 200px" }}
                  placeholder="Path (e.g. D:\dev\blender\blender.exe)"
                  value={customAppPath}
                  onChange={(e) => setCustomAppPath(e.target.value)}
                />
                <input
                  className="fd-input"
                  style={{ flex: "1 1 120px" }}
                  placeholder="Aliases (comma-sep)"
                  value={customAppAliases}
                  onChange={(e) => setCustomAppAliases(e.target.value)}
                />
                <button
                  type="button"
                  className="fd-sw-btn"
                  onClick={() => {
                    const aliases = customAppAliases
                      .split(",")
                      .map((s) => s.trim())
                      .filter(Boolean);
                    void desktopBridge
                      .localAddCustomApp(customAppName, customAppPath, aliases)
                      .then((st) => {
                        setRegStatus(st);
                        setCustomAppName("");
                        setCustomAppPath("");
                        setCustomAppAliases("");
                        setAppMsg("Custom application added.");
                        loadAppsRegistry(appSearch);
                      })
                      .catch((e) => setAppMsg(String(e)));
                  }}
                >
                  <Plus size={12} /> Add
                </button>
              </div>
              {(regStatus?.customEntries?.length || 0) > 0 &&
                regStatus!.customEntries.map((ce) => (
                  <div key={ce.id} className="fd-sw-row">
                    <div style={{ minWidth: 0 }}>
                      <div className="fd-sw-row-title">{ce.displayName}</div>
                      <div className="fd-sw-row-sub fd-truncate">{ce.targetPath}</div>
                    </div>
                    <button
                      type="button"
                      className="fd-icon-btn"
                      title="Remove custom app"
                      onClick={() =>
                        void desktopBridge.localRemoveCustomApp(ce.id).then((st) => {
                          setRegStatus(st);
                          loadAppsRegistry(appSearch);
                        })
                      }
                    >
                      <Trash2 size={12} />
                    </button>
                  </div>
                ))}
            </div>

            <div className="fd-sw-section-label">Custom scan folders (shallow depth ≤ 2)</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row" style={{ gap: 8 }}>
                <input
                  className="fd-input"
                  style={{ flex: 1 }}
                  placeholder="Folder path (e.g. D:\dev\tools)"
                  value={customDirInput}
                  onChange={(e) => setCustomDirInput(e.target.value)}
                />
                <button
                  type="button"
                  className="fd-sw-btn"
                  onClick={() =>
                    void desktopBridge
                      .localAddCustomDir(customDirInput)
                      .then((st) => {
                        setRegStatus(st);
                        setCustomDirInput("");
                        setAppMsg("Custom folder added & indexing in background.");
                      })
                      .catch((e) => setAppMsg(String(e)))
                  }
                >
                  <Plus size={12} /> Add folder
                </button>
              </div>
              {(regStatus?.customDirs || []).map((dir) => (
                <div key={dir} className="fd-sw-row">
                  <div className="fd-sw-row-sub fd-truncate">{dir}</div>
                  <button
                    type="button"
                    className="fd-icon-btn"
                    title="Remove folder"
                    onClick={() =>
                      void desktopBridge.localRemoveCustomDir(dir).then((st) => {
                        setRegStatus(st);
                        loadAppsRegistry(appSearch);
                      })
                    }
                  >
                    <Trash2 size={12} />
                  </button>
                </div>
              ))}
            </div>

            <div className="fd-sw-section-label">Indexed applications</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <input
                  className="fd-input"
                  style={{ flex: 1 }}
                  placeholder="Search indexed apps (exact, prefix, or fuzzy e.g. 'vsc')…"
                  value={appSearch}
                  onChange={(e) => setAppSearch(e.target.value)}
                />
              </div>
              <div style={{ maxHeight: 220, overflowY: "auto" }}>
                {indexedApps.slice(0, 40).map((app) => (
                  <div key={app.id} className="fd-sw-row">
                    <div style={{ minWidth: 0, flex: 1 }}>
                      <div className="fd-sw-row-title">{app.displayName}</div>
                      <div className="fd-sw-row-sub fd-truncate">
                        {app.source} · {app.aliases.slice(0, 4).join(", ")}
                      </div>
                    </div>
                    <button
                      type="button"
                      className="fd-sw-btn"
                      onClick={() => void desktopBridge.localLaunchApp(app.displayName)}
                    >
                      Launch
                    </button>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}

        {section === "hud" && (
          <div className="fd-sw-pane">
            <h1 className="fd-sw-title">HUD &amp; popups</h1>
            <div className="fd-sw-section-label">Live Windows OSD indicators</div>
            <div className="fd-sw-card">
              {(
                [
                  { key: "hudVolume", title: "Volume", sub: "Live Dynamic Island volume bar when pressing keyboard volume keys" },
                  { key: "hudCapsLock", title: "Caps Lock", sub: "Live notch pill whenever Caps Lock toggles on Windows" },
                  { key: "hudWifi", title: "Wi-Fi & Network", sub: "Alert in the notch when network connectivity changes" },
                  { key: "hudBattery", title: "Battery & Power", sub: "Show power state updates inside the notch" },
                ] as const
              ).map((item) => (
                <div key={item.key} className="fd-sw-row">
                  <div>
                    <div className="fd-sw-row-title">{item.title}</div>
                    <div className="fd-sw-row-sub">{item.sub}</div>
                  </div>
                  <Toggle
                    checked={settings[item.key]}
                    onChange={(v) => patch({ [item.key]: v })}
                    ariaLabel={item.title}
                  />
                </div>
              ))}
            </div>
          </div>
        )}

        {section === "about" && (
          <div className="fd-sw-pane">
            <h1 className="fd-sw-title">About</h1>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Friday Desktop</div>
                  <div className="fd-sw-row-sub">Native Windows Dynamic Island &amp; Floating Friday Mk-II Companion for AOI</div>
                </div>
                <span className="fd-sw-pill-ok">v0.1.0</span>
              </div>
              <div className="fd-sw-row">
                <div className="fd-sw-row-title">AOI Endpoint</div>
                <span className="fd-sw-row-sub">{settings.aoiBaseUrl}</span>
              </div>
              <div className="fd-sw-row">
                <div className="fd-sw-row-title">Runtime</div>
                <span className="fd-sw-row-sub">Tauri 2 · Native Win32 · Rust + React</span>
              </div>
            </div>
          </div>
        )}
        </div>
      </main>
    </div>
  );
}
