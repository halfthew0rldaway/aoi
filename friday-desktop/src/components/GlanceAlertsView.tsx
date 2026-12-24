import * as React from "react";
import { Bell, CheckCircle2, Disc3, Droplets, Moon, X } from "lucide-react";
import { desktopBridge } from "../lib/bridge";
import { notificationHistory, type StoredNotification } from "../lib/notificationBus";
import { soundManager } from "../lib/sfx";
import type { DesktopSettings, MiniAppId } from "../types";

export interface GlanceAlertsViewProps {
  notifList: StoredNotification[];
  notifAppIcons: Record<string, string>;
  brokenNotifImg: Record<string, boolean>;
  onMarkBrokenImg: (src: string) => void;
  settings: DesktopSettings;
  onNavigateTab?: (tab: MiniAppId) => void;
}

type AlertFilter = "all" | "media" | "todo" | "prayer" | "water" | "aoi";

const FILTER_LABELS: Record<AlertFilter, string> = {
  all: "All",
  media: "Media",
  todo: "Tasks",
  prayer: "Prayer",
  water: "Water",
  aoi: "Friday",
};

function formatAgo(ts: number): string {
  const sec = Math.max(0, Math.floor((Date.now() - ts) / 1000));
  if (sec < 60) return "now";
  if (sec < 3600) return `${Math.floor(sec / 60)}m`;
  return `${Math.floor(sec / 3600)}h`;
}

