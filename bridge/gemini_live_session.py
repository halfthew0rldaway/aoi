"""Opt-In Gemini Live API (Native Bidirectional Speech-to-Speech) Adapter for Friday.

Strict governance & safety invariants:
- DEFAULT OFF: Remains inactive while `FRIDAY_GEMINI_VOICE_STATUS=disabled_temporarily`
  or unless `FRIDAY_VOICE_LIVE_MODE=gemini_live` is explicitly enabled by the owner.
- STRICT RESOURCE OWNERSHIP: Reads ONLY the single primary voice credential
  (`FRIDAY_VOICE_GEMINI_KEY_A`) via `voice_resource_manager._read_voice_env_map()`.
  Never rotates across free-tier Google accounts/projects, never exposes keys to
  frontend clients, logs, errors, or non-voice AOI workloads.
- ONE COORDINATOR: Tool declarations dispatch back into the existing authoritative
  `ConversationCoordinator` / Friday Desktop adapters — zero duplicate orchestrators.
- Zero extra heavy SDK dependencies: uses `websockets` directly against the official
  `BidiGenerateContent` WebSocket endpoint.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from voice_resource_manager import _read_voice_env_map

_LOG = logging.getLogger("aoi.voice.gemini_live")

DEFAULT_GEMINI_LIVE_MODEL = "models/gemini-2.5-flash-native-audio-preview-09-2025"
DEFAULT_GEMINI_LIVE_VOICE = "Aoede"
GEMINI_LIVE_WS_ENDPOINT = (
    "wss://generativelanguage.googleapis.com/ws/"
    "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
)

# Canonical Friday Desktop / AOI function declarations — routed strictly to ConversationCoordinator
GEMINI_LIVE_TOOLS: tuple[dict[str, Any], ...] = (
    {
        "name": "open_app",
        "description": "Open or focus a Windows desktop application (e.g. Spotify, Google Chrome, Microsoft Word).",
        "parameters": {
            "type": "OBJECT",
            "properties": {"app_name": {"type": "STRING"}},
            "required": ["app_name"],
        },
    },
    {
        "name": "spotify_play",
        "description": "Search and play a song, artist, or playlist natively inside the Spotify desktop app.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {"type": "STRING"},
                "artist": {"type": "STRING"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "youtube_play",
        "description": "Resolve and play a YouTube video in Chrome with playback verification.",
        "parameters": {
            "type": "OBJECT",
            "properties": {"query": {"type": "STRING"}},
            "required": ["query"],
        },
    },
    {
        "name": "media_control",
        "description": "Control active playback: pause, resume, next, previous, or status.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "enum": ["pause", "resume", "play_pause", "next", "previous", "status"],
                },
                "target_app": {"type": "STRING"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "manage_window",
        "description": "Minimize, maximize, restore, close, or move an app window across monitors.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING"},
                "target_app": {"type": "STRING"},
                "target_monitor": {"type": "STRING"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "inspect_desktop",
        "description": "Observe the active desktop/window state when visual context is needed.",
        "parameters": {
            "type": "OBJECT",
            "properties": {"target": {"type": "STRING"}},
        },
    },
)


def _load_primary_voice_key(env_map: dict[str, str] | None = None) -> str:
    env = env_map if env_map is not None else _read_voice_env_map()
    # Strictly primary_only voice credential — never rotate B/C to bypass quotas.
    return (env.get("FRIDAY_VOICE_GEMINI_KEY_A") or "").strip()


def get_gemini_live_status(env_map: dict[str, str] | None = None) -> dict[str, Any]:
    """Return non-secret readiness status for opt-in Gemini Live native speech-to-speech mode."""
    env = env_map if env_map is not None else _read_voice_env_map()
    gemini_status = (env.get("FRIDAY_GEMINI_VOICE_STATUS") or os.getenv("FRIDAY_GEMINI_VOICE_STATUS") or "disabled_temporarily").strip().lower()
    live_mode = (env.get("FRIDAY_VOICE_LIVE_MODE") or os.getenv("FRIDAY_VOICE_LIVE_MODE") or "").strip().lower()
    model = (env.get("FRIDAY_GEMINI_LIVE_MODEL") or os.getenv("FRIDAY_GEMINI_LIVE_MODEL") or DEFAULT_GEMINI_LIVE_MODEL).strip()
    voice_name = (env.get("FRIDAY_GEMINI_LIVE_VOICE") or os.getenv("FRIDAY_GEMINI_LIVE_VOICE") or DEFAULT_GEMINI_LIVE_VOICE).strip()
    key_present = bool(_load_primary_voice_key(env))
    opted_in = live_mode == "gemini_live"
    allowed = gemini_status != "disabled_temporarily"
    ready = bool(opted_in and allowed and key_present)
    if not allowed:
        reason = "gemini_voice_disabled_temporarily"
    elif not opted_in:
        reason = "not_opted_in"
    elif not key_present:
        reason = "primary_voice_credential_missing"
    else:
        reason = "ready"
    return {
        "provider": "gemini_live",
        "ready": ready,
        "opted_in": opted_in,
        "gemini_voice_status": gemini_status,
        "credential_present": key_present,
        "credential_policy": "primary_only",
        "model": model,
        "voice_name": voice_name,
        "tool_count": len(GEMINI_LIVE_TOOLS),
        "reason": reason,
    }


def build_setup_message(
    *,
    model: str = DEFAULT_GEMINI_LIVE_MODEL,
    voice_name: str = DEFAULT_GEMINI_LIVE_VOICE,
    system_instruction: str = "",
    tools: tuple[dict[str, Any], ...] = GEMINI_LIVE_TOOLS,
) -> dict[str, Any]:
    """Construct the initial `BidiGenerateContent` setup frame."""
    instruction = system_instruction.strip() or (
        "You are Friday, Bleu's relaxed, concise, witty bilingual (English & Indonesian) desktop assistant. "
        "Keep spoken replies brief and natural. Use tool calls immediately for desktop, Spotify, YouTube, "
        "and window actions instead of explaining steps."
    )
    return {
        "setup": {
            "model": model,
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {
                        "prebuiltVoiceConfig": {"voiceName": voice_name}
                    }
                },
            },
            "systemInstruction": {"parts": [{"text": instruction}]},
            "tools": [{"functionDeclarations": list(tools)}],
            "inputAudioTranscription": {},
            "outputAudioTranscription": {},
        }
    }


def encode_pcm16_input(pcm16_bytes: bytes, *, sample_rate: int = 16000) -> dict[str, Any]:
    """Encode a 16 kHz mono PCM16 chunk for Gemini Live realtime uplink."""
    return {
        "realtimeInput": {
            "mediaChunks": [
                {
                    "mimeType": f"audio/pcm;rate={int(sample_rate)}",
                    "data": base64.b64encode(pcm16_bytes).decode("ascii"),
                }
            ]
        }
    }


def parse_server_message(raw: str | bytes) -> dict[str, Any]:
    """Normalize one Gemini Live server message into typed audio / transcript / barge-in / tool events."""
    data = json.loads(raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw)
    out: dict[str, Any] = {
        "audio_chunks": [],
        "input_transcript": "",
        "output_transcript": "",
        "interrupted": False,
        "turn_complete": False,
        "tool_calls": [],
        "setup_complete": "setupComplete" in data,
    }
    sc = data.get("serverContent")
    if isinstance(sc, dict):
        if sc.get("interrupted"):
            out["interrupted"] = True
        if sc.get("turnComplete"):
            out["turn_complete"] = True
        in_tx = sc.get("inputTranscription")
        if isinstance(in_tx, dict) and in_tx.get("text"):
            out["input_transcript"] = str(in_tx["text"])
        out_tx = sc.get("outputTranscription")
        if isinstance(out_tx, dict) and out_tx.get("text"):
            out["output_transcript"] = str(out_tx["text"])
        mt = sc.get("modelTurn")
        if isinstance(mt, dict):
            for part in mt.get("parts") or []:
                if not isinstance(part, dict):
                    continue
                inline = part.get("inlineData")
                if isinstance(inline, dict) and inline.get("data"):
                    mime = str(inline.get("mimeType") or "audio/pcm;rate=24000")
                    if mime.startswith("audio/"):
                        out["audio_chunks"].append({"mime_type": mime, "data_b64": str(inline["data"])})
    tc = data.get("toolCall")
    if isinstance(tc, dict):
        for fc in tc.get("functionCalls") or []:
            if isinstance(fc, dict) and fc.get("name"):
                out["tool_calls"].append(
                    {
                        "id": str(fc.get("id") or ""),
                        "name": str(fc["name"]),
                        "args": fc.get("args") if isinstance(fc.get("args"), dict) else {},
                    }
                )
    return out


def build_tool_response_message(responses: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "toolResponse": {
            "functionResponses": [
                {
                    "id": str(r.get("id") or ""),
                    "name": str(r.get("name") or ""),
                    "response": r.get("response") if isinstance(r.get("response"), dict) else {"result": r.get("response")},
                }
                for r in responses
            ]
        }
    }


ToolDispatcher = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]


@dataclass
class GeminiLiveSession:
    """Managed single-session bidirectional WebSocket client for opt-in Gemini Live voice."""

    on_event: Callable[[dict[str, Any]], Awaitable[None]]
    dispatch_tool: ToolDispatcher
    system_instruction: str = ""
    env_map: dict[str, str] | None = None

    async def run(self, pcm_queue: asyncio.Queue[bytes | None], *, stop_event: asyncio.Event | None = None) -> dict[str, Any]:
        status = get_gemini_live_status(self.env_map)
        if not status["ready"]:
            return {"ok": False, "status": status["reason"]}

        import websockets  # type: ignore[import-not-found]

        api_key = _load_primary_voice_key(self.env_map)
        ws_url = f"{GEMINI_LIVE_WS_ENDPOINT}?key={api_key}"
        setup = build_setup_message(
            model=status["model"],
            voice_name=status["voice_name"],
            system_instruction=self.system_instruction,
        )
        try:
            async with websockets.connect(ws_url, open_timeout=8.0, ping_interval=15.0, close_timeout=2.0) as ws:
                await ws.send(json.dumps(setup))

                async def _sender() -> None:
                    while True:
                        if stop_event is not None and stop_event.is_set():
                            break
                        chunk = await pcm_queue.get()
                        if chunk is None:
                            break
                        await ws.send(json.dumps(encode_pcm16_input(chunk)))

                async def _receiver() -> None:
                    async for raw in ws:
                        if stop_event is not None and stop_event.is_set():
                            break
                        parsed = parse_server_message(raw)
                        await self.on_event(parsed)
                        if parsed["tool_calls"]:
                            resps = []
                            for call in parsed["tool_calls"]:
                                try:
                                    res = await self.dispatch_tool(call["name"], call["args"])
                                except Exception as exc:
                                    res = {"ok": False, "error": str(exc)[:180]}
                                resps.append({"id": call["id"], "name": call["name"], "response": res})
                            await ws.send(json.dumps(build_tool_response_message(resps)))

                send_task = asyncio.create_task(_sender())
                recv_task = asyncio.create_task(_receiver())
                done, pending = await asyncio.wait({send_task, recv_task}, return_when=asyncio.FIRST_COMPLETED)
                for p in pending:
                    p.cancel()
                for d in done:
                    _ = d.exception()
            return {"ok": True, "status": "closed"}
        except Exception as exc:
            # Never log raw URL or query string containing API key!
            _LOG.warning("gemini_live_session_error type=%s", type(exc).__name__)
            return {"ok": False, "status": f"error:{type(exc).__name__}"}
