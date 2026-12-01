"""Provider wiring must never invent a failure or discard a real tool exchange.

Two production bugs share one shape: the code reported something it had not observed.

- The pairing sweep only accepted tool results *immediately* adjacent to their calls, so
  a notice inserted between them made a fully answered group look orphaned. Real tool
  calls were retired while their results stayed behind, silently discarding the evidence
  the answer was built on.
- A tier that was skipped for lack of budget still reported a failure, and because it ran
  after the direct tier it overwrote that tier's truthful error. The user was told
  "OpenClaw model-call limit reached" about a provider that was never called.
"""

from __future__ import annotations

import pytest

from chat_execution import ExecutionBudget, TurnLimits
from friday_chat import _drop_unanswered_tool_calls, _missing_tool_results


def _assistant(*call_ids: str) -> dict:
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {"id": call_id, "type": "function", "function": {"name": "web_search", "arguments": "{}"}}
            for call_id in call_ids
        ],
    }


def _result(call_id: str) -> dict:
    return {"role": "tool", "tool_call_id": call_id, "content": "{}"}


def test_interleaved_notice_does_not_orphan_answered_calls() -> None:
    """A system notice between the calls and their results must not count as a gap."""
    messages = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "buka situsnya"},
        _assistant("a", "b"),
        {"role": "system", "content": "TOOL BUDGET REACHED"},
        _result("a"),
        _result("b"),
        {"role": "user", "content": "evidence"},
    ]
    before = [dict(message) for message in messages]

    assert _drop_unanswered_tool_calls(messages) == []
    assert messages == before


def test_genuinely_unanswered_call_is_still_retired() -> None:
    messages = [
        {"role": "user", "content": "hi"},
        _assistant("a", "b"),
        {"role": "system", "content": "notice"},
        _result("a"),
        {"role": "user", "content": "evidence"},
    ]
    assert _drop_unanswered_tool_calls(messages) == ["b"]
    assert [call["id"] for call in messages[1]["tool_calls"]] == ["a"]


def test_results_are_only_matched_inside_their_own_turn() -> None:
    """A result belonging to a later turn must not satisfy an earlier call."""
    messages = [
        {"role": "user", "content": "first"},
        _assistant("a"),
        {"role": "user", "content": "second"},
        _assistant("b"),
        _result("b"),
    ]
    assert _drop_unanswered_tool_calls(messages) == ["a"]
    assert _missing_tool_results(messages) == []


def test_last_call_is_reserved_for_the_answer() -> None:
    budget = ExecutionBudget(limits=TurnLimits(max_model_calls=2))
    assert budget.reserve_call("tool") is True
    # One call left: a tool round may not take it, so the answer still has a call.
    assert budget.refusal_reason("tool") == "only the final answer call remained"
    assert budget.reserve_call("tool") is False
    assert budget.reserve_call("synthesis") is True
    assert budget.refusal_reason("synthesis") == "all model calls for this turn were used"


def test_refusal_names_the_real_limit() -> None:
    budget = ExecutionBudget(limits=TurnLimits(max_seconds=15), started_at=-10_000.0)
    assert budget.refusal_reason("synthesis") == "the turn ran out of time"


def test_refusal_reports_no_reason_when_a_call_is_available() -> None:
    budget = ExecutionBudget(limits=TurnLimits())
    assert budget.refusal_reason("synthesis") is None
    assert budget.reserve_call("synthesis") is True


def test_a_skipped_tier_does_not_report_a_failure(tmp_path, monkeypatch) -> None:
    """With no budget left, Tier 2 must stay silent rather than blame itself."""
    import asyncio
    import json

    import friday_chat
    from snapshot_store import SnapshotStore

    async def gateway_is_up():
        return True, "http://127.0.0.1:18789", "/usr/bin/openclaw"

    async def must_not_run(**_kwargs):
        raise AssertionError("OpenClaw was invoked without any remaining budget")

    monkeypatch.setattr(friday_chat, "probe_openclaw_gateway", gateway_is_up)
    monkeypatch.setattr(friday_chat, "run_openclaw_agent_turn", must_not_run)
    monkeypatch.setattr(friday_chat, "probe_ollama", lambda: asyncio.sleep(0, result=(False, [])))
    monkeypatch.setattr(friday_chat, "resolve_provider_config", lambda *_a, **_k: {"configured": False})
    monkeypatch.setattr(
        friday_chat,
        "_build_system_prompt",
        lambda **_k: ("system", {"recall_count": 0, "recalled_rules": [], "recalled_edges": []}),
    )

    exhausted = ExecutionBudget(limits=TurnLimits(max_model_calls=1))
    assert exhausted.reserve_call("synthesis") is True
    assert exhausted.refusal_reason("synthesis") == "all model calls for this turn were used"

    async def run():
        return [
            event
            async for event in friday_chat.stream_friday_chat(
                SnapshotStore(workspace_dir=tmp_path, live_mode=False),
                [{"role": "user", "content": "halo"}],
                include_memory=False,
                include_pulse=False,
                include_graph=False,
                include_tasks=False,
                conversation_id="t",
                session_id="t",
                execution_budget=exhausted,
            )
        ]

    events = asyncio.run(run())
    meta = next(payload for name, payload in events if name == "meta")
    assert meta["engine"] == "local_brain"
    assert "openclaw" not in json.dumps(meta).lower()
    assert "model-call limit" not in json.dumps(meta).lower()


