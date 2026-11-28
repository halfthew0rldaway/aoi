import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ArtifactPreviewDrawer } from "@/components/chat/ArtifactPreviewDrawer";
import { MessageContent } from "@/components/chat/MessageContent";
import { MediaEmbedFrame } from "@/components/media/MediaEmbedFrame";
import { DockedMediaPlayer } from "@/components/shell/DockedMediaPlayer";
import { MediaPlayerProvider } from "@/contexts/MediaPlayerContext";
import { parseMediaEmbedUrl } from "@/lib/media-embed";
import {
  _resetYouTubeApiLoaderForTests,
  buildYouTubeEmbedUrl,
  getYouTubeErrorInfo,
  parseYouTubePostMessageError,
  type YTPlayerInstance,
} from "@/lib/youtube-player";

describe("youtube-player utilities", () => {
  afterEach(() => {
    _resetYouTubeApiLoaderForTests();
    delete window.YT;
    delete window.onYouTubeIframeAPIReady;
  });

  it("maps every documented YouTube error code accurately without conflating 153 with uploader restriction", () => {
    const e2 = getYouTubeErrorInfo(2);
    expect(e2.code).toBe(2);
    expect(e2.isRestriction).toBe(false);
    expect(e2.title).toMatch(/Invalid/i);

    const e5 = getYouTubeErrorInfo(5);
    expect(e5.code).toBe(5);
    expect(e5.isRestriction).toBe(false);
    expect(e5.description).toMatch(/HTML5/i);

    const e100 = getYouTubeErrorInfo(100);
    expect(e100.code).toBe(100);
    expect(e100.isRestriction).toBe(false);
    expect(e100.description).toMatch(/removed|private|found/i);

    for (const code of [101, 150]) {
      const info = getYouTubeErrorInfo(code);
      expect(info.code).toBe(code);
      expect(info.isRestriction).toBe(true);
      expect(info.title).toMatch(/Embedding disabled/i);
    }

    const e153 = getYouTubeErrorInfo(153);
    expect(e153.code).toBe(153);
    expect(e153.isRestriction).toBe(false);
    expect(e153.isConfigError).toBe(true);
    expect(e153.description).toMatch(/Referer/i);
    expect(e153.description).not.toMatch(/disabled by the uploader/i);
  });

  it("constructs YouTube nocookie embed URL with enablejsapi=1 and runtime origin", () => {
    const url = buildYouTubeEmbedUrl("M7lc1UVf-VE");
    const parsed = new URL(url);
    expect(parsed.origin).toBe("https://www.youtube-nocookie.com");
    expect(parsed.pathname).toBe("/embed/M7lc1UVf-VE");
    expect(parsed.searchParams.get("enablejsapi")).toBe("1");
    expect(parsed.searchParams.get("origin")).toBe(window.location.origin);
  });

  it("strictly validates postMessage origin, source window, payload structure, and error codes", () => {
    const fakeWinA = {} as Window;
    const fakeWinB = {} as Window;

    // Null expectedWindow must always be rejected
    expect(
      parseYouTubePostMessageError(
        {
          origin: "https://www.youtube-nocookie.com",
          source: fakeWinA,
          data: JSON.stringify({ event: "onError", info: 153 }),
        },
        null,
      ),
    ).toBeNull();

    // Wrong iframe source must be rejected
    expect(
      parseYouTubePostMessageError(
        {
          origin: "https://www.youtube-nocookie.com",
          source: fakeWinB,
          data: JSON.stringify({ event: "onError", info: 150 }),
        },
        fakeWinA,
      ),
    ).toBeNull();

    // Untrusted origin (including http downgrade or spoofed domain) must be rejected
    for (const badOrigin of [
      "https://evil.example.com",
      "http://www.youtube.com",
      "https://www.youtube-nocookie.com.evil.com",
      "null",
    ]) {
      expect(
        parseYouTubePostMessageError(
          {
            origin: badOrigin,
            source: fakeWinA,
            data: JSON.stringify({ event: "onError", info: 153 }),
          },
          fakeWinA,
        ),
      ).toBeNull();
    }

    // Malformed / non-error messages ignored
    expect(
      parseYouTubePostMessageError(
        {
          origin: "https://www.youtube-nocookie.com",
          source: fakeWinA,
          data: "not-json",
        },
        fakeWinA,
      ),
    ).toBeNull();
    expect(
      parseYouTubePostMessageError(
        {
          origin: "https://www.youtube-nocookie.com",
          source: fakeWinA,
          data: JSON.stringify({ event: "onReady", info: null }),
        },
        fakeWinA,
      ),
    ).toBeNull();

    // Valid documented error codes accepted from trusted origins
    for (const code of [2, 5, 100, 101, 150, 153]) {
      expect(
        parseYouTubePostMessageError(
          {
            origin: "https://www.youtube-nocookie.com",
            source: fakeWinA,
            data: JSON.stringify({ event: "onError", info: code }),
          },
          fakeWinA,
        ),
      ).toBe(code);
    }

    // infoDelivery playerError format also accepted
    expect(
      parseYouTubePostMessageError(
        {
          origin: "https://www.youtube.com",
          source: fakeWinA,
          data: JSON.stringify({ event: "infoDelivery", info: { playerError: 153 } }),
        },
        fakeWinA,
      ),
    ).toBe(153);
  });
});

