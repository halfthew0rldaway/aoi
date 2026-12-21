import { afterEach, describe, expect, it, vi } from "vitest";
import plugin, {
  REMINDER_CALLBACK_NAMESPACE,
  REMINDER_TOOL_NAMES,
  executeInteractiveCallback,
  parseInteractiveAction,
} from "../src/index.js";

describe("aoi-reminders OpenClaw plugin", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("parses interactive Telegram callback payloads cleanly", () => {
    expect(parseInteractiveAction("aoirem:ack:rem-123456")).toEqual({
      action: "ack",
      reminderId: "rem-123456",
    });
    expect(parseInteractiveAction("aoirem:snooze:rem-123456:30")).toEqual({
      action: "snooze",
      reminderId: "rem-123456",
      minutes: 30,
    });
    expect(parseInteractiveAction("done:rem-abc")).toEqual({
      action: "done",
      reminderId: "rem-abc",
    });
    expect(parseInteractiveAction("aoirem:dismiss:rem-abc:r4")).toEqual({
      action: "dismiss",
      reminderId: "rem-abc",
      expectedRevision: 4,
    });
    expect(parseInteractiveAction("aoirem:snooze:rem-abc:15:r7")).toEqual({
      action: "snooze",
      reminderId: "rem-abc",
      minutes: 15,
      expectedRevision: 7,
    });
    expect(parseInteractiveAction("aoirem:invalid:../escape")).toBeNull();
  });

  it("handles stale HTTP 409 callbacks safely and forwards dismiss + expected_revision", async () => {
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            ok: false,
            error: "revision_conflict",
            current: { id: "rem-stale", title: "Take meds", lifecycle_state: "completed", revision: 3 },
          }),
          { status: 409, headers: { "Content-Type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ ok: true, reminder: { id: "rem-dis", title: "Check mail" } }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );

    const staleOut = await executeInteractiveCallback(
      { baseUrl: "http://127.0.0.1:18895", apiToken: "secret-tok" },
      "aoirem:ack:rem-stale:r1",
    );
    expect(staleOut.handled).toBe(true);
    expect(staleOut.stale).toBe(true);
    expect(staleOut.text).toContain("already updated");

    const disOut = await executeInteractiveCallback(
      { baseUrl: "http://127.0.0.1:18895", apiToken: "secret-tok" },
      "aoirem:dismiss:rem-dis:r2",
    );
    expect(disOut.handled).toBe(true);
    expect(disOut.text).toContain("Dismissed");
    expect(fetchSpy).toHaveBeenLastCalledWith(
      "http://127.0.0.1:18895/api/reminders/rem-dis/dismiss",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ via: "telegram", expected_revision: 2 }),
      }),
    );
  });

  it("forwards inline button callbacks directly to AOI canonical endpoints", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ ok: true, reminder: { id: "rem-wake1", title: "Bangun jam 7" } }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    const ackOut = await executeInteractiveCallback(
      { baseUrl: "http://127.0.0.1:18895", apiToken: "secret-tok" },
      "aoirem:ack:rem-wake1",
    );
    expect(ackOut.handled).toBe(true);
    expect(ackOut.text).toContain("Acknowledged");
    expect(fetchSpy).toHaveBeenCalledWith(
      "http://127.0.0.1:18895/api/reminders/rem-wake1/ack",
      expect.objectContaining({ method: "POST" }),
    );

    const snoozeOut = await executeInteractiveCallback(
      { baseUrl: "http://127.0.0.1:18895", apiToken: "secret-tok" },
      "aoirem:snooze:rem-wake1:10",
    );
    expect(snoozeOut.handled).toBe(true);
    expect(snoozeOut.text).toContain("10m");
  });

  it("registers all 7 canonical tools, /reminders, /remind, and aoirem interactive handler", async () => {
    const tools: string[] = [];
    const commands: Array<{ name: string; handler: (ctx: unknown) => Promise<{ text: string }> }> = [];
    const interactive: Array<{ channel: string; namespace: string; handler: (ctx: unknown) => Promise<unknown> }> = [];
    const hooks: string[] = [];

    const mockApi = {
      pluginConfig: { baseUrl: "http://127.0.0.1:18895", apiToken: "tok-123" },
      registerTool: (tool: { name: string } | ((ctx: unknown) => { name: string }), opts?: { name?: string }) => {
        if (opts?.name) tools.push(opts.name);
        else if (typeof tool === "object" && tool.name) tools.push(tool.name);
      },
      on: (event: string) => hooks.push(event),
      registerCommand: (cmd: { name: string; handler: (ctx: unknown) => Promise<{ text: string }> }) => {
        commands.push(cmd);
      },
      registerInteractiveHandler: (reg: { channel: string; namespace: string; handler: (ctx: unknown) => Promise<unknown> }) => {
        interactive.push(reg);
      },
    };

    plugin.register(mockApi as never);

    expect(tools).toEqual([...REMINDER_TOOL_NAMES]);
    expect(hooks).toContain("before_prompt_build");
    expect(commands.map((c) => c.name)).toEqual(["reminders", "remind"]);
    expect(interactive).toHaveLength(1);
    expect(interactive[0].channel).toBe("telegram");
    expect(interactive[0].namespace).toBe(REMINDER_CALLBACK_NAMESPACE);

    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        JSON.stringify({
          ok: true,
          items: [{ id: "rem-1", title: "Kelas jam 9", scheduled_at_iso: "2026-12-22T09:00:00+07:00", lifecycle_state: "scheduled", priority: "high" }],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );
    const listReply = await commands[0].handler({ args: "upcoming" });
    expect(listReply.text).toContain("Kelas jam 9");
  });
});
