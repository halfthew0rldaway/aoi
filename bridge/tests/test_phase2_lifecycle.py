"""
Phase 2 — Task & Reminder Lifecycle, Rollback, Concurrency & Expanded NLP Benchmark Tests.
"""

from __future__ import annotations

import asyncio
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from brain_notes import SecondBrainStore  # noqa: E402
from nlp_engine import DEFAULT_TZ, extract_structured_intent, validate_extraction  # noqa: E402
from personal_os import PersonalOSEngine  # noqa: E402
from unified_pos import UnifiedPersonalOS  # noqa: E402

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


def _build_upos(tmp_path: Path) -> tuple[UnifiedPersonalOS, _FakePocketDockRepo]:
    pos_engine = PersonalOSEngine(tmp_path)
    brain = SecondBrainStore(tmp_path)
    repo = _FakePocketDockRepo()
    upos = UnifiedPersonalOS(pocketdock_repository=repo, personal_os=pos_engine, second_brain=brain, tz=DEFAULT_TZ)
    return upos, repo


def test_multi_entity_idempotent_retry_and_pending_reminder_status(tmp_path: Path) -> None:
    async def run() -> None:
        upos, repo = _build_upos(tmp_path)
        sentence = (
            "Besok jam 7 pagi bangun, terus jam 9 ada kelas, "
            "ingetin 30 menit sebelum, dan tiap Senin malam nyicil skripsi."
        )
        first = await upos.execute_natural_language(sentence, thread_id="thr-m1", now=REF_NOW)
        assert first["ok"] is True
        assert first["deduplicated"] is False
        assert len(first["created"]) == 3
        assert len(repo.tasks) == 2
        # Reminder is independent & NEVER falsely marked delivered on creation
        assert len(first["reminders"]) == 1
        assert first["reminders"][0]["delivery_status"] == "pending"
        assert len(first["recurrence_rules"]) == 1
        assert first["recurrence_rules"][0]["status"] == "active"

        # Retry the exact same utterance -> idempotent deduplication, zero duplicate tasks!
        retry = await upos.execute_natural_language(sentence, thread_id="thr-m1", now=REF_NOW)
        assert retry["ok"] is True
        assert retry["deduplicated"] is True
        assert len(repo.tasks) == 2

    asyncio.run(run())


def test_full_task_lifecycle_and_reminder_only_mute(tmp_path: Path) -> None:
    async def run() -> None:
        upos, repo = _build_upos(tmp_path)

        # Create -> Read -> Update -> Reminder Mute (task remains TODO!) -> Cancel -> Complete
        c = await upos.execute_crud(
            entity="task",
            action="create",
            data={"title": "Bayar listrik bulanan", "due_at": "2026-12-18T09:00:00+07:00"},
            thread_id="thr-life",
        )
        assert c["ok"] is True
        tid = c["task"]["id"]

        # Independent reminder attached
        rem = upos.create_reminder(task_id=tid, scheduled_at_ms=c["task"]["dueAt"], offset_minutes=15)
        assert rem["ok"] and rem["reminder"]["delivery_status"] == "pending"

        # Conversational reminder-only mute ("Jangan ingetin gw soal itu lagi")
        mute_res = await upos.execute_natural_language(
            "Jangan ingetin gw soal itu lagi.",
            thread_id="thr-life",
            now=REF_NOW,
        )
        assert mute_res["ok"] is True
        assert mute_res["intent"] == "MUTE_REMINDER"
        assert mute_res["task_deleted"] is False
        rems = upos.list_reminders(task_id=tid)
        assert rems and all(r["muted"] is True for r in rems)

        # Underlying task MUST still exist and be TODO (not deleted!)
        got = await upos.execute_crud(entity="task", action="get", entity_id=tid)
        assert got["ok"] is True
        assert got["task"]["statusName"] == "TODO"

        # Unmute reminder
        unmute = upos.mute_reminders_for_task(tid, muted=False)
        assert unmute["ok"] and unmute["muted"] is False

        # Cancel task (distinct from delete)
        cancelled = await upos.execute_crud(entity="task", action="cancel", entity_id=tid)
        assert cancelled["ok"] and cancelled["task"]["statusName"] == "CANCELLED"

        # Complete task
        done = await upos.execute_crud(entity="task", action="complete", entity_id=tid)
        assert done["ok"] and done["task"]["statusName"] == "DONE"

    asyncio.run(run())


