import * as React from "react";

import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import { cn } from "@/lib/utils";

export type FridayCompanionState =
  | "idle"
  | "listening"
  | "processing"
  | "searching"
  | "using_tools"
  | "analyzing"
  | "responding"
  | "complete"
  | "error";

export interface FridayCompanionProps {
  state: FridayCompanionState;
  statusLabel?: string;
  size?: "sm" | "md" | "lg";
  className?: string;
}

const STATE_META: Record<
  FridayCompanionState,
  {
    ringStroke: string;
    coreFill: string;
    accentStroke: string;
    label: string;
    orbitClass: string;
  }
> = {
  idle: {
    ringStroke: "rgba(244, 244, 245, 0.28)",
    coreFill: "#e4e4e7",
    accentStroke: "#60a5fa",
    label: "Ready",
    orbitClass: "animate-companion-orbit",
  },
  listening: {
    ringStroke: "rgba(96, 165, 250, 0.72)",
    coreFill: "#93c5fd",
    accentStroke: "#3b82f6",
    label: "Listening",
    orbitClass: "animate-companion-orbit-fast",
  },
  processing: {
    ringStroke: "rgba(96, 165, 250, 0.55)",
    coreFill: "#bfdbfe",
    accentStroke: "#60a5fa",
    label: "Thinking",
    orbitClass: "animate-companion-orbit-fast",
  },
  searching: {
    ringStroke: "rgba(56, 189, 248, 0.65)",
    coreFill: "#7dd3fc",
    accentStroke: "#38bdf8",
    label: "Searching",
    orbitClass: "animate-companion-orbit-fast",
  },
  using_tools: {
    ringStroke: "rgba(167, 139, 250, 0.65)",
    coreFill: "#c4b5fd",
    accentStroke: "#a78bfa",
    label: "Using tools",
    orbitClass: "animate-companion-orbit-fast",
  },
  analyzing: {
    ringStroke: "rgba(250, 204, 21, 0.6)",
    coreFill: "#fde047",
    accentStroke: "#facc15",
    label: "Analyzing",
    orbitClass: "animate-companion-orbit-fast",
  },
  responding: {
    ringStroke: "rgba(96, 165, 250, 0.68)",
    coreFill: "#eff6ff",
    accentStroke: "#3b82f6",
    label: "Responding",
    orbitClass: "animate-companion-orbit-fast",
  },
  complete: {
    ringStroke: "rgba(74, 222, 128, 0.58)",
    coreFill: "#86efac",
    accentStroke: "#22c55e",
    label: "Done",
    orbitClass: "animate-companion-orbit",
  },
  error: {
    ringStroke: "rgba(248, 113, 113, 0.7)",
    coreFill: "#fca5a5",
    accentStroke: "#ef4444",
    label: "Needs attention",
    orbitClass: "",
  },
};

const PIXEL_SIZE: Record<"sm" | "md" | "lg", number> = {
  sm: 24,
  md: 42,
  lg: 84,
};

/**
 * Original AOI visual entity ("Aoi Aperture Core"):
 * Lightweight geometric SVG companion reflecting real Friday runtime state.
 * Pauses automatically when hidden or offscreen; respects prefers-reduced-motion.
 */
export const FridayCompanion = React.memo(function FridayCompanion({
  state,
  statusLabel,
  size = "md",
  className,
}: FridayCompanionProps) {
  const reducedMotion = usePrefersReducedMotion();
  const rootRef = React.useRef<HTMLDivElement>(null);
  const [visible, setVisible] = React.useState(true);
  const [tabVisible, setTabVisible] = React.useState(() =>
    typeof document === "undefined" ? true : !document.hidden,
  );

  React.useEffect(() => {
    const onVis = () => setTabVisible(!document.hidden);
    document.addEventListener("visibilitychange", onVis);
    return () => document.removeEventListener("visibilitychange", onVis);
  }, []);

  React.useEffect(() => {
    const el = rootRef.current;
    if (!el || typeof IntersectionObserver === "undefined") return;
    const obs = new IntersectionObserver(([entry]) => setVisible(entry.isIntersecting));
    obs.observe(el);
    return () => obs.disconnect();
  }, []);

  const meta = STATE_META[state];
  const px = PIXEL_SIZE[size];
  const animate = !reducedMotion && visible && tabVisible;
  const activeState = state !== "idle" && state !== "complete";

  return (
    <div
      ref={rootRef}
      role="img"
      aria-label={`Friday status: ${statusLabel || meta.label}`}
      className={cn("inline-flex items-center gap-2 select-none", className)}
    >
      <svg
        width={px}
        height={px}
        viewBox="0 0 64 64"
        fill="none"
        aria-hidden="true"
        className="shrink-0 overflow-visible"
      >
        {/* Subtle outer calibrated reticle */}
        <circle
          cx="32"
          cy="32"
          r="27"
          stroke={meta.ringStroke}
          strokeWidth={size === "sm" ? 2.2 : 1.3}
          strokeDasharray={activeState ? "18 7 6 7" : "3 5"}
          className={animate ? meta.orbitClass : undefined}
        />

        {/* Secondary tilted harmonic arc */}
        <ellipse
          cx="32"
          cy="32"
          rx="21"
          ry="13"
          transform="rotate(-28 32 32)"
          stroke={meta.accentStroke}
          strokeOpacity={activeState ? 0.65 : 0.28}
          strokeWidth={size === "sm" ? 1.8 : 1.1}
          className={animate && activeState ? "animate-companion-pulse" : undefined}
        />

        {/* Sculpted diamond-prism aperture */}
        <path
          d="M32 14L44 32L32 50L20 32Z"
          stroke="rgba(244, 244, 245, 0.35)"
          strokeWidth={size === "sm" ? 1.8 : 1.2}
          fill="rgba(14, 14, 18, 0.9)"
          className={animate ? "animate-companion-breathe" : undefined}
        />

        {/* Expressive iris core */}
        <circle
          cx="32"
          cy="32"
          r={activeState ? 6.2 : 5}
          fill={meta.coreFill}
          className={animate ? "animate-companion-breathe" : undefined}
        />
        <circle
          cx="34"
          cy="30"
          r="1.6"
          fill="#09090b"
          opacity={state === "error" ? 0.85 : 0.45}
        />

        {/* Orbital satellite node */}
        <g className={animate ? meta.orbitClass : undefined}>
          <circle cx="32" cy="5" r={size === "sm" ? 2.6 : 2.1} fill={meta.accentStroke} />
        </g>
      </svg>

      {statusLabel && size !== "lg" && (
        <span className="font-mono text-[11px] text-[var(--text-secondary)]">
          {statusLabel}
        </span>
      )}
    </div>
  );
});
