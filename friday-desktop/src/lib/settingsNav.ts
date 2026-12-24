export type PrimaryCategoryId =
  | "general"
  | "appearance"
  | "modes"
  | "activity"
  | "mascot"
  | "notifications"
  | "system"
  | "privacy"
  | "about";

export interface CategoryMeta {
  id: PrimaryCategoryId;
  label: string;
  description: string;
  subTabs: Array<{ id: string; label: string }>;
  dividerBefore?: boolean;
}

export const SETTINGS_CATEGORIES: CategoryMeta[] = [
  {
    id: "general",
    label: "General",
    description: "Startup, monitor placement, and Notch pages.",
    subTabs: [
      { id: "startup", label: "Startup" },
      { id: "display", label: "Display" },
      { id: "pages", label: "Pages" },
    ],
  },
  {
    id: "appearance",
    label: "Appearance",
    description: "Visual style, widgets, HUD overlays, and lyrics.",
    subTabs: [
      { id: "notch", label: "Notch" },
      { id: "widgets", label: "Widgets" },
      { id: "hud", label: "HUD & Media" },
    ],
  },
  {
    id: "modes",
    label: "Adaptive Modes",
    description: "Auto, Focus, Game, and Media classification rules.",
    subTabs: [],
  },
  {
    id: "activity",
    label: "Activity",
    description: "Usage summaries, timeline, journal, and app mappings.",
    subTabs: [
      { id: "overview", label: "Overview" },
      { id: "timeline", label: "Timeline" },
      { id: "journal", label: "Journal" },
      { id: "mappings", label: "Mappings" },
    ],
  },
  {
    id: "mascot",
    label: "Mascot",
    description: "Friday Mk-II personality, greetings, bubbles, and breaks.",
    subTabs: [
      { id: "style", label: "Style & Preview" },
      { id: "welcome", label: "Welcome" },
      { id: "communication", label: "Bubbles" },
      { id: "reminders", label: "Breaks" },
    ],
  },
  {
    id: "notifications",
    label: "Notifications",
    description: "Alert delivery and PocketDock reminder modules.",
    subTabs: [
      { id: "alerts", label: "Alerts" },
      { id: "todo", label: "To-do" },
      { id: "pomodoro", label: "Pomodoro" },
      { id: "water", label: "Water" },
      { id: "prayer", label: "Prayer" },
    ],
  },
  {
    id: "system",
    label: "System",
    description: "Voice, AOI link, sound, GPU policy, apps, and shelf.",
    subTabs: [
      { id: "voice", label: "Voice" },
      { id: "aoi", label: "AOI & Sound" },
      { id: "resources", label: "GPU" },
      { id: "apps", label: "Apps" },
      { id: "shelf", label: "Shelf" },
    ],
  },
  {
    id: "privacy",
    label: "Privacy & Data",
    description: "Tracking consent, retention, export, and AOI sync.",
    subTabs: [],
    dividerBefore: true,
  },
  {
    id: "about",
    label: "About",
    description: "Version, build info, and runtime diagnostics.",
    subTabs: [],
  },
];

export interface NavTarget {
  category: PrimaryCategoryId;
  subTab?: string;
}

/** Backward-compatible deep links from Notch/Tray callers (e.g. openSettingsWindow("gamemode")). */
const LEGACY_NAV_MAP: Record<string, NavTarget> = {
  general: { category: "general", subTab: "startup" },
  display: { category: "general", subTab: "display" },
  pages: { category: "general", subTab: "pages" },
  appearance: { category: "appearance", subTab: "notch" },
  widgets: { category: "appearance", subTab: "widgets" },
  hud: { category: "appearance", subTab: "hud" },
  music: { category: "appearance", subTab: "hud" },
  gamemode: { category: "modes" },
  modes: { category: "modes" },
  activity: { category: "activity", subTab: "overview" },
  mascot: { category: "mascot", subTab: "style" },
  notifications: { category: "notifications", subTab: "alerts" },
  todo: { category: "notifications", subTab: "todo" },
  pomodoro: { category: "notifications", subTab: "pomodoro" },
  water: { category: "notifications", subTab: "water" },
  prayer: { category: "notifications", subTab: "prayer" },
  voice: { category: "system", subTab: "voice" },
  aoi: { category: "system", subTab: "aoi" },
  sound: { category: "system", subTab: "aoi" },
  resources: { category: "system", subTab: "resources" },
  apps: { category: "system", subTab: "apps" },
  shelf: { category: "system", subTab: "shelf" },
  privacy: { category: "privacy" },
  about: { category: "about" },
};

