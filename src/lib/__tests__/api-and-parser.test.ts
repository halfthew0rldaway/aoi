import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ApiAuthError,
  getAuthToken,
  nexusApi,
  parseSseStream,
  setAuthToken,
} from "@/lib/api";
import { extractVerdictTasks } from "@/lib/verdict-parser";

describe("extractVerdictTasks", () => {
  it("parses numbered and bulleted markdown action items, strips bold/code markers, and deduplicates", () => {
    const markdown = [
      "[LOCAL PREVIEW] Consensus verdict:",
      "1. **Run preflight** validation on `target_state`",
      "- **Verify** rollback path before execution",
      "- [ ] Configure `hermes_memory.db` backup cron",
      "* **Run preflight** validation on `target_state`",
      "2. Check `friday-doctor --heal` telemetry",
      "- Verify rollback path before execution",
      "Some non-action paragraph that should be ignored.",
    ].join("\n");

    const tasks = extractVerdictTasks(markdown);

    expect(tasks.length).toBe(4);
    expect(tasks[0]).toEqual({
      title: "Run preflight validation on target_state",
      notes: "",
      priorityWeight: 2,
    });
    expect(tasks[1]?.title).toBe("Verify rollback path before execution");
    expect(tasks[2]?.title).toBe("Configure hermes_memory.db backup cron");
    expect(tasks[3]?.title).toBe("Check friday-doctor --heal telemetry");
  });

  it("truncates long titles around 100 chars, preserves full text in notes, and caps at 8 items", () => {
    const longSentence =
      "Deploy the updated FastAPI bridge service across all Tailscale nodes while ensuring zero downtime and complete snapshot compatibility";
    const lines = [
      `1. ${longSentence}`,
      "2. Second task item",
      "3. Third task item",
      "4. Fourth task item",
      "5. Fifth task item",
      "6. Sixth task item",
      "7. Seventh task item",
      "8. Eighth task item",
      "9. Ninth task item that should be capped out",
    ].join("\n");

    const tasks = extractVerdictTasks(lines);

    expect(tasks).toHaveLength(8);
    expect(tasks[0]!.title.length).toBeLessThanOrEqual(100);
    expect(tasks[0]!.title.endsWith("...")).toBe(true);
    expect(tasks[0]!.notes).toBe(longSentence);
    expect(tasks[1]!.notes).toBe("");
  });
});

describe("nexusApi.setProtocol & auth", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
  });

  afterEach(() => {
    localStorage.clear();
  });

  it("sends Authorization: Bearer <token> from localStorage and returns parsed protocol", async () => {
    setAuthToken("secret-tailscale-token");
    expect(getAuthToken()).toBe("secret-tailscale-token");

    const mockResponse = {
      ok: true,
      protocol: {
        mode: "workshop",
        title: "Workshop Mode",
      },
    };
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify(mockResponse), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    const result = await nexusApi.setProtocol("workshop", 2);

    expect(result).toEqual(mockResponse);
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [url, init] = fetchSpy.mock.calls[0]!;
    expect(url).toBe("/api/protocol");
    expect(init?.method).toBe("POST");
    const headers = new Headers(init?.headers);
    expect(headers.get("Authorization")).toBe("Bearer secret-tailscale-token");
    expect(headers.get("Content-Type")).toBe("application/json");
    expect(JSON.parse(String(init?.body))).toEqual({ mode: "workshop", hours: 2 });
  });

  it("throws ApiAuthError on HTTP 401", async () => {
    setAuthToken("wrong-token");
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ detail: "Unauthorized" }), {
        status: 401,
        headers: { "Content-Type": "application/json" },
      }),
    );

    await expect(nexusApi.setProtocol("ghost")).rejects.toBeInstanceOf(ApiAuthError);
  });

  it("marks only an explicit bridge credential rejection as recoverable", async () => {
    setAuthToken("wrong-token");

    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "Unauthorized" }), {
        status: 401,
        headers: { "Content-Type": "application/json" },
      }),
    );
    await expect(nexusApi.setProtocol("ghost")).rejects.toMatchObject({
      recoverable: true,
    });

    // A private route closed because no token is configured must not prompt.
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          detail: "FRIDAY_API_TOKEN must be configured for private artifact delivery routes",
        }),
        { status: 401, headers: { "Content-Type": "application/json" } },
      ),
    );
    await expect(nexusApi.setProtocol("ghost")).rejects.toMatchObject({
      recoverable: false,
    });

    // Non-JSON 401 is a closed route too, not a credential problem.
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response("nope", { status: 401 }),
    );
    await expect(nexusApi.setProtocol("ghost")).rejects.toMatchObject({
      recoverable: false,
    });
  });
});

