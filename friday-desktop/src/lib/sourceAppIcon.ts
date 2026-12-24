import { desktopBridge } from "./bridge";

const resolvedIconCache = new Map<string, string>();
const inFlightLookups = new Map<string, Promise<string | null>>();

function normalizeKey(raw: string): string {
  return raw
    .trim()
    .toLowerCase()
    .replace(/\.exe$/i, "")
    .replace(/[^a-z0-9]/g, "");
}

/**
 * Best-effort lookup of native Windows app logos (via `get_activity_app_icon`)
 * for notification senders such as GSMTC `sourceApp` / AUMID strings.
 * Resolves only positive hits into the cache so apps that appear later can still match.
 */
export async function resolveSourceAppIcons(
  rawSources: string[],
): Promise<Record<string, string>> {
  const result: Record<string, string> = {};
  const needed: string[] = [];
  const seen = new Set<string>();

  for (const raw of rawSources) {
    const key = raw.trim().toLowerCase();
    if (!key || seen.has(key)) continue;
    seen.add(key);
    const cached = resolvedIconCache.get(key);
    if (cached) {
      result[key] = cached;
    } else {
      needed.push(key);
    }
  }

  if (needed.length === 0) return result;

  const [live, ws] = await Promise.all([
    desktopBridge.getActivityLiveStatus().catch(() => null),
    desktopBridge.getWorkspaceSnapshot().catch(() => null),
  ]);

  const candidates: Array<{ appId: string; cleanId: string; cleanName: string }> = [];
  const pushCandidate = (appId: string, displayName: string) => {
    if (!appId) return;
    candidates.push({
      appId,
      cleanId: normalizeKey(appId),
      cleanName: normalizeKey(displayName),
    });
  };

  for (const a of live?.topApps ?? []) pushCandidate(a.appId, a.displayName);
  if (ws?.focusedWindow) pushCandidate(ws.focusedWindow.appId, ws.focusedWindow.displayName);
  for (const w of ws?.visibleOtherMonitors ?? []) pushCandidate(w.appId, w.displayName);

  await Promise.all(
    needed.map(async (rawKey) => {
      const cleanKey = normalizeKey(rawKey);
      if (cleanKey.length < 3) return;
      const match = candidates.find(
        (c) =>
          (c.cleanName.length >= 3 &&
            (c.cleanName.includes(cleanKey) || cleanKey.includes(c.cleanName))) ||
          (c.cleanId.length >= 3 &&
            (c.cleanId.includes(cleanKey) || cleanKey.includes(c.cleanId))),
      );
      if (!match) return;

      let req = inFlightLookups.get(match.appId);
      if (!req) {
        req = desktopBridge
          .getActivityAppIcon(match.appId)
          .catch(() => null)
          .finally(() => {
            inFlightLookups.delete(match.appId);
          });
        inFlightLookups.set(match.appId, req);
      }

      const url = await req;
      if (url) {
        resolvedIconCache.set(rawKey, url);
        result[rawKey] = url;
      }
    }),
  );

  return result;
}
