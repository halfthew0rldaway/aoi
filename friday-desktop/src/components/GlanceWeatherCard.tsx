import * as React from "react";
import { RefreshCw } from "lucide-react";
import type { ParsedWeatherBrief, WeatherIconKind } from "../lib/weatherFormat";

function WeatherGlyph({ kind, size = 18 }: { kind: WeatherIconKind; size?: number }) {
  if (kind === "sunny") {
    return (
      <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="12" cy="12" r="7" fill="#facc15" />
      </svg>
    );
  }
  if (kind === "night") {
    return (
      <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
        <path d="M15.6 4.6A8 8 0 1 0 19.4 15.6 6.5 6.5 0 0 1 15.6 4.6Z" fill="#e2e8f0" />
      </svg>
    );
  }
  if (kind === "night-cloudy") {
    return (
      <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
        <path d="M16.5 4.8a5.2 5.2 0 1 0 3.3 8.8A4.2 4.2 0 0 1 16.5 4.8Z" fill="#cbd5e1" />
        <path d="M6.5 19h10.2a3.3 3.3 0 0 0 .3-6.6 4.5 4.5 0 0 0-8.6-.9A3.1 3.1 0 0 0 6.5 19Z" fill="#f1f5f9" />
      </svg>
    );
  }
  if (kind === "partly") {
    return (
      <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="15" cy="9" r="5" fill="#facc15" />
        <path d="M6 19.2h10.4a3.4 3.4 0 0 0 .3-6.8 4.6 4.6 0 0 0-8.8-.9 3.2 3.2 0 0 0-1.9 7.7Z" fill="#f1f5f9" />
      </svg>
    );
  }
  if (kind === "rain" || kind === "heavy-rain" || kind === "thunder") {
    return (
      <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
        <path
          d="M6 15.4h11a3.2 3.2 0 0 0 .2-6.4 4.4 4.4 0 0 0-8.4-.9A3 3 0 0 0 6 15.4Z"
          fill={kind === "thunder" ? "#cbd5e1" : "#e2e8f0"}
        />
        {kind === "thunder" ? (
          <path d="M12.6 15.6 10 20h2.2l-.8 3 3.6-4.8h-2.3l1.2-2.6Z" fill="#facc15" />
        ) : (
          <>
            <line x1="9" y1="17.2" x2="8" y2="20.2" stroke="#60a5fa" strokeWidth="1.8" strokeLinecap="round" />
            <line x1="13" y1="17.2" x2="12" y2="20.2" stroke="#60a5fa" strokeWidth="1.8" strokeLinecap="round" />
            {kind === "heavy-rain" && (
              <line x1="17" y1="17.2" x2="16" y2="20.2" stroke="#60a5fa" strokeWidth="1.8" strokeLinecap="round" />
            )}
          </>
        )}
      </svg>
    );
  }
  if (kind === "snow") {
    return (
      <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
        <path d="M6 15.4h11a3.2 3.2 0 0 0 .2-6.4 4.4 4.4 0 0 0-8.4-.9A3 3 0 0 0 6 15.4Z" fill="#e2e8f0" />
        <circle cx="9.2" cy="19" r="1.3" fill="#bae6fd" />
        <circle cx="13.5" cy="20.2" r="1.3" fill="#bae6fd" />
        <circle cx="16.8" cy="18.6" r="1.1" fill="#bae6fd" />
      </svg>
    );
  }
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <path d="M5.8 17.6h11.6a3.6 3.6 0 0 0 .3-7.2 4.8 4.8 0 0 0-9.2-.9 3.3 3.3 0 0 0-2.7 8.1Z" fill="#f1f5f9" />
    </svg>
  );
}

export interface GlanceWeatherCardProps {
  data: ParsedWeatherBrief | null;
  fallbackLocation: string;
  reducedMotion: boolean;
  onRefresh: () => void;
}

