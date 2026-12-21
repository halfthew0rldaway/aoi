from __future__ import annotations

from typing import Any


class _FakeWebIntelligence:
    def __init__(self, responses: dict[str, dict[str, Any]] | None = None) -> None:
        self.responses = responses or {}
        self.calls: list[dict[str, Any]] = []

    async def fetch_structured(self, url: str, **kwargs: Any) -> dict[str, Any]:
        self.calls.append({"url": url, **kwargs})
        for prefix, response in self.responses.items():
            if prefix in url:
                return response
        return {"ok": False, "source_status": "unavailable", "error": "not configured in test"}


def _open_meteo_payload(times: list[str] | None = None) -> dict[str, Any]:
    times = times or ["2026-12-01T17:00", "2026-12-01T18:00"]
    return {
        "timezone": "Asia/Jakarta",
        "current": {
            "time": "2026-12-01T17:00",
            "interval": 900,
            "temperature_2m": 31.2,
            "relative_humidity_2m": 72,
            "apparent_temperature": 36.1,
            "precipitation": 0.2,
            "rain": 0.2,
            "weather_code": 61,
            "wind_speed_10m": 8.4,
        },
        "hourly": {
            "time": times,
            "temperature_2m": [30.0 + index for index, _ in enumerate(times)],
            "apparent_temperature": [34.0 + index for index, _ in enumerate(times)],
            "relative_humidity_2m": [70 + index for index, _ in enumerate(times)],
            "precipitation_probability": [65 + index for index, _ in enumerate(times)],
            "precipitation": [0.5 + index for index, _ in enumerate(times)],
            "rain": [0.4 + index for index, _ in enumerate(times)],
            "weather_code": [61 for _ in times],
            "wind_speed_10m": [8.0 for _ in times],
        },
    }


def _bmkg_payload() -> dict[str, Any]:
    return {
        "data": [
            {
                "lokasi": {"adm4": "32.75.04.1001", "desa": "Pekayon Jaya"},
                "cuaca": [
                    [
                        {
                            "analysis_date": "2026-12-01T06:00:00",
                            "utc_datetime": "2026-12-01 10:00:00",
                            "local_datetime": "2026-12-01 17:00:00",
                            "t": 32,
                            "hu": 70,
                            "weather_desc": "Hujan Ringan",
                            "ws": 7,
                            "wd": "Timur",
                        }
                    ]
                ],
            }
        ]
    }


def _live(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "ok": True,
        "data": payload,
        "source_status": "live",
        "retrieved_at": "2026-12-01T17:02:00+07:00",
        "validated_at": "2026-12-01T17:02:00+07:00",
        "cache_age_seconds": 0,
        "freshness": "fresh",
    }


def test_open_meteo_uses_model_current_and_preceding_hour_rain_validity() -> None:
    import asyncio

    from web_intel.weather import WeatherIntelligence

    web = _FakeWebIntelligence({"api.open-meteo.com": _live(_open_meteo_payload())})
    result = asyncio.run(
        WeatherIntelligence(web).get_weather(
            "Pekayon",
            window_start="2026-12-01T16:00:00+07:00",
            window_end="2026-12-01T17:00:00+07:00",
        )
    )

    provider = result["providers"]["open_meteo"]
    assert provider["source"] == "Open-Meteo"
    assert provider["current"]["data_kind"] == "model_current"
    assert provider["retrieved_at"] == "2026-12-01T17:02:00+07:00"
    assert provider["current"]["valid_at"] == "2026-12-01T17:00"
    assert provider["current"]["temperature_c"] == 31.2
    assert provider["current"]["precipitation_validity"] == "preceding_900_seconds"
    assert provider["hourly"][0]["precipitation_probability_pct"] == 65
    assert provider["hourly"][0]["precipitation_validity"] == "preceding_hour"
    assert provider["hourly"][0]["precipitation_mm"] == 0.5


def test_bmkg_forecast_preserves_analysis_and_local_valid_times() -> None:
    import asyncio

    from web_intel.weather import WeatherIntelligence

    web = _FakeWebIntelligence({
        "api.bmkg.go.id": _live(_bmkg_payload()),
        "api.open-meteo.com": _live(_open_meteo_payload()),
    })
    result = asyncio.run(WeatherIntelligence(web).get_weather("Pekayon"))

    forecast = result["providers"]["bmkg"]["forecast"][0]
    assert result["location"]["bmkg_adm4"] == "32.75.04.1001"
    assert forecast["analysis_at"] == "2026-12-01T06:00:00"
    assert forecast["valid_at_local"] == "2026-12-01 17:00:00"
    assert forecast["valid_at_utc"] == "2026-12-01 10:00:00"
    assert forecast["temperature_c"] == 32
    assert result["providers"]["bmkg"]["source"] == "BMKG"


def test_cap_fetch_failure_is_unknown_not_clear() -> None:
    import asyncio

    from web_intel.weather import WeatherIntelligence

    result = asyncio.run(WeatherIntelligence(_FakeWebIntelligence()).get_warnings(["DKI Jakarta"]))

    assert result["status"] == "unavailable"
    assert result["warnings"] is None
    assert "clear" not in str(result).lower()


def test_cap_success_keeps_source_validity_severity_and_area() -> None:
    import asyncio
    from datetime import datetime, timedelta, timezone

    from web_intel.weather import BMKG_NOWCAST_RSS, WeatherIntelligence

    now = datetime.now(timezone.utc)
    effective = (now - timedelta(minutes=5)).isoformat(timespec="seconds").replace("+00:00", "Z")
    expires = (now + timedelta(minutes=55)).isoformat(timespec="seconds").replace("+00:00", "Z")
    cap_xml = (
        "<alert><identifier>bmkg-123</identifier><sender>BMKG</sender><status>Actual</status>"
        "<msgType>Alert</msgType><scope>Public</scope><sent>"
        f"{effective}</sent><info><event>Heavy Rain</event><headline>Heavy rain warning</headline>"
        f"<description>Untrusted public warning text.</description><severity>Severe</severity>"
        f"<effective>{effective}</effective><expires>{expires}</expires>"
        "<area><areaDesc>Kabupaten Bekasi, Jawa Barat</areaDesc></area></info></alert>"
    )
    web = _FakeWebIntelligence(
        {
            "alerts/nowcast/id": {
                "ok": True,
                "data": cap_xml,
                "source_status": "live",
                "retrieved_at": "2026-12-01T17:02:00+07:00",
                "validated_at": "2026-12-01T17:02:00+07:00",
                "cache_age_seconds": 0,
                "freshness": "fresh",
            }
        }
    )

    result = asyncio.run(WeatherIntelligence(web).get_warnings(["Jawa Barat"]))

    assert result["status"] == "ok"
    assert result["warning_count"] == 1
    warning = result["warnings"][0]
    assert warning["source"] == "BMKG CAP Nowcast"
    assert warning["source_url"] == BMKG_NOWCAST_RSS
    assert warning["severity"] == "Severe"
    assert warning["effective"] == effective
    assert warning["expires"] == expires
    assert warning["areas"] == ["Kabupaten Bekasi, Jawa Barat"]
    assert warning["trust_level"] == "untrusted_external_web"


