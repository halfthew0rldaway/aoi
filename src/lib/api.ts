import type {
  CausalEdge,
  ChatProviderOverride,
  ChatStatusResponse,
  ChatStreamEvent,
  CouncilStreamEvent,
  HealthStatus,
  MemoryGraphData,
  NodeActionResult,
  NodesResponse,
  PocketDockTask,
  ProtocolMode,
  ProtocolState,
  PulseData,
  SimStreamEvent,
} from "@/types/nexus";

const TOKEN_STORAGE_KEY = "nexus_bridge_token";

export class ApiAuthError extends Error {
  readonly status = 401;

  constructor(message = "Bridge authorization required") {
    super(message);
    this.name = "ApiAuthError";
  }
}

export function getAuthToken(): string | null {
  if (typeof window === "undefined" || !window.localStorage) {
    return null;
  }
  const value = window.localStorage.getItem(TOKEN_STORAGE_KEY);
  return value && value.trim().length > 0 ? value : null;
}

export function setAuthToken(token: string | null): void {
  if (typeof window === "undefined" || !window.localStorage) {
    return;
  }
  const normalized = token?.trim() ?? "";
  if (normalized.length > 0) {
    window.localStorage.setItem(TOKEN_STORAGE_KEY, normalized);
  } else {
    window.localStorage.removeItem(TOKEN_STORAGE_KEY);
  }
}

function buildHeaders(method: string, hasBody: boolean): Headers {
  const headers = new Headers();
  if (hasBody) {
    headers.set("Content-Type", "application/json");
  }
  if (method.toUpperCase() === "POST") {
    const token = getAuthToken();
    if (token) {
      headers.set("Authorization", `Bearer ${token}`);
    }
  }
  return headers;
}

