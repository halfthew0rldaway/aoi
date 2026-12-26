import * as React from "react";
import {
  BatteryCharging,
  Bluetooth,
  Cable,
  Camera,
  Check,
  ChevronRight,
  Gauge,
  Leaf,
  Lock,
  Plug,
  Sparkles,
  Sun,
  Volume2,
  VolumeX,
  Wifi,
  WifiOff,
  Zap,
} from "lucide-react";
import { desktopBridge } from "../lib/bridge";
import { soundManager } from "../lib/sfx";
import type { DesktopSettings, QuickControlsState } from "../types";

export interface ControlsPanelProps {
  qc: QuickControlsState | null;
  setQc: React.Dispatch<React.SetStateAction<QuickControlsState | null>>;
  settings: DesktopSettings;
  onOpenChat: () => void;
}

export const ControlsPanel = React.memo(function ControlsPanel({
  qc,
  setQc,
  settings,
  onOpenChat,
}: ControlsPanelProps) {
  const [snapFeedback, setSnapFeedback] = React.useState<"idle" | "saved" | "error">("idle");
  const snapTimerRef = React.useRef<number | null>(null);

  React.useEffect(() => {
    return () => {
      if (snapTimerRef.current !== null) window.clearTimeout(snapTimerRef.current);
    };
  }, []);

  const vol = qc?.muted ? 0 : (qc?.volume ?? 50);
  const bright = qc?.brightness ?? 70;
  const brightSupported = Boolean(qc?.brightnessSupported);

  const applyVolume = (raw: number) => {
    const lvl = Math.max(0, Math.min(100, Math.round(raw)));
    setQc((p) => (p ? { ...p, volume: lvl, muted: lvl === 0 } : p));
    void desktopBridge.setSystemVolume(lvl);
  };

  const applyBrightness = (raw: number) => {
    if (!brightSupported) return;
    const lvl = Math.max(0, Math.min(100, Math.round(raw)));
    setQc((p) => (p ? { ...p, brightness: lvl } : p));
    void desktopBridge.setBrightness(lvl).catch(() => {});
  };

  const calcPctFromPointer = (el: HTMLElement, clientY: number) => {
    const rect = el.getBoundingClientRect();
    if (rect.height <= 0) return 0;
    return Math.max(0, Math.min(100, Math.round(((rect.bottom - clientY) / rect.height) * 100)));
  };

  const selectPowerPlan = (planKey: string) => {
    void desktopBridge
      .setWindowsPowerPlan(planKey)
      .then((label) => {
        setQc((p) =>
          p
            ? {
                ...p,
                powerPlan: label,
                powerPlanGuid: planKey,
                powerPlans: p.powerPlans.map((x) => ({
                  ...x,
                  active: x.guid === planKey || x.name.toLowerCase() === label.toLowerCase(),
                })),
              }
            : p,
        );
        soundManager.playEvent("ui.click", settings);
      })
      .catch(() => {});
  };

  const cyclePowerPlan = () => {
    const plans = qc?.powerPlans ?? [];
    if (plans.length > 1) {
      const curIdx = plans.findIndex((p) => p.guid === qc?.powerPlanGuid || p.active);
      const nextPlan = plans[(curIdx + 1 + plans.length) % plans.length];
      selectPowerPlan(nextPlan.guid);
      return;
    }
    const cur = (qc?.powerPlan || "Balanced").toLowerCase();
    const next = cur.includes("saver") ? "balanced" : cur.includes("balanced") ? "performance" : "saver";
    selectPowerPlan(next);
  };

  // Connectivity derivation strictly from live Windows QuickControlsState
  const usingWifi = Boolean(qc?.wifiConnected);
  const usingEthernet = !usingWifi && Boolean(qc?.ethernetConnected);
  const netActive = usingWifi || usingEthernet;
  const netTitle = usingWifi ? "Wi-Fi" : usingEthernet ? "Ethernet" : qc?.wifiAvailable ? "Wi-Fi" : "Network";
  const netStateLabel = !qc ? "Checking" : netActive ? "Connected" : "Disconnected";
  const netDetail = !qc
    ? "Checking adapter…"
    : usingWifi
      ? qc.wifiSsid || "Wireless LAN"
      : usingEthernet
        ? qc.ethernetName || "Wired Link"
        : "No active network";
  const netUri = usingEthernet ? "ms-settings:network-ethernet" : "ms-settings:network-wifi";

  const btDevices = qc?.bluetoothDevices ?? [];
  const btConnected = btDevices.length > 0;
  const btState: "connected" | "ready" | "off" | "unavailable" = !qc
    ? "off"
    : btConnected
      ? "connected"
      : qc.bluetoothAvailable
        ? qc.bluetoothEnabled
          ? "ready"
          : "off"
        : "unavailable";
  const btStateLabel =
    btState === "connected"
      ? "Connected"
      : btState === "ready"
        ? "Ready"
        : btState === "unavailable"
          ? "Unavailable"
          : "Off";
  const btDetail = !qc
    ? "Checking…"
    : btDevices.length > 1
      ? `${btDevices[0]} +${btDevices.length - 1}`
      : btDevices.length === 1
        ? btDevices[0]
        : btState === "ready"
          ? "No paired audio"
          : btState === "unavailable"
            ? "No radio detected"
            : "Bluetooth disabled";

  const planLower = (qc?.powerPlan || "Balanced").toLowerCase();
  const availablePlans = qc?.powerPlans ?? [];
  const hasRealPlanList = availablePlans.length >= 2 && availablePlans.length <= 4;

  const planTone = (name: string): "saver" | "bal" | "perf" => {
    const low = name.toLowerCase();
    if (low.includes("performance") || low.includes("ultimate")) return "perf";
    if (low.includes("saver") || low.includes("eco")) return "saver";
    return "bal";
  };

  const shortPlanName = (name: string): string => {
    const low = name.toLowerCase();
    if (low.includes("ultimate")) return "Ultimate";
    if (low.includes("high performance") || low.includes("performance")) return "Performance";
    if (low.includes("power saver") || low.includes("saver")) return "Power Saver";
    if (low.includes("balanced")) return "Balanced";
    return name;
  };

  const handleSnap = () => {
    soundManager.playEvent("ui.click", settings);
    void desktopBridge
      .localTakeScreenshot()
      .then((path) => {
        setSnapFeedback(path ? "saved" : "error");
        if (snapTimerRef.current !== null) window.clearTimeout(snapTimerRef.current);
        snapTimerRef.current = window.setTimeout(() => setSnapFeedback("idle"), 1600);
      })
      .catch(() => {
        setSnapFeedback("error");
        if (snapTimerRef.current !== null) window.clearTimeout(snapTimerRef.current);
        snapTimerRef.current = window.setTimeout(() => setSnapFeedback("idle"), 1600);
      });
  };

  return (
    <div className="fd-ctrl-layout">
      {/* Left: Tactile vertical sliders with explicit label, numeric readout, thumb & semantic accent */}
      <div className="fd-ctrl-sliders">
        {/* Volume Fader (Muted Blue) */}
        <div className={`fd-ctrl-fader-col ${qc?.muted || vol === 0 ? "is-muted" : ""}`}>
          <div className="fd-ctrl-fader-head">
            <span className="fd-ctrl-fader-tag">VOL</span>
            <strong className="fd-ctrl-fader-readout">{qc?.muted ? "Mute" : `${vol}%`}</strong>
          </div>
          <div
            role="slider"
            tabIndex={0}
            aria-label="Master volume"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={vol}
            className={`fd-ctrl-track volume ${qc?.muted || vol === 0 ? "muted" : ""}`}
            title={`Master Volume: ${qc?.muted ? "Muted" : `${vol}%`} (drag, scroll, or arrows)`}
            onPointerDown={(e) => {
              e.currentTarget.setPointerCapture(e.pointerId);
              e.currentTarget.classList.add("dragging");
              applyVolume(calcPctFromPointer(e.currentTarget, e.clientY));
            }}
            onPointerMove={(e) => {
              if (!e.currentTarget.hasPointerCapture(e.pointerId)) return;
              applyVolume(calcPctFromPointer(e.currentTarget, e.clientY));
            }}
            onPointerUp={(e) => {
              e.currentTarget.classList.remove("dragging");
              if (e.currentTarget.hasPointerCapture(e.pointerId)) {
                e.currentTarget.releasePointerCapture(e.pointerId);
              }
            }}
            onWheel={(e) => {
              e.preventDefault();
              e.stopPropagation();
              applyVolume(vol + (e.deltaY < 0 ? 4 : -4));
            }}
            onKeyDown={(e) => {
              if (e.key === "ArrowUp" || e.key === "ArrowRight") {
                e.preventDefault();
                applyVolume(vol + 5);
              } else if (e.key === "ArrowDown" || e.key === "ArrowLeft") {
                e.preventDefault();
                applyVolume(vol - 5);
              }
            }}
          >
            <div className="fd-ctrl-track-fill volume" style={{ height: `${qc?.muted ? 0 : vol}%` }}>
              <span className="fd-ctrl-thumb" aria-hidden="true" />
            </div>
          </div>
          <button
            type="button"
            className={`fd-ctrl-fader-foot-btn ${qc?.muted ? "active" : ""}`}
            onClick={() => {
              void desktopBridge.toggleSystemMute().then((muted) => {
                setQc((p) => (p ? { ...p, muted } : p));
                soundManager.playEvent("ui.click", settings);
              });
            }}
            title={qc?.muted ? "Unmute audio" : "Mute audio"}
            aria-label={qc?.muted ? "Unmute volume" : "Mute volume"}
          >
            {qc?.muted || vol === 0 ? <VolumeX size={13} /> : <Volume2 size={13} />}
          </button>
        </div>

        {/* Brightness Fader (Muted Amber) */}
        <div className={`fd-ctrl-fader-col ${!brightSupported ? "is-disabled" : ""}`}>
          <div className="fd-ctrl-fader-head">
            <span className="fd-ctrl-fader-tag">BRI</span>
            <strong className="fd-ctrl-fader-readout">{brightSupported ? `${bright}%` : "Ext"}</strong>
          </div>
          <div
            role="slider"
            tabIndex={brightSupported ? 0 : -1}
            aria-label="Display brightness"
            aria-disabled={!brightSupported}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={brightSupported ? bright : 0}
            className={`fd-ctrl-track brightness ${!brightSupported ? "disabled" : ""}`}
            title={
              brightSupported
                ? `Display Brightness: ${bright}% (drag, scroll, or arrows)`
                : "External desktop monitor does not expose Windows WMI brightness"
            }
            onPointerDown={(e) => {
              if (!brightSupported) return;
              e.currentTarget.setPointerCapture(e.pointerId);
              e.currentTarget.classList.add("dragging");
              applyBrightness(calcPctFromPointer(e.currentTarget, e.clientY));
            }}
            onPointerMove={(e) => {
              if (!brightSupported || !e.currentTarget.hasPointerCapture(e.pointerId)) return;
              applyBrightness(calcPctFromPointer(e.currentTarget, e.clientY));
            }}
            onPointerUp={(e) => {
              e.currentTarget.classList.remove("dragging");
              if (e.currentTarget.hasPointerCapture(e.pointerId)) {
                e.currentTarget.releasePointerCapture(e.pointerId);
              }
            }}
            onWheel={(e) => {
              if (!brightSupported) return;
              e.preventDefault();
              e.stopPropagation();
              applyBrightness(bright + (e.deltaY < 0 ? 5 : -5));
            }}
            onKeyDown={(e) => {
              if (!brightSupported) return;
              if (e.key === "ArrowUp" || e.key === "ArrowRight") {
                e.preventDefault();
                applyBrightness(bright + 5);
              } else if (e.key === "ArrowDown" || e.key === "ArrowLeft") {
                e.preventDefault();
                applyBrightness(bright - 5);
              }
            }}
          >
            <div className="fd-ctrl-track-fill brightness" style={{ height: `${brightSupported ? bright : 0}%` }}>
              {brightSupported && <span className="fd-ctrl-thumb" aria-hidden="true" />}
            </div>
          </div>
          <span className="fd-ctrl-fader-foot-icon" aria-hidden="true">
            <Sun size={13} />
          </span>
        </div>
      </div>

      {/* Right: Structured Connectivity -> Power Profile -> Quick Actions */}
      <div className="fd-ctrl-main">
        {/* Section 1: Connectivity Status Cards */}
        <div className="fd-ctrl-conn-row">
          <button
            type="button"
            className={`fd-ctrl-conn-card ${netActive ? "state-connected" : "state-off"}`}
            onClick={() => void desktopBridge.openWindowsSettings(netUri)}
            title={`${netTitle} (${netStateLabel}): ${netDetail} · Click to open Windows Network Settings`}
          >
            <div className="fd-ctrl-conn-top">
              <span className={`fd-ctrl-conn-icon ${netActive ? "connected" : ""}`}>
                {usingWifi ? <Wifi size={14} /> : usingEthernet ? <Cable size={14} /> : <WifiOff size={14} />}
              </span>
              <span className={`fd-ctrl-state-pill ${netActive ? "connected" : "off"}`}>
                <i className="fd-ctrl-dot" aria-hidden="true" />
                {netStateLabel}
              </span>
              <ChevronRight size={11} className="fd-ctrl-conn-chev" aria-hidden="true" />
            </div>
            <div className="fd-ctrl-conn-copy">
              <strong>{netTitle}</strong>
              <span className="fd-truncate">{netDetail}</span>
            </div>
          </button>

          <button
            type="button"
            className={`fd-ctrl-conn-card state-${btState}`}
            onClick={() => void desktopBridge.openWindowsSettings("ms-settings:bluetooth")}
            title={
              btConnected
                ? `Connected: ${btDevices.join(", ")} · Click for Bluetooth Settings`
                : `Bluetooth: ${btStateLabel} · Click for Bluetooth Settings`
            }
          >
            <div className="fd-ctrl-conn-top">
              <span className={`fd-ctrl-conn-icon bt ${btState === "connected" || btState === "ready" ? "connected" : ""}`}>
                <Bluetooth size={14} />
              </span>
              <span className={`fd-ctrl-state-pill ${btState === "connected" ? "connected" : btState === "ready" ? "ready" : "off"}`}>
                <i className="fd-ctrl-dot" aria-hidden="true" />
                {btStateLabel}
              </span>
              <ChevronRight size={11} className="fd-ctrl-conn-chev" aria-hidden="true" />
            </div>
            <div className="fd-ctrl-conn-copy">
              <strong>Bluetooth</strong>
              <span className="fd-truncate">{btDetail}</span>
            </div>
          </button>
        </div>

        {/* Section 2: Power & Performance Profile */}
        <div className="fd-ctrl-power-block">
          <div className="fd-ctrl-section-head">
            <span className="fd-ctrl-section-label">POWER PROFILE</span>
            <span className="fd-ctrl-power-meta">
              {qc?.batteryPresent ? (
                <>
                  <BatteryCharging size={11} className="fd-ok" />
                  <span>{qc.batteryPercent != null ? `${qc.batteryPercent}%` : "Battery"}</span>
                </>
              ) : (
                <>
                  <Plug size={10} />
                  <span>AC Power</span>
                </>
              )}
            </span>
          </div>

          {hasRealPlanList ? (
            <div className="fd-ctrl-power-seg" role="radiogroup" aria-label="Windows power plan">
              {availablePlans.slice(0, 3).map((plan) => {
                const isSelected = Boolean(plan.active || plan.guid === qc?.powerPlanGuid);
                const tone = planTone(plan.name);
                return (
                  <button
                    key={plan.guid}
                    type="button"
                    role="radio"
                    aria-checked={isSelected}
                    className={`fd-ctrl-power-opt tone-${tone} ${isSelected ? "active" : ""}`}
                    onClick={() => selectPowerPlan(plan.guid)}
                    title={`Switch Windows power plan to ${plan.name}`}
                  >
                    {tone === "perf" ? <Gauge size={12} /> : tone === "saver" ? <Leaf size={12} /> : <Zap size={12} />}
                    <span className="fd-truncate">{shortPlanName(plan.name)}</span>
                  </button>
                );
              })}
            </div>
          ) : (
            <button
              type="button"
              className={`fd-ctrl-power-single tone-${planTone(qc?.powerPlan || "Balanced")}`}
              onClick={cyclePowerPlan}
              title={`Active plan: ${qc?.powerPlan || "Balanced"} · Click to switch`}
            >
              <span className="fd-row-gap" style={{ gap: 7, minWidth: 0 }}>
                {planLower.includes("performance") || planLower.includes("ultimate") ? (
                  <Gauge size={13} />
                ) : planLower.includes("saver") || planLower.includes("eco") ? (
                  <Leaf size={13} />
                ) : (
                  <Zap size={13} />
                )}
                <strong className="fd-truncate">{qc?.powerPlan || "Balanced"}</strong>
              </span>
              <span className="fd-ctrl-power-cycle-hint">Switch plan</span>
            </button>
          )}
        </div>

        {/* Section 3: Differentiated Quick Actions Bar */}
        <div className="fd-ctrl-actions">
          <button
            type="button"
            className="fd-ctrl-act primary-assistant"
            onClick={onOpenChat}
            title="Ask Friday AI (Alt+Space)"
          >
            <Sparkles size={12} />
            <span>Ask Friday</span>
            <kbd className="fd-ctrl-kbd">Alt+Space</kbd>
          </button>

          <button
            type="button"
            className="fd-ctrl-act"
            onClick={() => void desktopBridge.openWindowsSettings("ms-settings:sound")}
            title="Open Windows Sound Settings"
          >
            <Volume2 size={12} />
            <span>Sound</span>
          </button>

          <button
            type="button"
            className={`fd-ctrl-act ${snapFeedback === "saved" ? "ok" : ""}`}
            onClick={handleSnap}
            title="Capture primary display screenshot"
          >
            {snapFeedback === "saved" ? <Check size={12} /> : <Camera size={12} />}
            <span>{snapFeedback === "saved" ? "Saved" : "Snap"}</span>
          </button>

          <button
            type="button"
            className="fd-ctrl-act sensitive"
            onClick={() => void desktopBridge.localLockPc().catch(() => {})}
            title="Lock Windows workstation"
          >
            <Lock size={12} />
            <span>Lock</span>
          </button>
        </div>
      </div>
    </div>
  );
});
