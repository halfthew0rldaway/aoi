import { Type } from "typebox";
import { defineToolPlugin } from "openclaw/plugin-sdk/tool-plugin";

export const ARTIFACT_TOOL_NAMES = [
  "create_artifact",
  "revise_artifact",
  "convert_artifact",
  "deliver_artifact",
  "get_artifact_capabilities",
] as const;

export const OWNER_IDENTITY_AUTHORITY =
  "Current identity preference: address the user as Bleu. Historical aliases do not override this current preference.";

export type AOIArtifactPluginConfig = {
  baseUrl: string;
  /** OpenClaw resolves the manifest-declared SecretRef before plugin runtime activation. */
  apiToken: string;
};

type ToolContext = {
  sessionId?: string;
  sessionKey?: string;
};

type ArtifactMetadata = {
  id: string;
  filename?: string;
  format?: string;
  mime_type?: string;
  size_bytes?: number;
  sha256?: string;
  turn_id?: string;
  parent_id?: string | null;
  version?: number;
  status?: string;
  renderer?: string | null;
  validation?: Record<string, unknown>;
};

type ToolResponse = {
  content: Array<{ type: "text"; text: string }>;
  details: Record<string, unknown>;
};

const ARTIFACT_ID = Type.String({ pattern: "^[A-Za-z0-9_-]{24}$" });
const artifactFormats = ["pdf", "docx", "xlsx", "pptx", "csv", "txt", "md", "json", "yaml", "html", "svg", "png", "zip"] as const;

const textBlock = Type.Object(
  {
    type: Type.Union([Type.Literal("heading"), Type.Literal("paragraph"), Type.Literal("bullet"), Type.Literal("caption")]),
    text: Type.String({ minLength: 1, maxLength: 10000 }),
  },
  { additionalProperties: false },
);
const formulaCell = Type.Object(
  {
    type: Type.Literal("formula"),
    formula: Type.String({ minLength: 2, maxLength: 512 }),
  },
  { additionalProperties: false },
);
const tableBlock = Type.Object(
  {
    type: Type.Literal("table"),
    columns: Type.Array(Type.String({ minLength: 1, maxLength: 10000 }), { minItems: 1, maxItems: 50 }),
    rows: Type.Array(
      Type.Array(Type.Union([Type.String({ maxLength: 10000 }), Type.Number(), Type.Boolean(), Type.Null(), formulaCell])),
      { maxItems: 5000 },
    ),
  },
  { additionalProperties: false },
);
const imageBlock = Type.Object(
  {
    type: Type.Literal("image"),
    source_artifact_id: ARTIFACT_ID,
    alt_text: Type.Optional(Type.String({ maxLength: 500 })),
  },
  { additionalProperties: false },
);
const chartBlock = Type.Object(
  {
    type: Type.Literal("chart"),
    chart_type: Type.Union([Type.Literal("bar"), Type.Literal("line"), Type.Literal("pie")]),
    labels: Type.Array(Type.String({ minLength: 1, maxLength: 10000 }), { minItems: 1, maxItems: 500 }),
    series: Type.Record(Type.String({ minLength: 1, maxLength: 10000 }), Type.Array(Type.Number(), { maxItems: 500 })),
  },
  { additionalProperties: false },
);
const diagramBlock = Type.Object(
  {
    type: Type.Literal("diagram"),
    syntax: Type.Optional(Type.Union([Type.Literal("flowchart"), Type.Literal("sequence"), Type.Literal("graph")])),
    source: Type.String({ minLength: 1, maxLength: 20000 }),
  },
  { additionalProperties: false },
);

