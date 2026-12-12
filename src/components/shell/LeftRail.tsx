import * as React from "react";
import { motion } from "motion/react";
import {
  Blocks,
  BookOpen,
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
  onSelectProtocol?: (mode: ProtocolMode) => void;
  onSelectSurface: (s: ActiveSurface) => void;
  onSelectNode: (name: string) => void;
  onSelectKnowledge: (k: KnowledgeFilter) => void;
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
  title: string;
  items: readonly {
    id: ActiveSurface;
    label: string;
    icon: React.ComponentType<{ className?: string; strokeWidth?: number }>;
  }[];
}[] = [
  {
    title: "Workspace",
    items: [
      { id: "chat", label: "Friday", icon: Sparkles },
      { id: "situation", label: "Situation", icon: LayoutDashboard },
      { id: "drive", label: "Google Drive", icon: HardDrive },
      { id: "beam", label: "Beam", icon: Radio },
    ],
  },
  {
    title: "Intelligence & Memory",
    items: [
      { id: "intel", label: "Intel Feed", icon: Newspaper },
      { id: "weather", label: "Weather", icon: CloudRain },
      { id: "graph", label: "Neural Graph", icon: Network },
      { id: "council", label: "Council", icon: Scale },
    ],
  },
  {
    title: "Operations & System",
    items: [
      { id: "vault", label: "Vault", icon: KeyRound },
      { id: "control", label: "Token & Ops", icon: Gauge },
      { id: "awareness", label: "Self-Model", icon: Cpu },
      { id: "capabilities", label: "Capabilities", icon: Blocks },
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
        "group relative flex w-full items-center rounded-lg text-left text-[13px] transition-colors duration-150",
        isMobile ? "min-h-11 px-3" : "h-9 px-2.5",
        collapsed ? "justify-center px-0" : "gap-2.5",
        active
          ? "bg-[var(--surface-3)] font-medium text-[var(--text-primary)]"
          : "font-normal text-[var(--text-secondary)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]",
      )}
    >
      {active && !collapsed && (
        <motion.span
          layoutId={isMobile ? "mobile-nav-accent" : "desktop-nav-accent"}
          transition={{ duration: 0.18, ease: "easeOut" }}
          aria-hidden="true"
          className="absolute inset-y-1.5 left-0 w-0.5 rounded-full bg-[var(--accent-signal)]"
        />
      )}
      <Icon
        className={cn(
          "size-4 shrink-0",
          active
            ? "text-[var(--accent-soft)]"
            : "text-[var(--text-secondary)] group-hover:text-[var(--text-primary)]",
        )}
        strokeWidth={1.5}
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
  onSelectProtocol,
  onSelectSurface,
  onSelectNode,
  onSelectKnowledge,
  closeIfMobile,
}: Omit<LeftRailProps, "mobileOpen" | "onCloseMobile"> & {
  closeIfMobile?: () => void;
}) {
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
      <div className={cn("flex flex-col gap-5 py-4", collapsed ? "px-2" : "px-3")}>
        {/* Grouped Surfaces */}
        <div className="space-y-4">
          {SURFACE_GROUPS.map((group) => (
            <section key={group.title} aria-label={group.title}>
              {!collapsed && (
                <h2 className="mb-1.5 px-2.5 text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                  {group.title}
                </h2>
              )}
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
            </section>
          ))}
        </div>

        {/* Tailnet Nodes (collapsible) */}
        <section
          aria-label="Tailnet Nodes"
          className="border-t border-white/[0.08] pt-4"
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
                              ? "bg-[var(--status-success-bg)] text-[#4ade80]"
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
          className="border-t border-white/[0.08] pt-4"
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
            className="border-t border-white/[0.08] pt-4 md:hidden"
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
                        : "border-white/[0.08] bg-[var(--bg-base)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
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
  onSelectProtocol,
  onSelectSurface,
  onSelectNode,
  onSelectKnowledge,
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
        className="hidden h-full shrink-0 flex-col border-r border-white/[0.08] bg-[var(--surface-1)] md:flex"
      >
        <div
          className={cn(
            "flex h-14 shrink-0 items-center border-b border-white/[0.08]",
            collapsed ? "justify-center px-2" : "gap-2.5 px-4",
          )}
        >
          <button
            type="button"
            onClick={() => onSelectSurface("chat")}
            aria-label="AOI home"
            className="flex min-w-0 items-center gap-2.5 rounded-lg text-left transition-colors duration-150 hover:text-white"
          >
            <span className="flex size-7 shrink-0 items-center justify-center rounded-lg border border-white/[0.12] bg-[var(--surface-2)] text-[var(--text-primary)]">
              <Sparkles className="size-3.5" strokeWidth={1.5} />
            </span>
            {!collapsed && (
              <span className="truncate font-mono text-xs font-semibold tracking-wider text-[var(--text-primary)]">
                AOI
              </span>
            )}
          </button>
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
          onSelectProtocol={onSelectProtocol}
          onSelectSurface={onSelectSurface}
          onSelectNode={onSelectNode}
          onSelectKnowledge={onSelectKnowledge}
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
            onSelectProtocol={onSelectProtocol}
            onSelectSurface={onSelectSurface}
            onSelectNode={onSelectNode}
            onSelectKnowledge={onSelectKnowledge}
            closeIfMobile={onCloseMobile}
          />
        </SheetContent>
      </Sheet>
    </>
  );
}

export default LeftRail;
