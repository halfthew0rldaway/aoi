import * as React from "react";
import {
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Disc3,
  Droplets,
  MessageSquare,
  Mic,
  MicOff,
  Moon,
  Pin,
  PinOff,
  Settings,
  Square,
  Upload,
  Volume2,
  VolumeX,
} from "lucide-react";
import { CompactChat } from "../components/CompactChat";
import { Friday2DRig } from "../components/Friday2DRig";
import { MINI_APP_TABS, MiniApps } from "../components/MiniApps";
import { desktopBridge } from "../lib/bridge";
import { isIslandExpanded, transitionIslandState, type IslandState } from "../lib/islandMachine";
import {
  COLLAPSED_DIMS,
  getTargetExpandedDimensions,
  MOTION_TIMING,
} from "../lib/motionController";
import {
  NotificationQueue,
  notificationHistory,
  shouldPreemptActiveNotification,
  shouldShowNotificationInGameMode,
  type FridayNotificationEvent,
} from "../lib/notificationBus";
import {
  DESKTOP_SEVERITY_PROFILES,
  isUrgentSeverity,
  mapPriorityFromSeverity,
  normalizeSeverity,
  resolveNotchMotionClass,
  type CanonicalMotionProfile,
  type RawReminderPresentation,
} from "../lib/notificationContract";
import { playFridaySfx, soundManager } from "../lib/sfx";
import {
  createInitialVoiceSnapshot,
  FridayVoiceController,
  voiceStateToExpression,
  type VoiceSnapshot,
} from "../lib/voiceController";
import { DoubleEscDetector } from "../lib/voiceDecisionGate";
import type { DesktopSettings, FridayExpression, MiniAppId, OverlayPolicyState } from "../types";

export interface IslandSurfaceProps {
  settings: DesktopSettings;
  onUpdateSettings: (next: DesktopSettings) => void;
}

type MotionPhase = "collapsed" | "expanding" | "expanded" | "collapsing";

class ModuleErrorBoundary extends React.Component<
  { resetKey: string; children: React.ReactNode },
  { hasError: boolean; message: string }
> {
  constructor(props: { resetKey: string; children: React.ReactNode }) {
    super(props);
    this.state = { hasError: false, message: "" };
  }
  static getDerivedStateFromError(error: Error) {
    return { hasError: true, message: error?.message || "Module error" };
  }
  componentDidUpdate(prevProps: { resetKey: string }) {
    if (prevProps.resetKey !== this.props.resetKey && this.state.hasError) {
      this.setState({ hasError: false, message: "" });
    }
  }
  render() {
    if (this.state.hasError) {
      return (
        <div className="fd-empty-box">
          <p className="fd-hint">Module recovered safely ({this.state.message}).</p>
        </div>
      );
    }
    return this.props.children;
  }
}