export const GlanceAlertsView = React.memo(function GlanceAlertsView({
  notifList,
  notifAppIcons,
  brokenNotifImg,
  onMarkBrokenImg,
  settings,
  onNavigateTab,
}: GlanceAlertsViewProps) {
  const [filter, setFilter] = React.useState<AlertFilter>("all");
  const unreadCount = notifList.filter((n) => !n.read).length;

  const availableFilters: AlertFilter[] = React.useMemo(() => {
    const present = new Set<string>(notifList.map((n) => n.source));
    const list: AlertFilter[] = ["all"];
    for (const f of ["media", "todo", "prayer", "water", "aoi"] as AlertFilter[]) {
      if (present.has(f)) list.push(f);
    }
    return list;
  }, [notifList]);

  React.useEffect(() => {
    if (filter !== "all" && !availableFilters.includes(filter)) {
      setFilter("all");
    }
  }, [filter, availableFilters]);

  const filtered = React.useMemo(
    () => (filter === "all" ? notifList : notifList.filter((n) => n.source === filter)),
    [notifList, filter],
  );

  // Plot real notification timestamps across a 12h timeline (0 = 12h ago, 1 = now)
  const scatterDots = React.useMemo(() => {
    const now = Date.now();
    const span = 12 * 3600 * 1000;
    const bins = new Array<number>(12).fill(0);
    const pts: Array<{ id: string; xPct: number; yPx: number; unread: boolean }> = [];
    for (const n of notifList.slice(0, 24)) {
      const age = Math.min(span, Math.max(0, now - n.timestampMs));
      const norm = 1 - age / span;
      const bin = Math.min(11, Math.floor(norm * 12));
      const stack = bins[bin]++;
      pts.push({
        id: n.id,
        xPct: Math.max(4, Math.min(96, norm * 92 + 4)),
        yPx: Math.min(34, stack * 7),
        unread: !n.read,
      });
    }
    return pts;
  }, [notifList]);

  const latestSource = notifList[0]?.source;
  const tintClass =
    latestSource === "prayer" || latestSource === "water"
      ? "tint-teal"
      : latestSource === "media"
        ? "tint-green"
        : latestSource === "todo"
          ? "tint-amber"
          : "";

  return (
    <div className="fd-ga-layout">
      {/* Left summary + 12h scatter timeline */}
      <div className={`fd-ga-summary ${tintClass}`}>
        <div className="fd-row-between">
          <span className="fd-ga-kicker">Recent<br />notifications</span>
          {notifList.length > 0 && (
            <button
              type="button"
              className="fd-ga-clear-btn"
              onClick={() => {
                notificationHistory.clearAll();
                soundManager.playEvent("ui.click", settings);
              }}
              title="Clear all notifications"
              aria-label="Clear all notifications"
            >
              <X size={11} />
            </button>
          )}
        </div>
        <div className="fd-ga-big-num">{unreadCount > 0 ? unreadCount : notifList.length}</div>
        <div className="fd-ga-num-sub">
          {notifList.length === 0
            ? "all caught up"
            : unreadCount > 0
              ? `unread · ${notifList.length} total`
              : "recent alerts"}
        </div>

        <div className="fd-ga-timeline" aria-hidden="true">
          <div className="fd-ga-dots-field">
            {scatterDots.map((d) => (
              <span
                key={d.id}
                className={`fd-ga-dot ${d.unread ? "unread" : ""}`}
                style={{ left: `${d.xPct}%`, bottom: `${d.yPx}px` }}
              />
            ))}
          </div>
          <div className="fd-ga-axis">
            <span>12h ago</span>
            <span>now</span>
          </div>
        </div>
      </div>

      {/* Right: filter pills + notification list with real app logos / artwork */}
      <div className="fd-ga-right">
        <div className="fd-ga-filters">
          {availableFilters.map((f) => {
            const count = f === "all" ? notifList.length : notifList.filter((n) => n.source === f).length;
            return (
              <button
                key={f}
                type="button"
                className={`fd-ga-pill ${filter === f ? "active" : ""}`}
                onClick={() => setFilter(f)}
              >
                {FILTER_LABELS[f]}
                {f === "all" && count > 0 ? ` · ${count}` : ""}
              </button>
            );
          })}
        </div>

        {filtered.length === 0 ? (
          <div className="fd-nc-empty fd-ga-empty">
            <Bell size={16} className="fd-muted" />
            <span>All caught up · Friday, Todo, Water, Prayer &amp; Media alerts appear here</span>
          </div>
        ) : (
          <div className="fd-ga-list fd-chat-scroll">
            {filtered.map((n) => {
              const srcKey = (n.sourceApp || "").trim().toLowerCase();
              const appLogo = srcKey ? notifAppIcons[srcKey] : undefined;
              const artOk = n.artworkDataUrl && !brokenNotifImg[n.artworkDataUrl];
              const logoOk = appLogo && !brokenNotifImg[appLogo];
              const primarySrc = artOk ? n.artworkDataUrl! : logoOk ? appLogo! : null;
              return (
                <div
                  key={n.id}
                  className={`fd-nc-item fd-ga-item ${n.read ? "read" : ""}`}
                  onClick={() => {
                    notificationHistory.markRead(n.id);
                    if (n.targetTab && onNavigateTab) onNavigateTab(n.targetTab);
                  }}
                >
                  <span className="fd-nc-icon fd-ga-icon fd-ga-icon-wrap">
                    {primarySrc ? (
                      <img
                        src={primarySrc}
                        alt=""
                        className="fd-nc-icon-img"
                        onError={() => onMarkBrokenImg(primarySrc)}
                      />
                    ) : n.category === "media_track" ? (
                      <Disc3 size={13} className="fd-accent" />
                    ) : n.source === "water" ? (
                      <Droplets size={13} className="fd-accent" />
                    ) : n.source === "prayer" ? (
                      <Moon size={13} className="fd-ok" />
                    ) : (
                      <CheckCircle2 size={13} className="fd-ok" />
                    )}
                    {artOk && logoOk && (
                      <img
                        src={appLogo!}
                        alt=""
                        className="fd-ga-app-badge"
                        onError={() => onMarkBrokenImg(appLogo!)}
                      />
                    )}
                  </span>
                  <div className="fd-nc-body">
                    <div className="fd-nc-top fd-ga-top-row">
                      <strong className="fd-ga-title fd-truncate">{n.title}</strong>
                      <div className="fd-ga-right-meta">
                        {!n.read && <span className="fd-ga-unread-dot" aria-label="Unread" />}
                        <span className="fd-ga-time">{formatAgo(n.timestampMs)}</span>
                      </div>
                    </div>
                    {n.body && <div className="fd-ga-body-text fd-truncate">{n.body}</div>}
                    {(n.reminderId || n.taskId) && (
                      <div className="fd-row" style={{ gap: 4, marginTop: 4 }}>
                        <button
                          type="button"
                          className="fd-chip"
                          style={{ padding: "1px 6px", fontSize: 9 }}
                          onClick={(e) => {
                            e.stopPropagation();
                            if (n.reminderId) {
                              void desktopBridge.aoiPost(`/api/reminders/${encodeURIComponent(n.reminderId)}/ack`, {
                                via: "desktop",
                              });
                            } else if (n.taskId) {
                              void desktopBridge.aoiPost("/api/tasks/reminders/ack", {
                                dedup_key: n.dedupKey,
                                task_id: n.taskId,
                                client_surface: "desktop_notch",
                              });
                            }
                            notificationHistory.dismiss(n.id);
                            window.dispatchEvent(new Event("friday-tasks-updated"));
                          }}
                        >
                          Ack
                        </button>
                        <button
                          type="button"
                          className="fd-chip"
                          style={{ padding: "1px 6px", fontSize: 9 }}
                          onClick={(e) => {
                            e.stopPropagation();
                            const snoozeMin = settings.todoSnoozeMin || 15;
                            if (n.reminderId) {
                              void desktopBridge.aoiPost(`/api/reminders/${encodeURIComponent(n.reminderId)}/snooze`, {
                                minutes: snoozeMin,
                                source_interface: "desktop",
                              });
                            } else if (n.taskId) {
                              void desktopBridge.aoiPost(`/api/tasks/${encodeURIComponent(n.taskId)}/snooze`, {
                                minutes: snoozeMin,
                                client_surface: "desktop_notch",
                              });
                            }
                            notificationHistory.dismiss(n.id);
                            window.dispatchEvent(new Event("friday-tasks-updated"));
                          }}
                        >
                          +{settings.todoSnoozeMin || 15}m
                        </button>
                        <button
                          type="button"
                          className="fd-chip"
                          style={{ padding: "1px 6px", fontSize: 9 }}
                          onClick={(e) => {
                            e.stopPropagation();
                            if (n.reminderId) {
                              void desktopBridge.aoiPost(`/api/reminders/${encodeURIComponent(n.reminderId)}/complete`, {
                                sync_task: true,
                                source_interface: "desktop",
                              });
                            } else if (n.taskId) {
                              void desktopBridge.aoiPost(`/api/tasks/${encodeURIComponent(n.taskId)}/complete`, {});
                            }
                            notificationHistory.dismiss(n.id);
                            window.dispatchEvent(new Event("friday-tasks-updated"));
                          }}
                        >
                          Done
                        </button>
                      </div>
                    )}
                  </div>
                  <button
                    type="button"
                    className="fd-icon-btn"
                    style={{ width: 18, height: 18 }}
                    onClick={(e) => {
                      e.stopPropagation();
                      notificationHistory.dismiss(n.id);
                    }}
                    aria-label="Dismiss"
                  >
                    <X size={10} />
                  </button>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
});
