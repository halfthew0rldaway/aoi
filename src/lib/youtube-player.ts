export type YouTubeErrorCode = 2 | 5 | 100 | 101 | 150 | 153;

export interface YouTubeErrorInfo {
  code: number;
  title: string;
  description: string;
  isRestriction: boolean;
  isConfigError: boolean;
}

export const TRUSTED_YOUTUBE_ORIGINS: ReadonlySet<string> = new Set([
  "https://www.youtube.com",
  "https://www.youtube-nocookie.com",
  "https://youtube.com",
  "https://youtube-nocookie.com",
]);

export const DOCUMENTED_YOUTUBE_ERROR_CODES: ReadonlySet<number> = new Set([
  2, 5, 100, 101, 150, 153,
]);

/**
 * Maps official YouTube IFrame Player API error codes to accurate, user-facing diagnostics.
 * Reference: https://developers.google.com/youtube/iframe_api_reference#onError
 */
export function getYouTubeErrorInfo(code: number): YouTubeErrorInfo {
  switch (code) {
    case 2:
      return {
        code,
        title: "Invalid playback request",
        description:
          "YouTube rejected the video parameter or ID (Error 2). Try opening the original link directly.",
        isRestriction: false,
        isConfigError: true,
      };
    case 5:
      return {
        code,
        title: "HTML5 playback error",
        description:
          "This video could not be played in the browser's HTML5 player (Error 5). Try retrying or opening it on YouTube.",
        isRestriction: false,
        isConfigError: false,
      };
    case 100:
      return {
        code,
        title: "Video unavailable",
        description:
          "This video was removed, set to private, or cannot be found (Error 100).",
        isRestriction: false,
        isConfigError: false,
      };
    case 101:
    case 150:
      return {
        code,
        title: "Embedding disabled by owner",
        description: `The video owner does not allow playback in embedded players (Error ${code}).`,
        isRestriction: true,
        isConfigError: false,
      };
    case 153:
      return {
        code,
        title: "Missing HTTP Referer (Error 153)",
        description:
          "YouTube rejected the embed because the HTTP Referer header or client identification was missing (Error 153). Check browser privacy extensions or referrer settings, or open directly on YouTube.",
        isRestriction: false,
        isConfigError: true,
      };
    default:
      return {
        code,
        title: `YouTube playback error (Error ${code})`,
        description:
          "The embedded YouTube player could not load this video. You can retry or watch it directly on YouTube.",
        isRestriction: false,
        isConfigError: false,
      };
  }
}

/**
 * Returns the current browser HTTP(S) origin at runtime, never hardcoding dev origins.
 * Returns null in non-HTTP contexts (e.g. SSR, file://, opaque "null" origin).
 */
export function getRuntimeHttpOrigin(): string | null {
  if (typeof window === "undefined" || !window.location) return null;
  const { protocol, origin } = window.location;
  if ((protocol !== "http:" && protocol !== "https:") || !origin || origin === "null") {
    return null;
  }
  return origin;
}

/**
 * Constructs a privacy-enhanced YouTube embed URL configured for the official
 * IFrame Player API with the active runtime origin parameter.
 */
export function buildYouTubeEmbedUrl(videoId: string): string {
  const params = new URLSearchParams({
    enablejsapi: "1",
    rel: "0",
  });
  const origin = getRuntimeHttpOrigin();
  if (origin) {
    params.set("origin", origin);
  }
  return `https://www.youtube-nocookie.com/embed/${videoId}?${params.toString()}`;
}

export interface YTPlayerInstance {
  destroy?: () => void;
  addEventListener?: (event: string, listener: (e: { data: number }) => void) => void;
  removeEventListener?: (event: string, listener: (e: { data: number }) => void) => void;
  getPlayerState?: () => number;
  getVolume?: () => number;
  isMuted?: () => boolean;
  getPlaybackRate?: () => number;
  getCurrentTime?: () => number;
  getDuration?: () => number;
}

export interface YTNamespace {
  Player: new (
    element: HTMLElement | string,
    options?: {
      events?: {
        onReady?: (event: { target: YTPlayerInstance }) => void;
        onError?: (event: { data: number; target: YTPlayerInstance }) => void;
        onStateChange?: (event: { data: number; target: YTPlayerInstance }) => void;
      };
    },
  ) => YTPlayerInstance;
}

declare global {
  interface Window {
    YT?: YTNamespace;
    onYouTubeIframeAPIReady?: () => void;
  }
}

