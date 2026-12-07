import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import {
  AdaptiveBlockView,
  parseValidatedAdaptiveBlock,
} from "@/components/chat/AdaptiveResponseBlocks";
import { FridayCompanion } from "@/components/chat/FridayCompanion";
import { MessageContent } from "@/components/chat/MessageContent";

afterEach(() => {
  cleanup();
});

describe("AdaptiveResponseBlocks", () => {
  it("validates and renders allowlisted editorial_summary and interactive checklist blocks", () => {
    const raw = JSON.stringify({
      type: "editorial_summary",
      eyebrow: "Research Brief",
      headline: "Local-First Personal Workspaces",
      dek: "Calm typography outperforms repetitive dashboard cards.",
      points: ["Grounded citations build trust", "Adaptive layouts stay readable"],
      sources: ["Ars Technica", "MDN"],
    });
    const parsed = parseValidatedAdaptiveBlock(raw);
    expect(parsed).not.toBeNull();
    render(<AdaptiveBlockView block={parsed!} />);

    expect(screen.getByText("Local-First Personal Workspaces")).toBeInTheDocument();
    expect(screen.getByText("Grounded citations build trust")).toBeInTheDocument();
    expect(screen.getByText("Ars Technica")).toBeInTheDocument();

    const checklist = parseValidatedAdaptiveBlock(
      JSON.stringify({
        type: "checklist",
        title: "Deploy Steps",
        items: [{ label: "Run vitest", done: false }],
      }),
    );
    expect(checklist).not.toBeNull();
    render(<AdaptiveBlockView block={checklist!} />);

    const itemBtn = screen.getByRole("button", { name: /Run vitest/i });
    expect(itemBtn).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(itemBtn);
    expect(itemBtn).toHaveAttribute("aria-pressed", "true");
  });

  it("rejects unknown block types and malformed JSON cleanly with Markdown fallback", () => {
    expect(parseValidatedAdaptiveBlock('{"type":"script","html":"<script>alert(1)</script>"}')).toBeNull();
    expect(parseValidatedAdaptiveBlock("{not valid json")).toBeNull();

    const markdown = [
      "```aoi-block",
      JSON.stringify({
        type: "timeline",
        title: "Milestones",
        steps: [{ when: "Dec 8", title: "Editorial launch" }],
      }),
      "```",
    ].join("\n");

    render(<MessageContent content={markdown} />);
    expect(screen.getByText("Editorial launch")).toBeInTheDocument();
    expect(screen.getByText("Dec 8")).toBeInTheDocument();
  });
});

describe("FridayCompanion", () => {
  it("exposes accessible status label for runtime states", () => {
    render(<FridayCompanion state="searching" statusLabel="Searching Drive" size="sm" />);
    expect(screen.getByRole("img", { name: /Friday status: Searching Drive/i })).toBeInTheDocument();
  });
});
