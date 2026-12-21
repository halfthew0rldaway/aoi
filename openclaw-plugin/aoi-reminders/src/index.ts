import { Type } from "typebox";
import { defineToolPlugin } from "openclaw/plugin-sdk/tool-plugin";

export const REMINDER_TOOL_NAMES = [
  "aoi_reminder_list",
  "aoi_reminder_create",
  "aoi_reminder_update",
  "aoi_reminder_ack",
  "aoi_reminder_snooze",
  "aoi_reminder_complete",
  "aoi_reminder_cancel",
] as const;

export const REMINDER_CALLBACK_NAMESPACE = "aoirem";

export const REMINDER_SYSTEM_AUTHORITY =
  "AOI Canonical Reminders is the single source of truth for Bleu's reminders across Web, Desktop, PocketDock, Chat, and Telegram. Always use aoi_reminder_* tools instead of creating duplicate OpenClaw cron reminders.";

export type AOIReminderPluginConfig = {
  baseUrl: string;
  apiToken: string;
  allowedTelegramUserIds?: string[];
};

type ToolContext = {
  sessionId?: string;
  sessionKey?: string;
};

type ToolResponse = {
  content: Array<{ type: "text"; text: string }>;
  details: Record<string, unknown>;
};

const listParams = Type.Object(
  {
    view: Type.Optional(
      Type.Union([
        Type.Literal("active"),
        Type.Literal("all"),
        Type.Literal("upcoming"),
        Type.Literal("due"),
        Type.Literal("overdue"),
        Type.Literal("snoozed"),
        Type.Literal("recurring"),
        Type.Literal("completed"),
        Type.Literal("failed"),
        Type.Literal("history"),
      ]),
    ),
    q: Type.Optional(Type.String({ maxLength: 200 })),
    category: Type.Optional(Type.String({ maxLength: 40 })),
    priority: Type.Optional(Type.String({ maxLength: 20 })),
  },
  { additionalProperties: false },
);

const createParams = Type.Object(
  {
    title: Type.String({ minLength: 1, maxLength: 240 }),
    description: Type.Optional(Type.String({ maxLength: 2000 })),
    scheduled_at: Type.Optional(Type.String({ maxLength: 80 })),
    timezone: Type.Optional(Type.String({ maxLength: 64 })),
    category: Type.Optional(Type.String({ maxLength: 40 })),
    priority: Type.Optional(
      Type.Union([
        Type.Literal("low"),
        Type.Literal("normal"),
        Type.Literal("high"),
        Type.Literal("urgent"),
        Type.Literal("critical"),
      ]),
    ),
    reminder_type: Type.Optional(
      Type.Union([
        Type.Literal("one_time"),
        Type.Literal("recurring"),
        Type.Literal("offset"),
        Type.Literal("conditional"),
        Type.Literal("wake_up"),
      ]),
    ),
    rrule: Type.Optional(Type.String({ maxLength: 200 })),
    channels: Type.Optional(Type.Array(Type.String({ maxLength: 24 }), { maxItems: 6 })),
    escalation_policy: Type.Optional(Type.Array(Type.Record(Type.String(), Type.Unknown()), { maxItems: 8 })),
    allow_phone_call: Type.Optional(Type.Boolean()),
    ack_required: Type.Optional(Type.Boolean()),
    idempotency_key: Type.Optional(Type.String({ maxLength: 160 })),
  },
  { additionalProperties: false },
);

const updateParams = Type.Object(
  {
    reminder_id: Type.String({ minLength: 1, maxLength: 80 }),
    expected_revision: Type.Optional(Type.Integer({ minimum: 1 })),
    title: Type.Optional(Type.String({ minLength: 1, maxLength: 240 })),
    description: Type.Optional(Type.String({ maxLength: 2000 })),
    scheduled_at: Type.Optional(Type.String({ maxLength: 80 })),
    priority: Type.Optional(Type.String({ maxLength: 20 })),
    category: Type.Optional(Type.String({ maxLength: 40 })),
    rrule: Type.Optional(Type.String({ maxLength: 200 })),
    channels: Type.Optional(Type.Array(Type.String({ maxLength: 24 }), { maxItems: 6 })),
    allow_phone_call: Type.Optional(Type.Boolean()),
  },
  { additionalProperties: false },
);

const idParams = Type.Object(
  {
    reminder_id: Type.String({ minLength: 1, maxLength: 80 }),
  },
  { additionalProperties: false },
);

