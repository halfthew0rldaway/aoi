import type { QuickCaptureItem, QuickCaptureType } from "../types";

export const QUICK_CAPTURE_TYPES: Array<{ id: QuickCaptureType; label: string }> = [
  { id: "note", label: "Note" },
  { id: "task", label: "Task" },
  { id: "reminder", label: "Reminder" },
  { id: "idea", label: "Idea" },
  { id: "link", label: "Link" },
  { id: "snippet", label: "Snippet" },
];

export interface ParsedCaptureDraft {
  captureType: QuickCaptureType;
  cleanText: string;
  project: string;
  scheduledAt: string | null;
  ambiguousReason: string | null;
}

const REMINDER_PREFIX_RE = /^(remind(?:\s+me)?\s+(?:to\s+)?|ingetin(?:\s+gw|\s+gue|\s+aku)?\s+|reminder\s*:\s*)/i;
const TASK_PREFIX_RE = /^(?:add\s+)?(?:task|todo|to-do)\s*[:\-]\s*/i;
const IDEA_PREFIX_RE = /^(?:idea|ide)\s*[:\-]\s*/i;
const NOTE_PREFIX_RE = /^(?:note|catet|catat)\s*[:\-]\s*/i;
const PROJECT_HINT_RE = /(?:for\s+(?:my\s+)?|untuk\s+(?:proyek\s+)?|project\s*[:\-]\s*)([A-Za-z0-9_-]{2,28})(?:\s+project)?\.?$/i;
const URL_ONLY_RE = /^https?:\/\/\S+$/i;

// Conservative ambiguous-time detector: never silently invent a reminder clock time!
const RELATIVE_DAY_NO_TIME_RE =
  /\b(tomorrow|besok|lusa|next\s+week|minggu\s+depan|later|nanti|tonight|nanti\s+malam|someday|soon)\b/i;
const EXPLICIT_TIME_RE =
  /\b(\d{1,2}[:.]\d{2}|jam\s+\d{1,2}|at\s+\d{1,2}(?:\s?(?:am|pm))?|\d{1,2}\s?(?:am|pm))\b/i;

export function makeCaptureId(): string {
  const rand = Math.random().toString(36).slice(2, 8);
  return `qc-${Date.now()}-${rand}`;
}

export function detectAmbiguousDateTime(text: string, captureType: QuickCaptureType): string | null {
  if (captureType !== "reminder") return null;
  const hasRelative = RELATIVE_DAY_NO_TIME_RE.test(text);
  const hasExplicitTime = EXPLICIT_TIME_RE.test(text);
  if (hasRelative && !hasExplicitTime) {
    return "No exact time set — save as draft or add a time.";
  }
  return null;
}

export function extractExplicitScheduleIso(text: string, now = new Date()): string | null {
  const mRel = text.match(/\bin\s+(\d{1,3})\s*(min(?:ute)?s?|hours?|hrs?)\b/i);
  if (mRel) {
    const qty = Number(mRel[1]);
    const isHour = /^h/i.test(mRel[2]);
    if (qty > 0 && qty <= 240) {
      return new Date(now.getTime() + qty * (isHour ? 3_600_000 : 60_000)).toISOString();
    }
  }
  const mTime = text.match(/\b(?:at\s+|jam\s+)?(\d{1,2})(?::|\.)?(\d{2})?\s*(am|pm)?\b/i);
  if (!mTime) return null;
  const hasExplicitMarker = Boolean(mTime[2] || mTime[3] || /\b(?:at|jam)\s+\d{1,2}/i.test(mTime[0]));
  if (!hasExplicitMarker) return null;
  let hour = Number(mTime[1]);
  const minute = mTime[2] ? Number(mTime[2]) : 0;
  const ampm = (mTime[3] || "").toLowerCase();
  if (ampm === "pm" && hour < 12) hour += 12;
  if (ampm === "am" && hour === 12) hour = 0;
  if (hour < 0 || hour > 23 || minute < 0 || minute > 59) return null;
  const d = new Date(now.getTime());
  if (/\b(tomorrow|besok)\b/i.test(text)) {
    d.setDate(d.getDate() + 1);
  } else if (/\blusa\b/i.test(text)) {
    d.setDate(d.getDate() + 2);
  } else if (/\b(next\s+week|minggu\s+depan)\b/i.test(text)) {
    d.setDate(d.getDate() + 7);
  }
  d.setHours(hour, minute, 0, 0);
  if (d.getTime() <= now.getTime() && !/\b(tomorrow|besok|lusa|next\s+week|minggu\s+depan)\b/i.test(text)) {
    d.setDate(d.getDate() + 1);
  }
  return d.toISOString();
}

