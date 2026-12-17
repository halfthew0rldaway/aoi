"""Phase C.1 — End-to-End Server-Side Execution Boundary Integration Tests.

Tests real `ToolResultLedger` + `tool_policy_for` + `UnifiedPersonalOS` + `PersonalOSEngine`
(real SQLite) across:
1. Duplicate tool-call coalescing (voice & chat mutations execute at most once).
2. Cancelled turn rejecting late tool calls while preserving already-committed results.
3. Uncertain persistence (lost ack / timeout) blocking blind retries until reconciled.
4. High-risk mutation confirmation-token enforcement and replay rejection through the ledger.
5. Independent concurrent execution vs dependent prerequisite rejection.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from chat_execution import ToolResultLedger, tool_policy_for
from personal_os import PersonalOSEngine
from unified_pos import UnifiedPersonalOS


class FakeRepo:
    def __init__(self) -> None:
        self.tasks: dict[str, dict] = {}

    async def list_tasks(self) -> dict:
        return {"source": "test", "tasks": list(self.tasks.values())}

    async def push_tasks(self, tasks: list[dict]) -> dict:
        for t in tasks:
            self.tasks[str(t["id"])] = dict(t)
        return {"ok": True}


def test_duplicate_mutation_coalesced_and_confirmation_enforced_e2e(tmp_path: Path) -> None:
    repo = FakeRepo()
    pos = PersonalOSEngine(tmp_path)
    upos = UnifiedPersonalOS(pocketdock_repository=repo, personal_os=pos)
    ledger = ToolResultLedger()

    async def run() -> None:
        exec_count = 0
        args = {"entity": "task", "action": "create", "data": {"title": "E2E Boundary Task"}}
        policy = tool_policy_for("manage_personal_os", args)
        assert policy.mutation is True

        async def _do_create() -> str:
            nonlocal exec_count
            exec_count += 1
            res = await upos.execute_crud(
                entity="task",
                action="create",
                data=args["data"],
                surface="desktop_voice",
            )
            return json.dumps(res)

        # Duplicate concurrent + sequential calls in same turn MUST execute ONLY ONCE!
        r1, r2 = await asyncio.gather(
            ledger.run("manage_personal_os", args, _do_create, policy),
            ledger.run("manage_personal_os", args, _do_create, policy),
        )
        r3 = await ledger.run("manage_personal_os", args, _do_create, policy)
        assert exec_count == 1
        assert r1 == r2 == r3
        created = json.loads(r1)
        tid = created["task"]["id"]
        assert ledger.get_status("manage_personal_os", args) == "committed"

        # High-risk delete through ledger requires bound confirmation token
        del_prev_args = {"entity": "task", "action": "delete", "entity_id": tid}
        prev_json = await ledger.run(
            "manage_personal_os",
            del_prev_args,
            lambda: upos.execute_crud(entity="task", action="delete", entity_id=tid).then if False else _call_crud(upos, entity="task", action="delete", entity_id=tid),
            tool_policy_for("manage_personal_os", del_prev_args),
        )
        prev = json.loads(prev_json)
        assert prev["requires_confirmation"] is True
        tok = prev["confirmation_token"]
        assert ledger.get_status("manage_personal_os", del_prev_args) == "awaiting_confirmation"

        # Confirm with bound token -> succeeds once
        del_ok_args = {"entity": "task", "action": "delete", "entity_id": tid, "confirmation_token": tok}
        del_ok = json.loads(
            await ledger.run(
                "manage_personal_os",
                del_ok_args,
                lambda: _call_crud(upos, entity="task", action="delete", entity_id=tid, confirmation_token=tok),
                tool_policy_for("manage_personal_os", del_ok_args),
            )
        )
        assert del_ok["ok"] is True

        # Reusing the same confirmation token on a fresh turn MUST be rejected by UnifiedPersonalOS!
        fresh_ledger = ToolResultLedger()
        replay = json.loads(
            await fresh_ledger.run(
                "manage_personal_os",
                del_ok_args,
                lambda: _call_crud(upos, entity="task", action="delete", entity_id=tid, confirmation_token=tok),
                tool_policy_for("manage_personal_os", del_ok_args),
            )
        )
        assert replay["ok"] is False and replay["error"] == "confirmation_already_used"

    asyncio.run(run())


async def _call_crud(upos: UnifiedPersonalOS, **kwargs) -> str:
    return json.dumps(await upos.execute_crud(**kwargs))


def test_cancelled_turn_rejects_late_tool_and_uncertain_persistence_blocks_blind_retry() -> None:
    ledger = ToolResultLedger()

    async def run() -> None:
        # 1. Uncertain persistence (lost ack) blocks blind retry until reconciled!
        calls = 0
        m_args = {"entity": "calendar", "action": "create", "data": {"title": "Sync"}}
        m_pol = tool_policy_for("manage_personal_os", m_args)

        async def _lost_ack() -> str:
            nonlocal calls
            calls += 1
            return json.dumps({"ok": False, "executed": True, "persisted": False, "error": "ack_timeout"})

        first = json.loads(await ledger.run("manage_personal_os", m_args, _lost_ack, m_pol))
        assert first["persisted"] is False
        assert ledger.get_status("manage_personal_os", m_args) == "uncertain_persistence"

        # Dependent action MUST be rejected while prerequisite is uncertain!
        dep_key = ledger.key_for("manage_personal_os", m_args)
        dep_res = json.loads(
            await ledger.run(
                "manage_personal_os",
                {"entity": "task", "action": "list"},
                _lost_ack,
                tool_policy_for("manage_personal_os", {"entity": "task", "action": "list"}),
                depends_on_keys=[dep_key],
            )
        )
        assert dep_res["ok"] is False and dep_res["rejected"] is True

        # Blind retry MUST NOT re-run _lost_ack!
        await ledger.run("manage_personal_os", m_args, _lost_ack, m_pol)
        assert calls == 1

        # Reconcile as committed -> unblocks dependent step without re-running m_args!
        assert ledger.reconcile("manage_personal_os", m_args, "committed") is True
        assert ledger.get_status("manage_personal_os", m_args) == "committed"

        # 2. Independent concurrent actions execute in parallel
        ran_order: list[str] = []

        async def _ind(tag: str) -> str:
            await asyncio.sleep(0.01)
            ran_order.append(tag)
            return json.dumps({"ok": True, "tag": tag})

        i1, i2 = await asyncio.gather(
            ledger.run("check_commute_weather", {"city": "Bekasi"}, lambda: _ind("a"), tool_policy_for("check_commute_weather", {"city": "Bekasi"})),
            ledger.run("check_commute_weather", {"city": "Jakarta"}, lambda: _ind("b"), tool_policy_for("check_commute_weather", {"city": "Jakarta"})),
        )
        assert json.loads(i1)["ok"] and json.loads(i2)["ok"] and len(ran_order) == 2

        # 3. Cancelled turn rejects late tool calls with 0 executions
        ledger.cancel("double_esc")
        late_ran = False

        async def _late() -> str:
            nonlocal late_ran
            late_ran = True
            return json.dumps({"ok": True})

        late_res = json.loads(await ledger.run("manage_personal_os", {"entity": "note", "action": "create"}, _late, m_pol))
        assert late_res["ok"] is False and late_res["cancelled"] is True
        assert late_ran is False

    asyncio.run(run())
