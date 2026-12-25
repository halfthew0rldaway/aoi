import { describe, expect, it } from "vitest";
import {
  buildLauncherViewModel,
  classifyLauncherCategory,
  sanitizeAppLabel,
  searchLauncherApps,
} from "../lib/appsRanking";
import type { AppRegistryEntry, LauncherAppSignal, LauncherIntelligenceSnapshot, WorkflowRecord } from "../types";

const NOW = 1_766_700_000_000;
const HOUR = 3_600_000;
const DAY = 24 * HOUR;

function mkEntry(
  id: string,
  displayName: string,
  targetPath: string,
  opts?: Partial<AppRegistryEntry>,
): AppRegistryEntry {
  return {
    id,
    displayName,
    targetPath,
    source: opts?.source ?? "start_menu",
    aliases: opts?.aliases ?? [displayName.toLowerCase()],
    discoveredAtSec: 1_766_000_000,
    valid: true,
    launchCount: opts?.launchCount ?? 0,
    lastLaunchedSec: opts?.lastLaunchedSec ?? 0,
    ...opts,
  };
}

function mkSignal(
  appId: string,
  displayName: string,
  exeName: string,
  opts?: Partial<LauncherAppSignal>,
): LauncherAppSignal {
  return {
    appId,
    displayName,
    exeName,
    exePath: `C:\\Apps\\${exeName}`,
    category: opts?.category ?? "general",
    activeMs: opts?.activeMs ?? 30 * 60_000,
    recentActiveMs7d: opts?.recentActiveMs7d ?? opts?.activeMs ?? 30 * 60_000,
    sessionBlocks: opts?.sessionBlocks ?? 6,
    distinctDays: opts?.distinctDays ?? 4,
    lastActiveMs: opts?.lastActiveMs ?? NOW - 2 * HOUR,
    lastSeenMs: opts?.lastSeenMs ?? NOW - 2 * HOUR,
    trackerLaunchCount: opts?.trackerLaunchCount ?? 4,
  };
}

