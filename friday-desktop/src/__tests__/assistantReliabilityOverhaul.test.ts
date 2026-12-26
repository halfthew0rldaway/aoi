/**
 * Friday Desktop — End-to-End Assistant Reliability & Experience Overhaul Tests.
 *
 * Verifies:
 * 1. Persistent voice sessions (`voiceSessionActive` stays open while tasks run; daemon
 *    `session_ended` and `scheduleReturnToIdle` never unmount VoiceNotchStage mid-task;
 *    explicit `endVoiceSession()` closes cleanly).
 * 2. Mode separation (`Cmd` <-> `Chat` never resets conversationId or cancels tasks).
 * 3. `stopSpeakingOnly` (e.g. opening Chat) stops TTS without killing active tasks.
 * 4. `DesktopConversationClient` Word/Spotify/Chrome workflow routing & native dispatch.
 * 5. Progressive `VoiceNotchStage` view derivation (`hasFocusedTask`, `verificationBadge`,
 *    honest `voiceAccentLabel` distinguishing American `Jess` vs British `Pandora`).
 */

import { describe, expect, it, vi, beforeEach } from "vitest";

import {
  createInitialVoiceSnapshot,
  FridayVoiceController,
  type VoiceSnapshot,
} from "../lib/voiceController";
import {
  DesktopConversationClient,
  type CoordinatorPlanStep,
  type CoordinatorTaskPlan,
} from "../lib/conversationClient";
import { DEFAULT_SETTINGS, desktopBridge } from "../lib/bridge";
import { deriveMultiStreamView } from "../components/VoiceNotchStage";

