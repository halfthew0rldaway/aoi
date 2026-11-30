from __future__ import annotations

import asyncio
import json
import time

import httpx
import pytest


def test_execution_budget_reserves_synthesis_and_honors_limits() -> None:
    from chat_execution import ExecutionBudget, TurnLimits

    limits = TurnLimits(max_model_calls=2, max_output_tokens=512, max_seconds=15)
    budget = ExecutionBudget(limits=limits, started_at=time.monotonic())

    assert budget.reserve_call("tool") is True
    assert budget.reserve_call("tool") is False
    assert budget.remaining_output_tokens() == 512
    assert budget.remaining_seconds() > 0
    budget.observe_usage(
        "provider-a",
        {"phase": "tool", "status": "failed", "prompt_tokens": 120, "completion_tokens": 64},
    )
    assert budget.remaining_output_tokens() == 448
    assert budget.reserve_call("synthesis") is True
    assert budget.reserve_call("synthesis") is False
    assert budget.remaining_output_tokens() >= 0

    progress_budget = ExecutionBudget(limits=TurnLimits(), started_at=time.monotonic())
    args = {
        "task_complete": False,
        "unresolved": True,
        "evidence_gap": True,
        "progress_signature": "search:source-1",
        "error": False,
    }
    assert progress_budget.should_continue(**args) is True
    assert progress_budget.should_continue(**args) is True
    assert progress_budget.should_continue(**args) is False
    assert progress_budget.should_continue(**{**args, "resource_denied": True}) is False
    assert progress_budget.reserve_call("synthesis") is False

    expired = ExecutionBudget(limits=limits, started_at=time.monotonic() - 16)
    assert expired.remaining_seconds() == 0
    assert expired.reserve_call("synthesis") is False

    errors = ExecutionBudget(limits=TurnLimits(), started_at=time.monotonic())
    error_args = {
        "task_complete": False,
        "unresolved": False,
        "evidence_gap": False,
        "progress_signature": None,
        "error": True,
    }
    assert errors.should_continue(**error_args) is True
    assert errors.should_continue(**error_args) is False
    assert errors.reserve_call("synthesis") is False

    call_cap = ExecutionBudget(limits=TurnLimits(), started_at=time.monotonic())
    assert all(call_cap.reserve_call("tool") for _ in range(4))
    assert call_cap.reserve_call("tool") is False
    assert call_cap.reserve_call("synthesis") is True
    assert call_cap.reserve_call("synthesis") is False
    assert call_cap.calls_used == 5


def test_usage_report_includes_failed_candidate_and_nested_tool_calls() -> None:
    from chat_execution import ExecutionBudget, TurnLimits

    budget = ExecutionBudget(limits=TurnLimits(), started_at=time.monotonic())
    assert budget.reserve_call("tool") is True
    budget.observe_usage(
        "router/model-a",
        {
            "phase": "tool",
            "status": "failed_candidate",
            "prompt_tokens": 110,
            "completion_tokens": 20,
            "total_tokens": 130,
        },
    )
    assert budget.reserve_call("tool") is True
    budget.observe_usage(
        "nested/model",
        {
            "phase": "tool",
            "call_kind": "nested_tool",
            "prompt_tokens": 40,
            "completion_tokens": 10,
            "total_tokens": 50,
        },
    )
    assert budget.reserve_call("synthesis") is True
    budget.observe_usage(
        "router/model-b",
        {
            "phase": "synthesis",
            "status": "success",
            "prompt_tokens": 150,
            "completion_tokens": 30,
            "total_tokens": 180,
        },
    )
    budget.set_composition_counters(
        {"message_chars": 12_345, "tool_result_chars": 2_345, "repeated_source_count": 2}
    )

    report = budget.usage_report()

    assert report["model_calls"] == 3
    assert report["prompt_tokens"] == 300
    assert report["completion_tokens"] == 60
    assert report["total_tokens"] == 360
    assert len(report["per_round"]) == 3
    assert report["per_round"][0]["status"] == "failed_candidate"
    assert report["per_round"][1]["call_kind"] == "nested_tool"
    assert report["cost_usd"] is None
    assert report["cost_status"] == "unavailable"
    assert report["message_chars"] == 12_345
    assert report["tool_result_chars"] == 2_345
    assert report["repeated_source_count"] == 2
    assert all(value >= 0 for value in (report["prompt_tokens"], report["completion_tokens"], report["total_tokens"]))


