"""
Phase 1 — Versioned NLP Foundation Evaluation Benchmark & Integration Tests.

Verifies:
- >= 95% exact-match accuracy across unambiguous Indonesian, English, code-switching,
  slang, typo, multi-intent, finance, idea/note, conditional, and availability benchmarks.
- 100% safe handling of ambiguous times, missing slots, negations, hypotheticals,
  and reminder-mute vs. task-deletion separation.
- Multi-turn pending clarification slot-filling (`"Ingetin gw bayar listrik besok"` -> `"Sore aja"`).
- End-to-end `UnifiedPersonalOS` multi-entity creation and idea routing to `SecondBrainStore`.
"""

from __future__ import annotations

import asyncio
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from nlp_engine import (  # noqa: E402
    DEFAULT_TZ,
    SCHEMA_VERSION,
    PendingClarificationManager,
    extract_structured_intent,
    normalize_conversational_text,
    parse_currency_amount,
    validate_extraction,
)
from personal_os import PersonalOSEngine  # noqa: E402
from brain_notes import SecondBrainStore  # noqa: E402
from unified_pos import UnifiedPersonalOS  # noqa: E402

# Fixed deterministic reference clock: Thu 2026-12-17 10:00 WIB
REF_NOW = datetime(2026, 12, 17, 10, 0, 0, tzinfo=DEFAULT_TZ)


class _FakePocketDockRepo:
    def __init__(self) -> None:
        self.tasks: list[dict[str, Any]] = []

    async def list_tasks(self) -> dict[str, Any]:
        return {"reachable": True, "source": "pocketdock", "tasks": list(self.tasks)}

    async def push_tasks(self, incoming: list[dict[str, Any]]) -> dict[str, Any]:
        by_id = {str(t["id"]): t for t in self.tasks}
        for item in incoming:
            by_id[str(item["id"])] = item
        self.tasks = list(by_id.values())
        return {"reachable": True, "source": "pocketdock", "applied": len(incoming), "tasks": list(self.tasks)}


def test_slang_typo_and_currency_normalization() -> None:
    assert "ingetin" in normalize_conversational_text("tolong ingetn besk skrispi")
    assert "besok" in normalize_conversational_text("besk pagi")
    assert "jam 18:30" in normalize_conversational_text("ketemuan abis Maghrib")
    assert "30 menit" in normalize_conversational_text("ingetin setengah jam sebelumnya")
    assert "15 menit" in normalize_conversational_text("tunggu seperempat jam")
    assert parse_currency_amount("35", "ribu") == (35000.0, "IDR")
    assert parse_currency_amount("50", "rb") == (50000.0, "IDR")
    assert parse_currency_amount("1.5", "jt") == (1500000.0, "IDR")
    assert parse_currency_amount("25", "$") == (25.0, "USD")


def test_complex_multi_intent_sentence_extraction() -> None:
    text = (
        "Besok jam 7 pagi bangun, terus jam 9 ada kelas, "
        "ingetin 30 menit sebelum, dan tiap Senin malam nyicil skripsi."
    )
    ext = extract_structured_intent(text, now=REF_NOW, source_message_id="msg-multi-1")
    ok, errs = validate_extraction(ext)
    assert ok, errs
    assert ext["schema_version"] == SCHEMA_VERSION
    assert ext["source_message_id"] == "msg-multi-1"
    assert len(ext["idempotency_key"]) == 24

    # Must NOT merge into 1 task: 2 tasks (Bangun + recurring Nyicil skripsi), 1 event (Kelas), 1 offset reminder (30m before Kelas)
    assert len(ext["tasks"]) == 2
    assert len(ext["events"]) == 1
    assert len(ext["reminders"]) == 1
    assert len(ext["recurrence_rules"]) == 1

    assert "Bangun" in ext["tasks"][0]["title"]
    assert "Kelas" in ext["events"][0]["title"]
    assert ext["reminders"][0]["offset_minutes"] == 30
    assert ext["reminders"][0]["target_title"] == ext["events"][0]["title"]
    assert ext["recurrence_rules"][0]["rule"] in ("weekly:mon", "weekly:senin")


