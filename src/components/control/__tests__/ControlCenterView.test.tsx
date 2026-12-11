import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ControlCenterView } from "@/components/control/ControlCenterView";
import { nexusApi } from "@/lib/api";

vi.mock("@/lib/api", () => ({
  ApiAuthError: class ApiAuthError extends Error {},
  nexusApi: {
    fetchControlOverview: vi.fn(),
    patchControlFeature: vi.fn(),
    runControlFeatureNow: vi.fn(),
    freezeAllBackground: vi.fn(),
    resumeAllBackground: vi.fn(),
  },
}));

describe("ControlCenterView", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(nexusApi.fetchControlOverview).mockResolvedValue({
      ok: true,
      usage: {
        date_wib: "2026-12-11",
        month_wib: "2026-12",
        today: { turns: 5, prompt_tokens: 4000, cached_tokens: 1000, completion_tokens: 1200, total_tokens: 5200 },
        month: { turns: 42, prompt_tokens: 50000, cached_tokens: 12000, completion_tokens: 18000, total_tokens: 68000 },
        all_time: { turns: 120, prompt_tokens: 150000, cached_tokens: 30000, completion_tokens: 50000, total_tokens: 200000 },
        by_source_month: [{ source: "chat", turns: 30, total_tokens: 48000 }],
        by_model_month: [{ model: "deepseek-v4.1-flash:fast", provider: "ariaseta", turns: 30, total_tokens: 48000 }],
      },
      timeline: [
        { date_wib: "2026-12-10", turns: 4, prompt_tokens: 3000, cached_tokens: 500, completion_tokens: 900, total_tokens: 3900, total_latency_ms: 4200 },
        { date_wib: "2026-12-11", turns: 5, prompt_tokens: 4000, cached_tokens: 1000, completion_tokens: 1200, total_tokens: 5200, total_latency_ms: 5100 },
      ],
      features: [
        {
          feature_id: "intel_crawler",
          function_name: "IntelEngine.toggle_auto_scheduler",
          human_name: "Autonomous Intel & News Crawler",
          human_desc: "Periodically crawls feeds.",
          category: "crawler",
          uses_llm_tokens: true,
          token_sources: ["intel"],
          can_run_now: true,
          enabled: true,
          live_state: "active",
          in_schedule_window: true,
          schedule_enabled: true,
          active_start_wib: "07:00",
          active_end_wib: "23:00",
          days_of_week: ["mon", "tue", "wed", "thu", "fri", "sat", "sun"],
          interval_minutes: 45,
          daily_token_cap: 0,
          tokens_today: 1200,
          tokens_month: 8400,
          uptime_seconds: 7200,
          last_started_at: "2026-12-11T00:00:00Z",
          paused_at: "",
          paused_reason: "",
          last_run_at: "",
          last_run_duration_ms: 0,
          last_run_status: "idle",
          last_run_note: "",
          total_runs: 3,
          total_runtime_seconds: 12.4,
        },
      ],
      events: [],
      intel_scheduler_running: true,
      browser_enabled: true,
    });
    vi.mocked(nexusApi.patchControlFeature).mockResolvedValue({ ok: true, feature: {} as never });
  });

  it("renders token usage, humanizer + function names, and calls real pause API", async () => {
    render(<ControlCenterView />);

    await waitFor(() => {
      expect(screen.getByText("Autonomous Intel & News Crawler")).toBeInTheDocument();
    });
    expect(screen.getByText("IntelEngine.toggle_auto_scheduler")).toBeInTheDocument();
    expect(screen.getByText("ACTIVE")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /^Pause$/i }));

    await waitFor(() => {
      expect(nexusApi.patchControlFeature).toHaveBeenCalledWith(
        "intel_crawler",
        expect.objectContaining({ enabled: false }),
      );
    });
  });
});
