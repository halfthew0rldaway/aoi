import * as React from "react";
import {
  Activity,
  Brain,
  Compass,
  Disc3,
  LayoutGrid,
  Monitor,
  Moon,
  RotateCcw,
  Search,
  Server,
  Sparkles,
  Stethoscope,
  Sun,
} from "lucide-react";

import { useTheme } from "@/contexts/ThemeContext";

import { setCustomBackdropImage } from "@/components/ui/AsciiDitherBackdrop";
import {
  getSpiderCursorEnabled,
  setSpiderCursorEnabled,
} from "@/components/ui/SpiderCrawlerCursor";
import { stripEmojis } from "@/lib/humanize";
import { ApiAuthError, nexusApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { ActiveSurface, MemoryRule, NodeInfo, PersonalOSSearchHit, PersonalOSSearchMode } from "@/types/nexus";

export interface CommandPaletteProps {
  open: boolean;
  onClose: () => void;
  nodes: NodeInfo[];
  rules: MemoryRule[];
  onSelectSurface: (s: ActiveSurface) => void;
  onSelectNode: (name: string) => void;
  onRunDoctorHeal: () => void;
  onSelectSearchHit?: (hit: PersonalOSSearchHit) => void;
  onAuthRequired?: () => void;
}

interface PaletteItem {
  id: string;
  group: "Surfaces" | "Actions" | "Tailnet Nodes" | "Memory Rules" | "Personal Search";
  label: string;
  meta?: string;
  description?: string;
  icon: React.ComponentType<{ className?: string }>;
  onSelect: () => void;
}

const SURFACES: readonly { id: ActiveSurface; label: string; meta: string }[] = [
  { id: "chat", label: "Friday Main Room", meta: "Direct Chat, Voice & Live Preview" },
  { id: "situation", label: "Situation", meta: "Telemetry & Tailnet HUD" },
  { id: "reminders", label: "Reminder Center", meta: "Unified Reminders, Escalations, Phone Ring & Diagnostics" },
  { id: "intel", label: "Intel Feed & News", meta: "Autonomous Learning, News & Sources" },
  { id: "graph", label: "Neural Graph", meta: "Obsidian & 3D Memory Constellation" },
  { id: "council", label: "Council", meta: "Multi-Brain War Room" },
  { id: "drive", label: "Google Drive & Workspace", meta: "College Workspace & Personal 5 TB Drive" },
  { id: "vault", label: "Credentials Vault", meta: "Encrypted VPS, Emails, API Keys, SSH & Backups" },
  { id: "beam", label: "AOI Beam & Autopilot", meta: "2-Way AirDrop (AOI ⇄ Telegram), Fleet Radar, Watchers & Renewals" },
  { id: "control", label: "Token Usage & Core Ops Control", meta: "LLM Token Analytics, Active-Hours Scheduler & Pause/Resume Engines" },
  { id: "awareness", label: "Operational Self-Awareness", meta: "Persistent System Manifest, Live Hosting, 10-State Capabilities & Changelog" },
  { id: "capabilities", label: "Capabilities & Plugins", meta: "AOI Native, OpenClaw Plugins, Skills & Policy" },
];

export function CommandPalette({
  open,
  onClose,
  nodes,
  rules,
  onSelectSurface,
  onSelectNode,
  onRunDoctorHeal,
  onSelectSearchHit,
  onAuthRequired,
}: CommandPaletteProps) {
  const { setTheme, resolvedTheme } = useTheme();
  const [shortcutOpen, setShortcutOpen] = React.useState(false);
  const [query, setQuery] = React.useState("");
  const [activeIndex, setActiveIndex] = React.useState(0);
  const [searchMode, setSearchMode] = React.useState<PersonalOSSearchMode>("hybrid");
  const [sourceFilter, setSourceFilter] = React.useState("");
  const [searchHits, setSearchHits] = React.useState<PersonalOSSearchHit[]>([]);
  const [searching, setSearching] = React.useState(false);
  const [searchingGmail, setSearchingGmail] = React.useState(false);
  const [searchError, setSearchError] = React.useState<string | null>(null);
  const inputRef = React.useRef<HTMLInputElement>(null);
  const prevOpenRef = React.useRef(open);

  const isOpen = open || shortcutOpen;

  React.useEffect(() => {
    if (prevOpenRef.current && !open) {
      setShortcutOpen(false);
    }
    prevOpenRef.current = open;
  }, [open]);

  const closePalette = React.useCallback(() => {
    setShortcutOpen(false);
    setQuery("");
    setActiveIndex(0);
    onClose();
  }, [onClose]);

  React.useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        if (isOpen) {
          closePalette();
        } else {
          setShortcutOpen(true);
        }
        return;
      }

      if (event.key === "Escape" && isOpen) {
        event.preventDefault();
        closePalette();
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [isOpen, closePalette]);

  React.useEffect(() => {
    if (isOpen) {
      setActiveIndex(0);
      inputRef.current?.focus();
    }
  }, [isOpen]);

  const trimmedQuery = query.trim();
  const normalizedQuery = trimmedQuery.toLowerCase();

  React.useEffect(() => {
    if (!isOpen || trimmedQuery.length < 2) {
      setSearchHits([]);
      setSearchError(null);
      setSearching(false);
      return;
    }
    const controller = new AbortController();
    let cancelled = false;
    setSearchHits([]);
    setSearchError(null);
    setSearching(true);
    const timer = window.setTimeout(() => {
      void nexusApi.searchPersonalOS(trimmedQuery, {
        mode: searchMode,
        source: sourceFilter || undefined,
        signal: controller.signal,
      }).then((response) => {
        if (!cancelled) setSearchHits(response.hits ?? []);
      }).catch((error: unknown) => {
        if (cancelled || (error instanceof DOMException && error.name === "AbortError")) return;
        setSearchError(error instanceof Error ? error.message : "Search is unavailable.");
        if (error instanceof ApiAuthError && error.recoverable) onAuthRequired?.();
      }).finally(() => {
        if (!cancelled) setSearching(false);
      });
    }, 260);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [isOpen, trimmedQuery, searchMode, sourceFilter, onAuthRequired]);

  const searchGmail = async () => {
    if (trimmedQuery.length < 2) return;
    setSearchingGmail(true);
    setSearchError(null);
    try {
      const response = await nexusApi.searchPersonalOS(trimmedQuery, {
        mode: searchMode,
        source: "google_gmail",
        includeGmail: true,
        limit: 12,
      });
      setSearchHits(response.hits ?? []);
    } catch (error) {
      setSearchError(error instanceof Error ? error.message : "Gmail search failed.");
      if (error instanceof ApiAuthError && error.recoverable) onAuthRequired?.();
    } finally {
      setSearchingGmail(false);
    }
  };

  const items = React.useMemo<PaletteItem[]>(() => {
    const result: PaletteItem[] = [];

    for (const surface of SURFACES) {
      if (
        !normalizedQuery ||
        surface.label.toLowerCase().includes(normalizedQuery) ||
        surface.id.includes(normalizedQuery) ||
        surface.meta.toLowerCase().includes(normalizedQuery)
      ) {
        result.push({
          id: `surface-${surface.id}`,
          group: "Surfaces",
          label: surface.label,
          meta: surface.meta,
          icon: Compass,
          onSelect: () => {
            onSelectSurface(surface.id);
            closePalette();
          },
        });
      }
    }

    const doctorSearchable = "run doctor heal friday-doctor vps diagnostics";
    if (!normalizedQuery || doctorSearchable.includes(normalizedQuery)) {
      result.push({
        id: "action-doctor-heal",
        group: "Actions",
        label: "Run Doctor Heal",
        meta: "friday-doctor --heal --json",
        icon: Stethoscope,
        onSelect: () => {
          onRunDoctorHeal();
          closePalette();
        },
      });
    }

    const studioActions: Array<{
      id: string;
      label: string;
      meta: string;
      keywords: string;
      icon: React.ComponentType<{ className?: string }>;
      run: () => void;
    }> = [
      {
        id: "action-start-focus-45",
        label: "Start 45m Focus Session",
        meta: "Deep work timer synced with temp DND",
        keywords: "focus deep work timer pomodoro skripsi coding",
        icon: Sparkles,
        run: () => {
          void import("@/lib/livingApi").then(({ livingApi }) =>
            livingApi.startFocus({ title: "Deep Focus", duration_min: 45, dnd_enabled: true, source_interface: "palette" }).catch(() => {}),
          );
          onSelectSurface("situation");
        },
      },
      {
        id: "action-open-living-today",
        label: "Open Living Personal OS (Today & City)",
        meta: "Focus, Momentum, Timeline, Connections & Weekly Receipts",
        keywords: "today momentum activity city timeline receipts connections",
        icon: Activity,
        run: () => {
          onSelectSurface("situation");
        },
      },
      {
        id: "action-prompt-morning-brief",
        label: "Run Prompt: Morning Brief",
        meta: "Seeds Friday Chat with today's brief prompt",
        keywords: "morning brief prompt digest summary",
        icon: Sun,
        run: () => {
          onSelectSurface("chat");
          window.setTimeout(() => {
            window.dispatchEvent(
              new CustomEvent("aoi:seed-chat-prompt", {
                detail: "Give me a crisp Morning Brief: today's overdue & upcoming reminders, active deadlines, weather/commute notes, and my highest-leverage next step.",
              }),
            );
          }, 80);
        },
      },
      {
        id: "action-prompt-skripsi-critique",
        label: "Run Prompt: Skripsi Critique",
        meta: "Seeds Friday Chat with thesis critique prompt",
        keywords: "skripsi thesis critique review prompt",
        icon: Brain,
        run: () => {
          onSelectSurface("chat");
          window.setTimeout(() => {
            window.dispatchEvent(
              new CustomEvent("aoi:seed-chat-prompt", {
                detail: "Review my latest skripsi progress or notes I paste next. Identify logical gaps, weak claims, missing citations, and concrete revision steps.",
              }),
            );
          }, 80);
        },
      },
      {
        id: "action-prompt-vps-check",
        label: "Run Prompt: VPS Check",
        meta: "Seeds Friday Chat with live health & telemetry check",
        keywords: "vps check health pulse server diagnostics prompt",
        icon: Server,
        run: () => {
          onSelectSurface("chat");
          window.setTimeout(() => {
            window.dispatchEvent(
              new CustomEvent("aoi:seed-chat-prompt", {
                detail: "Check live AOI service health, Live Pulse telemetry, recent worker/scheduler errors, and memory status.",
              }),
            );
          }, 80);
        },
      },
      {
        id: "action-open-pinboard",
        label: "Open Session Pinboard",
        meta: "Studio spatial board (local, 0 tokens)",
        keywords: "pinboard board cards studio kanvas",
        icon: LayoutGrid,
        run: () => {
          onSelectSurface("chat");
          window.setTimeout(() => {
            window.dispatchEvent(new CustomEvent("aoi:chat-surface-mode", { detail: "pinboard" }));
          }, 0);
        },
      },
      {
        id: "action-open-deck",
        label: "Open Studio Media Deck",
        meta: "Bayer dither player · Spotify & YouTube drop deck",
        keywords: "media deck music spotify youtube playlist dither",
        icon: Disc3,
        run: () => {
          onSelectSurface("chat");
          window.setTimeout(() => {
            window.dispatchEvent(new CustomEvent("aoi:chat-surface-mode", { detail: "deck" }));
          }, 0);
        },
      },
      {
        id: "action-toggle-spider",
        label: "Toggle Spider Crawler Cursor",
        meta: "Procedural 2-bone IK cursor overlay",
        keywords: "spider crawler cursor ik toggle",
        icon: Sparkles,
        run: () => {
          setSpiderCursorEnabled(!getSpiderCursorEnabled());
        },
      },
      {
        id: "action-toggle-theme",
        label: resolvedTheme === "dark" ? "Switch to Bright Mode" : "Switch to Dark Mode",
        meta: "Toggle AOI light / dark atmosphere",
        keywords: "theme light bright dark mode appearance color",
        icon: resolvedTheme === "dark" ? Sun : Moon,
        run: () => {
          setTheme(resolvedTheme === "dark" ? "light" : "dark");
        },
      },
      {
        id: "action-system-theme",
        label: "Use System Theme Preference",
        meta: "Follow OS light / dark setting automatically",
        keywords: "system theme auto appearance preference",
        icon: Monitor,
        run: () => {
          setTheme("system");
        },
      },
      {
        id: "action-toggle-style",
        label: "Switch Studio / Classic Visual Style",
        meta: "Toggle editorial typography & ambient canvas",
        keywords: "studio classic editorial theme style toggle",
        icon: Sparkles,
        run: () => {
          window.dispatchEvent(new Event("aoi:toggle-visual-style"));
        },
      },
      {
        id: "action-reset-backdrop",
        label: "Reset ASCII Dither Backdrop",
        meta: "Restore default Minato vs. Obito artwork",
        keywords: "reset backdrop ascii dither minato obito wallpaper",
        icon: RotateCcw,
        run: () => {
          setCustomBackdropImage(null);
        },
      },
    ];

    for (const action of studioActions) {
      if (
        !normalizedQuery ||
        action.label.toLowerCase().includes(normalizedQuery) ||
        action.keywords.includes(normalizedQuery)
      ) {
        result.push({
          id: action.id,
          group: "Actions",
          label: action.label,
          meta: action.meta,
          icon: action.icon,
          onSelect: () => {
            action.run();
            closePalette();
          },
        });
      }
    }

    for (const node of nodes) {
      const searchable =
        `${node.name} ${node.ip} ${node.role} ${node.os}`.toLowerCase();
      if (!normalizedQuery || searchable.includes(normalizedQuery)) {
        result.push({
          id: `node-${node.name}`,
          group: "Tailnet Nodes",
          label: node.name,
          meta: `${node.ip} · ${node.online ? "ONLINE" : "OFFLINE"}`,
          icon: Server,
          onSelect: () => {
            onSelectNode(node.name);
            closePalette();
          },
        });
      }
    }

    const matchedRules = rules
      .filter((rule) => {
        if (!normalizedQuery) return true;
        return (
          rule.lesson.toLowerCase().includes(normalizedQuery) ||
          rule.category.toLowerCase().includes(normalizedQuery)
        );
      })
      .slice(0, normalizedQuery ? 8 : 4);

    for (const rule of matchedRules) {
      result.push({
        id: `rule-${rule.id}`,
        group: "Memory Rules",
        label: stripEmojis(rule.lesson),
        meta: stripEmojis(rule.category),
        icon: Brain,
        onSelect: () => {
          onSelectSurface("graph");
          closePalette();
        },
      });
    }

    for (const hit of searchHits.slice(0, 10)) {
      result.push({
        id: "search-" + hit.key,
        group: "Personal Search",
        label: hit.title || hit.source_type,
        meta: hit.source_type + (hit.account_key ? " / " + hit.account_key : ""),
        description: hit.snippet,
        icon: Search,
        onSelect: () => {
          onSelectSearchHit?.(hit);
          closePalette();
        },
      });
    }

    return result;
  }, [
    closePalette,
    nodes,
    normalizedQuery,
    onRunDoctorHeal,
    onSelectNode,
    onSelectSurface,
    resolvedTheme,
    rules,
    searchHits,
    setTheme,
    onSelectSearchHit,
  ]);

  React.useEffect(() => {
    setActiveIndex(0);
  }, [query]);

  if (!isOpen) {
    return null;
  }

  const clampedIndex =
    items.length > 0 ? Math.min(activeIndex, items.length - 1) : 0;

  const handleInputKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "ArrowDown" && items.length > 0) {
      event.preventDefault();
      setActiveIndex((prev) => (prev + 1) % items.length);
    } else if (event.key === "ArrowUp" && items.length > 0) {
      event.preventDefault();
      setActiveIndex((prev) => (prev - 1 + items.length) % items.length);
    } else if (event.key === "Enter" && items.length > 0) {
      event.preventDefault();
      items[clampedIndex]?.onSelect();
    }
  };

  let lastGroup: PaletteItem["group"] | null = null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Command palette"
      className="fixed inset-0 z-50 flex items-start justify-center px-4 pt-[14vh]"
    >
      <div
        aria-hidden="true"
        onClick={closePalette}
        className="fixed inset-0 bg-[var(--overlay-backdrop)]"
      />
      <div className="relative z-10 w-full max-w-xl overflow-hidden rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] text-[var(--text-primary)] shadow-2xl">
        <div className="flex items-center gap-2.5 border-b border-[var(--border-subtle)] px-4 py-3">
          <Search
            className="size-4 shrink-0 text-[var(--text-secondary)]"
            strokeWidth={1.5}
          />
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={handleInputKeyDown}
            placeholder="Search AOI or jump to a surface, node, or action..."
            aria-label="Command palette search"
            className="w-full bg-transparent text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none"
          />
          <kbd className="shrink-0 rounded border border-[var(--border-subtle)] bg-[var(--bg-base)] px-1.5 py-0.5 font-mono-tabular text-xs text-[var(--text-secondary)]">
            ESC
          </kbd>
        </div>
        <div className="flex flex-wrap items-center gap-2 border-b border-[var(--border-subtle)] bg-[var(--surface-inset)]/70 px-4 py-2">
          <div className="inline-flex items-center gap-0.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] p-0.5" role="group" aria-label="Search mode">
            {(["hybrid", "exact", "semantic"] as const).map((mode) => (
              <button
                key={mode}
                type="button"
                aria-pressed={searchMode === mode}
                onClick={() => setSearchMode(mode)}
                className={cn(
                  "rounded px-2 py-1 font-mono text-[10px] uppercase tracking-wider transition-colors",
                  searchMode === mode
                    ? "bg-[var(--surface-2)] font-medium text-[var(--text-primary)]"
                    : "text-[var(--text-muted)] hover:text-[var(--text-secondary)]",
                )}
              >
                {mode}
              </button>
            ))}
          </div>
          <label className="flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-wider text-[var(--text-muted)]">
            Source
            <select value={sourceFilter} onChange={(event) => setSourceFilter(event.target.value)} aria-label="Search source" className="h-7 max-w-40 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2 font-sans text-[11px] normal-case tracking-normal text-[var(--text-secondary)]">
              <option value="">All sources</option><option value="conversation">Conversations</option><option value="task">Tasks</option>
              <option value="note">Notes</option><option value="personal_memory">Personal memory</option><option value="saved_content">Saved content</option>
              <option value="google_drive">Google Drive</option><option value="google_gmail">Gmail</option><option value="external_intel">Intel</option>
              <option value="project">Projects</option><option value="research_dossier">Research dossiers</option>
            </select>
          </label>
          {sourceFilter === "google_gmail" && trimmedQuery.length >= 2 && (
            <button type="button" onClick={() => void searchGmail()} disabled={searchingGmail} className="ml-auto h-7 rounded-md border border-[var(--accent-signal)]/40 bg-[var(--accent-signal)]/10 px-2.5 text-[10px] text-[var(--accent-soft)] disabled:opacity-50">
              {searchingGmail ? "Searching Gmail..." : "Search Gmail"}
            </button>
          )}
        </div>

        <div className="max-h-[360px] overflow-y-auto p-2">
          {items.length === 0 ? (
            <div className="flex items-center gap-2 px-3 py-6 text-[13px] text-[var(--text-secondary)]">
              <Activity className="size-4 text-[var(--text-muted)]" strokeWidth={1.5} />
              <span>{searching ? "Searching your personal sources..." : searchError || "No matching commands found."}</span>
            </div>
          ) : (
            items.map((item, index) => {
              const showGroup = item.group !== lastGroup;
              lastGroup = item.group;
              const Icon = item.icon;
              const isSelected = index === clampedIndex;

              return (
                <React.Fragment key={item.id}>
                  {showGroup && (
                    <div className="px-2.5 pb-1 pt-2.5 font-mono text-[10px] font-medium uppercase tracking-[0.14em] text-[var(--text-muted)] first:pt-1">
                      {item.group}
                    </div>
                  )}
                  <button
                    type="button"
                    onClick={item.onSelect}
                    onMouseEnter={() => setActiveIndex(index)}
                    className={cn(
                      "flex min-h-[38px] w-full items-center justify-between gap-3 rounded-lg px-3 py-2 text-left text-[13px] transition-colors duration-100",
                      isSelected
                        ? "bg-[var(--surface-2)] text-[var(--text-primary)]"
                        : "text-[var(--text-secondary)] hover:bg-[var(--surface-2)]/60 hover:text-[var(--text-primary)]",
                    )}
                  >
                    <span className="flex min-w-0 items-center gap-2.5">
                      <Icon className="size-4 shrink-0 text-[var(--text-secondary)]" />
                      <span className="flex min-w-0 flex-col">
                        <span className="truncate">{item.label}</span>
                        {item.description && <span className="line-clamp-1 text-[10px] text-[var(--text-muted)]">{item.description}</span>}
                      </span>
                    </span>
                    {item.meta && (
                      <span className="shrink-0 font-mono-tabular text-xs text-[var(--text-muted)]">
                        {item.meta}
                      </span>
                    )}
                  </button>
                </React.Fragment>
              );
            })
          )}
        </div>

        <div className="flex items-center justify-between border-t border-[var(--border-subtle)] px-4 py-2.5 font-mono-tabular text-xs text-[var(--text-muted)]">
          <span>↑↓ Navigate · ↵ Execute</span>
          <span>ESC Close</span>
        </div>
      </div>
    </div>
  );
}

export default CommandPalette;
