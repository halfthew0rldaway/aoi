"""
Phase 8 & 9 — Controlled Evaluation, Shadow Eval, Correction Signals & Cross-Channel Unification Tests.
"""

from __future__ import annotations

import asyncio
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from brain_notes import SecondBrainStore  # noqa: E402
from eval_nlp_pipeline import BENCHMARK_DATASET_V1, redact_sensitive_text  # noqa: E402
from nlp_engine import DEFAULT_TZ  # noqa: E402
from personal_os import PersonalOSEngine  # noqa: E402
from unified_pos import UnifiedPersonalOS  # noqa: E402

REF_NOW = datetime(2026, 12, 17, 10, 0, 0, tzinfo=DEFAULT_TZ)


class _FakePocketDockRepo:
    def __init__(self) -> None:
        self.tasks: list[dict[str, Any]] = []

    async def list_tasks(self) -> dict[str, Any]:
        return {"reachable": True, "source": "pocketdock", "tasks": list(self.tasks)}

    async def push_tasks(self, incoming: list[dict[str, Any]]) -> dict[str, Any]:
        by_id = {str(t["id"]): t for t in self.tasks}
        for item in incoming:
            by_id[str(item["id"])] = item
        self.tasks = list(by_id.values())
        return {"reachable": True, "source": "pocketdock", "applied": len(incoming), "tasks": list(self.tasks)}


def _build_upos(tmp_path: Path) -> tuple[UnifiedPersonalOS, _FakePocketDockRepo]:
    pos = PersonalOSEngine(tmp_path)
    brain = SecondBrainStore(tmp_path)
    repo = _FakePocketDockRepo()
    upos = UnifiedPersonalOS(pocketdock_repository=repo, personal_os=pos, second_brain=brain, tz=DEFAULT_TZ)
    return upos, repo


def test_phase8_shadow_eval_zero_mutations_correction_signals_and_benchmark(tmp_path: Path) -> None:
    upos, repo = _build_upos(tmp_path)

    # 1. Shadow evaluation NEVER performs real mutations!
    shadow = upos.evaluator.run_shadow_eval(
        "Besok jam 7 pagi bangun, terus jam 9 ada kelas, ingetin 30 menit sebelum, dan tiap Senin malam nyicil skripsi.",
        source_channel="telegram",
        now=REF_NOW,
    )
    assert shadow["ok"] is True
    assert shadow["shadow_only"] is True
    assert shadow["mutated"] is False
    assert shadow["valid"] is True
    assert len(repo.tasks) == 0  # Zero tasks created!
    assert len(upos.retrieve_memories("kelas")) == 0  # Zero memory mutations!

    # 2. User correction signal logged with secret redaction & ZERO silent memory rewrite!
    assert "[REDACTED]" in redact_sensitive_text("token sk-secret1234567890abcd leaked")
    corr = upos.evaluator.log_correction_signal(
        predicted_intents=["CREATE_TASK"],
        corrected_intent="CAPTURE_IDEA",
        source_channel="discord",
        confidence=0.62,
        note="user said password=supersecret123",
    )
    assert corr["ok"] is True
    assert corr["applied_to_memory"] is False
    signals = upos.evaluator.list_signals(signal_type="user_correction")
    assert len(signals) == 1
    assert signals[0]["applied_to_memory"] is False
    assert "supersecret123" not in str(signals[0]["entity_refs"])
    assert len(upos.retrieve_memories("")) == 0

    # 3. Versioned 35-case benchmark reports metrics & detects regressions cleanly
    report = upos.evaluator.run_benchmark_suite(BENCHMARK_DATASET_V1, now=REF_NOW)
    assert report["ok"] is True
    assert report["total_cases"] == 35
    assert report["exact_match_rate"] >= 0.95
    assert report["false_positive_mutations"] == 0
    assert report["regression_detected"] is False

    # Synthetic regression detection check
    reg = upos.evaluator.run_benchmark_suite(
        [{"text": "Catet ide gw buat API", "expected_intent": "DELETE_TASK", "mutates": True}],
        now=REF_NOW,
        min_accuracy=0.95,
    )
    assert reg["regression_detected"] is True
    assert reg["failure_taxonomy"].get("intent_mismatch") == 1


