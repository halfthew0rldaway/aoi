"""Regression & Accuracy Test Suite for Friday Temporal Conversation Awareness.

Validates:
1. Exact Sempro regression (Dec 14 message retrieved Dec 16 -> 2 days ago, no fabricated event date).
2. Relative dates resolved against message time (not retrieval time), including midnight/year boundaries.
3. Indonesian, English, and mixed expressions ("kemarin lusa", "three days ago", "bulan kemarin", "next Friday", "tadi pagi", "earlier today").
4. Canonical message persistence in OpsEngine: UTC created_at, timezone, sequence, edit preservation, voice recorded_at_ms, and unknown historical timestamps.
5. Memory formatting ([Message sent] / [Event time] / [Information]) and cancelled plans.
6. Personal OS task creation anchored to historical message timestamp + Daily Briefing overdue classification + dedup.
"""

from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from ops_engine import OpsEngine
from personal_os import PersonalOSEngine
from temporal_context import (
    analyze_message_temporality,
    format_memory_temporal_block,
    format_message_timeline,
    resolve_relative_date,
)
from unified_pos import UnifiedPersonalOS

WIB = timezone(timedelta(hours=7))


def test_sempro_exact_regression() -> None:
    """Dec 14 'Gw baru lulus sempro' retrieved Dec 16 MUST NOT look like today and MUST NOT invent an exact event date."""
    msg_dec14 = "2026-12-14T18:20:00+07:00"
    proc_dec16 = datetime(2026, 12, 16, 23, 15, tzinfo=WIB)

    env = analyze_message_temporality(
        "Gw baru lulus sempro.",
        message_timestamp=msg_dec14,
        processing_timestamp=proc_dec16,
        timezone_name="Asia/Jakarta",
    )
    assert env["message_time_local"] == "2026-12-14 18:20 WIB"
    assert env["days_since_message"] == 2
    assert env["relative_to_processing"] == "dua hari lalu"
    # Critical: exact event date was NOT stated -> must remain None!
    assert env["event_time_start"] is None
    assert env["event_status"] == "reported_only_unknown_event_date"
    assert "2026-12-14" in env["event_time_label"]
    assert "NOT stated" in env["event_time_label"]

    timeline = format_message_timeline(
        [{"id": "m1", "role": "user", "content": "Gw baru lulus sempro.", "created_at": msg_dec14}],
        now=proc_dec16,
    )
    assert "2026-12-14 18:20 WIB (dua hari lalu)" in timeline
    assert "Event time: unknown (reported on 2026-12-14" in timeline
    assert "Processing time: 2026-12-16 23:15 WIB" in timeline

    mem_block = format_memory_temporal_block(
        [{"summary": "User baru lulus sempro", "source_timestamp": msg_dec14}],
        now=proc_dec16,
    )
    assert "[Message sent: 2026-12-14 18:20 WIB (dua hari lalu)]" in mem_block
    assert "[Event time: unknown (reported on 2026-12-14" in mem_block


