import type {
  CanonicalReminder,
  NotificationMotionProfile,
  NotificationPresentation,
  NotificationSeverity,
  ReminderSettings,
} from "@/types/nexus";

export const NOTIFICATION_SEVERITY_RANK: Record<NotificationSeverity, number> = {
  informational: 0,
  low: 1,
  normal: 2,
  high: 3,
  urgent: 4,
  critical: 5,
};

export interface SeverityVisualProfile {
  label: string;
  attentionLevel: string;
  outlineHex: string;
  outlineCssVar: string;
  badgeBgClass: string;
  badgeTextClass: string;
  motionProfile: NotificationMotionProfile;
  shakeRepeats: number;
  animationDurationMs: number;
  soundCue: "none" | "soft" | "chime" | "alert" | "urgent";
  autoDismissMs: number;
}

export const SEVERITY_VISUAL_PROFILES: Record<NotificationSeverity, SeverityVisualProfile> = {
  informational: {
    label: "Info",
    attentionLevel: "subtle",
    outlineHex: "#7a6982",
    outlineCssVar: "var(--border-strong)",
    badgeBgClass: "bg-[var(--surface-2)]",
    badgeTextClass: "text-[var(--text-secondary)]",
    motionProfile: "fade",
    shakeRepeats: 0,
    animationDurationMs: 220,
    soundCue: "none",
    autoDismissMs: 4500,
  },
  low: {
    label: "Low",
    attentionLevel: "gentle",
    outlineHex: "#a9dcc8",
    outlineCssVar: "var(--memphis-mint)",
    badgeBgClass: "bg-[var(--memphis-mint)]",
    badgeTextClass: "text-[#171717]",
    motionProfile: "fade",
    shakeRepeats: 0,
    animationDurationMs: 240,
    soundCue: "none",
    autoDismissMs: 5500,
  },
  normal: {
    label: "Normal",
    attentionLevel: "standard",
    outlineHex: "#5475f0",
    outlineCssVar: "var(--memphis-cobalt)",
    badgeBgClass: "bg-[var(--memphis-cobalt)]",
    badgeTextClass: "text-white",
    motionProfile: "slide",
    shakeRepeats: 0,
    animationDurationMs: 280,
    soundCue: "soft",
    autoDismissMs: 8000,
  },
  high: {
    label: "High",
    attentionLevel: "elevated",
    outlineHex: "#f59e0b",
    outlineCssVar: "var(--memphis-mustard)",
    badgeBgClass: "bg-[var(--memphis-mustard)]",
    badgeTextClass: "text-[#171717]",
    motionProfile: "pulse",
    shakeRepeats: 1,
    animationDurationMs: 460,
    soundCue: "chime",
    autoDismissMs: 14000,
  },
  urgent: {
    label: "Urgent",
    attentionLevel: "urgent",
    outlineHex: "#f04432",
    outlineCssVar: "var(--memphis-coral)",
    badgeBgClass: "bg-[var(--memphis-coral)]",
    badgeTextClass: "text-white",
    motionProfile: "shake_medium",
    shakeRepeats: 2,
    animationDurationMs: 620,
    soundCue: "alert",
    autoDismissMs: 0,
  },
  critical: {
    label: "Critical",
    attentionLevel: "critical",
    outlineHex: "#dc2626",
    outlineCssVar: "#dc2626",
    badgeBgClass: "bg-[#dc2626]",
    badgeTextClass: "text-white",
    motionProfile: "shake_strong",
    shakeRepeats: 3,
    animationDurationMs: 740,
    soundCue: "urgent",
    autoDismissMs: 0,
  },
};

export const LOCAL_NOTIFICATION_MUTE_KEY = "aoi.notif.localMute.v1";

export function readLocalNotificationMute(): boolean {
  try {
    return window.localStorage.getItem(LOCAL_NOTIFICATION_MUTE_KEY) === "1";
  } catch {
    return false;
  }
}

