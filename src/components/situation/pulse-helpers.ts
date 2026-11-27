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

export function extractCommuteWindow(
  profile: Record<string, unknown> | null,
): string {
  const user = asRecord(profile?.user);
  const career = asRecord(user?.career);
  const schedule =
    typeof career?.schedule === "string" && career.schedule.trim().length > 0
      ? career.schedule.trim()
      : null;
  const workplace =
    typeof career?.workplace === "string" && career.workplace.trim().length > 0
      ? career.workplace.trim()
      : null;

  if (
    schedule &&
    workplace &&
    !schedule.toLowerCase().includes(workplace.toLowerCase())
  ) {
    return `${schedule} · ${workplace}`;
  }
  if (schedule) {
    return schedule;
  }
  if (workplace) {
    return `Pekayon ↔ ${workplace}`;
  }
  return "Pekayon ↔ Cikarang window";
}
