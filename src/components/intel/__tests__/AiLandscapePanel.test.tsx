import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import { AiLandscapePanel } from "../AiLandscapePanel";
import { nexusApi } from "@/lib/api";
import type { AiLandscapeResponse } from "@/types/nexus";

const MOCK_MODELS: AiLandscapeResponse = {
  ok: true,
  entity_type: "model",
  benchmark: {
    id: "livebench_global",
    name: "LiveBench Global Average",
    entity_type: "model",
    source_name: "LiveBench",
    source_url: "https://livebench.ai/",
    methodology: "Contamination-free monthly benchmark.",
    unit: "%",
  },
  available_benchmarks: [],
  stale: false,
  count: 1,
  items: [
    {
      entry_key: "livebench_global:deepseek-r2",
      entity_type: "model",
      benchmark_id: "livebench_global",
      name: "deepseek-r2",
      provider: "DeepSeek",
      reasoning_config: "thinking high",
      score: 82.4,
      rank: 1,
      input_price_per_1m: 0.5,
      output_price_per_1m: 1.5,
      cached_input_price_per_1m: 0.1,
      blended_price_per_1m: 0.75,
      value_index: 109.9,
      context_window: 128000,
      speed_tps: null,
      ttft_ms: null,
      open_weight: true,
      verification: "independent",
      source_name: "LiveBench",
      source_url: "https://livebench.ai/",
      eval_date: "2026-06-25",
      last_verified_at: "2026-12-02T03:00:00+00:00",
    },
  ],
  sources: [],
  methodology_notes: {
    separation_rule: "Models and agents are separated.",
    value_formula: "value_index = score / blended_price",
    missing_fields: "TPS unavailable",
  },
};

describe("AiLandscapePanel", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("renders model benchmarks, separates agent systems, and supports side-by-side compare", async () => {
    const fetchSpy = vi.spyOn(nexusApi, "fetchAiLandscape").mockResolvedValue(MOCK_MODELS);

    render(<AiLandscapePanel onAskFriday={vi.fn()} />);

    await waitFor(() => {
      expect(screen.getByText("deepseek-r2")).toBeInTheDocument();
    });
    expect(screen.getByText("82.40%")).toBeInTheDocument();
    expect(screen.getAllByText("Open-weight").length).toBeGreaterThanOrEqual(2);

    // Select for side-by-side comparison
    fireEvent.click(screen.getByLabelText("Compare deepseek-r2"));
    expect(screen.getByText("Side-by-Side Comparison (1/3)")).toBeInTheDocument();

    // Switch to Agent Systems tab triggers agent query
    fireEvent.click(screen.getByRole("tab", { name: /Agent Systems/i }));
    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledWith(
        expect.objectContaining({ entity_type: "agent", benchmark_id: "swebench_verified" }),
      );
    });
  });
});
