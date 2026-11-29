import { beforeEach, describe, expect, it, vi } from "vitest";
import plugin, { ARTIFACT_SPEC_SCHEMA } from "../src/index.js";

function findFormulaCellSchema(value: unknown): Record<string, unknown> | undefined {
  if (Array.isArray(value)) {
    for (const nested of value) {
      const found = findFormulaCellSchema(nested);
      if (found) return found;
    }
    return undefined;
  }
  if (typeof value !== "object" || value === null) return undefined;
  const record = value as Record<string, unknown>;
  const properties = record.properties;
  if (typeof properties === "object" && properties !== null && !Array.isArray(properties)) {
    const fields = properties as Record<string, unknown>;
    const type = fields.type as Record<string, unknown> | undefined;
    const formula = fields.formula as Record<string, unknown> | undefined;
    if (type?.const === "formula" && formula?.type === "string") return record;
  }
  for (const nested of Object.values(record)) {
    const found = findFormulaCellSchema(nested);
    if (found) return found;
  }
  return undefined;
}

const artifact = {
  id: "Abcdefghijklmnopqrstuvwx",
  filename: "sample.pdf",
  format: "pdf",
  mime_type: "application/pdf",
  size_bytes: 1024,
  sha256: "a".repeat(64),
  turn_id: "server-record-turn",
  parent_id: null,
  version: 1,
  status: "complete",
};

function createPluginHarness(fetchMock: typeof fetch) {
  vi.stubGlobal("fetch", fetchMock);
  const toolFactories: Array<(context: unknown) => Record<string, unknown>> = [];
  const hooks = new Map<string, (...args: unknown[]) => unknown>();
  const api = {
    id: "aoi-artifacts",
    pluginConfig: { baseUrl: "https://aoi.example", apiToken: "resolved-secret-ref-token" },
    registerTool: vi.fn((factory: (context: unknown) => Record<string, unknown>) => {
      toolFactories.push(factory);
    }),
    on: vi.fn((name: string, handler: (...args: unknown[]) => unknown) => {
      hooks.set(name, handler);
    }),
  };

  (plugin as unknown as { register(api: unknown): void }).register(api);
  const tools = toolFactories.map((factory) => factory({ sessionId: "session-current", sessionKey: "agent:friday:test" }));
  const byName = new Map(tools.map((tool) => [tool.name, tool]));

  return { api, byName, hooks };
}

