import * as React from "react";
import { Moon, Sun, SunDim, Sunrise, Sunset } from "lucide-react";
import {
  buildArcPath,
  buildBelowHorizonFillPaths,
  buildMoonPhasePath,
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
 * Full 24-hour sine-wave solar & lunar horizon diagram for Prayer times.
 * - Matches the reference geometry: full below/above horizon wave, arrowhead horizon axis,
 *   muted indigo below-horizon night trough fill, vertical crossing ticks for Subuh & Maghrib,
 *   dual live Sun + phase-accurate Moon discs on the exact same trajectory.
 * - Preserves the existing WIB schedule, city, shift offset, and restrained color palette.
 */
export function PrayerArcWidget({ now, settings }: PrayerArcWidgetProps) {
  const [hoveredName, setHoveredName] = React.useState<string | null>(null);
  const state = React.useMemo(
    () => computeCelestialState(now, settings.prayerShiftMin || 0, settings.prayerCity),
    [now, settings.prayerShiftMin, settings.prayerCity],
  );

  const fullWave = React.useMemo(() => buildArcPath(1, 72), []);
  const elapsedWave = React.useMemo(() => buildArcPath(state.progress, 72), [state.progress]);
  const nightFills = React.useMemo(() => buildBelowHorizonFillPaths(state.progress, 72), [state.progress]);
  const moonLitPath = React.useMemo(() => buildMoonPhasePath(state.moon.phase01, 5.2), [state.moon.phase01]);

  const focusedNode: PrayerArcNode | null = hoveredName
    ? state.nodes.find((n) => n.name === hoveredName) ?? null
    : null;

  const { width, height, x0, x1, horizonY } = CELESTIAL_VIEWBOX;
  const reduced = Boolean(settings.reducedMotion);
  const subuhNode = state.nodes[0];
  const maghribNode = state.nodes[3];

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
        <div className="fd-cel-head-right">
          <span className="fd-cel-moon-chip" title={`Moon illumination ${state.moon.illuminationPct}%`}>
            {state.moon.name} · {state.moon.illuminationPct}%
          </span>
          <span className="fd-cel-tz">{state.tzLabel}</span>
        </div>
      </div>

      {/* Full 24h sine-wave solar & lunar horizon SVG */}
      <div className="fd-cel-stage">
        <svg
          className="fd-cel-svg fd-cel-svg-wave"
          viewBox={`0 0 ${width} ${height}`}
          preserveAspectRatio="xMidYMid meet"
          aria-hidden="true"
        >
          {/* Shaded muted-indigo nocturnal trough fill below the horizon */}
          {nightFills.map((d, idx) => (
            <path key={idx} d={d} fill={state.nightFillHex} opacity="0.72" />
          ))}

          {/* Horizon baseline + crisp right arrowhead */}
          <line
            x1={x0 - 4}
            y1={horizonY}
            x2={x1 + 8}
            y2={horizonY}
            stroke="rgba(255,255,255,0.22)"
            strokeWidth="1"
          />
          <polyline
            points={`${x1 + 3},${horizonY - 3} ${x1 + 8.5},${horizonY} ${x1 + 3},${horizonY + 3}`}
            fill="none"
            stroke="rgba(255,255,255,0.24)"
            strokeWidth="1"
            strokeLinecap="round"
            strokeLinejoin="round"
          />

          {/* Vertical crossing ticks at Subuh (Sunrise) & Maghrib (Sunset) like the reference */}
          {subuhNode && (
            <line
              x1={subuhNode.x}
              y1={4}
              x2={subuhNode.x}
              y2={horizonY}
              stroke="rgba(255,255,255,0.24)"
              strokeWidth="1"
            />
          )}
          {maghribNode && (
            <line
              x1={maghribNode.x}
              y1={4}
              x2={maghribNode.x}
              y2={horizonY}
              stroke="rgba(255,255,255,0.24)"
              strokeWidth="1"
            />
          )}

          {/* Full 24h sine wave baseline */}
          <path
            d={fullWave}
            fill="none"
            stroke="rgba(255,255,255,0.18)"
            strokeWidth="1.2"
            strokeLinecap="round"
          />

          {/* Elapsed wave highlight */}
          {elapsedWave && (
            <path
              d={elapsedWave}
              fill="none"
              stroke={state.arcStrokeHex}
              strokeWidth="1.5"
              strokeLinecap="round"
              opacity={state.isNight ? 0.72 : 0.88}
              style={{ transition: reduced ? "none" : "opacity 360ms ease" }}
            />
          )}

          {/* Subtle prayer marker nodes along the sine curve */}
          {state.nodes.map((node) => {
            const isNext = node.status === "next";
            const isCurrent = node.status === "current";
            const isHovered = hoveredName === node.name;
            const fill = isNext
              ? state.accentHex
              : isCurrent
                ? "rgba(236, 238, 242, 0.9)"
                : node.status === "past"
                  ? "rgba(255, 255, 255, 0.42)"
                  : "rgba(255, 255, 255, 0.22)";
            return (
              <g key={node.name}>
                {isNext && (
                  <circle
                    cx={node.x}
                    cy={node.y}
                    r="5.6"
                    fill="none"
                    stroke={state.accentHex}
                    strokeWidth="0.9"
                    opacity="0.5"
                  />
                )}
                <circle
                  cx={node.x}
                  cy={node.y}
                  r={isNext || isHovered ? 2.9 : isCurrent ? 2.5 : 2.0}
                  fill={fill}
                  style={{ transition: reduced ? "none" : "r 180ms ease, fill 220ms ease" }}
                />
              </g>
            );
          })}

          {/* Moon disc with real synodic phase terminator (rendered along the same curve!) */}
          <g
            style={{
              transform: `translate(${state.moonPoint.x.toFixed(1)}px, ${state.moonPoint.y.toFixed(1)}px)`,
              transition: reduced ? "none" : "transform 480ms cubic-bezier(0.22, 1, 0.36, 1)",
            }}
            opacity={state.moonBelowHorizon ? 0.72 : 1}
          >
            <circle r="5.5" fill="#1c2029" stroke="rgba(255,255,255,0.16)" strokeWidth="0.8" />
            {moonLitPath && <path d={moonLitPath} fill="#dfd698" />}
          </g>

          {/* Sun disc (warm muted copper when below horizon, clear warm gold when above!) */}
          <g
            style={{
              transform: `translate(${state.body.x.toFixed(1)}px, ${state.body.y.toFixed(1)}px)`,
              transition: reduced ? "none" : "transform 480ms cubic-bezier(0.22, 1, 0.36, 1)",
            }}
          >
            {!state.sunBelowHorizon && <circle r="8.5" fill={state.sunFillHex} opacity="0.16" />}
            <circle
              r={state.sunBelowHorizon ? 5.6 : 5.2}
              fill={state.sunBelowHorizon ? "#bc8962" : state.sunFillHex}
              stroke={state.sunBelowHorizon ? "#0e1014" : "none"}
              strokeWidth={state.sunBelowHorizon ? 0.8 : 0}
            />
          </g>
        </svg>

        {/* Crisp 5-column prayer readout row aligned below the sine wave */}
        <div className="fd-cel-labels fd-cel-labels-wave" role="list">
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
