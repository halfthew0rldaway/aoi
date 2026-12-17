import * as React from "react";
import {
  LayoutDashboard,
  Menu,
  Network,
  Newspaper,
  Sparkles,
} from "lucide-react";

import { cn } from "@/lib/utils";
import type { ActiveSurface } from "@/types/nexus";

export interface MobileBottomNavProps {
  activeSurface: ActiveSurface;
  onSelectSurface: (surface: ActiveSurface) => void;
  onOpenDrawer: () => void;
}

const PRIMARY_ITEMS: readonly {
  id: ActiveSurface;
  label: string;
  icon: React.ComponentType<{ className?: string; strokeWidth?: number }>;
}[] = [
  { id: "chat", label: "Friday", icon: Sparkles },
  { id: "situation", label: "Situation", icon: LayoutDashboard },
  { id: "intel", label: "Intel", icon: Newspaper },
  { id: "graph", label: "Graph", icon: Network },
];

/**
 * Persistent mobile bottom navigation dock (< md).
 * Ensures primary workspaces are one tap away without burying navigation inside a drawer.
 */
export function MobileBottomNav({
  activeSurface,
  onSelectSurface,
  onOpenDrawer,
}: MobileBottomNavProps) {
  const isSecondaryActive = !PRIMARY_ITEMS.some((item) => item.id === activeSurface);

  return (
    <nav
      aria-label="Mobile quick navigation"
      className="safe-area-inset flex shrink-0 items-center justify-around border-t-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-1.5 py-1.5 md:hidden"
    >
      {PRIMARY_ITEMS.map((item) => {
        const Icon = item.icon;
        const active = activeSurface === item.id;
        return (
          <button
            key={item.id}
            type="button"
            onClick={() => onSelectSurface(item.id)}
            aria-label={`Open ${item.label} (mobile)`}
            aria-current={active ? "page" : undefined}
            className={cn(
              "relative flex min-h-11 min-w-[60px] flex-col items-center justify-center gap-0.5 rounded-[6px] border-2 px-2 py-1 font-display text-[10.5px] transition-all duration-100",
              active
                ? "border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] font-bold text-[#17161f] shadow-[2px_2px_0_var(--memphis-shadow)]"
                : "border-transparent font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
            )}
          >
            <Icon
              className={cn(
                "size-4",
                active ? "text-[#17161f]" : "text-[var(--text-muted)]",
              )}
              strokeWidth={active ? 2.2 : 1.75}
            />
            <span className="truncate">{item.label}</span>
          </button>
        );
      })}

      <button
        type="button"
        onClick={onOpenDrawer}
        aria-label="More workspaces"
        className={cn(
          "relative flex min-h-11 min-w-[60px] flex-col items-center justify-center gap-0.5 rounded-[6px] border-2 px-2 py-1 font-display text-[10.5px] transition-all duration-100",
          isSecondaryActive
            ? "border-[var(--memphis-ink-border)] bg-[var(--memphis-teal)] font-bold text-[#17161f] shadow-[2px_2px_0_var(--memphis-shadow)]"
            : "border-transparent font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
        )}
      >
        <Menu
          className={cn(
            "size-4",
            isSecondaryActive ? "text-[#17161f]" : "text-[var(--text-muted)]",
          )}
          strokeWidth={isSecondaryActive ? 2.2 : 1.75}
        />
        <span>More</span>
      </button>
    </nav>
  );
}

export default MobileBottomNav;
