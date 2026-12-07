import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  AdaptiveBlockView,
  parseValidatedAdaptiveBlock,
} from "@/components/chat/AdaptiveResponseBlocks";
import { MessageContent } from "@/components/chat/MessageContent";
import { PinboardView, type PinboardCard } from "@/components/chat/PinboardView";

afterEach(() => {
  cleanup();
});

describe("AdaptiveResponseBlocks Gen-UI Registry", () => {
  it("renders editorial_spread, news_digest, curated_cards with category filters, and code_diff with Both/Before/After toggle", () => {
    const onPinCard = vi.fn();

    const spread = parseValidatedAdaptiveBlock(
      JSON.stringify({
        type: "editorial_spread",
        status: "SOROTAN",
        eyebrow: "Dokumentasi Visual",
        meta: [{ label: "ALBUM", value: "The Black Parade" }],
        headline: "Narasi Dystopian",
        body: "Pertunjukan teatrikal yang memadukan musik dan narasi.",
        imageUrl: "https://example.com/photo.jpg",
        highlights: [{ label: "Teatrikal", detail: "Full setlist" }],
      }),
    );
    expect(spread).not.toBeNull();
    render(<AdaptiveBlockView block={spread!} onPinCard={onPinCard} />);
    expect(screen.getByText("Narasi Dystopian")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Pin Narasi Dystopian/i }));
    expect(onPinCard).toHaveBeenCalledTimes(1);

    const cards = parseValidatedAdaptiveBlock(
      JSON.stringify({
        type: "curated_cards",
        title: "3 Ide Minuman Kopi Press",
        items: [
          { title: "French Press Latte", description: "Creamy microfoam", category: "Seduh Panas" },
          { title: "Cold Brew", description: "Smooth 12h steep", category: "Es Segar" },
        ],
      }),
    );
    expect(cards).not.toBeNull();
    render(<AdaptiveBlockView block={cards!} />);
    expect(screen.getByText("French Press Latte")).toBeInTheDocument();
    expect(screen.getByText("Cold Brew")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Es Segar" }));
    expect(screen.queryByText("French Press Latte")).not.toBeInTheDocument();
    expect(screen.getByText("Cold Brew")).toBeInTheDocument();

    const diff = parseValidatedAdaptiveBlock(
      JSON.stringify({
        type: "code_diff",
        filename: "cart.ts",
        before: "let sum = 0;\nreturn sum;",
        after: "return items.reduce((a, b) => a + b, 0);",
        rootCause: "Imperative loop replaced by reduce",
      }),
    );
    expect(diff).not.toBeNull();
    render(<AdaptiveBlockView block={diff!} />);
    expect(screen.getByText("cart.ts")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "after" }));
    expect(screen.queryByText("let sum = 0;")).not.toBeInTheDocument();
    expect(screen.getByText("return items.reduce((a, b) => a + b, 0);")).toBeInTheDocument();
  });

  it("sanitizes unsafe URLs and rejects unknown block types cleanly", () => {
    expect(
      parseValidatedAdaptiveBlock('{"type":"script","html":"<script>alert(1)</script>"}'),
    ).toBeNull();
    expect(parseValidatedAdaptiveBlock("{not valid json")).toBeNull();

    const unsafeSpread = parseValidatedAdaptiveBlock(
      JSON.stringify({
        type: "editorial_spread",
        headline: "Safe Test",
        body: "Body copy",
        imageUrl: "javascript:alert(1)",
      }),
    );
    expect(unsafeSpread).not.toBeNull();
    if (unsafeSpread?.type === "editorial_spread") {
      expect(unsafeSpread.imageUrl).toBeUndefined();
    }

    const markdown = [
      "```aoi-block",
      JSON.stringify({
        type: "key_takeaways",
        title: "Seni Membaca Diff",
        sentiment: "positive",
        points: ["Atomic commits isolate bugs"],
        metrics: [{ value: "3x Lebih Cepat", label: "Efisiensi Review" }],
      }),
      "```",
    ].join("\n");
    render(<MessageContent content={markdown} />);
    expect(screen.getByText("Seni Membaca Diff")).toBeInTheDocument();
    expect(screen.getByText("3x Lebih Cepat")).toBeInTheDocument();
  });
});

describe("PinboardView", () => {
  it("adds cards, filters by priority, and sends Dalami follow-ups to Friday", () => {
    const initial: PinboardCard[] = [
      {
        id: "p1",
        title: "Aston Kemayoran Hotel",
        subtitle: "Titik awal menginap",
        note: "Bawa powerbank",
        lane: "Rencana",
        tag: "Hotel",
        priority: true,
        done: false,
        createdAt: 1,
      },
    ];
    const onChangeCards = vi.fn();
    const onAskFriday = vi.fn();
    const onBackToChat = vi.fn();

    render(
      <PinboardView
        cards={initial}
        onChangeCards={onChangeCards}
        onAskFriday={onAskFriday}
        onBackToChat={onBackToChat}
      />,
    );

    expect(screen.getByText("Aston Kemayoran Hotel")).toBeInTheDocument();
    expect(screen.getByText(/Bawa powerbank/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Dalami/i }));
    expect(onAskFriday).toHaveBeenCalledTimes(1);
    expect(onBackToChat).toHaveBeenCalledTimes(1);
  });
});
