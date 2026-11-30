"""A tool round that produced work must always end in an answer, never a 400.

Two defects met in production:

- The upstream rejects an entire request whose assistant turn declares tool calls with
  no matching results. A half-answered group therefore killed the turn, and the reply
  was surfaced as "HTTP 400 (deepseek-v4.1-flash:fast)" followed by the offline brain.
- When the model-call budget ran out immediately after tools ran, the loop broke with an
  empty reply, so the turn was reported as a silent success.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx

from friday_chat import _drop_unanswered_tool_calls, _missing_tool_results


def _assistant(*call_ids: str) -> dict[str, Any]:
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {"id": call_id, "type": "function", "function": {"name": "web_search", "arguments": "{}"}}
            for call_id in call_ids
        ],
    }


def _result(call_id: str) -> dict[str, Any]:
    return {"role": "tool", "tool_call_id": call_id, "content": "{}"}


def test_complete_group_reports_nothing_missing() -> None:
    messages = [{"role": "user", "content": "hi"}, _assistant("a", "b"), _result("a"), _result("b")]
    assert _missing_tool_results(messages) == []


def test_partially_answered_group_is_detected() -> None:
    messages = [{"role": "user", "content": "hi"}, _assistant("a", "b"), _result("a")]
    assert _missing_tool_results(messages) == ["b"]


def test_unanswered_group_is_detected() -> None:
    messages = [{"role": "user", "content": "hi"}, _assistant("a")]
    assert _missing_tool_results(messages) == ["a"]


def test_unpaired_call_is_retired_and_reported() -> None:
    messages = [{"role": "user", "content": "hi"}, _assistant("a", "b"), _result("a")]
    dropped = _drop_unanswered_tool_calls(messages)
    assert dropped == ["b"]
    assert _missing_tool_results(messages) == []
    assert [call["id"] for call in messages[1]["tool_calls"]] == ["a"]


def test_group_with_no_results_is_removed_entirely() -> None:
    messages = [{"role": "user", "content": "hi"}, _assistant("a"), {"role": "user", "content": "next"}]
    dropped = _drop_unanswered_tool_calls(messages)
    assert dropped == ["a"]
    assert [message["role"] for message in messages] == ["user", "user"]


def test_complete_history_is_left_untouched() -> None:
    messages = [
        {"role": "user", "content": "hi"},
        _assistant("a", "b"),
        _result("a"),
        _result("b"),
        _assistant("c"),
        _result("c"),
    ]
    before = json.dumps(messages, sort_keys=True)
    assert _drop_unanswered_tool_calls(messages) == []
    assert json.dumps(messages, sort_keys=True) == before


def test_sweep_is_idempotent() -> None:
    messages = [{"role": "user", "content": "hi"}, _assistant("a", "b"), _result("b")]
    _drop_unanswered_tool_calls(messages)
    assert _drop_unanswered_tool_calls(messages) == []
    assert [call["id"] for call in messages[1]["tool_calls"]] == ["b"]


def test_rejected_synthesis_retries_from_roles_and_still_answers(tmp_path, monkeypatch) -> None:
    """A 400 on the synthesis round must not surface as a provider failure.

    Reproduces the production shape: the first round calls tools, the tool results come
    back, and the provider rejects the following synthesis request. The turn should retry
    without the rejected tool exchange and return the model's answer.
    """
    import friday_chat
    import friday_tools
    from snapshot_store import SnapshotStore

    calls: list[dict[str, Any]] = []

    def provider(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        calls.append(payload)
        has_tool_turns = "tools" in payload and any(
            message.get("role") == "tool" for message in payload["messages"]
        )
        if has_tool_turns:
            return httpx.Response(
                400,
                json={"error": {"message": "Bad Request", "type": "upstream_error"}},
            )
        if "tools" in payload:
            call = {
                "index": 0,
                "id": "call_1",
                "function": {"name": "web_search", "arguments": json.dumps({"query": "linux kernel"})},
            }
            body = "data: " + json.dumps({"choices": [{"delta": {"tool_calls": [call]}}]}) + "\n\ndata: [DONE]\n\n"
        else:
            body = "data: " + json.dumps({"choices": [{"delta": {"content": "Jawaban dari bukti."}}]}) + "\n\ndata: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    client = httpx.AsyncClient(transport=httpx.MockTransport(provider))

    async def fake_execute(*_args, **_kwargs) -> str:
        return json.dumps({"ok": True, "results": [{"title": "Linux", "url": "https://example.test", "snippet": "x"}]})

    async def run() -> list[tuple[str, dict[str, Any]]]:
        events: list[tuple[str, dict[str, Any]]] = []
        store = SnapshotStore(workspace_dir=tmp_path, live_mode=False)
        monkeypatch.setattr(friday_tools, "execute_friday_tool", fake_execute)
        monkeypatch.setattr(friday_chat, "_get_pooled_llm_client", lambda: client)
        monkeypatch.setattr(friday_chat, "_prioritize_models", lambda *_a, **_k: ["test-model"])
        monkeypatch.setattr(
            friday_chat,
            "_build_system_prompt",
            lambda **_k: ("system", {"recall_count": 0, "recalled_rules": [], "recalled_edges": []}),
        )
        monkeypatch.setattr(friday_chat, "probe_openclaw_gateway", lambda: asyncio.sleep(0, result=(False, None, None)))
        monkeypatch.setattr(friday_chat, "probe_ollama", lambda: asyncio.sleep(0, result=(False, [])))
        monkeypatch.setattr(
            friday_chat,
            "resolve_provider_config",
            lambda *a, **k: {
                "configured": True,
                "source": "test",
                "base_url": "https://provider.test/v1",
                "api_key": "test-key",
                "models": ["test-model"],
            },
        )
        async for name, payload in friday_chat.stream_friday_chat(
            store=store,
            messages=[{"role": "user", "content": "cari berita kernel linux, sebutkan sumbernya"}],
            conversation_id="t",
            session_id="t",
        ):
            events.append((name, payload))
        await client.aclose()
        return events

    events = asyncio.run(run())
    done = next(payload for name, payload in events if name == "done")
    assert done["engine"] == "remote_llm"
    assert done["fallback"] is False
    assert done["full_text"] == "Jawaban dari bukti."
    # The rejected round was rebuilt from its roles alone, dropping the tool exchange.
    assert any(message.get("role") == "tool" for message in calls[1]["messages"])
    assert "tools" not in calls[-1]
    assert not any(message.get("role") == "tool" for message in calls[-1]["messages"])
    assert not any(message.get("role") == "tool" for message in calls[-1]["messages"])