const YT_API_SCRIPT_SRC = "https://www.youtube.com/iframe_api";
const YT_API_LOAD_TIMEOUT_MS = 10_000;

let ytApiPromise: Promise<YTNamespace | null> | null = null;

/**
 * Lazily loads the official YouTube IFrame Player API once per page session.
 * Returns null gracefully if the script fails to load (e.g. offline/adblocker/test env).
 */
export function loadYouTubeIframeApi(): Promise<YTNamespace | null> {
  if (typeof window === "undefined" || typeof document === "undefined") {
    return Promise.resolve(null);
  }
  if (window.YT && typeof window.YT.Player === "function") {
    return Promise.resolve(window.YT);
  }
  if (ytApiPromise) {
    return ytApiPromise;
  }

  ytApiPromise = new Promise<YTNamespace | null>((resolve) => {
    let settled = false;
    const finish = (yt: YTNamespace | null) => {
      if (settled) return;
      settled = true;
      window.clearTimeout(timeoutId);
      if (!yt) {
        // Allow retry on future mounts if transient network failure occurred
        ytApiPromise = null;
      }
      resolve(yt);
    };

    const timeoutId = window.setTimeout(() => {
      finish(window.YT && typeof window.YT.Player === "function" ? window.YT : null);
    }, YT_API_LOAD_TIMEOUT_MS);

    const prevReady = window.onYouTubeIframeAPIReady;
    window.onYouTubeIframeAPIReady = () => {
      try {
        prevReady?.();
      } catch {
        // ignore errors from third-party callbacks
      }
      finish(window.YT && typeof window.YT.Player === "function" ? window.YT : null);
    };

    const existing = document.querySelector<HTMLScriptElement>(
      `script[src="${YT_API_SCRIPT_SRC}"]`,
    );
    if (!existing) {
      const script = document.createElement("script");
      script.src = YT_API_SCRIPT_SRC;
      script.async = true;
      script.referrerPolicy = "strict-origin-when-cross-origin";
      script.onerror = () => finish(null);
      document.head.appendChild(script);
    }
  });

  return ytApiPromise;
}

/**
 * Strictly validates a YouTube postMessage event and extracts a numeric error code if present.
 * Used as a hardened complementary fallback alongside the official YT.Player onError event.
 */
export function parseYouTubePostMessageError(
  evt: Pick<MessageEvent, "origin" | "source" | "data">,
  expectedWindow: Window | null | undefined,
): number | null {
  if (!expectedWindow || evt.source !== expectedWindow) {
    return null;
  }
  if (!TRUSTED_YOUTUBE_ORIGINS.has(evt.origin)) {
    return null;
  }

  let payload: unknown = evt.data;
  if (typeof payload === "string") {
    const trimmed = payload.trim();
    if (!trimmed.startsWith("{")) return null;
    try {
      payload = JSON.parse(trimmed);
    } catch {
      return null;
    }
  }

  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    return null;
  }

  const record = payload as Record<string, unknown>;
  let rawCode: unknown = null;

  if (record.event === "onError" && typeof record.info === "number") {
    rawCode = record.info;
  } else if (
    record.event === "infoDelivery" &&
    record.info &&
    typeof record.info === "object" &&
    !Array.isArray(record.info)
  ) {
    const info = record.info as Record<string, unknown>;
    if (typeof info.playerError === "number") {
      rawCode = info.playerError;
    } else if (typeof info.errorCode === "number") {
      rawCode = info.errorCode;
    } else if (typeof info.error === "number") {
      rawCode = info.error;
    }
  } else if (
    record.info &&
    typeof record.info === "object" &&
    !Array.isArray(record.info) &&
    typeof (record.info as Record<string, unknown>).error === "number"
  ) {
    rawCode = (record.info as Record<string, unknown>).error;
  } else if (typeof record.error === "number") {
    rawCode = record.error;
  }

  if (typeof rawCode !== "number" || !Number.isInteger(rawCode) || rawCode <= 0) {
    return null;
  }
  // Accept all documented YouTube IFrame error codes (2, 5, 100, 101, 150, 153)
  // as well as future numeric error codes >= 100 returned by onError.
  if (DOCUMENTED_YOUTUBE_ERROR_CODES.has(rawCode) || (record.event === "onError" && rawCode >= 2)) {
    return rawCode;
  }
  return null;
}

/**
 * Reset internal API loader cache (test helper only).
 */
export function _resetYouTubeApiLoaderForTests(): void {
  ytApiPromise = null;
}
