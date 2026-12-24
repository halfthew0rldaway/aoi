"""
Friday Desktop — Local High-Performance Streaming ASR Worker (faster-whisper / CTranslate2).

Runs strictly on 127.0.0.1 (localhost-only).
- Automatic NVIDIA CUDA (RTX 2060 FP16/INT8) with graceful CPU INT8 fallback.
- Built-in Silero VAD, audio diagnostics (RMS/SNR/clipping), and Whisper hallucination guard.
- Dynamic contextual vocabulary biasing via hotwords + bounded initial_prompt.
- Fast partial streaming mode (beam_size=1) and accurate final decode mode (beam_size=3..5).
"""

from __future__ import annotations

import argparse
import gc
import io
import json
import math
import os
import re
import site
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import numpy as np

# Use standard HTTPS downloads on Windows (avoids xethub CAS TLS middleware failures)
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")


def _register_nvidia_dlls() -> list[str]:
    """Add pip-installed nvidia-cublas-cu12 / nvidia-cudnn-cu12 bin dirs to Windows DLL search path."""
    added: list[str] = []
    if os.name != "nt" or not hasattr(os, "add_dll_directory"):
        return added
    roots: list[Path] = []
    for sp in site.getsitepackages():
        roots.append(Path(sp) / "nvidia")
    venv_sp = Path(sys.prefix) / "Lib" / "site-packages" / "nvidia"
    if venv_sp not in roots:
        roots.append(venv_sp)
    for root in roots:
        if not root.is_dir():
            continue
        for sub in ("cublas", "cudnn", "cuda_runtime", "cuda_nvrtc"):
            bin_dir = root / sub / "bin"
            if bin_dir.is_dir():
                try:
                    os.add_dll_directory(str(bin_dir))
                    os.environ["PATH"] = f"{bin_dir};{os.environ.get('PATH', '')}"
                    added.append(str(bin_dir))
                except OSError:
                    pass
    return added


_NVIDIA_DLL_DIRS = _register_nvidia_dlls()

# Known Whisper silence/outro hallucination phrases (EN + ID)
_HALLUCINATION_RE = re.compile(
    r"^(?:"
    r"thank you(?: for watching| so much)?[.!]*|"
    r"thanks for watching[.!]*|"
    r"please subscribe[.!]*|"
    r"terima kasih(?: telah menonton| sudah menonton)?[.!]*|"
    r"jangan lupa (?:like|subscribe|komen)[^.]*[.!]*|"
    r"subtitle(?:s)? by[^.]*[.!]*|"
    r"selamat menonton[.!]*|"
    r"you[.!]*|"
    r"\.+|"
    r"\[(?:music|musik|applause|blank_audio|silence)\]"
    r")$",
    re.I,
)

_ID_TOKEN_RE = re.compile(
    r"\b(buka|bukain|tolong|coba|cek|sekarang|gue|gua|aku|saya|kamu|yang|terus|buat|besok|"
    r"jam|hari|ini|itu|tadi|nggak|enggak|tidak|bisa|mau|udah|sudah|belum|kalau|kalo|"
    r"memang|aman|persen|matikan|nyalakan|tutup|kunci|layar|cuaca|ingat|ingetin|musik|lagu)\b",
    re.I,
)
_EN_TOKEN_RE = re.compile(
    r"\b(open|close|focus|switch|check|play|pause|next|previous|volume|mute|unmute|lock|"
    r"screenshot|weather|reminder|restart|service|memory|usage|playlist|window|computer|"
    r"please|can|you|what|how|show|tell|search|find|the|and|for|with|from|into)\b",
    re.I,
)

# Phonetic anglicization signals when Whisper accidentally forces Indonesian speech into English
_ANGLICIZED_ID_RE = re.compile(
    r"\b(to long|young toddy|young tadi|terrace|buchanan|bucaneer|usagi|anti-graffiti|bull kain|boo kain)\b",
    re.I,
)


def detect_code_switching_lang(text: str, whisper_lang: str) -> str:
    """Identify id, en, or mixed (Indonesian-English code-switching)."""
    id_hits = len(_ID_TOKEN_RE.findall(text))
    en_hits = len(_EN_TOKEN_RE.findall(text))
    if id_hits >= 1 and en_hits >= 1:
        return "mixed"
    if id_hits > en_hits:
        return "id"
    if en_hits > id_hits:
        return "en"
    if whisper_lang.startswith("id"):
        return "id"
    if whisper_lang.startswith("en"):
        return "en"
    return whisper_lang or "id"


