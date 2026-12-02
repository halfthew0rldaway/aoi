import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  ApiAuthError: class ApiAuthError extends Error {},
  fetchProactiveAlerts: vi.fn(),
  fetchUniversalClipboard: vi.fn(),
  fetchCalendarEvents: vi.fn(),
  fetchGithubActivity: vi.fn(),
}));

vi.mock("@/lib/api", () => ({
  ApiAuthError: mocks.ApiAuthError,
  nexusApi: mocks,
}));

let ProactiveHubTab: typeof import("../ProactiveHubTab").ProactiveHubTab;
const originalUserAgent = navigator.userAgent;
const originalClipboardDescriptor = Object.getOwnPropertyDescriptor(
  navigator,
  "clipboard",
);

beforeAll(async () => {
  Object.defineProperty(navigator, "userAgent", {
    configurable: true,
    value: "Mozilla/5.0 Chrome/147",
  });
  ({ ProactiveHubTab } = await import("../ProactiveHubTab"));
});

afterAll(() => {
  Object.defineProperty(navigator, "userAgent", {
    configurable: true,
    value: originalUserAgent,
  });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  if (originalClipboardDescriptor) {
    Object.defineProperty(navigator, "clipboard", originalClipboardDescriptor);
  } else {
    Reflect.deleteProperty(navigator, "clipboard");
  }
});

function mockSuccessfulProactiveReads() {
  mocks.fetchProactiveAlerts.mockResolvedValue({
    ok: true,
    rules: [],
    events: [],
  });
  mocks.fetchUniversalClipboard.mockResolvedValue({
    ok: true,
    text: "",
    device: "web",
    updated_at: "",
  });
  mocks.fetchCalendarEvents.mockResolvedValue({ ok: true, events: [] });
  mocks.fetchGithubActivity.mockResolvedValue({
    ok: true,
    username: "example",
    repos: [],
    events: [],
  });
}

describe("ProactiveHubTab", () => {
  it("shows partial initial-load failures and clears them after retry", async () => {
    mockSuccessfulProactiveReads();
    mocks.fetchProactiveAlerts.mockRejectedValueOnce(
      new Error("bridge offline"),
    );

    const user = userEvent.setup();
    render(<ProactiveHubTab onAuthRequired={vi.fn()} />);

    expect(
      await screen.findByText("Some Proactive Hub data could not be loaded."),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Alert rule name")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Retry loading" }));

    await waitFor(() => {
      expect(
        screen.queryByText("Some Proactive Hub data could not be loaded."),
      ).not.toBeInTheDocument();
    });
  });

  it("opens authentication when an initial read is unauthorized", async () => {
    mockSuccessfulProactiveReads();
    mocks.fetchProactiveAlerts.mockRejectedValueOnce(
      new mocks.ApiAuthError("token required"),
    );
    const onAuthRequired = vi.fn();

    render(<ProactiveHubTab onAuthRequired={onAuthRequired} />);

    await screen.findByText("Some Proactive Hub data could not be loaded.");
    expect(onAuthRequired).toHaveBeenCalledTimes(1);
  });

  it("explains when browser permissions block Copy Local", async () => {
      mockSuccessfulProactiveReads();
      const writeText = vi.fn().mockRejectedValue(new Error("denied"));
      Object.defineProperty(navigator, "clipboard", {
        configurable: true,
        value: { writeText },
      });

      render(<ProactiveHubTab onAuthRequired={vi.fn()} />);
      fireEvent.click(screen.getByRole("button", { name: "Copy Local" }));

      expect(await screen.findByRole("alert")).toHaveTextContent(
        "Clipboard access is blocked. Allow clipboard permission and try again.",
      );
  });

  it("opens the secured calendar feed settings instead of copying a tokenless URL", () => {
    mockSuccessfulProactiveReads();
    const onOpenCalendar = vi.fn();
    render(<ProactiveHubTab onAuthRequired={vi.fn()} onOpenCalendar={onOpenCalendar} />);

    fireEvent.click(screen.getByRole("button", { name: "Manage feed" }));

    expect(onOpenCalendar).toHaveBeenCalledOnce();
  });
});