describe("MediaEmbedFrame & consistent cross-component YouTube embeds", () => {
  let registeredCallbacks: Map<HTMLElement, { onError?: (e: { data: number; target: YTPlayerInstance }) => void }>;
  let removeEventListenerSpy: ReturnType<typeof vi.fn<(event: string, listener: (e: { data: number }) => void) => void>>;
  let destroySpy: ReturnType<typeof vi.fn<() => void>>;

  beforeEach(() => {
    _resetYouTubeApiLoaderForTests();
    registeredCallbacks = new Map();
    removeEventListenerSpy = vi.fn<(event: string, listener: (e: { data: number }) => void) => void>();
    destroySpy = vi.fn<() => void>();

    window.YT = {
      Player: class MockYTPlayer {
        removeEventListener = (event: string, listener: (e: { data: number }) => void) =>
          removeEventListenerSpy(event, listener);
        destroy = () => destroySpy();
        constructor(
          el: HTMLElement | string,
          opts?: { events?: { onError?: (e: { data: number; target: YTPlayerInstance }) => void } },
        ) {
          if (typeof el !== "string") {
            registeredCallbacks.set(el, { onError: opts?.events?.onError });
          }
        }
      },
    };
  });

  afterEach(() => {
    _resetYouTubeApiLoaderForTests();
    delete window.YT;
    delete window.onYouTubeIframeAPIReady;
    vi.restoreAllMocks();
  });

  it("handles Error 153 via official YT.Player onError with accurate diagnostics and supports retry", async () => {
    const item = parseMediaEmbedUrl("https://www.youtube.com/watch?v=M7lc1UVf-VE", "Demo Video");
    expect(item).not.toBeNull();

    const { container } = render(<MediaEmbedFrame item={item!} variant="card" />);
    const iframe = container.querySelector("iframe");
    expect(iframe).not.toBeNull();
    expect(iframe?.getAttribute("referrerpolicy")).toBe("strict-origin-when-cross-origin");
    expect(iframe?.getAttribute("src")).toContain("enablejsapi=1");
    expect(iframe?.getAttribute("src")).toContain("origin=");

    await waitFor(() => {
      expect(registeredCallbacks.has(iframe!)).toBe(true);
    });

    act(() => {
      registeredCallbacks.get(iframe!)?.onError?.({ data: 153, target: {} });
    });

    const alert = await screen.findByRole("alert");
    expect(alert.getAttribute("data-youtube-error-code")).toBe("153");
    expect(alert.textContent).toMatch(/Referer/i);
    expect(alert.textContent).not.toMatch(/disabled by owner/i);
    const link = screen.getByRole("link", { name: /Watch on YouTube/i });
    expect(link).toHaveAttribute("href", "https://www.youtube.com/watch?v=M7lc1UVf-VE");

    // Clicking Retry restores the iframe
    fireEvent.click(screen.getByRole("button", { name: /Retry/i }));
    await waitFor(() => {
      expect(container.querySelector("iframe")).not.toBeNull();
    });
  });

  it("isolates errors across multiple concurrent YouTube embeds and cleans up listeners on unmount", async () => {
    const addSpy = vi.spyOn(window, "addEventListener");
    const remSpy = vi.spyOn(window, "removeEventListener");

    const { container, unmount } = render(
      <MessageContent
        content={[
          "- [First Video](https://www.youtube.com/watch?v=M7lc1UVf-VE)",
          "- [Restricted Video](https://www.youtube.com/watch?v=dQw4w9WgXcQ)",
        ].join("\n")}
      />,
    );

    const iframes = container.querySelectorAll("iframe");
    expect(iframes.length).toBe(2);

    await waitFor(() => {
      expect(registeredCallbacks.has(iframes[0]!)).toBe(true);
      expect(registeredCallbacks.has(iframes[1]!)).toBe(true);
    });

    // Trigger Error 150 ONLY on the second player
    act(() => {
      registeredCallbacks.get(iframes[1]!)?.onError?.({ data: 150, target: {} });
    });

    const alert = await screen.findByRole("alert");
    expect(alert.getAttribute("data-youtube-error-code")).toBe("150");
    expect(alert.textContent).toMatch(/Embedding disabled by owner/i);

    // First player must remain mounted and unaffected
    const remainingIframes = container.querySelectorAll("iframe");
    expect(remainingIframes.length).toBe(1);
    expect(remainingIframes[0]?.getAttribute("src")).toContain("M7lc1UVf-VE");

    const msgAdds = addSpy.mock.calls.filter(([evt]) => evt === "message").length;
    unmount();
    const msgRemoves = remSpy.mock.calls.filter(([evt]) => evt === "message").length;
    expect(msgRemoves).toBeGreaterThanOrEqual(msgAdds);
  });

  it("applies consistent referrerPolicy and YouTube embed handling in DockedMediaPlayer and ArtifactPreviewDrawer", async () => {
    const item = parseMediaEmbedUrl("https://www.youtube.com/watch?v=jNQXAC9IVRw", "Me at the zoo");
    expect(item).not.toBeNull();

    const { container } = render(
      <MediaPlayerProvider>
        <MessageContent content="[Me at the zoo](https://www.youtube.com/watch?v=jNQXAC9IVRw)" />
        <DockedMediaPlayer />
        <ArtifactPreviewDrawer
          artifact={{
            id: "url-yt",
            kind: "url",
            title: "Me at the zoo",
            content: "https://www.youtube.com/watch?v=jNQXAC9IVRw",
          }}
          onClose={vi.fn()}
        />
      </MediaPlayerProvider>,
    );

    // Pin video into DockedMediaPlayer
    fireEvent.click(screen.getByRole("button", { name: /Pin Me at the zoo to persistent player/i }));

    await waitFor(() => {
      const docked = screen.getByLabelText(/Persistent media player/i);
      const dockedIframe = docked.querySelector("iframe");
      expect(dockedIframe).not.toBeNull();
      expect(dockedIframe?.getAttribute("referrerpolicy")).toBe("strict-origin-when-cross-origin");
      expect(dockedIframe?.getAttribute("src")).toContain("youtube-nocookie.com/embed/jNQXAC9IVRw");
    });

    // ArtifactPreviewDrawer converts YouTube /watch URL into proper nocookie embed iframe (not raw /watch blocked by X-Frame-Options)
    const drawer = screen.getByRole("complementary", { name: /Live artifact preview/i });
    const drawerIframe = drawer.querySelector("iframe");
    expect(drawerIframe).not.toBeNull();
    expect(drawerIframe?.getAttribute("referrerpolicy")).toBe("strict-origin-when-cross-origin");
    expect(drawerIframe?.getAttribute("src")).toContain("youtube-nocookie.com/embed/jNQXAC9IVRw");
    expect(drawerIframe?.getAttribute("sandbox")).toBeNull();

    // Every YouTube iframe across all 3 components has referrerPolicy="strict-origin-when-cross-origin"
    const allIframes = container.querySelectorAll("iframe");
    expect(allIframes.length).toBe(3);
    for (const f of allIframes) {
      expect(f.getAttribute("referrerpolicy")).toBe("strict-origin-when-cross-origin");
    }
  });
});