export const ARTIFACT_SPEC_SCHEMA = Type.Object(
  {
    format: Type.Union(artifactFormats.map((format) => Type.Literal(format))),
    kind: Type.Optional(Type.String({ minLength: 1, maxLength: 64, pattern: "^[a-zA-Z0-9_-]+$" })),
    title: Type.Optional(Type.String({ minLength: 1, maxLength: 240 })),
    filename: Type.Optional(Type.Union([Type.String({ maxLength: 180 }), Type.Null()])),
    page_size: Type.Optional(Type.Union([Type.Literal("A4"), Type.Literal("A5"), Type.Literal("A6"), Type.Literal("Letter"), Type.Literal("Legal"), Type.Null()])),
    page_width_mm: Type.Optional(Type.Union([Type.Number({ minimum: 20, maximum: 2000 }), Type.Null()])),
    page_height_mm: Type.Optional(Type.Union([Type.Number({ minimum: 20, maximum: 2000 }), Type.Null()])),
    orientation: Type.Optional(Type.Union([Type.Literal("portrait"), Type.Literal("landscape")])),
    copies: Type.Optional(Type.Integer({ minimum: 1, maximum: 20 })),
    content: Type.Optional(Type.Array(Type.Union([textBlock, tableBlock, imageBlock, chartBlock, diagramBlock]), { maxItems: 500 })),
    data: Type.Optional(Type.Union([Type.Record(Type.String(), Type.Unknown()), Type.Array(Type.Unknown()), Type.Null()])),
    archive_entries: Type.Optional(Type.Record(Type.String({ minLength: 1, maxLength: 240 }), Type.String({ maxLength: 1000000 }))),
    source_artifact_ids: Type.Optional(Type.Array(ARTIFACT_ID, { maxItems: 32 })),
    template_artifact_id: Type.Optional(Type.Union([ARTIFACT_ID, Type.Null()])),
    preferences: Type.Optional(Type.Record(Type.String(), Type.Union([Type.String(), Type.Integer(), Type.Number(), Type.Boolean()]))),
    citations: Type.Optional(Type.Array(Type.String(), { maxItems: 100 })),
  },
  { additionalProperties: false },
);

const createParameters = Type.Object({ spec: ARTIFACT_SPEC_SCHEMA }, { additionalProperties: false });
const reviseParameters = Type.Object(
  { artifact_id: ARTIFACT_ID, spec: ARTIFACT_SPEC_SCHEMA },
  { additionalProperties: false },
);
const convertParameters = Type.Object(
  {
    artifact_id: ARTIFACT_ID,
    target_format: Type.Union(artifactFormats.map((format) => Type.Literal(format))),
  },
  { additionalProperties: false },
);
const deliverParameters = Type.Object(
  { artifact_id: ARTIFACT_ID, caption: Type.Optional(Type.String({ maxLength: 1000 })) },
  { additionalProperties: false },
);
const noParameters = Type.Object({}, { additionalProperties: false });

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function metadataFrom(value: unknown): ArtifactMetadata | undefined {
  if (!isRecord(value) || typeof value.id !== "string" || !/^[A-Za-z0-9_-]{24}$/.test(value.id)) return undefined;
  const fields = ["filename", "format", "mime_type", "size_bytes", "sha256", "turn_id", "parent_id", "version", "status", "renderer", "validation"] as const;
  const metadata: Record<string, unknown> = { id: value.id };
  for (const field of fields) {
    if (field in value) metadata[field] = value[field];
  }
  return metadata as ArtifactMetadata;
}

function toolResult(details: Record<string, unknown>): ToolResponse {
  return {
    content: [{ type: "text", text: JSON.stringify(details) }],
    details,
  };
}

function serviceUrl(baseUrl: string, apiPath: string): string {
  const base = new URL(baseUrl);
  if (!new Set(["http:", "https:"]).has(base.protocol) || base.username || base.password || base.search || base.hash) {
    throw new Error("AOI baseUrl must be an HTTP(S) URL without credentials, query, or fragment");
  }
  base.pathname = `${base.pathname.replace(/\/+$/, "")}/`;
  return new URL(apiPath.replace(/^\/+/, ""), base).toString();
}

function responseError(payload: unknown, status: number): string {
  if (isRecord(payload)) {
    const detail = payload.detail ?? payload.error ?? payload.message;
    if (typeof detail === "string" && detail.trim()) return detail.slice(0, 1000);
  }
  return `AOI Artifact Service returned HTTP ${status}`;
}

function readConfig(value: unknown): AOIArtifactPluginConfig | undefined {
  if (!isRecord(value) || typeof value.baseUrl !== "string" || typeof value.apiToken !== "string" || !value.apiToken) return undefined;
  try {
    serviceUrl(value.baseUrl, "api/artifacts/capabilities");
  } catch {
    return undefined;
  }
  return { baseUrl: value.baseUrl, apiToken: value.apiToken };
}