const snoozeParams = Type.Object(
  {
    reminder_id: Type.String({ minLength: 1, maxLength: 80 }),
    minutes: Type.Optional(Type.Integer({ minimum: 1, maximum: 10080 })),
    until_iso: Type.Optional(Type.String({ maxLength: 80 })),
  },
  { additionalProperties: false },
);

const cancelParams = Type.Object(
  {
    reminder_id: Type.String({ minLength: 1, maxLength: 80 }),
    scope: Type.Optional(
      Type.Union([Type.Literal("series"), Type.Literal("future"), Type.Literal("single")]),
    ),
    occurrence_date: Type.Optional(Type.String({ maxLength: 32 })),
  },
  { additionalProperties: false },
);

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function toolResult(details: Record<string, unknown>): ToolResponse {
  return {
    content: [{ type: "text", text: JSON.stringify(details) }],
    details,
  };
}

export function serviceUrl(baseUrl: string, apiPath: string): string {
  const base = new URL(baseUrl);
  if (!new Set(["http:", "https:"]).has(base.protocol) || base.username || base.password || base.search || base.hash) {
    throw new Error("AOI baseUrl must be an HTTP(S) URL without credentials, query, or fragment");
  }
  base.pathname = `${base.pathname.replace(/\/+$/, "")}/`;
  return new URL(apiPath.replace(/^\/+/, ""), base).toString();
}

export function readConfig(value: unknown): AOIReminderPluginConfig | undefined {
  if (!isRecord(value) || typeof value.baseUrl !== "string" || typeof value.apiToken !== "string" || !value.apiToken) {
    return undefined;
  }
  try {
    serviceUrl(value.baseUrl, "api/reminders");
  } catch {
    return undefined;
  }
  const allowedRaw = Array.isArray(value.allowedTelegramUserIds)
    ? value.allowedTelegramUserIds.map((x) => String(x).trim()).filter(Boolean)
    : undefined;
  return {
    baseUrl: value.baseUrl,
    apiToken: value.apiToken,
    ...(allowedRaw && allowedRaw.length ? { allowedTelegramUserIds: allowedRaw } : {}),
  };
}

export async function callAoiReminderApi(
  config: AOIReminderPluginConfig,
  path: string,
  options: { method?: "GET" | "POST" | "PATCH"; body?: unknown; signal?: AbortSignal; timeoutMs?: number } = {},
): Promise<{ ok: boolean; status: number; data: Record<string, unknown> }> {
  const url = serviceUrl(config.baseUrl, path);
  const timeoutSignal = AbortSignal.timeout(options.timeoutMs ?? 10_000);
  const combinedSignal = options.signal ? AbortSignal.any([options.signal, timeoutSignal]) : timeoutSignal;
  const response = await fetch(url, {
    method: options.method ?? "GET",
    headers: {
      Authorization: `Bearer ${config.apiToken}`,
      ...(options.body === undefined ? {} : { "Content-Type": "application/json" }),
    },
    ...(options.body === undefined ? {} : { body: JSON.stringify(options.body) }),
    redirect: "error",
    signal: combinedSignal,
  });
  let parsed: Record<string, unknown> = {};
  try {
    const raw = await response.json();
    if (isRecord(raw)) parsed = raw;
  } catch {
    parsed = { detail: `HTTP ${response.status}` };
  }
  return { ok: response.ok, status: response.status, data: parsed };
}

function parseRevToken(raw: string | undefined): number | undefined {
  if (!raw) return undefined;
  const m = /^r([1-9]\d{0,8})$/.exec(raw.trim());
  return m ? Number(m[1]) : undefined;
}

