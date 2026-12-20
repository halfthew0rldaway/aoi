import * as React from "react";
import type { FridayExpression } from "../types";

export interface Friday2DRigProps {
  expression?: FridayExpression;
  /** Normalized gaze vector (-1..1, -1..1) */
  gazeX?: number;
  gazeY?: number;
  /** Size in CSS pixels */
  size?: number;
  /** Compact mode for the collapsed top-center notch (hides floating hands) */
  compact?: boolean;
  /** Squash & stretch factor when pulling Friday out of the notch */
  pullStretch?: number;
  paused?: boolean;
  reducedMotion?: boolean;
  className?: string;
}

/**
 * Unmistakable 2D adaptation of AOI's existing Friday Mk-II mascot:
 * Aero-Capsule satin ceramic shell, dark obsidian glossy visor,
 * dual ice-cobalt capsule optical eyes with inner iris cores & specular catchlights,
 * right-tilted antenna with cobalt beacon tip, and articulated floating magnetic hands.
 *
 * Implements the exact `manifest.json` desktop_ready_contract channels without
 * running a heavy continuous 3D WebGL renderer.
 */
export function Friday2DRig({
  expression = "neutral",
  gazeX = 0,
  gazeY = 0,
  size = 112,
  compact = false,
  pullStretch = 0,
  paused = false,
  reducedMotion = false,
  className = "",
}: Friday2DRigProps) {
  const [blinking, setBlinking] = React.useState(false);

  // Natural autonomous blinking (suspended when paused, sleepy, or reducedMotion)
  React.useEffect(() => {
    if (paused || reducedMotion || expression === "sleepy") return;
    let alive = true;
    let timer: number;
    const schedule = () => {
      const wait = 2600 + Math.random() * 3400;
      timer = window.setTimeout(() => {
        if (!alive) return;
        setBlinking(true);
        window.setTimeout(() => {
          if (!alive) return;
          setBlinking(false);
          schedule();
        }, 125);
      }, wait);
    };
    schedule();
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, [paused, reducedMotion, expression]);

  const clampedGx = Math.max(-1, Math.min(1, gazeX));
  const clampedGy = Math.max(-1, Math.min(1, gazeY));
  const eyeShiftX = clampedGx * 5.2;
  const eyeShiftY = clampedGy * 3.4;

  // Expression-driven capsule eye geometry
  let eyeScaleY = blinking ? 0.12 : 1.0;
  let eyeScaleX = 1.0;
  let eyeColor = "#7dd3fc";
  let coreColor = "#e0f2fe";
  let headTiltDeg = clampedGx * 4.5;
  let leftBrowPath = "";
  let rightBrowPath = "";
  let mouthPath = "";
  let showBlush = false;
  let antennaGlow = "#60a5fa";

  switch (expression) {
    case "happy":
    case "excited":
      eyeScaleY = blinking ? 0.12 : 0.72;
      eyeScaleX = 1.1;
      eyeColor = "#93c5fd";
      mouthPath = "M 53 67 Q 64 74 75 67";
      showBlush = true;
      antennaGlow = "#38bdf8";
      break;
    case "curious":
      headTiltDeg = -7 + clampedGx * 3;
      leftBrowPath = "M 36 39 Q 45 35 53 39";
      rightBrowPath = "M 75 36 Q 83 32 92 37";
      break;
    case "thinking":
      eyeShiftX > 0 ? (headTiltDeg = 5) : (headTiltDeg = -5);
      eyeScaleY = blinking ? 0.12 : 0.82;
      leftBrowPath = "M 37 39 L 53 41";
      rightBrowPath = "M 75 37 Q 83 34 91 38";
      antennaGlow = "#a78bfa";
      break;
    case "speaking":
      eyeColor = "#7dd3fc";
      mouthPath = "M 56 68 Q 64 73 72 68 Q 64 65 56 68 Z";
      antennaGlow = "#38bdf8";
      break;
    case "listening":
      eyeScaleY = blinking ? 0.12 : 1.12;
      antennaGlow = "#60a5fa";
      break;
    case "surprised":
      eyeScaleY = 1.24;
      eyeScaleX = 1.12;
      mouthPath = "M 60 68 A 4 4.5 0 1 0 68 68 A 4 4.5 0 1 0 60 68";
      antennaGlow = "#fbbf24";
      break;
    case "sleepy":
      eyeScaleY = 0.24;
      eyeColor = "#64748b";
      coreColor = "#94a3b8";
      headTiltDeg = 6;
      break;
    case "annoyed":
      eyeScaleY = 0.62;
      eyeColor = "#f59e0b";
      coreColor = "#fef3c7";
      leftBrowPath = "M 36 37 L 54 43";
      rightBrowPath = "M 92 37 L 74 43";
      mouthPath = "M 56 70 Q 64 67 72 70";
      break;
    case "bored":
      eyeScaleY = 0.45;
      leftBrowPath = "M 36 41 L 54 41";
      rightBrowPath = "M 74 41 L 92 41";
      break;
    default:
      break;
  }

  const stretchX = 1 - Math.min(0.14, pullStretch * 0.12);
  const stretchY = 1 + Math.min(0.18, pullStretch * 0.16);
  const floatClass = !paused && !reducedMotion && !compact ? "friday-rig-float" : "";

  return (
    <svg
      width={size}
      height={compact ? size * 0.85 : size}
      viewBox={compact ? "14 4 100 94" : "0 0 128 118"}
      className={`friday-rig-svg ${floatClass} ${className}`}
      style={{
        transform: `rotate(${headTiltDeg.toFixed(1)}deg) scale(${stretchX.toFixed(3)}, ${stretchY.toFixed(3)})`,
        transition: reducedMotion ? "none" : "transform 180ms cubic-bezier(0.22, 1, 0.36, 1)",
        overflow: "visible",
      }}
      role="img"
      aria-label={`Friday Mk-II (${expression})`}
    >
      <defs>
        <linearGradient id="fridayCeramic" x1="0%" y1="0%" x2="0%" y2="100%">
          <stop offset="0%" stopColor="#f8fafc" />
          <stop offset="55%" stopColor="#e2e8f0" />
          <stop offset="100%" stopColor="#cbd5e1" />
        </linearGradient>
        <linearGradient id="fridayVisor" x1="0%" y1="0%" x2="0%" y2="100%">
          <stop offset="0%" stopColor="#141824" />
          <stop offset="55%" stopColor="#090c14" />
          <stop offset="100%" stopColor="#05070c" />
        </linearGradient>
        <linearGradient id="fridayVisorSheen" x1="0%" y1="0%" x2="100%" y2="100%">
          <stop offset="0%" stopColor="#ffffff" stopOpacity="0.18" />
          <stop offset="45%" stopColor="#93c5fd" stopOpacity="0.04" />
          <stop offset="100%" stopColor="#ffffff" stopOpacity="0" />
        </linearGradient>
        <filter id="fridayEyeGlow" x="-30%" y="-30%" width="160%" height="160%">
          <feGaussianBlur stdDeviation="2.1" result="blur" />
          <feMerge>
            <feMergeNode in="blur" />
            <feMergeNode in="SourceGraphic" />
          </feMerge>
        </filter>
      </defs>

      {/* Right-tilted robotic antenna (exact Friday Mk-II silhouette) */}
      <g className={!paused && !reducedMotion ? "friday-antenna" : ""}>
        <line
          x1="83"
          y1="26"
          x2="92"
          y2="11"
          stroke="#cbd5e1"
          strokeWidth="3.6"
          strokeLinecap="round"
        />
        <circle cx="93" cy="10" r="4.2" fill={antennaGlow} filter="url(#fridayEyeGlow)" />
        <circle cx="92" cy="8.8" r="1.4" fill="#ffffff" opacity="0.8" />
      </g>

      {/* Left & right metallic ear-cup stabilizers */}
      <rect x="16" y="42" width="10" height="28" rx="5" fill="#334155" stroke="#64748b" strokeWidth="1" />
      <rect x="102" y="42" width="10" height="28" rx="5" fill="#334155" stroke="#64748b" strokeWidth="1" />

      {/* Main Aero-Capsule satin ceramic head shell */}
      <rect
        x="21"
        y="22"
        width="86"
        height="68"
        rx="32"
        fill="url(#fridayCeramic)"
        stroke="#94a3b8"
        strokeWidth="1.2"
      />
      {/* Chin dark collar accent */}
      <rect x="44" y="87" width="40" height="6" rx="3" fill="#1e293b" />

      {/* Recessed Obsidian glossy visor */}
      <rect
        x="28"
        y="30"
        width="72"
        height="52"
        rx="22"
        fill="url(#fridayVisor)"
        stroke="#1e293b"
        strokeWidth="1.8"
      />
      {/* Subtle optical glass reflection arc */}
      <path
        d="M 38 35 Q 64 31 90 35 Q 84 44 64 43 Q 44 44 38 35 Z"
        fill="url(#fridayVisorSheen)"
      />

      {/* Gaze-tracked optical display contents */}
      <g
        style={{
          transform: `translate(${eyeShiftX.toFixed(1)}px, ${eyeShiftY.toFixed(1)}px)`,
          transition: reducedMotion ? "none" : "transform 110ms ease-out",
        }}
      >
        {/* Optional subtle cheek blush for happy/excited states */}
        {showBlush && (
          <>
            <ellipse cx="38" cy="66" rx="5.5" ry="2.6" fill="#60a5fa" opacity="0.28" />
            <ellipse cx="90" cy="66" rx="5.5" ry="2.6" fill="#60a5fa" opacity="0.28" />
          </>
        )}

        {/* Left & Right Capsule Optical Eyes */}
        {[46, 82].map((cx, idx) => (
          <g
            key={idx}
            transform={`translate(${cx}, 54) scale(${eyeScaleX}, ${eyeScaleY})`}
            style={{
              transition: reducedMotion ? "none" : "transform 120ms cubic-bezier(0.22, 1, 0.36, 1)",
            }}
          >
            {/* Outer optical aperture glow */}
            <rect
              x="-8.2"
              y="-12.2"
              width="16.4"
              height="24.4"
              rx="8.2"
              fill={eyeColor}
              filter="url(#fridayEyeGlow)"
            />
            {/* Inner bright optical core */}
            <rect x="-5.4" y="-8.8" width="10.8" height="17.6" rx="5.4" fill={coreColor} opacity="0.92" />
            {/* Specular catchlight */}
            <circle cx="-2.2" cy="-4.6" r="2.2" fill="#ffffff" opacity="0.95" />
          </g>
        ))}

        {/* Expressive Robotic Brows */}
        {leftBrowPath && (
          <path d={leftBrowPath} stroke="#e2e8f0" strokeWidth="2.4" strokeLinecap="round" fill="none" />
        )}
        {rightBrowPath && (
          <path d={rightBrowPath} stroke="#e2e8f0" strokeWidth="2.4" strokeLinecap="round" fill="none" />
        )}

        {/* Expressive Mouth / Speaking Viseme */}
        {mouthPath && (
          <path
            d={mouthPath}
            stroke="#93c5fd"
            strokeWidth="2.2"
            strokeLinecap="round"
            fill={expression === "speaking" ? "#38bdf8" : "none"}
            opacity={expression === "speaking" ? 0.85 : 0.9}
          />
        )}
      </g>

      {/* Articulated Floating Magnetic Hands (hidden in compact notch pill) */}
      {!compact && (
        <>
          <g className={!paused && !reducedMotion ? "friday-hand-l" : ""}>
            <rect
              x="6"
              y="84"
              width="17"
              height="22"
              rx="8.5"
              fill="url(#fridayCeramic)"
              stroke="#94a3b8"
              strokeWidth="1"
            />
            <ellipse cx="14.5" cy="95" rx="3.4" ry="4.5" fill="#0f172a" />
            <rect x="10.5" y="106" width="8" height="2.6" rx="1.3" fill="#7dd3fc" opacity="0.8" />
          </g>
          <g className={!paused && !reducedMotion ? "friday-hand-r" : ""}>
            <rect
              x="105"
              y="84"
              width="17"
              height="22"
              rx="8.5"
              fill="url(#fridayCeramic)"
              stroke="#94a3b8"
              strokeWidth="1"
            />
            <ellipse cx="113.5" cy="95" rx="3.4" ry="4.5" fill="#0f172a" />
            <rect x="109.5" y="106" width="8" height="2.6" rx="1.3" fill="#7dd3fc" opacity="0.8" />
          </g>
        </>
      )}
    </svg>
  );
}
