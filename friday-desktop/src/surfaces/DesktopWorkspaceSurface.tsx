import * as React from "react";
import {
  Eye,
  Hand,
  Layers,
  Maximize2,
  Minimize2,
  Monitor,
  MousePointerClick,
  RefreshCw,
  ScanSearch,
  Square,
  X,
} from "lucide-react";
import { desktopBridge } from "../lib/bridge";
import type {
  CaptureSessionStatus,
  DesktopCaptureTargetKind,
  DesktopFrameResponse,
  DesktopInteractionMode,
  DesktopSettings,
  DetailedMonitorInfo,
  DetailedWindowInfo,
  UiElementInfo,
} from "../types";

export interface DesktopWorkspaceSurfaceProps {
  settings: DesktopSettings;
}

/** Pure helper: compute the actual rendered image box inside an `object-contain` viewport. */
export function computeContainedImageRect(
  boxW: number,
  boxH: number,
  imgW: number,
  imgH: number,
): { left: number; top: number; width: number; height: number } {
  if (boxW <= 0 || boxH <= 0 || imgW <= 0 || imgH <= 0) {
    return { left: 0, top: 0, width: boxW, height: boxH };
  }
  const boxRatio = boxW / boxH;
  const imgRatio = imgW / imgH;
  if (imgRatio > boxRatio) {
    const width = boxW;
    const height = boxW / imgRatio;
    return { left: 0, top: (boxH - height) / 2, width, height };
  }
  const height = boxH;
  const width = boxH * imgRatio;
  return { left: (boxW - width) / 2, top: 0, width, height };
}

/** Pure helper: map a pointer event inside the contained frame box to exact physical desktop coords. */
export function mapPreviewPointToDesktop(
  normX: number,
  normY: number,
  srcX: number,
  srcY: number,
  srcW: number,
  srcH: number,
): { x: number; y: number } {
  const nx = Math.max(0, Math.min(1, normX));
  const ny = Math.max(0, Math.min(1, normY));
  return {
    x: srcX + Math.round(nx * Math.max(0, srcW - 1)),
    y: srcY + Math.round(ny * Math.max(0, srcH - 1)),
  };
}

