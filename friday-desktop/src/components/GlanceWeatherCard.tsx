import * as React from "react";
import {
  AlertTriangle,
  Check,
  ChevronDown,
  Droplets,
  Edit2,
  MapPin,
  Plus,
  RefreshCw,
  Search,
  Settings2,
  Star,
  Thermometer,
  Trash2,
  Wind,
  X,
} from "lucide-react";
import type { GeocodedLocationCandidate, SavedWeatherLocation } from "../types";
import type { ParsedWeatherBrief, WeatherIconKind } from "../lib/weatherFormat";
import {
  addWeatherLocation,
  candidateToLocationInput,
  formatShortDistrict,
  removeWeatherLocation,
  setPrimaryWeatherLocation,
  updateWeatherLocation,
} from "../lib/weatherLocations";
import { searchWeatherLocations } from "../lib/weatherService";

function WeatherGlyph({ kind, size = 18 }: { kind: WeatherIconKind; size?: number }) {
  if (kind === "sunny") {
    return (
      <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="12" cy="12" r="6.5" fill="#eab308" />
      </svg>
    );
  }
  if (kind === "night") {
    return (
      <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
        <path d="M15.6 4.6A8 8 0 1 0 19.4 15.6 6.5 6.5 0 0 1 15.6 4.6Z" fill="#cbd5e1" />
      </svg>
    );
  }
  if (kind === "night-cloudy") {
    return (
      <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
        <path d="M16.5 4.8a5.2 5.2 0 1 0 3.3 8.8A4.2 4.2 0 0 1 16.5 4.8Z" fill="#94a3b8" />
        <path d="M6.5 19h10.2a3.3 3.3 0 0 0 .3-6.6 4.5 4.5 0 0 0-8.6-.9A3.1 3.1 0 0 0 6.5 19Z" fill="#e2e8f0" />
      </svg>
    );
  }
  if (kind === "partly") {
    return (
      <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="15" cy="9" r="4.8" fill="#eab308" />
        <path d="M6 19.2h10.4a3.4 3.4 0 0 0 .3-6.8 4.6 4.6 0 0 0-8.8-.9 3.2 3.2 0 0 0-1.9 7.7Z" fill="#e2e8f0" />
      </svg>
    );
  }
  if (kind === "rain" || kind === "heavy-rain" || kind === "thunder") {
    return (
      <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
        <path
          d="M6 15.2h11a3.2 3.2 0 0 0 .2-6.4 4.4 4.4 0 0 0-8.4-.9A3 3 0 0 0 6 15.2Z"
          fill={kind === "thunder" ? "#cbd5e1" : "#dbe2ec"}
        />
        {kind === "thunder" ? (
          <path d="M12.6 15.5 10 20h2.2l-.8 3 3.6-4.8h-2.3l1.2-2.7Z" fill="#eab308" />
        ) : (
          <>
            <line x1="9" y1="17" x2="8" y2="20" stroke="#60a5fa" strokeWidth="1.8" strokeLinecap="round" />
            <line x1="13" y1="17" x2="12" y2="20" stroke="#60a5fa" strokeWidth="1.8" strokeLinecap="round" />
            {kind === "heavy-rain" && (
              <line x1="17" y1="17" x2="16" y2="20" stroke="#60a5fa" strokeWidth="1.8" strokeLinecap="round" />
            )}
          </>
        )}
      </svg>
    );
  }
  if (kind === "snow") {
    return (
      <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
        <path d="M6 15.2h11a3.2 3.2 0 0 0 .2-6.4 4.4 4.4 0 0 0-8.4-.9A3 3 0 0 0 6 15.2Z" fill="#e2e8f0" />
        <circle cx="9.2" cy="19" r="1.2" fill="#93c5fd" />
        <circle cx="13.5" cy="20" r="1.2" fill="#93c5fd" />
        <circle cx="16.8" cy="18.6" r="1.1" fill="#93c5fd" />
      </svg>
    );
  }
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <path d="M5.8 17.6h11.6a3.6 3.6 0 0 0 .3-7.2 4.8 4.8 0 0 0-9.2-.9 3.3 3.3 0 0 0-2.7 8.1Z" fill="#e2e8f0" />
    </svg>
  );
}

type OverlayMode = "closed" | "switcher" | "manage" | "add" | "edit" | "alerts";

export interface GlanceWeatherCardProps {
  data: ParsedWeatherBrief | null;
  locations: SavedWeatherLocation[];
  activeLocation: SavedWeatherLocation;
  rememberLastSelection: boolean;
  cachedTempsById?: Record<string, number>;
  loading?: boolean;
  errorText?: string | null;
  aoiBaseUrl?: string;
  reducedMotion: boolean;
  onRefresh: () => void;
  onSelectLocation: (locationId: string) => void;
  onSaveLocations: (nextLocations: SavedWeatherLocation[], selectId?: string) => void;
  onToggleRememberLast: (remember: boolean) => void;
}

