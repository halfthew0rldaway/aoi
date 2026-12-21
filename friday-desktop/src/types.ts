export interface DesktopPermissions {
  mediaSessions: boolean;
  activeWindowMetadata: boolean;
  systemTelemetry: boolean;
  clipboardAccess: boolean;
  fileShelf: boolean;
  microphone: boolean;
}

export interface DesktopSettings {
  aoiBaseUrl: string;
  aoiBearerToken: string;
  monitorIndex: number;
  hoverExpandDelayMs: number;
  hoverCollapseDelayMs: number;
  hideInFullscreen: boolean;
  startWithWindows: boolean;
  mascotDetached: boolean;
  mascotX: number;
  mascotY: number;
  mascotPaused: boolean;
  soundEnabled: boolean;
  soundVolume: number;
  soundUi: boolean;
  soundMascot: boolean;
  soundNotifications: boolean;
  soundWater: boolean;
  soundPrayer: boolean;
  soundTodo: boolean;
  soundFocus: boolean;
  soundMedia: boolean;
  reducedMotion: boolean;
  weatherLocation: string;
  prayerCity: string;
  waterGoalMl: number;
  lyricsEnabled: boolean;
  lyricsAutoLookup: boolean;
  lyricsPreferSynced: boolean;
  lyricsAutoScroll: boolean;
  lyricsFontSize: number;
  lyricsOffsetMs: number;
  notchScale: string;
  minimalNotch: boolean;
  liveActivityPill: boolean;
  globalHotkeyEnabled: boolean;
  showMascotInNotch: boolean;
  showDateTime: boolean;
  notchStyle: "classic" | "floating";
  openTrigger: "hover" | "click";
  animationSpeed: "normal" | "fast";
  ringMode: "auto" | "water" | "todo" | "off";
  enabledPages: MiniAppId[];
  showNotifications: boolean;
  showMessagePreview: boolean;
  widgetLeft: string;
  widgetRight: string;
  todoRemindStart: boolean;
  todoRemindEnd: boolean;
  todoSnoozeMin: number;
  weekStartsOn: "monday" | "sunday";
  pomodoroFocusMin: number;
  pomodoroShortBreakMin: number;
  pomodoroLongBreakMin: number;
  waterReminders: boolean;
  waterBottleMl: number;
  prayerReminderAtTime: boolean;
  prayerReminderBefore10m: boolean;
  prayerSound: boolean;
  prayerPauseMedia: boolean;
  prayerShiftMin: number;
  shelfStartEmpty: boolean;
  clipboardHistoryEnabled: boolean;
  clipboardMaxItems: number;
  clipboardRememberRestart: boolean;
  hudVolume: boolean;
  hudBrightness: boolean;
  hudCapsLock: boolean;
  hudBattery: boolean;
  hudWifi: boolean;
  hudBluetooth: boolean;
  voiceEnabled?: boolean;
  wakeWordEnabled?: boolean;
  wakePhrase?: string;
  voiceId?: string;
  voiceLang?: string;
  voiceRate?: number;
  voiceVolume?: number;
  voiceAutoSpeak?: boolean;
  voiceMode?: "command" | "conversation";
  voiceSttProvider?: "auto" | "local" | "remote";
  voicePrivacyMode?: "cloud_first" | "hybrid" | "local_only" | "offline_only";
  voiceAllowLocalGpu?: boolean;
  voiceSttProfile?: "fast" | "balanced" | "accurate";
  voiceMicDeviceId?: string;
  voiceNoiseSuppression?: boolean;
  voiceCustomVocab?: string;
  voiceDiagnostics?: boolean;
  gameModeEnabled?: boolean;
  notchLocked?: boolean;
  gameModeAutoDetect?: boolean;
  gameModeManual?: boolean;
  gameModeBorderlessTrigger?: boolean;
  gameModePresence?: "quiet" | "compact";
  gameModeNotifyPosition?: "top_center" | "top_right" | "bottom_right";
  gameModeNotifyDurationMs?: number;
  gameModeNotifyCritical?: boolean;
  gameModeNotifyMessages?: boolean;
  gameModeNotifyReminders?: boolean;
  gameModeNotifyMedia?: boolean;
  gameModeVoiceEnabled?: boolean;
  gameModeVoiceVolume?: number;
  gameModeApps?: string;
  gameModeExclusions?: string;
  gpuResourcePolicy?: "auto" | "performance" | "balanced" | "conservative";
  gpuGamingAware?: boolean;
  gpuIdleUnloadSec?: number;
  notchShakeEnabled?: boolean;
  desktopNotchEnabled?: boolean;
  permissions: DesktopPermissions;
}

export interface GpuResourceStatus {
  profile: "normal_desktop" | "gaming" | "gpu_pressure" | "power_saving";
  thermalState: "normal" | "elevated" | "conservative" | "protect";
  pressureState: string;
  recommendedSttDevice: "cuda" | "cpu" | "remote";
  allowGpuPartials: boolean;
  shouldUnloadGpuVram: boolean;
  reason: string;
  gpuAvailable: boolean;
  gpuName: string;
  gpuTempC: number | null;
  gpuUtilPct: number | null;
  vramUsedMb: number | null;
  vramFreeMb: number | null;
  vramTotalMb: number | null;
  powerDrawW: number | null;
  powerLimitW: number | null;
  fanSpeedPct: number | null;
  thermalSlowdown: boolean;
  cpuPercent: number;
}