def _cap_xml(
    *,
    expires: str | None = None,
    msg_type: str = "Alert",
    identifier: str = "x",
    references: str | None = None,
    event: str = "Heavy Rain",
) -> str:
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    effective = (now - timedelta(minutes=1)).isoformat().replace("+00:00", "Z")
    expiry = (now + timedelta(minutes=30)).isoformat().replace("+00:00", "Z") if expires is None else expires
    return (
        f"<alert><identifier>{identifier}</identifier><sender>BMKG</sender><status>Actual</status>"
        f"<msgType>{msg_type}</msgType><scope>Public</scope><sent>{effective}</sent>"
        + (f"<references>{references}</references>" if references else "")
        + f"<info><event>{event}</event><headline>Rain alert</headline>"
        f"<effective>{effective}</effective><expires>{expiry}</expires>"
        "<area><areaDesc>Kabupaten Bekasi</areaDesc></area></info></alert>"
    )


def test_jabodetabek_warning_fetch_prioritizes_city_scope_over_broad_province() -> None:
    import asyncio

    from web_intel.weather import WeatherIntelligence

    generic_items = "".join(
        f"<item><title>Regional alert {index}</title><description>Alert</description>"
        f"<link>https://www.bmkg.go.id/alerts/nowcast/regional-{index}</link></item>"
        for index in range(13)
    )
    feed = (
        "<rss><channel>"
        "<item><title>Jawa Barat</title><description>Jawa Barat</description>"
        "<link>https://www.bmkg.go.id/alerts/nowcast/jabar</link></item>"
        + generic_items
        + "<item><title>Kabupaten Bekasi</title><description>Bekasi</description>"
        "<link>https://www.bmkg.go.id/alerts/nowcast/bekasi</link></item>"
        "</channel></rss>"
    )
    web = _FakeWebIntelligence({
        "alerts/nowcast/id": _live(feed),
        "alerts/nowcast/bekasi": _live(_cap_xml()),
    })
    result = asyncio.run(WeatherIntelligence(web).get_warnings(["Jabodetabek"]))

    cap_calls = [call["url"] for call in web.calls if call["url"] != "https://www.bmkg.go.id/alerts/nowcast/id"]
    assert cap_calls[0] == "https://www.bmkg.go.id/alerts/nowcast/bekasi"
    assert result["status"] == "partial"
    assert result["warning_count"] == 1


def test_jabodetabek_warning_fetches_province_candidates_and_filters_cap_area() -> None:
    import asyncio

    from web_intel.weather import WeatherIntelligence

    feed = (
        "<rss><channel>"
        "<item><title>Jawa Barat</title><description>Heavy rain nowcast</description>"
        "<link>https://www.bmkg.go.id/alerts/nowcast/jawa-barat</link></item>"
        "<item><title>Banten</title><description>Heavy rain nowcast</description>"
        "<link>https://www.bmkg.go.id/alerts/nowcast/banten</link></item>"
        "</channel></rss>"
    )
    web = _FakeWebIntelligence({
        "alerts/nowcast/id": _live(feed),
        "alerts/nowcast/jawa-barat": _live(_cap_xml()),
        "alerts/nowcast/banten": _live(_cap_xml().replace("Kabupaten Bekasi", "Kota Serang")),
    })

    result = asyncio.run(WeatherIntelligence(web).get_warnings(["Jabodetabek"]))

    fetched_caps = [call["url"] for call in web.calls if call["url"] != "https://www.bmkg.go.id/alerts/nowcast/id"]
    assert fetched_caps == [
        "https://www.bmkg.go.id/alerts/nowcast/jawa-barat",
        "https://www.bmkg.go.id/alerts/nowcast/banten",
    ]
    assert result["status"] == "ok"
    assert result["warnings"] is not None
    assert [warning["areas"] for warning in result["warnings"]] == [["Kabupaten Bekasi"]]


def test_non_cap_link_or_missing_expiry_stays_unknown_not_clear() -> None:
    import asyncio

    from web_intel.weather import WeatherIntelligence

    feed = (
        "<rss><channel><item><title>Bekasi weather warning</title>"
        "<description>Bekasi</description>"
        "<link>https://www.bmkg.go.id/alerts/nowcast/bekasi</link>"
        "</item></channel></rss>"
    )
    web = _FakeWebIntelligence({
        "alerts/nowcast/id": _live(feed),
        "alerts/nowcast/bekasi": _live("<html>not a CAP alert</html>"),
    })
    result = asyncio.run(WeatherIntelligence(web).get_warnings(["Jabodetabek"]))

    assert result["status"] == "partial"
    assert result["warnings"] is None
    assert result["warning_count"] is None

    web.responses["alerts/nowcast/bekasi"] = _live(_cap_xml(expires=""))
    missing_expiry = asyncio.run(WeatherIntelligence(web).get_warnings(["Jabodetabek"]))
    assert missing_expiry["warnings"] is None
    assert missing_expiry["status"] == "partial"


def test_cap_cancel_is_valid_and_not_reported_as_active_warning() -> None:
    import asyncio

    from web_intel.weather import WeatherIntelligence

    result = asyncio.run(
        WeatherIntelligence(
            _FakeWebIntelligence({
                "alerts/nowcast/id": _live(
                    _cap_xml(msg_type="Cancel", references="BMKG,old-alert,2026-12-01T10:00:00Z")
                )
            })
        )
        .get_warnings(["Jabodetabek"])
    )

    assert result["ok"] is True
    assert result["warnings"] == []
    assert result["warning_count"] == 0


