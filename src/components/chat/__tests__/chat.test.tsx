import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { FridayChatView } from "@/components/chat/FridayChatView";
import { saveChatThreads } from "@/components/chat/chat-storage";
import { nexusApi } from "@/lib/api";
import type { ArtifactRecord, ChatStatusResponse, ChatThread, PulseData } from "@/types/nexus";

const SAMPLE_PULSE: PulseData = {
  mood: {
    updated_at: "2026-11-27T04:00:00Z",
    mood_key: "tactical_sharp",
    mood_name: "⚡ Tactical & Hyper-Sharp (Executive Engineer)",
    vibe: "Crisp and sharp.",
    intelligence_index: "Lv.206 (20 Procedural Skills, 3 FTS5 Learned Rules)",
  },
  protocol: {
    mode: "normal",
    title: "Normal Operations",
  },
  profile: null,
  campus: null,
  gaming: null,
  github: null,
  journey: [],
};

const SAMPLE_STATUS: ChatStatusResponse = {
  ok: true,
  active_engine: "local_brain",
  engines: {
    remote_llm: {
      available: false,
      source: "none",
      base_url: "https://router.ariaseta.com/v1",
      models: ["deepseek-v4.1-flash:fast"],
    },
    ollama: { available: false, models: [] },
    local_brain: {
      available: true,
      loaded_files: ["soul", "identity"],
      rules_count: 3,
      edges_count: 10,
      skills_count: 20,
    },
  },
  persona: {
    name: "Friday",
    mood_name: "Tactical & Hyper-Sharp (Executive Engineer)",
    vibe: "Crisp and sharp.",
    intelligence_index: "Lv.206",
    protocol_mode: "normal",
    loaded_files: ["soul", "identity"],
  },
};

function makeArtifact(format: string = "pdf", status: "complete" | "failed" = "complete"): ArtifactRecord {
  return {
    id: "A".repeat(24),
    filename: `brief.${format}`,
    format,
    mime_type: format === "pdf" ? "application/pdf" : "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    size_bytes: 2048,
    sha256: "a".repeat(64),
    created_at: "2026-11-29T00:00:00Z",
    conversation_id: "thread-restore",
    turn_id: "turn-current",
    parent_id: null,
    version: 1,
    status,
    renderer: "test-renderer",
    renderer_version: null,
    validation: status === "failed" ? { errors: ["Required content is missing"] } : { valid: true },
  };
}

function mockArtifactStream(artifact: ArtifactRecord) {
  vi.spyOn(nexusApi, "streamChat").mockImplementation(async (_payload, onEvent) => {
    onEvent({
      type: "meta",
      data: {
        engine: "local_brain",
        model: "friday-local-brain",
        fallback: false,
        recall_count: 0,
        recalled_rules: [],
        recalled_edges: [],
        latency_ms: 1,
        turn_id: artifact.turn_id,
      },
    });
    onEvent({ type: "artifact", data: { turn_id: artifact.turn_id, artifact } });
    onEvent({
      type: "done",
      data: {
        full_text: "Your file is ready.",
        engine: "local_brain",
        model: "friday-local-brain",
        fallback: false,
        latency_ms: 2,
      },
    });
  });
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.localStorage.clear();
});

