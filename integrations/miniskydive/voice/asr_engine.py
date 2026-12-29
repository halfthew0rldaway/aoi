"""Real offline English streaming ASR engine powered by sherpa-onnx Zipformer Transducer.

- True chunk-by-chunk partial streaming with built-in endpoint detection.
- CPU-only int8 ONNX inference (0 GPU VRAM, ~100-180 MB RAM).
- Formats uppercase Zipformer output into natural capitalized English with basic command/question punctuation.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .kws_engine import resolve_models_root

_LOG = logging.getLogger("friday.miniskydive.asr")

DEFAULT_ASR_MODEL_DIR = (
    resolve_models_root() / "sherpa-onnx-streaming-zipformer-en-2023-06-26"
)
SAMPLE_RATE = 16000

_PROPER_REPLACEMENTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bv\.?\s*s\.?\s*co(?:de|at)\b", re.I), "VS Code"),
    (re.compile(r"\bvisual studio co(?:de|at)\b", re.I), "Visual Studio Code"),
    (re.compile(r"\bgoogle chrome\b", re.I), "Google Chrome"),
    (re.compile(r"\b(open|launch|start|use|switch to|focus)\s+(?:crowb?|crown|crew|crone)\b", re.I), r"\1 Chrome"),
    (re.compile(r"\bchrome\b|\bcrone\b", re.I), "Chrome"),
    (re.compile(r"\bfire\s*fox\b", re.I), "Firefox"),
    (re.compile(r"\bmozilla\b", re.I), "Mozilla"),
    (re.compile(r"\bspot+ify\b|\bspot\s+if\s+(?:i|eye)\b", re.I), "Spotify"),
    (re.compile(r"\bdiscord\b", re.I), "Discord"),
    (re.compile(r"\byoutube\b", re.I), "YouTube"),
    (re.compile(r"\bgithub\b", re.I), "GitHub"),
    (re.compile(r"\bgmail\b", re.I), "Gmail"),
    (re.compile(r"\bfriday\b", re.I), "Friday"),
    (re.compile(r"\baoi\b", re.I), "AOI"),
    (re.compile(r"\b(?:ryzen|ris(?:en|ing))\s+process\s*or\b", re.I), "Ryzen processor"),
    (re.compile(r"\bryzen\b|\bris(?:en|ing)\b(?=\s+(?:processor|cpu|benchmark))", re.I), "Ryzen"),
    (re.compile(r"\bprocess\s+or\b", re.I), "processor"),
    (re.compile(r"\bto\s+morrow\b", re.I), "tomorrow"),
    (re.compile(r"\br\.?\s*t\.?\s*x\.?\b", re.I), "RTX"),
    (re.compile(r"\bnotepad\b", re.I), "Notepad"),
    (re.compile(r"\bexplorer\b", re.I), "Explorer"),
    (re.compile(r"\bterminal\b", re.I), "Terminal"),
    (re.compile(r"\bwindows\b", re.I), "Windows"),
    (re.compile(r"\bfrance\b", re.I), "France"),
    (re.compile(r"\bswitched to\b", re.I), "switch to"),
    (re.compile(r"\bi\b"), "I"),
)

_DEFAULT_HOTWORDS: tuple[str, ...] = (
    "CHROME",
    "GOOGLE CHROME",
    "FIREFOX",
    "SPOTIFY",
    "VS CODE",
    "VISUAL STUDIO CODE",
    "DISCORD",
    "YOUTUBE",
    "GITHUB",
    "GMAIL",
    "FRIDAY",
    "RYZEN",
    "PROCESSOR",
    "BENCHMARKS",
    "TOMORROW",
    "EIGHT",
    "WAIT",
    "VOLUME",
    "MUTE",
    "UNMUTE",
    "INSTEAD",
    "ALKALINE",
    "TRIO",
    "PLAYLIST",
    "TELEGRAM",
    "NOTEPAD",
    "CALCULATOR",
    "TERMINAL",
    "LONGER",
    "SHORTER",
    "MINUTES",
    "ACTUALLY",
    "MEANT",
)

_QUESTION_START_RE = re.compile(
    r"^(?:what|why|how|when|where|who|which|can|could|would|should|do|does|did|is|are|will)\b",
    re.I,
)


def format_english_transcript(raw: str, *, is_final: bool = False) -> str:
    txt = re.sub(r"\s+", " ", (raw or "").strip())
    if not txt:
        return ""
    txt = txt.lower()
    for pat, repl in _PROPER_REPLACEMENTS:
        txt = pat.sub(repl, txt)
    txt = txt[0].upper() + txt[1:]
    if is_final and txt[-1] not in ".!?":
        txt += "?" if _QUESTION_START_RE.match(txt) else "."
    return txt


@dataclass(frozen=True)
class StreamingASREvent:
    text: str
    raw_text: str
    is_final: bool
    is_endpoint: bool
    elapsed_ms: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _find_model_file(model_dir: Path, prefix: str) -> Path | None:
    int8_matches = sorted(model_dir.glob(f"{prefix}*.int8.onnx"))
    if int8_matches:
        return int8_matches[0]
    fp_matches = sorted(model_dir.glob(f"{prefix}*.onnx"))
    if fp_matches:
        return fp_matches[0]
    return None


class SherpaOnnxStreamingEnglishASR:
    """Streaming English Zipformer transducer with online endpoint detection."""

    name = "sherpa_onnx_streaming_zipformer_en"

    def __init__(
        self,
        *,
        model_dir: Path | str | None = None,
        num_threads: int = 3,
        rule1_min_trailing_silence: float = 2.2,
        rule2_min_trailing_silence: float = 1.05,
        rule3_min_utterance_length: float = 22.0,
    ) -> None:
        self.model_dir = Path(model_dir) if model_dir else DEFAULT_ASR_MODEL_DIR
        self.num_threads = max(1, min(6, int(num_threads)))
        self.rule1_min_trailing_silence = rule1_min_trailing_silence
        self.rule2_min_trailing_silence = rule2_min_trailing_silence
        self.rule3_min_utterance_length = rule3_min_utterance_length

        self._lock = threading.Lock()
        self._recognizer: Any = None
        self._stream: Any = None
        self._hotwords_file: Path | None = None
        self._last_partial = ""
        self._turn_started_at = 0.0
        self._load_error: str | None = None

    def _is_installed(self) -> bool:
        try:
            import sherpa_onnx  # noqa: F401

            return True
        except ImportError:
            return False

    def _model_files(self) -> tuple[Path, Path, Path, Path] | None:
        if not self.model_dir.is_dir():
            return None
        enc = _find_model_file(self.model_dir, "encoder")
        dec = _find_model_file(self.model_dir, "decoder")
        joi = _find_model_file(self.model_dir, "joiner")
        tok = self.model_dir / "tokens.txt"
        if enc and dec and joi and tok.is_file():
            return enc, dec, joi, tok
        return None

    def is_model_ready(self) -> bool:
        return self._model_files() is not None

    def load(self) -> bool:
        with self._lock:
            return self._load_unlocked()

    def _load_unlocked(self) -> bool:
        if self._recognizer is not None:
            return True
        if not self._is_installed():
            self._load_error = "sherpa_onnx_not_installed"
            return False
        files = self._model_files()
        if files is None:
            self._load_error = f"asr_model_missing:{self.model_dir}"
            return False
        enc, dec, joi, tok = files
        try:
            import os
            import tempfile
            import sherpa_onnx  # type: ignore[import-not-found]
            from .kws_engine import encode_wake_phrase_tokens

            hw_file: Path | None = None
            bpe_path = self.model_dir / "bpe.model"
            if bpe_path.is_file():
                hw_lines = [
                    ln.split(" @")[0]
                    for w in _DEFAULT_HOTWORDS
                    if (ln := encode_wake_phrase_tokens(w, bpe_model_path=bpe_path, tokens_path=tok))
                ]
                if hw_lines:
                    fd, hw_path_str = tempfile.mkstemp(prefix="friday_hw_", suffix=".txt")
                    with os.fdopen(fd, "w", encoding="utf-8") as fh:
                        fh.write("\n".join(hw_lines) + "\n")
                    hw_file = Path(hw_path_str)
            self._hotwords_file = hw_file

            t0 = time.perf_counter()
            kwargs: dict[str, Any] = {
                "tokens": str(tok),
                "encoder": str(enc),
                "decoder": str(dec),
                "joiner": str(joi),
                "num_threads": self.num_threads,
                "sample_rate": SAMPLE_RATE,
                "feature_dim": 80,
                "enable_endpoint_detection": True,
                "rule1_min_trailing_silence": self.rule1_min_trailing_silence,
                "rule2_min_trailing_silence": self.rule2_min_trailing_silence,
                "rule3_min_utterance_length": self.rule3_min_utterance_length,
                "provider": "cpu",
            }
            if hw_file is not None:
                kwargs["decoding_method"] = "modified_beam_search"
                kwargs["max_active_paths"] = 4
                kwargs["hotwords_file"] = str(hw_file)
                kwargs["hotwords_score"] = 2.8
            else:
                kwargs["decoding_method"] = "greedy_search"
            self._recognizer = sherpa_onnx.OnlineRecognizer.from_transducer(**kwargs)
            self._stream = self._recognizer.create_stream()
            self._last_partial = ""
            self._turn_started_at = time.perf_counter()
            self._load_error = None
            _LOG.info(
                "asr_loaded ms=%.1f encoder=%s method=%s",
                (time.perf_counter() - t0) * 1000.0,
                enc.name,
                kwargs["decoding_method"],
            )
            return True
        except Exception as exc:
            self._recognizer = None
            self._stream = None
            self._load_error = f"asr_load_failed:{exc}"
            _LOG.warning("asr_load_failed error=%s", exc)
            return False

    def reset_stream(self) -> None:
        # Never block HTTP control handlers while background model preload holds _lock.
        if self._recognizer is None:
            self._last_partial = ""
            self._turn_started_at = time.perf_counter()
            return
        if not self._lock.acquire(blocking=False):
            self._last_partial = ""
            return
        try:
            if self._recognizer is not None:
                self._stream = self._recognizer.create_stream()
            self._last_partial = ""
            self._turn_started_at = time.perf_counter()
        finally:
            self._lock.release()

    def feed_pcm16(self, pcm16: bytes, *, sample_rate: int = SAMPLE_RATE) -> StreamingASREvent | None:
        if not pcm16:
            return None
        samples = np.frombuffer(pcm16, dtype=np.int16).astype(np.float32) / 32768.0
        return self.feed_float32(samples, sample_rate=sample_rate)

    def feed_float32(self, samples: np.ndarray, *, sample_rate: int = SAMPLE_RATE) -> StreamingASREvent | None:
        if samples.size == 0:
            return None
        with self._lock:
            if self._recognizer is None or self._stream is None:
                if not self._load_unlocked():
                    return None
            if self._turn_started_at <= 0:
                self._turn_started_at = time.perf_counter()
            self._stream.accept_waveform(sample_rate, samples.astype(np.float32, copy=False))
            while self._recognizer.is_ready(self._stream):
                self._recognizer.decode_stream(self._stream)
            raw = str(self._recognizer.get_result(self._stream) or "").strip()
            is_ep = bool(self._recognizer.is_endpoint(self._stream))
            elapsed_ms = round((time.perf_counter() - self._turn_started_at) * 1000.0, 1)

            if is_ep:
                self._recognizer.reset(self._stream)
                self._turn_started_at = time.perf_counter()
                self._last_partial = ""
                if not raw:
                    return None
                return StreamingASREvent(
                    text=format_english_transcript(raw, is_final=True),
                    raw_text=raw,
                    is_final=True,
                    is_endpoint=True,
                    elapsed_ms=elapsed_ms,
                )

            if raw and raw != self._last_partial:
                self._last_partial = raw
                return StreamingASREvent(
                    text=format_english_transcript(raw, is_final=False),
                    raw_text=raw,
                    is_final=False,
                    is_endpoint=False,
                    elapsed_ms=elapsed_ms,
                )
            return None

    def finalize(self) -> StreamingASREvent | None:
        """Flush buffered tail audio with short silence and emit final transcript."""
        with self._lock:
            if self._recognizer is None or self._stream is None:
                return None
            elapsed_ms = round((time.perf_counter() - self._turn_started_at) * 1000.0, 1)
            tail = np.zeros(int(SAMPLE_RATE * 0.5), dtype=np.float32)
            self._stream.accept_waveform(SAMPLE_RATE, tail)
            if hasattr(self._stream, "input_finished"):
                self._stream.input_finished()
            while self._recognizer.is_ready(self._stream):
                self._recognizer.decode_stream(self._stream)
            raw = str(self._recognizer.get_result(self._stream) or "").strip()
            # Recreate stream after input_finished() because sherpa-onnx reset() keeps EOF latched!
            self._stream = self._recognizer.create_stream()
            self._last_partial = ""
            self._turn_started_at = time.perf_counter()
            if not raw:
                return None
            return StreamingASREvent(
                text=format_english_transcript(raw, is_final=True),
                raw_text=raw,
                is_final=True,
                is_endpoint=True,
                elapsed_ms=elapsed_ms,
            )

    def status(self) -> dict[str, Any]:
        loaded = self._recognizer is not None
        return {
            "provider": self.name,
            "installed": True if loaded else self._is_installed(),
            "model_ready": True if loaded else self.is_model_ready(),
            "loaded": loaded,
            "model_dir": str(self.model_dir),
            "language": "en",
            "error": self._load_error,
        }

    def close(self) -> None:
        with self._lock:
            self._recognizer = None
            self._stream = None
            if self._hotwords_file and self._hotwords_file.exists():
                self._hotwords_file.unlink(missing_ok=True)
            self._hotwords_file = None
