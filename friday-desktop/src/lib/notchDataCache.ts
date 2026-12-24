/**
 * Shared Stale-While-Revalidate (SWR) Data Cache, Bounded Media Preview LRU,
 * and Lifecycle-Aware Background Refresh Scheduler for Friday Notch.
 *
 * Guarantees:
 * - Immediate cached reads on Notch open / tab switch (0ms flicker, no reload flash).
 * - Persistent localStorage metadata (versioned, atomic-safe, corrupt-entry tolerant, zero secrets/binaries).
 * - In-flight request deduplication across concurrent consumers.
 * - Sequence-guarded writes so stale responses never overwrite newer data or optimistic updates.
 * - Dependency-aware invalidation (`invalidate`, `invalidatePrefix`) — never global wipes.
 * - Error resilience: keeps last valid data, exponential backoff + jitter, halts retries on 401/403.
 * - Bounded in-memory LRU for both metadata entries and Shelf image/video/audio previews.
 */

export const CACHE_SCHEMA_VERSION = 1;
const STORAGE_PREFIX = `friday.notch.cache.v${CACHE_SCHEMA_VERSION}::`;
const MAX_MEM_ENTRIES = 64;
const MAX_PERSIST_BYTES = 180_000;

export interface CachePolicy {
  /** Fresh duration (ms): within this window no background refresh triggers. */
  freshMs: number;
  /** Hard stale window (ms): after this, data is marked visibly stale while still rendered as fallback. */
  maxStaleMs?: number;
  /** Persist lightweight JSON metadata to localStorage across restarts. Never set true for binaries/secrets. */
  persist?: boolean;
  /** Scope tag (e.g. location/account) for dependency-aware invalidation. */
  scope?: string;
  /** Source/provider identifier for diagnostics. */
  source?: string;
}

export interface CacheEntry<T = unknown> {
  key: string;
  version: number;
  value: T;
  fetchedAt: number;
  updatedAt: number;
  providerUpdatedAt?: number;
  expiresAt: number;
  maxStaleAt: number;
  lastAttemptAt: number;
  source: string;
  scope?: string;
  stale: boolean;
  error?: string | null;
  authError?: boolean;
  consecutiveFailures: number;
  nextRetryAt: number;
  persist: boolean;
}

export interface CacheDiagnostics {
  hits: number;
  misses: number;
  bgRefreshes: number;
  deduped: number;
  failures: number;
  staleFallbacks: number;
  persistErrors: number;
  avgLatencyMs: number;
  entryCount: number;
  previewThumbCount: number;
  previewMediaCount: number;
}

export interface FetchOptions<T> extends CachePolicy {
  /** Bypass freshness & force a network/IPC fetch (still deduplicated if identical refresh is already running). */
  force?: boolean;
  /** Optional provider timestamp extractor so UI distinguishes fetch time from underlying observation time. */
  getProviderTimestamp?: (val: T) => number | undefined;
  /** Skip persisting/caching transient invalid payloads (return false to reject caching). */
  validate?: (val: T) => boolean;
}

