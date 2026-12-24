"""Local-only wake-word abstraction layered on top of Friday's existing wake matcher.

Upstream MiniSkydive has NO wake-word engine. This module provides:
- `DisabledWakeWordProvider` when wakeword_enabled is False
- `PhraseWakeWordAdapter` for local-only text-hint gating (anti-repeat cooldown + mic disable)
- Honest readiness check for optional acoustic `openwakeword` backend (never simulates acoustic detection)
"""
from __future__ import annotations

import importlib.util
import re
import time
from dataclasses import dataclass
from typing import Protocol

from ..configuration.flags import MiniSkydiveFlags


@dataclass(frozen=True)
class WakeWordHit:
    matched: bool
    phrase: str
    remainder: str
    confidence: float
    reason: str
    is_local_only: bool = True


class WakeWordProvider(Protocol):
    name: str

    def evaluate_text_hint(self, text: str, *, now_ms: int | None = None) -> WakeWordHit: ...
    def reset(self) -> None: ...


class DisabledWakeWordProvider:
    name = "disabled"

    def evaluate_text_hint(self, text: str, *, now_ms: int | None = None) -> WakeWordHit:
        return WakeWordHit(False, "", "", 0.0, "wakeword_disabled", True)

    def reset(self) -> None:
        return None


class PhraseWakeWordAdapter:
    """Local phrase matcher with anti-repeat cooldown & global mic disable enforcement."""

    name = "local_phrase_adapter"

    def __init__(
        self,
        *,
        enabled: bool = False,
        mic_enabled: bool = True,
        phrases: tuple[str, ...] = ("hey friday", "hei friday", "hi friday", "ok friday", "friday"),
        cooldown_ms: int = 2500,
        sensitivity: float = 0.65,
    ) -> None:
        self.enabled = enabled
        self.mic_enabled = mic_enabled
        self.phrases = tuple(p.strip().lower() for p in phrases if p.strip())
        self.cooldown_ms = max(500, cooldown_ms)
        self.sensitivity = max(0.1, min(1.0, sensitivity))
        self._last_hit_ms = 0

    def reset(self) -> None:
        self._last_hit_ms = 0

    def evaluate_text_hint(
        self,
        text: str,
        *,
        now_ms: int | None = None,
        confidence: float = 0.9,
    ) -> WakeWordHit:
        if not self.enabled:
            return WakeWordHit(False, "", "", 0.0, "wakeword_disabled", True)
        if not self.mic_enabled:
            return WakeWordHit(False, "", "", 0.0, "mic_disabled", True)
        if confidence < self.sensitivity:
            return WakeWordHit(False, "", "", confidence, "below_sensitivity", True)

        now = now_ms if now_ms is not None else int(time.time() * 1000)
        if self._last_hit_ms > 0 and (now - self._last_hit_ms) < self.cooldown_ms:
            return WakeWordHit(False, "", "", confidence, "cooldown_active", True)

        norm = re.sub(r"[.,!?]+", " ", (text or "").lower())
        norm = re.sub(r"\s+", " ", norm).strip()
        if not norm:
            return WakeWordHit(False, "", "", 0.0, "empty_input", True)

        for phrase in sorted(self.phrases, key=len, reverse=True):
            pat = re.compile(rf"(?:^|\b){re.escape(phrase)}(?:\b|$)")
            m = pat.search(norm)
            if m:
                remainder = norm[m.end() :].strip()
                self._last_hit_ms = now
                return WakeWordHit(True, phrase, remainder, confidence, "matched", True)
        return WakeWordHit(False, "", "", confidence, "no_match", True)


def acoustic_wakeword_status() -> dict[str, object]:
    """Honest capability check for raw-audio acoustic wake-word & streaming ASR detection."""
    from pathlib import Path

    has_sherpa = bool(importlib.util.find_spec("sherpa_onnx"))
    has_oww = bool(importlib.util.find_spec("openwakeword"))
    has_sd = bool(importlib.util.find_spec("sounddevice"))
    models_root = Path(__file__).resolve().parents[1] / ".runtime" / "models"
    kws_dir = models_root / "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01"
    asr_dir = models_root / "sherpa-onnx-streaming-zipformer-en-2023-06-26"
    kws_model_ready = kws_dir.is_dir() and (kws_dir / "tokens.txt").is_file() and (kws_dir / "bpe.model").is_file()
    asr_model_ready = asr_dir.is_dir() and (asr_dir / "tokens.txt").is_file()
    return {
        "sherpa_onnx_installed": has_sherpa,
        "openwakeword_installed": has_oww,
        "sounddevice_installed": has_sd,
        "kws_model_ready": kws_model_ready,
        "streaming_asr_ready": asr_model_ready,
        "acoustic_model_ready": bool(has_sherpa and has_sd and kws_model_ready),
        "primary_provider": "sherpa_onnx_zipformer_kws_3.3m" if (has_sherpa and kws_model_ready) else "local_phrase_adapter",
        "fallback": "local_phrase_adapter_plus_ptt",
    }


def build_wakeword_provider(flags: MiniSkydiveFlags, *, mic_enabled: bool = True) -> WakeWordProvider:
    if not flags.enabled or not flags.wakeword_enabled:
        return DisabledWakeWordProvider()
    return PhraseWakeWordAdapter(enabled=True, mic_enabled=mic_enabled)
