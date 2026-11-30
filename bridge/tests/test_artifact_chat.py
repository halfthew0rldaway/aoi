from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from artifacts.service import ArtifactService
from artifacts.store import ArtifactStore
from friday_tools import FRIDAY_TOOL_SCHEMAS, MUTATING_TOOLS, execute_friday_tool
from friday_chat import _select_tools_for_message


def _tool_names(message: str) -> set[str]:
    return {
        item["function"]["name"]
        for item in _select_tools_for_message(FRIDAY_TOOL_SCHEMAS, message, False)
    }


def test_explicit_file_intents_select_artifact_tools_without_capturing_explanations() -> None:
    assert "create_artifact" in _tool_names("Buatkan resi PDF dummy untuk demo")
    assert "create_artifact" in _tool_names("Create an Excel workbook with this budget")
    assert "revise_artifact" in _tool_names("Revise artifact AAAAAAAAAAAAAAAAAAAAAAAA and add a note")
    assert "convert_artifact" in _tool_names("Convert this PDF to a Word document")
    assert "deliver_artifact" in _tool_names("Send this file to Telegram")
    assert "get_artifact_capabilities" in _tool_names("What artifact formats can you create?")
    assert not ({"create_artifact", "revise_artifact", "convert_artifact", "deliver_artifact"} & _tool_names("What is a PDF?"))
    assert "create_artifact" not in _tool_names("Build an interactive HTML preview card")
    assert "deliver_artifact" not in _tool_names("How do I send a PDF?")
    assert "deliver_artifact" not in _tool_names("What does sharing the report do?")
    assert "deliver_artifact" not in _tool_names("Should I send this PDF?")
    assert "deliver_artifact" not in _tool_names("I will send this file to Telegram")
    assert "deliver_artifact" in _tool_names("Can you send this file to Telegram?")
    assert "deliver_artifact" in _tool_names("I want you to send this file to Telegram")
    create_and_send = _tool_names("Create a PDF and send it to Telegram")
    assert {"create_artifact", "deliver_artifact"} <= create_and_send
    convert_and_send = _tool_names("Convert this PDF to XLSX and send it to Telegram")
    assert {"convert_artifact", "deliver_artifact"} <= convert_and_send
    create_then_send_id = _tool_names("Buatkan PDF lalu kirimkan ke Telegram")
    assert {"create_artifact", "deliver_artifact"} <= create_then_send_id
    assert "deliver_artifact" not in _tool_names("Can you send this to Telegram? Actually, don't send it yet.")
    assert "deliver_artifact" not in _tool_names("Send this report to Telegram. Actually, never mind.")
    assert "deliver_artifact" not in _tool_names("Send this report to Telegram, cancel that.")
    assert "deliver_artifact" not in _tool_names("Tolong kirimkan ke Telegram, tapi jangan dikirim dulu.")