export const NOTCH_CACHE_POLICIES = {
  weather: { freshMs: 5 * 60_000, maxStaleMs: 60 * 60_000, persist: true, source: "aoi_weather" },
  shelfMeta: { freshMs: 30_000, maxStaleMs: 24 * 60 * 60_000, persist: true, source: "local_clipboard" },
  beamRecent: { freshMs: 60_000, maxStaleMs: 24 * 60 * 60_000, persist: true, source: "aoi_beam" },
  tasks: { freshMs: 60_000, maxStaleMs: 24 * 60 * 60_000, persist: true, source: "pocketdock" },
  calendar: { freshMs: 5 * 60_000, maxStaleMs: 24 * 60 * 60_000, persist: true, source: "aoi_calendar" },
  waterRemote: { freshMs: 2 * 60_000, maxStaleMs: 24 * 60 * 60_000, persist: false, source: "aoi_water" },
  activityLive: { freshMs: 2_500, maxStaleMs: 30_000, persist: false, source: "local_activity" },
  workspace: { freshMs: 2_500, maxStaleMs: 30_000, persist: false, source: "local_workspace" },
  quickControls: { freshMs: 10_000, maxStaleMs: 5 * 60_000, persist: false, source: "win_controls" },
  deviceMetrics: { freshMs: 2_000, maxStaleMs: 30_000, persist: false, source: "local_device" },
  mediaState: { freshMs: 900, maxStaleMs: 10_000, persist: false, source: "win_gsmtc" },
  lyrics: { freshMs: 24 * 60 * 60_000, maxStaleMs: 7 * 24 * 60 * 60_000, persist: true, source: "lyrics" },
  appIcons: { freshMs: 6 * 60 * 60_000, maxStaleMs: 7 * 24 * 60 * 60_000, persist: false, source: "win_icons" },
} as const satisfies Record<string, CachePolicy>;

function safeStorage(): Storage | null {
  try {
    return typeof localStorage !== "undefined" ? localStorage : null;
  } catch {
    return null;
  }
}

function isAuthError(err: unknown): boolean {
  const msg = String(err ?? "");
  return /\b(401|403|unauthorized|forbidden|invalid token|auth failed)\b/i.test(msg);
}

function computeBackoffMs(failures: number): number {
  const exp = Math.min(6, Math.max(0, failures - 1));
  const base = Math.min(60_000, 2_000 * 2 ** exp);
  const jitter = Math.floor(Math.random() * 600);
  return base + jitter;
}

type CacheListener = (entry: CacheEntry<unknown> | null) => void;

export class NotchDataCache {
  private mem = new Map<string, CacheEntry<unknown>>();
  private inFlight = new Map<string, { seq: number; promise: Promise<unknown> }>();
  private seqByKey = new Map<string, number>();
  private listeners = new Map<string, Set<CacheListener>>();
  private stats = {
    hits: 0,
    misses: 0,
    bgRefreshes: 0,
    deduped: 0,
    failures: 0,
    staleFallbacks: 0,
    persistErrors: 0,
    latencySumMs: 0,
    latencySamples: 0,
  };

  private nextSeq(key: string): number {
    const next = (this.seqByKey.get(key) ?? 0) + 1;
    this.seqByKey.set(key, next);
    return next;
  }

  private touchLru(key: string, entry: CacheEntry<unknown>): void {
    this.mem.delete(key);
    this.mem.set(key, entry);
    while (this.mem.size > MAX_MEM_ENTRIES) {
      const oldestKey = this.mem.keys().next().value;
      if (oldestKey === undefined) break;
      this.mem.delete(oldestKey);
    }
  }

  private notify(key: string, entry: CacheEntry<unknown> | null): void {
    const set = this.listeners.get(key);
    if (!set) return;
    for (const fn of set) {
      try {
        fn(entry);
      } catch {
        // Never allow one subscriber to break cache fan-out
      }
    }
  }

  private readPersisted<T>(key: string): CacheEntry<T> | null {
    const store = safeStorage();
    if (!store) return null;
    const rawKey = `${STORAGE_PREFIX}${key}`;
    try {
      const raw = store.getItem(rawKey);
      if (!raw) return null;
      const parsed = JSON.parse(raw) as Partial<CacheEntry<T>>;
      if (
        !parsed ||
        parsed.version !== CACHE_SCHEMA_VERSION ||
        typeof parsed.fetchedAt !== "number" ||
        !("value" in parsed)
      ) {
        store.removeItem(rawKey);
        return null;
      }
      return {
        key,
        version: CACHE_SCHEMA_VERSION,
        value: parsed.value as T,
        fetchedAt: parsed.fetchedAt,
        updatedAt: typeof parsed.updatedAt === "number" ? parsed.updatedAt : parsed.fetchedAt,
        providerUpdatedAt: typeof parsed.providerUpdatedAt === "number" ? parsed.providerUpdatedAt : undefined,
        expiresAt: typeof parsed.expiresAt === "number" ? parsed.expiresAt : parsed.fetchedAt,
        maxStaleAt: typeof parsed.maxStaleAt === "number" ? parsed.maxStaleAt : parsed.fetchedAt + 3600_000,
        lastAttemptAt: typeof parsed.lastAttemptAt === "number" ? parsed.lastAttemptAt : parsed.fetchedAt,
        source: typeof parsed.source === "string" ? parsed.source : "persisted",
        scope: typeof parsed.scope === "string" ? parsed.scope : undefined,
        stale: Date.now() > (typeof parsed.expiresAt === "number" ? parsed.expiresAt : 0),
        error: null,
        authError: false,
        consecutiveFailures: 0,
        nextRetryAt: 0,
        persist: true,
      };
    } catch {
      this.stats.persistErrors += 1;
      try {
        store.removeItem(rawKey);
      } catch {
        // ignore
      }
      return null;
    }
  }

