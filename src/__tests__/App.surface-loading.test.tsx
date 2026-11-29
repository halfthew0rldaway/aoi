import { act, cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";

const graphGate = vi.hoisted(() => {
  let pending = Promise.resolve();
  let resolvePending: () => void = () => {};
  let suspended = false;
  let failed = false;

  return {
    begin() {
      suspended = true;
      pending = new Promise<void>((resolve) => {
        resolvePending = resolve;
      });
    },
    isSuspended: () => suspended,
    shouldFail: () => failed,
    promise: () => pending,
    fail() {
      failed = true;
    },
    clearFailure() {
      failed = false;
    },
    release() {
      suspended = false;
      resolvePending();
    },
    reset() {
      suspended = false;
      failed = false;
      pending = Promise.resolve();
      resolvePending = () => {};
    },
  };
});

vi.mock("@/components/graph/NeuralLabView", async () => {
  const ReactModule = await import("react");
  return {
    default: function NeuralLabViewForLoadingTest() {
      if (graphGate.isSuspended()) throw graphGate.promise();
      if (graphGate.shouldFail()) throw new Error("Neural Graph module failed");
      return ReactModule.createElement(
        "h1",
        null,
        "Neural Memory Constellation",
      );
    },
  };
});

import App from "@/App";
import { nexusApi } from "@/lib/api";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.localStorage.clear();
  graphGate.reset();
});

it("keeps Friday available and announces a secondary surface while it loads", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  vi.spyOn(nexusApi, "fetchHealth").mockResolvedValue({
    ok: true,
    mode: "live",
    workspace: "/opt/friday",
    db_ok: true,
    pocketdock_reachable: true,
    auth_required: false,
  });
  vi.spyOn(nexusApi, "fetchPulse").mockResolvedValue({
    mood: null,
    protocol: { mode: "normal", title: "Normal Operations" },
    profile: { user: { name: "Friday user" } },
    campus: null,
    gaming: null,
    github: null,
    journey: [],
  });
  vi.spyOn(nexusApi, "fetchNodes").mockResolvedValue({
    nodes: [],
    sentinel: {
      ssh_failed_count: 0,
      listening_ports: [],
      alerts: [],
      source: "snapshot",
    },
  });
  vi.spyOn(nexusApi, "fetchMemoryGraph").mockResolvedValue({
    rules: [],
    edges: [],
    skills: [],
    dreams: [],
    matched_rule_ids: [],
  });
  vi.spyOn(nexusApi, "fetchPocketDockTasks").mockResolvedValue({
    ok: true,
    reachable: true,
    tasks: [],
  });
  vi.spyOn(nexusApi, "fetchChatStatus").mockResolvedValue({
    ok: true,
    active_engine: "local_brain",
    engines: {
      remote_llm: {
        available: false,
        source: "none",
        base_url: "",
        models: [],
      },
      ollama: { available: false, models: [] },
      local_brain: {
        available: true,
        loaded_files: [],
        rules_count: 0,
        edges_count: 0,
        skills_count: 0,
      },
    },
    persona: {
      name: "Friday",
      mood_name: "Ready",
      vibe: "Available",
      intelligence_index: "",
      protocol_mode: "normal",
      loaded_files: [],
    },
  });

  const user = userEvent.setup();
  render(<App />);
  expect(
    await screen.findByRole("heading", { name: /Friday is listening/i }),
  ).toBeInTheDocument();

  graphGate.begin();
  await user.click(screen.getByRole("button", { name: "Neural Graph" }));

  expect(await screen.findByRole("status")).toHaveTextContent(
    "Loading Neural Graph",
  );
  await user.click(screen.getByRole("button", { name: "Friday" }));
  expect(
    await screen.findByRole("heading", { name: /Friday is listening/i }),
  ).toBeInTheDocument();

  await act(async () => graphGate.release());
  await user.click(screen.getByRole("button", { name: "Neural Graph" }));
  expect(
    await screen.findByRole("heading", {
      name: "Neural Memory Constellation",
    }),
  ).toBeInTheDocument();

  graphGate.fail();
  await user.click(screen.getByRole("button", { name: "Friday" }));
  await user.click(screen.getByRole("button", { name: "Neural Graph" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Surface Render Error",
  );

  graphGate.clearFailure();
  await user.click(screen.getByRole("button", { name: "Recover Surface" }));
  expect(
    await screen.findByRole("heading", {
      name: "Neural Memory Constellation",
    }),
  ).toBeInTheDocument();
});
