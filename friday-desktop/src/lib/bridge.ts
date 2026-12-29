import type {
  ActivityLiveStatus,
  ActivitySession,
  AdaptiveMode,
  AoiChatAttachment,
  AoiChatMessage,
  AoiStreamChunk,
  AppIdentityMapping,
  AppRegistryEntry,
  CanonicalDesktopSnapshot,
  ClipboardEntry,
  DailyActivitySummary,
  DailyJournalEntry,
  DesktopSettings,
  GameProfile,
  GamingSessionSummary,
  GeocodedLocationCandidate,
  GpuResourceStatus,
  JournalAnnotation,
  LauncherIntelligenceSnapshot,
  LocalDeviceMetrics,
  LyricsResult,
  MonitorInfo,
  NativeMediaState,
  NetworkHealthSnapshot,
  OverlayPolicyState,
  ProactiveSuggestion,
  PublicWorkspaceSnapshot,
  QuickCaptureItem,
  QuickControlsState,
  RangeActivitySummary,
  RegistryStatus,
  SavedWeatherLocation,
  SttHealthStatus,
  SttTranscribeResult,
  SystemHealthDiagnostics,
  SystemHealthEvent,
  VpsHealthPing,
  WorkflowRecord,
} from "../types";

export const DEFAULT_SETTINGS: DesktopSettings = {
  aoiBaseUrl: "https://aoi-batam.taila787fd.ts.net",
  aoiBearerToken: "",
  monitorIndex: 0,
  monitorStableId: "",
  hoverExpandDelayMs: 95,
  hoverCollapseDelayMs: 340,
  hideInFullscreen: true,
  startWithWindows: false,
  mascotDetached: false,
  mascotX: 160,
  mascotY: 180,
  mascotPaused: false,
  soundEnabled: true,
  soundVolume: 0.36,
  soundUi: true,
  soundMascot: true,
  soundNotifications: true,
  soundWater: true,
  soundPrayer: true,
  soundTodo: true,
  soundFocus: true,
  soundMedia: false,
  reducedMotion: false,
  weatherLocation: "Cikarang Utara",
  weatherLocations: [
    {
      id: "home",
      label: "Home",
      subtitle: "Cikarang Utara",
      address: "Perum BCL Blok A34 No. 28, Pandawa 7, Cikarang Utara, Indonesia",
      latitude: -6.264,
      longitude: 107.1858,
      timezone: "Asia/Jakarta",
      isPrimary: true,
      isSensitive: true,
    },
    {
      id: "workplace",
      label: "Workplace",
      subtitle: "Pekayon Jaya, Bekasi Selatan",
      address: "Pekayon Jaya, Bekasi Selatan, Indonesia",
      latitude: -6.265,
      longitude: 106.979,
      timezone: "Asia/Jakarta",
      isPrimary: false,
      isSensitive: false,
    },
  ] as SavedWeatherLocation[],
  weatherSelectedLocationId: "",
  weatherRememberLastSelection: true,
  prayerCity: "Bekasi",
  waterGoalMl: 2400,
  lyricsEnabled: true,
  lyricsAutoLookup: true,
  lyricsPreferSynced: true,
  lyricsAutoScroll: true,
  lyricsFontSize: 12,
  lyricsOffsetMs: 0,
  notchScale: "auto",
  minimalNotch: true,
  liveActivityPill: true,
  globalHotkeyEnabled: true,
  showMascotInNotch: true,
  showDateTime: true,
  notchStyle: "classic",
  floatingTopOffsetPx: 10,
  openTrigger: "hover",
  animationSpeed: "normal",
  ringMode: "auto",
  enabledPages: ["media", "controls", "launcher", "activity", "weather", "todo", "notifications", "device", "focus", "water", "prayer", "shelf"],
  showNotifications: true,
  showMessagePreview: false,
  widgetLeft: "week",
  widgetRight: "weather",
  todoRemindStart: true,
  todoRemindEnd: false,
  todoSnoozeMin: 10,
  weekStartsOn: "monday",
  pomodoroFocusMin: 25,
  pomodoroShortBreakMin: 5,
  pomodoroLongBreakMin: 15,
  waterReminders: true,
  waterBottleMl: 250,
  prayerReminderAtTime: true,
  prayerReminderBefore10m: false,
  prayerSound: false,
  prayerPauseMedia: false,
  prayerShiftMin: 0,
  shelfStartEmpty: false,
  shelfNativeDndEnabled: true,
  clipboardHistoryEnabled: true,
  clipboardMaxItems: 25,
  clipboardRememberRestart: true,
  clipboardPrivateMode: false,
  clipboardSkipSensitive: true,
  clipboardExcludedApps: "",
  clipboardRetentionDays: 30,
  defaultMediaSource: "",
  quickCaptureHotkeyEnabled: true,
  hudVolume: true,
  hudBrightness: true,
  hudCapsLock: true,
  hudBattery: true,
  hudWifi: false,
  hudBluetooth: false,
  adaptiveModeEnabled: true,
  focusModeAutoDetect: true,
  focusModeSuppressLowNotifications: true,
  activityCustomRules: "",
  adaptiveModeOverride: "auto",
  adaptiveOverrideExpiresSec: 0,
  smartSuggestionsEnabled: true,
  notchAccentPreset: "adaptive",
  gamingShowMetricsHud: true,
  focusShowTimerIndicator: true,
  notchAnimationIntensity: "balanced",
  activityTrackingEnabled: true,
  activityPaused: false,
  activityPrivateMode: false,
  activityExcludedApps: "",
  activityIdleTimeoutSec: 180,
  activityRetentionDays: 90,
  activitySyncEnabled: false,
  activityShowInCollapsed: false,
  mascotVisibility: "always",
  mascotPersonality: "friendly",
  mascotReactionsEnabled: true,
  mascotIdleAnimations: true,
  mascotMilestonesEnabled: true,
  mascotWelcomeEnabled: true,
  mascotWelcomeDelaySec: 2,
  mascotWelcomeCustomGreeting: "",
  mascotWelcomeRandom: true,
  mascotFirstLaunchSeen: false,
  lastWelcomeDate: "",
  mascotBubbleEnabled: true,
  mascotTypingMode: "animated",
  mascotTypingSpeed: "normal",
  mascotBubbleDurationSec: 6,
  mascotQuietHoursEnabled: false,
  mascotQuietStartHour: 23,
  mascotQuietEndHour: 7,
  mascotBreakRemindersEnabled: true,
  mascotBreakGlobalMin: 90,
  mascotBreakGamingMin: 120,
  mascotBreakFocusMin: 120,
  mascotBreakAppRules: "",
  mascotBreakSnoozeMin: 15,
  mascotBreakGamingMode: "defer",
  mascotBreakCooldownMin: 30,
  mascotHoverReactions: false,
  gamingSampleIntervalSec: 15,
  gameProfiles: [] as GameProfile[],
  permissions: {
    mediaSessions: true,
    activeWindowMetadata: false,
    systemTelemetry: true,
    clipboardAccess: true,
    fileShelf: true,
    microphone: false,
  },
};

export function isTauriRuntime(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}

async function invokeSafe<T>(cmd: string, args?: Record<string, unknown>, fallback?: T): Promise<T> {
  if (!isTauriRuntime()) {
    if (fallback !== undefined) return fallback;
    throw new Error(`Tauri runtime unavailable for command: ${cmd}`);
  }
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<T>(cmd, args);
}