def test_phase9_cross_channel_equivalence_clarification_isolation_and_idempotency(tmp_path: Path) -> None:
    async def run() -> None:
        upos, repo = _build_upos(tmp_path)

        # 1. Unsupported channel fails explicitly without affecting other channels
        bad = await upos.handle_channel_request("Ingetin gw besok", channel="carrier_pigeon", now=REF_NOW)
        assert bad["ok"] is False
        assert bad["error"] == "unsupported_channel:carrier_pigeon"

        # 2. Same multi-intent request across Telegram & WhatsApp produces identical intent & deduplicates cleanly
        sentence = "Besok jam 7 pagi bangun, terus jam 9 ada kelas, ingetin 30 menit sebelum, dan tiap Senin malam nyicil skripsi."
        tg_res = await upos.handle_channel_request(sentence, channel="telegram", thread_id="tg-1", now=REF_NOW, shadow_eval=True)
        assert tg_res["ok"] and tg_res["originating_channel"] == "telegram"
        assert tg_res["intent"] == "MULTI_ENTITY_CREATE"
        assert len(repo.tasks) == 2

        # Retry via WhatsApp (cross-channel duplicate delivery) -> deduplicated, zero duplicate records!
        wa_dup = await upos.handle_channel_request(sentence, channel="whatsapp", thread_id="wa-1", now=REF_NOW)
        assert wa_dup["ok"] and wa_dup["originating_channel"] == "whatsapp"
        assert wa_dup.get("deduplicated") is True
        assert len(repo.tasks) == 2

        # 3. Cross-channel owner DM clarification: start on Telegram, resume on Discord, isolated from Group!
        ask_tg = await upos.handle_channel_request(
            "Ingetin gw bayar listrik besok",
            channel="telegram",
            thread_id="tg-dm-owner",
            owner_id="bleu",
            is_group=False,
            now=REF_NOW,
        )
        assert ask_tg["needs_clarification"] is True

        # Group conversation MUST NOT inherit owner's private pending clarification!
        grp_try = await upos.handle_channel_request(
            "Sore aja",
            channel="discord",
            thread_id="dc-public-1",
            owner_id="bleu",
            is_group=True,
            now=REF_NOW,
        )
        assert grp_try.get("intent") != "CLARIFICATION_RESOLVED"
        assert len(repo.tasks) == 2

        # Authorized owner resumes on Discord DM -> creates exact single task & replies via Discord!
        dc_done = await upos.handle_channel_request(
            "Sore aja",
            channel="discord",
            thread_id="dc-dm-owner",
            owner_id="bleu",
            is_group=False,
            now=REF_NOW,
        )
        assert dc_done["ok"] is True
        assert dc_done["intent"] == "CLARIFICATION_RESOLVED"
        assert dc_done["originating_channel"] == "discord"
        assert len(repo.tasks) == 3

        # 4. Voice and AOI Web enforce identical confirmation boundaries on financial entries
        voice_tx = await upos.handle_channel_request(
            "Gw tadi beli makan 35 ribu sama bensin 50 ribu.",
            channel="desktop_voice",
            thread_id="voice-1",
            now=REF_NOW,
        )
        web_tx = await upos.handle_channel_request(
            "Gw tadi beli makan 35 ribu sama bensin 50 ribu.",
            channel="aoi_web",
            thread_id="web-1",
            now=REF_NOW,
        )
        assert voice_tx["requires_confirmation"] is True
        assert web_tx["requires_confirmation"] is True
        assert voice_tx["intent"] == web_tx["intent"] == "RECORD_TRANSACTION"

    asyncio.run(run())
