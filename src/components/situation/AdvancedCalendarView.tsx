import * as React from "react";
import { DateTime } from "luxon";
import FullCalendar from "@fullcalendar/react";
import type { CalendarRef, EventApi, EventClickInfo, EventDropInfo, EventInput, EventResizeDoneInfo } from "@fullcalendar/react";
import dayGridPlugin from "@fullcalendar/react/daygrid";
import timeGridPlugin from "@fullcalendar/react/timegrid";
import listPlugin from "@fullcalendar/react/list";
import interactionPlugin from "@fullcalendar/react/interaction";
import themePlugin from "@fullcalendar/react/themes/classic";
import rrulePlugin from "@fullcalendar/rrule";
import luxonFormatPlugin from "@fullcalendar/format-luxon3";
import {
  ArrowDownUp,
  CalendarDays,
  Check,
  ChevronDown,
  ChevronUp,
  CircleAlert,
  Clock3,
  ExternalLink,
  Link2,
  LoaderCircle,
  Plus,
  RefreshCw,
  Search,
  Trash2,
  X,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ApiAuthError, nexusApi } from "@/lib/api";
import type {
  CustomCalendarEventItem,
  GoogleAccountRecord,
  GoogleCalendarRecord,
  PocketDockTask,
  UnifiedCalendarEvent,
  UnifiedCalendarSnapshot,
} from "@/types/nexus";
import "temporal-polyfill/global";
import "@fullcalendar/react/skeleton.css";
import "@fullcalendar/react/themes/classic/theme.css";
import "@fullcalendar/react/themes/classic/palette.css";
import "./advanced-calendar.css";

const TIMEZONE = "Asia/Jakarta";
const PLUGINS = [themePlugin, dayGridPlugin, timeGridPlugin, listPlugin, interactionPlugin, rrulePlugin, luxonFormatPlugin];

type Layer = "aoi" | "task" | "campus" | "google" | "system";
type EventSource = Layer | "unknown";
type CalendarDraft = {
  id?: string;
  revision?: number;
  occurrenceStart?: string;
  source?: EventSource;
  taskId?: string | null;
  title: string;
  start: string;
  end: string;
  allDay: boolean;
  recurrenceRule: string;
  reminderMinutes: number;
  notes: string;
  occurrenceStartInput?: string;
  occurrenceEndInput?: string;
  seriesStartInput?: string;
  seriesEndInput?: string;
};

function toDateInput(value: string | Date | null | undefined, allDay = false): string {
  if (!value) return "";
  if (allDay) return typeof value === "string" ? value.slice(0, 10) : DateTime.fromJSDate(value).setZone(TIMEZONE).toISODate() || "";
  const date = value instanceof Date ? DateTime.fromJSDate(value).setZone(TIMEZONE) : DateTime.fromISO(value, { setZone: true }).setZone(TIMEZONE);
  return date.isValid ? date.toFormat("yyyy-MM-dd'T'HH:mm") : "";
}

function fromDateInput(value: string, allDay = false): string {
  if (allDay) return value;
  const parsed = DateTime.fromFormat(value, "yyyy-MM-dd'T'HH:mm", { zone: TIMEZONE });
  return parsed.isValid ? parsed.toISO({ suppressMilliseconds: true }) || "" : "";
}

function parseRule(rule: string, start: string): Record<string, unknown> | undefined {
  if (!rule.trim()) return undefined;
  const fields = Object.fromEntries(
    rule.replace(/^RRULE:/i, "").split(";").map((part) => part.split("=", 2)).filter(([key, value]) => key && value),
  );
  const freq = String(fields.FREQ || "").toLowerCase();
  if (!(freq === "daily" || freq === "weekly" || freq === "monthly" || freq === "hourly")) return undefined;
  const data: Record<string, unknown> = { freq, dtstart: start };
  if (fields.INTERVAL) data.interval = Number(fields.INTERVAL);
  if (fields.COUNT) data.count = Number(fields.COUNT);
  if (fields.UNTIL) {
    const until = String(fields.UNTIL);
    data.until = /^\d{8}$/.test(until)
      ? `${until.slice(0, 4)}-${until.slice(4, 6)}-${until.slice(6, 8)}`
      : /^\d{8}T\d{6}Z?$/.test(until)
        ? `${until.slice(0, 4)}-${until.slice(4, 6)}-${until.slice(6, 8)}T${until.slice(9, 11)}:${until.slice(11, 13)}:${until.slice(13, 15)}${until.endsWith("Z") ? "Z" : ""}`
        : until;
  }
  if (fields.BYDAY) data.byweekday = String(fields.BYDAY).toLowerCase().split(",");
  if (fields.BYMONTHDAY) data.bymonthday = Number(fields.BYMONTHDAY);
  return data;
}

function recurrenceDuration(start: string, end: string): string {
  const milliseconds = Math.max(60_000, DateTime.fromISO(end, { setZone: true }).toMillis() - DateTime.fromISO(start, { setZone: true }).toMillis());
  const minutes = Math.round(milliseconds / 60_000);
  const days = Math.floor(minutes / 1440);
  const hours = Math.floor((minutes % 1440) / 60);
  const remainder = minutes % 60;
  return `${days ? `${days}.` : ""}${String(hours).padStart(2, "0")}:${String(remainder).padStart(2, "0")}`;
}

function toCalendarInput(
  event: UnifiedCalendarEvent | CustomCalendarEventItem,
  source: EventSource,
  linkedTask?: PocketDockTask,
): EventInput[] {
  if (!event.start_iso || !event.end_iso) return [];
  const recurrenceRule = String(event.recurrence_rule || "");
  const exceptions = Array.isArray(event.exceptions) ? event.exceptions : [];
  const baseId = String(event.id || "");
  const base: EventInput = {
    id: baseId,
    title: event.title || "Untitled event",
    allDay: Boolean(event.all_day),
    start: recurrenceRule ? undefined : event.start_iso,
    end: recurrenceRule ? undefined : event.end_iso,
    editable: !event.read_only,
    durationEditable: source === "aoi" && !event.read_only,
    rrule: parseRule(recurrenceRule, event.start_iso) as EventInput["rrule"],
    duration: recurrenceRule ? recurrenceDuration(event.start_iso, event.end_iso) : undefined,
    exdate: recurrenceRule ? exceptions.map((item) => item.occurrence_start).filter(Boolean) : undefined,
    extendedProps: {
      baseId,
      revision: typeof event.revision === "number" ? event.revision : Number(event.revision) || 1,
      source,
      taskId: event.task_id || null,
      task: linkedTask,
      recurrenceRule,
      allDay: Boolean(event.all_day),
      reminderMinutes: Number(event.reminder_minutes || 0),
      notes: event.notes || "",
      readOnly: Boolean(event.read_only),
      url: event.url || null,
      accountLabel: "account_label" in event ? event.account_label : null,
      calendarName: "calendar_name" in event ? event.calendar_name : null,
      eventKind: source === "task" ? "Task due" : source === "campus" ? "Campus schedule" : source === "google" ? "Google Calendar" : source === "system" ? "System schedule" : "AOI event",
      scheduleDetail: "schedule_detail" in event ? event.schedule_detail : null,
      stale: "stale" in event ? Boolean(event.stale) : false,
      lastSyncAt: "last_sync_at" in event ? event.last_sync_at : null,
      masterStart: event.start_iso,
      masterEnd: event.end_iso,
    },
  };
  const inputs: EventInput[] = [base];
  for (const exception of exceptions) {
    if (!exception.occurrence_start || exception.cancelled || !exception.overrides?.start_iso || !exception.overrides?.end_iso) continue;
    inputs.push({
      id: `${baseId}::${exception.occurrence_start}`,
      title: exception.overrides.title || event.title,
      start: exception.overrides.start_iso,
      end: exception.overrides.end_iso,
      allDay: Boolean(exception.overrides.all_day ?? event.all_day),
      editable: !event.read_only,
      durationEditable: source === "aoi" && !event.read_only,
      extendedProps: {
        ...base.extendedProps,
        baseId,
        occurrenceStart: exception.occurrence_start,
        exception: true,
      },
    });
  }
  return inputs;
}