def wav_bytes_to_float32_16k(wav_bytes: bytes) -> np.ndarray | None:
    """Zero-PyAV fast PCM16 RIFF/WAVE -> 16kHz mono float32 numpy array (< 0.3ms!)."""
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            if wf.getsampwidth() != 2 or wf.getframerate() != 16000:
                return None
            ch = wf.getnchannels() or 1
            raw = wf.readframes(wf.getnframes())
            arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            if ch > 1:
                arr = arr[::ch]
            return arr
    except Exception:
        return None


def analyze_pcm16_wav(wav_bytes: bytes) -> dict[str, Any]:
    """Compute acoustic diagnostics (RMS dB, peak, clipping, noise floor, SNR, duration)."""
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            sr = wf.getframerate() or 16000
            ch = wf.getnchannels() or 1
            sw = wf.getsampwidth()
            n_frames = wf.getnframes()
            duration_ms = int(round((n_frames / sr) * 1000))
            if sw != 2 or n_frames == 0:
                return {
                    "duration_ms": duration_ms,
                    "sample_rate": sr,
                    "rms": 0.0,
                    "rms_db": -96.0,
                    "peak": 0.0,
                    "clipped": False,
                    "snr_db": 0.0,
                    "has_speech": False,
                }
            raw = wf.readframes(min(n_frames, sr * 30))
            count = len(raw) // 2
            samples = struct.unpack(f"<{count}h", raw[: count * 2])
            mono = samples[::ch] if ch > 1 else samples

            # Frame-level RMS (20ms frames) for noise-floor vs speech-peak SNR estimation
            frame_sz = max(1, int(sr * 0.02))
            frame_rms: list[float] = []
            peak = 0.0
            clipped_samples = 0
            total_sq = 0.0
            for i in range(0, len(mono), frame_sz):
                chunk = mono[i : i + frame_sz]
                if not chunk:
                    continue
                sq = 0.0
                for s in chunk:
                    v = s / 32768.0
                    av = abs(v)
                    if av > peak:
                        peak = av
                    if av >= 0.985:
                        clipped_samples += 1
                    sq += v * v
                total_sq += sq
                frame_rms.append(math.sqrt(sq / len(chunk)))

            overall_rms = math.sqrt(total_sq / max(1, len(mono)))
            rms_db = round(20.0 * math.log10(max(overall_rms, 1e-5)), 1)

            sorted_rms = sorted(frame_rms) if frame_rms else [0.0]
            p15 = sorted_rms[int(len(sorted_rms) * 0.15)]
            p90 = sorted_rms[min(len(sorted_rms) - 1, int(len(sorted_rms) * 0.90))]
            snr_db = round(20.0 * math.log10(max(p90, 1e-5) / max(p15, 1e-5)), 1)
            clipped = (clipped_samples / max(1, len(mono))) > 0.005
            has_speech = overall_rms >= 0.0012 and p90 >= 0.0025

            return {
                "duration_ms": duration_ms,
                "sample_rate": sr,
                "rms": round(overall_rms, 5),
                "rms_db": rms_db,
                "peak": round(peak, 4),
                "clipped": clipped,
                "snr_db": snr_db,
                "has_speech": has_speech,
            }
    except Exception as exc:
        return {
            "duration_ms": 0,
            "sample_rate": 16000,
            "rms": 0.0,
            "rms_db": -96.0,
            "peak": 0.0,
            "clipped": False,
            "snr_db": 0.0,
            "has_speech": True,
            "parse_error": str(exc),
        }


PROFILE_MODELS: dict[str, dict[str, str]] = {
    "fast": {
        "cuda": "small",
        "cuda_compute": "int8_float16",
        "cpu": "small",
        "cpu_compute": "int8",
    },
    "balanced": {
        "cuda": "deepdml/faster-whisper-large-v3-turbo-ct2",
        "cuda_compute": "int8_float16",
        "cpu": "small",
        "cpu_compute": "int8",
    },
    "accurate": {
        "cuda": "deepdml/faster-whisper-large-v3-turbo-ct2",
        "cuda_compute": "float16",
        "cpu": "medium",
        "cpu_compute": "int8",
    },
}


