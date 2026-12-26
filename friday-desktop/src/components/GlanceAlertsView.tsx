import * as React from "react";
import {
  Activity,
  AlertTriangle,
  Bell,
  Check,
  CheckCheck,
  CheckCircle2,
  ChevronDown,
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
  const [expandedId, setExpandedId] = React.useState<string | null>(null);
  const [dismissingIds, setDismissingIds] = React.useState<Record<string, boolean>>({});
  const dismissTimersRef = React.useRef<number[]>([]);

  React.useEffect(() => {
    return () => {
      for (const id of dismissTimersRef.current) window.clearTimeout(id);
      dismissTimersRef.current = [];
    };
  }, []);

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

  // Overall semantic summary state strictly derived from real notification urgency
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
      important: "Attention",
      unread: "Unread",
      resolved: "Resolved",
      normal: "Caught Up",
    };
    return { urgency: highest, label: labels[highest] };
  }, [notifList]);

  const latestTs = notifList[0]?.timestampMs ?? null;

  const dismissSmoothly = React.useCallback(
    (id: string) => {
      if (settings.reducedMotion) {
        notificationHistory.dismiss(id);
        return;
      }
      setDismissingIds((prev) => ({ ...prev, [id]: true }));
      const tid = window.setTimeout(() => {
        notificationHistory.dismiss(id);
        setDismissingIds((prev) => {
          const next = { ...prev };
          delete next[id];
          return next;
        });
      }, 150);
      dismissTimersRef.current.push(tid);
    },
    [settings.reducedMotion],
  );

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
      {/* Left: Restrained semantic overview + proportional 12h chronological histogram */}
      <aside className={`fd-ga-summary urgency-${summaryState.urgency}`}>
        <div className="fd-ga-summary-head">
          <span className={`fd-ga-status-chip urgency-${summaryState.urgency}`}>
            <span className="fd-ga-status-dot" aria-hidden="true" />
            {summaryState.label}
          </span>
          <div className="fd-ga-summary-actions">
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
                <CheckCheck size={12} />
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
                <X size={12} />
              </button>
            )}
          </div>
        </div>

        <div className="fd-ga-metrics">
          <div className="fd-ga-count-row">
            <span className="fd-ga-big-num">{unreadCount > 0 ? unreadCount : notifList.length}</span>
            <span className="fd-ga-num-sub">
              {notifList.length === 0
                ? "alerts"
                : unreadCount > 0
                  ? `unread of ${notifList.length}`
                  : "in history"}
            </span>
          </div>
          <div className="fd-ga-latest-ts">
            {hoveredBucket
              ? hoveredBucket.count > 0
                ? `${hoveredBucket.hourLabel} WIB · ${hoveredBucket.count} alert${hoveredBucket.count > 1 ? "s" : ""}`
                : `${hoveredBucket.hourLabel} WIB · quiet`
              : latestTs
                ? `Latest ${formatJakartaTime(latestTs)} WIB`
                : "12-hour activity"}
          </div>
        </div>

        {/* Real 12-hour hourly bar timeline (empty hours = hairline, zero fabricated bars) */}
        <div
          className="fd-ga-timeline"
          role="img"
          aria-label={`Notification activity over the past 12 hours: ${notifList.length} total, ${unreadCount} unread`}
          onMouseLeave={() => setHoveredBucket(null)}
        >
          <div className="fd-ga-bars-field">
            {activityBuckets.map((b) => {
              const heightPx =
                b.count === 0 ? 2 : Math.max(7, Math.round((b.count / maxBucketCount) * 38));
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
      </aside>

      {/* Right: Clean filter bar + structured naturally-growing notification feed */}
      <div className="fd-ga-right">
        <div className="fd-ga-filters" role="tablist" aria-label="Filter notifications">
          {availableFilters.map((f) => {
            const count = f === "all" ? notifList.length : notifList.filter((n) => n.source === f).length;
            return (
              <button
                key={f}
                type="button"
                role="tab"
                aria-selected={filter === f}
                className={`fd-ga-pill ${filter === f ? "active" : ""}`}
                onClick={() => setFilter(f)}
              >
                <span>{FILTER_LABELS[f]}</span>
                {count > 0 && <span className="fd-ga-pill-count">{count}</span>}
              </button>
            );
          })}
        </div>

        {filtered.length === 0 ? (
          <div className="fd-ga-empty">
            <Bell size={16} className="fd-ga-empty-icon" />
            <div className="fd-ga-empty-copy">
              <strong>All caught up</strong>
              <span>System health, network incidents, tasks, prayer, water &amp; media updates appear here.</span>
            </div>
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
              const isExpanded = expandedId === n.id;
              const isDismissing = Boolean(dismissingIds[n.id]);
              const hasLongBody = Boolean(n.body && n.body.length > 68);
              const hasInlineActions = Boolean(n.source === "system" || n.incidentId || n.reminderId || n.taskId);

              return (
                <article
                  key={n.id}
                  className={`fd-alert-card urgency-${urgency} ${n.read ? "is-read" : "is-unread"} ${isExpanded ? "is-expanded" : ""} ${isDismissing ? "is-dismissing" : ""}`}
                  onClick={() => {
                    if (hasLongBody && !isExpanded) {
                      notificationHistory.markRead(n.id);
                      setExpandedId(n.id);
                    } else {
                      inspectSystemIncident(n);
                    }
                  }}
                >
                  {/* Icon slot: artwork/app logo uses clean rounded frame; vector icons stay standalone without heavy boxes */}
                  <div className={`fd-alert-icon ${primarySrc ? "has-media" : `standalone urgency-${urgency}`}`}>
                    {primarySrc ? (
                      <img
                        src={primarySrc}
                        alt=""
                        className="fd-alert-icon-img"
                        onError={() => onMarkBrokenImg(primarySrc)}
                      />
                    ) : n.category === "network_incident" ? (
                      <WifiOff size={14} />
                    ) : n.category === "network_recovered" ? (
                      <CheckCircle2 size={14} />
                    ) : n.category === "system_resource" ? (
                      <AlertTriangle size={14} />
                    ) : n.category === "media_track" ? (
                      <Disc3 size={14} />
                    ) : n.source === "water" ? (
                      <Droplets size={14} />
                    ) : n.source === "prayer" ? (
                      <Moon size={14} />
                    ) : n.source === "system" ? (
                      <Activity size={14} />
                    ) : (
                      <CheckCircle2 size={14} />
                    )}
                    {artOk && logoOk && (
                      <img
                        src={appLogo!}
                        alt=""
                        className="fd-ga-app-badge"
                        onError={() => onMarkBrokenImg(appLogo!)}
                      />
                    )}
                  </div>

                  {/* Structured Content Body */}
                  <div className="fd-alert-content">
                    <div className="fd-alert-head">
                      <div className="fd-alert-title-group">
                        <strong className="fd-alert-title">{n.title}</strong>
                        {(urgency === "critical" || urgency === "important") && (
                          <span className={`fd-alert-sev-tag urgency-${urgency}`}>
                            {urgency === "critical" ? "Critical" : "Alert"}
                          </span>
                        )}
                      </div>
                      <div className="fd-alert-meta">
                        {!n.read && <span className={`fd-ga-unread-dot urgency-${urgency}`} aria-label="Unread" />}
                        <span className="fd-ga-time" title={`${formatJakartaTime(n.timestampMs)} WIB`}>
                          {formatAgo(n.timestampMs)}
                        </span>
                        <button
                          type="button"
                          className="fd-alert-dismiss-btn"
                          onClick={(e) => {
                            e.stopPropagation();
                            dismissSmoothly(n.id);
                          }}
                          title="Dismiss (preserves incident history)"
                          aria-label="Dismiss"
                        >
                          <X size={11} />
                        </button>
                      </div>
                    </div>

                    {n.body && (
                      <p className={`fd-alert-desc ${isExpanded ? "expanded" : ""}`}>{n.body}</p>
                    )}

                    {/* Contextual Action Footer */}
                    {(hasInlineActions || hasLongBody || !n.read) && (
                      <div className={`fd-alert-actions ${hasInlineActions || isExpanded ? "always-show" : "hover-show"}`}>
                        {(n.source === "system" || n.incidentId) && (
                          <button
                            type="button"
                            className="fd-alert-act primary"
                            onClick={(e) => {
                              e.stopPropagation();
                              inspectSystemIncident(n);
                            }}
                          >
                            Inspect Health
                          </button>
                        )}
                        {(n.reminderId || n.taskId) && (
                          <>
                            <button
                              type="button"
                              className="fd-alert-act primary"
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
                                dismissSmoothly(n.id);
                                window.dispatchEvent(new Event("friday-tasks-updated"));
                              }}
                            >
                              Done
                            </button>
                            <button
                              type="button"
                              className="fd-alert-act"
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
                                dismissSmoothly(n.id);
                                window.dispatchEvent(new Event("friday-tasks-updated"));
                              }}
                            >
                              +{settings.todoSnoozeMin || 15}m
                            </button>
                            <button
                              type="button"
                              className="fd-alert-act"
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
                                dismissSmoothly(n.id);
                                window.dispatchEvent(new Event("friday-tasks-updated"));
                              }}
                            >
                              Ack
                            </button>
                          </>
                        )}
                        {!n.read && (
                          <button
                            type="button"
                            className="fd-alert-act"
                            onClick={(e) => {
                              e.stopPropagation();
                              notificationHistory.markRead(n.id);
                            }}
                          >
                            <Check size={9} /> Read
                          </button>
                        )}
                        {hasLongBody && (
                          <button
                            type="button"
                            className="fd-alert-act subtle"
                            onClick={(e) => {
                              e.stopPropagation();
                              setExpandedId((cur) => (cur === n.id ? null : n.id));
                            }}
                          >
                            <ChevronDown
                              size={10}
                              style={{
                                transform: isExpanded ? "rotate(180deg)" : undefined,
                                transition: "transform 140ms ease",
                              }}
                            />
                            {isExpanded ? "Less" : "Details"}
                          </button>
                        )}
                        {isExpanded && (
                          <span className="fd-alert-expanded-ts">{formatJakartaTime(n.timestampMs)} WIB</span>
                        )}
                      </div>
                    )}
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
});