describe("AOI artifact adapter", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });

  it("allows typed XLSX formulas while leaving formula validation to the service", () => {
    const formulaCell = findFormulaCellSchema(ARTIFACT_SPEC_SCHEMA);

    expect(formulaCell).toMatchObject({
      additionalProperties: false,
      properties: {
        type: { const: "formula" },
        formula: { type: "string", minLength: 2, maxLength: 512 },
      },
    });
  });

  it("registers the five fixed actions without exposing credentials or turn ids as model arguments", () => {
    const { byName } = createPluginHarness(fetch);

    expect([...byName.keys()].sort()).toEqual([
      "convert_artifact",
      "create_artifact",
      "deliver_artifact",
      "get_artifact_capabilities",
      "revise_artifact",
    ]);
    for (const tool of byName.values()) {
      const schema = tool.parameters as { properties?: Record<string, unknown> };
      expect(schema.properties).not.toHaveProperty("apiToken");
      expect(schema.properties).not.toHaveProperty("baseUrl");
      expect(schema.properties).not.toHaveProperty("turn_id");
    }
  });

  it("maps create to the service and carries the host tool-call correlation id", async () => {
    const response = { ...artifact, turn_id: "tool-call-49" };
    const fetchMock = vi.fn(async () => ({ ok: true, status: 201, json: async () => response }) as Response);
    const { byName } = createPluginHarness(fetchMock as typeof fetch);
    const spec = { format: "pdf", title: "Sample", content: [{ type: "paragraph", text: "Hello" }] };
    const tool = byName.get("create_artifact")!;
    const result = await (tool.execute as (...args: unknown[]) => Promise<{ details: Record<string, unknown> }>) (
      "tool-call-49",
      { spec },
    );

    expect(fetchMock).toHaveBeenCalledWith(
      "https://aoi.example/api/artifacts",
      expect.objectContaining({
        method: "POST",
        headers: expect.objectContaining({
          Authorization: "Bearer resolved-secret-ref-token",
          "Content-Type": "application/json",
        }),
        body: JSON.stringify({
          conversation_id: "session-current",
          turn_id: "tool-call-49",
          spec,
        }),
      }),
    );
    expect(result.details).toMatchObject({ ok: true, turn_id: "tool-call-49", artifact: { id: response.id } });
  });

  it("does not return an artifact recorded for another tool invocation", async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, status: 201, json: async () => ({ ...artifact, turn_id: "a-different-turn" }) }) as Response);
    const { byName } = createPluginHarness(fetchMock as typeof fetch);
    const tool = byName.get("create_artifact")!;
    const result = await (tool.execute as Function)("tool-call-current", { spec: { format: "pdf", title: "Sample" } });

    expect(result.details).toMatchObject({ ok: false, status: 502, turn_id: "tool-call-current" });
    expect(result.details).not.toHaveProperty("artifact");
  });

  it("maps revise, convert, delivery, and capability actions to their fixed service routes", async () => {
    const fetchMock = vi.fn(async (_url: string | URL | Request, init?: RequestInit) => ({
      ok: true,
      status: 200,
      json: async () => init?.method === "GET" ? { formats: {} } : { ok: true, delivered: true },
    }) as Response);
    const { byName } = createPluginHarness(fetchMock as typeof fetch);

    await (byName.get("revise_artifact")!.execute as Function)("call-revise", { artifact_id: artifact.id, spec: { format: "pdf", title: "v2" } });
    await (byName.get("convert_artifact")!.execute as Function)("call-convert", { artifact_id: artifact.id, target_format: "txt" });
    const delivery = await (byName.get("deliver_artifact")!.execute as Function)("call-deliver", { artifact_id: artifact.id, caption: "Here" });
    await (byName.get("get_artifact_capabilities")!.execute as Function)("call-caps", {});

    expect(fetchMock.mock.calls.map(([url, init]) => [String(url), init?.method])).toEqual([
      [`https://aoi.example/api/artifacts/${artifact.id}/revise`, "POST"],
      [`https://aoi.example/api/artifacts/${artifact.id}/convert`, "POST"],
      ["https://aoi.example/api/ops/telegram/send-document", "POST"],
      ["https://aoi.example/api/artifacts/capabilities", "GET"],
    ]);
    const reviseBody = JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body));
    expect(reviseBody.turn_id).toBe("call-revise");
    expect(JSON.parse(String(fetchMock.mock.calls[1]?.[1]?.body))).toMatchObject({ turn_id: "call-convert", target_format: "txt" });
    expect(JSON.parse(String(fetchMock.mock.calls[2]?.[1]?.body))).toEqual({ artifact_id: artifact.id, caption: "Here" });
    expect(delivery.details).toMatchObject({ ok: true, turn_id: "call-deliver", result: { ok: true, delivered: true } });
  });

  it("passes the tool cancellation signal to fetch", async () => {
    const controller = new AbortController();
    const fetchMock = vi.fn((_url: string | URL | Request, init?: RequestInit) => {
      expect(init?.signal).toBe(controller.signal);
      return Promise.reject(new DOMException("Aborted", "AbortError"));
    });
    const { byName } = createPluginHarness(fetchMock as typeof fetch);
    const tool = byName.get("get_artifact_capabilities")!;

    await expect((tool.execute as Function)("call-abort", {}, controller.signal)).rejects.toMatchObject({ name: "AbortError" });
    expect(fetchMock).toHaveBeenCalledOnce();
  });

  it("returns a failed service status without reporting an artifact", async () => {
    const fetchMock = vi.fn(async () => ({ ok: false, status: 503, json: async () => ({ detail: "renderer unavailable" }) }) as Response);
    const { byName } = createPluginHarness(fetchMock as typeof fetch);
    const tool = byName.get("create_artifact")!;
    const result = await (tool.execute as Function)("call-failed", { spec: { format: "pdf", title: "Sample" } });

    expect(result.details).toMatchObject({ ok: false, status: 503, turn_id: "call-failed", error: "renderer unavailable" });
    expect(result.details).not.toHaveProperty("artifact");
  });

  it("does not report delivery success without a Telegram receipt", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      status: 200,
      json: async () => ({ ok: false, delivered: false, delivery_method: "unavailable", error: "missing_credentials" }),
    }) as Response);
    const { byName } = createPluginHarness(fetchMock as typeof fetch);
    const tool = byName.get("deliver_artifact")!;
    const result = await (tool.execute as Function)("call-delivery-failed", { artifact_id: artifact.id });

    expect(result.details).toMatchObject({
      ok: false,
      status: 502,
      turn_id: "call-delivery-failed",
      error: "Telegram did not confirm artifact delivery",
    });
    expect(result.details).not.toMatchObject({ ok: true });
  });

  it("appends canonical identity to system context without changing prompt or loaded history", () => {
    const { hooks } = createPluginHarness(fetch);
    const event = {
      prompt: "What should I be called?",
      currentUserMessageId: "turn-current",
      messages: [{ role: "user", content: "Historical alias: nu" }],
    };
    const originalMessages = structuredClone(event.messages);
    const result = hooks.get("before_prompt_build")!(event, { sessionKey: "agent:friday:test" }) as Record<string, string>;

    expect(result.appendSystemContext).toContain("Bleu");
    expect(event.prompt).toBe("What should I be called?");
    expect(event.messages).toEqual(originalMessages);
    expect(result).not.toHaveProperty("messages");
  });

  it("allows one delivery only after a direct user send request in that run", () => {
    const { hooks } = createPluginHarness(fetch);
    const beforePromptBuild = hooks.get("before_prompt_build")! as Function;
    const beforeToolCall = hooks.get("before_tool_call")! as Function;
    const toolEvent = { toolName: "deliver_artifact", params: { artifact_id: artifact.id } };

    expect(beforeToolCall(toolEvent, { sessionKey: "agent:friday:test", runId: "run-no-request" })).toMatchObject({
      block: true,
    });
    beforePromptBuild(
      {
        prompt: "",
        currentUserMessage: "How do I send a PDF?",
        currentUserMessageId: "question-turn",
        messages: [],
      },
      { sessionKey: "agent:friday:test", runId: "run-question" },
    );
    expect(beforeToolCall(toolEvent, { sessionKey: "agent:friday:test", runId: "run-question" })).toMatchObject({
      block: true,
    });

    beforePromptBuild(
      {
        prompt: "",
        currentUserMessage: "Please send this PDF to Telegram.",
        currentUserMessageId: "send-turn",
        messages: [],
      },
      { sessionKey: "agent:friday:test", runId: "run-explicit-send" },
    );
    const runContext = { sessionKey: "agent:friday:test", runId: "run-explicit-send" };
    expect(beforeToolCall(toolEvent, runContext)).toBeUndefined();
    expect(beforeToolCall(toolEvent, runContext)).toMatchObject({ block: true });

    beforePromptBuild(
      {
        prompt: "",
        currentUserMessage: "Create a PDF and send it to Telegram.",
        currentUserMessageId: "create-send-turn",
        messages: [],
      },
      { sessionKey: "agent:friday:test", runId: "run-create-send" },
    );
    expect(beforeToolCall(toolEvent, { sessionKey: "agent:friday:test", runId: "run-create-send" })).toBeUndefined();

    beforePromptBuild(
      {
        prompt: "",
        currentUserMessage: "Buatkan PDF lalu kirimkan ke Telegram.",
        currentUserMessageId: "create-send-id-turn",
        messages: [],
      },
      { sessionKey: "agent:friday:test", runId: "run-create-send-id" },
    );
    expect(beforeToolCall(toolEvent, { sessionKey: "agent:friday:test", runId: "run-create-send-id" })).toBeUndefined();

    beforePromptBuild(
      {
        prompt: "",
        currentUserMessage: "Can you send this to Telegram? Actually, don't send it yet.",
        currentUserMessageId: "cancelled-send-turn",
        messages: [],
      },
      { sessionKey: "agent:friday:test", runId: "run-cancelled-send" },
    );
    expect(beforeToolCall(toolEvent, { sessionKey: "agent:friday:test", runId: "run-cancelled-send" })).toMatchObject({ block: true });

    beforePromptBuild(
      {
        prompt: "",
        currentUserMessage: "Send this report to Telegram. Actually, never mind.",
        currentUserMessageId: "retracted-send-turn",
        messages: [],
      },
      { sessionKey: "agent:friday:test", runId: "run-retracted-send" },
    );
    expect(beforeToolCall(toolEvent, { sessionKey: "agent:friday:test", runId: "run-retracted-send" })).toMatchObject({ block: true });
  });
});
