import { describe, expect, it, vi } from "vitest";
import {
  DesktopConversationClient,
  normalizeRepeatedCommand,
} from "../lib/conversationClient";
import {
  deriveMultiStreamView,
  humanizePipelineText,
  inferAppFromGoal,
} from "../components/VoiceNotchStage";
import {
  MascotEngine,
  buildVerifiedPresenceDetail,
} from "../lib/mascotEngine";
import { desktopBridge } from "../lib/bridge";
import type { VoiceSnapshot } from "../lib/voiceController";

describe("Conversation Lifecycle, Context Isolation & Mascot Overhaul", () => {
  it("normalizes repeated/punctuated ASR prefixes like 'Spotify. Open Spotify.'", () => {
    expect(normalizeRepeatedCommand("Spotify. Open Spotify.")).toBe("Open Spotify.");
    expect(normalizeRepeatedCommand("Okay, open Chrome.")).toBe("open Chrome.");
    expect(normalizeRepeatedCommand("Spotify — open it.")).toBe("open Spotify.");
    expect(normalizeRepeatedCommand("Word, open Word.")).toBe("open Word.");
  });

  it("infers target app from goal and humanizes internal pipeline labels", () => {
    expect(inferAppFromGoal("Spotify. Open Spotify.")).toBe("Spotify");
    expect(inferAppFromGoal("Open Microsoft Word.")).toBe("Microsoft Word");
    expect(humanizePipelineText("Analyze request with AOI")).toBe("Thinking through your request");
    expect(humanizePipelineText("Answer: Check my schedule")).toBe("Check my schedule");

    const view = deriveMultiStreamView(
      {
        state: "executing",
        voiceMode: "command",
        activeTask: {
          task_id: "tsk-1",
          conversation_id: "c1",
          goal: "Spotify. Open Spotify.",
          required_outcome: "Spotify open",
          domain: "general",
          target_app: null,
          plan_version: 1,
          status: "running",
          no_modify_constraint: false,
          steps: [],
          findings_summary: "",
          recommended_next_step: "",
          updated_at_ms: Date.now(),
        },
        activeTasks: [],
        recentTasks: [],
        appContext: {
          last_requested_app: "Microsoft Word",
          last_launched_app: "Microsoft Word",
          foreground_app: "Microsoft Word",
          task_bound_app: null,
          running_apps: ["Microsoft Word"],
          registered_protocols: [],
          confidence: 0.9,
          expired: false,
        },
        pendingOptions: [],
        micLevel: 0,
        framesArriving: true,
        recoveryState: "HEALTHY",
        voiceProvider: "deepgram",
        voiceName: "Jess",
        globallyMuted: false,
        privacyPaused: false,
      } as unknown as VoiceSnapshot,
      "executing_action",
    );
    expect(view.targetAppLabel).toBe("Spotify");
  });

  it("runs deterministic local app launch offline without mutating revision or seq", async () => {
    const launchSpy = vi
      .spyOn(desktopBridge, "localLaunchApp")
      .mockResolvedValue({ ok: true, status: "launched", message: "Opened Spotify." } as never);
    const client = new DesktopConversationClient("notch-1", "conv-off", {
      onTaskUpdated: vi.fn(),
      onDialogue: vi.fn(),
    });
    expect(client.shouldHandle("Spotify. Open Spotify.")).toBe(true);
    const res = await client.submitUtterance("Spotify. Open Spotify.", {
      bridgeConfigured: false,
    });
    expect(launchSpy).toHaveBeenCalledWith("Spotify");
    expect(res?.task?.domain).toBe("simple_action");
    expect(res?.task?.target_app).toBe("Spotify");
    expect(res?.task?.status).toBe("verified");
    expect(res?.revision).toBe(0);
    expect(res?.latest_seq).toBe(0);
    launchSpy.mockRestore();
  });

  it("supports new mascot bubble categories, no immediate repeat, and verified-only presence", () => {
    const eng = new MascotEngine();
    for (const id of [
      "friday.working",
      "friday.attention",
      "friday.recovery",
      "friday.interrupted",
      "friday.idle",
      "presence.returning_context",
    ] as const) {
      const a = eng.pickVariant(id, "friendly");
      const b = eng.pickVariant(id, "friendly");
      expect(a.length).toBeGreaterThan(0);
      expect(b.length).toBeGreaterThan(0);
      expect(a).not.toBe(b);
    }
    expect(buildVerifiedPresenceDetail({})).toBeNull();
    expect(buildVerifiedPresenceDetail({ spotifyPlayingVerified: true })).toBe(
      "Spotify is still playing.",
    );
    expect(
      buildVerifiedPresenceDetail({ documentSavedVerified: true, documentName: "Notes.docx" }),
    ).toBe("Notes.docx is saved.");
  });
});
