//! Open-Meteo weather forecast and multi-source geocoding helpers for Friday Desktop.
//!
//! Shares a single pooled `reqwest::Client` so repeated refreshes reuse TLS/HTTP2 connections.

use reqwest::Client;
use serde_json::Value;
use std::collections::HashSet;
use std::sync::OnceLock;
use std::time::Duration;

static WEATHER_HTTP_CLIENT: OnceLock<Client> = OnceLock::new();

fn weather_http_client() -> &'static Client {
    WEATHER_HTTP_CLIENT.get_or_init(|| {
        Client::builder()
            .timeout(Duration::from_secs(7))
            .connect_timeout(Duration::from_secs(5))
            .user_agent("FridayDesktop/0.3.0 (weather-location-search)")
            .build()
            .unwrap_or_else(|_| Client::new())
    })
}

pub fn open_meteo_wmo_label(code: i64) -> &'static str {
    match code {
        0 => "Clear sky",
        1 => "Mainly clear",
        2 => "Partly cloudy",
        3 => "Overcast",
        45 | 48 => "Foggy",
        51 | 53 | 55 | 56 | 57 => "Drizzle",
        61 | 63 | 66 => "Rain",
        65 | 67 | 82 => "Heavy rain",
        71 | 73 | 75 | 77 | 85 | 86 => "Snow",
        80 | 81 => "Rain showers",
        95 | 96 | 99 => "Thunderstorm",
        _ => "Cloudy",
    }
}

fn validate_coordinates(lat: f64, lon: f64) -> Result<(), String> {
    if !lat.is_finite() || !lon.is_finite() || lat.abs() > 90.0 || lon.abs() > 180.0 {
        return Err("Invalid coordinates".to_string());
    }
    Ok(())
}

/// Free, no-key Open-Meteo 7-day daily forecast enrichment when the VPS payload omits `daily`.
pub async fn fetch_open_meteo_daily(lat: f64, lon: f64) -> Result<Value, String> {
    validate_coordinates(lat, lon)?;
    let url = format!(
        "https://api.open-meteo.com/v1/forecast?latitude={lat:.4}&longitude={lon:.4}&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum,sunrise,sunset,wind_speed_10m_max&timezone=auto&forecast_days=7&wind_speed_unit=kmh"
    );
    let resp = weather_http_client()
        .get(&url)
        .timeout(Duration::from_secs(6))
        .send()
        .await
        .map_err(|e| e.to_string())?;
    if !resp.status().is_success() {
        return Err(format!("Open-Meteo HTTP {}", resp.status()));
    }
    let raw: Value = resp.json().await.map_err(|e| e.to_string())?;
    let d = raw
        .get("daily")
        .ok_or_else(|| "Missing daily field".to_string())?;
    let times = d
        .get("time")
        .and_then(|v| v.as_array())
        .cloned()
        .unwrap_or_default();
    let get_arr = |k: &str| {
        d.get(k)
            .and_then(|v| v.as_array())
            .cloned()
            .unwrap_or_default()
    };
    let codes = get_arr("weather_code");
    let tmax = get_arr("temperature_2m_max");
    let tmin = get_arr("temperature_2m_min");
    let pop = get_arr("precipitation_probability_max");
    let psum = get_arr("precipitation_sum");
    let wmax = get_arr("wind_speed_10m_max");
    let rises = get_arr("sunrise");
    let sets = get_arr("sunset");
    let mut rows: Vec<Value> = Vec::new();
    for (i, t) in times.iter().take(7).enumerate() {
        let Some(date_str) = t.as_str() else { continue };
        let code = codes.get(i).and_then(|v| v.as_i64()).unwrap_or(3);
        rows.push(serde_json::json!({
            "date": date_str,
            "weather_code": code,
            "condition": open_meteo_wmo_label(code),
            "temp_max_c": tmax.get(i).cloned().unwrap_or(Value::Null),
            "temp_min_c": tmin.get(i).cloned().unwrap_or(Value::Null),
            "precipitation_probability_max_pct": pop.get(i).cloned().unwrap_or(Value::Null),
            "precipitation_sum_mm": psum.get(i).cloned().unwrap_or(Value::Null),
            "wind_speed_max_kmh": wmax.get(i).cloned().unwrap_or(Value::Null),
            "sunrise": rises.get(i).cloned().unwrap_or(Value::Null),
            "sunset": sets.get(i).cloned().unwrap_or(Value::Null),
        }));
    }
    Ok(serde_json::json!({
        "ok": true,
        "timezone": raw.get("timezone").cloned().unwrap_or(Value::Null),
        "daily": rows
    }))
}

