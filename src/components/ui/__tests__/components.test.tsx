import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { TreeNav, type TreeNavItem } from "@/components/ui/tree-nav";
import {
  OrbBreathing,
  OrbComposing,
  OrbConnecting,
  OrbListening,
  OrbSearching,
  OrbShaping,
  OrbSolving,
  OrbWeaving,
  OrbWorking,
  THINKING_ORBS,
  ThinkingOrb,
} from "@/components/ui/thinking-orb";

function mockMatchMedia(reducedMotion = false) {
  const listeners = new Set<(event: MediaQueryListEvent) => void>();
  const stub = vi.fn().mockImplementation((query: string) => ({
    matches:
      query === "(prefers-reduced-motion: reduce)" ? reducedMotion : false,
    media: query,
    onchange: null,
    addListener: vi.fn((cb: (event: MediaQueryListEvent) => void) =>
      listeners.add(cb),
    ),
    removeListener: vi.fn((cb: (event: MediaQueryListEvent) => void) =>
      listeners.delete(cb),
    ),
    addEventListener: vi.fn(
      (_: string, cb: (event: MediaQueryListEvent) => void) =>
        listeners.add(cb),
    ),
    removeEventListener: vi.fn(
      (_: string, cb: (event: MediaQueryListEvent) => void) =>
        listeners.delete(cb),
    ),
    dispatchEvent: vi.fn(),
  }));
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    configurable: true,
    value: stub,
  });
  return stub;
}

class ResizeObserverMock {
  observe = vi.fn();
  unobserve = vi.fn();
  disconnect = vi.fn();
}