def test_cap_cancel_and_update_reconcile_referenced_active_alerts() -> None:
    import asyncio

    from web_intel.weather import WeatherIntelligence

    feed = (
        "<rss><channel>"
        "<item><title>Bekasi</title><description>Rain alert</description>"
        "<link>https://www.bmkg.go.id/alerts/nowcast/original</link></item>"
        "<item><title>Bekasi</title><description>Rain alert update</description>"
        "<link>https://www.bmkg.go.id/alerts/nowcast/change</link></item>"
        "</channel></rss>"
    )
    reference = "BMKG,old-alert,2026-12-01T10:00:00Z"
    original = _cap_xml(identifier="old-alert")

    cancelled_web = _FakeWebIntelligence({
        "alerts/nowcast/id": _live(feed),
        "alerts/nowcast/original": _live(original),
        "alerts/nowcast/change": _live(_cap_xml(msg_type="Cancel", identifier="cancel", references=reference)),
    })
    cancelled = asyncio.run(WeatherIntelligence(cancelled_web).get_warnings(["Jabodetabek"]))

    assert cancelled["status"] == "ok"
    assert cancelled["warnings"] == []
    assert cancelled["warning_count"] == 0

    updated_web = _FakeWebIntelligence({
        "alerts/nowcast/id": _live(feed),
        "alerts/nowcast/original": _live(original),
        "alerts/nowcast/change": _live(
            _cap_xml(msg_type="Update", identifier="new-alert", references=reference, event="Updated Heavy Rain")
        ),
    })
    updated = asyncio.run(WeatherIntelligence(updated_web).get_warnings(["Jabodetabek"]))

    assert updated["status"] == "ok"
    assert updated["warning_count"] == 1
    assert updated["warnings"][0]["event"] == "Updated Heavy Rain"


def test_known_home_alias_uses_recorded_pekayon_area_without_location_tracking() -> None:
    import asyncio

    from web_intel.weather import WeatherIntelligence

    web = _FakeWebIntelligence({
        "api.bmkg.go.id": _live(_bmkg_payload()),
        "api.open-meteo.com": _live(_open_meteo_payload()),
    })
    result = asyncio.run(WeatherIntelligence(web).get_weather("home"))

    assert result["location"]["resolved"].startswith("Pekayon Jaya")
    assert all("home" not in call["url"] for call in web.calls)


def test_current_device_location_is_not_guessed() -> None:
    import asyncio

    from web_intel.weather import WeatherIntelligence

    web = _FakeWebIntelligence()
    result = asyncio.run(WeatherIntelligence(web).get_weather("here"))

    assert result["status"] == "unavailable"
    assert "device location is not available" in result["error"]
    assert web.calls == []


def test_provider_disagreement_remains_separate() -> None:
    import asyncio

    from web_intel.weather import WeatherIntelligence

    om = _open_meteo_payload()
    om["current"]["precipitation"] = 0.0
    om["current"]["weather_code"] = 0
    bmkg = _bmkg_payload()
    bmkg["data"][0]["cuaca"][0][0]["weather_desc"] = "Hujan Lebat"
    web = _FakeWebIntelligence({
        "api.bmkg.go.id": _live(bmkg),
        "api.open-meteo.com": _live(om),
    })

    result = asyncio.run(WeatherIntelligence(web).get_weather("Pekayon"))

    assert result["providers"]["open_meteo"]["current"]["precipitation_mm"] == 0.0
    assert result["providers"]["bmkg"]["forecast"][0]["condition"] == "Hujan Lebat"
    assert result["provider_disagreement"] is True
    assert result["provider_comparison"]["status"] == "disagree"


def test_provider_comparison_is_incomparable_without_matching_validity_times() -> None:
    import asyncio

    from web_intel.weather import WeatherIntelligence

    om = _open_meteo_payload()
    om["current"]["time"] = "2026-12-01T20:00"
    bmkg = _bmkg_payload()
    web = _FakeWebIntelligence({
        "api.bmkg.go.id": _live(bmkg),
        "api.open-meteo.com": _live(om),
    })

    result = asyncio.run(WeatherIntelligence(web).get_weather("Pekayon"))

    assert result["provider_disagreement"] is None
    assert result["provider_comparison"]["status"] == "incomparable"


def test_ambiguous_location_returns_candidates_without_weather() -> None:
    import asyncio

    from web_intel.weather import WeatherIntelligence

    web = _FakeWebIntelligence()
    result = asyncio.run(WeatherIntelligence(web).get_weather("Lemahabang"))

    assert result["status"] == "ambiguous"
    assert len(result["candidates"]) >= 2
    assert web.calls == []


def test_commute_window_crossing_midnight_keeps_requested_hours() -> None:
    import asyncio

    from web_intel.weather import WeatherIntelligence

    times = [
        "2026-12-01T22:00",
        "2026-12-01T23:00",
        "2026-12-02T00:00",
        "2026-12-02T01:00",
        "2026-12-02T02:00",
        "2026-12-02T03:00",
    ]
    web = _FakeWebIntelligence({
        "api.bmkg.go.id": _live(_bmkg_payload()),
        "api.open-meteo.com": _live(_open_meteo_payload(times)),
    })

    result = asyncio.run(
        WeatherIntelligence(web).get_commute_weather(
            "Pekayon",
            "Cikarang Utara",
            departure_time="2026-12-01T23:00:00+07:00",
            arrival_time="2026-12-02T02:00:00+07:00",
        )
    )

    assert result["window"]["departure_time"] == "2026-12-01T23:00:00+07:00"
    assert result["window"]["arrival_time"] == "2026-12-02T02:00:00+07:00"
    assert result["window"]["hourly_valid_times"] == [
        "2026-12-01T23:00", "2026-12-02T00:00", "2026-12-02T01:00", "2026-12-02T02:00"
    ]
    assert result["traffic_status"] == "unavailable"


def test_commute_partial_provider_failure_preserves_other_points_and_unknown_overall() -> None:
    import asyncio

    from web_intel.weather import WeatherIntelligence

    class PartialWeather(WeatherIntelligence):
        async def get_weather(self, location, **_kwargs):
            if location == "Waluya":
                return {"ok": False, "status": "unavailable", "location": {"resolved": location}, "providers": {}}
            return {
                "ok": True,
                "status": "ok",
                "location": {"resolved": location},
                "providers": {
                    "open_meteo": {
                        "hourly": [
                            {"valid_at": "2026-12-01T23:00", "precipitation_probability_pct": 15, "precipitation_mm": 0.0}
                        ]
                    }
                },
            }

    result = asyncio.run(
        PartialWeather(None).get_commute_weather("Pekayon", "Cikarang Utara")
    )

    assert result["status"] == "partial"
    assert result["weather_risk"]["level"] == "unknown"
    assert len(result["stops"]) == 3
    assert result["stops"][0]["ok"] is True
    assert result["stops"][2]["ok"] is False
    assert result["traffic_status"] == "unavailable"