export const GlanceWeatherCard = React.memo(function GlanceWeatherCard({
  data,
  fallbackLocation,
  reducedMotion,
  onRefresh,
}: GlanceWeatherCardProps) {
  const [selectedDayKey, setSelectedDayKey] = React.useState<string | null>(null);
  const hourScrollRef = React.useRef<HTMLDivElement | null>(null);

  const handleHourWheel = React.useCallback((e: React.WheelEvent<HTMLDivElement>) => {
    const el = hourScrollRef.current;
    if (!el || Math.abs(e.deltaY) <= Math.abs(e.deltaX)) return;
    if (el.scrollWidth <= el.clientWidth) return;
    el.scrollLeft += e.deltaY;
  }, []);

  const icon = data?.icon ?? "partly";
  const fxClass = icon === "partly" ? "partly-cloudy" : icon;
  const hourly = data?.hourly ?? [];
  const daily = data?.daily ?? [];

  const selectedDay = selectedDayKey
    ? daily.find((d) => d.dateKey === selectedDayKey) ?? null
    : null;

  // Shared temperature range across all visible forecast days for fair visual comparison
  const rangeMin = daily.length > 0 ? Math.min(...daily.map((d) => d.low)) : 0;
  const rangeMax = daily.length > 0 ? Math.max(...daily.map((d) => d.high)) : 1;
  const rangeSpan = Math.max(1, rangeMax - rangeMin);

  // Lightweight SVG temperature sparkline aligned across the scrollable hourly strip
  const sparkPoints = React.useMemo(() => {
    if (hourly.length < 2) return null;
    const minT = Math.min(...hourly.map((h) => h.temp));
    const maxT = Math.max(...hourly.map((h) => h.temp));
    const span = Math.max(1, maxT - minT);
    const colW = 46;
    const totalW = hourly.length * colW;
    const padY = 5;
    const h = 24;
    const pts = hourly.map((p, i) => {
      const x = i * colW + colW / 2;
      const y = h - padY - ((p.temp - minT) / span) * (h - padY * 2);
      return { x, y, isNow: p.isNow };
    });
    const d = pts.map((p, i) => `${i === 0 ? "M" : "L"} ${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join(" ");
    return { totalW, h, d, pts };
  }, [hourly]);

  const windText =
    data?.windKmh !== undefined
      ? `${Math.round(data.windKmh)} km/h${data.windCompass ? ` ${data.windCompass}` : ""}`
      : undefined;

  return (
    <div className="fd-gw-grid">
      {/* Left: Hero Current Weather keeping clipped atmospheric animation */}
      <div className={`fd-gw-card fd-gw-hero fd-weather-card fx-${fxClass}`}>
        {!reducedMotion && (
          <div className="fd-wx-fx" aria-hidden="true">
            {(icon === "rain" || icon === "heavy-rain" || icon === "thunder") && (
              <>
                <span className="fd-wx-drop d1" />
                <span className="fd-wx-drop d2" />
                <span className="fd-wx-drop d3" />
                <span className="fd-wx-drop d4" />
                <span className="fd-wx-drop d5" />
                {icon === "thunder" && <span className="fd-wx-flash" />}
              </>
            )}
            {(icon === "sunny" || icon === "partly") && <span className="fd-wx-sun-ring" />}
            {(icon === "night" || icon === "night-cloudy") && (
              <>
                <span className="fd-wx-star s1" />
                <span className="fd-wx-star s2" />
                <span className="fd-wx-star s3" />
              </>
            )}
            {(icon === "cloudy" || icon === "partly" || icon === "night-cloudy") && (
              <>
                <span className="fd-wx-cloud c1" />
                <span className="fd-wx-cloud c2" />
              </>
            )}
            {icon === "snow" && (
              <>
                <span className="fd-wx-snow sf1" />
                <span className="fd-wx-snow sf2" />
                <span className="fd-wx-snow sf3" />
              </>
            )}
          </div>
        )}

        <div className="fd-row-between" style={{ position: "relative", zIndex: 1, gap: 6 }}>
          <div style={{ minWidth: 0 }}>
            <div className="fd-gw-city fd-truncate">{data?.loc || fallbackLocation}</div>
            <div className="fd-gw-cond fd-truncate">
              {data?.summary || (data?.offline ? "Offline" : "Loading…")}
              {data?.stale && data.updatedLabel ? ` · cached ${data.updatedLabel}` : ""}
            </div>
          </div>
          <button
            type="button"
            className="fd-gw-refresh-btn"
            onClick={onRefresh}
            title={data?.updatedLabel ? `Refresh (updated ${data.updatedLabel})` : "Refresh weather"}
            aria-label="Refresh weather"
          >
            <RefreshCw size={11} />
          </button>
        </div>

        <div className="fd-gw-temp-row" style={{ position: "relative", zIndex: 1 }}>
          <span className="fd-gw-big-temp">
            {data?.temp !== undefined ? `${Math.round(data.temp)}°` : "—"}
          </span>
          <WeatherGlyph kind={icon} size={36} />
        </div>

        <div className="fd-gw-hero-stats" style={{ position: "relative", zIndex: 1 }}>
          {data?.insight && <div className="fd-gw-insight fd-truncate">{data.insight}</div>}
          <div className="fd-gw-metrics">
            {data?.feelsLike !== undefined && (
              <span>Feels <strong>{Math.round(data.feelsLike)}°</strong></span>
            )}
            {data?.humidityPct !== undefined && (
              <span>Hum <strong>{Math.round(data.humidityPct)}%</strong></span>
            )}
            {windText && (
              <span>Wind <strong>{windText}</strong></span>
            )}
            {data?.rainProb !== undefined && (
              <span>Rain <strong>{Math.round(data.rainProb)}%</strong></span>
            )}
            {data?.uvIndex !== undefined && data.uvIndex > 0 && (
              <span>UV <strong>{Math.round(data.uvIndex)}</strong></span>
            )}
            {data?.visibilityKm !== undefined && (
              <span>Vis <strong>{data.visibilityKm} km</strong></span>
            )}
          </div>
          {!data?.feelsLike && !data?.humidityPct && !windText && (
            <div className="fd-gw-meta fd-truncate">
              {data?.offline
                ? "Connect AOI VPS for live forecast"
                : data?.updatedLabel
                  ? `Updated ${data.updatedLabel}`
                  : "Forecast unavailable"}
            </div>
          )}
        </div>
      </div>

      {/* Middle: Scrollable 12h Forecast + SVG Temperature Trend Sparkline */}
      <div className="fd-gw-card fd-gw-hourly">
        <div className="fd-row-between">
          <span className="fd-gw-label">Hour by hour</span>
          {hourly.length > 0 && (
            <span className="fd-gw-sub">
              Next {hourly.length}h{data?.precipMm && data.precipMm > 0 ? ` · ${data.precipMm.toFixed(1)} mm` : ""}
            </span>
          )}
        </div>
        {hourly.length > 0 ? (
          <div
            ref={hourScrollRef}
            className="fd-gw-hour-scroll"
            onWheel={handleHourWheel}
          >
            <div className="fd-gw-hour-inner" style={{ width: `${hourly.length * 46}px` }}>
              {sparkPoints && (
                <svg
                  className="fd-gw-spark"
                  width={sparkPoints.totalW}
                  height={sparkPoints.h}
                  viewBox={`0 0 ${sparkPoints.totalW} ${sparkPoints.h}`}
                  aria-hidden="true"
                >
                  <path d={sparkPoints.d} fill="none" stroke="rgba(250, 204, 21, 0.72)" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
                  {sparkPoints.pts.map((pt, i) => (
                    <circle
                      key={i}
                      cx={pt.x}
                      cy={pt.y}
                      r={pt.isNow ? 2.8 : 1.7}
                      fill={pt.isNow ? "#facc15" : "rgba(255,255,255,0.68)"}
                    />
                  ))}
                </svg>
              )}
              <div className="fd-gw-hour-row" style={{ gridTemplateColumns: `repeat(${hourly.length}, 46px)` }}>
                {hourly.map((h, i) => (
                  <div
                    key={`${h.timeLabel}-${i}`}
                    className={`fd-gw-hour-col ${h.isNow ? "now" : ""}`}
                    title={`${h.summary} · ${h.temp}° · ${h.rainProb}% chance${h.precipMm ? ` (${h.precipMm} mm)` : ""}`}
                  >
                    <span className="fd-gw-hour-time">{h.timeLabel}</span>
                    <WeatherGlyph kind={h.icon} size={17} />
                    <span className="fd-gw-hour-temp">{h.temp}°</span>
                    <span className={`fd-gw-hour-rain ${h.rainProb >= 10 ? "vis" : ""}`}>
                      {h.rainProb >= 10 ? `${h.rainProb}%` : ""}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        ) : (
          <div className="fd-gw-empty">Hourly forecast loads from AOI weather</div>
        )}
      </div>

      {/* Right: Multi-Day Forecast (5–7 days + shared-scale range bars + click detail) */}
      <div className="fd-gw-card fd-gw-daily">
        <div className="fd-row-between">
          <span className="fd-gw-label">
            {daily.length > 1 ? `Next ${daily.length} days` : "Next days"}
          </span>
          {selectedDay && (
            <button
              type="button"
              className="fd-gw-sub-btn"
              onClick={() => setSelectedDayKey(null)}
            >
              Close
            </button>
          )}
        </div>
        {selectedDay ? (
          <div className="fd-gw-day-detail">
            <div className="fd-row-between">
              <strong style={{ fontSize: 11.5 }}>{selectedDay.label} {selectedDay.shortDate}</strong>
              <WeatherGlyph kind={selectedDay.icon} size={18} />
            </div>
            <div className="fd-gw-cond">{selectedDay.summary}</div>
            <div className="fd-gw-metrics" style={{ marginTop: 4 }}>
              <span>Range <strong>{selectedDay.low}° / {selectedDay.high}°</strong></span>
              <span>Rain <strong>{selectedDay.rainProb}%</strong></span>
              {selectedDay.precipMm !== undefined && selectedDay.precipMm > 0 && (
                <span>Vol <strong>{selectedDay.precipMm.toFixed(1)} mm</strong></span>
              )}
              {selectedDay.windMaxKmh !== undefined && (
                <span>Wind <strong>{Math.round(selectedDay.windMaxKmh)} km/h</strong></span>
              )}
              {selectedDay.sunrise && <span>Rise <strong>{selectedDay.sunrise}</strong></span>}
              {selectedDay.sunset && <span>Set <strong>{selectedDay.sunset}</strong></span>}
            </div>
          </div>
        ) : daily.length > 0 ? (
          <>
          <div className="fd-gw-day-list">
            {daily.map((d) => {
              const leftPct = ((d.low - rangeMin) / rangeSpan) * 100;
              const widthPct = Math.max(12, ((d.high - d.low) / rangeSpan) * 100);
              return (
                <button
                  key={d.dateKey}
                  type="button"
                  className={`fd-gw-day-row ${d.label === "Today" ? "today" : ""}`}
                  onClick={() => setSelectedDayKey(d.dateKey)}
                  title={`${d.summary} · ${d.rainProb}% rain`}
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
                        className="fd-gw-range-fill"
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
          {daily.length > 0 && daily.length <= 4 && (
            <div className="fd-gw-outlook">
              <div className="fd-gw-outlook-title">Outlook</div>
              <div className="fd-gw-metrics">
                {(() => {
                  const peakRain = Math.max(...daily.map((d) => d.rainProb));
                  const totalMm = daily.reduce((s, d) => s + (d.precipMm ?? 0), 0);
                  const maxWind = Math.max(0, ...daily.map((d) => d.windMaxKmh ?? 0));
                  const firstSun = daily.find((d) => d.sunrise || d.sunset);
                  return (
                    <>
                      <span>Peak rain <strong>{peakRain}%</strong></span>
                      {totalMm > 0 && <span>Vol <strong>{totalMm.toFixed(1)} mm</strong></span>}
                      {maxWind > 0 && <span>Wind <strong>{Math.round(maxWind)} km/h</strong></span>}
                      {firstSun?.sunrise && <span>Rise <strong>{firstSun.sunrise}</strong></span>}
                      {firstSun?.sunset && <span>Set <strong>{firstSun.sunset}</strong></span>}
                    </>
                  );
                })()}
              </div>
            </div>
          )}
        </>
        ) : (
          <div className="fd-gw-empty">Multi-day range unavailable</div>
        )}
      </div>
    </div>
  );
});