export function writeLocalNotificationMute(muted: boolean): void {
  try {
    if (muted) window.localStorage.setItem(LOCAL_NOTIFICATION_MUTE_KEY, "1");
    else window.localStorage.removeItem(LOCAL_NOTIFICATION_MUTE_KEY);
  } catch {
    // ignore storage errors
  }
}

export function resolveShouldReduceMotion(
  settings?: Partial<ReminderSettings> | null,
  systemPrefersReduced = false,
): boolean {
  const mode = settings?.reduced_motion_override ?? "system";
  if (mode === "always") return true;
  if (mode === "never") return false;
  return systemPrefersReduced;
}

export function resolveNotificationPresentation(
  reminder: CanonicalReminder,
  opts?: {
    nowMs?: number;
    settings?: Partial<ReminderSettings> | null;
    systemPrefersReduced?: boolean;
  },
): NotificationPresentation {
  const ts = opts?.nowMs ?? Date.now();
  const base = reminder.notification_presentation;

  let severity: NotificationSeverity = "normal";
  let isOverdue = false;
  let overdueMinutes = 0;

  if (base && base.severity in SEVERITY_VISUAL_PROFILES) {
    severity = base.severity;
    isOverdue = Boolean(base.is_overdue);
    overdueMinutes = Number(base.overdue_minutes ?? 0);
  } else {
    const state = reminder.lifecycle_state;
    const prio = reminder.priority;
    if (
      typeof reminder.scheduled_at_ms === "number" &&
      !["draft", "acknowledged", "completed", "cancelled", "expired", "snoozed"].includes(state)
    ) {
      const diff = ts - reminder.scheduled_at_ms;
      if (diff >= 60_000) {
        isOverdue = true;
        overdueMinutes = Math.floor(diff / 60_000);
      }
    }
    if (state === "draft") severity = "informational";
    else if (prio === "critical" || reminder.category === "emergency") severity = "critical";
    else if (reminder.reminder_type === "wake_up" || reminder.allow_phone_call) {
      severity = state === "escalating" ? "critical" : "urgent";
    } else if (prio === "urgent" || state === "escalating") severity = "urgent";
    else if (prio === "high" || state === "delivery_failed" || (isOverdue && overdueMinutes >= 15)) {
      severity = "high";
    } else if (prio === "low") severity = isOverdue ? "normal" : "low";
    else severity = isOverdue && overdueMinutes >= 5 ? "high" : "normal";
  }

  const profile = SEVERITY_VISUAL_PROFILES[severity];
  const settings = opts?.settings;
  let motionProfile: NotificationMotionProfile = base?.motion_profile ?? profile.motionProfile;
  let shakeRepeats = typeof base?.shake_repeats === "number" ? base.shake_repeats : profile.shakeRepeats;
  let soundCue = (base?.sound_cue ?? profile.soundCue) as NotificationPresentation["sound_cue"];

  if (settings) {
    const ov = settings.severity_attention_overrides?.[severity];
    if (ov) {
      if (ov.motion_profile) motionProfile = ov.motion_profile;
      if (typeof ov.shake_repeats === "number") shakeRepeats = Math.max(0, Math.min(4, ov.shake_repeats));
      if (ov.sound_cue) soundCue = ov.sound_cue;
    }
    if (settings.notification_animation_enabled === false) {
      motionProfile = "none";
      shakeRepeats = 0;
    } else if (settings.notch_shake_enabled === false) {
      if (motionProfile === "shake_medium" || motionProfile === "shake_strong") {
        motionProfile = "pulse";
      }
      shakeRepeats = 0;
    }
    if (settings.animation_intensity === "subtle" && shakeRepeats > 1) {
      shakeRepeats = 1;
    } else if (settings.animation_intensity === "strong" && shakeRepeats > 0) {
      shakeRepeats = Math.min(4, shakeRepeats + 1);
    }
    if (settings.sound_enabled === false) {
      soundCue = "none";
    }
  }

  if (resolveShouldReduceMotion(settings, Boolean(opts?.systemPrefersReduced))) {
    motionProfile = "fade";
    shakeRepeats = 0;
  }

  const dismissed = Boolean(reminder.metadata?.active_notification_dismissed);
  const nonActionable = ["draft", "acknowledged", "completed", "cancelled", "expired"].includes(
    reminder.lifecycle_state,
  );
  const actionable = base?.actionable ?? (!nonActionable && !dismissed && !reminder.muted);

  const dueLabel =
    base?.due_label ??
    (isOverdue
      ? overdueMinutes >= 60
        ? `Overdue ${Math.floor(overdueMinutes / 60)}h ${overdueMinutes % 60}m`
        : `Overdue ${overdueMinutes}m`
      : reminder.lifecycle_state === "due"
        ? "Due now"
        : reminder.lifecycle_state === "snoozed"
          ? "Snoozed"
          : reminder.lifecycle_state.replace("_", " "));

  return {
    notification_id: base?.notification_id ?? `notif-${reminder.id}-r${reminder.revision}`,
    reminder_id: reminder.id,
    task_id: reminder.task_id,
    revision: reminder.revision,
    lifecycle_state: reminder.lifecycle_state,
    delivery_status: reminder.delivery_status,
    severity,
    severity_rank: NOTIFICATION_SEVERITY_RANK[severity],
    label: profile.label,
    attention_level: profile.attentionLevel,
    outline_token: base?.outline_token ?? severity,
    outline_hex: base?.outline_hex ?? profile.outlineHex,
    motion_profile: motionProfile,
    shake_repeats: shakeRepeats,
    animation_duration_ms: base?.animation_duration_ms ?? profile.animationDurationMs,
    sound_cue: soundCue,
    auto_dismiss_ms: base?.auto_dismiss_ms ?? profile.autoDismissMs,
    is_overdue: isOverdue,
    overdue_minutes: overdueMinutes,
    due_label: dueLabel,
    actionable,
    available_actions:
      base?.available_actions ??
      (actionable ? ["done", "ack", "snooze", "reschedule", "dismiss"] : []),
    dismissed,
  };
}