export function parseInteractiveAction(
  rawPayload: string,
): {
  action: "ack" | "dismiss" | "snooze" | "done" | "cancel";
  reminderId: string;
  minutes?: number;
  expectedRevision?: number;
} | null {
  const trimmed = rawPayload.trim();
  const cleaned = trimmed.startsWith(`${REMINDER_CALLBACK_NAMESPACE}:`)
    ? trimmed.slice(REMINDER_CALLBACK_NAMESPACE.length + 1)
    : trimmed;
  const parts = cleaned.split(":");
  if (parts.length < 2 || parts.length > 4) return null;
  const [act, reminderId, extra, extra2] = parts;
  if (!reminderId || !/^[A-Za-z0-9_-]{3,80}$/.test(reminderId)) return null;
  if (act === "ack" || act === "dismiss" || act === "done" || act === "cancel") {
    if (parts.length === 2) return { action: act, reminderId };
    if (parts.length === 3) {
      const rev = parseRevToken(extra);
      return rev !== undefined ? { action: act, reminderId, expectedRevision: rev } : null;
    }
    return null;
  }
  if (act === "snooze") {
    if (parts.length === 2) return { action: "snooze", reminderId, minutes: 15 };
    if (parts.length === 3) {
      const revOnly = parseRevToken(extra);
      if (revOnly !== undefined) return { action: "snooze", reminderId, minutes: 15, expectedRevision: revOnly };
      if (!/^[1-9]\d{0,4}$/.test(extra)) return null;
      return { action: "snooze", reminderId, minutes: Math.max(1, Math.min(10080, Number(extra))) };
    }
    if (!/^[1-9]\d{0,4}$/.test(extra)) return null;
    const rev = parseRevToken(extra2);
    if (rev === undefined) return null;
    return {
      action: "snooze",
      reminderId,
      minutes: Math.max(1, Math.min(10080, Number(extra))),
      expectedRevision: rev,
    };
  }
  return null;
}

function conflictMessage(data: Record<string, unknown>, fallbackId: string): string {
  const cur = isRecord(data.current) ? data.current : null;
  const state = cur ? String(cur.lifecycle_state ?? "updated") : "updated";
  const title = cur ? String(cur.title ?? fallbackId) : fallbackId;
  return `ℹ️ "${title}" was already updated (status: ${state}).`;
}

export async function executeInteractiveCallback(
  config: AOIReminderPluginConfig,
  rawPayload: string,
): Promise<{ handled: boolean; stale?: boolean; text: string; data?: Record<string, unknown> }> {
  const parsed = parseInteractiveAction(rawPayload);
  if (!parsed) {
    return { handled: false, text: "Unrecognized reminder action." };
  }
  const id = encodeURIComponent(parsed.reminderId);
  const revField = parsed.expectedRevision !== undefined ? { expected_revision: parsed.expectedRevision } : {};
  if (parsed.action === "ack") {
    const res = await callAoiReminderApi(config, `api/reminders/${id}/ack`, {
      method: "POST",
      body: { via: "telegram", ...revField },
    });
    if (res.status === 409) {
      return { handled: true, stale: true, text: conflictMessage(res.data, parsed.reminderId), data: res.data };
    }
    const title = isRecord(res.data.reminder) ? String(res.data.reminder.title ?? parsed.reminderId) : parsed.reminderId;
    return {
      handled: true,
      text: res.ok ? `✅ Acknowledged: ${title} (escalation stopped)` : `Could not acknowledge reminder (${res.status}).`,
      data: res.data,
    };
  }
  if (parsed.action === "dismiss") {
    const res = await callAoiReminderApi(config, `api/reminders/${id}/dismiss`, {
      method: "POST",
      body: { via: "telegram", ...revField },
    });
    if (res.status === 409) {
      return { handled: true, stale: true, text: conflictMessage(res.data, parsed.reminderId), data: res.data };
    }
    const title = isRecord(res.data.reminder) ? String(res.data.reminder.title ?? parsed.reminderId) : parsed.reminderId;
    return {
      handled: true,
      text: res.ok ? `🔕 Dismissed: ${title}` : `Could not dismiss reminder (${res.status}).`,
      data: res.data,
    };
  }
  if (parsed.action === "snooze") {
    const mins = parsed.minutes ?? 15;
    const res = await callAoiReminderApi(config, `api/reminders/${id}/snooze`, {
      method: "POST",
      body: { minutes: mins, source_interface: "telegram", ...revField },
    });
    if (res.status === 409) {
      return { handled: true, stale: true, text: conflictMessage(res.data, parsed.reminderId), data: res.data };
    }
    const rem = isRecord(res.data.reminder) ? res.data.reminder : null;
    const title = rem ? String(rem.title ?? parsed.reminderId) : parsed.reminderId;
    return {
      handled: true,
      text: res.ok ? `⏰ Snoozed "${title}" for ${mins}m.` : `Could not snooze reminder (${res.status}).`,
      data: res.data,
    };
  }
  if (parsed.action === "done") {
    const res = await callAoiReminderApi(config, `api/reminders/${id}/complete`, {
      method: "POST",
      body: { sync_task: true, source_interface: "telegram", ...revField },
    });
    if (res.status === 409) {
      return { handled: true, stale: true, text: conflictMessage(res.data, parsed.reminderId), data: res.data };
    }
    const rem = isRecord(res.data.reminder) ? res.data.reminder : null;
    const title = rem ? String(rem.title ?? parsed.reminderId) : parsed.reminderId;
    return {
      handled: true,
      text: res.ok ? `✓ Completed: ${title}` : `Could not complete reminder (${res.status}).`,
      data: res.data,
    };
  }
  const res = await callAoiReminderApi(config, `api/reminders/${id}/cancel`, {
    method: "POST",
    body: { scope: "series", source_interface: "telegram", ...revField },
  });
  if (res.status === 409) {
    return { handled: true, stale: true, text: conflictMessage(res.data, parsed.reminderId), data: res.data };
  }
  return {
    handled: true,
    text: res.ok ? `✖ Cancelled reminder ${parsed.reminderId}.` : `Could not cancel reminder (${res.status}).`,
    data: res.data,
  };
}

