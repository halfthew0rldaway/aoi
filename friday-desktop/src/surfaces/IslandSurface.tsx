import * as React from "react";
import {
  CheckCircle2,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Clipboard,
  Disc3,
  Droplets,
  Lock,
  Mic,
  MicOff,
  Moon,
  Pin,
  PinOff,
  Plus,
  Settings,
  Sparkles,
  Upload,
  Volume2,
  VolumeX,
  Wifi,
  WifiOff,
  X,
} from "lucide-react";
import { CompactChat } from "../components/CompactChat";
import { Friday2DRig } from "../components/Friday2DRig";
import { MascotQuickPanel, MascotSpeechBubble } from "../components/MascotCompanion";
import { MINI_APP_TABS, MiniApps } from "../components/MiniApps";
import { QuickCapturePanel } from "../components/QuickCapturePanel";
import { VoiceNotchStage } from "../components/VoiceNotchStage";
import { matchGameProfile } from "../lib/gamingProfiles";
import { computeNotchEdgeGlow } from "../lib/notchGlow";
import { resolveSourceAppIcons } from "../lib/sourceAppIcon";
import {
  BreakReminderController,
  formatMinutesLabel,
} from "../lib/breakReminder";
import {
  buildVerifiedPresenceDetail,
  getMascotVisibility,
  isQuietHours,
  MascotEngine,
  poseToDefaultExpression,
  resolveTimeOfDayWelcomeEvent,
  shouldTriggerWelcome,
  type MascotActionKind,
  type MascotEventId,
  type MascotMessageItem,
} from "../lib/mascotEngine";
import {
  formatOverrideCountdown,
  MODE_THEMES,
  resolveAccentHex,
  resolveEffectiveMode,
  SuggestionThrottle,
} from "../lib/adaptiveContext";
import { resolveActiveWeatherLocation, weatherCacheKeyForLocation } from "../lib/weatherLocations";
import { fetchWeatherForSavedLocation } from "../lib/weatherService";
import { desktopBridge } from "../lib/bridge";
import { notchDataCache, NOTCH_CACHE_POLICIES } from "../lib/notchDataCache";
import { computeCelestialState, computeDailyPrayerSchedule } from "../lib/celestial";
import { GreetingStateMachine, getLocalDateKey } from "../lib/greetingMachine";
import { MascotAnimFsm, type MascotAnimState } from "../lib/mascotAnimFsm";
import { buildAoiCaptureRequest } from "../lib/quickCapture";
import { getTotalWaterMl, loadWaterLedger, saveWaterLedger } from "../lib/waterLedger";
import { isIslandExpanded, transitionIslandState, type IslandState } from "../lib/islandMachine";
import {
  COLLAPSED_DIMS,
  FLOATING_COMPACT_DIMS,
  FLOATING_DEFAULT_TOP_OFFSET_PX,
  FLOATING_EXPANDED_RADIUS,
  getTargetExpandedDimensions,
  MOTION_TIMING,
} from "../lib/motionController";
import {
  dispatchFridayNotification,
  NotificationQueue,
  notificationHistory,
  shouldPreemptActiveNotification,
  shouldShowNotificationInFocusMode,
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
  type VoiceSnapshot,
} from "../lib/voiceController";
import { DoubleEscDetector } from "../lib/voiceDecisionGate";
import type {
  AdaptiveMode,
  DesktopSettings,
  FridayExpression,
  LocalDeviceMetrics,
  MascotPose,
  MiniAppId,
  NetworkHealthSnapshot,
  OverlayPolicyState,
  ProactiveSuggestion,
  SystemHealthEvent,
  WorkspaceLifecycleEvent,
} from "../types";

