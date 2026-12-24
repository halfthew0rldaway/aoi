import { afterEach, describe, expect, it, vi } from "vitest";
import { NotchDataCache, shelfPreviewCache } from "../lib/notchDataCache";

describe("NotchDataCache", () => {
  const cache = new NotchDataCache();

  afterEach(() => {
    cache.clearAllForTests();
    shelfPreviewCache.clear();
    vi.restoreAllMocks();
  });

  it("returns fresh cached data immediately without refetching", async () => {
    const fetcher = vi.fn().mockResolvedValue({ temp: 29 });
    const first = await cache.fetch("weather:bekasi", fetcher, { freshMs: 60_000, persist: false });
    const second = await cache.fetch("weather:bekasi", fetcher, { freshMs: 60_000, persist: false });
    expect(first.value).toEqual({ temp: 29 });
    expect(second).toMatchObject({ value: { temp: 29 }, fromCache: true, stale: false });
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(cache.getDiagnostics().hits).toBeGreaterThanOrEqual(1);
  });

  it("deduplicates concurrent in-flight requests", async () => {
    let resolveFn!: (v: string) => void;
    const fetcher = vi.fn().mockImplementation(
      () => new Promise<string>((r) => { resolveFn = r; }),
    );
    const p1 = cache.fetch("tasks:all", fetcher, { freshMs: 60_000 });
    const p2 = cache.fetch("tasks:all", fetcher, { freshMs: 60_000 });
    resolveFn("ok-list");
    const [r1, r2] = await Promise.all([p1, p2]);
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(r1.value).toBe("ok-list");
    expect(r2.value).toBe("ok-list");
    expect(cache.getDiagnostics().deduped).toBe(1);
  });

  it("serves stale data immediately while refreshing in background", async () => {
    cache.set("weather:jakarta", { temp: 28 }, { freshMs: -10, persist: false });
    let resolveBg!: (v: { temp: number }) => void;
    const fetcher = vi.fn().mockImplementation(
      () => new Promise<{ temp: number }>((r) => { resolveBg = r; }),
    );
    const immediate = await cache.fetch("weather:jakarta", fetcher, { freshMs: 60_000 });
    expect(immediate).toMatchObject({ value: { temp: 28 }, fromCache: true, stale: true });
    resolveBg({ temp: 31 });
    await Promise.resolve();
    await Promise.resolve();
    expect(cache.get<{ temp: number }>("weather:jakarta")).toEqual({ temp: 31 });
  });

  it("prevents stale response from overwriting newer optimistic set()", async () => {
    let resolveSlow!: (v: string[]) => void;
    const slow = cache.fetch(
      "tasks:pd",
      () => new Promise<string[]>((r) => { resolveSlow = r; }),
      { freshMs: 60_000 },
    );
    cache.set("tasks:pd", ["new-task"], { freshMs: 60_000 });
    resolveSlow(["stale-task"]);
    await slow;
    expect(cache.get<string[]>("tasks:pd")).toEqual(["new-task"]);
  });

  it("retains last valid value on error and respects auth error stop-retry", async () => {
    cache.set("calendar:main", ["standup"], { freshMs: -10 });
    const failing = vi.fn().mockRejectedValue(new Error("401 Unauthorized"));
    const first = await cache.fetch("calendar:main", failing, { freshMs: 60_000 });
    expect(first).toMatchObject({ value: ["standup"], fromCache: true, stale: true });
    // Flush rejection
    await new Promise((r) => setTimeout(r, 10));
    const afterAuth = await cache.fetch("calendar:main", failing, { freshMs: 60_000 });
    expect(afterAuth.value).toEqual(["standup"]);
    expect(failing).toHaveBeenCalledTimes(1);
  });

  it("invalidates by prefix without clearing unrelated cache keys", () => {
    cache.set("weather:bekasi", { t: 29 }, { freshMs: 60_000 });
    cache.set("tasks:all", ["a"], { freshMs: 60_000 });
    cache.invalidatePrefix("weather:");
    expect(cache.getEntry("weather:bekasi")?.stale).toBe(true);
    expect(cache.getEntry("tasks:all")?.stale).toBe(false);
  });

  it("persists cache across instances and drops corrupted entries cleanly", () => {
    const store = new Map<string, string>();
    vi.stubGlobal("localStorage", {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => { store.set(k, v); },
      removeItem: (k: string) => { store.delete(k); },
      key: (i: number) => Array.from(store.keys())[i] ?? null,
      get length() { return store.size; },
    });
    cache.set("weather:depok", { t: 27 }, { freshMs: 60_000, persist: true });
    const cold = new NotchDataCache();
    expect(cold.get<{ t: number }>("weather:depok")).toEqual({ t: 27 });

    store.set("friday.notch.cache.v1::bad", "{not-json");
    expect(cold.get("bad")).toBeNull();
    expect(store.has("friday.notch.cache.v1::bad")).toBe(false);
  });

  it("caches and deduplicates Shelf media previews in bounded LRU", async () => {
    const loader = vi.fn().mockResolvedValue({ sizeBytes: 1234, dataUrl: "data:image/png;base64,abc" });
    const [a, b] = await Promise.all([
      shelfPreviewCache.loadThumb("C:\\img.png", loader),
      shelfPreviewCache.loadThumb("C:\\img.png", loader),
    ]);
    expect(loader).toHaveBeenCalledTimes(1);
    expect(a?.dataUrl).toBe("data:image/png;base64,abc");
    expect(b?.sizeBytes).toBe(1234);
    expect(shelfPreviewCache.getThumb("C:\\img.png")?.dataUrl).toBe("data:image/png;base64,abc");
  });
});
