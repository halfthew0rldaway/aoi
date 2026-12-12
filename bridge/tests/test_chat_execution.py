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


def test_tool_result_ledger_reuses_success_and_coalesces_inflight() -> None:
    from chat_execution import ToolPolicy, ToolResultLedger

    async def scenario() -> None:
        ledger = ToolResultLedger()
        policy = ToolPolicy(
            cache_success=True,
            retry_transient_once=True,
            poll=False,
            refresh_argument=None,
            mutation=False,
            idempotent=True,
        )
        started = asyncio.Event()
        release = asyncio.Event()
        calls = 0

        async def execute() -> str:
            nonlocal calls
            calls += 1
            started.set()
            await release.wait()
            return json.dumps({"ok": True, "result": "fresh"})

        first = asyncio.create_task(ledger.run("web_search", {"query": "weather"}, execute, policy))
        await started.wait()
        second = asyncio.create_task(ledger.run("web_search", {"query": "weather"}, execute, policy))
        await asyncio.sleep(0)
        release.set()
        first_result, second_result = await asyncio.gather(first, second)
        cached_result = await ledger.run("web_search", {"query": "weather"}, execute, policy)

        assert first_result == second_result == cached_result
        assert json.loads(cached_result) == {"ok": True, "result": "fresh"}
        assert calls == 1

    asyncio.run(scenario())


def test_weather_read_result_ledger_reuses_results_and_respects_refresh() -> None:
    from chat_execution import ToolResultLedger, tool_policy_for

    async def scenario() -> None:
        ledger = ToolResultLedger()
        calls = 0

        async def fails_once() -> str:
            nonlocal calls
            calls += 1
            return json.dumps({"ok": False, "status": "unavailable"})

        arguments = {"location": "Pekayon"}
        policy = tool_policy_for("check_commute_weather", arguments)
        assert policy.cache_success is True
        assert policy.refresh_argument == "refresh"
        first = await ledger.run("check_commute_weather", arguments, fails_once, policy)
        duplicate = await ledger.run("check_commute_weather", arguments, fails_once, policy)
        assert json.loads(first)["ok"] is False
        assert duplicate == first
        assert calls == 1

        success_calls = 0

        async def succeeds() -> str:
            nonlocal success_calls
            success_calls += 1
            return json.dumps({"ok": True, "status": "ok"})

        await ledger.run("check_commute_weather", {"location": "Waluya"}, succeeds, policy)
        await ledger.run("check_commute_weather", {"location": "Waluya"}, succeeds, policy)
        assert success_calls == 1

        forced_arguments = {"location": "Pekayon", "refresh": True}
        forced_policy = tool_policy_for("check_commute_weather", forced_arguments)
        await ledger.run("check_commute_weather", forced_arguments, succeeds, forced_policy)
        await ledger.run("check_commute_weather", forced_arguments, succeeds, forced_policy)
        assert success_calls == 3

    asyncio.run(scenario())


def test_tool_result_ledger_retries_only_retryable_read_once() -> None:
    from chat_execution import ToolPolicy, ToolResultLedger

    policy = ToolPolicy(
        cache_success=True,
        retry_transient_once=True,
        poll=False,
        refresh_argument=None,
        mutation=False,
        idempotent=True,
    )

    async def run_case(responses: list[str]) -> tuple[str, int]:
        ledger = ToolResultLedger()
        attempts = 0

        async def execute() -> str:
            nonlocal attempts
            response = responses[min(attempts, len(responses) - 1)]
            attempts += 1
            return response

        result = await ledger.run("fetch_webpage", {"url": "https://example.test"}, execute, policy)
        return result, attempts

    retryable_failures = [
        json.dumps({"ok": False, "error": "upstream timeout", "retryable": True}),
        json.dumps({"ok": False, "error": "upstream unavailable", "status_code": 503, "retryable": True}),
        json.dumps({"ok": False, "error": "rate limited", "status_code": 429, "retryable": True}),
    ]

    async def retryable_cases() -> None:
        for failure in retryable_failures:
            result, attempts = await run_case([failure, json.dumps({"ok": True, "text": "recovered"})])
            assert attempts == 2
            assert json.loads(result) == {"ok": True, "text": "recovered"}

        final_failure, attempts = await run_case([retryable_failures[0]])
        assert attempts == 2
        assert json.loads(final_failure)["retryable"] is True

        permanent_results = [
            json.dumps({"ok": False, "blocked": True, "error": "SSRF blocked"}),
            json.dumps({"ok": False, "status_code": 404, "error": "not found"}),
            json.dumps({"ok": False, "error": "validation failed"}),
            json.dumps({"ok": False, "status_code": 503, "error": "not declared retryable"}),
        ]
        for failure in permanent_results:
            result, attempts = await run_case([failure, json.dumps({"ok": True})])
            assert attempts == 1
            assert result == failure

        ledger = ToolResultLedger()
        calls = 0

        async def blocked_then_success() -> str:
            nonlocal calls
            calls += 1
            return json.dumps({"ok": False, "blocked": True, "error": "SSRF blocked"}) if calls == 1 else json.dumps({"ok": True})

        first_blocked = await ledger.run(
            "fetch_webpage",
            {"url": "https://blocked.example"},
            blocked_then_success,
            policy,
        )
        next_attempt = await ledger.run(
            "fetch_webpage",
            {"url": "https://blocked.example"},
            blocked_then_success,
            policy,
        )
        assert json.loads(first_blocked)["blocked"] is True
        assert next_attempt == first_blocked
        assert calls == 1

    asyncio.run(retryable_cases())


