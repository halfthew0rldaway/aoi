import * as React from "react";
import type { AnimationIntensity, FridayExpression, MascotPose } from "../types";

export interface Friday2DRigProps {
  expression?: FridayExpression;
  /** Reusable mascot pose overlaid on top of the exact Friday Mk-II rig */
  pose?: MascotPose;
  /** Normalized gaze vector (-1..1, -1..1) */
  gazeX?: number;
  gazeY?: number;
  /** Size in CSS pixels */
  size?: number;
  /** Compact mode for the collapsed top-center notch (hides floating hands unless gesturing) */
  compact?: boolean;
  /** Show gesturing magnetic hand even in compact notch pop-out poses */
  showGestureHand?: boolean;
  /** Squash & stretch factor when pulling Friday out of the notch */
  pullStretch?: number;
  /** Pause autonomous blinking & idle motion (also true when hidden) */
  paused?: boolean;
  hidden?: boolean;
  reducedMotion?: boolean;
  intensity?: AnimationIntensity;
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
  pose = "idle",
  gazeX = 0,
  gazeY = 0,
  size = 112,
  compact = false,
  showGestureHand = false,
  pullStretch = 0,
  paused = false,
  hidden = false,
  reducedMotion = false,
  intensity = "balanced",
  className = "",
}: Friday2DRigProps) {
  const uid = React.useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const ceramicId = `fridayCeramic-${uid}`;
  const visorId = `fridayVisor-${uid}`;
  const sheenId = `fridayVisorSheen-${uid}`;
  const glowId = `fridayEyeGlow-${uid}`;

  const [blinking, setBlinking] = React.useState(false);
  const motionOff = paused || hidden || reducedMotion;

  // Natural autonomous blinking (suspended when paused, hidden, reducedMotion, or sleeping slowly)
  React.useEffect(() => {
    if (motionOff) return;
    let alive = true;
    let outerTimer: number;
    let innerTimer: number;
    const isSleepy = expression === "sleepy" || pose === "sleepy";
    const schedule = () => {
      const wait = isSleepy ? 4200 + Math.random() * 2800 : 2600 + Math.random() * 3400;
      outerTimer = window.setTimeout(() => {
        if (!alive) return;
        setBlinking(true);
        innerTimer = window.setTimeout(() => {
          if (!alive) return;
          setBlinking(false);
          schedule();
        }, isSleepy ? 260 : 125);
      }, wait);
    };
    schedule();
    return () => {
      alive = false;
      window.clearTimeout(outerTimer);
      window.clearTimeout(innerTimer);
    };
  }, [motionOff, expression, pose]);

  const effectiveExpr: FridayExpression =
    expression !== "neutral"
      ? expression
      : pose === "welcome" || pose === "greeting" || pose === "wave" || pose === "happy" || pose === "goodbye"
        ? "happy"
        : pose === "celebration"
          ? "excited"
          : pose === "thinking" || pose === "working"
            ? "thinking"
            : pose === "talking"
              ? "speaking"
              : pose === "sleepy"
                ? "sleepy"
                : pose === "error"
                  ? "annoyed"
                  : pose === "reminder" || pose === "peek"
                    ? "curious"
                    : "neutral";

  const clampedGx = Math.max(-1, Math.min(1, gazeX));
  const clampedGy = Math.max(-1, Math.min(1, gazeY));
  const eyeShiftX = clampedGx * 5.2;
  const eyeShiftY = clampedGy * 3.4;

  // Expression-driven capsule eye geometry (restrained semantic colors)
  let eyeScaleY = blinking ? 0.12 : 1.0;
  let eyeScaleX = 1.0;
  let eyeColor = "#7dd3fc";
  let coreColor = "#e0f2fe";
  let headTiltDeg = clampedGx * 4.2;
  let leftBrowPath = "";
  let rightBrowPath = "";
  let mouthPath = "";
  let showBlush = false;
  let antennaGlow = "#6b93c8";

  switch (effectiveExpr) {
    case "happy":
    case "excited":
      eyeScaleY = blinking ? 0.12 : 0.72;
      eyeScaleX = 1.1;
      eyeColor = "#89c4f4";
      mouthPath = "M 53 67 Q 64 74 75 67";
      showBlush = true;
      antennaGlow = "#5fa4d4";
      break;
    case "curious":
      headTiltDeg = -6.5 + clampedGx * 2.8;
      leftBrowPath = "M 36 39 Q 45 35 53 39";
      rightBrowPath = "M 75 36 Q 83 32 92 37";
      antennaGlow = "#8d86c9";
      break;
    case "thinking":
      headTiltDeg = eyeShiftX > 0 ? 4.5 : -4.5;
      eyeScaleY = blinking ? 0.12 : 0.82;
      leftBrowPath = "M 37 39 L 53 41";
      rightBrowPath = "M 75 37 Q 83 34 91 38";
      antennaGlow = "#98a3b8";
      break;
    case "speaking":
      eyeColor = "#7dd3fc";
      mouthPath = "M 56 68 Q 64 73 72 68 Q 64 65 56 68 Z";
      antennaGlow = "#68b7e2";
      break;
    case "listening":
      eyeScaleY = blinking ? 0.12 : 1.12;
      headTiltDeg = 2.0 + clampedGx * 2.2;
      antennaGlow = "#6b93c8";
      break;
    case "surprised":
      eyeScaleY = 1.24;
      eyeScaleX = 1.12;
      mouthPath = "M 60 68 A 4 4.5 0 1 0 68 68 A 4 4.5 0 1 0 60 68";
      antennaGlow = "#d49b4f";
      break;
    case "sleepy":
      eyeScaleY = blinking ? 0.12 : 0.28;
      eyeColor = "#6c788a";
      coreColor = "#98a3b3";
      mouthPath = "M 60 69 Q 64 72 68 69";
      headTiltDeg = 5.5;
      antennaGlow = "#6c788a";
      break;
    case "annoyed":
      eyeScaleY = 0.62;
      eyeColor = "#d98952";
      coreColor = "#fef3c7";
      leftBrowPath = "M 36 37 L 54 43";
      rightBrowPath = "M 92 37 L 74 43";
      mouthPath = "M 56 70 Q 64 67 72 70";
      antennaGlow = "#d16868";
      break;
    case "bored":
      eyeScaleY = 0.45;
      leftBrowPath = "M 36 41 L 54 41";
      rightBrowPath = "M 74 41 L 92 41";
      break;
    default:
      break;
  }

  // Subtle pose adjustments without altering the silhouette
  if (pose === "welcome" || pose === "greeting" || pose === "wave") {
    headTiltDeg = (pose === "wave" ? -5.5 : -3.5) + clampedGx * 2.2;
    antennaGlow = "#5fa4d4";
  } else if (pose === "working") {
    headTiltDeg = 2.5 + clampedGx * 2;
    antennaGlow = "#6b93c8";
  } else if (pose === "error") {
    headTiltDeg = 0;
    antennaGlow = "#d16868";
  } else if (pose === "reminder") {
    antennaGlow = "#d49b4f";
    headTiltDeg = -3;
    mouthPath = mouthPath || "M 57 68 Q 64 71 71 68";
  } else if (pose === "peek") {
    headTiltDeg = -4.5;
  } else if (pose === "goodbye") {
    headTiltDeg = 4.5;
  } else if (pose === "celebration") {
    mouthPath = "M 51 66 Q 64 77 77 66";
    showBlush = true;
    antennaGlow = "#4ca678";
  }

  const stretchX = 1 - Math.min(0.14, pullStretch * 0.12);
  const stretchY = 1 + Math.min(0.18, pullStretch * 0.16);
  // Derive semantic animation class even when driven via expression alone (e.g. listening/curious)
  const animState =
    pose !== "idle"
      ? pose
      : effectiveExpr === "listening"
        ? "listening"
        : effectiveExpr === "curious"
          ? "curious"
          : effectiveExpr === "thinking"
            ? "thinking"
            : effectiveExpr === "speaking"
              ? "talking"
              : effectiveExpr === "happy" || effectiveExpr === "excited"
                ? "happy"
                : effectiveExpr === "sleepy"
                  ? "sleepy"
                  : effectiveExpr === "annoyed"
                    ? "error"
                    : "idle";
  const poseClass = !motionOff && animState !== "idle" ? `friday-pose-${animState}` : "";
  const floatClass = !motionOff && !compact && animState === "idle" ? "friday-rig-float" : "";
  const intensityClass = `friday-int-${intensity}`;
  const isGesturing =
    pose === "welcome" ||
    pose === "greeting" ||
    pose === "wave" ||
    pose === "working" ||
    pose === "reminder" ||
    pose === "celebration" ||
    pose === "goodbye";
  const renderHands = !compact || (showGestureHand && isGesturing);

  const leftHandCls = motionOff
    ? ""
    : pose === "celebration"
      ? "friday-hand-cheer-l"
      : pose === "working"
        ? "friday-hand-work-l"
        : "friday-hand-l";
  const rightHandCls = motionOff
    ? ""
    : pose === "welcome" || pose === "greeting" || pose === "wave"
      ? "friday-hand-wave"
      : pose === "working"
        ? "friday-hand-work-r"
        : pose === "goodbye"
          ? "friday-hand-goodbye"
          : pose === "reminder"
            ? "friday-hand-raise"
            : pose === "celebration"
              ? "friday-hand-cheer-r"
              : "friday-hand-r";

  return (
    <svg
      width={size}
      height={compact ? size * 0.85 : size}
      viewBox={compact && !renderHands ? "14 4 100 94" : "0 0 128 118"}
      className={`friday-rig-svg ${intensityClass} ${className}`}
      style={{ overflow: "visible" }}
      role="img"
      aria-label={`Friday Mk-II (${animState !== "idle" ? animState : effectiveExpr})`}
    >
      <defs>
        <linearGradient id={ceramicId} x1="0%" y1="0%" x2="0%" y2="100%">
          <stop offset="0%" stopColor="#f8fafc" />
          <stop offset="55%" stopColor="#e2e8f0" />
          <stop offset="100%" stopColor="#cbd5e1" />
        </linearGradient>
        <linearGradient id={visorId} x1="0%" y1="0%" x2="0%" y2="100%">
          <stop offset="0%" stopColor="#141824" />
          <stop offset="55%" stopColor="#090c14" />
          <stop offset="100%" stopColor="#05070c" />
        </linearGradient>
        <linearGradient id={sheenId} x1="0%" y1="0%" x2="100%" y2="100%">
          <stop offset="0%" stopColor="#ffffff" stopOpacity="0.18" />
          <stop offset="45%" stopColor="#93c5fd" stopOpacity="0.04" />
          <stop offset="100%" stopColor="#ffffff" stopOpacity="0" />
        </linearGradient>
        <filter id={glowId} x="-30%" y="-30%" width="160%" height="160%">
          <feGaussianBlur stdDeviation="1.6" result="blur" />
          <feMerge>
            <feMergeNode in="blur" />
            <feMergeNode in="SourceGraphic" />
          </feMerge>
        </filter>
      </defs>

      {/* Outer CSS animation layer — isolated from inline gaze/stretch so keyframes NEVER snap! */}
      <g className={`friday-pose-layer ${floatClass} ${poseClass}`}>
        <g
          className="friday-tilt-layer"
          style={{
            transform: `rotate(${headTiltDeg.toFixed(1)}deg) scale(${stretchX.toFixed(3)}, ${stretchY.toFixed(3)})`,
            transition: reducedMotion ? "none" : "transform 220ms cubic-bezier(0.22, 1, 0.36, 1)",
          }}
        >
          {/* Right-tilted robotic antenna (exact Friday Mk-II silhouette) */}
          <g className={!motionOff ? `friday-antenna friday-ant-${animState}` : ""}>
            <line
              x1="83"
              y1="26"
              x2="92"
              y2="11"
              stroke="#cbd5e1"
              strokeWidth="3.6"
              strokeLinecap="round"
            />
            <circle
              cx="93"
              cy="10"
              r="4.2"
              fill={antennaGlow}
              filter={`url(#${glowId})`}
              style={{ transition: reducedMotion ? "none" : "fill 240ms ease" }}
            />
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
            fill={`url(#${ceramicId})`}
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
            fill={`url(#${visorId})`}
            stroke="#1e293b"
            strokeWidth="1.8"
          />
          {/* Subtle optical glass reflection arc */}
          <path
            d="M 38 35 Q 64 31 90 35 Q 84 44 64 43 Q 44 44 38 35 Z"
            fill={`url(#${sheenId})`}
          />

          {/* Gaze-tracked optical display contents */}
          <g
            className={!motionOff && (animState === "thinking" || animState === "working") ? "friday-eyes-drift" : ""}
            style={{
              transform: `translate(${eyeShiftX.toFixed(1)}px, ${eyeShiftY.toFixed(1)}px)`,
              transition: reducedMotion ? "none" : "transform 130ms cubic-bezier(0.22, 1, 0.36, 1)",
            }}
          >
            {/* Optional subtle cheek blush for happy/excited states */}
            {showBlush && (
              <>
                <ellipse cx="38" cy="66" rx="5.5" ry="2.6" fill="#60a5fa" opacity="0.22" />
                <ellipse cx="90" cy="66" rx="5.5" ry="2.6" fill="#60a5fa" opacity="0.22" />
              </>
            )}

            {/* Left & Right Capsule Optical Eyes */}
            {[46, 82].map((cx, idx) => (
              <g
                key={idx}
                transform={`translate(${cx}, 54) scale(${eyeScaleX}, ${eyeScaleY})`}
                style={{
                  transition: reducedMotion ? "none" : "transform 115ms cubic-bezier(0.2, 0.8, 0.2, 1)",
                }}
              >
                <rect
                  x="-8.2"
                  y="-12.2"
                  width="16.4"
                  height="24.4"
                  rx="8.2"
                  fill={eyeColor}
                  filter={`url(#${glowId})`}
                  style={{ transition: reducedMotion ? "none" : "fill 220ms ease" }}
                />
                <rect
                  x="-5.4"
                  y="-8.8"
                  width="10.8"
                  height="17.6"
                  rx="5.4"
                  fill={coreColor}
                  opacity="0.92"
                  style={{ transition: reducedMotion ? "none" : "fill 220ms ease" }}
                />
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
                className={!motionOff && (animState === "talking" || effectiveExpr === "speaking") ? "friday-mouth-talk" : ""}
                stroke="#93c5fd"
                strokeWidth="2.2"
                strokeLinecap="round"
                fill={effectiveExpr === "speaking" || animState === "talking" ? "#38bdf8" : "none"}
                opacity={effectiveExpr === "speaking" || animState === "talking" ? 0.88 : 0.9}
              />
            )}
          </g>

          {/* Articulated Floating Magnetic Hands (hidden in resting compact pill, visible on gestures & floating mode) */}
          {renderHands && (
            <>
              <g className={leftHandCls}>
                <rect
                  x="6"
                  y="84"
                  width="17"
                  height="22"
                  rx="8.5"
                  fill={`url(#${ceramicId})`}
                  stroke="#94a3b8"
                  strokeWidth="1"
                />
                <ellipse cx="14.5" cy="95" rx="3.4" ry="4.5" fill="#0f172a" />
                <rect x="10.5" y="106" width="8" height="2.6" rx="1.3" fill="#7dd3fc" opacity="0.8" />
              </g>
              <g className={rightHandCls}>
                <rect
                  x="105"
                  y="84"
                  width="17"
                  height="22"
                  rx="8.5"
                  fill={`url(#${ceramicId})`}
                  stroke="#94a3b8"
                  strokeWidth="1"
                />
                <ellipse cx="113.5" cy="95" rx="3.4" ry="4.5" fill="#0f172a" />
                <rect x="109.5" y="106" width="8" height="2.6" rx="1.3" fill="#7dd3fc" opacity="0.8" />
              </g>
            </>
          )}
        </g>
      </g>
    </svg>
  );
}
