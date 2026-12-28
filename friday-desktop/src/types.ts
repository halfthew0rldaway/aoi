export interface SavedWeatherLocation {
  id: string;
  label: string;
  subtitle: string;
  address: string;
  latitude: number;
  longitude: number;
  timezone?: string;
  isPrimary: boolean;
  isSensitive?: boolean;
}

export interface GeocodedLocationCandidate {
  name: string;
  subtitle: string;
  display: string;
  country?: string;
  admin1?: string;
  latitude: number;
  longitude: number;
  timezone?: string;
  source: string;
}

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
  monitorStableId?: string;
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
  weatherLocations?: SavedWeatherLocation[];
  weatherSelectedLocationId?: string;
  weatherRememberLastSelection?: boolean;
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
  floatingTopOffsetPx?: number;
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
  shelfNativeDndEnabled?: boolean;
  clipboardHistoryEnabled: boolean;
  clipboardMaxItems: number;
  clipboardRememberRestart: boolean;
  clipboardPrivateMode?: boolean;
  clipboardSkipSensitive?: boolean;
  clipboardExcludedApps?: string;
  clipboardRetentionDays?: number;
  defaultMediaSource?: string;
  quickCaptureHotkeyEnabled?: boolean;
  hudVolume: boolean;
  hudBrightness: boolean;
  hudCapsLock: boolean;
  hudBattery: boolean;
  hudWifi: boolean;
  hudBluetooth: boolean;
  voiceEnabled?: boolean;
  wakeWordEnabled?: boolean;
  wakePhrase?: string;
  wakeSensitivity?: number;
  clapEnabled?: boolean;
  clapMode?: "double" | "single" | "either";
  clapSensitivity?: number;
  voiceMiniskydiveEnabled?: boolean;
  voiceMiniskydiveComputerUse?: boolean;
  voiceBargeInEnabled?: boolean;
  voiceStreamingEnabled?: boolean;
  voiceEarlyExecutionEnabled?: boolean;
  voiceSilenceTimeoutSec?: number;
  voiceGameModeAutoPause?: boolean;
  voiceGameModeManualOverride?: boolean;
  voiceGlobalMute?: boolean;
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
  adaptiveModeEnabled?: boolean;
  focusModeAutoDetect?: boolean;
  focusModeSuppressLowNotifications?: boolean;
  activityCustomRules?: string;
  adaptiveModeOverride?: "auto" | AdaptiveMode;
  adaptiveOverrideExpiresSec?: number;
  smartSuggestionsEnabled?: boolean;
  notchAccentPreset?: NotchAccentPreset;
  gamingShowMetricsHud?: boolean;
  focusShowTimerIndicator?: boolean;
  notchAnimationIntensity?: AnimationIntensity;
  activityTrackingEnabled?: boolean;
  activityPaused?: boolean;
  activityPrivateMode?: boolean;
  activityExcludedApps?: string;
  activityIdleTimeoutSec?: number;
  activityRetentionDays?: number;
  activitySyncEnabled?: boolean;
  activityShowInCollapsed?: boolean;
  notchShakeEnabled?: boolean;
  desktopNotchEnabled?: boolean;
  mascotVisibility?: MascotVisibility;
  mascotPersonality?: MascotPersonality;
  mascotReactionsEnabled?: boolean;
  mascotIdleAnimations?: boolean;
  mascotMilestonesEnabled?: boolean;
  mascotWelcomeEnabled?: boolean;
  mascotWelcomeDelaySec?: number;
  mascotWelcomeCustomGreeting?: string;
  mascotWelcomeRandom?: boolean;
  mascotFirstLaunchSeen?: boolean;
  lastWelcomeDate?: string;
  mascotBubbleEnabled?: boolean;
  mascotTypingMode?: "animated" | "instant";
  mascotTypingSpeed?: "slow" | "normal" | "fast";
  mascotBubbleDurationSec?: number;
  mascotQuietHoursEnabled?: boolean;
  mascotQuietStartHour?: number;
  mascotQuietEndHour?: number;
  mascotBreakRemindersEnabled?: boolean;
  mascotBreakGlobalMin?: number;
  mascotBreakGamingMin?: number;
  mascotBreakFocusMin?: number;
  mascotBreakAppRules?: string;
  mascotBreakSnoozeMin?: number;
  mascotBreakGamingMode?: "defer" | "compact" | "allow";
  mascotBreakCooldownMin?: number;
  mascotHoverReactions?: boolean;
  gamingSampleIntervalSec?: number;
  gameProfiles?: GameProfile[];
  permissions: DesktopPermissions;
}