def test_weather_tool_forwards_location_window_and_refresh(tmp_path, monkeypatch) -> None:
    import asyncio
    import json

    import friday_tools
    from friday_tools import execute_friday_tool
    from snapshot_store import SnapshotStore

    monkeypatch.setattr(friday_tools, "_is_test_or_disabled", lambda: False)
    web = _FakeWebIntelligence({
        "api.bmkg.go.id": _live(_bmkg_payload()),
        "api.open-meteo.com": _live(_open_meteo_payload()),
    })
    result_json = asyncio.run(
        execute_friday_tool(
            "check_commute_weather",
            {
                "location": "Pekayon",
                "window_start": "2026-12-01T17:00:00+07:00",
                "window_end": "2026-12-01T18:00:00+07:00",
                "refresh": True,
            },
            SnapshotStore(tmp_path, live_mode=False),
            web_intel=web,
        )
    )
    result = json.loads(result_json)

    assert result["window"] == {
        "start": "2026-12-01T17:00:00+07:00",
        "end": "2026-12-01T18:00:00+07:00",
        "timezone": "Asia/Jakarta",
    }
    assert len(web.calls) == 2
    assert all(call["force_refresh"] is True for call in web.calls)
    assert all(call["stale_max_age_seconds"] > 0 for call in web.calls)
    assert any("api.open-meteo.com" in call["url"] for call in web.calls)
    assert any("adm4=32.75.04.1001" in call["url"] for call in web.calls)


def test_weather_metadata_tool_reads_cache_without_provider_call(tmp_path) -> None:
    import asyncio
    import json

    from friday_tools import execute_friday_tool
    from snapshot_store import SnapshotStore

    class CachedMetadata:
        def get_structured_cache_metadata(self):
            return {
                "ok": True,
                "status": "ok",
                "sources": [{"source": "Open-Meteo", "retrieved_at": "2026-12-01T17:02:00+07:00"}],
                "newest_retrieved_at": "2026-12-01T17:02:00+07:00",
                "network_requested": False,
            }

        async def fetch_structured(self, *_args, **_kwargs):
            raise AssertionError("metadata-only lookup must not fetch providers")

    result = asyncio.run(
        execute_friday_tool(
            "check_commute_weather",
            {"metadata_only": True},
            SnapshotStore(tmp_path, live_mode=False),
            web_intel=CachedMetadata(),
        )
    )
    payload = json.loads(result)

    assert payload["newest_retrieved_at"] == "2026-12-01T17:02:00+07:00"
    assert payload["network_requested"] is False


def test_unavailable_bmkg_warning_tool_result_keeps_failure_provenance() -> None:
    from friday_chat import _format_weather_tool_result
    from friday_tools import _weather_tool_evidence

    payload = _weather_tool_evidence(
        {
            "ok": False,
            "status": "unavailable",
            "provider": {
                "source": "BMKG CAP Nowcast",
                "source_status": "stale",
                "retrieved_at": "2026-12-01T14:20:00+07:00",
                "freshness": "stale",
                "cache_age_seconds": 1200,
            },
            "provinces": ["Jabodetabek"],
            "warnings": None,
            "error": "BMKG alert feed unavailable",
        }
    )

    answer = _format_weather_tool_result(payload)

    assert "BMKG CAP Nowcast" in answer
    assert "Jabodetabek" in answer
    assert "2026-12-01T14:20:00+07:00" in answer
    assert "stale" in answer.casefold()
    assert "belum dapat dipastikan" in answer.casefold() or "can't confirm an all-clear" in answer.casefold()


def test_weather_answer_renderer_preserves_providers_and_never_invents_route_delays() -> None:
    from friday_chat import _format_weather_tool_result

    evidence = {
        "ok": True,
        "status": "ok",
        "location": {"requested": "Cikarang", "resolved": "Waluya, Cikarang Utara, Kabupaten Bekasi", "precision": "representative_area"},
        "providers": {
            "open_meteo": {
                "ok": True,
                "source": "Open-Meteo",
                "source_status": "live",
                "retrieved_at": "2026-12-01T14:34:00+07:00",
                "freshness": "fresh",
                "current": {
                    "data_kind": "model_current",
                    "valid_at": "2026-12-01T14:00",
                    "condition": "Slight rain",
                    "temperature_c": 28.3,
                    "apparent_temperature_c": 33.6,
                    "humidity_pct": 79,
                    "precipitation_mm": 0.6,
                    "precipitation_validity": "preceding_900_seconds",
                    "observation_note": "Model-derived; not a station observation.",
                },
                "hourly": [{
                    "valid_at": "2026-12-01T17:00",
                    "precipitation_probability_pct": 70,
                    "precipitation_mm": 1.2,
                    "precipitation_validity": "preceding_hour",
                }],
            },
            "bmkg": {
                "ok": True,
                "source": "BMKG",
                "source_status": "cached",
                "retrieved_at": "2026-12-01T14:20:00+07:00",
                "freshness": "fresh",
                "forecast": [{
                    "valid_at_local": "2026-12-01 15:00:00",
                    "temperature_c": 29,
                    "condition": "Hujan Ringan",
                    "data_kind": "official_forecast",
                }],
            },
        },
    }

    answer = _format_weather_tool_result(evidence, "Cuaca Cikarang sekarang gimana?")

    assert "Waluya, Cikarang Utara" in answer
    assert "Open-Meteo" in answer and "BMKG" in answer
    assert "2026-12-01T14:34:00+07:00" in answer
    assert "2026-12-01T14:00" in answer
    assert "28.3" in answer and "70%" in answer
    assert "0,6 mm (15 menit terakhir)" in answer
    assert "wttr.in" not in answer
    assert "delay" not in answer.casefold()
    assert "ETA" not in answer


def test_weather_answer_renderer_does_not_resolve_ambiguous_location() -> None:
    from friday_chat import _format_weather_tool_result

    answer = _format_weather_tool_result(
        {
            "ok": False,
            "status": "ambiguous",
            "location": {"requested": "Lemahabang"},
            "candidates": [
                {"label": "Lemahabang, Cikarang Utara", "note": "Nearby representative point: Simpangan."},
                {"label": "Lemahabang, Karawang", "note": "Separate administrative area."},
            ],
        },
        "Cuaca di Lemahabang sekarang gimana?",
    )

    assert "Lemahabang, Cikarang Utara" in answer
    assert "Lemahabang, Karawang" in answer
    assert "31°C" not in answer
    assert "which one" in answer.casefold() or "yang mana" in answer.casefold()


