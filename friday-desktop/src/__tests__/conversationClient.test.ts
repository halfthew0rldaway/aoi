import { describe, expect, it, vi, beforeEach } from "vitest";
import { desktopBridge } from "../lib/bridge";
import {
  DesktopConversationClient,
  type CoordinatorDialogue,
  type CoordinatorTaskPlan,
} from "../lib/conversationClient";

describe("DesktopConversationClient (Friday 3.0)", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("routes multi-step investigations and active-task follow-ups to the coordinator", async () => {
    const updates: Array<CoordinatorTaskPlan | null> = [];
    const dialogues: CoordinatorDialogue[] = [];
    const client = new DesktopConversationClient("desktop-test", "conv-1", {
      onTaskUpdated: (t) => updates.push(t),
      onDialogue: (d) => dialogues.push(d),
    });

    expect(client.shouldHandle("Hey Friday, can you investigate why my PC is running slowly?")).toBe(true);
    expect(client.shouldHandle("Figure out why my network is unstable")).toBe(true);
    expect(client.shouldHandle("Continue where we left off")).toBe(true);
    expect(client.shouldHandle("Open Spotify")).toBe(false);

    const observedPosts: Array<Record<string, unknown>> = [];
    vi.spyOn(desktopBridge, "getLocalDeviceMetrics").mockResolvedValue({
      deviceName: "TestPC",
      osName: "Windows 11",
      cpuBrand: "Ryzen",
      cpuPercent: 26,
      cpuTempC: 54,
      ramUsedGb: 13.8,
      ramTotalGb: 16,
      ramPercent: 86,
      gpu: { available: true, name: "RTX 2060", utilizationPercent: 12 },
      disks: [{ mount: "C:\\", usedGb: 310, totalGb: 500, percent: 62 }],
      battery: { present: false, charging: true, statusLabel: "AC" },
      networkOnline: true,
      netRxKbps: 10,
      netTxKbps: 5,
      fullscreenActive: false,
    });
    vi.spyOn(desktopBridge, "getProcessDiagnostics").mockResolvedValue({
      totalProcessCount: 184,
      topMemory: [
        { name: "chrome.exe", displayName: "Google Chrome", processCount: 16, memoryMb: 4120, cpuPercent: 9.2 },
      ],
      topCpu: [
        { name: "chrome.exe", displayName: "Google Chrome", processCount: 16, memoryMb: 4120, cpuPercent: 9.2 },
      ],
      matchedGroup: {
        name: "chrome",
        displayName: "Google Chrome",
        processCount: 16,
        memoryMb: 4120,
        cpuPercent: 9.2,
      },
      filter: "chrome",
    });

    const aoiPostSpy = vi.spyOn(desktopBridge, "aoiPost").mockImplementation(async (path, payload) => {
      if (path === "/api/conversation/utterance") {
        return {
          ok: true,
          conversation_id: "conv-1",
          turn_id: "turn-1",
          revision: 2,
          interpreted: {
            raw_transcript: String(payload.raw_transcript),
            interpreted_intent: "investigate_pc_performance",
            turn_kind: "new_request",
            confidence: 0.95,
            resolved_references: {},
          },
          dialogue: {
            response_id: "resp-1",
            category: "short_ack",
            priority: "interactive",
            display_text: "Sure. I'll check CPU, memory and Chrome first.",
            spoken_text: "Sure. I'll check CPU, memory and Chrome first.",
            speakable: true,
            playback_owner_client_id: "desktop-test",
          },
          task: {
            task_id: "tsk-1",
            conversation_id: "conv-1",
            goal: "Investigate slow PC",
            required_outcome: "Verified diagnosis",
            domain: "pc_diagnostics",
            plan_version: 1,
            status: "running",
            no_modify_constraint: false,
            steps: [
              {
                step_id: "s-cpu-ram",
                title: "Check CPU and memory",
                capability: "local.diag.cpu_ram",
                executor_target: "desktop_local",
                args: {},
                depends_on: [],
                risk_class: "read_only",
                requires_approval: false,
                status: "awaiting_client",
                summary: "",
              },
              {
                step_id: "s-chrome",
                title: "Check Google Chrome",
                capability: "local.diag.process_group",
                executor_target: "desktop_local",
                args: { target: "chrome", label: "Google Chrome" },
                depends_on: [],
                risk_class: "read_only",
                requires_approval: false,
                status: "awaiting_client",
                summary: "",
              },
            ],
            findings_summary: "",
            recommended_next_step: "",
            updated_at_ms: Date.now(),
          },
          dispatch_to_client: [
            {
              step_id: "s-cpu-ram",
              title: "Check CPU and memory",
              capability: "local.diag.cpu_ram",
              executor_target: "desktop_local",
              args: {},
              depends_on: [],
              risk_class: "read_only",
              requires_approval: false,
              status: "awaiting_client",
              summary: "",
            },
            {
              step_id: "s-chrome",
              title: "Check Google Chrome",
              capability: "local.diag.process_group",
              executor_target: "desktop_local",
              args: { target: "chrome", label: "Google Chrome" },
              depends_on: [],
              risk_class: "read_only",
              requires_approval: false,
              status: "awaiting_client",
              summary: "",
            },
          ],
          pending_question: null,
          latest_seq: 2,
        } as Record<string, unknown>;
      }
      if (path.includes("/observation")) {
        observedPosts.push(payload);
        return { ok: true, verified: true } as Record<string, unknown>;
      }
      return { ok: true } as Record<string, unknown>;
    });

    await client.submitUtterance("Hey Friday, can you investigate why my PC is running slowly?", {
      bridgeConfigured: true,
    });
    // Wait a tick for parallel local step workers to finish posting observations
    await new Promise((r) => setTimeout(r, 30));

    expect(aoiPostSpy).toHaveBeenCalled();
    expect(dialogues.length).toBe(1);
    expect(updates.length).toBeGreaterThanOrEqual(1);
    expect(observedPosts.length).toBe(2);
    const stepIds = new Set(observedPosts.map((p) => p.step_id));
    expect(stepIds).toEqual(new Set(["s-cpu-ram", "s-chrome"]));
    // While task is live, mid-task follow-ups stay routed to Coordinator
    expect(client.shouldHandle("What's the most likely cause so far?")).toBe(true);
    expect(client.shouldHandle("Also check startup apps")).toBe(true);
    expect(client.shouldHandle("Don't change anything yet. Just tell me what you found.")).toBe(true);
  });

  it("falls back cleanly to real local parallel diagnostics when AOI Bridge is offline", async () => {
    vi.spyOn(desktopBridge, "getLocalDeviceMetrics").mockResolvedValue({
      deviceName: "TestPC",
      osName: "Windows 11",
      cpuBrand: "Ryzen",
      cpuPercent: 18,
      cpuTempC: 48,
      ramUsedGb: 8.2,
      ramTotalGb: 16,
      ramPercent: 51,
      gpu: { available: false, name: "Unavailable" },
      disks: [],
      battery: { present: false, charging: true, statusLabel: "AC" },
      networkOnline: true,
      netRxKbps: 0,
      netTxKbps: 0,
      fullscreenActive: false,
    });
    vi.spyOn(desktopBridge, "getProcessDiagnostics").mockResolvedValue({
      totalProcessCount: 120,
      topMemory: [{ name: "code.exe", displayName: "Visual Studio Code", processCount: 8, memoryMb: 1120, cpuPercent: 3.1 }],
      topCpu: [],
      matchedGroup: null,
      filter: null,
    });
    const dialogues: CoordinatorDialogue[] = [];
    const client = new DesktopConversationClient("desktop-off", "conv-off", {
      onTaskUpdated: () => {},
      onDialogue: (d) => dialogues.push(d),
    });

    const res = await client.submitUtterance("Why is my PC slow?", { bridgeConfigured: false });
    expect(res?.ok).toBe(true);
    expect(res?.task?.status).toBe("verified");
    expect(dialogues[0]?.display_text).toContain("CPU 18%");
  });

  it("handles Web-initiated SSE client dispatches and deduplicates replayed dialogues", async () => {
    vi.spyOn(desktopBridge, "getStartupApps").mockResolvedValue({
      count: 4,
      items: [{ name: "Discord", command: "discord.exe", source: "hkcu_run" }],
    });
    const posted: Array<Record<string, unknown>> = [];
    vi.spyOn(desktopBridge, "aoiPost").mockImplementation(async (_path, payload) => {
      posted.push(payload);
      return { ok: true, verified: true } as Record<string, unknown>;
    });

    const dialogues: CoordinatorDialogue[] = [];
    const client = new DesktopConversationClient("desktop-sse", "conv-web", {
      onTaskUpdated: () => {},
      onDialogue: (d) => dialogues.push(d),
    });

    // Simulate Web-initiated SSE step dispatch arriving from Rust aoi-conversation-event
    client.handleStreamEvent({
      event: "task.progress",
      seq: 10,
      data: {
        revision: 3,
        conversation_id: "conv-web",
        task_id: "tsk-web-1",
        payload: {
          kind: "dispatch_client_step",
          step: {
            step_id: "s-startup",
            title: "Inspect startup apps",
            capability: "local.diag.startup_apps",
            executor_target: "desktop_local",
            args: {},
            depends_on: [],
            risk_class: "read_only",
            requires_approval: false,
            status: "awaiting_client",
            summary: "",
          },
        },
      },
    });
    await new Promise((r) => setTimeout(r, 30));
    expect(posted.length).toBe(1);
    expect(posted[0].step_id).toBe("s-startup");

    // Duplicate or stale dialogue event must NEVER fire twice
    const dlgEvt = {
      event: "dialogue.response_ready",
      seq: 11,
      data: {
        revision: 4,
        conversation_id: "conv-web",
        payload: {
          response_id: "resp-dedup-1",
          category: "progress_update",
          priority: "background",
          display_text: "Found 4 startup apps.",
          spoken_text: "Found 4 startup apps.",
          speakable: true,
        },
      },
    };
    client.handleStreamEvent(dlgEvt);
    client.handleStreamEvent({ ...dlgEvt, seq: 11 }); // stale seq
    client.handleStreamEvent({ ...dlgEvt, seq: 12, data: { ...dlgEvt.data, revision: 5 } }); // duplicate response_id
    expect(dialogues.length).toBe(1);
  });

  it("produces varied wake acknowledgements with duplicate protection and catches incomplete utterances", async () => {
    const dialogues: CoordinatorDialogue[] = [];
    const client = new DesktopConversationClient("desktop-wake", "conv-wake", {
      onTaskUpdated: () => {},
      onDialogue: (d) => dialogues.push(d),
    });

    expect(client.shouldHandle("Could you open...")).toBe(true);
    const w1 = await client.triggerWakeAcknowledgement({ bridgeConfigured: false, detectMs: 14 });
    expect(w1?.mode).toBe("wake_ack");
    expect(w1?.display_text).toBe("Hmm? Yeah? Need a hand?");
    // Rapid retrigger within 1800ms deduplicates cleanly
    const wDup = await client.triggerWakeAcknowledgement({ bridgeConfigured: false, detectMs: 15 });
    expect(wDup).toBeNull();
    expect(dialogues.length).toBe(1);
  });
});
