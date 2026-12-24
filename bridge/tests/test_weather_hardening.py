"""Comprehensive deterministic tests for Advanced Weather Intelligence hardening.

Zero LLM tokens consumed: exercises location resolution, multi-provider fallback,
circuit breakers, temporal windows, rain onset/cessation analysis, commute corridor
approximations, multi-turn context continuity, and honest unavailable/stale states.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

WIB = timezone(timedelta(hours=7))


class _ScriptedWebIntel:
    def __init__(self, handler: Any) -> None:
        self.handler = handler
        self.calls: list[dict[str, Any]] = []

    async def fetch_structured(self, url: str, **kwargs: Any) -> dict[str, Any]:
        self.calls.append({"url": url, **kwargs})
        return self.handler(url, len(self.calls))


def _live_wrap(data: Any, *, freshness: str = "fresh", source_status: str = "live", age: int = 0) -> dict[str, Any]:
    now_iso = datetime.now(WIB).isoformat(timespec="seconds")
    return {
        "ok": True,
        "data": data,
        "source_status": source_status,
        "retrieved_at": now_iso,
        "validated_at": now_iso,
        "cache_age_seconds": age,
        "freshness": freshness,
    }


def _sample_om_payload(base_dt: datetime | None = None) -> dict[str, Any]:
    base = (base_dt or datetime.now(WIB)).replace(minute=0, second=0, microsecond=0)
    times = [(base + timedelta(hours=i)).strftime("%Y-%m-%dT%H:00") for i in range(10)]
    return {
        "timezone": "Asia/Jakarta",
        "timezone_abbreviation": "WIB",
        "utc_offset_seconds": 25200,
        "current": {
            "time": times[0],
            "interval": 900,
            "temperature_2m": 30.4,
            "relative_humidity_2m": 78,
            "apparent_temperature": 35.2,
            "precipitation": 0.6,
            "rain": 0.6,
            "weather_code": 61,
            "wind_speed_10m": 14.0,
            "visibility": 4200,
        },
        "hourly": {
            "time": times,
            "temperature_2m": [30.0 - 0.3 * i for i in range(len(times))],
            "apparent_temperature": [34.5 - 0.3 * i for i in range(len(times))],
            "relative_humidity_2m": [76 + i for i in range(len(times))],
            "precipitation_probability": [75, 80, 70, 55, 30, 20, 15, 15, 10, 10],
            "precipitation": [1.8, 2.4, 1.2, 0.5, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
            "rain": [1.8, 2.4, 1.2, 0.5, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
            "weather_code": [61, 63, 61, 51, 3, 2, 2, 1, 1, 1],
            "wind_speed_10m": [14.0, 16.0, 12.0, 10.0, 8.0, 7.0, 7.0, 6.0, 6.0, 5.0],
        },
    }


def _sample_met_no_payload(base_dt: datetime | None = None) -> dict[str, Any]:
    base = (base_dt or datetime.now(WIB)).astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
    series = []
    for i in range(6):
        ts = (base + timedelta(hours=i)).isoformat().replace("+00:00", "Z")
        series.append({
            "time": ts,
            "data": {
                "instant": {
                    "details": {
                        "air_temperature": 29.5 - 0.2 * i,
                        "relative_humidity": 80.0,
                        "wind_speed": 3.5,
                        "cloud_area_fraction": 85.0,
                    }
                },
                "next_1_hours": {
                    "summary": {"symbol_code": "lightrain" if i < 2 else "cloudy"},
                    "details": {"precipitation_amount": 0.9 if i < 2 else 0.0},
                },
            },
        })
    return {"properties": {"timeseries": series}}


def _sample_bmkg_payload(adm4: str = "32.16.09.2004", desa: str = "Waluya") -> dict[str, Any]:
    now_wib = datetime.now(WIB).replace(minute=0, second=0, microsecond=0)
    return {
        "data": [{
            "lokasi": {"adm4": adm4, "desa": desa, "kecamatan": "Cikarang Utara", "kotkab": "Kabupaten Bekasi", "provinsi": "Jawa Barat"},
            "cuaca": [[{
                "analysis_date": now_wib.isoformat(),
                "local_datetime": now_wib.strftime("%Y-%m-%d %H:00:00"),
                "utc_datetime": now_wib.astimezone(timezone.utc).strftime("%Y-%m-%d %H:00:00"),
                "t": 30,
                "hu": 78,
                "weather_desc": "Hujan Ringan",
                "ws": 12,
                "wd": "Timur",
            }]],
        }]
    }


# ---------------------------------------------------------------------------
# 1. Indonesian Location Resolution & Disambiguation
# ---------------------------------------------------------------------------


def test_cikarang_utara_bekasi_and_related_admin_areas_resolve_accurately() -> None:
    from web_intel.weather import WeatherIntelligence

    def handler(url: str, _n: int) -> dict[str, Any]:
        if "api.open-meteo.com" in url:
            return _live_wrap(_sample_om_payload())
        if "api.bmkg.go.id" in url:
            return _live_wrap(_sample_bmkg_payload())
        return {"ok": False, "error": "not mocked"}

    wi = WeatherIntelligence(_ScriptedWebIntel(handler))

    # Exact failing input from user report!
    r_cu = asyncio.run(wi.get_weather("Cikarang Utara, Bekasi"))
    assert r_cu["ok"] is True
    assert r_cu["result_state"] == "available"
    assert r_cu["location"]["bmkg_adm4"] == "32.16.09.2004"
    assert "Cikarang Utara" in r_cu["location"]["resolved"]
    assert "Kabupaten Bekasi" in r_cu["location"]["resolved"]
    assert r_cu["location"]["resolution_confidence"] >= 0.92
    assert r_cu["location"]["broader_fallback"] is False

    # Related but distinct areas must never be conflated
    r_kab = asyncio.run(wi.get_weather("Kabupaten Bekasi"))
    assert r_kab["ok"] is True
    assert r_kab["location"]["precision"] == "regency_representative"
    assert r_kab["location"]["bmkg_adm4"] == "32.16.20.2001"

    r_pekayon = asyncio.run(wi.get_weather("Pekayon Jaya, Bekasi Selatan"))
    assert r_pekayon["ok"] is True
    assert r_pekayon["location"]["bmkg_adm4"] == "32.75.04.1001"

    r_bu = asyncio.run(wi.get_weather("Bekasi Utara"))
    assert r_bu["ok"] is True
    assert r_bu["location"]["bmkg_adm4"] == "32.75.03.1002"
    assert r_bu["location"]["resolved"] != r_pekayon["location"]["resolved"]

    # Bare "Bekasi" stays explicitly ambiguous (Kota Bekasi vs Kabupaten Bekasi)
    r_ambig = asyncio.run(wi.get_weather("Bekasi"))
    assert r_ambig["ok"] is False
    assert r_ambig["status"] == "ambiguous"
    assert r_ambig["result_state"] == "ambiguous_location"
    assert len(r_ambig["candidates"]) == 2

    # Misspelling typo rescue ("Cikarng Utara")
    r_typo = asyncio.run(wi.get_weather("Cikarng Utara"))
    assert r_typo["ok"] is True
    assert r_typo["location"]["bmkg_adm4"] == "32.16.09.2004"
    assert r_typo["location"]["resolution_source"] == "local_admin_registry_fuzzy"


def test_broader_area_fallback_and_nominatim_secondary_geocoder() -> None:
    from web_intel.weather import WeatherIntelligence

    # 1. Unknown sub-area inside known parent -> clearly labeled broader_area_fallback
    def handler_broader(url: str, _n: int) -> dict[str, Any]:
        if "geocoding-api.open-meteo.com" in url:
            return _live_wrap({"results": []})
        if "nominatim.openstreetmap.org" in url:
            return _live_wrap([])
        if "api.open-meteo.com" in url:
            return _live_wrap(_sample_om_payload())
        if "api.bmkg.go.id" in url:
            return _live_wrap(_sample_bmkg_payload())
        return {"ok": False, "error": "none"}

    wi = WeatherIntelligence(_ScriptedWebIntel(handler_broader))
    res = asyncio.run(wi.get_weather("Desa Fiktif, Cikarang Utara, Bekasi"))
    assert res["ok"] is True
    assert res["result_state"] == "partial"
    assert res["location"]["broader_fallback"] is True
    assert res["location"]["precision"] == "broader_area_fallback"
    assert "broader parent" in res["location"]["resolution_explanation"].lower()

    # 2. Completely unknown location -> unavailable + structured diagnostics
    res_unknown = asyncio.run(wi.get_weather("Desa Xyzzy Tidak Ada"))
    assert res_unknown["ok"] is False
    assert res_unknown["result_state"] == "unavailable"
    assert res_unknown["diagnostics"]["failure_stage"] == "location_resolution"
    assert res_unknown["diagnostics"]["error_code"] == "location_not_found"

    # 3. Nominatim secondary geocoder succeeds when Open-Meteo Geocoding returns []
    def handler_nom(url: str, _n: int) -> dict[str, Any]:
        if "geocoding-api.open-meteo.com" in url:
            return _live_wrap({"results": []})
        if "nominatim.openstreetmap.org" in url:
            return _live_wrap([{
                "name": "Jatiasih",
                "display_name": "Jatiasih, Kota Bekasi, Jawa Barat, Indonesia",
                "lat": "-6.2945",
                "lon": "106.9602",
                "class": "boundary",
                "address": {"city_district": "Jatiasih", "city": "Kota Bekasi", "state": "Jawa Barat", "country": "Indonesia", "country_code": "id"},
            }])
        if "api.open-meteo.com" in url:
            return _live_wrap(_sample_om_payload())
        return {"ok": False, "error": "none"}

    wi_nom = WeatherIntelligence(_ScriptedWebIntel(handler_nom))
    res_nom = asyncio.run(wi_nom.get_weather("Jatiasih, Kota Bekasi"))
    assert res_nom["ok"] is True
    assert res_nom["location"]["resolution_source"] == "nominatim_osm"
    assert abs(res_nom["location"]["latitude"] - (-6.2945)) < 0.01


# ---------------------------------------------------------------------------
# 2. Multi-Provider Resilience, Fallback, Stale Data & Circuit Breaker
# ---------------------------------------------------------------------------


def test_open_meteo_timeout_falls_back_to_met_norway_and_tracks_diagnostics() -> None:
    from web_intel.weather import WeatherIntelligence
    from weather_intelligence import build_editorial_weather_report

    def handler(url: str, _n: int) -> dict[str, Any]:
        if "api.open-meteo.com" in url:
            return {"ok": False, "source_status": "unavailable", "freshness": "unavailable", "error": "Request timed out"}
        if "api.met.no" in url:
            return _live_wrap(_sample_met_no_payload())
        if "api.bmkg.go.id" in url:
            return {"ok": False, "source_status": "unavailable", "freshness": "unavailable", "error": "HTTP 503"}
        return {"ok": False, "error": "none"}

    wi = WeatherIntelligence(_ScriptedWebIntel(handler))
    res = asyncio.run(wi.get_weather("Cikarang Utara, Bekasi"))
    assert res["ok"] is True
    assert res["fallback_used"] is True
    assert res["providers"]["met_no"]["usable"] is True
    assert res["providers"]["met_no"]["source"] == "MET Norway"

    report = build_editorial_weather_report(res, "Cek cuaca hari ini Cikarang Utara, Bekasi")
    assert report["block"] is not None
    assert "MET Norway" in report["block"]["reconciliation"]["label"]


def test_all_providers_unavailable_never_shows_stabil_and_surfaces_diagnostics() -> None:
    from web_intel.weather import WeatherIntelligence
    from weather_intelligence import build_editorial_weather_report, detect_forecast_trend

    assert detect_forecast_trend([])["kind"] == "unavailable"
    assert detect_forecast_trend([])["label"] == ""

    def handler(url: str, _n: int) -> dict[str, Any]:
        return {"ok": False, "source_status": "unavailable", "freshness": "unavailable", "error": "HTTP 429 Too Many Requests"}

    web = _ScriptedWebIntel(handler)
    wi = WeatherIntelligence(web)
    res = asyncio.run(wi.get_weather("Cikarang Utara, Bekasi"))
    assert res["ok"] is False
    assert res["result_state"] == "provider_error"
    assert res["diagnostics"]["error_code"] == "rate_limited"
    assert res["diagnostics"]["retryable"] is False

    report = build_editorial_weather_report(res, "Cek cuaca Cikarang Utara")
    assert report["block"]["result_state"] == "provider_error"
    assert report["block"]["locations"][0]["trend"]["label"] == ""
    assert "stabil" not in report["prose"].lower()


def test_circuit_breaker_opens_after_repeated_failures_and_stale_state_marked() -> None:
    from web_intel.weather import WeatherIntelligence

    def handler_fail(url: str, _n: int) -> dict[str, Any]:
        return {"ok": False, "source_status": "unavailable", "freshness": "unavailable", "error": "HTTP 429 rate limited"}

    wi = WeatherIntelligence(_ScriptedWebIntel(handler_fail))
    for _ in range(3):
        asyncio.run(wi.get_weather("Pekayon"))
    health = wi.get_provider_health()
    assert health["open_meteo"]["circuit_open"] is True

    # Stale cache must surface result_state == "stale"
    def handler_stale(url: str, _n: int) -> dict[str, Any]:
        if "api.open-meteo.com" in url:
            return _live_wrap(_sample_om_payload(), freshness="stale", source_status="stale_cache", age=2400)
        if "api.bmkg.go.id" in url:
            return _live_wrap(_sample_bmkg_payload(), freshness="stale", source_status="stale_cache", age=9000)
        return {"ok": False, "error": "none"}

    wi_stale = WeatherIntelligence(_ScriptedWebIntel(handler_stale))
    res_stale = asyncio.run(wi_stale.get_weather("Cikarang Utara, Bekasi"))
    assert res_stale["ok"] is True
    assert res_stale["result_state"] == "stale"


def test_evaluate_weather_alerts_preserves_bmkg_cap_warnings_and_commute_corridor() -> None:
    from web_intel.weather import WeatherIntelligence

    now = datetime.now(timezone.utc)
    eff = (now - timedelta(minutes=5)).isoformat(timespec="seconds").replace("+00:00", "Z")
    exp = (now + timedelta(minutes=55)).isoformat(timespec="seconds").replace("+00:00", "Z")
    cap = (
        f"<alert><identifier>bmkg-99</identifier><sender>BMKG</sender><status>Actual</status>"
        f"<msgType>Alert</msgType><scope>Public</scope><sent>{eff}</sent>"
        f"<info><event>Hujan Lebat</event><headline>Peringatan Hujan Lebat Bekasi</headline>"
        f"<description>Waspada hujan lebat.</description><severity>Severe</severity>"
        f"<effective>{eff}</effective><expires>{exp}</expires>"
        f"<area><areaDesc>Kabupaten Bekasi, Jawa Barat</areaDesc></area></info></alert>"
    )

    def handler(url: str, _n: int) -> dict[str, Any]:
        if "api.open-meteo.com" in url:
            return _live_wrap(_sample_om_payload())
        if "api.bmkg.go.id" in url:
            return _live_wrap(_sample_bmkg_payload())
        if "alerts/nowcast/id" in url:
            return _live_wrap(cap)
        return {"ok": False, "error": "none"}

    wi = WeatherIntelligence(_ScriptedWebIntel(handler))
    alerts_res = asyncio.run(wi.evaluate_weather_alerts(["waluya"]))
    assert any(a["source"] == "BMKG CAP Nowcast" for a in alerts_res["alerts"])

    commute = asyncio.run(wi.get_commute_weather("Pekayon Jaya, Bekasi Selatan", "Cikarang Utara, Bekasi"))
    assert commute["ok"] is True
    assert commute["route"]["route_geometry"] == "corridor_approximation"
    assert commute["weather_risk"]["highest_risk_segment"] is not None


# ---------------------------------------------------------------------------
# 3. Temporal Intelligence, Rain Cessation & Multi-Turn Follow-Up Continuity
# ---------------------------------------------------------------------------


def test_temporal_windows_indonesian_expressions_and_ampm_disambiguation() -> None:
    from temporal_context import resolve_time_window

    midday = datetime(2026, 12, 24, 12, 18, tzinfo=WIB)
    w_jam6 = resolve_time_window("Kalau berangkat jam 6?", now=midday)
    assert w_jam6 is not None
    assert "T18:00:00+07:00" in w_jam6["start_local"]

    early = datetime(2026, 12, 24, 4, 30, tzinfo=WIB)
    w_jam6_am = resolve_time_window("Kalau berangkat jam 6?", now=early)
    assert w_jam6_am is not None
    assert "T06:00:00+07:00" in w_jam6_am["start_local"]

    w_magrib = resolve_time_window("Setelah magrib hujan gak?", now=midday)
    assert w_magrib is not None and "T18:00:00+07:00" in w_magrib["start_local"]

    w_dini = resolve_time_window("Dini hari nanti gimana?", now=midday)
    assert w_dini is not None and w_dini["start_local"].startswith("2026-12-25T00:00:00+07:00")

    w_besok_pagi = resolve_time_window("Besok pagi hujan gak?", now=midday)
    assert w_besok_pagi is not None and w_besok_pagi["start_local"].startswith("2026-12-25T05:00:00+07:00")

    w_weekend = resolve_time_window("Akhir pekan ini gimana?", now=midday)
    assert w_weekend is not None and w_weekend["expression"] == "weekend"


def test_multiturn_followup_continuity_for_cikarang_utara_scenario() -> None:
    from friday_chat import _weather_tool_arguments
    from weather_intelligence import (
        answer_weather_followup_from_context,
        build_editorial_weather_report,
        detect_weather_followup,
        extract_weather_session_state,
        format_editorial_weather_message,
    )
    from web_intel.weather import WeatherIntelligence

    base_dt = datetime(2026, 12, 24, 15, 0, tzinfo=WIB)

    def handler(url: str, _n: int) -> dict[str, Any]:
        if "api.open-meteo.com" in url:
            return _live_wrap(_sample_om_payload(base_dt))
        if "api.bmkg.go.id" in url:
            return _live_wrap(_sample_bmkg_payload())
        return {"ok": False, "error": "none"}

    wi = WeatherIntelligence(_ScriptedWebIntel(handler))
    res = asyncio.run(
        wi.get_weather(
            "Cikarang Utara, Bekasi",
            window_start=base_dt.isoformat(),
            window_end=(base_dt + timedelta(hours=9)).isoformat(),
        )
    )
    msg = format_editorial_weather_message(res, "Cek cuaca hari ini Cikarang Utara, Bekasi")
    history = [
        {"role": "user", "content": "Cek cuaca hari ini Cikarang Utara, Bekasi"},
        {"role": "assistant", "content": msg},
    ]

    session = extract_weather_session_state(history)
    assert session is not None
    assert session["has_usable_snapshot"] is True
    assert "Cikarang Utara" in str(session["active_location"])

    ctx_block = session["block"]
    # 1. "Kalau berangkat jam 6?" -> keeps Cikarang Utara, evaluates 18:00 WIB
    assert detect_weather_followup("Kalau berangkat jam 6?", history) is True
    ans_6 = answer_weather_followup_from_context("Kalau berangkat jam 6?", ctx_block)
    assert ans_6 is not None and "18.00" in ans_6 and "Waluya" in ans_6

    # 2. "Nanti malam hujan gak?" -> keeps Cikarang Utara, checks 18:00-23:00
    assert detect_weather_followup("Nanti malam hujan gak?", history) is True
    ans_night = answer_weather_followup_from_context("Nanti malam hujan gak?", ctx_block)
    assert ans_night is not None and "Waluya" in ans_night

    # 3. "Ada kemungkinan hujan reda?" -> uses rain timeline analysis with hourly precision caveat
    ans_reda = answer_weather_followup_from_context("Ada kemungkinan hujan reda?", ctx_block)
    assert ans_reda is not None and "19.00" in ans_reda and "per jam" in ans_reda.lower()

    # 4. "Kalau gw naik motor gimana?" -> uses real metrics & states live traffic not checked
    ans_motor = answer_weather_followup_from_context("Kalau gw naik motor gimana?", ctx_block)
    assert ans_motor is not None and "jas hujan" in ans_motor.lower() and "lalu lintas" in ans_motor.lower()

    # 5. "Besok pagi di lokasi yang sama?" -> returns None from cached follow-up so live fetch runs,
    # AND `_weather_tool_arguments` inherits Cikarang Utara automatically!
    assert answer_weather_followup_from_context("Besok pagi di lokasi yang sama?", ctx_block) is None
    next_args = _weather_tool_arguments("Besok pagi di lokasi yang sama?", {}, recent_weather_context=ctx_block)
    assert "Cikarang Utara" in str(next_args.get("location") or "")

    # 6. "Update cuacanya dong" -> triggers refresh=True AND preserves active location!
    upd_args = _weather_tool_arguments("Update cuacanya dong", {}, recent_weather_context=ctx_block)
    assert upd_args.get("refresh") is True
    assert "Cikarang Utara" in str(upd_args.get("location") or "")
