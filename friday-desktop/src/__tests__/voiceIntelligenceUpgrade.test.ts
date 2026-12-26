import { describe, expect, it } from "vitest";
import { createInitialVoiceSnapshot } from "../lib/voiceController";
import { deriveMultiStreamView } from "../components/VoiceNotchStage";
import { DesktopConversationClient, createInitialStreamsMap } from "../lib/conversationClient";
import { getTargetExpandedDimensions } from "../lib/motionController";

describe("Friday Voice Intelligence Upgrade (Multi-Stream & Context Routing)", () => {
  it("routes contextual playback, follow-ups, target switches, and concurrent checks to ConversationCoordinator", () => {
    const client = new DesktopConversationClient("desk-test", "conv-1", {
      onTaskUpdated: () => {},
      onDialogue: () => {},
    });
    // Single-app launches route through Coordinator so multi-turn app context continuity is preserved
    expect(client.shouldHandle("Open Spotify.")).toBe(true);
    // Contextual playback, target switching, follow-ups, lyrics search, and concurrent checks go to Coordinator
    expect(client.shouldHandle("Play Alkaleri.")).toBe(true);
    expect(client.shouldHandle("Play Alkaleri on YouTube.")).toBe(true);
    expect(client.shouldHandle("Wait, use YouTube instead.")).toBe(true);
    expect(client.shouldHandle("Play their latest album.")).toBe(true);
    expect(client.shouldHandle("Skip this.")).toBe(true);
    expect(client.shouldHandle("Search for Alkaleri lyrics.")).toBe(true);
    expect(client.shouldHandle("Also check my network status.")).toBe(true);
  });

  it("derives independent concurrent stream states without faking Listening when mic is unhealthy", () => {
    const snap = createInitialVoiceSnapshot();
    snap.state = "executing";
    snap.framesArriving = true;
    snap.recoveryState = "HEALTHY";
    snap.micLevel = 0.25;
    snap.finalTranscript = "Play Alkaleri";
    snap.appContext = {
      last_requested_app: "Spotify",
      last_launched_app: "Spotify",
      foreground_app: "Spotify",
      task_bound_app: "Spotify",
      running_apps: ["Spotify"],
      registered_protocols: ["spotify:"],
      confidence: 0.96,
      expired: false,
    };
    snap.streams = {
      ...createInitialStreamsMap(),
      understanding: {
        stream_id: "understanding",
        status: "completed",
        headline: "Media Play · Alkaleri",
        detail: "Target: Spotify (previous app launch)",
        meta: { target: { target_app: "Spotify", context_source: "previous_app_launch" } },
        updated_at_ms: Date.now(),
      },
      execution: {
        stream_id: "execution",
        status: "waiting_external",
        headline: "Play in Spotify",
        detail: "Waiting for Spotify…",
        meta: { target_app: "Spotify", adapter: "spotify_uri_direct" },
        updated_at_ms: Date.now(),
      },
    };
    snap.activeTask = {
      task_id: "tsk-1",
      parent_task_id: "tsk-0",
      target_app: "Spotify",
      conversation_id: "conv-1",
      goal: "Play Alkaleri on Spotify",
      required_outcome: "Alkaleri playing in Spotify",
      domain: "media_playback",
      plan_version: 1,
      status: "running",
      no_modify_constraint: false,
      steps: [
        {
          step_id: "s-media-resolve",
          title: "Resolve Alkaleri for Spotify",
          capability: "bridge.media.resolve_uri",
          executor_target: "bridge",
          args: {},
          depends_on: [],
          risk_class: "read_only",
          requires_approval: false,
          status: "verified",
          summary: "Resolved URI",
        },
        {
          step_id: "s-media-play",
          title: "Play in Spotify",
          capability: "local.app.play_media",
          executor_target: "desktop_local",
          args: { target_app: "Spotify" },
          depends_on: ["s-media-resolve"],
          risk_class: "reversible_local",
          requires_approval: false,
          status: "awaiting_client",
          summary: "",
        },
      ],
      findings_summary: "",
      recommended_next_step: "",
      updated_at_ms: Date.now(),
    };

    const view = deriveMultiStreamView(snap, "executing_action");
    expect(view.targetAppLabel).toBe("Spotify");
    expect(view.contextSourceLabel).toBe("Previous app launch");
    expect(view.executionActive).toBe(true);
    expect(view.executionStatus).toBe("Waiting for Spotify");
    expect(view.planningStatus).toBe("Plan v1");

    // Honest mic guard: if mic is unavailable, Audio stream MUST NOT claim Listening
    const brokenMicSnap = { ...snap, state: "listening" as const, framesArriving: false, recoveryState: "RECOVERY_FAILED" };
    const brokenView = deriveMultiStreamView(brokenMicSnap, "mic_unavailable");
    expect(brokenView.audioActive).toBe(false);
    expect(brokenView.audioStatus).toBe("Microphone unavailable");
  });

  it("allocates spacious multi-stream voice workspace dimensions when voice is active", () => {
    const dims = getTargetExpandedDimensions("media", {
      chatOpen: false,
      lyricsOpen: false,
      voiceBusy: true,
    });
    expect(dims.width).toBeGreaterThanOrEqual(720);
    expect(dims.height).toBeGreaterThanOrEqual(340);
  });
});