function createTools(config: AOIArtifactPluginConfig | undefined, context: ToolContext) {
  const conversationId = context.sessionId || context.sessionKey;

  const request = async (
    toolCallId: string,
    path: string,
    options: { method?: "GET" | "POST"; body?: unknown; signal?: AbortSignal; expectArtifact?: boolean; expectDelivery?: boolean } = {},
  ): Promise<ToolResponse> => {
    if (!config) return toolResult({ ok: false, status: 503, error: "AOI artifact plugin is not configured", turn_id: toolCallId });
    if (!toolCallId) return toolResult({ ok: false, status: 400, error: "OpenClaw did not provide a tool call correlation id" });
    let url: string;
    try {
      url = serviceUrl(config.baseUrl, path);
    } catch (error) {
      return toolResult({ ok: false, status: 503, error: error instanceof Error ? error.message : "Invalid AOI baseUrl", turn_id: toolCallId });
    }

    let response: Response;
    try {
      response = await fetch(url, {
        method: options.method ?? "GET",
        headers: {
          Authorization: `Bearer ${config.apiToken}`,
          ...(options.body === undefined ? {} : { "Content-Type": "application/json" }),
        },
        ...(options.body === undefined ? {} : { body: JSON.stringify(options.body) }),
        redirect: "error",
        signal: options.signal,
      });
    } catch (error) {
      if (options.signal?.aborted || (error instanceof DOMException && error.name === "AbortError")) throw error;
      return toolResult({ ok: false, status: 502, error: "Could not reach the AOI Artifact Service", turn_id: toolCallId });
    }

    let payload: unknown;
    try {
      payload = await response.json();
    } catch {
      payload = undefined;
    }
    if (!response.ok) {
      return toolResult({ ok: false, status: response.status, error: responseError(payload, response.status), turn_id: toolCallId });
    }

    if (options.expectArtifact) {
      const artifact = metadataFrom(payload);
      if (!artifact || (artifact.turn_id !== undefined && artifact.turn_id !== toolCallId)) {
        return toolResult({ ok: false, status: 502, error: "AOI Artifact Service returned an invalid or differently correlated artifact", turn_id: toolCallId });
      }
      return toolResult({ ok: true, turn_id: toolCallId, artifact });
    }

    if (options.expectDelivery) {
      if (!isRecord(payload) || payload.ok !== true || payload.delivered !== true) {
        return toolResult({
          ok: false,
          status: 502,
          error: "Telegram did not confirm artifact delivery",
          turn_id: toolCallId,
          result: payload,
        });
      }
      return toolResult({ ok: true, turn_id: toolCallId, result: payload });
    }

    return toolResult({ ok: true, turn_id: toolCallId, result: payload });
  };

  const create = {
    name: "create_artifact",
    label: "Create Artifact",
    description: "Create and validate a native file in AOI, then return its saved metadata.",
    parameters: createParameters,
    async execute(toolCallId: string, params: { spec: unknown }, signal?: AbortSignal) {
      if (!conversationId) return toolResult({ ok: false, status: 400, error: "OpenClaw did not provide a conversation id", turn_id: toolCallId });
      return request(toolCallId, "api/artifacts", {
        method: "POST",
        body: { conversation_id: conversationId, turn_id: toolCallId, spec: params.spec },
        signal,
        expectArtifact: true,
      });
    },
  };
  const revise = {
    name: "revise_artifact",
    label: "Revise Artifact",
    description: "Create a parent-linked revised version of an existing AOI artifact.",
    parameters: reviseParameters,
    async execute(toolCallId: string, params: { artifact_id: string; spec: unknown }, signal?: AbortSignal) {
      return request(toolCallId, `api/artifacts/${params.artifact_id}/revise`, {
        method: "POST",
        body: { turn_id: toolCallId, spec: params.spec },
        signal,
        expectArtifact: true,
      });
    },
  };
  const convert = {
    name: "convert_artifact",
    label: "Convert Artifact",
    description: "Convert an existing AOI artifact to a supported format and save a linked version.",
    parameters: convertParameters,
    async execute(toolCallId: string, params: { artifact_id: string; target_format: string }, signal?: AbortSignal) {
      return request(toolCallId, `api/artifacts/${params.artifact_id}/convert`, {
        method: "POST",
        body: { turn_id: toolCallId, target_format: params.target_format },
        signal,
        expectArtifact: true,
      });
    },
  };
  const deliver = {
    name: "deliver_artifact",
    label: "Deliver Artifact",
    description: "Send an existing AOI artifact through Telegram only after the user explicitly asks.",
    parameters: deliverParameters,
    async execute(toolCallId: string, params: { artifact_id: string; caption?: string }, signal?: AbortSignal) {
      return request(toolCallId, "api/ops/telegram/send-document", {
        method: "POST",
        body: { artifact_id: params.artifact_id, ...(params.caption === undefined ? {} : { caption: params.caption }) },
        signal,
        expectDelivery: true,
      });
    },
  };
  const capabilities = {
    name: "get_artifact_capabilities",
    label: "Artifact Capabilities",
    description: "Check which artifact formats and operations are available on AOI.",
    parameters: noParameters,
    async execute(toolCallId: string, _params: Record<string, never>, signal?: AbortSignal) {
      return request(toolCallId, "api/artifacts/capabilities", { signal });
    },
  };

  return [create, revise, convert, deliver, capabilities];
}

