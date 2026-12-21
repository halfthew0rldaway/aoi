import type {
  AoiChatAttachment,
  AoiChatMessage,
  AoiStreamChunk,
  AppRegistryEntry,
  ClipboardEntry,
  DesktopSettings,
  GpuResourceStatus,
  LocalDeviceMetrics,
  LyricsResult,
  MonitorInfo,
  NativeMediaState,
  OverlayPolicyState,
  QuickControlsState,
  RegistryStatus,
  SttHealthStatus,
  SttTranscribeResult,
  VpsHealthPing,
} from "../types";

export const DEFAULT_SETTINGS: DesktopSettings = {
  aoiBaseUrl: "https://aoi-batam.taila787fd.ts.net",
  aoiBearerToken: "",
  monitorIndex: 0,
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
  weatherLocation: "Pekayon",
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
  openTrigger: "hover",
  animationSpeed: "normal",
  ringMode: "auto",
  enabledPages: ["media", "controls", "weather", "todo", "notifications", "device", "focus", "water", "prayer", "shelf"],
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
  clipboardHistoryEnabled: true,
  clipboardMaxItems: 25,
  clipboardRememberRestart: true,
  hudVolume: true,
  hudBrightness: true,
  hudCapsLock: true,
  hudBattery: true,
  hudWifi: false,
  hudBluetooth: false,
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
  getSettings: () => invokeSafe<DesktopSettings>("get_settings", undefined, DEFAULT_SETTINGS),
  updateSettings: (patch: DesktopSettings) =>
    invokeSafe<DesktopSettings>("update_settings", { patch }, patch),
  setIslandGeometry: (width: number, height: number, pinned: boolean) =>
    invokeSafe<void>("set_island_geometry", { width, height, pinned }, undefined),
  detachMascot: (x?: number, y?: number) =>
    invokeSafe<[number, number]>("detach_mascot", { x: x ?? null, y: y ?? null }, [x ?? 180, y ?? 180]),
  returnMascotToNotch: () =>
    invokeSafe<void>("return_mascot_to_notch", undefined, undefined),
  resizeMascotWindow: (width: number, height: number) =>
    invokeSafe<void>("resize_mascot_window", { width, height }, undefined),
  saveMascotPosition: (x: number, y: number) =>
    invokeSafe<void>("save_mascot_position", { x, y }, undefined),
  moveMascotWindow: (x: number, y: number) =>
    invokeSafe<void>("move_mascot_window", { x, y }, undefined),
  setDockProximity: (near: boolean) =>
    invokeSafe<void>("set_dock_proximity", { near }, undefined),
  openSettingsWindow: () =>
    invokeSafe<void>("open_settings_window", undefined, undefined),
  closeSettingsWindow: () =>
    invokeSafe<void>("close_settings_window", undefined, undefined),
  getClipboardHistory: () =>
    invokeSafe<ClipboardEntry[]>("get_clipboard_history", undefined, []),
  copyClipboardItem: (id: string) =>
    invokeSafe<ClipboardEntry[]>("copy_clipboard_item", { id }, []),
  removeClipboardItem: (id: string) =>
    invokeSafe<ClipboardEntry[]>("remove_clipboard_item", { id }, []),
  clearClipboardHistory: () =>
    invokeSafe<ClipboardEntry[]>("clear_clipboard_history", undefined, []),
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
  sendMediaCommand: (action: "play_pause" | "next" | "previous", preferredSource?: string) =>
    invokeSafe<boolean>("send_media_command", { action, preferredSource: preferredSource ?? null }, false),
  seekMedia: (positionSec: number, preferredSource?: string) =>
    invokeSafe<boolean>("seek_media", { positionSec, preferredSource: preferredSource ?? null }, false),
  getSystemVolume: () => invokeSafe<[number, boolean]>("get_system_volume", undefined, [50, false]),
  setSystemVolume: (level: number) => invokeSafe<number>("set_system_volume", { level }, level),
  toggleSystemMute: () => invokeSafe<boolean>("toggle_system_mute", undefined, false),
  setSystemMute: (muted: boolean) => invokeSafe<boolean>("set_system_mute", { muted }, muted),
  localLockPc: () => invokeSafe<void>("local_lock_pc", undefined, undefined),
  localTakeScreenshot: () => invokeSafe<string>("local_take_screenshot", undefined, ""),
  aoiVoiceTts: (text: string, lang?: string, voiceId?: string, rate?: number) =>
    invokeSafe<string>("aoi_voice_tts", { text, lang: lang ?? null, voiceId: voiceId ?? null, rate: rate ?? null }),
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
    }),
  setGameModeManual: (enabled: boolean) =>
    invokeSafe<OverlayPolicyState>("set_game_mode_manual", { enabled }),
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
  ) =>
    invokeSafe<void>("aoi_chat_stream", {
      requestId,
      messages,
      conversationId: conversationId ?? null,
      attachments: attachments && attachments.length > 0 ? attachments : null,
      clientSurface,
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