def test_relative_dates_historical_midnight_year_and_timezones() -> None:
    # 1. Message from Dec 14 saying "besok" retrieved on Dec 16 -> Dec 15 (elapsed_plan!)
    env_besok = analyze_message_temporality(
        "Besok gw ada meeting sama dosen",
        message_timestamp="2026-12-14T10:00:00+07:00",
        processing_timestamp=datetime(2026, 12, 16, 10, 0, tzinfo=WIB),
    )
    assert env_besok["event_time_start"] == "2026-12-15"
    assert env_besok["event_status"] == "elapsed_plan"

    # 2. "three days ago" bug fix (-3) vs "kemarin lusa" (-2)
    r3 = resolve_relative_date("I finished it three days ago", "2026-12-16T10:00:00+07:00")
    r2 = resolve_relative_date("Kemarin lusa gw ketemu dosen", "2026-12-16T10:00:00+07:00")
    assert r3 is not None and r3["date"] == "2026-12-13"
    assert r2 is not None and r2["date"] == "2026-12-14"

    # 3. Indonesian & English expressions: bulan kemarin, next Friday, tadi pagi, earlier today
    r_bm = resolve_relative_date("Bulan kemarin tagihan naik", "2026-12-16T10:00:00+07:00")
    assert r_bm is not None and r_bm["date"] == "2026-11-01" and r_bm["date_end"] == "2026-11-30"
    r_nf = resolve_relative_date("Let's meet next Friday", "2026-12-14T10:00:00+07:00")
    assert r_nf is not None and r_nf["date"] == "2026-12-18"
    r_tp = resolve_relative_date("Tadi pagi hujan deras", "2026-12-14T10:00:00+07:00")
    assert r_tp is not None and r_tp["date"] == "2026-12-14"
    r_et = resolve_relative_date("Earlier today I deployed the fix", "2026-12-14T15:00:00+07:00")
    assert r_et is not None and r_et["date"] == "2026-12-14"

    # 4. Midnight & year boundary transitions
    r_ny = resolve_relative_date("Besok tahun baru", "2026-12-31T23:55:00+07:00")
    assert r_ny is not None and r_ny["date"] == "2027-01-01"
    r_prev_y = resolve_relative_date("Kemarin malam tahun baru", "2027-01-01T00:05:00+07:00")
    assert r_prev_y is not None and r_prev_y["date"] == "2026-12-31"

    # 5. Different timezones (2026-12-14T20:00:00Z is Dec 15 03:00 WIB, but Dec 14 15:00 EST)
    r_wib = resolve_relative_date("Hari ini", "2026-12-14T20:00:00Z", timezone_name="Asia/Jakarta")
    r_nyc = resolve_relative_date("Today", "2026-12-14T20:00:00Z", timezone_name="America/New_York")
    assert r_wib is not None and r_wib["date"] == "2026-12-15"
    assert r_nyc is not None and r_nyc["date"] == "2026-12-14"

    # 6. Cancelled plan & unknown historical timestamp (NEVER fabricates date!)
    env_cancel = analyze_message_temporality(
        "Meeting besok batal gak jadi",
        message_timestamp="2026-12-14T10:00:00+07:00",
        processing_timestamp=datetime(2026, 12, 16, 10, 0, tzinfo=WIB),
    )
    assert env_cancel["event_status"] == "cancelled"

    env_unknown = analyze_message_temporality(
        "Gw pernah cerita soal skripsi",
        message_timestamp=None,
        processing_timestamp=datetime(2026, 12, 16, 10, 0, tzinfo=WIB),
    )
    assert env_unknown["message_time_utc"] is None
    assert env_unknown["event_time_start"] is None
    assert env_unknown["temporal_confidence"] == "unknown"

    # 7. Voice recording delay across midnight: recorded Dec 14 23:58, submitted/transcribed Dec 15 00:02
    env_voice = analyze_message_temporality(
        "Besok ingetin gw meeting",
        message_timestamp="2026-12-15T00:02:00+07:00",
        recorded_timestamp="2026-12-14T23:58:00+07:00",
        processing_timestamp=datetime(2026, 12, 15, 0, 2, tzinfo=WIB),
    )
    assert env_voice["event_time_start"] == "2026-12-15"  # anchored to recorded_timestamp (Dec 14)!


