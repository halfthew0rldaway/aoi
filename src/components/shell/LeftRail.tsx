import * as React from "react";
import { motion } from "motion/react";
import {
  BellRing,
  Blocks,
  BookOpen,
  Bug,
  ChevronDown,
  CloudRain,
  Code2,
  Cpu,
  EyeOff,
  Gamepad2,
  Gauge,
  HardDrive,
  KeyRound,
  Laptop,
  LayoutDashboard,
  Lock,
  Monitor,
  Moon,
  Network,
  Newspaper,
  Radio,
  Scale,
  Search,
  Server,
  Shield,
  Smartphone,
  Sparkles,
  Wrench,
} from "lucide-react";

import { ScrollArea } from "@/components/ui/scroll-area";
import { Sheet, SheetContent } from "@/components/ui/sheet";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { PROTOCOL_META } from "@/lib/humanize";
import { cn } from "@/lib/utils";
import type {
  ActiveSurface,
  KnowledgeFilter,
  NodeInfo,
  ProtocolMode,
  ProtocolState,
} from "@/types/nexus";

export interface LeftRailProps {
  activeSurface: ActiveSurface;
  activeNodeName: string | null;
  knowledgeFilter: KnowledgeFilter;
  nodes: NodeInfo[];
  counts: { rules: number; edges: number; skills: number; dreams: number };
  protocol?: ProtocolState;
  collapsed?: boolean;
  intelBadge?: { learning: boolean; count: number };
  reminderDueCount?: number;
  onSelectProtocol?: (mode: ProtocolMode) => void;
  onSelectSurface: (s: ActiveSurface) => void;
  onSelectNode: (name: string) => void;
  onSelectKnowledge: (k: KnowledgeFilter) => void;
  onOpenCommandPalette?: () => void;
  mobileOpen: boolean;
  onCloseMobile: () => void;
}

const DEFAULT_PROTOCOL: ProtocolState = {
  mode: "normal",
  title: "Normal Operations",
};

const PROTOCOL_MODES: readonly ProtocolMode[] = [
  "normal",
  "workshop",
  "afterhours",
  "barndoor",
  "ghost",
];

const PROTOCOL_ICONS: Record<
  ProtocolMode,
  React.ComponentType<{ className?: string; strokeWidth?: number }>
> = {
  normal: Shield,
  workshop: Code2,
  afterhours: Gamepad2,
  barndoor: Lock,
  ghost: EyeOff,
};

const SURFACE_GROUPS: readonly {
  index: string;
  title: string;
  items: readonly {
    id: ActiveSurface;
    label: string;
    icon: React.ComponentType<{ className?: string; strokeWidth?: number }>;
  }[];
}[] = [
  {
    index: "01",
    title: "Workspace",
    items: [
      { id: "chat", label: "Friday", icon: Sparkles },
      { id: "situation", label: "Situation", icon: LayoutDashboard },
      { id: "reminders", label: "Reminders", icon: BellRing },
      { id: "drive", label: "Google Drive", icon: HardDrive },
      { id: "beam", label: "Beam", icon: Radio },
    ],
  },
  {
    index: "02",
    title: "Intelligence & Memory",
    items: [
      { id: "intel", label: "Intel Feed", icon: Newspaper },
      { id: "weather", label: "Weather", icon: CloudRain },
      { id: "graph", label: "Neural Graph", icon: Network },
      { id: "council", label: "Council", icon: Scale },
    ],
  },
  {
    index: "03",
    title: "Operations & System",
    items: [
      { id: "vault", label: "Vault", icon: KeyRound },
      { id: "control", label: "Token & Ops", icon: Gauge },
      { id: "awareness", label: "Self-Model", icon: Cpu },
      { id: "capabilities", label: "Capabilities", icon: Blocks },
      { id: "bugbounty", label: "Bug Bounty", icon: Bug },
    ],
  },
];

const KNOWLEDGE_ITEMS: readonly {
  filter: KnowledgeFilter;
  label: string;
  countKey: "rules" | "edges" | "skills" | "dreams";
  icon: React.ComponentType<{ className?: string; strokeWidth?: number }>;
}[] = [
  { filter: "rules", label: "Hermes Rules", countKey: "rules", icon: BookOpen },
  { filter: "edges", label: "Causal Matrix", countKey: "edges", icon: Cpu },
  { filter: "skills", label: "Skills", countKey: "skills", icon: Wrench },
  { filter: "dreams", label: "Dreams", countKey: "dreams", icon: Moon },
];