def test_poll_refresh_and_mutation_policies_are_distinct() -> None:
    from chat_execution import ToolResultLedger, tool_policy_for

    async def scenario() -> None:
        ledger = ToolResultLedger()

        fetch_policy = tool_policy_for("fetch_webpage", {"url": "https://example.test"})
        assert fetch_policy.cache_success is True
        assert fetch_policy.refresh_argument == "force_refresh"
        assert fetch_policy.mutation is False

        calls = 0

        async def fetch() -> str:
            nonlocal calls
            calls += 1
            return json.dumps({"ok": True, "fetch": calls})

        regular = await ledger.run("fetch_webpage", {"url": "https://example.test"}, fetch, fetch_policy)
        refreshed_policy = tool_policy_for("fetch_webpage", {"url": "https://example.test", "force_refresh": True})
        refreshed = await ledger.run(
            "fetch_webpage",
            {"url": "https://example.test", "force_refresh": True},
            fetch,
            refreshed_policy,
        )
        regular_again = await ledger.run("fetch_webpage", {"url": "https://example.test"}, fetch, fetch_policy)
        refreshed_again = await ledger.run(
            "fetch_webpage",
            {"url": "https://example.test", "force_refresh": True},
            fetch,
            refreshed_policy,
        )
        assert [json.loads(value)["fetch"] for value in (regular, refreshed, regular_again, refreshed_again)] == [1, 2, 1, 3]

        poll_policy = tool_policy_for("get_research_session", {"session_id": "untrusted-model-value"})
        assert poll_policy.poll is True
        assert poll_policy.cache_success is False
        poll_calls = 0

        async def poll() -> str:
            nonlocal poll_calls
            poll_calls += 1
            return json.dumps({"ok": True, "poll": poll_calls})

        first_poll = await ledger.run("get_research_session", {}, poll, poll_policy)
        second_poll = await ledger.run("get_research_session", {}, poll, poll_policy)
        assert json.loads(first_poll)["poll"] == 1
        assert json.loads(second_poll)["poll"] == 2
        assert poll_calls == 2

        mutation_policy = tool_policy_for("deliver_artifact", {"artifact_id": "art-1"})
        assert mutation_policy.mutation is True
        assert mutation_policy.cache_success is False
        mutation_calls = 0

        async def mutate() -> str:
            nonlocal mutation_calls
            mutation_calls += 1
            return json.dumps({"ok": True, "delivery": mutation_calls})

        first_delivery = await ledger.run("deliver_artifact", {"artifact_id": "art-1"}, mutate, mutation_policy)
        duplicate_delivery = await ledger.run("deliver_artifact", {"artifact_id": "art-1"}, mutate, mutation_policy)
        assert first_delivery == duplicate_delivery
        assert mutation_calls == 1

        unknown_policy = tool_policy_for("unregistered_tool", {})
        assert unknown_policy.mutation is True
        assert unknown_policy.retry_transient_once is False
        unknown_calls = 0

        async def unknown_mutation() -> str:
            nonlocal unknown_calls
            unknown_calls += 1
            return json.dumps({"ok": False, "retryable": True, "error": "uncertain result"})

        unknown_first = await ledger.run("unregistered_tool", {}, unknown_mutation, unknown_policy)
        unknown_duplicate = await ledger.run("unregistered_tool", {}, unknown_mutation, unknown_policy)
        assert unknown_first == unknown_duplicate
        assert unknown_calls == 1

    asyncio.run(scenario())


