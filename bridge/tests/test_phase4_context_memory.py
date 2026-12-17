"""
Phase 4 — Conversational Context, Restart-Safe Clarification, Entity Linking & Provenance Memory Tests.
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


class _SharedPocketDockRepo:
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


def test_pending_clarification_survives_service_restart_and_isolates_threads(tmp_path: Path) -> None:
    async def run() -> None:
        repo = _SharedPocketDockRepo()
        # Instance 1: ask missing-time reminder on Thread A
        upos1 = UnifiedPersonalOS(
            pocketdock_repository=repo,
            personal_os=PersonalOSEngine(tmp_path),
            second_brain=SecondBrainStore(tmp_path),
            tz=DEFAULT_TZ,
        )
        ask = await upos1.execute_natural_language(
            "Ingetin gw bayar listrik besok",
            thread_id="thr-A",
            client_surface="telegram",
            now=REF_NOW,
        )
        assert ask["needs_clarification"] is True
        assert len(repo.tasks) == 0

        # Simulate service restart -> brand-new Instance 2 reading same SQLite DB
        upos2 = UnifiedPersonalOS(
            pocketdock_repository=repo,
            personal_os=PersonalOSEngine(tmp_path),
            second_brain=SecondBrainStore(tmp_path),
            tz=DEFAULT_TZ,
        )
        # Thread B MUST NOT receive Thread A's pending draft!
        assert upos2.clarifications.get_pending("thr-B") is None
        # Thread A resolves seamlessly after restart!
        done = await upos2.execute_natural_language(
            "Sore aja",
            thread_id="thr-A",
            client_surface="telegram",
            now=REF_NOW,
        )
        assert done["ok"] is True
        assert done["intent"] == "CLARIFICATION_RESOLVED"
        assert len(repo.tasks) == 1

    asyncio.run(run())


def test_owner_cross_channel_continuity_and_group_isolation(tmp_path: Path) -> None:
    async def run() -> None:
        repo = _SharedPocketDockRepo()
        upos1 = UnifiedPersonalOS(
            pocketdock_repository=repo,
            personal_os=PersonalOSEngine(tmp_path),
            second_brain=SecondBrainStore(tmp_path),
            tz=DEFAULT_TZ,
        )
        # Owner creates task on Telegram DM
        c = await upos1.execute_crud(
            entity="task",
            action="create",
            data={"title": "Follow up revisi sempro"},
            surface="telegram",
            thread_id="tg-dm-1078610607",
        )
        tid = c["task"]["id"]
        upos1.create_reminder(task_id=tid, scheduled_at_ms=1_797_800_000_000)

        # Fresh instance: Group thread MUST NOT inherit owner's private DM context!
        upos2 = UnifiedPersonalOS(
            pocketdock_repository=repo,
            personal_os=PersonalOSEngine(tmp_path),
            second_brain=SecondBrainStore(tmp_path),
            tz=DEFAULT_TZ,
        )
        grp_ref = await upos2.resolve_task_reference("yang tadi", thread_id="group:discord-999")
        assert grp_ref["ok"] is False

        # Owner switches to WhatsApp DM -> resolves the exact Telegram task & mutes reminder!
        wa_mute = await upos2.execute_natural_language(
            "Jangan ingetin gw soal itu lagi.",
            thread_id="wa-dm-owner",
            client_surface="whatsapp",
            now=REF_NOW,
        )
        assert wa_mute["ok"] is True
        assert wa_mute["intent"] == "MUTE_REMINDER"
        assert wa_mute["task_id"] == tid
        assert wa_mute["task_deleted"] is False

    asyncio.run(run())


def test_project_entity_linking_and_provenance_memory_correction(tmp_path: Path) -> None:
    async def run() -> None:
        repo = _SharedPocketDockRepo()
        pos = PersonalOSEngine(tmp_path)
        pos.upsert_project(name="PocketDock", summary="Personal task engine", status="active")
        upos = UnifiedPersonalOS(
            pocketdock_repository=repo,
            personal_os=pos,
            second_brain=SecondBrainStore(tmp_path),
            tz=DEFAULT_TZ,
        )

        # 1. Task mentioning "PocketDock" auto-links to canonical project
        res = await upos.execute_crud(
            entity="task",
            action="create",
            data={"title": "Build public API for PocketDock"},
            surface="discord",
            thread_id="dc-dm-owner",
        )
        assert res["ok"] is True
        assert len(res["entity_links"]) == 1
        assert res["entity_links"][0]["name"] == "PocketDock"

        # 2. Selective provenance-aware memory: inferred confidence clamped <= 0.75
        t0 = 1_797_500_000_000
        inf = upos.record_memory(
            category="preference",
            content="User probably prefers evening reminders",
            provenance="system_inferred",
            confidence=0.95,
            entity_tags=["reminders"],
            now_ms=t0,
        )
        assert inf["ok"] and inf["memory"]["confidence"] == 0.75

        # Temporary context expires cleanly
        tmp_mem = upos.record_memory(
            category="context",
            content="Currently working on seminar slides",
            provenance="temporary",
            ttl_seconds=60,
            now_ms=t0,
        )
        assert tmp_mem["ok"]
        assert upos.retrieve_memories("seminar slides", now_ms=t0 + 30_000)
        assert not upos.retrieve_memories("seminar slides", now_ms=t0 + 120_000)

        # Explicit user fact + correction supersedes old memory cleanly
        m_old = upos.record_memory(
            category="schedule",
            content="Jadwal kelas jaringan komputer hari Senin jam 9",
            provenance="user_explicit",
            confidence=0.96,
            source_channel="telegram",
            entity_tags=["kelas", "jaringan"],
            now_ms=t0,
        )["memory"]["id"]

        corr = upos.correct_memory(
            m_old,
            new_content="Jadwal kelas jaringan komputer pindah ke Selasa jam 10",
            source_channel="whatsapp",
            now_ms=t0 + 5_000,
        )
        assert corr["ok"] is True
        active_hits = upos.retrieve_memories("kelas jaringan komputer", now_ms=t0 + 10_000)
        assert len(active_hits) == 1
        assert "Selasa jam 10" in active_hits[0]["content"]
        assert active_hits[0]["source_channel"] == "whatsapp"

    asyncio.run(run())
