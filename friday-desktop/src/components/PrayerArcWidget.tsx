import * as React from "react";
import { Moon, Sun, SunDim, Sunrise, Sunset } from "lucide-react";
import {
  buildArcPath,
  CELESTIAL_VIEWBOX,
  computeCelestialState,
  type PrayerArcNode,
} from "../lib/celestial";
import type { DesktopSettings } from "../types";

export interface PrayerArcWidgetProps {
  now: Date;
  settings: DesktopSettings;
}

function PhaseIcon({ name, size = 11 }: { name: string; size?: number }) {
  if (name === "Subuh") return <Sunrise size={size} />;
  if (name === "Dzuhur") return <Sun size={size} />;
  if (name === "Ashar") return <SunDim size={size} />;
  if (name === "Maghrib") return <Sunset size={size} />;
  return <Moon size={size} />;
}

/**
 * Solar & lunar horizon timeline for Prayer times.
 * Open-canvas geometry (zero nested card boxes), preserving the exact WIB schedule,
 * city, shift offset, and restrained warm-to-calm time-of-day palette.
 */
export function PrayerArcWidget({ now, settings }: PrayerArcWidgetProps) {
  const [hoveredName, setHoveredName] = React.useState<string | null>(null);
  const state = React.useMemo(
    () => computeCelestialState(now, settings.prayerShiftMin || 0),
    [now, settings.prayerShiftMin],
  );

  const fullArc = React.useMemo(() => buildArcPath(1, 44), []);
  const elapsedArc = React.useMemo(() => buildArcPath(state.progress, 44), [state.progress]);

  const focusedNode: PrayerArcNode | null = hoveredName
    ? state.nodes.find((n) => n.name === hoveredName) ?? null
    : null;

  const { width, height, x0, x1, horizonY } = CELESTIAL_VIEWBOX;
  const cx = state.body.x;
  const cy = state.body.y;
  const reduced = Boolean(settings.reducedMotion);

  return (
    <div
      className={`fd-celestial-wrap ${state.isNight ? "night" : "day"}`}
      role="region"
      aria-label={`Prayer schedule for ${settings.prayerCity}, next is ${state.next.name} at ${state.next.time}`}
      style={
        {
          ["--fd-cel-accent" as string]: state.accentHex,
          ["--fd-cel-stroke" as string]: state.arcStrokeHex,
        } as React.CSSProperties
      }
    >
      {/* Top header row — open canvas, crisp typographic hierarchy */}
      <div className="fd-cel-head">
        <div className="fd-cel-head-left">
          <span className="fd-cel-phase-glyph" aria-hidden="true">
            <PhaseIcon name={focusedNode ? focusedNode.name : state.next.name} size={12} />
          </span>
          <div className="fd-cel-head-copy">
            <div className="fd-cel-title-line">
              <strong className="fd-cel-next-name">{focusedNode ? focusedNode.name : state.next.name}</strong>
              <span className="fd-cel-next-time">{focusedNode ? focusedNode.time : state.next.time}</span>
              <span className="fd-cel-phase-tag">{state.phaseLabel}</span>
            </div>
            <div className="fd-cel-sub-line">
              {focusedNode ? (
                <span style={{ textTransform: "capitalize" }}>
                  {focusedNode.status === "next"
                    ? `Next · in ${state.next.countdown}`
                    : focusedNode.status === "current"
                      ? "Current prayer window"
                      : focusedNode.status}
                </span>
              ) : (
                <>
                  <span className="fd-cel-countdown">In {state.next.countdown}</span>
                  <span className="fd-act-meta-sep">·</span>
                  <span>{settings.prayerCity}</span>
                  {settings.prayerShiftMin ? (
                    <span className="fd-cel-shift">
                      {settings.prayerShiftMin > 0 ? `+${settings.prayerShiftMin}m` : `${settings.prayerShiftMin}m`}
                    </span>
                  ) : null}
                </>
              )}
            </div>
          </div>
        </div>
        <span className="fd-cel-tz">WIB</span>
      </div>

      {/* Curved solar / lunar horizon SVG */}
      <div className="fd-cel-stage">
        <svg
          className="fd-cel-svg"
          viewBox={`0 0 ${width} ${height}`}
          preserveAspectRatio="xMidYMid meet"
          aria-hidden="true"
        >
          {/* Quiet horizon baseline */}
          <line
            x1={x0 - 12}
            y1={horizonY}
            x2={x1 + 12}
            y2={horizonY}
            stroke="rgba(255,255,255,0.09)"
            strokeWidth="1"
          />

          {/* Subtle future path (dashed arc) */}
          <path
            d={fullArc}
            fill="none"
            stroke="rgba(255,255,255,0.14)"
            strokeWidth="1.25"
            strokeDasharray="2.5 4"
            strokeLinecap="round"
          />

          {/* Elapsed arc segment */}
          {elapsedArc && (
            <path
              d={elapsedArc}
              fill="none"
              stroke={state.arcStrokeHex}
              strokeWidth="1.8"
              strokeLinecap="round"
              opacity={state.isNight ? 0.65 : 0.85}
              style={{ transition: reduced ? "none" : "opacity 400ms ease" }}
            />
          )}

          {/* Prayer marker dots along the curve */}
          {state.nodes.map((node) => {
            const isNext = node.status === "next";
            const isCurrent = node.status === "current";
            const isHovered = hoveredName === node.name;
            const fill = isNext
              ? state.accentHex
              : isCurrent
                ? "rgba(236, 238, 242, 0.85)"
                : node.status === "past"
                  ? "rgba(255, 255, 255, 0.34)"
                  : "rgba(255, 255, 255, 0.18)";
            return (
              <g key={node.name}>
                {isNext && (
                  <circle
                    cx={node.x}
                    cy={node.y}
                    r="6.2"
                    fill="none"
                    stroke={state.accentHex}
                    strokeWidth="1"
                    opacity="0.45"
                  />
                )}
                <circle
                  cx={node.x}
                  cy={node.y}
                  r={isNext || isHovered ? 3.4 : isCurrent ? 2.8 : 2.2}
                  fill={fill}
                  style={{ transition: reduced ? "none" : "r 180ms ease, fill 220ms ease" }}
                />
                {/* Subtle vertical stem connecting node down toward its label */}
                <line
                  x1={node.x}
                  y1={node.y + 4.5}
                  x2={node.x}
                  y2={horizonY}
                  stroke={isNext ? state.accentHex : "rgba(255,255,255,0.06)"}
                  strokeWidth={isNext ? 0.9 : 0.7}
                  strokeDasharray="1.5 2.5"
                  opacity={isNext ? 0.55 : 0.7}
                />
              </g>
            );
          })}

          {/* Live celestial body: subtle sun disc (day) or crescent moon (night) */}
          <g
            className="fd-cel-body"
            style={{
              transform: `translate(${cx.toFixed(1)}px, ${cy.toFixed(1)}px)`,
              transition: reduced ? "none" : "transform 480ms cubic-bezier(0.22, 1, 0.36, 1)",
            }}
          >
            {state.isNight ? (
              <>
                <circle r="7.5" fill={state.accentHex} opacity="0.14" />
                <path
                  d="M 1.5 -5 A 5.2 5.2 0 1 0 5.4 3.4 A 4.2 4.2 0 1 1 1.5 -5 Z"
                  fill={state.accentHex}
                />
              </>
            ) : (
              <>
                <circle r="8.5" fill={state.accentHex} opacity="0.14" />
                <circle r="4.6" fill={state.accentHex} />
                <circle cx="-1.1" cy="-1.1" r="1.4" fill="#fff8e8" opacity="0.55" />
              </>
            )}
          </g>
        </svg>

        {/* Accessible, hairline-free prayer labels row aligned cleanly below the horizon */}
        <div className="fd-cel-labels" role="list">
          {state.nodes.map((node) => {
            const isNext = node.status === "next";
            const isCurrent = node.status === "current";
            const isPast = node.status === "past";
            return (
              <button
                key={node.name}
                type="button"
                role="listitem"
                className={`fd-cel-node-btn ${isNext ? "next" : isCurrent ? "current" : isPast ? "past" : ""}`}
                onMouseEnter={() => setHoveredName(node.name)}
                onMouseLeave={() => setHoveredName(null)}
                onFocus={() => setHoveredName(node.name)}
                onBlur={() => setHoveredName(null)}
                aria-label={`${node.name} at ${node.time} (${node.status})`}
              >
                <span className="fd-cel-node-name">{node.name}</span>
                <span className="fd-cel-node-time">{node.time}</span>
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
}