function formatReminderListText(items: unknown[]): string {
  if (!items.length) {
    return "No reminders in this view right now.";
  }
  const lines = items.slice(0, 12).map((raw, idx) => {
    const r = isRecord(raw) ? raw : {};
    const title = String(r.title ?? "Reminder");
    const when = r.scheduled_at_iso ? String(r.scheduled_at_iso).slice(0, 16).replace("T", " ") : "unscheduled";
    const state = String(r.lifecycle_state ?? "scheduled");
    const prio = String(r.priority ?? "normal");
    const id = String(r.id ?? "");
    return `${idx + 1}. ${title} — ${when} [${state} · ${prio}] (${id})`;
  });
  return lines.join("\n");
}

function createTools(config: AOIReminderPluginConfig | undefined, context: ToolContext) {
  const threadId = context.sessionId || context.sessionKey;

  const exec = async (
    path: string,
    opts: { method?: "GET" | "POST" | "PATCH"; body?: unknown; signal?: AbortSignal } = {},
  ): Promise<ToolResponse> => {
    if (!config) {
      return toolResult({ ok: false, status: 503, error: "AOI reminders plugin is not configured." });
    }
    try {
      const res = await callAoiReminderApi(config, path, opts);
      return toolResult({ ok: res.ok, status: res.status, ...res.data });
    } catch (err) {
      return toolResult({
        ok: false,
        status: 502,
        error: err instanceof Error ? err.message : "Could not reach AOI Bridge",
      });
    }
  };

  return [
    {
      name: "aoi_reminder_list",
      label: "List AOI Reminders",
      description: "List Bleu's canonical AOI reminders synchronized across Web, Desktop, PocketDock, Chat, and Telegram.",
      parameters: listParams,
      async execute(_id: string, params: Record<string, unknown>, signal?: AbortSignal) {
        const qs = new URLSearchParams();
        if (typeof params.view === "string") qs.set("view", params.view);
        if (typeof params.q === "string") qs.set("q", params.q);
        if (typeof params.category === "string") qs.set("category", params.category);
        if (typeof params.priority === "string") qs.set("priority", params.priority);
        qs.set("page_size", "30");
        return exec(`api/reminders?${qs.toString()}`, { method: "GET", signal });
      },
    },
    {
      name: "aoi_reminder_create",
      label: "Create AOI Reminder",
      description: "Create a single canonical AOI reminder synchronized across all interfaces.",
      parameters: createParams,
      async execute(_id: string, params: Record<string, unknown>, signal?: AbortSignal) {
        return exec("api/reminders", {
          method: "POST",
          body: { ...params, source_interface: "telegram", thread_id: threadId },
          signal,
        });
      },
    },
    {
      name: "aoi_reminder_update",
      label: "Update AOI Reminder",
      description: "Update or reschedule a canonical AOI reminder (supports optimistic expected_revision).",
      parameters: updateParams,
      async execute(_id: string, params: Record<string, unknown>, signal?: AbortSignal) {
        const { reminder_id, ...rest } = params;
        return exec(`api/reminders/${encodeURIComponent(String(reminder_id))}`, {
          method: "PATCH",
          body: { ...rest, source_interface: "telegram" },
          signal,
        });
      },
    },
    {
      name: "aoi_reminder_ack",
      label: "Acknowledge AOI Reminder",
      description: "Acknowledge a canonical AOI reminder and stop any remaining escalation steps immediately.",
      parameters: idParams,
      async execute(_id: string, params: Record<string, unknown>, signal?: AbortSignal) {
        return exec(`api/reminders/${encodeURIComponent(String(params.reminder_id))}/ack`, {
          method: "POST",
          body: { via: "telegram" },
          signal,
        });
      },
    },
    {
      name: "aoi_reminder_snooze",
      label: "Snooze AOI Reminder",
      description: "Snooze a canonical AOI reminder by minutes or until_iso across all interfaces.",
      parameters: snoozeParams,
      async execute(_id: string, params: Record<string, unknown>, signal?: AbortSignal) {
        const { reminder_id, ...rest } = params;
        return exec(`api/reminders/${encodeURIComponent(String(reminder_id))}/snooze`, {
          method: "POST",
          body: { ...rest, source_interface: "telegram" },
          signal,
        });
      },
    },
    {
      name: "aoi_reminder_complete",
      label: "Complete AOI Reminder",
      description: "Complete a canonical AOI reminder (and advance recurrence or complete linked PocketDock task).",
      parameters: idParams,
      async execute(_id: string, params: Record<string, unknown>, signal?: AbortSignal) {
        return exec(`api/reminders/${encodeURIComponent(String(params.reminder_id))}/complete`, {
          method: "POST",
          body: { sync_task: true, source_interface: "telegram" },
          signal,
        });
      },
    },
    {
      name: "aoi_reminder_cancel",
      label: "Cancel AOI Reminder",
      description: "Cancel a canonical AOI reminder (single occurrence or entire series).",
      parameters: cancelParams,
      async execute(_id: string, params: Record<string, unknown>, signal?: AbortSignal) {
        const { reminder_id, ...rest } = params;
        return exec(`api/reminders/${encodeURIComponent(String(reminder_id))}/cancel`, {
          method: "POST",
          body: { ...rest, source_interface: "telegram" },
          signal,
        });
      },
    },
  ];
}

