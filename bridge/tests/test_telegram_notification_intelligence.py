"""Comprehensive Scenarios A-L acceptance tests for Friday Telegram Notification Intelligence & Command Center."""

from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

from notification_intelligence import NotificationIntelligenceEngine
from telegram_experience import TelegramExperienceEngine

WIB = timezone(timedelta(hours=7))


def _make_engine(tmp_path: Path) -> NotificationIntelligenceEngine:
    db_path = tmp_path / "ops_state.db"

    def _connect() -> sqlite3.Connection:
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        return conn

    return NotificationIntelligenceEngine(connect_fn=_connect, lock=threading.RLock())


def _wib_ms(year: int, month: int, day: int, hour: int, minute: int = 0) -> int:
    return int(datetime(year, month, day, hour, minute, tzinfo=WIB).timestamp() * 1000)


def test_scenario_a_intel_feed_aggregation_no_individual_spam(tmp_path: Path) -> None:
    eng = _make_engine(tmp_path)
    sent_calls: list[str] = []
    now = _wib_ms(2026, 12, 17, 10, 0)

    def fake_send(text: str, markup: dict[str, Any] | None) -> dict[str, Any]:
        sent_calls.append(text)
        return {"ok": True, "delivered": True, "message_id": len(sent_calls)}

    for idx, title in enumerate([
        "DeepSeek releases new sparse attention weights for local inference",
        "Anthropic publishes tool-use evaluation benchmark update",
        "OpenAI ships structured output latency improvements",
    ]):
        res = eng.ingest_event(
            {
                "title": title,
                "summary": f"AI research update #{idx + 1} with practical developer impact.",
                "category": "ai_tech",
                "source": "intel_feed",
                "severity": "medium",
            },
            send_fn=fake_send,
            now_ms=now + idx * 1000,
        )
        assert res["sent_immediately"] is False
        assert res["status"] == "queued"

    # Zero individual messages sent!
    assert len(sent_calls) == 0

    # Deliver 12-hour digest -> single coherent message containing TECHNOLOGY & AI section
    dig = eng.deliver_digest(window_key="2026-12-17:evening", send_fn=fake_send, now_ms=_wib_ms(2026, 12, 17, 18, 30))
    assert dig["delivered"] is True
    assert dig["event_count"] == 3
    assert len(sent_calls) == 1
    assert "02 — TECHNOLOGY &amp; AI" in sent_calls[0]


def test_scenario_b_cross_source_duplicate_merged(tmp_path: Path) -> None:
    eng = _make_engine(tmp_path)
    now = _wib_ms(2026, 12, 17, 11, 0)

    r1 = eng.ingest_event(
        {
            "title": "NVIDIA RTX 5060 GDDR7 memory specification confirmed by leaks",
            "summary": "128-bit GDDR7 memory bus confirmed across board partners.",
            "category": "ai_tech",
            "source": "TomsHardware",
            "source_url": "https://tomshardware.example/rtx5060",
        },
        now_ms=now,
    )
    r2 = eng.ingest_event(
        {
            "title": "NVIDIA RTX 5060 GDDR7 memory specification confirmed",
            "summary": "Board partners corroborate 128-bit GDDR7 memory bus details.",
            "category": "ai_tech",
            "source": "VideoCardz",
            "source_url": "https://videocardz.example/rtx5060",
        },
        now_ms=now + 60_000,
    )
    assert r1["deduplicated"] is False
    assert r2["deduplicated"] is True
    assert r2["merged_into"] == r1["event_id"]

    preview = eng.compose_digest(now_ms=now + 120_000)
    assert preview["event_count"] == 1
    assert preview["dedup_count"] == 1
    assert "2 sources" in preview["rendered_text"]


