import { beforeEach, describe, expect, it, vi } from "vitest";

const getActivityLiveStatus = vi.fn();
const getWorkspaceSnapshot = vi.fn();
const getActivityAppIcon = vi.fn();

vi.mock("../lib/bridge", () => ({
  desktopBridge: {
    getActivityLiveStatus: () => getActivityLiveStatus(),
    getWorkspaceSnapshot: () => getWorkspaceSnapshot(),
    getActivityAppIcon: (appId: string) => getActivityAppIcon(appId),
  },
}));

describe("resolveSourceAppIcons", () => {
  beforeEach(() => {
    vi.resetModules();
    getActivityLiveStatus.mockReset();
    getWorkspaceSnapshot.mockReset();
    getActivityAppIcon.mockReset();
  });

  it("matches AUMID and exe names while ignoring empty/short display names", async () => {
    getActivityLiveStatus.mockResolvedValue({
      topApps: [
        { appId: "app_empty", displayName: "", category: "other", activeMs: 1, sessionCount: 1, pct: 10 },
        { appId: "app_short", displayName: "X", category: "other", activeMs: 1, sessionCount: 1, pct: 10 },
        { appId: "app_spotify", displayName: "Spotify", category: "media", activeMs: 100, sessionCount: 1, pct: 80 },
      ],
    });
    getWorkspaceSnapshot.mockResolvedValue({
      focusedWindow: { appId: "app_msedge", displayName: "Microsoft Edge" },
      visibleOtherMonitors: [],
    });
    getActivityAppIcon.mockImplementation(async (id: string) =>
      id === "app_spotify"
        ? "data:image/bmp;base64,SPOTIFY"
        : id === "app_msedge"
          ? "data:image/bmp;base64,EDGE"
          : null,
    );

    const { resolveSourceAppIcons } = await import("../lib/sourceAppIcon");
    const icons = await resolveSourceAppIcons([
      "SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify",
      "msedge.exe",
      "MysteryPlayer",
      "ab",
    ]);

    expect(icons).toEqual({
      "spotifyab.spotifymusic_zpdnekdrzrea0!spotify": "data:image/bmp;base64,SPOTIFY",
      "msedge.exe": "data:image/bmp;base64,EDGE",
    });
    expect(getActivityAppIcon).toHaveBeenCalledTimes(2);
  });

  it("caches resolved hits and retries misses on subsequent calls", async () => {
    getActivityLiveStatus.mockResolvedValue({ topApps: [] });
    getWorkspaceSnapshot.mockResolvedValue({ focusedWindow: null, visibleOtherMonitors: [] });
    getActivityAppIcon.mockResolvedValue("data:image/bmp;base64,DISCORD");

    const { resolveSourceAppIcons } = await import("../lib/sourceAppIcon");
    expect(await resolveSourceAppIcons(["Discord.exe"])).toEqual({});

    getActivityLiveStatus.mockResolvedValue({
      topApps: [{ appId: "app_discord", displayName: "Discord", category: "comms", activeMs: 10, sessionCount: 1, pct: 100 }],
    });
    expect(await resolveSourceAppIcons(["Discord.exe"])).toEqual({
      "discord.exe": "data:image/bmp;base64,DISCORD",
    });

    // Cached hit does not hit bridge again
    getActivityLiveStatus.mockClear();
    getWorkspaceSnapshot.mockClear();
    getActivityAppIcon.mockClear();
    expect(await resolveSourceAppIcons(["discord.exe"])).toEqual({
      "discord.exe": "data:image/bmp;base64,DISCORD",
    });
    expect(getActivityLiveStatus).not.toHaveBeenCalled();
    expect(getActivityAppIcon).not.toHaveBeenCalled();
  });
});