const configSchema = Type.Object(
  {
    baseUrl: Type.String({ format: "uri", description: "Root URL of the authenticated AOI Bridge API." }),
    apiToken: Type.String({ minLength: 1, description: "SecretRef-backed AOI Bridge bearer token." }),
    allowedTelegramUserIds: Type.Optional(
      Type.Array(Type.String({ minLength: 1, maxLength: 32 }), {
        maxItems: 8,
        description: "Optional allowlist of Telegram user IDs permitted to trigger inline reminder callbacks.",
      }),
    ),
  },
  { additionalProperties: false },
);

const toolDefinitions = [
  { name: "aoi_reminder_list", label: "List AOI Reminders", description: "List Bleu's canonical AOI reminders.", parameters: listParams },
  { name: "aoi_reminder_create", label: "Create AOI Reminder", description: "Create a single canonical AOI reminder.", parameters: createParams },
  { name: "aoi_reminder_update", label: "Update AOI Reminder", description: "Update or reschedule a canonical AOI reminder.", parameters: updateParams },
  { name: "aoi_reminder_ack", label: "Acknowledge AOI Reminder", description: "Acknowledge a canonical AOI reminder and stop escalation.", parameters: idParams },
  { name: "aoi_reminder_snooze", label: "Snooze AOI Reminder", description: "Snooze a canonical AOI reminder.", parameters: snoozeParams },
  { name: "aoi_reminder_complete", label: "Complete AOI Reminder", description: "Complete a canonical AOI reminder.", parameters: idParams },
  { name: "aoi_reminder_cancel", label: "Cancel AOI Reminder", description: "Cancel a canonical AOI reminder.", parameters: cancelParams },
] as const;

const plugin = defineToolPlugin({
  id: "aoi-reminders",
  name: "AOI Canonical Reminders",
  description: "Single canonical reminder sync plugin for OpenClaw Telegram & AOI Bridge.",
  configSchema,
  activation: { onStartup: true, onCapabilities: ["tool", "hook"] },
  tools: (tool) => [
    tool({
      ...toolDefinitions[0],
      workspaceAccess: false,
      factory: ({ config, toolContext }) => createTools(readConfig(config), toolContext)[0]!,
    }),
    tool({
      ...toolDefinitions[1],
      workspaceAccess: false,
      factory: ({ config, toolContext }) => createTools(readConfig(config), toolContext)[1]!,
    }),
    tool({
      ...toolDefinitions[2],
      workspaceAccess: false,
      factory: ({ config, toolContext }) => createTools(readConfig(config), toolContext)[2]!,
    }),
    tool({
      ...toolDefinitions[3],
      workspaceAccess: false,
      factory: ({ config, toolContext }) => createTools(readConfig(config), toolContext)[3]!,
    }),
    tool({
      ...toolDefinitions[4],
      workspaceAccess: false,
      factory: ({ config, toolContext }) => createTools(readConfig(config), toolContext)[4]!,
    }),
    tool({
      ...toolDefinitions[5],
      workspaceAccess: false,
      factory: ({ config, toolContext }) => createTools(readConfig(config), toolContext)[5]!,
    }),
    tool({
      ...toolDefinitions[6],
      workspaceAccess: false,
      factory: ({ config, toolContext }) => createTools(readConfig(config), toolContext)[6]!,
    }),
  ],
});