def test_research_session_tool_uses_injected_session_not_model_argument(tmp_path, monkeypatch) -> None:
    import friday_tools
    from snapshot_store import SnapshotStore
    from web_intelligence import WebIntelligenceEngine

    requested_sessions: list[str] = []

    def get_session(_engine, session_id: str):
        requested_sessions.append(session_id)
        return {"id": session_id, "status": "running"}

    monkeypatch.setattr(WebIntelligenceEngine, "get_research_session", get_session)
    store = SnapshotStore(workspace_dir=tmp_path, live_mode=False)

    result = asyncio.run(
        friday_tools.execute_friday_tool(
            "get_research_session",
            {"session_id": "attacker-selected-session"},
            store,
            research_session_id="server-current-turn",
        )
    )

    assert requested_sessions == ["server-current-turn"]
    assert json.loads(result)["session"]["id"] == "server-current-turn"


def test_fetch_webpage_executor_passes_explicit_force_refresh(tmp_path, monkeypatch) -> None:
    import friday_tools
    from snapshot_store import SnapshotStore
    import web_intelligence
    from web_intelligence import WebIntelligenceEngine

    captured: dict[str, object] = {}

    async def fetch_url(_engine, url: str, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return {"ok": True, "url": url, "source_status": "live"}

    monkeypatch.setattr(friday_tools, "_is_test_or_disabled", lambda: False)
    monkeypatch.setattr(web_intelligence, "validate_public_url", lambda url: (True, url))
    monkeypatch.setattr(WebIntelligenceEngine, "fetch_url", fetch_url)
    store = SnapshotStore(workspace_dir=tmp_path, live_mode=False)

    result = asyncio.run(
        friday_tools.execute_friday_tool(
            "fetch_webpage",
            {"url": "https://example.test/page", "force_refresh": True},
            store,
            research_session_id="server-current-turn",
        )
    )

    assert json.loads(result)["ok"] is True
    assert captured["force_refresh"] is True
    assert captured["research_session_id"] == "server-current-turn"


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


def test_output_reservations_are_reconciled_to_the_matching_request() -> None:
    from chat_execution import ExecutionBudget, TurnLimits

    budget = ExecutionBudget(
        limits=TurnLimits(max_model_calls=3, max_output_tokens=900, max_seconds=30),
        started_at=time.monotonic(),
    )
    assert budget.reserve_call("tool")
    first = budget.new_request_id()
    assert budget.reserve_output_tokens("same-model", 300, request_id=first) == 300

    assert budget.reserve_call("tool")
    second = budget.new_request_id()
    assert budget.reserve_output_tokens("same-model", 10, request_id=second) == 10
    budget.observe_usage(
        "same-model",
        {"completion_tokens": 10, "phase": "tool"},
        request_id=second,
    )

    assert budget.remaining_output_tokens() == 590
    assert budget.reserve_call("synthesis")
    final_request = budget.new_request_id()
    assert budget.reserve_output_tokens("same-model", request_id=final_request) == 590


def test_terminal_failure_of_cacheable_read_is_retained_for_same_turn() -> None:
    from chat_execution import ToolResultLedger, tool_policy_for

    async def scenario() -> None:
        ledger = ToolResultLedger()
        policy = tool_policy_for("fetch_webpage", {"url": "https://example.test/page"})
        attempts = 0

        async def fail_retryably() -> str:
            nonlocal attempts
            attempts += 1
            return json.dumps({"ok": False, "retryable": True, "error": "upstream unavailable"})

        first = await ledger.run("fetch_webpage", {"url": "https://example.test/page"}, fail_retryably, policy)
        duplicate = await ledger.run("fetch_webpage", {"url": "https://example.test/page"}, fail_retryably, policy)

        assert first == duplicate
        assert attempts == 2

    asyncio.run(scenario())


def test_output_tokens_are_not_reported_as_zero_when_provider_omits_them() -> None:
    from chat_execution import ExecutionBudget, TurnLimits

    budget = ExecutionBudget(limits=TurnLimits(), started_at=time.monotonic())
    budget.observe_usage("model-a", {"prompt_tokens": 20})

    report = budget.usage_report()

    assert "output_tokens_used" not in report


def test_usage_model_rounds_counts_responses_not_reserved_model_calls() -> None:
    from chat_execution import ExecutionBudget, TurnLimits

    budget = ExecutionBudget(limits=TurnLimits(), started_at=time.monotonic())
    assert budget.reserve_call("tool")
    budget.observe_usage("model-a", {"prompt_tokens": 50, "completion_tokens": 12, "phase": "tool"})
    assert budget.reserve_call("tool")
    budget.observe_usage(
        "nested-tool-model",
        {"prompt_tokens": 20, "completion_tokens": 5, "phase": "tool", "call_kind": "nested_tool"},
    )
    assert budget.reserve_call("synthesis")
    budget.observe_usage("model-b", {"prompt_tokens": 60, "completion_tokens": 10, "phase": "synthesis"})

    report = budget.usage_report()

    assert report["model_calls"] == 3
    assert report["model_rounds"] == 2


def test_output_budget_report_exposes_adapters_without_enforced_token_caps() -> None:
    from chat_execution import ExecutionBudget, TurnLimits

    budget = ExecutionBudget(limits=TurnLimits(), started_at=time.monotonic())
    budget.note_output_limit_unenforced("openclaw_cli")

    report = budget.usage_report()

    assert report["output_token_limit_enforced"] is False
    assert report["output_token_limit_unenforced_adapters"] == ["openclaw_cli"]


def test_stream_deadline_stops_a_provider_that_keeps_emitting_chunks() -> None:
    from chat_execution import ExecutionBudget, TurnLimits, iter_with_deadline

    async def scenario() -> None:
        budget = ExecutionBudget(
            limits=TurnLimits(max_seconds=15),
            started_at=time.monotonic() - 14.85,
        )
        received: list[str] = []

        async def provider_stream():
            yield "first"
            await asyncio.sleep(0.25)
            yield "second"

        with pytest.raises(asyncio.TimeoutError):
            async for chunk in iter_with_deadline(provider_stream(), budget):
                received.append(chunk)

        assert received == ["first"]

    asyncio.run(scenario())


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


def test_turn_limits_accepts_thinking_mode_bounds() -> None:
    from chat_execution import TurnLimits

    thinking = TurnLimits(max_model_calls=7, max_output_tokens=10240, max_seconds=220)
    assert thinking.max_model_calls == 7
    assert thinking.max_output_tokens == 10240
    assert thinking.max_seconds == 220

    maxed = TurnLimits(max_model_calls=8, max_output_tokens=12288, max_seconds=240)
    assert maxed.max_model_calls == 8
    assert maxed.max_output_tokens == 12288
    assert maxed.max_seconds == 240


def test_chat_stream_thinking_mode_resolves_execution_limits(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("fcntl")
    from fastapi.testclient import TestClient
    import friday_api

    captured_limits: list[Any] = []

    async def fake_stream_friday_chat(**kwargs: Any):
        captured_limits.append(kwargs.get("execution_limits"))
        yield ("meta", {"engine": "test", "model": "test-model", "response_mode": kwargs.get("response_mode")})
        yield ("delta", {"text": "Deep answer."})
        yield ("done", {"full_text": "Deep answer.", "engine": "test", "model": "test-model"})

    monkeypatch.setattr(friday_api, "stream_friday_chat", fake_stream_friday_chat)
    app = friday_api.create_app(workspace_dir=tmp_path, live_mode=False, api_token="test-token")
    client = TestClient(app)

    resp = client.post(
        "/api/chat/stream",
        headers={"Authorization": "Bearer test-token"},
        json={
            "messages": [{"role": "user", "content": "Analyze this deeply"}],
            "response_mode": "thinking",
        },
    )
    assert resp.status_code == 200
    assert "Deep answer." in resp.text
    assert len(captured_limits) == 1
    assert captured_limits[0].max_model_calls == 7
    assert captured_limits[0].max_output_tokens == 10240
    assert captured_limits[0].max_seconds == 220


def test_news_query_selects_intel_feed_node_tools() -> None:
    import friday_chat
    from friday_tools import FRIDAY_TOOL_SCHEMAS

    selected = friday_chat._select_tools_for_message(
        FRIDAY_TOOL_SCHEMAS,
        "ada berita apa hari ini",
        False,
    )
    names = {t.get("function", {}).get("name") for t in selected}
    assert "list_intel_nodes" in names
    assert "get_intel_timeline" in names
    assert "query_intel_nodes" in names
    assert "web_search" in names