def test_ops_engine_message_metadata_edit_and_unknown_history(tmp_path: Path) -> None:
    ops = OpsEngine(tmp_path)
    rec_ms = int(datetime(2026, 12, 14, 18, 19, tzinfo=WIB).timestamp() * 1000)
    saved = ops.append_chat_turn(
        "thr-temporal-1",
        user_content="Gw baru lulus sempro",
        assistant_content="Selamat!",
        source_interface="desktop_voice",
        turn_id="t1",
        timezone_name="Asia/Jakarta",
        recorded_at_ms=rec_ms,
    )
    u_msg = saved["messages"][0]
    assert u_msg["created_at"].endswith("Z")
    assert u_msg["timezone"] == "Asia/Jakarta"
    assert u_msg["sequence"] == 1
    assert u_msg["source_surface"] == "desktop_voice"
    assert u_msg["recorded_at_ms"] == rec_ms

    # Edit user message -> original created_at MUST stay untouched, updated_at set separately!
    orig_created_at = u_msg["created_at"]
    orig_created_ms = u_msg["created_at_ms"]
    edited_msgs = [dict(m) for m in saved["messages"]]
    edited_msgs[0]["content"] = "Gw baru lulus sempro hari ini (edited)"
    edited_msgs[0]["created_at"] = "2099-01-01T00:00:00Z"  # Attempted spoof MUST be ignored!
    # Also import a legacy message with NO timestamp -> must NOT fabricate created_at!
    edited_msgs.append({"id": "legacy-1", "role": "user", "content": "Old imported note"})
    ops.upsert_chat_thread({"id": "thr-temporal-1", "title": "Sempro", "updatedAt": int(datetime(2026, 12, 16, 10, 0, tzinfo=WIB).timestamp() * 1000), "messages": edited_msgs})

    reloaded = ops.get_chat_thread("thr-temporal-1")
    assert reloaded is not None
    assert reloaded["messages"][0]["created_at"] == orig_created_at
    assert reloaded["messages"][0]["created_at_ms"] == orig_created_ms
    assert reloaded["messages"][0]["updated_at"].endswith("Z")
    assert reloaded["messages"][2].get("created_at") is None


def test_personal_os_task_anchored_to_historical_message_and_briefing(tmp_path: Path) -> None:
    class MockRepo:
        def __init__(self) -> None:
            self.tasks: dict[str, dict] = {}

        async def list_tasks(self) -> dict:
            return {"source": "test", "tasks": list(self.tasks.values())}

        async def push_tasks(self, tasks: list[dict]) -> dict:
            for t in tasks:
                self.tasks[str(t["id"])] = dict(t)
            return {"ok": True}

    repo = MockRepo()
    pos = PersonalOSEngine(tmp_path)
    upos = UnifiedPersonalOS(pocketdock_repository=repo, personal_os=pos, tz=WIB)

    async def run() -> None:
        # Message sent Dec 14 saying "Besok jam 8 pagi meeting dosen" -> due Dec 15 08:00 WIB!
        res = await upos.execute_natural_language(
            "Besok gw ada meeting sama dosen, ingetin jam 8 pagi.",
            thread_id="thr-sempro",
            client_surface="aoi_web",
            message_timestamp="2026-12-14T18:20:00+07:00",
            source_message_id="msg-dec14-1",
            now=datetime(2026, 12, 16, 23, 0, tzinfo=WIB),
        )
        assert res["ok"] and not res["deduplicated"]
        due_local = datetime.fromtimestamp(res["task"]["dueAt"] / 1000, tz=timezone.utc).astimezone(WIB)
        assert due_local.date().isoformat() == "2026-12-15"
        assert due_local.hour == 8
        assert "[source_msg:msg-dec14-1]" in str(res["task"]["notes"])

        # Re-processing the exact same old message MUST NOT create a duplicate task!
        res_dup = await upos.execute_natural_language(
            "Besok gw ada meeting sama dosen, ingetin jam 8 pagi.",
            thread_id="thr-sempro",
            client_surface="aoi_web",
            message_timestamp="2026-12-14T18:20:00+07:00",
            source_message_id="msg-dec14-1",
            now=datetime(2026, 12, 16, 23, 0, tzinfo=WIB),
        )
        assert res_dup["ok"] and res_dup["deduplicated"] is True
        assert len(repo.tasks) == 1

        # Daily Briefing on Dec 16 MUST classify the Dec 15 task as overdue!
        brief = await upos.build_personal_briefing(now=datetime(2026, 12, 16, 23, 0, tzinfo=WIB))
        assert brief["counts"]["overdue"] == 1

    asyncio.run(run())
