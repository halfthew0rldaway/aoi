/**
 * Shared runtime environment detection flags for the AOI Web frontend.
 *
 * Centralizes jsdom detection so test-environment guards stay consistent
 * across components and hooks without copy-pasting user-agent checks.
 */

export const IS_JSDOM =
  typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent);
