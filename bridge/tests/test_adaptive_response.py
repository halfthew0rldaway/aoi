"""Regression tests for Adaptive Editorial Response classifier & real-data builders."""

from __future__ import annotations

import json
import re

from adaptive_response import (
    RICH_BLOCK_TYPES,
    build_news_editorial_block,
    build_news_editorial_from_turn,
    build_system_health_block,
    classify_response_intent,
    compose_adaptive_tool_block,
    extract_news_items_from_tool,
    format_block_fence,
    repair_truncated_news_editorial_fence,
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


def test_extract_news_items_from_tools_honors_access_level() -> None:
    web = extract_news_items_from_tool(
        "web_search",
        {
            "ok": True,
            "results": [
                {
                    "title": "36 Bandara Indonesia siapkan teknologi AI",
                    "url": "https://www.kompas.com/tekno/ai-bandara",
                    "snippet": "Implementasi AI untuk arus penumpang Nataru.",
                    "published_at": "21 Des 2026",
                }
            ],
        },
    )
    assert len(web) == 1
    assert web[0]["accessLevel"] == "snippet"
    assert web[0]["source"] == "kompas.com"

    intel = extract_news_items_from_tool(
        "query_intel_nodes",
        {
            "nodes": [
                {
                    "title": "AMD perpanjang AM5 sampai 2029",
                    "url": "https://www.amd.com/en/newsroom/am5",
                    "summary": "Platform AM5 didukung hingga 2029.",
                    "source": "AMD Newsroom",
                    "text_status": "stored",
                }
            ]
        },
    )
    assert len(intel) == 1
    assert intel[0]["accessLevel"] == "full_article"

    acq = extract_news_items_from_tool(
        "list_acquired_articles",
        {"articles": [{"title": "Full article", "url": "https://example.org/a", "summary": "Full text."}]},
    )
    assert acq[0]["accessLevel"] == "full_article"


def test_build_news_editorial_from_turn_upgrades_bleu_five_story_prose() -> None:
    user_msg = (
        "Kasih gw rangkuman berita teknologi paling penting hari ini. Pilih 5 berita, "
        "jelaskan kenapa penting, apa dampaknya, dan mana yang masih berkembang. "
        "Sertakan sumber asli dan tanggal publikasinya."
    )
    prose = """Oke Bleu, gw kasih jujur dulu sebelum mulai: pencarian gw hari ini cuma dapet **snippet judul + tanggal**, bukan isi artikel lengkap.

1. 36 Bandara Indonesia siapkan teknologi AI untuk lonjakan penumpang Nataru 2026/2027
Sumber: [Kompas.com](https://www.kompas.com/bandara-ai) — 21 Des 2026, 10:13 WIB
Kenapa penting: Ini AI yang dipakai buat operasi nyata, bukan demo.
Dampak: Jadi preseden deployment AI publik berskala nasional.
Status: Masih berkembang — implementasi baru diuji di musim puncak.

2. Saham chip bergejolak: sell-off 14 Des, lalu rebound 17 Des (Nasdaq +4,1%)
Sumber: [Investopedia — 14 Des 2026](https://www.investopedia.com/chip-selloff) · [Investopedia — 17 Des 2026](https://www.investopedia.com/chip-rebound)
Kenapa penting: Nvidia dan Intel memimpin sell-off lalu rebound.
Dampak: Timing upgrade jadi taruhan, bukan cuma spek.
Status: Masih berkembang, jelas.

3. AMD: dukungan Socket AM5 diperpanjang sampai 2029 + FSR 4.1 ke RX 6000/7000
Sumber: [AMD Newsroom](https://www.amd.com/newsroom/am5) — sekitar 18 Des 2026
Kenapa penting: AM5 sampai 2029 artinya jalur upgrade jangka panjang tetap hidup.
Dampak: Keputusan tahan AM4 atau pindah AM5 makin jelas.
Status: Sudah diumumkan resmi, tapi rollout FSR 4.1 bertahap.

4. TSMC bangun fab US senilai $265 miliar + aturan ekspor AS baru
Sumber: [Semiconductor Watch — 7 Des 2026](https://semiwatch.example/tsmc-fab)
Kenapa penting: Pergeseran kapasitas produksi chip global ke daratan AS.
Dampak: Harga dan ketersediaan GPU 2027-2028 ikut terdampak.
Status: Masih berkembang.

5. Open source inference engine capai 2x throughput di GPU 6GB
Sumber: [GitHub Release](https://github.com/example/engine/releases/tag/v2) — 20 Des 2026
Kenapa penting: Memungkinkan model kecil jalan responsif di hardware terbatas.
Dampak: Biaya lokal turun tanpa upgrade VRAM.
Status: Terkonfirmasi lewat rilis publik.
"""
    retrieved = [
        {
            "title": "36 Bandara Indonesia siapkan teknologi AI",
            "url": "https://www.kompas.com/bandara-ai",
            "source": "Kompas.com",
            "date": "21 Des 2026",
            "summary": "Pengelola bandara menyiapkan AI menjelang Nataru.",
            "accessLevel": "snippet",
        }
    ]
    blk = build_news_editorial_from_turn(prose, retrieved_items=retrieved, user_message=user_msg)
    assert blk is not None
    assert blk["type"] == "news_editorial"
    assert 1 + len(blk["stories"]) == 5
    assert "snippet judul" in blk["accessNote"].lower()
    assert blk["heroStory"]["source"] == "Kompas.com"
    assert blk["heroStory"]["url"] == "https://www.kompas.com/bandara-ai"
    assert blk["heroStory"]["impact"] == "Jadi preseden deployment AI publik berskala nasional."
    assert blk["heroStory"]["evidenceKind"] == "analysis"
    assert blk["heroStory"]["accessLevel"] == "snippet"
    assert blk["stories"][0]["extraSources"][0]["url"] == "https://www.investopedia.com/chip-rebound"
    assert blk["stories"][3]["evidenceKind"] == "confirmed"
    assert len(blk["sources"]) >= 6
    assert extract_aoi_blocks(format_block_fence(blk))[0]["type"] == "news_editorial"

    # Existing valid news_editorial fence is left untouched (no double-wrapping)
    already = prose + "\n\n" + format_block_fence(blk)
    assert build_news_editorial_from_turn(already, retrieved_items=retrieved, user_message=user_msg) is None


def test_news_editorial_supports_ten_stories_without_truncating() -> None:
    items = [
        {
            "title": f"Headline Teknologi Nomor {i}",
            "summary": f"Ringkasan faktual item {i}.",
            "source": f"Media{i}",
            "url": f"https://media{i}.example/story-{i}",
            "date": "2026-12-21",
            "accessLevel": "snippet",
        }
        for i in range(1, 11)
    ]
    blk = build_news_editorial_block(items, title="10 Berita Teknologi", user_message="pilih 10 berita teknologi hari ini")
    assert blk is not None
    assert len(blk["stories"]) == 9
    assert blk["stories"][-1]["title"] == "Headline Teknologi Nomor 10"
    assert len(blk["sources"]) == 10


def test_build_news_editorial_from_turn_ignores_unattributed_lists() -> None:
    unattributed = "1. Langkah pertama buka pengaturan\n2. Klik tombol simpan"
    assert build_news_editorial_from_turn(unattributed, retrieved_items=[], user_message="berita hari ini") is None


def test_casual_chat_never_triggers_news_editorial_directive() -> None:
    assert classify_response_intent("halo apa kabar")["category"] == "general"
    assert classify_response_intent("halo apa kabar")["should_render_rich"] is False
    assert classify_response_intent("apa itu HTTP?")["preferred_block"] == "plain_prose"


def test_repair_truncated_news_editorial_fence_salvages_voyager_cut_mid_sources() -> None:
    truncated = '''Gw udah nyisir beberapa kanal berita buat hari ini.

```aoi-block
{
  "type": "news_editorial",
  "version": 1,
  "language": "id",
  "editionLabel": "NEWS / TECHNOLOGY EDITION",
  "headline": "OpenAI Buka Program Voyager",
  "summary": "Ringkasan berita teknologi.",
  "topics": ["AI", "Chips"],
  "accessNote": "Semua item berasal dari snippet pencarian.",
  "heroStory": {
    "title": "OpenAI Luncurkan Program Voyager",
    "source": "CNBC",
    "date": "21 Desember 2026",
    "url": "https://www.cnbc.com/2026/12/21/openai-launches-voyager.html",
    "whyItMatters": "Akses terbatas ke model terkuat.",
    "impact": "Tier kurasi jadi norma.",
    "statusText": "Baru diumumkan hari ini.",
    "evidenceKind": "confirmed",
    "accessLevel": "snippet"
  },
  "stories": [
    {
      "title": "Anthropic Batasi Model Opus",
      "source": "TechCrunch",
      "date": "21 Desember 2026",
      "url": "https://techcrunch.com/2026/12/21/anthropic-opus",
      "whyItMatters": "Membatasi riset pretraining.",
      "impact": "Dampak pada ekosistem AI terbuka.",
      "statusText": "Masih berkembang",
      "evidenceKind": "analysis",
      "accessLevel": "snippet"
    }
  ],
  "timeline": [
    {"when": "21 Des 2026", "title": "Voyager diumumkan", "detail": "Akses awal dibuka."}
  ],
  "sources": [
    {
      "label": "Bloomberg",
      "url": "https://news.google.com/rss/articles/CBMitgFBVV95cUxPc1g1SGxNcUlzOX'''

    repaired = repair_truncated_news_editorial_fence(truncated, user_message="berita teknologi hari ini")
    assert repaired != truncated
    assert repaired.rstrip().endswith("```")
    blocks = extract_aoi_blocks(repaired)
    assert len(blocks) == 1
    blk = blocks[0]
    assert blk["type"] == "news_editorial"
    assert blk["heroStory"]["title"] == "OpenAI Luncurkan Program Voyager"
    assert len(blk["stories"]) == 1
    assert len(blk["timeline"]) == 1
    assert len(blk["sources"]) == 2
    assert repaired.startswith("Gw udah nyisir beberapa kanal berita")