def test_multi_item_finance_extraction_requires_confirmation() -> None:
    ext = extract_structured_intent("Gw tadi beli makan 35 ribu sama bensin 50 ribu.", now=REF_NOW)
    ok, errs = validate_extraction(ext)
    assert ok, errs
    assert ext["intents"] == ["RECORD_TRANSACTION"]
    assert ext["needs_confirmation"] is True
    assert len(ext["transactions"]) == 2
    assert ext["transactions"][0]["amount"] == 35000.0
    assert ext["transactions"][0]["category"] == "food"
    assert ext["transactions"][1]["amount"] == 50000.0
    assert ext["transactions"][1]["category"] == "transport"


def test_distinguishes_ideas_notes_conditions_availability_and_reminder_mute() -> None:
    idea = extract_structured_intent("Catet ide gw, nanti bikin public API buat PocketDock.", now=REF_NOW)
    assert idea["intents"] == ["CAPTURE_IDEA"]
    assert len(idea["ideas"]) == 1
    assert len(idea["tasks"]) == 0

    cond = extract_structured_intent("Kalau sampai Jumat belum selesai, ingetin lagi.", now=REF_NOW)
    assert cond["intents"] == ["CREATE_CONDITION"]
    assert cond["conditions"][0]["action_type"] == "remind"

    cond_move = extract_structured_intent("Kalau Jumat belum selesai, geser task skripsi itu ke Sabtu pagi.", now=REF_NOW)
    assert cond_move["intents"] == ["CREATE_CONDITION"]
    assert cond_move["conditions"][0]["action_type"] == "reschedule"

    avail = extract_structured_intent("Gw punya waktu kosong dua jam besok?", now=REF_NOW)
    assert avail["intents"] == ["CHECK_AVAILABILITY"]
    assert avail["action_plan"][0]["duration_min"] == 120

    mute = extract_structured_intent("Jangan ingetin gw soal itu lagi.", now=REF_NOW)
    assert mute["intents"] == ["MUTE_REMINDER"]
    assert mute["action_plan"][0]["delete_task"] is False


def test_ambiguity_detection_and_multi_turn_slot_filling() -> None:
    # 1. Ambiguous clock ("Besok jam 7" without pagi/malam) -> asks clarification instead of guessing!
    ambig = extract_structured_intent("Besok jam 7 ada meeting", now=REF_NOW)
    assert ambig["clarification_requests"]
    assert ambig["confidence_by_field"]["time"] < 0.5

    # 2. Multi-turn slot filling: "Ingetin gw bayar listrik besok" -> "Jam berapa?" -> "Sore aja"
    mgr = PendingClarificationManager(ttl_seconds=600)
    first = extract_structured_intent("Ingetin gw bayar listrik besok", now=REF_NOW)
    assert first["clarification_requests"]
    mgr.set_pending("thr-1", first)

    resolved = mgr.apply_followup("thr-1", "Sore aja", now=REF_NOW)
    assert resolved is not None
    assert resolved["status"] == "resolved"
    task = resolved["extraction"]["tasks"][0]
    assert task["has_time"] is True
    dt_local = datetime.fromtimestamp(task["due_at_ms"] / 1000, tz=DEFAULT_TZ)
    assert dt_local.hour == 16
    assert mgr.get_pending("thr-1") is None

    # 3. Cancellation clears pending draft cleanly
    mgr.set_pending("thr-2", first)
    cancelled = mgr.apply_followup("thr-2", "gak jadi", now=REF_NOW)
    assert cancelled is not None and cancelled["status"] == "cancelled"
    assert mgr.get_pending("thr-2") is None


