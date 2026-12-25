import * as React from "react";
import {
  Activity,
  AppWindow,
  ArrowDown,
  ArrowUp,
  BatteryCharging,
  Bell,
  Bluetooth,
  Cable,
  Camera,
  Check,
  CloudSun,
  Compass,
  Cpu,
  Droplets,
  FolderOpen,
  Gamepad2,
  Gauge,
  HardDrive,
  Laptop,
  Leaf,
  Lock,
  MemoryStick,
  Monitor,
  Pause,
  Play,
  Plug,
  SlidersHorizontal,
  Sparkles,
  Sun,
  Timer,
  Volume2,
  VolumeX,
  Wifi,
  WifiOff,
  Zap,
} from "lucide-react";
import { desktopBridge } from "../lib/bridge";
import { notchDataCache, NOTCH_CACHE_POLICIES, runAfterSettle } from "../lib/notchDataCache";
import {
  dispatchFridayNotification,
  notificationHistory,
  type StoredNotification,
} from "../lib/notificationBus";
import { resolveSourceAppIcons } from "../lib/sourceAppIcon";
import { parseWeatherInspectResponse, type ParsedWeatherBrief } from "../lib/weatherFormat";
import { playFridaySfx, soundManager } from "../lib/sfx";
import { formatMhz, formatSessionDuration, getTempSeverity } from "../lib/gamingProfiles";
import { getLocalDateKey } from "../lib/greetingMachine";
import {
  addWaterEntry,
  getTotalWaterMl,
  loadWaterLedger,
  removeWaterEntry,
  resetWaterLedger,
  saveWaterLedger,
  undoLastWaterEntry,
  type WaterLedgerState,
  type WaterLogEntry,
} from "../lib/waterLedger";
import type {
  ClipboardEntry,
  DesktopSettings,
  FridayExpression,
  GamingSessionSummary,
  LocalDeviceMetrics,
  MiniAppId,
  NetworkHealthSnapshot,
  QuickControlsState,
  SystemHealthDiagnostics,
} from "../types";
import { ActivityView } from "./ActivityView";
import { GlanceAlertsView } from "./GlanceAlertsView";
import { GlanceShelfView } from "./GlanceShelfView";
import { GlanceTodoCalendarView } from "./GlanceTodoCalendarView";
import { GlanceWeatherCard } from "./GlanceWeatherCard";
import { MediaPlayer } from "./MediaPlayer";
import { PrayerArcWidget } from "./PrayerArcWidget";
import { QuickLauncher } from "./QuickLauncher";
import { WaterTrackerWidget } from "./WaterTrackerWidget";

export interface MiniAppsProps {
  activeTab: MiniAppId;
  settings: DesktopSettings;
  onUpdateSettings: (next: DesktopSettings) => void;
  onOpenChat: () => void;
  onReturnMascot: () => void;
  onExpressionChange: (expr: FridayExpression) => void;
  onLyricsExpandedChange?: (open: boolean) => void;
  onNavigateTab?: (tab: MiniAppId) => void;
  onRequestCollapse?: () => void;
}

interface LocalTodo {
  id: string;
  text: string;
  done: boolean;
  time?: string;
  source?: "pocketdock" | "local";
}

interface AoiCalendarEvent {
  id: string;
  title: string;
  dateStr: string; // YYYY-MM-DD
  timeStr: string;
}

interface ShelfItem {
  id: string;
  name: string;
  sizeKb: number;
  addedAt: string;
  syncedBeam?: boolean;
}

export const MINI_APP_TABS: Array<{ id: MiniAppId; label: string; icon: React.ComponentType<{ size?: number }> }> = [
  { id: "media", label: "Media", icon: Play },
  { id: "controls", label: "Controls", icon: SlidersHorizontal },
  { id: "launcher", label: "Apps", icon: AppWindow },
  { id: "activity", label: "Activity", icon: Activity },
  { id: "weather", label: "Weather", icon: CloudSun },
  { id: "todo", label: "Tasks", icon: Check },
  { id: "notifications", label: "Alerts", icon: Bell },
  { id: "device", label: "This PC", icon: Laptop },
  { id: "focus", label: "Focus", icon: Timer },
  { id: "water", label: "Water", icon: Droplets },
  { id: "prayer", label: "Prayer", icon: Compass },
  { id: "shelf", label: "Shelf", icon: FolderOpen },
];

function formatNetSpeed(kbps: number): string {
  if (!Number.isFinite(kbps) || kbps < 0.5) return "0K";
  if (kbps >= 1024) return `${(kbps / 1024).toFixed(1)}M`;
  return `${Math.round(kbps)}K`;
}

// Module-level diagnostics hook (numeric counters only — zero private data or secrets)
if (typeof window !== "undefined") {
  (window as unknown as Record<string, unknown>).__FRIDAY_NOTCH_CACHE_DIAG__ = () =>
    notchDataCache.getDiagnostics();
}