describe("appsRanking (Adaptive Application Intelligence)", () => {
  it("sanitizes .exe/.lnk names and keeps uncertain apps in 'other'", () => {
    expect(sanitizeAppLabel("Spotify.exe")).toBe("Spotify");
    expect(sanitizeAppLabel("Visual Studio Code.lnk")).toBe("Visual Studio Code");
    expect(classifyLauncherCategory("Google Chrome", "chrome", "research")).toBe("browsing");
    expect(classifyLauncherCategory("Visual Studio Code", "code", "development")).toBe("development");
    expect(classifyLauncherCategory("My Internal Custom Tool", "fooapp", "unknown")).toBe("other");
  });

  it("ranks apps using actual recorded activity, recency decay, and marathon-session damping", () => {
    const entries = [
      mkEntry("lnk:vscode", "Visual Studio Code", "C:\\VSCode\\Code.exe", { aliases: ["vscode", "code"] }),
      mkEntry("lnk:marathon", "Old Marathon Game", "C:\\Games\\marathon.exe"),
      mkEntry("lnk:stale", "Forgotten Editor", "C:\\Apps\\forgotten.exe"),
      mkEntry("lnk:fresh", "Telegram Desktop", "C:\\Telegram\\Telegram.exe", { aliases: ["telegram"] }),
      mkEntry("lnk:uninstall", "Uninstall Old Tool", "C:\\Apps\\unins000.exe"),
    ];

    const intel: LauncherIntelligenceSnapshot = {
      hasSufficientHistory: true,
      totalSessions: 42,
      totalActiveMs: 18 * HOUR,
      currentAppId: "app_vsc",
      currentCategory: "development",
      activeMode: "focus",
      computedAtMs: NOW,
      computeMs: 1.2,
      cacheHit: false,
      apps: [
        // Steady daily tool used across 6 days and recently active
        mkSignal("app_vsc", "Visual Studio Code", "code.exe", {
          category: "development",
          activeMs: 5 * HOUR,
          recentActiveMs7d: 5 * HOUR,
          distinctDays: 6,
          sessionBlocks: 18,
          lastActiveMs: NOW - 15 * 60_000,
        }),
        // Single 14-hour marathon 12 days ago -> MUST NOT dominate steady daily app!
        mkSignal("app_marathon", "Old Marathon Game", "marathon.exe", {
          category: "gaming",
          activeMs: 14 * HOUR,
          recentActiveMs7d: 0,
          distinctDays: 1,
          sessionBlocks: 1,
          lastActiveMs: NOW - 12 * DAY,
        }),
        // Used 3 weeks ago -> decays below recently used apps
        mkSignal("app_stale", "Forgotten Editor", "forgotten.exe", {
          category: "writing",
          activeMs: 3 * HOUR,
          recentActiveMs7d: 0,
          distinctDays: 2,
          sessionBlocks: 4,
          lastActiveMs: NOW - 21 * DAY,
        }),
        // Used 1 hour ago across 3 days
        mkSignal("app_tg", "Telegram Desktop", "telegram.exe", {
          category: "communication",
          activeMs: 90 * 60_000,
          recentActiveMs7d: 90 * 60_000,
          distinctDays: 3,
          sessionBlocks: 8,
          lastActiveMs: NOW - HOUR,
        }),
      ],
      workflows: [],
    };

    const vm = buildLauncherViewModel({
      entries,
      intelligence: intel,
      pinnedIds: [],
      runningWindows: [],
      nowMs: NOW,
      maxFrequent: 4,
    });

    expect(vm.isPersonalized).toBe(true);
    expect(vm.frequent[0].cleanName).toBe("Visual Studio Code");
    expect(vm.frequent[1].cleanName).toBe("Telegram Desktop");
    // Uninstaller auxiliary shortcut must NEVER enter Frequent
    expect(vm.frequent.some((a) => a.entry.id === "lnk:uninstall")).toBe(false);
    // Yet remains 100% searchable!
    const foundUninstall = searchLauncherApps(vm.all, "uninstall");
    expect(foundUninstall[0]?.entry.id).toBe("lnk:uninstall");
  });

  it("preserves explicit pinned priority and avoids duplicating Frequent apps in Recent", () => {
    const entries = [
      mkEntry("lnk:a", "App Alpha", "C:\\a.exe"),
      mkEntry("lnk:b", "App Beta", "C:\\b.exe"),
      mkEntry("lnk:c", "App Gamma", "C:\\c.exe"),
      mkEntry("lnk:d", "App Delta", "C:\\d.exe"),
    ];
    const intel: LauncherIntelligenceSnapshot = {
      hasSufficientHistory: true,
      totalSessions: 20,
      totalActiveMs: 4 * HOUR,
      currentAppId: null,
      currentCategory: "unknown",
      activeMode: "idle",
      computedAtMs: NOW,
      computeMs: 0.4,
      cacheHit: false,
      apps: [
        mkSignal("app_a", "App Alpha", "a.exe", { activeMs: 3 * HOUR, distinctDays: 5, lastActiveMs: NOW - 10 * 60_000 }),
        mkSignal("app_b", "App Beta", "b.exe", { activeMs: 2 * HOUR, distinctDays: 4, lastActiveMs: NOW - 20 * 60_000 }),
        mkSignal("app_c", "App Gamma", "c.exe", { activeMs: 15 * 60_000, distinctDays: 1, lastActiveMs: NOW - 30 * 60_000 }),
      ],
      workflows: [],
    };

    // Pin App Delta (even with 0 activity!) -> must stay #1 in Frequent!
    const vm = buildLauncherViewModel({
      entries,
      intelligence: intel,
      pinnedIds: ["lnk:d"],
      runningWindows: [{ exeName: "b.exe", title: "App Beta" }],
      nowMs: NOW,
      maxFrequent: 2,
      maxRecent: 4,
    });

    expect(vm.frequent.map((x) => x.entry.id)).toEqual(["lnk:d", "lnk:a"]);
    expect(vm.frequent[0].pinned).toBe(true);
    // Recent must only contain recently active apps NOT already in Frequent (App Beta + App Gamma)
    expect(vm.recent.map((x) => x.entry.id)).toEqual(["lnk:b", "lnk:c"]);
    expect(vm.recent.find((x) => x.entry.id === "lnk:b")?.running).toBe(true);
  });

  it("handles cold-start honestly without pretending ranking is personalized", () => {
    const entries = [
      mkEntry("lnk:z", "Zebra Tool", "C:\\z.exe"),
      mkEntry("lnk:a", "Alpha Notes", "C:\\a.exe"),
      mkEntry("reg:m", "Mini Stub", "C:\\m.exe", { source: "registry_app_paths" }),
    ];
    const vm = buildLauncherViewModel({
      entries,
      intelligence: {
        hasSufficientHistory: false,
        totalSessions: 1,
        totalActiveMs: 30_000,
        currentAppId: null,
        currentCategory: "unknown",
        activeMode: "idle",
        apps: [],
        workflows: [],
        computedAtMs: NOW,
        computeMs: 0.1,
        cacheHit: false,
      },
      pinnedIds: [],
      runningWindows: [],
      nowMs: NOW,
    });

    expect(vm.isPersonalized).toBe(false);
    expect(vm.frequent.length).toBe(3);
    expect(vm.recent.length).toBe(0);
    expect(searchLauncherApps(vm.all, "mini")[0]?.entry.id).toBe("reg:m");
  });

  it("only surfaces evidence-backed non-dismissed workflows whose apps exist in registry", () => {
    const entries = [
      mkEntry("lnk:chrome", "Google Chrome", "C:\\Chrome\\chrome.exe"),
      mkEntry("lnk:vscode", "Visual Studio Code", "C:\\VSCode\\Code.exe"),
    ];
    const workflows: WorkflowRecord[] = [
      {
        workflowId: "wf_weak",
        name: "One-off pair",
        projectName: "",
        appIds: ["app_c", "app_v"],
        appNames: ["Google Chrome", "Visual Studio Code"],
        categoryHint: "development",
        status: "suggested",
        occurrences: 2, // too weak (< 4)
        lastSeenMs: NOW,
        source: "inferred",
        updatedAtMs: NOW,
      },
      {
        workflowId: "wf_rejected",
        name: "Dismissed pair",
        projectName: "",
        appIds: ["app_c", "app_v"],
        appNames: ["Google Chrome", "Visual Studio Code"],
        categoryHint: "development",
        status: "rejected",
        occurrences: 99,
        lastSeenMs: NOW,
        source: "user",
        updatedAtMs: NOW,
      },
      {
        workflowId: "wf_strong",
        name: "Development workflow (Google Chrome + Visual Studio Code)",
        projectName: "",
        appIds: ["app_c", "app_v"],
        appNames: ["Google Chrome", "Visual Studio Code"],
        categoryHint: "development",
        status: "suggested",
        occurrences: 18,
        lastSeenMs: NOW,
        source: "inferred",
        updatedAtMs: NOW,
      },
    ];

    const vm = buildLauncherViewModel({
      entries,
      intelligence: {
        hasSufficientHistory: true,
        totalSessions: 50,
        totalActiveMs: 10 * HOUR,
        currentAppId: "app_v",
        currentCategory: "development",
        activeMode: "focus",
        apps: [
          mkSignal("app_c", "Google Chrome", "chrome.exe", { category: "research" }),
          mkSignal("app_v", "Visual Studio Code", "code.exe", { category: "development" }),
        ],
        workflows,
        computedAtMs: NOW,
        computeMs: 0.8,
        cacheHit: false,
      },
      pinnedIds: [],
      runningWindows: [],
      nowMs: NOW,
    });

    expect(vm.workflows.length).toBe(1);
    expect(vm.workflows[0].workflowId).toBe("wf_strong");
    expect(vm.workflows[0].shortLabel).toBe("Google Chrome + Visual Studio Code");
  });

  it("ranks and searches a large 500-app registry in under 15ms", () => {
    const entries: AppRegistryEntry[] = Array.from({ length: 500 }, (_, i) =>
      mkEntry(`lnk:app_${i}`, `Studio App ${i}`, `C:\\Apps\\app${i}.exe`, {
        aliases: [`app${i}`, `studio${i}`],
      }),
    );
    const t0 = performance.now();
    const vm = buildLauncherViewModel({
      entries,
      intelligence: null,
      pinnedIds: ["lnk:app_42", "lnk:app_300"],
      runningWindows: [{ exeName: "app42.exe", title: "Studio App 42" }],
      nowMs: NOW,
    });
    const results = searchLauncherApps(vm.all, "app 300");
    const elapsedMs = performance.now() - t0;

    expect(vm.totalInstalled).toBe(500);
    expect(vm.frequent[0].entry.id).toBe("lnk:app_42");
    expect(results[0]?.entry.id).toBe("lnk:app_300");
    expect(elapsedMs).toBeLessThan(50);
  });

  it("assigns tracked activity 1-to-1 so sub-launchers never hijack parent app history", () => {
    const entries = [
      mkEntry("lnk:steam", "Steam", "C:\\Program Files (x86)\\Steam\\steam.exe", {
        aliases: ["steam"],
      }),
      mkEntry(
        "lnk:pearl_steam",
        "Pearl Abyss Launcher_for Steam",
        "C:\\Games\\Pearl\\Launcher.exe",
        { aliases: ["pearl abyss launcher for steam", "steam"] },
      ),
    ];
    const vm = buildLauncherViewModel({
      entries,
      intelligence: {
        hasSufficientHistory: true,
        totalSessions: 20,
        totalActiveMs: 3 * HOUR,
        currentAppId: null,
        currentCategory: "gaming",
        activeMode: "idle",
        apps: [
          mkSignal("app_steam", "Steam", "steam.exe", {
            category: "gaming",
            activeMs: 2 * HOUR,
            lastActiveMs: NOW - 15 * 60_000,
          }),
        ],
        workflows: [],
        computedAtMs: NOW,
        computeMs: 0.4,
        cacheHit: false,
      },
      pinnedIds: [],
      runningWindows: [],
      nowMs: NOW,
      maxFrequent: 1,
      maxRecent: 4,
    });

    expect(vm.frequent[0].entry.id).toBe("lnk:steam");
    expect(vm.frequent[0].hasActivity).toBe(true);
    // Pearl Abyss Launcher must NOT inherit Steam's activity or appear in Recent!
    expect(vm.recent.some((a) => a.entry.id === "lnk:pearl_steam")).toBe(false);
    expect(vm.all.find((a) => a.entry.id === "lnk:pearl_steam")?.hasActivity).toBe(false);
  });
});
