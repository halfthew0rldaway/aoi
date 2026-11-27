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
      base_url: "https://clariohub.id/v1",
      models: ["gemini-3.5-flash"],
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
        onRunSim={vi.fn()}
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
      within(engineDialog).getByText(/4\. Local Friday Brain/i),
    ).toBeInTheDocument();
  });
});
