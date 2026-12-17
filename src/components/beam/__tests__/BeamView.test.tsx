import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { BeamView } from "@/components/beam/BeamView";
import { nexusApi } from "@/lib/api";

vi.mock("@/lib/api", () => ({
  ApiAuthError: class ApiAuthError extends Error {},
  nexusApi: {
    fetchBeamStatus: vi.fn(),
    fetchBeamItems: vi.fn(),
    fetchHubOverview: vi.fn(),
    syncBeamFromTelegram: vi.fn(),
    createBeamSnippet: vi.fn(),
  },
}));

describe("BeamView", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(nexusApi.fetchBeamStatus).mockResolvedValue({
      ok: true,
      active_count: 1,
      trash_count: 0,
      from_telegram_count: 1,
      to_telegram_count: 0,
      pending_uploads: 0,
      used_bytes: 2048,
      used_human: "2.0 KB",
      quota_bytes: 20 * 1024 * 1024 * 1024,
      quota_human: "20.0 GB",
      disk_free_human: "105.0 GB",
      chunk_size_bytes: 4 * 1024 * 1024,
      telegram_direct_limit_mb: 45,
      telegram_configured: true,
      telegram_inbound_dedicated: false,
    });
    vi.mocked(nexusApi.fetchBeamItems).mockResolvedValue({
      total: 1,
      items: [
        {
          id: "b1",
          kind: "file",
          direction: "telegram_to_aoi",
          filename: "materi-kulon.pdf",
          mime_type: "application/pdf",
          size_bytes: 2048,
          size_human: "2.0 KB",
          sha256: "abcdef1234567890",
          snippet_text: "",
          caption: "Received from Telegram",
          tags: ["telegram"],
          pinned: false,
          previewable: true,
          telegram_status: "received",
          telegram_detail: "",
          download_count: 0,
          expires_at: "",
          created_at: "2026-12-11T02:00:00Z",
          updated_at: "2026-12-11T02:00:00Z",
          deleted_at: "",
          active_shares: [],
        },
      ],
    });
    vi.mocked(nexusApi.fetchHubOverview).mockResolvedValue({
      ok: true,
      fleet: {
        ok: true,
        beszel_url: "http://43.156.98.225:4567",
        source: "beszel",
        error: "",
        systems: [
          {
            id: "s1",
            name: "Sumopod VPS",
            host: "sumopod",
            status: "up",
            cpu_pct: 3.2,
            mem_pct: 63.9,
            disk_pct: 83.5,
            uptime_s: 4320000,
            cores: 2,
            agent_version: "0.21.1",
          },
        ],
        alerts: [{ severity: "warning", system: "Sumopod VPS", message: "Sumopod VPS disk usage is 83.5% (>= 80% threshold)" }],
        checked_at: "2026-12-11T02:00:00Z",
      },
      kulon: {
        ok: true,
        region: "ap-batam-1",
        cache: { present: true, updated_at: "2026-12-11T02:00:00Z", courses: 6, pending_items: 2 },
        live_probe: { checked: false },
      },
      watchers: { watchers: [], total: 0 },
      renewals: { ok: true, urgent_count: 0, upcoming_count: 0, rotation_due_count: 0, urgent: [], upcoming: [], rotation_due: [] },
    });
  });

  it("renders beamed Telegram files and switches to Fleet Radar tab", async () => {
    render(<BeamView />);

    await waitFor(() => {
      expect(screen.getAllByText("materi-kulon.pdf").length).toBeGreaterThanOrEqual(1);
    });

    fireEvent.click(screen.getByRole("button", { name: /Fleet & Radar/i }));

    await waitFor(() => {
      expect(screen.getByText("Sumopod VPS")).toBeInTheDocument();
      expect(screen.getAllByText(/83.5%/).length).toBeGreaterThan(0);
    });
  });
});
