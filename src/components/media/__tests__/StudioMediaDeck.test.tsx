import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { StudioMediaDeck } from "@/components/media/StudioMediaDeck";
import { parseMediaEmbedUrl } from "@/lib/media-embed";

afterEach(() => {
  cleanup();
  window.localStorage.clear();
});

describe("StudioMediaDeck & YouTube Playlist support", () => {
  it("parses YouTube playlist URLs and Spotify playlists cleanly", () => {
    const ytPl = parseMediaEmbedUrl("https://www.youtube.com/playlist?list=PL1234567890abcdef");
    expect(ytPl?.platform).toBe("youtube_playlist");
    expect(ytPl?.embedUrl).toContain("videoseries?list=PL1234567890abcdef");

    const spPl = parseMediaEmbedUrl("https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M");
    expect(spPl?.platform).toBe("spotify");
    expect(spPl?.label).toBe("Spotify Playlist");
  });

  it("renders empty drop-and-paste placeholder and adds pasted Spotify/YouTube URLs to the queue", () => {
    render(<StudioMediaDeck />);
    expect(screen.getByText("Empty Media Slot")).toBeInTheDocument();

    const input = screen.getByLabelText("Paste media URL");
    fireEvent.change(input, {
      target: { value: "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M" },
    });
    fireEvent.submit(input.closest("form")!);

    expect(screen.getByText("Deck Queue (1)")).toBeInTheDocument();
    expect(screen.getAllByText("Spotify Playlist").length).toBeGreaterThan(0);
  });
});