function formatEventDate(start: Date | null, allDay: boolean): string {
  if (!start) return "Time not set";
  const dt = DateTime.fromJSDate(start).setZone(TIMEZONE);
  return allDay ? dt.toFormat("ccc, d LLL yyyy · all day") : dt.toFormat("ccc, d LLL · HH:mm WIB");
}

function newDraft(start?: string, end?: string, allDay = false): CalendarDraft {
  const startDt = start
    ? DateTime.fromISO(start, { setZone: true }).setZone(TIMEZONE)
    : DateTime.now().setZone(TIMEZONE).plus({ hours: 1 }).startOf("hour");
  const safeStart = startDt.isValid ? startDt : DateTime.now().setZone(TIMEZONE).plus({ hours: 1 }).startOf("hour");
  const endDt = end ? DateTime.fromISO(end, { setZone: true }).setZone(TIMEZONE) : allDay ? safeStart.plus({ days: 1 }) : safeStart.plus({ hours: 1 });
  return {
    title: "",
    start: allDay ? safeStart.toISODate() || "" : safeStart.toFormat("yyyy-MM-dd'T'HH:mm"),
    end: allDay ? endDt.toISODate() || safeStart.plus({ days: 1 }).toISODate() || "" : endDt.toFormat("yyyy-MM-dd'T'HH:mm"),
    allDay,
    recurrenceRule: "",
    reminderMinutes: 0,
    notes: "",
  };
}

export interface AdvancedCalendarViewProps {
  referenceTarget?: import("@/types/nexus").CalendarReferenceTarget;
  onAuthRequired: () => void;
  onTasksChanged?: () => void;
}

