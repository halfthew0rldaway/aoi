import * as React from "react";
import * as maplibregl from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import {
  AlertTriangle,
  Compass,
  Crosshair,
  Droplets,
  Eye,
  Gauge,
  Globe2,
  Layers,
  MapPin,
  Maximize2,
  Minimize2,
  Pause,
  Pin,
  Play,
  RefreshCw,
  RotateCcw,
  Search,
  Sparkles,
  Sun,
  Thermometer,
  Wind,
  X,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import { ApiAuthError, nexusApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import type {
  WeatherAlertItem,
  WeatherGridPoint,
  WeatherGridResponse,
  WeatherInspectResponse,
  WeatherLayerId,
  WeatherRadarFrame,
  WeatherRadarResponse,
  WeatherSearchLocation,
} from "@/types/nexus";

export interface WeatherCenterViewProps {
  onAuthRequired?: () => void;
  onAskFriday?: (prompt: string) => void;
}

interface PinnedLocation {
  id: string;
  name: string;
  display: string;
  lat: number;
  lon: number;
}

const PINNED_STORAGE_KEY = "aoi.weather.pinned.v1";
const DEFAULT_PINNED: PinnedLocation[] = [
  { id: "pekayon", name: "Pekayon Jaya", display: "Pekayon Jaya, Bekasi Selatan", lat: -6.265, lon: 106.979 },
  { id: "waluya", name: "Waluya", display: "Waluya, Cikarang Utara", lat: -6.2611, lon: 107.1903 },
  { id: "jakarta", name: "Jakarta", display: "Gambir, Jakarta Pusat", lat: -6.1754, lon: 106.8272 },
];

type BasemapMode = "osm" | "openfreemap";

function buildInlineDarkStyle(): maplibregl.StyleSpecification {
  return {
    version: 8,
    sources: {
      basemap: {
        type: "raster",
        tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"],
        tileSize: 256,
        attribution: "© OpenStreetMap contributors",
      },
    },
    layers: [
      {
        id: "bg",
        type: "background",
        paint: { "background-color": "#09090b" },
      },
      {
        id: "basemap-tiles",
        type: "raster",
        source: "basemap",
        paint: {
          "raster-saturation": -0.88,
          "raster-brightness-min": 0.02,
          "raster-brightness-max": 0.36,
          "raster-contrast": 0.28,
          "raster-hue-rotate": 195,
        },
      },
    ],
  };
}

const LAYER_META: Record<
  WeatherLayerId,
  {
    label: string;
    unit: string;
    description: string;
    gradient: string;
    minLabel: string;
    maxLabel: string;
    icon: React.ComponentType<{ className?: string; strokeWidth?: number }>;
  }
> = {
  wind: {
    label: "Wind",
    unit: "km/h",
    description: "Animated 10m wind streamlines & speed",
    gradient: "linear-gradient(90deg, #38bdf8, #3b82f6, #f59e0b, #ef4444)",
    minLabel: "0 km/h",
    maxLabel: "50+ km/h",
    icon: Wind,
  },
  precipitation: {
    label: "Precipitation",
    unit: "mm/h",
    description: "Hourly rainfall intensity & probability",
    gradient: "linear-gradient(90deg, rgba(56,189,248,0.2), #38bdf8, #2563eb, #a855f7)",
    minLabel: "0 mm/h",
    maxLabel: "15+ mm/h",
    icon: Droplets,
  },
  radar: {
    label: "Live Radar",
    unit: "dBZ",
    description: "RainViewer observed & nowcast radar tiles",
    gradient: "linear-gradient(90deg, #22d3ee, #3b82f6, #eab308, #ef4444)",
    minLabel: "Light",
    maxLabel: "Heavy",
    icon: Compass,
  },
  clouds: {
    label: "Clouds",
    unit: "%",
    description: "Total cloud cover & satellite IR",
    gradient: "linear-gradient(90deg, rgba(148,163,184,0.15), #94a3b8, #e2e8f0)",
    minLabel: "0%",
    maxLabel: "100%",
    icon: Layers,
  },
  temperature: {
    label: "Temperature",
    unit: "°C",
    description: "2m surface air temperature distribution",
    gradient: "linear-gradient(90deg, #3b82f6, #22d3ee, #eab308, #f97316, #ef4444)",
    minLabel: "10°C",
    maxLabel: "38°C",
    icon: Thermometer,
  },
  pressure: {
    label: "Pressure",
    unit: "hPa",
    description: "Mean sea-level pressure & isobars",
    gradient: "linear-gradient(90deg, #6366f1, #38bdf8, #cbd5e1, #f59e0b)",
    minLabel: "996 hPa",
    maxLabel: "1024 hPa",
    icon: Gauge,
  },
  humidity: {
    label: "Humidity",
    unit: "%",
    description: "2m relative humidity",
    gradient: "linear-gradient(90deg, #f59e0b, #22c55e, #06b6d4, #2563eb)",
    minLabel: "30%",
    maxLabel: "100%",
    icon: Droplets,
  },
  uv: {
    label: "UV Index",
    unit: "UV",
    description: "Clear-sky / surface UV index",
    gradient: "linear-gradient(90deg, #22c55e, #eab308, #f97316, #ef4444, #a855f7)",
    minLabel: "0",
    maxLabel: "11+",
    icon: Sun,
  },
};

function readPinnedLocations(): PinnedLocation[] {
  try {
    const raw = window.localStorage.getItem(PINNED_STORAGE_KEY);
    if (!raw) return DEFAULT_PINNED;
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed) || !parsed.length) return DEFAULT_PINNED;
    return parsed.filter(
      (x): x is PinnedLocation =>
        Boolean(x && typeof x === "object" && typeof (x as PinnedLocation).lat === "number" && typeof (x as PinnedLocation).lon === "number"),
    );
  } catch {
    return DEFAULT_PINNED;
  }
}

function savePinnedLocations(items: PinnedLocation[]): void {
  try {
    window.localStorage.setItem(PINNED_STORAGE_KEY, JSON.stringify(items.slice(0, 10)));
  } catch {
    // ignore storage errors
  }
}

function interpolateGridPoint(
  points: WeatherGridPoint[],
  lat: number,
  lon: number,
): {
  windU: number;
  windV: number;
  windSpeed: number;
  temp: number | null;
  precip: number | null;
  cloud: number | null;
  pressure: number | null;
  humidity: number | null;
  uv: number | null;
} {
  let wSum = 0;
  let uSum = 0;
  let vSum = 0;
  let spdSum = 0;
  let tempSum = 0;
  let tempW = 0;
  let precSum = 0;
  let precW = 0;
  let cloudSum = 0;
  let cloudW = 0;
  let presSum = 0;
  let presW = 0;
  let humSum = 0;
  let humW = 0;
  let uvSum = 0;
  let uvW = 0;

  for (const pt of points) {
    const dLat = pt.lat - lat;
    const dLon = pt.lon - lon;
    const distSq = dLat * dLat + dLon * dLon;
    const w = 1 / (distSq + 0.08);
    wSum += w;
    if (pt.wind_speed_kmh !== null && pt.wind_direction_deg !== null) {
      // Meteorological wind direction is "coming from", so flow vector points +180 deg
      const rad = ((pt.wind_direction_deg + 180) * Math.PI) / 180;
      uSum += Math.sin(rad) * pt.wind_speed_kmh * w;
      vSum += Math.cos(rad) * pt.wind_speed_kmh * w;
      spdSum += pt.wind_speed_kmh * w;
    }
    if (pt.temperature_c !== null) {
      tempSum += pt.temperature_c * w;
      tempW += w;
    }
    if (pt.precipitation_mm !== null) {
      precSum += pt.precipitation_mm * w;
      precW += w;
    }
    if (pt.cloud_cover_pct !== null) {
      cloudSum += pt.cloud_cover_pct * w;
      cloudW += w;
    }
    if (pt.pressure_msl_hpa !== null) {
      presSum += pt.pressure_msl_hpa * w;
      presW += w;
    }
    if (pt.humidity_pct !== null) {
      humSum += pt.humidity_pct * w;
      humW += w;
    }
    if (pt.uv_index !== null) {
      uvSum += pt.uv_index * w;
      uvW += w;
    }
  }

  return {
    windU: wSum ? uSum / wSum : 0,
    windV: wSum ? vSum / wSum : 0,
    windSpeed: wSum ? spdSum / wSum : 0,
    temp: tempW ? tempSum / tempW : null,
    precip: precW ? precSum / precW : null,
    cloud: cloudW ? cloudSum / cloudW : null,
    pressure: presW ? presSum / presW : null,
    humidity: humW ? humSum / humW : null,
    uv: uvW ? uvSum / uvW : null,
  };
}

