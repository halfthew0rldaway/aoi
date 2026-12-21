/**
 * Typed client for AOI Living Personal OS Evolution endpoints (`/api/living/*`).
 * Uses same-origin HttpOnly session cookies & existing auth token header when set.
 */

function getHeaders(hasBody = false): Record<string, string> {
  const headers: Record<string, string> = {};
  if (hasBody) headers["Content-Type"] = "application/json";
  try {
    const tok = window.localStorage.getItem("nexus_api_token") || window.localStorage.getItem("friday_api_token");
    if (tok) headers.Authorization = `Bearer ${tok}`;
  } catch {
    // ignore storage errors
  }
  return headers;
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const hasBody = Boolean(init?.body);
  const res = await fetch(path, {
    credentials: "same-origin",
    ...init,
    headers: { ...getHeaders(hasBody), ...(init?.headers ?? {}) },
  });
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(text || `HTTP ${res.status}`);
  }
  return (await res.json()) as T;
}

export interface ContextTokenMetric {
  count: number;
  label: string;
  state: "healthy" | "degraded" | "unavailable" | "disconnected" | "stale" | "unknown";
  metric: string;
}

export interface ContextTokenSummaryResponse {
  ok: boolean;
  checked_at_ms: number;
  tokens: {
    memory: ContextTokenMetric;
    pulse: ContextTokenMetric;
    graph: ContextTokenMetric;
    tasks: ContextTokenMetric;
  };
  recent_connections: KnowledgeConnection[];
}

export interface FocusSessionRecord {
  id: string;
  title: string;
  duration_sec: number;
  duration_min: number;
  elapsed_sec: number;
  remaining_sec: number;
  progress_pct: number;
  started_at_ms: number;
  ends_at_ms: number | null;
  paused_at_ms: number | null;
  completed_at_ms: number | null;
  cancelled_at_ms: number | null;
  status: "running" | "paused" | "completed" | "cancelled";
  project_id: string | null;
  task_id: string | null;
  objective: string;
  break_interval_min: number;
  dnd_enabled: boolean;
  dnd_active: boolean;
  source_interface: string;
  revision: number;
  updated_at_ms: number;
  server_now_ms: number;
}

export interface FocusOverviewResponse {
  ok: boolean;
  active: FocusSessionRecord | null;
  sessions: FocusSessionRecord[];
  summary: {
    completed_count: number;
    total_minutes: number;
    total_hours: number;
    week_minutes: number;
    week_hours: number;
    by_project_minutes: Record<string, number>;
    weekly_trend: Array<{ date: string; minutes: number }>;
    definition: string;
  };
}

export interface ActivityCityDayReal {
  date: string;
  focus: number;
  tasks: number;
  reminders: number;
  coding: number;
  academic: number;
  milestones: number;
  knowledge: number;
  total: number;
  districts: Record<string, number>;
}

export interface LivingTimelineItem {
  id: string;
  event_type: string;
  domain: string;
  source: string;
  entity_type: string;
  entity_id: string;
  occurred_at: string;
  occurred_at_ms: number;
  title: string;
  summary: string;
  verified: boolean;
  kind: string;
  context: Record<string, unknown>;
}

export interface MomentumResponse {
  ok: boolean;
  window_days: number;
  metrics: {
    focus_minutes_week: number;
    focus_minutes_prev_week: number;
    focus_delta_min: number;
    completed_sessions_week: number;
    reminders_completed_week: number;
    reminders_completed_prev_week: number;
    reminder_completion_rate_pct: number | null;
    reminders_snoozed_week: number;
    reminders_rescheduled_week: number;
    tasks_completed_week: number;
    overdue_commitments: number;
    active_commitments: number;
  };
  definitions: Record<string, string>;
  observations: Array<{ tone: string; text: string; basis: string }>;
}

export interface KnowledgeConnection {
  id: string;
  source_type: string;
  source_id: string;
  relation: string;
  target_type: string;
  target_id: string;
  evidence: string;
  confidence: number;
  verification_status: string;
  provenance: Record<string, unknown>;
  created_at_ms: number;
  updated_at_ms: number;
}

export interface PromptShortcut {
  id: string;
  label: string;
  prompt: string;
  description: string;
  variables: string[];
  sort_order: number;
  is_default: boolean;
  updated_at_ms: number;
}

export interface WeeklyReceiptResponse {
  ok: boolean;
  week_key: string;
  cached: boolean;
  generated_at_ms: number;
  receipt: {
    week_key: string;
    generated_at: string;
    metrics: MomentumResponse["metrics"];
    activity_totals_7d: Record<string, number>;
    observations: MomentumResponse["observations"];
    definitions: Record<string, string>;
    tokens: { available: boolean; summary?: Record<string, unknown> };
  };
}

export interface MissedSummaryResponse {
  ok: boolean;
  since_ms: number;
  checked_at_ms: number;
  total: number;
  critical_count: number;
  items: Array<{
    id: string;
    title: string;
    priority: string;
    lifecycle_state: string;
    scheduled_at_ms: number;
    actionable: boolean;
  }>;
}

export interface LivingTodayResponse {
  ok: boolean;
  active_focus: FocusSessionRecord | null;
  overdue_reminders: Array<{ id: string; title: string; priority: string; scheduled_at_ms?: number | null }>;
  upcoming_reminders: Array<{ id: string; title: string; priority: string; scheduled_at_ms?: number | null }>;
  momentum_metrics: MomentumResponse["metrics"];
  observations: MomentumResponse["observations"];
  forecast_5d: Array<{ date: string; reminders: number; high_priority: number; conflicts: boolean }>;
  service_health: string;
  suggested_next_action: { kind: string; title: string; entity_id?: string } | null;
}

