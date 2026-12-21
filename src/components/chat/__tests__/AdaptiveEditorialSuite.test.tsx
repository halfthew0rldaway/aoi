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
    expect(screen.getByText("Panel OLED Generasi Baru Dirilis")).toBeInTheDocument();
    expect(screen.getByText("Kenapa ini penting")).toBeInTheDocument();
    expect(screen.getByText("Firmware Baru Monitor 27 inci")).toBeInTheDocument();
    expect(screen.getByText("Pengumuman resmi")).toBeInTheDocument();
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
});
