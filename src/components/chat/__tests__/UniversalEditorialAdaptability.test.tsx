import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { parseValidatedAdaptiveBlock } from "@/components/chat/AdaptiveResponseBlocks";
import { EditorialWeatherCard } from "@/components/chat/EditorialWeatherCard";
import { DiagnosticReportCard } from "@/components/chat/editorial/renderers/DiagnosticReportCard";
import { FinanceBriefCard } from "@/components/chat/editorial/renderers/FinanceBriefCard";
import { NewsEditorialCard } from "@/components/chat/editorial/renderers/NewsEditorialCard";
import { ProjectBriefCard } from "@/components/chat/editorial/renderers/ProjectBriefCard";
import { SystemHealthCard } from "@/components/chat/editorial/renderers/SystemHealthCard";
import { TechComparisonCard } from "@/components/chat/editorial/renderers/TechComparisonCard";
import { TravelItineraryCard } from "@/components/chat/editorial/renderers/TravelItineraryCard";

afterEach(() => {
  cleanup();
});

describe("Universal Adaptability & Variable Data-Shape Suite", () => {
  it("renders single-location weather with zero route cards and omits missing metrics", () => {
    render(
      <EditorialWeatherCard
        block={{
          type: "editorial_weather",
          language: "id",
          headline: "Cuaca di Waluya cukup bersahabat.",
          locations: [
            {
              id: "waluya",
              name: "Waluya",
              display_name: "Waluya, Cikarang Utara",
              role: "point",
              condition: "Berawan",
              temp_c: 28,
              humidity_pct: null,
              wind_kmh: null,
              rain_prob_pct: null,
              timeline: [],
            },
          ],
          recommendations: [],
        }}
      />,
    );
    expect(screen.getByText("Waluya")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: /Perbandingan lokasi/i })).not.toBeInTheDocument();
    expect(screen.queryByText(/Kelembapan/i)).not.toBeInTheDocument();
  });

  it("renders 10-stop route without silently truncating stops and supports imperial units", () => {
    const stops = Array.from({ length: 10 }, (_, idx) => ({
      id: `stop-${idx + 1}`,
      name: `Stop ${idx + 1}`,
      display_name: `Stop ${idx + 1}`,
      condition: "Clear",
      temp_c: 20 + idx,
      wind_kmh: 16,
      rain_prob_pct: 10,
      timeline: [],
    }));
    const raw = JSON.stringify({
      type: "editorial_weather",
      language: "en",
      unit_system: "imperial",
      temp_unit: "°F",
      wind_unit: "mph",
      headline: "Clear skies across 10 stops.",
      locations: stops,
      recommendations: [],
    });
    const parsed = parseValidatedAdaptiveBlock(raw);
    expect(parsed?.type).toBe("editorial_weather");
    if (parsed?.type === "editorial_weather") {
      expect(parsed.locations).toHaveLength(10);
      render(<EditorialWeatherCard block={parsed} />);
      expect(screen.getByText("Stop 10")).toBeInTheDocument();
      expect(screen.getByText("68°")).toBeInTheDocument();
      expect(screen.getByText("9.9 mph")).toBeInTheDocument();
    }
  });

  it("validates and renders 1-product TechComparison spotlight without comparison table", () => {
    const parsed = parseValidatedAdaptiveBlock(
      JSON.stringify({
        type: "tech_comparison",
        language: "en",
        title: "RTX 4070 Review",
        products: [{ name: "RTX 4070", price: "$549", pros: ["Efficient"] }],
        specRows: [{ label: "VRAM", values: ["12 GB"] }],
      }),
    );
    expect(parsed?.type).toBe("tech_comparison");
    if (parsed?.type === "tech_comparison") {
      render(<TechComparisonCard block={parsed} />);
      expect(screen.getByText("PRODUCT SPOTLIGHT")).toBeInTheDocument();
      expect(screen.queryByText(/Picks/i)).not.toBeInTheDocument();
      expect(screen.queryByRole("tab", { name: /Specs/i })).not.toBeInTheDocument();
    }
  });

  it("validates and renders ProjectBrief without tasks (milestones/summary only)", () => {
    const parsed = parseValidatedAdaptiveBlock(
      JSON.stringify({
        type: "project_brief",
        language: "en",
        title: "AOI v4 Kickoff",
        status: "Scoping",
        summary: "Initial scope agreed.",
        milestones: [{ title: "Design doc", status: "done" }],
      }),
    );
    expect(parsed?.type).toBe("project_brief");
    if (parsed?.type === "project_brief") {
      render(<ProjectBriefCard block={parsed} />);
      expect(screen.getByText("Initial scope agreed.")).toBeInTheDocument();
      expect(screen.queryByText("0%")).not.toBeInTheDocument();
      expect(screen.queryByText("Completed")).not.toBeInTheDocument();
    }
  });

  it("validates and renders FinanceBrief with bills only and non-IDR currency", () => {
    const parsed = parseValidatedAdaptiveBlock(
      JSON.stringify({
        type: "finance_brief",
        language: "en",
        title: "Cloud Bills",
        currency: "$",
        dataOrigin: "user_provided",
        bills: [{ name: "VPS", amount: 12.5, status: "due" }],
      }),
    );
    expect(parsed?.type).toBe("finance_brief");
    if (parsed?.type === "finance_brief") {
      render(<FinanceBriefCard block={parsed} />);
      expect(screen.getAllByText("$12.5").length).toBeGreaterThanOrEqual(1);
    }
  });

  it("handles 8 nodes in SystemHealthCard with overflow indicator", () => {
    const nodes = Array.from({ length: 8 }, (_, i) => ({
      name: `node-${i + 1}`,
      status: "online" as const,
    }));
    render(
      <SystemHealthCard
        block={{
          type: "system_health_brief",
          language: "en",
          headline: "All nodes healthy",
          overallStatus: "healthy",
          lastChecked: "Now",
          metrics: [],
          nodes,
        }}
      />,
    );
    expect(screen.getByText("+2 more in ledger")).toBeInTheDocument();
  });

  it("labels single-source news honestly and supports causes-free diagnostics / days-free travel", () => {
    render(
      <NewsEditorialCard
        block={{
          type: "news_editorial",
          language: "en",
          headline: "Single Source Story",
          heroStory: { title: "Update", source: "Reuters" },
          stories: [],
          sources: [{ label: "Reuters" }],
        }}
      />,
    );
    expect(screen.getByText(/Single verified source/i)).toBeInTheDocument();

    const diag = parseValidatedAdaptiveBlock(
      JSON.stringify({
        type: "diagnostic_report",
        language: "en",
        title: "Slow Boot",
        symptom: "Takes 45s",
        severity: "low",
        evidence: ["systemd-analyze shows network-wait 22s"],
      }),
    );
    expect(diag?.type).toBe("diagnostic_report");
    if (diag?.type === "diagnostic_report") {
      render(<DiagnosticReportCard block={diag} />);
      expect(screen.getByText("preliminary")).toBeInTheDocument();
    }

    const trip = parseValidatedAdaptiveBlock(
      JSON.stringify({
        type: "travel_itinerary",
        language: "en",
        title: "Transit Overview",
        destination: "Osaka",
        routeStops: [{ name: "KIX" }, { name: "Namba" }],
      }),
    );
    expect(trip?.type).toBe("travel_itinerary");
    if (trip?.type === "travel_itinerary") {
      render(<TravelItineraryCard block={trip} />);
      expect(screen.getByText("Namba")).toBeInTheDocument();
    }

    fireEvent.click(document.body);
  });
});
