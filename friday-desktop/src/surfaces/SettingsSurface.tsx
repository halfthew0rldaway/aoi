import * as React from "react";
import {
  AppWindow,
  ArrowDown,
  ArrowUp,
  Bell,
  Check,
  CheckSquare,
  Contrast,
  Cpu,
  Droplets,
  FolderOpen,
  Gamepad2,
  Info,
  LayoutGrid,
  List,
  Mic,
  Monitor,
  Moon,
  Music,
  Plus,
  RefreshCw,
  Settings,
  SlidersHorizontal,
  Sparkles,
  Timer,
  Trash2,
  Volume2,
} from "lucide-react";
import { listAudioInputDevices, type MicDeviceInfo } from "../lib/audioPipeline";
import { voiceClockStore, type SixClockAggregateStats } from "../lib/voiceClock";
import { desktopBridge } from "../lib/bridge";
import { soundManager, type SoundEventId } from "../lib/sfx";
import type {
  AppRegistryEntry,
  DesktopSettings,
  GpuResourceStatus,
  MiniAppId,
  MonitorInfo,
  OverlayPolicyState,
  RegistryStatus,
  SttHealthStatus,
  VpsHealthPing,
} from "../types";

export interface SettingsSurfaceProps {
  settings: DesktopSettings;
  onUpdateSettings: (next: DesktopSettings) => void;
}

type SettingsSectionId =
  | "general"
  | "display"
  | "pages"
  | "appearance"
  | "sound"
  | "voice"
  | "gamemode"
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

interface SidebarItem {
  id: SettingsSectionId;
  label: string;
  color: string;
  icon: React.ComponentType<{ size?: number }>;
  dividerBefore?: boolean;
}

const SIDEBAR_ITEMS: SidebarItem[] = [
  { id: "general", label: "General", color: "#6b7280", icon: Settings },
  { id: "display", label: "Display", color: "#4f46e5", icon: Monitor },
  { id: "pages", label: "Pages", color: "#0284c7", icon: List },
  { id: "appearance", label: "Appearance", color: "#3f3f46", icon: Contrast },
  { id: "sound", label: "Sound & SFX", color: "#2563eb", icon: Volume2 },
  { id: "voice", label: "Voice", color: "#0ea5e9", icon: Mic },
  { id: "gamemode", label: "Game Mode", color: "#2563eb", icon: Gamepad2 },
  { id: "resources", label: "GPU & Resources", color: "#0284c7", icon: Cpu },
  { id: "music", label: "Music and lyrics", color: "#e11d48", icon: Music },
  { id: "notifications", label: "Notifications", color: "#ea580c", icon: Bell },
  { id: "widgets", label: "Widgets", color: "#2563eb", icon: LayoutGrid },
  { id: "aoi", label: "Ask Friday", color: "#7c3aed", icon: Sparkles },
  { id: "todo", label: "To-do", color: "#16a34a", icon: CheckSquare },
  { id: "pomodoro", label: "Pomodoro", color: "#6366f1", icon: Timer },
  { id: "water", label: "Water", color: "#0ea5e9", icon: Droplets },
  { id: "prayer", label: "Prayer", color: "#14b8a6", icon: Moon },
  { id: "shelf", label: "Shelf", color: "#d97706", icon: FolderOpen },
  { id: "apps", label: "Apps", color: "#2563eb", icon: AppWindow },
  { id: "hud", label: "HUD & popups", color: "#0284c7", icon: SlidersHorizontal },
  { id: "about", label: "About", color: "#52525b", icon: Info, dividerBefore: true },
];

