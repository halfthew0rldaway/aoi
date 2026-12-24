import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { parseValidatedAdaptiveBlock } from "@/components/chat/AdaptiveResponseBlocks";
import type { EditorialWeatherBlock } from "@/components/chat/EditorialWeatherCard";
import { MessageContent } from "@/components/chat/MessageContent";

afterEach(() => {
  cleanup();
});

const SAMPLE_WEATHER_BLOCK: EditorialWeatherBlock = {
  type: "editorial_weather",
  version: 1,
  intent: "commute",
  language: "id",
  eyebrow: "CUACA PERJALANAN",
  headline: "Hujan masih mengintai perjalanan pulang.",
  summary:
    "Di sepanjang rute Pekayon → Waluya, risiko hujan paling tinggi diperkirakan berada di Waluya sekitar pukul 17.00 WIB (peluang 86%, cenderung ringan).",
  route_label: "Pekayon → Waluya",
  window_label: "17.00 WIB – 18.00 WIB",
  traffic_note: "Lalu lintas & estimasi waktu tempuh belum dicek langsung.",
  tone: "rain",
  lead_location_id: "waluya",
  reconciliation: {
    status: "aligned_disagree",
    confidence_level: "limited",
    label: "Sumber berbeda sinyal",
    summary:
      "Open-Meteo membaca sinyal hujan, sementara BMKG memprakirakan berawan di rentang waktu yang berdekatan.",
  },
  locations: [
    {
      id: "pekayon",
      name: "Pekayon",
      display_name: "Pekayon Jaya, Bekasi Selatan",
      role: "origin",
      condition: "Berawan sebagian",
      icon_kind: "partly_cloudy",
      tone: "cloudy",
      temp_c: 28,
      feels_like_c: 31,
      humidity_pct: 76,
      wind_kmh: 6,
      precip_mm: 0.1,
      rain_prob_pct: 35,
      peak_hour: "17.00",
      rain_risk: {
        level: "possible",
        label: "Hujan mungkin turun",
        short_label: "Mungkin hujan",
        intensity_note: "curah hujan minimal",
      },
      trend: { kind: "easing_rain", label: "Mereda", detail: "Peluang hujan turun." },
      timeline: [
        { hour: "16.00", temp_c: 28.5, rain_prob_pct: 40, precip_mm: 0.1, condition: "Berawan", icon_kind: "cloudy" },
        { hour: "17.00", temp_c: 27.5, rain_prob_pct: 35, precip_mm: 0.1, condition: "Berawan sebagian", icon_kind: "partly_cloudy", is_departure_window: true, is_highlighted: true },
        { hour: "18.00", temp_c: 26.8, rain_prob_pct: 20, precip_mm: 0, condition: "Cerah berawan", icon_kind: "partly_cloudy" },
      ],
      source_details: [
        {
          location: "Pekayon Jaya, Bekasi Selatan",
          provider: "Open-Meteo",
          ok: true,
          data_origin: "Model cuaca (bukan observasi stasiun)",
          freshness: "Segar",
          retrieved_at: "2026-12-21T16:15:00+07:00 WIB",
          cache_age: "42 detik lalu",
          validity: "2026-12-21T16:15:00+07:00 WIB",
          metrics: [{ label: "Suhu", value: "28°C" }],
        },
      ],
    },
    {
      id: "waluya",
      name: "Waluya",
      display_name: "Waluya, Cikarang Utara",
      role: "destination",
      condition: "Gerimis sedang",
      icon_kind: "rain",
      tone: "rain",
      temp_c: 26.8,
      feels_like_c: 30.2,
      humidity_pct: 84,
      wind_kmh: 7.5,
      precip_mm: 0.6,
      rain_prob_pct: 86,
      peak_hour: "17.00",
      is_highest_risk: true,
      rain_risk: {
        level: "likely",
        label: "Hujan cukup berpotensi",
        short_label: "Berpotensi hujan",
        intensity_note: "cenderung ringan (0,6 mm/jam)",
      },
      trend: { kind: "easing_rain", label: "Mereda", detail: "Peluang hujan menurun." },
      timeline: [
        { hour: "16.00", temp_c: 27.1, rain_prob_pct: 80, precip_mm: 0.5, condition: "Gerimis ringan", icon_kind: "rain" },
        { hour: "17.00", temp_c: 26.4, rain_prob_pct: 86, precip_mm: 0.6, condition: "Gerimis sedang", icon_kind: "rain", is_departure_window: true, is_highlighted: true },
        { hour: "18.00", temp_c: 25.8, rain_prob_pct: 62, precip_mm: 0.3, condition: "Hujan ringan", icon_kind: "rain" },
        { hour: "19.00", temp_c: 25.4, rain_prob_pct: 28, precip_mm: 0, condition: "Berawan sebagian", icon_kind: "partly_cloudy" },
      ],
      reconciliation: {
        status: "aligned_disagree",
        confidence_level: "limited",
        label: "Sumber berbeda sinyal",
        summary: "Open-Meteo membaca sinyal hujan, sementara BMKG memprakirakan berawan di jam yang berdekatan.",
      },
      source_details: [
        {
          location: "Waluya, Cikarang Utara",
          provider: "Open-Meteo",
          ok: true,
          data_origin: "Model cuaca (bukan observasi stasiun)",
          freshness: "Segar",
          retrieved_at: "2026-12-21T16:15:00+07:00 WIB",
          cache_age: "42 detik lalu",
          validity: "2026-12-21T16:15:00+07:00 WIB",
          metrics: [{ label: "Curah hujan", value: "0,6 mm (15 menit terakhir)" }],
        },
        {
          location: "Waluya, Cikarang Utara",
          provider: "BMKG",
          ok: true,
          data_origin: "Prakiraan resmi BMKG",
          freshness: "Segar",
          retrieved_at: "2026-12-21T16:12:00+07:00 WIB",
          cache_age: "3 menit lalu",
          validity: "2026-12-21T17:00:00+07:00 WIB",
          metrics: [{ label: "Kondisi resmi", value: "Berawan" }],
        },
      ],
    },
  ],
  recommendations: [
    {
      id: "rain-gear",
      icon: "umbrella",
      priority: "high",
      title: "Siapkan jas hujan & pelindung tas",
      detail: "Peluang hujan tertinggi di Waluya sekitar pukul 17.00.",
      action_prompt: "Kalau berangkat 1 jam lebih malam gimana?",
    },
    {
      id: "traffic-note",
      icon: "route",
      priority: "low",
      title: "Kondisi lalu lintas belum dicek",
      detail: "Laporan ini hanya mencakup cuaca koridor.",
    },
  ],
  follow_ups: ["Kalau berangkat jam 6?", "Cek Pekayon aja"],
};

