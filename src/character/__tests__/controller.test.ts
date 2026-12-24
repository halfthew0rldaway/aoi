import { describe, expect, it } from "vitest";

import { DEFAULT_BEHAVIOR_CONFIG, FRIDAY_SKINS, mergeBehaviorConfig } from "@/character/behaviorConfig";
import { FridayCharacterController } from "@/character/controller";
import { ALL_EXPRESSION_IDS, EXPRESSION_LIBRARY } from "@/character/expressions";
import { findNearestSafeAnchor, resolveObstacleFreePosition } from "@/character/locomotionEngine";

describe("FridayCharacterController & Expression Library", () => {
  it("defines all 39 composable expressions across everyday, attitude, reaction, and detail categories", () => {
    expect(ALL_EXPRESSION_IDS.length).toBeGreaterThanOrEqual(39);
    const categories = new Set(ALL_EXPRESSION_IDS.map((id) => EXPRESSION_LIBRARY[id].category));
    expect(categories.has("everyday")).toBe(true);
    expect(categories.has("attitude")).toBe(true);
    expect(categories.has("reaction")).toBe(true);
    expect(categories.has("detail")).toBe(true);
    expect(EXPRESSION_LIBRARY.smug.morphs["Mouth:smirk_R"]).toBeGreaterThan(0.5);
    expect(EXPRESSION_LIBRARY.annoyed.morphs["Brow_L:furrow"]).toBeGreaterThan(0.5);

    // Every expression must target real Friday Mk-II capsule optical morphs (never legacy LidUpper/LidLower)
    const validEyeShapes = new Set([
      "happy_arc",
      "half_lid",
      "angry_slant",
      "concerned_tilt",
      "squint_narrow",
      "wide",
      "blink",
    ]);
    for (const id of ALL_EXPRESSION_IDS) {
      for (const key of Object.keys(EXPRESSION_LIBRARY[id].morphs)) {
        expect(key.startsWith("LidUpper_") || key.startsWith("LidLower_")).toBe(false);
        if (key.startsWith("Eye_L:") || key.startsWith("Eye_R:")) {
          const shape = key.split(":")[1];
          expect(validEyeShapes.has(shape)).toBe(true);
        }
      }
    }
  });

  it("drives natural blinking directly on Eye_L:blink and Eye_R:blink", () => {
    const ctrl = new FridayCharacterController();
    let maxBlink = 0;
    for (let i = 0; i < 65; i += 1) {
      const frame = ctrl.step(0.06);
      maxBlink = Math.max(maxBlink, frame.morphs["Eye_L:blink"] ?? 0, frame.morphs["Eye_R:blink"] ?? 0);
      expect(frame.morphs["LidUpper_L:blink"]).toBeUndefined();
      expect(frame.morphs["LidUpper_R:blink"]).toBeUndefined();
    }
    expect(maxBlink).toBeGreaterThan(0.2);
  });

  it("enforces voice speaking ownership and rejects stale responseId events", () => {
    const ctrl = new FridayCharacterController();
    ctrl.startSpeaking("resp-1");
    expect(ctrl.getSnapshot().state).toBe("speaking");
    expect(ctrl.updateSpeechLevel("resp-1", 0.8)).toBe(true);
    expect(ctrl.updateSpeechLevel("resp-stale", 0.1)).toBe(false);

    const frame = ctrl.step(0.05);
    expect(frame.isSpeaking).toBe(true);
    expect((frame.morphs["Mouth:viseme_aa"] ?? 0) + (frame.morphs["Mouth:viseme_ee"] ?? 0)).toBeGreaterThan(0);

    // Stale stop must be ignored
    ctrl.stopSpeaking("resp-stale", "idle");
    expect(ctrl.getSnapshot().state).toBe("speaking");

    // Matching stop transitions cleanly to listening
    ctrl.stopSpeaking("resp-1", "listening");
    expect(ctrl.getSnapshot().state).toBe("listening");
    expect(ctrl.getSnapshot().activeSpeechId).toBeNull();
  });

  it("produces contextual personality reactions and repeated-question playful judgment", () => {
    const ctrl = new FridayCharacterController();
    ctrl.reactToUserPrompt("Explain the architecture of AOI");
    expect(ctrl.getSnapshot().state).toBe("thinking");

    // Asking the exact same question again triggers playfully_judgmental
    ctrl.reactToUserPrompt("Explain the architecture of AOI");
    expect(ctrl.getSnapshot().expression).toBe("playfully_judgmental");

    // Click triggers contextual reactions
    ctrl.handleUserClick();
    expect(ctrl.getSnapshot().lastReactionNote.length).toBeGreaterThan(0);
  });

  it("respects reduced-motion mode by disabling idle hover, drift, and sway motion", () => {
    const ctrl = new FridayCharacterController();
    const normalFrame = ctrl.step(0.1);
    expect(Math.abs(normalFrame.breathY) + Math.abs(normalFrame.driftX) + Math.abs(normalFrame.swayRoll)).toBeGreaterThan(0);

    ctrl.setReducedMotion(true);
    const frame = ctrl.step(0.1);
    expect(frame.breathY).toBe(0);
    expect(frame.driftX).toBe(0);
    expect(frame.swayRoll).toBe(0);
  });

  it("handles article-hover approach, summary caching, redirect, and chat priority interruption", async () => {
    const ctrl = new FridayCharacterController();
    const rect = { left: 100, top: 200, right: 500, bottom: 320, width: 400, height: 120 };

    ctrl.dispatchEvent({
      type: "article.hover_enter",
      article: { id: "art-1", title: "SKK Migas Update", summary: "Three major upstream blocks.", source: "OG Indonesia", rect },
    });
    // Wait past 260ms hover intent delay
    await new Promise((r) => setTimeout(r, 310));
    expect(ctrl.getSnapshot().hoveredArticle?.id).toBe("art-1");
    expect(ctrl.getCachedArticleSummary("art-1")).toBe("Three major upstream blocks.");

    // Switching immediately to Article 2 redirects cleanly without waiting
    ctrl.dispatchEvent({
      type: "article.hover_enter",
      article: { id: "art-2", title: "AI Chip Launch", summary: "Next-gen silicon unveiled.", source: "TechNews", rect },
    });
    expect(ctrl.getSnapshot().hoveredArticle?.id).toBe("art-2");

    // Sending a chat message interrupts article hover with higher priority
    ctrl.dispatchEvent({ type: "chat.message_sent", text: "Explain the AI chip architecture" });
    expect(ctrl.getSnapshot().hoveredArticle).toBeNull();
    expect(ctrl.getSnapshot().state).toBe("thinking");
  });

  it("progresses through time-aware idle stages and resets on meaningful activity", () => {
    let fakeNow = 1_000_000;
    const ctrl = new FridayCharacterController({ now: () => fakeNow, rng: () => 0.1 });

    // 0s: active neutral
    ctrl.step(0.05);
    expect(ctrl.getSnapshot().idleStage).toBe("active");

    // 25s inactive: contemplative
    fakeNow += 25_000;
    ctrl.step(0.05);
    expect(ctrl.getSnapshot().idleStage).toBe("contemplative");

    // Let contemplative beat expire, then jump to 90s: mildly_bored
    fakeNow += 65_000;
    ctrl.step(0.05); // expires previous beat
    ctrl.step(0.05); // evaluates mildly_bored
    expect(ctrl.getSnapshot().idleStage).toBe("mildly_bored");

    // Jump to 220s: sleepy
    fakeNow += 130_000;
    ctrl.step(0.05);
    ctrl.step(0.05);
    expect(ctrl.getSnapshot().idleStage).toBe("sleepy");
    expect(ctrl.getSnapshot().state).toBe("sleepy");

    // Jump to 400s: deep_rest with reduced motion amplitude
    fakeNow += 180_000;
    ctrl.step(0.05);
    const restFrame = ctrl.step(0.05);
    expect(ctrl.getSnapshot().idleStage).toBe("deep_rest");
    expect(Math.abs(restFrame.breathY)).toBeLessThan(0.025);

    // Meaningful user activity resets immediately back to active
    ctrl.dispatchEvent({ type: "user.activity", source: "click" });
    expect(ctrl.getSnapshot().idleStage).toBe("active");
    expect(ctrl.getSnapshot().state).toBe("idle");
  });

  it("reacts to YouTube/media playback, high player volume recoil, mute relief, and rapid switching", () => {
    let fakeNow = 2_000_000;
    const ctrl = new FridayCharacterController({ now: () => fakeNow, rng: () => 0.05 });
    const mediaRect = { left: 400, top: 300, right: 760, bottom: 520, width: 360, height: 220 };

    // Video starts at moderate volume -> curious glance
    ctrl.dispatchEvent({
      type: "media.state_changed",
      media: {
        mediaId: "yt-1",
        platform: "youtube",
        title: "Lo-fi Beats",
        state: "playing",
        volume: 45,
        muted: false,
        rect: mediaRect,
      },
    });
    expect(ctrl.getSnapshot().state).toBe("curious");
    expect(ctrl.getSnapshot().movementIntent.mode).toBe("media_glance");
    expect(ctrl.getSnapshot().isMediaLoud).toBe(false);

    // User cranks player volume to 96% -> annoyed + spatial recoil
    fakeNow += 1500;
    ctrl.dispatchEvent({
      type: "media.state_changed",
      media: {
        mediaId: "yt-1",
        platform: "youtube",
        title: "Lo-fi Beats",
        state: "playing",
        volume: 96,
        muted: false,
        rect: mediaRect,
      },
    });
    expect(ctrl.getSnapshot().state).toBe("annoyed");
    expect(ctrl.getSnapshot().movementIntent.mode).toBe("media_recoil");
    expect(ctrl.getSnapshot().isMediaLoud).toBe(true);

    // User mutes video -> relieved + clears loud recoil
    fakeNow += 2000;
    ctrl.dispatchEvent({
      type: "media.state_changed",
      media: {
        mediaId: "yt-1",
        platform: "youtube",
        title: "Lo-fi Beats",
        state: "playing",
        volume: 96,
        muted: true,
        rect: mediaRect,
      },
    });
    expect(ctrl.getSnapshot().expression).toBe("relieved");
    expect(ctrl.getSnapshot().isMediaLoud).toBe(false);

    // Rapid video switching (3 distinct videos within 18s) -> unimpressed
    fakeNow += 1000;
    ctrl.dispatchEvent({
      type: "media.state_changed",
      media: { mediaId: "yt-2", platform: "youtube", state: "playing", volume: 50, muted: false, rect: mediaRect },
    });
    fakeNow += 1000;
    ctrl.dispatchEvent({
      type: "media.state_changed",
      media: { mediaId: "yt-3", platform: "youtube", state: "playing", volume: 50, muted: false, rect: mediaRect },
    });
    expect(ctrl.getSnapshot().state).toBe("unimpressed");
  });

  it("enforces priority conflict resolution, navigation memory, quiet mode, and tab visibility recovery", () => {
    let fakeNow = 3_000_000;
    const ctrl = new FridayCharacterController({ now: () => fakeNow, rng: () => 0.2 });

    // Speaking has higher priority than loud media
    ctrl.startSpeaking("speech-99");
    ctrl.dispatchEvent({
      type: "media.state_changed",
      media: { mediaId: "yt-loud", platform: "youtube", state: "playing", volume: 100, muted: false },
    });
    expect(ctrl.getSnapshot().state).toBe("speaking");
    ctrl.dispatchEvent({ type: "media.ended", mediaId: "yt-loud" });
    ctrl.stopSpeaking("speech-99", "idle");

    // First visit to a surface shows curiosity; revisiting does not repeat it
    ctrl.dispatchEvent({ type: "navigation.surface_changed", surface: "weather" });
    expect(ctrl.getSnapshot().state).toBe("curious");
    fakeNow += 5000;
    ctrl.handleVisibilityChange(true); // reconciles expired reaction
    expect(ctrl.getSnapshot().state).toBe("idle");

    ctrl.dispatchEvent({ type: "navigation.surface_changed", surface: "weather" });
    expect(ctrl.getSnapshot().state).toBe("idle");

    // Quiet mode disables autonomous idle & media reactions
    ctrl.updateConfig({ reactionsEnabled: false });
    expect(ctrl.getSnapshot().reactionsEnabled).toBe(false);
    fakeNow += 120_000;
    ctrl.step(0.05);
    expect(ctrl.getSnapshot().state).toBe("idle");
  });

  it("synchronizes shock & sleepy animation sequences with VFX cues and SFX triggers", () => {
    let fakeNow = 4_000_000;
    const played: string[] = [];
    const mockSoundEngine = {
      setEnabled: () => {},
      setVolume: () => {},
      unlock: () => {},
      stopActive: () => {},
      play: (id: string) => {
        played.push(id);
        return true;
      },
    } as unknown as import("@/character/soundEngine").FridaySoundEngine;

    const ctrl = new FridayCharacterController({
      now: () => fakeNow,
      rng: () => 0.01,
      config: { soundEnabled: true },
      soundEngine: mockSoundEngine,
    });

    // Trigger shocked expression -> shock_radial_recoil sequence
    ctrl.previewExpression("shocked", 4000);
    expect(ctrl.getSnapshot().activeSequenceId).toBe("shock_radial_recoil");

    // Step past 70ms anticipation -> shock_burst + highlight_flash + recoil + shock_impact_soft SFX
    const impactFrame = ctrl.step(0.09);
    expect(impactFrame.seqOffset[1]).toBeGreaterThan(0);
    expect(ctrl.getSnapshot().activeVfx.some((c) => c.kind === "shock_burst" && c.layer === "behind")).toBe(true);
    expect(played).toContain("shock_impact_soft");

    // Trigger sleepy_nod_off -> Zzz particles + sleepy_yawn_soft SFX
    ctrl.triggerSequenceById("sleepy_nod_off");
    for (let i = 0; i < 6; i += 1) {
      fakeNow += 100;
      ctrl.step(0.1);
    }
    expect(ctrl.getSnapshot().activeVfx.some((c) => c.kind === "zzz" && c.layer === "front")).toBe(true);
    expect(played).toContain("sleepy_yawn_soft");

    // VFX expires cleanly after duration elapses
    fakeNow += 4000;
    ctrl.step(0.05);
    expect(ctrl.getSnapshot().activeVfx.length).toBe(0);
  });

  it("tracks cursor with eye-lead / head-follow and resolves contextual gaze priority", () => {
    let fakeNow = 5_000_000;
    const ctrl = new FridayCharacterController({ now: () => fakeNow, rng: () => 0.3 });

    // Cursor far to the left of Friday
    ctrl.setCursorPosition(100, 300, 1100, 600, 1280, 800);
    const f1 = ctrl.step(0.05);
    // Eyes lead strongly to the left while head follows more gradually
    expect(f1.eyeGaze[0]).toBeLessThan(-0.08);
    expect(Math.abs(f1.eyeGaze[0])).toBeGreaterThan(Math.abs(f1.headOffset[1]));

    // Higher-priority article gaze overrides cursor cleanly
    ctrl.setGazeTarget("article", 0.9, 0.2, { proximity: 0.9 });
    for (let i = 0; i < 12; i += 1) {
      fakeNow += 40;
      ctrl.step(0.04);
    }
    const fArt = ctrl.step(0.04);
    expect(fArt.eyeGaze[0]).toBeGreaterThan(0.1);

    // Clearing cursor & article returns gaze smoothly toward neutral
    ctrl.clearGazeTarget("article");
    ctrl.clearCursorPosition();
    for (let i = 0; i < 30; i += 1) {
      fakeNow += 50;
      ctrl.step(0.05);
    }
    const fRest = ctrl.step(0.05);
    expect(Math.abs(fRest.headOffset[1])).toBeLessThan(0.03);
  });

  it("drives full streamed answer delivery, semantic expressions, and rapid-click annoyance", () => {
    let fakeNow = 6_000_000;
    const ctrl = new FridayCharacterController({ now: () => fakeNow, rng: () => 0.2 });

    // Start thinking -> first answer chunk transitions cleanly into conversational delivery
    ctrl.dispatchEvent({ type: "chat.response_started" });
    expect(ctrl.getSnapshot().state).toBe("thinking");

    fakeNow += 800;
    ctrl.dispatchEvent({
      type: "chat.answer_chunk",
      text: "Here is how the architecture works because we separate gaze from movement.",
    });
    expect(ctrl.getSnapshot().state).toBe("speaking");
    expect(ctrl.getSnapshot().activeSequenceId).toBe("convo_welcoming_open");

    // Text-only answer delivery must NOT fabricate mouth lip-sync visemes
    const textOnlyFrame = ctrl.step(0.05);
    expect(textOnlyFrame.morphs["Mouth:viseme_aa"]).toBeUndefined();

    // Sentence boundary after 3s triggers conversational continuation/emphasis gesture
    fakeNow += 3000;
    ctrl.dispatchEvent({
      type: "chat.answer_chunk",
      text: "Here is how the architecture works because we separate gaze from movement.\n\n**Key point:** eyes always lead the head!",
    });
    expect(ctrl.getSnapshot().activeSequenceId).toBe("convo_emphasis_lift");

    // Completing with good news triggers happy/sparkle finish
    fakeNow += 1200;
    ctrl.dispatchEvent({
      type: "chat.response_completed",
      text: "Everything is fixed, tested, and deployed live!",
    });
    expect(ctrl.getSnapshot().expression).toBe("happy");
    expect(ctrl.getSnapshot().activeSequenceId).toBe("happy_warm_sparkle");

    // 4 rapid clicks trigger playful annoyance
    ctrl.handleUserClick();
    fakeNow += 300;
    ctrl.handleUserClick();
    fakeNow += 300;
    ctrl.handleUserClick();
    fakeNow += 300;
    ctrl.handleUserClick();
    expect(ctrl.getSnapshot().state).toBe("annoyed");
    expect(ctrl.getSnapshot().lastReactionNote).toBe("Easy there!");
  });

  it("handles full media lifecycle (pause, resume, mute, unmute, seek, error, content category) and cross-module events", () => {
    let fakeNow = 7_000_000;
    const ctrl = new FridayCharacterController({ now: () => fakeNow, rng: () => 0.1 });

    // Educational video starts in Deck -> learning/interested
    ctrl.dispatchEvent({
      type: "media.state_changed",
      media: {
        mediaId: "yt-edu",
        platform: "youtube",
        sourceModule: "deck",
        title: "System Architecture Tutorial",
        state: "playing",
        volume: 55,
        muted: false,
      },
    });
    expect(ctrl.getSnapshot().lastReactionNote).toContain("Learning:");

    // Pause -> distinct curious/waiting pause
    fakeNow += 2000;
    ctrl.dispatchEvent({
      type: "media.state_changed",
      media: { mediaId: "yt-edu", platform: "youtube", sourceModule: "deck", state: "paused", volume: 55, muted: false },
    });
    expect(ctrl.getSnapshot().lastReactionNote).toBe("Media paused");

    // Resume -> distinct attentive resume (not fresh start)
    fakeNow += 2000;
    ctrl.dispatchEvent({
      type: "media.state_changed",
      media: { mediaId: "yt-edu", platform: "youtube", sourceModule: "deck", state: "playing", volume: 55, muted: false },
    });
    expect(ctrl.getSnapshot().lastReactionNote).toBe("Resumed watching");

    // Seeking -> curious timeline glance
    fakeNow += 4000;
    ctrl.dispatchEvent({
      type: "media.state_changed",
      media: { mediaId: "yt-edu", platform: "youtube", sourceModule: "deck", state: "seeking", volume: 55, muted: false },
    });
    expect(ctrl.getSnapshot().lastReactionNote).toBe("Seeking timeline");

    // Playback error -> concerned
    fakeNow += 2000;
    ctrl.dispatchEvent({
      type: "media.state_changed",
      media: { mediaId: "yt-edu", platform: "youtube", sourceModule: "deck", state: "error", volume: 55, muted: false },
    });
    expect(ctrl.getSnapshot().expression).toBe("concerned");

    // Cross-module document open + cooldown deduplication + low-priority notification ignored
    fakeNow += 5000;
    ctrl.step(0.05);
    ctrl.dispatchEvent({
      type: "module.event",
      sourceModule: "drive",
      action: "document_opened",
      label: "DesignSpec.pdf",
    });
    expect(ctrl.getSnapshot().expression).toBe("curious");
    expect(ctrl.getSnapshot().recentTrace.length).toBeGreaterThan(0);

    // Rapid module switching (4+ switches in 10s) -> playful confused
    fakeNow += 4000;
    ctrl.step(0.05);
    ctrl.dispatchEvent({ type: "navigation.surface_changed", surface: "situation" });
    fakeNow += 500;
    ctrl.dispatchEvent({ type: "navigation.surface_changed", surface: "intel" });
    fakeNow += 500;
    ctrl.dispatchEvent({ type: "navigation.surface_changed", surface: "weather" });
    fakeNow += 500;
    ctrl.dispatchEvent({ type: "navigation.surface_changed", surface: "graph" });
    expect(ctrl.getSnapshot().expression).toBe("confused");
    expect(ctrl.getSnapshot().currentModule).toBe("graph");
  });

  it("supports autonomous idle wandering, waking from sleep, passive media guard, and Neural Graph amazement", () => {
    let fakeNow = 8_000_000;
    const ctrl = new FridayCharacterController({ now: () => fakeNow, rng: () => 0.15 });

    // Autonomous wander moves Friday to a safe non-default perch
    expect(ctrl.triggerAutonomousWander()).toBe(true);
    expect(ctrl.getSnapshot().movementIntent.mode).toBe("idle_wander");
    expect(ctrl.getSnapshot().movementIntent.anchor?.id).not.toBe("rest_bottom_right");

    // Sleepy with Zzz -> waking on user.activity clears Zzz & returns home smoothly
    ctrl.transition("sleepy", { expression: "sleepy", force: true, note: "Sleepy" });
    ctrl.triggerSequenceById("sleepy_nod_off");
    for (let i = 0; i < 6; i += 1) {
      fakeNow += 100;
      ctrl.step(0.1);
    }
    expect(ctrl.getSnapshot().activeVfx.some((v) => v.kind === "zzz")).toBe(true);

    ctrl.dispatchEvent({ type: "user.activity", source: "click" });
    expect(ctrl.getSnapshot().state).not.toBe("sleepy");
    expect(ctrl.getSnapshot().activeVfx.some((v) => v.kind === "zzz")).toBe(false);

    // Passive engagement guard: active video prevents idle boredom
    ctrl.dispatchEvent({
      type: "media.state_changed",
      media: { mediaId: "yt-watch", platform: "youtube", state: "playing", volume: 45, muted: false },
    });
    fakeNow += 120_000;
    ctrl.step(0.05);
    expect(ctrl.getSnapshot().state).not.toBe("sleepy");

    // Neural Graph cluster discovery triggers amazement stars burst; routine updates are ignored
    ctrl.dispatchEvent({
      type: "graph.event",
      graph: { action: "node_created", significance: "routine" },
    });
    ctrl.dispatchEvent({
      type: "graph.event",
      graph: { action: "cluster_discovered", count: 5, label: "Causal Memory", significance: "major" },
    });
    expect(ctrl.getSnapshot().expression).toBe("excited");
    expect(ctrl.getSnapshot().activeSequenceId).toBe("amazed_discovery_burst");
    const burstFrame = ctrl.step(0.1);
    expect(burstFrame.seqOffset[1]).toBeGreaterThan(0);
    expect(ctrl.getSnapshot().activeVfx.some((v) => v.kind === "amazement_stars")).toBe(true);
  });

  it("supports switching between Milan 1981 Memphis and preserved Classic Mk-II skins", () => {
    const ctrl = new FridayCharacterController({ persistConfig: false });
    expect(ctrl.getConfig().skin).toBe("memphis");
    expect(FRIDAY_SKINS.memphis.glbUrl).toContain("friday_memphis.glb");
    expect(FRIDAY_SKINS.classic.glbUrl).toContain("friday_v2.glb");

    const switched = ctrl.updateConfig({ skin: "classic" });
    expect(switched.skin).toBe("classic");

    // Invalid persisted skin values safely fall back to base skin
    const sanitized = mergeBehaviorConfig(DEFAULT_BEHAVIOR_CONFIG, {
      skin: "unknown_skin" as typeof DEFAULT_BEHAVIOR_CONFIG.skin,
    });
    expect(sanitized.skin).toBe("memphis");
  });

  it("defaults SFX OFF and sanitizes new living mascot personalization fields", () => {
    expect(DEFAULT_BEHAVIOR_CONFIG.soundEnabled).toBe(false);
    expect(DEFAULT_BEHAVIOR_CONFIG.visibilityMode).toBe("always");
    expect(DEFAULT_BEHAVIOR_CONFIG.ambientPropsEnabled).toBe(true);
    expect(DEFAULT_BEHAVIOR_CONFIG.reducedMotionMode).toBe("system");

    const merged = mergeBehaviorConfig(DEFAULT_BEHAVIOR_CONFIG, {
      visibilityMode: "contextual",
      idleFrequency: 1.8,
      reducedMotionMode: "on",
      preferredPerchId: "peek_right",
    });
    expect(merged.visibilityMode).toBe("contextual");
    expect(merged.idleFrequency).toBe(1);
    expect(merged.reducedMotionMode).toBe("on");
    expect(merged.preferredPerchId).toBe("peek_right");
  });

  it("drives companionPhase, deduplicated reminders, focus mode, streaks, and editorial glances", () => {
    let clock = 10_000;
    const ctrl = new FridayCharacterController({ persistConfig: false, now: () => clock });
    expect(ctrl.getSnapshot().companionPhase).toBe("idle");

    ctrl.setInteracting(true);
    expect(ctrl.getSnapshot().companionPhase).toBe("interacting");
    ctrl.setInteracting(false);

    ctrl.dispatchEvent({ type: "reminder.due", id: "r1", title: "Submit thesis draft" });
    expect(ctrl.getSnapshot().companionPhase).toBe("alert");
    expect(ctrl.getSnapshot().movementIntent.mode).toBe("context_perch");
    expect(ctrl.getSnapshot().lastReactionNote).toContain("Submit thesis");

    // Duplicate alert ID is coalesced cleanly
    ctrl.dispatchEvent({ type: "reminder.acknowledged", id: "r1" });
    expect(ctrl.getSnapshot().state).toBe("happy");
    ctrl.dispatchEvent({ type: "reminder.due", id: "r1", title: "Submit thesis draft" });
    expect(ctrl.getSnapshot().companionPhase).not.toBe("alert");

    // 3 completed reminders trigger playful streak celebration
    ctrl.dispatchEvent({ type: "reminder.completed", id: "a", title: "Task 1" });
    expect(ctrl.getSnapshot().companionPhase).toBe("celebrating");
    ctrl.dispatchEvent({ type: "reminder.completed", id: "b", title: "Task 2" });
    ctrl.dispatchEvent({ type: "reminder.completed", id: "c", title: "Task 3" });
    expect(ctrl.getSnapshot().lastReactionNote).toContain("3 done");

    // Focus mode perches quietly at right edge; ending celebrates completion
    clock += 5000;
    ctrl.dispatchEvent({ type: "focus.started" });
    expect(ctrl.getSnapshot().focusMode).toBe(true);
    expect(ctrl.getSnapshot().movementIntent.anchor?.id).toBe("peek_right");
    ctrl.dispatchEvent({ type: "focus.ended" });
    expect(ctrl.getSnapshot().focusMode).toBe(false);
    expect(ctrl.getSnapshot().lastReactionNote).toContain("Focus session complete");

    // Rich editorial card acknowledgement + cooldown
    clock += 5000;
    ctrl.dispatchEvent({ type: "editorial.rendered", category: "news" });
    expect(ctrl.getSnapshot().lastReactionNote).toBe("News edition ready");
  });

  it("avoids real UI obstacles and snaps magnetically to nearby safe perches", () => {
    const bounds = { minX: 16, maxX: 1200, minY: 64, maxY: 700 };
    const composer = { left: 200, top: 680, right: 1260, bottom: 790 };
    const resolved = resolveObstacleFreePosition({ x: 1180, y: 670 }, 150, bounds, [composer]);
    expect(resolved.y + 150).toBeLessThanOrEqual(composer.top);
    expect(resolved.x).toBeGreaterThanOrEqual(bounds.minX);
    expect(resolved.y).toBeGreaterThanOrEqual(bounds.minY);

    const nearest = findNearestSafeAnchor(0.92, 0.91);
    expect(nearest.id).toBe("rest_bottom_right");
    expect(findNearestSafeAnchor(0.08, 0.9).id).toBe("rest_bottom_left");
  });
});