function lerpRamp(
  t: number,
  stops: ReadonlyArray<[number, number, number, number]>,
): [number, number, number, number] {
  const clamped = Math.max(0, Math.min(1, t));
  const scaled = clamped * (stops.length - 1);
  const idx = Math.min(stops.length - 2, Math.floor(scaled));
  const f = scaled - idx;
  const a = stops[idx];
  const b = stops[idx + 1];
  return [
    Math.round(a[0] + (b[0] - a[0]) * f),
    Math.round(a[1] + (b[1] - a[1]) * f),
    Math.round(a[2] + (b[2] - a[2]) * f),
    Math.round(a[3] + (b[3] - a[3]) * f),
  ];
}

function colorForLayer(layer: WeatherLayerId, val: number): [number, number, number, number] {
  if (layer === "temperature") {
    return lerpRamp((val - 12) / 26, [
      [37, 99, 235, 115],
      [6, 182, 212, 110],
      [34, 197, 94, 105],
      [234, 179, 8, 115],
      [249, 115, 22, 125],
      [239, 68, 68, 135],
    ]);
  }
  if (layer === "precipitation") {
    if (val < 0.08) return [0, 0, 0, 0];
    return lerpRamp(val / 12, [
      [56, 189, 248, 65],
      [37, 99, 235, 125],
      [139, 92, 246, 155],
      [236, 72, 153, 175],
    ]);
  }
  if (layer === "clouds") {
    return lerpRamp(val / 100, [
      [148, 163, 184, 0],
      [148, 163, 184, 55],
      [226, 232, 240, 125],
    ]);
  }
  if (layer === "pressure") {
    return lerpRamp((val - 998) / 24, [
      [99, 102, 241, 100],
      [56, 189, 248, 70],
      [148, 163, 184, 45],
      [245, 158, 11, 85],
    ]);
  }
  if (layer === "humidity") {
    return lerpRamp((val - 30) / 70, [
      [245, 158, 11, 70],
      [34, 197, 94, 80],
      [6, 182, 212, 95],
      [37, 99, 235, 120],
    ]);
  }
  if (layer === "uv") {
    if (val < 0.5) return [0, 0, 0, 0];
    return lerpRamp(val / 11, [
      [34, 197, 94, 75],
      [234, 179, 8, 105],
      [249, 115, 22, 125],
      [168, 85, 247, 145],
    ]);
  }
  return [56, 189, 248, 60];
}

function formatOffsetLabel(offset: number): string {
  if (offset === 0) return "Now (0h)";
  return offset > 0 ? `+${offset}h` : `${offset}h`;
}

function formatCompassDir(deg: number | null | undefined): string {
  if (deg === null || deg === undefined || Number.isNaN(deg)) return "—";
  const dirs = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];
  return `${dirs[Math.round(((deg % 360) / 45)) % 8]} (${Math.round(deg)}°)`;
}