export function parseQuickCaptureInput(
  rawText: string,
  explicitType?: QuickCaptureType | "auto",
  explicitProject = "",
): ParsedCaptureDraft {
  const trimmed = rawText.trim();
  let captureType: QuickCaptureType =
    explicitType && explicitType !== "auto" ? explicitType : "note";
  let cleanText = trimmed;

  if (!explicitType || explicitType === "auto") {
    if (REMINDER_PREFIX_RE.test(trimmed)) {
      captureType = "reminder";
      cleanText = trimmed.replace(REMINDER_PREFIX_RE, "").trim() || trimmed;
    } else if (TASK_PREFIX_RE.test(trimmed)) {
      captureType = "task";
      cleanText = trimmed.replace(TASK_PREFIX_RE, "").trim() || trimmed;
    } else if (IDEA_PREFIX_RE.test(trimmed)) {
      captureType = "idea";
      cleanText = trimmed.replace(IDEA_PREFIX_RE, "").trim() || trimmed;
    } else if (NOTE_PREFIX_RE.test(trimmed)) {
      captureType = "note";
      cleanText = trimmed.replace(NOTE_PREFIX_RE, "").trim() || trimmed;
    } else if (URL_ONLY_RE.test(trimmed)) {
      captureType = "link";
    } else if (trimmed.includes("\n") && (trimmed.includes("{") || trimmed.includes("=>") || trimmed.includes("fn "))) {
      captureType = "snippet";
    }
  }

  let project = explicitProject.trim();
  if (!project) {
    const pm = cleanText.match(PROJECT_HINT_RE);
    if (pm?.[1]) {
      project = pm[1];
    }
  }

  const ambiguousReason = detectAmbiguousDateTime(trimmed, captureType);
  const scheduledAt =
    captureType === "reminder" && !ambiguousReason ? extractExplicitScheduleIso(trimmed) : null;

  return {
    captureType,
    cleanText,
    project,
    scheduledAt,
    ambiguousReason,
  };
}

/**
 * Map a QuickCaptureItem onto existing canonical AOI Bridge endpoints
 * (zero duplicate databases or task engines).
 */
export function buildAoiCaptureRequest(
  item: Pick<QuickCaptureItem, "id" | "captureType" | "text" | "project" | "scheduledAt">,
): { endpoint: string; body: Record<string, unknown> } {
  const tags = [
    item.captureType,
    ...(item.project ? [item.project.toLowerCase()] : []),
    "quick_capture",
  ];
  if (item.captureType === "reminder") {
    return {
      endpoint: "/api/reminders",
      body: {
        title: item.text.slice(0, 140),
        description: item.project ? `Project: ${item.project}` : "",
        scheduled_at: item.scheduledAt ?? undefined,
        source_interface: "friday_desktop",
        idempotency_key: item.id,
        category: item.project || "general",
        draft: !item.scheduledAt,
      },
    };
  }
  if (item.captureType === "task") {
    return {
      endpoint: "/api/os/crud",
      body: {
        entity: "task",
        action: "create",
        client_surface: "friday_desktop",
        data: {
          title: item.text.slice(0, 180),
          description: item.project ? `Project: ${item.project}` : "",
          tags,
          idempotency_key: item.id,
        },
      },
    };
  }
  // Note / Idea / Link / Snippet → canonical AOI notes / memory layer
  const prefix =
    item.captureType === "idea"
      ? "[Idea] "
      : item.captureType === "link"
        ? "[Link] "
        : item.captureType === "snippet"
          ? "[Snippet] "
          : "";
  return {
    endpoint: "/api/os/crud",
    body: {
      entity: "note",
      action: "create",
      client_surface: "friday_desktop",
      data: {
        title: `${prefix}${item.text.split(/\r?\n/)[0].slice(0, 80)}`,
        content: item.text,
        tags,
        project: item.project || undefined,
        idempotency_key: item.id,
      },
    },
  };
}
