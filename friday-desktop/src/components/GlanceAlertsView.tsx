import * as React from "react";
import {
  Activity,
  AlertTriangle,
  Bell,
  Check,
  CheckCheck,
  CheckCircle2,
  Disc3,
  Droplets,
  Moon,
  WifiOff,
  X,
} from "lucide-react";
import { desktopBridge } from "../lib/bridge";
import {
  notificationHistory,
  type NotificationUrgency,
  type StoredNotification,
} from "../lib/notificationBus";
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

type AlertFilter = "all" | "system" | "media" | "todo" | "prayer" | "water" | "aoi";

const FILTER_LABELS: Record<AlertFilter, string> = {
  all: "All",
  system: "System",
  media: "Media",
  todo: "Tasks",
  prayer: "Prayer",
  water: "Water",
  aoi: "Friday",
};

const URGENCY_RANK: Record<NotificationUrgency, number> = {
  normal: 0,
  resolved: 1,
  unread: 2,
  important: 3,
  critical: 4,
};

export function resolveNotificationUrgency(n: StoredNotification): NotificationUrgency {
  if (n.urgency) return n.urgency;
  if (n.category === "network_recovered") return "resolved";
  if (n.severity === "critical" || n.severity === "urgent") return "critical";
  if (n.category === "network_incident" || n.category === "system_resource" || n.priority === "high") {
    return "important";
  }
  return n.read ? "normal" : "unread";
}

function formatAgo(ts: number): string {
  const sec = Math.max(0, Math.floor((Date.now() - ts) / 1000));
  if (sec < 60) return "now";
  if (sec < 3600) return `${Math.floor(sec / 60)}m`;
  return `${Math.floor(sec / 3600)}h`;
}

function formatJakartaTime(ts: number): string {
  try {
    return new Intl.DateTimeFormat("en-GB", {
      timeZone: "Asia/Jakarta",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    }).format(new Date(ts));
  } catch {
    const d = new Date(ts);
    return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  }
}

export interface ActivityBucket {
  index: number;
  hourLabel: string;
  count: number;
  unreadCount: number;
  urgency: NotificationUrgency;
  topTitle: string | null;
  isCurrentHour: boolean;
}