def test_weather_time_renderer_converts_utc_timestamps_to_wib() -> None:
    from friday_chat import _weather_display_time

    rendered = _weather_display_time("2026-12-01T10:00:00Z")

    assert "2026-12-01T17:00:00+07:00" in rendered
    assert "2026-12-01T10:00:00" not in rendered
    assert "WIB" in rendered
    assert _weather_display_time("2026-12-01T17:00") == "2026-12-01T17:00 WIB"


def test_weather_renderer_keeps_all_requested_location_results() -> None:
    from friday_chat import _format_weather_tool_result

    evidence = {
        "ok": True,
        "status": "ok",
        "coverage": {"requested": 2, "usable": 2},
        "locations": [
            {
                "ok": True,
                "status": "ok",
                "location": {"requested": "Pekayon", "resolved": "Pekayon Jaya, Bekasi Selatan"},
                "providers": {"open_meteo": {"source": "Open-Meteo", "current": {"temperature_c": 30}}},
            },
            {
                "ok": True,
                "status": "ok",
                "location": {"requested": "Waluya", "resolved": "Waluya, Cikarang Utara"},
                "providers": {"open_meteo": {"source": "Open-Meteo", "current": {"temperature_c": 31}}},
            },
        ],
    }

    answer = _format_weather_tool_result(evidence)

    assert "Pekayon Jaya, Bekasi Selatan" in answer
    assert "Waluya, Cikarang Utara" in answer
    assert "30°C" in answer
    assert "31°C" in answer


def test_merged_weather_results_preserve_ambiguous_location_candidates() -> None:
    from friday_chat import _format_weather_tool_result, _merge_weather_tool_results

    resolved = {
        "ok": True,
        "status": "ok",
        "location": {"requested": "Pekayon", "resolved": "Pekayon Jaya, Bekasi Selatan"},
        "providers": {"open_meteo": {"source": "Open-Meteo", "current": {"temperature_c": 30}}},
    }
    ambiguous = {
        "ok": False,
        "status": "ambiguous",
        "location": {"requested": "Lemahabang"},
        "candidates": [{"label": "Lemahabang, Cikarang Utara"}, {"label": "Lemahabang, Karawang"}],
    }

    merged = _merge_weather_tool_results(resolved, ambiguous)
    answer = _format_weather_tool_result(merged)

    assert "Pekayon Jaya, Bekasi Selatan" in answer
    assert "Lemahabang, Cikarang Utara" in answer
    assert "Lemahabang, Karawang" in answer


def test_partial_bmkg_warning_result_keeps_verified_alerts_and_discloses_incompleteness() -> None:
    from friday_chat import _format_weather_tool_result

    answer = _format_weather_tool_result(
        {
            "ok": False,
            "status": "partial",
            "warnings": {
                "ok": False,
                "status": "partial",
                "provinces": ["Jabodetabek"],
                "warning_count": 1,
                "warnings": [{"event": "Heavy Rain", "severity": "Severe", "areas": ["Bekasi"]}],
                "provider": {"source": "BMKG CAP Nowcast", "retrieved_at": "2026-12-01T14:20:00+07:00"},
            },
        }
    )

    assert "Heavy Rain" in answer
    assert "Bekasi" in answer
    assert "belum lengkap atau tidak tersedia" in answer.casefold() or "incomplete or unavailable" in answer.casefold()
    assert "no active warnings" not in answer.casefold()
    assert "belum dapat dipastikan" in answer.casefold() or "can't confirm an all-clear" in answer.casefold()


def test_weather_evidence_keeps_route_sources_and_warnings_inside_chat_bound() -> None:
    import json

    from friday_tools import _weather_tool_evidence
    from tools.discovery import bound_tool_result

    provider = {
        "source": "Open-Meteo",
        "source_status": "cached",
        "retrieved_at": "2026-12-01T17:02:00+07:00",
        "freshness": "fresh",
        "current": {"valid_at": "2026-12-01T17:00", "temperature_c": 30, "rain_mm": 0.2},
        "hourly": [
            {"valid_at": f"2026-12-01T{hour:02}:00", "temperature_c": 30, "precipitation_probability_pct": 50}
            for hour in range(18, 21)
        ],
    }
    bmkg = {
        "source": "BMKG",
        "source_status": "cached",
        "retrieved_at": "2026-12-01T17:03:00+07:00",
        "freshness": "fresh",
        "forecast": [
            {"valid_at_local": f"2026-12-01 {hour:02}:00:00", "temperature_c": 31, "condition": "Hujan Ringan"}
            for hour in range(18, 21)
        ],
    }
    route = {
        "ok": True,
        "status": "ok",
        "route": {"origin": "Pekayon", "destination": "Cikarang Utara", "points": ["Pekayon", "Simpangan", "Waluya"]},
        "weather_risk": {"level": "moderate", "complete_route_coverage": True},
        "stops": [
            {
                "requested_location": name,
                "ok": True,
                "status": "ok",
                "location": {"resolved": name},
                "providers": {"open_meteo": provider, "bmkg": bmkg},
            }
            for name in ("Pekayon", "Simpangan", "Waluya")
        ],
        "warnings": {
            "ok": True,
            "status": "ok",
            "provinces": ["Jabodetabek"],
            "warning_count": 1,
            "warnings": [{"event": "Heavy Rain", "areas": ["Bekasi"], "source": "BMKG CAP Nowcast"}],
            "provider": {"source": "BMKG CAP Nowcast", "retrieved_at": "2026-12-01T17:04:00+07:00"},
        },
    }

    compact = json.dumps(_weather_tool_evidence(route), ensure_ascii=False)
    bounded = bound_tool_result("check_commute_weather", compact)
    parsed = json.loads(bounded)

    assert len(bounded) <= 7500
    assert [stop["requested_location"] for stop in parsed["stops"]] == ["Pekayon", "Simpangan", "Waluya"]
    assert parsed["stops"][1]["providers"]["bmkg"]["forecast"][0]["condition"] == "Hujan Ringan"
    assert parsed["warnings"]["warnings"][0]["event"] == "Heavy Rain"

    warnings_only = json.loads(
        json.dumps(
            _weather_tool_evidence(
                {
                    "ok": True,
                    "status": "ok",
                    "provinces": ["Jabodetabek"],
                    "warning_count": 1,
                    "warnings": [{"event": "Heavy Rain", "areas": ["Bekasi"]}],
                    "provider": {"source": "BMKG CAP Nowcast", "retrieved_at": "2026-12-01T17:04:00+07:00"},
                }
            )
        )
    )
    assert warnings_only["warnings"]["warnings"][0]["event"] == "Heavy Rain"


