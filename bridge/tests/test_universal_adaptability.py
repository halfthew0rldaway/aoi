"""Universal Context, Location, Data-Shape & Fallback Test Matrix."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timedelta
from typing import Any

from adaptive_response import resolve_entity_reference
from weather_intelligence import (
    WIB,
    answer_weather_followup_from_context,
    build_editorial_weather_report,
    detect_weather_followup,
    extract_recent_weather_context,
    format_editorial_weather_message,
)
from web_intel.weather import WeatherIntelligence


def _extract_block(message: str) -> dict[str, Any]:
    m = re.search(r"```aoi-block[ \t]*\n(.*?)\n```", message, re.DOTALL | re.IGNORECASE)
    assert m is not None, f"Expected aoi-block in message: {message[:240]}"
    return json.loads(m.group(1))


class _FakeWeb:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.calls: list[str] = []

    async def fetch_structured(self, url: str, **_kwargs: Any) -> dict[str, Any]:
        self.calls.append(url)
        return self._handler(url)


def _om_payload(
    *,
    tz: str = "Asia/Jakarta",
    tz_abbr: str = "WIB",
    utc_offset: int = 25200,
    temp: float | None = 28.0,
    humidity: int | None = 75,
    wind: float | None = 8.0,
    rain_prob: int = 40,
    cond_code: int = 2,
    hours: int = 4,
    start_time: datetime | None = None,
) -> dict[str, Any]:
    base = (start_time or datetime.now(WIB)).replace(minute=0, second=0, microsecond=0)
    tlist = [(base + timedelta(hours=h)).strftime("%Y-%m-%dT%H:00") for h in range(hours)]
    return {
        "ok": True,
        "source_status": "live",
        "freshness": "fresh",
        "retrieved_at": base.isoformat(timespec="seconds"),
        "cache_age_seconds": 5,
        "data": {
            "timezone": tz,
            "timezone_abbreviation": tz_abbr,
            "utc_offset_seconds": utc_offset,
            "current": {
                "time": tlist[0],
                "interval": 900,
                "temperature_2m": temp,
                "apparent_temperature": (temp + 2.0) if temp is not None else None,
                "relative_humidity_2m": humidity,
                "wind_speed_10m": wind,
                "precipitation": 0.0,
                "weather_code": cond_code,
            },
            "hourly": {
                "time": tlist,
                "temperature_2m": [(temp - i * 0.5) if temp is not None else None for i in range(hours)],
                "precipitation_probability": [rain_prob for _ in range(hours)],
                "precipitation": [0.2 if rain_prob >= 50 else 0.0 for _ in range(hours)],
                "weather_code": [cond_code for _ in range(hours)],
                "relative_humidity_2m": [humidity for _ in range(hours)],
                "wind_speed_10m": [wind for _ in range(hours)],
            },
        },
    }


def _make_location_item(
    name: str,
    *,
    resolved: str | None = None,
    tz: str = "Asia/Jakarta",
    tz_abbr: str = "WIB",
    country_code: str = "ID",
    temp: float | None = 27.0,
    humidity: int | None = 80,
    wind: float | None = 6.0,
    rain_prob: int = 35,
    extra_fields: dict[str, Any] | None = None,
    om_ok: bool = True,
    bmkg_ok: bool = False,
) -> dict[str, Any]:
    now = datetime.now(WIB).replace(minute=0, second=0, microsecond=0)
    retrieved = datetime.now(WIB).isoformat(timespec="seconds")
    providers: dict[str, Any] = {}
    if om_ok:
        providers["open_meteo"] = {
            "ok": True,
            "source": "Open-Meteo",
            "retrieved_at": retrieved,
            "freshness": "fresh",
            "timezone": tz,
            "timezone_abbreviation": tz_abbr,
            "current": {
                "valid_at": now.strftime("%Y-%m-%dT%H:00"),
                "temperature_c": temp,
                "humidity_pct": humidity,
                "wind_speed_kmh": wind,
                "condition": "Partly cloudy" if rain_prob < 60 else "Light drizzle",
                "weather_code": 2 if rain_prob < 60 else 51,
            },
            "hourly": [
                {
                    "valid_at": (now + timedelta(hours=h)).strftime("%Y-%m-%dT%H:00"),
                    "temperature_c": (temp - h * 0.3) if temp is not None else None,
                    "precipitation_probability_pct": rain_prob,
                    "precipitation_mm": 0.4 if rain_prob >= 60 else 0.0,
                    "condition": "Light drizzle" if rain_prob >= 60 else "Partly cloudy",
                    "weather_code": 51 if rain_prob >= 60 else 2,
                }
                for h in range(4)
            ],
        }
    else:
        providers["open_meteo"] = {"ok": False, "source": "Open-Meteo", "error": "timeout"}
    if bmkg_ok:
        providers["bmkg"] = {
            "ok": True,
            "source": "BMKG",
            "retrieved_at": retrieved,
            "freshness": "fresh",
            "forecast": [
                {
                    "valid_at_local": now.strftime("%Y-%m-%d %H:00:00"),
                    "temperature_c": 26,
                    "condition": "Berawan",
                }
            ],
        }
    item: dict[str, Any] = {
        "ok": om_ok or bmkg_ok,
        "status": "ok" if (om_ok or bmkg_ok) else "unavailable",
        "location": {
            "requested": name,
            "name": name,
            "resolved": resolved or name,
            "timezone": tz,
            "timezone_abbreviation": tz_abbr,
            "country_code": country_code,
        },
        "providers": providers,
    }
    if extra_fields:
        item.update(extra_fields)
    return item


# ---------------------------------------------------------------------------
# 1. Location Resolution (Arbitrary ID, International, Ambiguous, Aliases)
# ---------------------------------------------------------------------------


def test_global_city_tokyo_resolves_without_indonesia_rejection_and_keeps_jst() -> None:
    def handler(url: str) -> dict[str, Any]:
        if "geocoding-api.open-meteo.com" in url:
            assert "countryCode=ID" not in url
            return {
                "ok": True,
                "data": {
                    "results": [
                        {
                            "name": "Tokyo",
                            "country": "Japan",
                            "country_code": "JP",
                            "admin1": "Tokyo",
                            "latitude": 35.6762,
                            "longitude": 139.6503,
                            "timezone": "Asia/Tokyo",
                        }
                    ]
                },
            }
        assert "timezone=auto" in url
        return _om_payload(tz="Asia/Tokyo", tz_abbr="JST", utc_offset=32400, temp=12.0, cond_code=1)

    res = asyncio.run(WeatherIntelligence(_FakeWeb(handler)).get_weather("Tokyo"))
    assert res["ok"] is True
    assert res["location"]["country_code"] == "JP"
    assert res["location"]["timezone"] == "Asia/Tokyo"
    assert "bmkg" not in res["providers"]

    msg = format_editorial_weather_message(res, "What is the weather in Tokyo?")
    block = _extract_block(msg)
    assert block["timezone_label"] == "JST"
    assert "WIB" not in msg
    assert "outside BMKG coverage" in block["reconciliation"]["summary"]


def test_user_defined_alias_and_indonesian_admin_prefix() -> None:
    def handler(url: str) -> dict[str, Any]:
        if "geocoding-api.open-meteo.com" in url:
            return {
                "ok": True,
                "data": {
                    "results": [
                        {
                            "name": "Kota Bandung",
                            "country": "Indonesia",
                            "country_code": "ID",
                            "admin1": "Jawa Barat",
                            "admin2": "Kotamadya Bandung",
                            "feature_code": "PPLA",
                            "population": 2528163,
                            "latitude": -6.92222,
                            "longitude": 107.60694,
                            "timezone": "Asia/Jakarta",
                        },
                        {
                            "name": "Bandung",
                            "country": "Indonesia",
                            "country_code": "ID",
                            "admin1": "Jawa Timur",
                            "admin2": "Kabupaten Tulungagung",
                            "feature_code": "PPLA3",
                            "latitude": -8.1676,
                            "longitude": 111.7844,
                        },
                    ]
                },
            }
        return _om_payload(temp=23.0)

    wx = WeatherIntelligence(_FakeWeb(handler), extra_aliases={"studio lama": "Kota Bandung"})
    res = asyncio.run(wx.get_weather("studio lama"))
    assert res["ok"] is True
    assert res["location"]["name"] == "Kota Bandung"
    assert res["location"]["country_code"] == "ID"


def test_unknown_location_and_ambiguous_multi_country_geocoder() -> None:
    def unknown_handler(_url: str) -> dict[str, Any]:
        return {"ok": True, "data": {"results": []}}

    res_u = asyncio.run(WeatherIntelligence(_FakeWeb(unknown_handler)).get_weather("ZyxwvutCity"))
    assert res_u["ok"] is False
    assert "No location matched" in res_u["error"]

    def amb_handler(_url: str) -> dict[str, Any]:
        return {
            "ok": True,
            "data": {
                "results": [
                    {"name": "Springfield", "admin1": "Illinois", "country": "United States", "country_code": "US", "latitude": 39.78, "longitude": -89.65},
                    {"name": "Springfield", "admin1": "Massachusetts", "country": "United States", "country_code": "US", "latitude": 42.10, "longitude": -72.58},
                ]
            },
        }

    res_a = asyncio.run(WeatherIntelligence(_FakeWeb(amb_handler)).get_weather("Springfield"))
    assert res_a["status"] == "ambiguous"
    assert len(res_a["candidates"]) == 2


# ---------------------------------------------------------------------------
# 2. Data-Shape & Layered Fallback Tests
# ---------------------------------------------------------------------------


def test_empty_locations_does_not_crash_and_returns_honest_prose() -> None:
    built = build_editorial_weather_report({"ok": False, "locations": [], "error": "No matches"}, "Cek cuaca")
    assert built["block"] is None
    assert "No matches" in built["prose"]

    msg = format_editorial_weather_message({"ok": False, "stops": [], "route": {"origin": "A", "destination": "B"}}, "Cek rute")
    assert "couldn't write a complete summary" not in msg.casefold()


def test_missing_optional_fields_nulls_and_extra_unknown_fields() -> None:
    item = _make_location_item(
        "Denpasar",
        tz="Asia/Makassar",
        tz_abbr="WITA",
        temp=29.0,
        humidity=None,
        wind=None,
        extra_fields={"unexpected_provider_field": {"nested": [1, 2, 3]}},
    )
    msg = format_editorial_weather_message(item, "Cuaca Denpasar gimana?")
    block = _extract_block(msg)
    loc = block["locations"][0]
    assert loc["humidity_pct"] is None
    assert loc["wind_kmh"] is None
    assert loc["timezone_label"] == "WITA"
    assert "WITA" in msg
    assert "WIB" not in msg


def test_imperial_units_conversion_for_english_request() -> None:
    item = _make_location_item("London", tz="Europe/London", tz_abbr="GMT", country_code="GB", temp=20.0, wind=16.0)
    msg = format_editorial_weather_message(item, "Weather in London in Fahrenheit and mph")
    block = _extract_block(msg)
    assert block["unit_system"] == "imperial"
    assert block["temp_unit"] == "°F"
    assert block["wind_unit"] == "mph"
    assert "68°F" in msg


def test_partial_provider_and_both_unavailable_explanations() -> None:
    bmkg_only = _make_location_item("Waluya", om_ok=False, bmkg_ok=True)
    msg = format_editorial_weather_message(bmkg_only, "Cuaca Waluya gimana?")
    block = _extract_block(msg)
    assert "BMKG" in block["reconciliation"]["label"]
    assert "Open-Meteo" in block["reconciliation"]["summary"]

    none_ok = _make_location_item("Waluya", om_ok=False, bmkg_ok=False)
    msg_none = format_editorial_weather_message(none_ok, "Cuaca Waluya gimana?")
    assert "couldn't write a complete summary" not in msg_none.casefold()


def test_ten_point_route_preserves_all_ten_stops() -> None:
    names = [f"Stop{i}" for i in range(1, 11)]
    stops = [_make_location_item(n, rain_prob=20 + i * 5) for i, n in enumerate(names)]
    route_payload = {
        "ok": True,
        "status": "ok",
        "route": {"origin": "Stop1", "destination": "Stop10", "points": names},
        "stops": stops,
    }
    msg = format_editorial_weather_message(route_payload, "Cuaca sepanjang rute Stop1 ke Stop10")
    block = _extract_block(msg)
    assert len(block["locations"]) == 10
    assert block["locations"][0]["name"] == "Stop1"
    assert block["locations"][-1]["name"] == "Stop10"


# ---------------------------------------------------------------------------
# 3. Conversation Context & Entity Continuity (ALL Categories + Waluya Regression)
# ---------------------------------------------------------------------------


def test_cek_waluya_aja_followup_returns_full_single_location_editorial_card() -> None:
    route_payload = {
        "ok": True,
        "status": "ok",
        "route": {"origin": "Pekayon", "destination": "Waluya", "points": ["Pekayon", "Simpangan", "Waluya"]},
        "stops": [
            _make_location_item("Pekayon", rain_prob=35),
            _make_location_item("Simpangan", rain_prob=65),
            _make_location_item("Waluya", rain_prob=80),
        ],
    }
    prev_reply = format_editorial_weather_message(route_payload, "Cek cuaca gw pulang hari ini")
    history = [
        {"role": "user", "content": "Cek cuaca gw pulang hari ini"},
        {"role": "assistant", "content": prev_reply},
    ]

    assert detect_weather_followup("Cek Waluya aja", history) is True
    ctx = extract_recent_weather_context(history)
    assert ctx is not None

    focused = answer_weather_followup_from_context("Cek Waluya aja", ctx)
    assert focused is not None
    block = _extract_block(focused)
    assert block["type"] == "editorial_weather"
    assert block["route_label"] is None
    assert len(block["locations"]) == 1
    assert block["locations"][0]["name"] == "Waluya"
    assert block["locations"][0]["role"] == "point"
    assert "couldn't write a complete summary" not in focused.casefold()

    # Ordinal subset comparison ("Bandingin yang kedua sama yang pertama")
    cmp_msg = answer_weather_followup_from_context("Bandingin yang kedua sama yang pertama", ctx)
    assert cmp_msg is not None
    cmp_block = _extract_block(cmp_msg)
    assert cmp_block["intent"] == "compare"
    assert [l["name"] for l in cmp_block["locations"]] == ["Pekayon", "Simpangan"]

    # Anaphoric reference ("Cek lokasi yang tadi lagi")
    again = answer_weather_followup_from_context("Cek lokasi yang tadi lagi", ctx)
    assert again is not None
    assert _extract_block(again)["locations"][0]["name"] == "Waluya"

    # Destination replacement must return None so caller fetches live Bandung!
    assert answer_weather_followup_from_context("Ganti tujuan ke Bandung", ctx) is None


def test_waluya_regression_in_friday_chat_contextual_routing() -> None:
    from friday_chat import _is_contextual_weather_followup, _weather_tool_arguments

    route_payload = {
        "ok": True,
        "status": "ok",
        "route": {"origin": "Pekayon", "destination": "Waluya", "points": ["Pekayon", "Simpangan", "Waluya"]},
        "stops": [
            _make_location_item("Pekayon"),
            _make_location_item("Simpangan"),
            _make_location_item("Waluya"),
        ],
    }
    history = [
        {"role": "user", "content": "Cek cuaca gw pulang"},
        {"role": "assistant", "content": format_editorial_weather_message(route_payload, "Cek cuaca gw pulang")},
    ]
    assert _is_contextual_weather_followup("Cek Waluya aja", history) is True
    assert _is_contextual_weather_followup("Ganti tujuan ke Bandung", history) is True

    ctx = extract_recent_weather_context(history)
    args_focus = _weather_tool_arguments("Cek Waluya aja", {}, recent_weather_context=ctx)
    assert args_focus["location"] == "Waluya"

    args_dest = _weather_tool_arguments("Ganti tujuan ke Bandung", {}, recent_weather_context=ctx)
    assert args_dest["origin"] == "Pekayon"
    assert args_dest["destination"] == "Bandung"


def test_universal_entity_resolution_across_non_weather_categories() -> None:
    tech_msg = (
        "Here is the comparison:\n\n```aoi-block\n"
        + json.dumps({
            "type": "tech_comparison",
            "title": "GPU Comparison",
            "products": [{"name": "RTX 4060"}, {"name": "RX 7600 XT"}, {"name": "RTX 4070"}],
        })
        + "\n```"
    )
    resolved = resolve_entity_reference(
        "Yang kedua bandingin sama RTX 4070",
        [{"role": "assistant", "content": tech_msg}],
    )
    assert resolved is not None
    assert resolved["block_type"] == "tech_comparison"
    names = {e["name"] for e in resolved["entities"]}
    assert "RX 7600 XT" in names
    assert "RTX 4070" in names


def test_stream_friday_chat_cek_waluya_aja_fresh_and_stale_empty_synthesis(tmp_path, monkeypatch) -> None:
    """End-to-end regression proving 'Cek Waluya aja' never hits the generic summary error."""
    import httpx
    import friday_chat
    import friday_tools
    from chat_execution import TurnLimits
    from snapshot_store import SnapshotStore

    route_payload = {
        "ok": True,
        "status": "ok",
        "route": {"origin": "Pekayon", "destination": "Waluya", "points": ["Pekayon", "Simpangan", "Waluya"]},
        "stops": [
            _make_location_item("Pekayon", rain_prob=30),
            _make_location_item("Simpangan", rain_prob=55),
            _make_location_item("Waluya", rain_prob=75),
        ],
    }
    fresh_prev = format_editorial_weather_message(route_payload, "Cek cuaca gw pulang hari ini")
    store = SnapshotStore(tmp_path, live_mode=False)

    async def _collect(history: list[dict[str, Any]]) -> dict[str, Any]:
        done: dict[str, Any] = {}
        async for ev, data in friday_chat.stream_friday_chat(
            store,
            history,
            include_memory=False,
            include_pulse=False,
            include_graph=False,
            include_tasks=False,
            override_url="http://mock.invalid/v1",
            override_key="test-key",
            override_model="test-model",
        ):
            if ev == "done":
                done = data
        return done

    # 1. Fresh context (< 30 min): instant full single-location editorial card, zero LLM needed
    fresh_done = asyncio.run(
        _collect([
            {"role": "user", "content": "Cek cuaca gw pulang hari ini"},
            {"role": "assistant", "content": fresh_prev},
            {"role": "user", "content": "Cek Waluya aja"},
        ])
    )
    assert fresh_done["engine"] == "weather_context_followup"
    assert "couldn't write a complete summary" not in fresh_done["full_text"].casefold()
    fresh_block = _extract_block(fresh_done["full_text"])
    assert len(fresh_block["locations"]) == 1
    assert fresh_block["locations"][0]["name"] == "Waluya"
    assert fresh_block["route_label"] is None

    # 2. Stale context (> 30 min) + live fetch + EMPTY synthesis from model -> still renders full card!
    stale_time = (datetime.now(WIB) - timedelta(hours=2)).isoformat(timespec="seconds")
    stale_prev = re.sub(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+07:00", stale_time, fresh_prev)
    calls = {"n": 0}

    def provider(_req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            tc = {
                "choices": [{
                    "delta": {
                        "tool_calls": [{
                            "index": 0,
                            "id": "call-wx-waluya",
                            "type": "function",
                            "function": {"name": "check_commute_weather", "arguments": "{}"},
                        }]
                    }
                }]
            }
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content="data: " + json.dumps(tc) + "\n\ndata: [DONE]\n\n")
        # Simulate model emitting empty text on synthesis round!
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content='data: {"choices":[{"delta":{"content":""}}]}\n\ndata: [DONE]\n\n')

    client = httpx.AsyncClient(transport=httpx.MockTransport(provider))
    executed_args: list[dict[str, Any]] = []

    async def fake_execute(name: str, args: dict[str, Any], *_a: Any, **_kw: Any) -> str:
        if name == "check_commute_weather":
            executed_args.append(args)
            return json.dumps(_make_location_item("Waluya", temp=27.5, rain_prob=70), ensure_ascii=False)
        return json.dumps({"ok": True})

    monkeypatch.setattr(friday_tools, "execute_friday_tool", fake_execute)
    monkeypatch.setattr(friday_chat, "_get_pooled_llm_client", lambda: client)
    monkeypatch.setattr(friday_chat, "_prioritize_models", lambda *_a, **_kw: ["test-model"])
    monkeypatch.setattr(friday_chat, "_build_system_prompt", lambda **_kw: ("system", {"recall_count": 0, "recalled_rules": [], "recalled_edges": [], "injected_intel_nodes": []}))
    monkeypatch.setattr(friday_chat, "_record_turn_learning", lambda **_kw: None)

    stale_done = asyncio.run(
        _collect([
            {"role": "user", "content": "Cek cuaca gw pulang hari ini"},
            {"role": "assistant", "content": stale_prev},
            {"role": "user", "content": "Cek Waluya aja"},
        ])
    )
    assert executed_args and executed_args[0]["location"] == "Waluya"
    assert "couldn't write a complete summary" not in stale_done["full_text"].casefold()
    stale_block = _extract_block(stale_done["full_text"])
    assert stale_block["type"] == "editorial_weather"
    assert len(stale_block["locations"]) == 1
    assert stale_block["locations"][0]["name"] == "Waluya"
