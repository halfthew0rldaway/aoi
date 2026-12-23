import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import BugBountyView from "../BugBountyView";

function mockJson(payload: unknown, ok = true, status = 200) {
  return Promise.resolve({
    ok,
    status,
    statusText: ok ? "OK" : "Error",
    clone: () => ({ json: () => Promise.resolve(payload) }),
    json: () => Promise.resolve(payload),
  } as Response);
}

describe("BugBountyView", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("renders overview, navigates tabs, and runs scope check without refetch loop", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.includes("/api/bugbounty/overview")) {
        return mockJson({
          ok: true,
          enabled: true,
          isolated_db_path: "/tmp/ws/bugbounty/bugbounty.db",
          counts: { programs: 1, authorized_programs: 1, findings_validated: 0 },
          rewards_total_usd: 0,
          recent_audit: [],
        });
      }
      if (url.includes("/api/bugbounty/programs")) {
        return mockJson({
          ok: true,
          programs: [
            {
              id: "prog_1",
              platform: "local_lab",
              handle: "owasp-juice-shop-local",
              name: "OWASP Juice Shop (Local Lab)",
              program_type: "local_lab",
              safe_harbor: true,
              status: "authorized",
              reward_min: 0,
              reward_max: 0,
              in_scope: ["127.0.0.1"],
              out_of_scope: [],
              automation_policy: "human_in_loop",
              rate_limit_rps: 5,
            },
          ],
        });
      }
      if (url.includes("/api/bugbounty/findings")) return mockJson({ ok: true, findings: [] });
      if (url.includes("/api/bugbounty/reports")) return mockJson({ ok: true, reports: [] });
      if (url.includes("/api/bugbounty/learning")) {
        return mockJson({
          ok: true,
          lessons: [
            {
              id: "idor-bola-mastery",
              title: "BOLA / IDOR Across REST & GraphQL",
              difficulty: "beginner",
              summary: "Test object IDs between two owned accounts.",
              reference_url: "https://owasp.org/API-Security/",
              lab_hint: "Juice Shop",
              status: "not_started",
            },
          ],
        });
      }
      if (url.includes("/api/bugbounty/operations")) {
        return mockJson({
          ok: true,
          worker_running: true,
          worker_state: "idle",
          scheduler_active: true,
          last_success_at: "2026-12-23T08:00:00+00:00",
          next_tick_at: "2026-12-23T08:01:00+00:00",
          queue_counts: { completed: 4 },
          notifications: [],
          llm_routing: { configured: true, source: "environment", model: "aoi-model", daily_tokens_used: 0, daily_token_budget: 15000, budget_exhausted: false },
        });
      }
      if (url.includes("/api/bugbounty/scope/check")) {
        return mockJson({ ok: true, allowed: true, reason: "Matches local lab loopback." });
      }
      return mockJson({ ok: false, detail: "Not found" }, false, 404);
    });

    render(<BugBountyView />);
    expect(await screen.findByText("OWASP Juice Shop (Local Lab)")).toBeInTheDocument();

    // Ensure initial load fires exactly 6 requests (no redundant loop)
    expect(fetchMock).toHaveBeenCalledTimes(6);

    fireEvent.click(screen.getByRole("button", { name: /Scope & Policy/i }));
    fireEvent.click(screen.getByRole("button", { name: /Verify Scope/i }));
    await waitFor(() => {
      expect(screen.getByText(/Matches local lab loopback/i)).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /Learning Lab/i }));
    expect(await screen.findByText("BOLA / IDOR Across REST & GraphQL")).toBeInTheDocument();
  });

  it("shows error banner when module is disabled (503)", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(() =>
      mockJson({ detail: "Bug Bounty Research Engine is disabled (AOI_BUGBOUNTY_ENABLED=0)." }, false, 503),
    );
    render(<BugBountyView />);
    expect(await screen.findByText(/AOI_BUGBOUNTY_ENABLED=0/i)).toBeInTheDocument();
  });
});
