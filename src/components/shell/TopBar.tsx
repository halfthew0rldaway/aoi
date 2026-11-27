import * as React from "react";
import {
  Check,
  ChevronDown,
  Code2,
  Database,
  EyeOff,
  Gamepad2,
  Lock,
  PanelLeft,
  Search,
  Server,
  Shield,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { PROTOCOL_META } from "@/lib/humanize";
import { cn } from "@/lib/utils";
import type {
  ActiveSurface,
  HealthStatus,
  KnowledgeFilter,
  MoodState,
  ProtocolMode,
  ProtocolState,
} from "@/types/nexus";

export interface TopBarProps {
  health: HealthStatus | null;
  mood?: MoodState | null;
  protocol: ProtocolState;
  activeSurface: ActiveSurface;
  knowledgeFilter?: KnowledgeFilter;
  sidebarCollapsed?: boolean;
  onToggleSidebar?: () => void;
  onSelectSurface: (s: ActiveSurface) => void;
  onSelectProtocol: (mode: ProtocolMode) => void;
  onOpenCommandPalette: () => void;
  onOpenMobileNav: () => void;
}

const PROTOCOL_ORDER: readonly ProtocolMode[] = [
  "normal",
  "workshop",
  "afterhours",
  "barndoor",
  "ghost",
];

const PROTOCOL_ICONS: Record<ProtocolMode, React.ComponentType<{ className?: string; strokeWidth?: number }>> = {
  normal: Shield,
  workshop: Code2,
  afterhours: Gamepad2,
  barndoor: Lock,
  ghost: EyeOff,
};

const SURFACE_TITLES: Record<ActiveSurface, string> = {
  chat: "Friday Main Room",
  situation: "Situation HUD",
  graph: "Neural Graph",
  sim: "What-If Simulator",
  council: "Council War Room",
};

const FILTER_LABELS: Record<KnowledgeFilter, string> = {
  all: "All Memory",
  rules: "Hermes Rules",
  edges: "Causal Matrix",
  skills: "Skills",
  dreams: "Dreams",
};

export function TopBar({
  health,
  protocol,
  activeSurface,
  knowledgeFilter = "all",
  onToggleSidebar,
  onSelectProtocol,
  onOpenCommandPalette,
  onOpenMobileNav,
}: TopBarProps) {
  const isLive = health?.mode === "live";
  const currentMeta = PROTOCOL_META[protocol.mode] ?? PROTOCOL_META.normal;
  const ActiveProtocolIcon = PROTOCOL_ICONS[protocol.mode] ?? Shield;
  const surfaceTitle = SURFACE_TITLES[activeSurface];
  const showFilterCrumb =
    (activeSurface === "graph" || activeSurface === "sim") &&
    knowledgeFilter !== "all";

  return (
    <header className="flex h-14 shrink-0 items-center justify-between gap-3 border-b border-white/[0.08] bg-[var(--bg-base)] px-3 sm:px-5">
      {/* Left: Sidebar Trigger + Breadcrumb / Page Title */}
      <div className="flex min-w-0 items-center gap-2.5">
        {/* Mobile sheet trigger (44px touch target) */}
        <button
          type="button"
          onClick={onOpenMobileNav}
          aria-label="Open navigation"
          className="inline-flex size-11 shrink-0 items-center justify-center rounded-lg border border-white/[0.08] bg-[var(--surface-1)] text-[var(--text-secondary)] transition-colors duration-150 hover:border-white/[0.16] hover:text-[var(--text-primary)] md:hidden"
        >
          <PanelLeft className="size-4" strokeWidth={1.5} />
        </button>

        {/* Desktop sidebar collapse trigger */}
        <Tooltip>
          <TooltipTrigger asChild>
            <button
              type="button"
              onClick={onToggleSidebar}
              aria-label="Toggle sidebar"
              className="hidden size-8 shrink-0 items-center justify-center rounded-lg border border-white/[0.08] bg-[var(--surface-1)] text-[var(--text-secondary)] transition-colors duration-150 hover:border-white/[0.16] hover:text-[var(--text-primary)] md:inline-flex"
            >
              <PanelLeft className="size-4" strokeWidth={1.5} />
            </button>
          </TooltipTrigger>
          <TooltipContent side="bottom">
            Toggle sidebar <span className="ml-1 font-mono text-[11px] text-[var(--text-secondary)]">⌘B</span>
          </TooltipContent>
        </Tooltip>

        <nav
          aria-label="Breadcrumb"
          className="flex min-w-0 items-center gap-2 text-sm"
        >
          <span className="truncate font-medium text-[var(--text-primary)]">
            {surfaceTitle}
          </span>
          {showFilterCrumb && (
            <>
              <span
                aria-hidden="true"
                className="text-[var(--text-muted)]"
              >
                /
              </span>
              <span className="hidden truncate text-[13px] text-[var(--text-secondary)] sm:inline">
                {FILTER_LABELS[knowledgeFilter]}
              </span>
            </>
          )}
        </nav>
      </div>

      {/* Right: Protocol Selector, Snapshot/Live Badge (Tooltip), Command Palette */}
      <div className="flex shrink-0 items-center gap-2">
        {/* Protocol Mode Dropdown (hidden on narrow mobile, available in mobile Sheet) */}
        <div className="hidden md:block">
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                aria-label={`Protocol mode: ${currentMeta.label}`}
                className="inline-flex h-8 items-center gap-2 rounded-lg border border-white/[0.1] bg-[var(--surface-1)] px-2.5 text-[13px] font-medium text-[var(--text-primary)] transition-colors duration-150 hover:border-white/[0.2] hover:bg-[var(--surface-2)]"
              >
                <ActiveProtocolIcon
                  className="size-3.5 text-[var(--accent-soft)]"
                  strokeWidth={1.5}
                />
                <span>{currentMeta.label}</span>
                <ChevronDown
                  className="size-3.5 text-[var(--text-secondary)]"
                  strokeWidth={1.5}
                />
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-64">
              <DropdownMenuLabel>Operational Protocol</DropdownMenuLabel>
              <DropdownMenuSeparator />
              {PROTOCOL_ORDER.map((mode) => {
                const meta = PROTOCOL_META[mode];
                const Icon = PROTOCOL_ICONS[mode];
                const isActive = protocol.mode === mode;
                return (
                  <DropdownMenuItem
                    key={mode}
                    onSelect={() => onSelectProtocol(mode)}
                    className={cn(
                      "flex items-start gap-2.5 py-2",
                      isActive && "bg-[var(--surface-3)]",
                    )}
                  >
                    <Icon
                      className={cn(
                        "mt-0.5 size-4 shrink-0",
                        isActive
                          ? "text-[var(--accent-soft)]"
                          : "text-[var(--text-secondary)]",
                      )}
                      strokeWidth={1.5}
                    />
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[13px] font-medium text-[var(--text-primary)]">
                          {meta.label}
                        </span>
                        {isActive && (
                          <Check
                            className="size-3.5 text-[var(--accent-soft)]"
                            strokeWidth={1.75}
                          />
                        )}
                      </div>
                      <p className="mt-0.5 text-xs leading-snug text-[var(--text-secondary)]">
                        {meta.description}
                      </p>
                    </div>
                  </DropdownMenuItem>
                );
              })}
            </DropdownMenuContent>
          </DropdownMenu>
        </div>

        {/* Data Source Indicator with Tooltip */}
        <div className="hidden sm:block">
          <Tooltip>
            <TooltipTrigger asChild>
              <div>
                <Badge
                  variant={isLive ? "success" : "neutral"}
                  className="h-8 cursor-default px-2.5 text-xs"
                >
                  {isLive ? (
                    <Server className="size-3.5" strokeWidth={1.5} />
                  ) : (
                    <Database className="size-3.5" strokeWidth={1.5} />
                  )}
                  <span>{isLive ? "Live VPS" : "Snapshot"}</span>
                </Badge>
              </div>
            </TooltipTrigger>
            <TooltipContent side="bottom">
              {isLive
                ? `Connected to live VPS workspace (${health?.workspace ?? "VPS"}).`
                : "Read-only local snapshot mode. Changes remain in-memory for this session."}
            </TooltipContent>
          </Tooltip>
        </div>

        {/* Command Palette Trigger */}
        <button
          type="button"
          onClick={onOpenCommandPalette}
          aria-label="Open command palette"
          className="inline-flex h-11 min-w-11 items-center justify-center gap-2 rounded-lg border border-white/[0.1] bg-[var(--surface-1)] px-2.5 text-[13px] text-[var(--text-secondary)] transition-colors duration-150 hover:border-white/[0.2] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)] md:h-8 md:min-w-0"
        >
          <Search className="size-4 md:size-3.5" strokeWidth={1.5} />
          <span className="hidden lg:inline">Search</span>
          <kbd className="hidden rounded border border-white/[0.1] bg-[var(--surface-2)] px-1.5 py-0.5 font-mono-tabular text-[11px] text-[var(--text-secondary)] md:inline">
            ⌘K
          </kbd>
        </button>
      </div>
    </header>
  );
}

export default TopBar;