describe("EditorialWeatherCard", () => {
  it("parses editorial_weather via AdaptiveResponseBlocks validator", () => {
    const parsed = parseValidatedAdaptiveBlock(JSON.stringify(SAMPLE_WEATHER_BLOCK));
    expect(parsed).not.toBeNull();
    expect(parsed?.type).toBe("editorial_weather");
  });

  it("renders editorial hierarchy, switches locations, expands source details, and triggers follow-ups", () => {
    const onSendPrompt = vi.fn();
    const markdown = [
      "**Hujan masih mengintai perjalanan pulang.**",
      "",
      "Ringkasan singkat.",
      "",
      "```aoi-block",
      JSON.stringify(SAMPLE_WEATHER_BLOCK),
      "```",
    ].join("\n");

    render(<MessageContent content={markdown} onSendPrompt={onSendPrompt} />);

    // Headline appears once inside editorial card (no duplicated raw prose right above)
    expect(screen.getAllByText("Hujan masih mengintai perjalanan pulang.")).toHaveLength(1);
    expect(screen.getByText("Pekayon → Waluya")).toBeInTheDocument();
    expect(screen.getByText("Tertinggi")).toBeInTheDocument();

    // Source details are collapsed initially (no technical dump crowding main report)
    expect(screen.queryByText("Model cuaca (bukan observasi stasiun)")).not.toBeInTheDocument();

    // Switch location card from Waluya to Pekayon
    const comparison = screen.getByRole("region", { name: "Perbandingan lokasi" });
    const pekayonBtn = within(comparison).getByRole("button", { name: /Pekayon/i });
    fireEvent.click(pekayonBtn);
    expect(pekayonBtn).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("Prakiraan Per Jam · Pekayon")).toBeInTheDocument();

    // Expand source & confidence details
    fireEvent.click(screen.getByRole("button", { name: /Sumber berbeda sinyal/i }));
    expect(screen.getByText("BMKG")).toBeInTheDocument();
    expect(screen.getByText("Prakiraan resmi BMKG")).toBeInTheDocument();

    // Follow-up chip triggers chat callback
    fireEvent.click(screen.getByRole("button", { name: "Kalau berangkat jam 6?" }));
    expect(onSendPrompt).toHaveBeenCalledWith("Kalau berangkat jam 6?");
  });

  it("hides partial aoi-block JSON fences while streaming", () => {
    const partial = "Di Pekayon sedang cerah.\n\n```aoi-block\n{\"type\":\"editorial_weather\"";
    render(<MessageContent content={partial} isStreaming />);
    expect(screen.getByText(/Di Pekayon sedang cerah/i)).toBeInTheDocument();
    expect(screen.queryByText(/editorial_weather/)).not.toBeInTheDocument();
  });

  it("renders EditorialWeatherCard instead of raw code block for live single-line JSON after Ringkasan cuaca", () => {
    const singleLine = JSON.stringify(SAMPLE_WEATHER_BLOCK);
    const liveMsg = [
      "**Hujan masih mengintai perjalanan pulang.**",
      "",
      "### Ringkasan cuaca",
      "**Hujan masih mengintai perjalanan pulang.**",
      "",
      "```aoi-block",
      singleLine,
      "```",
    ].join("\n");
    render(<MessageContent content={liveMsg} />);
    expect(screen.getByTestId("editorial-weather-card")).toBeInTheDocument();
    expect(screen.queryByText(/Copy code/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Ringkasan cuaca/i)).not.toBeInTheDocument();
  });

  it("renders unavailable/provider_error weather truthfully without false Stabil status", () => {
    const unavailableBlock: EditorialWeatherBlock = {
      type: "editorial_weather",
      version: 1,
      intent: "current",
      result_state: "provider_error",
      language: "id",
      eyebrow: "DATA CUACA TIDAK TERSEDIA",
      headline: "Data cuaca untuk Cikarang Utara belum tersedia.",
      summary: "Penyedia cuaca sedang mengalami gangguan jaringan.",
      tone: "risk",
      lead_location_id: "waluya",
      diagnostics: {
        failure_stage: "network_request",
        error_code: "timeout",
        safe_explanation: "Lokasi Waluya, Cikarang Utara, Kabupaten Bekasi berhasil dikenali, tetapi penyedia cuaca tidak merespons.",
      },
      locations: [
        {
          id: "waluya",
          name: "Waluya",
          display_name: "Waluya, Cikarang Utara, Kabupaten Bekasi",
          condition: "Data belum tersedia",
          temp_c: null,
          timeline: [],
          trend: { kind: "unavailable", label: "", detail: "" },
          ok: false,
          error: "Provider timeout",
        },
      ],
      recommendations: [],
      follow_ups: ["Coba cek ulang cuaca"],
    };

    render(<MessageContent content={"```aoi-block\n" + JSON.stringify(unavailableBlock) + "\n```"} />);
    expect(screen.getByTestId("weather-unavailable-banner")).toBeInTheDocument();
    expect(screen.queryByText(/^Stabil$/i)).not.toBeInTheDocument();
    expect(screen.getByText(/network request/i)).toBeInTheDocument();
    expect(screen.getByText("Waluya, Cikarang Utara, Kabupaten Bekasi")).toBeInTheDocument();
  });

  it("shows explicit stale and broader-area approximation badges when applicable", () => {
    const staleBroaderBlock: EditorialWeatherBlock = {
      ...SAMPLE_WEATHER_BLOCK,
      result_state: "stale",
      coverage_note: "Menggunakan cakupan Kecamatan Cikarang Utara sebagai perkiraan area lebih luas.",
      locations: [
        {
          ...SAMPLE_WEATHER_BLOCK.locations[0],
          precision: "broader_area_fallback",
          broader_fallback: true,
        },
      ],
    };

    render(<MessageContent content={"```aoi-block\n" + JSON.stringify(staleBroaderBlock) + "\n```"} />);
    expect(screen.getByTestId("weather-stale-badge")).toBeInTheDocument();
    expect(screen.getByTestId("weather-broader-area-badge")).toBeInTheDocument();
    expect(screen.getByTestId("weather-coverage-banner")).toBeInTheDocument();
  });
});
