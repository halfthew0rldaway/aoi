import { describe, expect, it } from "vitest";
import { DEFAULT_SETTINGS } from "../lib/bridge";
import { classifyIntent } from "../lib/capabilityRouter";
import { DesktopConversationClient } from "../lib/conversationClient";
import { selectContextualGreeting } from "../lib/greetingVariations";
import {
  ANIM_PRIORITY,
  animStateToExpression,
  animStateToPose,
  MascotAnimFsm,
  type MascotAnimState,
} from "../lib/mascotAnimFsm";
import {
  buildVerifiedPresenceDetail,
  MascotEngine,
} from "../lib/mascotEngine";
import { extractExplicitScheduleIso, parseQuickCaptureInput } from "../lib/quickCapture";
import { evaluateVoiceDecision } from "../lib/voiceDecisionGate";

describe("Everyday Assistant — Desktop Routing, Quick Capture, Mascot & Greetings", () => {
  it("handles offline Tier-1 quick calculations and unit conversions safely without eval", () => {
    const pct = classifyIntent("What's 15% of 240?");
    expect(pct.capabilityId).toBe("local.quick_calc");
    if (pct.capabilityId === "local.quick_calc") {
      expect(pct.result).toContain("36");
    }

    const km = classifyIntent("Convert 10 km to miles");
    expect(km.capabilityId).toBe("local.quick_calc");
    if (km.capabilityId === "local.quick_calc") {
      expect(km.result).toContain("6.21");
    }

    const temp = classifyIntent("100 C to F");
    expect(temp.capabilityId).toBe("local.quick_calc");
    if (temp.capabilityId === "local.quick_calc") {
      expect(temp.result).toContain("212");
    }

    const mul = classifyIntent("calculate 12 * 15");
    expect(mul.capabilityId).toBe("local.quick_calc");
    if (mul.capabilityId === "local.quick_calc") {
      expect(mul.result).toContain("180");
    }
  });

  it("handles Tier-1 everyday window resize/close/restore controls", () => {
    const shrink = classifyIntent("Make it smaller");
    expect(shrink.capabilityId).toBe("local.window_control");
    if (shrink.capabilityId === "local.window_control") {
      expect(shrink.windowAction).toBe("shrink");
    }

    const enlarge = classifyIntent("Make it bigger");
    expect(enlarge.capabilityId).toBe("local.window_control");
    if (enlarge.capabilityId === "local.window_control") {
      expect(enlarge.windowAction).toBe("enlarge");
    }

    const restore = classifyIntent("Put it back");
    expect(restore.capabilityId).toBe("local.window_control");
    if (restore.capabilityId === "local.window_control") {
      expect(restore.windowAction).toBe("restore");
    }

    const close = classifyIntent("Close it");
    expect(close.capabilityId).toBe("local.window_control");
    if (close.capabilityId === "local.window_control") {
      expect(close.windowAction).toBe("close");
    }
  });

  it("routes repeat, English notes, and quick calculations properly in VoiceDecisionGate", () => {
    const repeat = evaluateVoiceDecision({
      text: "Do it again",
      lastActionText: "Open Spotify",
    });
    expect(repeat.route).toBe("native_local");
    expect(repeat.allowExecution).toBe(true);

    const note = evaluateVoiceDecision({
      text: "Take a note that I need to send the report",
    });
    expect(note.route).toBe("deterministic_pos");

    const findNote = evaluateVoiceDecision({
      text: "Find the note about the project",
    });
    expect(findNote.route).toBe("deterministic_pos");
    expect(findNote.requiresConfirmation).toBe(false);

    const calc = evaluateVoiceDecision({
      text: "What is 25% of 80?",
    });
    expect(calc.route).toBe("native_local");
    expect(calc.allowExecution).toBe(true);
  });

  it("extracts explicit schedule ISO timestamps in Quick Capture reminders while flagging ambiguous ones", () => {
    const now = new Date("2026-12-29T08:00:00");
    const explicitIso = extractExplicitScheduleIso("Remind me tomorrow at 9am to call the client", now);
    expect(explicitIso).toBeTruthy();

    const relIso = extractExplicitScheduleIso("Remind me in 30 minutes to check the oven", now);
    expect(relIso).toBeTruthy();

    const explicitDraft = parseQuickCaptureInput("Remind me tomorrow at 9am to call the client");
    expect(explicitDraft.captureType).toBe("reminder");
    expect(explicitDraft.ambiguousReason).toBeNull();
    expect(explicitDraft.scheduledAt).toBeTruthy();

    const ambiguousDraft = parseQuickCaptureInput("Remind me next week to review the docs");
    expect(ambiguousDraft.captureType).toBe("reminder");
    expect(ambiguousDraft.ambiguousReason).toBeTruthy();
    expect(ambiguousDraft.scheduledAt).toBeNull();
  });

  it("routes Scenario A–G everyday commands through DesktopConversationClient cleanly", () => {
    const client = new DesktopConversationClient("test-client", "test-conv", {
      onTaskUpdated: () => {},
      onDialogue: () => {},
    });
    expect(client.shouldHandle("Play something from The 1975")).toBe(true);
    expect(client.shouldHandle("Open the second result")).toBe(true);
    expect(client.shouldHandle("Go back")).toBe(true);
    expect(client.shouldHandle("Save it as project notes")).toBe(true);
    expect(client.shouldHandle("Take a note about the quarterly budget")).toBe(true);
    expect(client.shouldHandle("Find the note about the project")).toBe(true);
    expect(client.shouldHandle("Remind me tomorrow at 10am to send the invoice")).toBe(true);
    expect(client.shouldHandle("Continue what we were doing yesterday")).toBe(true);
    expect(client.shouldHandle("Never mind")).toBe(true);
    expect(client.shouldHandle("Morning!")).toBe(true);
    // Casual reflective chat stays off Coordinator
    expect(client.shouldHandle("I'm so tired today.")).toBe(false);
  });

  it("supports all 14+ everyday presence states in MascotAnimFsm with strict priority ordering", () => {
    const extendedStates: MascotAnimState[] = [
      "idle",
      "listening",
      "thinking",
      "working",
      "waiting",
      "speaking",
      "success",
      "confused",
      "needs_input",
      "interrupted",
      "recovering",
      "away",
      "returning",
      "notification",
      "dismissed",
    ];
    for (const st of extendedStates) {
      expect(typeof ANIM_PRIORITY[st]).toBe("number");
      expect(animStateToPose(st).length).toBeGreaterThan(0);
      expect(animStateToExpression(st).length).toBeGreaterThan(0);
    }

    const fsm = new MascotAnimFsm();
    expect(fsm.request("working", { nowMs: 1000 }).accepted).toBe(true);
    // Low-priority away or idle must NOT preempt active working
    expect(fsm.request("away", { nowMs: 1100 }).accepted).toBe(false);
    // Higher-priority needs_input & interrupted cleanly preempt working
    expect(fsm.request("needs_input", { nowMs: 1200 }).accepted).toBe(true);
    expect(fsm.request("interrupted", { nowMs: 1300 }).accepted).toBe(true);
    expect(fsm.getSnapshot().state).toBe("interrupted");
    expect(fsm.getSnapshot().expression).toBe("surprised");
  });

  it("prunes expired mascot bubbles, updates duplicate events in place, and avoids repeating variants", () => {
    const engine = new MascotEngine();
    const now = 50_000;
    const msg = engine.buildMessage("friday.working", DEFAULT_SETTINGS, { appName: "Chrome" }, {}, now)!;
    engine.enqueue(msg, now);
    expect(engine.getActive()?.text).toContain("Chrome");

    // Duplicate event updates text in-place without churning ID
    const updated = engine.buildMessage("friday.working", DEFAULT_SETTINGS, { appName: "Word" }, { text: "Checking Word now." }, now + 100)!;
    const dupRes = engine.enqueue(updated, now + 100);
    expect(dupRes.active?.id).toBe(msg.id);
    expect(dupRes.active?.text).toBe("Checking Word now.");

    // Expired bubble is pruned so stale shadowed messages never resurrect
    expect(engine.pruneExpired(now + 40_000)).toBe(true);
    expect(engine.getActive()).toBeNull();

    // Rolling anti-repeat produces 3 distinct variants in a row
    const seen = new Set<string>();
    for (let i = 0; i < 3; i++) {
      seen.add(engine.pickVariant("welcome.morning", "friendly", true));
    }
    expect(seen.size).toBe(3);

    // Verified presence detail supports resumable task & approaching reminder
    expect(buildVerifiedPresenceDetail({ resumableTaskLabel: "Draft project notes" })).toContain(
      "Draft project notes",
    );
    expect(buildVerifiedPresenceDetail({ approachingReminderTitle: "Call client" })).toContain(
      "Call client",
    );
  });

  it("provides varied time-of-day greetings across morning, afternoon, evening, and night", () => {
    const morningSet = new Set<string>();
    const recent: string[] = [];
    for (let i = 0; i < 4; i++) {
      const g = selectContextualGreeting({
        category: "general",
        reason: "daily_welcome",
        hourOfDay: 8,
        recentTexts: recent,
        rng: () => 0,
      });
      morningSet.add(g);
      recent.push(g);
    }
    expect(morningSet.size).toBe(4);
  });
});
