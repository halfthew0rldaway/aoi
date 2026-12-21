import * as React from "react";
import {
  Activity,
  AlertTriangle,
  Bell,
  BellRing,
  Bookmark,
  Calendar,
  CalendarClock,
  Check,
  CheckCircle2,
  Clock,
  CloudRain,
  Inbox,
  Keyboard,
  Link2,
  Newspaper,
  Pause,
  PhoneCall,
  Play,
  Plus,
  RefreshCw,
  Repeat,
  RotateCcw,
  Search,
  Settings2,
  SkipForward,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";

import { PaginationControls } from "@/components/ui/pagination-controls";
import { ApiAuthError, nexusApi } from "@/lib/api";
import { livingApi } from "@/lib/livingApi";
import { cn } from "@/lib/utils";
import type { ReminderSyncController } from "@/hooks/useReminderSync";
import type {
  CanonicalReminder,
  ReminderBlockingStatus,
  ReminderChannel,
  ReminderEscalationPreviewResponse,
  ReminderEscalationStep,
  ReminderParseNLResponse,
  ReminderPriority,
  ReminderSavedView,
  ReminderViewFilter,
} from "@/types/nexus";
import { ReminderBriefingsPanel } from "./ReminderBriefingsPanel";
import { ReminderCalendarPanel } from "./ReminderCalendarPanel";
import { ReminderConditionsPanel } from "./ReminderConditionsPanel";
import { ReminderDiagnosticsPanel } from "./ReminderDiagnosticsPanel";
import { ReminderInboxPanel } from "./ReminderInboxPanel";
import { ReminderSettingsPanel } from "./ReminderSettingsPanel";
import { ReminderTimelineView } from "./ReminderTimelineView";

export interface ReminderCenterViewProps {
  reminderSync: ReminderSyncController;
  onAuthRequired: () => void;
  onTasksChanged?: () => void;
}

type CenterTab = "queue" | "timeline" | "calendar" | "inbox" | "conditions" | "briefings" | "settings" | "diagnostics";

const VIEW_TABS: readonly { id: ReminderViewFilter; label: string }[] = [
  { id: "all", label: "All" },
  { id: "upcoming", label: "Upcoming" },
  { id: "due", label: "Due" },
  { id: "overdue", label: "Overdue" },
  { id: "snoozed", label: "Snoozed" },
  { id: "recurring", label: "Recurring" },
  { id: "completed", label: "Completed" },
  { id: "failed", label: "Failed" },
  { id: "history", label: "History" },
];

const CATEGORY_OPTIONS = [
  { id: "personal", label: "Personal", bar: "bg-[var(--memphis-teal)]" },
  { id: "wake_up", label: "Wake-Up", bar: "bg-[var(--memphis-mustard)]" },
  { id: "academic", label: "Academic", bar: "bg-[var(--memphis-lavender)]" },
  { id: "work", label: "Work", bar: "bg-[var(--memphis-cobalt)]" },
  { id: "deadlines", label: "Deadlines", bar: "bg-[var(--memphis-coral)]" },
  { id: "finance", label: "Finance", bar: "bg-[var(--memphis-mustard)]" },
  { id: "appointments", label: "Appointments", bar: "bg-[var(--memphis-cobalt)]" },
  { id: "health_habits", label: "Health & Habits", bar: "bg-[var(--memphis-mint)]" },
  { id: "travel_commute", label: "Travel & Commute", bar: "bg-[var(--memphis-teal)]" },
  { id: "conditional", label: "Conditional", bar: "bg-[var(--memphis-lavender)]" },
  { id: "emergency", label: "Emergency", bar: "bg-[var(--memphis-coral)]" },
] as const;

const PRIORITY_BADGE: Record<ReminderPriority, string> = {
  critical: "bg-[var(--memphis-coral)] text-white",
  urgent: "bg-[var(--memphis-mustard)] text-[#171717]",
  high: "bg-[var(--memphis-cobalt)] text-white",
  normal: "bg-[var(--surface-2)] text-[var(--text-primary)]",
  low: "bg-[var(--surface-2)] text-[var(--text-secondary)]",
};

const STATE_BADGE: Record<string, string> = {
  draft: "bg-[var(--surface-2)] text-[var(--text-secondary)] border-dashed",
  scheduled: "bg-[var(--memphis-cobalt)] text-white",
  due: "bg-[var(--memphis-mustard)] text-[#171717]",
  notification_pending: "bg-[var(--memphis-mustard)] text-[#171717]",
  notified: "bg-[var(--memphis-mustard)] text-[#171717]",
  escalating: "bg-[var(--memphis-coral)] text-white",
  snoozed: "bg-[var(--memphis-lavender)] text-[#171717]",
  acknowledged: "bg-[var(--memphis-mint)] text-[#171717]",
  completed: "bg-[var(--memphis-teal)] text-[#171717]",
  partially_delivered: "bg-[var(--memphis-mustard)] text-[#171717]",
  delivery_failed: "bg-[var(--memphis-coral)] text-white",
  cancelled: "bg-[var(--surface-2)] text-[var(--text-muted)] line-through",
  expired: "bg-[var(--surface-2)] text-[var(--text-muted)]",
};

const RECURRENCE_PRESETS = [
  { value: "", label: "One-time (no repeat)" },
  { value: "FREQ=DAILY", label: "Daily" },
  { value: "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR", label: "Weekdays (Mon–Fri)" },
  { value: "FREQ=WEEKLY;BYDAY=SA,SU", label: "Weekends (Sat–Sun)" },
  { value: "FREQ=WEEKLY;BYDAY=MO", label: "Weekly (Mon)" },
  { value: "FREQ=WEEKLY;BYDAY=MO,TH", label: "Mon & Thu" },
  { value: "FREQ=WEEKLY;INTERVAL=2", label: "Biweekly" },
  { value: "FREQ=MONTHLY", label: "Monthly" },
] as const;

const WAKE_UP_ESCALATION_PRESET: ReminderEscalationStep[] = [
  { delay_min: 0, channel: "telegram", require_ack: true },
  { delay_min: 3, channel: "desktop", require_ack: true },
  { delay_min: 5, channel: "phone_call", require_ack: true, ring_duration_sec: 15 },
  { delay_min: 10, channel: "telegram", require_ack: false },
];

function toDatetimeLocalValue(ms: number | null | undefined, preserveEmpty = false): string {
  if (ms == null) {
    if (preserveEmpty) return "";
    ms = Date.now() + 3600_000;
  }
  const d = new Date(ms);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function fmtWhen(ms: number | null | undefined): string {
  if (!ms) return "Unscheduled";
  try {
    return new Date(ms).toLocaleString(undefined, {
      weekday: "short",
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return String(ms);
  }
}

export function ReminderCenterView({
  reminderSync,
  onAuthRequired,
  onTasksChanged,
}: ReminderCenterViewProps) {
  const [centerTab, setCenterTab] = React.useState<CenterTab>("queue");

  // Queue filters & pagination
  const [viewFilter, setViewFilter] = React.useState<ReminderViewFilter>("all");
  const [searchQuery, setSearchQuery] = React.useState("");
  const [categoryFilter, setCategoryFilter] = React.useState("");
  const [priorityFilter, setPriorityFilter] = React.useState("");
  const [channelFilter, setChannelFilter] = React.useState("");
  const [page, setPage] = React.useState(1);
  const [pagedItems, setPagedItems] = React.useState<CanonicalReminder[]>([]);
  const [totalItems, setTotalItems] = React.useState(0);
  const [viewCounts, setViewCounts] = React.useState(reminderSync.counts);
  const [listLoading, setListLoading] = React.useState(false);

  // Selection & bulk actions
  const [selectedIds, setSelectedIds] = React.useState<Set<string>>(() => new Set());
  const [bulkBusy, setBulkBusy] = React.useState(false);
  const [confirmBulkCancel, setConfirmBulkCancel] = React.useState(false);
  const [confirmCancelTarget, setConfirmCancelTarget] = React.useState<CanonicalReminder | null>(null);
  const rightPaneRef = React.useRef<HTMLElement | null>(null);
  const searchInputRef = React.useRef<HTMLInputElement | null>(null);
  const [savedViews, setSavedViews] = React.useState<ReminderSavedView[]>([]);
  const [newViewName, setNewViewName] = React.useState("");
  const [showPinInput, setShowPinInput] = React.useState(false);
  const [showShortcutHelp, setShowShortcutHelp] = React.useState(false);
  const [blockingStatus, setBlockingStatus] = React.useState<ReminderBlockingStatus | null>(null);
  const [newCheckItem, setNewCheckItem] = React.useState("");

  // Right pane: Composer vs Inspector
  const [rightMode, setRightMode] = React.useState<"compose" | "inspect">("compose");
  const [selectedReminder, setSelectedReminder] = React.useState<CanonicalReminder | null>(null);
  const [detailLoading, setDetailLoading] = React.useState(false);
  const [actionBusyId, setActionBusyId] = React.useState<string | null>(null);
  const [banner, setBanner] = React.useState<{ tone: "ok" | "warn" | "error"; text: string } | null>(null);

  // NL Quick-Add state
  const [nlText, setNlText] = React.useState("");
  const [nlThreadId] = React.useState(() => `web-rem-${Math.random().toString(36).slice(2, 10)}`);
  const [nlPreview, setNlPreview] = React.useState<ReminderParseNLResponse | null>(null);
  const [nlBusy, setNlBusy] = React.useState(false);

  // Structured Composer / Edit form state
  const [editingId, setEditingId] = React.useState<string | null>(null);
  const [editingRev, setEditingRev] = React.useState<number | undefined>(undefined);
  const [formTitle, setFormTitle] = React.useState("");
  const [formDesc, setFormDesc] = React.useState("");
  const [formWhen, setFormWhen] = React.useState(() => toDatetimeLocalValue(Date.now() + 3600_000));
  const [formCategory, setFormCategory] = React.useState("personal");
  const [formPriority, setFormPriority] = React.useState<ReminderPriority>("normal");
  const [formRrule, setFormRrule] = React.useState("");
  const [formChannels, setFormChannels] = React.useState<ReminderChannel[]>(["telegram", "desktop", "web"]);
  const [formAckRequired, setFormAckRequired] = React.useState(false);
  const [formAllowCall, setFormAllowCall] = React.useState(false);
  const [formEscalation, setFormEscalation] = React.useState<ReminderEscalationStep[]>([]);
  const [escPreview, setEscPreview] = React.useState<ReminderEscalationPreviewResponse | null>(null);
  const [formSubmitting, setFormSubmitting] = React.useState(false);

  const PAGE_SIZE = 8;

  const fetchList = React.useCallback(async () => {
    setListLoading(true);
    try {
      const res = await nexusApi.fetchReminders({
        view: viewFilter,
        category: categoryFilter || undefined,
        priority: priorityFilter || undefined,
        channel: channelFilter || undefined,
        q: searchQuery.trim() || undefined,
        page,
        page_size: PAGE_SIZE,
      });
      setPagedItems(res.items);
      setTotalItems(res.total);
      setViewCounts(res.counts);
      if (res.total_pages >= 1 && page > res.total_pages) {
        setPage(res.total_pages);
      }
    } catch (err) {
      if (err instanceof ApiAuthError) {
        onAuthRequired();
      } else {
        setBanner({ tone: "error", text: err instanceof Error ? err.message : "Failed to fetch reminders." });
      }
    } finally {
      setListLoading(false);
    }
  }, [viewFilter, categoryFilter, priorityFilter, channelFilter, searchQuery, page, onAuthRequired]);

  React.useEffect(() => {
    if (centerTab === "queue") {
      void fetchList();
    }
  }, [centerTab, fetchList, reminderSync.latestSeq]);

  React.useEffect(() => {
    setPage(1);
    setSelectedIds(new Set());
    setConfirmBulkCancel(false);
  }, [viewFilter, categoryFilter, priorityFilter, channelFilter, searchQuery]);

  React.useEffect(() => {
    setSelectedIds(new Set());
    setConfirmBulkCancel(false);
  }, [page]);

  // Clear stale escalation preview whenever timing, steps, phone toggle, priority, or category changes
  React.useEffect(() => {
    setEscPreview(null);
  }, [formWhen, formEscalation, formAllowCall, formPriority, formCategory]);

  const loadDetail = React.useCallback(
    async (id: string) => {
      setDetailLoading(true);
      try {
        const [res, blkRes] = await Promise.all([
          nexusApi.fetchReminderDetail(id),
          nexusApi.fetchReminderDependencies(id).catch(() => null),
        ]);
        setSelectedReminder(res.reminder);
        setBlockingStatus(blkRes);
        setRightMode("inspect");
      } catch (err) {
        if (err instanceof ApiAuthError) onAuthRequired();
      } finally {
        setDetailLoading(false);
      }
    },
    [onAuthRequired],
  );

  // Load saved filter presets (Phase N6)
  const loadSavedViews = React.useCallback(async () => {
    try {
      const res = await nexusApi.fetchSavedReminderViews();
      setSavedViews(res.views || []);
    } catch {
      // Optional; ignore gracefully if unavailable in mocked test setups
    }
  }, []);

  React.useEffect(() => {
    void loadSavedViews();
  }, [loadSavedViews]);

  // Web presence focus heartbeat (Phase N5)
  React.useEffect(() => {
    const clientId = nlThreadId;
    const ping = (focused: boolean) => {
      if (typeof nexusApi.sendReminderPresence !== "function") return;
      void nexusApi.sendReminderPresence({ channel: "web", client_id: clientId, focused }).catch(() => undefined);
    };
    ping(typeof document === "undefined" ? true : document.visibilityState === "visible");
    const onFocus = () => ping(true);
    const onBlur = () => ping(false);
    const onVis = () => ping(document.visibilityState === "visible");
    window.addEventListener("focus", onFocus);
    window.addEventListener("blur", onBlur);
    document.addEventListener("visibilitychange", onVis);
    return () => {
      window.removeEventListener("focus", onFocus);
      window.removeEventListener("blur", onBlur);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, [nlThreadId]);

  // Keyboard shortcuts (n, /, j/k, a, s, d, ?) strictly ignored inside editable inputs
  React.useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const tag = target?.tagName?.toLowerCase();
      if (tag === "input" || tag === "textarea" || tag === "select" || target?.isContentEditable) {
        return;
      }
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "?") {
        e.preventDefault();
        setShowShortcutHelp((v) => !v);
      } else if (e.key === "Escape" && showShortcutHelp) {
        setShowShortcutHelp(false);
      } else if (e.key === "n" && centerTab === "queue") {
        e.preventDefault();
        resetComposer();
      } else if (e.key === "/" && centerTab === "queue") {
        e.preventDefault();
        searchInputRef.current?.focus();
      } else if ((e.key === "j" || e.key === "k") && centerTab === "queue" && pagedItems.length > 0) {
        e.preventDefault();
        const curIdx = selectedReminder ? pagedItems.findIndex((x) => x.id === selectedReminder.id) : -1;
        const nextIdx =
          e.key === "j"
            ? Math.min(pagedItems.length - 1, curIdx + 1)
            : Math.max(0, curIdx <= 0 ? 0 : curIdx - 1);
        void loadDetail(pagedItems[nextIdx].id);
      } else if (selectedReminder && centerTab === "queue") {
        if (e.key === "a") {
          e.preventDefault();
          void runItemAction(selectedReminder, "ack");
        } else if (e.key === "s") {
          e.preventDefault();
          void runItemAction(selectedReminder, "snooze");
        } else if (e.key === "d") {
          e.preventDefault();
          void runItemAction(selectedReminder, "complete");
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  });

  const handleSaveCurrentView = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newViewName.trim()) return;
    try {
      await nexusApi.upsertSavedReminderView({
        name: newViewName.trim(),
        filters: {
          view: viewFilter,
          category: categoryFilter || undefined,
          priority: priorityFilter || undefined,
          channel: channelFilter || undefined,
          q: searchQuery.trim() || undefined,
        },
      });
      setNewViewName("");
      setShowPinInput(false);
      await loadSavedViews();
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
    }
  };

  const applySavedView = (v: ReminderSavedView) => {
    setViewFilter(v.filters.view || "all");
    setCategoryFilter(v.filters.category || "");
    setPriorityFilter(v.filters.priority || "");
    setChannelFilter(v.filters.channel || "");
    setSearchQuery(v.filters.q || "");
  };

  const handleDeleteSavedView = async (id: string) => {
    try {
      await nexusApi.deleteSavedReminderView(id);
      await loadSavedViews();
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
    }
  };

  const handleAddChecklistItem = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedReminder || !newCheckItem.trim()) return;
    try {
      await nexusApi.toggleReminderChecklist(selectedReminder.id, { label: newCheckItem.trim() });
      setNewCheckItem("");
      await loadDetail(selectedReminder.id);
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
    }
  };

  const handleToggleChecklistItem = async (itemId: string, done: boolean) => {
    if (!selectedReminder) return;
    try {
      await nexusApi.toggleReminderChecklist(selectedReminder.id, { item_id: itemId, done: !done });
      await loadDetail(selectedReminder.id);
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
    }
  };

  // Auto-refresh open Inspector whenever SSE sync advances
  const inspectedId = rightMode === "inspect" ? selectedReminder?.id ?? null : null;
  React.useEffect(() => {
    if (centerTab === "queue" && inspectedId && reminderSync.latestSeq > 0) {
      void loadDetail(inspectedId);
    }
  }, [centerTab, inspectedId, reminderSync.latestSeq, loadDetail]);

  const resetComposer = () => {
    setEditingId(null);
    setEditingRev(undefined);
    setFormTitle("");
    setFormDesc("");
    setFormWhen(toDatetimeLocalValue(Date.now() + 3600_000));
    setFormCategory("personal");
    setFormPriority("normal");
    setFormRrule("");
    setFormChannels(["telegram", "desktop", "web"]);
    setFormAckRequired(false);
    setFormAllowCall(false);
    setFormEscalation([]);
    setEscPreview(null);
    setRightMode("compose");
  };

  const loadIntoEditor = (rem: CanonicalReminder) => {
    setEditingId(rem.id);
    setEditingRev(rem.revision);
    setFormTitle(rem.title);
    setFormDesc(rem.description || "");
    setFormWhen(toDatetimeLocalValue(rem.scheduled_at_ms, true));
    setFormCategory(rem.category || "personal");
    setFormPriority(rem.priority);
    setFormRrule(rem.rrule || "");
    setFormChannels(rem.channels.length ? rem.channels : ["telegram", "desktop", "web"]);
    setFormAckRequired(rem.ack_required);
    setFormAllowCall(rem.allow_phone_call);
    setFormEscalation(rem.escalation_policy || []);
    setEscPreview(null);
    setRightMode("compose");
    if (typeof window !== "undefined" && window.innerWidth < 1024) {
      rightPaneRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  };

  const handleNLSubmit = async (execute: boolean) => {
    if (!nlText.trim()) return;
    setNlBusy(true);
    setBanner(null);
    try {
      const res = await nexusApi.parseReminderNL({
        text: nlText.trim(),
        thread_id: nlThreadId,
        execute,
      });
      setNlPreview(res);
      if (execute && !res.needs_clarification) {
        setNlText("");
        setBanner({
          tone: res.phone_call_warning ? "warn" : "ok",
          text: res.phone_call_warning
            ? `${res.conversational_preview} — ${res.phone_call_warning}`
            : res.conversational_preview,
        });
        await Promise.all([fetchList(), reminderSync.refresh()]);
        if (res.reminders[0]) {
          await loadDetail(res.reminders[0].id);
        }
      }
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setBanner({ tone: "error", text: err instanceof Error ? err.message : "NL parse failed." });
    } finally {
      setNlBusy(false);
    }
  };

  const handlePreviewEscalation = async () => {
    if (formEscalation.length === 0) {
      setEscPreview(null);
      return;
    }
    try {
      const ms = formWhen ? new Date(formWhen).getTime() : Date.now();
      const res = await nexusApi.previewReminderEscalation({
        scheduled_at_ms: Number.isFinite(ms) ? ms : Date.now(),
        escalation_policy: formEscalation,
        allow_phone_call: formAllowCall,
        priority: formPriority,
        category: formCategory,
      });
      setEscPreview(res);
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
    }
  };

  const handleComposerSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!formTitle.trim()) return;
    setFormSubmitting(true);
    setBanner(null);
    const parsedMs = formWhen ? new Date(formWhen).getTime() : null;
    try {
      if (editingId) {
        const res = await nexusApi.updateReminder(editingId, {
          expected_revision: editingRev,
          title: formTitle.trim(),
          description: formDesc.trim(),
          scheduled_at_ms: parsedMs,
          category: formCategory,
          priority: formPriority,
          rrule: formRrule || null,
          channels: formChannels,
          escalation_policy: formEscalation,
          allow_phone_call: formAllowCall,
          ack_required: formAckRequired || formEscalation.length > 0,
        });
        if (!res.ok && res.conflict) {
          setBanner({
            tone: "warn",
            text: `Revision conflict: '${res.current.title}' was modified on another device. Loaded latest state.`,
          });
          loadIntoEditor(res.current);
          return;
        }
        if (res.ok) {
          setBanner({ tone: "ok", text: `Updated '${res.reminder.title}' (rev ${res.reminder.revision}).` });
          await Promise.all([fetchList(), reminderSync.refresh(), loadDetail(res.reminder.id)]);
          setEditingId(null);
        }
      } else {
        const res = await nexusApi.createReminder({
          title: formTitle.trim(),
          description: formDesc.trim(),
          scheduled_at_ms: parsedMs,
          category: formCategory,
          priority: formPriority,
          reminder_type: formCategory === "wake_up" ? "wake_up" : formRrule ? "recurring" : "one_time",
          rrule: formRrule || null,
          channels: formChannels,
          escalation_policy: formEscalation,
          allow_phone_call: formAllowCall,
          ack_required: formAckRequired || formEscalation.length > 0,
        });
        setBanner({ tone: "ok", text: `Scheduled '${res.reminder.title}'. Synced to all devices.` });
        resetComposer();
        await Promise.all([fetchList(), reminderSync.refresh(), loadDetail(res.reminder.id)]);
      }
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setBanner({ tone: "error", text: err instanceof Error ? err.message : "Failed to save reminder." });
    } finally {
      setFormSubmitting(false);
    }
  };

  const runItemAction = async (
    rem: CanonicalReminder,
    act: "ack" | "snooze" | "complete" | "cancel" | "retry" | "pause" | "resume" | "skip_next",
    opts?: { minutes?: number; syncTask?: boolean; scope?: "series" | "future" | "single" },
  ) => {
    setActionBusyId(rem.id);
    setBanner(null);
    try {
      if (act === "ack") await nexusApi.ackReminder(rem.id, "web");
      else if (act === "snooze") await nexusApi.snoozeReminder(rem.id, { minutes: opts?.minutes ?? 15 });
      else if (act === "complete") {
        await nexusApi.completeReminder(rem.id, { sync_task: Boolean(opts?.syncTask) });
        if (opts?.syncTask) onTasksChanged?.();
      } else if (act === "cancel") {
        await nexusApi.cancelReminder(rem.id, { scope: opts?.scope ?? "series" });
        setConfirmCancelTarget(null);
      } else if (act === "retry") await nexusApi.retryReminderDelivery(rem.id);
      else await nexusApi.manageReminderRecurrence(rem.id, { action: act });

      await Promise.all([fetchList(), reminderSync.refresh()]);
      if (selectedReminder?.id === rem.id) {
        await loadDetail(rem.id);
      }
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setBanner({ tone: "error", text: err instanceof Error ? err.message : `Action '${act}' failed.` });
    } finally {
      setActionBusyId(null);
    }
  };

  const handleBulk = async (action: "ack" | "snooze" | "complete" | "cancel") => {
    const ids = Array.from(selectedIds);
    if (ids.length === 0) return;
    setBulkBusy(true);
    setBanner(null);
    try {
      const res = await nexusApi.bulkReminderAction({
        reminder_ids: ids,
        action,
        minutes: action === "snooze" ? 15 : undefined,
      });
      setSelectedIds(new Set());
      setBanner({ tone: "ok", text: `Bulk ${action}: ${res.succeeded}/${res.total} reminders updated.` });
      await Promise.all([fetchList(), reminderSync.refresh()]);
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setBanner({ tone: "error", text: err instanceof Error ? err.message : "Bulk action failed." });
    } finally {
      setBulkBusy(false);
    }
  };

  const toggleSelect = (id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const toggleFormChannel = (ch: ReminderChannel) => {
    setFormChannels((prev) => {
      const has = prev.includes(ch);
      if (has && prev.length === 1) return prev;
      return has ? prev.filter((c) => c !== ch) : [...prev, ch];
    });
  };

  const addEscalationStep = () => {
    const lastDelay = formEscalation.length > 0 ? formEscalation[formEscalation.length - 1].delay_min : -3;
    setFormEscalation((prev) => [
      ...prev,
      { delay_min: Math.max(0, lastDelay + 3), channel: "desktop", require_ack: true },
    ]);
  };

  const updateEscalationStep = (idx: number, patch: Partial<ReminderEscalationStep>) => {
    setFormEscalation((prev) => prev.map((step, i) => (i === idx ? { ...step, ...patch } : step)));
  };

  const removeEscalationStep = (idx: number) => {
    setFormEscalation((prev) => prev.filter((_, i) => i !== idx));
  };

  const dueUrgentCount = viewCounts.attention ?? ((viewCounts.due ?? 0) + (viewCounts.overdue ?? 0));

  return (
    <div className="flex h-full min-h-0 w-full flex-1 flex-col bg-[var(--bg-base)] lg:overflow-hidden">
      {/* Pinned Asymmetric Memphis Split Header */}
      <header className="shrink-0 border-b-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)]">
        <div className="grid grid-cols-1 lg:grid-cols-12">
          {/* Left Solid Editorial Plate */}
          <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-5 lg:col-span-8">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="heading-page text-2xl font-normal tracking-tight text-[var(--text-primary)] sm:text-[26px]">
                  Reminder Center
                </h1>
                <span
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-[4px] border-2 border-[var(--memphis-ink-border)] px-2 py-0.5 font-mono text-[10px] font-bold uppercase",
                    reminderSync.status === "live"
                      ? "bg-[var(--memphis-mint)] text-[#171717]"
                      : reminderSync.status === "offline"
                        ? "bg-[var(--memphis-coral)] text-white"
                        : "bg-[var(--surface-2)] text-[var(--text-secondary)]",
                  )}
                >
                  <span
                    className={cn(
                      "size-1.5 rounded-full",
                      reminderSync.status === "live" ? "bg-[#171717]" : "bg-current",
                    )}
                  />
                  <span>
                    {reminderSync.status === "live"
                      ? `Live · #${reminderSync.latestSeq}`
                      : reminderSync.status}
                  </span>
                </span>
                {dueUrgentCount > 0 && (
                  <span className="inline-flex items-center gap-1 rounded-[4px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)] px-2 py-0.5 font-mono text-[10px] font-bold text-white">
                    <BellRing className="size-3" />
                    <span>{dueUrgentCount} need attention</span>
                  </span>
                )}
              </div>
              <p className="mt-0.5 text-xs text-[var(--text-secondary)]">
                One canonical reminder timeline across AOI Web, Friday Chat, PocketDock, Desktop Notch, Telegram &amp; opt-in Flash Phone Ring.
              </p>
            </div>
          </div>

          {/* Right Expressive Memphis Action Zone */}
          <div className="memphis-grid-strip flex flex-wrap items-center justify-between gap-2 border-t-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-4 py-2.5 lg:col-span-4 lg:justify-end lg:border-l-2 lg:border-t-0">
            <button
              type="button"
              onClick={() => setShowShortcutHelp((v) => !v)}
              title="Keyboard shortcuts (?)"
              aria-label="Keyboard shortcuts"
              className="inline-flex size-8 items-center justify-center rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
            >
              <Keyboard className="size-3.5" />
            </button>

            <button
              type="button"
              onClick={() => {
                setCenterTab("queue");
                resetComposer();
              }}
              className="inline-flex h-8 items-center gap-1.5 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)] px-3 font-display text-xs font-bold text-white shadow-[var(--shadow-memphis-xs)] transition-all hover:-translate-x-px hover:-translate-y-px active:translate-x-[1px] active:translate-y-[1px] active:shadow-none"
            >
              <Plus className="size-3.5" />
              <span>New</span>
            </button>
          </div>
        </div>

        {/* Full-Width Single-Row Primary Mode Navigation */}
        <div className="flex items-center overflow-x-auto border-t-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)]/70 px-4 py-1.5 sm:px-5">
          <div role="tablist" aria-label="Reminder center tabs" className="inline-flex gap-1 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-0.5">
            {(
              [
                { id: "queue", label: "Queue", icon: Bell },
                { id: "timeline", label: "Timeline", icon: CalendarClock },
                { id: "calendar", label: "Calendar", icon: Calendar },
                { id: "inbox", label: "Inbox", icon: Inbox },
                { id: "conditions", label: "Conditions", icon: CloudRain },
                { id: "briefings", label: "Briefings", icon: Newspaper },
                { id: "settings", label: "Settings", icon: Settings2 },
                { id: "diagnostics", label: "Diagnostics", icon: Activity },
              ] as const
            ).map((tab) => {
              const Icon = tab.icon;
              const active = centerTab === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => setCenterTab(tab.id)}
                  className={cn(
                    "inline-flex h-7 shrink-0 items-center gap-1.5 rounded-[4px] px-2.5 font-display text-xs font-bold transition-colors",
                    active
                      ? "bg-[var(--memphis-mustard)] text-[#171717]"
                      : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                  )}
                >
                  <Icon className="size-3.5" />
                  <span>{tab.label}</span>
                </button>
              );
            })}
          </div>
        </div>
      </header>

      {/* Keyboard Shortcuts Reference Sheet */}
      {showShortcutHelp && (
        <div
          role="dialog"
          aria-label="Keyboard shortcuts"
          className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-b-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-4 py-2 text-xs"
        >
          <div className="flex flex-wrap items-center gap-3 font-mono text-[11px] text-[var(--text-primary)]">
            <span><kbd className="rounded border border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-1.5 py-0.5">n</kbd> New</span>
            <span><kbd className="rounded border border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-1.5 py-0.5">/</kbd> Search</span>
            <span><kbd className="rounded border border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-1.5 py-0.5">j/k</kbd> Navigate</span>
            <span><kbd className="rounded border border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-1.5 py-0.5">a</kbd> Ack</span>
            <span><kbd className="rounded border border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-1.5 py-0.5">s</kbd> Snooze</span>
            <span><kbd className="rounded border border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-1.5 py-0.5">d</kbd> Done</span>
            <span><kbd className="rounded border border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-1.5 py-0.5">?</kbd> Toggle help</span>
          </div>
          <button
            type="button"
            onClick={() => setShowShortcutHelp(false)}
            className="font-mono text-[11px] underline text-[var(--text-secondary)]"
          >
            Close
          </button>
        </div>
      )}

      {/* Conflict / Action Banner */}
      {(banner || reminderSync.conflictNotice) && (
        <div
          role={banner?.tone === "error" ? "alert" : "status"}
          className={cn(
            "flex shrink-0 items-center justify-between gap-3 border-b-2 border-[var(--memphis-ink-border)] px-4 py-2 text-xs font-medium",
            reminderSync.conflictNotice || banner?.tone === "warn"
              ? "bg-[var(--memphis-mustard)] text-[#171717]"
              : banner?.tone === "error"
                ? "bg-[var(--memphis-coral)] text-white"
                : "bg-[var(--memphis-mint)] text-[#171717]",
          )}
        >
          <span>{reminderSync.conflictNotice ?? banner?.text}</span>
          <button
            type="button"
            onClick={() => {
              setBanner(null);
              reminderSync.clearConflictNotice();
            }}
            className="font-mono text-[11px] underline"
          >
            Dismiss
          </button>
        </div>
      )}

      {/* Active Center Tab */}
      {centerTab === "timeline" ? (
        <ReminderTimelineView
          latestSeq={reminderSync.latestSeq}
          onAuthRequired={onAuthRequired}
          onSelectReminder={(rem) => {
            setCenterTab("queue");
            void loadDetail(rem.id);
          }}
          onQuickAction={async (act, rem) => {
            await runItemAction(rem, act);
          }}
        />
      ) : centerTab === "calendar" ? (
        <ReminderCalendarPanel
          latestSeq={reminderSync.latestSeq}
          onAuthRequired={onAuthRequired}
          onSelectReminder={(rem) => {
            setCenterTab("queue");
            void loadDetail(rem.id);
          }}
          onMutated={async () => {
            await reminderSync.refresh();
          }}
        />
      ) : centerTab === "inbox" ? (
        <ReminderInboxPanel
          onAuthRequired={onAuthRequired}
          onPromoted={async () => {
            await Promise.all([fetchList(), reminderSync.refresh()]);
          }}
        />
      ) : centerTab === "conditions" ? (
        <ReminderConditionsPanel
          onAuthRequired={onAuthRequired}
          onRuleTriggered={async () => {
            await Promise.all([fetchList(), reminderSync.refresh()]);
          }}
        />
      ) : centerTab === "briefings" ? (
        <ReminderBriefingsPanel onAuthRequired={onAuthRequired} />
      ) : centerTab === "settings" ? (
        <ReminderSettingsPanel
          onAuthRequired={onAuthRequired}
          onSettingsSaved={() => void reminderSync.refresh()}
          onPreviewAlert={reminderSync.pushPreviewAlert}
        />
      ) : centerTab === "diagnostics" ? (
        <ReminderDiagnosticsPanel onAuthRequired={onAuthRequired} />
      ) : (
        /* Split-Pane Queue + Composer/Inspector Workspace */
        <div className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-12 lg:overflow-hidden">
          {/* LEFT PANE: Filter Bar, Bulk Bar, Paginated Queue */}
          <section
            aria-label="Reminder queue"
            className="flex min-h-0 flex-col lg:col-span-7 lg:overflow-hidden"
          >
            {/* View Tabs + Search/Filter Toolbar */}
            <div className="shrink-0 space-y-2.5 border-b-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-4 py-3">
              <div className="flex flex-wrap gap-1.5">
                {VIEW_TABS.map((tab) => {
                  const active = viewFilter === tab.id;
                  const cnt = viewCounts[tab.id] ?? 0;
                  return (
                    <button
                      key={tab.id}
                      type="button"
                      onClick={() => setViewFilter(tab.id)}
                      className={cn(
                        "inline-flex h-7 items-center gap-1.5 rounded-[5px] border-2 px-2.5 font-display text-[11.5px] font-semibold transition-all",
                        active
                          ? "border-[var(--memphis-ink-border)] bg-[var(--memphis-cobalt)] text-white shadow-[2px_2px_0_var(--memphis-shadow)]"
                          : "border-[var(--border-default)] bg-[var(--surface-2)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                      )}
                    >
                      <span>{tab.label}</span>
                      <span className="font-mono-tabular text-[10px] opacity-85">{cnt}</span>
                    </button>
                  );
                })}
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <div className="relative min-w-[180px] flex-1">
                  <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
                  <input
                    ref={searchInputRef}
                    type="search"
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    placeholder="Search reminders… (/)"
                    aria-label="Search reminders"
                    className="h-8 w-full rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)] pl-8 pr-2.5 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
                  />
                </div>
                <select
                  aria-label="Filter by category"
                  value={categoryFilter}
                  onChange={(e) => setCategoryFilter(e.target.value)}
                  className="h-8 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)] px-2 font-mono text-[11px] text-[var(--text-primary)]"
                >
                  <option value="">All Categories</option>
                  {CATEGORY_OPTIONS.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.label}
                    </option>
                  ))}
                </select>
                <select
                  aria-label="Filter by priority"
                  value={priorityFilter}
                  onChange={(e) => setPriorityFilter(e.target.value)}
                  className="h-8 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)] px-2 font-mono text-[11px] text-[var(--text-primary)]"
                >
                  <option value="">All Priorities</option>
                  <option value="critical">Critical</option>
                  <option value="urgent">Urgent</option>
                  <option value="high">High</option>
                  <option value="normal">Normal</option>
                  <option value="low">Low</option>
                </select>
                <select
                  aria-label="Filter by channel"
                  value={channelFilter}
                  onChange={(e) => setChannelFilter(e.target.value)}
                  className="h-8 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)] px-2 font-mono text-[11px] text-[var(--text-primary)]"
                >
                  <option value="">All Channels</option>
                  <option value="telegram">Telegram</option>
                  <option value="desktop">Desktop</option>
                  <option value="web">Web</option>
                  <option value="phone_call">Phone Ring</option>
                </select>
                <button
                  type="button"
                  onClick={() => void fetchList()}
                  aria-label="Refresh reminders"
                  className="inline-flex size-8 items-center justify-center rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] text-[var(--text-primary)]"
                >
                  <RefreshCw className={cn("size-3.5", listLoading && "animate-spin")} />
                </button>
              </div>

              {/* Saved Views & Pin Current Filter Strip (Phase N6) */}
              <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                <Bookmark className="size-3 text-[var(--text-muted)]" />
                {savedViews.map((sv) => (
                  <span
                    key={sv.id}
                    className="inline-flex items-center gap-1 rounded-[4px] border border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2 py-0.5 text-[11px]"
                  >
                    <button
                      type="button"
                      onClick={() => applySavedView(sv)}
                      className="font-display font-semibold text-[var(--text-primary)] hover:underline"
                    >
                      {sv.name}
                    </button>
                    <button
                      type="button"
                      aria-label={`Remove saved view ${sv.name}`}
                      onClick={() => void handleDeleteSavedView(sv.id)}
                      className="text-[var(--text-muted)] hover:text-[var(--memphis-coral)]"
                    >
                      <X className="size-2.5" />
                    </button>
                  </span>
                ))}
                {showPinInput ? (
                  <form onSubmit={(e) => void handleSaveCurrentView(e)} className="inline-flex items-center gap-1">
                    <input
                      type="text"
                      value={newViewName}
                      onChange={(e) => setNewViewName(e.target.value)}
                      placeholder="View name…"
                      className="h-6 w-28 rounded border border-[var(--memphis-ink-border)] bg-[var(--bg-base)] px-1.5 text-[11px]"
                    />
                    <button
                      type="submit"
                      className="h-6 rounded border border-[var(--memphis-ink-border)] bg-[var(--memphis-teal)] px-2 font-display text-[10.5px] font-bold text-[#171717]"
                    >
                      Save
                    </button>
                    <button
                      type="button"
                      onClick={() => setShowPinInput(false)}
                      className="text-[11px] text-[var(--text-secondary)]"
                    >
                      Cancel
                    </button>
                  </form>
                ) : (
                  <button
                    type="button"
                    onClick={() => setShowPinInput(true)}
                    className="font-mono text-[10.5px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:underline"
                  >
                    + Pin filter view
                  </button>
                )}
              </div>
            </div>

            {/* Contextual Bulk Action Bar */}
            {selectedIds.size > 0 && (
              <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-4 py-2 text-[#171717]">
                <span className="font-mono text-xs font-bold">{selectedIds.size} selected</span>
                <div className="flex flex-wrap items-center gap-1.5">
                  <button
                    type="button"
                    disabled={bulkBusy}
                    onClick={() => void handleBulk("ack")}
                    className="h-7 rounded-[4px] border-2 border-[#171717] bg-white px-2 font-display text-[11px] font-bold"
                  >
                    Ack All
                  </button>
                  <button
                    type="button"
                    disabled={bulkBusy}
                    onClick={() => void handleBulk("snooze")}
                    className="h-7 rounded-[4px] border-2 border-[#171717] bg-white px-2 font-display text-[11px] font-bold"
                  >
                    Snooze +15m
                  </button>
                  <button
                    type="button"
                    disabled={bulkBusy}
                    onClick={() => void handleBulk("complete")}
                    className="h-7 rounded-[4px] border-2 border-[#171717] bg-[var(--memphis-teal)] px-2 font-display text-[11px] font-bold"
                  >
                    Complete
                  </button>
                  {confirmBulkCancel ? (
                    <span role="alertdialog" aria-label="Confirm bulk cancel" className="inline-flex items-center gap-1">
                      <button
                        type="button"
                        disabled={bulkBusy}
                        onClick={() => {
                          setConfirmBulkCancel(false);
                          void handleBulk("cancel");
                        }}
                        className="h-7 rounded-[4px] border-2 border-[#171717] bg-[var(--memphis-coral)] px-2 font-display text-[11px] font-bold text-white"
                      >
                        Confirm Cancel ({selectedIds.size})
                      </button>
                      <button
                        type="button"
                        onClick={() => setConfirmBulkCancel(false)}
                        className="h-7 rounded-[4px] border-2 border-[#171717] bg-white px-2 font-display text-[11px] font-bold"
                      >
                        Keep
                      </button>
                    </span>
                  ) : (
                    <button
                      type="button"
                      disabled={bulkBusy}
                      onClick={() => setConfirmBulkCancel(true)}
                      className="h-7 rounded-[4px] border-2 border-[#171717] bg-[var(--memphis-coral)] px-2 font-display text-[11px] font-bold text-white"
                    >
                      Cancel
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => setSelectedIds(new Set())}
                    className="ml-1 font-mono text-[11px] underline"
                  >
                    Clear
                  </button>
                </div>
              </div>
            )}

            {/* Independent Bounded Scroll List */}
            <div className="min-h-0 flex-1 overflow-y-auto p-4">
              {pagedItems.length === 0 ? (
                <div className="rounded-[10px] border-2 border-dashed border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-8 text-center">
                  <Bell className="mx-auto size-7 text-[var(--text-muted)]" />
                  <h3 className="mt-2 font-display text-sm font-bold text-[var(--text-primary)]">
                    No reminders in this view
                  </h3>
                  <p className="mt-1 text-xs text-[var(--text-secondary)]">
                    Use Natural Language Quick-Add or the Composer on the right to schedule a reminder.
                  </p>
                </div>
              ) : (
                <div className="space-y-2.5">
                  {pagedItems.map((rem) => {
                    const isSelected = selectedIds.has(rem.id);
                    const isActiveInspect = selectedReminder?.id === rem.id && rightMode === "inspect";
                    const isTerminal = ["acknowledged", "completed", "cancelled", "expired"].includes(rem.lifecycle_state);
                    const catMeta = CATEGORY_OPTIONS.find((c) => c.id === rem.category);
                    const isBusy = actionBusyId === rem.id;

                    return (
                      <article
                        key={rem.id}
                        className={cn(
                          "group relative flex overflow-hidden rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] shadow-[var(--shadow-memphis-xs)] transition-all",
                          isActiveInspect && "ring-2 ring-[var(--memphis-mustard)]",
                        )}
                      >
                        <div className={cn("w-1.5 shrink-0", catMeta?.bar ?? "bg-[var(--memphis-teal)]")} />

                        <div className="flex min-w-0 flex-1 flex-col gap-2 p-3">
                          <div className="flex items-start justify-between gap-2">
                            <div className="flex min-w-0 items-start gap-2.5">
                              <input
                                type="checkbox"
                                aria-label={`Select ${rem.title}`}
                                checked={isSelected}
                                onChange={() => toggleSelect(rem.id)}
                                className="mt-1 size-3.5 shrink-0 accent-[var(--memphis-mustard)]"
                              />
                              <button
                                type="button"
                                onClick={() => void loadDetail(rem.id)}
                                className="min-w-0 text-left"
                              >
                                <div className="flex flex-wrap items-center gap-1.5">
                                  <span
                                    className={cn(
                                      "font-display text-[13.5px] font-bold text-[var(--text-primary)] group-hover:underline",
                                      rem.lifecycle_state === "cancelled" && "line-through opacity-60",
                                    )}
                                  >
                                    {rem.title}
                                  </span>
                                  <span
                                    className={cn(
                                      "rounded-[4px] border border-[var(--memphis-ink-border)] px-1.5 py-0.5 font-mono text-[9.5px] font-bold uppercase",
                                      STATE_BADGE[rem.lifecycle_state] ?? "bg-[var(--surface-2)] text-[var(--text-primary)]",
                                    )}
                                  >
                                    {rem.lifecycle_state.replace("_", " ")}
                                  </span>
                                  <span
                                    className={cn(
                                      "rounded-[4px] border border-[var(--memphis-ink-border)] px-1.5 py-0.5 font-mono text-[9.5px] font-bold uppercase",
                                      PRIORITY_BADGE[rem.priority],
                                    )}
                                  >
                                    {rem.priority}
                                  </span>
                                  {rem.delivery_status &&
                                    !["pending", "delivered", "acknowledged"].includes(rem.delivery_status) && (
                                      <span className="rounded-[4px] border border-[var(--border-default)] bg-[var(--bg-base)] px-1.5 py-0.5 font-mono text-[9.5px] uppercase text-[var(--text-secondary)]">
                                        {rem.delivery_status.replace(/_/g, " ")}
                                      </span>
                                    )}
                                </div>

                                <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-[11px] text-[var(--text-secondary)]">
                                  <span className="inline-flex items-center gap-1">
                                    <Clock className="size-3" />
                                    {fmtWhen(rem.scheduled_at_ms)}
                                  </span>
                                  <span>{catMeta?.label ?? rem.category}</span>
                                  {rem.rrule && (
                                    <span className="inline-flex items-center gap-1 text-[var(--memphis-lavender)]">
                                      <Repeat className="size-3" />
                                      {rem.recurrence_paused ? "Paused" : rem.rrule}
                                    </span>
                                  )}
                                  {rem.allow_phone_call && (
                                    <span className="inline-flex items-center gap-1 font-bold text-[var(--memphis-coral)]">
                                      <PhoneCall className="size-3" />
                                      Flash Ring
                                    </span>
                                  )}
                                  {rem.escalation_policy.length > 0 && (
                                    <span>{rem.escalation_policy.length} esc steps</span>
                                  )}
                                </div>
                              </button>
                            </div>
                          </div>

                          {/* Item-Level Contextual Controls */}
                          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-subtle)] pt-2">
                            <div className="flex flex-wrap items-center gap-1 font-mono text-[10px] text-[var(--text-muted)]">
                              {rem.channels.map((ch) => (
                                <span
                                  key={ch}
                                  className="rounded border border-[var(--border-default)] bg-[var(--bg-base)] px-1.5 py-0.5 uppercase"
                                >
                                  {ch.replace("_", " ")}
                                </span>
                              ))}
                              <span className="ml-1">via {rem.source_interface} · rev {rem.revision}</span>
                            </div>

                            <div className="flex flex-wrap items-center gap-1">
                              <button
                                type="button"
                                disabled={isBusy || isTerminal}
                                title={isTerminal ? "Already resolved" : "Acknowledge & stop escalation"}
                                onClick={() => void runItemAction(rem, "ack")}
                                className="inline-flex h-6 items-center gap-1 rounded-[4px] border border-[var(--memphis-ink-border)] bg-[var(--memphis-mint)] px-2 font-display text-[11px] font-bold text-[#171717] disabled:cursor-not-allowed disabled:opacity-35"
                              >
                                <Check className="size-3" />
                                <span>Ack</span>
                              </button>
                              <button
                                type="button"
                                disabled={isBusy || rem.lifecycle_state === "cancelled" || rem.lifecycle_state === "completed"}
                                onClick={() => void runItemAction(rem, "snooze", { minutes: 15 })}
                                className="inline-flex h-6 items-center gap-1 rounded-[4px] border border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2 font-mono text-[10.5px] font-semibold text-[var(--text-primary)] disabled:cursor-not-allowed disabled:opacity-35"
                              >
                                +15m
                              </button>
                              <button
                                type="button"
                                disabled={isBusy || rem.lifecycle_state === "completed" || rem.lifecycle_state === "cancelled"}
                                onClick={() => void runItemAction(rem, "complete")}
                                className="inline-flex h-6 items-center gap-1 rounded-[4px] border border-[var(--memphis-ink-border)] bg-[var(--memphis-teal)] px-2 font-display text-[11px] font-bold text-[#171717] disabled:cursor-not-allowed disabled:opacity-35"
                              >
                                Done
                              </button>
                              <button
                                type="button"
                                disabled={rem.lifecycle_state === "cancelled"}
                                title={rem.lifecycle_state === "cancelled" ? "Cancelled reminders cannot be edited" : "Edit reminder"}
                                onClick={() => loadIntoEditor(rem)}
                                className="inline-flex h-6 items-center rounded-[4px] border border-[var(--border-default)] bg-[var(--bg-base)] px-2 font-display text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] disabled:cursor-not-allowed disabled:opacity-35"
                              >
                                Edit
                              </button>
                              {(rem.lifecycle_state === "delivery_failed" ||
                                rem.lifecycle_state === "partially_delivered") && (
                                <button
                                  type="button"
                                  disabled={isBusy}
                                  onClick={() => void runItemAction(rem, "retry")}
                                  className="inline-flex h-6 items-center gap-1 rounded-[4px] border border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-2 font-display text-[11px] font-bold text-[#171717]"
                                >
                                  <RotateCcw className="size-3" />
                                  <span>Retry</span>
                                </button>
                              )}
                            </div>
                          </div>
                        </div>
                      </article>
                    );
                  })}
                </div>
              )}
            </div>

            {/* Pinned Queue Pagination Footer */}
            <div className="shrink-0 border-t-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)]">
              <PaginationControls
                page={page}
                pageSize={PAGE_SIZE}
                totalItems={totalItems}
                onPageChange={setPage}
                itemLabel="reminders"
                className="px-4 py-2"
              />
            </div>
          </section>

          {/* RIGHT PANE: Natural Language Quick-Add, Structured Composer & Escalation Builder / Inspector */}
          <aside
            ref={rightPaneRef}
            aria-label="Reminder composer and inspector"
            className="flex min-h-0 flex-col border-t-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] lg:col-span-5 lg:overflow-hidden lg:border-l-2 lg:border-t-0"
          >
            {/* Right Pane Mode Bar */}
            <div className="flex shrink-0 items-center justify-between gap-2 border-b-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-4 py-2">
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => setRightMode("compose")}
                  className={cn(
                    "rounded-[4px] border-2 px-2.5 py-1 font-display text-xs font-bold",
                    rightMode === "compose"
                      ? "border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] text-[#171717]"
                      : "border-transparent text-[var(--text-secondary)]",
                  )}
                >
                  {editingId ? "Edit Reminder" : "Quick-Add & Composer"}
                </button>
                <button
                  type="button"
                  disabled={!selectedReminder}
                  onClick={() => setRightMode("inspect")}
                  className={cn(
                    "rounded-[4px] border-2 px-2.5 py-1 font-display text-xs font-bold disabled:opacity-40",
                    rightMode === "inspect"
                      ? "border-[var(--memphis-ink-border)] bg-[var(--memphis-teal)] text-[#171717]"
                      : "border-transparent text-[var(--text-secondary)]",
                  )}
                >
                  Inspector &amp; History
                </button>
              </div>
              {editingId && (
                <button
                  type="button"
                  onClick={resetComposer}
                  className="inline-flex items-center gap-1 font-mono text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                >
                  <X className="size-3" />
                  Cancel Edit
                </button>
              )}
            </div>

            <div className="min-h-0 flex-1 overflow-y-auto p-4">
              {rightMode === "inspect" && selectedReminder ? (
                <div className="space-y-4">
                  {detailLoading && (
                    <div className="flex items-center gap-2 text-xs text-[var(--text-secondary)]">
                      <RefreshCw className="size-3.5 animate-spin" />
                      Refreshing canonical detail…
                    </div>
                  )}

                  <div className="rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)] p-3.5">
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <h2 className="font-display text-base font-bold text-[var(--text-primary)]">
                          {selectedReminder.title}
                        </h2>
                        <div className="mt-1 font-mono text-[11px] text-[var(--text-secondary)]">
                          ID: {selectedReminder.id} · rev {selectedReminder.revision} · {selectedReminder.timezone}
                        </div>
                      </div>
                      <button
                        type="button"
                        onClick={() => loadIntoEditor(selectedReminder)}
                        className="rounded-[5px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-2.5 py-1 font-display text-xs font-bold text-[#171717]"
                      >
                        Edit
                      </button>
                    </div>

                    {selectedReminder.description && (
                      <p className="mt-2 text-xs text-[var(--text-secondary)]">
                        {selectedReminder.description}
                      </p>
                    )}

                    <div className="mt-3 grid grid-cols-2 gap-2 font-mono text-[11px]">
                      <div>
                        <span className="text-[var(--text-muted)]">State: </span>
                        <span className="font-bold text-[var(--text-primary)]">{selectedReminder.lifecycle_state}</span>
                      </div>
                      <div>
                        <span className="text-[var(--text-muted)]">Delivery: </span>
                        <span className="font-bold text-[var(--text-primary)]">{selectedReminder.delivery_status}</span>
                      </div>
                      <div>
                        <span className="text-[var(--text-muted)]">Scheduled: </span>
                        <span>{fmtWhen(selectedReminder.scheduled_at_ms)}</span>
                      </div>
                      <div>
                        <span className="text-[var(--text-muted)]">Snoozes: </span>
                        <span>{selectedReminder.snooze_count}</span>
                      </div>
                    </div>

                    {/* Lifecycle & Recurrence Controls */}
                    <div className="mt-3 flex flex-wrap gap-1.5 border-t border-[var(--border-subtle)] pt-3">
                      {selectedReminder.rrule && (
                        <>
                          <button
                            type="button"
                            onClick={() =>
                              void runItemAction(
                                selectedReminder,
                                selectedReminder.recurrence_paused ? "resume" : "pause",
                              )
                            }
                            className="inline-flex h-7 items-center gap-1 rounded-[5px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2 font-display text-[11px] font-bold"
                          >
                            {selectedReminder.recurrence_paused ? <Play className="size-3" /> : <Pause className="size-3" />}
                            <span>{selectedReminder.recurrence_paused ? "Resume Series" : "Pause Series"}</span>
                          </button>
                          <button
                            type="button"
                            onClick={() => void runItemAction(selectedReminder, "skip_next")}
                            className="inline-flex h-7 items-center gap-1 rounded-[5px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2 font-display text-[11px] font-bold"
                          >
                            <SkipForward className="size-3" />
                            <span>Skip Next</span>
                          </button>
                        </>
                      )}
                      {selectedReminder.task_id && selectedReminder.lifecycle_state !== "completed" && (
                        <button
                          type="button"
                          onClick={() => void runItemAction(selectedReminder, "complete", { syncTask: true })}
                          className="inline-flex h-7 items-center gap-1 rounded-[5px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-teal)] px-2 font-display text-[11px] font-bold text-[#171717]"
                        >
                          <CheckCircle2 className="size-3" />
                          <span>Complete + PocketDock Task</span>
                        </button>
                      )}
                      {selectedReminder.lifecycle_state !== "cancelled" &&
                        (confirmCancelTarget?.id === selectedReminder.id ? (
                          <div
                            role="alertdialog"
                            aria-label="Confirm cancel reminder"
                            className="flex flex-wrap items-center gap-1.5 rounded-[6px] border-2 border-[var(--memphis-coral)] bg-[var(--surface-2)] px-2 py-1"
                          >
                            {selectedReminder.rrule && (
                              <button
                                type="button"
                                onClick={() => void runItemAction(selectedReminder, "cancel", { scope: "single" })}
                                className="inline-flex h-6 items-center rounded-[4px] border border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-2 font-display text-[10.5px] font-bold text-[#171717]"
                              >
                                Skip This Occurrence
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={() => void runItemAction(selectedReminder, "cancel", { scope: "series" })}
                              className="inline-flex h-6 items-center rounded-[4px] border border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)] px-2 font-display text-[10.5px] font-bold text-white"
                            >
                              {selectedReminder.rrule ? "Cancel Entire Series" : "Confirm Cancel"}
                            </button>
                            <button
                              type="button"
                              onClick={() => setConfirmCancelTarget(null)}
                              className="inline-flex h-6 items-center rounded-[4px] border border-[var(--border-default)] bg-[var(--bg-base)] px-2 font-display text-[10.5px] text-[var(--text-secondary)]"
                            >
                              Keep
                            </button>
                          </div>
                        ) : (
                          <button
                            type="button"
                            onClick={() => setConfirmCancelTarget(selectedReminder)}
                            className="inline-flex h-7 items-center gap-1 rounded-[5px] border-2 border-[var(--memphis-coral)] bg-transparent px-2 font-display text-[11px] font-bold text-[var(--memphis-coral)] hover:bg-[var(--memphis-coral)] hover:text-white"
                          >
                            <Trash2 className="size-3" />
                            <span>Cancel Reminder</span>
                          </button>
                        ))}
                    </div>
                  </div>

                  {/* Per-Reminder Alert Style Override */}
                  <div className="rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)] p-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-display text-xs font-bold uppercase tracking-wider text-[var(--text-primary)]">
                        Alert Style Override
                      </span>
                      <select
                        aria-label="Per-reminder alert motion override"
                        value={
                          String(
                            ((selectedReminder.metadata?.presentation_override as Record<string, unknown> | undefined)?.silent
                              ? "silent"
                              : (selectedReminder.metadata?.presentation_override as Record<string, unknown> | undefined)?.motion_profile) ||
                              "default",
                          )
                        }
                        onChange={(e) => {
                          const v = e.target.value;
                          const payload =
                            v === "silent"
                              ? { silent: true, motion_profile: "fade", sound_cue: "none" }
                              : { silent: false, motion_profile: v, sound_cue: "default" };
                          void livingApi
                            .setReminderPresentation(selectedReminder.id, payload)
                            .then(() => Promise.all([loadDetail(selectedReminder.id), reminderSync.refresh()]))
                            .catch(() => {});
                        }}
                        className="h-7 rounded border border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-2 font-mono text-[10.5px] text-[var(--text-primary)]"
                      >
                        <option value="default">Global default</option>
                        <option value="silent">Silent (no sound, fade)</option>
                        <option value="fade">Subtle fade</option>
                        <option value="slide">Slide</option>
                        <option value="pulse">Pulse</option>
                        <option value="shake_medium">Medium shake (2×)</option>
                        <option value="shake_strong">Strong shake (3×)</option>
                      </select>
                    </div>
                  </div>

                  {/* Phase N2: Blocking Dependencies & Prep Checklist */}
                  <div className="rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)] p-3">
                    <div className="flex items-center justify-between gap-2">
                      <h3 className="inline-flex items-center gap-1.5 font-display text-xs font-bold uppercase tracking-wider text-[var(--text-primary)]">
                        <Link2 className="size-3.5 text-[var(--memphis-cobalt)]" />
                        <span>Dependencies &amp; Prep Checklist</span>
                      </h3>
                      {blockingStatus?.is_blocked && (
                        <span className="rounded-[4px] border border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-1.5 py-0.5 font-mono text-[10px] font-bold text-[#171717]">
                          Waiting on {blockingStatus.blocking_count}
                        </span>
                      )}
                    </div>
                    {blockingStatus && blockingStatus.prerequisites.length > 0 && (
                      <ul className="mt-2 space-y-1 text-xs">
                        {blockingStatus.prerequisites.map((pr) => (
                          <li key={pr.id} className="flex items-center justify-between rounded bg-[var(--surface-2)] px-2 py-1">
                            <span className="truncate text-[var(--text-primary)]">{pr.target_title}</span>
                            <span className="font-mono text-[10px] uppercase text-[var(--text-secondary)]">{pr.status}</span>
                          </li>
                        ))}
                      </ul>
                    )}
                    <div className="mt-2 space-y-1">
                      {(blockingStatus?.checklist || []).map((chk) => (
                        <label key={chk.id} className="flex items-center gap-2 text-xs text-[var(--text-primary)]">
                          <input
                            type="checkbox"
                            checked={chk.done}
                            onChange={() => void handleToggleChecklistItem(chk.id, chk.done)}
                          />
                          <span className={cn(chk.done && "line-through opacity-60")}>{chk.label}</span>
                        </label>
                      ))}
                    </div>
                    <form onSubmit={(e) => void handleAddChecklistItem(e)} className="mt-2 flex gap-1.5">
                      <input
                        type="text"
                        value={newCheckItem}
                        onChange={(e) => setNewCheckItem(e.target.value)}
                        placeholder="Add prep item (e.g. Charger, ID card)…"
                        className="h-7 flex-1 rounded border border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-2 text-xs"
                      />
                      <button
                        type="submit"
                        disabled={!newCheckItem.trim()}
                        className="h-7 rounded border border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2 font-display text-[11px] font-bold disabled:opacity-40"
                      >
                        Add
                      </button>
                    </form>
                  </div>

                  {/* Delivery Attempts Ledger */}
                  <div className="rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)] p-3">
                    <h3 className="font-display text-xs font-bold uppercase tracking-wider text-[var(--text-primary)]">
                      Delivery Attempts ({selectedReminder.attempts?.length ?? 0})
                    </h3>
                    {!selectedReminder.attempts?.length ? (
                      <p className="mt-2 text-xs text-[var(--text-muted)]">No delivery attempts executed yet.</p>
                    ) : (
                      <ul className="mt-2 space-y-1.5">
                        {selectedReminder.attempts.map((att) => (
                          <li
                            key={att.id}
                            className="rounded-[6px] border border-[var(--border-default)] bg-[var(--surface-1)] px-2.5 py-1.5 font-mono text-[11px]"
                          >
                            <div className="flex justify-between gap-2">
                              <span className="font-bold text-[var(--text-primary)]">
                                Step {att.escalation_step_idx + 1} · {att.channel} ({att.result})
                              </span>
                              <span className="text-[10px] text-[var(--text-muted)]">{fmtWhen(att.attempted_at_ms)}</span>
                            </div>
                            {att.failure_reason && (
                              <div className="mt-0.5 text-[10px] text-[var(--memphis-coral)]">
                                {att.failure_reason}
                              </div>
                            )}
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>

                  {/* Cross-Platform Sync Audit Trail */}
                  <div className="rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)] p-3">
                    <h3 className="font-display text-xs font-bold uppercase tracking-wider text-[var(--text-primary)]">
                      Audit &amp; Sync Trail ({selectedReminder.history?.length ?? 0})
                    </h3>
                    {!selectedReminder.history?.length ? (
                      <p className="mt-2 text-xs text-[var(--text-muted)]">No events logged yet.</p>
                    ) : (
                      <ul className="mt-2 space-y-1">
                        {selectedReminder.history.slice(0, 12).map((ev) => (
                          <li
                            key={ev.event_id}
                            className="flex items-center justify-between gap-2 border-b border-[var(--border-subtle)] py-1 font-mono text-[10.5px] last:border-b-0"
                          >
                            <span className="text-[var(--text-primary)]">
                              #{ev.seq} {ev.event_type} <span className="text-[var(--text-muted)]">via {ev.source_interface}</span>
                            </span>
                            <span className="text-[var(--text-muted)]">{fmtWhen(ev.created_at_ms)}</span>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                </div>
              ) : (
                <div className="space-y-4">
                  {/* Natural Language Quick-Add Box */}
                  {!editingId && (
                    <div className="rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] p-3 shadow-[var(--shadow-memphis-xs)]">
                      <div className="mb-1.5 flex items-center gap-1.5 font-display text-xs font-bold text-[var(--text-primary)]">
                        <Sparkles className="size-3.5 text-[var(--memphis-mustard)]" />
                        <span>Natural Language Quick-Add (ID / EN)</span>
                      </div>
                      <textarea
                        rows={2}
                        value={nlText}
                        onChange={(e) => setNlText(e.target.value)}
                        placeholder='e.g. "Besok jam 7 bangunin gw. Kalau belum gw acknowledge, coba ring HP gw."'
                        aria-label="Natural language reminder input"
                        className="w-full resize-none rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)] p-2 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
                      />
                      <div className="mt-2 flex items-center justify-end gap-2">
                        <button
                          type="button"
                          disabled={nlBusy || !nlText.trim()}
                          onClick={() => void handleNLSubmit(false)}
                          className="h-7 rounded-[5px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-2.5 font-display text-[11px] font-bold text-[var(--text-primary)] disabled:opacity-40"
                        >
                          Preview Parse
                        </button>
                        <button
                          type="button"
                          disabled={nlBusy || !nlText.trim()}
                          onClick={() => void handleNLSubmit(true)}
                          className="h-7 rounded-[5px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-3 font-display text-[11px] font-bold text-[#171717] disabled:opacity-40"
                        >
                          {nlBusy ? "Parsing…" : "Create via NL"}
                        </button>
                      </div>

                      {nlPreview && (
                        <div className="mt-2.5 rounded-[6px] border border-[var(--memphis-ink-border)] bg-[var(--bg-base)] p-2.5 text-[11px]">
                          <div className="flex items-center justify-between font-mono text-[10px] text-[var(--text-muted)]">
                            <span>Intents: {nlPreview.intents.join(", ")}</span>
                            <span>Conf: {Math.round(nlPreview.confidence * 100)}%</span>
                          </div>
                          <p className="mt-1 font-medium text-[var(--text-primary)]">
                            {nlPreview.conversational_preview}
                          </p>
                          {nlPreview.needs_clarification && (
                            <p className="mt-1 font-bold text-[var(--memphis-coral)]">
                              Reply above with the missing time/date (e.g. &quot;Jam 9 pagi&quot;) and click Create via NL.
                            </p>
                          )}
                          {nlPreview.phone_call_warning && (
                            <p className="mt-1 flex items-start gap-1 text-[var(--memphis-mustard)]">
                              <AlertTriangle className="mt-0.5 size-3 shrink-0" />
                              <span>{nlPreview.phone_call_warning}</span>
                            </p>
                          )}
                        </div>
                      )}
                    </div>
                  )}

                  {/* Structured Reminder Composer & Visual Escalation Builder */}
                  <form onSubmit={handleComposerSubmit} className="space-y-3 rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)] p-3.5">
                    <h3 className="font-display text-xs font-bold uppercase tracking-wider text-[var(--text-primary)]">
                      {editingId ? `Editing Reminder (rev ${editingRev ?? 1})` : "Structured Composer"}
                    </h3>

                    <label className="block space-y-1">
                      <span className="font-display text-xs font-semibold text-[var(--text-primary)]">Title</span>
                      <input
                        type="text"
                        required
                        value={formTitle}
                        onChange={(e) => setFormTitle(e.target.value)}
                        placeholder="Reminder title…"
                        aria-label="Reminder title"
                        className="h-9 w-full rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-2.5 text-xs text-[var(--text-primary)]"
                      />
                    </label>

                    <label className="block space-y-1">
                      <span className="font-display text-xs font-semibold text-[var(--text-primary)]">Notes (optional)</span>
                      <textarea
                        rows={2}
                        value={formDesc}
                        onChange={(e) => setFormDesc(e.target.value)}
                        placeholder="Extra context…"
                        className="w-full resize-none rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-2 text-xs text-[var(--text-primary)]"
                      />
                    </label>

                    <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                      <label className="block space-y-1">
                        <span className="font-display text-xs font-semibold text-[var(--text-primary)]">Date &amp; Time</span>
                        <input
                          type="datetime-local"
                          value={formWhen}
                          onChange={(e) => setFormWhen(e.target.value)}
                          aria-label="Scheduled date and time"
                          className="h-8 w-full rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-2 font-mono text-[11px] text-[var(--text-primary)]"
                        />
                      </label>

                      <label className="block space-y-1">
                        <span className="font-display text-xs font-semibold text-[var(--text-primary)]">Category</span>
                        <select
                          value={formCategory}
                          onChange={(e) => setFormCategory(e.target.value)}
                          aria-label="Reminder category"
                          className="h-8 w-full rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-2 font-mono text-[11px] text-[var(--text-primary)]"
                        >
                          {CATEGORY_OPTIONS.map((c) => (
                            <option key={c.id} value={c.id}>
                              {c.label}
                            </option>
                          ))}
                        </select>
                      </label>

                      <label className="block space-y-1">
                        <span className="font-display text-xs font-semibold text-[var(--text-primary)]">Priority</span>
                        <select
                          value={formPriority}
                          onChange={(e) => setFormPriority(e.target.value as ReminderPriority)}
                          aria-label="Reminder priority"
                          className="h-8 w-full rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-2 font-mono text-[11px] text-[var(--text-primary)]"
                        >
                          <option value="low">Low</option>
                          <option value="normal">Normal</option>
                          <option value="high">High</option>
                          <option value="urgent">Urgent</option>
                          <option value="critical">Critical</option>
                        </select>
                      </label>

                      <label className="block space-y-1">
                        <span className="font-display text-xs font-semibold text-[var(--text-primary)]">Recurrence</span>
                        <select
                          value={formRrule}
                          onChange={(e) => setFormRrule(e.target.value)}
                          aria-label="Recurrence rule"
                          className="h-8 w-full rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-2 font-mono text-[11px] text-[var(--text-primary)]"
                        >
                          {RECURRENCE_PRESETS.map((p) => (
                            <option key={p.value} value={p.value}>
                              {p.label}
                            </option>
                          ))}
                        </select>
                      </label>
                    </div>

                    {/* Channels + Opt-In Flags */}
                    <div className="space-y-2">
                      <span className="block font-display text-xs font-semibold text-[var(--text-primary)]">Channels</span>
                      <div className="flex flex-wrap gap-1.5">
                        {(["telegram", "desktop", "web", "phone_call"] as const).map((ch) => {
                          const active = formChannels.includes(ch);
                          return (
                            <button
                              key={ch}
                              type="button"
                              aria-pressed={active}
                              onClick={() => {
                                toggleFormChannel(ch);
                                if (ch === "phone_call" && !active) setFormAllowCall(true);
                              }}
                              className={cn(
                                "rounded-[5px] border-2 px-2 py-0.5 font-mono text-[10.5px] font-bold uppercase",
                                active
                                  ? ch === "phone_call"
                                    ? "border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)] text-white"
                                    : "border-[var(--memphis-ink-border)] bg-[var(--memphis-cobalt)] text-white"
                                  : "border-[var(--border-default)] bg-[var(--surface-1)] text-[var(--text-secondary)]",
                              )}
                            >
                              {ch.replace("_", " ")}
                            </button>
                          );
                        })}
                      </div>
                      <div className="flex flex-wrap gap-4 pt-1 text-xs text-[var(--text-primary)]">
                        <label className="flex items-center gap-1.5">
                          <input
                            type="checkbox"
                            checked={formAckRequired}
                            onChange={(e) => setFormAckRequired(e.target.checked)}
                            className="size-3.5 accent-[var(--memphis-mustard)]"
                          />
                          <span>Require Ack</span>
                        </label>
                        <label className="flex items-center gap-1.5">
                          <input
                            type="checkbox"
                            checked={formAllowCall}
                            onChange={(e) => setFormAllowCall(e.target.checked)}
                            className="size-3.5 accent-[var(--memphis-coral)]"
                          />
                          <span>Allow Flash Phone Ring</span>
                        </label>
                      </div>
                    </div>

                    {/* Visual Escalation Policy Builder */}
                    <div className="rounded-[8px] border-2 border-[var(--border-default)] bg-[var(--surface-1)] p-2.5">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-display text-xs font-bold text-[var(--text-primary)]">
                          Escalation Ladder ({formEscalation.length} steps)
                        </span>
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => {
                              setFormEscalation(WAKE_UP_ESCALATION_PRESET);
                              setFormAckRequired(true);
                              setFormAllowCall(true);
                              setFormCategory("wake_up");
                              setFormPriority("urgent");
                            }}
                            className="rounded border border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-2 py-0.5 font-mono text-[10px] font-bold text-[#171717]"
                          >
                            Wake-Up Preset
                          </button>
                          <button
                            type="button"
                            onClick={addEscalationStep}
                            className="rounded border border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2 py-0.5 font-mono text-[10px] font-bold text-[var(--text-primary)]"
                          >
                            + Step
                          </button>
                        </div>
                      </div>

                      {formEscalation.length > 0 && (
                        <div className="mt-2 space-y-1.5">
                          {formEscalation.map((step, idx) => (
                            <div
                              key={idx}
                              className="flex flex-wrap items-center gap-1.5 rounded-[5px] border border-[var(--border-default)] bg-[var(--bg-base)] px-2 py-1 text-[11px]"
                            >
                              <span className="font-mono text-[10px] font-bold text-[var(--text-muted)]">#{idx + 1}</span>
                              <span className="font-mono text-[10px]">+</span>
                              <input
                                type="number"
                                min={0}
                                max={1440}
                                value={step.delay_min}
                                onChange={(e) =>
                                  updateEscalationStep(idx, { delay_min: Math.max(0, Number(e.target.value) || 0) })
                                }
                                aria-label={`Step ${idx + 1} delay minutes`}
                                className="h-6 w-14 rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-1 font-mono text-[11px]"
                              />
                              <span className="font-mono text-[10px]">m</span>
                              <select
                                value={step.channel}
                                onChange={(e) =>
                                  updateEscalationStep(idx, { channel: e.target.value as ReminderChannel })
                                }
                                aria-label={`Step ${idx + 1} channel`}
                                className="h-6 flex-1 rounded border border-[var(--border-default)] bg-[var(--surface-1)] px-1 font-mono text-[11px]"
                              >
                                <option value="telegram">Telegram</option>
                                <option value="desktop">Desktop</option>
                                <option value="web">Web</option>
                                <option value="phone_call">Phone Ring (Flash)</option>
                              </select>
                              <button
                                type="button"
                                onClick={() => removeEscalationStep(idx)}
                                aria-label={`Remove step ${idx + 1}`}
                                className="text-[var(--memphis-coral)] hover:opacity-80"
                              >
                                <X className="size-3.5" />
                              </button>
                            </div>
                          ))}

                          <button
                            type="button"
                            onClick={() => void handlePreviewEscalation()}
                            className="mt-1 inline-flex h-7 items-center gap-1 rounded-[5px] border border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-2.5 font-mono text-[10.5px] font-bold text-[var(--text-primary)]"
                          >
                            <Clock className="size-3" />
                            <span>Preview Wall-Clock Timeline</span>
                          </button>
                        </div>
                      )}

                      {escPreview && (
                        <div className="mt-2 space-y-1 rounded-[6px] border border-[var(--memphis-ink-border)] bg-[var(--bg-base)] p-2 font-mono text-[10.5px]">
                          <div className="font-bold text-[var(--text-primary)]">
                            Stops immediately on Ack · {escPreview.timezone}
                          </div>
                          {escPreview.steps.map((st) => (
                            <div key={st.step_idx} className="flex items-center justify-between gap-2">
                              <span>
                                {st.fire_at_label} (+{st.delay_min}m) →{" "}
                                {st.channel !== st.effective_channel ? (
                                  <>
                                    <span className="line-through opacity-60">{st.channel}</span>{" "}
                                    <b>{st.effective_channel}</b>
                                  </>
                                ) : (
                                  <b>{st.effective_channel}</b>
                                )}
                              </span>
                              {st.gated_reason && (
                                <span className="text-[10px] text-[var(--memphis-coral)]">
                                  {st.gated_reason.replace(/_/g, " ")}
                                </span>
                              )}
                            </div>
                          ))}
                          {escPreview.warnings.map((w, i) => (
                            <div key={i} className="text-[10px] text-[var(--memphis-mustard)]">
                              ⚠ {w}
                            </div>
                          ))}
                        </div>
                      )}
                    </div>

                    <button
                      type="submit"
                      disabled={formSubmitting || !formTitle.trim()}
                      className="inline-flex h-9 w-full items-center justify-center gap-1.5 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-teal)] font-display text-xs font-bold text-[#171717] shadow-[var(--shadow-memphis-xs)] transition-all hover:-translate-x-px hover:-translate-y-px disabled:opacity-40"
                    >
                      <CheckCircle2 className="size-4" />
                      <span>
                        {formSubmitting
                          ? "Saving…"
                          : editingId
                            ? "Save Changes"
                            : "Create Canonical Reminder"}
                      </span>
                    </button>
                  </form>
                </div>
              )}
            </div>
          </aside>
        </div>
      )}
    </div>
  );
}

export default ReminderCenterView;
