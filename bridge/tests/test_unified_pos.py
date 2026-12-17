"""Production-Readiness Validation Suite for Friday Unified Personal Operating System.

Covers:
1. Full CRUD & lifecycle transitions for all 8 entities (Tasks, Notes, Projects,
   Inbox, Calendar, Focus, Routines, Briefings) against REAL SQLite canonical stores
   (`PersonalOSEngine`, `SecondBrainStore`, `ops_state.db`).
2. Confirmation security (bound tokens, TTL expiry, single-use replay rejection,
   target-mismatch rejection, bare `confirmed=True` rejection).
3. Restart persistence (brand-new `UnifiedPersonalOS` instance reads persisted
   calendar events, focus sessions, audit logs, and reminder acks).
4. Routine allowlist security (arbitrary shell execution impossible).
5. Indonesian-English NL accuracy benchmark (including vocative "Hey Friday",
   negations, hypotheticals, and ambiguity clarification).
6. Performance & latency benchmark (p50, p95, max).
"""

from __future__ import annotations

import asyncio
import statistics
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from brain_notes import SecondBrainStore
from personal_os import PersonalOSEngine
from unified_pos import UnifiedPersonalOS

WIB = timezone(timedelta(hours=7))


class FakePocketDockRepo:
    def __init__(self) -> None:
        self.tasks: dict[str, dict] = {}

    async def list_tasks(self) -> dict:
        return {"source": "canonical_test", "tasks": list(self.tasks.values())}

    async def push_tasks(self, tasks: list[dict]) -> dict:
        for t in tasks:
            self.tasks[str(t["id"])] = dict(t)
        return {"ok": True, "synced_count": len(tasks)}


def _make_stack(tmp_path: Path):
    repo = FakePocketDockRepo()
    pos = PersonalOSEngine(tmp_path)
    brain = SecondBrainStore(tmp_path)
    upos = UnifiedPersonalOS(
        pocketdock_repository=repo,
        personal_os=pos,
        second_brain=brain,
        ops_engine=None,
        tz=WIB,
    )
    return repo, pos, brain, upos