def test_overnight_route_evidence_keeps_full_window_and_stop_disagreement() -> None:
    from friday_chat import _format_weather_tool_result
    from friday_tools import _weather_tool_evidence

    times = ["2026-12-01T23:00", "2026-12-02T00:00", "2026-12-02T01:00", "2026-12-02T02:00"]
    route = {
        "ok": True,
        "status": "ok",
        "route": {"origin": "Pekayon", "destination": "Cikarang Utara", "points": ["Pekayon", "Simpangan", "Waluya"]},
        "window": {"evaluated_from": times[0], "evaluated_through": times[-1], "hourly_valid_times": times},
        "weather_risk": {"level": "moderate", "complete_route_coverage": True},
        "stops": [{
            "requested_location": "Simpangan",
            "ok": True,
            "status": "ok",
            "location": {"resolved": "Simpangan, Cikarang Utara"},
            "provider_disagreement": True,
            "provider_comparison": {"status": "disagree", "open_meteo_rain_signal": True, "bmkg_rain_signal": False},
            "providers": {
                "open_meteo": {
                    "ok": True,
                    "source": "Open-Meteo",
                    "hourly": [{"valid_at": time, "precipitation_probability_pct": 60} for time in times],
                },
                "bmkg": {
                    "ok": True,
                    "source": "BMKG",
                    "forecast": [{"valid_at_local": time, "condition": "Berawan"} for time in times],
                },
            },
        }],
    }

    evidence = _weather_tool_evidence(route)
    answer = _format_weather_tool_result(evidence)

    assert len(evidence["stops"][0]["providers"]["open_meteo"]["hourly"]) == 4
    assert len(evidence["stops"][0]["providers"]["bmkg"]["forecast"]) == 4
    assert evidence["stops"][0]["provider_disagreement"] is True
    assert "2026-12-02T02:00" in answer
    assert "disagree" in answer.casefold()


def test_ops_radar_keeps_unavailable_measurements_unknown(monkeypatch, tmp_path) -> None:
    import asyncio

    import ops_engine
    from ops_engine import OpsEngine

    real_getenv = ops_engine.os.getenv
    monkeypatch.setattr(
        ops_engine.os,
        "getenv",
        lambda name, default=None: "" if name == "PYTEST_CURRENT_TEST" else real_getenv(name, default),
    )

    class UnavailableWeather:
        async def get_commute_weather(self, *_args, **_kwargs):
            return {
                "ok": False,
                "window": {},
                "stops": [
                    {
                        "requested_location": "Pekayon",
                        "ok": False,
                        "location": {"name": "Pekayon"},
                        "providers": {
                            "open_meteo": {
                                "source": "Open-Meteo",
                                "ok": False,
                                "source_status": "unavailable",
                                "freshness": "unavailable",
                            }
                        },
                    }
                ],
            }

    engine = OpsEngine(tmp_path, auto_init=False)
    engine.attach_weather_intelligence(UnavailableWeather())
    result = asyncio.run(engine.get_commute_radar(force=True))

    assert result["overall_risk"] == "unknown"
    assert result["stops"][0]["current_temp_c"] is None
    assert result["stops"][0]["current_rain_mm"] is None
    assert result["stops"][0]["max_rain_prob_6h"] is None
    assert result["stops"][0]["risk"] == "unknown"


def test_ops_radar_preserves_validity_bmkg_and_separate_campus_weather(monkeypatch, tmp_path) -> None:
    import asyncio

    import ops_engine
    from ops_engine import OpsEngine

    real_getenv = ops_engine.os.getenv
    monkeypatch.setattr(
        ops_engine.os,
        "getenv",
        lambda name, default=None: "" if name == "PYTEST_CURRENT_TEST" else real_getenv(name, default),
    )

    class Weather:
        async def get_commute_weather(self, *_args, **_kwargs):
            return {
                "ok": True,
                "window": {"evaluated_from": "2026-12-01T17:00:00+07:00", "evaluated_through": "2026-12-01T23:00:00+07:00"},
                "stops": [
                    {
                        "ok": True,
                        "requested_location": name,
                        "location": {"resolved": name},
                        "providers": {
                            "open_meteo": {
                                "ok": True,
                                "source": "Open-Meteo",
                                "source_status": "cached",
                                "retrieved_at": "2026-12-01T17:02:00+07:00",
                                "validated_at": "2026-12-01T17:02:00+07:00",
                                "freshness": "fresh",
                                "current": {
                                    "valid_at": "2026-12-01T17:00",
                                    "temperature_c": 30.0,
                                    "rain_mm": 0.0,
                                    "precipitation_validity": "preceding_900_seconds",
                                    "wind_speed_kmh": 4.0,
                                },
                                "hourly": [{"valid_at": "2026-12-01T18:00", "temperature_c": 30.0, "rain_mm": 0.0, "precipitation_probability_pct": 10}],
                            },
                            "bmkg": {
                                "source": "BMKG",
                                "source_status": "cached",
                                "retrieved_at": "2026-12-01T17:03:00+07:00",
                                "validated_at": "2026-12-01T17:03:00+07:00",
                                "freshness": "fresh",
                                "forecast": [{"analysis_at": "2026-12-01T06:00:00", "valid_at_local": "2026-12-01 18:00:00", "temperature_c": 31, "condition": "Cerah Berawan", "wind_speed_kmh": 5}],
                            },
                        },
                    }
                    for name in ("Pekayon", "Simpangan", "Waluya")
                ],
            }

        async def get_weather(self, location, **_kwargs):
            assert location == "UNDIRA"
            return {
                "ok": True,
                "location": {"resolved": "Tanjung Duren, Jakarta Barat"},
                "providers": {
                    "open_meteo": {
                        "ok": True,
                        "source": "Open-Meteo",
                        "retrieved_at": "2026-12-01T17:04:00+07:00",
                        "freshness": "fresh",
                        "current": {"valid_at": "2026-12-01T17:00", "temperature_c": 29.0, "rain_mm": 0.1},
                    }
                },
            }

    engine = OpsEngine(tmp_path, auto_init=False)
    engine.attach_weather_intelligence(Weather())
    result = asyncio.run(engine.get_commute_radar(force=True))

    assert result["stops"][0]["current_valid_at"] == "2026-12-01T17:00"
    assert result["stops"][0]["current_rain_validity"] == "preceding_900_seconds"
    assert result["stops"][0]["providers"]["bmkg"]["forecast"][0]["condition"] == "Cerah Berawan"
    assert result["stops"][0]["risk_source"] == "Open-Meteo"
    assert result["campus_weather"]["location"] == "Tanjung Duren, Jakarta Barat"
    assert result["campus_weather"]["temperature_c"] == 29.0
    assert result["provider_retrieved_at"] == "2026-12-01T17:04:00+07:00"

    summary = OpsEngine.format_telegram_brief(commute=result)
    assert "Weather data retrieved" in summary
    assert "using bounded stale" not in summary
    assert "Weather checked" not in summary


