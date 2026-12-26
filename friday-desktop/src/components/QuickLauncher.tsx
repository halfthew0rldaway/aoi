import * as React from "react";
import {
  AppWindow,
  Clock,
  CornerDownLeft,
  Layers,
  Pin,
  Search,
  Sparkles,
  X,
} from "lucide-react";
import {
  buildLauncherViewModel,
  formatCompactUsage,
  LAUNCHER_CATEGORY_META,
  searchLauncherApps,
  type LauncherCategory,
  type RankedLauncherApp,
  type ResolvedWorkflowShortcut,
  type RunningWindowLite,
} from "../lib/appsRanking";
import { desktopBridge } from "../lib/bridge";
import { soundManager } from "../lib/sfx";
import type {
  AppRegistryEntry,
  DesktopSettings,
  FridayExpression,
  LauncherIntelligenceSnapshot,
} from "../types";

// ── Module-level warm caches for instant 0ms open & zero repeated icon IPC ───
let cachedRegistry: AppRegistryEntry[] = [];
let cachedIntel: LauncherIntelligenceSnapshot | null = null;
let cachedPinnedIds: string[] = [];
let cachedWindows: RunningWindowLite[] = [];
let lastRegistryFetchMs = 0;
const REGISTRY_REFRESH_TTL_MS = 60_000;

const MAX_ICON_CACHE = 180;
const iconDataCache = new Map<string, string | null>();
const iconInFlight = new Set<string>();

function setIconCached(appId: string, uri: string | null): void {
  if (iconDataCache.has(appId)) iconDataCache.delete(appId);
  iconDataCache.set(appId, uri);
  while (iconDataCache.size > MAX_ICON_CACHE) {
    const oldest = iconDataCache.keys().next().value;
    if (oldest === undefined) break;
    iconDataCache.delete(oldest);
  }
}

export interface QuickLauncherProps {
  settings: DesktopSettings;
  onExpressionChange: (expr: FridayExpression) => void;
  onOpenChat: () => void;
  onRequestCollapse?: () => void;
}

type LauncherViewMode = "home" | "all";
type CategoryFilter = "all" | LauncherCategory;

const ALL_APPS_PAGE_SIZE = 48;

