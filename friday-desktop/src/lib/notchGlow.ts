import type { FridayNotificationEvent } from "./notificationBus";

export type NotchEdgeGlowTone = "none" | "attention" | "working" | "success";

export interface NotchEdgeGlowState {
  tone: NotchEdgeGlowTone;
  badge?: string;
}

/**
 * Strictly event-driven outer edge/corner glow state for the collapsed Notch.
 * Resting / idle state MUST always stay flat neutral (`tone: "none"`).
 */
export function computeNotchEdgeGlow(params: {
  expanded: boolean;
  locked: boolean;
  voiceBusy: boolean;
  activeNotif: FridayNotificationEvent | null;
  queuedNotifCount: number;
  hudToast: string | null;
}): NotchEdgeGlowState {
  if (params.expanded) return { tone: "none" };

  if (params.voiceBusy) {
    return { tone: "working" };
  }

  const notif = params.activeNotif;
  if (notif) {
    if (notif.category === "water_goal" || notif.category === "todo_done") {
      return { tone: "success" };
    }
    if (
      notif.priority === "high" ||
      notif.isOverdue ||
      notif.category === "prayer_time" ||
      notif.category === "prayer_upcoming" ||
      notif.category === "todo_deadline" ||
      notif.category === "water_reminder"
    ) {
      const count = Math.max(1, params.queuedNotifCount + 1);
      return {
        tone: "attention",
        badge: params.locked ? undefined : `${count} NEEDS YOU`,
      };
    }
    if (notif.category === "media_track") {
      return { tone: "none" };
    }
  }

  if (params.hudToast) {
    const lower = params.hudToast.toLowerCase();
    if (lower.includes("sent") || lower.includes("saved") || lower.includes("done") || lower.includes("copied")) {
      return { tone: "success" };
    }
  }

  return { tone: "none" };
}