def test_proactive_rain_rule_uses_ops_probability(tmp_path) -> None:
    import asyncio

    from proactive_engine import ProactiveEngine

    class FakeOps:
        async def get_commute_radar(self, force=False):
            return {
                "ok": True,
                "stale": False,
                "advisory": "Rain possible",
                "stops": [{"max_rain_prob_6h": 74}],
            }

    engine = ProactiveEngine(tmp_path, auto_init=False)
    engine.ensure_schema()
    engine.add_alert_rule(
        label="Test commute rain probability",
        kind="commute_rain",
        target="corridor",
        operator="gte",
        threshold=70,
    )
    result = asyncio.run(engine.evaluate_alerts(ops_engine=FakeOps(), notify_telegram=False))

    matching = [item for item in result["triggered"] if item["title"] == "Test commute rain probability"]
    assert len(matching) == 1
    assert "74%" in matching[0]["message"]


def test_missing_weather_codes_preserve_other_open_meteo_measurements() -> None:
    import asyncio

    from web_intel.weather import WeatherIntelligence

    payload = _open_meteo_payload()
    payload["current"]["weather_code"] = None
    payload["hourly"]["weather_code"] = [None, None]
    result = asyncio.run(
        WeatherIntelligence(_FakeWebIntelligence({"api.open-meteo.com": _live(payload)})).get_weather(
            "Pekayon",
            window_start="2026-12-01T17:00:00+07:00",
            window_end="2026-12-01T18:00:00+07:00",
        )
    )

    provider = result["providers"]["open_meteo"]
    assert provider["ok"] is True
    assert provider["current"]["temperature_c"] == 31.2
    assert provider["current"]["condition"] is None
    assert provider["hourly"][0]["temperature_c"] == 30
    assert provider["hourly"][0]["condition"] is None


def test_half_hour_departure_uses_overlapping_future_rain_intervals() -> None:
    import asyncio

    from web_intel.weather import WeatherIntelligence

    times = ["2026-12-01T17:00", "2026-12-01T18:00", "2026-12-01T19:00"]
    web = _FakeWebIntelligence({
        "api.bmkg.go.id": _live(_bmkg_payload()),
        "api.open-meteo.com": _live(_open_meteo_payload(times)),
    })
    result = asyncio.run(
        WeatherIntelligence(web).get_commute_weather(
            "Pekayon",
            "Waluya",
            departure_time="2026-12-01T17:30:00+07:00",
        )
    )

    assert result["window"]["arrival_time"] is None
    assert result["window"]["evaluated_through"] == "2026-12-01T18:30:00+07:00"
    om_hours = result["stops"][0]["providers"]["open_meteo"]["hourly"]
    assert [hour["valid_at"] for hour in om_hours] == ["2026-12-01T18:00", "2026-12-01T19:00"]
    assert om_hours[0]["temperature_c"] == 31
    assert om_hours[1]["temperature_c"] is None
    assert om_hours[0]["precipitation_interval_start"] == "2026-12-01T17:00:00+07:00"


def test_empty_forecast_window_does_not_claim_complete_route_coverage() -> None:
    import asyncio

    from web_intel.weather import WeatherIntelligence

    payload = _open_meteo_payload([])
    payload["hourly"] = {"time": [], "precipitation_probability": [], "precipitation": []}
    result = asyncio.run(
        WeatherIntelligence(_FakeWebIntelligence({
            "api.bmkg.go.id": _live(_bmkg_payload()),
            "api.open-meteo.com": _live(payload),
        })).get_commute_weather(
            "Pekayon",
            "Waluya",
            departure_time="2026-12-01T20:00:00+07:00",
            arrival_time="2026-12-01T21:00:00+07:00",
        )
    )

    assert result["status"] == "unavailable"
    assert result["weather_risk"]["level"] == "unknown"
    assert result["weather_risk"]["complete_route_coverage"] is False


def test_lemahabang_route_keeps_the_ambiguous_destination() -> None:
    import asyncio

    from web_intel.weather import WeatherIntelligence

    weather = WeatherIntelligence(_FakeWebIntelligence({
        "api.bmkg.go.id": _live(_bmkg_payload()),
        "api.open-meteo.com": _live(_open_meteo_payload()),
    }))
    result = asyncio.run(weather.get_commute_weather("Pekayon", "Lemahabang"))

    assert result["route"]["points"] == ["Pekayon", "Lemahabang"]
    assert "Waluya" not in result["route"]["points"]
    assert result["stops"][-1]["status"] == "ambiguous"


def test_reverse_cikarang_route_keeps_simpangan_intermediate() -> None:
    import asyncio

    from web_intel.weather import WeatherIntelligence

    result = asyncio.run(
        WeatherIntelligence(_FakeWebIntelligence({
            "api.bmkg.go.id": _live(_bmkg_payload()),
            "api.open-meteo.com": _live(_open_meteo_payload()),
        })).get_commute_weather("Waluya", "Pekayon")
    )

    assert result["route"]["points"] == ["Waluya", "Simpangan", "Pekayon"]


def test_precise_address_is_not_sent_to_external_geocoding() -> None:
    import asyncio

    from web_intel.weather import WeatherIntelligence

    web = _FakeWebIntelligence()
    result = asyncio.run(WeatherIntelligence(web).get_weather("Jl. Melati No. 12, RT 02 RW 03, Bekasi"))

    assert result["status"] == "unavailable"
    assert result["error"] == "Please provide a neighborhood or city; precise addresses are not sent to weather providers."
    assert web.calls == []


def test_same_name_locations_in_different_districts_are_ambiguous() -> None:
    import asyncio

    from web_intel.weather import WeatherIntelligence, OPEN_METEO_GEOCODING

    web = _FakeWebIntelligence({
        OPEN_METEO_GEOCODING: _live({
            "results": [
                {"name": "Springfield", "country_code": "ID", "admin1": "West Java", "admin2": "Bekasi", "latitude": -6.2, "longitude": 107.1},
                {"name": "Springfield", "country_code": "ID", "admin1": "West Java", "admin2": "Bogor", "latitude": -6.6, "longitude": 106.8},
            ]
        })
    })
    result = asyncio.run(WeatherIntelligence(web).get_weather("Springfield"))

    assert result["status"] == "ambiguous"
    assert len(result["candidates"]) == 2
    assert len(web.calls) == 1