export function MiniApps({
  activeTab,
  settings,
  onUpdateSettings,
  onOpenChat,
  onExpressionChange,
  onLyricsExpandedChange,
  onNavigateTab,
  onRequestCollapse,
}: MiniAppsProps) {
  const today = React.useMemo(() => new Date(), []);
  const [calMonthOffset, setCalMonthOffset] = React.useState(0);
  const [selectedCalDay, setSelectedCalDay] = React.useState<number | null>(null);
  const [qc, setQc] = React.useState<QuickControlsState | null>(
    () => notchDataCache.get<QuickControlsState>("qc:state"),
  );
  const [notifList, setNotifList] = React.useState<StoredNotification[]>(() => notificationHistory.list());
  const [notifAppIcons, setNotifAppIcons] = React.useState<Record<string, string>>(
    () => notchDataCache.get<Record<string, string>>("icons:alerts") ?? {},
  );
  const [brokenNotifImg, setBrokenNotifImg] = React.useState<Record<string, boolean>>({});

  React.useEffect(() => {
    return notificationHistory.subscribe(() => {
      setNotifList(notificationHistory.list());
    });
  }, []);

  // Resolve real Windows app logos for notification senders (shared cache; falls back to default icon)
  React.useEffect(() => {
    if (activeTab !== "notifications" || notifList.length === 0) return;
    const sources = notifList
      .map((n) => (n.sourceApp || "").trim())
      .filter((s) => s.length > 0 && !notifAppIcons[s.toLowerCase()]);
    if (sources.length === 0) return;
    let alive = true;
    const cancel = runAfterSettle(() => {
      void resolveSourceAppIcons(sources).then((found) => {
        if (Object.keys(found).length === 0) return;
        const cur = notchDataCache.get<Record<string, string>>("icons:alerts") ?? {};
        const next = { ...cur, ...found };
        notchDataCache.set("icons:alerts", next, NOTCH_CACHE_POLICIES.appIcons);
        if (alive) setNotifAppIcons(next);
      });
    }, 260);
    return () => {
      alive = false;
      cancel();
    };
  }, [activeTab, notifList, notifAppIcons]);

  React.useEffect(() => {
    if (activeTab !== "controls" && activeTab !== "aoi") return;
    let alive = true;
    const load = (force = false) => {
      void notchDataCache
        .fetch("qc:state", () => desktopBridge.getQuickControls(), { ...NOTCH_CACHE_POLICIES.quickControls, force })
        .then(({ value }) => {
          if (alive && value) setQc(value);
        });
    };
    const cancel = runAfterSettle(() => load(false), 180);
    const warmSync = window.setTimeout(() => load(true), 1800);
    let unlistenVol = () => {};
    void desktopBridge
      .listen<{ level: number; muted: boolean }>("hud-volume", (v) => {
        const cur = notchDataCache.get<QuickControlsState>("qc:state");
        if (cur) {
          const next = { ...cur, volume: v.level, muted: v.muted };
          notchDataCache.set("qc:state", next, NOTCH_CACHE_POLICIES.quickControls);
          setQc(next);
        }
      })
      .then((fn) => {
        unlistenVol = fn;
      });
    return () => {
      alive = false;
      cancel();
      window.clearTimeout(warmSync);
      unlistenVol();
    };
  }, [activeTab]);
  const [newTodoDate, setNewTodoDate] = React.useState<string>(() => {
    const now = new Date();
    return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
  });

  // ── 1. Local PC Hardware Monitor & Gaming Intelligence ──────────────────
  const [device, setDevice] = React.useState<LocalDeviceMetrics | null>(
    () => notchDataCache.get<LocalDeviceMetrics>("device:metrics"),
  );
  const [deviceErr, setDeviceErr] = React.useState<string | null>(null);
  const [gamingSessionsOpen, setGamingSessionsOpen] = React.useState(false);
  const [gamingSessions, setGamingSessions] = React.useState<GamingSessionSummary[]>([]);
  const [healthDrawer, setHealthDrawer] = React.useState<"none" | "network" | "diag">("none");
  const [netHealth, setNetHealth] = React.useState<NetworkHealthSnapshot | null>(
    () => notchDataCache.get<NetworkHealthSnapshot>("network:health"),
  );
  const [sysDiag, setSysDiag] = React.useState<SystemHealthDiagnostics | null>(null);
  const [probingNet, setProbingNet] = React.useState(false);

  // Event-driven Network Health subscription (zero frontend polling loop!)
  React.useEffect(() => {
    let alive = true;
    void desktopBridge
      .getNetworkHealthSnapshot()
      .then((snap) => {
        if (!alive) return;
        notchDataCache.set("network:health", snap, { freshMs: 30_000, maxStaleMs: 120_000, source: "network_health" });
        setNetHealth(snap);
      })
      .catch(() => {});
    let unlisten: (() => void) | null = null;
    void desktopBridge
      .listenNetworkHealthChanged((snap) => {
        if (!alive) return;
        notchDataCache.set("network:health", snap, { freshMs: 30_000, maxStaleMs: 120_000, source: "network_health" });
        setNetHealth(snap);
      })
      .then((fn) => {
        if (alive) unlisten = fn;
        else fn();
      });
    const onOpenInspector = () => {
      setGamingSessionsOpen(false);
      setHealthDrawer("network");
      void desktopBridge.getSystemHealthDiagnostics().then((d) => {
        if (alive) setSysDiag(d);
      });
    };
    window.addEventListener("friday-open-health-inspector", onOpenInspector);
    return () => {
      alive = false;
      unlisten?.();
      window.removeEventListener("friday-open-health-inspector", onOpenInspector);
    };
  }, []);

  React.useEffect(() => {
    const needsDevice =
      activeTab === "device" ||
      (activeTab === "weather" && (settings.widgetLeft === "battery" || settings.widgetRight === "battery"));
    if (!needsDevice) return;
    let alive = true;
    const poll = (force = false) => {
      void notchDataCache
        .fetch("device:metrics", () => desktopBridge.getLocalDeviceMetrics(), {
          ...NOTCH_CACHE_POLICIES.deviceMetrics,
          force,
        })
        .then(({ value: d, error }) => {
          if (!alive) return;
          if (d) {
            setDevice(d);
            setDeviceErr(null);
          } else if (error) {
            setDeviceErr(error);
          }
        });
    };
    const cancel = runAfterSettle(() => poll(false), 180);
    const id = window.setInterval(() => poll(true), activeTab === "device" ? 3000 : 12_000);
    return () => {
      alive = false;
      cancel();
      window.clearInterval(id);
    };
  }, [activeTab, settings.widgetLeft, settings.widgetRight]);

  // ── 3. Weather (Persistent SWR + Location-Scoped Invalidation) ───────────
  const weatherCacheKey = `weather:${settings.weatherLocation.trim().toLowerCase() || "default"}`;
  const [weatherData, setWeatherData] = React.useState<ParsedWeatherBrief | null>(
    () => notchDataCache.get<ParsedWeatherBrief>(weatherCacheKey),
  );

  React.useEffect(() => {
    const cached = notchDataCache.get<ParsedWeatherBrief>(weatherCacheKey);
    if (cached) setWeatherData(cached);
    return notchDataCache.subscribe(weatherCacheKey, (entry) => {
      if (entry?.value) setWeatherData(entry.value as ParsedWeatherBrief);
    });
  }, [weatherCacheKey]);

  const fetchWeather = React.useCallback(
    (force = false) => {
      void notchDataCache
        .fetch(
          weatherCacheKey,
          async () => {
            const res = await desktopBridge.aoiGet<Record<string, unknown>>(
              `/api/weather/inspect?location=${encodeURIComponent(settings.weatherLocation)}`,
            );
            let nextWeather = parseWeatherInspectResponse(res, settings.weatherLocation);
            if (nextWeather.daily.length < 5) {
              const loc = (res?.location && typeof res.location === "object"
                ? res.location
                : {}) as Record<string, unknown>;
              const lat = typeof loc.latitude === "number" ? loc.latitude : Number(loc.latitude);
              const lon = typeof loc.longitude === "number" ? loc.longitude : Number(loc.longitude);
              if (Number.isFinite(lat) && Number.isFinite(lon) && Math.abs(lat) <= 90 && Math.abs(lon) <= 180) {
                const enriched = await desktopBridge.fetchOpenMeteoDaily(lat, lon);
                if (enriched.ok && enriched.daily.length >= 3) {
                  nextWeather = parseWeatherInspectResponse(
                    { ...res, daily: enriched.daily },
                    settings.weatherLocation,
                  );
                }
              }
            }
            return nextWeather;
          },
          {
            ...NOTCH_CACHE_POLICIES.weather,
            scope: settings.weatherLocation.trim().toLowerCase(),
            force,
            validate: (w) => Boolean(w && (w.temp !== undefined || w.hourly.length > 0 || w.daily.length > 0)),
          },
        )
        .then(({ value, stale, error }) => {
          if (value) {
            setWeatherData(stale && error ? { ...value, stale: true } : value);
          } else if (error) {
            setWeatherData((prev) =>
              prev ?? {
                loc: settings.weatherLocation,
                summary: "Offline",
                icon: "cloudy",
                hourly: [],
                daily: [],
                offline: true,
              },
            );
          }
        });
    },
    [settings.weatherLocation, weatherCacheKey],
  );

  React.useEffect(() => {
    if (activeTab !== "weather") return;
    return runAfterSettle(() => fetchWeather(false), 280);
  }, [activeTab, fetchWeather]);

  // ── 4. TodoList ↔ AOI PocketDock Live Sync (Persistent SWR + Optimistic) ─
  const [todos, setTodos] = React.useState<LocalTodo[]>(() => {
    const cached = notchDataCache.get<LocalTodo[]>("tasks:pocketdock");
    if (cached) return cached;
    try {
      const raw = localStorage.getItem("friday.desktop.todos.v2");
      return raw ? (JSON.parse(raw) as LocalTodo[]) : [];
    } catch {
      return [];
    }
  });
  const [todoSynced, setTodoSynced] = React.useState<"synced" | "local" | "syncing">("local");
  const [addingTodo, setAddingTodo] = React.useState(false);
  const [newTodo, setNewTodo] = React.useState("");

  React.useEffect(() => {
    return notchDataCache.subscribe("tasks:pocketdock", (entry) => {
      if (Array.isArray(entry?.value)) {
        setTodos(entry.value as LocalTodo[]);
      }
    });
  }, []);

  const syncPocketDockFromAoi = React.useCallback((force = false) => {
    const existing = notchDataCache.getEntry<LocalTodo[]>("tasks:pocketdock");
    if (!existing) setTodoSynced("syncing");
    void notchDataCache
      .fetch(
        "tasks:pocketdock",
        async () => {
          const res = await desktopBridge.aoiGet<Record<string, unknown>>("/api/pocketdock/tasks");
          const list = Array.isArray(res?.tasks) ? res.tasks : [];
          return list.map((item, idx): LocalTodo => {
            const obj = (item && typeof item === "object" ? item : {}) as Record<string, unknown>;
            const st = String(obj.statusName || obj.status || "").toLowerCase();
            let timeStr: string | undefined;
            if (typeof obj.dueAt === "number" && Number.isFinite(obj.dueAt)) {
              timeStr = new Date(obj.dueAt).toISOString();
            } else if (obj.due_date) {
              timeStr = String(obj.due_date);
            }
            return {
              id: String(obj.id ?? `pd-${idx}`),
              text: String(obj.title ?? obj.text ?? obj.name ?? "Task"),
              done: st === "done" || st === "completed" || obj.done === true,
              time: timeStr,
              source: "pocketdock",
            };
          });
        },
        { ...NOTCH_CACHE_POLICIES.tasks, force },
      )
      .then(({ value, fromCache, error }) => {
        if (value) {
          setTodos(value);
          setTodoSynced(error ? "local" : "synced");
          if (!fromCache) {
            try {
              localStorage.setItem("friday.desktop.todos.v2", JSON.stringify(value));
            } catch {}
          }
        } else {
          setTodoSynced("local");
        }
      });
  }, []);

  React.useEffect(() => {
    if (activeTab !== "todo" && activeTab !== "weather") return;
    return runAfterSettle(() => syncPocketDockFromAoi(false), 260);
  }, [activeTab, syncPocketDockFromAoi]);

  React.useEffect(() => {
    const onTasksUpdated = () => syncPocketDockFromAoi(true);
    window.addEventListener("friday-tasks-updated", onTasksUpdated);
    return () => window.removeEventListener("friday-tasks-updated", onTasksUpdated);
  }, [syncPocketDockFromAoi]);

  const saveTodos = (next: LocalTodo[]) => {
    setTodos(next);
    notchDataCache.set("tasks:pocketdock", next, NOTCH_CACHE_POLICIES.tasks);
    try {
      localStorage.setItem("friday.desktop.todos.v2", JSON.stringify(next));
    } catch {}
    // Push live to AOI PocketDock using canonical camelCase fields so AOI Web & Telegram stay in sync
    const nowMs = Date.now();
    const payloadTasks = next.map((t) => {
      let dueAt: number | null = null;
      if (t.time) {
        const parsed = Date.parse(t.time);
        if (!Number.isNaN(parsed)) {
          dueAt = parsed;
        }
      }
      return {
        id: t.id,
        title: t.text,
        statusName: t.done ? "DONE" : "TODO",
        priorityWeight: 2,
        dueAt,
        updatedAt: nowMs,
        completedAt: t.done ? nowMs : null,
      };
    });
    desktopBridge
      .aoiPost("/api/pocketdock/push", { tasks: payloadTasks })
      .then(() => {
        setTodoSynced("synced");
        window.dispatchEvent(new Event("friday-tasks-updated"));
      })
      .catch(() => setTodoSynced("local"));
  };

  // Canonical reminder firing is handled centrally by IslandSurface via ReminderService SSE + poll
  // (removing legacy UTC-substring local timer that caused timezone-shifted duplicate alerts).

  // ── 4b. AOI Calendar Events Live Sync (Persistent SWR) ───────────────────
  const [calEvents, setCalEvents] = React.useState<AoiCalendarEvent[]>(
    () => notchDataCache.get<AoiCalendarEvent[]>("calendar:events") ?? [],
  );
  React.useEffect(() => {
    return notchDataCache.subscribe("calendar:events", (entry) => {
      if (Array.isArray(entry?.value)) {
        setCalEvents(entry.value as AoiCalendarEvent[]);
      }
    });
  }, []);
  const syncCalendarFromAoi = React.useCallback((force = false) => {
    void notchDataCache
      .fetch(
        "calendar:events",
        async () => {
          const res = await desktopBridge.aoiGet<Record<string, unknown>>("/api/ops/calendar/events");
          const rawList = Array.isArray(res?.events) ? res.events : [];
          return rawList.map((ev, idx): AoiCalendarEvent => {
            const o = (ev && typeof ev === "object" ? ev : {}) as Record<string, unknown>;
            const start = String(o.start_iso || o.start || o.date || o.due_date || "");
            return {
              id: String(o.id ?? `cal-${idx}`),
              title: String(o.title ?? o.summary ?? "Event"),
              dateStr: start.slice(0, 10),
              timeStr: start.length >= 16 ? start.slice(11, 16) : "",
            };
          });
        },
        { ...NOTCH_CACHE_POLICIES.calendar, force },
      )
      .then(({ value }) => {
        if (value) setCalEvents(value);
      });
  }, []);

  React.useEffect(() => {
    if (activeTab !== "weather" && activeTab !== "todo" && activeTab !== "calendar") return;
    return runAfterSettle(() => syncCalendarFromAoi(false), 300);
  }, [activeTab, syncCalendarFromAoi]);

  React.useEffect(() => {
    const onRemUpdated = () => syncCalendarFromAoi(true);
    window.addEventListener("friday-reminders-updated", onRemUpdated);
    return () => window.removeEventListener("friday-reminders-updated", onRemUpdated);
  }, [syncCalendarFromAoi]);

  // ── 5. Focus Pomodoro (driven live by Settings durations) ────────────────
  const [focusMode, setFocusMode] = React.useState<"focus" | "short" | "long">("focus");
  const focusPresetMin =
    focusMode === "focus"
      ? settings.pomodoroFocusMin || 25
      : focusMode === "short"
        ? settings.pomodoroShortBreakMin || 5
        : settings.pomodoroLongBreakMin || 15;
  const [focusSec, setFocusSec] = React.useState(focusPresetMin * 60);
  const [focusRunning, setFocusRunning] = React.useState(false);

  React.useEffect(() => {
    if (!focusRunning) {
      setFocusSec(focusPresetMin * 60);
      window.dispatchEvent(new CustomEvent("friday-live-activity", { detail: { label: null } }));
    }
  }, [focusPresetMin, focusRunning]);

  React.useEffect(() => {
    if (!focusRunning) return;
    const mm = String(Math.floor(focusSec / 60)).padStart(2, "0");
    const ss = String(focusSec % 60).padStart(2, "0");
    window.dispatchEvent(
      new CustomEvent("friday-live-activity", { detail: { label: `Focus ${mm}:${ss}` } }),
    );
  }, [focusRunning, focusSec]);

  React.useEffect(() => {
    if (!focusRunning) return;
    const id = window.setInterval(() => {
      setFocusSec((prev) => {
        if (prev <= 1) {
          setFocusRunning(false);
          onExpressionChange("excited");
          playFridaySfx("success_bloom", settings.soundEnabled, settings.soundVolume);
          window.dispatchEvent(
            new CustomEvent("friday-mascot-event", { detail: { eventId: "activity.focus_complete" } }),
          );
          window.dispatchEvent(
            new CustomEvent("friday-notify", {
              detail: { title: "Pomodoro complete", body: `${focusPresetMin}m session finished` },
            }),
          );
          return 0;
        }
        return prev - 1;
      });
    }, 1000);
    return () => window.clearInterval(id);
  }, [focusRunning, focusPresetMin, onExpressionChange, settings.soundEnabled, settings.soundVolume]);

  // ── 6. Water (local-date-reset ledger + smooth liquid visualization) ─────
  const [waterLedger, setWaterLedger] = React.useState<WaterLedgerState>(() => loadWaterLedger());
  const [waterCelebrating, setWaterCelebrating] = React.useState(false);
  const [waterPulse, setWaterPulse] = React.useState(false);
  const waterPulseTimerRef = React.useRef<number | null>(null);
  const waterCelebrateTimerRef = React.useRef<number | null>(null);
  const waterMl = getTotalWaterMl(waterLedger);

  React.useEffect(() => {
    return () => {
      if (waterPulseTimerRef.current !== null) window.clearTimeout(waterPulseTimerRef.current);
      if (waterCelebrateTimerRef.current !== null) window.clearTimeout(waterCelebrateTimerRef.current);
    };
  }, []);

  const persistAndSyncWater = React.useCallback(
    (next: WaterLedgerState) => {
      const stamped: WaterLedgerState = { ...next, updatedAt: next.updatedAt || Date.now() };
      setWaterLedger(stamped);
      saveWaterLedger(stamped);
      void desktopBridge
        .aoiPost<{
          ok?: boolean;
          staleRejected?: boolean;
          water?: { date?: string; entries?: WaterLogEntry[]; updatedAt?: number };
        }>("/api/desktop/water", {
          date: stamped.date,
          intakeMl: getTotalWaterMl(stamped),
          goalMl: settings.waterGoalMl,
          entries: stamped.entries,
          updatedAt: stamped.updatedAt,
          source: "desktop",
        })
        .then((res) => {
          if (res?.staleRejected && res.water && res.water.date === getLocalDateKey()) {
            const remote: WaterLedgerState = {
              date: res.water.date,
              entries: Array.isArray(res.water.entries) ? res.water.entries : [],
              updatedAt: Number(res.water.updatedAt || 0),
            };
            setWaterLedger(remote);
            saveWaterLedger(remote);
          }
        })
        .catch(() => {});
    },
    [settings.waterGoalMl],
  );

  // Sync canonical daily water intake via LWW when Water tab opens or heartbeat reconciles
  React.useEffect(() => {
    const onSynced = () => setWaterLedger(loadWaterLedger(getLocalDateKey()));
    window.addEventListener("friday-water-synced", onSynced);
    return () => window.removeEventListener("friday-water-synced", onSynced);
  }, []);

  React.useEffect(() => {
    if (activeTab !== "water") return;
    const todayKey = getLocalDateKey();
    const localCur = loadWaterLedger(todayKey);
    setWaterLedger(localCur);
    let alive = true;
    desktopBridge
      .aoiGet<{
        ok?: boolean;
        water?: { date?: string; intakeMl?: number; entries?: WaterLogEntry[]; updatedAt?: number };
      }>("/api/desktop/water")
      .then((res) => {
        if (!alive || !res?.water) return;
        if (res.water.date && res.water.date !== todayKey) return;
        const remoteUpdatedAt = Number(res.water.updatedAt || 0);
        const localUpdatedAt = Number(localCur.updatedAt || 0);
        if (remoteUpdatedAt > localUpdatedAt && Array.isArray(res.water.entries)) {
          const merged: WaterLedgerState = {
            date: todayKey,
            entries: res.water.entries,
            updatedAt: remoteUpdatedAt,
          };
          setWaterLedger(merged);
          saveWaterLedger(merged);
        }
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [activeTab]);

  const addWater = (ml: number) => {
    const prevTotal = waterMl;
    const now = new Date();
    const next = addWaterEntry(waterLedger, ml, now);
    const newTotal = getTotalWaterMl(next);
    if (newTotal === prevTotal && next.entries.length === waterLedger.entries.length) return;
    persistAndSyncWater(next);

    setWaterPulse(true);
    if (waterPulseTimerRef.current !== null) window.clearTimeout(waterPulseTimerRef.current);
    waterPulseTimerRef.current = window.setTimeout(() => setWaterPulse(false), 520);
    onExpressionChange("happy");
    soundManager.playEvent("water.intake", settings);

    const todayKey = getLocalDateKey(now);
    const alreadyCelebrated = (() => {
      try {
        return localStorage.getItem("friday.desktop.waterGoalCelebratedDate") === todayKey;
      } catch {
        return false;
      }
    })();

    // Trigger celebration ONLY ONCE per daily target completion
    if (prevTotal < settings.waterGoalMl && newTotal >= settings.waterGoalMl && !alreadyCelebrated) {
      try {
        localStorage.setItem("friday.desktop.waterGoalCelebratedDate", todayKey);
      } catch {}
      setWaterCelebrating(true);
      onExpressionChange("excited");
      soundManager.playEvent("water.goal", settings);
      window.dispatchEvent(
        new CustomEvent("friday-mascot-event", { detail: { eventId: "activity.water_goal" } }),
      );
      dispatchFridayNotification({
        source: "water",
        category: "water_goal",
        title: "Daily water goal reached!",
        body: `${(newTotal / 1000).toFixed(1)} L today`,
        priority: "normal",
        dedupKey: `water-goal-${todayKey}`,
        targetTab: "water",
      });
      if (waterCelebrateTimerRef.current !== null) window.clearTimeout(waterCelebrateTimerRef.current);
      waterCelebrateTimerRef.current = window.setTimeout(() => setWaterCelebrating(false), 1800);
    }
  };

  const removeWater = (id: string) => {
    const next = removeWaterEntry(waterLedger, id);
    persistAndSyncWater(next);
  };

  const undoWater = () => {
    const { next, removed } = undoLastWaterEntry(waterLedger);
    if (!removed) return;
    persistAndSyncWater(next);
  };

  const resetWater = () => {
    const next = resetWaterLedger(getLocalDateKey());
    persistAndSyncWater(next);
  };

  // Live hourly daytime hydration reminder (honors settings.waterReminders)
  React.useEffect(() => {
    if (!settings.waterReminders) return;
    const id = window.setInterval(() => {
      const now = new Date();
      const hr = now.getHours();
      if (hr >= 8 && hr <= 21 && waterMl < settings.waterGoalMl) {
        dispatchFridayNotification({
          source: "water",
          category: "water_reminder",
          title: "Hydration reminder",
          body: `${(waterMl / 1000).toFixed(1)} / ${(settings.waterGoalMl / 1000).toFixed(1)} L`,
          priority: "low",
          dedupKey: `water-rem-${now.toDateString()}-${hr}`,
          targetTab: "water",
        });
        playFridaySfx("confirm_soft", settings.soundEnabled, settings.soundVolume);
      }
    }, 60 * 60 * 1000);
    return () => window.clearInterval(id);
  }, [settings.waterReminders, waterMl, settings.waterGoalMl, settings.soundEnabled, settings.soundVolume]);

  // ── 7. Prayer display clock (alert scheduler lives in always-mounted IslandSurface!) ──
  const [nowTick, setNowTick] = React.useState(() => new Date());

  React.useEffect(() => {
    const id = window.setInterval(() => setNowTick(new Date()), 20_000);
    return () => window.clearInterval(id);
  }, []);

  // ── 8. Shelf: AOI Beam SEND / DROP ONLY (persisted recent transfer cache) ─
  const [sentBeam, setSentBeam] = React.useState<ShelfItem[]>(
    () => notchDataCache.get<ShelfItem[]>("beam:recent") ?? [],
  );
  const [beamSendState, setBeamSendState] = React.useState<"idle" | "uploading" | "sent" | "error">("idle");

  React.useEffect(() => {
    const onBeamSent = (ev: Event) => {
      const names = (ev as CustomEvent<{ names?: string[] }>).detail?.names ?? [];
      if (names.length === 0) return;
      const nowStr = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
      setSentBeam((prev) => {
        const next = [
          ...names.map((name, idx) => ({
            id: `sent-${Date.now()}-${idx}`,
            name,
            sizeKb: 0,
            addedAt: nowStr,
            syncedBeam: true,
          })),
          ...prev,
        ].slice(0, 6);
        notchDataCache.set("beam:recent", next, NOTCH_CACHE_POLICIES.beamRecent);
        return next;
      });
      setBeamSendState("sent");
    };
    window.addEventListener("friday-beam-sent", onBeamSent);
    return () => window.removeEventListener("friday-beam-sent", onBeamSent);
  }, []);

  React.useEffect(() => {
    if (activeTab === "shelf" && settings.shelfStartEmpty) {
      setSentBeam([]);
    }
  }, [activeTab, settings.shelfStartEmpty]);

  const sendFilesToBeam = async (files: File[]) => {
    if (!settings.permissions.fileShelf || files.length === 0) return;
    setBeamSendState("uploading");
    let anyOk = false;
    for (const f of files.slice(0, 4)) {
      if (f.size <= 16 * 1024 * 1024) {
        try {
          const buf = await f.arrayBuffer();
          const bytes = Array.from(new Uint8Array(buf));
          const q = `/api/beam/upload?filename=${encodeURIComponent(f.name)}&mime_type=${encodeURIComponent(
            f.type || "application/octet-stream",
          )}&send_to_telegram=false`;
          await desktopBridge.aoiUploadBytes(q, bytes, f.type || "application/octet-stream");
          anyOk = true;
          const sentItem: ShelfItem = {
            id: `sent-${f.name}-${Date.now()}`,
            name: f.name,
            sizeKb: Math.max(1, Math.round(f.size / 1024)),
            addedAt: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
            syncedBeam: true,
          };
          setSentBeam((prev) => [sentItem, ...prev].slice(0, 6));
        } catch {
          // continue remaining files
        }
      }
    }
    setBeamSendState(anyOk ? "sent" : "error");
    if (anyOk) {
      playFridaySfx("confirm_soft", settings.soundEnabled, settings.soundVolume);
      onExpressionChange("happy");
    }
  };

  const handleDropFiles = async (e: React.DragEvent) => {
    e.preventDefault();
    const files = Array.from(e.dataTransfer.files || []);
    await sendFilesToBeam(files);
  };

  // ── 9. Smart Clipboard (Persistent SWR metadata + event-driven updates) ──
  const [clipboardItems, setClipboardItems] = React.useState<ClipboardEntry[]>(
    () => notchDataCache.get<ClipboardEntry[]>("shelf:entries") ?? [],
  );
  const [copiedId, setCopiedId] = React.useState<string | null>(null);
  const [beamingClipId, setBeamingClipId] = React.useState<string | null>(null);
  const [beamDragOver, setBeamDragOver] = React.useState(false);

  const updateClipboardAndCache = React.useCallback((next: ClipboardEntry[]) => {
    notchDataCache.set("shelf:entries", next, NOTCH_CACHE_POLICIES.shelfMeta);
    setClipboardItems(next);
  }, []);

  React.useEffect(() => {
    if (activeTab !== "shelf") return;
    let alive = true;
    let unlisten = () => {};
    const cancel = runAfterSettle(() => {
      void notchDataCache
        .fetch("shelf:entries", () => desktopBridge.getClipboardHistory(), NOTCH_CACHE_POLICIES.shelfMeta)
        .then(({ value }) => {
          if (alive && Array.isArray(value)) setClipboardItems(value);
        });
    }, 220);
    void desktopBridge
      .listen<ClipboardEntry[]>("clipboard-updated", (items) => {
        if (Array.isArray(items)) updateClipboardAndCache(items);
      })
      .then((fn) => {
        unlisten = fn;
      });
    return () => {
      alive = false;
      cancel();
      unlisten();
    };
  }, [activeTab, updateClipboardAndCache]);

  const handleCopyHistory = (id: string) => {
    void desktopBridge.copyClipboardItem(id).then((updated) => {
      updateClipboardAndCache(updated);
      setCopiedId(id);
      playFridaySfx("confirm_soft", settings.soundEnabled, settings.soundVolume);
      window.setTimeout(() => setCopiedId((cur) => (cur === id ? null : cur)), 1100);
    });
  };

  const handleBeamClipboardFile = async (entry: ClipboardEntry) => {
    const firstPath = entry.filePaths[0];
    if (!firstPath) return;
    setBeamingClipId(entry.id);
    setBeamSendState("uploading");
    try {
      await desktopBridge.aoiUploadLocalFile(firstPath);
      const name = firstPath.split(/[\\/]/).pop() || entry.preview;
      setSentBeam((prev) => [
        {
          id: `sent-${Date.now()}`,
          name,
          sizeKb: 0,
          addedAt: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
          syncedBeam: true,
        },
        ...prev,
      ].slice(0, 6));
      setBeamSendState("sent");
      playFridaySfx("confirm_soft", settings.soundEnabled, settings.soundVolume);
    } catch {
      setBeamSendState("error");
    } finally {
      window.setTimeout(() => setBeamingClipId((cur) => (cur === entry.id ? null : cur)), 1100);
    }
  };

  const handlePickBeamFiles = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    await sendFilesToBeam(Array.from(files));
  };

  // ── RENDER: Media ────────────────────────────────────────────────────────
  if (activeTab === "media") {
    return (
      <MediaPlayer
        settings={settings}
        onExpressionChange={onExpressionChange}
        onLyricsExpandedChange={onLyricsExpandedChange}
      />
    );
  }

  // ── RENDER: Glance-Inspired 3-Column Weather Briefing ─────────────────────
  if (activeTab === "weather") {
    return (
      <GlanceWeatherCard
        data={weatherData}
        fallbackLocation={settings.weatherLocation}
        reducedMotion={Boolean(settings.reducedMotion)}
        onRefresh={() => fetchWeather(true)}
      />
    );
  }

  // ── RENDER: Glance-Inspired 2-Column Tasks & Calendar Workspace ──────────
  if (activeTab === "todo" || activeTab === "calendar") {
    return (
      <GlanceTodoCalendarView
        initialView={activeTab === "calendar" ? "calendar" : "tasks"}
        today={today}
        settings={settings}
        todos={todos}
        todoSynced={todoSynced}
        calEvents={calEvents}
        calMonthOffset={calMonthOffset}
        setCalMonthOffset={setCalMonthOffset}
        selectedCalDay={selectedCalDay}
        setSelectedCalDay={setSelectedCalDay}
        addingTodo={addingTodo}
        setAddingTodo={setAddingTodo}
        newTodo={newTodo}
        setNewTodo={setNewTodo}
        newTodoDate={newTodoDate}
        setNewTodoDate={setNewTodoDate}
        onSaveTodos={saveTodos}
      />
    );
  }

  // ── RENDER: Phase 2 Instant Quick Launcher ───────────────────────────────
  if (activeTab === "launcher") {
    return (
      <QuickLauncher
        settings={settings}
        onExpressionChange={onExpressionChange}
        onOpenChat={onOpenChat}
        onRequestCollapse={onRequestCollapse}
      />
    );
  }

  if (activeTab === "activity") {
    return <ActivityView settings={settings} onUpdateSettings={onUpdateSettings} />;
  }

  // ── RENDER: This PC (Icon-First Local Windows Hardware Dashboard) ────────
  if (activeTab === "device") {
    if (deviceErr) {
      return (
        <div className="fd-empty-box">
          <p className="fd-hint">{deviceErr}</p>
        </div>
      );
    }
    if (!device) {
      return (
        <div className="fd-empty-box">
          <p className="fd-hint">Sampling local Windows hardware…</p>
        </div>
      );
    }
    const gpuPct =
      device.gpu.available && device.gpu.utilizationPercent != null
        ? Math.min(100, device.gpu.utilizationPercent)
        : 0;
    const cpuTempSev = getTempSeverity(device.cpuTempC);
    const gpuTempSev = getTempSeverity(device.gpu.temperatureC);
    const formatWib = (ts: number) => {
      try {
        return new Intl.DateTimeFormat("en-GB", {
          timeZone: "Asia/Jakarta",
          hour: "2-digit",
          minute: "2-digit",
          hour12: false,
        }).format(new Date(ts));
      } catch {
        return "";
      }
    };
    const netTone = !netHealth || netHealth.stale
      ? "stale"
      : netHealth.severity === "critical"
        ? "critical"
        : netHealth.severity === "important"
          ? "warn"
          : "healthy";
    const netLabel = !netHealth
      ? "Net —"
      : netHealth.stale
        ? "Stale"
        : netHealth.state === "healthy" || netHealth.state === "recovered"
          ? netHealth.avgRttMs != null
            ? `${Math.round(netHealth.avgRttMs)}ms`
            : "OK"
          : netHealth.stateLabel;
    const cacheDiag = notchDataCache.getDiagnostics();

    return (
      <div className="fd-hw-layout">
        {healthDrawer !== "none" ? (
          <div className="fd-gs-popover fd-nh-drawer">
            <div className="fd-row-between" style={{ marginBottom: 4, gap: 6 }}>
              <div className="fd-row-gap" style={{ gap: 4 }}>
                <button
                  type="button"
                  className={`fd-chip ${healthDrawer === "network" ? "active" : ""}`}
                  style={{ padding: "1px 7px", fontSize: 9.5 }}
                  onClick={() => setHealthDrawer("network")}
                >
                  Network{netHealth && netHealth.recentIncidents.length > 0 ? ` (${netHealth.recentIncidents.length})` : ""}
                </button>
                <button
                  type="button"
                  className={`fd-chip ${healthDrawer === "diag" ? "active" : ""}`}
                  style={{ padding: "1px 7px", fontSize: 9.5 }}
                  onClick={() => {
                    setHealthDrawer("diag");
                    void desktopBridge.getSystemHealthDiagnostics().then(setSysDiag).catch(() => {});
                  }}
                >
                  Diagnostics
                </button>
                <button
                  type="button"
                  className="fd-chip"
                  style={{ padding: "1px 7px", fontSize: 9.5 }}
                  disabled={probingNet}
                  onClick={() => {
                    setProbingNet(true);
                    void desktopBridge
                      .runNetworkProbeNow()
                      .then((snap) => {
                        if (snap) setNetHealth(snap);
                        return desktopBridge.getSystemHealthDiagnostics();
                      })
                      .then((d) => setSysDiag(d))
                      .catch(() => {})
                      .finally(() => setProbingNet(false));
                  }}
                >
                  {probingNet ? "Probing…" : "Probe Now"}
                </button>
              </div>
              <button
                type="button"
                className="fd-text-action dismiss"
                onClick={() => setHealthDrawer("none")}
              >
                Back
              </button>
            </div>

            {healthDrawer === "network" ? (
              <div className="fd-nh-body fd-chat-scroll">
                <div className="fd-nh-metrics-row">
                  <span className={`fd-nh-badge tone-${netTone}`}>
                    {netHealth?.stale ? "Stale" : netHealth?.stateLabel || "Checking"}
                  </span>
                  <span className="fd-nh-kv">GW {netHealth?.gatewayIp || "—"} ({netHealth?.gateway.avgRttMs != null ? `${netHealth.gateway.avgRttMs.toFixed(0)}ms` : "—"})</span>
                  <span className="fd-nh-kv">RTT {netHealth?.avgRttMs != null ? `${netHealth.avgRttMs.toFixed(0)}ms` : "—"}</span>
                  <span className="fd-nh-kv">Loss {netHealth ? `${netHealth.packetLossPct.toFixed(1)}%` : "—"}</span>
                  <span className="fd-nh-kv">DNS {netHealth?.dns.sent ? (netHealth.dns.consecutiveFailures >= 2 ? "Fail" : `${Math.round(netHealth.dns.recentRttMs ?? 0)}ms`) : "—"}</span>
                  <span className="fd-nh-kv">HTTPS {netHealth?.https.sent ? (netHealth.https.consecutiveFailures >= 2 ? "Fail" : `${Math.round(netHealth.https.recentRttMs ?? 0)}ms`) : "—"}</span>
                  <span className="fd-nh-kv">Avail {netHealth ? `${netHealth.dailyAvailabilityPct.toFixed(1)}%` : "—"}</span>
                </div>
                {netHealth?.icmpFiltered && (
                  <p className="fd-muted" style={{ fontSize: 9.5, margin: "2px 0" }}>
                    ICMP filtered on this network; HTTPS health checks confirm internet connectivity.
                  </p>
                )}
                {!netHealth || netHealth.recentIncidents.length === 0 ? (
                  <p className="fd-hint" style={{ marginTop: 4 }}>No confirmed network incidents recorded.</p>
                ) : (
                  netHealth.recentIncidents.slice(0, 4).map((inc) => (
                    <div key={inc.id} className={`fd-gs-row fd-nh-inc sev-${inc.severity}`}>
                      <span className="fd-truncate" style={{ fontWeight: 600 }}>
                        {inc.active ? "● " : "✓ "}
                        {inc.evidenceSummary}
                      </span>
                      <span className="fd-muted" style={{ flexShrink: 0 }}>
                        {formatWib(inc.detectedMs)} WIB · {inc.durationSec}s
                      </span>
                    </div>
                  ))
                )}
              </div>
            ) : (
              <div className="fd-nh-body fd-chat-scroll">
                <div className="fd-nh-metrics-row">
                  <span className="fd-nh-kv">Probes {sysDiag?.probeCount ?? 0} ({sysDiag?.probeErrorCount ?? 0} err)</span>
                  <span className="fd-nh-kv">Exec {sysDiag?.lastProbeExecMs ?? 0}ms</span>
                  <span className="fd-nh-kv">Poll {sysDiag?.samplingIntervalSec ?? netHealth?.monitoringIntervalSec ?? 10}s</span>
                  <span className="fd-nh-kv">Friday {sysDiag ? `${sysDiag.fridayProcessRamMb.toFixed(1)} MB` : "—"}</span>
                  <span className="fd-nh-kv">Storage {sysDiag ? `${sysDiag.storageTotalKb.toFixed(0)} KB` : "—"}</span>
                  <span className="fd-nh-kv">Cache {cacheDiag.hits}h/{cacheDiag.misses}m</span>
                </div>
                {sysDiag && sysDiag.recentEvents.length > 0 ? (
                  sysDiag.recentEvents.slice(0, 4).map((ev) => (
                    <div key={ev.id} className="fd-gs-row">
                      <span className="fd-truncate">{ev.eventType}: {ev.title}</span>
                      <span className="fd-muted">{formatWib(ev.timestampMs)} WIB</span>
                    </div>
                  ))
                ) : (
                  <p className="fd-hint" style={{ marginTop: 4 }}>System health nominal · zero recent warnings.</p>
                )}
              </div>
            )}
          </div>
        ) : gamingSessionsOpen ? (
          <div className="fd-gs-popover">
            <div className="fd-row-between" style={{ marginBottom: 4 }}>
              <span className="fd-metric-label">RECENT GAMING SESSIONS</span>
              <button
                type="button"
                className="fd-text-action dismiss"
                onClick={() => setGamingSessionsOpen(false)}
              >
                Back to Stats
              </button>
            </div>
            {gamingSessions.length === 0 ? (
              <p className="fd-hint">No gaming sessions recorded yet.</p>
            ) : (
              gamingSessions.slice(0, 3).map((gs) => (
                <div key={gs.id} className="fd-gs-row">
                  <span className="fd-truncate" style={{ fontWeight: 600 }}>{gs.displayName}</span>
                  <span className="fd-muted">{formatSessionDuration(gs.durationSec)}</span>
                  <span>C{Math.round(gs.avgCpuPct)}%</span>
                  <span>{gs.avgGpuPct != null ? `G${Math.round(gs.avgGpuPct)}%` : "G—"}</span>
                  <span>{gs.maxGpuTempC != null ? `${Math.round(gs.maxGpuTempC)}°C` : "—"}</span>
                </div>
              ))
            )}
          </div>
        ) : (
          <div className="fd-hw-grid">
            {/* CPU */}
            <div
              className="fd-solid-card fd-hw-card"
              title={`${device.cpuBrand}${device.cpuFreqMhz ? ` · ${formatMhz(device.cpuFreqMhz)}` : ""}`}
            >
              <div className="fd-hw-top">
                <span className="fd-hw-icon">
                  <Cpu size={13} />
                </span>
                <strong className="fd-hw-val">{device.cpuPercent.toFixed(0)}%</strong>
              </div>
              <div className="fd-row-between">
                <span className="fd-hw-label">
                  CPU{device.cpuFreqMhz ? ` ${formatMhz(device.cpuFreqMhz).replace(" GHz", "G")}` : ""}
                </span>
                <span className={`fd-hw-sub temp-${cpuTempSev}`}>
                  {device.cpuTempC != null ? `${device.cpuTempC.toFixed(0)}°C` : "—"}
                </span>
              </div>
              <div className="fd-bar">
                <div className="fd-bar-fill" style={{ width: `${Math.min(100, device.cpuPercent)}%` }} />
              </div>
            </div>

            {/* Memory */}
            <div
              className="fd-solid-card fd-hw-card"
              title={`${device.ramUsedGb.toFixed(1)} GB used of ${device.ramTotalGb.toFixed(1)} GB`}
            >
              <div className="fd-hw-top">
                <span className="fd-hw-icon">
                  <MemoryStick size={13} />
                </span>
                <strong className="fd-hw-val">{device.ramPercent.toFixed(0)}%</strong>
              </div>
              <div className="fd-row-between">
                <span className="fd-hw-label">RAM</span>
                <span className="fd-hw-sub">
                  {device.ramUsedGb.toFixed(1)}/{device.ramTotalGb.toFixed(0)}G
                </span>
              </div>
              <div className="fd-bar">
                <div className="fd-bar-fill" style={{ width: `${Math.min(100, device.ramPercent)}%` }} />
              </div>
            </div>

            {/* GPU */}
            <div
              className="fd-solid-card fd-hw-card"
              title={`${device.gpu.name || "GPU"}${device.gpu.clockMhz ? ` · ${formatMhz(device.gpu.clockMhz)}` : ""}${device.gpu.memoryUsedMb != null ? ` · VRAM ${device.gpu.memoryUsedMb}/${device.gpu.memoryTotalMb ?? "?"} MB` : ""}${device.gpu.powerDrawW != null ? ` · ${device.gpu.powerDrawW.toFixed(0)}W` : ""}`}
            >
              <div className="fd-hw-top">
                <span className="fd-hw-icon">
                  <Monitor size={13} />
                </span>
                <strong className="fd-hw-val">
                  {device.gpu.available && device.gpu.utilizationPercent != null
                    ? `${device.gpu.utilizationPercent.toFixed(0)}%`
                    : "—"}
                </strong>
              </div>
              <div className="fd-row-between">
                <span className="fd-hw-label">
                  GPU{device.gpu.memoryUsedMb != null ? ` ${(device.gpu.memoryUsedMb / 1024).toFixed(1)}G` : ""}
                </span>
                <span className={`fd-hw-sub temp-${gpuTempSev}`}>
                  {device.gpu.temperatureC != null ? `${device.gpu.temperatureC.toFixed(0)}°C` : "—"}
                </span>
              </div>
              <div className="fd-bar">
                <div className="fd-bar-fill" style={{ width: `${gpuPct}%` }} />
              </div>
            </div>
          </div>
        )}

        {/* Compact Disks + Honest FPS status + Live Network + Gaming Sessions toggle */}
        <div className="fd-hw-footer">
          <div className="fd-hw-disks">
            <span
              className="fd-hw-pill"
              title="No PresentMon or frame-capture hook configured — FPS is not estimated"
            >
              <span>FPS</span>
              <strong>{device.fps != null ? `${Math.round(device.fps)}` : "N/A"}</strong>
            </span>
            <button
              type="button"
              className="fd-hw-pill fd-hw-pill-btn"
              onClick={() => {
                const next = !gamingSessionsOpen;
                setGamingSessionsOpen(next);
                if (next) {
                  void desktopBridge.listGamingSessions().then(setGamingSessions).catch(() => {});
                }
              }}
              title="View recorded gaming session telemetry"
            >
              <Gamepad2 size={9} />
              <span>Sessions</span>
            </button>
            {device.disks.slice(0, 2).map((d) => (
              <span key={d.mount} className="fd-hw-pill" title={`${d.mount} ${d.usedGb.toFixed(0)}/${d.totalGb.toFixed(0)} GB`}>
                <HardDrive size={9} className="fd-muted" />
                <span>{d.mount.replace(/\\$/, "")}</span>
                <strong>{d.percent.toFixed(0)}%</strong>
              </span>
            ))}
          </div>
          <div className="fd-row-gap" style={{ gap: 4, flexShrink: 0 }}>
            <button
              type="button"
              className={`fd-hw-pill fd-hw-pill-btn fd-nh-pill tone-${netTone}`}
              onClick={() => {
                setGamingSessionsOpen(false);
                setHealthDrawer((prev) => (prev === "network" ? "none" : "network"));
                void desktopBridge.getSystemHealthDiagnostics().then(setSysDiag).catch(() => {});
              }}
              title={`Network: ${netHealth?.stateLabel || "Checking"} · GW ${netHealth?.gatewayIp || "—"} · Loss ${netHealth ? `${netHealth.packetLossPct.toFixed(1)}%` : "—"} · Click for Incidents & Diagnostics`}
            >
              <span className={`fd-nh-dot tone-${netTone}`} aria-hidden="true" />
              <span>{netLabel}</span>
            </button>
            <span className="fd-hw-pill fd-net-pill" title="Live Download / Upload speed">
              <ArrowDown size={9} className="fd-ok" />
              <span>{formatNetSpeed(device.netRxKbps)}</span>
              <ArrowUp size={9} className="fd-accent" />
              <span>{formatNetSpeed(device.netTxKbps)}</span>
            </span>
            <span className="fd-hw-pill" title={device.battery.statusLabel}>
              {device.battery.present ? (
                <BatteryCharging size={9} className="fd-ok" />
              ) : (
                <Plug size={9} className="fd-muted" />
              )}
              <span>
                {device.battery.present && device.battery.percent != null
                  ? `${device.battery.percent}%`
                  : "AC"}
              </span>
            </span>
          </div>
        </div>
      </div>
    );
  }

  // ── RENDER: Native Windows Quick Controls (Replaces old AOI VPS tab!) ────
  if (activeTab === "controls" || activeTab === "aoi") {
    const vol = qc?.muted ? 0 : (qc?.volume ?? 50);
    const bright = qc?.brightness ?? 70;

    const applyVolume = (raw: number) => {
      const lvl = Math.max(0, Math.min(100, Math.round(raw)));
      setQc((p) => (p ? { ...p, volume: lvl, muted: lvl === 0 } : p));
      void desktopBridge.setSystemVolume(lvl);
    };

    const applyBrightness = (raw: number) => {
      if (!qc?.brightnessSupported) return;
      const lvl = Math.max(0, Math.min(100, Math.round(raw)));
      setQc((p) => (p ? { ...p, brightness: lvl } : p));
      void desktopBridge.setBrightness(lvl).catch(() => {});
    };

    const calcPctFromPointer = (el: HTMLElement, clientY: number) => {
      const rect = el.getBoundingClientRect();
      if (rect.height <= 0) return 0;
      return Math.max(0, Math.min(100, Math.round(((rect.bottom - clientY) / rect.height) * 100)));
    };

    const cyclePowerPlan = () => {
      const plans = qc?.powerPlans ?? [];
      if (plans.length > 1) {
        const curIdx = plans.findIndex((p) => p.guid === qc?.powerPlanGuid || p.active);
        const nextPlan = plans[(curIdx + 1 + plans.length) % plans.length];
        void desktopBridge
          .setWindowsPowerPlan(nextPlan.guid)
          .then((label) => {
            setQc((p) =>
              p
                ? {
                    ...p,
                    powerPlan: label,
                    powerPlanGuid: nextPlan.guid,
                    powerPlans: p.powerPlans.map((x) => ({ ...x, active: x.guid === nextPlan.guid })),
                  }
                : p,
            );
            soundManager.playEvent("ui.click", settings);
          })
          .catch(() => {});
        return;
      }
      const cur = (qc?.powerPlan || "Balanced").toLowerCase();
      const next = cur.includes("saver") ? "balanced" : cur.includes("balanced") ? "performance" : "saver";
      void desktopBridge
        .setWindowsPowerPlan(next)
        .then((label) => {
          setQc((p) => (p ? { ...p, powerPlan: label } : p));
          soundManager.playEvent("ui.click", settings);
        })
        .catch(() => {});
    };

    // Network tile: show whichever active connection the user actually uses (Wi-Fi OR Ethernet, else Offline)
    const usingWifi = Boolean(qc?.wifiConnected);
    const usingEthernet = !usingWifi && Boolean(qc?.ethernetConnected);
    const netActive = usingWifi || usingEthernet;
    const netTitle = usingWifi ? "Wi-Fi" : usingEthernet ? "Ethernet" : qc?.wifiAvailable ? "Wi-Fi" : "Network";
    const netSubtitle = !qc
      ? "…"
      : usingWifi
        ? qc.wifiSsid || "Connected"
        : usingEthernet
          ? qc.ethernetName || "Connected"
          : "Offline";
    const netUri = usingEthernet ? "ms-settings:network-ethernet" : "ms-settings:network-wifi";

    const planLower = (qc?.powerPlan || "").toLowerCase();
    const isHighPerf = planLower.includes("performance") || planLower.includes("ultimate");
    const isSaver = planLower.includes("saver") || planLower.includes("eco");
    const btConnected = Boolean(qc?.bluetoothDevices?.length);
    const btSubtitle = !qc
      ? "Checking…"
      : qc.bluetoothDevices?.length > 1
        ? `${qc.bluetoothDevices[0]} +${qc.bluetoothDevices.length - 1}`
        : qc.bluetoothDevices?.length === 1
          ? qc.bluetoothDevices[0]
          : qc.bluetoothAvailable
            ? qc.bluetoothEnabled
              ? "Ready"
              : "Off"
            : "None";

    return (
      <div className="fd-qc-layout-v2">
        {/* Left: Tactile vertical capsule faders with live numeric readouts & dynamic icons */}
        <div className="fd-qc-sliders-v2">
          <div
            role="slider"
            tabIndex={qc?.brightnessSupported ? 0 : -1}
            aria-label="Display brightness"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={qc?.brightnessSupported ? bright : 0}
            className={`fd-fader ${qc?.brightnessSupported ? "" : "disabled"}`}
            title={
              qc?.brightnessSupported
                ? `Display Brightness: ${bright}% (drag or scroll)`
                : "External display does not expose Windows WMI brightness"
            }
            onPointerDown={(e) => {
              if (!qc?.brightnessSupported) return;
              e.currentTarget.setPointerCapture(e.pointerId);
              e.currentTarget.classList.add("dragging");
              applyBrightness(calcPctFromPointer(e.currentTarget, e.clientY));
            }}
            onPointerMove={(e) => {
              if (!qc?.brightnessSupported || !e.currentTarget.hasPointerCapture(e.pointerId)) return;
              applyBrightness(calcPctFromPointer(e.currentTarget, e.clientY));
            }}
            onPointerUp={(e) => {
              e.currentTarget.classList.remove("dragging");
              if (e.currentTarget.hasPointerCapture(e.pointerId)) {
                e.currentTarget.releasePointerCapture(e.pointerId);
              }
            }}
            onWheel={(e) => {
              if (!qc?.brightnessSupported) return;
              e.preventDefault();
              e.stopPropagation();
              applyBrightness(bright + (e.deltaY < 0 ? 5 : -5));
            }}
          >
            <span className="fd-fader-val">{qc?.brightnessSupported ? `${bright}` : "—"}</span>
            <div
              className="fd-fader-fill warm"
              style={{ height: `${qc?.brightnessSupported ? bright : 0}%` }}
            />
            <span
              className="fd-fader-icon"
              style={{ transform: qc?.brightnessSupported ? `rotate(${Math.round(bright * 0.9)}deg)` : undefined }}
            >
              <Sun size={12} />
            </span>
          </div>

          <div
            role="slider"
            tabIndex={0}
            aria-label="Master volume"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={vol}
            className={`fd-fader ${qc?.muted || vol === 0 ? "muted" : ""}`}
            title={`Master Volume: ${qc?.muted ? "Muted" : `${vol}%`} (drag or scroll)`}
            onPointerDown={(e) => {
              if ((e.target as HTMLElement).closest("button")) return;
              e.currentTarget.setPointerCapture(e.pointerId);
              e.currentTarget.classList.add("dragging");
              applyVolume(calcPctFromPointer(e.currentTarget, e.clientY));
            }}
            onPointerMove={(e) => {
              if (!e.currentTarget.hasPointerCapture(e.pointerId)) return;
              applyVolume(calcPctFromPointer(e.currentTarget, e.clientY));
            }}
            onPointerUp={(e) => {
              e.currentTarget.classList.remove("dragging");
              if (e.currentTarget.hasPointerCapture(e.pointerId)) {
                e.currentTarget.releasePointerCapture(e.pointerId);
              }
            }}
            onWheel={(e) => {
              e.preventDefault();
              e.stopPropagation();
              applyVolume(vol + (e.deltaY < 0 ? 4 : -4));
            }}
          >
            <span className="fd-fader-val">{qc?.muted ? "M" : `${vol}`}</span>
            <div className="fd-fader-fill cool" style={{ height: `${qc?.muted ? 0 : vol}%` }} />
            <button
              type="button"
              className="fd-fader-icon-btn"
              onClick={(e) => {
                e.stopPropagation();
                void desktopBridge.toggleSystemMute().then((muted) => {
                  setQc((p) => (p ? { ...p, muted } : p));
                  soundManager.playEvent("ui.click", settings);
                });
              }}
              title={qc?.muted ? "Unmute" : "Mute"}
              aria-label={qc?.muted ? "Unmute volume" : "Mute volume"}
            >
              {qc?.muted || vol === 0 ? <VolumeX size={12} /> : <Volume2 size={12} />}
            </button>
          </div>
        </div>

        {/* Right: Open-canvas Control Modules (circular icon badges, live dots, hover affordances) */}
        <div className="fd-qc-main-v2">
          <div className="fd-qc-grid-v2">
            <button
              type="button"
              className={`fd-qc-mod net ${netActive ? "on" : ""}`}
              onClick={() => void desktopBridge.openWindowsSettings(netUri)}
              title={`${netTitle}: ${netSubtitle} · Click for Network Settings`}
            >
              <span className="fd-qc-badge">
                {usingWifi ? <Wifi size={12} /> : usingEthernet ? <Cable size={12} /> : <WifiOff size={12} />}
                {netActive && <i className="fd-qc-live-dot" aria-hidden="true" />}
              </span>
              <span className="fd-qc-mod-copy">
                <strong>{netTitle}</strong>
                <span className="fd-truncate">{netSubtitle}</span>
              </span>
            </button>

            <button
              type="button"
              className={`fd-qc-mod bt ${qc?.bluetoothEnabled ? "on" : ""}`}
              onClick={() => void desktopBridge.openWindowsSettings("ms-settings:bluetooth")}
              title={
                btConnected
                  ? `Connected: ${qc!.bluetoothDevices.join(", ")} · Click for Bluetooth Settings`
                  : "Open Windows Bluetooth Settings"
              }
            >
              <span className="fd-qc-badge">
                <Bluetooth size={12} />
                {btConnected && <i className="fd-qc-live-dot" aria-hidden="true" />}
              </span>
              <span className="fd-qc-mod-copy">
                <strong>Bluetooth</strong>
                <span className="fd-truncate">{btSubtitle}</span>
              </span>
            </button>

            <button
              type="button"
              className={`fd-qc-mod pwr ${isHighPerf ? "perf" : isSaver ? "saver" : "bal"}`}
              onClick={cyclePowerPlan}
              title={`Power Plan: ${qc?.powerPlan || "Balanced"} · Click to cycle plans`}
            >
              <span className="fd-qc-badge" key={qc?.powerPlan || "bal"}>
                {isHighPerf ? <Gauge size={12} /> : isSaver ? <Leaf size={12} /> : <Zap size={12} />}
              </span>
              <span className="fd-qc-mod-copy">
                <strong className="fd-truncate">{qc?.powerPlan || "Balanced"}</strong>
                <span>{qc?.batteryPresent && qc.batteryPercent != null ? `${qc.batteryPercent}% · Switch` : "AC · Cycle"}</span>
              </span>
            </button>

            <button
              type="button"
              className="fd-qc-mod friday"
              onClick={onOpenChat}
              title="Open Friday AOI Intelligence (Alt+Space)"
            >
              <span className="fd-qc-badge">
                <Sparkles size={12} className="fd-qc-sparkle" />
              </span>
              <span className="fd-qc-mod-copy">
                <strong>Ask Friday</strong>
                <span>Alt+Space</span>
              </span>
            </button>
          </div>

          {/* Sleek inline quick-action bar */}
          <div className="fd-qc-actions-row">
            <button
              type="button"
              className="fd-qc-mini-btn"
              onClick={() => void desktopBridge.openWindowsSettings("ms-settings:sound")}
              title="Open Sound Settings"
            >
              <Volume2 size={10} />
              <span>Sound</span>
            </button>
            <button
              type="button"
              className="fd-qc-mini-btn"
              onClick={() => void desktopBridge.localTakeScreenshot().catch(() => {})}
              title="Capture screenshot"
            >
              <Camera size={10} />
              <span>Snap</span>
            </button>
            <button
              type="button"
              className="fd-qc-mini-btn"
              onClick={() => void desktopBridge.localLockPc().catch(() => {})}
              title="Lock PC"
            >
              <Lock size={10} />
              <span>Lock</span>
            </button>
          </div>
        </div>
      </div>
    );
  }

  // ── RENDER: Glance-Inspired Unified Alerts Center ────────────────────────
  if (activeTab === "notifications") {
    return (
      <GlanceAlertsView
        notifList={notifList}
        notifAppIcons={notifAppIcons}
        brokenNotifImg={brokenNotifImg}
        onMarkBrokenImg={(src) =>
          setBrokenNotifImg((prev) => (prev[src] ? prev : { ...prev, [src]: true }))
        }
        settings={settings}
        onNavigateTab={onNavigateTab}
      />
    );
  }

  // ── RENDER: Focus Pomodoro (uses Settings focus/short/long durations) ────
  if (activeTab === "focus") {
    const totalSec = focusPresetMin * 60;
    const pct = totalSec > 0 ? Math.round(((totalSec - focusSec) / totalSec) * 100) : 0;
    const mm = String(Math.floor(focusSec / 60)).padStart(2, "0");
    const ss = String(focusSec % 60).padStart(2, "0");
    const presets: Array<{ id: "focus" | "short" | "long"; label: string; min: number }> = [
      { id: "focus", label: `Focus ${settings.pomodoroFocusMin || 25}m`, min: settings.pomodoroFocusMin || 25 },
      { id: "short", label: `Short ${settings.pomodoroShortBreakMin || 5}m`, min: settings.pomodoroShortBreakMin || 5 },
      { id: "long", label: `Long ${settings.pomodoroLongBreakMin || 15}m`, min: settings.pomodoroLongBreakMin || 15 },
    ];
    return (
      <div className="fd-panel-stack fd-center">
        <div className="fd-row-gap">
          {presets.map((p) => (
            <button
              key={p.id}
              type="button"
              className={`fd-chip ${focusMode === p.id ? "active" : ""}`}
              onClick={() => {
                setFocusRunning(false);
                setFocusMode(p.id);
                setFocusSec(p.min * 60);
              }}
            >
              {p.label}
            </button>
          ))}
        </div>
        <div className="fd-timer-readout">
          {mm}:{ss}
        </div>
        <div className="fd-bar" style={{ width: "65%" }}>
          <div className="fd-bar-fill" style={{ width: `${pct}%` }} />
        </div>
        <div className="fd-btn-row">
          <button
            type="button"
            className="fd-primary-btn"
            onClick={() => {
              const nextRun = !focusRunning;
              if (nextRun) {
                soundManager.playEvent("focus.start", settings);
                window.dispatchEvent(
                  new CustomEvent("friday-mascot-event", { detail: { eventId: "activity.focus_start" } }),
                );
              }
              setFocusRunning(nextRun);
              onExpressionChange(focusRunning ? "neutral" : "listening");
            }}
          >
            {focusRunning ? <Pause size={12} /> : <Play size={12} />} {focusRunning ? "Pause" : "Start"}
          </button>
          <button
            type="button"
            className="fd-ghost-btn"
            onClick={() => {
              setFocusRunning(false);
              setFocusSec(focusPresetMin * 60);
            }}
          >
            Reset
          </button>
        </div>
      </div>
    );
  }

  // ── RENDER: Water (Living Liquid-Fill Vessel + Persisted Daily Ledger) ───
  if (activeTab === "water") {
    return (
      <WaterTrackerWidget
        ledger={waterLedger}
        settings={settings}
        waterPulse={waterPulse}
        waterCelebrating={waterCelebrating}
        onAdd={addWater}
        onRemove={removeWater}
        onUndo={undoWater}
        onReset={resetWater}
        onUpdateSettings={onUpdateSettings}
      />
    );
  }

  // ── RENDER: Prayer (Solar & Lunar Horizon Arc) ───────────────────────────
  if (activeTab === "prayer") {
    return <PrayerArcWidget now={nowTick} settings={settings} />;
  }

  // ── RENDER: Glance-Inspired Visual Shelf Grid + AOI Beam Send ───────────
  return (
    <GlanceShelfView
      settings={settings}
      clipboardItems={clipboardItems}
      setClipboardItems={updateClipboardAndCache}
      copiedId={copiedId}
      beamingClipId={beamingClipId}
      onCopyHistory={handleCopyHistory}
      onBeamClipboardFile={(entry) => void handleBeamClipboardFile(entry)}
      sentBeam={sentBeam}
      beamSendState={beamSendState}
      beamDragOver={beamDragOver}
      setBeamDragOver={setBeamDragOver}
      onDropFiles={(e) => void handleDropFiles(e)}
      onPickBeamFiles={(files) => void handlePickBeamFiles(files)}
      onClearBeam={() => {
        setSentBeam([]);
        setBeamSendState("idle");
      }}
    />
  );
}