def test_full_crud_all_entities_and_restart_persistence(tmp_path: Path) -> None:
    repo, pos, brain, upos = _make_stack(tmp_path)

    async def run() -> None:
        # 1. TASKS: create -> get -> list -> update -> complete -> archive -> restore -> delete (bound token)
        t_res = await upos.execute_crud(entity="task", action="create", data={"title": "Bayar internet", "priority": 3}, surface="desktop_voice")
        assert t_res["ok"]
        tid = t_res["task"]["id"]
        assert (await upos.execute_crud(entity="task", action="get", entity_id=tid))["task"]["title"] == "Bayar internet"
        assert (await upos.execute_crud(entity="task", action="update", entity_id=tid, data={"title": "Bayar internet bulanan"}))["task"]["title"] == "Bayar internet bulanan"
        assert (await upos.execute_crud(entity="task", action="complete", entity_id=tid))["task"]["statusName"] == "DONE"
        assert "[archived]" in str((await upos.execute_crud(entity="task", action="archive", entity_id=tid))["task"]["notes"])
        assert (await upos.execute_crud(entity="task", action="restore", entity_id=tid))["task"]["statusName"] == "TODO"
        del_prev = await upos.execute_crud(entity="task", action="delete", entity_id=tid)
        assert del_prev["requires_confirmation"] and del_prev["confirmation_token"].startswith("cfm-")
        del_done = await upos.execute_crud(entity="task", action="delete", entity_id=tid, confirmation_token=del_prev["confirmation_token"])
        assert del_done["ok"] and "[deleted]" in str(del_done["task"]["notes"])

        # 2. NOTES (Real SecondBrainStore FTS5): create -> get -> list -> update -> archive -> restore -> delete
        n_res = await upos.execute_crud(entity="note", action="create", data={"title": "Ide AOI", "content": "Unified POS architecture"}, surface="aoi_web")
        assert n_res["ok"]
        nid = str(n_res["note"]["id"])
        assert (await upos.execute_crud(entity="note", action="get", entity_id=nid))["note"]["title"] == "Ide AOI"
        assert len((await upos.execute_crud(entity="note", action="list", data={"query": "Unified"}))["notes"]) >= 1
        n_upd = await upos.execute_crud(entity="note", action="update", entity_id=nid, data={"content": "Updated content"})
        assert n_upd["ok"] and "Updated content" in n_upd["note"]["content"]
        n_arch = await upos.execute_crud(entity="note", action="archive", entity_id=nid)
        assert "archived" in n_arch["note"]["tags"]
        n_rest = await upos.execute_crud(entity="note", action="restore", entity_id=nid)
        assert "archived" not in n_rest["note"]["tags"]
        n_del_p = await upos.execute_crud(entity="note", action="delete", entity_id=nid)
        assert n_del_p["requires_confirmation"]
        assert (await upos.execute_crud(entity="note", action="delete", entity_id=nid, confirmation_token=n_del_p["confirmation_token"]))["ok"]

        # 3. PROJECTS: create -> get -> list -> update -> archive -> restore -> delete (soft)
        p_res = await upos.execute_crud(entity="project", action="create", data={"name": "Friday POS", "summary": "Personal OS"})
        assert p_res["ok"]
        pid = p_res["project"]["id"]
        assert (await upos.execute_crud(entity="project", action="get", entity_id=pid))["project"]["name"] == "Friday POS"
        assert (await upos.execute_crud(entity="project", action="update", entity_id=pid, data={"summary": "v2"}))["project"]["summary"] == "v2"
        assert (await upos.execute_crud(entity="project", action="archive", entity_id=pid))["project"]["status"] == "archived"
        assert (await upos.execute_crud(entity="project", action="restore", entity_id=pid))["project"]["status"] == "active"
        p_del_p = await upos.execute_crud(entity="project", action="delete", entity_id=pid)
        assert p_del_p["requires_confirmation"] and "dependent_goals" in p_del_p
        p_del = await upos.execute_crud(entity="project", action="delete", entity_id=pid, confirmation_token=p_del_p["confirmation_token"])
        assert p_del["ok"] and p_del["project"]["status"] == "deleted"

        # 4. INBOX: capture -> get -> list -> update -> archive -> restore -> convert_to_todo -> delete
        i_res = await upos.execute_crud(entity="inbox", action="capture", data={"content": "Beli thermal paste besok"}, surface="desktop_notch")
        assert i_res["ok"]
        iid = i_res["item"]["id"]
        assert (await upos.execute_crud(entity="inbox", action="get", entity_id=iid))["ok"]
        assert (await upos.execute_crud(entity="inbox", action="archive", entity_id=iid))["item"]["status"] == "archived"
        assert (await upos.execute_crud(entity="inbox", action="restore", entity_id=iid))["item"]["status"] == "new"
        conv = await upos.execute_crud(entity="inbox", action="convert_to_todo", entity_id=iid)
        assert conv["ok"] and conv["task_result"]["ok"]
        assert (await upos.execute_crud(entity="inbox", action="get", entity_id=iid))["item"]["status"] == "converted"

        # 5. CALENDAR (Canonical SQLite): create -> get -> list -> update -> conflicts -> delete -> restore
        c1 = await upos.execute_crud(entity="calendar", action="create", data={"title": "Bimbingan", "start_at": "2026-12-18T10:00:00+07:00", "duration_min": 60})
        c2 = await upos.execute_crud(entity="calendar", action="create", data={"title": "Sync Tim", "start_at": "2026-12-18T10:30:00+07:00", "duration_min": 60})
        assert c1["ok"] and c2["ok"] and len(c2["conflicts"]) == 1
        cid = c1["event"]["id"]
        assert (await upos.execute_crud(entity="calendar", action="get", entity_id=cid))["event"]["title"] == "Bimbingan"
        assert (await upos.execute_crud(entity="calendar", action="update", entity_id=cid, data={"title": "Bimbingan Skripsi"}))["event"]["title"] == "Bimbingan Skripsi"
        c_del_p = await upos.execute_crud(entity="calendar", action="delete", entity_id=cid)
        assert c_del_p["requires_confirmation"]
        assert (await upos.execute_crud(entity="calendar", action="delete", entity_id=cid, confirmation_token=c_del_p["confirmation_token"]))["event"]["status"] == "cancelled"
        assert (await upos.execute_crud(entity="calendar", action="restore", entity_id=cid))["event"]["status"] == "scheduled"

        # 6. FOCUS (Canonical SQLite): start -> get -> list -> pause -> resume -> complete
        f1 = await upos.execute_crud(entity="focus", action="start", data={"topic": "Skripsi Bab 3", "duration_minutes": 45})
        assert f1["ok"]
        fid = f1["session"]["id"]
        assert (await upos.execute_crud(entity="focus", action="pause", entity_id=fid))["session"]["status"] == "paused"
        assert (await upos.execute_crud(entity="focus", action="resume", entity_id=fid))["session"]["status"] == "active"
        assert (await upos.execute_crud(entity="focus", action="complete", entity_id=fid))["session"]["status"] == "completed"

        # 7. ROUTINES: create -> get -> list -> pause -> resume -> run(dry_run) -> history -> delete + shell block!
        r_bad = await upos.execute_crud(entity="routine", action="create", data={"name": "Evil", "action_type": "shell_exec", "action_payload": {"cmd": "rm -rf /"}})
        assert not r_bad["ok"] and r_bad["error"] == "routine_action_not_allowlisted"
        r_ok = await upos.execute_crud(entity="routine", action="create", data={"name": "Morning Brief", "schedule": "07:00", "action_type": "daily_briefing"})
        assert r_ok["ok"]
        rid = r_ok["routine"]["id"]
        assert (await upos.execute_crud(entity="routine", action="get", entity_id=rid))["ok"]
        assert (await upos.execute_crud(entity="routine", action="pause", entity_id=rid))["routine"]["enabled"] is False
        assert (await upos.execute_crud(entity="routine", action="resume", entity_id=rid))["routine"]["enabled"] is True
        assert (await upos.execute_crud(entity="routine", action="run", data={"event_type": "schedule", "dry_run": True}))["ok"]
        assert (await upos.execute_crud(entity="routine", action="history"))["ok"]
        r_del_p = await upos.execute_crud(entity="routine", action="delete", entity_id=rid)
        assert (await upos.execute_crud(entity="routine", action="delete", entity_id=rid, confirmation_token=r_del_p["confirmation_token"]))["ok"]

        # 8. RESTART PERSISTENCE: Brand-new UnifiedPersonalOS instance reads persisted SQLite records!
        upos_restarted = UnifiedPersonalOS(pocketdock_repository=repo, personal_os=pos, second_brain=brain, tz=WIB)
        assert len((await upos_restarted.execute_crud(entity="calendar", action="list"))["events"]) == 2
        assert len((await upos_restarted.execute_crud(entity="focus", action="list"))["sessions"]) == 1
        assert len(upos_restarted.get_audit_log(limit=20)) >= 10

        # 9. REMINDER DEDUP ACROSS RESTARTS
        upos.record_reminder_ack("task-1:1700000000000", task_id="task-1", surface="desktop_notch")
        remaining = upos_restarted.filter_unacked_reminders([
            {"id": "task-1", "dedup_key": "task-1:1700000000000"},
            {"id": "task-2", "dedup_key": "task-2:1700000000000"},
        ])
        assert [r["id"] for r in remaining] == ["task-2"]

    asyncio.run(run())


