import {
  Activity,
  Database,
  Menu,
  Search,
  Server,
} from "lucide-react";

import { cn } from "@/lib/utils";
import type {
  ActiveSurface,
  HealthStatus,
  MoodState,
  ProtocolMode,
  ProtocolState,
} from "@/types/nexus";

export interface TopBarProps {
  health: HealthStatus | null;
  mood: MoodState | null;
  protocol: ProtocolState;
  activeSurface: ActiveSurface;
  onSelectSurface: (s: ActiveSurface) => void;
  onSelectProtocol: (mode: ProtocolMode) => void;
  onOpenCommandPalette: () => void;
  onOpenMobileNav: () => void;
}

const PROTOCOL_MODES: readonly ProtocolMode[] = [
  "normal",
  "workshop",
  "afterhours",
  "barndoor",
  "ghost",
];

const SURFACE_TABS: readonly { id: ActiveSurface; label: string }[] = [
  { id: "situation", label: "Situation" },
  { id: "graph", label: "Neural Graph" },
  { id: "sim", label: "What-If Sim" },
  { id: "council", label: "Council" },
];

export function TopBar({
  health,
  mood,
  protocol,
  activeSurface,
  onSelectSurface,
  onSelectProtocol,
  onOpenCommandPalette,
  onOpenMobileNav,
}: TopBarProps) {
  const isLive = health?.mode === "live";

  return (
    <header className="flex h-12 shrink-0 items-center justify-between gap-3 border-b border-white/[0.08] bg-[#09090b] px-3 sm:px-4">
      <div className="flex min-w-0 items-center gap-2.5">
        <button
          type="button"
          onClick={onOpenMobileNav}
          aria-label="Open navigation"
          className="inline-flex size-8 items-center justify-center rounded border border-white/[0.08] bg-[#0e0e12] text-[#8e8e93] transition-colors duration-150 hover:border-white/[0.16] hover:text-[#ededec] lg:hidden"
        >
          <Menu className="size-4" />
        </button>

        <button
          type="button"
          onClick={() => onSelectSurface("situation")}
          className="shrink-0 font-mono text-xs font-medium tracking-wider text-[#ededec] transition-colors duration-150 hover:text-white"
        >
          FRIDAY // NEXUS
        </button>

        <nav
          aria-label="Quick surface switcher"
          className="ml-2 hidden items-center gap-1 border-l border-white/[0.08] pl-3 xl:flex"
        >
          {SURFACE_TABS.map((surface) => {
            const isActive = activeSurface === surface.id;
            return (
              <button
                key={surface.id}
                type="button"
                aria-current={isActive ? "page" : undefined}
                onClick={() => onSelectSurface(surface.id)}
                className={cn(
                  "rounded px-2 py-1 text-xs transition-colors duration-150",
                  isActive
                    ? "bg-white/[0.06] font-medium text-[#ededec]"
                    : "text-[#8e8e93] hover:text-[#ededec]",
                )}
              >
                {surface.label}
              </button>
            );
          })}
        </nav>
      </div>

      <div className="flex min-w-0 items-center gap-2 sm:gap-2.5">
        {mood && (
          <div
            className="hidden items-center gap-1.5 border-r border-white/[0.08] pr-2.5 font-mono-tabular text-[11px] text-[#8e8e93] xl:flex"
            title={mood.vibe}
          >
            <Activity className="size-3 text-[#52525b]" />
            <span>{mood.mood_name}</span>
            <span className="text-[#52525b]">·</span>
            <span className="text-[#ededec]">{mood.intelligence_index}</span>
          </div>
        )}

        <div
          role="group"
          aria-label="Protocol mode"
          className="hidden items-center rounded border border-white/[0.08] bg-[#0e0e12] p-0.5 md:inline-flex"
        >
          {PROTOCOL_MODES.map((mode) => {
            const isActive = protocol.mode === mode;
            return (
              <button
                key={mode}
                type="button"
                aria-pressed={isActive}
                onClick={() => onSelectProtocol(mode)}
                className={cn(
                  "rounded-[4px] px-2 py-0.5 font-mono-tabular text-[11px] transition-colors duration-150",
                  isActive
                    ? "bg-[#141419] font-medium text-[#ededec] ring-1 ring-white/[0.16]"
                    : "text-[#8e8e93] hover:text-[#ededec]",
                )}
              >
                {mode}
              </button>
            );
          })}
        </div>

        <div
          className={cn(
            "inline-flex h-7 shrink-0 items-center gap-1.5 rounded border px-2 font-mono-tabular text-[11px]",
            isLive
              ? "border-white/[0.16] bg-[#141419] text-[#ededec]"
              : "border-white/[0.08] bg-[#0e0e12] text-[#8e8e93]",
          )}
        >
          {isLive ? (
            <Server className="size-3 text-[#60a5fa]" />
          ) : (
            <Database className="size-3 text-[#8e8e93]" />
          )}
          <span>{isLive ? "LIVE VPS" : "LOCAL SNAPSHOT"}</span>
          {!isLive && (
            <span className="hidden text-[#52525b] sm:inline">· EPHEMERAL</span>
          )}
        </div>

        <button
          type="button"
          onClick={onOpenCommandPalette}
          aria-label="Open command palette"
          className="inline-flex h-7 shrink-0 items-center gap-1.5 rounded border border-white/[0.08] bg-[#0e0e12] px-2 text-xs text-[#8e8e93] transition-colors duration-150 hover:border-white/[0.16] hover:text-[#ededec]"
        >
          <Search className="size-3.5" />
          <span className="hidden sm:inline">Command</span>
          <kbd className="font-mono-tabular text-[11px] text-[#52525b]">⌘K</kbd>
        </button>
      </div>
    </header>
  );
}

export default TopBar;
