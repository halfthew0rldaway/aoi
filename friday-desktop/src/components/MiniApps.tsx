import * as React from "react";
import {
  Activity,
  AppWindow,
  Bell,
  Check,
  CloudSun,
  Compass,
  Droplets,
  FolderOpen,
  Laptop,
  Pause,
  Play,
  SlidersHorizontal,
  Timer,
} from "lucide-react";
import { desktopBridge } from "../lib/bridge";
import { notchDataCache, NOTCH_CACHE_POLICIES, runAfterSettle } from "../lib/notchDataCache";
import {
  dispatchFridayNotification,
  notificationHistory,
  type StoredNotification,
} from "../lib/notificationBus";
import { resolveSourceAppIcons } from "../lib/sourceAppIcon";
import type { ParsedWeatherBrief } from "../lib/weatherFormat";
import {
  normalizeWeatherLocations,
  resolveActiveWeatherLocation,
  safeWeatherQueryLabel,
  weatherCacheKeyForLocation,
} from "../lib/weatherLocations";
import { fetchWeatherForSavedLocation } from "../lib/weatherService";
import { playFridaySfx, soundManager } from "../lib/sfx";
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
import { ControlsPanel } from "./ControlsPanel";
import { DeviceMonitorPanel } from "./DeviceMonitorPanel";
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

  // ── 3. Weather (Multi-Location Single Source of Truth + Coordinate SWR) ───
  const weatherLocations = React.useMemo(
    () => normalizeWeatherLocations(settings.weatherLocations),
    [settings.weatherLocations],
  );
  const rememberLastWeather = settings.weatherRememberLastSelection !== false;
  const [sessionWeatherLocId, setSessionWeatherLocId] = React.useState<string | null>(null);

  // When Weather tab closes and "Remember last" is OFF, reset session override back to Primary default
  React.useEffect(() => {
    if (activeTab !== "weather" && !rememberLastWeather && sessionWeatherLocId !== null) {
      setSessionWeatherLocId(null);
    }
  }, [activeTab, rememberLastWeather, sessionWeatherLocId]);

  const activeWeatherLocation = React.useMemo(
    () => resolveActiveWeatherLocation(settings, sessionWeatherLocId),
    [settings, sessionWeatherLocId],
  );

  const weatherCacheKey = React.useMemo(
    () => weatherCacheKeyForLocation(activeWeatherLocation),
    [activeWeatherLocation],
  );

  const [weatherData, setWeatherData] = React.useState<ParsedWeatherBrief | null>(() => {
    const c = notchDataCache.get<ParsedWeatherBrief>(weatherCacheKey);
    return c && (!c.locationId || c.locationId === activeWeatherLocation.id) ? c : null;
  });
  const [weatherLoading, setWeatherLoading] = React.useState(false);
  const [weatherError, setWeatherError] = React.useState<string | null>(null);
  const weatherReqSeqRef = React.useRef(0);

  // Immediately hydrate cached data for the newly selected location or clear to prevent stale location bleed!
  React.useEffect(() => {
    const cached = notchDataCache.get<ParsedWeatherBrief>(weatherCacheKey);
    if (cached && (!cached.locationId || cached.locationId === activeWeatherLocation.id)) {
      setWeatherData(cached);
    } else {
      setWeatherData(null);
    }
    setWeatherError(null);
    return notchDataCache.subscribe(weatherCacheKey, (entry) => {
      const val = entry?.value as ParsedWeatherBrief | undefined;
      if (val && (!val.locationId || val.locationId === activeWeatherLocation.id)) {
        setWeatherData(entry?.stale && entry?.error ? { ...val, stale: true } : val);
      }
    });
  }, [weatherCacheKey, activeWeatherLocation.id]);

  const cachedTempsById = React.useMemo(() => {
    const map: Record<string, number> = {};
    for (const loc of weatherLocations) {
      const entry = notchDataCache.get<ParsedWeatherBrief>(weatherCacheKeyForLocation(loc));
      if (entry && entry.temp !== undefined) {
        map[loc.id] = entry.temp;
      }
    }
    if (weatherData && weatherData.temp !== undefined && weatherData.locationId) {
      map[weatherData.locationId] = weatherData.temp;
    }
    return map;
  }, [weatherLocations, weatherData]);

  const fetchWeather = React.useCallback(
    (force = false) => {
      const locSnap = activeWeatherLocation;
      const cacheKey = weatherCacheKey;
      const reqSeq = ++weatherReqSeqRef.current;
      setWeatherLoading(true);
      setWeatherError(null);
      void notchDataCache
        .fetch(
          cacheKey,
          () =>
            fetchWeatherForSavedLocation(locSnap, {
              aoiBaseUrl: settings.aoiBaseUrl,
              force,
            }),
          {
            ...NOTCH_CACHE_POLICIES.weather,
            scope: locSnap.id,
            force,
            validate: (w) => Boolean(w && (w.temp !== undefined || w.hourly.length > 0 || w.daily.length > 0)),
          },
        )
        .then(({ value, stale, error }) => {
          if (reqSeq !== weatherReqSeqRef.current) return;
          setWeatherLoading(false);
          if (value) {
            setWeatherData(stale && error ? { ...value, stale: true } : value);
            setWeatherError(error ? String(error) : null);
          } else if (error) {
            setWeatherError(String(error));
            setWeatherData(null);
          }
        });
    },
    [activeWeatherLocation, weatherCacheKey, settings.aoiBaseUrl],
  );

  React.useEffect(() => {
    if (activeTab !== "weather") return;
    return runAfterSettle(() => fetchWeather(false), 180);
  }, [activeTab, fetchWeather]);

  const handleSelectWeatherLocation = React.useCallback(
    (locationId: string) => {
      const target = weatherLocations.find((l) => l.id === locationId);
      if (!target) return;
      setSessionWeatherLocId(target.id);
      if (rememberLastWeather) {
        onUpdateSettings({
          ...settings,
          weatherLocations,
          weatherSelectedLocationId: target.id,
          weatherLocation: safeWeatherQueryLabel(target),
        });
      }
    },
    [weatherLocations, rememberLastWeather, onUpdateSettings, settings],
  );

  const handleSaveWeatherLocations = React.useCallback(
    (nextLocations: import("../types").SavedWeatherLocation[], selectId?: string) => {
      const normalized = normalizeWeatherLocations(nextLocations);
      const primary = normalized.find((l) => l.isPrimary) ?? normalized[0];
      const nextSelectedId =
        selectId && normalized.some((l) => l.id === selectId)
          ? selectId
          : sessionWeatherLocId && normalized.some((l) => l.id === sessionWeatherLocId)
            ? sessionWeatherLocId
            : primary.id;
      const nextActive = normalized.find((l) => l.id === nextSelectedId) ?? primary;
      setSessionWeatherLocId(nextSelectedId);
      onUpdateSettings({
        ...settings,
        weatherLocations: normalized,
        weatherSelectedLocationId: rememberLastWeather ? nextSelectedId : "",
        weatherLocation: safeWeatherQueryLabel(nextActive),
      });
    },
    [onUpdateSettings, settings, sessionWeatherLocId, rememberLastWeather],
  );

  const handleToggleRememberLastWeather = React.useCallback(
    (remember: boolean) => {
      onUpdateSettings({
        ...settings,
        weatherLocations,
        weatherRememberLastSelection: remember,
        weatherSelectedLocationId: remember ? activeWeatherLocation.id : "",
      });
    },
    [onUpdateSettings, settings, weatherLocations, activeWeatherLocation.id],
  );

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

  // ── RENDER: Personalized Multi-Location Weather Dashboard ────────────────
  if (activeTab === "weather") {
    return (
      <GlanceWeatherCard
        data={weatherData}
        locations={weatherLocations}
        activeLocation={activeWeatherLocation}
        rememberLastSelection={rememberLastWeather}
        cachedTempsById={cachedTempsById}
        loading={weatherLoading}
        errorText={weatherError}
        aoiBaseUrl={settings.aoiBaseUrl}
        reducedMotion={Boolean(settings.reducedMotion)}
        onRefresh={() => fetchWeather(true)}
        onSelectLocation={handleSelectWeatherLocation}
        onSaveLocations={handleSaveWeatherLocations}
        onToggleRememberLast={handleToggleRememberLastWeather}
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

  // ── RENDER: This PC (Real-Time Hardware Monitoring Dashboard) ────────────
  if (activeTab === "device") {
    return (
      <DeviceMonitorPanel
        device={device}
        deviceErr={deviceErr}
        netHealth={netHealth}
        setNetHealth={setNetHealth}
        sysDiag={sysDiag}
        setSysDiag={setSysDiag}
        healthDrawer={healthDrawer}
        setHealthDrawer={setHealthDrawer}
        gamingSessionsOpen={gamingSessionsOpen}
        setGamingSessionsOpen={setGamingSessionsOpen}
        gamingSessions={gamingSessions}
        setGamingSessions={setGamingSessions}
        probingNet={probingNet}
        setProbingNet={setProbingNet}
      />
    );
  }

  // ── RENDER: Native Windows System Control Center ─────────────────────────
  if (activeTab === "controls" || activeTab === "aoi") {
    return (
      <ControlsPanel
        qc={qc}
        setQc={setQc}
        settings={settings}
        onOpenChat={onOpenChat}
      />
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
