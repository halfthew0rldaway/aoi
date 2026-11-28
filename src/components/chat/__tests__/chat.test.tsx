import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { FridayChatView } from "@/components/chat/FridayChatView";
import { nexusApi } from "@/lib/api";
import type { ChatStatusResponse, PulseData } from "@/types/nexus";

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

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.localStorage.clear();
});

describe("FridayChatView (Main Room, Live Preview, Voice & Fallbacks)", () => {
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

      // Balanced desktop width check (neither cramped max-w-3xl nor infinite edge-to-edge)
      expect(container.querySelector(".max-w-3xl")).toBeNull();
      expect(container.querySelector(".max-w-5xl")).not.toBeNull();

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

      // Open Voice Mode overlay and check AUTO -> ID -> EN cycle & neural voice preset
      fireEvent.click(screen.getByRole("button", { name: /Start Friday live voice mode/i }));
      const voiceDialog = screen.getByRole("dialog", { name: /Friday Voice Session/i });
      const langBtn = within(voiceDialog).getByRole("button", {
        name: /Switch speech language/i,
      });
      expect(langBtn).toHaveTextContent("AUTO");
      fireEvent.click(langBtn);
      expect(langBtn).toHaveTextContent("ID");
      fireEvent.click(langBtn);
      expect(langBtn).toHaveTextContent("EN");

      const presetSelect = within(voiceDialog).getByLabelText(/Select neural voice/i);
      fireEvent.change(presetSelect, { target: { value: "en-US-AvaMultilingualNeural" } });
      expect((presetSelect as HTMLSelectElement).value).toBe("en-US-AvaMultilingualNeural");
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

  it("updates active voice badge and sends selected voice_id instead of sticking to default", async () => {
    vi.spyOn(nexusApi, "fetchChatStatus").mockResolvedValue(SAMPLE_STATUS);
    vi.spyOn(nexusApi, "fetchPreferences").mockRejectedValue(new Error("offline"));
    vi.spyOn(nexusApi, "savePreferences").mockRejectedValue(new Error("offline"));
    const ttsSpy = vi
      .spyOn(nexusApi, "synthesizeSpeechBlob")
      .mockResolvedValue(new Blob(["fake-wav"], { type: "audio/wav" }));
    vi.spyOn(nexusApi, "streamChat").mockImplementation(async (_payload, onEvent) => {
      onEvent({
        type: "done",
        data: {
          full_text: "Suara baru sudah aktif.",
          engine: "local_brain",
          model: "friday-local-brain",
          fallback: false,
          latency_ms: 4,
        },
      });
    });

    render(<FridayChatView pulse={SAMPLE_PULSE} onAuthRequired={vi.fn()} />);

    // Open Live Voice overlay and change voice model from default Kore to Aoede
    fireEvent.click(screen.getByRole("button", { name: /Start Friday live voice mode/i }));
    const voiceSelect = await screen.findByLabelText(/Select neural voice/i);
    fireEvent.change(voiceSelect, { target: { value: "gemini:Aoede" } });

    expect(
      screen.getByText(/Active: Gemini Aoede \(Expressive Natural\)/i),
    ).toBeInTheDocument();

    // Send a fallback voice message and verify TTS uses gemini:Aoede
    const voiceInput = screen.getByLabelText(/Voice mode fallback message input/i);
    fireEvent.change(voiceInput, { target: { value: "Test suara Aoede" } });
    fireEvent.submit(voiceInput.closest("form")!);

    await waitFor(() => {
      expect(ttsSpy).toHaveBeenCalled();
    });
    expect(ttsSpy.mock.calls[0]?.[1]?.voice_id).toBe("gemini:Aoede");
  });
});