  private writePersisted(key: string, entry: CacheEntry<unknown>): void {
    if (!entry.persist) return;
    const store = safeStorage();
    if (!store) return;
    try {
      const serialized = JSON.stringify({
        version: CACHE_SCHEMA_VERSION,
        value: entry.value,
        fetchedAt: entry.fetchedAt,
        updatedAt: entry.updatedAt,
        providerUpdatedAt: entry.providerUpdatedAt,
        expiresAt: entry.expiresAt,
        maxStaleAt: entry.maxStaleAt,
        lastAttemptAt: entry.lastAttemptAt,
        source: entry.source,
        scope: entry.scope,
      });
      if (serialized.length > MAX_PERSIST_BYTES) return;
      store.setItem(`${STORAGE_PREFIX}${key}`, serialized);
    } catch {
      this.stats.persistErrors += 1;
    }
  }

  private removePersisted(key: string): void {
    const store = safeStorage();
    if (!store) return;
    try {
      store.removeItem(`${STORAGE_PREFIX}${key}`);
    } catch {
      // ignore
    }
  }

  public getEntry<T>(key: string, now = Date.now()): CacheEntry<T> | null {
    let entry = this.mem.get(key) as CacheEntry<T> | undefined;
    if (!entry) {
      const persisted = this.readPersisted<T>(key);
      if (persisted) {
        this.touchLru(key, persisted);
        entry = persisted;
      }
    }
    if (!entry) return null;
    return {
      ...entry,
      stale: now > entry.expiresAt,
    };
  }

  public get<T>(key: string, now = Date.now()): T | null {
    const entry = this.getEntry<T>(key, now);
    if (!entry) {
      this.stats.misses += 1;
      return null;
    }
    this.stats.hits += 1;
    return entry.value;
  }

  /** Synchronously write value (for optimistic local updates or event-pushed updates). */
  public set<T>(key: string, value: T, policy: CachePolicy, now = Date.now()): CacheEntry<T> {
    this.nextSeq(key); // Invalidates older in-flight fetches so they cannot overwrite this update
    const entry: CacheEntry<T> = {
      key,
      version: CACHE_SCHEMA_VERSION,
      value,
      fetchedAt: now,
      updatedAt: now,
      expiresAt: now + policy.freshMs,
      maxStaleAt: now + (policy.maxStaleMs ?? Math.max(policy.freshMs * 6, 3600_000)),
      lastAttemptAt: now,
      source: policy.source ?? "local",
      scope: policy.scope,
      stale: false,
      error: null,
      authError: false,
      consecutiveFailures: 0,
      nextRetryAt: 0,
      persist: Boolean(policy.persist),
    };
    this.touchLru(key, entry);
    this.writePersisted(key, entry);
    this.notify(key, entry);
    return entry;
  }

  public subscribe(key: string, listener: CacheListener): () => void {
    let set = this.listeners.get(key);
    if (!set) {
      set = new Set();
      this.listeners.set(key, set);
    }
    set.add(listener);
    return () => {
      set?.delete(listener);
      if (set && set.size === 0) this.listeners.delete(key);
    };
  }

