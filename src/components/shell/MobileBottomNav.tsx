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
      className="safe-area-inset flex shrink-0 items-center justify-around border-t border-[var(--border-subtle)] bg-[var(--surface-1)]/95 px-1.5 py-1 md:hidden"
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
              "relative flex min-h-11 min-w-[58px] flex-col items-center justify-center gap-0.5 rounded-lg px-2 py-1 text-[10.5px] transition-colors duration-150",
              active
                ? "font-medium text-[var(--text-primary)]"
                : "text-[var(--text-muted)] hover:text-[var(--text-secondary)]",
            )}
          >
            {active && (
              <span
                aria-hidden="true"
                className="absolute top-0.5 h-[2px] w-5 rounded-full bg-[var(--editorial-warm)]"
              />
            )}
            <Icon
              className={cn(
                "size-4",
                active ? "text-[var(--accent-soft)]" : "text-[var(--text-muted)]",
              )}
              strokeWidth={active ? 1.8 : 1.5}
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
          "relative flex min-h-11 min-w-[58px] flex-col items-center justify-center gap-0.5 rounded-lg px-2 py-1 text-[10.5px] transition-colors duration-150",
          isSecondaryActive
            ? "font-medium text-[var(--text-primary)]"
            : "text-[var(--text-muted)] hover:text-[var(--text-secondary)]",
        )}
      >
        {isSecondaryActive && (
          <span
            aria-hidden="true"
            className="absolute top-0.5 h-[2px] w-5 rounded-full bg-[var(--editorial-warm)]"
          />
        )}
        <Menu
          className={cn(
            "size-4",
            isSecondaryActive ? "text-[var(--accent-soft)]" : "text-[var(--text-muted)]",
          )}
          strokeWidth={1.6}
        />
        <span>More</span>
      </button>
    </nav>
  );
}

export default MobileBottomNav;
