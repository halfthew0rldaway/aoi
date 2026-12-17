import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { CommandPalette } from "@/components/shell/CommandPalette";
import { TopBar } from "@/components/shell/TopBar";
import { TooltipProvider } from "@/components/ui/tooltip";
import {
  THEME_STORAGE_KEY,
  ThemeProvider,
  useTheme,
} from "@/contexts/ThemeContext";
import type { HealthStatus, ProtocolState } from "@/types/nexus";

const BASE_PROTOCOL: ProtocolState = {
  mode: "normal",
  title: "Normal Operations",
};

const LIVE_HEALTH: HealthStatus = {
  ok: true,
  mode: "live",
  workspace: "/opt/aoi",
  db_ok: true,
  pocketdock_reachable: true,
  auth_required: false,
};

function ThemeProbe() {
  const { theme, resolvedTheme, setTheme, toggleTheme } = useTheme();
  return (
    <div>
      <span data-testid="theme-pref">{theme}</span>
      <span data-testid="theme-resolved">{resolvedTheme}</span>
      <button type="button" onClick={() => setTheme("light")}>
        Set Light
      </button>
      <button type="button" onClick={() => setTheme("dark")}>
        Set Dark
      </button>
      <button type="button" onClick={() => setTheme("system")}>
        Set System
      </button>
      <button type="button" onClick={toggleTheme}>
        Toggle Theme
      </button>
    </div>
  );
}

describe("AOI Theme System (Dark Mode & Bright Mode)", () => {
  beforeEach(() => {
    window.localStorage.removeItem(THEME_STORAGE_KEY);
    document.documentElement.classList.remove("dark", "light", "theme-transitioning");
    document.documentElement.removeAttribute("data-theme");
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("initializes in dark mode by default, switches to bright mode, persists preference, and restores on remount", () => {
    const { unmount } = render(
      <ThemeProvider>
        <ThemeProbe />
      </ThemeProvider>,
    );

    expect(screen.getByTestId("theme-pref")).toHaveTextContent("dark");
    expect(screen.getByTestId("theme-resolved")).toHaveTextContent("dark");
    expect(document.documentElement).toHaveClass("dark");
    expect(document.documentElement).toHaveAttribute("data-theme", "dark");

    fireEvent.click(screen.getByRole("button", { name: "Set Light" }));
    expect(screen.getByTestId("theme-pref")).toHaveTextContent("light");
    expect(screen.getByTestId("theme-resolved")).toHaveTextContent("light");
    expect(document.documentElement).toHaveClass("light");
    expect(document.documentElement).not.toHaveClass("dark");
    expect(document.documentElement).toHaveAttribute("data-theme", "light");
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("light");

    unmount();

    render(
      <ThemeProvider>
        <ThemeProbe />
      </ThemeProvider>,
    );
    expect(screen.getByTestId("theme-pref")).toHaveTextContent("light");
    expect(screen.getByTestId("theme-resolved")).toHaveTextContent("light");
    expect(document.documentElement).toHaveClass("light");
  });

  it("resolves system preference from prefers-color-scheme", () => {
    const originalMatchMedia = window.matchMedia;
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      configurable: true,
      value: vi.fn((query: string) => ({
        matches: query === "(prefers-color-scheme: light)",
        media: query,
        onchange: null,
        addListener: vi.fn(),
        removeListener: vi.fn(),
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        dispatchEvent: vi.fn(),
      })),
    });

    try {
      render(
        <ThemeProvider>
          <ThemeProbe />
        </ThemeProvider>,
      );

      fireEvent.click(screen.getByRole("button", { name: "Set System" }));
      expect(screen.getByTestId("theme-pref")).toHaveTextContent("system");
      expect(screen.getByTestId("theme-resolved")).toHaveTextContent("light");
      expect(document.documentElement).toHaveClass("light");
    } finally {
      Object.defineProperty(window, "matchMedia", {
        writable: true,
        configurable: true,
        value: originalMatchMedia,
      });
    }
  });

  it("switches between Dark Mode and Bright Mode via TopBar dropdown", async () => {
    const user = userEvent.setup();
    render(
      <ThemeProvider>
        <TooltipProvider>
          <TopBar
            health={LIVE_HEALTH}
            protocol={BASE_PROTOCOL}
            activeSurface="chat"
            onSelectSurface={vi.fn()}
            onSelectProtocol={vi.fn()}
            onOpenCommandPalette={vi.fn()}
            onOpenMobileNav={vi.fn()}
          />
        </TooltipProvider>
      </ThemeProvider>,
    );

    const trigger = screen.getByRole("button", { name: /Theme: Dark Mode/i });
    await user.click(trigger);

    await waitFor(() => {
      expect(screen.getByText("Bright Mode")).toBeInTheDocument();
    });
    await user.click(screen.getByText("Bright Mode"));

    expect(document.documentElement).toHaveClass("light");
    expect(document.documentElement).toHaveAttribute("data-theme", "light");
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("light");
  });

  it("exposes theme switching actions inside CommandPalette", () => {
    const onClose = vi.fn();
    render(
      <ThemeProvider>
        <CommandPalette
          open={true}
          onClose={onClose}
          nodes={[]}
          rules={[]}
          onSelectSurface={vi.fn()}
          onSelectNode={vi.fn()}
          onRunDoctorHeal={vi.fn()}
        />
      </ThemeProvider>,
    );

    fireEvent.click(screen.getByRole("button", { name: /Switch to Bright Mode/i }));
    expect(document.documentElement).toHaveClass("light");
    expect(onClose).toHaveBeenCalled();
  });
});
