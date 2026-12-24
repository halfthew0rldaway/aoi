import * as React from "react";
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import {
  AlertTriangle,
  ArrowDownRight,
  ArrowRight,
  ArrowUpRight,
  ChevronDown,
  ChevronUp,
  Clock,
  CloudLightning,
  Droplets,
  Info,
  MapPin,
  RefreshCw,
  Route,
  ShieldCheck,
  Sparkles,
  Sun,
  Thermometer,
  Umbrella,
  Wind,
} from "lucide-react";

import { cn } from "@/lib/utils";

export type WeatherTone = "sunny" | "cloudy" | "rain" | "storm" | "risk" | "neutral";
export type WeatherIconKind =
  | "sunny"
  | "partly_cloudy"
  | "cloudy"
  | "fog"
  | "rain_chance"
  | "rain"
  | "heavy_rain"
  | "storm";

export interface EditorialWeatherTimelinePoint {
  hour: string;
  valid_at?: string;
  temp_c?: number | null;
  rain_prob_pct?: number | null;
  precip_mm?: number | null;
  condition?: string;
  icon_kind?: WeatherIconKind;
  is_departure_window?: boolean;
  is_highlighted?: boolean;
}

export interface EditorialWeatherSourceMetric {
  label: string;
  value: string;
}

export interface EditorialWeatherSourceDetail {
  location: string;
  provider: string;
  ok: boolean;
  data_origin: string;
  freshness: string;
  retrieved_at: string;
  cache_age: string;
  validity: string;
  note?: string;
  metrics: EditorialWeatherSourceMetric[];
}

export interface EditorialWeatherReconciliation {
  status: string;
  confidence_level: "strong" | "moderate" | "limited" | "unavailable";
  label: string;
  summary: string;
}

export interface EditorialWeatherLocationCard {
  id: string;
  name: string;
  display_name: string;
  precision?: string;
  broader_fallback?: boolean;
  resolution_source?: string | null;
  resolution_explanation?: string | null;
  role?: "origin" | "corridor" | "destination" | "point";
  timezone?: string;
  timezone_label?: string;
  country_code?: string;
  condition: string;
  bmkg_condition?: string | null;
  icon_kind?: WeatherIconKind;
  tone?: WeatherTone;
  temp_c?: number | null;
  feels_like_c?: number | null;
  humidity_pct?: number | null;
  wind_kmh?: number | null;
  visibility_m?: number | null;
  precip_mm?: number | null;
  rain_prob_pct?: number | null;
  peak_hour?: string | null;
  rain_risk?: {
    level: string;
    label: string;
    short_label: string;
    detail?: string;
    intensity_note?: string;
  };
  trend?: {
    kind: string;
    label: string;
    detail?: string;
  };
  timeline: EditorialWeatherTimelinePoint[];
  is_highest_risk?: boolean;
  reconciliation?: EditorialWeatherReconciliation;
  source_details?: EditorialWeatherSourceDetail[];
  ok?: boolean;
  error?: string | null;
  candidates?: Array<{ label: string; note?: string }>;
}

export interface EditorialWeatherDiagnostics {
  failure_stage?: string | null;
  error_code?: string | null;
  provider?: string | null;
  canonical_location?: string | null;
  original_location?: string | null;
  retryable?: boolean;
  fallback_attempts?: string[];
  safe_explanation?: string | null;
}

export type WeatherResultState =
  | "available"
  | "partial"
  | "stale"
  | "unavailable"
  | "ambiguous_location"
  | "provider_error"
  | "invalid_response";

export interface EditorialWeatherRecommendation {
  id: string;
  icon?: string;
  priority?: "high" | "medium" | "low";
  title: string;
  detail: string;
  action_prompt?: string;
}

export interface EditorialWeatherWarnings {
  ok: boolean;
  status: string;
  scope: string;
  freshness?: string;
  retrieved_at_display?: string | null;
  items: Array<{
    event: string;
    severity?: string;
    areas?: string;
    timing?: string;
  }>;
  incomplete_note?: string | null;
}

export interface EditorialWeatherBlock {
  type: "editorial_weather";
  version?: number;
  intent?: string;
  result_state?: WeatherResultState;
  language?: "id" | "en";
  unit_system?: "metric" | "imperial";
  temp_unit?: "°C" | "°F";
  wind_unit?: "km/h" | "mph";
  timezone_label?: string;
  eyebrow?: string;
  headline: string;
  summary?: string;
  route_label?: string | null;
  window_label?: string | null;
  traffic_note?: string | null;
  coverage_note?: string | null;
  diagnostics?: EditorialWeatherDiagnostics | null;
  tone?: WeatherTone;
  lead_location_id?: string | null;
  reconciliation?: EditorialWeatherReconciliation | null;
  locations: EditorialWeatherLocationCard[];
  recommendations: EditorialWeatherRecommendation[];
  warnings?: EditorialWeatherWarnings | null;
  follow_ups?: string[];
}

const TONE_THEME: Record<
  WeatherTone,
  {
    accent: string;
    fieldBg: string;
    fieldText: string;
    bar: string;
    chipBg: string;
    chipText: string;
  }
> = {
  sunny: {
    accent: "#FFD400",
    fieldBg: "#FFD400",
    fieldText: "#171717",
    bar: "#E5A800",
    chipBg: "color-mix(in srgb, #FFD400 22%, transparent)",
    chipText: "var(--text-primary)",
  },
  cloudy: {
    accent: "#6B86AD",
    fieldBg: "#DDE5F0",
    fieldText: "#171717",
    bar: "#6B86AD",
    chipBg: "color-mix(in srgb, #6B86AD 20%, transparent)",
    chipText: "var(--text-primary)",
  },
  rain: {
    accent: "#315BEA",
    fieldBg: "#315BEA",
    fieldText: "#FFFDF7",
    bar: "#315BEA",
    chipBg: "color-mix(in srgb, #315BEA 18%, transparent)",
    chipText: "var(--text-primary)",
  },
  storm: {
    accent: "#7A5CE0",
    fieldBg: "#3B285F",
    fieldText: "#FFF7E8",
    bar: "#8E72EE",
    chipBg: "color-mix(in srgb, #8E72EE 22%, transparent)",
    chipText: "var(--text-primary)",
  },
  risk: {
    accent: "#F04432",
    fieldBg: "#F04432",
    fieldText: "#FFFDF7",
    bar: "#F04432",
    chipBg: "color-mix(in srgb, #F04432 18%, transparent)",
    chipText: "var(--text-primary)",
  },
  neutral: {
    accent: "#16A995",
    fieldBg: "#16A995",
    fieldText: "#FFFDF7",
    bar: "#16A995",
    chipBg: "color-mix(in srgb, #16A995 18%, transparent)",
    chipText: "var(--text-primary)",
  },
};