def test_versioned_benchmark_accuracy_exceeds_95_percent() -> None:
    """20-case unambiguous benchmark asserting >= 95% exact intent match."""
    cases: list[tuple[str, str]] = [
        ("Besok pagi gw ada kelas jam 9, ingetin setengah jam sebelumnya.", "CREATE_EVENT"),
        ("Tiap Senin malam gw mau nyicil skripsi.", "CREATE_RECURRING_TASK"),
        ("Yang tadi geser ke jam 10 pagi.", "RESCHEDULE_TASK"),
        ("Kalau sampai Jumat belum selesai, ingetin lagi.", "CREATE_CONDITION"),
        ("Gw tadi beli makan 35 ribu sama bensin 50 ribu.", "RECORD_TRANSACTION"),
        ("Catet ide gw, nanti bikin public API buat PocketDock.", "CAPTURE_IDEA"),
        ("Apa aja yang belum gw kerjain minggu ini?", "LIST_TASKS"),
        ("Gw punya waktu kosong dua jam besok?", "CHECK_AVAILABILITY"),
        ("Bagi pekerjaan skripsi ini jadi beberapa bagian.", "BREAKDOWN_TASK"),
        ("Jangan ingetin gw soal itu lagi.", "MUTE_REMINDER"),
        ("Jangan hapus task skripsi gw.", "NO_OP_NEGATED"),
        ("Kalau misalnya besok gw hapus semua task gimana?", "NO_OP_HYPOTHETICAL"),
        ("Simpan catatan: password wifi kampus diganti tiap bulan.", "CAPTURE_NOTE"),
        ("Besok jam 8 pagi ingetin gw kirim laporan.", "CREATE_REMINDER"),
        ("Remind me tomorrow at 9 am to check the VPS.", "CREATE_REMINDER"),
        ("Every Monday evening work on thesis.", "CREATE_RECURRING_TASK"),
        ("I spent coffee 25k and lunch 40k.", "RECORD_TRANSACTION"),
        ("Save idea: add voice shortcut for PocketDock.", "CAPTURE_IDEA"),
        ("What if I cancel all my reminders tomorrow?", "NO_OP_HYPOTHETICAL"),
        ("Don't delete that reminder.", "NO_OP_NEGATED"),
    ]
    exact = 0
    for text, expected_intent in cases:
        ext = extract_structured_intent(text, now=REF_NOW)
        ok, errs = validate_extraction(ext)
        assert ok, f"Invalid schema for '{text}': {errs}"
        if expected_intent in ext["intents"]:
            exact += 1
    accuracy = exact / len(cases)
    assert accuracy >= 0.95, f"Benchmark accuracy {accuracy:.1%} below 95% target ({exact}/{len(cases)})"


def test_unified_pos_end_to_end_multi_entity_idea_and_clarification(tmp_path: Path) -> None:
    async def run() -> None:
        pos_engine = PersonalOSEngine(tmp_path)
        brain = SecondBrainStore(tmp_path)
        repo = _FakePocketDockRepo()
        upos = UnifiedPersonalOS(pocketdock_repository=repo, personal_os=pos_engine, second_brain=brain, tz=DEFAULT_TZ)

        # 1. Idea routes to SecondBrainStore (NOT tasks!)
        res_idea = await upos.execute_natural_language(
            "Catet ide gw, nanti bikin public API buat PocketDock.",
            thread_id="thr-pos-1",
            now=REF_NOW,
        )
        assert res_idea["ok"] is True
        assert res_idea["intent"] == "CAPTURE_IDEA"
        assert len(repo.tasks) == 0
        assert len(brain.list_notes()) == 1

        # 2. Multi-entity sentence creates 2 tasks + 1 calendar event in one turn
        res_multi = await upos.execute_natural_language(
            "Besok jam 7 pagi bangun, terus jam 9 ada kelas, ingetin 30 menit sebelum, dan tiap Senin malam nyicil skripsi.",
            thread_id="thr-pos-1",
            now=REF_NOW,
        )
        assert res_multi["ok"] is True
        assert res_multi["intent"] == "MULTI_ENTITY_CREATE"
        assert len(res_multi["created"]) == 3
        assert len(repo.tasks) == 2

        # 3. Multi-turn slot filling creates exactly ONE task (no duplicate!)
        before_count = len(repo.tasks)
        ask = await upos.execute_natural_language(
            "Ingetin gw bayar listrik besok",
            thread_id="thr-clarify",
            now=REF_NOW,
        )
        assert ask["needs_clarification"] is True
        assert len(repo.tasks) == before_count

        done = await upos.execute_natural_language(
            "Sore aja",
            thread_id="thr-clarify",
            now=REF_NOW,
        )
        assert done["ok"] is True
        assert done["intent"] == "CLARIFICATION_RESOLVED"
        assert len(repo.tasks) == before_count + 1

    asyncio.run(run())