export const livingApi = {
  getContextSummary: (signal?: AbortSignal) =>
    req<ContextTokenSummaryResponse>("/api/living/context/summary", { signal }),
  getPulseHealth: (signal?: AbortSignal) =>
    req<{ ok: boolean; state: string; checked_at_ms: number; services: Record<string, Record<string, unknown>> }>("/api/living/health/pulse", { signal }),
  getFocus: (signal?: AbortSignal) => req<FocusOverviewResponse>("/api/living/focus", { signal }),
  startFocus: (payload: {
    title: string;
    duration_min: number;
    project_id?: string;
    task_id?: string;
    objective?: string;
    dnd_enabled?: boolean;
    replace_active?: boolean;
    source_interface?: string;
  }) => req<{ ok: boolean; session: FocusSessionRecord }>("/api/living/focus/start", { method: "POST", body: JSON.stringify(payload) }),
  pauseFocus: (id: string) => req<{ ok: boolean; session: FocusSessionRecord }>(`/api/living/focus/${encodeURIComponent(id)}/pause`, { method: "POST" }),
  resumeFocus: (id: string) => req<{ ok: boolean; session: FocusSessionRecord }>(`/api/living/focus/${encodeURIComponent(id)}/resume`, { method: "POST" }),
  extendFocus: (id: string, add_minutes = 15) =>
    req<{ ok: boolean; session: FocusSessionRecord }>(`/api/living/focus/${encodeURIComponent(id)}/extend`, { method: "POST", body: JSON.stringify({ add_minutes }) }),
  completeFocus: (id: string) => req<{ ok: boolean; session: FocusSessionRecord }>(`/api/living/focus/${encodeURIComponent(id)}/complete`, { method: "POST" }),
  cancelFocus: (id: string) => req<{ ok: boolean; session: FocusSessionRecord }>(`/api/living/focus/${encodeURIComponent(id)}/cancel`, { method: "POST" }),
  getActivityCity: (days = 84, signal?: AbortSignal) =>
    req<{ ok: boolean; days: ActivityCityDayReal[]; totals: Record<string, number>; note: string }>(`/api/living/activity/city?days=${days}`, { signal }),
  getTimeline: (params: { days?: number; domain?: string; source?: string; q?: string } = {}, signal?: AbortSignal) => {
    const qs = new URLSearchParams();
    if (params.days) qs.set("days", String(params.days));
    if (params.domain) qs.set("domain", params.domain);
    if (params.source) qs.set("source", params.source);
    if (params.q) qs.set("q", params.q);
    return req<{ ok: boolean; items: LivingTimelineItem[]; count: number }>(`/api/living/activity/timeline?${qs.toString()}`, { signal });
  },
  getMomentum: (signal?: AbortSignal) => req<MomentumResponse>("/api/living/momentum", { signal }),
  getForecast: (days = 7, signal?: AbortSignal) =>
    req<{ ok: boolean; days: Array<{ date: string; reminders: number; high_priority: number; conflicts: boolean; items: Array<{ id: string; title: string; priority: string }> }>; confidence: string; assumptions: string[] }>(`/api/living/forecast?days_ahead=${days}`, { signal }),
  getConnections: (signal?: AbortSignal) => req<{ ok: boolean; connections: KnowledgeConnection[] }>("/api/living/connections", { signal }),
  createConnection: (payload: {
    source_type: string;
    source_id: string;
    relation: string;
    target_type: string;
    target_id: string;
    evidence?: string;
  }) => req<{ ok: boolean; created: boolean; connection: KnowledgeConnection }>("/api/living/connections", { method: "POST", body: JSON.stringify(payload) }),
  deleteConnection: (id: string) => req<{ ok: boolean; deleted: boolean }>(`/api/living/connections/${encodeURIComponent(id)}`, { method: "DELETE" }),
  getPrompts: (signal?: AbortSignal) => req<{ ok: boolean; prompts: PromptShortcut[] }>("/api/living/prompts", { signal }),
  upsertPrompt: (payload: { id?: string; label: string; prompt: string; description?: string }) =>
    req<{ ok: boolean; prompt: PromptShortcut }>("/api/living/prompts", { method: "POST", body: JSON.stringify(payload) }),
  deletePrompt: (id: string) => req<{ ok: boolean; deleted: boolean }>(`/api/living/prompts/${encodeURIComponent(id)}`, { method: "DELETE" }),
  getWeeklyReceipt: (force = false, signal?: AbortSignal) =>
    req<WeeklyReceiptResponse>(`/api/living/receipts/weekly?force=${force ? "true" : "false"}`, { signal }),
  getToday: (signal?: AbortSignal) => req<LivingTodayResponse>("/api/living/today", { signal }),
  undoReminder: (id: string, payload: { previous_state: string; expected_revision?: number; via?: string }) =>
    req<{ ok: boolean; reminder: unknown }>(`/api/reminders/${encodeURIComponent(id)}/undo`, { method: "POST", body: JSON.stringify(payload) }),
  setReminderPresentation: (
    id: string,
    payload: { motion_profile?: string; sound_cue?: string; silent?: boolean; shake_repeats?: number },
  ) =>
    req<{ ok: boolean; reminder: unknown }>(`/api/reminders/${encodeURIComponent(id)}/presentation`, { method: "POST", body: JSON.stringify(payload) }),
  getMissedSummary: (sinceMs: number, signal?: AbortSignal) =>
    req<MissedSummaryResponse>(`/api/reminders/missed-summary?since_ms=${Math.max(0, Math.floor(sinceMs))}`, { signal }),
};