  public invalidate(key: string, options?: { removeValue?: boolean }): void {
    this.nextSeq(key);
    if (options?.removeValue) {
      this.mem.delete(key);
      this.removePersisted(key);
      this.notify(key, null);
      return;
    }
    const cur = this.mem.get(key);
    if (cur) {
      const expired = { ...cur, expiresAt: 0, stale: true, nextRetryAt: 0, authError: false };
      this.touchLru(key, expired);
      this.notify(key, expired);
    }
  }

  public invalidatePrefix(prefix: string, options?: { removeValue?: boolean }): void {
    for (const k of Array.from(this.mem.keys())) {
      if (k.startsWith(prefix)) {
        this.invalidate(k, options);
      }
    }
    const store = safeStorage();
    if (store && options?.removeValue) {
      const fullPrefix = `${STORAGE_PREFIX}${prefix}`;
      try {
        for (let i = store.length - 1; i >= 0; i--) {
          const k = store.key(i);
          if (k && k.startsWith(fullPrefix)) {
            store.removeItem(k);
          }
        }
      } catch {
        // ignore
      }
    }
  }

  public clearAllForTests(): void {
    this.mem.clear();
    this.inFlight.clear();
    this.seqByKey.clear();
    this.listeners.clear();
    this.stats = {
      hits: 0,
      misses: 0,
      bgRefreshes: 0,
      deduped: 0,
      failures: 0,
      staleFallbacks: 0,
      persistErrors: 0,
      latencySumMs: 0,
      latencySamples: 0,
    };
    const store = safeStorage();
    if (store) {
      try {
        for (let i = store.length - 1; i >= 0; i--) {
          const k = store.key(i);
          if (k && k.startsWith(STORAGE_PREFIX)) store.removeItem(k);
        }
      } catch {
        // ignore
      }
    }
  }