describe("nexusApi native artifacts", () => {
  beforeEach(() => {
    localStorage.clear();
    setAuthToken("artifact-auth-token");
    vi.restoreAllMocks();
  });

  afterEach(() => {
    localStorage.clear();
  });

  it("fetches metadata and binary preview/download with the existing bearer token", async () => {
    const record = {
      id: "A".repeat(24),
      filename: "brief.pdf",
      format: "pdf",
      mime_type: "application/pdf",
      size_bytes: 64,
      sha256: "a".repeat(64),
      created_at: "2026-11-29T00:00:00Z",
      conversation_id: "chat-1",
      turn_id: "turn-1",
      parent_id: null,
      version: 1,
      status: "complete",
      renderer: "reportlab",
      renderer_version: null,
      validation: {},
    };
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    fetchSpy
      .mockResolvedValueOnce(new Response(JSON.stringify(record), { status: 200 }))
      .mockResolvedValueOnce(new Response("%PDF preview", { status: 200, headers: { "Content-Type": "application/pdf" } }))
      .mockResolvedValueOnce(new Response("%PDF download", { status: 200, headers: { "Content-Type": "application/pdf" } }));

    await expect(nexusApi.fetchArtifactMetadata(record.id)).resolves.toEqual(record);
    const preview = await nexusApi.previewArtifact(record.id);
    const download = await nexusApi.downloadArtifact(record.id);
    expect(preview.type).toBe("application/pdf");
    expect(await preview.text()).toBe("%PDF preview");
    expect(download.type).toBe("application/pdf");
    expect(await download.text()).toBe("%PDF download");

    expect(fetchSpy.mock.calls.map(([url, init]) => [url, init?.method ?? "GET"])).toEqual([
      [`/api/artifacts/${record.id}`, "GET"],
      [`/api/artifacts/${record.id}/preview`, "GET"],
      [`/api/artifacts/${record.id}/download`, "GET"],
    ]);
    for (const [, init] of fetchSpy.mock.calls) {
      expect(new Headers(init?.headers).get("Authorization")).toBe("Bearer artifact-auth-token");
    }
  });

  it("sends typed revision and conversion requests with explicit operation turn ids", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      new Response(JSON.stringify({ id: "B".repeat(24), filename: "brief-v2.pdf" }), { status: 201 }),
    );
    const spec = { format: "pdf" as const, title: "Brief v2", content: [{ type: "paragraph", text: "Updated" }] };

    await nexusApi.reviseArtifact("A".repeat(24), spec, "turn-revise");
    await nexusApi.convertArtifact("A".repeat(24), "csv", "turn-convert");

    expect(fetchSpy.mock.calls.map(([url]) => url)).toEqual([
      `/api/artifacts/${"A".repeat(24)}/revise`,
      `/api/artifacts/${"A".repeat(24)}/convert`,
    ]);
    expect(JSON.parse(String(fetchSpy.mock.calls[0]?.[1]?.body))).toEqual({ turn_id: "turn-revise", spec });
    expect(JSON.parse(String(fetchSpy.mock.calls[1]?.[1]?.body))).toEqual({ turn_id: "turn-convert", target_format: "csv" });
  });
});

describe("parseSseStream", () => {
  it("preserves artifact handle events in the chat stream", async () => {
    const artifact = {
      id: "A".repeat(24),
      filename: "notes.pdf",
      format: "pdf",
      mime_type: "application/pdf",
      size_bytes: 512,
      sha256: "a".repeat(64),
      turn_id: "turn-1",
    };
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(`event: artifact\ndata: ${JSON.stringify({ turn_id: "turn-1", artifact })}\n\n`, {
        status: 200,
        headers: { "Content-Type": "text/event-stream" },
      }),
    );
    const received: unknown[] = [];

    await nexusApi.streamChat(
      { messages: [{ role: "user", content: "Create a PDF" }] },
      (event) => received.push(event),
    );

    expect(received).toEqual([{ type: "artifact", data: { turn_id: "turn-1", artifact } }]);
  });

  it("reconstructs multi-chunk SSE frames split across lines and boundaries", async () => {
    const encoder = new TextEncoder();
    const chunks = [
      "event: tele",
      'metry\ndata: {"scenario":"gpu',
      '","matched_count":2,"model":"local"}\n',
      "\nevent: cascade\n",
      'data: {"chains":[{"trigger":"gpu","chain":[]}]}\n\n',
      'event: response\ndata: {"scenario":"gpu","model":"local","friday_response":"done","preview":true}\n\n',
    ];

    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        for (const chunk of chunks) {
          controller.enqueue(encoder.encode(chunk));
        }
        controller.close();
      },
    });

    const response = new Response(stream, {
      status: 200,
      headers: { "Content-Type": "text/event-stream" },
    });

    const received: Array<{ event: string; data: unknown }> = [];
    await parseSseStream(response, (eventName, data) => {
      received.push({ event: eventName, data });
    });

    expect(received).toEqual([
      {
        event: "telemetry",
        data: { scenario: "gpu", matched_count: 2, model: "local" },
      },
      {
        event: "cascade",
        data: { chains: [{ trigger: "gpu", chain: [] }] },
      },
      {
        event: "response",
        data: {
          scenario: "gpu",
          model: "local",
          friday_response: "done",
          preview: true,
        },
      },
    ]);
  });

  it("formats array/object FastAPI 422 validation errors clearly without [object Object]", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        JSON.stringify({
          detail: [
            {
              loc: ["body", "messages"],
              msg: "List should have at most 120 items after validation",
            },
          ],
        }),
        { status: 422, headers: { "Content-Type": "application/json" } },
      ),
    );

    await expect(
      nexusApi.streamChat(
        { messages: [{ role: "user", content: "hi" }] },
        () => {},
      ),
    ).rejects.toThrow("messages: List should have at most 120 items after validation");
  });
});

describe("markdown code fence preservation", () => {
  it("preserves newlines, indentation, and separates inline code fences from prose", async () => {
    const { normalizeMarkdownCodeFences, stripEmojisPreserveMarkdown } = await import(
      "@/lib/humanize"
    );
    const raw =
      "Tinggal copy. ```html\n<!DOCTYPE html>\n<html>\n  <body>\n    <h1>Hi</h1>\n  </body>\n</html> ``` Yang udah gw handle:\n- Validasi";
    const normalized = normalizeMarkdownCodeFences(stripEmojisPreserveMarkdown(raw));
    expect(normalized).toContain("Tinggal copy.\n\n```html\n<!DOCTYPE html>");
    expect(normalized).toContain("  <body>\n    <h1>Hi</h1>");
    expect(normalized).toContain("</html>\n```\n\nYang udah gw handle:\n- Validasi");
  });
});
