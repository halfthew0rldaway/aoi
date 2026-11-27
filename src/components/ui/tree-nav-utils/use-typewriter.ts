import * as React from "react";

const REDUCED_MOTION_QUERY = "(prefers-reduced-motion: reduce)";

function getReducedMotionSnapshot(): boolean {
  if (
    typeof window === "undefined" ||
    typeof window.matchMedia !== "function"
  ) {
    return false;
  }
  return Boolean(window.matchMedia(REDUCED_MOTION_QUERY)?.matches);
}

/**
 * Tracks the user's `prefers-reduced-motion: reduce` setting safely across
 * SSR, jsdom, and live browser preference changes.
 */
export function usePrefersReducedMotion(): boolean {
  const [reduced, setReduced] = React.useState<boolean>(
    getReducedMotionSnapshot,
  );

  React.useEffect(() => {
    if (
      typeof window === "undefined" ||
      typeof window.matchMedia !== "function"
    ) {
      return;
    }

    const mediaQuery = window.matchMedia(REDUCED_MOTION_QUERY);
    if (!mediaQuery) return;
    setReduced(Boolean(mediaQuery.matches));

    const onChange = (event: MediaQueryListEvent) => {
      setReduced(event.matches);
    };

    if (typeof mediaQuery.addEventListener === "function") {
      mediaQuery.addEventListener("change", onChange);
      return () => mediaQuery.removeEventListener("change", onChange);
    }

    mediaQuery.addListener?.(onChange);
    return () => mediaQuery.removeListener?.(onChange);
  }, []);

  return reduced;
}

export interface UseTypewriterOptions {
  /** Milliseconds per character reveal. */
  speedMs?: number;
  /** Disable animation and show full text immediately. */
  enabled?: boolean;
}

/**
 * Incrementally reveals text while honoring `prefers-reduced-motion`.
 */
export function useTypewriter(
  text: string,
  { speedMs = 18, enabled = true }: UseTypewriterOptions = {},
): string {
  const reducedMotion = usePrefersReducedMotion();
  const skipAnimation = !enabled || reducedMotion || speedMs <= 0;
  const [visibleCount, setVisibleCount] = React.useState<number>(() =>
    skipAnimation ? text.length : 0,
  );

  React.useEffect(() => {
    if (skipAnimation) {
      setVisibleCount(text.length);
      return;
    }

    setVisibleCount(0);
    if (text.length === 0) return;

    const timer = window.setInterval(() => {
      setVisibleCount((prev) => {
        if (prev >= text.length) {
          window.clearInterval(timer);
          return prev;
        }
        return prev + 1;
      });
    }, speedMs);

    return () => window.clearInterval(timer);
  }, [text, speedMs, skipAnimation]);

  return skipAnimation ? text : text.slice(0, visibleCount);
}