export type MascotVisibility = "always" | "contextual" | "hidden";

export type MascotPersonality = "calm" | "friendly" | "playful";

export type MascotPose =
  | "idle"
  | "welcome"
  | "greeting"
  | "wave"
  | "thinking"
  | "working"
  | "talking"
  | "happy"
  | "celebration"
  | "sleepy"
  | "reminder"
  | "peek"
  | "error"
  | "goodbye";

export type AdaptiveMode = "idle" | "gaming" | "focus" | "media";

export type ActivityCategory =
  | "gaming"
  | "development"
  | "writing"
  | "research"
  | "creative"
  | "communication"
  | "media"
  | "general"
  | "unknown";

export type ActivityConfidence = "high" | "medium" | "low";

export type NotchAccentPreset = "adaptive" | "blue" | "emerald" | "amber" | "mono";

export type AnimationIntensity = "minimal" | "balanced" | "expressive";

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
  activeMode?: AdaptiveMode;
  activityCategory?: ActivityCategory;
  activityConfidence?: ActivityConfidence;
  appDisplayName?: string;
  modeOverride?: "auto" | AdaptiveMode;
  overrideExpiresSec?: number;
  suggestedMode?: AdaptiveMode | null;
  suggestedReason?: string | null;
}

export interface CanonicalDesktopSnapshot {
  revision: number;
  settings: DesktopSettings;
  overlay: OverlayPolicyState;
  userHidden: boolean;
  pinnedOpen: boolean;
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

export type ClipboardCategory = "text" | "url" | "code" | "files" | "image";

export interface ClipboardEntry {
  id: string;
  kind: "text" | "files";
  category?: ClipboardCategory;
  text: string;
  filePaths: string[];
  preview: string;
  copiedAtSec: number;
  pinned?: boolean;
  favorite?: boolean;
  sourceApp?: string;
  byteLen?: number;
  origin?: "clipboard" | "drop";
  mimeType?: string;
  isFolder?: boolean;
  available?: boolean;
}

export interface ShelfCollectResult {
  entries: ClipboardEntry[];
  addedCount: number;
  duplicateCount: number;
  rejectedCount: number;
  rejectedReasons: string[];
}

export type QuickCaptureType = "note" | "task" | "reminder" | "idea" | "link" | "snippet";

export interface QuickCaptureItem {
  id: string;
  captureType: QuickCaptureType;
  text: string;
  project: string;
  scheduledAt?: string | null;
  syncStatus: "pending" | "synced" | "failed";
  remoteId?: string | null;
  lastError?: string | null;
  createdAtSec: number;
  updatedAtSec: number;
  attempts: number;
}

export interface GameProfile {
  id: string;
  exePattern: string;
  displayName: string;
  hudVisible: boolean;
  compactPreferred: boolean;
  showCpu: boolean;
  showGpu: boolean;
  showRam: boolean;
  showVram: boolean;
  notifyMode: "inherit" | "quiet" | "normal";
}

export interface GamingSessionSummary {
  id: string;
  exe: string;
  displayName: string;
  startSec: number;
  endSec: number;
  durationSec: number;
  sampleCount: number;
  avgCpuPct: number;
  maxCpuPct: number;
  avgGpuPct?: number | null;
  maxGpuPct?: number | null;
  maxGpuTempC?: number | null;
  maxVramMb?: number | null;
  maxRamPct: number;
}

export interface MonitorDescriptor {
  monitorId: string;
  label: string;
  deviceName: string;
  primary: boolean;
  x: number;
  y: number;
  width: number;
  height: number;
  workX: number;
  workY: number;
  workW: number;
  workH: number;
  scaleFactor: number;
  refreshHz: number;
  rotationDeg: number;
}

export interface TrackedWindow {
  hwnd: number;
  pid: number;
  processInstanceId?: string;
  processStartMs?: number;
  appId: string;
  displayName: string;
  category: string;
  role: string;
  windowClass: string;
  monitorId: string;
  monitorLabel: string;
  bounds: [number, number, number, number];
  visibility: "foreground" | "visible_other_monitor" | "visible_background" | "minimized" | "fullscreen" | "system_overlay";
  isForeground: boolean;
  lastActivatedMs: number;
  sessionId: string;
}

export interface PublicAppDuration {
  appId: string;
  displayName: string;
  category: string;
  appSessionId: string;
  processStartMs: number;
  processLifetimeMs: number;
  sessionStartMs: number;
  sessionDurationMs: number;
  previousSessionMs: number;
  foregroundDurationMs: number;
  visibleDurationMs: number;
  lastActivatedMs: number;
  lastDeactivatedMs: number;
  lastInteractionMs: number;
  windowCount: number;
  isRunning: boolean;
}

export interface WorkspaceLifecycleEvent {
  eventId: string;
  eventType:
    | "process_started"
    | "process_exited"
    | "window_created"
    | "window_destroyed"
    | "window_activated"
    | "window_deactivated"
    | "foreground_changed"
    | "monitor_changed"
    | "window_moved"
    | "window_minimized"
    | "window_restored"
    | "display_topology_changed";
  appId: string;
  displayName: string;
  category?: string;
  processInstanceId?: string;
  appSessionId?: string;
  isInitialSnapshot?: boolean;
  hwnd: number;
  monitorId: string;
  prevMonitorId?: string | null;
  processLifetimeMs?: number;
  foregroundDurationMs?: number;
  tsMs: number;
}

export interface PublicWorkspaceSnapshot {
  monitors: MonitorDescriptor[];
  focusedWindow?: TrackedWindow | null;
  visibleOtherMonitors: TrackedWindow[];
  minimizedApps: string[];
  windowCountsByApp: Record<string, number>;
  appDurations?: PublicAppDuration[];
  runningAppCount: number;
  captureLatencyMs: number;
  capturedAtMs: number;
  trigger: string;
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
  clockMhz?: number | null;
  powerDrawW?: number | null;
  powerLimitW?: number | null;
  fanSpeedPct?: number | null;
  thermalSlowdown?: boolean;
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
  cpuFreqMhz?: number | null;
  cpuTempC?: number | null;
  ramUsedGb: number;
  ramTotalGb: number;
  ramPercent: number;
  fps?: number | null;
  frametimeMs?: number | null;
  fpsProvider?: string;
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
  | "activity"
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

export interface AppIdentityMapping {
  matchKey: string;
  displayName: string;
  category: string;
  excluded: boolean;
  updatedAtMs: number;
}

export interface ActivitySession {
  sessionId: string;
  appId: string;
  displayName: string;
  exeName: string;
  category: string;
  role: string;
  confidence: string;
  identitySource: string;
  startTsMs: number;
  endTsMs: number;
  activeDurationMs: number;
  idleDurationMs: number;
  fullscreen: boolean;
  mode: string;
  eventRefs: string[];
  reconciled: boolean;
}

export interface AppUsageRow {
  appId: string;
  displayName: string;
  exeName: string;
  category: string;
  activeMs: number;
  sessionCount: number;
  launchCount: number;
  longestSessionMs: number;
  lastActiveMs: number;
}

export interface DailyActivitySummary {
  date: string;
  tzOffsetMin: number;
  totalActiveMs: number;
  totalIdleMs: number;
  gamingMs: number;
  productivityMs: number;
  mediaMs: number;
  communicationMs: number;
  otherMs: number;
  sessionCount: number;
  firstActivityMs?: number | null;
  lastActivityMs?: number | null;
  longestSessionApp?: string | null;
  longestSessionMs: number;
  apps: AppUsageRow[];
  categoryMs: Record<string, number>;
  insights: string[];
  provenanceSessionIds: string[];
}

export interface ActivitySyncState {
  lastSyncedTsMs: number;
  lastSyncAttemptMs: number;
  lastSyncOk: boolean;
  lastSyncError?: string | null;
  pendingEvents: number;
  pendingSessions: number;
}

export interface ActivityLiveStatus {
  trackingEnabled: boolean;
  paused: boolean;
  privateMode: boolean;
  isIdle: boolean;
  currentAppId?: string | null;
  currentDisplayName: string;
  currentCategory: string;
  currentRole: string;
  currentMode: string;
  currentSessionSec: number;
  todayActiveMs: number;
  topApps: AppUsageRow[];
  syncState: ActivitySyncState;
}

export interface DailyTrendPoint {
  date: string;
  activeMs: number;
  gamingMs: number;
  productivityMs: number;
}

export interface RangeActivitySummary {
  anchorDate: string;
  rangeKind: "day" | "week" | "month";
  tzOffsetMin: number;
  totalActiveMs: number;
  totalIdleMs: number;
  gamingMs: number;
  productivityMs: number;
  mediaMs: number;
  communicationMs: number;
  otherMs: number;
  sessionCount: number;
  switchCount: number;
  longestSessionApp?: string | null;
  longestSessionMs: number;
  apps: AppUsageRow[];
  categoryMs: Record<string, number>;
  dailyTrend: DailyTrendPoint[];
  facts: string[];
  inferences: string[];
  provenanceSessionIds: string[];
}

export interface WorkflowRecord {
  workflowId: string;
  name: string;
  projectName: string;
  appIds: string[];
  appNames: string[];
  categoryHint: string;
  status: "suggested" | "confirmed" | "rejected";
  occurrences: number;
  lastSeenMs: number;
  source: "inferred" | "user";
  updatedAtMs: number;
}

export interface JournalAnnotation {
  date: string;
  note: string;
  projectTags: string[];
  updatedAtMs: number;
}

export interface NotableTransition {
  atMs: number;
  fromApp: string;
  toApp: string;
  toCategory: string;
}

export interface DailyJournalEntry {
  date: string;
  summary: DailyActivitySummary;
  notableTransitions: NotableTransition[];
  confirmedProjects: string[];
  annotation: JournalAnnotation;
  factualRecap: string[];
}

export interface ProactiveSuggestion {
  id: string;
  kind: "resume_focus" | "confirm_workflow" | "daily_recap";
  title: string;
  reason: string;
  actionLabel: string;
  targetId: string;
}

export interface LauncherAppSignal {
  appId: string;
  displayName: string;
  exeName: string;
  exePath: string;
  category: string;
  activeMs: number;
  recentActiveMs7d: number;
  sessionBlocks: number;
  distinctDays: number;
  lastActiveMs: number;
  lastSeenMs: number;
  trackerLaunchCount: number;
}

export interface LauncherIntelligenceSnapshot {
  hasSufficientHistory: boolean;
  totalSessions: number;
  totalActiveMs: number;
  currentAppId?: string | null;
  currentCategory: string;
  activeMode: string;
  apps: LauncherAppSignal[];
  workflows: WorkflowRecord[];
  computedAtMs: number;
  computeMs: number;
  cacheHit: boolean;
}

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

export type NetworkHealthState =
  | "unknown"
  | "healthy"
  | "elevated_latency"
  | "high_latency"
  | "packet_loss"
  | "intermittent"
  | "dns_degraded"
  | "gateway_unreachable"
  | "external_unavailable"
  | "https_unavailable"
  | "recovering"
  | "recovered";

export interface TargetStats {
  target: string;
  sent: number;
  succeeded: number;
  failed: number;
  consecutiveFailures: number;
  consecutiveSuccesses: number;
  recentRttMs?: number | null;
  minRttMs?: number | null;
  avgRttMs?: number | null;
  maxRttMs?: number | null;
  jitterMs?: number | null;
  packetLossPct: number;
  lastFailure?: string | null;
  lastProbeMs: number;
  lastSuccessMs: number;
}

export interface NetworkIncident {
  id: string;
  category: NetworkHealthState;
  severity: "normal" | "important" | "critical" | "resolved";
  firstObservedMs: number;
  lastObservedMs: number;
  detectedMs: number;
  recoveredMs?: number | null;
  affectedTarget: string;
  gatewayStatus: string;
  publicStatus: string;
  dnsStatus: string;
  httpsStatus: string;
  avgRttMs?: number | null;
  maxRttMs?: number | null;
  packetLossPct: number;
  consecutiveFailures: number;
  durationSec: number;
  recoveryResult?: string | null;
  evidenceSummary: string;
  active: boolean;
}

export interface NetworkRollupBucket {
  bucketEpochMin: number;
  avgRttMs?: number | null;
  packetLossPct: number;
  healthySamples: number;
  totalSamples: number;
}

export interface NetworkHealthSnapshot {
  state: NetworkHealthState;
  stateLabel: string;
  severity: "normal" | "important" | "critical" | "resolved";
  gatewayIp?: string | null;
  gateway: TargetStats;
  publicTargets: TargetStats[];
  dns: TargetStats;
  https: TargetStats;
  avgRttMs?: number | null;
  jitterMs?: number | null;
  packetLossPct: number;
  icmpFiltered: boolean;
  lastProbeMs: number;
  lastSuccessMs: number;
  stale: boolean;
  dailyAvailabilityPct: number;
  activeIncident?: NetworkIncident | null;
  recentIncidents: NetworkIncident[];
  rollups: NetworkRollupBucket[];
  monitoringIntervalSec: number;
}

export interface SystemHealthEvent {
  id: string;
  eventType: string;
  dedupKey: string;
  severity: "normal" | "important" | "critical" | "resolved";
  title: string;
  body: string;
  source: string;
  timestampMs: number;
  incidentId?: string | null;
  targetTab: string;
}

export interface SystemHealthDiagnostics {
  monitoringActive: boolean;
  probeCount: number;
  probeErrorCount: number;
  lastProbeExecMs: number;
  samplingIntervalSec: number;
  activeIncidentCount: number;
  totalIncidentCount: number;
  fridayProcessRamMb: number;
  storageTotalKb: number;
  recentEvents: SystemHealthEvent[];
  lastError?: string | null;
}

export interface VirtualDesktopBounds {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface DetailedMonitorInfo {
  index: number;
  monitorId: string;
  label: string;
  deviceName: string;
  primary: boolean;
  x: number;
  y: number;
  width: number;
  height: number;
  workX: number;
  workY: number;
  workW: number;
  workH: number;
  scaleFactor: number;
  refreshHz: number;
  rotationDeg: number;
  orientation: "landscape" | "portrait" | string;
  positionTags: string[];
}

export interface MonitorSummary {
  monitors: DetailedMonitorInfo[];
  virtualDesktop: VirtualDesktopBounds;
  primaryMonitorId: string;
  captureLatencyMs: number;
}

export interface DetailedWindowInfo {
  hwnd: number;
  pid: number;
  exeName: string;
  title: string;
  monitorId: string;
  monitorLabel: string;
  x: number;
  y: number;
  width: number;
  height: number;
  minimized: boolean;
  maximized: boolean;
  foreground: boolean;
  rectFingerprint: string;
}

export interface WindowActionResult {
  ok: boolean;
  verified: boolean;
  action: string;
  status: string;
  message: string;
  hwnd?: number | null;
  windowTitle?: string | null;
  monitorId?: string | null;
  monitorLabel?: string | null;
  bounds?: [number, number, number, number] | null;
  minimized: boolean;
  maximized: boolean;
  durationMs: number;
}

export interface UiElementInfo {
  name: string;
  controlType: string;
  automationId: string;
  bounds: [number, number, number, number];
  enabled: boolean;
  focused: boolean;
  isPassword: boolean;
  canInvoke: boolean;
  canValue: boolean;
  valuePreview?: string | null;
}

export interface UiInspectResult {
  ok: boolean;
  hwnd: number;
  windowTitle: string;
  rectFingerprint: string;
  windowBounds: [number, number, number, number];
  elementCount: number;
  elements: UiElementInfo[];
  truncated: boolean;
  durationMs: number;
  error?: string | null;
}

export type DesktopInteractionMode = "idle" | "observe" | "assist" | "direct_control";
export type DesktopCaptureTargetKind = "monitor" | "all" | "window";

export interface CaptureSessionStatus {
  authorized: boolean;
  mode: DesktopInteractionMode;
  targetKind: DesktopCaptureTargetKind;
  targetId: string;
  targetLabel: string;
  maxWidth: number;
  recommendedIntervalMs: number;
  captureBackend: string;
  wgcAvailable: boolean;
  lastFrameId: number;
  lastCaptureMs: number;
  lastEncodeMs: number;
  lastChangeRatio: number;
  blockedReason?: string | null;
}

export interface DesktopFrameResponse {
  ok: boolean;
  frameId: number;
  targetKind: DesktopCaptureTargetKind | string;
  targetId: string;
  targetLabel: string;
  srcX: number;
  srcY: number;
  srcW: number;
  srcH: number;
  width: number;
  height: number;
  scaleFactor: number;
  changed: boolean;
  changeRatio: number;
  captureMs: number;
  encodeMs: number;
  format: string;
  byteLen: number;
  dataBase64?: string | null;
  cursorX: number;
  cursorY: number;
  recommendedIntervalMs: number;
  blockedReason?: string | null;
  error?: string | null;
}

export interface DirectInputResult {
  ok: boolean;
  verified: boolean;
  status: string;
  message: string;
  physicalX?: number | null;
  physicalY?: number | null;
  blockedReason?: string | null;
  durationMs: number;
}
