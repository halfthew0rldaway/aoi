"""Shared, provenance-preserving weather access for chat and Ops Radar."""

from __future__ import annotations

import asyncio
import math
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Any

from web_intel.location_resolver import (
    ALIAS_TO_KEY as _ALIAS_TO_KEY,
    AMBIGUOUS_CANDIDATES as _AMBIGUOUS_CANDIDATES,
    GEOCODING_ALIASES as _GEOCODING_ALIASES,
    KNOWN_LOCATIONS as _KNOWN_LOCATIONS,
    NOMINATIM_SEARCH,
    OPEN_METEO_GEOCODING,
    parse_location_expression,
    resolve_location_structured,
    strip_admin_prefix as _strip_admin_prefix,
)

WIB = timezone(timedelta(hours=7))
OPEN_METEO_FORECAST = "https://api.open-meteo.com/v1/forecast"
MET_NO_FORECAST = "https://api.met.no/weatherapi/locationforecast/2.0/compact"
BMKG_FORECAST = "https://api.bmkg.go.id/publik/prakiraan-cuaca"
BMKG_NOWCAST_RSS = "https://www.bmkg.go.id/alerts/nowcast/id"
RAINVIEWER_MAPS = "https://api.rainviewer.com/public/weather-maps.json"

_MET_NO_SYMBOL_CONDITIONS = {
    "clearsky": "Clear sky",
    "fair": "Mainly clear",
    "partlycloudy": "Partly cloudy",
    "cloudy": "Overcast",
    "fog": "Fog",
    "lightrain": "Slight rain",
    "rain": "Moderate rain",
    "heavyrain": "Heavy rain",
    "lightrainshowers": "Slight rain showers",
    "rainshowers": "Moderate rain showers",
    "heavyrainshowers": "Violent rain showers",
    "lightrainandthunder": "Thunderstorm",
    "rainandthunder": "Thunderstorm",
    "heavyrainandthunder": "Heavy thunderstorm",
    "lightrainshowersandthunder": "Thunderstorm",
    "rainshowersandthunder": "Thunderstorm",
    "heavyrainshowersandthunder": "Heavy thunderstorm",
}


class _ProviderCircuitBreaker:
    """Lightweight per-provider circuit breaker & health tracker."""

    def __init__(self, *, failure_threshold: int = 3, open_seconds: float = 60.0) -> None:
        self.failure_threshold = failure_threshold
        self.open_seconds = open_seconds
        self._state: dict[str, dict[str, Any]] = {}

    def is_open(self, provider: str) -> bool:
        entry = self._state.get(provider)
        if not entry:
            return False
        open_until = float(entry.get("open_until") or 0.0)
        if open_until > time.monotonic():
            return True
        if open_until > 0.0:
            # Half-open: allow one probe
            entry["open_until"] = 0.0
        return False

    def record_success(self, provider: str) -> None:
        self._state[provider] = {"failures": 0, "open_until": 0.0, "last_error": None}

    def record_failure(self, provider: str, error: str) -> None:
        entry = self._state.setdefault(provider, {"failures": 0, "open_until": 0.0, "last_error": None})
        entry["failures"] = int(entry.get("failures") or 0) + 1
        entry["last_error"] = str(error)[:160]
        if entry["failures"] >= self.failure_threshold:
            entry["open_until"] = time.monotonic() + self.open_seconds

    def snapshot(self) -> dict[str, dict[str, Any]]:
        now = time.monotonic()
        return {
            name: {
                "healthy": float(st.get("open_until") or 0.0) <= now and int(st.get("failures") or 0) == 0,
                "circuit_open": float(st.get("open_until") or 0.0) > now,
                "consecutive_failures": int(st.get("failures") or 0),
                "last_error": st.get("last_error"),
            }
            for name, st in self._state.items()
        }


def _classify_provider_error(error_text: Any) -> tuple[str, bool]:
    """Return (error_code, retryable) for structured diagnostics."""
    msg = str(error_text or "").casefold()
    if "429" in msg or "rate limit" in msg or "too many requests" in msg:
        return "rate_limited", False
    if "timeout" in msg or "timed out" in msg:
        return "timeout", True
    if "500" in msg or "502" in msg or "503" in msg or "504" in msg or "server error" in msg:
        return "provider_http_5xx", True
    if "401" in msg or "403" in msg:
        return "authentication_error", False
    if "json" in msg or "xml" in msg or "parse" in msg or "invalid" in msg:
        return "invalid_response", False
    if "ssrf" in msg or "blocked" in msg:
        return "ssrf_blocked", False
    if "circuit" in msg:
        return "circuit_open", True
    return "network_or_provider_error", True


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))
_WMO_CONDITIONS = {
    0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Depositing rime fog", 51: "Light drizzle", 53: "Moderate drizzle",
    55: "Dense drizzle", 56: "Light freezing drizzle", 57: "Dense freezing drizzle",
    61: "Slight rain", 63: "Moderate rain", 65: "Heavy rain", 66: "Light freezing rain",
    67: "Heavy freezing rain", 71: "Slight snow", 73: "Moderate snow", 75: "Heavy snow",
    77: "Snow grains", 80: "Slight rain showers", 81: "Moderate rain showers",
    82: "Violent rain showers", 85: "Slight snow showers", 86: "Heavy snow showers",
    95: "Thunderstorm", 96: "Thunderstorm with slight hail", 97: "Heavy thunderstorm",
    99: "Thunderstorm with heavy hail",
}

_INDONESIAN_ADMIN_PREFIX_RE = re.compile(
    r"^(?:kota|kabupaten|kab\.?|kecamatan|kec\.?|kelurahan|kel\.?|desa)\s+",
    re.IGNORECASE,
)
_INDONESIA_HINT_RE = re.compile(
    r"\b(?:indonesia|jabodetabek|jakarta|dki|jawa\s+(?:barat|tengah|timur)|banten|bekasi|depok|bogor|"
    r"tangerang|cikarang|bandung|surabaya|semarang|yogyakarta|jogja|yogya|bali|denpasar|medan|makassar|"
    r"palembang|malang|solo|surakarta|jayapura|ambon|manado|balikpapan|samarinda|pontianak|batam|pekanbaru)\b",
    re.IGNORECASE,
)
_INTL_HINT_RE = re.compile(
    r"\b(?:japan|tokyo|osaka|kyoto|singapore|malaysia|kuala\s+lumpur|thailand|bangkok|vietnam|korea|seoul|"
    r"china|taiwan|usa|united\s+states|new\s+york|los\s+angeles|san\s+francisco|chicago|london|uk|"
    r"united\s+kingdom|france|paris|germany|berlin|netherlands|amsterdam|australia|sydney|melbourne|canada|india|dubai)\b",
    re.IGNORECASE,
)
_PRECISE_LOCATION_MARKERS = re.compile(
    r"(?:\b(?:jalan|jl\.?|street|st\.?|road|rd\.?|avenue|ave\.?|gang|gg\.?|rt|rw|unit|apartment|apt\.?|house number)\b|"
    r"\b\d{4,6}\b|@)",
    re.IGNORECASE,
)


def _strip_admin_prefix(name: str) -> str:
    stripped = _INDONESIAN_ADMIN_PREFIX_RE.sub("", " ".join(str(name or "").split())).strip()
    return stripped or name


def _format_utc_offset(offset_seconds: Any) -> str | None:
    num = _as_number(offset_seconds)
    if num is None:
        return None
    total = int(num)
    sign = "+" if total >= 0 else "-"
    abs_sec = abs(total)
    hrs, rem = divmod(abs_sec, 3600)
    mins = rem // 60
    return f"UTC{sign}{hrs:02d}:{mins:02d}"


def _as_number(value: Any) -> float | int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return int(number) if number.is_integer() else number


def _parse_datetime(value: str | None, *, naive_timezone: timezone = WIB) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=naive_timezone)
    return parsed.astimezone(WIB)


def _format_datetime(value: datetime | None) -> str | None:
    return value.isoformat(timespec="seconds") if value else None


def _provider_meta(source: str, fetched: dict[str, Any], source_url: str) -> dict[str, Any]:
    return {
        "source": source,
        "source_url": source_url,
        "source_status": fetched.get("source_status", "unavailable"),
        "retrieved_at": fetched.get("retrieved_at"),
        "validated_at": fetched.get("validated_at"),
        "cache_age_seconds": fetched.get("cache_age_seconds"),
        "freshness": fetched.get("freshness", "unavailable"),
        "trust_level": "untrusted_external_web",
    }


