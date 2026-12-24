import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  AdaptiveBlockView,
  parseValidatedAdaptiveBlock,
} from "@/components/chat/AdaptiveResponseBlocks";
import { MessageContent } from "@/components/chat/MessageContent";

afterEach(() => {
  cleanup();
});

describe("Adaptive Editorial Response Suite", () => {
  it("validates and rejects malformed or unsafe payloads across new categories", () => {
    expect(parseValidatedAdaptiveBlock('{"type":"news_editorial"}')).toBeNull();
    expect(parseValidatedAdaptiveBlock('{"type":"tech_comparison","title":"X","products":[]}')).toBeNull();
    expect(parseValidatedAdaptiveBlock('{"type":"system_health_brief","headline":"OK","nodes":[]}')).toBeNull();

    const news = parseValidatedAdaptiveBlock(
      JSON.stringify({
        type: "news_editorial",
        headline: "Tech Brief",
        heroStory: {
          title: "Lead Story",
          source: "AnandTech",
          url: "javascript:alert(1)",
          imageUrl: "javascript:bad()",
          evidenceKind: "confirmed",
        },
        stories: [{ title: "Follow Story", source: "RTINGS", url: "https://rtings.com/test" }],
      }),
    );
    expect(news?.type).toBe("news_editorial");
    if (news?.type === "news_editorial") {
      expect(news.heroStory.url).toBeUndefined();
      expect(news.heroStory.imageUrl).toBeUndefined();
      expect(news.stories[0].url).toBe("https://rtings.com/test");
    }
  });

  it("renders News Editorial hero, wire list, and timeline", async () => {
    const blk = parseValidatedAdaptiveBlock(
      JSON.stringify({
        type: "news_editorial",
        language: "id",
        headline: "Kabar Hardware Minggu Ini",
        heroStory: {
          title: "Panel OLED Generasi Baru Dirilis",
          source: "TFTCentral",
          date: "2026-12-21",
          summary: "Kecerahan puncak naik tanpa meningkatkan konsumsi daya.",
          whyItMatters: "Relevan buat monitor kerja & gaming.",
          evidenceKind: "confirmed",
          url: "https://tftcentral.co.uk/news",
        },
        stories: [
          { title: "Firmware Baru Monitor 27 inci", source: "RTINGS", evidenceKind: "analysis" },
        ],
        timeline: [{ when: "Des 2026", title: "Pengumuman resmi", detail: "Sample awal dikirim." }],
      }),
    )!;
    render(<AdaptiveBlockView block={blk} />);
    await waitFor(() => {
      expect(screen.getByTestId("news-editorial-card")).toBeInTheDocument();
    }, { timeout: 5000 });
    expect(screen.getByRole("heading", { name: "Panel OLED Generasi Baru Dirilis" })).toBeInTheDocument();
    expect(screen.getByText(/Kenapa Penting/i)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Firmware Baru Monitor 27 inci" })).toBeInTheDocument();
    expect(screen.getAllByText("Pengumuman resmi").length).toBeGreaterThanOrEqual(1);
  });

  it("renders Tech Comparison with interactive Overview/Benchmarks/Specs tab switching", async () => {
    const blk = parseValidatedAdaptiveBlock(
      JSON.stringify({
        type: "tech_comparison",
        language: "en",
        title: "QD-OLED vs IPS Monitor",
        products: [
          { name: "Monitor A", price: "Rp8.5jt", pros: ["True black"], cons: ["ABL"] },
          { name: "Monitor B", price: "Rp5.2jt", pros: ["No burn-in"], cons: ["Low contrast"] },
        ],
        benchmarks: [
          { metric: "Brightness", unit: "nits", sourceKind: "benchmark", values: { "Monitor A": 450, "Monitor B": 380 } },
        ],
        specRows: [{ label: "Panel", values: ["QD-OLED", "IPS"] }],
        verdict: "Pick A for HDR, B for heavy static text.",
      }),
    )!;
    render(<AdaptiveBlockView block={blk} />);
    await waitFor(() => {
      expect(screen.getByTestId("tech-comparison-card")).toBeInTheDocument();
    }, { timeout: 5000 });
    fireEvent.click(screen.getByRole("tab", { name: "Benchmarks" }));
    expect(screen.getByText("Benchmark")).toBeInTheDocument();
    expect(screen.getByText("Lead")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Specs" }));
    expect(screen.getByText("QD-OLED")).toBeInTheDocument();
  });

  it("renders Academic Lesson with interactive flashcard flip and quiz grading", async () => {
    const blk = parseValidatedAdaptiveBlock(
      JSON.stringify({
        type: "academic_lesson",
        language: "id",
        title: "Algoritma Dijkstra",
        concept: "Shortest Path",
        summary: "Mencari jarak terpendek pada graf berbobot non-negatif.",
        sections: [{ heading: "Ide Utama", body: "Gunakan min-heap untuk memilih simpul terdekat." }],
        flashcards: [{ front: "Syarat bobot sisi?", back: "Non-negatif (>= 0)." }],
        quiz: [
          {
            question: "Struktur data optimal?",
            options: ["Stack", "Min-Heap Priority Queue"],
            answerIndex: 1,
            explanation: "Min-heap mempercepat extract-min menjadi O(log V).",
          },
        ],
      }),
    )!;
    render(<AdaptiveBlockView block={blk} />);
    await waitFor(() => {
      expect(screen.getByTestId("academic-lesson-card")).toBeInTheDocument();
    }, { timeout: 5000 });
    fireEvent.click(screen.getByRole("tab", { name: /Flashcards/i }));
    fireEvent.click(screen.getByRole("button", { name: /Syarat bobot sisi/i }));
    expect(screen.getByText("Non-negatif (>= 0).")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /Kuis/i }));
    fireEvent.click(screen.getByRole("button", { name: "Min-Heap Priority Queue" }));
    expect(screen.getByText(/extract-min menjadi O\(log V\)/i)).toBeInTheDocument();
    expect(screen.getByText(/Skor: 1\/1 benar/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Ulang Kuis/i }));
    expect(screen.queryByText(/Skor:/i)).not.toBeInTheDocument();
  });

  it("renders System Health, Project Brief, Finance, Travel, Diagnostic, and Daily Briefing", async () => {
    const onSend = vi.fn();
    const health = parseValidatedAdaptiveBlock(
      JSON.stringify({
        type: "system_health_brief",
        headline: "2 dari 2 node online",
        overallStatus: "healthy",
        lastChecked: "2026-12-21T17:35:00+07:00",
        metrics: [{ label: "Online", value: "2/2", status: "healthy" }],
        nodes: [
          { name: "VPS", role: "gateway", status: "online", latencyMs: 12 },
          { name: "Fedora", role: "host", status: "online", cpuPct: 18 },
        ],
        follow_ups: ["Jalankan Friday Doctor"],
      }),
    )!;
    render(<AdaptiveBlockView block={health} onSendPrompt={onSend} />);
    await waitFor(() => {
      expect(screen.getByTestId("system-health-card")).toBeInTheDocument();
    }, { timeout: 5000 });
    fireEvent.keyDown(screen.getByRole("button", { name: /Select node Fedora/i }), { key: "Enter" });
    fireEvent.click(screen.getByRole("button", { name: "Jalankan Friday Doctor" }));
    expect(onSend).toHaveBeenCalledWith("Jalankan Friday Doctor");
    cleanup();

    const project = parseValidatedAdaptiveBlock(
      JSON.stringify({
        type: "project_brief",
        title: "AOI Release",
        status: "Active",
        tasks: [
          { title: "Schema", status: "completed" },
          { title: "QA", status: "in_progress" },
          { title: "Deploy", status: "planned" },
        ],
      }),
    )!;
    render(<AdaptiveBlockView block={project} />);
    await waitFor(() => {
      expect(screen.getByTestId("project-brief-card")).toBeInTheDocument();
    }, { timeout: 5000 });
    cleanup();

    const diag = parseValidatedAdaptiveBlock(
      JSON.stringify({
        type: "diagnostic_report",
        title: "Caddy 502",
        symptom: "Bad gateway on /api",
        severity: "high",
        evidence: ["uvicorn not listening on 18895"],
        causes: [{ title: "Service stopped", confidence: "confirmed", basis: "systemctl status" }],
        steps: [{ title: "Restart service", risk: "low", detail: "sudo systemctl restart aoi" }],
        checklist: [{ label: "GET /api/health returns 200" }],
      }),
    )!;
    render(<AdaptiveBlockView block={diag} />);
    await waitFor(() => {
      expect(screen.getByTestId("diagnostic-report-card")).toBeInTheDocument();
    }, { timeout: 5000 });
    fireEvent.click(screen.getByRole("button", { name: /GET \/api\/health returns 200/i }));
    expect(screen.getByText(/1\/1 selesai/i)).toBeInTheDocument();
    cleanup();

    const brief = parseValidatedAdaptiveBlock(
      JSON.stringify({
        type: "daily_briefing",
        headline: "Fokus Selesaikan QA",
        agenda: [{ time: "19:00", title: "Review PR" }],
        reminders: [{ title: "Bawa jas hujan", due: "17:00" }],
      }),
    )!;
    render(<AdaptiveBlockView block={brief} />);
    await waitFor(() => {
      expect(screen.getByTestId("daily-briefing-card")).toBeInTheDocument();
    }, { timeout: 5000 });
  });

  it("hides partial aoi-block JSON during streaming for any category", () => {
    render(<MessageContent content={'Halo Bleu!\n\n```aoi-block\n{"type":"news_editorial"'} isStreaming />);
    expect(screen.getByText(/Halo Bleu!/i)).toBeInTheDocument();
    expect(screen.queryByText(/news_editorial/)).not.toBeInTheDocument();
  });

  it("hides broken hero image gracefully in NewsEditorialCard", async () => {
    const blk = parseValidatedAdaptiveBlock(
      JSON.stringify({
        type: "news_editorial",
        language: "en",
        headline: "Broken Image Test",
        heroStory: {
          title: "Remote Img Story",
          source: "TestWire",
          imageUrl: "https://example.invalid/missing.jpg",
          evidenceKind: "confirmed",
        },
        stories: [],
      }),
    )!;
    render(<AdaptiveBlockView block={blk} />);
    await waitFor(() => {
      expect(screen.getByTestId("news-editorial-card")).toBeInTheDocument();
    }, { timeout: 5000 });
    const img = screen.getByRole("img", { name: "Remote Img Story" });
    fireEvent.error(img);
    expect(screen.queryByRole("img", { name: "Remote Img Story" })).not.toBeInTheDocument();
  });

  it("renders varied NewsEditorialCard layouts for 1, 3, 5, and 10 stories with access notes and timeline interaction", async () => {
    const mkStory = (n: number, extra: Record<string, unknown> = {}) => ({
      title: `Tech Story ${n}`,
      source: `Source${n}`,
      date: `2${n} Des 2026`,
      url: `https://example.com/story-${n}`,
      summary: `Ringkasan faktual berita ${n}.`,
      whyItMatters: `Alasan penting berita ${n}.`,
      impact: `Dampak praktis berita ${n}.`,
      statusText: n % 2 === 0 ? "Masih berkembang" : "Terkonfirmasi",
      evidenceKind: n % 2 === 0 ? "analysis" : "confirmed",
      accessLevel: "snippet",
      ...extra,
    });

    // 1-story hero-only briefing (no story deck)
    const one = parseValidatedAdaptiveBlock(
      JSON.stringify({
        type: "news_editorial",
        language: "id",
        headline: "Edisi Tunggal",
        heroStory: mkStory(1),
        stories: [],
      }),
    )!;
    render(<AdaptiveBlockView block={one} />);
    await waitFor(() => expect(screen.getByTestId("news-editorial-card")).toBeInTheDocument(), { timeout: 5000 });
    expect(screen.getByRole("heading", { name: "Tech Story 1" })).toBeInTheDocument();
    expect(screen.queryByTestId("news-deck-counter")).not.toBeInTheDocument();
    cleanup();

    // 2-story asymmetric split spread (no empty carousel)
    const two = parseValidatedAdaptiveBlock(
      JSON.stringify({
        type: "news_editorial",
        language: "id",
        headline: "Edisi Dua Berita",
        heroStory: mkStory(1),
        stories: [mkStory(2)],
      }),
    )!;
    render(<AdaptiveBlockView block={two} />);
    await waitFor(() => expect(screen.getByTestId("news-editorial-card")).toBeInTheDocument(), { timeout: 5000 });
    expect(screen.getByRole("heading", { name: "Tech Story 2" })).toBeInTheDocument();
    expect(screen.queryByTestId("news-deck-counter")).not.toBeInTheDocument();
    cleanup();

    // 3-story briefing (cover + swipeable deck)
    const three = parseValidatedAdaptiveBlock(
      JSON.stringify({
        type: "news_editorial",
        language: "id",
        headline: "Edisi Tiga Berita",
        heroStory: mkStory(1),
        stories: [mkStory(2), mkStory(3)],
      }),
    )!;
    render(<AdaptiveBlockView block={three} />);
    await waitFor(() => expect(screen.getByTestId("news-editorial-card")).toBeInTheDocument(), { timeout: 5000 });
    expect(screen.getByText("3 Berita")).toBeInTheDocument();
    expect(screen.getByTestId("news-deck-counter")).toHaveTextContent("02 / 03");
    cleanup();

    // 5-story briefing (cover + swipeable deck w/ varied slide compositions + timeline + source shelf)
    const five = parseValidatedAdaptiveBlock(
      JSON.stringify({
        type: "news_editorial",
        language: "id",
        editionLabel: "NEWS / TECHNOLOGY EDITION",
        headline: "Rangkuman 5 Berita Teknologi Terpenting",
        accessNote: "Berdasarkan snippet judul & tanggal saja — bukan artikel lengkap.",
        topics: ["AI", "Chips"],
        heroStory: mkStory(1, {
          extraSources: [{ label: "Kompas Tekno", url: "https://tekno.kompas.com/a", date: "21 Des 2026" }],
        }),
        stories: [
          mkStory(2, { title: "Nasdaq rebound +4,1% pasca sell-off chip" }),
          mkStory(3),
          mkStory(4, { title: "TSMC siapkan fab US $265 miliar" }),
          mkStory(5),
        ],
        timeline: [
          { when: "14 Des 2026", title: "Sell-off chip", detail: "Tekanan saham semikonduktor." },
          { when: "17 Des 2026", title: "Rebound Nasdaq", detail: "Naik +4,1% pasca data." },
        ],
      }),
    )!;
    render(<AdaptiveBlockView block={five} />);
    await waitFor(() => expect(screen.getByTestId("news-editorial-card")).toBeInTheDocument(), { timeout: 5000 });
    expect(screen.getByRole("note")).toHaveTextContent(/snippet judul/i);
    expect(screen.getByText("5 Berita")).toBeInTheDocument();
    expect(screen.getByTestId("news-deck-counter")).toHaveTextContent("02 / 05");

    // Verify slide composition variety (e.g. data-split extracts real +4,1% stat)
    const slide2 = screen.getByTestId("news-slide-2");
    expect(slide2).toHaveAttribute("data-variant", "data-split");

    // Next button & keyboard ArrowRight/ArrowLeft advance deck counter
    const nextBtn = screen.getByRole("button", { name: "Berita berikutnya" });
    fireEvent.click(nextBtn);
    expect(screen.getByTestId("news-deck-counter")).toHaveTextContent("03 / 05");
    const deck = screen.getByLabelText("Berita pendukung");
    fireEvent.keyDown(deck, { key: "ArrowRight" });
    expect(screen.getByTestId("news-deck-counter")).toHaveTextContent("04 / 05");
    fireEvent.keyDown(deck, { key: "ArrowLeft" });
    expect(screen.getByTestId("news-deck-counter")).toHaveTextContent("03 / 05");

    // Expandable editorial analysis on a slide
    const expandBtns = screen.getAllByRole("button", { name: /Analisis & Dampak/i });
    fireEvent.click(expandBtns[0]);
    expect(screen.getByText("Dampak praktis berita 2.")).toBeInTheDocument();

    // Timeline milestone interaction
    fireEvent.click(screen.getAllByRole("button", { name: /17 Des 2026/i })[0]);
    expect(screen.getAllByText(/Naik \+4,1% pasca data/i).length).toBeGreaterThanOrEqual(1);

    // Compact horizontal source shelf expands into full article index
    fireEvent.click(screen.getByRole("button", { name: /Indeks artikel/i }));
    expect(screen.getAllByRole("link", { name: /^Open /i }).length).toBeGreaterThanOrEqual(4);
    cleanup();

    // 10-story briefing with topic filtering (6+ stories unlocks underlined topic filter)
    const ten = parseValidatedAdaptiveBlock(
      JSON.stringify({
        type: "news_editorial",
        language: "id",
        headline: "Edisi Sepuluh Berita",
        heroStory: mkStory(1, { tag: "AI" }),
        stories: Array.from({ length: 9 }, (_, i) =>
          mkStory(i + 2, { tag: i % 2 === 0 ? "Chips" : "AI" }),
        ),
      }),
    )!;
    expect(ten.type === "news_editorial" ? ten.stories.length : 0).toBe(9);
    render(<AdaptiveBlockView block={ten} />);
    await waitFor(() => expect(screen.getByTestId("news-editorial-card")).toBeInTheDocument(), { timeout: 5000 });
    expect(screen.getByText("10 Berita")).toBeInTheDocument();
    expect(screen.getByTestId("news-deck-counter")).toHaveTextContent("02 / 10");
    fireEvent.click(screen.getByRole("button", { name: "Chips" }));
    expect(screen.getByTestId("news-deck-counter")).toHaveTextContent("01 / 05");
  });

  it("deduplicates numbered news prose before a news_editorial block while preserving unrelated headings", async () => {
    const dupContent = [
      "Oke Bleu, ini cuma snippet judul + tanggal, bukan isi artikel lengkap.",
      "",
      "1. Chip Baru Rilis",
      "Sumber: [Kompas.com](https://kompas.com/chip) — 21 Des 2026",
      "Kenapa penting: Efisiensi naik.",
      "",
      "```aoi-block",
      JSON.stringify({
        type: "news_editorial",
        language: "id",
        headline: "Rangkuman Berita",
        heroStory: { title: "Chip Baru Rilis", source: "Kompas.com", url: "https://kompas.com/chip", accessLevel: "snippet" },
        stories: [],
      }),
      "```",
    ].join("\n");
    render(<MessageContent content={dupContent} />);
    await waitFor(() => expect(screen.getByTestId("news-editorial-card")).toBeInTheDocument(), { timeout: 5000 });
    expect(screen.queryByText(/Oke Bleu, ini cuma snippet/i)).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Chip Baru Rilis" })).toBeInTheDocument();
    cleanup();

    const multiToolContent = [
      "Server Batam normal dan tidak ada insiden.",
      "",
      "### Rangkuman berita",
      "1. Chip Baru Rilis",
      "",
      "```aoi-block",
      JSON.stringify({
        type: "news_editorial",
        language: "id",
        headline: "Rangkuman Berita",
        heroStory: { title: "Chip Baru Rilis", source: "Kompas.com", url: "https://kompas.com/chip" },
        stories: [],
      }),
      "```",
    ].join("\n");
    render(<MessageContent content={multiToolContent} />);
    await waitFor(() => expect(screen.getByTestId("news-editorial-card")).toBeInTheDocument(), { timeout: 5000 });
    expect(screen.getByText(/Server Batam normal/i)).toBeInTheDocument();
  });

  it("recovers and renders a truncated unclosed Voyager-style news_editorial aoi-block instead of raw code", async () => {
    const truncatedMessage = [
      "Gw udah nyisir beberapa kanal berita buat hari ini.",
      "",
      "```aoi-block",
      "{",
      '  "type": "news_editorial",',
      '  "version": 1,',
      '  "language": "id",',
      '  "headline": "OpenAI Buka Program Voyager",',
      '  "accessNote": "Semua item berasal dari snippet pencarian.",',
      '  "heroStory": {',
      '    "title": "OpenAI Luncurkan Program Voyager",',
      '    "source": "CNBC",',
      '    "date": "21 Desember 2026",',
      '    "url": "https://www.cnbc.com/2026/12/21/openai-voyager.html",',
      '    "whyItMatters": "Akses awal terbatas.",',
      '    "impact": "Tier berbayar jadi norma.",',
      '    "statusText": "Baru diumumkan hari ini.",',
      '    "evidenceKind": "confirmed",',
      '    "accessLevel": "snippet"',
      "  },",
      '  "stories": [',
      '    { "title": "Anthropic Rem Model Opus", "source": "TechCrunch", "url": "https://techcrunch.com/opus", "accessLevel": "snippet" }',
      "  ],",
      '  "timeline": [{ "when": "21 Des 2026", "title": "Voyager dirilis" }],',
      '  "sources": [{ "label": "Bloomberg", "url": "https://news.google.com/rss/articles/CBMitgFBVV95cUx',
    ].join("\n");

    render(<MessageContent content={truncatedMessage} />);
    await waitFor(() => expect(screen.getByTestId("news-editorial-card")).toBeInTheDocument(), { timeout: 5000 });
    expect(screen.getByRole("heading", { name: "OpenAI Luncurkan Program Voyager" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Anthropic Rem Model Opus" })).toBeInTheDocument();
    expect(screen.queryByText(/Copy code/i)).not.toBeInTheDocument();
  });
});