export function IslandSurface({ settings, onUpdateSettings }: IslandSurfaceProps) {
  const [islandState, setIslandState] = React.useState<IslandState>("collapsed");
  const [motionPhase, setMotionPhase] = React.useState<MotionPhase>("collapsed");
  const [activeTab, setActiveTab] = React.useState<MiniAppId>("media");
  const [slideDir, setSlideDir] = React.useState<"left" | "right" | "none">("none");
  const [expression, setExpression] = React.useState<FridayExpression>("neutral");
  const [pullStretch, setPullStretch] = React.useState(0);
  const [lyricsOpen, setLyricsOpen] = React.useState(false);
  const [gaze, setGaze] = React.useState({ x: 0, y: 0 });
  const [dockIncoming, setDockIncoming] = React.useState(false);
  const [fileDragActive, setFileDragActive] = React.useState(false);
  const [fileDropUploading, setFileDropUploading] = React.useState(false);
  const [hudToast, setHudToast] = React.useState<string | null>(null);
  const [activeNotif, setActiveNotif] = React.useState<FridayNotificationEvent | null>(null);
  const [notifSnoozeOpen, setNotifSnoozeOpen] = React.useState(false);
  const [notifActionBusy, setNotifActionBusy] = React.useState(false);
  const [queuedNotifCount, setQueuedNotifCount] = React.useState(0);
  const [hudVolume, setHudVolume] = React.useState<{ level: number; muted: boolean } | null>(null);
  const [liveActivity, setLiveActivity] = React.useState<string | null>(null);
  const [compactActive, setCompactActive] = React.useState(false);
  const [mediaPlaying, setMediaPlaying] = React.useState(false);
  const [mediaNotifStage, setMediaNotifStage] = React.useState<"label" | "track">("label");
  const [clock, setClock] = React.useState(() => formatSplitClock());

  const voiceCtrlRef = React.useRef<FridayVoiceController | null>(null);
  const latestSettingsRef = React.useRef(settings);
  latestSettingsRef.current = settings;
  const [voiceSnap, setVoiceSnap] = React.useState<VoiceSnapshot>(createInitialVoiceSnapshot);
  const [overlayPolicy, setOverlayPolicy] = React.useState<OverlayPolicyState>({
    mode: "desktop",
    gameModeActive: false,
    gameModeManual: Boolean(settings.gameModeManual),
    gameModeReason: null,
    foregroundKind: "desktop",
    foregroundExe: "",
    allowHoverExpand: true,
    clickThroughLocked: false,
    islandVisible: true,
    presence: "normal",
    explicitlySummoned: false,
  });
  const overlayPolicyRef = React.useRef(overlayPolicy);
  overlayPolicyRef.current = overlayPolicy;

  React.useEffect(() => {
    voiceCtrlRef.current?.updateSettings(settings);
  }, [settings]);

  React.useEffect(() => {
    const ctrl = new FridayVoiceController(latestSettingsRef.current);
    voiceCtrlRef.current = ctrl;
    const unsub = ctrl.subscribe((snap) => {
      setVoiceSnap(snap);
      if (snap.state !== "idle") {
        setExpression(voiceStateToExpression(snap.state));
        if (
          (snap.state === "wake_detected" || snap.state === "listening") &&
          !(overlayPolicyRef.current.gameModeActive && !overlayPolicyRef.current.explicitlySummoned)
        ) {
          setIslandState("expanded");
        }
      }
    });
    ctrl.syncWakeListener();
    return () => {
      unsub();
      ctrl.dispose();
      if (voiceCtrlRef.current === ctrl) {
        voiceCtrlRef.current = null;
      }
    };
  }, []);

  const voiceBusy = voiceSnap.state !== "idle";

  const handleVoiceMicClick = () => {
    const ctrl = voiceCtrlRef.current;
    if (!ctrl) return;
    if (voiceSnap.state === "listening" || voiceSnap.state === "speech_detected") {
      ctrl.stopListening();
    } else if (voiceSnap.state === "speaking" || voiceSnap.state === "thinking" || voiceSnap.state === "executing") {
      // Instant barge-in: stop speaking & start listening for new command!
      ctrl.interrupt(true);
    } else {
      void ctrl.startListening();
    }
  };

  const compactTimerRef = React.useRef<number | null>(null);

  const notifQueueRef = React.useRef<NotificationQueue>(new NotificationQueue());
  const notifTimerRef = React.useRef<number | null>(null);
  const lastMediaTrackRef = React.useRef<string>("");
  const mediaDebounceRef = React.useRef<number | null>(null);
  const hudTimerRef = React.useRef<number | null>(null);
  const volTimerRef = React.useRef<number | null>(null);
  const lastWheelRef = React.useRef<number>(0);

  const activeNotifRef = React.useRef<FridayNotificationEvent | null>(activeNotif);
  activeNotifRef.current = activeNotif;
  const settingsRef = React.useRef(settings);
  settingsRef.current = settings;

  const pumpNextNotification = React.useCallback(() => {
    const next = notifQueueRef.current.next();
    activeNotifRef.current = next;
    setActiveNotif(next);
    setNotifSnoozeOpen(false);
    setQueuedNotifCount(notifQueueRef.current.size());
    if (notifTimerRef.current !== null) {
      window.clearTimeout(notifTimerRef.current);
      notifTimerRef.current = null;
    }
    // Sticky (durationMs === 0) urgent/critical alerts remain until user explicitly acts
    if (next && next.durationMs > 0) {
      notifTimerRef.current = window.setTimeout(() => {
        pumpNextNotification();
      }, next.durationMs);
    }
  }, []);

  const dismissActiveReminderToast = React.useCallback(
    (reminderId: string) => {
      notifQueueRef.current.removeByReminderId(reminderId);
      setQueuedNotifCount(notifQueueRef.current.size());
      if (activeNotifRef.current?.reminderId === reminderId) {
        pumpNextNotification();
      }
    },
    [pumpNextNotification],
  );

  // Stable callback via refs so effects (including Tauri listen hooks) do NOT tear down on every toast
  const enqueueNotification = React.useCallback(
    (ev: FridayNotificationEvent) => {
      const curSettings = settingsRef.current;
      if (!curSettings.showNotifications) return;
      if (curSettings.desktopNotchEnabled === false && ev.reminderId) return;
      if (overlayPolicyRef.current.gameModeActive && !shouldShowNotificationInGameMode(ev, curSettings)) {
        return;
      }
      const adjusted: FridayNotificationEvent = overlayPolicyRef.current.gameModeActive
        ? { ...ev, durationMs: curSettings.gameModeNotifyDurationMs ?? 3200 }
        : ev;
      if (shouldPreemptActiveNotification(activeNotifRef.current, adjusted)) {
        const prev = activeNotifRef.current;
        if (prev && (!adjusted.reminderId || prev.reminderId !== adjusted.reminderId)) {
          notifQueueRef.current.requeueFront(prev);
        }
        activeNotifRef.current = adjusted;
        setActiveNotif(adjusted);
        setNotifSnoozeOpen(false);
        setQueuedNotifCount(notifQueueRef.current.size());
        if (notifTimerRef.current !== null) {
          window.clearTimeout(notifTimerRef.current);
          notifTimerRef.current = null;
        }
        if (adjusted.durationMs > 0) {
          notifTimerRef.current = window.setTimeout(() => {
            pumpNextNotification();
          }, adjusted.durationMs);
        }
        return;
      }
      const accepted = notifQueueRef.current.enqueue(adjusted);
      setQueuedNotifCount(notifQueueRef.current.size());
      if (accepted && !activeNotifRef.current) {
        pumpNextNotification();
      }
    },
    [pumpNextNotification],
  );
  const showToast = React.useCallback((msg: string, isNotification = false) => {
    if (settings.notchLocked) return;
    if (isNotification && !settings.showNotifications) return;
    const text = isNotification && !settings.showMessagePreview ? "New Friday notification" : msg;
    setHudToast(text);
    if (hudTimerRef.current !== null) window.clearTimeout(hudTimerRef.current);
    hudTimerRef.current = window.setTimeout(() => setHudToast(null), 2400);
  }, [settings.notchLocked, settings.showNotifications, settings.showMessagePreview]);

  const hoverTimerRef = React.useRef<number | null>(null);
  const collapseGraceRef = React.useRef<number | null>(null);
  const shrinkWindowRef = React.useRef<number | null>(null);
  const rafRef = React.useRef<number | null>(null);
  const dragStartRef = React.useRef<{ x: number; y: number; pointerId: number } | null>(null);
  const lastWinSizeRef = React.useRef<{ w: number; h: number }>({
    w: COLLAPSED_DIMS.width,
    h: COLLAPSED_DIMS.height,
  });

  const expanded = isIslandExpanded(islandState);
  const chatOpen = islandState === "chat_open";
  const pinned = islandState === "pinned";

  const scaleFactor = React.useMemo(() => {
    switch (settings.notchScale) {
      case "100":
        return 1.0;
      case "115":
        return 1.08;
      case "130":
        return 1.14;
      case "150":
        return 1.2;
      default:
        return 1.0;
    }
  }, [settings.notchScale]);

  // Sync transient Game Mode visibility (notifications / subtle voice pill) & non-activating focus
  React.useEffect(() => {
    const transient = Boolean(activeNotif || hudToast || hudVolume || voiceBusy);
    void desktopBridge.setOverlayTransientActivity(transient);
  }, [activeNotif, hudToast, hudVolume, voiceBusy]);

  React.useEffect(() => {
    if (!expanded) {
      void desktopBridge.setIslandFocusable(false);
      if (overlayPolicyRef.current.explicitlySummoned) {
        void desktopBridge.clearExplicitSummon();
      }
    } else if (chatOpen) {
      void desktopBridge.setIslandFocusable(true);
    }
  }, [expanded, chatOpen]);

  // Two-step Now Playing transition: "Now Playing" (0.85s) -> "Title · Artist" (2.55s) -> hide back to minimal Notch
  React.useEffect(() => {
    if (activeNotif?.category !== "media_track") {
      setMediaNotifStage("label");
      return;
    }
    setMediaNotifStage("label");
    const t = window.setTimeout(() => setMediaNotifStage("track"), 850);
    return () => window.clearTimeout(t);
  }, [activeNotif?.id, activeNotif?.category]);

  const collapsedDims = React.useMemo(() => {
    if (voiceBusy && !expanded) {
      return { width: 214, height: 26, radiusBottom: 13 };
    }
    if (hudVolume) {
      return { width: 196, height: 26, radiusBottom: 13 };
    }
    if (activeNotif) {
      if (activeNotif.reminderId && isUrgentSeverity(activeNotif.severity)) {
        return { width: 326, height: notifSnoozeOpen ? 104 : 80, radiusBottom: 18 };
      }
      return activeNotif.category === "media_track"
        ? { width: 242, height: 30, radiusBottom: 15 }
        : activeNotif.reminderId
          ? { width: 302, height: notifSnoozeOpen ? 98 : 70, radiusBottom: 16 }
          : { width: 222, height: 28, radiusBottom: 14 };
    }
    if (hudToast) {
      return { width: 204, height: 26, radiusBottom: 13 };
    }
    if (settings.liveActivityPill && liveActivity) {
      return { width: 152, height: 22, radiusBottom: 11 };
    }
    if (compactActive || !settings.minimalNotch) {
      return { width: 184, height: 26, radiusBottom: 13 };
    }
    return COLLAPSED_DIMS;
  }, [
    voiceBusy,
    expanded,
    settings.minimalNotch,
    settings.liveActivityPill,
    liveActivity,
    hudToast,
    hudVolume,
    activeNotif,
    notifSnoozeOpen,
    compactActive,
  ]);

  const targetDims = React.useMemo(
    () =>
      expanded
        ? getTargetExpandedDimensions(activeTab, { chatOpen, lyricsOpen })
        : collapsedDims,
    [expanded, activeTab, chatOpen, lyricsOpen, collapsedDims],
  );

  React.useEffect(() => {
    const id = window.setInterval(() => setClock(formatSplitClock()), 15000);
    return () => window.clearInterval(id);
  }, []);

  // Privacy-gated Cross-Interface Desktop Context Provider heartbeat (every 30s, zero raw clipboard/file bytes)
  React.useEffect(() => {
    let alive = true;
    const pushContext = async () => {
      if (!alive || !settings.aoiBaseUrl) return;
      try {
        const capabilities: string[] = ["local.launch_app", "local.open_url", "local.open_folder"];
        const modules: Record<string, unknown> = {};

        if (settings.permissions.mediaSessions) {
          capabilities.push("media.session", "media.controls");
          const m = await desktopBridge.getNativeMedia().catch(() => null);
          if (m?.available) {
            modules.media = {
              playing: m.playing,
              title: m.title,
              artist: m.artist,
              album: m.album,
              sourceApp: m.sourceApp,
              positionSec: Math.round(m.positionSec || 0),
              durationSec: Math.round(m.durationSec || 0),
            };
          }
        }

        if (settings.permissions.systemTelemetry) {
          capabilities.push("device.telemetry");
          const d = await desktopBridge.getLocalDeviceMetrics().catch(() => null);
          if (d) {
            modules.device = {
              deviceName: d.deviceName,
              cpuPercent: Math.round(d.cpuPercent),
              ramUsedGb: Number(d.ramUsedGb.toFixed(1)),
              ramTotalGb: Number(d.ramTotalGb.toFixed(0)),
              gpuName: d.gpu.available ? d.gpu.name : null,
              gpuPercent: d.gpu.utilizationPercent != null ? Math.round(d.gpu.utilizationPercent) : null,
              batteryPresent: d.battery.present,
              batteryPercent: d.battery.percent ?? null,
              acOnline: !d.battery.present || d.battery.charging,
            };
          }
        }

        // Canonical local water summary (metadata only)
        try {
          const rawW = localStorage.getItem("friday.desktop.waterlogs.v2");
          const logs = rawW ? (JSON.parse(rawW) as Array<{ ml: number }>) : [];
          const intakeMl = logs.reduce((s, x) => s + (Number(x.ml) || 0), 0);
          const today = new Date().toISOString().slice(0, 10);
          modules.water = { date: today, intakeMl, goalMl: settings.waterGoalMl };
          capabilities.push("water.tracking");
        } catch {}

        // Shelf & Clipboard METADATA ONLY (never raw clipboard text or file bytes!)
        if (settings.permissions.fileShelf) {
          capabilities.push("shelf.beam_upload");
          try {
            const rawS = localStorage.getItem("friday.desktop.shelf.v1");
            const items = rawS ? (JSON.parse(rawS) as Array<{ name: string; sizeKb: number }>) : [];
            modules.shelfMeta = {
              count: items.length,
              items: items.slice(0, 8).map((i) => ({ name: i.name, sizeKb: i.sizeKb })),
            };
          } catch {}
        }
        modules.clipboardMeta = {
          enabled: Boolean(settings.permissions.clipboardAccess && settings.clipboardHistoryEnabled),
          count: 0,
          latestKind: "private",
        };

        await desktopBridge.aoiPost("/api/desktop/context", {
          deviceId: (modules.device as { deviceName?: string } | undefined)?.deviceName || "windows-desktop",
          interfaceType: settings.mascotDetached ? "friday_desktop" : "friday_notch",
          capabilities,
          permissions: settings.permissions,
          modules,
        });
      } catch {
        // Offline-safe: never disturb UI when VPS is unreachable
      }
    };
    const initial = window.setTimeout(() => void pushContext(), 3000);
    const id = window.setInterval(() => void pushContext(), 30_000);
    return () => {
      alive = false;
      window.clearTimeout(initial);
      window.clearInterval(id);
    };
  }, [settings.aoiBaseUrl, settings.aoiBearerToken, settings.permissions, settings.waterGoalMl, settings.mascotDetached, settings.clipboardHistoryEnabled]);

  // Listen for detached Friday approaching the top notch to pulse a welcoming dock target!
  React.useEffect(() => {
    let unlisten = () => {};
    void desktopBridge.listen<boolean>("mascot-dock-proximity", setDockIncoming).then((fn) => {
      unlisten = fn;
    });
    return () => unlisten();
  }, []);

  // Listen for Rust HUD popups (Caps Lock, CoreAudio Volume), Global Hotkey (Alt+Space), Active App Context, & Live Activity
  React.useEffect(() => {
    let unlistenHud = () => {};
    let unlistenNotify = () => {};
    let unlistenVol = () => {};
    let unlistenHotkey = () => {};
    let unlistenVoicePtt = () => {};
    let unlistenOverlay = () => {};
    void desktopBridge.getOverlayState().then(setOverlayPolicy).catch(() => {});
    void desktopBridge
      .listen<OverlayPolicyState>("overlay-state-changed", (nextPolicy) => {
        const prev = overlayPolicyRef.current;
        setOverlayPolicy(nextPolicy);
        if (!nextPolicy.allowHoverExpand && !nextPolicy.explicitlySummoned) {
          setIslandState("collapsed");
        } else if (prev.gameModeActive && !nextPolicy.gameModeActive) {
          // Never spam a backlog of stale notifications when exiting Game Mode
          notifQueueRef.current.clear();
        }
      })
      .then((fn) => {
        unlistenOverlay = fn;
      });
    void desktopBridge
      .listen<boolean>("island-voice-ptt", () => {
        if (overlayPolicyRef.current.gameModeActive && latestSettingsRef.current.gameModeVoiceEnabled === false) {
          return;
        }
        const ctrl = voiceCtrlRef.current;
        if (!ctrl) return;
        const st = ctrl.getSnapshot().state;
        if (st === "listening" || st === "speech_detected") {
          ctrl.stopListening();
        } else {
          void ctrl.startListening();
        }
      })
      .then((fn) => {
        unlistenVoicePtt = fn;
      });
    let unlistenCtx = () => {};
    void desktopBridge.listen<string>("hud-popup", (msg) => showToast(msg, false)).then((fn) => {
      unlistenHud = fn;
    });
    void desktopBridge
      .listen<{ title?: string; body?: string }>("friday-notify-event", (detail) => {
        if (detail?.title) {
          showToast(detail.body ? `${detail.title} · ${detail.body}` : detail.title, true);
        }
      })
      .then((fn) => {
        unlistenNotify = fn;
      });
    void desktopBridge
      .listen<{ level: number; muted: boolean }>("hud-volume", (v) => {
        setHudVolume(v);
        if (volTimerRef.current !== null) window.clearTimeout(volTimerRef.current);
        volTimerRef.current = window.setTimeout(() => setHudVolume(null), 1700);
      })
      .then((fn) => {
        unlistenVol = fn;
      });
    void desktopBridge
      .listen<boolean>("island-quick-launch", () => {
        setActiveTab("launcher");
        setIslandState("expanded");
        setExpression("curious");
        playFridaySfx("confirm_soft", settings.soundEnabled, settings.soundVolume);
      })
      .then((fn) => {
        unlistenHotkey = fn;
      });
    void desktopBridge
      .listen<{ title: string; category: string }>("active-window-context", (ctx) => {
        const exprMap: Record<string, FridayExpression> = {
          coding: "thinking",
          media: "happy",
          design: "curious",
          chat: "listening",
        };
        setExpression(exprMap[ctx.category] || "neutral");
      })
      .then((fn) => {
        unlistenCtx = fn;
      });
    const onNotify = (ev: Event) => {
      const detail = (ev as CustomEvent<{ title?: string; body?: string }>).detail;
      if (detail?.title) {
        showToast(detail.body ? `${detail.title} · ${detail.body}` : detail.title, true);
      }
    };
    const onTypedNotify = (ev: Event) => {
      const detail = (ev as CustomEvent<FridayNotificationEvent>).detail;
      if (detail) enqueueNotification(detail);
    };
    const onLiveActivity = (ev: Event) => {
      const detail = (ev as CustomEvent<{ label: string | null }>).detail;
      setLiveActivity(detail?.label || null);
    };
    // Canonical Focus Session sync (timestamp-authoritative recovery after sleep/restart)
    let focusPollAlive = true;
    let activeFocusMeta: { title: string; status: string; endsAtMs: number | null; remainingSec: number } | null = null;
    const renderFocusPill = () => {
      if (!activeFocusMeta) {
        return;
      }
      if (activeFocusMeta.status === "paused") {
        setLiveActivity(`Paused · ${activeFocusMeta.title.slice(0, 14)}`);
        return;
      }
      const remSec =
        activeFocusMeta.endsAtMs !== null
          ? Math.max(0, Math.round((activeFocusMeta.endsAtMs - Date.now()) / 1000))
          : activeFocusMeta.remainingSec;
      const mm = String(Math.floor(remSec / 60)).padStart(2, "0");
      const ss = String(remSec % 60).padStart(2, "0");
      setLiveActivity(`Focus ${mm}:${ss} · ${activeFocusMeta.title.slice(0, 12)}`);
    };
    const pollFocus = () => {
      if (!settingsRef.current.aoiBaseUrl) return;
      void desktopBridge
        .aoiGet<{
          ok?: boolean;
          active?: { title?: string; status?: string; ends_at_ms?: number | null; remaining_sec?: number } | null;
        }>("/api/living/focus/active")
        .then((res) => {
          if (!focusPollAlive) return;
          if (res?.active && (res.active.status === "running" || res.active.status === "paused")) {
            activeFocusMeta = {
              title: String(res.active.title || "Focus"),
              status: String(res.active.status),
              endsAtMs: typeof res.active.ends_at_ms === "number" ? res.active.ends_at_ms : null,
              remainingSec: Number(res.active.remaining_sec ?? 0),
            };
            renderFocusPill();
          } else if (activeFocusMeta !== null) {
            activeFocusMeta = null;
            setLiveActivity(null);
          }
        })
        .catch(() => {});
    };
    pollFocus();
    const focusPollId = window.setInterval(pollFocus, 30_000);
    const focusTickId = window.setInterval(() => {
      if (activeFocusMeta?.status === "running") renderFocusPill();
    }, 1000);
    const onOnline = () => {
      if (settings.hudWifi) showToast("Wi-Fi Connected", false);
    };
    const onOffline = () => {
      if (settings.hudWifi) showToast("Network Offline", false);
    };
    window.addEventListener("friday-notify", onNotify);
    window.addEventListener("friday-typed-notify", onTypedNotify);
    window.addEventListener("friday-live-activity", onLiveActivity);
    window.addEventListener("online", onOnline);
    window.addEventListener("offline", onOffline);
    return () => {
      focusPollAlive = false;
      window.clearInterval(focusPollId);
      window.clearInterval(focusTickId);
      unlistenHud();
      unlistenNotify();
      unlistenVol();
      unlistenHotkey();
      unlistenVoicePtt();
      unlistenOverlay();
      unlistenCtx();
      window.removeEventListener("friday-notify", onNotify);
      window.removeEventListener("friday-typed-notify", onTypedNotify);
      window.removeEventListener("friday-live-activity", onLiveActivity);
      window.removeEventListener("online", onOnline);
      window.removeEventListener("offline", onOffline);
    };
  }, [showToast, enqueueNotification, settings.hudWifi, settings.soundEnabled, settings.soundVolume]);

  // Lightweight background Media Track-Change detector (coalesces rapid skips, never fires on unchanged metadata)
  React.useEffect(() => {
    if (!settings.showNotifications || !settings.permissions.mediaSessions) return;
    let alive = true;
    const pollTrack = async () => {
      try {
        const m = await desktopBridge.getNativeMedia();
        if (!alive) return;
        const isPlaying = Boolean(m.available && m.playing);
        setMediaPlaying(isPlaying);
        if (!isPlaying || !m.title.trim()) return;
        const key = `${m.title.trim()}::${m.artist.trim()}`;
        if (!lastMediaTrackRef.current) {
          lastMediaTrackRef.current = key;
          return; // suppress initial startup fire
        }
        if (key !== lastMediaTrackRef.current) {
          lastMediaTrackRef.current = key;
          if (mediaDebounceRef.current !== null) window.clearTimeout(mediaDebounceRef.current);
          mediaDebounceRef.current = window.setTimeout(() => {
            const ev: FridayNotificationEvent = {
              id: `media-${Date.now()}`,
              source: "media",
              category: "media_track",
              title: m.title,
              body: m.artist || m.sourceApp,
              artworkDataUrl: m.artworkDataUrl,
              priority: "normal",
              dedupKey: `media-track::${key}`,
              timestampMs: Date.now(),
              durationMs: 3600,
              targetTab: "media",
            };
            notificationHistory.record(ev);
            if (!latestSettingsRef.current.notchLocked) {
              enqueueNotification(ev);
            }
            soundManager.playEvent("media.track_change", settings);
          }, 420);
        }
      } catch {
        // ignore transient GSMTC errors
      }
    };
    void pollTrack();
    const id = window.setInterval(pollTrack, 2600);
    return () => {
      alive = false;
      window.clearInterval(id);
      if (mediaDebounceRef.current !== null) window.clearTimeout(mediaDebounceRef.current);
    };
  }, [settings.showNotifications, settings.permissions.mediaSessions, enqueueNotification]);

  // Global Canonical Reminder Sync (SSE real-time stream + resilient 30s fallback poll; NEVER auto-acks!)
  const shownRemRef = React.useRef<Set<string>>((() => {
    try {
      const saved = JSON.parse(window.localStorage.getItem("friday_shown_reminders_v1") || "[]");
      return new Set<string>(Array.isArray(saved) ? saved.slice(-200) : []);
    } catch {
      return new Set<string>();
    }
  })());
  React.useEffect(() => {
    if (!settings.showNotifications || !settings.todoRemindStart || !settings.aoiBaseUrl) return;
    let alive = true;
    const rememberShown = (key: string) => {
      shownRemRef.current.add(key);
      try {
        window.localStorage.setItem(
          "friday_shown_reminders_v1",
          JSON.stringify(Array.from(shownRemRef.current).slice(-200)),
        );
      } catch {}
    };

    const enqueueCanonicalReminder = (rem: {
      id: string;
      title?: string;
      description?: string;
      scheduled_at_ms?: number | null;
      scheduled_at_iso?: string | null;
      priority?: string;
      lifecycle_state?: string;
      delivery_status?: string;
      task_id?: string | null;
      revision?: number;
      metadata?: Record<string, unknown>;
      notification_presentation?: RawReminderPresentation;
    }, eventPres?: RawReminderPresentation) => {
      const state = String(rem.lifecycle_state || "");
      const deliv = String(rem.delivery_status || "");
      const dismissed = Boolean(rem.metadata?.active_notification_dismissed);
      if (
        state === "acknowledged" ||
        state === "completed" ||
        state === "cancelled" ||
        state === "snoozed" ||
        dismissed
      ) {
        notificationHistory.dismissByReminderId(rem.id);
        dismissActiveReminderToast(rem.id);
        return;
      }
      // Never re-fire quiet-hours deferred, retrying, or future-scheduled reminders early!
      if (deliv === "deferred_quiet_hours" || deliv === "retrying") {
        return;
      }
      const isActivelyFiring = state === "due" || state === "notified" || state === "escalating";
      if (!isActivelyFiring) {
        if (typeof rem.scheduled_at_ms !== "number" || rem.scheduled_at_ms > Date.now() + 5_000) {
          return;
        }
      }
      const dedupKey = `rem:${rem.id}:rev${rem.revision ?? 1}`;
      if (shownRemRef.current.has(dedupKey)) return;
      rememberShown(dedupKey);
      const pres = eventPres ?? rem.notification_presentation;
      const severity = normalizeSeverity(pres?.severity, rem.priority);
      const profile = DESKTOP_SEVERITY_PROFILES[severity];
      const ev: FridayNotificationEvent = {
        id: `canon-rem-${rem.id}-${Date.now()}`,
        notificationId: pres?.notification_id ?? `notif-${rem.id}-r${rem.revision ?? 1}`,
        source: "todo",
        category: "todo_deadline",
        title: rem.title || "Scheduled reminder",
        body: rem.description || rem.scheduled_at_iso || undefined,
        priority: mapPriorityFromSeverity(severity),
        severity,
        outlineHex: pres?.outline_hex ?? profile.outlineHex,
        motionProfile: (pres?.motion_profile as CanonicalMotionProfile | undefined) ?? profile.motionProfile,
        shakeRepeats: typeof pres?.shake_repeats === "number" ? pres.shake_repeats : profile.shakeRepeats,
        dueLabel: pres?.due_label ?? (state === "due" ? "Due now" : state),
        isOverdue: Boolean(pres?.is_overdue),
        overdueMinutes: Number(pres?.overdue_minutes ?? 0),
        actionable: pres?.actionable ?? true,
        availableActions: pres?.available_actions ?? ["done", "ack", "snooze", "dismiss"],
        dedupKey,
        timestampMs: Date.now(),
        durationMs: typeof pres?.auto_dismiss_ms === "number" ? pres.auto_dismiss_ms : profile.autoDismissMs,
        targetTab: "notifications",
        reminderId: rem.id,
        taskId: rem.task_id || undefined,
        revision: rem.revision,
      };
      notificationHistory.record(ev);
      enqueueNotification(ev);
      soundManager.playEvent("todo.add", settingsRef.current);
    };

    let unlistenSse = () => {};
    void desktopBridge
      .listenReminderEvents((msg) => {
        if (!alive) return;
        const payload = (msg.data?.payload ?? msg.data ?? {}) as Record<string, unknown>;
        const rem = payload.reminder as Record<string, unknown> | undefined;
        const eventPres = payload.notification as RawReminderPresentation | undefined;
        window.dispatchEvent(new CustomEvent("friday-reminders-updated", { detail: msg }));
        window.dispatchEvent(new Event("friday-tasks-updated"));
        if (!rem || typeof rem.id !== "string") return;
        const evName = String(msg.event || msg.data?.event_type || "");
        if (
          evName === "acknowledged" ||
          evName === "dismissed" ||
          evName === "completed" ||
          evName === "cancelled" ||
          evName === "snoozed" ||
          evName === "muted"
        ) {
          notificationHistory.dismissByReminderId(rem.id);
          dismissActiveReminderToast(rem.id);
          return;
        }
        if (evName === "rescheduled" || evName === "updated") {
          const nextTitle = String(rem.title || "Scheduled reminder");
          const nextBody = String(rem.description || rem.scheduled_at_iso || "");
          const nextRev = typeof rem.revision === "number" ? rem.revision : undefined;
          const nextDue = eventPres?.due_label;
          notifQueueRef.current.updateByReminderId(rem.id, {
            title: nextTitle,
            body: nextBody || undefined,
            revision: nextRev,
            dueLabel: nextDue,
          });
          if (activeNotifRef.current?.reminderId === rem.id) {
            const updated: FridayNotificationEvent = {
              ...activeNotifRef.current,
              title: nextTitle,
              body: nextBody || undefined,
              revision: nextRev,
              dueLabel: nextDue ?? activeNotifRef.current.dueLabel,
            };
            activeNotifRef.current = updated;
            setActiveNotif(updated);
          }
          return;
        }
        const remState = String(rem.lifecycle_state || "");
        if (
          (evName === "delivery_updated" || evName === "escalation_step") &&
          (remState === "due" || remState === "notified" || remState === "escalating")
        ) {
          enqueueCanonicalReminder(
            rem as Parameters<typeof enqueueCanonicalReminder>[0],
            eventPres,
          );
        }
      })
      .then((fn) => {
        if (!alive) {
          fn();
          return;
        }
        unlistenSse = fn;
      });

    const pollReminders = async () => {
      try {
        // 1. Canonical due reminders from ReminderService (never auto-acked)
        const canon = await desktopBridge.aoiGet<{
          ok?: boolean;
          items?: Array<{
            id: string;
            title?: string;
            description?: string;
            scheduled_at_ms?: number | null;
            scheduled_at_iso?: string | null;
            priority?: string;
            lifecycle_state?: string;
            delivery_status?: string;
            task_id?: string | null;
            revision?: number;
          }>;
        }>("/api/reminders?view=due&page_size=25");
        if (alive && Array.isArray(canon?.items)) {
          for (const rem of canon.items) {
            enqueueCanonicalReminder(rem);
          }
          return;
        }
      } catch {
        // Fall back to legacy task due endpoint if canonical endpoint unavailable
      }
      try {
        const res = await desktopBridge.aoiGet<{
          ok?: boolean;
          reminders?: Array<{
            id: string;
            title: string;
            overdue: boolean;
            priority: number;
            local_time: string;
            dedup_key: string;
          }>;
        }>("/api/tasks/reminders/due?window_minutes=10");
        if (!alive || !res?.reminders) return;
        for (const r of res.reminders) {
          if (shownRemRef.current.has(r.dedup_key)) continue;
          rememberShown(r.dedup_key);
          const ev: FridayNotificationEvent = {
            id: `task-rem-${r.id}-${Date.now()}`,
            source: "todo",
            category: "todo_deadline",
            title: r.overdue ? `Overdue: ${r.title}` : `Reminder: ${r.title}`,
            body: r.local_time,
            priority: r.overdue || r.priority >= 3 ? "high" : "normal",
            dedupKey: r.dedup_key,
            timestampMs: Date.now(),
            durationMs: 5500,
            targetTab: "notifications",
            taskId: r.id,
          };
          notificationHistory.record(ev);
          enqueueNotification(ev);
          soundManager.playEvent("todo.add", settings);
        }
      } catch {
        // Non-fatal when offline
      }
    };
    void pollReminders();
    const id = window.setInterval(pollReminders, 30_000);
    return () => {
      alive = false;
      unlistenSse();
      window.clearInterval(id);
    };
  }, [settings.showNotifications, settings.todoRemindStart, settings.aoiBaseUrl, enqueueNotification]);

  // Listen for native Windows Explorer file drag-and-drop -> auto-switch into Drop Space & beam!
  React.useEffect(() => {
    let unlisten = () => {};
    void desktopBridge
      .listenNativeDragDrop((ev) => {
        if (ev.type === "enter" || ev.type === "over") {
          setFileDragActive(true);
          setIslandState((s) => transitionIslandState(s, { type: "HOVER_TIMER_FIRED" }));
          setExpression("excited");
        } else if (ev.type === "leave") {
          setFileDragActive(false);
          setExpression("neutral");
        } else if (ev.type === "drop") {
          setFileDragActive(false);
          const paths = ev.paths ?? [];
          if (paths.length === 0) return;
          setActiveTab("shelf");
          setFileDropUploading(true);
          void (async () => {
            const sentNames: string[] = [];
            for (const p of paths) {
              try {
                await desktopBridge.aoiUploadLocalFile(p);
                const name = p.split(/[\\/]/).pop() || p;
                sentNames.push(name);
              } catch {
                // continue remaining dropped files
              }
            }
            setFileDropUploading(false);
            setExpression("happy");
            playFridaySfx("confirm_soft", settings.soundEnabled, settings.soundVolume);
            window.dispatchEvent(new CustomEvent("friday-beam-sent", { detail: { names: sentNames } }));
          })();
        }
      })
      .then((fn) => {
        unlisten = fn;
      });
    return () => unlisten();
  }, [settings.soundEnabled, settings.soundVolume]);

  // Listen for native 60Hz Win32 cursor hit-test events so click-through -> hover is instant & zero-blink!
  React.useEffect(() => {
    let unlisten = () => {};
    void desktopBridge
      .listen<boolean>("island-cursor-zone", (inside) => {
        if (!overlayPolicyRef.current.allowHoverExpand) {
          return;
        }
        if (inside) {
          handlePointerEnterRef.current();
        } else {
          handlePointerLeaveRef.current();
        }
      })
      .then((fn) => {
        unlisten = fn;
      });
    return () => unlisten();
  }, []);

  const updateHitbox = React.useCallback((w: number, h: number, isPinned: boolean) => {
    // 24px horizontal room for the two 12px concave top-edge notch ears, scaled by notchScale
    const hitW = Math.round((w + 24) * scaleFactor);
    const hitH = Math.round((h + (settings.notchStyle === "floating" ? 10 : 0)) * scaleFactor);
    if (lastWinSizeRef.current.w === hitW && lastWinSizeRef.current.h === hitH) return;
    lastWinSizeRef.current = { w: hitW, h: hitH };
    void desktopBridge.setIslandGeometry(hitW, hitH, isPinned);
  }, [scaleFactor, settings.notchStyle]);

  // Pure GPU-composited CSS spring morph inside the FIXED transparent canvas (ZERO Win32 HWND resize!)
  React.useEffect(() => {
    if (shrinkWindowRef.current !== null) {
      window.clearTimeout(shrinkWindowRef.current);
      shrinkWindowRef.current = null;
    }
    if (rafRef.current !== null) {
      window.cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }

    if (expanded) {
      updateHitbox(targetDims.width, targetDims.height, pinned);
      if (settings.reducedMotion) {
        setMotionPhase("expanded");
        return;
      }
      setMotionPhase((prev) => (prev === "expanded" ? "expanded" : "expanding"));
      rafRef.current = window.requestAnimationFrame(() => {
        setMotionPhase("expanded");
      });
    } else {
      if (settings.reducedMotion) {
        setMotionPhase("collapsed");
        updateHitbox(collapsedDims.width, collapsedDims.height, false);
        return;
      }
      setMotionPhase("collapsing");
      shrinkWindowRef.current = window.setTimeout(() => {
        setMotionPhase("collapsed");
        updateHitbox(collapsedDims.width, collapsedDims.height, false);
      }, MOTION_TIMING.windowShrinkAfterMs);
    }
  }, [expanded, targetDims.width, targetDims.height, collapsedDims.width, collapsedDims.height, pinned, settings.reducedMotion, updateHitbox]);

  // Keep collapsed Win32 hitbox aligned with transient toast widths so right-side Ack/+15m buttons stay clickable!
  React.useEffect(() => {
    if (!expanded && motionPhase === "collapsed") {
      updateHitbox(collapsedDims.width, collapsedDims.height, false);
    }
  }, [expanded, motionPhase, collapsedDims.width, collapsedDims.height, updateHitbox]);

  const visibleTabs = React.useMemo(() => {
    const order = settings.enabledPages;
    if (!order || order.length === 0) return MINI_APP_TABS;
    const mapped = order
      .map((id) => MINI_APP_TABS.find((t) => t.id === id))
      .filter((t): t is (typeof MINI_APP_TABS)[number] => Boolean(t));
    return mapped.length > 0 ? mapped : MINI_APP_TABS;
  }, [settings.enabledPages]);

  React.useEffect(() => {
    if (!visibleTabs.some((t) => t.id === activeTab)) {
      setActiveTab(visibleTabs[0].id);
    }
  }, [visibleTabs, activeTab]);

  const prevExpandedRef = React.useRef(false);
  React.useEffect(() => {
    if (expanded !== prevExpandedRef.current) {
      prevExpandedRef.current = expanded;
      soundManager.playEvent(expanded ? "island.expand" : "island.collapse", settings);
      if (compactTimerRef.current !== null) {
        window.clearTimeout(compactTimerRef.current);
        compactTimerRef.current = null;
      }
      if (!expanded && settings.minimalNotch) {
        // 3-Stage Dynamic Island Lifecycle: Expanded -> brief Compact Activity -> Minimal Idle
        setCompactActive(true);
        const holdMs = settings.animationSpeed === "fast" ? 850 : 1150;
        compactTimerRef.current = window.setTimeout(() => {
          setCompactActive(false);
        }, holdMs);
      } else {
        setCompactActive(false);
      }
    }
  }, [expanded, settings]);

  const selectTab = React.useCallback(
    (nextId: MiniAppId) => {
      const curIdx = visibleTabs.findIndex((t) => t.id === activeTab);
      const nextIdx = visibleTabs.findIndex((t) => t.id === nextId);
      if (curIdx === nextIdx) return;
      setSlideDir(nextIdx > curIdx ? "right" : "left");
      setActiveTab(nextId);
      soundManager.playEvent("island.tab_switch", settings);
    },
    [activeTab, visibleTabs, settings],
  );

  const stepTab = React.useCallback(
    (delta: -1 | 1) => {
      const curIdx = visibleTabs.findIndex((t) => t.id === activeTab);
      const nextIdx = (curIdx + delta + visibleTabs.length) % visibleTabs.length;
      setSlideDir(delta > 0 ? "right" : "left");
      setActiveTab(visibleTabs[nextIdx].id);
      soundManager.playEvent("island.tab_switch", settings);
    },
    [activeTab, visibleTabs, settings],
  );

  const doubleEscRef = React.useRef<DoubleEscDetector>(new DoubleEscDetector(450));
  React.useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName?.toLowerCase();
      const typing = tag === "input" || tag === "textarea" || tag === "select";
      if (e.key === "Escape") {
        const isDoubleEsc = doubleEscRef.current.press();
        if (isDoubleEsc && voiceCtrlRef.current?.emergencyCancel("double_esc")) {
          e.preventDefault();
          return;
        }
        if (!typing) {
          setIslandState((s) => transitionIslandState(s, { type: "ESCAPE" }));
        }
      } else if (expanded && !chatOpen && !typing && e.key === "ArrowLeft") {
        e.preventDefault();
        stepTab(-1);
      } else if (expanded && !chatOpen && !typing && e.key === "ArrowRight") {
        e.preventDefault();
        stepTab(1);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [expanded, chatOpen, stepTab]);

  const clearHoverTimers = () => {
    if (hoverTimerRef.current !== null) window.clearTimeout(hoverTimerRef.current);
    if (collapseGraceRef.current !== null) window.clearTimeout(collapseGraceRef.current);
    hoverTimerRef.current = null;
    collapseGraceRef.current = null;
  };

  const handlePointerEnter = () => {
    clearHoverTimers();
    if (shrinkWindowRef.current !== null) {
      window.clearTimeout(shrinkWindowRef.current);
      shrinkWindowRef.current = null;
    }
    if (settings.openTrigger === "click" && !expanded) return;
    // Do not auto-expand while an actionable reminder toast is active so the user can click Ack/+15m cleanly
    if (!expanded && (activeNotifRef.current?.reminderId || activeNotifRef.current?.taskId)) return;
    setIslandState((s) => transitionIslandState(s, { type: "POINTER_ENTER" }));
    const delay = Math.min(settings.hoverExpandDelayMs || MOTION_TIMING.hoverEnterDelayMs, 55);
    hoverTimerRef.current = window.setTimeout(() => {
      setIslandState((s) => transitionIslandState(s, { type: "HOVER_TIMER_FIRED" }));
    }, delay);
  };

  const handlePointerLeave = () => {
    clearHoverTimers();
    // Never collapse while pinned, chatting, dragging mascot, actively in voice session, or editing an input!
    const activeTag = (document.activeElement as HTMLElement | null)?.tagName?.toLowerCase();
    const editingField = activeTag === "input" || activeTag === "textarea" || activeTag === "select";
    if (pinned || chatOpen || dragStartRef.current || editingField || voiceBusy) return;
    setIslandState((s) => transitionIslandState(s, { type: "POINTER_LEAVE" }));
    const baseGrace = settings.hoverCollapseDelayMs || MOTION_TIMING.hoverExitGraceMs;
    const grace =
      settings.animationSpeed === "fast"
        ? Math.min(150, baseGrace)
        : Math.max(160, Math.min(280, baseGrace));
    collapseGraceRef.current = window.setTimeout(() => {
      setIslandState((s) => transitionIslandState(s, { type: "COLLAPSE_TIMER_FIRED" }));
    }, grace);
  };

  const handlePointerEnterRef = React.useRef(handlePointerEnter);
  const handlePointerLeaveRef = React.useRef(handlePointerLeave);
  handlePointerEnterRef.current = handlePointerEnter;
  handlePointerLeaveRef.current = handlePointerLeave;

  const handleMascotPointerDown = (e: React.PointerEvent) => {
    if (settings.mascotDetached) return;
    e.stopPropagation();
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    dragStartRef.current = { x: e.clientX, y: e.clientY, pointerId: e.pointerId };
    setIslandState((s) => transitionIslandState(s, { type: "BEGIN_DETACH" }));
    setExpression("surprised");
  };

  const handleMascotPointerMove = (e: React.PointerEvent) => {
    const start = dragStartRef.current;
    if (!start) return;
    const dist = Math.hypot(e.clientX - start.x, e.clientY - start.y);
    setPullStretch(Math.min(1, dist / 42));
    if (dist >= 40) {
      dragStartRef.current = null;
      setPullStretch(0);
      setExpression("excited");
      playFridaySfx("servo_gesture", settings.soundEnabled, settings.soundVolume);
      void desktopBridge.detachMascot(e.screenX - 68, e.screenY - 60).then(() => {
        setIslandState((s) => transitionIslandState(s, { type: "COMPLETE_DETACH" }));
      });
    }
  };

  const handleMascotPointerUp = () => {
    if (!dragStartRef.current) return;
    dragStartRef.current = null;
    setPullStretch(0);
    setExpression("neutral");
    setIslandState((s) => transitionIslandState(s, { type: "CANCEL_DETACH" }));
  };

  const visualDims =
    motionPhase === "expanded" || motionPhase === "expanding"
      ? targetDims
      : collapsedDims;
  const showExpandedContent = expanded && motionPhase !== "collapsing";
  const isFloating = settings.notchStyle === "floating";
  const earSize = showExpandedContent
    ? 12
    : hudVolume || activeNotif || hudToast || compactActive || !settings.minimalNotch
      ? 8
      : settings.liveActivityPill && liveActivity
        ? 6
        : 4;
  const activeTabMeta = visibleTabs.find((t) => t.id === activeTab);

  const handleWheelSwitch = (e: React.WheelEvent) => {
    if (!expanded || chatOpen || fileDragActive) return;
    const target = e.target as HTMLElement | null;
    // Vertical sliders (Brightness / Volume) always own wheel input
    if (target?.closest(".fd-vslider")) {
      return;
    }
    // Inner scrollable lists only consume wheel if they actually overflow AND haven't hit their scroll boundary
    const scrollable = target?.closest(
      ".fd-lyrics-scroll, .fd-shelf-list, .fd-todo-list, .fd-chat-scroll, .fd-nc-list",
    ) as HTMLElement | null;
    if (scrollable) {
      const hasOverflow = scrollable.scrollHeight > scrollable.clientHeight + 2;
      if (hasOverflow) {
        const atTop = scrollable.scrollTop <= 1;
        const atBottom = scrollable.scrollTop + scrollable.clientHeight >= scrollable.scrollHeight - 2;
        if ((e.deltaY > 0 && !atBottom) || (e.deltaY < 0 && !atTop)) {
          return;
        }
      }
    }
    const now = performance.now();
    if (now - lastWheelRef.current < 135) return;
    if (Math.abs(e.deltaY) < 4 && Math.abs(e.deltaX) < 4) return;
    lastWheelRef.current = now;
    const dir = (Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY) > 0 ? 1 : -1;
    stepTab(dir);
  };

  return (
    <div
      className="fd-island-root"
      onPointerEnter={() => {
        if (!overlayPolicy.allowHoverExpand) return;
        handlePointerEnter();
      }}
      onPointerLeave={handlePointerLeave}
      onFocusCapture={(e) => {
        const tag = (e.target as HTMLElement | null)?.tagName;
        if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") {
          void desktopBridge.setIslandFocusable(true);
        }
      }}
      onBlurCapture={(e) => {
        const next = e.relatedTarget as HTMLElement | null;
        if (!next || !e.currentTarget.contains(next)) {
          if (!chatOpen) {
            void desktopBridge.setIslandFocusable(false);
          }
        }
      }}
      onClick={() => {
        if (!overlayPolicy.allowHoverExpand) return;
        if (settings.openTrigger === "click" && !expanded) {
          setIslandState((s) => transitionIslandState(s, { type: "HOVER_TIMER_FIRED" }));
        }
      }}
      onPointerMove={(e) => {
        const rect = e.currentTarget.getBoundingClientRect();
        const nx = ((e.clientX - rect.left) / Math.max(1, rect.width)) * 2 - 1;
        const ny = ((e.clientY - rect.top) / Math.max(1, rect.height)) * 2 - 1;
        setGaze({ x: nx, y: ny });
      }}
    >
      <div
        className={`fd-notch-assembly ${isFloating ? "floating" : ""}`}
        style={scaleFactor !== 1 ? { transform: `scale(${scaleFactor})`, transformOrigin: "top center" } : undefined}
      >
        {/* Left concave top-bezel liquid ear (sized to match pill straight edge -> zero corner spike!) */}
        {!isFloating && (
          <svg
            className="fd-notch-ear left"
            width={earSize}
            height={earSize}
            viewBox="0 0 12 12"
            aria-hidden="true"
          >
            <path d="M 0 0 L 12 0 L 12 12 A 12 12 0 0 0 0 0 Z" fill="#000000" />
          </svg>
        )}

        {/* Jet-black morphing Island surface */}
        <div
          className={`fd-island-shell ${expanded ? "expanded" : "collapsed"} phase-${motionPhase} ${
            dockIncoming ? "dock-ready" : ""
          } ${isFloating ? "floating" : ""} ${settings.animationSpeed === "fast" ? "speed-fast" : ""} ${
            settings.reducedMotion ? "reduced" : ""
          }`}
          onWheel={handleWheelSwitch}
          style={{
            width: `${dockIncoming && !expanded ? 156 : visualDims.width}px`,
            height: `${dockIncoming && !expanded ? 22 : visualDims.height}px`,
            borderTopLeftRadius: isFloating ? `${expanded ? 20 : 999}px` : "0px",
            borderTopRightRadius: isFloating ? `${expanded ? 20 : 999}px` : "0px",
            borderBottomLeftRadius: `${dockIncoming && !expanded ? 14 : visualDims.radiusBottom}px`,
            borderBottomRightRadius: `${dockIncoming && !expanded ? 14 : visualDims.radiusBottom}px`,
          }}
        >
          {/* Idle state: Volume HUD -> Toast -> Smart Live Activity -> Clock Pill -> Quiet Minimal Lip */}
          {!showExpandedContent && (
            voiceBusy ? (
              <div className="fd-idle-pill-meta" style={{ gap: 6 }}>
                <Mic size={11} style={{ color: voiceSnap.state === "listening" || voiceSnap.state === "speech_detected" ? "#ef4444" : "#3b82f6" }} />
                <span className="fd-truncate" style={{ fontSize: 10.5, maxWidth: 168 }}>
                  {voiceSnap.partialTranscript ||
                    (voiceSnap.state === "listening"
                      ? "Listening…"
                      : voiceSnap.state === "speech_detected"
                        ? "Hearing you…"
                        : voiceSnap.state === "transcribing"
                          ? "Transcribing…"
                          : voiceSnap.state === "speaking"
                            ? "Friday speaking"
                            : "Processing…")}
                </span>
              </div>
            ) : hudVolume ? (
              <div className="fd-vol-hud">
                {hudVolume.muted || hudVolume.level === 0 ? (
                  <VolumeX size={13} className="fd-muted" />
                ) : (
                  <Volume2 size={13} />
                )}
                <div className="fd-vol-track">
                  <div
                    className="fd-vol-fill"
                    style={{ width: `${hudVolume.muted ? 0 : hudVolume.level}%` }}
                  />
                </div>
                <span className="fd-vol-pct">{hudVolume.muted ? "Mute" : `${hudVolume.level}%`}</span>
              </div>
            ) : activeNotif && activeNotif.reminderId ? (
              (() => {
                const sev = activeNotif.severity ?? "normal";
                const prof = DESKTOP_SEVERITY_PROFILES[sev];
                const outline = activeNotif.outlineHex ?? prof.outlineHex;
                const motionCls = resolveNotchMotionClass(activeNotif.motionProfile ?? prof.motionProfile, {
                  reducedMotion: Boolean(settings.reducedMotion),
                  shakeEnabled: settings.notchShakeEnabled !== false,
                });
                const runNotchAction = (action: "done" | "ack" | "dismiss" | "snooze", mins?: number) => {
                  if (notifActionBusy) return;
                  const snap = activeNotif;
                  setNotifActionBusy(true);
                  void (async () => {
                    try {
                      const rid = encodeURIComponent(snap.reminderId!);
                      if (action === "done") {
                        await desktopBridge.aoiPost(`/api/reminders/${rid}/complete`, {
                          sync_task: true,
                          source_interface: "desktop",
                          expected_revision: snap.revision,
                        });
                      } else if (action === "ack") {
                        await desktopBridge.aoiPost(`/api/reminders/${rid}/ack`, {
                          via: "desktop",
                          expected_revision: snap.revision,
                        });
                      } else if (action === "dismiss") {
                        await desktopBridge.aoiPost(`/api/reminders/${rid}/dismiss`, {
                          via: "desktop",
                          expected_revision: snap.revision,
                        });
                      } else {
                        await desktopBridge.aoiPost(`/api/reminders/${rid}/snooze`, {
                          minutes: mins ?? (settings.todoSnoozeMin || 15),
                          source_interface: "desktop",
                          expected_revision: snap.revision,
                        });
                      }
                      notificationHistory.dismissByReminderId(snap.reminderId!);
                      pumpNextNotification();
                    } catch {
                      showToast(`${action} failed — AOI offline`, false);
                    } finally {
                      setNotifActionBusy(false);
                    }
                  })();
                };
                return (
                  <div
                    className={`fd-notif-card sev-${sev} ${motionCls}`}
                    style={{
                      borderColor: outline,
                      ["--fd-shake-repeats" as string]: String(activeNotif.shakeRepeats ?? prof.shakeRepeats),
                    }}
                  >
                    <div className="fd-notif-card-head">
                      <span className="fd-notif-sev-dot" style={{ background: outline }} />
                      <span className="fd-notif-sev-label" style={{ color: outline }}>
                        {prof.label}
                      </span>
                      <span className={`fd-notif-due ${activeNotif.isOverdue ? "overdue" : ""}`}>
                        {activeNotif.dueLabel || "Due"}
                      </span>
                      {queuedNotifCount > 0 && (
                        <span className="fd-notif-queue-badge">+{queuedNotifCount}</span>
                      )}
                      {!overlayPolicy.clickThroughLocked && (
                        <button
                          type="button"
                          className="fd-notif-close"
                          disabled={notifActionBusy}
                          aria-label="Dismiss notification"
                          onClick={(e) => {
                            e.stopPropagation();
                            runNotchAction("dismiss");
                          }}
                        >
                          ×
                        </button>
                      )}
                    </div>
                    <button
                      type="button"
                      className="fd-notif-card-title-btn"
                      onClick={() => {
                        if (activeNotif.targetTab) setActiveTab(activeNotif.targetTab);
                        setIslandState((s) => transitionIslandState(s, { type: "HOVER_TIMER_FIRED" }));
                      }}
                    >
                      <span className="fd-truncate">{activeNotif.title}</span>
                    </button>
                    {!overlayPolicy.clickThroughLocked && (
                      <div className="fd-notif-card-actions">
                        <button
                          type="button"
                          className="fd-pill-action active"
                          disabled={notifActionBusy}
                          onClick={(e) => {
                            e.stopPropagation();
                            runNotchAction("done");
                          }}
                        >
                          Done
                        </button>
                        <button
                          type="button"
                          className="fd-pill-action"
                          disabled={notifActionBusy}
                          onClick={(e) => {
                            e.stopPropagation();
                            runNotchAction("ack");
                          }}
                        >
                          Ack
                        </button>
                        <button
                          type="button"
                          className="fd-pill-action"
                          disabled={notifActionBusy}
                          onClick={(e) => {
                            e.stopPropagation();
                            setNotifSnoozeOpen((cur) => !cur);
                          }}
                        >
                          Snooze
                        </button>
                        <button
                          type="button"
                          className="fd-pill-action"
                          onClick={(e) => {
                            e.stopPropagation();
                            if (activeNotif.targetTab) setActiveTab(activeNotif.targetTab);
                            setIslandState((s) => transitionIslandState(s, { type: "HOVER_TIMER_FIRED" }));
                          }}
                        >
                          Open
                        </button>
                      </div>
                    )}
                    {notifSnoozeOpen && !overlayPolicy.clickThroughLocked && (
                      <div className="fd-notif-snooze-row">
                        {[5, 15, 30, 60].map((m) => (
                          <button
                            key={m}
                            type="button"
                            className="fd-pill-action"
                            disabled={notifActionBusy}
                            onClick={(e) => {
                              e.stopPropagation();
                              runNotchAction("snooze", m);
                            }}
                          >
                            +{m >= 60 ? `${m / 60}h` : `${m}m`}
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                );
              })()
            ) : activeNotif ? (
              <div className={`fd-notif-pill cat-${activeNotif.category}`} style={{ display: "flex", alignItems: "center", gap: 6 }}>
                <button
                  type="button"
                  style={{ display: "flex", alignItems: "center", gap: 6, background: "transparent", border: "none", color: "inherit", padding: 0, cursor: "pointer", minWidth: 0, flex: 1 }}
                  onClick={() => {
                    if (activeNotif.targetTab) setActiveTab(activeNotif.targetTab);
                    setActiveNotif(null);
                    setIslandState((s) => transitionIslandState(s, { type: "HOVER_TIMER_FIRED" }));
                  }}
                >
                  {activeNotif.category === "media_track" ? (
                    activeNotif.artworkDataUrl ? (
                      <img src={activeNotif.artworkDataUrl} alt="" className="fd-notif-art" />
                    ) : (
                      <Disc3 size={13} className="fd-accent" />
                    )
                  ) : activeNotif.source === "water" ? (
                    <Droplets size={12} className="fd-accent" />
                  ) : activeNotif.source === "prayer" ? (
                    <Moon size={12} className="fd-ok" />
                  ) : (
                    <CheckCircle2 size={12} className="fd-ok" />
                  )}
                  <span key={activeNotif.category === "media_track" ? mediaNotifStage : activeNotif.id} className="fd-truncate fd-notif-text fade-in">
                    {activeNotif.category === "media_track"
                      ? mediaNotifStage === "label"
                        ? "Now Playing"
                        : activeNotif.body
                          ? `${activeNotif.title} · ${activeNotif.body}`
                          : activeNotif.title
                      : settings.showMessagePreview
                        ? activeNotif.body
                          ? `${activeNotif.title} · ${activeNotif.body}`
                          : activeNotif.title
                        : activeNotif.title}
                  </span>
                </button>
                {activeNotif.taskId && !overlayPolicy.clickThroughLocked && (
                  <div style={{ display: "flex", alignItems: "center", gap: 4, flexShrink: 0 }}>
                    <button
                      type="button"
                      className="fd-pill-action active"
                      style={{ fontSize: 10, padding: "2px 6px" }}
                      title="Acknowledge reminder"
                      onClick={(e) => {
                        e.stopPropagation();
                        const notifSnap = activeNotif;
                        void (async () => {
                          try {
                            await desktopBridge.aoiPost("/api/tasks/reminders/ack", {
                              task_id: notifSnap.taskId,
                              dedup_key: notifSnap.dedupKey,
                              client_surface: "desktop_notch",
                            });
                            pumpNextNotification();
                          } catch {
                            showToast("Ack failed — AOI offline", false);
                          }
                        })();
                      }}
                    >
                      Ack
                    </button>
                    <button
                      type="button"
                      className="fd-pill-action"
                      style={{ fontSize: 10, padding: "2px 6px" }}
                      title={`Snooze +${settings.todoSnoozeMin || 15}m`}
                      onClick={(e) => {
                        e.stopPropagation();
                        const notifSnap = activeNotif;
                        const mins = settings.todoSnoozeMin || 15;
                        void (async () => {
                          try {
                            await desktopBridge.aoiPost(
                              `/api/tasks/${encodeURIComponent(notifSnap.taskId!)}/snooze`,
                              { minutes: mins },
                            );
                            pumpNextNotification();
                          } catch {
                            showToast("Snooze failed — AOI offline", false);
                          }
                        })();
                      }}
                    >
                      +{settings.todoSnoozeMin || 15}m
                    </button>
                  </div>
                )}
              </div>
            ) : hudToast ? (
              <div className="fd-idle-pill-meta">
                <span className="fd-status-dot online" />
                <span className="fd-truncate">{hudToast}</span>
              </div>
            ) : settings.liveActivityPill && liveActivity ? (
              <div className="fd-idle-pill-meta fd-live-activity">
                <span className="fd-status-dot online" />
                <span className="fd-truncate">{liveActivity}</span>
              </div>
            ) : compactActive || !settings.minimalNotch ? (
              <div className="fd-idle-pill-meta fd-compact-activity">
                {mediaPlaying ? (
                  <div className="fd-eq-bars fd-eq-mini" aria-hidden="true">
                    <span />
                    <span />
                    <span />
                  </div>
                ) : (
                  settings.ringMode !== "off" && (
                    <span
                      className="fd-ring-indicator"
                      style={
                        settings.ringMode === "water"
                          ? { borderColor: "#1e3a5f", borderTopColor: "#38bdf8", borderRightColor: "#38bdf8" }
                          : settings.ringMode === "todo"
                            ? { borderColor: "#3b2f16", borderTopColor: "#f59e0b", borderRightColor: "#f59e0b" }
                            : undefined
                      }
                      aria-hidden="true"
                    />
                  )
                )}
                <span className="fd-notch-date">{clock.date.split(",")[0]}</span>
                <strong className="fd-notch-time">{clock.time}</strong>
              </div>
            ) : (
              <div className={`fd-idle-grip ${dockIncoming ? "dock-ready" : ""}`} aria-hidden="true" />
            )
          )}

          {/* Expanded Top Bar: appears only on hover/expand */}
          {showExpandedContent && (
            <div className="fd-island-topbar">
              <div className="fd-topbar-left">
                {settings.showMascotInNotch && (
                  <div
                    className={`fd-notch-mascot-slot ${settings.mascotDetached ? "detached" : "grabbable"}`}
                    onPointerDown={handleMascotPointerDown}
                    onPointerMove={handleMascotPointerMove}
                    onPointerUp={handleMascotPointerUp}
                    onPointerCancel={handleMascotPointerUp}
                    title={
                      settings.mascotDetached
                        ? "Friday is floating on your desktop"
                        : "Press & drag Friday out of the notch"
                    }
                  >
                    {settings.mascotDetached ? (
                      <span className="fd-detached-dot" />
                    ) : (
                      <Friday2DRig
                        size={24}
                        compact
                        expression={expression}
                        gazeX={gaze.x}
                        gazeY={gaze.y}
                        pullStretch={pullStretch}
                        paused={settings.mascotPaused}
                        reducedMotion={settings.reducedMotion}
                      />
                    )}
                  </div>
                )}
                <span className="fd-module-heading">
                  {chatOpen ? "Friday" : activeTabMeta?.label || "Friday"}
                </span>
              </div>

              {settings.showDateTime && (
                <div className="fd-notch-center-meta">
                  {settings.ringMode !== "off" && (
                    <span
                      className="fd-ring-indicator"
                      style={
                        settings.ringMode === "water"
                          ? { borderColor: "#1e3a5f", borderTopColor: "#38bdf8", borderRightColor: "#38bdf8" }
                          : settings.ringMode === "todo"
                            ? { borderColor: "#3b2f16", borderTopColor: "#f59e0b", borderRightColor: "#f59e0b" }
                            : undefined
                      }
                      aria-hidden="true"
                    />
                  )}
                  <span className="fd-notch-date">{clock.date}</span>
                  <strong className="fd-notch-time">{clock.time}</strong>
                </div>
              )}

              <div className="fd-topbar-right">
                <button
                  type="button"
                  className={`fd-icon-btn fd-voice-mic-btn ${
                    voiceSnap.state === "listening"
                      ? "listening"
                      : voiceSnap.state === "speaking"
                        ? "speaking"
                        : voiceSnap.wakeActive
                          ? "armed"
                          : ""
                  }`}
                  onClick={handleVoiceMicClick}
                  title={
                    voiceSnap.state === "listening"
                      ? "Stop listening"
                      : voiceSnap.state === "speaking"
                        ? "Interrupt Friday & speak (Barge-in)"
                        : settings.permissions.microphone
                          ? voiceSnap.wakeActive
                            ? `Voice ready ("${settings.wakePhrase || "Hey Friday"}" or click to talk)`
                            : "Push-to-Talk with Friday"
                          : "Enable Microphone in Settings → Voice"
                  }
                  aria-label="Friday Voice Push-to-Talk"
                >
                  {settings.permissions.microphone ? <Mic size={13} /> : <MicOff size={13} />}
                </button>
                <div className="fd-eq-bars" aria-hidden="true">
                  <span />
                  <span />
                  <span />
                  <span />
                </div>
                <button
                  type="button"
                  className="fd-icon-btn"
                  onClick={() => void desktopBridge.openSettingsWindow()}
                  title="Open Friday Settings"
                  aria-label="Open Friday Settings"
                >
                  <Settings size={14} />
                </button>
                <button
                  type="button"
                  className={`fd-icon-btn ${pinned ? "active" : ""}`}
                  onClick={() => {
                    soundManager.playEvent(pinned ? "island.unpin" : "island.pin", settings);
                    setIslandState((s) => transitionIslandState(s, { type: "TOGGLE_PIN" }));
                  }}
                  title={pinned ? "Unpin Island" : "Pin Island open"}
                  aria-label={pinned ? "Unpin Island" : "Pin Island open"}
                >
                  {pinned ? <PinOff size={14} /> : <Pin size={14} />}
                </button>
              </div>
            </div>
          )}

          {/* Active File Drop Space Overlay (triggers automatically when dragging any file over the notch) */}
          {showExpandedContent && (fileDragActive || fileDropUploading) && (
            <div className="fd-drop-space-overlay">
              <div className="fd-drop-space-inner">
                <Upload size={22} className="fd-accent" />
                <strong>{fileDropUploading ? "Beaming to AOI…" : "Drop to Send to AOI Beam"}</strong>
                <span className="fd-muted">
                  {fileDropUploading
                    ? "Syncing files straight to your AOI workspace"
                    : "Release any file(s) here to upload immediately"}
                </span>
              </div>
            </div>
          )}

          {/* Active Voice Command & Action Stage */}
          {showExpandedContent && !chatOpen && !fileDragActive && !fileDropUploading && voiceBusy && (
            <div className="fd-voice-stage fade-in">
              <div className="fd-voice-top">
                <div className="fd-row-gap" style={{ gap: 6, minWidth: 0 }}>
                  <span className={`fd-voice-badge ${voiceSnap.state}`}>
                    {voiceSnap.state === "wake_detected"
                      ? "Ready"
                      : voiceSnap.state === "listening"
                        ? "Listening…"
                        : voiceSnap.state === "speech_detected"
                          ? "Capturing…"
                          : voiceSnap.state === "transcribing" || voiceSnap.state === "understanding"
                            ? "Understanding…"
                            : voiceSnap.state === "awaiting_confirmation"
                              ? "Approve Action?"
                              : voiceSnap.state === "clarifying"
                                ? "Needs Clarification"
                                : voiceSnap.state === "thinking"
                                  ? "Planning…"
                                  : voiceSnap.state === "executing"
                                    ? "Executing…"
                                    : voiceSnap.state === "completed"
                                      ? "Completed"
                                      : voiceSnap.state === "speaking"
                                        ? "Speaking"
                                        : voiceSnap.state === "cancelled" || voiceSnap.state === "interrupted"
                                          ? "Cancelled"
                                          : "Failed"}
                  </span>
                  {(voiceSnap.state === "listening" ||
                    voiceSnap.state === "speech_detected" ||
                    voiceSnap.state === "speaking") && (
                    <div className="fd-eq-bars fd-eq-mini" aria-hidden="true">
                      <span style={{ height: `${Math.max(4, Math.round(4 + voiceSnap.micLevel * 10))}px` }} />
                      <span style={{ height: `${Math.max(5, Math.round(6 + voiceSnap.micLevel * 12))}px` }} />
                      <span style={{ height: `${Math.max(4, Math.round(4 + voiceSnap.micLevel * 9))}px` }} />
                    </div>
                  )}
                  {voiceSnap.detectedLanguage && (
                    <span className="fd-muted" style={{ fontSize: 9, textTransform: "uppercase" }}>
                      {voiceSnap.detectedLanguage === "mixed" ? "ID·EN" : voiceSnap.detectedLanguage}
                    </span>
                  )}
                  {voiceSnap.lastLatencyMs != null &&
                    voiceSnap.state !== "listening" &&
                    voiceSnap.state !== "speech_detected" && (
                      <span className="fd-muted" style={{ fontSize: 9.5 }}>
                        {voiceSnap.lastLatencyMs}ms
                      </span>
                    )}
                </div>
                <div className="fd-row-gap" style={{ gap: 4 }}>
                  <div
                    className="fd-voice-mode-toggle"
                    role="radiogroup"
                    aria-label="Voice interaction mode"
                    onClick={(e) => e.stopPropagation()}
                    onKeyDown={(e) => {
                      if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
                        e.preventDefault();
                        e.stopPropagation();
                        const nextMode = voiceSnap.voiceMode === "command" ? "conversation" : "command";
                        voiceCtrlRef.current?.setVoiceMode(nextMode);
                        onUpdateSettings({ ...settings, voiceMode: nextMode });
                      }
                    }}
                  >
                    <button
                      type="button"
                      role="radio"
                      aria-checked={voiceSnap.voiceMode === "command"}
                      className={`fd-voice-mode-btn ${voiceSnap.voiceMode === "command" ? "active" : ""}`}
                      onClick={(e) => {
                        e.stopPropagation();
                        voiceCtrlRef.current?.setVoiceMode("command");
                        onUpdateSettings({ ...settings, voiceMode: "command" });
                      }}
                      title="Cmd: Fast voice commands and desktop actions."
                    >
                      Cmd
                    </button>
                    <button
                      type="button"
                      role="radio"
                      aria-checked={voiceSnap.voiceMode === "conversation"}
                      className={`fd-voice-mode-btn ${voiceSnap.voiceMode === "conversation" ? "active" : ""}`}
                      onClick={(e) => {
                        e.stopPropagation();
                        voiceCtrlRef.current?.setVoiceMode("conversation");
                        onUpdateSettings({ ...settings, voiceMode: "conversation" });
                      }}
                      title="Chat: Natural conversation and contextual reasoning."
                    >
                      Chat
                    </button>
                  </div>
                  <button
                    type="button"
                    className="fd-icon-btn"
                    onClick={() => {
                      voiceCtrlRef.current?.interrupt(false);
                      setIslandState((s) => transitionIslandState(s, { type: "OPEN_CHAT" }));
                    }}
                    title="Open Full Chat History"
                  >
                    <MessageSquare size={12} />
                  </button>
                  <button
                    type="button"
                    className="fd-icon-btn fd-voice-stop-btn"
                    onClick={() => voiceCtrlRef.current?.emergencyCancel("ui_stop")}
                    title="Cancel Action (Esc×2)"
                  >
                    <Square size={10} fill="currentColor" />
                  </button>
                </div>
              </div>

              <div className="fd-voice-body">
                {voiceSnap.action && (
                  <div
                    className={`fd-action-bar ${
                      voiceSnap.action.verified
                        ? "verified"
                        : voiceSnap.action.pendingConfirmation
                          ? "pending"
                          : ""
                    }`}
                  >
                    <span>
                      {voiceSnap.action.verified
                        ? "✓"
                        : voiceSnap.action.pendingConfirmation
                          ? "!"
                          : "→"}
                    </span>
                    <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {voiceSnap.action.actionLabel}
                    </span>
                  </div>
                )}

                {voiceSnap.action?.steps && voiceSnap.action.steps.length > 0 && (
                  <div className="fd-action-steps">
                    {voiceSnap.action.steps.map((st, idx) => (
                      <span key={`${st.label}-${idx}`} className={`fd-action-step-chip ${st.status}`}>
                        {st.status === "done"
                          ? "✓ "
                          : st.status === "running"
                            ? "… "
                            : st.status === "failed"
                              ? "✕ "
                              : ""}
                        {st.label}
                      </span>
                    ))}
                  </div>
                )}

                {voiceSnap.errorText ? (
                  <p className="fd-voice-err">{voiceSnap.errorText}</p>
                ) : voiceSnap.state === "awaiting_confirmation" ? (
                  <div>
                    <p className="fd-voice-reply">{voiceSnap.responseText}</p>
                  </div>
                ) : voiceSnap.state === "clarifying" ? (
                  <div>
                    <p className="fd-voice-transcript">“{voiceSnap.finalTranscript}”</p>
                    <p className="fd-muted" style={{ fontSize: 10, marginTop: 3 }}>
                      {voiceSnap.clarificationReason || "Confirm before running this command."}
                    </p>
                  </div>
                ) : voiceSnap.responseText ? (
                  <p className="fd-voice-reply">{voiceSnap.responseText}</p>
                ) : voiceSnap.partialTranscript ? (
                  <div>
                    <p className="fd-voice-transcript">
                      “{voiceSnap.stableTranscript}
                      {voiceSnap.stableTranscript && voiceSnap.provisionalTranscript ? " " : ""}
                      {voiceSnap.provisionalTranscript && (
                        <span style={{ opacity: 0.58 }}>{voiceSnap.provisionalTranscript}</span>
                      )}
                      ”
                    </p>
                    {voiceSnap.preparedIntentLabel && (
                      <p className="fd-muted" style={{ fontSize: 9.5, color: "#60a5fa", marginTop: 2 }}>
                        {voiceSnap.preparedIntentLabel}
                      </p>
                    )}
                  </div>
                ) : (
                  <p className="fd-muted" style={{ fontSize: 11 }}>
                    Give a command — e.g. “Open Chrome”, “Mute volume”, “Reminder besok jam 8”, or “Search iPhone 11 price”.
                  </p>
                )}
                {voiceSnap.audioWarning && (
                  <p className="fd-muted" style={{ fontSize: 9.5, color: "#fbbf24", marginTop: 3 }}>
                    {voiceSnap.audioWarning}
                  </p>
                )}
                {settings.voiceDiagnostics && voiceSnap.diagnostics && (
                  <p className="fd-muted" style={{ fontSize: 9, marginTop: 2 }}>
                    {voiceSnap.diagnostics.deviceLabel.slice(0, 22)} · {voiceSnap.diagnostics.rmsDb}dB · SNR{" "}
                    {voiceSnap.diagnostics.snrDb}dB
                    {voiceSnap.firstPartialMs != null ? ` · 1st ${voiceSnap.firstPartialMs}ms` : ""}
                    {voiceSnap.speechEndToFinalMs != null ? ` · End→Final ${voiceSnap.speechEndToFinalMs}ms` : ""}
                    {voiceSnap.confidence != null ? ` · ${Math.round(voiceSnap.confidence * 100)}%` : ""}
                  </p>
                )}
              </div>

              <div className="fd-voice-foot">
                {voiceSnap.state === "awaiting_confirmation" ? (
                  <div className="fd-row-gap" style={{ gap: 6 }}>
                    <button
                      type="button"
                      className="fd-pill-action active"
                      onClick={() => voiceCtrlRef.current?.approvePendingConfirmation()}
                    >
                      Approve
                    </button>
                    <button
                      type="button"
                      className="fd-pill-action"
                      onClick={() => voiceCtrlRef.current?.rejectPendingConfirmation()}
                    >
                      Cancel
                    </button>
                  </div>
                ) : voiceSnap.state === "clarifying" ? (
                  <div className="fd-row-gap" style={{ gap: 6 }}>
                    <button
                      type="button"
                      className="fd-pill-action active"
                      onClick={() => voiceCtrlRef.current?.confirmClarification()}
                    >
                      Run command
                    </button>
                    <button type="button" className="fd-pill-action" onClick={handleVoiceMicClick}>
                      <Mic size={10} />
                      Retry
                    </button>
                  </div>
                ) : (
                  <button
                    type="button"
                    className={`fd-pill-action ${
                      voiceSnap.state === "listening" || voiceSnap.state === "speech_detected" ? "active" : ""
                    }`}
                    onClick={handleVoiceMicClick}
                  >
                    <Mic size={10} />
                    {voiceSnap.state === "listening" || voiceSnap.state === "speech_detected"
                      ? "Run now"
                      : voiceSnap.state === "speaking"
                        ? "Interrupt"
                        : "New command"}
                  </button>
                )}
                <span className="fd-muted" style={{ fontSize: 9.5 }}>
                  {voiceSnap.finalTranscript
                    ? `“${voiceSnap.finalTranscript.slice(0, 38)}”`
                    : voiceSnap.state === "executing" || voiceSnap.state === "thinking"
                      ? "Esc×2 to cancel"
                      : "Voice Command Ready"}
                </span>
              </div>
            </div>
          )}

          {/* Staggered Module Stage + Minimal Bottom Dot-Pill Pager */}
          {showExpandedContent && !chatOpen && !fileDragActive && !fileDropUploading && !voiceBusy && (
            <div className={`fd-island-body ${motionPhase === "expanded" ? "visible" : "entering"}`}>
              <div className="fd-module-stage">
                <button
                  type="button"
                  className="fd-nav-chevron"
                  onClick={() => stepTab(-1)}
                  title="Previous (Left Arrow)"
                  aria-label="Previous module"
                >
                  <ChevronLeft size={14} />
                </button>

                <div
                  key={activeTab}
                  className={`fd-module-viewport ${
                    settings.reducedMotion
                      ? ""
                      : slideDir === "right"
                        ? "slide-from-right"
                        : slideDir === "left"
                          ? "slide-from-left"
                          : "fade-in"
                  }`}
                >
                  <ModuleErrorBoundary resetKey={activeTab}>
                    <MiniApps
                      activeTab={activeTab}
                      settings={settings}
                      onUpdateSettings={onUpdateSettings}
                      onOpenChat={() => setIslandState((s) => transitionIslandState(s, { type: "OPEN_CHAT" }))}
                      onReturnMascot={() => void desktopBridge.returnMascotToNotch()}
                      onExpressionChange={setExpression}
                      onLyricsExpandedChange={setLyricsOpen}
                      onNavigateTab={selectTab}
                      onRequestCollapse={() => setIslandState("collapsed")}
                    />
                  </ModuleErrorBoundary>
                </div>

                <button
                  type="button"
                  className="fd-nav-chevron"
                  onClick={() => stepTab(1)}
                  title="Next (Right Arrow)"
                  aria-label="Next module"
                >
                  <ChevronRight size={14} />
                </button>
              </div>

              {/* Minimal Nusa-style Dot-Pill Page Indicator */}
              <nav className="fd-dot-pager" aria-label="Friday Island pages">
                {visibleTabs.map(({ id, label }) => (
                  <button
                    key={id}
                    type="button"
                    className={`fd-dot-pill ${activeTab === id ? "active" : ""}`}
                    onClick={() => selectTab(id)}
                    title={label}
                    aria-label={label}
                  />
                ))}
              </nav>
            </div>
          )}

          {showExpandedContent && chatOpen && (
            <div className="fd-island-chat-wrap fade-in">
              <CompactChat
                settings={settings}
                expanded={true}
                onToggleExpand={() => {}}
                onClose={() => setIslandState((s) => transitionIslandState(s, { type: "CLOSE_CHAT" }))}
                onExpressionChange={setExpression}
              />
            </div>
          )}
        </div>

        {/* Right concave top-bezel liquid ear (sized to match pill straight edge -> zero corner spike!) */}
        {!isFloating && (
          <svg
            className="fd-notch-ear right"
            width={earSize}
            height={earSize}
            viewBox="0 0 12 12"
            aria-hidden="true"
          >
            <path d="M 0 0 L 12 0 A 12 12 0 0 0 0 12 Z" fill="#000000" />
          </svg>
        )}
      </div>
    </div>
  );
}

function formatSplitClock(): { date: string; time: string } {
  const now = new Date();
  const date = now.toLocaleDateString("en-GB", {
    weekday: "short",
    day: "numeric",
    month: "short",
    year: "numeric",
  });
  const time = now.toLocaleTimeString("en-GB", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
  return { date, time };
}