const registerBaseTools = plugin.register;

plugin.register = (api) => {
  registerBaseTools(api);
  const resolvedConfig = readConfig(api.pluginConfig);

  api.on("before_prompt_build", () => ({
    appendSystemContext: REMINDER_SYSTEM_AUTHORITY,
  }));

  api.registerCommand({
    name: "reminders",
    description: "List Bleu's canonical AOI reminders (optional view: upcoming, due, overdue, snoozed, recurring)",
    acceptsArgs: true,
    requireAuth: true,
    async handler(ctx) {
      if (!resolvedConfig) {
        return { text: "AOI reminders plugin is not configured." };
      }
      const viewArg = String((ctx as { args?: string }).args ?? "").trim().toLowerCase() || "active";
      const validViews = new Set(["active", "all", "upcoming", "due", "overdue", "snoozed", "recurring", "completed", "failed"]);
      const view = validViews.has(viewArg) ? viewArg : "active";
      const res = await callAoiReminderApi(resolvedConfig, `api/reminders?view=${view}&page_size=15`);
      if (!res.ok) {
        return { text: `Could not fetch reminders (HTTP ${res.status}).` };
      }
      const items = Array.isArray(res.data.items) ? res.data.items : [];
      return { text: `Reminders (${view}):\n${formatReminderListText(items)}` };
    },
  });

  api.registerCommand({
    name: "remind",
    description: "Create or manage a canonical AOI reminder using natural Indonesian or English",
    acceptsArgs: true,
    requireAuth: true,
    async handler(ctx) {
      if (!resolvedConfig) {
        return { text: "AOI reminders plugin is not configured." };
      }
      const rawText = String((ctx as { args?: string }).args ?? "").trim();
      if (!rawText) {
        return { text: "Usage: /remind <what and when> (e.g. /remind Besok jam 7 bangunin gw)" };
      }
      const res = await callAoiReminderApi(resolvedConfig, "api/reminders/parse-nl", {
        method: "POST",
        body: { text: rawText, source_interface: "telegram", execute: true },
      });
      if (!res.ok) {
        return { text: `Could not process reminder (HTTP ${res.status}).` };
      }
      if (res.data.needs_clarification && typeof res.data.clarification_question === "string") {
        return { text: res.data.clarification_question };
      }
      const summary = typeof res.data.summary === "string" && res.data.summary.trim()
        ? res.data.summary
        : "Saved to AOI canonical reminders.";
      return { text: summary };
    },
  });

  api.registerInteractiveHandler({
    channel: "telegram",
    namespace: REMINDER_CALLBACK_NAMESPACE,
    async handler(ctx: unknown) {
      if (!resolvedConfig || !isRecord(ctx)) {
        return { handled: false };
      }
      if (resolvedConfig.allowedTelegramUserIds?.length) {
        const fromRec = isRecord(ctx.from)
          ? ctx.from
          : isRecord(ctx.callback) && isRecord(ctx.callback.from)
            ? ctx.callback.from
            : null;
        const senderId = String(ctx.senderId ?? ctx.userId ?? fromRec?.id ?? "").trim();
        if (!senderId || !resolvedConfig.allowedTelegramUserIds.includes(senderId)) {
          return { handled: true, authorized: false };
        }
      }
      const rawData = String(
        ctx.payload ?? ctx.data ?? ctx.callbackData ?? (isRecord(ctx.callback) ? ctx.callback.data : "") ?? "",
      );
      const outcome = await executeInteractiveCallback(resolvedConfig, rawData);
      if (outcome.handled) {
        const respondFn = ctx.respond ?? ctx.answerCallbackQuery ?? ctx.reply;
        if (typeof respondFn === "function") {
          await (respondFn as (msg: unknown) => Promise<unknown> | unknown)({ text: outcome.text });
        }
      }
      return { handled: outcome.handled };
    },
  });
};

export default plugin;