export function resolveSettingsTarget(raw: string | null | undefined): NavTarget | null {
  if (!raw) return null;
  return LEGACY_NAV_MAP[raw.trim().toLowerCase()] ?? null;
}

export interface SettingSearchEntry {
  id: string;
  label: string;
  description: string;
  category: PrimaryCategoryId;
  subTab?: string;
  keywords: string;
}

export const SETTINGS_SEARCH_INDEX: SettingSearchEntry[] = [
  { id: "startup-login", label: "Start with Windows", description: "Launch Friday automatically at login", category: "general", subTab: "startup", keywords: "boot autostart login launch" },
  { id: "startup-hotkey", label: "Global hotkeys", description: "Alt+Space summon, Alt+V voice, Ctrl+Alt+G game mode", category: "general", subTab: "startup", keywords: "keyboard shortcut hotkey alt space" },
  { id: "startup-trigger", label: "Open trigger & delays", description: "Hover vs click expand and collapse timing", category: "general", subTab: "startup", keywords: "hover click delay expand collapse" },
  { id: "display-monitor", label: "Monitor & scale", description: "Choose display monitor and Notch size scale", category: "general", subTab: "display", keywords: "screen monitor dpi scale size" },
  { id: "display-fullscreen", label: "Hide in fullscreen", description: "Auto-hide during exclusive fullscreen apps", category: "general", subTab: "display", keywords: "fullscreen hide movie" },
  { id: "pages-order", label: "Enabled Notch pages", description: "Show, hide, and reorder Notch modules", category: "general", subTab: "pages", keywords: "tabs pages reorder media todo shelf" },
  { id: "appearance-style", label: "Notch style & minimal mode", description: "Classic bezel vs floating pill, clock, ring", category: "appearance", subTab: "notch", keywords: "classic floating pill ring date time" },
  { id: "appearance-accent", label: "Accent & animation intensity", description: "Adaptive accent preset and reduced motion", category: "appearance", subTab: "notch", keywords: "color theme accent preset motion speed reduced" },
  { id: "appearance-widgets", label: "Widget slots", description: "Configure left and right widgets", category: "appearance", subTab: "widgets", keywords: "week weather prayer water widget" },
  { id: "appearance-hud", label: "HUD overlays & lyrics", description: "Volume, brightness, battery, caps lock, synced lyrics", category: "appearance", subTab: "hud", keywords: "volume brightness caps wifi bluetooth lyrics spotify" },
  { id: "modes-lock", label: "Lock Interaction (Click-Through)", description: "Keep Notch visible without hover popups", category: "modes", keywords: "lock click through overlay pin" },
  { id: "modes-override", label: "Adaptive mode override", description: "Switch between Auto, Focus, Game, and Media modes", category: "modes", keywords: "auto focus game media override" },
  { id: "modes-rules", label: "Custom app mode rules", description: "Map exe names to Focus, Game, or exclusions", category: "modes", keywords: "exe rules game detection exclusions" },
  { id: "activity-overview", label: "Activity summary & workflows", description: "Daily/weekly totals, top apps, and recurring workflows", category: "activity", subTab: "overview", keywords: "stats usage top apps workflow summary" },
  { id: "activity-timeline", label: "Activity timeline", description: "Chronological foreground sessions with pagination", category: "activity", subTab: "timeline", keywords: "history sessions timeline log" },
  { id: "activity-journal", label: "Daily digital journal", description: "Recap notes and project tags", category: "activity", subTab: "journal", keywords: "journal notes tags recap" },
  { id: "activity-mappings", label: "Application identity mappings", description: "Search, add, edit, or delete custom app names", category: "activity", subTab: "mappings", keywords: "rename alias mapping exe identity" },
  { id: "mascot-style", label: "Mascot visibility & personality", description: "Always/Contextual/Hidden, Calm/Friendly/Playful presets", category: "mascot", subTab: "style", keywords: "bot avatar preset tone calm friendly playful pose" },
  { id: "mascot-welcome", label: "Startup welcome greeting", description: "Delay, random time-aware text, custom greeting", category: "mascot", subTab: "welcome", keywords: "hello login startup greeting first launch" },
  { id: "mascot-bubbles", label: "Speech bubbles & typing", description: "Animated/instant text, speed, display duration", category: "mascot", subTab: "communication", keywords: "speech bubble typing speed duration sound" },
  { id: "mascot-breaks", label: "Break reminders & quiet hours", description: "Thresholds, per-app rules, gaming deferral, quiet window", category: "mascot", subTab: "reminders", keywords: "break stretch rest gaming defer snooze quiet hours" },
  { id: "notif-alerts", label: "Notification preferences", description: "Preview text, shake intensity, suppression rules", category: "notifications", subTab: "alerts", keywords: "alerts preview shake focus suppress" },
  { id: "notif-todo", label: "To-do reminders", description: "Start/end alerts and snooze duration", category: "notifications", subTab: "todo", keywords: "tasks pocketdock snooze reminder" },
  { id: "notif-pomo", label: "Pomodoro durations", description: "Focus, short break, and long break minutes", category: "notifications", subTab: "pomodoro", keywords: "timer focus break minutes" },
  { id: "notif-water", label: "Water reminders", description: "Daily goal, bottle size, and nudges", category: "notifications", subTab: "water", keywords: "hydration drink bottle goal" },
  { id: "notif-prayer", label: "Prayer schedule", description: "City, offset, alert timing, and media pause", category: "notifications", subTab: "prayer", keywords: "adzan sholat city bekasi jakarta wib" },
  { id: "sys-voice", label: "Voice & STT settings", description: "Microphone, wake word, STT profile, TTS voice", category: "system", subTab: "voice", keywords: "mic wake word stt tts whisper edge" },
  { id: "sys-aoi", label: "AOI bridge & sound effects", description: "Server URL, bearer token, SFX volume & categories", category: "system", subTab: "aoi", keywords: "vps api token url sound sfx volume" },
  { id: "sys-gpu", label: "GPU & thermal protection", description: "Gaming-aware VRAM unloading and telemetry status", category: "system", subTab: "resources", keywords: "gpu vram rtx thermal cpu telemetry" },
  { id: "sys-apps", label: "Windows App Registry", description: "Indexed launcher apps, aliases, and custom directories", category: "system", subTab: "apps", keywords: "launcher registry exe directories" },
  { id: "sys-shelf", label: "Shelf & clipboard", description: "Smart clipboard privacy, exclusions, retention, and beam history", category: "system", subTab: "shelf", keywords: "clipboard shelf beam history private sensitive retention exclude" },
  { id: "startup-capture", label: "Quick Capture hotkey", description: "Alt+Shift+C universal note, task, and reminder capture", category: "general", subTab: "startup", keywords: "quick capture note task reminder hotkey alt shift c" },
  { id: "modes-gaming", label: "Gaming profiles & telemetry", description: "Per-game HUD profiles and sampling interval", category: "modes", keywords: "game profile fps telemetry interval gpu cpu" },
  { id: "priv-tracking", label: "Activity tracking & private mode", description: "Consent toggle, pause, private mode, excluded apps", category: "privacy", keywords: "privacy tracking pause private exclude" },
  { id: "priv-sync", label: "AOI sync & retention", description: "Idle timeout, retention days, manual sync", category: "privacy", keywords: "sync retention days idle timeout" },
  { id: "priv-export", label: "Export & clear history", description: "Download JSON or permanently erase activity logs", category: "privacy", keywords: "export json delete clear wipe" },
  { id: "about-info", label: "About Friday Desktop", description: "Version, build info, and local runtime status", category: "about", keywords: "version build diagnostic info" },
];

export function searchSettings(query: string): SettingSearchEntry[] {
  const q = query.trim().toLowerCase();
  if (!q) return [];
  const terms = q.split(/\s+/).filter(Boolean);
  return SETTINGS_SEARCH_INDEX.filter((entry) => {
    const hay = `${entry.label} ${entry.description} ${entry.category} ${entry.keywords}`.toLowerCase();
    return terms.every((t) => hay.includes(t));
  }).slice(0, 8);
}

export function getCategoryLabel(id: PrimaryCategoryId): string {
  return SETTINGS_CATEGORIES.find((c) => c.id === id)?.label ?? id;
}

export function getSubTabLabel(id: PrimaryCategoryId, subTab?: string): string | null {
  if (!subTab) return null;
  const cat = SETTINGS_CATEGORIES.find((c) => c.id === id);
  return cat?.subTabs.find((s) => s.id === subTab)?.label ?? null;
}
