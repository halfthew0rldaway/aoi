"""Tests for AOI / FRIDAY Daily Intelligence Briefing, Clustering, Deduplication & Telegram Curation."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from daily_briefing import DailyBriefingEngine
from friday_api import create_app
from intel_engine import IntelEngine
from ops_engine import OpsEngine

WIB = timezone(timedelta(hours=7))


def test_news_clustering_ranking_and_cross_briefing_dedup(tmp_path: Path) -> None:
    ie = IntelEngine(tmp_path, auto_init=True)
    dbe = DailyBriefingEngine(ie)

    articles = [
        {
            "title": "OpenAI releases GPT-5.4 reasoning model with faster coding",
            "summary": "New model improves coding benchmarks and reduces latency.",
            "category": "tech_ai",
            "url": "https://techcrunch.com/gpt54",
            "source": "TechCrunch",
            "credibility": 0.85,
            "recency_score": 0.92,
        },
        {
            "title": "GPT-5.4 reasoning model released by OpenAI for coding workflows",
            "summary": "Developers report faster coding and tool use.",
            "category": "tech_ai",
            "url": "https://theverge.com/gpt54",
            "source": "The Verge",
            "credibility": 0.82,
            "recency_score": 0.90,
        },
        {
            "title": "Critical Linux kernel zero-day CVE-2026-9911 patched",
            "summary": "Immediate patch recommended for Ubuntu servers.",
            "category": "cybersec",
            "url": "https://ubuntu.com/security/cve",
            "source": "Ubuntu Security",
            "credibility": 0.95,
            "recency_score": 0.95,
            "is_breaking": True,
        },
        {
            "title": "Unverified rumor blog clickbait",
            "summary": "Random spam",
            "category": "general",
            "url": "https://spam.example/1",
            "credibility": 0.2,
            "recency_score": 0.5,
        },
    ]

    ranked = dbe.cluster_and_rank_articles(articles)
    # 2 GPT-5.4 articles must merge into 1 canonical story; spam discarded -> 2 stories total
    assert len(ranked) == 2
    gpt_story = next(s for s in ranked if "GPT-5.4" in s["headline"])
    assert gpt_story["source_count"] == 2

    # Morning delivery takes both stories
    morning_dt = datetime(2026, 12, 12, 7, 5, 0, tzinfo=WIB)
    res_m = asyncio.run(
        dbe.deliver_briefing(
            window="morning",
            articles=articles,
            weather={"ok": True, "location": "Bekasi", "summary": "28°C · Hujan ringan sore", "observed_at": "06:45 WIB"},
            commitments=[{"title": "Submit laporan kuliah"}],
            now_dt=morning_dt,
        )
    )
    assert res_m["ok"] is True
    assert len(res_m["stories"]) == 2
    assert res_m["word_count"] <= 260
    assert "WEATHER — Bekasi" in res_m["message_html"]

    # Midday delivery with same articles must NOT repeat already-delivered stories
    midday_dt = datetime(2026, 12, 12, 12, 5, 0, tzinfo=WIB)
    res_mid = asyncio.run(
        dbe.deliver_briefing(
            window="midday",
            articles=articles,
            now_dt=midday_dt,
        )
    )
    assert res_mid["ok"] is True
    assert len(res_mid["stories"]) == 0


def test_four_briefing_windows_idempotency_weather_honesty_and_breaking_gate(tmp_path: Path) -> None:
    ie = IntelEngine(tmp_path, auto_init=True)
    ops = OpsEngine(tmp_path, auto_init=True)
    dbe = DailyBriefingEngine(ie)

    # Weather marked stale or failed must NOT be fabricated in output
    b_stale = dbe.build_briefing(
        window="night",
        articles=[],
        weather={"ok": True, "stale": True, "summary": "Should not appear"},
        now_dt=datetime(2026, 12, 12, 23, 5, 0, tzinfo=WIB),
    )
    assert "Should not appear" not in b_stale["message_html"]

    # Window scheduling progression
    assert dbe.due_window_for_time(datetime(2026, 12, 12, 7, 5, 0, tzinfo=WIB)) == "morning"
    asyncio.run(dbe.deliver_briefing(window="morning", ops_engine=None, now_dt=datetime(2026, 12, 12, 7, 5, 0, tzinfo=WIB)))
    # Re-delivering same (date, morning) is idempotent
    dup_res = asyncio.run(dbe.deliver_briefing(window="morning", ops_engine=None, now_dt=datetime(2026, 12, 12, 7, 10, 0, tzinfo=WIB)))
    assert dup_res.get("skipped") is True

    assert dbe.due_window_for_time(datetime(2026, 12, 12, 12, 15, 0, tzinfo=WIB)) == "midday"
    assert dbe.due_window_for_time(datetime(2026, 12, 12, 18, 15, 0, tzinfo=WIB)) == "evening"
    assert dbe.due_window_for_time(datetime(2026, 12, 12, 23, 10, 0, tzinfo=WIB)) == "night"

    # Breaking news exception gate
    crit = dbe.evaluate_breaking_alert({
        "title": "Severe flood warning for Jabodetabek",
        "category": "indonesia",
        "credibility": 0.92,
        "recency_score": 0.98,
        "is_breaking": True,
    })
    assert crit["deliver"] is True
    low = dbe.evaluate_breaking_alert({
        "title": "Minor framework release notes",
        "category": "engineering",
        "credibility": 0.65,
        "recency_score": 0.60,
    })
    assert low["deliver"] is False


def test_briefing_api_endpoints(tmp_path: Path) -> None:
    app = create_app(workspace_dir=tmp_path, live_mode=False, api_token="test-token")
    client = TestClient(app)
    headers = {"Authorization": "Bearer test-token"}

    prev = client.get("/api/intel/briefings/preview?window=morning", headers=headers)
    assert prev.status_code == 200 and prev.json()["window"] == "morning"

    prefs = client.post(
        "/api/intel/briefings/preferences",
        headers=headers,
        json={"preferred_location": "Jakarta, Indonesia"},
    )
    assert prefs.status_code == 200
    assert prefs.json()["preferences"]["preferred_location"] == "Jakarta, Indonesia"

    deliv = client.post(
        "/api/intel/briefings/deliver",
        headers=headers,
        json={"window": "midday", "dry_run": True},
    )
    assert deliv.status_code == 200 and deliv.json()["dry_run"] is True

    hist = client.get("/api/intel/briefings/history", headers=headers)
    assert hist.status_code == 200 and hist.json()["ok"] is True
