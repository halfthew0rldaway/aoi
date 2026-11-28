"""Bounded Live DeepSeek End-to-End Before/After Cognitive Evaluation."""

from __future__ import annotations

import asyncio
import json
import tempfile
import time
from pathlib import Path
from typing import Any

from brain_notes import SecondBrainStore
from friday_chat import get_chat_status, stream_friday_chat
from learning_engine import SelfLearningEngine
from snapshot_store import SnapshotStore


async def _ask_live(store: SnapshotStore, prompt: str) -> tuple[str, dict[str, Any], int]:
    t0 = time.monotonic()
    full_text = ""
    meta: dict[str, Any] = {}
    async for ev, payload in stream_friday_chat(
        store=store,
        messages=[{"role": "user", "content": prompt}],
        include_memory=True,
        include_pulse=False,
        include_graph=True,
        include_tasks=False,
        voice_mode=False,
    ):
        if ev == "meta":
            meta.update(payload)
        elif ev == "token":
            full_text += str(payload.get("delta") or "")
        elif ev == "done":
            full_text = str(payload.get("full_text") or full_text)
            meta.update(payload)
    return full_text, meta, int((time.monotonic() - t0) * 1000)


async def run_live_evaluation() -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        ws = Path(tmp)
        (ws / "memory").mkdir(parents=True, exist_ok=True)
        (ws / "brain").mkdir(parents=True, exist_ok=True)
        (ws / "brain" / "IDENTITY.md").write_text("Name: FRIDAY\nOwner: Bleu", encoding="utf-8")
        (ws / "brain" / "SOUL.md").write_text("Honest, tactical, concise assistant.", encoding="utf-8")

        store = SnapshotStore(workspace_dir=ws, live_mode=False)
        status = await get_chat_status(store=store)
        if status.get("active_engine") not in {"remote_llm", "openclaw_gateway", "ollama"}:
            return {"ok": False, "skipped": True, "reason": f"No live LLM active ({status.get('active_engine')})"}

        # 1. Before learning: unknown internal fact
        q = "Apa batas suhu pause GPU di aturan Project Helios AOI?"
        before_txt, before_meta, before_ms = await _ask_live(store, q)
        before_had_answer = "78" in before_txt and "helios" in before_txt.lower()

        # 2. Learning event: ingest into Second Brain + Personal Memory + run cognitive cycle
        sb = SecondBrainStore(ws, auto_init=False)
        sb.upsert_note(
            note_key="note:project-helios",
            source_type="markdown",
            title="Project Helios GPU Policy",
            folder_label="Engineering",
            file_path=str(ws / "helios.md"),
            content="Aturan Project Helios AOI: GPU RTX 2060 harus throttle di 70C dan pause di 78C.",
        )
        learner = SelfLearningEngine(ws, auto_init=False)
        learner.observe_interaction_style("Tolong jawab lebih singkat dan to the point ya", source="chat")
        cycle = learner.run_cognitive_cycle(second_brain=sb, mode="manual")

        # 3. After learning (fresh SnapshotStore simulating restart)
        store_after = SnapshotStore(workspace_dir=ws, live_mode=False)
        after_txt, after_meta, after_ms = await _ask_live(store_after, q)
        after_correct = "78" in after_txt and ("70" in after_txt or "throttle" in after_txt.lower() or "helios" in after_txt.lower())

        return {
            "ok": after_correct,
            "engine": after_meta.get("engine"),
            "model": after_meta.get("model"),
            "before": {"answered_with_78c": before_had_answer, "latency_ms": before_ms, "preview": before_txt[:180]},
            "learning_cycle": {"personality_applied": cycle.get("personality_applied"), "duration_ms": cycle.get("duration_ms")},
            "after": {"answered_accurately": after_correct, "latency_ms": after_ms, "preview": after_txt[:220]},
        }


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run_live_evaluation()), indent=2, ensure_ascii=False))
