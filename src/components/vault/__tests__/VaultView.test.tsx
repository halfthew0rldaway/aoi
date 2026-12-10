import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { VaultView } from "@/components/vault/VaultView";
import { nexusApi } from "@/lib/api";

vi.mock("@/lib/api", () => ({
  ApiAuthError: class ApiAuthError extends Error {},
  nexusApi: {
    fetchVaultStatus: vi.fn(),
    fetchVaultItems: vi.fn(),
    revealVaultItem: vi.fn(),
    createVaultItem: vi.fn(),
    updateVaultItem: vi.fn(),
    deleteVaultItem: vi.fn(),
    restoreVaultItem: vi.fn(),
    fetchVaultAudit: vi.fn(),
    generateVaultSecret: vi.fn(),
    exportVaultBundle: vi.fn(),
    importVaultBundle: vi.fn(),
  },
}));

describe("VaultView", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(nexusApi.fetchVaultStatus).mockResolvedValue({
      ok: true,
      total_active: 1,
      trash_count: 0,
      by_category: { vps_server: 1 },
      by_environment: { prod: 1 },
      encryption_backend: "fernet-aes-hmac",
      key_source: "env:AOI_SESSION_SIGNING_KEY",
      categories: ["vps_server", "email", "api_key", "other"],
      environments: ["prod", "personal"],
      health: {
        expired: 0,
        expiring_soon: 0,
        rotation_overdue: 0,
        weak_passwords: 0,
        reused_passwords: 0,
      },
    });
    vi.mocked(nexusApi.fetchVaultItems).mockResolvedValue({
      total: 1,
      items: [
        {
          id: "v1",
          title: "Oracle Batam 12GB",
          category: "vps_server",
          provider: "Oracle Cloud",
          environment: "prod",
          username: "ubuntu",
          email: "",
          host: "168.110.201.48",
          private_ip: "10.0.0.224",
          tailscale_ip: "100.103.133.90",
          port: "22",
          url: "https://168-110-201-48.sslip.io",
          tags: ["oracle", "batam"],
          public_fields: [],
          secret_keys: ["password"],
          has_secret: true,
          notes: "Primary AOI host",
          password_strength: "strong",
          password_reused: false,
          pinned: true,
          expires_at: "",
          rotate_every_days: 0,
          last_rotated_at: "2026-12-10T00:00:00Z",
          history_count: 0,
          expiry_status: "none",
          days_until_expiry: null,
          rotation_overdue: false,
          created_at: "2026-12-10T00:00:00Z",
          updated_at: "2026-12-10T00:00:00Z",
          deleted_at: "",
        },
      ],
    });
    vi.mocked(nexusApi.revealVaultItem).mockResolvedValue({
      id: "v1",
      title: "Oracle Batam 12GB",
      secrets: { password: "decrypted-test-secret" },
      history: [],
    });
  });

  it("renders metadata without plaintext secrets until explicitly revealed", async () => {
    render(<VaultView />);

    await waitFor(() => {
      expect(screen.getAllByText("Oracle Batam 12GB").length).toBeGreaterThan(0);
    });
    expect(screen.getByText("ssh ubuntu@100.103.133.90")).toBeInTheDocument();
    expect(screen.queryByText("decrypted-test-secret")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Reveal Secrets/i }));

    await waitFor(() => {
      expect(screen.getByText("decrypted-test-secret")).toBeInTheDocument();
    });
    expect(nexusApi.revealVaultItem).toHaveBeenCalledWith("v1");
  });
});