function MemphisWeatherGlyph({
  kind = "partly_cloudy",
  size = 64,
  onLightPlaque = false,
}: {
  kind?: WeatherIconKind;
  size?: number;
  onLightPlaque?: boolean;
}) {
  const s = size;
  const ink = onLightPlaque ? "#171717" : "var(--memphis-ink-border)";
  const dropDark = onLightPlaque ? "#171717" : "#7FA0FF";
  switch (kind) {
    case "sunny":
      return (
        <svg width={s} height={s} viewBox="0 0 64 64" fill="none" aria-hidden="true">
          <circle cx="32" cy="32" r="14" fill="#FFD400" stroke={ink} strokeWidth="2.5" />
          <path
            d="M32 7V13M32 51V57M7 32H13M51 32H57M14.3 14.3L18.6 18.6M45.4 45.4L49.7 49.7M49.7 14.3L45.4 18.6M18.6 45.4L14.3 49.7"
            stroke={ink}
            strokeWidth="2.5"
            strokeLinecap="round"
          />
          <circle cx="48" cy="18" r="3" fill="#F04432" />
        </svg>
      );
    case "storm":
      return (
        <svg width={s} height={s} viewBox="0 0 64 64" fill="none" aria-hidden="true">
          <path
            d="M19 38H45C50.5 38 55 33.8 55 28.5C55 23.6 51.3 19.6 46.5 19.1C44.9 13.3 39.6 9 33.2 9C25.9 9 19.9 14.6 19.3 21.8C14.1 22.2 10 26.5 10 31.8C10 35.2 14 38 19 38Z"
            fill="#B59AE8"
            stroke={ink}
            strokeWidth="2.5"
            strokeLinejoin="round"
          />
          <path
            d="M35 33L25 46H33L29 57L42 42H33.5L35 33Z"
            fill="#FFD400"
            stroke={ink}
            strokeWidth="2"
            strokeLinejoin="round"
          />
        </svg>
      );
    case "heavy_rain":
      return (
        <svg width={s} height={s} viewBox="0 0 64 64" fill="none" aria-hidden="true">
          <path
            d="M18 37H46C51.2 37 55.5 32.9 55.5 27.8C55.5 23.1 51.9 19.2 47.3 18.7C45.7 13 40.5 8.8 34.2 8.8C27 8.8 21.1 14.3 20.5 21.4C15.4 21.8 11.4 26 11.4 31.1C11.4 34.4 14.4 37 18 37Z"
            fill="#FFF7E8"
            stroke={ink}
            strokeWidth="2.5"
            strokeLinejoin="round"
          />
          <path d="M21 43L17 55" stroke="#5475F0" strokeWidth="3.2" strokeLinecap="round" />
          <path d="M31 43L27 55" stroke={dropDark} strokeWidth="3.2" strokeLinecap="round" />
          <path d="M41 43L37 55" stroke="#F04432" strokeWidth="3.2" strokeLinecap="round" />
          <circle cx="50" cy="48" r="2.5" fill="#FFD400" />
        </svg>
      );
    case "rain":
    case "rain_chance":
      return (
        <svg width={s} height={s} viewBox="0 0 64 64" fill="none" aria-hidden="true">
          <circle cx="44" cy="19" r="9" fill="#FFD400" stroke={ink} strokeWidth="2.2" />
          <path
            d="M17 39H44C49 39 53 35.1 53 30.3C53 25.8 49.5 22.1 45 21.6C43.5 16.3 38.6 12.4 32.7 12.4C25.8 12.4 20.2 17.7 19.6 24.4C14.7 24.8 10.9 28.8 10.9 33.6C10.9 36.6 13.7 39 17 39Z"
            fill="#FFFDF7"
            stroke={ink}
            strokeWidth="2.5"
            strokeLinejoin="round"
          />
          <path d="M23 45L20 53" stroke={dropDark} strokeWidth="3.2" strokeLinecap="round" />
          <path d="M33 45L30 55" stroke="#25B8A3" strokeWidth="3.2" strokeLinecap="round" />
          <path d="M43 45L40 52" stroke={dropDark} strokeWidth="3.2" strokeLinecap="round" />
        </svg>
      );
    case "cloudy":
      return (
        <svg width={s} height={s} viewBox="0 0 64 64" fill="none" aria-hidden="true">
          <path
            d="M22 33H49C53.4 33 57 29.6 57 25.3C57 21.4 54 18.2 50.1 17.8C48.8 13.2 44.6 9.8 39.5 9.8C33.6 9.8 28.8 14.3 28.3 20.1C24.1 20.4 20.8 23.9 20.8 28.1C20.8 30.8 21.2 33 22 33Z"
            fill="#B59AE8"
            stroke={ink}
            strokeWidth="2.2"
          />
          <path
            d="M15 47H43C48 47 52 43.2 52 38.4C52 34 48.6 30.4 44.2 30C42.8 24.8 38.1 21 32.4 21C25.7 21 20.2 26.2 19.7 32.8C14.8 33.1 11 37.1 11 41.9C11 44.7 12.8 47 15 47Z"
            fill="#FFFDF7"
            stroke={ink}
            strokeWidth="2.5"
          />
        </svg>
      );
    case "fog":
      return (
        <svg width={s} height={s} viewBox="0 0 64 64" fill="none" aria-hidden="true">
          <circle cx="32" cy="24" r="10" fill="#FFD400" stroke={ink} strokeWidth="2.2" />
          <path d="M12 37H52" stroke={ink} strokeWidth="3.5" strokeLinecap="round" />
          <path d="M18 45H46" stroke="#25B8A3" strokeWidth="3.5" strokeLinecap="round" />
          <path d="M14 53H48" stroke={ink} strokeWidth="3" strokeLinecap="round" />
        </svg>
      );
    default:
      return (
        <svg width={s} height={s} viewBox="0 0 64 64" fill="none" aria-hidden="true">
          <circle cx="43" cy="21" r="10.5" fill="#FFD400" stroke={ink} strokeWidth="2.3" />
          <path
            d="M16 45H44C49.2 45 53.5 41 53.5 36C53.5 31.3 49.9 27.5 45.3 27C43.7 21.5 38.6 17.5 32.5 17.5C25.3 17.5 19.4 23 18.8 30C13.8 30.4 9.8 34.5 9.8 39.6C9.8 42.6 12.6 45 16 45Z"
            fill="#FFFDF7"
            stroke={ink}
            strokeWidth="2.5"
            strokeLinejoin="round"
          />
          <circle cx="14" cy="18" r="3" fill="#F04432" />
        </svg>
      );
  }
}

