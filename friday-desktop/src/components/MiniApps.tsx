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
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Clipboard,
  CloudSun,
  Code2,
  Compass,
  Copy,
  Cpu,
  Disc3,
  Droplets,
  File as FileIcon,
  FolderOpen,
  Gamepad2,
  Gauge,
  HardDrive,
  Laptop,
  Leaf,
  Link2,
  Lock,
  MemoryStick,
  Monitor,
  Moon,
  Pause,
  Pin,
  Play,
  Plug,
  Plus,
  Search,
  SlidersHorizontal,
  Sparkles,
  Star,
  Sun,
  Timer,
  Trash2,
  Upload,
  Volume2,
  VolumeX,
  Wifi,
  WifiOff,
  X,
  Zap,
} from "lucide-react";
import { desktopBridge } from "../lib/bridge";
import {
  dispatchFridayNotification,
  notificationHistory,
  type StoredNotification,
} from "../lib/notificationBus";
import { resolveSourceAppIcons } from "../lib/sourceAppIcon";
import { playFridaySfx, soundManager } from "../lib/sfx";
import { formatMhz, formatSessionDuration, getTempSeverity } from "../lib/gamingProfiles";
import { computeNextPrayerCountdown } from "../lib/celestial";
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
  ClipboardCategory,
  ClipboardEntry,
  DesktopSettings,
  FridayExpression,
  GamingSessionSummary,
  LocalDeviceMetrics,
  MiniAppId,
  QuickControlsState,
} from "../types";
import { ActivityView } from "./ActivityView";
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
  { id: "weather", label: "Widgets", icon: CloudSun },
  { id: "todo", label: "TodoList", icon: Check },
  { id: "notifications", label: "Alerts", icon: Bell },
  { id: "device", label: "This PC", icon: Laptop },
  { id: "focus", label: "Focus", icon: Timer },
  { id: "water", label: "Water", icon: Droplets },
  { id: "prayer", label: "Prayer", icon: Compass },
  { id: "shelf", label: "Shelf", icon: FolderOpen },
];

function getWeekDays(
  now: Date,
  weekStartsOn: "monday" | "sunday" = "monday",
): Array<{ letter: string; day: number; isToday: boolean }> {
  const isSun = weekStartsOn === "sunday";
  const letters = isSun ? ["S", "M", "T", "W", "T", "F", "S"] : ["M", "T", "W", "T", "F", "S", "S"];
  const dow = isSun ? now.getDay() : (now.getDay() + 6) % 7;
  const start = new Date(now);
  start.setDate(now.getDate() - dow);
  return letters.map((letter, i) => {
    const d = new Date(start);
    d.setDate(start.getDate() + i);
    return { letter, day: d.getDate(), isToday: i === dow };
  });
}

function getMonthGrid(
  now: Date,
  weekStartsOn: "monday" | "sunday" = "monday",
): { label: string; cells: Array<{ day: number; inMonth: boolean; isToday: boolean }> } {
  const year = now.getFullYear();
  const month = now.getMonth();
  const first = new Date(year, month, 1);
  const startOffset = weekStartsOn === "sunday" ? first.getDay() : (first.getDay() + 6) % 7;
  const daysInMonth = new Date(year, month + 1, 0).getDate();
  const cells: Array<{ day: number; inMonth: boolean; isToday: boolean }> = [];
  for (let i = 0; i < startOffset; i += 1) {
    cells.push({ day: 0, inMonth: false, isToday: false });
  }
  for (let d = 1; d <= daysInMonth; d += 1) {
    cells.push({ day: d, inMonth: true, isToday: d === now.getDate() });
  }
  const label = now.toLocaleDateString("en-US", { month: "short", year: "numeric" });
  return { label, cells };
}

function formatNetSpeed(kbps: number): string {
  if (!Number.isFinite(kbps) || kbps < 0.5) return "0K";
  if (kbps >= 1024) return `${(kbps / 1024).toFixed(1)}M`;
  return `${Math.round(kbps)}K`;
}