export function WeatherCenterView({ onAuthRequired, onAskFriday }: WeatherCenterViewProps) {
  const reducedMotion = usePrefersReducedMotion();
  const containerRef = React.useRef<HTMLDivElement | null>(null);
  const mapHostRef = React.useRef<HTMLDivElement | null>(null);
  const overlayCanvasRef = React.useRef<HTMLCanvasElement | null>(null);
  const mapRef = React.useRef<maplibregl.Map | null>(null);
  const markerRef = React.useRef<maplibregl.Marker | null>(null);

  const [activeLayer, setActiveLayer] = React.useState<WeatherLayerId>("wind");
  const [forecastOffset, setForecastOffset] = React.useState<number>(0);
  const [playing, setPlaying] = React.useState<boolean>(false);
  const [playbackSpeed, setPlaybackSpeed] = React.useState<1 | 2>(1);
  const [inspectNonce, setInspectNonce] = React.useState<number>(0);
  const [particlesPaused, setParticlesPaused] = React.useState<boolean>(reducedMotion);
  const [isFullscreen, setIsFullscreen] = React.useState<boolean>(false);
  const [basemapMode, setBasemapMode] = React.useState<BasemapMode>("osm");
  const [sidebarOpen, setSidebarOpen] = React.useState<boolean>(true);
  const [compareMode, setCompareMode] = React.useState<boolean>(false);

  const [searchQuery, setSearchQuery] = React.useState<string>("");
  const [searchResults, setSearchResults] = React.useState<WeatherSearchLocation[]>([]);
  const [searching, setSearching] = React.useState<boolean>(false);

  const [pinned, setPinned] = React.useState<PinnedLocation[]>(() => readPinnedLocations());
  const [compareData, setCompareData] = React.useState<Record<string, WeatherInspectResponse>>({});
  const [selectedCoords, setSelectedCoords] = React.useState<{ lat: number; lon: number; label: string }>({
    lat: -6.265,
    lon: 106.979,
    label: "Pekayon Jaya, Bekasi Selatan",
  });

  const [inspectData, setInspectData] = React.useState<WeatherInspectResponse | null>(null);
  const [inspectLoading, setInspectLoading] = React.useState<boolean>(false);
  const [gridData, setGridData] = React.useState<WeatherGridResponse | null>(null);
  const [gridLoading, setGridLoading] = React.useState<boolean>(false);
  const [radarData, setRadarData] = React.useState<WeatherRadarResponse | null>(null);
  const [radarFrameIdx, setRadarFrameIdx] = React.useState<number>(0);
  const [alertsData, setAlertsData] = React.useState<WeatherAlertItem[]>([]);
  const [errorMsg, setErrorMsg] = React.useState<string | null>(null);

  const activeFrame = React.useMemo(() => {
    const f = gridData?.frames?.[String(forecastOffset)];
    if (f) return f;
    if (!gridData) return null;
    return {
      valid_at: gridData.valid_at,
      data_kind: gridData.data_kind,
      points: gridData.points,
    };
  }, [gridData, forecastOffset]);

  const activeFrameRef = React.useRef(activeFrame);
  activeFrameRef.current = activeFrame;
  const activeLayerRef = React.useRef<WeatherLayerId>(activeLayer);
  activeLayerRef.current = activeLayer;
  const particlesPausedRef = React.useRef<boolean>(particlesPaused);
  particlesPausedRef.current = particlesPaused;
  const lastViewportKeyRef = React.useRef<string>("");

  const handleApiError = React.useCallback(
    (err: unknown) => {
      if (err instanceof ApiAuthError) {
        onAuthRequired?.();
        return;
      }
      setErrorMsg(err instanceof Error ? err.message : "Weather request failed");
    },
    [onAuthRequired],
  );

  // Initialize MapLibre GL map with keyless inline OSM Dark style (zero API key)
  React.useEffect(() => {
    if (!mapHostRef.current || mapRef.current) return;
    const map = new maplibregl.Map({
      container: mapHostRef.current,
      style: buildInlineDarkStyle(),
      center: [107.0, -6.25],
      zoom: 6.2,
      minZoom: 1.5,
      maxZoom: 15,
      attributionControl: false,
    });
    map.addControl(new maplibregl.NavigationControl({ showCompass: true }), "bottom-right");
    mapRef.current = map;

    const marker = new maplibregl.Marker({ color: "#60a5fa" })
      .setLngLat([selectedCoords.lon, selectedCoords.lat])
      .addTo(map);
    markerRef.current = marker;

    map.on("error", (ev) => {
      const msg = String((ev as { error?: { message?: string } })?.error?.message || "");
      if (msg.includes("openfreemap")) {
        setBasemapMode("osm");
      }
    });

    map.on("click", (ev: maplibregl.MapMouseEvent) => {
      const { lat, lng } = ev.lngLat;
      setSelectedCoords({
        lat: Number(lat.toFixed(4)),
        lon: Number(lng.toFixed(4)),
        label: `${lat.toFixed(3)}°, ${lng.toFixed(3)}°`,
      });
    });

    return () => {
      marker.remove();
      map.remove();
      mapRef.current = null;
      markerRef.current = null;
    };
  }, []);

  // Switch basemap style cleanly if basemapMode toggles
  React.useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    if (basemapMode === "openfreemap") {
      map.setStyle("https://tiles.openfreemap.org/styles/dark");
    } else {
      map.setStyle(buildInlineDarkStyle());
    }
  }, [basemapMode]);

  // Update marker position when selectedCoords changes
  React.useEffect(() => {
    if (markerRef.current) {
      markerRef.current.setLngLat([selectedCoords.lon, selectedCoords.lat]);
    }
  }, [selectedCoords]);

  // Fetch location weather inspection
  React.useEffect(() => {
    const controller = new AbortController();
    setInspectLoading(true);
    setErrorMsg(null);
    nexusApi
      .fetchWeatherInspect(
        {
          lat: selectedCoords.lat,
          lon: selectedCoords.lon,
          label: selectedCoords.label,
          refresh: inspectNonce > 0,
        },
        controller.signal,
      )
      .then((res) => {
        if (!controller.signal.aborted) setInspectData(res);
      })
      .catch((err) => {
        if (!controller.signal.aborted) handleApiError(err);
      })
      .finally(() => {
        if (!controller.signal.aborted) setInspectLoading(false);
      });
    return () => controller.abort();
  }, [selectedCoords, inspectNonce, handleApiError]);

  // Fetch RainViewer radar + alerts on mount
  React.useEffect(() => {
    const controller = new AbortController();
    nexusApi
      .fetchWeatherRadar(false, controller.signal)
      .then((res) => {
        if (controller.signal.aborted) return;
        setRadarData(res);
        const allFrames = [...(res.radar_past || []), ...(res.radar_nowcast || [])];
        if (allFrames.length > 0) {
          setRadarFrameIdx(Math.max(0, (res.radar_past?.length || 1) - 1));
        }
      })
      .catch(() => {
        // non-blocking radar optional
      });

    nexusApi
      .fetchWeatherAlerts(["pekayon", "waluya", "jakarta"], false, controller.signal)
      .then((res) => {
        if (!controller.signal.aborted && res.ok) setAlertsData(res.alerts || []);
      })
      .catch(() => {
        // non-blocking alerts
      });

    return () => controller.abort();
  }, []);

  // Fetch atmospheric grid ONLY on viewport moveend (returns all -24h..+48h frames in one cached call)
  const loadViewportGrid = React.useCallback(
    (refresh = false) => {
      const map = mapRef.current;
      if (!map) return;
      const b = map.getBounds();
      const north = Math.round(b.getNorth() * 2) / 2;
      const south = Math.round(b.getSouth() * 2) / 2;
      const east = Math.round(b.getEast() * 2) / 2;
      const west = Math.round(b.getWest() * 2) / 2;
      const vKey = `${north}:${south}:${east}:${west}`;
      if (!refresh && vKey === lastViewportKeyRef.current) return;
      lastViewportKeyRef.current = vKey;

      const controller = new AbortController();
      setGridLoading(true);
      nexusApi
        .fetchWeatherGrid(
          {
            north,
            south,
            east,
            west,
            offset: 0,
            size: 6,
            refresh,
          },
          controller.signal,
        )
        .then((res) => {
          if (!controller.signal.aborted && res.ok) setGridData(res);
        })
        .catch((err) => {
          if (!controller.signal.aborted) handleApiError(err);
        })
        .finally(() => {
          if (!controller.signal.aborted) setGridLoading(false);
        });
      return () => controller.abort();
    },
    [handleApiError],
  );

  React.useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    let timer: number | null = null;
    const scheduleFetch = () => {
      if (timer) window.clearTimeout(timer);
      timer = window.setTimeout(() => {
        loadViewportGrid(false);
      }, 450);
    };
    if (map.loaded()) {
      scheduleFetch();
    } else {
      map.once("load", scheduleFetch);
    }
    map.on("moveend", scheduleFetch);
    return () => {
      if (timer) window.clearTimeout(timer);
      map.off("moveend", scheduleFetch);
    };
  }, [loadViewportGrid]);

  // Sync RainViewer raster tile overlay onto MapLibre when Radar or Clouds layer is active
  const radarFrames: WeatherRadarFrame[] = React.useMemo(() => {
    if (!radarData?.ok) return [];
    if (activeLayer === "clouds" && radarData.satellite_infrared.length > 0) {
      return radarData.satellite_infrared;
    }
    return [...(radarData.radar_past || []), ...(radarData.radar_nowcast || [])];
  }, [radarData, activeLayer]);

  React.useEffect(() => {
    const map = mapRef.current;
    if (!map) return;

    const applyTileLayer = () => {
      const sourceId = "aoi-radar-source";
      const layerId = "aoi-radar-layer";
      if (map.getLayer(layerId)) map.removeLayer(layerId);
      if (map.getSource(sourceId)) map.removeSource(sourceId);

      const shouldShow =
        (activeLayer === "radar" || activeLayer === "precipitation" || activeLayer === "clouds") &&
        radarFrames.length > 0;
      if (!shouldShow) return;
      const frame = radarFrames[Math.min(radarFrameIdx, radarFrames.length - 1)];
      if (!frame?.tile_url) return;

      map.addSource(sourceId, {
        type: "raster",
        tiles: [frame.tile_url],
        tileSize: 256,
        attribution: radarData?.attribution || "RainViewer",
      });
      map.addLayer({
        id: layerId,
        type: "raster",
        source: sourceId,
        paint: {
          "raster-opacity": activeLayer === "radar" ? 0.72 : 0.45,
          "raster-fade-duration": 200,
        },
      });
    };

    if (map.isStyleLoaded()) applyTileLayer();
    else map.once("styledata", applyTileLayer);
  }, [activeLayer, radarFrames, radarFrameIdx, radarData]);

  // Timeline auto-playback
  React.useEffect(() => {
    if (!playing) return;
    const intervalMs = playbackSpeed === 2 ? 950 : 1800;
    const id = window.setInterval(() => {
      if (activeLayer === "radar" && radarFrames.length > 1) {
        setRadarFrameIdx((idx) => (idx + 1) % radarFrames.length);
      } else {
        setForecastOffset((prev) => (prev >= 24 ? -12 : prev + 3));
      }
    }, intervalMs);
    return () => window.clearInterval(id);
  }, [playing, playbackSpeed, activeLayer, radarFrames.length]);

  // Canvas2D animated wind particles & atmospheric scalar / isobar overlay
  React.useEffect(() => {
    const canvas = overlayCanvasRef.current;
    const map = mapRef.current;
    if (!canvas || !map) return;

    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    let rafId = 0;
    const particles = Array.from({ length: 180 }, () => ({
      x: Math.random(),
      y: Math.random(),
      age: Math.floor(Math.random() * 60),
    }));

    const syncCanvasSize = () => {
      const parent = canvas.parentElement;
      if (!parent) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const w = parent.clientWidth;
      const h = parent.clientHeight;
      if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
        canvas.width = Math.round(w * dpr);
        canvas.height = Math.round(h * dpr);
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      }
    };

    const offscreen = document.createElement("canvas");
    const offCtx = offscreen.getContext("2d");

    const drawStaticScalarField = (w: number, h: number, layer: WeatherLayerId, points: WeatherGridPoint[]) => {
      if (layer === "wind" || layer === "radar" || points.length === 0 || !offCtx) return;
      const cols = 88;
      const rows = 52;
      if (offscreen.width !== cols || offscreen.height !== rows) {
        offscreen.width = cols;
        offscreen.height = rows;
      }
      const img = offCtx.createImageData(cols, rows);
      const scalarGrid: number[] = new Array(cols * rows).fill(Number.NaN);

      for (let r = 0; r < rows; r++) {
        const py = ((r + 0.5) / rows) * h;
        for (let c = 0; c < cols; c++) {
          const px = ((c + 0.5) / cols) * w;
          const lngLat = map.unproject([px, py]);
          const interp = interpolateGridPoint(points, lngLat.lat, lngLat.lng);
          let val: number | null = null;
          if (layer === "temperature") val = interp.temp;
          else if (layer === "precipitation") val = interp.precip;
          else if (layer === "clouds") val = interp.cloud;
          else if (layer === "pressure") val = interp.pressure;
          else if (layer === "humidity") val = interp.humidity;
          else if (layer === "uv") val = interp.uv;
          if (val === null) continue;
          scalarGrid[r * cols + c] = val;
          const [cr, cg, cb, ca] = colorForLayer(layer, val);
          const idx = (r * cols + c) * 4;
          img.data[idx] = cr;
          img.data[idx + 1] = cg;
          img.data[idx + 2] = cb;
          img.data[idx + 3] = ca;
        }
      }
      offCtx.putImageData(img, 0, 0);

      // Smooth blurred composite (zero grid seams!)
      ctx.save();
      ctx.imageSmoothingEnabled = true;
      ctx.imageSmoothingQuality = "high";
      ctx.filter = "blur(10px)";
      ctx.drawImage(offscreen, 0, 0, w, h);
      ctx.restore();

      // Marching-squares isobar contour lines for Pressure (every 2 hPa)
      if (layer === "pressure") {
        ctx.save();
        ctx.strokeStyle = "rgba(226, 232, 240, 0.42)";
        ctx.lineWidth = 1.1;
        const cw = w / cols;
        const ch = h / rows;
        for (let iso = 996; iso <= 1028; iso += 2) {
          ctx.beginPath();
          for (let r = 0; r < rows - 1; r++) {
            for (let c = 0; c < cols - 1; c++) {
              const v0 = scalarGrid[r * cols + c];
              const v1 = scalarGrid[r * cols + c + 1];
              const v2 = scalarGrid[(r + 1) * cols + c + 1];
              const v3 = scalarGrid[(r + 1) * cols + c];
              if (Number.isNaN(v0) || Number.isNaN(v1) || Number.isNaN(v2) || Number.isNaN(v3)) continue;
              const pts: Array<[number, number]> = [];
              const x0 = (c + 0.5) * cw;
              const y0 = (r + 0.5) * ch;
              if ((v0 < iso) !== (v1 < iso)) pts.push([x0 + ((iso - v0) / (v1 - v0)) * cw, y0]);
              if ((v1 < iso) !== (v2 < iso)) pts.push([x0 + cw, y0 + ((iso - v1) / (v2 - v1)) * ch]);
              if ((v2 < iso) !== (v3 < iso)) pts.push([x0 + ((iso - v3) / (v2 - v3)) * cw, y0 + ch]);
              if ((v3 < iso) !== (v0 < iso)) pts.push([x0, y0 + ((iso - v0) / (v3 - v0)) * ch]);
              if (pts.length >= 2) {
                ctx.moveTo(pts[0][0], pts[0][1]);
                ctx.lineTo(pts[1][0], pts[1][1]);
              }
            }
          }
          ctx.stroke();
        }
        ctx.restore();
      }

      // Draw well-spaced non-overlapping pill badges at sampled grid nodes (min 76px apart)
      if (layer === "pressure" || layer === "temperature") {
        ctx.font = "500 11px 'IBM Plex Mono', monospace";
        ctx.textAlign = "center";
        const placed: Array<[number, number]> = [];
        for (const pt of points) {
          const val = layer === "pressure" ? pt.pressure_msl_hpa : pt.temperature_c;
          if (val === null) continue;
          const p = map.project([pt.lon, pt.lat]);
          if (p.x < 40 || p.x > w - 40 || p.y < 64 || p.y > h - 88) continue;
          if (placed.some(([ox, oy]) => Math.hypot(ox - p.x, oy - p.y) < 76)) continue;
          placed.push([p.x, p.y]);
          const text = layer === "pressure" ? `${Math.round(val)} hPa` : `${val.toFixed(1)}°`;
          const bw = layer === "pressure" ? 56 : 40;
          ctx.fillStyle = "rgba(9, 9, 11, 0.78)";
          ctx.strokeStyle = "rgba(255, 255, 255, 0.14)";
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.roundRect(p.x - bw / 2, p.y - 10, bw, 20, 6);
          ctx.fill();
          ctx.stroke();
          ctx.fillStyle = "#f4f4f5";
          ctx.fillText(text, p.x, p.y + 4);
        }
      }
    };

    let lastRenderKey = "";
    const tick = () => {
      syncCanvasSize();
      const w = canvas.clientWidth;
      const h = canvas.clientHeight;
      const layer = activeLayerRef.current;
      const frame = activeFrameRef.current;
      const points = frame?.points || [];

      if (layer === "wind" && points.length > 0) {
        if (particlesPausedRef.current) {
          ctx.clearRect(0, 0, w, h);
          // Draw static wind arrows at grid nodes when paused
          for (const pt of points) {
            if (pt.wind_speed_kmh === null || pt.wind_direction_deg === null) continue;
            const p = map.project([pt.lon, pt.lat]);
            if (p.x < 10 || p.x > w - 10 || p.y < 10 || p.y > h - 10) continue;
            const rad = ((pt.wind_direction_deg + 180) * Math.PI) / 180;
            const len = Math.min(22, 6 + pt.wind_speed_kmh * 0.45);
            ctx.strokeStyle = pt.wind_speed_kmh > 25 ? "#f59e0b" : "#60a5fa";
            ctx.lineWidth = 1.5;
            ctx.beginPath();
            ctx.moveTo(p.x, p.y);
            ctx.lineTo(p.x + Math.sin(rad) * len, p.y - Math.cos(rad) * len);
            ctx.stroke();
          }
        } else {
          ctx.fillStyle = "rgba(9, 9, 11, 0.14)";
          ctx.globalCompositeOperation = "destination-out";
          ctx.fillRect(0, 0, w, h);
          ctx.globalCompositeOperation = "source-over";

          for (const ptc of particles) {
            const px = ptc.x * w;
            const py = ptc.y * h;
            const lngLat = map.unproject([px, py]);
            const interp = interpolateGridPoint(points, lngLat.lat, lngLat.lng);
            const dx = interp.windU * 0.11;
            const dy = -interp.windV * 0.11;
            const nx = px + dx;
            const ny = py + dy;

            ctx.strokeStyle =
              interp.windSpeed > 32
                ? "rgba(245, 158, 11, 0.85)"
                : interp.windSpeed > 18
                  ? "rgba(96, 165, 250, 0.85)"
                  : "rgba(147, 197, 253, 0.68)";
            ctx.lineWidth = interp.windSpeed > 25 ? 1.6 : 1.15;
            ctx.beginPath();
            ctx.moveTo(px, py);
            ctx.lineTo(nx, ny);
            ctx.stroke();

            ptc.x = nx / Math.max(1, w);
            ptc.y = ny / Math.max(1, h);
            ptc.age += 1;
            if (ptc.age > 65 || ptc.x < 0 || ptc.x > 1 || ptc.y < 0 || ptc.y > 1) {
              ptc.x = Math.random();
              ptc.y = Math.random();
              ptc.age = 0;
            }
          }
        }
      } else {
        const key = `${layer}:${frame?.valid_at || ""}:${map.getCenter().toArray().join(",")}:${map.getZoom().toFixed(2)}`;
        if (key !== lastRenderKey) {
          lastRenderKey = key;
          ctx.clearRect(0, 0, w, h);
          drawStaticScalarField(w, h, layer, points);
        }
      }

      rafId = window.requestAnimationFrame(tick);
    };

    const handleMapMove = () => {
      lastRenderKey = "";
      if (activeLayerRef.current === "wind") {
        ctx.clearRect(0, 0, canvas.clientWidth, canvas.clientHeight);
      }
    };
    map.on("move", handleMapMove);
    rafId = window.requestAnimationFrame(tick);

    return () => {
      window.cancelAnimationFrame(rafId);
      map.off("move", handleMapMove);
    };
  }, []);

  // Debounced location search
  React.useEffect(() => {
    const q = searchQuery.trim();
    if (q.length < 2) {
      setSearchResults([]);
      return;
    }
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      setSearching(true);
      nexusApi
        .searchWeatherLocations(q, 7, controller.signal)
        .then((res) => {
          if (!controller.signal.aborted) setSearchResults(res.results || []);
        })
        .catch(() => {
          if (!controller.signal.aborted) setSearchResults([]);
        })
        .finally(() => {
          if (!controller.signal.aborted) setSearching(false);
        });
    }, 260);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [searchQuery]);

  // Multi-location comparison fetch when compareMode is toggled on
  React.useEffect(() => {
    if (!compareMode) return;
    const controller = new AbortController();
    Promise.all(
      pinned.slice(0, 4).map((loc) =>
        nexusApi
          .fetchWeatherInspect({ lat: loc.lat, lon: loc.lon, label: loc.name }, controller.signal)
          .then((res) => [loc.id, res] as const)
          .catch(() => null),
      ),
    ).then((entries) => {
      if (controller.signal.aborted) return;
      const next: Record<string, WeatherInspectResponse> = {};
      for (const e of entries) {
        if (e) next[e[0]] = e[1];
      }
      setCompareData(next);
    });
    return () => controller.abort();
  }, [compareMode, pinned]);

  const flyToLocation = (lat: number, lon: number, label: string, zoom = 9.5) => {
    setSelectedCoords({ lat, lon, label });
    setSearchResults([]);
    mapRef.current?.flyTo({ center: [lon, lat], zoom, duration: reducedMotion ? 0 : 900 });
  };

  const handleGeolocate = () => {
    if (!navigator.geolocation) {
      setErrorMsg("Browser geolocation is unavailable.");
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        flyToLocation(pos.coords.latitude, pos.coords.longitude, "My Current Location", 10.5);
      },
      () => {
        setErrorMsg("Location permission denied or unavailable.");
      },
      { timeout: 8000 },
    );
  };

  const toggleFullscreen = () => {
    const el = containerRef.current;
    if (!el) return;
    if (!document.fullscreenElement) {
      void el.requestFullscreen?.().then(() => setIsFullscreen(true)).catch(() => {});
    } else {
      void document.exitFullscreen?.().then(() => setIsFullscreen(false)).catch(() => {});
    }
  };

  const isPinnedCurrent = pinned.some(
    (p) => Math.abs(p.lat - selectedCoords.lat) < 0.01 && Math.abs(p.lon - selectedCoords.lon) < 0.01,
  );

  const togglePinCurrent = () => {
    if (isPinnedCurrent) {
      const next = pinned.filter(
        (p) => Math.abs(p.lat - selectedCoords.lat) >= 0.01 || Math.abs(p.lon - selectedCoords.lon) >= 0.01,
      );
      setPinned(next);
      savePinnedLocations(next);
    } else {
      const name = inspectData?.location?.name || selectedCoords.label;
      const next = [
        {
          id: `${selectedCoords.lat.toFixed(3)},${selectedCoords.lon.toFixed(3)}`,
          name,
          display: inspectData?.location?.display || selectedCoords.label,
          lat: selectedCoords.lat,
          lon: selectedCoords.lon,
        },
        ...pinned,
      ];
      setPinned(next);
      savePinnedLocations(next);
    }
  };

  const omProvider = inspectData?.providers?.open_meteo;
  const currentObs = omProvider?.current || null;
  const hourlyList = omProvider?.hourly || [];
  const layerMeta = LAYER_META[activeLayer];
  const activeRadarFrame = radarFrames[Math.min(radarFrameIdx, Math.max(0, radarFrames.length - 1))];

  return (
    <div ref={containerRef} className="flex h-full min-h-0 flex-1 flex-col overflow-hidden bg-[#09090b] text-[var(--text-primary)]">
      {/* Top Command Bar */}
      <header className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-b border-white/[0.08] bg-[#0c0d12]/95 px-4 py-2.5 sm:px-6">
        <div className="flex items-center gap-3">
          <div>
            <div className="flex items-center gap-2">
              <h1 className="font-editorial text-2xl leading-none tracking-tight text-[var(--text-primary)]">
                Atmospheric Intelligence
              </h1>
              <Badge variant="accent" className="font-mono text-[10px] uppercase">
                {activeLayer === "radar"
                  ? activeRadarFrame?.data_kind === "radar_nowcast"
                    ? "Radar Nowcast"
                    : "Radar Observed"
                  : activeFrame?.data_kind === "historical_analysis"
                    ? "Historical Analysis"
                    : activeFrame?.data_kind === "forecast"
                      ? "Model Forecast"
                      : "Model Current"}
              </Badge>
            </div>
            <p className="mt-1 font-mono text-[11px] text-[var(--text-muted)]">
              {activeLayer === "radar" && activeRadarFrame?.valid_at
                ? `RainViewer frame · ${activeRadarFrame.valid_at}`
                : activeFrame?.valid_at
                  ? `Valid ${activeFrame.valid_at} WIB · ${gridData?.attribution || "Open-Meteo"}`
                  : "Global Open-Meteo · Indonesia BMKG · RainViewer Radar"}
            </p>
          </div>
        </div>

        {/* Search & Quick Presets */}
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative w-60 sm:w-72">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
            <input
              type="search"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="City, region, or lat, lon..."
              aria-label="Search weather location"
              className="h-8 w-full rounded-lg border border-white/[0.1] bg-[#09090b] pr-3 pl-8 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-signal)] focus:outline-none"
            />
            {searchResults.length > 0 && (
              <div className="absolute top-full right-0 left-0 z-50 mt-1 overflow-hidden rounded-lg border border-white/[0.12] bg-[#0f1117] shadow-2xl">
                {searchResults.map((item, idx) => (
                  <button
                    key={`${item.name}-${idx}`}
                    type="button"
                    onClick={() => flyToLocation(item.latitude, item.longitude, item.display || item.name, 10)}
                    className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-xs hover:bg-white/[0.06]"
                  >
                    <span className="truncate font-medium text-[var(--text-primary)]">{item.display || item.name}</span>
                    <span className="shrink-0 font-mono text-[10px] text-[var(--text-muted)]">
                      {item.latitude.toFixed(2)}, {item.longitude.toFixed(2)}
                    </span>
                  </button>
                ))}
              </div>
            )}
            {searching && (
              <span className="absolute top-1/2 right-2.5 -translate-y-1/2 font-mono text-[10px] text-[var(--text-muted)]">
                ...
              </span>
            )}
          </div>

          <button
            type="button"
            onClick={() => mapRef.current?.flyTo({ center: [115.0, -2.5], zoom: 4.3, duration: 800 })}
            className="h-8 rounded-lg border border-white/[0.1] bg-[var(--surface-1)] px-2.5 text-xs text-[var(--text-secondary)] hover:border-[var(--accent-signal)]/50 hover:text-[var(--text-primary)]"
          >
            Indonesia
          </button>
          <button
            type="button"
            onClick={() => mapRef.current?.flyTo({ center: [20.0, 15.0], zoom: 1.8, duration: 800 })}
            className="inline-flex h-8 items-center gap-1 rounded-lg border border-white/[0.1] bg-[var(--surface-1)] px-2.5 text-xs text-[var(--text-secondary)] hover:border-[var(--accent-signal)]/50 hover:text-[var(--text-primary)]"
          >
            <Globe2 className="size-3.5" strokeWidth={1.5} />
            <span className="hidden sm:inline">Global</span>
          </button>
          <button
            type="button"
            onClick={handleGeolocate}
            title="Center on my location"
            aria-label="Center on my location"
            className="inline-flex size-8 items-center justify-center rounded-lg border border-white/[0.1] bg-[var(--surface-1)] text-[var(--text-secondary)] hover:border-[var(--accent-signal)]/50 hover:text-[var(--text-primary)]"
          >
            <Crosshair className="size-3.5" strokeWidth={1.5} />
          </button>
          <button
            type="button"
            onClick={toggleFullscreen}
            title={isFullscreen ? "Exit fullscreen" : "Fullscreen map"}
            aria-label="Toggle fullscreen"
            className="inline-flex size-8 items-center justify-center rounded-lg border border-white/[0.1] bg-[var(--surface-1)] text-[var(--text-secondary)] hover:border-[var(--accent-signal)]/50 hover:text-[var(--text-primary)]"
          >
            {isFullscreen ? <Minimize2 className="size-3.5" strokeWidth={1.5} /> : <Maximize2 className="size-3.5" strokeWidth={1.5} />}
          </button>
          <button
            type="button"
            onClick={() => setBasemapMode((m) => (m === "osm" ? "openfreemap" : "osm"))}
            title="Switch basemap tile provider"
            className="h-8 rounded-lg border border-white/[0.1] bg-[var(--surface-1)] px-2.5 font-mono text-[11px] text-[var(--text-secondary)] hover:border-[var(--accent-signal)]/50 hover:text-[var(--text-primary)]"
          >
            {basemapMode === "osm" ? "Map: OSM Dark" : "Map: Vector"}
          </button>
          <button
            type="button"
            onClick={() => setSidebarOpen((v) => !v)}
            className="h-8 rounded-lg border border-white/[0.1] bg-[var(--surface-1)] px-2.5 text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
          >
            {sidebarOpen ? "Hide Panel" : "Inspect"}
          </button>
        </div>
      </header>

      {errorMsg && (
        <div className="flex items-center justify-between border-b border-[var(--status-warning)]/30 bg-[var(--status-warning-bg)] px-4 py-1.5 text-xs text-[#fde047]">
          <span>{errorMsg}</span>
          <button type="button" onClick={() => setErrorMsg(null)} className="hover:text-white">
            <X className="size-3.5" />
          </button>
        </div>
      )}

      {/* Main Split Workspace */}
      <div className="relative flex min-h-0 flex-1 flex-col lg:flex-row">
        {/* Interactive Map Canvas */}
        <div className="relative min-h-[420px] flex-1 overflow-hidden bg-[#07080c] [&_.maplibregl-ctrl-group]:border [&_.maplibregl-ctrl-group]:border-white/[0.12] [&_.maplibregl-ctrl-group]:bg-[#0c0d12]/90 [&_.maplibregl-ctrl-group_button]:text-[#e4e4e7] [&_.maplibregl-ctrl-icon]:invert">
          <div ref={mapHostRef} className="absolute inset-0 h-full w-full" />
          <canvas
            ref={overlayCanvasRef}
            className="pointer-events-none absolute inset-0 h-full w-full"
          />

          {/* Floating Layer Selector */}
          <div className="absolute top-3 left-3 z-10 flex max-w-[calc(100%-24px)] flex-wrap gap-1.5 rounded-xl border border-white/[0.1] bg-[#0c0d12]/88 p-1.5 backdrop-blur-md">
            {(Object.keys(LAYER_META) as WeatherLayerId[]).map((id) => {
              const meta = LAYER_META[id];
              const Icon = meta.icon;
              const active = activeLayer === id;
              return (
                <button
                  key={id}
                  type="button"
                  onClick={() => setActiveLayer(id)}
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-medium transition-colors",
                    active
                      ? "bg-[var(--accent-muted)] text-[var(--accent-soft)] ring-1 ring-[var(--accent-signal)]/50"
                      : "text-[var(--text-secondary)] hover:bg-white/[0.05] hover:text-[var(--text-primary)]",
                  )}
                >
                  <Icon className="size-3.5" strokeWidth={1.6} />
                  <span>{meta.label}</span>
                </button>
              );
            })}
          </div>

          {/* Floating Legend & Motion Toggle */}
          <div className="absolute bottom-20 left-3 z-10 max-w-xs rounded-xl border border-white/[0.1] bg-[#0c0d12]/88 p-3 backdrop-blur-md">
            <div className="flex items-center justify-between gap-3">
              <span className="text-xs font-semibold text-[var(--text-primary)]">
                {layerMeta.label} ({layerMeta.unit})
              </span>
              {activeLayer === "wind" && (
                <button
                  type="button"
                  onClick={() => setParticlesPaused((p) => !p)}
                  className="rounded border border-white/[0.12] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-secondary)] hover:text-white"
                >
                  {particlesPaused ? "Resume Flow" : "Pause Flow"}
                </button>
              )}
            </div>
            <div className="mt-1.5 h-2 w-full rounded-full" style={{ background: layerMeta.gradient }} />
            <div className="mt-1 flex justify-between font-mono text-[10px] text-[var(--text-muted)]">
              <span>{layerMeta.minLabel}</span>
              <span>{layerMeta.maxLabel}</span>
            </div>
            <p className="mt-1 text-[11px] text-[var(--text-muted)]">{layerMeta.description}</p>
          </div>

          {/* Bottom Timeline & Playback Control */}
          <div className="absolute right-3 bottom-3 left-3 z-10 flex flex-wrap items-center gap-3 rounded-xl border border-white/[0.1] bg-[#0c0d12]/90 px-3.5 py-2.5 backdrop-blur-md">
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={() => setPlaying((p) => !p)}
                aria-label={playing ? "Pause timeline" : "Play timeline"}
                className="inline-flex size-8 items-center justify-center rounded-lg border border-[var(--accent-signal)]/40 bg-[var(--accent-muted)] text-[var(--accent-soft)] hover:bg-[var(--accent-signal)]/25"
              >
                {playing ? <Pause className="size-3.5" /> : <Play className="size-3.5" />}
              </button>
              <button
                type="button"
                onClick={() => setPlaybackSpeed((s) => (s === 1 ? 2 : 1))}
                className="h-8 rounded-lg border border-white/[0.1] px-2 font-mono text-[11px] text-[var(--text-secondary)] hover:text-white"
              >
                {playbackSpeed}x
              </button>
              <button
                type="button"
                onClick={() => {
                  setPlaying(false);
                  setForecastOffset(0);
                  if (radarData?.radar_past?.length) {
                    setRadarFrameIdx(radarData.radar_past.length - 1);
                  }
                }}
                title="Jump to current time"
                className="inline-flex h-8 items-center gap-1 rounded-lg border border-white/[0.1] px-2.5 text-xs text-[var(--text-secondary)] hover:text-white"
              >
                <RotateCcw className="size-3" />
                <span>Now</span>
              </button>
            </div>

            {activeLayer === "radar" && radarFrames.length > 0 ? (
              <div className="flex min-w-[200px] flex-1 items-center gap-3">
                <input
                  type="range"
                  min={0}
                  max={radarFrames.length - 1}
                  step={1}
                  value={radarFrameIdx}
                  onChange={(e) => {
                    setPlaying(false);
                    setRadarFrameIdx(Number(e.target.value));
                  }}
                  aria-label="Radar playback frame"
                  className="h-1.5 flex-1 accent-[var(--accent-signal)]"
                />
                <span className="shrink-0 font-mono text-xs text-[var(--text-primary)]">
                  {activeRadarFrame?.valid_at?.slice(11, 16) || "Live"} WIB
                </span>
              </div>
            ) : (
              <div className="flex min-w-[200px] flex-1 items-center gap-3">
                <span className="font-mono text-[10px] text-[var(--text-muted)]">-24h</span>
                <input
                  type="range"
                  min={-24}
                  max={48}
                  step={3}
                  value={forecastOffset}
                  onChange={(e) => {
                    setPlaying(false);
                    setForecastOffset(Number(e.target.value));
                  }}
                  aria-label="Forecast timeline hour offset"
                  className="h-1.5 flex-1 accent-[var(--accent-signal)]"
                />
                <span className="font-mono text-[10px] text-[var(--text-muted)]">+48h</span>
                <span className="min-w-[68px] text-right font-mono text-xs font-medium text-[var(--accent-soft)]">
                  {formatOffsetLabel(forecastOffset)}
                </span>
              </div>
            )}

            <button
              type="button"
              onClick={() => loadViewportGrid(true)}
              disabled={gridLoading}
              title="Refresh atmospheric data"
              className="inline-flex h-8 items-center gap-1 rounded-lg border border-white/[0.1] px-2.5 text-xs text-[var(--text-secondary)] hover:text-white disabled:opacity-50"
            >
              <RefreshCw className={cn("size-3.5", gridLoading && "animate-spin")} />
              <span className="hidden sm:inline">Refresh</span>
            </button>
          </div>
        </div>

        {/* Right Inspection & Intelligence Sidebar */}
        {sidebarOpen && (
          <aside className="flex min-h-0 w-full shrink-0 flex-col overflow-hidden border-t border-white/[0.08] bg-[#0c0d12] lg:w-[370px] lg:border-t-0 lg:border-l">
            <ScrollArea className="h-full flex-1">
              <div className="min-w-0 space-y-5 p-4">
                {/* Active Alerts */}
                {alertsData.length > 0 && (
                  <section className="space-y-2">
                    <div className="flex items-center justify-between">
                      <h2 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-[#fbbf24]">
                        <AlertTriangle className="size-3.5" />
                        <span>Active Weather Alerts ({alertsData.length})</span>
                      </h2>
                    </div>
                    <div className="space-y-2">
                      {alertsData.slice(0, 3).map((al) => (
                        <div
                          key={al.alert_key}
                          className="rounded-xl border border-amber-500/30 bg-amber-500/[0.06] p-3 text-xs"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-semibold text-amber-200">{al.title}</span>
                            <Badge variant="accent" className="text-[10px] uppercase">
                              {al.source}
                            </Badge>
                          </div>
                          <p className="mt-1 text-[11px] leading-relaxed text-[var(--text-secondary)]">
                            {al.summary}
                          </p>
                        </div>
                      ))}
                    </div>
                  </section>
                )}

                {/* Pinned Locations & Comparison Toggle */}
                <section className="space-y-2">
                  <div className="flex items-center justify-between">
                    <h2 className="text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                      Saved Locations
                    </h2>
                    <button
                      type="button"
                      onClick={() => setCompareMode((m) => !m)}
                      className={cn(
                        "rounded-md border px-2 py-0.5 text-[11px] transition-colors",
                        compareMode
                          ? "border-[var(--accent-signal)]/50 bg-[var(--accent-muted)] text-[var(--accent-soft)]"
                          : "border-white/[0.1] text-[var(--text-secondary)] hover:text-white",
                      )}
                    >
                      {compareMode ? "Close Compare" : "Compare"}
                    </button>
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {pinned.map((loc) => (
                      <button
                        key={loc.id}
                        type="button"
                        onClick={() => flyToLocation(loc.lat, loc.lon, loc.display, 10.5)}
                        className={cn(
                          "inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs transition-colors",
                          Math.abs(loc.lat - selectedCoords.lat) < 0.01 &&
                            Math.abs(loc.lon - selectedCoords.lon) < 0.01
                            ? "border-[var(--accent-signal)]/55 bg-[var(--accent-muted)] text-[var(--accent-soft)]"
                            : "border-white/[0.1] bg-[var(--surface-1)] text-[var(--text-secondary)] hover:text-white",
                        )}
                      >
                        <MapPin className="size-3" />
                        <span>{loc.name}</span>
                      </button>
                    ))}
                  </div>

                  {compareMode && (
                    <div className="mt-2 overflow-x-auto rounded-xl border border-white/[0.08] bg-[var(--surface-1)] p-2.5">
                      <table className="w-full text-left text-[11px]">
                        <thead>
                          <tr className="border-b border-white/[0.08] text-[var(--text-muted)]">
                            <th className="py-1 pr-2">Location</th>
                            <th className="py-1 pr-2">Temp</th>
                            <th className="py-1 pr-2">Wind</th>
                            <th className="py-1">Rain</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-white/[0.05] font-mono">
                          {pinned.slice(0, 4).map((loc) => {
                            const cur = compareData[loc.id]?.providers?.open_meteo?.current;
                            return (
                              <tr key={loc.id}>
                                <td className="py-1.5 pr-2 font-sans text-[var(--text-primary)]">{loc.name}</td>
                                <td className="py-1.5 pr-2">{cur?.temperature_c != null ? `${cur.temperature_c}°C` : "—"}</td>
                                <td className="py-1.5 pr-2">{cur?.wind_speed_kmh != null ? `${cur.wind_speed_kmh} km/h` : "—"}</td>
                                <td className="py-1.5">{cur?.precipitation_mm != null ? `${cur.precipitation_mm} mm` : "—"}</td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  )}
                </section>

                {/* Location Inspection Card */}
                <section className="space-y-3 rounded-2xl border border-white/[0.09] bg-[var(--surface-1)] p-4">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <h2 className="font-editorial text-xl leading-tight text-[var(--text-primary)]">
                        {inspectData?.location?.name || selectedCoords.label}
                      </h2>
                      <p className="mt-0.5 font-mono text-[11px] text-[var(--text-muted)]">
                        {selectedCoords.lat.toFixed(3)}°, {selectedCoords.lon.toFixed(3)}°
                        {inspectData?.in_indonesia ? " · Indonesia (Open-Meteo + BMKG)" : " · Global (Open-Meteo)"}
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={togglePinCurrent}
                      title={isPinnedCurrent ? "Unpin location" : "Pin location"}
                      className={cn(
                        "inline-flex size-8 shrink-0 items-center justify-center rounded-lg border transition-colors",
                        isPinnedCurrent
                          ? "border-[var(--accent-signal)]/50 bg-[var(--accent-muted)] text-[var(--accent-soft)]"
                          : "border-white/[0.1] text-[var(--text-secondary)] hover:text-white",
                      )}
                    >
                      <Pin className="size-3.5" />
                    </button>
                  </div>

                  {inspectLoading ? (
                    <div className="space-y-2 py-4">
                      <div className="h-8 w-28 animate-pulse rounded bg-white/[0.06]" />
                      <div className="h-4 w-48 animate-pulse rounded bg-white/[0.04]" />
                    </div>
                  ) : currentObs ? (
                    <>
                      <div className="flex items-baseline justify-between">
                        <div className="flex items-baseline gap-2">
                          <span className="font-mono text-3xl font-semibold text-[var(--text-primary)]">
                            {currentObs.temperature_c ?? "—"}°C
                          </span>
                          <span className="text-xs text-[var(--text-secondary)]">
                            Feels {currentObs.apparent_temperature_c ?? "—"}°C
                          </span>
                        </div>
                        <span className="text-xs font-medium text-[var(--accent-soft)]">
                          {currentObs.condition || "Model Analysis"}
                        </span>
                      </div>

                      <div className="grid grid-cols-2 gap-2 pt-1 text-xs">
                        <div className="rounded-lg border border-white/[0.06] bg-[#09090b]/70 p-2.5">
                          <div className="flex items-center gap-1 text-[10px] text-[var(--text-muted)]">
                            <Wind className="size-3" />
                            <span>Wind / Gusts</span>
                          </div>
                          <div className="mt-1 font-mono text-xs text-[var(--text-primary)]">
                            {currentObs.wind_speed_kmh ?? "—"} / {currentObs.wind_gusts_kmh ?? "—"} km/h
                          </div>
                          <div className="font-mono text-[10px] text-[var(--text-muted)]">
                            {formatCompassDir(currentObs.wind_direction_deg)}
                          </div>
                        </div>

                        <div className="rounded-lg border border-white/[0.06] bg-[#09090b]/70 p-2.5">
                          <div className="flex items-center gap-1 text-[10px] text-[var(--text-muted)]">
                            <Droplets className="size-3" />
                            <span>Humidity / Dew</span>
                          </div>
                          <div className="mt-1 font-mono text-xs text-[var(--text-primary)]">
                            {currentObs.humidity_pct ?? "—"}%
                          </div>
                          <div className="font-mono text-[10px] text-[var(--text-muted)]">
                            Dew {currentObs.dew_point_c ?? "—"}°C
                          </div>
                        </div>

                        <div className="rounded-lg border border-white/[0.06] bg-[#09090b]/70 p-2.5">
                          <div className="flex items-center gap-1 text-[10px] text-[var(--text-muted)]">
                            <Gauge className="size-3" />
                            <span>Pressure / Cloud</span>
                          </div>
                          <div className="mt-1 font-mono text-xs text-[var(--text-primary)]">
                            {currentObs.pressure_msl_hpa ?? "—"} hPa
                          </div>
                          <div className="font-mono text-[10px] text-[var(--text-muted)]">
                            Cloud {currentObs.cloud_cover_pct ?? "—"}%
                          </div>
                        </div>

                        <div className="rounded-lg border border-white/[0.06] bg-[#09090b]/70 p-2.5">
                          <div className="flex items-center gap-1 text-[10px] text-[var(--text-muted)]">
                            <Eye className="size-3" />
                            <span>UV / Visibility</span>
                          </div>
                          <div className="mt-1 font-mono text-xs text-[var(--text-primary)]">
                            UV {currentObs.uv_index ?? "—"}
                          </div>
                          <div className="font-mono text-[10px] text-[var(--text-muted)]">
                            {currentObs.visibility_m != null
                              ? `${(Number(currentObs.visibility_m) / 1000).toFixed(1)} km`
                              : "—"}
                          </div>
                        </div>
                      </div>

                      <p className="font-mono text-[10px] text-[var(--text-muted)]">
                        {omProvider?.source || "Open-Meteo"} · {omProvider?.source_status || "live"} ·{" "}
                        {currentObs.valid_at || ""}
                      </p>

                      {onAskFriday && (
                        <button
                          type="button"
                          onClick={() =>
                            onAskFriday(
                              `Analisa kondisi cuaca & risiko hujan 24 jam ke depan untuk ${inspectData?.location?.display || selectedCoords.label} (${selectedCoords.lat.toFixed(3)}, ${selectedCoords.lon.toFixed(3)}).`,
                            )
                          }
                          className="inline-flex w-full items-center justify-center gap-1.5 rounded-xl border border-[var(--accent-signal)]/45 bg-[var(--accent-muted)] px-3 py-2 text-xs font-medium text-[var(--accent-soft)] hover:bg-[var(--accent-signal)]/20"
                        >
                          <Sparkles className="size-3.5" />
                          <span>Ask Friday to analyze this location</span>
                        </button>
                      )}
                    </>
                  ) : (
                    <div className="space-y-2 py-2">
                      <p className="text-xs text-[var(--text-muted)]">
                        {omProvider?.error || inspectData?.error || "Click any point on the map to inspect atmospheric conditions."}
                      </p>
                      <button
                        type="button"
                        onClick={() => setInspectNonce((n) => n + 1)}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.12] bg-[#09090b] px-2.5 py-1 text-xs text-[var(--text-secondary)] hover:text-white"
                      >
                        <RefreshCw className="size-3" />
                        <span>Retry Inspection</span>
                      </button>
                    </div>
                  )}
                </section>

                {/* Next Hours Forecast Strip */}
                {hourlyList.length > 0 && (
                  <section className="space-y-2">
                    <h2 className="text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                      Hourly Model Timeline
                    </h2>
                    <div className="space-y-1.5">
                      {hourlyList.slice(0, 12).map((hr, idx) => (
                        <div
                          key={`${hr.valid_at}-${idx}`}
                          className="flex items-center justify-between rounded-lg border border-white/[0.06] bg-[var(--surface-1)] px-3 py-1.5 text-xs"
                        >
                          <div className="flex items-center gap-2">
                            <span className="font-mono text-[11px] text-[var(--text-secondary)]">
                              {String(hr.valid_at || "").slice(11, 16)}
                            </span>
                            <span className="text-[11px] text-[var(--text-muted)]">
                              {hr.condition || "—"}
                            </span>
                          </div>
                          <div className="flex items-center gap-3 font-mono text-[11px]">
                            <span className="text-[#38bdf8]">
                              {hr.precipitation_probability_pct != null ? `${hr.precipitation_probability_pct}%` : "—"}
                            </span>
                            <span className="text-[var(--text-primary)]">
                              {hr.temperature_c != null ? `${hr.temperature_c}°` : "—"}
                            </span>
                          </div>
                        </div>
                      ))}
                    </div>
                  </section>
                )}
              </div>
            </ScrollArea>
          </aside>
        )}
      </div>
    </div>
  );
}

export default WeatherCenterView;
