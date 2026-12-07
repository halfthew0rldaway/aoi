import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  AdvancedMediaLightbox,
  type LightboxMediaItem,
} from "@/components/media/AdvancedMediaLightbox";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const SAMPLE_ITEMS: LightboxMediaItem[] = [
  {
    id: "m1",
    url: "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
    name: "dota-hud.png",
    mimeType: "image/png",
    sizeBytes: 42_000,
  },
  {
    id: "m2",
    url: "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII=",
    name: "scoreboard.png",
    mimeType: "image/png",
    sizeBytes: 88_000,
  },
];

describe("AdvancedMediaLightbox", () => {
  it("supports zoom, rotate, reset, gallery navigation, and crop mode toggle", () => {
    const onSelectMedia = vi.fn();
    const onClose = vi.fn();
    const onInspectCrop = vi.fn();

    render(
      <AdvancedMediaLightbox
        media={SAMPLE_ITEMS[0]}
        gallery={SAMPLE_ITEMS}
        onSelectMedia={onSelectMedia}
        onClose={onClose}
        onInspectCrop={onInspectCrop}
      />,
    );

    expect(screen.getByRole("dialog", { name: /Preview dota-hud\.png/i })).toBeInTheDocument();
    expect(screen.getByText("100%")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    expect(screen.getByText("125%")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Rotate image" }));
    expect(screen.getByRole("button", { name: /Reset view/i })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Reset zoom" }));
    expect(screen.getByText("100%")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Next media" }));
    expect(onSelectMedia).toHaveBeenCalledWith(SAMPLE_ITEMS[1]);

    fireEvent.click(screen.getByRole("button", { name: /Crop region for Friday/i }));
    expect(
      screen.getByText(/Drag a box over any icon, item, or detail/i),
    ).toBeInTheDocument();

    // Escape exits crop mode first without closing the modal
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).not.toHaveBeenCalled();

    // Second Escape closes the lightbox
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("renders playback speed controls for video attachments", () => {
    render(
      <AdvancedMediaLightbox
        media={{
          id: "v1",
          url: "blob:https://example.test/clip.mp4",
          name: "replay.mp4",
          mimeType: "video/mp4",
          sizeBytes: 2_500_000,
        }}
        onClose={vi.fn()}
      />,
    );

    expect(screen.getByRole("button", { name: "1.5x" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "2x" })).toBeInTheDocument();
  });
});