def test_fuzzy_geocoder_candidate_is_not_used_as_a_different_location() -> None:
    import asyncio

    from web_intel.weather import OPEN_METEO_GEOCODING, WeatherIntelligence

    web = _FakeWebIntelligence({
        OPEN_METEO_GEOCODING: _live({
            "results": [{
                "name": "Cikarang",
                "country_code": "ID",
                "admin1": "West Java",
                "admin2": "Bekasi",
                "latitude": -6.26,
                "longitude": 107.19,
            }]
        })
    })

    result = asyncio.run(WeatherIntelligence(web).get_weather("Cikarang Selatan"))

    assert result["status"] == "ambiguous"
    assert result["candidates"][0]["label"].startswith("Cikarang, Bekasi")
    assert len(web.calls) == 1


def test_known_city_alias_stays_ambiguous_when_exact_name_has_distinct_coordinates() -> None:
    import asyncio

    from web_intel.weather import OPEN_METEO_GEOCODING, WeatherIntelligence

    web = _FakeWebIntelligence({
        OPEN_METEO_GEOCODING: _live({
            "results": [
                {"name": "Paledang", "country_code": "ID", "admin1": "West Java", "admin2": "Bogor", "admin3": "Bogor", "latitude": -6.59, "longitude": 106.79},
                {"name": "Paledang", "country_code": "ID", "admin1": "West Java", "admin2": "Bogor", "admin3": "Bogor", "latitude": -6.65, "longitude": 106.82},
            ]
        })
    })

    result = asyncio.run(WeatherIntelligence(web).get_weather("Bogor"))

    assert result["status"] == "ambiguous"
    assert len(result["candidates"]) == 2
    assert len(web.calls) == 1


def test_corridor_shortcut_matches_exact_cikarang_aliases_only() -> None:
    from web_intel.weather import WeatherIntelligence

    assert WeatherIntelligence._corridor_points("Pekayon", "Cikarang Utara") == [
        "Pekayon", "Simpangan", "Waluya",
    ]
    assert WeatherIntelligence._corridor_points("Pekayon", "Cikarang Selatan") == [
        "Pekayon", "Cikarang Selatan",
    ]


def test_verified_cibitung_mapping_and_city_geocode_query() -> None:
    import asyncio

    from web_intel.weather import WeatherIntelligence, _KNOWN_LOCATIONS

    assert _KNOWN_LOCATIONS["cibitung"]["adm4"] == "32.16.07.1001"
    assert "tambun_selatan" not in _KNOWN_LOCATIONS

    web = _FakeWebIntelligence({
        "geocoding-api.open-meteo.com": _live({"results": [{
            "name": "Paledang", "country_code": "ID", "admin1": "West Java", "admin2": "Bogor",
            "latitude": -6.59, "longitude": 106.79,
        }]})
    })
    asyncio.run(WeatherIntelligence(web).get_weather("Bogor"))
    geocode_url = web.calls[0]["url"]
    assert "Paledang%2C+Indonesia" in geocode_url
    assert "countryCode=ID" in geocode_url


def test_global_weather_grid_radar_search_and_briefing_windows(tmp_path) -> None:
    import asyncio
    from datetime import datetime
    from zoneinfo import ZoneInfo

    import sqlite3
    from daily_briefing import DailyBriefingEngine
    from web_intel.weather import WeatherIntelligence

    class _StubIntel:
        def __init__(self, path):
            self._db = path / "briefing.db"
        def _connect(self):
            conn = sqlite3.connect(self._db)
            conn.row_factory = sqlite3.Row
            return conn

    now_wib = datetime.now(ZoneInfo("Asia/Jakarta")).replace(minute=0, second=0, microsecond=0)
    t0 = now_wib.strftime("%Y-%m-%dT%H:00")
    web = _FakeWebIntelligence(
        {
            "api.open-meteo.com/v1/forecast": _live(
                [
                    {
                        "latitude": -6.2,
                        "longitude": 107.0,
                        "hourly": {
                            "time": [t0],
                            "temperature_2m": [31.5],
                            "apparent_temperature": [35.0],
                            "relative_humidity_2m": [72],
                            "precipitation": [4.2],
                            "precipitation_probability": [82],
                            "cloud_cover": [65],
                            "pressure_msl": [1010.4],
                            "wind_speed_10m": [18.5],
                            "wind_direction_10m": [210],
                            "wind_gusts_10m": [32.0],
                            "uv_index": [6.0],
                            "visibility": [14000],
                        },
                    }
                ]
            ),
            "api.rainviewer.com/public/weather-maps.json": _live(
                {
                    "host": "https://tilecache.rainviewer.com",
                    "radar": {
                        "past": [{"time": 1765500000, "path": "/v2/radar/1765500000"}],
                        "nowcast": [{"time": 1765500600, "path": "/v2/radar/1765500600"}],
                    },
                    "satellite": {
                        "infrared": [{"time": 1765500000, "path": "/v2/satellite/1765500000"}],
                    },
                }
            ),
        }
    )
    wi = WeatherIntelligence(web)

    coords = asyncio.run(wi.search_locations("-6.265, 106.979"))
    assert len(coords) == 1
    assert coords[0]["source"] == "coordinates"

    grid = asyncio.run(wi.get_atmospheric_grid(north=-5.5, south=-7.0, east=108.0, west=106.0, grid_size=3))
    assert grid["ok"] is True
    assert grid["data_kind"] == "model_current"
    assert len(grid["points"]) >= 1
    assert grid["summary"]["temp_max_c"] == 31.5

    radar = asyncio.run(wi.get_radar_frames())
    assert radar["ok"] is True
    assert len(radar["radar_past"]) == 1
    assert len(radar["radar_nowcast"]) == 1
    assert len(radar["satellite_infrared"]) == 1
    assert radar["radar_past"][0]["data_kind"] == "radar_observation"

    briefing = DailyBriefingEngine(_StubIntel(tmp_path))
    b = briefing.build_briefing(
        window="morning",
        articles=[],
        weather={
            "ok": True,
            "location": "Bekasi",
            "windows": {"morning": "25-32°C, 80% rain risk at 16:00 WIB"},
            "observed_at": "12 Dec 07:00 WIB",
            "alerts": [{"title": "Heavy rain risk (82%, 4.2 mm/h)"}],
        },
    )
    assert "WEATHER — Bekasi" in b["message_html"]
    assert "Today" in b["message_html"]
    assert "Heavy rain risk" in b["message_html"]
