from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from task_intelligence import (
    DEFAULT_TZ,
    TaskIntelligenceService,
    parse_natural_task_input,
    resolve_temporal_expression,
)


class _FakeCanonicalRepo:
    """In-memory stand-in for PocketDockRepository verifying canonical persistence & idempotency."""

    def __init__(self) -> None:
        self.tasks: dict[str, dict[str, Any]] = {}

    async def list_tasks(self) -> dict[str, Any]:
        return {"reachable": True, "source": "pocketdock", "tasks": list(self.tasks.values())}

    async def push_tasks(self, incoming: list[dict[str, Any]]) -> dict[str, Any]:
        for t in incoming:
            self.tasks[str(t["id"])] = dict(t)
        return {"reachable": True, "source": "pocketdock", "applied": len(incoming), "tasks": list(self.tasks.values())}


# Authoritative anchor: Wednesday, 16 Dec 2026 14:00 WIB (+07:00)
NOW_WIB = datetime(2026, 12, 16, 14, 0, tzinfo=DEFAULT_TZ)


def test_temporal_indonesian_english_and_year_rollover() -> None:
    # 1. Besok jam 8 pagi -> Thu 17 Dec 2026 08:00 WIB
    t1 = resolve_temporal_expression("Besok gw ada meeting sama dosen, ingetin jam 8 pagi.", now=NOW_WIB)
    assert t1.has_date and t1.has_time
    assert t1.local_iso and t1.local_iso.startswith("2026-12-17T08:00:00")

    # 2. Jam setengah delapan (Indonesian half-hour idiom -> 19:30 since 07:30 already passed today)
    t2 = resolve_temporal_expression("Nanti malam jam setengah delapan ingetin bayar internet.", now=NOW_WIB)
    assert t2.local_iso and t2.local_iso.startswith("2026-12-16T19:30:00")

    # 3. Sejam sebelumnya -> due 10:00, reminder 09:00!
    t3 = resolve_temporal_expression("Besok ada meeting jam 10 pagi, catet ya, terus ingetin gw sejam sebelumnya.", now=NOW_WIB)
    assert t3.due_at_ms and t3.reminder_at_ms
    assert t3.due_at_ms - t3.reminder_at_ms == 60 * 60 * 1000

    # 4. Abis magrib -> 18:30 today
    t4 = resolve_temporal_expression("Abis magrib ingetin gw telepon dosen.", now=NOW_WIB)
    assert t4.local_iso and t4.local_iso.startswith("2026-12-16T18:30:00")

    # 5. Year rollover: awal bulan depan from Dec 2026 -> 2027-01-01
    t5 = resolve_temporal_expression("Awal bulan depan bayar server VPS.", now=NOW_WIB)
    assert t5.local_iso and t5.local_iso.startswith("2027-01-01")

    # 6. Relative offset: in 30 minutes
    t6 = resolve_temporal_expression("Remind me in 30 minutes to check deployment.", now=NOW_WIB)
    assert t6.local_iso and t6.local_iso.startswith("2026-12-16T14:30:00")

    # 7. Recurrence: every weekday
    t7 = resolve_temporal_expression("Every weekday at 08:30 check VPS logs.", now=NOW_WIB)
    assert t7.recurrence == "weekdays"


def test_ambiguity_and_hypothetical_guards() -> None:
    # Missing time on explicit reminder must ask clarification, NEVER invent a clock hour
    ambig = parse_natural_task_input("Besok ingetin gw bayar internet.", now=NOW_WIB)
    assert ambig.needs_clarification is True
    assert ambig.clarification_question and "jam berapa" in ambig.clarification_question.lower()

    # Hypothetical discussion must NOT create a task
    hyp = parse_natural_task_input("Kalau misalnya besok ada meeting jam 9, gimana ya?", now=NOW_WIB)
    assert hyp.intent == "NONE"

    # Past completed anecdote must NOT create a task
    past = parse_natural_task_input("Kemarin gw udah bayar internet.", now=NOW_WIB)
    assert past.intent == "NONE"