export function buildNotificationActivityBuckets(
  items: StoredNotification[],
  nowMs = Date.now(),
): ActivityBucket[] {
  const hourMs = 3600 * 1000;
  const currentBucketStart = Math.floor(nowMs / hourMs) * hourMs;
  const buckets: ActivityBucket[] = Array.from({ length: 12 }, (_, idx) => {
    const startMs = currentBucketStart - (11 - idx) * hourMs;
    return {
      index: idx,
      hourLabel: formatJakartaTime(startMs),
      count: 0,
      unreadCount: 0,
      urgency: "normal" as NotificationUrgency,
      topTitle: null,
      isCurrentHour: idx === 11,
    };
  });

  const earliestStart = currentBucketStart - 11 * hourMs;
  for (const n of items) {
    if (n.timestampMs < earliestStart || n.timestampMs > nowMs + 60_000) continue;
    const rawIdx = Math.floor((n.timestampMs - earliestStart) / hourMs);
    const idx = Math.max(0, Math.min(11, rawIdx));
    const b = buckets[idx];
    b.count += 1;
    if (!n.read) b.unreadCount += 1;
    const u = resolveNotificationUrgency(n);
    if (URGENCY_RANK[u] >= URGENCY_RANK[b.urgency]) {
      b.urgency = u;
      if (!b.topTitle) b.topTitle = n.title;
    }
  }
  return buckets;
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
  const [hoveredBucket, setHoveredBucket] = React.useState<ActivityBucket | null>(null);
  const unreadCount = React.useMemo(() => notifList.filter((n) => !n.read).length, [notifList]);

  const availableFilters: AlertFilter[] = React.useMemo(() => {
    const present = new Set<string>(notifList.map((n) => n.source));
    const list: AlertFilter[] = ["all"];
    for (const f of ["system", "media", "todo", "prayer", "water", "aoi"] as AlertFilter[]) {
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

  // Purposeful 12-hour real chronological activity histogram (zero fabricated bars!)
  const activityBuckets = React.useMemo(
    () => buildNotificationActivityBuckets(notifList),
    [notifList],
  );
  const maxBucketCount = React.useMemo(
    () => Math.max(1, ...activityBuckets.map((b) => b.count)),
    [activityBuckets],
  );

  // Determine overall semantic summary state strictly from real notification urgency
  const summaryState: { urgency: NotificationUrgency; label: string } = React.useMemo(() => {
    if (notifList.length === 0) return { urgency: "normal", label: "All Clear" };
    const unreadItems = notifList.filter((n) => !n.read);
    const pool = unreadItems.length > 0 ? unreadItems : [notifList[0]];
    let highest: NotificationUrgency = unreadItems.length > 0 ? "unread" : "normal";
    for (const item of pool) {
      const u = resolveNotificationUrgency(item);
      if (URGENCY_RANK[u] > URGENCY_RANK[highest]) highest = u;
    }
    const labels: Record<NotificationUrgency, string> = {
      critical: "Critical",
      important: "Important",
      unread: "Unread",
      resolved: "Resolved",
      normal: "Acknowledged",
    };
    return { urgency: highest, label: labels[highest] };
  }, [notifList]);

  const latestTs = notifList[0]?.timestampMs ?? null;

  const inspectSystemIncident = (n: StoredNotification) => {
    notificationHistory.markRead(n.id);
    if (n.incidentId || n.source === "system") {
      window.dispatchEvent(
        new CustomEvent("friday-open-health-inspector", {
          detail: { incidentId: n.incidentId ?? null },
        }),
      );
      if (onNavigateTab) onNavigateTab("device");
      return;
    }
    if (n.targetTab && onNavigateTab) onNavigateTab(n.targetTab);
  };

  return (
    <div className="fd-ga-layout">
      {/* Left: Restrained semantic summary + real 12h chronological bar timeline */}
      <div className={`fd-ga-summary urgency-${summaryState.urgency}`}>
        <div className="fd-row-between" style={{ gap: 4 }}>
          <span className={`fd-ga-status-chip urgency-${summaryState.urgency}`}>
            <span className="fd-ga-status-dot" aria-hidden="true" />
            {summaryState.label}
          </span>
          <div className="fd-row-gap" style={{ gap: 3 }}>
            {unreadCount > 0 && (
              <button
                type="button"
                className="fd-ga-clear-btn"
                onClick={() => {
                  notificationHistory.markAllRead();
                  soundManager.playEvent("ui.click", settings);
                }}
                title="Mark all as read (keeps history)"
                aria-label="Mark all notifications as read"
              >
                <CheckCheck size={11} />
              </button>
            )}
            {notifList.length > 0 && (
              <button
                type="button"
                className="fd-ga-clear-btn"
                onClick={() => {
                  notificationHistory.clearAll();
                  soundManager.playEvent("ui.click", settings);
                }}
                title="Dismiss all from inbox (preserves incident logs)"
                aria-label="Dismiss all notifications"
              >
                <X size={11} />
              </button>
            )}
          </div>
        </div>

        <div className="fd-ga-metrics">
          <div className="fd-ga-big-num">{unreadCount > 0 ? unreadCount : notifList.length}</div>
          <div className="fd-ga-num-sub">
            {notifList.length === 0
              ? "No recent activity"
              : unreadCount > 0
                ? `unread · ${notifList.length} total`
                : `${notifList.length} read · caught up`}
          </div>
          <div className="fd-ga-latest-ts">
            {hoveredBucket
              ? hoveredBucket.count > 0
                ? `${hoveredBucket.hourLabel} WIB · ${hoveredBucket.count} alert${hoveredBucket.count > 1 ? "s" : ""}`
                : `${hoveredBucket.hourLabel} WIB · quiet`
              : latestTs
                ? `Latest ${formatJakartaTime(latestTs)} WIB`
                : "12h activity"}
          </div>
        </div>

        {/* Real 12-hour hourly bar timeline (empty hours = quiet hairline, zero fabricated dots) */}
        <div
          className="fd-ga-timeline"
          role="img"
          aria-label={`Notification activity over the past 12 hours: ${notifList.length} total, ${unreadCount} unread`}
          onMouseLeave={() => setHoveredBucket(null)}
        >
          <div className="fd-ga-bars-field">
            {activityBuckets.map((b) => {
              const heightPx =
                b.count === 0 ? 2 : Math.max(6, Math.round((b.count / maxBucketCount) * 28));
              return (
                <button
                  key={b.index}
                  type="button"
                  className={`fd-ga-bar-col ${b.isCurrentHour ? "now" : ""}`}
                  onMouseEnter={() => setHoveredBucket(b)}
                  onFocus={() => setHoveredBucket(b)}
                  title={
                    b.count > 0
                      ? `${b.hourLabel} WIB · ${b.count} alert${b.count > 1 ? "s" : ""}${b.topTitle ? ` (${b.topTitle})` : ""}`
                      : `${b.hourLabel} WIB · no alerts`
                  }
                  aria-label={`${b.hourLabel} WIB: ${b.count} notifications`}
                >
                  <span
                    className={`fd-ga-bar ${b.count === 0 ? "empty" : `urgency-${b.urgency}`}`}
                    style={{ height: `${heightPx}px` }}
                  />
                </button>
              );
            })}
          </div>
          <div className="fd-ga-axis">
            <span>-12h</span>
            <span>-6h</span>
            <span className="fd-ga-axis-now">Now</span>
          </div>
        </div>
      </div>

      {/* Right: filter pills + structured notification feed */}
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
            <span>All caught up · System, Network, Todo, Water, Prayer &amp; Media alerts appear here</span>
          </div>
        ) : (
          <div className="fd-ga-list fd-chat-scroll">
            {filtered.map((n) => {
              const srcKey = (n.sourceApp || "").trim().toLowerCase();
              const appLogo = srcKey ? notifAppIcons[srcKey] : undefined;
              const artOk = n.artworkDataUrl && !brokenNotifImg[n.artworkDataUrl];
              const logoOk = appLogo && !brokenNotifImg[appLogo];
              const primarySrc = artOk ? n.artworkDataUrl! : logoOk ? appLogo! : null;
              const urgency = resolveNotificationUrgency(n);
              return (
                <div
                  key={n.id}
                  className={`fd-nc-item fd-ga-item urgency-${urgency} ${n.read ? "read" : ""}`}
                  onClick={() => inspectSystemIncident(n)}
                >
                  <span className="fd-nc-icon fd-ga-icon fd-ga-icon-wrap">
                    {primarySrc ? (
                      <img
                        src={primarySrc}
                        alt=""
                        className="fd-nc-icon-img"
                        onError={() => onMarkBrokenImg(primarySrc)}
                      />
                    ) : n.category === "network_incident" ? (
                      <WifiOff size={13} className={urgency === "critical" ? "fd-err" : "fd-warn"} />
                    ) : n.category === "network_recovered" ? (
                      <CheckCircle2 size={13} className="fd-ok" />
                    ) : n.category === "system_resource" ? (
                      <AlertTriangle size={13} className={urgency === "critical" ? "fd-err" : "fd-warn"} />
                    ) : n.category === "media_track" ? (
                      <Disc3 size={13} className="fd-accent" />
                    ) : n.source === "water" ? (
                      <Droplets size={13} className="fd-accent" />
                    ) : n.source === "prayer" ? (
                      <Moon size={13} className="fd-ok" />
                    ) : n.source === "system" ? (
                      <Activity size={13} className="fd-accent" />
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
                        {!n.read && <span className={`fd-ga-unread-dot urgency-${urgency}`} aria-label="Unread" />}
                        <span className="fd-ga-time" title={`${formatJakartaTime(n.timestampMs)} WIB`}>
                          {formatAgo(n.timestampMs)}
                        </span>
                      </div>
                    </div>
                    {n.body && <div className="fd-ga-body-text fd-truncate">{n.body}</div>}
                    {(n.source === "system" || n.incidentId) && (
                      <div className="fd-row" style={{ gap: 4, marginTop: 4 }}>
                        <button
                          type="button"
                          className="fd-chip"
                          style={{ padding: "1px 6px", fontSize: 9 }}
                          onClick={(e) => {
                            e.stopPropagation();
                            inspectSystemIncident(n);
                          }}
                        >
                          Inspect Health
                        </button>
                        {!n.read && (
                          <button
                            type="button"
                            className="fd-chip"
                            style={{ padding: "1px 6px", fontSize: 9 }}
                            onClick={(e) => {
                              e.stopPropagation();
                              notificationHistory.markRead(n.id);
                            }}
                          >
                            <Check size={8} /> Read
                          </button>
                        )}
                      </div>
                    )}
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
                    title="Dismiss (preserves incident history)"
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