export interface OverlayPolicyState {
  mode: "desktop" | "game_mode" | "suppressed_fullscreen" | "suppressed_lock_screen";
  gameModeActive: boolean;
  gameModeManual: boolean;
  gameModeReason?: string | null;
  foregroundKind: string;
  foregroundExe: string;
  allowHoverExpand: boolean;
  clickThroughLocked: boolean;
  islandVisible: boolean;
  presence: "normal" | "compact" | "quiet" | "hidden";
  explicitlySummoned: boolean;
}

export interface SttAudioDiagnostics {
  durationMs: number;
  sampleRate: number;
  rms: number;
  rmsDb: number;
  peak: number;
  clipped: boolean;
  snrDb: number;
  hasSpeech: boolean;
}

export interface SttHealthStatus {
  available: boolean;
  ready: boolean;
  loading: boolean;
  profile: string;
  model: string;
  device: string;
  computeType: string;
  error?: string | null;
}

export interface SttTranscribeResult {
  ok: boolean;
  text: string;
  error?: string | null;
  language: string;
  confidence: number;
  engine: string;
  device: string;
  latencyMs: number;
  isPartial: boolean;
  usedFallback: boolean;
  audioDiagnostics?: SttAudioDiagnostics | null;
}

export interface ClipboardEntry {
  id: string;
  kind: "text" | "files";
  text: string;
  filePaths: string[];
  preview: string;
  copiedAtSec: number;
}

export interface MonitorInfo {
  index: number;
  name: string;
  width: number;
  height: number;
  scaleFactor: number;
  x: number;
  y: number;
}

export interface MediaSessionSummary {
  sourceApp: string;
  label: string;
  playing: boolean;
}

export interface NativeMediaState {
  available: boolean;
  playing: boolean;
  title: string;
  artist: string;
  album: string;
  sourceApp: string;
  artworkDataUrl?: string | null;
  positionSec: number;
  durationSec: number;
  canPlayPause: boolean;
  canNext: boolean;
  canPrevious: boolean;
  canSeek: boolean;
  sessions: MediaSessionSummary[];
}

export interface LyricsResult {
  found: boolean;
  trackName: string;
  artistName: string;
  albumName: string;
  syncedLyrics?: string | null;
  plainLyrics?: string | null;
  instrumental: boolean;
  source: string;
  cached: boolean;
  fetchedAtSec: number;
}

export interface DiskMetric {
  mount: string;
  usedGb: number;
  totalGb: number;
  percent: number;
}

export interface GpuMetric {
  available: boolean;
  name: string;
  utilizationPercent?: number | null;
  memoryUsedMb?: number | null;
  memoryTotalMb?: number | null;
  temperatureC?: number | null;
}

export interface BatteryMetric {
  present: boolean;
  percent?: number | null;
  charging: boolean;
  statusLabel: string;
}

export interface LocalDeviceMetrics {
  deviceName: string;
  osName: string;
  cpuBrand: string;
  cpuPercent: number;
  cpuTempC?: number | null;
  ramUsedGb: number;
  ramTotalGb: number;
  ramPercent: number;
  gpu: GpuMetric;
  disks: DiskMetric[];
  battery: BatteryMetric;
  networkOnline: boolean;
  netRxKbps: number;
  netTxKbps: number;
  fullscreenActive: boolean;
}

export interface VpsHealthPing {
  online: boolean;
  latencyMs: number;
  error?: string | null;
}

export type FridayExpression =
  | "neutral"
  | "happy"
  | "curious"
  | "thinking"
  | "speaking"
  | "listening"
  | "excited"
  | "surprised"
  | "sleepy"
  | "annoyed"
  | "bored";

export interface PowerPlanItem {
  guid: string;
  name: string;
  active: boolean;
}

export interface QuickControlsState {
  volume: number;
  muted: boolean;
  brightnessSupported: boolean;
  brightness?: number | null;
  wifiAvailable: boolean;
  wifiConnected: boolean;
  wifiSsid?: string | null;
  ethernetConnected: boolean;
  ethernetName?: string | null;
  bluetoothAvailable: boolean;
  bluetoothEnabled: boolean;
  bluetoothDevices: string[];
  powerPlan: string;
  powerPlanGuid: string;
  powerPlans: PowerPlanItem[];
  batteryPresent: boolean;
  batteryPercent?: number | null;
  acOnline: boolean;
}

export type MiniAppId =
  | "device"
  | "controls"
  | "launcher"
  | "notifications"
  | "aoi"
  | "media"
  | "todo"
  | "focus"
  | "weather"
  | "calendar"
  | "water"
  | "prayer"
  | "shelf";

export interface AoiChatMessage {
  role: "user" | "assistant";
  content: string;
  toolStatus?: string;
}

export interface AoiChatAttachment {
  name: string;
  mime_type: string;
  data_base64?: string;
  text_content?: string;
}

export interface AoiStreamChunk {
  requestId: string;
  event: string;
  data: Record<string, unknown>;
}

export interface AppRegistryEntry {
  id: string;
  displayName: string;
  targetPath: string;
  source: string;
  aliases: string[];
  discoveredAtSec: number;
  valid: boolean;
  appType?: string;
  launchMechanism?: string;
  aumid?: string | null;
  launchCount?: number;
  lastLaunchedSec?: number;
}

export interface CustomAppEntry {
  id: string;
  displayName: string;
  targetPath: string;
  aliases: string[];
}

export interface RegistryStatus {
  totalApps: number;
  bySource: Record<string, number>;
  indexing: boolean;
  lastRefreshedSec: number;
  loadedFromCache: boolean;
  customDirs: string[];
  customEntries: CustomAppEntry[];
}
