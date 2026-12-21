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
from friday_chat import (
    _drop_unanswered_tool_calls,
    _missing_tool_results,
    _requested_independent_reads,
    _select_tools_for_message,
)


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


def test_weather_today_selects_only_weather_tool() -> None:
    from friday_tools import FRIDAY_TOOL_SCHEMAS

    selected = _select_tools_for_message(FRIDAY_TOOL_SCHEMAS, "Cuaca hari ini di Cikarang", False)
    names = {(schema.get("function") or {}).get("name") for schema in selected}

    assert names == {"check_commute_weather"}
    assert _requested_independent_reads("Cuaca hari ini di Cikarang") == {"check_commute_weather"}


def test_weather_last_update_selects_required_cache_metadata_read() -> None:
    from friday_chat import _is_weather_metadata_query
    from friday_tools import FRIDAY_TOOL_SCHEMAS

    query = "Kapan terakhir lu update data cuaca?"
    selected = _select_tools_for_message(FRIDAY_TOOL_SCHEMAS, query, False)

    assert [schema["function"]["name"] for schema in selected] == ["check_commute_weather"]
    assert _is_weather_metadata_query(query)
    assert _requested_independent_reads(query) == {"check_commute_weather"}


def test_weather_warning_query_forces_bmkg_read_before_answer(tmp_path, monkeypatch) -> None:
    query = "Ada peringatan cuaca ekstrem BMKG di Jabodetabek hari ini?"
    requests, executed, _peak_active, done, arguments = _run_mixed_read_turn(
        tmp_path,
        monkeypatch,
        [["check_commute_weather"]],
        user_message=query,
    )

    assert requests[0].get("tool_choice") == "required"
    assert {schema["function"]["name"] for schema in requests[0]["tools"]} == {"check_commute_weather"}
    assert executed == ["check_commute_weather"]
    assert len(arguments) == 1
    assert arguments[0][0] == "check_commute_weather"
    arg_payload = dict(arguments[0][1])
    assert "_temporal_meta" in arg_payload
    arg_payload.pop("_temporal_meta", None)
    assert arg_payload == {"include_warnings": True, "location": "Indonesia", "provinces": ["Jabodetabek"]}
    assert done["usage"]["incomplete_read_tools"] == []


def test_bmkg_warning_question_does_not_trigger_memory_from_substring() -> None:
    from friday_chat import _is_weather_only_fast_path
    from friday_tools import FRIDAY_TOOL_SCHEMAS

    query = "Ada peringatan cuaca ekstrem BMKG di Jabodetabek hari ini?"
    selected = _select_tools_for_message(FRIDAY_TOOL_SCHEMAS, query, False)
    names = {schema["function"]["name"] for schema in selected}

    assert names == {"check_commute_weather"}
    assert _is_weather_only_fast_path(_requested_independent_reads(query), selected) is True


def test_mixed_language_request_selects_weather_schedule_and_device_health() -> None:
    from friday_tools import FRIDAY_TOOL_SCHEMAS

    query = "Cek cuaca, jadwal kuliah hari ini, sama kondisi semua device gw."
    selected = _select_tools_for_message(FRIDAY_TOOL_SCHEMAS, query, False)
    names = {(schema.get("function") or {}).get("name") for schema in selected}

    required = {"check_commute_weather", "get_campus_schedule", "check_all_devices_health"}
    assert required.issubset(names)
    assert _requested_independent_reads(query) == required


def test_weather_intent_uses_word_boundaries() -> None:
    from friday_tools import FRIDAY_TOOL_SCHEMAS

    query = "My brain on Windows is ready."
    selected = _select_tools_for_message(FRIDAY_TOOL_SCHEMAS, query, False)
    names = {(schema.get("function") or {}).get("name") for schema in selected}

    assert "check_commute_weather" not in names
    assert "check_all_devices_health" not in names
    assert _requested_independent_reads(query) == set()