export function getNotificationMotionClass(pres: NotificationPresentation): string {
  switch (pres.motion_profile) {
    case "shake_strong":
      return "aoi-notif-shake-strong";
    case "shake_medium":
      return "aoi-notif-shake-medium";
    case "pulse":
      return "aoi-notif-pulse";
    case "slide":
      return "aoi-notif-slide";
    case "fade":
      return "aoi-notif-fade";
    default:
      return "";
  }
}

/**
 * Play a short, gentle synthesized Web Audio cue strictly when user opted in (`sound_enabled`).
 * Silently no-ops under autoplay restrictions, jsdom, or missing Web Audio API.
 */
export function playNotificationCue(
  cue: NotificationPresentation["sound_cue"],
  soundEnabled: boolean,
): void {
  if (!soundEnabled || cue === "none" || typeof window === "undefined") return;
  const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  if (!AudioCtx) return;
  try {
    const ctx = new AudioCtx();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    const freqMap: Record<Exclude<NotificationPresentation["sound_cue"], "none">, number[]> = {
      soft: [440],
      chime: [523.25, 659.25],
      alert: [659.25, 880],
      urgent: [783.99, 1046.5, 783.99],
    };
    const freqs = freqMap[cue];
    osc.type = cue === "urgent" ? "triangle" : "sine";
    gain.gain.setValueAtTime(0.06, ctx.currentTime);
    freqs.forEach((f, idx) => {
      osc.frequency.setValueAtTime(f, ctx.currentTime + idx * 0.14);
    });
    const end = ctx.currentTime + freqs.length * 0.14 + 0.18;
    gain.gain.exponentialRampToValueAtTime(0.001, end);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start();
    osc.stop(end);
    window.setTimeout(() => {
      void ctx.close().catch(() => {});
    }, Math.ceil((freqs.length * 0.14 + 0.3) * 1000));
  } catch {
    // Respect browser autoplay policies without throwing
  }
}