def query_free_vram_mb() -> int | None:
    """Query actual free NVIDIA VRAM in MiB via nvidia-smi (returns None if unavailable)."""
    try:
        kwargs: dict[str, Any] = {"text": True, "timeout": 3}
        if os.name == "nt":
            kwargs["creationflags"] = 0x08000000
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            **kwargs,
        ).strip()
        first = out.splitlines()[0].strip()
        return int(float(first))
    except Exception:
        return None


class LocalSttEngine:
    """Thread-safe faster-whisper engine with VRAM budgeting, single-inference guard, CPU fallback & idle GPU unload."""

    def __init__(
        self,
        initial_profile: str = "balanced",
        cache_dir: str | None = None,
        idle_unload_sec: int = 600,
    ) -> None:
        self._lock = threading.Lock()
        self._load_lock = threading.Lock()
        self._infer_lock = threading.Lock()
        self._model: Any = None
        self._cpu_fallback_model: Any = None
        self._profile = initial_profile if initial_profile in PROFILE_MODELS else "balanced"
        self._model_id = ""
        self._device = "unloaded"
        self._compute_type = ""
        self._ready = False
        self._loading = False
        self._error: str | None = None
        self._idle_unload_sec = max(0, int(idle_unload_sec))
        self._last_used_at = time.monotonic()
        self._cache_dir = cache_dir or str(Path(os.environ.get("LOCALAPPDATA", ".")) / "friday-desktop" / "stt-models")
        Path(self._cache_dir).mkdir(parents=True, exist_ok=True)

        # Idle VRAM release watchdog (checks every 30s, never interrupts active inference)
        threading.Thread(target=self._idle_watchdog, daemon=True).start()

    def _idle_watchdog(self) -> None:
        while True:
            time.sleep(30)
            if self._idle_unload_sec <= 0:
                continue
            with self._lock:
                is_cuda_resident = self._model is not None and self._device == "cuda"
                idle_for = time.monotonic() - self._last_used_at
            if is_cuda_resident and idle_for >= self._idle_unload_sec:
                if self._infer_lock.acquire(blocking=False):
                    try:
                        self.unload_gpu("idle_timeout")
                    finally:
                        self._infer_lock.release()

    def unload_gpu(self, reason: str = "manual") -> bool:
        """Release resident CUDA Whisper model to immediately return ~950 MiB VRAM to games/apps."""
        released = False
        with self._lock:
            if self._model is not None and self._device == "cuda":
                self._model = None
                self._device = "unloaded"
                self._ready = False
                released = True
        if released:
            gc.collect()
            print(f"[friday-stt] Released CUDA model VRAM (reason={reason})", flush=True)
        return released

    def _open_whisper(self, model_id: str, **kwargs: Any) -> Any:
        """Load cached model locally first to avoid HuggingFace lock/network stalls."""
        from faster_whisper import WhisperModel

        try:
            return WhisperModel(model_id, local_files_only=True, **kwargs)
        except Exception as local_err:
            msg = str(local_err).lower()
            if "not found" in msg or "cannot find" in msg or "local" in msg or "snapshot" in msg:
                return WhisperModel(model_id, local_files_only=False, **kwargs)
            raise

    def _load_cpu_fallback(self) -> Any:
        with self._lock:
            if self._cpu_fallback_model is not None:
                return self._cpu_fallback_model

        cpu_threads = max(2, min(6, (os.cpu_count() or 6) // 2))
        t0 = time.perf_counter()
        m = self._open_whisper(
            "small",
            device="cpu",
            compute_type="int8",
            cpu_threads=cpu_threads,
            download_root=self._cache_dir,
        )
        print(
            f"[friday-stt] Loaded CPU fallback small (int8, {cpu_threads}T) in {int((time.perf_counter()-t0)*1000)}ms",
            flush=True,
        )
        with self._lock:
            self._cpu_fallback_model = m
        return m

    def _detect_cuda(self) -> bool:
        try:
            import ctranslate2

            return ctranslate2.get_cuda_device_count() > 0
        except Exception:
            return False

    def load(self, profile: str | None = None, force_device: str | None = None) -> None:
        target_profile = profile if profile in PROFILE_MODELS else self._profile
        with self._load_lock:
            with self._lock:
                if (
                    self._ready
                    and target_profile == self._profile
                    and self._model is not None
                    and (force_device is None or self._device == force_device)
                ):
                    return
                self._loading = True
                self._error = None

            try:
                spec = PROFILE_MODELS[target_profile]
                free_vram = query_free_vram_mb()
                vram_ok = free_vram is None or free_vram >= 1350
                use_cuda = (force_device != "cpu") and self._detect_cuda() and vram_ok

                model = None
                chosen_device = "cpu"
                chosen_model = spec["cpu"]
                chosen_compute = spec["cpu_compute"]

                if use_cuda:
                    try:
                        t0 = time.perf_counter()
                        model = self._open_whisper(
                            spec["cuda"],
                            device="cuda",
                            compute_type=spec["cuda_compute"],
                            download_root=self._cache_dir,
                        )
                        chosen_device = "cuda"
                        chosen_model = spec["cuda"]
                        chosen_compute = spec["cuda_compute"]
                        print(
                            f"[friday-stt] Loaded {chosen_model} on CUDA ({chosen_compute}, free_vram={free_vram}MB) in {int((time.perf_counter()-t0)*1000)}ms",
                            flush=True,
                        )
                    except Exception as cuda_err:
                        print(f"[friday-stt] CUDA init failed ({cuda_err}); falling back to CPU int8", flush=True)
                        model = None
                elif force_device != "cpu" and not vram_ok:
                    print(
                        f"[friday-stt] Skipping CUDA load due to low free VRAM ({free_vram}MB < 1350MB); using CPU int8",
                        flush=True,
                    )

                if model is None:
                    t0 = time.perf_counter()
                    cpu_threads = max(2, min(6, (os.cpu_count() or 6) // 2))
                    model = self._open_whisper(
                        spec["cpu"],
                        device="cpu",
                        compute_type=spec["cpu_compute"],
                        cpu_threads=cpu_threads,
                        download_root=self._cache_dir,
                    )
                    chosen_device = "cpu"
                    chosen_model = spec["cpu"]
                    chosen_compute = spec["cpu_compute"]
                    print(
                        f"[friday-stt] Loaded {chosen_model} on CPU ({chosen_compute}, {cpu_threads}T) in {int((time.perf_counter()-t0)*1000)}ms",
                        flush=True,
                    )

                with self._lock:
                    self._model = model
                    self._profile = target_profile
                    self._model_id = chosen_model
                    self._device = chosen_device
                    self._compute_type = chosen_compute
                    self._ready = True
                    self._loading = False
                    self._last_used_at = time.monotonic()
                    self._error = None
            except Exception as exc:
                with self._lock:
                    self._ready = False
                    self._loading = False
                    self._error = str(exc)
                print(f"[friday-stt] Failed to load model: {exc}", flush=True)

    def health(self) -> dict[str, Any]:
        return {
            "ok": self._ready or self._cpu_fallback_model is not None,
            "ready": self._ready,
            "loading": self._loading,
            "profile": self._profile,
            "model": self._model_id,
            "device": self._device,
            "compute_type": self._compute_type,
            "vram_resident": self._model is not None and self._device == "cuda",
            "idle_sec": int(max(0.0, time.monotonic() - self._last_used_at)),
            "idle_unload_sec": self._idle_unload_sec,
            "error": self._error,
            "nvidia_dll_dirs": len(_NVIDIA_DLL_DIRS),
        }

    def transcribe(
        self,
        wav_bytes: bytes,
        *,
        lang: str = "auto",
        hotwords: str = "",
        prompt: str = "",
        is_partial: bool = False,
        profile: str | None = None,
        device_hint: str | None = None,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        self._last_used_at = time.monotonic()

        # Single-inference concurrency limit: skip overlapping partials immediately (zero GPU spike!)
        if is_partial:
            if not self._infer_lock.acquire(blocking=False):
                return {
                    "ok": False,
                    "text": "",
                    "error": "Skipped overlapping partial",
                    "engine": "faster-whisper:busy",
                    "device": self._device,
                    "is_partial": True,
                    "latency_ms": 0,
                }
        else:
            self._infer_lock.acquire()

        try:
            diag = analyze_pcm16_wav(wav_bytes)
            if not diag.get("has_speech", False):
                return {
                    "ok": False,
                    "text": "",
                    "error": "No speech detected in audio.",
                    "language": "id",
                    "language_probability": 0.0,
                    "confidence": 0.0,
                    "engine": f"faster-whisper:{self._model_id}",
                    "device": self._device,
                    "latency_ms": int((time.perf_counter() - t0) * 1000),
                    "audio_diagnostics": diag,
                }

            # Honor GPU resource manager device_hint ("cpu" during gaming / thermal protection / VRAM pressure)
            if device_hint == "cpu":
                model = self._load_cpu_fallback()
                model_id = "small"
                device = "cpu"
                active_profile = "fast"
            else:
                if profile and profile in PROFILE_MODELS and profile != self._profile:
                    self.load(profile)
                elif not self._ready:
                    self.load(self._profile)

                with self._lock:
                    model = self._model
                    model_id = self._model_id
                    device = self._device
                    active_profile = self._profile

            if model is None:
                return {
                    "ok": False,
                    "text": "",
                    "error": self._error or "Local STT model not loaded.",
                    "engine": "faster-whisper:unavailable",
                    "device": device,
                    "latency_ms": int((time.perf_counter() - t0) * 1000),
                    "audio_diagnostics": diag,
                }

            return self._transcribe_with_model(
                model,
                model_id,
                device,
                active_profile,
                wav_bytes,
                diag,
                t0,
                lang=lang,
                hotwords=hotwords,
                prompt=prompt,
                is_partial=is_partial,
            )
        except Exception as exc:
            err_str = str(exc)
            # Graceful CUDA OOM / driver-reset recovery -> unload CUDA and retry on CPU INT8!
            if any(k in err_str.lower() for k in ("out of memory", "cuda", "cublas", "cudnn")):
                self.unload_gpu("cuda_oom_recovery")
                if not is_partial:
                    try:
                        cpu_model = self._load_cpu_fallback()
                        diag = analyze_pcm16_wav(wav_bytes)
                        return self._transcribe_with_model(
                            cpu_model,
                            "small",
                            "cpu",
                            "fast",
                            wav_bytes,
                            diag,
                            t0,
                            lang=lang,
                            hotwords=hotwords,
                            prompt=prompt,
                            is_partial=False,
                        )
                    except Exception:
                        pass
            return {
                "ok": False,
                "text": "",
                "error": f"Local STT inference error: {err_str}",
                "engine": f"faster-whisper:{self._model_id}",
                "device": self._device,
                "latency_ms": int((time.perf_counter() - t0) * 1000),
            }
        finally:
            self._last_used_at = time.monotonic()
            self._infer_lock.release()

    def _transcribe_with_model(
        self,
        model: Any,
        model_id: str,
        device: str,
        active_profile: str,
        wav_bytes: bytes,
        diag: dict[str, Any],
        t0: float,
        *,
        lang: str,
        hotwords: str,
        prompt: str,
        is_partial: bool,
    ) -> dict[str, Any]:

        # Respect explicit language selection, and use true auto-detect when lang="auto"
        # (previously non-"en" forced "id", hurting English/code-switching recognition).
        lang_norm = (lang or "").strip().lower()
        if lang_norm.startswith("en"):
            whisper_lang: str | None = "en"
        elif lang_norm.startswith("id"):
            whisper_lang = "id"
        else:
            whisper_lang = None

        # Ablation-proven contextual biasing:
        # Use clean bounded initial_prompt WITHOUT CTranslate2 hotwords logit-gluing.
        clean_terms = ", ".join([w.strip() for w in hotwords.split(",") if w.strip()][:24])
        clean_prompt = (prompt.strip()[:220] if prompt else "") or (
            f"Friday, AOI, {clean_terms}." if clean_terms else "Friday, AOI, Antigravity, Spotify, Chrome, Blender, VPS, CPU usage."
        )

        beam_size = 1 if is_partial else (4 if active_profile == "accurate" else 2)
        fast_audio = wav_bytes_to_float32_16k(wav_bytes)
        audio_input: Any = fast_audio if fast_audio is not None else io.BytesIO(wav_bytes)

        def _run_decode(forced_lang: str | None) -> tuple[str, list[dict[str, Any]], float, float, float, str, float]:
            segments_iter, info = model.transcribe(
                audio_input if isinstance(audio_input, np.ndarray) else io.BytesIO(wav_bytes),
                language=forced_lang,
                task="transcribe",
                beam_size=beam_size,
                best_of=1 if is_partial else beam_size,
                temperature=0.0,
                # Skip redundant Silero ONNX VAD on short/already-VAD-trimmed clips for ultra-low latency
                vad_filter=False if (is_partial or diag.get("duration_ms", 0) <= 6500) else True,
                vad_parameters={"min_silence_duration_ms": 320, "speech_pad_ms": 140},
                without_timestamps=True,
                condition_on_previous_text=False,
                hotwords=None,
                initial_prompt=clean_prompt,
                no_speech_threshold=0.65,
                compression_ratio_threshold=2.4,
            )
            parts: list[str] = []
            logprobs: list[float] = []
            no_speech_probs: list[float] = []
            comp_ratios: list[float] = []
            seg_meta: list[dict[str, Any]] = []

            for seg in segments_iter:
                seg_text = (seg.text or "").strip()
                if not seg_text:
                    continue
                if seg.no_speech_prob > 0.72 and seg.avg_logprob < -0.95:
                    continue
                if _HALLUCINATION_RE.match(seg_text) and (seg.no_speech_prob > 0.45 or diag["duration_ms"] < 1400):
                    continue
                parts.append(seg_text)
                logprobs.append(float(seg.avg_logprob))
                no_speech_probs.append(float(seg.no_speech_prob))
                comp_ratios.append(float(getattr(seg, "compression_ratio", 1.0)))
                seg_meta.append(
                    {
                        "start": round(float(seg.start), 2),
                        "end": round(float(seg.end), 2),
                        "text": seg_text,
                        "avg_logprob": round(float(seg.avg_logprob), 3),
                        "no_speech_prob": round(float(seg.no_speech_prob), 3),
                    }
                )
            text = re.sub(r"\s+", " ", " ".join(parts)).strip()
            if _HALLUCINATION_RE.match(text):
                text = ""
            avg_lp = sum(logprobs) / len(logprobs) if logprobs else -1.5
            avg_nsp = sum(no_speech_probs) / len(no_speech_probs) if no_speech_probs else 1.0
            max_cr = max(comp_ratios) if comp_ratios else 1.0
            w_lang = getattr(info, "language", "") or (forced_lang or "")
            w_prob = float(getattr(info, "language_probability", 0.0))
            return text, seg_meta, avg_lp, avg_nsp, max_cr, w_lang, w_prob

        try:
            full_text, seg_meta, avg_lp, avg_nsp, max_cr, w_lang, w_prob = _run_decode(whisper_lang)
            rescued_with_id = False

            # Adaptive Language-Consistency Rescue:
            # ONLY on final auto-detect decodes where Whisper chose English with uncertainty or anglicized Indonesian phonetics,
            # run a fast Indonesian-conditioned second pass and pick the higher-confidence hypothesis.
            if (
                not is_partial
                and whisper_lang is None
                and w_lang == "en"
                and (w_prob < 0.90 or avg_lp < -0.35 or bool(_ANGLICIZED_ID_RE.search(full_text)))
            ):
                id_text, id_segs, id_lp, id_nsp, id_cr, id_lang, id_prob = _run_decode("id")
                en_anglicized = bool(_ANGLICIZED_ID_RE.search(full_text))
                id_anglicized = bool(_ANGLICIZED_ID_RE.search(id_text))
                if id_text and (
                    (en_anglicized and not id_anglicized)
                    or (id_lp > avg_lp + 0.04 and id_nsp <= avg_nsp + 0.1)
                ):
                    full_text, seg_meta, avg_lp, avg_nsp, max_cr, w_lang, w_prob = (
                        id_text,
                        id_segs,
                        id_lp,
                        id_nsp,
                        id_cr,
                        id_lang,
                        id_prob,
                    )
                    rescued_with_id = True

            # Multi-signal calibrated confidence: avg_logprob + speech prob + compression penalty + SNR factor
            lp_score = max(0.0, min(1.0, (avg_lp + 1.15) / 1.05))
            cr_penalty = 0.72 if max_cr > 2.2 else 1.0
            snr_factor = 0.86 if diag.get("snr_db", 20.0) < 6.0 else 1.0
            confidence = (
                round(max(0.0, min(1.0, lp_score * (1.0 - 0.55 * avg_nsp) * cr_penalty * snr_factor)), 3)
                if full_text
                else 0.0
            )
            uncertainty_reason: str | None = None
            if not full_text:
                uncertainty_reason = "no_clear_speech"
            elif max_cr > 2.2:
                uncertainty_reason = "high_compression"
            elif avg_lp < -0.65:
                uncertainty_reason = "low_logprob"
            elif diag.get("snr_db", 20.0) < 6.0:
                uncertainty_reason = "low_snr"

            detected = detect_code_switching_lang(full_text, w_lang)
            latency_ms = int((time.perf_counter() - t0) * 1000)

            return {
                "ok": bool(full_text),
                "text": full_text,
                "error": "" if full_text else "Could not recognize clear speech.",
                "language": detected,
                "whisper_language": w_lang,
                "language_probability": round(w_prob, 3),
                "rescued_with_id": rescued_with_id,
                "confidence": confidence,
                "uncertainty_reason": uncertainty_reason,
                "avg_logprob": round(avg_lp, 3),
                "no_speech_prob": round(avg_nsp, 3),
                "compression_ratio": round(max_cr, 2),
                "segments": seg_meta,
                "engine": f"faster-whisper:{model_id}",
                "device": device,
                "is_partial": is_partial,
                "latency_ms": latency_ms,
                "audio_diagnostics": diag,
            }
        except Exception as exc:
            return {
                "ok": False,
                "text": "",
                "error": f"Local STT inference error: {exc}",
                "engine": f"faster-whisper:{model_id}",
                "device": device,
                "latency_ms": int((time.perf_counter() - t0) * 1000),
                "audio_diagnostics": diag,
            }


def make_handler(engine: LocalSttEngine):
    class SttHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            # Keep stdout/stderr quiet unless error
            pass

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/health":
                self._send_json(200, engine.health())
            else:
                self._send_json(404, {"ok": False, "error": "Not found"})

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)

            if parsed.path == "/profile":
                profile = (qs.get("profile") or ["balanced"])[0]
                threading.Thread(target=engine.load, args=(profile,), daemon=True).start()
                self._send_json(202, {"ok": True, "loading": True, "profile": profile})
                return

            if parsed.path == "/unload_gpu":
                reason = (qs.get("reason") or ["manual"])[0]
                released = engine.unload_gpu(reason)
                self._send_json(200, {"ok": True, "released": released, "reason": reason})
                return

            if parsed.path != "/transcribe":
                self._send_json(404, {"ok": False, "error": "Not found"})
                return

            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0 or length > 16 * 1024 * 1024:
                self._send_json(400, {"ok": False, "error": "Invalid audio payload size"})
                return

            audio_bytes = self.rfile.read(length)
            lang = (qs.get("lang") or ["auto"])[0]
            hotwords = (qs.get("hotwords") or [""])[0]
            prompt = (qs.get("prompt") or [""])[0]
            profile = (qs.get("profile") or [""])[0] or None
            device_hint = (qs.get("device_hint") or [""])[0] or None
            is_partial = (qs.get("partial") or ["0"])[0] in ("1", "true", "yes")

            res = engine.transcribe(
                audio_bytes,
                lang=lang,
                hotwords=hotwords,
                prompt=prompt,
                is_partial=is_partial,
                profile=profile,
                device_hint=device_hint,
            )
            self._send_json(200, res)

    return SttHandler


class ExclusiveThreadingHTTPServer(ThreadingHTTPServer):
    """Single-instance loopback server: reject duplicate binds on Windows (SO_EXCLUSIVEADDRUSE)."""

    allow_reuse_address = os.name != "nt"

    def server_bind(self) -> None:
        if os.name == "nt":
            import socket

            excl = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
            if excl is not None:
                self.socket.setsockopt(socket.SOL_SOCKET, excl, 1)
        super().server_bind()


def main() -> None:
    parser = argparse.ArgumentParser(description="Friday Desktop Local STT Worker")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18791)
    parser.add_argument("--profile", default="balanced", choices=list(PROFILE_MODELS.keys()))
    parser.add_argument("--idle-unload-sec", type=int, default=600)
    args = parser.parse_args()

    engine = LocalSttEngine(initial_profile=args.profile, idle_unload_sec=args.idle_unload_sec)
    # Bind port EXCLUSIVELY before spawning model load so duplicate workers exit immediately with 0 model RAM.
    try:
        server = ExclusiveThreadingHTTPServer((args.host, args.port), make_handler(engine))
    except OSError as exc:
        print(f"[friday-stt] Port {args.host}:{args.port} already in use ({exc}); exiting duplicate.", flush=True)
        return

    # Pre-warm model asynchronously so /health responds immediately while loading
    threading.Thread(target=engine.load, args=(args.profile,), daemon=True).start()

    print(f"[friday-stt] Listening on http://{args.host}:{args.port} (profile={args.profile})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