  /**
   * Stale-While-Revalidate fetch with deduplication, stale-overwrite guard, and offline/backoff resilience.
   */
  public async fetch<T>(
    key: string,
    fetcher: () => Promise<T>,
    opts: FetchOptions<T>,
  ): Promise<{ value: T | null; fromCache: boolean; stale: boolean; error: string | null }> {
    const now = Date.now();
    const existing = this.getEntry<T>(key, now);

    // 1. Fresh cache hit -> zero network/IPC call
    if (existing && !opts.force && !existing.stale) {
      this.stats.hits += 1;
      return { value: existing.value, fromCache: true, stale: false, error: null };
    }

    // 2. Backoff or permanent auth error guard (unless user explicitly forces refresh)
    if (existing && !opts.force) {
      if (existing.authError) {
        this.stats.staleFallbacks += 1;
        return { value: existing.value, fromCache: true, stale: true, error: existing.error ?? "auth_required" };
      }
      if (existing.nextRetryAt > now) {
        this.stats.staleFallbacks += 1;
        return { value: existing.value, fromCache: true, stale: true, error: existing.error ?? null };
      }
    }

    // 3. Deduplicate identical in-flight request
    const active = this.inFlight.get(key);
    if (active) {
      this.stats.deduped += 1;
      if (existing && !opts.force) {
        return { value: existing.value, fromCache: true, stale: existing.stale, error: null };
      }
      try {
        const val = (await active.promise) as T;
        return { value: val, fromCache: false, stale: false, error: null };
      } catch (err) {
        return { value: existing?.value ?? null, fromCache: Boolean(existing), stale: Boolean(existing), error: String(err) };
      }
    }

    if (existing) {
      this.stats.hits += 1;
      this.stats.bgRefreshes += 1;
    } else {
      this.stats.misses += 1;
    }

    const seq = this.nextSeq(key);
    const t0 = performance.now();
    const promise = fetcher()
      .then((val) => {
        const elapsed = performance.now() - t0;
        this.stats.latencySumMs += elapsed;
        this.stats.latencySamples += 1;

        if (opts.validate && !opts.validate(val)) {
          throw new Error("invalid_cache_payload");
        }
        // Sequence guard: drop response if invalidated or superseded by newer write/optimistic update
        if ((this.seqByKey.get(key) ?? 0) !== seq) {
          return val;
        }
        const doneAt = Date.now();
        const entry: CacheEntry<T> = {
          key,
          version: CACHE_SCHEMA_VERSION,
          value: val,
          fetchedAt: doneAt,
          updatedAt: doneAt,
          providerUpdatedAt: opts.getProviderTimestamp ? opts.getProviderTimestamp(val) : undefined,
          expiresAt: doneAt + opts.freshMs,
          maxStaleAt: doneAt + (opts.maxStaleMs ?? Math.max(opts.freshMs * 6, 3600_000)),
          lastAttemptAt: doneAt,
          source: opts.source ?? "network",
          scope: opts.scope,
          stale: false,
          error: null,
          authError: false,
          consecutiveFailures: 0,
          nextRetryAt: 0,
          persist: Boolean(opts.persist),
        };
        this.touchLru(key, entry);
        this.writePersisted(key, entry);
        this.notify(key, entry);
        return val;
      })
      .catch((err) => {
        this.stats.failures += 1;
        const msg = String(err ?? "fetch_failed");
        const auth = isAuthError(err);
        if ((this.seqByKey.get(key) ?? 0) === seq) {
          const cur = this.mem.get(key) as CacheEntry<T> | undefined;
          if (cur) {
            const fails = cur.consecutiveFailures + 1;
            const updated: CacheEntry<T> = {
              ...cur,
              lastAttemptAt: Date.now(),
              stale: true,
              error: msg,
              authError: auth,
              consecutiveFailures: fails,
              nextRetryAt: auth ? Number.MAX_SAFE_INTEGER : Date.now() + computeBackoffMs(fails),
            };
            this.touchLru(key, updated);
            this.notify(key, updated);
          }
        }
        throw err;
      })
      .finally(() => {
        if (this.inFlight.get(key)?.seq === seq) {
          this.inFlight.delete(key);
        }
      });

    this.inFlight.set(key, { seq, promise });

    // 4. Stale-while-revalidate: return stale immediately when available without blocking UI
    if (existing && !opts.force) {
      promise.catch(() => {});
      return { value: existing.value, fromCache: true, stale: true, error: null };
    }

    try {
      const value = await promise;
      return { value, fromCache: false, stale: false, error: null };
    } catch (err) {
      if (existing) {
        this.stats.staleFallbacks += 1;
        return { value: existing.value, fromCache: true, stale: true, error: String(err) };
      }
      return { value: null, fromCache: false, stale: false, error: String(err) };
    }
  }

  public getDiagnostics(): CacheDiagnostics {
    const avg =
      this.stats.latencySamples > 0
        ? Math.round((this.stats.latencySumMs / this.stats.latencySamples) * 10) / 10
        : 0;
    return {
      hits: this.stats.hits,
      misses: this.stats.misses,
      bgRefreshes: this.stats.bgRefreshes,
      deduped: this.stats.deduped,
      failures: this.stats.failures,
      staleFallbacks: this.stats.staleFallbacks,
      persistErrors: this.stats.persistErrors,
      avgLatencyMs: avg,
      entryCount: this.mem.size,
      previewThumbCount: shelfPreviewCache.thumbCount(),
      previewMediaCount: shelfPreviewCache.mediaCount(),
    };
  }
}

// ── Bounded Binary/Media LRU Cache for Shelf (NEVER persisted to localStorage) ─

export interface CachedThumbPreview {
  sizeBytes: number;
  dataUrl: string | null;
}

export interface CachedMediaPreview {
  ok: boolean;
  kind: "image" | "video" | "audio" | "text" | "other";
  mimeType: string;
  sizeBytes: number;
  dataUrl: string | null;
  textSnippet: string | null;
  tooLarge: boolean;
  error: string | null;
}