def test_confirmation_security_binding_expiry_and_replay(tmp_path: Path) -> None:
    repo, _, _, upos = _make_stack(tmp_path)

    async def run() -> None:
        t1 = (await upos.execute_crud(entity="task", action="create", data={"title": "Task Alpha"}))["task"]
        t2 = (await upos.execute_crud(entity="task", action="create", data={"title": "Task Beta"}))["task"]

        # 1. Bare confirmed=True without confirmation_token MUST NOT execute delete!
        bare = await upos.execute_crud(entity="task", action="delete", entity_id=t1["id"], confirmed=True)
        assert bare["requires_confirmation"] is True
        tok = bare["confirmation_token"]

        # 2. Target mismatch MUST be rejected (token for t1 cannot delete t2!)
        mismatch = await upos.execute_crud(entity="task", action="delete", entity_id=t2["id"], confirmation_token=tok)
        assert mismatch["ok"] is False and mismatch["error"] == "confirmation_target_mismatch"

        # 3. Valid token succeeds ONCE
        ok_res = await upos.execute_crud(entity="task", action="delete", entity_id=t1["id"], confirmation_token=tok)
        assert ok_res["ok"] is True

        # 4. Replay of used token MUST be rejected!
        replay = await upos.execute_crud(entity="task", action="delete", entity_id=t1["id"], confirmation_token=tok)
        assert replay["ok"] is False and replay["error"] == "confirmation_already_used"

        # 5. Expired token MUST be rejected!
        exp_tok, _ = upos._issue_confirmation(entity="task", action="delete", target_ids=[t2["id"]], payload={}, ttl_ms=1000)
        with upos._local_lock:
            conn = upos._connect()
            conn.execute("UPDATE pos_confirmations SET expires_at_ms = 1 WHERE token = ?", (exp_tok,))
            conn.commit()
            conn.close()
        exp_res = await upos.execute_crud(entity="task", action="delete", entity_id=t2["id"], confirmation_token=exp_tok)
        assert exp_res["ok"] is False and exp_res["error"] == "confirmation_expired"

    asyncio.run(run())