export const desktopBridge = {
  getCanonicalState: () =>
    invokeSafe<CanonicalDesktopSnapshot>("get_canonical_state", undefined, {
      revision: 0,
      settings: DEFAULT_SETTINGS,
      overlay: {
        mode: "desktop",
        gameModeActive: false,
        gameModeManual: false,
        gameModeReason: null,
        foregroundKind: "desktop",
        foregroundExe: "",
        allowHoverExpand: true,
        clickThroughLocked: false,
        islandVisible: true,
        presence: "normal",
        explicitlySummoned: false,
        activeMode: "idle",
        activityCategory: "unknown",
        activityConfidence: "low",
        appDisplayName: "",
        modeOverride: "auto",
        overrideExpiresSec: 0,
        suggestedMode: null,
        suggestedReason: null,
      },
      userHidden: false,
      pinnedOpen: false,
    }),
  setNotchLocked: (locked: boolean) =>
    invokeSafe<CanonicalDesktopSnapshot>("set_notch_locked", { locked }, {
      revision: 1,
      settings: { ...DEFAULT_SETTINGS, notchLocked: locked },
      overlay: {
        mode: "desktop",
        gameModeActive: false,
        gameModeManual: false,
        gameModeReason: locked ? "Interaction Locked" : null,
        foregroundKind: "desktop",
        foregroundExe: "",
        allowHoverExpand: !locked,
        clickThroughLocked: locked,
        islandVisible: true,
        presence: locked ? "compact" : "normal",
        explicitlySummoned: false,
        activeMode: "idle",
        activityCategory: "unknown",
        activityConfidence: "low",
        appDisplayName: "",
        modeOverride: "auto",
        overrideExpiresSec: 0,
        suggestedMode: null,
        suggestedReason: null,
      },
      userHidden: false,
      pinnedOpen: false,
    }),
  setIslandUserHidden: (hidden: boolean) =>
    invokeSafe<CanonicalDesktopSnapshot>("set_island_user_hidden", { hidden }),
  getSettings: () => invokeSafe<DesktopSettings>("get_settings", undefined, DEFAULT_SETTINGS),
  updateSettings: (patch: DesktopSettings) =>
    invokeSafe<DesktopSettings>("update_settings", { patch }, patch),
  setIslandGeometry: (width: number, height: number, pinned: boolean, topOffset?: number) =>
    invokeSafe<void>("set_island_geometry", { width, height, pinned, topOffset: topOffset ?? 0 }, undefined),
  detachMascot: (x?: number, y?: number) =>
    invokeSafe<[number, number]>("detach_mascot", { x: x ?? null, y: y ?? null }, [x ?? 180, y ?? 180]),
  returnMascotToNotch: () =>
    invokeSafe<void>("return_mascot_to_notch", undefined, undefined),
  claimStartupWelcome: () =>
    invokeSafe<boolean>("claim_startup_welcome", undefined, true),
  triggerMascotPreview: (pose: string, text?: string) =>
    invokeSafe<void>("trigger_mascot_preview", { pose, text: text ?? null }, undefined),
  resizeMascotWindow: (width: number, height: number) =>
    invokeSafe<void>("resize_mascot_window", { width, height }, undefined),
  saveMascotPosition: (x: number, y: number) =>
    invokeSafe<void>("save_mascot_position", { x, y }, undefined),
  moveMascotWindow: (x: number, y: number) =>
    invokeSafe<void>("move_mascot_window", { x, y }, undefined),
  setDockProximity: (near: boolean) =>
    invokeSafe<void>("set_dock_proximity", { near }, undefined),
  openSettingsWindow: (section?: string) =>
    invokeSafe<void>("open_settings_window", { section: section ?? null }, undefined),
  closeSettingsWindow: () =>
    invokeSafe<void>("close_settings_window", undefined, undefined),
  getClipboardHistory: () =>
    invokeSafe<ClipboardEntry[]>("get_clipboard_history", undefined, []),
  copyClipboardItem: (id: string) =>
    invokeSafe<ClipboardEntry[]>("copy_clipboard_item", { id }, []),
  removeClipboardItem: (id: string) =>
    invokeSafe<ClipboardEntry[]>("remove_clipboard_item", { id }, []),
  clearClipboardHistory: (keepPinned?: boolean) =>
    invokeSafe<ClipboardEntry[]>("clear_clipboard_history", { keepPinned: keepPinned ?? false }, []),
  toggleClipboardPin: (id: string) =>
    invokeSafe<ClipboardEntry[]>("toggle_clipboard_pin", { id }, []),
  toggleClipboardFavorite: (id: string) =>
    invokeSafe<ClipboardEntry[]>("toggle_clipboard_favorite", { id }, []),
  getLocalFilePreview: (path: string) =>
    invokeSafe<{ sizeBytes: number; dataUrl: string | null } | null>("get_local_file_preview", { path }, null),
  getShelfMediaPreview: (path: string) =>
    invokeSafe<{
      ok: boolean;
      kind: "image" | "video" | "audio" | "text" | "other";
      mimeType: string;
      sizeBytes: number;
      dataUrl: string | null;
      textSnippet: string | null;
      tooLarge: boolean;
      error: string | null;
    }>("get_shelf_media_preview", { path }, {
      ok: false,
      kind: "other",
      mimeType: "",
      sizeBytes: 0,
      dataUrl: null,
      textSnippet: null,
      tooLarge: false,
      error: "Preview unavailable",
    }),
  openShelfPath: (path: string) =>
    invokeSafe<boolean>("open_shelf_path", { path }, false),
  fetchOpenMeteoDaily: (lat: number, lon: number) =>
    invokeSafe<{ ok: boolean; timezone?: string | null; daily: Array<Record<string, unknown>> }>(
      "fetch_open_meteo_daily",
      { lat, lon },
      { ok: false, daily: [] },
    ),
  fetchOpenMeteoForecast: (lat: number, lon: number, label?: string) =>
    invokeSafe<Record<string, unknown>>(
      "fetch_open_meteo_forecast",
      { lat, lon, label: label ?? null },
      { ok: false },
    ),
  geocodeWeatherLocation: (query: string) =>
    invokeSafe<GeocodedLocationCandidate[]>("geocode_weather_location", { query }, []),
  shelfCollectPaths: (paths: string[]) =>
    invokeSafe<{
      entries: ClipboardEntry[];
      addedCount: number;
      duplicateCount: number;
      rejectedCount: number;
      rejectedReasons: string[];
    }>("shelf_collect_paths", { paths }, {
      entries: [],
      addedCount: 0,
      duplicateCount: 0,
      rejectedCount: paths.length,
      rejectedReasons: ["bridge_unavailable"],
    }),
  shelfCollectText: (text: string) =>
    invokeSafe<{
      entries: ClipboardEntry[];
      addedCount: number;
      duplicateCount: number;
      rejectedCount: number;
      rejectedReasons: string[];
    }>("shelf_collect_text", { text }, {
      entries: [],
      addedCount: 0,
      duplicateCount: 0,
      rejectedCount: 1,
      rejectedReasons: ["bridge_unavailable"],
    }),
  checkShelfAvailability: () =>
    invokeSafe<ClipboardEntry[]>("check_shelf_availability", undefined, []),
  listQuickCaptures: () =>
    invokeSafe<QuickCaptureItem[]>("list_quick_captures", undefined, []),
  getPendingCaptureCount: () =>
    invokeSafe<number>("get_pending_capture_count", undefined, 0),
  upsertQuickCapture: (item: {
    id: string;
    captureType: string;
    text: string;
    project: string;
    scheduledAt?: string | null;
  }) =>
    invokeSafe<QuickCaptureItem>("upsert_quick_capture", {
      id: item.id,
      captureType: item.captureType,
      text: item.text,
      project: item.project,
      scheduledAt: item.scheduledAt ?? null,
    }),
  updateQuickCapture: (item: {
    id: string;
    captureType: string;
    text: string;
    project: string;
    scheduledAt?: string | null;
  }) =>
    invokeSafe<QuickCaptureItem>("update_quick_capture", {
      id: item.id,
      captureType: item.captureType,
      text: item.text,
      project: item.project,
      scheduledAt: item.scheduledAt ?? null,
    }),
  markQuickCaptureSync: (id: string, ok: boolean, remoteId?: string | null, error?: string | null) =>
    invokeSafe<QuickCaptureItem[]>("mark_quick_capture_sync", {
      id,
      ok,
      remoteId: remoteId ?? null,
      error: error ?? null,
    }, []),
  removeQuickCapture: (id: string) =>
    invokeSafe<QuickCaptureItem[]>("remove_quick_capture", { id }, []),
  listGamingSessions: () =>
    invokeSafe<GamingSessionSummary[]>("list_gaming_sessions", undefined, []),
  clearGamingSessions: () =>
    invokeSafe<GamingSessionSummary[]>("clear_gaming_sessions", undefined, []),
  getWorkspaceSnapshot: () =>
    invokeSafe<PublicWorkspaceSnapshot>("get_workspace_snapshot", undefined, {
      monitors: [],
      focusedWindow: null,
      visibleOtherMonitors: [],
      minimizedApps: [],
      windowCountsByApp: {},
      appDurations: [],
      runningAppCount: 0,
      captureLatencyMs: 0,
      capturedAtMs: 0,
      trigger: "fallback",
    }),
  getMonitors: () => invokeSafe<MonitorInfo[]>("get_monitors", undefined, []),
  getNativeMedia: (preferredSource?: string) =>
    invokeSafe<NativeMediaState>(
      "get_native_media",
      { preferredSource: preferredSource ?? null },
      {
        available: false,
        playing: false,
        title: "",
        artist: "",
        album: "",
        sourceApp: "",
        artworkDataUrl: null,
        positionSec: 0,
        durationSec: 0,
        canPlayPause: false,
        canNext: false,
        canPrevious: false,
        canSeek: false,
        sessions: [],
      },
    ),
  sendMediaCommand: (action: "play_pause" | "pause" | "resume" | "next" | "previous", preferredSource?: string) =>
    invokeSafe<boolean>("send_media_command", { action, preferredSource: preferredSource ?? null }, false),
  localTryPlayMedia: (preferredSource?: string) =>
    invokeSafe<boolean>("local_try_play_media", { preferredSource: preferredSource ?? null }, false),
  seekMedia: (positionSec: number, preferredSource?: string) =>
    invokeSafe<boolean>("seek_media", { positionSec, preferredSource: preferredSource ?? null }, false),
  getSystemVolume: () => invokeSafe<[number, boolean]>("get_system_volume", undefined, [50, false]),
  setSystemVolume: (level: number) => invokeSafe<number>("set_system_volume", { level }, level),
  toggleSystemMute: () => invokeSafe<boolean>("toggle_system_mute", undefined, false),
  setSystemMute: (muted: boolean) => invokeSafe<boolean>("set_system_mute", { muted }, muted),
  localLockPc: () => invokeSafe<void>("local_lock_pc", undefined, undefined),
  localTakeScreenshot: () => invokeSafe<string>("local_take_screenshot", undefined, ""),
  aoiVoiceTts: (
    text: string,
    lang?: string,
    voiceId?: string,
    rate?: number,
    responseId?: string,
    clientId?: string,
    conversationId?: string,
  ) =>
    invokeSafe<string>("aoi_voice_tts", {
      text,
      lang: lang ?? "",
      voiceId: voiceId ?? "",
      rate: rate ?? null,
      responseId: responseId ?? null,
      clientId: clientId ?? null,
      conversationId: conversationId ?? null,
    }),
  aoiVoiceTtsStream: (params: {
    streamId: string;
    text: string;
    rate?: number;
    responseId?: string;
    clientId?: string;
    conversationId?: string;
  }) =>
    invokeSafe<boolean>(
      "aoi_voice_tts_stream",
      {
        streamId: params.streamId,
        text: params.text,
        rate: params.rate ?? null,
        responseId: params.responseId ?? null,
        clientId: params.clientId ?? null,
        conversationId: params.conversationId ?? null,
      },
      false,
    ),
  aoiVoiceTtsCancel: (params?: {
    requestId?: string;
    responseId?: string;
    clientId?: string;
    reason?: string;
    playedAudioDurationMs?: number;
  }) =>
    invokeSafe<boolean>(
      "aoi_voice_tts_cancel",
      {
        requestId: params?.requestId ?? null,
        responseId: params?.responseId ?? null,
        clientId: params?.clientId ?? null,
        reason: params?.reason ?? null,
        playedAudioDurationMs: params?.playedAudioDurationMs ?? null,
      },
      false,
    ),
  listenTtsStreamChunk: (
    cb: (chunk: {
      streamId: string;
      requestId?: string;
      pcmB64: string;
      sampleRate: number;
      done: boolean;
      cancelled: boolean;
      error?: string | null;
      voiceId: string;
      provider: string;
      model: string;
      ttfaMs?: number | null;
      httpStatus?: number | null;
    }) => void,
  ) => desktopBridge.listen("friday-tts-stream-chunk", cb),
  aoiVoiceStt: (audioBytes: number[], lang?: string) =>
    invokeSafe<string>("aoi_voice_stt", { audioBytes, lang: lang ?? null }),
  getOverlayState: () =>
    invokeSafe<OverlayPolicyState>("get_overlay_state", undefined, {
      mode: "desktop",
      gameModeActive: false,
      gameModeManual: false,
      gameModeReason: null,
      foregroundKind: "desktop",
      foregroundExe: "",
      allowHoverExpand: true,
      clickThroughLocked: false,
      islandVisible: true,
      presence: "normal",
      explicitlySummoned: false,
      activeMode: "idle",
      activityCategory: "unknown",
      activityConfidence: "low",
      appDisplayName: "",
      modeOverride: "auto",
      overrideExpiresSec: 0,
      suggestedMode: null,
      suggestedReason: null,
    }),
  setGameModeManual: (enabled: boolean) =>
    invokeSafe<OverlayPolicyState>("set_game_mode_manual", { enabled }),
  setAdaptiveModeOverride: (mode: "auto" | AdaptiveMode, durationMin = 0) =>
    invokeSafe<OverlayPolicyState>(
      "set_adaptive_mode_override",
      { mode, durationMin },
      {
        mode: mode === "gaming" ? "game_mode" : "desktop",
        gameModeActive: mode === "gaming",
        gameModeManual: mode === "gaming",
        gameModeReason: mode === "gaming" ? "Manual Game Mode" : null,
        foregroundKind: "desktop",
        foregroundExe: "",
        allowHoverExpand: mode !== "gaming",
        clickThroughLocked: mode === "gaming",
        islandVisible: true,
        presence: mode === "gaming" ? "compact" : "normal",
        explicitlySummoned: false,
        activeMode: mode === "auto" ? "idle" : mode,
        activityCategory: mode === "gaming" ? "gaming" : "general",
        activityConfidence: "high",
        appDisplayName: "",
        modeOverride: mode,
        overrideExpiresSec: mode === "auto" || durationMin === 0 ? 0 : Math.floor(Date.now() / 1000) + durationMin * 60,
        suggestedMode: null,
        suggestedReason: null,
      },
    ),
  setIslandFocusable: (focusable: boolean) =>
    invokeSafe<void>("set_island_focusable", { focusable }, undefined),
  setOverlayTransientActivity: (active: boolean) =>
    invokeSafe<void>("set_overlay_transient_activity", { active }, undefined),
  clearExplicitSummon: () => invokeSafe<void>("clear_explicit_summon", undefined, undefined),
  getGpuResourceStatus: () =>
    invokeSafe<GpuResourceStatus>("get_gpu_resource_status", undefined, {
      profile: "normal_desktop",
      thermalState: "normal",
      pressureState: "healthy",
      recommendedSttDevice: "cuda",
      allowGpuPartials: true,
      shouldUnloadGpuVram: false,
      reason: "Preview mode",
      gpuAvailable: false,
      gpuName: "Unavailable",
      gpuTempC: null,
      gpuUtilPct: null,
      vramUsedMb: null,
      vramFreeMb: null,
      vramTotalMb: null,
      powerDrawW: null,
      powerLimitW: null,
      fanSpeedPct: null,
      thermalSlowdown: false,
      cpuPercent: 0,
    }),
  unloadSttGpuVram: (reason?: string) =>
    invokeSafe<boolean>("unload_stt_gpu_vram", { reason: reason ?? "user_requested" }, false),
  getActivityLiveStatus: () =>
    invokeSafe<ActivityLiveStatus>("get_activity_live_status", undefined, {
      trackingEnabled: true,
      paused: false,
      privateMode: false,
      isIdle: false,
      currentAppId: null,
      currentDisplayName: "",
      currentCategory: "unknown",
      currentRole: "application",
      currentMode: "idle",
      currentSessionSec: 0,
      todayActiveMs: 0,
      topApps: [],
      syncState: {
        lastSyncedTsMs: 0,
        lastSyncAttemptMs: 0,
        lastSyncOk: false,
        lastSyncError: null,
        pendingEvents: 0,
        pendingSessions: 0,
      },
    }),
  getActivityDailySummary: (date?: string) =>
    invokeSafe<DailyActivitySummary>("get_activity_daily_summary", { date: date ?? null }, {
      date: date ?? new Date().toISOString().slice(0, 10),
      tzOffsetMin: 420,
      totalActiveMs: 0,
      totalIdleMs: 0,
      gamingMs: 0,
      productivityMs: 0,
      mediaMs: 0,
      communicationMs: 0,
      otherMs: 0,
      sessionCount: 0,
      firstActivityMs: null,
      lastActivityMs: null,
      longestSessionApp: null,
      longestSessionMs: 0,
      apps: [],
      categoryMs: {},
      insights: [],
      provenanceSessionIds: [],
    }),
  getActivityTimeline: (date?: string) =>
    invokeSafe<ActivitySession[]>("get_activity_timeline", { date: date ?? null }, []),
  listActivityMappings: () =>
    invokeSafe<AppIdentityMapping[]>("list_activity_mappings", undefined, []),
  upsertActivityMapping: (mapping: AppIdentityMapping) =>
    invokeSafe<AppIdentityMapping[]>("upsert_activity_mapping", { mapping }, [mapping]),
  clearActivityHistory: () =>
    invokeSafe<void>("clear_activity_history", undefined, undefined),
  exportActivityJson: () =>
    invokeSafe<string>("export_activity_json", undefined, "{}"),
  syncActivityNow: () =>
    invokeSafe<{ ok: boolean; insertedEvents: number; upsertedSessions: number; error?: string | null }>(
      "sync_activity_now",
      undefined,
      { ok: false, insertedEvents: 0, upsertedSessions: 0, error: "Preview mode" },
    ),
  getActivityRangeSummary: (date?: string, rangeKind: "day" | "week" | "month" = "week") =>
    invokeSafe<RangeActivitySummary>("get_activity_range_summary", { date: date ?? null, rangeKind }, {
      anchorDate: date ?? new Date().toISOString().slice(0, 10),
      rangeKind,
      tzOffsetMin: 420,
      totalActiveMs: 0,
      totalIdleMs: 0,
      gamingMs: 0,
      productivityMs: 0,
      mediaMs: 0,
      communicationMs: 0,
      otherMs: 0,
      sessionCount: 0,
      switchCount: 0,
      longestSessionApp: null,
      longestSessionMs: 0,
      apps: [],
      categoryMs: {},
      dailyTrend: [],
      facts: [],
      inferences: [],
      provenanceSessionIds: [],
    }),
  getActivityAppIcon: (appId: string) =>
    invokeSafe<string | null>("get_activity_app_icon", { appId }, null),
  listActivityWorkflows: () =>
    invokeSafe<WorkflowRecord[]>("list_activity_workflows", undefined, []),
  updateActivityWorkflow: (
    workflowId: string,
    status: "suggested" | "confirmed" | "rejected",
    name?: string,
    projectName?: string,
  ) =>
    invokeSafe<WorkflowRecord[]>(
      "update_activity_workflow",
      { workflowId, status, name: name ?? null, projectName: projectName ?? null },
      [],
    ),
  getActivityJournal: (date?: string) =>
    invokeSafe<DailyJournalEntry>("get_activity_journal", { date: date ?? null }, {
      date: date ?? new Date().toISOString().slice(0, 10),
      summary: {
        date: date ?? new Date().toISOString().slice(0, 10),
        tzOffsetMin: 420,
        totalActiveMs: 0,
        totalIdleMs: 0,
        gamingMs: 0,
        productivityMs: 0,
        mediaMs: 0,
        communicationMs: 0,
        otherMs: 0,
        sessionCount: 0,
        apps: [],
        categoryMs: {},
        insights: [],
        longestSessionMs: 0,
        provenanceSessionIds: [],
      },
      notableTransitions: [],
      confirmedProjects: [],
      annotation: { date: date ?? new Date().toISOString().slice(0, 10), note: "", projectTags: [], updatedAtMs: 0 },
      factualRecap: [],
    }),
  saveActivityJournalNote: (date: string, note: string, projectTags: string[]) =>
    invokeSafe<JournalAnnotation>(
      "save_activity_journal_note",
      { date, note, projectTags },
      { date, note, projectTags, updatedAtMs: Date.now() },
    ),
  getActivityProactiveSuggestion: () =>
    invokeSafe<ProactiveSuggestion | null>("get_activity_proactive_suggestion", undefined, null),
  getLauncherIntelligence: () =>
    invokeSafe<LauncherIntelligenceSnapshot>("get_launcher_intelligence", undefined, {
      hasSufficientHistory: false,
      totalSessions: 0,
      totalActiveMs: 0,
      currentAppId: null,
      currentCategory: "unknown",
      activeMode: "idle",
      apps: [],
      workflows: [],
      computedAtMs: 0,
      computeMs: 0,
      cacheHit: false,
    }),
  voiceSttHealth: () =>
    invokeSafe<SttHealthStatus>("voice_stt_health", undefined, {
      available: false,
      ready: false,
      loading: false,
      profile: "balanced",
      model: "",
      device: "cpu",
      computeType: "",
      error: "Preview mode",
    }),
  voiceSttSetProfile: (profile: string) =>
    invokeSafe<void>("voice_stt_set_profile", { profile }, undefined),
  voiceDaemonHealth: () =>
    invokeSafe<{
      reachable: boolean;
      daemonVersion: string;
      daemonBootId?: string;
      voiceProvider?: string;
      sttProvider?: string;
      ttsProvider?: string;
      geminiVoiceStatus?: string;
      deepgramConnected?: boolean;
      state: string;
      runtimeInitialized: boolean;
      micConnected: boolean;
      audioFramesArriving: boolean;
      wakeModelInitialized: boolean;
      wakeInferenceActive?: boolean;
      wakeDetectionOperational: boolean;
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
      policyReason: string;
      micOpen: boolean;
      micMuted: boolean;
      privacyPaused: boolean;
      privacyPauseReason: string;
      kwsReady: boolean;
      asrReady: boolean;
      ttsPrimary: string;
      wakeEnabled: boolean;
      micEnabled: boolean;
      deviceName: string;
      sampleRate: number;
      captureChannels: number;
      activeChannels: number[];
      rmsDb: number;
      peakDb: number;
      clippingCount: number;
      fullDuplexMode: string;
      lastFailureReason: string | null;
    }>("voice_daemon_health", undefined, {
      reachable: false,
      daemonVersion: "",
      daemonBootId: "",
      state: "unavailable",
      runtimeInitialized: false,
      micConnected: false,
      audioFramesArriving: false,
      wakeModelInitialized: false,
      wakeInferenceActive: false,
      wakeDetectionOperational: false,
      recoveryState: "RECOVERY_FAILED",
      targetSubsystem: null,
      failureDiagnosis: "",
      recoveryAttempts: 0,
      nextRetryInMs: null,
      audioCondition: "",
      captureThreadState: "stopped",
      inferenceThreadState: "stopped",
      deviceState: "unknown",
      frameSeq: 0,
      processedSeq: 0,
      inferenceSeq: 0,
      lastFrameAgeMs: null,
      lastProcessedAgeMs: null,
      lastInferenceAgeMs: null,
      bufferOccupancy: 0,
      droppedFrames: 0,
      bufferOverruns: 0,
      processingLatencyMs: 0,
      preferredDeviceMissing: false,
      policyReason: "offline",
      micOpen: false,
      micMuted: false,
      privacyPaused: false,
      privacyPauseReason: "",
      kwsReady: false,
      asrReady: false,
      ttsPrimary: "none",
      wakeEnabled: false,
      micEnabled: false,
      deviceName: "",
      sampleRate: 16000,
      captureChannels: 1,
      activeChannels: [],
      rmsDb: -96,
      peakDb: -96,
      clippingCount: 0,
      fullDuplexMode: "degraded_half_duplex",
      lastFailureReason: null,
    }),
  voiceDaemonStatus: () =>
    invokeSafe<Record<string, unknown> | null>("voice_daemon_status", undefined, null),
  voiceDaemonDiagnosticTest: (durationS = 2.5) =>
    invokeSafe<{
      ok: boolean;
      duration_s: number;
      runtime_initialized: boolean;
      mic_connected: boolean;
      audio_frames_arriving: boolean;
      frames_observed: number;
      wake_model_initialized: boolean;
      wake_detection_operational: boolean;
      wake_detected_during_test: boolean;
      wake_phrase: string;
      device_name: string;
      sample_rate: number;
      capture_channels: number;
      active_channels: number[];
      avg_rms_db: number;
      peak_db: number;
      clipping_delta: number;
      verdict: string;
      guidance: string;
      audio_retained: boolean;
    } | null>("voice_daemon_diagnostic_test", { durationS }, null),
  voiceDaemonEnsureStarted: () =>
    invokeSafe<boolean>("voice_daemon_ensure_started", undefined, false),
  voiceDaemonStop: () =>
    invokeSafe<void>("voice_daemon_stop", undefined, undefined),
  voicePrivacyProbe: () =>
    invokeSafe<{
      gameModeActive: boolean;
      discordVoiceActive: boolean;
      gameMicActive: boolean;
      activeMicApp: string | null;
      shouldPause: boolean;
      reason: string;
    }>("voice_privacy_probe", undefined, {
      gameModeActive: false,
      discordVoiceActive: false,
      gameMicActive: false,
      activeMicApp: null,
      shouldPause: false,
      reason: "",
    }),
  voiceDaemonDevices: () =>
    invokeSafe<
      Array<{ index: number; name: string; channels: number; sampleRate: number; isDefault: boolean }>
    >("voice_daemon_devices", undefined, []),
  voiceDaemonCommand: (path: string, body?: Record<string, unknown>) =>
    invokeSafe<Record<string, unknown>>("voice_daemon_command", { path, body: body ?? {} }, {}),
  voiceDaemonTts: (text: string, voiceId?: string, rate?: number) =>
    invokeSafe<string | null>("voice_daemon_tts", { text, voiceId: voiceId ?? null, rate: rate ?? null }, null),
  voiceDaemonSetStream: (enabled: boolean) =>
    invokeSafe<void>("voice_daemon_set_stream", { enabled }, undefined),
  voiceDaemonTriggerRecovery: (target: "auto" | "capture" | "detector" = "auto", reason = "manual_trigger") =>
    invokeSafe<Record<string, unknown>>("voice_daemon_trigger_recovery", { target, reason }, {}),
  listenVoiceDaemonEvent: (cb: (evt: Record<string, unknown>) => void) =>
    desktopBridge.listen<Record<string, unknown>>("voice-daemon-event", cb),
  voiceSttTranscribe: (
    audioInput: number[] | string,
    opts?: { lang?: string; hotwords?: string; prompt?: string; isPartial?: boolean },
  ) =>
    invokeSafe<SttTranscribeResult>("voice_stt_transcribe", {
      audioBytes: Array.isArray(audioInput) ? audioInput : null,
      audioB64: typeof audioInput === "string" ? audioInput : null,
      lang: opts?.lang ?? null,
      hotwords: opts?.hotwords ?? null,
      prompt: opts?.prompt ?? null,
      isPartial: opts?.isPartial ?? false,
    }),
  getQuickControls: () =>
    invokeSafe<QuickControlsState>("get_quick_controls", undefined, {
      volume: 50,
      muted: false,
      brightnessSupported: false,
      brightness: null,
      wifiAvailable: false,
      wifiConnected: false,
      wifiSsid: null,
      ethernetConnected: false,
      ethernetName: null,
      bluetoothAvailable: false,
      bluetoothEnabled: false,
      bluetoothDevices: [],
      powerPlan: "Balanced",
      powerPlanGuid: "",
      powerPlans: [],
      batteryPresent: false,
      batteryPercent: null,
      acOnline: true,
    }),
  setBrightness: (level: number) => invokeSafe<number>("set_brightness", { level }, level),
  setWindowsPowerPlan: (plan: string) => invokeSafe<string>("set_windows_power_plan", { plan }, plan),
  openWindowsSettings: (uri: string) => invokeSafe<void>("open_windows_settings", { uri }, undefined),
  getLyrics: (title: string, artist: string, album?: string, durationSec?: number) =>
    invokeSafe<LyricsResult>(
      "get_lyrics",
      {
        title,
        artist,
        album: album ?? null,
        durationSec: durationSec ? Math.round(durationSec) : null,
      },
      {
        found: false,
        trackName: title,
        artistName: artist,
        albumName: album ?? "",
        syncedLyrics: null,
        plainLyrics: null,
        instrumental: false,
        source: "LRCLIB",
        cached: false,
        fetchedAtSec: 0,
      },
    ),
  getLocalDeviceMetrics: () =>
    invokeSafe<LocalDeviceMetrics>("get_local_device_metrics", undefined, {
      deviceName: "This PC",
      osName: "Windows",
      cpuBrand: "Local CPU",
      cpuPercent: 0,
      cpuTempC: null,
      ramUsedGb: 0,
      ramTotalGb: 0,
      ramPercent: 0,
      gpu: { available: false, name: "Unavailable" },
      disks: [],
      battery: { present: false, charging: true, statusLabel: "AC Power" },
      networkOnline: true,
      netRxKbps: 0,
      netTxKbps: 0,
      fullscreenActive: false,
    }),
  getProcessDiagnostics: (filter?: string, limit = 10) =>
    invokeSafe<{
      totalProcessCount: number;
      topMemory: Array<{
        name: string;
        displayName: string;
        processCount: number;
        memoryMb: number;
        cpuPercent: number;
      }>;
      topCpu: Array<{
        name: string;
        displayName: string;
        processCount: number;
        memoryMb: number;
        cpuPercent: number;
      }>;
      matchedGroup: {
        name: string;
        displayName: string;
        processCount: number;
        memoryMb: number;
        cpuPercent: number;
      } | null;
      filter: string | null;
    }>("get_process_diagnostics", { filter: filter ?? null, limit }, {
      totalProcessCount: 0,
      topMemory: [],
      topCpu: [],
      matchedGroup: null,
      filter: filter ?? null,
    }),
  getStartupApps: () =>
    invokeSafe<{
      count: number;
      items: Array<{ name: string; command: string; source: string }>;
    }>("get_startup_apps", undefined, { count: 0, items: [] }),
  localLaunchApp: (query: string, folderArg?: string) =>
    invokeSafe<{
      ok: boolean;
      status: string;
      message: string;
      capabilityId: string;
      provider: string;
      resolvedTarget?: string | null;
      candidates: Array<{ id: string; displayName: string; targetPath: string }>;
      resolveMs: number;
      execMs: number;
      totalMs: number;
    }>("local_launch_app", { query, folderArg: folderArg ?? null }),
  localLaunchAppById: (appId: string) =>
    invokeSafe<{
      ok: boolean;
      status: string;
      message: string;
      capabilityId: string;
      provider: string;
      resolvedTarget?: string | null;
      candidates: Array<{ id: string; displayName: string; targetPath: string }>;
      resolveMs: number;
      execMs: number;
      totalMs: number;
    }>("local_launch_app_by_id", { appId }),
  localListPinnedApps: () =>
    invokeSafe<string[]>("local_list_pinned_apps", undefined, []),
  localTogglePinApp: (appId: string) =>
    invokeSafe<string[]>("local_toggle_pin_app", { appId }, []),
  localOpenUrl: (url: string) =>
    invokeSafe<{
      ok: boolean;
      status: string;
      message: string;
      capabilityId: string;
      provider: string;
      resolveMs: number;
      execMs: number;
      totalMs: number;
    }>("local_open_url", { url }),
  localOpenAppUri: (uri: string) =>
    invokeSafe<{
      ok: boolean;
      status: string;
      message: string;
      capabilityId: string;
      provider: string;
      resolvedTarget?: string | null;
      resolveMs: number;
      execMs: number;
      totalMs: number;
    }>("local_open_app_uri", { uri }, {
      ok: false,
      status: "unavailable",
      message: "Desktop runtime unavailable",
      capabilityId: "local.open_app_uri",
      provider: "native_local",
      resolvedTarget: null,
      resolveMs: 0,
      execMs: 0,
      totalMs: 0,
    }),
  localListRegisteredProtocols: () =>
    invokeSafe<string[]>("local_list_registered_protocols", undefined, []),
  localWordAction: (params: {
    action: "ensure_open" | "create_doc" | "write_text" | "read_content" | "save_doc";
    text?: string;
    fileName?: string;
    replace?: boolean;
  }) =>
    invokeSafe<{
      ok: boolean;
      action: string;
      verified: boolean;
      status: string;
      message: string;
      documentName?: string | null;
      filePath?: string | null;
      contentPreview?: string | null;
      blocker?: string | null;
      totalMs: number;
    }>("local_word_action", {
      action: params.action,
      text: params.text ?? null,
      fileName: params.fileName ?? null,
      replace: params.replace ?? false,
    }, {
      ok: false,
      action: params.action,
      verified: false,
      status: "unavailable",
      message: "Desktop runtime unavailable",
      documentName: null,
      filePath: null,
      contentPreview: null,
      blocker: "runtime_unavailable",
      totalMs: 0,
    }),
  localSpotifyPlay: (params: {
    query: string;
    uri?: string;
    autoTriggerPlay?: boolean;
    searchOnly?: boolean;
    artist?: string;
    trackHint?: string;
    selectedTitle?: string;
  }) =>
    invokeSafe<{
      ok: boolean;
      openedInApp: boolean;
      playbackVerified: boolean;
      status: string;
      message: string;
      uri: string;
      observedTitle?: string | null;
      observedArtist?: string | null;
      windowIdentity?: string | null;
      searchQuery?: string | null;
      executionMethod?: string;
      candidates?: Array<{
        title: string;
        artist: string;
        album?: string;
        durationLabel?: string;
        versionTag?: string;
        controlName?: string;
        source?: string;
        score?: number;
      }>;
      selectedTrack?: {
        title: string;
        artist: string;
        versionTag?: string;
        controlName?: string;
        source?: string;
      } | null;
      playbackState?: string;
      playbackDispatchResult?: string | null;
      gsmtcVerificationResult?: string | null;
      needsOcrFallback?: boolean;
      failedStage?: string | null;
      totalMs: number;
    }>("local_spotify_play", {
      query: params.query,
      uri: params.uri ?? null,
      autoTriggerPlay: params.autoTriggerPlay ?? !params.searchOnly,
      searchOnly: params.searchOnly ?? false,
      artist: params.artist ?? null,
      trackHint: params.trackHint ?? null,
      selectedTitle: params.selectedTitle ?? null,
    }, {
      ok: false,
      openedInApp: false,
      playbackVerified: false,
      status: "unavailable",
      message: "Desktop runtime unavailable",
      uri: params.uri || `spotify:search:${params.query}`,
      observedTitle: null,
      observedArtist: null,
      playbackState: "failed",
      executionMethod: "unavailable",
      candidates: [],
      needsOcrFallback: false,
      totalMs: 0,
    }),
  localBrowserHotkey: (targetApp: string, keys: string[]) =>
    invokeSafe<{
      ok: boolean;
      verified: boolean;
      status: string;
      message: string;
      targetWindow?: string | null;
      totalMs: number;
    }>("local_browser_hotkey", { targetApp, keys }, {
      ok: false,
      verified: false,
      status: "unavailable",
      message: "Desktop runtime unavailable",
      targetWindow: null,
      totalMs: 0,
    }),
  desktopCancelInputLease: () =>
    invokeSafe<boolean>("desktop_cancel_input_lease", undefined, false),
  localDesktopFocusWindow: (appQuery: string) =>
    invokeSafe<{
      ok: boolean;
      verified: boolean;
      status: string;
      message: string;
      targetWindow?: string | null;
      totalMs: number;
    }>("local_desktop_focus_window", { appQuery }, {
      ok: false,
      verified: false,
      status: "unavailable",
      message: "Desktop runtime unavailable",
      targetWindow: null,
      totalMs: 0,
    }),
  localDesktopTypeText: (text: string, targetApp?: string) =>
    invokeSafe<{
      ok: boolean;
      verified: boolean;
      status: string;
      message: string;
      targetWindow?: string | null;
      totalMs: number;
    }>("local_desktop_type_text", { text, targetApp: targetApp ?? null }, {
      ok: false,
      verified: false,
      status: "unavailable",
      message: "Desktop runtime unavailable",
      targetWindow: null,
      totalMs: 0,
    }),
  openDesktopWorkspace: (params?: {
    mode?: "observe" | "assist" | "direct_control";
    targetKind?: "monitor" | "all" | "window";
    targetId?: string;
  }) =>
    invokeSafe<import("../types").CaptureSessionStatus>("open_desktop_workspace", {
      mode: params?.mode ?? "observe",
      targetKind: params?.targetKind ?? "monitor",
      targetId: params?.targetId ?? "primary",
    }),
  closeDesktopWorkspace: () =>
    invokeSafe<import("../types").CaptureSessionStatus>("close_desktop_workspace"),
  desktopListMonitorsDetailed: () =>
    invokeSafe<import("../types").MonitorSummary>("desktop_list_monitors_detailed", undefined, {
      monitors: [],
      virtualDesktop: { x: 0, y: 0, width: 1920, height: 1080 },
      primaryMonitorId: "",
      captureLatencyMs: 0,
    }),
  desktopListWindowsDetailed: () =>
    invokeSafe<import("../types").DetailedWindowInfo[]>("desktop_list_windows_detailed", undefined, []),
  desktopManageWindow: (params: {
    hwnd?: number;
    query?: string;
    action: string;
    targetMonitor?: string;
    snap?: string;
    x?: number;
    y?: number;
    width?: number;
    height?: number;
  }) =>
    invokeSafe<import("../types").WindowActionResult>("desktop_manage_window", {
      hwnd: params.hwnd ?? null,
      query: params.query ?? null,
      action: params.action,
      targetMonitor: params.targetMonitor ?? null,
      snap: params.snap ?? null,
      x: params.x ?? null,
      y: params.y ?? null,
      width: params.width ?? null,
      height: params.height ?? null,
    }, {
      ok: false,
      verified: false,
      action: params.action,
      status: "unavailable",
      message: "Desktop runtime unavailable",
      hwnd: params.hwnd ?? null,
      windowTitle: null,
      monitorId: null,
      monitorLabel: null,
      bounds: null,
      minimized: false,
      maximized: false,
      durationMs: 0,
    }),
  desktopInspectUi: (params?: { hwnd?: number; query?: string; maxNodes?: number }) =>
    invokeSafe<import("../types").UiInspectResult>("desktop_inspect_ui", {
      hwnd: params?.hwnd ?? null,
      query: params?.query ?? null,
      maxNodes: params?.maxNodes ?? 80,
    }, {
      ok: false,
      hwnd: 0,
      windowTitle: "",
      rectFingerprint: "",
      windowBounds: [0, 0, 0, 0],
      elementCount: 0,
      elements: [],
      truncated: false,
      durationMs: 0,
      error: "Desktop runtime unavailable",
    }),
  desktopClickElement: (params: {
    hwnd?: number;
    query?: string;
    elementNameOrId: string;
    expectedFingerprint?: string;
  }) =>
    invokeSafe<import("../types").DirectInputResult>("desktop_click_element", {
      hwnd: params.hwnd ?? null,
      query: params.query ?? null,
      elementNameOrId: params.elementNameOrId,
      expectedFingerprint: params.expectedFingerprint ?? null,
    }, {
      ok: false,
      verified: false,
      status: "unavailable",
      message: "Desktop runtime unavailable",
      physicalX: null,
      physicalY: null,
      blockedReason: "runtime_unavailable",
      durationMs: 0,
    }),
  desktopConfigureCapture: (params: {
    authorized: boolean;
    mode: "idle" | "observe" | "assist" | "direct_control";
    targetKind: "monitor" | "all" | "window";
    targetId: string;
    maxWidth?: number;
  }) =>
    invokeSafe<import("../types").CaptureSessionStatus>("desktop_configure_capture", {
      authorized: params.authorized,
      mode: params.mode,
      targetKind: params.targetKind,
      targetId: params.targetId,
      maxWidth: params.maxWidth ?? null,
    }),
  desktopCaptureStatus: () =>
    invokeSafe<import("../types").CaptureSessionStatus>("desktop_capture_status"),
  desktopStopCapture: () =>
    invokeSafe<import("../types").CaptureSessionStatus>("desktop_stop_capture"),
  desktopCaptureFrame: (params?: {
    overrideKind?: "monitor" | "all" | "window";
    overrideTarget?: string;
    maxWidthOverride?: number;
    force?: boolean;
  }) =>
    invokeSafe<import("../types").DesktopFrameResponse>("desktop_capture_frame", {
      overrideKind: params?.overrideKind ?? null,
      overrideTarget: params?.overrideTarget ?? null,
      maxWidthOverride: params?.maxWidthOverride ?? null,
      force: params?.force ?? false,
    }),
  desktopDispatchInput: (request: {
    action: "click" | "double_click" | "right_click" | "move" | "drag" | "scroll" | "key_tap" | "hotkey" | "type_text";
    x?: number;
    y?: number;
    endX?: number;
    endY?: number;
    steps?: number;
    scrollDelta?: number;
    text?: string;
    keys?: string[];
    expectedHwnd?: number;
    expectedFingerprint?: string;
    directControlAuthorized: boolean;
  }) =>
    invokeSafe<import("../types").DirectInputResult>("desktop_dispatch_input", {
      request: {
        action: request.action,
        x: request.x ?? null,
        y: request.y ?? null,
        endX: request.endX ?? null,
        endY: request.endY ?? null,
        steps: request.steps ?? null,
        scrollDelta: request.scrollDelta ?? null,
        text: request.text ?? null,
        keys: request.keys ?? null,
        expectedHwnd: request.expectedHwnd ?? null,
        expectedFingerprint: request.expectedFingerprint ?? null,
        directControlAuthorized: request.directControlAuthorized,
      },
    }, {
      ok: false,
      verified: false,
      status: "unavailable",
      message: "Desktop runtime unavailable",
      physicalX: null,
      physicalY: null,
      blockedReason: "runtime_unavailable",
      durationMs: 0,
    }),
  listenDesktopCaptureStatus: (cb: (status: import("../types").CaptureSessionStatus) => void) =>
    desktopBridge.listen<import("../types").CaptureSessionStatus>("desktop-capture-status-changed", cb),
  localOpenFolder: (folder: string) =>
    invokeSafe<{
      ok: boolean;
      status: string;
      message: string;
      capabilityId: string;
      provider: string;
      resolveMs: number;
      execMs: number;
      totalMs: number;
    }>("local_open_folder", { folder }),
  localListApps: (query?: string) =>
    invokeSafe<AppRegistryEntry[]>("local_list_apps", { query: query ?? null }, []),
  localRefreshApps: () => invokeSafe<AppRegistryEntry[]>("local_refresh_apps", undefined, []),
  localGetRegistryStatus: () =>
    invokeSafe<RegistryStatus>("local_get_registry_status", undefined, {
      totalApps: 0,
      bySource: {},
      indexing: false,
      lastRefreshedSec: 0,
      loadedFromCache: false,
      customDirs: [],
      customEntries: [],
    }),
  localAddCustomApp: (displayName: string, targetPath: string, aliases: string[]) =>
    invokeSafe<RegistryStatus>("local_add_custom_app", { displayName, targetPath, aliases }),
  localRemoveCustomApp: (id: string) => invokeSafe<RegistryStatus>("local_remove_custom_app", { id }),
  localAddCustomDir: (dirPath: string) => invokeSafe<RegistryStatus>("local_add_custom_dir", { dirPath }),
  localRemoveCustomDir: (dirPath: string) => invokeSafe<RegistryStatus>("local_remove_custom_dir", { dirPath }),
  localAddAlias: (appId: string, alias: string) => invokeSafe<RegistryStatus>("local_add_alias", { appId, alias }),
  localGetAppIcon: (appId: string) => invokeSafe<string | null>("local_get_app_icon", { appId }, null),
  localListWindows: () =>
    invokeSafe<Array<{ hwnd: number; pid: number; title: string; exePath: string; exeName: string; minimized: boolean }>>(
      "local_list_windows",
      undefined,
      [],
    ),
  localCloseApp: (query: string) =>
    invokeSafe<{ ok: boolean; status: string; message: string; totalMs: number }>("local_close_app", { query }),
  localGetAuditLog: () =>
    invokeSafe<
      Array<{
        timestampSec: number;
        intent: string;
        tier: number;
        provider: string;
        capabilityId: string;
        status: string;
        resolveMs: number;
        execMs: number;
        totalMs: number;
        detail: string;
      }>
    >("local_get_audit_log", undefined, []),
  aoiPingVps: () =>
    invokeSafe<VpsHealthPing>("aoi_ping_vps", undefined, {
      online: false,
      latencyMs: 0,
      error: "Preview mode",
    }),
  getNetworkHealthSnapshot: () =>
    invokeSafe<NetworkHealthSnapshot>("get_network_health_snapshot", undefined, {
      state: "unknown",
      stateLabel: "Checking",
      severity: "normal",
      gatewayIp: null,
      gateway: { target: "gateway", sent: 0, succeeded: 0, failed: 0, consecutiveFailures: 0, consecutiveSuccesses: 0, packetLossPct: 0, lastProbeMs: 0, lastSuccessMs: 0 },
      publicTargets: [],
      dns: { target: "cloudflare.com", sent: 0, succeeded: 0, failed: 0, consecutiveFailures: 0, consecutiveSuccesses: 0, packetLossPct: 0, lastProbeMs: 0, lastSuccessMs: 0 },
      https: { target: "https", sent: 0, succeeded: 0, failed: 0, consecutiveFailures: 0, consecutiveSuccesses: 0, packetLossPct: 0, lastProbeMs: 0, lastSuccessMs: 0 },
      avgRttMs: null,
      jitterMs: null,
      packetLossPct: 0,
      icmpFiltered: false,
      lastProbeMs: 0,
      lastSuccessMs: 0,
      stale: true,
      dailyAvailabilityPct: 100,
      activeIncident: null,
      recentIncidents: [],
      rollups: [],
      monitoringIntervalSec: 10,
    }),
  getSystemHealthDiagnostics: () =>
    invokeSafe<SystemHealthDiagnostics>("get_system_health_diagnostics", undefined, {
      monitoringActive: false,
      probeCount: 0,
      probeErrorCount: 0,
      lastProbeExecMs: 0,
      samplingIntervalSec: 10,
      activeIncidentCount: 0,
      totalIncidentCount: 0,
      fridayProcessRamMb: 0,
      storageTotalKb: 0,
      recentEvents: [],
      lastError: null,
    }),
  runNetworkProbeNow: () =>
    invokeSafe<NetworkHealthSnapshot | null>("run_network_probe_now", undefined, null),
  listenNetworkHealthChanged: (cb: (snap: NetworkHealthSnapshot) => void) =>
    desktopBridge.listen<NetworkHealthSnapshot>("network-health-changed", cb),
  listenSystemHealthEvent: (cb: (ev: SystemHealthEvent) => void) =>
    desktopBridge.listen<SystemHealthEvent>("system-health-event", cb),
  getDeviceIdentity: () =>
    invokeSafe<{
      deviceId: string;
      deviceName: string;
      operatingSystem: "windows" | "linux" | "macos" | string;
      architecture: string;
      hostname: string;
      clientType: string;
    }>("get_device_identity", undefined, {
      deviceId: "windows-desktop",
      deviceName: "Windows Desktop",
      operatingSystem: "windows",
      architecture: "x86_64",
      hostname: "windows-desktop",
      clientType: "friday_notch",
    }),
  aoiGet: <T = Record<string, unknown>>(path: string) => invokeSafe<T>("aoi_get", { path }),
  aoiPost: <T = Record<string, unknown>>(path: string, payload: Record<string, unknown>) =>
    invokeSafe<T>("aoi_post", { path, payload }),
  aoiDelete: <T = Record<string, unknown>>(path: string) => invokeSafe<T>("aoi_delete", { path }),
  aoiUploadBytes: <T = Record<string, unknown>>(path: string, bytes: number[], mimeType: string) =>
    invokeSafe<T>("aoi_upload_bytes", { path, bytes, mimeType }),
  aoiDownloadBeamItem: (itemId: string, filename: string, copyToClipboard = true) =>
    invokeSafe<string>("aoi_download_beam_item", { itemId, filename, copyToClipboard }),
  aoiUploadLocalFile: <T = Record<string, unknown>>(filePath: string) =>
    invokeSafe<T>("aoi_upload_local_file", { filePath }),
  aoiChatStream: (
    requestId: string,
    messages: AoiChatMessage[],
    conversationId?: string,
    attachments?: AoiChatAttachment[],
    clientSurface: "desktop_notch" | "desktop_mascot" = "desktop_notch",
    voiceMode = false,
  ) =>
    invokeSafe<void>("aoi_chat_stream", {
      requestId,
      messages,
      conversationId: conversationId ?? null,
      attachments: attachments && attachments.length > 0 ? attachments : null,
      clientSurface,
      voiceMode,
    }),
  startWindowDragging: async () => {
    if (!isTauriRuntime()) return;
    const { getCurrentWindow } = await import("@tauri-apps/api/window");
    await getCurrentWindow().startDragging();
  },
  getOuterPosition: async (): Promise<{ x: number; y: number } | null> => {
    if (!isTauriRuntime()) return null;
    const { getCurrentWindow } = await import("@tauri-apps/api/window");
    const pos = await getCurrentWindow().outerPosition();
    return { x: pos.x, y: pos.y };
  },
  listen: async <T = unknown>(eventName: string, handler: (payload: T) => void): Promise<() => void> => {
    if (!isTauriRuntime()) return () => {};
    const { listen } = await import("@tauri-apps/api/event");
    return listen<T>(eventName, (ev) => handler(ev.payload));
  },
  emitNotification: async (title: string, body?: string): Promise<void> => {
    if (isTauriRuntime()) {
      const { emit } = await import("@tauri-apps/api/event");
      await emit("friday-notify-event", { title, body });
    } else {
      window.dispatchEvent(new CustomEvent("friday-notify", { detail: { title, body } }));
    }
  },
  listenChatStream: async (handler: (chunk: AoiStreamChunk) => void): Promise<() => void> => {
    return desktopBridge.listen<AoiStreamChunk>("aoi-chat-event", handler);
  },
  listenReminderEvents: async (
    handler: (ev: { event: string; seq: number; data: Record<string, unknown> }) => void,
  ): Promise<() => void> => {
    return desktopBridge.listen<{ event: string; seq: number; data: Record<string, unknown> }>(
      "aoi-reminder-event",
      handler,
    );
  },
  listenConversationEvents: async (
    handler: (ev: { event: string; seq: number; data: Record<string, unknown> }) => void,
  ): Promise<() => void> => {
    return desktopBridge.listen<{ event: string; seq: number; data: Record<string, unknown> }>(
      "aoi-conversation-event",
      handler,
    );
  },
  listenNativeDragDrop: async (
    handler: (ev: { type: "enter" | "over" | "drop" | "leave"; paths?: string[] }) => void,
  ): Promise<() => void> => {
    if (!isTauriRuntime()) return () => {};
    const { getCurrentWindow } = await import("@tauri-apps/api/window");
    return getCurrentWindow().onDragDropEvent((event) => {
      const p = event.payload;
      if (p.type === "enter") handler({ type: "enter", paths: p.paths });
      else if (p.type === "over") handler({ type: "over" });
      else if (p.type === "drop") handler({ type: "drop", paths: p.paths });
      else handler({ type: "leave" });
    });
  },
};