describe("TreeNav", () => {
  beforeEach(() => {
    mockMatchMedia(false);
    Object.defineProperty(globalThis, "ResizeObserver", {
      writable: true,
      configurable: true,
      value: ResizeObserverMock,
    });
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  const items: TreeNavItem[] = [
    { label: "Situation", href: "#situation" },
    { label: "Neural Graph", href: "#graph", badge: "42" },
    { label: "External Docs", href: "https://example.com", external: true },
  ];

  it("marks activeHref with aria-current='page', renders badges, and invokes onSelect", () => {
    const onSelect = vi.fn((_item: TreeNavItem, e: React.MouseEvent) => {
      e.preventDefault();
    });

    render(
      <TreeNav items={items} activeHref="#graph" onSelect={onSelect} />,
    );

    const activeLink = screen.getByRole("link", { name: /Neural Graph/i });
    expect(activeLink).toHaveAttribute("aria-current", "page");
    expect(screen.getByText("42")).toBeInTheDocument();

    const situationLink = screen.getByRole("link", { name: "Situation" });
    expect(situationLink).not.toHaveAttribute("aria-current");

    const externalLink = screen.getByRole("link", { name: "External Docs" });
    expect(externalLink).toHaveAttribute("target", "_blank");
    expect(externalLink).toHaveAttribute("rel", "noreferrer");

    fireEvent.click(situationLink);
    expect(onSelect).toHaveBeenCalledTimes(1);
    expect(onSelect.mock.calls[0]?.[0]).toEqual(items[0]);
  });
});

describe("ThinkingOrb & 9 point-cloud variants", () => {
  beforeEach(() => {
    mockMatchMedia(false);
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("renders a canvas for all 9 THINKING_ORBS variants with accurate aria-label and cancels rAF on unmount", () => {
    const rafSpy = vi
      .spyOn(window, "requestAnimationFrame")
      .mockImplementation(() => 101);
    const cafSpy = vi
      .spyOn(window, "cancelAnimationFrame")
      .mockImplementation(() => {});

    expect(THINKING_ORBS).toHaveLength(9);

    for (const orb of THINKING_ORBS) {
      const { container, unmount } = render(
        <ThinkingOrb variant={orb.variant} size={80} surface="dark" />,
      );

      const canvas = container.querySelector("canvas");
      expect(canvas).not.toBeNull();
      expect(canvas).toHaveAttribute("aria-label", orb.caption);
      expect(canvas).toHaveStyle({ width: "80px", height: "80px" });

      unmount();
    }

    expect(rafSpy).toHaveBeenCalledTimes(9);
    expect(cafSpy).toHaveBeenCalledTimes(9);
    expect(cafSpy).toHaveBeenCalledWith(101);
  });

  it("draws crisp monochrome frames without shadowBlur when a 2D context exists", () => {
    const ctxStub = {
      clearRect: vi.fn(),
      beginPath: vi.fn(),
      arc: vi.fn(),
      fill: vi.fn(),
      stroke: vi.fn(),
      moveTo: vi.fn(),
      lineTo: vi.fn(),
      setTransform: vi.fn(),
      save: vi.fn(),
      restore: vi.fn(),
      fillStyle: "",
      strokeStyle: "",
      lineWidth: 1,
      shadowBlur: 0,
    };

    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(
      ctxStub as unknown as CanvasRenderingContext2D,
    );

    for (const orb of THINKING_ORBS) {
      ctxStub.clearRect.mockClear();
      ctxStub.arc.mockClear();

      const { unmount } = render(
        <ThinkingOrb variant={orb.mode} playback="pause" size={64} />,
      );

      expect(ctxStub.clearRect).toHaveBeenCalled();
      expect(ctxStub.arc).toHaveBeenCalled();
      expect(ctxStub.shadowBlur).toBe(0);
      unmount();
    }
  });

  it("renders optional caption only when showCaption is true and supports custom caption override", () => {
    const { rerender } = render(
      <ThinkingOrb variant="working" caption="Core Mood" />,
    );
    expect(screen.getByLabelText("Core Mood")).toBeInTheDocument();
    expect(screen.queryByText("Core Mood")).toBeNull();

    rerender(
      <ThinkingOrb variant="working" caption="Core Mood" showCaption />,
    );
    expect(screen.getByText("Core Mood")).toBeInTheDocument();
  });

  it("exports all 9 named Orb* components and adapts monochrome RGB palette for dark vs light surface", () => {
    const fillStyles: string[] = [];
    const ctxStub = {
      clearRect: vi.fn(),
      beginPath: vi.fn(),
      arc: vi.fn(),
      fill: vi.fn(() => {
        fillStyles.push(ctxStub.fillStyle);
      }),
      stroke: vi.fn(),
      moveTo: vi.fn(),
      lineTo: vi.fn(),
      setTransform: vi.fn(),
      fillStyle: "",
      strokeStyle: "",
      lineWidth: 1,
      shadowBlur: 0,
      shadowColor: "",
    };

    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(
      ctxStub as unknown as CanvasRenderingContext2D,
    );

    const orbEntries = [
      { Component: OrbWorking, label: "Working" },
      { Component: OrbSearching, label: "Searching" },
      { Component: OrbSolving, label: "Solving" },
      { Component: OrbListening, label: "Listening" },
      { Component: OrbConnecting, label: "Connecting" },
      { Component: OrbWeaving, label: "Weaving" },
      { Component: OrbComposing, label: "Composing" },
      { Component: OrbBreathing, label: "Thinking" },
      { Component: OrbShaping, label: "Shaping" },
    ];

    for (const { Component, label } of orbEntries) {
      const { unmount } = render(
        <Component playback="pause" surface="dark" size={48} />,
      );
      expect(screen.getByLabelText(label)).toBeInTheDocument();
      unmount();
    }

    expect(
      fillStyles.some(
        (s) => s.includes("237, 237, 236") || s.includes("142, 142, 147"),
      ),
    ).toBe(true);

    fillStyles.length = 0;
    const { unmount } = render(
      <OrbWorking playback="pause" surface="light" size={48} />,
    );
    expect(
      fillStyles.some(
        (s) => s.includes("24, 24, 27") || s.includes("113, 113, 122"),
      ),
    ).toBe(true);
    unmount();
  });
});

describe("OrbConnecting pause and reduced-motion behavior", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("does not schedule requestAnimationFrame loops when playback='pause'", () => {
    mockMatchMedia(false);
    const rafSpy = vi
      .spyOn(window, "requestAnimationFrame")
      .mockImplementation(() => 1);
    const clearRect = vi.fn();
    const arc = vi.fn();

    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
      clearRect,
      beginPath: vi.fn(),
      arc,
      fill: vi.fn(),
      stroke: vi.fn(),
      moveTo: vi.fn(),
      lineTo: vi.fn(),
      setTransform: vi.fn(),
      fillStyle: "",
      strokeStyle: "",
      lineWidth: 1,
      shadowBlur: 0,
    } as unknown as CanvasRenderingContext2D);

    render(<OrbConnecting playback="pause" size={72} surface="dark" />);

    expect(rafSpy).not.toHaveBeenCalled();
    expect(clearRect).toHaveBeenCalledTimes(1);
    expect(arc).toHaveBeenCalled();
  });

  it("renders a single static frame without rAF loops when prefers-reduced-motion: reduce is active", () => {
    mockMatchMedia(true);
    const rafSpy = vi
      .spyOn(window, "requestAnimationFrame")
      .mockImplementation(() => 1);
    const clearRect = vi.fn();
    const arc = vi.fn();

    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
      clearRect,
      beginPath: vi.fn(),
      arc,
      fill: vi.fn(),
      stroke: vi.fn(),
      moveTo: vi.fn(),
      lineTo: vi.fn(),
      setTransform: vi.fn(),
      fillStyle: "",
      strokeStyle: "",
      lineWidth: 1,
      shadowBlur: 0,
    } as unknown as CanvasRenderingContext2D);

    render(<OrbConnecting playback="play" size={72} surface="light" />);

    expect(rafSpy).not.toHaveBeenCalled();
    expect(clearRect).toHaveBeenCalledTimes(1);
    expect(arc).toHaveBeenCalled();
  });
});
