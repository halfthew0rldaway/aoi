"""Bounded, opt-in live conversation check for temporal episodic recall.

Run with ``python bridge/eval_cognitive_memory.py`` from the repository root.
Uses a temporary workspace and synthetic memory; exits as skipped when no live
LLM provider is configured. It makes two model calls and reports provider usage.
"""

from __future__ import annotations

import asyncio
import json
import time
import tempfile
from datetime import timedelta
from pathlib import Path
from typing import Any

from chat_execution import TurnLimits
from friday_chat import _build_system_prompt, get_chat_status, stream_friday_chat
from learning_engine import SelfLearningEngine
from snapshot_store import SnapshotStore
from temporal_context import local_now


async def _ask(
    store: SnapshotStore,
    *,
    messages: list[dict[str, Any]],
    conversation_id: str,
    session_id: str,
) -> dict[str, Any]:
    prompt, _prompt_meta = _build_system_prompt(
        store=store,
        last_user_message=str(messages[-1].get("content") or ""),
        include_memory=True,
        include_pulse=False,
        include_graph=False,
        include_tasks=False,
        voice_mode=False,
        conversation_messages=messages,
        conversation_id=conversation_id,
    )
    started = time.monotonic()
    text = ""
    meta: dict[str, Any] = {}
    async for event, payload in stream_friday_chat(
        store=store,
        messages=messages,
        include_memory=True,
        include_pulse=False,
        include_graph=False,
        include_tasks=False,
        voice_mode=False,
        session_id=session_id,
        conversation_id=conversation_id,
        execution_limits=TurnLimits(max_model_calls=1, max_output_tokens=384, max_seconds=60),
    ):
        if event in {"delta", "token"}:
            text += str(payload.get("text") or payload.get("delta") or "")
        elif event == "meta":
            meta.update(payload)
        elif event == "done":
            text = str(payload.get("full_text") or text)
            meta.update(payload)
        elif event == "error":
            meta.setdefault("errors", []).append(str(payload.get("error") or "unknown error"))
    return {
        "text": text,
        "engine": meta.get("engine"),
        "model": meta.get("model"),
        "latency_ms": int((time.monotonic() - started) * 1000),
        "usage": meta.get("usage"),
        "context_chars": len(prompt),
    }


async def run_live_evaluation() -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="aoi-cognitive-eval-") as temporary:
        workspace = Path(temporary)
        (workspace / "memory").mkdir(parents=True, exist_ok=True)
        (workspace / "brain").mkdir(parents=True, exist_ok=True)
        (workspace / "brain" / "IDENTITY.md").write_text("Name: FRIDAY\nOwner: Bleu", encoding="utf-8")
        (workspace / "brain" / "SOUL.md").write_text("Be honest, concise, and grounded.", encoding="utf-8")
        store = SnapshotStore(workspace_dir=workspace, live_mode=False)
        status = await get_chat_status(store=store)
        if status.get("active_engine") not in {"remote_llm", "openclaw_gateway", "ollama"}:
            return {
                "ok": False,
                "skipped": True,
                "reason": f"No live LLM provider is available ({status.get('active_engine')}).",
            }

        now = local_now()
        episode_time = now - timedelta(days=2)
        user_message = "Buat coding dan proyek AOI, model AI apa yang sempat ingin kucoba dan kapan kita bahas?"
        messages = [
            {
                "role": "user",
                "id": "eval-current-message",
                "content": user_message,
                "created_at_ms": int(now.timestamp() * 1000),
            }
        ]
        before = await _ask(
            store,
            messages=messages,
            conversation_id="eval-current-room",
            session_id="eval-before",
        )

        learner = SelfLearningEngine(workspace, auto_init=False)
        learner.record_episode(
            user_message=(
                "Aku bilang mau mencoba model Sagara untuk coding dan proyek AOI. "
                "Tujuannya membandingkan kualitas coding, code completion, dan integrasi tool."
            ),
            source_platform="web",
            conversation_id="eval-earlier-room",
            message_id="eval-prior-message",
            source_timestamp=episode_time,
        )
        after = await _ask(
            SnapshotStore(workspace_dir=workspace, live_mode=False),
            messages=messages,
            conversation_id="eval-current-room",
            session_id="eval-after",
        )

        answer = after["text"].casefold()
        temporal_recall = any(
            marker in answer
            for marker in ("dua hari lalu", "two days ago", episode_time.date().isoformat())
        )
        accurate_recall = "sagara" in answer and temporal_recall
        return {
            "ok": accurate_recall,
            "skipped": False,
            "engine": after.get("engine") or status.get("active_engine"),
            "before": before,
            "after": after,
            "checks": {
                "recalled_named_model": "sagara" in answer,
                "used_supported_temporal_reference": temporal_recall,
                "review_for_false_timing_claims": any(term in answer for term in ("tadi", "kemarin")),
            },
        }


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run_live_evaluation()), ensure_ascii=False, indent=2))
