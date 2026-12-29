import { afterEach, describe, expect, it, vi } from "vitest";
import { DEFAULT_SETTINGS, desktopBridge } from "../lib/bridge";
import { selectBestMicrophoneId, uint8ToBase64, type MicDeviceInfo } from "../lib/audioPipeline";
import { classifyIntent } from "../lib/capabilityRouter";
import { buildContextualVocabulary, interpretTranscript } from "../lib/voiceContext";
import {
  createInitialVoiceSnapshot,
  encodePcm16Wav,
  extractReadySentences,
  FridayVoiceController,
  matchWakePhrase,
  stabilizePartialTranscript,
  voiceStateToExpression,
} from "../lib/voiceController";

describe("voiceController helpers", () => {
  it("matches wake phrase variants and extracts inline remainder command", () => {
    expect(matchWakePhrase("Hey Friday open Spotify")).toEqual({
      matched: true,
      remainder: "open spotify",
    });
    expect(matchWakePhrase("hei friday, jam berapa sekarang?")).toEqual({
      matched: true,
      remainder: "jam berapa sekarang",
    });
    expect(matchWakePhrase("just talking about friday night")).toEqual({
      matched: false,
      remainder: "",
    });
  });

  it("extracts streaming sentences cleanly for low-latency TTS", () => {
    const first = extractReadySentences("Hello Bleu! How is your day going? More to come");
    expect(first.sentences).toEqual(["Hello Bleu! How is your day going?"]);
    expect(first.remainder).toBe("More to come");
  });

  it("maps voice states to Friday Mk-II expressions", () => {
    expect(voiceStateToExpression("listening")).toBe("curious");
    expect(voiceStateToExpression("speech_detected")).toBe("curious");
    expect(voiceStateToExpression("clarifying")).toBe("thinking");
    expect(voiceStateToExpression("thinking")).toBe("thinking");
    expect(voiceStateToExpression("speaking")).toBe("happy");
    expect(voiceStateToExpression("interrupted")).toBe("surprised");
    expect(voiceStateToExpression("error")).toBe("annoyed");
  });

  it("routes bilingual voice commands locally with zero LLM latency and keeps VPS queries on AOI", () => {
    expect(classifyIntent("Set volume to 30 percent")).toMatchObject({
      provider: "native_local",
      capabilityId: "local.set_volume",
      level: 30,
    });
    expect(classifyIntent("Set volume ke 45 persen")).toMatchObject({
      provider: "native_local",
      capabilityId: "local.set_volume",
      level: 45,
    });
    expect(classifyIntent("Mute")).toMatchObject({
      provider: "native_local",
      capabilityId: "local.set_mute",
      muted: true,
    });
    expect(classifyIntent("Lock my computer")).toMatchObject({
      provider: "native_local",
      capabilityId: "local.lock_pc",
    });
    expect(classifyIntent("Take a screenshot")).toMatchObject({
      provider: "native_local",
      capabilityId: "local.take_screenshot",
    });
    expect(classifyIntent("Friday, bukain Antigravity.")).toMatchObject({
      provider: "native_local",
      capabilityId: "local.launch_app",
      query: "Antigravity",
    });
    expect(classifyIntent("Tolong focus window Chrome yang tadi.")).toMatchObject({
      provider: "native_local",
      capabilityId: "local.launch_app",
      query: "Chrome",
    });
    expect(classifyIntent("Coba check CPU usage sekarang.")).toMatchObject({
      provider: "native_local",
      capabilityId: "local.device_metrics",
    });
    // VPS memory queries must go to AOI VPS, never local PC metrics
    expect(classifyIntent("Can you check VPS memory usage?")).toMatchObject({
      provider: "aoi_vps",
      capabilityId: "aoi.hybrid_intelligence",
    });
  });

  it("encodes 48kHz Float32 PCM chunks into a valid 16kHz mono 16-bit RIFF/WAVE clip", () => {
    const chunk = new Float32Array(48000);
    for (let i = 0; i < chunk.length; i++) {
      chunk[i] = Math.sin((2 * Math.PI * 440 * i) / 48000) * 0.25;
    }
    const wav = encodePcm16Wav([chunk], 48000, 16000);
    const header = String.fromCharCode(wav[0], wav[1], wav[2], wav[3]);
    const format = String.fromCharCode(wav[8], wav[9], wav[10], wav[11]);
    expect(header).toBe("RIFF");
    expect(format).toBe("WAVE");
    expect(wav.byteLength).toBe(44 + 16000 * 2);
  });

  it("respects Windows Default Microphone in Auto mode and honors explicit user selection", () => {
    const devices: MicDeviceInfo[] = [
      { deviceId: "default", label: "Default", isDefault: true, isBluetoothHandsFree: false, isVirtual: false },
      { deviceId: "hfp-1", label: "Headset (Loops-X08 Hands-Free)", isDefault: false, isBluetoothHandsFree: true, isVirtual: false },
      { deviceId: "vm-1", label: "MAIN VOICEMEETER INPUT", isDefault: false, isBluetoothHandsFree: false, isVirtual: true },
      { deviceId: "realtek-1", label: "mic (Realtek(R) Audio)", isDefault: false, isBluetoothHandsFree: false, isVirtual: false },
    ];
    expect(selectBestMicrophoneId(devices)).toBeUndefined();
    expect(selectBestMicrophoneId(devices, "vm-1")).toBe("vm-1");
    expect(selectBestMicrophoneId(devices, "hfp-1")).toBe("hfp-1");
  });

  it("builds bounded contextual vocabulary and preserves two-layer raw vs interpreted transcript", () => {
    const vocab = buildContextualVocabulary(["Spotify", "Blender", "Chrome"], "Qdrant, CTranslate2", "App.tsx - VS Code");
    expect(vocab.hotwords).toContain("Qdrant");
    expect(vocab.hotwords).toContain("Antigravity");
    expect(vocab.hotwords.split(",").length).toBeLessThanOrEqual(35);

    const highConf = interpretTranscript("Friday, bukain anti gravity dan open claw", 0.91);
    expect(highConf.rawTranscript).toBe("Friday, bukain anti gravity dan open claw");
    expect(highConf.interpretedTranscript).toBe("Friday, bukain Antigravity dan OpenClaw");
    expect(highConf.changed).toBe(true);
    expect(highConf.needsClarification).toBe(false);

    // Low-confidence actionable command must trigger clarification instead of blind execution
    const lowConf = interpretTranscript("lock my computer", 0.38);
    expect(lowConf.needsClarification).toBe(true);
    expect(lowConf.clarificationReason).toContain("Low confidence");
  });

  it("stabilizes streaming partial words without duplication and detects continuation clauses", () => {
    const step1 = stabilizePartialTranscript("", "Friday bukain");
    expect(step1.stableText).toBe("");
    expect(step1.provisionalText).toBe("Friday bukain");

    const step2 = stabilizePartialTranscript("Friday bukain", "Friday bukain Antigravity");
    expect(step2.stableText).toBe("Friday bukain");
    expect(step2.provisionalText).toBe("Antigravity");
    expect(step2.isContinuing).toBe(false);

    const step3 = stabilizePartialTranscript("Open Spotify", "Open Spotify terus");
    expect(step3.isContinuing).toBe(true);

    const b64 = uint8ToBase64(new Uint8Array([82, 73, 70, 70]));
    expect(b64).toBe("UklGRg==");
  });

  it("initializes voice snapshot for active Deepgram Jess migration with Gemini disabled and zero browser fallback", () => {
    const snap = createInitialVoiceSnapshot();
    expect(snap.voiceProvider).toBe("deepgram");
    expect(snap.sttProvider).toBe("deepgram_nova3");
    expect(snap.ttsProvider).toBe("deepgram_jess");
    expect(snap.geminiVoiceStatus).toBe("disabled_temporarily");
    expect(snap.voiceName).toBe("Jess");
    expect(snap.ttsError).toBeNull();
    expect(snap.canRetryTts).toBe(false);
  });
});