const ALL_NOTCH_PAGES: Array<{ id: MiniAppId; label: string; desc: string }> = [
  { id: "media", label: "Music", desc: "Now playing & LRCLIB synced lyrics" },
  { id: "controls", label: "Quick Controls", desc: "Native Volume, Brightness, Wi-Fi, Bluetooth & Power" },
  { id: "launcher", label: "Quick Launcher", desc: "Instant Windows app search, icons & launch-or-focus" },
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

export function SettingsSurface({ settings, onUpdateSettings }: SettingsSurfaceProps) {
  const [section, setSection] = React.useState<SettingsSectionId>("general");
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
  const [clockStats, setClockStats] = React.useState<SixClockAggregateStats>(() => voiceClockStore.getStats());
  const [overlayState, setOverlayState] = React.useState<OverlayPolicyState | null>(null);
  const [gpuStatus, setGpuStatus] = React.useState<GpuResourceStatus | null>(null);

  const loadVoiceMeta = React.useCallback(() => {
    void listAudioInputDevices().then(setMicDevices).catch(() => {});
    void desktopBridge.voiceSttHealth().then(setSttHealth).catch(() => {});
    setClockStats(voiceClockStore.getStats());
  }, []);

  const loadGpuStatus = React.useCallback(() => {
    void desktopBridge.getGpuResourceStatus().then(setGpuStatus).catch(() => {});
    void desktopBridge.voiceSttHealth().then(setSttHealth).catch(() => {});
  }, []);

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
        void desktopBridge.closeSettingsWindow();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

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
      {/* Left Sidebar (Nusa-inspired solid dark with colored icon badges) */}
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

        <nav className="fd-sw-nav" aria-label="Settings categories">
          {SIDEBAR_ITEMS.map((item) => {
            const Icon = item.icon;
            return (
              <React.Fragment key={item.id}>
                {item.dividerBefore && <div className="fd-sw-divider" />}
                <button
                  type="button"
                  className={`fd-sw-nav-item ${section === item.id ? "active" : ""}`}
                  onClick={() => setSection(item.id)}
                >
                  <span className="fd-sw-badge" style={{ background: item.color }}>
                    <Icon size={13} />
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
          {savedFlash && <span className="fd-sw-saved-pill">Saved</span>}
        </div>

        <div key={section} className="fd-sw-pane-animate">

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
                  <div className="fd-sw-row-title">Weather location</div>
                  <div className="fd-sw-row-sub">City or district shown in your Widgets card</div>
                </div>
                <input
                  className="fd-sw-input"
                  style={{ width: 170 }}
                  value={settings.weatherLocation}
                  onChange={(e) => patch({ weatherLocation: e.target.value })}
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
            </div>
          </div>
        )}

        {section === "sound" && (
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
                  <div className="fd-sw-row-title">Wake phrase</div>
                  <div className="fd-sw-row-sub">Say this phrase to wake Friday hands-free</div>
                </div>
                <input
                  className="fd-input"
                  style={{ width: 140 }}
                  value={settings.wakePhrase ?? "hey friday"}
                  onChange={(e) => patch({ wakePhrase: e.target.value })}
                />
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
                  <div className="fd-sw-row-title">Voice</div>
                  <div className="fd-sw-row-sub">Uses your AOI Bridge voice engine (with offline fallback)</div>
                </div>
                <select
                  className="fd-input"
                  style={{ width: 195 }}
                  value={settings.voiceId || "en-US-AvaMultilingualNeural"}
                  onChange={(e) => patch({ voiceId: e.target.value })}
                >
                  <option value="en-US-AvaMultilingualNeural">Ava Bilingual (ID/EN)</option>
                  <option value="en-US-EmmaMultilingualNeural">Emma Conversational</option>
                  <option value="en-US-AndrewMultilingualNeural">Andrew Bilingual (Male)</option>
                  <option value="id-ID-GadisNeural">Gadis (Indonesian)</option>
                  <option value="id-ID-ArdiNeural">Ardi (Indonesian Male)</option>
                  <option value="gemini:Kore">Gemini Kore (Warm)</option>
                  <option value="gemini:Aoede">Gemini Aoede (Natural)</option>
                </select>
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Recognition language</div>
                  <div className="fd-sw-row-sub">Supports Indonesian, English, and ID-EN code-switching</div>
                </div>
                <Segmented
                  value={settings.voiceLang || "auto"}
                  options={[
                    { value: "auto", label: "Auto" },
                    { value: "id-ID", label: "ID" },
                    { value: "en-US", label: "EN" },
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
            <h1 className="fd-sw-title">Game Mode &amp; Overlay</h1>
            <div className="fd-sw-section-label">Live Overlay Status</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Current mode</div>
                  <div className="fd-sw-row-sub">
                    {overlayState?.gameModeActive
                      ? `Game Mode active · ${overlayState.gameModeReason || "Active"}`
                      : `Desktop Companion · ${overlayState?.foregroundKind || "desktop"}${
                          overlayState?.foregroundExe ? ` (${overlayState.foregroundExe})` : ""
                        }`}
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
                  <div className="fd-sw-row-title">Manual Game Mode</div>
                  <div className="fd-sw-row-sub">Lock click-through &amp; disable hover expansion immediately (Shortcut: Ctrl+Alt+G)</div>
                </div>
                <Toggle
                  checked={Boolean(settings.gameModeManual)}
                  onChange={(v) => {
                    patch({ gameModeManual: v });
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
                  <div className="fd-sw-row-title">Detect borderless fullscreen</div>
                  <div className="fd-sw-row-sub">Activate Game Mode for borderless fullscreen apps not in your exclusions list</div>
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

        {section === "music" && (
          <div className="fd-sw-pane">
            <h1 className="fd-sw-title">Music and lyrics</h1>
            <div className="fd-sw-section-label">Lyrics</div>
            <div className="fd-sw-card">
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

            <div className="fd-sw-section-label">Weather Location</div>
            <div className="fd-sw-card">
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">City / District</div>
                  <div className="fd-sw-row-sub">Used by the AOI Weather Intelligence endpoint</div>
                </div>
                <input
                  className="fd-sw-input"
                  style={{ width: 180 }}
                  value={settings.weatherLocation}
                  onChange={(e) => patch({ weatherLocation: e.target.value })}
                />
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
                  <div className="fd-sw-row-sub">Store clipboard history locally in AppData</div>
                </div>
                <Toggle
                  checked={settings.clipboardRememberRestart}
                  onChange={(v) => patch({ clipboardRememberRestart: v })}
                  ariaLabel="Remember clipboard after restart"
                />
              </div>
              <div className="fd-sw-row">
                <div>
                  <div className="fd-sw-row-title">Clear history now</div>
                  <div className="fd-sw-row-sub">Remove all saved clipboard entries immediately</div>
                </div>
                <button
                  type="button"
                  className="fd-sw-btn danger"
                  onClick={() => void desktopBridge.clearClipboardHistory()}
                >
                  Clear Clipboard
                </button>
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
