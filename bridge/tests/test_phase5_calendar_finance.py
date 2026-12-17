"""
Phase 5 — Calendar Free-Time, Time Blocking, Weekly Agenda, Note-to-Task & Opt-In Finance Tests.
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
from nlp_engine import DEFAULT_TZ  # noqa: E402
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


def _build_upos(tmp_path: Path) -> tuple[UnifiedPersonalOS, _FakePocketDockRepo, SecondBrainStore]:
    pos = PersonalOSEngine(tmp_path)
    brain = SecondBrainStore(tmp_path)
    repo = _FakePocketDockRepo()
    upos = UnifiedPersonalOS(pocketdock_repository=repo, personal_os=pos, second_brain=brain, tz=DEFAULT_TZ)
    return upos, repo, brain


def test_nl_free_time_detection_time_blocking_and_weekly_agenda(tmp_path: Path) -> None:
    async def run() -> None:
        upos, _, _ = _build_upos(tmp_path)

        # Schedule two events on tomorrow (2026-12-18): 09:00-11:00 and 13:00-15:00
        upos.create_calendar_event(title="Kelas Pagi", start_iso="2026-12-18T09:00:00+07:00", duration_min=120)
        upos.create_calendar_event(title="Meeting Proyek", start_iso="2026-12-18T13:00:00+07:00", duration_min=120)

        # Natural-language availability query: "Gw punya waktu kosong dua jam besok?"
        avail = await upos.execute_natural_language("Gw punya waktu kosong dua jam besok?", now=REF_NOW)
        assert avail["ok"] and avail["intent"] == "CHECK_AVAILABILITY"
        labels = [s["label"] for s in avail["free_slots"]]
        assert "11:00–13:00" in labels
        assert "15:00–21:00" in labels
        # 08:00-09:00 is only 60 min so MUST NOT appear in >= 120m free slots!
        assert "08:00–09:00" not in labels

        # Auto time block picks earliest non-conflicting 120m slot (11:00-13:00)
        tb = upos.create_time_block(title="Deep Work Skripsi", target_date="2026-12-18", duration_min=120)
        assert tb["ok"] is True
        assert "11:00:00" in tb["event"]["start_at"]

        # Weekly agenda combines calendar events + open PocketDock tasks
        await upos.execute_crud(entity="task", action="create", data={"title": "Submit Bab 3", "due_at": "2026-12-19T17:00:00+07:00"})
        agenda = await upos.build_weekly_agenda(start_date="2026-12-17")
        assert agenda["ok"] is True
        assert len(agenda["days"]["2026-12-18"]["events"]) == 3
        assert len(agenda["days"]["2026-12-19"]["tasks"]) == 1

    asyncio.run(run())


def test_note_to_task_conversion_preserves_original_note(tmp_path: Path) -> None:
    async def run() -> None:
        upos, repo, brain = _build_upos(tmp_path)
        idea = await upos.execute_natural_language(
            "Catet ide gw, nanti bikin public API buat PocketDock.",
            thread_id="thr-note",
            now=REF_NOW,
        )
        assert idea["ok"] and idea["intent"] == "CAPTURE_IDEA"
        note_id = idea["note"]["id"]
        assert len(repo.tasks) == 0

        conv = await upos.convert_note_to_task(note_id, due_at="2026-12-20T10:00:00+07:00")
        assert conv["ok"] is True
        assert conv["source_note_id"] == note_id
        assert len(repo.tasks) == 1
        assert f"[note:{note_id}]" in str(repo.tasks[0]["notes"])
        # Original note MUST remain intact in SecondBrainStore
        assert brain.get_note(note_id) is not None

    asyncio.run(run())


def test_opt_in_finance_nl_confirmation_and_spending_summary(tmp_path: Path) -> None:
    async def run() -> None:
        upos, _, _ = _build_upos(tmp_path)

        # 1. NL multi-item expense -> requires confirmation first!
        preview = await upos.execute_natural_language(
            "Gw tadi beli makan 35 ribu sama bensin 50 ribu.",
            thread_id="thr-fin",
            client_surface="whatsapp",
            now=REF_NOW,
        )
        assert preview["ok"] is True
        assert preview["intent"] == "RECORD_TRANSACTION"
        assert preview["requires_confirmation"] is True
        tok = preview["confirmation_token"]

        # Nothing recorded yet before confirmation
        assert upos.get_spending_summary()["count"] == 0

        # 2. User confirms ("ya") with bound token -> records both transactions!
        confirmed = await upos.execute_natural_language(
            "ya",
            thread_id="thr-fin",
            client_surface="whatsapp",
            confirmation_token=tok,
            now=REF_NOW,
        )
        assert confirmed["ok"] is True
        assert confirmed["recorded_count"] == 2

        summary = upos.get_spending_summary(days=30, currency="IDR")
        assert summary["total_expense"] == 85000.0
        assert summary["expense_by_category"]["food"] == 35000.0
        assert summary["expense_by_category"]["transport"] == 50000.0

        # 3. Replay with same token MUST NOT double-record!
        replay = await upos.execute_natural_language(
            "ya",
            thread_id="thr-fin",
            client_surface="whatsapp",
            confirmation_token=tok,
            now=REF_NOW,
        )
        assert replay.get("deduplicated") is True or replay["ok"] is False
        assert upos.get_spending_summary(days=30, currency="IDR")["total_expense"] == 85000.0

    asyncio.run(run())
