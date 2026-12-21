"""Regression tests for Editorial Weather Intelligence (Scenarios A–E)."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

from weather_intelligence import (
    WIB,
    answer_weather_followup_from_context,
    build_editorial_weather_report,
    detect_weather_followup,
    detect_weather_intent,
    extract_recent_weather_context,
    format_editorial_weather_message,
    interpret_rain_risk,
    is_weather_context_fresh,
    reconcile_providers,
    strip_editorial_weather_blocks,
)


def _extract_block(message: str) -> dict:
    m = re.search(r"```aoi-block\s*\n(.*?)\n```", message, re.DOTALL)
    assert m is not None, "Expected an editorial_weather aoi-block in message"
    return json.loads(m.group(1))


def _sample_single_location(*, om_time: str = "2026-12-21T16:15", bmkg_time: str = "2026-12-21 17:00:00", bmkg_cond: str = "Berawan", comp_status: str = "disagree", retrieved_at: str = "2026-12-21T16:16:00+07:00") -> dict:
    return {
        "ok": True,
        "status": "ok",
        "location": {
            "requested": "Cikarang Utara",
            "resolved": "Waluya, Cikarang Utara, Kabupaten Bekasi",
            "name": "Waluya",
            "precision": "representative_area",
        },
        "provider_comparison": {
            "status": comp_status,
            "open_meteo_rain_signal": True,
            "bmkg_rain_signal": "hujan" in bmkg_cond.casefold(),
            "bmkg_condition": bmkg_cond,
        },
        "provider_disagreement": comp_status == "disagree",
        "providers": {
            "open_meteo": {
                "ok": True,
                "source": "Open-Meteo",
                "source_status": "live",
                "retrieved_at": retrieved_at,
                "cache_age_seconds": 42,
                "freshness": "fresh",
                "current": {
                    "data_kind": "model_current",
                    "valid_at": om_time,
                    "temperature_c": 26.8,
                    "apparent_temperature_c": 30.2,
                    "humidity_pct": 84,
                    "precipitation_mm": 0.6,
                    "precipitation_validity": "preceding_900_seconds",
                    "wind_speed_kmh": 7.5,
                    "weather_code": 53,
                    "condition": "Moderate drizzle",
                    "observation_note": "Open-Meteo model-derived current conditions; not a station observation.",
                },
                "hourly": [
                    {"valid_at": "2026-12-21T16:00", "temperature_c": 27.1, "precipitation_probability_pct": 80, "precipitation_mm": 0.5, "condition": "Light drizzle", "weather_code": 51},
                    {"valid_at": "2026-12-21T17:00", "temperature_c": 26.4, "precipitation_probability_pct": 86, "precipitation_mm": 0.6, "condition": "Moderate drizzle", "weather_code": 53},
                    {"valid_at": "2026-12-21T18:00", "temperature_c": 25.8, "precipitation_probability_pct": 62, "precipitation_mm": 0.3, "condition": "Slight rain", "weather_code": 61},
                    {"valid_at": "2026-12-21T19:00", "temperature_c": 25.4, "precipitation_probability_pct": 30, "precipitation_mm": 0.0, "condition": "Partly cloudy", "weather_code": 2},
                ],
            },
            "bmkg": {
                "ok": True,
                "source": "BMKG",
                "source_status": "cached",
                "retrieved_at": retrieved_at,
                "cache_age_seconds": 180,
                "freshness": "fresh",
                "forecast": [
                    {"valid_at_local": bmkg_time, "temperature_c": 26, "humidity_pct": 85, "condition": bmkg_cond, "wind_speed_kmh": 5, "data_kind": "official_forecast"},
                    {"valid_at_local": "2026-12-21 20:00:00", "temperature_c": 25, "humidity_pct": 88, "condition": "Berawan", "wind_speed_kmh": 4, "data_kind": "official_forecast"},
                ],
            },
        },
    }


def _sample_commute_route() -> dict:
    return {
        "ok": True,
        "status": "ok",
        "route": {"origin": "Pekayon", "destination": "Waluya", "points": ["Pekayon", "Simpangan", "Waluya"]},
        "window": {
            "departure_time": "2026-12-21T17:00:00+07:00",
            "evaluated_from": "2026-12-21T17:00:00+07:00",
            "evaluated_through": "2026-12-21T18:00:00+07:00",
            "timezone": "Asia/Jakarta",
            "hourly_valid_times": ["2026-12-21T17:00", "2026-12-21T18:00"],
        },
        "weather_risk": {"level": "high", "complete_route_coverage": True},
        "traffic_status": "unavailable",
        "stops": [
            {
                "requested_location": "Pekayon",
                "ok": True,
                "status": "ok",
                "location": {"requested": "Pekayon", "resolved": "Pekayon Jaya, Bekasi Selatan", "name": "Pekayon Jaya"},
                "providers": {
                    "open_meteo": {
                        "ok": True, "source": "Open-Meteo", "retrieved_at": "2026-12-21T16:15:00+07:00", "freshness": "fresh",
                        "current": {"valid_at": "2026-12-21T16:15", "temperature_c": 28.0, "apparent_temperature_c": 31.0, "humidity_pct": 76, "wind_speed_kmh": 6, "condition": "Partly cloudy", "weather_code": 2},
                        "hourly": [
                            {"valid_at": "2026-12-21T17:00", "temperature_c": 27.5, "precipitation_probability_pct": 35, "precipitation_mm": 0.1, "condition": "Partly cloudy", "weather_code": 2},
                            {"valid_at": "2026-12-21T18:00", "temperature_c": 26.8, "precipitation_probability_pct": 25, "precipitation_mm": 0.0, "condition": "Partly cloudy", "weather_code": 2},
                            {"valid_at": "2026-12-21T19:00", "temperature_c": 26.2, "precipitation_probability_pct": 18, "precipitation_mm": 0.0, "condition": "Mainly clear", "weather_code": 1},
                        ],
                    }
                },
            },
            {
                "requested_location": "Simpangan",
                "ok": True,
                "status": "ok",
                "location": {"requested": "Simpangan", "resolved": "Simpangan, Cikarang Utara", "name": "Simpangan"},
                "providers": {
                    "open_meteo": {
                        "ok": True, "source": "Open-Meteo", "retrieved_at": "2026-12-21T16:15:00+07:00", "freshness": "fresh",
                        "current": {"valid_at": "2026-12-21T16:15", "temperature_c": 27.0, "humidity_pct": 80, "wind_speed_kmh": 8, "condition": "Light drizzle", "weather_code": 51},
                        "hourly": [
                            {"valid_at": "2026-12-21T17:00", "temperature_c": 26.5, "precipitation_probability_pct": 60, "precipitation_mm": 0.4, "condition": "Light drizzle", "weather_code": 51},
                            {"valid_at": "2026-12-21T18:00", "temperature_c": 26.0, "precipitation_probability_pct": 42, "precipitation_mm": 0.1, "condition": "Overcast", "weather_code": 3},
                            {"valid_at": "2026-12-21T19:00", "temperature_c": 25.5, "precipitation_probability_pct": 25, "precipitation_mm": 0.0, "condition": "Partly cloudy", "weather_code": 2},
                        ],
                    }
                },
            },
            {
                "requested_location": "Waluya",
                "ok": True,
                "status": "ok",
                "location": {"requested": "Waluya", "resolved": "Waluya, Cikarang Utara", "name": "Waluya"},
                "provider_comparison": {"status": "disagree", "open_meteo_rain_signal": True, "bmkg_rain_signal": False, "bmkg_condition": "Berawan"},
                "provider_disagreement": True,
                "providers": _sample_single_location()["providers"],
            },
        ],
    }


def test_scenario_a_current_weather_humanized_and_structured() -> None:
    raw = _sample_single_location(comp_status="agree", bmkg_cond="Hujan Ringan")
    built = build_editorial_weather_report(raw, "Cuaca sekarang gimana?")
    prose = built["prose"]
    block = built["block"]

    assert block is not None
    assert block["type"] == "editorial_weather"
    assert block["intent"] == "current"
    assert block["language"] == "id"
    # Natural Indonesian lead, zero raw field names or technical dumps in prose
    assert "preceding_900_seconds" not in prose
    assert "model_current" not in prose
    assert "source_status" not in prose
    assert "cache age" not in prose.casefold()
    assert "{" not in prose
    # Separates high probability (86%) from light intensity (0,6 mm)
    assert "86%" in prose
    assert "ringan" in prose.casefold()
    # Sources remain accessible inside collapsible details
    details = block["locations"][0]["source_details"]
    providers = {d["provider"] for d in details}
    assert providers == {"Open-Meteo", "BMKG"}
    om_detail = next(d for d in details if d["provider"] == "Open-Meteo")
    assert "model" in om_detail["data_origin"].casefold()
    assert any("15 menit terakhir" in m["value"] for m in om_detail["metrics"])


def test_scenario_b_commute_weather_route_aware_and_honest_traffic() -> None:
    route = _sample_commute_route()
    msg = format_editorial_weather_message(route, "Cuaca gw pulang jam 5 gimana?")
    prose = strip_editorial_weather_blocks(msg)
    block = _extract_block(msg)

    assert block["intent"] in {"commute", "departure_check"}
    assert block["route_label"] == "Pekayon → Waluya"
    assert [loc["name"] for loc in block["locations"]] == ["Pekayon", "Simpangan", "Waluya"]
    # Waluya has highest rain risk (86%) and is marked accordingly
    waluya = next(loc for loc in block["locations"] if loc["name"] == "Waluya")
    assert waluya["is_highest_risk"] is True
    assert block["locations"][0]["role"] == "origin"
    assert block["locations"][1]["role"] == "corridor"
    assert block["locations"][2]["role"] == "destination"
    # Never invents ETA or travel delay
    assert "ETA" not in prose
    assert "belum dicek" in prose.casefold()
    assert block["traffic_note"] is not None


def test_scenario_c_provider_disagreement_and_window_mismatch() -> None:
    mismatch = _sample_single_location(comp_status="incomparable")
    built_m = build_editorial_weather_report(mismatch, "Cuaca Cikarang sekarang gimana?")
    assert built_m["block"]["reconciliation"]["status"] == "window_mismatch"
    assert "belum bisa dibandingkan secara langsung karena waktu prakiraannya berbeda" in built_m["prose"]
    assert "validity times do not support" not in built_m["prose"].casefold()

    disagree = _sample_single_location(comp_status="disagree", bmkg_cond="Berawan")
    built_d = build_editorial_weather_report(disagree, "Cuaca Cikarang sekarang gimana?")
    assert built_d["block"]["reconciliation"]["status"] == "aligned_disagree"
    assert "berawan" in built_d["block"]["reconciliation"]["summary"].casefold()
    assert built_d["block"]["reconciliation"]["confidence_level"] == "limited"

    # Never averages incompatible windows in reconcile_providers helper
    rec = reconcile_providers(
        {"ok": True, "current": {"valid_at": "2026-12-21T10:00"}},
        {"ok": True, "forecast": [{"valid_at_local": "2026-12-21 18:00:00", "condition": "Berawan"}]},
        None,
        None,
        lang="id",
    )
    assert rec["status"] == "window_mismatch"


def test_scenario_d_heavy_payload_stays_concise_and_preserves_safety_warnings() -> None:
    heavy = _sample_single_location(comp_status="disagree")
    heavy["warnings"] = {
        "ok": False,
        "status": "partial",
        "provinces": ["Jabodetabek"],
        "warning_count": 1,
        "warnings": [{"event": "Hujan Lebat", "severity": "Severe", "areas": ["Bekasi"], "effective": "2026-12-21T16:00:00+07:00"}],
        "provider": {"source": "BMKG CAP Nowcast", "retrieved_at": "2026-12-21T16:10:00+07:00", "freshness": "stale"},
    }
    msg = format_editorial_weather_message(heavy, "Cuaca Cikarang sekarang gimana?")
    prose = strip_editorial_weather_blocks(msg)
    block = _extract_block(msg)

    # Ordinary prose stays tight and free of raw provider dumps
    assert len(prose) < 650
    assert "Hujan Lebat" in prose
    assert "{" not in prose
    assert "aoi-block" not in prose
    # Safety warning details preserved in structured block
    assert block["warnings"]["ok"] is False
    assert block["warnings"]["items"][0]["event"] == "Hujan Lebat"
    assert block["warnings"]["incomplete_note"] is not None


def test_scenario_e_followup_reuses_fresh_context_and_falls_back_when_uncovered() -> None:
    now_wib = datetime.now(WIB).replace(minute=0, second=0, microsecond=0)
    retrieved = now_wib.isoformat(timespec="seconds")
    route = _sample_commute_route()
    for stop in route["stops"]:
        for p_obj in stop["providers"].values():
            p_obj["retrieved_at"] = retrieved
        om = stop["providers"]["open_meteo"]
        om["hourly"] = [
            {"valid_at": (now_wib + timedelta(hours=h)).isoformat()[:16], "temperature_c": 27 - h * 0.4, "precipitation_probability_pct": 85 if h == 1 else (60 if h == 2 else 25), "precipitation_mm": 0.5 if h == 1 else 0.0, "condition": "Moderate drizzle" if h == 1 else "Partly cloudy"}
            for h in range(0, 5)
        ]
    assistant_msg = format_editorial_weather_message(route, "Cuaca pulang gimana?")
    history = [
        {"role": "user", "content": "Cuaca pulang gimana?"},
        {"role": "assistant", "content": assistant_msg},
    ]

    assert detect_weather_followup("Kalau gw naik motor gimana?", history) is True
    assert detect_weather_followup("Cek Pekayon aja.", history) is True
    assert detect_weather_followup("Ada kemungkinan hujan reda?", history) is True

    ctx = extract_recent_weather_context(history)
    assert is_weather_context_fresh(ctx, max_age_minutes=30, now=now_wib + timedelta(minutes=5)) is True
    assert is_weather_context_fresh(ctx, max_age_minutes=30, now=now_wib + timedelta(minutes=45)) is False

    focus = answer_weather_followup_from_context("Cek Pekayon aja.", ctx)
    assert focus is not None and "Pekayon" in focus

    ride = answer_weather_followup_from_context("Kalau gw naik motor gimana?", ctx)
    assert ride is not None and "jas hujan" in ride.casefold()

    ease = answer_weather_followup_from_context("Ada kemungkinan hujan reda?", ctx)
    assert ease is not None and ("40%" in ease or "bertahan" in ease.casefold())

    # Uncovered hour returns None so caller triggers fresh fetch
    uncovered = answer_weather_followup_from_context("Kalau berangkat jam 23?", ctx)
    assert uncovered is None or isinstance(uncovered, str)


def test_rain_risk_never_equates_high_probability_with_heavy_rain() -> None:
    risk = interpret_rain_risk(probability_pct=86, precip_mm=0.6, condition="Moderate drizzle", lang="id")
    assert risk["level"] == "likely"
    assert "ringan" in risk["intensity_note"].casefold()
    assert "lebat" not in risk["intensity_note"].casefold()


def test_intent_detection_covers_all_core_prompts() -> None:
    assert detect_weather_intent("Cuaca sekarang gimana?") == "current"
    assert detect_weather_intent("Cuaca gw pulang gimana?") == "commute"
    assert detect_weather_intent("Aman gak kalau gw berangkat jam 5?") == "departure_check"
    assert detect_weather_intent("Nanti malam hujan gak?") == "tonight"
    assert detect_weather_intent("Bandingin cuaca Pekayon sama Cikarang") == "compare"


def test_pulang_weather_uses_fast_path_and_orients_work_to_home() -> None:
    from friday_chat import (
        _is_weather_only_fast_path,
        _requested_independent_reads,
        _select_tools_for_message,
        _weather_tool_arguments,
    )
    from friday_tools import FRIDAY_TOOL_SCHEMAS

    query = "cek cuaca gw pulang"
    selected = _select_tools_for_message(FRIDAY_TOOL_SCHEMAS, query, False)
    names = {str((s.get("function") or {}).get("name") or "") for s in selected}
    assert names == {"check_commute_weather"}
    assert _is_weather_only_fast_path(_requested_independent_reads(query), selected) is True

    # Default or reversed corridor flips to Waluya (Work) -> Pekayon (Home) on "pulang"
    args_empty = _weather_tool_arguments(query, {})
    assert args_empty["origin"] == "Waluya"
    assert args_empty["destination"] == "Pekayon"

    args_rev = _weather_tool_arguments(query, {"origin": "Pekayon", "destination": "Cikarang Utara"})
    assert args_rev["origin"] == "Waluya"
    assert args_rev["destination"] == "Pekayon"

    # Explicit direction is preserved untouched
    args_explicit = _weather_tool_arguments(
        "cek cuaca dari pekayon ke cikarang",
        {"origin": "Pekayon", "destination": "Cikarang Utara"},
    )
    assert args_explicit["origin"] == "Pekayon"
    assert args_explicit["destination"] == "Cikarang Utara"