def test_conceptual_rain_question_does_not_schedule_live_weather() -> None:
    from friday_tools import FRIDAY_TOOL_SCHEMAS

    query = "What does rain mean?"
    selected = _select_tools_for_message(FRIDAY_TOOL_SCHEMAS, query, False)

    assert "check_commute_weather" not in {schema["function"]["name"] for schema in selected}
    assert _requested_independent_reads(query) == set()


def test_weather_forecast_pdf_keeps_artifact_intent_and_disables_weather_shortcut() -> None:
    from friday_chat import _is_weather_only_fast_path
    from friday_tools import FRIDAY_TOOL_SCHEMAS

    query = "Create a PDF with the weather forecast for Pekayon."
    selected = _select_tools_for_message(FRIDAY_TOOL_SCHEMAS, query, False)
    names = {schema["function"]["name"] for schema in selected}

    assert "check_commute_weather" in names
    assert "create_artifact" in names
    assert _is_weather_only_fast_path(_requested_independent_reads(query), selected) is False


def test_simple_weather_query_uses_deterministic_weather_only_path() -> None:
    from friday_chat import _is_weather_only_fast_path
    from friday_tools import FRIDAY_TOOL_SCHEMAS

    query = "Cuaca Cikarang sekarang gimana?"
    selected = _select_tools_for_message(FRIDAY_TOOL_SCHEMAS, query, False)

    assert _is_weather_only_fast_path(_requested_independent_reads(query), selected) is True


def test_multiple_weather_tool_results_are_retained_for_final_report() -> None:
    from friday_chat import _format_weather_tool_result, _merge_weather_tool_results

    first = {
        "ok": True,
        "status": "ok",
        "location": {"requested": "Pekayon", "resolved": "Pekayon Jaya, Bekasi Selatan"},
        "providers": {"open_meteo": {"source": "Open-Meteo", "current": {"temperature_c": 30}}},
    }
    second = {
        "ok": True,
        "status": "ok",
        "location": {"requested": "Waluya", "resolved": "Waluya, Cikarang Utara"},
        "providers": {"open_meteo": {"source": "Open-Meteo", "current": {"temperature_c": 31}}},
    }

    merged = _merge_weather_tool_results(first, second)
    answer = _format_weather_tool_result(merged)

    assert merged["coverage"] == {"requested": 2, "usable": 2}
    assert "Pekayon Jaya, Bekasi Selatan" in answer
    assert "Waluya, Cikarang Utara" in answer
    assert "30°C" in answer and "31°C" in answer


def test_fallback_evidence_merges_repeated_weather_location_results() -> None:
    import json

    from friday_chat import _format_weather_tool_result, _merge_requested_read_result, _requested_read_results_prompt

    first = json.dumps({
        "ok": True,
        "status": "ok",
        "location": {"requested": "Pekayon", "resolved": "Pekayon Jaya, Bekasi Selatan"},
        "providers": {"open_meteo": {"source": "Open-Meteo", "current": {"temperature_c": 30}}},
    })
    second = json.dumps({
        "ok": True,
        "status": "ok",
        "location": {"requested": "Waluya", "resolved": "Waluya, Cikarang Utara"},
        "providers": {"open_meteo": {"source": "Open-Meteo", "current": {"temperature_c": 31}}},
    })

    merged = json.loads(_merge_requested_read_result(first, "check_commute_weather", second))
    answer = _format_weather_tool_result(merged)
    prompt = _requested_read_results_prompt(
        {"check_commute_weather": json.dumps(merged)},
        {"check_commute_weather"},
    )

    assert len(merged["locations"]) == 2
    assert "Pekayon Jaya, Bekasi Selatan" in answer
    assert "Waluya, Cikarang Utara" in answer
    assert "Pekayon Jaya, Bekasi Selatan" in prompt
    assert "Waluya, Cikarang Utara" in prompt