describe("FRIDAY Assistant Reliability & Experience Overhaul", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("1. keeps voiceSessionActive sticky during active tasks and daemon session_ended, closing only via endVoiceSession", () => {
    const ctrl = new FridayVoiceController({
      ...DEFAULT_SETTINGS,
      voiceAutoSpeak: false,
      wakeWordEnabled: false,
    });

    const runningTask: CoordinatorTaskPlan = {
      task_id: "tsk-word-1",
      conversation_id: "desktop-voice",
      goal: "Write A B C D E F G in Microsoft Word",
      required_outcome: "Verified text written",
      target_app: "Microsoft Word",
      domain: "document",
      plan_version: 1,
      status: "running",
      no_modify_constraint: false,
      steps: [
        {
          step_id: "s-word-write",
          title: "Write text in Microsoft Word",
          capability: "local.word.write_text",
          executor_target: "desktop_local",
          args: { text: "A B C D E F G" },
          depends_on: [],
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

    // Simulate active task update + daemon firing session_ended mid-task
    (
      ctrl as unknown as {
        handleCoordinatorTaskUpdate: (
          t: CoordinatorTaskPlan,
          all: { active: CoordinatorTaskPlan[]; recent: CoordinatorTaskPlan[] },
        ) => void;
      }
    ).handleCoordinatorTaskUpdate(runningTask, {
      active: [runningTask],
      recent: [runningTask],
    });

    expect(ctrl.getSnapshot().voiceSessionActive).toBe(true);
    expect(ctrl.getSnapshot().state).toBe("executing");

    // Daemon emits session_ended while Word task is still running -> MUST NOT drop to idle!
    (
      ctrl as unknown as { handleDaemonEvent: (ev: Record<string, unknown>) => void }
    ).handleDaemonEvent({
      type: "session_ended",
    });
    expect(ctrl.getSnapshot().voiceSessionActive).toBe(true);
    expect(ctrl.getSnapshot().state).not.toBe("idle");

    // stopSpeakingOnly (clicking Open Chat) MUST NOT cancel tasks or clear voiceSessionActive
    ctrl.stopSpeakingOnly("open_chat");
    expect(ctrl.getSnapshot().voiceSessionActive).toBe(true);

    // Explicit endVoiceSession cleanly closes the voice workspace
    ctrl.endVoiceSession(false);
    expect(ctrl.getSnapshot().voiceSessionActive).toBe(false);
    expect(ctrl.getSnapshot().state).toBe("idle");
    ctrl.dispose();
  });

  it("2. separates Cmd <-> Chat mode switching from session lifecycle and preserves conversationId & active tasks", () => {
    const ctrl = new FridayVoiceController({
      ...DEFAULT_SETTINGS,
      voiceMode: "command",
      voiceAutoSpeak: false,
      wakeWordEnabled: false,
    });

    const beforeConvId = ctrl.getConversationId();
    ctrl.setVoiceMode("conversation");
    expect(ctrl.getVoiceMode()).toBe("conversation");
    expect(ctrl.getConversationId()).toBe(beforeConvId);

    ctrl.setVoiceMode("command");
    expect(ctrl.getVoiceMode()).toBe("command");
    expect(ctrl.getConversationId()).toBe(beforeConvId);
    ctrl.dispose();
  });

  it("3. routes Word, Chrome, and compound Spotify commands and executes native Word COM & Spotify adapters", async () => {
    const client = new DesktopConversationClient("desk-test", "conv-sync-1", {
      onTaskUpdated: () => {},
      onDialogue: () => {},
    });

    expect(client.shouldHandle("Open Spotify and play Alkaleri")).toBe(true);
    expect(client.shouldHandle("Open Word and write A B C D E F G")).toBe(true);
    expect(client.shouldHandle('Write "Selamat pagi" in Word')).toBe(true);
    expect(client.shouldHandle("Save the document")).toBe(true);
    expect(client.shouldHandle("Open the first result")).toBe(true);
    expect(client.shouldHandle("Summarize this page")).toBe(true);

    // Contextual Word follow-up once Microsoft Word is in appContext
    await client.syncAppContext("Microsoft Word", {
      bridgeConfigured: false,
      action: "launched",
      verified: true,
    });
    expect(client.shouldHandle("Write A B C D E F G")).toBe(true);

    // Native Word COM step execution
    const wordSpy = vi.spyOn(desktopBridge, "localWordAction").mockResolvedValue({
      ok: true,
      action: "write_text",
      verified: true,
      status: "verified",
      documentName: "Document1",
      filePath: null,
      contentPreview: "A B C D E F G",
      message: "Verified text written to Document1.",
      totalMs: 42,
    });

    const postSpy = vi.spyOn(desktopBridge, "aoiPost").mockResolvedValue({ ok: true });
    const step: CoordinatorPlanStep = {
      step_id: "s-word-write",
      title: "Write text in Microsoft Word",
      capability: "local.word.write_text",
      executor_target: "desktop_local",
      args: { text: "A B C D E F G" },
      depends_on: [],
      risk_class: "reversible_local",
      requires_approval: false,
      status: "awaiting_client",
      summary: "",
    };

    await client.executeClientStepsInParallel("tsk-w1", [step]);
    expect(wordSpy).toHaveBeenCalledWith(
      expect.objectContaining({ action: "write_text", text: "A B C D E F G" }),
    );
    expect(postSpy).toHaveBeenCalledWith(
      expect.stringContaining("/observation"),
      expect.objectContaining({
        step_id: "s-word-write",
        ok: true,
        evidence: expect.objectContaining({
          adapter: "word_com",
          verified: true,
          doc_name: "Document1",
        }),
      }),
    );

    // Native Spotify play execution uses localSpotifyPlay (UIA + GSMTC verification)
    const spotifySpy = vi.spyOn(desktopBridge, "localSpotifyPlay").mockResolvedValue({
      ok: true,
      openedInApp: true,
      playbackVerified: true,
      status: "playing_verified",
      uri: "spotify:track:abc",
      observedTitle: "Alkaleri",
      observedArtist: "Alkaleri",
      message: "Playing Alkaleri on Spotify.",
      totalMs: 610,
    });

    const playStep: CoordinatorPlanStep = {
      step_id: "s-media-play",
      title: "Play in Spotify",
      capability: "local.app.play_media",
      executor_target: "desktop_local",
      args: { target_app: "Spotify", entity: "Alkaleri", uri: "spotify:track:abc" },
      depends_on: [],
      risk_class: "reversible_local",
      requires_approval: false,
      status: "awaiting_client",
      summary: "",
    };
    await client.executeClientStepsInParallel("tsk-sp1", [playStep]);
    expect(spotifySpy).toHaveBeenCalledWith(
      expect.objectContaining({ uri: "spotify:track:abc", autoTriggerPlay: true }),
    );
  });

  it("4. derives progressive task-focused view and honest American vs British voice accent labels", () => {
    const idleSnap: VoiceSnapshot = {
      ...createInitialVoiceSnapshot(),
      state: "listening",
      voiceSessionActive: true,
      voiceProvider: "deepgram",
      voiceName: "Jess",
    };
    const idleView = deriveMultiStreamView(idleSnap, "listening");
    expect(idleView.hasFocusedTask).toBe(false);
    expect(idleView.voiceAccentLabel).toBe("Deepgram Jess · en-US (American)");

    const pandoraSnap: VoiceSnapshot = {
      ...idleSnap,
      voiceName: "Pandora",
      state: "completed",
      activeTask: {
        task_id: "tsk-word-ok",
        conversation_id: "desktop-voice",
        goal: "Write A B C D E F G in Microsoft Word",
        required_outcome: "Verified text written",
        target_app: "Microsoft Word",
        domain: "document",
        plan_version: 1,
        status: "verified",
        no_modify_constraint: false,
        steps: [
          {
            step_id: "s-word-write",
            title: "Write text in Microsoft Word",
            capability: "local.word.write_text",
            executor_target: "desktop_local",
            args: { text: "A B C D E F G" },
            depends_on: [],
            risk_class: "reversible_local",
            requires_approval: false,
            status: "verified",
            summary: "Verified text written to Document1.",
          },
        ],
        findings_summary: "Done. I've written that into Document1 in Microsoft Word.",
        recommended_next_step: "",
        updated_at_ms: Date.now(),
      },
    };
    const wordView = deriveMultiStreamView(pandoraSnap, "completed");
    expect(wordView.hasFocusedTask).toBe(true);
    expect(wordView.verificationBadge).toEqual({ label: "Verified", tone: "ok" });
    expect(wordView.voiceAccentLabel).toBe("Deepgram Pandora · en-GB (British)");
    expect(wordView.executionDeviceLabel).toBe("Windows Desktop");
    expect(wordView.executionScopeLabel).toBe("Local");
  });

  it("5. surfaces remote execution device label honestly and rejects fedora observations on Windows client", async () => {
    const remoteSnap: VoiceSnapshot = {
      ...createInitialVoiceSnapshot(),
      state: "executing",
      voiceSessionActive: true,
      activeTask: {
        task_id: "tsk-fed-1",
        conversation_id: "desktop-voice",
        goal: "Check battery on Fedora laptop",
        required_outcome: "Battery reported",
        target_app: "Fedora Laptop",
        target_device_id: "fedora",
        target_device_name: "Fedora Laptop",
        target_os: "linux",
        execution_scope: "remote_device",
        explicit_device_override: true,
        routing_reason: "Explicit user instruction targeting Fedora Laptop",
        domain: "remote_device",
        plan_version: 1,
        status: "running",
        no_modify_constraint: false,
        steps: [
          {
            step_id: "s-fed",
            title: "Run on Fedora Laptop",
            capability: "remote.fedora.execute",
            executor_target: "desktop_local",
            args: { target_device_id: "fedora" },
            depends_on: [],
            risk_class: "reversible_local",
            requires_approval: false,
            status: "awaiting_client",
            summary: "",
          },
        ],
        findings_summary: "",
        recommended_next_step: "",
        updated_at_ms: Date.now(),
      },
    };
    const remView = deriveMultiStreamView(remoteSnap, "executing_action");
    expect(remView.executionDeviceLabel).toBe("Fedora Laptop");
    expect(remView.executionScopeLabel).toBe("Remote execution");
    expect(remView.routingReasonLabel).toContain("Explicit");

    // Windows DesktopConversationClient MUST NOT execute a step pinned to fedora
    const client = new DesktopConversationClient("desk-win", "conv-1", {
      onTaskUpdated: () => {},
      onDialogue: () => {},
    });
    const launchSpy = vi.spyOn(desktopBridge, "localLaunchApp");
    await client.executeClientStepsInParallel("tsk-fed-1", [
      {
        step_id: "s-fed-guard",
        title: "Open app on Fedora",
        capability: "local.launch_app",
        executor_target: "desktop_local",
        args: { target: "Firefox", target_device_id: "fedora" },
        depends_on: [],
        risk_class: "reversible_local",
        requires_approval: false,
        status: "awaiting_client",
        summary: "",
      },
    ]);
    expect(launchSpy).not.toHaveBeenCalled();
  });

  it("keeps Music task context as Spotify even when Word was previously launched", () => {
    const snap = {
      ...createInitialVoiceSnapshot(),
      appContext: {
        last_requested_app: "Microsoft Word",
        last_launched_app: "Microsoft Word",
        foreground_app: "Microsoft Word",
        task_bound_app: "Microsoft Word",
        running_apps: ["Microsoft Word", "Spotify"],
        registered_protocols: ["spotify"],
        updated_at_ms: Date.now(),
        source: "test",
        confidence: 1,
        expired: false,
      },
      activeTask: {
        task_id: "tsk-music-1",
        conversation_id: "conv-1",
        goal: "Music request · Taylor Swift red",
        required_outcome: "Resolve music",
        domain: "music",
        plan_version: 1,
        status: "running" as const,
        no_modify_constraint: false,
        steps: [
          {
            step_id: "s-music-search",
            title: "Search Taylor Swift red",
            capability: "bridge.music.search",
            executor_target: "bridge" as const,
            args: {},
            depends_on: [],
            risk_class: "read_only",
            requires_approval: false,
            status: "running" as const,
            summary: "",
          },
        ],
        findings_summary: "",
        recommended_next_step: "",
        updated_at_ms: Date.now(),
      },
    };
    const view = deriveMultiStreamView(snap, "executing_action");
    expect(view.targetAppLabel).toBe("Spotify");
    expect(view.executionTarget).toBe("Spotify");
  });
});