export const GlanceWeatherCard = React.memo(function GlanceWeatherCard({
  data,
  locations,
  activeLocation,
  rememberLastSelection,
  cachedTempsById = {},
  loading = false,
  errorText = null,
  aoiBaseUrl,
  reducedMotion,
  onRefresh,
  onSelectLocation,
  onSaveLocations,
  onToggleRememberLast,
}: GlanceWeatherCardProps) {
  const [selectedDayKey, setSelectedDayKey] = React.useState<string | null>(null);
  const [overlayMode, setOverlayMode] = React.useState<OverlayMode>("closed");
  const [editingId, setEditingId] = React.useState<string | null>(null);
  const [searchQuery, setSearchQuery] = React.useState("");
  const [searching, setSearching] = React.useState(false);
  const [searchResults, setSearchResults] = React.useState<GeocodedLocationCandidate[]>([]);
  const [pickedCandidate, setPickedCandidate] = React.useState<GeocodedLocationCandidate | null>(null);
  const [formLabel, setFormLabel] = React.useState("");
  const [formSubtitle, setFormSubtitle] = React.useState("");
  const [formAddress, setFormAddress] = React.useState("");
  const [formLat, setFormLat] = React.useState<number | null>(null);
  const [formLon, setFormLon] = React.useState<number | null>(null);
  const [formTz, setFormTz] = React.useState<string | undefined>(undefined);
  const [formPrimary, setFormPrimary] = React.useState(false);
  const [formError, setFormError] = React.useState<string | null>(null);
  const hourScrollRef = React.useRef<HTMLDivElement | null>(null);

  // Reset day drill-down when switching location so stale day detail never lingers
  React.useEffect(() => {
    setSelectedDayKey(null);
  }, [activeLocation.id]);

  const handleHourWheel = React.useCallback((e: React.WheelEvent<HTMLDivElement>) => {
    const el = hourScrollRef.current;
    if (!el || Math.abs(e.deltaY) <= Math.abs(e.deltaX)) return;
    if (el.scrollWidth <= el.clientWidth) return;
    el.scrollLeft += e.deltaY;
  }, []);

  // Single source of truth: ignore any brief whose locationId doesn't match activeLocation
  const safeData =
    data && (!data.locationId || data.locationId === activeLocation.id) ? data : null;

  const icon = safeData?.icon ?? "partly";
  const hourly = safeData?.hourly ?? [];
  const daily = safeData?.daily ?? [];
  const alerts = safeData?.alerts ?? [];
  const selectedDay = selectedDayKey
    ? daily.find((d) => d.dateKey === selectedDayKey) ?? null
    : null;

  const rangeMin = daily.length > 0 ? Math.min(...daily.map((d) => d.low)) : 0;
  const rangeMax = daily.length > 0 ? Math.max(...daily.map((d) => d.high)) : 1;
  const rangeSpan = Math.max(1, rangeMax - rangeMin);

  // Calibrated temperature curve (minimum 6°C visual span prevents exaggerating 1–2° ripples)
  const sparkData = React.useMemo(() => {
    if (hourly.length < 2) return null;
    const rawMin = Math.min(...hourly.map((h) => h.temp));
    const rawMax = Math.max(...hourly.map((h) => h.temp));
    const mid = (rawMin + rawMax) / 2;
    const span = Math.max(6, rawMax - rawMin);
    const minT = mid - span / 2;
    const colW = 42;
    const totalW = hourly.length * colW;
    const padY = 6;
    const h = 28;
    const pts = hourly.map((p, i) => {
      const x = i * colW + colW / 2;
      const y = h - padY - ((p.temp - minT) / span) * (h - padY * 2);
      return { x, y, isNow: p.isNow };
    });
    // Smooth quadratic curve through midpoints
    let d = `M ${pts[0].x.toFixed(1)} ${pts[0].y.toFixed(1)}`;
    for (let i = 1; i < pts.length; i += 1) {
      const prev = pts[i - 1];
      const cur = pts[i];
      const mx = ((prev.x + cur.x) / 2).toFixed(1);
      const my = ((prev.y + cur.y) / 2).toFixed(1);
      d += ` Q ${prev.x.toFixed(1)} ${prev.y.toFixed(1)} ${mx} ${my}`;
    }
    const last = pts[pts.length - 1];
    d += ` L ${last.x.toFixed(1)} ${last.y.toFixed(1)}`;
    return { totalW, h, d, pts };
  }, [hourly]);

  const windText =
    safeData?.windKmh !== undefined
      ? `${Math.round(safeData.windKmh)} km/h${safeData.windCompass ? ` ${safeData.windCompass}` : ""}`
      : "—";

  const openAddForm = () => {
    setEditingId(null);
    setSearchQuery("");
    setSearchResults([]);
    setPickedCandidate(null);
    setFormLabel("");
    setFormSubtitle("");
    setFormAddress("");
    setFormLat(null);
    setFormLon(null);
    setFormTz(undefined);
    setFormPrimary(false);
    setFormError(null);
    setOverlayMode("add");
  };

  const openEditForm = (loc: SavedWeatherLocation) => {
    setEditingId(loc.id);
    setSearchQuery("");
    setSearchResults([]);
    setPickedCandidate(null);
    setFormLabel(loc.label);
    setFormSubtitle(loc.subtitle);
    setFormAddress(loc.address);
    setFormLat(loc.latitude);
    setFormLon(loc.longitude);
    setFormTz(loc.timezone);
    setFormPrimary(loc.isPrimary);
    setFormError(null);
    setOverlayMode("edit");
  };

  const runSearch = async () => {
    const q = searchQuery.trim();
    if (!q) return;
    setSearching(true);
    setFormError(null);
    try {
      const list = await searchWeatherLocations(q, aoiBaseUrl);
      setSearchResults(list);
      if (list.length === 0) {
        setFormError("No matching places found. Try a district, city, or lat, lon.");
      }
    } catch {
      setFormError("Location search failed. Check network and retry.");
    } finally {
      setSearching(false);
    }
  };

  const handlePickCandidate = (cand: GeocodedLocationCandidate) => {
    setPickedCandidate(cand);
    if (!formLabel.trim()) setFormLabel(cand.name);
    setFormSubtitle(cand.subtitle || cand.name);
    setFormAddress(cand.display || cand.subtitle || cand.name);
    setFormLat(cand.latitude);
    setFormLon(cand.longitude);
    setFormTz(cand.timezone);
    setFormError(null);
  };

  const handleSaveForm = (e: React.FormEvent) => {
    e.preventDefault();
    if (overlayMode === "add") {
      if (formLat === null || formLon === null) {
        setFormError("Search and choose a place so coordinates are verified.");
        return;
      }
      const input = pickedCandidate
        ? candidateToLocationInput(pickedCandidate, formLabel, formPrimary)
        : {
            label: formLabel,
            subtitle: formSubtitle || formLabel,
            address: formAddress || formSubtitle || formLabel,
            latitude: formLat,
            longitude: formLon,
            timezone: formTz,
            setPrimary: formPrimary,
          };
      const res = addWeatherLocation(locations, {
        ...input,
        label: formLabel.trim() || input.label,
        subtitle: formSubtitle.trim() || input.subtitle,
        address: formAddress.trim() || input.address,
        setPrimary: formPrimary,
      });
      if (!res.ok) {
        setFormError(res.error || "Could not add location.");
        return;
      }
      onSaveLocations(res.locations, res.added?.id);
      setOverlayMode("closed");
      return;
    }

    if (overlayMode === "edit" && editingId) {
      const res = updateWeatherLocation(locations, editingId, {
        label: formLabel,
        subtitle: formSubtitle,
        address: formAddress,
        ...(formLat !== null && formLon !== null ? { latitude: formLat, longitude: formLon } : {}),
        ...(formTz ? { timezone: formTz } : {}),
        ...(formPrimary ? { isPrimary: true } : {}),
      });
      if (!res.ok) {
        setFormError(res.error || "Could not update location.");
        return;
      }
      onSaveLocations(res.locations, editingId);
      setOverlayMode("manage");
    }
  };

  const handleSetPrimary = (id: string) => {
    const next = setPrimaryWeatherLocation(locations, id);
    onSaveLocations(next);
    setFormError(null);
  };

  const handleRemoveLocation = (id: string) => {
    const res = removeWeatherLocation(locations, id);
    if (!res.ok) {
      setFormError(res.error || "Cannot remove this location.");
      return;
    }
    setFormError(null);
    const nextSelect = activeLocation.id === id ? res.locations.find((l) => l.isPrimary)?.id : undefined;
    onSaveLocations(res.locations, nextSelect);
  };

  const freshnessStatus = loading
    ? "Updating…"
    : safeData?.offline
      ? "Offline"
      : safeData?.stale
        ? `Cached${safeData.updatedLabel ? ` ${safeData.updatedLabel}` : ""}`
        : safeData?.updatedLabel
          ? `Live ${safeData.updatedLabel}`
          : errorText
            ? "Unavailable"
            : "Ready";

  const freshnessTone = loading
    ? "updating"
    : safeData?.offline || (!safeData && errorText)
      ? "offline"
      : safeData?.stale
        ? "cached"
        : "live";

  const isSwitchingWithoutCache = loading && !safeData;
  const totalNextPrecipMm = hourly.reduce((acc, h) => acc + (h.precipMm ?? 0), 0);

  return (
    <div className={`fd-gw-root ${reducedMotion ? "reduced-motion" : ""}`} data-location-id={activeLocation.id}>
      {/* Compact Header: Location Selector, Official Alerts, Freshness & Refresh */}
      <div className="fd-gw-topbar">
        <div className="fd-gw-topbar-left">
          <button
            type="button"
            className={`fd-gw-loc-trigger ${overlayMode !== "closed" && overlayMode !== "alerts" ? "open" : ""}`}
            onClick={() =>
              setOverlayMode((cur) => (cur === "closed" || cur === "alerts" ? "switcher" : "closed"))
            }
            aria-expanded={overlayMode === "switcher" || overlayMode === "manage"}
            aria-label={`Weather location: ${activeLocation.label}. Click to switch or manage locations.`}
          >
            <MapPin size={11} className="fd-gw-loc-pin" />
            <span className="fd-gw-loc-label">{activeLocation.label}</span>
            {activeLocation.isPrimary && <span className="fd-gw-primary-tag">Primary</span>}
            <span className="fd-gw-loc-sep" aria-hidden="true">·</span>
            <span className="fd-gw-loc-sub">{formatShortDistrict(activeLocation)}</span>
            <ChevronDown size={11} className="fd-gw-loc-caret" />
          </button>

          {alerts.length > 0 && (
            <button
              type="button"
              className={`fd-gw-alert-pill sev-${alerts[0].severity}`}
              onClick={() => setOverlayMode((cur) => (cur === "alerts" ? "closed" : "alerts"))}
              title={alerts[0].title}
            >
              <AlertTriangle size={10} />
              <span className="fd-truncate">{alerts[0].title}</span>
            </button>
          )}
        </div>

        <div className="fd-gw-topbar-right">
          {safeData?.localClockLabel && (
            <span className="fd-gw-tz-badge" title={`Local time in ${safeData.timezone}`}>
              {safeData.localClockLabel}
            </span>
          )}
          <span
            className={`fd-gw-fresh-pill tone-${freshnessTone}`}
            title={
              safeData?.providerSource
                ? `Source: ${safeData.providerSource}${safeData.timezone ? ` · ${safeData.timezone}` : ""}`
                : undefined
            }
          >
            <span className="fd-gw-fresh-dot" aria-hidden="true" />
            {freshnessStatus}
          </span>
          <button
            type="button"
            className={`fd-gw-refresh-btn ${loading ? "spinning" : ""}`}
            onClick={onRefresh}
            disabled={loading}
            title={safeData?.updatedLabel ? `Refresh (updated ${safeData.updatedLabel})` : "Refresh weather"}
            aria-label="Refresh weather"
          >
            <RefreshCw size={11} />
          </button>
        </div>
      </div>

      {/* Overlay Views: Location Switcher / Manager / Add-Edit / Official Alerts */}
      {overlayMode !== "closed" ? (
        <div className="fd-gw-overlay" role="region" aria-label="Weather location panel">
          {overlayMode === "alerts" && (
            <div className="fd-gw-ov-wrap">
              <div className="fd-gw-ov-head">
                <span className="fd-gw-ov-title">OFFICIAL WEATHER ALERTS</span>
                <button type="button" className="fd-gw-ov-close" onClick={() => setOverlayMode("closed")} aria-label="Close alerts">
                  <X size={12} />
                </button>
              </div>
              <div className="fd-gw-ov-list">
                {alerts.map((al) => (
                  <div key={al.id} className={`fd-gw-alert-card sev-${al.severity}`}>
                    <div className="fd-row-between">
                      <strong className="fd-gw-alert-title">{al.title}</strong>
                      <span className="fd-gw-alert-src">{al.source}</span>
                    </div>
                    {al.summary && <p className="fd-gw-alert-body">{al.summary}</p>}
                    {al.areas && <div className="fd-gw-alert-meta">Area: {al.areas}</div>}
                  </div>
                ))}
              </div>
            </div>
          )}

          {overlayMode === "switcher" && (
            <div className="fd-gw-ov-wrap">
              <div className="fd-gw-ov-head">
                <span className="fd-gw-ov-title">WEATHER LOCATION</span>
                <div className="fd-row-gap" style={{ gap: 6 }}>
                  <button
                    type="button"
                    className="fd-gw-ov-btn"
                    onClick={() => {
                      setFormError(null);
                      setOverlayMode("manage");
                    }}
                  >
                    <Settings2 size={10} /> Manage
                  </button>
                  <button
                    type="button"
                    className="fd-gw-ov-close"
                    onClick={() => setOverlayMode("closed")}
                    aria-label="Close location selector"
                  >
                    <X size={12} />
                  </button>
                </div>
              </div>

              <div className="fd-gw-ov-list" role="listbox" aria-label="Saved weather locations">
                {locations.map((loc) => {
                  const isActive = loc.id === activeLocation.id;
                  const cachedTemp = cachedTempsById[loc.id];
                  return (
                    <button
                      key={loc.id}
                      type="button"
                      role="option"
                      aria-selected={isActive}
                      className={`fd-gw-loc-row ${isActive ? "active" : ""}`}
                      onClick={() => {
                        onSelectLocation(loc.id);
                        setOverlayMode("closed");
                      }}
                    >
                      <span className="fd-gw-loc-check" aria-hidden="true">
                        {isActive ? <Check size={11} /> : <MapPin size={10} />}
                      </span>
                      <div className="fd-gw-loc-info">
                        <div className="fd-gw-loc-row-top">
                          <span className="fd-gw-loc-row-name">{loc.label}</span>
                          {loc.isPrimary && <span className="fd-gw-primary-tag">Primary</span>}
                        </div>
                        <span className="fd-gw-loc-row-sub">{formatShortDistrict(loc)}</span>
                      </div>
                      <span className="fd-gw-loc-temp">
                        {cachedTemp !== undefined ? `${Math.round(cachedTemp)}°` : ""}
                      </span>
                    </button>
                  );
                })}
              </div>

              <div className="fd-gw-ov-foot">
                <button type="button" className="fd-gw-ov-btn primary" onClick={openAddForm}>
                  <Plus size={11} /> Add location
                </button>
                <button
                  type="button"
                  className={`fd-gw-remember-toggle ${rememberLastSelection ? "on" : ""}`}
                  onClick={() => onToggleRememberLast(!rememberLastSelection)}
                  title={
                    rememberLastSelection
                      ? "Reopening Weather keeps your last chosen location"
                      : "Reopening Weather resets to your Primary default"
                  }
                >
                  <span className="fd-gw-toggle-dot" aria-hidden="true" />
                  <span>Remember last selected</span>
                </button>
              </div>
            </div>
          )}

          {overlayMode === "manage" && (
            <div className="fd-gw-ov-wrap">
              <div className="fd-gw-ov-head">
                <span className="fd-gw-ov-title">MANAGE LOCATIONS</span>
                <div className="fd-row-gap" style={{ gap: 6 }}>
                  <button type="button" className="fd-gw-ov-btn primary" onClick={openAddForm}>
                    <Plus size={10} /> Add
                  </button>
                  <button
                    type="button"
                    className="fd-gw-ov-btn"
                    onClick={() => setOverlayMode("switcher")}
                  >
                    Back
                  </button>
                </div>
              </div>

              {formError && <div className="fd-gw-form-err">{formError}</div>}

              <div className="fd-gw-ov-list">
                {locations.map((loc) => (
                  <div key={loc.id} className="fd-gw-mgr-row">
                    <div className="fd-gw-loc-info">
                      <div className="fd-gw-loc-row-top">
                        <span className="fd-gw-loc-row-name">{loc.label}</span>
                        {loc.isPrimary && <span className="fd-gw-primary-tag">Primary</span>}
                        <span className="fd-gw-coords-tag">
                          {loc.latitude.toFixed(4)}, {loc.longitude.toFixed(4)}
                        </span>
                      </div>
                      <span className="fd-gw-loc-row-sub" title={loc.address}>
                        {loc.address || loc.subtitle}
                      </span>
                    </div>
                    <div className="fd-gw-mgr-actions">
                      {!loc.isPrimary && (
                        <button
                          type="button"
                          className="fd-gw-mgr-btn"
                          onClick={() => handleSetPrimary(loc.id)}
                          title="Set as Primary default"
                        >
                          <Star size={10} /> Primary
                        </button>
                      )}
                      <button
                        type="button"
                        className="fd-gw-mgr-btn"
                        onClick={() => openEditForm(loc)}
                        title="Edit location"
                        aria-label={`Edit ${loc.label}`}
                      >
                        <Edit2 size={10} />
                      </button>
                      <button
                        type="button"
                        className="fd-gw-mgr-btn danger"
                        disabled={loc.isPrimary}
                        onClick={() => handleRemoveLocation(loc.id)}
                        title={
                          loc.isPrimary
                            ? "Select another primary location before removing this one"
                            : `Remove ${loc.label}`
                        }
                        aria-label={`Remove ${loc.label}`}
                      >
                        <Trash2 size={10} />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {(overlayMode === "add" || overlayMode === "edit") && (
            <form className="fd-gw-ov-wrap" onSubmit={handleSaveForm}>
              <div className="fd-gw-ov-head">
                <span className="fd-gw-ov-title">
                  {overlayMode === "add" ? "ADD WEATHER LOCATION" : "EDIT LOCATION"}
                </span>
                <button
                  type="button"
                  className="fd-gw-ov-btn"
                  onClick={() => setOverlayMode("manage")}
                >
                  Cancel
                </button>
              </div>

              <div className="fd-gw-form-grid">
                <div className="fd-gw-search-bar">
                  <Search size={11} className="fd-muted" />
                  <input
                    type="text"
                    className="fd-gw-input"
                    placeholder="Search city, district, address, or lat, lon…"
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") {
                        e.preventDefault();
                        void runSearch();
                      }
                    }}
                  />
                  <button
                    type="button"
                    className="fd-gw-ov-btn"
                    onClick={() => void runSearch()}
                    disabled={searching || !searchQuery.trim()}
                  >
                    {searching ? "…" : "Find"}
                  </button>
                </div>

                {searchResults.length > 0 && (
                  <div className="fd-gw-search-results">
                    {searchResults.slice(0, 4).map((cand, idx) => (
                      <button
                        key={`${cand.latitude}-${cand.longitude}-${idx}`}
                        type="button"
                        className={`fd-gw-search-item ${
                          pickedCandidate?.latitude === cand.latitude &&
                          pickedCandidate?.longitude === cand.longitude
                            ? "picked"
                            : ""
                        }`}
                        onClick={() => handlePickCandidate(cand)}
                      >
                        <span className="fd-truncate">{cand.display}</span>
                        <span className="fd-gw-coords-tag">
                          {cand.latitude.toFixed(3)}, {cand.longitude.toFixed(3)}
                        </span>
                      </button>
                    ))}
                  </div>
                )}

                <div className="fd-gw-form-row">
                  <input
                    type="text"
                    className="fd-gw-input"
                    placeholder="Label (e.g. Home, Bandung)"
                    value={formLabel}
                    onChange={(e) => setFormLabel(e.target.value)}
                    maxLength={48}
                  />
                  <input
                    type="text"
                    className="fd-gw-input"
                    placeholder="Short area (e.g. Cikarang Utara)"
                    value={formSubtitle}
                    onChange={(e) => setFormSubtitle(e.target.value)}
                    maxLength={80}
                  />
                </div>

                <div className="fd-gw-form-foot">
                  <label className="fd-gw-check-label">
                    <input
                      type="checkbox"
                      checked={formPrimary}
                      onChange={(e) => setFormPrimary(e.target.checked)}
                    />
                    <span>Set as Primary default</span>
                  </label>
                  <div className="fd-row-gap" style={{ gap: 6 }}>
                    {formLat !== null && formLon !== null && (
                      <span className="fd-gw-coords-tag">
                        {formLat.toFixed(4)}, {formLon.toFixed(4)}
                      </span>
                    )}
                    <button type="submit" className="fd-gw-ov-btn primary">
                      Save location
                    </button>
                  </div>
                </div>
                {formError && <div className="fd-gw-form-err">{formError}</div>}
              </div>
            </form>
          )}
        </div>
      ) : (
        /* Main 3-Section Weather Dashboard */
        <div className="fd-gw-grid">
          {/* Left: Current Weather Overview (Primary Visual Anchor) */}
          <section className="fd-gw-card fd-gw-hero" aria-label="Current weather overview">
            {isSwitchingWithoutCache ? (
              <div className="fd-gw-loading-hero">
                <div className="fd-gw-skeleton-temp" />
                <div className="fd-gw-skeleton-line" />
                <span className="fd-gw-meta">Loading weather for {activeLocation.label}…</span>
              </div>
            ) : !safeData || (safeData.offline && safeData.temp === undefined) ? (
              <div className="fd-gw-loading-hero">
                <div className="fd-gw-cond" style={{ color: "#e4a1a1" }}>
                  {errorText || "Weather provider unavailable"}
                </div>
                <span className="fd-gw-meta">
                  Could not load live forecast for {activeLocation.label}.
                </span>
                <button type="button" className="fd-gw-ov-btn" onClick={onRefresh} style={{ marginTop: 6 }}>
                  <RefreshCw size={10} /> Retry
                </button>
              </div>
            ) : (
              <>
                <div className="fd-gw-hero-top">
                  <div className="fd-gw-temp-row">
                    <span className="fd-gw-big-temp">
                      {safeData.temp !== undefined ? `${Math.round(safeData.temp)}°` : "—"}
                    </span>
                    <WeatherGlyph kind={icon} size={38} />
                  </div>
                  <div className="fd-gw-cond-primary fd-truncate">{safeData.summary}</div>
                  {safeData.insight && (
                    <div className="fd-gw-insight fd-truncate" title={safeData.insight}>
                      {safeData.insight}
                    </div>
                  )}
                </div>

                {/* Clean 2x2 Semantic Metric Grid (hairline dividers, zero nested boxes) */}
                <div className="fd-gw-metric-grid">
                  <div className="fd-gw-metric-cell">
                    <span className="fd-gw-metric-lbl">
                      <Thermometer size={10} /> Feels
                    </span>
                    <strong className="fd-gw-metric-val">
                      {safeData.feelsLike !== undefined ? `${Math.round(safeData.feelsLike)}°` : "—"}
                    </strong>
                  </div>
                  <div className="fd-gw-metric-cell">
                    <span className="fd-gw-metric-lbl">
                      <Droplets size={10} className={safeData.rainProb && safeData.rainProb >= 35 ? "tone-rain" : ""} /> Rain
                    </span>
                    <strong className={`fd-gw-metric-val ${safeData.rainProb && safeData.rainProb >= 35 ? "tone-rain" : ""}`}>
                      {safeData.rainProb !== undefined ? `${Math.round(safeData.rainProb)}%` : "—"}
                    </strong>
                  </div>
                  <div className="fd-gw-metric-cell">
                    <span className="fd-gw-metric-lbl">Humidity</span>
                    <strong className="fd-gw-metric-val">
                      {safeData.humidityPct !== undefined ? `${Math.round(safeData.humidityPct)}%` : "—"}
                    </strong>
                  </div>
                  <div className="fd-gw-metric-cell">
                    <span className="fd-gw-metric-lbl">
                      <Wind size={10} className={safeData.windKmh && safeData.windKmh >= 20 ? "tone-wind" : ""} /> Wind
                    </span>
                    <strong className="fd-gw-metric-val">{windText}</strong>
                  </div>
                </div>

                <div className="fd-gw-hero-foot">
                  {safeData.uvIndex !== undefined && safeData.uvIndex > 0 && (
                    <span>UV <strong>{Math.round(safeData.uvIndex)}</strong></span>
                  )}
                  {safeData.visibilityKm !== undefined && (
                    <span>Vis <strong>{safeData.visibilityKm} km</strong></span>
                  )}
                  {safeData.sunrise && safeData.sunset ? (
                    <span>Sun <strong>{safeData.sunrise}–{safeData.sunset}</strong></span>
                  ) : (
                    <>
                      {safeData.sunrise && <span>Rise <strong>{safeData.sunrise}</strong></span>}
                      {safeData.sunset && <span>Set <strong>{safeData.sunset}</strong></span>}
                    </>
                  )}
                </div>
              </>
            )}
          </section>

          {/* Middle: Hourly Forecast (Calibrated Temp Curve + Separated Rain Probability Bars) */}
          <section className="fd-gw-card fd-gw-hourly" aria-label="Hourly forecast">
            <div className="fd-row-between">
              <span className="fd-gw-label">Hourly forecast</span>
              {hourly.length > 0 && (
                <span className="fd-gw-sub">
                  Next {hourly.length}h
                  {totalNextPrecipMm > 0 ? ` · ${totalNextPrecipMm.toFixed(1)} mm` : ""}
                </span>
              )}
            </div>

            {isSwitchingWithoutCache ? (
              <div className="fd-gw-empty">Loading hourly timeline…</div>
            ) : hourly.length > 0 ? (
              <div
                ref={hourScrollRef}
                className="fd-gw-hour-scroll"
                onWheel={handleHourWheel}
              >
                <div className="fd-gw-hour-inner" style={{ width: `${hourly.length * 42}px` }}>
                  {sparkData && (
                    <svg
                      className="fd-gw-spark"
                      width={sparkData.totalW}
                      height={sparkData.h}
                      viewBox={`0 0 ${sparkData.totalW} ${sparkData.h}`}
                      aria-hidden="true"
                    >
                      <path
                        d={sparkData.d}
                        fill="none"
                        stroke="#d6b458"
                        strokeWidth="1.6"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      />
                      {sparkData.pts.map((pt, i) => (
                        <circle
                          key={i}
                          cx={pt.x}
                          cy={pt.y}
                          r={pt.isNow ? 3 : 1.7}
                          fill={pt.isNow ? "#eab308" : "#94a3b8"}
                        />
                      ))}
                    </svg>
                  )}
                  <div className="fd-gw-hour-row" style={{ gridTemplateColumns: `repeat(${hourly.length}, 42px)` }}>
                    {hourly.map((h, i) => (
                      <div
                        key={`${h.timeLabel}-${i}`}
                        className={`fd-gw-hour-col ${h.isNow ? "now" : ""}`}
                        title={`${h.timeLabel} · ${h.summary} · ${h.temp}° · ${h.rainProb}% rain${h.precipMm ? ` (${h.precipMm} mm)` : ""}`}
                      >
                        <span className="fd-gw-hour-time">{h.timeLabel}</span>
                        <WeatherGlyph kind={h.icon} size={17} />
                        <span className="fd-gw-hour-temp">{h.temp}°</span>
                        <div className="fd-gw-hour-rain-block">
                          <span className="fd-gw-rain-bar-track" aria-hidden="true">
                            <span
                              className="fd-gw-rain-bar-fill"
                              style={{ height: `${h.rainProb >= 5 ? Math.max(18, h.rainProb) : 0}%` }}
                            />
                          </span>
                          <span className={`fd-gw-hour-rain ${h.rainProb >= 10 ? "vis" : ""}`}>
                            {h.rainProb >= 10 ? `${h.rainProb}%` : "—"}
                          </span>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            ) : (
              <div className="fd-gw-empty">Hourly forecast unavailable</div>
            )}
          </section>

          {/* Right: Seven-Day Forecast */}
          <section className="fd-gw-card fd-gw-daily" aria-label="Seven-day forecast">
            <div className="fd-row-between">
              <span className="fd-gw-label">
                {daily.length > 0 ? `Next ${daily.length} days` : "7-day forecast"}
              </span>
              {selectedDay && (
                <button
                  type="button"
                  className="fd-gw-sub-btn"
                  onClick={() => setSelectedDayKey(null)}
                >
                  Back
                </button>
              )}
            </div>

            {isSwitchingWithoutCache ? (
              <div className="fd-gw-empty">Loading 7-day outlook…</div>
            ) : selectedDay ? (
              <div className="fd-gw-day-detail">
                <div className="fd-row-between">
                  <strong style={{ fontSize: 12, color: "#eef0f4" }}>
                    {selectedDay.label} {selectedDay.shortDate}
                  </strong>
                  <WeatherGlyph kind={selectedDay.icon} size={20} />
                </div>
                <div className="fd-gw-cond-primary" style={{ fontSize: 11 }}>{selectedDay.summary}</div>
                <div className="fd-gw-metric-grid" style={{ marginTop: 6 }}>
                  <div className="fd-gw-metric-cell">
                    <span className="fd-gw-metric-lbl">Range</span>
                    <strong className="fd-gw-metric-val">{selectedDay.low}° / {selectedDay.high}°</strong>
                  </div>
                  <div className="fd-gw-metric-cell">
                    <span className="fd-gw-metric-lbl">Rain</span>
                    <strong className="fd-gw-metric-val tone-rain">{selectedDay.rainProb}%</strong>
                  </div>
                  <div className="fd-gw-metric-cell">
                    <span className="fd-gw-metric-lbl">Wind</span>
                    <strong className="fd-gw-metric-val">
                      {selectedDay.windMaxKmh !== undefined ? `${Math.round(selectedDay.windMaxKmh)} km/h` : "—"}
                    </strong>
                  </div>
                  <div className="fd-gw-metric-cell">
                    <span className="fd-gw-metric-lbl">Volume</span>
                    <strong className="fd-gw-metric-val">
                      {selectedDay.precipMm !== undefined && selectedDay.precipMm > 0
                        ? `${selectedDay.precipMm.toFixed(1)} mm`
                        : "0 mm"}
                    </strong>
                  </div>
                </div>
                {(selectedDay.sunrise || selectedDay.sunset) && (
                  <div className="fd-gw-hero-foot" style={{ marginTop: "auto" }}>
                    {selectedDay.sunrise && <span>Rise <strong>{selectedDay.sunrise}</strong></span>}
                    {selectedDay.sunset && <span>Set <strong>{selectedDay.sunset}</strong></span>}
                  </div>
                )}
              </div>
            ) : daily.length > 0 ? (
              <div className="fd-gw-day-list">
                {daily.map((d) => {
                  const leftPct = ((d.low - rangeMin) / rangeSpan) * 100;
                  const widthPct = Math.max(12, ((d.high - d.low) / rangeSpan) * 100);
                  const barTone =
                    d.high >= 33 ? "hot" : d.rainProb >= 60 ? "wet" : "mild";
                  return (
                    <button
                      key={d.dateKey}
                      type="button"
                      className={`fd-gw-day-row ${d.label === "Today" ? "today" : ""}`}
                      onClick={() => setSelectedDayKey(d.dateKey)}
                      title={`${d.label} ${d.shortDate} · ${d.summary} · ${d.rainProb}% rain`}
                    >
                      <span className="fd-gw-day-name">
                        {d.label} <span className="fd-gw-day-date">{d.shortDate}</span>
                      </span>
                      <WeatherGlyph kind={d.icon} size={14} />
                      <span className={`fd-gw-day-rain ${d.rainProb >= 20 ? "vis" : ""}`}>
                        {d.rainProb >= 20 ? `${d.rainProb}%` : ""}
                      </span>
                      <span className="fd-gw-range-wrap" aria-hidden="true">
                        <span className="fd-gw-range-track">
                          <span
                            className={`fd-gw-range-fill tone-${barTone}`}
                            style={{ left: `${leftPct}%`, width: `${Math.min(100 - leftPct, widthPct)}%` }}
                          />
                        </span>
                      </span>
                      <span className="fd-gw-day-range">
                        <span className="fd-muted">{d.low}°</span>
                        <strong>{d.high}°</strong>
                      </span>
                    </button>
                  );
                })}
              </div>
            ) : (
              <div className="fd-gw-empty">7-day forecast unavailable</div>
            )}
          </section>
        </div>
      )}
    </div>
  );
});