function RecommendationIcon({ name }: { name?: string }) {
  const cls = "size-4 shrink-0";
  switch (name) {
    case "umbrella":
      return <Umbrella className={cls} strokeWidth={2} />;
    case "storm":
      return <CloudLightning className={cls} strokeWidth={2} />;
    case "clock":
      return <Clock className={cls} strokeWidth={2} />;
    case "humidity":
      return <Droplets className={cls} strokeWidth={2} />;
    case "refresh":
      return <RefreshCw className={cls} strokeWidth={2} />;
    case "route":
      return <Route className={cls} strokeWidth={2} />;
    case "sun":
      return <Sun className={cls} strokeWidth={2} />;
    case "alert":
      return <AlertTriangle className={cls} strokeWidth={2} />;
    default:
      return <Info className={cls} strokeWidth={2} />;
  }
}

function TrendIcon({ kind }: { kind?: string }) {
  if (kind === "rising_rain" || kind === "persisting") {
    return <ArrowUpRight className="size-3.5 text-[#F04432]" strokeWidth={2.2} />;
  }
  if (kind === "easing_rain" || kind === "temp_drop") {
    return <ArrowDownRight className="size-3.5 text-[#16A995]" strokeWidth={2.2} />;
  }
  return <ArrowRight className="size-3.5 text-[var(--text-muted)]" strokeWidth={2} />;
}

function formatTemp(
  value?: number | null,
  suffix = "°C",
  unitSystem: "metric" | "imperial" = "metric",
): string {
  if (value == null || Number.isNaN(value)) return "—";
  const converted = unitSystem === "imperial" ? (value * 9) / 5 + 32 : value;
  return `${Math.round(converted)}${suffix}`;
}

function formatWind(
  value?: number | null,
  unitSystem: "metric" | "imperial" = "metric",
): string {
  if (value == null || Number.isNaN(value)) return "—";
  if (unitSystem === "imperial") {
    return `${(value * 0.621371).toFixed(1).replace(/\.0$/, "")} mph`;
  }
  return `${value} km/h`;
}

function formatMm(value?: number | null, lang: "id" | "en" = "id"): string {
  if (value == null || Number.isNaN(value)) return "";
  const raw = value >= 1 ? value.toFixed(1).replace(/\.0$/, "") : value.toFixed(1);
  return `${lang === "id" ? raw.replace(".", ",") : raw} mm`;
}

function roleLabel(role?: string, lang: "id" | "en" = "id"): string | null {
  if (role === "origin") return lang === "id" ? "Asal" : "Origin";
  if (role === "corridor") return lang === "id" ? "Jalur" : "Corridor";
  if (role === "destination") return lang === "id" ? "Tujuan" : "Destination";
  return null;
}