async function ensureOk(response: Response): Promise<Response> {
  if (response.status === 401) {
    throw new ApiAuthError();
  }
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`.trim();
    try {
      const payload = (await response.json()) as { detail?: string };
      if (payload?.detail) {
        detail = payload.detail;
      }
    } catch {
      // Fall back to HTTP status text when error body is not JSON.
    }
    throw new Error(detail);
  }
  return response;
}

async function requestJson<T>(url: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  const hasBody = init.body !== undefined;
  const headers = buildHeaders(method, hasBody);
  if (init.headers) {
    new Headers(init.headers).forEach((val, key) => {
      headers.set(key, val);
    });
  }

  const response = await fetch(url, {
    ...init,
    method,
    headers,
  });
  await ensureOk(response);
  return (await response.json()) as T;
}

function dispatchSseFrame<T>(
  rawFrame: string,
  onEvent: (eventName: string, data: T) => void,
): void {
  const trimmed = rawFrame.trim();
  if (!trimmed) {
    return;
  }

  let eventName = "message";
  const dataLines: string[] = [];

  for (const line of rawFrame.split("\n")) {
    if (!line || line.startsWith(":")) {
      continue;
    }
    if (line.startsWith("event:")) {
      eventName = line.slice(6).trim() || "message";
    } else if (line.startsWith("data:")) {
      dataLines.push(line.slice(5).trimStart());
    }
  }

  if (dataLines.length === 0) {
    return;
  }

  const parsed = JSON.parse(dataLines.join("\n")) as T;
  onEvent(eventName, parsed);
}

export async function parseSseStream<T>(
  response: Response,
  onEvent: (eventName: string, data: T) => void,
): Promise<void> {
  if (!response.body) {
    return;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) {
        break;
      }
      buffer = (buffer + decoder.decode(value, { stream: true })).replace(
        /\r\n/g,
        "\n",
      );

      let boundary = buffer.indexOf("\n\n");
      while (boundary !== -1) {
        const frame = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        dispatchSseFrame(frame, onEvent);
        boundary = buffer.indexOf("\n\n");
      }
    }

    buffer += decoder.decode().replace(/\r\n/g, "\n");
    if (buffer.trim().length > 0) {
      dispatchSseFrame(buffer, onEvent);
    }
  } finally {
    reader.releaseLock();
  }
}

export type CouncilRequestPayload = {
  topic: string;
  include_campus?: boolean;
  include_graph?: boolean;
  include_health?: boolean;
};

export type ProtocolResponse = {
  ok: boolean;
  protocol: ProtocolState;
};

export type ForgetRuleResponse = {
  ok: boolean;
  removed: number;
};

export type LinkEdgeResponse = {
  ok: boolean;
  edge: CausalEdge;
};

export type PocketDockTasksResponse = {
  ok: boolean;
  reachable: boolean;
  tasks: PocketDockTask[];
};

export type PocketDockPushResponse = {
  ok: boolean;
  reachable: boolean;
  applied: number;
  tasks: PocketDockTask[];
};

export type PocketDockTaskPayload = Partial<PocketDockTask> & {
  id: string;
  title: string;
};

export type ChatStreamRequestPayload = {
  messages: Array<{ role: "user" | "assistant"; content: string }>;
  include_memory?: boolean;
  include_pulse?: boolean;
  include_graph?: boolean;
  include_tasks?: boolean;
  voice_mode?: boolean;
  session_id?: string;
  model?: string;
};

function applyProviderHeaders(
  headers: Headers,
  override?: ChatProviderOverride | null,
): void {
  if (!override) return;
  if (override.baseUrl.trim()) {
    headers.set("X-Friday-Provider-Url", override.baseUrl.trim());
  }
  if (override.apiKey.trim()) {
    headers.set("X-Friday-Provider-Key", override.apiKey.trim());
  }
  if (override.model.trim()) {
    headers.set("X-Friday-Model", override.model.trim());
  }
}

export const nexusApi = {
  fetchChatStatus(
    override?: ChatProviderOverride | null,
  ): Promise<ChatStatusResponse> {
    const headers = new Headers();
    applyProviderHeaders(headers, override);
    return requestJson<ChatStatusResponse>("/api/chat/status", { headers });
  },

  async streamChat(
    payload: ChatStreamRequestPayload,
    onEvent: (event: ChatStreamEvent) => void,
    options?: {
      signal?: AbortSignal;
      providerOverride?: ChatProviderOverride | null;
    },
  ): Promise<void> {
    const headers = buildHeaders("POST", true);
    applyProviderHeaders(headers, options?.providerOverride);
    const response = await fetch("/api/chat/stream", {
      method: "POST",
      headers,
      body: JSON.stringify(payload),
      signal: options?.signal,
    });
    await ensureOk(response);
    await parseSseStream<ChatStreamEvent["data"]>(
      response,
      (eventName, data) => {
        if (eventName === "meta" || eventName === "delta" || eventName === "done") {
          onEvent({ type: eventName, data } as ChatStreamEvent);
        }
      },
    );
  },

  fetchHealth(): Promise<HealthStatus> {
    return requestJson<HealthStatus>("/api/health");
  },

  fetchPulse(): Promise<PulseData> {
    return requestJson<PulseData>("/api/pulse");
  },

  setProtocol(mode: ProtocolMode, hours?: number): Promise<ProtocolResponse> {
    return requestJson<ProtocolResponse>("/api/protocol", {
      method: "POST",
      body: JSON.stringify(hours !== undefined ? { mode, hours } : { mode }),
    });
  },

  fetchNodes(): Promise<NodesResponse> {
    return requestJson<NodesResponse>("/api/nodes");
  },

  runNodeAction(
    node: string,
    action: string,
    target?: string,
  ): Promise<NodeActionResult> {
    return requestJson<NodeActionResult>(
      `/api/nodes/${encodeURIComponent(node)}/action`,
      {
        method: "POST",
        body: JSON.stringify(
          target !== undefined ? { action, target } : { action },
        ),
      },
    );
  },

  fetchMemoryGraph(q?: string): Promise<MemoryGraphData> {
    const query = q?.trim();
    const url = query
      ? `/api/memory/graph?q=${encodeURIComponent(query)}`
      : "/api/memory/graph";
    return requestJson<MemoryGraphData>(url);
  },

  forgetRule(query: string): Promise<ForgetRuleResponse> {
    return requestJson<ForgetRuleResponse>("/api/memory/forget", {
      method: "POST",
      body: JSON.stringify({ query }),
    });
  },

  linkEdge(
    cause: string,
    relation: string,
    effect: string,
    confidence?: number,
  ): Promise<LinkEdgeResponse> {
    return requestJson<LinkEdgeResponse>("/api/memory/link", {
      method: "POST",
      body: JSON.stringify(
        confidence !== undefined
          ? { cause, relation, effect, confidence }
          : { cause, relation, effect },
      ),
    });
  },

  async streamSim(
    scenario: string,
    onEvent: (event: SimStreamEvent) => void,
  ): Promise<void> {
    const response = await fetch("/api/sim", {
      method: "POST",
      headers: buildHeaders("POST", true),
      body: JSON.stringify({ scenario }),
    });
    await ensureOk(response);
    await parseSseStream<SimStreamEvent["data"]>(response, (eventName, data) => {
      if (
        eventName === "telemetry" ||
        eventName === "cascade" ||
        eventName === "response"
      ) {
        onEvent({ type: eventName, data } as SimStreamEvent);
      }
    });
  },

  async streamCouncil(
    payload: CouncilRequestPayload,
    onEvent: (event: CouncilStreamEvent) => void,
  ): Promise<void> {
    const response = await fetch("/api/council", {
      method: "POST",
      headers: buildHeaders("POST", true),
      body: JSON.stringify(payload),
    });
    await ensureOk(response);
    await parseSseStream<CouncilStreamEvent["data"]>(
      response,
      (eventName, data) => {
        if (
          eventName === "models" ||
          eventName === "architect" ||
          eventName === "red_team" ||
          eventName === "verdict"
        ) {
          onEvent({ type: eventName, data } as CouncilStreamEvent);
        }
      },
    );
  },

  fetchPocketDockTasks(): Promise<PocketDockTasksResponse> {
    return requestJson<PocketDockTasksResponse>("/api/pocketdock/tasks");
  },

  pushPocketDockTasks(
    tasks: PocketDockTaskPayload[],
  ): Promise<PocketDockPushResponse> {
    return requestJson<PocketDockPushResponse>("/api/pocketdock/push", {
      method: "POST",
      body: JSON.stringify({ tasks }),
    });
  },
};