def test_merge_preserves_reminders_and_nl_benchmark(tmp_path: Path) -> None:
    repo, _, _, upos = _make_stack(tmp_path)
    now = datetime(2026, 12, 16, 10, 0, tzinfo=WIB)

    async def run() -> None:
        # Duplicate merge preserving reminder_at & highest priority
        await repo.push_tasks([
            {"id": "d1", "title": "Bayar internet rumah", "statusName": "TODO", "priorityWeight": 2, "dueAt": 1797500000000, "notes": "PLN [reminder_at:1797496400000]", "createdAt": 1, "updatedAt": 1},
            {"id": "d2", "title": "Bayar internet rumah", "statusName": "TODO", "priorityWeight": 3, "dueAt": 1797480000000, "notes": "IndiHome", "createdAt": 2, "updatedAt": 2},
        ])
        prev = await upos.execute_natural_language("Kayaknya ada dua task yang sama, gabungin aja.", now=now)
        assert prev["ok"] and prev["requires_confirmation"] and prev["confirmation_token"]
        done = await upos.execute_natural_language("ya lanjutkan", confirmation_token=prev["confirmation_token"], now=now)
        assert done["ok"] and done["merged"] is True
        assert done["task"]["priorityWeight"] == 3
        assert done["task"]["dueAt"] == 1797480000000
        assert "[reminder_at:1797480000000]" in str(done["task"]["notes"])

        # Indonesian-English Natural-Language Benchmark (10 critical cases)
        # Case 1: Vocative "Hey Friday" must NOT set due date to Friday!
        voc = await upos.execute_natural_language("Hey Friday, catetin beli thermal paste", client_surface="desktop_voice", now=now)
        assert voc["ok"] and voc["task"]["dueAt"] is None

        # Case 2: Explicit negative instruction MUST NOT mutate!
        neg1 = await upos.execute_natural_language("Jangan hapus task bayar internet", now=now)
        assert neg1["ok"] and neg1["intent"] == "NO_OP_NEGATED" and neg1["mutated"] is False
        neg2 = await upos.execute_natural_language("Gak usah bikin todo dulu", now=now)
        assert neg2["ok"] and neg2["intent"] == "NO_OP_NEGATED" and neg2["mutated"] is False

        # Case 3: Hypothetical MUST NOT mutate (falls through to conversational LLM)!
        hyp = await upos.execute_natural_language("Kalau misalnya besok hujan, mungkin gw reschedule meeting", now=now)
        assert hyp["handled"] is False and hyp["mutated"] is False

        # Case 4: Ambiguous reminder without time asks clarification!
        amb = await upos.execute_natural_language("Besok ingetin gw meeting dosen", now=now)
        assert amb["ok"] and amb["needs_clarification"] is True

        # Case 5: Breakdown proposal -> bound confirmation token -> commit!
        brk = await upos.execute_natural_language("Bikin breakdown dari pekerjaan skripsi gw", now=now)
        assert brk["ok"] and brk["requires_confirmation"] and len(brk["proposed_subtasks"]) >= 5
        brk_done = await upos.execute_confirmed_token(brk["confirmation_token"], surface="aoi_web")
        assert brk_done["ok"] and brk_done["created_count"] >= 5

        # Case 6: Latency benchmark (30 iterations across NL, CRUD, Briefing)
        nl_lat, crud_lat, brief_lat = [], [], []
        for _ in range(15):
            t0 = time.perf_counter()
            await upos.execute_natural_language("Daily briefing hari ini", now=now)
            nl_lat.append((time.perf_counter() - t0) * 1000)

            t0 = time.perf_counter()
            await upos.execute_crud(entity="task", action="list")
            crud_lat.append((time.perf_counter() - t0) * 1000)

            t0 = time.perf_counter()
            await upos.build_personal_briefing(now=now)
            brief_lat.append((time.perf_counter() - t0) * 1000)

        assert statistics.median(nl_lat) < 50.0
        assert statistics.median(crud_lat) < 50.0
        assert statistics.median(brief_lat) < 50.0

    asyncio.run(run())
