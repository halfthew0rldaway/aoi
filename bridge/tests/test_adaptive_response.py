"""Regression tests for Adaptive Editorial Response classifier & real-data builders."""

from __future__ import annotations

import json
import re

from adaptive_response import (
    RICH_BLOCK_TYPES,
    build_news_editorial_block,
    build_system_health_block,
    classify_response_intent,
    compose_adaptive_tool_block,
)
from ui_block_cache import ALLOWLISTED_BLOCK_TYPES, extract_aoi_blocks


def test_allowlist_registers_all_adaptive_editorial_types() -> None:
    assert RICH_BLOCK_TYPES.issubset(ALLOWLISTED_BLOCK_TYPES)


def test_classifier_keeps_simple_questions_plain_prose() -> None:
    for msg in ("halo", "hi", "ok makasih", "apa itu HTTP?", "what is DNS?"):
        res = classify_response_intent(msg)
        assert res["should_render_rich"] is False
        assert res["preferred_block"] == "plain_prose"
        assert res["complexity"] == "simple"


def test_classifier_routes_all_ten_rich_categories() -> None:
    cases = [
        ("cek cuaca gw pulang", "weather", "editorial_weather"),
        ("berita AI terbaru hari ini", "news", "news_editorial"),
        ("bandingin RTX 4070 vs RX 7800 XT benchmark", "tech_comparison", "tech_comparison"),
        ("cek status vps dan kondisi sistem", "system_health", "system_health_brief"),
        ("update progress proyek dan milestone sprint ini", "project_progress", "project_brief"),
        ("buatkan flashcards dan quiz tentang algoritma dijkstra", "academic", "academic_lesson"),
        ("ringkas pengeluaran dan budget bulan ini", "finance", "finance_brief"),
        ("buat itinerary 3 hari di Bandung", "travel", "travel_itinerary"),
        ("debug error 502 di caddy reverse proxy", "troubleshooting", "diagnostic_report"),
        ("morning brief hari ini", "daily_briefing", "daily_briefing"),
    ]
    for prompt, expected_cat, expected_block in cases:
        out = classify_response_intent(prompt)
        assert out["category"] == expected_cat, f"Prompt {prompt!r} got {out}"
        assert out["preferred_block"] == expected_block
        assert out["should_render_rich"] is True


def test_single_device_complaint_routes_to_diagnostics_not_tech_comparison() -> None:
    out = classify_response_intent("kenapa laptop gw lemot banget")
    assert out["category"] == "troubleshooting"
    assert out["preferred_block"] == "diagnostic_report"


def test_system_health_builder_uses_only_real_probe_fields() -> None:
    probe = {
        "timestamp": "2026-12-21T17:35:00+07:00",
        "laptop_fedora": {"ip": "100.88.133.115", "online": True, "cpu_pct": 22.5, "mem_pct": 54.0},
        "vps_openclaw_gateway": {"name": "vps-batam", "ip": "100.103.133.90", "online": True, "tcp_18789_rtt_ms": 14.2},
        "vps_monitor_beszel": {"name": "monitor-vps", "ip": "100.76.190.18", "online": False, "beszel_hub_healthy": False},
        "phone_infinix": {"name": "Infinix HOT 60 Pro", "ip": "100.104.42.103", "online": True},
    }
    blk = build_system_health_block(probe, "cek status vps dan semua device")
    assert blk is not None
    assert blk["type"] == "system_health_brief"
    assert blk["overallStatus"] == "degraded"
    assert len(blk["nodes"]) == 4
    assert any(i["title"].startswith("monitor-vps") for i in blk["incidents"])
    assert blk["lastChecked"] == "2026-12-21T17:35:00+07:00"

    # Empty probe returns None (never fabricates fake metrics!)
    assert build_system_health_block({}, "cek status vps") is None


def test_news_editorial_builder_dedupes_and_sanitizes_urls() -> None:
    items = [
        {
            "title": "Chip Baru Rilis",
            "summary": "Performa naik signifikan.",
            "sources": [{"name": "TechPowerUp", "url": "https://techpowerup.com/example"}],
            "published_at": "2026-12-21",
        },
        {
            "title": "chip baru rilis",
            "summary": "Duplikat.",
            "url": "javascript:alert(1)",
        },
        {
            "title": "Update Firmware Display",
            "summary": "Perbaikan HDR.",
            "source": "TFTCentral",
            "url": "javascript:evil()",
        },
    ]
    blk = build_news_editorial_block(items, user_message="berita tech terbaru")
    assert blk is not None
    assert blk["type"] == "news_editorial"
    assert blk["heroStory"]["url"] == "https://techpowerup.com/example"
    assert len(blk["stories"]) == 1
    assert blk["stories"][0]["url"] is None  # unsafe URL stripped!
    assert build_news_editorial_block([], user_message="berita") is None


def test_compose_adaptive_tool_block_emits_extractable_aoi_block() -> None:
    fence = compose_adaptive_tool_block(
        user_message="cek status server dan device health",
        tools_invoked=["check_all_devices_health"],
        tool_payloads={
            "check_all_devices_health": {
                "timestamp": "2026-12-21T17:35:00+07:00",
                "vps_openclaw_gateway": {"name": "vps", "online": True, "tcp_18789_rtt_ms": 11},
            }
        },
    )
    assert fence is not None
    extracted = extract_aoi_blocks(fence)
    assert len(extracted) == 1
    assert extracted[0]["type"] == "system_health_brief"
    assert json.loads(re.search(r"```aoi-block\s*\n(.*?)\n```", fence, re.S).group(1))["overallStatus"] == "healthy"