def test_scenario_c_mixed_priority_routing(tmp_path: Path) -> None:
    eng = _make_engine(tmp_path)
    sent_calls: list[str] = []
    now = _wib_ms(2026, 12, 17, 14, 0)

    def fake_send(text: str, markup: dict[str, Any] | None) -> dict[str, Any]:
        sent_calls.append(text)
        return {"ok": True, "delivered": True, "message_id": len(sent_calls)}

    # P0 critical security breach -> immediate
    p0 = eng.ingest_event(
        {
            "title": "Unauthorized SSH intrusion detected on Batam VPS",
            "summary": "Multiple root authentication bypass attempts detected.",
            "category": "cybersecurity",
            "source": "sentinel",
            "severity": "critical",
            "confidence": 0.95,
        },
        send_fn=fake_send,
        now_ms=now,
    )
    # P2 relevant -> queued
    p2 = eng.ingest_event(
        {
            "title": "IDR exchange rate stabilizes after Bank Indonesia policy hold",
            "summary": "BI holds benchmark rate steady.",
            "category": "markets",
            "source": "reuters",
            "severity": "medium",
            "confidence": 0.85,
        },
        send_fn=fake_send,
        now_ms=now + 1000,
    )
    # P4 noise -> suppressed
    p4 = eng.ingest_event(
        {
            "title": "Routine check: cache warmed and heartbeat ok",
            "summary": "Internal heartbeat.",
            "category": "system_alerts",
            "source": "internal",
            "severity": "low",
            "confidence": 0.9,
        },
        send_fn=fake_send,
        now_ms=now + 2000,
    )

    assert p0["priority"] == "P0" and p0["sent_immediately"] is True
    assert p2["priority"] == "P2" and p2["status"] == "queued"
    assert p4["priority"] == "P4" and p4["status"] == "suppressed"
    assert len(sent_calls) == 1


def test_scenario_d_e_f_g_flood_weather_geopolitics_and_dedup_escalation(tmp_path: Path) -> None:
    eng = _make_engine(tmp_path)
    sent_calls: list[str] = []
    now = _wib_ms(2026, 12, 17, 17, 30)  # Active evening commute window

    def fake_send(text: str, markup: dict[str, Any] | None) -> dict[str, Any]:
        sent_calls.append(text)
        return {"ok": True, "delivered": True, "message_id": len(sent_calls)}

    # Scenario D: Official BMKG/BPBD flood warning in Bekasi -> immediate P0
    d1 = eng.ingest_event(
        {
            "title": "Peringatan Dini Banjir Bekasi Selatan & Kalimalang",
            "summary": "BPBD Bekasi melaporkan genangan naik cepat 60cm di jalur Kalimalang.",
            "category": "disaster",
            "source": "BPBD Bekasi",
            "geo_location": "Bekasi",
            "severity": "critical",
            "confidence": 0.92,
            "official_alert": True,
        },
        send_fn=fake_send,
        now_ms=now,
    )
    assert d1["priority"] == "P0"
    assert d1["sent_immediately"] is True

    # Scenario G: Same critical flood reported by another source with same severity -> deduplicated, no repeat spam!
    g_dup = eng.ingest_event(
        {
            "title": "Peringatan Dini Banjir Bekasi Selatan Kalimalang",
            "summary": "BMKG juga mencatat potensi banjir di Bekasi Selatan.",
            "category": "disaster",
            "source": "BMKG",
            "geo_location": "Bekasi",
            "severity": "critical",
            "confidence": 0.9,
            "official_alert": True,
        },
        send_fn=fake_send,
        now_ms=now + 120_000,
    )
    assert g_dup["deduplicated"] is True
    assert g_dup["sent_immediately"] is False
    assert len(sent_calls) == 1

    # Scenario E: Ordinary rain forecast outside emergency -> digest only
    e_weather = eng.ingest_event(
        {
            "title": "Light rain possible in Bandung tomorrow afternoon",
            "summary": "40% chance of scattered showers.",
            "category": "weather",
            "source": "open-meteo",
            "geo_location": "Bandung",
            "severity": "low",
            "confidence": 0.7,
        },
        send_fn=fake_send,
        now_ms=now + 180_000,
    )
    assert e_weather["sent_immediately"] is False
    assert e_weather["status"] == "queued"

    # Scenario F: Routine geopolitical headline without direct personal impact -> digest only
    f_geo = eng.ingest_event(
        {
            "title": "Diplomatic talks stall in Eastern Europe",
            "summary": "Envoys failed to reach consensus during summit.",
            "category": "geopolitics",
            "source": "reuters",
            "severity": "high",
            "confidence": 0.85,
            "direct_personal_impact": False,
        },
        send_fn=fake_send,
        now_ms=now + 240_000,
    )
    assert f_geo["sent_immediately"] is False
    assert f_geo["status"] == "queued"
    assert len(sent_calls) == 1