/// Complete coordinate-accurate Open-Meteo current + 24h hourly + 7-day daily forecast.
/// Used directly when AOI VPS is unreachable so multi-location Weather stays reliable offline from VPS.
pub async fn fetch_open_meteo_forecast(
    lat: f64,
    lon: f64,
    label: Option<String>,
) -> Result<Value, String> {
    validate_coordinates(lat, lon)?;
    let url = format!(
        "https://api.open-meteo.com/v1/forecast?latitude={lat:.4}&longitude={lon:.4}&current=temperature_2m,relative_humidity_2m,apparent_temperature,precipitation,weather_code,wind_speed_10m,wind_direction_10m&hourly=temperature_2m,precipitation_probability,precipitation,weather_code,wind_speed_10m,visibility,uv_index&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum,sunrise,sunset,wind_speed_10m_max&timezone=auto&forecast_days=7&wind_speed_unit=kmh"
    );
    let resp = weather_http_client()
        .get(&url)
        .timeout(Duration::from_secs(7))
        .send()
        .await
        .map_err(|e| e.to_string())?;
    if !resp.status().is_success() {
        return Err(format!("Open-Meteo HTTP {}", resp.status()));
    }
    let raw: Value = resp.json().await.map_err(|e| e.to_string())?;
    let tz = raw
        .get("timezone")
        .and_then(|v| v.as_str())
        .unwrap_or("UTC")
        .to_string();
    let utc_offset_sec = raw
        .get("utc_offset_seconds")
        .and_then(|v| v.as_i64())
        .unwrap_or(0);
    let offset_sign = if utc_offset_sec >= 0 { '+' } else { '-' };
    let abs_off = utc_offset_sec.unsigned_abs();
    let offset_str = format!("{offset_sign}{:02}:{:02}", abs_off / 3600, (abs_off % 3600) / 60);

    let c = raw.get("current").cloned().unwrap_or(Value::Null);
    let c_code = c.get("weather_code").and_then(|v| v.as_i64()).unwrap_or(3);
    let h = raw.get("hourly").cloned().unwrap_or(Value::Null);
    let h_times = h
        .get("time")
        .and_then(|v| v.as_array())
        .cloned()
        .unwrap_or_default();
    let h_arr = |k: &str| {
        h.get(k)
            .and_then(|v| v.as_array())
            .cloned()
            .unwrap_or_default()
    };
    let h_temps = h_arr("temperature_2m");
    let h_pops = h_arr("precipitation_probability");
    let h_precs = h_arr("precipitation");
    let h_codes = h_arr("weather_code");
    let h_winds = h_arr("wind_speed_10m");
    let h_vis = h_arr("visibility");
    let h_uv = h_arr("uv_index");

    let mut hourly_rows: Vec<Value> = Vec::new();
    for (i, t) in h_times.iter().take(48).enumerate() {
        let Some(ts) = t.as_str() else { continue };
        let code = h_codes.get(i).and_then(|v| v.as_i64()).unwrap_or(c_code);
        let iso = if ts.contains('+') || ts.ends_with('Z') {
            ts.to_string()
        } else {
            format!("{ts}:00{offset_str}")
        };
        hourly_rows.push(serde_json::json!({
            "valid_at": iso,
            "temperature_c": h_temps.get(i).cloned().unwrap_or(Value::Null),
            "precipitation_probability_pct": h_pops.get(i).cloned().unwrap_or(Value::Null),
            "precipitation_mm": h_precs.get(i).cloned().unwrap_or(Value::Null),
            "weather_code": code,
            "condition": open_meteo_wmo_label(code),
            "wind_speed_kmh": h_winds.get(i).cloned().unwrap_or(Value::Null),
            "visibility_m": h_vis.get(i).cloned().unwrap_or(Value::Null),
            "uv_index": h_uv.get(i).cloned().unwrap_or(Value::Null),
        }));
    }

    let d = raw.get("daily").cloned().unwrap_or(Value::Null);
    let d_times = d
        .get("time")
        .and_then(|v| v.as_array())
        .cloned()
        .unwrap_or_default();
    let d_arr = |k: &str| {
        d.get(k)
            .and_then(|v| v.as_array())
            .cloned()
            .unwrap_or_default()
    };
    let d_codes = d_arr("weather_code");
    let d_tmax = d_arr("temperature_2m_max");
    let d_tmin = d_arr("temperature_2m_min");
    let d_pop = d_arr("precipitation_probability_max");
    let d_psum = d_arr("precipitation_sum");
    let d_wmax = d_arr("wind_speed_10m_max");
    let d_rise = d_arr("sunrise");
    let d_set = d_arr("sunset");

    let mut daily_rows: Vec<Value> = Vec::new();
    for (i, t) in d_times.iter().take(7).enumerate() {
        let Some(date_str) = t.as_str() else { continue };
        let code = d_codes.get(i).and_then(|v| v.as_i64()).unwrap_or(3);
        daily_rows.push(serde_json::json!({
            "date": date_str,
            "weather_code": code,
            "condition": open_meteo_wmo_label(code),
            "temp_max_c": d_tmax.get(i).cloned().unwrap_or(Value::Null),
            "temp_min_c": d_tmin.get(i).cloned().unwrap_or(Value::Null),
            "precipitation_probability_max_pct": d_pop.get(i).cloned().unwrap_or(Value::Null),
            "precipitation_sum_mm": d_psum.get(i).cloned().unwrap_or(Value::Null),
            "wind_speed_max_kmh": d_wmax.get(i).cloned().unwrap_or(Value::Null),
            "sunrise": d_rise.get(i).cloned().unwrap_or(Value::Null),
            "sunset": d_set.get(i).cloned().unwrap_or(Value::Null),
        }));
    }

    let cur_time_str = c.get("time").and_then(|v| v.as_str()).unwrap_or("");
    let cur_hour_prefix = if cur_time_str.len() >= 13 {
        &cur_time_str[..13]
    } else {
        ""
    };
    let cur_h_idx = if !cur_hour_prefix.is_empty() {
        h_times
            .iter()
            .position(|t| t.as_str().map(|s| s.starts_with(cur_hour_prefix)).unwrap_or(false))
    } else {
        None
    };
    let cur_uv = cur_h_idx
        .and_then(|i| h_uv.get(i))
        .cloned()
        .unwrap_or(Value::Null);
    let cur_vis = cur_h_idx
        .and_then(|i| h_vis.get(i))
        .cloned()
        .unwrap_or(Value::Null);
    let cur_pop = cur_h_idx
        .and_then(|i| h_pops.get(i))
        .cloned()
        .unwrap_or(Value::Null);

    let safe_label = label
        .unwrap_or_else(|| format!("{lat:.3}, {lon:.3}"))
        .trim()
        .to_string();

    Ok(serde_json::json!({
        "ok": true,
        "provider_source": "Open-Meteo",
        "location": {
            "name": safe_label,
            "display": safe_label,
            "latitude": lat,
            "longitude": lon,
            "timezone": tz,
        },
        "current": {
            "temperature_c": c.get("temperature_2m").cloned().unwrap_or(Value::Null),
            "apparent_temperature_c": c.get("apparent_temperature").cloned().unwrap_or(Value::Null),
            "humidity_pct": c.get("relative_humidity_2m").cloned().unwrap_or(Value::Null),
            "wind_speed_kmh": c.get("wind_speed_10m").cloned().unwrap_or(Value::Null),
            "wind_direction_deg": c.get("wind_direction_10m").cloned().unwrap_or(Value::Null),
            "precipitation_mm": c.get("precipitation").cloned().unwrap_or(Value::Null),
            "precipitation_probability_pct": cur_pop,
            "uv_index": cur_uv,
            "visibility_m": cur_vis,
            "weather_code": c_code,
            "condition": open_meteo_wmo_label(c_code),
        },
        "providers": {
            "open_meteo": {
                "ok": true,
                "timezone": tz,
                "utc_offset_seconds": utc_offset_sec,
            }
        },
        "hourly": hourly_rows,
        "daily": daily_rows,
        "warnings": { "ok": false, "alerts": [] }
    }))
}

