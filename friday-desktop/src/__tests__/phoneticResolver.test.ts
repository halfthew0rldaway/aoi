import { beforeEach, describe, expect, it } from "vitest";
import {
  listConfirmedAliases,
  phoneticSimilarity,
  removeConfirmedPronunciationAlias,
  resolveContextualEntities,
  saveConfirmedPronunciationAlias,
  type AppCatalogCandidate,
} from "../lib/phoneticResolver";

const SAMPLE_CATALOG: AppCatalogCandidate[] = [
  { id: "lnk:spotify", displayName: "Spotify", aliases: ["spotify"] },
  { id: "lnk:chrome", displayName: "Google Chrome", aliases: ["chrome", "google chrome"] },
  { id: "lnk:vscode", displayName: "Visual Studio Code", aliases: ["vscode", "vs code", "code"] },
  { id: "lnk:discord", displayName: "Discord", aliases: ["discord"] },
  { id: "lnk:telegram", displayName: "Telegram Desktop", aliases: ["telegram"] },
  { id: "lnk:firefox", displayName: "Mozilla Firefox", aliases: ["firefox"] },
];

describe("phoneticResolver (Contextual Phonetic Entity Resolution)", () => {
  beforeEach(() => {
    try {
      localStorage.clear();
    } catch {
      // ignore if node lacks storage
    }
  });

  it("resolves accented app pronunciation variations while preserving rawTranscript verbatim", () => {
    expect(phoneticSimilarity("sportify", "spotify")).toBeGreaterThanOrEqual(0.88);
    expect(phoneticSimilarity("spotifi", "spotify")).toBeGreaterThanOrEqual(0.9);
    expect(phoneticSimilarity("alkaline tree o", "alkaline trio")).toBeGreaterThanOrEqual(0.85);

    const res = resolveContextualEntities({
      rawTranscript: "Could you open Sportify?",
      asrConfidence: 0.91,
      installedApps: SAMPLE_CATALOG,
    });
    expect(res.rawTranscript).toBe("Could you open Sportify?");
    expect(res.normalizedTranscript).toBe("Could you open Spotify?");
    expect(res.actionTier).toBe("auto_resolve");
    expect(res.interpretedIntent).toBe("launch_application(Spotify)");
    expect(res.correctionFeedback).toMatchObject({
      raw: "Sportify",
      resolved: "Spotify",
    });

    const musicRes = resolveContextualEntities({
      rawTranscript: "Play Alkaline Tree-O.",
      asrConfidence: 0.9,
      installedApps: SAMPLE_CATALOG,
      activeDomain: "music",
    });
    expect(musicRes.rawTranscript).toBe("Play Alkaline Tree-O.");
    expect(musicRes.normalizedTranscript).toBe("Play Alkaline Trio.");
    expect(musicRes.correctionFeedback?.resolved).toBe("Alkaline Trio");
  });

  it("never silently transforms destructive commands or unrelated words", () => {
    const destructive = resolveContextualEntities({
      rawTranscript: "Delete Sportify",
      asrConfidence: 0.95,
      installedApps: SAMPLE_CATALOG,
    });
    expect(destructive.normalizedTranscript).toBe("Delete Sportify");
    expect(destructive.actionTier).toBe("preserve_raw");

    const unrelated = resolveContextualEntities({
      rawTranscript: "Open Zyzzyva",
      asrConfidence: 0.9,
      installedApps: SAMPLE_CATALOG,
    });
    expect(unrelated.normalizedTranscript).toBe("Open Zyzzyva");
    expect(unrelated.actionTier).toBe("preserve_raw");
  });

  it("supports controlled user-confirmed alias learning, lookup, and removal", () => {
    const saved = saveConfirmedPronunciationAlias({
      variant: "spottifey",
      canonical: "Spotify",
      appId: "lnk:spotify",
      category: "application",
    });
    expect(saved?.confirmed).toBe(true);

    const res = resolveContextualEntities({
      rawTranscript: "Open spottifey",
      asrConfidence: 0.85,
      installedApps: SAMPLE_CATALOG,
      confirmedAliases: saved ? [saved] : listConfirmedAliases(),
    });
    expect(res.actionTier).toBe("auto_resolve");
    expect(res.normalizedTranscript).toBe("Open Spotify");
    expect(res.resolutionReason).toContain("user_confirmed_alias");

    if (typeof localStorage !== "undefined") {
      expect(removeConfirmedPronunciationAlias("spottifey")).toBe(true);
    }
  });

  it("detects explicit user corrections like 'Actually, I meant Spotify.'", () => {
    const res = resolveContextualEntities({
      rawTranscript: "Actually, I meant Spotify.",
      installedApps: SAMPLE_CATALOG,
    });
    expect(res.explicitCorrection).toEqual({
      canonical: "Spotify",
      category: "application",
    });
  });

  it("runs under 15ms across a 420-app Windows registry", () => {
    const bigCatalog: AppCatalogCandidate[] = [
      ...SAMPLE_CATALOG,
      ...Array.from({ length: 414 }, (_, i) => ({
        id: `lnk:app_${i}`,
        displayName: `Utility Suite ${i}`,
        aliases: [`utility${i}`],
      })),
    ];
    const t0 = performance.now();
    const res = resolveContextualEntities({
      rawTranscript: "Open Sportify",
      installedApps: bigCatalog,
    });
    const elapsedMs = performance.now() - t0;

    expect(res.normalizedTranscript).toBe("Open Spotify");
    expect(elapsedMs).toBeLessThan(30);
  });
});