def test_one_call_limit_omits_tools_caps_output_and_emits_usage(tmp_path, monkeypatch) -> None:
    import friday_chat
    from snapshot_store import SnapshotStore
    from chat_execution import TurnLimits

    requests: list[dict[str, object]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        body = (
            'data: {"choices":[{"delta":{"content":"Ready."}}]}\n\n'
            'data: {"choices":[],"usage":{"prompt_tokens":30,"completion_tokens":4,"total_tokens":34}}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(
        friday_chat,
        "resolve_provider_config",
        lambda *_args, **_kwargs: {
            "configured": True,
            "base_url": "https://provider.test/v1",
            "api_key": "test-token",
            "models": ["test-model"],
        },
    )
    monkeypatch.setattr(friday_chat, "_prioritize_models", lambda *_args, **_kwargs: ["test-model"])
    monkeypatch.setattr(friday_chat, "_get_pooled_llm_client", lambda: client)
    monkeypatch.setattr(
        friday_chat,
        "_build_system_prompt",
        lambda **_kwargs: ("system", {"recall_count": 0, "recalled_rules": [], "recalled_edges": []}),
    )
    monkeypatch.setattr(friday_chat, "probe_openclaw_gateway", lambda: asyncio.sleep(0, result=(False, "", None)))
    monkeypatch.setattr(friday_chat, "probe_ollama", lambda: asyncio.sleep(0, result=(False, [])))
    store = SnapshotStore(workspace_dir=tmp_path, live_mode=False)

    async def collect():
        return [
            event
            async for event in friday_chat.stream_friday_chat(
                store,
                [{"role": "user", "content": "Search the web for current rainfall warnings"}],
                include_memory=False,
                include_pulse=False,
                include_graph=False,
                include_tasks=False,
                execution_limits=TurnLimits(max_model_calls=1, max_output_tokens=256, max_seconds=15),
            )
        ]

    try:
        events = asyncio.run(collect())
    finally:
        asyncio.run(client.aclose())

    done = next(payload for name, payload in events if name == "done")
    assert len(requests) == 1
    assert "tools" not in requests[0]
    assert requests[0]["max_tokens"] == 256
    assert done["usage"]["model_calls"] == 1
    assert done["usage"]["cost_usd"] is None
    assert done["usage"]["per_round"][0]["completion_tokens"] == 4


def test_failed_provider_candidate_usage_is_kept_when_fallback_succeeds(tmp_path, monkeypatch) -> None:
    import friday_chat
    from snapshot_store import SnapshotStore

    requests: list[dict[str, object]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        requests.append(payload)
        if payload["model"] == "primary":
            body = (
                'data: {"choices":[],"usage":{"prompt_tokens":7,"completion_tokens":0,"total_tokens":7}}\n\n'
                "data: [DONE]\n\n"
            )
        else:
            body = (
                'data: {"choices":[{"delta":{"content":"Back online."}}]}\n\n'
                'data: {"choices":[],"usage":{"prompt_tokens":9,"completion_tokens":4,"total_tokens":13}}\n\n'
                "data: [DONE]\n\n"
            )
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(
        friday_chat,
        "resolve_provider_config",
        lambda *_args, **_kwargs: {
            "configured": True,
            "base_url": "https://provider.test/v1",
            "api_key": "test-token",
            "models": ["primary", "backup"],
        },
    )
    monkeypatch.setattr(friday_chat, "_prioritize_models", lambda *_args, **_kwargs: ["primary", "backup"])
    monkeypatch.setattr(friday_chat, "_get_pooled_llm_client", lambda: client)
    monkeypatch.setattr(
        friday_chat,
        "_build_system_prompt",
        lambda **_kwargs: ("system", {"recall_count": 0, "recalled_rules": [], "recalled_edges": []}),
    )
    store = SnapshotStore(workspace_dir=tmp_path, live_mode=False)

    async def collect():
        return [
            event
            async for event in friday_chat.stream_friday_chat(
                store,
                [{"role": "user", "content": "Give a short status"}],
                include_memory=False,
                include_pulse=False,
                include_graph=False,
                include_tasks=False,
            )
        ]

    try:
        events = asyncio.run(collect())
    finally:
        asyncio.run(client.aclose())

    done = next(payload for name, payload in events if name == "done")
    assert [request["model"] for request in requests] == ["primary", "backup"]
    assert done["usage"]["model_calls"] == 2
    assert [row["model"] for row in done["usage"]["per_round"]] == ["primary", "backup"]
    assert done["usage"]["per_round"][0]["status"] == "failed_candidate"
    assert done["usage"]["prompt_tokens"] == 16


def test_ollama_respects_single_call_limit_and_reports_eval_counts(tmp_path, monkeypatch) -> None:
    import friday_chat
    from chat_execution import TurnLimits
    from snapshot_store import SnapshotStore

    requests: list[dict[str, object]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        body = (
            '{"message":{"role":"assistant","content":"Local answer."},"done":false}\n'
            '{"message":{},"done":true,"prompt_eval_count":12,"eval_count":6}\n'
        )
        return httpx.Response(200, headers={"content-type": "application/x-ndjson"}, content=body)

    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(friday_chat, "resolve_provider_config", lambda *_args, **_kwargs: {"configured": False})
    monkeypatch.setattr(
        friday_chat,
        "_build_system_prompt",
        lambda **_kwargs: ("system", {"recall_count": 0, "recalled_rules": [], "recalled_edges": []}),
    )
    monkeypatch.setattr(friday_chat, "probe_openclaw_gateway", lambda: asyncio.sleep(0, result=(False, "", None)))
    monkeypatch.setattr(friday_chat, "probe_ollama", lambda: asyncio.sleep(0, result=(True, ["local-model"])))
    monkeypatch.setattr(friday_chat.httpx, "AsyncClient", lambda **_kwargs: client)
    store = SnapshotStore(workspace_dir=tmp_path, live_mode=False)

    async def collect():
        return [
            event
            async for event in friday_chat.stream_friday_chat(
                store,
                [{"role": "user", "content": "Search the web for current rainfall warnings"}],
                include_memory=False,
                include_pulse=False,
                include_graph=False,
                include_tasks=False,
                execution_limits=TurnLimits(max_model_calls=1, max_output_tokens=256, max_seconds=15),
            )
        ]

    try:
        events = asyncio.run(collect())
    finally:
        asyncio.run(client.aclose())

    done = next(payload for name, payload in events if name == "done")
    assert len(requests) == 1
    assert "tools" not in requests[0]
    assert requests[0]["options"]["num_predict"] == 256
    assert done["usage"]["model_calls"] == 1
    assert done["usage"]["prompt_tokens"] == 12
    assert done["usage"]["completion_tokens"] == 6


def test_ariaseta_nested_llm_call_reserves_and_reports_usage(monkeypatch: pytest.MonkeyPatch) -> None:
    import friday_chat
    import proactive_engine
    from chat_execution import ExecutionBudget, TurnLimits

    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(
        friday_chat,
        "resolve_provider_config",
        lambda: {
            "configured": True,
            "base_url": "https://provider.test/v1",
            "api_key": "test-token",
            "models": ["nested-model"],
        },
    )
    requests: list[dict[str, object]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "Nested research summary."}}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 12, "total_tokens": 92},
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(proactive_engine.httpx, "AsyncClient", lambda **_kwargs: client)
    budget = ExecutionBudget(limits=TurnLimits(), started_at=time.monotonic())

    async def run() -> str:
        return await proactive_engine._call_ariaseta_llm(
            "research analyst",
            "summarize sources",
            max_tokens=120,
            execution_budget=budget,
        )

    try:
        assert asyncio.run(run()) == "Nested research summary."
    finally:
        asyncio.run(client.aclose())

    report = budget.usage_report()
    assert len(requests) == 1
    assert requests[0]["max_tokens"] == 120
    assert report["model_calls"] == 1
    assert report["per_round"][0]["call_kind"] == "nested_tool"
    assert report["completion_tokens"] == 12


def test_attachment_vision_call_uses_shared_budget_and_usage(monkeypatch: pytest.MonkeyPatch) -> None:
    import friday_chat
    from chat_execution import ExecutionBudget, TurnLimits

    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(
        friday_chat,
        "resolve_provider_config",
        lambda *_args, **_kwargs: {
            "configured": True,
            "base_url": "https://provider.test/v1",
            "api_key": "test-token",
            "models": ["vision-model"],
        },
    )
    requests: list[dict[str, object]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "The image shows a chart."}}],
                "usage": {"prompt_tokens": 40, "completion_tokens": 18, "total_tokens": 58},
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(friday_chat.httpx, "AsyncClient", lambda **_kwargs: client)
    budget = ExecutionBudget(
        limits=TurnLimits(max_model_calls=2, max_output_tokens=256, max_seconds=15),
        started_at=time.monotonic(),
    )

    try:
        result = asyncio.run(
            friday_chat._inspect_inline_with_router(
                "image/png",
                "ZmFrZQ==",
                "chart.png",
                "Read the chart",
                execution_budget=budget,
            )
        )
    finally:
        asyncio.run(client.aclose())

    assert result == "The image shows a chart."
    assert requests[0]["max_tokens"] == 128
    report = budget.usage_report()
    assert report["model_calls"] == 1
    assert report["per_round"][0]["call_kind"] == "attachment_vision"
    assert report["completion_tokens"] == 18
