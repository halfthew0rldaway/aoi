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
});

describe("parseSseStream", () => {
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