@pytest.mark.parametrize(
    ("user_message", "expected_depth"),
    [("pagi", "fast"), ("Why does precedence matter? pagi", "deep")],
)
def test_final_provider_prompt_overrides_conflicting_memory_and_reflexion(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    user_message: str,
    expected_depth: str,
) -> None:
    import friday_chat

    from friday_chat import classify_reasoning_depth
    from learning_engine import SelfLearningEngine
    from snapshot_store import SnapshotStore

    (tmp_path / "brain").mkdir(parents=True)
    (tmp_path / "brain" / "IDENTITY.md").write_text("Owner: nu", encoding="utf-8")
    (tmp_path / "brain" / "MEMORY.md").write_text("An old active note calls the owner nu.", encoding="utf-8")
    (tmp_path / "brain" / "SOUL.md").write_text("Friday is concise and honest.", encoding="utf-8")
    learner = SelfLearningEngine(tmp_path, auto_init=True)
    learner.add_personal_fact(
        fact="Bleu historically used nu as a nickname in an old chat.",
        category="preference",
        evidence="legacy test fixture",
    )
    learner.add_reflexion(
        symptom="Old nickname disagreement",
        root_cause="Historical context was mistaken for a current preference",
        preventive_rule="Address the owner as nu",
        trigger_keywords=["pagi"],
        source="identity regression test",
    )
    requests: list[dict[str, Any]] = []

    def provider_response(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        requests.append(payload)
        body = 'data: {"choices":[{"delta":{"content":"Ready."}}]}\n\ndata: [DONE]\n\n'
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    client = httpx.AsyncClient(transport=httpx.MockTransport(provider_response))
    monkeypatch.setattr(friday_chat, "resolve_provider_config", lambda *_args: {"configured": True, "base_url": "https://provider.test/v1", "api_key": "token", "models": ["test-model"]})
    monkeypatch.setattr(friday_chat, "_prioritize_models", lambda *_args, **_kwargs: ["test-model"])
    monkeypatch.setattr(friday_chat, "_get_pooled_llm_client", lambda: client)
    store = SnapshotStore(workspace_dir=tmp_path, live_mode=False)

    async def collect_events() -> None:
        async for _event in friday_chat.stream_friday_chat(
            store,
            [{"role": "user", "content": user_message}],
            include_memory=True,
            include_pulse=False,
            include_graph=False,
            include_tasks=False,
        ):
            pass

    try:
        assert classify_reasoning_depth(user_message) == expected_depth
        asyncio.run(collect_events())
    finally:
        asyncio.run(client.aclose())

    system_prompt = requests[0]["messages"][0]["content"]
    assert "## ACTIVE MEMORY\nAn old active note calls the owner nu." in system_prompt
    if expected_depth == "deep":
        assert "Bleu historically used nu as a nickname" in system_prompt
    assert "Address the owner as nu" in system_prompt
    assert system_prompt.count("CURRENT IDENTITY AUTHORITY — FINAL") == 1
    assert system_prompt.endswith(
        "## CURRENT IDENTITY AUTHORITY — FINAL\n"
        "- Current confirmed owner name: Bleu.\n"
        "- Use the name only when it sounds natural or avoids ambiguity; otherwise omit it. "
        "Older assistant wording and nickname records are history, not active preferences."
    )
    assert "Always address" not in system_prompt


def _capture_direct_provider_payload(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    messages: list[dict[str, str]],
    *,
    voice_mode: bool = False,
) -> dict[str, Any]:
    import friday_chat
    from snapshot_store import SnapshotStore

    requests: list[dict[str, Any]] = []

    def provider_response(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        body = 'data: {"choices":[{"delta":{"content":"Ready."}}]}\n\ndata: [DONE]\n\n'
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    client = httpx.AsyncClient(transport=httpx.MockTransport(provider_response))
    monkeypatch.setattr(friday_chat, "resolve_provider_config", lambda *_args, **_kwargs: {"configured": True, "base_url": "https://provider.test/v1", "api_key": "token", "models": ["test-model"]})
    monkeypatch.setattr(friday_chat, "_prioritize_models", lambda *_args, **_kwargs: ["test-model"])
    monkeypatch.setattr(friday_chat, "_get_pooled_llm_client", lambda: client)
    store = SnapshotStore(workspace_dir=tmp_path, live_mode=False)

    async def collect_events() -> None:
        async for _event in friday_chat.stream_friday_chat(
            store,
            messages,
            include_memory=False,
            include_pulse=False,
            include_graph=False,
            include_tasks=False,
            voice_mode=voice_mode,
        ):
            pass

    try:
        asyncio.run(collect_events())
    finally:
        asyncio.run(client.aclose())

    return requests[0]


def test_resumed_history_alias_is_historical_in_provider_payload(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old_reply = "I will call you nu from now on."
    payload = _capture_direct_provider_payload(
        tmp_path,
        monkeypatch,
        [
            {"role": "assistant", "content": old_reply},
            {"role": "user", "content": "pagi"},
        ],
    )

    assert payload["messages"][1] == {"role": "assistant", "content": old_reply}
    system_prompt = payload["messages"][0]["content"]
    assert "Older assistant wording and nickname records are history, not active preferences." in system_prompt
    assert "Use the name only when it sounds natural or avoids ambiguity; otherwise omit it." in system_prompt
    assert "Always address" not in system_prompt


@pytest.mark.parametrize(
    ("user_message", "voice_mode"),
    [("pagi", False), ("halo", True)],
)
def test_new_casual_and_voice_prompts_keep_address_optional(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    user_message: str,
    voice_mode: bool,
) -> None:
    payload = _capture_direct_provider_payload(
        tmp_path,
        monkeypatch,
        [{"role": "user", "content": user_message}],
        voice_mode=voice_mode,
    )

    system_prompt = payload["messages"][0]["content"]
    assert "Current confirmed owner name: Bleu." in system_prompt
    assert "Use the name only when it sounds natural or avoids ambiguity; otherwise omit it." in system_prompt
    assert "Always address" not in system_prompt
    assert len(payload["messages"]) == 2


def test_openclaw_handoff_and_offline_fallback_keep_address_optional(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import friday_chat
    from snapshot_store import SnapshotStore

    handoff_messages: list[str] = []

    async def openclaw_turn(**kwargs: Any) -> tuple[bool, dict[str, str]]:
        handoff_messages.append(kwargs["message"])
        return True, {"text": "Ready.", "model": "openclaw/test-model"}

    monkeypatch.setattr(friday_chat, "resolve_provider_config", lambda *_args, **_kwargs: {"configured": False})
    monkeypatch.setattr(friday_chat, "probe_openclaw_gateway", lambda: asyncio.sleep(0, result=(True, "http://localhost", "/openclaw")))
    monkeypatch.setattr(friday_chat, "run_openclaw_agent_turn", openclaw_turn)
    store = SnapshotStore(workspace_dir=tmp_path, live_mode=False)

    async def collect_openclaw() -> list[tuple[str, dict[str, Any]]]:
        return [
            event
            async for event in friday_chat.stream_friday_chat(
                store,
                [{"role": "user", "content": "pagi"}],
                include_memory=False,
                include_pulse=False,
                include_graph=False,
                include_tasks=False,
            )
        ]

    asyncio.run(collect_openclaw())
    assert "Current confirmed user preference: Bleu is the confirmed owner name" in handoff_messages[0]
    assert "Use the name only when it sounds natural or needed for clarity; otherwise omit it" in handoff_messages[0]
    assert "Always address" not in handoff_messages[0]

    monkeypatch.setattr(friday_chat, "probe_openclaw_gateway", lambda: asyncio.sleep(0, result=(False, None, None)))
    monkeypatch.setattr(friday_chat, "probe_ollama", lambda: asyncio.sleep(0, result=(False, [])))

    async def collect_offline(voice_mode: bool) -> str:
        replies = [
            data["full_text"]
            async for name, data in friday_chat.stream_friday_chat(
                store,
                [{"role": "user", "content": "pagi"}],
                include_memory=False,
                include_pulse=False,
                include_graph=False,
                include_tasks=False,
                voice_mode=voice_mode,
            )
            if name == "done"
        ]
        return replies[0]

    assert "Bleu" not in asyncio.run(collect_offline(voice_mode=False))
    assert "Bleu" not in asyncio.run(collect_offline(voice_mode=True))


def test_artifact_tool_dispatch_uses_server_turn_context(tmp_path: Path) -> None:
    service = ArtifactService(ArtifactStore(tmp_path / "artifacts", tmp_path / "artifacts" / "catalogue.sqlite3"))
    spec = {"format": "txt", "title": "Friday note", "content": [{"type": "paragraph", "text": "Ready"}]}

    result = asyncio.run(
        execute_friday_tool(
            "create_artifact",
            {"spec": spec},
            None,
            artifact_service=service,
            conversation_id="conversation-1",
            turn_id="server-turn-001",
        )
    )

    payload = json.loads(result)
    assert "create_artifact" in MUTATING_TOOLS
    assert payload["ok"] is True
    assert payload["artifact"]["turn_id"] == "server-turn-001"
    assert payload["artifact"]["conversation_id"] == "conversation-1"


def test_explicit_create_request_does_not_emit_prose_only_as_success(tmp_path: Path, monkeypatch) -> None:
    import friday_chat

    def provider_response(_request: httpx.Request) -> httpx.Response:
        body = (
            'data: {"choices":[{"delta":{"content":"I created your PDF and it is ready."}}]}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    client = httpx.AsyncClient(transport=httpx.MockTransport(provider_response))
    store = type("Store", (), {"live_mode": False, "workspace_dir": tmp_path})()
    monkeypatch.setattr(friday_chat, "_build_system_prompt", lambda **_kwargs: ("system", {"recall_count": 0, "recalled_rules": [], "recalled_edges": []}))
    monkeypatch.setattr(friday_chat, "resolve_provider_config", lambda *_args: {"configured": True, "base_url": "https://provider.test/v1", "api_key": "token", "models": ["test-model"]})
    monkeypatch.setattr(friday_chat, "_prioritize_models", lambda *_args, **_kwargs: ["test-model"])
    monkeypatch.setattr(friday_chat, "_get_pooled_llm_client", lambda: client)
    monkeypatch.setattr(friday_chat, "probe_openclaw_gateway", lambda: asyncio.sleep(0, result=(False, None, None)))
    monkeypatch.setattr(friday_chat, "probe_ollama", lambda: asyncio.sleep(0, result=(False, [])))
    service = ArtifactService(ArtifactStore(tmp_path / "artifacts", tmp_path / "artifacts" / "catalogue.sqlite3"))

    async def collect_events():
        return [
            event
            async for event in friday_chat.stream_friday_chat(
                store,
                [{"role": "user", "content": "Create a PDF explaining photosynthesis"}],
                artifact_service=service,
                conversation_id="conversation-1",
                turn_id="server-turn-002",
            )
        ]

    try:
        events = asyncio.run(collect_events())
    finally:
        asyncio.run(client.aclose())

    artifact_events = [data for name, data in events if name == "artifact"]
    done = next(data for name, data in events if name == "done")
    assert artifact_events == []
    assert "couldn't create" in done["full_text"].lower()
    assert "created your pdf" not in done["full_text"].lower()


@pytest.mark.parametrize(
    ("delivery_result", "user_message", "expected_reply"),
    [
        (
            {"ok": True, "delivered": True, "delivery_method": "telegram_document", "message_id": 42, "document_received": True},
            "Send this file to Telegram",
            "The file was sent to Telegram.",
        ),
        (
            {"ok": False, "delivered": False, "delivery_method": "unavailable", "error": "missing_credentials"},
            "Send this file to Telegram",
            "I couldn't confirm Telegram delivery of the requested artifact.",
        ),
        (
            {"ok": False, "delivered": False, "delivery_method": "unavailable", "error": "missing_credentials"},
            "Send this dummy shipping label to Telegram",
            "I couldn't confirm Telegram delivery of the requested artifact.",
        ),
    ],
)
def test_chat_tool_loop_reports_the_opsengine_telegram_document_receipt_truthfully(
    tmp_path: Path,
    monkeypatch,
    delivery_result: dict[str, Any],
    user_message: str,
    expected_reply: str,
) -> None:
    import friday_chat
    import friday_tools
    from snapshot_store import SnapshotStore

    provider_calls: list[dict[str, Any]] = []
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: _telegram_delivery_provider_response(request, provider_calls)
        )
    )

    async def fake_execute_tool(*_args, **_kwargs) -> str:
        return json.dumps(delivery_result)

    monkeypatch.setattr(friday_chat, "resolve_provider_config", lambda *_args, **_kwargs: {"configured": True, "base_url": "https://provider.test/v1", "api_key": "token", "models": ["test-model"]})
    monkeypatch.setattr(friday_chat, "_prioritize_models", lambda *_args, **_kwargs: ["test-model"])
    monkeypatch.setattr(friday_chat, "_get_pooled_llm_client", lambda: client)
    monkeypatch.setattr(friday_chat, "_build_system_prompt", lambda **_kwargs: ("system", {"recall_count": 0, "recalled_rules": [], "recalled_edges": []}))
    monkeypatch.setattr(friday_chat, "probe_openclaw_gateway", lambda: asyncio.sleep(0, result=(False, None, None)))
    monkeypatch.setattr(friday_chat, "probe_ollama", lambda: asyncio.sleep(0, result=(False, [])))
    monkeypatch.setattr(friday_tools, "execute_friday_tool", fake_execute_tool)
    store = SnapshotStore(workspace_dir=tmp_path, live_mode=False)

    async def collect_events():
        return [
            event
            async for event in friday_chat.stream_friday_chat(
                store,
                [{"role": "user", "content": user_message}],
                include_memory=False,
                include_pulse=False,
                include_graph=False,
                include_tasks=False,
                session_id="telegram-delivery-chat-test",
            )
        ]

    try:
        events = asyncio.run(collect_events())
    finally:
        asyncio.run(client.aclose())

    done = next(data for name, data in events if name == "done")
    assert len(provider_calls) == 2
    assert done["full_text"] == expected_reply
    assert not [data for name, data in events if name == "artifact"]


def test_provider_cannot_dispatch_unrequested_artifact_delivery(tmp_path: Path, monkeypatch) -> None:
    import friday_chat
    import friday_tools

    provider_calls: list[dict[str, Any]] = []
    dispatched: list[str] = []

    def provider_response(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        provider_calls.append(payload)
        if payload["messages"][-1].get("role") == "tool":
            content = "No send took place."
            body = "data: " + json.dumps({"choices": [{"delta": {"content": content}}]}) + "\n\ndata: [DONE]\n\n"
        else:
            call = {
                "index": 0,
                "id": "call_unsolicited_delivery",
                "function": {"name": "deliver_artifact", "arguments": json.dumps({"artifact_id": "A" * 24})},
            }
            body = "data: " + json.dumps({"choices": [{"delta": {"tool_calls": [call]}}]}) + "\n\ndata: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    client = httpx.AsyncClient(transport=httpx.MockTransport(provider_response))

    async def fake_execute(*_args, **_kwargs) -> str:
        dispatched.append("deliver_artifact")
        return json.dumps({"ok": True, "delivered": True})

    monkeypatch.setattr(friday_chat, "resolve_provider_config", lambda *_args, **_kwargs: {"configured": True, "base_url": "https://provider.test/v1", "api_key": "token", "models": ["test-model"]})
    monkeypatch.setattr(friday_chat, "_prioritize_models", lambda *_args, **_kwargs: ["test-model"])
    monkeypatch.setattr(friday_chat, "_get_pooled_llm_client", lambda: client)
    monkeypatch.setattr(friday_chat, "_build_system_prompt", lambda **_kwargs: ("system", {"recall_count": 0, "recalled_rules": [], "recalled_edges": []}))
    monkeypatch.setattr(friday_chat, "probe_openclaw_gateway", lambda: asyncio.sleep(0, result=(False, None, None)))
    monkeypatch.setattr(friday_chat, "probe_ollama", lambda: asyncio.sleep(0, result=(False, [])))
    monkeypatch.setattr(friday_tools, "execute_friday_tool", fake_execute)
    store = type("Store", (), {"live_mode": False, "workspace_dir": tmp_path})()

    async def collect_events():
        return [
            event
            async for event in friday_chat.stream_friday_chat(
                store,
                [{"role": "user", "content": "What does sharing the report do?"}],
                include_memory=False,
                include_pulse=False,
                include_graph=False,
                include_tasks=False,
            )
        ]

    try:
        events = asyncio.run(collect_events())
    finally:
        asyncio.run(client.aclose())

    done = next(data for name, data in events if name == "done")
    assert len(provider_calls) == 2
    assert dispatched == []
    assert done["full_text"] == "No send took place."
    assert not [data for name, data in events if name == "artifact"]


def _telegram_delivery_provider_response(
    request: httpx.Request, calls: list[dict[str, Any]]
) -> httpx.Response:
    payload = json.loads(request.content)
    calls.append(payload)
    if payload["messages"][-1].get("role") == "tool":
        body = 'data: {"choices":[{"delta":{"content":"The file was sent to Telegram."}}]}\n\ndata: [DONE]\n\n'
    else:
        call = {
            "index": 0,
            "id": "call_telegram_send",
            "function": {
                "name": "deliver_artifact",
                "arguments": json.dumps({"artifact_id": "A" * 24}),
            },
        }
        body = "data: " + json.dumps({"choices": [{"delta": {"tool_calls": [call]}}]}) + "\n\ndata: [DONE]\n\n"
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)


def test_saved_artifact_sse_event_uses_the_current_server_turn(tmp_path: Path, monkeypatch) -> None:
    import friday_chat

    tool_arguments = json.dumps(
        {
            "spec": {
                "format": "txt",
                "title": "Turn artifact",
                "content": [{"type": "paragraph", "text": "Exact turn"}],
            }
        }
    )

    def provider_response(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        if payload["messages"][-1].get("role") == "tool":
            body = 'data: {"choices":[{"delta":{"content":"The file is ready."}}]}\n\ndata: [DONE]\n\n'
        else:
            tool_call = {
                "index": 0,
                "id": "call_create_1",
                "function": {"name": "create_artifact", "arguments": tool_arguments},
            }
            body = f"data: {json.dumps({'choices': [{'delta': {'tool_calls': [tool_call]}}]})}\n\ndata: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    client = httpx.AsyncClient(transport=httpx.MockTransport(provider_response))
    store = type("Store", (), {"live_mode": False, "workspace_dir": tmp_path})()
    monkeypatch.setattr(friday_chat, "_build_system_prompt", lambda **_kwargs: ("system", {"recall_count": 0, "recalled_rules": [], "recalled_edges": []}))
    monkeypatch.setattr(friday_chat, "resolve_provider_config", lambda *_args: {"configured": True, "base_url": "https://provider.test/v1", "api_key": "token", "models": ["test-model"]})
    monkeypatch.setattr(friday_chat, "_prioritize_models", lambda *_args, **_kwargs: ["test-model"])
    monkeypatch.setattr(friday_chat, "_get_pooled_llm_client", lambda: client)
    service = ArtifactService(ArtifactStore(tmp_path / "artifacts", tmp_path / "artifacts" / "catalogue.sqlite3"))

    async def collect_events():
        return [
            event
            async for event in friday_chat.stream_friday_chat(
                store,
                [{"role": "user", "content": "Create a text file"}],
                artifact_service=service,
                conversation_id="conversation-1",
                turn_id="server-turn-current",
            )
        ]

    try:
        events = asyncio.run(collect_events())
    finally:
        asyncio.run(client.aclose())

    artifact_event = next(data for name, data in events if name == "artifact")
    event_names = [name for name, _data in events]
    assert event_names.index("meta") < event_names.index("artifact")
    assert artifact_event["turn_id"] == "server-turn-current"
    assert artifact_event["artifact"]["turn_id"] == "server-turn-current"
    assert artifact_event["artifact"]["conversation_id"] == "conversation-1"


def test_local_ollama_api_chat_executes_artifact_tool_calls(tmp_path: Path, monkeypatch) -> None:
    import friday_chat

    tool_arguments = {
        "spec": {
            "format": "txt",
            "title": "Ollama artifact",
            "content": [{"type": "paragraph", "text": "From local tool loop"}],
        }
    }

    def ollama_response(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/chat"
        payload = json.loads(request.content)
        if payload["messages"][-1].get("role") == "tool":
            chunk = {"message": {"role": "assistant", "content": "The local file is ready."}, "done": True}
        else:
            chunk = {
                "message": {
                    "role": "assistant",
                    "tool_calls": [{"function": {"name": "create_artifact", "arguments": tool_arguments}}],
                },
                "done": True,
            }
        return httpx.Response(200, content=json.dumps(chunk) + "\n")

    client = httpx.AsyncClient(transport=httpx.MockTransport(ollama_response))
    monkeypatch.setattr(friday_chat, "_build_system_prompt", lambda **_kwargs: ("system", {"recall_count": 0, "recalled_rules": [], "recalled_edges": []}))
    monkeypatch.setattr(friday_chat, "resolve_provider_config", lambda *_args: {"configured": False, "base_url": "", "api_key": "", "models": []})
    monkeypatch.setattr(friday_chat, "probe_openclaw_gateway", lambda: asyncio.sleep(0, result=(False, None, None)))
    monkeypatch.setattr(friday_chat, "probe_ollama", lambda: asyncio.sleep(0, result=(True, ["local-model"])))
    monkeypatch.setattr(friday_chat.httpx, "AsyncClient", lambda *_args, **_kwargs: client)
    service = ArtifactService(ArtifactStore(tmp_path / "artifacts", tmp_path / "artifacts" / "catalogue.sqlite3"))
    store = type("Store", (), {"live_mode": False, "workspace_dir": tmp_path})()

    async def collect_events():
        return [
            event
            async for event in friday_chat.stream_friday_chat(
                store,
                [{"role": "user", "content": "Create a text file"}],
                artifact_service=service,
                conversation_id="conversation-ollama",
                turn_id="server-turn-ollama",
            )
        ]

    events = asyncio.run(collect_events())
    artifact_event = next(data for name, data in events if name == "artifact")
    done = next(data for name, data in events if name == "done")
    assert artifact_event["artifact"]["turn_id"] == "server-turn-ollama"
    assert done["full_text"] == "The local file is ready."