def test_collected_evidence_beats_the_offline_apology(tmp_path, monkeypatch) -> None:
    """With sources in hand and no provider left, answer from them.

    Every live tier can be spent by the time a research turn is ready to write. Falling
    through to the offline brain then claims nothing is reachable while the turn is
    holding the pages it already read, and tells the user to try another provider.
    """
    import asyncio
    import json

    import friday_chat
    import research_context as research_context_module

    class PrefilledResearchContext(research_context_module.ResearchContext):
        """Starts the turn with one page already read, as a tool round would leave it."""

        def __init__(self) -> None:
            super().__init__()
            self.add_tool_result(
                "browse_page",
                json.dumps(
                    {
                        "ok": True,
                        "url": "https://sumopod.com/pricing",
                        "title": "SumoPod Pricing",
                        "text": "Paket mulai Rp 10.000 dengan akses model DeepSeek dan GPT.",
                    }
                ),
            )

    async def no_gateway():
        return False, "", None

    async def no_ollama():
        return False, []

    class _DeadRouter:
        """Every provider call fails, so the turn never spends a call on an answer."""

        class _Failure:
            status_code = 503

            def __init__(self) -> None:
                self._body = json.dumps({"error": {"message": "upstream unavailable"}}).encode()

            async def aread(self) -> bytes:
                return self._body

            async def aiter_lines(self):
                for line in ():
                    yield line

        class _Ctx:
            async def __aenter__(self):
                return _DeadRouter._Failure()

            async def __aexit__(self, *_exc) -> None:
                return None

        def stream(self, *_args, **_kwargs):
            return _DeadRouter._Ctx()

        async def send(self, request, **_kwargs):
            import httpx

            response = httpx.Response(503, json={"error": {"message": "upstream unavailable"}})
            response.request = request
            return response

        async def aclose(self) -> None:
            return None

    monkeypatch.setattr(friday_chat.httpx, "AsyncClient", lambda **_k: _DeadRouter())
    monkeypatch.setattr(friday_chat, "ResearchContext", PrefilledResearchContext)
    monkeypatch.setattr(friday_chat, "probe_openclaw_gateway", no_gateway)
    monkeypatch.setattr(friday_chat, "probe_ollama", no_ollama)
    monkeypatch.setattr(
        friday_chat,
        "resolve_provider_config",
        lambda *_a, **_k: {
            "configured": True,
            "source": "test",
            "base_url": "https://router.test/v1",
            "api_key": "test-key",
            "models": ["deepseek-v4.1-flash:fast"],
        },
    )
    monkeypatch.setattr(
        friday_chat,
        "_build_system_prompt",
        lambda **_k: ("system", {"recall_count": 0, "recalled_rules": [], "recalled_edges": []}),
    )

    async def run():
        return [
            event
            async for event in friday_chat.stream_friday_chat(
                friday_chat.SnapshotStore(workspace_dir=tmp_path, live_mode=False),
                [{"role": "user", "content": "harga SumoPod berapa?"}],
                include_memory=False,
                include_pulse=False,
                include_graph=False,
                include_tasks=False,
                conversation_id="ev",
                session_id="ev",
            )
        ]

    events = asyncio.run(run())
    meta = next(payload for name, payload in events if name == "meta")
    done = next(payload for name, payload in events if name == "done")

    assert meta["engine"] == "evidence_summary"
    assert done["fallback"] is False
    assert "Rp 10.000" in done["full_text"]
    assert "sumopod.com/pricing" in done["full_text"]