function getNodeIcon(node: NodeInfo) {
  const lower = `${node.name} ${node.os} ${node.role}`.toLowerCase();
  if (lower.includes("vps") || lower.includes("server")) return Server;
  if (lower.includes("desktop") || lower.includes("windows")) return Monitor;
  if (lower.includes("phone") || lower.includes("infinix") || lower.includes("android")) {
    return Smartphone;
  }
  return Laptop;
}

function SidebarItemButton({
  active,
  collapsed,
  label,
  tooltipExtra,
  icon: Icon,
  trailing,
  onClick,
  isMobile = false,
}: {
  active: boolean;
  collapsed: boolean;
  label: string;
  tooltipExtra?: string;
  icon: React.ComponentType<{ className?: string; strokeWidth?: number }>;
  trailing?: React.ReactNode;
  onClick: () => void;
  isMobile?: boolean;
}) {
  const btn = (
    <button
      type="button"
      onClick={onClick}
      aria-current={active ? "page" : undefined}
      aria-label={collapsed ? label : undefined}
      className={cn(
        "group relative flex w-full items-center rounded-[6px] border-2 text-left font-display text-[13px] transition-all duration-100",
        isMobile ? "min-h-11 px-3" : "h-9 px-2.5",
        collapsed ? "justify-center px-0" : "gap-2.5",
        active
          ? "border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] font-bold text-[#17161f] shadow-[var(--shadow-memphis-xs)]"
          : "border-transparent font-medium text-[var(--text-secondary)] hover:border-[var(--border-default)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]",
      )}
    >
      <Icon
        className={cn(
          "size-4 shrink-0",
          active
            ? "text-[#17161f]"
            : "text-[var(--text-secondary)] group-hover:text-[var(--text-primary)]",
        )}
        strokeWidth={active ? 2.2 : 1.75}
      />
      {!collapsed && (
        <>
          <span className="min-w-0 flex-1 truncate">{label}</span>
          {trailing}
        </>
      )}
    </button>
  );

  if (collapsed) {
    return (
      <Tooltip>
        <TooltipTrigger asChild>{btn}</TooltipTrigger>
        <TooltipContent side="right">
          <div className="flex items-center gap-2">
            <span>{label}</span>
            {tooltipExtra && (
              <span className="font-mono-tabular text-[11px] text-[var(--text-secondary)]">
                {tooltipExtra}
              </span>
            )}
          </div>
        </TooltipContent>
      </Tooltip>
    );
  }

  return btn;
}