class WeatherIntelligence:
    """Coordinates Open-Meteo, BMKG, and MET Norway fallback forecasts with circuit breakers."""

    def __init__(self, web_intel: Any, *, extra_aliases: dict[str, str] | None = None) -> None:
        self.web_intel = web_intel
        self.extra_aliases: dict[str, str] = {
            " ".join(str(k).casefold().split()): str(v).strip()
            for k, v in (extra_aliases or {}).items()
            if str(k).strip() and str(v).strip()
        }
        self._breaker = _ProviderCircuitBreaker()

    def get_provider_health(self) -> dict[str, dict[str, Any]]:
        """Return live per-provider health and circuit-breaker status."""
        return self._breaker.snapshot()

    def get_latest_cached_update(self) -> dict[str, Any]:
        """Return cached weather timestamps without contacting a provider."""
        return self.web_intel.get_structured_cache_metadata()

    async def get_multi_weather(
        self,
        locations: list[str],
        *,
        window_start: str | None = None,
        window_end: str | None = None,
        refresh: bool = False,
    ) -> dict[str, Any]:
        """Fetch weather for an arbitrary collection of 1..12 locations."""
        cleaned = [str(loc).strip() for loc in locations if str(loc).strip()][:12]
        if not cleaned:
            return {"ok": False, "status": "unavailable", "locations": [], "error": "No locations supplied."}
        if len(cleaned) == 1:
            return await self.get_weather(
                cleaned[0],
                window_start=window_start,
                window_end=window_end,
                refresh=refresh,
            )
        results = await asyncio.gather(
            *(
                self.get_weather(loc, window_start=window_start, window_end=window_end, refresh=refresh)
                for loc in cleaned
            ),
            return_exceptions=True,
        )
        location_results = [
            item if isinstance(item, dict) else {"ok": False, "status": "unavailable", "location": {"requested": label}, "error": str(item)}
            for label, item in zip(cleaned, results, strict=False)
        ]
        usable_count = sum(item.get("ok") is True for item in location_results)
        return {
            "ok": usable_count > 0,
            "status": "ok" if usable_count == len(location_results) else "partial" if usable_count else "unavailable",
            "coverage": {"requested": len(location_results), "usable": usable_count},
            "locations": location_results,
            "trust_level": "untrusted_external_web",
        }

    async def get_weather(
        self,
        location: str,
        *,
        window_start: str | None = None,
        window_end: str | None = None,
        refresh: bool = False,
    ) -> dict[str, Any]:
        requested = " ".join(str(location or "").strip().split())
        normalized = requested.casefold()
        if (window_start and _parse_datetime(window_start) is None) or (window_end and _parse_datetime(window_end) is None):
            return {
                "ok": False,
                "status": "invalid_window",
                "result_state": "invalid_response",
                "location": {"requested": requested},
                "error": "Forecast window timestamps must be valid ISO 8601 values.",
                "diagnostics": {
                    "failure_stage": "temporal_interpretation",
                    "error_code": "invalid_window",
                    "provider": None,
                    "canonical_location": None,
                    "original_location": requested,
                    "retryable": False,
                    "fallback_attempts": [],
                    "safe_explanation": "Rentang waktu prakiraan tidak valid.",
                },
            }
        if normalized in _AMBIGUOUS_CANDIDATES:
            return {
                "ok": False,
                "status": "ambiguous",
                "result_state": "ambiguous_location",
                "location": {"requested": requested},
                "candidates": _AMBIGUOUS_CANDIDATES[normalized],
                "message": f"Specify which {requested} you mean before I check weather.",
                "diagnostics": {
                    "failure_stage": "location_resolution",
                    "error_code": "ambiguous_location",
                    "provider": None,
                    "canonical_location": None,
                    "original_location": requested,
                    "retryable": False,
                    "fallback_attempts": [],
                    "safe_explanation": f"Lokasi '{requested}' memiliki lebih dari satu wilayah administrasi.",
                },
            }

        point = await self._resolve_location(requested)
        if point.get("status") == "ambiguous":
            return {
                "ok": False,
                "status": "ambiguous",
                "result_state": "ambiguous_location",
                "location": {"requested": requested},
                "candidates": point["candidates"],
                "diagnostics": {
                    "failure_stage": "location_resolution",
                    "error_code": point.get("error_code") or "ambiguous_location",
                    "provider": "geocoder",
                    "canonical_location": None,
                    "original_location": requested,
                    "retryable": False,
                    "fallback_attempts": [],
                    "safe_explanation": f"Lokasi '{requested}' masih ambigu dan perlu diperjelas.",
                },
            }
        if point.get("status") != "resolved":
            return {
                "ok": False,
                "status": "unavailable",
                "result_state": "unavailable",
                "location": {"requested": requested},
                "providers": {},
                "error": point.get("error") or "Location could not be resolved.",
                "diagnostics": {
                    "failure_stage": point.get("failure_stage") or "location_resolution",
                    "error_code": point.get("error_code") or "location_not_found",
                    "provider": "location_resolver",
                    "canonical_location": None,
                    "original_location": requested,
                    "retryable": False,
                    "fallback_attempts": ["local_admin_registry", "open_meteo_geocoding", "nominatim_osm"],
                    "safe_explanation": point.get("error") or f"Lokasi '{requested}' belum berhasil dikenali.",
                },
            }

        providers: dict[str, Any] = {}
        fallback_attempts: list[str] = []
        open_task = self._get_open_meteo(point, window_start, window_end, refresh)
        bmkg_task = self._get_bmkg(point, window_start, window_end, refresh) if point.get("adm4") else None
        task_results = await asyncio.gather(
            open_task,
            bmkg_task if bmkg_task is not None else asyncio.sleep(0, result=None),
            return_exceptions=True,
        )
        open_result, bmkg_result = task_results
        if isinstance(open_result, dict):
            providers["open_meteo"] = open_result
        else:
            providers["open_meteo"] = self._provider_unavailable(
                "Open-Meteo", OPEN_METEO_FORECAST, str(open_result)
            )
        if point.get("adm4"):
            if isinstance(bmkg_result, dict):
                providers["bmkg"] = bmkg_result
            else:
                providers["bmkg"] = self._provider_unavailable("BMKG", self._bmkg_url(point["adm4"]), str(bmkg_result))

        for provider in providers.values():
            provider["usable"] = self._provider_has_usable_weather(provider)

        # Automatic secondary global forecast fallback (MET Norway) when Open-Meteo is unavailable/unusable
        if not (providers.get("open_meteo") or {}).get("usable") and point.get("latitude") is not None and point.get("longitude") is not None:
            fallback_attempts.append("met_no")
            try:
                met_result = await self._get_met_no(point, window_start, window_end, refresh)
            except Exception as met_exc:
                met_result = self._provider_unavailable("MET Norway", MET_NO_FORECAST, str(met_exc))
            met_result["usable"] = self._provider_has_usable_weather(met_result)
            if met_result.get("usable") or not any(p.get("usable") for p in providers.values()):
                providers["met_no"] = met_result

        usable_providers = [p for p in providers.values() if isinstance(p, dict) and p.get("usable")]
        ok = bool(usable_providers)
        all_stale = ok and all(str(p.get("freshness") or "").casefold() == "stale" for p in usable_providers)
        partial_providers = ok and len(usable_providers) < len(providers)
        if ok:
            result_state = "stale" if all_stale else ("partial" if partial_providers or point.get("broader_fallback") else "available")
        else:
            err_codes = [_classify_provider_error(p.get("error"))[0] for p in providers.values() if isinstance(p, dict)]
            result_state = "invalid_response" if err_codes and all(c == "invalid_response" for c in err_codes) else "provider_error"

        om_p = providers.get("open_meteo") if isinstance(providers.get("open_meteo"), dict) else {}
        tz_name = str(om_p.get("timezone") or point.get("timezone") or "Asia/Jakarta")
        tz_abbr = om_p.get("timezone_abbreviation") or point.get("timezone_abbreviation")
        utc_off = om_p.get("utc_offset_seconds")
        loc_precision = str(
            point.get("precision")
            or ("representative_area" if point.get("representative") else "geocoded")
        )
        result: dict[str, Any] = {
            "ok": ok,
            "status": "ok" if ok else "unavailable",
            "result_state": result_state,
            "location": {
                "requested": requested,
                "resolved": point["display"],
                "name": point["name"],
                "latitude": point.get("latitude"),
                "longitude": point.get("longitude"),
                "precision": loc_precision,
                "bmkg_adm4": point.get("adm4"),
                "country_code": point.get("country_code"),
                "country": point.get("country"),
                "admin1": point.get("admin1"),
                "admin2": point.get("admin2"),
                "hierarchy": point.get("hierarchy"),
                "broader_fallback": bool(point.get("broader_fallback")),
                "resolution_source": point.get("resolution_source"),
                "resolution_confidence": point.get("confidence"),
                "resolution_explanation": point.get("resolution_explanation"),
                "verified_at": point.get("verified_at"),
                "timezone": tz_name,
                "timezone_abbreviation": tz_abbr,
                "utc_offset_seconds": utc_off,
            },
            "providers": providers,
            "window": {"start": window_start, "end": window_end, "timezone": tz_name},
            "fallback_used": bool(fallback_attempts and any(providers.get(k, {}).get("usable") for k in fallback_attempts)),
            "provider_health": self._breaker.snapshot(),
            "trust_level": "untrusted_external_web",
        }
        if not ok:
            failed_reasons = [
                f"{p.get('source') or k}: {p.get('error') or 'unavailable'}"
                for k, p in providers.items()
                if isinstance(p, dict) and not p.get("usable")
            ]
            first_err = next((p.get("error") for p in providers.values() if isinstance(p, dict) and p.get("error")), "unavailable")
            err_code, retryable = _classify_provider_error(first_err)
            result["error"] = (
                "Weather providers returned no usable temperature, condition, wind, or precipitation values."
                + (f" ({'; '.join(failed_reasons[:2])})" if failed_reasons else "")
            )
            result["diagnostics"] = {
                "failure_stage": "provider_response" if err_code == "invalid_response" else "network_request",
                "error_code": err_code,
                "provider": ", ".join(providers.keys()),
                "canonical_location": point["display"],
                "original_location": requested,
                "retryable": retryable,
                "fallback_attempts": fallback_attempts,
                "safe_explanation": (
                    f"Lokasi {point['display']} berhasil dikenali, tetapi penyedia cuaca belum mengembalikan data yang valid."
                ),
            }
        elif fallback_attempts or point.get("broader_fallback") or all_stale:
            result["diagnostics"] = {
                "failure_stage": None,
                "error_code": "stale_cache" if all_stale else ("broader_area_fallback" if point.get("broader_fallback") else "fallback_provider_used"),
                "provider": ", ".join(k for k, p in providers.items() if isinstance(p, dict) and p.get("usable")),
                "canonical_location": point["display"],
                "original_location": requested,
                "retryable": False,
                "fallback_attempts": fallback_attempts,
                "safe_explanation": (
                    point.get("resolution_explanation")
                    if point.get("broader_fallback")
                    else "Menggunakan penyedia cadangan atau data tersimpan karena penyedia utama sedang terganggu."
                ),
            }
        if "open_meteo" in providers and "bmkg" in providers:
            comparison = self._providers_disagree(providers["open_meteo"], providers["bmkg"])
            result["provider_comparison"] = comparison
            result["provider_disagreement"] = (
                comparison["status"] == "disagree"
                if comparison["status"] in {"agree", "disagree"}
                else None
            )
        return result

    async def get_commute_weather(
        self,
        origin: str,
        destination: str,
        *,
        departure_time: str | None = None,
        arrival_time: str | None = None,
        refresh: bool = False,
    ) -> dict[str, Any]:
        requested_origin = str(origin or "").strip()
        requested_destination = str(destination or "").strip()
        if not requested_origin or not requested_destination:
            return {"ok": False, "status": "unavailable", "error": "Both origin and destination are required."}

        route_points = self._corridor_points(requested_origin, requested_destination)
        now = datetime.now(WIB)
        start = _parse_datetime(departure_time) if departure_time else now
        if arrival_time:
            end = _parse_datetime(arrival_time)
        elif departure_time:
            # Evaluate the first forecast hour after departure without claiming an arrival time.
            end = start + timedelta(hours=1) if start else None
        else:
            end = start + timedelta(hours=6)
        if (departure_time and start is None) or (arrival_time and end is None):
            return {
                "ok": False,
                "status": "invalid_window",
                "error": "Departure and arrival timestamps must be valid ISO 8601 values.",
            }
        if start and end and end < start:
            return {"ok": False, "status": "invalid_window", "error": "Arrival time must be after departure time."}

        weather = await asyncio.gather(
            *(
                self.get_weather(point, window_start=_format_datetime(start), window_end=_format_datetime(end), refresh=refresh)
                for point in route_points
            ),
            return_exceptions=True,
        )
        stops: list[dict[str, Any]] = []
        for label, result in zip(route_points, weather, strict=False):
            if isinstance(result, Exception):
                stops.append({"requested_location": label, "ok": False, "status": "unavailable", "error": str(result)})
                continue
            stops.append({"requested_location": label, **result})

        # For arbitrary long corridors (>15 km) with only 2 points, sample a geographically valid corridor midpoint
        # and label it explicitly as a corridor approximation (never claiming road-route geometry).
        corridor_midpoint_added = False
        if len(stops) == 2 and all(s.get("ok") for s in stops):
            loc0 = stops[0].get("location") or {}
            loc1 = stops[1].get("location") or {}
            lat0, lon0 = _as_number(loc0.get("latitude")), _as_number(loc0.get("longitude"))
            lat1, lon1 = _as_number(loc1.get("latitude")), _as_number(loc1.get("longitude"))
            if lat0 is not None and lon0 is not None and lat1 is not None and lon1 is not None:
                dist_km = _haversine_km(float(lat0), float(lon0), float(lat1), float(lon1))
                if dist_km >= 15.0:
                    mid_lat = round((float(lat0) + float(lat1)) / 2.0, 4)
                    mid_lon = round((float(lon0) + float(lon1)) / 2.0, 4)
                    mid_label = f"Mid-corridor ({mid_lat:.2f}, {mid_lon:.2f})"
                    try:
                        mid_res = await self.get_weather(
                            f"{mid_lat}, {mid_lon}",
                            window_start=_format_datetime(start),
                            window_end=_format_datetime(end),
                            refresh=refresh,
                        )
                        if isinstance(mid_res, dict) and mid_res.get("ok"):
                            mid_res["location"]["name"] = mid_label
                            mid_res["location"]["resolved"] = f"Corridor midpoint approximation ({mid_lat:.3f}°, {mid_lon:.3f}°)"
                            mid_res["location"]["precision"] = "corridor_approximation"
                            stops.insert(1, {"requested_location": mid_label, **mid_res})
                            route_points = [route_points[0], mid_label, route_points[1]]
                            corridor_midpoint_added = True
                    except Exception:
                        pass

        requested_hours = self._window_hour_labels(stops, start, end)
        risks = [self._rain_risk(stop) for stop in stops]
        known_risks = [risk for risk in risks if risk != "unknown"]
        incomplete_stops = any(
            not stop.get("ok") or risk == "unknown"
            for stop, risk in zip(stops, risks, strict=False)
        )
        risk_rank = {"unknown": -1, "low": 0, "moderate": 1, "high": 2}
        highest_idx = max(range(len(stops)), key=lambda i: risk_rank.get(risks[i], -1)) if stops else None
        highest_segment = (
            {
                "location": str((stops[highest_idx].get("location") or {}).get("resolved") or stops[highest_idx].get("requested_location") or ""),
                "risk": risks[highest_idx],
            }
            if highest_idx is not None and risks[highest_idx] != "unknown"
            else None
        )
        aggregate_risk = (
            "unknown"
            if incomplete_stops or not known_risks
            else max(known_risks, key={"low": 0, "moderate": 1, "high": 2}.get)
        )
        successful = any(stop.get("ok") and risk != "unknown" for stop, risk in zip(stops, risks, strict=False))
        origin_tz = next(
            (
                str((stop.get("location") or {}).get("timezone") or "")
                for stop in stops
                if isinstance(stop, dict) and (stop.get("location") or {}).get("timezone")
            ),
            "Asia/Jakarta",
        )
        return {
            "ok": successful,
            "status": "partial" if successful and incomplete_stops else "ok" if successful else "unavailable",
            "result_state": "partial" if successful and incomplete_stops else ("available" if successful else "unavailable"),
            "route": {
                "origin": requested_origin,
                "destination": requested_destination,
                "points": route_points,
                "route_geometry": "corridor_approximation",
                "corridor_note": (
                    "Sampled representative corridor points (straight-line corridor approximation, not live road-routing geometry)."
                    if corridor_midpoint_added or len(route_points) >= 2
                    else ""
                ),
            },
            "window": {
                "departure_time": _format_datetime(start) if departure_time else None,
                "arrival_time": _format_datetime(end) if arrival_time else None,
                "evaluated_from": _format_datetime(start),
                "evaluated_through": _format_datetime(end),
                "timezone": origin_tz,
                "hourly_valid_times": requested_hours,
                **(
                    {"forecast_window_note": "The one-hour period after departure is a weather look-ahead, not an estimated journey duration."}
                    if departure_time and not arrival_time
                    else {}
                ),
            },
            "stops": stops,
            "weather_risk": {
                "level": aggregate_risk,
                "highest_risk_segment": highest_segment,
                "basis": "inference from provider rain probability and precipitation measurements",
                "complete_route_coverage": not incomplete_stops,
                "traffic_status": "unavailable",
            },
            "traffic_status": "unavailable",
            "trust_level": "untrusted_external_web",
        }

    async def get_warnings(self, provinces: list[str], *, refresh: bool = False) -> dict[str, Any]:
        requested = [str(province).strip() for province in provinces if str(province).strip()]
        fetched = await self.web_intel.fetch_structured(
            BMKG_NOWCAST_RSS,
            response_format="xml",
            ttl_seconds=300,
            stale_max_age_seconds=900,
            force_refresh=refresh,
        )
        meta = _provider_meta("BMKG CAP Nowcast", fetched, BMKG_NOWCAST_RSS)
        if not fetched.get("ok") or not isinstance(fetched.get("data"), str):
            return {
                "ok": False,
                "status": "unavailable",
                "provider": meta,
                "provinces": requested,
                "warnings": None,
                "error": fetched.get("error") or "BMKG nowcast feed unavailable",
                "trust_level": "untrusted_external_web",
            }

        try:
            root = ET.fromstring(fetched["data"])
        except ET.ParseError as exc:
            return {
                "ok": False,
                "status": "unavailable",
                "provider": meta,
                "provinces": requested,
                "warnings": None,
                "error": f"Invalid BMKG CAP feed: {exc}",
                "trust_level": "untrusted_external_web",
            }

        if _local_name(root.tag).lower() not in {"alert", "rss", "feed", "rdf"}:
            return {
                "ok": False,
                "status": "unavailable",
                "provider": meta,
                "provinces": requested,
                "warnings": None,
                "error": "BMKG nowcast response was not an RSS/Atom feed or CAP alert.",
                "trust_level": "untrusted_external_web",
            }

        entries = self._rss_cap_entries(root, BMKG_NOWCAST_RSS)
        if _local_name(root.tag).lower() == "alert":
            entries = [{"url": BMKG_NOWCAST_RSS, "title": "", "description": ""}]
        target_entries = sorted(
            (entry for entry in entries if self._rss_entry_relevance(entry, requested) > 0),
            key=lambda entry: self._rss_entry_relevance(entry, requested),
            reverse=True,
        )
        alerts: list[dict[str, Any]] = []
        failures: list[str] = []
        alert_urls: list[str] = []
        for entry in target_entries:
            url = str(entry.get("url") or "")
            parts = urllib.parse.urlsplit(url)
            if (
                parts.scheme != "https"
                or parts.hostname not in {"bmkg.go.id", "www.bmkg.go.id"}
                or not parts.path.startswith("/alerts/")
            ):
                failures.append(url or "invalid BMKG CAP link")
                continue
            alert_urls.append(url)
        truncated = len(alert_urls) > 12
        if truncated:
            failures.append(f"CAP feed truncated: {len(alert_urls) - 12} matching alert link(s) were not fetched")
        selected_urls = alert_urls[:12]
        if selected_urls:
            cap_results = await asyncio.gather(
                *(
                    self.web_intel.fetch_structured(
                        url,
                        response_format="xml",
                        ttl_seconds=300,
                        stale_max_age_seconds=900,
                        force_refresh=refresh,
                    )
                    for url in selected_urls
                ),
                return_exceptions=True,
            )
            for url, cap in zip(selected_urls, cap_results, strict=False):
                if isinstance(cap, Exception) or not cap.get("ok"):
                    failures.append(url)
                    continue
                parsed_alerts = self._parse_cap(str(cap.get("data") or ""), url, cap)
                if parsed_alerts is None:
                    failures.append(url)
                    continue
                alerts.extend(parsed_alerts)

        superseded: set[tuple[str, str]] = set()
        for alert in alerts:
            if alert.get("msg_type") not in {"Update", "Cancel"}:
                continue
            for reference in alert.get("references") or []:
                if isinstance(reference, dict) and reference.get("identifier"):
                    superseded.add((
                        str(reference.get("sender") or "").casefold(),
                        str(reference["identifier"]).casefold(),
                    ))

        now = datetime.now(timezone.utc)
        active: list[dict[str, Any]] = []
        for alert in alerts:
            if alert.get("msg_type") == "Cancel":
                continue
            if (
                str(alert.get("sender") or "").casefold(),
                str(alert.get("identifier") or "").casefold(),
            ) in superseded:
                continue
            start = _parse_datetime(alert.get("effective"))
            end = _parse_datetime(alert.get("expires"))
            if start and start.astimezone(timezone.utc) > now:
                continue
            if end and end.astimezone(timezone.utc) < now:
                continue
            if self._alert_matches_provinces(alert, requested):
                active.append(alert)
        incomplete = bool(failures or truncated)
        status = "partial" if incomplete else "ok"
        verified_warnings: list[dict[str, Any]] | None = active if not incomplete or active else None
        return {
            "ok": not incomplete,
            "status": status,
            "provider": meta,
            "provinces": requested,
            "warnings": verified_warnings,
            "warnings_verified_at": fetched.get("validated_at") or fetched.get("retrieved_at"),
            "warning_count": len(verified_warnings) if verified_warnings is not None else None,
            "failed_cap_urls": failures,
            "cap_links_truncated": truncated,
            "trust_level": "untrusted_external_web",
        }

    async def _resolve_location(self, requested: str) -> dict[str, Any]:
        return await resolve_location_structured(
            requested,
            self.web_intel,
            extra_aliases=self.extra_aliases,
            allow_broader_fallback=True,
        )

    async def _fetch_with_resilience(
        self,
        provider_key: str,
        url: str,
        *,
        response_format: str,
        ttl_seconds: int,
        stale_max_age_seconds: int,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        if self._breaker.is_open(provider_key):
            return {
                "ok": False,
                "url": url,
                "source_status": "unavailable",
                "freshness": "unavailable",
                "error": f"{provider_key} circuit breaker open after repeated failures",
            }
        fetched = await self.web_intel.fetch_structured(
            url,
            response_format=response_format,
            ttl_seconds=ttl_seconds,
            stale_max_age_seconds=stale_max_age_seconds,
            force_refresh=force_refresh,
        )
        if not fetched.get("ok"):
            err_code, retryable = _classify_provider_error(fetched.get("error"))
            if retryable and err_code in {"timeout", "provider_http_5xx"}:
                await asyncio.sleep(0.15)
                fetched = await self.web_intel.fetch_structured(
                    url,
                    response_format=response_format,
                    ttl_seconds=ttl_seconds,
                    stale_max_age_seconds=stale_max_age_seconds,
                    force_refresh=force_refresh,
                )
        if fetched.get("ok"):
            self._breaker.record_success(provider_key)
        else:
            self._breaker.record_failure(provider_key, str(fetched.get("error") or "unavailable"))
        return fetched

    async def _get_met_no(
        self,
        point: dict[str, Any],
        window_start: str | None,
        window_end: str | None,
        refresh: bool,
    ) -> dict[str, Any]:
        """Secondary global hourly forecast fallback via MET Norway Locationforecast 2.0."""
        lat = _as_number(point.get("latitude"))
        lon = _as_number(point.get("longitude"))
        if lat is None or lon is None:
            return self._provider_unavailable("MET Norway", MET_NO_FORECAST, "location coordinates unavailable")
        params = urllib.parse.urlencode({"lat": f"{float(lat):.4f}", "lon": f"{float(lon):.4f}"})
        url = f"{MET_NO_FORECAST}?{params}"
        fetched = await self._fetch_with_resilience(
            "met_no",
            url,
            response_format="json",
            ttl_seconds=1800,
            stale_max_age_seconds=6 * 3600,
            force_refresh=refresh,
        )
        meta = _provider_meta("MET Norway", fetched, url)
        data = fetched.get("data")
        if not fetched.get("ok") or not isinstance(data, dict):
            return {"ok": False, **meta, "error": fetched.get("error") or "MET Norway forecast unavailable", "current": None, "hourly": None}
        props = data.get("properties") if isinstance(data.get("properties"), dict) else {}
        timeseries = props.get("timeseries") if isinstance(props.get("timeseries"), list) else []
        if not timeseries:
            return {"ok": False, **meta, "error": "MET Norway returned empty timeseries", "current": None, "hourly": None}

        now_wib = datetime.now(WIB)
        start_dt = _parse_datetime(window_start) or (now_wib - timedelta(hours=1))
        end_dt = _parse_datetime(window_end) or (now_wib + timedelta(hours=24))

        def _met_symbol_to_condition(sym: Any) -> str | None:
            if not sym:
                return None
            base = str(sym).split("_", 1)[0].casefold()
            return _MET_NO_SYMBOL_CONDITIONS.get(base, base.replace("_", " ").capitalize())

        hours: list[dict[str, Any]] = []
        current_entry: dict[str, Any] | None = None
        for row in timeseries:
            if not isinstance(row, dict):
                continue
            parsed = _parse_datetime(row.get("time"), naive_timezone=timezone.utc)
            if not parsed:
                continue
            rdata = row.get("data") if isinstance(row.get("data"), dict) else {}
            instant = ((rdata.get("instant") or {}).get("details") or {})
            next_1h = rdata.get("next_1_hours") or {}
            next_6h = rdata.get("next_6_hours") or {}
            sym = ((next_1h.get("summary") or {}).get("symbol_code")) or ((next_6h.get("summary") or {}).get("symbol_code"))
            precip_1h = _as_number((next_1h.get("details") or {}).get("precipitation_amount"))
            wind_ms = _as_number(instant.get("wind_speed"))
            wind_kmh = round(float(wind_ms) * 3.6, 1) if wind_ms is not None else None
            cond = _met_symbol_to_condition(sym)
            item = {
                "valid_at": parsed.strftime("%Y-%m-%dT%H:%M"),
                "data_kind": "forecast",
                "temperature_c": _as_number(instant.get("air_temperature")),
                "humidity_pct": _as_number(instant.get("relative_humidity")),
                "wind_speed_kmh": wind_kmh,
                "wind_direction_deg": _as_number(instant.get("wind_from_direction")),
                "cloud_cover_pct": _as_number(instant.get("cloud_area_fraction")),
                "pressure_msl_hpa": _as_number(instant.get("air_pressure_at_sea_level")),
                "precipitation_mm": precip_1h,
                "precipitation_probability_pct": None,
                "precipitation_validity": "next_1_hour" if precip_1h is not None else "provider_interval_unspecified",
                "condition": cond,
            }
            if current_entry is None and parsed >= (now_wib - timedelta(hours=1)):
                current_entry = {
                    **item,
                    "data_kind": "model_current",
                    "observation_note": "MET Norway Locationforecast model-derived conditions; fallback provider.",
                }
            if start_dt <= parsed <= end_dt:
                hours.append(item)
                if len(hours) >= 24:
                    break

        return {
            "ok": bool(current_entry or hours),
            **meta,
            "data_kind": "model_forecast",
            "attribution": "Weather forecast from MET Norway (CC-BY 4.0)",
            "timezone": point.get("timezone") or "Asia/Jakarta",
            "current": current_entry,
            "hourly": hours,
        }

    async def _get_open_meteo(
        self,
        point: dict[str, Any],
        window_start: str | None,
        window_end: str | None,
        refresh: bool,
        *,
        include_history: bool = False,
        forecast_days: int = 7,
    ) -> dict[str, Any]:
        if point.get("latitude") is None or point.get("longitude") is None:
            return self._provider_unavailable("Open-Meteo", OPEN_METEO_FORECAST, "location coordinates unavailable")
        query_params: dict[str, Any] = {
            "latitude": point["latitude"],
            "longitude": point["longitude"],
            "current": (
                "temperature_2m,relative_humidity_2m,apparent_temperature,precipitation,rain,showers,"
                "weather_code,wind_speed_10m,wind_direction_10m,wind_gusts_10m,cloud_cover,"
                "pressure_msl,uv_index,visibility,dew_point_2m"
            ),
            "hourly": (
                "temperature_2m,relative_humidity_2m,apparent_temperature,precipitation_probability,"
                "precipitation,rain,showers,weather_code,wind_speed_10m,wind_direction_10m,"
                "wind_gusts_10m,cloud_cover,cloud_cover_low,cloud_cover_mid,cloud_cover_high,"
                "pressure_msl,uv_index,visibility,dew_point_2m"
            ),
            "daily": (
                "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,"
                "precipitation_sum,sunrise,sunset,wind_speed_10m_max"
            ),
            "timezone": "Asia/Jakarta" if point.get("adm4") else "auto",
            "forecast_days": max(1, min(7, int(forecast_days))),
            "wind_speed_unit": "kmh",
        }
        if include_history:
            query_params["past_days"] = 1
        params = urllib.parse.urlencode(query_params)
        url = f"{OPEN_METEO_FORECAST}?{params}"
        fetched = await self._fetch_with_resilience(
            "open_meteo",
            url,
            response_format="json",
            ttl_seconds=900,
            stale_max_age_seconds=3600,
            force_refresh=refresh,
        )
        meta = _provider_meta("Open-Meteo", fetched, url)
        if not fetched.get("ok") or not isinstance(fetched.get("data"), dict):
            return {"ok": False, **meta, "error": fetched.get("error") or "Open-Meteo forecast unavailable", "current": None, "hourly": None}
        data = fetched["data"]
        current = data.get("current") or {}
        current_code = _as_number(current.get("weather_code"))
        current_interval = _as_number(current.get("interval"))
        current_interval_seconds = int(current_interval) if current_interval and current_interval > 0 else None
        normalized_current = {
            "data_kind": "model_current",
            "valid_at": current.get("time"),
            "temperature_c": _as_number(current.get("temperature_2m")),
            "apparent_temperature_c": _as_number(current.get("apparent_temperature")),
            "humidity_pct": _as_number(current.get("relative_humidity_2m")),
            "precipitation_mm": _as_number(current.get("precipitation")),
            "precipitation_validity": (
                f"preceding_{current_interval_seconds}_seconds" if current_interval_seconds else "provider_interval_unspecified"
            ),
            "precipitation_interval_seconds": current_interval_seconds,
            "rain_mm": _as_number(current.get("rain")),
            "rain_validity": (
                f"preceding_{current_interval_seconds}_seconds" if current_interval_seconds else "provider_interval_unspecified"
            ),
            "showers_mm": _as_number(current.get("showers")),
            "wind_speed_kmh": _as_number(current.get("wind_speed_10m")),
            "wind_direction_deg": _as_number(current.get("wind_direction_10m")),
            "wind_gusts_kmh": _as_number(current.get("wind_gusts_10m")),
            "cloud_cover_pct": _as_number(current.get("cloud_cover")),
            "pressure_msl_hpa": _as_number(current.get("pressure_msl")),
            "uv_index": _as_number(current.get("uv_index")),
            "visibility_m": _as_number(current.get("visibility")),
            "dew_point_c": _as_number(current.get("dew_point_2m")),
            "weather_code": current_code,
            "condition": _weather_condition(current_code),
            "observation_note": "Open-Meteo model-derived current conditions; not a station observation.",
        }
        hourly_data = data.get("hourly") or {}
        time_values = hourly_data.get("time") or []
        now_wib = datetime.now(WIB)
        default_start = now_wib - timedelta(hours=24) if include_history else now_wib
        start_dt = _parse_datetime(window_start) or default_start
        end_dt = _parse_datetime(window_end) or (now_wib + timedelta(hours=48 if include_history else 24))
        max_hours = 72 if include_history else 24
        hours: list[dict[str, Any]] = []
        for index, valid_at in enumerate(time_values):
            parsed = _parse_datetime(str(valid_at))
            if not parsed:
                continue
            instant_in_window = start_dt <= parsed <= end_dt
            precipitation_start = parsed - timedelta(hours=1)
            precipitation_overlaps = precipitation_start < end_dt and parsed > start_dt
            if not instant_in_window and not precipitation_overlaps:
                continue
            weather_code = _at(hourly_data, "weather_code", index)
            hour_kind = "historical_analysis" if parsed < (now_wib - timedelta(minutes=30)) else "forecast"
            hours.append(
                {
                    "valid_at": valid_at,
                    "precipitation_interval_start": _format_datetime(precipitation_start),
                    "precipitation_interval_end": _format_datetime(parsed),
                    "data_kind": hour_kind,
                    "temperature_c": _at_number(hourly_data, "temperature_2m", index) if instant_in_window else None,
                    "apparent_temperature_c": _at_number(hourly_data, "apparent_temperature", index) if instant_in_window else None,
                    "humidity_pct": _at_number(hourly_data, "relative_humidity_2m", index) if instant_in_window else None,
                    "precipitation_probability_pct": _at_number(hourly_data, "precipitation_probability", index) if precipitation_overlaps else None,
                    "precipitation_mm": _at_number(hourly_data, "precipitation", index) if precipitation_overlaps else None,
                    "rain_mm": _at_number(hourly_data, "rain", index) if precipitation_overlaps else None,
                    "showers_mm": _at_number(hourly_data, "showers", index) if precipitation_overlaps else None,
                    "precipitation_validity": "preceding_hour",
                    "wind_speed_kmh": _at_number(hourly_data, "wind_speed_10m", index) if instant_in_window else None,
                    "wind_direction_deg": _at_number(hourly_data, "wind_direction_10m", index) if instant_in_window else None,
                    "wind_gusts_kmh": _at_number(hourly_data, "wind_gusts_10m", index) if instant_in_window else None,
                    "cloud_cover_pct": _at_number(hourly_data, "cloud_cover", index) if instant_in_window else None,
                    "cloud_low_pct": _at_number(hourly_data, "cloud_cover_low", index) if instant_in_window else None,
                    "cloud_mid_pct": _at_number(hourly_data, "cloud_cover_mid", index) if instant_in_window else None,
                    "cloud_high_pct": _at_number(hourly_data, "cloud_cover_high", index) if instant_in_window else None,
                    "pressure_msl_hpa": _at_number(hourly_data, "pressure_msl", index) if instant_in_window else None,
                    "uv_index": _at_number(hourly_data, "uv_index", index) if instant_in_window else None,
                    "visibility_m": _at_number(hourly_data, "visibility", index) if instant_in_window else None,
                    "dew_point_c": _at_number(hourly_data, "dew_point_2m", index) if instant_in_window else None,
                    "weather_code": _as_number(weather_code),
                    "condition": _weather_condition(weather_code),
                    "condition_validity": "instant_and_preceding_hour_precipitation",
                }
            )
            if len(hours) >= max_hours:
                break
        daily_raw = data.get("daily") or {}
        daily_times = daily_raw.get("time") or []
        daily_rows: list[dict[str, Any]] = []
        for idx, day_str in enumerate(daily_times[:7]):
            d_code = _at(daily_raw, "weather_code", idx)
            daily_rows.append(
                {
                    "date": str(day_str),
                    "weather_code": _as_number(d_code),
                    "condition": _weather_condition(d_code),
                    "temp_max_c": _at_number(daily_raw, "temperature_2m_max", idx),
                    "temp_min_c": _at_number(daily_raw, "temperature_2m_min", idx),
                    "precipitation_probability_max_pct": _at_number(daily_raw, "precipitation_probability_max", idx),
                    "precipitation_sum_mm": _at_number(daily_raw, "precipitation_sum", idx),
                    "wind_speed_max_kmh": _at_number(daily_raw, "wind_speed_10m_max", idx),
                    "sunrise": _at(daily_raw, "sunrise", idx),
                    "sunset": _at(daily_raw, "sunset", idx),
                }
            )
        return {
            "ok": True,
            **meta,
            "data_kind": "model_forecast",
            "timezone": data.get("timezone") or point.get("timezone") or "Asia/Jakarta",
            "timezone_abbreviation": data.get("timezone_abbreviation") or _format_utc_offset(data.get("utc_offset_seconds")),
            "utc_offset_seconds": _as_number(data.get("utc_offset_seconds")),
            "current": normalized_current,
            "hourly": hours,
            "daily": daily_rows,
        }

    async def _get_bmkg(
        self,
        point: dict[str, Any],
        window_start: str | None,
        window_end: str | None,
        refresh: bool,
    ) -> dict[str, Any]:
        adm4 = str(point["adm4"])
        url = self._bmkg_url(adm4)
        fetched = await self._fetch_with_resilience(
            "bmkg",
            url,
            response_format="json",
            ttl_seconds=3 * 3600,
            stale_max_age_seconds=24 * 3600,
            force_refresh=refresh,
        )
        meta = _provider_meta("BMKG", fetched, url)
        if not fetched.get("ok") or not isinstance(fetched.get("data"), dict):
            return {"ok": False, **meta, "error": fetched.get("error") or "BMKG forecast unavailable", "forecast": None}
        root = fetched["data"]
        blocks = root.get("data") or []
        rows: list[dict[str, Any]] = []
        for block in blocks:
            days = block.get("cuaca") or []
            for day in days:
                for item in day if isinstance(day, list) else [day]:
                    if isinstance(item, dict):
                        rows.append({**item, "analysis_date": item.get("analysis_date") or block.get("analysis_date") or root.get("analysis_date")})
        start_dt = _parse_datetime(window_start)
        end_dt = _parse_datetime(window_end)
        forecasts: list[dict[str, Any]] = []
        for item in rows:
            local_at = str(item.get("local_datetime") or "") or None
            utc_at = str(item.get("utc_datetime") or item.get("datetime") or "") or None
            parsed = _parse_datetime(local_at) or _parse_datetime(utc_at, naive_timezone=timezone.utc)
            if start_dt and parsed and parsed < start_dt:
                continue
            if end_dt and parsed and parsed > end_dt:
                continue
            if start_dt and not parsed:
                continue
            forecasts.append(
                {
                    "analysis_at": item.get("analysis_date"),
                    "valid_at_local": local_at,
                    "valid_at_utc": utc_at,
                    "temperature_c": _as_number(item.get("t")),
                    "humidity_pct": _as_number(item.get("hu")),
                    "condition": item.get("weather_desc"),
                    "condition_en": item.get("weather_desc_en"),
                    "wind_speed_kmh": _as_number(item.get("ws")),
                    "wind_direction": item.get("wd"),
                    "visibility_text": item.get("vs_text"),
                    "cloud_cover_pct": _as_number(item.get("tcc")),
                    "data_kind": "official_forecast",
                }
            )
            if not start_dt and not end_dt and len(forecasts) >= 24:
                break
        location = (blocks[0].get("lokasi") or {}) if blocks else {}
        return {
            "ok": True,
            **meta,
            "data_kind": "official_forecast",
            "attribution": "Data prakiraan cuaca BMKG",
            "location": {
                "adm4": location.get("adm4") or adm4,
                "name": location.get("desa") or point["name"],
                "district": location.get("kecamatan"),
                "regency": location.get("kotkab"),
                "province": location.get("provinsi"),
            },
            "forecast": forecasts,
        }

    @staticmethod
    def _bmkg_url(adm4: str) -> str:
        return f"{BMKG_FORECAST}?{urllib.parse.urlencode({'adm4': adm4})}"

    @staticmethod
    def _provider_unavailable(source: str, url: str, error: str) -> dict[str, Any]:
        return {
            "ok": False,
            "source": source,
            "source_url": url,
            "source_status": "unavailable",
            "retrieved_at": None,
            "validated_at": None,
            "cache_age_seconds": None,
            "freshness": "unavailable",
            "error": error,
            "trust_level": "untrusted_external_web",
        }

    @staticmethod
    def _provider_has_usable_weather(provider: dict[str, Any]) -> bool:
        if not provider.get("ok"):
            return False
        weather_fields = (
            "temperature_c", "apparent_temperature_c", "humidity_pct", "precipitation_mm", "rain_mm",
            "showers_mm", "wind_speed_kmh", "condition", "weather_code",
        )
        current = provider.get("current")
        if isinstance(current, dict) and any(current.get(field) is not None for field in weather_fields):
            return True
        for key in ("hourly", "forecast"):
            rows = provider.get(key)
            if isinstance(rows, list) and any(
                isinstance(row, dict) and any(row.get(field) is not None for field in weather_fields)
                for row in rows
            ):
                return True
        return False

    @staticmethod
    def _providers_disagree(open_meteo: dict[str, Any], bmkg: dict[str, Any]) -> dict[str, Any]:
        current = open_meteo.get("current") or {}
        current_at = _parse_datetime(current.get("valid_at"))
        comparable = [
            (abs((valid_at - current_at).total_seconds()), forecast, valid_at)
            for forecast in bmkg.get("forecast") or []
            if current_at is not None
            and (
                valid_at := _parse_datetime(
                    forecast.get("valid_at_local") or forecast.get("valid_at_utc"),
                    naive_timezone=timezone.utc if not forecast.get("valid_at_local") else WIB,
                )
            ) is not None
        ]
        if not comparable:
            return {"status": "incomparable", "reason": "Matching provider validity times are unavailable."}
        delta_seconds, forecast, _valid_at = min(comparable, key=lambda item: item[0])
        if delta_seconds > 90 * 60:
            return {"status": "incomparable", "reason": "The nearest BMKG forecast is more than 90 minutes from Open-Meteo current validity."}
        om_code = _as_number(current.get("weather_code"))
        om_precipitation = _as_number(current.get("precipitation_mm"))
        if om_code is None and om_precipitation is None:
            return {"status": "incomparable", "reason": "Open-Meteo rain evidence is missing."}
        om_rain = (om_code is not None and 51 <= int(om_code) <= 99) or (
            om_precipitation is not None and om_precipitation > 0
        )
        bmkg_condition = str(forecast.get("condition") or "").casefold()
        if not bmkg_condition:
            return {"status": "incomparable", "reason": "BMKG condition evidence is missing."}
        bmkg_rain = any(word in bmkg_condition for word in ("hujan", "gerimis", "petir", "guntur"))
        return {
            "status": "disagree" if om_rain != bmkg_rain else "agree",
            "open_meteo_valid_at": current.get("valid_at"),
            "bmkg_valid_at": forecast.get("valid_at_local") or forecast.get("valid_at_utc"),
            "bmkg_condition": forecast.get("condition"),
            "open_meteo_rain_signal": om_rain,
            "bmkg_rain_signal": bmkg_rain,
        }

    @staticmethod
    def _corridor_points(origin: str, destination: str) -> list[str]:
        origin_norm = " ".join(origin.casefold().split())
        destination_norm = " ".join(destination.casefold().split())
        if "lemahabang" in origin_norm or "lemahabang" in destination_norm:
            return [origin, destination]
        o_parsed = parse_location_expression(origin)
        d_parsed = parse_location_expression(destination)
        origin_key = _ALIAS_TO_KEY.get(origin_norm) or _ALIAS_TO_KEY.get(o_parsed["stripped_segments"][0] if o_parsed["stripped_segments"] else "")
        destination_key = _ALIAS_TO_KEY.get(destination_norm) or _ALIAS_TO_KEY.get(d_parsed["stripped_segments"][0] if d_parsed["stripped_segments"] else "")
        if origin_key == "pekayon" and destination_key == "waluya":
            endpoint = "Waluya" if destination_norm in {"cikarang", "cikarang utara"} else destination
            return [origin, "Simpangan", endpoint]
        if origin_key == "waluya" and destination_key == "pekayon":
            return [origin, "Simpangan", destination]
        return [origin, destination]

    @staticmethod
    def _window_hour_labels(stops: list[dict[str, Any]], start: datetime | None, end: datetime | None) -> list[str]:
        labels: set[str] = set()
        for stop in stops:
            for provider in (stop.get("providers") or {}).values():
                for hour in provider.get("hourly") or []:
                    valid_at = str(hour.get("valid_at") or "")
                    if valid_at:
                        labels.add(valid_at)
        if start and end:
            return sorted(
                label for label in labels
                if (parsed := _parse_datetime(label)) is not None and start <= parsed <= end
            )
        return sorted(labels)

    @staticmethod
    def _rain_risk(stop: dict[str, Any]) -> str:
        probabilities: list[float] = []
        amounts: list[float] = []
        provs = stop.get("providers") or {}
        provider = provs.get("open_meteo") if isinstance(provs.get("open_meteo"), dict) and provs["open_meteo"].get("usable") else (provs.get("met_no") or provs.get("open_meteo") or {})
        for hour in provider.get("hourly") or []:
            probability = _as_number(hour.get("precipitation_probability_pct"))
            amount = _as_number(hour.get("precipitation_mm"))
            if probability is not None:
                probabilities.append(float(probability))
            if amount is not None:
                amounts.append(float(amount))
        if not probabilities and not amounts:
            bmkg = provs.get("bmkg") or {}
            bmkg_rows = bmkg.get("forecast") or []
            if bmkg_rows:
                conds = [str(r.get("condition") or "").casefold() for r in bmkg_rows if isinstance(r, dict)]
                if any(w in c for c in conds for w in ("lebat", "petir", "badai")):
                    return "high"
                if any(w in c for c in conds for w in ("hujan", "gerimis")):
                    return "moderate"
                if any(conds):
                    return "low"
            return "unknown"
        maximum_probability = max(probabilities) if probabilities else None
        maximum_amount = max(amounts) if amounts else None
        if (maximum_probability is not None and maximum_probability >= 70) or (maximum_amount is not None and maximum_amount >= 2.0):
            return "high"
        if (maximum_probability is not None and maximum_probability >= 40) or (maximum_amount is not None and maximum_amount >= 0.3):
            return "moderate"
        return "low"

    @staticmethod
    def _rss_cap_entries(root: ET.Element, base_url: str) -> list[dict[str, str]]:
        entries: list[dict[str, str]] = []
        for item in root.iter():
            if _local_name(item.tag) not in {"item", "entry"}:
                continue
            link = next((child for child in item if _local_name(child.tag) == "link"), None)
            href = (link.attrib.get("href") or (link.text or "").strip()) if link is not None else ""
            title = next(((child.text or "").strip() for child in item if _local_name(child.tag) == "title"), "")
            description = next(
                ((child.text or "").strip() for child in item if _local_name(child.tag) in {"description", "summary", "content"}),
                "",
            )
            if href or title or description:
                entries.append(
                    {
                        "url": urllib.parse.urljoin(base_url, href),
                        "title": title,
                        "description": description,
                    }
                )
        seen: set[str] = set()
        unique: list[dict[str, str]] = []
        for entry in entries:
            if entry["url"] not in seen:
                seen.add(entry["url"])
                unique.append(entry)
        return unique

    @staticmethod
    def _rss_entry_relevance(entry: dict[str, str], targets: list[str]) -> int:
        if not targets:
            return 2
        text = " ".join(entry.get(key, "") for key in ("title", "description", "url")).casefold()
        jabodetabek = {"jabodetabek", "dki jakarta", "jakarta", "bekasi", "bogor", "depok", "tangerang", "kepulauan seribu"}
        aliases = {
            "dki jakarta": {"dki jakarta", "jakarta", "kepulauan seribu"},
            "jawa barat": {"jawa barat", "jabar", "bekasi", "bogor", "depok"},
            "banten": {"banten", "tangerang", "serang", "cilegon", "pandeglang", "lebak"},
        }
        recognized_regions = {
            "dki jakarta", "jakarta", "kepulauan seribu", "jawa barat", "jabar", "bekasi", "bogor",
            "depok", "banten", "tangerang", "serang", "cilegon", "pandeglang", "lebak",
        }
        for target in targets:
            key = target.casefold().strip()
            choices = jabodetabek if key == "jabodetabek" else aliases.get(key, {key})
            if any(re.search(rf"(?<![a-z]){re.escape(choice)}(?![a-z])", text) for choice in choices):
                return 2
        if any(target.casefold().strip() == "jabodetabek" for target in targets) and re.search(
            r"(?<![a-z])(?:jawa barat|jabar|banten)(?![a-z])", text
        ):
            # CAP areaDesc may identify the specific city even when its RSS title
            # gives only the containing province. Fetch these candidates, then
            # filter against CAP's authoritative area descriptions below.
            return 1
        # Some RSS items omit their target area in the title/summary. Keep those as
        # candidates, but exclude items explicitly scoped to an unrelated region.
        if any(re.search(rf"(?<![a-z]){re.escape(region)}(?![a-z])", text) for region in recognized_regions):
            return 0
        return 1

    @staticmethod
    def _rss_entry_matches(entry: dict[str, str], targets: list[str]) -> bool:
        return WeatherIntelligence._rss_entry_relevance(entry, targets) > 0

    @staticmethod
    def _parse_cap(xml_text: str, url: str, fetched: dict[str, Any]) -> list[dict[str, Any]] | None:
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError:
            return None
        if _local_name(root.tag).lower() != "alert":
            return None
        top_fields = {_local_name(child.tag): (child.text or "").strip() for child in root}
        if top_fields.get("status") != "Actual" or top_fields.get("scope") != "Public":
            return None
        msg_type = top_fields.get("msgType")
        if (
            msg_type not in {"Alert", "Update", "Cancel", "Test"}
            or not top_fields.get("sent")
            or _parse_datetime(top_fields.get("sent")) is None
        ):
            return None
        if msg_type == "Test":
            return []
        identifier = next(((child.text or "").strip() for child in root if _local_name(child.tag) == "identifier"), None)
        sender = next(((child.text or "").strip() for child in root if _local_name(child.tag) == "sender"), None)
        if not identifier or not sender:
            return None
        references_text = next(((child.text or "").strip() for child in root if _local_name(child.tag) == "references"), "")
        references: list[dict[str, str]] = []
        for reference_text in references_text.split():
            parts = [part.strip() for part in reference_text.split(",", 2)]
            if len(parts) != 3 or not all(parts) or _parse_datetime(parts[2]) is None:
                return None
            references.append({"sender": parts[0], "identifier": parts[1], "sent": parts[2]})
        if msg_type in {"Update", "Cancel"} and not references:
            return None
        if msg_type == "Cancel":
            return [{
                "msg_type": "Cancel",
                "identifier": identifier,
                "sender": sender,
                "references": references,
            }]
        alerts: list[dict[str, Any]] = []
        for info in (node for node in root if _local_name(node.tag) == "info"):
            fields = { _local_name(child.tag): (child.text or "").strip() for child in info }
            effective = fields.get("effective") or fields.get("onset")
            expires = fields.get("expires")
            if not fields.get("event") or not expires or _parse_datetime(expires) is None:
                return None
            if effective and _parse_datetime(effective) is None:
                return None
            areas: list[str] = []
            for area in (node for node in info if _local_name(node.tag) == "area"):
                areas.extend((child.text or "").strip() for child in area if _local_name(child.tag) == "areaDesc" and child.text)
            alerts.append(
                {
                    "msg_type": msg_type,
                    "references": references,
                    "identifier": identifier,
                    "sender": sender,
                    "sent": top_fields.get("sent"),
                    "event": fields.get("event"),
                    "headline": fields.get("headline"),
                    "description": fields.get("description"),
                    "severity": fields.get("severity"),
                    "urgency": fields.get("urgency"),
                    "effective": effective,
                    "expires": expires,
                    "areas": areas,
                    "source": "BMKG CAP Nowcast",
                    "source_url": url,
                    "source_status": fetched.get("source_status"),
                    "retrieved_at": fetched.get("retrieved_at"),
                    "validated_at": fetched.get("validated_at"),
                    "cache_age_seconds": fetched.get("cache_age_seconds"),
                    "freshness": fetched.get("freshness"),
                    "trust_level": "untrusted_external_web",
                }
            )
        return alerts if alerts else None

    @staticmethod
    def _alert_matches_provinces(alert: dict[str, Any], provinces: list[str]) -> bool:
        if not provinces:
            return True
        area_text = " ".join(str(area) for area in alert.get("areas") or []).casefold()
        aliases = {
            "dki jakarta": ("dki jakarta", "jakarta", "kepulauan seribu"),
            "jawa barat": ("jawa barat", "jabar", "bekasi", "bogor", "depok"),
            "banten": ("banten", "tangerang", "serang", "cilegon", "pandeglang", "lebak"),
            "jabodetabek": ("jakarta", "bekasi", "bogor", "depok", "tangerang", "kepulauan seribu"),
        }
        for province in provinces:
            key = province.casefold()
            choices = aliases.get(key, (key,))
            if any(choice in area_text for choice in choices):
                return True
        return False

    async def get_weather_by_coords(
        self,
        latitude: float,
        longitude: float,
        *,
        label: str = "",
        include_history: bool = True,
        refresh: bool = False,
    ) -> dict[str, Any]:
        """Inspect weather at any global coordinate with Open-Meteo + Indonesia BMKG warnings when applicable."""
        lat = max(-85.0, min(85.0, float(latitude)))
        lon = max(-180.0, min(180.0, float(longitude)))
        point = {
            "requested": label or f"{lat:.3f}, {lon:.3f}",
            "name": label or f"{lat:.3f}, {lon:.3f}",
            "display": label or f"{lat:.3f}°, {lon:.3f}°",
            "latitude": round(lat, 4),
            "longitude": round(lon, 4),
            "adm4": None,
            "representative": False,
        }
        in_indonesia = -11.5 <= lat <= 6.5 and 94.5 <= lon <= 141.5
        open_meteo_task = self._get_open_meteo(
            point, None, None, refresh, include_history=include_history, forecast_days=7
        )
        warnings_task = self.get_warnings(["Indonesia"] if in_indonesia else [], refresh=refresh) if in_indonesia else None
        if warnings_task is not None:
            open_meteo, warnings = await asyncio.gather(open_meteo_task, warnings_task)
        else:
            open_meteo = await open_meteo_task
            warnings = {"ok": False, "alerts": [], "note": "Official BMKG CAP warnings apply to Indonesia only."}
        return {
            "ok": bool(open_meteo.get("ok")),
            "location": point,
            "in_indonesia": in_indonesia,
            "providers": {"open_meteo": open_meteo},
            "warnings": warnings,
            "attribution": "Weather data by Open-Meteo (CC-BY 4.0)" + (" & BMKG" if in_indonesia else ""),
        }

    async def search_locations(self, query: str, *, limit: int = 8) -> list[dict[str, Any]]:
        """Search known Indonesian locations, coordinates, and global cities via Open-Meteo Geocoding."""
        clean = (query or "").strip()
        if not clean:
            return []
        coord_match = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*", clean)
        if coord_match:
            lat = max(-85.0, min(85.0, float(coord_match.group(1))))
            lon = max(-180.0, min(180.0, float(coord_match.group(2))))
            return [
                {
                    "name": f"{lat:.3f}, {lon:.3f}",
                    "display": f"Coordinates ({lat:.3f}°, {lon:.3f}°)",
                    "country": "",
                    "admin1": "",
                    "latitude": lat,
                    "longitude": lon,
                    "source": "coordinates",
                }
            ]
        results: list[dict[str, Any]] = []
        seen: set[tuple[float, float]] = set()
        lowered = clean.lower()
        for loc in _KNOWN_LOCATIONS.values():
            if loc.get("latitude") is None or loc.get("longitude") is None:
                continue
            haystack = " ".join([loc["name"], loc["display"], *loc["aliases"]]).lower()
            if lowered in haystack:
                lat_r = round(float(loc["latitude"]), 3)
                lon_r = round(float(loc["longitude"]), 3)
                if (lat_r, lon_r) not in seen:
                    seen.add((lat_r, lon_r))
                    results.append(
                        {
                            "name": loc["name"],
                            "display": loc["display"],
                            "country": "Indonesia",
                            "admin1": "Saved AOI Location",
                            "latitude": float(loc["latitude"]),
                            "longitude": float(loc["longitude"]),
                            "adm4": loc.get("adm4"),
                            "source": "aoi_known",
                        }
                    )
        search_q = _GEOCODING_ALIASES.get(lowered, clean)
        url = f"{OPEN_METEO_GEOCODING}?{urllib.parse.urlencode({'name': search_q, 'count': min(10, max(3, limit)), 'language': 'en', 'format': 'json'})}"
        fetched = await self.web_intel.fetch_structured(
            url, response_format="json", ttl_seconds=86400, stale_max_age_seconds=604800
        )
        for item in ((fetched.get("data") or {}).get("results") or []):
            if item.get("latitude") is None or item.get("longitude") is None:
                continue
            lat_f = float(item["latitude"])
            lon_f = float(item["longitude"])
            key = (round(lat_f, 2), round(lon_f, 2))
            if key in seen:
                continue
            seen.add(key)
            parts = [str(item.get("name") or ""), str(item.get("admin1") or ""), str(item.get("country") or "")]
            results.append(
                {
                    "name": str(item.get("name") or clean),
                    "display": ", ".join(p for p in parts if p),
                    "country": str(item.get("country") or ""),
                    "admin1": str(item.get("admin1") or ""),
                    "latitude": lat_f,
                    "longitude": lon_f,
                    "source": "open_meteo_geocoding",
                }
            )
            if len(results) >= limit:
                break
        return results[:limit]

    async def get_atmospheric_grid(
        self,
        *,
        north: float,
        south: float,
        east: float,
        west: float,
        forecast_hour_offset: int = 0,
        grid_size: int = 6,
        refresh: bool = False,
    ) -> dict[str, Any]:
        """Sample a bounded atmospheric grid across the viewport via Open-Meteo multi-point API."""
        n = round(max(-80.0, min(80.0, float(north))), 1)
        s = round(max(-80.0, min(80.0, float(south))), 1)
        if n <= s:
            n, s = round(min(80.0, s + 2.0), 1), round(max(-80.0, s - 2.0), 1)
        e = round(float(east), 1)
        w = round(float(west), 1)
        if e <= w:
            e = round(w + 2.0, 1)
        span_lon = min(350.0, max(0.5, e - w))
        size = max(3, min(7, int(grid_size)))
        lats = [round(s + (n - s) * i / (size - 1), 2) for i in range(size)]
        lons = [round(((w + span_lon * j / (size - 1) + 180.0) % 360.0) - 180.0, 2) for j in range(size)]
        coords = [(lat, lon) for lat in lats for lon in lons]
        lat_csv = ",".join(str(c[0]) for c in coords)
        lon_csv = ",".join(str(c[1]) for c in coords)
        offset = max(-24, min(48, int(forecast_hour_offset)))
        params = urllib.parse.urlencode(
            {
                "latitude": lat_csv,
                "longitude": lon_csv,
                "hourly": (
                    "temperature_2m,apparent_temperature,relative_humidity_2m,"
                    "precipitation,precipitation_probability,cloud_cover,pressure_msl,"
                    "wind_speed_10m,wind_direction_10m,wind_gusts_10m,uv_index,visibility"
                ),
                "past_days": 1,
                "forecast_days": 3,
                "timezone": "Asia/Jakarta",
                "wind_speed_unit": "kmh",
            }
        )
        url = f"{OPEN_METEO_FORECAST}?{params}"
        fetched = await self.web_intel.fetch_structured(
            url, response_format="json", ttl_seconds=900, stale_max_age_seconds=3600, force_refresh=refresh
        )
        meta = _provider_meta("Open-Meteo Grid", fetched, url)
        raw = fetched.get("data")
        if not fetched.get("ok") or raw is None:
            return {"ok": False, **meta, "points": [], "frames": {}, "error": fetched.get("error") or "Atmospheric grid unavailable"}
        entries = raw if isinstance(raw, list) else [raw]
        now_wib = datetime.now(WIB).replace(minute=0, second=0, microsecond=0)

        def _extract_frame(off: int) -> tuple[str, str, list[dict[str, Any]], dict[str, Any]]:
            target_dt = now_wib + timedelta(hours=off)
            target_iso_prefix = target_dt.strftime("%Y-%m-%dT%H:00")
            dk = "historical_analysis" if off < 0 else ("model_current" if off == 0 else "forecast")
            pts: list[dict[str, Any]] = []
            temps: list[float] = []
            winds: list[float] = []
            pressures: list[float] = []
            precips: list[float] = []
            resolved_ts = target_iso_prefix

            for idx, item in enumerate(entries):
                if not isinstance(item, dict):
                    continue
                lat_pt, lon_pt = coords[idx] if idx < len(coords) else (item.get("latitude"), item.get("longitude"))
                hourly = item.get("hourly") or {}
                times = hourly.get("time") or []
                t_idx = 0
                if target_iso_prefix in times:
                    t_idx = times.index(target_iso_prefix)
                elif times:
                    t_idx = min(len(times) - 1, max(0, 24 + off))
                if times:
                    resolved_ts = str(times[t_idx])
                temp = _at_number(hourly, "temperature_2m", t_idx)
                wind = _at_number(hourly, "wind_speed_10m", t_idx)
                pres = _at_number(hourly, "pressure_msl", t_idx)
                prec = _at_number(hourly, "precipitation", t_idx)
                if isinstance(temp, (int, float)):
                    temps.append(float(temp))
                if isinstance(wind, (int, float)):
                    winds.append(float(wind))
                if isinstance(pres, (int, float)):
                    pressures.append(float(pres))
                if isinstance(prec, (int, float)):
                    precips.append(float(prec))
                pts.append(
                    {
                        "lat": lat_pt,
                        "lon": lon_pt,
                        "temperature_c": temp,
                        "apparent_temperature_c": _at_number(hourly, "apparent_temperature", t_idx),
                        "humidity_pct": _at_number(hourly, "relative_humidity_2m", t_idx),
                        "precipitation_mm": prec,
                        "precipitation_probability_pct": _at_number(hourly, "precipitation_probability", t_idx),
                        "cloud_cover_pct": _at_number(hourly, "cloud_cover", t_idx),
                        "pressure_msl_hpa": pres,
                        "wind_speed_kmh": wind,
                        "wind_direction_deg": _at_number(hourly, "wind_direction_10m", t_idx),
                        "wind_gusts_kmh": _at_number(hourly, "wind_gusts_10m", t_idx),
                        "uv_index": _at_number(hourly, "uv_index", t_idx),
                        "visibility_m": _at_number(hourly, "visibility", t_idx),
                    }
                )
            summ = {
                "temp_min_c": round(min(temps), 1) if temps else None,
                "temp_max_c": round(max(temps), 1) if temps else None,
                "wind_max_kmh": round(max(winds), 1) if winds else None,
                "pressure_min_hpa": round(min(pressures), 1) if pressures else None,
                "pressure_max_hpa": round(max(pressures), 1) if pressures else None,
                "precip_max_mm": round(max(precips), 2) if precips else None,
            }
            return resolved_ts, dk, pts, summ

        valid_at_resolved, data_kind, points, summary = _extract_frame(offset)
        frames: dict[str, dict[str, Any]] = {}
        for step in range(-24, 49, 3):
            f_ts, f_dk, f_pts, _ = _extract_frame(step)
            frames[str(step)] = {"valid_at": f_ts, "data_kind": f_dk, "points": f_pts}

        return {
            "ok": True,
            **meta,
            "data_kind": data_kind,
            "valid_at": valid_at_resolved,
            "forecast_hour_offset": offset,
            "bounds": {"north": n, "south": s, "east": e, "west": w},
            "grid_size": size,
            "points": points,
            "frames": frames,
            "summary": summary,
            "attribution": "Open-Meteo Atmospheric Model (CC-BY 4.0)",
        }

    async def get_radar_frames(self, *, refresh: bool = False) -> dict[str, Any]:
        """Fetch RainViewer global precipitation radar & satellite IR tile frames."""
        fetched = await self.web_intel.fetch_structured(
            RAINVIEWER_MAPS,
            response_format="json",
            ttl_seconds=300,
            stale_max_age_seconds=1800,
            force_refresh=refresh,
        )
        meta = _provider_meta("RainViewer", fetched, RAINVIEWER_MAPS)
        data = fetched.get("data")
        if not fetched.get("ok") or not isinstance(data, dict):
            return {
                "ok": False,
                **meta,
                "radar_past": [],
                "radar_nowcast": [],
                "satellite_infrared": [],
                "error": fetched.get("error") or "RainViewer radar frames unavailable",
            }
        host = str(data.get("host") or "https://tilecache.rainviewer.com").rstrip("/")
        radar = data.get("radar") or {}
        sat = data.get("satellite") or {}

        def _fmt_frames(items: list[Any], kind: str, tile_suffix: str) -> list[dict[str, Any]]:
            out: list[dict[str, Any]] = []
            for row in items:
                if not isinstance(row, dict) or not row.get("path") or not row.get("time"):
                    continue
                ts = int(row["time"])
                dt_wib = datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(WIB)
                out.append(
                    {
                        "time": ts,
                        "valid_at": _format_datetime(dt_wib),
                        "data_kind": kind,
                        "tile_url": f"{host}{row['path']}/256/{{z}}/{{x}}/{{y}}/{tile_suffix}",
                    }
                )
            return out

        return {
            "ok": True,
            **meta,
            "host": host,
            "radar_past": _fmt_frames(radar.get("past") or [], "radar_observation", "2/1_1.png"),
            "radar_nowcast": _fmt_frames(radar.get("nowcast") or [], "radar_nowcast", "2/1_1.png"),
            "satellite_infrared": _fmt_frames(sat.get("infrared") or [], "satellite_infrared", "0/0_0.png"),
            "attribution": "RainViewer Weather Radar & Satellite IR",
        }

    async def evaluate_weather_alerts(
        self,
        locations: list[str] | None = None,
        *,
        refresh: bool = False,
    ) -> dict[str, Any]:
        """Evaluate threshold-based weather alerts + official BMKG CAP warnings."""
        targets = locations or ["pekayon", "waluya"]
        weather_results = await asyncio.gather(
            *(self.get_weather(loc, refresh=refresh) for loc in targets),
            self.get_warnings(["Jabodetabek", "Jawa Barat", "DKI Jakarta"], refresh=refresh),
            return_exceptions=True,
        )
        alerts: list[dict[str, Any]] = []
        now_str = _format_datetime(datetime.now(WIB))

        for loc_name, res in zip(targets, weather_results[:-1]):
            if not isinstance(res, dict) or not res.get("ok"):
                continue
            loc_disp = str((res.get("location") or {}).get("display") or loc_name)
            om = ((res.get("providers") or {}).get("open_meteo") or {})
            hours = om.get("hourly") or []
            max_rain_prob = max((float(h["precipitation_probability_pct"]) for h in hours[:12] if h.get("precipitation_probability_pct") is not None), default=0.0)
            max_rain_mm = max((float(h["precipitation_mm"]) for h in hours[:12] if h.get("precipitation_mm") is not None), default=0.0)
            max_wind = max((float(h["wind_speed_kmh"]) for h in hours[:12] if h.get("wind_speed_kmh") is not None), default=0.0)
            max_gust = max((float(h["wind_gusts_kmh"]) for h in hours[:12] if h.get("wind_gusts_kmh") is not None), default=0.0)
            max_temp = max((float(h["temperature_c"]) for h in hours[:12] if h.get("temperature_c") is not None), default=0.0)
            thunder_hours = [h["valid_at"] for h in hours[:12] if int(h.get("weather_code") or 0) in {95, 96, 99}]

            if thunder_hours:
                alerts.append({
                    "alert_key": f"thunder:{loc_name}:{str(thunder_hours[0])[:13]}",
                    "severity": "warning",
                    "location": loc_disp,
                    "title": f"Thunderstorm risk near {loc_name}",
                    "summary": f"Convective storm signal forecast starting {thunder_hours[0]}.",
                    "source": "Open-Meteo",
                    "valid_at": thunder_hours[0],
                    "confidence": "model_forecast",
                })
            if max_rain_mm >= 10.0 or (max_rain_prob >= 75.0 and max_rain_mm >= 3.0):
                sev = "warning" if max_rain_mm >= 10.0 else "advisory"
                alerts.append({
                    "alert_key": f"rain:{loc_name}:{sev}:{now_str[:13] if now_str else ''}",
                    "severity": sev,
                    "location": loc_disp,
                    "title": f"Heavy rain risk ({max_rain_prob:.0f}%, {max_rain_mm:.1f} mm/h)",
                    "summary": f"Next 12h peak rainfall up to {max_rain_mm:.1f} mm/h ({max_rain_prob:.0f}% probability).",
                    "source": "Open-Meteo",
                    "valid_at": now_str,
                    "confidence": "model_forecast",
                })
            if max_wind >= 40.0 or max_gust >= 60.0:
                alerts.append({
                    "alert_key": f"wind:{loc_name}:{now_str[:13] if now_str else ''}",
                    "severity": "warning",
                    "location": loc_disp,
                    "title": f"Strong wind gusts ({max_gust:.0f} km/h)",
                    "summary": f"Sustained wind up to {max_wind:.0f} km/h, gusts {max_gust:.0f} km/h.",
                    "source": "Open-Meteo",
                    "valid_at": now_str,
                    "confidence": "model_forecast",
                })
            if max_temp >= 36.0:
                alerts.append({
                    "alert_key": f"heat:{loc_name}:{now_str[:10] if now_str else ''}",
                    "severity": "advisory",
                    "location": loc_disp,
                    "title": f"High heat advisory ({max_temp:.1f}°C)",
                    "summary": f"Forecast peak temperature {max_temp:.1f}°C in the next 12 hours.",
                    "source": "Open-Meteo",
                    "valid_at": now_str,
                    "confidence": "model_forecast",
                })

        bmkg_warn = weather_results[-1]
        if isinstance(bmkg_warn, dict) and (bmkg_warn.get("ok") or bmkg_warn.get("warnings")):
            for w_alert in (bmkg_warn.get("warnings") or bmkg_warn.get("alerts") or [])[:5]:
                alerts.append({
                    "alert_key": f"bmkg:{w_alert.get('identifier') or w_alert.get('headline')}",
                    "severity": str(w_alert.get("severity") or "warning").lower(),
                    "location": ", ".join(w_alert.get("areas") or ["Indonesia"])[:120],
                    "title": str(w_alert.get("headline") or w_alert.get("event") or "BMKG Nowcast Warning"),
                    "summary": str(w_alert.get("description") or "")[:240],
                    "source": "BMKG CAP Nowcast",
                    "valid_at": w_alert.get("effective") or w_alert.get("expires"),
                    "confidence": "official_warning",
                })

        return {
            "ok": True,
            "checked_at": now_str,
            "locations": targets,
            "alerts": alerts,
            "count": len(alerts),
        }


def _at(data: dict[str, Any], key: str, index: int) -> Any:
    values = data.get(key) or []
    return values[index] if index < len(values) else None


def _weather_condition(code: Any) -> str | None:
    numeric = _as_number(code)
    if numeric is None:
        return None
    value = int(numeric)
    return _WMO_CONDITIONS.get(value, f"WMO {value}")


def _at_number(data: dict[str, Any], key: str, index: int) -> float | int | None:
    return _as_number(_at(data, key, index))


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]