export function DesktopWorkspaceSurface({ settings }: DesktopWorkspaceSurfaceProps) {
  const [monitors, setMonitors] = React.useState<DetailedMonitorInfo[]>([]);
  const [windows, setWindows] = React.useState<DetailedWindowInfo[]>([]);
  const [status, setStatus] = React.useState<CaptureSessionStatus | null>(null);
  const [frame, setFrame] = React.useState<DesktopFrameResponse | null>(null);
  const [imgUrl, setImgUrl] = React.useState<string | null>(null);
  const [mode, setMode] = React.useState<DesktopInteractionMode>("idle");
  const [targetKind, setTargetKind] = React.useState<DesktopCaptureTargetKind>("monitor");
  const [targetId, setTargetId] = React.useState<string>("primary");
  const [sidebarTab, setSidebarTab] = React.useState<"windows" | "ui" | "telemetry">("windows");
  const [uiElements, setUiElements] = React.useState<UiElementInfo[]>([]);
  const [uiFingerprint, setUiFingerprint] = React.useState<string>("");
  const [uiTargetHwnd, setUiTargetHwnd] = React.useState<number | null>(null);
  const [uiDurationMs, setUiDurationMs] = React.useState<number>(0);
  const [actionMsg, setActionMsg] = React.useState<string>("");
  const [clickPulse, setClickPulse] = React.useState<{ nx: number; ny: number; id: number } | null>(null);
  const [typeBuffer, setTypeBuffer] = React.useState<string>("");
  const [maximized, setMaximized] = React.useState(false);

  const stageRef = React.useRef<HTMLDivElement | null>(null);
  const imgRef = React.useRef<HTMLImageElement | null>(null);
  const inFlightRef = React.useRef(false);
  const forceNextRef = React.useRef(true);
  const activeRef = React.useRef(true);
  const modeRef = React.useRef<DesktopInteractionMode>(mode);
  const recIntervalRef = React.useRef<number>(320);
  const targetRef = React.useRef<{ kind: DesktopCaptureTargetKind; id: string }>({
    kind: targetKind,
    id: targetId,
  });

  modeRef.current = mode;
  targetRef.current = { kind: targetKind, id: targetId };

  const refreshTopology = React.useCallback(async () => {
    const [monSum, winList] = await Promise.all([
      desktopBridge.desktopListMonitorsDetailed(),
      desktopBridge.desktopListWindowsDetailed(),
    ]);
    if (!activeRef.current) return;
    setMonitors(monSum.monitors || []);
    setWindows(winList || []);
  }, []);

  const applyCaptureConfig = React.useCallback(
    async (
      nextAuthorized: boolean,
      nextMode: DesktopInteractionMode,
      nextKind: DesktopCaptureTargetKind,
      nextId: string,
    ) => {
      forceNextRef.current = true;
      const st = await desktopBridge.desktopConfigureCapture({
        authorized: nextAuthorized,
        mode: nextMode,
        targetKind: nextKind,
        targetId: nextId,
      });
      if (activeRef.current && st) {
        setStatus(st);
      }
    },
    [],
  );

  // Initial hydrate & topology refresh (NEVER auto-authorize capture while hidden!)
  React.useEffect(() => {
    activeRef.current = true;
    void desktopBridge.desktopCaptureStatus().then((st) => {
      if (!activeRef.current || !st) return;
      setStatus(st);
      if (st.authorized && st.mode !== "idle") {
        setMode(st.mode);
        setTargetKind(st.targetKind);
        setTargetId(st.targetId);
        void refreshTopology();
      } else {
        setMode("idle");
        setImgUrl(null);
        setFrame(null);
      }
    });

    let unlisten = () => {};
    void desktopBridge.listenDesktopCaptureStatus((st) => {
      if (!activeRef.current || !st) return;
      setStatus(st);
      if (!st.authorized || st.mode === "idle") {
        setMode("idle");
        setImgUrl(null);
        setFrame(null);
      } else {
        setMode(st.mode);
        setTargetKind(st.targetKind);
        setTargetId(st.targetId);
        void refreshTopology();
      }
    }).then((fn) => {
      if (!activeRef.current) fn();
      else unlisten = fn;
    });

    const topoTimer = window.setInterval(() => {
      if (modeRef.current !== "idle") {
        void refreshTopology();
      }
    }, 3500);

    return () => {
      activeRef.current = false;
      unlisten();
      window.clearInterval(topoTimer);
    };
  }, [refreshTopology]);

  // Adaptive pull loop with backpressure (max 1 frame in flight, idle = zero capture!)
  React.useEffect(() => {
    let cancelled = false;
    let timer = 0;

    const tick = async () => {
      if (cancelled) return;
      const curMode = modeRef.current;
      if (curMode === "idle") {
        timer = window.setTimeout(tick, 600);
        return;
      }
      if (!inFlightRef.current) {
        inFlightRef.current = true;
        try {
          const force = forceNextRef.current;
          forceNextRef.current = false;
          const res = await desktopBridge.desktopCaptureFrame({
            overrideKind: targetRef.current.kind,
            overrideTarget: targetRef.current.id,
            force,
          });
          if (!cancelled && res && modeRef.current !== "idle") {
            setFrame(res);
            if (res.recommendedIntervalMs) {
              recIntervalRef.current = res.recommendedIntervalMs;
            }
            if (res.ok && res.changed && res.dataBase64) {
              setImgUrl(`data:${res.format || "image/jpeg"};base64,${res.dataBase64}`);
            }
          }
        } catch {
          // Keep last valid frame honestly
        } finally {
          inFlightRef.current = false;
        }
      }
      const nextDelay = Math.max(140, Math.min(900, recIntervalRef.current || 320));
      timer = window.setTimeout(tick, nextDelay);
    };

    timer = window.setTimeout(tick, 120);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, []);

  const handleSelectMode = (nextMode: DesktopInteractionMode) => {
    setMode(nextMode);
    if (nextMode === "idle") {
      void desktopBridge.desktopStopCapture().then((st) => {
        if (st) setStatus(st);
        setActionMsg("Screen capture stopped.");
      });
      return;
    }
    setActionMsg(
      nextMode === "direct_control"
        ? "Direct Control armed — preview clicks & keys forward to Windows."
        : nextMode === "assist"
          ? "Assist Mode — Friday acts with live verification overlays."
          : "Observe Mode — view-only preview (input forwarding off).",
    );
    void applyCaptureConfig(true, nextMode, targetKind, targetId);
  };

  const handleSelectTarget = (kind: DesktopCaptureTargetKind, id: string, label: string) => {
    setTargetKind(kind);
    setTargetId(id);
    setActionMsg(`Preview target: ${label}`);
    void applyCaptureConfig(mode === "idle" ? true : true, mode === "idle" ? "observe" : mode, kind, id);
    if (mode === "idle") setMode("observe");
  };

  const handleInspectUi = async (win?: DetailedWindowInfo) => {
    setSidebarTab("ui");
    setActionMsg(`Inspecting ${win ? win.title : "active window"} via UI Automation…`);
    const res = await desktopBridge.desktopInspectUi({
      hwnd: win?.hwnd,
      maxNodes: 80,
    });
    if (res.ok) {
      setUiElements(res.elements || []);
      setUiFingerprint(res.rectFingerprint || "");
      setUiTargetHwnd(res.hwnd);
      setUiDurationMs(res.durationMs);
      setActionMsg(`Inspected ${res.elementCount} controls in ${res.durationMs}ms.`);
    } else {
      setActionMsg(res.error || "UI Automation inspection unavailable.");
    }
  };

  const handleWindowAction = async (
    win: DetailedWindowInfo,
    action: string,
    extra?: { targetMonitor?: string; snap?: string },
  ) => {
    const res = await desktopBridge.desktopManageWindow({
      hwnd: win.hwnd,
      action,
      targetMonitor: extra?.targetMonitor,
      snap: extra?.snap,
    });
    setActionMsg(`${res.message} (${res.durationMs}ms${res.verified ? " · verified" : ""})`);
    forceNextRef.current = true;
    void refreshTopology();
  };

  const handlePreviewClick = async (e: React.MouseEvent<HTMLDivElement>, rightClick = false) => {
    e.preventDefault();
    if (!frame || !frame.ok || !stageRef.current) return;
    if (mode !== "direct_control") {
      setActionMsg("Observe Mode is view-only — switch to Direct Control to click.");
      return;
    }
    const targetEl = imgRef.current || stageRef.current;
    const rect = targetEl.getBoundingClientRect();
    const fit = computeContainedImageRect(rect.width, rect.height, frame.width, frame.height);
    const localX = e.clientX - rect.left - fit.left;
    const localY = e.clientY - rect.top - fit.top;
    if (localX < 0 || localY < 0 || localX > fit.width || localY > fit.height) return;
    const nx = localX / fit.width;
    const ny = localY / fit.height;
    const pt = mapPreviewPointToDesktop(nx, ny, frame.srcX, frame.srcY, frame.srcW, frame.srcH);
    setClickPulse({ nx, ny, id: Date.now() });
    const res = await desktopBridge.desktopDispatchInput({
      action: rightClick ? "right_click" : e.detail === 2 ? "double_click" : "click",
      x: pt.x,
      y: pt.y,
      directControlAuthorized: true,
    });
    setActionMsg(res.message);
    forceNextRef.current = true;
  };

  const handleSendText = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!typeBuffer.trim()) return;
    const res = await desktopBridge.desktopDispatchInput({
      action: "type_text",
      text: typeBuffer,
      directControlAuthorized: mode === "direct_control",
    });
    setActionMsg(res.message);
    if (res.ok) setTypeBuffer("");
    forceNextRef.current = true;
  };

  const handleCloseWindow = () => {
    void desktopBridge.closeDesktopWorkspace();
  };

  const handleToggleMaximize = async () => {
    try {
      const { getCurrentWindow } = await import("@tauri-apps/api/window");
      const w = getCurrentWindow();
      const isMax = await w.isMaximized();
      if (isMax) {
        await w.unmaximize();
        setMaximized(false);
      } else {
        await w.maximize();
        setMaximized(true);
      }
    } catch {
      // Ignore outside Tauri runtime
    }
  };

  const cursorOverlay = React.useMemo(() => {
    if (!frame || !frame.ok || frame.srcW <= 0 || frame.srcH <= 0) return null;
    const nx = (frame.cursorX - frame.srcX) / frame.srcW;
    const ny = (frame.cursorY - frame.srcY) / frame.srcH;
    if (nx < 0 || nx > 1 || ny < 0 || ny > 1) return null;
    return { nx, ny };
  }, [frame]);

  return (
    <div className="fd-ws-shell" data-mode={mode}>
      {/* Titlebar */}
      <header className="fd-ws-header" data-tauri-drag-region>
        <div className="fd-ws-brand" data-tauri-drag-region>
          <Monitor size={14} />
          <strong>Friday Live Desktop</strong>
          <span className="fd-ws-sub">Windows Desktop · {monitors.length} Display{monitors.length === 1 ? "" : "s"}</span>
          <span className={`fd-ws-priv-pill ${status?.authorized && mode !== "idle" ? "is-live" : ""}`}>
            <span className="fd-ws-priv-dot" />
            {status?.authorized && mode !== "idle" ? "Capturing" : "Capture Off"}
          </span>
        </div>

        <div className="fd-ws-mode-group" role="group" aria-label="Interaction mode">
          <button
            type="button"
            className={`fd-ws-mode-btn ${mode === "observe" ? "is-active" : ""}`}
            onClick={() => handleSelectMode("observe")}
            title="View-only preview (no input forwarding)"
          >
            <Eye size={12} /> Observe
          </button>
          <button
            type="button"
            className={`fd-ws-mode-btn ${mode === "assist" ? "is-active" : ""}`}
            onClick={() => handleSelectMode("assist")}
            title="Friday acts with live verification overlays"
          >
            <Layers size={12} /> Assist
          </button>
          <button
            type="button"
            className={`fd-ws-mode-btn ${mode === "direct_control" ? "is-active is-control" : ""}`}
            onClick={() => handleSelectMode("direct_control")}
            title="Forward preview clicks and typing to Windows"
          >
            <Hand size={12} /> Direct Control
          </button>
          {mode !== "idle" && (
            <button
              type="button"
              className="fd-ws-stop-btn"
              onClick={() => handleSelectMode("idle")}
              title="Stop screen capture immediately"
            >
              <Square size={10} /> Stop
            </button>
          )}
        </div>

        <div className="fd-ws-winbtns">
          <button type="button" onClick={() => void handleToggleMaximize()} title="Maximize/Restore">
            {maximized ? <Minimize2 size={12} /> : <Maximize2 size={12} />}
          </button>
          <button type="button" className="is-close" onClick={handleCloseWindow} title="Close preview & stop capture">
            <X size={13} />
          </button>
        </div>
      </header>

      {/* Main Split: Preview + Right Inspector */}
      <div className="fd-ws-body">
        <div className="fd-ws-main">
          {/* Monitor / Source Selector Bar */}
          <div className="fd-ws-display-bar">
            {monitors.map((m) => (
              <button
                key={m.monitorId}
                type="button"
                className={`fd-ws-disp-btn ${targetKind === "monitor" && (targetId === m.monitorId || (targetId === "primary" && m.primary)) ? "is-active" : ""}`}
                onClick={() => handleSelectTarget("monitor", m.monitorId, m.label)}
              >
                <span className="fd-ws-disp-name">{m.label}</span>
                <span className="fd-ws-disp-meta">
                  {m.width}×{m.height} · {Math.round(m.scaleFactor * 100)}%
                  {m.orientation === "portrait" ? " · Portrait" : ""}
                </span>
              </button>
            ))}
            <button
              type="button"
              className={`fd-ws-disp-btn ${targetKind === "all" ? "is-active" : ""}`}
              onClick={() => handleSelectTarget("all", "all", "All Displays")}
            >
              <span className="fd-ws-disp-name">All Displays</span>
              <span className="fd-ws-disp-meta">Combined virtual desktop</span>
            </button>
            <select
              className="fd-ws-win-select"
              value={targetKind === "window" ? targetId : ""}
              onChange={(e) => {
                const v = e.target.value;
                if (!v) return;
                const w = windows.find((x) => String(x.hwnd) === v);
                handleSelectTarget("window", v, w?.title || "Window");
              }}
              aria-label="Preview specific window"
            >
              <option value="">Window View…</option>
              {windows.map((w) => (
                <option key={w.hwnd} value={String(w.hwnd)}>
                  {w.exeName ? `${w.exeName} — ` : ""}{w.title.slice(0, 38)}
                </option>
              ))}
            </select>
            <button type="button" className="fd-ws-icon-btn" onClick={() => { forceNextRef.current = true; void refreshTopology(); }} title="Refresh displays and windows">
              <RefreshCw size={12} />
            </button>
          </div>

          {/* Live Capture Viewport */}
          <div
            ref={stageRef}
            className={`fd-ws-viewport ${mode === "direct_control" ? "is-control" : ""}`}
            onClick={(e) => void handlePreviewClick(e, false)}
            onContextMenu={(e) => void handlePreviewClick(e, true)}
          >
            {mode === "idle" ? (
              <div className="fd-ws-empty">
                <Monitor size={28} />
                <strong>Screen capture is paused</strong>
                <span>Choose Observe, Assist, or Direct Control to view the live Windows desktop. Nothing is recorded to disk or uploaded to an LLM.</span>
                <button type="button" className="fd-ws-primary-btn" onClick={() => handleSelectMode("observe")}>
                  Start Observe Preview
                </button>
              </div>
            ) : imgUrl ? (
              <div className="fd-ws-frame-wrap">
                <img ref={imgRef} src={imgUrl} alt={frame?.targetLabel || "Live desktop preview"} className="fd-ws-frame-img" draggable={false} />
                {cursorOverlay && (
                  <span
                    className="fd-ws-cursor-dot"
                    style={{ left: `${cursorOverlay.nx * 100}%`, top: `${cursorOverlay.ny * 100}%` }}
                  />
                )}
                {clickPulse && (
                  <span
                    key={clickPulse.id}
                    className="fd-ws-click-pulse"
                    style={{ left: `${clickPulse.nx * 100}%`, top: `${clickPulse.ny * 100}%` }}
                  />
                )}
              </div>
            ) : (
              <div className="fd-ws-empty">
                <RefreshCw size={20} />
                <strong>{frame?.error || "Waiting for first captured frame…"}</strong>
                <span>{status?.blockedReason ? `Reason: ${status.blockedReason}` : "Local GDI + WIC JPEG pipeline"}</span>
              </div>
            )}
          </div>

          {/* Status & Direct Input Footer */}
          <footer className="fd-ws-footer">
            <div className="fd-ws-status-line">
              <span className="fd-ws-status-text">
                {actionMsg || `Target: ${frame?.targetLabel || targetId} · Mic & active tasks stay running independently.`}
              </span>
              {frame?.ok && (
                <span className="fd-ws-metrics">
                  {frame.width}×{frame.height} · cap {frame.captureMs}ms · enc {frame.encodeMs}ms · Δ{Math.round(frame.changeRatio * 100)}%
                </span>
              )}
            </div>
            {mode === "direct_control" && (
              <form className="fd-ws-type-form" onSubmit={(e) => void handleSendText(e)}>
                <input
                  type="text"
                  value={typeBuffer}
                  onChange={(e) => setTypeBuffer(e.target.value)}
                  placeholder="Type text directly to focused Windows app…"
                />
                <button type="submit">Send Keys</button>
              </form>
            )}
          </footer>
        </div>

        {/* Right Inspector Sidebar */}
        <aside className="fd-ws-sidebar">
          <div className="fd-ws-side-tabs">
            <button type="button" className={sidebarTab === "windows" ? "is-active" : ""} onClick={() => setSidebarTab("windows")}>
              Windows ({windows.length})
            </button>
            <button type="button" className={sidebarTab === "ui" ? "is-active" : ""} onClick={() => void handleInspectUi()}>
              UI Tree
            </button>
            <button type="button" className={sidebarTab === "telemetry" ? "is-active" : ""} onClick={() => setSidebarTab("telemetry")}>
              Info
            </button>
          </div>

          <div className="fd-ws-side-content">
            {sidebarTab === "windows" && (
              <div className="fd-ws-win-list">
                {windows.map((w) => (
                  <div key={w.hwnd} className={`fd-ws-win-card ${w.foreground ? "is-fg" : ""}`}>
                    <div className="fd-ws-win-head">
                      <span className="fd-ws-win-title" title={w.title}>{w.title}</span>
                      <span className="fd-ws-win-mon">{w.monitorLabel.replace(" — Primary", " · 1°")}</span>
                    </div>
                    <div className="fd-ws-win-meta">
                      {w.exeName} · {w.width}×{w.height} ({w.x},{w.y})
                    </div>
                    <div className="fd-ws-win-actions">
                      <button type="button" onClick={() => void handleWindowAction(w, "activate")}>Focus</button>
                      <button type="button" onClick={() => void handleWindowAction(w, w.maximized ? "restore" : "maximize")}>
                        {w.maximized ? "Restore" : "Max"}
                      </button>
                      <button type="button" onClick={() => void handleWindowAction(w, "snap", { targetMonitor: w.monitorId, snap: "left_half" })}>L</button>
                      <button type="button" onClick={() => void handleWindowAction(w, "snap", { targetMonitor: w.monitorId, snap: "right_half" })}>R</button>
                      {monitors.length > 1 && (
                        <button
                          type="button"
                          onClick={() => {
                            const other = monitors.find((m) => m.monitorId !== w.monitorId);
                            if (other) void handleWindowAction(w, "move_to_monitor", { targetMonitor: other.monitorId });
                          }}
                        >
                          → Next
                        </button>
                      )}
                      <button type="button" onClick={() => void handleInspectUi(w)} title="Inspect UI Automation controls">
                        <ScanSearch size={10} />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}

            {sidebarTab === "ui" && (
              <div className="fd-ws-ui-list">
                <div className="fd-ws-ui-head">
                  <span>{uiElements.length} controls · {uiDurationMs}ms</span>
                  <button type="button" onClick={() => void handleInspectUi()}>Refresh</button>
                </div>
                {uiElements.map((el, i) => (
                  <div key={`${el.automationId}-${el.name}-${i}`} className="fd-ws-ui-item">
                    <div>
                      <span className="fd-ws-ui-type">{el.controlType}</span>
                      <strong>{el.name || el.automationId || "(unnamed)"}</strong>
                      {el.isPassword && <span className="fd-ws-ui-pwd">redacted</span>}
                    </div>
                    {!el.isPassword && (el.canInvoke || el.enabled) && (
                      <button
                        type="button"
                        onClick={async () => {
                          const r = await desktopBridge.desktopClickElement({
                            hwnd: uiTargetHwnd ?? undefined,
                            elementNameOrId: el.automationId || el.name,
                            expectedFingerprint: uiFingerprint || undefined,
                          });
                          setActionMsg(r.message);
                          forceNextRef.current = true;
                        }}
                      >
                        <MousePointerClick size={10} />
                      </button>
                    )}
                  </div>
                ))}
              </div>
            )}

            {sidebarTab === "telemetry" && (
              <div className="fd-ws-info">
                <div><span>Capture backend</span><strong>{status?.captureBackend || "win32_gdi_wic"}</strong></div>
                <div><span>WGC ready</span><strong>{status?.wgcAvailable ? "Yes" : "No"}</strong></div>
                <div><span>Frame interval</span><strong>{frame?.recommendedIntervalMs ?? 0}ms</strong></div>
                <div><span>Last payload</span><strong>{frame?.byteLen ? `${(frame.byteLen / 1024).toFixed(1)} KB` : "delta skip"}</strong></div>
                <div><span>Source bounds</span><strong>{frame ? `${frame.srcX},${frame.srcY} ${frame.srcW}×${frame.srcH}` : "—"}</strong></div>
                <div><span>Privacy</span><strong>Local only · no disk write</strong></div>
                <div><span>Voice / wake</span><strong>{settings.wakeWordEnabled ? "Independent & active" : "Manual"}</strong></div>
              </div>
            )}
          </div>
        </aside>
      </div>
    </div>
  );
}