def test_nl_intents_code_switching_and_extraction() -> None:
    p1 = parse_natural_task_input("Gw harus beli thermal paste, masukin todo dong.", now=NOW_WIB)
    assert p1.intent == "CREATE_TODO"
    assert "thermal paste" in p1.title.lower()
    assert p1.category == "shopping"

    p2 = parse_natural_task_input("Besok gw ada meeting sama dosen, ingetin jam 8 pagi.", now=NOW_WIB)
    assert p2.intent == "CREATE_TASK_WITH_REMINDER"
    assert "meeting" in p2.title.lower()
    assert p2.category == "academic"
    assert p2.wants_reminder is True

    p3 = parse_natural_task_input("Remind me to call my lecturer after work.", now=NOW_WIB)
    assert p3.intent in ("CREATE_REMINDER", "CREATE_TASK_WITH_REMINDER")
    assert p3.temporal.has_time is True

    p4 = parse_natural_task_input("Apa aja yang harus gw kerjain besok?", now=NOW_WIB)
    assert p4.intent == "LIST_UPCOMING"

    p5 = parse_natural_task_input("Ada task yang kelewat belum?", now=NOW_WIB)
    assert p5.intent == "LIST_OVERDUE"


def test_canonical_lifecycle_continuity_dedup_recurrence_and_reminders() -> None:
    async def _run() -> None:
        repo = _FakeCanonicalRepo()
        svc = TaskIntelligenceService(repo)

        # 1. Create via voice (with reminder)
        c1 = await svc.execute_natural_language(
            "Nanti malam jangan lupa ingetin gw bayar internet.",
            thread_id="thr-1",
            client_surface="desktop_voice",
            now=NOW_WIB,
        )
        assert c1["ok"] and c1["handled"] and not c1["deduplicated"]
        assert len(repo.tasks) == 1
        task_id = c1["task"]["id"]

        # 2. Idempotent duplicate prevention (same task mentioned again -> NO duplicate!)
        c2 = await svc.execute_natural_language(
            "Nanti malam jangan lupa ingetin gw bayar internet.",
            thread_id="thr-1",
            client_surface="aoi_web",
            now=NOW_WIB,
        )
        assert c2["ok"] and c2["deduplicated"] is True
        assert len(repo.tasks) == 1

        # 3. Conversational continuity: reschedule "yang tadi" to Saturday!
        r1 = await svc.execute_natural_language(
            "Pindahin reminder yang tadi ke Sabtu jam 9 pagi.",
            thread_id="thr-1",
            client_surface="desktop_chat",
            now=NOW_WIB,
        )
        assert r1["ok"] and r1["intent"] == "RESCHEDULE_TASK"
        assert r1["task"]["id"] == task_id

        # 4. Complete by natural reference ("Yang bayar internet udah selesai, tandain done.")
        done = await svc.execute_natural_language(
            "Yang bayar internet udah selesai, tandain done.",
            thread_id="thr-1",
            client_surface="aoi_web",
            now=NOW_WIB,
        )
        assert done["ok"] and done["task"]["statusName"] == "DONE"

        # 5. Recurring task spawns next occurrence on completion
        rec_create = await svc.execute_natural_language(
            "Setiap hari jam 8 pagi ingetin gw cek VPS.",
            thread_id="thr-2",
            client_surface="desktop_voice",
            now=NOW_WIB,
        )
        assert rec_create["ok"]
        rec_done = await svc.execute_natural_language(
            "Yang tadi udah kelar.",
            thread_id="thr-2",
            client_surface="desktop_voice",
            now=NOW_WIB,
        )
        assert rec_done["ok"] and rec_done["next_occurrence"] is not None
        assert rec_done["next_occurrence"]["statusName"] == "TODO"

        # 6. Due reminder feed & Snooze
        soon_task = await svc.execute_natural_language(
            "Remind me in 5 minutes to check backup.",
            thread_id="thr-3",
            client_surface="desktop_voice",
            now=NOW_WIB,
        )
        due = await svc.get_due_reminders(window_minutes=10, now=NOW_WIB)
        assert any(r["id"] == soon_task["task"]["id"] for r in due["reminders"])

        snoozed = await svc.snooze_task(soon_task["task"]["id"], minutes=30)
        assert snoozed["ok"] and snoozed["snoozed_until"]

        # 7. Overdue summary
        old_ms = int((NOW_WIB - timedelta(hours=3)).astimezone(timezone.utc).timestamp() * 1000)
        await repo.push_tasks([{"id": "ov-1", "title": "Revisi laporan", "statusName": "TODO", "dueAt": old_ms, "priorityWeight": 3}])
        ov = await svc.execute_natural_language("Ada task yang kelewat belum?", now=NOW_WIB)
        assert ov["ok"] and any(t["id"] == "ov-1" for t in ov["tasks"])

    asyncio.run(_run())