describe("FridayVoiceController active-turn blink guard", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("does not clobber active listening state when terminal coordinator task or dialogue arrives", () => {
    vi.useFakeTimers();
    const ctrl = new FridayVoiceController({ ...DEFAULT_SETTINGS });
    const internal = ctrl as unknown as {
      emit: (patch: Record<string, unknown>) => void;
      handleCoordinatorTaskUpdate: (
        task: Record<string, unknown>,
        allTasks?: { active: Record<string, unknown>[]; recent: Record<string, unknown>[] },
      ) => void;
      handleCoordinatorDialogue: (dlg: Record<string, unknown>, task: Record<string, unknown> | null) => void;
    };

    internal.emit({ state: "listening", voiceSessionActive: true });

    const cancelledTask = {
      task_id: "tsk-cancelled-1",
      conversation_id: "c1",
      goal: "Spotify. Open Spotify.",
      domain: "general",
      target_app: "Spotify",
      plan_version: 1,
      status: "cancelled",
      no_modify_constraint: false,
      steps: [],
      findings_summary: "",
      recommended_next_step: "",
      updated_at_ms: Date.now(),
    };

    internal.handleCoordinatorTaskUpdate(cancelledTask, { active: [], recent: [cancelledTask] });
    expect(ctrl.getSnapshot().state).toBe("listening");
    expect(ctrl.getSnapshot().voiceSessionActive).toBe(true);
    expect(ctrl.getSnapshot().recentTasks).toHaveLength(1);

    internal.handleCoordinatorDialogue(
      {
        response_id: "dlg-1",
        category: "completion_summary",
        priority: "background",
        display_text: "Spotify is already open.",
        spoken_text: "",
        speakable: false,
      },
      cancelledTask,
    );
    expect(ctrl.getSnapshot().state).toBe("listening");
    expect(ctrl.getSnapshot().responseText).toBe("Spotify is already open.");

    // Must not blink back to idle after the 2200ms terminal timer window
    vi.advanceTimersByTime(5000);
    expect(ctrl.getSnapshot().state).toBe("listening");

    ctrl.dispose();
  });

  it("hydrates terminal snapshot silently while idle and clears stale pendingOptions hold", () => {
    vi.useFakeTimers();
    const ctrl = new FridayVoiceController({ ...DEFAULT_SETTINGS });
    const internal = ctrl as unknown as {
      emit: (patch: Record<string, unknown>) => void;
      handleCoordinatorTaskUpdate: (
        task: Record<string, unknown>,
        allTasks?: { active: Record<string, unknown>[]; recent: Record<string, unknown>[] },
      ) => void;
      scheduleReturnToIdle: (delayMs: number, gen: number) => void;
      generation: number;
    };

    const verifiedTask = {
      task_id: "tsk-old-verified",
      conversation_id: "c1",
      goal: "Music request · Taylor Swift",
      domain: "music",
      target_app: "Spotify",
      plan_version: 1,
      status: "verified",
      no_modify_constraint: false,
      steps: [],
      findings_summary: "",
      recommended_next_step: "",
      updated_at_ms: Date.now(),
    };

    // Cold-boot terminal snapshot must stay idle (no stuck "Done" pill)
    internal.emit({ pendingOptions: ["Red (3:43)"] });
    internal.handleCoordinatorTaskUpdate(verifiedTask, { active: [], recent: [verifiedTask] });
    expect(ctrl.getSnapshot().state).toBe("idle");
    expect(ctrl.getSnapshot().activeTask?.task_id).toBe("tsk-old-verified");

    // If a real turn finishes in "completed" with leftover options, it must still return to idle
    internal.emit({ state: "completed", pendingOptions: ["Red (3:43)"] });
    internal.scheduleReturnToIdle(1200, internal.generation);
    vi.advanceTimersByTime(1500);
    expect(ctrl.getSnapshot().state).toBe("idle");

    ctrl.dispose();
  });

  it("throttles rapid mic_level daemon bursts while still allowing clean drop to zero", () => {
    vi.useFakeTimers();
    vi.setSystemTime(1000);
    const ctrl = new FridayVoiceController({ ...DEFAULT_SETTINGS });
    const internal = ctrl as unknown as {
      handleDaemonEvent: (evt: Record<string, unknown>) => void;
    };
    const seen: number[] = [];
    const unsub = ctrl.subscribe((s) => seen.push(s.micLevel));

    internal.handleDaemonEvent({ type: "mic_level", level: 0.4 });
    vi.setSystemTime(1020);
    internal.handleDaemonEvent({ type: "mic_level", level: 0.6 }); // within 60ms window -> dropped
    vi.setSystemTime(1070);
    internal.handleDaemonEvent({ type: "mic_level", level: 0.405 }); // delta < 0.015 -> dropped
    vi.setSystemTime(1080);
    internal.handleDaemonEvent({ type: "mic_level", level: 0.62 }); // allowed
    vi.setSystemTime(1090);
    internal.handleDaemonEvent({ type: "mic_level", level: 0 }); // drop-to-zero always allowed

    expect(seen).toEqual([0, 0.4, 0.62, 0]);
    unsub();
    ctrl.dispose();
  });

  it("clears past terminal jobs on return-to-idle and clearPastJobs without wiping live tasks", () => {
    vi.useFakeTimers();
    const ctrl = new FridayVoiceController({ ...DEFAULT_SETTINGS });
    const internal = ctrl as unknown as {
      emit: (p: Record<string, unknown>) => void;
      scheduleReturnToIdle: (ms: number, gen: number) => void;
      generation: number;
    };

    const doneTask = {
      task_id: "t-done",
      conversation_id: "c1",
      goal: "Open Spotify",
      required_outcome: "Spotify open",
      domain: "simple_action",
      plan_version: 1,
      status: "verified",
      no_modify_constraint: false,
      steps: [],
      findings_summary: "Opened Spotify.",
      recommended_next_step: "",
      created_at_ms: 1000,
      updated_at_ms: 2000,
    };
    internal.emit({
      state: "completed",
      activeTask: doneTask,
      activeTasks: [],
      recentTasks: [doneTask],
      finalTranscript: "Open Spotify",
      responseText: "Opened Spotify.",
      errorText: null,
      pendingOptions: ["Red"],
    });
    internal.scheduleReturnToIdle(1200, internal.generation);
    vi.advanceTimersByTime(1400);
    expect(ctrl.getSnapshot().state).toBe("idle");
    expect(ctrl.getSnapshot().activeTask).toBeNull();
    expect(ctrl.getSnapshot().finalTranscript).toBe("");
    expect(ctrl.getSnapshot().responseText).toBe("");
    expect(ctrl.getSnapshot().pendingOptions).toEqual([]);

    // Explicit clearPastJobs also wipes finished recentTasks
    ctrl.clearPastJobs();
    expect(ctrl.getSnapshot().recentTasks).toEqual([]);

    // Return-to-idle must NOT wipe a live running task, while explicit Clear cancels & wipes it
    const liveTask = { ...doneTask, task_id: "t-live", status: "running", findings_summary: "" };
    internal.emit({ state: "executing", activeTask: liveTask, activeTasks: [liveTask] });
    internal.scheduleReturnToIdle(1200, internal.generation);
    vi.advanceTimersByTime(1400);
    expect(ctrl.getSnapshot().activeTask?.task_id).toBe("t-live");
    ctrl.clearPastJobs();
    expect(ctrl.getSnapshot().activeTask).toBeNull();
    expect(ctrl.getSnapshot().activeTasks).toEqual([]);
    ctrl.dispose();
  });

  it("handles mute -> unmute cleanly without poisoning daemonReachable", async () => {
    const ctrl = new FridayVoiceController({
      ...DEFAULT_SETTINGS,
      wakeWordEnabled: true,
      permissions: { ...DEFAULT_SETTINGS.permissions, microphone: true },
    });
    const internal = ctrl as unknown as {
      daemonActive: boolean;
      daemonReachable: boolean;
      emit: (p: Record<string, unknown>) => void;
    };
    internal.daemonActive = true;
    internal.daemonReachable = true;

    const cmdSpy = vi.spyOn(desktopBridge, "voiceDaemonCommand").mockImplementation(async (path) => {
      if (path === "/control/start-listening") return { ok: false, reason: "mic_muted" };
      return { ok: true };
    });

    ctrl.setGlobalMute(true);
    expect(ctrl.getSnapshot().globallyMuted).toBe(true);
    expect(cmdSpy).toHaveBeenCalledWith("/control/mute", { muted: true });

    await ctrl.startListening();
    // Policy refusal must NOT poison daemonReachable
    expect(internal.daemonReachable).toBe(true);
    expect(ctrl.getSnapshot().globallyMuted).toBe(true);

    internal.emit({ engineUsed: "daemon_unavailable" });
    ctrl.setGlobalMute(false);
    expect(ctrl.getSnapshot().globallyMuted).toBe(false);
    expect(ctrl.getSnapshot().errorText).toBeNull();
    expect(ctrl.getSnapshot().engineUsed).toBe("deepgram_nova3");
    expect(cmdSpy).toHaveBeenCalledWith("/control/mute", { muted: false });
    ctrl.dispose();
  });

  it("clears sticky Offline Mode on mic_ready, keeps listening on local_sherpa fallback, and skips remote TTS for wake_ack", async () => {
    const ctrl = new FridayVoiceController({
      ...DEFAULT_SETTINGS,
      aoiBaseUrl: "https://aoi.example.test",
      voiceMiniskydiveEnabled: true,
      wakeWordEnabled: true,
      voiceAutoSpeak: true,
      permissions: { ...DEFAULT_SETTINGS.permissions, microphone: true },
    });
    const internal = ctrl as unknown as {
      emit: (p: Record<string, unknown>) => void;
      handleDaemonEvent: (evt: Record<string, unknown>) => void;
      handleCoordinatorDialogue: (dlg: Record<string, unknown>, task: null) => void;
      enqueueSpeak: (...args: unknown[]) => void;
      stopTtsPlayback: (reason?: string) => void;
    };

    const speakSpy = vi.spyOn(internal, "enqueueSpeak").mockImplementation(() => {});
    const stopSpy = vi.spyOn(internal, "stopTtsPlayback").mockImplementation(() => {});
    const postSpy = vi.spyOn(desktopBridge, "aoiPost").mockResolvedValue({ ok: true });

    // 1) Sticky Offline Mode clears on mic_ready / connected
    internal.emit({ engineUsed: "daemon_unavailable", state: "provider_disconnected", errorText: "lost" });
    internal.handleDaemonEvent({ type: "mic_ready", device: "mic (Realtek(R) Audio)" });
    expect(ctrl.getSnapshot().engineUsed).toBe("deepgram_nova3");
    expect(ctrl.getSnapshot().state).toBe("idle");
    expect(ctrl.getSnapshot().errorText).toBeNull();

    // 2) provider_disconnected with local_sherpa fallback keeps listening hot without error flash
    internal.handleDaemonEvent({ type: "listening", provider: "deepgram_nova3" });
    internal.handleDaemonEvent({
      type: "provider_disconnected",
      error: "ConnectionClosed",
      fallback_policy: "local_sherpa",
    });
    expect(ctrl.getSnapshot().state).toBe("listening");
    expect(ctrl.getSnapshot().engineUsed).toBe("local_sherpa");
    expect(ctrl.getSnapshot().errorText).toBeNull();

    // 3) stt_fallback_activated restores clean listening state
    internal.handleDaemonEvent({ type: "stt_fallback_activated", fallback: "local_sherpa" });
    expect(ctrl.getSnapshot().state).toBe("listening");
    expect(ctrl.getSnapshot().engineUsed).toBe("local_sherpa");

    // 4) wake_detected skips remote TTS cancel when nothing is playing & skips enqueueSpeak for wake_ack
    internal.handleDaemonEvent({ type: "wake_detected", session_id: "sess-1", detect_ms: 12 });
    expect(stopSpy).not.toHaveBeenCalled();
    expect(["Yeah?", "I'm here.", "Go ahead.", "Listening.", "What's up?", "Ready."]).toContain(
      ctrl.getSnapshot().wakeAckText,
    );
    internal.handleCoordinatorDialogue(
      {
        response_id: "wake-1",
        category: "short_ack",
        priority: "interactive",
        mode: "wake_ack",
        display_text: "Hmm? Yeah?",
        spoken_text: "Hmm? Yeah?",
        speakable: true,
        preempt_progress: true,
      },
      null,
    );
    expect(speakSpy).not.toHaveBeenCalled();
    expect(ctrl.getSnapshot().wakeAckText).toBe("Hmm? Yeah?");
    // Wake ack stays strictly local (no redundant /wake HTTP roundtrip or flicker overwrite)
    expect(postSpy).not.toHaveBeenCalled();
    ctrl.dispose();
  });

  it("skips cloud TTS for short filler acks like 'On it.' and recovers stuck partial transcripts via watchdog", async () => {
    vi.useFakeTimers();
    try {
      const ctrl = new FridayVoiceController({
        ...DEFAULT_SETTINGS,
        aoiBaseUrl: "https://aoi.example.test",
        voiceMiniskydiveEnabled: true,
        wakeWordEnabled: true,
        voiceAutoSpeak: true,
        permissions: { ...DEFAULT_SETTINGS.permissions, microphone: true },
      });
      const internal = ctrl as unknown as {
        daemonActive: boolean;
        daemonReachable: boolean;
        handleDaemonEvent: (evt: Record<string, unknown>) => void;
        handleCoordinatorDialogue: (dlg: Record<string, unknown>, task: null) => void;
        enqueueSpeak: (...args: unknown[]) => void;
      };
      internal.daemonActive = true;
      internal.daemonReachable = true;

      const speakSpy = vi.spyOn(internal, "enqueueSpeak").mockImplementation(() => {});
      const cmdSpy = vi.spyOn(desktopBridge, "voiceDaemonCommand").mockResolvedValue({ ok: true });

      // 1) "On it." filler short_ack must NOT trigger slow cloud TTS
      internal.handleCoordinatorDialogue(
        {
          response_id: "ack-1",
          category: "short_ack",
          priority: "interactive",
          mode: "short_ack",
          display_text: "On it.",
          spoken_text: "On it.",
          speakable: true,
          preempt_progress: true,
        },
        null,
      );
      expect(speakSpy).not.toHaveBeenCalled();
      expect(ctrl.getSnapshot().responseText).toBe("On it.");

      // Real multi-sentence answers still speak
      internal.handleCoordinatorDialogue(
        {
          response_id: "ans-1",
          category: "completion_summary",
          priority: "interactive",
          mode: "normal",
          display_text: "There we go. Would you like me to play something?",
          spoken_text: "There we go. Would you like me to play something?",
          speakable: true,
          preempt_progress: false,
        },
        null,
      );
      expect(speakSpy).toHaveBeenCalledTimes(1);

      // 2) Stuck partial transcript "Play" auto-recovers after 9.5s without final_transcription
      internal.handleDaemonEvent({ type: "listening", provider: "deepgram_nova3" });
      internal.handleDaemonEvent({ type: "partial_transcription", text: "Play", provider: "deepgram_nova3" });
      expect(ctrl.getSnapshot().state).toBe("speech_detected");
      expect(ctrl.getSnapshot().partialTranscript).toBe("Play");

      vi.advanceTimersByTime(9600);
      expect(ctrl.getSnapshot().state).toBe("idle");
      expect(ctrl.getSnapshot().partialTranscript).toBe("");
      expect(cmdSpy).toHaveBeenCalledWith("/control/stop-listening", {
        reason: "client_listen_watchdog",
      });
      ctrl.dispose();
    } finally {
      vi.useRealTimers();
    }
  });

  it("never fuzzy-matches 'Open YouTube.' to Unity Hub and re-probes daemon before browser STT fallback", async () => {
    const { resolveContextualEntities } = await import("../lib/phoneticResolver");
    const res = resolveContextualEntities({
      rawTranscript: "Open YouTube.",
      asrConfidence: 1.0,
      installedApps: [{ id: "unity", displayName: "Unity Hub", aliases: ["unity"] }],
    });
    expect(res.actionTier).toBe("preserve_raw");
    expect(res.clarificationPrompt).toBeNull();

    const ctrl = new FridayVoiceController({
      ...DEFAULT_SETTINGS,
      voiceMiniskydiveEnabled: true,
      wakeWordEnabled: true,
      permissions: { ...DEFAULT_SETTINGS.permissions, microphone: true },
    });
    const internal = ctrl as unknown as {
      daemonActive: boolean;
      daemonReachable: boolean;
    };
    internal.daemonActive = true;
    internal.daemonReachable = false;

    const healthSpy = vi
      .spyOn(desktopBridge, "voiceDaemonHealth")
      .mockResolvedValue({ reachable: true } as Awaited<ReturnType<typeof desktopBridge.voiceDaemonHealth>>);
    const cmdSpy = vi
      .spyOn(desktopBridge, "voiceDaemonCommand")
      .mockResolvedValue({ ok: true, session_id: "sess-reprobed" });

    await ctrl.startListening();
    expect(healthSpy).toHaveBeenCalledTimes(1);
    expect(internal.daemonReachable).toBe(true);
    expect(cmdSpy).toHaveBeenCalledWith("/control/start-listening", { reason: "push_to_talk" });
    ctrl.dispose();
  });

  it("cancels and wipes sticky live tasks on clearPastJobs and fast-paths Chrome follow-up searches", async () => {
    const { extractFastChromeSearchQuery } = await import("../lib/voiceController");
    const { normalizeRepeatedCommand } = await import("../lib/conversationClient");

    expect(normalizeRepeatedCommand("And search for Taylor Swift.")).toBe("search for Taylor Swift.");
    expect(extractFastChromeSearchQuery("And search for Taylor Swift.", "Google Chrome")).toBe(
      "Taylor Swift",
    );
    expect(extractFastChromeSearchQuery("And search for Taylor Swift.", "Spotify")).toBeNull();
    expect(extractFastChromeSearchQuery("In Chrome, please search for React hooks.", "")).toBe(
      "React hooks",
    );
    expect(extractFastChromeSearchQuery("Search for Red song", "Google Chrome")).toBeNull();
    expect(extractFastChromeSearchQuery("Search for it.", "Google Chrome")).toBeNull();
    expect(
      extractFastChromeSearchQuery("And search for Taylor Swift on Spotify.", "Google Chrome"),
    ).toBeNull();

    const ctrl = new FridayVoiceController({
      ...DEFAULT_SETTINGS,
      voiceAutoSpeak: false,
      permissions: { ...DEFAULT_SETTINGS.permissions, microphone: true },
    });
    const internal = ctrl as unknown as {
      conversationClient: {
        cancelActiveTask: (modsOnly?: boolean) => Promise<void>;
        clearCompletedTasks: (includeLive?: boolean) => void;
        getAppContext: () => { last_launched_app: string; expired: boolean } | null;
        submitUtterance: (...args: unknown[]) => Promise<unknown>;
        syncAppContext: (...args: unknown[]) => Promise<void>;
      };
      executeInterpretedUtterance: (text: string, gen: number) => Promise<void>;
      generation: number;
      emit: (patch: Record<string, unknown>) => void;
    };

    // 1) clearPastJobs clears completed tasks & pending options WITHOUT cancelling unrelated live tasks (Section 3)
    const cancelSpy = vi.spyOn(internal.conversationClient, "cancelActiveTask").mockResolvedValue();
    const clearSpy = vi.spyOn(internal.conversationClient, "clearCompletedTasks");
    internal.emit({
      state: "executing",
      activeTask: {
        task_id: "task-sticky-1",
        status: "executing",
        goal: "Play Red",
        plan_version: 1,
        steps: [],
      },
      activeTasks: [
        {
          task_id: "task-sticky-1",
          status: "executing",
          goal: "Play Red",
          plan_version: 1,
          steps: [],
        },
      ],
      pendingOptions: ["AriReda"],
    });
    ctrl.clearPastJobs();
    expect(cancelSpy).not.toHaveBeenCalled();
    expect(clearSpy).toHaveBeenCalledWith(false);
    expect(ctrl.getSnapshot().pendingOptions).toEqual([]);

    // 2) "And search for Taylor Swift." with Chrome active calls localOpenUrl without hitting coordinator LLM
    vi.spyOn(internal.conversationClient, "getAppContext").mockReturnValue({
      last_launched_app: "Google Chrome",
      expired: false,
    });
    const submitSpy = vi.spyOn(internal.conversationClient, "submitUtterance");
    vi.spyOn(internal.conversationClient, "syncAppContext").mockResolvedValue();
    const openUrlSpy = vi.spyOn(desktopBridge, "localOpenUrl").mockResolvedValue({
      ok: true,
      status: "ok",
      message: "Opened.",
      capabilityId: "local.open_url",
      provider: "native_local",
      resolveMs: 1,
      execMs: 2,
      totalMs: 3,
    });

    await internal.executeInterpretedUtterance("And search for Taylor Swift.", internal.generation);
    expect(openUrlSpy).toHaveBeenCalledWith("https://www.google.com/search?q=Taylor%20Swift");
    expect(submitSpy).not.toHaveBeenCalled();
    expect(ctrl.getSnapshot().state).toBe("completed");
    ctrl.dispose();
  });

  it("enforces overhaul invariants for incomplete Chrome utterance, offline Spotify search, and cancelled state", async () => {
    const { resolveContextualEntities } = await import("../lib/phoneticResolver");
    const { mapVoiceSnapshotToNotchState, SpeculativeTurnCoordinator } = await import(
      "../lib/miniskydiveAdapter"
    );

    // 1) "Open Chrome and" never triggers Google Chrome vs Google Calendar ambiguity
    const pr = resolveContextualEntities({
      rawTranscript: "Open Chrome and",
      asrConfidence: 0.91,
      installedApps: [
        { id: "chrome", displayName: "Google Chrome", aliases: ["chrome"] },
        { id: "gcal", displayName: "Google Calendar", aliases: ["calendar"] },
      ],
    });
    expect(pr.actionTier).not.toBe("ambiguous");

    // 2) Speculative coordinator holds incomplete trailing "and"
    const spec = new SpeculativeTurnCoordinator();
    const sDec = spec.handleUtterance("Open Chrome and", {
      flags: {
        enabled: true,
        voiceEnabled: true,
        wakewordEnabled: true,
        streamingEnabled: true,
        earlyExecutionEnabled: true,
        computerUseEnabled: false,
        notchEnabled: true,
        nocaExecutionEnabled: false,
      },
      isPartial: true,
      sessionId: "sess-inc",
    });
    expect(sDec.action).toBe("ignore");
    expect(sDec.reason).toBe("incomplete_trailing_clause");

    // 3) Offline Spotify search stays native (never routes to aoi.web_search)
    const routed = classifyIntent("search for Red on Spotify");
    expect(routed.capabilityId).toBe("local.spotify_workflow");

    // 4) Cancelled snapshot maps to "cancelled", never "interrupted" ("Listening")
    const snap = createInitialVoiceSnapshot();
    expect(mapVoiceSnapshotToNotchState({ ...snap, state: "cancelled" })).toBe("cancelled");
  });

  it("strips repeated wake phrases, holds listening on wake-only utterance, and rotates subtle clap/wake acks", async () => {
    const { stripRepeatedWakePhrases } = await import("../lib/voiceController");

    expect(stripRepeatedWakePhrases("Hey Friday, Friday, open Spotify.")).toEqual({
      hadWake: true,
      remainder: "open Spotify.",
    });
    expect(stripRepeatedWakePhrases("Hey Friday.")).toEqual({
      hadWake: true,
      remainder: "",
    });
    expect(stripRepeatedWakePhrases("Open Chrome.")).toEqual({
      hadWake: false,
      remainder: "Open Chrome.",
    });

    const ctrl = new FridayVoiceController({
      ...DEFAULT_SETTINGS,
      voiceAutoSpeak: false,
      permissions: { ...DEFAULT_SETTINGS.permissions, microphone: true },
    });
    const internal = ctrl as unknown as {
      handleDaemonEvent: (evt: Record<string, unknown>) => void;
    };

    // Clap wake_detected sets engineUsed="clap" and subtle ack
    internal.handleDaemonEvent({
      type: "wake_detected",
      trigger: "clap",
      phrase: "double clap",
      detect_ms: 0.1,
      session_id: "sess-clap-1",
    });
    const ack1 = ctrl.getSnapshot().wakeAckText;
    expect(ctrl.getSnapshot().engineUsed).toBe("clap");
    expect(ack1).toBeTruthy();

    // Wake-only final transcript keeps listening with a rotated subtle ack (no empty dispatch)
    await ctrl.handleTranscript("Hey Friday.");
    expect(ctrl.getSnapshot().state).toBe("listening");
    expect(ctrl.getSnapshot().wakeAckText).toBeTruthy();
    expect(ctrl.getSnapshot().wakeAckText).not.toBe(ack1);
    ctrl.dispose();
  });

  it("claims playback once per turn, prefetches next sentence, and stays listening after conversational TTS", async () => {
    const ctrl = new FridayVoiceController({
      ...DEFAULT_SETTINGS,
      aoiBaseUrl: "https://aoi.example.test",
      voiceMiniskydiveEnabled: true,
      wakeWordEnabled: true,
      voiceAutoSpeak: true,
      permissions: { ...DEFAULT_SETTINGS.permissions, microphone: true },
    });
    const internal = ctrl as unknown as {
      daemonActive: boolean;
      daemonReachable: boolean;
      generation: number;
      lastTurnWasConversational: boolean;
      enqueueSpeak: (s: string, gen: number, rid?: string) => void;
      playStreamedGeminiTts: (
        text: string,
        rid: string,
        gen: number,
        clock: unknown,
        prev: number | null,
        prefetch?: unknown,
        onReady?: () => void,
      ) => Promise<{ ok: boolean; fallbackToBatch: boolean }>;
      prefetchedTts: { responseId: string; streamId: string } | null;
    };
    internal.daemonActive = true;
    internal.daemonReachable = true;
    internal.lastTurnWasConversational = true;

    const claimUrls: string[] = [];
    vi.spyOn(desktopBridge, "aoiPost").mockImplementation(async (path) => {
      claimUrls.push(path);
      return { granted: true } as never;
    });
    const cmdSpy = vi.spyOn(desktopBridge, "voiceDaemonCommand").mockResolvedValue({ ok: true });
    vi.spyOn(desktopBridge, "listenTtsStreamChunk").mockResolvedValue(() => {});
    const streamSpy = vi.spyOn(desktopBridge, "aoiVoiceTtsStream").mockResolvedValue(true);

    const seenPrefetches: Array<string | null> = [];
    vi.spyOn(internal, "playStreamedGeminiTts").mockImplementation(
      async (_text, _rid, _gen, _clock, _prev, prefetch, onReady) => {
        const pf = prefetch as { responseId?: string } | null;
        seenPrefetches.push(pf?.responseId ?? null);
        // Simulate audible playback starting -> triggers 1-sentence lookahead prefetch!
        onReady?.();
        await Promise.resolve();
        return { ok: true, fallbackToBatch: false };
      },
    );

    const g = internal.generation;
    internal.enqueueSpeak("Hey Bleu, doing great!", g, "turn-1-s1");
    internal.enqueueSpeak("What are we working on today?", g, "turn-1-s2");

    await vi.waitFor(() => {
      expect(seenPrefetches.length).toBe(2);
    });
    await Promise.resolve();
    await Promise.resolve();

    // 1) Playback claimed ONCE per turn (not once per sentence!)
    expect(claimUrls.filter((u) => u === "/api/voice/playback/claim")).toHaveLength(1);
    // 2) Sentence 2 was prefetched while Sentence 1 played and consumed seamlessly
    expect(seenPrefetches).toEqual([null, "turn-1-s2"]);
    expect(streamSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        text: "What are we working on today?",
        responseId: "turn-1-s2",
      }),
    );
    // 3) Conversational reply keeps daemon + UI in continuous follow-up listening (NOT idle!)
    expect(cmdSpy).toHaveBeenCalledWith(
      "/control/speaking",
      expect.objectContaining({
        speaking: false,
        keep_listening: true,
      }),
    );
    expect(ctrl.getSnapshot().state).toBe("listening");
    expect(ctrl.getSnapshot().voiceSessionActive).toBe(true);
    ctrl.dispose();
  });

  it("never hijacks casual/reflective/opinion conversation into Spotify or POS tasks, and switches smoothly back to commands", async () => {
    const { DesktopConversationClient, isClearlyCasualConversation } = await import(
      "../lib/conversationClient"
    );
    const { evaluateVoiceDecision } = await import("../lib/voiceDecisionGate");
    const { normalizeForSpeech } = await import("../lib/speechNormalizer");

    // 1) Casual / emotional / opinion utterances recognized cleanly
    expect(isClearlyCasualConversation("Hey Friday, how's it going?")).toBe(true);
    expect(isClearlyCasualConversation("I'm so tired today.")).toBe(true);
    expect(isClearlyCasualConversation("What do you think about this?")).toBe(true);
    expect(isClearlyCasualConversation("You know what happened earlier?")).toBe(true);
    expect(isClearlyCasualConversation("Let's talk about something.")).toBe(true);
    expect(isClearlyCasualConversation("Open Spotify.")).toBe(false);
    expect(isClearlyCasualConversation("Play Taylor Swift.")).toBe(false);

    // 2) Casual chat immediately after opening Spotify (music context active) is NOT hijacked
    const client = new DesktopConversationClient("desk-1", "conv-nat", {
      onTaskUpdated: () => {},
      onDialogue: () => {},
    });
    (client as unknown as { slotState: { active_domain: string; awaiting_continuation: boolean } }).slotState = {
      active_domain: "music",
      awaiting_continuation: false,
    };
    expect(client.shouldHandle("I'm so tired today.")).toBe(false);
    expect(client.shouldHandle("What do you think about this?")).toBe(false);
    expect(client.shouldHandle("You know what happened earlier?")).toBe(false);
    // Music follow-up & explicit desktop commands right after still route immediately
    expect(client.shouldHandle("Play Taylor Swift.")).toBe(true);
    expect(client.shouldHandle("Open Word.")).toBe(true);

    // 3) Decision gate routes reflective/opinion chat mentioning task/schedule words to conversational LLM even in command mode
    const decTired = evaluateVoiceDecision({
      text: "I'm so tired of my schedule and tasks today.",
      voiceMode: "command",
    });
    expect(decTired.route).toBe("llm_planner");
    const decOpinion = evaluateVoiceDecision({
      text: "What do you think about Chrome vs Firefox?",
      voiceMode: "command",
    });
    expect(decOpinion.route).toBe("llm_planner");
    // Explicit desktop command right after still hits fast local route
    const decCmd = evaluateVoiceDecision({
      text: "Open Spotify.",
      voiceMode: "command",
    });
    expect(decCmd.route).toBe("native_local");

    // 4) Spoken TTS normalizer cleans .exe filenames, shortcuts, and leaked status prefixes
    expect(normalizeForSpeech("Status: verified. spotify.exe is open, press Ctrl+L.")).toBe(
      "Spotify is open, press Control L.",
    );
    expect(normalizeForSpeech("Step 1 of 2: Opening winword.exe on wifi.")).toBe(
      "Opening Microsoft Word on Wi-Fi.",
    );
  });

  it("handles instant full-duplex barge-in, separates speech pause from task cancel, blocks stale TTS, and chains follow-ups", async () => {
    const { classifySpeechInterruption, stripInterruptionPreamble } = await import(
      "../lib/miniskydiveAdapter"
    );
    const { DesktopConversationClient } = await import("../lib/conversationClient");

    // 1) Separate speech pause vs redirect vs explicit task cancel
    expect(classifySpeechInterruption("Wait, wait, wait.")).toBe("speech_pause");
    expect(classifySpeechInterruption("Hold on.")).toBe("speech_pause");
    expect(classifySpeechInterruption("Stop talking.")).toBe("speech_pause");
    expect(classifySpeechInterruption("Stop for a second.")).toBe("speech_pause");
    expect(classifySpeechInterruption("Wait, wait, wait. Open Chrome instead.")).toBe("redirect");
    expect(stripInterruptionPreamble("Wait, wait, wait. Open Chrome instead.")).toBe(
      "Open Chrome instead.",
    );
    expect(classifySpeechInterruption("Stop what you're doing.")).toBe("task_cancel");
    expect(classifySpeechInterruption("Never mind, cancel that.")).toBe("task_cancel");

    // 2) Chained command during Spotify completion routes straight to Chrome search!
    const coordClient = new DesktopConversationClient("desk-1", "conv-chain", {
      onTaskUpdated: () => {},
      onDialogue: () => {},
    });
    expect(
      coordClient.shouldHandle("Okay, now open Chrome and search for React documentation."),
    ).toBe(true);

    // 3) Instant barge_in silences WebAudio synchronously, transitions to LISTENING, preserves tasks, and blocks stale TTS!
    const ctrl = new FridayVoiceController({
      ...DEFAULT_SETTINGS,
      aoiBaseUrl: "https://aoi.example.test",
      voiceMiniskydiveEnabled: true,
      wakeWordEnabled: true,
      voiceAutoSpeak: true,
      permissions: { ...DEFAULT_SETTINGS.permissions, microphone: true },
    });
    const internal = ctrl as unknown as {
      daemonActive: boolean;
      daemonReachable: boolean;
      generation: number;
      ttsPlaying: boolean;
      ttsGenerating: boolean;
      activeTtsResponseId: string | null;
      ttsStreamNodes: Array<{ onended: unknown; stop: () => void; disconnect: () => void }>;
      handleDaemonEvent: (evt: Record<string, unknown>) => void;
      enqueueSpeak: (s: string, gen: number, rid?: string) => void;
      emit: (patch: Record<string, unknown>) => void;
      conversationClient: {
        cancelActiveTask: (modsOnly?: boolean) => Promise<void>;
        notifyInterrupt: (ms: number, cancelTask?: boolean) => void;
      };
    };
    internal.daemonActive = true;
    internal.daemonReachable = true;

    const nodeStop = vi.fn();
    const nodeDisconnect = vi.fn();
    internal.ttsPlaying = true;
    internal.activeTtsResponseId = "resp-spotify-narration";
    internal.ttsStreamNodes = [{ onended: null, stop: nodeStop, disconnect: nodeDisconnect }];
    internal.emit({
      state: "speaking",
      activeTask: {
        task_id: "task-spotify-done",
        status: "running",
        goal: "Open Spotify",
        plan_version: 1,
        steps: [],
      },
      activeTasks: [
        {
          task_id: "task-spotify-done",
          status: "running",
          goal: "Open Spotify",
          plan_version: 1,
          steps: [],
        },
      ],
    });
    expect(ctrl.getSnapshot().voicePhase).toBe("ASSISTANT_SPEAKING");

    const cancelTtsSpy = vi.spyOn(desktopBridge, "aoiVoiceTtsCancel").mockResolvedValue(undefined as never);
    const cmdSpy = vi.spyOn(desktopBridge, "voiceDaemonCommand").mockResolvedValue({ ok: true });
    const cancelTaskSpy = vi.spyOn(internal.conversationClient, "cancelActiveTask").mockResolvedValue();
    const notifyIntSpy = vi.spyOn(internal.conversationClient, "notifyInterrupt").mockImplementation(() => {});

    // Trigger barge_in while Friday is speaking!
    internal.handleDaemonEvent({
      type: "barge_in",
      via: "speech_vad",
      utterance_id: "utt-barge-1",
      response_id: "resp-spotify-narration",
      speech_onset_to_vad_ms: 64.0,
      vad_to_cancel_ms: 0.4,
      speech_onset_to_listening_ms: 68.5,
    });

    // Audio stopped synchronously, UI immediately in LISTENING, active task preserved, correlated metrics captured!
    expect(nodeStop).toHaveBeenCalledTimes(1);
    expect(nodeDisconnect).toHaveBeenCalledTimes(1);
    expect(ctrl.getSnapshot().state).toBe("listening");
    expect(ctrl.getSnapshot().voicePhase).toBe("LISTENING");
    expect(ctrl.getSnapshot().activeTasks).toHaveLength(1);
    expect(cancelTaskSpy).not.toHaveBeenCalled();
    expect(notifyIntSpy).toHaveBeenCalledWith(expect.any(Number), false);
    expect(ctrl.getSnapshot().lastBargeInMetrics).toMatchObject({
      utteranceId: "utt-barge-1",
      responseId: "resp-spotify-narration",
      via: "speech_vad",
      speechOnsetToVadMs: 64.0,
    });
    expect(ctrl.getSnapshot().lastBargeInMetrics!.ttsCancelToSilenceMs!).toBeLessThan(20);
    // Daemon-originated barge_in must NOT bounce /control/speaking back to daemon
    expect(cmdSpy).not.toHaveBeenCalledWith("/control/speaking", expect.anything());

    // Delayed / out-of-order TTS enqueue for the cancelled responseId MUST be ignored!
    const prevCancelCalls = cancelTtsSpy.mock.calls.length;
    internal.enqueueSpeak("Stale leftover audio", internal.generation, "resp-spotify-narration");
    expect(internal.ttsPlaying).toBe(false);
    expect(cancelTtsSpy.mock.calls.length).toBe(prevCancelCalls);

    // 4) "Wait, wait, wait." stops speech ONLY, stays silently in LISTENING, and NEVER cancels running tasks!
    internal.handleDaemonEvent({
      type: "final_transcription",
      text: "Wait, wait, wait.",
      interruption_kind: "speech_pause",
      is_cancellation: false,
    });
    expect(cancelTaskSpy).not.toHaveBeenCalled();
    expect(ctrl.getSnapshot().state).toBe("listening");
    expect(ctrl.getSnapshot().voicePhase).toBe("LISTENING");
    expect(ctrl.getSnapshot().activeTasks).toHaveLength(1);
    ctrl.dispose();
  });

  it("handles Stop/Clear idempotency, preserves live tasks on Clear, prevents stuck Preparing/Hearing, and survives reload/daemon restart", async () => {
    const { mapVoiceSnapshotToNotchState } = await import("../lib/miniskydiveAdapter");
    const ctrl = new FridayVoiceController({
      ...DEFAULT_SETTINGS,
      permissions: { ...DEFAULT_SETTINGS.permissions, microphone: true },
      wakeWordEnabled: true,
      voiceStreamingEnabled: true,
      aoiBaseUrl: "http://127.0.0.1:8765",
    });
    const internal = ctrl as unknown as {
      daemonActive: boolean;
      daemonReachable: boolean;
      generation: number;
      ttsPlaying: boolean;
      ttsGenerating: boolean;
      activeReqId: string | null;
      handleDaemonEvent: (evt: Record<string, unknown>) => void;
      emit: (patch: Record<string, unknown>) => void;
      conversationClient: {
        handleStreamEvent: (ev: { event: string; seq: number; data: Record<string, unknown> }) => void;
        getAllTasks: () => { active: unknown[]; recent: unknown[] };
      };
    };
    internal.daemonActive = true;
    internal.daemonReachable = true;

    const cmdSpy = vi.spyOn(desktopBridge, "voiceDaemonCommand").mockResolvedValue({ ok: true, state: "wake_listening" });
    vi.spyOn(desktopBridge, "voiceDaemonHealth").mockResolvedValue({
      reachable: true,
      daemonVersion: "2.4.0",
      daemonBootId: "boot-1",
      state: "wake_listening",
      runtimeInitialized: true,
      micConnected: true,
      audioFramesArriving: true,
      wakeModelInitialized: true,
      wakeInferenceActive: true,
      wakeDetectionOperational: true,
      recoveryState: "HEALTHY",
      targetSubsystem: null,
      failureDiagnosis: "",
      recoveryAttempts: 0,
      nextRetryInMs: null,
      audioCondition: "operational",
      captureThreadState: "running",
      inferenceThreadState: "running",
      deviceState: "ready",
      frameSeq: 100,
      processedSeq: 100,
      inferenceSeq: 50,
      lastFrameAgeMs: 12,
      lastProcessedAgeMs: 12,
      lastInferenceAgeMs: 15,
      bufferOccupancy: 0,
      droppedFrames: 0,
      bufferOverruns: 0,
      processingLatencyMs: 0.4,
      preferredDeviceMissing: false,
      policyReason: "active",
      micOpen: true,
      micMuted: false,
      privacyPaused: false,
      privacyPauseReason: "",
      kwsReady: true,
      asrReady: true,
      ttsPrimary: "deepgram",
      wakeEnabled: true,
      micEnabled: true,
      deviceName: "mic (Realtek(R) Audio)",
      sampleRate: 16000,
      captureChannels: 1,
      activeChannels: [0],
      rmsDb: -42,
      peakDb: -35,
      clippingCount: 0,
      fullDuplexMode: "full_duplex",
      lastFailureReason: null,
    });
    vi.spyOn(desktopBridge, "aoiPost").mockResolvedValue({ ok: true });

    // Scenario A/C/E: Stop during AOI processing & TTS returns cleanly through interrupted/STOPPING -> idle (< 500ms) and is idempotent
    internal.ttsPlaying = true;
    internal.ttsGenerating = true;
    internal.activeReqId = "req-aoi-1";
    internal.emit({ state: "speaking", activeSessionId: "sess-1", voiceSessionActive: true });
    const t0 = performance.now();
    expect(ctrl.emergencyCancel("ui_stop")).toBe(true);
    const stopElapsed = performance.now() - t0;
    expect(stopElapsed).toBeLessThan(100);
    expect(ctrl.getSnapshot().state).toBe("interrupted");
    expect(ctrl.getSnapshot().voicePhase).toBe("STOPPING");
    expect(ctrl.getSnapshot().activeSessionId).toBeNull();
    expect(internal.ttsPlaying).toBe(false);
    expect(internal.ttsGenerating).toBe(false);
    // Repeated Stop click immediately after -> safe idempotent no-op!
    expect(ctrl.emergencyCancel("ui_stop")).toBe(false);
    // Settles cleanly to idle within 450ms (< 1s Stop cleanup target)
    await new Promise((r) => setTimeout(r, 420));
    expect(ctrl.getSnapshot().state).toBe("idle");

    // Scenario N: Delayed partial_transcription & provider_connected from stopped sess-1 MUST NOT stick UI in "Hearing…"
    internal.handleDaemonEvent({ type: "provider_connected", session_id: "sess-1", provider: "deepgram_nova3" });
    internal.handleDaemonEvent({ type: "partial_transcription", session_id: "sess-1", text: "stale phantom speech" });
    expect(ctrl.getSnapshot().state).toBe("idle");
    expect(ctrl.getSnapshot().partialTranscript).toBe("");

    // Scenario I/N: Empty final_transcription during Hearing ("speech_detected") returns cleanly to listening (not stuck!)
    internal.emit({ state: "speech_detected", activeSessionId: "sess-2", partialTranscript: "uh" });
    internal.handleDaemonEvent({ type: "final_transcription", session_id: "sess-2", text: "" });
    expect(ctrl.getSnapshot().state).toBe("listening");
    expect(ctrl.getSnapshot().partialTranscript).toBe("");

    // Scenario D/F/Q/V: Clear after error clears finished tasks & error WITHOUT cancelling live task or disabling wake!
    internal.conversationClient.handleStreamEvent({
      event: "conversation.snapshot",
      seq: 5,
      data: {
        conversation_id: "conv-keep",
        revision: 3,
        latest_seq: 5,
        server_boot_id: "srv-1",
        active_task: {
          task_id: "t-live",
          conversation_id: "conv-keep",
          goal: "Long running desktop check",
          required_outcome: "done",
          domain: "pc_diagnostics",
          plan_version: 1,
          status: "running",
          no_modify_constraint: true,
          steps: [],
          findings_summary: "",
          recommended_next_step: "",
          updated_at_ms: Date.now(),
        },
        recent_tasks: [
          {
            task_id: "t-done",
            conversation_id: "conv-keep",
            goal: "Finished task",
            required_outcome: "done",
            domain: "simple_action",
            plan_version: 1,
            status: "verified",
            no_modify_constraint: false,
            steps: [],
            findings_summary: "Done",
            recommended_next_step: "",
            updated_at_ms: Date.now(),
          },
          {
            task_id: "t-live",
            conversation_id: "conv-keep",
            goal: "Long running desktop check",
            required_outcome: "done",
            domain: "pc_diagnostics",
            plan_version: 1,
            status: "running",
            no_modify_constraint: true,
            steps: [],
            findings_summary: "",
            recommended_next_step: "",
            updated_at_ms: Date.now(),
          },
        ],
      },
    });
    internal.emit({ state: "error", errorText: "Temporary STT glitch", wakeActive: true, wakeOperational: true, framesArriving: true });
    ctrl.clearPastJobs();
    ctrl.clearPastJobs(); // Repeated Clear click is idempotent
    expect(ctrl.getSnapshot().errorText).toBeNull();
    expect(ctrl.getSnapshot().activeTasks.map((t) => t.task_id)).toEqual(["t-live"]);
    expect(ctrl.getSnapshot().recentTasks.map((t) => t.task_id)).toEqual(["t-live"]);
    expect(ctrl.getSnapshot().wakeOperational).toBe(true);

    // Scenario M: Backend server restart (new server_boot_id, revision resets to 1) MUST be accepted cleanly!
    internal.conversationClient.handleStreamEvent({
      event: "conversation.snapshot",
      seq: 1,
      data: {
        conversation_id: "conv-keep",
        revision: 1,
        latest_seq: 1,
        server_boot_id: "srv-2-restarted",
        active_task: null,
        recent_tasks: [],
      },
    });
    expect(ctrl.getSnapshot().activeTask).toBeNull();

    // Scenario G / Section 9: Never display "Listening" or "Hearing…" when mic is recovering or unavailable!
    expect(
      mapVoiceSnapshotToNotchState({
        state: "speech_detected",
        partialTranscript: "open spotify",
        errorText: null,
        recoveryState: "REINITIALIZE_CAPTURE",
        recoveryTargetSubsystem: "capture",
        framesArriving: false,
      }),
    ).toBe("recovering_microphone");
    expect(
      mapVoiceSnapshotToNotchState({
        state: "listening",
        partialTranscript: "",
        errorText: null,
        recoveryState: "RECOVERY_FAILED",
        recoveryTargetSubsystem: "capture",
        framesArriving: false,
      }),
    ).toBe("mic_unavailable");

    // Scenario U: Unexpected voice daemon restart (new daemon_boot_id + standby state) clears stuck pre-crash listening!
    internal.emit({ state: "initializing_mic", activeSessionId: "sess-old" });
    internal.handleDaemonEvent({
      type: "connected",
      daemon_boot_id: "boot-2-restarted",
      state: "wake_listening",
      audio_frames_arriving: true,
      wake_detection_operational: true,
      recovery_state: "HEALTHY",
    });
    expect(ctrl.getSnapshot().state).toBe("idle");
    expect(ctrl.getSnapshot().wakeOperational).toBe(true);

    // Scenario T: Notch UI reload (dispose) MUST NOT send /control/emergency-stop to persistent voice daemon!
    cmdSpy.mockClear();
    ctrl.dispose();
    expect(cmdSpy).not.toHaveBeenCalledWith("/control/emergency-stop", expect.anything());
  });

  it("command mode /api/chat/stream reply transitions straight to follow-up listening (keep_listening=true)", async () => {
    const ctrl = new FridayVoiceController({
      ...DEFAULT_SETTINGS,
      aoiBaseUrl: "https://aoi.example.test",
      voiceMiniskydiveEnabled: true,
      wakeWordEnabled: true,
      voiceAutoSpeak: true,
      voiceMode: "command",
      permissions: { ...DEFAULT_SETTINGS.permissions, microphone: true },
    });
    const internal = ctrl as unknown as {
      daemonActive: boolean;
      daemonReachable: boolean;
      generation: number;
      voiceMode: string;
      executeInterpretedUtterance: (text: string, gen: number, conf?: number) => Promise<void>;
      enqueueSpeak: (s: string, gen: number, rid?: string) => void;
      playStreamedGeminiTts: (...args: unknown[]) => Promise<{ ok: boolean; fallbackToBatch: boolean }>;
      conversationClient: { submitUtterance: (...args: unknown[]) => Promise<null> };
      lastTurnWasConversational: boolean;
    };
    internal.daemonActive = true;
    internal.daemonReachable = true;
    internal.voiceMode = "command";
    vi.spyOn(internal.conversationClient, "submitUtterance").mockResolvedValue(null);
    vi.spyOn(desktopBridge, "aoiGet").mockResolvedValue({ threads: [{ id: "thr-1" }] } as never);
    vi.spyOn(desktopBridge, "aoiPost").mockResolvedValue({ granted: true } as never);
    vi.spyOn(desktopBridge, "aoiChatStream").mockResolvedValue(undefined as never);
    const cmdSpy = vi.spyOn(desktopBridge, "voiceDaemonCommand").mockResolvedValue({ ok: true });
    vi.spyOn(internal, "playStreamedGeminiTts").mockResolvedValue({ ok: true, fallbackToBatch: false });

    await internal.executeInterpretedUtterance("just say hello", internal.generation, 0.99);
    // Simulate stream `done` event clearing activeReqId before final TTS playback finishes
    (internal as unknown as { activeReqId: string | null }).activeReqId = null;
    internal.enqueueSpeak("Hey Bleu!", internal.generation, "hello-s1");
    await vi.waitFor(() => {
      expect(cmdSpy).toHaveBeenCalledWith(
        "/control/speaking",
        expect.objectContaining({
          speaking: false,
          keep_listening: true,
        }),
      );
    });
    expect(ctrl.getSnapshot().state).toBe("listening");
    ctrl.dispose();
  });
});
