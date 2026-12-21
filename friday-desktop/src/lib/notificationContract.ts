export type CanonicalSeverity =
  | "informational"
  | "low"
  | "normal"
  | "high"
  | "urgent"
  | "critical";

export type CanonicalMotionProfile =
  | "none"
  | "fade"
  | "slide"
  | "pulse"
  | "shake_medium"
  | "shake_strong";

export const CANONICAL_SEVERITY_RANK: Record<CanonicalSeverity, number> = {
  informational: 0,
  low: 1,
  normal: 2,
  high: 3,
  urgent: 4,
  critical: 5,
};

export interface DesktopSeverityProfile {
  label: string;
  outlineHex: string;
  motionProfile: CanonicalMotionProfile;
  shakeRepeats: number;
  durationMs: number;
  autoDismissMs: number;
}

export const DESKTOP_SEVERITY_PROFILES: Record<CanonicalSeverity, DesktopSeverityProfile> = {
  informational: {
    label: "Info",
    outlineHex: "#7a6982",
    motionProfile: "fade",
    shakeRepeats: 0,
    durationMs: 220,
    autoDismissMs: 4500,
  },
  low: {
    label: "Low",
    outlineHex: "#a9dcc8",
    motionProfile: "fade",
    shakeRepeats: 0,
    durationMs: 240,
    autoDismissMs: 5500,
  },
  normal: {
    label: "Normal",
    outlineHex: "#5475f0",
    motionProfile: "slide",
    shakeRepeats: 0,
    durationMs: 280,
    autoDismissMs: 8000,
  },
  high: {
    label: "High",
    outlineHex: "#f59e0b",
    motionProfile: "pulse",
    shakeRepeats: 1,
    durationMs: 460,
    autoDismissMs: 14000,
  },
  urgent: {
    label: "Urgent",
    outlineHex: "#f04432",
    motionProfile: "shake_medium",
    shakeRepeats: 2,
    durationMs: 620,
    autoDismissMs: 0, // sticky until acted on
  },
  critical: {
    label: "Critical",
    outlineHex: "#dc2626",
    motionProfile: "shake_strong",
    shakeRepeats: 3,
    durationMs: 740,
    autoDismissMs: 0, // sticky until acted on
  },
};

export interface RawReminderPresentation {
  notification_id?: string;
  severity?: string;
  outline_hex?: string;
  motion_profile?: string;
  shake_repeats?: number;
  auto_dismiss_ms?: number;
  is_overdue?: boolean;
  overdue_minutes?: number;
  due_label?: string;
  actionable?: boolean;
  available_actions?: string[];
}

export function normalizeSeverity(raw: string | undefined | null, fallbackPrio?: string): CanonicalSeverity {
  const s = String(raw || fallbackPrio || "normal").trim().toLowerCase();
  if (s === "informational" || s === "low" || s === "normal" || s === "high" || s === "urgent" || s === "critical") {
    return s;
  }
  return "normal";
}

export function isUrgentSeverity(sev: CanonicalSeverity | undefined): boolean {
  return sev === "high" || sev === "urgent" || sev === "critical";
}

export function resolveNotchMotionClass(
  profile: CanonicalMotionProfile | undefined,
  opts?: { reducedMotion?: boolean; shakeEnabled?: boolean },
): string {
  if (opts?.reducedMotion) return "fd-notif-motion-fade";
  if (!profile || profile === "none") return "";
  if (opts?.shakeEnabled === false && (profile === "shake_medium" || profile === "shake_strong")) {
    return "fd-notif-motion-pulse";
  }
  switch (profile) {
    case "shake_strong":
      return "fd-notif-motion-shake-strong";
    case "shake_medium":
      return "fd-notif-motion-shake-medium";
    case "pulse":
      return "fd-notif-motion-pulse";
    case "slide":
      return "fd-notif-motion-slide";
    default:
      return "fd-notif-motion-fade";
  }
}

export function mapPriorityFromSeverity(sev: CanonicalSeverity): "high" | "normal" | "low" {
  if (sev === "high" || sev === "urgent" || sev === "critical") return "high";
  if (sev === "normal") return "normal";
  return "low";
}