def test_recurrence_pause_resume_skip_and_modify(tmp_path: Path) -> None:
    async def run() -> None:
        upos, _ = _build_upos(tmp_path)
        c = await upos.execute_crud(entity="task", action="create", data={"title": "Nyicil skripsi"}, thread_id="thr-rec")
        tid = c["task"]["id"]
        rec = upos.create_recurrence_rule(task_id=tid, rrule="weekly:mon", next_occurrence_ms=1_797_800_000_000)
        assert rec["ok"] and rec["recurrence"]["status"] == "active"

        # Natural-language pause
        paused = await upos.execute_natural_language("Pause jadwal rutin skripsi", thread_id="thr-rec", now=REF_NOW)
        assert paused["ok"] and paused["recurrence"]["status"] == "paused"

        # Resume
        resumed = upos.manage_recurrence(tid, action="resume")
        assert resumed["ok"] and resumed["recurrence"]["status"] == "active"

        # Skip one occurrence
        skipped = upos.manage_recurrence(tid, action="skip", skip_date="2026-12-21")
        assert skipped["ok"]
        assert "2026-12-21" in skipped["recurrence"]["skipped_dates"]
        assert skipped["recurrence"]["next_occurrence_ms"] > 1_797_800_000_000

        # Modify future RRULE
        modified = upos.manage_recurrence(tid, action="modify", rrule="weekly:wed")
        assert modified["ok"] and modified["recurrence"]["rrule"] == "weekly:wed"

    asyncio.run(run())


def test_subtasks_and_atomic_db_rollback(tmp_path: Path) -> None:
    async def run() -> None:
        upos, repo = _build_upos(tmp_path)
        parent = await upos.execute_crud(entity="task", action="create", data={"title": "Skripsi Bab 3"})
        pid = parent["task"]["id"]

        # 1. Valid subtask creation
        sub = await upos.create_subtask(pid, "Kumpulkan data benchmark")
        assert sub["ok"] is True
        listed = await upos.list_subtasks(pid)
        assert listed["count"] == 1
        assert listed["subtasks"][0]["title"] == "Kumpulkan data benchmark"

        # 2. Simulated DB transaction failure -> MUST roll back pos_task_relations & NOT push orphan task!
        before_tasks = len(repo.tasks)
        failed = await upos.create_subtask(pid, "Subtask gagal rollback", simulate_db_error=True)
        assert failed["ok"] is False
        assert "rolled back" in failed["error"].lower()
        assert len(repo.tasks) == before_tasks
        listed_after = await upos.list_subtasks(pid)
        assert listed_after["count"] == 1

    asyncio.run(run())