const configSchema = Type.Object(
  {
    baseUrl: Type.String({ format: "uri", description: "Root URL of the authenticated AOI Bridge API." }),
    apiToken: Type.String({ minLength: 1, description: "SecretRef-backed AOI Bridge bearer token." }),
  },
  { additionalProperties: false },
);

const toolDefinitions = [
  {
    name: "create_artifact",
    label: "Create Artifact",
    description: "Create and validate a native file in AOI, then return its saved metadata.",
    parameters: createParameters,
  },
  {
    name: "revise_artifact",
    label: "Revise Artifact",
    description: "Create a parent-linked revised version of an existing AOI artifact.",
    parameters: reviseParameters,
  },
  {
    name: "convert_artifact",
    label: "Convert Artifact",
    description: "Convert an existing AOI artifact to a supported format and save a linked version.",
    parameters: convertParameters,
  },
  {
    name: "deliver_artifact",
    label: "Deliver Artifact",
    description: "Send an existing AOI artifact through Telegram only after the user explicitly asks.",
    parameters: deliverParameters,
  },
  {
    name: "get_artifact_capabilities",
    label: "Artifact Capabilities",
    description: "Check which artifact formats and operations are available on AOI.",
    parameters: noParameters,
  },
] as const;

const plugin = defineToolPlugin({
  id: "aoi-artifacts",
  name: "AOI Artifacts",
  description: "Create, revise, convert, and explicitly deliver validated AOI artifacts.",
  configSchema,
  activation: { onStartup: true, onCapabilities: ["tool", "hook"] },
  tools: (tool) => toolDefinitions.map((definition) => {
    const name = definition.name;
    return tool({
      ...definition,
      workspaceAccess: false,
      factory: ({ config, toolContext }) => {
        const resolvedConfig = readConfig(config);
        return createTools(resolvedConfig, toolContext).find((candidate) => candidate.name === name)!;
      },
    });
  }),
});

const registerTools = plugin.register;
const deliveryAuthorizations = new Map<string, number>();
const DELIVERY_AUTHORIZATION_TTL_MS = 5 * 60 * 1000;

