import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import { GoogleDriveView } from "../GoogleDriveView";
import { nexusApi } from "@/lib/api";
import type { GoogleAccountsResponse } from "@/types/nexus";

const MOCK_ACCOUNTS: GoogleAccountsResponse = {
  ok: true,
  oauth: {
    configured: false,
    has_client_id: false,
    has_client_secret: false,
    redirect_uri: "https://aoi.local/api/google/oauth/callback",
    setup_steps: ["Create OAuth 2.0 Web client in Google Cloud Console."],
  },
  accounts: [
    {
      account_key: "college_workspace",
      label: "College Workspace",
      namespace: "college_workspace",
      description: "University Workspace",
      status: "disconnected",
      connected: false,
      scopes: [],
      has_write_scope: false,
      indexing_enabled: true,
      auto_sync_enabled: false,
      indexing_paused: false,
      selected_targets_count: 0,
      indexed_docs_count: 0,
    },
    {
      account_key: "personal_drive",
      label: "Personal Drive",
      namespace: "personal_drive",
      description: "Personal 5 TB Drive",
      status: "disconnected",
      connected: false,
      scopes: [],
      has_write_scope: false,
      indexing_enabled: true,
      auto_sync_enabled: false,
      indexing_paused: false,
      selected_targets_count: 0,
      indexed_docs_count: 0,
    },
  ],
};

describe("GoogleDriveView", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("shows honest disconnected OAuth setup state and switches between College Workspace and Personal Drive", async () => {
    vi.spyOn(nexusApi, "fetchGoogleAccounts").mockResolvedValue(MOCK_ACCOUNTS);
    vi.spyOn(nexusApi, "fetchGoogleIndex").mockResolvedValue({
      ok: true,
      selections: [],
      indexed_docs: [],
    });

    render(<GoogleDriveView onAuthRequired={vi.fn()} />);

    await waitFor(() => {
      expect(screen.getByText("Google OAuth Client Setup Required on VPS")).toBeInTheDocument();
    });
    expect(screen.getByText("College Workspace")).toBeInTheDocument();
    expect(screen.getAllByText("Personal Drive").length).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole("button", { name: /College Workspace/i }));
    await waitFor(() => {
      expect(screen.getByRole("tab", { name: /College Workspace/i })).toBeInTheDocument();
    });
  });
});