class BoundedShelfPreviewCache {
  private thumbs = new Map<string, CachedThumbPreview>();
  private media = new Map<string, CachedMediaPreview>();
  private thumbInFlight = new Map<string, Promise<CachedThumbPreview | null>>();
  private mediaInFlight = new Map<string, Promise<CachedMediaPreview>>();
  private readonly maxThumbs = 24;
  private readonly maxMedia = 8;

  public getThumb(path: string): CachedThumbPreview | undefined {
    const hit = this.thumbs.get(path);
    if (hit !== undefined) {
      this.thumbs.delete(path);
      this.thumbs.set(path, hit);
    }
    return hit;
  }

  public getAllThumbsSnapshot(): Record<string, CachedThumbPreview> {
    const out: Record<string, CachedThumbPreview> = {};
    for (const [k, v] of this.thumbs.entries()) out[k] = v;
    return out;
  }

  public loadThumb(
    path: string,
    loader: () => Promise<CachedThumbPreview | null>,
  ): Promise<CachedThumbPreview | null> {
    const cached = this.getThumb(path);
    if (cached !== undefined) return Promise.resolve(cached);
    const active = this.thumbInFlight.get(path);
    if (active) return active;
    const p = loader()
      .then((res) => {
        const entry: CachedThumbPreview = res ?? { sizeBytes: 0, dataUrl: null };
        this.thumbs.delete(path);
        this.thumbs.set(path, entry);
        while (this.thumbs.size > this.maxThumbs) {
          const oldest = this.thumbs.keys().next().value;
          if (oldest === undefined) break;
          this.thumbs.delete(oldest);
        }
        return entry;
      })
      .finally(() => {
        this.thumbInFlight.delete(path);
      });
    this.thumbInFlight.set(path, p);
    return p;
  }

  public getMedia(path: string): CachedMediaPreview | undefined {
    const hit = this.media.get(path);
    if (hit !== undefined) {
      this.media.delete(path);
      this.media.set(path, hit);
    }
    return hit;
  }

  public loadMedia(
    path: string,
    loader: () => Promise<CachedMediaPreview>,
  ): Promise<CachedMediaPreview> {
    const cached = this.getMedia(path);
    if (cached !== undefined) return Promise.resolve(cached);
    const active = this.mediaInFlight.get(path);
    if (active) return active;
    const p = loader()
      .then((res) => {
        // Cache successful previews (never cache transient errors)
        if (res.ok && !res.error) {
          this.media.delete(path);
          this.media.set(path, res);
          while (this.media.size > this.maxMedia) {
            const oldest = this.media.keys().next().value;
            if (oldest === undefined) break;
            this.media.delete(oldest);
          }
        }
        return res;
      })
      .finally(() => {
        this.mediaInFlight.delete(path);
      });
    this.mediaInFlight.set(path, p);
    return p;
  }

  public evict(path: string): void {
    this.thumbs.delete(path);
    this.media.delete(path);
  }

  public clear(): void {
    this.thumbs.clear();
    this.media.clear();
    this.thumbInFlight.clear();
    this.mediaInFlight.clear();
  }

  public thumbCount(): number {
    return this.thumbs.size;
  }

  public mediaCount(): number {
    return this.media.size;
  }
}

export const notchDataCache = new NotchDataCache();
export const shelfPreviewCache = new BoundedShelfPreviewCache();

/** Defer background work until after Notch pull-out / paint settles so expand animations stay silky. */
export function runAfterSettle(fn: () => void, delayMs = 300): () => void {
  const timer = globalThis.setTimeout(() => {
    const ric = (globalThis as { requestIdleCallback?: (cb: () => void, opts?: { timeout: number }) => number })
      .requestIdleCallback;
    if (typeof ric === "function") {
      ric(fn, { timeout: 600 });
    } else {
      fn();
    }
  }, delayMs);
  return () => globalThis.clearTimeout(timer);
}
