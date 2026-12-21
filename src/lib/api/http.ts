/**
 * Shared HTTP & SSE transport helpers for AOI Bridge frontend API clients.
 * Centralizes Bearer token persistence, 401 ApiAuthError handling, FastAPI
 * 422 detail formatting, blob downloads, and streaming SSE frame parsing.
 */

const TOKEN_STORAGE_KEY = "nexus_bridge_token";

/** Detail text the backend sends when the presented credential is rejected. */
const CREDENTIAL_REJECTED_DETAIL = "Unauthorized";

export class ApiAuthError extends Error {
  readonly status = 401;
  /**
   * True only when the bridge actively rejected a credential — i.e. re-entering the
   * token could plausibly fix it. Other 401-shaped failures (a provider's own auth
   * error surfacing through a tool, or a tokenless deployment refusing a private
   * route) are marked non-recoverable so they never raise the global token modal.
   */
  readonly recoverable: boolean;

  constructor(message = "Bridge authorization required", recoverable = false) {
    super(message);
    this.name = "ApiAuthError";
    this.recoverable = recoverable;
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

export function buildHeaders(
  method: string,
  hasBody: boolean,
  authenticatedRead = false,
): Headers {
  const headers = new Headers();
  if (hasBody) {
    headers.set("Content-Type", "application/json");
  }
  const upper = method.toUpperCase();
  if (authenticatedRead || upper === "POST" || upper === "PUT" || upper === "PATCH" || upper === "DELETE") {
    const token = getAuthToken();
    if (token) {
      headers.set("Authorization", `Bearer ${token}`);
    }
  }
  return headers;
}

export async function ensureOk(response: Response): Promise<Response> {
  if (response.status === 401) {
    // Only prompt for a token when the bridge itself rejected the credential. Anything
    // else that happens to be 401 (upstream provider auth, an intentionally closed
    // private route) would send the user chasing a token that cannot help.
    let recoverable = false;
    try {
      const payload = (await response.clone().json()) as { detail?: unknown };
      recoverable = payload?.detail === CREDENTIAL_REJECTED_DETAIL;
    } catch {
      // Non-JSON 401: treat as a closed route, not a credential problem.
    }
    throw new ApiAuthError(CREDENTIAL_REJECTED_DETAIL, recoverable);
  }
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`.trim();
    try {
      const payload = (await response.json()) as {
        detail?: string | Array<{ msg?: string; loc?: unknown[] }> | Record<string, unknown>;
      };
      if (typeof payload?.detail === "string" && payload.detail.trim()) {
        detail = payload.detail;
      } else if (Array.isArray(payload?.detail) && payload.detail.length > 0) {
        detail = payload.detail
          .map((item) => {
            if (typeof item === "string") return item;
            if (item && typeof item === "object") {
              const loc = Array.isArray(item.loc) ? item.loc.slice(1).join(".") : "";
              const msg = typeof item.msg === "string" ? item.msg : JSON.stringify(item);
              return loc ? `${loc}: ${msg}` : msg;
            }
            return String(item);
          })
          .join("; ");
      } else if (payload?.detail && typeof payload.detail === "object") {
        detail = JSON.stringify(payload.detail);
      }
    } catch {
      // Fall back to HTTP status text when error body is not JSON.
    }
    throw new Error(detail);
  }
  return response;
}

export async function requestJson<T>(
  url: string,
  init: RequestInit = {},
  authenticatedRead = false,
): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  const hasBody = init.body !== undefined;
  const headers = buildHeaders(method, hasBody, authenticatedRead);
  if (init.headers) {
    new Headers(init.headers).forEach((val, key) => {
      headers.set(key, val);
    });
  }

  const response = await fetch(url, {
    ...init,
    method,
    headers,
    credentials: "same-origin",
  });
  await ensureOk(response);
  return (await response.json()) as T;
}

export async function requestArtifactBlob(
  url: string,
  signal?: AbortSignal,
): Promise<Blob> {
  const response = await fetch(url, {
    method: "GET",
    headers: buildHeaders("GET", false, true),
    signal,
    // Private artifact bytes are authorized by the owner session cookie, not by a
    // bearer token the browser must never hold. This must stay same-origin.
    credentials: "same-origin",
  });
  await ensureOk(response);
  return response.blob();
}

/**
 * Whether an error should raise the global token prompt.
 *
 * Polling loops, several surfaces loading at once, and background refreshes all
 * produce bursts of identical 401s. Prompting per-error turns one expired session
 * into a modal loop, so this gate is the single decision point and the prompt itself
 * dedupes while it is already open.
 */
export function requiresCredentialPrompt(error: unknown): boolean {
  return error instanceof ApiAuthError && error.recoverable;
}

export function createArtifactTurnId(): string {
  return typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
    ? crypto.randomUUID()
    : `artifact-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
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