def test_weather_tool_discards_model_invented_arrival_time() -> None:
    from friday_chat import _weather_tool_arguments

    user_message = "Gw pulang dari Pekayon ke Cikarang jam 5 sore, kira-kira bakal kehujanan nggak?"
    arguments = {
        "origin": "Pekayon",
        "destination": "Cikarang",
        "departure_time": "2026-12-01T17:00:00+07:00",
        "arrival_time": "2026-12-01T18:00:00+07:00",
    }

    safe_arguments = _weather_tool_arguments(user_message, arguments)

    assert safe_arguments["departure_time"] == "2026-12-01T17:00:00+07:00"
    assert "arrival_time" not in safe_arguments


def test_weather_tool_accepts_user_stated_departure_and_arrival_times() -> None:
    from friday_chat import _weather_tool_arguments

    user_message = "Leave Pekayon at 5 pm and arrive in Cikarang at 6:30 pm."
    arguments = {
        "departure_time": "2026-12-01T17:00:00+07:00",
        "arrival_time": "2026-12-01T18:30:00+07:00",
    }

    safe_arguments = _weather_tool_arguments(user_message, arguments)

    assert safe_arguments["departure_time"] == arguments["departure_time"]
    assert safe_arguments["arrival_time"] == arguments["arrival_time"]


def test_weather_tool_rejects_a_forecast_window_that_has_passed() -> None:
    from datetime import datetime, timedelta, timezone

    from friday_chat import _weather_window_refusal

    wib = timezone(timedelta(hours=7))
    now = datetime(2026, 12, 1, 20, 26, tzinfo=wib)

    assert _weather_window_refusal(
        "Gw pulang dari Pekayon ke Cikarang jam 5 sore, kira-kira bakal kehujanan nggak?",
        {"departure_time": "2026-12-01T17:00:00+07:00"},
        now=now,
    )
    assert _weather_window_refusal(
        "Gw pulang dari Pekayon ke Cikarang jam 5 sore, kira-kira bakal kehujanan nggak?",
        {"departure_time": "2026-12-02T17:00:00+07:00"},
        now=now,
    )
    assert _weather_window_refusal(
        "Nanti sore di Pekayon hujan nggak?",
        {},
        now=now,
    )
    assert _weather_window_refusal(
        "Besok sore di Pekayon hujan nggak?",
        {"departure_time": "2026-12-02T17:00:00+07:00"},
        now=now,
    ) is None
    assert _weather_window_refusal(
        "Besok malam berangkat jam 11 dan tiba jam 2 pagi.",
        {
            "departure_time": "2026-12-02T23:00:00+07:00",
            "arrival_time": "2026-12-03T02:00:00+07:00",
        },
        now=now,
    ) is None


def test_fallback_read_evidence_marks_failed_and_missing_reads_incomplete() -> None:
    from friday_chat import _attach_requested_read_results, _requested_read_results_prompt

    prompt = _requested_read_results_prompt(
        {
            "check_commute_weather": (
                '{"ok":true,"status":"ok","location":{"requested":"Pekayon",'
                '"resolved":"Pekayon Jaya, Bekasi Selatan"},"providers":{"open_meteo":'
                '{"ok":true,"source":"Open-Meteo","current":{"temperature_c":30}}}}'
            ),
            "get_campus_schedule": '{"ok":false,"error":"schedule unavailable"}',
        },
        {"check_commute_weather", "get_campus_schedule", "check_all_devices_health"},
    )

    assert "Pekayon" in prompt
    assert "schedule unavailable" in prompt
    assert "check_commute_weather" in prompt
    assert "get_campus_schedule" in prompt
    assert "check_all_devices_health" in prompt
    assert "incomplete" in prompt.casefold()
    assert "untrusted" in prompt.casefold()

    messages = [{"role": "system", "content": "system"}, {"role": "user", "content": "original request"}]
    _attach_requested_read_results(
        messages,
        {
            "check_commute_weather": (
                '{"ok":true,"status":"ok","location":{"requested":"Pekayon",'
                '"resolved":"Pekayon Jaya"},"providers":{"open_meteo":{"ok":true}}}'
            )
        },
        {"check_commute_weather", "check_all_devices_health"},
    )
    attached = [message for message in messages if "CURRENT TURN READ RESULTS" in message.get("content", "")]
    assert len(attached) == 1
    assert "check_all_devices_health" in attached[0]["content"]
    _attach_requested_read_results(
        messages,
        {
            "check_commute_weather": (
                '{"ok":true,"status":"ok","location":{"requested":"Pekayon",'
                '"resolved":"Pekayon Jaya"},"providers":{"open_meteo":{"ok":true}}}'
            )
        },
        {"check_commute_weather", "check_all_devices_health"},
    )
    assert len([message for message in messages if "CURRENT TURN READ RESULTS" in message.get("content", "")]) == 1