export function QuickLauncher({
  settings,
  onExpressionChange,
  onOpenChat,
  onRequestCollapse,
}: QuickLauncherProps) {
  const [query, setQuery] = React.useState("");
  const [viewMode, setViewMode] = React.useState<LauncherViewMode>("home");
  const [categoryFilter, setCategoryFilter] = React.useState<CategoryFilter>("all");
  const [allLimit, setAllLimit] = React.useState(ALL_APPS_PAGE_SIZE);

  // Instant 0ms hydration from warm module caches
  const [registry, setRegistry] = React.useState<AppRegistryEntry[]>(() => cachedRegistry);
  const [intel, setIntel] = React.useState<LauncherIntelligenceSnapshot | null>(() => cachedIntel);
  const [pinnedIds, setPinnedIds] = React.useState<string[]>(() => cachedPinnedIds);
  const [runningWindows, setRunningWindows] = React.useState<RunningWindowLite[]>(() => cachedWindows);

  const [selectedIdx, setSelectedIdx] = React.useState(0);
  const [statusFeedback, setStatusFeedback] = React.useState<{
    text: string;
    isError: boolean;
  } | null>(null);
  const [launchingId, setLaunchingId] = React.useState<string | null>(null);
  const [launchingWorkflowId, setLaunchingWorkflowId] = React.useState<string | null>(null);
  const [iconTick, setIconTick] = React.useState(0);

  const inputRef = React.useRef<HTMLInputElement>(null);
  const statusTimerRef = React.useRef<number | null>(null);
  const inFlightLaunchRef = React.useRef<string | null>(null);

  // Anti-jump stability: defer ranking refresh while user is hovering a tile
  const hoveringGridRef = React.useRef(false);
  const pendingIntelRef = React.useRef<LauncherIntelligenceSnapshot | null>(null);

  const commitPendingIntel = React.useCallback(() => {
    if (pendingIntelRef.current && !hoveringGridRef.current) {
      const next = pendingIntelRef.current;
      pendingIntelRef.current = null;
      cachedIntel = next;
      setIntel(next);
    }
  }, []);

  const showStatus = React.useCallback((text: string, isError = false, autoClearMs = 1800) => {
    setStatusFeedback({ text, isError });
    if (statusTimerRef.current !== null) window.clearTimeout(statusTimerRef.current);
    statusTimerRef.current = window.setTimeout(() => {
      setStatusFeedback(null);
      statusTimerRef.current = null;
    }, autoClearMs);
  }, []);

  React.useEffect(() => {
    return () => {
      if (statusTimerRef.current !== null) window.clearTimeout(statusTimerRef.current);
    };
  }, []);

  // Parallel non-blocking hydration on mount (opens immediately from cache, updates cleanly)
  React.useEffect(() => {
    let alive = true;
    inputRef.current?.focus();

    const now = Date.now();
    const needsRegistry = cachedRegistry.length === 0 || now - lastRegistryFetchMs > REGISTRY_REFRESH_TTL_MS;

    const loadRegistry = needsRegistry
      ? desktopBridge
          .localListApps()
          .then((list) => {
            if (!alive || !Array.isArray(list)) return;
            cachedRegistry = list;
            lastRegistryFetchMs = Date.now();
            setRegistry(list);
          })
          .catch(() => {})
      : Promise.resolve();

    const loadPinned = desktopBridge
      .localListPinnedApps()
      .then((pins) => {
        if (!alive || !Array.isArray(pins)) return;
        cachedPinnedIds = pins;
        setPinnedIds(pins);
      })
      .catch(() => {});

    const loadWindows = desktopBridge
      .localListWindows()
      .then((wins) => {
        if (!alive || !Array.isArray(wins)) return;
        const lite: RunningWindowLite[] = wins.map((w) => ({
          hwnd: w.hwnd,
          exeName: w.exeName,
          exePath: w.exePath,
          title: w.title,
        }));
        cachedWindows = lite;
        setRunningWindows(lite);
      })
      .catch(() => {});

    const loadIntel = desktopBridge
      .getLauncherIntelligence()
      .then((snap) => {
        if (!alive || !snap) return;
        if (hoveringGridRef.current) {
          pendingIntelRef.current = snap;
        } else {
          cachedIntel = snap;
          setIntel(snap);
        }
      })
      .catch(() => {});

    void Promise.all([loadRegistry, loadPinned, loadWindows, loadIntel]);
    return () => {
      alive = false;
    };
  }, []);

  const viewModel = React.useMemo(
    () =>
      buildLauncherViewModel({
        entries: registry,
        intelligence: intel,
        pinnedIds,
        runningWindows,
        maxFrequent: 10,
        maxRecent: 4,
      }),
    [registry, intel, pinnedIds, runningWindows],
  );

  const isSearching = query.trim().length > 0;

  const searchResults = React.useMemo(() => {
    if (!isSearching) return [];
    return searchLauncherApps(viewModel.all, query, 24);
  }, [isSearching, viewModel.all, query]);

  const filteredAllApps = React.useMemo(() => {
    if (categoryFilter === "all") return viewModel.all;
    return viewModel.all.filter((a) => a.category === categoryFilter);
  }, [viewModel.all, categoryFilter]);

  const visibleAllApps = React.useMemo(
    () => filteredAllApps.slice(0, allLimit),
    [filteredAllApps, allLimit],
  );

  // Ordered keyboard-navigable list for the active view
  const activeInteractiveList: RankedLauncherApp[] = React.useMemo(() => {
    if (isSearching) return searchResults;
    if (viewMode === "all") return visibleAllApps;
    return [...viewModel.frequent, ...viewModel.recent];
  }, [isSearching, searchResults, viewMode, visibleAllApps, viewModel.frequent, viewModel.recent]);

  React.useEffect(() => {
    setSelectedIdx(0);
  }, [query, viewMode, categoryFilter]);

  // Lazy icon hydration strictly for currently visible tiles (bounded, deduped, never storms IPC)
  const visibleIconIds = React.useMemo(() => {
    const ids: string[] = [];
    const seen = new Set<string>();
    const add = (id: string) => {
      if (!seen.has(id)) {
        seen.add(id);
        ids.push(id);
      }
    };
    if (isSearching) {
      for (const a of searchResults.slice(0, 18)) add(a.entry.id);
    } else if (viewMode === "all") {
      for (const a of visibleAllApps.slice(0, allLimit)) add(a.entry.id);
    } else {
      for (const a of viewModel.frequent) add(a.entry.id);
      for (const a of viewModel.recent) add(a.entry.id);
      const topWf = viewModel.workflows[0];
      if (topWf) {
        add(topWf.apps[0].entry.id);
        add(topWf.apps[1].entry.id);
      }
    }
    return ids;
  }, [isSearching, searchResults, viewMode, visibleAllApps, allLimit, viewModel]);

  React.useEffect(() => {
    let alive = true;
    const missing = visibleIconIds.filter((id) => !iconDataCache.has(id) && !iconInFlight.has(id));
    if (missing.length === 0) return;

    // Fetch in small bounded batches to keep UI silky at 60fps
    const batch = missing.slice(0, 16);
    for (const id of batch) iconInFlight.add(id);

    void Promise.all(
      batch.map((id) =>
        desktopBridge
          .localGetAppIcon(id)
          .then((uri) => {
            setIconCached(id, uri ?? null);
          })
          .catch(() => {
            setIconCached(id, null);
          })
          .finally(() => {
            iconInFlight.delete(id);
          }),
      ),
    ).then(() => {
      if (alive) setIconTick((t) => t + 1);
    });

    return () => {
      alive = false;
    };
  }, [visibleIconIds, iconTick]);

  const launchApp = React.useCallback(
    async (app: RankedLauncherApp) => {
      if (inFlightLaunchRef.current === app.entry.id) return;
      inFlightLaunchRef.current = app.entry.id;
      setLaunchingId(app.entry.id);
      soundManager.playEvent("ui.click", settings);

      try {
        const res = await desktopBridge.localLaunchAppById(app.entry.id);
        if (res.ok) {
          onExpressionChange("happy");
          const verb = res.status === "focused" || res.status === "restored" ? "Focused" : "Opened";
          showStatus(`${verb} ${app.cleanName} · ${res.totalMs}ms`, false, 1200);
          // Optimistically bump cached launch timestamp so ranking stays fresh on reopen
          const nowSec = Math.floor(Date.now() / 1000);
          cachedRegistry = cachedRegistry.map((e) =>
            e.id === app.entry.id
              ? { ...e, launchCount: (e.launchCount ?? 0) + 1, lastLaunchedSec: nowSec }
              : e,
          );
          setQuery("");
          window.setTimeout(() => {
            onRequestCollapse?.();
          }, 360);
        } else {
          onExpressionChange("curious");
          showStatus(res.message || `Could not open ${app.cleanName}`, true, 3200);
        }
      } catch (err) {
        onExpressionChange("curious");
        showStatus(String(err), true, 3200);
      } finally {
        inFlightLaunchRef.current = null;
        setLaunchingId(null);
      }
    },
    [settings, onExpressionChange, onRequestCollapse, showStatus],
  );

  const togglePin = React.useCallback(
    async (e: React.MouseEvent, app: RankedLauncherApp) => {
      e.stopPropagation();
      e.preventDefault();
      soundManager.playEvent("ui.click", settings);
      try {
        const nextPins = await desktopBridge.localTogglePinApp(app.entry.id);
        cachedPinnedIds = nextPins;
        setPinnedIds(nextPins);
        const nowPinned = nextPins.includes(app.entry.id);
        showStatus(nowPinned ? `Pinned ${app.cleanName}` : `Unpinned ${app.cleanName}`, false, 1400);
      } catch (err) {
        showStatus(String(err), true, 2400);
      }
    },
    [settings, showStatus],
  );

  const launchWorkflowPair = React.useCallback(
    async (wf: ResolvedWorkflowShortcut) => {
      if (launchingWorkflowId) return;
      setLaunchingWorkflowId(wf.workflowId);
      soundManager.playEvent("ui.click", settings);
      try {
        const [a, b] = wf.apps;
        const r1 = await desktopBridge.localLaunchAppById(a.entry.id);
        const r2 = await desktopBridge.localLaunchAppById(b.entry.id);
        if (r1.ok && r2.ok) {
          onExpressionChange("happy");
          showStatus(`Opened ${a.cleanName} + ${b.cleanName}`, false, 1400);
          window.setTimeout(() => onRequestCollapse?.(), 420);
        } else {
          const failed = !r1.ok ? r1.message : r2.message;
          showStatus(failed || "One app could not be opened", true, 3000);
        }
      } catch (err) {
        showStatus(String(err), true, 3000);
      } finally {
        setLaunchingWorkflowId(null);
      }
    },
    [launchingWorkflowId, settings, onExpressionChange, onRequestCollapse, showStatus],
  );

  const dismissWorkflow = React.useCallback(
    async (e: React.MouseEvent, wf: ResolvedWorkflowShortcut) => {
      e.stopPropagation();
      soundManager.playEvent("ui.click", settings);
      // Optimistically remove immediately & persist rejection in Rust activity store
      setIntel((prev) => {
        if (!prev) return prev;
        const next: LauncherIntelligenceSnapshot = {
          ...prev,
          workflows: prev.workflows.filter((w) => w.workflowId !== wf.workflowId),
        };
        cachedIntel = next;
        return next;
      });
      try {
        await desktopBridge.updateActivityWorkflow(wf.workflowId, "rejected");
      } catch {
        // Already hidden locally
      }
    },
    [settings],
  );

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    const count = activeInteractiveList.length;
    const cols = isSearching ? 3 : 5;

    if (e.key === "ArrowRight") {
      if (count > 0) {
        e.preventDefault();
        setSelectedIdx((i) => (i + 1) % count);
      }
    } else if (e.key === "ArrowLeft") {
      if (count > 0) {
        e.preventDefault();
        setSelectedIdx((i) => (i - 1 + count) % count);
      }
    } else if (e.key === "ArrowDown") {
      if (count > 0) {
        e.preventDefault();
        setSelectedIdx((i) => (i + cols < count ? i + cols : i % cols));
      }
    } else if (e.key === "ArrowUp") {
      if (count > 0) {
        e.preventDefault();
        setSelectedIdx((i) => (i - cols >= 0 ? i - cols : Math.min(count - 1, i)));
      }
    } else if (e.key === "Enter") {
      e.preventDefault();
      const target = activeInteractiveList[selectedIdx];
      if (target) {
        void launchApp(target);
      } else if (query.trim()) {
        onOpenChat();
      }
    } else if (e.key === "Escape") {
      e.preventDefault();
      if (query) {
        setQuery("");
      } else if (viewMode === "all") {
        setViewMode("home");
      } else {
        inputRef.current?.blur();
        onRequestCollapse?.();
      }
    } else if (e.key === "Tab") {
      e.preventDefault();
      onOpenChat();
    }
  };

  const handleAllScroll = (e: React.UIEvent<HTMLDivElement>) => {
    const el = e.currentTarget;
    if (
      allLimit < filteredAllApps.length &&
      el.scrollTop + el.clientHeight >= el.scrollHeight - 40
    ) {
      setAllLimit((prev) => Math.min(filteredAllApps.length, prev + ALL_APPS_PAGE_SIZE));
    }
  };

  const topWorkflow = viewModel.workflows[0] ?? null;
  const availableCategories = React.useMemo(
    () => LAUNCHER_CATEGORY_META.filter((c) => (viewModel.categoryCounts[c.id] ?? 0) > 0),
    [viewModel.categoryCounts],
  );

  const renderTileIcon = (app: RankedLauncherApp, size: "tile" | "row" | "chip" = "tile") => {
    const uri = iconDataCache.get(app.entry.id);
    const px = size === "tile" ? 22 : size === "row" ? 18 : 14;
    return (
      <span className={`fd-ql-icon-box ${size}`}>
        {uri ? (
          <img src={uri} alt="" width={px} height={px} decoding="async" />
        ) : (
          <AppWindow size={Math.max(12, px - 3)} className="fd-ql-icon-fallback" />
        )}
        {app.running && (
          <span
            className="fd-ql-run-dot"
            title={
              app.runningWindowCount > 1
                ? `${app.runningWindowCount} windows running`
                : "Running — click to focus"
            }
            aria-hidden="true"
          />
        )}
      </span>
    );
  };

  const frequentCount = viewModel.frequent.length;

  return (
    <div
      className="fd-ql-wrap"
      onMouseEnter={() => {
        hoveringGridRef.current = true;
      }}
      onMouseLeave={() => {
        hoveringGridRef.current = false;
        commitPendingIntel();
      }}
    >
      {/* Unified prominent Search bar + subordinate Ask action */}
      <div className="fd-ql-search-row">
        <Search size={13} className="fd-ql-search-icon" aria-hidden="true" />
        <input
          ref={inputRef}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder={
            viewModel.totalInstalled > 0
              ? `Search ${viewModel.totalInstalled} apps to open or focus…`
              : "Search installed apps…"
          }
          className="fd-ql-input"
          aria-label="Search installed applications"
          autoComplete="off"
          spellCheck={false}
        />
        {query && (
          <button
            type="button"
            className="fd-ql-clear-btn"
            onClick={() => {
              setQuery("");
              inputRef.current?.focus();
            }}
            aria-label="Clear search"
            title="Clear (Esc)"
          >
            <X size={11} />
          </button>
        )}
        {statusFeedback ? (
          <span
            className={`fd-ql-status fd-truncate ${statusFeedback.isError ? "error" : ""}`}
            role="status"
          >
            {statusFeedback.text}
          </span>
        ) : (
          <button
            type="button"
            className="fd-ql-ask-btn"
            onClick={onOpenChat}
            title="Ask Friday AI (Tab)"
          >
            <Sparkles size={10} />
            <span>Ask</span>
          </button>
        )}
      </div>

      {/* Compact navigation rail (Home vs All + categories OR subtle inline workflow shortcut) */}
      {!isSearching && (
        <div className="fd-ql-rail">
          <div className="fd-ql-tabs" role="tablist" aria-label="Apps views">
            <button
              type="button"
              role="tab"
              aria-selected={viewMode === "home"}
              className={`fd-ql-tab ${viewMode === "home" ? "active" : ""}`}
              onClick={() => setViewMode("home")}
            >
              {viewModel.isPersonalized ? "For You" : "Apps"}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={viewMode === "all"}
              className={`fd-ql-tab ${viewMode === "all" ? "active" : ""}`}
              onClick={() => {
                setViewMode("all");
                setAllLimit(ALL_APPS_PAGE_SIZE);
              }}
            >
              All{viewModel.totalInstalled > 0 ? ` · ${viewModel.totalInstalled}` : ""}
            </button>
          </div>

          {viewMode === "home" && topWorkflow && (
            <div className="fd-ql-workflow-chip" title={`Used together ${topWorkflow.occurrences} times — click to open both`}>
              <button
                type="button"
                className="fd-ql-workflow-launch"
                disabled={launchingWorkflowId === topWorkflow.workflowId}
                onClick={() => void launchWorkflowPair(topWorkflow)}
              >
                <Layers size={11} className="fd-ql-wf-icon" />
                <span className="fd-ql-wf-tag">Workflow</span>
                <span className="fd-truncate">{topWorkflow.shortLabel}</span>
              </button>
              <button
                type="button"
                className="fd-ql-workflow-dismiss"
                aria-label={`Dismiss ${topWorkflow.shortLabel} shortcut`}
                title="Dismiss workflow shortcut"
                onClick={(e) => void dismissWorkflow(e, topWorkflow)}
              >
                <X size={10} />
              </button>
            </div>
          )}

          {viewMode === "all" && (
            <div className="fd-ql-cat-strip" role="group" aria-label="App categories">
              <button
                type="button"
                className={`fd-ql-cat-pill ${categoryFilter === "all" ? "active" : ""}`}
                onClick={() => {
                  setCategoryFilter("all");
                  setAllLimit(ALL_APPS_PAGE_SIZE);
                }}
              >
                All
              </button>
              {availableCategories.map((c) => (
                <button
                  key={c.id}
                  type="button"
                  className={`fd-ql-cat-pill ${categoryFilter === c.id ? "active" : ""}`}
                  onClick={() => {
                    setCategoryFilter(c.id);
                    setAllLimit(ALL_APPS_PAGE_SIZE);
                  }}
                >
                  {c.label}
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Main Content Stage */}
      {isSearching ? (
        <div className="fd-ql-stage fd-ql-scroll">
          {searchResults.length === 0 ? (
            <div className="fd-ql-empty">
              <span className="fd-muted">No installed app matched "{query.trim()}"</span>
              <button type="button" className="fd-ql-fallback-ask" onClick={onOpenChat}>
                <Sparkles size={11} /> Ask Friday instead
              </button>
            </div>
          ) : (
            <div className="fd-ql-search-grid" role="listbox" aria-label="Search results">
              {searchResults.map((app, idx) => {
                const selected = idx === selectedIdx;
                const busy = launchingId === app.entry.id;
                return (
                  <div
                    key={app.entry.id}
                    role="option"
                    aria-selected={selected}
                    className={`fd-ql-row-card ${selected ? "selected" : ""} ${busy ? "busy" : ""}`}
                    onMouseEnter={() => setSelectedIdx(idx)}
                    onClick={() => void launchApp(app)}
                    title={
                      app.running
                        ? `${app.cleanName} · Running (click to focus)`
                        : `Open ${app.cleanName}`
                    }
                  >
                    {renderTileIcon(app, "row")}
                    <div className="fd-ql-row-copy">
                      <span className="fd-ql-row-name fd-truncate">{app.cleanName}</span>
                      <span className="fd-ql-row-sub fd-truncate">
                        {app.running ? "Running · Focus" : app.category !== "other" ? app.category : "Application"}
                      </span>
                    </div>
                    <button
                      type="button"
                      className={`fd-ql-pin-btn ${app.pinned ? "pinned" : ""}`}
                      aria-label={app.pinned ? `Unpin ${app.cleanName}` : `Pin ${app.cleanName}`}
                      title={app.pinned ? "Unpin" : "Pin to top"}
                      onClick={(e) => void togglePin(e, app)}
                    >
                      <Pin size={10} />
                    </button>
                    {selected && <CornerDownLeft size={10} className="fd-ql-enter" />}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      ) : viewMode === "home" ? (
        <div className="fd-ql-stage fd-ql-home">
          {viewModel.frequent.length === 0 ? (
            <div className="fd-ql-empty">
              <span className="fd-muted">Indexing installed Windows applications…</span>
            </div>
          ) : (
            <div className="fd-ql-tile-grid" role="listbox" aria-label="Frequently used applications">
              {viewModel.frequent.map((app, idx) => {
                const selected = idx === selectedIdx;
                const busy = launchingId === app.entry.id;
                const usageHint = formatCompactUsage(app.activeMs);
                const titleParts = [
                  app.cleanName,
                  app.running ? "Running (click to focus)" : "Click to open",
                  usageHint ? `${usageHint} active` : null,
                ].filter(Boolean);
                return (
                  <div
                    key={app.entry.id}
                    role="option"
                    aria-selected={selected}
                    className={`fd-ql-tile ${selected ? "selected" : ""} ${busy ? "busy" : ""}`}
                    onMouseEnter={() => setSelectedIdx(idx)}
                    onClick={() => void launchApp(app)}
                    title={titleParts.join(" · ")}
                  >
                    <button
                      type="button"
                      className={`fd-ql-tile-pin ${app.pinned ? "pinned" : ""}`}
                      aria-label={app.pinned ? `Unpin ${app.cleanName}` : `Pin ${app.cleanName}`}
                      title={app.pinned ? "Pinned (click to unpin)" : "Pin app"}
                      onClick={(e) => void togglePin(e, app)}
                    >
                      <Pin size={9} />
                    </button>
                    {renderTileIcon(app, "tile")}
                    <span className="fd-ql-tile-name fd-truncate">{app.cleanName}</span>
                  </div>
                );
              })}
            </div>
          )}

          {/* Compact non-duplicate Recent strip (only shown when distinct recent apps exist) */}
          {viewModel.recent.length > 0 && (
            <div className="fd-ql-recent-bar" aria-label="Recently used applications">
              <span className="fd-ql-recent-label">
                <Clock size={10} />
                <span>Recent</span>
              </span>
              <div className="fd-ql-recent-list">
                {viewModel.recent.map((app, rIdx) => {
                  const globalIdx = frequentCount + rIdx;
                  const selected = globalIdx === selectedIdx;
                  return (
                    <button
                      key={app.entry.id}
                      type="button"
                      className={`fd-ql-recent-chip ${selected ? "selected" : ""}`}
                      onMouseEnter={() => setSelectedIdx(globalIdx)}
                      onClick={() => void launchApp(app)}
                      title={`${app.cleanName}${app.running ? " · Running (focus)" : ""}`}
                    >
                      {renderTileIcon(app, "chip")}
                      <span className="fd-truncate">{app.cleanName}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      ) : (
        <div
          className="fd-ql-stage fd-ql-scroll"
          onScroll={handleAllScroll}
          role="listbox"
          aria-label="All installed applications"
        >
          <div className="fd-ql-search-grid">
            {visibleAllApps.map((app, idx) => {
              const selected = idx === selectedIdx;
              const busy = launchingId === app.entry.id;
              return (
                <div
                  key={app.entry.id}
                  role="option"
                  aria-selected={selected}
                  className={`fd-ql-row-card ${selected ? "selected" : ""} ${busy ? "busy" : ""}`}
                  onMouseEnter={() => setSelectedIdx(idx)}
                  onClick={() => void launchApp(app)}
                  title={
                    app.running
                      ? `${app.cleanName} · Running (click to focus)`
                      : `Open ${app.cleanName}`
                  }
                >
                  {renderTileIcon(app, "row")}
                  <div className="fd-ql-row-copy">
                    <span className="fd-ql-row-name fd-truncate">{app.cleanName}</span>
                    <span className="fd-ql-row-sub fd-truncate">
                      {app.running ? "Running" : app.category !== "other" ? app.category : "App"}
                    </span>
                  </div>
                  <button
                    type="button"
                    className={`fd-ql-pin-btn ${app.pinned ? "pinned" : ""}`}
                    aria-label={app.pinned ? `Unpin ${app.cleanName}` : `Pin ${app.cleanName}`}
                    title={app.pinned ? "Unpin" : "Pin to top"}
                    onClick={(e) => void togglePin(e, app)}
                  >
                    <Pin size={10} />
                  </button>
                </div>
              );
            })}
          </div>
          {allLimit < filteredAllApps.length && (
            <div className="fd-ql-more-row">
              <button
                type="button"
                className="fd-ql-more-btn"
                onClick={() =>
                  setAllLimit((prev) => Math.min(filteredAllApps.length, prev + ALL_APPS_PAGE_SIZE))
                }
              >
                Show more ({filteredAllApps.length - allLimit} remaining)
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
