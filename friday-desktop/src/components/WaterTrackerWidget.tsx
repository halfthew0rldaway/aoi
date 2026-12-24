import * as React from "react";
import { Bell, BellOff, Droplets, History, Plus, RotateCcw, Trash2, Undo2, X } from "lucide-react";
import {
  clampDrinkMl,
  getHydrationMilestones,
  getTotalWaterMl,
  type WaterLedgerState,
} from "../lib/waterLedger";
import type { DesktopSettings } from "../types";

export interface WaterTrackerWidgetProps {
  ledger: WaterLedgerState;
  settings: DesktopSettings;
  waterPulse: boolean;
  waterCelebrating: boolean;
  onAdd: (ml: number) => void;
  onRemove: (id: string) => void;
  onUndo: () => void;
  onReset: () => void;
  onUpdateSettings: (next: DesktopSettings) => void;
}

/**
 * Living liquid-fill hydration widget on the open notch canvas.
 * Fill height is driven strictly by the persisted ledger total — never by animation state.
 */
export function WaterTrackerWidget({
  ledger,
  settings,
  waterPulse,
  waterCelebrating,
  onAdd,
  onRemove,
  onUndo,
  onReset,
  onUpdateSettings,
}: WaterTrackerWidgetProps) {
  const [historyOpen, setHistoryOpen] = React.useState(false);
  const [customOpen, setCustomOpen] = React.useState(false);
  const [customText, setCustomText] = React.useState("300");
  const [customErr, setCustomErr] = React.useState(false);
  const clipId = React.useId().replace(/[^a-zA-Z0-9_-]/g, "");

  const bottle = settings.waterBottleMl || 250;
  const goal = Math.max(250, settings.waterGoalMl);
  const waterMl = getTotalWaterMl(ledger);
  const reduced = Boolean(settings.reducedMotion);

  // Smooth animated ledger readout & pour-in trigger (never snaps 100% -> overfill!)
  const [displayMl, setDisplayMl] = React.useState(waterMl);
  const displayMlRef = React.useRef(waterMl);
  const prevMlRef = React.useRef(waterMl);
  const [pourKey, setPourKey] = React.useState(0);
  const [pourActive, setPourActive] = React.useState(false);

  React.useEffect(() => {
    const prev = prevMlRef.current;
    prevMlRef.current = waterMl;
    if (reduced) {
      displayMlRef.current = waterMl;
      setDisplayMl(waterMl);
      setPourActive(false);
      return;
    }
    let pourTimer: number | undefined;
    if (waterMl > prev) {
      setPourKey((k) => k + 1);
      setPourActive(true);
      pourTimer = window.setTimeout(() => setPourActive(false), 760);
    }
    const startVal = displayMlRef.current;
    const delta = waterMl - startVal;
    if (Math.abs(delta) < 1) {
      displayMlRef.current = waterMl;
      setDisplayMl(waterMl);
      return () => {
        if (pourTimer !== undefined) window.clearTimeout(pourTimer);
      };
    }
    const startAt = performance.now();
    const durMs = Math.min(1350, Math.max(900, Math.abs(delta) * 2.1));
    let raf = 0;
    const tick = (now: number) => {
      const t = Math.min(1, (now - startAt) / durMs);
      const eased = 1 - Math.pow(1 - t, 2.2);
      const cur = startVal + delta * eased;
      displayMlRef.current = cur;
      setDisplayMl(cur);
      if (t < 1) {
        raf = window.requestAnimationFrame(tick);
      } else {
        displayMlRef.current = waterMl;
        setDisplayMl(waterMl);
      }
    };
    raf = window.requestAnimationFrame(tick);
    return () => {
      window.cancelAnimationFrame(raf);
      if (pourTimer !== undefined) window.clearTimeout(pourTimer);
    };
  }, [waterMl, reduced]);

  const rawRatio = waterMl / goal;
  const rawPct = Math.round(rawRatio * 100);
  const shownPct = Math.round((displayMl / goal) * 100);
  const clampedPct = Math.min(100, rawPct);
  const remainingMl = Math.max(0, goal - displayMl);
  const isGoalReached = waterMl >= goal;
  const isOverflowing = waterMl > goal;
  const overflowMl = Math.max(0, waterMl - goal);
  const shownOverflowMl = Math.max(0, displayMl - goal);
  const overflowIntensity = isOverflowing ? Math.min(1, overflowMl / Math.max(400, goal * 0.5)) : 0;
  const milestones = getHydrationMilestones(waterMl, goal);

  // Vessel geometry inside 72×106 viewBox (rim is y=10, inner bottom y=92)
  const fillRange = 76; // 0..100% maps y=92 -> y=16; overflowing surges right over the brim y=5!
  const fillHeight = Math.round((clampedPct / 100) * fillRange);
  const surfaceY = isOverflowing ? 5 : isGoalReached ? 10 : 92 - fillHeight;
  const spillOpacity = isOverflowing ? Number((0.62 + overflowIntensity * 0.38).toFixed(2)) : 0;
  const puddleScale = isOverflowing ? Number((0.58 + overflowIntensity * 0.52).toFixed(2)) : 0.08;
  const streamDurSec = (2.1 - overflowIntensity * 0.95).toFixed(2);

  const submitCustom = (e: React.FormEvent) => {
    e.preventDefault();
    const parsed = clampDrinkMl(Number(customText));
    if (parsed === null) {
      setCustomErr(true);
      return;
    }
    setCustomErr(false);
    onAdd(parsed);
    setCustomOpen(false);
  };

  return (
    <div
      className={`fd-liq-layout ${waterPulse ? "pulse" : ""} ${isGoalReached ? "goal-hit" : ""} ${isOverflowing ? "overflowing" : ""} ${reduced ? "reduced" : ""}`}
      role="region"
      aria-label={`Hydration tracker: ${(waterMl / 1000).toFixed(2)} of ${(goal / 1000).toFixed(1)} liters (${rawPct}%)`}
    >
      {/* Left: Sculpted vessel with clipped dual-layer sine wave + real "luber" spillover when > 100% */}
      <div className="fd-liq-vessel-col">
        <div className="fd-liq-vessel-wrap" aria-hidden="true">
          {(waterCelebrating || isOverflowing) && !reduced && (
            <div className={`fd-water-burst ${isOverflowing ? "ambient" : ""}`}>
              <span className="b1" />
              <span className="b2" />
              <span className="b3" />
              <span className="b4" />
              <span className="b5" />
              <span className="b6" />
            </div>
          )}
          {(waterPulse || isOverflowing) && !reduced && (
            <div className={`fd-liq-drops ${isOverflowing ? "rim-splash" : ""}`}>
              <span className="d1" />
              <span className="d2" />
              {isOverflowing && (
                <>
                  <span className="d3" />
                  <span className="d4" />
                </>
              )}
            </div>
          )}
          <svg width="66" height="96" viewBox="0 0 72 106" className="fd-liq-svg">
            <defs>
              <clipPath id={`fdVesselClip-${clipId}`}>
                <path d="M 10 10 L 62 10 L 57 86 A 9 9 0 0 1 48 95 L 24 95 A 9 9 0 0 1 15 86 Z" />
              </clipPath>
              <linearGradient id={`fdSpillGrad-${clipId}`} x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor="#9cd3f5" stopOpacity="0.95" />
                <stop offset="55%" stopColor="#4f8ebe" stopOpacity="0.88" />
                <stop offset="100%" stopColor="#35688f" stopOpacity="0.55" />
              </linearGradient>
            </defs>

            {/* Always-mounted puddle beneath base: smoothly expands ONLY once streams reach bottom! */}
            <g
              className={`fd-liq-puddle ${isOverflowing ? "active" : ""}`}
              style={{
                opacity: isOverflowing ? 1 : 0,
                transform: `translate(36px, 98px) scale(${puddleScale}, ${isOverflowing ? 1 : 0.35})`,
              }}
            >
              <ellipse
                cx="0"
                cy="0"
                rx="30"
                ry="4.2"
                fill="#4f8ebe"
                opacity={Math.min(0.48, 0.24 + overflowIntensity * 0.24)}
              />
              {!reduced && isOverflowing && (
                <>
                  <ellipse className="fd-liq-ripple r1" cx="0" cy="0" rx="18" ry="3.2" fill="none" stroke="#89c4e8" strokeWidth="1" />
                  <ellipse className="fd-liq-ripple r2" cx="0" cy="0" rx="18" ry="3.2" fill="none" stroke="#9cd3f5" strokeWidth="0.9" />
                </>
              )}
            </g>

            {/* Vessel outline & restrained inner base */}
            <path
              d="M 10 10 L 62 10 L 57 86 A 9 9 0 0 1 48 95 L 24 95 A 9 9 0 0 1 15 86 Z"
              fill="#11161f"
              stroke={isOverflowing ? "rgba(137,196,232,0.52)" : isGoalReached ? "rgba(137,196,232,0.34)" : "rgba(255,255,255,0.14)"}
              strokeWidth="1.4"
              style={{ transition: reduced ? "none" : "stroke 520ms ease" }}
            />

            {/* Animated pour-in stream on water add (Stage 0: pours into surface before rise/spill!) */}
            {!reduced && pourActive && (
              <g key={pourKey} className="fd-liq-pour" aria-hidden="true">
                <path
                  d="M 36 -10 Q 37.5 6 36 26"
                  fill="none"
                  stroke="#9cd3f5"
                  strokeWidth="3.8"
                  strokeLinecap="round"
                  pathLength={1}
                  className="fd-liq-pour-jet"
                />
                <ellipse
                  cx="36"
                  cy={Math.max(10, surfaceY + 3)}
                  rx="12"
                  ry="2.8"
                  fill="none"
                  stroke="#e0f2fe"
                  strokeWidth="1.4"
                  className="fd-liq-pour-ring"
                />
              </g>
            )}

            {/* Animated liquid fill clipped inside the vessel */}
            <g clipPath={`url(#fdVesselClip-${clipId})`}>
              <g
                className={`fd-liq-level ${pourActive && !reduced ? "slosh" : ""}`}
                style={{
                  transform: `translateY(${surfaceY}px)`,
                  transition: reduced ? "none" : "transform 860ms cubic-bezier(0.16, 1, 0.3, 1)",
                }}
              >
                {/* Back wave (slow, muted steel-blue) */}
                {(fillHeight > 0 || isOverflowing) && (
                  <g className={reduced ? "" : "fd-liq-wave-back"}>
                    <path
                      d="M -72 2 Q -54 -4 -36 2 T 0 2 T 36 2 T 72 2 T 108 2 T 144 2 L 144 100 L -72 100 Z"
                      fill="#35688f"
                      opacity="0.72"
                    />
                  </g>
                )}
                {/* Front wave (faster crest when overflowing!) */}
                {(fillHeight > 0 || isOverflowing) && (
                  <g className={reduced ? "" : `fd-liq-wave-front ${isOverflowing ? "fast" : ""}`}>
                    <path
                      d="M -72 3 Q -54 8 -36 3 T 0 3 T 36 3 T 72 3 T 108 3 T 144 3 L 144 100 L -72 100 Z"
                      fill={isOverflowing ? "#5ba0d4" : "#4f8ebe"}
                    />
                    <path
                      d="M -72 3 Q -54 8 -36 3 T 0 3 T 36 3 T 72 3 T 108 3 T 144 3"
                      fill="none"
                      stroke={isOverflowing ? "#bae6fd" : "#89c4e8"}
                      strokeWidth={isOverflowing ? "1.9" : "1.6"}
                      opacity="0.88"
                    />
                  </g>
                )}
              </g>

              {/* Rising micro-bubbles inside the liquid */}
              {!reduced && (fillHeight >= 18 || isOverflowing) && (
                <g className={`fd-liq-bubbles ${isOverflowing ? "fast" : ""}`} aria-hidden="true">
                  <circle className="fd-liq-bub b1" cx="24" cy="86" r="1.4" fill="#e0f2fe" />
                  <circle className="fd-liq-bub b2" cx="44" cy="90" r="1.8" fill="#bae6fd" />
                  <circle className="fd-liq-bub b3" cx="35" cy="84" r="1.1" fill="#e0f2fe" />
                  <circle className="fd-liq-bub b4" cx="50" cy="80" r="1.3" fill="#e0f2fe" />
                  <circle className="fd-liq-bub b5" cx="20" cy="78" r="1.2" fill="#bae6fd" />
                </g>
              )}

              {/* Subtle diagonal glass sheen sweep */}
              {!reduced && (
                <rect
                  className="fd-liq-glass-sheen"
                  x="-30"
                  y="0"
                  width="18"
                  height="110"
                  fill="rgba(255,255,255,0.14)"
                />
              )}
            </g>

            {/* Always-mounted staged overflow ("luber"): dome swells -> rivulets draw down -> glints & drips -> puddle */}
            <g
              className={`fd-liq-spill ${isOverflowing ? "active" : ""}`}
              style={{ opacity: spillOpacity }}
            >
              {/* Stage 2: Cresting convex meniscus swells smoothly over the brim */}
              <g className="fd-liq-dome">
                <path
                  d="M 8 11 Q 22 4 36 7 Q 50 4 64 11 L 63 18 L 9 18 Z"
                  fill="#5ba0d4"
                />
                <path
                  d="M 9 10.5 Q 23 4.5 36 7.2 Q 49 4.5 63 10.5"
                  fill="none"
                  stroke="#e0f2fe"
                  strokeWidth="1.5"
                  strokeLinecap="round"
                  opacity="0.92"
                />
              </g>
              {/* Stage 3a: Left wall continuous solid water sheet progressively draws from brim to base */}
              <path
                className="fd-liq-sheet left"
                pathLength={1}
                d="M 10 10 C 6.2 12 6.8 24 8.2 38 C 9.4 50 10.6 72 13 94"
                fill="none"
                stroke={`url(#fdSpillGrad-${clipId})`}
                strokeWidth={2.3 + overflowIntensity * 1.1}
                strokeLinecap="round"
                strokeDasharray="1"
                strokeDashoffset={isOverflowing ? 0 : 1}
              />
              {/* Animated specular glint fades in after sheet hits bottom */}
              <path
                className={`fd-liq-glint ${isOverflowing ? "active" : ""} ${reduced ? "" : "fd-liq-stream-flow"}`}
                style={{ animationDuration: `${streamDurSec}s` }}
                d="M 10 10 C 6.2 12 6.8 24 8.2 38 C 9.4 50 10.6 72 13 94"
                fill="none"
                stroke="#e0f2fe"
                strokeWidth="1.05"
                strokeLinecap="round"
              />
              {/* Stage 3b: Right wall continuous solid water sheet (slightly staggered for organic flow) */}
              <path
                className="fd-liq-sheet right"
                pathLength={1}
                d="M 62 10 C 65.8 12 65.2 28 63.8 46 C 62.6 62 60.8 78 59 94"
                fill="none"
                stroke={`url(#fdSpillGrad-${clipId})`}
                strokeWidth={2.3 + overflowIntensity * 1.1}
                strokeLinecap="round"
                strokeDasharray="1"
                strokeDashoffset={isOverflowing ? 0 : 1}
              />
              <path
                className={`fd-liq-glint ${isOverflowing ? "active" : ""} ${reduced ? "" : "fd-liq-stream-flow delayed"}`}
                style={{ animationDuration: `${Number(streamDurSec) + 0.25}s` }}
                d="M 62 10 C 65.8 12 65.2 28 63.8 46 C 62.6 62 60.8 78 59 94"
                fill="none"
                stroke="#e0f2fe"
                strokeWidth="1.05"
                strokeLinecap="round"
              />
              {/* Stage 4: Falling splash teardrops fade in once brim overflows */}
              {!reduced && isOverflowing && (
                <g className="fd-liq-drips-wrap">
                  <circle className="fd-liq-drip dr1" cx="7.4" cy="24" r="2.0" fill="#9cd3f5" />
                  <circle className="fd-liq-drip dr2" cx="64.6" cy="28" r="2.1" fill="#9cd3f5" />
                  <circle className="fd-liq-drip dr3" cx="60.5" cy="40" r="1.6" fill="#bae6fd" />
                </g>
              )}
            </g>

            {/* Milestone measurement ticks (25%, 50%, 75%) */}
            {milestones.slice(0, 3).map((m) => {
              const y = 92 - Math.round((m.pct / 100) * fillRange);
              return (
                <line
                  key={m.pct}
                  x1="12"
                  y1={y}
                  x2={m.pct === 50 ? 19 : 16}
                  y2={y}
                  stroke={m.reached ? "rgba(255,255,255,0.44)" : "rgba(255,255,255,0.16)"}
                  strokeWidth="1.1"
                  strokeLinecap="round"
                />
              );
            })}
          </svg>
          <span className={`fd-liq-pct ${shownPct >= 100 ? "over" : ""}`}>{shownPct}%</span>
        </div>
      </div>

      {/* Right: Readout + quick add / custom / history ledger */}
      <div className="fd-liq-main">
        {historyOpen ? (
          <div className="fd-liq-history">
            <div className="fd-row-between">
              <span className="fd-liq-eyebrow">TODAY · {ledger.entries.length} ENTRIES</span>
              <div className="fd-row-gap" style={{ gap: 3 }}>
                {ledger.entries.length > 0 && (
                  <button
                    type="button"
                    className="fd-icon-btn"
                    style={{ width: 20, height: 20 }}
                    onClick={onReset}
                    title="Reset today's hydration"
                    aria-label="Reset today's hydration"
                  >
                    <RotateCcw size={10} />
                  </button>
                )}
                <button
                  type="button"
                  className="fd-icon-btn"
                  style={{ width: 20, height: 20 }}
                  onClick={() => setHistoryOpen(false)}
                  aria-label="Close history"
                >
                  <X size={11} />
                </button>
              </div>
            </div>
            {ledger.entries.length === 0 ? (
              <div className="fd-liq-empty">No entries recorded today</div>
            ) : (
              <div className="fd-liq-list">
                {ledger.entries.slice(0, 6).map((entry) => (
                  <div key={entry.id} className="fd-liq-row">
                    <span className="fd-liq-row-ml">+{entry.ml} ml</span>
                    <span className="fd-liq-row-time">{entry.time}</span>
                    <button
                      type="button"
                      className="fd-liq-row-del"
                      onClick={() => onRemove(entry.id)}
                      aria-label={`Remove ${entry.ml} ml entry`}
                      title="Remove entry"
                    >
                      <Trash2 size={9} />
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        ) : (
          <>
            <div className="fd-liq-top-row">
              <div>
                <div className="fd-liq-val">
                  {(displayMl / 1000).toFixed(2)}
                  <span className="fd-liq-goal"> / {(goal / 1000).toFixed(1)} L</span>
                </div>
                <div className={`fd-liq-sub ${isOverflowing ? "over" : ""}`}>
                  {isOverflowing
                    ? `+${(shownOverflowMl / 1000).toFixed(2)} L over target · overflowing`
                    : remainingMl <= 1
                      ? "Goal reached today"
                      : `${(remainingMl / 1000).toFixed(2)} L remaining`}
                </div>
              </div>
              <button
                type="button"
                className={`fd-chip ${settings.waterReminders ? "active" : ""}`}
                onClick={() => onUpdateSettings({ ...settings, waterReminders: !settings.waterReminders })}
                title={settings.waterReminders ? "Hourly daytime reminders ON" : "Reminders paused"}
              >
                {settings.waterReminders ? <Bell size={9} /> : <BellOff size={9} />}
                {settings.waterReminders ? "Hourly" : "Paused"}
              </button>
            </div>

            {/* Subtle 4-segment milestone indicator */}
            <div className="fd-liq-milestones" aria-label="Hydration milestones">
              {milestones.map((m) => (
                <div key={m.pct} className={`fd-liq-ms ${m.reached ? "reached" : ""}`}>
                  <span className="fd-liq-ms-bar" />
                  <span className="fd-liq-ms-label">{m.pct}%</span>
                </div>
              ))}
            </div>

            {/* Quick-add buttons or inline custom drink entry */}
            {customOpen ? (
              <form className="fd-liq-custom-form" onSubmit={submitCustom}>
                <input
                  type="number"
                  min={25}
                  max={2000}
                  step={25}
                  value={customText}
                  onChange={(e) => {
                    setCustomText(e.target.value);
                    setCustomErr(false);
                  }}
                  className={`fd-liq-custom-input ${customErr ? "err" : ""}`}
                  aria-label="Custom water amount in milliliters"
                  autoFocus
                />
                <span className="fd-liq-custom-unit">ml</span>
                <button type="submit" className="fd-liq-btn primary compact">Add</button>
                <button
                  type="button"
                  className="fd-icon-btn"
                  style={{ width: 22, height: 22 }}
                  onClick={() => {
                    setCustomOpen(false);
                    setCustomErr(false);
                  }}
                  aria-label="Cancel custom amount"
                >
                  <X size={10} />
                </button>
              </form>
            ) : (
              <div className="fd-liq-controls">
                <button type="button" className="fd-liq-btn primary" onClick={() => onAdd(bottle)}>
                  <Droplets size={11} /> +{bottle}
                </button>
                <button type="button" className="fd-liq-btn" onClick={() => onAdd(150)}>
                  +150
                </button>
                <button type="button" className="fd-liq-btn" onClick={() => onAdd(bottle * 2)}>
                  +{bottle * 2}
                </button>
                <button
                  type="button"
                  className="fd-liq-btn icon"
                  onClick={() => setCustomOpen(true)}
                  title="Custom amount"
                  aria-label="Add custom water amount"
                >
                  <Plus size={11} />
                </button>
              </div>
            )}

            {/* Utility row: Undo last + History */}
            <div className="fd-liq-foot">
              <button
                type="button"
                className="fd-liq-link"
                onClick={onUndo}
                disabled={ledger.entries.length === 0}
                title="Undo last entry"
              >
                <Undo2 size={10} />
                <span>Undo</span>
              </button>
              <button
                type="button"
                className="fd-liq-link"
                onClick={() => setHistoryOpen(true)}
                title="View today's hydration log"
              >
                <History size={10} />
                <span>Log ({ledger.entries.length})</span>
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