describe("FridayChatView (Main Room, Live Preview, Voice & Fallbacks)", () => {
  it("shows a received native artifact card and previews a PDF from authenticated bytes", async () => {
    vi.spyOn(nexusApi, "fetchChatStatus").mockResolvedValue(SAMPLE_STATUS);
    const artifact = makeArtifact();
    mockArtifactStream(artifact);
    vi.spyOn(nexusApi, "fetchArtifactMetadata").mockResolvedValue(artifact);
    vi.spyOn(nexusApi, "previewArtifact").mockResolvedValue(new Blob(["%PDF-1.7"], { type: "application/pdf" }));

    render(<FridayChatView pulse={SAMPLE_PULSE} onAuthRequired={vi.fn()} />);
    fireEvent.change(screen.getByLabelText(/Message Friday/i), { target: { value: "Create a PDF" } });
    fireEvent.click(screen.getByRole("button", { name: /Send message to Friday/i }));

    const cardButton = await screen.findByRole("button", { name: /Preview brief\.pdf/i });
    expect(screen.getByText(/2 KB/)).toBeInTheDocument();
    fireEvent.click(cardButton);

    expect(await screen.findByTitle("PDF preview: brief.pdf")).toBeInTheDocument();
    expect(nexusApi.fetchArtifactMetadata).toHaveBeenCalledWith(artifact.id, expect.any(AbortSignal));
    expect(nexusApi.previewArtifact).toHaveBeenCalledWith(artifact.id, expect.any(AbortSignal));
  });

  it("explains unsupported Office previews and leaves download available", async () => {
    vi.spyOn(nexusApi, "fetchChatStatus").mockResolvedValue(SAMPLE_STATUS);
    const artifact = makeArtifact("docx");
    mockArtifactStream(artifact);
    vi.spyOn(nexusApi, "fetchArtifactMetadata").mockResolvedValue(artifact);
    const previewSpy = vi.spyOn(nexusApi, "previewArtifact");

    render(<FridayChatView pulse={SAMPLE_PULSE} onAuthRequired={vi.fn()} />);
    fireEvent.change(screen.getByLabelText(/Message Friday/i), { target: { value: "Create a document" } });
    fireEvent.click(screen.getByRole("button", { name: /Send message to Friday/i }));
    fireEvent.click(await screen.findByRole("button", { name: /Preview brief\.docx/i }));

    expect(await screen.findByText(/Preview unavailable for DOCX/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Download artifact/i })).toBeEnabled();
    expect(previewSpy).not.toHaveBeenCalled();
  });

  it("shows failed validation and hides file actions", async () => {
    vi.spyOn(nexusApi, "fetchChatStatus").mockResolvedValue(SAMPLE_STATUS);
    const artifact = makeArtifact("pdf", "failed");
    mockArtifactStream(artifact);
    const metadataSpy = vi.spyOn(nexusApi, "fetchArtifactMetadata");

    render(<FridayChatView pulse={SAMPLE_PULSE} onAuthRequired={vi.fn()} />);
    fireEvent.change(screen.getByLabelText(/Message Friday/i), { target: { value: "Create a PDF" } });
    fireEvent.click(screen.getByRole("button", { name: /Send message to Friday/i }));
    fireEvent.click(await screen.findByRole("button", { name: /Preview brief\.pdf/i }));

    const drawer = await screen.findByRole("complementary", { name: /Stored artifact preview/i });
    expect(within(drawer).getByRole("alert")).toHaveTextContent(/Validation failed/i);
    expect(screen.queryByRole("button", { name: /Download artifact/i })).not.toBeInTheDocument();
    expect(metadataSpy).not.toHaveBeenCalled();
  });

  it("shows a recovery state when a stored chat artifact is missing", async () => {
    vi.spyOn(nexusApi, "fetchChatStatus").mockResolvedValue(SAMPLE_STATUS);
    const artifact = makeArtifact();
    mockArtifactStream(artifact);
    vi.spyOn(nexusApi, "fetchArtifactMetadata").mockRejectedValue(new Error("Artifact not found"));

    render(<FridayChatView pulse={SAMPLE_PULSE} onAuthRequired={vi.fn()} />);
    fireEvent.change(screen.getByLabelText(/Message Friday/i), { target: { value: "Create a PDF" } });
    fireEvent.click(screen.getByRole("button", { name: /Send message to Friday/i }));
    fireEvent.click(await screen.findByRole("button", { name: /Preview brief\.pdf/i }));

    expect(await screen.findByText(/This artifact is no longer available/i)).toBeInTheDocument();
  });

  it("offers a revision draft and converts an artifact into a persisted new card", async () => {
    vi.spyOn(nexusApi, "fetchChatStatus").mockResolvedValue(SAMPLE_STATUS);
    const artifact = makeArtifact();
    mockArtifactStream(artifact);
    vi.spyOn(nexusApi, "fetchArtifactMetadata").mockResolvedValue(artifact);
    vi.spyOn(nexusApi, "previewArtifact").mockResolvedValue(new Blob(["%PDF-1.7"], { type: "application/pdf" }));
    vi.spyOn(nexusApi, "fetchArtifactCapabilities").mockResolvedValue({
      formats: { pdf: "available", csv: "available" },
      operations: { convert: "available" },
      max_artifact_bytes: 8_000_000,
    } as never);
    const convertSpy = vi.spyOn(nexusApi, "convertArtifact").mockResolvedValue({ ...artifact, id: "B".repeat(24), filename: "brief.csv", format: "csv" });

    render(<FridayChatView pulse={SAMPLE_PULSE} onAuthRequired={vi.fn()} />);
    fireEvent.change(screen.getByLabelText(/Message Friday/i), { target: { value: "Create a PDF" } });
    fireEvent.click(screen.getByRole("button", { name: /Send message to Friday/i }));
    fireEvent.click(await screen.findByRole("button", { name: /Preview brief\.pdf/i }));
    fireEvent.click(await screen.findByRole("button", { name: /Ask Friday to revise/i }));
    expect((screen.getByLabelText(/Message Friday/i) as HTMLTextAreaElement).value).toContain(artifact.id);

    fireEvent.click(screen.getByRole("button", { name: /Preview Canvas/i }));
    fireEvent.change(await screen.findByLabelText(/Convert artifact to/i), { target: { value: "csv" } });
    expect(screen.getByText(/Conversion extracts text; charts, images, layout, styling, and calculated formula results may be lost/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^Convert$/i }));

    await waitFor(() => expect(convertSpy).toHaveBeenCalledWith(artifact.id, "csv", expect.any(String)));
    expect(await screen.findByRole("button", { name: /Preview brief\.csv/i })).toBeInTheDocument();
  }, 10000);

  it("restores native artifact cards from saved chat threads without storing file bytes", async () => {
    vi.spyOn(nexusApi, "fetchChatStatus").mockResolvedValue(SAMPLE_STATUS);
    const artifact = makeArtifact();
    const thread: ChatThread = {
      id: "thread-restore",
      title: "Saved artifact",
      updatedAt: Date.now(),
      messages: [{
        id: "assistant-saved",
        role: "assistant",
        content: "Your file is ready.",
        createdAt: Date.now(),
        status: "done",
        artifacts: [{
          id: artifact.id,
          filename: artifact.filename,
          format: artifact.format,
          mime_type: artifact.mime_type,
          size_bytes: artifact.size_bytes,
          sha256: artifact.sha256,
          status: artifact.status,
          version: artifact.version,
          turn_id: artifact.turn_id,
          parent_id: artifact.parent_id,
        }],
      }],
    };
    saveChatThreads([thread]);

    render(<FridayChatView pulse={SAMPLE_PULSE} onAuthRequired={vi.fn()} />);

    expect(await screen.findByRole("button", { name: /Preview brief\.pdf/i })).toBeInTheDocument();
    const saved = JSON.parse(localStorage.getItem("nexus_friday_threads_v1") || "[]") as Array<{ messages: Array<{ artifacts?: Array<Record<string, unknown>> }> }>;
    expect(saved[0]?.messages[0]?.artifacts?.[0]).not.toHaveProperty("content");
    expect(saved[0]?.messages[0]?.artifacts?.[0]).not.toHaveProperty("data_base64");
  });

  it("test_stored_artifact_download_uses_blob_bytes_filename_and_revokes_url", async () => {
    vi.spyOn(nexusApi, "fetchChatStatus").mockResolvedValue(SAMPLE_STATUS);
    const artifact = makeArtifact();
    const thread: ChatThread = {
      id: "thread-restore",
      title: "Saved artifact",
      updatedAt: Date.now(),
      messages: [{
        id: "assistant-saved",
        role: "assistant",
        content: "Your file is ready.",
        createdAt: Date.now(),
        status: "done",
        artifacts: [{
          id: artifact.id,
          filename: artifact.filename,
          format: artifact.format,
          mime_type: artifact.mime_type,
          size_bytes: artifact.size_bytes,
          sha256: artifact.sha256,
          status: artifact.status,
          version: artifact.version,
          turn_id: artifact.turn_id,
          parent_id: artifact.parent_id,
        }],
      }],
    };
    const downloadBytes = "%PDF-1.7 stored artifact bytes";
    const downloadBlob = new Blob([downloadBytes], { type: "application/pdf" });
    vi.spyOn(nexusApi, "fetchArtifactMetadata").mockResolvedValue(artifact);
    vi.spyOn(nexusApi, "previewArtifact").mockResolvedValue(new Blob(["%PDF preview"], { type: "application/pdf" }));
    vi.spyOn(nexusApi, "fetchArtifactCapabilities").mockResolvedValue({
      formats: { pdf: "available" },
      operations: { convert: "unavailable" },
      max_artifact_bytes: 8_000_000,
    });
    const downloadSpy = vi.spyOn(nexusApi, "downloadArtifact").mockResolvedValue(downloadBlob);
    const createObjectURLSpy = vi.spyOn(URL, "createObjectURL")
      .mockReturnValueOnce("blob:preview")
      .mockReturnValueOnce("blob:stored-download");
    const revokeObjectURLSpy = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
    const clickedAnchors: HTMLAnchorElement[] = [];
    const anchorClickSpy = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      clickedAnchors.push(this);
    });
    saveChatThreads([thread]);

    render(<FridayChatView pulse={SAMPLE_PULSE} onAuthRequired={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: /Preview brief\.pdf/i }));
    expect(await screen.findByTitle("PDF preview: brief.pdf")).toBeInTheDocument();

    let scheduledRevoke: TimerHandler | undefined;
    const setTimeoutSpy = vi.spyOn(window, "setTimeout").mockImplementation(((callback: TimerHandler) => {
      scheduledRevoke = callback;
      return 0;
    }) as typeof window.setTimeout);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /Download artifact/i }));
      await Promise.resolve();
    });

    expect(anchorClickSpy).toHaveBeenCalledTimes(1);
    expect(clickedAnchors).toHaveLength(1);
    const clickedAnchor = clickedAnchors[0];
    expect(downloadSpy).toHaveBeenCalledWith(artifact.id);
    expect(createObjectURLSpy).toHaveBeenNthCalledWith(2, downloadBlob);
    expect(await downloadBlob.text()).toBe(downloadBytes);
    expect(clickedAnchor?.download).toBe(artifact.filename);
    expect(clickedAnchor?.href).toBe("blob:stored-download");
    expect(setTimeoutSpy).toHaveBeenCalledWith(expect.any(Function), 1000);
    expect(scheduledRevoke).toEqual(expect.any(Function));
    if (typeof scheduledRevoke === "function") scheduledRevoke();
    expect(revokeObjectURLSpy).toHaveBeenCalledWith("blob:stored-download");
  });

  it("streams Friday response, auto-opens Live HTML Artifact Preview, and supports clickable links", async () => {
    vi.spyOn(nexusApi, "fetchChatStatus").mockResolvedValue(SAMPLE_STATUS);
    const streamSpy = vi
      .spyOn(nexusApi, "streamChat")
      .mockImplementation(async (_payload, onEvent) => {
        onEvent({
          type: "meta",
          data: {
            engine: "local_brain",
            model: "friday-local-brain",
            fallback: true,
            recall_count: 2,
            recalled_rules: [],
            recalled_edges: [],
            latency_ms: 12,
          },
        });
        const htmlReply = [
          "Here is your link [OpenAI Docs](https://platform.openai.com/docs) and live card:",
          "",
          "```html",
          "<!doctype html><html><head><title>Live Demo</title></head><body><h1>Hello Friday</h1></body></html>",
          "```",
        ].join("\n");
        onEvent({ type: "delta", data: { text: htmlReply } });
        onEvent({
          type: "done",
          data: {
            full_text: htmlReply,
            engine: "local_brain",
            model: "friday-local-brain",
            fallback: true,
            latency_ms: 18,
          },
        });
      });

    render(
      <FridayChatView
        pulse={SAMPLE_PULSE}
        onAuthRequired={vi.fn()}
        onOpenCouncil={vi.fn()}
        onTasksPushed={vi.fn()}
      />,
    );

    expect(
      screen.getByRole("heading", { name: /Friday is listening, Bleu/i }),
    ).toBeInTheDocument();

    const input = screen.getByLabelText(/Message Friday/i);
    fireEvent.change(input, {
      target: { value: "Build an interactive HTML preview" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: /Send message to Friday/i }),
    );

    await waitFor(() => {
      expect(streamSpy).toHaveBeenCalledTimes(1);
    });

    // Clickable link opens safely in new tab
    const link = await screen.findByRole("link", { name: /OpenAI Docs/i });
    expect(link).toHaveAttribute("href", "https://platform.openai.com/docs");
    expect(link).toHaveAttribute("target", "_blank");

    // Live Preview Canvas auto-opens for the HTML artifact
    const previewDrawer = await screen.findByRole("complementary", {
      name: /Live artifact preview/i,
    });
    expect(previewDrawer).toBeInTheDocument();
    expect(within(previewDrawer).getByText("Live Demo")).toBeInTheDocument();
    const iframe = previewDrawer.querySelector("iframe");
    expect(iframe).not.toBeNull();
    expect(iframe?.getAttribute("sandbox")).toContain("allow-scripts");
  });

  it("opens Voice Mode with keyboard fallback and Engine Settings fallback drawer", async () => {
    vi.spyOn(nexusApi, "fetchChatStatus").mockResolvedValue(SAMPLE_STATUS);
    const streamSpy = vi
      .spyOn(nexusApi, "streamChat")
      .mockImplementation(async (_payload, onEvent) => {
        onEvent({
          type: "done",
          data: {
            full_text: "Voice channel verified, Bleu.",
            engine: "local_brain",
            model: "friday-local-brain",
            fallback: true,
            latency_ms: 10,
          },
        });
      });

    render(
      <FridayChatView pulse={SAMPLE_PULSE} onAuthRequired={vi.fn()} />,
    );

    // Open Voice Mode overlay
    fireEvent.click(
      screen.getByRole("button", { name: /Start Friday live voice mode/i }),
    );
    const voiceDialog = screen.getByRole("dialog", {
      name: /Friday Voice Session/i,
    });
    expect(voiceDialog).toBeInTheDocument();

    // Send via keyboard fallback input inside Voice Mode
    const voiceInput = within(voiceDialog).getByLabelText(
      /Voice mode fallback message input/i,
    );
    fireEvent.change(voiceInput, { target: { value: "Status check" } });
    fireEvent.submit(voiceInput.closest("form")!);

    await waitFor(() => {
      expect(streamSpy).toHaveBeenCalledTimes(1);
    });

    fireEvent.click(
      within(voiceDialog).getByRole("button", { name: /Close voice session/i }),
    );
    expect(
      screen.queryByRole("dialog", { name: /Friday Voice Session/i }),
    ).not.toBeInTheDocument();

    // Open Engine & Fallbacks drawer
    fireEvent.click(
      screen.getByRole("button", {
        name: /Open Friday engine and fallback settings/i,
      }),
    );
    const engineDialog = screen.getByRole("dialog", {
      name: /Friday Engine and Fallbacks/i,
    });
    expect(engineDialog).toBeInTheDocument();
    expect(
      within(engineDialog).getByText(/3\. Local Friday Brain/i),
    ).toBeInTheDocument();
  });

  it("persists bounded execution limits and sends them on the next chat turn", async () => {
    vi.spyOn(nexusApi, "fetchChatStatus").mockResolvedValue(SAMPLE_STATUS);
    const streamSpy = vi
      .spyOn(nexusApi, "streamChat")
      .mockImplementation(async (_payload, onEvent) => {
        onEvent({
          type: "done",
          data: {
            full_text: "Ready.",
            engine: "local_brain",
            model: "friday-local-brain",
            fallback: true,
            latency_ms: 5,
          },
        });
      });

    render(<FridayChatView pulse={SAMPLE_PULSE} onAuthRequired={vi.fn()} />);
    fireEvent.click(
      screen.getByRole("button", {
        name: /Open Friday engine and fallback settings/i,
      }),
    );
    const engineDialog = screen.getByRole("dialog", {
      name: /Friday Engine and Fallbacks/i,
    });
    fireEvent.change(within(engineDialog).getByLabelText("Maximum model calls"), {
      target: { value: "2" },
    });
    fireEvent.change(within(engineDialog).getByLabelText("Maximum output tokens"), {
      target: { value: "1024" },
    });
    fireEvent.change(within(engineDialog).getByLabelText("Maximum turn seconds"), {
      target: { value: "60" },
    });
    fireEvent.click(
      within(engineDialog).getByRole("button", { name: /Save execution limits/i }),
    );

    expect(screen.getByRole("status")).toHaveTextContent(/saved on this device/i);
    expect(JSON.parse(window.localStorage.getItem("nexus_friday_execution_limits_v1") || "{}"))
      .toEqual({ max_model_calls: 2, max_output_tokens: 1024, max_seconds: 60 });
    fireEvent.click(within(engineDialog).getByRole("button", { name: /Close engine settings/i }));
    fireEvent.change(screen.getByLabelText(/Message Friday/i), {
      target: { value: "Quick status" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Send message to Friday/i }));

    await waitFor(() => expect(streamSpy).toHaveBeenCalledTimes(1));
    expect(streamSpy.mock.calls[0][0]).toEqual(
      expect.objectContaining({
        max_model_calls: 2,
        max_output_tokens: 1024,
        max_seconds: 60,
      }),
    );
  });

  it("supports edge-to-edge layout, neural bridge Speak playback, voice presets, and inline mic dictation", async () => {
    vi.spyOn(nexusApi, "fetchChatStatus").mockResolvedValue(SAMPLE_STATUS);
    const ttsSpy = vi
      .spyOn(nexusApi, "synthesizeSpeechBlob")
      .mockResolvedValue(new Blob(["RIFFtest"], { type: "audio/wav" }));

    vi.spyOn(nexusApi, "streamChat").mockImplementation(async (_payload, onEvent) => {
      onEvent({
        type: "done",
        data: {
          full_text: "Jadwal kuliah hari ini aman, Bleu.",
          engine: "local_brain",
          model: "friday-local-brain",
          fallback: false,
          latency_ms: 8,
        },
      });
    });

    const playMock = vi.fn().mockImplementation(function (this: { onended: (() => void) | null }) {
      queueMicrotask(() => this.onended?.());
      return Promise.resolve();
    });
    const origAudio = window.Audio;
    const origCreateUrl = URL.createObjectURL;
    const origRevokeUrl = URL.revokeObjectURL;
    class MockAudio {
      src: string;
      onended: (() => void) | null = null;
      onerror: (() => void) | null = null;
      pause = vi.fn();
      play = playMock;
      constructor(url = "") {
        this.src = url;
      }
    }
    (window as unknown as { Audio: unknown }).Audio = MockAudio;
    URL.createObjectURL = vi.fn(() => "blob:mock-tts");
    URL.revokeObjectURL = vi.fn();

    // Mock SpeechRecognition for inline dictation test
    class MockSpeechRecognition {
      lang = "id-ID";
      continuous = false;
      interimResults = true;
      onstart: (() => void) | null = null;
      onend: (() => void) | null = null;
      onerror: ((ev: { error: string }) => void) | null = null;
      onresult: ((ev: unknown) => void) | null = null;
      start() {
        this.onstart?.();
        this.onresult?.({
          resultIndex: 0,
          results: {
            length: 1,
            0: { isFinal: true, 0: { transcript: "cek tugas hari ini" } },
          },
        });
        this.onend?.();
      }
      stop() {}
      abort() {}
    }
    const winWithRec = window as unknown as { SpeechRecognition?: unknown };
    const origRec = winWithRec.SpeechRecognition;
    winWithRec.SpeechRecognition = MockSpeechRecognition;

    try {
      const { container } = render(
        <FridayChatView pulse={SAMPLE_PULSE} onAuthRequired={vi.fn()} />,
      );

      // Wide-to-edge chat room check (removed max-w-3xl and max-w-5xl caps in 8c8ab9f)
      expect(container.querySelector(".max-w-3xl")).toBeNull();
      expect(container.querySelector(".max-w-5xl")).toBeNull();

      // Inline composer microphone button fills draft
      const dictateBtn = screen.getByRole("button", {
        name: /Dictate with microphone/i,
      });
      fireEvent.click(dictateBtn);
      const input = screen.getByLabelText(/Message Friday/i) as HTMLTextAreaElement;
      expect(input.value).toBe("cek tugas hari ini");

      // Send message and click Speak button on Friday's reply
      fireEvent.click(screen.getByRole("button", { name: /Send message to Friday/i }));
      const speakBtn = await screen.findByRole("button", { name: /^Speak$/i });
      fireEvent.click(speakBtn);

      await waitFor(() => {
        expect(ttsSpy).toHaveBeenCalledTimes(1);
      });

      // Open Voice Mode overlay and check EN-GB -> EN -> AUTO -> ID cycle & locked Aoede voice badge
      fireEvent.click(screen.getByRole("button", { name: /Start Friday live voice mode/i }));
      const voiceDialog = screen.getByRole("dialog", { name: /Friday Voice Session/i });
      const langBtn = within(voiceDialog).getByRole("button", {
        name: /Switch speech language/i,
      });
      expect(langBtn).toHaveTextContent("EN-GB");
      fireEvent.click(langBtn);
      expect(langBtn).toHaveTextContent("EN");
      fireEvent.click(langBtn);
      expect(langBtn).toHaveTextContent("AUTO");
      fireEvent.click(langBtn);
      expect(langBtn).toHaveTextContent("ID");

      const lockedVoice = within(voiceDialog).getByLabelText(/Locked Friday Voice/i);
      expect(lockedVoice).toHaveTextContent(/Aoede/i);
    } finally {
      (window as unknown as { Audio: unknown }).Audio = origAudio;
      URL.createObjectURL = origCreateUrl;
      URL.revokeObjectURL = origRevokeUrl;
      winWithRec.SpeechRecognition = origRec;
    }
  });

  it("embeds YouTube, TikTok, Spotify, and direct MP4 media links inside Friday replies", async () => {
    vi.spyOn(nexusApi, "fetchChatStatus").mockResolvedValue(SAMPLE_STATUS);
    vi.spyOn(nexusApi, "streamChat").mockImplementation(async (_payload, onEvent) => {
      onEvent({
        type: "done",
        data: {
          full_text: [
            "Here are matching media items:",
            "- [YouTube Track](https://www.youtube.com/watch?v=dQw4w9WgXcQ)",
            "- [TikTok Clip](https://www.tiktok.com/@user/video/7345678901234567890)",
            "- [Spotify Song](https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT)",
            "- https://cdn.example.com/demo/clip.mp4",
          ].join("\n"),
          engine: "local_brain",
          model: "friday-local-brain",
          fallback: false,
          latency_ms: 5,
        },
      });
    });

    render(<FridayChatView pulse={SAMPLE_PULSE} onAuthRequired={vi.fn()} />);
    fireEvent.change(screen.getByLabelText(/Message Friday/i), {
      target: { value: "cariin lagu dan video" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Send message to Friday/i }));

    const embedsRegion = await screen.findByLabelText(/Embedded media players/i);
    const iframes = embedsRegion.querySelectorAll("iframe");
    expect(iframes.length).toBe(3);
    const srcs = Array.from(iframes).map((f) => f.getAttribute("src") || "");
    expect(srcs.some((s) => s.includes("youtube-nocookie.com/embed/dQw4w9WgXcQ"))).toBe(true);
    expect(srcs.some((s) => s.includes("tiktok.com/embed/v2/7345678901234567890"))).toBe(true);
    expect(srcs.some((s) => s.includes("open.spotify.com/embed/track/4cOdK2wGLETKBW3PvgPWqT"))).toBe(true);
    const videoEl = embedsRegion.querySelector("video");
    expect(videoEl).not.toBeNull();
    expect(videoEl?.getAttribute("src")).toBe("https://cdn.example.com/demo/clip.mp4");
  });

  it("supports pinning media into the persistent player and attaching files in chat composer", async () => {
    const { MediaPlayerProvider } = await import("@/contexts/MediaPlayerContext");
    const { DockedMediaPlayer } = await import("@/components/shell/DockedMediaPlayer");

    vi.spyOn(nexusApi, "fetchChatStatus").mockResolvedValue(SAMPLE_STATUS);
    const streamSpy = vi.spyOn(nexusApi, "streamChat").mockImplementation(async (_payload, onEvent) => {
      onEvent({
        type: "done",
        data: {
          full_text: "Ini lagunya: [Spotify Track](https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT)",
          engine: "local_brain",
          model: "friday-local-brain",
          fallback: false,
          latency_ms: 4,
        },
      });
    });

    const { container } = render(
      <MediaPlayerProvider>
        <FridayChatView pulse={SAMPLE_PULSE} onAuthRequired={vi.fn()} />
        <DockedMediaPlayer />
      </MediaPlayerProvider>,
    );

    const fileInput = container.querySelector('input[type="file"]') as HTMLInputElement;
    expect(fileInput).not.toBeNull();
    const noteFile = new File(["Catatan kuliah grafika"], "grafika.md", { type: "text/markdown" });
    Object.defineProperty(fileInput, "files", { value: [noteFile] });
    fireEvent.change(fileInput);

    await screen.findByText("grafika.md");
    fireEvent.click(screen.getByRole("button", { name: /Send message to Friday/i }));

    await waitFor(() => {
      expect(streamSpy).toHaveBeenCalledTimes(1);
    });
    expect(streamSpy.mock.calls[0]?.[0].attachments?.[0]?.name).toBe("grafika.md");

    const pinBtn = await screen.findByRole("button", { name: /Pin Spotify Track to persistent player/i });
    fireEvent.click(pinBtn);

    const docked = await screen.findByLabelText(/Persistent media player/i);
    expect(docked).toBeInTheDocument();
  });

  it("locks active voice identity to Friday Gemini Aoede (en-GB) without silent fallback", async () => {
    vi.spyOn(nexusApi, "fetchChatStatus").mockResolvedValue(SAMPLE_STATUS);
    vi.spyOn(nexusApi, "fetchPreferences").mockRejectedValue(new Error("offline"));
    vi.spyOn(nexusApi, "savePreferences").mockRejectedValue(new Error("offline"));
    vi.spyOn(nexusApi, "claimVoicePlayback").mockResolvedValue({ ok: true, granted: true });
    vi.spyOn(nexusApi, "reportVoicePlaybackState").mockResolvedValue({ ok: true });
    const ttsSpy = vi
      .spyOn(nexusApi, "synthesizeSpeechBlob")
      .mockResolvedValue(new Blob(["fake-wav"], { type: "audio/wav" }));
    vi.spyOn(nexusApi, "streamChat").mockImplementation(async (_payload, onEvent) => {
      onEvent({
        type: "done",
        data: {
          full_text: "Good evening. Aoede voice is active.",
          engine: "local_brain",
          model: "friday-local-brain",
          fallback: false,
          latency_ms: 4,
        },
      });
    });

    render(<FridayChatView pulse={SAMPLE_PULSE} onAuthRequired={vi.fn()} />);

    // Open Live Voice overlay and verify locked canonical Gemini Aoede badge
    fireEvent.click(screen.getByRole("button", { name: /Start Friday live voice mode/i }));
    await screen.findByLabelText(/Locked Friday Voice/i);

    expect(
      screen.getByText(/Active: Friday · Gemini Aoede \(British English\)/i),
    ).toBeInTheDocument();

    // Send a fallback voice message and verify TTS uses strictly gemini:Aoede + en-GB
    const voiceInput = screen.getByLabelText(/Voice mode fallback message input/i);
    fireEvent.change(voiceInput, { target: { value: "Test Aoede voice" } });
    fireEvent.submit(voiceInput.closest("form")!);

    await waitFor(() => {
      expect(ttsSpy).toHaveBeenCalled();
    });
    expect(ttsSpy.mock.calls[0]?.[1]?.voice_id).toBe("gemini:Aoede");
    expect(ttsSpy.mock.calls[0]?.[1]?.lang).toBe("en-GB");
  });

  it("renders interactive Drive file, folder, and Gmail references, resolves them cleanly, and restores them from storage", async () => {
    vi.spyOn(nexusApi, "fetchChatStatus").mockResolvedValue(SAMPLE_STATUS);
    const onOpenFolder = vi.fn();
    const resolveSpy = vi
      .spyOn(nexusApi, "resolveChatReference")
      .mockImplementation(async (ref) => {
        if (ref.kind === "drive_folder") {
          return {
            ok: true,
            account_label: "College Workspace",
            breadcrumbs: [{ id: "root", name: "My Drive" }, { id: "parent-1", name: "UNDIRA" }],
            file: {
              id: "folder-1",
              name: "Capstone",
              mime_type: "application/vnd.google-apps.folder",
              is_folder: true,
              parents: ["parent-1"],
              indexable: true,
              selected_for_index: false,
              indexed: false,
            },
          };
        }
        return {
          ok: true,
          account_label: "College Workspace",
          subject: "Capstone Proposal Feedback",
          from: "lecturer@undira.ac.id",
          date: "2026-12-07",
          body: "Please revise section 2 before Friday.",
          url: "https://mail.google.com/mail/u/college%40example.test/#all/msg-1",
        };
      });

    vi.spyOn(nexusApi, "streamChat").mockImplementation(async (payload, onEvent) => {
      const threadId = payload.thread_id || "thread-ref";
      onEvent({
        type: "meta",
        data: {
          engine: "local_brain",
          model: "friday-local-brain",
          fallback: false,
          recall_count: 0,
          recalled_rules: [],
          recalled_edges: [],
          latency_ms: 5,
          turn_id: "turn-ref-1",
        },
      });
      onEvent({
        type: "reference",
        data: {
          turn_id: "turn-ref-1",
          id: "a".repeat(20),
          kind: "drive_file",
          title: "Proposal.pdf",
          source_id: "file-1",
          account_key: "college_workspace",
          account_label: "College Workspace",
          mime_type: "application/pdf",
          size_bytes: 2048,
          modified_time: "2026-12-07T08:00:00Z",
          calendar_id: "",
          conversation_id: threadId,
          signature: "b".repeat(64),
        },
      });
      onEvent({
        type: "reference",
        data: {
          turn_id: "turn-ref-1",
          id: "c".repeat(20),
          kind: "drive_folder",
          title: "Capstone",
          source_id: "folder-1",
          account_key: "college_workspace",
          calendar_id: "",
          conversation_id: threadId,
          signature: "d".repeat(64),
        },
      });
      onEvent({
        type: "reference",
        data: {
          turn_id: "turn-ref-1",
          id: "e".repeat(20),
          kind: "gmail_message",
          title: "Capstone Proposal Feedback",
          source_id: "msg-1",
          account_key: "college_workspace",
          calendar_id: "",
          conversation_id: threadId,
          signature: "f".repeat(64),
        },
      });
      onEvent({
        type: "done",
        data: {
          full_text: "Checked your Drive and Gmail.",
          engine: "local_brain",
          model: "friday-local-brain",
          fallback: false,
          latency_ms: 8,
        },
      });
    });

    const { unmount } = render(
      <FridayChatView
        pulse={SAMPLE_PULSE}
        onAuthRequired={vi.fn()}
        onOpenFolder={onOpenFolder}
      />,
    );

    const input = screen.getByLabelText(/Message Friday/i);
    fireEvent.change(input, { target: { value: "Cek proposal capstone gw" } });
    fireEvent.click(screen.getByRole("button", { name: /Send message to Friday/i }));

    const fileCard = await screen.findByRole("button", { name: /Preview Proposal\.pdf/i });
    expect(fileCard).toHaveTextContent("College Workspace · application/pdf · 2 KB · 2026-12-07");

    fireEvent.click(screen.getByRole("button", { name: "Capstone" }));
    await waitFor(() => {
      expect(onOpenFolder).toHaveBeenCalledWith({
        accountKey: "college_workspace",
        breadcrumbs: [
          { id: "root", name: "My Drive" },
          { id: "parent-1", name: "UNDIRA" },
          { id: "folder-1", name: "Capstone" },
        ],
      });
    });

    fireEvent.click(screen.getByRole("button", { name: "Capstone Proposal Feedback" }));
    expect(await screen.findByText(/Please revise section 2 before Friday\./i)).toBeInTheDocument();
    expect(resolveSpy).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByRole("button", { name: /Close reference/i }));

    unmount();
    render(
      <FridayChatView
        pulse={SAMPLE_PULSE}
        onAuthRequired={vi.fn()}
        onOpenFolder={onOpenFolder}
      />,
    );
    expect(await screen.findByRole("button", { name: /Preview Proposal\.pdf/i })).toBeInTheDocument();
  });
});
