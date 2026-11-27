import { humanizeSlug, stripEmojis } from "@/lib/humanize";

export function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

export function extractArray(
  obj: Record<string, unknown> | null,
  keys: string[],
): unknown[] {
  if (!obj) {
    return [];
  }
  for (const key of keys) {
    if (Array.isArray(obj[key])) {
      return obj[key] as unknown[];
    }
  }
  return [];
}

export function countCacheItems(
  cache: Record<string, unknown> | null,
  keys: string[],
): number | null {
  if (!cache) {
    return null;
  }
  return extractArray(cache, keys).length;
}

export interface ProfileSummary {
  scheduleWindow: string;
  workplaceLabel: string;
  workHoursLabel: string | null;
  triggers: string[];
}

export function extractProfileSummary(
  profile: Record<string, unknown> | null,
): ProfileSummary {
  const user = asRecord(profile?.user);
  const career = asRecord(user?.career);
  const rawSchedule = career?.schedule;
  const rawWorkplace = career?.workplace;
  const rawTriggers = user?.automation_triggers;

  let scheduleWindow = "Pekayon ↔ Cikarang";
  let workHoursLabel: string | null = null;

  if (typeof rawSchedule === "string" && rawSchedule.trim().length > 0) {
    scheduleWindow = stripEmojis(rawSchedule.trim());
  } else {
    const schedObj = asRecord(rawSchedule);
    const hours = asRecord(schedObj?.work_hours);
    const depart = asRecord(schedObj?.departure_window);
    const start = typeof hours?.start === "string" ? hours.start : null;
    const end = typeof hours?.end === "string" ? hours.end : null;
    const depTypical =
      typeof depart?.typical === "string" ? depart.typical : null;
    const depLatest = typeof depart?.latest === "string" ? depart.latest : null;

    if (start && end) {
      workHoursLabel = `${start}–${end}`;
    }
    if (depTypical && depLatest) {
      scheduleWindow = `Depart ${depTypical}–${depLatest}`;
    } else if (start && end) {
      scheduleWindow = `${start}–${end}`;
    }
  }

  let workplaceLabel = "Cikarang";
  if (typeof rawWorkplace === "string" && rawWorkplace.trim().length > 0) {
    workplaceLabel = stripEmojis(rawWorkplace.trim());
  } else {
    const wpObj = asRecord(rawWorkplace);
    const city = typeof wpObj?.city === "string" ? wpObj.city.trim() : null;
    const province =
      typeof wpObj?.province === "string" ? wpObj.province.trim() : null;
    if (city && province) {
      workplaceLabel = `${city}, ${province}`;
    } else if (city) {
      workplaceLabel = city;
    }
  }

  const triggers: string[] = [];
  if (Array.isArray(rawTriggers)) {
    for (const item of rawTriggers) {
      const clean = humanizeSlug(String(item));
      if (clean) triggers.push(clean);
    }
  } else {
    const trigObj = asRecord(rawTriggers);
    if (trigObj) {
      const traffic = asRecord(trigObj.traffic_notification);
      if (traffic?.route && typeof traffic.route === "string") {
        const cleanRoute = stripEmojis(traffic.route).replace("->", "↔");
        if (typeof rawSchedule !== "string") {
          scheduleWindow = cleanRoute;
        }
      }
      for (const [key, val] of Object.entries(trigObj)) {
        const entry = asRecord(val);
        if (entry && entry.enabled === false) continue;
        const label = humanizeSlug(key);
        if (entry && typeof entry.time === "string") {
          triggers.push(`${label} · ${entry.time}`);
        } else if (label) {
          triggers.push(label);
        }
      }
    }
  }

  return {
    scheduleWindow,
    workplaceLabel,
    workHoursLabel,
    triggers,
  };
}

export function extractCommuteWindow(
  profile: Record<string, unknown> | null,
): string {
  const summary = extractProfileSummary(profile);
  if (summary.workHoursLabel) {
    return `${summary.scheduleWindow} · ${summary.workHoursLabel}`;
  }
  return summary.scheduleWindow;
}