function SidebarContent({
  activeSurface,
  activeNodeName,
  knowledgeFilter,
  nodes,
  counts,
  protocol = DEFAULT_PROTOCOL,
  collapsed = false,
  intelBadge,
  reminderDueCount = 0,
  onSelectProtocol,
  onSelectSurface,
  onSelectNode,
  onSelectKnowledge,
  onOpenCommandPalette,
  closeIfMobile,
}: Omit<LeftRailProps, "mobileOpen" | "onCloseMobile"> & {
  closeIfMobile?: () => void;
}) {
  const [groupOpen, setGroupOpen] = React.useState<Record<string, boolean>>({
    Workspace: true,
    "Intelligence & Memory": true,
    "Operations & System": true,
  });
  const [nodesExpanded, setNodesExpanded] = React.useState(true);
  const [brainExpanded, setBrainExpanded] = React.useState(true);
  const isMobile = Boolean(closeIfMobile);

  // Enforce strictly ONE active item across the entire sidebar
  const isNodeSelected = Boolean(activeNodeName);
  const isKnowledgeActive =
    !isNodeSelected &&
    activeSurface === "graph" &&
    knowledgeFilter !== "all";
  const onlineCount = nodes.filter((n) => n.online).length;

  return (
    <ScrollArea className="min-h-0 flex-1">
      <div className={cn("flex flex-col gap-4 py-3.5", collapsed ? "px-2" : "px-3")}>
        {!collapsed && onOpenCommandPalette && (
          <button
            type="button"
            onClick={() => {
              closeIfMobile?.();
              onOpenCommandPalette();
            }}
            className="flex h-9 w-full items-center justify-between gap-2 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-inset)] px-2.5 text-xs font-medium text-[var(--text-secondary)] shadow-[var(--shadow-memphis-xs)] transition-all duration-100 hover:-translate-x-px hover:-translate-y-px hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
          >
            <span className="inline-flex items-center gap-2 truncate">
              <Search className="size-3.5 shrink-0 text-[var(--memphis-coral)]" strokeWidth={2} />
              <span className="truncate">Jump or search…</span>
            </span>
            <kbd className="rounded-[4px] border border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-1.5 py-0.5 font-mono-tabular text-[10px] font-semibold text-[var(--text-primary)]">
              ⌘K
            </kbd>
          </button>
        )}

        {/* Grouped Surfaces */}
        <div className="space-y-4">
          {SURFACE_GROUPS.map((group) => {
            const isOpen = collapsed || groupOpen[group.title] !== false;
            return (
              <section key={group.title} aria-label={group.title}>
                {!collapsed && (
                  <button
                    type="button"
                    onClick={() =>
                      setGroupOpen((prev) => ({
                        ...prev,
                        [group.title]: prev[group.title] === false,
                      }))
                    }
                    aria-expanded={isOpen}
                    className="mb-1.5 flex w-full items-center justify-between px-2.5 text-left transition-colors duration-150 hover:text-[var(--text-secondary)]"
                  >
                    <h2 className="flex items-center gap-1.5 font-mono text-[10.5px] font-medium uppercase tracking-[0.13em] text-[var(--text-muted)]">
                      <span className="text-[var(--editorial-warm)]/80">{group.index}</span>
                      <span>{group.title}</span>
                    </h2>
                    <ChevronDown
                      className={cn(
                        "size-3 text-[var(--text-muted)] transition-transform duration-150",
                        !isOpen && "-rotate-90",
                      )}
                      strokeWidth={1.5}
                    />
                  </button>
                )}
                {isOpen && (
                  <div className="space-y-0.5">
                    {group.items.map((item) => {
                      const active =
                        !isNodeSelected &&
                        !isKnowledgeActive &&
                        activeSurface === item.id;
                      return (
                        <SidebarItemButton
                          key={item.id}
                          active={active}
                          collapsed={collapsed}
                          label={item.label}
                          icon={item.icon}
                          isMobile={isMobile}
                          trailing={
                            item.id === "intel" && intelBadge ? (
                              <span className="inline-flex shrink-0 items-center gap-1.5 font-mono-tabular text-[11px] text-[var(--text-secondary)]">
                                {intelBadge.learning && (
                                  <span
                                    aria-hidden="true"
                                    className="size-1.5 animate-ping rounded-full bg-[var(--accent-signal)]"
                                  />
                                )}
                                <span>{intelBadge.count}</span>
                              </span>
                            ) : item.id === "reminders" && reminderDueCount > 0 ? (
                              <span className="inline-flex min-w-[18px] shrink-0 items-center justify-center rounded-[4px] border border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)] px-1 font-mono-tabular text-[10px] font-bold text-white">
                                {reminderDueCount}
                              </span>
                            ) : undefined
                          }
                          onClick={() => {
                            onSelectSurface(item.id);
                            closeIfMobile?.();
                          }}
                        />
                      );
                    })}
                  </div>
                )}
              </section>
            );
          })}
        </div>

        {/* Tailnet Nodes (collapsible) */}
        <section
          aria-label="Tailnet Nodes"
          className="border-t border-[var(--border-subtle)] pt-4"
        >
          {!collapsed && (
            <button
              type="button"
              onClick={() => setNodesExpanded((prev) => !prev)}
              aria-expanded={nodesExpanded}
              className="mb-1.5 flex w-full items-center justify-between px-2.5 text-xs font-medium text-[var(--text-muted)] transition-colors duration-150 hover:text-[var(--text-secondary)]"
            >
              <span>Tailnet Nodes</span>
              <span className="flex items-center gap-1.5">
                <span className="font-mono-tabular text-[11px] text-[var(--text-secondary)]">
                  {onlineCount}/{nodes.length}
                </span>
                <ChevronDown
                  className={cn(
                    "size-3.5 transition-transform duration-150",
                    !nodesExpanded && "-rotate-90",
                  )}
                  strokeWidth={1.5}
                />
              </span>
            </button>
          )}

          {(collapsed || nodesExpanded) && (
            <div className="space-y-0.5">
              {nodes.length > 0 ? (
                nodes.map((node) => {
                  const Icon = getNodeIcon(node);
                  const active = activeNodeName === node.name;
                  const statusLabel = node.online ? "Online" : "Offline";
                  return (
                    <SidebarItemButton
                      key={node.name}
                      active={active}
                      collapsed={collapsed}
                      label={node.name}
                      tooltipExtra={statusLabel}
                      icon={Icon}
                      isMobile={isMobile}
                      trailing={
                        <span
                          className={cn(
                            "inline-flex shrink-0 items-center gap-1.5 rounded-md px-1.5 py-0.5 text-[11px] font-medium",
                            node.online
                              ? "bg-[var(--status-success-bg)] text-[var(--status-success-text)]"
                              : "bg-[var(--surface-2)] text-[var(--text-muted)]",
                          )}
                        >
                          <span
                            aria-hidden="true"
                            className={cn(
                              "size-1.5 rounded-full",
                              node.online
                                ? "bg-[var(--status-success)]"
                                : "bg-[var(--text-muted)]",
                            )}
                          />
                          <span>{statusLabel}</span>
                        </span>
                      }
                      onClick={() => {
                        onSelectNode(node.name);
                        closeIfMobile?.();
                      }}
                    />
                  );
                })
              ) : (
                !collapsed && (
                  <p className="px-2.5 py-1.5 text-xs text-[var(--text-muted)]">
                    No nodes detected
                  </p>
                )
              )}
            </div>
          )}
        </section>

        {/* Brain & Skills (collapsible) */}
        <section
          aria-label="Brain & Skills"
          className="border-t border-[var(--border-subtle)] pt-4"
        >
          {!collapsed && (
            <button
              type="button"
              onClick={() => setBrainExpanded((prev) => !prev)}
              aria-expanded={brainExpanded}
              className="mb-1.5 flex w-full items-center justify-between px-2.5 text-xs font-medium text-[var(--text-muted)] transition-colors duration-150 hover:text-[var(--text-secondary)]"
            >
              <span>Brain &amp; Skills</span>
              <ChevronDown
                className={cn(
                  "size-3.5 transition-transform duration-150",
                  !brainExpanded && "-rotate-90",
                )}
                strokeWidth={1.5}
              />
            </button>
          )}

          {(collapsed || brainExpanded) && (
            <div className="space-y-0.5">
              {KNOWLEDGE_ITEMS.map((item) => {
                const count = counts[item.countKey];
                const active =
                  isKnowledgeActive && knowledgeFilter === item.filter;
                return (
                  <SidebarItemButton
                    key={item.filter}
                    active={active}
                    collapsed={collapsed}
                    label={item.label}
                    tooltipExtra={String(count)}
                    icon={item.icon}
                    isMobile={isMobile}
                    trailing={
                      <span className="rounded-md bg-[var(--surface-2)] px-1.5 py-0.5 font-mono-tabular text-[11px] text-[var(--text-secondary)]">
                        {count}
                      </span>
                    }
                    onClick={() => {
                      onSelectKnowledge(item.filter);
                      closeIfMobile?.();
                    }}
                  />
                );
              })}
            </div>
          )}
        </section>

        {/* Mobile-only Protocol Switcher inside Sheet */}
        {isMobile && (
          <section
            aria-label="Protocol mode"
            className="border-t border-[var(--border-subtle)] pt-4 md:hidden"
          >
            <h2 className="mb-2 px-2.5 text-xs font-medium text-[var(--text-muted)]">
              Protocol
            </h2>
            <div
              role="group"
              aria-label="Mobile protocol mode"
              className="grid grid-cols-2 gap-1.5 px-1"
            >
              {PROTOCOL_MODES.map((mode) => {
                const isActive = protocol.mode === mode;
                const Icon = PROTOCOL_ICONS[mode];
                return (
                  <button
                    key={mode}
                    type="button"
                    aria-pressed={isActive}
                    onClick={() => {
                      onSelectProtocol?.(mode);
                      closeIfMobile?.();
                    }}
                    className={cn(
                      "inline-flex min-h-11 items-center gap-2 rounded-lg border px-2.5 text-[13px] transition-colors duration-150",
                      isActive
                        ? "border-[var(--accent-signal)]/40 bg-[var(--accent-muted)] font-medium text-[var(--text-primary)]"
                        : "border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                    )}
                  >
                    <Icon className="size-3.5 shrink-0" strokeWidth={1.5} />
                    <span className="truncate">{PROTOCOL_META[mode].label}</span>
                  </button>
                );
              })}
            </div>
          </section>
        )}
      </div>
    </ScrollArea>
  );
}

export function LeftRail({
  activeSurface,
  activeNodeName,
  knowledgeFilter,
  nodes,
  counts,
  protocol = DEFAULT_PROTOCOL,
  collapsed = false,
  intelBadge,
  reminderDueCount = 0,
  onSelectProtocol,
  onSelectSurface,
  onSelectNode,
  onSelectKnowledge,
  onOpenCommandPalette,
  mobileOpen,
  onCloseMobile,
}: LeftRailProps) {
  return (
    <>
      {/* Desktop Collapsible Sidebar (256px expanded / 64px icon-only) */}
      <motion.aside
        aria-label="Primary navigation"
        initial={false}
        animate={{ width: collapsed ? 64 : 256 }}
        transition={{ duration: 0.2, ease: "easeOut" }}
        className="hidden h-full shrink-0 flex-col border-r-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] md:flex"
      >
        <div
          className={cn(
            "flex h-14 shrink-0 items-center border-b-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)]/70",
            collapsed ? "justify-center px-2" : "justify-between gap-2.5 px-4",
          )}
        >
          <button
            type="button"
            onClick={() => onSelectSurface("chat")}
            aria-label="AOI home"
            className="flex min-w-0 items-center gap-2.5 rounded-lg text-left transition-colors duration-150 hover:text-[var(--text-primary)]"
          >
            <span className="flex size-8 shrink-0 items-center justify-center rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-teal)] text-[#171717] shadow-[var(--shadow-memphis-xs)]">
              <Sparkles className="size-4" strokeWidth={2.2} />
            </span>
            {!collapsed && (
              <span className="flex min-w-0 flex-col">
                <span className="truncate font-editorial text-xl leading-none tracking-tight text-[var(--text-primary)]">
                  AOI
                </span>
                <span className="truncate font-mono text-[9.5px] font-semibold uppercase tracking-[0.14em] text-[var(--text-secondary)]">
                  Personal OS
                </span>
              </span>
            )}
          </button>
          {!collapsed && (
            <span className="rounded-[4px] border-[1.5px] border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)] px-1.5 py-0.5 font-mono text-[10px] font-bold uppercase text-white shadow-[2px_2px_0_var(--memphis-shadow)]">
              v2
            </span>
          )}
        </div>

        <SidebarContent
          activeSurface={activeSurface}
          activeNodeName={activeNodeName}
          knowledgeFilter={knowledgeFilter}
          nodes={nodes}
          counts={counts}
          protocol={protocol}
          collapsed={collapsed}
          intelBadge={intelBadge}
          reminderDueCount={reminderDueCount}
          onSelectProtocol={onSelectProtocol}
          onSelectSurface={onSelectSurface}
          onSelectNode={onSelectNode}
          onSelectKnowledge={onSelectKnowledge}
          onOpenCommandPalette={onOpenCommandPalette}
        />
      </motion.aside>

      {/* Mobile Off-Canvas Sheet */}
      <Sheet open={mobileOpen} onOpenChange={(open) => !open && onCloseMobile()}>
        <SheetContent side="left" title="AOI">
          <SidebarContent
            activeSurface={activeSurface}
            activeNodeName={activeNodeName}
            knowledgeFilter={knowledgeFilter}
            nodes={nodes}
            counts={counts}
            protocol={protocol}
            collapsed={false}
            intelBadge={intelBadge}
            reminderDueCount={reminderDueCount}
            onSelectProtocol={onSelectProtocol}
            onSelectSurface={onSelectSurface}
            onSelectNode={onSelectNode}
            onSelectKnowledge={onSelectKnowledge}
            onOpenCommandPalette={onOpenCommandPalette}
            closeIfMobile={onCloseMobile}
          />
        </SheetContent>
      </Sheet>
    </>
  );
}

export default LeftRail;
