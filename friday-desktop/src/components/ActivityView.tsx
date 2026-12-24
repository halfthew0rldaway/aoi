import * as React from "react";
import { EyeOff, History, Pause, Play } from "lucide-react";
import { desktopBridge } from "../lib/bridge";
import { notchDataCache, NOTCH_CACHE_POLICIES } from "../lib/notchDataCache";
import type { ActivityLiveStatus, DesktopSettings, PublicWorkspaceSnapshot } from "../types";

export interface ActivityViewProps {
  settings: DesktopSettings;
  onUpdateSettings: (next: DesktopSettings) => void;
}

export function formatActivityDuration(ms: number): string {
  const totalSec = Math.max(0, Math.floor(ms / 1000));
  if (totalSec < 60) return `${totalSec}s`;
  const mins = Math.floor(totalSec / 60);
  if (mins < 60) return `${mins}m`;
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  return m > 0 ? `${h}h ${m}m` : `${h}h`;
}

export const ActivityView = React.memo(function ActivityView({ settings, onUpdateSettings }: ActivityViewProps) {
  const [live, setLive] = React.useState<ActivityLiveStatus | null>(
    () => notchDataCache.get<ActivityLiveStatus>("activity:live"),
  );
  const [workspace, setWorkspace] = React.useState<PublicWorkspaceSnapshot | null>(
    () => notchDataCache.get<PublicWorkspaceSnapshot>("activity:workspace"),
  );
  const [icons, setIcons] = React.useState<Record<string, string>>(
    () => notchDataCache.get<Record<string, string>>("icons:activity") ?? {},
  );
  const requestedIconsRef = React.useRef<Set<string>>(
    new Set(Object.keys(notchDataCache.get<Record<string, string>>("icons:activity") ?? {})),
  );

  React.useEffect(() => {
    let alive = true;
    let unlistenWs = () => {};
    const poll = () => {
      void notchDataCache
        .fetch("activity:live", () => desktopBridge.getActivityLiveStatus(), NOTCH_CACHE_POLICIES.activityLive)
        .then(({ value: st }) => {
          if (!alive || !st) return;
          setLive(st);
          for (const app of st.topApps.slice(0, 3)) {
            if (!requestedIconsRef.current.has(app.appId)) {
              requestedIconsRef.current.add(app.appId);
              void desktopBridge
                .getActivityAppIcon(app.appId)
                .then((url) => {
                  if (!url) return;
                  const cur = notchDataCache.get<Record<string, string>>("icons:activity") ?? {};
                  if (!cur[app.appId]) {
                    const next = { ...cur, [app.appId]: url };
                    notchDataCache.set("icons:activity", next, NOTCH_CACHE_POLICIES.appIcons);
                    if (alive) setIcons(next);
                  }
                })
                .catch(() => {});
            }
          }
        })
        .catch(() => {});
      void notchDataCache
        .fetch("activity:workspace", () => desktopBridge.getWorkspaceSnapshot(), NOTCH_CACHE_POLICIES.workspace)
        .then(({ value: ws }) => {
          if (alive && ws) setWorkspace(ws);
        })
        .catch(() => {});
    };
    void desktopBridge
      .listen<PublicWorkspaceSnapshot>("workspace-snapshot-changed", (ws) => {
        if (!ws) return;
        notchDataCache.set("activity:workspace", ws, NOTCH_CACHE_POLICIES.workspace);
        if (alive) setWorkspace(ws);
      })
      .then((fn) => {
        unlistenWs = fn;
      });
    poll();
    const id = window.setInterval(poll, 3000);
    return () => {
      alive = false;
      unlistenWs();
      window.clearInterval(id);
    };
  }, []);

  const topApps = live?.topApps.slice(0, 3) ?? [];
  const maxMs = Math.max(1, topApps[0]?.activeMs ?? 1);
  const paused = Boolean(settings.activityPaused);
  const privateMode = Boolean(settings.activityPrivateMode);
  const trackingOff = settings.activityTrackingEnabled === false;

  const rawCurrentName = (live?.currentDisplayName || "").trim();
  const displayCurrentName = /^(friday|friday desktop)$/i.test(rawCurrentName) ? "" : rawCurrentName;

  const statusLabel = trackingOff
    ? "OFF"
    : privateMode
      ? "PRIVATE"
      : paused
        ? "PAUSED"
        : live?.isIdle
          ? "IDLE"
          : displayCurrentName
            ? "ACTIVE"
            : "READY";

  const primaryTitle = trackingOff
    ? "Tracking disabled"
    : privateMode
      ? "Private session"
      : paused
        ? "Tracking paused"
        : displayCurrentName || "No active app";

  const otherMonitorApps = React.useMemo(() => {
    const raw = workspace?.visibleOtherMonitors ?? [];
    const seen = new Set<string>();
    const out: Array<{ key: string; displayName: string; monitorLabel: string }> = [];
    for (const w of raw) {
      const name = (w.displayName || "").replace(/\.exe$/i, "").trim();
      if (!name || /^(friday|friday desktop)$/i.test(name)) continue;
      const mon = (w.monitorLabel || "Other display").trim();
      const key = `${mon}::${name.toLowerCase()}`;
      if (seen.has(key)) continue;
      seen.add(key);
      out.push({ key, displayName: name, monitorLabel: mon });
      if (out.length >= 2) break;
    }
    return out;
  }, [workspace]);

  const activeDurationRow = React.useMemo(() => {
    const appId = workspace?.focusedWindow?.appId;
    if (!appId) return null;
    return (workspace?.appDurations ?? []).find((d) => d.appId === appId && d.isRunning) ?? null;
  }, [workspace]);

  const timerTooltip = activeDurationRow
    ? `Focused ${formatActivityDuration(activeDurationRow.foregroundDurationMs)} · Open ${formatActivityDuration(activeDurationRow.processLifetimeMs)}`
    : undefined;

  return (
    <div className="fd-act-grid">
      <div className="fd-act-col-main">
        <div className="fd-act-eyebrow-row">
          <span className="fd-act-eyebrow">{statusLabel}</span>
          {!trackingOff && !privateMode && !paused && live && live.currentSessionSec > 0 && (
            <span className="fd-act-timer" title={timerTooltip}>
              {formatActivityDuration(live.currentSessionSec * 1000)}
            </span>
          )}
        </div>
        <div className="fd-act-primary fd-truncate" title={primaryTitle}>
          {primaryTitle}
        </div>
        <div className="fd-act-meta">
          <span>Today</span>
          <span className="fd-act-meta-sep">·</span>
          <span className="fd-act-meta-val">{formatActivityDuration(live?.todayActiveMs ?? 0)}</span>
          {!trackingOff && !privateMode && !paused && live?.currentCategory && live.currentCategory !== "unknown" && (
            <>
              <span className="fd-act-meta-sep">·</span>
              <span className="fd-act-cat">{live.currentCategory}</span>
            </>
          )}
        </div>
        {!trackingOff && !privateMode && otherMonitorApps.length > 0 && (
          <div
            className="fd-act-other-mon fd-truncate"
            title={`Also visible: ${otherMonitorApps.map((a) => `${a.displayName} (${a.monitorLabel})`).join(", ")}`}
          >
            {otherMonitorApps.length === 1 ? (
              <>
                <span className="fd-act-other-label">
                  {otherMonitorApps[0].monitorLabel.replace(/^Monitor\s+/i, "Mon ")}
                </span>
                <span className="fd-act-meta-sep"> · </span>
                <span>{otherMonitorApps[0].displayName}</span>
              </>
            ) : (
              otherMonitorApps.map((a, idx) => (
                <React.Fragment key={a.key}>
                  {idx > 0 && <span className="fd-act-meta-sep"> · </span>}
                  <span className="fd-act-other-label">
                    {a.monitorLabel.replace(/^Monitor\s+/i, "M")}
                  </span>{" "}
                  <span>{a.displayName}</span>
                </React.Fragment>
              ))
            )}
          </div>
        )}
        <div className="fd-act-actions" role="group" aria-label="Activity controls">
          <button
            type="button"
            className={`fd-util-btn ${paused ? "active" : ""}`}
            onClick={() => onUpdateSettings({ ...settings, activityPaused: !paused })}
            title={paused ? "Resume activity tracking" : "Pause activity tracking"}
          >
            {paused ? <Play size={10} /> : <Pause size={10} />}
            <span>{paused ? "Resume" : "Pause"}</span>
          </button>
          <button
            type="button"
            className={`fd-util-btn ${privateMode ? "active" : ""}`}
            onClick={() => onUpdateSettings({ ...settings, activityPrivateMode: !privateMode })}
            title="Private session stops recording without clearing history"
          >
            <EyeOff size={10} />
            <span>Private</span>
          </button>
          <button
            type="button"
            className="fd-util-btn"
            onClick={() => void desktopBridge.openSettingsWindow("activity")}
            title="Open Activity History in Settings"
          >
            <History size={10} />
            <span>History</span>
          </button>
        </div>
      </div>

      <div className="fd-act-col-list">
        <div className="fd-act-eyebrow-row">
          <span className="fd-act-eyebrow">TOP APPS</span>
          <span className="fd-act-eyebrow-right">Today</span>
        </div>
        {topApps.length === 0 ? (
          <div className="fd-act-empty">No apps recorded yet</div>
        ) : (
          <div className="fd-act-rows">
            {topApps.map((app) => (
              <div key={app.appId} className="fd-act-row">
                <div className="fd-act-row-top">
                  <span className="fd-act-app-label">
                    {icons[app.appId] ? (
                      <img src={icons[app.appId]} alt="" width={12} height={12} className="fd-act-app-icon" />
                    ) : (
                      <span className="fd-act-app-dot" aria-hidden="true" />
                    )}
                    <span className="fd-truncate" title={app.displayName}>{app.displayName}</span>
                  </span>
                  <span className="fd-act-row-dur">{formatActivityDuration(app.activeMs)}</span>
                </div>
                <div className="fd-act-meter">
                  <div
                    className="fd-act-meter-fill"
                    style={{ width: `${Math.max(4, Math.round((app.activeMs / maxMs) * 100))}%` }}
                  />
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
});