export function AdvancedCalendarView({
  onAuthRequired,
  referenceTarget,
  onTasksChanged,
}: AdvancedCalendarViewProps) {
  const calendarRef = React.useRef<CalendarRef>(null);
  const [snapshot, setSnapshot] = React.useState<UnifiedCalendarSnapshot | null>(null);
  const [accounts, setAccounts] = React.useState<GoogleAccountRecord[]>([]);
  const [googleAccountKey, setGoogleAccountKey] = React.useState("college_workspace");
  const [googleCalendars, setGoogleCalendars] = React.useState<GoogleCalendarRecord[]>([]);
  const [layers, setLayers] = React.useState<Record<Layer, boolean>>({ aoi: true, task: true, campus: true, google: true, system: false });
  const [mobileView, setMobileView] = React.useState(false);
  const [initialView, setInitialView] = React.useState("timeGridWeek");
  const [loading, setLoading] = React.useState(true);
  const [saving, setSaving] = React.useState(false);
  const [googleBusy, setGoogleBusy] = React.useState(false);
  const [googleError, setGoogleError] = React.useState<string | null>(null);
  const [query, setQuery] = React.useState("");
  const [selectedEvent, setSelectedEvent] = React.useState<{
    id: string;
    title: string;
    start: Date | null;
    end: Date | null;
    allDay: boolean;
    source: EventSource;
    baseId: string;
    revision: number;
    occurrenceStart?: string;
    taskId?: string | null;
    recurrenceRule?: string;
    readOnly: boolean;
    notes?: string;
    reminderMinutes?: number;
    url?: string | null;
    accountLabel?: string | null;
    calendarName?: string | null;
    scheduleDetail?: string | null;
    stale?: boolean;
    lastSyncAt?: string | null;
    task?: PocketDockTask;
  } | null>(null);
  const [draft, setDraft] = React.useState<CalendarDraft | null>(null);
  const [editScope, setEditScope] = React.useState<"occurrence" | "series">("occurrence");
  const [confirmDelete, setConfirmDelete] = React.useState(false);
  const [searchOpen, setSearchOpen] = React.useState(false);
  const [googlePanelOpen, setGooglePanelOpen] = React.useState(false);
  const [feedBusy, setFeedBusy] = React.useState(false);
  const [confirmRevokeFeed, setConfirmRevokeFeed] = React.useState(false);
  const [feedUrl, setFeedUrl] = React.useState<string | null>(null);
  const [feedCopied, setFeedCopied] = React.useState(false);
  const [notice, setNotice] = React.useState<string | null>(null);
  const [error, setError] = React.useState<string | null>(null);

  const loadCalendar = React.useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const result = await nexusApi.fetchCalendarEvents();
      setSnapshot(result);
      setGoogleError(null);
      const accountsResult = await nexusApi.fetchGoogleAccounts();
      setAccounts(accountsResult.accounts);
      const firstConnected = accountsResult.accounts.find((item) => item.connected && item.calendar_access)
        || accountsResult.accounts.find((item) => item.account_key === "college_workspace");
      if (firstConnected) setGoogleAccountKey(firstConnected.account_key);
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      setError(err instanceof Error ? err.message : "Calendar could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, [onAuthRequired]);

  React.useEffect(() => {
    void loadCalendar();
  }, [loadCalendar]);

  React.useEffect(() => {
    if (typeof window === "undefined") return;
    const onSynced = () => void loadCalendar();
    window.addEventListener("aoi-reminders-synced", onSynced);
    return () => window.removeEventListener("aoi-reminders-synced", onSynced);
  }, [loadCalendar]);

  React.useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    const media = window.matchMedia("(max-width: 720px)");
    const apply = () => {
      const nextView = media.matches ? "listWeek" : "timeGridWeek";
      setMobileView(media.matches);
      setInitialView(nextView);
      const calendar = calendarRef.current?.getApi();
      if (calendar && ((media.matches && calendar.view.type === "timeGridWeek") || (!media.matches && calendar.view.type === "listWeek"))) {
        calendar.changeView(nextView);
      }
    };
    apply();
    media.addEventListener?.("change", apply);
    return () => media.removeEventListener?.("change", apply);
  }, []);

  React.useEffect(() => {
    if (!googlePanelOpen) return;
    let alive = true;
    setGoogleBusy(true);
    setGoogleError(null);
    void nexusApi.fetchGoogleCalendars(googleAccountKey)
      .then((result) => {
        if (alive) {
          if (result.ok) setGoogleCalendars(result.calendars);
          else setGoogleError(result.error || "Google calendar list is unavailable.");
        }
      })
      .catch((err: unknown) => {
        if (alive) {
          setGoogleCalendars([]);
          setGoogleError(err instanceof Error ? err.message : "Google calendar list is unavailable.");
        }
      })
      .finally(() => { if (alive) setGoogleBusy(false); });
    return () => { alive = false; };
  }, [googleAccountKey, googlePanelOpen]);

  const events = React.useMemo(() => {
    if (!snapshot) return [] as EventInput[];
    const all: EventInput[] = [];
    const taskById = new Map(snapshot.tasks.map((task) => [task.id, task]));
    const linkedTaskIds = new Set(snapshot.events.map((event) => event.task_id).filter((id): id is string => Boolean(id)));
    if (layers.aoi) snapshot.events.forEach((event) => all.push(...toCalendarInput({ ...event, source: "aoi" }, "aoi", event.task_id ? taskById.get(event.task_id) : undefined)));
    if (layers.task) {
      snapshot.tasks.filter((task) => task.statusName !== "DONE" && task.dueAt && !linkedTaskIds.has(task.id))
        .forEach((task) => {
          const start = DateTime.fromMillis(Number(task.dueAt), { zone: TIMEZONE });
          const end = start.plus({ minutes: 30 });
          all.push({
            id: `task:${task.id}`,
            title: task.title,
            start: start.toISO({ suppressMilliseconds: true }) || undefined,
            end: end.toISO({ suppressMilliseconds: true }) || undefined,
            editable: true,
            durationEditable: false,
            extendedProps: { source: "task", baseId: task.id, taskId: task.id, task, eventKind: "Task due", readOnly: false },
          });
        });
    }
    if (layers.campus) snapshot.campus_events.forEach((event) => all.push(...toCalendarInput(event, "campus")));
    if (layers.google) snapshot.google_events.forEach((event) => all.push(...toCalendarInput(event, "google")));
    if (layers.system) snapshot.system_schedules.forEach((event) => all.push(...toCalendarInput(event, "system")));
    const cleanQuery = query.trim().toLowerCase();
    return cleanQuery ? all.filter((event) => String(event.title || "").toLowerCase().includes(cleanQuery)) : all;
  }, [layers, query, snapshot]);

  const unscheduledTasks = React.useMemo(() => {
    const linked = new Set((snapshot?.events || []).map((event) => event.task_id).filter((id): id is string => Boolean(id)));
    return (snapshot?.tasks || []).filter((task) => task.statusName !== "DONE" && !task.dueAt && !linked.has(task.id));
  }, [snapshot?.events, snapshot?.tasks]);

  const taskSourceLabel = snapshot?.task_source === "pocketdock" ? "PocketDock" : "AOI local overlay";

  const openEditor = React.useCallback((event?: EventApi) => {
    if (!event) {
      setSelectedEvent(null);
      setDraft(newDraft());
      setEditScope("occurrence");
      setConfirmDelete(false);
      return;
    }
    const ext = event.extendedProps;
    const source = (ext.source || "unknown") as EventSource;
    const recurrenceRule = String(ext.recurrenceRule || "");
    const occurrenceStart = ext.occurrenceStart || (recurrenceRule ? event.startStr : undefined);
    const task = (ext.task as PocketDockTask | undefined)
      || (ext.taskId ? snapshot?.tasks.find((candidate) => candidate.id === ext.taskId) : undefined);
    const selected = {
      id: event.id,
      title: event.title,
      start: event.start,
      end: event.end,
      allDay: event.allDay,
      source,
      baseId: String(ext.baseId || event.id),
      revision: Number(ext.revision || 1),
      occurrenceStart,
      taskId: ext.taskId as string | null | undefined,
      recurrenceRule,
      readOnly: Boolean(ext.readOnly),
      notes: String(ext.notes || ""),
      reminderMinutes: Number(ext.reminderMinutes || 0),
      url: (ext.url as string | null) || null,
      accountLabel: (ext.accountLabel as string | null) || null,
      calendarName: (ext.calendarName as string | null) || null,
      scheduleDetail: (ext.scheduleDetail as string | null) || null,
      stale: Boolean(ext.stale),
      lastSyncAt: (ext.lastSyncAt as string | null) || null,
      task,
    };
    setSelectedEvent(selected);
    setConfirmDelete(false);
    setEditScope("occurrence");
    if (source === "aoi" && !selected.readOnly) {
      setDraft({
        id: selected.baseId,
        revision: selected.revision,
        occurrenceStart,
        source,
        taskId: selected.taskId,
        title: selected.title,
        start: toDateInput(selected.start, selected.allDay),
        end: toDateInput(selected.end, selected.allDay),
        allDay: selected.allDay,
        recurrenceRule,
        reminderMinutes: selected.reminderMinutes || 0,
        notes: selected.notes || "",
        occurrenceStartInput: toDateInput(selected.start, selected.allDay),
        occurrenceEndInput: toDateInput(selected.end, selected.allDay),
        seriesStartInput: toDateInput(String(ext.masterStart || event.startStr), selected.allDay),
        seriesEndInput: toDateInput(String(ext.masterEnd || event.endStr), selected.allDay),
      });
    } else {
      setDraft(null);
    }
  }, [snapshot?.tasks]);

  const openedReference = React.useRef<string | undefined>(undefined);
  React.useEffect(() => {
    if (!referenceTarget || openedReference.current === referenceTarget.id) return;
    const api = calendarRef.current?.getApi();
    const target = api?.getEvents().find((event) => (
      event.id === referenceTarget.id || event.extendedProps.baseId === referenceTarget.id
    ));
    if (target) {
      openedReference.current = referenceTarget.id;
      openEditor(target);
    }
  }, [referenceTarget, snapshot, openEditor]);

  const onEventClick = React.useCallback((info: EventClickInfo) => {
    info.jsEvent.preventDefault();
    openEditor(info.event);
  }, [openEditor]);

  const onDateClick = React.useCallback((info: { dateStr: string; allDay: boolean }) => {
    setSelectedEvent(null);
    setDraft(newDraft(info.dateStr, undefined, info.allDay));
    setError(null);
  }, []);

  const saveTask = React.useCallback(async (task: PocketDockTask, patch: Partial<PocketDockTask>) => {
    const current = { ...task, ...patch, updatedAt: Date.now() };
    const result = await nexusApi.pushPocketDockTasks([current]);
    setSnapshot((prev) => prev ? { ...prev, tasks: result.tasks } : prev);
    onTasksChanged?.();
    return result;
  }, [onTasksChanged]);

  const persistDrop = React.useCallback(async (info: EventDropInfo | EventResizeDoneInfo, oldStart?: string) => {
    const event = info.event;
    const ext = event.extendedProps;
    const source = ext.source as EventSource;
    if (source === "task") {
      const task = ext.task as PocketDockTask | undefined;
      if (!task || !event.start) { info.revert(); return; }
      try {
        await saveTask(task, { dueAt: event.start.getTime() });
        setNotice("Task deadline moved in its source store.");
      } catch (err) {
        info.revert();
        setError(err instanceof Error ? err.message : "Task deadline could not be moved.");
      }
      return;
    }
    if (source !== "aoi" || !event.start) { info.revert(); return; }
    const recurring = Boolean(ext.recurrenceRule);
    const occurrenceStart = ext.occurrenceStart || (recurring ? oldStart || info.oldEvent.startStr : undefined);
    const timezoneName = TIMEZONE;
    const linkedTask = ext.task as PocketDockTask | undefined;
    let linkedTaskMoved = false;
    try {
      if (linkedTask) {
        await saveTask(linkedTask, { dueAt: event.start.getTime() });
        linkedTaskMoved = true;
      }
      await nexusApi.updateCalendarEvent(String(ext.baseId || event.id), {
        expected_revision: Number(ext.revision || 1),
        ...(occurrenceStart ? { occurrence_start: occurrenceStart } : {}),
        start_iso: event.allDay ? event.startStr.slice(0, 10) : DateTime.fromJSDate(event.start).setZone(TIMEZONE).toISO({ suppressMilliseconds: true }) || event.start.toISOString(),
        end_iso: event.end
          ? event.allDay ? event.endStr.slice(0, 10) : DateTime.fromJSDate(event.end).setZone(TIMEZONE).toISO({ suppressMilliseconds: true }) || event.end.toISOString()
          : event.allDay ? DateTime.fromJSDate(event.start).setZone(TIMEZONE).plus({ days: 1 }).toISODate() || "" : DateTime.fromJSDate(event.start).setZone(TIMEZONE).plus({ minutes: 30 }).toISO({ suppressMilliseconds: true }) || "",
        timezone: timezoneName,
      });
      const updated = await nexusApi.fetchCalendarEvents();
      setSnapshot(updated);
      setNotice(linkedTask ? "Time block and task deadline rescheduled." : "AOI event rescheduled.");
    } catch (err) {
      info.revert();
      if (err instanceof ApiAuthError) onAuthRequired();
      let errorMessage = err instanceof Error ? err.message : "Event could not be moved. Refresh and try again.";
      if (linkedTaskMoved && linkedTask) {
        try {
          await saveTask(linkedTask, { dueAt: linkedTask.dueAt });
        } catch {
          errorMessage += " The event failed to move and the PocketDock deadline could not be restored; refresh both views.";
        }
      }
      setError(errorMessage);
    }
  }, [onAuthRequired, saveTask]);

  const handleSave = async (formEvent: React.FormEvent) => {
    formEvent.preventDefault();
    if (!draft || !draft.title.trim() || !draft.start) return;
    setSaving(true);
    setError(null);
    const startIso = fromDateInput(draft.start, draft.allDay);
    const endIso = fromDateInput(draft.end, draft.allDay);
    const linkedTask = draft.taskId ? snapshot?.tasks.find((task) => task.id === draft.taskId) : undefined;
    let linkedTaskMoved = false;
    let calendarWriteSucceeded = false;
    try {
      if (draft.taskId) {
        if (!linkedTask) throw new Error("The linked PocketDock task is no longer available. Refresh and try again.");
        const dueAt = draft.allDay
          ? DateTime.fromISO(startIso, { zone: TIMEZONE }).toMillis()
          : DateTime.fromISO(startIso, { setZone: true }).toMillis();
        if (dueAt !== linkedTask.dueAt) {
          await saveTask(linkedTask, { dueAt });
          linkedTaskMoved = true;
        }
      }
      if (draft.id && draft.revision) {
        await nexusApi.updateCalendarEvent(draft.id, {
          expected_revision: draft.revision,
          ...(draft.occurrenceStart && editScope === "occurrence" ? { occurrence_start: draft.occurrenceStart } : {}),
          title: draft.title.trim(),
          start_iso: startIso,
          end_iso: endIso,
          all_day: draft.allDay,
          timezone: TIMEZONE,
          recurrence_rule: editScope === "series" ? draft.recurrenceRule : undefined,
          reminder_minutes: draft.reminderMinutes,
          notes: draft.notes,
        });
        calendarWriteSucceeded = true;
        setNotice("Calendar event updated.");
      } else {
        await nexusApi.createCalendarEvent({
          title: draft.title.trim(),
          start_iso: startIso,
          end_iso: endIso,
          all_day: draft.allDay,
          timezone: TIMEZONE,
          recurrence_rule: draft.recurrenceRule,
          reminder_minutes: draft.reminderMinutes,
          task_id: draft.taskId,
          notes: draft.notes,
        });
        calendarWriteSucceeded = true;
        setNotice(draft.taskId ? "Task time block linked to its original task." : "Event added to AOI calendar.");
      }
      const updated = await nexusApi.fetchCalendarEvents();
      setSnapshot(updated);
      setSelectedEvent(null);
      setDraft(null);
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      let errorMessage = err instanceof Error ? err.message : "Calendar event could not be saved.";
      if (linkedTaskMoved && linkedTask && !calendarWriteSucceeded) {
        try {
          await saveTask(linkedTask, { dueAt: linkedTask.dueAt });
        } catch {
          errorMessage += " The event save failed and the task deadline could not be restored; refresh both views.";
        }
      }
      setError(errorMessage);
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async () => {
    if (!selectedEvent || selectedEvent.source !== "aoi") return;
    setSaving(true);
    setError(null);
    try {
      const occurrenceStart = selectedEvent.occurrenceStart && editScope === "occurrence" ? selectedEvent.occurrenceStart : undefined;
      await nexusApi.deleteCalendarEvent(selectedEvent.baseId, {
        expected_revision: selectedEvent.revision,
        ...(occurrenceStart ? { occurrence_start: occurrenceStart } : {}),
      });
      setSnapshot(await nexusApi.fetchCalendarEvents());
      setSelectedEvent(null);
      setDraft(null);
      setConfirmDelete(false);
      setNotice(occurrenceStart ? "This occurrence was cancelled." : "Event removed from AOI calendar.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Event could not be removed.");
    } finally {
      setSaving(false);
    }
  };

  const handleCompleteTask = async () => {
    if (!selectedEvent?.task) return;
    setSaving(true);
    try {
      await saveTask(selectedEvent.task, { statusName: "DONE", completedAt: Date.now() });
      setSelectedEvent(null);
      setNotice("Task marked complete in its source store.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Task could not be completed.");
    } finally {
      setSaving(false);
    }
  };

  const scheduleTask = (task: PocketDockTask) => {
    const start = DateTime.now().setZone(TIMEZONE).plus({ hours: 1 }).startOf("hour");
    const eventDraft = newDraft(start.toISO() || undefined, start.plus({ hours: 1 }).toISO() || undefined);
    setSelectedEvent(null);
    setDraft({ ...eventDraft, title: task.title, taskId: task.id });
    setCalendarDate(start.toJSDate());
  };

  const setCalendarDate = (date: Date) => calendarRef.current?.getApi().gotoDate(date);

  const refreshGoogle = async () => {
    setGoogleBusy(true);
    setGoogleError(null);
    try {
      const selection = await nexusApi.saveGoogleCalendarSelection(
        googleAccountKey,
        googleCalendars.filter((calendar) => calendar.selected).map((calendar) => calendar.id),
      );
      if (!selection.ok) throw new Error(selection.error || "Calendar selection could not be saved.");
      const result = await nexusApi.syncGoogleCalendars(googleAccountKey);
      if (!result.ok) throw new Error(result.error || "Google Calendar sync did not complete.");
      setSnapshot(await nexusApi.fetchCalendarEvents());
      setGoogleError(null);
      setNotice(`Google Calendar updated · ${result.synced} item${result.synced === 1 ? "" : "s"} checked.`);
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      setGoogleError(err instanceof Error ? err.message : "Google Calendar sync failed.");
    } finally {
      setGoogleBusy(false);
    }
  };

  const reconnectGoogle = async (accountKey: string) => {
    setGoogleBusy(true);
    setGoogleError(null);
    try {
      const result = await nexusApi.startGoogleOAuth(accountKey, false);
      if (!result.authorization_url) throw new Error(result.detail || result.error || "Google OAuth is not configured.");
      window.open(result.authorization_url, "_blank", "noopener,noreferrer");
      setGoogleError("Google authorization opened in a new tab. Return here after granting read-only calendar access.");
    } catch (err) {
      setGoogleError(err instanceof Error ? err.message : "Google authorization could not start.");
    } finally {
      setGoogleBusy(false);
    }
  };

  const startFeed = async () => {
    setFeedBusy(true);
    setError(null);
    try {
      const result = await nexusApi.createCalendarFeedToken();
      setFeedUrl(`${window.location.origin}/api/ops/calendar/feed.ics?token=${encodeURIComponent(result.token)}`);
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      setError(err instanceof Error ? err.message : "Calendar subscription could not be created.");
    } finally {
      setFeedBusy(false);
    }
  };

  const copyFeed = async () => {
    if (!feedUrl) return;
    try {
      await navigator.clipboard.writeText(feedUrl);
      setFeedCopied(true);
      window.setTimeout(() => setFeedCopied(false), 1800);
    } catch {
      setError("Clipboard access is unavailable. Select and copy the feed URL manually.");
    }
  };

  const revokeFeed = async () => {
    setFeedBusy(true);
    try {
      await nexusApi.revokeCalendarFeedToken();
      setFeedUrl(null);
      setConfirmRevokeFeed(false);
      setNotice("All AOI calendar subscription links were revoked.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Feed link could not be revoked.");
    } finally {
      setFeedBusy(false);
    }
  };

  const filteredAccounts = accounts.filter((item) => item.account_key === googleAccountKey);
  const currentAccount = filteredAccounts[0];
  const statusAccount = snapshot?.google_status?.accounts?.find((item) => item.account_key === googleAccountKey);
  const selectedCalendarCount = googleCalendars.filter((calendar) => calendar.selected).length;

  return (
    <section className="space-y-4" aria-label="Advanced AOI calendar">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <div className="flex items-center gap-2 text-[var(--accent-soft)]">
            <CalendarDays className="size-4" />
            <span className="font-mono text-[10px] uppercase tracking-[0.16em]">Unified schedule · WIB</span>
          </div>
          <h3 className="mt-1 text-lg font-medium tracking-tight text-[var(--text-primary)]">Calendar</h3>
          <p className="mt-0.5 max-w-xl text-xs leading-relaxed text-[var(--text-secondary)]">
            AOI events, PocketDock deadlines, campus times and selected Google calendars in one place.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Badge variant={snapshot?.task_source === "pocketdock" ? "success" : "warning"}>
            {snapshot ? taskSourceLabel : "Loading tasks"}
          </Badge>
          <Button size="sm" variant="accent" onClick={() => openEditor()} aria-label="Create calendar event">
            <Plus className="size-3.5" /> New event
          </Button>
        </div>
      </div>

      {notice && (
        <div className="flex items-center justify-between rounded-md border border-[var(--status-success)]/25 bg-[var(--status-success-bg)] px-3 py-2 text-xs text-[#86efac]" role="status">
          <span>{notice}</span>
          <button className="p-1 text-current/75 hover:text-current" onClick={() => setNotice(null)} aria-label="Dismiss notice"><X className="size-3.5" /></button>
        </div>
      )}
      {error && (
        <div className="flex items-start justify-between gap-2 rounded-md border border-[var(--status-danger)]/30 bg-[var(--status-danger-bg)] px-3 py-2 text-xs text-[#fca5a5]" role="alert">
          <span>{error}</span>
          <button className="p-1 text-current/75 hover:text-current" onClick={() => setError(null)} aria-label="Dismiss error"><X className="size-3.5" /></button>
        </div>
      )}

      <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1fr)_300px]">
        <div className="min-w-0 overflow-hidden rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-3 py-2">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1" aria-label="Calendar layers">
              {([
                ["aoi", "AOI events", "#60a5fa"],
                ["task", "Tasks", "#fbbf24"],
                ["campus", "Campus", "#34d399"],
                ["google", "Google", "#c4b5fd"],
                ["system", "AOI system", "#a1a1aa"],
              ] as const).map(([key, label, color]) => (
                <label key={key} className="inline-flex min-h-8 cursor-pointer items-center gap-1.5 text-[11px] text-[var(--text-secondary)]">
                  <input
                    type="checkbox"
                    checked={layers[key]}
                    onChange={(event) => setLayers((old) => ({ ...old, [key]: event.target.checked }))}
                    className="size-3.5 accent-blue-500"
                    aria-label={`Show ${label.toLowerCase()}`}
                  />
                  <span className="size-1.5 rounded-full" style={{ backgroundColor: color }} />
                  {label}
                </label>
              ))}
            </div>
            <div className="flex items-center gap-1.5">
              {searchOpen && (
                <label className="flex h-8 items-center gap-1.5 rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-2">
                  <Search className="size-3.5 text-[var(--text-muted)]" />
                  <input autoFocus value={query} onChange={(event) => setQuery(event.target.value)} className="w-28 bg-transparent text-xs text-[var(--text-primary)] outline-none placeholder:text-[var(--text-muted)]" placeholder="Find an event" aria-label="Search calendar" />
                </label>
              )}
              <Button size="icon" variant="ghost" className="size-8" onClick={() => setSearchOpen((value) => !value)} aria-label="Search calendar"><Search className="size-3.5" /></Button>
              <Button size="icon" variant="ghost" className="size-8" onClick={() => void loadCalendar()} disabled={loading} aria-label="Refresh calendar"><RefreshCw className={loading ? "size-3.5 animate-spin" : "size-3.5"} /></Button>
            </div>
          </div>
          <div className={`aoi-calendar ${mobileView ? "aoi-calendar-mobile" : ""} p-2 sm:p-3`} data-color-scheme="dark">
            {loading && !snapshot ? (
              <div className="flex min-h-[340px] items-center justify-center gap-2 text-xs text-[var(--text-muted)]"><LoaderCircle className="size-4 animate-spin" /> Loading calendar sources…</div>
            ) : (
              <FullCalendar
                ref={calendarRef}
                plugins={PLUGINS}
                timeZone={TIMEZONE}
                initialView={initialView}
                initialDate={referenceTarget?.date}
                headerToolbarClass="aoi-calendar-toolbar"
                toolbarTitleClass="aoi-calendar-toolbar-title"
                buttonClass="aoi-calendar-button"
                headerToolbar={{ left: "prev,next today", center: "title", right: mobileView ? "listWeek,dayGridMonth" : "dayGridMonth,timeGridWeek,timeGridDay,listWeek" }}
                buttons={{
                  today: { text: "Today" },
                  dayGridMonth: { text: "Month" },
                  timeGridWeek: { text: "Week" },
                  timeGridDay: { text: "Day" },
                  listWeek: { text: "Agenda" },
                }}
                events={events}
                editable
                selectable
                selectMirror
                dayMaxEvents={3}
                nowIndicator
                height="auto"
                expandRows
                weekends
                eventTimeFormat={{ hour: "2-digit", minute: "2-digit", hour12: false }}
                slotMinTime="06:00:00"
                slotMaxTime="25:00:00"
                eventClick={onEventClick}
                dateClick={onDateClick}
                eventDrop={(info) => void persistDrop(info)}
                eventResize={(info) => void persistDrop(info)}
                eventAllow={(_dropInfo, draggedEvent) => !draggedEvent?.extendedProps.readOnly && draggedEvent?.extendedProps.source !== "campus" && draggedEvent?.extendedProps.source !== "google"}
                eventClass={(info) => [
                  `aoi-event-${String(info.event.extendedProps.source || "unknown")}`,
                  info.event.extendedProps.exception ? "aoi-event-exception" : "",
                ].filter(Boolean).join(" ")}
                eventContent={(arg) => (
                  <div className="aoi-calendar-event-content">
                    {!arg.event.allDay && !arg.view.type.startsWith("list") && arg.event.start && <span className="aoi-calendar-event-time">{DateTime.fromJSDate(arg.event.start).setZone(TIMEZONE).toFormat("HH:mm")}</span>}
                    <span className="aoi-calendar-event-title" title={arg.event.title}>{arg.event.title}</span>
                  </div>
                )}
                eventDidMount={(info) => {
                  const source = String(info.event.extendedProps.source || "event");
                  info.el.setAttribute("aria-label", `${info.event.title}, ${source} calendar, ${info.event.startStr}`);
                  if (info.event.extendedProps.readOnly) info.el.setAttribute("aria-readonly", "true");
                }}
                select={(info) => {
                  setSelectedEvent(null);
                  setDraft(newDraft(info.startStr, info.endStr, info.allDay));
                }}
                unselectAuto
              />
            )}
          </div>
        </div>

        <aside className="space-y-3" aria-label="Calendar details and task scheduling">
          {draft ? (
            <form onSubmit={(event) => void handleSave(event)} className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] p-3.5">
              <div className="mb-3 flex items-start justify-between gap-2">
                <div>
                  <p className="font-mono text-[9px] uppercase tracking-[0.16em] text-[var(--accent-soft)]">{draft.id ? "Edit event" : draft.taskId ? "Schedule task" : "New event"}</p>
                  <h4 className="mt-1 text-sm font-medium text-[var(--text-primary)]">{draft.id ? "Update your schedule" : draft.taskId ? "Create a linked time block" : "Add to AOI calendar"}</h4>
                </div>
                <button type="button" onClick={() => { setDraft(null); setSelectedEvent(null); setConfirmDelete(false); }} aria-label="Close event editor" className="rounded p-1 text-[var(--text-muted)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"><X className="size-4" /></button>
              </div>
              {draft.taskId && <p className="mb-3 rounded border border-[var(--accent-signal)]/25 bg-[var(--accent-muted)] px-2.5 py-2 text-[11px] leading-relaxed text-[var(--accent-soft)]">This time block stays linked to the original task in {taskSourceLabel}; no second task is created.</p>}
              {draft.occurrenceStart && draft.recurrenceRule && (
                <fieldset className="mb-3 flex gap-3 text-[11px] text-[var(--text-secondary)]">
                  <legend className="mb-1 text-[10px] text-[var(--text-muted)]">Apply changes to</legend>
                  <label className="inline-flex items-center gap-1.5"><input type="radio" checked={editScope === "occurrence"} onChange={() => {
                    setEditScope("occurrence");
                    setDraft((old) => old ? { ...old, start: old.occurrenceStartInput || old.start, end: old.occurrenceEndInput || old.end } : old);
                  }} />This occurrence</label>
                  <label className="inline-flex items-center gap-1.5"><input type="radio" checked={editScope === "series"} onChange={() => {
                    setEditScope("series");
                    setDraft((old) => old ? { ...old, start: old.seriesStartInput || old.start, end: old.seriesEndInput || old.end } : old);
                  }} />Entire series</label>
                </fieldset>
              )}
              <label className="mb-3 block text-[10px] text-[var(--text-muted)]">Title
                <input required minLength={2} maxLength={160} value={draft.title} onChange={(event) => setDraft((old) => old ? { ...old, title: event.target.value } : old)} className="mt-1 h-9 w-full rounded border border-[var(--border-default)] bg-[var(--bg-base)] px-2.5 text-xs text-[var(--text-primary)] outline-none focus:border-[var(--accent-soft)]" />
              </label>
              <label className="mb-3 flex min-h-8 items-center gap-2 text-[11px] text-[var(--text-secondary)]"><input type="checkbox" checked={draft.allDay} onChange={(event) => {
                const nextAllDay = event.target.checked;
                setDraft((old) => old ? { ...old, allDay: nextAllDay, start: toDateInput(old.start, nextAllDay), end: toDateInput(old.end, nextAllDay) } : old);
              }} />All-day event</label>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                <label className="text-[10px] text-[var(--text-muted)]">Starts
                  <input required type={draft.allDay ? "date" : "datetime-local"} value={draft.start} onChange={(event) => setDraft((old) => old ? { ...old, start: event.target.value } : old)} className="mt-1 h-9 w-full min-w-0 rounded border border-[var(--border-default)] bg-[var(--bg-base)] px-2 text-[11px] text-[var(--text-primary)] outline-none focus:border-[var(--accent-soft)]" />
                </label>
                <label className="text-[10px] text-[var(--text-muted)]">Ends
                  <input required type={draft.allDay ? "date" : "datetime-local"} value={draft.end} onChange={(event) => setDraft((old) => old ? { ...old, end: event.target.value } : old)} className="mt-1 h-9 w-full min-w-0 rounded border border-[var(--border-default)] bg-[var(--bg-base)] px-2 text-[11px] text-[var(--text-primary)] outline-none focus:border-[var(--accent-soft)]" />
                </label>
              </div>
              <label className="mt-3 block text-[10px] text-[var(--text-muted)]">Repeat
                <select disabled={Boolean(draft.taskId)} value={draft.recurrenceRule} onChange={(event) => setDraft((old) => old ? { ...old, recurrenceRule: event.target.value } : old)} className="mt-1 h-9 w-full rounded border border-[var(--border-default)] bg-[var(--bg-base)] px-2.5 text-xs text-[var(--text-primary)] outline-none focus:border-[var(--accent-soft)]">
                  <option value="">Does not repeat</option>
                  <option value="FREQ=DAILY">Every day</option>
                  <option value="FREQ=WEEKLY">Every week</option>
                  <option value="FREQ=MONTHLY">Every month</option>
                </select>
              </label>
              <label className="mt-3 block text-[10px] text-[var(--text-muted)]">Reminder
                <select value={draft.reminderMinutes} onChange={(event) => setDraft((old) => old ? { ...old, reminderMinutes: Number(event.target.value) } : old)} className="mt-1 h-9 w-full rounded border border-[var(--border-default)] bg-[var(--bg-base)] px-2.5 text-xs text-[var(--text-primary)] outline-none focus:border-[var(--accent-soft)]">
                  <option value={0}>No reminder</option><option value={5}>5 minutes before</option><option value={15}>15 minutes before</option><option value={30}>30 minutes before</option><option value={60}>1 hour before</option><option value={1440}>1 day before</option>
                </select>
              </label>
              <label className="mt-3 block text-[10px] text-[var(--text-muted)]">Private note · not included in calendar feed
                <textarea maxLength={500} rows={2} value={draft.notes} onChange={(event) => setDraft((old) => old ? { ...old, notes: event.target.value } : old)} className="mt-1 w-full resize-y rounded border border-[var(--border-default)] bg-[var(--bg-base)] px-2.5 py-2 text-xs text-[var(--text-primary)] outline-none focus:border-[var(--accent-soft)]" />
              </label>
              <div className="mt-4 flex items-center justify-between gap-2">
                {draft.id ? <Button type="button" variant="danger" size="sm" onClick={() => setConfirmDelete(true)} disabled={saving}><Trash2 className="size-3.5" />Delete</Button> : <span className="text-[10px] text-[var(--text-muted)]">Asia/Jakarta · WIB</span>}
                <Button type="submit" variant="primary" size="sm" disabled={saving || !draft.title.trim()}>{saving ? <LoaderCircle className="size-3.5 animate-spin" /> : <Check className="size-3.5" />}{saving ? "Saving" : "Save event"}</Button>
              </div>
              {confirmDelete && draft.id && (
                <div className="mt-3 rounded-md border border-[var(--status-danger)]/35 bg-[var(--status-danger-bg)] p-2.5" role="alertdialog" aria-label="Confirm calendar event deletion">
                  <p className="text-[11px] leading-relaxed text-[var(--text-primary)]">
                    Delete {selectedEvent?.occurrenceStart && editScope === "occurrence" ? "this occurrence" : draft.recurrenceRule ? "the entire series" : "this event"}? A linked PocketDock task will remain.
                  </p>
                  <div className="mt-2 flex justify-end gap-2">
                    <Button type="button" size="sm" variant="ghost" onClick={() => setConfirmDelete(false)} disabled={saving}>Keep</Button>
                    <Button type="button" size="sm" variant="danger" onClick={() => void handleDelete()} disabled={saving}>{saving ? <LoaderCircle className="size-3.5 animate-spin" /> : <Trash2 className="size-3.5" />}Confirm delete</Button>
                  </div>
                </div>
              )}
              {selectedEvent?.task && <Button type="button" variant="ghost" className="mt-2 w-full" onClick={() => void handleCompleteTask()} disabled={saving}><Check className="size-3.5" />Mark linked task done</Button>}
            </form>
          ) : selectedEvent ? (
            <div className="rounded-lg border border-[var(--border-default)] bg-[var(--surface-1)] p-3.5">
              <div className="flex items-start justify-between gap-2">
                <div><Badge variant={selectedEvent.source === "google" || selectedEvent.source === "system" ? "neutral" : selectedEvent.source === "task" ? "warning" : selectedEvent.source === "campus" ? "success" : "accent"}>{selectedEvent.source === "task" ? "PocketDock task" : selectedEvent.source === "google" ? selectedEvent.accountLabel || "Google Calendar" : selectedEvent.source === "campus" ? "Campus schedule" : selectedEvent.source === "system" ? "AOI system schedule" : "AOI event"}</Badge>
                  <h4 className="mt-2 text-sm font-medium text-[var(--text-primary)]">{selectedEvent.title}</h4>
                </div>
                <button type="button" aria-label="Close event details" onClick={() => setSelectedEvent(null)} className="rounded p-1 text-[var(--text-muted)] hover:bg-[var(--surface-2)]"><X className="size-4" /></button>
              </div>
              <p className="mt-2 inline-flex items-center gap-1.5 text-xs text-[var(--text-secondary)]"><Clock3 className="size-3.5" />{formatEventDate(selectedEvent.start, selectedEvent.allDay)}</p>
              {selectedEvent.calendarName && <p className="mt-2 text-[11px] text-[var(--text-muted)]">{selectedEvent.calendarName}</p>}
              {selectedEvent.scheduleDetail && <p className="mt-2 text-[11px] leading-relaxed text-[var(--text-muted)]">{selectedEvent.scheduleDetail}</p>}
              {selectedEvent.stale && <p className="mt-2 rounded border border-[var(--status-warning)]/25 bg-[var(--status-warning-bg)] px-2 py-1.5 text-[10px] leading-relaxed text-amber-200">Cached Google event may be out of date{selectedEvent.lastSyncAt ? ` · last sync ${DateTime.fromISO(selectedEvent.lastSyncAt).setZone(TIMEZONE).toFormat("d LLL, HH:mm")} WIB` : " · not synced yet"}.</p>}
              {selectedEvent.recurrenceRule && <p className="mt-2 text-[11px] text-[var(--text-muted)]">Repeats · {selectedEvent.recurrenceRule.replaceAll(";", " · ").replace("FREQ=", "").toLowerCase()}</p>}
              {selectedEvent.notes && <p className="mt-3 border-t border-[var(--border-subtle)] pt-3 text-xs leading-relaxed text-[var(--text-secondary)]">{selectedEvent.notes}</p>}
              {selectedEvent.readOnly && <p className="mt-3 flex items-start gap-1.5 rounded border border-[var(--border-subtle)] bg-[var(--bg-base)] p-2 text-[10px] leading-relaxed text-[var(--text-muted)]"><CircleAlert className="mt-0.5 size-3 shrink-0" />{selectedEvent.source === "system" ? "This AOI-managed schedule is read-only here. Use Schedules & logs to inspect its run history." : "This calendar is read-only in AOI. Edit the event in its source calendar."}</p>}
              {selectedEvent.url && <a href={selectedEvent.url} target="_blank" rel="noreferrer" className="mt-3 inline-flex min-h-8 items-center gap-1.5 text-xs text-[var(--accent-soft)] hover:text-[var(--text-primary)]"><ExternalLink className="size-3.5" />Open source event</a>}
              <div className="mt-4 flex flex-wrap gap-2">
                {selectedEvent.source === "aoi" && !selectedEvent.readOnly && <Button size="sm" variant="secondary" onClick={() => setDraft((old) => old || newDraft())}>Edit</Button>}
                {selectedEvent.task && <Button size="sm" variant="accent" onClick={() => void handleCompleteTask()} disabled={saving}><Check className="size-3.5" />Mark task done</Button>}
              </div>
            </div>
          ) : (
            <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3.5">
              <div className="flex items-center justify-between gap-2">
                <div><p className="font-mono text-[9px] uppercase tracking-[0.16em] text-[var(--text-muted)]">Unscheduled</p><h4 className="mt-1 text-sm font-medium text-[var(--text-primary)]">Tasks to place</h4></div>
                <Badge>{unscheduledTasks.length}</Badge>
              </div>
              {unscheduledTasks.length ? (
                <ul className="mt-3 divide-y divide-[var(--border-subtle)]">
                  {unscheduledTasks.slice(0, 8).map((task) => (
                    <li key={task.id} className="flex items-center justify-between gap-2 py-2.5 first:pt-0 last:pb-0">
                      <span className="min-w-0 text-xs leading-snug text-[var(--text-secondary)]">{task.title}</span>
                      <button type="button" onClick={() => scheduleTask(task)} className="inline-flex min-h-8 shrink-0 items-center gap-1 rounded border border-[var(--border-default)] px-2 text-[10px] text-[var(--text-primary)] hover:border-[var(--accent-soft)] hover:text-[var(--accent-soft)]"><CalendarDays className="size-3" />Schedule</button>
                    </li>
                  ))}
                </ul>
              ) : <p className="mt-3 text-xs text-[var(--text-muted)]">All open tasks have a due date or a time block.</p>}
              <p className="mt-3 border-t border-[var(--border-subtle)] pt-2 text-[10px] leading-relaxed text-[var(--text-muted)]">Task updates write through to {taskSourceLabel}.</p>
            </div>
          )}

          <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)] px-3.5 py-2.5">
            <div className="flex items-center justify-between gap-2 text-xs">
              <span className="font-medium text-[var(--text-primary)]">PocketDock Calendar</span>
              <Badge variant="success">Active</Badge>
            </div>
            <p className="mt-1 text-[10px] text-[var(--text-muted)]">First-party AOI calendar active — no external calendar required.</p>
          </div>

          <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)]">
            <button type="button" className="flex min-h-10 w-full items-center justify-between px-3.5 text-left" aria-expanded={googlePanelOpen} onClick={() => setGooglePanelOpen((open) => !open)}>
              <span className="flex items-center gap-2 text-xs font-medium text-[var(--text-primary)]">
                <ArrowDownUp className="size-3.5 text-[var(--text-muted)]" />
                Google Calendar <Badge variant="neutral">read-only</Badge>
                <span className="text-[10px] font-normal text-[var(--text-muted)]">
                  {currentAccount?.connected && currentAccount.calendar_access ? "Optional · Connected" : "Optional · Not connected"}
                </span>
              </span>
              {googlePanelOpen ? <ChevronUp className="size-3.5 text-[var(--text-muted)]" /> : <ChevronDown className="size-3.5 text-[var(--text-muted)]" />}
            </button>
            {googlePanelOpen && <div className="space-y-3 border-t border-[var(--border-subtle)] px-3.5 py-3">
              <label className="block text-[10px] text-[var(--text-muted)]">Google account
                <select value={googleAccountKey} onChange={(event) => setGoogleAccountKey(event.target.value)} className="mt-1 h-9 w-full rounded border border-[var(--border-default)] bg-[var(--bg-base)] px-2 text-xs text-[var(--text-primary)] outline-none focus:border-[var(--accent-soft)]">
                  {accounts.map((account) => <option key={account.account_key} value={account.account_key}>{account.label}{account.account_key === "college_workspace" ? " · academic" : ""}</option>)}
                </select>
              </label>
              {!currentAccount?.connected || !currentAccount.calendar_access ? (
                <div className="rounded border border-[var(--border-subtle)] bg-[var(--bg-base)] p-2.5">
                  <p className="text-[11px] leading-relaxed text-[var(--text-secondary)]">{currentAccount?.connected ? "This account needs read-only calendar access." : "Connect an account to import selected calendars."}</p>
                  <Button size="sm" className="mt-2 w-full" onClick={() => void reconnectGoogle(googleAccountKey)} disabled={googleBusy}>Authorize read-only access</Button>
                </div>
              ) : <>
                {googleBusy && googleCalendars.length === 0 ? <div className="flex items-center gap-2 py-2 text-xs text-[var(--text-muted)]"><LoaderCircle className="size-3.5 animate-spin" />Loading calendars…</div> : <>
                  <div className="max-h-44 space-y-1 overflow-auto pr-1">
                    {googleCalendars.map((calendar) => <label key={calendar.id} className="flex min-h-8 items-center gap-2 text-[11px] text-[var(--text-secondary)]">
                      <input type="checkbox" checked={calendar.selected} onChange={(event) => setGoogleCalendars((old) => old.map((item) => item.id === calendar.id ? { ...item, selected: event.target.checked } : item))} className="size-3.5 accent-blue-500" />
                      <span className="min-w-0 flex-1 truncate">{calendar.name}{calendar.primary_calendar ? " · primary" : ""}</span>
                    </label>)}
                    {!googleCalendars.length && <p className="text-[11px] text-[var(--text-muted)]">No calendars found for this account.</p>}
                  </div>
                  <div className="flex items-center justify-between gap-2 text-[10px] text-[var(--text-muted)]"><span>{selectedCalendarCount} selected</span><span>{statusAccount?.calendars.find((item) => item.selected)?.last_sync_at ? "Last sync " + DateTime.fromISO(statusAccount.calendars.find((item) => item.selected)?.last_sync_at || "").setZone(TIMEZONE).toFormat("d LLL, HH:mm") + " WIB" : "Not synced yet"}</span></div>
                  <Button size="sm" variant="accent" className="w-full" onClick={() => void refreshGoogle()} disabled={googleBusy || selectedCalendarCount === 0}><RefreshCw className={googleBusy ? "size-3.5 animate-spin" : "size-3.5"} />Save selection &amp; sync</Button>
                </>}
              </>}
              {googleError && <p role="status" className="text-[10px] leading-relaxed text-amber-200">{googleError}</p>}
              {currentAccount?.last_error && <p className="text-[10px] text-[var(--text-muted)]">Google account: {currentAccount.last_error}</p>}
              <p className="text-[10px] leading-relaxed text-[var(--text-muted)]">Events and updates sync into AOI. AOI never writes to Google Calendar.</p>
            </div>}
          </div>

          <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3.5">
            <div className="flex items-start justify-between gap-3">
              <div><p className="font-mono text-[9px] uppercase tracking-[0.16em] text-[var(--text-muted)]">External calendar apps</p><h4 className="mt-1 text-xs font-medium text-[var(--text-primary)]">Private subscription feed</h4></div>
              <Link2 className="size-4 text-[var(--text-muted)]" />
            </div>
            <p className="mt-2 text-[10px] leading-relaxed text-[var(--text-muted)]">Feed includes event titles and times. Private notes and task notes are excluded.</p>
            {feedUrl ? <>
              <input readOnly value={feedUrl} className="mt-2 h-8 w-full select-all rounded border border-[var(--border-default)] bg-[var(--bg-base)] px-2 text-[10px] text-[var(--text-secondary)]" aria-label="Private calendar feed URL" />
              {confirmRevokeFeed ? (
                <div className="mt-2 rounded-md border border-[var(--status-danger)]/35 bg-[var(--status-danger-bg)] p-2.5" role="alertdialog" aria-label="Confirm private feed revocation">
                  <p className="text-[11px] leading-relaxed text-[var(--text-primary)]">Revoke this subscription link? Calendar apps using it will stop receiving updates.</p>
                  <div className="mt-2 flex justify-end gap-2">
                    <Button size="sm" variant="ghost" onClick={() => setConfirmRevokeFeed(false)} disabled={feedBusy}>Keep link</Button>
                    <Button size="sm" variant="danger" onClick={() => void revokeFeed()} disabled={feedBusy}>{feedBusy ? <LoaderCircle className="size-3.5 animate-spin" /> : <Trash2 className="size-3.5" />}Revoke feed</Button>
                  </div>
                </div>
              ) : (
                <div className="mt-2 flex gap-2"><Button size="sm" className="flex-1" onClick={() => void copyFeed()}>{feedCopied ? <Check className="size-3.5" /> : <Link2 className="size-3.5" />}{feedCopied ? "Copied" : "Copy URL"}</Button><Button size="sm" variant="danger" onClick={() => setConfirmRevokeFeed(true)} disabled={feedBusy}><Trash2 className="size-3.5" />Revoke</Button></div>
              )}
            </> : <Button size="sm" className="mt-3 w-full" onClick={() => void startFeed()} disabled={feedBusy}>{feedBusy ? <LoaderCircle className="size-3.5 animate-spin" /> : <Link2 className="size-3.5" />}Create private feed link</Button>}
          </div>
        </aside>
      </div>
    </section>
  );
}

export default AdvancedCalendarView;