def test_ambiguous_reference_invalid_reference_and_batch_confirmation(tmp_path: Path) -> None:
    async def run() -> None:
        upos, _ = _build_upos(tmp_path)
        t1 = (await upos.execute_crud(entity="task", action="create", data={"title": "Revisi skripsi bab 1"}))["task"]["id"]
        t2 = (await upos.execute_crud(entity="task", action="create", data={"title": "Revisi skripsi bab 2"}))["task"]["id"]

        # Ambiguous reference -> must clarify instead of guessing!
        ambig = await upos.resolve_task_reference("revisi skripsi")
        assert ambig["ok"] is False
        assert ambig["status"] == "ambiguous"
        assert ambig["needs_clarification"] is True
        assert len(ambig["candidates"]) == 2

        # Invalid reference -> not_found
        missing = await upos.resolve_task_reference("nonexistent xyz task")
        assert missing["ok"] is False and missing["status"] == "not_found"

        # Batch complete requires bound confirmation token
        preview = await upos.batch_task_operation(action="complete", task_ids=[t1, t2], idempotency_key="batch-k1")
        assert preview["ok"] and preview["requires_confirmation"] is True
        tok = preview["confirmation_token"]

        applied = await upos.batch_task_operation(
            action="complete",
            task_ids=[t1, t2],
            confirmation_token=tok,
            idempotency_key="batch-k1",
        )
        assert applied["ok"] and applied["updated_count"] == 2

        # Replay with same idempotency_key returns deduplicated result without re-executing
        replay = await upos.batch_task_operation(
            action="complete",
            task_ids=[t1, t2],
            confirmation_token=tok,
            idempotency_key="batch-k1",
        )
        assert replay["ok"] and replay["deduplicated"] is True

    asyncio.run(run())


def test_concurrent_task_creates_and_idempotency(tmp_path: Path) -> None:
    async def run() -> None:
        upos, repo = _build_upos(tmp_path)
        # Concurrent independent creates + concurrent duplicate idempotency key
        results = await asyncio.gather(
            upos.execute_crud(entity="task", action="create", data={"title": "Concurrent A", "idempotency_key": "k-a"}),
            upos.execute_crud(entity="task", action="create", data={"title": "Concurrent B", "idempotency_key": "k-b"}),
            upos.execute_crud(entity="task", action="create", data={"title": "Concurrent C", "idempotency_key": "k-c"}),
        )
        assert all(r["ok"] for r in results)
        assert len(repo.tasks) == 3

        dup = await upos.execute_crud(entity="task", action="create", data={"title": "Concurrent A", "idempotency_key": "k-a"})
        assert dup["ok"] and dup.get("deduplicated") is True
        assert len(repo.tasks) == 3

    asyncio.run(run())


def test_expanded_32_case_nlp_benchmark_exceeds_95_percent() -> None:
    """Expanded 32-case realistic Indonesian, English, slang, typo & code-switching NLP benchmark."""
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
        # Phase 2 expanded realistic cases (informal ID, slang, typos, idioms, code-switching)
        ("Besk ntar malem ingetn gw deploy AOI jam 9 malam.", "CREATE_REMINDER"),
        ("Ketemuan abis Maghrib buat bahas skrispi.", "CREATE_TASK"),
        ("Stop reminding me about that task.", "MUTE_REMINDER"),
        ("Gak usah hapus jadwal besok.", "NO_OP_NEGATED"),
        ("Seandainya gw batalin meeting besok, gimana?", "NO_OP_HYPOTHETICAL"),
        ("Pindahin yang tadi ke jam 2 siang.", "RESCHEDULE_TASK"),
        ("Bayar listrik 250rb sama wifi 300rb.", "RECORD_TRANSACTION"),
        ("Terima gaji 5jt.", "RECORD_TRANSACTION"),
        ("Punya ide buat fitur auto-backup PocketDock.", "CAPTURE_IDEA"),
        ("Take a note: deploy port is 18895.", "CAPTURE_NOTE"),
        ("Ada waktu kosong satu jam hari ini?", "CHECK_AVAILABILITY"),
        ("Pecah tugas jaringan komputer jadi subtask.", "BREAKDOWN_TASK"),
    ]
    exact = 0
    for text, expected in cases:
        ext = extract_structured_intent(text, now=REF_NOW)
        ok, errs = validate_extraction(ext)
        assert ok, f"Schema error for '{text}': {errs}"
        if expected in ext["intents"]:
            exact += 1
    acc = exact / len(cases)
    assert acc >= 0.95, f"Expanded benchmark accuracy {acc:.1%} < 95% ({exact}/{len(cases)})"
