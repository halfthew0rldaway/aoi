import * as React from "react";
import { AppWindow, CornerDownLeft, Search, Sparkles } from "lucide-react";
import { desktopBridge } from "../lib/bridge";
import { soundManager } from "../lib/sfx";
import type { AppRegistryEntry, DesktopSettings, FridayExpression } from "../types";

// Module-level caches for instant 0ms re-open & zero repeated icon IPC
let cachedApps: AppRegistryEntry[] = [];
const iconDataCache = new Map<string, string | null>();

export interface QuickLauncherProps {
  settings: DesktopSettings;
  onExpressionChange: (expr: FridayExpression) => void;
  onOpenChat: () => void;
  onRequestCollapse?: () => void;
}

export function QuickLauncher({
  settings,
  onExpressionChange,
  onOpenChat,
  onRequestCollapse,
}: QuickLauncherProps) {
  const [query, setQuery] = React.useState("");
  const [apps, setApps] = React.useState<AppRegistryEntry[]>(() => cachedApps.slice(0, 8));
  const [runningNames, setRunningNames] = React.useState<Set<string>>(() => new Set());
  const [selectedIdx, setSelectedIdx] = React.useState(0);
  const [statusMsg, setStatusMsg] = React.useState<string | null>(null);
  const [, setIconTick] = React.useState(0);
  const inputRef = React.useRef<HTMLInputElement>(null);

  // Focus search input & sample running windows on mount
  React.useEffect(() => {
    inputRef.current?.focus();
    void desktopBridge
      .localListWindows()
      .then((wins) => {
        const names = new Set<string>();
        for (const w of wins) {
          if (w.exeName) names.add(w.exeName.toLowerCase());
          if (w.title) names.add(w.title.toLowerCase());
        }
        setRunningNames(names);
      })
      .catch(() => {});
  }, []);

  // Deterministic in-memory Rust lookup (0ms LLM, <1ms Rust)
  React.useEffect(() => {
    let alive = true;
    void desktopBridge
      .localListApps(query.trim() || undefined)
      .then((list) => {
        if (!alive) return;
        if (!query.trim()) cachedApps = list;
        const top = list.slice(0, 8);
        setApps(top);
        setSelectedIdx(0);

        // Lazily fetch icons for visible rows only (cached on disk + RAM)
        for (const app of top) {
          if (!iconDataCache.has(app.id)) {
            iconDataCache.set(app.id, null);
            void desktopBridge
              .localGetAppIcon(app.id)
              .then((uri) => {
                if (uri) {
                  iconDataCache.set(app.id, uri);
                  if (alive) setIconTick((t) => t + 1);
                }
              })
              .catch(() => {});
          }
        }
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [query]);

  const isAppRunning = (app: AppRegistryEntry): boolean => {
    const low = app.displayName.toLowerCase();
    for (const r of runningNames) {
      if (r === low || r.includes(low) || app.aliases.some((a) => a.length >= 3 && r === a)) {
        return true;
      }
    }
    return false;
  };

  const launchEntry = async (app: AppRegistryEntry) => {
    soundManager.playEvent("ui.click", settings);
    try {
      const res = await desktopBridge.localLaunchApp(app.displayName);
      if (res.ok) {
        onExpressionChange("happy");
        setStatusMsg(`${res.status === "focused" ? "Switched" : "Opened"} ${app.displayName} · ${res.totalMs}ms`);
        setQuery("");
        window.setTimeout(() => {
          setStatusMsg(null);
          onRequestCollapse?.();
        }, 420);
      } else {
        onExpressionChange("curious");
        setStatusMsg(res.message);
      }
    } catch (err) {
      setStatusMsg(String(err));
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      if (apps.length > 0) setSelectedIdx((i) => (i + 1) % apps.length);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      if (apps.length > 0) setSelectedIdx((i) => (i - 1 + apps.length) % apps.length);
    } else if (e.key === "Enter") {
      e.preventDefault();
      const target = apps[selectedIdx];
      if (target) {
        void launchEntry(target);
      } else if (query.trim()) {
        onOpenChat();
      }
    } else if (e.key === "Escape") {
      e.preventDefault();
      if (query) {
        setQuery("");
      } else {
        inputRef.current?.blur();
        onRequestCollapse?.();
      }
    } else if (e.key === "Tab") {
      e.preventDefault();
      onOpenChat();
    }
  };

  return (
    <div className="fd-ql-wrap">
      <div className="fd-ql-search-row">
        <Search size={12} className="fd-accent" style={{ flexShrink: 0 }} />
        <input
          ref={inputRef}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder="Launch or focus any Windows app… (Enter)"
          className="fd-ql-input"
          aria-label="Quick app launcher"
        />
        {statusMsg ? (
          <span className="fd-ql-status fd-truncate">{statusMsg}</span>
        ) : (
          <button
            type="button"
            className="fd-ql-ask-btn"
            onClick={onOpenChat}
            title="Switch to Friday AI Chat (Tab)"
          >
            <Sparkles size={10} /> Ask
          </button>
        )}
      </div>

      <div className="fd-ql-grid">
        {apps.length === 0 ? (
          <div className="fd-ql-empty">
            <span className="fd-muted">No local app matched "{query}"</span>
            <button type="button" className="fd-pill-action" onClick={onOpenChat}>
              <Sparkles size={10} /> Ask Friday
            </button>
          </div>
        ) : (
          apps.slice(0, 6).map((app, idx) => {
            const iconUri = iconDataCache.get(app.id);
            const running = isAppRunning(app);
            const selected = idx === selectedIdx;
            return (
              <button
                key={app.id}
                type="button"
                className={`fd-ql-item ${selected ? "selected" : ""}`}
                onMouseEnter={() => setSelectedIdx(idx)}
                onClick={() => void launchEntry(app)}
                title={`${app.displayName}${running ? " · Running (focus)" : ""} (${app.source})`}
              >
                <span className="fd-ql-icon">
                  {iconUri ? (
                    <img src={iconUri} alt="" width={16} height={16} />
                  ) : (
                    <AppWindow size={13} className="fd-muted" />
                  )}
                  {running && <span className="fd-ql-run-dot" aria-hidden="true" />}
                </span>
                <span className="fd-truncate fd-ql-name">{app.displayName}</span>
                {selected && <CornerDownLeft size={10} className="fd-ql-enter" />}
              </button>
            );
          })
        )}
      </div>
    </div>
  );
}