export function EditorialWeatherCard({
  block,
  onSendPrompt,
}: {
  block: EditorialWeatherBlock;
  onSendPrompt?: (prompt: string) => void;
}) {
  const prefersReduced = useReducedMotion();
  const lang = block.language === "en" ? "en" : "id";
  const unitSystem: "metric" | "imperial" =
    block.unit_system === "imperial" || block.temp_unit === "°F" ? "imperial" : "metric";
  const tempUnit = block.temp_unit || (unitSystem === "imperial" ? "°F" : "°C");
  const locations = block.locations ?? [];
  const defaultLocId =
    block.lead_location_id && locations.some((l) => l.id === block.lead_location_id)
      ? block.lead_location_id
      : locations[0]?.id ?? "";

  const [selectedLocId, setSelectedLocId] = React.useState<string>(defaultLocId);
  const [hoveredHourIdx, setHoveredHourIdx] = React.useState<number | null>(null);
  const [detailsOpen, setDetailsOpen] = React.useState(false);

  React.useEffect(() => {
    if (defaultLocId && !locations.some((l) => l.id === selectedLocId)) {
      setSelectedLocId(defaultLocId);
    }
  }, [defaultLocId, locations, selectedLocId]);

  const activeLoc =
    locations.find((l) => l.id === selectedLocId) ?? locations[0] ?? null;
  const resultState: WeatherResultState =
    block.result_state ??
    (activeLoc && activeLoc.ok === false
      ? "unavailable"
      : "available");
  const isUnavailable =
    resultState === "unavailable" ||
    resultState === "provider_error" ||
    resultState === "invalid_response" ||
    resultState === "ambiguous_location" ||
    (activeLoc != null &&
      activeLoc.ok === false &&
      activeLoc.temp_c == null &&
      (activeLoc.timeline?.length ?? 0) === 0);
  const isStale = resultState === "stale";
  const isBroaderArea = Boolean(activeLoc?.broader_fallback || activeLoc?.precision === "broader_area_fallback");
  const heroTone: WeatherTone = isUnavailable ? "risk" : (activeLoc?.tone ?? block.tone ?? "neutral");
  const theme = TONE_THEME[heroTone] ?? TONE_THEME.neutral;
  const reconciliation = activeLoc?.reconciliation ?? block.reconciliation ?? null;

  const timeline = activeLoc?.timeline ?? [];
  const activeHour =
    hoveredHourIdx != null && timeline[hoveredHourIdx]
      ? timeline[hoveredHourIdx]
      : timeline.find((t) => t.is_highlighted) ?? timeline[0] ?? null;

  const allSourceDetails = React.useMemo(() => {
    const out: EditorialWeatherSourceDetail[] = [];
    for (const loc of locations) {
      for (const row of loc.source_details ?? []) {
        out.push(row);
      }
    }
    return out;
  }, [locations]);

  const hasMultiLocations = locations.length > 1;
  const confStyle =
    reconciliation?.confidence_level === "strong"
      ? "border-[#16A995]/70 bg-[#16A995]/14 text-[var(--text-primary)]"
      : reconciliation?.confidence_level === "limited"
        ? "border-[#F04432]/70 bg-[#F04432]/14 text-[var(--text-primary)]"
        : reconciliation?.confidence_level === "unavailable"
          ? "border-[#F04432]/60 bg-[#F04432]/10 text-[var(--text-secondary)]"
          : "border-[var(--border-default)] bg-[var(--surface-2)] text-[var(--text-secondary)]";

  return (
    <motion.article
      aria-label={block.headline}
      data-testid="editorial-weather-card"
      initial={prefersReduced ? false : { opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.24, ease: [0.22, 1, 0.36, 1] }}
      className="my-2.5 w-full overflow-hidden rounded-2xl border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] shadow-[4px_4px_0_var(--memphis-shadow)]"
    >
      {/* Top Milan 1981 hairline segmented color strip */}
      <div className="flex h-1.5 w-full" aria-hidden="true">
        <div className="flex-1 bg-[#FFD400]" />
        <div className="flex-1 bg-[#F04432]" />
        <div className="flex-1 bg-[#315BEA]" />
        <div className="flex-1 bg-[#16A995]" />
      </div>

      {/* A. Asymmetric Editorial Header */}
      <div className="grid grid-cols-1 border-b-2 border-[var(--memphis-ink-border)] sm:grid-cols-12">
        <div className="flex flex-col justify-between gap-3 bg-[var(--surface-1)] p-4 sm:col-span-8 sm:p-5 xl:col-span-9 xl:p-6">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <span
                className="inline-flex items-center gap-1.5 rounded-md border border-[var(--memphis-ink-border)] px-2 py-0.5 font-display text-[10px] font-bold uppercase tracking-[0.1em]"
                style={{ backgroundColor: theme.chipBg, color: theme.chipText }}
              >
                <Sparkles className="size-3" strokeWidth={2.2} />
                <span>{block.eyebrow || (lang === "id" ? "BRIEFING CUACA" : "WEATHER BRIEFING")}</span>
              </span>
              {block.route_label && (
                <span className="inline-flex items-center gap-1 rounded-md border border-[var(--border-default)] bg-[var(--surface-2)] px-2 py-0.5 font-mono-tabular text-[10.5px] font-medium text-[var(--text-secondary)]">
                  <Route className="size-3 text-[var(--accent-soft)]" strokeWidth={2} />
                  <span>{block.route_label}</span>
                </span>
              )}
              {block.window_label && (
                <span className="inline-flex items-center gap-1 font-mono-tabular text-[10.5px] text-[var(--text-muted)]">
                  <Clock className="size-3" strokeWidth={1.8} />
                  <span>{block.window_label}</span>
                </span>
              )}
              {isStale && (
                <span
                  data-testid="weather-stale-badge"
                  className="inline-flex items-center gap-1 rounded-md border border-[#F04432]/70 bg-[#F04432]/15 px-2 py-0.5 font-display text-[10px] font-bold uppercase tracking-[0.06em] text-[#F04432]"
                >
                  <AlertTriangle className="size-3" strokeWidth={2.2} />
                  <span>{lang === "id" ? "Data Cache Lama (Stale)" : "Stale Cached Data"}</span>
                </span>
              )}
              {isBroaderArea && (
                <span
                  data-testid="weather-broader-area-badge"
                  className="inline-flex items-center gap-1 rounded-md border border-[#FFD400] bg-[#FFD400]/20 px-2 py-0.5 font-display text-[10px] font-bold text-[var(--text-primary)]"
                >
                  <Info className="size-3" strokeWidth={2.2} />
                  <span>{lang === "id" ? "Perkiraan Area Lebih Luas" : "Broader Area Approximation"}</span>
                </span>
              )}
            </div>

            <h2 className="font-editorial text-[29px] leading-[1.06] tracking-[-0.015em] text-[var(--text-primary)] sm:text-[34px]">
              {block.headline}
            </h2>

            {block.summary && (
              <p className="max-w-[100ch] font-sans text-[13.5px] leading-[1.58] text-[var(--text-secondary)]">
                {block.summary}
              </p>
            )}
          </div>

          {activeLoc && (
            <div className="flex min-w-0 flex-wrap items-center gap-x-4 gap-y-1.5 pt-1 text-[12px] text-[var(--text-secondary)]">
              <span
                className="inline-flex min-w-0 max-w-full items-center gap-1 font-display font-semibold text-[var(--text-primary)]"
                title={activeLoc.display_name || activeLoc.name}
              >
                <MapPin className="size-3.5 shrink-0 text-[#F04432]" strokeWidth={2.2} />
                <span className="truncate">{activeLoc.name}</span>
              </span>
              {activeLoc.display_name && activeLoc.display_name !== activeLoc.name && (
                <span className="truncate font-sans text-[11.5px] text-[var(--text-muted)]" title={activeLoc.display_name}>
                  {activeLoc.display_name}
                </span>
              )}
              {!isUnavailable && <span className="font-sans">{activeLoc.condition}</span>}
              {!isUnavailable && activeLoc.rain_risk?.short_label && activeLoc.rain_risk.level !== "unknown" && (
                <span
                  className="inline-flex items-center gap-1 rounded-full border border-[var(--memphis-ink-border)] px-2 py-0.5 font-display text-[10.5px] font-semibold"
                  style={{ backgroundColor: theme.chipBg, color: theme.chipText }}
                >
                  <Umbrella className="size-3" strokeWidth={2} />
                  <span>{activeLoc.rain_risk.short_label}</span>
                </span>
              )}
            </div>
          )}
        </div>

        {/* Right expressive weather plaque with subtle Memphis dot matrix */}
        <div
          className="relative flex items-center justify-between gap-4 overflow-hidden border-t-2 border-[var(--memphis-ink-border)] p-4 sm:col-span-4 sm:flex-col sm:items-center sm:justify-center sm:border-l-2 sm:border-t-0 sm:p-5 xl:col-span-3"
          style={{
            backgroundColor: theme.fieldBg,
            color: theme.fieldText,
            backgroundImage:
              "radial-gradient(rgba(23,23,23,0.16) 1.25px, transparent 1.25px)",
            backgroundSize: "12px 12px",
          }}
        >
          {/* Decorative geometric accents */}
          <span
            aria-hidden="true"
            className="pointer-events-none absolute -bottom-6 -left-6 size-16 rounded-full border-2 border-[#171717]/25 bg-[#FFF7E8]/20"
          />
          <span
            aria-hidden="true"
            className="pointer-events-none absolute -right-4 -top-4 size-12 rounded-full border-2 border-[#FFD400]/55"
          />
          <div className="relative z-10 rounded-xl border-2 border-[#171717] bg-[#FFFDF7] p-2.5 shadow-[3px_3px_0_#171717]">
            {isUnavailable ? (
              <AlertTriangle className="size-12 text-[#F04432]" strokeWidth={2.2} aria-hidden="true" />
            ) : (
              <MemphisWeatherGlyph kind={activeLoc?.icon_kind ?? "partly_cloudy"} size={56} onLightPlaque />
            )}
          </div>
          <div className="relative z-10 text-right sm:text-center">
            <div className="font-mono-tabular text-[40px] font-bold leading-none tracking-[-0.04em] sm:text-[44px]">
              {!isUnavailable && activeLoc?.temp_c != null ? formatTemp(activeLoc.temp_c, "°", unitSystem) : "—"}
            </div>
            <div className="mt-1 font-display text-[12px] font-semibold opacity-95">
              {isUnavailable
                ? (lang === "id" ? "Data tidak tersedia" : "Data unavailable")
                : activeLoc?.feels_like_c != null
                  ? lang === "id"
                    ? `Terasa ${formatTemp(activeLoc.feels_like_c, tempUnit, unitSystem)}`
                    : `Feels ${formatTemp(activeLoc.feels_like_c, tempUnit, unitSystem)}`
                  : activeLoc?.error
                    ? activeLoc.error
                    : activeLoc?.condition ?? ""}
            </div>
          </div>
        </div>
      </div>

      {/* Explicit Unavailable / Error / Coverage Banner */}
      {(isUnavailable || block.coverage_note) && (
        <div
          data-testid={isUnavailable ? "weather-unavailable-banner" : "weather-coverage-banner"}
          className={cn(
            "flex items-start gap-2.5 border-b border-[var(--border-subtle)] px-4 py-3 text-[12px]",
            isUnavailable
              ? "bg-[#F04432]/10 text-[var(--text-primary)]"
              : "bg-[#FFD400]/12 text-[var(--text-secondary)]",
          )}
        >
          {isUnavailable ? (
            <AlertTriangle className="mt-0.5 size-4 shrink-0 text-[#F04432]" strokeWidth={2.2} />
          ) : (
            <Info className="mt-0.5 size-4 shrink-0 text-[#B38600]" strokeWidth={2.2} />
          )}
          <div className="min-w-0 space-y-0.5">
            <div className="font-display font-semibold text-[var(--text-primary)]">
              {isUnavailable
                ? (lang === "id" ? "Prakiraan live belum tersedia" : "Live forecast unavailable")
                : (lang === "id" ? "Catatan cakupan lokasi" : "Location coverage note")}
            </div>
            <p className="font-sans leading-relaxed text-[var(--text-secondary)]">
              {isUnavailable
                ? (block.diagnostics?.safe_explanation || activeLoc?.error || block.summary)
                : block.coverage_note}
            </p>
            {isUnavailable && block.diagnostics?.failure_stage && (
              <div className="font-mono text-[10.5px] text-[var(--text-muted)]">
                {lang === "id" ? "Tahap: " : "Stage: "}
                {block.diagnostics.failure_stage.replace(/_/g, " ")}
                {block.diagnostics.error_code ? ` · ${block.diagnostics.error_code}` : ""}
              </div>
            )}
          </div>
        </div>
      )}

      {/* B. Balanced Weather Overview Metrics (strictly omitted when data is unavailable!) */}
      {activeLoc && !isUnavailable && (() => {
        const hasValidTrend = Boolean(
          activeLoc.trend?.label &&
            activeLoc.trend?.kind !== "unavailable" &&
            (activeLoc.timeline?.length ?? 0) >= 2,
        );
        const metricCards = [
          activeLoc.rain_prob_pct != null || activeLoc.precip_mm != null
            ? {
                key: "rain",
                icon: <Umbrella className="size-3" strokeWidth={2} />,
                label: lang === "id" ? "Peluang Hujan" : "Rain Chance",
                value: activeLoc.rain_prob_pct != null ? `${activeLoc.rain_prob_pct}%` : formatMm(activeLoc.precip_mm, lang),
                sub:
                  activeLoc.rain_risk?.intensity_note ||
                  (activeLoc.precip_mm != null ? formatMm(activeLoc.precip_mm, lang) : activeLoc.rain_risk?.label || ""),
              }
            : null,
          activeLoc.humidity_pct != null
            ? {
                key: "humidity",
                icon: <Droplets className="size-3" strokeWidth={2} />,
                label: lang === "id" ? "Kelembapan" : "Humidity",
                value: `${activeLoc.humidity_pct}%`,
                sub:
                  activeLoc.humidity_pct >= 80
                    ? lang === "id" ? "Terasa lembap" : "Humid air"
                    : lang === "id" ? "Cukup nyaman" : "Moderate",
              }
            : null,
          activeLoc.wind_kmh != null
            ? {
                key: "wind",
                icon: <Wind className="size-3" strokeWidth={2} />,
                label: lang === "id" ? "Angin" : "Wind",
                value: formatWind(activeLoc.wind_kmh, unitSystem),
                sub:
                  activeLoc.wind_kmh >= 25
                    ? lang === "id" ? "Cukup kencang" : "Breezy"
                    : lang === "id" ? "Tenang–ringan" : "Calm to light",
              }
            : null,
          hasValidTrend || activeLoc.peak_hour
            ? {
                key: "trend",
                icon: <Thermometer className="size-3" strokeWidth={2} />,
                label: lang === "id" ? "Tren" : "Trend",
                value: (
                  <span className="inline-flex items-center gap-1 font-display text-[15px] font-bold text-[var(--text-primary)]">
                    <TrendIcon kind={activeLoc.trend?.kind} />
                    <span>{activeLoc.trend?.label || (lang === "id" ? "Berubah" : "Shifting")}</span>
                  </span>
                ),
                sub: activeLoc.peak_hour
                  ? lang === "id" ? `Puncak ~${activeLoc.peak_hour}` : `Peak ~${activeLoc.peak_hour}`
                  : activeLoc.trend?.detail || "",
              }
            : null,
        ].filter(Boolean) as Array<{ key: string; icon: React.ReactNode; label: string; value: React.ReactNode; sub: string }>;

        if (metricCards.length === 0) return null;
        return (
          <div
            className={cn(
              "grid gap-px border-b border-[var(--border-subtle)] bg-[var(--border-subtle)]",
              metricCards.length === 1
                ? "grid-cols-1"
                : metricCards.length === 2
                  ? "grid-cols-2"
                  : metricCards.length === 3
                    ? "grid-cols-1 sm:grid-cols-3"
                    : "grid-cols-2 sm:grid-cols-4",
            )}
          >
            {metricCards.map((mc) => (
              <div key={mc.key} className="flex flex-col gap-0.5 bg-[var(--surface-2)]/95 px-4 py-3">
                <span className="inline-flex items-center gap-1 font-mono text-[10px] uppercase tracking-[0.08em] text-[var(--text-muted)]">
                  {mc.icon}
                  <span>{mc.label}</span>
                </span>
                <span className="font-mono-tabular text-[16px] font-bold text-[var(--text-primary)]">
                  {mc.value}
                </span>
                {mc.sub ? (
                  <span className="truncate font-sans text-[11px] text-[var(--text-muted)]" title={mc.sub}>
                    {mc.sub}
                  </span>
                ) : null}
              </div>
            ))}
          </div>
        );
      })()}

      {/* C. Interactive Route / Location Comparison Cards */}
      {hasMultiLocations && (
        <section
          aria-label={lang === "id" ? "Perbandingan lokasi" : "Location comparison"}
          className="border-b border-[var(--border-subtle)] p-4"
        >
          <div className="mb-2.5 flex items-center justify-between gap-2">
            <h3 className="font-display text-[11.5px] font-bold uppercase tracking-[0.08em] text-[var(--text-secondary)]">
              {block.route_label
                ? lang === "id"
                  ? "Titik di Rute"
                  : "Stops Along Route"
                : lang === "id"
                  ? "Perbandingan Area"
                  : "Area Comparison"}
            </h3>
            <span className="font-mono text-[10px] text-[var(--text-muted)]">
              {lang === "id" ? "Pilih kartu untuk detail" : "Select a card to inspect"}
            </span>
          </div>
          <div
            className={cn(
              "grid gap-2.5",
              locations.length === 2
                ? "grid-cols-1 sm:grid-cols-2"
                : locations.length >= 4
                  ? "grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4"
                  : "grid-cols-1 sm:grid-cols-2 lg:grid-cols-3",
            )}
          >
            {locations.map((loc) => {
              const selected = loc.id === activeLoc?.id;
              const locRole = roleLabel(loc.role, lang);
              const locTone = TONE_THEME[loc.tone ?? "neutral"] ?? TONE_THEME.neutral;
              return (
                <motion.button
                  key={loc.id}
                  type="button"
                  onClick={() => {
                    setSelectedLocId(loc.id);
                    setHoveredHourIdx(null);
                  }}
                  whileHover={prefersReduced ? undefined : { y: -2 }}
                  whileTap={prefersReduced ? undefined : { y: 0 }}
                  transition={{ duration: 0.14 }}
                  aria-pressed={selected}
                  className={cn(
                    "group relative flex h-full flex-col justify-between gap-2 rounded-xl border-2 p-3 text-left transition-shadow",
                    selected
                      ? "border-[var(--memphis-ink-border)] bg-[var(--surface-2)] shadow-[3px_3px_0_var(--memphis-shadow)]"
                      : "border-[var(--border-default)] bg-[var(--bg-base)]/60 hover:border-[var(--memphis-ink-border)] hover:shadow-[2px_2px_0_var(--memphis-shadow)]",
                  )}
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="truncate font-display text-[13.5px] font-bold text-[var(--text-primary)]">
                          {loc.name}
                        </span>
                        {locRole && (
                          <span className="rounded bg-[var(--surface-1)] px-1.5 py-0.5 font-mono text-[9.5px] uppercase text-[var(--text-muted)]">
                            {locRole}
                          </span>
                        )}
                      </div>
                      <div className="mt-0.5 truncate font-sans text-[11.5px] text-[var(--text-secondary)]">
                        {loc.condition}
                      </div>
                    </div>
                    <MemphisWeatherGlyph kind={loc.icon_kind ?? "partly_cloudy"} size={34} />
                  </div>

                  <div className="flex items-end justify-between gap-2 border-t border-[var(--border-subtle)] pt-2">
                    <div className="flex items-baseline gap-2.5">
                      <span className="font-mono-tabular text-[19px] font-bold leading-none text-[var(--text-primary)]">
                        {loc.temp_c != null ? formatTemp(loc.temp_c, tempUnit, unitSystem) : "—"}
                      </span>
                      <span
                        className="inline-flex items-center gap-1 font-mono-tabular text-[11.5px] font-semibold"
                        style={{ color: locTone.bar }}
                      >
                        <Umbrella className="size-3" strokeWidth={2.2} />
                        <span>{loc.rain_prob_pct != null ? `${loc.rain_prob_pct}%` : "—"}</span>
                      </span>
                    </div>
                    <div className="flex items-center gap-1 font-mono text-[10px] text-[var(--text-muted)]">
                      {loc.is_highest_risk ? (
                        <span className="rounded-full bg-[#F04432]/15 px-1.5 py-0.5 font-display text-[9.5px] font-bold text-[#F04432]">
                          {lang === "id" ? "Tertinggi" : "Highest"}
                        </span>
                      ) : (
                        <>
                          <TrendIcon kind={loc.trend?.kind} />
                          <span>{loc.trend?.label}</span>
                        </>
                      )}
                    </div>
                  </div>
                </motion.button>
              );
            })}
          </div>
        </section>
      )}

      {/* D + E. Hourly Outlook & Recommendations — paired side-by-side on wide desktops */}
      {(timeline.length > 0 || (block.recommendations && block.recommendations.length > 0)) && (
        <div
          className={cn(
            "grid grid-cols-1 border-b border-[var(--border-subtle)]",
            timeline.length > 0 &&
              block.recommendations &&
              block.recommendations.length > 0 &&
              "xl:grid-cols-12 xl:divide-x xl:divide-[var(--border-subtle)]",
          )}
        >
      {/* D. Interactive Visual Hourly Forecast Timeline */}
      {timeline.length > 0 && (
        <section
          aria-label={lang === "id" ? "Linimasa prakiraan per jam" : "Hourly forecast timeline"}
          className={cn(
            "min-w-0 border-b border-[var(--border-subtle)] p-4 xl:border-b-0",
            block.recommendations && block.recommendations.length > 0
              ? "xl:col-span-6 xl:flex xl:flex-col xl:justify-between xl:p-5"
              : "xl:col-span-12",
          )}
        >
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <h3 className="font-display text-[11.5px] font-bold uppercase tracking-[0.08em] text-[var(--text-secondary)]">
              {lang === "id"
                ? `Prakiraan Per Jam · ${activeLoc?.name ?? ""}`
                : `Hourly Outlook · ${activeLoc?.name ?? ""}`}
            </h3>
            {activeHour && (
              <div className="inline-flex flex-wrap items-center gap-2 rounded-lg border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 py-1 font-mono-tabular text-[11px] text-[var(--text-primary)]">
                <span className="font-bold">{activeHour.hour}</span>
                {activeHour.condition && (
                  <span className="font-sans text-[var(--text-secondary)]">{activeHour.condition}</span>
                )}
                {activeHour.rain_prob_pct != null && (
                  <span className="font-semibold text-[#315BEA] dark:text-[#7896FF]">
                    {activeHour.rain_prob_pct}%
                  </span>
                )}
                {activeHour.precip_mm != null && activeHour.precip_mm > 0 && (
                  <span className="text-[var(--text-muted)]">
                    {formatMm(activeHour.precip_mm, lang)}
                  </span>
                )}
                {activeHour.is_departure_window && (
                  <span className="rounded bg-[#FFD400] px-1.5 py-0.5 font-display text-[9.5px] font-bold text-[#171717]">
                    {lang === "id" ? "Jendela jalan" : "Window"}
                  </span>
                )}
              </div>
            )}
          </div>

          <div className="overflow-x-auto pb-1">
            <div
              className="grid gap-1"
              style={{
                gridTemplateColumns:
                  timeline.length <= 6
                    ? `repeat(${timeline.length}, minmax(0, 1fr))`
                    : `repeat(${Math.min(timeline.length, 10)}, minmax(44px, 1fr))`,
              }}
            >
              {timeline.slice(0, 10).map((slot, idx) => {
                const prob = slot.rain_prob_pct != null ? Math.max(0, Math.min(100, slot.rain_prob_pct)) : 0;
                const isSelected = hoveredHourIdx === idx || (hoveredHourIdx == null && slot.is_highlighted);
                const barColor =
                  prob >= 70
                    ? "#F04432"
                    : prob >= 45
                      ? "#315BEA"
                      : prob >= 20
                        ? "#16A995"
                        : "var(--border-default)";
                return (
                  <button
                    key={`${slot.hour}-${idx}`}
                    type="button"
                    onMouseEnter={() => setHoveredHourIdx(idx)}
                    onFocus={() => setHoveredHourIdx(idx)}
                    onClick={() => setHoveredHourIdx(idx)}
                    aria-label={`${slot.hour} ${slot.condition ?? ""} ${formatTemp(slot.temp_c, tempUnit, unitSystem)} ${slot.rain_prob_pct ?? 0}% rain`}
                    className={cn(
                      "flex flex-col items-center gap-1 rounded-xl border px-1 py-2 transition-colors focus:outline-none focus:ring-2 focus:ring-[#315BEA]",
                      isSelected
                        ? "border-[var(--memphis-ink-border)] bg-[var(--surface-2)]"
                        : slot.is_departure_window
                          ? "border-[#FFD400]/70 bg-[#FFD400]/10"
                          : "border-transparent hover:border-[var(--border-default)] hover:bg-[var(--surface-2)]/55",
                    )}
                  >
                    <span className="font-mono-tabular text-[10px] font-semibold text-[var(--text-secondary)]">
                      {slot.rain_prob_pct != null ? `${slot.rain_prob_pct}%` : "—"}
                    </span>
                    <div className="flex h-12 w-3.5 items-end overflow-hidden rounded-full bg-[var(--bg-base)] p-0.5">
                      <motion.div
                        initial={prefersReduced ? false : { height: 0 }}
                        animate={{ height: `${slot.rain_prob_pct != null ? Math.max(10, prob) : 8}%` }}
                        transition={{ duration: 0.35, delay: Math.min(idx * 0.03, 0.25), ease: "easeOut" }}
                        className="w-full rounded-full"
                        style={{ backgroundColor: barColor }}
                      />
                    </div>
                    <MemphisWeatherGlyph kind={slot.icon_kind ?? "partly_cloudy"} size={24} />
                    <span className="font-mono-tabular text-[11px] font-bold text-[var(--text-primary)]">
                      {slot.temp_c != null ? formatTemp(slot.temp_c, "°", unitSystem) : "—"}
                    </span>
                    <span className="font-mono-tabular text-[9.5px] text-[var(--text-muted)]">
                      {slot.hour}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>
        </section>
      )}

      {/* E. "Artinya buat lu" / Recommendations */}
      {block.recommendations && block.recommendations.length > 0 && (
        <section
          aria-label={lang === "id" ? "Artinya buat lu" : "What this means for you"}
          className={cn(
            "min-w-0 p-4",
            timeline.length > 0 ? "xl:col-span-6 xl:p-5" : "xl:col-span-12",
          )}
        >
          <h3 className="mb-2.5 font-display text-[11.5px] font-bold uppercase tracking-[0.08em] text-[var(--text-secondary)]">
            {lang === "id" ? "Artinya buat lu" : "What this means for you"}
          </h3>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {block.recommendations.map((rec, idx) => {
              const spanFull =
                block.recommendations.length % 2 === 1 &&
                idx === block.recommendations.length - 1;
              return (
              <div
                key={rec.id}
                className={cn(
                  "flex items-start gap-2.5 rounded-xl border p-3",
                  spanFull && "sm:col-span-2",
                  rec.priority === "high"
                    ? "border-[#F04432]/50 bg-[#F04432]/[0.06]"
                    : "border-[var(--border-default)] bg-[var(--bg-base)]/50",
                )}
              >
                <span
                  className={cn(
                    "mt-0.5 inline-flex size-7 shrink-0 items-center justify-center rounded-lg border border-[var(--memphis-ink-border)]",
                    rec.priority === "high"
                      ? "bg-[#F04432] text-[#FFFDF7]"
                      : rec.priority === "medium"
                        ? "bg-[#FFD400] text-[#171717]"
                        : "bg-[var(--surface-2)] text-[var(--text-primary)]",
                  )}
                >
                  <RecommendationIcon name={rec.icon} />
                </span>
                <div className="min-w-0 flex-1 space-y-1">
                  <div className="font-display text-[12.5px] font-bold text-[var(--text-primary)]">
                    {rec.title}
                  </div>
                  <p className="font-sans text-[12px] leading-[1.45] text-[var(--text-secondary)]">
                    {rec.detail}
                  </p>
                  {rec.action_prompt && onSendPrompt && (
                    <button
                      type="button"
                      onClick={() => onSendPrompt(rec.action_prompt!)}
                      className="mt-1 inline-flex items-center gap-1 rounded-md border border-[var(--memphis-ink-border)] bg-[#FFD400] px-2 py-0.5 font-display text-[11px] font-bold text-[#171717] shadow-[2px_2px_0_var(--memphis-shadow)] transition-transform hover:-translate-y-0.5"
                    >
                      <span>{rec.action_prompt}</span>
                    </button>
                  )}
                </div>
              </div>
              );
            })}
          </div>
        </section>
      )}
        </div>
      )}

      {/* Contextual Follow-up Chips + Collapsible Source & Confidence Toggle */}
      <div className="flex flex-wrap items-center justify-between gap-2 bg-[var(--surface-2)]/40 px-4 py-2.5">
        <div className="flex flex-wrap items-center gap-1.5">
          {(block.follow_ups ?? []).slice(0, 3).map((prompt) =>
            onSendPrompt ? (
              <button
                key={prompt}
                type="button"
                onClick={() => onSendPrompt(prompt)}
                className="inline-flex items-center rounded-full border border-[var(--border-default)] bg-[var(--surface-1)] px-2.5 py-1 font-display text-[11px] font-medium text-[var(--text-secondary)] transition-colors hover:border-[var(--memphis-ink-border)] hover:text-[var(--text-primary)]"
              >
                {prompt}
              </button>
            ) : (
              <span
                key={prompt}
                className="inline-flex items-center rounded-full border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2.5 py-1 font-display text-[11px] text-[var(--text-muted)]"
              >
                {prompt}
              </span>
            ),
          )}
        </div>

        <button
          type="button"
          onClick={() => setDetailsOpen((prev) => !prev)}
          aria-expanded={detailsOpen}
          className={cn(
            "inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 font-display text-[11px] font-semibold transition-colors",
            confStyle,
          )}
        >
          <ShieldCheck className="size-3.5" strokeWidth={2} />
          <span>{reconciliation?.label || (lang === "id" ? "Sumber & Detail" : "Source & Confidence")}</span>
          {detailsOpen ? <ChevronUp className="size-3.5" /> : <ChevronDown className="size-3.5" />}
        </button>
      </div>

      {/* F. Collapsible Source & Confidence Details (Human-readable labels, zero raw JSON) */}
      <AnimatePresence initial={false}>
        {detailsOpen && (
          <motion.section
            key="weather-source-details"
            aria-label={lang === "id" ? "Detail sumber dan kepercayaan" : "Source and confidence details"}
            initial={prefersReduced ? false : { opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: "auto" }}
            exit={prefersReduced ? undefined : { opacity: 0, height: 0 }}
            transition={{ duration: 0.2 }}
            className="overflow-hidden border-t-2 border-[var(--memphis-ink-border)] bg-[var(--bg-base)]/75"
          >
            <div className="space-y-3 p-4">
              {reconciliation?.summary && (
                <div className="rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] px-3.5 py-2.5 font-sans text-[12px] leading-relaxed text-[var(--text-secondary)]">
                  <strong className="font-display font-semibold text-[var(--text-primary)]">
                    {lang === "id" ? "Rekonsiliasi sumber: " : "Source reconciliation: "}
                  </strong>
                  {reconciliation.summary}
                </div>
              )}

              {block.warnings && (block.warnings.items.length > 0 || block.warnings.incomplete_note) && (
                <div className="rounded-xl border border-[#F04432]/50 bg-[#F04432]/[0.07] px-3.5 py-2.5 font-sans text-[12px] text-[var(--text-primary)]">
                  <div className="font-display text-[11.5px] font-bold uppercase tracking-wide text-[#F04432]">
                    {lang === "id" ? "Peringatan Cuaca · " : "Weather Warning · "}{block.warnings.scope}
                  </div>
                  {block.warnings.items.length > 0 ? (
                    <ul className="mt-1 space-y-1 text-[12px] text-[var(--text-secondary)]">
                      {block.warnings.items.map((w, i) => (
                        <li key={i}>
                          <strong className="text-[var(--text-primary)]">{w.event}</strong>
                          {w.severity ? ` (${w.severity})` : ""}
                          {w.areas ? ` — ${w.areas}` : ""}
                          {w.timing ? ` · ${w.timing}` : ""}
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="mt-1 text-[12px] text-[var(--text-secondary)]">
                      {block.warnings.incomplete_note}
                    </p>
                  )}
                  {block.warnings.retrieved_at_display && (
                    <div className="mt-1 font-mono text-[10.5px] text-[var(--text-muted)]">
                      {lang === "id" ? "Diperiksa: " : "Checked: "}
                      {block.warnings.retrieved_at_display} · {block.warnings.freshness}
                    </div>
                  )}
                </div>
              )}

              {allSourceDetails.length > 0 && (
                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 xl:grid-cols-3">
                  {allSourceDetails.map((src, idx) => {
                    const isLast = idx === allSourceDetails.length - 1;
                    const smSpan = isLast && allSourceDetails.length % 2 === 1;
                    const xlMod = allSourceDetails.length % 3;
                    const xlSpan =
                      isLast && xlMod === 1
                        ? "xl:col-span-3"
                        : isLast && xlMod === 2
                          ? "xl:col-span-2"
                          : "xl:col-span-1";
                    return (
                    <div
                      key={`${src.provider}-${src.location}-${idx}`}
                      className={cn(
                        "rounded-xl border border-[var(--border-default)] bg-[var(--surface-1)] p-3",
                        smSpan && "sm:col-span-2",
                        xlSpan,
                      )}
                    >
                      <div className="flex items-start justify-between gap-2 border-b border-[var(--border-subtle)] pb-2">
                        <div className="min-w-0">
                          <div className="font-display text-[12.5px] font-bold text-[var(--text-primary)]">
                            {src.provider}
                          </div>
                          <div className="truncate font-sans text-[11px] text-[var(--text-muted)]">
                            {src.location}
                          </div>
                        </div>
                        <span
                          className={cn(
                            "shrink-0 rounded-md px-1.5 py-0.5 font-mono text-[10px] font-medium",
                            src.ok
                              ? "bg-[#16A995]/15 text-[#16A995]"
                              : "bg-[#F04432]/15 text-[#F04432]",
                          )}
                        >
                          {src.freshness}
                        </span>
                      </div>
                      <dl className="mt-2 space-y-1 text-[11px]">
                        <div className="flex justify-between gap-3">
                          <dt className="text-[var(--text-muted)]">
                            {lang === "id" ? "Jenis data" : "Data origin"}
                          </dt>
                          <dd className="text-right font-sans text-[var(--text-secondary)]">
                            {src.data_origin}
                          </dd>
                        </div>
                        <div className="flex justify-between gap-3">
                          <dt className="text-[var(--text-muted)]">
                            {lang === "id" ? "Diambil" : "Retrieved"}
                          </dt>
                          <dd className="text-right font-mono-tabular text-[var(--text-secondary)]">
                            {src.retrieved_at}
                          </dd>
                        </div>
                        <div className="flex justify-between gap-3">
                          <dt className="text-[var(--text-muted)]">
                            {lang === "id" ? "Usia cache" : "Cache age"}
                          </dt>
                          <dd className="text-right font-mono-tabular text-[var(--text-secondary)]">
                            {src.cache_age}
                          </dd>
                        </div>
                        <div className="flex justify-between gap-3">
                          <dt className="text-[var(--text-muted)]">
                            {lang === "id" ? "Berlaku" : "Valid window"}
                          </dt>
                          <dd className="text-right font-mono-tabular text-[var(--text-secondary)]">
                            {src.validity}
                          </dd>
                        </div>
                        {src.metrics.map((m, mi) => (
                          <div key={mi} className="flex justify-between gap-3">
                            <dt className="text-[var(--text-muted)]">{m.label}</dt>
                            <dd className="text-right font-mono-tabular font-medium text-[var(--text-primary)]">
                              {m.value}
                            </dd>
                          </div>
                        ))}
                      </dl>
                    </div>
                    );
                  })}
                </div>
              )}

              {block.traffic_note && (
                <div className="font-sans text-[11px] text-[var(--text-muted)]">
                  {block.traffic_note}
                </div>
              )}
            </div>
          </motion.section>
        )}
      </AnimatePresence>
    </motion.article>
  );
}

export default EditorialWeatherCard;
