import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CouncilView } from "@/components/council/CouncilView";
import { VerdictPushDrawer } from "@/components/council/VerdictPushDrawer";
import { ApiAuthError, nexusApi } from "@/lib/api";
import type { CouncilStagePayload, CouncilStreamEvent } from "@/types/nexus";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function createDeferred<T = void>() {
  let resolve!: (value: T | PromiseLike<T>) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe("CouncilView & Council War Room", () => {
  it("submits topic with context chips, streams models -> architect -> red_team -> verdict, and renders all 3 columns with metadata", async () => {
    const deferred = createDeferred<void>();
    let emitEvent: ((event: CouncilStreamEvent) => void) | null = null;

    const streamSpy = vi
      .spyOn(nexusApi, "streamCouncil")
      .mockImplementation(async (_payload, onEvent) => {
        emitEvent = onEvent;
        await deferred.promise;
      });

    const { container } = render(
      <CouncilView onTasksPushed={vi.fn()} onAuthRequired={vi.fn()} />,
    );

    expect(
      screen.getByRole("heading", { name: "The Pragmatic Architect" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Red-Team Devil's Advocate" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Friday Prime Verdict" }),
    ).toBeInTheDocument();
    expect(container.querySelectorAll("canvas").length).toBe(3);

    const campusChip = screen.getByRole("button", { name: /Include Campus/i });
    const graphChip = screen.getByRole("button", {
      name: /Include Causal Graph/i,
    });
    const healthChip = screen.getByRole("button", {
      name: /Include Health Profile/i,
    });

    fireEvent.click(campusChip);
    fireEvent.click(graphChip);
    fireEvent.click(healthChip);

    expect(campusChip).toHaveAttribute("aria-pressed", "true");
    expect(graphChip).toHaveAttribute("aria-pressed", "true");
    expect(healthChip).toHaveAttribute("aria-pressed", "true");

    const topicInput = screen.getByLabelText(/Council topic/i);
    fireEvent.change(topicInput, {
      target: { value: "Should we deploy friday-api before finals week?" },
    });

    fireEvent.click(screen.getByRole("button", { name: /Convene Council/i }));

    await waitFor(() => {
      expect(streamSpy).toHaveBeenCalledWith(
        {
          topic: "Should we deploy friday-api before finals week?",
          include_campus: true,
          include_graph: true,
          include_health: true,
        },
        expect.any(Function),
      );
    });

    // Emit models event first; columns should show assigned model + pending skeleton
    emitEvent!({
      type: "models",
      data: {
        models: [
          { id: "claude-sonnet-arch", status: "ready", latency_ms: 42 },
          { id: "deepseek-r1-red", status: "ready", latency_ms: 58 },
          { id: "friday-prime-judge", status: "ready", latency_ms: 35 },
        ],
      },
    });

    await waitFor(() => {
      expect(screen.getByText("claude-sonnet-arch")).toBeInTheDocument();
      expect(screen.getByText("deepseek-r1-red")).toBeInTheDocument();
      expect(screen.getByText("friday-prime-judge")).toBeInTheDocument();
    });

    // Emit architect stage (live, preview: false)
    emitEvent!({
      type: "architect",
      data: {
        model: "claude-sonnet-arch",
        latency_ms: 812,
        response: "Stage behind a systemd override and verify health probes.",
        preview: false,
      },
    });

    await waitFor(() => {
      expect(
        screen.getByText(
          /Stage behind a systemd override and verify health probes\./,
        ),
      ).toBeInTheDocument();
      expect(screen.getByText("812 ms")).toBeInTheDocument();
    });

    // Emit red_team stage (live, preview: false)
    emitEvent!({
      type: "red_team",
      data: {
        model: "deepseek-r1-red",
        latency_ms: 1094,
        response: "Finals overlap increases risk if PocketDock auth breaks.",
        preview: false,
      },
    });

    await waitFor(() => {
      expect(
        screen.getByText(
          /Finals overlap increases risk if PocketDock auth breaks\./,
        ),
      ).toBeInTheDocument();
      expect(screen.getByText("1094 ms")).toBeInTheDocument();
    });

    // Emit verdict stage (live, preview: false)
    emitEvent!({
      type: "verdict",
      data: {
        model: "friday-prime-judge",
        latency_ms: 640,
        response:
          "Consensus:\n- Run bridge dry-run on localhost first\n- Defer VPS cutover until after Thursday exam",
        preview: false,
      },
    });

    deferred.resolve();

    await waitFor(() => {
      expect(
        screen.getByText(/Run bridge dry-run on localhost first/),
      ).toBeInTheDocument();
      expect(screen.getByText("640 ms")).toBeInTheDocument();
    });

    // Live responses (preview === false) must never show [LOCAL PREVIEW]
    expect(screen.queryByText("[LOCAL PREVIEW]")).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Push Verdict → PocketDock/i }),
    ).toBeInTheDocument();
  });

  it("shows [LOCAL PREVIEW] badge only when stage preview === true", async () => {
    vi.spyOn(nexusApi, "streamCouncil").mockImplementation(
      async (_payload, onEvent) => {
        onEvent({
          type: "models",
          data: {
            models: [
              { id: "snapshot-architect", status: "preview", latency_ms: 12 },
              { id: "snapshot-skeptic", status: "preview", latency_ms: 14 },
              { id: "snapshot-friday-prime", status: "preview", latency_ms: 10 },
            ],
          },
        });
        onEvent({
          type: "architect",
          data: {
            model: "snapshot-architect",
            latency_ms: 12,
            response: "Architectural baseline in local snapshot mode.",
            preview: true,
          },
        });
        onEvent({
          type: "red_team",
          data: {
            model: "snapshot-skeptic",
            latency_ms: 14,
            response: "Risk audit in local snapshot mode.",
            preview: true,
          },
        });
        onEvent({
          type: "verdict",
          data: {
            model: "snapshot-friday-prime",
            latency_ms: 10,
            response: "- Verify snapshot fallback locally",
            preview: true,
          },
        });
      },
    );

    render(<CouncilView onTasksPushed={vi.fn()} onAuthRequired={vi.fn()} />);

    fireEvent.change(screen.getByLabelText(/Council topic/i), {
      target: { value: "Check snapshot fallback" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Convene Council/i }));

    await waitFor(() => {
      expect(screen.getAllByText("[LOCAL PREVIEW]").length).toBe(3);
    });
  });

  it("opens VerdictPushDrawer with editable extracted tasks and pushes checked items via nexusApi.pushPocketDockTasks", async () => {
    const onTasksPushed = vi.fn();

    vi.spyOn(nexusApi, "streamCouncil").mockImplementation(
      async (_payload, onEvent) => {
        onEvent({
          type: "verdict",
          data: {
            model: "friday-prime-judge",
            latency_ms: 510,
            response: [
              "Action Plan:",
              "- Verify systemd restart policy on VPS",
              "- Run kulon sync before 06:30 commute",
              "- Archive stale causal edges",
            ].join("\n"),
            preview: false,
          },
        });
      },
    );

    const pushSpy = vi
      .spyOn(nexusApi, "pushPocketDockTasks")
      .mockResolvedValue({
        ok: true,
        reachable: true,
        applied: 2,
        tasks: [],
      });

    render(
      <CouncilView onTasksPushed={onTasksPushed} onAuthRequired={vi.fn()} />,
    );

    fireEvent.change(screen.getByLabelText(/Council topic/i), {
      target: { value: "Nightly ops plan" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Convene Council/i }));

    const pushTrigger = await screen.findByRole("button", {
      name: /Push Verdict → PocketDock/i,
    });
    fireEvent.click(pushTrigger);

    const dialog = screen.getByRole("dialog", {
      name: /Push Verdict to PocketDock/i,
    });
    expect(dialog).toBeInTheDocument();

    const checkboxes = within(dialog).getAllByRole("checkbox");
    expect(checkboxes).toHaveLength(3);
    checkboxes.forEach((checkbox) => expect(checkbox).toBeChecked());

    const titleInputs = within(dialog).getAllByRole("textbox");
    expect(titleInputs[0]).toHaveValue("Verify systemd restart policy on VPS");
    expect(titleInputs[1]).toHaveValue(
      "Run kulon sync before 06:30 commute",
    );
    expect(titleInputs[2]).toHaveValue("Archive stale causal edges");

    // Edit first item and uncheck third item
    fireEvent.change(titleInputs[0], {
      target: { value: "Verify systemd restart policy on vps-prod" },
    });
    fireEvent.click(checkboxes[2]);
    expect(checkboxes[2]).not.toBeChecked();

    fireEvent.click(
      within(dialog).getByRole("button", { name: /Confirm Push/i }),
    );

    await waitFor(() => {
      expect(pushSpy).toHaveBeenCalledTimes(1);
    });

    const pushedTasks = pushSpy.mock.calls[0][0];
    expect(pushedTasks).toHaveLength(2);
    expect(pushedTasks[0]).toMatchObject({
      title: "Verify systemd restart policy on vps-prod",
      statusName: "TODO",
      priorityWeight: 2,
      serializedTags: '["council"]',
    });
    expect(typeof pushedTasks[0].id).toBe("string");
    expect(pushedTasks[0].id.length).toBeGreaterThan(0);

    expect(pushedTasks[1]).toMatchObject({
      title: "Run kulon sync before 06:30 commute",
      statusName: "TODO",
      priorityWeight: 2,
      serializedTags: '["council"]',
    });

    await waitFor(() => {
      expect(onTasksPushed).toHaveBeenCalledTimes(1);
      expect(
        screen.queryByRole("dialog", { name: /Push Verdict to PocketDock/i }),
      ).not.toBeInTheDocument();
    });
  });

  it("invokes onAuthRequired when streamCouncil or pushPocketDockTasks throws ApiAuthError", async () => {
    const onAuthRequired = vi.fn();

    vi.spyOn(nexusApi, "streamCouncil").mockRejectedValueOnce(
      new ApiAuthError(),
    );

    render(
      <CouncilView onTasksPushed={vi.fn()} onAuthRequired={onAuthRequired} />,
    );

    fireEvent.change(screen.getByLabelText(/Council topic/i), {
      target: { value: "Protected check" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Convene Council/i }));

    await waitFor(() => {
      expect(onAuthRequired).toHaveBeenCalledTimes(1);
    });
  });

  it("preserves user-edited checklist items in VerdictPushDrawer when re-rendered with a new onClose reference", () => {
    const verdict: CouncilStagePayload = {
      model: "friday-prime-judge",
      latency_ms: 420,
      response: [
        "- Verify systemd restart policy on VPS",
        "- Run kulon sync before 06:30 commute",
      ].join("\n"),
      preview: false,
    };

    const initialOnClose = vi.fn();
    const updatedOnClose = vi.fn();
    const onTasksPushed = vi.fn();
    const onAuthRequired = vi.fn();

    const { rerender } = render(
      <VerdictPushDrawer
        open
        verdict={verdict}
        onClose={initialOnClose}
        onTasksPushed={onTasksPushed}
        onAuthRequired={onAuthRequired}
      />,
    );

    const dialog = screen.getByRole("dialog", {
      name: /Push Verdict to PocketDock/i,
    });

    // Edit first title, uncheck second item, and add a custom item
    fireEvent.change(within(dialog).getByLabelText("Task title 1"), {
      target: { value: "Edited VPS restart policy" },
    });
    fireEvent.click(within(dialog).getByLabelText("Include task 2"));
    fireEvent.click(within(dialog).getByRole("button", { name: /Add action item/i }));
    fireEvent.change(within(dialog).getByLabelText("Task title 3"), {
      target: { value: "Custom follow-up action" },
    });

    // Re-render with a new onClose callback identity while drawer remains open
    rerender(
      <VerdictPushDrawer
        open
        verdict={verdict}
        onClose={updatedOnClose}
        onTasksPushed={onTasksPushed}
        onAuthRequired={onAuthRequired}
      />,
    );

    expect(within(dialog).getByLabelText("Task title 1")).toHaveValue(
      "Edited VPS restart policy",
    );
    expect(within(dialog).getByLabelText("Include task 1")).toBeChecked();
    expect(within(dialog).getByLabelText("Include task 2")).not.toBeChecked();
    expect(within(dialog).getByLabelText("Task title 3")).toHaveValue(
      "Custom follow-up action",
    );
    expect(within(dialog).getByLabelText("Include task 3")).toBeChecked();

    // Pressing Escape invokes the latest onClose reference
    fireEvent.keyDown(window, { key: "Escape" });
    expect(initialOnClose).not.toHaveBeenCalled();
    expect(updatedOnClose).toHaveBeenCalledTimes(1);
  });
});