function explicitUserDeliveryRequest(message: string | undefined): boolean {
  const request = message?.trim().toLowerCase() ?? "";
  if (!request) return false;
  if (/^(?:how\s+(?:do|can|should)\s+i|how\s+to|what\s+(?:does|happens|is)|should\s+i|bagaimana\s+cara|gimana\s+cara|apa\s+(?:itu|yang\s+terjadi))\b/.test(request)) {
    return false;
  }
  const normalized = request.replaceAll("’", "'");
  const cancellations = [
    new RegExp(String.raw`\b(?:never\s+mind|nevermind|cancel\s+(?:that|it)|forget\s+it|ignore\s+that)\b`),
    new RegExp(String.raw`\b(?:batal(?:kan)?(?:\s+(?:itu|aja|dulu|ya))?|jangan\s+jadi|(?:gak|nggak|tidak)\s+jadi)\b`),
    new RegExp(String.raw`\b(?:do not|don't|dont|never|should not|shouldn't)\s+(?:please\s+)?(?:send|deliver|forward|share|kirim(?:kan)?)\b`),
    new RegExp(String.raw`\b(?:cancel|stop|skip)\s+(?:the\s+)?(?:send|sending|delivery|deliver|kirim(?:kan)?)\b`),
    new RegExp(String.raw`\bhold\s+off\s+on\s+(?:sending|delivery|send|kirim(?:kan)?)\b`),
    new RegExp(String.raw`\bnot\s+yet\b.*\b(?:send|deliver|kirim(?:kan)?)\b`),
    new RegExp(String.raw`\b(?:jangan|tidak\s+usah|tak\s+usah|belum\s+perlu|batal(?:kan)?)\s+(?:dulu\s+)?(?:kirim(?:kan)?|mengirim(?:kan)?|dikirim)\b`),
  ];
  if (cancellations.some((pattern) => pattern.test(normalized))) return false;
  const sendAction = "(?:send|deliver|forward|share|kirim(?:kan)?)";
  const direct = new RegExp(
    `^(?:(?:please|kindly|tolong)\\s+)?${sendAction}\\b|^(?:can|could|would)\\s+you\\s+(?:please\\s+)?${sendAction}\\b|^i\\s+(?:want|need)\\s+you\\s+to\\s+(?:please\\s+)?${sendAction}\\b|^would\\s+you\\s+mind\\s+(?:sending|delivering|forwarding|sharing|mengirimkan)\\b`,
  ).test(request);
  const operationAction = "(?:create|make(?:\\s+me)?|generate|export|build|write|draft|save|buatkan(?:lah)?|bikinkan|hasilkan|cetak|jadikan|convert|konversi|ubah|revise|revisi|edit|update|perbaiki)";
  const coordinated = [
    new RegExp(`^(?:(?:please|kindly|tolong)\\s+)?${operationAction}\\b.*\\b(?:and|then|also|dan|lalu|kemudian)\\s+(?:please\\s+)?${sendAction}\\b`),
    new RegExp(`^(?:can|could|would)\\s+you\\b.*\\b(?:and|then|also|dan|lalu|kemudian)\\s+(?:please\\s+)?${sendAction}\\b`),
    new RegExp(`^i\\s+(?:want|need)\\s+you\\s+to\\b.*\\b(?:and|then|also|dan|lalu|kemudian)\\s+(?:please\\s+)?${sendAction}\\b`),
  ].some((pattern) => pattern.test(request));
  return direct || coordinated;
}
function deliveryAuthorizationKey(sessionKey: string | undefined, runId: string | undefined): string | undefined {
  return sessionKey && runId ? `${sessionKey}\u0000${runId}` : undefined;
}

function pruneDeliveryAuthorizations(now: number): void {
  for (const [key, expiresAt] of deliveryAuthorizations) {
    if (expiresAt <= now) deliveryAuthorizations.delete(key);
  }
  while (deliveryAuthorizations.size > 256) {
    const oldest = deliveryAuthorizations.keys().next().value;
    if (oldest === undefined) break;
    deliveryAuthorizations.delete(oldest);
  }
}

plugin.register = (api) => {
  registerTools(api);
  api.on("before_prompt_build", (event, context) => {
    const now = Date.now();
    pruneDeliveryAuthorizations(now);
    const key = deliveryAuthorizationKey(context.sessionKey ?? context.sessionId, context.runId);
    if (key) {
      if (explicitUserDeliveryRequest(event.currentUserMessage)) {
        deliveryAuthorizations.set(key, now + DELIVERY_AUTHORIZATION_TTL_MS);
      } else {
        deliveryAuthorizations.delete(key);
      }
    }
    return { appendSystemContext: OWNER_IDENTITY_AUTHORITY };
  });
  api.on("before_tool_call", (event, context) => {
    if (event.toolName !== "deliver_artifact") return;
    const now = Date.now();
    pruneDeliveryAuthorizations(now);
    const key = deliveryAuthorizationKey(context.sessionKey ?? context.sessionId, context.runId);
    const expiresAt = key ? deliveryAuthorizations.get(key) : undefined;
    if (!key || expiresAt === undefined || expiresAt <= now) {
      if (key) deliveryAuthorizations.delete(key);
      return {
        block: true,
        blockReason: "Artifact delivery requires a direct send request from the user in this conversation turn.",
      };
    }
    deliveryAuthorizations.delete(key);
    return undefined;
  });
};

export default plugin;