def test_scenario_h_quiet_hours_defers_digest_but_allows_p0(tmp_path: Path) -> None:
    eng = _make_engine(tmp_path)
    sent_calls: list[str] = []
    quiet_ts = _wib_ms(2026, 12, 18, 2, 15)  # 02:15 WIB (inside 23:00-06:00 quiet hours)

    def fake_send(text: str, markup: dict[str, Any] | None) -> dict[str, Any]:
        sent_calls.append(text)
        return {"ok": True, "delivered": True, "message_id": len(sent_calls)}

    eng.ingest_event({"title": "AI paper update", "summary": "New model.", "category": "ai_tech"}, now_ms=quiet_ts)
    dig = eng.deliver_digest(window_key="2026-12-18:night", send_fn=fake_send, respect_quiet_hours=True, now_ms=quiet_ts)
    assert dig["deferred"] is True
    assert dig["reason"] == "quiet_hours"
    assert len(sent_calls) == 0

    # P0 critical earthquake in Cikarang still delivers during quiet hours
    p0 = eng.ingest_event(
        {
            "title": "Gempa M6.2 terasa kuat di Cikarang & Bekasi",
            "summary": "BMKG mengeluarkan peringatan resmi.",
            "category": "disaster",
            "source": "BMKG",
            "geo_location": "Cikarang",
            "severity": "emergency",
            "confidence": 0.96,
            "official_alert": True,
        },
        send_fn=fake_send,
        now_ms=quiet_ts + 5000,
    )
    assert p0["sent_immediately"] is True
    assert len(sent_calls) == 1


def test_scenario_i_j_k_l_settings_nl_recovery_and_interactive_menu(tmp_path: Path) -> None:
    eng = _make_engine(tmp_path)
    exp = TelegramExperienceEngine(notif_engine=eng, owner_chat_id="999001")

    # Scenario J: Natural-language settings
    nl1 = eng.handle_nl_command("Friday, mulai sekarang news AI cukup masuk digest")
    assert nl1["ok"] is True
    assert eng.get_preferences()["categories"]["ai_tech"] == "digest"

    nl2 = eng.handle_nl_command("Digest malam kirim jam 8")
    assert nl2["ok"] is True
    assert eng.get_preferences()["briefings"]["evening"]["time"] == "20:00"

    nl3 = eng.handle_nl_command("Matikan nudge kebiasaan malam")
    assert nl3["ok"] is True
    assert eng.get_preferences()["categories"]["habit_nudges"] == "silent"

    # Scenario I: Persistence across new engine instance (simulating restart)
    eng_restarted = NotificationIntelligenceEngine(connect_fn=eng._connect, lock=eng._lock)
    assert eng_restarted.get_preferences()["briefings"]["evening"]["time"] == "20:00"
    assert eng_restarted.get_preferences()["categories"]["habit_nudges"] == "silent"

    # Scenario K: Scheduler recovery — idempotent digest window across restart
    eng_restarted.ingest_event(
        {"title": "Recovery test item", "summary": "Queued before restart.", "category": "ai_tech"},
        now_ms=_wib_ms(2026, 12, 17, 19, 0),
    )
    sent: list[str] = []

    def fake_send(text: str, markup: dict[str, Any] | None) -> dict[str, Any]:
        sent.append(text)
        return {"ok": True, "delivered": True, "message_id": len(sent)}

    # Evening digest is set to 20:00 WIB -> at 20:15 WIB it fires once; calling again at 20:20 WIB does not duplicate
    r_run1 = eng_restarted.run_due_digest_if_ready(send_fn=fake_send, now_ms=_wib_ms(2026, 12, 17, 20, 15))
    r_run2 = eng_restarted.run_due_digest_if_ready(send_fn=fake_send, now_ms=_wib_ms(2026, 12, 17, 20, 20))
    assert r_run1["ran"] is True
    assert r_run2["ran"] is False
    assert len(sent) == 1

    # Scenario L: Interactive menu & owner authorization boundary
    unauth = exp.handle_command("/menu", sender_id="123456")
    assert unauth["authorized"] is False

    auth_menu = exp.handle_command("/menu", sender_id="999001")
    assert auth_menu["ok"] is True
    assert "FRIDAY · COMMAND CENTER" in auth_menu["text"]
    assert "inline_keyboard" in auth_menu["reply_markup"]

    cb_unauth = exp.handle_callback("settings:mode:digest_only", sender_id="123456")
    assert cb_unauth["authorized"] is False

    cb_ok = exp.handle_callback("settings:mode:digest_only", sender_id="999001")
    assert cb_ok["ok"] is True
    assert eng_restarted.get_preferences()["mode"] == "digest_only"