/// Geocode cities, districts, neighborhoods, or addresses into validated coordinates.
/// Combines Open-Meteo Geocoding (fast cities/timezones) with OSM Nominatim (districts/streets/estates).
pub async fn geocode_weather_location(query: String) -> Result<Vec<Value>, String> {
    let clean = query.trim();
    if clean.is_empty() || clean.len() > 160 {
        return Ok(Vec::new());
    }
    let parts: Vec<&str> = clean.split(',').map(|s| s.trim()).collect();
    if parts.len() == 2 {
        if let (Ok(lat), Ok(lon)) = (parts[0].parse::<f64>(), parts[1].parse::<f64>()) {
            if validate_coordinates(lat, lon).is_ok() {
                return Ok(vec![serde_json::json!({
                    "name": format!("{lat:.4}, {lon:.4}"),
                    "subtitle": format!("{lat:.4}°, {lon:.4}°"),
                    "display": format!("Coordinates ({lat:.4}°, {lon:.4}°)"),
                    "latitude": lat,
                    "longitude": lon,
                    "source": "coordinates"
                })]);
            }
        }
    }

    let client = weather_http_client();
    let mut out: Vec<Value> = Vec::new();
    let mut seen: HashSet<(i64, i64)> = HashSet::new();

    // 1. Open-Meteo Geocoding (fast cities, regions, and IANA timezone)
    let om_res = client
        .get("https://geocoding-api.open-meteo.com/v1/search")
        .timeout(Duration::from_secs(6))
        .query(&[
            ("name", clean),
            ("count", "6"),
            ("language", "en"),
            ("format", "json"),
        ])
        .send()
        .await;
    if let Ok(resp) = om_res {
        if resp.status().is_success() {
            if let Ok(json) = resp.json::<Value>().await {
                if let Some(items) = json.get("results").and_then(|v| v.as_array()) {
                    for it in items {
                        let Some(lat) = it.get("latitude").and_then(|v| v.as_f64()) else { continue };
                        let Some(lon) = it.get("longitude").and_then(|v| v.as_f64()) else { continue };
                        if !lat.is_finite() || !lon.is_finite() {
                            continue;
                        }
                        let key = ((lat * 50.0).round() as i64, (lon * 50.0).round() as i64);
                        if !seen.insert(key) {
                            continue;
                        }
                        let name = it.get("name").and_then(|v| v.as_str()).unwrap_or(clean);
                        let admin1 = it.get("admin1").and_then(|v| v.as_str()).unwrap_or("");
                        let admin2 = it.get("admin2").and_then(|v| v.as_str()).unwrap_or("");
                        let country = it.get("country").and_then(|v| v.as_str()).unwrap_or("");
                        let tz = it.get("timezone").and_then(|v| v.as_str());
                        let sub_parts: Vec<&str> = [admin2, admin1, country]
                            .into_iter()
                            .filter(|s| !s.is_empty() && !s.eq_ignore_ascii_case(name))
                            .collect();
                        let subtitle = if sub_parts.is_empty() {
                            name.to_string()
                        } else {
                            format!(
                                "{name}, {}",
                                sub_parts
                                    .iter()
                                    .take(2)
                                    .copied()
                                    .collect::<Vec<_>>()
                                    .join(", ")
                            )
                        };
                        let display = if sub_parts.is_empty() {
                            name.to_string()
                        } else {
                            format!("{name}, {}", sub_parts.join(", "))
                        };
                        out.push(serde_json::json!({
                            "name": name,
                            "subtitle": subtitle,
                            "display": display,
                            "country": country,
                            "admin1": admin1,
                            "latitude": (lat * 10000.0).round() / 10000.0,
                            "longitude": (lon * 10000.0).round() / 10000.0,
                            "timezone": tz,
                            "source": "open_meteo"
                        }));
                    }
                }
            }
        }
    }

    // 2. OSM Nominatim (Indonesian kelurahan, kecamatan, streets, & residential estates)
    if out.len() < 5 || clean.contains(',') || clean.split_whitespace().count() >= 2 {
        let nom_res = client
            .get("https://nominatim.openstreetmap.org/search")
            .timeout(Duration::from_secs(6))
            .query(&[
                ("q", clean),
                ("format", "jsonv2"),
                ("addressdetails", "1"),
                ("limit", "5"),
            ])
            .send()
            .await;
        if let Ok(resp) = nom_res {
            if resp.status().is_success() {
                if let Ok(items) = resp.json::<Vec<Value>>().await {
                    for it in items {
                        let lat = it
                            .get("lat")
                            .and_then(|v| v.as_str())
                            .and_then(|s| s.parse::<f64>().ok());
                        let lon = it
                            .get("lon")
                            .and_then(|v| v.as_str())
                            .and_then(|s| s.parse::<f64>().ok());
                        let (Some(lat), Some(lon)) = (lat, lon) else { continue };
                        if !lat.is_finite() || !lon.is_finite() {
                            continue;
                        }
                        let key = ((lat * 50.0).round() as i64, (lon * 50.0).round() as i64);
                        if !seen.insert(key) {
                            continue;
                        }
                        let disp = it
                            .get("display_name")
                            .and_then(|v| v.as_str())
                            .unwrap_or(clean);
                        let addr = it.get("address").cloned().unwrap_or(Value::Null);
                        let pick = |keys: &[&str]| -> String {
                            for k in keys {
                                if let Some(s) = addr.get(*k).and_then(|v| v.as_str()) {
                                    if !s.trim().is_empty() {
                                        return s.trim().to_string();
                                    }
                                }
                            }
                            String::new()
                        };
                        let name = {
                            let n = it
                                .get("name")
                                .and_then(|v| v.as_str())
                                .unwrap_or("")
                                .trim();
                            if !n.is_empty() {
                                n.to_string()
                            } else {
                                let p = pick(&[
                                    "suburb",
                                    "village",
                                    "neighbourhood",
                                    "city_district",
                                    "town",
                                    "city",
                                ]);
                                if !p.is_empty() {
                                    p
                                } else {
                                    disp.split(',').next().unwrap_or(clean).trim().to_string()
                                }
                            }
                        };
                        let district = pick(&[
                            "city_district",
                            "suburb",
                            "village",
                            "town",
                            "city",
                            "county",
                        ]);
                        let state = pick(&["state", "region"]);
                        let country = pick(&["country"]);
                        let sub_parts: Vec<String> =
                            [name.clone(), district.clone(), state.clone()]
                                .into_iter()
                                .filter(|s| !s.is_empty())
                                .fold(Vec::new(), |mut acc, s| {
                                    if !acc.iter().any(|x: &String| x.eq_ignore_ascii_case(&s)) {
                                        acc.push(s);
                                    }
                                    acc
                                });
                        let subtitle = sub_parts
                            .into_iter()
                            .take(2)
                            .collect::<Vec<_>>()
                            .join(", ");
                        out.push(serde_json::json!({
                            "name": name,
                            "subtitle": if subtitle.is_empty() { name.clone() } else { subtitle },
                            "display": disp,
                            "country": country,
                            "admin1": state,
                            "latitude": (lat * 10000.0).round() / 10000.0,
                            "longitude": (lon * 10000.0).round() / 10000.0,
                            "source": "nominatim"
                        }));
                    }
                }
            }
        }
    }

    out.truncate(8);
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn wmo_code_labels_and_coordinate_validation() {
        assert_eq!(open_meteo_wmo_label(0), "Clear sky");
        assert_eq!(open_meteo_wmo_label(95), "Thunderstorm");
        assert_eq!(open_meteo_wmo_label(999), "Cloudy");
        assert!(validate_coordinates(-6.264, 107.1858).is_ok());
        assert!(validate_coordinates(95.0, 0.0).is_err());
        assert!(validate_coordinates(f64::NAN, 10.0).is_err());
    }
}
