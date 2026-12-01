"""Shared, provenance-preserving weather access for chat and Ops Radar."""

from __future__ import annotations

import asyncio
import re
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Any

WIB = timezone(timedelta(hours=7))
OPEN_METEO_FORECAST = "https://api.open-meteo.com/v1/forecast"
OPEN_METEO_GEOCODING = "https://geocoding-api.open-meteo.com/v1/search"
BMKG_FORECAST = "https://api.bmkg.go.id/publik/prakiraan-cuaca"
BMKG_NOWCAST_RSS = "https://www.bmkg.go.id/alerts/nowcast/id"

# These are named representative points, not exact coordinates for a user's home.
# BMKG ADM4 codes are only used where the administrative area is verified.
_KNOWN_LOCATIONS: dict[str, dict[str, Any]] = {
    "pekayon": {
        "name": "Pekayon Jaya",
        "display": "Pekayon Jaya, Bekasi Selatan, Kota Bekasi",
        "aliases": ("pekayon jaya", "pekayon", "bekasi selatan", "home", "rumah"),
        "latitude": -6.265,
        "longitude": 106.979,
        "adm4": "32.75.04.1001",
        "representative": True,
    },
    "waluya": {
        "name": "Waluya",
        "display": "Waluya, Cikarang Utara, Kabupaten Bekasi",
        "aliases": ("waluya", "cikarang utara", "cikarang", "work", "workplace", "kantor", "tempat kerja"),
        "latitude": -6.2611,
        "longitude": 107.1903,
        "adm4": "32.16.09.2004",
        "representative": True,
    },
    "simpangan": {
        "name": "Simpangan",
        "display": "Simpangan, Cikarang Utara, Kabupaten Bekasi",
        "aliases": ("simpangan", "lemahabang cikarang", "lemahabang cikarang utara"),
        "latitude": -6.274837654,
        "longitude": 107.177424173,
        "adm4": "32.16.09.2007",
        "representative": True,
    },
    "jakarta": {
        "name": "Gambir",
        "display": "Gambir, Jakarta Pusat (representative for Jakarta)",
        "aliases": ("jakarta", "dki jakarta", "gambir"),
        "adm4": "31.71.01.1001",
        "geocode_name": "Gambir, Indonesia",
        "representative": True,
    },
    "depok": {
        "name": "Pancoran Mas",
        "display": "Pancoran Mas, Depok (representative for Depok)",
        "aliases": ("depok", "pancoran mas"),
        "adm4": "32.76.01.1008",
        "geocode_name": "Pancoran Mas, Indonesia",
        "representative": True,
    },
    "bogor": {
        "name": "Paledang",
        "display": "Paledang, Kota Bogor (representative for Bogor)",
        "aliases": ("bogor", "kota bogor", "paledang"),
        "adm4": "32.71.03.1002",
        "geocode_name": "Paledang, Indonesia",
        "representative": True,
    },
    "tangerang": {
        "name": "Sukarasa",
        "display": "Sukarasa, Kota Tangerang (representative for Tangerang)",
        "aliases": ("tangerang", "kota tangerang", "sukarasa"),
        "adm4": "36.71.01.1001",
        "geocode_name": "Sukarasa, Indonesia",
        "representative": True,
    },
    "bekasi_kota": {
        "name": "Bekasijaya",
        "display": "Bekasijaya, Kota Bekasi (representative for Bekasi Kota)",
        "aliases": ("bekasi kota", "kota bekasi", "bekasijaya"),
        "adm4": "32.75.01.1001",
        "geocode_name": "Bekasijaya, Indonesia",
        "representative": True,
    },
    "cibitung": {
        "name": "Wanasari",
        "display": "Wanasari, Cibitung, Kabupaten Bekasi",
        "aliases": ("cibitung", "wanasari"),
        "adm4": "32.16.07.1001",
        "geocode_name": "Wanasari, Indonesia",
        "representative": True,
    },
    "undira": {
        "name": "Tanjung Duren",
        "display": "Tanjung Duren, Jakarta Barat (representative for UNDIRA)",
        "aliases": ("undira", "universitas dian nusantara", "kampus undira"),
        "latitude": -6.174,
        "longitude": 106.789,
        "representative": True,
    },
}
_ALIAS_TO_KEY = {
    alias: key
    for key, location in _KNOWN_LOCATIONS.items()
    for alias in location["aliases"]
}
_GEOCODING_ALIASES = {
    "jogja": "Yogyakarta, Indonesia",
    "yogya": "Yogyakarta, Indonesia",
    "diy": "Yogyakarta, Indonesia",
    "jkt": "Jakarta, Indonesia",
    "bdg": "Bandung, Indonesia",
    "sby": "Surabaya, Indonesia",
    "smg": "Semarang, Indonesia",
    "solo": "Surakarta, Indonesia",
}
_AMBIGUOUS_CANDIDATES = {
    "lemahabang": [
        {
            "label": "Lemahabang railway station area, Simpangan, Cikarang Utara, Bekasi",
            "note": "Nearby BMKG representative point: Simpangan (ADM4 32.16.09.2007).",
        },
        {
            "label": "Lemahabang village, Karawang",
            "note": "BMKG administrative forecast area ADM4 32.15.19.2007.",
        },
    ]
}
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