export interface IslandSurfaceProps {
  settings: DesktopSettings;
  onUpdateSettings: (next: DesktopSettings) => void;
  canonicalOverlay?: OverlayPolicyState | null;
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

export function IslandSurface({ settings, onUpdateSettings, canonicalOverlay }: IslandSurfaceProps) {
  const [islandState, setIslandState] = React.useState<IslandState>("collapsed");
  const [motionPhase, setMotionPhase] = React.useState<MotionPhase>("collapsed");
  const [activeTab, setActiveTab] = React.useState<MiniAppId>("media");
  const [slideDir, setSlideDir] = React.useState<"left" | "right" | "none">("none");
  const [expression, setExpression] = React.useState<FridayExpression>("neutral");
  const [pullStretch, setPullStretch] = React.useState(0);
  const [lyricsOpen, setLyricsOpen] = React.useState(false);
  const [quickCaptureOpen, setQuickCaptureOpen] = React.useState(false);
  const [gaze, setGaze] = React.useState({ x: 0, y: 0 });
  const gazeLastTsRef = React.useRef(0);
  const gazeLastValRef = React.useRef({ x: 0, y: 0 });
  const [dockIncoming, setDockIncoming] = React.useState(false);
  const [fileDragActive, setFileDragActive] = React.useState(false);
  const [fileDropUploading, setFileDropUploading] = React.useState(false);
  const [hudToast, setHudToast] = React.useState<string | null>(null);
  const [activeNotif, setActiveNotif] = React.useState<FridayNotificationEvent | null>(null);
  const [activeNotifAppLogo, setActiveNotifAppLogo] = React.useState<string | null>(null);
  const [brokenActiveNotifImg, setBrokenActiveNotifImg] = React.useState<Record<string, boolean>>({});
  const [notifSnoozeOpen, setNotifSnoozeOpen] = React.useState(false);
  const [unreadAlertCount, setUnreadAlertCount] = React.useState(
    () => notificationHistory.list().filter((n) => !n.read).length,
  );
  const [pendingTodoBadge, setPendingTodoBadge] = React.useState(() => {
    try {
      const raw = localStorage.getItem("friday.desktop.todos.v2");
      const parsed = raw ? (JSON.parse(raw) as Array<{ done?: boolean }>) : [];
      return Array.isArray(parsed) ? parsed.filter((t) => !t?.done).length : 0;
    } catch {
      return 0;
    }
  });
  const [shelfBadgeCount, setShelfBadgeCount] = React.useState(0);
  const [networkHealth, setNetworkHealth] = React.useState<NetworkHealthSnapshot | null>(null);

  React.useEffect(() => {
    return notificationHistory.subscribe(() => {
      setUnreadAlertCount(notificationHistory.list().filter((n) => !n.read).length);
    });
  }, []);

  // Event-driven Network & System Health subscription (zero frontend polling!)
  React.useEffect(() => {
    let alive = true;
    void desktopBridge
      .getNetworkHealthSnapshot()
      .then((snap) => {
        if (alive && snap) setNetworkHealth(snap);
      })
      .catch(() => {});

    let unlistenNet = () => {};
    let unlistenSys = () => {};
    void desktopBridge
      .listenNetworkHealthChanged((snap) => {
        if (alive && snap) setNetworkHealth(snap);
      })
      .then((fn) => {
        if (!alive) fn();
        else unlistenNet = fn;
      });

    void desktopBridge
      .listenSystemHealthEvent((ev: SystemHealthEvent) => {
        if (!alive || !ev) return;
        const isRecovered = ev.eventType === "network.recovered";
        const isNet = ev.eventType.startsWith("network.");
        const sev = ev.severity;
        const urgency =
          sev === "critical"
            ? "critical"
            : sev === "important"
              ? "important"
              : sev === "resolved"
                ? "resolved"
                : "unread";
        const notifEv: FridayNotificationEvent = {
          id: ev.id,
          source: "system",
          category: isRecovered
            ? "network_recovered"
            : isNet
              ? "network_incident"
              : "system_resource",
          title: ev.title,
          body: ev.body,
          sourceApp: isNet ? "Network Monitor" : "System Health",
          priority: sev === "critical" || sev === "important" ? "high" : "normal",
          severity:
            sev === "critical"
              ? "critical"
              : sev === "important"
                ? "high"
                : sev === "resolved"
                  ? "informational"
                  : "normal",
          urgency,
          incidentId: ev.incidentId ?? undefined,
          dedupKey: ev.dedupKey || ev.id,
          timestampMs: ev.timestampMs || Date.now(),
          durationMs: sev === "critical" ? 7000 : isRecovered ? 4200 : 5200,
          targetTab: "device",
        };
        notificationHistory.record(notifEv);
        if (latestSettingsRef.current.showNotifications && !latestSettingsRef.current.notchLocked) {
          window.dispatchEvent(new CustomEvent<FridayNotificationEvent>("friday-typed-notify", { detail: notifEv }));
        }
      })
      .then((fn) => {
        if (!alive) fn();
        else unlistenSys = fn;
      });

    return () => {
      alive = false;
      unlistenNet();
      unlistenSys();
    };
  }, []);

  React.useEffect(() => {
    const refreshTodos = () => {
      try {
        const raw = localStorage.getItem("friday.desktop.todos.v2");
        const parsed = raw ? (JSON.parse(raw) as Array<{ done?: boolean }>) : [];
        setPendingTodoBadge(Array.isArray(parsed) ? parsed.filter((t) => !t?.done).length : 0);
      } catch {
        setPendingTodoBadge(0);
      }
    };
    window.addEventListener("friday-tasks-updated", refreshTodos);
    let alive = true;
    let unlistenClip = () => {};
    void desktopBridge.getClipboardHistory().then((l) => {
      if (alive) setShelfBadgeCount(l.length);
    }).catch(() => {});
    void desktopBridge.listen<unknown[]>("clipboard-updated", (l) => {
      if (alive && Array.isArray(l)) setShelfBadgeCount(l.length);
    }).then((fn) => {
      if (!alive) {
        fn();
        return;
      }
      unlistenClip = fn;
    });
    return () => {
      alive = false;
      window.removeEventListener("friday-tasks-updated", refreshTodos);
      unlistenClip();
    };
  }, []);

  React.useEffect(() => {
    const src = activeNotif?.sourceApp?.trim();
    if (!src) {
      setActiveNotifAppLogo(null);
      return;
    }
    let alive = true;
    const key = src.toLowerCase();
    void resolveSourceAppIcons([src]).then((found) => {
      if (alive) setActiveNotifAppLogo(found[key] ?? null);
    });
    return () => {
      alive = false;
    };
  }, [activeNotif?.id, activeNotif?.sourceApp]);
  const [notifActionBusy, setNotifActionBusy] = React.useState(false);
  const [queuedNotifCount, setQueuedNotifCount] = React.useState(0);
  const [hudVolume, setHudVolume] = React.useState<{ level: number; muted: boolean } | null>(null);
  const [liveActivity, setLiveActivity] = React.useState<string | null>(null);
  const [compactActive, setCompactActive] = React.useState(false);
  const [mediaPlaying, setMediaPlaying] = React.useState(false);
  const spotifyPlayingVerifiedRef = React.useRef(false);
  const [mediaNotifStage, setMediaNotifStage] = React.useState<"label" | "track">("label");
  const [clock, setClock] = React.useState(() => formatSplitClock());

  const shellRef = React.useRef<HTMLDivElement | null>(null);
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
    activeMode: "idle",
    activityCategory: "unknown",
    activityConfidence: "low",
    appDisplayName: "",
    modeOverride: "auto",
    overrideExpiresSec: 0,
    suggestedMode: null,
    suggestedReason: null,
  });
  const overlayPolicyRef = React.useRef(overlayPolicy);
  overlayPolicyRef.current = overlayPolicy;
  const suggestionThrottleRef = React.useRef(new SuggestionThrottle());
  const [suggestionTick, setSuggestionTick] = React.useState(0);
  const [gamingMetrics, setGamingMetrics] = React.useState<LocalDeviceMetrics | null>(null);
  const [vpsPingMs, setVpsPingMs] = React.useState<number | null>(null);
  const [liveAppSec, setLiveAppSec] = React.useState<number>(0);
  const [liveAppName, setLiveAppName] = React.useState<string>("");
  const [proactiveSug, setProactiveSug] = React.useState<ProactiveSuggestion | null>(null);
  const [pendingMode, setPendingMode] = React.useState<string | null>(null);
  const mascotEngineRef = React.useRef(new MascotEngine());
  const breakCtrlRef = React.useRef(new BreakReminderController());
  const [mascotMsg, setMascotMsg] = React.useState<MascotMessageItem | null>(null);
  const [mascotPose, setMascotPose] = React.useState<MascotPose>("idle");
  const [mascotTyping, setMascotTyping] = React.useState(false);
  const [mascotMenuOpen, setMascotMenuOpen] = React.useState(false);
  const [modeMenuOpen, setModeMenuOpen] = React.useState(false);
  const modeMenuRef = React.useRef<HTMLDivElement | null>(null);
  const [mascotQueueCount, setMascotQueueCount] = React.useState(0);
  const mascotMsgRef = React.useRef<MascotMessageItem | null>(null);
  mascotMsgRef.current = mascotMsg;
  const mascotPoseTimerRef = React.useRef<number | null>(null);
  const mascotAnimFsmRef = React.useRef(new MascotAnimFsm());
  const greetingMachineRef = React.useRef(
    new GreetingStateMachine(settings.lastWelcomeDate || "", { persist: true }),
  );
  const welcomeFiredRef = React.useRef(false);
  const prevVoiceStateRef = React.useRef<string>("idle");
  const prevIdleRef = React.useRef<boolean>(false);
  const liveAppIdRef = React.useRef<string>("");
  const effectiveModeRef = React.useRef<AdaptiveMode>("idle");
  const mascotMenuOpenRef = React.useRef<boolean>(false);
  mascotMenuOpenRef.current = mascotMenuOpen;
  const recentTasksRef = React.useRef<VoiceSnapshot["recentTasks"]>([]);
  const [osReducedMotion, setOsReducedMotion] = React.useState(() =>
    typeof window !== "undefined" && typeof window.matchMedia === "function"
      ? window.matchMedia("(prefers-reduced-motion: reduce)").matches
      : false,
  );
  React.useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const onChange = (e: MediaQueryListEvent) => setOsReducedMotion(e.matches);
    mq.addEventListener?.("change", onChange);
    return () => mq.removeEventListener?.("change", onChange);
  }, []);
  const effectiveReducedMotion = Boolean(settings.reducedMotion || osReducedMotion);
  const prevVpsOnlineRef = React.useRef<boolean | null>(null);
  const activeFocusMetaRef = React.useRef<{ active: boolean; label: string }>({ active: false, label: "" });
  const captureFlushBusyRef = React.useRef(false);
  const onUpdateSettingsRef = React.useRef(onUpdateSettings);
  onUpdateSettingsRef.current = onUpdateSettings;

  // Flush queued offline Quick Captures automatically when connectivity returns
  const flushPendingCaptures = React.useCallback(async () => {
    if (captureFlushBusyRef.current) return;
    captureFlushBusyRef.current = true;
    try {
      const list = await desktopBridge.listQuickCaptures();
      const pending = list.filter((i) => i.syncStatus !== "synced").slice(0, 8);
      for (const item of pending) {
        const req = buildAoiCaptureRequest(item);
        try {
          const res = await desktopBridge.aoiPost<Record<string, unknown>>(req.endpoint, req.body);
          const remoteId =
            typeof res?.id === "string"
              ? res.id
              : typeof (res?.reminder as { id?: string } | undefined)?.id === "string"
                ? (res.reminder as { id: string }).id
                : typeof (res?.task as { id?: string } | undefined)?.id === "string"
                  ? (res.task as { id: string }).id
                  : null;
          await desktopBridge.markQuickCaptureSync(item.id, true, remoteId, null);
        } catch (err) {
          const msg = err instanceof Error ? err.message : "AOI unreachable";
          await desktopBridge.markQuickCaptureSync(item.id, false, null, msg);
          break; // stop on first failure until next reconnect
        }
      }
    } catch {
      // ignore offline error
    } finally {
      captureFlushBusyRef.current = false;
    }
  }, []);

  // Always-mounted offline Prayer reminder scheduler (persisted per-day Set + 2-min catch-up window)
  React.useEffect(() => {
    const STORE_KEY = "friday_fired_prayers_v1";
    const loadFired = (todayKey: string): Set<string> => {
      try {
        const raw = JSON.parse(localStorage.getItem(STORE_KEY) || "{}");
        if (raw && raw.date === todayKey && Array.isArray(raw.keys)) {
          return new Set<string>(raw.keys.map(String));
        }
      } catch {}
      return new Set<string>();
    };
    const saveFired = (todayKey: string, set: Set<string>) => {
      try {
        localStorage.setItem(STORE_KEY, JSON.stringify({ date: todayKey, keys: Array.from(set).slice(-32) }));
      } catch {}
    };
    const checkPrayer = () => {
      const s = latestSettingsRef.current;
      if (!s.prayerReminderAtTime && !s.prayerReminderBefore10m) return;
      const now = new Date();
      const todayKey = getLocalDateKey(now);
      const fired = loadFired(todayKey);
      const curMin = now.getHours() * 60 + now.getMinutes();
      const { city, items } = computeDailyPrayerSchedule(now, s.prayerCity, s.prayerShiftMin || 0);
      let changed = false;
      for (const p of items) {
        const keyAt = `at-${p.name}-${todayKey}`;
        const keyPre = `pre-${p.name}-${todayKey}`;
        // 2-minute catch-up window handles timer drift or brief PC sleep/wake
        if (s.prayerReminderAtTime && curMin >= p.totalMin && curMin <= p.totalMin + 2 && !fired.has(keyAt)) {
          fired.add(keyAt);
          changed = true;
          dispatchFridayNotification({
            source: "prayer",
            category: "prayer_time",
            title: `${p.name} time`,
            body: `${p.time} ${city.tzLabel} · ${city.name}`,
            priority: "high",
            dedupKey: keyAt,
            targetTab: "prayer",
          });
          if (s.prayerSound) playFridaySfx("greeting_chime", true, s.soundVolume);
          if (s.prayerPauseMedia) {
            void desktopBridge.getNativeMedia().then((m) => {
              if (m.playing) void desktopBridge.sendMediaCommand("play_pause");
            });
          }
        } else if (
          s.prayerReminderBefore10m &&
          curMin >= p.totalMin - 10 &&
          curMin <= p.totalMin - 8 &&
          !fired.has(keyPre)
        ) {
          fired.add(keyPre);
          changed = true;
          dispatchFridayNotification({
            source: "prayer",
            category: "prayer_upcoming",
            title: `${p.name} in 10m`,
            body: `${p.time} ${city.tzLabel} · ${city.name}`,
            priority: "normal",
            dedupKey: keyPre,
            targetTab: "prayer",
          });
          if (s.prayerSound) playFridaySfx("confirm_soft", true, s.soundVolume);
        }
      }
      if (changed) saveFired(todayKey, fired);
    };
    checkPrayer();
    const id = window.setInterval(checkPrayer, 20_000);
    return () => window.clearInterval(id);
  }, []);

  const mascotVisibility = getMascotVisibility(settings);

  const requestMascotAnim = React.useCallback(
    (
      nextState: MascotAnimState,
      opts?: {
        durationMs?: number;
        pose?: MascotPose;
        expression?: FridayExpression;
        force?: boolean;
        onExpire?: () => void;
      },
    ) => {
      const res = mascotAnimFsmRef.current.request(nextState, {
        nowMs: Date.now(),
        durationMs: opts?.durationMs,
        pose: opts?.pose,
        expression: opts?.expression,
        force: opts?.force,
      });
      if (!res.accepted) return false;
      const snap = res.snapshot;
      setMascotPose(snap.pose);
      setExpression(snap.expression);
      if (mascotPoseTimerRef.current !== null) {
        window.clearTimeout(mascotPoseTimerRef.current);
        mascotPoseTimerRef.current = null;
      }
      if (snap.expiresAtMs !== null) {
        const delay = Math.max(0, snap.expiresAtMs - Date.now());
        const gen = snap.generation;
        mascotPoseTimerRef.current = window.setTimeout(() => {
          mascotPoseTimerRef.current = null;
          if (mascotAnimFsmRef.current.expire(gen, Date.now())) {
            const idleSnap = mascotAnimFsmRef.current.getSnapshot();
            setMascotPose(idleSnap.pose);
            setExpression(idleSnap.expression);
            opts?.onExpire?.();
          }
        }, delay);
      }
      return true;
    },
    [],
  );

  const emitMascotReaction = React.useCallback(
    (
      eventId: MascotEventId,
      ctx: { appName?: string; durationLabel?: string; detail?: string; batteryPct?: number } = {},
      overrides: Partial<Pick<MascotMessageItem, "text" | "instant" | "durationMs" | "snoozeMinutes" | "compactOnly" | "action">> = {},
      opts?: { force?: boolean; allowInQuiet?: boolean },
    ) => {
      const s = latestSettingsRef.current;
      const vis = getMascotVisibility(s);
      if (vis === "hidden" && !opts?.force) return;
      if (!opts?.force && (s.mascotPaused || s.activityPrivateMode || s.notchLocked)) return;
      const isMilestone =
        eventId === "activity.focus_complete" ||
        eventId === "activity.task_complete" ||
        eventId === "activity.water_goal";
      const isWelcome = eventId.startsWith("welcome.");
      const isSystem = eventId.startsWith("system.") || eventId === "friday.error" || eventId === "friday.offline";
      const isUrgentOrAttention = isSystem || eventId === "friday.attention" || eventId === "friday.interrupted";
      if (!opts?.force) {
        if (isMilestone && s.mascotMilestonesEnabled === false) return;
        if (!isMilestone && !isWelcome && !isSystem && eventId !== "activity.break_gentle" && eventId !== "activity.break_strong" && s.mascotReactionsEnabled === false) {
          return;
        }
        // Respect Focus Mode & Game Mode: suppress non-urgent proactive reactions
        const mode = effectiveModeRef.current;
        const gameBlocked =
          (mode === "gaming" || overlayPolicyRef.current.gameModeActive) &&
          !isSystem &&
          eventId !== "app.game_launch";
        const focusBlocked =
          mode === "focus" &&
          !isUrgentOrAttention &&
          eventId !== "activity.focus_start" &&
          eventId !== "activity.focus_complete";
        if (gameBlocked || focusBlocked) {
          return;
        }
        if (
          !opts?.allowInQuiet &&
          !isSystem &&
          isQuietHours(new Date(), s.mascotQuietHoursEnabled, s.mascotQuietStartHour, s.mascotQuietEndHour)
        ) {
          return;
        }
      }
      const item = mascotEngineRef.current.buildMessage(eventId, s, ctx, overrides);
      if (!item) return;

      // Drive priority-aware rig FSM (never overrides active speaking/listening/notification!)
      const animState: MascotAnimState = isWelcome
        ? "greeting"
        : eventId === "presence.returning_context" || eventId === "activity.return_from_idle"
          ? "returning"
          : eventId === "presence.away"
            ? "away"
            : isMilestone
              ? "happy"
              : eventId === "friday.done"
                ? "success"
                : eventId === "friday.attention"
                  ? "needs_input"
                  : eventId === "friday.confused"
                    ? "confused"
                    : eventId === "friday.recovery"
                      ? "recovering"
                      : eventId === "friday.interrupted"
                        ? "interrupted"
                        : eventId === "friday.working"
                          ? "working"
                          : eventId === "friday.waiting"
                            ? "waiting"
                            : eventId === "friday.listening"
                              ? "listening"
                              : eventId === "activity.break_gentle" || eventId === "activity.break_strong" || isSystem
                                ? "notification"
                                : eventId === "friday.processing"
                                  ? "thinking"
                                  : eventId === "app.focus_launch" || eventId === "app.game_launch" || eventId === "mascot.peek"
                                    ? "greeting"
                                    : eventId === "mascot.goodbye"
                                      ? "dismissed"
                                      : "curious";
      requestMascotAnim(animState, {
        pose: item.pose,
        expression: item.expression,
        durationMs: Math.min(item.durationMs + 400, 4800),
        force: opts?.force,
        onExpire:
          animState === "greeting"
            ? () => {
                greetingMachineRef.current.transition({
                  type: "greeting_ended",
                  nowMs: Date.now(),
                  localDateKey: getLocalDateKey(),
                });
              }
            : undefined,
      });

      if (s.mascotBubbleEnabled === false && !opts?.force) {
        return;
      }
      // Prevent overlapping bubbles while Quick Panel is open or active voice stage owns the Notch
      if (!opts?.force && !isUrgentOrAttention && (mascotMenuOpenRef.current || voiceBusyRef.current)) {
        return;
      }
      const { active } = mascotEngineRef.current.enqueue(item);
      setMascotMsg(active);
      setMascotQueueCount(mascotEngineRef.current.getQueueLength());
      if (item.category === "milestone") {
        playFridaySfx("happy_sparkle", s.soundEnabled && s.soundMascot !== false, s.soundVolume);
      } else if (item.category === "welcome") {
        playFridaySfx("greeting_chime", s.soundEnabled && s.soundMascot !== false, s.soundVolume);
      } else if (item.eventId === "friday.error") {
        playFridaySfx("error_gentle", s.soundEnabled && s.soundMascot !== false, s.soundVolume);
      }
    },
    [requestMascotAnim],
  );

  const dismissMascotMsg = React.useCallback(
    (msg?: MascotMessageItem, isAuto = false) => {
      if (!isAuto) {
        greetingMachineRef.current.transition({
          type: "greeting_dismissed",
          nowMs: Date.now(),
          localDateKey: getLocalDateKey(),
        });
        if (msg && (msg.eventId === "activity.break_gentle" || msg.eventId === "activity.break_strong")) {
          breakCtrlRef.current.dismiss(
            liveAppIdRef.current || overlayPolicyRef.current.foregroundExe || "app",
            msg.eventId === "activity.break_strong" ? "strong" : "gentle",
          );
        }
      }
      const next = mascotEngineRef.current.dismissActive();
      setMascotMsg(next);
      setMascotQueueCount(mascotEngineRef.current.getQueueLength());
      if (!next) {
        if (!isAuto) {
          requestMascotAnim("dismissed", { durationMs: 360, force: true });
        } else {
          const snap = mascotAnimFsmRef.current.getSnapshot();
          if (snap.state === "greeting" || snap.state === "notification" || snap.state === "curious" || snap.state === "returning") {
            const idleSnap = mascotAnimFsmRef.current.reset(Date.now());
            setMascotPose(idleSnap.pose);
            setExpression(idleSnap.expression);
          }
        }
      } else {
        requestMascotAnim("notification", {
          pose: next.pose,
          expression: next.expression,
          durationMs: Math.min(next.durationMs + 400, 4800),
          force: true,
        });
      }
    },
    [requestMascotAnim],
  );

  React.useEffect(() => {
    return () => {
      if (mascotPoseTimerRef.current !== null) window.clearTimeout(mascotPoseTimerRef.current);
    };
  }, []);

  // Once-per-session login welcome (waits for canonical settings hydration; guarded by Rust AtomicBool + quiet hours + fullscreen/lock checks)
  React.useEffect(() => {
    if (!canonicalOverlay || welcomeFiredRef.current) return;
    welcomeFiredRef.current = true;
    let cancelled = false;
    let delayTimer: number | null = null;
    void desktopBridge
      .claimStartupWelcome()
      .then((claimed) => {
        if (cancelled || !claimed) return;
        const s = latestSettingsRef.current;
        const pol = overlayPolicyRef.current;
        const isFsGame = Boolean(
          pol.gameModeActive || pol.mode === "suppressed_fullscreen" || pol.mode === "game_mode",
        );
        if (
          !shouldTriggerWelcome({
            settings: s,
            alreadyShown: false,
            isFullscreenOrGame: isFsGame,
            isLocked: Boolean(s.notchLocked),
            now: new Date(),
          })
        ) {
          return;
        }
        const delayMs = Math.max(0, Math.min(30, s.mascotWelcomeDelaySec ?? 2)) * 1000;
        delayTimer = window.setTimeout(() => {
          if (cancelled) return;
          const cur = latestSettingsRef.current;
          const curPol = overlayPolicyRef.current;
          if (
            !shouldTriggerWelcome({
              settings: cur,
              alreadyShown: false,
              isFullscreenOrGame: Boolean(
                curPol.gameModeActive || curPol.mode === "suppressed_fullscreen" || curPol.mode === "game_mode",
              ),
              isLocked: Boolean(cur.notchLocked),
              now: new Date(),
            })
          ) {
            return;
          }
          const todayKey = getLocalDateKey(new Date());
          const gate = greetingMachineRef.current.transition({
            type: "app_boot",
            nowMs: Date.now(),
            localDateKey: todayKey,
            lastWelcomeDate: cur.lastWelcomeDate || "",
          });
          if (!gate.shouldGreet) {
            return;
          }
          const evId = resolveTimeOfDayWelcomeEvent(new Date(), !cur.mascotFirstLaunchSeen);
          greetingMachineRef.current.transition({
            type: "greeting_shown",
            nowMs: Date.now(),
            localDateKey: todayKey,
          });
          emitMascotReaction(evId);
          if (!cur.mascotFirstLaunchSeen || cur.lastWelcomeDate !== todayKey) {
            onUpdateSettingsRef.current({
              ...cur,
              mascotFirstLaunchSeen: true,
              lastWelcomeDate: todayKey,
            });
          }
        }, delayMs);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
      if (delayTimer !== null) window.clearTimeout(delayTimer);
    };
  }, [canonicalOverlay, emitMascotReaction]);

  // Listen for Settings live previews & real MiniApp milestone events
  React.useEffect(() => {
    const onMascotEv = (ev: Event) => {
      const detail = (ev as CustomEvent<{ eventId?: MascotEventId; appName?: string; detail?: string }>).detail;
      if (detail?.eventId) {
        emitMascotReaction(detail.eventId, { appName: detail.appName, detail: detail.detail });
      }
    };
    let alive = true;
    let unlistenPreview = () => {};
    void desktopBridge
      .listen<{ pose: MascotPose; text?: string | null }>("mascot-preview", (payload) => {
        if (!alive) return;
        const pose = payload?.pose || "welcome";
        emitMascotReaction(
          pose === "celebration"
            ? "activity.focus_complete"
            : pose === "reminder"
              ? "activity.break_gentle"
              : pose === "goodbye"
                ? "mascot.goodbye"
                : pose === "thinking"
                  ? "friday.processing"
                  : pose === "sleepy"
                    ? "welcome.night"
                    : "welcome.returning",
          { appName: "Visual Studio Code", durationLabel: "2h" },
          { text: payload?.text || undefined, durationMs: 6000 },
          { force: true, allowInQuiet: true },
        );
        requestMascotAnim(
          pose === "thinking"
            ? "thinking"
            : pose === "talking"
              ? "speaking"
              : pose === "sleepy"
                ? "sleeping"
                : pose === "goodbye"
                  ? "dismissed"
                  : pose === "celebration" || pose === "happy"
                    ? "happy"
                    : "greeting",
          { pose, expression: poseToDefaultExpression(pose), durationMs: 6000, force: true },
        );
      })
      .then((fn) => {
        if (!alive) {
          fn();
          return;
        }
        unlistenPreview = fn;
      });
    window.addEventListener("friday-mascot-event", onMascotEv);
    return () => {
      alive = false;
      window.removeEventListener("friday-mascot-event", onMascotEv);
      unlistenPreview();
    };
  }, [emitMascotReaction, requestMascotAnim]);

  // React to real voice assistant & recovery state transitions via single priority-aware MascotAnimFsm
  React.useEffect(() => {
    recentTasksRef.current = voiceSnap.recentTasks;
    const prev = prevVoiceStateRef.current;
    const cur = voiceSnap.state;
    const rec = voiceSnap.recoveryState;
    const isRecovering =
      rec === "REINITIALIZE_CAPTURE" ||
      rec === "RESTART_DETECTOR" ||
      rec === "VERIFY_FRAME_FLOW" ||
      rec === "STALLED_DETECTED";
    const key = `${cur}|${isRecovering ? rec : ""}`;
    if (prev === key) return;
    prevVoiceStateRef.current = key;

    if (cur === "listening" || cur === "speech_detected" || cur === "wake_detected") {
      // Clear non-urgent proactive bubbles when active listening takes over so nothing collides
      const activeBubble = mascotEngineRef.current.getActive();
      if (activeBubble && activeBubble.priority !== "urgent") {
        mascotEngineRef.current.clear();
        setMascotMsg(null);
        setMascotQueueCount(0);
      }
      setMascotMenuOpen(false);
      requestMascotAnim("listening", { force: true });
    } else if (cur === "clarifying" || cur === "awaiting_confirmation") {
      requestMascotAnim("needs_input", { force: true });
    } else if (cur === "thinking" || cur === "understanding" || cur === "connecting_provider") {
      requestMascotAnim("thinking", { force: true });
    } else if (cur === "executing") {
      requestMascotAnim("working", { force: true });
    } else if (cur === "speaking") {
      requestMascotAnim("speaking", { force: true });
    } else if (cur === "interrupted" || cur === "cancelled") {
      requestMascotAnim("interrupted", { durationMs: 1100, force: true });
    } else if (cur === "completed") {
      requestMascotAnim("success", { durationMs: 1800, force: true });
    } else if (cur === "error" && voiceSnap.errorText) {
      requestMascotAnim("confused", { pose: "error", expression: "annoyed", durationMs: 2400, force: true });
      emitMascotReaction("friday.error", { detail: voiceSnap.errorText.slice(0, 72) });
    } else if (isRecovering) {
      requestMascotAnim("recovering", { force: true });
    } else if (cur === "idle") {
      // Prune expired bubbles that sat shadowed while voice stage was active
      if (mascotEngineRef.current.pruneExpired(Date.now())) {
        setMascotMsg(mascotEngineRef.current.getActive());
        setMascotQueueCount(mascotEngineRef.current.getQueueLength());
      }
      const snap = mascotAnimFsmRef.current.getSnapshot();
      if (
        snap.state === "listening" ||
        snap.state === "speaking" ||
        snap.state === "thinking" ||
        snap.state === "working" ||
        snap.state === "waiting" ||
        snap.state === "needs_input" ||
        snap.state === "recovering" ||
        snap.state === "focused"
      ) {
        const idleSnap = mascotAnimFsmRef.current.reset(Date.now());
        setMascotPose(idleSnap.pose);
        setExpression(idleSnap.expression);
      } else {
        requestMascotAnim("idle");
      }
    }
  }, [voiceSnap.state, voiceSnap.recoveryState, voiceSnap.errorText, voiceSnap.recentTasks, emitMascotReaction, requestMascotAnim]);

  // Subscribe to typed native Windows lifecycle events from workspace_monitor.rs.
  // ONLY genuinely new post-baseline `process_started` events may greet; focus switches,
  // secondary-monitor activation, window creation, moves, minimizes, and restores stay silent!
  React.useEffect(() => {
    let alive = true;
    let unlisten = () => {};
    void desktopBridge
      .listen<WorkspaceLifecycleEvent[]>("workspace-lifecycle-events", (events) => {
        if (!alive || !Array.isArray(events) || events.length === 0) return;
        const s = latestSettingsRef.current;
        const pol = overlayPolicyRef.current;
        const now = new Date();
        const nowMs = now.getTime();
        const todayKey = getLocalDateKey(now);
        const isFs = Boolean(pol.mode === "suppressed_fullscreen" || pol.mode === "suppressed_lock_screen");

        for (const ev of events) {
          const isSelf = /^(friday|friday desktop)$/i.test((ev.displayName || "").trim());
          const decision = greetingMachineRef.current.evaluateLifecycleEvent({
            eventType: ev.eventType,
            appId: ev.appId,
            displayName: ev.displayName,
            category: ev.category || "general",
            processInstanceId: ev.processInstanceId,
            appSessionId: ev.appSessionId,
            processLifetimeMs: ev.processLifetimeMs,
            activeDurationMs: ev.foregroundDurationMs,
            isInitialSnapshot: Boolean(ev.isInitialSnapshot),
            isFridaySelf: isSelf,
            isFullscreenOrGame: isFs,
            personality: s.mascotPersonality,
            nowMs,
            localDateKey: todayKey,
            hourOfDay: now.getHours(),
          });
          if (decision.shouldGreet && decision.text && !isFs) {
            const cat = (ev.category || "general").toLowerCase();
            const action =
              cat === "gaming"
                ? { label: "Stats", kind: "open_device" as const }
                : cat === "development" || cat === "productivity"
                  ? { label: "Focus", kind: "open_focus" as const }
                  : undefined;
            emitMascotReaction(
              decision.eventId === "app.game_launch" ? "app.game_launch" : "app.focus_launch",
              { appName: ev.displayName },
              { text: decision.text, action },
            );
          }
        }
      })
      .then((fn) => {
        if (!alive) {
          fn();
          return;
        }
        unlisten = fn;
      });
    return () => {
      alive = false;
      unlisten();
    };
  }, [emitMascotReaction]);

  const voiceBusyRef = React.useRef(false);
  voiceBusyRef.current = voiceSnap.state !== "idle" || voiceSnap.activeTasks.length > 0;

  React.useEffect(() => {
    if (canonicalOverlay) {
      setOverlayPolicy(canonicalOverlay);
      if (
        !canonicalOverlay.allowHoverExpand &&
        !canonicalOverlay.explicitlySummoned &&
        !voiceBusyRef.current
      ) {
        setIslandState("collapsed");
      }
    }
  }, [canonicalOverlay]);

  React.useEffect(() => {
    voiceCtrlRef.current?.updateSettings(settings);
  }, [settings]);

  React.useEffect(() => {
    const ctrl = new FridayVoiceController(latestSettingsRef.current);
    voiceCtrlRef.current = ctrl;
    let prevState: VoiceSnapshot["state"] = ctrl.getSnapshot().state;
    const unsub = ctrl.subscribe((snap) => {
      const stateChanged = snap.state !== prevState;
      prevState = snap.state;
      setVoiceSnap(snap);
      const isBusy = snap.state !== "idle" || snap.activeTasks.length > 0;
      if (isBusy && stateChanged) {
        const pol = overlayPolicyRef.current;
        const cfg = latestSettingsRef.current;
        const blockedByGamePolicy =
          pol.gameModeActive &&
          !pol.explicitlySummoned &&
          cfg.gameModeVoiceEnabled === false &&
          !cfg.voiceGameModeManualOverride;
        if ((snap.state === "wake_detected" || snap.state === "listening") && !blockedByGamePolicy) {
          // Expand Notch visually WITHOUT calling setIslandFocusable(true) so user keeps keyboard focus!
          // Never demote an already-pinned or chat_open island back to plain "expanded".
          setIslandState((cur) => (cur === "pinned" || cur === "chat_open" ? cur : "expanded"));
        }
      }
    });
    ctrl.syncWakeListener();
    return () => {
      void desktopBridge.setOverlayTransientActivity(false);
      unsub();
      ctrl.dispose();
      if (voiceCtrlRef.current === ctrl) {
        voiceCtrlRef.current = null;
      }
    };
  }, []);

  const voiceBusy =
    voiceSnap.state !== "idle" ||
    voiceSnap.activeTasks.length > 0;

  const handleVoiceMicClick = () => {
    const ctrl = voiceCtrlRef.current;
    if (!ctrl) return;
    // Left-clicking a muted mic MUST unmute immediately (never trap the user behind right-click!)
    if (voiceSnap.globallyMuted || settings.voiceGlobalMute) {
      ctrl.setGlobalMute(false);
      onUpdateSettings({ ...settings, voiceGlobalMute: false });
      return;
    }
    if (
      voiceSnap.state === "listening" ||
      voiceSnap.state === "speech_detected" ||
      voiceSnap.state === "initializing_mic" ||
      voiceSnap.state === "connecting_provider"
    ) {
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
      const curSettings = latestSettingsRef.current;
      if (!curSettings.showNotifications) return;
      if (curSettings.desktopNotchEnabled === false && ev.reminderId) return;
      if (overlayPolicyRef.current.gameModeActive && !shouldShowNotificationInGameMode(ev, curSettings)) {
        return;
      }
      const inFocus =
        !overlayPolicyRef.current.gameModeActive &&
        curSettings.adaptiveModeEnabled !== false &&
        (overlayPolicyRef.current.modeOverride === "focus" ||
          (overlayPolicyRef.current.modeOverride !== "idle" &&
            overlayPolicyRef.current.modeOverride !== "media" &&
            overlayPolicyRef.current.activeMode === "focus"));
      if (inFocus && !shouldShowNotificationInFocusMode(ev, curSettings)) {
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
  const lastWinSizeRef = React.useRef<{ w: number; h: number; top: number }>({
    w: COLLAPSED_DIMS.width,
    h: COLLAPSED_DIMS.height,
    top: 0,
  });

  const isFloating = settings.notchStyle === "floating";
  const floatingTopOffset = isFloating
    ? Math.max(4, Math.min(32, Math.round(settings.floatingTopOffsetPx ?? FLOATING_DEFAULT_TOP_OFFSET_PX)))
    : 0;

  const expanded = isIslandExpanded(islandState);
  const chatOpen = islandState === "chat_open";

  React.useEffect(() => {
    greetingMachineRef.current.transition({
      type: chatOpen ? "conversation_start" : "conversation_end",
      nowMs: Date.now(),
      localDateKey: getLocalDateKey(),
    });
  }, [chatOpen]);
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

  const effectiveMode = React.useMemo(
    () => resolveEffectiveMode(overlayPolicy, settings, mediaPlaying),
    [overlayPolicy, settings, mediaPlaying],
  );
  effectiveModeRef.current = effectiveMode;
  const modeTheme = MODE_THEMES[effectiveMode];
  const modeAccent = resolveAccentHex(effectiveMode, settings.notchAccentPreset);
  const earColor = "var(--bg-notch)";
  const rawAppName = (liveAppName || overlayPolicy.appDisplayName || "").trim();
  const cleanAppName = /^(friday|friday desktop)$/i.test(rawAppName) ? "" : rawAppName;
  const suggestionKey = overlayPolicy.suggestedMode
    ? `${overlayPolicy.suggestedMode}:${overlayPolicy.foregroundExe || "any"}`
    : null;
  const activeSuggestionVisible = React.useMemo(
    () =>
      Boolean(
        settings.smartSuggestionsEnabled !== false &&
          overlayPolicy.suggestedMode &&
          overlayPolicy.suggestedReason &&
          suggestionKey &&
          suggestionThrottleRef.current.shouldShow(suggestionKey),
      ),
    [settings.smartSuggestionsEnabled, overlayPolicy.suggestedMode, overlayPolicy.suggestedReason, suggestionKey, suggestionTick],
  );
  const proactiveVisible = React.useMemo(
    () =>
      Boolean(
        settings.smartSuggestionsEnabled !== false &&
          !activeSuggestionVisible &&
          effectiveMode !== "gaming" &&
          effectiveMode !== "focus" &&
          !mascotMenuOpen &&
          proactiveSug &&
          suggestionThrottleRef.current.shouldShow(proactiveSug.id),
      ),
    [settings.smartSuggestionsEnabled, activeSuggestionVisible, effectiveMode, mascotMenuOpen, proactiveSug, suggestionTick],
  );
  const showModeStrip = Boolean(settings.adaptiveModeEnabled !== false || effectiveMode === "gaming");
  const matchedGameProfile = React.useMemo(
    () => matchGameProfile(overlayPolicy.foregroundExe, settings.gameProfiles),
    [overlayPolicy.foregroundExe, settings.gameProfiles],
  );
  const showGamingHud = Boolean(
    effectiveMode === "gaming" &&
      settings.gamingShowMetricsHud !== false &&
      (matchedGameProfile ? matchedGameProfile.hudVisible : true),
  );
  const showMascotBubble = Boolean(mascotMsg && mascotVisibility !== "hidden");
  const showSuggestionBar = Boolean(
    !showMascotBubble &&
      (activeSuggestionVisible ||
        (proactiveVisible && activeTab !== "launcher" && activeTab !== "media")),
  );
  const contextStripRows = (showGamingHud ? 1 : 0) + (showSuggestionBar ? 1 : 0);
  const showFocusLiveActivity = Boolean(
    settings.liveActivityPill &&
      liveActivity &&
      !(settings.focusShowTimerIndicator === false && /^(Focus|Paused)\b/.test(liveActivity)),
  );
  const showCollapsedActivity = Boolean(
    settings.activityShowInCollapsed &&
      !expanded &&
      !voiceBusy &&
      !hudVolume &&
      !activeNotif &&
      !hudToast &&
      !showFocusLiveActivity &&
      !settings.activityPaused &&
      !settings.activityPrivateMode &&
      cleanAppName,
  );

  // Poll lightweight live session label/timer + evaluate intelligent break reminders & away/return presence
  React.useEffect(() => {
    if (!canonicalOverlay) {
      return;
    }
    if (
      !settings.activityShowInCollapsed &&
      !expanded &&
      settings.mascotBreakRemindersEnabled === false &&
      mascotVisibility === "hidden"
    ) {
      return;
    }
    let alive = true;
    const poll = () => {
      void desktopBridge
        .getActivityLiveStatus()
        .then((st) => {
          if (!alive) return;
          setLiveAppName(st.currentDisplayName || "");
          setLiveAppSec(st.currentSessionSec || 0);
          liveAppIdRef.current = st.currentAppId || overlayPolicyRef.current.foregroundExe || "";

          // Gentle away transition (no noisy bubble, just sleepy rig state when idle)
          if (!prevIdleRef.current && st.isIdle) {
            requestMascotAnim("away");
          }

          // Return from idle break reaction (real idle->active transition, strictly verified state only)
          if (prevIdleRef.current && !st.isIdle) {
            const resumable = (recentTasksRef.current || []).find(
              (t) => t.status === "awaiting_approval" || t.status === "partially_completed" || t.status === "running",
            );
            const verifiedDetail = buildVerifiedPresenceDetail({
              spotifyPlayingVerified: spotifyPlayingVerifiedRef.current,
              resumableTaskLabel: resumable?.goal ? resumable.goal.slice(0, 48) : undefined,
            });
            if (verifiedDetail) {
              emitMascotReaction("presence.returning_context", { detail: verifiedDetail });
            } else {
              emitMascotReaction("activity.return_from_idle");
            }
          }
          prevIdleRef.current = Boolean(st.isIdle);

          // Activity-aware break reminder evaluation (zero extra polling timer!)
          const pol = overlayPolicyRef.current;
          const isFsGame = Boolean(
            pol.gameModeActive || pol.mode === "suppressed_fullscreen" || pol.mode === "game_mode",
          );
          const decision = breakCtrlRef.current.evaluate({
            status: st,
            settings: latestSettingsRef.current,
            isFullscreenOrGame: isFsGame,
          });
          if (decision) {
            emitMascotReaction(
              decision.tier === "strong" ? "activity.break_strong" : "activity.break_gentle",
              {
                appName: decision.appName,
                durationLabel: formatMinutesLabel(decision.continuousMin),
              },
              {
                snoozeMinutes: latestSettingsRef.current.mascotBreakSnoozeMin ?? 15,
                compactOnly: decision.compactOnly,
                durationMs: Math.max(9000, (latestSettingsRef.current.mascotBubbleDurationSec ?? 6) * 1000),
              },
            );
          }
        })
        .catch(() => {});
    };
    poll();
    // Phase 9 optimization: halve idle poll cadence (8s vs 4s) when collapsed and break reminders are off
    const pollMs = expanded || settings.mascotBreakRemindersEnabled ? 4000 : 8000;
    const id = window.setInterval(poll, pollMs);
    return () => {
      alive = false;
      window.clearInterval(id);
    };
  }, [canonicalOverlay, settings.activityShowInCollapsed, settings.mascotBreakRemindersEnabled, mascotVisibility, expanded, emitMascotReaction, requestMascotAnim]);

  // Low-frequency proactive contextual assistance (every 2 min when expanded or idle, never during gaming)
  React.useEffect(() => {
    if (settings.smartSuggestionsEnabled === false || effectiveMode === "gaming") {
      setProactiveSug(null);
      return;
    }
    let alive = true;
    const poll = () => {
      void desktopBridge
        .getActivityProactiveSuggestion()
        .then((s) => {
          if (alive) setProactiveSug(s);
        })
        .catch(() => {});
    };
    poll();
    const id = window.setInterval(poll, 120_000);
    return () => {
      alive = false;
      window.clearInterval(id);
    };
  }, [settings.smartSuggestionsEnabled, effectiveMode]);

  // Sample real system metrics (from Rust's cached snapshot) only while Gaming HUD is active & permitted
  React.useEffect(() => {
    if (!showGamingHud || !settings.permissions.systemTelemetry) {
      setGamingMetrics(null);
      return;
    }
    let alive = true;
    const poll = () => {
      void desktopBridge
        .getLocalDeviceMetrics()
        .then((m) => {
          if (!alive) return;
          setGamingMetrics(m);
          if (m.gpu?.available && m.gpu.temperatureC != null && m.gpu.temperatureC >= 86) {
            emitMascotReaction("system.resource_warn", { detail: `GPU at ${Math.round(m.gpu.temperatureC)}°C` });
          } else if (m.ramPercent >= 94) {
            emitMascotReaction("system.resource_warn", { detail: `RAM usage at ${Math.round(m.ramPercent)}%` });
          }
        })
        .catch(() => {});
    };
    poll();
    const id = window.setInterval(poll, 2500);
    return () => {
      alive = false;
      window.clearInterval(id);
    };
  }, [showGamingHud, settings.permissions.systemTelemetry]);

  React.useEffect(() => {
    if (!showGamingHud || !expanded) {
      return;
    }
    let alive = true;
    const ping = () => {
      void desktopBridge
        .aoiPingVps()
        .then((p) => {
          if (!alive) return;
          setVpsPingMs(p.online ? p.latencyMs : null);
          if (prevVpsOnlineRef.current === true && !p.online) {
            emitMascotReaction("friday.offline");
          } else if (prevVpsOnlineRef.current === false && p.online) {
            emitMascotReaction("friday.reconnected");
            void flushPendingCaptures();
          }
          prevVpsOnlineRef.current = Boolean(p.online);
        })
        .catch(() => {});
    };
    ping();
    const id = window.setInterval(ping, 10_000);
    return () => {
      alive = false;
      window.clearInterval(id);
    };
  }, [showGamingHud, expanded]);

  // Single authoritative mode mutation (no racing double-write with onUpdateSettings!)
  const applyModeOverride = React.useCallback(
    (nextMode: "auto" | AdaptiveMode, durationMin = 0) => {
      if (pendingMode) return;
      setPendingMode(nextMode);
      void desktopBridge
        .setAdaptiveModeOverride(nextMode, durationMin)
        .then((st) => {
          setOverlayPolicy(st);
        })
        .catch(() => {
          showToast("Mode change failed", false);
        })
        .finally(() => {
          setPendingMode(null);
        });
    },
    [pendingMode, showToast],
  );

  const collapsedDims = React.useMemo(() => {
    if (voiceBusy && !expanded) {
      return { width: 214, height: isFloating ? 30 : 26, radiusBottom: isFloating ? 15 : 13 };
    }
    if (hudVolume) {
      return { width: 196, height: isFloating ? 30 : 26, radiusBottom: isFloating ? 15 : 13 };
    }
    if (activeNotif) {
      if (activeNotif.reminderId && isUrgentSeverity(activeNotif.severity)) {
        return { width: 326, height: notifSnoozeOpen ? 104 : 80, radiusBottom: 18 };
      }
      if (activeNotif.category === "media_track") {
        const shownText =
          mediaNotifStage === "label"
            ? "Now Playing"
            : activeNotif.body
              ? `${activeNotif.title} · ${activeNotif.body}`
              : activeNotif.title;
        const w = Math.max(146, Math.min(268, Math.round(54 + shownText.length * 6.4)));
        return { width: w, height: isFloating ? 32 : 30, radiusBottom: isFloating ? 16 : 15 };
      }
      if (activeNotif.reminderId) {
        return { width: 302, height: notifSnoozeOpen ? 98 : 70, radiusBottom: 16 };
      }
      const needsWide =
        activeNotif.priority === "high" ||
        activeNotif.isOverdue ||
        activeNotif.category === "prayer_time" ||
        activeNotif.category === "prayer_upcoming" ||
        activeNotif.category === "todo_deadline" ||
        activeNotif.category === "water_reminder";
      return { width: needsWide ? 312 : 222, height: isFloating ? 30 : 28, radiusBottom: isFloating ? 15 : 14 };
    }
    if (hudToast) {
      return { width: 204, height: isFloating ? 30 : 26, radiusBottom: isFloating ? 15 : 13 };
    }
    if (showFocusLiveActivity) {
      return { width: isFloating ? 168 : 152, height: isFloating ? 28 : 22, radiusBottom: isFloating ? 14 : 11 };
    }
    if (mascotMsg && !expanded && mascotVisibility !== "hidden" && mascotMsg.compactOnly) {
      return { width: 320, height: isFloating ? 32 : 30, radiusBottom: isFloating ? 16 : 14 };
    }
    if (showGamingHud && !expanded) {
      return { width: 224, height: isFloating ? 28 : 24, radiusBottom: isFloating ? 14 : 12 };
    }
    if (showCollapsedActivity) {
      return { width: 196, height: isFloating ? 28 : 22, radiusBottom: isFloating ? 14 : 11 };
    }
    if (mascotMsg && !expanded && mascotVisibility !== "hidden") {
      return { width: 334, height: 74, radiusBottom: 14 };
    }
    if (settings.notchLocked) {
      return { width: 98, height: isFloating ? 28 : 20, radiusBottom: isFloating ? 14 : 10 };
    }
    if (isFloating) {
      return FLOATING_COMPACT_DIMS;
    }
    if (compactActive || !settings.minimalNotch) {
      return { width: 184, height: 26, radiusBottom: 13 };
    }
    return COLLAPSED_DIMS;
  }, [
    isFloating,
    voiceBusy,
    expanded,
    settings.minimalNotch,
    settings.notchLocked,
    showFocusLiveActivity,
    showGamingHud,
    showCollapsedActivity,
    hudToast,
    hudVolume,
    activeNotif,
    mediaNotifStage,
    notifSnoozeOpen,
    compactActive,
    mascotMsg,
    mascotVisibility,
  ]);

  const targetDims = React.useMemo(
    () => {
      if (expanded && quickCaptureOpen && !chatOpen) {
        return { width: 416, height: 238, radiusBottom: 18 };
      }
      return expanded
        ? getTargetExpandedDimensions(activeTab, {
            chatOpen,
            lyricsOpen,
            contextStripRows,
            mascotBubbleOpen: Boolean(mascotMsg && !chatOpen && !voiceBusy && mascotVisibility !== "hidden"),
            voiceBusy,
          })
        : collapsedDims;
    },
    [expanded, quickCaptureOpen, activeTab, chatOpen, lyricsOpen, contextStripRows, collapsedDims, mascotMsg, voiceBusy, mascotVisibility],
  );

  React.useEffect(() => {
    const id = window.setInterval(() => setClock(formatSplitClock()), 15000);
    return () => window.clearInterval(id);
  }, []);

  // Dependency-aware Weather invalidation + lifecycle-independent SWR background refresh
  const prevWeatherScopeRef = React.useRef<string>(settings.weatherLocation.trim().toLowerCase());
  React.useEffect(() => {
    const nextScope = settings.weatherLocation.trim().toLowerCase();
    if (prevWeatherScopeRef.current && prevWeatherScopeRef.current !== nextScope) {
      notchDataCache.invalidate(`weather:${prevWeatherScopeRef.current}`);
      prevWeatherScopeRef.current = nextScope;
    }
  }, [settings.weatherLocation]);

  React.useEffect(() => {
    const refreshIfStale = () => {
      if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
      if (typeof navigator !== "undefined" && navigator.onLine === false) return;
      const activeLoc = resolveActiveWeatherLocation(settings);
      const locKey = weatherCacheKeyForLocation(activeLoc);
      if (!notchDataCache.getEntry(locKey) || notchDataCache.getEntry(locKey)?.stale) {
        void notchDataCache
          .fetch(
            locKey,
            () =>
              fetchWeatherForSavedLocation(activeLoc, {
                aoiBaseUrl: settings.aoiBaseUrl,
                force: false,
              }),
            {
              ...NOTCH_CACHE_POLICIES.weather,
              scope: activeLoc.id,
              validate: (w) => Boolean(w && (w.temp !== undefined || w.hourly.length > 0 || w.daily.length > 0)),
            },
          )
          .catch(() => {});
      }
      if (notchDataCache.getEntry("tasks:pocketdock")?.stale) {
        window.dispatchEvent(new Event("friday-tasks-updated"));
      }
      if (notchDataCache.getEntry("calendar:events")?.stale) {
        window.dispatchEvent(new Event("friday-reminders-updated"));
      }
    };
    window.addEventListener("online", refreshIfStale);
    const id = window.setInterval(refreshIfStale, 5 * 60_000);
    return () => {
      window.removeEventListener("online", refreshIfStale);
      window.clearInterval(id);
    };
  }, [settings.aoiBaseUrl, settings.weatherLocations, settings.weatherSelectedLocationId, settings.weatherRememberLastSelection]);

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
              cpuFreqMhz: d.cpuFreqMhz ?? null,
              ramUsedGb: Number(d.ramUsedGb.toFixed(1)),
              ramTotalGb: Number(d.ramTotalGb.toFixed(0)),
              gpuName: d.gpu.available ? d.gpu.name : null,
              gpuPercent: d.gpu.utilizationPercent != null ? Math.round(d.gpu.utilizationPercent) : null,
              gpuClockMhz: d.gpu.clockMhz ?? null,
              gpuTempC: d.gpu.temperatureC != null ? Math.round(d.gpu.temperatureC) : null,
              batteryPresent: d.battery.present,
              batteryPercent: d.battery.percent ?? null,
              acOnline: !d.battery.present || d.battery.charging,
            };
            const curPol = overlayPolicyRef.current;
            if (curPol.gameModeActive) {
              const gp = matchGameProfile(curPol.foregroundExe, latestSettingsRef.current.gameProfiles);
              modules.game = {
                active: true,
                name: gp?.displayName || curPol.appDisplayName || curPol.foregroundExe || "Game",
                fps: null,
                fpsProvider: "unavailable",
                gpuTempC: d.gpu.temperatureC != null ? Math.round(d.gpu.temperatureC) : null,
                gpuClockMhz: d.gpu.clockMhz ?? null,
                vramUsedMb: d.gpu.memoryUsedMb ?? null,
                cpuFreqMhz: d.cpuFreqMhz ?? null,
              };
            }
          }
        }

        // Sanitized live activity & focus metadata + secondary monitor apps (zero raw titles/paths/clipboard!)
        const polNow = overlayPolicyRef.current;
        let sessionSec = 0;
        let visibleOtherMonitors: Array<{ displayName: string; monitorLabel: string }> = [];
        try {
          const [actLive, wsSnap] = await Promise.all([
            desktopBridge.getActivityLiveStatus(),
            desktopBridge.getWorkspaceSnapshot(),
          ]);
          sessionSec = actLive.currentSessionSec || 0;
          const seenOther = new Set<string>();
          for (const w of wsSnap.visibleOtherMonitors ?? []) {
            const dn = (w.displayName || "").replace(/\.exe$/i, "").trim();
            if (!dn || /^(friday|friday desktop)$/i.test(dn)) continue;
            const ml = (w.monitorLabel || "Other display").trim();
            const key = `${ml}::${dn.toLowerCase()}`;
            if (seenOther.has(key)) continue;
            seenOther.add(key);
            visibleOtherMonitors.push({ displayName: dn, monitorLabel: ml });
            if (visibleOtherMonitors.length >= 4) break;
          }
        } catch {}
        modules.activity = {
          currentApp: polNow.appDisplayName || "",
          activeMode: polNow.activeMode || "idle",
          category: polNow.activityCategory || "unknown",
          sessionSec,
          visibleOtherMonitors,
        };
        try {
          modules.pendingCapturesCount = await desktopBridge.getPendingCaptureCount();
        } catch {}
        capabilities.push("quick_capture");

        // Canonical local water summary + Prayer celestial metadata (metadata only, local YYYY-MM-DD LWW-safe)
        let localWaterUpdatedAt = 0;
        let localTodayKey = getLocalDateKey();
        try {
          const ledger = loadWaterLedger(localTodayKey);
          const intakeMl = getTotalWaterMl(ledger);
          localWaterUpdatedAt = Number(ledger.updatedAt || 0);
          modules.water = {
            date: localTodayKey,
            intakeMl,
            goalMl: latestSettingsRef.current.waterGoalMl,
            updatedAt: localWaterUpdatedAt,
          };
          capabilities.push("water.tracking");
        } catch {}

        try {
          const cel = computeCelestialState(
            new Date(),
            latestSettingsRef.current.prayerShiftMin || 0,
            latestSettingsRef.current.prayerCity,
          );
          modules.prayer = {
            city: cel.cityLabel,
            phase: cel.phase,
            phaseLabel: cel.phaseLabel,
            nextPrayer: cel.next.name,
            nextTime: cel.next.time,
            countdown: cel.next.countdown,
            shiftMin: latestSettingsRef.current.prayerShiftMin || 0,
            isNight: cel.isNight,
          };
          capabilities.push("prayer.schedule");
        } catch {}
        if (activeFocusMetaRef.current.active) {
          modules.focus = { active: true, label: activeFocusMetaRef.current.label };
        }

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

        const syncResp = await desktopBridge.aoiPost<{
          ok?: boolean;
          desktop?: {
            water?: {
              date?: string;
              intakeMl?: number;
              goalMl?: number;
              entries?: Array<{ id: string; ml: number; time: string }>;
              updatedAt?: number;
            };
            preferences?: {
              waterGoalMl?: number;
              waterBottleMl?: number;
              waterReminders?: boolean;
              prayerCity?: string;
              prayerShiftMin?: number;
              weatherLocation?: string;
              updatedAt?: number;
            };
          };
        }>("/api/desktop/context", {
          deviceId: (modules.device as { deviceName?: string } | undefined)?.deviceName || "windows-desktop",
          interfaceType: settings.mascotDetached ? "friday_desktop" : "friday_notch",
          capabilities,
          permissions: settings.permissions,
          modules,
        });

        // Reconcile newer server water changes (e.g. logged from AOI Web or another device)
        const sw = syncResp?.desktop?.water;
        if (sw && sw.date === localTodayKey && Number(sw.updatedAt || 0) > localWaterUpdatedAt && Array.isArray(sw.entries)) {
          saveWaterLedger({
            date: localTodayKey,
            entries: sw.entries,
            updatedAt: Number(sw.updatedAt),
          });
          window.dispatchEvent(new Event("friday-water-synced"));
        }

        // Reconcile newer server shared preferences (only when strictly newer than last applied)
        const sp = syncResp?.desktop?.preferences;
        const lastPrefTs = Number(localStorage.getItem("friday.desktop.prefsUpdatedAt") || "0");
        if (sp && Number(sp.updatedAt || 0) > lastPrefTs) {
          const cur = latestSettingsRef.current;
          const next = {
            ...cur,
            ...(typeof sp.waterGoalMl === "number" ? { waterGoalMl: sp.waterGoalMl } : {}),
            ...(typeof sp.waterBottleMl === "number" ? { waterBottleMl: sp.waterBottleMl } : {}),
            ...(typeof sp.waterReminders === "boolean" ? { waterReminders: sp.waterReminders } : {}),
            ...(typeof sp.prayerCity === "string" && sp.prayerCity ? { prayerCity: sp.prayerCity } : {}),
            ...(typeof sp.prayerShiftMin === "number" ? { prayerShiftMin: sp.prayerShiftMin } : {}),
            // Preserve local multi-location weather preferences (never let legacy VPS weatherLocation override Home primary)
            ...(!cur.weatherLocations?.length && typeof sp.weatherLocation === "string" && sp.weatherLocation
              ? { weatherLocation: sp.weatherLocation }
              : {}),
          };
          try {
            localStorage.setItem("friday.desktop.prefsUpdatedAt", String(sp.updatedAt));
          } catch {}
          onUpdateSettingsRef.current(next);
        }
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
    let alive = true;
    let unlisten = () => {};
    void desktopBridge.listen<boolean>("mascot-dock-proximity", setDockIncoming).then((fn) => {
      if (!alive) {
        fn();
        return;
      }
      unlisten = fn;
    });
    return () => {
      alive = false;
      unlisten();
    };
  }, []);

  // Listen for Rust HUD popups (Caps Lock, CoreAudio Volume), Global Hotkey (Alt+Space), Active App Context, & Live Activity
  React.useEffect(() => {
    let listenersAlive = true;
    const trackUnlisten = (p: Promise<() => void>, setFn: (u: () => void) => void) => {
      void p.then((fn) => {
        if (!listenersAlive) {
          fn();
          return;
        }
        setFn(fn);
      });
    };
    let unlistenHud = () => {};
    let unlistenNotify = () => {};
    let unlistenVol = () => {};
    let unlistenHotkey = () => {};
    let unlistenCapture = () => {};
    let unlistenVoicePtt = () => {};
    let unlistenOverlay = () => {};
    void desktopBridge.getOverlayState().then(setOverlayPolicy).catch(() => {});
    trackUnlisten(
      desktopBridge.listen<OverlayPolicyState>("overlay-state-changed", (nextPolicy) => {
        const prev = overlayPolicyRef.current;
        setOverlayPolicy(nextPolicy);
        if (!nextPolicy.allowHoverExpand && !nextPolicy.explicitlySummoned) {
          setIslandState("collapsed");
        } else if (prev.gameModeActive && !nextPolicy.gameModeActive) {
          // Never spam a backlog of stale notifications when exiting Game Mode
          notifQueueRef.current.clear();
        }
      }),
      (fn) => {
        unlistenOverlay = fn;
      },
    );
    trackUnlisten(
      desktopBridge.listen<boolean>("island-voice-ptt", () => {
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
      }),
      (fn) => {
        unlistenVoicePtt = fn;
      },
    );
    let unlistenCtx = () => {};
    trackUnlisten(desktopBridge.listen<string>("hud-popup", (msg) => showToast(msg, false)), (fn) => {
      unlistenHud = fn;
    });
    trackUnlisten(
      desktopBridge.listen<{ title?: string; body?: string }>("friday-notify-event", (detail) => {
        if (detail?.title) {
          showToast(detail.body ? `${detail.title} · ${detail.body}` : detail.title, true);
        }
      }),
      (fn) => {
        unlistenNotify = fn;
      },
    );
    trackUnlisten(
      desktopBridge.listen<{ level: number; muted: boolean }>("hud-volume", (v) => {
        setHudVolume(v);
        if (volTimerRef.current !== null) window.clearTimeout(volTimerRef.current);
        volTimerRef.current = window.setTimeout(() => setHudVolume(null), 1700);
      }),
      (fn) => {
        unlistenVol = fn;
      },
    );
    trackUnlisten(
      desktopBridge.listen<boolean>("island-quick-launch", () => {
        const s = latestSettingsRef.current;
        setQuickCaptureOpen(false);
        setActiveTab("launcher");
        setIslandState("expanded");
        setExpression("curious");
        playFridaySfx("confirm_soft", s.soundEnabled, s.soundVolume);
      }),
      (fn) => {
        unlistenHotkey = fn;
      },
    );
    trackUnlisten(
      desktopBridge.listen<boolean>("island-quick-capture", () => {
        const s = latestSettingsRef.current;
        setQuickCaptureOpen(true);
        setIslandState("expanded");
        setExpression("listening");
        playFridaySfx("confirm_soft", s.soundEnabled, s.soundVolume);
      }),
      (fn) => {
        unlistenCapture = fn;
      },
    );
    trackUnlisten(
      desktopBridge.listen<{ title: string; category: string }>("active-window-context", (ctx) => {
        const exprMap: Record<string, FridayExpression> = {
          coding: "thinking",
          media: "happy",
          design: "curious",
          chat: "listening",
        };
        setExpression(exprMap[ctx.category] || "neutral");
      }),
      (fn) => {
        unlistenCtx = fn;
      },
    );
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
      if (!latestSettingsRef.current.aoiBaseUrl) return;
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
            activeFocusMetaRef.current = {
              active: res.active.status === "running",
              label: activeFocusMeta.title,
            };
            renderFocusPill();
          } else if (activeFocusMeta !== null) {
            activeFocusMeta = null;
            activeFocusMetaRef.current = { active: false, label: "" };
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
      if (latestSettingsRef.current.hudWifi) showToast("Wi-Fi Connected", false);
      emitMascotReaction("friday.reconnected");
      void flushPendingCaptures();
    };
    const onOffline = () => {
      if (latestSettingsRef.current.hudWifi) showToast("Network Offline", false);
      emitMascotReaction("friday.offline");
    };
    window.addEventListener("friday-notify", onNotify);
    window.addEventListener("friday-typed-notify", onTypedNotify);
    window.addEventListener("friday-live-activity", onLiveActivity);
    window.addEventListener("online", onOnline);
    window.addEventListener("offline", onOffline);
    return () => {
      listenersAlive = false;
      focusPollAlive = false;
      window.clearInterval(focusPollId);
      window.clearInterval(focusTickId);
      unlistenHud();
      unlistenNotify();
      unlistenVol();
      unlistenHotkey();
      unlistenCapture();
      unlistenVoicePtt();
      unlistenOverlay();
      unlistenCtx();
      window.removeEventListener("friday-notify", onNotify);
      window.removeEventListener("friday-typed-notify", onTypedNotify);
      window.removeEventListener("friday-live-activity", onLiveActivity);
      window.removeEventListener("online", onOnline);
      window.removeEventListener("offline", onOffline);
    };
  }, [showToast, enqueueNotification]);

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
        spotifyPlayingVerifiedRef.current = Boolean(isPlaying && /spotify/i.test(m.sourceApp || ""));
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
              sourceApp: m.sourceApp,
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
            soundManager.playEvent("media.track_change", latestSettingsRef.current);
          }, 420);
        }
      } catch {
        // ignore transient GSMTC errors
      }
    };
    // Phase 9 optimization: skip duplicate GSMTC polling while MediaPlayer tab is already open & polling,
    // and relax collapsed background track-change cadence from 2.6s -> 4.5s.
    if (expanded && activeTab === "media") return;
    void pollTrack();
    const id = window.setInterval(pollTrack, expanded ? 3000 : 4500);
    return () => {
      alive = false;
      window.clearInterval(id);
      if (mediaDebounceRef.current !== null) window.clearTimeout(mediaDebounceRef.current);
    };
  }, [settings.showNotifications, settings.permissions.mediaSessions, enqueueNotification, expanded, activeTab]);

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
      soundManager.playEvent("todo.add", latestSettingsRef.current);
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
          soundManager.playEvent("todo.add", latestSettingsRef.current);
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

  // Native Windows drag-and-drop -> collects into existing Shelf (NEVER auto-uploads to Beam!).
  // Hovering/dragging across Notch never collects anything; only an intentional drop creates entries.
  React.useEffect(() => {
    if (settings.shelfNativeDndEnabled === false) {
      setFileDragActive(false);
      return;
    }
    let alive = true;
    let unlisten = () => {};
    void desktopBridge
      .listenNativeDragDrop((ev) => {
        if (!alive) return;
        if (ev.type === "enter" || ev.type === "over") {
          setFileDragActive(true);
          setActiveTab("shelf");
          setIslandState((s) => transitionIslandState(s, { type: "HOVER_TIMER_FIRED" }));
        } else if (ev.type === "leave") {
          setFileDragActive(false);
        } else if (ev.type === "drop") {
          setFileDragActive(false);
          const paths = ev.paths ?? [];
          if (paths.length === 0) return;
          setActiveTab("shelf");
          setFileDropUploading(true);
          void desktopBridge
            .shelfCollectPaths(paths)
            .then((res) => {
              const parts: string[] = [];
              if (res.addedCount > 0) parts.push(`Collected ${res.addedCount}`);
              if (res.duplicateCount > 0) parts.push(`${res.duplicateCount} already on shelf`);
              if (res.rejectedCount > 0) parts.push(`${res.rejectedCount} skipped`);
              window.dispatchEvent(
                new CustomEvent("friday-shelf-feedback", {
                  detail: {
                    message: parts.join(" · ") || "Nothing collected",
                    kind: res.addedCount > 0 ? "ok" : res.rejectedCount > 0 ? "err" : "info",
                  },
                }),
              );
              if (res.addedCount > 0) {
                playFridaySfx("confirm_soft", settings.soundEnabled, settings.soundVolume);
              }
            })
            .catch(() => {
              window.dispatchEvent(
                new CustomEvent("friday-shelf-feedback", {
                  detail: { message: "Could not collect dropped items", kind: "err" },
                }),
              );
            })
            .finally(() => {
              setFileDropUploading(false);
            });
        }
      })
      .then((fn) => {
        if (!alive) {
          fn();
          return;
        }
        unlisten = fn;
      });
    return () => {
      alive = false;
      unlisten();
    };
  }, [settings.shelfNativeDndEnabled, settings.soundEnabled, settings.soundVolume]);

  // Listen for native 60Hz Win32 cursor hit-test events so click-through -> hover is instant & zero-blink!
  React.useEffect(() => {
    let alive = true;
    let unlisten = () => {};
    void desktopBridge
      .listen<boolean>("island-cursor-zone", (inside) => {
        if (!alive || !overlayPolicyRef.current.allowHoverExpand) {
          return;
        }
        if (inside) {
          handlePointerEnterRef.current();
        } else {
          handlePointerLeaveRef.current();
        }
      })
      .then((fn) => {
        if (!alive) {
          fn();
          return;
        }
        unlisten = fn;
      });
    return () => {
      alive = false;
      unlisten();
    };
  }, []);

  const updateHitbox = React.useCallback((w: number, h: number, isPinned: boolean) => {
    // 24px horizontal room for the two 12px concave ears in Classic mode only;
    // Floating mode has no ears and passes its top offset so the gap above stays click-through.
    const hitW = Math.round((w + (isFloating ? 0 : 24)) * scaleFactor);
    const hitH = Math.round(h * scaleFactor);
    const topOff = floatingTopOffset;
    if (
      lastWinSizeRef.current.w === hitW &&
      lastWinSizeRef.current.h === hitH &&
      lastWinSizeRef.current.top === topOff
    ) {
      return;
    }
    lastWinSizeRef.current = { w: hitW, h: hitH, top: topOff };
    void desktopBridge.setIslandGeometry(hitW, hitH, isPinned, topOff);
  }, [scaleFactor, isFloating, floatingTopOffset]);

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
        rafRef.current = window.requestAnimationFrame(() => {
          setMotionPhase("expanded");
        });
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
    // Do not auto-expand while an actionable reminder toast or speech bubble is active so clicks stay steady
    if (
      !expanded &&
      (activeNotifRef.current?.reminderId ||
        activeNotifRef.current?.taskId ||
        (mascotMsgRef.current && getMascotVisibility(latestSettingsRef.current) !== "hidden"))
    ) {
      return;
    }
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

  const handleMascotPointerUp = (e: React.PointerEvent) => {
    const start = dragStartRef.current;
    if (!start) return;
    const dist = Math.hypot(e.clientX - start.x, e.clientY - start.y);
    dragStartRef.current = null;
    setPullStretch(0);
    setExpression("neutral");
    setIslandState((s) => transitionIslandState(s, { type: "CANCEL_DETACH" }));
    if (dist < 6 && e.button === 0) {
      setMascotMenuOpen((o) => {
        const nextOpen = !o;
        if (nextOpen && mascotMsgRef.current && mascotMsgRef.current.priority !== "urgent") {
          mascotEngineRef.current.clear();
          setMascotMsg(null);
          setMascotQueueCount(0);
        }
        return nextOpen;
      });
    }
  };

  const handleMascotAction = React.useCallback(
    (kind: MascotActionKind, msg: MascotMessageItem) => {
      dismissMascotMsg(msg, false);
      if (kind === "open_chat") {
        setIslandState((s) => transitionIslandState(s, { type: "OPEN_CHAT" }));
      } else if (kind === "open_activity") {
        setIslandState("expanded");
        selectTab("activity");
      } else if (kind === "open_focus") {
        setIslandState("expanded");
        selectTab("focus");
      } else if (kind === "open_todo") {
        setIslandState("expanded");
        selectTab("todo");
      } else if (kind === "open_device") {
        setIslandState("expanded");
        selectTab("device");
      } else if (kind === "open_settings_mascot") {
        void desktopBridge.openSettingsWindow("mascot");
      } else if (kind === "take_break") {
        breakCtrlRef.current.resetBreak();
        setIslandState("expanded");
        selectTab("focus");
      }
      if (msg.eventId === "activity.break_gentle" || msg.eventId === "activity.break_strong") {
        breakCtrlRef.current.dismiss(
          liveAppIdRef.current || overlayPolicyRef.current.foregroundExe || "app",
          msg.eventId === "activity.break_strong" ? "strong" : "gentle",
        );
      }
    },
    [dismissMascotMsg, selectTab],
  );

  const handleMascotSnooze = React.useCallback(
    (minutes: number, msg?: MascotMessageItem) => {
      breakCtrlRef.current.snooze(minutes);
      dismissMascotMsg(msg, false);
      showToast(`Break reminders snoozed ${minutes}m`, false);
    },
    [dismissMascotMsg, showToast],
  );

  const handleQuickPanelAction = React.useCallback(
    (action: "chat" | "focus" | "activity" | "snooze_break" | "wave" | "settings" | "hide") => {
      setMascotMenuOpen(false);
      if (action === "chat") {
        setIslandState((s) => transitionIslandState(s, { type: "OPEN_CHAT" }));
      } else if (action === "focus") {
        selectTab("focus");
      } else if (action === "activity") {
        selectTab("activity");
      } else if (action === "snooze_break") {
        breakCtrlRef.current.snooze(settings.mascotBreakSnoozeMin ?? 15);
        showToast(`Break reminders snoozed ${settings.mascotBreakSnoozeMin ?? 15}m`, false);
      } else if (action === "wave") {
        greetingMachineRef.current.transition({
          type: "explicit_wave",
          nowMs: Date.now(),
          localDateKey: getLocalDateKey(),
        });
        const s = latestSettingsRef.current;
        const variedHi = mascotEngineRef.current.pickVariant(
          "mascot.peek",
          s.mascotPersonality === "calm" || s.mascotPersonality === "playful" ? s.mascotPersonality : "friendly",
          true,
        );
        emitMascotReaction("mascot.peek", {}, { text: variedHi }, { force: true, allowInQuiet: true });
        requestMascotAnim("greeting", { durationMs: 2800, force: true });
      } else if (action === "settings") {
        void desktopBridge.openSettingsWindow("mascot");
      } else if (action === "hide") {
        emitMascotReaction("mascot.goodbye", {}, undefined, { force: true, allowInQuiet: true });
        window.setTimeout(() => {
          onUpdateSettingsRef.current({
            ...latestSettingsRef.current,
            mascotVisibility: "hidden",
            showMascotInNotch: false,
          });
        }, 750);
      }
    },
    [selectTab, settings.mascotBreakSnoozeMin, showToast, emitMascotReaction, requestMascotAnim],
  );

  const visualDims =
    motionPhase === "expanded" || motionPhase === "expanding"
      ? targetDims
      : collapsedDims;
  const showExpandedContent = expanded && motionPhase !== "collapsing";
  const collapsedBubbleAuto = Boolean(
    !showExpandedContent &&
      !voiceBusy &&
      !hudVolume &&
      !activeNotif &&
      !hudToast &&
      !showFocusLiveActivity &&
      !showGamingHud &&
      !showCollapsedActivity &&
      mascotMsg &&
      mascotVisibility !== "hidden" &&
      !mascotMsg.compactOnly,
  );
  const earSize = showExpandedContent
    ? 12
    : collapsedBubbleAuto
      ? 10
      : hudVolume || activeNotif || hudToast || showGamingHud || compactActive || !settings.minimalNotch
        ? 8
        : showFocusLiveActivity
          ? 6
          : 4;

  // Sync Win32 transparent hitbox to the exact content-driven speech bubble dimensions
  React.useEffect(() => {
    if (!collapsedBubbleAuto) return;
    const el = shellRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const sync = () => {
      const rect = el.getBoundingClientRect();
      if (rect.width > 0 && rect.height > 0) {
        updateHitbox(Math.ceil(rect.width), Math.ceil(rect.height), false);
      }
    };
    sync();
    const ro = new ResizeObserver(sync);
    ro.observe(el);
    return () => ro.disconnect();
  }, [collapsedBubbleAuto, mascotMsg?.id, updateHitbox]);
  const activeTabMeta = visibleTabs.find((t) => t.id === activeTab);
  const edgeGlow = React.useMemo(
    () =>
      computeNotchEdgeGlow({
        expanded,
        locked: Boolean(settings.notchLocked),
        voiceBusy,
        activeNotif,
        queuedNotifCount,
        hudToast,
      }),
    [expanded, settings.notchLocked, voiceBusy, activeNotif, queuedNotifCount, hudToast],
  );

  React.useEffect(() => {
    if (!expanded || chatOpen) {
      setModeMenuOpen(false);
      setMascotMenuOpen(false);
    }
  }, [expanded, chatOpen]);

  React.useEffect(() => {
    if (!modeMenuOpen) return;
    const onDown = (e: MouseEvent) => {
      if (modeMenuRef.current && !modeMenuRef.current.contains(e.target as Node)) {
        setModeMenuOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setModeMenuOpen(false);
    };
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [modeMenuOpen]);

  const handleWheelSwitch = (e: React.WheelEvent) => {
    if (!expanded || chatOpen || fileDragActive) return;
    const target = e.target as HTMLElement | null;
    // Vertical sliders (Brightness / Volume) always own wheel input
    if (target?.closest(".fd-vslider")) {
      return;
    }
    // Inner scrollable lists only consume wheel if they actually overflow AND haven't hit their scroll boundary
    const scrollable = target?.closest(
      ".fd-lyrics-scroll, .fd-shelf-list, .fd-todo-list, .fd-chat-scroll, .fd-nc-list, .fd-ql-scroll",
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
        if (!expanded || mascotVisibility === "hidden" || settings.mascotPaused) return;
        const now = performance.now();
        if (now - gazeLastTsRef.current < 80) return;
        const rect = e.currentTarget.getBoundingClientRect();
        const nx = ((e.clientX - rect.left) / Math.max(1, rect.width)) * 2 - 1;
        const ny = ((e.clientY - rect.top) / Math.max(1, rect.height)) * 2 - 1;
        if (
          Math.abs(nx - gazeLastValRef.current.x) < 0.08 &&
          Math.abs(ny - gazeLastValRef.current.y) < 0.08
        ) {
          return;
        }
        gazeLastTsRef.current = now;
        gazeLastValRef.current = { x: nx, y: ny };
        setGaze({ x: nx, y: ny });
      }}
    >
      <div
        data-edge-glow={edgeGlow.tone}
        className={`fd-notch-assembly ${isFloating ? "floating" : ""} ${edgeGlow.tone !== "none" && !settings.reducedMotion ? `glow-${edgeGlow.tone}` : ""}`}
        style={{
          ...(isFloating ? { ["--fd-floating-offset" as string]: `${floatingTopOffset}px` } : {}),
          ...(scaleFactor !== 1 ? { transform: `scale(${scaleFactor})`, transformOrigin: "top center" } : {}),
        }}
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
            <path d="M 0 0 L 12 0 L 12 12 A 12 12 0 0 0 0 0 Z" fill={earColor} />
          </svg>
        )}

        {/* Jet-black morphing Island surface */}
        <div
          ref={shellRef}
          data-adaptive-mode={effectiveMode}
          className={`fd-island-shell ${expanded ? "expanded" : "collapsed"} ${collapsedBubbleAuto ? "mascot-auto" : ""} phase-${motionPhase} ${
            dockIncoming ? "dock-ready" : ""
          } ${isFloating ? "floating" : ""} ${settings.animationSpeed === "fast" ? "speed-fast" : ""} ${
            settings.reducedMotion
              ? "reduced"
              : settings.notchAnimationIntensity === "minimal"
                ? "anim-minimal"
                : settings.notchAnimationIntensity === "expressive"
                  ? "anim-expressive"
                  : ""
          }`}
          onWheel={handleWheelSwitch}
          style={(() => {
            const bottomRadius = dockIncoming && !expanded
              ? isFloating ? 15 : 14
              : collapsedBubbleAuto
                ? 14
                : expanded && isFloating
                  ? FLOATING_EXPANDED_RADIUS
                  : visualDims.radiusBottom;
            // In Floating Mode all four corners MUST match (never mix 999px top with
            // 15px bottom — CSS proportionally clamps both and flattens the bottom!).
            const topRadius = isFloating
              ? expanded
                ? FLOATING_EXPANDED_RADIUS
                : collapsedBubbleAuto
                  ? 14
                  : dockIncoming
                    ? 15
                    : Math.min(visualDims.radiusBottom, Math.round(visualDims.height / 2))
              : 0;
            return {
              ["--fd-mode-accent" as string]: modeAccent,
              width: collapsedBubbleAuto
                ? undefined
                : `${dockIncoming && !expanded ? (isFloating ? 158 : 156) : visualDims.width}px`,
              height: collapsedBubbleAuto
                ? undefined
                : `${dockIncoming && !expanded ? (isFloating ? 30 : 22) : visualDims.height}px`,
              borderTopLeftRadius: `${topRadius}px`,
              borderTopRightRadius: `${topRadius}px`,
              borderBottomLeftRadius: `${bottomRadius}px`,
              borderBottomRightRadius: `${bottomRadius}px`,
            };
          })()}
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
                        : voiceSnap.state === "wake_detected"
                          ? "Hey Friday"
                          : voiceSnap.state === "initializing_mic"
                            ? "Starting mic…"
                            : voiceSnap.state === "connecting_provider"
                              ? "Connecting voice…"
                              : voiceSnap.state === "provider_disconnected"
                                ? "Voice offline"
                                : voiceSnap.state === "transcribing"
                            ? "Transcribing…"
                            : voiceSnap.state === "understanding"
                              ? "Understanding…"
                              : voiceSnap.state === "thinking"
                                ? "Planning…"
                                : voiceSnap.state === "executing"
                                  ? voiceSnap.activeTask?.target_app
                                    ? `Working on ${voiceSnap.activeTask.target_app}…`
                                    : "Running task…"
                                  : voiceSnap.state === "speaking"
                                    ? "Friday speaking"
                                    : voiceSnap.state === "awaiting_confirmation" ||
                                        voiceSnap.state === "clarifying"
                                      ? "Need your reply"
                                      : voiceSnap.state === "completed"
                                        ? "Done"
                                        : voiceSnap.state === "cancelled"
                                          ? "Cancelled"
                                          : voiceSnap.state === "error"
                                            ? "Couldn't finish"
                                            : voiceSnap.activeTask?.target_app
                                              ? `${voiceSnap.activeTask.target_app} active`
                                              : "Ready")}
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
              <div className={`fd-notif-pill cat-${activeNotif.category}`}>
                <button
                  type="button"
                  className="fd-notif-pill-btn"
                  onClick={() => {
                    if (activeNotif.targetTab) setActiveTab(activeNotif.targetTab);
                    if (activeNotif.targetTab === "device" || activeNotif.incidentId) {
                      window.dispatchEvent(new Event("friday-open-health-inspector"));
                    }
                    setActiveNotif(null);
                    setIslandState((s) => transitionIslandState(s, { type: "HOVER_TIMER_FIRED" }));
                  }}
                >
                  {(() => {
                    const artOk = activeNotif.artworkDataUrl && !brokenActiveNotifImg[activeNotif.artworkDataUrl];
                    const logoOk = activeNotifAppLogo && !brokenActiveNotifImg[activeNotifAppLogo];
                    const primarySrc = artOk ? activeNotif.artworkDataUrl! : logoOk ? activeNotifAppLogo! : null;
                    if (primarySrc) {
                      return (
                        <img
                          src={primarySrc}
                          alt=""
                          className="fd-notif-art"
                          onError={() => {
                            setBrokenActiveNotifImg((prev) =>
                              prev[primarySrc] ? prev : { ...prev, [primarySrc]: true },
                            );
                          }}
                        />
                      );
                    }
                    if (activeNotif.category === "media_track") {
                      return <Disc3 size={13} className="fd-accent" />;
                    }
                    if (activeNotif.source === "water") {
                      return <Droplets size={12} className="fd-accent" />;
                    }
                    if (activeNotif.source === "prayer") {
                      return <Moon size={12} className="fd-ok" />;
                    }
                    return <CheckCircle2 size={12} className="fd-ok" />;
                  })()}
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
                {edgeGlow.badge && !activeNotif.taskId && !overlayPolicy.clickThroughLocked && (
                  <span className="fd-edge-glow-badge">{edgeGlow.badge}</span>
                )}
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
            ) : showFocusLiveActivity ? (
              <div className="fd-idle-pill-meta fd-live-activity">
                <span className="fd-mode-dot" />
                <span className="fd-truncate">{liveActivity}</span>
              </div>
            ) : mascotMsg && mascotVisibility !== "hidden" && mascotMsg.compactOnly ? (
              <MascotSpeechBubble
                message={mascotMsg}
                settings={settings}
                queueCount={mascotQueueCount}
                attachedPose={false}
                onAction={handleMascotAction}
                onSnooze={handleMascotSnooze}
                onDismiss={dismissMascotMsg}
                onTypingChange={setMascotTyping}
              />
            ) : showGamingHud ? (
              <div className="fd-idle-game-pill">
                <span className="fd-mode-dot" />
                <span className="fd-truncate" style={{ maxWidth: 102 }}>
                  {matchedGameProfile?.displayName || overlayPolicy.appDisplayName || "Game"}
                </span>
                {gamingMetrics ? (
                  <span className="meta">
                    {(matchedGameProfile ? matchedGameProfile.showCpu : true) ? `C${Math.round(gamingMetrics.cpuPercent)}%` : ""}
                    {(matchedGameProfile ? matchedGameProfile.showGpu : true) && gamingMetrics.gpu.available && gamingMetrics.gpu.utilizationPercent != null
                      ? ` G${Math.round(gamingMetrics.gpu.utilizationPercent)}%`
                      : ""}
                  </span>
                ) : null}
              </div>
            ) : showCollapsedActivity ? (
              <div className="fd-idle-pill-meta fd-live-activity">
                <span className="fd-mode-dot" />
                <span className="fd-truncate" style={{ maxWidth: 120 }}>{cleanAppName}</span>
                {liveAppSec >= 60 && (
                  <span style={{ fontFamily: "var(--font-mono)", opacity: 0.78 }}>
                    {Math.floor(liveAppSec / 60)}m
                  </span>
                )}
              </div>
            ) : mascotMsg && mascotVisibility !== "hidden" ? (
              <MascotSpeechBubble
                message={mascotMsg}
                settings={settings}
                queueCount={mascotQueueCount}
                attachedPose={!mascotMsg.compactOnly}
                onAction={handleMascotAction}
                onSnooze={handleMascotSnooze}
                onDismiss={dismissMascotMsg}
                onTypingChange={setMascotTyping}
              />
            ) : settings.notchLocked ? (
              <div className="fd-lock-pill" title="Interaction locked — unlock from Tray or Settings → Modes & Game">
                <Lock size={10} />
                <span>Locked</span>
              </div>
            ) : isFloating ? (
              <div className="fd-floating-pill">
                <div className="fd-floating-pill-left">
                  {mediaPlaying ? (
                    <div className="fd-eq-bars fd-eq-mini" aria-hidden="true">
                      <span />
                      <span />
                      <span />
                    </div>
                  ) : (
                    <span className="fd-mode-dot" aria-hidden="true" />
                  )}
                  <span className="fd-floating-pill-label">
                    {effectiveMode === "idle" ? "Friday" : modeTheme.shortLabel}
                  </span>
                  {!voiceSnap.privacyPaused && !voiceSnap.globallyMuted && (() => {
                    const rec = voiceSnap.recoveryState;
                    const sub = voiceSnap.recoveryTargetSubsystem;
                    const recovering =
                      rec === "REINITIALIZE_CAPTURE" ||
                      rec === "RESTART_DETECTOR" ||
                      rec === "VERIFY_FRAME_FLOW" ||
                      rec === "STALLED_DETECTED";
                    const failed = rec === "RECOVERY_FAILED" || rec === "BACKOFF_RETRY";
                    const ready =
                      voiceSnap.wakeOperational &&
                      voiceSnap.framesArriving &&
                      voiceSnap.wakeInferenceActive &&
                      rec === "HEALTHY";
                    if (!ready && !recovering && !failed) return null;
                    const color = ready ? "#22c55e" : recovering ? "#f59e0b" : "#ef4444";
                    const label = ready
                      ? `Ready · "${settings.wakePhrase || "Hey Friday"}" (local)`
                      : recovering
                        ? sub === "detector"
                          ? "Recovering wake detector"
                          : "Recovering microphone"
                        : sub === "detector"
                          ? "Wake detector unavailable"
                          : "Microphone unavailable";
                    return (
                      <span
                        title={label}
                        aria-label={label}
                        style={{
                          width: 5,
                          height: 5,
                          borderRadius: "50%",
                          background: color,
                          opacity: 0.9,
                          flexShrink: 0,
                        }}
                      />
                    );
                  })()}
                </div>
                <strong className="fd-notch-time">{clock.time}</strong>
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
                {!voiceSnap.privacyPaused && !voiceSnap.globallyMuted && (() => {
                  const rec = voiceSnap.recoveryState;
                  const sub = voiceSnap.recoveryTargetSubsystem;
                  const recovering =
                    rec === "REINITIALIZE_CAPTURE" ||
                    rec === "RESTART_DETECTOR" ||
                    rec === "VERIFY_FRAME_FLOW" ||
                    rec === "STALLED_DETECTED";
                  const failed = rec === "RECOVERY_FAILED" || rec === "BACKOFF_RETRY";
                  const ready =
                    voiceSnap.wakeOperational &&
                    voiceSnap.framesArriving &&
                    voiceSnap.wakeInferenceActive &&
                    rec === "HEALTHY";
                  if (!ready && !recovering && !failed) return null;
                  const color = ready ? "#22c55e" : recovering ? "#f59e0b" : "#ef4444";
                  const label = ready
                    ? `Ready · "${settings.wakePhrase || "Hey Friday"}" (local)`
                    : recovering
                      ? sub === "detector"
                        ? "Recovering wake detector"
                        : "Recovering microphone"
                      : sub === "detector"
                        ? "Wake detector unavailable"
                        : "Microphone unavailable";
                  return (
                    <span
                      title={label}
                      aria-label={label}
                      style={{
                        width: 5,
                        height: 5,
                        borderRadius: "50%",
                        background: color,
                        opacity: 0.9,
                        flexShrink: 0,
                      }}
                    />
                  );
                })()}
                <span className="fd-notch-date">{clock.date.split(",")[0]}</span>
                <strong className="fd-notch-time">{clock.time}</strong>
              </div>
            ) : (
              <div className={`fd-idle-grip ${dockIncoming ? "dock-ready" : ""} ${effectiveMode === "focus" ? "fd-idle-focus-sliver" : ""}`} aria-hidden="true" />
            )
          )}

          {/* Expanded Top Bar: appears only on hover/expand */}
          {showExpandedContent && (
            <div className="fd-island-topbar">
              <div className="fd-topbar-left" style={{ position: "relative" }}>
                {mascotVisibility !== "hidden" &&
                  (mascotVisibility === "always" || mascotMsg !== null || mascotPose !== "idle" || mascotMenuOpen) && (
                  <div
                    className={`fd-notch-mascot-slot ${settings.mascotDetached ? "detached" : "grabbable"}`}
                    role="button"
                    tabIndex={0}
                    aria-label="Friday companion menu"
                    onPointerDown={handleMascotPointerDown}
                    onPointerMove={handleMascotPointerMove}
                    onPointerUp={handleMascotPointerUp}
                    onPointerCancel={handleMascotPointerUp}
                    onPointerEnter={() => {
                      if (settings.mascotHoverReactions && !settings.mascotPaused && mascotAnimFsmRef.current.getSnapshot().state === "idle") {
                        requestMascotAnim("curious", { pose: "wave", expression: "happy", durationMs: 0 });
                      }
                    }}
                    onPointerLeave={() => {
                      if (settings.mascotHoverReactions && mascotAnimFsmRef.current.getSnapshot().state === "curious") {
                        const idleSnap = mascotAnimFsmRef.current.reset(Date.now());
                        setMascotPose(idleSnap.pose);
                        setExpression(idleSnap.expression);
                      }
                    }}
                    onContextMenu={(e) => {
                      e.preventDefault();
                      setMascotMenuOpen((o) => !o);
                    }}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        setMascotMenuOpen((o) => !o);
                      }
                    }}
                    title={
                      settings.mascotDetached
                        ? "Friday is floating on your desktop"
                        : "Click for quick menu · Drag out to detach"
                    }
                  >
                    {settings.mascotDetached ? (
                      <span className="fd-detached-dot" />
                    ) : (
                      <Friday2DRig
                        size={24}
                        compact
                        pose={mascotTyping ? "talking" : mascotPose}
                        expression={expression}
                        gazeX={gaze.x}
                        gazeY={gaze.y}
                        pullStretch={pullStretch}
                        paused={settings.mascotPaused || settings.mascotIdleAnimations === false}
                        hidden={false}
                        reducedMotion={effectiveReducedMotion}
                        intensity={settings.notchAnimationIntensity || "balanced"}
                      />
                    )}
                  </div>
                )}
                {mascotMenuOpen && (
                  <MascotQuickPanel
                    moodLabel={mascotPose === "idle" ? expression : mascotPose}
                    modeLabel={modeTheme.shortLabel}
                    continuousLabel={liveAppSec >= 60 ? formatMinutesLabel(liveAppSec / 60) : ""}
                    onAction={handleQuickPanelAction}
                    onClose={() => setMascotMenuOpen(false)}
                  />
                )}
                <span className="fd-module-heading">
                  {chatOpen ? "Friday" : activeTabMeta?.label || "Friday"}
                </span>
                {!chatOpen && showModeStrip && (
                  <div className="fd-mode-pill-wrap" ref={modeMenuRef}>
                    <button
                      type="button"
                      className={`fd-mode-pill-btn ${modeMenuOpen ? "open" : ""}`}
                      onClick={() => {
                        setMascotMenuOpen(false);
                        setModeMenuOpen((o) => !o);
                      }}
                      aria-expanded={modeMenuOpen}
                      aria-haspopup="menu"
                      title={cleanAppName ? `${modeTheme.shortLabel} · ${cleanAppName}` : `Mode: ${modeTheme.shortLabel}`}
                    >
                      <span className="fd-mode-dot" aria-hidden="true" />
                      <span>{modeTheme.shortLabel}</span>
                      <ChevronDown size={10} className="fd-mode-pill-chev" aria-hidden="true" />
                    </button>
                    {modeMenuOpen && (
                      <div className="fd-mode-popover" role="menu" aria-label="Notch mode selector">
                        <div className="fd-mode-switch" role="group" aria-label="Notch mode override">
                          {(
                            [
                              { id: "auto", label: "Auto" },
                              { id: "focus", label: "Focus" },
                              { id: "gaming", label: "Game" },
                            ] as const
                          ).map((opt) => {
                            const active =
                              opt.id === "auto"
                                ? !overlayPolicy.modeOverride || overlayPolicy.modeOverride === "auto"
                                : overlayPolicy.modeOverride === opt.id;
                            return (
                              <button
                                key={opt.id}
                                type="button"
                                className={`fd-mode-chip ${active ? "active" : ""}`}
                                onClick={() => {
                                  applyModeOverride(opt.id, opt.id === "focus" ? 60 : 0);
                                  setModeMenuOpen(false);
                                }}
                              >
                                {opt.label}
                              </button>
                            );
                          })}
                        </div>
                        {(cleanAppName || liveAppSec >= 60 || formatOverrideCountdown(overlayPolicy.overrideExpiresSec, Math.floor(Date.now() / 1000))) && (
                          <div className="fd-mode-popover-meta">
                            {cleanAppName && <span className="fd-truncate">{cleanAppName}</span>}
                            {liveAppSec >= 60 && (
                              <span className="fd-mode-time">
                                {liveAppSec >= 3600
                                  ? `${Math.floor(liveAppSec / 3600)}h ${Math.floor((liveAppSec % 3600) / 60)}m`
                                  : `${Math.floor(liveAppSec / 60)}m`}
                              </span>
                            )}
                            {formatOverrideCountdown(overlayPolicy.overrideExpiresSec, Math.floor(Date.now() / 1000)) && (
                              <span className="fd-mode-time">
                                {formatOverrideCountdown(overlayPolicy.overrideExpiresSec, Math.floor(Date.now() / 1000))}
                              </span>
                            )}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                )}
              </div>

              {settings.showDateTime && (
                <div className="fd-notch-center-meta">
                  {settings.ringMode !== "off" && settings.ringMode !== "auto" && (
                    <span
                      className="fd-ring-indicator"
                      style={
                        settings.ringMode === "water"
                          ? { borderColor: "#1e3a5f", borderTopColor: "#6b93c8", borderRightColor: "#6b93c8" }
                          : { borderColor: "#3b2f16", borderTopColor: "#d49b4f", borderRightColor: "#d49b4f" }
                      }
                      aria-hidden="true"
                    />
                  )}
                  <span className="fd-notch-date">
                    {clock.date.replace(/^[A-Za-z]+,\s*/, "").replace(/\s+\d{4}$/, "")}
                  </span>
                  <strong className="fd-notch-time">
                    {clock.time.split(":")[0]}
                    <span className="fd-clock-colon">:</span>
                    {clock.time.split(":")[1] ?? ""}
                  </strong>
                </div>
              )}

              <div className="fd-topbar-right">
                {networkHealth &&
                  (networkHealth.stale ||
                    (networkHealth.state !== "healthy" && networkHealth.state !== "unknown")) && (() => {
                    const st = networkHealth.state;
                    const critical =
                      st === "gateway_unreachable" ||
                      st === "external_unavailable" ||
                      st === "dns_degraded" ||
                      st === "https_unavailable";
                    const tone = networkHealth.stale
                      ? "stale"
                      : critical
                        ? "critical"
                        : st === "recovering"
                          ? "recovering"
                          : "degraded";
                    const label = networkHealth.stale
                      ? "Stale"
                      : st === "gateway_unreachable"
                        ? "No LAN"
                        : st === "external_unavailable"
                          ? "Offline"
                          : st === "dns_degraded"
                            ? "DNS"
                            : st === "https_unavailable"
                              ? "HTTPS"
                              : st === "packet_loss" || st === "intermittent"
                                ? `${Math.round(networkHealth.packetLossPct)}% loss`
                                : st === "recovering"
                                  ? "Recov."
                                  : networkHealth.avgRttMs != null
                                    ? `${Math.round(networkHealth.avgRttMs)}ms`
                                    : "Slow";
                    return (
                      <button
                        type="button"
                        className={`fd-nh-topbar-btn ${tone}`}
                        onClick={() => {
                          setIslandState("expanded");
                          selectTab("device");
                          window.setTimeout(() => {
                            window.dispatchEvent(new Event("friday-open-health-inspector"));
                          }, 30);
                        }}
                        title={`Network: ${networkHealth.stateLabel} · Click to inspect diagnostics`}
                        aria-label={`Network status: ${label}`}
                      >
                        {critical ? <WifiOff size={10} /> : <Wifi size={10} />}
                        <span>{label}</span>
                      </button>
                    );
                  })()}
                <button
                  type="button"
                  className={`fd-icon-btn fd-voice-mic-btn ${
                    voiceSnap.globallyMuted
                      ? "muted"
                      : voiceSnap.state === "listening" || voiceSnap.state === "speech_detected"
                        ? "listening"
                        : voiceSnap.state === "speaking"
                          ? "speaking"
                          : voiceSnap.wakeActive
                            ? "armed"
                            : ""
                  }`}
                  onClick={handleVoiceMicClick}
                  onContextMenu={(e) => {
                    e.preventDefault();
                    const nextMuted = !settings.voiceGlobalMute;
                    voiceCtrlRef.current?.setGlobalMute(nextMuted);
                    onUpdateSettings({ ...settings, voiceGlobalMute: nextMuted });
                  }}
                  title={
                    voiceSnap.globallyMuted
                      ? "Microphone muted · click to unmute"
                      : voiceSnap.privacyPaused
                        ? `Wake paused (${voiceSnap.privacyPauseReason === "discord_voice" ? "Discord Voice" : voiceSnap.privacyPauseReason === "lock_screen" ? "Lock Screen" : "Game Mode"}) · click for Push-to-Talk`
                        : voiceSnap.state === "listening"
                          ? "Listening · click to stop (right-click to mute mic)"
                          : voiceSnap.state === "speaking"
                            ? "Interrupt Friday & speak (Barge-in)"
                            : voiceSnap.recoveryState === "REINITIALIZE_CAPTURE" ||
                                (voiceSnap.recoveryState === "VERIFY_FRAME_FLOW" && voiceSnap.recoveryTargetSubsystem !== "detector")
                              ? "Recovering microphone automatically…"
                              : voiceSnap.recoveryState === "RESTART_DETECTOR" ||
                                  (voiceSnap.recoveryState === "VERIFY_FRAME_FLOW" && voiceSnap.recoveryTargetSubsystem === "detector")
                                ? "Recovering wake detector automatically…"
                                : voiceSnap.recoveryState === "RECOVERY_FAILED" || voiceSnap.recoveryState === "BACKOFF_RETRY"
                                  ? voiceSnap.recoveryTargetSubsystem === "detector"
                                    ? `Wake detector unavailable${voiceSnap.lastFailureReason ? ` (${voiceSnap.lastFailureReason})` : ""}`
                                    : `Microphone unavailable${voiceSnap.lastFailureReason ? ` (${voiceSnap.lastFailureReason})` : ""}`
                                  : settings.permissions.microphone
                                    ? voiceSnap.wakeActive && voiceSnap.wakeOperational && voiceSnap.framesArriving && voiceSnap.wakeInferenceActive
                                      ? `Ready · "${settings.wakePhrase || "Hey Friday"}" · click for Push-to-Talk · right-click to mute`
                                      : voiceSnap.engineUsed === "daemon_unavailable"
                                        ? "Wake daemon offline · click for Push-to-Talk"
                                        : "Push-to-Talk with Friday · right-click to mute"
                                    : "Enable Microphone in Settings → Voice"
                  }
                  aria-label="Friday Voice Push-to-Talk"
                >
                  {settings.permissions.microphone && !voiceSnap.globallyMuted ? <Mic size={13} /> : <MicOff size={13} />}
                </button>
                {(mediaPlaying || voiceSnap.state === "speaking") && (
                  <div className="fd-eq-bars" aria-hidden="true">
                    <span />
                    <span />
                    <span />
                    <span />
                  </div>
                )}
                <button
                  type="button"
                  className={`fd-icon-btn ${quickCaptureOpen ? "active" : ""}`}
                  onClick={() => setQuickCaptureOpen((o) => !o)}
                  title="Quick Capture (Alt+Shift+C)"
                  aria-label="Open Quick Capture"
                >
                  <Plus size={13} />
                </button>
                <button
                  type="button"
                  className={`fd-icon-btn ${activeTab === "shelf" && !quickCaptureOpen ? "active" : ""}`}
                  onClick={() => {
                    setQuickCaptureOpen(false);
                    selectTab("shelf");
                    setIslandState("expanded");
                  }}
                  title="Smart Clipboard & Beam"
                  aria-label="Open Clipboard"
                >
                  <Clipboard size={12} />
                </button>
                <button
                  type="button"
                  className="fd-icon-btn"
                  onClick={() => void desktopBridge.openSettingsWindow()}
                  title="Open Friday Settings"
                  aria-label="Open Friday Settings"
                >
                  <Settings size={13} />
                </button>
                <button
                  type="button"
                  className={`fd-icon-btn ${settings.notchLocked ? "active" : ""}`}
                  onClick={() => {
                    void desktopBridge.setNotchLocked(!settings.notchLocked).catch(() => {
                      showToast("Lock toggle failed", false);
                    });
                  }}
                  title="Lock Interaction (Click-Through — unlock from Tray or Settings)"
                  aria-label="Lock Notch Interaction"
                >
                  <Lock size={13} />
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
                  {pinned ? <PinOff size={13} /> : <Pin size={13} />}
                </button>
              </div>
            </div>
          )}

          {/* Active Shelf Drop Overlay (collects into Shelf only; Beam remains explicit manual) */}
          {showExpandedContent && (fileDragActive || fileDropUploading) && (
            <div className="fd-drop-space-overlay">
              <div className="fd-drop-space-inner">
                <Upload size={22} className="fd-accent" />
                <strong>{fileDropUploading ? "Collecting…" : "Drop to collect"}</strong>
                <span className="fd-muted">
                  Saves references to Shelf · Beam stays manual
                </span>
              </div>
            </div>
          )}

          {/* Active Voice Command & Proactive Conversational Notch Stage */}
          {showExpandedContent && !chatOpen && !fileDragActive && !fileDropUploading && voiceBusy && (
            <VoiceNotchStage
              voiceSnap={voiceSnap}
              mappedState={
                voiceCtrlRef.current?.getNotchInteractionState({
                  connectionUnavailable:
                    voiceSnap.engineUsed === "daemon_unavailable" &&
                    voiceSnap.state !== "listening" &&
                    voiceSnap.state !== "speech_detected" &&
                    voiceSnap.state !== "wake_detected" &&
                    voiceSnap.state !== "connecting_provider" &&
                    voiceSnap.state !== "thinking" &&
                    voiceSnap.state !== "executing" &&
                    voiceSnap.state !== "speaking",
                }) ?? "idle"
              }
              settings={settings}
              onChangeMode={(nextMode) => {
                voiceCtrlRef.current?.setVoiceMode(nextMode);
                onUpdateSettings({ ...settings, voiceMode: nextMode });
              }}
              onToggleGlobalMute={() => {
                const nextMuted = !settings.voiceGlobalMute;
                voiceCtrlRef.current?.setGlobalMute(nextMuted);
                onUpdateSettings({ ...settings, voiceGlobalMute: nextMuted });
              }}
              onOpenChat={() => {
                voiceCtrlRef.current?.stopSpeakingOnly("open_chat");
                setIslandState((s) => transitionIslandState(s, { type: "OPEN_CHAT" }));
              }}
              onEndSession={() => voiceCtrlRef.current?.endVoiceSession(false)}
              onEmergencyCancel={() => voiceCtrlRef.current?.emergencyCancel("ui_stop")}
              onStartListening={handleVoiceMicClick}
              onStopListening={() => voiceCtrlRef.current?.stopListening()}
              onRetryTts={() => voiceCtrlRef.current?.retryLastSpeech()}
              onResumePrivacy={() => {
                voiceCtrlRef.current?.setGameModeOverride(true);
                onUpdateSettings({ ...settings, voiceGameModeManualOverride: true });
              }}
              onLaunchCandidate={(name) => void voiceCtrlRef.current?.launchCandidate(name)}
              onApproveCoordinatorStep={(stepId, approved) =>
                voiceCtrlRef.current?.approveCoordinatorStep(stepId, approved)
              }
              onCancelTask={(taskId) =>
                voiceCtrlRef.current?.cancelCoordinatorTask(false, taskId)
              }
              onClearTasks={() => voiceCtrlRef.current?.clearPastJobs()}
              onApproveConfirmation={() => voiceCtrlRef.current?.approvePendingConfirmation()}
              onRejectConfirmation={() => voiceCtrlRef.current?.rejectPendingConfirmation()}
              onConfirmClarification={() => voiceCtrlRef.current?.confirmClarification()}
              onSelectOption={(opt) => voiceCtrlRef.current?.selectVoiceOption(opt)}
              onOpenSettings={() => void desktopBridge.openSettingsWindow()}
            />
          )}

          {/* Quick Capture Overlay Panel (Alt+Shift+C or topbar + button) */}
          {showExpandedContent && !chatOpen && !fileDragActive && !fileDropUploading && !voiceBusy && quickCaptureOpen && (
            <div className="fd-island-body visible">
              <QuickCapturePanel
                onClose={() => setQuickCaptureOpen(false)}
                onSyncStateChange={(st) => {
                  if (st === "working") {
                    requestMascotAnim("focused", { pose: "working", expression: "thinking", durationMs: 0 });
                  } else if (st === "done") {
                    requestMascotAnim("happy", { pose: "happy", expression: "happy", durationMs: 1600 });
                  } else if (st === "error") {
                    requestMascotAnim("notification", { pose: "error", expression: "annoyed", durationMs: 1800 });
                  }
                }}
              />
            </div>
          )}

          {/* Staggered Module Stage + Clean Icon Navigation */}
          {showExpandedContent && !chatOpen && !fileDragActive && !fileDropUploading && !voiceBusy && !quickCaptureOpen && (
            <div className={`fd-island-body ${motionPhase === "expanded" ? "visible" : "entering"}`}>
              {showMascotBubble && mascotMsg && (
                <MascotSpeechBubble
                  message={mascotMsg}
                  settings={settings}
                  queueCount={mascotQueueCount}
                  onAction={handleMascotAction}
                  onSnooze={handleMascotSnooze}
                  onDismiss={dismissMascotMsg}
                  onTypingChange={setMascotTyping}
                />
              )}
              {showGamingHud && (
                <div className="fd-gaming-hud-row">
                  <div className="fd-gaming-metrics" title="Live CPU/GPU/Temp/RAM/VPS ping (FPS hook not supported)">
                    {settings.permissions.systemTelemetry && gamingMetrics ? (
                      <>
                        <span>CPU {Math.round(gamingMetrics.cpuPercent)}%</span>
                        {gamingMetrics.gpu.available && gamingMetrics.gpu.utilizationPercent != null && (
                          <>
                            <span className="sep">·</span>
                            <span>GPU {Math.round(gamingMetrics.gpu.utilizationPercent)}%</span>
                          </>
                        )}
                        {gamingMetrics.gpu.available && gamingMetrics.gpu.temperatureC != null && (
                          <>
                            <span className="sep">·</span>
                            <span>{Math.round(gamingMetrics.gpu.temperatureC)}°C</span>
                          </>
                        )}
                        <span className="sep">·</span>
                        <span>RAM {Math.round(gamingMetrics.ramPercent)}%</span>
                        {vpsPingMs != null && (
                          <>
                            <span className="sep">·</span>
                            <span>{vpsPingMs}ms</span>
                          </>
                        )}
                      </>
                    ) : (
                      <span>{settings.permissions.systemTelemetry ? "Sampling telemetry…" : "Telemetry disabled"}</span>
                    )}
                  </div>
                  <div className="fd-suggest-actions">
                    <button
                      type="button"
                      className="fd-text-action"
                      onClick={() => {
                        void desktopBridge.toggleSystemMute().then((muted) => {
                          showToast(muted ? "Audio muted" : "Audio unmuted", false);
                        }).catch(() => {});
                      }}
                    >
                      Mute
                    </button>
                    <button
                      type="button"
                      className="fd-text-action"
                      onClick={() => selectTab("device")}
                    >
                      Stats
                    </button>
                  </div>
                </div>
              )}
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

              {/* Cohesive contextual assistant recommendation banner anchored cleanly above the dock */}
              {showSuggestionBar && activeSuggestionVisible && overlayPolicy.suggestedMode && suggestionKey && (
                <div className="fd-suggest-bar fd-suggest-bottom">
                  <div className="fd-mode-strip-left">
                    <Sparkles size={11} className="fd-suggest-icon" aria-hidden="true" />
                    <span className="fd-truncate">{overlayPolicy.suggestedReason}</span>
                  </div>
                  <div className="fd-suggest-actions">
                    <button
                      type="button"
                      className="fd-text-action primary"
                      onClick={() => {
                        const nextMode = overlayPolicy.suggestedMode!;
                        applyModeOverride(nextMode, nextMode === "focus" ? 60 : 0);
                      }}
                    >
                      Switch
                    </button>
                    <button
                      type="button"
                      className="fd-text-action dismiss"
                      aria-label="Dismiss suggestion"
                      onClick={() => {
                        suggestionThrottleRef.current.dismiss(suggestionKey);
                        setSuggestionTick((t) => t + 1);
                      }}
                    >
                      <X size={11} />
                    </button>
                  </div>
                </div>
              )}
              {showSuggestionBar && !activeSuggestionVisible && proactiveVisible && proactiveSug && (
                <div className="fd-suggest-bar fd-suggest-bottom">
                  <div className="fd-mode-strip-left">
                    <Sparkles size={11} className="fd-suggest-icon" aria-hidden="true" />
                    <span className="fd-truncate">{proactiveSug.title}</span>
                  </div>
                  <div className="fd-suggest-actions">
                    <button
                      type="button"
                      className="fd-text-action primary"
                      onClick={() => {
                        suggestionThrottleRef.current.dismiss(proactiveSug.id);
                        setSuggestionTick((t) => t + 1);
                        if (proactiveSug.kind === "daily_recap" || proactiveSug.kind === "confirm_workflow") {
                          void desktopBridge.openSettingsWindow("activity");
                        } else {
                          selectTab("activity");
                        }
                      }}
                    >
                      {proactiveSug.actionLabel}
                    </button>
                    <button
                      type="button"
                      className="fd-text-action dismiss"
                      aria-label="Dismiss proactive tip"
                      onClick={() => {
                        suggestionThrottleRef.current.dismiss(proactiveSug.id);
                        if (proactiveSug.kind === "confirm_workflow" && proactiveSug.targetId) {
                          void desktopBridge
                            .updateActivityWorkflow(proactiveSug.targetId, "rejected")
                            .catch(() => {});
                          setProactiveSug(null);
                        }
                        setSuggestionTick((t) => t + 1);
                      }}
                    >
                      <X size={11} />
                    </button>
                  </div>
                </div>
              )}

              {/* Glance-inspired pill navigation dock with live badge counts */}
              <nav className="fd-icon-nav" aria-label="Friday Island pages">
                <div className="fd-icon-nav-track fd-pill-nav-track">
                  {visibleTabs.map(({ id, label, icon: Icon }) => {
                    const isActive = activeTab === id;
                    const badge =
                      id === "notifications"
                        ? unreadAlertCount
                        : id === "todo"
                          ? pendingTodoBadge
                          : id === "shelf"
                            ? shelfBadgeCount
                            : 0;
                    return (
                      <button
                        key={id}
                        type="button"
                        className={`fd-icon-nav-btn fd-pill-nav-btn ${isActive ? "active" : ""}`}
                        onClick={() => selectTab(id)}
                        title={label}
                        aria-label={label}
                        aria-current={isActive ? "page" : undefined}
                      >
                        <Icon size={12} />
                        {isActive && <span className="fd-pill-nav-label">{label}</span>}
                        {badge > 0 && <span className="fd-pill-nav-badge">{badge > 9 ? "9+" : badge}</span>}
                      </button>
                    );
                  })}
                </div>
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
            <path d="M 0 0 L 12 0 A 12 12 0 0 0 0 12 Z" fill={earColor} />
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
