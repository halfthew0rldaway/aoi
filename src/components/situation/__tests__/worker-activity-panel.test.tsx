import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  ApiAuthError: class ApiAuthError extends Error {},
  fetchWorkerActivity: vi.fn(),
}));

vi.mock("@/lib/api", () => ({
  ApiAuthError: mocks.ApiAuthError,
  nexusApi: mocks,
}));

import { WorkerActivityPanel } from "../WorkerActivityPanel";

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function workerSnapshot() {
  return {
    ok: true,
    checked_at: "2026-12-02T14:00:00+07:00",
    resource: { status: "idle", workload: null, reason: null },
    workers: [
      {
        id: "intel_feed",
        name: "Intel Feed Worker",
        purpose: "Fetch configured feeds",
        status: "running",
        activity: "Crawling AI News",
        progress: null,
        completed_units: { processed: 3, scanned: 8 },
        remaining_units: null,
        stage: "crawling",
        elapsed_ms: 125000,
        last_success: "2026-12-02T10:00:00+07:00",
        schedule: "Every 30m (guarded)",
        recent_errors: [],
        source: "intel_engine",
        batch_id: "batch-42",
      },
      {
        id: "knowledge_curation",
        name: "Knowledge Curation",
        purpose: "Review the knowledge graph",
        status: "waiting_resources",
        activity: "Waiting for resources: memory_tight",
        progress: null,
        completed_units: null,
        remaining_units: null,
        stage: null,
        elapsed_ms: null,
        last_success: null,
        schedule: "Daily 03:30 WIB",
        recent_errors: [],
        source: "scheduled",
        resource_deferral: "memory_tight",
      },
    ],
    recent_runs: [
      {
        id: 1,
        job_id: "knowledge_curation",
        status: "deferred",
        summary: "Waiting for resources: memory_tight",
        duration_ms: 0,
        ran_at: "2026-12-02 13:00:00 WIB",
        source: "scheduled",
      },
    ],
    activity_days: [
      { date: "2026-12-02", automations: 2, intel_ingestion: 8, research: 1 },
      { date: "2026-12-01", automations: 1, intel_ingestion: 0, research: 2 },
    ],
  };
}

describe("WorkerActivityPanel", () => {
  it("shows genuine worker states, measurable units, and resource deferrals", async () => {
    mocks.fetchWorkerActivity.mockResolvedValue(workerSnapshot());
    render(<WorkerActivityPanel onAuthRequired={vi.fn()} onRunAutomation={vi.fn()} />);

    expect(await screen.findByText("Crawling AI News")).toBeInTheDocument();
    expect(screen.getByText("3 processed · 8 scanned")).toBeInTheDocument();
    expect(screen.getByText("Waiting for resources")).toBeInTheDocument();
    expect(screen.getByText("memory_tight")).toBeInTheDocument();
    expect(screen.getByText("Progress not measurable")).toBeInTheDocument();
  });

  it("shows activity counts and switches the city range without inventing duration", async () => {
    mocks.fetchWorkerActivity.mockResolvedValue(workerSnapshot());
    render(<WorkerActivityPanel onAuthRequired={vi.fn()} onRunAutomation={vi.fn()} />);

    expect(await screen.findByRole("group", { name: /activity city, 12 weeks/i })).toBeInTheDocument();
    expect(screen.getByText("8 Intel items · 2 automations · 1 research")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Heatmap/i }));
    expect(screen.getByRole("group", { name: /activity heatmap, 12 weeks/i })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /City/i }));
    expect(screen.getByRole("group", { name: /activity city, 12 weeks/i })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "4 weeks" }));
    expect(screen.getByRole("group", { name: /activity city, 4 weeks/i })).toBeInTheDocument();
    expect(screen.queryByText(/focus minutes/i)).not.toBeInTheDocument();
  });

  it("retries the worker snapshot and routes authentication errors", async () => {
    const onAuthRequired = vi.fn();
    mocks.fetchWorkerActivity
      .mockRejectedValueOnce(new Error("bridge offline"))
      .mockRejectedValueOnce(new mocks.ApiAuthError("sign in"));
    render(<WorkerActivityPanel onAuthRequired={onAuthRequired} onRunAutomation={vi.fn()} />);

    fireEvent.click(await screen.findByRole("button", { name: "Retry worker snapshot" }));
    await waitFor(() => expect(onAuthRequired).toHaveBeenCalledTimes(1));
  });
});