_PRECISE_LOCATION_MARKERS = re.compile(
    r"(?:\b(?:jalan|jl\.?|street|st\.?|road|rd\.?|avenue|ave\.?|gang|gg\.?|rt|rw|unit|apartment|apt\.?|house number)\b|"
    r"\b\d{4,6}\b|@)",
    re.IGNORECASE,
)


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
    """Coordinates Open-Meteo model data with BMKG forecasts and CAP warnings."""

    def __init__(self, web_intel: Any) -> None:
        self.web_intel = web_intel

    def get_latest_cached_update(self) -> dict[str, Any]:
        """Return cached weather timestamps without contacting a provider."""
        return self.web_intel.get_structured_cache_metadata()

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
                "location": {"requested": requested},
                "error": "Forecast window timestamps must be valid ISO 8601 values.",
            }
        if normalized in _AMBIGUOUS_CANDIDATES:
            return {
                "ok": False,
                "status": "ambiguous",
                "location": {"requested": requested},
                "candidates": _AMBIGUOUS_CANDIDATES[normalized],
                "message": "Specify which Lemahabang you mean before I check weather.",
            }

        point = await self._resolve_location(requested)
        if point.get("status") == "ambiguous":
            return {
                "ok": False,
                "status": "ambiguous",
                "location": {"requested": requested},
                "candidates": point["candidates"],
            }
        if point.get("status") != "resolved":
            return {
                "ok": False,
                "status": "unavailable",
                "location": {"requested": requested},
                "providers": {},
                "error": point.get("error") or "Location could not be resolved.",
            }

        providers: dict[str, Any] = {}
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
        ok = any(provider.get("usable") for provider in providers.values())
        result: dict[str, Any] = {
            "ok": ok,
            "status": "ok" if ok else "unavailable",
            "location": {
                "requested": requested,
                "resolved": point["display"],
                "name": point["name"],
                "latitude": point.get("latitude"),
                "longitude": point.get("longitude"),
                "precision": "representative_area" if point.get("representative") else "geocoded",
                "bmkg_adm4": point.get("adm4"),
            },
            "providers": providers,
            "window": {"start": window_start, "end": window_end, "timezone": "Asia/Jakarta"},
            "trust_level": "untrusted_external_web",
        }
        if not ok:
            result["error"] = "Weather providers returned no usable temperature, condition, wind, or precipitation values."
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

        requested_hours = self._window_hour_labels(stops, start, end)
        risks = [self._rain_risk(stop) for stop in stops]
        known_risks = [risk for risk in risks if risk != "unknown"]
        incomplete_stops = any(
            not stop.get("ok") or risk == "unknown"
            for stop, risk in zip(stops, risks, strict=False)
        )
        aggregate_risk = (
            "unknown"
            if incomplete_stops or not known_risks
            else max(known_risks, key={"low": 0, "moderate": 1, "high": 2}.get)
        )
        successful = any(stop.get("ok") and risk != "unknown" for stop, risk in zip(stops, risks, strict=False))
        return {
            "ok": successful,
            "status": "partial" if successful and incomplete_stops else "ok" if successful else "unavailable",
            "route": {"origin": requested_origin, "destination": requested_destination, "points": route_points},
            "window": {
                "departure_time": _format_datetime(start) if departure_time else None,
                "arrival_time": _format_datetime(end) if arrival_time else None,
                "evaluated_from": _format_datetime(start),
                "evaluated_through": _format_datetime(end),
                "timezone": "Asia/Jakarta",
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
        normalized = requested.casefold()
        if not normalized:
            return {"status": "unavailable", "error": "Location is required."}
        if normalized in {"here", "di sini", "sini", "current location", "my location", "lokasi saya"}:
            return {"status": "unavailable", "error": "A device location is not available; specify a place instead."}
        if len(requested) > 80 or _PRECISE_LOCATION_MARKERS.search(requested):
            return {
                "status": "unavailable",
                "error": "Please provide a neighborhood or city; precise addresses are not sent to weather providers.",
            }
        key = _ALIAS_TO_KEY.get(normalized)
        known = dict(_KNOWN_LOCATIONS[key]) if key else None
        query_name = str(known.get("geocode_name") if known else _GEOCODING_ALIASES.get(normalized, requested))
        point: dict[str, Any] = {**(known or {}), "name": known.get("name") if known else requested}
        if point.get("latitude") is None or point.get("longitude") is None:
            geocode_params: dict[str, Any] = {"name": query_name, "count": 10, "language": "id"}
            if known or any(token in query_name.casefold() for token in ("indonesia", "bekasi", "jakarta", "depok", "bogor", "tangerang")):
                geocode_params["countryCode"] = "ID"
            params = urllib.parse.urlencode(geocode_params)
            url = f"{OPEN_METEO_GEOCODING}?{params}"
            fetched = await self.web_intel.fetch_structured(
                url,
                response_format="json",
                ttl_seconds=86400,
                stale_max_age_seconds=7 * 86400,
            )
            results = ((fetched.get("data") or {}).get("results") or []) if fetched.get("ok") else []
            candidates = [
                result for result in results
                if not geocode_params.get("countryCode") or str(result.get("country_code") or "").upper() == "ID"
            ]
            exact_names = {
                str(point.get("name") or requested).casefold(),
                query_name.split(",", 1)[0].strip().casefold(),
            }
            exact = [candidate for candidate in candidates if str(candidate.get("name") or "").casefold() in exact_names]
            if len(exact) > 1:
                admins = {
                    (
                        str(item.get("admin1") or "").casefold(),
                        str(item.get("admin2") or "").casefold(),
                        str(item.get("admin3") or "").casefold(),
                    )
                    for item in exact
                }
                coordinates = {
                    (_as_number(item.get("latitude")), _as_number(item.get("longitude")))
                    for item in exact
                    if item.get("latitude") is not None and item.get("longitude") is not None
                }
                distinct_points = len(coordinates) > 1 or len(coordinates) != len(exact)
                if len(admins) > 1 or distinct_points:
                    return {
                        "status": "ambiguous",
                        "candidates": [
                            {
                                "label": ", ".join(
                                    str(v) for v in (item.get("name"), item.get("admin2"), item.get("admin1")) if v
                                ),
                                **(
                                    {"note": "More than one exact-name geocoder point matched; specify a district or neighborhood."}
                                    if distinct_points
                                    else {}
                                ),
                            }
                            for item in exact[:5]
                        ],
                    }
            if not exact and candidates:
                return {
                    "status": "ambiguous",
                    "candidates": [
                        {
                            "label": ", ".join(
                                str(v) for v in (item.get("name"), item.get("admin2"), item.get("admin1")) if v
                            ),
                            "note": "Closest geocoder candidate; exact place-name match required before checking weather.",
                        }
                        for item in candidates[:5]
                    ],
                }
            selected = exact[0] if exact else None
            if selected:
                point.update(
                    {
                        "name": str(selected.get("name") or point["name"]),
                        "display": point.get("display") if known else ", ".join(
                            str(value) for value in (selected.get("name"), selected.get("admin2"), selected.get("admin1"), selected.get("country")) if value
                        ),
                        "latitude": _as_number(selected.get("latitude")),
                        "longitude": _as_number(selected.get("longitude")),
                        "representative": bool(known),
                    }
                )
            elif not known:
                return {"status": "unavailable", "error": f"No Indonesian location matched {requested!r}."}
        if point.get("latitude") is None or point.get("longitude") is None:
            point["latitude"] = point["longitude"] = None
        if not point.get("display"):
            point["display"] = point["name"]
        point["status"] = "resolved"
        return point

    async def _get_open_meteo(
        self,
        point: dict[str, Any],
        window_start: str | None,
        window_end: str | None,
        refresh: bool,
    ) -> dict[str, Any]:
        if point.get("latitude") is None or point.get("longitude") is None:
            return self._provider_unavailable("Open-Meteo", OPEN_METEO_FORECAST, "location coordinates unavailable")
        params = urllib.parse.urlencode(
            {
                "latitude": point["latitude"],
                "longitude": point["longitude"],
                "current": "temperature_2m,relative_humidity_2m,apparent_temperature,precipitation,rain,showers,weather_code,wind_speed_10m,wind_direction_10m",
                "hourly": "temperature_2m,relative_humidity_2m,apparent_temperature,precipitation_probability,precipitation,rain,showers,weather_code,wind_speed_10m,wind_direction_10m",
                "timezone": "Asia/Jakarta",
                "forecast_days": 3,
                "wind_speed_unit": "kmh",
            }
        )
        url = f"{OPEN_METEO_FORECAST}?{params}"
        fetched = await self.web_intel.fetch_structured(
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
            "weather_code": current_code,
            "condition": _weather_condition(current_code),
            "observation_note": "Open-Meteo model-derived current conditions; not a station observation.",
        }
        hourly_data = data.get("hourly") or {}
        time_values = hourly_data.get("time") or []
        start_dt = _parse_datetime(window_start) or datetime.now(WIB)
        end_dt = _parse_datetime(window_end) or start_dt + timedelta(hours=24)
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
            hours.append(
                {
                    "valid_at": valid_at,
                    "precipitation_interval_start": _format_datetime(precipitation_start),
                    "precipitation_interval_end": _format_datetime(parsed),
                    "data_kind": "forecast",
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
                    "weather_code": _as_number(weather_code),
                    "condition": _weather_condition(weather_code),
                    "condition_validity": "instant_and_preceding_hour_precipitation",
                }
            )
            if len(hours) >= 24:
                break
        return {
            "ok": True,
            **meta,
            "data_kind": "model_forecast",
            "timezone": data.get("timezone") or "Asia/Jakarta",
            "current": normalized_current,
            "hourly": hours,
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
        fetched = await self.web_intel.fetch_structured(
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
        origin_key = _ALIAS_TO_KEY.get(origin_norm)
        destination_key = _ALIAS_TO_KEY.get(destination_norm)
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
        provider = (stop.get("providers") or {}).get("open_meteo") or {}
        for hour in provider.get("hourly") or []:
            probability = _as_number(hour.get("precipitation_probability_pct"))
            amount = _as_number(hour.get("precipitation_mm"))
            if probability is not None:
                probabilities.append(float(probability))
            if amount is not None:
                amounts.append(float(amount))
        if not probabilities and not amounts:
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
