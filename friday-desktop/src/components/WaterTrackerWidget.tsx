import * as React from "react";
import { Bell, BellOff, Droplets, History, Plus, RotateCcw, Trash2, Undo2, X } from "lucide-react";
import {
  clampDrinkMl,
  getHydrationMilestones,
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
  const waterMl = ledger.entries.reduce((sum, x) => sum + x.ml, 0);
  const pct = Math.min(100, Math.round((waterMl / goal) * 100));
  const remainingMl = Math.max(0, goal - waterMl);
  const milestones = getHydrationMilestones(waterMl, goal);
  const reduced = Boolean(settings.reducedMotion);

  // Vessel geometry inside 72×106 viewBox
  const fillRange = 76; // bottom y=92 -> top y=16
  const fillHeight = Math.round((pct / 100) * fillRange);
  const surfaceY = 92 - fillHeight;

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
      className={`fd-liq-layout ${waterPulse ? "pulse" : ""} ${reduced ? "reduced" : ""}`}
      role="region"
      aria-label={`Hydration tracker: ${(waterMl / 1000).toFixed(2)} of ${(goal / 1000).toFixed(1)} liters`}
    >
      {/* Left: Sculpted vessel with clipped dual-layer sine wave */}
      <div className="fd-liq-vessel-col">
        <div className="fd-liq-vessel-wrap" aria-hidden="true">
          {waterCelebrating && !reduced && (
            <div className="fd-water-burst">
              <span className="b1" />
              <span className="b2" />
              <span className="b3" />
              <span className="b4" />
              <span className="b5" />
              <span className="b6" />
            </div>
          )}
          {waterPulse && !reduced && (
            <div className="fd-liq-drops">
              <span className="d1" />
              <span className="d2" />
            </div>
          )}
          <svg width="62" height="94" viewBox="0 0 72 106" className="fd-liq-svg">
            <defs>
              <clipPath id={`fdVesselClip-${clipId}`}>
                <path d="M 10 10 L 62 10 L 57 86 A 9 9 0 0 1 48 95 L 24 95 A 9 9 0 0 1 15 86 Z" />
              </clipPath>
            </defs>

            {/* Vessel outline & restrained inner base */}
            <path
              d="M 10 10 L 62 10 L 57 86 A 9 9 0 0 1 48 95 L 24 95 A 9 9 0 0 1 15 86 Z"
              fill="#11161f"
              stroke="rgba(255,255,255,0.14)"
              strokeWidth="1.4"
            />

            {/* Animated liquid fill clipped inside the vessel */}
            <g clipPath={`url(#fdVesselClip-${clipId})`}>
              <g
                className="fd-liq-level"
                style={{
                  transform: `translateY(${surfaceY}px)`,
                  transition: reduced ? "none" : "transform 460ms cubic-bezier(0.22, 1, 0.36, 1)",
                }}
              >
                {/* Back wave (slow, muted steel-blue) */}
                {fillHeight > 0 && (
                  <g className={reduced ? "" : "fd-liq-wave-back"}>
                    <path
                      d="M -72 2 Q -54 -3 -36 2 T 0 2 T 36 2 T 72 2 T 108 2 T 144 2 L 144 100 L -72 100 Z"
                      fill="#35688f"
                      opacity="0.7"
                    />
                  </g>
                )}
                {/* Front wave (gentle drift, crisp hydration accent) */}
                {fillHeight > 0 && (
                  <g className={reduced ? "" : "fd-liq-wave-front"}>
                    <path
                      d="M -72 3 Q -54 7 -36 3 T 0 3 T 36 3 T 72 3 T 108 3 T 144 3 L 144 100 L -72 100 Z"
                      fill="#4f8ebe"
                    />
                    <path
                      d="M -72 3 Q -54 7 -36 3 T 0 3 T 36 3 T 72 3 T 108 3 T 144 3"
                      fill="none"
                      stroke="#89c4e8"
                      strokeWidth="1.6"
                      opacity="0.82"
                    />
                  </g>
                )}
              </g>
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
          <span className="fd-liq-pct">{pct}%</span>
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
                  {(waterMl / 1000).toFixed(2)}
                  <span className="fd-liq-goal"> / {(goal / 1000).toFixed(1)} L</span>
                </div>
                <div className="fd-liq-sub">
                  {remainingMl === 0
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
