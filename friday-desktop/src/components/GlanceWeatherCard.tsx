import { RefreshCw } from "lucide-react";
import type { ParsedWeatherBrief, WeatherIconKind } from "../lib/weatherFormat";

function WeatherGlyph({ kind, size = 20 }: { kind: WeatherIconKind; size?: number }) {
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
        <path
          d="M15.6 4.6A8 8 0 1 0 19.4 15.6 6.5 6.5 0 0 1 15.6 4.6Z"
          fill="#e2e8f0"
        />
      </svg>
    );
  }
  if (kind === "night-cloudy") {
    return (
      <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
        <path d="M16.5 4.8a5.2 5.2 0 1 0 3.3 8.8A4.2 4.2 0 0 1 16.5 4.8Z" fill="#cbd5e1" />
        <path
          d="M6.5 19h10.2a3.3 3.3 0 0 0 .3-6.6 4.5 4.5 0 0 0-8.6-.9A3.1 3.1 0 0 0 6.5 19Z"
          fill="#f1f5f9"
        />
      </svg>
    );
  }
  if (kind === "partly") {
    return (
      <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="15" cy="9" r="5" fill="#facc15" />
        <path
          d="M6 19.2h10.4a3.4 3.4 0 0 0 .3-6.8 4.6 4.6 0 0 0-8.8-.9 3.2 3.2 0 0 0-1.9 7.7Z"
          fill="#f1f5f9"
        />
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
        <path
          d="M6 15.4h11a3.2 3.2 0 0 0 .2-6.4 4.4 4.4 0 0 0-8.4-.9A3 3 0 0 0 6 15.4Z"
          fill="#e2e8f0"
        />
        <circle cx="9.2" cy="19" r="1.3" fill="#bae6fd" />
        <circle cx="13.5" cy="20.2" r="1.3" fill="#bae6fd" />
        <circle cx="16.8" cy="18.6" r="1.1" fill="#bae6fd" />
      </svg>
    );
  }
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <path
        d="M5.8 17.6h11.6a3.6 3.6 0 0 0 .3-7.2 4.8 4.8 0 0 0-9.2-.9 3.3 3.3 0 0 0-2.7 8.1Z"
        fill="#f1f5f9"
      />
    </svg>
  );
}

export interface GlanceWeatherCardProps {
  data: ParsedWeatherBrief | null;
  fallbackLocation: string;
  reducedMotion: boolean;
  onRefresh: () => void;
}

export function GlanceWeatherCard({
  data,
  fallbackLocation,
  reducedMotion,
  onRefresh,
}: GlanceWeatherCardProps) {
  const icon = data?.icon ?? "partly";
  const fxClass =
    icon === "partly" ? "partly-cloudy" : icon;
  const metaParts: string[] = [];
  if (data?.feelsLike !== undefined) metaParts.push(`Feels like ${Math.round(data.feelsLike)}°`);
  if (data?.humidityPct !== undefined) metaParts.push(`${Math.round(data.humidityPct)}%`);
  if (data?.windKmh !== undefined) metaParts.push(`${Math.round(data.windKmh)} km/h`);

  return (
    <div className="fd-gw-grid">
      {/* Left: Hero Current Weather keeping Friday's clipped atmospheric fx */}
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

        <div className="fd-row-between" style={{ position: "relative", zIndex: 1 }}>
          <div style={{ minWidth: 0 }}>
            <div className="fd-gw-city fd-truncate">{data?.loc || fallbackLocation}</div>
            <div className="fd-gw-cond">{data?.summary || (data?.offline ? "Offline" : "Loading…")}</div>
          </div>
          <button
            type="button"
            className="fd-gw-refresh-btn"
            onClick={onRefresh}
            title="Refresh weather"
            aria-label="Refresh weather"
          >
            <RefreshCw size={11} />
          </button>
        </div>

        <div className="fd-gw-hero-bottom" style={{ position: "relative", zIndex: 1 }}>
          <div className="fd-gw-temp-row">
            <span className="fd-gw-big-temp">
              {data?.temp !== undefined ? `${Math.round(data.temp)}°` : "—"}
            </span>
            <WeatherGlyph kind={icon} size={38} />
          </div>
          <div className="fd-gw-meta fd-truncate">
            {metaParts.length > 0
              ? metaParts.join(" · ")
              : data?.offline
                ? "Connect AOI VPS for live forecast"
                : data?.updatedLabel
                  ? `Updated ${data.updatedLabel}`
                  : "Forecast unavailable"}
          </div>
        </div>
      </div>

      {/* Middle: Hour by hour (6h strip) */}
      <div className="fd-gw-card fd-gw-hourly">
        <div className="fd-row-between">
          <span className="fd-gw-label">Hour by hour</span>
          {data?.hourly && data.hourly.length > 0 && (
            <span className="fd-gw-sub">{data.hourly.length}h</span>
          )}
        </div>
        {data?.hourly && data.hourly.length > 0 ? (
          <div className="fd-gw-hour-row">
            {data.hourly.map((h, i) => (
              <div key={`${h.timeLabel}-${i}`} className="fd-gw-hour-col">
                <span className="fd-gw-hour-time">{h.timeLabel}</span>
                <WeatherGlyph kind={h.icon} size={18} />
                <span className="fd-gw-hour-temp">{h.temp}°</span>
                <span className={`fd-gw-hour-rain ${h.rainProb >= 10 ? "vis" : ""}`}>
                  {h.rainProb >= 10 ? `${h.rainProb}%` : ""}
                </span>
              </div>
            ))}
          </div>
        ) : (
          <div className="fd-gw-empty">Hourly forecast loads from AOI weather</div>
        )}
      </div>

      {/* Right: Next days */}
      <div className="fd-gw-card fd-gw-daily">
        <span className="fd-gw-label">Next days</span>
        {data?.daily && data.daily.length > 0 ? (
          <div className="fd-gw-day-list">
            {data.daily.map((d) => (
              <div key={d.label} className="fd-gw-day-row">
                <span className="fd-gw-day-name">{d.label}</span>
                <WeatherGlyph kind={d.icon} size={16} />
                <span className="fd-gw-day-range">
                  <span className="fd-muted">{d.low}°</span> <strong>{d.high}°</strong>
                </span>
              </div>
            ))}
          </div>
        ) : (
          <div className="fd-gw-empty">Multi-day range unavailable</div>
        )}
      </div>
    </div>
  );
}