function formatShortDueDate(iso?: string): string {
  if (!iso) return "";
  const m = iso.match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (!m) return iso.slice(0, 6);
  const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  return d.toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

// Module-level UI caches so collapsing/re-expanding the Island renders Controls, This PC & Weather with 0ms flicker
let cachedQcState: QuickControlsState | null = null;
let cachedDeviceState: LocalDeviceMetrics | null = null;
let cachedWeatherState: {
  temp?: number;
  rainProb?: number;
  summary?: string;
  loc?: string;
  err?: string;
} | null = null;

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
  const [qc, setQc] = React.useState<QuickControlsState | null>(() => cachedQcState);
  const [notifList, setNotifList] = React.useState<StoredNotification[]>(() => notificationHistory.list());
  const [notifAppIcons, setNotifAppIcons] = React.useState<Record<string, string>>({});
  const [brokenNotifImg, setBrokenNotifImg] = React.useState<Record<string, boolean>>({});

  React.useEffect(() => {
    return notificationHistory.subscribe(() => {
      setNotifList(notificationHistory.list());
    });
  }, []);

  // Resolve real Windows app logos for notification senders (best-effort; falls back to default icon)
  React.useEffect(() => {
    if (activeTab !== "notifications" || notifList.length === 0) return;
    const sources = notifList
      .map((n) => (n.sourceApp || "").trim())
      .filter((s) => s.length > 0 && !notifAppIcons[s.toLowerCase()]);
    if (sources.length === 0) return;
    let alive = true;
    void resolveSourceAppIcons(sources).then((found) => {
      if (!alive || Object.keys(found).length === 0) return;
      setNotifAppIcons((prev) => ({ ...prev, ...found }));
    });
    return () => {
      alive = false;
    };
  }, [activeTab, notifList, notifAppIcons]);

  React.useEffect(() => {
    if (activeTab !== "controls" && activeTab !== "aoi") return;
    let alive = true;
    const load = () => {
      desktopBridge
        .getQuickControls()
        .then((s) => {
          cachedQcState = s;
          if (alive) setQc(s);
        })
        .catch(() => {});
    };
    load();
    const warmSync = window.setTimeout(load, 1500);
    let unlistenVol = () => {};
    void desktopBridge
      .listen<{ level: number; muted: boolean }>("hud-volume", (v) => {
        setQc((prev) => (prev ? { ...prev, volume: v.level, muted: v.muted } : prev));
      })
      .then((fn) => {
        unlistenVol = fn;
      });
    return () => {
      alive = false;
      window.clearTimeout(warmSync);
      unlistenVol();
    };
  }, [activeTab]);
  const [newTodoDate, setNewTodoDate] = React.useState<string>(() => {
    const now = new Date();
    return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
  });

  // ── 1. Local PC Hardware Monitor & Gaming Intelligence ──────────────────
  const [device, setDevice] = React.useState<LocalDeviceMetrics | null>(() => cachedDeviceState);
  const [deviceErr, setDeviceErr] = React.useState<string | null>(null);
  const [gamingSessionsOpen, setGamingSessionsOpen] = React.useState(false);
  const [gamingSessions, setGamingSessions] = React.useState<GamingSessionSummary[]>([]);
  React.useEffect(() => {
    const needsDevice =
      activeTab === "device" ||
      (activeTab === "weather" && (settings.widgetLeft === "battery" || settings.widgetRight === "battery"));
    if (!needsDevice) return;
    let alive = true;
    const poll = () => {
      desktopBridge
        .getLocalDeviceMetrics()
        .then((d) => {
          cachedDeviceState = d;
          if (alive) {
            setDevice(d);
            setDeviceErr(null);
          }
        })
        .catch((e) => alive && setDeviceErr(String(e)));
    };
    poll();
    const id = window.setInterval(poll, 2500);
    return () => {
      alive = false;
      window.clearInterval(id);
    };
  }, [activeTab, settings.widgetLeft, settings.widgetRight]);

  // ── 3. Weather + Widgets Overview ────────────────────────────────────────
  const [weatherData, setWeatherData] = React.useState<{
    temp?: number;
    rainProb?: number;
    summary?: string;
    loc?: string;
    err?: string;
  } | null>(() => cachedWeatherState);

  const fetchWeather = React.useCallback(() => {
    desktopBridge
      .aoiGet<Record<string, unknown>>(
        `/api/weather/inspect?location=${encodeURIComponent(settings.weatherLocation)}`,
      )
      .then((res) => {
        const cur = (res?.current && typeof res.current === "object" ? res.current : {}) as Record<string, unknown>;
        const loc = (res?.location && typeof res.location === "object" ? res.location : {}) as Record<string, unknown>;
        const rawTemp = cur.temperature_c ?? cur.temp_c ?? cur.temperature ?? res?.temperature_c ?? res?.temp_c;
        const parsedTemp = typeof rawTemp === "number" ? rawTemp : typeof rawTemp === "string" ? Number(rawTemp) : NaN;
        const nextWeather = {
          temp: Number.isFinite(parsedTemp) ? parsedTemp : undefined,
          rainProb: typeof cur.precipitation_probability === "number" ? cur.precipitation_probability : undefined,
          summary: String(cur.condition || cur.weather_label || cur.summary || "Clear"),
          loc: String(loc.name || settings.weatherLocation),
        };
        cachedWeatherState = nextWeather;
        setWeatherData(nextWeather);
      })
      .catch(() => {
        const fallback = { loc: settings.weatherLocation, summary: "Offline" };
        cachedWeatherState = fallback;
        setWeatherData(fallback);
      });
  }, [settings.weatherLocation]);

  React.useEffect(() => {
    if (activeTab === "weather") fetchWeather();
  }, [activeTab, fetchWeather]);

  // ── 4. TodoList ↔ AOI PocketDock Live Sync ───────────────────────────────
  const [todos, setTodos] = React.useState<LocalTodo[]>(() => {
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

  const syncPocketDockFromAoi = React.useCallback(() => {
    setTodoSynced("syncing");
    desktopBridge
      .aoiGet<Record<string, unknown>>("/api/pocketdock/tasks")
      .then((res) => {
        const list = Array.isArray(res?.tasks) ? res.tasks : [];
        const mapped: LocalTodo[] = list.map((item, idx) => {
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
        setTodos(mapped);
        setTodoSynced("synced");
        try {
          localStorage.setItem("friday.desktop.todos.v2", JSON.stringify(mapped));
        } catch {}
      })
      .catch(() => setTodoSynced("local"));
  }, []);

  React.useEffect(() => {
    if (activeTab === "todo" || activeTab === "weather") {
      syncPocketDockFromAoi();
    }
  }, [activeTab, syncPocketDockFromAoi]);

  React.useEffect(() => {
    const onTasksUpdated = () => syncPocketDockFromAoi();
    window.addEventListener("friday-tasks-updated", onTasksUpdated);
    return () => window.removeEventListener("friday-tasks-updated", onTasksUpdated);
  }, [syncPocketDockFromAoi]);

  const saveTodos = (next: LocalTodo[]) => {
    setTodos(next);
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
      .then(() => setTodoSynced("synced"))
      .catch(() => setTodoSynced("local"));
  };

  // Canonical reminder firing is handled centrally by IslandSurface via ReminderService SSE + poll
  // (removing legacy UTC-substring local timer that caused timezone-shifted duplicate alerts).

  // ── 4b. AOI Calendar Events Live Sync (/api/ops/calendar/events) ─────────
  const [calEvents, setCalEvents] = React.useState<AoiCalendarEvent[]>([]);
  const syncCalendarFromAoi = React.useCallback(() => {
    desktopBridge
      .aoiGet<Record<string, unknown>>("/api/ops/calendar/events")
      .then((res) => {
        const rawList = Array.isArray(res?.events) ? res.events : [];
        const parsed: AoiCalendarEvent[] = rawList.map((ev, idx) => {
          const o = (ev && typeof ev === "object" ? ev : {}) as Record<string, unknown>;
          const start = String(o.start_iso || o.start || o.date || o.due_date || "");
          return {
            id: String(o.id ?? `cal-${idx}`),
            title: String(o.title ?? o.summary ?? "Event"),
            dateStr: start.slice(0, 10),
            timeStr: start.length >= 16 ? start.slice(11, 16) : "",
          };
        });
        setCalEvents(parsed);
      })
      .catch(() => {});
  }, []);

  React.useEffect(() => {
    if (activeTab !== "weather" && activeTab !== "todo" && activeTab !== "calendar") return;
    syncCalendarFromAoi();
  }, [activeTab, syncCalendarFromAoi]);

  React.useEffect(() => {
    const onRemUpdated = () => syncCalendarFromAoi();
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

  // ── 8. Shelf: AOI Beam SEND / DROP ONLY (never pulls items from website) ─
  const [sentBeam, setSentBeam] = React.useState<ShelfItem[]>([]);
  const [beamSendState, setBeamSendState] = React.useState<"idle" | "uploading" | "sent" | "error">("idle");

  React.useEffect(() => {
    const onBeamSent = (ev: Event) => {
      const names = (ev as CustomEvent<{ names?: string[] }>).detail?.names ?? [];
      if (names.length === 0) return;
      const nowStr = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
      setSentBeam((prev) => [
        ...names.map((name, idx) => ({
          id: `sent-${Date.now()}-${idx}`,
          name,
          sizeKb: 0,
          addedAt: nowStr,
          syncedBeam: true,
        })),
        ...prev,
      ].slice(0, 6));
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

  // ── 9. Smart Clipboard (Local-only, categorized, pinned/fav, privacy-guarded) ──
  const [clipboardItems, setClipboardItems] = React.useState<ClipboardEntry[]>([]);
  const [clipQuery, setClipQuery] = React.useState("");
  const [clipFilter, setClipFilter] = React.useState<"all" | "pinned" | ClipboardCategory>("all");
  const [copiedId, setCopiedId] = React.useState<string | null>(null);
  const [beamingClipId, setBeamingClipId] = React.useState<string | null>(null);
  const [beamDragOver, setBeamDragOver] = React.useState(false);
  const beamFileInputRef = React.useRef<HTMLInputElement | null>(null);

  React.useEffect(() => {
    if (activeTab !== "shelf") return;
    let unlisten = () => {};
    void desktopBridge.getClipboardHistory().then(setClipboardItems).catch(() => {});
    void desktopBridge.listen<ClipboardEntry[]>("clipboard-updated", setClipboardItems).then((fn) => {
      unlisten = fn;
    });
    return () => unlisten();
  }, [activeTab]);

  const handleCopyHistory = (id: string) => {
    void desktopBridge.copyClipboardItem(id).then((updated) => {
      setClipboardItems(updated);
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

  // ── RENDER: Dynamic Widgets (Driven by Settings Left & Right choices!) ───
  if (activeTab === "weather" || activeTab === "calendar") {
    const week = getWeekDays(today, settings.weekStartsOn);
    const shortDate = today.toLocaleDateString("en-US", { month: "short", day: "numeric" });
    const weekday = today.toLocaleDateString("en-US", { weekday: "long" });
    const pendingCount = todos.filter((t) => !t.done).length;
    const nextPrayer = computeNextPrayerCountdown(nowTick, settings.prayerShiftMin || 0, settings.prayerCity);
    const waterPct = Math.min(100, Math.round((waterMl / Math.max(250, settings.waterGoalMl)) * 100));

    const renderWidgetCard = (kind: string, key: string) => {
      if (kind === "weather") {
        const cond = (weatherData?.summary || "clear").toLowerCase();
        const isThunder = cond.includes("thunder") || cond.includes("storm");
        const isHeavyRain = cond.includes("heavy rain") || cond.includes("downpour");
        const isRain = isThunder || isHeavyRain || cond.includes("rain") || cond.includes("drizzle") || cond.includes("shower");
        const isSnow = cond.includes("snow") || cond.includes("sleet");
        const isPartly = cond.includes("partly");
        const isCloudy = cond.includes("cloud") || cond.includes("overcast") || cond.includes("fog") || cond.includes("mist");
        const isNight = today.getHours() >= 18 || today.getHours() < 6;
        const fxType = isThunder
          ? "thunder"
          : isHeavyRain
            ? "heavy-rain"
            : isRain
              ? "rain"
              : isSnow
                ? "snow"
                : isPartly
                  ? isNight
                    ? "night-cloudy"
                    : "partly-cloudy"
                  : isCloudy
                    ? isNight
                      ? "night-cloudy"
                      : "cloudy"
                    : isNight
                      ? "night"
                      : "sunny";

        return (
          <div key={key} className={`fd-solid-card fd-weather-card fx-${fxType}`}>
            {/* Condition-driven atmospheric animation strictly clipped inside this card square */}
            {!settings.reducedMotion && (
              <div className="fd-wx-fx" aria-hidden="true">
                {(fxType === "rain" || fxType === "heavy-rain" || fxType === "thunder") && (
                  <>
                    <span className="fd-wx-drop d1" />
                    <span className="fd-wx-drop d2" />
                    <span className="fd-wx-drop d3" />
                    <span className="fd-wx-drop d4" />
                    <span className="fd-wx-drop d5" />
                    <span className="fd-wx-drop d6" />
                    {fxType === "thunder" && <span className="fd-wx-flash" />}
                  </>
                )}
                {(fxType === "sunny" || fxType === "partly-cloudy") && <span className="fd-wx-sun-ring" />}
                {(fxType === "night" || fxType === "night-cloudy") && (
                  <>
                    <span className="fd-wx-star s1" />
                    <span className="fd-wx-star s2" />
                    <span className="fd-wx-star s3" />
                    <span className="fd-wx-star s4" />
                  </>
                )}
                {(fxType === "cloudy" || fxType === "partly-cloudy" || fxType === "night-cloudy") && (
                  <>
                    <span className="fd-wx-cloud c1" />
                    <span className="fd-wx-cloud c2" />
                  </>
                )}
                {fxType === "snow" && (
                  <>
                    <span className="fd-wx-snow sf1" />
                    <span className="fd-wx-snow sf2" />
                    <span className="fd-wx-snow sf3" />
                    <span className="fd-wx-snow sf4" />
                  </>
                )}
              </div>
            )}
            <div className="fd-row-between" style={{ position: "relative", zIndex: 1 }}>
              <div>
                <div className="fd-card-big-date">{shortDate}</div>
                <div className="fd-muted">{weatherData?.loc || settings.weatherLocation}</div>
              </div>
              {isNight && !isRain ? (
                <Moon size={20} className="fd-accent" />
              ) : (
                <CloudSun size={22} className={isRain ? "fd-accent" : "fd-warn"} />
              )}
            </div>
            <div className="fd-row-between" style={{ marginTop: "auto", position: "relative", zIndex: 1 }}>
              <div>
                <div style={{ fontWeight: 600 }}>{weekday}</div>
                <div className="fd-muted">{weatherData?.summary || "Loading…"}</div>
              </div>
              <div className="fd-card-temp">
                {weatherData?.temp != null ? `${Math.round(weatherData.temp)}°` : "—"}
              </div>
            </div>
          </div>
        );
      }
      if (kind === "prayer") {
        return (
          <div key={key} className="fd-solid-card">
            <span className="fd-metric-label">NEXT PRAYER</span>
            <div style={{ fontSize: 18, fontWeight: 700, marginTop: 2 }}>{nextPrayer.name}</div>
            <div className="fd-accent" style={{ fontSize: 11.5 }}>{nextPrayer.time} WIB</div>
            <div className="fd-muted" style={{ marginTop: "auto", fontSize: 11 }}>
              In {nextPrayer.countdown} · {settings.prayerCity}
            </div>
          </div>
        );
      }
      if (kind === "water") {
        return (
          <div key={key} className="fd-solid-card">
            <div className="fd-row-between">
              <span className="fd-metric-label">WATER</span>
              <button
                type="button"
                className="fd-chip active"
                onClick={() => addWater(settings.waterBottleMl || 250)}
              >
                +{settings.waterBottleMl || 250}ml
              </button>
            </div>
            <div style={{ fontSize: 18, fontWeight: 700 }}>
              {(waterMl / 1000).toFixed(2)} <span className="fd-muted" style={{ fontSize: 11 }}>/ {(settings.waterGoalMl / 1000).toFixed(1)}L</span>
            </div>
            <div className="fd-bar" style={{ marginTop: "auto" }}>
              <div className="fd-bar-fill" style={{ width: `${waterPct}%` }} />
            </div>
          </div>
        );
      }
      if (kind === "focus") {
        const mm = String(Math.floor(focusSec / 60)).padStart(2, "0");
        const ss = String(focusSec % 60).padStart(2, "0");
        return (
          <div key={key} className="fd-solid-card">
            <span className="fd-metric-label">FOCUS TODAY</span>
            <div style={{ fontSize: 22, fontWeight: 700, fontVariantNumeric: "tabular-nums" }}>
              {mm}:{ss}
            </div>
            <div className="fd-row-between" style={{ marginTop: "auto" }}>
              <span className="fd-muted" style={{ fontSize: 11 }}>
                {focusRunning ? "Running" : `${focusPresetMin}m ready`}
              </span>
              <button
                type="button"
                className="fd-chip active"
                onClick={() => setFocusRunning((r) => !r)}
              >
                {focusRunning ? "Pause" : "Start"}
              </button>
            </div>
          </div>
        );
      }
      if (kind === "battery") {
        return (
          <div key={key} className="fd-solid-card">
            <span className="fd-metric-label">POWER</span>
            <div style={{ fontSize: 20, fontWeight: 700 }}>
              {device?.battery.present && device.battery.percent != null
                ? `${device.battery.percent}%`
                : "AC Power"}
            </div>
            <div className="fd-muted" style={{ marginTop: "auto", fontSize: 11 }}>
              {device?.battery.statusLabel || "Plugged in"}
            </div>
          </div>
        );
      }
      // Default: "week"
      return (
        <div key={key} className="fd-solid-card fd-week-card">
          <div className="fd-row-between">
            <span className="fd-metric-label">THIS WEEK</span>
            <span className="fd-muted" style={{ fontSize: 9.5 }}>
              {calEvents.length > 0 ? "AOI Cal Synced" : "Local"}
            </span>
          </div>
          <div className="fd-week-strip">
            {week.map((d, idx) => (
              <div key={idx} className="fd-week-col">
                <span className="fd-muted">{d.letter}</span>
                <span className={`fd-week-day ${d.isToday ? "today" : ""}`}>{d.day}</span>
              </div>
            ))}
          </div>
          <div className="fd-week-footer">
            <span className="fd-status-dot online" />
            <strong className="fd-truncate">
              {calEvents[0]
                ? `${calEvents[0].title}${calEvents[0].timeStr ? ` · ${calEvents[0].timeStr}` : ""}`
                : pendingCount === 0
                  ? "All clear today"
                  : `${pendingCount} task${pendingCount > 1 ? "s" : ""} pending`}
            </strong>
          </div>
        </div>
      );
    };

    return (
      <div className="fd-widgets-grid">
        {renderWidgetCard(settings.widgetLeft || "week", "left")}
        {renderWidgetCard(settings.widgetRight || "weather", "right")}
      </div>
    );
  }

  // ── RENDER: TodoList (Redesigned: Task-First Layout + Interactive Month Calendar) ──
  if (activeTab === "todo") {
    const doneCount = todos.filter((t) => t.done).length;
    const viewDate = new Date(today.getFullYear(), today.getMonth() + calMonthOffset, 1);
    const isCurrentMonth =
      viewDate.getFullYear() === today.getFullYear() && viewDate.getMonth() === today.getMonth();
    const grid = getMonthGrid(
      isCurrentMonth ? today : new Date(viewDate.getFullYear(), viewDate.getMonth(), 1),
      settings.weekStartsOn,
    );
    const monthPrefix = `${viewDate.getFullYear()}-${String(viewDate.getMonth() + 1).padStart(2, "0")}`;
    const eventDayNums = new Set(
      calEvents
        .filter((ev) => ev.dateStr.startsWith(monthPrefix))
        .map((ev) => Number(ev.dateStr.slice(8, 10))),
    );
    const taskDayStatus = new Map<number, "pending" | "done">();
    for (const t of todos) {
      if (t.time && t.time.startsWith(monthPrefix)) {
        const dayNum = Number(t.time.slice(8, 10));
        if (dayNum >= 1 && dayNum <= 31) {
          const prev = taskDayStatus.get(dayNum);
          // Pending blue takes priority over done green if both exist on same day
          if (!t.done || !prev) {
            taskDayStatus.set(dayNum, t.done ? "done" : "pending");
          }
        }
      }
    }
    const pct = todos.length > 0 ? Math.round((doneCount / todos.length) * 100) : 0;

    return (
      <div className="fd-todo-redesign">
        {/* Primary Task Workspace */}
        <div className="fd-solid-card fd-todo-main">
          <div className="fd-todo-head">
            <div className="fd-row-gap" style={{ gap: 5, minWidth: 0, flex: 1 }}>
              <span className="fd-todo-count">
                {doneCount}/{todos.length}
              </span>
              <span className="fd-muted fd-truncate" style={{ fontSize: 9.5 }}>
                {todoSynced === "synced" ? "PocketDock" : "Local"}
              </span>
              {todos.length > 0 && (
                <div className="fd-bar" style={{ flex: 1, minWidth: 14, maxWidth: 32 }}>
                  <div className="fd-bar-fill" style={{ width: `${pct}%` }} />
                </div>
              )}
            </div>
            <button
              type="button"
              className="fd-pill-action"
              style={{ flexShrink: 0, padding: "2px 7px" }}
              onClick={() => setAddingTodo((v) => !v)}
            >
              <Plus size={10} /> Add
            </button>
          </div>

          {addingTodo && (
            <form
              className="fd-todo-add-form"
              onSubmit={(e) => {
                e.preventDefault();
                if (!newTodo.trim()) return;
                saveTodos([
                  { id: String(Date.now()), text: newTodo.trim(), done: false, time: newTodoDate || undefined },
                  ...todos,
                ]);
                soundManager.playEvent("todo.add", settings);
                setNewTodo("");
                setAddingTodo(false);
              }}
            >
              <input
                value={newTodo}
                onChange={(e) => setNewTodo(e.target.value)}
                placeholder="Task title… (click calendar for date)"
                className="fd-input fd-todo-input"
                autoFocus
              />
              <button
                type="button"
                className="fd-todo-due"
                style={{ border: "none", cursor: "pointer" }}
                title="Click any day on the calendar to change date, or click here to clear"
                onClick={() => setNewTodoDate((cur) => (cur ? "" : `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`))}
              >
                {newTodoDate ? formatShortDueDate(newTodoDate) : "No date"}
              </button>
            </form>
          )}

          {todos.length === 0 && !addingTodo ? (
            <div className="fd-todo-empty">
              <CheckCircle2 size={16} className="fd-ok" />
              <div>
                <strong>All clear</strong>
                <span className="fd-muted"> · No pending tasks</span>
              </div>
              <button
                type="button"
                className="fd-chip active"
                onClick={() => setAddingTodo(true)}
              >
                + New task
              </button>
            </div>
          ) : (
            <div className="fd-list fd-todo-list">
              {todos.slice(0, 6).map((t) => (
                <div key={t.id} className={`fd-todo-row ${t.done ? "done" : ""}`}>
                  <button
                    type="button"
                    className={`fd-todo-check ${t.done ? "checked" : ""}`}
                    onClick={() => {
                      const nextDone = !t.done;
                      if (nextDone) {
                        soundManager.playEvent("todo.complete", settings);
                        window.dispatchEvent(
                          new CustomEvent("friday-mascot-event", { detail: { eventId: "activity.task_complete" } }),
                        );
                      }
                      saveTodos(todos.map((x) => (x.id === t.id ? { ...x, done: nextDone } : x)));
                    }}
                    aria-label={t.done ? "Mark incomplete" : "Mark complete"}
                  >
                    {t.done && <Check size={9} />}
                  </button>
                  <span
                    className={`fd-truncate ${t.done ? "fd-done" : ""}`}
                    style={{ flex: 1, minWidth: 0, cursor: "pointer" }}
                    onClick={() => {
                      const nextDone = !t.done;
                      if (nextDone) soundManager.playEvent("todo.complete", settings);
                      saveTodos(todos.map((x) => (x.id === t.id ? { ...x, done: nextDone } : x)));
                    }}
                  >
                    {t.text}
                  </span>
                  {t.time && <span className="fd-todo-due">{formatShortDueDate(t.time)}</span>}
                  <button
                    type="button"
                    className="fd-icon-btn fd-todo-del"
                    onClick={() => {
                      soundManager.playEvent("todo.delete", settings);
                      saveTodos(todos.filter((x) => x.id !== t.id));
                    }}
                    aria-label="Delete"
                  >
                    <Trash2 size={10} />
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Supporting Interactive Month Calendar (matched card balance!) */}
        <div className="fd-solid-card fd-mini-cal">
          <div className="fd-mini-cal-bar">
            <span className="fd-mini-cal-title">{grid.label}</span>
            <div className="fd-row-gap" style={{ gap: 1 }}>
              <button
                type="button"
                className="fd-cal-nav-btn"
                onClick={() => {
                  setCalMonthOffset((o) => o - 1);
                  setSelectedCalDay(null);
                }}
                aria-label="Previous month"
              >
                <ChevronLeft size={10} />
              </button>
              <button
                type="button"
                className="fd-cal-nav-btn"
                onClick={() => {
                  setCalMonthOffset((o) => o + 1);
                  setSelectedCalDay(null);
                }}
                aria-label="Next month"
              >
                <ChevronRight size={10} />
              </button>
            </div>
          </div>
          <div className="fd-mini-cal-grid">
            {(settings.weekStartsOn === "sunday"
              ? ["S", "M", "T", "W", "T", "F", "S"]
              : ["M", "T", "W", "T", "F", "S", "S"]
            ).map((h, i) => (
              <span key={i} className="fd-mini-cal-head">
                {h}
              </span>
            ))}
            {grid.cells.map((c, i) => {
              const isTodayCell = isCurrentMonth && c.isToday;
              const isSelected = c.inMonth && selectedCalDay === c.day;
              const taskSt = c.inMonth ? taskDayStatus.get(c.day) : undefined;
              const hasCalEv = c.inMonth && eventDayNums.has(c.day);
              const dotClass =
                taskSt === "pending"
                  ? "dot-pending"
                  : taskSt === "done"
                    ? "dot-done"
                    : hasCalEv
                      ? "dot-event"
                      : "";
              return (
                <button
                  key={i}
                  type="button"
                  disabled={!c.inMonth}
                  onClick={() => {
                    if (!c.inMonth) return;
                    setSelectedCalDay(c.day);
                    setNewTodoDate(`${monthPrefix}-${String(c.day).padStart(2, "0")}`);
                  }}
                  className={`fd-mini-cal-day ${
                    isTodayCell ? "today" : isSelected ? "selected" : ""
                  }`}
                >
                  <span>{c.inMonth ? c.day : ""}</span>
                  {dotClass && <i className={`fd-cal-dot ${dotClass}`} aria-hidden="true" />}
                </button>
              );
            })}
          </div>
        </div>
      </div>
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
    return (
      <div className="fd-hw-layout">
        {gamingSessionsOpen ? (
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

  // ── RENDER: Unified Notification Center ──────────────────────────────────
  if (activeTab === "notifications") {
    const formatAgo = (ts: number) => {
      const sec = Math.max(0, Math.floor((Date.now() - ts) / 1000));
      if (sec < 60) return "now";
      if (sec < 3600) return `${Math.floor(sec / 60)}m`;
      return `${Math.floor(sec / 3600)}h`;
    };
    return (
      <div className="fd-nc-wrap">
        <div className="fd-row-between">
          <span className="fd-metric-label">
            NOTIFICATIONS · {notifList.filter((n) => !n.read).length} UNREAD
          </span>
          {notifList.length > 0 && (
            <button
              type="button"
              className="fd-chip"
              style={{ padding: "1px 7px", fontSize: 9.5 }}
              onClick={() => {
                notificationHistory.clearAll();
                soundManager.playEvent("ui.click", settings);
              }}
            >
              Clear all
            </button>
          )}
        </div>
        {notifList.length === 0 ? (
          <div className="fd-nc-empty">
            <Bell size={15} className="fd-muted" />
            <span>All caught up · Friday, Todo, Water, Prayer &amp; Media alerts appear here</span>
          </div>
        ) : (
          <div className="fd-nc-list fd-chat-scroll">
            {notifList.map((n) => (
              <div
                key={n.id}
                className={`fd-nc-item ${n.read ? "read" : ""}`}
                onClick={() => {
                  notificationHistory.markRead(n.id);
                  if (n.targetTab && onNavigateTab) onNavigateTab(n.targetTab);
                }}
              >
                <span className="fd-nc-icon">
                  {(() => {
                    const srcKey = (n.sourceApp || "").trim().toLowerCase();
                    const appLogo = srcKey ? notifAppIcons[srcKey] : undefined;
                    const artOk = n.artworkDataUrl && !brokenNotifImg[n.artworkDataUrl];
                    const logoOk = appLogo && !brokenNotifImg[appLogo];
                    const primarySrc = artOk ? n.artworkDataUrl! : logoOk ? appLogo! : null;
                    if (primarySrc) {
                      return (
                        <img
                          src={primarySrc}
                          alt={n.sourceApp || n.source}
                          className="fd-nc-icon-img"
                          onError={() => {
                            setBrokenNotifImg((prev) => (prev[primarySrc] ? prev : { ...prev, [primarySrc]: true }));
                          }}
                        />
                      );
                    }
                    if (n.category === "media_track") return <Disc3 size={11} className="fd-accent" />;
                    if (n.source === "water") return <Droplets size={11} className="fd-accent" />;
                    if (n.source === "prayer") return <Moon size={11} className="fd-ok" />;
                    return <CheckCircle2 size={11} className="fd-ok" />;
                  })()}
                </span>
                <div className="fd-nc-body">
                  <div className="fd-nc-top">
                    <strong className="fd-truncate">{n.title}</strong>
                    <span className="fd-muted" style={{ fontSize: 9 }}>{formatAgo(n.timestampMs)}</span>
                  </div>
                  {n.body && <div className="fd-muted fd-truncate" style={{ fontSize: 10 }}>{n.body}</div>}
                  {(n.reminderId || n.taskId) && (
                    <div className="fd-row" style={{ gap: 4, marginTop: 4 }}>
                      <button
                        type="button"
                        className="fd-chip"
                        style={{ padding: "1px 6px", fontSize: 9 }}
                        onClick={(e) => {
                          e.stopPropagation();
                          if (n.reminderId) {
                            void desktopBridge.aoiPost(`/api/reminders/${encodeURIComponent(n.reminderId)}/ack`, {
                              via: "desktop",
                            });
                          } else if (n.taskId) {
                            void desktopBridge.aoiPost("/api/tasks/reminders/ack", {
                              dedup_key: n.dedupKey,
                              task_id: n.taskId,
                              client_surface: "desktop_notch",
                            });
                          }
                          notificationHistory.dismiss(n.id);
                          window.dispatchEvent(new Event("friday-tasks-updated"));
                        }}
                      >
                        Ack
                      </button>
                      <button
                        type="button"
                        className="fd-chip"
                        style={{ padding: "1px 6px", fontSize: 9 }}
                        onClick={(e) => {
                          e.stopPropagation();
                          const snoozeMin = settings.todoSnoozeMin || 15;
                          if (n.reminderId) {
                            void desktopBridge.aoiPost(`/api/reminders/${encodeURIComponent(n.reminderId)}/snooze`, {
                              minutes: snoozeMin,
                              source_interface: "desktop",
                            });
                          } else if (n.taskId) {
                            void desktopBridge.aoiPost(`/api/tasks/${encodeURIComponent(n.taskId)}/snooze`, {
                              minutes: snoozeMin,
                              client_surface: "desktop_notch",
                            });
                          }
                          notificationHistory.dismiss(n.id);
                          window.dispatchEvent(new Event("friday-tasks-updated"));
                        }}
                      >
                        +{settings.todoSnoozeMin || 15}m
                      </button>
                      <button
                        type="button"
                        className="fd-chip"
                        style={{ padding: "1px 6px", fontSize: 9 }}
                        onClick={(e) => {
                          e.stopPropagation();
                          if (n.reminderId) {
                            void desktopBridge.aoiPost(`/api/reminders/${encodeURIComponent(n.reminderId)}/complete`, {
                              sync_task: true,
                              source_interface: "desktop",
                            });
                          } else if (n.taskId) {
                            void desktopBridge.aoiPost(`/api/tasks/${encodeURIComponent(n.taskId)}/complete`, {});
                          }
                          notificationHistory.dismiss(n.id);
                          window.dispatchEvent(new Event("friday-tasks-updated"));
                        }}
                      >
                        Done
                      </button>
                    </div>
                  )}
                </div>
                <button
                  type="button"
                  className="fd-icon-btn"
                  style={{ width: 18, height: 18 }}
                  onClick={(e) => {
                    e.stopPropagation();
                    notificationHistory.dismiss(n.id);
                  }}
                  aria-label="Dismiss"
                >
                  <X size={10} />
                </button>
              </div>
            ))}
          </div>
        )}
      </div>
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

  // ── RENDER: Shelf (Side-by-Side Smart Clipboard + AOI Beam Send) ──
  const normalizedClipQ = clipQuery.trim().toLowerCase();
  const filteredClipItems = clipboardItems.filter((c) => {
    const cat = c.category || (c.kind === "files" ? "files" : "text");
    if (clipFilter === "pinned" && !c.pinned) return false;
    if (clipFilter !== "all" && clipFilter !== "pinned" && cat !== clipFilter) return false;
    if (!normalizedClipQ) return true;
    return c.preview.toLowerCase().includes(normalizedClipQ) || c.text.toLowerCase().includes(normalizedClipQ);
  });
  return (
    <div className="fd-shelf-split">
      {/* Left: Smart Local Clipboard (categorized, searchable, pinned, privacy-guarded) */}
      <div className="fd-solid-card fd-shelf-col">
        <div className="fd-row-between" style={{ gap: 4 }}>
          <span className="fd-metric-label" style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
            <Clipboard size={11} /> CLIPBOARD
            {settings.clipboardPrivateMode && <span className="fd-clip-private-tag">Private</span>}
          </span>
          <div style={{ display: "inline-flex", alignItems: "center", gap: 2 }}>
            {clipboardItems.length > 0 && (
              <button
                type="button"
                className="fd-icon-btn"
                onClick={() => void desktopBridge.clearClipboardHistory(true).then(setClipboardItems)}
                title="Clear unpinned clipboard history"
                aria-label="Clear unpinned clipboard history"
              >
                <Trash2 size={11} />
              </button>
            )}
          </div>
        </div>
        {!settings.clipboardHistoryEnabled ? (
          <p className="fd-hint">Clipboard history is turned off in Settings.</p>
        ) : (
          <>
            <div className="fd-clip-tools">
              <div className="fd-clip-search-wrap">
                <Search size={10} className="fd-muted" />
                <input
                  className="fd-clip-search"
                  value={clipQuery}
                  onChange={(e) => setClipQuery(e.target.value)}
                  placeholder="Search local…"
                  aria-label="Search clipboard history"
                />
              </div>
              <div className="fd-clip-filters">
                {(["all", "pinned", "code", "url", "files"] as const).map((f) => (
                  <button
                    key={f}
                    type="button"
                    className={`fd-clip-filter-btn ${clipFilter === f ? "active" : ""}`}
                    onClick={() => setClipFilter(f)}
                  >
                    {f === "all" ? "All" : f === "pinned" ? "Pin" : f === "url" ? "URL" : f[0].toUpperCase() + f.slice(1)}
                  </button>
                ))}
              </div>
            </div>
            {filteredClipItems.length === 0 ? (
              <p className="fd-hint">
                {settings.clipboardPrivateMode
                  ? "Private mode paused new captures."
                  : clipboardItems.length === 0
                    ? "Copy text, code, URLs, or files (Ctrl+C). Kept local only."
                    : "No matching items."}
              </p>
            ) : (
              <div className="fd-list fd-shelf-list">
                {filteredClipItems.slice(0, 6).map((c) => {
                  const cat = c.category || (c.kind === "files" ? "files" : "text");
                  return (
                    <div key={c.id} className={`fd-list-item fd-clip-item ${c.pinned ? "pinned" : ""}`}>
                      <button
                        type="button"
                        className="fd-clip-btn"
                        onClick={() => handleCopyHistory(c.id)}
                        title={c.kind === "files" ? c.filePaths.join("\n") : c.text}
                      >
                        {cat === "files" ? (
                          <FileIcon size={11} className={copiedId === c.id ? "fd-accent" : "fd-ok"} />
                        ) : cat === "code" ? (
                          <Code2 size={11} className={copiedId === c.id ? "fd-accent" : "fd-muted"} />
                        ) : cat === "url" ? (
                          <Link2 size={11} className={copiedId === c.id ? "fd-accent" : "fd-muted"} />
                        ) : (
                          <Copy size={11} className={copiedId === c.id ? "fd-accent" : "fd-muted"} />
                        )}
                        <span className="fd-truncate">
                          {copiedId === c.id
                            ? c.kind === "files"
                              ? "File Copied!"
                              : "Copied!"
                            : c.preview}
                        </span>
                      </button>
                      <button
                        type="button"
                        className={`fd-icon-btn ${c.pinned ? "active" : ""}`}
                        onClick={() => void desktopBridge.toggleClipboardPin(c.id).then(setClipboardItems)}
                        title={c.pinned ? "Unpin" : "Pin item"}
                        aria-label={c.pinned ? "Unpin item" : "Pin item"}
                      >
                        <Pin size={10} />
                      </button>
                      <button
                        type="button"
                        className={`fd-icon-btn ${c.favorite ? "active" : ""}`}
                        onClick={() => void desktopBridge.toggleClipboardFavorite(c.id).then(setClipboardItems)}
                        title={c.favorite ? "Remove favorite" : "Favorite"}
                        aria-label={c.favorite ? "Remove favorite" : "Favorite"}
                      >
                        <Star size={10} fill={c.favorite ? "currentColor" : "none"} />
                      </button>
                      {c.kind === "files" && c.filePaths.length > 0 && (
                        <button
                          type="button"
                          className="fd-icon-btn"
                          onClick={() => void handleBeamClipboardFile(c)}
                          title="Send this file to AOI Beam"
                        >
                          <Upload size={11} className={beamingClipId === c.id ? "fd-accent" : ""} />
                        </button>
                      )}
                      <button
                        type="button"
                        className="fd-icon-btn"
                        onClick={() => void desktopBridge.removeClipboardItem(c.id).then(setClipboardItems)}
                        title="Remove"
                      >
                        <Trash2 size={10} />
                      </button>
                    </div>
                  );
                })}
              </div>
            )}
          </>
        )}
      </div>

      {/* Right: AOI Beam — SEND / DROP ONLY (zero pulling from website) */}
      <div
        className={`fd-solid-card fd-shelf-col fd-shelf-drop ${beamDragOver ? "drag-over" : ""}`}
        onDragOver={(e) => {
          e.preventDefault();
          setBeamDragOver(true);
        }}
        onDragLeave={() => setBeamDragOver(false)}
        onDrop={(e) => {
          setBeamDragOver(false);
          void handleDropFiles(e);
        }}
      >
        <input
          ref={beamFileInputRef}
          type="file"
          multiple
          style={{ display: "none" }}
          onChange={(e) => {
            void handlePickBeamFiles(e.target.files);
            e.target.value = "";
          }}
        />
        <div className="fd-row-between">
          <span className="fd-metric-label">
            AOI BEAM ·{" "}
            {beamSendState === "uploading"
              ? "SENDING…"
              : beamSendState === "sent"
                ? "SENT"
                : beamSendState === "error"
                  ? "FAILED"
                  : "DROP TO SEND"}
          </span>
          <div className="fd-row-gap" style={{ gap: 2 }}>
            <button
              type="button"
              className="fd-icon-btn"
              onClick={() => beamFileInputRef.current?.click()}
              title="Choose file to send to AOI Beam"
            >
              <Upload size={12} />
            </button>
            {sentBeam.length > 0 && (
              <button
                type="button"
                className="fd-icon-btn"
                onClick={() => {
                  setSentBeam([]);
                  setBeamSendState("idle");
                }}
                title="Clear sent list"
              >
                <Trash2 size={12} />
              </button>
            )}
          </div>
        </div>
        {beamDragOver ? (
          <div className="fd-beam-drop-active">
            <Upload size={18} className="fd-accent" />
            <span>Release to Send to Beam</span>
          </div>
        ) : sentBeam.length === 0 ? (
          <button
            type="button"
            className="fd-beam-empty-btn"
            onClick={() => beamFileInputRef.current?.click()}
          >
            <Upload size={16} className="fd-muted" />
            <span>Drop or click to send</span>
          </button>
        ) : (
          <div className="fd-list fd-shelf-list">
            {sentBeam.slice(0, 5).map((f) => (
              <div key={f.id} className="fd-list-item fd-clip-item">
                <Check size={11} className="fd-ok" style={{ flexShrink: 0 }} />
                <span className="fd-truncate" title={f.name} style={{ fontSize: 11, flex: 1 }}>
                  {f.name}
                </span>
                <span className="fd-muted" style={{ fontSize: 9.5, flexShrink: 0 }}>
                  {f.addedAt}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
