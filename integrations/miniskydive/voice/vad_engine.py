"""Lightweight CPU-only Silero VAD gate powered by existing `sherpa-onnx`.

Zero extra pip dependencies, zero GPU VRAM, ~643 KB model stored outside `C:`.
Degrades transparently to `available=False` (energy + vocal-band fallback) if
the ONNX model is missing or encounters repeated runtime errors.
"""
from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Any

import numpy as np

_LOG = logging.getLogger("friday.miniskydive.vad")

SAMPLE_RATE = 16000
WINDOW_SAMPLES = 512  # 32ms @ 16kHz — matches Silero VAD & daemon FRAME_SAMPLES
_LOCAL_SILERO_MODEL = Path(__file__).resolve().parents[1] / ".runtime" / "models" / "silero_vad.onnx"
_SIBLING_SILERO_MODEL = (
    Path(__file__).resolve().parents[4]
    / "aoi-miniskydive"
    / "integrations"
    / "miniskydive"
    / ".runtime"
    / "models"
    / "silero_vad.onnx"
)
DEFAULT_SILERO_VAD_MODEL = (
    _LOCAL_SILERO_MODEL if _LOCAL_SILERO_MODEL.is_file() else _SIBLING_SILERO_MODEL
)
_MAX_CONSECUTIVE_ERRORS = 3


class SileroVadGate:
    """Thread-safe neural voice-activity gate for barge-in & listening endpointing."""

    def __init__(
        self,
        *,
        model_path: Path | str | None = None,
        threshold: float = 0.50,
        min_speech_duration_s: float = 0.09,
        min_silence_duration_s: float = 0.32,
        sample_rate: int = SAMPLE_RATE,
    ) -> None:
        env_path = (os.environ.get("FRIDAY_SILERO_VAD_MODEL") or "").strip()
        self.model_path = Path(model_path or env_path or DEFAULT_SILERO_VAD_MODEL)
        self.threshold = max(0.15, min(0.95, float(threshold)))
        self.min_speech_duration_s = max(0.03, min(1.0, float(min_speech_duration_s)))
        self.min_silence_duration_s = max(0.10, min(2.0, float(min_silence_duration_s)))
        self.sample_rate = int(sample_rate)

        self._lock = threading.Lock()
        self._vad: Any = None
        self._disabled_reason: str | None = None
        self._consecutive_errors = 0
        self.speech_frames = 0
        self.noise_frames_rejected = 0
        self.total_errors = 0
        self._last_is_speech = False

    def load(self) -> bool:
        """Load the Silero ONNX model once on CPU (1 thread). Never raises."""
        with self._lock:
            if self._vad is not None:
                return True
            if self._disabled_reason is not None:
                return False
            if not self.model_path.is_file():
                self._disabled_reason = f"model_missing:{self.model_path.name}"
                _LOG.info("silero_vad_unavailable reason=%s path=%s", self._disabled_reason, self.model_path)
                return False
            try:
                import sherpa_onnx  # type: ignore[import-not-found]

                cfg = sherpa_onnx.VadModelConfig()
                cfg.silero_vad.model = str(self.model_path)
                cfg.silero_vad.threshold = self.threshold
                cfg.silero_vad.min_silence_duration = self.min_silence_duration_s
                cfg.silero_vad.min_speech_duration = self.min_speech_duration_s
                cfg.silero_vad.window_size = WINDOW_SAMPLES
                cfg.sample_rate = self.sample_rate
                cfg.num_threads = 1
                cfg.provider = "cpu"
                self._vad = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=6)
                _LOG.info("silero_vad_loaded model=%s thresh=%.2f", self.model_path.name, self.threshold)
                return True
            except Exception as exc:
                self._disabled_reason = f"load_failed:{type(exc).__name__}"
                self.total_errors += 1
                _LOG.warning("silero_vad_load_failed err=%s", exc)
                return False

    def is_available(self) -> bool:
        with self._lock:
            return self._vad is not None

    def process_frame(self, samples: np.ndarray) -> bool | None:
        """Feed one mono float32 frame; returns `True`/`False` when Silero is active, or `None` for fallback."""
        with self._lock:
            vad = self._vad
            if vad is None:
                return None
            try:
                arr = np.asarray(samples, dtype=np.float32).reshape(-1)
                if arr.size == 0:
                    return self._last_is_speech
                vad.accept_waveform(arr)
                detected = bool(vad.is_speech_detected())
                # Drain completed segments promptly so internal ring buffer stays bounded
                while not vad.empty():
                    vad.pop()
                self._consecutive_errors = 0
                self._last_is_speech = detected
                if detected:
                    self.speech_frames += 1
                else:
                    self.noise_frames_rejected += 1
                return detected
            except Exception as exc:
                self.total_errors += 1
                self._consecutive_errors += 1
                if self._consecutive_errors >= _MAX_CONSECUTIVE_ERRORS:
                    self._vad = None
                    self._disabled_reason = f"runtime_error:{type(exc).__name__}"
                    _LOG.warning("silero_vad_disabled_after_errors err=%s", exc)
                return None

    def reset(self) -> None:
        with self._lock:
            self._last_is_speech = False
            if self._vad is not None:
                try:
                    self._vad.reset()
                except Exception:
                    pass

    def status(self) -> dict[str, Any]:
        with self._lock:
            avail = self._vad is not None
            return {
                "available": avail,
                "backend": "silero_onnx" if avail else "energy_fallback",
                "model_path": str(self.model_path),
                "threshold": self.threshold,
                "last_is_speech": self._last_is_speech,
                "speech_frames": self.speech_frames,
                "noise_frames_rejected": self.noise_frames_rejected,
                "total_errors": self.total_errors,
                "disabled_reason": self._disabled_reason,
            }