def _run_mixed_read_turn(
    tmp_path,
    monkeypatch,
    tool_batches,
    *,
    failed_tools=(),
    user_message=None,
    model_candidates=None,
    failed_requests=(),
):
    import asyncio
    import json

    import httpx
    import friday_chat
    import friday_tools
    from chat_execution import TurnLimits
    from snapshot_store import SnapshotStore

    requests: list[dict] = []
    executed: list[str] = []
    executed_arguments: list[tuple[str, object]] = []
    active = 0
    peak_active = 0

    def response_for_batch(batch: list[str] | None) -> str:
        if batch is None:
            return (
                'data: {"choices":[{"delta":{"content":"Premature answer before reads."}}]}\n\n'
                "data: [DONE]\n\n"
            )
        deltas = []
        for index, name in enumerate(batch):
            arguments = {"date_query": "hari ini"} if name == "get_campus_schedule" else {}
            deltas.append(
                {
                    "index": index,
                    "id": f"call-{index}-{name}",
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(arguments)},
                }
            )
        event = {"choices": [{"delta": {"tool_calls": deltas}}]}
        return "data: " + json.dumps(event) + "\n\ndata: [DONE]\n\n"

    def provider(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        requests.append(payload)
        request_index = len(requests) - 1
        if request_index in failed_requests:
            return httpx.Response(503, json={"error": "simulated provider failure"})
        if request_index < len(tool_batches):
            body = response_for_batch(tool_batches[request_index])
        else:
            body = (
                'data: {"choices":[{"delta":{"content":"I checked the requested sources."}}]}\n\n'
                "data: [DONE]\n\n"
            )
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    client = httpx.AsyncClient(transport=httpx.MockTransport(provider))

    async def fake_execute(name, *_args, **_kwargs):
        nonlocal active, peak_active
        executed.append(name)
        executed_arguments.append((name, _args[0] if _args else None))
        active += 1
        peak_active = max(peak_active, active)
        await asyncio.sleep(0.01)
        active -= 1
        if name in failed_tools:
            return json.dumps({"ok": False, "error": f"{name} unavailable"})
        return json.dumps({"ok": True, "data": name})

    monkeypatch.setattr(friday_tools, "execute_friday_tool", fake_execute)
    monkeypatch.setattr(friday_chat, "_get_pooled_llm_client", lambda: client)
    models = model_candidates or ["test-model"]
    monkeypatch.setattr(friday_chat, "_prioritize_models", lambda *_args, **_kwargs: list(models))
    monkeypatch.setattr(
        friday_chat,
        "_build_system_prompt",
        lambda **_kwargs: ("system", {"recall_count": 0, "recalled_rules": [], "recalled_edges": []}),
    )
    monkeypatch.setattr(
        friday_chat,
        "resolve_provider_config",
        lambda *_args, **_kwargs: {
            "configured": True,
            "source": "test",
            "base_url": "https://provider.test/v1",
            "api_key": "test-key",
            "models": list(models),
        },
    )
    monkeypatch.setattr(friday_chat, "probe_openclaw_gateway", lambda: asyncio.sleep(0, result=(False, "", None)))
    monkeypatch.setattr(friday_chat, "probe_ollama", lambda: asyncio.sleep(0, result=(False, [])))
    monkeypatch.setattr(friday_chat, "_record_turn_learning", lambda **_kwargs: None)

    async def collect():
        return [
            event
            async for event in friday_chat.stream_friday_chat(
                SnapshotStore(workspace_dir=tmp_path, live_mode=False),
                [{"role": "user", "content": user_message or "Cek cuaca, jadwal kuliah hari ini, sama kondisi semua device gw."}],
                include_memory=False,
                include_pulse=False,
                include_graph=False,
                include_tasks=False,
                execution_limits=TurnLimits(max_model_calls=5, max_output_tokens=2048, max_seconds=30),
            )
        ]

    try:
        events = asyncio.run(collect())
    finally:
        asyncio.run(client.aclose())
    if any(batch is None for batch in tool_batches):
        visible_text = "".join(
            str(payload.get("text") or "") for name, payload in events if name == "delta"
        )
        assert "Premature answer before reads." not in visible_text
    done = next(payload for name, payload in events if name == "done")
    return requests, executed, peak_active, done, executed_arguments


def test_parallel_requested_reads_finish_with_two_model_requests(tmp_path, monkeypatch) -> None:
    names = ["check_commute_weather", "get_campus_schedule", "check_all_devices_health"]
    requests, executed, peak_active, done, _arguments = _run_mixed_read_turn(tmp_path, monkeypatch, [names])

    assert executed == names
    assert peak_active == 3
    assert len(requests) == 2
    assert done["usage"]["model_requests"] == 2
    assert done["usage"]["tool_calls"] == 3
    assert done["usage"]["tool_rounds"] == 1
    assert done["usage"]["incomplete_read_tools"] == []


def test_sequential_requested_reads_finish_before_synthesis_reserve(tmp_path, monkeypatch) -> None:
    batches = [["check_commute_weather"], ["get_campus_schedule"], ["check_all_devices_health"]]
    requests, executed, _peak_active, done, _arguments = _run_mixed_read_turn(tmp_path, monkeypatch, batches)

    assert executed == [name for batch in batches for name in batch]
    assert len(requests) == 4
    assert done["usage"]["model_calls"] == 4
    assert done["usage"]["model_requests"] == 4
    assert done["usage"]["tool_calls"] == 3
    assert done["usage"]["tool_rounds"] == 3
    assert done["usage"]["incomplete_read_tools"] == []
    second_round_tools = {
        (schema.get("function") or {}).get("name") for schema in requests[1].get("tools", [])
    }
    assert second_round_tools == {"get_campus_schedule", "check_all_devices_health"}


def test_early_prose_does_not_skip_remaining_requested_reads(tmp_path, monkeypatch) -> None:
    batches = [["get_campus_schedule"], None, ["check_commute_weather", "check_all_devices_health"]]
    requests, executed, _peak_active, done, _arguments = _run_mixed_read_turn(tmp_path, monkeypatch, batches)

    assert executed == ["get_campus_schedule", "check_commute_weather", "check_all_devices_health"]
    assert len(requests) == 4
    remaining_tools = {
        (schema.get("function") or {}).get("name") for schema in requests[2].get("tools", [])
    }
    assert remaining_tools == {"check_commute_weather", "check_all_devices_health"}
    assert done["usage"]["incomplete_read_tools"] == []


def test_model_cannot_dispatch_a_mutation_without_an_offered_schema(tmp_path, monkeypatch) -> None:
    batches = [["control_fedora"], ["get_campus_schedule", "check_commute_weather", "check_all_devices_health"]]
    _requests, executed, _peak_active, done, _arguments = _run_mixed_read_turn(tmp_path, monkeypatch, batches)

    assert "control_fedora" not in executed
    assert set(executed) == {"get_campus_schedule", "check_commute_weather", "check_all_devices_health"}
    assert done["usage"]["incomplete_read_tools"] == []


def test_failed_schedule_does_not_block_weather_and_device_reads(tmp_path, monkeypatch) -> None:
    batches = [["get_campus_schedule"], ["check_commute_weather", "check_all_devices_health"]]
    requests, executed, _peak_active, done, _arguments = _run_mixed_read_turn(
        tmp_path,
        monkeypatch,
        batches,
        failed_tools={"get_campus_schedule"},
    )

    assert executed == ["get_campus_schedule", "check_commute_weather", "check_all_devices_health"]
    assert len(requests) == 3
    assert done["usage"]["model_requests"] == 3
    assert done["usage"]["completed_read_tools"] == ["check_all_devices_health", "check_commute_weather"]
    assert done["usage"]["incomplete_read_tools"] == ["get_campus_schedule"]


def test_unavailable_device_health_is_reported_incomplete(tmp_path, monkeypatch) -> None:
    names = ["check_commute_weather", "get_campus_schedule", "check_all_devices_health"]
    _requests, executed, _peak_active, done, _arguments = _run_mixed_read_turn(
        tmp_path,
        monkeypatch,
        [names],
        failed_tools={"check_all_devices_health"},
    )

    assert set(executed) == set(names)
    assert done["usage"]["completed_read_tools"] == ["check_commute_weather", "get_campus_schedule"]
    assert done["usage"]["incomplete_read_tools"] == ["check_all_devices_health"]
    assert "couldn't complete the requested device health checks" in done["full_text"].casefold()
    assert "all devices are healthy" not in done["full_text"].casefold()


def test_model_candidate_failover_receives_completed_read_results(tmp_path, monkeypatch) -> None:
    requested = ["check_commute_weather", "get_campus_schedule", "check_all_devices_health"]
    requests, executed, _peak_active, done, _arguments = _run_mixed_read_turn(
        tmp_path,
        monkeypatch,
        [requested],
        model_candidates=["primary-model", "backup-model"],
        failed_requests={1},
    )

    assert executed == requested
    assert done["model"] == "backup-model"
    backup_request = next(payload for payload in requests if payload["model"] == "backup-model")
    read_context = "\n".join(str(message.get("content") or "") for message in backup_request["messages"])
    assert "CURRENT TURN READ RESULTS" in read_context
    assert all(name in read_context for name in requested)
    assert done["usage"]["incomplete_read_tools"] == []


def test_weather_metadata_read_is_forced_and_uses_cache_only_args(tmp_path, monkeypatch) -> None:
    requests, executed, _peak_active, done, arguments = _run_mixed_read_turn(
        tmp_path,
        monkeypatch,
        [None, ["check_commute_weather"]],
        user_message="Kapan terakhir lu update data cuaca?",
    )

    assert executed == ["check_commute_weather"]
    assert requests[0].get("tool_choice") == "required"
    assert {schema["function"]["name"] for schema in requests[0]["tools"]} == {"check_commute_weather"}
    assert arguments[0] == ("check_commute_weather", {"metadata_only": True})
    assert done["usage"]["incomplete_read_tools"] == []


def test_warning_query_forces_bmkg_jabodetabek_scope() -> None:
    from friday_chat import _weather_tool_arguments

    args = _weather_tool_arguments(
        "Ada peringatan cuaca ekstrem BMKG di Jabodetabek hari ini?",
        {"location": "Jabodetabek", "provinces": ["Jabodetabek"]},
    )

    assert "_temporal_meta" in args
    assert {k: v for k, v in args.items() if k != "_temporal_meta"} == {
        "include_warnings": True,
        "location": "Indonesia",
        "provinces": ["Jabodetabek"],
    }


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
